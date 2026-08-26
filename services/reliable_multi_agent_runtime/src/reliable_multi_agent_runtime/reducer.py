"""Pure event reducer used by both live writes and deterministic replay."""

from __future__ import annotations

from dataclasses import replace
from typing import Any, Mapping

from .contracts import (
    AgentMessage,
    ApprovalState,
    ApprovalStatus,
    PlanStep,
    ResearchFinding,
    ReviewDecision,
    TERMINAL_STATUSES,
    ToolExecution,
    WorkflowState,
    WorkflowStatus,
)
from .errors import InvalidTransition


def _stale_approval_if_state_moves(
    state: WorkflowState,
    event_type: str,
    payload: Mapping[str, Any],
) -> WorkflowState:
    approval = state.approval
    if approval is None:
        return state

    preserves_request = (
        approval.status is ApprovalStatus.REQUESTED
        and event_type == "approval_granted"
        and payload.get("approval_id") == approval.approval_id
    )
    consumes_approval = (
        approval.status is ApprovalStatus.APPROVED
        and event_type == "tool_executed"
        and payload.get("approval_id") == approval.approval_id
    )
    if preserves_request or consumes_approval:
        return state
    if approval.status not in {ApprovalStatus.REQUESTED, ApprovalStatus.APPROVED}:
        return state

    next_status = (
        WorkflowStatus.RUNNING
        if state.status is WorkflowStatus.WAITING_APPROVAL
        else state.status
    )
    return replace(
        state,
        approval=replace(approval, status=ApprovalStatus.STALE),
        status=next_status,
    )


def reduce_event(
    state: WorkflowState | None,
    event_type: str,
    payload: Mapping[str, Any],
    new_revision: int,
) -> WorkflowState:
    """Apply one persisted event without reading clocks, files, networks, or globals."""

    if event_type == "workflow_created":
        if state is not None or new_revision != 1:
            raise InvalidTransition("workflow_created must be the first event")
        return WorkflowState(
            task_id=str(payload["task_id"]),
            goal=str(payload["goal"]),
            revision=1,
            status=WorkflowStatus.RUNNING,
        )

    if state is None:
        raise InvalidTransition(f"{event_type} cannot precede workflow_created")
    if new_revision != state.revision + 1:
        raise InvalidTransition(
            f"non-contiguous revision: {state.revision} -> {new_revision}"
        )
    if state.status in TERMINAL_STATUSES:
        raise InvalidTransition(
            f"terminal workflow {state.task_id} cannot accept {event_type}"
        )

    working = _stale_approval_if_state_moves(state, event_type, payload)

    if event_type == "plan_created":
        steps = tuple(PlanStep.from_dict(item) for item in payload["steps"])
        message = AgentMessage.from_dict(payload["message"])
        working = replace(
            working,
            plan=steps,
            messages=working.messages + (message,),
        )

    elif event_type == "research_merged":
        findings = tuple(
            ResearchFinding.from_dict(item) for item in payload["findings"]
        )
        messages = tuple(
            AgentMessage.from_dict(item) for item in payload["messages"]
        )
        working = replace(
            working,
            findings=working.findings + findings,
            messages=working.messages + messages,
        )

    elif event_type == "approval_requested":
        approval = ApprovalState(
            approval_id=str(payload["approval_id"]),
            tool_name=str(payload["tool_name"]),
            arguments_hash=str(payload["arguments_hash"]),
            idempotency_key=str(payload["idempotency_key"]),
            status=ApprovalStatus.REQUESTED,
            requested_revision=new_revision,
        )
        working = replace(
            working,
            approval=approval,
            status=WorkflowStatus.WAITING_APPROVAL,
        )

    elif event_type == "approval_granted":
        approval = working.approval
        if (
            approval is None
            or approval.approval_id != payload.get("approval_id")
            or approval.status is not ApprovalStatus.REQUESTED
            or approval.requested_revision != state.revision
        ):
            raise InvalidTransition("approval is missing, stale, or already decided")
        working = replace(
            working,
            approval=replace(
                approval,
                status=ApprovalStatus.APPROVED,
                approved_revision=new_revision,
            ),
            status=WorkflowStatus.RUNNING,
        )

    elif event_type == "tool_executed":
        execution = ToolExecution.from_dict(payload["execution"])
        if execution.event_revision != new_revision:
            raise InvalidTransition("tool execution revision does not match event")
        message = AgentMessage.from_dict(payload["message"])
        approval = working.approval
        approval_id = payload.get("approval_id")
        if approval_id is not None:
            if (
                approval is None
                or approval.approval_id != approval_id
                or approval.status is not ApprovalStatus.APPROVED
                or approval.approved_revision != state.revision
            ):
                raise InvalidTransition("tool execution has no current approval")
            approval = replace(approval, status=ApprovalStatus.CONSUMED)
        working = replace(
            working,
            executions=working.executions + (execution,),
            messages=working.messages + (message,),
            approval=approval,
            status=WorkflowStatus.RUNNING,
        )

    elif event_type == "review_completed":
        decision = ReviewDecision.from_dict(payload["decision"])
        message = AgentMessage.from_dict(payload["message"])
        working = replace(
            working,
            review=decision,
            messages=working.messages + (message,),
            status=(
                WorkflowStatus.COMPLETED
                if decision.accepted
                else WorkflowStatus.RUNNING
            ),
            terminal_reason=("review_accepted" if decision.accepted else None),
        )

    elif event_type == "note_added":
        working = replace(working, notes=working.notes + (str(payload["note"]),))

    elif event_type == "workflow_timed_out":
        working = replace(
            working,
            status=WorkflowStatus.TIMED_OUT,
            terminal_reason=str(payload["reason"]),
        )

    elif event_type == "workflow_cancelled":
        working = replace(
            working,
            status=WorkflowStatus.CANCELLED,
            terminal_reason=str(payload["reason"]),
        )

    elif event_type == "workflow_failed":
        working = replace(
            working,
            status=WorkflowStatus.FAILED,
            terminal_reason=str(payload["reason"]),
        )

    else:
        raise InvalidTransition(f"unknown event type: {event_type}")

    return replace(working, revision=new_revision)

