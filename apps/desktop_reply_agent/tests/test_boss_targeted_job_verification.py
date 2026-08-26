from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone

from candidate_platform_plugins import (
    GLOBAL_EXTERNAL_WRITE_ENABLE_CONFIRMATION,
    PlatformExecutionApprovalStore,
)

from desktop_reply_agent.boss_job_adapter import BossJobAdapter
from desktop_reply_agent.boss_targeted_job_verification import (
    BossTargetedJobVerificationService,
)
from desktop_reply_agent.career_models import ApplicationStatus, JobOpportunity
from desktop_reply_agent.career_store import CareerRepository
from desktop_reply_agent.job_listing_status import ACTIVE_PUBLIC


class _ExactTargetAdapter:
    display_name = BossJobAdapter.display_name

    def __init__(self) -> None:
        self.calls = 0

    def verify_job_detail(self, listing, *, headless: bool):  # type: ignore[no-untyped-def]
        self.calls += 1
        metadata = dict(listing.raw_metadata)
        metadata["campaign_bound_exact_target_snapshot"] = True
        return replace(
            listing,
            detail_url=(
                "https://www.zhipin.com/job_detail/"
                f"{listing.external_id}.html"
            ),
            raw_metadata=metadata,
            captured_at=datetime.now(timezone.utc).isoformat(),
            listing_status=ACTIVE_PUBLIC,
            listing_status_reason="exact detail verified",
            listing_status_observed_at=datetime.now(timezone.utc).isoformat(),
            listing_status_source="explicit_status",
        )


class _FailingExactTargetAdapter(_ExactTargetAdapter):
    def verify_job_detail(self, listing, *, headless: bool):  # type: ignore[no-untyped-def]
        self.calls += 1
        raise RuntimeError("ambiguous redirect")


class _CompatibleReplacementAdapter(_ExactTargetAdapter):
    def verify_job_detail(self, listing, *, headless: bool):  # type: ignore[no-untyped-def]
        self.calls += 1
        metadata = dict(listing.raw_metadata)
        metadata.update(
            {
                "campaign_bound_exact_target_snapshot": True,
                "campaign_bound_compatible_replacement": True,
            }
        )
        return replace(
            listing,
            external_id="replacement456",
            job_title="AI Quality Test Engineer",
            detail_url="https://www.zhipin.com/job_detail/replacement456.html",
            raw_metadata=metadata,
            captured_at=datetime.now(timezone.utc).isoformat(),
            listing_status=ACTIVE_PUBLIC,
            listing_status_reason="compatible replacement verified",
            listing_status_observed_at=datetime.now(timezone.utc).isoformat(),
            listing_status_source="explicit_status",
        )


class _AlreadyContactedAdapter(_ExactTargetAdapter):
    def verify_job_detail(self, listing, *, headless: bool):  # type: ignore[no-untyped-def]
        verified = super().verify_job_detail(listing, headless=headless)
        metadata = dict(verified.raw_metadata)
        metadata["already_contacted"] = True
        metadata["new_contact_available"] = False
        return replace(verified, raw_metadata=metadata)


def test_exact_campaign_target_is_verified_once_and_never_retried(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.upsert_opportunity(
        JobOpportunity(
            opportunity_id="job_exact",
            company_name="Example Robotics",
            job_title="AI Quality Engineer",
            source=BossJobAdapter.display_name,
            source_url=(
                "https://m.zhipin.com/mpa/html/weijd/weijd-job/exact123"
                "?sid=tracking"
            ),
            source_external_id="exact123",
            listing_status="needs_live_verification",
        )
    )
    approval_store = PlatformExecutionApprovalStore(tmp_path / "approvals.sqlite3")
    approval_store.set_global_external_writes_enabled(
        True,
        confirmation=GLOBAL_EXTERNAL_WRITE_ENABLE_CONFIRMATION,
    )
    campaign = approval_store.create_automation_campaign(
        plugin_name="boss_jobs_candidate",
        allowed_domain="zhipin.com",
        job_title_terms=["AI Quality Engineer"],
        expires_at=(datetime.now(timezone.utc) + timedelta(hours=1)).isoformat(),
        max_applications=1,
        max_hr_messages=0,
    )
    adapter = _ExactTargetAdapter()
    service = BossTargetedJobVerificationService(
        repository,
        adapter,  # type: ignore[arg-type]
        approval_store,
    )

    first = service.execute_next(headless=False)
    second = service.execute_next(headless=False)

    assert first.status == "verified"
    assert first.campaign_id == campaign["campaignId"]
    assert second.status == "no_target"
    assert adapter.calls == 1
    saved = repository.get_opportunity("job_exact")
    assert saved is not None
    assert saved.listing_status == ACTIVE_PUBLIC
    assert saved.source_url == "https://www.zhipin.com/job_detail/exact123.html"
    assert saved.field_provenance["source_url"][
        "campaignBoundExactTargetSnapshot"
    ] is True


def test_new_explicit_campaign_can_refresh_a_previous_completed_read(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.upsert_opportunity(
        JobOpportunity(
            opportunity_id="job_refresh",
            company_name="Example Robotics",
            job_title="AI Quality Engineer",
            source=BossJobAdapter.display_name,
            source_url="https://www.zhipin.com/job_detail/refresh123.html",
            source_external_id="refresh123",
            listing_status=ACTIVE_PUBLIC,
        )
    )
    approval_store = PlatformExecutionApprovalStore(tmp_path / "approvals.sqlite3")
    approval_store.set_global_external_writes_enabled(
        True,
        confirmation=GLOBAL_EXTERNAL_WRITE_ENABLE_CONFIRMATION,
    )
    first_campaign = approval_store.create_automation_campaign(
        plugin_name="boss_jobs_candidate",
        allowed_domain="zhipin.com",
        job_title_terms=["AI Quality Engineer"],
        expires_at=(datetime.now(timezone.utc) + timedelta(hours=1)).isoformat(),
        max_applications=1,
        max_hr_messages=0,
    )
    adapter = _ExactTargetAdapter()
    service = BossTargetedJobVerificationService(
        repository,
        adapter,  # type: ignore[arg-type]
        approval_store,
    )
    assert service.execute_next(headless=False).status == "verified"
    approval_store.pause_automation_campaign(first_campaign["campaignId"])
    second_campaign = approval_store.create_automation_campaign(
        plugin_name="boss_jobs_candidate",
        allowed_domain="zhipin.com",
        job_title_terms=["AI Quality Engineer"],
        expires_at=(datetime.now(timezone.utc) + timedelta(hours=1)).isoformat(),
        max_applications=1,
        max_hr_messages=0,
    )

    refreshed = service.execute_next(headless=False)

    assert refreshed.status == "verified"
    assert refreshed.campaign_id == second_campaign["campaignId"]
    assert adapter.calls == 2


def test_master_campaign_binds_an_active_saved_job_before_application(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.upsert_opportunity(
        JobOpportunity(
            opportunity_id="job_active",
            company_name="Example Robotics",
            job_title="AI Quality Engineer",
            source=BossJobAdapter.display_name,
            source_url="https://www.zhipin.com/job_detail/active123.html",
            source_external_id="active123",
            listing_status=ACTIVE_PUBLIC,
        )
    )
    approval_store = PlatformExecutionApprovalStore(tmp_path / "approvals.sqlite3")
    approval_store.set_global_external_writes_enabled(
        True,
        confirmation=GLOBAL_EXTERNAL_WRITE_ENABLE_CONFIRMATION,
    )
    campaign = approval_store.create_automation_campaign(
        plugin_name="boss_jobs_candidate",
        allowed_domain="zhipin.com",
        job_title_terms=["*"],
        expires_at=(datetime.now(timezone.utc) + timedelta(hours=1)).isoformat(),
        max_applications=1,
        max_hr_messages=1,
    )
    service = BossTargetedJobVerificationService(
        repository,
        _ExactTargetAdapter(),  # type: ignore[arg-type]
        approval_store,
    )

    result = service.execute_next(headless=False)
    saved = repository.get_opportunity("job_active")

    assert result.status == "verified"
    assert saved is not None
    assert saved.field_provenance["source_url"]["campaignId"] == campaign["campaignId"]
    assert service.has_matching_target() is False


def test_exact_live_verification_never_selects_an_archived_job(
    tmp_path,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.upsert_opportunity(
        JobOpportunity(
            opportunity_id="job_archived",
            company_name="Example Robotics",
            job_title="AI Quality Engineer",
            source=BossJobAdapter.display_name,
            source_url="https://www.zhipin.com/job_detail/archived123.html",
            source_external_id="archived123",
            listing_status=ACTIVE_PUBLIC,
            status=ApplicationStatus.ARCHIVED,
        )
    )
    approval_store = PlatformExecutionApprovalStore(tmp_path / "approvals.sqlite3")
    approval_store.set_global_external_writes_enabled(
        True,
        confirmation=GLOBAL_EXTERNAL_WRITE_ENABLE_CONFIRMATION,
    )
    approval_store.create_automation_campaign(
        plugin_name="boss_jobs_candidate",
        allowed_domain="zhipin.com",
        job_title_terms=["AI Quality Engineer"],
        expires_at=(datetime.now(timezone.utc) + timedelta(hours=1)).isoformat(),
        max_applications=1,
        max_hr_messages=0,
    )
    adapter = _ExactTargetAdapter()
    service = BossTargetedJobVerificationService(
        repository,
        adapter,  # type: ignore[arg-type]
        approval_store,
    )

    result = service.execute_next(headless=False)

    assert result.status == "no_target"
    assert adapter.calls == 0
    saved = repository.get_opportunity("job_archived")
    assert saved is not None
    assert saved.listing_status == ACTIVE_PUBLIC
    assert saved.status is ApplicationStatus.ARCHIVED


def test_failed_exact_target_is_recorded_before_access_and_not_retried(
    tmp_path,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.upsert_opportunity(
        JobOpportunity(
            opportunity_id="job_failed",
            company_name="Example Robotics",
            job_title="AI Quality Engineer",
            source=BossJobAdapter.display_name,
            source_url="https://www.zhipin.com/job_detail/failed123.html",
            source_external_id="failed123",
            listing_status="needs_live_verification",
        )
    )
    approval_store = PlatformExecutionApprovalStore(tmp_path / "approvals.sqlite3")
    approval_store.set_global_external_writes_enabled(
        True,
        confirmation=GLOBAL_EXTERNAL_WRITE_ENABLE_CONFIRMATION,
    )
    approval_store.create_automation_campaign(
        plugin_name="boss_jobs_candidate",
        allowed_domain="zhipin.com",
        job_title_terms=["AI Quality Engineer"],
        expires_at=(datetime.now(timezone.utc) + timedelta(hours=1)).isoformat(),
        max_applications=1,
        max_hr_messages=0,
    )
    adapter = _FailingExactTargetAdapter()
    service = BossTargetedJobVerificationService(
        repository,
        adapter,  # type: ignore[arg-type]
        approval_store,
    )

    try:
        service.execute_next(headless=False)
    except RuntimeError as exc:
        assert str(exc) == "ambiguous redirect"
    else:
        raise AssertionError("the first ambiguous result must stop")

    second = service.execute_next(headless=False)
    assert second.status == "no_target"
    assert adapter.calls == 1
    assert service.has_matching_target() is False


def test_attempt_key_is_stable_across_campaign_rotation() -> None:
    first = BossTargetedJobVerificationService._attempt_key(
        "campaign_a",
        "job_once",
    )
    second = BossTargetedJobVerificationService._attempt_key(
        "campaign_b",
        "job_once",
    )

    assert first == second


def test_compatible_replacement_is_imported_as_the_resolved_opportunity(
    tmp_path,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.upsert_opportunity(
        JobOpportunity(
            opportunity_id="job_original",
            company_name="Example Robotics",
            job_title="AI Quality Engineer",
            source=BossJobAdapter.display_name,
            source_url="https://www.zhipin.com/job_detail/original123.html",
            source_external_id="original123",
            listing_status="needs_live_verification",
        )
    )
    approval_store = PlatformExecutionApprovalStore(tmp_path / "approvals.sqlite3")
    approval_store.set_global_external_writes_enabled(
        True,
        confirmation=GLOBAL_EXTERNAL_WRITE_ENABLE_CONFIRMATION,
    )
    approval_store.create_automation_campaign(
        plugin_name="boss_jobs_candidate",
        allowed_domain="zhipin.com",
        job_title_terms=["AI Quality"],
        expires_at=(datetime.now(timezone.utc) + timedelta(hours=1)).isoformat(),
        max_applications=1,
        max_hr_messages=0,
    )
    adapter = _CompatibleReplacementAdapter()
    service = BossTargetedJobVerificationService(
        repository,
        adapter,  # type: ignore[arg-type]
        approval_store,
    )

    result = service.execute_next(headless=False)

    assert result.status == "verified"
    assert result.created == 1
    assert result.opportunity_id != "job_original"
    replacement = repository.get_opportunity(result.opportunity_id)
    assert replacement is not None
    assert replacement.source_external_id == "replacement456"
    assert replacement.listing_status == ACTIVE_PUBLIC


def test_visible_existing_contact_marks_hr_chat_and_blocks_duplicate_application(
    tmp_path,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.upsert_opportunity(
        JobOpportunity(
            opportunity_id="job_existing_chat",
            company_name="Example Robotics",
            job_title="AI Quality Engineer",
            source=BossJobAdapter.display_name,
            source_url="https://www.zhipin.com/job_detail/existing123.html",
            source_external_id="existing123",
            listing_status="needs_live_verification",
        )
    )
    approval_store = PlatformExecutionApprovalStore(tmp_path / "approvals.sqlite3")
    approval_store.set_global_external_writes_enabled(
        True,
        confirmation=GLOBAL_EXTERNAL_WRITE_ENABLE_CONFIRMATION,
    )
    approval_store.create_automation_campaign(
        plugin_name="boss_jobs_candidate",
        allowed_domain="zhipin.com",
        job_title_terms=["AI Quality Engineer"],
        expires_at=(datetime.now(timezone.utc) + timedelta(hours=1)).isoformat(),
        max_applications=1,
        max_hr_messages=0,
    )
    service = BossTargetedJobVerificationService(
        repository,
        _AlreadyContactedAdapter(),  # type: ignore[arg-type]
        approval_store,
    )

    result = service.execute_next(headless=False)

    assert result.status == "already_contacted"
    saved = repository.get_opportunity("job_existing_chat")
    assert saved is not None
    assert saved.status is ApplicationStatus.HR_CHAT
    assert "禁止重复投递" in saved.next_action
