from __future__ import annotations

from desktop_reply_agent.application_draft import ApplicationDraftService
from desktop_reply_agent.career_analysis import analyze_opportunity
from desktop_reply_agent.career_models import (
    ApplicationDraft,
    CandidateProfile,
    JobOpportunity,
    application_draft_content_hash,
    candidate_profile_fingerprint,
    opportunity_source_fingerprint,
)
from desktop_reply_agent.career_store import CareerRepository
from desktop_reply_agent.career_workflow import CareerWorkflowService
from desktop_reply_agent.job_detail_recording import JobDetailRecordingService
from desktop_reply_agent.job_requirement_ledger import JobRequirementLedgerService


def _old_jd() -> str:
    return (
        "负责旧版Python自动化系统开发、接口联调、测试与部署，"
        "要求本科及以上学历，熟悉Python、SQL和Git，具备良好的沟通能力与工程规范意识。"
    )


def _new_jd() -> str:
    return (
        "负责企业AI Agent工作流、MCP工具接口和RAG知识库的设计、开发、评测与部署，"
        "建设可恢复任务状态机、人工审批、安全审计和自动化测试体系。"
        "要求熟悉Python、FastAPI、LangGraph、Docker及大模型应用工程。"
    )


def test_record_job_details_preserves_identity_and_invalidates_derivations(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    profile = CandidateProfile(
        education="本科",
        major="自动化",
        target_roles=["AI Agent工程师"],
        skills=["Python"],
        projects="职业代理项目",
        career_goal="从事AI Agent工程",
    )
    repository.save_profile(profile)
    opportunity = JobOpportunity(
        "job_a",
        company_name="不可修改的甲公司",
        job_title="不可修改的Agent工程师",
        source_external_id="external-identity-1",
        source_url="https://old.example.com/job/a",
        jd_text=_old_jd(),
    )
    repository.upsert_opportunity(opportunity)
    repository.save_assessment(analyze_opportunity(profile, opportunity))
    JobRequirementLedgerService(repository).sync_opportunity("job_a")
    old_fingerprint = opportunity_source_fingerprint(
        repository.get_opportunity("job_a")  # type: ignore[arg-type]
    )
    resume = "# 旧版岗位简历"
    message = "您好，想沟通旧版岗位。"
    content_hash = application_draft_content_hash(resume, message)
    profile_fingerprint = candidate_profile_fingerprint(profile)
    analysis_context_fingerprint = repository.analysis_context_fingerprint("job_a")
    repository.save_application_draft(
        ApplicationDraft(
            draft_id="approved_old",
            opportunity_id="job_a",
            resume_markdown=resume,
            message_draft=message,
            status="approved",
            content_hash=content_hash,
            source_fingerprint=old_fingerprint,
            profile_fingerprint=profile_fingerprint,
            analysis_context_fingerprint=analysis_context_fingerprint,
            approved_content_hash=content_hash,
            approved_source_fingerprint=old_fingerprint,
            approved_profile_fingerprint=profile_fingerprint,
            approved_analysis_context_fingerprint=analysis_context_fingerprint,
            approved_at="2026-07-12T08:00:00+00:00",
        )
    )

    result = JobDetailRecordingService(repository).record(
        opportunity_id="job_a",
        jd_text=_new_jd(),
        role_responsibilities="负责Agent工作流、MCP工具、安全审计和质量评测。",
        source_url="https://careers.example.com/jobs/agent-1",
        source_title="甲公司招聘官网｜Agent工程师",
        captured_at="2026-07-13T20:30:00+08:00",
        source_type="company_official",
        collector="codex",
    )

    saved = repository.get_opportunity("job_a")
    assert saved is not None
    assert saved.company_name == "不可修改的甲公司"
    assert saved.job_title == "不可修改的Agent工程师"
    assert saved.source_external_id == "external-identity-1"
    assert saved.jd_text == _new_jd()
    assert saved.source_title == "甲公司招聘官网｜Agent工程师"
    assert saved.captured_at == "2026-07-13T12:30:00+00:00"
    assert saved.data_quality_state == "qualified"
    assert repository.get_assessment("job_a") is None
    assert repository.list_job_requirements("job_a") == []
    assert ApplicationDraftService(repository).get("approved_old")[
        "approvalCurrent"
    ] is False
    assert CareerWorkflowService(repository).plan("job_a")["nextWorkType"] == (
        "requirements_sync"
    )
    assert result["identityFieldsChanged"] is False
    assert result["invalidated"]["assessment"] is True  # type: ignore[index]
    assert result["invalidated"]["requirements"] > 0  # type: ignore[index,operator]
    assert result["invalidated"]["approvals"] == 1  # type: ignore[index]
    for field_name in (
        "jd_text",
        "role_responsibilities",
        "source_url",
        "source_title",
        "captured_at",
    ):
        provenance = saved.field_provenance[field_name]
        assert provenance["source_url"] == "https://careers.example.com/jobs/agent-1"
        assert provenance["source_type"] == "company_official"
        assert provenance["collector"] == "codex"
        assert len(provenance["value_hash"]) == 64


def test_record_job_details_rejects_unsafe_source_without_mutating_job(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.upsert_opportunity(
        JobOpportunity("job_a", company_name="甲公司", job_title="工程师")
    )

    try:
        JobDetailRecordingService(repository).record(
            opportunity_id="job_a",
            jd_text=_new_jd(),
            role_responsibilities="职责",
            source_url="file:///private/job.html",
            source_title="本地伪造页面",
        )
    except ValueError as exc:
        assert "HTTP" in str(exc)
    else:
        raise AssertionError("unsafe source URL must be rejected")

    saved = repository.get_opportunity("job_a")
    assert saved is not None
    assert saved.jd_text == ""
    assert saved.company_name == "甲公司"
    assert saved.job_title == "工程师"
