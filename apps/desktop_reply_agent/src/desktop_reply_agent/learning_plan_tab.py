from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk
from tkinter.scrolledtext import ScrolledText
from typing import Any, Mapping

from .career_store import CareerRepository
from .career_search_plan import (
    AUTOMATION_SEARCH_DIRECTIONS,
    direction_scope_id,
    opportunity_matches_direction,
    parse_direction_scope,
)
from .learning_plan import LearningPlanService


ALL_OPPORTUNITIES_LABEL = "全部目标岗位（按当前就业类型偏好）"

PLAN_STATUS_NAMES = {
    "draft": "草稿",
    "active": "进行中",
    "completed": "已完成",
    "cancelled": "已取消",
}
COVERAGE_STATE_NAMES = {
    "missing_claim": "缺少已确认能力证据",
    "confirmed_claim": "已有确认声明",
    "needs_validation": "需要再次验证",
    "practice_weak": "真人练习表现薄弱",
    "practice_strong": "真人练习表现较好",
    "not_tested": "尚未测试",
    "constraint": "硬约束",
}
LEARNABILITY_NAMES = {
    "quick": "可短期补齐",
    "medium": "需要系统学习",
    "long": "长期积累",
    "unknown": "学习周期未知",
    "constraint": "不可短期学习",
}
TASK_TYPE_NAMES = {
    "study": "知识学习",
    "implementation": "项目实作",
    "mock_interview": "真人模拟面试",
    "review": "复盘巩固",
}
TASK_STATUS_NAMES = {
    "draft": "草稿",
    "active": "进行中",
    "evidence_ready": "已有证据，待用户确认",
    "completed": "已完成",
    "cancelled": "已取消",
}
TASK_SOURCE_NAMES = {
    "system": "本地确定性规则",
    "codex": "Codex任务草稿",
    "user": "用户创建",
}


def _value(source: object, name: str, default: object = "") -> object:
    if isinstance(source, Mapping):
        return source.get(name, default)
    return getattr(source, name, default)


def format_learning_opportunity_label(opportunity: object) -> str:
    company = str(_value(opportunity, "company_name", "未知公司")).strip() or "未知公司"
    title = str(_value(opportunity, "job_title", "未命名岗位")).strip() or "未命名岗位"
    city = str(_value(opportunity, "city", "城市待确认")).strip() or "城市待确认"
    opportunity_id = str(_value(opportunity, "opportunity_id", "")).strip()
    suffix = opportunity_id[-8:] if opportunity_id else "无编号"
    return f"{company}｜{title}｜{city}（{suffix}）"


def build_learning_scope_choices(opportunities: list[object]) -> dict[str, str]:
    choices = {ALL_OPPORTUNITIES_LABEL: ""}
    for direction in AUTOMATION_SEARCH_DIRECTIONS:
        count = sum(
            opportunity_matches_direction(opportunity, direction.direction_id)
            for opportunity in opportunities
        )
        if count:
            choices[f"方向：{direction.label}（{count}个岗位）"] = direction_scope_id(
                direction.direction_id
            )
    for opportunity in opportunities:
        label = format_learning_opportunity_label(opportunity)
        identifier = str(_value(opportunity, "opportunity_id", "")).strip()
        if identifier:
            choices[label] = identifier
    return choices


def validate_learning_plan_inputs(
    weekly_minutes: object,
    duration_days: object,
) -> tuple[int, int]:
    try:
        weekly = int(str(weekly_minutes).strip())
        duration = int(str(duration_days).strip())
    except (TypeError, ValueError) as exc:
        raise ValueError("每周分钟数和计划周期必须填写整数") from exc
    if not 30 <= weekly <= 10_080:
        raise ValueError("每周学习时间必须在30到10080分钟之间")
    if not 1 <= duration <= 365:
        raise ValueError("计划周期必须在1到365天之间")
    return weekly, duration


def format_learning_plan_label(
    plan: Mapping[str, Any],
    opportunity_names: Mapping[str, str] | None = None,
) -> str:
    opportunity_id = str(plan.get("opportunity_id", "")).strip()
    direction = parse_direction_scope(opportunity_id)
    scope = (
        f"方向：{direction.label}"
        if direction is not None
        else (opportunity_names or {}).get(
            opportunity_id,
            f"岗位 {opportunity_id[-8:]}",
        )
        if opportunity_id
        else "全部目标岗位"
    )
    status = PLAN_STATUS_NAMES.get(str(plan.get("status", "")), "未知状态")
    plan_id = str(plan.get("plan_id", ""))
    return f"{scope}｜{status}｜{plan.get('duration_days', '—')}天（{plan_id[-8:]}）"


def learning_plan_action_state(
    snapshot: Mapping[str, Any] | None,
    selected_task_id: str = "",
) -> dict[str, Any]:
    disabled = {
        "activate_plan": False,
        "complete_task": False,
        "complete_plan": False,
        "reason": "请先创建或选择学习计划",
    }
    if not snapshot:
        return disabled
    plan = snapshot.get("plan", {})
    freshness = snapshot.get("freshness", {})
    if not isinstance(plan, Mapping) or not isinstance(freshness, Mapping):
        return disabled
    if not bool(freshness.get("current", False)):
        return {
            **disabled,
            "reason": "候选人事实、岗位要求或真人练习已经变化，请重新生成计划",
        }
    status = str(plan.get("status", ""))
    if status in {"completed", "cancelled"}:
        return {**disabled, "reason": "计划已经结束，只能查看历史记录"}
    tasks = [item for item in snapshot.get("tasks", []) if isinstance(item, Mapping)]
    selected = next(
        (
            item
            for item in tasks
            if str(item.get("task_id", "")) == selected_task_id.strip()
        ),
        None,
    )
    if status == "draft":
        return {
            **disabled,
            "activate_plan": True,
            "reason": "确定性草稿可由用户激活；Codex任务仍只是草稿",
        }
    if status != "active":
        return disabled
    open_tasks = [
        item
        for item in tasks
        if str(item.get("status", "")) not in {"completed", "cancelled"}
    ]
    can_complete_task = bool(
        selected
        and str(selected.get("status", "")) in {"active", "evidence_ready"}
    )
    return {
        "activate_plan": False,
        "complete_task": can_complete_task,
        "complete_plan": not open_tasks,
        "reason": (
            "所有任务均已结束，可以由用户确认计划完成"
            if not open_tasks
            else "请选择进行中或已有证据的任务；最终完成必须由用户确认"
        ),
    }


def learning_gap_rows(snapshot: Mapping[str, Any]) -> dict[str, list[dict[str, str]]]:
    learnable: list[dict[str, str]] = []
    constraints: list[dict[str, str]] = []
    for gap in snapshot.get("gaps", []):
        if not isinstance(gap, Mapping):
            continue
        interview_deficit = gap.get("interview_deficit_score")
        row = {
            "gap_id": str(gap.get("gap_id", "")),
            "name": str(gap.get("canonical_name", "")),
            "priority": str(gap.get("priority_score", "—")),
            "coverage": COVERAGE_STATE_NAMES.get(
                str(gap.get("coverage_state", "")),
                str(gap.get("coverage_state", "未知")),
            ),
            "learnability": LEARNABILITY_NAMES.get(
                str(gap.get("learnability", "")),
                str(gap.get("learnability", "未知")),
            ),
            "interview_deficit": (
                str(interview_deficit)
                if isinstance(interview_deficit, int)
                else "未知（不按0分）"
            ),
            "source_count": str(
                len(gap.get("requirement_refs", []))
                + len(gap.get("evaluation_refs", []))
                + len(gap.get("candidate_claim_refs", []))
            ),
            "demand_coverage": (
                f"{gap.get('demand_job_count', 0)}岗/"
                f"{gap.get('demand_company_count', 0)}司"
            ),
        }
        if str(gap.get("gap_type", "")) == "constraint":
            constraints.append(row)
        else:
            learnable.append(row)
    return {"learnable": learnable, "constraints": constraints}


def format_learning_gap_detail(
    snapshot: Mapping[str, Any],
    gap_id: str,
) -> str:
    gap = next(
        (
            item
            for item in snapshot.get("gaps", [])
            if isinstance(item, Mapping)
            and str(item.get("gap_id", "")) == gap_id.strip()
        ),
        None,
    )
    if gap is None:
        return "请选择一个能力缺口或硬约束。"
    constraint = str(gap.get("gap_type", "")) == "constraint"
    deficit = gap.get("interview_deficit_score")
    lines = [
        str(gap.get("canonical_name", "未命名缺口")),
        "",
        "类型：" + ("硬约束（不可短期学习）" if constraint else "可学习或可训练缺口"),
        "优先级：" + str(gap.get("priority_score", "—")),
        "当前覆盖：" + COVERAGE_STATE_NAMES.get(
            str(gap.get("coverage_state", "")), "未知"
        ),
        "学习周期：" + LEARNABILITY_NAMES.get(
            str(gap.get("learnability", "")), "未知"
        ),
        "面试缺口：" + (
            str(deficit) if isinstance(deficit, int) else "未知（不会按0分计算）"
        ),
        "岗位需求强度：" + str(gap.get("demand_score", "—")),
        (
            "市场覆盖："
            f"{gap.get('demand_job_count', 0)}个岗位/"
            f"{gap.get('demand_company_count', 0)}家公司；"
            f"岗位频次分{gap.get('demand_job_frequency_score', '—')}"
        ),
        "",
        "来源引用",
        "- 岗位要求：" + ("、".join(map(str, gap.get("requirement_refs", []))) or "无"),
        "- 真人练习评分：" + ("、".join(map(str, gap.get("evaluation_refs", []))) or "无"),
        "- 已确认候选事实：" + ("、".join(map(str, gap.get("candidate_claim_refs", []))) or "无"),
    ]
    if constraint:
        lines.extend(["", "该项不会生成学习任务，也不会被描述成可以短期补齐。"])
    return "\n".join(lines)


def format_learning_task_detail(
    snapshot: Mapping[str, Any],
    task_id: str,
) -> str:
    task = next(
        (
            item
            for item in snapshot.get("tasks", [])
            if isinstance(item, Mapping)
            and str(item.get("task_id", "")) == task_id.strip()
        ),
        None,
    )
    if task is None:
        return "请选择一个学习任务。"
    gap = next(
        (
            item
            for item in snapshot.get("gaps", [])
            if isinstance(item, Mapping)
            and str(item.get("gap_id", "")) == str(task.get("gap_id", ""))
        ),
        {},
    )
    created_by = str(task.get("created_by", ""))
    lines = [
        str(task.get("title", "未命名任务")),
        "",
        "任务类型：" + TASK_TYPE_NAMES.get(str(task.get("task_type", "")), "未知"),
        "状态：" + TASK_STATUS_NAMES.get(str(task.get("status", "")), "未知"),
        "预计时间：" + str(task.get("estimated_minutes", "—")) + " 分钟",
        "来源：" + TASK_SOURCE_NAMES.get(created_by, created_by or "未知"),
    ]
    if created_by == "codex":
        lines.append("说明：Codex只能生成草稿，不能激活计划或确认任务完成。")
    lines.extend(["", "目标", str(task.get("objective", "")), "", "步骤"])
    lines.extend(
        f"{index}. {value}"
        for index, value in enumerate(task.get("steps", []), start=1)
    )
    lines.extend(["", "验收标准"])
    lines.extend(f"- {value}" for value in task.get("success_criteria", []))
    lines.extend(
        [
            "",
            "依据",
            "- 能力缺口：" + str(gap.get("canonical_name", task.get("gap_id", ""))),
            "- 岗位要求：" + ("、".join(map(str, gap.get("requirement_refs", []))) or "无"),
            "- 真人练习评分：" + ("、".join(map(str, gap.get("evaluation_refs", []))) or "无"),
            "",
            "AI示范面试不计入用户能力；模拟面试达标也只会进入“待用户确认”。",
        ]
    )
    return "\n".join(lines)


class LearningPlanTab:
    """Chinese local UI for deterministic learning plans and user-owned gates."""

    def __init__(
        self,
        parent: ttk.Notebook | ttk.Frame,
        repository: CareerRepository,
    ) -> None:
        self.repository = repository
        self.service = LearningPlanService(repository)
        self.frame = ttk.Frame(parent, padding=8)
        self.current_plan_id = ""
        self.current_snapshot: dict[str, Any] | None = None
        self._scope_by_label: dict[str, str] = {}
        self._plan_by_label: dict[str, str] = {}
        self._task_by_tree_item: dict[str, str] = {}
        self._gap_by_tree_item: dict[tuple[int, str], str] = {}
        self._action_buttons: dict[str, ttk.Button] = {}
        self._build()
        self.refresh()

    def _build(self) -> None:
        ttk.Label(
            self.frame,
            text=(
                "只把已完成且仍有效的真人练习计入用户能力；AI示范不计入，未知不按0分。"
                "Codex只能生成任务草稿，激活与完成均由用户确认。"
            ),
            foreground="#245b87",
            wraplength=1100,
        ).pack(fill=tk.X, pady=(0, 7))

        setup = ttk.LabelFrame(self.frame, text="创建确定性学习草稿", padding=8)
        setup.pack(fill=tk.X, pady=(0, 7))
        ttk.Label(setup, text="岗位范围").grid(row=0, column=0, sticky="w")
        self.scope_variable = tk.StringVar(value=ALL_OPPORTUNITIES_LABEL)
        self.scope_combo = ttk.Combobox(
            setup,
            textvariable=self.scope_variable,
            state="readonly",
            width=48,
        )
        self.scope_combo.grid(row=0, column=1, sticky="ew", padx=(6, 12))
        ttk.Label(setup, text="每周分钟").grid(row=0, column=2, sticky="w")
        self.weekly_minutes_variable = tk.StringVar(value="300")
        ttk.Spinbox(
            setup,
            from_=30,
            to=10_080,
            textvariable=self.weekly_minutes_variable,
            width=10,
        ).grid(row=0, column=3, sticky="ew", padx=(6, 12))
        ttk.Label(setup, text="计划周期（天）").grid(row=0, column=4, sticky="w")
        self.duration_days_variable = tk.StringVar(value="14")
        ttk.Spinbox(
            setup,
            from_=1,
            to=365,
            textvariable=self.duration_days_variable,
            width=8,
        ).grid(row=0, column=5, sticky="ew", padx=(6, 12))
        ttk.Button(setup, text="创建确定性草稿", command=self.create_plan).grid(
            row=0, column=6, sticky="ew"
        )
        setup.columnconfigure(1, weight=1)

        selector = ttk.Frame(self.frame)
        selector.pack(fill=tk.X, pady=(0, 7))
        ttk.Label(selector, text="已有计划").pack(side=tk.LEFT)
        self.plan_variable = tk.StringVar()
        self.plan_combo = ttk.Combobox(
            selector,
            textvariable=self.plan_variable,
            state="readonly",
            width=64,
        )
        self.plan_combo.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=7)
        self.plan_combo.bind("<<ComboboxSelected>>", self._on_plan_selected)
        ttk.Button(selector, text="刷新", command=self.refresh).pack(side=tk.LEFT)

        self.freshness_variable = tk.StringVar(value="请选择或创建学习计划")
        ttk.Label(self.frame, textvariable=self.freshness_variable).pack(
            fill=tk.X, pady=(0, 7)
        )

        content = ttk.Panedwindow(self.frame, orient=tk.HORIZONTAL)
        content.pack(fill=tk.BOTH, expand=True)
        evidence_panel = ttk.LabelFrame(content, text="缺口与硬约束", padding=6)
        task_panel = ttk.LabelFrame(content, text="可追踪任务", padding=6)
        detail_panel = ttk.LabelFrame(content, text="详情、步骤与来源", padding=6)
        content.add(evidence_panel, weight=2)
        content.add(task_panel, weight=2)
        content.add(detail_panel, weight=3)

        self.gap_notebook = ttk.Notebook(evidence_panel)
        self.gap_notebook.pack(fill=tk.BOTH, expand=True)
        learnable_page = ttk.Frame(self.gap_notebook, padding=4)
        constraint_page = ttk.Frame(self.gap_notebook, padding=4)
        self.gap_notebook.add(learnable_page, text="可学习缺口")
        self.gap_notebook.add(constraint_page, text="硬约束（不可学习）")
        self.gap_tree = self._build_gap_tree(learnable_page)
        self.constraint_tree = self._build_gap_tree(constraint_page)

        self.task_tree = ttk.Treeview(
            task_panel,
            columns=("type", "status", "minutes", "source"),
            show="headings",
            selectmode="browse",
            height=14,
        )
        for key, label, width in (
            ("type", "类型", 95),
            ("status", "状态", 115),
            ("minutes", "分钟", 55),
            ("source", "来源", 105),
        ):
            self.task_tree.heading(key, text=label)
            self.task_tree.column(key, width=width, anchor="center")
        self.task_tree.pack(fill=tk.BOTH, expand=True)
        self.task_tree.bind("<<TreeviewSelect>>", self._on_task_selected)

        self.detail_text = ScrolledText(detail_panel, wrap=tk.WORD, height=20)
        self.detail_text.pack(fill=tk.BOTH, expand=True)
        self.detail_text.configure(state=tk.DISABLED)

        actions = ttk.Frame(self.frame)
        actions.pack(fill=tk.X, pady=(7, 0))
        for key, label, command in (
            ("activate_plan", "用户激活计划", self.activate_plan),
            ("complete_task", "用户确认任务完成", self.confirm_task_complete),
            ("complete_plan", "用户确认计划完成", self.confirm_plan_complete),
        ):
            button = ttk.Button(actions, text=label, command=command)
            button.pack(side=tk.LEFT, padx=(0, 6))
            self._action_buttons[key] = button
        self.operation_variable = tk.StringVar(value="本地待命")
        ttk.Label(actions, textvariable=self.operation_variable).pack(side=tk.RIGHT)
        self._apply_action_state()

    def _build_gap_tree(self, parent: ttk.Frame) -> ttk.Treeview:
        tree = ttk.Treeview(
            parent,
            columns=(
                "name",
                "priority",
                "demand",
                "coverage",
                "learnability",
                "interview",
            ),
            show="headings",
            selectmode="browse",
            height=14,
        )
        for key, label, width in (
            ("name", "名称", 110),
            ("priority", "优先级", 58),
            ("demand", "岗位覆盖", 75),
            ("coverage", "当前覆盖", 135),
            ("learnability", "学习周期", 100),
            ("interview", "面试缺口", 105),
        ):
            tree.heading(key, text=label)
            tree.column(key, width=width, anchor="center")
        tree.pack(fill=tk.BOTH, expand=True)
        tree.bind("<<TreeviewSelect>>", self._on_gap_selected)
        return tree

    def _selected_opportunity_id(self) -> str:
        return self._scope_by_label.get(self.scope_variable.get(), "")

    def _selected_task_id(self) -> str:
        selected = self.task_tree.selection()
        return self._task_by_tree_item.get(selected[0], "") if selected else ""

    def refresh(self) -> None:
        selected_scope = self._selected_opportunity_id()
        opportunities = self.repository.list_opportunities()
        self._scope_by_label = build_learning_scope_choices(opportunities)
        self.scope_combo.configure(values=list(self._scope_by_label))
        target_scope = next(
            (
                label
                for label, identifier in self._scope_by_label.items()
                if identifier == selected_scope
            ),
            ALL_OPPORTUNITIES_LABEL,
        )
        self.scope_variable.set(target_scope)
        opportunity_names = {
            str(item.opportunity_id): f"{item.company_name}｜{item.job_title}"
            for item in opportunities
        }
        plans = self.service.repository.list_plans("primary")
        self._plan_by_label = {
            format_learning_plan_label(item.to_dict(), opportunity_names): item.plan_id
            for item in plans
        }
        labels = list(self._plan_by_label)
        self.plan_combo.configure(values=labels)
        target = next(
            (
                label
                for label, identifier in self._plan_by_label.items()
                if identifier == self.current_plan_id
            ),
            labels[0] if labels else "",
        )
        self.plan_variable.set(target)
        self.current_plan_id = self._plan_by_label.get(target, "")
        self._load_current_plan()

    def load(self, opportunity_id: str) -> None:
        self.refresh()
        label = next(
            (
                candidate
                for candidate, identifier in self._scope_by_label.items()
                if identifier == opportunity_id.strip()
            ),
            "",
        )
        if label:
            self.scope_variable.set(label)

    def _on_plan_selected(self, _event: object | None = None) -> None:
        self.current_plan_id = self._plan_by_label.get(self.plan_variable.get(), "")
        self._load_current_plan()

    def _load_current_plan(self) -> None:
        if not self.current_plan_id:
            self.current_snapshot = None
            self._render_snapshot()
            return
        try:
            self.current_snapshot = self.service.get_plan(self.current_plan_id)
        except Exception as exc:
            self.current_snapshot = None
            self.operation_variable.set(f"刷新失败：{exc}")
        self._render_snapshot()

    def create_plan(self) -> None:
        try:
            weekly, duration = validate_learning_plan_inputs(
                self.weekly_minutes_variable.get(),
                self.duration_days_variable.get(),
            )
            snapshot = self.service.create_plan(
                profile_id="primary",
                opportunity_id=self._selected_opportunity_id(),
                weekly_minutes=weekly,
                duration_days=duration,
                created_by="user",
            )
        except Exception as exc:
            messagebox.showerror("创建学习计划失败", str(exc), parent=self.frame)
            return
        self.current_plan_id = str(snapshot["plan"]["plan_id"])
        self.operation_variable.set("确定性学习草稿已创建，尚未激活")
        self.refresh()

    def activate_plan(self) -> None:
        if not self.current_snapshot:
            return
        plan = self.current_snapshot["plan"]
        try:
            self.service.activate_plan(
                str(plan["plan_id"]),
                expected_revision=int(plan["revision"]),
                actor="user",
            )
        except Exception as exc:
            messagebox.showerror("激活学习计划失败", str(exc), parent=self.frame)
            return
        self.operation_variable.set("计划已由用户激活")
        self._load_current_plan()

    def confirm_task_complete(self) -> None:
        task_id = self._selected_task_id()
        if not task_id or not self.current_snapshot:
            messagebox.showwarning("未选任务", "请先选择任务。", parent=self.frame)
            return
        task = next(
            item
            for item in self.current_snapshot["tasks"]
            if item["task_id"] == task_id
        )
        if not messagebox.askyesno(
            "确认任务完成",
            "请确认已经检查任务成果。该操作只记录本地进度。",
            parent=self.frame,
        ):
            return
        try:
            self.service.complete_task(
                task_id,
                expected_revision=int(task["revision"]),
                actor="user",
            )
        except Exception as exc:
            messagebox.showerror("确认任务失败", str(exc), parent=self.frame)
            return
        self.operation_variable.set("任务已由用户确认完成")
        self._load_current_plan()

    def confirm_plan_complete(self) -> None:
        if not self.current_snapshot:
            return
        plan = self.current_snapshot["plan"]
        if not messagebox.askyesno(
            "确认计划完成",
            "确认所有任务均已验收并结束当前学习计划？",
            parent=self.frame,
        ):
            return
        try:
            self.service.complete_plan(
                str(plan["plan_id"]),
                expected_revision=int(plan["revision"]),
                actor="user",
            )
        except Exception as exc:
            messagebox.showerror("确认计划失败", str(exc), parent=self.frame)
            return
        self.operation_variable.set("学习计划已由用户确认完成")
        self._load_current_plan()

    def _on_task_selected(self, _event: object | None = None) -> None:
        if self.current_snapshot:
            self._set_detail(
                format_learning_task_detail(
                    self.current_snapshot,
                    self._selected_task_id(),
                )
            )
        self._apply_action_state()

    def _on_gap_selected(self, event: object | None = None) -> None:
        widget = getattr(event, "widget", None)
        tree = widget if widget in {self.gap_tree, self.constraint_tree} else self.gap_tree
        selected = tree.selection()
        gap_id = (
            self._gap_by_tree_item.get((id(tree), selected[0]), "")
            if selected
            else ""
        )
        if self.current_snapshot:
            self._set_detail(format_learning_gap_detail(self.current_snapshot, gap_id))

    def _render_snapshot(self) -> None:
        for tree in (self.gap_tree, self.constraint_tree, self.task_tree):
            for item in tree.get_children():
                tree.delete(item)
        self._task_by_tree_item = {}
        self._gap_by_tree_item = {}
        if not self.current_snapshot:
            self.freshness_variable.set("请选择或创建学习计划")
            self._set_detail("暂无学习计划。")
            self._apply_action_state()
            return
        plan = self.current_snapshot["plan"]
        freshness = self.current_snapshot["freshness"]
        state = "当前有效" if freshness.get("current") else "资料已变化，计划过期"
        self.freshness_variable.set(
            f"计划状态：{PLAN_STATUS_NAMES.get(plan.get('status'), '未知')}；"
            f"依据：{state}；来源真人练习：{len(plan.get('source_session_ids', []))} 场。"
            "AI示范始终不计入用户能力。"
        )
        rows = learning_gap_rows(self.current_snapshot)
        for tree, values in (
            (self.gap_tree, rows["learnable"]),
            (self.constraint_tree, rows["constraints"]),
        ):
            for row in values:
                item_id = tree.insert(
                    "",
                    tk.END,
                    values=(
                        row["name"],
                        row["priority"],
                        row["demand_coverage"],
                        row["coverage"],
                        row["learnability"],
                        row["interview_deficit"],
                    ),
                )
                self._gap_by_tree_item[(id(tree), item_id)] = row["gap_id"]
        for task in self.current_snapshot.get("tasks", []):
            item_id = self.task_tree.insert(
                "",
                tk.END,
                values=(
                    TASK_TYPE_NAMES.get(task.get("task_type"), "未知"),
                    TASK_STATUS_NAMES.get(task.get("status"), "未知"),
                    task.get("estimated_minutes", "—"),
                    TASK_SOURCE_NAMES.get(task.get("created_by"), "未知"),
                ),
            )
            self._task_by_tree_item[item_id] = str(task.get("task_id", ""))
        self._set_detail(
            "请选择缺口、硬约束或任务查看步骤、验收标准和来源引用。"
        )
        self._apply_action_state()

    def _set_detail(self, value: str) -> None:
        self.detail_text.configure(state=tk.NORMAL)
        self.detail_text.delete("1.0", tk.END)
        self.detail_text.insert("1.0", value)
        self.detail_text.configure(state=tk.DISABLED)

    def _apply_action_state(self) -> None:
        state = learning_plan_action_state(
            self.current_snapshot,
            self._selected_task_id() if hasattr(self, "task_tree") else "",
        )
        for key, button in self._action_buttons.items():
            button.configure(state=tk.NORMAL if state.get(key) else tk.DISABLED)
        if hasattr(self, "operation_variable") and self.current_snapshot:
            self.operation_variable.set(str(state["reason"]))
