"""Domain errors for the local reliability kernel."""

from __future__ import annotations

from dataclasses import dataclass


class RuntimeKernelError(Exception):
    """Base class for expected runtime failures."""


class WorkflowNotFound(RuntimeKernelError):
    pass


class WorkflowAlreadyExists(RuntimeKernelError):
    pass


@dataclass(slots=True)
class RevisionConflict(RuntimeKernelError):
    task_id: str
    expected_revision: int
    actual_revision: int

    def __str__(self) -> str:
        return (
            f"revision conflict for {self.task_id}: expected "
            f"{self.expected_revision}, actual {self.actual_revision}"
        )


class InvalidTransition(RuntimeKernelError):
    pass


class UnknownTool(RuntimeKernelError):
    pass


class InvalidToolArguments(RuntimeKernelError):
    pass


class ApprovalRequired(RuntimeKernelError):
    pass


class ApprovalStale(RuntimeKernelError):
    pass


class IdempotencyKeyReuse(RuntimeKernelError):
    pass


class EventChainCorrupted(RuntimeKernelError):
    pass


class CheckpointMismatch(RuntimeKernelError):
    pass


class ResearchCancelled(RuntimeKernelError):
    pass


@dataclass(slots=True)
class WorkflowTimedOut(RuntimeKernelError):
    task_id: str
    timeout_seconds: float
    resulting_revision: int

    def __str__(self) -> str:
        return (
            f"workflow {self.task_id} timed out after {self.timeout_seconds:.3f}s "
            f"at revision {self.resulting_revision}"
        )


@dataclass(slots=True)
class WorkflowCancelled(RuntimeKernelError):
    task_id: str
    reason: str
    resulting_revision: int

    def __str__(self) -> str:
        return (
            f"workflow {self.task_id} was cancelled at revision "
            f"{self.resulting_revision}: {self.reason}"
        )

