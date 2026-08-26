from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from tkinter.scrolledtext import ScrolledText
from typing import Any

from .career_store import CareerRepository
from .opportunity_decision_dossier import (
    OpportunityDecisionDossierService,
    format_opportunity_decision_dossier,
)


def decision_dossier_header_values(
    dossier: dict[str, Any],
) -> tuple[str, str, str]:
    decision = dossier.get("decision", {})
    value_state = decision.get("valueState", {})
    confidence_state = decision.get("confidenceState", {})
    execution_state = decision.get("executionState", {})
    return (
        f"投递价值：{value_state.get('label', '待确认')}",
        f"结论可信度：{confidence_state.get('label', '待确认')}",
        f"执行状态：{execution_state.get('stage', '待确认')}",
    )


class JobDecisionDossierTab:
    """Read-only Chinese presentation for one opportunity decision dossier."""

    def __init__(self, parent: ttk.Notebook, repository: CareerRepository) -> None:
        self.repository = repository
        self.service = OpportunityDecisionDossierService(repository)
        self.frame = ttk.Frame(parent, padding=8)
        self.value_variable = tk.StringVar(value="投递价值：请选择岗位")
        self.confidence_variable = tk.StringVar(value="结论可信度：请选择岗位")
        self.execution_variable = tk.StringVar(value="执行状态：请选择岗位")
        self._build()

    def _build(self) -> None:
        summary = ttk.LabelFrame(self.frame, text="统一决策状态", padding=8)
        summary.pack(fill=tk.X, pady=(0, 8))
        ttk.Label(summary, textvariable=self.value_variable).grid(
            row=0,
            column=0,
            sticky="w",
            padx=(0, 18),
        )
        ttk.Label(summary, textvariable=self.confidence_variable).grid(
            row=0,
            column=1,
            sticky="w",
            padx=(0, 18),
        )
        ttk.Label(summary, textvariable=self.execution_variable).grid(
            row=0,
            column=2,
            sticky="w",
        )
        summary.columnconfigure(0, weight=1)
        summary.columnconfigure(1, weight=1)
        summary.columnconfigure(2, weight=1)

        actions = ttk.Frame(self.frame)
        actions.pack(fill=tk.X, pady=(0, 6))
        ttk.Button(actions, text="刷新决策档案", command=self.refresh).pack(side=tk.LEFT)
        ttk.Label(
            actions,
            text="只读取本地事实，不会投递、发送消息或点击网页。",
        ).pack(side=tk.LEFT, padx=12)

        self.text = ScrolledText(
            self.frame,
            wrap=tk.WORD,
            state=tk.DISABLED,
        )
        self.text.pack(fill=tk.BOTH, expand=True)
        self._set_text("请选择左侧岗位以生成只读决策档案。")
        self.opportunity_id = ""

    def load(self, opportunity_id: str) -> dict[str, Any]:
        self.opportunity_id = opportunity_id.strip()
        if not self.opportunity_id:
            self.clear()
            return {}
        dossier = self.service.build(self.opportunity_id)
        value, confidence, execution = decision_dossier_header_values(dossier)
        self.value_variable.set(value)
        self.confidence_variable.set(confidence)
        self.execution_variable.set(execution)
        self._set_text(format_opportunity_decision_dossier(dossier))
        return dossier

    def refresh(self) -> dict[str, Any]:
        return self.load(self.opportunity_id) if self.opportunity_id else {}

    def clear(self) -> None:
        self.opportunity_id = ""
        self.value_variable.set("投递价值：请选择岗位")
        self.confidence_variable.set("结论可信度：请选择岗位")
        self.execution_variable.set("执行状态：请选择岗位")
        self._set_text("请选择左侧岗位以生成只读决策档案。")

    def _set_text(self, value: str) -> None:
        self.text.configure(state=tk.NORMAL)
        self.text.delete("1.0", tk.END)
        self.text.insert("1.0", value)
        self.text.configure(state=tk.DISABLED)
