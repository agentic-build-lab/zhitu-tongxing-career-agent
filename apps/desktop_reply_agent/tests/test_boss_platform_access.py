from __future__ import annotations

import pytest
from candidate_platform_plugins import (
    BOSS_OWNER_VERIFIED_CONFIRMATION,
    BOSS_REOPEN_CONFIRMATION,
    PlatformAccessBlocked,
)

from desktop_reply_agent.boss_job_adapter import BossVerificationRequired
from desktop_reply_agent.boss_platform_access import (
    BossPlatformAccessController,
    classify_boss_failure,
)
from desktop_reply_agent.candidate_automation_store import CandidateAutomationStore


def _reopen(controller: BossPlatformAccessController) -> None:
    controller.mark_owner_verified(
        confirmation=BOSS_OWNER_VERIFIED_CONFIRMATION,
        note="test official client confirmation",
    )
    controller.reopen_system_gate(
        confirmation=BOSS_REOPEN_CONFIRMATION,
        note="test independent reopen",
    )


def test_controller_fails_closed_and_records_blocked_entry(tmp_path) -> None:
    store = CandidateAutomationStore(tmp_path / "candidate_automation.sqlite3")
    controller = BossPlatformAccessController(store)

    with pytest.raises(PlatformAccessBlocked, match="总开关为关闭"):
        controller.reserve(
            entry_point="test:discovery",
            operation_kind="job_discovery",
        )

    snapshot = controller.access_store.snapshot()
    assert snapshot["safety"]["state"] == "manual_action_required"
    assert snapshot["recentAccesses"][0]["status"] == "blocked"
    assert snapshot["recentAccesses"][0]["resultCategory"] == (
        "active_browser_disabled"
    )


def test_exact_conversation_monitor_remains_read_only_when_master_is_off(
    tmp_path,
) -> None:
    store = CandidateAutomationStore(tmp_path / "candidate_automation.sqlite3")
    controller = BossPlatformAccessController(store)
    _reopen(controller)

    grant = controller.reserve(
        entry_point="candidate_automation:exact_conversation_monitor",
        operation_kind="inbox_read",
        read_only_monitor=True,
        external_write_intent=False,
        request_fingerprint="monitor-one-conversation",
    )
    record = controller.finish_read(
        grant,
        result_category="exact_conversation_checked",
    )

    assert store.load_settings()["bossActiveBrowserAutomationEnabled"] is False
    assert store.runtime_status()["paused"] is True
    assert record["status"] == "completed"
    assert record["externalWriteIntent"] is False
    assert record["externalWriteConfirmed"] is False


def test_read_only_monitor_scope_cannot_authorize_external_write(tmp_path) -> None:
    store = CandidateAutomationStore(tmp_path / "candidate_automation.sqlite3")
    controller = BossPlatformAccessController(store)

    with pytest.raises(PlatformAccessBlocked, match="不得包含外部写入意图"):
        controller.reserve(
            entry_point="candidate_automation:exact_conversation_monitor",
            operation_kind="inbox_read",
            read_only_monitor=True,
            external_write_intent=True,
            request_fingerprint="monitor-cannot-write",
        )


def test_owner_window_needs_two_steps_and_never_enables_active_browser(tmp_path) -> None:
    store = CandidateAutomationStore(tmp_path / "candidate_automation.sqlite3")
    controller = BossPlatformAccessController(store)

    with pytest.raises(PlatformAccessBlocked):
        controller.reserve(
            entry_point="test:owner_window",
            operation_kind="owner_verification_window",
            owner_controlled_window=True,
        )
    _reopen(controller)
    assert store.load_settings()["bossActiveBrowserAutomationEnabled"] is False
    assert store.runtime_status()["paused"] is True

    grant = controller.reserve(
        entry_point="test:owner_window",
        operation_kind="owner_verification_window",
        owner_controlled_window=True,
    )
    record = controller.finish_read(grant, result_category="owner_window_closed")
    assert record["status"] == "completed"
    assert record["externalWriteConfirmed"] is False


def test_verification_error_trips_persistent_manual_state_without_retry(tmp_path) -> None:
    store = CandidateAutomationStore(tmp_path / "candidate_automation.sqlite3")
    controller = BossPlatformAccessController(store)
    _reopen(controller)
    grant = controller.reserve(
        entry_point="test:owner_window",
        operation_kind="owner_verification_window",
        owner_controlled_window=True,
    )

    record = controller.fail(grant, BossVerificationRequired("需要真人验证"))

    assert record["status"] == "blocked"
    assert record["resultCategory"] == "security_verification"
    assert controller.access_store.safety_status()["state"] == (
        "manual_action_required"
    )


def test_failure_with_none_text_keeps_exception_type_in_audit(tmp_path) -> None:
    class EmptyDiagnosticError(RuntimeError):
        def __str__(self) -> str:
            return "None"

    store = CandidateAutomationStore(tmp_path / "candidate_automation.sqlite3")
    controller = BossPlatformAccessController(store)
    _reopen(controller)
    grant = controller.reserve(
        entry_point="test:owner_window",
        operation_kind="owner_verification_window",
        owner_controlled_window=True,
    )

    controller.fail(grant, EmptyDiagnosticError())

    detail = controller.access_store.safety_status()["reasonDetail"]
    assert "EmptyDiagnosticError" in detail


def test_evidence_hash_containing_403_is_not_misclassified_as_forbidden() -> None:
    classification = classify_boss_failure(
        RuntimeError(
            "local binding mismatch; "
            "evidence=boss_visible_exact_detail_failure_5ea6e47763fa8ba40300.txt"
        )
    )

    assert classification.category == "platform_operation_failed"
    assert classification.manual_action_required is False


def test_explicit_http_403_remains_a_persistent_security_failure() -> None:
    classification = classify_boss_failure(RuntimeError("HTTP status 403 Forbidden"))

    assert classification.category == "forbidden_403"
    assert classification.manual_action_required is True


def test_verification_url_is_preserved_for_owner_recovery_window(tmp_path) -> None:
    store = CandidateAutomationStore(tmp_path / "candidate_automation.sqlite3")
    controller = BossPlatformAccessController(store)
    _reopen(controller)
    grant = controller.reserve(
        entry_point="test:exact_target",
        operation_kind="exact_job_verification",
        owner_controlled_window=True,
    )

    controller.fail(
        grant,
        BossVerificationRequired(
            "security verification required",
            verification_url=(
                "https://www.zhipin.com/web/passport/zp/security.html?token=local"
            ),
        ),
    )

    safety = controller.access_store.safety_status()
    assert "[verification_url=https://www.zhipin.com/" in safety["reasonDetail"]
    classification = classify_boss_failure(BossVerificationRequired("verify"))
    assert classification.manual_action_required is True
    assert classification.retry_allowed is False

    recovery_grant = controller.reserve(
        entry_point="candidate_web:owner_login_window",
        operation_kind="owner_verification_window",
        owner_controlled_window=True,
    )
    recovery_record = controller.finish_read(
        recovery_grant,
        result_category="owner_window_closed",
    )
    assert recovery_record["externalWriteConfirmed"] is False
    assert controller.access_store.safety_status()["state"] == (
        "manual_action_required"
    )


def test_non_security_read_only_failure_uses_cooldown_without_stopping_runtime(
    tmp_path,
) -> None:
    store = CandidateAutomationStore(tmp_path / "candidate_automation.sqlite3")
    settings = store.load_settings()
    settings["bossActiveBrowserAutomationEnabled"] = True
    store.save_settings(settings)
    store.set_runtime_state(enabled=True, paused=False)
    controller = BossPlatformAccessController(store)
    _reopen(controller)
    grant = controller.reserve(
        entry_point="test:exact_target",
        operation_kind="exact_job_verification",
    )

    record = controller.fail(
        grant,
        RuntimeError("local exact-target route contract mismatch"),
    )

    assert record["status"] == "failed"
    assert record["externalWriteIntent"] is False
    assert record["externalWriteConfirmed"] is False
    assert controller.access_store.safety_status()["state"] == "ready"
    assert store.runtime_status()["paused"] is False


def test_legacy_prewrite_technical_cooldown_is_recovered_from_ledger(tmp_path) -> None:
    store = CandidateAutomationStore(tmp_path / "candidate_automation.sqlite3")
    controller = BossPlatformAccessController(store)
    _reopen(controller)
    grant = controller.reserve(
        entry_point="test:legacy_local_failure",
        operation_kind="job_discovery",
        owner_controlled_window=True,
    )
    controller.access_store.enter_cooldown(
        reason_code="platform_operation_failed",
        reason_detail="legacy local redirect",
        cooldown_seconds=3600,
    )
    controller.access_store.finish_access(
        grant,
        status="failed",
        result_category="platform_operation_failed",
        result_detail="legacy local redirect",
    )

    recovered = controller.recover_legacy_non_security_cooldown()

    assert recovered["recovered"] is True
    assert recovered["safety"]["state"] == "ready"
    assert recovered["safety"]["reasonCode"] == (
        "legacy_local_contract_failure_recovered"
    )
