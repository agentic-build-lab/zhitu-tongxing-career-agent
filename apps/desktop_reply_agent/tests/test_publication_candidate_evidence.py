from __future__ import annotations

from pathlib import Path

from desktop_reply_agent.application_draft import ApplicationDraftService
from desktop_reply_agent.application_readiness import ApplicationReadinessService
from desktop_reply_agent.candidate_document_reasoner import (
    CANDIDATE_DOCUMENT_PROPOSAL_PROMPT,
)
from desktop_reply_agent.candidate_evidence import CandidateEvidenceService
from desktop_reply_agent.candidate_evidence_tab import EVIDENCE_TYPE_LABELS
from desktop_reply_agent.career_analysis import analyze_opportunity
from desktop_reply_agent.career_models import (
    CANDIDATE_EVIDENCE_TYPES,
    CandidateProfile,
    JobOpportunity,
)
from desktop_reply_agent.career_store import CareerRepository
from desktop_reply_agent.career_workflow import CareerWorkflowService
from desktop_reply_agent.resume_document_export import render_resume_markdown
from desktop_reply_agent.resume_studio import ResumeStudioService


PUBLICATION_TITLE = "基于随机森林与Unity3D的场景研究"
PUBLICATION_STATEMENT = (
    "参与基于随机森林与Unity3D的场景研究，并对研究推进与论文完成发挥重要作用。"
)


def _repository(tmp_path: Path) -> CareerRepository:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.save_profile(
        CandidateProfile(
            display_name="测试候选人",
            education="本科",
            major="自动化",
            target_roles=["AI应用工程师"],
            preferred_employment_types=["全职"],
            skills=["Python"],
            career_goal="从事AI应用与企业智能化落地。",
        )
    )
    repository.upsert_opportunity(
        JobOpportunity(
            "job_publication",
            company_name="示例企业",
            job_title="AI应用工程师",
            city="北京",
            employment_type="全职",
            salary_text="18-25K",
            company_stage="成长型企业",
            industry_outlook="企业AI应用持续增长",
            work_schedule="双休",
            interview_format="线上两轮",
            written_test="无笔试",
            interview_difficulty="中等",
            jd_text=(
                "负责使用Python、随机森林和Unity3D完成智能化场景的需求分析、"
                "原型验证、技术方案、离线评测、系统集成与交付复盘；"
                "能够用已经确认的项目或研究证据说明问题分析过程，不要求虚构个人职责。"
            ),
        )
    )
    return repository


def _create_draft(
    service: CandidateEvidenceService,
    *,
    evidence_type: str,
    title: str,
    statement: str,
) -> dict[str, object]:
    return service.create_draft(
        evidence_type=evidence_type,
        title=title,
        objective="记录经用户核对后才能用于求职的候选人事实。",
        technical_stack=["Python", "随机森林", "Unity3D"],
        claims=[
            {
                "claim_type": "experience",
                "statement": statement,
                "skills": ["Python", "随机森林", "Unity3D"],
                "use_scopes": ["analysis", "resume"],
            }
        ],
    )


def _confirm(
    service: CandidateEvidenceService,
    draft: dict[str, object],
) -> None:
    record = draft["record"]
    assert isinstance(record, dict)
    service.confirm(
        str(record["evidence_id"]),
        expected_version=int(record["version"]),
    )


def test_publication_is_a_first_class_candidate_evidence_type() -> None:
    assert "publication" in CANDIDATE_EVIDENCE_TYPES
    assert EVIDENCE_TYPE_LABELS["publication"] == "论文与研究"
    assert "project|publication|work" in CANDIDATE_DOCUMENT_PROPOSAL_PROMPT


def test_publication_requires_confirmation_and_resume_scope_before_use(
    tmp_path: Path,
) -> None:
    repository = _repository(tmp_path)
    evidence_service = CandidateEvidenceService(repository)
    publication_draft = _create_draft(
        evidence_service,
        evidence_type="publication",
        title=PUBLICATION_TITLE,
        statement=PUBLICATION_STATEMENT,
    )
    legacy_project_draft = _create_draft(
        evidence_service,
        evidence_type="project",
        title="旧类型项目",
        statement="使用Python完成一个可复现的自动化原型。",
    )
    resume_studio = ResumeStudioService(repository)

    before_confirmation = resume_studio.create_master()
    before_text = str(before_confirmation.content.to_dict())
    assert PUBLICATION_TITLE not in before_text
    assert PUBLICATION_STATEMENT not in before_text

    _confirm(evidence_service, publication_draft)
    _confirm(evidence_service, legacy_project_draft)

    confirmed_master = resume_studio.create_master()
    publication_blocks = [
        block
        for block in confirmed_master.content.blocks
        if block.section_kind == "research"
    ]
    assert len(publication_blocks) == 1
    assert publication_blocks[0].title == PUBLICATION_TITLE
    assert publication_blocks[0].text == PUBLICATION_STATEMENT
    assert any(
        block.section_kind == "project" and block.title == "旧类型项目"
        for block in confirmed_master.content.blocks
    )
    rendered_master = render_resume_markdown(confirmed_master.content)
    assert "## 论文与研究" in rendered_master
    assert f"### {PUBLICATION_TITLE}" in rendered_master

    opportunity = repository.get_opportunity("job_publication")
    assert opportunity is not None
    analysis_snapshot = evidence_service.confirmed_snapshot(purpose="analysis")
    assessment = analyze_opportunity(
        repository.load_profile(),
        opportunity,
        candidate_evidence=analysis_snapshot,
    )
    repository.save_assessment(assessment)
    assert "随机森林" in assessment.matched_skills
    assert "Unity3D" in assessment.matched_skills

    readiness = ApplicationReadinessService(repository).evaluate("job_publication")
    profile_check = next(
        item for item in readiness["checks"] if item["id"] == "profile"
    )
    assert profile_check["status"] == "pass"
    assert readiness["draftReady"] is True
    workflow = CareerWorkflowService(repository).plan("job_publication")
    assert workflow["stage"] != "profile_required"

    application = ApplicationDraftService(repository).create("job_publication")
    application_resume = str(application["resume_markdown"])
    assert "## 论文与研究" in application_resume
    assert PUBLICATION_TITLE in application_resume
    assert PUBLICATION_STATEMENT in application_resume
