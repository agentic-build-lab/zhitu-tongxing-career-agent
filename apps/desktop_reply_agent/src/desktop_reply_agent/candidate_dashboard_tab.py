from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Callable

from .candidate_dashboard import (
    CandidateDashboardAction,
    CandidateDashboardSnapshotService,
)
from .candidate_light_theme import CandidateLightPalette


class CandidateDashboardTab:
    """Candidate home page using the sales workspace's visual hierarchy."""

    METRIC_TONES = {
        "blue": (
            CandidateLightPalette.ACCENT,
            CandidateLightPalette.ACCENT_SOFT,
        ),
        "violet": (
            CandidateLightPalette.VIOLET,
            CandidateLightPalette.VIOLET_SOFT,
        ),
        "green": (
            CandidateLightPalette.SUCCESS,
            CandidateLightPalette.SUCCESS_SOFT,
        ),
        "amber": (
            CandidateLightPalette.WARNING,
            CandidateLightPalette.WARNING_SOFT,
        ),
    }
    ACTION_TONES = {
        "primary": (
            CandidateLightPalette.ACCENT,
            CandidateLightPalette.ACCENT_SOFT,
        ),
        "positive": (
            CandidateLightPalette.SUCCESS,
            CandidateLightPalette.SUCCESS_SOFT,
        ),
        "warning": (
            CandidateLightPalette.WARNING,
            CandidateLightPalette.WARNING_SOFT,
        ),
    }

    def __init__(
        self,
        parent: ttk.Notebook,
        snapshot_service: CandidateDashboardSnapshotService,
        *,
        on_navigate: Callable[[str], None],
    ) -> None:
        self.snapshot_service = snapshot_service
        self.on_navigate = on_navigate
        self.frame = ttk.Frame(
            parent,
            style="Candidate.Root.TFrame",
            padding=(6, 6),
        )
        self.hero_title_variable = tk.StringVar()
        self.hero_subtitle_variable = tk.StringVar()
        self.health_value_variable = tk.StringVar(value="0")
        self.health_detail_variable = tk.StringVar()
        self.automation_state_variable = tk.StringVar()
        self.automation_detail_variable = tk.StringVar()
        self.research_detail_variable = tk.StringVar()
        self.resume_detail_variable = tk.StringVar()
        self.metric_value_variables: dict[str, tk.StringVar] = {}
        self.metric_detail_variables: dict[str, tk.StringVar] = {}
        self.stage_value_variables: dict[str, tk.StringVar] = {}
        self._build()

    @staticmethod
    def _card(parent: tk.Misc, *, background: str = "#ffffff") -> tk.Frame:
        return tk.Frame(
            parent,
            bg=background,
            highlightbackground=CandidateLightPalette.LINE,
            highlightthickness=1,
            bd=0,
        )

    def _build(self) -> None:
        palette = CandidateLightPalette
        self.canvas = tk.Canvas(
            self.frame,
            bg=palette.CANVAS,
            highlightthickness=0,
            bd=0,
        )
        scrollbar = ttk.Scrollbar(
            self.frame,
            orient=tk.VERTICAL,
            command=self.canvas.yview,
        )
        self.canvas.configure(yscrollcommand=scrollbar.set)
        self.canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
        dashboard_content = tk.Frame(self.canvas, bg=palette.CANVAS)
        self.content_window = self.canvas.create_window(
            (0, 0),
            window=dashboard_content,
            anchor=tk.NW,
        )
        dashboard_content.bind(
            "<Configure>",
            lambda _event: self.canvas.configure(
                scrollregion=self.canvas.bbox("all")
            ),
        )
        self.canvas.bind(
            "<Configure>",
            lambda event: self.canvas.itemconfigure(
                self.content_window,
                width=event.width,
            ),
        )

        hero = self._card(dashboard_content, background=palette.HERO)
        hero.pack(fill=tk.X, pady=(0, 12))
        hero.grid_columnconfigure(0, weight=1)
        hero_copy = tk.Frame(hero, bg=palette.HERO)
        hero_copy.grid(row=0, column=0, sticky="nsew", padx=28, pady=22)
        tk.Label(
            hero_copy,
            text="TODAY'S CAREER WORKSPACE",
            bg=palette.HERO,
            fg="#6680ab",
            font=("Microsoft YaHei UI", 8, "bold"),
        ).pack(anchor="w")
        self.hero_title_label = tk.Label(
            hero_copy,
            textvariable=self.hero_title_variable,
            bg=palette.HERO,
            fg=palette.INK,
            font=("Microsoft YaHei UI", 21, "bold"),
            wraplength=430,
            justify=tk.LEFT,
        )
        self.hero_title_label.pack(anchor="w", pady=(5, 6))
        self.hero_subtitle_label = tk.Label(
            hero_copy,
            textvariable=self.hero_subtitle_variable,
            bg=palette.HERO,
            fg=palette.MUTED,
            font=("Microsoft YaHei UI", 9),
            wraplength=430,
            justify=tk.LEFT,
        )
        self.hero_subtitle_label.pack(anchor="w")
        hero_actions = tk.Frame(hero, bg=palette.HERO)
        hero_actions.grid(row=0, column=1, sticky="e", padx=(10, 24), pady=22)
        ttk.Button(
            hero_actions,
            text="查看岗位优先队列",
            style="Candidate.Primary.TButton",
            command=lambda: self.on_navigate("pipeline"),
        ).pack(anchor="e")
        ttk.Button(
            hero_actions,
            text="刷新全局概览",
            style="Candidate.Secondary.TButton",
            command=self.refresh,
        ).pack(anchor="e", pady=(8, 0))
        hero.bind("<Configure>", self._resize_hero_copy)

        metrics = ttk.Frame(
            dashboard_content,
            style="Candidate.Root.TFrame",
        )
        metrics.pack(fill=tk.X, pady=(0, 12))
        for column in range(4):
            metrics.grid_columnconfigure(column, weight=1, uniform="metric")
        for column, (key, label, tone) in enumerate(
            (
                ("active", "在跟岗位", "blue"),
                ("ready", "准备投递", "violet"),
                ("interview", "笔试 / 面试", "green"),
                ("review", "待我确认", "amber"),
            )
        ):
            foreground, soft = self.METRIC_TONES[tone]
            card = self._card(metrics)
            card.grid(
                row=0,
                column=column,
                sticky="nsew",
                padx=(0 if column == 0 else 5, 0 if column == 3 else 5),
            )
            tk.Frame(card, bg=foreground, height=4).pack(fill=tk.X)
            metric_content = tk.Frame(card, bg=palette.SURFACE)
            metric_content.pack(fill=tk.BOTH, expand=True, padx=16, pady=13)
            heading = tk.Frame(metric_content, bg=palette.SURFACE)
            heading.pack(fill=tk.X)
            tk.Label(
                heading,
                text=label,
                bg=palette.SURFACE,
                fg=palette.MUTED,
                font=("Microsoft YaHei UI", 9, "bold"),
            ).pack(side=tk.LEFT)
            tk.Label(
                heading,
                text="●",
                bg=palette.SURFACE,
                fg=foreground,
                font=("Segoe UI", 8),
            ).pack(side=tk.RIGHT)
            value_variable = tk.StringVar(value="0")
            detail_variable = tk.StringVar()
            self.metric_value_variables[key] = value_variable
            self.metric_detail_variables[key] = detail_variable
            tk.Label(
                metric_content,
                textvariable=value_variable,
                bg=palette.SURFACE,
                fg=palette.INK,
                font=("Microsoft YaHei UI", 23, "bold"),
            ).pack(anchor="w", pady=(8, 2))
            detail_label = tk.Label(
                metric_content,
                textvariable=detail_variable,
                bg=palette.SURFACE,
                fg=palette.SUBTLE,
                font=("Microsoft YaHei UI", 8),
                wraplength=120,
                justify=tk.LEFT,
            )
            detail_label.pack(anchor="w")
            card.bind(
                "<Configure>",
                lambda event, label=detail_label: label.configure(
                    wraplength=max(90, event.width - 34)
                ),
            )
            tk.Frame(
                metric_content,
                bg=soft,
                height=3,
            ).pack(fill=tk.X, pady=(10, 0))

        main = ttk.Frame(
            dashboard_content,
            style="Candidate.Root.TFrame",
        )
        main.pack(fill=tk.BOTH, expand=True)
        main.grid_columnconfigure(0, weight=3)
        main.grid_columnconfigure(1, weight=2)
        main.grid_rowconfigure(0, weight=1)
        self.actions_card = self._card(main)
        self.actions_card.grid(
            row=0,
            column=0,
            sticky="nsew",
            padx=(0, 6),
        )
        self._section_heading(
            self.actions_card,
            "下一步优先队列",
            "按风险、流程阶段和准备价值排序",
        )
        self.actions_body = tk.Frame(
            self.actions_card,
            bg=palette.SURFACE,
        )
        self.actions_body.pack(fill=tk.BOTH, expand=True, padx=15, pady=(0, 12))

        health_card = self._card(main)
        health_card.grid(
            row=0,
            column=1,
            sticky="nsew",
            padx=(6, 0),
        )
        self._section_heading(
            health_card,
            "工作区健康度",
            "档案、证据、岗位和评估完整性",
        )
        health_body = tk.Frame(health_card, bg=palette.SURFACE)
        health_body.pack(fill=tk.BOTH, expand=True, padx=18, pady=(0, 14))
        score_row = tk.Frame(health_body, bg=palette.SURFACE)
        score_row.pack(fill=tk.X)
        tk.Label(
            score_row,
            textvariable=self.health_value_variable,
            bg=palette.SURFACE,
            fg=palette.ACCENT,
            font=("Microsoft YaHei UI", 27, "bold"),
        ).pack(side=tk.LEFT)
        tk.Label(
            score_row,
            text="/ 100",
            bg=palette.SURFACE,
            fg=palette.SUBTLE,
            font=("Microsoft YaHei UI", 9),
        ).pack(side=tk.LEFT, padx=(3, 0), pady=(11, 0))
        self.health_progress = ttk.Progressbar(
            health_body,
            mode="determinate",
            maximum=100,
            style="Candidate.Horizontal.TProgressbar",
        )
        self.health_progress.pack(fill=tk.X, pady=(4, 9))
        self.health_detail_label = tk.Label(
            health_body,
            textvariable=self.health_detail_variable,
            bg=palette.SURFACE,
            fg=palette.MUTED,
            font=("Microsoft YaHei UI", 8),
            wraplength=210,
            justify=tk.LEFT,
        )
        self.health_detail_label.pack(anchor="w")
        tk.Frame(
            health_body,
            bg=palette.LINE,
            height=1,
        ).pack(fill=tk.X, pady=11)
        self.automation_state_label = tk.Label(
            health_body,
            textvariable=self.automation_state_variable,
            bg=palette.SURFACE_SUBTLE,
            fg=palette.MUTED,
            font=("Microsoft YaHei UI", 9, "bold"),
            padx=10,
            pady=7,
            anchor="w",
        )
        self.automation_state_label.pack(fill=tk.X)
        self.automation_detail_label = tk.Label(
            health_body,
            textvariable=self.automation_detail_variable,
            bg=palette.SURFACE,
            fg=palette.SUBTLE,
            font=("Microsoft YaHei UI", 8),
            wraplength=210,
            justify=tk.LEFT,
        )
        self.automation_detail_label.pack(anchor="w", pady=(8, 0))
        self.research_detail_label = tk.Label(
            health_body,
            textvariable=self.research_detail_variable,
            bg=palette.SURFACE,
            fg=palette.MUTED,
            font=("Microsoft YaHei UI", 8),
            wraplength=210,
            justify=tk.LEFT,
        )
        self.research_detail_label.pack(anchor="w", pady=(6, 0))
        self.resume_detail_label = tk.Label(
            health_body,
            textvariable=self.resume_detail_variable,
            bg=palette.SURFACE,
            fg=palette.MUTED,
            font=("Microsoft YaHei UI", 8),
            wraplength=210,
            justify=tk.LEFT,
        )
        self.resume_detail_label.pack(anchor="w", pady=(6, 0))
        health_card.bind("<Configure>", self._resize_health_copy)

        pipeline = self._card(dashboard_content)
        pipeline.pack(fill=tk.X, pady=(12, 0))
        self._section_heading(
            pipeline,
            "求职流程分布",
            "分数表示本地岗位数量，不代表录用概率",
        )
        stage_row = tk.Frame(pipeline, bg=palette.SURFACE)
        stage_row.pack(fill=tk.X, padx=14, pady=(0, 13))
        for column, label in enumerate(
            (
                "待调研",
                "调研中",
                "准备投递",
                "已投递",
                "HR沟通",
                "笔试",
                "面试",
                "Offer",
            )
        ):
            stage_row.grid_columnconfigure(column, weight=1, uniform="stage")
            cell = tk.Frame(stage_row, bg=palette.SURFACE_SUBTLE)
            cell.grid(
                row=0,
                column=column,
                sticky="nsew",
                padx=(0 if column == 0 else 3, 0 if column == 7 else 3),
            )
            variable = tk.StringVar(value="0")
            self.stage_value_variables[label] = variable
            tk.Label(
                cell,
                textvariable=variable,
                bg=palette.SURFACE_SUBTLE,
                fg=palette.INK,
                font=("Microsoft YaHei UI", 13, "bold"),
            ).pack(pady=(8, 0))
            tk.Label(
                cell,
                text=label,
                bg=palette.SURFACE_SUBTLE,
                fg=palette.MUTED,
                font=("Microsoft YaHei UI", 7),
            ).pack(pady=(1, 8))
        self._bind_mousewheel(dashboard_content)

    def _resize_hero_copy(self, event: tk.Event) -> None:
        wraplength = max(280, event.width - 245)
        self.hero_title_label.configure(wraplength=wraplength)
        self.hero_subtitle_label.configure(wraplength=wraplength)

    def _resize_health_copy(self, event: tk.Event) -> None:
        wraplength = max(130, event.width - 38)
        self.health_detail_label.configure(wraplength=wraplength)
        self.automation_detail_label.configure(wraplength=wraplength)
        self.research_detail_label.configure(wraplength=wraplength)
        self.resume_detail_label.configure(wraplength=wraplength)

    def _bind_mousewheel(self, widget: tk.Misc) -> None:
        widget.bind("<MouseWheel>", self._on_mousewheel, add="+")
        for child in widget.winfo_children():
            self._bind_mousewheel(child)

    def _on_mousewheel(self, event: tk.Event) -> str:
        direction = -1 if event.delta > 0 else 1
        self.canvas.yview_scroll(direction, "units")
        return "break"

    @staticmethod
    def _section_heading(
        parent: tk.Misc,
        title: str,
        subtitle: str,
    ) -> None:
        palette = CandidateLightPalette
        heading = tk.Frame(parent, bg=palette.SURFACE)
        heading.pack(fill=tk.X, padx=16, pady=(14, 10))
        copy = tk.Frame(heading, bg=palette.SURFACE)
        copy.pack(side=tk.LEFT)
        tk.Label(
            copy,
            text=title,
            bg=palette.SURFACE,
            fg=palette.INK,
            font=("Microsoft YaHei UI", 11, "bold"),
        ).pack(anchor="w")
        tk.Label(
            copy,
            text=subtitle,
            bg=palette.SURFACE,
            fg=palette.SUBTLE,
            font=("Microsoft YaHei UI", 7),
        ).pack(anchor="w", pady=(2, 0))

    def _render_action(
        self,
        action: CandidateDashboardAction,
        index: int,
    ) -> None:
        palette = CandidateLightPalette
        foreground, soft = self.ACTION_TONES.get(
            action.tone,
            (palette.MUTED, palette.SURFACE_SUBTLE),
        )
        row = tk.Frame(self.actions_body, bg=palette.SURFACE)
        row.pack(fill=tk.X)
        marker = tk.Label(
            row,
            text=str(index + 1),
            width=3,
            bg=soft,
            fg=foreground,
            font=("Microsoft YaHei UI", 9, "bold"),
            padx=3,
            pady=6,
        )
        marker.pack(side=tk.LEFT, padx=(0, 10), pady=5)
        copy = tk.Frame(row, bg=palette.SURFACE)
        copy.pack(side=tk.LEFT, fill=tk.X, expand=True, pady=5)
        tk.Label(
            copy,
            text=action.title,
            bg=palette.SURFACE,
            fg=palette.INK,
            font=("Microsoft YaHei UI", 9, "bold"),
        ).pack(anchor="w")
        detail_label = tk.Label(
            copy,
            text=action.detail,
            bg=palette.SURFACE,
            fg=palette.SUBTLE,
            font=("Microsoft YaHei UI", 8),
            wraplength=260,
            justify=tk.LEFT,
        )
        detail_label.pack(anchor="w", pady=(2, 0))
        ttk.Button(
            row,
            text="打开",
            style="Candidate.Secondary.TButton",
            command=lambda target=action.target: self.on_navigate(target),
        ).pack(side=tk.RIGHT, padx=(10, 0), pady=7)
        row.bind(
            "<Configure>",
            lambda event: detail_label.configure(
                wraplength=max(120, event.width - 190)
            ),
        )
        if index < 3:
            tk.Frame(
                self.actions_body,
                bg=palette.LINE,
                height=1,
            ).pack(fill=tk.X)
        self._bind_mousewheel(row)

    def refresh(self) -> None:
        snapshot = self.snapshot_service.build()
        role_text = "、".join(snapshot.target_roles[:3]) or "尚未设置目标岗位"
        self.hero_title_variable.set(
            "今天先处理最重要的求职事项"
        )
        self.hero_subtitle_variable.set(
            f"目标方向：{role_text}。先处理人工确认与临近流程，再推进高价值岗位。"
        )
        for metric in snapshot.metrics:
            self.metric_value_variables[metric.key].set(str(metric.value))
            self.metric_detail_variables[metric.key].set(metric.detail)
        for label, value in snapshot.stage_counts:
            self.stage_value_variables[label].set(str(value))
        for child in self.actions_body.winfo_children():
            child.destroy()
        for index, action in enumerate(snapshot.actions):
            self._render_action(action, index)
        self.health_value_variable.set(str(snapshot.workspace_health))
        self.health_detail_variable.set(snapshot.health_detail)
        self.health_progress.configure(value=snapshot.workspace_health)
        self.automation_state_variable.set(snapshot.automation_state)
        self.automation_detail_variable.set(snapshot.automation_detail)
        tone_colors = {
            "positive": (
                CandidateLightPalette.SUCCESS_SOFT,
                CandidateLightPalette.SUCCESS,
            ),
            "warning": (
                CandidateLightPalette.WARNING_SOFT,
                CandidateLightPalette.WARNING,
            ),
            "muted": (
                CandidateLightPalette.SURFACE_SUBTLE,
                CandidateLightPalette.MUTED,
            ),
        }
        background, foreground = tone_colors.get(
            snapshot.automation_tone,
            tone_colors["muted"],
        )
        self.automation_state_label.configure(
            bg=background,
            fg=foreground,
        )
        self.research_detail_variable.set(
            f"企业研究覆盖 {snapshot.research_coverage} 个岗位｜"
            f"当前评估 {snapshot.current_assessment_count} 个"
        )
        self.resume_detail_variable.set(
            f"简历文档 {snapshot.resume_document_count} 份｜"
            f"已批准可用版本 {snapshot.approved_resume_count} 份"
        )
