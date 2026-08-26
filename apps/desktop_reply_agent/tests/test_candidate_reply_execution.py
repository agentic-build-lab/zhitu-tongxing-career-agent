from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from candidate_platform_plugins import GLOBAL_EXTERNAL_WRITE_ENABLE_CONFIRMATION
from desktop_reply_agent.candidate_automation_store import CandidateAutomationStore
from desktop_reply_agent.candidate_reply_execution import (
    CandidateReplyExecutionService,
)
from desktop_reply_agent.candidate_reply_queue import CandidateReplyQueueService
from desktop_reply_agent.boss_desktop_execution import BossDesktopExecutionRequest
from desktop_reply_agent.career_models import (
    ApplicationDraft,
    ApplicationStatus,
    CandidateProfile,
    JobOpportunity,
    application_draft_content_hash,
    opportunity_source_fingerprint,
)
from desktop_reply_agent.career_store import CareerRepository
from desktop_reply_agent.learning_plan import LearningPlanService
from desktop_reply_agent.platform_application_preview import (
    PlatformApplicationPreviewService,
)


def test_low_risk_hr_reply_is_bound_to_latest_message_and_campaign(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.save_profile(
        CandidateProfile(
            display_name="测试候选人",
            target_roles=["AI工程师"],
            preferred_cities=["北京"],
            skills=["Python", "PyTorch"],
        )
    )
    repository.upsert_opportunity(
        JobOpportunity(
            "job_a",
            company_name="甲公司",
            job_title="AI工程师",
            source_url="https://www.zhipin.com/job_detail/a.html",
            jd_text="负责AI系统研发",
        )
    )
    platform = PlatformApplicationPreviewService(repository)
    platform.approval_store.set_global_external_writes_enabled(
        True,
        confirmation=GLOBAL_EXTERNAL_WRITE_ENABLE_CONFIRMATION,
    )
    campaign = platform.create_automation_campaign(
        opportunity_id="job_a",
        job_title_terms=["AI工程师"],
        expires_at=(
            datetime.now(timezone.utc) + timedelta(hours=24)
        ).isoformat(),
        max_applications=10,
        max_hr_messages=10,
    )
    store = CandidateAutomationStore(tmp_path / "candidate_automation.sqlite3")
    store.record_inbox_snapshot(
        {
            "observedAt": "2026-07-26T04:00:00+00:00",
            "conversations": [
                {
                    "conversationId": "conversation_a",
                    "recruiterName": "王女士",
                    "companyName": "甲公司",
                    "jobTitle": "AI工程师",
                    "unreadCount": 1,
                    "lastMessage": {
                        "direction": "recruiter",
                        "text": "岗位需要熟悉Java，想了解你的技术栈",
                        "externalMessageId": "message_a",
                        "timeText": "2026-07-26T04:00:00+00:00",
                    },
                }
            ],
            "activeConversation": None,
        }
    )
    prepared = CandidateReplyQueueService(repository, store).prepare_pending()
    claimed, _token = store.claim_next_reply()

    request = CandidateReplyExecutionService(
        repository,
        store,
        platform,
    ).create_request(
        str(claimed["reply_id"]),
        campaign_id=str(campaign["campaignId"]),
    )

    assert prepared["prepared"] == 1
    assert request["approvalBinding"]["expectedActionKind"] == "hr_message"
    assert (
        request["approvalBinding"]["automationCampaignId"]
        == campaign["campaignId"]
    )
    assert request["expectedOutcomeText"] in request["taskPrompt"]
    assert request["approvalBinding"]["triggerMessageFingerprint"] == (
        claimed["trigger_message_fingerprint"]
    )
    assert {
        "recruiterName": "王女士",
        "companyName": "甲公司",
        "jobTitle": "AI工程师",
        "conversationId": "conversation_a",
        "expectedInboundText": "岗位需要熟悉Java，想了解你的技术栈",
    }.items() <= request["desktopBinding"].items()
    assert request["approvalBinding"]["desktopBindingSha256"]
    assert (
        repository.get_opportunity("job_a").status
        is ApplicationStatus.HR_CHAT
    )
    requirements = repository.list_job_requirements("job_a")
    assert any(
        item.source_kind == "hr_chat"
        and "Java" in item.requirement_text
        for item in requirements
    )
    plans = LearningPlanService(repository).repository.list_plans()
    assert len(plans) == 1
    plan_payload = LearningPlanService(repository).get_plan(plans[0].plan_id)
    hr_requirement_ids = {
        item.requirement_id
        for item in requirements
        if item.source_kind == "hr_chat"
    }
    assert any(
        hr_requirement_ids.intersection(item["requirement_refs"])
        for item in plan_payload["gaps"]
    )


def test_resume_reply_request_binds_one_chinese_named_attachment(tmp_path) -> None:
    attachment_binding: dict[str, object] = {}

    class AttachmentResolver:
        def attachment_for_reply(self, reply_id: str) -> dict[str, object]:
            assert reply_id
            resume_path = tmp_path / "简历（甲公司-AI工程师）.pdf"
            resume_path.write_bytes(b"%PDF-bound-resume")
            from hashlib import sha256

            digest = sha256(resume_path.read_bytes()).hexdigest()
            return {
                "available": True,
                "path": str(resume_path),
                "sha256": digest,
                "sizeBytes": resume_path.stat().st_size,
                "displayName": resume_path.name,
                "artifactId": "resume_delivery_artifact_test",
                "blocker": "",
                **attachment_binding,
            }

    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.save_profile(CandidateProfile(display_name="测试候选人"))
    repository.upsert_opportunity(
        JobOpportunity(
            "job_resume",
            company_name="甲公司",
            job_title="AI工程师",
            source_url="https://www.zhipin.com/job_detail/resume.html",
        )
    )
    platform = PlatformApplicationPreviewService(repository)
    platform.approval_store.set_global_external_writes_enabled(
        True,
        confirmation=GLOBAL_EXTERNAL_WRITE_ENABLE_CONFIRMATION,
    )
    campaign = platform.create_automation_campaign(
        opportunity_id="job_resume",
        job_title_terms=["AI工程师"],
        expires_at=(datetime.now(timezone.utc) + timedelta(hours=1)).isoformat(),
        max_applications=1,
        max_hr_messages=1,
    )
    store = CandidateAutomationStore(tmp_path / "candidate_automation.sqlite3")
    store.record_inbox_snapshot(
        {
            "observedAt": "2026-08-15T02:00:00+00:00",
            "conversations": [
                {
                    "conversationId": "conversation_resume",
                    "recruiterName": "王女士",
                    "companyName": "甲公司",
                    "jobTitle": "AI工程师",
                    "unreadCount": 1,
                    "lastMessage": {
                        "direction": "recruiter",
                        "text": "方便发一份简历吗",
                        "externalMessageId": "message_resume",
                        "timeText": "刚刚",
                    },
                }
            ],
        }
    )
    item = store.list_reply_queue()[0]
    store.update_reply(
        str(item["reply_id"]),
        status="ready_for_automation",
        risk_level="low",
        reason="attachment bound",
        reply_text="您好，可以的，我把简历发您。",
        opportunity_id="job_resume",
    )
    claimed, _token = store.claim_next_reply()
    attachment_binding.update(
        {
            "bindingFingerprint": "d" * 64,
            "platformId": claimed["platform_id"],
            "accountScope": claimed["account_scope"],
            "conversationId": claimed["conversation_id"],
            "triggerMessageFingerprint": claimed["trigger_message_fingerprint"],
            "triggerMessageKey": claimed["trigger_message_key"],
        }
    )

    request = CandidateReplyExecutionService(
        repository,
        store,
        platform,
        attachment_resolver=AttachmentResolver(),
    ).create_request(
        str(claimed["reply_id"]),
        campaign_id=str(campaign["campaignId"]),
    )

    assert request["attachment"]["available"] is True
    assert request["attachment"]["displayName"] == "简历（甲公司-AI工程师）.pdf"
    assert request["approvalBinding"]["resumeSha256"] == request["attachment"]["sha256"]
    assert "不得选择其他简历" in request["taskPrompt"]
    desktop_request = BossDesktopExecutionRequest.from_payload(request)
    assert desktop_request.attachment_path == request["attachment"]["path"]
    assert desktop_request.attachment_display_name == "简历（甲公司-AI工程师）.pdf"
    assert desktop_request.attachment_binding_fingerprint == "d" * 64


def test_initial_outreach_uses_current_draft_and_separate_hr_quota(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.save_profile(
        CandidateProfile(
            display_name="候选人",
            education="本科",
            major="自动化",
            career_goal="AI应用工程师",
            target_roles=["AI应用工程师"],
            skills=["Python", "RAG", "Agent"],
            projects="已确认的智能体项目",
        )
    )
    opportunity = JobOpportunity(
        "job_initial",
        company_name="甲公司",
        job_title="AI应用工程师",
        source_url="https://www.zhipin.com/job_detail/initial.html",
        recruiter_name="王女士",
        jd_text="负责大模型应用开发、本地知识库和智能体工程化交付。" * 4,
        data_quality_state="qualified",
        listing_status="active_public",
    )
    repository.upsert_opportunity(opportunity)
    platform = PlatformApplicationPreviewService(repository)
    platform.approval_store.set_global_external_writes_enabled(
        True,
        confirmation=GLOBAL_EXTERNAL_WRITE_ENABLE_CONFIRMATION,
    )
    campaign = platform.create_automation_campaign(
        opportunity_id=opportunity.opportunity_id,
        job_title_terms=[opportunity.job_title],
        expires_at=(datetime.now(timezone.utc) + timedelta(hours=1)).isoformat(),
        max_applications=1,
        max_hr_messages=1,
    )
    opportunity.field_provenance["source_url"] = {
        "campaignBoundExactTargetSnapshot": True,
        "campaignId": campaign["campaignId"],
    }
    repository.upsert_opportunity(opportunity)
    resume = "# 候选人\n\nPython、RAG与Agent项目经验"
    message = (
        "您好，我做过多款智能体系统。\n\n"
        "其中一套与岗位方向匹配，希望有机会进一步沟通。"
    )
    draft = ApplicationDraft(
        draft_id="application_initial",
        opportunity_id=opportunity.opportunity_id,
        resume_markdown=resume,
        message_draft=message,
        content_hash=application_draft_content_hash(resume, message),
        source_fingerprint=opportunity_source_fingerprint(opportunity),
        profile_fingerprint=repository.candidate_facts_fingerprint(),
        analysis_context_fingerprint=repository.analysis_context_fingerprint(
            opportunity.opportunity_id
        ),
    )
    repository.save_application_draft(draft)

    request = CandidateReplyExecutionService(
        repository,
        CandidateAutomationStore(tmp_path / "candidate_automation.sqlite3"),
        platform,
    ).create_initial_outreach_request(
        draft.draft_id,
        campaign_id=str(campaign["campaignId"]),
    )

    assert request["expectedOutcomeText"] == message
    assert request["approvalBinding"]["expectedActionKind"] == "hr_message"
    assert request["approvalBinding"]["targetUrl"] == opportunity.source_url
    assert request["desktopBinding"] == {
        "conversationMode": "initial_outreach",
        "recruiterName": "王女士",
        "companyName": "甲公司",
        "jobTitle": "AI应用工程师",
        "conversationId": "initial_outreach:job_initial",
        "expectedInboundText": "",
    }

    existing_contact_service = CandidateReplyExecutionService(
        repository,
        CandidateAutomationStore(tmp_path / "candidate_automation.sqlite3"),
        platform,
    )
    with pytest.raises(ValueError, match="历史会话基线"):
        existing_contact_service.create_initial_outreach_request(
            draft.draft_id,
            campaign_id=str(campaign["campaignId"]),
            start_from_chat_list=True,
        )
    existing_contact_service.store.record_inbox_snapshot(
        {
            "schemaVersion": 1,
            "platformId": "boss_jobs",
            "observedAt": "2026-08-09T00:00:00+00:00",
            "conversations": [
                {
                    "conversationId": "boss-chat-1",
                    "recruiterName": "王女士",
                    "companyName": "甲公司",
                    "jobTitle": "AI应用工程师",
                    "unreadCount": 0,
                    "messages": [],
                }
            ],
            "activeConversation": None,
        },
        enqueue_replies=False,
    )
    existing_contact_request = existing_contact_service.create_initial_outreach_request(
        draft.draft_id,
        campaign_id=str(campaign["campaignId"]),
        start_from_chat_list=True,
    )
    assert (
        existing_contact_request["approvalBinding"]["targetUrl"]
        == "https://www.zhipin.com/web/geek/chat"
    )
    assert existing_contact_request["desktopBinding"]["recruiterName"] == "王女士"
    assert existing_contact_request["desktopBinding"]["conversationId"] == "boss-chat-1"
    existing_contact_service.store.record_confirmed_outgoing_message(
        conversation_id="boss-chat-1",
        opportunity_id=opportunity.opportunity_id,
        recruiter_name="王女士",
        company_name="甲公司",
        job_title="AI应用工程师",
        message_text=message,
        platform_confirmation_ref="confirmation-1",
        action_type="first_outreach",
    )
    with pytest.raises(ValueError, match="已经存在候选人消息"):
        existing_contact_service.create_initial_outreach_request(
            draft.draft_id,
            campaign_id=str(campaign["campaignId"]),
            start_from_chat_list=True,
        )
