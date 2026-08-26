from __future__ import annotations

import pytest

from desktop_reply_agent.career_interview_reasoner import CareerInterviewReasoner


class FakeStructuredModel:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, object]]] = []
        self.provider = "deepseek"
        self.model = "deepseek-v4-flash"

    def selected_reasoner(self) -> dict[str, str]:
        return {"provider": self.provider, "model": self.model}

    def generate_structured(
        self,
        system_prompt: str,
        payload: dict[str, object],
    ) -> dict[str, object]:
        self.calls.append((system_prompt, payload))
        return {"ok": True}


def test_candidate_adapter_rejects_hidden_rubric() -> None:
    adapter = CareerInterviewReasoner(FakeStructuredModel())
    with pytest.raises(ValueError, match="隐藏评分标准"):
        adapter.generate_candidate_answer(
            context={},
            question={"questionText": "介绍项目", "rubric": {"secret": True}},
            model="deepseek-v4-flash",
        )


def test_adapter_refuses_model_drift() -> None:
    adapter = CareerInterviewReasoner(FakeStructuredModel())
    with pytest.raises(RuntimeError, match="模型与当前配置不一致"):
        adapter.generate_question_set(
            context={},
            request={},
            model="another-model",
        )


def test_adapter_refuses_provider_drift_even_when_model_name_is_unchanged() -> None:
    model = FakeStructuredModel()
    adapter = CareerInterviewReasoner(model)
    model.provider = "zhipu"

    with pytest.raises(RuntimeError, match="供应商或模型已变化"):
        adapter.generate_question_set(
            context={},
            request={},
            model="deepseek-v4-flash",
        )


def test_adapter_refuses_bound_model_drift_even_when_request_uses_new_model() -> None:
    model = FakeStructuredModel()
    adapter = CareerInterviewReasoner(model)
    model.model = "deepseek-new-model"

    with pytest.raises(RuntimeError, match="供应商或模型已变化"):
        adapter.generate_question_set(
            context={},
            request={},
            model="deepseek-new-model",
        )


def test_adapter_preserves_role_specific_projection() -> None:
    model = FakeStructuredModel()
    adapter = CareerInterviewReasoner(model)
    result = adapter.generate_candidate_answer(
        context={"candidateFacts": {"claims": []}},
        question={"questionText": "介绍项目"},
        model="deepseek-v4-flash",
    )
    assert result == {"ok": True}
    assert model.calls[0][1]["question"] == {"questionText": "介绍项目"}


def test_hr_assessment_prompts_keep_hiring_decision_with_humans() -> None:
    model = FakeStructuredModel()
    adapter = CareerInterviewReasoner(model)

    adapter.generate_question_set(
        context={},
        request={"mode": "hr_assessment"},
        model="deepseek-v4-flash",
    )
    adapter.evaluate_answer(
        context={"interviewSessionPolicy": {"mode": "hr_assessment"}},
        question={"questionText": "说明项目证据", "rubric": {"expected": []}},
        answer={"content": "候选人原始回答"},
        model="deepseek-v4-flash",
    )
    adapter.generate_session_report(
        context={"localRequirementCoverage": {"calculatedLocally": True}},
        session={"mode": "hr_assessment"},
        evaluations=[],
        model="deepseek-v4-flash",
    )

    prompts = [prompt for prompt, _payload in model.calls]
    assert "受保护" in prompts[0]
    assert "不得输出录用、淘汰" in prompts[1]
    assert "最终决定必须保留给人工HR" in prompts[2]


def test_grounding_rewrite_receives_audit_and_requires_hypothesis_labels() -> None:
    model = FakeStructuredModel()
    adapter = CareerInterviewReasoner(model)

    adapter.ground_candidate_answer(
        context={"candidateFacts": {"claims": []}},
        question={"questionText": "请介绍生产事故"},
        draft={"answer": "我维护过100节点集群", "usedClaimIds": []},
        audit={
            "evidenceFindings": [
                {
                    "state": "pending_confirmation",
                    "excerpt": "100节点集群",
                }
            ]
        },
        model="deepseek-v4-flash",
    )

    prompt, payload = model.calls[0]
    assert "不得新增任何工具、框架、数字" in prompt
    assert "假设表达" in prompt
    assert "不得一边声称删除，一边在正文保留" in prompt
    assert payload["audit"]["evidenceFindings"][0]["state"] == (
        "pending_confirmation"
    )


def test_candidate_prompt_separates_company_research_from_candidate_facts() -> None:
    model = FakeStructuredModel()
    adapter = CareerInterviewReasoner(model)

    adapter.generate_candidate_answer(
        context={
            "candidateFacts": {"claims": []},
            "jobRequirements": [],
            "researchEvidence": [],
        },
        question={"questionText": "为什么选择我们公司？"},
        model="deepseek-v4-flash",
    )

    prompt, _payload = model.calls[0]
    assert "可以用于理解岗位和企业" in prompt
    assert "不能用于证明“我做过”或“我会”" in prompt
    assert "usedResearchEvidenceIds" in prompt
