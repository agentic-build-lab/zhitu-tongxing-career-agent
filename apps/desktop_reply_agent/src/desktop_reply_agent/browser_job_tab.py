from __future__ import annotations

import threading
import tkinter as tk
from queue import Empty, Queue
from tkinter import messagebox, ttk
from tkinter.scrolledtext import ScrolledText
from typing import Callable
from urllib.parse import urlparse

from .browser_automation import BrowserRuntime
from .boss_platform_access import BossPlatformAccessController
from .browser_companion_sync import BrowserCompanionSyncService
from .boss_job_adapter import (
    BossJobAdapter,
    BossLoginRequired,
    BossVerificationRequired,
)
from .broad_job_discovery import BroadJobDiscoveryService
from .career_store import CareerRepository
from .candidate_automation_store import CandidateAutomationStore
from .job_import_service import JobImportService
from .job_source_adapter import (
    BrowserJobListing,
    GenericStructuredJobAdapter,
    JobDiscoveryRequest,
)


class BrowserJobTab:
    def __init__(
        self,
        parent: ttk.Notebook,
        repository: CareerRepository,
        on_imported: Callable[[], None],
        runtime: BrowserRuntime | None = None,
    ) -> None:
        self.frame = ttk.Frame(parent, padding=8)
        self.repository = repository
        self.on_imported = on_imported
        self.runtime = runtime or BrowserRuntime()
        self.automation_store = CandidateAutomationStore(
            repository.path.with_name("candidate_automation.sqlite3")
        )
        self.boss_access = BossPlatformAccessController(self.automation_store)
        self.adapters = {
            "BOSS直聘（真实平台）": BossJobAdapter(self.runtime),
            "通用结构化招聘网页": GenericStructuredJobAdapter(self.runtime),
        }
        self.broad_discovery_service = BroadJobDiscoveryService(
            repository,
            self.adapters["BOSS直聘（真实平台）"],
        )
        self.adapter_variable = tk.StringVar(value="BOSS直聘（真实平台）")
        self.import_service = JobImportService(repository)
        self.passive_sync_service = BrowserCompanionSyncService(repository)
        self.passive_sync_running = False
        self.passive_sync_results: Queue[object] = Queue()
        self.results: list[BrowserJobListing] = []
        self.url_variable = tk.StringVar(
            value=BossJobAdapter.build_entry_url("101010100")
        )
        self.keyword_variable = tk.StringVar()
        self.city_variable = tk.StringVar(value="北京｜101010100")
        self.headless_variable = tk.BooleanVar(value=True)
        self.maximum_results_variable = tk.StringVar(value="50")
        self.status_variable = tk.StringVar(
            value="已按 BOSS 直聘和北京自动配置岗位页地址"
        )
        self.login_session_running = False
        self.collection_session_running = False
        self.verification_required = bool(
            self.broad_discovery_service.manual_pause_status()
        )
        self.manual_probe_allowed = False
        self.broad_discovery_active = False
        self._broad_discovery_generation = 0
        self._broad_discovery_timer_id: object | None = None
        self._broad_discovery_worker_generation: int | None = None
        self._build()
        if self.verification_required:
            self.collect_button.configure(state="disabled")
            self.status_variable.set(
                "BOSS自动探索仍处于人工验证/登录暂停；请打开独立登录窗口，"
                "关闭后再手动执行一次只读采集验证"
            )
        self.frame.after(2_000, self._start_passive_sync)

    def _build(self) -> None:
        controls = ttk.LabelFrame(self.frame, text="浏览器岗位采集", padding=10)
        controls.pack(fill=tk.X)
        ttk.Label(controls, text="岗位源").grid(row=0, column=0, sticky="w")
        self.adapter_selector = ttk.Combobox(
            controls,
            textvariable=self.adapter_variable,
            values=tuple(self.adapters),
            state="readonly",
            width=24,
        )
        self.adapter_selector.grid(row=0, column=1, sticky="w", padx=6)
        self.adapter_selector.bind("<<ComboboxSelected>>", self._adapter_changed)
        ttk.Label(controls, text="关键词").grid(row=0, column=2, sticky="e")
        self.keyword_entry = ttk.Entry(
            controls,
            textvariable=self.keyword_variable,
            width=22,
        )
        self.keyword_entry.grid(
            row=0, column=3, sticky="ew", padx=6
        )
        self.keyword_entry.bind("<Return>", self._build_search_url)
        self.city_selector = ttk.Combobox(
            controls,
            textvariable=self.city_variable,
            values=(
                "全国｜100010000",
                "北京｜101010100",
                "上海｜101020100",
                "广州｜101280100",
                "深圳｜101280600",
                "杭州｜101210100",
                "南京｜101190100",
                "成都｜101270100",
                "武汉｜101200100",
                "西安｜101110100",
            ),
            state="readonly",
            width=17,
        )
        self.city_selector.grid(row=0, column=4, sticky="e")
        self.city_selector.bind("<<ComboboxSelected>>", self._city_changed)
        ttk.Button(
            controls,
            text="生成搜索地址",
            command=self._build_search_url,
        ).grid(row=0, column=5, sticky="e", padx=(6, 0))
        ttk.Label(controls, text="招聘页网址").grid(row=1, column=0, sticky="w")
        ttk.Entry(controls, textvariable=self.url_variable, width=78).grid(
            row=1, column=1, columnspan=5, sticky="ew", padx=6, pady=6
        )
        ttk.Label(controls, text="单次上限").grid(row=2, column=0, sticky="w", pady=6)
        tk.Spinbox(
            controls,
            from_=1,
            to=500,
            textvariable=self.maximum_results_variable,
            width=8,
        ).grid(row=2, column=1, sticky="w", padx=6)
        ttk.Checkbutton(
            controls,
            text="后台无界面采集（不占鼠标）",
            variable=self.headless_variable,
        ).grid(row=2, column=2, sticky="w", padx=6)
        self.broad_discovery_button = ttk.Button(
            controls,
            text="启动多方向自动探索",
            command=self._toggle_broad_discovery,
        )
        self.broad_discovery_button.grid(row=2, column=3, sticky="e", padx=6)
        self.login_button = ttk.Button(
            controls,
            text="登录入口已迁移到网页安全中心",
            command=self._open_login_window,
            state="disabled",
        )
        self.login_button.grid(row=2, column=4, sticky="e", padx=6)
        self.collect_button = ttk.Button(
            controls,
            text="开始后台采集",
            command=self._collect,
        )
        self.collect_button.grid(row=2, column=5, sticky="e")
        ttk.Label(
            controls,
            text=(
                "当前权限：只读。浏览器使用独立本地资料目录，不读取日常Chrome配置，"
                "不会填写申请表或点击提交。"
            ),
        ).grid(row=3, column=0, columnspan=6, sticky="w", pady=(4, 0))
        ttk.Label(controls, textvariable=self.status_variable).grid(
            row=4, column=0, columnspan=6, sticky="w", pady=(4, 0)
        )
        controls.columnconfigure(3, weight=1)

        pane = ttk.Panedwindow(self.frame, orient=tk.HORIZONTAL)
        pane.pack(fill=tk.BOTH, expand=True, pady=(8, 0))
        left = ttk.Frame(pane)
        right = ttk.LabelFrame(pane, text="采集详情与证据", padding=8)
        pane.add(left, weight=2)
        pane.add(right, weight=1)
        self.result_tree = ttk.Treeview(
            left,
            columns=("company", "title", "city", "salary", "complete"),
            show="headings",
            height=20,
        )
        for name, title, width in (
            ("company", "公司", 140),
            ("title", "岗位", 180),
            ("city", "地点", 100),
            ("salary", "薪资", 100),
            ("complete", "完整度", 66),
        ):
            self.result_tree.heading(name, text=title)
            self.result_tree.column(name, width=width)
        self.result_tree.pack(fill=tk.BOTH, expand=True)
        self.result_tree.bind("<<TreeviewSelect>>", self._result_selected)
        actions = ttk.Frame(left)
        actions.pack(fill=tk.X, pady=6)
        ttk.Button(actions, text="导入选中岗位", command=self._import_selected).pack(
            side=tk.LEFT
        )
        ttk.Button(actions, text="导入全部线索（自动分级）", command=self._import_all).pack(
            side=tk.LEFT, padx=6
        )
        self.detail_text = ScrolledText(right, wrap=tk.WORD)
        self.detail_text.pack(fill=tk.BOTH, expand=True)

    def _request(self, *, headless: bool | None = None) -> JobDiscoveryRequest:
        try:
            maximum_results = int(self.maximum_results_variable.get().strip())
        except ValueError as exc:
            raise ValueError("单次上限必须填写整数") from exc
        adapter = self.adapters[self.adapter_variable.get()]
        return JobDiscoveryRequest(
            url=self._resolved_url(adapter),
            adapter_id=adapter.adapter_id,
            headless=self.headless_variable.get() if headless is None else headless,
            maximum_results=maximum_results,
        )

    def _collect(self) -> None:
        if self.broad_discovery_active:
            messagebox.showinfo("自动探索正在运行", "请先停止多方向自动探索。")
            return
        is_boss = isinstance(
            self.adapters[self.adapter_variable.get()],
            BossJobAdapter,
        )
        if self.verification_required and is_boss and not self.manual_probe_allowed:
            messagebox.showinfo(
                "需要人工验证",
                "BOSS已要求安全验证。请先打开独立登录窗口并按页面提示完成验证。",
            )
            return
        if self.login_session_running:
            messagebox.showinfo(
                "请先完成登录",
                "独立登录窗口仍在运行。请完成登录并关闭该窗口后，再开始后台采集。",
            )
            return
        if self.collection_session_running:
            messagebox.showinfo("采集正在运行", "请等待当前岗位采集任务结束。")
            return
        try:
            request = self._request()
            request.validate()
            if not is_boss and self._is_boss_url(request.url):
                raise ValueError(
                    "通用结构化适配器禁止访问BOSS；必须经过统一平台安全门"
                )
        except ValueError as exc:
            messagebox.showerror("采集参数无效", str(exc))
            return
        self.collection_session_running = True
        if is_boss:
            self.manual_probe_allowed = False
        self.login_button.configure(state="disabled")
        self.collect_button.configure(state="disabled")
        self.status_variable.set("正在后台读取网页，不会移动鼠标……")
        adapter = self.adapters[self.adapter_variable.get()]
        access_grant = None
        if is_boss:
            try:
                access_grant = self.boss_access.reserve(
                    entry_point="legacy_desktop:manual_collection",
                    operation_kind="job_discovery",
                )
            except Exception as exc:
                self.collection_session_running = False
                self.login_button.configure(state="disabled")
                self.collect_button.configure(state="normal")
                self._show_error("BOSS安全门已阻止访问", exc)
                return

        def worker() -> None:
            try:
                results = adapter.discover(request)
            except Exception as exc:
                if access_grant is not None:
                    self.boss_access.fail(access_grant, exc)
                self.frame.after(
                    0,
                    lambda error=exc: self._finish_collection_error(error),
                )
                return
            if access_grant is not None:
                self.boss_access.finish_read(
                    access_grant,
                    result_category="manual_collection_completed",
                    result_detail=f"只读采集返回{len(results)}条本地结果",
                )
            self.frame.after(0, lambda values=results: self._finish_collection(values))

        threading.Thread(target=worker, name="job-browser-collector", daemon=True).start()

    def _adapter_changed(self, _event=None) -> None:
        is_boss = isinstance(self.adapters[self.adapter_variable.get()], BossJobAdapter)
        if is_boss:
            self._resolved_url(self.adapters[self.adapter_variable.get()])
        elif self._is_boss_url(self.url_variable.get()):
            self.url_variable.set("")
        self.collect_button.configure(
            state=(
                "disabled"
                if is_boss
                and self.verification_required
                and not self.manual_probe_allowed
                else "normal"
            )
        )
        self.city_selector.configure(state="readonly" if is_boss else "disabled")
        self.status_variable.set(
            "BOSS岗位页地址已自动配置；适配器使用独立登录会话和只读权限"
            if is_boss
            else "通用适配器读取企业官网的JobPosting结构化数据"
        )

    @staticmethod
    def _is_boss_url(value: str) -> bool:
        hostname = (urlparse(value.strip()).hostname or "").casefold()
        return hostname in {"www.zhipin.com", "m.zhipin.com"}

    def _selected_city_code(self) -> str:
        return self.city_variable.get().rsplit("｜", 1)[-1]

    def _resolved_url(self, adapter: object) -> str:
        value = self.url_variable.get().strip()
        if not isinstance(adapter, BossJobAdapter):
            return value
        if value and self._is_boss_url(value):
            return value
        default_url = adapter.build_entry_url(self._selected_city_code())
        self.url_variable.set(default_url)
        return default_url

    def _city_changed(self, _event=None) -> None:
        adapter = self.adapters[self.adapter_variable.get()]
        if not isinstance(adapter, BossJobAdapter):
            return
        keyword = self.keyword_variable.get().strip()
        city_code = self._selected_city_code()
        self.url_variable.set(
            adapter.build_search_url(keyword, city_code)
            if keyword
            else adapter.build_entry_url(city_code)
        )
        self.status_variable.set("已根据 BOSS 直聘和所选城市更新岗位页地址")

    def _build_search_url(self, _event=None) -> None:
        adapter = self.adapters[self.adapter_variable.get()]
        if not isinstance(adapter, BossJobAdapter):
            messagebox.showinfo("无需生成", "通用适配器请直接粘贴招聘官网或岗位详情页网址。")
            return
        try:
            city_code = self._selected_city_code()
            keyword = self.keyword_variable.get().strip()
            self.url_variable.set(
                adapter.build_search_url(keyword, city_code)
                if keyword
                else adapter.build_entry_url(city_code)
            )
            self.status_variable.set(
                "已生成 BOSS 搜索地址"
                if keyword
                else "未填写关键词，已使用 BOSS 城市岗位入口"
            )
        except ValueError as exc:
            messagebox.showerror("搜索条件无效", str(exc))

    def _open_login_window(self) -> None:
        # This legacy desktop path is intentionally incapable of reserving a
        # network lease or launching a browser.  Owner login is centralized in
        # the authenticated loopback Web/Codex endpoint.
        self.status_variable.set(
            "桌面登录入口已退役；请使用网页安全中心或 Codex 本地安全入口。"
        )
        messagebox.showinfo(
            "桌面登录入口已退役",
            "请从网页安全中心或 Codex 本地入口打开唯一的 BOSS 专用登录窗口。",
        )

    def _finish_login_session(self) -> None:
        self.login_session_running = False
        # Closing a login window is not proof that login/verification succeeded.
        # Permit exactly one explicit read-only probe; only its success clears pause.
        self.manual_probe_allowed = True
        self.login_button.configure(state="disabled")
        self.collect_button.configure(state="normal")
        self.status_variable.set(
            "登录窗口已关闭；请手动点击一次“开始后台采集”验证会话，"
            "成功后才会恢复自动探索"
        )

    def _finish_login_error(self, exc: Exception) -> None:
        self.login_session_running = False
        self.manual_probe_allowed = False
        self.login_button.configure(state="disabled")
        self.collect_button.configure(
            state="disabled" if self.verification_required else "normal"
        )
        self._show_error("登录浏览器异常", exc)

    def _finish_collection(self, results: list[BrowserJobListing]) -> None:
        self.collection_session_running = False
        if isinstance(self.adapters[self.adapter_variable.get()], BossJobAdapter):
            self.broad_discovery_service.clear_manual_pause()
            self.verification_required = False
            self.manual_probe_allowed = False
        self.login_button.configure(state="disabled")
        self.collect_button.configure(state="normal")
        self._apply_results(results)

    def _finish_collection_error(self, exc: Exception) -> None:
        self.collection_session_running = False
        self.login_button.configure(state="disabled")
        self.verification_required = isinstance(
            exc,
            (BossVerificationRequired, BossLoginRequired),
        )
        if self.verification_required:
            self.broad_discovery_service.record_manual_pause(exc)
        self.manual_probe_allowed = False
        self.collect_button.configure(
            state="disabled" if self.verification_required else "normal"
        )
        self._show_error("岗位采集失败", exc)

    def _apply_results(self, results: list[BrowserJobListing]) -> None:
        self.results = results
        self.result_tree.delete(*self.result_tree.get_children())
        for index, item in enumerate(results):
            self.result_tree.insert(
                "",
                tk.END,
                iid=str(index),
                values=(
                    item.company_name or "待解析",
                    item.job_title,
                    item.city,
                    item.salary_text,
                    f"{item.completeness}%",
                ),
            )
        self.status_variable.set(
            f"采集完成：发现{len(results)}条；缺少公司或JD的线索不会直接进入投递库"
        )
        if results:
            self.result_tree.selection_set("0")
            self._result_selected()

    def _result_selected(self, _event=None) -> None:
        selection = self.result_tree.selection()
        if not selection:
            return
        item = self.results[int(selection[0])]
        lines = [
            f"公司：{item.company_name or '待解析'}",
            f"岗位：{item.job_title}",
            f"地点：{item.city or '未知'}",
            f"薪资：{item.salary_text or '未知'}",
            f"来源：{item.source}",
            f"详情页：{item.detail_url}",
            f"采集页面：{item.source_page_url}",
            f"证据文件：{item.evidence_path}",
            f"完整度：{item.completeness}%",
            "",
            "岗位描述：",
            item.jd_text or "当前只是列表线索，需要对应平台详情页适配器继续解析。",
        ]
        self.detail_text.delete("1.0", tk.END)
        self.detail_text.insert("1.0", "\n".join(lines))

    def _import_selected(self) -> None:
        selection = self.result_tree.selection()
        if not selection:
            messagebox.showinfo("请选择岗位", "请先选择一条采集结果。")
            return
        self._import([self.results[int(value)] for value in selection])

    def _import_all(self) -> None:
        self._import(self.results)

    def _import(self, values: list[BrowserJobListing]) -> None:
        if not values:
            messagebox.showinfo("没有结果", "当前没有可导入岗位。")
            return
        try:
            result = self.import_service.import_listings(values)
        except Exception as exc:
            self._show_error("岗位导入失败", exc)
            return
        self.on_imported()
        self.status_variable.set(
            f"导入完成：新增{result.created}，更新{result.updated}，跳过{result.skipped}"
        )
        messagebox.showinfo(
            "导入完成",
            f"新增 {result.created} 条，更新 {result.updated} 条，"
            f"因信息不完整跳过 {result.skipped} 条。",
        )

    def _show_error(self, title: str, exc: Exception) -> None:
        self.status_variable.set(str(exc))
        messagebox.showerror(title, str(exc))

    def _toggle_broad_discovery(self) -> None:
        if self.broad_discovery_active:
            self.broad_discovery_active = False
            self._invalidate_broad_discovery_run()
            self.broad_discovery_button.configure(text="启动多方向自动探索")
            self.login_button.configure(state="disabled")
            self.collect_button.configure(
                state="disabled" if self.verification_required else "normal"
            )
            self.status_variable.set("多方向自动探索将在当前任务结束后停止")
            return
        if self.login_session_running or self.collection_session_running:
            messagebox.showinfo("浏览器正在使用", "请等待当前登录或采集任务结束。")
            return
        if self.verification_required:
            messagebox.showinfo(
                "需要人工验证",
                "BOSS已要求安全验证，请先使用独立登录窗口完成验证。",
            )
            return
        try:
            plan_status = self.broad_discovery_service.inspect_plan()
            if plan_status.completed:
                plan_status = self.broad_discovery_service.start_new_cycle()
        except Exception as exc:
            self._show_error("读取自动探索计划失败", exc)
            return
        self.broad_discovery_active = True
        self._invalidate_broad_discovery_run()
        generation = self._broad_discovery_generation
        self.broad_discovery_button.configure(text="停止多方向自动探索")
        self.login_button.configure(state="disabled")
        self.collect_button.configure(state="disabled")
        self.status_variable.set(
            f"多方向自动探索第{plan_status.cycle + 1}轮已启动："
            f"已完成{plan_status.completed_task_count}/{plan_status.task_count}，"
            "正在执行下一条低频搜索任务……"
        )
        self._run_next_broad_discovery_task(generation)

    def _invalidate_broad_discovery_run(self) -> None:
        self._broad_discovery_generation += 1
        timer_id = self._broad_discovery_timer_id
        self._broad_discovery_timer_id = None
        if timer_id is not None:
            try:
                self.frame.after_cancel(timer_id)
            except Exception:
                pass

    def _schedule_next_broad_discovery_task(self, generation: int) -> None:
        if (
            not self.broad_discovery_active
            or generation != self._broad_discovery_generation
        ):
            return

        def scheduled() -> None:
            self._broad_discovery_timer_id = None
            if generation != self._broad_discovery_generation:
                return
            self._run_next_broad_discovery_task(generation)

        self._broad_discovery_timer_id = self.frame.after(60_000, scheduled)

    def _run_next_broad_discovery_task(self, generation: int | None = None) -> None:
        run_generation = (
            self._broad_discovery_generation if generation is None else generation
        )
        if (
            run_generation != self._broad_discovery_generation
            or not self.broad_discovery_active
            or self.collection_session_running
        ):
            return
        self.collection_session_running = True
        self._broad_discovery_worker_generation = run_generation
        try:
            access_grant = self.boss_access.reserve(
                entry_point="legacy_desktop:broad_discovery",
                operation_kind="job_discovery",
            )
        except Exception as exc:
            self.collection_session_running = False
            self._broad_discovery_worker_generation = None
            self._finish_broad_discovery_error(exc, run_generation)
            return

        def worker() -> None:
            try:
                result = self.broad_discovery_service.execute_next(
                    maximum_results=100,
                    headless=True,
                )
            except Exception as exc:
                self.boss_access.fail(access_grant, exc)
                self.frame.after(
                    0,
                    lambda error=exc, token=run_generation: (
                        self._finish_broad_discovery_error(error, token)
                    ),
                )
                return
            self.boss_access.finish_read(
                access_grant,
                result_category="broad_discovery_step_completed",
                result_detail=f"只读发现任务返回{result.detected}条结果",
            )
            self.frame.after(
                0,
                lambda value=result, token=run_generation: (
                    self._finish_broad_discovery_step(value, token)
                ),
            )

        threading.Thread(
            target=worker,
            name="broad-job-discovery",
            daemon=True,
        ).start()

    def _finish_broad_discovery_step(self, result, generation: int | None = None) -> None:
        run_generation = (
            self._broad_discovery_generation if generation is None else generation
        )
        if self._broad_discovery_worker_generation == run_generation:
            self.collection_session_running = False
            self._broad_discovery_worker_generation = None
        self.on_imported()
        if run_generation != self._broad_discovery_generation:
            return
        if result.completed:
            self.broad_discovery_active = False
            self._invalidate_broad_discovery_run()
            self.broad_discovery_button.configure(text="启动多方向自动探索")
            self.login_button.configure(state="disabled")
            self.collect_button.configure(state="normal")
            self.status_variable.set(
                f"多方向探索第{result.cycle + 1}轮完成："
                f"共{result.task_count}个搜索任务"
            )
            return
        self.status_variable.set(
            f"自动探索第{result.cycle + 1}轮 "
            f"{result.completed_task_count}/{result.task_count} "
            f"({result.completion_percent}%)："
            f"{result.direction}｜{result.keyword}｜{result.city}；"
            f"发现{result.detected}，新增{result.created}，更新{result.updated}；"
            "60秒后继续"
        )
        if self.broad_discovery_active:
            self._schedule_next_broad_discovery_task(run_generation)

    def _finish_broad_discovery_error(
        self,
        exc: Exception,
        generation: int | None = None,
    ) -> None:
        run_generation = (
            self._broad_discovery_generation if generation is None else generation
        )
        if self._broad_discovery_worker_generation == run_generation:
            self.collection_session_running = False
            self._broad_discovery_worker_generation = None
        if run_generation != self._broad_discovery_generation:
            return
        self.broad_discovery_active = False
        self._invalidate_broad_discovery_run()
        self.broad_discovery_button.configure(text="启动多方向自动探索")
        self.verification_required = isinstance(
            exc,
            (BossVerificationRequired, BossLoginRequired),
        )
        self.manual_probe_allowed = False
        self.login_button.configure(state="disabled")
        self.collect_button.configure(
            state="disabled" if self.verification_required else "normal"
        )
        self.status_variable.set(f"多方向自动探索已暂停：{exc}")
        if self.verification_required:
            messagebox.showinfo("自动探索已暂停", str(exc))
        else:
            messagebox.showerror("自动探索异常", str(exc))

    def _start_passive_sync(self) -> None:
        if self.passive_sync_running:
            return
        self.passive_sync_running = True

        def worker() -> None:
            try:
                result = self.passive_sync_service.sync()
            except Exception as exc:
                result = exc
            self.passive_sync_results.put(result)

        threading.Thread(
            target=worker,
            name="browser-companion-passive-sync",
            daemon=True,
        ).start()
        self.frame.after(100, self._poll_passive_sync_result)

    def _poll_passive_sync_result(self) -> None:
        try:
            result = self.passive_sync_results.get_nowait()
        except Empty:
            if self.passive_sync_running:
                self.frame.after(100, self._poll_passive_sync_result)
            return
        self._finish_passive_sync(result)

    def _finish_passive_sync(self, result) -> None:
        self.passive_sync_running = False
        if isinstance(result, Exception):
            self.status_variable.set(
                f"浏览器伴侣同步已暂停60秒：{result}"
            )
            self.frame.after(60_000, self._start_passive_sync)
            return
        if result is not None and result.changed:
            self.on_imported()
            self.status_variable.set(
                f"扩展自动同步：新增{result.created}，更新{result.updated}，"
                f"处理{result.scanned_events}个页面快照"
            )
        self.frame.after(15_000, self._start_passive_sync)
