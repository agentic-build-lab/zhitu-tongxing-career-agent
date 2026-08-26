from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path


SERVICE_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SERVICE_ROOT / "src"))

from reliable_multi_agent_runtime import (  # noqa: E402
    LangGraphRuntimeAdapter,
    LangGraphWorkflowRequest,
    ReliableMultiAgentRuntime,
    WorkflowStatus,
)


class LangGraphRuntimeAdapterTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary_directory = tempfile.TemporaryDirectory()
        root = Path(self.temporary_directory.name)
        self.runtime_path = root / "authoritative_runtime.sqlite"
        self.checkpoint_path = root / "langgraph_checkpoints.sqlite"
        self.runtime = ReliableMultiAgentRuntime(self.runtime_path)
        self.adapter = LangGraphRuntimeAdapter(
            self.runtime, self.checkpoint_path
        )

    def tearDown(self) -> None:
        self.adapter.close()
        self.temporary_directory.cleanup()

    @staticmethod
    def request(task_id: str) -> LangGraphWorkflowRequest:
        return LangGraphWorkflowRequest(
            task_id=task_id,
            goal="prove framework orchestration without bypassing local truth",
            queries=("event_sourcing", "idempotency"),
            tool_name="write_audit_record",
            arguments={"record_key": "framework", "value": {"ok": True}},
            idempotency_key=f"{task_id}_effect_001",
        )

    @staticmethod
    def approval_payload(result: dict[str, object]) -> dict[str, object]:
        interrupts = result["__interrupt__"]
        interrupt_item = interrupts[0]  # type: ignore[index]
        return dict(interrupt_item.value)  # type: ignore[attr-defined]

    def test_interrupt_precedes_sensitive_effect_and_persists_checkpoint(self) -> None:
        result = self.adapter.start(self.request("pause_task"))
        payload = self.approval_payload(result)

        self.assertEqual(payload["task_id"], "pause_task")
        self.assertEqual(payload["tool_name"], "write_audit_record")
        self.assertEqual(self.runtime.store.count_effects("pause_task"), 0)
        self.assertEqual(self.runtime.store.count_demo_records("pause_task"), 0)
        self.assertEqual(
            self.runtime.store.list_events("pause_task")[-1]["event_type"],
            "approval_requested",
        )
        checkpoint = self.adapter.get_checkpoint("pause_task")
        self.assertEqual(checkpoint.next, ("operator_decision",))
        self.assertGreaterEqual(
            len(self.adapter.get_checkpoint_history("pause_task")), 6
        )

    def test_restart_resume_executes_once_and_verifies_local_replay(self) -> None:
        initial = self.adapter.start(self.request("restart_task"))
        approval_id = str(self.approval_payload(initial)["approval_id"])
        self.adapter.close()

        restarted_runtime = ReliableMultiAgentRuntime(self.runtime_path)
        self.adapter = LangGraphRuntimeAdapter(
            restarted_runtime, self.checkpoint_path
        )
        result = self.adapter.resume_with_operator_decision(
            "restart_task", approval_id, True
        )

        self.assertEqual(result["status"], WorkflowStatus.COMPLETED.value)
        self.assertEqual(result["execution"]["deduplicated"], False)
        self.assertEqual(restarted_runtime.store.count_effects("restart_task"), 1)
        self.assertEqual(
            restarted_runtime.store.count_demo_records("restart_task"), 1
        )
        verified = restarted_runtime.replay_and_verify("restart_task")
        self.assertEqual(verified.status, WorkflowStatus.COMPLETED)
        self.assertEqual(verified.revision, result["runtime_revision"])
        self.assertEqual(self.adapter.get_checkpoint("restart_task").next, ())

    def test_operator_rejection_cancels_without_effect(self) -> None:
        initial = self.adapter.start(self.request("reject_task"))
        approval_id = str(self.approval_payload(initial)["approval_id"])
        result = self.adapter.resume_with_operator_decision(
            "reject_task", approval_id, False
        )

        self.assertEqual(result["status"], WorkflowStatus.CANCELLED.value)
        self.assertEqual(result["terminal_reason"], "operator_rejected")
        self.assertEqual(self.runtime.store.count_effects("reject_task"), 0)
        self.assertEqual(self.runtime.store.count_demo_records("reject_task"), 0)
        verified = self.runtime.replay_and_verify("reject_task")
        self.assertEqual(verified.status, WorkflowStatus.CANCELLED)

    def test_wrong_approval_identity_is_fail_closed(self) -> None:
        self.adapter.start(self.request("binding_task"))
        result = self.adapter.resume_with_operator_decision(
            "binding_task", "approval_wrong", True
        )

        self.assertEqual(result["status"], WorkflowStatus.CANCELLED.value)
        self.assertEqual(result["terminal_reason"], "invalid_operator_decision")
        self.assertEqual(self.runtime.store.count_effects("binding_task"), 0)

    def test_execute_node_retry_uses_authoritative_idempotency(self) -> None:
        initial = self.adapter.start(self.request("retry_task"))
        approval_id = str(self.approval_payload(initial)["approval_id"])
        current = self.runtime.load_state("retry_task")
        current = self.runtime.grant_approval(
            "retry_task", current.revision, approval_id
        )
        node_state = {
            **self.request("retry_task").to_graph_input(),
            "approval_id": approval_id,
            "runtime_revision": current.revision,
        }

        first = self.adapter._execute_node(node_state)
        retry = self.adapter._execute_node(node_state)

        self.assertEqual(first["execution"]["deduplicated"], False)
        self.assertEqual(retry["execution"]["deduplicated"], True)
        self.assertEqual(
            first["execution"]["execution_id"],
            retry["execution"]["execution_id"],
        )
        self.assertEqual(self.runtime.store.count_effects("retry_task"), 1)
        self.assertEqual(self.runtime.store.count_demo_records("retry_task"), 1)

    def test_checkpoint_database_must_be_separate_from_runtime_truth(self) -> None:
        with self.assertRaisesRegex(ValueError, "must be separate"):
            LangGraphRuntimeAdapter(self.runtime, self.runtime_path)


if __name__ == "__main__":
    unittest.main()
