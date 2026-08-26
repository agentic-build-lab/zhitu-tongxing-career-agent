from __future__ import annotations

from dataclasses import dataclass, field

from candidate_application_executor.safety import (
    classify_external_action,
    element_snapshot,
    final_control_candidates,
    is_final_external_action,
    is_sensitive_input,
    page_snapshot,
)


@dataclass
class FakeNode:
    tag_name: str
    label: str
    backend_node_id: int
    attributes: dict[str, str] = field(default_factory=dict)
    xpath: str = "html/body/button"
    node_value: str = ""

    def get_meaningful_text_for_llm(self) -> str:
        return self.label


def test_final_actions_and_account_recovery_are_blocked() -> None:
    assert is_final_external_action(label="立即投递", attributes={"type": "button"})
    assert is_final_external_action(label="发送验证码", attributes={"type": "button"})
    assert is_final_external_action(label="Reset password", attributes={})
    assert not is_final_external_action(label="下一步", attributes={"type": "button"})


def test_password_otp_and_identity_inputs_are_blocked() -> None:
    assert is_sensitive_input(label="", attributes={"type": "password"})
    assert is_sensitive_input(label="验证码", attributes={"type": "text"})
    assert is_sensitive_input(label="", attributes={"autocomplete": "one-time-code"})
    assert not is_sensitive_input(label="工作年限", attributes={"type": "text"})


def test_final_action_is_classified_for_separate_campaign_quotas() -> None:
    assert (
        classify_external_action(label="立即沟通", attributes={"type": "button"})
        == "hr_message"
    )
    assert (
        classify_external_action(label="投递简历", attributes={"type": "button"})
        == "application"
    )


def test_snapshots_hash_values_without_persisting_candidate_values() -> None:
    submit = FakeNode("button", "提交申请", 41)
    email = FakeNode(
        "input",
        "邮箱",
        42,
        attributes={"name": "email", "type": "email", "value": "secret@example.com"},
        xpath="html/body/form/input",
    )
    selector_map = {10: submit, 11: email}

    controls = final_control_candidates(selector_map)
    snapshot = page_snapshot(
        current_url="https://www.zhipin.com/job_detail/example.html",
        page_title="AI工程师",
        selector_map=selector_map,
        final_controls=controls,
    )

    assert len(controls) == 1
    assert controls[0]["index"] == 10
    assert "value" not in element_snapshot(email, index=11)["attributes"]
    assert "secret@example.com" not in str(snapshot)
    assert len(snapshot["pageSnapshotHash"]) == 64


def test_page_snapshot_changes_when_field_value_or_final_control_changes() -> None:
    submit = FakeNode("button", "提交申请", 41)
    first = FakeNode(
        "input",
        "邮箱",
        42,
        attributes={"name": "email", "type": "email", "value": "first@example.com"},
    )
    second = FakeNode(
        "input",
        "邮箱",
        42,
        attributes={"name": "email", "type": "email", "value": "second@example.com"},
    )
    first_controls = final_control_candidates({10: submit, 11: first})
    second_controls = final_control_candidates({10: submit, 11: second})

    first_snapshot = page_snapshot(
        current_url="https://www.zhipin.com/job_detail/example.html",
        page_title="AI工程师",
        selector_map={10: submit, 11: first},
        final_controls=first_controls,
    )
    second_snapshot = page_snapshot(
        current_url="https://www.zhipin.com/job_detail/example.html",
        page_title="AI工程师",
        selector_map={10: submit, 11: second},
        final_controls=second_controls,
    )

    assert first_snapshot["pageSnapshotHash"] != second_snapshot["pageSnapshotHash"]
