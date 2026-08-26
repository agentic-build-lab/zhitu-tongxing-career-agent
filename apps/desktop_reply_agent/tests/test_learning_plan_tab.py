from __future__ import annotations

import inspect
from types import SimpleNamespace

import pytest

from desktop_reply_agent.learning_plan_tab import (
    ALL_OPPORTUNITIES_LABEL,
    LearningPlanTab,
    build_learning_scope_choices,
    format_learning_gap_detail,
    format_learning_opportunity_label,
    format_learning_plan_label,
    format_learning_task_detail,
    learning_gap_rows,
    learning_plan_action_state,
    validate_learning_plan_inputs,
)


def _snapshot(*, status: str = "draft", current: bool = True) -> dict:
    return {
        "plan": {
            "plan_id": "learning_plan_12345678",
            "profile_id": "primary",
            "opportunity_id": "job_a",
            "source_session_ids": ["user_practice_session"],
            "status": status,
            "revision": 3,
            "duration_days": 14,
            "weekly_minutes": 300,
        },
        "freshness": {
            "current": current,
            "state": "current" if current else "stale",
        },
        "gaps": [
            {
                "gap_id": "gap_docker",
                "canonical_name": "Docker",
                "gap_type": "skill",
                "coverage_state": "missing_claim",
                "priority_score": 92,
                "learnability": "quick",
                "interview_deficit_score": None,
                "requirement_refs": ["requirement_docker"],
                "evaluation_refs": [],
                "candidate_claim_refs": [],
            },
            {
                "gap_id": "gap_experience",
                "canonical_name": "2年经验",
                "gap_type": "constraint",
                "coverage_state": "constraint",
                "priority_score": 100,
                "learnability": "constraint",
                "interview_deficit_score": None,
                "requirement_refs": ["requirement_experience"],
                "evaluation_refs": [],
                "candidate_claim_refs": [],
            },
        ],
        "tasks": [
            {
                "task_id": "task_codex",
                "gap_id": "gap_docker",
                "task_type": "review",
                "status": "draft" if status == "draft" else "active",
                "title": "复盘Docker隔离",
                "objective": "形成可核验的复盘结果。",
                "steps": ["复盘概念", "完成练习"],
                "success_criteria": ["用户检查结果"],
                "estimated_minutes": 45,
                "revision": 2,
                "created_by": "codex",
            }
        ],
        "attempts": [],
    }


def test_constructor_contract_is_repository_only() -> None:
    assert list(inspect.signature(LearningPlanTab).parameters) == [
        "parent",
        "repository",
    ]


def test_scope_choices_offer_all_jobs_and_collision_resistant_local_labels() -> None:
    jobs = [
        SimpleNamespace(
            opportunity_id="opportunity_abcdefgh",
            company_name="甲公司",
            job_title="Agent工程师",
            city="北京",
        ),
        SimpleNamespace(
            opportunity_id="opportunity_12345678",
            company_name="乙公司",
            job_title="自动化工程师",
            city="上海",
        ),
    ]
    choices = build_learning_scope_choices(jobs)

    assert choices[ALL_OPPORTUNITIES_LABEL] == ""
    assert choices["方向：自动化与控制（1个岗位）"] == (
        "direction:automation_control"
    )
    assert choices["方向：AI应用与软件工程（1个岗位）"] == (
        "direction:ai_software"
    )
    assert len(choices) == 5
    assert format_learning_opportunity_label(jobs[0]) == (
        "甲公司｜Agent工程师｜北京（abcdefgh）"
    )
    assert choices["乙公司｜自动化工程师｜上海（12345678）"] == (
        "opportunity_12345678"
    )


def test_plan_inputs_and_plan_label_are_fully_chinese() -> None:
    assert validate_learning_plan_inputs("600", "21") == (600, 21)
    with pytest.raises(ValueError, match="整数"):
        validate_learning_plan_inputs("每天一小时", "14")
    with pytest.raises(ValueError, match="30到10080"):
        validate_learning_plan_inputs("20", "14")
    with pytest.raises(ValueError, match="1到365"):
        validate_learning_plan_inputs("300", "0")

    assert format_learning_plan_label(
        _snapshot()["plan"],
        {"job_a": "甲公司｜Agent工程师"},
    ) == "甲公司｜Agent工程师｜草稿｜14天（12345678）"


def test_action_state_enforces_freshness_and_user_owned_gates() -> None:
    draft = _snapshot()
    assert learning_plan_action_state(draft, "task_codex") == {
        "activate_plan": True,
        "complete_task": False,
        "complete_plan": False,
        "reason": "确定性草稿可由用户激活；Codex任务仍只是草稿",
    }

    active = _snapshot(status="active")
    active_state = learning_plan_action_state(active, "task_codex")
    assert active_state["activate_plan"] is False
    assert active_state["complete_task"] is True
    assert active_state["complete_plan"] is False
    assert "用户确认" in active_state["reason"]

    active["tasks"][0]["status"] = "completed"
    finished_tasks = learning_plan_action_state(active, "task_codex")
    assert finished_tasks["complete_task"] is False
    assert finished_tasks["complete_plan"] is True

    stale = learning_plan_action_state(_snapshot(status="active", current=False))
    assert stale["activate_plan"] is False
    assert stale["complete_task"] is False
    assert stale["complete_plan"] is False
    assert "重新生成" in stale["reason"]


def test_gap_rows_keep_unknown_out_of_zero_and_separate_constraints() -> None:
    snapshot = _snapshot()
    rows = learning_gap_rows(snapshot)

    assert len(rows["learnable"]) == 1
    assert len(rows["constraints"]) == 1
    assert rows["learnable"][0]["interview_deficit"] == "未知（不按0分）"
    assert rows["learnable"][0]["coverage"] == "缺少已确认能力证据"
    assert rows["learnable"][0]["learnability"] == "可短期补齐"
    assert rows["constraints"][0]["learnability"] == "不可短期学习"

    constraint_detail = format_learning_gap_detail(snapshot, "gap_experience")
    assert "硬约束（不可短期学习）" in constraint_detail
    assert "不会生成学习任务" in constraint_detail
    assert "requirement_experience" in constraint_detail


def test_task_detail_shows_steps_acceptance_sources_and_codex_boundary() -> None:
    detail = format_learning_task_detail(_snapshot(), "task_codex")

    assert "Codex任务草稿" in detail
    assert "Codex只能生成草稿" in detail
    assert "1. 复盘概念" in detail
    assert "- 用户检查结果" in detail
    assert "requirement_docker" in detail
    assert "AI示范面试不计入用户能力" in detail
    assert "待用户确认" in detail


class RecordingLearningService:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []

    def create_plan(self, **kwargs):  # type: ignore[no-untyped-def]
        self.calls.append(("create", kwargs))
        return _snapshot()

    def activate_plan(self, plan_id, **kwargs):  # type: ignore[no-untyped-def]
        self.calls.append(("activate", {"plan_id": plan_id, **kwargs}))

    def complete_task(self, task_id, **kwargs):  # type: ignore[no-untyped-def]
        self.calls.append(("complete_task", {"task_id": task_id, **kwargs}))

    def complete_plan(self, plan_id, **kwargs):  # type: ignore[no-untyped-def]
        self.calls.append(("complete_plan", {"plan_id": plan_id, **kwargs}))


def test_every_ui_mutation_fixes_actor_to_user(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    service = RecordingLearningService()
    tab = LearningPlanTab.__new__(LearningPlanTab)
    tab.service = service
    tab.frame = object()
    tab.current_plan_id = ""
    tab.current_snapshot = _snapshot()
    tab.weekly_minutes_variable = SimpleNamespace(get=lambda: "450")
    tab.duration_days_variable = SimpleNamespace(get=lambda: "14")
    tab._selected_opportunity_id = lambda: "job_a"
    tab._selected_task_id = lambda: "task_codex"
    tab.operation_variable = SimpleNamespace(set=lambda _value: None)
    tab.refresh = lambda: None
    tab._load_current_plan = lambda: None
    monkeypatch.setattr(
        "desktop_reply_agent.learning_plan_tab.messagebox.askyesno",
        lambda *_args, **_kwargs: True,
    )

    tab.create_plan()
    tab.activate_plan()
    tab.confirm_task_complete()
    active_snapshot = _snapshot(status="active")
    active_snapshot["tasks"][0]["status"] = "completed"
    tab.current_snapshot = active_snapshot
    tab.confirm_plan_complete()

    assert service.calls == [
        (
            "create",
            {
                "profile_id": "primary",
                "opportunity_id": "job_a",
                "weekly_minutes": 450,
                "duration_days": 14,
                "created_by": "user",
            },
        ),
        (
            "activate",
            {"plan_id": "learning_plan_12345678", "expected_revision": 3, "actor": "user"},
        ),
        (
            "complete_task",
            {"task_id": "task_codex", "expected_revision": 2, "actor": "user"},
        ),
        (
            "complete_plan",
            {"plan_id": "learning_plan_12345678", "expected_revision": 3, "actor": "user"},
        ),
    ]
