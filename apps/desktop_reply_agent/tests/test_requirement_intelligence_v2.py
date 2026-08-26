from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

from desktop_reply_agent.candidate_evidence import CandidateEvidenceService
from desktop_reply_agent.career_models import (
    CandidateProfile,
    JobOpportunity,
    JobRequirement,
)
from desktop_reply_agent.career_store import CareerRepository
from desktop_reply_agent.company_research_v2_models import (
    CompanyEntity,
    CompanyResearchEvidenceV2,
    OpportunityEntityBinding,
)
from desktop_reply_agent.job_requirement_ledger import JobRequirementLedgerService
from desktop_reply_agent.requirement_intelligence_v2 import (
    REQUIREMENT_CATEGORIES,
    REQUIREMENT_INTELLIGENCE_CONTRACT_VERSION,
    RequirementIntelligenceV2Service,
)


def _requirement(
    requirement_id: str,
    opportunity_id: str,
    *,
    category: str,
    canonical_name: str,
    text: str,
    importance: str = "required",
    learnability: str = "quick",
    source_kind: str = "jd",
    captured_at: str = "2026-07-01T00:00:00+00:00",
) -> JobRequirement:
    return JobRequirement(
        requirement_id=requirement_id,
        opportunity_id=opportunity_id,
        category=category,
        canonical_name=canonical_name,
        requirement_text=text,
        importance=importance,
        learnability=learnability,
        source_kind=source_kind,
        confidence=90,
        captured_at=captured_at,
    )


def _statistic(snapshot: dict[str, Any], canonical_name: str) -> dict[str, Any]:
    return next(
        item
        for item in snapshot["market"]["statistics"]
        if item["canonicalName"] == canonical_name
    )


def _verified_entity(v2, entity_id: str, domain: str) -> CompanyEntity:
    pending = v2.save_entity(
        CompanyEntity(
            entity_id=entity_id,
            legal_name=f"{entity_id} Ltd.",
            official_domains=[domain],
            identity_confidence=95,
            verification_status="pending",
            actor="user",
            source="manual_review",
        ),
        expected_version=0,
    )
    evidence_id = f"identity:{entity_id}"
    v2.save_evidence(
        CompanyResearchEvidenceV2(
            evidence_id=evidence_id,
            entity_id=entity_id,
            summary="Registry identity record",
            source_url=f"https://registry-{entity_id}.example/record",
            source_title="Registry record",
            source_family="derived_by_repository",
            dimension="identity",
            source_category="official_regulatory",
            source_tier="primary",
            confidence=95,
        )
    )
    v2.verify_evidence_set([evidence_id], actor="user")
    return v2.save_entity(
        replace(
            pending,
            verification_status="verified",
            verification_evidence_ids=[evidence_id],
        ),
        expected_version=pending.version,
    )


def _bind_verified(v2, entity: CompanyEntity, opportunity_id: str) -> None:
    evidence_id = f"binding_identity:{entity.entity_id}:{opportunity_id}"
    v2.save_evidence(
        CompanyResearchEvidenceV2(
            evidence_id=evidence_id,
            entity_id=entity.entity_id,
            opportunity_id=opportunity_id,
            summary="Official recruiting page identity",
            source_url=f"https://jobs-{entity.entity_id}.example/{opportunity_id}",
            source_title="Official recruiting page",
            source_family="derived_by_repository",
            dimension="identity",
            source_category="company_first_party",
            source_tier="primary",
            confidence=95,
        )
    )
    v2.verify_evidence_set([evidence_id], actor="user")
    v2.bind_opportunity(
        OpportunityEntityBinding(
            opportunity_id=opportunity_id,
            entity_id=entity.entity_id,
            entity_version=entity.version,
            binding_status="verified",
            confidence=95,
            evidence_ids=[evidence_id],
            actor="user",
            source="manual_review",
        ),
        expected_version=0,
    )


def test_job_panel_has_all_categories_and_preserves_source_lineage(
    tmp_path: Path,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.save_profile(
        CandidateProfile(
            education="本科",
            major="自动化",
            skills=["Python"],
        )
    )
    opportunity = JobOpportunity(
        "job_full_panel",
        company_name="Panel Fixture",
        job_title="AI Agent Engineer",
        source="fixture",
        source_url="https://jobs.example.test/job_full_panel",
        source_title="Panel Fixture JD",
        jd_text=(
            "岗位职责：负责AI Agent服务设计、评测与交付。\n"
            "任职要求：必须熟悉Python和Linux。\n"
            "加分项：熟悉Docker者优先。\n"
            "本科及以上学历，计算机或自动化相关专业。\n"
            "具备3年以上软件开发经验。\n"
            "具备英语沟通能力，持有PMP证书者优先。\n"
            "具备良好沟通表达和团队协作能力，可接受少量出差。"
        ),
        work_schedule="双休，偶尔出差",
        interview_format="两轮视频面试",
        written_test="一轮在线编程笔试",
    )
    repository.upsert_opportunity(opportunity)
    JobRequirementLedgerService(repository).sync_opportunity(
        opportunity.opportunity_id
    )
    research_requirement = _requirement(
        "requirement_research_interview",
        opportunity.opportunity_id,
        category="other",
        canonical_name="面试方式",
        text="企业研究记录显示技术面试包含系统设计讨论",
        importance="unknown",
        learnability="unknown",
        source_kind="research",
        captured_at="2026-07-02T00:00:00+00:00",
    )
    repository.replace_job_requirements(
        opportunity.opportunity_id,
        [research_requirement],
        source_kind="research",
    )

    workspace = RequirementIntelligenceV2Service(repository).build(
        opportunity.opportunity_id
    )
    job_panel = workspace["jobPanel"]
    sections = {item["category"]: item for item in job_panel["sections"]}

    assert workspace["contractVersion"] == REQUIREMENT_INTELLIGENCE_CONTRACT_VERSION
    assert list(sections) == [category for category, _label in REQUIREMENT_CATEGORIES]
    for category in (
        "responsibility",
        "required_skill",
        "preferred_skill",
        "education",
        "major",
        "experience_years",
        "language",
        "certificate",
        "soft_skill",
        "work_condition",
        "interview_format",
        "written_test",
    ):
        assert sections[category]["informationState"] == "known"
        assert sections[category]["items"]
    assert sections["hr_supplement"]["informationState"] == "unknown"
    assert sections["unknown"]["informationState"] in {"known", "unknown"}

    requirements = job_panel["requirements"]
    assert {item["necessity"] for item in requirements} <= {
        "required",
        "preferred",
        "descriptive",
    }
    assert any(
        item["category"] == "required_skill"
        and item["canonicalName"] == "Python"
        for item in requirements
    )
    assert any(
        item["category"] == "preferred_skill"
        and item["canonicalName"] == "Docker"
        for item in requirements
    )
    research = next(
        item
        for item in requirements
        if item["requirementId"] == "requirement_research_interview"
    )
    assert research["sourceKind"] == "research"
    assert research["capturedAt"] == "2026-07-02T00:00:00+00:00"
    assert research["originalText"] == research_requirement.requirement_text
    assert research["source"] == {
        "referenceType": "job_requirement",
        "referenceId": "requirement_research_interview",
        "opportunityId": opportunity.opportunity_id,
        "publicUrl": opportunity.source_url,
        "sourceTitle": opportunity.source_title,
        "certainty": "reported_claim",
        "safeForLocalConsumers": True,
    }


def test_candidate_states_are_five_way_and_hard_constraints_never_learn(
    tmp_path: Path,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.save_profile(
        CandidateProfile(
            education="大专",
            major="自动化",
            skills=["Python"],
        )
    )
    opportunity = JobOpportunity(
        "job_candidate_states",
        company_name="Evidence Fixture",
        job_title="Platform Engineer",
    )
    repository.upsert_opportunity(opportunity)
    requirements = [
        _requirement(
            "req_python",
            opportunity.opportunity_id,
            category="skill",
            canonical_name="Python",
            text="必须熟悉Python",
        ),
        _requirement(
            "req_docker",
            opportunity.opportunity_id,
            category="skill",
            canonical_name="Docker",
            text="必须具备Docker容器化经验",
        ),
        _requirement(
            "req_rag",
            opportunity.opportunity_id,
            category="skill",
            canonical_name="RAG",
            text="必须掌握RAG",
        ),
        _requirement(
            "req_go",
            opportunity.opportunity_id,
            category="skill",
            canonical_name="Go",
            text="必须掌握Go",
            learnability="medium",
        ),
        _requirement(
            "req_legacy",
            opportunity.opportunity_id,
            category="skill",
            canonical_name="Legacy Mainframe",
            text="必须具备大型机深度经验",
            learnability="long",
        ),
        _requirement(
            "req_education",
            opportunity.opportunity_id,
            category="education",
            canonical_name="本科及以上",
            text="本科及以上学历",
            learnability="constraint",
        ),
        _requirement(
            "req_major",
            opportunity.opportunity_id,
            category="other",
            canonical_name="计算机专业",
            text="计算机专业",
            learnability="constraint",
        ),
        _requirement(
            "req_experience",
            opportunity.opportunity_id,
            category="experience",
            canonical_name="5年经验",
            text="至少5年开发经验",
            learnability="constraint",
        ),
    ]
    repository.replace_job_requirements(
        opportunity.opportunity_id,
        requirements,
        source_kind="jd",
    )
    evidence = CandidateEvidenceService(repository)
    docker = evidence.create_draft(
        evidence_type="project",
        title="Containerized delivery",
        source_references=["local:projects/container/readme.md"],
        claims=[
            {
                "claim_type": "skill",
                "statement": "使用Docker完成服务容器化交付",
                "canonical_name": "Docker",
                "skills": ["Docker"],
                "source_reference": "local:projects/container/readme.md",
                "use_scopes": ["analysis"],
            }
        ],
    )
    evidence.confirm(
        docker["record"]["evidence_id"],
        expected_version=docker["record"]["version"],
    )
    rag = evidence.create_draft(
        evidence_type="skill",
        title="RAG declaration",
        objective="Record a user-confirmed but not yet artifact-backed skill claim",
        claims=[
            {
                "claim_type": "skill",
                "statement": "了解RAG基础流程",
                "canonical_name": "RAG",
                "skills": ["RAG"],
                "use_scopes": ["analysis"],
            }
        ],
    )
    evidence.confirm(
        rag["record"]["evidence_id"],
        expected_version=rag["record"]["version"],
    )

    workspace = RequirementIntelligenceV2Service(repository).build(
        opportunity.opportunity_id
    )
    by_name = {
        item["canonicalName"]: item
        for item in workspace["jobPanel"]["requirements"]
    }

    assert by_name["Python"]["candidateComparison"]["state"] == "declared_only"
    assert by_name["Docker"]["candidateComparison"]["state"] == "confirmed_mastery"
    assert by_name["RAG"]["candidateComparison"]["state"] == "weak_evidence"
    assert by_name["Go"]["candidateComparison"]["state"] == "not_mastered"
    assert (
        by_name["Legacy Mainframe"]["candidateComparison"]["state"]
        == "not_quickly_learnable"
    )

    learning = workspace["consumerViews"]["learning"]
    action_names = {item["canonicalName"] for item in learning["actions"]}
    assert action_names == {"Python", "RAG", "Go"}
    excluded_ids = {
        item["requirementId"] for item in learning["hardConstraintExclusions"]
    }
    assert {"req_education", "req_major", "req_experience"} <= excluded_ids
    assert all(
        item["category"]
        not in {"education", "major", "experience_years", "work_condition"}
        for item in learning["actions"]
    )
    assert all(item["autoActivated"] is False for item in learning["actions"])


def test_market_counts_deduplicate_jobs_and_only_verified_company_entities(
    tmp_path: Path,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    jobs = (
        ("job_same_name_a", "Same Display Name", "2026-06-01T00:00:00+00:00"),
        ("job_same_name_b", "Same Display Name", "2026-06-10T00:00:00+00:00"),
        ("job_other", "Other Display Name", "2026-06-20T00:00:00+00:00"),
    )
    for opportunity_id, company_name, captured_at in jobs:
        repository.upsert_opportunity(
            JobOpportunity(
                opportunity_id,
                company_name=company_name,
                job_title="Python Engineer",
            )
        )
        repository.replace_job_requirements(
            opportunity_id,
            [
                _requirement(
                    f"req_{opportunity_id}",
                    opportunity_id,
                    category="skill",
                    canonical_name="Python",
                    text="必须熟悉Python",
                    captured_at=captured_at,
                )
            ],
            source_kind="jd",
        )

    unverified = RequirementIntelligenceV2Service(repository).build(
        "job_same_name_a"
    )
    unverified_python = _statistic(unverified, "Python")
    assert unverified_python["jobCount"] == 3
    assert unverified_python["companyCount"] == 3
    assert unverified["market"]["identity"] == {
        "verifiedOpportunityCount": 0,
        "unverifiedOpportunityCount": 3,
        "companyNameDeduplicationAllowed": False,
        "deduplicationPolicy": (
            "Verified T-005 entity IDs are shared; every unverified "
            "opportunity remains an independent company sample."
        ),
    }
    assert unverified["companyPanel"]["specificity"]["state"] == (
        "identity_unverified"
    )
    assert unverified["companyPanel"]["specificity"][
        "companySpecificSignals"
    ] == []

    v2 = repository.company_research_v2()
    first_entity = _verified_entity(
        v2,
        "entity_same_company",
        "same-company.example",
    )
    second_entity = _verified_entity(
        v2,
        "entity_other_company",
        "other-company.example",
    )
    for opportunity_id, entity in (
        ("job_same_name_a", first_entity),
        ("job_same_name_b", first_entity),
        ("job_other", second_entity),
    ):
        _bind_verified(v2, entity, opportunity_id)
    verified = RequirementIntelligenceV2Service(repository).build(
        "job_same_name_a"
    )
    verified_python = _statistic(verified, "Python")

    assert verified_python["jobCount"] == 3
    assert verified_python["companyCount"] == 2
    assert verified_python["jobCoveragePercent"] == 100
    assert verified_python["companyCoveragePercent"] == 100
    assert verified_python["sampleWindow"] == {
        "from": "2026-06-01T00:00:00+00:00",
        "to": "2026-06-20T00:00:00+00:00",
    }
    assert verified["market"]["identity"]["verifiedOpportunityCount"] == 3
    assert verified["companyPanel"]["crossJobRequirementSharing"] is True
    assert verified["companyPanel"]["opportunityIds"] == [
        "job_same_name_a",
        "job_same_name_b",
    ]


def test_hr_requirement_is_visible_on_next_read_and_reused_by_consumers(
    tmp_path: Path,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.save_profile(CandidateProfile(education="本科"))
    opportunity = JobOpportunity(
        "job_hr_refresh",
        company_name="HR Refresh Fixture",
        job_title="Agent Engineer",
        jd_text=(
            "岗位职责：负责企业AI Agent研发、评测、部署与质量治理。"
            "任职要求：必须熟悉Python并能够完成接口开发和故障定位。"
        ),
    )
    repository.upsert_opportunity(opportunity)
    ledger = JobRequirementLedgerService(repository)
    ledger.sync_opportunity(opportunity.opportunity_id)
    service = RequirementIntelligenceV2Service(repository)
    before = service.build(opportunity.opportunity_id)

    ledger.record_hr_message(
        opportunity.opportunity_id,
        "HR补充要求：必须熟悉Kubernetes，并会安排现场技术笔试。",
    )
    after = service.build(opportunity.opportunity_id)

    assert after["inputFingerprint"] != before["inputFingerprint"]
    requirements = after["jobPanel"]["requirements"]
    kubernetes = next(
        item
        for item in requirements
        if item["canonicalName"] == "Kubernetes"
    )
    assert kubernetes["category"] == "required_skill"
    assert kubernetes["sourceKind"] == "hr_chat"
    assert kubernetes["candidateComparison"]["state"] == "not_mastered"
    assert any(item["category"] == "hr_supplement" for item in requirements)

    kubernetes_statistic = _statistic(after, "Kubernetes")
    assert kubernetes_statistic["jobCount"] == 1
    assert kubernetes_statistic["sourceKinds"] == ["hr_chat"]
    interview_ids = {
        item["requirementId"]
        for item in after["consumerViews"]["interview"]["requirements"]
    }
    learning_ids = {
        item["requirementId"]
        for item in after["consumerViews"]["learning"]["actions"]
    }
    assert kubernetes["requirementId"] in interview_ids
    assert kubernetes["requirementId"] in learning_ids
    assert (
        after["consumerViews"]["interview"]["inputFingerprint"]
        == after["inputFingerprint"]
    )
    assert (
        after["consumerViews"]["learning"]["inputFingerprint"]
        == after["inputFingerprint"]
    )
    assert after["safety"]["externalSearch"] is False
    assert after["safety"]["externalWrite"] is False
