"""Bounded, cooperative local workflow execution with overload evidence.

This module deliberately implements a single-process admission boundary.  It is
not a distributed scheduler and it does not make a production throughput or SLA
claim.  A fixed number of worker threads pull from a finite ``queue.Queue``;
when that queue is full, submission is rejected immediately and counted.
"""

from __future__ import annotations

import queue
import sqlite3
import threading
import time
from concurrent.futures import Future
from dataclasses import dataclass
from enum import Enum
from typing import Any, Callable, Mapping

from .capabilities import CancellationToken
from .errors import WorkflowCancelled, WorkflowTimedOut


class ExecutionStatus(str, Enum):
    """Machine-readable terminal status for one submitted local operation."""

    SUCCESS = "success"
    REJECTED = "rejected"
    TIMED_OUT = "timed_out"
    CANCELLED = "cancelled"
    ERROR = "error"


class DeadlineExceeded(RuntimeError):
    """Raised when cooperative work observes its submission deadline."""


class ExecutionCancelled(RuntimeError):
    """Raised when cooperative work observes caller cancellation."""


@dataclass(frozen=True, slots=True)
class ExecutionContext:
    """Deadline and cancellation state passed to an admitted operation.

    The executor cannot safely pre-empt arbitrary Python code.  Operations must
    call :meth:`checkpoint` between bounded steps, use :meth:`sleep` for local
    injected waits, and pass ``cancellation_token`` to cooperative capabilities.
    """

    task_id: str
    submitted_at: float
    deadline_at: float
    cancellation_token: CancellationToken

    @property
    def remaining_seconds(self) -> float:
        return max(0.0, self.deadline_at - time.monotonic())

    def checkpoint(self) -> None:
        if time.monotonic() >= self.deadline_at:
            self.cancellation_token.cancel("executor_deadline_exceeded")
            raise DeadlineExceeded(
                f"submission deadline exceeded for {self.task_id}"
            )
        if self.cancellation_token.is_cancelled:
            raise ExecutionCancelled(self.cancellation_token.reason)

    def sleep(self, seconds: float, poll_interval: float = 0.005) -> None:
        """Cooperatively wait while continuing to observe deadline/cancel."""

        if seconds < 0:
            raise ValueError("seconds must not be negative")
        if poll_interval <= 0:
            raise ValueError("poll_interval must be positive")
        wake_at = time.monotonic() + seconds
        while True:
            self.checkpoint()
            remaining = wake_at - time.monotonic()
            if remaining <= 0:
                return
            time.sleep(min(poll_interval, remaining, self.remaining_seconds))


@dataclass(frozen=True, slots=True)
class ExecutionResult:
    """Observed result for one submission, including queue and run timings."""

    task_id: str
    status: ExecutionStatus
    submitted_at: float
    started_at: float | None
    finished_at: float
    queue_wait_ms: float
    run_ms: float
    latency_ms: float
    output: dict[str, Any] | None = None
    reason: str | None = None
    error_type: str | None = None
    sqlite_lock_error: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "status": self.status.value,
            "submitted_at_monotonic": self.submitted_at,
            "started_at_monotonic": self.started_at,
            "finished_at_monotonic": self.finished_at,
            "queue_wait_ms": round(self.queue_wait_ms, 6),
            "run_ms": round(self.run_ms, 6),
            "latency_ms": round(self.latency_ms, 6),
            "output": self.output,
            "reason": self.reason,
            "error_type": self.error_type,
            "sqlite_lock_error": self.sqlite_lock_error,
        }


@dataclass(frozen=True, slots=True)
class ExecutionTicket:
    """Submission handle with explicit admission and cooperative cancellation."""

    task_id: str
    accepted: bool
    future: Future[ExecutionResult]
    cancellation_token: CancellationToken

    def cancel(self, reason: str = "cancelled_by_caller") -> None:
        self.cancellation_token.cancel(reason)


Operation = Callable[[ExecutionContext], Mapping[str, Any] | None]


@dataclass(frozen=True, slots=True)
class _WorkItem:
    task_id: str
    operation: Operation
    submitted_at: float
    deadline_at: float
    cancellation_token: CancellationToken
    future: Future[ExecutionResult]


_STOP = object()


class BoundedWorkflowExecutor:
    """Run local operations with fixed in-flight and finite queue limits.

    ``max_in_flight`` is implemented by the fixed worker count.
    ``max_waiting_queue`` is the exact maximum number of not-yet-started items.
    Submission uses ``put_nowait`` so overload is rejected rather than hidden by
    a growing queue or a blocking caller.
    """

    def __init__(self, max_in_flight: int, max_waiting_queue: int) -> None:
        if max_in_flight <= 0:
            raise ValueError("max_in_flight must be positive")
        if max_waiting_queue <= 0:
            raise ValueError("max_waiting_queue must be positive")
        self.max_in_flight = max_in_flight
        self.max_waiting_queue = max_waiting_queue
        self._queue: queue.Queue[_WorkItem | object] = queue.Queue(
            maxsize=max_waiting_queue
        )
        self._lock = threading.Lock()
        self._accepting = True
        self._stats: dict[str, int] = {
            "submitted": 0,
            "admitted": 0,
            "rejected_overload": 0,
            "started": 0,
            "finished_admitted": 0,
            "succeeded": 0,
            "timed_out": 0,
            "cancelled": 0,
            "errored": 0,
            "sqlite_lock_errors": 0,
            "current_in_flight": 0,
            "current_queue_depth": 0,
            "peak_in_flight": 0,
            "peak_queue_depth": 0,
        }
        self._workers = [
            threading.Thread(
                target=self._worker_loop,
                name=f"bounded_workflow_{index:02d}",
                daemon=True,
            )
            for index in range(max_in_flight)
        ]
        for worker in self._workers:
            worker.start()

    @staticmethod
    def _is_sqlite_lock_error(exc: BaseException) -> bool:
        return isinstance(exc, sqlite3.OperationalError) and any(
            marker in str(exc).lower() for marker in ("locked", "busy")
        )

    @staticmethod
    def _result(
        item: _WorkItem,
        status: ExecutionStatus,
        *,
        started_at: float | None,
        output: Mapping[str, Any] | None = None,
        reason: str | None = None,
        error_type: str | None = None,
        sqlite_lock_error: bool = False,
    ) -> ExecutionResult:
        finished_at = time.monotonic()
        queue_end = started_at if started_at is not None else finished_at
        run_ms = (
            max(0.0, finished_at - started_at) * 1000.0
            if started_at is not None
            else 0.0
        )
        return ExecutionResult(
            task_id=item.task_id,
            status=status,
            submitted_at=item.submitted_at,
            started_at=started_at,
            finished_at=finished_at,
            queue_wait_ms=max(0.0, queue_end - item.submitted_at) * 1000.0,
            run_ms=run_ms,
            latency_ms=max(0.0, finished_at - item.submitted_at) * 1000.0,
            output=dict(output) if output is not None else None,
            reason=reason,
            error_type=error_type,
            sqlite_lock_error=sqlite_lock_error,
        )

    def submit(
        self,
        task_id: str,
        operation: Operation,
        *,
        deadline_seconds: float,
        cancellation_token: CancellationToken | None = None,
    ) -> ExecutionTicket:
        """Try one non-blocking admission and return a machine-readable ticket."""

        if not task_id.strip():
            raise ValueError("task_id must not be empty")
        if deadline_seconds <= 0:
            raise ValueError("deadline_seconds must be positive")
        token = cancellation_token or CancellationToken()
        future: Future[ExecutionResult] = Future()
        submitted_at = time.monotonic()
        item = _WorkItem(
            task_id=task_id,
            operation=operation,
            submitted_at=submitted_at,
            deadline_at=submitted_at + deadline_seconds,
            cancellation_token=token,
            future=future,
        )
        with self._lock:
            if not self._accepting:
                raise RuntimeError("bounded executor is closed")
            self._stats["submitted"] += 1
            try:
                self._queue.put_nowait(item)
            except queue.Full:
                accepted = False
                self._stats["rejected_overload"] += 1
            else:
                accepted = True
                self._stats["admitted"] += 1
                queue_depth = self._queue.qsize()
                self._stats["current_queue_depth"] = queue_depth
                self._stats["peak_queue_depth"] = max(
                    self._stats["peak_queue_depth"], queue_depth
                )
        if not accepted:
            result = self._result(
                item,
                ExecutionStatus.REJECTED,
                started_at=None,
                reason="waiting_queue_full",
            )
            future.set_result(result)
            return ExecutionTicket(task_id, False, future, token)
        return ExecutionTicket(task_id, True, future, token)

    def _worker_loop(self) -> None:
        while True:
            queued_item = self._queue.get()
            if queued_item is _STOP:
                self._queue.task_done()
                return
            item = queued_item
            assert isinstance(item, _WorkItem)
            with self._lock:
                self._stats["current_queue_depth"] = self._queue.qsize()
            try:
                self._run_item(item)
            finally:
                self._queue.task_done()

    def _run_item(self, item: _WorkItem) -> None:
        now = time.monotonic()
        if now >= item.deadline_at:
            item.cancellation_token.cancel("executor_deadline_exceeded_in_queue")
            result = self._result(
                item,
                ExecutionStatus.TIMED_OUT,
                started_at=None,
                reason="deadline_exceeded_before_start",
            )
            self._finish(item, result, started=False)
            return
        if item.cancellation_token.is_cancelled:
            result = self._result(
                item,
                ExecutionStatus.CANCELLED,
                started_at=None,
                reason=item.cancellation_token.reason,
            )
            self._finish(item, result, started=False)
            return

        started_at = time.monotonic()
        with self._lock:
            self._stats["started"] += 1
            self._stats["current_in_flight"] += 1
            self._stats["peak_in_flight"] = max(
                self._stats["peak_in_flight"],
                self._stats["current_in_flight"],
            )
        context = ExecutionContext(
            task_id=item.task_id,
            submitted_at=item.submitted_at,
            deadline_at=item.deadline_at,
            cancellation_token=item.cancellation_token,
        )
        try:
            output = item.operation(context)
            if time.monotonic() >= item.deadline_at:
                item.cancellation_token.cancel("executor_deadline_exceeded")
                result = self._result(
                    item,
                    ExecutionStatus.TIMED_OUT,
                    started_at=started_at,
                    output=output,
                    reason="deadline_exceeded_before_result",
                )
            elif item.cancellation_token.is_cancelled:
                status = (
                    ExecutionStatus.TIMED_OUT
                    if item.cancellation_token.reason.startswith(
                        "executor_deadline_exceeded"
                    )
                    else ExecutionStatus.CANCELLED
                )
                result = self._result(
                    item,
                    status,
                    started_at=started_at,
                    output=output,
                    reason=item.cancellation_token.reason,
                )
            else:
                result = self._result(
                    item,
                    ExecutionStatus.SUCCESS,
                    started_at=started_at,
                    output=output,
                )
        except (DeadlineExceeded, WorkflowTimedOut) as exc:
            result = self._result(
                item,
                ExecutionStatus.TIMED_OUT,
                started_at=started_at,
                reason=str(exc),
                error_type=type(exc).__name__,
            )
        except (ExecutionCancelled, WorkflowCancelled) as exc:
            reason = item.cancellation_token.reason
            status = (
                ExecutionStatus.TIMED_OUT
                if reason.startswith("executor_deadline_exceeded")
                else ExecutionStatus.CANCELLED
            )
            result = self._result(
                item,
                status,
                started_at=started_at,
                reason=str(exc),
                error_type=type(exc).__name__,
            )
        except Exception as exc:  # captured as benchmark/test evidence
            lock_error = self._is_sqlite_lock_error(exc)
            result = self._result(
                item,
                ExecutionStatus.ERROR,
                started_at=started_at,
                reason=str(exc),
                error_type=type(exc).__name__,
                sqlite_lock_error=lock_error,
            )
        self._finish(item, result, started=True)

    def _finish(
        self,
        item: _WorkItem,
        result: ExecutionResult,
        *,
        started: bool,
    ) -> None:
        with self._lock:
            if started:
                self._stats["current_in_flight"] -= 1
            self._stats["finished_admitted"] += 1
            counter = {
                ExecutionStatus.SUCCESS: "succeeded",
                ExecutionStatus.TIMED_OUT: "timed_out",
                ExecutionStatus.CANCELLED: "cancelled",
                ExecutionStatus.ERROR: "errored",
            }.get(result.status)
            if counter is not None:
                self._stats[counter] += 1
            if result.sqlite_lock_error:
                self._stats["sqlite_lock_errors"] += 1
        item.future.set_result(result)

    def stats_snapshot(self) -> dict[str, int | float]:
        """Return a consistent snapshot of admission/backpressure counters."""

        with self._lock:
            stats: dict[str, int | float] = dict(self._stats)
        submitted = int(stats["submitted"])
        stats.update(
            {
                "max_in_flight": self.max_in_flight,
                "max_waiting_queue": self.max_waiting_queue,
                "overload_rejection_rate": (
                    int(stats["rejected_overload"]) / submitted
                    if submitted
                    else 0.0
                ),
            }
        )
        return stats

    def shutdown(self) -> None:
        """Stop admission, drain admitted work, and join all local workers."""

        with self._lock:
            if not self._accepting:
                return
            self._accepting = False
        self._queue.join()
        for _worker in self._workers:
            self._queue.put(_STOP)
        for worker in self._workers:
            worker.join()

    def __enter__(self) -> "BoundedWorkflowExecutor":
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.shutdown()


__all__ = [
    "BoundedWorkflowExecutor",
    "DeadlineExceeded",
    "ExecutionCancelled",
    "ExecutionContext",
    "ExecutionResult",
    "ExecutionStatus",
    "ExecutionTicket",
]
