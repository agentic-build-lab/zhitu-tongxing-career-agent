from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Callable

from .safety_status import RuntimeSafetyState, SafetyStatusReader, SafetyStatusSnapshot


LEVEL_LABELS = {
    "safe": "正常",
    "attention": "注意",
    "danger": "阻断",
}


class SafetyOverviewTab:
    """Always-visible local safety summary; it never starts external services."""

    REFRESH_INTERVAL_MS = 10_000

    def __init__(
        self,
        parent: ttk.Notebook,
        reader: SafetyStatusReader,
        runtime_state_provider: Callable[[], RuntimeSafetyState],
        create_diagnostic_bundle: Callable[[], None] | None = None,
    ) -> None:
        self.frame = ttk.Frame(parent, padding=12)
        self.reader = reader
        self.runtime_state_provider = runtime_state_provider
        self.create_diagnostic_bundle = create_diagnostic_bundle
        self.snapshot: SafetyStatusSnapshot | None = None
        self._after_id: str | None = None
        self.summary_variable = tk.StringVar(value="正在读取本地安全状态…")
        self.updated_variable = tk.StringVar(value="")
        self.detail_variable = tk.StringVar(value="请选择一项查看详情。")
        self._build()
        self.frame.bind("<Destroy>", self._destroyed, add="+")
        self.refresh()

    def _build(self) -> None:
        header = ttk.Frame(self.frame)
        header.pack(fill=tk.X, pady=(0, 8))
        ttk.Label(header, text="安全总览", style="Heading.TLabel").pack(side=tk.LEFT)
        ttk.Label(header, textvariable=self.summary_variable).pack(side=tk.LEFT, padx=16)
        ttk.Button(header, text="立即刷新", command=self.refresh).pack(side=tk.RIGHT)
        if self.create_diagnostic_bundle is not None:
            ttk.Button(
                header,
                text="生成脱敏诊断包",
                command=self.create_diagnostic_bundle,
            ).pack(side=tk.RIGHT, padx=6)

        ttk.Label(
            self.frame,
            text=(
                "本页只读取本地配置、凭据布尔状态和 SQLite 健康信息；"
                "不会联网，不会启动 Codex/MCP、浏览器或桌面控制器。"
            ),
            foreground="#555555",
            wraplength=980,
        ).pack(fill=tk.X, pady=(0, 8))

        self.tree = ttk.Treeview(
            self.frame,
            columns=("state", "summary"),
            show="tree headings",
            height=10,
        )
        self.tree.heading("#0", text="安全项目")
        self.tree.heading("state", text="状态")
        self.tree.heading("summary", text="结论")
        self.tree.column("#0", width=190, stretch=False)
        self.tree.column("state", width=80, anchor=tk.CENTER, stretch=False)
        self.tree.column("summary", width=650, stretch=True)
        self.tree.tag_configure("safe", foreground="#14753d")
        self.tree.tag_configure("attention", foreground="#9a5b00")
        self.tree.tag_configure("danger", foreground="#b42318")
        self.tree.bind("<<TreeviewSelect>>", self._selection_changed)
        self.tree.pack(fill=tk.BOTH, expand=True)

        detail_frame = ttk.LabelFrame(self.frame, text="本地检查详情", padding=8)
        detail_frame.pack(fill=tk.X, pady=(10, 0))
        ttk.Label(
            detail_frame,
            textvariable=self.detail_variable,
            justify=tk.LEFT,
            wraplength=980,
        ).pack(fill=tk.X)
        ttk.Label(
            self.frame,
            textvariable=self.updated_variable,
            foreground="#666666",
        ).pack(anchor=tk.E, pady=(6, 0))

    def refresh(self) -> None:
        if self._after_id is not None:
            try:
                self.frame.after_cancel(self._after_id)
            except tk.TclError:
                pass
            self._after_id = None
        try:
            runtime = self.runtime_state_provider()
        except Exception:
            runtime = RuntimeSafetyState()
        snapshot = self.reader.collect(runtime)
        self.snapshot = snapshot
        selected = self.tree.selection()
        selected_id = selected[0] if selected else ""
        self.tree.delete(*self.tree.get_children())
        for item in snapshot.items:
            self.tree.insert(
                "",
                tk.END,
                iid=item.item_id,
                text=item.title,
                values=(LEVEL_LABELS[item.level], item.summary),
                tags=(item.level,),
            )
        if selected_id and self.tree.exists(selected_id):
            self.tree.selection_set(selected_id)
            self._show_details(selected_id)
        elif snapshot.items:
            first_id = snapshot.items[0].item_id
            self.tree.selection_set(first_id)
            self._show_details(first_id)
        summary_text = {
            "safe": "所有已验证边界正常",
            "attention": "安全边界仍锁定；有项目需要确认",
            "danger": "发现阻断项，请勿进入真实平台测试",
        }[snapshot.overall_level]
        self.summary_variable.set(summary_text)
        self.updated_variable.set(f"最近刷新：{snapshot.generated_at}")
        try:
            self._after_id = self.frame.after(self.REFRESH_INTERVAL_MS, self.refresh)
        except tk.TclError:
            self._after_id = None

    def _selection_changed(self, _event=None) -> None:
        selection = self.tree.selection()
        if selection:
            self._show_details(selection[0])

    def _show_details(self, item_id: str) -> None:
        if self.snapshot is None:
            return
        try:
            item = self.snapshot.item(item_id)
        except KeyError:
            return
        lines = [item.summary, *item.details]
        self.detail_variable.set("\n".join(f"• {line}" for line in lines if line))

    def _destroyed(self, event) -> None:
        if event.widget is not self.frame or self._after_id is None:
            return
        try:
            self.frame.after_cancel(self._after_id)
        except tk.TclError:
            pass
        self._after_id = None
