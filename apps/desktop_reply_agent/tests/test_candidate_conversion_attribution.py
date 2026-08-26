from __future__ import annotations

from desktop_reply_agent.candidate_automation_store import CandidateAutomationStore
from desktop_reply_agent.candidate_conversion_attribution import (
    CandidateConversionAttributionService,
)
from desktop_reply_agent.career_models import (
    ApplicationDraft,
    JobOpportunity,
    application_draft_content_hash,
)
from desktop_reply_agent.career_store import CareerRepository


def test_conversion_sync_is_idempotent_and_keeps_exact_versions(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    store = CandidateAutomationStore(tmp_path / "automation.sqlite3")
    jd = "负责AI Agent应用、Python服务、检索增强、工具调用、测试评测和线上稳定性建设。" * 3
    opportunity = JobOpportunity(
        "job_exact",
        company_name="示例科技",
        job_title="AI Agent开发工程师",
        source="boss_jobs_candidate",
        source_url="https://www.zhipin.com/job_detail/job_exact.html",
        jd_text=jd,
        search_direction_ids=["ai_software"],
        search_directions=["AI应用与软件工程"],
    )
    repository.upsert_opportunity(opportunity)
    message = "您好，我做过可运行的智能体系统，包含检索、工具调用和测试评测，希望进一步了解岗位。"
    repository.save_application_draft(
        ApplicationDraft(
            draft_id="draft_exact_v1",
            opportunity_id="job_exact",
            resume_markdown="# 岗位专属简历",
            message_draft=message,
            status="approved",
            content_hash=application_draft_content_hash(
                "# 岗位专属简历", message
            ),
            source_fingerprint="b" * 64,
            profile_fingerprint="c" * 64,
            analysis_context_fingerprint="d" * 64,
            resume_revision_id="resume_exact_v1",
            resume_revision_content_hash="a" * 64,
            approved_content_hash=application_draft_content_hash(
                "# 岗位专属简历", message
            ),
            approved_source_fingerprint="b" * 64,
            approved_profile_fingerprint="c" * 64,
            approved_analysis_context_fingerprint="d" * 64,
            approved_resume_revision_id="resume_exact_v1",
            approved_resume_revision_content_hash="a" * 64,
            approved_at="2026-08-15T01:00:00+00:00",
        )
    )
    store.record_confirmed_outgoing_message(
        conversation_id="conversation_exact",
        opportunity_id="job_exact",
        recruiter_name="李女士",
        company_name="示例科技",
        job_title="AI Agent开发工程师",
        message_text=message,
        platform_confirmation_ref="visible_message_exact",
        action_type="first_outreach",
        observed_at="2026-08-15T02:00:00+00:00",
    )
    store.record_inbox_snapshot(
        {
            "observedAt": "2026-08-15T02:05:00+00:00",
            "conversations": [
                {
                    "conversationId": "conversation_exact",
                    "recruiterName": "李女士",
                    "companyName": "示例科技",
                    "jobTitle": "AI Agent开发工程师",
                    "opportunityId": "job_exact",
                    "messages": [
                        {
                            "direction": "recruiter",
                            "text": "项目经验很匹配，方便发一份简历并约线上面试吗？",
                            "externalMessageId": "recruiter_reply_exact",
                            "observedAt": "2026-08-15T02:05:00+00:00",
                        }
                    ],
                }
            ],
        }
    )

    service = CandidateConversionAttributionService(repository, store)
    first = service.sync_from_local_truth()
    second = service.sync_from_local_truth()
    snapshot = service.snapshot()

    assert first["created"] > 0
    assert second["created"] == 0
    assert snapshot["eventCounts"]["first_outreach_confirmed"] == 1
    assert snapshot["eventCounts"]["qualified_reply_observed"] == 1
    assert snapshot["eventCounts"]["resume_requested"] == 1
    assert snapshot["eventCounts"]["interview_invited"] == 1
    assert snapshot["performance"]["resumeRevision"][0]["value"] == "resume_exact_v1"
    assert snapshot["performance"]["outreachVariant"][0]["sent"] == 1


def test_outreach_experiment_assignment_is_deterministic_and_immutable(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    store = CandidateAutomationStore(tmp_path / "automation.sqlite3")
    opportunity = JobOpportunity(
        "job_experiment",
        company_name="实验公司",
        job_title="Python工程师",
    )
    repository.upsert_opportunity(opportunity)
    service = CandidateConversionAttributionService(repository, store)

    first = service.assign_outreach_variant(
        opportunity, platform_id="boss_jobs_candidate"
    )
    second = service.assign_outreach_variant(
        opportunity, platform_id="boss_jobs_candidate"
    )

    assert first == second
    assert first["variantId"] in {"short", "balanced", "technical"}
    assert len(store.list_outreach_assignments()) == 1
