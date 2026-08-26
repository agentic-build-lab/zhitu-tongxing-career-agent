"""Typed contracts shared by every role and persistence boundary."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from enum import Enum
from typing import Any, Mapping


JsonObject = dict[str, Any]


def canonical_json(value: Any) -> str:
    """Return the only JSON representation used in hashes and persisted events."""

    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def stable_hash(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


class AgentRole(str, Enum):
    PLANNER = "planner"
    RESEARCHER = "researcher"
    EXECUTOR = "executor"
    REVIEWER = "reviewer"
    SYSTEM = "system"


class WorkflowStatus(str, Enum):
    RUNNING = "running"
    WAITING_APPROVAL = "waiting_approval"
    COMPLETED = "completed"
    CANCELLED = "cancelled"
    TIMED_OUT = "timed_out"
    FAILED = "failed"


class ApprovalStatus(str, Enum):
    REQUESTED = "requested"
    APPROVED = "approved"
    CONSUMED = "consumed"
    STALE = "stale"


TERMINAL_STATUSES = frozenset(
    {
        WorkflowStatus.COMPLETED,
        WorkflowStatus.CANCELLED,
        WorkflowStatus.TIMED_OUT,
        WorkflowStatus.FAILED,
    }
)


@dataclass(frozen=True, slots=True)
class AgentMessage:
    message_id: str
    role: AgentRole
    capability: str
    kind: str
    payload: JsonObject
    read_only: bool
    logical_sequence: int

    def to_dict(self) -> JsonObject:
        return {
            "message_id": self.message_id,
            "role": self.role.value,
            "capability": self.capability,
            "kind": self.kind,
            "payload": self.payload,
            "read_only": self.read_only,
            "logical_sequence": self.logical_sequence,
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "AgentMessage":
        return cls(
            message_id=str(value["message_id"]),
            role=AgentRole(value["role"]),
            capability=str(value["capability"]),
            kind=str(value["kind"]),
            payload=dict(value["payload"]),
            read_only=bool(value["read_only"]),
            logical_sequence=int(value["logical_sequence"]),
        )


@dataclass(frozen=True, slots=True)
class PlanStep:
    step_id: str
    owner: AgentRole
    objective: str
    completion_signal: str

    def to_dict(self) -> JsonObject:
        return {
            "step_id": self.step_id,
            "owner": self.owner.value,
            "objective": self.objective,
            "completion_signal": self.completion_signal,
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "PlanStep":
        return cls(
            step_id=str(value["step_id"]),
            owner=AgentRole(value["owner"]),
            objective=str(value["objective"]),
            completion_signal=str(value["completion_signal"]),
        )


@dataclass(frozen=True, slots=True)
class ResearchFinding:
    branch_id: str
    query: str
    facts: tuple[str, ...]
    citations: tuple[str, ...]

    def to_dict(self) -> JsonObject:
        return {
            "branch_id": self.branch_id,
            "query": self.query,
            "facts": list(self.facts),
            "citations": list(self.citations),
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "ResearchFinding":
        return cls(
            branch_id=str(value["branch_id"]),
            query=str(value["query"]),
            facts=tuple(str(item) for item in value["facts"]),
            citations=tuple(str(item) for item in value["citations"]),
        )


@dataclass(frozen=True, slots=True)
class ToolCall:
    tool_name: str
    arguments: JsonObject
    idempotency_key: str

    @property
    def arguments_hash(self) -> str:
        return stable_hash(self.arguments)

    def to_dict(self) -> JsonObject:
        return {
            "tool_name": self.tool_name,
            "arguments": self.arguments,
            "idempotency_key": self.idempotency_key,
        }


@dataclass(frozen=True, slots=True)
class ToolExecution:
    execution_id: str
    tool_name: str
    arguments_hash: str
    idempotency_key: str
    result: JsonObject
    event_revision: int

    def to_dict(self) -> JsonObject:
        return {
            "execution_id": self.execution_id,
            "tool_name": self.tool_name,
            "arguments_hash": self.arguments_hash,
            "idempotency_key": self.idempotency_key,
            "result": self.result,
            "event_revision": self.event_revision,
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "ToolExecution":
        return cls(
            execution_id=str(value["execution_id"]),
            tool_name=str(value["tool_name"]),
            arguments_hash=str(value["arguments_hash"]),
            idempotency_key=str(value["idempotency_key"]),
            result=dict(value["result"]),
            event_revision=int(value["event_revision"]),
        )


@dataclass(frozen=True, slots=True)
class ReviewDecision:
    accepted: bool
    reasons: tuple[str, ...]
    checked_execution_ids: tuple[str, ...]

    def to_dict(self) -> JsonObject:
        return {
            "accepted": self.accepted,
            "reasons": list(self.reasons),
            "checked_execution_ids": list(self.checked_execution_ids),
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "ReviewDecision":
        return cls(
            accepted=bool(value["accepted"]),
            reasons=tuple(str(item) for item in value["reasons"]),
            checked_execution_ids=tuple(
                str(item) for item in value["checked_execution_ids"]
            ),
        )


@dataclass(frozen=True, slots=True)
class ApprovalState:
    approval_id: str
    tool_name: str
    arguments_hash: str
    idempotency_key: str
    status: ApprovalStatus
    requested_revision: int
    approved_revision: int | None = None

    def to_dict(self) -> JsonObject:
        return {
            "approval_id": self.approval_id,
            "tool_name": self.tool_name,
            "arguments_hash": self.arguments_hash,
            "idempotency_key": self.idempotency_key,
            "status": self.status.value,
            "requested_revision": self.requested_revision,
            "approved_revision": self.approved_revision,
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "ApprovalState":
        approved_revision = value.get("approved_revision")
        return cls(
            approval_id=str(value["approval_id"]),
            tool_name=str(value["tool_name"]),
            arguments_hash=str(value["arguments_hash"]),
            idempotency_key=str(value["idempotency_key"]),
            status=ApprovalStatus(value["status"]),
            requested_revision=int(value["requested_revision"]),
            approved_revision=(
                int(approved_revision) if approved_revision is not None else None
            ),
        )


@dataclass(frozen=True, slots=True)
class WorkflowState:
    task_id: str
    goal: str
    revision: int
    status: WorkflowStatus
    messages: tuple[AgentMessage, ...] = ()
    plan: tuple[PlanStep, ...] = ()
    findings: tuple[ResearchFinding, ...] = ()
    executions: tuple[ToolExecution, ...] = ()
    review: ReviewDecision | None = None
    approval: ApprovalState | None = None
    notes: tuple[str, ...] = ()
    terminal_reason: str | None = None

    def to_dict(self) -> JsonObject:
        return {
            "task_id": self.task_id,
            "goal": self.goal,
            "revision": self.revision,
            "status": self.status.value,
            "messages": [item.to_dict() for item in self.messages],
            "plan": [item.to_dict() for item in self.plan],
            "findings": [item.to_dict() for item in self.findings],
            "executions": [item.to_dict() for item in self.executions],
            "review": self.review.to_dict() if self.review else None,
            "approval": self.approval.to_dict() if self.approval else None,
            "notes": list(self.notes),
            "terminal_reason": self.terminal_reason,
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "WorkflowState":
        review = value.get("review")
        approval = value.get("approval")
        return cls(
            task_id=str(value["task_id"]),
            goal=str(value["goal"]),
            revision=int(value["revision"]),
            status=WorkflowStatus(value["status"]),
            messages=tuple(
                AgentMessage.from_dict(item) for item in value.get("messages", [])
            ),
            plan=tuple(PlanStep.from_dict(item) for item in value.get("plan", [])),
            findings=tuple(
                ResearchFinding.from_dict(item) for item in value.get("findings", [])
            ),
            executions=tuple(
                ToolExecution.from_dict(item)
                for item in value.get("executions", [])
            ),
            review=ReviewDecision.from_dict(review) if review else None,
            approval=ApprovalState.from_dict(approval) if approval else None,
            notes=tuple(str(item) for item in value.get("notes", [])),
            terminal_reason=(
                str(value["terminal_reason"])
                if value.get("terminal_reason") is not None
                else None
            ),
        )


@dataclass(frozen=True, slots=True)
class EffectOutcome:
    state: WorkflowState
    result: JsonObject
    execution_id: str
    execution_revision: int
    deduplicated: bool

