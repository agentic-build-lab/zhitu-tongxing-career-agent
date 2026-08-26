from __future__ import annotations

from pathlib import Path

import pytest

from desktop_reply_agent.candidate_automation_store import CandidateAutomationStore
from desktop_reply_agent.candidate_evidence import CandidateEvidenceService
from desktop_reply_agent.candidate_inbound_reply_workspace import (
    CandidateInboundReplyWorkspaceService,
)
from desktop_reply_agent.career_models import (
    CompanyResearchEvidence,
    JobOpportunity,
    JobRequirement,
)
from desktop_reply_agent.career_store import CareerRepository


def _services(tmp_path: Path):
    repository = CareerRepository(tmp_path / "career.sqlite3")
    store = CandidateAutomationStore(tmp_path / "automation.sqlite3")
    return repository, store, CandidateInboundReplyWorkspaceService(repository, store)


def _inbound(
    *,
    conversation_id: str,
    recruiter: str,
    company: str,
    job: str,
    text: str,
    message_id: str,
    observed_at: str = "2026-08-10T09:50:00+00:00",
) -> dict[str, object]:
    return {
        "observedAt": observed_at,
        "conversations": [
            {
                "conversationId": conversation_id,
                "recruiterName": recruiter,
                "companyName": company,
                "jobTitle": job,
                "unreadCount": 1,
                "lastMessage": {
                    "direction": "recruiter",
                    "text": text,
                    "externalMessageId": message_id,
                    "timeText": observed_at,
                    "observedAt": observed_at,
                },
            }
        ],
    }


def test_same_recruiter_name_never_overrides_company_and_job_identity(tmp_path: Path) -> None:
    repository, store, service = _services(tmp_path)
    repository.upsert_opportunity(
        JobOpportunity(
            "job_deca",
            company_name="哆咔互娱(DECA)",
            job_title="AI Agent 开发工程师",
            recruiter_name="庞女士",
        )
    )
    repository.upsert_opportunity(
        JobOpportunity(
            "job_other",
            company_name="另一家公司",
            job_title="大模型工程师",
            recruiter_name="庞女士",
        )
    )
    store.record_inbox_snapshot(
        _inbound(
            conversation_id="conversation_deca",
            recruiter="庞女士",
            company="哆咔互娱(DECA)",
            job="AI Agent 开发工程师",
            text="你好啊，可以聊一聊~",
            message_id="deca_one",
        )
    )

    workspace = service.workspace()

    assert workspace["attentionRequired"] is True
    assert workspace["preemptOutbound"] is True
    item = workspace["items"][0]
    assert item["opportunityId"] == "job_deca"
    assert item["binding"]["status"] == "verified"
    assert item["binding"]["recruiterNameUsedAsKey"] is False
    assert item["intent"] == "greeting"
    assert item["recommendedCandidateEvidence"] == []
    assert store.list_conversations()[0]["opportunity_id"] == ""
    prefill = item["draftPrefill"]
    service.validate_draft_binding(
        opportunity_id=prefill["opportunityId"],
        conversation_id=prefill["conversationKey"],
        message_fingerprint=prefill["inboundMessageId"],
        message_text=prefill["messageText"],
        received_at=prefill["receivedAt"],
    )
    assert store.list_conversations()[0]["opportunity_id"] == "job_deca"


def test_recruiter_name_alone_cannot_bind_an_unknown_company(tmp_path: Path) -> None:
    repository, store, service = _services(tmp_path)
    repository.upsert_opportunity(
        JobOpportunity(
            "job_known",
            company_name="已知公司",
            job_title="AI工程师",
            recruiter_name="庞女士",
        )
    )
    store.record_inbox_snapshot(
        _inbound(
            conversation_id="conversation_unknown",
            recruiter="庞女士",
            company="未知公司",
            job="AI工程师",
            text="您好，可以聊聊吗",
            message_id="unknown_one",
        )
    )

    item = service.workspace()["items"][0]

    assert item["binding"]["status"] == "unresolved"
    assert item["opportunityId"] == ""
    assert item["canCreateDraft"] is False
    assert item["draftPrefill"] is None


def test_technical_question_builds_bounded_company_job_history_and_evidence_packet(
    tmp_path: Path,
) -> None:
    repository, store, service = _services(tmp_path)
    repository.upsert_opportunity(
        JobOpportunity(
            "job_agent",
            company_name="甲科技",
            job_title="Agent 平台开发",
            city="北京",
            salary_text="25-35K",
            recruiter_name="王女士",
            jd_text="负责 LLM Agent 工作流、Python 服务和工具资产管理。",
            role_responsibilities="建设可评测的 Agent 平台并支持业务团队使用。",
            source_url="https://jobs.example/agent",
        )
    )
    repository.replace_job_requirements(
        "job_agent",
        [
            JobRequirement(
                "requirement_python",
                "job_agent",
                "skill",
                "Python",
                "熟悉 Python 服务开发",
                importance="required",
            )
        ],
    )
    repository.save_research_evidence(
        CompanyResearchEvidence(
            "research_address",
            "job_agent",
            "address",
            "https://company.example/contact",
            "甲科技联系页",
            "公司办公地址为北京市海淀区公开办公地点。",
            confidence=95,
            claim_type="verified_fact",
            source_type="company_official",
            source_tier="primary",
        )
    )
    evidence = CandidateEvidenceService(repository)
    draft = evidence.create_draft(
        evidence_type="project",
        evidence_id="evidence_agent",
        title="Agent 工作流项目",
        objective="构建可评测的 Agent 工作流。",
        technical_stack=["Python", "LLM"],
        claims=[
            {
                "claimId": "claim_python_agent",
                "claimType": "experience",
                "statement": "我使用 Python 构建过带工具调用与评测的 Agent 工作流。",
                "canonicalName": "Python",
                "skills": ["Python", "LLM"],
                "useScopes": ["analysis", "recruiter_chat"],
            }
        ],
        source_kind="manual",
    )
    evidence.confirm(
        str(draft["record"]["evidence_id"]),
        expected_version=int(draft["record"]["version"]),
        actor="user",
    )
    store.record_inbox_snapshot(
        _inbound(
            conversation_id="conversation_agent",
            recruiter="王女士",
            company="甲科技",
            job="Agent 平台开发",
            text="你做过哪些 Python Agent 项目，具体怎么评测？",
            message_id="agent_question",
        )
    )

    item = service.workspace()["items"][0]

    assert item["intent"] == "project_question"
    assert item["opportunity"]["city"] == "北京"
    assert item["opportunity"]["officeAddress"]["status"] == "verified"
    assert item["requirements"][0]["name"] == "Python"
    assert len(item["companyResearch"]) == 1
    assert len(item["recommendedCandidateEvidence"]) == 1
    assert item["recommendedCandidateEvidence"][0]["claimId"] == "claim_python_agent"
    assert len(item["recommendedCandidateEvidence"]) <= 3
    assert item["messageHistory"][-1]["direction"] == "recruiter"
    assert item["draftPrefill"]["selectedCandidateClaimIds"] == ["claim_python_agent"]


def test_exact_draft_binding_rejects_superseded_message(tmp_path: Path) -> None:
    repository, store, service = _services(tmp_path)
    repository.upsert_opportunity(
        JobOpportunity(
            "job_exact",
            company_name="精确公司",
            job_title="AI工程师",
        )
    )
    store.record_inbox_snapshot(
        _inbound(
            conversation_id="conversation_exact",
            recruiter="李女士",
            company="精确公司",
            job="AI工程师",
            text="第一条消息",
            message_id="exact_one",
        )
    )
    first = service.workspace()["items"][0]
    store.record_inbox_snapshot(
        _inbound(
            conversation_id="conversation_exact",
            recruiter="李女士",
            company="精确公司",
            job="AI工程师",
            text="第二条更新消息",
            message_id="exact_two",
            observed_at="2026-08-10T09:51:00+00:00",
        )
    )

    with pytest.raises(ValueError, match="更新、处理或替代"):
        service.validate_draft_binding(
            opportunity_id="job_exact",
            conversation_id="conversation_exact",
            message_fingerprint=first["messageFingerprint"],
            message_text=first["messageText"],
            received_at=first["receivedAt"],
        )
