from __future__ import annotations

import threading
import tkinter as tk
from tkinter import messagebox, ttk
from tkinter.scrolledtext import ScrolledText
from queue import Empty, Queue
from typing import Any, Callable, Mapping

from .career_interview_reasoner import CareerInterviewReasoner, StructuredCareerModel
from .career_store import CareerRepository
from .interview_lab import InterviewLabService


INTERVIEW_MODE_LABELS: dict[str, str] = {
    "真人练习": "user_practice",
    "企业人才评估": "hr_assessment",
    "AI 示范": "ai_demonstration",
}
INTERVIEW_ROUND_LABELS: dict[str, str] = {
    "综合面试": "comprehensive",
    "HR 初筛": "hr_screen",
    "技术面试": "technical",
    "项目深挖": "project_deep_dive",
    "主管面试": "manager",
    "压力面试": "pressure",
    "终轮面试": "final",
    "笔试演练": "written_test",
}
INTERVIEW_DIFFICULTY_LABELS: dict[str, str] = {
    "入门": "introductory",
    "标准": "normal",
    "困难": "hard",
    "压力测试": "pressure",
}

_MODE_NAMES = {value: key for key, value in INTERVIEW_MODE_LABELS.items()}
_ROUND_NAMES = {value: key for key, value in INTERVIEW_ROUND_LABELS.items()}
_DIFFICULTY_NAMES = {
    value: key for key, value in INTERVIEW_DIFFICULTY_LABELS.items()
}
_SESSION_STATUS_NAMES = {
    "draft": "待出题",
    "active": "进行中",
    "paused": "已暂停",
    "completed": "已完成",
    "cancelled": "已取消",
}
_SCORE_DIMENSION_NAMES = {
    "relevance": "岗位相关性",
    "structure": "表达结构",
    "technical_accuracy": "技术准确性",
    "evidence_quality": "事实证据",
    "clarity": "清晰度",
    "honesty": "诚实边界",
}
_CHANGED_BINDING_NAMES = {
    "interview_evidence_fingerprint": "候选人事实",
    "opportunity_source_fingerprint": "岗位原始信息",
    "requirements_fingerprint": "岗位要求",
    "research_evidence_fingerprint": "公司研究",
    "assessment_fingerprint": "岗位评估",
    "stage_baseline": "求职阶段",
    "contract_version": "上下文协议",
}

_COVERAGE_STATE_NAMES = {
    "covered": "已覆盖",
    "partial": "部分覆盖",
    "unverified": "已考察、待核验",
    "not_tested": "未考察",
}


def expected_candidate_speaker(mode: str) -> str:
    if mode in {"user_practice", "hr_assessment"}:
        return "user_candidate"
    if mode == "ai_demonstration":
        return "ai_candidate"
    raise ValueError("面试会话模式无效")


def session_purpose_for_mode(mode: str) -> str:
    return "actual_interview" if mode == "hr_assessment" else "practice"


def interview_mode_presentation(mode: str) -> dict[str, str]:
    if mode == "hr_assessment":
        return {
            "role_hint": (
                "当前角色：HR或面试组织者。AI生成岗位问题并评估真人候选人的回答；"
                "请据实录入，录用或淘汰必须由人决定。"
            ),
            "answer_title": "真人候选人回答",
            "submit_text": "保存候选人回答",
            "evaluate_text": "生成候选人评估",
            "complete_text": "完成并生成HR评估报告",
        }
    if mode == "ai_demonstration":
        return {
            "role_hint": "当前角色：观察者。AI面试官与AI候选人基于已确认事实自动对演。",
            "answer_title": "AI示范模式（无需手动回答）",
            "submit_text": "提交当前回答",
            "evaluate_text": "评分当前回答",
            "complete_text": "完成并生成复盘",
        }
    return {
        "role_hint": "当前角色：求职者。AI担任面试官和评估员；请只使用真实经历作答。",
        "answer_title": "求职者练习回答",
        "submit_text": "提交当前回答",
        "evaluate_text": "评分当前回答",
        "complete_text": "完成并生成复盘",
    }


def _value(source: object, name: str, default: object = "") -> object:
    if isinstance(source, Mapping):
        return source.get(name, default)
    return getattr(source, name, default)


def format_opportunity_label(opportunity: object) -> str:
    """Return a readable and collision-resistant label for a job selector."""

    title = str(
        _value(
            opportunity,
            "job_title",
            _value(opportunity, "title", "未命名岗位"),
        )
    ).strip() or "未命名岗位"
    company = str(
        _value(
            opportunity,
            "company_name",
            _value(opportunity, "company", "未知公司"),
        )
    ).strip() or "未知公司"
    city = str(_value(opportunity, "city", "城市待确认")).strip() or "城市待确认"
    opportunity_id = str(_value(opportunity, "opportunity_id", "")).strip()
    suffix = opportunity_id[-8:] if opportunity_id else "无编号"
    return f"{title}｜{company}｜{city}（{suffix}）"


def format_session_label(session: Mapping[str, Any]) -> str:
    mode = _MODE_NAMES.get(str(session.get("mode", "")), "未知模式")
    round_name = _ROUND_NAMES.get(str(session.get("round_type", "")), "未知轮次")
    difficulty = _DIFFICULTY_NAMES.get(
        str(session.get("difficulty", "")), "未知难度"
    )
    status = _SESSION_STATUS_NAMES.get(
        str(session.get("status", "")), "未知状态"
    )
    session_id = str(session.get("session_id", ""))
    return f"{mode}｜{round_name}｜{difficulty}｜{status}（{session_id[-8:]}）"


def interview_action_state(snapshot: Mapping[str, Any] | None) -> dict[str, Any]:
    """Derive every mutating action from one immutable UI snapshot.

    The UI and tests use this function as a single safety gate.  In particular,
    a stale context disables all continuation actions even when answers already
    exist in the session.
    """

    disabled = {
        "generate_questions": False,
        "submit_answer": False,
        "evaluate_answer": False,
        "run_ai_demo": False,
        "complete_session": False,
        "pause_session": False,
        "resume_session": False,
        "phase": "locked",
        "tone": "locked",
        "reason": "请先选择或创建面试会话",
    }
    if not snapshot:
        return disabled

    session = snapshot.get("session", {})
    freshness = snapshot.get("freshness", {})
    if not isinstance(session, Mapping) or not isinstance(freshness, Mapping):
        return disabled
    if not bool(freshness.get("current", False)):
        changed = freshness.get("changedBindings", [])
        labels = [
            _CHANGED_BINDING_NAMES.get(str(item), str(item))
            for item in changed
            if str(item).strip()
        ]
        detail = "、".join(labels) if labels else "会话依据"
        return {**disabled, "reason": f"{detail}已经变化，请基于最新资料新建会话"}

    status = str(session.get("status", ""))
    if status in {"completed", "cancelled"}:
        return {
            **disabled,
            "phase": "completed",
            "tone": "completed",
            "reason": "会话已结束，只能查看复盘",
        }
    if status == "paused":
        return {
            **disabled,
            "resume_session": True,
            "phase": "paused",
            "tone": "warning",
            "reason": "会话已暂停，可以恢复后继续",
        }

    questions = [
        item for item in snapshot.get("questions", []) if isinstance(item, Mapping)
    ]
    turns = [item for item in snapshot.get("turns", []) if isinstance(item, Mapping)]
    evaluations = [
        item for item in snapshot.get("evaluations", []) if isinstance(item, Mapping)
    ]
    mode = str(session.get("mode", ""))
    required_speaker = expected_candidate_speaker(mode)
    answers = [turn for turn in turns if turn.get("speaker") == required_speaker]
    evaluated_turn_ids = {
        str(item.get("answer_turn_id", "")) for item in evaluations
    }
    unanswered_question_ids = {
        str(question.get("question_id", ""))
        for question in questions
        if not any(
            str(turn.get("question_id", ""))
            == str(question.get("question_id", ""))
            for turn in answers
        )
    }
    unevaluated_answers = [
        turn
        for turn in answers
        if str(turn.get("turn_id", "")) not in evaluated_turn_ids
    ]
    all_evaluated = bool(questions) and not unanswered_question_ids and not unevaluated_answers

    if not questions:
        phase = "needs_questions"
    elif unanswered_question_ids:
        phase = "awaiting_candidate_answer"
    elif unevaluated_answers:
        phase = "awaiting_evaluation"
    else:
        phase = "ready_for_report"
    return {
        "generate_questions": not questions,
        "submit_answer": bool(questions)
        and mode in {"user_practice", "hr_assessment"}
        and bool(unanswered_question_ids),
        "evaluate_answer": bool(unevaluated_answers),
        "run_ai_demo": bool(questions) is False and mode == "ai_demonstration"
        or (
            mode == "ai_demonstration"
            and (bool(unanswered_question_ids) or bool(unevaluated_answers))
        ),
        "complete_session": all_evaluated,
        "pause_session": status == "active",
        "resume_session": False,
        "phase": phase,
        "tone": "ready",
        "reason": "上下文有效，可以继续",
    }


def question_progress_rows(snapshot: Mapping[str, Any]) -> list[dict[str, str]]:
    questions = [
        item for item in snapshot.get("questions", []) if isinstance(item, Mapping)
    ]
    turns = [item for item in snapshot.get("turns", []) if isinstance(item, Mapping)]
    evaluations = [
        item for item in snapshot.get("evaluations", []) if isinstance(item, Mapping)
    ]
    evaluations_by_turn = {
        str(item.get("answer_turn_id", "")): item for item in evaluations
    }
    session = snapshot.get("session", {})
    mode = str(session.get("mode", "")) if isinstance(session, Mapping) else ""
    required_speaker = expected_candidate_speaker(mode)
    rows: list[dict[str, str]] = []
    for question in sorted(questions, key=lambda item: int(item.get("ordinal", 0))):
        question_id = str(question.get("question_id", ""))
        answer = next(
            (
                turn
                for turn in reversed(turns)
                if str(turn.get("question_id", "")) == question_id
                and turn.get("speaker") == required_speaker
            ),
            None,
        )
        evaluation = (
            evaluations_by_turn.get(str(answer.get("turn_id", ""))) if answer else None
        )
        if evaluation:
            state = "已评分"
            score = str(evaluation.get("total_score", "—"))
        elif answer:
            state = "待评分"
            score = "—"
        else:
            state = "待回答"
            score = "—"
        rows.append(
            {
                "question_id": question_id,
                "ordinal": str(question.get("ordinal", "")),
                "question_type": str(question.get("question_type", "")),
                "state": state,
                "score": score,
            }
        )
    return rows


def format_interview_review(snapshot: Mapping[str, Any] | None) -> str:
    if not snapshot:
        return "请选择或创建面试会话。"
    session = snapshot.get("session", {})
    freshness = snapshot.get("freshness", {})
    questions = [
        item for item in snapshot.get("questions", []) if isinstance(item, Mapping)
    ]
    turns = [item for item in snapshot.get("turns", []) if isinstance(item, Mapping)]
    evaluations = [
        item for item in snapshot.get("evaluations", []) if isinstance(item, Mapping)
    ]
    mode = str(session.get("mode", "")) if isinstance(session, Mapping) else ""
    required_speaker = expected_candidate_speaker(mode)
    lines = [
        "面试会话概览",
        f"模式：{_MODE_NAMES.get(str(session.get('mode', '')), '未知')}",
        f"轮次：{_ROUND_NAMES.get(str(session.get('round_type', '')), '未知')}",
        f"难度：{_DIFFICULTY_NAMES.get(str(session.get('difficulty', '')), '未知')}",
        f"状态：{_SESSION_STATUS_NAMES.get(str(session.get('status', '')), '未知')}",
        f"上下文：{'有效' if freshness.get('current') else '已过期'}",
        "",
    ]
    if mode == "hr_assessment":
        lines.extend(
            [
                "人工决策提示",
                "本报告仅提供岗位相关的证据化辅助分析，不代表录用或淘汰决定；最终决定必须由授权招聘人员作出。",
                "",
            ]
        )

    coverage = snapshot.get("requirementCoverage", {})
    report = snapshot.get("report")
    if (not isinstance(coverage, Mapping) or not coverage) and isinstance(report, Mapping):
        coverage = report.get("requirement_coverage", {})
    if isinstance(coverage, Mapping) and coverage.get("totalRequirements"):
        lines.extend(
            [
                "岗位要求覆盖",
                (
                    f"全部要求：{coverage.get('addressedRequirements', 0)} / "
                    f"{coverage.get('totalRequirements', 0)}（{coverage.get('coverageRate', 0)}%）；"
                    f"必需项：{coverage.get('requiredAddressedRequirements', 0)} / "
                    f"{coverage.get('requiredRequirements', 0)}"
                    f"（{coverage.get('requiredCoverageRate', 0)}%）"
                ),
            ]
        )
        coverage_items = coverage.get("items", [])
        if isinstance(coverage_items, list):
            for item in coverage_items:
                if not isinstance(item, Mapping):
                    continue
                state = _COVERAGE_STATE_NAMES.get(
                    str(item.get("coverageState", "")),
                    "未知",
                )
                label = str(
                    item.get("canonicalName") or item.get("requirementText") or "未命名要求"
                ).strip()
                lines.append(f"- {label}：{state}")
                gaps = [
                    str(value).strip()
                    for value in item.get("evidenceGaps", [])
                    if str(value).strip()
                ]
                if gaps:
                    lines.append("  证据缺口：" + "；".join(gaps))
        lines.append("")
    evaluations_by_answer = {
        str(item.get("answer_turn_id", "")): item for item in evaluations
    }
    for question in sorted(questions, key=lambda item: int(item.get("ordinal", 0))):
        question_id = str(question.get("question_id", ""))
        lines.append(
            f"第 {question.get('ordinal', '?')} 题｜{question.get('question_type', '综合')}"
        )
        lines.append(str(question.get("question_text", "")).strip())
        answer = next(
            (
                turn
                for turn in reversed(turns)
                if str(turn.get("question_id", "")) == question_id
                and turn.get("speaker") == required_speaker
            ),
            None,
        )
        if answer:
            if answer.get("speaker") == "ai_candidate":
                speaker = "AI 示范回答"
            elif mode == "hr_assessment":
                speaker = "候选人原始回答"
            else:
                speaker = "你的回答"
            lines.extend([f"{speaker}：", str(answer.get("content", "")).strip()])
            evaluation = evaluations_by_answer.get(str(answer.get("turn_id", "")))
            if evaluation:
                lines.append(f"本题总分：{evaluation.get('total_score', '—')} / 100")
                scores = evaluation.get("dimension_scores", {})
                if isinstance(scores, Mapping):
                    lines.append(
                        "六维评分："
                        + "；".join(
                            f"{_SCORE_DIMENSION_NAMES.get(str(name), str(name))} {value}"
                            for name, value in scores.items()
                        )
                    )
                weaknesses = [
                    str(item).strip()
                    for item in evaluation.get("weaknesses", [])
                    if str(item).strip()
                ]
                if weaknesses:
                    lines.append("主要问题：" + "；".join(weaknesses))
                strengths = [
                    str(item).strip()
                    for item in evaluation.get("strengths", [])
                    if str(item).strip()
                ]
                if strengths:
                    lines.append("有效信号：" + "；".join(strengths))
                missing_points = [
                    str(item).strip()
                    for item in evaluation.get("missing_points", [])
                    if str(item).strip()
                ]
                if missing_points:
                    lines.append("遗漏或证据缺口：" + "；".join(missing_points))
                findings = [
                    item
                    for item in evaluation.get("evidence_findings", [])
                    if isinstance(item, Mapping)
                ]
                if findings:
                    finding_names = {
                        "supported": "已支持",
                        "pending_confirmation": "待确认",
                        "conflicts": "有冲突",
                    }
                    lines.append("事实核对：")
                    for finding in findings:
                        excerpt = str(finding.get("excerpt", "")).strip() or "未提供摘录"
                        note = str(finding.get("note", "")).strip()
                        state = finding_names.get(str(finding.get("state", "")), "未知")
                        lines.append(
                            f"- {state}｜{excerpt}" + (f"｜{note}" if note else "")
                        )
                pending_claims = [
                    str(item).strip()
                    for item in evaluation.get("pending_confirmation_claims", [])
                    if str(item).strip()
                ]
                if pending_claims:
                    lines.append("待核验陈述：" + "；".join(pending_claims))
                improved = str(evaluation.get("improved_answer", "")).strip()
                if improved and mode != "hr_assessment":
                    lines.extend(["改进示例：", improved])
                coaching = [
                    str(item).strip()
                    for item in evaluation.get("coaching_actions", [])
                    if str(item).strip()
                ]
                if coaching and mode != "hr_assessment":
                    lines.append("训练动作：" + "；".join(coaching))
                follow_up = str(evaluation.get("follow_up_question", "")).strip()
                if follow_up:
                    lines.append("建议追问：" + follow_up)
            else:
                lines.append("评分：尚未生成")
        else:
            lines.append("回答：尚未提交")
        lines.append("")

    if isinstance(report, Mapping):
        report_title = "HR候选人辅助评估报告" if mode == "hr_assessment" else "最终复盘"
        lines.extend(
            [
                report_title,
                f"平均分：{report.get('average_score', '—')} / 100",
                str(report.get("summary", "")).strip(),
            ]
        )
        dimension_averages = report.get("dimension_averages", {})
        if isinstance(dimension_averages, Mapping):
            lines.append(
                "六维均分："
                + "；".join(
                    f"{_SCORE_DIMENSION_NAMES.get(str(name), str(name))} {value}"
                    for name, value in dimension_averages.items()
                )
            )
        recurring = [
            str(item).strip()
            for item in report.get("recurring_issues", [])
            if str(item).strip()
        ]
        if recurring:
            lines.append("重复出现的问题：" + "；".join(recurring))
        if mode == "hr_assessment":
            for field_name, label in (
                ("evidence_gaps", "证据缺口"),
                ("contradictions", "事实冲突"),
                ("pending_verification", "待核验事项"),
                ("suggested_next_checks", "建议后续核验"),
                ("compliance_warnings", "合规提示"),
            ):
                values = [
                    str(item).strip()
                    for item in report.get(field_name, [])
                    if str(item).strip()
                ]
                if values:
                    lines.append(f"{label}：")
                    lines.extend(f"- {item}" for item in values)
            if report.get("human_decision_required"):
                lines.append("决策状态：必须由HR人工复核；系统未生成自动录用或淘汰决定。")
        plan = [
            str(item).strip()
            for item in report.get("preparation_plan", [])
            if str(item).strip()
        ]
        if plan:
            lines.append("下一步准备：")
            lines.extend(f"- {item}" for item in plan)
        readiness = str(report.get("readiness", "")).strip()
        if readiness and mode != "hr_assessment":
            readiness_names = {
                "ready": "可以进入正式面试",
                "nearly_ready": "接近准备完成",
                "needs_practice": "仍需训练",
            }
            lines.append("准备状态：" + readiness_names.get(readiness, readiness))
    return "\n".join(lines).strip()


class InterviewLabTab:
    """Chinese Tkinter workspace for local mock-interview sessions.

    Constructor contract:
    ``InterviewLabTab(parent, repository, model_service)``.  ``model_service``
    implements ``StructuredCareerModel``; production normally passes
    ``CareerAiService``.  No method in this class drives a browser or sends a
    message to a recruiting platform.
    """

    def __init__(
        self,
        parent: ttk.Notebook | ttk.Frame,
        repository: CareerRepository,
        model_service: StructuredCareerModel,
    ) -> None:
        self.repository = repository
        self.model_service = model_service
        self._reasoners_by_configuration: dict[
            tuple[str, str], CareerInterviewReasoner
        ] = {}
        selected, self.reasoner = self._reasoner_for_current_configuration()
        provider = str(selected.get("provider", "")).strip().casefold()
        self.service = InterviewLabService(
            repository,
            reasoners={provider: self.reasoner} if provider else {},
        )
        self.frame = ttk.Frame(parent, padding=8)
        self.current_snapshot: dict[str, Any] | None = None
        self.current_session_id = ""
        self._opportunity_by_label: dict[str, str] = {}
        self._session_by_label: dict[str, str] = {}
        self._question_by_tree_item: dict[str, str] = {}
        self._busy = False
        self._operation_results: Queue[Exception | None] = Queue()
        self._action_buttons: dict[str, ttk.Button] = {}
        self._build()
        self.refresh()

    def _reasoner_for_current_configuration(
        self,
    ) -> tuple[dict[str, str], CareerInterviewReasoner]:
        return self._reasoner_for_selection(self.model_service.selected_reasoner())

    def _reasoner_for_selection(
        self,
        selection: Mapping[str, object],
    ) -> tuple[dict[str, str], CareerInterviewReasoner]:
        selected = dict(selection)
        provider = str(selected.get("provider", "")).strip().casefold()
        model = str(selected.get("model", "")).strip()
        if not provider or not model:
            raise ValueError("当前模型配置不完整")
        normalized_selection = {"provider": provider, "model": model}
        key = (provider, model)
        reasoner = self._reasoners_by_configuration.get(key)
        if reasoner is None:
            reasoner = CareerInterviewReasoner(
                self.model_service,
                bound_selection=normalized_selection,
            )
            self._reasoners_by_configuration[key] = reasoner
        return normalized_selection, reasoner

    def _bind_current_reasoner(self) -> dict[str, str]:
        selected, reasoner = self._reasoner_for_current_configuration()
        provider = selected["provider"]
        self.reasoner = reasoner
        self.service.reasoners[provider] = reasoner
        return selected

    def _bind_current_session_reasoners(
        self,
        snapshot: Mapping[str, Any] | None = None,
    ) -> None:
        current_snapshot = snapshot or self.current_snapshot
        if not current_snapshot:
            raise ValueError("请先选择面试会话")
        session = current_snapshot.get("session", {})
        if not isinstance(session, Mapping):
            raise ValueError("面试会话缺少模型绑定")
        bound_models_by_provider: dict[str, str] = {}
        first_reasoner: CareerInterviewReasoner | None = None
        for field_name in (
            "interviewer_reasoner",
            "candidate_reasoner",
            "evaluator_reasoner",
        ):
            raw_selection = session.get(field_name, {})
            if not isinstance(raw_selection, Mapping):
                raise ValueError("面试会话模型绑定格式无效")
            selection, reasoner = self._reasoner_for_selection(raw_selection)
            provider = selection["provider"]
            model = selection["model"]
            previous_model = bound_models_by_provider.get(provider)
            if previous_model is not None and previous_model != model:
                raise RuntimeError(
                    "同一面试会话为同一供应商绑定了多个模型，桌面端无法安全恢复"
                )
            bound_models_by_provider[provider] = model
            self.service.reasoners[provider] = reasoner
            if first_reasoner is None:
                first_reasoner = reasoner
        if first_reasoner is None:
            raise ValueError("面试会话缺少模型绑定")
        self.reasoner = first_reasoner

    def _build(self) -> None:
        notice = ttk.Label(
            self.frame,
            text=(
                "面试实验室只读取本地岗位与已确认候选人事实；不会打开网页、"
                "联系 HR 或发送任何外部消息。"
            ),
            foreground="#245b87",
        )
        notice.pack(fill=tk.X, pady=(0, 7))

        setup = ttk.LabelFrame(self.frame, text="新建面试", padding=8)
        setup.pack(fill=tk.X, pady=(0, 7))
        ttk.Label(setup, text="岗位").grid(row=0, column=0, sticky="w")
        self.opportunity_variable = tk.StringVar()
        self.opportunity_combo = ttk.Combobox(
            setup,
            textvariable=self.opportunity_variable,
            state="readonly",
            width=44,
        )
        self.opportunity_combo.grid(row=0, column=1, columnspan=3, sticky="ew", padx=(6, 12))
        self.opportunity_combo.bind("<<ComboboxSelected>>", self._on_opportunity_selected)

        ttk.Label(setup, text="模式").grid(row=0, column=4, sticky="w")
        self.mode_variable = tk.StringVar(value="真人练习")
        self.mode_combo = ttk.Combobox(
            setup,
            textvariable=self.mode_variable,
            values=list(INTERVIEW_MODE_LABELS),
            state="readonly",
            width=14,
        )
        self.mode_combo.grid(row=0, column=5, sticky="ew", padx=(6, 12))
        self.mode_combo.bind("<<ComboboxSelected>>", self._on_mode_changed)

        ttk.Label(setup, text="轮次").grid(row=1, column=0, sticky="w", pady=(7, 0))
        self.round_variable = tk.StringVar(value="综合面试")
        ttk.Combobox(
            setup,
            textvariable=self.round_variable,
            values=list(INTERVIEW_ROUND_LABELS),
            state="readonly",
            width=12,
        ).grid(row=1, column=1, sticky="ew", padx=(6, 12), pady=(7, 0))

        ttk.Label(setup, text="难度").grid(row=1, column=2, sticky="w", pady=(7, 0))
        self.difficulty_variable = tk.StringVar(value="标准")
        ttk.Combobox(
            setup,
            textvariable=self.difficulty_variable,
            values=list(INTERVIEW_DIFFICULTY_LABELS),
            state="readonly",
            width=10,
        ).grid(row=1, column=3, sticky="ew", padx=(6, 12), pady=(7, 0))

        ttk.Label(setup, text="题数").grid(row=1, column=4, sticky="w", pady=(7, 0))
        self.question_count_variable = tk.IntVar(value=5)
        ttk.Spinbox(
            setup,
            from_=1,
            to=20,
            textvariable=self.question_count_variable,
            width=8,
        ).grid(row=1, column=5, sticky="ew", padx=(6, 12), pady=(7, 0))
        ttk.Button(setup, text="创建会话", command=self.create_session).grid(
            row=0,
            column=6,
            rowspan=2,
            sticky="nsew",
            padx=(4, 0),
        )
        setup.columnconfigure(1, weight=2)
        setup.columnconfigure(3, weight=1)
        setup.columnconfigure(5, weight=1)

        self.role_variable = tk.StringVar(
            value=interview_mode_presentation("user_practice")["role_hint"]
        )
        ttk.Label(
            self.frame,
            textvariable=self.role_variable,
            foreground="#5d4b20",
            wraplength=1100,
        ).pack(fill=tk.X, pady=(0, 7))

        session_bar = ttk.Frame(self.frame)
        session_bar.pack(fill=tk.X, pady=(0, 7))
        ttk.Label(session_bar, text="已有会话").pack(side=tk.LEFT)
        self.session_variable = tk.StringVar()
        self.session_combo = ttk.Combobox(
            session_bar,
            textvariable=self.session_variable,
            state="readonly",
            width=55,
        )
        self.session_combo.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=7)
        self.session_combo.bind("<<ComboboxSelected>>", self._on_session_selected)
        ttk.Button(session_bar, text="刷新会话", command=self.refresh).pack(side=tk.LEFT)

        self.freshness_variable = tk.StringVar(value="请选择或创建会话")
        self.freshness_label = ttk.Label(
            self.frame,
            textvariable=self.freshness_variable,
        )
        self.freshness_label.pack(fill=tk.X, pady=(0, 7))

        content = ttk.Panedwindow(self.frame, orient=tk.HORIZONTAL)
        content.pack(fill=tk.BOTH, expand=True)
        question_panel = ttk.LabelFrame(content, text="题目进度", padding=6)
        review_panel = ttk.LabelFrame(content, text="回答与评分", padding=6)
        content.add(question_panel, weight=1)
        content.add(review_panel, weight=3)

        self.question_tree = ttk.Treeview(
            question_panel,
            columns=("ordinal", "type", "state", "score"),
            show="headings",
            selectmode="browse",
            height=14,
        )
        for key, label, width in (
            ("ordinal", "题号", 50),
            ("type", "题型", 95),
            ("state", "进度", 75),
            ("score", "得分", 55),
        ):
            self.question_tree.heading(key, text=label)
            self.question_tree.column(key, width=width, anchor="center")
        self.question_tree.pack(fill=tk.BOTH, expand=True)
        self.question_tree.bind("<<TreeviewSelect>>", self._on_question_selected)

        self.review_text = ScrolledText(review_panel, wrap=tk.WORD, height=18)
        self.review_text.pack(fill=tk.BOTH, expand=True)
        self.review_text.configure(state=tk.DISABLED)

        self.answer_box = ttk.LabelFrame(self.frame, text="求职者练习回答", padding=6)
        self.answer_box.pack(fill=tk.X, pady=(7, 0))
        self.answer_text = ScrolledText(self.answer_box, wrap=tk.WORD, height=4)
        self.answer_text.pack(fill=tk.X)

        actions = ttk.Frame(self.frame)
        actions.pack(fill=tk.X, pady=(7, 0))
        specs = (
            ("generate_questions", "生成题目", self.generate_questions),
            ("submit_answer", "提交当前回答", self.submit_answer),
            ("evaluate_answer", "评分当前回答", self.evaluate_answer),
            ("run_ai_demo", "运行 AI 完整示范", self.run_ai_demonstration),
            ("complete_session", "完成并生成复盘", self.complete_session),
            ("pause_session", "暂停会话", self.pause_session),
            ("resume_session", "恢复会话", self.resume_session),
        )
        for key, label, command in specs:
            button = ttk.Button(actions, text=label, command=command)
            button.pack(side=tk.LEFT, padx=(0, 6))
            self._action_buttons[key] = button
        self.operation_variable = tk.StringVar(value="本地待命")
        ttk.Label(actions, textvariable=self.operation_variable).pack(side=tk.RIGHT)
        self._apply_action_state()

    def refresh(self) -> None:
        selected_opportunity_id = self._selected_opportunity_id()
        opportunities = self.repository.list_opportunities()
        self._opportunity_by_label = {
            format_opportunity_label(item): str(item.opportunity_id)
            for item in opportunities
        }
        labels = list(self._opportunity_by_label)
        self.opportunity_combo.configure(values=labels)
        target_label = next(
            (
                label
                for label, opportunity_id in self._opportunity_by_label.items()
                if opportunity_id == selected_opportunity_id
            ),
            labels[0] if labels else "",
        )
        self.opportunity_variable.set(target_label)
        self._refresh_session_list(preferred_session_id=self.current_session_id)

    def load(self, opportunity_id: str) -> None:
        self.refresh()
        label = next(
            (
                candidate
                for candidate, value in self._opportunity_by_label.items()
                if value == opportunity_id.strip()
            ),
            "",
        )
        if label:
            self.opportunity_variable.set(label)
            self.current_session_id = ""
            self._refresh_session_list()

    def _selected_opportunity_id(self) -> str:
        return self._opportunity_by_label.get(self.opportunity_variable.get(), "")

    def _on_opportunity_selected(self, _event: object | None = None) -> None:
        self.current_session_id = ""
        self._refresh_session_list()

    def _refresh_session_list(self, *, preferred_session_id: str = "") -> None:
        opportunity_id = self._selected_opportunity_id()
        sessions = self.service.list_sessions(opportunity_id) if opportunity_id else []
        self._session_by_label = {
            format_session_label(item): str(item.get("session_id", ""))
            for item in sessions
        }
        labels = list(self._session_by_label)
        self.session_combo.configure(values=labels)
        target = next(
            (
                label
                for label, session_id in self._session_by_label.items()
                if session_id == preferred_session_id
            ),
            labels[0] if labels else "",
        )
        self.session_variable.set(target)
        self.current_session_id = self._session_by_label.get(target, "")
        self._load_current_session()

    def _on_session_selected(self, _event: object | None = None) -> None:
        self.current_session_id = self._session_by_label.get(
            self.session_variable.get(), ""
        )
        self._load_current_session()

    def _load_current_session(self) -> None:
        if not self.current_session_id:
            self.current_snapshot = None
            self._render_snapshot()
            return
        try:
            self.current_snapshot = self.service.get_session(self.current_session_id)
            self._bind_current_session_reasoners(self.current_snapshot)
        except Exception as exc:
            self.current_snapshot = None
            self.operation_variable.set(f"刷新失败：{exc}")
        self._render_snapshot()

    def create_session(self) -> None:
        opportunity_id = self._selected_opportunity_id()
        if not opportunity_id:
            messagebox.showwarning("缺少岗位", "请先选择一个岗位。", parent=self.frame)
            return
        try:
            count = int(self.question_count_variable.get())
            selection = self._bind_current_reasoner()
            snapshot = self.service.create_session(
                opportunity_id=opportunity_id,
                mode=INTERVIEW_MODE_LABELS[self.mode_variable.get()],
                session_purpose=session_purpose_for_mode(
                    INTERVIEW_MODE_LABELS[self.mode_variable.get()]
                ),
                round_type=INTERVIEW_ROUND_LABELS[self.round_variable.get()],
                difficulty=INTERVIEW_DIFFICULTY_LABELS[
                    self.difficulty_variable.get()
                ],
                question_count=count,
                interviewer_reasoner=selection,
                candidate_reasoner=selection,
                evaluator_reasoner=selection,
            )
        except Exception as exc:
            messagebox.showerror("创建失败", str(exc), parent=self.frame)
            return
        self.current_session_id = str(snapshot["session"]["session_id"])
        self._refresh_session_list(preferred_session_id=self.current_session_id)
        self.operation_variable.set("会话已创建，可以生成题目")

    def _selected_question_id(self) -> str:
        selection = self.question_tree.selection()
        return self._question_by_tree_item.get(selection[0], "") if selection else ""

    def _selected_answer_turn_id(self) -> str:
        question_id = self._selected_question_id()
        if not question_id or not self.current_snapshot:
            return ""
        turns = self.current_snapshot.get("turns", [])
        session = self.current_snapshot.get("session", {})
        mode = str(session.get("mode", "")) if isinstance(session, Mapping) else ""
        required_speaker = expected_candidate_speaker(mode)
        answer = next(
            (
                item
                for item in reversed(turns)
                if str(item.get("question_id", "")) == question_id
                and item.get("speaker") == required_speaker
            ),
            None,
        )
        return str(answer.get("turn_id", "")) if answer else ""

    def generate_questions(self) -> None:
        if not self.current_session_id:
            return
        session_id = self.current_session_id
        self._run_model_operation(
            "正在生成面试题……",
            lambda: self.service.generate_question_set(session_id),
        )

    def submit_answer(self) -> None:
        question_id = self._selected_question_id()
        answer = self.answer_text.get("1.0", tk.END).strip()
        if not question_id:
            messagebox.showwarning("未选题目", "请先选择一道待回答题目。", parent=self.frame)
            return
        if not answer:
            messagebox.showwarning("回答为空", "请先填写回答内容。", parent=self.frame)
            return
        try:
            self.service.submit_user_answer(
                self.current_session_id,
                question_id,
                answer,
            )
        except Exception as exc:
            messagebox.showerror("提交失败", str(exc), parent=self.frame)
            return
        self.answer_text.delete("1.0", tk.END)
        self.operation_variable.set("回答已保存到本地，可以逐题评分")
        self._load_current_session()

    def evaluate_answer(self) -> None:
        turn_id = self._selected_answer_turn_id()
        if not turn_id:
            messagebox.showwarning("缺少回答", "当前题目还没有可评分的回答。", parent=self.frame)
            return
        session_id = self.current_session_id
        self._run_model_operation(
            "正在严格评分……",
            lambda: self.service.evaluate_answer(session_id, turn_id),
        )

    def run_ai_demonstration(self) -> None:
        if not self.current_session_id:
            return
        session_id = self.current_session_id
        self._run_model_operation(
            "AI 面试官与 AI 候选人正在完整演练……",
            lambda: self.service.run_ai_demonstration(session_id),
        )

    def complete_session(self) -> None:
        if not self.current_session_id:
            return
        session_id = self.current_session_id
        self._run_model_operation(
            "正在生成面试复盘……",
            lambda: self.service.complete_session(session_id),
        )

    def pause_session(self) -> None:
        if not self.current_session_id or self._busy:
            return
        session_id = self.current_session_id
        try:
            self._bind_current_session_reasoners()
            self.service.pause_session(session_id)
        except Exception as exc:
            self.operation_variable.set(f"暂停失败：{exc}")
            messagebox.showerror("暂停会话", str(exc), parent=self.frame)
            return
        self.operation_variable.set("面试会话已暂停")
        self._refresh_session_list(preferred_session_id=session_id)

    def resume_session(self) -> None:
        if not self.current_session_id or self._busy:
            return
        session_id = self.current_session_id
        try:
            self._bind_current_session_reasoners()
            self.service.resume_session(session_id)
        except Exception as exc:
            self.operation_variable.set(f"恢复失败：{exc}")
            messagebox.showerror("恢复会话", str(exc), parent=self.frame)
            return
        self.operation_variable.set("面试会话已恢复，可以继续")
        self._refresh_session_list(preferred_session_id=session_id)

    def _run_model_operation(
        self,
        progress_text: str,
        operation: Callable[[], object],
    ) -> None:
        if self._busy:
            return
        state = interview_action_state(self.current_snapshot)
        if not bool(self.current_snapshot) or not bool(state.get("reason")):
            return
        try:
            self._bind_current_session_reasoners()
        except Exception as exc:
            self.operation_variable.set(f"模型绑定失败：{exc}")
            messagebox.showerror("面试实验室", str(exc), parent=self.frame)
            return
        self._busy = True
        self.operation_variable.set(progress_text)
        self._apply_action_state()

        def worker() -> None:
            try:
                operation()
            except Exception as exc:
                self._operation_results.put(exc)
            else:
                self._operation_results.put(None)

        threading.Thread(target=worker, daemon=True, name="interview_lab_model").start()
        self.frame.after(80, self._poll_model_operation)

    def _poll_model_operation(self) -> None:
        try:
            error = self._operation_results.get_nowait()
        except Empty:
            if self._busy:
                self.frame.after(80, self._poll_model_operation)
            return
        self._finish_model_operation(error)

    def _finish_model_operation(self, error: Exception | None) -> None:
        self._busy = False
        if error is not None:
            self.operation_variable.set(f"操作失败：{error}")
            messagebox.showerror("面试实验室", str(error), parent=self.frame)
        else:
            self.operation_variable.set("模型操作完成，结果已保存到本地")
        self._refresh_session_list(preferred_session_id=self.current_session_id)

    def _render_snapshot(self) -> None:
        previous_question_id = self._selected_question_id()
        for item in self.question_tree.get_children():
            self.question_tree.delete(item)
        self._question_by_tree_item.clear()
        selected_tree_item = ""
        if self.current_snapshot:
            for row in question_progress_rows(self.current_snapshot):
                item = self.question_tree.insert(
                    "",
                    tk.END,
                    values=(
                        row["ordinal"],
                        row["question_type"],
                        row["state"],
                        row["score"],
                    ),
                )
                self._question_by_tree_item[item] = row["question_id"]
                if row["question_id"] == previous_question_id:
                    selected_tree_item = item
            if not selected_tree_item:
                children = self.question_tree.get_children()
                selected_tree_item = children[0] if children else ""
        if selected_tree_item:
            self.question_tree.selection_set(selected_tree_item)
            self.question_tree.focus(selected_tree_item)
        self._set_review_text(format_interview_review(self.current_snapshot))
        if self.current_snapshot:
            session = self.current_snapshot.get("session", {})
            mode = str(session.get("mode", "")) if isinstance(session, Mapping) else ""
        else:
            mode = INTERVIEW_MODE_LABELS.get(self.mode_variable.get(), "user_practice")
        self._apply_mode_presentation(mode)
        self._apply_action_state()

    def _on_question_selected(self, _event: object | None = None) -> None:
        self._apply_action_state()

    def _on_mode_changed(self, _event: object | None = None) -> None:
        mode = INTERVIEW_MODE_LABELS.get(self.mode_variable.get(), "user_practice")
        self._apply_mode_presentation(mode)

    def _apply_mode_presentation(self, mode: str) -> None:
        presentation = interview_mode_presentation(mode)
        self.role_variable.set(presentation["role_hint"])
        self.answer_box.configure(text=presentation["answer_title"])
        for key, field_name in (
            ("submit_answer", "submit_text"),
            ("evaluate_answer", "evaluate_text"),
            ("complete_session", "complete_text"),
        ):
            button = self._action_buttons.get(key)
            if button is not None:
                button.configure(text=presentation[field_name])

    def _apply_action_state(self) -> None:
        state = interview_action_state(self.current_snapshot)
        snapshot = self.current_snapshot or {}
        for key, button in self._action_buttons.items():
            enabled = bool(state.get(key, False)) and not self._busy
            if key in {"submit_answer", "evaluate_answer"}:
                question_id = self._selected_question_id()
                enabled = enabled and bool(question_id)
                if key == "evaluate_answer":
                    turn_id = self._selected_answer_turn_id()
                    evaluations = snapshot.get("evaluations", [])
                    enabled = enabled and bool(turn_id) and not any(
                        str(item.get("answer_turn_id", "")) == turn_id
                        for item in evaluations
                    )
                elif self.current_snapshot:
                    turns = self.current_snapshot.get("turns", [])
                    session = self.current_snapshot.get("session", {})
                    mode = (
                        str(session.get("mode", ""))
                        if isinstance(session, Mapping)
                        else ""
                    )
                    required_speaker = expected_candidate_speaker(mode)
                    enabled = enabled and not any(
                        str(item.get("question_id", "")) == question_id
                        and item.get("speaker") == required_speaker
                        for item in turns
                    )
            button.configure(state=tk.NORMAL if enabled else tk.DISABLED)
        reason = str(state.get("reason", ""))
        self.freshness_variable.set(reason)
        tone_colors = {
            "ready": "#2f6b3b",
            "warning": "#9a4d00",
            "locked": "#8a2f2f",
            "completed": "#4c5563",
        }
        self.freshness_label.configure(
            foreground=tone_colors.get(str(state.get("tone", "locked")), "#8a2f2f")
        )

    def _set_review_text(self, value: str) -> None:
        self.review_text.configure(state=tk.NORMAL)
        self.review_text.delete("1.0", tk.END)
        self.review_text.insert("1.0", value)
        self.review_text.configure(state=tk.DISABLED)
