from __future__ import annotations

from desktop_reply_agent.candidate_evidence import CandidateEvidenceService
from desktop_reply_agent.career_analysis import analyze_opportunity
from desktop_reply_agent.career_models import (
    ApplicationStatus,
    CandidateProfile,
    JobOpportunity,
)
from desktop_reply_agent.career_store import CareerRepository
from desktop_reply_agent.company_research import CompanyResearchService
from desktop_reply_agent.job_requirement_ledger import JobRequirementLedgerService
from desktop_reply_agent.opportunity_decision_dossier import (
    OpportunityDecisionDossierService,
    format_opportunity_decision_dossier,
)


def _profile() -> CandidateProfile:
    return CandidateProfile(
        display_name="不应泄漏的姓名",
        education="本科",
        major="自动化",
        target_roles=["AI Agent工程师"],
        preferred_cities=["北京"],
        preferred_employment_types=["全职"],
        skills=["Python", "SQLite"],
        projects="本地职业代理项目",
        career_goal="从事AI Agent与自动化工程",
        personal_constraints="不应进入决策档案的私人约束",
    )


def _qualified_job() -> JobOpportunity:
    return JobOpportunity(
        "job_agent",
        company_name="未来智能",
        job_title="AI Agent工程师",
        city="北京",
        salary_text="20-30K",
        employment_type="全职",
        source="public_web",
        source_url="https://jobs.example.com/job_agent",
        source_title="未来智能招聘",
        jd_text=(
            "负责使用Python、SQLite和大模型构建AI Agent工作流，"
            "完成工具调用、评测、部署和可观测性建设；要求本科及以上学历，"
            "具备Python工程经验，熟悉智能体架构与自动化测试。"
        )
        * 3,
    )


def _record_verified_core(repository: CareerRepository) -> None:
    service = CompanyResearchService(repository)
    for category, summary in (
        ("company_stage", "公司官网披露目前处于产品商业化阶段。"),
        ("industry_outlook", "公司主营AI Agent与工业自动化产品。"),
        ("risk", "公开监管信息中暂未发现已确认的重大经营处罚。"),
    ):
        service.record(
            opportunity_id="job_agent",
            category=category,
            source_url=f"https://company.example.com/{category}",
            source_title="公司公开资料",
            summary=summary,
            confidence=90,
            stance="neutral",
            claim_type="verified_fact",
            source_type="company_official",
            source_tier="primary",
        )


def test_incomplete_dossier_is_read_only_and_names_unknowns(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.upsert_opportunity(
        JobOpportunity("job_empty", company_name="甲公司", job_title="工程师")
    )
    before_work = repository.list_codex_work_items(limit=500)
    before_drafts = repository.list_application_drafts("job_empty")

    dossier = OpportunityDecisionDossierService(repository).build("job_empty")

    assert dossier["decision"]["code"] == "pending_data"
    assert dossier["freshness"]["analysisState"] == "missing"
    assert dossier["compensationAndConditions"]["salaryKnown"] is False
    assert dossier["safety"] == {
        "readOnly": True,
        "liveExternalWritesEnabled": False,
        "messageSendingEnabled": False,
        "applicationSubmissionEnabled": False,
        "humanReviewRequiredBeforeExternalAction": True,
    }
    missing_codes = {item["code"] for item in dossier["missingInformation"]}
    assert {"job_detail", "requirements", "assessment", "salary"} <= missing_codes
    assert repository.list_codex_work_items(limit=500) == before_work
    assert repository.list_application_drafts("job_empty") == before_drafts


def test_dossier_aggregates_current_baseline_without_claiming_deep_analysis(
    tmp_path,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    profile = _profile()
    repository.save_profile(profile)
    job = _qualified_job()
    repository.upsert_opportunity(job)
    JobRequirementLedgerService(repository).sync_opportunity(job.opportunity_id)
    repository.save_assessment(analyze_opportunity(profile, job))
    _record_verified_core(repository)

    dossier = OpportunityDecisionDossierService(repository).build(job.opportunity_id)

    assert dossier["freshness"]["assessmentCurrent"] is True
    assert dossier["freshness"]["analysisState"] == "baseline_only"
    assert dossier["freshness"]["deepAnalysisCurrent"] is False
    assert dossier["requirements"]["count"] > 0
    assert dossier["research"]["missingVerifiedCoreCategories"] == []
    assert dossier["candidateFit"]["scoreBreakdown"]["competition"] >= 0
    assert dossier["compensationAndConditions"]["salaryCash"][
        "annual_cash_low_wan"
    ] == 24
    assert dossier["compensationAndConditions"]["salaryCash"][
        "annual_cash_high_wan"
    ] == 36
    assert dossier["compensationAndConditions"]["salaryCash"][
        "annualization_basis"
    ] == "assumed_12_months"
    assert "岗位决策档案" in format_opportunity_decision_dossier(dossier)
    assert "不会发送消息" in format_opportunity_decision_dossier(dossier)


def test_only_confirmed_candidate_claims_are_exposed_without_private_sources(
    tmp_path,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    profile = _profile()
    repository.save_profile(profile)
    job = _qualified_job()
    repository.upsert_opportunity(job)
    JobRequirementLedgerService(repository).sync_opportunity(job.opportunity_id)
    evidence_service = CandidateEvidenceService(repository)
    draft = evidence_service.create_draft(
        evidence_type="project",
        title="职业代理项目",
        technical_stack=["Python", "SQLite"],
        source_references=["C:/private/resume.docx"],
        claims=[
            {
                "claimType": "achievement",
                "statement": "实现了可审计的本地岗位工作流。",
                "skills": ["Python"],
                "sourceRef": "C:/private/source.txt",
                "useScopes": ["analysis", "resume"],
            }
        ],
    )
    confirmed = evidence_service.confirm(
        draft["record"]["evidence_id"],
        expected_version=draft["record"]["version"],
    )
    evidence_service.create_draft(
        evidence_type="project",
        title="未确认项目",
        objective="只作为未确认草稿保存",
        claims=[
            {
                "claimType": "achievement",
                "statement": "这条草稿不应出现。",
            }
        ],
    )
    repository.save_assessment(
        analyze_opportunity(
            profile,
            job,
            candidate_evidence=evidence_service.confirmed_snapshot(purpose="analysis"),
        )
    )

    dossier = OpportunityDecisionDossierService(repository).build(job.opportunity_id)
    serialized = str(dossier)

    claims = dossier["candidateFit"]["confirmedEvidence"]["claims"]
    assert dossier["candidateFit"]["confirmedEvidence"]["evidenceCount"] == 1
    assert claims[0]["statement"] == "实现了可审计的本地岗位工作流。"
    assert "sourceRef" not in claims[0]
    assert "这条草稿不应出现" not in serialized
    assert "C:/private" not in serialized
    assert profile.display_name not in serialized
    assert profile.personal_constraints not in serialized
    assert confirmed["record"]["status"] == "user_confirmed"
    python_matches = [
        item
        for item in dossier["requirements"]["candidateEvidenceMap"]
        if item["canonicalName"].casefold() == "python"
    ]
    assert python_matches
    assert python_matches[0]["matchState"] == "supported"
    assert python_matches[0]["candidateClaimIds"] == [claims[0]["claimId"]]


def test_verified_and_reported_negative_risks_remain_separate(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    profile = _profile()
    repository.save_profile(profile)
    job = _qualified_job()
    repository.upsert_opportunity(job)
    repository.save_assessment(analyze_opportunity(profile, job))
    research = CompanyResearchService(repository)
    research.record(
        opportunity_id=job.opportunity_id,
        category="employee_review",
        source_url="https://reviews.example.com/company",
        source_title="员工讨论",
        summary="有员工称工作节奏偏快。",
        confidence=80,
        stance="negative",
        claim_type="reported_claim",
        source_type="employee_review",
        source_tier="community",
    )
    research.record(
        opportunity_id=job.opportunity_id,
        category="risk",
        source_url="https://registry.example.com/company",
        source_title="监管公开信息",
        summary="监管公开信息确认存在尚未整改的重大处罚。",
        confidence=95,
        stance="negative",
        claim_type="verified_fact",
        source_type="government_registry",
        source_tier="primary",
    )
    research.record(
        opportunity_id=job.opportunity_id,
        category="risk",
        source_url="https://analysis.example.com/company",
        source_title="模型分析草稿",
        summary="模型推测客户集中度可能偏高，尚无外部事实支持。",
        confidence=75,
        stance="negative",
        claim_type="model_inference",
        source_type="public_web",
        source_tier="secondary",
    )

    dossier = OpportunityDecisionDossierService(repository).build(job.opportunity_id)

    assert len(dossier["research"]["verifiedNegativeRisks"]) == 1
    assert len(dossier["research"]["reportedNegativeRisks"]) == 1
    assert len(dossier["research"]["modelInferredNegativeRisks"]) == 1
    assert dossier["research"]["reportedNegativeRisks"][0]["claimType"] == "reported_claim"
    assert dossier["decision"]["code"] == "manual_review"


def test_dossier_fingerprint_is_stable_and_profile_change_stales_assessment(
    tmp_path,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    profile = _profile()
    repository.save_profile(profile)
    job = _qualified_job()
    repository.upsert_opportunity(job)
    repository.save_assessment(analyze_opportunity(profile, job))
    service = OpportunityDecisionDossierService(repository)

    first = service.build(job.opportunity_id)
    second = service.build(job.opportunity_id)
    repository.save_profile(
        CandidateProfile(
            education="本科",
            major="自动化",
            target_roles=["机器人软件工程师"],
            preferred_cities=["北京"],
            skills=["Python", "ROS2"],
            projects="机器人项目",
            career_goal="从事机器人研发",
        )
    )
    stale = service.build(job.opportunity_id)

    assert first["dossierFingerprint"] == second["dossierFingerprint"]
    assert stale["dossierFingerprint"] != first["dossierFingerprint"]
    assert stale["freshness"]["assessmentCurrent"] is False
    assert stale["freshness"]["analysisState"] == "stale"
    assert "已过期" in {
        item["label"] for item in stale["missingInformation"]
    } or "岗位匹配分析已过期" in {
        item["label"] for item in stale["missingInformation"]
    }


def test_semantically_identical_requirement_resync_keeps_dossier_fingerprint(
    tmp_path,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    profile = _profile()
    repository.save_profile(profile)
    job = _qualified_job()
    repository.upsert_opportunity(job)
    ledger = JobRequirementLedgerService(repository)
    ledger.sync_opportunity(job.opportunity_id)
    repository.save_assessment(analyze_opportunity(profile, job))
    service = OpportunityDecisionDossierService(repository)
    first = service.build(job.opportunity_id)

    ledger.sync_opportunity(job.opportunity_id)
    second = service.build(job.opportunity_id)

    assert second["freshness"]["assessmentCurrent"] is True
    assert first["dossierFingerprint"] == second["dossierFingerprint"]


def test_offer_is_routed_to_offer_review_instead_of_closed(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    opportunity = JobOpportunity(
        "job_offer",
        company_name="甲公司",
        job_title="工程师",
        status=ApplicationStatus.OFFER,
    )
    repository.upsert_opportunity(opportunity)

    dossier = OpportunityDecisionDossierService(repository).build("job_offer")

    assert dossier["decision"]["code"] == "offer_review"
    assert dossier["decision"]["valueState"]["code"] == "offer_review"
    assert dossier["workflow"]["stage"] == "offer_analysis"


def test_authenticated_workspace_adds_full_preferences_and_explicit_view_basis(
    tmp_path,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    profile = _profile()
    profile.salary_min_k = 20
    repository.save_profile(profile)
    job = _qualified_job()
    repository.upsert_opportunity(job)
    repository.save_assessment(analyze_opportunity(profile, job))
    service = OpportunityDecisionDossierService(repository)

    safe = service.build(job.opportunity_id)
    local_workspace = service.build(
        job.opportunity_id,
        include_private_preferences=True,
    )

    assert profile.personal_constraints not in str(safe)
    assert safe["candidatePreferences"]["hardConstraints"]["redacted"] is True
    assert (
        local_workspace["candidatePreferences"]["hardConstraints"][
            "personalConstraints"
        ]
        == profile.personal_constraints
    )
    assert local_workspace["preferenceJudgment"]["salaryFloor"] == {
        "listedLowerK": 20.0,
        "candidateMinimumK": 20,
        "meets": True,
        "comparisonRule": "listed_lower_endpoint_gte_candidate_floor",
    }
    assert local_workspace["decision"]["viewBasis"]["sections"]
    assert local_workspace["applicationStrategy"]["viewBasis"]["sections"]
    assert local_workspace["stages"] == {
        "applicationStage": "discovered",
        "researchState": "missing",
        "workflowStage": local_workspace["workflow"]["stage"],
    }
    assert local_workspace["nextAction"]["generatedBecause"]
    assert local_workspace["nextAction"]["externalSideEffect"] is False
    assert local_workspace["compensationAndConditions"]["fixedAnnualCash"][
        "lowWan"
    ] == 24.0
    assert local_workspace["jobDescriptionAndRequirements"]["jdText"] == job.jd_text
