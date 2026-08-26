from __future__ import annotations

import json

from desktop_reply_agent.candidate_evidence import CandidateEvidenceService
from desktop_reply_agent.career_models import JobOpportunity, JobRequirement
from desktop_reply_agent.career_store import CareerRepository
from desktop_reply_agent.codex_control import CodexControlService
from desktop_reply_agent.interview_evidence_positioning import (
    InterviewEvidencePositioningService,
)


def _qualified_job(
    opportunity_id: str,
    *,
    company: str,
    title: str,
    jd_text: str,
) -> JobOpportunity:
    return JobOpportunity(
        opportunity_id=opportunity_id,
        company_name=company,
        job_title=title,
        jd_text=jd_text * 3,
        role_responsibilities=jd_text,
    )


def _create_evidence(
    service: CandidateEvidenceService,
    *,
    evidence_id: str,
    title: str,
    use_scopes: list[str],
    source_reference: str,
) -> dict[str, object]:
    return service.create_draft(
        evidence_id=evidence_id,
        evidence_type=(
            "publication" if "publication" in evidence_id else "project"
        ),
        title=title,
        objective="用可核验资料说明问题、方案、评测结果与局限。",
        responsibilities=["参与需求拆解、方案讨论和结果复核，具体边界待本人确认。"],
        technical_stack=["Python", "RAG", "随机森林", "Agent"],
        challenges=["事实边界和失败恢复"],
        actions=["比较方案并保存可复现测试"],
        verifiable_results=["原稿、工程文档和测试记录可复核"],
        retrospective="项目整体存在不等于本人独立完成全部模块。",
        source_references=[source_reference],
        source_kind="model_suggestion",
        claims=[
            {
                "claim_id": f"{evidence_id}_claim",
                "claim_type": "responsibility",
                "statement": "参与需求拆解、方案比较和结果复核。",
                "skills": ["Python", "Agent"],
                "tags": ["个人贡献"],
                "source_reference": source_reference,
                "use_scopes": use_scopes,
            }
        ],
    )


def test_positioning_keeps_drafts_out_of_interview_facts_and_redacts_paths(
    tmp_path,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.upsert_opportunity(
        _qualified_job(
            "job_energy",
            company="能源科技",
            title="能源Agent工程师",
            jd_text=(
                "负责电力工业场站的多智能体、RAG、LangGraph工作流、异步接口、"
                "熔断降级、人工兜底、设备故障和时序振动数据分析。"
            ),
        )
    )
    repository.replace_job_requirements(
        "job_energy",
        [
            JobRequirement(
                requirement_id="requirement_agent",
                opportunity_id="job_energy",
                category="skill",
                canonical_name="LangGraph与RAG",
                requirement_text="需要使用LangGraph、RAG和多智能体完成能源场景交付",
                importance="required",
                learnability="medium",
            )
        ],
    )
    evidence = CandidateEvidenceService(repository)
    paper = _create_evidence(
        evidence,
        evidence_id="candidate_evidence_publication_hvdc_random_forest",
        title="配电室随机森林故障诊断",
        use_scopes=["analysis", "interview"],
        source_reference=r"local:C:\private\paper.pdf",
    )
    project = _create_evidence(
        evidence,
        evidence_id="candidate_evidence_project_ai_career_agent",
        title="AI Career Agent",
        use_scopes=["analysis", "interview"],
        source_reference=r"local:C:\private\career_agent",
    )
    evidence.confirm(
        project["record"]["evidence_id"],
        expected_version=project["record"]["version"],
    )
    analysis_only = _create_evidence(
        evidence,
        evidence_id="candidate_evidence_project_analysis_only",
        title="仅分析用途项目",
        use_scopes=["analysis"],
        source_reference=r"local:C:\private\analysis_only",
    )
    evidence.confirm(
        analysis_only["record"]["evidence_id"],
        expected_version=analysis_only["record"]["version"],
    )
    rejected = _create_evidence(
        evidence,
        evidence_id="candidate_evidence_project_rejected",
        title="已拒绝项目",
        use_scopes=["analysis", "interview"],
        source_reference=r"local:C:\private\rejected",
    )
    evidence.reject(
        rejected["record"]["evidence_id"],
        expected_version=rejected["record"]["version"],
        reason="用户确认该描述不准确",
    )

    pack = InterviewEvidencePositioningService(repository).build("job_energy")
    items = {item["evidenceId"]: item for item in pack["evidenceItems"]}

    assert (
        items[paper["record"]["evidence_id"]]["readinessState"]
        == "review_required"
    )
    assert (
        items[paper["record"]["evidence_id"]]["supportedInterviewClaims"] == []
    )
    assert (
        items[project["record"]["evidence_id"]]["readinessState"]
        == "interview_ready"
    )
    assert items[project["record"]["evidence_id"]][
        "confirmedInterviewClaimCount"
    ] == 1
    assert items[project["record"]["evidence_id"]][
        "interviewScopedDraftClaimCount"
    ] == 0
    assert (
        items[analysis_only["record"]["evidence_id"]]["readinessState"]
        == "scope_not_authorized"
    )
    assert rejected["record"]["evidence_id"] not in items
    assert pack["liveExternalWritesEnabled"] is False
    serialized = json.dumps(pack, ensure_ascii=False)
    assert "local:" not in serialized
    assert r"C:\private" not in serialized
    assert "_rankingScore" not in serialized


def test_same_paper_uses_different_angles_for_different_job_requirements(
    tmp_path,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.upsert_opportunity(
        _qualified_job(
            "job_industrial",
            company="工业企业",
            title="工业智能化工程师",
            jd_text=(
                "负责能源电力工业设备运维、故障诊断、时序振动、现场生产和客户交付。"
            ),
        )
    )
    repository.upsert_opportunity(
        _qualified_job(
            "job_vision",
            company="视觉科技",
            title="多模态视觉工程师",
            jd_text=(
                "负责多模态视觉、图像视频、计算机视觉、深度估计、检测、OCR和传感融合。"
            ),
        )
    )
    evidence = CandidateEvidenceService(repository)
    paper = _create_evidence(
        evidence,
        evidence_id="candidate_evidence_publication_hvdc_random_forest",
        title="配电室随机森林故障诊断",
        use_scopes=["analysis", "interview"],
        source_reference="document:paper#page=1",
    )
    medical = _create_evidence(
        evidence,
        evidence_id="candidate_evidence_publication_medical_registration_survey",
        title="医学图像配准综述",
        use_scopes=["analysis", "interview"],
        source_reference="document:medical#page=1",
    )
    positioning = InterviewEvidencePositioningService(repository)

    industrial = positioning.build("job_industrial")
    vision = positioning.build("job_vision")
    industrial_item = next(
        item
        for item in industrial["evidenceItems"]
        if item["evidenceId"] == paper["record"]["evidence_id"]
    )
    vision_item = next(
        item
        for item in vision["evidenceItems"]
        if item["evidenceId"] == paper["record"]["evidence_id"]
    )

    assert industrial_item["primaryFocus"] == "industrial_agent"
    assert vision_item["primaryFocus"] == "multimodal_cv"
    assert industrial_item["roleAngle"] != vision_item["roleAngle"]
    assert "工业现场" in industrial_item["roleAngle"]
    assert "多通道信号" in vision_item["roleAngle"]
    industrial_ids = [
        item["evidenceId"] for item in industrial["evidenceItems"]
    ]
    assert industrial_ids.index(paper["record"]["evidence_id"]) < (
        industrial_ids.index(medical["record"]["evidence_id"])
    )


def test_interview_preparation_context_exposes_review_queue_not_candidate_facts(
    tmp_path,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.upsert_opportunity(
        _qualified_job(
            "job_agent",
            company="甲公司",
            title="AI Agent工程师",
            jd_text="负责Agent、RAG、工具调用、工作流编排、评测、熔断和人工兜底。",
        )
    )
    evidence = CandidateEvidenceService(repository)
    draft = _create_evidence(
        evidence,
        evidence_id="candidate_evidence_project_ai_career_agent",
        title="AI Career Agent",
        use_scopes=["analysis", "interview"],
        source_reference=r"local:C:\private\readme.md",
    )

    context = CodexControlService(repository).context(
        opportunity_id="job_agent",
        purpose="interview_preparation",
    )

    assert context["candidateEvidence"]["interview"]["claimCount"] == 0
    assert context["candidateEvidenceReviewQueue"][0]["evidenceId"] == draft[
        "record"
    ]["evidence_id"]
    assert context["candidateEvidenceReviewQueue"][0]["status"] == "draft"
    assert "不得作为候选人已确认事实" in context[
        "candidateEvidenceReviewQueue"
    ][0]["policy"]
    serialized = json.dumps(context, ensure_ascii=False)
    assert "local:" not in serialized
    assert r"C:\private" not in serialized
