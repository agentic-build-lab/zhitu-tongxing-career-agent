from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
from queue import Empty, Queue
from threading import Thread
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from tkinter.scrolledtext import ScrolledText
from typing import Any, Callable

from .offer_decision import OfferDecisionRepository
from .offer_models import OfferVersionStatus
from .source_document_ingestion import SourceDocumentIngestionService
from .source_document_models import SourceDocument, SourceDocumentSegment
from .source_document_repository import SourceDocumentRepository


DOCUMENT_KIND_LABELS = {
    "候选人资料": "candidate",
    "Offer 文件": "offer",
    "通用资料": "generic",
}
DOCUMENT_KIND_DISPLAY = {value: label for label, value in DOCUMENT_KIND_LABELS.items()}
EXTRACTION_STATUS_LABELS = {
    "extracted": "已提取",
    "ocr_required": "需要 OCR",
}


@dataclass(frozen=True, slots=True)
class DocumentOwnerSelection:
    document_kind: str
    owner_type: str
    owner_id: str


def resolve_document_owner(
    kind: str,
    *,
    offer_version_id: str = "",
    offer_version_status: str = "",
) -> DocumentOwnerSelection:
    """Resolve a UI category into the immutable document ownership tuple."""

    normalized_kind = DOCUMENT_KIND_LABELS.get(kind.strip(), kind.strip().casefold())
    if normalized_kind == "candidate":
        return DocumentOwnerSelection(
            document_kind="candidate",
            owner_type="candidate_profile",
            owner_id="primary",
        )
    if normalized_kind == "generic":
        return DocumentOwnerSelection(
            document_kind="generic",
            owner_type="none",
            owner_id="",
        )
    if normalized_kind != "offer":
        raise ValueError("资料类别无效")

    normalized_version_id = offer_version_id.strip()
    if not normalized_version_id:
        raise ValueError("Offer 文件必须选择或输入现有草稿 Offer 版本")
    normalized_status = str(
        getattr(offer_version_status, "value", offer_version_status)
    ).strip()
    if normalized_status != OfferVersionStatus.DRAFT.value:
        raise ValueError("Offer 文件只能归属到现有草稿 Offer 版本")
    return DocumentOwnerSelection(
        document_kind="offer",
        owner_type="offer_version",
        owner_id=normalized_version_id,
    )


def format_segment_locator(locator: dict[str, Any]) -> str:
    kind = str(locator.get("kind", "")).strip()
    part = int(locator.get("part", 0) or 0)
    suffix = f"，片段 {part}" if part else ""
    if kind == "pdf_page":
        return f"PDF 第 {int(locator.get('page', 0) or 0)} 页{suffix}"
    if kind == "docx_paragraph":
        return f"Word 第 {int(locator.get('paragraph', 0) or 0)} 段{suffix}"
    if kind == "docx_table_row":
        return (
            f"Word 第 {int(locator.get('table', 0) or 0)} 张表"
            f"第 {int(locator.get('row', 0) or 0)} 行{suffix}"
        )
    if kind in {"text_lines", "markdown_lines"}:
        start = int(locator.get("line_start", 0) or 0)
        end = int(locator.get("line_end", start) or start)
        label = "Markdown" if kind == "markdown_lines" else "文本"
        return f"{label} 第 {start}-{end} 行{suffix}"
    if kind == "json_pointer":
        pointer = str(locator.get("pointer", "")).strip() or "/"
        return f"JSON 节点 {pointer}{suffix}"
    return "结构化位置" + suffix


def format_document_summary(document: SourceDocument) -> str:
    """Build a path-free summary suitable for UI and diagnostics."""

    document.validate()
    category = DOCUMENT_KIND_DISPLAY.get(document.document_kind, document.document_kind)
    status = EXTRACTION_STATUS_LABELS.get(
        document.extraction_status,
        document.extraction_status,
    )
    authorization = (
        "已授权智能分析" if document.codex_access_granted else "未授权智能分析"
    )
    owner = {
        "candidate_profile": "候选人 primary",
        "offer_version": f"Offer 草稿 {document.owner_id}",
        "none": "无业务归属",
    }.get(document.owner_type, document.owner_type)
    lines = [
        f"资料名称：{Path(document.display_name).name}",
        f"资料类别：{category}",
        f"业务归属：{owner}",
        f"文件格式：{document.file_suffix}",
        f"提取状态：{status}",
        f"提取规模：{document.extracted_characters} 个字符，{document.segment_count} 个片段",
        f"智能分析权限：{authorization}",
        "路径隐私：完整本地路径不会出现在 Codex 或本地 API 的资料上下文中。",
    ]
    if document.extraction_status == "ocr_required":
        lines.append("扫描件提示：当前 PDF 没有可提取文字，需要用户另行选择 OCR。")
    if document.warnings:
        lines.append("提取提示：" + "；".join(str(item) for item in document.warnings))
    return "\n".join(lines)


def document_workspace_action_state(
    document: SourceDocument | None,
    *,
    analysis_in_progress: bool = False,
) -> dict[str, bool | str]:
    if document is None:
        return {
            "preview": False,
            "grant_codex": False,
            "revoke_codex": False,
            "analyze": False,
            "requires_ocr": False,
            "reason": "请先选择资料",
        }
    document.validate()
    requires_ocr = document.extraction_status == "ocr_required"
    analyzable_kind = document.document_kind in {"candidate", "offer"}
    analyze = (
        analyzable_kind
        and document.extraction_status == "extracted"
        and document.segment_count > 0
        and document.codex_access_granted
        and not analysis_in_progress
    )
    if requires_ocr:
        reason = "扫描 PDF 需要先完成 OCR，系统不会自动下载模型"
    elif document.document_kind == "generic":
        reason = "通用资料当前仅供 Codex 按授权读取，不触发候选人或 Offer 分析"
    elif not document.codex_access_granted:
        reason = "请先明确授权智能分析读取脱敏片段"
    elif analysis_in_progress:
        reason = "本地 API 分析进行中"
    else:
        reason = "可以预览、调整 Codex 授权或发起本地 API 分析"
    return {
        "preview": document.extraction_status == "extracted" and document.segment_count > 0,
        "grant_codex": not document.codex_access_granted,
        "revoke_codex": document.codex_access_granted,
        "analyze": analyze,
        "requires_ocr": requires_ocr,
        "reason": reason,
    }


class DocumentWorkspaceTab:
    """Standalone local document and Codex authorization workspace."""

    def __init__(
        self,
        parent: tk.Misc,
        repository: object,
        model_service: object | None = None,
        on_analyze_document: Callable[[str, str], Any] | None = None,
        on_analysis_complete: Callable[[], None] | None = None,
    ) -> None:
        self.model_service = model_service
        self.on_analyze_document = on_analyze_document
        self.on_analysis_complete = on_analysis_complete
        self.source_repository = (
            repository
            if isinstance(repository, SourceDocumentRepository)
            else SourceDocumentRepository(repository)
        )
        self.offer_repository = OfferDecisionRepository(repository)
        self.ingestion_service = SourceDocumentIngestionService(self.source_repository)

        self.frame = ttk.Frame(parent, padding=8)
        self.kind_variable = tk.StringVar(value="候选人资料")
        self.offer_version_variable = tk.StringVar()
        self.status_variable = tk.StringVar(value="资料与 Codex 工作台已就绪")
        self.ocr_variable = tk.StringVar()
        self.action_reason_variable = tk.StringVar(value="请先选择资料")
        self._document_by_item: dict[str, SourceDocument] = {}
        self._segment_by_item: dict[str, SourceDocumentSegment] = {}
        self.current_document: SourceDocument | None = None
        self._analysis_in_progress = False
        self._analysis_queue: Queue[tuple[str, Any]] = Queue()

        self._build()
        self.refresh_all()

    def _build(self) -> None:
        boundary = ttk.LabelFrame(self.frame, text="本地资料与权限边界", padding=8)
        boundary.pack(fill=tk.X, pady=(0, 8))
        ttk.Label(
            boundary,
            text=(
                "文件只在本机解析。默认不授权智能分析；只有点击授权后，Codex或当前API"
                "才能读取经过脱敏和字符预算限制的片段。完整本地路径不会进入上下文。"
            ),
            foreground="#245b87",
            wraplength=1050,
        ).pack(side=tk.LEFT, fill=tk.X, expand=True)
        ttk.Label(boundary, textvariable=self.status_variable).pack(side=tk.RIGHT, padx=(12, 0))

        import_frame = ttk.LabelFrame(self.frame, text="导入资料", padding=8)
        import_frame.pack(fill=tk.X, pady=(0, 8))
        ttk.Label(import_frame, text="资料类别").grid(row=0, column=0, sticky="w")
        kind_combo = ttk.Combobox(
            import_frame,
            textvariable=self.kind_variable,
            values=list(DOCUMENT_KIND_LABELS),
            state="readonly",
            width=16,
        )
        kind_combo.grid(row=0, column=1, sticky="w", padx=(6, 14))
        kind_combo.bind("<<ComboboxSelected>>", self._on_kind_changed)
        ttk.Label(import_frame, text="Offer 草稿版本").grid(row=0, column=2, sticky="w")
        self.offer_version_combo = ttk.Combobox(
            import_frame,
            textvariable=self.offer_version_variable,
            state="disabled",
            width=42,
        )
        self.offer_version_combo.grid(row=0, column=3, sticky="ew", padx=(6, 14))
        ttk.Button(import_frame, text="选择本地文件并导入", command=self.choose_and_import).grid(
            row=0,
            column=4,
            padx=(0, 6),
        )
        ttk.Button(import_frame, text="刷新", command=self.refresh_all).grid(row=0, column=5)
        ttk.Label(
            import_frame,
            text="支持 TXT、Markdown、JSON、Word DOCX 和 PDF；扫描 PDF 不会自动运行或下载 OCR。",
            foreground="#6d5500",
        ).grid(row=1, column=0, columnspan=6, sticky="w", pady=(7, 0))
        import_frame.columnconfigure(3, weight=1)

        pane = ttk.Panedwindow(self.frame, orient=tk.HORIZONTAL)
        pane.pack(fill=tk.BOTH, expand=True)
        documents = ttk.LabelFrame(pane, text="本地导入列表", padding=8)
        preview = ttk.LabelFrame(pane, text="结构化片段预览", padding=8)
        pane.add(documents, weight=2)
        pane.add(preview, weight=3)

        columns = ("name", "kind", "status", "authorization", "owner")
        self.document_tree = ttk.Treeview(
            documents,
            columns=columns,
            show="headings",
            height=15,
        )
        headings = {
            "name": "资料名称",
            "kind": "类别",
            "status": "提取状态",
            "authorization": "Codex 权限",
            "owner": "归属",
        }
        widths = {"name": 190, "kind": 90, "status": 85, "authorization": 90, "owner": 190}
        for column in columns:
            self.document_tree.heading(column, text=headings[column])
            self.document_tree.column(column, width=widths[column], anchor="w")
        self.document_tree.pack(fill=tk.BOTH, expand=True)
        self.document_tree.bind("<<TreeviewSelect>>", self._on_document_selected)

        controls = ttk.Frame(documents)
        controls.pack(fill=tk.X, pady=(8, 0))
        self.grant_button = ttk.Button(
            controls,
            text="授权智能分析",
            command=lambda: self.set_codex_access(True),
        )
        self.grant_button.pack(side=tk.LEFT)
        self.revoke_button = ttk.Button(
            controls,
            text="撤销智能分析授权",
            command=lambda: self.set_codex_access(False),
        )
        self.revoke_button.pack(side=tk.LEFT, padx=(6, 0))
        self.analyze_button = ttk.Button(
            controls,
            text="本地 API 分析",
            command=self.analyze_current_document,
        )
        self.analyze_button.pack(side=tk.LEFT, padx=(12, 0))
        ttk.Label(documents, textvariable=self.action_reason_variable, wraplength=620).pack(
            fill=tk.X,
            pady=(7, 0),
        )

        self.summary_text = ScrolledText(preview, height=9, wrap=tk.WORD, state=tk.DISABLED)
        self.summary_text.pack(fill=tk.X)
        ttk.Label(
            preview,
            textvariable=self.ocr_variable,
            foreground="#a12622",
            wraplength=660,
        ).pack(fill=tk.X, pady=(5, 5))

        segment_columns = ("ordinal", "locator", "heading", "characters")
        self.segment_tree = ttk.Treeview(
            preview,
            columns=segment_columns,
            show="headings",
            height=8,
        )
        for column, heading, width in (
            ("ordinal", "序号", 55),
            ("locator", "来源位置", 210),
            ("heading", "章节", 180),
            ("characters", "字符数", 70),
        ):
            self.segment_tree.heading(column, text=heading)
            self.segment_tree.column(column, width=width, anchor="w")
        self.segment_tree.pack(fill=tk.BOTH, expand=True)
        self.segment_tree.bind("<<TreeviewSelect>>", self._on_segment_selected)
        self.segment_text = ScrolledText(preview, height=7, wrap=tk.WORD, state=tk.DISABLED)
        self.segment_text.pack(fill=tk.BOTH, expand=True, pady=(6, 0))
        ttk.Label(preview, text="本地 API / Codex 分析结果").pack(anchor="w", pady=(7, 2))
        self.analysis_text = ScrolledText(preview, height=6, wrap=tk.WORD, state=tk.DISABLED)
        self.analysis_text.pack(fill=tk.BOTH, expand=True)

    @staticmethod
    def _replace_text(widget: ScrolledText, value: str) -> None:
        widget.configure(state=tk.NORMAL)
        widget.delete("1.0", tk.END)
        widget.insert("1.0", value)
        widget.configure(state=tk.DISABLED)

    def _draft_offer_version_ids(self) -> list[str]:
        version_ids: list[str] = []
        for package in self.offer_repository.list_packages():
            for version in self.offer_repository.list_versions(package.offer_id):
                if version.status is OfferVersionStatus.DRAFT:
                    version_ids.append(version.offer_version_id)
        return sorted(version_ids)

    def _on_kind_changed(self, _event: object | None = None) -> None:
        is_offer = DOCUMENT_KIND_LABELS.get(self.kind_variable.get()) == "offer"
        self.offer_version_combo.configure(state="normal" if is_offer else "disabled")

    def _current_owner(self) -> DocumentOwnerSelection:
        kind = self.kind_variable.get()
        if DOCUMENT_KIND_LABELS.get(kind) != "offer":
            return resolve_document_owner(kind)
        version_id = self.offer_version_variable.get().strip()
        version = self.offer_repository.get_version(version_id)
        if version is None:
            raise ValueError("Offer 版本不存在，请选择或输入现有草稿版本")
        return resolve_document_owner(
            kind,
            offer_version_id=version.offer_version_id,
            offer_version_status=version.status.value,
        )

    def choose_and_import(self) -> None:
        try:
            owner = self._current_owner()
        except Exception as exc:
            messagebox.showwarning("无法导入资料", str(exc), parent=self.frame.winfo_toplevel())
            return
        selected = filedialog.askopenfilename(
            parent=self.frame.winfo_toplevel(),
            title="选择本地资料文件",
            filetypes=(
                ("支持的资料文件", "*.txt *.md *.json *.docx *.pdf"),
                ("文本和 Markdown", "*.txt *.md"),
                ("JSON", "*.json"),
                ("Word DOCX", "*.docx"),
                ("PDF", "*.pdf"),
            ),
        )
        if not selected:
            return
        try:
            imported = self.ingestion_service.import_document(
                Path(selected),
                document_kind=owner.document_kind,
                owner_type=owner.owner_type,
                owner_id=owner.owner_id,
                codex_access_granted=False,
            )
            self.status_variable.set(
                "资料已存在，保留此前 Codex 授权"
                if imported.document.codex_access_granted
                else "资料已导入；Codex 权限保持关闭"
            )
            self.refresh_all(preferred_document_id=imported.document.document_id)
            if imported.document.extraction_status == "ocr_required":
                messagebox.showwarning(
                    "扫描 PDF 需要 OCR",
                    "当前 PDF 没有可提取文字。系统不会自动下载模型，请先人工选择 OCR 方案。",
                    parent=self.frame.winfo_toplevel(),
                )
        except Exception as exc:
            messagebox.showerror("导入资料失败", str(exc), parent=self.frame.winfo_toplevel())

    def refresh_all(self, preferred_document_id: str = "") -> None:
        try:
            drafts = self._draft_offer_version_ids()
            self.offer_version_combo.configure(values=drafts)
        except Exception:
            self.offer_version_combo.configure(values=())
        selected_id = preferred_document_id or (
            self.current_document.document_id if self.current_document else ""
        )
        for item in self.document_tree.get_children():
            self.document_tree.delete(item)
        self._document_by_item.clear()
        for document in self.source_repository.list_documents(limit=500):
            item = self.document_tree.insert(
                "",
                tk.END,
                iid=document.document_id,
                values=(
                    Path(document.display_name).name,
                    DOCUMENT_KIND_DISPLAY.get(document.document_kind, document.document_kind),
                    EXTRACTION_STATUS_LABELS.get(
                        document.extraction_status,
                        document.extraction_status,
                    ),
                    "已授权" if document.codex_access_granted else "未授权",
                    document.owner_id or "无业务归属",
                ),
            )
            self._document_by_item[item] = document
        if selected_id and selected_id in self._document_by_item:
            self.document_tree.selection_set(selected_id)
            self.document_tree.focus(selected_id)
            self._load_document(self._document_by_item[selected_id])
        elif self._document_by_item:
            first = next(iter(self._document_by_item))
            self.document_tree.selection_set(first)
            self.document_tree.focus(first)
            self._load_document(self._document_by_item[first])
        else:
            self._load_document(None)
        self._on_kind_changed()

    def _on_document_selected(self, _event: object | None = None) -> None:
        selection = self.document_tree.selection()
        self._load_document(self._document_by_item.get(selection[0]) if selection else None)

    def _load_document(self, document: SourceDocument | None) -> None:
        self.current_document = document
        for item in self.segment_tree.get_children():
            self.segment_tree.delete(item)
        self._segment_by_item.clear()
        self._replace_text(self.segment_text, "")
        if document is None:
            self._replace_text(self.summary_text, "尚未导入资料。")
            self.ocr_variable.set("")
            self._apply_action_state()
            return
        self._replace_text(self.summary_text, format_document_summary(document))
        self.ocr_variable.set(
            "扫描 PDF 需要 OCR：当前没有可供分析的文字片段。"
            if document.extraction_status == "ocr_required"
            else ""
        )
        for segment in self.source_repository.list_segments(document.document_id):
            item = self.segment_tree.insert(
                "",
                tk.END,
                values=(
                    segment.ordinal,
                    format_segment_locator(segment.locator),
                    segment.heading,
                    segment.character_count,
                ),
            )
            self._segment_by_item[item] = segment
        self._apply_action_state()

    def _on_segment_selected(self, _event: object | None = None) -> None:
        selection = self.segment_tree.selection()
        segment = self._segment_by_item.get(selection[0]) if selection else None
        self._replace_text(self.segment_text, segment.text if segment else "")

    def _apply_action_state(self) -> None:
        state = document_workspace_action_state(
            self.current_document,
            analysis_in_progress=self._analysis_in_progress,
        )
        self.grant_button.configure(state=tk.NORMAL if state["grant_codex"] else tk.DISABLED)
        self.revoke_button.configure(state=tk.NORMAL if state["revoke_codex"] else tk.DISABLED)
        self.analyze_button.configure(state=tk.NORMAL if state["analyze"] else tk.DISABLED)
        self.action_reason_variable.set(str(state["reason"]))

    def set_codex_access(self, granted: bool) -> None:
        if self.current_document is None:
            return
        try:
            updated = self.source_repository.set_codex_access(
                self.current_document.document_id,
                granted,
                actor="user",
            )
            self.status_variable.set("智能分析授权已开启" if granted else "智能分析授权已撤销")
            self.refresh_all(preferred_document_id=updated.document_id)
        except Exception as exc:
            messagebox.showerror("更新授权失败", str(exc), parent=self.frame.winfo_toplevel())

    def analyze_current_document(self) -> None:
        document = self.current_document
        state = document_workspace_action_state(
            document,
            analysis_in_progress=self._analysis_in_progress,
        )
        if document is None or not state["analyze"]:
            messagebox.showwarning("无法分析资料", str(state["reason"]), parent=self.frame)
            return
        if self.on_analyze_document is None:
            messagebox.showinfo(
                "尚未接入本地 API 分析器",
                "可以先授权 Codex，再由职业代理的文档工具按需读取片段并生成待复核提案。",
                parent=self.frame.winfo_toplevel(),
            )
            return
        self._analysis_in_progress = True
        self.status_variable.set("本地 API 正在分析资料")
        self._apply_action_state()
        Thread(
            target=self._analysis_worker,
            args=(document.document_id, document.document_kind),
            name="document_workspace_analysis",
            daemon=True,
        ).start()
        self.frame.after(100, self._poll_analysis_queue)

    def _analysis_worker(self, document_id: str, document_kind: str) -> None:
        assert self.on_analyze_document is not None
        try:
            result = self.on_analyze_document(document_id, document_kind)
            self._analysis_queue.put(("success", result))
        except Exception as exc:
            self._analysis_queue.put(("error", exc))

    def _poll_analysis_queue(self) -> None:
        try:
            status, payload = self._analysis_queue.get_nowait()
        except Empty:
            if self._analysis_in_progress:
                self.frame.after(100, self._poll_analysis_queue)
            return
        self._analysis_in_progress = False
        if status == "success":
            rendered = (
                json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True)
                if isinstance(payload, (dict, list))
                else str(payload or "分析已完成，未返回额外内容。")
            )
            self._replace_text(self.analysis_text, rendered)
            self.status_variable.set("本地 API 分析完成")
            if self.on_analysis_complete is not None:
                self.on_analysis_complete()
        else:
            self.status_variable.set("本地 API 分析失败")
            messagebox.showerror(
                "分析资料失败",
                str(payload),
                parent=self.frame.winfo_toplevel(),
            )
        self._apply_action_state()
