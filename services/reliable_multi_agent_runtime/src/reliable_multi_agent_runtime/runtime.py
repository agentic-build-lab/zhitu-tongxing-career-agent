"""Public orchestration API for the local multi-agent reliability kernel."""

from __future__ import annotations

from concurrent.futures import Future, ThreadPoolExecutor, wait
from pathlib import Path
from typing import Any, Mapping

from .capabilities import (
    CancellationToken,
    DeterministicFakeProvider,
    ExecutorCapability,
    PlannerCapability,
    ResearchOutput,
    ResearcherCapability,
    ReviewerCapability,
)
from .contracts import EffectOutcome, TERMINAL_STATUSES, WorkflowState, stable_hash
from .errors import (
    ApprovalRequired,
    InvalidTransition,
    ResearchCancelled,
    RevisionConflict,
    WorkflowCancelled,
    WorkflowTimedOut,
)
from .event_store import SQLiteEventStore
from .provider_resilience import ProviderResilienceGuard
from .tools import LocalToolRegistry


class ReliableMultiAgentRuntime:
    """Coordinates isolated capabilities through revisioned persisted events."""

    def __init__(
        self,
        database_path: str | Path,
        provider: DeterministicFakeProvider | None = None,
        provider_resilience_guard: ProviderResilienceGuard | None = None,
    ) -> None:
        self.store = SQLiteEventStore(database_path)
        registry = LocalToolRegistry()
        self.planner = PlannerCapability()
        self.researcher = ResearcherCapability(
            provider or DeterministicFakeProvider(),
            resilience_guard=provider_resilience_guard,
        )
        self.executor = ExecutorCapability(registry)
        self.reviewer = ReviewerCapability()

    @staticmethod
    def _require_active(state: WorkflowState) -> None:
        if state.status in TERMINAL_STATUSES:
            raise InvalidTransition(
                f"workflow {state.task_id} is terminal: {state.status.value}"
            )

    def _load_expected(self, task_id: str, expected_revision: int) -> WorkflowState:
        state = self.store.load_state(task_id)
        if state.revision != expected_revision:
            raise RevisionConflict(task_id, expected_revision, state.revision)
        self._require_active(state)
        return state

    def create_workflow(self, task_id: str, goal: str) -> WorkflowState:
        if not task_id.strip() or not goal.strip():
            raise ValueError("task_id and goal must not be empty")
        return self.store.append_event(
            task_id,
            0,
            "workflow_created",
            {"task_id": task_id, "goal": goal},
        )

    def build_plan(self, task_id: str, expected_revision: int) -> WorkflowState:
        state = self._load_expected(task_id, expected_revision)
        output = self.planner.build_plan(
            task_id,
            state.goal,
            logical_sequence=expected_revision + 1,
        )
        return self.store.append_event(
            task_id,
            expected_revision,
            "plan_created",
            {
                "steps": [step.to_dict() for step in output.steps],
                "message": output.message.to_dict(),
            },
        )

    def research_parallel(
        self,
        task_id: str,
        expected_revision: int,
        queries: list[str] | tuple[str, ...],
        timeout_seconds: float,
        cancellation_token: CancellationToken | None = None,
    ) -> WorkflowState:
        """Run read-only branches concurrently and merge once in stable branch order."""

        self._load_expected(task_id, expected_revision)
        if not queries or any(not query.strip() for query in queries):
            raise ValueError("queries must contain at least one non-empty item")
        if timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be positive")

        token = cancellation_token or CancellationToken()
        worker_count = min(8, len(queries))
        pool = ThreadPoolExecutor(
            max_workers=worker_count,
            thread_name_prefix="local_research_branch",
        )
        future_by_branch: dict[Future[ResearchOutput], str] = {}
        for index, query in enumerate(queries):
            branch_id = f"branch_{index:03d}"
            future = pool.submit(
                self.researcher.research,
                task_id,
                branch_id,
                query,
                expected_revision + 1,
                token,
                timeout_seconds,
            )
            future_by_branch[future] = branch_id

        done, not_done = wait(future_by_branch, timeout=timeout_seconds)
        if not_done:
            token.cancel("research_timeout")
            for future in not_done:
                future.cancel()
            pool.shutdown(wait=True, cancel_futures=True)
            timed_out_state = self.store.append_event(
                task_id,
                expected_revision,
                "workflow_timed_out",
                {
                    "reason": "research_timeout",
                    "timeout_seconds": timeout_seconds,
                    "completed_branch_count": len(done),
                    "cancelled_branch_count": len(not_done),
                },
            )
            raise WorkflowTimedOut(
                task_id,
                timeout_seconds,
                timed_out_state.revision,
            )

        outputs: list[ResearchOutput] = []
        branch_error: Exception | None = None
        try:
            for future in done:
                outputs.append(future.result())
        except Exception as exc:  # converted to an auditable terminal event below
            branch_error = exc
            if not isinstance(exc, ResearchCancelled):
                token.cancel("research_branch_failure")
        finally:
            pool.shutdown(wait=True, cancel_futures=True)

        if branch_error is not None:
            if isinstance(branch_error, ResearchCancelled):
                reason = token.reason
                cancelled_state = self.store.append_event(
                    task_id,
                    expected_revision,
                    "workflow_cancelled",
                    {"reason": reason},
                )
                raise WorkflowCancelled(
                    task_id,
                    reason,
                    cancelled_state.revision,
                ) from branch_error
            failed_state = self.store.append_event(
                task_id,
                expected_revision,
                "workflow_failed",
                {
                    "reason": (
                        f"research_branch_failure:{type(branch_error).__name__}"
                    )
                },
            )
            raise InvalidTransition(
                f"research branch failed at revision {failed_state.revision}: "
                f"{type(branch_error).__name__}"
            ) from branch_error

        outputs.sort(key=lambda item: item.finding.branch_id)
        return self.store.append_event(
            task_id,
            expected_revision,
            "research_merged",
            {
                "findings": [item.finding.to_dict() for item in outputs],
                "messages": [item.message.to_dict() for item in outputs],
            },
        )

    def request_approval(
        self,
        task_id: str,
        expected_revision: int,
        tool_name: str,
        arguments: Mapping[str, Any],
        idempotency_key: str,
    ) -> WorkflowState:
        self._load_expected(task_id, expected_revision)
        call, spec = self.executor.prepare_call(
            tool_name, arguments, idempotency_key
        )
        if not spec.sensitive:
            raise InvalidTransition(
                f"tool {tool_name} is not sensitive and needs no approval"
            )
        approval_id = (
            "approval_"
            + stable_hash(
                {
                    "task_id": task_id,
                    "expected_revision": expected_revision,
                    "tool_name": call.tool_name,
                    "arguments_hash": call.arguments_hash,
                    "idempotency_key": call.idempotency_key,
                }
            )[:20]
        )
        return self.store.append_event(
            task_id,
            expected_revision,
            "approval_requested",
            {
                "approval_id": approval_id,
                "tool_name": call.tool_name,
                "arguments_hash": call.arguments_hash,
                "idempotency_key": call.idempotency_key,
            },
        )

    def grant_approval(
        self,
        task_id: str,
        expected_revision: int,
        approval_id: str,
    ) -> WorkflowState:
        self._load_expected(task_id, expected_revision)
        return self.store.append_event(
            task_id,
            expected_revision,
            "approval_granted",
            {"approval_id": approval_id},
        )

    def execute_tool(
        self,
        task_id: str,
        expected_revision: int,
        tool_name: str,
        arguments: Mapping[str, Any],
        idempotency_key: str,
        approval_id: str | None = None,
    ) -> EffectOutcome:
        call, spec = self.executor.prepare_call(
            tool_name, arguments, idempotency_key
        )

        def runner(connection: Any, event_revision: int) -> dict[str, Any]:
            return self.executor.registry.execute(
                connection,
                task_id,
                event_revision,
                call,
            )

        return self.store.execute_idempotent_tool(
            task_id=task_id,
            expected_revision=expected_revision,
            call=call,
            sensitive=spec.sensitive,
            approval_id=approval_id,
            runner=runner,
        )

    def review(self, task_id: str, expected_revision: int) -> WorkflowState:
        state = self._load_expected(task_id, expected_revision)
        output = self.reviewer.review(
            state,
            logical_sequence=expected_revision + 1,
        )
        return self.store.append_event(
            task_id,
            expected_revision,
            "review_completed",
            {
                "decision": output.decision.to_dict(),
                "message": output.message.to_dict(),
            },
        )

    def add_note(
        self, task_id: str, expected_revision: int, note: str
    ) -> WorkflowState:
        self._load_expected(task_id, expected_revision)
        if not note.strip():
            raise ValueError("note must not be empty")
        return self.store.append_event(
            task_id,
            expected_revision,
            "note_added",
            {"note": note},
        )

    def cancel(
        self, task_id: str, expected_revision: int, reason: str
    ) -> WorkflowState:
        self._load_expected(task_id, expected_revision)
        if not reason.strip():
            raise ValueError("reason must not be empty")
        return self.store.append_event(
            task_id,
            expected_revision,
            "workflow_cancelled",
            {"reason": reason},
        )

    def record_timeout(
        self,
        task_id: str,
        expected_revision: int,
        reason: str,
        timeout_seconds: float,
    ) -> WorkflowState:
        """Persist a caller-owned deadline without pretending forced cancellation."""

        self._load_expected(task_id, expected_revision)
        if not reason.strip():
            raise ValueError("reason must not be empty")
        if timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be positive")
        return self.store.append_event(
            task_id,
            expected_revision,
            "workflow_timed_out",
            {"reason": reason, "timeout_seconds": timeout_seconds},
        )

    def load_state(self, task_id: str) -> WorkflowState:
        return self.store.load_state(task_id)

    def replay_and_verify(self, task_id: str) -> WorkflowState:
        return self.store.verify_checkpoint(task_id)


__all__ = [
    "ApprovalRequired",
    "CancellationToken",
    "DeterministicFakeProvider",
    "ReliableMultiAgentRuntime",
]
