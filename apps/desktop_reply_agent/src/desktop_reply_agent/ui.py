from __future__ import annotations

import copy
from datetime import datetime
import os
from pathlib import Path
import queue
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk
from tkinter.scrolledtext import ScrolledText

from .config import (
    ApiKeyStore,
    ChatProfile,
    ConfigRepository,
    ModelSettings,
    OcrSettings,
)
from .career_tab import CareerTab
from .candidate_light_theme import (
    CandidateLightPalette,
    configure_candidate_light_theme,
)
from .career_store import CareerRepository
from .browser_companion_sync import default_bridge_database_path
from .config_edit_guard import ConfigEditGuard, UnsavedChangesDecision
from .controller import ControllerEvent, DesktopReplyController
from .diagnostic_bundle import DiagnosticBundleService
from .engagement_profiles import EngagementProfiles, EngagementProfilesRepository, ProactiveTask, ProactiveTaskScheduler
from .engagement_tab import EngagementTab
from .memory_fact_management import FactManagementService
from .memory_models import ConversationIdentity
from .memory_tab import MemoryScope, MemoryTab
from .models import ChatMessage, MessageDirection, PendingReply, Point, Rect, ReplyRisk
from .reply_policy import classify_reply_risk
from .reply_provider_factory import DEFAULT_PROVIDER_MODELS
from .safety_overview_tab import SafetyOverviewTab
from .safety_status import RuntimeSafetyState, SafetyStatusReader
from .window_layout import WindowLayoutError, WindowLayoutResolver
from .product_home import (
    ProductSelectionHome,
    ProductSurface,
    ProductSurfaceCatalog,
)


DIRECTION_LABELS = {
    MessageDirection.OTHER: "对方",
    MessageDirection.SELF: "我方",
    MessageDirection.SYSTEM: "系统",
}
MODEL_PROVIDER_LABELS = {
    "deepseek": "DeepSeek（深度求索）",
    "zhipu": "智谱",
}
OCR_ENGINE_LABELS = {
    "easyocr_external": "EasyOCR（本机）",
    "tesseract": "Tesseract（备用）",
}
GPU_MODE_LABELS = {"auto": "自动", "on": "启用", "off": "禁用"}
MESSAGE_SIDE_LABELS = {"left": "左侧", "right": "右侧"}
NAVIGATION_MODE_LABELS = {
    "unread_list": "微信会话列表未读驱动（推荐）",
    "search": "搜索联系人（兼容模式）",
}

CONFIG_FORM_VARIABLE_NAMES = (
    "channel_account_id_variable",
    "conversation_id_variable",
    "participant_id_variable",
    "persona_id_variable",
    "scenario_id_variable",
    "relationship_mode_variable",
    "conversation_guard_variable",
    "contact_routing_variable",
    "contact_navigation_variable",
    "contact_navigation_mode_variable",
    "user_mouse_idle_variable",
    "window_relative_variable",
    "window_titles_variable",
    "send_hotkey_variable",
    "other_message_side_variable",
    "region_x_variable",
    "region_y_variable",
    "region_width_variable",
    "region_height_variable",
    "input_x_variable",
    "input_y_variable",
    "header_x_variable",
    "header_y_variable",
    "header_width_variable",
    "header_height_variable",
    "search_x_variable",
    "search_y_variable",
    "results_x_variable",
    "results_y_variable",
    "results_width_variable",
    "results_height_variable",
    "list_x_variable",
    "list_y_variable",
    "list_width_variable",
    "list_height_variable",
    "list_click_x_variable",
    "scan_interval_variable",
    "delay_min_variable",
    "delay_max_variable",
    "stability_scans_variable",
    "daily_limit_variable",
    "maximum_reply_variable",
    "auto_send_variable",
    "ocr_engine_variable",
    "easyocr_python_variable",
    "easyocr_models_variable",
    "easyocr_gpu_variable",
    "ocr_confidence_variable",
    "tesseract_executable_variable",
    "tesseract_language_variable",
    "model_provider_variable",
    "model_name_variable",
    "temperature_variable",
    "context_turns_variable",
    "context_token_budget_variable",
    "thinking_variable",
    "api_key_variable",
)

MEMORY_CONFIG_VARIABLE_NAMES = (
    "automatic_summary_variable",
    "summary_min_episodes_variable",
    "summary_max_characters_variable",
    "summary_source_limit_variable",
)


def _internal_value(labels: dict[str, str], display_value: str) -> str:
    for internal, display in labels.items():
        if display == display_value:
            return internal
    raise ValueError(f"无法识别的选项：{display_value}")


class DesktopReplyApplication:
    def __init__(
        self,
        root: tk.Tk,
        active_surface: ProductSurface = ProductSurface.CONVERSATION,
    ) -> None:
        self.root = root
        self.active_surface = active_surface
        self.surface_catalog = ProductSurfaceCatalog()
        self.surface_definition = self.surface_catalog.get(active_surface)
        self.root.title(f"智能工作台 · {self.surface_definition.name}")
        self.root.geometry("1220x840")
        self.root.minsize(980, 720)
        self._configure_styles()
        self.config_repository = ConfigRepository()
        self.engagement_repository = EngagementProfilesRepository()
        self.career_repository = CareerRepository()
        self.api_key_store = ApiKeyStore()
        self.config = self.config_repository.load()
        self._config_edit_guard = ConfigEditGuard()
        self._loaded_profile_name = self.config.active_profile
        self.event_queue: queue.Queue[ControllerEvent] = queue.Queue()
        self.controller = DesktopReplyController(
            self.config_repository,
            self.api_key_store,
            self.event_queue.put,
            engagement_repository=self.engagement_repository,
            career_repository=self.career_repository,
        )
        self.diagnostic_bundle_service = DiagnosticBundleService(
            self.career_repository,
            project_root=Path(__file__).resolve().parents[4],
            browser_database_path=default_bridge_database_path(),
            config_path=self.config_repository.path,
            conversation_database_path=self.controller.store.path,
            memory_database_path=self.controller.memory_store.path,
        )
        self.safety_status_reader = SafetyStatusReader(
            self.career_repository,
            self.config_repository,
            self.api_key_store,
        )
        self.fact_service = FactManagementService(self.controller.memory_store)
        self.status_variable = tk.StringVar(value="未启动")
        self.active_profile_variable = tk.StringVar(value=self.config.active_profile)
        self.selected_candidate_variable = tk.IntVar(value=0)
        self.current_generation_id = ""
        self.candidate_text_variables = [tk.StringVar() for _ in range(3)]
        self.candidate_tone_variables = [tk.StringVar() for _ in range(3)]
        self._build_ui()
        self._load_config_into_form()
        self._config_edit_guard.mark_saved(self._config_form_state())
        self.root.after(100, self._poll_events)
        self.root.after(30_000, self._poll_proactive_tasks)
        self.root.protocol("WM_DELETE_WINDOW", self._close)

    def _build_ui(self) -> None:
        candidate_surface = self.active_surface is ProductSurface.JOB_SEEKER
        header_background = (
            CandidateLightPalette.SURFACE if candidate_surface else "#192521"
        )
        surface_header = tk.Frame(
            self.root,
            bg=header_background,
            height=72 if candidate_surface else 66,
            highlightbackground=(
                CandidateLightPalette.LINE
                if candidate_surface
                else "#192521"
            ),
            highlightthickness=1 if candidate_surface else 0,
        )
        surface_header.pack(fill=tk.X)
        surface_header.pack_propagate(False)
        if candidate_surface:
            brand_mark = tk.Canvas(
                surface_header,
                width=38,
                height=38,
                bg=header_background,
                highlightthickness=0,
                bd=0,
            )
            brand_mark.pack(side=tk.LEFT, padx=(24, 10), pady=16)
            brand_mark.create_oval(
                4,
                10,
                34,
                28,
                outline=CandidateLightPalette.ACCENT,
                width=2,
            )
            brand_mark.create_oval(
                10,
                4,
                28,
                34,
                outline="#7ca3ff",
                width=1,
            )
            brand_mark.create_oval(
                15,
                15,
                23,
                23,
                fill=CandidateLightPalette.ACCENT,
                outline="",
            )
        brand_copy = tk.Frame(surface_header, bg=header_background)
        brand_copy.pack(
            side=tk.LEFT,
            padx=((0, 16) if candidate_surface else (24, 12)),
            pady=12 if candidate_surface else 17,
        )
        tk.Label(
            brand_copy,
            text="智能工作台",
            bg=header_background,
            fg=(
                CandidateLightPalette.INK
                if candidate_surface
                else "#f4f1e9"
            ),
            font=("Microsoft YaHei UI", 14 if candidate_surface else 15, "bold"),
        ).pack(anchor="w")
        if candidate_surface:
            tk.Label(
                brand_copy,
                text="LOCAL AI CAREER SUITE",
                bg=header_background,
                fg=CandidateLightPalette.SUBTLE,
                font=("Microsoft YaHei UI", 7),
            ).pack(anchor="w", pady=(1, 0))
        tk.Label(
            surface_header,
            text=self.surface_definition.name,
            bg=header_background,
            fg=(
                CandidateLightPalette.ACCENT
                if candidate_surface
                else "#d4ddd8"
            ),
            font=("Microsoft YaHei UI", 10, "bold"),
        ).pack(side=tk.LEFT, pady=22 if candidate_surface else 19)
        tk.Label(
            surface_header,
            text=self.surface_definition.promise,
            bg=header_background,
            fg=(
                CandidateLightPalette.MUTED
                if candidate_surface
                else "#aebdb7"
            ),
            font=("Microsoft YaHei UI", 8),
        ).pack(side=tk.RIGHT, padx=24, pady=24 if candidate_surface else 21)
        self.notebook = ttk.Notebook(
            self.root,
            style=(
                "CandidateShell.TNotebook"
                if candidate_surface
                else "TNotebook"
            ),
        )
        self.notebook.pack(
            fill=tk.BOTH,
            expand=True,
            padx=18 if candidate_surface else 16,
            pady=(12, 16) if candidate_surface else 14,
        )
        self.runtime_tab = ttk.Frame(self.notebook, padding=12)
        self.settings_tab = ttk.Frame(self.notebook, padding=12)
        self._build_runtime_tab()
        self.safety_overview_tab = SafetyOverviewTab(
            self.notebook,
            self.safety_status_reader,
            self._runtime_safety_state,
            self._create_diagnostic_bundle,
        )
        self.engagement_tab = EngagementTab(
            self.notebook,
            self.engagement_repository,
            self._engagement_profiles_changed,
            self._generate_proactive_task,
        )
        self.career_tab = CareerTab(
            self.notebook,
            self.config_repository,
            self.api_key_store,
            repository=self.career_repository,
            engagement_repository=self.engagement_repository,
            on_engagement_changed=self._career_engagement_changed,
        )
        self._build_settings_tab()
        self.memory_tab = MemoryTab(
            self.notebook,
            self.fact_service,
            self._current_memory_scope,
            self._save_from_form,
        )
        available_tabs = {
            "消息与审核": self.runtime_tab,
            "安全总览": self.safety_overview_tab.frame,
            "场景、联系人和人设": self.engagement_tab.frame,
            "求职中心": self.career_tab.frame,
            "识别与模型设置": self.settings_tab,
            "知识与长期记忆": self.memory_tab,
        }
        for title in self.surface_definition.tab_titles:
            self.notebook.add(available_tabs[title], text=title)

    def _runtime_safety_state(self) -> RuntimeSafetyState:
        return RuntimeSafetyState(
            controller_running=self.controller.is_running,
            automation_paused=self.controller.automation_paused,
        )

    def _create_diagnostic_bundle(self) -> None:
        try:
            result = self.diagnostic_bundle_service.create()
        except Exception as exc:
            self.status_variable.set("脱敏诊断包生成失败")
            messagebox.showerror(
                "诊断包生成失败",
                f"未写入诊断包。\n{type(exc).__name__}：{exc}",
            )
            return
        self.status_variable.set("脱敏诊断包已生成")
        messagebox.showinfo(
            "诊断包已生成",
            (
                "诊断包只保存在本机，不会自动上传。\n"
                f"位置：{result.archive_path}\n"
                f"SHA-256：{result.archive_sha256}\n"
                f"大小：{result.size_bytes} 字节"
            ),
        )

    def _configure_styles(self) -> None:
        if self.active_surface is ProductSurface.JOB_SEEKER:
            self.root.configure(bg=CandidateLightPalette.CANVAS)
            configure_candidate_light_theme(
                self.root,
                apply_defaults=True,
            )
            return
        style = ttk.Style(self.root)
        available = style.theme_names()
        if "clam" in available:
            style.theme_use("clam")
        style.configure(
            "TNotebook",
            background="#f4f1ea",
            borderwidth=0,
            tabmargins=(0, 0, 0, 0),
        )
        style.configure(
            "TNotebook.Tab",
            padding=(16, 9),
            background="#e9e5dc",
            foreground="#52605a",
            font=("Microsoft YaHei UI", 9),
        )
        style.map(
            "TNotebook.Tab",
            background=[("selected", "#fffefb"), ("active", "#f2efe9")],
            foreground=[("selected", "#1f6b5c")],
        )
        style.configure("Heading.TLabel", font=("Microsoft YaHei UI", 11, "bold"))
        style.configure("TButton", padding=(10, 7), font=("Microsoft YaHei UI", 9))
        style.configure("Treeview", rowheight=29)
        style.configure(
            "Treeview.Heading",
            background="#efede7",
            foreground="#1e2925",
            font=("Microsoft YaHei UI", 9, "bold"),
            padding=(8, 6),
        )

    def _build_runtime_tab(self) -> None:
        controls = ttk.Frame(self.runtime_tab)
        controls.pack(fill=tk.X)
        ttk.Button(controls, text="启动监听", command=self._start).pack(side=tk.LEFT)
        ttk.Button(controls, text="停止", command=self._stop).pack(side=tk.LEFT, padx=6)
        ttk.Button(controls, text="单次 OCR 测试", command=self._test_ocr).pack(side=tk.LEFT)
        ttk.Button(controls, text="测试准备检查", command=self._readiness_check).pack(
            side=tk.LEFT, padx=6
        )
        ttk.Button(
            controls,
            text="暂停/恢复自动操控",
            command=self._toggle_automation_pause,
        ).pack(side=tk.LEFT)
        ttk.Label(controls, textvariable=self.status_variable).pack(side=tk.LEFT, padx=16)

        warning = (
            "监听启动后会在鼠标短暂空闲时自动激活目标窗口。全局暂停/恢复："
            "Ctrl+Alt+F12；PyAutoGUI 紧急停止：把鼠标迅速移到屏幕左上角。"
        )
        ttk.Label(
            self.runtime_tab,
            text=warning,
            foreground="#9a5b00",
            wraplength=900,
        ).pack(fill=tk.X, pady=(8, 10))

        transcript_frame = ttk.LabelFrame(self.runtime_tab, text="最近一次 OCR 对话")
        transcript_frame.pack(fill=tk.BOTH, expand=True)
        self.transcript_text = ScrolledText(
            transcript_frame,
            height=12,
            wrap=tk.WORD,
            state=tk.DISABLED,
        )
        self.transcript_text.pack(fill=tk.BOTH, expand=True, padx=6, pady=6)

        candidate_frame = ttk.LabelFrame(self.runtime_tab, text="候选回复（选择后可手动修改）")
        candidate_frame.pack(fill=tk.X, pady=(10, 0))
        for index in range(3):
            row = ttk.Frame(candidate_frame)
            row.pack(fill=tk.X, padx=6, pady=3)
            ttk.Radiobutton(
                row,
                text=f"候选 {index + 1}",
                variable=self.selected_candidate_variable,
                value=index,
                command=self._candidate_selected,
            ).pack(side=tk.LEFT)
            ttk.Label(
                row,
                textvariable=self.candidate_text_variables[index],
                wraplength=700,
            ).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=8)
            ttk.Label(
                row,
                textvariable=self.candidate_tone_variables[index],
                foreground="#666666",
            ).pack(side=tk.RIGHT)

        editor_frame = ttk.LabelFrame(self.runtime_tab, text="发送前编辑")
        editor_frame.pack(fill=tk.X, pady=(10, 0))
        self.reply_editor = ScrolledText(editor_frame, height=4, wrap=tk.WORD)
        self.reply_editor.pack(fill=tk.X, padx=6, pady=6)
        self.risk_variable = tk.StringVar(value="等待候选")
        action_row = ttk.Frame(editor_frame)
        action_row.pack(fill=tk.X, padx=6, pady=(0, 6))
        ttk.Label(action_row, textvariable=self.risk_variable).pack(side=tk.LEFT)
        self.send_button = ttk.Button(action_row, text="确认并发送", command=self._send)
        self.send_button.pack(side=tk.RIGHT)
        ttk.Button(action_row, text="跳过", command=self._skip).pack(side=tk.RIGHT, padx=6)

    def _build_settings_tab(self) -> None:
        canvas = tk.Canvas(self.settings_tab, highlightthickness=0)
        scrollbar = ttk.Scrollbar(self.settings_tab, orient=tk.VERTICAL, command=canvas.yview)
        self.settings_content = ttk.Frame(canvas)
        self.settings_content.bind(
            "<Configure>",
            lambda _event: canvas.configure(scrollregion=canvas.bbox("all")),
        )
        canvas_window = canvas.create_window((0, 0), window=self.settings_content, anchor="nw")
        canvas.bind(
            "<Configure>",
            lambda event: canvas.itemconfigure(canvas_window, width=event.width),
        )
        canvas.configure(yscrollcommand=scrollbar.set)
        canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)

        profile_frame = ttk.LabelFrame(self.settings_content, text="平台/会话配置", padding=8)
        profile_frame.pack(fill=tk.X, pady=(0, 8))
        self._profile_controls(profile_frame)

        coordinate_frame = ttk.LabelFrame(self.settings_content, text="截图与输入坐标", padding=8)
        coordinate_frame.pack(fill=tk.X, pady=8)
        self._coordinate_controls(coordinate_frame)

        runtime_frame = ttk.LabelFrame(self.settings_content, text="检测与发送", padding=8)
        runtime_frame.pack(fill=tk.X, pady=8)
        self._runtime_controls(runtime_frame)

        ocr_frame = ttk.LabelFrame(self.settings_content, text="OCR", padding=8)
        ocr_frame.pack(fill=tk.X, pady=8)
        self._ocr_controls(ocr_frame)

        model_frame = ttk.LabelFrame(self.settings_content, text="模型服务", padding=8)
        model_frame.pack(fill=tk.X, pady=8)
        self._model_controls(model_frame)

        ttk.Button(
            self.settings_content,
            text="保存全部配置",
            command=self._save_from_form,
        ).pack(anchor=tk.E, pady=10)

    @staticmethod
    def _entry(parent: ttk.Frame, variable: tk.Variable, width: int = 18) -> ttk.Entry:
        return ttk.Entry(parent, textvariable=variable, width=width)

    def _profile_controls(self, frame: ttk.Frame) -> None:
        self.profile_selector = ttk.Combobox(
            frame,
            textvariable=self.active_profile_variable,
            state="readonly",
            width=22,
        )
        self.profile_selector.grid(row=0, column=1, sticky="w")
        self.profile_selector.bind("<<ComboboxSelected>>", self._profile_changed)
        ttk.Label(frame, text="配置名称").grid(row=0, column=0, sticky="w")
        ttk.Button(frame, text="新建副本", command=self._clone_profile).grid(row=0, column=2, padx=6)
        self.channel_account_id_variable = tk.StringVar()
        self.conversation_id_variable = tk.StringVar()
        self.participant_id_variable = tk.StringVar()
        self.persona_id_variable = tk.StringVar()
        self.scenario_id_variable = tk.StringVar()
        self.relationship_mode_variable = tk.StringVar()
        self.conversation_guard_variable = tk.StringVar()
        self.contact_routing_variable = tk.BooleanVar()
        self.contact_navigation_variable = tk.BooleanVar()
        self.contact_navigation_mode_variable = tk.StringVar()
        self.user_mouse_idle_variable = tk.StringVar()
        self.window_relative_variable = tk.BooleanVar()
        self.window_titles_variable = tk.StringVar()
        self.send_hotkey_variable = tk.StringVar()
        self.other_message_side_variable = tk.StringVar()
        ttk.Label(frame, text="会话标识").grid(row=1, column=0, sticky="w", pady=4)
        self._entry(frame, self.conversation_id_variable, 32).grid(row=1, column=1, sticky="w")
        ttk.Label(frame, text="会话守卫文字（联系人/公司名）").grid(row=2, column=0, sticky="w", pady=4)
        self._entry(frame, self.conversation_guard_variable, 32).grid(row=2, column=1, sticky="w")
        ttk.Checkbutton(
            frame,
            text="按“场景、联系人和人设”页面的规则识别当前联系人",
            variable=self.contact_routing_variable,
        ).grid(row=2, column=2, columnspan=2, sticky="w", padx=(12, 4))
        ttk.Checkbutton(
            frame,
            text="允许系统在用户空闲时打开目标联系人",
            variable=self.contact_navigation_variable,
        ).grid(row=1, column=2, columnspan=2, sticky="w", padx=(12, 4))
        ttk.Checkbutton(
            frame,
            text="窗口移动或缩放后自动跟随坐标",
            variable=self.window_relative_variable,
        ).grid(row=0, column=3, sticky="w", padx=(12, 4))
        ttk.Label(frame, text="账号标识").grid(row=3, column=0, sticky="w", pady=4)
        self._entry(frame, self.channel_account_id_variable, 24).grid(row=3, column=1, sticky="w")
        ttk.Label(frame, text="联系人标识").grid(row=3, column=2, sticky="w", padx=(12, 4))
        self._entry(frame, self.participant_id_variable, 24).grid(row=3, column=3, sticky="w")
        ttk.Label(frame, text="人物标识").grid(row=4, column=0, sticky="w", pady=4)
        self._entry(frame, self.persona_id_variable, 24).grid(row=4, column=1, sticky="w")
        ttk.Label(frame, text="场景标识").grid(row=4, column=2, sticky="w", padx=(12, 4))
        self._entry(frame, self.scenario_id_variable, 24).grid(row=4, column=3, sticky="w")
        ttk.Label(frame, text="关系模式").grid(row=5, column=0, sticky="w", pady=4)
        self._entry(frame, self.relationship_mode_variable, 24).grid(row=5, column=1, sticky="w")
        ttk.Label(frame, text="窗口标题关键词（逗号分隔）").grid(row=6, column=0, sticky="w", pady=4)
        self._entry(frame, self.window_titles_variable, 50).grid(
            row=6, column=1, columnspan=3, sticky="ew"
        )
        ttk.Label(frame, text="发送快捷键").grid(row=7, column=0, sticky="w", pady=4)
        self._entry(frame, self.send_hotkey_variable).grid(row=7, column=1, sticky="w")
        ttk.Label(frame, text="对方消息所在侧").grid(row=7, column=2, sticky="w", padx=(12, 4))
        ttk.Combobox(
            frame,
            textvariable=self.other_message_side_variable,
            values=tuple(MESSAGE_SIDE_LABELS.values()),
            state="readonly",
            width=10,
        ).grid(row=7, column=3, sticky="w")
        ttk.Label(frame, text="联系人导航方式").grid(row=8, column=0, sticky="w", pady=4)
        ttk.Combobox(
            frame,
            textvariable=self.contact_navigation_mode_variable,
            values=tuple(NAVIGATION_MODE_LABELS.values()),
            state="readonly",
            width=30,
        ).grid(row=8, column=1, sticky="w")
        ttk.Label(frame, text="鼠标停止操作后等待（秒）").grid(
            row=8, column=2, sticky="w", padx=(12, 4)
        )
        self._entry(frame, self.user_mouse_idle_variable, 8).grid(
            row=8, column=3, sticky="w"
        )
        frame.columnconfigure(1, weight=1)

    def _coordinate_controls(self, frame: ttk.Frame) -> None:
        self.region_x_variable = tk.StringVar()
        self.region_y_variable = tk.StringVar()
        self.region_width_variable = tk.StringVar()
        self.region_height_variable = tk.StringVar()
        self.input_x_variable = tk.StringVar()
        self.input_y_variable = tk.StringVar()
        self.header_x_variable = tk.StringVar()
        self.header_y_variable = tk.StringVar()
        self.header_width_variable = tk.StringVar()
        self.header_height_variable = tk.StringVar()
        self.search_x_variable = tk.StringVar()
        self.search_y_variable = tk.StringVar()
        self.results_x_variable = tk.StringVar()
        self.results_y_variable = tk.StringVar()
        self.results_width_variable = tk.StringVar()
        self.results_height_variable = tk.StringVar()
        self.list_x_variable = tk.StringVar()
        self.list_y_variable = tk.StringVar()
        self.list_width_variable = tk.StringVar()
        self.list_height_variable = tk.StringVar()
        self.list_click_x_variable = tk.StringVar()
        ttk.Button(
            frame,
            text="读取当前目标窗口作为坐标参考",
            command=self._capture_reference_window,
        ).grid(row=0, column=6, columnspan=2, sticky="e", padx=6)
        coordinate_variables = (
            ("截图 x", self.region_x_variable),
            ("截图 y", self.region_y_variable),
            ("宽", self.region_width_variable),
            ("高", self.region_height_variable),
            ("输入框 x", self.input_x_variable),
            ("输入框 y", self.input_y_variable),
        )
        for index, (label, variable) in enumerate(coordinate_variables):
            column = (index % 3) * 2
            row = index // 3
            ttk.Label(frame, text=label).grid(row=row, column=column, sticky="w", padx=(0, 4), pady=3)
            self._entry(frame, variable, 10).grid(row=row, column=column + 1, sticky="w", padx=(0, 12))
        ttk.Button(
            frame,
            text="3 秒后取截图左上角",
            command=lambda: self._schedule_mouse_capture("region_start"),
        ).grid(row=2, column=0, columnspan=2, pady=6, sticky="w")
        ttk.Button(
            frame,
            text="3 秒后取截图右下角",
            command=lambda: self._schedule_mouse_capture("region_end"),
        ).grid(row=2, column=2, columnspan=2, pady=6, sticky="w")
        ttk.Button(
            frame,
            text="3 秒后取输入框位置",
            command=lambda: self._schedule_mouse_capture("input"),
        ).grid(row=2, column=4, columnspan=2, pady=6, sticky="w")
        header_variables = (
            ("联系人标题 x", self.header_x_variable),
            ("联系人标题 y", self.header_y_variable),
            ("标题宽", self.header_width_variable),
            ("标题高", self.header_height_variable),
        )
        for index, (label, variable) in enumerate(header_variables):
            column = (index % 4) * 2
            ttk.Label(frame, text=label).grid(row=3, column=column, sticky="w", pady=3)
            self._entry(frame, variable, 9).grid(row=3, column=column + 1, sticky="w", padx=(0, 10))
        ttk.Button(
            frame,
            text="3 秒后取联系人标题左上角",
            command=lambda: self._schedule_mouse_capture("header_start"),
        ).grid(row=4, column=0, columnspan=3, pady=6, sticky="w")
        ttk.Button(
            frame,
            text="3 秒后取联系人标题右下角",
            command=lambda: self._schedule_mouse_capture("header_end"),
        ).grid(row=4, column=3, columnspan=3, pady=6, sticky="w")
        search_variables = (
            ("搜索框 x", self.search_x_variable),
            ("搜索框 y", self.search_y_variable),
            ("结果区 x", self.results_x_variable),
            ("结果区 y", self.results_y_variable),
            ("结果宽", self.results_width_variable),
            ("结果高", self.results_height_variable),
        )
        for index, (label, variable) in enumerate(search_variables):
            column = (index % 3) * 2
            row = 5 + index // 3
            ttk.Label(frame, text=label).grid(row=row, column=column, sticky="w", pady=3)
            self._entry(frame, variable, 9).grid(row=row, column=column + 1, sticky="w", padx=(0, 10))
        ttk.Button(
            frame,
            text="3 秒后取联系人搜索框位置",
            command=lambda: self._schedule_mouse_capture("search_point"),
        ).grid(row=7, column=0, columnspan=2, pady=6, sticky="w")
        ttk.Button(
            frame,
            text="3 秒后取搜索结果区左上角",
            command=lambda: self._schedule_mouse_capture("results_start"),
        ).grid(row=7, column=2, columnspan=2, pady=6, sticky="w")
        ttk.Button(
            frame,
            text="3 秒后取搜索结果区右下角",
            command=lambda: self._schedule_mouse_capture("results_end"),
        ).grid(row=7, column=4, columnspan=2, pady=6, sticky="w")
        list_variables = (
            ("会话列表 x", self.list_x_variable),
            ("会话列表 y", self.list_y_variable),
            ("列表宽", self.list_width_variable),
            ("列表高", self.list_height_variable),
            ("列表点击 x", self.list_click_x_variable),
        )
        for index, (label, variable) in enumerate(list_variables):
            column = (index % 3) * 2
            row = 8 + index // 3
            ttk.Label(frame, text=label).grid(row=row, column=column, sticky="w", pady=3)
            self._entry(frame, variable, 9).grid(
                row=row, column=column + 1, sticky="w", padx=(0, 10)
            )

    def _runtime_controls(self, frame: ttk.Frame) -> None:
        self.scan_interval_variable = tk.StringVar()
        self.delay_min_variable = tk.StringVar()
        self.delay_max_variable = tk.StringVar()
        self.stability_scans_variable = tk.StringVar()
        self.daily_limit_variable = tk.StringVar()
        self.maximum_reply_variable = tk.StringVar()
        self.auto_send_variable = tk.BooleanVar()
        fields = (
            ("截图间隔（秒）", self.scan_interval_variable),
            ("最小发送延迟", self.delay_min_variable),
            ("最大发送延迟", self.delay_max_variable),
            ("稳定扫描次数", self.stability_scans_variable),
            ("每日发送上限", self.daily_limit_variable),
            ("回复最大字符", self.maximum_reply_variable),
        )
        for index, (label, variable) in enumerate(fields):
            row, section = divmod(index, 3)
            column = section * 2
            ttk.Label(frame, text=label).grid(row=row, column=column, sticky="w", pady=3)
            self._entry(frame, variable, 10).grid(row=row, column=column + 1, sticky="w", padx=(4, 14))
        ttk.Checkbutton(
            frame,
            text="仅对低风险候选自动发送（开启时会再次确认）",
            variable=self.auto_send_variable,
            command=self._auto_send_toggled,
        ).grid(row=2, column=0, columnspan=6, sticky="w", pady=6)

    def _ocr_controls(self, frame: ttk.Frame) -> None:
        self.ocr_engine_variable = tk.StringVar()
        self.easyocr_python_variable = tk.StringVar()
        self.easyocr_models_variable = tk.StringVar()
        self.easyocr_gpu_variable = tk.StringVar()
        self.ocr_confidence_variable = tk.StringVar()
        self.tesseract_executable_variable = tk.StringVar()
        self.tesseract_language_variable = tk.StringVar()
        ttk.Label(frame, text="引擎").grid(row=0, column=0, sticky="w")
        ttk.Combobox(
            frame,
            textvariable=self.ocr_engine_variable,
            values=tuple(OCR_ENGINE_LABELS.values()),
            state="readonly",
            width=20,
        ).grid(row=0, column=1, sticky="w")
        ttk.Label(frame, text="GPU").grid(row=0, column=2, sticky="w", padx=(12, 4))
        ttk.Combobox(
            frame,
            textvariable=self.easyocr_gpu_variable,
            values=tuple(GPU_MODE_LABELS.values()),
            state="readonly",
            width=8,
        ).grid(row=0, column=3, sticky="w")
        ttk.Label(frame, text="最低置信度").grid(row=0, column=4, sticky="w", padx=(12, 4))
        self._entry(frame, self.ocr_confidence_variable, 8).grid(row=0, column=5, sticky="w")
        ttk.Label(frame, text="EasyOCR Python").grid(row=1, column=0, sticky="w", pady=4)
        self._entry(frame, self.easyocr_python_variable, 65).grid(
            row=1, column=1, columnspan=4, sticky="ew"
        )
        ttk.Button(frame, text="选择", command=self._browse_easyocr_python).grid(row=1, column=5, padx=4)
        ttk.Label(frame, text="模型目录").grid(row=2, column=0, sticky="w", pady=4)
        self._entry(frame, self.easyocr_models_variable, 65).grid(
            row=2, column=1, columnspan=4, sticky="ew"
        )
        ttk.Button(frame, text="选择", command=self._browse_easyocr_models).grid(row=2, column=5, padx=4)
        ttk.Label(frame, text="Tesseract 程序").grid(row=3, column=0, sticky="w", pady=4)
        self._entry(frame, self.tesseract_executable_variable, 55).grid(
            row=3, column=1, columnspan=3, sticky="ew"
        )
        ttk.Button(frame, text="选择", command=self._browse_tesseract).grid(row=3, column=4, padx=4)
        self._entry(frame, self.tesseract_language_variable, 14).grid(row=3, column=5, sticky="w")
        frame.columnconfigure(1, weight=1)

    def _model_controls(self, frame: ttk.Frame) -> None:
        self.model_provider_variable = tk.StringVar()
        self.model_name_variable = tk.StringVar()
        self.temperature_variable = tk.StringVar()
        self.context_turns_variable = tk.StringVar()
        self.context_token_budget_variable = tk.StringVar()
        self.thinking_variable = tk.BooleanVar()
        self.api_key_variable = tk.StringVar()
        self.api_key_status_variable = tk.StringVar()
        ttk.Label(frame, text="供应商").grid(row=0, column=0, sticky="w")
        provider_selector = ttk.Combobox(
            frame,
            textvariable=self.model_provider_variable,
            values=tuple(MODEL_PROVIDER_LABELS.values()),
            state="readonly",
            width=12,
        )
        provider_selector.grid(row=0, column=1, sticky="w")
        provider_selector.bind("<<ComboboxSelected>>", self._provider_changed)
        ttk.Label(frame, text="模型").grid(row=0, column=2, sticky="w", padx=(12, 4))
        self._entry(frame, self.model_name_variable, 24).grid(row=0, column=3, sticky="w")
        ttk.Label(frame, text="温度").grid(row=0, column=4, sticky="w", padx=(12, 4))
        self._entry(frame, self.temperature_variable, 8).grid(row=0, column=5, sticky="w")
        ttk.Label(frame, text="近期对话轮数").grid(row=1, column=0, sticky="w", pady=4)
        self._entry(frame, self.context_turns_variable, 8).grid(row=1, column=1, sticky="w")
        ttk.Label(frame, text="上下文 Token 预算").grid(row=1, column=2, sticky="w", pady=4)
        self._entry(frame, self.context_token_budget_variable, 10).grid(row=1, column=3, sticky="w")
        ttk.Checkbutton(frame, text="启用思考模式", variable=self.thinking_variable).grid(
            row=1, column=4, columnspan=2, sticky="w", pady=4
        )
        ttk.Label(frame, text="API Key（留空则不修改）").grid(row=2, column=0, sticky="w")
        ttk.Entry(frame, textvariable=self.api_key_variable, show="*", width=48).grid(
            row=2, column=1, columnspan=3, sticky="ew"
        )
        ttk.Label(frame, textvariable=self.api_key_status_variable).grid(
            row=2, column=4, columnspan=2, sticky="w", padx=8
        )
        ttk.Label(frame, text="风格提示").grid(row=3, column=0, sticky="nw", pady=4)
        self.style_prompt_text = ScrolledText(frame, height=4, wrap=tk.WORD)
        self.style_prompt_text.grid(row=3, column=1, columnspan=5, sticky="ew")
        frame.columnconfigure(1, weight=1)

    def _load_config_into_form(self) -> None:
        self.profile_selector.configure(values=tuple(self.config.profiles))
        self.active_profile_variable.set(self.config.active_profile)
        self._load_profile_into_form(self.config.current_profile())
        ocr = self.config.ocr
        self.ocr_engine_variable.set(OCR_ENGINE_LABELS[ocr.engine])
        self.easyocr_python_variable.set(ocr.easyocr_python)
        self.easyocr_models_variable.set(ocr.easyocr_model_directory)
        self.easyocr_gpu_variable.set(GPU_MODE_LABELS[ocr.easyocr_gpu])
        self.ocr_confidence_variable.set(str(ocr.minimum_confidence))
        self.tesseract_executable_variable.set(ocr.tesseract_executable)
        self.tesseract_language_variable.set(ocr.tesseract_language)
        model = self.config.model
        memory = self.config.memory
        self.model_provider_variable.set(MODEL_PROVIDER_LABELS[model.provider])
        self.model_name_variable.set(model.model)
        self.temperature_variable.set(str(model.temperature))
        self.context_turns_variable.set(str(model.context_turns))
        self.context_token_budget_variable.set(str(memory.context_token_budget))
        self.memory_tab.load_settings(memory)
        self.thinking_variable.set(model.thinking_enabled)
        self.style_prompt_text.delete("1.0", tk.END)
        self.style_prompt_text.insert("1.0", model.style_prompt)
        self._refresh_api_key_status()
        self.memory_tab.refresh(show_error=False)

    def _load_profile_into_form(self, profile: ChatProfile) -> None:
        self.channel_account_id_variable.set(profile.channel_account_id)
        self.conversation_id_variable.set(profile.conversation_id)
        self.participant_id_variable.set(profile.participant_id)
        self.persona_id_variable.set(profile.persona_id)
        self.scenario_id_variable.set(profile.scenario_id)
        self.relationship_mode_variable.set(profile.relationship_mode)
        self.conversation_guard_variable.set(profile.conversation_guard_text)
        self.contact_routing_variable.set(profile.contact_routing_enabled)
        self.contact_navigation_variable.set(profile.contact_navigation_enabled)
        self.contact_navigation_mode_variable.set(
            NAVIGATION_MODE_LABELS[profile.contact_navigation_mode]
        )
        self.user_mouse_idle_variable.set(str(profile.user_mouse_idle_seconds))
        self.window_relative_variable.set(profile.window_relative_coordinates)
        self.window_titles_variable.set(", ".join(profile.window_title_keywords))
        self.send_hotkey_variable.set(profile.send_hotkey)
        self.other_message_side_variable.set(MESSAGE_SIDE_LABELS[profile.other_message_side])
        self.region_x_variable.set(str(profile.chat_region.x))
        self.region_y_variable.set(str(profile.chat_region.y))
        self.region_width_variable.set(str(profile.chat_region.width))
        self.region_height_variable.set(str(profile.chat_region.height))
        self.input_x_variable.set(str(profile.input_point.x))
        self.input_y_variable.set(str(profile.input_point.y))
        self.header_x_variable.set(str(profile.contact_header_region.x))
        self.header_y_variable.set(str(profile.contact_header_region.y))
        self.header_width_variable.set(str(profile.contact_header_region.width))
        self.header_height_variable.set(str(profile.contact_header_region.height))
        self.search_x_variable.set(str(profile.contact_search_point.x))
        self.search_y_variable.set(str(profile.contact_search_point.y))
        self.results_x_variable.set(str(profile.search_results_region.x))
        self.results_y_variable.set(str(profile.search_results_region.y))
        self.results_width_variable.set(str(profile.search_results_region.width))
        self.results_height_variable.set(str(profile.search_results_region.height))
        self.list_x_variable.set(str(profile.conversation_list_region.x))
        self.list_y_variable.set(str(profile.conversation_list_region.y))
        self.list_width_variable.set(str(profile.conversation_list_region.width))
        self.list_height_variable.set(str(profile.conversation_list_region.height))
        self.list_click_x_variable.set(str(profile.conversation_list_click_x))
        self.scan_interval_variable.set(str(profile.scan_interval_seconds))
        self.delay_min_variable.set(str(profile.delay_min_seconds))
        self.delay_max_variable.set(str(profile.delay_max_seconds))
        self.stability_scans_variable.set(str(profile.stability_scans))
        self.daily_limit_variable.set(str(profile.daily_send_limit))
        self.maximum_reply_variable.set(str(profile.maximum_reply_characters))
        self.auto_send_variable.set(profile.auto_send_low_risk)

    def _config_form_state(self) -> dict[str, object]:
        state = {
            name: getattr(self, name).get()
            for name in CONFIG_FORM_VARIABLE_NAMES
        }
        state.update(
            {
                f"memory.{name}": getattr(self.memory_tab, name).get()
                for name in MEMORY_CONFIG_VARIABLE_NAMES
            }
        )
        state["style_prompt"] = self.style_prompt_text.get("1.0", tk.END).strip()
        return state

    def _confirm_config_transition(self, action: str) -> bool:
        state = self._config_form_state()
        if not self._config_edit_guard.is_dirty(state):
            return True
        answer = messagebox.askyesnocancel(
            "配置尚未保存",
            f"当前配置有未保存的修改。是否先保存，再{action}？\n\n"
            "选择“否”将放弃修改；选择“取消”将留在当前页面。",
            parent=self.root,
        )
        if answer is True:
            decision = UnsavedChangesDecision.SAVE
        elif answer is False:
            decision = UnsavedChangesDecision.DISCARD
        else:
            decision = UnsavedChangesDecision.CANCEL
        return self._config_edit_guard.allow_transition(
            state,
            decision,
            lambda: self._save_from_form(show_confirmation=False),
        )

    def _profile_from_form(self, name: str) -> ChatProfile:
        return ChatProfile(
            name=name,
            channel_type=self.config.profiles[name].channel_type,
            channel_account_id=self.channel_account_id_variable.get().strip(),
            conversation_id=self.conversation_id_variable.get().strip(),
            participant_id=self.participant_id_variable.get().strip(),
            persona_id=self.persona_id_variable.get().strip(),
            scenario_id=self.scenario_id_variable.get().strip(),
            relationship_mode=self.relationship_mode_variable.get().strip(),
            conversation_guard_text=self.conversation_guard_variable.get().strip(),
            contact_routing_enabled=self.contact_routing_variable.get(),
            contact_navigation_enabled=self.contact_navigation_variable.get(),
            contact_navigation_mode=_internal_value(
                NAVIGATION_MODE_LABELS,
                self.contact_navigation_mode_variable.get(),
            ),
            conversation_list_region=Rect(
                int(self.list_x_variable.get()),
                int(self.list_y_variable.get()),
                int(self.list_width_variable.get()),
                int(self.list_height_variable.get()),
            ),
            conversation_list_click_x=int(self.list_click_x_variable.get()),
            user_mouse_idle_seconds=float(self.user_mouse_idle_variable.get()),
            window_relative_coordinates=self.window_relative_variable.get(),
            window_title_keywords=[
                item.strip()
                for item in self.window_titles_variable.get().replace("，", ",").split(",")
                if item.strip()
            ],
            chat_region=Rect(
                int(self.region_x_variable.get()),
                int(self.region_y_variable.get()),
                int(self.region_width_variable.get()),
                int(self.region_height_variable.get()),
            ),
            contact_header_region=Rect(
                int(self.header_x_variable.get()),
                int(self.header_y_variable.get()),
                int(self.header_width_variable.get()),
                int(self.header_height_variable.get()),
            ),
            contact_search_point=Point(
                int(self.search_x_variable.get()),
                int(self.search_y_variable.get()),
            ),
            search_results_region=Rect(
                int(self.results_x_variable.get()),
                int(self.results_y_variable.get()),
                int(self.results_width_variable.get()),
                int(self.results_height_variable.get()),
            ),
            reference_window_region=self.config.profiles[name].reference_window_region,
            input_point=Point(
                int(self.input_x_variable.get()),
                int(self.input_y_variable.get()),
            ),
            send_hotkey=self.send_hotkey_variable.get().strip(),
            scan_interval_seconds=float(self.scan_interval_variable.get()),
            delay_min_seconds=float(self.delay_min_variable.get()),
            delay_max_seconds=float(self.delay_max_variable.get()),
            stability_scans=int(self.stability_scans_variable.get()),
            auto_send_low_risk=self.auto_send_variable.get(),
            daily_send_limit=int(self.daily_limit_variable.get()),
            other_message_side=_internal_value(
                MESSAGE_SIDE_LABELS, self.other_message_side_variable.get()
            ),
            alignment_dead_zone_ratio=self.config.profiles[name].alignment_dead_zone_ratio,
            maximum_reply_characters=int(self.maximum_reply_variable.get()),
        )

    def _save_from_form(self, show_confirmation: bool = True) -> bool:
        if self.controller.is_running:
            messagebox.showwarning("正在运行", "请先停止监听，再修改配置。")
            return False
        try:
            name = self.active_profile_variable.get()
            profile = self._profile_from_form(name)
            profile.validate()
            self.config.profiles[name] = profile
            self.config.active_profile = name
            self.config.ocr = OcrSettings(
                engine=_internal_value(OCR_ENGINE_LABELS, self.ocr_engine_variable.get()),
                minimum_confidence=float(self.ocr_confidence_variable.get()),
                easyocr_python=self.easyocr_python_variable.get().strip(),
                easyocr_model_directory=self.easyocr_models_variable.get().strip(),
                easyocr_gpu=_internal_value(GPU_MODE_LABELS, self.easyocr_gpu_variable.get()),
                easyocr_timeout_seconds=self.config.ocr.easyocr_timeout_seconds,
                tesseract_executable=self.tesseract_executable_variable.get().strip(),
                tesseract_language=self.tesseract_language_variable.get().strip(),
            )
            self.config.model = ModelSettings(
                provider=_internal_value(
                    MODEL_PROVIDER_LABELS, self.model_provider_variable.get()
                ),
                model=self.model_name_variable.get().strip(),
                temperature=float(self.temperature_variable.get()),
                max_tokens=self.config.model.max_tokens,
                context_turns=int(self.context_turns_variable.get()),
                thinking_enabled=self.thinking_variable.get(),
                style_prompt=self.style_prompt_text.get("1.0", tk.END).strip(),
            )
            self.config.memory = self.memory_tab.apply_settings(
                self.config.memory,
                context_token_budget=int(self.context_token_budget_variable.get()),
            )
            api_key = self.api_key_variable.get().strip()
            if api_key:
                self.api_key_store.set(api_key, self.config.model.provider)
                self.api_key_variable.set("")
                self.api_key_status_variable.set("已保存")
            self.config_repository.save(self.config)
            self.config = self.config_repository.load()
        except (ValueError, KeyError, OSError, RuntimeError) as exc:
            messagebox.showerror("配置无效", str(exc))
            return False
        self._loaded_profile_name = self.config.active_profile
        self.profile_selector.configure(values=tuple(self.config.profiles))
        self._config_edit_guard.mark_saved(self._config_form_state())
        if show_confirmation:
            messagebox.showinfo(
                "已保存并验证",
                f"配置已保存并从磁盘回读验证。\n{self.config_repository.path}",
            )
        return True

    def _refresh_api_key_status(self) -> None:
        displayed = self.model_provider_variable.get()
        provider = (
            _internal_value(MODEL_PROVIDER_LABELS, displayed)
            if displayed
            else self.config.model.provider
        )
        status = "已配置" if self.api_key_store.get(provider) else "未配置"
        self.api_key_status_variable.set(f"{MODEL_PROVIDER_LABELS[provider]}：{status}")

    def _provider_changed(self, _event: object = None) -> None:
        provider = _internal_value(
            MODEL_PROVIDER_LABELS, self.model_provider_variable.get()
        )
        self.model_name_variable.set(DEFAULT_PROVIDER_MODELS[provider])
        self._refresh_api_key_status()

    def _profile_changed(self, _event: object = None) -> None:
        target_name = self.active_profile_variable.get()
        current_name = self._loaded_profile_name
        if target_name == current_name:
            return
        self.active_profile_variable.set(current_name)
        if self.controller.is_running:
            messagebox.showwarning(
                "正在运行",
                "请先停止监听，再切换配置档案。后台监听不会在运行中更换档案。",
            )
            return
        if not self._confirm_config_transition(f"切换到“{target_name}”"):
            return
        self.config = self.config_repository.load()
        if target_name not in self.config.profiles:
            self.active_profile_variable.set(current_name)
            messagebox.showerror("无法切换配置", f"配置“{target_name}”已经不存在。")
            return
        previous_config = copy.deepcopy(self.config)
        try:
            self.config.active_profile = target_name
            self.config_repository.save(self.config)
            self.config = self.config_repository.load()
            if self.config.active_profile != target_name:
                raise RuntimeError("配置保存后回读的当前档案不一致")
        except (KeyError, OSError, RuntimeError, ValueError) as exc:
            self.active_profile_variable.set(current_name)
            try:
                self.config_repository.save(previous_config)
            except (KeyError, OSError, RuntimeError, ValueError):
                pass
            try:
                self.config = self.config_repository.load()
                if current_name in self.config.profiles:
                    self.config.active_profile = current_name
                    self._load_config_into_form()
                    self._loaded_profile_name = current_name
                    self._config_edit_guard.mark_saved(self._config_form_state())
            except (KeyError, OSError, RuntimeError, ValueError):
                pass
            messagebox.showerror("无法切换配置", f"当前档案保存失败：{exc}")
            return
        self._load_config_into_form()
        self._loaded_profile_name = target_name
        self._config_edit_guard.mark_saved(self._config_form_state())

    def _current_memory_scope(self) -> MemoryScope:
        profile_name = self.active_profile_variable.get()
        profile = self.config.profiles[profile_name]
        identity = ConversationIdentity(
            channel_type=profile.channel_type,
            channel_account_id=self.channel_account_id_variable.get(),
            conversation_id=self.conversation_id_variable.get(),
            participant_id=self.participant_id_variable.get(),
        )
        return MemoryScope(
            identity=identity,
            default_subject_id=self.persona_id_variable.get().strip() or "default",
            default_scenario_id=self.scenario_id_variable.get().strip(),
        )

    def _clone_profile(self) -> None:
        if not self._confirm_config_transition("新建配置副本"):
            return
        name = simpledialog.askstring("新建配置", "请输入新平台/会话配置名称：", parent=self.root)
        if not name or not name.strip():
            return
        normalized = name.strip().lower().replace(" ", "_")
        if normalized in self.config.profiles:
            messagebox.showerror("名称重复", "该配置名称已经存在。")
            return
        profile = copy.deepcopy(self.config.current_profile())
        profile.name = normalized
        profile.conversation_id = f"{normalized}_active_chat"
        profile.participant_id = f"{normalized}_contact"
        self.config.profiles[normalized] = profile
        self.config.active_profile = normalized
        self._load_config_into_form()
        self._loaded_profile_name = normalized
        self._config_edit_guard.mark_dirty()

    def _auto_send_toggled(self) -> None:
        if not self.auto_send_variable.get():
            return
        confirmed = messagebox.askyesno(
            "确认开启自动发送",
            "OCR 模拟操作不能保证账号不受限制。仅低风险候选会自动发送，薪资、合同、付款、身份、链接和强承诺仍会暂停。是否继续？",
            parent=self.root,
        )
        if not confirmed:
            self.auto_send_variable.set(False)

    def _schedule_mouse_capture(self, target: str) -> None:
        self.status_variable.set("请在 3 秒内把鼠标移到目标位置…")
        self.root.after(3000, lambda: self._capture_mouse(target))

    def _capture_reference_window(self) -> None:
        try:
            region = WindowLayoutResolver().current_window_region(
                [
                    item.strip()
                    for item in self.window_titles_variable.get().replace("，", ",").split(",")
                    if item.strip()
                ]
            )
        except WindowLayoutError as exc:
            messagebox.showerror("无法读取目标窗口", str(exc))
            return
        profile_name = self.active_profile_variable.get()
        self.config.profiles[profile_name].reference_window_region = region
        self.window_relative_variable.set(True)
        self.status_variable.set(
            f"已记录参考窗口：{region.width}×{region.height}；移动或缩放后会自动换算坐标"
        )

    def _capture_mouse(self, target: str) -> None:
        import pyautogui

        position = pyautogui.position()
        if target == "region_start":
            self.region_x_variable.set(str(position.x))
            self.region_y_variable.set(str(position.y))
        elif target == "region_end":
            start_x = int(self.region_x_variable.get())
            start_y = int(self.region_y_variable.get())
            self.region_width_variable.set(str(max(1, position.x - start_x)))
            self.region_height_variable.set(str(max(1, position.y - start_y)))
        elif target == "header_start":
            self.header_x_variable.set(str(position.x))
            self.header_y_variable.set(str(position.y))
        elif target == "header_end":
            start_x = int(self.header_x_variable.get())
            start_y = int(self.header_y_variable.get())
            self.header_width_variable.set(str(max(1, position.x - start_x)))
            self.header_height_variable.set(str(max(1, position.y - start_y)))
        elif target == "search_point":
            self.search_x_variable.set(str(position.x))
            self.search_y_variable.set(str(position.y))
        elif target == "results_start":
            self.results_x_variable.set(str(position.x))
            self.results_y_variable.set(str(position.y))
        elif target == "results_end":
            start_x = int(self.results_x_variable.get())
            start_y = int(self.results_y_variable.get())
            self.results_width_variable.set(str(max(1, position.x - start_x)))
            self.results_height_variable.set(str(max(1, position.y - start_y)))
        else:
            self.input_x_variable.set(str(position.x))
            self.input_y_variable.set(str(position.y))
        self.status_variable.set(f"已读取鼠标坐标：{position.x}, {position.y}")

    def _engagement_profiles_changed(self, profiles: EngagementProfiles) -> None:
        self.controller.update_engagement_profiles(profiles)
        scenario = profiles.active_scenario()
        if hasattr(self, "scenario_id_variable"):
            self.scenario_id_variable.set(scenario.scenario_id)
            self.persona_id_variable.set(scenario.default_persona_id)
        self.status_variable.set(f"当前场景已切换为：{scenario.display_name}")

    def _career_engagement_changed(self, profiles: EngagementProfiles) -> None:
        self.engagement_tab.profiles = profiles
        self.engagement_tab.refresh()
        self._engagement_profiles_changed(profiles)

    def _generate_proactive_task(
        self,
        task: ProactiveTask,
        scheduled_run_date: str = "",
    ) -> None:
        if not self._save_from_form(show_confirmation=False):
            return
        try:
            self.controller.generate_proactive_draft(
                task,
                scheduled_run_date=scheduled_run_date,
            )
            self.notebook.select(self.runtime_tab)
            self.status_variable.set("正在生成主动消息草稿…")
        except RuntimeError as exc:
            messagebox.showerror("无法生成主动消息", str(exc))

    def _poll_proactive_tasks(self) -> None:
        try:
            profiles = self.engagement_repository.load()
            due = ProactiveTaskScheduler.due_tasks(
                list(profiles.proactive_tasks.values()), datetime.now()
            )
            if (
                due
                and self.controller.pending_reply is None
                and not self.controller.proactive_generation_in_progress
            ):
                task = due[0]
                self._generate_proactive_task(
                    task,
                    scheduled_run_date=datetime.now().date().isoformat(),
                )
        finally:
            self.root.after(30_000, self._poll_proactive_tasks)

    def _browse_easyocr_python(self) -> None:
        path = filedialog.askopenfilename(
            title="选择 EasyOCR Python",
            filetypes=(("Python", "python.exe"), ("所有文件", "*.*")),
        )
        if path:
            self.easyocr_python_variable.set(path)

    def _browse_easyocr_models(self) -> None:
        path = filedialog.askdirectory(title="选择 EasyOCR 模型目录")
        if path:
            self.easyocr_models_variable.set(path)

    def _browse_tesseract(self) -> None:
        path = filedialog.askopenfilename(
            title="选择 tesseract.exe",
            filetypes=(("Tesseract", "tesseract.exe"), ("所有文件", "*.*")),
        )
        if path:
            self.tesseract_executable_variable.set(path)

    def _start(self) -> None:
        if self._save_from_form(show_confirmation=False):
            self.controller.start()

    def _stop(self) -> None:
        self.controller.stop()
        self.status_variable.set("正在停止…")

    def _toggle_automation_pause(self) -> None:
        if not self.controller.is_running:
            messagebox.showinfo("尚未监听", "请先点击“启动监听”。")
            return
        self.controller.toggle_automation_pause()

    def _test_ocr(self) -> None:
        if self._save_from_form(show_confirmation=False):
            try:
                self.controller.test_ocr()
            except RuntimeError as exc:
                messagebox.showerror("无法测试", str(exc))

    def _readiness_check(self) -> None:
        if not self._save_from_form(show_confirmation=False):
            return
        profile = self.config.current_profile()
        profiles = self.engagement_repository.load()
        scenario = profiles.active_scenario()
        failures: list[str] = []
        warnings: list[str] = []
        if not self.api_key_store.get(self.config.model.provider):
            failures.append("当前模型的 API Key 尚未配置")
        if not self.config.ocr.easyocr_python or not self.config.ocr.easyocr_model_directory:
            failures.append("EasyOCR 运行环境或模型目录尚未配置")
        if scenario.access_mode == "allowlist_only" and not any(
            contact.enabled and contact.scenario_id == scenario.scenario_id
            for contact in profiles.contacts.values()
        ):
            failures.append("当前场景是仅允许列表，但还没有启用的联系人")
        if not profile.contact_routing_enabled:
            warnings.append("尚未启用联系人规则路由，将使用单会话守卫模式")
        if profile.auto_send_low_risk:
            warnings.append("当前已启用低风险自动回复；首次测试建议关闭")
        if profile.input_point == Point(600, 850):
            warnings.append("输入框仍是默认坐标，发送测试前应重新取点")
        if profile.chat_region == Rect(0, 0, 800, 700):
            warnings.append("聊天截图区域仍是默认值，建议重新校准")
        if failures:
            messagebox.showerror(
                "尚未准备好",
                "需要处理：\n- " + "\n- ".join(failures)
                + (("\n\n建议：\n- " + "\n- ".join(warnings)) if warnings else ""),
            )
            return
        messagebox.showinfo(
            "可以开始只读测试",
            f"当前场景：{scenario.display_name}\n模型：{self.config.model.model}\n"
            + (("\n建议：\n- " + "\n- ".join(warnings)) if warnings else "\n配置检查通过。")
            + "\n\n下一步请点击“单次 OCR 测试”，不会发送消息。",
        )

    def _candidate_selected(self) -> None:
        index = self.selected_candidate_variable.get()
        self.reply_editor.delete("1.0", tk.END)
        self.reply_editor.insert("1.0", self.candidate_text_variables[index].get())
        self._refresh_risk_label()

    def _refresh_risk_label(self) -> None:
        text = self.reply_editor.get("1.0", tk.END).strip()
        risk, reasons = classify_reply_risk(text)
        if risk is ReplyRisk.REVIEW:
            self.risk_variable.set(f"需要确认：{'、'.join(reasons)}")
        else:
            self.risk_variable.set("低风险（仍请核对事实）")

    def _send(self) -> None:
        text = self.reply_editor.get("1.0", tk.END).strip()
        if not text:
            messagebox.showwarning("没有回复", "请先选择或输入回复。")
            return
        risk, reasons = classify_reply_risk(text)
        if risk is ReplyRisk.REVIEW and not messagebox.askyesno(
            "高影响内容确认",
            f"这条回复涉及：{'、'.join(reasons)}。请确认事实和承诺均准确，是否发送？",
            parent=self.root,
        ):
            return
        try:
            self.controller.request_send(
                text,
                selected_candidate_index=self.selected_candidate_variable.get(),
                expected_generation_id=self.current_generation_id,
            )
        except RuntimeError as exc:
            messagebox.showerror("无法发送", str(exc))

    def _skip(self) -> None:
        self.controller.skip_pending()
        self._clear_candidates()

    def _poll_events(self) -> None:
        while True:
            try:
                event = self.event_queue.get_nowait()
            except queue.Empty:
                break
            self._handle_event(event)
        self.root.after(100, self._poll_events)

    def _handle_event(self, event: ControllerEvent) -> None:
        if event.message:
            self.status_variable.set(event.message)
        if event.kind == "transcript" and isinstance(event.data, list):
            self._show_transcript(event.data)
        elif event.kind == "pending" and isinstance(event.data, PendingReply):
            self._show_pending(event.data)
        elif event.kind == "proactive_task_recorded":
            profiles = self.engagement_repository.load()
            self.engagement_tab.profiles = profiles
            self.engagement_tab.refresh()
        elif event.kind in {"sent", "skipped"}:
            self._clear_candidates()

    def _show_transcript(self, messages: list[ChatMessage]) -> None:
        lines = [
            (
                f"[{DIRECTION_LABELS[message.direction]}·{message.sender_name}] {message.text}"
                if message.sender_name
                else f"[{DIRECTION_LABELS[message.direction]}] {message.text}"
            )
            for message in messages
        ]
        self.transcript_text.configure(state=tk.NORMAL)
        self.transcript_text.delete("1.0", tk.END)
        self.transcript_text.insert("1.0", "\n\n".join(lines) or "未识别到聊天文字")
        self.transcript_text.configure(state=tk.DISABLED)

    def _show_pending(self, pending: PendingReply) -> None:
        self.current_generation_id = pending.generation_id
        for index, candidate in enumerate(pending.bundle.candidates):
            self.candidate_text_variables[index].set(candidate.text)
            self.candidate_tone_variables[index].set(candidate.tone)
        self.selected_candidate_variable.set(pending.bundle.best_index)
        self._candidate_selected()

    def _clear_candidates(self) -> None:
        self.current_generation_id = ""
        for variable in self.candidate_text_variables + self.candidate_tone_variables:
            variable.set("")
        self.reply_editor.delete("1.0", tk.END)
        self.risk_variable.set("等待候选")

    def _close(self) -> None:
        if not self._confirm_config_transition("关闭窗口"):
            return
        self.controller.close()
        self.root.destroy()


def launch(initial_surface: ProductSurface | str | None = None) -> None:
    root = tk.Tk()
    if initial_surface is not None:
        surface = (
            initial_surface
            if isinstance(initial_surface, ProductSurface)
            else ProductSurface(initial_surface)
        )
        _mount_product_surface(root, surface)
    else:
        ProductSelectionHome(
            root,
            on_select=lambda surface: _mount_product_surface(root, surface),
            catalog=_installed_product_catalog(),
        )
    root.mainloop()


def _installed_product_catalog() -> ProductSurfaceCatalog:
    configured_modules = {
        item.strip()
        for item in os.getenv("DESKTOP_REPLY_ENABLED_PRODUCT_MODULES", "").split(",")
        if item.strip()
    }
    available_surfaces = (
        ProductSurface.CONVERSATION,
        ProductSurface.JOB_SEEKER,
    )
    enabled: list[ProductSurface] = [
        surface
        for surface in available_surfaces
        if not configured_modules or surface.value in configured_modules
    ]
    return ProductSurfaceCatalog(enabled_surfaces=enabled)


def _mount_product_surface(root: tk.Tk, surface: ProductSurface) -> None:
    DesktopReplyApplication(root, surface)
