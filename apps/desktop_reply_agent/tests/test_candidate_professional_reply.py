from __future__ import annotations

from typing import Any

import pytest

from desktop_reply_agent.candidate_evidence import CandidateEvidenceService
from desktop_reply_agent.candidate_professional_reply import (
    CandidateProfessionalReplyService,
)
from desktop_reply_agent.career_models import (
    CompanyResearchEvidence,
    JobOpportunity,
    JobRequirement,
)
from desktop_reply_agent.career_store import CareerRepository


class FakeStructuredModel:
    def __init__(self, results: list[dict[str, Any]]) -> None:
        self.results = list(results)
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def selected_reasoner(self) -> dict[str, str]:
        return {
            "provider": "deepseek",
            "model": "deepseek-v4-flash",
        }

    def generate_structured(
        self,
        system_prompt: str,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        self.calls.append((system_prompt, payload))
        return self.results.pop(0)


def _repository(tmp_path) -> CareerRepository:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.upsert_opportunity(
        JobOpportunity(
            opportunity_id="job_agent",
            company_name="示例智能体公司",
            job_title="Agent平台工程师",
            jd_text="负责Agent工作流可靠性和企业交付。",
        )
    )
    repository.replace_job_requirements(
        "job_agent",
        [
            JobRequirement(
                requirement_id="req_reliability",
                opportunity_id="job_agent",
                category="skill",
                canonical_name="可靠性",
                requirement_text="处理幂等、恢复和可观测性",
                importance="required",
            )
        ],
    )
    repository.save_research_evidence(
        CompanyResearchEvidence(
            evidence_id="research_company_direction",
            opportunity_id="job_agent",
            category="company_overview",
            source_url="https://example.com/official",
            source_title="公司官网",
            summary="公司公开信息强调生产级Agent工作流。",
            confidence=90,
            claim_type="verified_fact",
            source_type="company_official",
            source_tier="primary",
        )
    )
    evidence = CandidateEvidenceService(repository)
    draft = evidence.create_draft(
        evidence_type="project",
        title="Agent可靠执行",
        technical_stack=["Python", "FastAPI"],
        claims=[
            {
                "claimType": "achievement",
                "statement": (
                    "候选人使用Python和FastAPI实现过Agent工作流，"
                    "通过业务幂等键和事务发件箱避免重复外部动作。"
                ),
                "useScopes": ["analysis", "interview"],
            }
        ],
    )
    evidence.confirm(
        draft["record"]["evidence_id"],
        expected_version=draft["record"]["version"],
    )
    return repository


def test_professional_reply_uses_separate_company_and_candidate_references(
    tmp_path,
) -> None:
    repository = _repository(tmp_path)
    draft = {
        "canAnswer": True,
        "reply": (
            "我处理过Agent工作流的外部副作用问题，使用业务幂等键和"
            "事务发件箱避免重复动作。结合贵司生产级Agent工作流方向，"
            "如果由我负责，我会优先把写操作的结果未知状态和人工接管做完整。"
        ),
        "usedClaimIds": [],
        "usedRequirementIds": ["req_reliability"],
        "usedResearchEvidenceIds": ["research_company_direction"],
        "missingFacts": [],
        "reviewReasons": ["深度技术回复需人工确认"],
    }
    model = FakeStructuredModel([draft, dict(draft)])
    service = CandidateProfessionalReplyService(repository, model)
    context = service.context_builder.build(
        "job_agent",
        session_purpose="practice",
    )
    claim_id = context["validReferences"]["candidateClaimIds"][0]
    model.results[0]["usedClaimIds"] = [claim_id]
    model.results[1]["usedClaimIds"] = [claim_id]

    result = service.draft(
        opportunity_id="job_agent",
        message="你怎么处理Agent工作流的重复副作用？",
        recruiter_name="王女士",
    )

    assert result["canAnswer"] is True
    assert result["requiresUserReview"] is True
    assert result["usedClaimIds"] == [claim_id]
    assert result["usedResearchEvidenceIds"] == [
        "research_company_direction"
    ]
    assert result["groundingApplied"] is True
    assert result["researchAuditApplied"] is True
    assert len(model.calls) == 2


def test_professional_reply_audits_overstated_company_claim(tmp_path) -> None:
    repository = _repository(tmp_path)
    service = CandidateProfessionalReplyService(
        repository,
        FakeStructuredModel([]),
    )
    context = service.context_builder.build(
        "job_agent",
        session_purpose="practice",
    )
    claim_id = context["validReferences"]["candidateClaimIds"][0]
    service.model.results.extend(
        [
            {
                "canAnswer": True,
                "reply": (
                    "贵司已经建成完整的生产级Agent基础设施。"
                    "我做过Agent工作流，可直接参与建设。"
                ),
                "usedClaimIds": [claim_id],
                "usedRequirementIds": [],
                "usedResearchEvidenceIds": [
                    "research_company_direction"
                ],
                "missingFacts": [],
                "reviewReasons": [],
            },
            {
                "canAnswer": True,
                "reply": (
                    "公司官网公开信息强调生产级Agent工作流。"
                    "我使用Python和FastAPI实现过Agent工作流，"
                    "如果由我负责，会结合业务幂等键和事务发件箱完善可靠执行。"
                ),
                "usedClaimIds": [claim_id],
                "usedRequirementIds": [],
                "usedResearchEvidenceIds": [
                    "research_company_direction"
                ],
                "missingFacts": [],
                "reviewReasons": ["已执行企业研究证据审校"],
            },
        ]
    )

    result = service.draft(
        opportunity_id="job_agent",
        message="你为什么适合我们？",
    )

    assert "已经建成" not in result["replyText"]
    assert "公开信息强调" in result["replyText"]
    assert result["researchAuditApplied"] is True
    assert result["requiresUserReview"] is False


def test_professional_reply_audit_preserves_outbox_transaction_semantics(
    tmp_path,
) -> None:
    repository = _repository(tmp_path)
    service = CandidateProfessionalReplyService(
        repository,
        FakeStructuredModel([]),
    )
    context = service.context_builder.build(
        "job_agent",
        session_purpose="practice",
    )
    claim_id = context["validReferences"]["candidateClaimIds"][0]
    service.model.results.extend(
        [
            {
                "canAnswer": True,
                "reply": (
                    "我用事务发件箱确保本地记录与外部请求原子提交，"
                    "结合贵司生产级Agent工作流方向避免重复动作。"
                ),
                "usedClaimIds": [claim_id],
                "usedRequirementIds": ["req_reliability"],
                "usedResearchEvidenceIds": [
                    "research_company_direction"
                ],
                "missingFacts": [],
                "reviewReasons": [],
            },
            {
                "canAnswer": True,
                "reply": (
                    "我使用业务幂等键和事务发件箱记录调用意图，"
                    "避免工作流产生重复外部动作。公司官网公开信息"
                    "强调生产级Agent工作流，这项经验可以直接用于可靠执行设计。"
                ),
                "usedClaimIds": [claim_id],
                "usedRequirementIds": ["req_reliability"],
                "usedResearchEvidenceIds": [
                    "research_company_direction"
                ],
                "missingFacts": [],
                "reviewReasons": ["已执行企业研究证据审校"],
            },
        ]
    )

    result = service.draft(
        opportunity_id="job_agent",
        message="事务发件箱如何保证不重复？",
    )

    assert "外部请求原子提交" not in result["replyText"]
    assert "记录调用意图" in result["replyText"]


def test_professional_reply_rejects_unknown_research_reference(tmp_path) -> None:
    repository = _repository(tmp_path)
    model = FakeStructuredModel(
        [
            {
                "canAnswer": True,
                "reply": "我可以结合贵司场景进一步说明。",
                "usedClaimIds": [],
                "usedRequirementIds": [],
                "usedResearchEvidenceIds": ["research_unknown"],
                "missingFacts": [],
                "reviewReasons": [],
            }
        ]
    )

    with pytest.raises(ValueError, match="research_unknown"):
        CandidateProfessionalReplyService(repository, model).draft(
            opportunity_id="job_agent",
            message="为什么选择我们？",
        )


def test_professional_reply_rewrites_unbound_numeric_detail(tmp_path) -> None:
    repository = _repository(tmp_path)
    service = CandidateProfessionalReplyService(
        repository,
        FakeStructuredModel([]),
    )
    context = service.context_builder.build(
        "job_agent",
        session_purpose="practice",
    )
    claim_id = context["validReferences"]["candidateClaimIds"][0]
    service.model.results.extend(
        [
            {
                "canAnswer": True,
                "reply": "我会把超时固定为95秒，再结合幂等键处理重复动作。",
                "usedClaimIds": [claim_id],
                "usedRequirementIds": ["req_reliability"],
                "usedResearchEvidenceIds": [],
                "missingFacts": [],
                "reviewReasons": [],
            },
            {
                "canAnswer": True,
                "reply": (
                    "我会根据业务基线确定超时策略，并结合业务幂等键和"
                    "事务发件箱避免重复外部动作。"
                ),
                "usedClaimIds": [claim_id],
                "usedRequirementIds": ["req_reliability"],
                "usedResearchEvidenceIds": [],
                "missingFacts": [],
                "reviewReasons": ["已执行本地事实纠偏"],
            },
        ]
    )

    result = service.draft(
        opportunity_id="job_agent",
        message="你如何设置超时并避免重复动作？",
    )

    assert result["groundingApplied"] is True
    assert "95" not in result["replyText"]
    assert len(service.model.calls) == 2


def test_professional_reply_does_not_ground_on_uncited_candidate_claim(
    tmp_path,
) -> None:
    repository = _repository(tmp_path)
    evidence = CandidateEvidenceService(repository)
    extra = evidence.create_draft(
        evidence_type="project",
        title="容器平台项目",
        technical_stack=["Kubernetes"],
        claims=[
            {
                "claimType": "skill",
                "statement": "候选人使用Kubernetes交付过容器平台。",
                "useScopes": ["analysis", "interview"],
            }
        ],
    )
    evidence.confirm(
        extra["record"]["evidence_id"],
        expected_version=extra["record"]["version"],
    )
    service = CandidateProfessionalReplyService(
        repository,
        FakeStructuredModel([]),
    )
    context = service.context_builder.build(
        "job_agent",
        session_purpose="practice",
    )
    reliable_claim_id = next(
        item["claimId"]
        for item in context["candidateFacts"]["claims"]
        if "事务发件箱" in item["statement"]
    )
    service.model.results.extend(
        [
            {
                "canAnswer": True,
                "reply": (
                    "我会用Kubernetes运行工作流，并通过事务发件箱"
                    "避免重复外部动作。"
                ),
                "usedClaimIds": [reliable_claim_id],
                "usedRequirementIds": ["req_reliability"],
                "usedResearchEvidenceIds": [],
                "missingFacts": [],
                "reviewReasons": [],
            },
            {
                "canAnswer": True,
                "reply": "我会通过事务发件箱避免工作流产生重复外部动作。",
                "usedClaimIds": [reliable_claim_id],
                "usedRequirementIds": ["req_reliability"],
                "usedResearchEvidenceIds": [],
                "missingFacts": [],
                "reviewReasons": ["已执行本地事实纠偏"],
            },
        ]
    )

    result = service.draft(
        opportunity_id="job_agent",
        message="你会如何避免重复外部动作？",
    )

    assert "Kubernetes" not in result["replyText"]
    assert result["groundingApplied"] is True
    assert len(service.model.calls) == 2


def test_professional_reply_returns_no_text_when_past_fact_is_missing(
    tmp_path,
) -> None:
    repository = _repository(tmp_path)
    model = FakeStructuredModel(
        [
            {
                "canAnswer": False,
                "reply": "",
                "usedClaimIds": [],
                "usedRequirementIds": [],
                "usedResearchEvidenceIds": [],
                "missingFacts": ["没有Kubernetes生产事故经历"],
                "reviewReasons": ["需候选人补充事实"],
            }
        ]
    )

    result = CandidateProfessionalReplyService(
        repository,
        model,
    ).draft(
        opportunity_id="job_agent",
        message="请说明你亲自处理过的Kubernetes生产事故。",
    )

    assert result["canAnswer"] is False
    assert result["replyText"] == ""
    assert result["requiresUserReview"] is True


def test_professional_reply_waits_for_company_research(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.upsert_opportunity(
        JobOpportunity(
            opportunity_id="job_without_research",
            company_name="待研究公司",
            job_title="Agent工程师",
            jd_text="负责Agent平台建设。",
        )
    )
    model = FakeStructuredModel([])

    result = CandidateProfessionalReplyService(
        repository,
        model,
    ).draft(
        opportunity_id="job_without_research",
        message="请结合我们公司说说你的可靠性方案。",
    )

    assert result["canAnswer"] is False
    assert result["replyText"] == ""
    assert result["missingFacts"] == ["尚无可引用的企业研究证据"]
    assert model.calls == []
