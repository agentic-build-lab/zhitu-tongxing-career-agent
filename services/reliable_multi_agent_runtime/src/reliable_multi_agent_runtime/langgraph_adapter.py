"""Optional LangGraph orchestration over the authoritative local runtime.

LangGraph owns graph scheduling and resumable checkpoints.  The existing
``ReliableMultiAgentRuntime`` remains the source of truth for revisions,
approvals, allow-listed tools, exact-once local effects, and event replay.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, TypedDict, cast

from .contracts import ApprovalStatus, JsonObject, WorkflowStatus
from .errors import WorkflowNotFound
from .runtime import ReliableMultiAgentRuntime

try:  # Keep the core package importable without the optional extra.
    from langgraph.checkpoint.sqlite import SqliteSaver
    from langgraph.graph import END, START, StateGraph
    from langgraph.types import Command, interrupt
except ModuleNotFoundError:  # pragma: no cover - exercised in a dependency-free env
    SqliteSaver = None  # type: ignore[assignment,misc]
    StateGraph = None  # type: ignore[assignment,misc]
    Command = None  # type: ignore[assignment,misc]
    interrupt = None  # type: ignore[assignment]
    START = "__start__"
    END = "__end__"


class LangGraphAdapterUnavailable(RuntimeError):
    """Raised when the optional LangGraph dependencies are not installed."""


class LangGraphStateConflict(RuntimeError):
    """Raised when graph state no longer matches authoritative runtime state."""


class LangGraphWorkflowState(TypedDict, total=False):
    task_id: str
    goal: str
    queries: list[str]
    timeout_seconds: float
    tool_name: str
    arguments: JsonObject
    idempotency_key: str
    runtime_revision: int
    approval_id: str
    operator_approved: bool
    execution: JsonObject
    status: str
    terminal_reason: str


@dataclass(frozen=True, slots=True)
class LangGraphWorkflowRequest:
    task_id: str
    goal: str
    queries: tuple[str, ...]
    tool_name: str
    arguments: JsonObject
    idempotency_key: str
    timeout_seconds: float = 2.0

    def to_graph_input(self) -> LangGraphWorkflowState:
        if not self.task_id.strip() or not self.goal.strip():
            raise ValueError("task_id and goal must not be empty")
        if not self.queries or any(not query.strip() for query in self.queries):
            raise ValueError("queries must contain non-empty values")
        if not self.idempotency_key.strip():
            raise ValueError("idempotency_key must not be empty")
        if self.timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be positive")
        return {
            "task_id": self.task_id,
            "goal": self.goal,
            "queries": list(self.queries),
            "timeout_seconds": self.timeout_seconds,
            "tool_name": self.tool_name,
            "arguments": dict(self.arguments),
            "idempotency_key": self.idempotency_key,
            "runtime_revision": 0,
            "status": "starting",
        }


class LangGraphRuntimeAdapter:
    """Run one approval-gated workflow with durable LangGraph checkpoints.

    A separate SQLite database is used for framework checkpoints.  It is a
    coordination cursor, not an authorization or business-state database.
    Every mutating node reconciles with the runtime before writing so a node
    retry after a crash does not duplicate an already committed local step.
    """

    def __init__(
        self,
        runtime: ReliableMultiAgentRuntime,
        checkpoint_path: str | Path,
    ) -> None:
        if StateGraph is None or SqliteSaver is None or Command is None:
            raise LangGraphAdapterUnavailable(
                "install the optional extra: pip install "
                "'reliable-multi-agent-runtime[langgraph]'"
            )
        self.runtime = runtime
        self.checkpoint_path = Path(checkpoint_path)
        self.checkpoint_path.parent.mkdir(parents=True, exist_ok=True)
        if self.checkpoint_path.resolve() == runtime.store.database_path.resolve():
            raise ValueError(
                "LangGraph checkpoints must be separate from runtime event state"
            )
        self._connection = sqlite3.connect(
            str(self.checkpoint_path),
            timeout=10.0,
            check_same_thread=False,
        )
        self._connection.execute("PRAGMA busy_timeout = 10000")
        self._checkpointer = SqliteSaver(self._connection)
        self._checkpointer.setup()
        self.graph = self._build_graph()
        self._closed = False

    @staticmethod
    def _config(task_id: str) -> dict[str, dict[str, str]]:
        if not task_id.strip():
            raise ValueError("task_id must not be empty")
        return {"configurable": {"thread_id": task_id}}

    def _build_graph(self) -> Any:
        builder = StateGraph(LangGraphWorkflowState)
        builder.add_node("initialize", self._initialize_node)
        builder.add_node("plan", self._plan_node)
        builder.add_node("research", self._research_node)
        builder.add_node("request_approval", self._request_approval_node)
        builder.add_node("operator_decision", self._operator_decision_node)
        builder.add_node("grant_approval", self._grant_approval_node)
        builder.add_node("execute", self._execute_node)
        builder.add_node("review", self._review_node)
        builder.add_node("reject", self._reject_node)
        builder.add_edge(START, "initialize")
        builder.add_edge("initialize", "plan")
        builder.add_edge("plan", "research")
        builder.add_edge("research", "request_approval")
        builder.add_edge("request_approval", "operator_decision")
        # operator_decision returns a Command with the only dynamic branch.
        builder.add_edge("grant_approval", "execute")
        builder.add_edge("execute", "review")
        builder.add_edge("review", END)
        builder.add_edge("reject", END)
        return builder.compile(checkpointer=self._checkpointer)

    def _load_authoritative(self, task_id: str) -> Any:
        return self.runtime.load_state(task_id)

    def _initialize_node(
        self, state: LangGraphWorkflowState
    ) -> LangGraphWorkflowState:
        task_id = state["task_id"]
        try:
            current = self._load_authoritative(task_id)
            if current.goal != state["goal"]:
                raise LangGraphStateConflict(
                    f"task {task_id} already exists with a different goal"
                )
        except WorkflowNotFound:
            current = self.runtime.create_workflow(task_id, state["goal"])
        return {
            "runtime_revision": current.revision,
            "status": "initialized",
        }

    def _plan_node(self, state: LangGraphWorkflowState) -> LangGraphWorkflowState:
        current = self._load_authoritative(state["task_id"])
        if not current.plan:
            current = self.runtime.build_plan(state["task_id"], current.revision)
        return {"runtime_revision": current.revision, "status": "planned"}

    def _research_node(
        self, state: LangGraphWorkflowState
    ) -> LangGraphWorkflowState:
        current = self._load_authoritative(state["task_id"])
        expected_queries = tuple(state["queries"])
        if current.findings:
            actual_queries = tuple(item.query for item in current.findings)
            if actual_queries != expected_queries:
                raise LangGraphStateConflict(
                    "persisted research does not match graph input"
                )
        else:
            current = self.runtime.research_parallel(
                state["task_id"],
                current.revision,
                list(expected_queries),
                timeout_seconds=state["timeout_seconds"],
            )
        return {"runtime_revision": current.revision, "status": "researched"}

    def _request_approval_node(
        self, state: LangGraphWorkflowState
    ) -> LangGraphWorkflowState:
        current = self._load_authoritative(state["task_id"])
        call, spec = self.runtime.executor.prepare_call(
            state["tool_name"], state["arguments"], state["idempotency_key"]
        )
        if not spec.sensitive:
            raise LangGraphStateConflict(
                "the approval graph accepts sensitive local tools only"
            )
        approval = current.approval
        matching_existing = (
            approval is not None
            and approval.tool_name == call.tool_name
            and approval.arguments_hash == call.arguments_hash
            and approval.idempotency_key == call.idempotency_key
            and approval.status
            in {
                ApprovalStatus.REQUESTED,
                ApprovalStatus.APPROVED,
                ApprovalStatus.CONSUMED,
            }
        )
        if not matching_existing:
            if approval is not None:
                raise LangGraphStateConflict(
                    "authoritative approval no longer matches graph input"
                )
            current = self.runtime.request_approval(
                state["task_id"],
                current.revision,
                call.tool_name,
                call.arguments,
                call.idempotency_key,
            )
            approval = current.approval
        if approval is None:
            raise LangGraphStateConflict("approval request was not persisted")
        return {
            "runtime_revision": current.revision,
            "approval_id": approval.approval_id,
            "status": "waiting_operator_approval",
        }

    def _operator_decision_node(self, state: LangGraphWorkflowState) -> Any:
        # No write may occur before interrupt(): LangGraph restarts this node on resume.
        request_payload: JsonObject = {
            "kind": "sensitive_local_tool_approval",
            "task_id": state["task_id"],
            "approval_id": state["approval_id"],
            "tool_name": state["tool_name"],
            "arguments": dict(state["arguments"]),
            "idempotency_key": state["idempotency_key"],
            "question": "Approve this exact local sensitive tool call?",
        }
        decision = interrupt(request_payload)
        valid = (
            isinstance(decision, Mapping)
            and decision.get("approval_id") == state["approval_id"]
            and type(decision.get("approved")) is bool
        )
        approved = bool(decision.get("approved")) if valid else False
        reason = "operator_rejected" if valid else "invalid_operator_decision"
        return Command(
            update={
                "operator_approved": approved,
                "status": "operator_approved" if approved else "rejected",
                "terminal_reason": "" if approved else reason,
            },
            goto="grant_approval" if approved else "reject",
        )

    def _grant_approval_node(
        self, state: LangGraphWorkflowState
    ) -> LangGraphWorkflowState:
        current = self._load_authoritative(state["task_id"])
        approval = current.approval
        if approval is None or approval.approval_id != state["approval_id"]:
            raise LangGraphStateConflict("approval identity changed before grant")
        if approval.status is ApprovalStatus.REQUESTED:
            current = self.runtime.grant_approval(
                state["task_id"], current.revision, approval.approval_id
            )
        elif approval.status not in {
            ApprovalStatus.APPROVED,
            ApprovalStatus.CONSUMED,
        }:
            raise LangGraphStateConflict("approval became stale before grant")
        return {
            "runtime_revision": current.revision,
            "status": "approval_granted",
        }

    def _execute_node(
        self, state: LangGraphWorkflowState
    ) -> LangGraphWorkflowState:
        current = self._load_authoritative(state["task_id"])
        outcome = self.runtime.execute_tool(
            task_id=state["task_id"],
            expected_revision=current.revision,
            tool_name=state["tool_name"],
            arguments=state["arguments"],
            idempotency_key=state["idempotency_key"],
            approval_id=state["approval_id"],
        )
        return {
            "runtime_revision": outcome.state.revision,
            "execution": {
                "execution_id": outcome.execution_id,
                "execution_revision": outcome.execution_revision,
                "deduplicated": outcome.deduplicated,
                "result": dict(outcome.result),
            },
            "status": "executed",
        }

    def _review_node(self, state: LangGraphWorkflowState) -> LangGraphWorkflowState:
        current = self._load_authoritative(state["task_id"])
        if current.review is None:
            current = self.runtime.review(state["task_id"], current.revision)
        return {
            "runtime_revision": current.revision,
            "status": current.status.value,
            "terminal_reason": current.terminal_reason or "",
        }

    def _reject_node(self, state: LangGraphWorkflowState) -> LangGraphWorkflowState:
        current = self._load_authoritative(state["task_id"])
        reason = state.get("terminal_reason") or "operator_rejected"
        if current.status is not WorkflowStatus.CANCELLED:
            current = self.runtime.cancel(
                state["task_id"], current.revision, reason
            )
        elif current.terminal_reason != reason:
            raise LangGraphStateConflict("workflow was cancelled for another reason")
        return {
            "runtime_revision": current.revision,
            "status": current.status.value,
            "terminal_reason": current.terminal_reason or reason,
        }

    def start(self, request: LangGraphWorkflowRequest) -> dict[str, Any]:
        self._require_open()
        graph_input = request.to_graph_input()
        result = self.graph.invoke(graph_input, config=self._config(request.task_id))
        return dict(cast(Mapping[str, Any], result))

    def resume_with_operator_decision(
        self,
        task_id: str,
        approval_id: str,
        approved: bool,
    ) -> dict[str, Any]:
        self._require_open()
        if not approval_id.strip():
            raise ValueError("approval_id must not be empty")
        if type(approved) is not bool:
            raise TypeError("approved must be a bool")
        result = self.graph.invoke(
            Command(
                resume={"approval_id": approval_id, "approved": approved}
            ),
            config=self._config(task_id),
        )
        return dict(cast(Mapping[str, Any], result))

    def get_checkpoint(self, task_id: str) -> Any:
        self._require_open()
        return self.graph.get_state(self._config(task_id))

    def get_checkpoint_history(self, task_id: str) -> list[Any]:
        self._require_open()
        return list(self.graph.get_state_history(self._config(task_id)))

    def _require_open(self) -> None:
        if self._closed:
            raise RuntimeError("LangGraphRuntimeAdapter is closed")

    def close(self) -> None:
        if not self._closed:
            self._connection.close()
            self._closed = True

    def __enter__(self) -> "LangGraphRuntimeAdapter":
        self._require_open()
        return self

    def __exit__(self, *_: object) -> None:
        self.close()


__all__ = [
    "LangGraphAdapterUnavailable",
    "LangGraphRuntimeAdapter",
    "LangGraphStateConflict",
    "LangGraphWorkflowRequest",
]
