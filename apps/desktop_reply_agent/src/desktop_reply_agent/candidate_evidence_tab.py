from __future__ import annotations

import re
import tkinter as tk
from tkinter import messagebox, simpledialog, ttk
from tkinter.scrolledtext import ScrolledText
from typing import Any, Callable, Iterable

from .candidate_evidence import CandidateEvidenceService
from .career_models import CANDIDATE_CLAIM_USE_SCOPES
from .career_store import CareerRepository


EVIDENCE_TYPE_LABELS = {
    "project": "项目经历",
    "publication": "论文与研究",
    "work": "工作/实习经历",
    "education": "教育经历",
    "certificate": "证书/荣誉",
    "skill": "技能证据",
    "other": "其他证据",
}
CLAIM_TYPE_LABELS = {
    "skill": "技能",
    "responsibility": "职责",
    "quantified_result": "量化结果",
    "experience": "经历",
    "education": "教育",
    "certificate": "证书",
    "achievement": "成果",
    "other": "其他",
}
USE_SCOPE_LABELS = {
    "analysis": "内部分析",
    "resume": "简历",
    "recruiter_chat": "HR沟通",
    "interview": "面试",
}
STATUS_LABELS = {
    "draft": "草稿",
    "user_confirmed": "用户已确认",
    "rejected": "已拒绝",
}
SOURCE_KIND_LABELS = {
    "manual": "手动录入",
    "profile_import": "旧画像导入",
    "document_import": "文档导入",
    "model_suggestion": "AI建议",
}
STATUS_FILTERS = {
    "全部状态": "",
    "仅草稿": "draft",
    "仅用户已确认": "user_confirmed",
    "仅已拒绝": "rejected",
}

_EVIDENCE_TYPE_BY_LABEL = {value: key for key, value in EVIDENCE_TYPE_LABELS.items()}
_CLAIM_TYPE_BY_LABEL = {value: key for key, value in CLAIM_TYPE_LABELS.items()}
_USE_SCOPE_BY_LABEL = {value: key for key, value in USE_SCOPE_LABELS.items()}


def split_editor_values(text: str, *, comma_separated: bool = False) -> list[str]:
    """Normalize a multiline editor into a stable, duplicate-free string list."""

    source = text.replace("，", ",") if comma_separated else text
    values: list[str] = []
    for line in source.splitlines():
        parts = line.split(",") if comma_separated else [line]
        for raw in parts:
            value = raw.strip()
            if value and value not in values:
                values.append(value)
    return values


def _resolve_claim_type(value: str, *, line_number: int) -> str:
    normalized = value.strip()
    claim_type = _CLAIM_TYPE_BY_LABEL.get(normalized, normalized)
    if claim_type not in CLAIM_TYPE_LABELS:
        choices = "、".join(CLAIM_TYPE_LABELS.values())
        raise ValueError(f"第{line_number}行的声明类型无效，可选：{choices}")
    return claim_type


def _resolve_use_scopes(value: str, *, line_number: int) -> list[str]:
    raw_values = [
        item.strip()
        for item in re.split(r"[、,，/；;\s]+", value)
        if item.strip()
    ]
    scopes: list[str] = []
    for raw in raw_values:
        scope = _USE_SCOPE_BY_LABEL.get(raw, raw)
        if scope not in CANDIDATE_CLAIM_USE_SCOPES:
            choices = "、".join(USE_SCOPE_LABELS.values())
            raise ValueError(f"第{line_number}行的使用范围无效，可选：{choices}")
        if scope not in scopes:
            scopes.append(scope)
    # The domain model requires analysis as the internal safety baseline. A user
    # can still decide independently whether a fact may enter external artifacts.
    if "analysis" not in scopes:
        scopes.insert(0, "analysis")
    return scopes


def parse_claim_rows(text: str) -> list[dict[str, Any]]:
    """Parse ``类型｜用途｜事实`` rows without creating or confirming records.

    A plain line remains convenient for quick capture and becomes an internal-only
    ``other`` claim. Two columns mean ``类型｜事实`` and are also internal-only.
    """

    parsed: list[dict[str, Any]] = []
    seen: set[tuple[str, str, tuple[str, ...]]] = set()
    for line_number, raw_line in enumerate(text.splitlines(), start=1):
        line = raw_line.strip()
        if not line:
            continue
        columns = [item.strip() for item in line.replace("｜", "|").split("|", 2)]
        if len(columns) == 1:
            claim_type = "other"
            scopes = ["analysis"]
            statement = columns[0]
        elif len(columns) == 2:
            claim_type = _resolve_claim_type(columns[0], line_number=line_number)
            scopes = ["analysis"]
            statement = columns[1]
        else:
            claim_type = _resolve_claim_type(columns[0], line_number=line_number)
            scopes = _resolve_use_scopes(columns[1], line_number=line_number)
            statement = columns[2]
        if not statement:
            raise ValueError(f"第{line_number}行缺少事实声明")
        key = (claim_type, statement, tuple(scopes))
        if key in seen:
            continue
        seen.add(key)
        parsed.append(
            {
                "claim_type": claim_type,
                "statement": statement,
                "use_scopes": scopes,
            }
        )
    return parsed


def format_claim_rows(claims: Iterable[dict[str, Any]]) -> str:
    """Render claim payloads into the editable Chinese row format."""

    rows: list[str] = []
    for claim in claims:
        claim_type = str(claim.get("claim_type", claim.get("claimType", "other")))
        statement = str(claim.get("statement", "")).strip()
        scopes = claim.get("use_scopes", claim.get("useScopes", ["analysis"]))
        scope_values = list(scopes) if isinstance(scopes, list) else ["analysis"]
        type_label = CLAIM_TYPE_LABELS.get(claim_type, claim_type)
        scope_labels = "、".join(
            USE_SCOPE_LABELS.get(str(scope), str(scope)) for scope in scope_values
        )
        rows.append(f"{type_label}｜{scope_labels}｜{statement}")
    return "\n".join(rows)


def merge_claim_details(
    parsed_claims: list[dict[str, Any]],
    existing_claims: Iterable[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Preserve hidden claim metadata while applying edits from the simple UI.

    Exact statement/type matches win. Otherwise the row at the same position is
    reused, which keeps claim identifiers stable when the user revises wording.
    """

    existing = [dict(item) for item in existing_claims]
    unused = set(range(len(existing)))
    result: list[dict[str, Any]] = []
    for index, parsed in enumerate(parsed_claims):
        matched_index: int | None = None
        for candidate_index in sorted(unused):
            candidate = existing[candidate_index]
            candidate_type = candidate.get("claim_type", candidate.get("claimType"))
            if (
                candidate_type == parsed["claim_type"]
                and str(candidate.get("statement", "")).strip() == parsed["statement"]
            ):
                matched_index = candidate_index
                break
        if matched_index is None and index in unused:
            matched_index = index
        merged = dict(existing[matched_index]) if matched_index is not None else {}
        if matched_index is not None:
            unused.remove(matched_index)
        merged.update(parsed)
        result.append(merged)
    return result


class CandidateEvidenceTab:
    """Embeddable candidate evidence center with explicit human confirmation."""

    def __init__(
        self,
        parent: tk.Misc,
        repository: CareerRepository,
        *,
        profile_id: str = "primary",
        on_evidence_changed: Callable[[], None] | None = None,
    ) -> None:
        self.frame = ttk.Frame(parent, padding=8)
        self.repository = repository
        self.service = CandidateEvidenceService(repository)
        self.profile_id = profile_id
        self.on_evidence_changed = on_evidence_changed
        self.selected_evidence_id = ""
        self.selected_version = 0
        self.selected_status = "draft"
        self.current_claims: list[dict[str, Any]] = []
        self.records_by_id: dict[str, dict[str, Any]] = {}

        self.status_variable = tk.StringVar(value="能力证据中心已就绪")
        self.filter_variable = tk.StringVar(value="全部状态")
        self.evidence_type_variable = tk.StringVar(value=EVIDENCE_TYPE_LABELS["project"])
        self.title_variable = tk.StringVar()
        self.record_state_variable = tk.StringVar(value="未保存草稿")

        self._build()
        self.refresh()

    def _build(self) -> None:
        notice = ttk.LabelFrame(self.frame, text="确认边界", padding=(10, 6))
        notice.pack(fill=tk.X, pady=(0, 8))
        ttk.Label(
            notice,
            text=(
                "AI或资料导入只会生成草稿；只有你点击“用户确认”后，事实才会按声明用途参与"
                "岗位分析、专属简历、HR沟通或面试准备。"
            ),
            wraplength=1000,
        ).pack(side=tk.LEFT, fill=tk.X, expand=True)
        ttk.Label(notice, textvariable=self.status_variable).pack(side=tk.RIGHT, padx=(12, 0))

        actions = ttk.Frame(self.frame)
        actions.pack(fill=tk.X, pady=(0, 8))
        ttk.Button(actions, text="新建草稿", command=self.new_draft).pack(side=tk.LEFT)
        ttk.Button(
            actions,
            text="从旧画像导入为草稿",
            command=self.import_profile_drafts,
        ).pack(side=tk.LEFT, padx=(8, 0))
        ttk.Button(actions, text="保存修改", command=self.save).pack(side=tk.LEFT, padx=(8, 0))
        ttk.Button(actions, text="用户确认", command=self.confirm).pack(side=tk.LEFT, padx=(8, 0))
        ttk.Button(actions, text="拒绝", command=self.reject).pack(side=tk.LEFT, padx=(8, 0))
        ttk.Button(actions, text="删除", command=self.delete).pack(side=tk.LEFT, padx=(8, 0))
        ttk.Button(actions, text="刷新", command=self.refresh).pack(side=tk.LEFT, padx=(8, 0))

        pane = ttk.Panedwindow(self.frame, orient=tk.HORIZONTAL)
        pane.pack(fill=tk.BOTH, expand=True)
        list_frame = ttk.LabelFrame(pane, text="证据记录", padding=8)
        editor_frame = ttk.LabelFrame(pane, text="证据编辑", padding=8)
        pane.add(list_frame, weight=1)
        pane.add(editor_frame, weight=3)

        filter_row = ttk.Frame(list_frame)
        filter_row.pack(fill=tk.X, pady=(0, 6))
        ttk.Label(filter_row, text="状态筛选").pack(side=tk.LEFT)
        filter_box = ttk.Combobox(
            filter_row,
            textvariable=self.filter_variable,
            values=list(STATUS_FILTERS),
            state="readonly",
            width=16,
        )
        filter_box.pack(side=tk.LEFT, padx=(6, 0))
        filter_box.bind("<<ComboboxSelected>>", lambda _event: self.refresh())

        self.record_tree = ttk.Treeview(
            list_frame,
            columns=("type", "status", "version"),
            show="tree headings",
            selectmode="browse",
            height=20,
        )
        self.record_tree.heading("#0", text="标题")
        self.record_tree.heading("type", text="类型")
        self.record_tree.heading("status", text="状态")
        self.record_tree.heading("version", text="版本")
        self.record_tree.column("#0", width=180, stretch=True)
        self.record_tree.column("type", width=90, anchor=tk.CENTER)
        self.record_tree.column("status", width=90, anchor=tk.CENTER)
        self.record_tree.column("version", width=52, anchor=tk.CENTER)
        list_scroll = ttk.Scrollbar(
            list_frame,
            orient=tk.VERTICAL,
            command=self.record_tree.yview,
        )
        self.record_tree.configure(yscrollcommand=list_scroll.set)
        self.record_tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        list_scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self.record_tree.bind("<<TreeviewSelect>>", self._on_record_selected)

        editor_header = ttk.Frame(editor_frame)
        editor_header.pack(fill=tk.X, pady=(0, 6))
        ttk.Label(editor_header, text="当前状态：").pack(side=tk.LEFT)
        ttk.Label(editor_header, textvariable=self.record_state_variable).pack(side=tk.LEFT)
        ttk.Label(
            editor_header,
            text="保存已确认记录会回到草稿，需再次确认后才生效。",
        ).pack(side=tk.RIGHT)

        editor_notebook = ttk.Notebook(editor_frame)
        editor_notebook.pack(fill=tk.BOTH, expand=True)
        basics = ttk.Frame(editor_notebook, padding=8)
        actions_and_results = ttk.Frame(editor_notebook, padding=8)
        claims_and_sources = ttk.Frame(editor_notebook, padding=8)
        editor_notebook.add(basics, text="基本事实")
        editor_notebook.add(actions_and_results, text="行动与结果")
        editor_notebook.add(claims_and_sources, text="原子声明与来源")
        self._build_basics(basics)
        self._build_actions_and_results(actions_and_results)
        self._build_claims_and_sources(claims_and_sources)

    def _build_basics(self, parent: ttk.Frame) -> None:
        ttk.Label(parent, text="证据类型").grid(row=0, column=0, sticky="w", pady=3)
        ttk.Combobox(
            parent,
            textvariable=self.evidence_type_variable,
            values=list(EVIDENCE_TYPE_LABELS.values()),
            state="readonly",
            width=22,
        ).grid(row=0, column=1, sticky="ew", pady=3)
        ttk.Label(parent, text="标题").grid(row=1, column=0, sticky="w", pady=3)
        ttk.Entry(parent, textvariable=self.title_variable).grid(
            row=1,
            column=1,
            sticky="ew",
            pady=3,
        )
        self.objective_text = self._text_editor(parent, "目标/背景", row=2, height=4)
        self.responsibilities_text = self._text_editor(
            parent,
            "本人职责（每行一项）",
            row=4,
            height=7,
        )
        self.technical_stack_text = self._text_editor(
            parent,
            "技术栈（每行或逗号分隔）",
            row=6,
            height=5,
        )
        parent.columnconfigure(1, weight=1)
        for row in (3, 5, 7):
            parent.rowconfigure(row, weight=1)

    def _build_actions_and_results(self, parent: ttk.Frame) -> None:
        self.challenges_text = self._text_editor(
            parent,
            "难点（每行一项）",
            row=0,
            height=5,
        )
        self.actions_text = self._text_editor(
            parent,
            "关键行动（每行一项）",
            row=2,
            height=6,
        )
        self.results_text = self._text_editor(
            parent,
            "可验证结果（每行一项；不要编造数字）",
            row=4,
            height=6,
        )
        self.retrospective_text = self._text_editor(
            parent,
            "复盘",
            row=6,
            height=5,
        )
        parent.columnconfigure(0, weight=1)
        for row in (1, 3, 5, 7):
            parent.rowconfigure(row, weight=1)

    def _build_claims_and_sources(self, parent: ttk.Frame) -> None:
        ttk.Label(
            parent,
            text=(
                "每行格式：声明类型｜使用范围｜事实声明。示例：量化结果｜内部分析、简历｜"
                "将处理耗时从20分钟降至8分钟（仅填写可核验事实）"
            ),
            wraplength=900,
        ).grid(row=0, column=0, sticky="ew", pady=(0, 4))
        ttk.Label(
            parent,
            text=(
                "类型：技能、职责、量化结果、经历、教育、证书、成果、其他；用途：内部分析、"
                "简历、HR沟通、面试。省略格式的普通行只用于内部分析。"
            ),
            wraplength=900,
        ).grid(row=1, column=0, sticky="ew", pady=(0, 4))
        self.claims_text = ScrolledText(parent, height=15, wrap=tk.WORD)
        self.claims_text.grid(row=2, column=0, sticky="nsew", pady=(0, 8))
        ttk.Label(
            parent,
            text="来源引用（每行一项，仅用于本人核验；对外简历和HR沟通快照会隐藏来源路径）",
        ).grid(row=3, column=0, sticky="w")
        self.sources_text = ScrolledText(parent, height=7, wrap=tk.WORD)
        self.sources_text.grid(row=4, column=0, sticky="nsew", pady=(4, 0))
        parent.columnconfigure(0, weight=1)
        parent.rowconfigure(2, weight=3)
        parent.rowconfigure(4, weight=1)

    @staticmethod
    def _text_editor(
        parent: ttk.Frame,
        label: str,
        *,
        row: int,
        height: int,
    ) -> ScrolledText:
        ttk.Label(parent, text=label).grid(row=row, column=0, columnspan=2, sticky="w")
        editor = ScrolledText(parent, height=height, wrap=tk.WORD)
        editor.grid(row=row + 1, column=0, columnspan=2, sticky="nsew", pady=(3, 6))
        return editor

    @staticmethod
    def _set_text(widget: tk.Text, value: str) -> None:
        widget.delete("1.0", tk.END)
        widget.insert("1.0", value)

    @staticmethod
    def _get_text(widget: tk.Text) -> str:
        return widget.get("1.0", tk.END).strip()

    def refresh(self, *, select_id: str = "") -> None:
        status = STATUS_FILTERS.get(self.filter_variable.get(), "")
        try:
            records = self.service.list(profile_id=self.profile_id, status=status)
        except Exception as exc:  # UI boundary: surface storage errors without crashing Tk.
            self._show_error("刷新能力证据失败", exc)
            return
        self.records_by_id = {
            str(item["record"]["evidence_id"]): item for item in records
        }
        for item_id in self.record_tree.get_children():
            self.record_tree.delete(item_id)
        for aggregate in records:
            record = aggregate["record"]
            evidence_id = str(record["evidence_id"])
            self.record_tree.insert(
                "",
                tk.END,
                iid=evidence_id,
                text=str(record["title"]),
                values=(
                    EVIDENCE_TYPE_LABELS.get(str(record["evidence_type"]), "其他证据"),
                    STATUS_LABELS.get(str(record["status"]), str(record["status"])),
                    f"v{record['version']}",
                ),
            )
        target = select_id or self.selected_evidence_id
        if target and target in self.records_by_id:
            self.record_tree.selection_set(target)
            self.record_tree.focus(target)
            self.record_tree.see(target)
            self._load_aggregate(self.records_by_id[target])
        elif records:
            first_id = str(records[0]["record"]["evidence_id"])
            self.record_tree.selection_set(first_id)
            self.record_tree.focus(first_id)
            self._load_aggregate(records[0])
        elif self.selected_evidence_id:
            self.new_draft()
        self.status_variable.set(f"当前筛选下共 {len(records)} 条证据")

    def _on_record_selected(self, _event: tk.Event[tk.Misc]) -> None:
        selection = self.record_tree.selection()
        if selection and selection[0] in self.records_by_id:
            self._load_aggregate(self.records_by_id[selection[0]])

    def _load_aggregate(self, aggregate: dict[str, Any]) -> None:
        record = aggregate["record"]
        self.selected_evidence_id = str(record["evidence_id"])
        self.selected_version = int(record["version"])
        self.selected_status = str(record["status"])
        self.current_claims = [dict(item) for item in aggregate.get("claims", [])]
        self.evidence_type_variable.set(
            EVIDENCE_TYPE_LABELS.get(str(record["evidence_type"]), "其他证据")
        )
        self.title_variable.set(str(record["title"]))
        self._set_text(self.objective_text, str(record.get("objective", "")))
        self._set_text(
            self.responsibilities_text,
            "\n".join(record.get("responsibilities", [])),
        )
        self._set_text(
            self.technical_stack_text,
            "\n".join(record.get("technical_stack", [])),
        )
        self._set_text(self.challenges_text, "\n".join(record.get("challenges", [])))
        self._set_text(self.actions_text, "\n".join(record.get("actions", [])))
        self._set_text(
            self.results_text,
            "\n".join(record.get("verifiable_results", [])),
        )
        self._set_text(self.retrospective_text, str(record.get("retrospective", "")))
        self._set_text(self.claims_text, format_claim_rows(self.current_claims))
        self._set_text(
            self.sources_text,
            "\n".join(record.get("source_references", [])),
        )
        status = STATUS_LABELS.get(self.selected_status, self.selected_status)
        source = SOURCE_KIND_LABELS.get(str(record.get("source_kind", "manual")), "未知来源")
        reason = str(record.get("rejection_reason", "")).strip()
        suffix = f"；拒绝原因：{reason}" if reason else ""
        self.record_state_variable.set(
            f"{status} · v{self.selected_version} · {source}{suffix}"
        )

    def new_draft(self) -> None:
        self.selected_evidence_id = ""
        self.selected_version = 0
        self.selected_status = "draft"
        self.current_claims = []
        self.evidence_type_variable.set(EVIDENCE_TYPE_LABELS["project"])
        self.title_variable.set("")
        for widget in (
            self.objective_text,
            self.responsibilities_text,
            self.technical_stack_text,
            self.challenges_text,
            self.actions_text,
            self.results_text,
            self.retrospective_text,
            self.claims_text,
            self.sources_text,
        ):
            self._set_text(widget, "")
        self.record_state_variable.set("未保存草稿")
        self.status_variable.set("已创建空白编辑草稿；尚未写入数据库")

    def _form_payload(self) -> dict[str, Any]:
        title = self.title_variable.get().strip()
        if not title:
            raise ValueError("请填写证据标题")
        evidence_type = _EVIDENCE_TYPE_BY_LABEL.get(
            self.evidence_type_variable.get(),
            "other",
        )
        parsed_claims = parse_claim_rows(self._get_text(self.claims_text))
        if not parsed_claims:
            raise ValueError("请至少填写一条可核验的原子声明")
        source_references = split_editor_values(self._get_text(self.sources_text))
        claims = merge_claim_details(parsed_claims, self.current_claims)
        if source_references:
            for claim in claims:
                if not str(
                    claim.get("source_reference", claim.get("sourceRef", ""))
                ).strip():
                    claim["source_reference"] = source_references[0]
        return {
            "evidence_type": evidence_type,
            "title": title,
            "objective": self._get_text(self.objective_text),
            "responsibilities": split_editor_values(
                self._get_text(self.responsibilities_text)
            ),
            "technical_stack": split_editor_values(
                self._get_text(self.technical_stack_text),
                comma_separated=True,
            ),
            "challenges": split_editor_values(self._get_text(self.challenges_text)),
            "actions": split_editor_values(self._get_text(self.actions_text)),
            "verifiable_results": split_editor_values(self._get_text(self.results_text)),
            "retrospective": self._get_text(self.retrospective_text),
            "source_references": source_references,
            "claims": claims,
        }

    def save(self) -> None:
        try:
            payload = self._form_payload()
            if self.selected_evidence_id:
                if self.selected_status == "user_confirmed" and not messagebox.askyesno(
                    "重新进入草稿",
                    "修改已确认事实会使其重新进入草稿，并停止参与后续用途，是否继续？",
                    parent=self.frame,
                ):
                    return
                saved = self.service.update(
                    self.selected_evidence_id,
                    expected_version=self.selected_version,
                    **payload,
                )
            else:
                saved = self.service.create_draft(
                    profile_id=self.profile_id,
                    source_kind="manual",
                    **payload,
                )
        except Exception as exc:
            self._show_error("保存能力证据失败", exc)
            return
        evidence_id = str(saved["record"]["evidence_id"])
        self.status_variable.set("能力证据已保存为草稿，尚未参与任何后续用途")
        self._notify_changed()
        self.refresh(select_id=evidence_id)

    def confirm(self) -> None:
        if not self.selected_evidence_id:
            messagebox.showinfo("尚未保存", "请先保存草稿，再进行用户确认。", parent=self.frame)
            return
        if self.selected_status != "draft":
            messagebox.showinfo(
                "当前状态不可确认",
                "只有草稿可以确认；如需修订，请先保存修改使其重新进入草稿。",
                parent=self.frame,
            )
            return
        if not messagebox.askyesno(
            "确认事实与用途",
            (
                "请确认当前记录及每条声明均真实、可核验，并同意其按所选用途参与后续内容生成。"
                "此操作不会自动投递或发送消息。是否确认？"
            ),
            parent=self.frame,
        ):
            return
        try:
            confirmed = self.service.confirm(
                self.selected_evidence_id,
                expected_version=self.selected_version,
            )
        except Exception as exc:
            self._show_error("确认能力证据失败", exc)
            return
        evidence_id = str(confirmed["record"]["evidence_id"])
        self.status_variable.set("已由用户明确确认；后续仅按每条声明的用途使用")
        self._notify_changed()
        self.refresh(select_id=evidence_id)

    def reject(self) -> None:
        if not self.selected_evidence_id:
            messagebox.showinfo("尚未选择", "请选择一条已保存的证据。", parent=self.frame)
            return
        reason = simpledialog.askstring(
            "拒绝能力证据",
            "请输入拒绝原因（用于审计与后续修订）：",
            parent=self.frame,
        )
        if reason is None:
            return
        if not reason.strip():
            messagebox.showwarning("缺少原因", "拒绝原因不能为空。", parent=self.frame)
            return
        try:
            rejected = self.service.reject(
                self.selected_evidence_id,
                expected_version=self.selected_version,
                reason=reason.strip(),
            )
        except Exception as exc:
            self._show_error("拒绝能力证据失败", exc)
            return
        evidence_id = str(rejected["record"]["evidence_id"])
        self.status_variable.set("该证据已拒绝，不会参与后续用途")
        self._notify_changed()
        self.refresh(select_id=evidence_id)

    def delete(self) -> None:
        if not self.selected_evidence_id:
            messagebox.showinfo("尚未选择", "请选择一条已保存的证据。", parent=self.frame)
            return
        if not messagebox.askyesno(
            "删除能力证据",
            "删除后无法在界面中恢复；若该事实已确认，也会立即停止参与后续用途。是否继续？",
            parent=self.frame,
        ):
            return
        try:
            deleted = self.service.delete(
                self.selected_evidence_id,
                expected_version=self.selected_version,
            )
        except Exception as exc:
            self._show_error("删除能力证据失败", exc)
            return
        if not deleted:
            messagebox.showwarning("删除失败", "记录不存在或已被其他操作更新。", parent=self.frame)
            return
        self.selected_evidence_id = ""
        self.status_variable.set("能力证据已删除")
        self._notify_changed()
        self.refresh()

    def import_profile_drafts(self) -> None:
        try:
            suggestions = self.service.suggest_from_profile(self.profile_id)
        except Exception as exc:
            self._show_error("读取旧画像失败", exc)
            return
        if not suggestions:
            messagebox.showinfo(
                "没有可导入内容",
                "旧职业画像中暂未找到教育、技能、项目、工作、证书或能力摘要。",
                parent=self.frame,
            )
            return
        if not messagebox.askyesno(
            "导入为草稿",
            (
                f"将从旧职业画像生成 {len(suggestions)} 条独立草稿。导入不会自动确认，"
                "重复点击可能产生重复草稿。是否继续？"
            ),
            parent=self.frame,
        ):
            return
        try:
            imported = self.service.import_profile_drafts(self.profile_id)
        except Exception as exc:
            self._show_error("导入旧画像草稿失败", exc)
            return
        select_id = str(imported[0]["record"]["evidence_id"]) if imported else ""
        self.status_variable.set(f"已导入 {len(imported)} 条草稿；需逐条核验并手动确认")
        self._notify_changed()
        self.refresh(select_id=select_id)

    def _notify_changed(self) -> None:
        if self.on_evidence_changed is not None:
            self.on_evidence_changed()

    def _show_error(self, title: str, error: Exception) -> None:
        self.status_variable.set(f"{title}：{error}")
        messagebox.showerror(title, str(error), parent=self.frame)
