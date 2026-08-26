from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from desktop_reply_agent.application_draft import (
    APPROVAL_CONFIRMATION,
    ApplicationDraftService,
)
from desktop_reply_agent.candidate_evidence import CandidateEvidenceService
from desktop_reply_agent.career_analysis import analyze_opportunity
from desktop_reply_agent.career_conversation_context import (
    CareerConversationContextBuilder,
)
from desktop_reply_agent.career_models import (
    CandidateProfile,
    JobOpportunity,
    candidate_profile_fingerprint,
)
from desktop_reply_agent.career_store import CareerRepository
from desktop_reply_agent.codex_control import CodexControlService


PRIVATE_SOURCE = "local/private/candidate_evidence.md"


def _profile() -> CandidateProfile:
    return CandidateProfile(
        display_name="测试候选人",
        education="全日制本科",
        major="自动化",
        target_roles=["AI Agent 工程师"],
        preferred_cities=["北京"],
        skills=["Python"],
        projects="使用 Python 搭建可复现的自动化工作流并完成离线评测。",
        career_goal="从事 AI Agent 与智能自动化研发。",
    )


def _opportunity() -> JobOpportunity:
    return JobOpportunity(
        "job_a",
        company_name="示例科技",
        job_title="AI Agent 工程师",
        city="北京",
        salary_text="20-30K",
        employment_type="全职",
        company_stage="成长型企业",
        industry_outlook="企业AI应用持续增长",
        work_schedule="双休",
        interview_format="线上两轮",
        written_test="无笔试",
        interview_difficulty="中等",
        jd_text=(
            "负责使用 Python 构建 AI Agent 工作流、工具调用、离线评测和服务集成；"
            "参与需求分析、方案设计、自动化测试、故障定位、技术文档与交付复盘。"
            "候选人需要能用可复现的项目证据说明实际解决问题的过程与结果。"
        ),
    )


def _repository(tmp_path: Path) -> CareerRepository:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.save_profile(_profile())
    repository.upsert_opportunity(_opportunity())
    _refresh_assessment(repository)
    return repository


def _refresh_assessment(repository: CareerRepository) -> None:
    opportunity = repository.get_opportunity("job_a")
    assert opportunity is not None
    candidate_evidence = CandidateEvidenceService(repository).confirmed_snapshot(
        purpose="analysis"
    )
    repository.save_assessment(
        analyze_opportunity(
            repository.load_profile(),
            opportunity,
            candidate_evidence=candidate_evidence,
        )
    )


def _create_evidence(
    service: CandidateEvidenceService,
    *,
    title: str,
    statement: str,
    use_scopes: list[str],
    evidence_type: str = "project",
    claim_type: str = "experience",
    skill: str = "",
    confirm: bool = True,
) -> dict[str, Any]:
    draft = service.create_draft(
        evidence_type=evidence_type,
        title=title,
        objective="记录一项经过用户核对后才能用于求职的能力事实。",
        technical_stack=[skill] if skill else [],
        source_references=[PRIVATE_SOURCE],
        claims=[
            {
                "claim_type": claim_type,
                "statement": statement,
                "canonical_name": skill if claim_type == "skill" else "",
                "skills": [skill] if skill else [],
                "source_reference": PRIVATE_SOURCE,
                "use_scopes": use_scopes,
            }
        ],
    )
    if not confirm:
        return draft
    return service.confirm(
        str(draft["record"]["evidence_id"]),
        expected_version=int(draft["record"]["version"]),
    )


def test_candidate_facts_fingerprint_preserves_legacy_value_until_confirmation(
    tmp_path: Path,
) -> None:
    repository = _repository(tmp_path)
    service = CandidateEvidenceService(repository)
    legacy_fingerprint = candidate_profile_fingerprint(repository.load_profile())

    draft = _create_evidence(
        service,
        title="待确认技能",
        statement="能够使用 Rust 编写服务。",
        use_scopes=["analysis"],
        evidence_type="skill",
        claim_type="skill",
        skill="Rust",
        confirm=False,
    )

    assert repository.candidate_facts_fingerprint() == legacy_fingerprint

    service.confirm(
        str(draft["record"]["evidence_id"]),
        expected_version=int(draft["record"]["version"]),
    )

    assert repository.candidate_facts_fingerprint() != legacy_fingerprint


def test_analysis_ignores_drafts_and_consumes_confirmed_analysis_claims(
    tmp_path: Path,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.save_profile(_profile())
    opportunity = _opportunity()
    opportunity.jd_text += " 核心服务需要使用 Rust。"
    repository.upsert_opportunity(opportunity)
    service = CandidateEvidenceService(repository)
    draft = _create_evidence(
        service,
        title="Rust 服务能力",
        statement="独立完成过 Rust 服务模块。",
        use_scopes=["analysis"],
        evidence_type="skill",
        claim_type="skill",
        skill="Rust",
        confirm=False,
    )

    unconfirmed_snapshot = service.confirmed_snapshot(purpose="analysis")
    before = analyze_opportunity(
        repository.load_profile(),
        opportunity,
        candidate_evidence=unconfirmed_snapshot,
    )
    assert "Rust" not in before.matched_skills
    assert before.candidate_evidence_fingerprint == ""

    service.confirm(
        str(draft["record"]["evidence_id"]),
        expected_version=int(draft["record"]["version"]),
    )
    confirmed_snapshot = service.confirmed_snapshot(purpose="analysis")
    after = analyze_opportunity(
        repository.load_profile(),
        opportunity,
        candidate_evidence=confirmed_snapshot,
    )

    assert "Rust" in after.matched_skills
    assert after.candidate_evidence_fingerprint == confirmed_snapshot["fingerprint"]


def test_application_draft_keeps_resume_and_recruiter_chat_claims_isolated(
    tmp_path: Path,
) -> None:
    repository = _repository(tmp_path)
    evidence_service = CandidateEvidenceService(repository)
    _create_evidence(
        evidence_service,
        title="简历专用项目",
        statement="RESUME_ONLY：完成 Agent 离线评测闭环。",
        use_scopes=["resume"],
        evidence_type="project",
        skill="Python",
    )
    _create_evidence(
        evidence_service,
        title="沟通专用经历",
        statement="CHAT_ONLY：可以向 HR 介绍工具调用实践。",
        use_scopes=["recruiter_chat"],
        evidence_type="work",
        skill="Python",
    )
    _refresh_assessment(repository)

    draft = ApplicationDraftService(repository).create("job_a")
    resume = str(draft["resume_markdown"])
    message = str(draft["message_draft"])

    assert "RESUME_ONLY" in resume
    assert "CHAT_ONLY" not in resume
    assert "CHAT_ONLY" in message
    assert "RESUME_ONLY" not in message
    assert PRIVATE_SOURCE not in resume
    assert PRIVATE_SOURCE not in message


def test_external_snapshot_does_not_inherit_record_stack_from_other_claims(
    tmp_path: Path,
) -> None:
    repository = _repository(tmp_path)
    evidence_service = CandidateEvidenceService(repository)
    draft = evidence_service.create_draft(
        evidence_type="project",
        title="混合用途项目",
        objective="验证同一证据记录内的声明用途隔离。",
        technical_stack=["Python", "内部工具X"],
        claims=[
            {
                "claim_type": "skill",
                "statement": "可在简历中说明 Python 能力。",
                "canonical_name": "Python",
                "skills": ["Python"],
                "use_scopes": ["resume"],
            },
            {
                "claim_type": "skill",
                "statement": "内部分析才能使用内部工具X。",
                "canonical_name": "内部工具X",
                "skills": ["内部工具X"],
                "use_scopes": ["analysis"],
            },
        ],
    )
    evidence_service.confirm(
        str(draft["record"]["evidence_id"]),
        expected_version=int(draft["record"]["version"]),
    )

    resume_snapshot = evidence_service.confirmed_snapshot(purpose="resume")
    analysis_snapshot = evidence_service.confirmed_snapshot(purpose="analysis")

    assert resume_snapshot["claimCount"] == 1
    assert resume_snapshot["claims"][0]["technicalStack"] == ["Python"]
    assert "内部工具X" not in json.dumps(resume_snapshot, ensure_ascii=False)
    assert any(
        "内部工具X" in claim["technicalStack"]
        for claim in analysis_snapshot["claims"]
    )


@pytest.mark.parametrize("mutation", ["confirm", "modify"])
def test_candidate_evidence_changes_invalidate_approved_application_draft(
    tmp_path: Path,
    mutation: str,
) -> None:
    repository = _repository(tmp_path / mutation)
    evidence_service = CandidateEvidenceService(repository)
    _create_evidence(
        evidence_service,
        title="Python岗位匹配基线",
        statement="已确认可使用Python完成自动化工作流。",
        use_scopes=["analysis"],
        evidence_type="project",
        claim_type="skill",
        skill="Python",
    )
    _refresh_assessment(repository)
    confirmed: dict[str, Any] | None = None
    if mutation == "modify":
        confirmed = _create_evidence(
            evidence_service,
            title="已确认基线",
            statement="已确认的基线能力声明。",
            use_scopes=["resume"],
        )
        _refresh_assessment(repository)

    draft_service = ApplicationDraftService(repository)
    draft = draft_service.create("job_a")
    approved = draft_service.approve(
        str(draft["draft_id"]),
        confirmation=APPROVAL_CONFIRMATION,
    )
    assert approved["profileCurrent"] is True
    assert approved["approvalCurrent"] is True

    if mutation == "confirm":
        _create_evidence(
            evidence_service,
            title="新确认事实",
            statement="批准后新确认的能力声明。",
            use_scopes=["analysis"],
        )
    else:
        assert confirmed is not None
        evidence_service.update(
            str(confirmed["record"]["evidence_id"]),
            expected_version=int(confirmed["record"]["version"]),
            title="修改后需要重新确认的事实",
        )

    stale = draft_service.get(str(draft["draft_id"]))
    assert stale["profileCurrent"] is False
    assert stale["approvalCurrent"] is False


def test_conversation_context_only_injects_recruiter_chat_claims(
    tmp_path: Path,
) -> None:
    repository = _repository(tmp_path)
    evidence_service = CandidateEvidenceService(repository)
    _create_evidence(
        evidence_service,
        title="简历事实",
        statement="RESUME_ONLY_CONTEXT：只能用于简历。",
        use_scopes=["resume"],
    )
    _create_evidence(
        evidence_service,
        title="HR 沟通事实",
        statement="CHAT_ONLY_CONTEXT：允许用于 HR 沟通。",
        use_scopes=["recruiter_chat"],
    )

    context = "\n".join(CareerConversationContextBuilder(repository).build("job_a").rules)

    assert "CHAT_ONLY_CONTEXT" in context
    assert "RESUME_ONLY_CONTEXT" not in context
    assert PRIVATE_SOURCE not in context


def test_codex_context_filters_candidate_evidence_by_purpose_and_hides_sources(
    tmp_path: Path,
) -> None:
    repository = _repository(tmp_path)
    evidence_service = CandidateEvidenceService(repository)
    _create_evidence(
        evidence_service,
        title="分析事实",
        statement="ANALYSIS_ONLY_CODEX",
        use_scopes=["analysis"],
    )
    _create_evidence(
        evidence_service,
        title="简历事实",
        statement="RESUME_ONLY_CODEX",
        use_scopes=["resume"],
    )
    _create_evidence(
        evidence_service,
        title="沟通事实",
        statement="CHAT_ONLY_CODEX",
        use_scopes=["recruiter_chat"],
    )
    control = CodexControlService(repository)

    job_analysis = control.context(purpose="job_analysis")
    application_draft = control.context(purpose="application_draft")
    hr_reply = control.context(purpose="hr_reply_draft")
    company_research = control.context(purpose="company_research")

    assert set(job_analysis["candidateEvidence"]) == {"analysis"}
    assert set(application_draft["candidateEvidence"]) == {
        "analysis",
        "resume",
        "recruiter_chat",
    }
    assert set(hr_reply["candidateEvidence"]) == {"recruiter_chat"}
    assert company_research["candidateEvidence"] == {}

    assert "ANALYSIS_ONLY_CODEX" in json.dumps(
        job_analysis["candidateEvidence"], ensure_ascii=False
    )
    assert "RESUME_ONLY_CODEX" in json.dumps(
        application_draft["candidateEvidence"]["resume"], ensure_ascii=False
    )
    hr_payload = json.dumps(hr_reply["candidateEvidence"], ensure_ascii=False)
    assert "CHAT_ONLY_CODEX" in hr_payload
    assert "RESUME_ONLY_CODEX" not in hr_payload

    for packet in (job_analysis, application_draft, hr_reply, company_research):
        serialized = json.dumps(packet.get("candidateEvidence", {}), ensure_ascii=False)
        assert "sourceRef" not in serialized
        assert PRIVATE_SOURCE not in serialized
