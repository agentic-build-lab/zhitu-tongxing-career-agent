from __future__ import annotations

from dataclasses import replace
import json

import pytest

from desktop_reply_agent.candidate_evidence import CandidateEvidenceService
from desktop_reply_agent.application_draft import (
    APPROVAL_CONFIRMATION,
    ApplicationDraftService,
)
from desktop_reply_agent.application_readiness import ApplicationReadinessService
from desktop_reply_agent.career_analysis import analyze_opportunity
from desktop_reply_agent.career_models import (
    CandidateProfile,
    CareerScoringSettings,
    JobOpportunity,
    JobRequirement,
    opportunity_source_fingerprint,
)
from desktop_reply_agent.career_store import CareerRepository
from desktop_reply_agent.company_research import CompanyResearchService
from desktop_reply_agent.resume_studio import (
    RESUME_APPROVAL_CONFIRMATION,
    ResumeStudioService,
)


def _ready_repository(tmp_path) -> CareerRepository:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    profile = CandidateProfile(
        display_name="测试用户",
        education="硕士",
        major="自动化",
        target_roles=["AI工程师"],
        preferred_cities=["北京"],
        skills=["Python", "PyTorch"],
        projects="机器人智能体项目：负责模型训练与评测。",
        career_goal="从事具身智能研发",
    )
    repository.save_profile(profile)
    job = JobOpportunity(
        "job_a",
        company_name="甲公司",
        job_title="AI工程师",
        salary_text="18-25K",
        jd_text="负责机器人智能体研发、模型训练、数据闭环、评测和部署优化。" * 4,
        company_stage="成长型企业",
        industry_outlook="企业AI应用持续增长",
        work_schedule="双休",
        interview_format="线上两轮",
        written_test="无笔试",
        interview_difficulty="中等",
    )
    repository.upsert_opportunity(job)
    repository.save_assessment(analyze_opportunity(profile, job))
    research = CompanyResearchService(repository)
    for category in ("company_stage", "industry_outlook", "risk"):
        research.record(
            opportunity_id="job_a",
            category=category,
            source_url=f"https://example.com/{category}",
            source_title=f"{category}核实资料",
            summary=f"已核实的{category}测试资料。",
            confidence=80,
            claim_type="verified_fact",
            source_type="news_media",
            source_tier="secondary",
        )
    return repository


def test_create_draft_uses_only_confirmed_profile_facts(tmp_path) -> None:
    repository = _ready_repository(tmp_path)

    draft = ApplicationDraftService(repository).create("job_a")

    assert draft["status"] == "draft"
    assert "测试用户" in draft["resume_markdown"]
    assert "机器人智能体项目" in draft["message_draft"]
    assert "我们" not in draft["message_draft"]
    assert "希望有机会进一步沟通" in draft["message_draft"]
    assert "相关源码、测试" in draft["message_draft"]
    assert "关键设计取舍" in draft["message_draft"]
    assert "已核实的industry_outlook测试资料" not in draft["message_draft"]
    assert "AI工程师" not in draft["message_draft"]
    assert "硕士" not in draft["message_draft"]
    assert not draft["message_draft"].endswith(("?", "？"))
    assert draft["liveExecutionEnabled"] is False
    readiness = ApplicationReadinessService(repository).evaluate("job_a")
    assert any(
        item["id"] == "resume_variant" and item["status"] == "pass"
        for item in readiness["checks"]
    )


def test_create_draft_prefers_current_validated_company_specific_package(
    tmp_path,
) -> None:
    repository = _ready_repository(tmp_path)
    opportunity = repository.get_opportunity("job_a")
    assert opportunity is not None
    opportunity.source_url = "https://www.zhipin.com/job_detail/job-a.html"
    opportunity.listing_status = "active_public"
    repository.upsert_opportunity(opportunity)
    repository.save_assessment(analyze_opportunity(repository.load_profile(), opportunity))
    message = (
        "您好，我做过一套客服智能体。客户发来问题后，系统会结合知识库和当前沟通阶段生成回复，"
        "前端支持会话管理和人工修改。\n\n"
        "项目使用Python和React完成，开发中也会用AI编程工具拆需求和调试。"
        "相关源码和测试都可以展示，如果方向合适，希望有机会进一步沟通。"
    )
    package_directory = tmp_path / "packages"
    package_directory.mkdir()
    quality = {
        key: True
        for key in (
            "exactJobCurrent",
            "companyPrimarySources",
            "entityAndRoleRelevance",
            "futureWorkObjectsComplete",
            "candidateSourceAuditComplete",
            "ownershipBounded",
            "multipleEvidenceNonDuplicative",
            "technicalIntersectionVerified",
            "jdEvidenceBehaviorMapped",
            "firstPersonVoice",
            "roleSaliencePrioritized",
            "evidenceCountDisciplined",
            "explicitPortfolioScopeHonored",
            "humanVoicePass",
            "proofProjectBounded",
            "proofProjectFeasibilityAssessed",
            "messageCompanySpecific",
            "messageReadableAndSegmented",
            "externalWriteFalse",
        )
    }
    payload = {
        "schemaVersion": 1,
        "externalWrite": False,
        "opportunity": {
            "opportunityId": "job_a",
            "sourceFingerprint": opportunity_source_fingerprint(opportunity),
            "candidateFactsFingerprint": repository.candidate_facts_fingerprint(),
            "listingStatus": "active_public",
        },
        "companyEvidence": [
            {
                "sourceTier": "primary",
                "evidenceLevel": "verified_fact",
                "entityMatch": True,
                "roleRelevance": "business",
            },
            {
                "sourceTier": "primary",
                "evidenceLevel": "verified_fact",
                "entityMatch": True,
                "roleRelevance": "workflow",
            },
        ],
        "candidateMapping": {
            "primaryEvidenceTitle": "Agent workflow",
            "selectionScores": [
                {
                    "title": "Agent workflow",
                    "total": 100,
                    "decision": "selected_primary",
                }
            ],
            "selectedEvidence": [
                {
                    "title": "Agent workflow",
                    "jdRequirementIds": ["R-Agent"],
                    "technicalIntersections": ["Python"],
                    "behavioralProof": ["工具调用前执行权限检查。"],
                }
            ]
        },
        "proofProject": {
            "feasibilityConfidence": "high",
            "messageDisposition": "include",
        },
        "messageStyle": {
            "firstPersonPronoun": "我",
            "avoidGenericCapabilitySummary": True,
            "maximumExpandedEvidenceItems": 2,
            "portfolioStyleExplicitlyRequested": False,
            "mentionPortfolioBreadth": False,
            "avoidInternalAuditLanguage": True,
            "humanVoiceRequired": True,
            "mentionCodex": False,
            "mentionCareerAgent": False,
            "quantifiedTestCounts": False,
            "specificProofProject": True,
        },
        "messages": {"recruiterFirstOutreach": message},
        "qualityChecklist": quality,
    }
    (package_directory / "job_a_outreach_package_2026_08_09.json").write_text(
        json.dumps(payload, ensure_ascii=False),
        encoding="utf-8",
    )

    draft = ApplicationDraftService(
        repository,
        outreach_package_directory=package_directory,
    ).create("job_a")

    assert draft["message_draft"] == message
    assert "\n\n" in draft["message_draft"]


def test_refresh_with_unchanged_inputs_reuses_latest_draft(tmp_path) -> None:
    repository = _ready_repository(tmp_path)
    service = ApplicationDraftService(repository)

    first = service.create("job_a")
    second = service.create("job_a")

    assert second["draft_id"] == first["draft_id"]
    assert len(repository.list_application_drafts("job_a")) == 1


def test_outreach_uses_compact_responsibility_themes_not_raw_jd_sentence(
    tmp_path,
) -> None:
    repository = _ready_repository(tmp_path)
    raw_responsibility = (
        "负责业务需求分析和技术方案设计，建设Agent工作流，"
        "并确保生产环境的安全性和稳定性"
    )
    repository.replace_job_requirements(
        "job_a",
        [
            JobRequirement(
                requirement_id="requirement_application_focus",
                opportunity_id="job_a",
                category="responsibility",
                canonical_name=f"岗位职责：{raw_responsibility}",
                requirement_text=raw_responsibility,
                importance="required",
                learnability="medium",
            )
        ],
    )
    repository.save_assessment(
        analyze_opportunity(
            repository.load_profile(),
            repository.get_opportunity("job_a"),
        )
    )

    draft = ApplicationDraftService(repository).create("job_a")

    assert "希望有机会进一步沟通" in draft["message_draft"]
    assert f"岗位职责：{raw_responsibility}" not in draft["message_draft"]


def test_first_outreach_prefers_project_results_over_publication_titles(
    tmp_path,
) -> None:
    repository = _ready_repository(tmp_path)
    evidence = CandidateEvidenceService(repository)

    def confirm_evidence(evidence_type: str, title: str, statement: str) -> None:
        draft = evidence.create_draft(
            evidence_type=evidence_type,
            title=title,
            objective="记录经用户确认的求职事实。",
            source_references=["local:test-fixture"],
            claims=[
                {
                    "claim_type": "experience",
                    "statement": statement,
                    "source_reference": "local:test-fixture",
                    "use_scopes": ["resume", "recruiter_chat"],
                }
            ],
        )
        evidence.confirm(
            str(draft["record"]["evidence_id"]),
            expected_version=int(draft["record"]["version"]),
        )

    confirm_evidence(
        "publication",
        "A Very Long AI Paper Title",
        "论文中报告了模型测试结果。",
    )
    confirm_evidence(
        "project",
        "候选人职业智能体",
        "将岗位发现、企业研究和受控执行串成工作流，并保留状态、测试和审计记录。",
    )
    repository.save_assessment(
        analyze_opportunity(
            repository.load_profile(),
            repository.get_opportunity("job_a"),
            candidate_evidence=CandidateEvidenceService(repository).confirmed_snapshot(
                purpose="analysis"
            ),
        )
    )

    draft = ApplicationDraftService(repository).create("job_a")

    assert "候选人职业智能体" in draft["message_draft"]
    assert "状态、测试和审计记录" in draft["message_draft"]
    assert "A Very Long AI Paper Title" not in draft["message_draft"]


def test_first_outreach_drops_obsolete_regression_counts(tmp_path) -> None:
    repository = _ready_repository(tmp_path)
    evidence = CandidateEvidenceService(repository)
    candidate = evidence.create_draft(
        evidence_type="project",
        title="旧版候选人职业智能体记录",
        objective="验证历史结果不会继续进入首聊。",
        source_references=["local:test-fixture"],
        claims=[
            {
                "claim_type": "quantified_result",
                "statement": "历史记录写作完整回归913/913通过。",
                "source_reference": "local:test-fixture",
                "use_scopes": ["resume", "recruiter_chat"],
            }
        ],
    )
    evidence.confirm(
        str(candidate["record"]["evidence_id"]),
        expected_version=int(candidate["record"]["version"]),
    )
    repository.save_assessment(
        analyze_opportunity(
            repository.load_profile(),
            repository.get_opportunity("job_a"),
            candidate_evidence=evidence.confirmed_snapshot(purpose="analysis"),
        )
    )

    draft = ApplicationDraftService(repository).create("job_a")

    assert "913/913" not in draft["message_draft"]


def test_draft_binds_latest_current_approved_job_resume(tmp_path) -> None:
    repository = _ready_repository(tmp_path)
    resume_service = ResumeStudioService(repository)
    variant = resume_service.create_variant("job_a")
    approved_resume = resume_service.approve(
        variant.revision_id,
        confirmation=RESUME_APPROVAL_CONFIRMATION,
    )

    draft_service = ApplicationDraftService(repository)
    draft = draft_service.create("job_a")

    assert draft["resume_revision_id"] == approved_resume.revision_id
    assert draft["resume_revision_content_hash"] == approved_resume.content_hash
    assert draft["resumeRevisionCurrent"] is True

    profile = repository.load_profile()
    profile.skills.append("新增待刷新技能")
    repository.save_profile(profile)

    stale = draft_service.get(draft["draft_id"])
    assert stale["resumeRevisionCurrent"] is False
    with pytest.raises(ValueError, match="已变化|简历版本"):
        draft_service.approve(
            draft["draft_id"],
            confirmation=APPROVAL_CONFIRMATION,
        )


def test_application_draft_rejects_resume_from_another_profile(tmp_path) -> None:
    repository = _ready_repository(tmp_path)
    repository.save_profile(
        CandidateProfile(
            profile_id="secondary",
            display_name="二号候选人",
            education="本科",
            major="控制工程",
            skills=["MATLAB"],
            projects="二号候选人的独立项目。",
        )
    )
    resume_service = ResumeStudioService(repository)
    secondary_master = resume_service.create_master("secondary")
    secondary_variant = resume_service.create_variant(
        "job_a",
        base_revision_id=secondary_master.revision_id,
    )
    secondary_approved = resume_service.approve(
        secondary_variant.revision_id,
        confirmation=RESUME_APPROVAL_CONFIRMATION,
    )

    with pytest.raises(ValueError, match="当前候选人档案"):
        ApplicationDraftService(repository).create(
            "job_a",
            resume_revision_id=secondary_approved.revision_id,
        )


def test_approval_requires_exact_confirmation_and_never_enables_execution(tmp_path) -> None:
    repository = _ready_repository(tmp_path)
    service = ApplicationDraftService(repository)
    draft = service.create("job_a")

    with pytest.raises(ValueError, match="明确输入"):
        service.approve(draft["draft_id"], confirmation="同意")

    approved = service.approve(
        draft["draft_id"],
        confirmation=APPROVAL_CONFIRMATION,
        note="本机测试批准",
    )

    assert approved["status"] == "approved"
    assert approved["version"] == draft["version"] + 1
    assert approved["liveExecutionEnabled"] is False
    readiness = ApplicationReadinessService(repository).evaluate("job_a")
    assert readiness["applicationReady"] is True
    assert readiness["liveExecutionEnabled"] is False


def test_missing_profile_blocks_draft_creation(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    job = JobOpportunity("job_a", company_name="甲公司", job_title="工程师")
    repository.upsert_opportunity(job)
    repository.save_assessment(analyze_opportunity(repository.load_profile(), job))

    with pytest.raises(ValueError, match="资料尚不足"):
        ApplicationDraftService(repository).create("job_a")


def test_draft_creation_error_only_lists_draft_readiness_blockers(tmp_path) -> None:
    repository = _ready_repository(tmp_path)
    opportunity = repository.get_opportunity("job_a")
    assert opportunity is not None
    opportunity.salary_text = ""
    repository.upsert_opportunity(opportunity)
    repository.save_assessment(
        analyze_opportunity(repository.load_profile(), opportunity)
    )

    with pytest.raises(ValueError) as exc_info:
        ApplicationDraftService(repository).create("job_a")

    message = str(exc_info.value)
    assert "薪资资料不足" in message
    assert "尚未生成并确认该岗位的专属简历内容" not in message
    assert "尚未批准当前岗位投递草稿" not in message


def test_resume_variant_reorders_only_confirmed_evidence(tmp_path) -> None:
    repository = _ready_repository(tmp_path)
    profile = repository.load_profile()
    profile.projects = "校园活动组织：负责现场协调。\n机器人智能体：使用Python完成模型训练与评测。"
    repository.save_profile(profile)
    opportunity = repository.get_opportunity("job_a")
    repository.save_assessment(analyze_opportunity(profile, opportunity))

    draft = ApplicationDraftService(repository).create("job_a")
    resume = draft["resume_markdown"]

    assert resume.index("机器人智能体") < resume.index("校园活动组织")
    assert "按JD相关性排序" in resume
    assert "TensorFlow" not in resume


def test_jd_change_invalidates_existing_approval(tmp_path) -> None:
    repository = _ready_repository(tmp_path)
    service = ApplicationDraftService(repository)
    draft = service.create("job_a")
    approved = service.approve(
        draft["draft_id"],
        confirmation=APPROVAL_CONFIRMATION,
    )
    assert approved["approvalCurrent"] is True

    opportunity = repository.get_opportunity("job_a")
    assert opportunity is not None
    opportunity.jd_text += "新增要求：需要负责生产环境安全评测与故障恢复。"
    repository.upsert_opportunity(opportunity)

    stale = service.get(draft["draft_id"])
    readiness = ApplicationReadinessService(repository).evaluate("job_a")
    assert stale["approvalCurrent"] is False
    assert readiness["applicationReady"] is False
    assert any(
        item["id"] == "user_approval" and item["status"] == "block"
        for item in readiness["checks"]
    )


def test_profile_change_invalidates_assessment_draft_and_approval(tmp_path) -> None:
    repository = _ready_repository(tmp_path)
    service = ApplicationDraftService(repository)
    draft = service.create("job_a")
    approved = service.approve(
        draft["draft_id"],
        confirmation=APPROVAL_CONFIRMATION,
    )
    assert approved["profileCurrent"] is True
    assert approved["approvalCurrent"] is True

    profile = repository.load_profile()
    profile.projects += "\n新增项目：实现生产级Agent任务恢复和质量评测。"
    repository.save_profile(profile)

    stale = service.get(draft["draft_id"])
    readiness = ApplicationReadinessService(repository).evaluate("job_a")
    assert stale["profileCurrent"] is False
    assert stale["approvalCurrent"] is False
    assert readiness["applicationReady"] is False
    assert any(
        item["id"] == "assessment" and item["status"] == "block"
        for item in readiness["checks"]
    )


def test_requirement_semantics_invalidate_approval_but_capture_time_does_not(
    tmp_path,
) -> None:
    repository = _ready_repository(tmp_path)
    requirement = JobRequirement(
        requirement_id="requirement_stable_id",
        opportunity_id="job_a",
        category="skill",
        canonical_name="Python",
        requirement_text="熟悉 Python 工程开发",
        importance="required",
        learnability="quick",
        source_kind="jd",
        confidence=90,
        captured_at="2026-07-01T00:00:00+00:00",
    )
    repository.replace_job_requirements("job_a", [requirement])
    profile = repository.load_profile()
    opportunity = repository.get_opportunity("job_a")
    assert opportunity is not None
    repository.save_assessment(analyze_opportunity(profile, opportunity))
    service = ApplicationDraftService(repository)
    draft = service.create("job_a")
    approved = service.approve(
        draft["draft_id"],
        confirmation=APPROVAL_CONFIRMATION,
    )
    original_fingerprint = approved["analysis_context_fingerprint"]

    repository.replace_job_requirements(
        "job_a",
        [replace(requirement, captured_at="2026-07-13T12:00:00+00:00")],
    )
    unchanged = service.get(draft["draft_id"])
    assert unchanged["analysis_context_fingerprint"] == original_fingerprint
    assert unchanged["analysisContextCurrent"] is True
    assert unchanged["approvalCurrent"] is True

    repository.replace_job_requirements(
        "job_a",
        [replace(requirement, importance="preferred")],
    )
    changed = service.get(draft["draft_id"])
    assert changed["analysisContextCurrent"] is False
    assert changed["approvalCurrent"] is False


def test_evidence_content_change_invalidates_approval_but_capture_time_does_not(
    tmp_path,
) -> None:
    repository = _ready_repository(tmp_path)
    service = ApplicationDraftService(repository)
    draft = service.create("job_a")
    service.approve(draft["draft_id"], confirmation=APPROVAL_CONFIRMATION)
    evidence = next(
        item
        for item in repository.list_research_evidence_context("job_a")
        if item.category == "company_stage"
    )

    repository.save_research_evidence(
        replace(evidence, captured_at="2026-07-13T12:00:00+00:00")
    )
    assert service.get(draft["draft_id"])["approvalCurrent"] is True

    CompanyResearchService(repository).record(
        opportunity_id="job_a",
        category=evidence.category,
        source_url=evidence.source_url,
        source_title=evidence.source_title,
        summary=evidence.summary + "实质内容更新",
        confidence=evidence.confidence,
        stance=evidence.stance,
        claim_type=evidence.claim_type,
        source_type=evidence.source_type,
        source_tier=evidence.source_tier,
        published_at=evidence.published_at,
    )
    changed = service.get(draft["draft_id"])
    assert changed["analysisContextCurrent"] is False
    assert changed["approvalCurrent"] is False


def test_assessment_and_scoring_semantics_are_bound_without_timestamp_noise(
    tmp_path,
) -> None:
    repository = _ready_repository(tmp_path)
    service = ApplicationDraftService(repository)
    first = service.create("job_a")
    service.approve(first["draft_id"], confirmation=APPROVAL_CONFIRMATION)
    assessment = repository.get_assessment("job_a")
    assert assessment is not None

    repository.save_assessment(
        replace(assessment, generated_at="2026-07-13T12:00:00+00:00")
    )
    repository.save_scoring_settings(CareerScoringSettings())
    unchanged = service.get(first["draft_id"])
    assert unchanged["analysisContextCurrent"] is True
    assert unchanged["approvalCurrent"] is True

    repository.save_assessment(
        replace(assessment, recommendation=assessment.recommendation + "需人工复核")
    )
    assert service.get(first["draft_id"])["approvalCurrent"] is False

    second = service.create("job_a")
    service.approve(second["draft_id"], confirmation=APPROVAL_CONFIRMATION)
    repository.save_scoring_settings(
        CareerScoringSettings(
            fit_weight=35,
            salary_weight=25,
            company_weight=20,
            competition_weight=10,
            long_term_weight=10,
        )
    )
    changed = service.get(second["draft_id"])
    assert changed["analysisContextCurrent"] is False
    assert changed["approvalCurrent"] is False
