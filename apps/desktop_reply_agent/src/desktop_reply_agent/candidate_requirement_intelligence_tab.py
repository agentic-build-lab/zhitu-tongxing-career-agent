from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk
from tkinter.scrolledtext import ScrolledText

from .candidate_light_theme import CandidateLightPalette
from .job_requirement_ledger import JobRequirementLedgerService


class CandidateRequirementIntelligenceTab:
    """Cross-company requirement frequency and learning intelligence."""

    TIMELINE_GROUPS = (
        ("现在优先", "recommendedNow"),
        ("中期学习", "mediumTerm"),
        ("长期建设", "longTerm"),
    )

    def __init__(
        self,
        parent: tk.Misc,
        service: JobRequirementLedgerService,
    ) -> None:
        self.service = service
        self.frame = ttk.Frame(
            parent,
            style="Candidate.Root.TFrame",
            padding=8,
        )
        self.direction_variable = tk.StringVar(value="全部求职方向")
        self.status_variable = tk.StringVar(value="正在汇总岗位要求")
        self.metric_variables = {
            key: tk.StringVar(value="0")
            for key in ("jobs", "structured", "hr", "coverage")
        }
        self.direction_ids: dict[str, str] = {"全部求职方向": ""}
        self.rows_by_id: dict[str, dict[str, object]] = {}
        self._build()
        self.refresh()

    @staticmethod
    def _metric_card(
        parent: tk.Misc,
        *,
        title: str,
        variable: tk.StringVar,
        detail: str,
        accent: str,
    ) -> tk.Frame:
        palette = CandidateLightPalette
        card = tk.Frame(
            parent,
            bg=palette.SURFACE,
            highlightbackground=palette.LINE,
            highlightthickness=1,
            bd=0,
        )
        tk.Frame(card, bg=accent, height=3).pack(fill=tk.X)
        body = tk.Frame(card, bg=palette.SURFACE)
        body.pack(fill=tk.BOTH, expand=True, padx=13, pady=10)
        tk.Label(
            body,
            text=title,
            bg=palette.SURFACE,
            fg=palette.MUTED,
            font=("Microsoft YaHei UI", 8, "bold"),
        ).pack(anchor="w")
        tk.Label(
            body,
            textvariable=variable,
            bg=palette.SURFACE,
            fg=palette.INK,
            font=("Microsoft YaHei UI", 20, "bold"),
        ).pack(anchor="w", pady=(4, 1))
        tk.Label(
            body,
            text=detail,
            bg=palette.SURFACE,
            fg=palette.SUBTLE,
            font=("Microsoft YaHei UI", 7),
        ).pack(anchor="w")
        return card

    def _build(self) -> None:
        palette = CandidateLightPalette
        header = ttk.Frame(self.frame, style="Candidate.Root.TFrame")
        header.pack(fill=tk.X, pady=(0, 9))
        copy = ttk.Frame(header, style="Candidate.Root.TFrame")
        copy.pack(side=tk.LEFT)
        ttk.Label(
            copy,
            text="企业要求情报",
            style="Candidate.PageTitle.TLabel",
        ).pack(anchor="w")
        ttk.Label(
            copy,
            text="统计多个岗位和公司的共同要求，并转成学习顺序与面试准备问题。",
            style="Candidate.PageSubtitle.TLabel",
        ).pack(anchor="w", pady=(2, 0))
        ttk.Button(
            header,
            text="同步全部岗位 JD",
            style="Candidate.Secondary.TButton",
            command=self._sync_all,
        ).pack(side=tk.RIGHT)
        ttk.Button(
            header,
            text="刷新情报",
            style="Candidate.Primary.TButton",
            command=self.refresh,
        ).pack(side=tk.RIGHT, padx=(0, 8))

        filters = ttk.Frame(self.frame, style="Candidate.Root.TFrame")
        filters.pack(fill=tk.X, pady=(0, 9))
        ttk.Label(filters, text="求职方向").pack(side=tk.LEFT)
        self.direction_selector = ttk.Combobox(
            filters,
            textvariable=self.direction_variable,
            state="readonly",
            width=28,
        )
        self.direction_selector.pack(side=tk.LEFT, padx=(7, 12))
        self.direction_selector.bind(
            "<<ComboboxSelected>>",
            lambda _event: self.refresh(),
        )
        ttk.Label(
            filters,
            textvariable=self.status_variable,
            style="Candidate.Status.TLabel",
        ).pack(side=tk.RIGHT)

        metrics = ttk.Frame(self.frame, style="Candidate.Root.TFrame")
        metrics.pack(fill=tk.X, pady=(0, 9))
        metric_specs = (
            ("jobs", "在分析岗位", "仍在推进的全职岗位", palette.ACCENT),
            ("structured", "已有结构化要求", "JD 或 HR 要求可统计", palette.VIOLET),
            ("hr", "HR 原话", "已纳入频次判断", palette.WARNING),
            ("coverage", "数据覆盖率", "结构化岗位 / 在分析岗位", palette.SUCCESS),
        )
        for column, (key, title, detail, accent) in enumerate(metric_specs):
            metrics.grid_columnconfigure(column, weight=1, uniform="requirement_metric")
            card = self._metric_card(
                metrics,
                title=title,
                variable=self.metric_variables[key],
                detail=detail,
                accent=accent,
            )
            card.grid(
                row=0,
                column=column,
                sticky="nsew",
                padx=(0 if column == 0 else 4, 0 if column == 3 else 4),
            )

        pane = ttk.Panedwindow(self.frame, orient=tk.HORIZONTAL)
        pane.pack(fill=tk.BOTH, expand=True)
        list_panel = ttk.Frame(pane)
        detail_panel = ttk.Frame(pane)
        pane.add(list_panel, weight=3)
        pane.add(detail_panel, weight=2)

        self.requirement_tree = ttk.Treeview(
            list_panel,
            columns=(
                "timeline",
                "skill",
                "jobs",
                "companies",
                "frequency",
                "priority",
            ),
            show="headings",
            selectmode="browse",
        )
        for key, label, width in (
            ("timeline", "学习顺序", 78),
            ("skill", "高频要求", 155),
            ("jobs", "岗位数", 58),
            ("companies", "公司数", 58),
            ("frequency", "岗位频次", 72),
            ("priority", "综合优先级", 82),
        ):
            self.requirement_tree.heading(key, text=label)
            self.requirement_tree.column(
                key,
                width=width,
                anchor="center" if key != "skill" else "w",
            )
        self.requirement_tree.pack(fill=tk.BOTH, expand=True)
        self.requirement_tree.bind(
            "<<TreeviewSelect>>",
            self._requirement_selected,
        )

        self.detail_notebook = ttk.Notebook(detail_panel)
        self.detail_notebook.pack(fill=tk.BOTH, expand=True, padx=(8, 0))
        skill_page = ttk.Frame(self.detail_notebook, padding=6)
        market_page = ttk.Frame(self.detail_notebook, padding=6)
        self.detail_notebook.add(skill_page, text="要求与面试准备")
        self.detail_notebook.add(market_page, text="职责与硬约束")
        self.skill_detail_text = ScrolledText(
            skill_page,
            wrap=tk.WORD,
            state=tk.DISABLED,
        )
        self.skill_detail_text.pack(fill=tk.BOTH, expand=True)
        self.market_detail_text = ScrolledText(
            market_page,
            wrap=tk.WORD,
            state=tk.DISABLED,
        )
        self.market_detail_text.pack(fill=tk.BOTH, expand=True)

    @staticmethod
    def _set_text(widget: ScrolledText, text: str) -> None:
        widget.configure(state=tk.NORMAL)
        widget.delete("1.0", tk.END)
        widget.insert("1.0", text)
        widget.configure(state=tk.DISABLED)

    def _sync_all(self) -> None:
        if not messagebox.askyesno(
            "同步全部岗位要求",
            "将重新从当前岗位 JD 提取结构化要求，不会发送消息或投递简历。继续吗？",
            parent=self.frame.winfo_toplevel(),
        ):
            return
        try:
            result = self.service.sync_all()
        except (OSError, ValueError, RuntimeError) as exc:
            messagebox.showerror(
                "同步失败",
                str(exc),
                parent=self.frame.winfo_toplevel(),
            )
            return
        self.status_variable.set(
            f"已同步 {result['syncedJobs']} 个岗位、"
            f"{result['requirementCount']} 条要求"
        )
        self.refresh()

    def refresh(self) -> None:
        selected_label = self.direction_variable.get().strip() or "全部求职方向"
        direction_id = self.direction_ids.get(selected_label, "")
        try:
            report = self.service.learning_gap_report(
                limit=100,
                direction_id=direction_id,
            )
            if not direction_id:
                self.direction_ids = {"全部求职方向": ""}
                for item in report.get("directionSummaries", []):
                    if not isinstance(item, dict):
                        continue
                    label = str(item.get("direction", "")).strip()
                    identifier = str(item.get("directionId", "")).strip()
                    if label and identifier:
                        self.direction_ids[label] = identifier
                self.direction_selector.configure(
                    values=tuple(self.direction_ids),
                )
        except (OSError, ValueError, RuntimeError) as exc:
            self.status_variable.set(f"要求情报读取失败：{exc}")
            return

        jobs = int(report.get("analyzedFullTimeJobs", 0))
        structured = int(report.get("jobsWithStructuredRequirements", 0))
        self.metric_variables["jobs"].set(str(jobs))
        self.metric_variables["structured"].set(str(structured))
        self.metric_variables["hr"].set(str(int(report.get("hrMessageCount", 0))))
        self.metric_variables["coverage"].set(
            f"{round(structured / jobs * 100) if jobs else 0}%"
        )
        self.status_variable.set(str(report.get("dataWarning", "")))

        self.requirement_tree.delete(*self.requirement_tree.get_children())
        self.rows_by_id.clear()
        index = 0
        for timeline_label, report_key in self.TIMELINE_GROUPS:
            values = report.get(report_key, [])
            if not isinstance(values, list):
                continue
            for item in values:
                if not isinstance(item, dict):
                    continue
                row_id = f"requirement_{index}"
                index += 1
                self.rows_by_id[row_id] = {
                    **item,
                    "timelineLabel": timeline_label,
                }
                self.requirement_tree.insert(
                    "",
                    tk.END,
                    iid=row_id,
                    values=(
                        timeline_label,
                        item.get("skill", ""),
                        item.get("jobCount", 0),
                        item.get("companyCount", 0),
                        f"{item.get('jobFrequencyScore', 0)}%",
                        item.get("priorityScore", 0),
                    ),
                )
        market_lines = ["共同职责："]
        responsibilities = report.get("commonResponsibilities", [])
        if not responsibilities:
            market_lines.append("- 暂无足够数据")
        for item in responsibilities:
            market_lines.append(
                f"- {item['theme']}｜{item['companyCount']} 家公司｜"
                f"{'、'.join(item['companies'])}"
            )
        market_lines.append("\n需要人工核验的硬约束：")
        constraints = report.get("hardConstraints", [])
        if not constraints:
            market_lines.append("- 暂无")
        for item in constraints:
            market_lines.append(
                f"- {item['company']}｜{item['jobTitle']}\n  {item['requirement']}"
            )
        self._set_text(self.market_detail_text, "\n".join(market_lines))
        children = self.requirement_tree.get_children()
        if children:
            self.requirement_tree.selection_set(children[0])
            self.requirement_tree.focus(children[0])
            self._requirement_selected()
        else:
            self._set_text(
                self.skill_detail_text,
                "尚无可统计的能力要求。请先采集完整 JD，或同步全部岗位要求。",
            )

    def _requirement_selected(self, _event: tk.Event | None = None) -> None:
        selection = self.requirement_tree.selection()
        if not selection:
            return
        item = self.rows_by_id.get(selection[0])
        if item is None:
            return
        lines = [
            f"{item.get('skill', '未知要求')}",
            "",
            (
                f"学习顺序：{item.get('timelineLabel', '')}｜"
                f"综合优先级 {item.get('priorityScore', 0)}"
            ),
            (
                f"出现范围：{item.get('jobCount', 0)} 个岗位、"
                f"{item.get('companyCount', 0)} 家公司"
            ),
            (
                f"岗位频次：{item.get('jobFrequencyScore', 0)}%｜"
                f"公司频次：{item.get('companyFrequencyScore', 0)}%"
            ),
            f"涉及公司：{'、'.join(item.get('companies', [])) or '暂无'}",
            "",
            f"建议学习重点：\n{item.get('learningFocus', '')}",
            "",
            "企业要求证据：",
        ]
        evidence = item.get("evidence", [])
        lines.extend(f"- {value}" for value in evidence)
        lines.extend(("", "可能的面试问题："))
        questions = item.get("likelyInterviewQuestions", [])
        lines.extend(
            f"{number}. {value}"
            for number, value in enumerate(questions, start=1)
        )
        self._set_text(self.skill_detail_text, "\n".join(lines))
