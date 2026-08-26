from __future__ import annotations

from desktop_reply_agent.browser_application_workflow import (
    BrowserApplicationWorkflowService,
)
from desktop_reply_agent.career_models import (
    ApplicationDraft,
    JobOpportunity,
    application_draft_content_hash,
    candidate_profile_fingerprint,
    opportunity_source_fingerprint,
)
from desktop_reply_agent.career_store import CareerRepository


def test_browser_workflow_blocks_submission_without_approved_draft(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    opportunity = JobOpportunity(
        "job_a",
        company_name="甲公司",
        job_title="AI工程师",
        source_url="https://www.zhipin.com/job_detail/example.html",
    )
    repository.upsert_opportunity(opportunity)

    plan = BrowserApplicationWorkflowService(repository).plan("job_a")

    assert plan["executionMode"] == "dry_run"
    assert plan["liveExecutionEnabled"] is False
    assert plan["applicationPreviewEnabled"] is True
    assert plan["platformPlugin"]["name"] == "boss_jobs_candidate"
    assert plan["executor"]["upstreamBase"] == "LangHire"
    assert plan["executor"]["mode"] == "preview_only"
    submit = next(item for item in plan["steps"] if item["step"] == "submit_application")
    assert submit["status"] == "blocked"


def test_browser_workflow_blocks_unknown_platform_even_with_approved_draft(
    tmp_path,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    opportunity = JobOpportunity(
        "job_unknown",
        company_name="乙公司",
        job_title="数据工程师",
        source_url="https://jobs.unknown.example/position/1",
    )
    repository.upsert_opportunity(opportunity)

    plan = BrowserApplicationWorkflowService(repository).plan("job_unknown")

    plugin_step = next(
        item for item in plan["steps"] if item["step"] == "resolve_platform_plugin"
    )
    assert plan["platformPlugin"] is None
    assert plan["applicationPreviewEnabled"] is False
    assert plugin_step["status"] == "blocked"


def test_new_draft_invalidates_an_older_draft_approval(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    opportunity = JobOpportunity(
        "job_a",
        company_name="甲公司",
        job_title="AI工程师",
        source_url="https://www.zhipin.com/job_detail/example.html",
    )
    repository.upsert_opportunity(opportunity)
    old_content_hash = application_draft_content_hash("旧版简历", "旧版消息")
    old_source_fingerprint = opportunity_source_fingerprint(opportunity)
    profile_fingerprint = candidate_profile_fingerprint(repository.load_profile())
    analysis_context_fingerprint = repository.analysis_context_fingerprint("job_a")
    repository.save_application_draft(
        ApplicationDraft(
            draft_id="draft_old",
            opportunity_id="job_a",
            resume_markdown="旧版简历",
            message_draft="旧版消息",
            status="approved",
            content_hash=old_content_hash,
            source_fingerprint=old_source_fingerprint,
            profile_fingerprint=profile_fingerprint,
            analysis_context_fingerprint=analysis_context_fingerprint,
            approved_content_hash=old_content_hash,
            approved_source_fingerprint=old_source_fingerprint,
            approved_profile_fingerprint=profile_fingerprint,
            approved_analysis_context_fingerprint=analysis_context_fingerprint,
            approved_at="2026-07-01T00:00:00+00:00",
            created_at="2026-07-01T00:00:00+00:00",
            updated_at="2026-07-01T00:00:00+00:00",
        )
    )
    repository.save_application_draft(
        ApplicationDraft(
            draft_id="draft_new",
            opportunity_id="job_a",
            resume_markdown="新版简历",
            message_draft="新版消息",
            content_hash=application_draft_content_hash("新版简历", "新版消息"),
            source_fingerprint=old_source_fingerprint,
            profile_fingerprint=profile_fingerprint,
            analysis_context_fingerprint=analysis_context_fingerprint,
            status="draft",
            created_at="2026-07-02T00:00:00+00:00",
            updated_at="2026-07-02T00:00:00+00:00",
        )
    )

    plan = BrowserApplicationWorkflowService(repository).plan("job_a")

    submit = next(item for item in plan["steps"] if item["step"] == "submit_application")
    contact = next(item for item in plan["steps"] if item["step"] == "contact_hr")
    assert submit["status"] == "blocked"
    assert contact["status"] == "blocked"
