from __future__ import annotations

import sys
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier


SERVICE_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SERVICE_ROOT / "src"))

from reliable_multi_agent_runtime import (  # noqa: E402
    AgentRole,
    ApprovalStale,
    ApprovalStatus,
    CancellationToken,
    DeterministicFakeProvider,
    ReliableMultiAgentRuntime,
    RevisionConflict,
    WorkflowCancelled,
    WorkflowStatus,
    WorkflowTimedOut,
)


class ReliableMultiAgentRuntimeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.database_path = Path(self.temporary_directory.name) / "runtime.sqlite"
        self.runtime = ReliableMultiAgentRuntime(self.database_path)

    def tearDown(self) -> None:
        self.temporary_directory.cleanup()

    def test_concurrent_compare_and_swap_allows_one_writer(self) -> None:
        state = self.runtime.create_workflow("cas_task", "prove CAS")
        start_barrier = Barrier(3)

        def mutate(note: str) -> tuple[str, int]:
            start_barrier.wait()
            try:
                updated = self.runtime.add_note(
                    "cas_task", state.revision, note
                )
                return "committed", updated.revision
            except RevisionConflict as exc:
                return "conflict", exc.actual_revision

        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(mutate, "writer_a")
            second = pool.submit(mutate, "writer_b")
            start_barrier.wait()
            outcomes = [first.result(), second.result()]

        self.assertEqual(
            sorted(item[0] for item in outcomes), ["committed", "conflict"]
        )
        current = self.runtime.load_state("cas_task")
        self.assertEqual(current.revision, 2)
        self.assertEqual(len(current.notes), 1)

    def test_duplicate_sensitive_effect_is_returned_not_executed_twice(self) -> None:
        state = self.runtime.create_workflow("effect_task", "prove idempotency")
        arguments = {"record_key": "result", "value": {"answer": 42}}
        state = self.runtime.request_approval(
            "effect_task",
            state.revision,
            "write_audit_record",
            arguments,
            "effect_001",
        )
        self.assertIsNotNone(state.approval)
        approval_id = state.approval.approval_id  # type: ignore[union-attr]
        state = self.runtime.grant_approval(
            "effect_task", state.revision, approval_id
        )

        first = self.runtime.execute_tool(
            "effect_task",
            state.revision,
            "write_audit_record",
            arguments,
            "effect_001",
            approval_id,
        )
        retry = self.runtime.execute_tool(
            "effect_task",
            state.revision,
            "write_audit_record",
            arguments,
            "effect_001",
            approval_id,
        )

        self.assertFalse(first.deduplicated)
        self.assertTrue(retry.deduplicated)
        self.assertEqual(first.execution_id, retry.execution_id)
        self.assertEqual(first.result, retry.result)
        self.assertEqual(first.state.revision, retry.state.revision)
        self.assertEqual(self.runtime.store.count_effects("effect_task"), 1)
        self.assertEqual(self.runtime.store.count_demo_records("effect_task"), 1)
        event_types = [
            item["event_type"]
            for item in self.runtime.store.list_events("effect_task")
        ]
        self.assertEqual(event_types.count("tool_executed"), 1)

    def test_research_timeout_cancels_branches_without_partial_merge(self) -> None:
        provider = DeterministicFakeProvider(delays_seconds={"slow": 0.25})
        runtime = ReliableMultiAgentRuntime(self.database_path, provider=provider)
        state = runtime.create_workflow("timeout_task", "prove timeout")

        started = time.monotonic()
        with self.assertRaises(WorkflowTimedOut):
            runtime.research_parallel(
                "timeout_task",
                state.revision,
                ["slow", "event_sourcing"],
                timeout_seconds=0.02,
            )
        elapsed = time.monotonic() - started

        current = runtime.load_state("timeout_task")
        self.assertLess(elapsed, 0.5)
        self.assertEqual(current.status, WorkflowStatus.TIMED_OUT)
        self.assertEqual(current.findings, ())
        self.assertEqual(
            runtime.store.list_events("timeout_task")[-1]["event_type"],
            "workflow_timed_out",
        )

    def test_restart_replay_reconstructs_identical_checkpoint(self) -> None:
        state = self.runtime.create_workflow("replay_task", "prove replay")
        state = self.runtime.build_plan("replay_task", state.revision)
        state = self.runtime.research_parallel(
            "replay_task",
            state.revision,
            ["idempotency", "event_sourcing"],
            timeout_seconds=1.0,
        )

        restarted = ReliableMultiAgentRuntime(self.database_path)
        loaded = restarted.load_state("replay_task")
        replayed = restarted.replay_and_verify("replay_task")

        self.assertEqual(state.to_dict(), loaded.to_dict())
        self.assertEqual(loaded.to_dict(), replayed.to_dict())
        self.assertEqual(
            [finding.branch_id for finding in replayed.findings],
            ["branch_000", "branch_001"],
        )
        self.assertEqual(
            [finding.query for finding in replayed.findings],
            ["idempotency", "event_sourcing"],
        )
        self.assertEqual(replayed.messages[0].role, AgentRole.PLANNER)
        self.assertTrue(all(message.read_only for message in replayed.messages))

    def test_approved_sensitive_action_becomes_stale_after_state_change(self) -> None:
        state = self.runtime.create_workflow("approval_task", "prove approval")
        arguments = {"record_key": "sensitive", "value": {"ok": True}}
        state = self.runtime.request_approval(
            "approval_task",
            state.revision,
            "write_audit_record",
            arguments,
            "approval_effect_001",
        )
        approval_id = state.approval.approval_id  # type: ignore[union-attr]
        state = self.runtime.grant_approval(
            "approval_task", state.revision, approval_id
        )
        self.assertEqual(state.approval.status, ApprovalStatus.APPROVED)  # type: ignore[union-attr]

        state = self.runtime.add_note(
            "approval_task", state.revision, "state changed after approval"
        )
        self.assertEqual(state.approval.status, ApprovalStatus.STALE)  # type: ignore[union-attr]
        with self.assertRaises(ApprovalStale):
            self.runtime.execute_tool(
                "approval_task",
                state.revision,
                "write_audit_record",
                arguments,
                "approval_effect_001",
                approval_id,
            )
        self.assertEqual(self.runtime.store.count_effects("approval_task"), 0)
        self.assertEqual(
            self.runtime.store.count_demo_records("approval_task"), 0
        )

    def test_caller_cancellation_is_persisted(self) -> None:
        token = CancellationToken()
        token.cancel("operator_cancelled")
        state = self.runtime.create_workflow("cancel_task", "prove cancel")

        with self.assertRaises(WorkflowCancelled):
            self.runtime.research_parallel(
                "cancel_task",
                state.revision,
                ["event_sourcing", "idempotency"],
                timeout_seconds=1.0,
                cancellation_token=token,
            )

        current = self.runtime.load_state("cancel_task")
        self.assertEqual(current.status, WorkflowStatus.CANCELLED)
        self.assertEqual(current.terminal_reason, "operator_cancelled")

    def test_full_local_flow_reaches_reviewed_completion(self) -> None:
        state = self.runtime.create_workflow("full_task", "prove full flow")
        state = self.runtime.build_plan("full_task", state.revision)
        state = self.runtime.research_parallel(
            "full_task",
            state.revision,
            ["event_sourcing"],
            timeout_seconds=1.0,
        )
        outcome = self.runtime.execute_tool(
            "full_task",
            state.revision,
            "lookup_fixture",
            {"fixture_key": "local_demo"},
            "read_effect_001",
        )
        state = self.runtime.review("full_task", outcome.state.revision)

        self.assertEqual(state.status, WorkflowStatus.COMPLETED)
        self.assertTrue(state.review.accepted)  # type: ignore[union-attr]
        verified = self.runtime.replay_and_verify("full_task")
        self.assertEqual(state.to_dict(), verified.to_dict())


if __name__ == "__main__":
    unittest.main()

