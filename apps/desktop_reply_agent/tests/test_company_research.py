from __future__ import annotations

import pytest

from desktop_reply_agent.career_analysis import analyze_opportunity
from desktop_reply_agent.career_models import (
    ApplicationStatus,
    CandidateProfile,
    JobOpportunity,
)
from desktop_reply_agent.career_store import CareerRepository
from desktop_reply_agent.company_research import (
    CompanyResearchService,
    format_candidate_brief_for_model,
)


def test_research_evidence_updates_job_and_score_idempotently(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    opportunity = JobOpportunity(
        "job_ai",
        company_name="未来智能",
        job_title="AI应用工程师",
    )
    repository.upsert_opportunity(opportunity)
    before = analyze_opportunity(repository.load_profile(), opportunity)
    repository.save_assessment(before)
    service = CompanyResearchService(repository)

    first = service.record(
        opportunity_id="job_ai",
        category="industry_outlook",
        source_url="https://example.com/company/ai",
        source_title="企业业务介绍",
        summary="公司主要研发人工智能与机器人产品。",
        confidence=90,
        stance="positive",
        claim_type="verified_fact",
        source_type="company_official",
        source_tier="primary",
    )
    service.record(
        opportunity_id="job_ai",
        category="industry_outlook",
        source_url="https://example.com/company/ai",
        source_title="企业业务介绍",
        summary="公司主要研发人工智能与机器人产品。",
        confidence=90,
        stance="positive",
        claim_type="verified_fact",
        source_type="company_official",
        source_tier="primary",
    )

    updated = repository.get_opportunity("job_ai")
    assert updated is not None
    assert updated.status is ApplicationStatus.RESEARCHING
    assert "人工智能与机器人" in updated.industry_outlook
    assert "https://example.com/company/ai" in updated.research_sources
    assert len(repository.list_research_evidence("job_ai")) == 1
    assert first["assessment"]["company_score"] > before.company_score


def test_research_plan_tracks_covered_categories(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.upsert_opportunity(
        JobOpportunity("job_a", company_name="甲公司", job_title="工程师")
    )
    service = CompanyResearchService(repository)
    service.record(
        opportunity_id="job_a",
        category="risk",
        source_url="https://example.com/risk",
        source_title="风险核查",
        summary="未发现已确认的重大风险，仍需持续核查。",
    )

    plan = service.build_plan("job_a")

    assert plan["evidenceCount"] == 1
    assert "risk" in plan["coveredCategories"]
    assert "risk" not in plan["decisionReadyCategories"]
    assert "risk" in plan["recommendedCategories"]


def test_phase_plan_separates_initial_and_reply_gated_deep_research(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    opportunity = JobOpportunity(
        "job_phase",
        company_name="阶段科技",
        job_title="AI应用工程师",
        recruiter_reply_count=0,
    )
    repository.upsert_opportunity(opportunity)
    service = CompanyResearchService(repository)

    initial = service.build_phase_plan("job_phase", phase="initial")
    deep = service.build_phase_plan("job_phase", phase="deep")

    assert initial["eligibleForAutomaticRun"] is True
    assert initial["missingCategories"] == [
        "company_overview",
        "current_products",
        "industry_outlook",
        "role_responsibilities",
        "role_business_connection",
        "employment_relationship",
    ]
    assert deep["eligibleForAutomaticRun"] is False
    assert "salary_growth" in deep["missingCategories"]
    assert "capital_activity" in deep["missingCategories"]
    assert "risk" in deep["missingCategories"]

    opportunity.recruiter_reply_count = 1
    opportunity.recruiter_last_reply_at = "2026-08-20T10:00:00+00:00"
    repository.upsert_opportunity(opportunity)

    replied = service.build_phase_plan("job_phase", phase="deep")
    assert replied["eligibleForAutomaticRun"] is True
    assert replied["recruiterReplyObserved"] is True


def test_company_research_policy_is_opt_in_free_only_and_versioned(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")

    default = repository.load_company_research_policy()
    assert default.enabled is False
    assert default.free_sources_only is True
    assert default.version == 0

    saved = repository.save_company_research_policy(
        expected_version=0,
        enabled=True,
        strategy="light_all_then_deep_on_reply",
    )
    assert saved is not None
    assert saved.version == 1
    assert saved.to_public_dict()["guardrails"]["paidProviderAutoUse"] is False

    conflict = repository.save_company_research_policy(
        expected_version=0,
        enabled=False,
        strategy="manual_only",
    )
    assert conflict is None


def test_unverified_core_research_is_collected_but_not_decision_ready(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.upsert_opportunity(
        JobOpportunity("job_a", company_name="甲公司", job_title="工程师")
    )
    service = CompanyResearchService(repository)
    service.record(
        opportunity_id="job_a",
        category="risk",
        source_url="https://reviews.example.com/risk",
        source_title="网络讨论",
        summary="有匿名用户称公司存在经营风险，尚未核实。",
        confidence=75,
        stance="negative",
        claim_type="reported_claim",
        source_type="employee_review",
        source_tier="community",
    )

    plan = service.build_plan("job_a")

    assert "risk" in plan["collectedCategories"]
    assert "risk" not in plan["decisionReadyCategories"]
    assert "risk" in plan["missingVerifiedCoreCategories"]
    assert "risk" in plan["recommendedCategories"]


def test_superseding_research_removes_old_materialized_summary(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.upsert_opportunity(
        JobOpportunity("job_a", company_name="甲公司", job_title="工程师")
    )
    service = CompanyResearchService(repository)
    common = {
        "opportunity_id": "job_a",
        "category": "industry_outlook",
        "source_url": "https://company.example.com/outlook",
        "source_title": "公司业务更新",
        "confidence": 90,
        "stance": "positive",
        "claim_type": "verified_fact",
        "source_type": "company_official",
        "source_tier": "primary",
    }
    service.record(summary="旧版业务方向已经停止。", **common)
    service.record(summary="新版业务方向转向工业智能体。", **common)

    opportunity = repository.get_opportunity("job_a")
    assert opportunity is not None
    assert "新版业务方向转向工业智能体" in opportunity.industry_outlook
    assert "旧版业务方向已经停止" not in opportunity.industry_outlook
    assert "旧版业务方向已经停止" not in opportunity.company_notes
    active = repository.list_research_evidence_context("job_a")
    assert [item.summary for item in active if item.category == "industry_outlook"] == [
        "新版业务方向转向工业智能体。"
    ]


def test_research_rejects_non_web_source(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.upsert_opportunity(
        JobOpportunity("job_a", company_name="甲公司", job_title="工程师")
    )

    with pytest.raises(ValueError, match="HTTP"):
        CompanyResearchService(repository).record(
            opportunity_id="job_a",
            category="risk",
            source_url="file:///local/report.txt",
            source_title="本地文件",
            summary="测试摘要",
        )


def test_negative_risk_evidence_reduces_company_and_long_term_scores(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.upsert_opportunity(
        JobOpportunity(
            "job_a",
            company_name="甲公司",
            job_title="AI工程师",
            company_stage="已完成融资",
            industry_outlook="人工智能产品处于增长阶段",
        )
    )
    service = CompanyResearchService(repository)
    baseline = service.record(
        opportunity_id="job_a",
        category="company_overview",
        source_url="https://example.com/about",
        source_title="公司信息",
        summary="公司从事人工智能产品研发。",
        stance="neutral",
    )["assessment"]

    after_risk = service.record(
        opportunity_id="job_a",
        category="risk",
        source_url="https://example.com/risk",
        source_title="风险信息",
        summary="已确认存在重大经营风险。",
        confidence=90,
        stance="negative",
        claim_type="verified_fact",
        source_type="government_registry",
        source_tier="primary",
    )["assessment"]

    assert after_risk["company_score"] == baseline["company_score"] - 20
    assert after_risk["long_term_score"] == baseline["long_term_score"] - 15


def test_next_company_plan_researches_one_company_before_its_jobs(
    tmp_path,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    profile = CandidateProfile(
        education="本科",
        major="自动化",
        preferred_cities=["北京"],
        preferred_employment_types=["全职"],
        skills=["Python"],
    )
    repository.save_profile(profile)
    jobs = [
        JobOpportunity(
            "job_a1",
            company_name="甲公司",
            job_title="AI工程师",
            company_identity_key="https://jobs.example.com/company/a",
            company_identity_source="platform_company_url",
            city="北京",
            salary_text="20-30K",
            employment_type="全职",
        ),
        JobOpportunity(
            "job_a2",
            company_name="甲公司",
            job_title="算法工程师",
            company_identity_key="https://jobs.example.com/company/a",
            company_identity_source="platform_company_url",
            city="北京",
            salary_text="18-25K",
            employment_type="全职",
        ),
        JobOpportunity(
            "job_b",
            company_name="乙公司",
            job_title="Agent工程师",
            city="杭州",
            salary_text="25-35K",
            employment_type="全职",
        ),
        JobOpportunity(
            "job_intern",
            company_name="丙公司",
            job_title="AI实习生",
            city="北京",
            salary_text="300元/天",
            employment_type="实习",
        ),
    ]
    for job in jobs:
        repository.upsert_opportunity(job)
        repository.save_assessment(analyze_opportunity(profile, job))

    plan = CompanyResearchService(repository).build_next_company_plan()
    selected = plan["selected"]

    assert selected["company"]["companyName"] == "甲公司"
    assert selected["company"]["fullTimeJobCount"] == 2
    assert {task["opportunityId"] for task in selected["jobResearch"]} == {
        "job_a1",
        "job_a2",
    }
    assert "company_overview" in selected["companyResearch"]["missingCategories"]
    assert "salary_benefits" in selected["jobResearch"][0]["missingCategories"]
    assert plan["selectionPolicy"]["executionMode"] == "单公司串行"
    assert plan["selectionPolicy"]["cityMode"] == "北京软偏好，其他城市优质岗位保留"


def test_next_company_plan_finishes_in_progress_company_before_new_company(
    tmp_path,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    profile = CandidateProfile(
        preferred_cities=["北京"],
        preferred_employment_types=["全职"],
    )
    repository.save_profile(profile)
    active_job = JobOpportunity(
        "job_active",
        company_name="研究中的公司",
        job_title="自动化工程师",
        city="济南",
        salary_text="10-15K",
        employment_type="全职",
    )
    new_job = JobOpportunity(
        "job_new",
        company_name="尚未研究的高分公司",
        job_title="AI算法工程师",
        city="北京",
        salary_text="50-80K",
        employment_type="全职",
    )
    for job in (active_job, new_job):
        repository.upsert_opportunity(job)
        repository.save_assessment(analyze_opportunity(profile, job))

    CompanyResearchService(repository).record(
        opportunity_id="job_active",
        category="company_overview",
        source_url="https://example.com/active-company",
        source_title="公司官网",
        summary="已开始研究该公司。",
        confidence=90,
    )

    plan = CompanyResearchService(repository).build_next_company_plan()

    assert plan["selected"]["company"]["companyName"] == "研究中的公司"
    assert plan["selected"]["company"]["researchInProgress"] is True
    assert plan["selectionPolicy"]["finishInProgressCompanyFirst"] is True


def test_candidate_brief_reuses_company_evidence_across_jobs(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    profile = CandidateProfile(education="本科", skills=["Python"])
    repository.save_profile(profile)
    for job_id, title in (("job_a1", "AI工程师"), ("job_a2", "Agent工程师")):
        job = JobOpportunity(
            job_id,
            company_name="甲公司",
            job_title=title,
            company_identity_key="https://jobs.example.com/company/a",
            company_identity_source="platform_company_url",
            employment_type="全职",
        )
        repository.upsert_opportunity(job)
        repository.save_assessment(analyze_opportunity(profile, job))
    service = CompanyResearchService(repository)
    service.record(
        opportunity_id="job_a1",
        category="company_stage",
        source_url="https://example.com/company",
        source_title="公司资料",
        summary="公司已完成A轮融资。",
        confidence=80,
        claim_type="verified_fact",
        source_type="company_official",
        source_tier="primary",
    )

    brief = service.build_candidate_brief("job_a2")
    second_job = repository.get_opportunity("job_a2")
    second_assessment = repository.get_assessment("job_a2")

    assert brief["companyEvidence"][0]["summary"] == "公司已完成A轮融资。"
    assert brief["jobEvidence"] == []
    assert second_job is not None
    assert second_job.company_stage == "公司已完成A轮融资。"
    assert second_assessment is not None
    assert second_assessment.company_score > 35
    rendered = format_candidate_brief_for_model(brief)
    assert "公司已完成A轮融资" in rendered
    assert "需向HR确认" in rendered


def test_same_display_name_without_stable_identity_never_shares_evidence(
    tmp_path,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    for job_id in ("job_a", "job_b"):
        repository.upsert_opportunity(
            JobOpportunity(
                job_id,
                company_name="同名科技",
                job_title="AI工程师",
                employment_type="全职",
            )
        )
    service = CompanyResearchService(repository)

    recorded = service.record(
        opportunity_id="job_a",
        category="company_stage",
        source_url="https://example.com/company-stage",
        source_title="公司阶段资料",
        summary="甲主体处于成长期。",
        confidence=80,
        claim_type="verified_fact",
    )

    assert recorded["evidence"]["scope"] == "job"
    assert recorded["evidence"]["company_key"] == ""
    assert recorded["propagatedOpportunityIds"] == ["job_a"]
    assert service.build_candidate_brief("job_b")["companyEvidence"] == []
    assert repository.get_opportunity("job_b").company_stage == ""  # type: ignore[union-attr]


def test_low_confidence_similar_jd_does_not_fill_actual_responsibilities(
    tmp_path,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    opportunity = JobOpportunity(
        "job_similar",
        company_name="甲公司",
        job_title="大模型应用",
        employment_type="全职",
    )
    repository.upsert_opportunity(opportunity)
    repository.save_assessment(analyze_opportunity(repository.load_profile(), opportunity))
    service = CompanyResearchService(repository)

    service.record(
        opportunity_id="job_similar",
        category="role_responsibilities",
        source_url="https://example.com/similar-role",
        source_title="相似岗位",
        summary="相似岗位涉及Agent与RAG，但不是当前岗位JD。",
        confidence=55,
    )
    stored = repository.get_opportunity("job_similar")
    plan = service.build_next_company_plan()
    brief = service.build_candidate_brief("job_similar")

    assert stored is not None
    assert stored.role_responsibilities == ""
    assert "role_responsibilities" in plan["selected"]["jobResearch"][0]["missingCategories"]
    assert "role_responsibilities" in brief["unknownCategories"]


def test_reported_claim_is_cited_but_not_materialized_as_fact(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    opportunity = JobOpportunity(
        "job_reported",
        company_name="甲公司",
        job_title="AI工程师",
    )
    repository.upsert_opportunity(opportunity)
    service = CompanyResearchService(repository)

    result = service.record(
        opportunity_id=opportunity.opportunity_id,
        category="company_stage",
        source_url="https://example.com/community-post",
        source_title="社区讨论",
        summary="有用户称公司已获得新一轮融资，但尚无官方确认。",
        claim_type="reported_claim",
        source_type="public_web",
        source_tier="community",
        source_excerpt="帖子称公司近期完成融资。",
    )
    stored = repository.get_opportunity(opportunity.opportunity_id)
    brief = service.build_candidate_brief(opportunity.opportunity_id)
    rendered = format_candidate_brief_for_model(brief)

    assert stored is not None
    assert stored.company_stage == ""
    assert result["evidence"]["citation_key"].startswith("E-")
    assert "reported_claim" in rendered
    assert "https://example.com/community-post" in rendered


def test_research_updates_keep_an_immutable_version_chain(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.upsert_opportunity(
        JobOpportunity("job_versions", company_name="甲公司", job_title="工程师")
    )
    service = CompanyResearchService(repository)

    first = service.record(
        opportunity_id="job_versions",
        category="company_stage",
        source_url="https://example.com/company",
        source_title="公司资料第一版",
        summary="公司处于早期阶段。",
        claim_type="verified_fact",
    )
    second = service.record(
        opportunity_id="job_versions",
        category="company_stage",
        source_url="https://example.com/company",
        source_title="公司资料第二版",
        summary="公司已进入成长期。",
        claim_type="verified_fact",
    )

    first_evidence = first["evidence"]
    second_evidence = second["evidence"]
    assert first_evidence["evidence_id"] != second_evidence["evidence_id"]
    assert second_evidence["supersedes_evidence_id"] == first_evidence["evidence_id"]
    assert len(repository.list_research_evidence("job_versions")) == 2
    current = repository.list_research_evidence_context("job_versions")
    assert [item.evidence_id for item in current] == [second_evidence["evidence_id"]]


def test_community_or_employee_review_cannot_be_labeled_verified_fact(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.upsert_opportunity(
        JobOpportunity("job_claim", company_name="甲公司", job_title="工程师")
    )
    service = CompanyResearchService(repository)

    with pytest.raises(ValueError, match="员工评价只能作为外部说法"):
        service.record(
            opportunity_id="job_claim",
            category="employee_review",
            source_url="https://example.com/review",
            source_title="匿名评价",
            summary="匿名用户评价工作节奏较快。",
            confidence=80,
            claim_type="verified_fact",
            source_type="employee_review",
            source_tier="community",
        )


def test_deleting_anchor_job_rehomes_company_evidence_to_sibling(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.upsert_opportunity(
        JobOpportunity(
            "job_a",
            company_name="甲公司",
            job_title="工程师A",
            company_identity_key="https://jobs.example.com/company/a",
            company_identity_source="platform_company_url",
        )
    )
    repository.upsert_opportunity(
        JobOpportunity(
            "job_b",
            company_name="甲公司",
            job_title="工程师B",
            company_identity_key="https://jobs.example.com/company/a",
            company_identity_source="platform_company_url",
        )
    )
    repository.upsert_opportunity(
        JobOpportunity(
            "job_same_name_other_identity",
            company_name="甲公司",
            job_title="工程师C",
            company_identity_key="https://jobs.example.com/company/other-a",
            company_identity_source="platform_company_url",
        )
    )
    evidence = CompanyResearchService(repository).record(
        opportunity_id="job_a",
        category="company_stage",
        source_url="https://example.com/company-stage",
        source_title="公司阶段资料",
        summary="公司处于成长期。",
        confidence=80,
        claim_type="verified_fact",
    )["evidence"]

    repository.delete_opportunity("job_a")

    shared = repository.list_research_evidence_context("job_b")
    assert [item.evidence_id for item in shared] == [evidence["evidence_id"]]
    assert shared[0].opportunity_id == "job_b"
    assert repository.list_research_evidence_context(
        "job_same_name_other_identity"
    ) == []
