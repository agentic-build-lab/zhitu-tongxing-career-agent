from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk
from uuid import uuid4

from .engagement_profiles import (
    ContactProfile,
    EngagementProfiles,
    EngagementProfilesRepository,
    PersonaTemplate,
    ProactiveTask,
)


ACCESS_MODE_LABELS = {
    "allowlist_only": "仅允许列表",
    "open_inbox": "开放陌生会话",
}
SCHEDULE_LABELS = {"manual": "手动触发", "daily": "每天定时"}


class EngagementTab:
    def __init__(
        self,
        parent: ttk.Notebook,
        repository: EngagementProfilesRepository,
        on_profiles_changed,
        on_generate_task,
    ) -> None:
        self.repository = repository
        self.profiles = repository.load()
        self.on_profiles_changed = on_profiles_changed
        self.on_generate_task = on_generate_task
        self.frame = ttk.Frame(parent, padding=12)
        self.selected_contact_id = ""
        self.selected_persona_id = ""
        self.selected_task_id = ""
        self._build()
        self.refresh()

    def _build(self) -> None:
        header = ttk.Frame(self.frame)
        header.pack(fill=tk.X, pady=(0, 10))
        ttk.Label(header, text="当前工作场景", style="Heading.TLabel").pack(side=tk.LEFT)
        self.scenario_variable = tk.StringVar()
        self.scenario_selector = ttk.Combobox(
            header,
            textvariable=self.scenario_variable,
            state="readonly",
            width=30,
        )
        self.scenario_selector.pack(side=tk.LEFT, padx=10)
        self.scenario_selector.bind("<<ComboboxSelected>>", self._scenario_changed)
        self.scenario_status_variable = tk.StringVar()
        ttk.Label(header, textvariable=self.scenario_status_variable).pack(side=tk.LEFT)

        notebook = ttk.Notebook(self.frame)
        notebook.pack(fill=tk.BOTH, expand=True)
        self.contacts_page = ttk.Frame(notebook, padding=10)
        self.personas_page = ttk.Frame(notebook, padding=10)
        self.tasks_page = ttk.Frame(notebook, padding=10)
        notebook.add(self.contacts_page, text="联系人规则")
        notebook.add(self.personas_page, text="人设库")
        notebook.add(self.tasks_page, text="主动消息与定时汇报")
        self._build_contacts()
        self._build_personas()
        self._build_tasks()

    def _build_contacts(self) -> None:
        left = ttk.Frame(self.contacts_page)
        left.pack(side=tk.LEFT, fill=tk.Y, padx=(0, 12))
        self.contact_tree = ttk.Treeview(
            left,
            columns=("name", "persona", "relationship", "status"),
            show="headings",
            height=18,
        )
        for column, title, width in (
            ("name", "联系人", 130),
            ("persona", "人设", 100),
            ("relationship", "关系", 100),
            ("status", "权限", 110),
        ):
            self.contact_tree.heading(column, text=title)
            self.contact_tree.column(column, width=width, anchor=tk.W)
        self.contact_tree.pack(fill=tk.Y, expand=True)
        self.contact_tree.bind("<<TreeviewSelect>>", self._contact_selected)
        buttons = ttk.Frame(left)
        buttons.pack(fill=tk.X, pady=6)
        ttk.Button(buttons, text="新建联系人", command=self._new_contact).pack(side=tk.LEFT)
        ttk.Button(buttons, text="删除", command=self._delete_contact).pack(side=tk.LEFT, padx=6)

        form = ttk.LabelFrame(self.contacts_page, text="联系人交流规则", padding=10)
        form.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.contact_name_variable = tk.StringVar()
        self.contact_aliases_variable = tk.StringVar()
        self.contact_persona_variable = tk.StringVar()
        self.contact_relationship_variable = tk.StringVar()
        self.contact_enabled_variable = tk.BooleanVar(value=True)
        self.contact_group_variable = tk.BooleanVar()
        self.contact_group_members_variable = tk.StringVar()
        self.contact_auto_reply_variable = tk.BooleanVar()
        self.contact_proactive_variable = tk.BooleanVar()
        self.contact_monitor_variable = tk.BooleanVar()
        self.contact_initiative_variable = tk.BooleanVar()
        self.contact_initiative_prompt_variable = tk.StringVar()
        self.contact_initiative_interval_variable = tk.StringVar(value="180")
        self.contact_initiative_daily_limit_variable = tk.StringVar(value="2")
        self.contact_initiative_start_variable = tk.StringVar(value="08:30")
        self.contact_initiative_end_variable = tk.StringVar(value="22:30")
        self._labeled_entry(form, "显示名称", self.contact_name_variable, 0)
        self._labeled_entry(form, "识别名称（多个用逗号）", self.contact_aliases_variable, 1)
        ttk.Label(form, text="使用人设").grid(row=2, column=0, sticky="w", pady=4)
        self.contact_persona_selector = ttk.Combobox(
            form, textvariable=self.contact_persona_variable, state="readonly", width=28
        )
        self.contact_persona_selector.grid(row=2, column=1, sticky="ew", pady=4)
        self._labeled_entry(form, "双方关系", self.contact_relationship_variable, 3)
        ttk.Label(form, text="对方身份与已知信息").grid(row=4, column=0, sticky="nw", pady=4)
        self.contact_summary_text = tk.Text(form, height=4, wrap=tk.WORD)
        self.contact_summary_text.grid(row=4, column=1, sticky="ew", pady=4)
        ttk.Label(form, text="该联系人专属规则").grid(row=5, column=0, sticky="nw", pady=4)
        self.contact_instruction_text = tk.Text(form, height=4, wrap=tk.WORD)
        self.contact_instruction_text.grid(row=5, column=1, sticky="ew", pady=4)
        self._labeled_entry(
            form,
            "群成员昵称（多个用逗号）",
            self.contact_group_members_variable,
            6,
        )
        options = ttk.Frame(form)
        options.grid(row=7, column=0, columnspan=2, sticky="w", pady=6)
        ttk.Checkbutton(options, text="允许处理", variable=self.contact_enabled_variable).pack(side=tk.LEFT)
        ttk.Checkbutton(options, text="这是群聊", variable=self.contact_group_variable).pack(side=tk.LEFT, padx=10)
        ttk.Checkbutton(
            options, text="低风险自动回复", variable=self.contact_auto_reply_variable
        ).pack(side=tk.LEFT, padx=10)
        ttk.Checkbutton(
            options, text="允许主动联系", variable=self.contact_proactive_variable
        ).pack(side=tk.LEFT, padx=10)
        ttk.Checkbutton(
            options, text="轮询监控", variable=self.contact_monitor_variable
        ).pack(side=tk.LEFT, padx=10)
        ttk.Checkbutton(
            options, text="主动找话题", variable=self.contact_initiative_variable
        ).pack(side=tk.LEFT, padx=10)
        self._labeled_entry(
            form,
            "主动话题补充要求",
            self.contact_initiative_prompt_variable,
            8,
        )
        initiative_limits = ttk.Frame(form)
        initiative_limits.grid(row=9, column=1, sticky="w", pady=4)
        ttk.Label(form, text="主动频率限制").grid(row=9, column=0, sticky="w", pady=4)
        ttk.Label(initiative_limits, text="间隔（分钟）").pack(side=tk.LEFT)
        ttk.Entry(
            initiative_limits,
            textvariable=self.contact_initiative_interval_variable,
            width=7,
        ).pack(side=tk.LEFT, padx=(4, 14))
        ttk.Label(initiative_limits, text="每日上限").pack(side=tk.LEFT)
        ttk.Entry(
            initiative_limits,
            textvariable=self.contact_initiative_daily_limit_variable,
            width=5,
        ).pack(side=tk.LEFT, padx=4)
        initiative_window = ttk.Frame(form)
        initiative_window.grid(row=10, column=1, sticky="w", pady=4)
        ttk.Label(form, text="允许主动聊天时段").grid(row=10, column=0, sticky="w", pady=4)
        ttk.Entry(
            initiative_window,
            textvariable=self.contact_initiative_start_variable,
            width=8,
        ).pack(side=tk.LEFT)
        ttk.Label(initiative_window, text=" 至 ").pack(side=tk.LEFT)
        ttk.Entry(
            initiative_window,
            textvariable=self.contact_initiative_end_variable,
            width=8,
        ).pack(side=tk.LEFT)
        ttk.Button(form, text="保存联系人规则", command=self._save_contact).grid(
            row=11, column=1, sticky="e", pady=8
        )
        form.columnconfigure(1, weight=1)

    def _build_personas(self) -> None:
        left = ttk.Frame(self.personas_page)
        left.pack(side=tk.LEFT, fill=tk.Y, padx=(0, 12))
        self.persona_tree = ttk.Treeview(
            left, columns=("name", "identity"), show="headings", height=18
        )
        self.persona_tree.heading("name", text="人设名称")
        self.persona_tree.heading("identity", text="身份摘要")
        self.persona_tree.column("name", width=130)
        self.persona_tree.column("identity", width=220)
        self.persona_tree.pack(fill=tk.Y, expand=True)
        self.persona_tree.bind("<<TreeviewSelect>>", self._persona_selected)
        ttk.Button(left, text="新建人设", command=self._new_persona).pack(anchor="w", pady=6)

        form = ttk.LabelFrame(self.personas_page, text="人设模板", padding=10)
        form.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.persona_name_variable = tk.StringVar()
        self._labeled_entry(form, "人设名称", self.persona_name_variable, 0)
        ttk.Label(form, text="我的身份").grid(row=1, column=0, sticky="nw", pady=4)
        self.persona_identity_text = tk.Text(form, height=4, wrap=tk.WORD)
        self.persona_identity_text.grid(row=1, column=1, sticky="ew", pady=4)
        ttk.Label(form, text="表达风格").grid(row=2, column=0, sticky="nw", pady=4)
        self.persona_style_text = tk.Text(form, height=7, wrap=tk.WORD)
        self.persona_style_text.grid(row=2, column=1, sticky="nsew", pady=4)
        ttk.Label(form, text="禁止主动讨论").grid(row=3, column=0, sticky="nw", pady=4)
        self.persona_forbidden_text = tk.Text(form, height=4, wrap=tk.WORD)
        self.persona_forbidden_text.grid(row=3, column=1, sticky="ew", pady=4)
        ttk.Button(form, text="保存人设", command=self._save_persona).grid(
            row=4, column=1, sticky="e", pady=8
        )
        form.columnconfigure(1, weight=1)
        form.rowconfigure(2, weight=1)

    def _build_tasks(self) -> None:
        left = ttk.Frame(self.tasks_page)
        left.pack(side=tk.LEFT, fill=tk.Y, padx=(0, 12))
        self.task_tree = ttk.Treeview(
            left, columns=("name", "contact", "schedule", "status"), show="headings", height=18
        )
        for column, title, width in (
            ("name", "任务", 140),
            ("contact", "联系人", 110),
            ("schedule", "计划", 100),
            ("status", "状态", 70),
        ):
            self.task_tree.heading(column, text=title)
            self.task_tree.column(column, width=width)
        self.task_tree.pack(fill=tk.Y, expand=True)
        self.task_tree.bind("<<TreeviewSelect>>", self._task_selected)
        task_buttons = ttk.Frame(left)
        task_buttons.pack(fill=tk.X, pady=6)
        ttk.Button(task_buttons, text="新建任务", command=self._new_task).pack(side=tk.LEFT)
        ttk.Button(task_buttons, text="删除", command=self._delete_task).pack(side=tk.LEFT, padx=6)

        form = ttk.LabelFrame(self.tasks_page, text="主动消息任务", padding=10)
        form.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.task_name_variable = tk.StringVar()
        self.task_contact_variable = tk.StringVar()
        self.task_schedule_variable = tk.StringVar(value="手动触发")
        self.task_time_variable = tk.StringVar(value="09:00")
        self.task_enabled_variable = tk.BooleanVar()
        self.task_automatic_variable = tk.BooleanVar()
        self._labeled_entry(form, "任务名称", self.task_name_variable, 0)
        ttk.Label(form, text="目标联系人").grid(row=1, column=0, sticky="w", pady=4)
        self.task_contact_selector = ttk.Combobox(
            form, textvariable=self.task_contact_variable, state="readonly", width=28
        )
        self.task_contact_selector.grid(row=1, column=1, sticky="ew", pady=4)
        ttk.Label(form, text="执行方式").grid(row=2, column=0, sticky="w", pady=4)
        self.task_schedule_selector = ttk.Combobox(
            form,
            textvariable=self.task_schedule_variable,
            values=tuple(SCHEDULE_LABELS.values()),
            state="readonly",
            width=18,
        )
        self.task_schedule_selector.grid(row=2, column=1, sticky="w", pady=4)
        self._labeled_entry(form, "每天时间（HH:MM）", self.task_time_variable, 3)
        ttk.Label(form, text="消息目标与内容要求").grid(row=4, column=0, sticky="nw", pady=4)
        self.task_prompt_text = tk.Text(form, height=8, wrap=tk.WORD)
        self.task_prompt_text.grid(row=4, column=1, sticky="nsew", pady=4)
        options = ttk.Frame(form)
        options.grid(row=5, column=0, columnspan=2, sticky="w", pady=6)
        ttk.Checkbutton(options, text="启用计划", variable=self.task_enabled_variable).pack(side=tk.LEFT)
        ttk.Checkbutton(
            options,
            text="低风险可自动发送（发送前仍校验联系人）",
            variable=self.task_automatic_variable,
        ).pack(side=tk.LEFT, padx=10)
        actions = ttk.Frame(form)
        actions.grid(row=6, column=0, columnspan=2, sticky="e", pady=8)
        ttk.Button(actions, text="保存任务", command=self._save_task).pack(side=tk.LEFT)
        ttk.Button(actions, text="立即生成草稿", command=self._generate_task).pack(side=tk.LEFT, padx=8)
        form.columnconfigure(1, weight=1)
        form.rowconfigure(4, weight=1)

    @staticmethod
    def _labeled_entry(parent, label: str, variable: tk.Variable, row: int) -> None:
        ttk.Label(parent, text=label).grid(row=row, column=0, sticky="w", pady=4)
        ttk.Entry(parent, textvariable=variable).grid(row=row, column=1, sticky="ew", pady=4)

    @staticmethod
    def _set_text(widget: tk.Text, value: str) -> None:
        widget.delete("1.0", tk.END)
        widget.insert("1.0", value)

    @staticmethod
    def _get_text(widget: tk.Text) -> str:
        return widget.get("1.0", tk.END).strip()

    def refresh(self) -> None:
        scenario_values = [item.display_name for item in self.profiles.scenarios.values()]
        self.scenario_selector.configure(values=scenario_values)
        active = self.profiles.active_scenario()
        self.scenario_variable.set(active.display_name)
        unavailable = "；适配器尚未完成" if not active.adapter_available else ""
        self.scenario_status_variable.set(
            f"准入：{ACCESS_MODE_LABELS[active.access_mode]}{unavailable}"
        )
        persona_names = [item.display_name for item in self.profiles.personas.values()]
        self.contact_persona_selector.configure(values=persona_names)
        contact_names = [
            item.display_name
            for item in self.profiles.contacts.values()
            if item.scenario_id == self.profiles.active_scenario_id
        ]
        self.task_contact_selector.configure(values=contact_names)
        self._refresh_contact_tree()
        self._refresh_persona_tree()
        self._refresh_task_tree()

    def _persist(self) -> bool:
        try:
            self.repository.save(self.profiles)
            self.profiles = self.repository.load()
        except (ValueError, OSError, RuntimeError) as exc:
            self.profiles = self.repository.load()
            messagebox.showerror("保存失败", str(exc))
            self.refresh()
            return False
        self.on_profiles_changed(self.profiles)
        self.refresh()
        return True

    def _scenario_changed(self, _event=None) -> None:
        selected = self.scenario_variable.get()
        scenario = next(
            item for item in self.profiles.scenarios.values() if item.display_name == selected
        )
        self.profiles.active_scenario_id = scenario.scenario_id
        self.selected_contact_id = ""
        self.selected_task_id = ""
        self._persist()

    def _persona_id_from_display(self, display_name: str) -> str:
        for persona in self.profiles.personas.values():
            if persona.display_name == display_name:
                return persona.persona_id
        return self.profiles.active_scenario().default_persona_id

    def _contact_id_from_display(self, display_name: str) -> str:
        for contact in self.profiles.contacts.values():
            if contact.display_name == display_name and contact.scenario_id == self.profiles.active_scenario_id:
                return contact.contact_id
        return ""

    def _refresh_contact_tree(self) -> None:
        self.contact_tree.delete(*self.contact_tree.get_children())
        for contact in self.profiles.contacts.values():
            if contact.scenario_id != self.profiles.active_scenario_id:
                continue
            persona_id = contact.persona_id or self.profiles.active_scenario().default_persona_id
            persona_name = self.profiles.personas[persona_id].display_name
            permissions = "自动回复" if contact.auto_reply_low_risk else "仅审核"
            if contact.monitor_enabled:
                permissions += "·监控"
            if contact.initiative_enabled:
                permissions += "·主动"
            if not contact.enabled:
                permissions = "已停用"
            self.contact_tree.insert(
                "", tk.END, iid=contact.contact_id,
                values=(contact.display_name, persona_name, contact.relationship_mode, permissions),
            )

    def _new_contact(self) -> None:
        self.selected_contact_id = ""
        self.contact_name_variable.set("")
        self.contact_aliases_variable.set("")
        self.contact_persona_variable.set(self.profiles.personas[self.profiles.active_scenario().default_persona_id].display_name)
        self.contact_relationship_variable.set("普通联系人")
        self.contact_enabled_variable.set(True)
        self.contact_group_variable.set(False)
        self.contact_group_members_variable.set("")
        self.contact_auto_reply_variable.set(False)
        self.contact_proactive_variable.set(False)
        self.contact_monitor_variable.set(False)
        self.contact_initiative_variable.set(False)
        self.contact_initiative_prompt_variable.set("")
        self.contact_initiative_interval_variable.set("180")
        self.contact_initiative_daily_limit_variable.set("2")
        self.contact_initiative_start_variable.set("08:30")
        self.contact_initiative_end_variable.set("22:30")
        self._set_text(self.contact_summary_text, "")
        self._set_text(self.contact_instruction_text, "")

    def _contact_selected(self, _event=None) -> None:
        selection = self.contact_tree.selection()
        if not selection:
            return
        self.selected_contact_id = selection[0]
        contact = self.profiles.contacts[self.selected_contact_id]
        self.contact_name_variable.set(contact.display_name)
        self.contact_aliases_variable.set("，".join(contact.aliases))
        persona_id = contact.persona_id or self.profiles.active_scenario().default_persona_id
        self.contact_persona_variable.set(self.profiles.personas[persona_id].display_name)
        self.contact_relationship_variable.set(contact.relationship_mode)
        self.contact_enabled_variable.set(contact.enabled)
        self.contact_group_variable.set(contact.chat_kind == "group")
        self.contact_group_members_variable.set("，".join(contact.group_member_names))
        self.contact_auto_reply_variable.set(contact.auto_reply_low_risk)
        self.contact_proactive_variable.set(contact.proactive_allowed)
        self.contact_monitor_variable.set(contact.monitor_enabled)
        self.contact_initiative_variable.set(contact.initiative_enabled)
        self.contact_initiative_prompt_variable.set(contact.initiative_prompt)
        self.contact_initiative_interval_variable.set(
            str(contact.initiative_min_interval_minutes)
        )
        self.contact_initiative_daily_limit_variable.set(
            str(contact.initiative_daily_limit)
        )
        self.contact_initiative_start_variable.set(contact.initiative_allowed_start)
        self.contact_initiative_end_variable.set(contact.initiative_allowed_end)
        self._set_text(self.contact_summary_text, contact.counterpart_summary)
        self._set_text(self.contact_instruction_text, contact.contact_instructions)

    def _save_contact(self) -> None:
        try:
            name = self.contact_name_variable.get().strip()
            contact_id = self.selected_contact_id or f"contact_{uuid4().hex[:12]}"
            aliases = [
                value.strip()
                for value in self.contact_aliases_variable.get().replace("，", ",").split(",")
                if value.strip()
            ]
            contact = ContactProfile(
                contact_id=contact_id,
                display_name=name,
                aliases=aliases,
                scenario_id=self.profiles.active_scenario_id,
                enabled=self.contact_enabled_variable.get(),
                chat_kind="group" if self.contact_group_variable.get() else "direct",
                group_member_names=[
                    value.strip()
                    for value in self.contact_group_members_variable.get()
                    .replace("，", ",")
                    .split(",")
                    if value.strip()
                ],
                persona_id=self._persona_id_from_display(self.contact_persona_variable.get()),
                relationship_mode=self.contact_relationship_variable.get().strip() or "普通联系人",
                counterpart_summary=self._get_text(self.contact_summary_text),
                contact_instructions=self._get_text(self.contact_instruction_text),
                auto_reply_low_risk=self.contact_auto_reply_variable.get(),
                proactive_allowed=self.contact_proactive_variable.get(),
                monitor_enabled=self.contact_monitor_variable.get(),
                initiative_enabled=self.contact_initiative_variable.get(),
                initiative_prompt=self.contact_initiative_prompt_variable.get().strip(),
                initiative_min_interval_minutes=int(
                    self.contact_initiative_interval_variable.get().strip()
                ),
                initiative_daily_limit=int(
                    self.contact_initiative_daily_limit_variable.get().strip()
                ),
                initiative_allowed_start=self.contact_initiative_start_variable.get().strip(),
                initiative_allowed_end=self.contact_initiative_end_variable.get().strip(),
            )
            contact.validate()
            self.profiles.contacts[contact_id] = contact
            self.selected_contact_id = contact_id
            self._persist()
        except ValueError as exc:
            messagebox.showerror("联系人规则无效", str(exc))

    def _delete_contact(self) -> None:
        if not self.selected_contact_id:
            return
        contact = self.profiles.contacts[self.selected_contact_id]
        if not messagebox.askyesno("删除联系人", f"确认删除“{contact.display_name}”的规则吗？"):
            return
        del self.profiles.contacts[self.selected_contact_id]
        self.selected_contact_id = ""
        self._persist()

    def _refresh_persona_tree(self) -> None:
        self.persona_tree.delete(*self.persona_tree.get_children())
        for persona in self.profiles.personas.values():
            self.persona_tree.insert(
                "", tk.END, iid=persona.persona_id,
                values=(persona.display_name, persona.identity_summary[:30]),
            )

    def _new_persona(self) -> None:
        self.selected_persona_id = ""
        self.persona_name_variable.set("")
        self._set_text(self.persona_identity_text, "")
        self._set_text(self.persona_style_text, "")
        self._set_text(self.persona_forbidden_text, "")

    def _persona_selected(self, _event=None) -> None:
        selection = self.persona_tree.selection()
        if not selection:
            return
        self.selected_persona_id = selection[0]
        persona = self.profiles.personas[self.selected_persona_id]
        self.persona_name_variable.set(persona.display_name)
        self._set_text(self.persona_identity_text, persona.identity_summary)
        self._set_text(self.persona_style_text, persona.style_prompt)
        self._set_text(self.persona_forbidden_text, persona.forbidden_topics)

    def _save_persona(self) -> None:
        try:
            persona_id = self.selected_persona_id or f"persona_{uuid4().hex[:12]}"
            persona = PersonaTemplate(
                persona_id,
                self.persona_name_variable.get().strip(),
                self._get_text(self.persona_identity_text),
                self._get_text(self.persona_style_text),
                self._get_text(self.persona_forbidden_text),
            )
            persona.validate()
            self.profiles.personas[persona_id] = persona
            self.selected_persona_id = persona_id
            self._persist()
        except ValueError as exc:
            messagebox.showerror("人设无效", str(exc))

    def _refresh_task_tree(self) -> None:
        self.task_tree.delete(*self.task_tree.get_children())
        for task in self.profiles.proactive_tasks.values():
            if task.scenario_id != self.profiles.active_scenario_id:
                continue
            contact = self.profiles.contacts.get(task.contact_id)
            self.task_tree.insert(
                "", tk.END, iid=task.task_id,
                values=(
                    task.display_name,
                    contact.display_name if contact else "未知联系人",
                    SCHEDULE_LABELS[task.schedule_type],
                    "已启用" if task.enabled else "未启用",
                ),
            )

    def _new_task(self) -> None:
        self.selected_task_id = ""
        self.task_name_variable.set("")
        self.task_contact_variable.set("")
        self.task_schedule_variable.set("手动触发")
        self.task_time_variable.set("09:00")
        self.task_enabled_variable.set(False)
        self.task_automatic_variable.set(False)
        self._set_text(self.task_prompt_text, "")

    def _task_selected(self, _event=None) -> None:
        selection = self.task_tree.selection()
        if not selection:
            return
        self.selected_task_id = selection[0]
        task = self.profiles.proactive_tasks[self.selected_task_id]
        contact = self.profiles.contacts.get(task.contact_id)
        self.task_name_variable.set(task.display_name)
        self.task_contact_variable.set(contact.display_name if contact else "")
        self.task_schedule_variable.set(SCHEDULE_LABELS[task.schedule_type])
        self.task_time_variable.set(task.daily_time)
        self.task_enabled_variable.set(task.enabled)
        self.task_automatic_variable.set(task.automatic_send)
        self._set_text(self.task_prompt_text, task.prompt)

    def _save_task(self) -> None:
        try:
            if self.task_automatic_variable.get() and not messagebox.askyesno(
                "开启主动自动发送",
                "启用后，任务到点会生成消息，并在目标联系人校验通过且内容为低风险时自动发送。是否确认？",
            ):
                self.task_automatic_variable.set(False)
            task_id = self.selected_task_id or f"task_{uuid4().hex[:12]}"
            schedule_type = next(
                key for key, value in SCHEDULE_LABELS.items()
                if value == self.task_schedule_variable.get()
            )
            task = ProactiveTask(
                task_id,
                self.task_name_variable.get().strip(),
                self.profiles.active_scenario_id,
                self._contact_id_from_display(self.task_contact_variable.get()),
                self._get_text(self.task_prompt_text),
                schedule_type,
                self.task_time_variable.get().strip(),
                self.task_enabled_variable.get(),
                self.task_automatic_variable.get(),
            )
            task.validate()
            contact = self.profiles.contacts.get(task.contact_id)
            if contact is None or not contact.proactive_allowed:
                raise ValueError("目标联系人尚未开启“允许主动联系”")
            self.profiles.proactive_tasks[task_id] = task
            self.selected_task_id = task_id
            self._persist()
        except (ValueError, StopIteration) as exc:
            messagebox.showerror("主动任务无效", str(exc))

    def _delete_task(self) -> None:
        if not self.selected_task_id:
            return
        task = self.profiles.proactive_tasks[self.selected_task_id]
        if not messagebox.askyesno("删除主动任务", f"确认删除“{task.display_name}”吗？"):
            return
        del self.profiles.proactive_tasks[self.selected_task_id]
        self.selected_task_id = ""
        self._persist()

    def _generate_task(self) -> None:
        if not self.selected_task_id:
            messagebox.showinfo("请选择任务", "请先保存并选择一个主动消息任务。")
            return
        self.on_generate_task(self.profiles.proactive_tasks[self.selected_task_id])
