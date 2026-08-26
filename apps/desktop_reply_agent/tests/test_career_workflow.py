from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

from desktop_reply_agent.application_draft import (
    APPROVAL_CONFIRMATION,
    ApplicationDraftService,
)
from desktop_reply_agent.career_models import (
    ApplicationStatus,
    CandidateProfile,
    CodexArtifact,
    JobOpportunity,
)
from desktop_reply_agent.candidate_evidence import CandidateEvidenceService
from desktop_reply_agent.career_store import CareerRepository
from desktop_reply_agent.career_workflow import CareerWorkflowService
from desktop_reply_agent.codex_control import CodexControlService
from desktop_reply_agent.company_research import CompanyResearchService
from desktop_reply_agent.job_requirement_ledger import JobRequirementLedgerService


def _profile() -> CandidateProfile:
    return CandidateProfile(
        education="本科",
        major="自动化",
        target_roles=["AI Agent工程师"],
        preferred_cities=["北京"],
        skills=["Python", "FastAPI"],
        projects="实现过带任务队列、审计与浏览器采集的AI职业代理。",
        career_goal="从事AI Agent与自动化工作流研发",
    )


def _confirm_workflow_test_evidence(repository: CareerRepository) -> None:
    """Bind workflow fixtures to explicit synthetic user-confirmed evidence."""
    skills = [
        "Python",
        "FastAPI",
        "Agent",
        "AI Agent",
        "RAG",
        "Docker",
        "自动化工作流",
        "任务状态管理",
        "质量评测",
        "自动化测试",
        "上线监控",
        "持续优化",
        "需求分析",
    ]
    service = CandidateEvidenceService(repository)
    draft = service.create_draft(
        evidence_type="project",
        title="Synthetic workflow fixture project",
        objective="Exercise eligibility and workflow transitions with confirmed facts.",
        technical_stack=skills,
        claims=[
            {
                "claim_type": "skill",
                "statement": f"Synthetic fixture confirms use of {skill}.",
                "canonical_name": skill,
                "skills": [skill],
                "source_reference": "fixture:test_career_workflow",
                "use_scopes": ["analysis"],
            }
            for skill in skills
        ],
        source_references=["fixture:test_career_workflow"],
        source_kind="manual",
    )
    service.confirm(
        draft["record"]["evidence_id"],
        expected_version=draft["record"]["version"],
    )


def _complete_job() -> JobOpportunity:
    return JobOpportunity(
        "job_workflow",
        company_name="未来智能",
        job_title="AI Agent工程师",
        salary_text="15-25K",
        source_url="https://example.com/jobs/agent",
        jd_text=(
            "负责企业AI Agent与自动化工作流开发，使用Python和FastAPI建设工具接口，"
            "实现RAG检索、任务状态管理、质量评测、自动化测试与Docker部署，"
            "需要与产品和业务团队协作完成需求分析、上线监控及持续优化。"
        ),
    )


def _job(
    opportunity_id: str,
    *,
    jd_ready: bool = True,
    city: str = "北京",
    employment_type: str = "全职",
    salary_text: str = "15-25K",
    priority_manual: int = 0,
    status: ApplicationStatus = ApplicationStatus.DISCOVERED,
) -> JobOpportunity:
    return JobOpportunity(
        opportunity_id,
        company_name=f"{opportunity_id}科技",
        job_title="AI Agent工程师",
        city=city,
        salary_text=salary_text,
        employment_type=employment_type,
        source="公开招聘页",
        source_url=f"https://example.com/jobs/{opportunity_id}",
        source_title=f"{opportunity_id}岗位详情",
        source_external_id=f"external_{opportunity_id}",
        jd_text=(
            "负责企业AI Agent与自动化工作流开发，使用Python和FastAPI建设工具接口，"
            "实现RAG检索、任务状态管理、质量评测、自动化测试与Docker部署，"
            "需要与产品和业务团队协作完成需求分析、上线监控及持续优化。"
            if jd_ready
            else "岗位详情待补充"
        ),
        priority_manual=priority_manual,
        status=status,
    )


def test_expired_listing_cannot_enter_portfolio_or_seed_work(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.save_profile(_profile())
    repository.upsert_opportunity(
        JobOpportunity(
            "expired_workflow_job",
            company_name="甲公司",
            job_title="AI智能体运营师",
            source_url="https://www.zhaopin.com/jobdetail/expired.htm",
            listing_status="expired",
            listing_status_reason="该职位已失效",
        )
    )
    service = CareerWorkflowService(repository)

    plan = service.plan("expired_workflow_job")
    portfolio = service.portfolio_plan()
    seeded = service.seed_next("expired_workflow_job")

    assert plan["stage"] == "listing_unavailable"
    assert plan["nextWorkType"] == ""
    assert portfolio["eligibleCount"] == 0
    assert portfolio["skippedCounts"]["stale"] == 1
    assert seeded["created"] is False


def _advance_to_draft_required(
    repository: CareerRepository,
    opportunity: JobOpportunity,
) -> None:
    JobRequirementLedgerService(repository).sync_opportunity(
        opportunity.opportunity_id
    )
    research = CompanyResearchService(repository)
    for category in ("company_stage", "industry_outlook", "risk"):
        research.record(
            opportunity_id=opportunity.opportunity_id,
            category=category,
            source_url=f"https://example.com/{opportunity.opportunity_id}/{category}",
            source_title=f"{category}已核实资料",
            summary=f"{category}已通过公开资料交叉核实。",
            claim_type="verified_fact",
        )
    _submit_job_analysis(repository, opportunity.opportunity_id)


def _submit_job_analysis(
    repository: CareerRepository,
    opportunity_id: str,
    *,
    component_score: int | None = None,
    blocking_gaps: list[str] | None = None,
) -> None:
    workflow = CareerWorkflowService(repository)
    seeded = workflow.seed_next(opportunity_id)
    assert seeded["created"] is True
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
            "evidenceIds": [f"jd:{opportunity_id}"],
            "assessment": {
                "total_score": 0,
                "fit_score": component_score if component_score is not None else 82,
                "salary_score": component_score if component_score is not None else 75,
                "company_score": component_score if component_score is not None else 72,
                "competition_score": component_score if component_score is not None else 68,
                "long_term_score": component_score if component_score is not None else 84,
                "blocking_gaps": blocking_gaps or [],
                "recommendation": "建议申请并针对性准备",
            },
        },
    )
    control.complete(
        seeded["workItem"]["work_item_id"],
        actor="codex",
        claim_token=claimed["claimToken"],
        result_payload={"artifactId": artifact["artifact"]["artifact_id"]},
    )


def test_workflow_stops_at_profile_human_gate(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.upsert_opportunity(_complete_job())

    plan = CareerWorkflowService(repository).plan("job_workflow")

    assert plan["stage"] == "profile_required"
    assert plan["humanGate"] is True
    assert plan["nextWorkType"] == ""
    assert plan["liveExternalWritesEnabled"] is False


def test_workflow_advances_deterministically_to_external_gate(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    profile = _profile()
    opportunity = _complete_job()
    repository.save_profile(profile)
    _confirm_workflow_test_evidence(repository)
    repository.upsert_opportunity(opportunity)
    workflow = CareerWorkflowService(repository)

    assert workflow.plan(opportunity.opportunity_id)["stage"] == "requirements_required"
    JobRequirementLedgerService(repository).sync_opportunity(opportunity.opportunity_id)
    assert workflow.plan(opportunity.opportunity_id)["stage"] == "research_required"

    research = CompanyResearchService(repository)
    for category in ("company_stage", "industry_outlook", "risk"):
        research.record(
            opportunity_id=opportunity.opportunity_id,
            category=category,
            source_url=f"https://example.com/{category}",
            source_title=f"{category}公开资料",
            summary=f"{category}目前没有更多已核实信息。",
            claim_type="verified_fact",
        )
    assert workflow.plan(opportunity.opportunity_id)["stage"] == "analysis_required"
    _submit_job_analysis(repository, opportunity.opportunity_id)

    assert workflow.plan(opportunity.opportunity_id)["stage"] == "draft_required"
    draft = ApplicationDraftService(repository).create(opportunity.opportunity_id)
    assert workflow.plan(opportunity.opportunity_id)["stage"] == "approval_required"
    ApplicationDraftService(repository).approve(
        draft["draft_id"],
        confirmation=APPROVAL_CONFIRMATION,
    )
    final_plan = workflow.plan(opportunity.opportunity_id)

    assert final_plan["stage"] == "external_execution_gate"
    assert final_plan["humanGate"] is True
    assert final_plan["canSeedAutomatically"] is False
    assert final_plan["liveExternalWritesEnabled"] is False


def test_submitted_analysis_does_not_advance_before_work_completion(
    tmp_path,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.save_profile(_profile())
    _confirm_workflow_test_evidence(repository)
    opportunity = _complete_job()
    repository.upsert_opportunity(opportunity)
    JobRequirementLedgerService(repository).sync_opportunity(
        opportunity.opportunity_id
    )
    research = CompanyResearchService(repository)
    for category in ("company_stage", "industry_outlook", "risk"):
        research.record(
            opportunity_id=opportunity.opportunity_id,
            category=category,
            source_url=f"https://example.com/incomplete/{category}",
            source_title=f"{category}公开资料",
            summary=f"{category}已核实。",
            claim_type="verified_fact",
        )
    workflow = CareerWorkflowService(repository)
    seeded = workflow.seed_next(opportunity.opportunity_id)
    control = CodexControlService(repository)
    claimed = control.claim_next(actor="codex")
    assert claimed is not None
    artifact = control.submit_artifact(
        seeded["workItem"]["work_item_id"],
        actor="codex",
        claim_token=claimed["claimToken"],
        artifact_type="job_analysis",
        content_payload={
            "evidenceIds": [f"jd:{opportunity.opportunity_id}"],
            "assessment": {
                "fit_score": 82,
                "salary_score": 75,
                "company_score": 72,
                "competition_score": 68,
                "long_term_score": 84,
            },
        },
    )

    pending_plan = workflow.plan(opportunity.opportunity_id)

    assert pending_plan["stage"] != "draft_required"
    assert repository.list_application_drafts(
        opportunity.opportunity_id
    ) == []

    control.complete(
        seeded["workItem"]["work_item_id"],
        actor="codex",
        claim_token=claimed["claimToken"],
        result_payload={
            "artifactId": artifact["artifact"]["artifact_id"]
        },
    )
    assert workflow.plan(opportunity.opportunity_id)["stage"] == "draft_required"


def test_reported_claims_do_not_satisfy_verified_research_gate(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.save_profile(_profile())
    opportunity = _complete_job()
    repository.upsert_opportunity(opportunity)
    JobRequirementLedgerService(repository).sync_opportunity(
        opportunity.opportunity_id
    )
    research = CompanyResearchService(repository)
    for category in ("company_stage", "industry_outlook", "risk"):
        research.record(
            opportunity_id=opportunity.opportunity_id,
            category=category,
            source_url=f"https://example.com/community/{category}",
            source_title="社区讨论",
            summary=f"社区有人讨论{category}，尚未交叉核实。",
            claim_type="reported_claim",
        )

    plan = CareerWorkflowService(repository).plan(opportunity.opportunity_id)
    assert plan["stage"] == "research_required"
    assert "已核实分类" in plan["blockers"][0]


def test_workflow_seed_is_idempotent_while_work_is_active(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.save_profile(_profile())
    job = _complete_job()
    job.jd_text = "岗位详情待补充"
    repository.upsert_opportunity(job)
    workflow = CareerWorkflowService(repository)

    first = workflow.seed_next(job.opportunity_id)
    second = workflow.seed_next(job.opportunity_id)

    assert first["created"] is True
    assert second["created"] is False
    assert first["workItem"]["work_item_id"] == second["workItem"]["work_item_id"]
    assert first["plan"]["nextWorkType"] == "job_detail_collection"


def test_requirements_binding_ignores_capture_time_on_identical_resync(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.save_profile(_profile())
    job = _complete_job()
    repository.upsert_opportunity(job)
    ledger = JobRequirementLedgerService(repository)
    workflow = CareerWorkflowService(repository)
    ledger.sync_opportunity(job.opportunity_id)
    first = workflow.binding_fingerprints(job.opportunity_id)

    ledger.sync_opportunity(job.opportunity_id)
    second = workflow.binding_fingerprints(job.opportunity_id)

    assert first["requirementsFingerprint"] == second["requirementsFingerprint"]


def test_portfolio_finishes_near_application_work_before_job_detail(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.save_profile(_profile())
    _confirm_workflow_test_evidence(repository)
    thin_but_high_priority = _job(
        "thin_lead",
        jd_ready=False,
        priority_manual=100,
    )
    draft_ready = _job(
        "draft_ready",
        city="上海",
        employment_type="全职",
    )
    repository.upsert_opportunity(thin_but_high_priority)
    repository.upsert_opportunity(draft_ready)
    _advance_to_draft_required(repository, draft_ready)

    plan = CareerWorkflowService(repository).portfolio_plan(limit=10)

    assert plan["selected"]["opportunityId"] == "draft_ready"
    assert plan["selected"]["nextWorkType"] == "application_draft"
    assert plan["candidates"][-1]["nextWorkType"] == "job_detail_collection"
    assert plan["selectionPolicy"]["jobDetailAfterReadyWork"] is True
    assert plan["liveExternalWritesEnabled"] is False


def test_deep_analysis_requeues_after_new_evidence_then_converges(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.save_profile(_profile())
    _confirm_workflow_test_evidence(repository)
    opportunity = _job("analysis_refresh")
    repository.upsert_opportunity(opportunity)
    _advance_to_draft_required(repository, opportunity)
    workflow = CareerWorkflowService(repository)

    assert workflow.plan(opportunity.opportunity_id)["stage"] == "draft_required"
    CompanyResearchService(repository).record(
        opportunity_id=opportunity.opportunity_id,
        category="salary_benefits",
        source_url="https://example.com/analysis_refresh/salary",
        source_title="薪资福利公开资料",
        summary="薪资福利信息已由公司公开资料核实。",
        confidence=80,
        claim_type="verified_fact",
        source_type="company_official",
        source_tier="primary",
    )

    assert workflow.plan(opportunity.opportunity_id)["stage"] == "analysis_required"
    _submit_job_analysis(repository, opportunity.opportunity_id)
    assert workflow.plan(opportunity.opportunity_id)["stage"] == "draft_required"


def test_low_quality_job_requires_human_review_before_draft(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.save_profile(_profile())
    opportunity = _job("low_quality")
    repository.upsert_opportunity(opportunity)
    JobRequirementLedgerService(repository).sync_opportunity(opportunity.opportunity_id)
    research = CompanyResearchService(repository)
    for category in ("company_stage", "industry_outlook", "risk"):
        research.record(
            opportunity_id=opportunity.opportunity_id,
            category=category,
            source_url=f"https://example.com/low_quality/{category}",
            source_title=f"{category}公开资料",
            summary=f"{category}已核实，未发现需要补充的事实。",
            claim_type="verified_fact",
        )
    _submit_job_analysis(
        repository,
        opportunity.opportunity_id,
        component_score=35,
    )

    plan = CareerWorkflowService(repository).plan(opportunity.opportunity_id)

    assert plan["stage"] == "application_eligibility_review"
    assert plan["humanGate"] is True
    assert plan["nextWorkType"] == ""
    assert "原始加权分35/100" in plan["blockers"][0]
    assert repository.list_application_drafts(opportunity.opportunity_id) == []
    assert CareerWorkflowService(repository).portfolio_plan()["eligibleCount"] == 0


def test_fresh_graduate_one_to_three_year_stretch_reaches_draft_stage(
    tmp_path,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    profile = _profile()
    profile.graduation_year = "2026"
    profile.work_experience = "应届毕业生，0年全职相关工作经验"
    repository.save_profile(profile)
    _confirm_workflow_test_evidence(repository)
    opportunity = _job("fresh_graduate_one_to_three_years")
    opportunity.jd_text = (
        "本科及以上，全职，1-3年相关工作经验；"
        "负责使用Python和FastAPI开发AI Agent、RAG知识库与自动化工作流，"
        "完成工具调用、任务状态管理、质量评测、自动化测试、Docker部署、"
        "上线监控与持续优化，并与产品和业务团队协作完成需求分析。"
    )
    repository.upsert_opportunity(opportunity)
    _advance_to_draft_required(repository, opportunity)

    assessment = repository.get_assessment(opportunity.opportunity_id)
    plan = CareerWorkflowService(repository).plan(opportunity.opportunity_id)

    assert assessment is not None
    assert assessment.application_lane == "stretch"
    assert assessment.gate_state == "review"
    assert assessment.exclusion_reasons == []
    assert any(
        "当前只能核实约0年" in gap
        for gap in assessment.application_lane_reasons
    )
    assert not any(
        "当前只能核实约0年" in gap
        for gap in assessment.blocking_gaps
    )
    assert plan["stage"] == "draft_required"
    assert plan["humanGate"] is False
    assert plan["nextWorkType"] == "application_draft"


def test_fresh_graduate_three_year_requirement_stays_on_manual_hold(
    tmp_path,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    profile = _profile()
    profile.graduation_year = "2026"
    profile.work_experience = "应届毕业生，0年全职相关工作经验"
    repository.save_profile(profile)
    opportunity = _job("fresh_graduate_three_year_hold")
    opportunity.jd_text = (
        "本科及以上，全职，3年以上相关工作经验；"
        "负责使用Python和FastAPI开发AI Agent、RAG知识库与自动化工作流，"
        "完成工具调用、任务状态管理、质量评测、自动化测试、Docker部署、"
        "上线监控与持续优化，并与产品和业务团队协作完成需求分析。"
    )
    repository.upsert_opportunity(opportunity)
    _advance_to_draft_required(repository, opportunity)

    assessment = repository.get_assessment(opportunity.opportunity_id)
    plan = CareerWorkflowService(repository).plan(opportunity.opportunity_id)

    assert assessment is not None
    assert assessment.application_lane == "hold"
    assert assessment.gate_state == "review"
    assert assessment.exclusion_reasons == []
    assert any(
        "当前只能核实约0年" in gap
        for gap in assessment.blocking_gaps
    )
    assert plan["stage"] == "application_eligibility_review"
    assert plan["humanGate"] is True
    assert plan["nextWorkType"] == ""


def test_known_hard_gap_requires_human_but_unknown_gap_does_not_eliminate(
    tmp_path,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.save_profile(_profile())
    _confirm_workflow_test_evidence(repository)
    known = _job("known_gap")
    unknown = _job("unknown_gap")
    repository.upsert_opportunity(known)
    repository.upsert_opportunity(unknown)
    for opportunity in (known, unknown):
        JobRequirementLedgerService(repository).sync_opportunity(
            opportunity.opportunity_id
        )
        research = CompanyResearchService(repository)
        for category in ("company_stage", "industry_outlook", "risk"):
            research.record(
                opportunity_id=opportunity.opportunity_id,
                category=category,
                source_url=f"https://example.com/{opportunity.opportunity_id}/{category}",
                source_title=f"{category}公开资料",
                summary=f"{category}已核实。",
                claim_type="verified_fact",
            )
    _submit_job_analysis(
        repository,
        known.opportunity_id,
        component_score=85,
        blocking_gaps=["岗位明确要求五年相关经验，当前履历不满足"],
    )
    _submit_job_analysis(
        repository,
        unknown.opportunity_id,
        component_score=85,
        blocking_gaps=["团队规模未知，待确认"],
    )
    workflow = CareerWorkflowService(repository)

    known_plan = workflow.plan(known.opportunity_id)
    unknown_plan = workflow.plan(unknown.opportunity_id)

    assert known_plan["stage"] == "application_eligibility_review"
    assert known_plan["humanGate"] is True
    assert "五年相关经验" in known_plan["blockers"][0]
    assert unknown_plan["stage"] == "draft_required"
    assert unknown_plan["humanGate"] is False


def test_verified_major_negative_risk_requires_human_review(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.save_profile(_profile())
    opportunity = _job("major_risk")
    repository.upsert_opportunity(opportunity)
    JobRequirementLedgerService(repository).sync_opportunity(opportunity.opportunity_id)
    research = CompanyResearchService(repository)
    for category in ("company_stage", "industry_outlook"):
        research.record(
            opportunity_id=opportunity.opportunity_id,
            category=category,
            source_url=f"https://example.com/major_risk/{category}",
            source_title=f"{category}权威资料",
            summary=f"{category}已经核实。",
            confidence=80,
            claim_type="verified_fact",
            source_type="news_media",
            source_tier="secondary",
        )
    research.record(
        opportunity_id=opportunity.opportunity_id,
        category="risk",
        source_url="https://example.com/major_risk/verified-risk",
        source_title="监管公开信息",
        summary="公司存在已经确认的重大经营风险。",
        confidence=90,
        stance="negative",
        claim_type="verified_fact",
        source_type="government_registry",
        source_tier="primary",
    )
    _submit_job_analysis(
        repository,
        opportunity.opportunity_id,
        component_score=90,
    )

    plan = CareerWorkflowService(repository).plan(opportunity.opportunity_id)

    assert plan["stage"] == "application_eligibility_review"
    assert plan["humanGate"] is True
    assert any("重大经营风险" in blocker for blocker in plan["blockers"])


def test_same_stage_portfolio_prefers_higher_assessment_quality(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.save_profile(_profile())
    _confirm_workflow_test_evidence(repository)
    lower = _job("quality_lower", city="北京", priority_manual=100)
    higher = _job("quality_higher", city="深圳")
    repository.upsert_opportunity(lower)
    repository.upsert_opportunity(higher)
    _advance_to_draft_required(repository, lower)
    _advance_to_draft_required(repository, higher)

    # Replace the otherwise identical deep analyses with two current versions.
    CompanyResearchService(repository).record(
        opportunity_id=lower.opportunity_id,
        category="salary_benefits",
        source_url="https://example.com/quality_lower/salary",
        source_title="薪资补充资料",
        summary="薪资资料已更新。",
        claim_type="verified_fact",
    )
    CompanyResearchService(repository).record(
        opportunity_id=higher.opportunity_id,
        category="salary_benefits",
        source_url="https://example.com/quality_higher/salary",
        source_title="薪资补充资料",
        summary="薪资资料已更新。",
        claim_type="verified_fact",
    )
    _submit_job_analysis(repository, lower.opportunity_id, component_score=65)
    _submit_job_analysis(repository, higher.opportunity_id, component_score=92)

    portfolio = CareerWorkflowService(repository).portfolio_plan(limit=10)
    by_id = {item["opportunityId"]: item for item in portfolio["candidates"]}

    assert portfolio["selected"]["opportunityId"] == higher.opportunity_id
    assert by_id[higher.opportunity_id]["ranking"]["assessmentQuality"] == 92
    assert (
        by_id[lower.opportunity_id]["ranking"]["assessmentQuality"]
        < by_id[higher.opportunity_id]["ranking"]["assessmentQuality"]
    )
    assert by_id[lower.opportunity_id]["ranking"]["manualPriority"] == 100
    assert portfolio["selectionPolicy"]["assessmentQualityWithinStage"] is True


def test_portfolio_preferences_are_scored_without_hard_city_exclusion(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.save_profile(_profile())
    preferred = _job("preferred", city="北京市", employment_type="全职")
    outside = _job(
        "outside",
        city="深圳",
        employment_type="全职",
        salary_text="",
        priority_manual=100,
    )
    repository.upsert_opportunity(preferred)
    repository.upsert_opportunity(outside)

    plan = CareerWorkflowService(repository).portfolio_plan(limit=10)
    by_id = {item["opportunityId"]: item for item in plan["candidates"]}

    assert set(by_id) == {"preferred", "outside"}
    assert by_id["preferred"]["ranking"]["employmentState"] == "preferred"
    assert by_id["preferred"]["ranking"]["cityState"] == "preferred"
    assert by_id["outside"]["ranking"]["cityState"] == "outside_preference"
    assert by_id["outside"]["ranking"]["manualPriority"] == 100
    assert plan["selected"]["opportunityId"] == "preferred"


def test_portfolio_treats_explicit_remote_job_as_location_unrestricted(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.save_profile(_profile())
    remote = _job("remote_anywhere", city="上海", employment_type="全职")
    remote.job_title = "Python开发（居家办公）"
    remote.jd_text = "岗位明确支持居家办公，负责Python接口开发和自动化测试。"
    repository.upsert_opportunity(remote)

    plan = CareerWorkflowService(repository).portfolio_plan(limit=10)
    item = plan["candidates"][0]

    assert item["ranking"]["cityState"] == "remote_unrestricted"
    assert any("地点不参与筛选" in reason for reason in item["reasons"])


def test_portfolio_prefers_vertical_agent_transformation_within_same_stage(
    tmp_path,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    profile = _profile()
    profile.preferred_work_scenarios = ["传统行业AI智能体落地"]
    profile.preferred_industries = ["餐饮"]
    profile.salary_min_k = 10
    profile.salary_max_k = 30
    profile.salary_target_min_k = 15
    profile.salary_target_max_k = 25
    repository.save_profile(profile)
    vertical = _job("vertical")
    vertical.company_name = "连锁餐饮集团"
    vertical.jd_text = "为连锁门店建设AI智能体、知识库与业务流程改造解决方案。"
    ai_native = _job("ai_native")
    ai_native.company_name = "人工智能平台公司"
    ai_native.jd_text = "研发通用AI Agent平台、工具调用与模型服务。"
    repository.upsert_opportunity(vertical)
    repository.upsert_opportunity(ai_native)

    plan = CareerWorkflowService(repository).portfolio_plan(limit=10)
    by_id = {item["opportunityId"]: item for item in plan["candidates"]}

    assert plan["selected"]["opportunityId"] == "vertical"
    assert by_id["vertical"]["ranking"]["workScenarioState"] == "preferred"
    assert by_id["vertical"]["ranking"]["preferredIndustry"] == 80
    assert by_id["ai_native"]["ranking"]["workScenarioState"] == "no_match"


def test_portfolio_uses_actual_salary_fit_not_only_salary_presence(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    profile = _profile()
    profile.salary_min_k = 10
    profile.salary_max_k = 30
    profile.salary_target_min_k = 15
    profile.salary_target_max_k = 25
    repository.save_profile(profile)
    below_floor = _job("below_floor", salary_text="8-9K")
    core_target = _job("core_target", salary_text="15-25K")
    repository.upsert_opportunity(below_floor)
    repository.upsert_opportunity(core_target)

    plan = CareerWorkflowService(repository).portfolio_plan(limit=10)
    by_id = {item["opportunityId"]: item for item in plan["candidates"]}

    assert plan["selected"]["opportunityId"] == "core_target"
    assert by_id["below_floor"]["ranking"]["salaryState"] == "below_floor"
    assert by_id["core_target"]["ranking"]["salaryState"] == "core_target"
    assert (
        by_id["core_target"]["ranking"]["salaryPreference"]
        > by_id["below_floor"]["ranking"]["salaryPreference"]
    )


def test_employment_type_mismatch_requires_human_and_is_not_portfolio_work(
    tmp_path,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.save_profile(_profile())
    repository.upsert_opportunity(
        _job("internship", employment_type="实习", priority_manual=100)
    )
    workflow = CareerWorkflowService(repository)

    job_plan = workflow.plan("internship")
    portfolio = workflow.portfolio_plan()

    assert job_plan["stage"] == "employment_type_blocked"
    assert job_plan["humanGate"] is True
    assert job_plan["nextWorkType"] == ""
    assert "实习" in job_plan["blockers"][0]
    assert portfolio["eligibleCount"] == 0


def test_portfolio_skips_active_same_job_and_work_type(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.save_profile(_profile())
    first = _job("first")
    second = _job("second")
    repository.upsert_opportunity(first)
    repository.upsert_opportunity(second)
    workflow = CareerWorkflowService(repository)
    active = workflow.seed_next("first")

    plan = workflow.portfolio_plan(limit=10)
    seeded = workflow.seed_portfolio_next(limit=10)

    assert active["created"] is True
    assert plan["selected"]["opportunityId"] == "second"
    assert plan["skippedCounts"]["activeWork"] == 1
    assert plan["skippedActiveWork"][0]["opportunityId"] == "first"
    assert seeded["created"] is True
    assert seeded["workItem"]["opportunity_id"] == "second"
    assert seeded["workItem"]["input_payload"]["selectionSource"] == "portfolio"
    assert seeded["workItem"]["risk_level"] == "read"


def test_company_research_is_deduplicated_across_sibling_jobs(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.save_profile(_profile())
    first = _job("company_first")
    second = _job("company_second")
    second.company_name = first.company_name
    first.company_identity_key = "https://jobs.example.com/company/future"
    first.company_identity_source = "platform_company_url"
    second.company_identity_key = "https://jobs.example.com/company/future"
    second.company_identity_source = "platform_company_url"
    repository.upsert_opportunity(first)
    repository.upsert_opportunity(second)
    ledger = JobRequirementLedgerService(repository)
    ledger.sync_opportunity(first.opportunity_id)
    ledger.sync_opportunity(second.opportunity_id)
    workflow = CareerWorkflowService(repository)

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(
            executor.map(
                workflow.seed_next,
                (first.opportunity_id, second.opportunity_id),
            )
        )

    assert sum(bool(item["created"]) for item in results) == 1
    assert {item["plan"]["nextWorkType"] for item in results} == {
        "company_research"
    }
    assert len({item["workItem"]["work_item_id"] for item in results}) == 1
    assert len(repository.list_codex_work_items(status="pending", limit=20)) == 1


def test_same_name_unverified_jobs_keep_independent_company_research_tasks(
    tmp_path,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.save_profile(_profile())
    first = _job("same_name_first")
    second = _job("same_name_second")
    second.company_name = first.company_name
    repository.upsert_opportunity(first)
    repository.upsert_opportunity(second)
    ledger = JobRequirementLedgerService(repository)
    ledger.sync_opportunity(first.opportunity_id)
    ledger.sync_opportunity(second.opportunity_id)
    workflow = CareerWorkflowService(repository)

    first_result = workflow.seed_next(first.opportunity_id)
    second_result = workflow.seed_next(second.opportunity_id)

    assert first_result["created"] is True
    assert second_result["created"] is True
    assert first_result["workItem"]["work_item_id"] != (
        second_result["workItem"]["work_item_id"]
    )
    assert len(repository.list_codex_work_items(status="pending", limit=20)) == 2


def test_portfolio_never_reopens_applied_or_invents_hr_reply_work(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.save_profile(_profile())
    repository.upsert_opportunity(_job("applied", status=ApplicationStatus.APPLIED))
    repository.upsert_opportunity(_job("hr_chat", status=ApplicationStatus.HR_CHAT))
    workflow = CareerWorkflowService(repository)

    applied = workflow.plan("applied")
    hr_chat = workflow.plan("hr_chat")
    portfolio = workflow.portfolio_plan()
    seeded = workflow.seed_portfolio_next()

    assert applied["stage"] == "application_submitted"
    assert applied["nextWorkType"] == ""
    assert hr_chat["stage"] == "awaiting_hr_message"
    assert hr_chat["nextWorkType"] == ""
    assert portfolio["eligibleCount"] == 0
    assert seeded["created"] is False
    assert repository.list_codex_work_items(limit=20) == []


def _submit_terminal_artifact(
    repository: CareerRepository,
    opportunity_id: str,
    artifact_type: str,
) -> None:
    workflow = CareerWorkflowService(repository)
    seeded = workflow.seed_next(opportunity_id)
    assert seeded["created"] is True
    assert seeded["plan"]["nextWorkType"] == artifact_type
    control = CodexControlService(repository)
    claimed = control.claim_next(actor="codex")
    assert claimed is not None
    artifact = control.submit_artifact(
        seeded["workItem"]["work_item_id"],
        actor="codex",
        claim_token=claimed["claimToken"],
        artifact_type=artifact_type,
        content_payload={"summary": f"当前阶段的{artifact_type}产物"},
    )
    control.complete(
        seeded["workItem"]["work_item_id"],
        actor="codex",
        claim_token=claimed["claimToken"],
        result_payload={"artifactId": artifact["artifact"]["artifact_id"]},
    )


def test_interview_and_offer_artifacts_suppress_only_when_newer_than_stage(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.save_profile(_profile())
    interview = _job("interview", status=ApplicationStatus.INTERVIEW)
    offer = _job("offer", status=ApplicationStatus.OFFER)
    repository.upsert_opportunity(interview)
    repository.upsert_opportunity(offer)
    stored_interview = repository.get_opportunity("interview")
    stored_offer = repository.get_opportunity("offer")
    assert stored_interview is not None
    assert stored_offer is not None
    before_stage = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
    repository.save_codex_artifact(
        CodexArtifact(
            artifact_id="old_interview_prep",
            artifact_type="interview_preparation",
            created_by="codex",
            content_payload={"summary": "旧阶段的面试准备"},
            opportunity_id="interview",
            created_at=before_stage,
            updated_at=before_stage,
        )
    )
    workflow = CareerWorkflowService(repository)
    old_plan = workflow.plan("interview")
    old_fingerprint = old_plan["stateFingerprint"]

    assert old_plan["nextWorkType"] == "interview_preparation"

    _submit_terminal_artifact(repository, "interview", "interview_preparation")
    _submit_terminal_artifact(repository, "offer", "offer_analysis")

    fresh_interview = workflow.plan("interview")
    fresh_offer = workflow.plan("offer")

    assert fresh_interview["stage"] == "interview_preparation_ready"
    assert fresh_interview["nextWorkType"] == ""
    assert fresh_interview["stateFingerprint"] != old_fingerprint
    assert fresh_offer["stage"] == "offer_analysis_ready"
    assert fresh_offer["nextWorkType"] == ""

    later_stage_event = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
    repository.add_event(
        "interview",
        "interview_round_updated",
        "新增二面安排",
        occurred_at=later_stage_event,
    )
    repository.add_event(
        "offer",
        "offer_updated",
        "收到修订版Offer条款",
        occurred_at=later_stage_event,
    )

    assert workflow.plan("interview")["nextWorkType"] == "interview_preparation"
    assert workflow.plan("offer")["nextWorkType"] == "offer_analysis"


def test_interview_artifact_is_invalidated_by_profile_change(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.save_profile(_profile())
    repository.upsert_opportunity(
        _job("profile_interview", status=ApplicationStatus.INTERVIEW)
    )
    workflow = CareerWorkflowService(repository)
    _submit_terminal_artifact(
        repository,
        "profile_interview",
        "interview_preparation",
    )
    assert workflow.plan("profile_interview")["nextWorkType"] == ""

    profile = repository.load_profile()
    profile.skills.append("机器人安全")
    repository.save_profile(profile)

    assert (
        workflow.plan("profile_interview")["nextWorkType"]
        == "interview_preparation"
    )


def test_stale_listing_does_not_hide_active_interview_or_offer_work(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.save_profile(_profile())
    interview = _job("stale_interview", status=ApplicationStatus.INTERVIEW)
    offer = _job("stale_offer", status=ApplicationStatus.OFFER)
    interview.expires_at = "2020-01-01T00:00:00+00:00"
    offer.expires_at = "2020-01-01T00:00:00+00:00"
    repository.upsert_opportunity(interview)
    repository.upsert_opportunity(offer)

    portfolio = CareerWorkflowService(repository).portfolio_plan(limit=10)
    by_id = {item["opportunityId"]: item for item in portfolio["candidates"]}

    assert by_id["stale_interview"]["nextWorkType"] == "interview_preparation"
    assert by_id["stale_offer"]["nextWorkType"] == "offer_analysis"
    assert portfolio["selected"]["opportunityId"] == "stale_offer"
