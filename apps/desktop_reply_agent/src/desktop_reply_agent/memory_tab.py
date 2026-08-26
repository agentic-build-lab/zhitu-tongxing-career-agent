from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
import tkinter as tk
from tkinter import messagebox, ttk

from .config import MemorySettings
from .memory_fact_management import FactManagementService
from .memory_models import ConversationIdentity, MemoryFact, MemoryFactStatus


FACT_STATUS_LABELS = {
    MemoryFactStatus.USER_CONFIRMED: "用户已确认",
    MemoryFactStatus.INFERRED: "待确认推断",
    MemoryFactStatus.CONFLICTED: "存在冲突",
    MemoryFactStatus.EXPIRED: "已失效",
}
FACT_STATUS_BY_LABEL = {label: status for status, label in FACT_STATUS_LABELS.items()}


@dataclass(frozen=True, slots=True)
class MemoryScope:
    identity: ConversationIdentity
    default_subject_id: str
    default_scenario_id: str


class MemoryTab(ttk.Frame):
    """Inspectable long-term-memory controls for one desktop conversation."""

    def __init__(
        self,
        parent: tk.Misc,
        fact_service: FactManagementService,
        scope_provider: Callable[[], MemoryScope],
        save_settings_callback: Callable[[], object],
    ) -> None:
        super().__init__(parent, padding=10)
        self._fact_service = fact_service
        self._scope_provider = scope_provider
        self._save_settings_callback = save_settings_callback
        self._facts: dict[str, MemoryFact] = {}
        self._selected_fact_id = ""

        self.identity_variable = tk.StringVar(value="尚未选择有效会话")
        self.fact_subject_variable = tk.StringVar()
        self.fact_key_variable = tk.StringVar()
        self.fact_value_variable = tk.StringVar()
        self.fact_scenario_variable = tk.StringVar()
        self.fact_status_variable = tk.StringVar(
            value=FACT_STATUS_LABELS[MemoryFactStatus.USER_CONFIRMED]
        )
        self.fact_confidence_variable = tk.StringVar(value="1.0")
        self.fact_sensitivity_variable = tk.StringVar(value="normal")
        self.fact_valid_from_variable = tk.StringVar()
        self.fact_valid_until_variable = tk.StringVar()

        self.automatic_summary_variable = tk.BooleanVar(value=True)
        self.summary_min_episodes_variable = tk.StringVar(value="8")
        self.summary_max_characters_variable = tk.StringVar(value="1200")
        self.summary_source_limit_variable = tk.StringVar(value="40")

        self._build()

    def _build(self) -> None:
        identity_frame = ttk.LabelFrame(self, text="当前记忆边界", padding=8)
        identity_frame.pack(fill=tk.X)
        ttk.Label(
            identity_frame,
            textvariable=self.identity_variable,
            wraplength=780,
        ).pack(side=tk.LEFT, fill=tk.X, expand=True)
        ttk.Button(identity_frame, text="刷新事实", command=self.refresh).pack(side=tk.RIGHT)

        ttk.Label(
            self,
            text=(
                "记忆按平台、账号、会话和联系人四层隔离。只有“用户已确认”的事实会提供给模型；"
                "推断、冲突和失效内容只保留作审计。"
            ),
            foreground="#705000",
            wraplength=900,
        ).pack(fill=tk.X, pady=(8, 6))

        table_frame = ttk.LabelFrame(self, text="长期事实", padding=6)
        table_frame.pack(fill=tk.BOTH, expand=True)
        columns = (
            "subject",
            "fact_key",
            "fact_value",
            "status",
            "scenario",
            "sensitivity",
            "valid_until",
            "updated_at",
        )
        self.fact_tree = ttk.Treeview(
            table_frame,
            columns=columns,
            show="headings",
            height=9,
            selectmode="browse",
        )
        headings = {
            "subject": "主体",
            "fact_key": "事实键",
            "fact_value": "事实值",
            "status": "状态",
            "scenario": "场景",
            "sensitivity": "敏感度",
            "valid_until": "有效至",
            "updated_at": "更新时间",
        }
        widths = {
            "subject": 100,
            "fact_key": 120,
            "fact_value": 250,
            "status": 90,
            "scenario": 100,
            "sensitivity": 70,
            "valid_until": 125,
            "updated_at": 135,
        }
        for column in columns:
            self.fact_tree.heading(column, text=headings[column])
            self.fact_tree.column(column, width=widths[column], minwidth=60)
        vertical_scrollbar = ttk.Scrollbar(
            table_frame,
            orient=tk.VERTICAL,
            command=self.fact_tree.yview,
        )
        horizontal_scrollbar = ttk.Scrollbar(
            table_frame,
            orient=tk.HORIZONTAL,
            command=self.fact_tree.xview,
        )
        self.fact_tree.configure(
            yscrollcommand=vertical_scrollbar.set,
            xscrollcommand=horizontal_scrollbar.set,
        )
        self.fact_tree.grid(row=0, column=0, sticky="nsew")
        vertical_scrollbar.grid(row=0, column=1, sticky="ns")
        horizontal_scrollbar.grid(row=1, column=0, sticky="ew")
        table_frame.rowconfigure(0, weight=1)
        table_frame.columnconfigure(0, weight=1)
        self.fact_tree.bind("<<TreeviewSelect>>", self._fact_selected)

        editor = ttk.LabelFrame(self, text="新增或修正事实", padding=8)
        editor.pack(fill=tk.X, pady=(8, 0))
        self._labeled_entry(editor, "事实主体", self.fact_subject_variable, 0, 0, 22)
        self._labeled_entry(editor, "事实键", self.fact_key_variable, 0, 2, 22)
        self._labeled_entry(editor, "事实值", self.fact_value_variable, 1, 0, 70, columnspan=3)
        self._labeled_entry(editor, "场景", self.fact_scenario_variable, 2, 0, 22)

        ttk.Label(editor, text="状态").grid(row=2, column=2, sticky="w", padx=(12, 4), pady=3)
        ttk.Combobox(
            editor,
            textvariable=self.fact_status_variable,
            values=tuple(FACT_STATUS_BY_LABEL),
            state="readonly",
            width=16,
        ).grid(row=2, column=3, sticky="w", pady=3)
        self._labeled_entry(editor, "置信度", self.fact_confidence_variable, 2, 4, 8)

        ttk.Label(editor, text="敏感度").grid(row=3, column=0, sticky="w", pady=3)
        ttk.Combobox(
            editor,
            textvariable=self.fact_sensitivity_variable,
            values=("normal", "sensitive", "restricted"),
            width=19,
        ).grid(row=3, column=1, sticky="w", padx=(4, 12), pady=3)
        self._labeled_entry(
            editor,
            "有效起始（ISO，可空）",
            self.fact_valid_from_variable,
            3,
            2,
            25,
        )
        self._labeled_entry(
            editor,
            "有效截止（ISO，可空）",
            self.fact_valid_until_variable,
            3,
            4,
            25,
        )
        editor.columnconfigure(1, weight=1)
        editor.columnconfigure(3, weight=1)

        actions = ttk.Frame(editor)
        actions.grid(row=4, column=0, columnspan=6, sticky="ew", pady=(7, 0))
        ttk.Button(actions, text="新建", command=self.new_fact).pack(side=tk.LEFT)
        ttk.Button(actions, text="保存事实", command=self._save_fact).pack(side=tk.LEFT, padx=5)
        ttk.Button(actions, text="确认为真", command=self._confirm_fact).pack(side=tk.LEFT, padx=5)
        ttk.Button(actions, text="标记冲突", command=self._conflict_fact).pack(side=tk.LEFT, padx=5)
        ttk.Button(actions, text="标记失效", command=self._expire_fact).pack(side=tk.LEFT, padx=5)
        ttk.Button(actions, text="删除", command=self._delete_fact).pack(side=tk.RIGHT)

        summary_frame = ttk.LabelFrame(self, text="滚动摘要", padding=8)
        summary_frame.pack(fill=tk.X, pady=(8, 0))
        ttk.Checkbutton(
            summary_frame,
            text="每次成功发送后，在后台按阈值更新本地滚动摘要",
            variable=self.automatic_summary_variable,
        ).grid(row=0, column=0, columnspan=4, sticky="w")
        self._labeled_entry(
            summary_frame,
            "新增事件触发数",
            self.summary_min_episodes_variable,
            1,
            0,
            8,
        )
        self._labeled_entry(
            summary_frame,
            "摘要最大字符",
            self.summary_max_characters_variable,
            1,
            2,
            10,
        )
        self._labeled_entry(
            summary_frame,
            "扫描事件上限",
            self.summary_source_limit_variable,
            1,
            4,
            10,
        )
        ttk.Label(
            summary_frame,
            text="摘要是可追溯的对话压缩，不会自动升级为个人事实。配置修改后请保存。",
            foreground="#666666",
        ).grid(row=2, column=0, columnspan=5, sticky="w", pady=(5, 0))
        ttk.Button(
            summary_frame,
            text="保存记忆配置",
            command=self._save_settings_callback,
        ).grid(row=0, column=5, sticky="e", padx=(12, 0))

    @staticmethod
    def _labeled_entry(
        parent: ttk.Frame,
        label: str,
        variable: tk.Variable,
        row: int,
        column: int,
        width: int,
        *,
        columnspan: int = 1,
    ) -> None:
        ttk.Label(parent, text=label).grid(
            row=row,
            column=column,
            sticky="w",
            padx=((12 if column else 0), 4),
            pady=3,
        )
        ttk.Entry(parent, textvariable=variable, width=width).grid(
            row=row,
            column=column + 1,
            columnspan=columnspan,
            sticky="ew" if columnspan > 1 else "w",
            pady=3,
        )

    def load_settings(self, settings: MemorySettings) -> None:
        self.automatic_summary_variable.set(settings.automatic_summary_enabled)
        self.summary_min_episodes_variable.set(str(settings.summary_min_new_episodes))
        self.summary_max_characters_variable.set(str(settings.summary_max_characters))
        self.summary_source_limit_variable.set(str(settings.summary_source_episode_limit))

    def apply_settings(
        self,
        base: MemorySettings,
        *,
        context_token_budget: int,
    ) -> MemorySettings:
        return MemorySettings(
            context_token_budget=context_token_budget,
            fact_limit=base.fact_limit,
            episode_limit=base.episode_limit,
            style_example_limit=base.style_example_limit,
            automatic_summary_enabled=self.automatic_summary_variable.get(),
            summary_min_new_episodes=int(self.summary_min_episodes_variable.get()),
            summary_max_characters=int(self.summary_max_characters_variable.get()),
            summary_source_episode_limit=int(self.summary_source_limit_variable.get()),
        )

    def refresh(self, *, show_error: bool = True) -> None:
        try:
            scope = self._scope_provider()
            facts = self._fact_service.list_all(scope.identity, limit=1000)
        except Exception as exc:
            self.identity_variable.set(f"当前会话无法读取：{exc}")
            if show_error:
                messagebox.showerror("无法读取长期记忆", str(exc), parent=self)
            return

        identity = scope.identity
        self.identity_variable.set(
            f"{identity.channel_type} / 账号 {identity.channel_account_id} / "
            f"会话 {identity.conversation_id} / 联系人 {identity.participant_id}"
        )
        self._facts = {fact.fact_id: fact for fact in facts}
        selected_id = self._selected_fact_id
        self.fact_tree.delete(*self.fact_tree.get_children())
        for fact in facts:
            self.fact_tree.insert(
                "",
                tk.END,
                iid=fact.fact_id,
                values=(
                    fact.subject_id,
                    fact.fact_key,
                    self._single_line(fact.fact_value, 80),
                    FACT_STATUS_LABELS[fact.status],
                    fact.scenario_id,
                    fact.sensitivity,
                    self._short_timestamp(fact.valid_until),
                    self._short_timestamp(fact.updated_at),
                ),
            )
        if selected_id in self._facts:
            self.fact_tree.selection_set(selected_id)
            self.fact_tree.see(selected_id)
        elif selected_id:
            self.new_fact()

    def new_fact(self) -> None:
        self._selected_fact_id = ""
        selection = self.fact_tree.selection()
        if selection:
            self.fact_tree.selection_remove(*selection)
        try:
            scope = self._scope_provider()
            subject_id = scope.default_subject_id
            scenario_id = scope.default_scenario_id
        except Exception:
            subject_id = ""
            scenario_id = ""
        self.fact_subject_variable.set(subject_id)
        self.fact_key_variable.set("")
        self.fact_value_variable.set("")
        self.fact_scenario_variable.set(scenario_id)
        self.fact_status_variable.set(
            FACT_STATUS_LABELS[MemoryFactStatus.USER_CONFIRMED]
        )
        self.fact_confidence_variable.set("1.0")
        self.fact_sensitivity_variable.set("normal")
        self.fact_valid_from_variable.set("")
        self.fact_valid_until_variable.set("")

    def _fact_selected(self, _event: object = None) -> None:
        selection = self.fact_tree.selection()
        if not selection:
            return
        fact_id = selection[0]
        fact = self._facts.get(fact_id)
        if fact is None:
            return
        self._selected_fact_id = fact_id
        self.fact_subject_variable.set(fact.subject_id)
        self.fact_key_variable.set(fact.fact_key)
        self.fact_value_variable.set(fact.fact_value)
        self.fact_scenario_variable.set(fact.scenario_id)
        self.fact_status_variable.set(FACT_STATUS_LABELS[fact.status])
        self.fact_confidence_variable.set(str(fact.confidence))
        self.fact_sensitivity_variable.set(fact.sensitivity)
        self.fact_valid_from_variable.set(fact.valid_from)
        self.fact_valid_until_variable.set(fact.valid_until)

    def _save_fact(self) -> None:
        try:
            scope = self._scope_provider()
            values = {
                "subject_id": self.fact_subject_variable.get(),
                "fact_key": self.fact_key_variable.get(),
                "fact_value": self.fact_value_variable.get(),
                "scenario_id": self.fact_scenario_variable.get(),
                "confidence": float(self.fact_confidence_variable.get()),
                "status": FACT_STATUS_BY_LABEL[self.fact_status_variable.get()],
                "valid_from": self.fact_valid_from_variable.get(),
                "valid_until": self.fact_valid_until_variable.get(),
                "sensitivity": self.fact_sensitivity_variable.get(),
                "source_reference": "desktop-memory-tab",
            }
            if self._selected_fact_id:
                fact = self._fact_service.update(
                    scope.identity,
                    self._selected_fact_id,
                    **values,
                )
            else:
                fact = self._fact_service.create(scope.identity, **values)
            self._selected_fact_id = fact.fact_id
            self.refresh(show_error=False)
        except Exception as exc:
            messagebox.showerror("事实无法保存", str(exc), parent=self)

    def _selected_id_or_warn(self) -> str:
        if self._selected_fact_id:
            return self._selected_fact_id
        messagebox.showwarning("尚未选择事实", "请先从列表中选择一条事实。", parent=self)
        return ""

    def _confirm_fact(self) -> None:
        self._mutate_selected("confirm")

    def _conflict_fact(self) -> None:
        self._mutate_selected("mark_conflicted")

    def _expire_fact(self) -> None:
        self._mutate_selected("expire")

    def _mutate_selected(self, operation_name: str) -> None:
        fact_id = self._selected_id_or_warn()
        if not fact_id:
            return
        try:
            scope = self._scope_provider()
            operation = getattr(self._fact_service, operation_name)
            operation(
                scope.identity,
                fact_id,
                source_reference="desktop-memory-tab",
            )
            self.refresh(show_error=False)
        except Exception as exc:
            messagebox.showerror("事实状态无法更新", str(exc), parent=self)

    def _delete_fact(self) -> None:
        fact_id = self._selected_id_or_warn()
        if not fact_id:
            return
        fact = self._facts.get(fact_id)
        label = f"{fact.fact_key}：{fact.fact_value}" if fact else fact_id
        if not messagebox.askyesno(
            "确认删除事实",
            f"确定永久删除“{label}”吗？",
            parent=self,
        ):
            return
        try:
            scope = self._scope_provider()
            if not self._fact_service.delete(scope.identity, fact_id):
                raise LookupError("事实不存在或不属于当前会话")
            self._selected_fact_id = ""
            self.new_fact()
            self.refresh(show_error=False)
        except Exception as exc:
            messagebox.showerror("事实无法删除", str(exc), parent=self)

    @staticmethod
    def _single_line(value: str, limit: int) -> str:
        normalized = " ".join(value.split())
        if len(normalized) <= limit:
            return normalized
        return f"{normalized[: limit - 1]}…"

    @staticmethod
    def _short_timestamp(value: str) -> str:
        if not value:
            return ""
        return value.replace("T", " ")[:19]
