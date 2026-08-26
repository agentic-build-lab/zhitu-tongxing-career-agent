from __future__ import annotations

import inspect
from types import SimpleNamespace

import pytest

from desktop_reply_agent.interview_lab_tab import (
    INTERVIEW_DIFFICULTY_LABELS,
    INTERVIEW_MODE_LABELS,
    INTERVIEW_ROUND_LABELS,
    InterviewLabTab,
    format_interview_review,
    format_opportunity_label,
    format_session_label,
    expected_candidate_speaker,
    interview_mode_presentation,
    interview_action_state,
    question_progress_rows,
    session_purpose_for_mode,
)


def _session_snapshot(*, mode: str = "user_practice") -> dict:
    reasoner = {"provider": "deepseek", "model": "deepseek-v4-flash"}
    return {
        "session": {
            "session_id": "interview_session_12345678",
            "mode": mode,
            "round_type": "technical",
            "difficulty": "hard",
            "status": "active",
            "interviewer_reasoner": dict(reasoner),
            "candidate_reasoner": dict(reasoner),
            "evaluator_reasoner": dict(reasoner),
        },
        "freshness": {"current": True, "changedBindings": []},
        "questions": [
            {
                "question_id": "question_1",
                "ordinal": 1,
                "question_type": "项目深挖",
                "question_text": "请解释项目中的关键技术取舍。",
            },
            {
                "question_id": "question_2",
                "ordinal": 2,
                "question_type": "故障处理",
                "question_text": "线上故障时你会如何定位？",
            },
        ],
        "turns": [],
        "evaluations": [],
        "report": None,
    }


def test_label_mappings_cover_supported_user_choices() -> None:
    assert INTERVIEW_MODE_LABELS == {
        "真人练习": "user_practice",
        "企业人才评估": "hr_assessment",
        "AI 示范": "ai_demonstration",
    }
    assert set(INTERVIEW_DIFFICULTY_LABELS.values()) == {
        "introductory",
        "normal",
        "hard",
        "pressure",
    }
    assert "technical" in INTERVIEW_ROUND_LABELS.values()
    assert "pressure" in INTERVIEW_ROUND_LABELS.values()


def test_public_constructor_accepts_repository_and_structured_model() -> None:
    parameters = inspect.signature(InterviewLabTab).parameters
    assert list(parameters) == ["parent", "repository", "model_service"]


class MutableStructuredModel:
    def __init__(self) -> None:
        self.provider = "deepseek"
        self.model = "deepseek-v4-flash"

    def selected_reasoner(self) -> dict[str, str]:
        return {"provider": self.provider, "model": self.model}

    def generate_structured(
        self,
        _system_prompt: str,
        _payload: dict[str, object],
    ) -> dict[str, object]:
        return {"ok": True}


def test_reasoner_is_rebuilt_after_provider_or_model_configuration_switch() -> None:
    model_service = MutableStructuredModel()
    tab = InterviewLabTab.__new__(InterviewLabTab)
    tab.model_service = model_service
    tab._reasoners_by_configuration = {}
    first_selection, first_reasoner = tab._reasoner_for_current_configuration()
    tab.reasoner = first_reasoner
    tab.service = SimpleNamespace(
        reasoners={first_selection["provider"]: first_reasoner}
    )

    model_service.provider = "zhipu"
    provider_selection = tab._bind_current_reasoner()
    provider_reasoner = tab.service.reasoners["zhipu"]
    assert provider_selection == {
        "provider": "zhipu",
        "model": "deepseek-v4-flash",
    }
    assert provider_reasoner is not first_reasoner
    assert provider_reasoner.generate_question_set(
        context={}, request={}, model="deepseek-v4-flash"
    ) == {"ok": True}
    with pytest.raises(RuntimeError, match="供应商或模型已变化"):
        first_reasoner.generate_question_set(
            context={}, request={}, model="deepseek-v4-flash"
        )

    model_service.model = "glm-new-model"
    model_selection = tab._bind_current_reasoner()
    model_reasoner = tab.service.reasoners["zhipu"]
    assert model_selection == {"provider": "zhipu", "model": "glm-new-model"}
    assert model_reasoner is not provider_reasoner
    assert model_reasoner.generate_question_set(
        context={}, request={}, model="glm-new-model"
    ) == {"ok": True}
    with pytest.raises(RuntimeError, match="供应商或模型已变化"):
        provider_reasoner.generate_question_set(
            context={}, request={}, model="deepseek-v4-flash"
        )


def test_existing_session_rebinds_cached_reasoner_after_original_config_is_restored() -> None:
    model_service = MutableStructuredModel()
    tab = InterviewLabTab.__new__(InterviewLabTab)
    tab.model_service = model_service
    tab._reasoners_by_configuration = {}
    first_selection, first_reasoner = tab._reasoner_for_current_configuration()
    tab.reasoner = first_reasoner
    tab.service = SimpleNamespace(
        reasoners={first_selection["provider"]: first_reasoner}
    )
    tab.current_snapshot = _session_snapshot()

    model_service.model = "deepseek-new-model"
    tab._bind_current_reasoner()
    assert tab.service.reasoners["deepseek"] is not first_reasoner

    tab._bind_current_session_reasoners()
    assert tab.service.reasoners["deepseek"] is first_reasoner
    with pytest.raises(RuntimeError, match="供应商或模型已变化"):
        tab.service.reasoners["deepseek"].generate_question_set(
            context={}, request={}, model="deepseek-v4-flash"
        )

    model_service.model = "deepseek-v4-flash"
    tab._bind_current_session_reasoners()
    assert tab.service.reasoners["deepseek"].generate_question_set(
        context={}, request={}, model="deepseek-v4-flash"
    ) == {"ok": True}


def test_opportunity_and_session_labels_are_explicit_and_unique_ready() -> None:
    opportunity = SimpleNamespace(
        opportunity_id="opportunity_abcdefgh",
        title="AI Agent 工程师",
        company="示例科技",
        city="北京",
    )
    assert format_opportunity_label(opportunity) == (
        "AI Agent 工程师｜示例科技｜北京（abcdefgh）"
    )
    session = _session_snapshot()["session"]
    assert format_session_label(session) == (
        "真人练习｜技术面试｜困难｜进行中（12345678）"
    )


def test_opportunity_label_accepts_career_job_field_names() -> None:
    opportunity = SimpleNamespace(
        opportunity_id="opportunity_12345678",
        job_title="自动化工程师",
        company_name="示例机器人",
        city="上海",
    )
    assert format_opportunity_label(opportunity) == (
        "自动化工程师｜示例机器人｜上海（12345678）"
    )


def test_current_user_practice_enables_answer_then_score_then_complete() -> None:
    snapshot = _session_snapshot()
    initial = interview_action_state(snapshot)
    assert initial["submit_answer"] is True
    assert initial["evaluate_answer"] is False
    assert initial["complete_session"] is False
    assert initial["pause_session"] is True
    assert initial["resume_session"] is False

    snapshot["turns"] = [
        {
            "turn_id": "turn_1",
            "question_id": "question_1",
            "speaker": "user_candidate",
            "content": "先说明约束，再比较方案。",
        },
        {
            "turn_id": "turn_2",
            "question_id": "question_2",
            "speaker": "user_candidate",
            "content": "先控制影响面，再按证据链定位。",
        },
    ]
    awaiting_scores = interview_action_state(snapshot)
    assert awaiting_scores["submit_answer"] is False
    assert awaiting_scores["evaluate_answer"] is True

    snapshot["evaluations"] = [
        {"answer_turn_id": "turn_1", "total_score": 78},
        {"answer_turn_id": "turn_2", "total_score": 82},
    ]
    ready = interview_action_state(snapshot)
    assert ready["evaluate_answer"] is False
    assert ready["complete_session"] is True


def test_ai_demo_mode_never_enables_manual_answer() -> None:
    snapshot = _session_snapshot(mode="ai_demonstration")
    state = interview_action_state(snapshot)
    assert state["run_ai_demo"] is True
    assert state["submit_answer"] is False


def test_hr_assessment_uses_real_candidate_role_and_actual_interview_context() -> None:
    snapshot = _session_snapshot(mode="hr_assessment")
    state = interview_action_state(snapshot)

    assert expected_candidate_speaker("hr_assessment") == "user_candidate"
    assert session_purpose_for_mode("hr_assessment") == "actual_interview"
    assert state["submit_answer"] is True
    assert state["run_ai_demo"] is False
    presentation = interview_mode_presentation("hr_assessment")
    assert presentation["answer_title"] == "真人候选人回答"
    assert "必须由人决定" in presentation["role_hint"]


def test_hr_progress_ignores_ai_candidate_turn_for_same_question() -> None:
    snapshot = _session_snapshot(mode="hr_assessment")
    snapshot["turns"] = [
        {
            "turn_id": "ai_turn",
            "question_id": "question_1",
            "speaker": "ai_candidate",
            "content": "这不是候选人的真人回答。",
        }
    ]

    rows = question_progress_rows(snapshot)

    assert rows[0]["state"] == "待回答"


def test_hr_review_shows_requirement_coverage_and_human_decision_guard() -> None:
    snapshot = _session_snapshot(mode="hr_assessment")
    snapshot["requirementCoverage"] = {
        "totalRequirements": 2,
        "addressedRequirements": 1,
        "coverageRate": 50,
        "requiredRequirements": 2,
        "requiredAddressedRequirements": 1,
        "requiredCoverageRate": 50,
        "items": [
            {
                "canonicalName": "Python",
                "coverageState": "covered",
                "evidenceGaps": [],
            },
            {
                "canonicalName": "系统设计",
                "coverageState": "not_tested",
                "evidenceGaps": ["尚未提问"],
            },
        ],
    }
    snapshot["report"] = {
        "average_score": 76,
        "summary": "已获得部分岗位相关证据。",
        "dimension_averages": {
            "relevance": 80,
            "structure": 75,
            "technical_accuracy": 78,
            "evidence_quality": 65,
            "clarity": 80,
            "honesty": 90,
        },
        "evidence_gaps": ["缺少生产规模证据"],
        "pending_verification": ["项目角色待核验"],
        "suggested_next_checks": ["安排现场编程"],
        "compliance_warnings": ["必须人工决策"],
        "human_decision_required": True,
    }

    review = format_interview_review(snapshot)

    assert "岗位要求覆盖" in review
    assert "系统设计：未考察" in review
    assert "HR候选人辅助评估报告" in review
    assert "必须由HR人工复核" in review
    assert "录用或淘汰必须由人决定" not in review  # model text is never trusted
    assert "最终决定必须由授权招聘人员作出" in review


def test_paused_session_enables_only_resume_action() -> None:
    snapshot = _session_snapshot()
    snapshot["session"]["status"] = "paused"

    state = interview_action_state(snapshot)

    assert state["resume_session"] is True
    assert all(
        state[key] is False
        for key in (
            "generate_questions",
            "submit_answer",
            "evaluate_answer",
            "run_ai_demo",
            "complete_session",
            "pause_session",
        )
    )
    assert "恢复" in state["reason"]


def test_pause_and_resume_ui_actions_rebind_and_call_existing_service_paths() -> None:
    tab = InterviewLabTab.__new__(InterviewLabTab)
    tab.current_session_id = "session_a"
    tab.current_snapshot = _session_snapshot()
    tab._busy = False
    events: list[str] = []
    messages: list[str] = []
    tab._bind_current_session_reasoners = lambda: events.append("bind")
    tab.service = SimpleNamespace(
        pause_session=lambda session_id: events.append(f"pause:{session_id}"),
        resume_session=lambda session_id: events.append(f"resume:{session_id}"),
    )
    tab.operation_variable = SimpleNamespace(set=messages.append)
    tab._refresh_session_list = lambda *, preferred_session_id="": events.append(
        f"refresh:{preferred_session_id}"
    )

    tab.pause_session()
    tab.resume_session()

    assert events == [
        "bind",
        "pause:session_a",
        "refresh:session_a",
        "bind",
        "resume:session_a",
        "refresh:session_a",
    ]
    assert messages == ["面试会话已暂停", "面试会话已恢复，可以继续"]


def test_stale_context_explicitly_disables_every_continuation_action() -> None:
    snapshot = _session_snapshot()
    snapshot["freshness"] = {
        "current": False,
        "changedBindings": [
            "requirements_fingerprint",
            "interview_evidence_fingerprint",
        ],
    }
    state = interview_action_state(snapshot)
    assert all(
        state[key] is False
        for key in (
            "generate_questions",
            "submit_answer",
            "evaluate_answer",
            "run_ai_demo",
            "complete_session",
            "pause_session",
            "resume_session",
        )
    )
    assert "岗位要求" in state["reason"]
    assert "候选人事实" in state["reason"]
    assert "新建会话" in state["reason"]


def test_progress_and_review_show_scores_without_hidden_rubric() -> None:
    snapshot = _session_snapshot()
    snapshot["questions"][0]["rubric"] = {"expectedPoints": ["内部标准"]}
    snapshot["turns"] = [
        {
            "turn_id": "turn_1",
            "question_id": "question_1",
            "speaker": "user_candidate",
            "content": "我先核对目标与约束，再做技术取舍。",
        }
    ]
    snapshot["evaluations"] = [
        {
            "answer_turn_id": "turn_1",
            "total_score": 81,
            "dimension_scores": {
                "relevance": 85,
                "structure": 80,
                "technical_accuracy": 82,
                "evidence_quality": 76,
                "clarity": 84,
                "honesty": 90,
            },
            "weaknesses": ["量化证据不足"],
            "improved_answer": "补充可核验的结果与边界。",
        }
    ]
    rows = question_progress_rows(snapshot)
    assert rows[0]["state"] == "已评分"
    assert rows[0]["score"] == "81"
    assert rows[1]["state"] == "待回答"

    review = format_interview_review(snapshot)
    assert "本题总分：81 / 100" in review
    assert "量化证据不足" in review
    assert "补充可核验的结果与边界" in review
    assert "内部标准" not in review
    assert "rubric" not in review
