from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk
from tkinter.scrolledtext import ScrolledText
from typing import Callable

from .candidate_automation_store import CandidateAutomationStore
from .candidate_light_theme import CandidateLightPalette


STATUS_LABELS = {
    "needs_draft": "等待智能体起草",
    "ready_for_automation": "已批准待发送",
    "awaiting_external_authorization": "等待当前发送授权",
    "needs_user": "等待候选人补充",
    "blocked": "已阻断",
    "superseded": "无需回复",
    "sent": "已发送",
    "manual_review": "人工复核",
    "executing": "执行中",
}


class CandidateCommunicationTab:
    """Readable HR conversation and candidate reply review workspace."""

    def __init__(
        self,
        parent: tk.Misc,
        store: CandidateAutomationStore,
        *,
        on_open_opportunity: Callable[[str], None],
    ) -> None:
        self.store = store
        self.on_open_opportunity = on_open_opportunity
        self.frame = ttk.Frame(
            parent,
            style="Candidate.Root.TFrame",
            padding=8,
        )
        self.selected_conversation_id = ""
        self.selected_reply_id = ""
        self.conversations_by_id: dict[str, dict[str, object]] = {}
        self.replies_by_id: dict[str, dict[str, object]] = {}
        self.context_variable = tk.StringVar(value="请选择一条会话或待回复任务")
        self.reply_status_variable = tk.StringVar(value="尚未选择回复任务")
        self._build()
        self.refresh()

    def _build(self) -> None:
        header = ttk.Frame(self.frame, style="Candidate.Root.TFrame")
        header.pack(fill=tk.X, pady=(0, 8))
        copy = ttk.Frame(header, style="Candidate.Root.TFrame")
        copy.pack(side=tk.LEFT)
        ttk.Label(
            copy,
            text="HR 沟通中心",
            style="Candidate.PageTitle.TLabel",
        ).pack(anchor="w")
        ttk.Label(
            copy,
            text="查看跨平台对话、智能体拟回复、风险原因和最终发送状态。",
            style="Candidate.PageSubtitle.TLabel",
        ).pack(anchor="w", pady=(2, 0))
        ttk.Button(
            header,
            text="刷新会话",
            style="Candidate.Primary.TButton",
            command=self.refresh,
        ).pack(side=tk.RIGHT)

        pane = ttk.Panedwindow(self.frame, orient=tk.HORIZONTAL)
        pane.pack(fill=tk.BOTH, expand=True)
        navigation = ttk.Frame(pane)
        workspace = ttk.Frame(pane)
        pane.add(navigation, weight=2)
        pane.add(workspace, weight=3)

        navigation_notebook = ttk.Notebook(navigation)
        navigation_notebook.pack(fill=tk.BOTH, expand=True)
        conversation_page = ttk.Frame(navigation_notebook, padding=5)
        reply_page = ttk.Frame(navigation_notebook, padding=5)
        navigation_notebook.add(conversation_page, text="全部会话")
        navigation_notebook.add(reply_page, text="待回复与历史")

        self.conversation_tree = ttk.Treeview(
            conversation_page,
            columns=("platform", "company", "job", "hr", "unread", "pending"),
            show="headings",
            selectmode="browse",
        )
        for key, label, width in (
            ("platform", "平台", 72),
            ("company", "公司", 120),
            ("job", "岗位", 130),
            ("hr", "HR", 74),
            ("unread", "未读", 45),
            ("pending", "待回复", 52),
        ):
            self.conversation_tree.heading(key, text=label)
            self.conversation_tree.column(
                key,
                width=width,
                anchor="center" if key in {"unread", "pending"} else "w",
            )
        self.conversation_tree.pack(fill=tk.BOTH, expand=True)
        self.conversation_tree.bind(
            "<<TreeviewSelect>>",
            self._conversation_selected,
        )

        self.reply_tree = ttk.Treeview(
            reply_page,
            columns=("company", "hr", "status", "risk", "time"),
            show="headings",
            selectmode="browse",
        )
        for key, label, width in (
            ("company", "公司", 118),
            ("hr", "HR", 70),
            ("status", "状态", 102),
            ("risk", "风险", 55),
            ("time", "更新时间", 125),
        ):
            self.reply_tree.heading(key, text=label)
            self.reply_tree.column(key, width=width)
        self.reply_tree.pack(fill=tk.BOTH, expand=True)
        self.reply_tree.bind("<<TreeviewSelect>>", self._reply_selected)

        ttk.Label(
            workspace,
            textvariable=self.context_variable,
            style="Candidate.Status.TLabel",
        ).pack(fill=tk.X, pady=(0, 6))
        history_group = ttk.LabelFrame(workspace, text="对话记录", padding=6)
        history_group.pack(fill=tk.BOTH, expand=True, pady=(0, 6))
        self.history_text = ScrolledText(
            history_group,
            height=12,
            wrap=tk.WORD,
            state=tk.DISABLED,
        )
        self.history_text.pack(fill=tk.BOTH, expand=True)

        reply_group = ttk.LabelFrame(
            workspace,
            text="智能体拟回复与人工处理",
            padding=6,
        )
        reply_group.pack(fill=tk.BOTH, expand=True)
        ttk.Label(
            reply_group,
            textvariable=self.reply_status_variable,
        ).pack(anchor="w", pady=(0, 5))
        self.trigger_text = ScrolledText(
            reply_group,
            height=3,
            wrap=tk.WORD,
            state=tk.DISABLED,
        )
        self.trigger_text.pack(fill=tk.X, pady=(0, 5))
        self.reply_editor = ScrolledText(
            reply_group,
            height=7,
            wrap=tk.WORD,
        )
        self.reply_editor.pack(fill=tk.BOTH, expand=True)
        actions = ttk.Frame(reply_group)
        actions.pack(fill=tk.X, pady=(6, 0))
        ttk.Button(
            actions,
            text="打开关联岗位",
            command=self._open_opportunity,
        ).pack(side=tk.LEFT)
        ttk.Button(
            actions,
            text="保存草稿（不发送）",
            command=self._save_manual_review,
        ).pack(side=tk.LEFT, padx=6)
        ttk.Button(
            actions,
            text="标记无需回复",
            command=self._supersede_reply,
        ).pack(side=tk.LEFT)
        ttk.Button(
            actions,
            text="批准进入自动队列",
            style="Candidate.Primary.TButton",
            command=self._approve_reply,
        ).pack(side=tk.RIGHT)

    @staticmethod
    def _set_text(widget: ScrolledText, text: str, *, readonly: bool) -> None:
        widget.configure(state=tk.NORMAL)
        widget.delete("1.0", tk.END)
        widget.insert("1.0", text)
        if readonly:
            widget.configure(state=tk.DISABLED)

    def refresh(self) -> None:
        current_conversation = self.selected_conversation_id
        current_reply = self.selected_reply_id
        conversations = self.store.list_conversations(300)
        replies = self.store.list_reply_queue(500)
        self.conversations_by_id = {
            str(item["conversation_id"]): item for item in conversations
        }
        self.replies_by_id = {
            str(item["reply_id"]): item for item in replies
        }
        self.conversation_tree.delete(*self.conversation_tree.get_children())
        for item in conversations:
            identifier = str(item["conversation_id"])
            self.conversation_tree.insert(
                "",
                tk.END,
                iid=identifier,
                values=(
                    item.get("platform_id", ""),
                    item.get("company_name", ""),
                    item.get("job_title", ""),
                    item.get("recruiter_name", ""),
                    item.get("unread_count", 0),
                    item.get("pending_reply_count", 0),
                ),
            )
        self.reply_tree.delete(*self.reply_tree.get_children())
        for item in replies:
            identifier = str(item["reply_id"])
            self.reply_tree.insert(
                "",
                tk.END,
                iid=identifier,
                values=(
                    item.get("company_name", ""),
                    item.get("recruiter_name", ""),
                    STATUS_LABELS.get(
                        str(item.get("status", "")),
                        str(item.get("status", "")),
                    ),
                    item.get("risk_level", ""),
                    item.get("updated_at", ""),
                ),
            )
        if current_reply in self.replies_by_id:
            self.reply_tree.selection_set(current_reply)
            self.reply_tree.focus(current_reply)
            self._reply_selected()
        elif current_conversation in self.conversations_by_id:
            self.conversation_tree.selection_set(current_conversation)
            self.conversation_tree.focus(current_conversation)
            self._conversation_selected()
        elif conversations:
            first = str(conversations[0]["conversation_id"])
            self.conversation_tree.selection_set(first)
            self.conversation_tree.focus(first)
            self._conversation_selected()
        else:
            self.context_variable.set("尚未同步到 HR 会话")
            self.reply_status_variable.set("后台监控同步会话后，会在这里展示")
            self._set_text(self.history_text, "暂无会话记录。", readonly=True)
            self._set_text(self.trigger_text, "暂无 HR 消息。", readonly=True)
            self._set_text(self.reply_editor, "", readonly=False)

    def _render_conversation(self, conversation_id: str) -> None:
        conversation = self.conversations_by_id.get(conversation_id)
        if conversation is None:
            return
        self.selected_conversation_id = conversation_id
        self.context_variable.set(
            f"{conversation.get('platform_id', '')}｜"
            f"{conversation.get('company_name', '')}｜"
            f"{conversation.get('job_title', '')}｜"
            f"{conversation.get('recruiter_name', '')}"
        )
        messages = self.store.list_conversation_messages(conversation_id, 500)
        lines = []
        for item in messages:
            direction = (
                "HR"
                if str(item.get("direction", "")) == "recruiter"
                else "我方"
            )
            lines.append(
                f"【{direction}｜{item.get('observed_at', '')}】\n"
                f"{item.get('message_text', '')}"
            )
        self._set_text(
            self.history_text,
            "\n\n".join(lines) or "暂无消息正文。",
            readonly=True,
        )

    def _conversation_selected(self, _event: tk.Event | None = None) -> None:
        selection = self.conversation_tree.selection()
        if not selection:
            return
        self.selected_reply_id = ""
        self._render_conversation(selection[0])
        candidates = [
            item
            for item in self.replies_by_id.values()
            if str(item.get("conversation_id", ""))
            == self.selected_conversation_id
        ]
        if candidates:
            candidates.sort(key=lambda item: str(item.get("created_at", "")))
            self._load_reply(candidates[-1])
        else:
            self.reply_status_variable.set("该会话当前没有待回复任务")
            self._set_text(self.trigger_text, "暂无触发消息。", readonly=True)
            self._set_text(self.reply_editor, "", readonly=False)

    def _reply_selected(self, _event: tk.Event | None = None) -> None:
        selection = self.reply_tree.selection()
        if not selection:
            return
        item = self.replies_by_id.get(selection[0])
        if item is None:
            return
        conversation_id = str(item.get("conversation_id", ""))
        self._render_conversation(conversation_id)
        if conversation_id in self.conversations_by_id:
            self.conversation_tree.selection_set(conversation_id)
            self.conversation_tree.focus(conversation_id)
        self._load_reply(item)

    def _load_reply(self, item: dict[str, object]) -> None:
        self.selected_reply_id = str(item.get("reply_id", ""))
        status = str(item.get("status", ""))
        self.reply_status_variable.set(
            f"{STATUS_LABELS.get(status, status)}｜"
            f"风险 {item.get('risk_level', '')}｜"
            f"{item.get('reason', '')}"
        )
        self._set_text(
            self.trigger_text,
            f"HR：{item.get('trigger_message_text', '')}",
            readonly=True,
        )
        self._set_text(
            self.reply_editor,
            str(item.get("reply_text", "")),
            readonly=False,
        )

    def _selected_reply(self) -> dict[str, object] | None:
        if not self.selected_reply_id:
            messagebox.showinfo(
                "尚未选择回复",
                "请先在“待回复与历史”中选择一条任务。",
                parent=self.frame.winfo_toplevel(),
            )
            return None
        return self.replies_by_id.get(self.selected_reply_id)

    def _save_manual_review(self) -> None:
        item = self._selected_reply()
        if item is None:
            return
        reply_text = self.reply_editor.get("1.0", tk.END).strip()
        self.store.update_reply(
            self.selected_reply_id,
            status="manual_review",
            risk_level=str(item.get("risk_level", "medium")) or "medium",
            reason="候选人在沟通中心保存，等待人工复核",
            reply_text=reply_text,
            opportunity_id=str(item.get("opportunity_id", "")),
        )
        self.refresh()

    def _approve_reply(self) -> None:
        item = self._selected_reply()
        if item is None:
            return
        reply_text = self.reply_editor.get("1.0", tk.END).strip()
        if not reply_text:
            messagebox.showerror(
                "回复为空",
                "批准前必须有完整回复内容。",
                parent=self.frame.winfo_toplevel(),
            )
            return
        if not messagebox.askyesno(
            "批准进入自动队列",
            (
                "这不会在当前窗口直接发送；如果后台闭环和外部执行已经开启，"
                "该回复随后可能自动发送。确认批准吗？"
            ),
            parent=self.frame.winfo_toplevel(),
        ):
            return
        if str(item.get("status", "")) == "awaiting_external_authorization":
            if reply_text != str(item.get("reply_text", "")).strip():
                messagebox.showerror(
                    "正文已经变化",
                    "已批准版本不能直接修改；请返回证据沟通工作台生成并批准新版本。",
                    parent=self.frame.winfo_toplevel(),
                )
                return
            self.store.authorize_bridged_reply(
                reply_id=self.selected_reply_id,
                queue_intent_id=str(item.get("communication_queue_intent_id", "")),
                expected_content_fingerprint=str(
                    item.get("approved_content_fingerprint", "")
                ),
            )
        else:
            self.store.update_reply(
                self.selected_reply_id,
                status="ready_for_automation",
                risk_level="low",
                reason="候选人在沟通中心确认回复内容",
                reply_text=reply_text,
                opportunity_id=str(item.get("opportunity_id", "")),
            )
        self.refresh()

    def _supersede_reply(self) -> None:
        item = self._selected_reply()
        if item is None:
            return
        if not messagebox.askyesno(
            "标记无需回复",
            "确认当前 HR 消息无需继续回复吗？该操作不会发送任何内容。",
            parent=self.frame.winfo_toplevel(),
        ):
            return
        self.store.update_reply(
            self.selected_reply_id,
            status="superseded",
            risk_level=str(item.get("risk_level", "low")) or "low",
            reason="候选人在沟通中心标记为无需回复",
            reply_text=self.reply_editor.get("1.0", tk.END).strip(),
            opportunity_id=str(item.get("opportunity_id", "")),
        )
        self.refresh()

    def _open_opportunity(self) -> None:
        opportunity_id = ""
        if self.selected_reply_id:
            opportunity_id = str(
                self.replies_by_id.get(
                    self.selected_reply_id,
                    {},
                ).get("opportunity_id", "")
            )
        if not opportunity_id and self.selected_conversation_id:
            opportunity_id = str(
                self.conversations_by_id.get(
                    self.selected_conversation_id,
                    {},
                ).get("opportunity_id", "")
            )
        if not opportunity_id:
            messagebox.showinfo(
                "尚未绑定岗位",
                "该会话还没有绑定到本地岗位记录。",
                parent=self.frame.winfo_toplevel(),
            )
            return
        self.on_open_opportunity(opportunity_id)
