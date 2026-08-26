from __future__ import annotations

from desktop_reply_agent.career_data_quality import (
    CareerDataQualityService,
    format_data_quality_dashboard,
)
from desktop_reply_agent.career_models import (
    CandidateProfile,
    JobOpportunity,
    JobRequirement,
    OpportunityAssessment,
)
from desktop_reply_agent.career_store import CareerRepository
from desktop_reply_agent.career_tab import CareerTab
from desktop_reply_agent.career_workflow import CareerWorkflowService
from desktop_reply_agent.codex_control import CodexControlService
from desktop_reply_agent.company_research import CompanyResearchService
from desktop_reply_agent.job_requirement_ledger import JobRequirementLedgerService


COMPLETE_JD = (
    "负责企业AI Agent与自动化工作流开发，使用Python和FastAPI建设工具接口，"
    "实现任务状态管理、质量评测、自动化测试与Docker部署，并与产品和业务团队"
    "协作完成需求分析、上线监控、故障恢复及持续优化。"
)


def _job(
    opportunity_id: str,
    *,
    company_name: str = "示例公司",
    salary_text: str = "15-25K",
    jd_text: str = COMPLETE_JD,
    source_url: str = "https://example.com/jobs/agent",
    company_identity_key: str = "",
    company_identity_source: str = "",
    expires_at: str = "",
) -> JobOpportunity:
    return JobOpportunity(
        opportunity_id,
        company_name=company_name,
        job_title="AI Agent工程师",
        salary_text=salary_text,
        jd_text=jd_text,
        source_url=source_url,
        company_identity_key=company_identity_key,
        company_identity_source=company_identity_source,
        expires_at=expires_at,
    )


def _record_verified_core_research(
    repository: CareerRepository,
    opportunity_id: str,
) -> None:
    service = CompanyResearchService(repository)
    for category in ("company_stage", "industry_outlook", "risk"):
        service.record(
            opportunity_id=opportunity_id,
            category=category,
            source_url=f"https://evidence.example.com/{opportunity_id}/{category}",
            source_title=f"{category}核实资料",
            summary=f"{category}已通过公开资料核实。",
            confidence=80,
            claim_type="verified_fact",
            source_type="company_official",
            source_tier="primary",
        )


def test_empty_repository_has_explicit_zero_denominators(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")

    dashboard = CareerDataQualityService(repository).build_dashboard()

    assert dashboard.job_total == 0
    assert dashboard.complete_job_detail.denominator == 0
    assert dashboard.complete_job_detail.percentage == 0.0
    assert dashboard.verified_company_research_categories.denominator == 0
    assert dashboard.pending_eligibility_review_count == 0
    assert dashboard.priority_backfill_queue == ()
    rendered = format_data_quality_dashboard(dashboard)
    assert "0/0（暂无岗位）" in rendered
    assert "分母 = 隔离后的公司研究作用域 × 3 个核心分类" in rendered


def test_dashboard_reports_all_coverages_and_conservative_unknowns(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    complete = _job(
        "job_complete",
        company_identity_key="https://example.com/company/verified",
        company_identity_source="platform_company_url",
    )
    thin = _job(
        "job_thin",
        salary_text="薪资面议",
        jd_text="内部隐私JD正文不得出现在看板",
        source_url="",
    )
    repository.upsert_opportunity(complete)
    repository.upsert_opportunity(thin)
    repository.replace_job_requirements(
        complete.opportunity_id,
        [
            JobRequirement(
                requirement_id="req_python",
                opportunity_id=complete.opportunity_id,
                category="skill",
                canonical_name="Python",
                requirement_text="熟悉Python",
                importance="required",
            )
        ],
    )
    repository.save_assessment(
        OpportunityAssessment(
            opportunity_id=complete.opportunity_id,
            total_score=80,
            fit_score=80,
            salary_score=80,
            company_score=80,
            competition_score=80,
            long_term_score=80,
        )
    )
    _record_verified_core_research(repository, complete.opportunity_id)

    dashboard = CareerDataQualityService(repository).build_dashboard()

    assert dashboard.job_total == 2
    assert dashboard.quality_states["qualified"].numerator == 1
    assert dashboard.quality_states["lead"].numerator == 1
    assert dashboard.complete_job_detail.numerator == 1
    assert dashboard.structured_requirements.numerator == 1
    assert dashboard.formal_assessments.numerator == 1
    assert dashboard.verified_company_research_categories.numerator == 3
    assert dashboard.verified_company_research_categories.denominator == 6
    assert dashboard.fully_researched_company_scopes.numerator == 1
    assert dashboard.unknown_salary.numerator == 1
    assert dashboard.stable_company_identity.numerator == 1
    assert dashboard.stale_opportunities.numerator == 0
    rendered = format_data_quality_dashboard(dashboard)
    assert "内部隐私JD正文" not in rendered
    assert "job_thin" in rendered
    assert "可核实薪资范围" in rendered


def test_unverified_same_name_companies_do_not_share_research(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    first = _job("job_first", company_name="同名科技")
    second = _job("job_second", company_name="同名科技")
    repository.upsert_opportunity(first)
    repository.upsert_opportunity(second)
    _record_verified_core_research(repository, first.opportunity_id)

    dashboard = CareerDataQualityService(repository).build_dashboard()

    assert dashboard.verified_company_research_categories.numerator == 3
    assert dashboard.verified_company_research_categories.denominator == 6
    assert dashboard.fully_researched_company_scopes.numerator == 1
    assert dashboard.stable_company_identity.numerator == 0
    second_item = next(
        item
        for item in dashboard.priority_backfill_queue
        if item.opportunity_id == second.opportunity_id
    )
    assert sum(value.startswith("已核实公司研究：") for value in second_item.missing_items) == 3


def test_same_stable_company_identity_uses_one_research_denominator(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    identity_key = "https://example.com/company/shared"
    for opportunity_id in ("job_first", "job_second"):
        repository.upsert_opportunity(
            _job(
                opportunity_id,
                company_name="同一家公司",
                company_identity_key=identity_key,
                company_identity_source="platform_company_url",
            )
        )
    _record_verified_core_research(repository, "job_first")

    dashboard = CareerDataQualityService(repository).build_dashboard()

    assert dashboard.company_research_scope_count == 1
    assert dashboard.verified_company_research_categories.numerator == 3
    assert dashboard.verified_company_research_categories.denominator == 3
    assert dashboard.fully_researched_company_scopes.numerator == 1


def test_reported_claim_and_text_only_salary_remain_unknown(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    opportunity = _job("job_unknown", salary_text="待遇有竞争力")
    repository.upsert_opportunity(opportunity)
    CompanyResearchService(repository).record(
        opportunity_id=opportunity.opportunity_id,
        category="risk",
        source_url="https://community.example.com/risk",
        source_title="社区讨论",
        summary="有人讨论风险，但尚未核实。",
        confidence=90,
        claim_type="reported_claim",
        source_type="public_web",
        source_tier="secondary",
    )

    dashboard = CareerDataQualityService(repository).build_dashboard()

    assert dashboard.unknown_salary.numerator == 1
    assert dashboard.verified_company_research_categories.numerator == 0


def test_stale_ratio_and_backfill_limit_are_explicit(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.upsert_opportunity(
        _job("job_stale", expires_at="2020-01-01T00:00:00+00:00")
    )
    repository.upsert_opportunity(_job("job_a", jd_text="待补", source_url=""))
    repository.upsert_opportunity(_job("job_b", jd_text="待补", source_url=""))

    dashboard = CareerDataQualityService(repository).build_dashboard(backfill_limit=2)

    assert dashboard.quality_states["stale"].numerator == 1
    assert dashboard.stale_opportunities.numerator == 1
    assert len(dashboard.priority_backfill_queue) == 2
    assert dashboard.priority_backfill_queue[0].opportunity_id == "job_stale"


def test_real_workflow_eligibility_gate_is_counted(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.save_profile(
        CandidateProfile(
            education="本科",
            major="自动化",
            target_roles=["AI Agent工程师"],
            skills=["Python"],
            projects="实现过可审计的Agent工作流。",
            career_goal="从事AI Agent研发",
        )
    )
    opportunity = _job("job_review")
    repository.upsert_opportunity(opportunity)
    JobRequirementLedgerService(repository).sync_opportunity(
        opportunity.opportunity_id
    )
    _record_verified_core_research(repository, opportunity.opportunity_id)
    workflow = CareerWorkflowService(repository)
    seeded = workflow.seed_next(opportunity.opportunity_id)
    assert seeded["plan"]["nextWorkType"] == "job_analysis"
    control = CodexControlService(repository)
    claimed = control.claim_next(actor="codex")
    assert claimed is not None
    artifact = control.submit_artifact(
        seeded["workItem"]["work_item_id"],
        actor="codex",
        claim_token=claimed["claimToken"],
        artifact_type="job_analysis",
        content_payload={
            "evidenceIds": ["jd:job_review"],
            "assessment": {
                "total_score": 0,
                "fit_score": 40,
                "salary_score": 40,
                "company_score": 40,
                "competition_score": 40,
                "long_term_score": 40,
                "blocking_gaps": [],
                "recommendation": "需人工复核",
            },
        },
    )
    control.complete(
        seeded["workItem"]["work_item_id"],
        actor="codex",
        claim_token=claimed["claimToken"],
        result_payload={"artifactId": artifact["artifact"]["artifact_id"]},
    )
    assert workflow.plan(opportunity.opportunity_id)["stage"] == (
        "application_eligibility_review"
    )

    dashboard = CareerDataQualityService(repository).build_dashboard()

    assert dashboard.pending_eligibility_review_count == 1
    queue_item = next(
        item
        for item in dashboard.priority_backfill_queue
        if item.opportunity_id == opportunity.opportunity_id
    )
    assert queue_item.human_review_required is True
    assert "人工资格复核" in queue_item.missing_items


class _FakeText:
    def __init__(self) -> None:
        self.value = ""
        self.state = "disabled"

    def configure(self, *, state: str) -> None:
        self.state = state

    def delete(self, _start: str, _end: str) -> None:
        self.value = ""

    def insert(self, _start: str, value: str) -> None:
        self.value = value


class _FakeVariable:
    def __init__(self) -> None:
        self.value = ""

    def set(self, value: str) -> None:
        self.value = value


def test_career_tab_refreshes_dashboard_without_creating_a_window(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    tab = CareerTab.__new__(CareerTab)
    tab.data_quality_service = CareerDataQualityService(repository)
    tab.data_quality_text = _FakeText()
    tab.status_variable = _FakeVariable()

    tab._refresh_data_quality_dashboard()

    assert "岗位与公司数据质量看板" in tab.data_quality_text.value
    assert tab.data_quality_text.state == "disabled"
    assert tab.status_variable.value == "数据质量看板已刷新：0 个岗位"
