from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from candidate_platform_plugins import (
    EXECUTION_APPROVAL_CONFIRMATION,
    GLOBAL_EXTERNAL_WRITE_ENABLE_CONFIRMATION,
    PlatformExecutionApprovalStore,
)


HASH_A = "a" * 64
HASH_B = "b" * 64
HASH_C = "c" * 64
HASH_D = "d" * 64


def _enable_external_writes(store: PlatformExecutionApprovalStore) -> None:
    status = store.set_global_external_writes_enabled(
        True,
        confirmation=GLOBAL_EXTERNAL_WRITE_ENABLE_CONFIRMATION,
    )
    assert status["globalExternalWritesEnabled"] is True


def _registered(
    store: PlatformExecutionApprovalStore,
    *,
    page_hash: str = HASH_C,
) -> dict[str, object]:
    return store.register_preview(
        request_preview_id=HASH_A,
        binding_hash=HASH_B,
        page_snapshot_hash=page_hash,
        final_control_hash=HASH_D,
        target_url="https://www.zhipin.com/job_detail/example.html",
        final_control={"index": 12, "label": "立即投递"},
        ready=True,
    )


def test_one_time_grant_is_bound_consumed_once_and_records_success(tmp_path) -> None:
    store = PlatformExecutionApprovalStore(tmp_path / "approvals.sqlite3")
    _enable_external_writes(store)
    preview = _registered(store)
    grant = store.approve(
        str(preview["executionPreviewId"]),
        confirmation=EXECUTION_APPROVAL_CONFIRMATION,
        expected_binding_hash=HASH_B,
    )

    consumed = store.consume(
        grant,
        observed_binding_hash=HASH_B,
        observed_page_snapshot_hash=HASH_C,
        observed_final_control_hash=HASH_D,
    )
    completed = store.record_outcome(
        grant.execution_preview_id,
        outcome="页面明确显示投递成功",
        confirmed=True,
    )

    assert consumed["status"] == "consumed"
    assert completed["status"] == "succeeded"
    with pytest.raises(PermissionError, match="已经使用"):
        store.consume(
            grant,
            observed_binding_hash=HASH_B,
            observed_page_snapshot_hash=HASH_C,
            observed_final_control_hash=HASH_D,
        )


def test_grant_fails_closed_when_page_or_control_changes(tmp_path) -> None:
    store = PlatformExecutionApprovalStore(tmp_path / "approvals.sqlite3")
    _enable_external_writes(store)
    preview = _registered(store)
    grant = store.approve(
        str(preview["executionPreviewId"]),
        confirmation=EXECUTION_APPROVAL_CONFIRMATION,
        expected_binding_hash=HASH_B,
    )

    with pytest.raises(PermissionError, match="已变化"):
        store.consume(
            grant,
            observed_binding_hash=HASH_B,
            observed_page_snapshot_hash="e" * 64,
            observed_final_control_hash=HASH_D,
        )


def test_invalid_confirmation_and_tampered_token_are_rejected(tmp_path) -> None:
    store = PlatformExecutionApprovalStore(tmp_path / "approvals.sqlite3")
    _enable_external_writes(store)
    preview = _registered(store)
    with pytest.raises(ValueError, match="必须明确输入"):
        store.approve(
            str(preview["executionPreviewId"]),
            confirmation="确认",
            expected_binding_hash=HASH_B,
        )
    grant = store.approve(
        str(preview["executionPreviewId"]),
        confirmation=EXECUTION_APPROVAL_CONFIRMATION,
        expected_binding_hash=HASH_B,
    )

    with pytest.raises(PermissionError, match="凭证无效"):
        store.consume(
            replace(grant, token="tampered"),
            observed_binding_hash=HASH_B,
            observed_page_snapshot_hash=HASH_C,
            observed_final_control_hash=HASH_D,
        )


def test_restart_moves_ambiguous_consumed_action_to_manual_review(tmp_path) -> None:
    database = tmp_path / "approvals.sqlite3"
    store = PlatformExecutionApprovalStore(database)
    _enable_external_writes(store)
    preview = _registered(store)
    grant = store.approve(
        str(preview["executionPreviewId"]),
        confirmation=EXECUTION_APPROVAL_CONFIRMATION,
        expected_binding_hash=HASH_B,
    )
    store.consume(
        grant,
        observed_binding_hash=HASH_B,
        observed_page_snapshot_hash=HASH_C,
        observed_final_control_hash=HASH_D,
    )

    recovered = PlatformExecutionApprovalStore(database).get(
        grant.execution_preview_id
    )

    assert recovered is not None
    assert recovered["status"] == "manual_review"
    assert recovered["reviewReason"] == "previous_submit_outcome_unknown"


def test_read_only_observer_does_not_relabel_in_flight_consumed_action(
    tmp_path,
) -> None:
    database = tmp_path / "approvals.sqlite3"
    store = PlatformExecutionApprovalStore(database)
    _enable_external_writes(store)
    preview = _registered(store)
    grant = store.approve(
        str(preview["executionPreviewId"]),
        confirmation=EXECUTION_APPROVAL_CONFIRMATION,
        expected_binding_hash=HASH_B,
    )
    store.consume(
        grant,
        observed_binding_hash=HASH_B,
        observed_page_snapshot_hash=HASH_C,
        observed_final_control_hash=HASH_D,
    )

    observed = PlatformExecutionApprovalStore(
        database,
        recover_incomplete_submissions=False,
    ).get(grant.execution_preview_id)
    completed = store.record_outcome(
        grant.execution_preview_id,
        outcome="页面明确显示投递成功",
        confirmed=True,
    )

    assert observed is not None
    assert observed["status"] == "consumed"
    assert completed["status"] == "succeeded"


def test_manual_review_can_be_reconciled_from_owner_confirmation(tmp_path) -> None:
    database = tmp_path / "approvals.sqlite3"
    store = PlatformExecutionApprovalStore(database)
    _enable_external_writes(store)
    preview = _registered(store)
    grant = store.approve(
        str(preview["executionPreviewId"]),
        confirmation=EXECUTION_APPROVAL_CONFIRMATION,
        expected_binding_hash=HASH_B,
    )
    store.consume(
        grant,
        observed_binding_hash=HASH_B,
        observed_page_snapshot_hash=HASH_C,
        observed_final_control_hash=HASH_D,
    )
    recovered = PlatformExecutionApprovalStore(database).get(
        grant.execution_preview_id
    )

    reconciled = store.reconcile_manual_review_outcome(
        grant.execution_preview_id,
        outcome="账号所有者在求职进展确认已经投递",
        confirmed=True,
    )

    assert recovered is not None
    assert recovered["status"] == "manual_review"
    assert reconciled["status"] == "succeeded"


def test_trusted_desktop_click_does_not_require_typing_full_phrase(tmp_path) -> None:
    store = PlatformExecutionApprovalStore(tmp_path / "approvals.sqlite3")
    preview = _registered(store)

    grant = store.approve(
        str(preview["executionPreviewId"]),
        confirmation="",
        expected_binding_hash=HASH_B,
        trusted_desktop_confirmation=True,
    )

    assert grant.expires_at > datetime.now(timezone.utc).isoformat()
    assert store.get(grant.execution_preview_id)["authorizationMode"] == "interactive"


def test_global_external_write_interlock_defaults_closed_and_invalidates_grants(
    tmp_path,
) -> None:
    store = PlatformExecutionApprovalStore(tmp_path / "approvals.sqlite3")
    assert store.external_write_status()["globalExternalWritesEnabled"] is False
    with pytest.raises(PermissionError, match="总锁已关闭"):
        store.create_automation_campaign(
            plugin_name="boss_jobs_candidate",
            allowed_domain="zhipin.com",
            job_title_terms=["AI工程师"],
            expires_at=(
                datetime.now(timezone.utc) + timedelta(hours=12)
            ).isoformat(),
            max_applications=1,
            max_hr_messages=0,
        )

    preview = _registered(store)
    grant = store.approve(
        str(preview["executionPreviewId"]),
        confirmation=EXECUTION_APPROVAL_CONFIRMATION,
        expected_binding_hash=HASH_B,
    )
    assert store.get(grant.execution_preview_id)["liveSubmitEnabled"] is False
    with pytest.raises(PermissionError, match="总锁已关闭"):
        store.consume(
            grant,
            observed_binding_hash=HASH_B,
            observed_page_snapshot_hash=HASH_C,
            observed_final_control_hash=HASH_D,
        )

    _enable_external_writes(store)
    campaign = store.create_automation_campaign(
        plugin_name="boss_jobs_candidate",
        allowed_domain="zhipin.com",
        job_title_terms=["AI工程师"],
        expires_at=(
            datetime.now(timezone.utc) + timedelta(hours=12)
        ).isoformat(),
        max_applications=1,
        max_hr_messages=0,
    )
    restarted = PlatformExecutionApprovalStore(store.database_path)
    frozen = restarted.freeze_for_optimization()

    assert frozen["verifiedFrozen"] is True
    assert frozen["activeAutomationCampaigns"] == 0
    assert frozen["unconsumedApprovedActions"] == 0
    assert store.list_automation_campaigns()[0]["status"] == "paused"
    assert store.get(grant.execution_preview_id)["status"] == "blocked"
    assert campaign["status"] == "active"


def test_campaign_authorizes_matching_job_without_per_job_phrase_and_enforces_quota(
    tmp_path,
) -> None:
    store = PlatformExecutionApprovalStore(tmp_path / "approvals.sqlite3")
    _enable_external_writes(store)
    campaign = store.create_automation_campaign(
        plugin_name="boss_jobs_candidate",
        allowed_domain="zhipin.com",
        job_title_terms=["AI工程师", "大模型"],
        expires_at=(
            datetime.now(timezone.utc) + timedelta(hours=12)
        ).isoformat(),
        max_applications=1,
        max_hr_messages=2,
    )
    first = _registered(store)

    grant = store.approve_from_automation_campaign(
        str(first["executionPreviewId"]),
        plugin_name="boss_jobs_candidate",
        job_title="高级AI工程师",
        action_kind="application",
    )

    stored = store.get(grant.execution_preview_id)
    assert stored["authorizationMode"] == "automation_campaign"
    assert stored["campaignId"] == campaign["campaignId"]
    assert store.list_automation_campaigns()[0]["reservedApplications"] == 1

    second = _registered(store, page_hash="e" * 64)
    with pytest.raises(PermissionError, match="有效自动授权"):
        store.approve_from_automation_campaign(
            str(second["executionPreviewId"]),
            plugin_name="boss_jobs_candidate",
            job_title="AI工程师",
            action_kind="application",
        )


def test_wildcard_campaign_matches_any_job_title_behind_master_switch(tmp_path) -> None:
    store = PlatformExecutionApprovalStore(tmp_path / "approvals.sqlite3")
    _enable_external_writes(store)
    campaign = store.create_automation_campaign(
        plugin_name="boss_jobs_candidate",
        allowed_domain="zhipin.com",
        job_title_terms=["*"],
        expires_at=(
            datetime.now(timezone.utc) + timedelta(hours=12)
        ).isoformat(),
        max_applications=2,
        max_hr_messages=2,
    )

    matched = store.find_matching_automation_campaign(
        plugin_name="boss_jobs_candidate",
        target_url="https://www.zhipin.com/job_detail/example.html",
        job_title="企业智能化改革负责人",
        action_kind="application",
    )

    assert matched is not None
    assert matched["campaignId"] == campaign["campaignId"]


def test_freeze_reports_consumed_action_that_may_still_be_in_flight(tmp_path) -> None:
    store = PlatformExecutionApprovalStore(tmp_path / "approvals.sqlite3")
    _enable_external_writes(store)
    preview = _registered(store)
    grant = store.approve(
        str(preview["executionPreviewId"]),
        confirmation=EXECUTION_APPROVAL_CONFIRMATION,
        expected_binding_hash=HASH_B,
    )
    store.consume(
        grant,
        observed_binding_hash=HASH_B,
        observed_page_snapshot_hash=HASH_C,
        observed_final_control_hash=HASH_D,
    )

    restarted = PlatformExecutionApprovalStore(store.database_path)
    frozen = restarted.freeze_for_optimization()

    assert frozen["globalExternalWritesEnabled"] is False
    assert frozen["inFlightConsumedActions"] == 1
    assert frozen["verifiedFrozen"] is False


def test_campaign_rejects_out_of_scope_title_and_pause_stops_future_actions(
    tmp_path,
) -> None:
    store = PlatformExecutionApprovalStore(tmp_path / "approvals.sqlite3")
    _enable_external_writes(store)
    campaign = store.create_automation_campaign(
        plugin_name="boss_jobs_candidate",
        allowed_domain="zhipin.com",
        job_title_terms=["后端工程师"],
        expires_at=(
            datetime.now(timezone.utc) + timedelta(hours=12)
        ).isoformat(),
        max_applications=10,
        max_hr_messages=10,
    )
    first = _registered(store)
    with pytest.raises(PermissionError, match="有效自动授权"):
        store.approve_from_automation_campaign(
            str(first["executionPreviewId"]),
            plugin_name="boss_jobs_candidate",
            job_title="产品经理",
            action_kind="application",
        )

    store.pause_automation_campaign(str(campaign["campaignId"]))
    second = _registered(store, page_hash="e" * 64)
    with pytest.raises(PermissionError, match="有效自动授权"):
        store.approve_from_automation_campaign(
            str(second["executionPreviewId"]),
            plugin_name="boss_jobs_candidate",
            job_title="后端工程师",
            action_kind="application",
        )


def test_campaign_bound_request_cannot_fall_through_to_another_campaign(
    tmp_path,
) -> None:
    store = PlatformExecutionApprovalStore(tmp_path / "approvals.sqlite3")
    _enable_external_writes(store)
    bound = store.create_automation_campaign(
        plugin_name="boss_jobs_candidate",
        allowed_domain="zhipin.com",
        job_title_terms=["AI工程师"],
        expires_at=(
            datetime.now(timezone.utc) + timedelta(hours=12)
        ).isoformat(),
        max_applications=2,
        max_hr_messages=2,
    )
    store.create_automation_campaign(
        plugin_name="boss_jobs_candidate",
        allowed_domain="zhipin.com",
        job_title_terms=["AI工程师"],
        expires_at=(
            datetime.now(timezone.utc) + timedelta(hours=12)
        ).isoformat(),
        max_applications=2,
        max_hr_messages=2,
    )
    store.pause_automation_campaign(str(bound["campaignId"]))
    preview = _registered(store)

    with pytest.raises(PermissionError, match="有效自动授权"):
        store.approve_from_automation_campaign(
            str(preview["executionPreviewId"]),
            plugin_name="boss_jobs_candidate",
            job_title="AI工程师",
            action_kind="application",
            campaign_id=str(bound["campaignId"]),
        )


def test_campaign_matching_respects_separate_application_and_message_quota(
    tmp_path,
) -> None:
    store = PlatformExecutionApprovalStore(tmp_path / "approvals.sqlite3")
    _enable_external_writes(store)
    campaign = store.create_automation_campaign(
        plugin_name="boss_jobs_candidate",
        allowed_domain="zhipin.com",
        job_title_terms=["AI工程师"],
        expires_at=(
            datetime.now(timezone.utc) + timedelta(hours=12)
        ).isoformat(),
        max_applications=0,
        max_hr_messages=2,
    )

    application = store.find_matching_automation_campaign(
        plugin_name="boss_jobs_candidate",
        target_url="https://www.zhipin.com/job_detail/a.html",
        job_title="AI工程师",
        campaign_id=str(campaign["campaignId"]),
        action_kind="application",
    )
    message = store.find_matching_automation_campaign(
        plugin_name="boss_jobs_candidate",
        target_url="https://www.zhipin.com/web/geek/chat",
        job_title="AI工程师",
        campaign_id=str(campaign["campaignId"]),
        action_kind="hr_message",
    )

    assert application is None
    assert message is not None
