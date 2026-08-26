from __future__ import annotations

import tkinter as tk
from pathlib import Path
import sqlite3
from tkinter import filedialog, messagebox, ttk
from tkinter.scrolledtext import ScrolledText
from typing import Callable

from candidate_platform_plugins import (
    PlatformPlugin,
    PlatformPluginRegistry,
    PlatformPluginValidationError,
)

from .candidate_light_theme import CandidateLightPalette
from .candidate_platform_capability_models import CandidatePlatformCapabilityState
from .candidate_platform_capability_repository import (
    CandidatePlatformCapabilityRepository,
)
from .candidate_platform_capability_service import (
    CandidatePlatformCapabilityService,
)


CAPABILITY_LABELS = {
    "collect_jobs": "采集岗位",
    "fill_application": "预填申请",
    "upload_resume": "选择简历",
    "contact_hr": "准备 HR 沟通",
}

PLUGIN_PLATFORM_IDS = {
    "boss_jobs_candidate": "boss_jobs",
}

PLUGIN_CAPABILITY_OPERATIONS = {
    "collect_jobs": ("search", "detail"),
    "fill_application": ("application_prefill_preview",),
    "upload_resume": ("application_prefill_preview",),
    "contact_hr": ("inbox", "conversation_target", "reply_preview"),
}

CAPABILITY_STATE_ONLY_PREFIX = "__capability_state__::"


class CandidatePlatformCenterTab:
    """Domestic platform connector inventory and capability boundary."""

    GENERIC_ID = "__generic_structured_job_page__"

    def __init__(
        self,
        parent: tk.Misc,
        *,
        on_open_collector: Callable[[], None],
        registry: PlatformPluginRegistry | None = None,
        capability_service: CandidatePlatformCapabilityService | None = None,
        capability_repository: CandidatePlatformCapabilityRepository | None = None,
    ) -> None:
        if capability_service is not None and capability_repository is not None:
            raise ValueError(
                "inject either capability_service or capability_repository, not both"
            )
        self.registry = registry or PlatformPluginRegistry()
        self.capability_service = capability_service or (
            CandidatePlatformCapabilityService(capability_repository)
            if capability_repository is not None
            else None
        )
        self.on_open_collector = on_open_collector
        self.frame = ttk.Frame(
            parent,
            style="Candidate.Root.TFrame",
            padding=8,
        )
        self.status_variable = tk.StringVar(value="正在读取平台连接器")
        self.plugins_by_id: dict[str, PlatformPlugin] = {}
        self.capability_states_by_id: dict[str, CandidatePlatformCapabilityState] = {}
        self.capability_truth_error = ""
        self._build()
        self.refresh()

    def _build(self) -> None:
        palette = CandidateLightPalette
        header = ttk.Frame(self.frame, style="Candidate.Root.TFrame")
        header.pack(fill=tk.X, pady=(0, 9))
        copy = ttk.Frame(header, style="Candidate.Root.TFrame")
        copy.pack(side=tk.LEFT)
        ttk.Label(
            copy,
            text="平台连接中心",
            style="Candidate.PageTitle.TLabel",
        ).pack(anchor="w")
        ttk.Label(
            copy,
            text="统一展示连接器声明与 v21 运行证据；YAML enabled 只是一项声明提示，不代表平台可用。",
            style="Candidate.PageSubtitle.TLabel",
        ).pack(anchor="w", pady=(2, 0))
        ttk.Button(
            header,
            text="打开岗位采集",
            style="Candidate.Primary.TButton",
            command=self.on_open_collector,
        ).pack(side=tk.RIGHT)
        ttk.Button(
            header,
            text="导入平台插件",
            style="Candidate.Secondary.TButton",
            command=self._import_plugin,
        ).pack(side=tk.RIGHT, padx=(0, 8))

        summary = tk.Frame(
            self.frame,
            bg=palette.HERO,
            highlightbackground=palette.LINE,
            highlightthickness=1,
            bd=0,
        )
        summary.pack(fill=tk.X, pady=(0, 9))
        tk.Label(
            summary,
            textvariable=self.status_variable,
            bg=palette.HERO,
            fg=palette.INK,
            font=("Microsoft YaHei UI", 10, "bold"),
        ).pack(anchor="w", padx=14, pady=(11, 3))
        tk.Label(
            summary,
            text=(
                "平台插件只声明允许域名、采集与预填步骤；最终投递和发送仍由统一执行器处理。"
                "新增平台不需要复制整套求职业务逻辑。"
            ),
            bg=palette.HERO,
            fg=palette.MUTED,
            font=("Microsoft YaHei UI", 8),
            wraplength=980,
            justify=tk.LEFT,
        ).pack(anchor="w", padx=14, pady=(0, 11))

        pane = ttk.Panedwindow(self.frame, orient=tk.HORIZONTAL)
        pane.pack(fill=tk.BOTH, expand=True)
        list_panel = ttk.Frame(pane)
        detail_panel = ttk.Frame(pane)
        pane.add(list_panel, weight=3)
        pane.add(detail_panel, weight=2)

        self.plugin_tree = ttk.Treeview(
            list_panel,
            columns=("status", "platform", "type", "capabilities", "version"),
            show="headings",
            selectmode="browse",
        )
        for key, label, width in (
            ("status", "能力真值", 138),
            ("platform", "平台/连接器", 180),
            ("type", "来源", 78),
            ("capabilities", "能力", 300),
            ("version", "版本", 72),
        ):
            self.plugin_tree.heading(key, text=label)
            self.plugin_tree.column(key, width=width)
        self.plugin_tree.pack(fill=tk.BOTH, expand=True)
        self.plugin_tree.bind("<<TreeviewSelect>>", self._plugin_selected)

        actions = ttk.Frame(list_panel)
        actions.pack(fill=tk.X, pady=(7, 0))
        ttk.Button(
            actions,
            text="刷新",
            command=self.refresh,
        ).pack(side=tk.LEFT)
        self.toggle_button = ttk.Button(
            actions,
            text="切换 YAML 声明提示",
            command=self._toggle_selected,
        )
        self.toggle_button.pack(side=tk.LEFT, padx=7)

        detail_group = ttk.LabelFrame(
            detail_panel,
            text="连接器能力与边界",
            padding=6,
        )
        detail_group.pack(fill=tk.BOTH, expand=True, padx=(8, 0))
        self.detail_text = ScrolledText(
            detail_group,
            wrap=tk.WORD,
            state=tk.DISABLED,
        )
        self.detail_text.pack(fill=tk.BOTH, expand=True)

    @staticmethod
    def _set_text(widget: ScrolledText, value: str) -> None:
        widget.configure(state=tk.NORMAL)
        widget.delete("1.0", tk.END)
        widget.insert("1.0", value)
        widget.configure(state=tk.DISABLED)

    @staticmethod
    def _capability_text(plugin: PlatformPlugin) -> str:
        return "、".join(
            CAPABILITY_LABELS.get(value, value)
            for value in plugin.capabilities
        )

    @staticmethod
    def _platform_id(plugin: PlatformPlugin) -> str:
        return PLUGIN_PLATFORM_IDS.get(plugin.name, plugin.name)

    @staticmethod
    def _declared_operations(plugin: PlatformPlugin) -> tuple[str, ...]:
        operations: set[str] = set()
        if plugin.requires_login:
            operations.add("login_status")
        for capability in plugin.capabilities:
            operations.update(PLUGIN_CAPABILITY_OPERATIONS.get(capability, ()))
        return tuple(sorted(operations))

    @staticmethod
    def _yes_no(value: bool) -> str:
        return "是" if value else "否"

    @staticmethod
    def _truth_status(
        state: CandidatePlatformCapabilityState | None,
    ) -> str:
        if state is None:
            return "仅声明 · 未安装"
        if state.risk_paused:
            return "风控暂停"
        if not state.declared:
            return "未声明"
        if not state.installed:
            return "仅声明 · 未安装"
        if not state.logged_in:
            return "已安装 · 未登录"
        if not state.tested:
            return "已登录 · 未实测"
        if state.available:
            return "只读实测通过"
        return "实测不完整 · 不可用"

    def _truth_lines(
        self,
        *,
        state: CandidatePlatformCapabilityState | None,
        yaml_enabled_hint: bool | None,
    ) -> list[str]:
        if state is None:
            yaml_label = (
                "未提供"
                if yaml_enabled_hint is None
                else self._yes_no(yaml_enabled_hint)
            )
            return [
                "能力真值（v21）：仅声明 · 未安装",
                "declared / 已声明：是（来自插件清单）",
                f"YAML enabled 提示：{yaml_label}（不代表可用）",
                "installed / 已安装：否（无 v21 安装证据）",
                "logged_in / 已登录：否",
                "tested / 已实测：否",
                "read_only / 只读边界：是（仅声明约束，尚未实测）",
                "prefill / 预填预览：否",
                "communication / 沟通预览：否",
                "risk_paused / 风控暂停：否",
                "last_success / 最近成功：无",
                "external_writes / 外部写入：关闭",
            ]
        return [
            f"能力真值（v21）：{self._truth_status(state)}",
            f"declared / 已声明：{self._yes_no(state.declared)}",
            (
                "YAML enabled 提示："
                f"{self._yes_no(state.declaration_enabled_hint)}（不代表可用）"
            ),
            f"installed / 已安装：{self._yes_no(state.installed)}",
            f"logged_in / 已登录：{self._yes_no(state.logged_in)}",
            f"tested / 已实测：{self._yes_no(state.tested)}",
            f"read_only / 只读：{self._yes_no(state.read_only)}",
            f"prefill / 预填预览：{self._yes_no(state.prefill)}",
            f"communication / 沟通预览：{self._yes_no(state.communication)}",
            f"risk_paused / 风控暂停：{self._yes_no(state.risk_paused)}",
            f"last_success / 最近成功：{state.last_success_at or '无'}",
            f"last_error / 最近错误：{state.last_error_code or '无'}",
            f"revision / 证据修订：{state.revision}",
            f"connector_version / 连接器版本：{state.connector_version}",
            "external_writes / 外部写入：关闭",
        ]

    def _reload_capability_truth(self) -> None:
        self.capability_states_by_id = {}
        self.capability_truth_error = ""
        if self.capability_service is None:
            return
        try:
            states = self.capability_service.repository.list_states()
        except (OSError, RuntimeError, ValueError, sqlite3.Error) as exc:
            self.capability_truth_error = str(exc)
            return
        self.capability_states_by_id = {
            state.platform_id: state
            for state in states
        }

    def _record_manifest_declaration(
        self,
        plugin: PlatformPlugin,
    ) -> CandidatePlatformCapabilityState | None:
        if self.capability_service is None:
            return None
        operations = self._declared_operations(plugin)
        if not operations:
            raise ValueError("plugin declaration does not map to platform operations")
        return self.capability_service.declare_from_manifest(
            platform_id=self._platform_id(plugin),
            connector_version=plugin.version,
            declared_capabilities=operations,
            yaml_enabled_hint=plugin.enabled,
        )

    def refresh(self) -> None:
        self.registry.reload()
        self._reload_capability_truth()
        plugins = self.registry.get_all()
        self.plugins_by_id = {plugin.name: plugin for plugin in plugins}
        self.plugin_tree.delete(*self.plugin_tree.get_children())
        for plugin in plugins:
            platform_id = self._platform_id(plugin)
            state = self.capability_states_by_id.get(platform_id)
            self.plugin_tree.insert(
                "",
                tk.END,
                iid=plugin.name,
                values=(
                    self._truth_status(state),
                    plugin.display_name,
                    "内置" if plugin.is_builtin else "第三方",
                    self._capability_text(plugin),
                    plugin.version,
                ),
            )
        represented_platform_ids = {
            self._platform_id(plugin)
            for plugin in plugins
        }
        for platform_id, state in self.capability_states_by_id.items():
            if platform_id in represented_platform_ids:
                continue
            self.plugin_tree.insert(
                "",
                tk.END,
                iid=f"{CAPABILITY_STATE_ONLY_PREFIX}{platform_id}",
                values=(
                    self._truth_status(state),
                    platform_id,
                    "v21 运行登记",
                    "、".join(state.declared_capabilities),
                    state.connector_version,
                ),
            )
        self.plugin_tree.insert(
            "",
            tk.END,
            iid=self.GENERIC_ID,
            values=(
                "通用入口 · 未实测",
                "通用结构化招聘网页",
                "通用",
                "读取公开 JobPosting 数据",
                "内置",
            ),
        )
        state_only_count = len(
            set(self.capability_states_by_id) - represented_platform_ids
        )
        installed = sum(
            state.installed
            for state in self.capability_states_by_id.values()
        )
        tested = sum(state.tested for state in self.capability_states_by_id.values())
        risk_paused = sum(
            state.risk_paused
            for state in self.capability_states_by_id.values()
        )
        community = sum(not item.is_builtin for item in plugins)
        warning_text = (
            f"｜{len(self.registry.warnings)} 条插件警告"
            if self.registry.warnings
            else ""
        )
        self.status_variable.set(
            f"已识别 {len(plugins) + state_only_count + 1} 个连接器｜"
            f"{len(plugins)} 个清单声明｜{installed} 个已安装｜"
            f"{tested} 个已实测｜{risk_paused} 个风控暂停｜"
            f"{community} 个第三方插件"
            f"{warning_text}"
            + ("｜v21 真值读取失败" if self.capability_truth_error else "")
        )
        children = self.plugin_tree.get_children()
        if children:
            self.plugin_tree.selection_set(children[0])
            self.plugin_tree.focus(children[0])
            self._plugin_selected()

    def _plugin_selected(self, _event: tk.Event | None = None) -> None:
        selection = self.plugin_tree.selection()
        if not selection:
            return
        identifier = selection[0]
        if identifier == self.GENERIC_ID:
            self.toggle_button.configure(state=tk.DISABLED)
            self._set_text(
                self.detail_text,
                (
                    "通用结构化招聘网页\n\n"
                    "用途：读取企业招聘官网或岗位详情页中的公开 JobPosting 结构化数据。\n"
                    "状态：通用入口，尚无特定平台运行实测证据；不显示为可用。\n"
                    "能力边界：只尝试读取公开岗位结构，不代表登录或平台连接能力。\n"
                    "限制：不声明登录、简历上传、HR沟通或最终投递能力。\n\n"
                    "适合尚未制作专属插件的平台，也可作为未来平台接入的降级通道。"
                ),
            )
            return
        if identifier.startswith(CAPABILITY_STATE_ONLY_PREFIX):
            self.toggle_button.configure(state=tk.DISABLED)
            platform_id = identifier.removeprefix(CAPABILITY_STATE_ONLY_PREFIX)
            state = self.capability_states_by_id.get(platform_id)
            if state is None:
                return
            self._set_text(
                self.detail_text,
                "\n".join(
                    [
                        platform_id,
                        "",
                        "该平台来自 v21 运行登记，当前没有对应 YAML 插件清单。",
                        "",
                        *self._truth_lines(state=state, yaml_enabled_hint=None),
                    ]
                ),
            )
            return
        plugin = self.plugins_by_id.get(identifier)
        if plugin is None:
            return
        self.toggle_button.configure(state=tk.NORMAL)
        platform_id = self._platform_id(plugin)
        state = self.capability_states_by_id.get(platform_id)
        warnings = "\n".join(f"- {value}" for value in self.registry.warnings)
        lines = [
            plugin.display_name,
            "",
            f"插件名：{plugin.name}",
            f"版本：{plugin.version}",
            f"作者：{plugin.author}",
            f"平台标识：{platform_id}",
            f"能力状态：{self._truth_status(state)}",
            (
                "YAML enabled："
                f"{self._yes_no(plugin.enabled)}（仅声明提示，不代表已安装、已登录或可用）"
            ),
            f"来源：{'系统内置' if plugin.is_builtin else '第三方导入'}",
            f"适用地区：{'、'.join(plugin.countries)}",
            f"允许域名：{'、'.join(plugin.allowed_domains)}",
            f"需要登录：{'是' if plugin.requires_login else '否'}",
            f"能力：{self._capability_text(plugin)}",
            "",
            *self._truth_lines(
                state=state,
                yaml_enabled_hint=plugin.enabled,
            ),
            "",
            plugin.description,
            "",
            "统一处理方式：",
            "1. 插件负责识别页面和准备字段。",
            "2. 候选人档案、简历版本和问答证据仍来自本地统一数据。",
            "3. 最终投递或发送由统一执行器记录结果与幂等键。",
            "4. 登录、验证码、身份核验和页面含义不明确时暂停。",
        ]
        if warnings:
            lines.extend(("", "插件警告：", warnings))
        self._set_text(self.detail_text, "\n".join(lines))

    def _toggle_selected(self) -> None:
        selection = self.plugin_tree.selection()
        if not selection or selection[0] == self.GENERIC_ID:
            return
        plugin = self.plugins_by_id.get(selection[0])
        if plugin is None:
            return
        try:
            updated = self.registry.set_enabled(plugin.name, not plugin.enabled)
        except (OSError, PlatformPluginValidationError) as exc:
            messagebox.showerror(
                "插件状态更新失败",
                str(exc),
                parent=self.frame.winfo_toplevel(),
            )
            return
        try:
            self._record_manifest_declaration(updated)
        except (OSError, RuntimeError, ValueError, sqlite3.Error) as exc:
            messagebox.showwarning(
                "YAML 提示已更新，v21 声明登记失败",
                f"YAML enabled 仅作为提示已更新；能力仍按不可用处理。\n{exc}",
                parent=self.frame.winfo_toplevel(),
            )
        self.refresh()

    def _import_plugin(self) -> None:
        source = filedialog.askopenfilename(
            parent=self.frame.winfo_toplevel(),
            title="导入候选人招聘平台插件",
            filetypes=(
                ("YAML 平台插件", "*.yaml *.yml"),
                ("所有文件", "*.*"),
            ),
        )
        if not source:
            return
        try:
            plugin = self.registry.import_plugin(Path(source))
        except (OSError, PlatformPluginValidationError) as exc:
            messagebox.showerror(
                "平台插件导入失败",
                str(exc),
                parent=self.frame.winfo_toplevel(),
            )
            return
        try:
            self._record_manifest_declaration(plugin)
        except (OSError, RuntimeError, ValueError, sqlite3.Error) as exc:
            messagebox.showwarning(
                "插件已导入，v21 声明登记失败",
                f"插件文件已导入；不会被视为已安装或可用。\n{exc}",
                parent=self.frame.winfo_toplevel(),
            )
        self.refresh()
        if plugin.name in self.plugins_by_id:
            self.plugin_tree.selection_set(plugin.name)
            self.plugin_tree.focus(plugin.name)
            self.plugin_tree.see(plugin.name)
            self._plugin_selected()
