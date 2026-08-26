from __future__ import annotations

import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path


SERVICE_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SERVICE_ROOT / "src"))

from reliable_multi_agent_runtime import (  # noqa: E402
    BoundedWorkflowExecutor,
    DeterministicFakeProvider,
    ExecutionStatus,
    ReliableMultiAgentRuntime,
    WorkflowStatus,
)


def wait_until(predicate, timeout_seconds: float = 1.0) -> None:
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.002)
    raise AssertionError("condition was not reached before timeout")


class BoundedWorkflowExecutorTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.database_path = Path(self.temporary_directory.name) / "runtime.sqlite"
        self.runtime = ReliableMultiAgentRuntime(self.database_path)

    def tearDown(self) -> None:
        self.temporary_directory.cleanup()

    def test_max_in_flight_is_never_exceeded(self) -> None:
        release = threading.Event()
        counter_lock = threading.Lock()
        active = 0
        observed_peak = 0

        def blocking_operation(context):
            nonlocal active, observed_peak
            context.checkpoint()
            with counter_lock:
                active += 1
                observed_peak = max(observed_peak, active)
            try:
                self.assertTrue(release.wait(timeout=1.0))
                context.checkpoint()
                return {"ok": True}
            finally:
                with counter_lock:
                    active -= 1

        executor = BoundedWorkflowExecutor(2, 4)
        try:
            tickets = [
                executor.submit(
                    f"bounded_{index}",
                    blocking_operation,
                    deadline_seconds=2.0,
                )
                for index in range(2)
            ]
            wait_until(
                lambda: executor.stats_snapshot()["current_in_flight"] == 2
            )
            tickets.extend(
                executor.submit(
                    f"bounded_{index}",
                    blocking_operation,
                    deadline_seconds=2.0,
                )
                for index in range(2, 6)
            )
            self.assertTrue(all(ticket.accepted for ticket in tickets))
            self.assertLessEqual(
                executor.stats_snapshot()["peak_queue_depth"], 4
            )
            release.set()
            results = [ticket.future.result(timeout=2.0) for ticket in tickets]
        finally:
            release.set()
            executor.shutdown()

        self.assertEqual(observed_peak, 2)
        self.assertTrue(
            all(result.status is ExecutionStatus.SUCCESS for result in results)
        )
        stats = executor.stats_snapshot()
        self.assertEqual(stats["peak_in_flight"], 2)
        self.assertEqual(stats["current_in_flight"], 0)
        self.assertEqual(stats["current_queue_depth"], 0)

    def test_full_waiting_queue_rejects_immediately(self) -> None:
        release = threading.Event()

        def blocking_operation(context):
            self.assertTrue(release.wait(timeout=1.0))
            context.checkpoint()
            return {"ok": True}

        executor = BoundedWorkflowExecutor(1, 1)
        try:
            running = executor.submit(
                "running", blocking_operation, deadline_seconds=2.0
            )
            wait_until(
                lambda: executor.stats_snapshot()["current_in_flight"] == 1
            )
            queued = executor.submit(
                "queued", blocking_operation, deadline_seconds=2.0
            )
            started = time.monotonic()
            rejected = executor.submit(
                "rejected", blocking_operation, deadline_seconds=2.0
            )
            rejection_elapsed = time.monotonic() - started

            self.assertTrue(running.accepted)
            self.assertTrue(queued.accepted)
            self.assertFalse(rejected.accepted)
            rejected_result = rejected.future.result(timeout=0.1)
            self.assertEqual(rejected_result.status, ExecutionStatus.REJECTED)
            self.assertEqual(rejected_result.reason, "waiting_queue_full")
            self.assertLess(rejection_elapsed, 0.1)
            release.set()
            self.assertEqual(
                running.future.result(timeout=2.0).status,
                ExecutionStatus.SUCCESS,
            )
            self.assertEqual(
                queued.future.result(timeout=2.0).status,
                ExecutionStatus.SUCCESS,
            )
        finally:
            release.set()
            executor.shutdown()

        stats = executor.stats_snapshot()
        self.assertEqual(stats["rejected_overload"], 1)
        self.assertEqual(stats["peak_queue_depth"], 1)

    def test_queued_deadline_and_cancellation_do_not_start_operations(self) -> None:
        release = threading.Event()
        called = {"deadline": 0, "cancel": 0}

        def occupying_operation(context):
            self.assertTrue(release.wait(timeout=1.0))
            return {"ok": True}

        def deadline_operation(context):
            called["deadline"] += 1
            return {"unexpected": True}

        def cancelled_operation(context):
            called["cancel"] += 1
            return {"unexpected": True}

        executor = BoundedWorkflowExecutor(1, 2)
        try:
            occupying = executor.submit(
                "occupying", occupying_operation, deadline_seconds=2.0
            )
            wait_until(
                lambda: executor.stats_snapshot()["current_in_flight"] == 1
            )
            deadline_ticket = executor.submit(
                "deadline", deadline_operation, deadline_seconds=0.02
            )
            cancelled_ticket = executor.submit(
                "cancelled", cancelled_operation, deadline_seconds=1.0
            )
            cancelled_ticket.cancel("test_queue_cancel")
            time.sleep(0.04)
            release.set()

            self.assertEqual(
                occupying.future.result(timeout=2.0).status,
                ExecutionStatus.SUCCESS,
            )
            self.assertEqual(
                deadline_ticket.future.result(timeout=2.0).status,
                ExecutionStatus.TIMED_OUT,
            )
            self.assertEqual(
                cancelled_ticket.future.result(timeout=2.0).status,
                ExecutionStatus.CANCELLED,
            )
        finally:
            release.set()
            executor.shutdown()

        self.assertEqual(called, {"deadline": 0, "cancel": 0})

    def test_running_operation_observes_cooperative_deadline(self) -> None:
        executor = BoundedWorkflowExecutor(1, 1)
        try:
            ticket = executor.submit(
                "cooperative_deadline",
                lambda context: (context.sleep(0.2), {"unexpected": True})[1],
                deadline_seconds=0.02,
            )
            result = ticket.future.result(timeout=1.0)
        finally:
            executor.shutdown()

        self.assertEqual(result.status, ExecutionStatus.TIMED_OUT)
        self.assertEqual(result.error_type, "DeadlineExceeded")
        self.assertEqual(executor.stats_snapshot()["timed_out"], 1)

    def test_terminal_workflows_remain_replay_complete(self) -> None:
        slow_runtime = ReliableMultiAgentRuntime(
            self.database_path,
            provider=DeterministicFakeProvider(delays_seconds={"slow": 0.2}),
        )

        def complete_operation(context):
            state = self.runtime.create_workflow("terminal_complete", "complete")
            state = self.runtime.build_plan("terminal_complete", state.revision)
            state = self.runtime.research_parallel(
                "terminal_complete",
                state.revision,
                ["event_sourcing"],
                timeout_seconds=context.remaining_seconds,
                cancellation_token=context.cancellation_token,
            )
            outcome = self.runtime.execute_tool(
                "terminal_complete",
                state.revision,
                "lookup_fixture",
                {"fixture_key": "local_demo"},
                "terminal_complete_effect",
            )
            state = self.runtime.review(
                "terminal_complete", outcome.state.revision
            )
            replayed = self.runtime.replay_and_verify("terminal_complete")
            return {"replay_verified": state.to_dict() == replayed.to_dict()}

        def timeout_operation(context):
            state = slow_runtime.create_workflow("terminal_timeout", "timeout")
            slow_runtime.research_parallel(
                "terminal_timeout",
                state.revision,
                ["slow"],
                timeout_seconds=0.01,
                cancellation_token=context.cancellation_token,
            )
            return {"unexpected": True}

        def cancel_operation(context):
            state = self.runtime.create_workflow("terminal_cancel", "cancel")
            context.cancellation_token.cancel("test_running_cancel")
            self.runtime.research_parallel(
                "terminal_cancel",
                state.revision,
                ["event_sourcing"],
                timeout_seconds=1.0,
                cancellation_token=context.cancellation_token,
            )
            return {"unexpected": True}

        executor = BoundedWorkflowExecutor(3, 3)
        try:
            tickets = [
                executor.submit(
                    "terminal_complete", complete_operation, deadline_seconds=2.0
                ),
                executor.submit(
                    "terminal_timeout", timeout_operation, deadline_seconds=2.0
                ),
                executor.submit(
                    "terminal_cancel", cancel_operation, deadline_seconds=2.0
                ),
            ]
            results = [ticket.future.result(timeout=3.0) for ticket in tickets]
        finally:
            executor.shutdown()

        self.assertEqual(
            [result.status for result in results],
            [
                ExecutionStatus.SUCCESS,
                ExecutionStatus.TIMED_OUT,
                ExecutionStatus.CANCELLED,
            ],
        )
        expected_statuses = {
            "terminal_complete": WorkflowStatus.COMPLETED,
            "terminal_timeout": WorkflowStatus.TIMED_OUT,
            "terminal_cancel": WorkflowStatus.CANCELLED,
        }
        for task_id, expected_status in expected_statuses.items():
            state = self.runtime.load_state(task_id)
            replayed = self.runtime.replay_and_verify(task_id)
            self.assertEqual(state.status, expected_status)
            self.assertEqual(state.to_dict(), replayed.to_dict())
            events = self.runtime.store.list_events(task_id)
            self.assertEqual(len(events), state.revision)


if __name__ == "__main__":
    unittest.main()
