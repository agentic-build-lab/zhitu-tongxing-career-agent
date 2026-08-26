from __future__ import annotations

from desktop_reply_agent.career_analysis import analyze_opportunity
from desktop_reply_agent.career_conversation_context import (
    CareerConversationContextBuilder,
)
from desktop_reply_agent.career_models import (
    ApplicationDraft,
    CandidateProfile,
    CompanyResearchEvidence,
    JobOpportunity,
    application_draft_content_hash,
    opportunity_source_fingerprint,
)
from desktop_reply_agent.career_store import CareerRepository


def _repository(tmp_path) -> CareerRepository:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.save_profile(
        CandidateProfile(
            education="济南大学全日制本科",
            major="自动化",
            target_roles=["AI Agent工程师"],
            preferred_cities=["北京"],
            skills=["Python", "自动控制"],
            projects="搭建桌面职业代理",
            capability_summary="能够拆解并实现复杂自动化工作流",
        )
    )
    return repository


def test_context_is_dynamic_and_strictly_scoped_to_one_opportunity(tmp_path) -> None:
    repository = _repository(tmp_path)
    target = JobOpportunity(
        "job_a",
        company_name="甲公司",
        job_title="Agent工程师",
        city="北京",
        salary_text="20-30K",
        jd_text="负责构建Agent工作流与工具调用。",
    )
    other = JobOpportunity(
        "job_b",
        company_name="乙公司",
        job_title="控制算法工程师",
        jd_text="保密岗位B内容，不得泄漏。",
    )
    repository.upsert_opportunity(target)
    repository.upsert_opportunity(other)
    repository.save_assessment(analyze_opportunity(repository.load_profile(), target))
    repository.save_assessment(analyze_opportunity(repository.load_profile(), other))
    repository.save_research_evidence(
        CompanyResearchEvidence(
            evidence_id="evidence_a",
            opportunity_id="job_a",
            category="salary_benefits",
            source_url="https://example.com/a",
            source_title="甲公司招聘页",
            summary="公开岗位页写明薪资区间为20-30K。",
            confidence=90,
            citation_key="E-A001",
        )
    )
    repository.save_research_evidence(
        CompanyResearchEvidence(
            evidence_id="evidence_b",
            opportunity_id="job_b",
            category="risk",
            source_url="https://example.com/b",
            source_title="乙公司资料",
            summary="保密的乙公司负面证据。",
            confidence=80,
            citation_key="E-B001",
        )
    )
    content_hash = application_draft_content_hash("岗位简历", "您好，想沟通岗位。")
    source_fingerprint = opportunity_source_fingerprint(target)
    repository.save_application_draft(
        ApplicationDraft(
            draft_id="draft_a",
            opportunity_id="job_a",
            resume_markdown="岗位简历",
            message_draft="您好，想沟通岗位。",
            content_hash=content_hash,
            source_fingerprint=source_fingerprint,
        )
    )

    builder = CareerConversationContextBuilder(repository)
    first = "\n".join(builder.build("job_a").rules)

    assert "opportunity_id=job_a" in first
    assert "甲公司" in first
    assert "济南大学全日制本科" in first
    assert "Agent工作流" in first
    assert "E-A001" in first
    assert "状态=draft" in first
    assert "乙公司" not in first
    assert "保密岗位B" not in first
    assert "E-B001" not in first

    target.jd_text = "最新JD：重点要求LangGraph与Agent评测。"
    repository.upsert_opportunity(target)
    profile = repository.load_profile()
    profile.skills.append("LangGraph")
    repository.save_profile(profile)
    second = "\n".join(builder.build("job_a").rules)

    assert "最新JD" in second
    assert "LangGraph" in second
    assert "待刷新参考" in second
    assert "内容与当前JD绑定批准=无效或未批准" in second
    assert first != second


def test_missing_binding_fails_closed_instead_of_returning_stale_context(tmp_path) -> None:
    repository = _repository(tmp_path)

    try:
        CareerConversationContextBuilder(repository).build("missing_job")
    except ValueError as exc:
        assert "绑定岗位不存在" in str(exc)
    else:
        raise AssertionError("missing opportunity must fail closed")


def test_hr_context_exposes_core_target_but_not_internal_salary_floor(
    tmp_path,
) -> None:
    repository = _repository(tmp_path)
    profile = repository.load_profile()
    profile.salary_min_k = 10
    profile.salary_max_k = 30
    profile.salary_target_min_k = 15
    profile.salary_target_max_k = 25
    profile.preferred_work_scenarios = ["传统行业AI智能体落地"]
    repository.save_profile(profile)
    repository.upsert_opportunity(
        JobOpportunity(
            "salary_context",
            company_name="甲公司",
            job_title="AI应用工程师",
            jd_text="负责AI应用开发。",
        )
    )

    context = "\n".join(
        CareerConversationContextBuilder(repository).build("salary_context").rules
    )

    assert "对外核心薪资目标：15-25K/月" in context
    assert "10-30K/月" not in context
    assert "传统行业AI智能体落地" in context
