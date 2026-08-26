from __future__ import annotations

from dataclasses import replace
import re
import threading
import tkinter as tk
from tkinter import messagebox, simpledialog, ttk
from tkinter.scrolledtext import ScrolledText
from queue import Empty, Queue
from typing import Any, Iterable
from uuid import uuid4

from .career_models import JobOpportunity
from .career_resume_reasoner import CareerResumeReasoner
from .career_store import CareerRepository
from .resume_ai_proposal import ResumeAiProposal, ResumeAiProposalService
from .resume_document_export import (
    ResumeDocumentExportService,
    render_resume_markdown,
)
from .resume_models import (
    RESUME_SECTION_KINDS,
    ResumeAuditReport,
    ResumeBlock,
    ResumeContent,
    ResumeDocument,
    ResumeRevision,
    resume_content_hash,
)
from .resume_studio import (
    RESUME_APPROVAL_CONFIRMATION,
    ResumeStudioService,
)


SECTION_LABELS = {
    "identity": "个人信息",
    "summary": "个人概述",
    "education": "教育背景",
    "skills": "核心技能",
    "project": "项目经历",
    "work": "工作与实习经历",
    "certificate": "证书与荣誉",
    "links": "作品与链接",
    "other": "其他经历",
}
REVISION_STATUS_LABELS = {
    "draft": "草稿",
    "fact_review_required": "待事实核对",
    "approved": "已批准",
    "archived": "已归档",
}
DOCUMENT_KIND_LABELS = {
    "master": "事实母版",
    "job_variant": "岗位版本",
}
FACT_STATE_LABELS = {
    "canonical": "原始事实",
    "presentation_reviewed": "措辞已核对",
    "fact_review_required": "待事实核对",
}
CREATED_BY_LABELS = {
    "rules": "规则引擎",
    "user": "用户",
    "deepseek": "DeepSeek",
    "zhipu": "智谱",
    "codex": "Codex",
}

_SECTION_BY_LABEL = {label: key for key, label in SECTION_LABELS.items()}


def format_opportunity_label(opportunity: JobOpportunity) -> str:
    """Return a stable, human-readable label without losing the source ID."""

    location = opportunity.city.strip() or "城市待确认"
    salary = opportunity.salary_text.strip() or "薪资待确认"
    return (
        f"{opportunity.company_name}｜{opportunity.job_title}｜{location}｜{salary}"
        f"｜{opportunity.opportunity_id}"
    )


def format_document_values(document: ResumeDocument) -> tuple[str, str, str]:
    return (
        document.title,
        DOCUMENT_KIND_LABELS.get(document.document_kind, document.document_kind),
        document.opportunity_id or "—",
    )


def format_revision_values(revision: ResumeRevision) -> tuple[str, str, str, str]:
    return (
        f"v{revision.version}",
        REVISION_STATUS_LABELS.get(revision.status, revision.status),
        CREATED_BY_LABELS.get(revision.created_by, revision.created_by),
        revision.updated_at[:19].replace("T", " "),
    )


def parse_fact_references(text: str) -> list[str]:
    """Parse newline/comma separated fact bindings and reject ambiguous IDs."""

    values: list[str] = []
    for raw in re.split(r"[\n,，;；]+", text):
        value = raw.strip()
        if not value or value in values:
            continue
        if ":" not in value:
            raise ValueError(f"事实引用必须包含类型前缀和冒号：{value}")
        values.append(value)
    return values


def build_edited_block(
    source: ResumeBlock,
    *,
    section: str,
    title: str,
    text: str,
    fact_references: str,
    visible: bool,
) -> ResumeBlock:
    """Map one structured editor form back to a domain block.

    The fact state is intentionally preserved here. ``ResumeStudioService`` is
    the only component allowed to decide whether an edit needs fact review.
    """

    section_kind = _SECTION_BY_LABEL.get(section.strip(), section.strip())
    if section_kind not in RESUME_SECTION_KINDS:
        raise ValueError("简历章节类型无效")
    block = replace(
        source,
        section_kind=section_kind,
        title=title.strip(),
        text=text.strip(),
        fact_refs=parse_fact_references(fact_references),
        visible=bool(visible),
    )
    block.validate()
    return block


def build_resume_content(
    source: ResumeContent,
    blocks: Iterable[ResumeBlock],
    *,
    target_job_title: str,
    target_company: str,
) -> ResumeContent:
    content = replace(
        source,
        blocks=list(blocks),
        target_job_title=target_job_title.strip(),
        target_company=target_company.strip(),
    )
    content.validate()
    return content


def selected_export_formats(
    *,
    markdown: bool,
    docx: bool,
    pdf: bool,
) -> tuple[str, ...]:
    return tuple(
        name
        for name, enabled in (
            ("markdown", markdown),
            ("docx", docx),
            ("pdf", pdf),
        )
        if enabled
    )


def format_audit_report(report: ResumeAuditReport, *, title: str) -> str:
    lines = [
        title,
        "=" * len(title),
        f"得分：{report.score}/100",
        f"是否阻止批准：{'是' if report.blocking else '否'}",
        "",
        "检查项：",
    ]
    if report.issues:
        for issue in report.issues:
            severity = "阻断" if issue.severity == "block" else "提醒"
            location = f"（内容块：{issue.block_id}）" if issue.block_id else ""
            lines.append(f"- [{severity}] {issue.message}{location}")
    else:
        lines.append("- 未发现问题")
    coverage_groups = (
        ("岗位要求中已支持且已展示", report.supported_and_shown),
        ("已有事实支持但尚未展示", report.supported_not_shown),
        ("当前事实不支持的岗位要求", report.unsupported_requirements),
    )
    for label, values in coverage_groups:
        if values:
            lines.extend(("", f"{label}：", *[f"- {value}" for value in values]))
    return "\n".join(lines)


def format_revision_diff(difference: dict[str, Any]) -> str:
    lines = [
        "简历版本差异",
        "============",
        f"起始版本：{difference.get('fromRevisionId', '—')}",
        f"目标版本：{difference.get('toRevisionId', '—')}",
        f"章节顺序变化：{'是' if difference.get('orderChanged') else '否'}",
        f"目标岗位/公司变化：{'是' if difference.get('targetChanged') else '否'}",
        "",
        "新增内容块："
        + ("、".join(difference.get("addedBlockIds", [])) or "无"),
        "删除内容块："
        + ("、".join(difference.get("removedBlockIds", [])) or "无"),
        "",
        "修改内容块：",
    ]
    changed = difference.get("changedBlocks", [])
    if not changed:
        lines.append("- 无")
    for item in changed:
        labels = {
            "title": "标题",
            "text": "正文",
            "factRefs": "事实引用",
            "factState": "事实状态",
            "visible": "可见性",
        }
        fields = "、".join(labels.get(field, field) for field in item.get("fields", []))
        lines.append(f"- {item.get('blockId', '未知内容块')}：{fields or '未知变化'}")
    return "\n".join(lines)


def format_ai_proposal_report(proposal: ResumeAiProposal) -> str:
    lines = [
        "AI 简历优化提案",
        "================",
        f"模型：{proposal.provider} / {proposal.model}",
        f"新修订：v{proposal.revision.version}（{proposal.revision.status}）",
        "说明：这是待人工核对的新版本，AI 没有批准权限。",
        "",
        "调整理由：",
    ]
    if proposal.reasoning:
        for item in proposal.reasoning:
            lines.append(
                f"- {item.get('blockId', '未知内容块')}｜"
                f"{item.get('operation', '未知操作')}：{item.get('reason', '')}"
            )
    else:
        lines.append("- 无")
    lines.extend(("", "岗位要求覆盖："))
    if proposal.coverage:
        for item in proposal.coverage:
            note = str(item.get("note", "")).strip()
            suffix = f"｜{note}" if note else ""
            lines.append(
                f"- {item.get('requirementId', '未知要求')}："
                f"{item.get('state', 'unknown')}{suffix}"
            )
    else:
        lines.append("- 当前版本未绑定结构化岗位要求")
    return "\n".join(lines)


class ResumeStudioTab:
    """Embeddable, local-only resume workspace with append-only revisions."""

    def __init__(
        self,
        parent: tk.Misc,
        repository: CareerRepository,
        *,
        profile_id: str = "primary",
        project_root: Any | None = None,
        model_service: Any | None = None,
    ) -> None:
        self.frame = ttk.Frame(parent, padding=8)
        self.repository = repository
        self.service = ResumeStudioService(repository)
        self.export_service = ResumeDocumentExportService(
            project_root=project_root,
            formal_export_validator=self.service.validate_formal_export_revision,
        )
        self.ai_proposal_service = (
            ResumeAiProposalService(
                repository,
                CareerResumeReasoner(model_service),
                studio_service=self.service,
            )
            if model_service is not None
            else None
        )
        self.profile_id = profile_id.strip() or "primary"

        self.opportunities_by_label: dict[str, JobOpportunity] = {}
        self.documents_by_id: dict[str, ResumeDocument] = {}
        self.revisions_by_id: dict[str, ResumeRevision] = {}
        self.revision_ids_by_label: dict[str, str] = {}
        self.current_document: ResumeDocument | None = None
        self.current_revision: ResumeRevision | None = None
        self.working_blocks: list[ResumeBlock] = []
        self.selected_block_id = ""
        self._loading_navigation = False
        self._loading_block = False
        self._ai_proposal_running = False
        self._ai_proposal_results: Queue[tuple[ResumeAiProposal | None, Exception | None]] = Queue()

        self.status_variable = tk.StringVar(value="简历工作室已就绪")
        self.opportunity_variable = tk.StringVar()
        self.document_state_variable = tk.StringVar(value="请选择或创建简历")
        self.target_job_variable = tk.StringVar()
        self.target_company_variable = tk.StringVar()
        self.block_section_variable = tk.StringVar(value=SECTION_LABELS["other"])
        self.block_title_variable = tk.StringVar()
        self.block_visible_variable = tk.BooleanVar(value=True)
        self.block_fact_state_variable = tk.StringVar(value="—")
        self.confirm_fact_preserving_variable = tk.BooleanVar(value=False)
        self.diff_from_variable = tk.StringVar()
        self.diff_to_variable = tk.StringVar()
        self.export_markdown_variable = tk.BooleanVar(value=True)
        self.export_docx_variable = tk.BooleanVar(value=True)
        self.export_pdf_variable = tk.BooleanVar(value=True)
        self.review_copy_variable = tk.BooleanVar(value=True)

        self._build()
        self.refresh_all()

    def _build(self) -> None:
        boundary = ttk.LabelFrame(self.frame, text="安全边界", padding=(10, 6))
        boundary.pack(fill=tk.X, pady=(0, 8))
        ttk.Label(
            boundary,
            text=(
                "此页面不打开网页、不发送消息。只有点击“AI优化提案”后才会调用当前模型；"
                "联系方式不发送，提案只创建待核对修订，批准必须人工输入确认短语。"
            ),
            wraplength=1120,
        ).pack(side=tk.LEFT, fill=tk.X, expand=True)
        ttk.Label(boundary, textvariable=self.status_variable).pack(
            side=tk.RIGHT, padx=(12, 0)
        )

        workflow = ttk.Frame(self.frame)
        workflow.pack(fill=tk.X, pady=(0, 8))
        ttk.Label(workflow, text="目标岗位：").pack(side=tk.LEFT)
        self.opportunity_combo = ttk.Combobox(
            workflow,
            textvariable=self.opportunity_variable,
            state="readonly",
            width=54,
        )
        self.opportunity_combo.pack(side=tk.LEFT, padx=(0, 8), fill=tk.X, expand=True)
        ttk.Button(workflow, text="刷新岗位", command=self.refresh_opportunities).pack(
            side=tk.LEFT
        )
        ttk.Button(workflow, text="创建/刷新事实母版", command=self.create_master).pack(
            side=tk.LEFT, padx=(8, 0)
        )
        ttk.Button(workflow, text="生成岗位版本", command=self.create_variant).pack(
            side=tk.LEFT, padx=(8, 0)
        )
        self.ai_proposal_button = ttk.Button(
            workflow,
            text="AI优化提案",
            command=self.create_ai_proposal,
            state=(tk.NORMAL if self.ai_proposal_service is not None else tk.DISABLED),
        )
        self.ai_proposal_button.pack(side=tk.LEFT, padx=(8, 0))
        ttk.Button(workflow, text="刷新全部", command=self.refresh_all).pack(
            side=tk.LEFT, padx=(8, 0)
        )

        pane = ttk.Panedwindow(self.frame, orient=tk.HORIZONTAL)
        pane.pack(fill=tk.BOTH, expand=True)
        navigation = ttk.Frame(pane, padding=(0, 0, 6, 0))
        workspace = ttk.Frame(pane, padding=(6, 0))
        inspection = ttk.Frame(pane, padding=(6, 0, 0, 0))
        pane.add(navigation, weight=1)
        pane.add(workspace, weight=2)
        pane.add(inspection, weight=2)
        self._build_navigation(navigation)
        self._build_workspace(workspace)
        self._build_inspection(inspection)

    def _build_navigation(self, parent: ttk.Frame) -> None:
        documents = ttk.LabelFrame(parent, text="简历文档", padding=6)
        documents.pack(fill=tk.BOTH, expand=True, pady=(0, 6))
        self.document_tree = ttk.Treeview(
            documents,
            columns=("title", "kind", "job"),
            show="headings",
            height=8,
            selectmode="browse",
        )
        for key, label, width in (
            ("title", "名称", 170),
            ("kind", "类型", 72),
            ("job", "岗位ID", 105),
        ):
            self.document_tree.heading(key, text=label)
            self.document_tree.column(key, width=width, stretch=key == "title")
        self.document_tree.pack(fill=tk.BOTH, expand=True)
        self.document_tree.bind("<<TreeviewSelect>>", self._on_document_selected)

        revisions = ttk.LabelFrame(parent, text="不可变修订", padding=6)
        revisions.pack(fill=tk.BOTH, expand=True)
        self.revision_tree = ttk.Treeview(
            revisions,
            columns=("version", "status", "actor", "time"),
            show="headings",
            height=10,
            selectmode="browse",
        )
        for key, label, width in (
            ("version", "版本", 52),
            ("status", "状态", 90),
            ("actor", "创建方", 70),
            ("time", "更新时间", 125),
        ):
            self.revision_tree.heading(key, text=label)
            self.revision_tree.column(key, width=width, stretch=key == "time")
        self.revision_tree.pack(fill=tk.BOTH, expand=True)
        self.revision_tree.bind("<<TreeviewSelect>>", self._on_revision_selected)

    def _build_workspace(self, parent: ttk.Frame) -> None:
        header = ttk.LabelFrame(parent, text="当前工作区", padding=6)
        header.pack(fill=tk.X, pady=(0, 6))
        ttk.Label(header, textvariable=self.document_state_variable).grid(
            row=0, column=0, columnspan=4, sticky="w", pady=(0, 4)
        )
        ttk.Label(header, text="目标岗位").grid(row=1, column=0, sticky="w")
        ttk.Entry(header, textvariable=self.target_job_variable).grid(
            row=1, column=1, sticky="ew", padx=(6, 10)
        )
        ttk.Label(header, text="目标公司").grid(row=1, column=2, sticky="w")
        ttk.Entry(header, textvariable=self.target_company_variable).grid(
            row=1, column=3, sticky="ew", padx=(6, 0)
        )
        header.columnconfigure(1, weight=1)
        header.columnconfigure(3, weight=1)

        blocks = ttk.LabelFrame(parent, text="结构化内容块", padding=6)
        blocks.pack(fill=tk.BOTH, expand=True, pady=(0, 6))
        block_actions = ttk.Frame(blocks)
        block_actions.pack(fill=tk.X, pady=(0, 4))
        ttk.Button(block_actions, text="新增内容块", command=self.add_block).pack(
            side=tk.LEFT
        )
        ttk.Button(block_actions, text="删除", command=self.remove_block).pack(
            side=tk.LEFT, padx=(6, 0)
        )
        ttk.Button(block_actions, text="上移", command=lambda: self.move_block(-1)).pack(
            side=tk.LEFT, padx=(6, 0)
        )
        ttk.Button(block_actions, text="下移", command=lambda: self.move_block(1)).pack(
            side=tk.LEFT, padx=(6, 0)
        )
        self.block_tree = ttk.Treeview(
            blocks,
            columns=("section", "title", "state", "visible"),
            show="headings",
            height=8,
            selectmode="browse",
        )
        for key, label, width in (
            ("section", "章节", 90),
            ("title", "标题", 160),
            ("state", "事实状态", 100),
            ("visible", "显示", 48),
        ):
            self.block_tree.heading(key, text=label)
            self.block_tree.column(key, width=width, stretch=key == "title")
        self.block_tree.pack(fill=tk.BOTH, expand=True)
        self.block_tree.bind("<<TreeviewSelect>>", self._on_block_selected)

        editor = ttk.LabelFrame(parent, text="所选内容块编辑", padding=6)
        editor.pack(fill=tk.BOTH, expand=True)
        ttk.Label(editor, text="章节").grid(row=0, column=0, sticky="w")
        ttk.Combobox(
            editor,
            textvariable=self.block_section_variable,
            values=list(SECTION_LABELS.values()),
            state="readonly",
            width=14,
        ).grid(row=0, column=1, sticky="ew", padx=(6, 10))
        ttk.Label(editor, text="标题").grid(row=0, column=2, sticky="w")
        ttk.Entry(editor, textvariable=self.block_title_variable).grid(
            row=0, column=3, sticky="ew", padx=(6, 0)
        )
        ttk.Label(editor, text="事实状态").grid(row=1, column=0, sticky="w", pady=(5, 0))
        ttk.Label(editor, textvariable=self.block_fact_state_variable).grid(
            row=1, column=1, sticky="w", padx=(6, 10), pady=(5, 0)
        )
        ttk.Checkbutton(
            editor,
            text="在简历中显示",
            variable=self.block_visible_variable,
        ).grid(row=1, column=3, sticky="e", pady=(5, 0))
        ttk.Label(editor, text="正文").grid(row=2, column=0, sticky="nw", pady=(5, 0))
        self.block_text = ScrolledText(editor, height=6, wrap=tk.WORD)
        self.block_text.grid(
            row=2, column=1, columnspan=3, sticky="nsew", padx=(6, 0), pady=(5, 0)
        )
        ttk.Label(editor, text="事实引用").grid(row=3, column=0, sticky="nw", pady=(5, 0))
        self.fact_refs_text = ScrolledText(editor, height=3, wrap=tk.WORD)
        self.fact_refs_text.grid(
            row=3, column=1, columnspan=3, sticky="nsew", padx=(6, 0), pady=(5, 0)
        )
        ttk.Label(
            editor,
            text="每行一个，如 profile:skills 或 claim:声明ID；JD引用不能作为候选人事实。",
            foreground="#666666",
        ).grid(row=4, column=1, columnspan=3, sticky="w", padx=(6, 0))
        editor_actions = ttk.Frame(editor)
        editor_actions.grid(row=5, column=0, columnspan=4, sticky="ew", pady=(7, 0))
        ttk.Button(editor_actions, text="应用到工作区", command=self.apply_current_block).pack(
            side=tk.LEFT
        )
        ttk.Checkbutton(
            editor_actions,
            text="我已核对：本次改写未新增或改变事实",
            variable=self.confirm_fact_preserving_variable,
        ).pack(side=tk.LEFT, padx=(10, 0))
        ttk.Button(editor_actions, text="保存为新修订", command=self.save_revision).pack(
            side=tk.RIGHT
        )
        editor.columnconfigure(1, weight=1)
        editor.columnconfigure(3, weight=2)
        editor.rowconfigure(2, weight=2)
        editor.rowconfigure(3, weight=1)

    def _build_inspection(self, parent: ttk.Frame) -> None:
        actions = ttk.LabelFrame(parent, text="核对、批准与导出", padding=6)
        actions.pack(fill=tk.X, pady=(0, 6))
        ttk.Button(actions, text="事实完整性检查", command=self.run_integrity_audit).grid(
            row=0, column=0, sticky="ew"
        )
        ttk.Button(actions, text="ATS与岗位覆盖检查", command=self.run_ats_audit).grid(
            row=0, column=1, sticky="ew", padx=(6, 0)
        )
        ttk.Button(actions, text="人工批准当前版本", command=self.approve_revision).grid(
            row=0, column=2, sticky="ew", padx=(6, 0)
        )
        ttk.Label(actions, text="对比").grid(row=1, column=0, sticky="w", pady=(7, 0))
        self.diff_from_combo = ttk.Combobox(
            actions,
            textvariable=self.diff_from_variable,
            state="readonly",
            width=18,
        )
        self.diff_from_combo.grid(row=2, column=0, sticky="ew")
        self.diff_to_combo = ttk.Combobox(
            actions,
            textvariable=self.diff_to_variable,
            state="readonly",
            width=18,
        )
        self.diff_to_combo.grid(row=2, column=1, sticky="ew", padx=(6, 0))
        ttk.Button(actions, text="查看版本差异", command=self.compare_revisions).grid(
            row=2, column=2, sticky="ew", padx=(6, 0)
        )
        export_options = ttk.Frame(actions)
        export_options.grid(row=3, column=0, columnspan=3, sticky="ew", pady=(7, 0))
        ttk.Checkbutton(
            export_options, text="Markdown", variable=self.export_markdown_variable
        ).pack(side=tk.LEFT)
        ttk.Checkbutton(export_options, text="Word", variable=self.export_docx_variable).pack(
            side=tk.LEFT, padx=(6, 0)
        )
        ttk.Checkbutton(export_options, text="PDF", variable=self.export_pdf_variable).pack(
            side=tk.LEFT, padx=(6, 0)
        )
        ttk.Checkbutton(
            export_options,
            text="核对预览副本",
            variable=self.review_copy_variable,
        ).pack(side=tk.LEFT, padx=(10, 0))
        ttk.Button(export_options, text="导出所选格式", command=self.export_revision).pack(
            side=tk.RIGHT
        )
        for column in range(3):
            actions.columnconfigure(column, weight=1)

        self.inspection_notebook = ttk.Notebook(parent)
        self.inspection_notebook.pack(fill=tk.BOTH, expand=True)
        preview_frame = ttk.Frame(self.inspection_notebook, padding=4)
        report_frame = ttk.Frame(self.inspection_notebook, padding=4)
        self.inspection_notebook.add(preview_frame, text="简历预览")
        self.inspection_notebook.add(report_frame, text="检查与差异")
        self.preview_text = ScrolledText(preview_frame, wrap=tk.WORD, state=tk.DISABLED)
        self.preview_text.pack(fill=tk.BOTH, expand=True)
        self.report_text = ScrolledText(report_frame, wrap=tk.WORD, state=tk.DISABLED)
        self.report_text.pack(fill=tk.BOTH, expand=True)
        self._set_text(self.preview_text, "请选择或创建简历。")
        self._set_text(self.report_text, "检查结果与版本差异会显示在这里。")

    @staticmethod
    def _set_text(widget: ScrolledText, value: str) -> None:
        widget.configure(state=tk.NORMAL)
        widget.delete("1.0", tk.END)
        widget.insert("1.0", value)
        widget.configure(state=tk.DISABLED)

    def _show_error(self, title: str, exc: Exception) -> None:
        self.status_variable.set(f"{title}失败")
        messagebox.showerror(title, str(exc), parent=self.frame.winfo_toplevel())

    def refresh_opportunities(self) -> None:
        previous_id = self._selected_opportunity_id()
        opportunities = self.repository.list_opportunities()
        self.opportunities_by_label = {
            format_opportunity_label(opportunity): opportunity
            for opportunity in opportunities
        }
        labels = list(self.opportunities_by_label)
        self.opportunity_combo.configure(values=labels)
        selected = next(
            (
                label
                for label, opportunity in self.opportunities_by_label.items()
                if opportunity.opportunity_id == previous_id
            ),
            labels[0] if labels else "",
        )
        self.opportunity_variable.set(selected)

    def refresh_all(
        self,
        *,
        select_resume_id: str = "",
        select_revision_id: str = "",
        discard_unsaved: bool = False,
    ) -> None:
        if (
            not discard_unsaved
            and self.current_revision is not None
            and self._has_unsaved_changes()
        ):
            if not messagebox.askyesno(
                "放弃未保存修改",
                "刷新会放弃当前工作区尚未保存的修改，是否继续？",
                parent=self.frame.winfo_toplevel(),
            ):
                return
        self.refresh_opportunities()
        target_resume_id = select_resume_id or (
            self.current_document.resume_id if self.current_document else ""
        )
        self.documents_by_id = {
            document.resume_id: document
            for document in self.service.repository.list_documents(self.profile_id)
        }
        self._loading_navigation = True
        try:
            self.document_tree.delete(*self.document_tree.get_children())
            for document in self.documents_by_id.values():
                self.document_tree.insert(
                    "", "end", iid=document.resume_id, values=format_document_values(document)
                )
            if target_resume_id in self.documents_by_id:
                self.document_tree.selection_set(target_resume_id)
                self.document_tree.focus(target_resume_id)
                self._load_document(target_resume_id, select_revision_id=select_revision_id)
            elif self.documents_by_id:
                first_id = next(iter(self.documents_by_id))
                self.document_tree.selection_set(first_id)
                self._load_document(first_id, select_revision_id=select_revision_id)
            else:
                self._clear_workspace()
        finally:
            self._loading_navigation = False
        self.status_variable.set("简历文档与岗位已刷新")

    def _selected_opportunity_id(self) -> str:
        opportunity = self.opportunities_by_label.get(self.opportunity_variable.get())
        return opportunity.opportunity_id if opportunity else ""

    def create_master(self) -> None:
        if not self._confirm_discard_workspace("创建/刷新事实母版"):
            return
        try:
            revision = self.service.create_master(self.profile_id)
            self.refresh_all(
                select_resume_id=revision.resume_id,
                select_revision_id=revision.revision_id,
                discard_unsaved=True,
            )
            self.status_variable.set(f"事实母版已就绪：v{revision.version}")
        except Exception as exc:
            self._show_error("创建/刷新事实母版", exc)

    def create_variant(self) -> None:
        opportunity_id = self._selected_opportunity_id()
        if not opportunity_id:
            messagebox.showwarning(
                "生成岗位版本",
                "请先选择一个岗位。",
                parent=self.frame.winfo_toplevel(),
            )
            return
        if not self._confirm_discard_workspace("生成岗位版本"):
            return
        try:
            revision = self.service.create_variant(opportunity_id)
            self.refresh_all(
                select_resume_id=revision.resume_id,
                select_revision_id=revision.revision_id,
                discard_unsaved=True,
            )
            self.status_variable.set(f"岗位版本已生成：v{revision.version}")
        except Exception as exc:
            self._show_error("生成岗位版本", exc)

    def _on_document_selected(self, _event: tk.Event[Any]) -> None:
        if self._loading_navigation:
            return
        selection = self.document_tree.selection()
        if not selection:
            return
        if self.current_revision is not None and self._has_unsaved_changes():
            if not messagebox.askyesno(
                "切换简历",
                "当前工作区有未保存修改，切换后会丢失。是否继续？",
                parent=self.frame.winfo_toplevel(),
            ):
                if self.current_document:
                    self._loading_navigation = True
                    try:
                        self.document_tree.selection_set(self.current_document.resume_id)
                    finally:
                        self._loading_navigation = False
                return
        self._load_document(selection[0])

    def _load_document(self, resume_id: str, *, select_revision_id: str = "") -> None:
        document = self.documents_by_id.get(resume_id) or self.service.repository.get_document(
            resume_id
        )
        if document is None:
            self._clear_workspace()
            return
        self.current_document = document
        revisions = self.service.repository.list_revisions(document.resume_id)
        self.revisions_by_id = {revision.revision_id: revision for revision in revisions}
        self.revision_tree.delete(*self.revision_tree.get_children())
        self.revision_ids_by_label = {}
        labels: list[str] = []
        for revision in revisions:
            self.revision_tree.insert(
                "", "end", iid=revision.revision_id, values=format_revision_values(revision)
            )
            label = (
                f"v{revision.version}｜"
                f"{REVISION_STATUS_LABELS.get(revision.status, revision.status)}"
                f"｜{revision.revision_id[-8:]}"
            )
            labels.append(label)
            self.revision_ids_by_label[label] = revision.revision_id
        self.diff_from_combo.configure(values=labels)
        self.diff_to_combo.configure(values=labels)
        target_revision_id = (
            select_revision_id
            if select_revision_id in self.revisions_by_id
            else document.head_revision_id
        )
        if target_revision_id in self.revisions_by_id:
            self.revision_tree.selection_set(target_revision_id)
            self.revision_tree.focus(target_revision_id)
            self._load_revision(target_revision_id)
        if labels:
            target_label = next(
                (
                    label
                    for label, revision_id in self.revision_ids_by_label.items()
                    if revision_id == target_revision_id
                ),
                labels[0],
            )
            self.diff_to_variable.set(target_label)
            self.diff_from_variable.set(labels[1] if len(labels) > 1 else target_label)

    def _on_revision_selected(self, _event: tk.Event[Any]) -> None:
        if self._loading_navigation:
            return
        selection = self.revision_tree.selection()
        if not selection:
            return
        target_id = selection[0]
        if self.current_revision is not None and self._has_unsaved_changes():
            if not messagebox.askyesno(
                "切换版本",
                "当前工作区有未保存修改，切换后会丢失。是否继续？",
                parent=self.frame.winfo_toplevel(),
            ):
                self._loading_navigation = True
                try:
                    self.revision_tree.selection_set(self.current_revision.revision_id)
                finally:
                    self._loading_navigation = False
                return
        self._load_revision(target_id)

    def _load_revision(self, revision_id: str) -> None:
        revision = self.revisions_by_id.get(revision_id) or self.service.repository.get_revision(
            revision_id
        )
        if revision is None:
            return
        self.current_revision = revision
        self.working_blocks = list(revision.content.blocks)
        self.target_job_variable.set(revision.content.target_job_title)
        self.target_company_variable.set(revision.content.target_company)
        self.confirm_fact_preserving_variable.set(False)
        self.document_state_variable.set(
            f"{self.current_document.title if self.current_document else revision.resume_id}｜"
            f"v{revision.version}｜{REVISION_STATUS_LABELS.get(revision.status, revision.status)}"
        )
        self._refresh_block_tree()
        self._render_workspace_preview()
        self._set_text(self.report_text, "请选择事实检查、ATS检查或版本对比。")
        self.review_copy_variable.set(revision.status != "approved")
        self.status_variable.set(f"已载入简历修订 v{revision.version}")

    def _clear_workspace(self) -> None:
        self.current_document = None
        self.current_revision = None
        self.working_blocks = []
        self.revisions_by_id = {}
        self.selected_block_id = ""
        self.revision_tree.delete(*self.revision_tree.get_children())
        self.block_tree.delete(*self.block_tree.get_children())
        self.document_state_variable.set("请选择或创建简历")
        self.target_job_variable.set("")
        self.target_company_variable.set("")
        self._clear_block_editor()
        self._set_text(self.preview_text, "请选择或创建简历。")

    def _refresh_block_tree(self, *, select_block_id: str = "") -> None:
        target = select_block_id or self.selected_block_id
        self._loading_block = True
        try:
            self.block_tree.delete(*self.block_tree.get_children())
            for block in self.working_blocks:
                self.block_tree.insert(
                    "",
                    "end",
                    iid=block.block_id,
                    values=(
                        SECTION_LABELS.get(block.section_kind, block.section_kind),
                        block.title or "（无标题）",
                        FACT_STATE_LABELS.get(block.fact_state, block.fact_state),
                        "是" if block.visible else "否",
                    ),
                )
            if target and any(block.block_id == target for block in self.working_blocks):
                self.block_tree.selection_set(target)
                self.block_tree.focus(target)
                self._load_block_editor(target)
            elif self.working_blocks:
                first_id = self.working_blocks[0].block_id
                self.block_tree.selection_set(first_id)
                self._load_block_editor(first_id)
            else:
                self._clear_block_editor()
        finally:
            self._loading_block = False

    def _on_block_selected(self, _event: tk.Event[Any]) -> None:
        if self._loading_block:
            return
        selection = self.block_tree.selection()
        if not selection:
            return
        new_block_id = selection[0]
        if self.selected_block_id and self.selected_block_id != new_block_id:
            try:
                if self._editor_dirty():
                    self._apply_current_block(
                        show_status=False,
                        select_block_id=new_block_id,
                    )
                    return
            except Exception as exc:
                self.block_tree.selection_set(self.selected_block_id)
                self._show_error("应用内容块修改", exc)
                return
        self._load_block_editor(new_block_id)

    def _block_by_id(self, block_id: str) -> ResumeBlock | None:
        return next((block for block in self.working_blocks if block.block_id == block_id), None)

    def _load_block_editor(self, block_id: str) -> None:
        block = self._block_by_id(block_id)
        if block is None:
            self._clear_block_editor()
            return
        self.selected_block_id = block.block_id
        self.block_section_variable.set(
            SECTION_LABELS.get(block.section_kind, SECTION_LABELS["other"])
        )
        self.block_title_variable.set(block.title)
        self.block_visible_variable.set(block.visible)
        self.block_fact_state_variable.set(
            FACT_STATE_LABELS.get(block.fact_state, block.fact_state)
        )
        self.block_text.delete("1.0", tk.END)
        self.block_text.insert("1.0", block.text)
        self.fact_refs_text.delete("1.0", tk.END)
        self.fact_refs_text.insert("1.0", "\n".join(block.fact_refs))

    def _clear_block_editor(self) -> None:
        self.selected_block_id = ""
        self.block_section_variable.set(SECTION_LABELS["other"])
        self.block_title_variable.set("")
        self.block_visible_variable.set(True)
        self.block_fact_state_variable.set("—")
        self.block_text.delete("1.0", tk.END)
        self.fact_refs_text.delete("1.0", tk.END)

    def _editor_block(self) -> ResumeBlock:
        source = self._block_by_id(self.selected_block_id)
        if source is None:
            raise ValueError("请先选择一个内容块")
        return build_edited_block(
            source,
            section=self.block_section_variable.get(),
            title=self.block_title_variable.get(),
            text=self.block_text.get("1.0", "end-1c"),
            fact_references=self.fact_refs_text.get("1.0", "end-1c"),
            visible=self.block_visible_variable.get(),
        )

    def _editor_dirty(self) -> bool:
        source = self._block_by_id(self.selected_block_id)
        if source is None:
            return False
        try:
            return self._editor_block() != source
        except ValueError:
            return True

    def apply_current_block(self) -> None:
        try:
            self._apply_current_block(show_status=True)
        except Exception as exc:
            self._show_error("应用内容块修改", exc)

    def _apply_current_block(
        self,
        *,
        show_status: bool,
        select_block_id: str = "",
    ) -> None:
        edited = self._editor_block()
        index = next(
            index
            for index, block in enumerate(self.working_blocks)
            if block.block_id == edited.block_id
        )
        self.working_blocks[index] = edited
        self._refresh_block_tree(select_block_id=select_block_id or edited.block_id)
        self._render_workspace_preview()
        if show_status:
            self.status_variable.set("修改已应用到工作区，尚未保存为新修订")

    def add_block(self) -> None:
        if self.current_revision is None:
            return
        block = ResumeBlock(
            block_id=f"manual_{uuid4().hex[:16]}",
            section_kind="other",
            title="新增内容",
            text="请填写内容",
            fact_refs=[],
            fact_state="fact_review_required",
        )
        self.working_blocks.append(block)
        self._refresh_block_tree(select_block_id=block.block_id)
        self._render_workspace_preview()
        self.status_variable.set("已新增工作区内容块；需绑定事实并保存、核对")

    def remove_block(self) -> None:
        if not self.selected_block_id:
            return
        if len(self.working_blocks) <= 1:
            messagebox.showwarning(
                "删除内容块",
                "简历至少需要保留一个内容块。",
                parent=self.frame.winfo_toplevel(),
            )
            return
        if not messagebox.askyesno(
            "删除内容块",
            "只会从当前工作区移除，旧修订仍会保留。是否继续？",
            parent=self.frame.winfo_toplevel(),
        ):
            return
        self.working_blocks = [
            block for block in self.working_blocks if block.block_id != self.selected_block_id
        ]
        self.selected_block_id = ""
        self._refresh_block_tree()
        self._render_workspace_preview()

    def move_block(self, offset: int) -> None:
        if not self.selected_block_id:
            return
        index = next(
            (
                index
                for index, block in enumerate(self.working_blocks)
                if block.block_id == self.selected_block_id
            ),
            -1,
        )
        target = index + offset
        if index < 0 or target < 0 or target >= len(self.working_blocks):
            return
        self.working_blocks[index], self.working_blocks[target] = (
            self.working_blocks[target],
            self.working_blocks[index],
        )
        self._refresh_block_tree(select_block_id=self.selected_block_id)
        self._render_workspace_preview()

    def _workspace_content(self) -> ResumeContent:
        if self.current_revision is None:
            raise ValueError("请先选择简历修订")
        return build_resume_content(
            self.current_revision.content,
            self.working_blocks,
            target_job_title=self.target_job_variable.get(),
            target_company=self.target_company_variable.get(),
        )

    def _has_unsaved_changes(self) -> bool:
        if self.current_revision is None:
            return False
        if self._editor_dirty():
            return True
        try:
            return resume_content_hash(self._workspace_content()) != self.current_revision.content_hash
        except ValueError:
            return True

    def _render_workspace_preview(self) -> None:
        if self.current_revision is None:
            return
        try:
            content = self._workspace_content()
            preview = render_resume_markdown(content, review_copy=True)
        except Exception as exc:
            preview = f"工作区暂时无法预览：{exc}"
        self._set_text(self.preview_text, preview)

    def save_revision(self) -> None:
        if self.current_revision is None:
            return
        try:
            if self._editor_dirty():
                self._apply_current_block(show_status=False)
            content = self._workspace_content()
            if resume_content_hash(content) == self.current_revision.content_hash:
                self.status_variable.set("内容没有变化，未创建重复修订")
                return
            saved = self.service.save_revision(
                self.current_revision.resume_id,
                content,
                expected_head_revision_id=self.current_revision.revision_id,
                created_by="user",
                confirm_fact_preserving=self.confirm_fact_preserving_variable.get(),
            )
            self.refresh_all(
                select_resume_id=saved.resume_id,
                select_revision_id=saved.revision_id,
                discard_unsaved=True,
            )
            self.status_variable.set(f"已保存新修订 v{saved.version}，尚未自动批准")
        except Exception as exc:
            self._show_error("保存简历修订", exc)

    def create_ai_proposal(self) -> None:
        if self.current_revision is None or self.ai_proposal_service is None:
            return
        if self._ai_proposal_running:
            self.status_variable.set("AI优化提案正在生成，请稍候")
            return
        if not self._confirm_discard_workspace("AI优化提案"):
            return
        focus = simpledialog.askstring(
            "AI优化提案",
            (
                "可填写本次优化重点，例如“突出Agent工程化与可靠性”；"
                "不填写则由模型根据岗位要求判断。"
            ),
            parent=self.frame.winfo_toplevel(),
        )
        if focus is None:
            return
        if not messagebox.askyesno(
            "确认调用当前模型",
            (
                "系统会把已确认的候选人事实、当前简历正文、岗位JD、结构化要求"
                "和公司研究摘要发送给当前配置的模型。姓名、邮箱、电话、当前城市、"
                "GitHub和作品集地址不会发送；模型只能生成待人工核对的新修订。是否继续？"
            ),
            parent=self.frame.winfo_toplevel(),
        ):
            return

        revision_id = self.current_revision.revision_id
        self._ai_proposal_running = True
        self.ai_proposal_button.configure(state=tk.DISABLED)
        self.status_variable.set("AI正在生成结构化简历优化提案……")

        def run() -> None:
            try:
                proposal = self.ai_proposal_service.propose(
                    revision_id,
                    focus=focus,
                )
            except Exception as exc:
                self._ai_proposal_results.put((None, exc))
                return
            self._ai_proposal_results.put((proposal, None))

        threading.Thread(
            target=run,
            name="resume_ai_proposal",
            daemon=True,
        ).start()
        self.frame.after(80, self._poll_ai_proposal)

    def _poll_ai_proposal(self) -> None:
        try:
            proposal, error = self._ai_proposal_results.get_nowait()
        except Empty:
            if self._ai_proposal_running:
                self.frame.after(80, self._poll_ai_proposal)
            return
        if error is not None:
            self._finish_ai_proposal_error(error)
        elif proposal is not None:
            self._finish_ai_proposal(proposal)

    def _finish_ai_proposal(self, proposal: ResumeAiProposal) -> None:
        self._ai_proposal_running = False
        if self.ai_proposal_service is not None:
            self.ai_proposal_button.configure(state=tk.NORMAL)
        self.refresh_all(
            select_resume_id=proposal.revision.resume_id,
            select_revision_id=proposal.revision.revision_id,
            discard_unsaved=True,
        )
        self._set_text(self.report_text, format_ai_proposal_report(proposal))
        self.inspection_notebook.select(1)
        self.status_variable.set(
            f"AI优化提案已生成：v{proposal.revision.version}，等待人工事实核对"
        )

    def _finish_ai_proposal_error(self, error: Exception) -> None:
        self._ai_proposal_running = False
        if self.ai_proposal_service is not None:
            self.ai_proposal_button.configure(state=tk.NORMAL)
        self._show_error("AI优化提案", error)

    def run_integrity_audit(self) -> None:
        if self.current_revision is None:
            return
        try:
            report = self.service.integrity_report(self.current_revision)
            self._set_text(
                self.report_text,
                format_audit_report(report, title="事实完整性检查"),
            )
            self.inspection_notebook.select(1)
            self.status_variable.set("事实完整性检查完成（针对已保存修订）")
        except Exception as exc:
            self._show_error("事实完整性检查", exc)

    def run_ats_audit(self) -> None:
        if self.current_revision is None:
            return
        try:
            report = self.service.ats_audit(self.current_revision.revision_id)
            self._set_text(
                self.report_text,
                format_audit_report(report, title="ATS与岗位覆盖检查"),
            )
            self.inspection_notebook.select(1)
            self.status_variable.set("ATS与岗位覆盖检查完成（针对已保存修订）")
        except Exception as exc:
            self._show_error("ATS与岗位覆盖检查", exc)

    def compare_revisions(self) -> None:
        from_id = self.revision_ids_by_label.get(self.diff_from_variable.get(), "")
        to_id = self.revision_ids_by_label.get(self.diff_to_variable.get(), "")
        if not from_id or not to_id:
            return
        try:
            difference = self.service.diff(from_id, to_id)
            self._set_text(self.report_text, format_revision_diff(difference))
            self.inspection_notebook.select(1)
            self.status_variable.set("版本差异已生成")
        except Exception as exc:
            self._show_error("比较简历版本", exc)

    def approve_revision(self) -> None:
        if self.current_revision is None:
            return
        if self.current_revision.status == "approved":
            messagebox.showinfo(
                "批准简历",
                "当前修订已经批准，无需重复批准。",
                parent=self.frame.winfo_toplevel(),
            )
            return
        if self._has_unsaved_changes():
            messagebox.showwarning(
                "批准简历",
                "当前工作区有未保存修改。请先保存新修订并完成事实核对。",
                parent=self.frame.winfo_toplevel(),
            )
            return
        confirmation = simpledialog.askstring(
            "人工批准简历",
            (
                "批准后，该不可变版本可导出为正式简历。\n"
                f"请输入完整确认短语：{RESUME_APPROVAL_CONFIRMATION}"
            ),
            parent=self.frame.winfo_toplevel(),
        )
        if confirmation is None:
            return
        try:
            approved = self.service.approve(
                self.current_revision.revision_id,
                confirmation=confirmation,
            )
            self.refresh_all(
                select_resume_id=approved.resume_id,
                select_revision_id=approved.revision_id,
                discard_unsaved=True,
            )
            self.status_variable.set(f"简历已由用户批准：v{approved.version}")
        except Exception as exc:
            self._show_error("批准简历", exc)

    def export_revision(self) -> None:
        if self.current_revision is None:
            return
        if self._has_unsaved_changes():
            messagebox.showwarning(
                "导出简历",
                "当前工作区有未保存修改。请先保存，避免导出内容与界面不一致。",
                parent=self.frame.winfo_toplevel(),
            )
            return
        formats = selected_export_formats(
            markdown=self.export_markdown_variable.get(),
            docx=self.export_docx_variable.get(),
            pdf=self.export_pdf_variable.get(),
        )
        if not formats:
            messagebox.showwarning(
                "导出简历",
                "请至少选择一种导出格式。",
                parent=self.frame.winfo_toplevel(),
            )
            return
        review_copy = self.review_copy_variable.get()
        if self.current_revision.status != "approved" and not review_copy:
            messagebox.showwarning(
                "导出简历",
                "未批准版本只能导出带醒目标识的“核对预览副本”。",
                parent=self.frame.winfo_toplevel(),
            )
            return
        try:
            result = self.export_service.export_revision(
                self.current_revision,
                formats=formats,
                review_copy=review_copy,
            )
        except FileExistsError as exc:
            if not messagebox.askyesno(
                "覆盖已有导出",
                f"{exc}\n\n是否由你确认覆盖这些本地文件？",
                parent=self.frame.winfo_toplevel(),
            ):
                return
            try:
                result = self.export_service.export_revision(
                    self.current_revision,
                    formats=formats,
                    review_copy=review_copy,
                    overwrite=True,
                )
            except Exception as inner_exc:
                self._show_error("导出简历", inner_exc)
                return
        except Exception as exc:
            self._show_error("导出简历", exc)
            return
        paths = [
            str(payload.get("path", ""))
            for payload in result.get("files", {}).values()
            if isinstance(payload, dict)
        ]
        self._set_text(
            self.report_text,
            "简历导出完成\n============\n" + "\n".join(f"- {path}" for path in paths),
        )
        self.inspection_notebook.select(1)
        self.status_variable.set("简历已导出到项目 outputs/resumes")

    def _confirm_discard_workspace(self, action: str) -> bool:
        if self.current_revision is None or not self._has_unsaved_changes():
            return True
        return bool(
            messagebox.askyesno(
                action,
                "当前工作区有未保存修改。继续会放弃这些修改，是否继续？",
                parent=self.frame.winfo_toplevel(),
            )
        )
