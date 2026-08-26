from __future__ import annotations

import json
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from desktop_reply_agent.career_models import (
    ApplicationDraft,
    JobOpportunity,
    application_draft_content_hash,
    candidate_profile_fingerprint,
    opportunity_source_fingerprint,
)
from desktop_reply_agent.career_store import CareerRepository
from desktop_reply_agent.platform_application_preview import (
    PlatformApplicationPreviewService,
)
from candidate_platform_plugins import (
    EXECUTION_APPROVAL_CONFIRMATION,
    GLOBAL_EXTERNAL_WRITE_ENABLE_CONFIRMATION,
)


def _approved_draft(repository: CareerRepository) -> ApplicationDraft:
    opportunity = JobOpportunity(
        "job_a",
        company_name="甲公司",
        job_title="AI工程师",
        source_url="https://www.zhipin.com/job_detail/example.html",
        field_provenance={
            "source_url": {
                "source": "boss_browser_companion",
                "userOpenedSnapshot": True,
            }
        },
    )
    repository.upsert_opportunity(opportunity)
    content_hash = application_draft_content_hash("简历正文", "您好，我想了解这个岗位")
    source_fingerprint = opportunity_source_fingerprint(opportunity)
    profile_fingerprint = candidate_profile_fingerprint(repository.load_profile())
    analysis_fingerprint = repository.analysis_context_fingerprint("job_a")
    draft = ApplicationDraft(
        draft_id="draft_approved",
        opportunity_id="job_a",
        resume_markdown="简历正文",
        message_draft="您好，我想了解这个岗位",
        status="approved",
        content_hash=content_hash,
        source_fingerprint=source_fingerprint,
        profile_fingerprint=profile_fingerprint,
        analysis_context_fingerprint=analysis_fingerprint,
        approved_content_hash=content_hash,
        approved_source_fingerprint=source_fingerprint,
        approved_profile_fingerprint=profile_fingerprint,
        approved_analysis_context_fingerprint=analysis_fingerprint,
        approved_at="2026-07-26T00:00:00+00:00",
    )
    repository.save_application_draft(draft)
    return draft


def _enable_external_writes(service: PlatformApplicationPreviewService) -> None:
    service.approval_store.set_global_external_writes_enabled(
        True,
        confirmation=GLOBAL_EXTERNAL_WRITE_ENABLE_CONFIRMATION,
    )


def test_global_interlock_requires_trusted_desktop_confirmation(tmp_path) -> None:
    service = PlatformApplicationPreviewService(
        CareerRepository(tmp_path / "career.sqlite3")
    )

    with pytest.raises(PermissionError, match="可信桌面"):
        service.set_global_external_writes_enabled(
            True,
            confirmation=GLOBAL_EXTERNAL_WRITE_ENABLE_CONFIRMATION,
        )

    status = service.set_global_external_writes_enabled(
        True,
        confirmation=GLOBAL_EXTERNAL_WRITE_ENABLE_CONFIRMATION,
        trusted_desktop_confirmation=True,
    )
    assert status["globalExternalWritesEnabled"] is True

    locked = service.set_global_external_writes_enabled(False)
    assert locked["globalExternalWritesEnabled"] is False


def _trusted_execution_result(
    service: PlatformApplicationPreviewService,
    request: dict[str, object],
) -> dict[str, object]:
    final_control = {
        "index": 12,
        "label": "立即投递",
        "controlHash": "b" * 64,
    }
    stored = service.approval_store.register_preview(
        request_preview_id=str(request["previewId"]),
        binding_hash=str(request["previewId"]),
        page_snapshot_hash="a" * 64,
        final_control_hash="b" * 64,
        target_url=str(request["approvalBinding"]["targetUrl"]),
        final_control=final_control,
        ready=True,
    )
    return {
        "request_preview_id": request["previewId"],
        "binding_hash": request["previewId"],
        "target_url": request["approvalBinding"]["targetUrl"],
        "current_url": request["approvalBinding"]["targetUrl"],
        "page_snapshot_hash": "a" * 64,
        "final_control_hash": "b" * 64,
        "final_control": final_control,
        "final_control_count": 1,
        "ready_for_review": True,
        "execution_preview_id": stored["executionPreviewId"],
    }


def test_preview_binds_approved_draft_plugin_and_attachment(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    draft = _approved_draft(repository)
    resume = tmp_path / "resume.pdf"
    resume.write_bytes(b"%PDF-1.7 test resume")

    preview = PlatformApplicationPreviewService(repository).create(
        draft.draft_id,
        resume_path=resume,
    )

    assert len(preview["previewId"]) == 64
    assert preview["plugin"]["name"] == "boss_jobs_candidate"
    assert preview["attachment"]["available"] is True
    assert preview["approvalBinding"]["resumeSha256"] == preview["attachment"]["sha256"]
    assert preview["executionMode"] == "preview_only"
    assert preview["liveSubmitEnabled"] is False
    assert "不得发送消息" in preview["taskPrompt"]


def test_preview_rejects_unapproved_draft(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    opportunity = JobOpportunity(
        "job_a",
        company_name="甲公司",
        job_title="AI工程师",
        source_url="https://www.zhipin.com/job_detail/example.html",
    )
    repository.upsert_opportunity(opportunity)
    draft = ApplicationDraft(
        draft_id="draft_unapproved",
        opportunity_id="job_a",
        resume_markdown="简历正文",
        message_draft="消息",
        content_hash=application_draft_content_hash("简历正文", "消息"),
        source_fingerprint=opportunity_source_fingerprint(opportunity),
        profile_fingerprint=candidate_profile_fingerprint(repository.load_profile()),
        analysis_context_fingerprint=repository.analysis_context_fingerprint("job_a"),
    )
    repository.save_application_draft(draft)

    try:
        PlatformApplicationPreviewService(repository).create(draft.draft_id)
    except ValueError as exc:
        assert "逐岗位批准" in str(exc)
    else:
        raise AssertionError("未批准草稿不应生成平台预览")


def test_preview_rejects_previously_approved_draft_after_listing_expires(
    tmp_path,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    draft = _approved_draft(repository)
    opportunity = repository.get_opportunity("job_a")
    assert opportunity is not None
    opportunity.listing_status = "expired"
    opportunity.listing_status_reason = "该职位已失效"
    repository.upsert_opportunity(opportunity)

    with pytest.raises(ValueError, match="已失效"):
        PlatformApplicationPreviewService(repository).create(draft.draft_id)


def test_trusted_service_approves_only_current_matching_execution_result(
    tmp_path,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    draft = _approved_draft(repository)
    resume = tmp_path / "resume.pdf"
    resume.write_bytes(b"%PDF-1.7 test resume")
    service = PlatformApplicationPreviewService(repository)
    request = service.create(draft.draft_id, resume_path=resume)
    result = _trusted_execution_result(service, request)

    grant = service.approve_execution(
        request_payload=request,
        result_payload=result,
        trusted_desktop_confirmation=True,
    )

    assert grant.binding_hash == request["previewId"]
    assert len(grant.token) >= 48


def test_trusted_service_rejects_execution_result_for_another_request(
    tmp_path,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    draft = _approved_draft(repository)
    service = PlatformApplicationPreviewService(repository)
    request = service.create(draft.draft_id)
    result = {
        "request_preview_id": "f" * 64,
        "binding_hash": request["previewId"],
        "target_url": request["approvalBinding"]["targetUrl"],
        "current_url": request["approvalBinding"]["targetUrl"],
        "page_snapshot_hash": "a" * 64,
        "final_control_hash": "b" * 64,
        "final_control": {"controlHash": "b" * 64},
        "final_control_count": 1,
        "ready_for_review": True,
    }

    try:
        service.register_execution_result(
            request_payload=request,
            result_payload=result,
        )
    except ValueError as exc:
        assert "不属于" in str(exc)
    else:
        raise AssertionError("不同预览的执行结果不应获得批准")


def test_trusted_service_writes_executor_grant_only_to_bound_local_path(
    tmp_path,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    draft = _approved_draft(repository)
    service = PlatformApplicationPreviewService(repository)
    request = service.create(draft.draft_id)
    result = _trusted_execution_result(service, request)
    execution_preview_id = str(result["execution_preview_id"])
    grant_file = tmp_path / f"execution_{execution_preview_id}.grant.json"
    result.update(
        {
            "approvalDatabasePath": str(service.approval_store.database_path),
            "grantFile": str(grant_file),
        }
    )

    written = service.write_execution_grant(
        request_payload=request,
        result_payload=result,
        confirmation=EXECUTION_APPROVAL_CONFIRMATION,
    )

    assert written == grant_file
    grant_payload = json.loads(written.read_text(encoding="utf-8"))
    assert grant_payload["executionPreviewId"] == execution_preview_id
    assert len(grant_payload["token"]) >= 48
    assert not grant_file.with_suffix(".grant.json.tmp").exists()


def test_trusted_service_rejects_unbound_grant_path(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    draft = _approved_draft(repository)
    service = PlatformApplicationPreviewService(repository)
    request = service.create(draft.draft_id)
    result = {
        "execution_preview_id": "c" * 64,
        "approvalDatabasePath": str(service.approval_store.database_path),
        "grantFile": str(tmp_path / "other.json"),
    }

    try:
        service.write_execution_grant(
            request_payload=request,
            result_payload=result,
            confirmation=EXECUTION_APPROVAL_CONFIRMATION,
        )
    except ValueError as exc:
        assert "位置不可信" in str(exc)
    else:
        raise AssertionError("桌面端不应向执行器指定的任意位置写审批凭证")


def test_desktop_service_creates_bounded_platform_automation_campaign(
    tmp_path,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    _approved_draft(repository)
    service = PlatformApplicationPreviewService(repository)
    _enable_external_writes(service)

    campaign = service.create_automation_campaign(
        opportunity_id="job_a",
        job_title_terms=["AI工程师", "大模型"],
        expires_at=(
            datetime.now(timezone.utc) + timedelta(hours=24)
        ).isoformat(),
        max_applications=30,
        max_hr_messages=60,
    )

    assert campaign["pluginName"] == "boss_jobs_candidate"
    assert campaign["allowedDomain"] == "zhipin.com"
    assert campaign["jobTitleTerms"] == ["ai工程师", "大模型"]
    assert campaign["maxApplications"] == 30
    assert service.pause_all_automation_campaigns() == 1
    assert service.list_automation_campaigns()[0]["status"] == "paused"


def test_active_campaign_replaces_per_job_draft_approval_for_auto_request(
    tmp_path,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    approved = _approved_draft(repository)
    automatic_draft = replace(
        approved,
        draft_id="draft_auto",
        status="draft",
        approved_content_hash="",
        approved_source_fingerprint="",
        approved_profile_fingerprint="",
        approved_analysis_context_fingerprint="",
        approved_at="",
    )
    repository.save_application_draft(automatic_draft)
    service = PlatformApplicationPreviewService(repository)
    _enable_external_writes(service)
    campaign = service.create_automation_campaign(
        opportunity_id="job_a",
        job_title_terms=["AI工程师"],
        expires_at=(
            datetime.now(timezone.utc) + timedelta(hours=24)
        ).isoformat(),
        max_applications=30,
        max_hr_messages=60,
    )

    request = service.create(
        automatic_draft.draft_id,
        automation_campaign_id=str(campaign["campaignId"]),
    )

    assert request["approvalBinding"]["authorizationMode"] == "automation_campaign"
    assert (
        request["approvalBinding"]["automationCampaignId"]
        == campaign["campaignId"]
    )
    assert request["liveSubmitEnabled"] is True
    assert request["executionMode"] == "campaign_authorized_single_write"
    assert "AUTOMATION_CAMPAIGN_SINGLE_WRITE" in request["taskPrompt"]


def test_campaign_exact_target_snapshot_can_prepare_auto_request(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    draft = _approved_draft(repository)
    opportunity = repository.get_opportunity("job_a")
    assert opportunity is not None
    opportunity.field_provenance["source_url"] = {
        "source": "boss_campaign_exact_target_verification",
        "userOpenedSnapshot": False,
        "campaignBoundExactTargetSnapshot": True,
    }
    repository.upsert_opportunity(opportunity)
    service = PlatformApplicationPreviewService(repository)
    _enable_external_writes(service)
    campaign = service.create_automation_campaign(
        opportunity_id="job_a",
        job_title_terms=[opportunity.job_title],
        expires_at=(datetime.now(timezone.utc) + timedelta(hours=1)).isoformat(),
        max_applications=1,
        max_hr_messages=0,
    )
    opportunity = repository.get_opportunity("job_a")
    assert opportunity is not None
    opportunity.field_provenance["source_url"]["campaignId"] = campaign[
        "campaignId"
    ]
    repository.upsert_opportunity(opportunity)

    request = service.create(
        draft.draft_id,
        automation_campaign_id=str(campaign["campaignId"]),
    )

    assert request["approvalBinding"]["authorizationMode"] == "automation_campaign"
    assert request["liveSubmitEnabled"] is True
