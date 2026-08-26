from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
import json
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk
from tkinter.scrolledtext import ScrolledText
from typing import Callable
from uuid import uuid4

import pyperclip

from .application_draft import APPROVAL_CONFIRMATION, ApplicationDraftService
from .browser_job_tab import BrowserJobTab
from .candidate_evidence import CandidateEvidenceService
from .candidate_automation_store import CandidateAutomationStore
from .candidate_automation_status_reader import CandidateAutomationStatusReader
from .candidate_automation_readiness import CandidateAutomationReadinessService
from .candidate_automation_analytics import CandidateAutomationAnalyticsService
from .candidate_automation_orchestrator import CandidateAutomationConfig
from .candidate_external_action_ledger import CandidateExternalActionLedgerService
from .career_read_only_reader import CareerDatabaseReadOnlyReader
from .candidate_communication_tab import CandidateCommunicationTab
from .candidate_dashboard import CandidateDashboardSnapshotService
from .candidate_dashboard_tab import CandidateDashboardTab
from .candidate_evidence_tab import CandidateEvidenceTab
from .candidate_light_theme import (
    CandidateLightPalette,
    configure_candidate_light_theme,
)
from .candidate_platform_center_tab import CandidatePlatformCenterTab
from .candidate_platform_capability_repository import (
    CandidatePlatformCapabilityRepository,
)
from .candidate_requirement_intelligence_tab import (
    CandidateRequirementIntelligenceTab,
)
from .document_analysis_orchestrator import DocumentAnalysisOrchestrator
from .document_workspace_tab import DocumentWorkspaceTab
from .career_ai import CareerAiService
from .career_analysis import analyze_opportunity, format_assessment
from .career_conversation_context import CareerConversationContextBuilder
from .career_data_quality import (
    CareerDataQualityService,
    format_data_quality_dashboard,
)
from .career_models import (
    ApplicationStatus,
    CandidateProfile,
    CareerScoringSettings,
    JobOpportunity,
    candidate_preferences_fingerprint,
    candidate_profile_fingerprint,
)
from .career_store import CareerRepository
from .career_strategy import STRATEGY_LABELS, STRATEGY_MODE_BY_LABEL, recommend_strategy
from .config import ApiKeyStore, ConfigRepository
from .engagement_profiles import (
    ContactProfile,
    EngagementProfiles,
    EngagementProfilesRepository,
)
from .profile_document_import import build_profile_document_draft
from .job_requirement_ledger import JobRequirementLedgerService
from .job_decision_dossier_tab import JobDecisionDossierTab
from .interview_lab_tab import InterviewLabTab
from .learning_plan_tab import LearningPlanTab
from .offer_decision import OfferDecisionRepository
from .offer_decision_tab import OfferDecisionTab
from .platform_application_preview import PlatformApplicationPreviewService
from .resume_studio_tab import ResumeStudioTab
from .assessment_freshness import assessment_freshness


STATUS_LABELS = {
    ApplicationStatus.DISCOVERED: "待调研",
    ApplicationStatus.RESEARCHING: "调研中",
    ApplicationStatus.READY: "准备投递",
    ApplicationStatus.APPLIED: "已投递",
    ApplicationStatus.HR_CHAT: "HR沟通中",
    ApplicationStatus.WRITTEN_TEST: "笔试中",
    ApplicationStatus.INTERVIEW: "面试中",
    ApplicationStatus.OFFER: "已获Offer",
    ApplicationStatus.REJECTED: "未通过",
    ApplicationStatus.ARCHIVED: "已归档",
}


def _split_values(text: str) -> list[str]:
    return [
        value.strip()
        for value in text.replace("，", ",").replace("\n", ",").split(",")
        if value.strip()
    ]


class CareerTab:
    def __init__(
        self,
        parent: ttk.Notebook,
        config_repository: ConfigRepository,
        api_key_store: ApiKeyStore,
        repository: CareerRepository | None = None,
        engagement_repository: EngagementProfilesRepository | None = None,
        on_engagement_changed: Callable[[EngagementProfiles], None] | None = None,
    ) -> None:
        configure_candidate_light_theme(parent.winfo_toplevel())
        self.frame = ttk.Frame(
            parent,
            style="Candidate.Root.TFrame",
            padding=12,
        )
        self.config_repository = config_repository
        self.api_key_store = api_key_store
        self.repository = repository or CareerRepository()
        self.engagement_repository = engagement_repository
        self.on_engagement_changed = on_engagement_changed
        self.ai_service = CareerAiService(config_repository, api_key_store)
        self.application_draft_service = ApplicationDraftService(self.repository)
        self.platform_application_preview_service = PlatformApplicationPreviewService(
            self.repository
        )
        self.candidate_automation_store = CandidateAutomationStore(
            self.repository.path.with_name("candidate_automation.sqlite3")
        )
        self.candidate_evidence_service = CandidateEvidenceService(self.repository)
        self.requirement_ledger_service = JobRequirementLedgerService(self.repository)
        self.data_quality_service = CareerDataQualityService(self.repository)
        self.profile = self.repository.load_profile()
        self.scoring_settings = self.repository.load_scoring_settings()
        self.selected_opportunity_id = ""
        self.current_assessment_text = ""
        self.status_variable = tk.StringVar(value="求职中心已就绪")
        self._build()
        self._load_profile()
        self._refresh_opportunities()
        self._refresh_data_quality_dashboard(show_status=False)
        self.frame.after(5_000, self._poll_candidate_automation_status)

    def _build(self) -> None:
        header = ttk.Frame(
            self.frame,
            style="Candidate.Root.TFrame",
        )
        header.pack(fill=tk.X, pady=(0, 12))
        header_copy = ttk.Frame(
            header,
            style="Candidate.Root.TFrame",
        )
        header_copy.pack(side=tk.LEFT)
        ttk.Label(
            header_copy,
            text="求职成长工作台",
            style="Candidate.PageTitle.TLabel",
        ).pack(anchor="w")
        ttk.Label(
            header_copy,
            text=(
                "围绕岗位发现、企业研究、材料、HR沟通、面试与Offer，"
                "只推进有证据支持的下一步。"
            ),
            style="Candidate.PageSubtitle.TLabel",
        ).pack(anchor="w", pady=(3, 0))
        ttk.Label(
            header,
            textvariable=self.status_variable,
            style="Candidate.Status.TLabel",
        ).pack(side=tk.RIGHT, padx=(18, 0))

        workspace = ttk.Frame(
            self.frame,
            style="Candidate.Root.TFrame",
        )
        workspace.pack(fill=tk.BOTH, expand=True)
        self.navigation_panel = tk.Frame(
            workspace,
            bg=CandidateLightPalette.SURFACE,
            width=174,
            highlightbackground=CandidateLightPalette.LINE,
            highlightthickness=1,
            bd=0,
        )
        self.navigation_panel.pack(
            side=tk.LEFT,
            fill=tk.Y,
            padx=(0, 12),
        )
        self.navigation_panel.pack_propagate(False)
        self.notebook = ttk.Notebook(
            workspace,
            style="CandidateWorkspace.TNotebook",
        )
        self.notebook.pack(side=tk.RIGHT, fill=tk.BOTH, expand=True)
        self.dashboard_tab = CandidateDashboardTab(
            self.notebook,
            CandidateDashboardSnapshotService(
                self.repository,
                self.candidate_automation_store,
            ),
            on_navigate=self._navigate_from_dashboard,
        )
        self.notebook.add(self.dashboard_tab.frame, text="今日工作台")
        self.profile_page = ttk.Frame(
            self.notebook,
            style="Candidate.Root.TFrame",
            padding=8,
        )
        self.opportunity_page = ttk.Frame(
            self.notebook,
            style="Candidate.Root.TFrame",
            padding=8,
        )
        self.pipeline_page = ttk.Frame(
            self.notebook,
            style="Candidate.Root.TFrame",
            padding=8,
        )
        self.data_quality_page = ttk.Frame(
            self.notebook,
            style="Candidate.Root.TFrame",
            padding=8,
        )
        self.scoring_page = ttk.Frame(
            self.notebook,
            style="Candidate.Root.TFrame",
            padding=8,
        )
        self.notebook.add(self.profile_page, text="我的职业档案")
        self.candidate_evidence_tab = CandidateEvidenceTab(
            self.notebook,
            self.repository,
            on_evidence_changed=self._candidate_evidence_changed,
        )
        self.notebook.add(self.candidate_evidence_tab.frame, text="能力证据中心")
        self.document_workspace_tab = DocumentWorkspaceTab(
            self.notebook,
            self.repository,
            model_service=self.ai_service,
            on_analyze_document=DocumentAnalysisOrchestrator(
                self.repository,
                self.ai_service,
            ).analyze,
            on_analysis_complete=self._document_analysis_completed,
        )
        self.notebook.add(self.document_workspace_tab.frame, text="资料与Codex")
        self.notebook.add(self.opportunity_page, text="岗位与公司分析")
        self.notebook.add(self.pipeline_page, text="投递看板")
        self.notebook.add(self.data_quality_page, text="数据质量看板")
        self.notebook.add(self.scoring_page, text="偏好与评分参数")
        self.resume_studio_tab = ResumeStudioTab(
            self.notebook,
            self.repository,
            model_service=self.ai_service,
        )
        self.notebook.add(self.resume_studio_tab.frame, text="简历工作室")
        self.interview_lab_tab = InterviewLabTab(
            self.notebook,
            self.repository,
            self.ai_service,
        )
        self.notebook.add(self.interview_lab_tab.frame, text="面试实验室")
        self.learning_workspace_page = ttk.Frame(
            self.notebook,
            style="Candidate.Root.TFrame",
            padding=4,
        )
        self.learning_workspace_notebook = ttk.Notebook(
            self.learning_workspace_page,
        )
        self.learning_workspace_notebook.pack(fill=tk.BOTH, expand=True)
        self.requirement_intelligence_tab = (
            CandidateRequirementIntelligenceTab(
                self.learning_workspace_notebook,
                self.requirement_ledger_service,
            )
        )
        self.learning_plan_tab = LearningPlanTab(
            self.learning_workspace_notebook,
            self.repository,
        )
        self.learning_workspace_notebook.add(
            self.requirement_intelligence_tab.frame,
            text="企业高频要求",
        )
        self.learning_workspace_notebook.add(
            self.learning_plan_tab.frame,
            text="个人学习计划",
        )
        self.notebook.add(
            self.learning_workspace_page,
            text="要求情报与学习",
        )
        self.offer_decision_tab = OfferDecisionTab(
            self.notebook,
            OfferDecisionRepository(self.repository),
        )
        self.notebook.add(self.offer_decision_tab.frame, text="Offer决策台")
        self._build_profile_page()
        self._build_opportunity_page()
        self._build_pipeline_page()
        self._build_data_quality_page()
        self._build_scoring_page()
        self.platform_workspace_page = ttk.Frame(
            self.notebook,
            style="Candidate.Root.TFrame",
            padding=4,
        )
        self.platform_workspace_notebook = ttk.Notebook(
            self.platform_workspace_page,
        )
        self.platform_workspace_notebook.pack(fill=tk.BOTH, expand=True)
        self.platform_center_tab = CandidatePlatformCenterTab(
            self.platform_workspace_notebook,
            on_open_collector=self._open_platform_collector,
            capability_repository=CandidatePlatformCapabilityRepository(
                self.repository.path
            ),
        )
        self.browser_job_tab = BrowserJobTab(
            self.platform_workspace_notebook,
            self.repository,
            self._refresh_opportunities,
        )
        self.platform_workspace_notebook.add(
            self.platform_center_tab.frame,
            text="平台连接器",
        )
        self.platform_workspace_notebook.add(
            self.browser_job_tab.frame,
            text="岗位采集",
        )
        self.notebook.add(
            self.platform_workspace_page,
            text="平台与岗位采集",
        )
        self._build_candidate_navigation()

    def _build_candidate_navigation(self) -> None:
        palette = CandidateLightPalette
        tk.Label(
            self.navigation_panel,
            text="工作区导航",
            bg=palette.SURFACE,
            fg=palette.INK,
            font=("Microsoft YaHei UI", 10, "bold"),
            anchor="w",
        ).pack(fill=tk.X, padx=13, pady=(10, 2))
        tk.Label(
            self.navigation_panel,
            text="按求职流程组织功能",
            bg=palette.SURFACE,
            fg=palette.SUBTLE,
            font=("Microsoft YaHei UI", 7),
            anchor="w",
        ).pack(fill=tk.X, padx=13, pady=(0, 4))
        groups = (
            (
                "概览",
                (("今日工作台", self.dashboard_tab.frame),),
            ),
            (
                "求职资产",
                (
                    ("职业档案", self.profile_page),
                    ("能力证据", self.candidate_evidence_tab.frame),
                    ("资料中心", self.document_workspace_tab.frame),
                    ("简历工作室", self.resume_studio_tab.frame),
                ),
            ),
            (
                "岗位推进",
                (
                    ("岗位与公司", self.opportunity_page),
                    ("投递与沟通", self.pipeline_page),
                    ("平台与采集", self.platform_workspace_page),
                ),
            ),
            (
                "准备与决策",
                (
                    ("数据质量", self.data_quality_page),
                    ("评分偏好", self.scoring_page),
                    ("面试实验室", self.interview_lab_tab.frame),
                    ("要求与学习", self.learning_workspace_page),
                    ("Offer 决策", self.offer_decision_tab.frame),
                ),
            ),
        )
        self.navigation_buttons: dict[str, tk.Button] = {}
        for group_name, items in groups:
            tk.Label(
                self.navigation_panel,
                text=group_name,
                bg=palette.SURFACE,
                fg=palette.SUBTLE,
                font=("Microsoft YaHei UI", 7, "bold"),
                anchor="w",
            ).pack(fill=tk.X, padx=13, pady=(4, 1))
            for label, page in items:
                page_id = str(page)
                button = tk.Button(
                    self.navigation_panel,
                    text=label,
                    bg=palette.SURFACE,
                    fg=palette.MUTED,
                    activebackground=palette.ACCENT_SOFT,
                    activeforeground=palette.ACCENT,
                    relief=tk.FLAT,
                    bd=0,
                    highlightthickness=0,
                    anchor="w",
                    padx=11,
                    pady=2,
                    cursor="hand2",
                    font=("Microsoft YaHei UI", 8),
                    command=lambda target=page: self.notebook.select(target),
                )
                button.pack(fill=tk.X, padx=7, pady=1)
                self.navigation_buttons[page_id] = button
        self.notebook.bind(
            "<<NotebookTabChanged>>",
            self._sync_candidate_navigation,
            add="+",
        )
        self._sync_candidate_navigation()

    def _sync_candidate_navigation(
        self,
        _event: tk.Event | None = None,
    ) -> None:
        selected = self.notebook.select()
        for page_id, button in self.navigation_buttons.items():
            if page_id == selected:
                button.configure(
                    bg=CandidateLightPalette.ACCENT_SOFT,
                    fg=CandidateLightPalette.ACCENT,
                    font=("Microsoft YaHei UI", 8, "bold"),
                )
            else:
                button.configure(
                    bg=CandidateLightPalette.SURFACE,
                    fg=CandidateLightPalette.MUTED,
                    font=("Microsoft YaHei UI", 8),
                )

    def _navigate_from_dashboard(self, target: str) -> None:
        targets = {
            "profile": self.profile_page,
            "opportunities": self.opportunity_page,
            "pipeline": self.pipeline_page,
            "communication": self.pipeline_page,
            "interview": self.interview_lab_tab.frame,
            "learning": self.learning_workspace_page,
            "resume": self.resume_studio_tab.frame,
            "browser": self.platform_workspace_page,
            "platforms": self.platform_workspace_page,
        }
        page = targets.get(target)
        if page is None:
            return
        self.notebook.select(page)
        if target == "communication":
            self.pipeline_notebook.select(self.communication_tab.frame)
            self.communication_tab.refresh()
        elif target == "pipeline":
            self.pipeline_notebook.select(self.pipeline_board_page)
        elif target == "learning":
            self.learning_workspace_notebook.select(
                self.requirement_intelligence_tab.frame
            )
            self.requirement_intelligence_tab.refresh()
        elif target == "browser":
            self.platform_workspace_notebook.select(
                self.browser_job_tab.frame
            )
        elif target == "platforms":
            self.platform_workspace_notebook.select(
                self.platform_center_tab.frame
            )

    def _open_platform_collector(self) -> None:
        self.notebook.select(self.platform_workspace_page)
        self.platform_workspace_notebook.select(self.browser_job_tab.frame)

    def _open_communication_opportunity(self, opportunity_id: str) -> None:
        if self.repository.get_opportunity(opportunity_id) is None:
            return
        self._load_opportunity(opportunity_id)
        if self.opportunity_tree.exists(opportunity_id):
            self.opportunity_tree.selection_set(opportunity_id)
            self.opportunity_tree.focus(opportunity_id)
            self.opportunity_tree.see(opportunity_id)
        self.notebook.select(self.opportunity_page)

    def _analysis_candidate_evidence(self) -> dict[str, object]:
        return self.candidate_evidence_service.confirmed_snapshot(purpose="analysis")

    def _assessment_needs_refresh(
        self,
        assessment: object | None,
        opportunity: JobOpportunity,
        candidate_evidence: dict[str, object],
    ) -> bool:
        _ = (assessment, candidate_evidence)
        return not assessment_freshness(
            self.repository,
            opportunity.opportunity_id,
        )["current"]

    def _candidate_evidence_changed(self) -> None:
        try:
            revision = self.resume_studio_tab.service.create_master("primary")
            self.resume_studio_tab.refresh_all(
                select_resume_id=revision.resume_id,
                select_revision_id=revision.revision_id,
            )
            master_status = f"；简历事实母版已刷新为v{revision.version}草稿"
        except Exception as exc:
            master_status = f"；事实母版待手动刷新（{exc}）"
        self.status_variable.set(
            "候选人证据已变化；旧岗位分析、Codex产物和投递草稿将按事实指纹失效"
            + master_status
        )
        self._refresh_opportunities()
        self.learning_plan_tab.refresh()

    def _document_analysis_completed(self) -> None:
        """Refresh review workspaces after a local model created only drafts."""

        self.candidate_evidence_tab.refresh()
        self.offer_decision_tab.refresh_all()
        self.status_variable.set("资料分析已生成待复核草稿；请在对应工作台确认")

    @staticmethod
    def _labeled_entry(
        parent: ttk.Frame,
        label: str,
        variable: tk.Variable,
        row: int,
        width: int = 26,
    ) -> ttk.Entry:
        ttk.Label(parent, text=label).grid(row=row, column=0, sticky="w", pady=3)
        entry = ttk.Entry(parent, textvariable=variable, width=width)
        entry.grid(row=row, column=1, sticky="ew", pady=3)
        return entry

    @staticmethod
    def _set_text(widget: tk.Text, value: str) -> None:
        widget.delete("1.0", tk.END)
        widget.insert("1.0", value)

    @staticmethod
    def _get_text(widget: tk.Text) -> str:
        return widget.get("1.0", tk.END).strip()

    @classmethod
    def _set_readonly_text(cls, widget: tk.Text, value: str) -> None:
        widget.configure(state=tk.NORMAL)
        cls._set_text(widget, value)
        widget.configure(state=tk.DISABLED)

    def _build_profile_page(self) -> None:
        actions = ttk.Frame(self.profile_page)
        actions.pack(fill=tk.X, pady=(0, 8))
        ttk.Button(actions, text="保存职业档案", command=self._save_profile).pack(side=tk.LEFT)
        ttk.Button(
            actions,
            text="导入简历/资料草稿",
            command=self._import_profile_document,
        ).pack(side=tk.LEFT, padx=8)
        ttk.Button(actions, text="AI提炼能力与项目", command=self._summarize_profile).pack(
            side=tk.LEFT
        )
        ttk.Label(
            actions,
            text="AI只负责整理已有事实；数字、职责和技能仍需本人确认。",
        ).pack(side=tk.LEFT, padx=12)

        pane = ttk.Panedwindow(self.profile_page, orient=tk.HORIZONTAL)
        pane.pack(fill=tk.BOTH, expand=True)
        basic = ttk.LabelFrame(pane, text="目标与基本信息", padding=10)
        experience = ttk.LabelFrame(pane, text="能力证据与AI摘要", padding=10)
        pane.add(basic, weight=1)
        pane.add(experience, weight=2)

        self.profile_name_variable = tk.StringVar()
        self.email_variable = tk.StringVar()
        self.phone_variable = tk.StringVar()
        self.current_city_variable = tk.StringVar()
        self.github_variable = tk.StringVar()
        self.portfolio_url_variable = tk.StringVar()
        self.education_variable = tk.StringVar()
        self.major_variable = tk.StringVar()
        self.graduation_variable = tk.StringVar()
        self.target_roles_variable = tk.StringVar()
        self.cities_variable = tk.StringVar()
        self.salary_min_variable = tk.StringVar(value="0")
        self.salary_max_variable = tk.StringVar(value="0")
        self.salary_target_min_variable = tk.StringVar(value="0")
        self.salary_target_max_variable = tk.StringVar(value="0")
        self.skills_variable = tk.StringVar()
        self._labeled_entry(basic, "姓名/称呼", self.profile_name_variable, 0)
        self._labeled_entry(basic, "邮箱（仅本机保存）", self.email_variable, 1)
        self._labeled_entry(basic, "联系电话（仅本机保存）", self.phone_variable, 2)
        self._labeled_entry(basic, "当前城市", self.current_city_variable, 3)
        self._labeled_entry(basic, "GitHub", self.github_variable, 4)
        self._labeled_entry(basic, "作品集网址", self.portfolio_url_variable, 5)
        self._labeled_entry(basic, "学历", self.education_variable, 6)
        self._labeled_entry(basic, "专业", self.major_variable, 7)
        self._labeled_entry(basic, "毕业年份", self.graduation_variable, 8)
        self._labeled_entry(basic, "目标岗位（逗号分隔）", self.target_roles_variable, 9)
        self._labeled_entry(basic, "目标城市（逗号分隔）", self.cities_variable, 10)
        self._labeled_entry(basic, "可接受薪资下限 K/月", self.salary_min_variable, 11)
        self._labeled_entry(basic, "可接受上限/上探参考 K/月", self.salary_max_variable, 12)
        self._labeled_entry(basic, "核心目标薪资下限 K/月", self.salary_target_min_variable, 13)
        self._labeled_entry(basic, "核心目标薪资上限 K/月", self.salary_target_max_variable, 14)
        self._labeled_entry(basic, "技能（逗号分隔）", self.skills_variable, 15)
        ttk.Label(basic, text="职业目标").grid(row=16, column=0, sticky="nw", pady=3)
        self.career_goal_text = tk.Text(basic, height=5, wrap=tk.WORD)
        self.career_goal_text.grid(row=16, column=1, sticky="nsew", pady=3)
        ttk.Label(basic, text="个人限制/偏好").grid(row=17, column=0, sticky="nw", pady=3)
        self.constraints_text = tk.Text(basic, height=5, wrap=tk.WORD)
        self.constraints_text.grid(row=17, column=1, sticky="nsew", pady=3)
        basic.columnconfigure(1, weight=1)
        basic.rowconfigure(16, weight=1)
        basic.rowconfigure(17, weight=1)

        ttk.Label(experience, text="项目经历（尽量写清本人行动和结果）").grid(
            row=0, column=0, sticky="w"
        )
        self.projects_text = ScrolledText(experience, height=7, wrap=tk.WORD)
        self.projects_text.grid(row=1, column=0, sticky="nsew", pady=(3, 6))
        ttk.Label(experience, text="工作/实习经历").grid(row=2, column=0, sticky="w")
        self.work_text = ScrolledText(experience, height=5, wrap=tk.WORD)
        self.work_text.grid(row=3, column=0, sticky="nsew", pady=(3, 6))
        ttk.Label(experience, text="证书、获奖与职业资格").grid(
            row=4, column=0, sticky="w"
        )
        self.certificates_text = ScrolledText(experience, height=3, wrap=tk.WORD)
        self.certificates_text.grid(row=5, column=0, sticky="nsew", pady=(3, 6))
        ttk.Label(experience, text="GitHub、作品集及其他链接").grid(
            row=6, column=0, sticky="w"
        )
        self.links_text = ScrolledText(experience, height=3, wrap=tk.WORD)
        self.links_text.grid(row=7, column=0, sticky="nsew", pady=(3, 6))
        ttk.Label(experience, text="经本人确认的能力摘要").grid(row=8, column=0, sticky="w")
        self.capability_text = ScrolledText(experience, height=6, wrap=tk.WORD)
        self.capability_text.grid(row=9, column=0, sticky="nsew", pady=(3, 0))
        experience.columnconfigure(0, weight=1)
        for row in (1, 3, 5, 7, 9):
            experience.rowconfigure(row, weight=1)

    def _build_opportunity_page(self) -> None:
        pane = ttk.Panedwindow(self.opportunity_page, orient=tk.HORIZONTAL)
        pane.pack(fill=tk.BOTH, expand=True)
        left = ttk.Frame(pane)
        right = ttk.Frame(pane)
        pane.add(left, weight=1)
        pane.add(right, weight=3)

        self.opportunity_tree = ttk.Treeview(
            left,
            columns=("company", "title", "score", "status"),
            show="headings",
            height=24,
        )
        for name, title, width in (
            ("company", "公司", 120),
            ("title", "岗位", 130),
            ("score", "评分", 52),
            ("status", "阶段", 76),
        ):
            self.opportunity_tree.heading(name, text=title)
            self.opportunity_tree.column(name, width=width, anchor="center" if name == "score" else "w")
        self.opportunity_tree.pack(fill=tk.BOTH, expand=True)
        self.opportunity_tree.bind("<<TreeviewSelect>>", self._opportunity_selected)
        buttons = ttk.Frame(left)
        buttons.pack(fill=tk.X, pady=6)
        ttk.Button(buttons, text="新建岗位", command=self._new_opportunity).pack(side=tk.LEFT)
        ttk.Button(buttons, text="删除", command=self._delete_opportunity).pack(side=tk.LEFT, padx=6)

        actions = ttk.Frame(right)
        actions.pack(fill=tk.X, pady=(0, 6))
        ttk.Button(actions, text="保存岗位", command=self._save_opportunity).pack(side=tk.LEFT)
        ttk.Button(actions, text="规则快速评分", command=self._analyze_rule_based).pack(
            side=tk.LEFT, padx=6
        )
        ttk.Button(actions, text="AI深度分析", command=self._analyze_with_ai).pack(side=tk.LEFT)
        ttk.Button(actions, text="复制HR沟通上下文", command=self._copy_hr_context).pack(
            side=tk.LEFT, padx=6
        )
        ttk.Button(actions, text="绑定到招聘联系人", command=self._bind_recruiter).pack(
            side=tk.LEFT
        )

        self.opportunity_notebook = ttk.Notebook(right)
        self.opportunity_notebook.pack(fill=tk.BOTH, expand=True)
        self.decision_dossier_tab = JobDecisionDossierTab(
            self.opportunity_notebook,
            self.repository,
        )
        self.job_page = ttk.Frame(self.opportunity_notebook, padding=8)
        self.research_page = ttk.Frame(self.opportunity_notebook, padding=8)
        self.assessment_page = ttk.Frame(self.opportunity_notebook, padding=8)
        self.requirements_page = ttk.Frame(self.opportunity_notebook, padding=8)
        self.application_page = ttk.Frame(self.opportunity_notebook, padding=8)
        self.opportunity_notebook.add(
            self.decision_dossier_tab.frame,
            text="岗位决策档案",
        )
        self.opportunity_notebook.add(self.job_page, text="岗位信息与JD")
        self.opportunity_notebook.add(self.research_page, text="公司与面试情报")
        self.opportunity_notebook.add(self.assessment_page, text="匹配与准备建议")
        self.opportunity_notebook.add(self.requirements_page, text="岗位要求与学习缺口")
        self.opportunity_notebook.add(self.application_page, text="专属简历与投递审批")
        self._build_job_form()
        self._build_research_form()
        self._build_assessment_view()
        self._build_requirement_view()
        self._build_application_view()

    def _build_job_form(self) -> None:
        self.company_variable = tk.StringVar()
        self.job_title_variable = tk.StringVar()
        self.city_variable = tk.StringVar()
        self.salary_variable = tk.StringVar()
        self.source_variable = tk.StringVar()
        self.source_url_variable = tk.StringVar()
        self.recruiter_variable = tk.StringVar()
        self.status_label_variable = tk.StringVar(value=STATUS_LABELS[ApplicationStatus.DISCOVERED])
        self.priority_variable = tk.StringVar(value="0")
        self.next_action_variable = tk.StringVar()
        fields = (
            ("公司名称", self.company_variable),
            ("岗位名称", self.job_title_variable),
            ("城市", self.city_variable),
            ("薪资范围", self.salary_variable),
            ("来源平台", self.source_variable),
            ("岗位链接", self.source_url_variable),
            ("HR称呼", self.recruiter_variable),
        )
        for row, (label, variable) in enumerate(fields):
            self._labeled_entry(self.job_page, label, variable, row, width=45)
        ttk.Label(self.job_page, text="当前阶段").grid(row=7, column=0, sticky="w", pady=3)
        ttk.Combobox(
            self.job_page,
            textvariable=self.status_label_variable,
            values=tuple(STATUS_LABELS.values()),
            state="readonly",
        ).grid(row=7, column=1, sticky="w", pady=3)
        self._labeled_entry(self.job_page, "人工优先级 0-100", self.priority_variable, 8)
        self._labeled_entry(self.job_page, "下一步动作", self.next_action_variable, 9, width=45)
        ttk.Label(self.job_page, text="岗位JD").grid(row=10, column=0, sticky="nw", pady=3)
        self.jd_text = ScrolledText(self.job_page, height=16, wrap=tk.WORD)
        self.jd_text.grid(row=10, column=1, sticky="nsew", pady=3)
        self.job_page.columnconfigure(1, weight=1)
        self.job_page.rowconfigure(10, weight=1)

    def _build_research_form(self) -> None:
        labels = (
            ("公司阶段/融资/规模", "company_stage_text", 4),
            ("行业与发展前景", "industry_text", 4),
            ("工作时长/加班/作息", "schedule_text", 3),
            ("线上/线下及面试轮次", "interview_format_text", 3),
            ("笔试形式和难度", "written_test_text", 3),
            ("面试难度", "difficulty_text", 3),
            ("高频面试问题", "topics_text", 4),
            ("入职后的实际工作", "responsibilities_text", 4),
            ("评价、风险与其他记录", "company_notes_text", 4),
            ("信息来源链接/出处", "research_sources_text", 3),
        )
        for row, (label, attribute, height) in enumerate(labels):
            ttk.Label(self.research_page, text=label).grid(row=row, column=0, sticky="nw", pady=2)
            widget = tk.Text(self.research_page, height=height, wrap=tk.WORD)
            widget.grid(row=row, column=1, sticky="nsew", pady=2)
            setattr(self, attribute, widget)
            self.research_page.rowconfigure(row, weight=1)
        evidence_row = len(labels)
        ttk.Label(self.research_page, text="可追溯研究证据").grid(
            row=evidence_row,
            column=0,
            sticky="nw",
            pady=2,
        )
        self.evidence_audit_text = ScrolledText(
            self.research_page,
            height=7,
            wrap=tk.WORD,
            state=tk.DISABLED,
        )
        self.evidence_audit_text.grid(
            row=evidence_row,
            column=1,
            sticky="nsew",
            pady=2,
        )
        self.research_page.rowconfigure(evidence_row, weight=2)
        self.research_page.columnconfigure(1, weight=1)

    def _build_assessment_view(self) -> None:
        self.assessment_weights_variable = tk.StringVar(
            value="评分权重尚未载入"
        )
        ttk.Label(
            self.assessment_page,
            textvariable=self.assessment_weights_variable,
        ).pack(anchor="w", pady=(0, 6))
        self.assessment_text = ScrolledText(
            self.assessment_page,
            wrap=tk.WORD,
            state=tk.DISABLED,
        )
        self.assessment_text.pack(fill=tk.BOTH, expand=True)

    def _build_requirement_view(self) -> None:
        actions = ttk.Frame(self.requirements_page)
        actions.pack(fill=tk.X, pady=(0, 8))
        ttk.Button(
            actions,
            text="从当前JD提取并保存",
            command=self._sync_current_requirements,
        ).pack(side=tk.LEFT)
        ttk.Button(
            actions,
            text="刷新跨岗位学习缺口",
            command=self._refresh_learning_gaps,
        ).pack(side=tk.LEFT, padx=8)
        ttk.Button(
            actions,
            text="保存HR补充要求",
            command=self._record_current_hr_requirements,
        ).pack(side=tk.LEFT)
        ttk.Label(
            self.requirements_page,
            text="HR聊天补充要求（粘贴当前岗位HR原话；不会发送消息）",
        ).pack(anchor="w")
        self.hr_requirement_message_text = ScrolledText(
            self.requirements_page,
            height=4,
            wrap=tk.WORD,
        )
        self.hr_requirement_message_text.pack(fill=tk.X, pady=(3, 8))
        ttk.Label(self.requirements_page, text="当前岗位：职责、硬性条件与技能要求").pack(
            anchor="w"
        )
        self.requirement_ledger_text = ScrolledText(
            self.requirements_page,
            height=14,
            wrap=tk.WORD,
            state=tk.DISABLED,
        )
        self.requirement_ledger_text.pack(fill=tk.BOTH, expand=True, pady=(3, 8))
        ttk.Label(self.requirements_page, text="跨全职岗位：优先学习与长期补齐").pack(
            anchor="w"
        )
        self.learning_gap_text = ScrolledText(
            self.requirements_page,
            height=12,
            wrap=tk.WORD,
            state=tk.DISABLED,
        )
        self.learning_gap_text.pack(fill=tk.BOTH, expand=True, pady=(3, 0))

    def _build_application_view(self) -> None:
        actions = ttk.Frame(self.application_page)
        actions.pack(fill=tk.X, pady=(0, 8))
        ttk.Button(
            actions,
            text="生成岗位专属草稿",
            command=self._generate_application_draft,
        ).pack(side=tk.LEFT)
        ttk.Button(
            actions,
            text="批准当前草稿（不投递）",
            command=self._approve_application_draft,
        ).pack(side=tk.LEFT, padx=8)
        ttk.Button(
            actions,
            text="导出安全预填请求",
            command=self._export_platform_application_request,
        ).pack(side=tk.LEFT)
        ttk.Button(
            actions,
            text="审查并批准单次投递",
            command=self._approve_platform_execution_result,
        ).pack(side=tk.LEFT, padx=8)
        self.application_status_variable = tk.StringVar(value="尚未生成投递草稿")
        ttk.Label(actions, textvariable=self.application_status_variable).pack(
            side=tk.LEFT,
            padx=12,
        )
        automation_actions = ttk.Frame(self.application_page)
        automation_actions.pack(fill=tk.X, pady=(0, 8))
        ttk.Button(
            automation_actions,
            text="开启24小时限额自动模式",
            command=self._enable_application_automation,
        ).pack(side=tk.LEFT)
        ttk.Button(
            automation_actions,
            text="暂停全部自动投递/沟通",
            command=self._pause_application_automation,
        ).pack(side=tk.LEFT, padx=8)
        self.application_automation_status_variable = tk.StringVar(
            value="自动模式未开启"
        )
        ttk.Label(
            automation_actions,
            textvariable=self.application_automation_status_variable,
        ).pack(side=tk.LEFT, padx=12)
        monitor_actions = ttk.Frame(self.application_page)
        monitor_actions.pack(fill=tk.X, pady=(0, 8))
        ttk.Button(
            monitor_actions,
            text="启动后台闭环",
            command=self._start_candidate_automation_monitor,
        ).pack(side=tk.LEFT)
        ttk.Button(
            monitor_actions,
            text="暂停后台闭环",
            command=self._pause_candidate_automation_monitor,
        ).pack(side=tk.LEFT, padx=8)
        ttk.Button(
            monitor_actions,
            text="关闭后台闭环",
            command=self._disable_candidate_automation_monitor,
        ).pack(side=tk.LEFT)
        ttk.Button(
            monitor_actions,
            text="开启外部执行总开关",
            command=self._enable_candidate_external_execution,
        ).pack(side=tk.LEFT, padx=8)
        ttk.Button(
            monitor_actions,
            text="关闭外部执行总开关",
            command=self._disable_candidate_external_execution,
        ).pack(side=tk.LEFT)
        ttk.Button(
            monitor_actions,
            text="查看自动化队列",
            command=self._show_candidate_automation_queues,
        ).pack(side=tk.LEFT, padx=8)
        ttk.Button(
            monitor_actions,
            text="试用前自检",
            command=self._show_candidate_automation_readiness,
        ).pack(side=tk.LEFT)
        automation_tools = ttk.Frame(self.application_page)
        automation_tools.pack(fill=tk.X, pady=(0, 8))
        ttk.Button(
            automation_tools,
            text="设置自动化参数",
            command=self._configure_candidate_automation,
        ).pack(side=tk.LEFT)
        ttk.Button(
            automation_tools,
            text="查看转化指标",
            command=self._show_candidate_automation_metrics,
        ).pack(side=tk.LEFT, padx=8)
        ttk.Button(
            automation_tools,
            text="预览历史数据维护",
            command=self._preview_candidate_automation_maintenance,
        ).pack(side=tk.LEFT)
        ttk.Button(
            automation_tools,
            text="问题修复后重试通道",
            command=self._reset_candidate_automation_health,
        ).pack(side=tk.LEFT, padx=8)
        interlock_actions = ttk.Frame(self.application_page)
        interlock_actions.pack(fill=tk.X, pady=(0, 8))
        ttk.Button(
            interlock_actions,
            text="全自动模式",
            command=self._enable_candidate_full_automatic_mode,
        ).pack(side=tk.LEFT)
        ttk.Button(
            interlock_actions,
            text="半自动模式",
            command=self._enable_candidate_semi_automatic_mode,
        ).pack(side=tk.LEFT, padx=8)
        ttk.Button(
            interlock_actions,
            text="解锁真实外发（一次确认）",
            command=self._enable_candidate_external_write_interlock,
        ).pack(side=tk.LEFT)
        ttk.Button(
            interlock_actions,
            text="立即锁定并暂停",
            command=self._disable_candidate_external_write_interlock,
        ).pack(side=tk.LEFT, padx=8)
        ttk.Button(
            interlock_actions,
            text="查看发送台账",
            command=self._show_candidate_external_action_ledger,
        ).pack(side=tk.LEFT)
        self._refresh_application_automation_status()
        ttk.Label(self.application_page, text="岗位专属简历草稿").pack(anchor="w")
        self.resume_draft_text = ScrolledText(
            self.application_page,
            height=16,
            wrap=tk.WORD,
            state=tk.DISABLED,
        )
        self.resume_draft_text.pack(fill=tk.BOTH, expand=True, pady=(3, 8))
        ttk.Label(self.application_page, text="首轮HR沟通草稿").pack(anchor="w")
        self.application_message_text = ScrolledText(
            self.application_page,
            height=6,
            wrap=tk.WORD,
            state=tk.DISABLED,
        )
        self.application_message_text.pack(fill=tk.X, pady=(3, 0))

    def _build_pipeline_page(self) -> None:
        self.pipeline_notebook = ttk.Notebook(self.pipeline_page)
        self.pipeline_notebook.pack(fill=tk.BOTH, expand=True)
        self.pipeline_board_page = ttk.Frame(
            self.pipeline_notebook,
            padding=8,
        )
        self.communication_tab = CandidateCommunicationTab(
            self.pipeline_notebook,
            self.candidate_automation_store,
            on_open_opportunity=self._open_communication_opportunity,
        )
        self.pipeline_notebook.add(
            self.pipeline_board_page,
            text="岗位流程看板",
        )
        self.pipeline_notebook.add(
            self.communication_tab.frame,
            text="HR 沟通中心",
        )
        ttk.Label(
            self.pipeline_board_page,
            text="这里按阶段集中展示所有岗位。修改阶段、下一步动作或HR后保存岗位即可更新。",
        ).pack(anchor="w", pady=(0, 8))
        self.pipeline_tree = ttk.Treeview(
            self.pipeline_board_page,
            columns=("priority", "company", "title", "status", "recruiter", "next"),
            show="headings",
        )
        for name, title, width in (
            ("priority", "综合分", 70),
            ("company", "公司", 150),
            ("title", "岗位", 170),
            ("status", "阶段", 100),
            ("recruiter", "HR", 100),
            ("next", "下一步", 300),
        ):
            self.pipeline_tree.heading(name, text=title)
            self.pipeline_tree.column(name, width=width)
        self.pipeline_tree.pack(fill=tk.BOTH, expand=True)
        self.pipeline_tree.bind("<Double-1>", self._open_pipeline_opportunity)
        ttk.Button(
            self.pipeline_board_page,
            text="刷新看板",
            command=self._refresh_opportunities,
        ).pack(anchor="e", pady=8)

    def _build_data_quality_page(self) -> None:
        actions = ttk.Frame(self.data_quality_page)
        actions.pack(fill=tk.X, pady=(0, 8))
        ttk.Label(
            actions,
            text=(
                "只读汇总本地岗位、JD、结构化要求、评估、公司研究和有效性。"
                "未知信息按未覆盖处理。"
            ),
        ).pack(side=tk.LEFT)
        ttk.Button(
            actions,
            text="刷新数据质量",
            command=self._refresh_data_quality_dashboard,
        ).pack(side=tk.RIGHT)
        self.data_quality_text = ScrolledText(
            self.data_quality_page,
            height=30,
            wrap=tk.WORD,
            state=tk.DISABLED,
        )
        self.data_quality_text.pack(fill=tk.BOTH, expand=True)

    def _refresh_data_quality_dashboard(self, *, show_status: bool = True) -> None:
        dashboard = self.data_quality_service.build_dashboard(backfill_limit=30)
        self._set_readonly_text(
            self.data_quality_text,
            format_data_quality_dashboard(dashboard),
        )
        if show_status:
            self.status_variable.set(
                f"数据质量看板已刷新：{dashboard.job_total} 个岗位"
            )

    def _build_scoring_page(self) -> None:
        pane = ttk.Panedwindow(self.scoring_page, orient=tk.HORIZONTAL)
        pane.pack(fill=tk.BOTH, expand=True)
        preferences = ttk.LabelFrame(pane, text="行业与工作偏好", padding=12)
        weights = ttk.LabelFrame(pane, text="岗位排序权重", padding=12)
        pane.add(preferences, weight=1)
        pane.add(weights, weight=1)

        self.industries_variable = tk.StringVar()
        self.work_scenarios_variable = tk.StringVar()
        self.excluded_industries_variable = tk.StringVar()
        self.company_stages_variable = tk.StringVar()
        self.employment_types_variable = tk.StringVar(value="全职")
        self.work_modes_variable = tk.StringVar()
        self.work_schedules_variable = tk.StringVar()
        self._labeled_entry(
            preferences, "偏好行业（逗号分隔）", self.industries_variable, 0, 36
        )
        self._labeled_entry(
            preferences,
            "优先工作场景（逗号分隔）",
            self.work_scenarios_variable,
            1,
            36,
        )
        self._labeled_entry(
            preferences, "排除行业（逗号分隔）", self.excluded_industries_variable, 2, 36
        )
        self._labeled_entry(
            preferences, "偏好公司阶段", self.company_stages_variable, 3, 36
        )
        self._labeled_entry(
            preferences, "求职类型", self.employment_types_variable, 4, 36
        )
        self._labeled_entry(
            preferences, "工作方式", self.work_modes_variable, 5, 36
        )
        self._labeled_entry(
            preferences, "可接受作息", self.work_schedules_variable, 6, 36
        )
        ttk.Label(
            preferences,
            text=(
                "场景示例：传统行业AI智能体落地、企业数字化转型、"
                "AI解决方案与交付。纯AI公司不会因此被排除。"
            ),
            wraplength=420,
        ).grid(row=7, column=0, columnspan=2, sticky="w", pady=12)
        preferences.columnconfigure(1, weight=1)

        self.fit_weight_variable = tk.StringVar()
        self.salary_weight_variable = tk.StringVar()
        self.company_weight_variable = tk.StringVar()
        self.competition_weight_variable = tk.StringVar()
        self.long_term_weight_variable = tk.StringVar()
        self.unknown_salary_variable = tk.StringVar()
        self.unknown_company_variable = tk.StringVar()
        self.constraint_penalty_variable = tk.StringVar()
        self.manual_priority_weight_variable = tk.StringVar()
        self.strategy_mode_variable = tk.StringVar(value=STRATEGY_LABELS["manual"])
        ttk.Label(weights, text="求职策略").grid(row=0, column=0, sticky="w", pady=4)
        ttk.Combobox(
            weights,
            textvariable=self.strategy_mode_variable,
            values=tuple(STRATEGY_MODE_BY_LABEL),
            state="readonly",
            width=22,
        ).grid(row=0, column=1, columnspan=2, sticky="w", pady=4)
        ttk.Label(
            weights,
            text="可手动调权重，也可让系统按画像证据自动选择策略",
            wraplength=420,
        ).grid(row=1, column=0, columnspan=3, sticky="w", pady=(0, 8))
        weight_fields = (
            ("用户匹配占比", self.fit_weight_variable),
            ("薪资占比", self.salary_weight_variable),
            ("公司质量占比", self.company_weight_variable),
            ("竞争可达性占比", self.competition_weight_variable),
            ("长期价值占比", self.long_term_weight_variable),
        )
        for row, (label, variable) in enumerate(weight_fields, start=2):
            ttk.Label(weights, text=label).grid(row=row, column=0, sticky="w", pady=4)
            tk.Spinbox(weights, from_=0, to=100, textvariable=variable, width=8).grid(
                row=row, column=1, sticky="w", pady=4
            )
            ttk.Label(weights, text="%").grid(row=row, column=2, sticky="w")
            variable.trace_add("write", self._refresh_weight_total)
        self.weight_total_variable = tk.StringVar()
        ttk.Label(weights, textvariable=self.weight_total_variable).grid(
            row=7, column=0, columnspan=3, sticky="w", pady=(4, 12)
        )
        other_fields = (
            ("薪资未知时的保守分", self.unknown_salary_variable),
            ("公司信息未知时基础分", self.unknown_company_variable),
            ("硬性门槛扣分", self.constraint_penalty_variable),
            ("人工优先级影响占比", self.manual_priority_weight_variable),
        )
        for offset, (label, variable) in enumerate(other_fields, start=8):
            ttk.Label(weights, text=label).grid(row=offset, column=0, sticky="w", pady=4)
            tk.Spinbox(weights, from_=0, to=100, textvariable=variable, width=8).grid(
                row=offset, column=1, sticky="w", pady=4
            )
        actions = ttk.Frame(weights)
        actions.grid(row=12, column=0, columnspan=3, sticky="w", pady=14)
        ttk.Button(actions, text="保存偏好与参数", command=self._save_decision_settings).pack(
            side=tk.LEFT
        )
        ttk.Button(actions, text="恢复默认权重", command=self._reset_scoring_settings).pack(
            side=tk.LEFT, padx=8
        )
        ttk.Button(
            actions,
            text="根据画像应用推荐策略",
            command=self._apply_recommended_strategy,
        ).pack(side=tk.LEFT)

    def _profile_from_form(self) -> CandidateProfile:
        try:
            salary_min = int(self.salary_min_variable.get().strip() or "0")
            salary_max = int(self.salary_max_variable.get().strip() or "0")
            salary_target_min = int(
                self.salary_target_min_variable.get().strip() or "0"
            )
            salary_target_max = int(
                self.salary_target_max_variable.get().strip() or "0"
            )
        except ValueError as exc:
            raise ValueError("期望薪资请输入整数，单位为K/月") from exc
        return CandidateProfile(
            profile_id="primary",
            display_name=self.profile_name_variable.get().strip(),
            email=self.email_variable.get().strip(),
            phone=self.phone_variable.get().strip(),
            current_city=self.current_city_variable.get().strip(),
            github=self.github_variable.get().strip(),
            portfolio_url=self.portfolio_url_variable.get().strip(),
            education=self.education_variable.get().strip(),
            major=self.major_variable.get().strip(),
            graduation_year=self.graduation_variable.get().strip(),
            target_roles=_split_values(self.target_roles_variable.get()),
            preferred_cities=_split_values(self.cities_variable.get()),
            preferred_industries=_split_values(self.industries_variable.get()),
            preferred_work_scenarios=_split_values(
                self.work_scenarios_variable.get()
            ),
            excluded_industries=_split_values(self.excluded_industries_variable.get()),
            preferred_company_stages=_split_values(self.company_stages_variable.get()),
            preferred_employment_types=_split_values(self.employment_types_variable.get()),
            preferred_work_modes=_split_values(self.work_modes_variable.get()),
            acceptable_work_schedules=_split_values(self.work_schedules_variable.get()),
            salary_min_k=salary_min,
            salary_max_k=salary_max,
            salary_target_min_k=salary_target_min,
            salary_target_max_k=salary_target_max,
            skills=_split_values(self.skills_variable.get()),
            projects=self._get_text(self.projects_text),
            work_experience=self._get_text(self.work_text),
            certificates=self._get_text(self.certificates_text),
            links=self._get_text(self.links_text),
            career_goal=self._get_text(self.career_goal_text),
            personal_constraints=self._get_text(self.constraints_text),
            capability_summary=self._get_text(self.capability_text),
        )

    def _load_profile(self) -> None:
        profile = self.profile
        self.profile_name_variable.set(profile.display_name)
        self.email_variable.set(profile.email)
        self.phone_variable.set(profile.phone)
        self.current_city_variable.set(profile.current_city)
        self.github_variable.set(profile.github)
        self.portfolio_url_variable.set(profile.portfolio_url)
        self.education_variable.set(profile.education)
        self.major_variable.set(profile.major)
        self.graduation_variable.set(profile.graduation_year)
        self.target_roles_variable.set("，".join(profile.target_roles))
        self.cities_variable.set("，".join(profile.preferred_cities))
        self.industries_variable.set("，".join(profile.preferred_industries))
        self.work_scenarios_variable.set(
            "，".join(profile.preferred_work_scenarios)
        )
        self.excluded_industries_variable.set("，".join(profile.excluded_industries))
        self.company_stages_variable.set("，".join(profile.preferred_company_stages))
        self.employment_types_variable.set("，".join(profile.preferred_employment_types))
        self.work_modes_variable.set("，".join(profile.preferred_work_modes))
        self.work_schedules_variable.set("，".join(profile.acceptable_work_schedules))
        self.salary_min_variable.set(str(profile.salary_min_k))
        self.salary_max_variable.set(str(profile.salary_max_k))
        self.salary_target_min_variable.set(str(profile.salary_target_min_k))
        self.salary_target_max_variable.set(str(profile.salary_target_max_k))
        self.skills_variable.set("，".join(profile.skills))
        self._set_text(self.projects_text, profile.projects)
        self._set_text(self.work_text, profile.work_experience)
        # Older profiles may have only one field populated, or may contain the
        # same value in both fields because the previous UI shared one editor.
        # Load each stored value verbatim so nothing is silently discarded.
        self._set_text(self.certificates_text, profile.certificates)
        self._set_text(self.links_text, profile.links)
        self._set_text(self.career_goal_text, profile.career_goal)
        self._set_text(self.constraints_text, profile.personal_constraints)
        self._set_text(self.capability_text, profile.capability_summary)
        self._load_scoring_settings()

    def _load_scoring_settings(self) -> None:
        settings = self.scoring_settings
        self.strategy_mode_variable.set(STRATEGY_LABELS[settings.strategy_mode])
        self.fit_weight_variable.set(str(settings.fit_weight))
        self.salary_weight_variable.set(str(settings.salary_weight))
        self.company_weight_variable.set(str(settings.company_weight))
        self.competition_weight_variable.set(str(settings.competition_weight))
        self.long_term_weight_variable.set(str(settings.long_term_weight))
        self.unknown_salary_variable.set(str(settings.unknown_salary_score))
        self.unknown_company_variable.set(str(settings.unknown_company_score))
        self.constraint_penalty_variable.set(str(settings.hard_constraint_penalty))
        self.manual_priority_weight_variable.set(str(settings.manual_priority_weight))
        self._refresh_weight_total()

    def _scoring_settings_from_form(self) -> CareerScoringSettings:
        try:
            settings = CareerScoringSettings(
                strategy_mode=STRATEGY_MODE_BY_LABEL.get(
                    self.strategy_mode_variable.get().strip(),
                    "manual",
                ),
                fit_weight=int(self.fit_weight_variable.get()),
                salary_weight=int(self.salary_weight_variable.get()),
                company_weight=int(self.company_weight_variable.get()),
                competition_weight=int(self.competition_weight_variable.get()),
                long_term_weight=int(self.long_term_weight_variable.get()),
                unknown_salary_score=int(self.unknown_salary_variable.get()),
                unknown_company_score=int(self.unknown_company_variable.get()),
                hard_constraint_penalty=int(self.constraint_penalty_variable.get()),
                manual_priority_weight=int(self.manual_priority_weight_variable.get()),
            )
        except ValueError as exc:
            raise ValueError("评分参数必须填写0到100之间的整数") from exc
        settings.validate()
        return settings

    def _refresh_weight_total(self, *_args) -> None:
        variables = (
            self.fit_weight_variable,
            self.salary_weight_variable,
            self.company_weight_variable,
            self.competition_weight_variable,
            self.long_term_weight_variable,
        )
        try:
            total = sum(int(variable.get()) for variable in variables)
        except ValueError:
            self.weight_total_variable.set("权重含有非整数")
            return
        state = "正确" if total == 100 else "需要调整"
        self.weight_total_variable.set(f"当前总权重：{total}%（{state}）")
        if hasattr(self, "assessment_weights_variable"):
            self.assessment_weights_variable.set(
                "评分权重：匹配"
                f"{self.fit_weight_variable.get()}%｜薪资{self.salary_weight_variable.get()}%｜"
                f"公司{self.company_weight_variable.get()}%｜竞争可达性"
                f"{self.competition_weight_variable.get()}%｜长期价值"
                f"{self.long_term_weight_variable.get()}%"
                f"｜策略：{self.strategy_mode_variable.get()}"
            )

    def _save_decision_settings(self) -> None:
        try:
            settings = self._scoring_settings_from_form()
            previous_profile = self.profile
            proposed_profile = self._profile_from_form()
            saved = self.repository.save_profile_with_preferences_if_current(
                proposed_profile,
                expected_fact_fingerprint=candidate_profile_fingerprint(
                    previous_profile
                ),
                expected_preference_fingerprint=(
                    candidate_preferences_fingerprint(previous_profile)
                ),
            )
            if not saved:
                raise OSError(
                    "candidate profile changed in another editor; reload before saving"
                )
            self.profile = proposed_profile
            self.repository.save_scoring_settings(settings)
            self.scoring_settings = settings
            candidate_evidence = self._analysis_candidate_evidence()
            for opportunity in self.repository.list_opportunities():
                previous = self.repository.get_assessment(opportunity.opportunity_id)
                refreshed = analyze_opportunity(
                    self.profile,
                    opportunity,
                    settings,
                    candidate_evidence=candidate_evidence,
                )
                if previous is not None:
                    refreshed = replace(
                        refreshed,
                        role_summary=previous.role_summary,
                        likely_interview_questions=previous.likely_interview_questions,
                        short_preparation_plan=previous.short_preparation_plan,
                        hr_questions=previous.hr_questions,
                        research_queries=previous.research_queries,
                    )
                self.repository.save_assessment(refreshed)
        except (ValueError, OSError) as exc:
            messagebox.showerror("偏好或评分参数无效", str(exc))
            return
        self.status_variable.set("行业偏好和岗位评分参数已保存")
        self._refresh_opportunities()
        messagebox.showinfo(
            "保存成功",
            "偏好和评分参数已保存；已有岗位已重新评分和排序。",
        )

    def _reset_scoring_settings(self) -> None:
        self.scoring_settings = CareerScoringSettings()
        self._load_scoring_settings()
        self.status_variable.set("已恢复默认值，点击保存后生效")

    def _apply_recommended_strategy(self) -> None:
        try:
            profile = self._profile_from_form()
        except ValueError as exc:
            messagebox.showerror("职业档案无效", str(exc))
            return
        recommendation = recommend_strategy(profile)
        weights = recommendation.weights
        self.strategy_mode_variable.set(STRATEGY_LABELS[recommendation.recommended_mode])
        self.fit_weight_variable.set(str(weights["fit"]))
        self.salary_weight_variable.set(str(weights["salary"]))
        self.company_weight_variable.set(str(weights["company"]))
        self.competition_weight_variable.set(str(weights["competition"]))
        self.long_term_weight_variable.set(str(weights["longTerm"]))
        self._refresh_weight_total()
        self.status_variable.set(
            f"已应用{STRATEGY_LABELS[recommendation.recommended_mode]}，点击保存后生效"
        )
        messagebox.showinfo(
            "策略建议",
            f"画像证据强度：{recommendation.evidence_strength}/100（{recommendation.evidence_level}）\n\n"
            f"建议：{STRATEGY_LABELS[recommendation.recommended_mode]}\n"
            f"原因：{recommendation.explanation}\n\n"
            "权重已填入表单，点击“保存偏好与参数”后正式应用。",
        )

    def _save_profile(self, show_confirmation: bool = True) -> bool:
        try:
            previous_profile = self.profile
            proposed_profile = self._profile_from_form()
            saved = self.repository.save_profile_with_preferences_if_current(
                proposed_profile,
                expected_fact_fingerprint=candidate_profile_fingerprint(
                    previous_profile
                ),
                expected_preference_fingerprint=(
                    candidate_preferences_fingerprint(previous_profile)
                ),
            )
            if not saved:
                raise OSError(
                    "candidate profile changed in another editor; reload before saving"
                )
            self.profile = proposed_profile
        except (ValueError, OSError) as exc:
            messagebox.showerror("职业档案无效", str(exc))
            return False
        self.status_variable.set("职业档案已保存")
        if show_confirmation:
            messagebox.showinfo("保存成功", "职业档案已保存到本机求职中心。")
        if self.selected_opportunity_id:
            self.decision_dossier_tab.load(self.selected_opportunity_id)
        return True

    def _import_profile_document(self) -> None:
        path = filedialog.askopenfilename(
            title="选择简历或职业资料",
            filetypes=(
                ("支持的职业资料", "*.txt *.md *.json *.docx *.pdf"),
                ("文本文件", "*.txt *.md"),
                ("Word文档", "*.docx"),
                ("PDF文档", "*.pdf"),
                ("JSON职业档案", "*.json"),
            ),
        )
        if not path:
            return
        try:
            draft = build_profile_document_draft(Path(path), self.profile)
        except (ValueError, OSError) as exc:
            messagebox.showerror("职业资料导入失败", str(exc))
            return
        field_labels = {
            "display_name": "姓名/称呼",
            "education": "学历",
            "major": "专业",
            "graduation_year": "毕业年份",
            "target_roles": "目标岗位",
            "preferred_cities": "目标城市",
            "skills": "技能",
            "projects": "项目经历",
            "work_experience": "工作/实习经历",
            "certificates": "证书",
            "links": "链接",
            "career_goal": "职业目标",
            "capability_summary": "能力摘要",
        }
        detected = "、".join(
            field_labels.get(name, name) for name in draft.detected_fields
        ) or "没有可靠识别到结构化字段"
        warnings = "\n".join(f"- {item}" for item in draft.warnings)
        prompt = (
            f"已在本机解析 {draft.extracted_characters} 个字符。\n"
            f"识别字段：{detected}\n\n"
            "导入只会把内容放入当前表单，不会自动保存或调用AI。"
        )
        if warnings:
            prompt += f"\n\n需要注意：\n{warnings}"
        if not messagebox.askyesno("载入职业档案草稿", prompt):
            return
        self.profile = draft.profile
        self._load_profile()
        self.status_variable.set("职业资料草稿已载入；请核对后点击“保存职业档案”")

    def _summarize_profile(self) -> None:
        if not self._save_profile(show_confirmation=False):
            return
        self.status_variable.set("正在调用AI提炼能力，请稍候……")

        def worker() -> None:
            try:
                result = self.ai_service.summarize_profile(self.profile)
            except Exception as exc:
                self.frame.after(0, lambda: self._show_background_error("AI能力提炼失败", exc))
                return
            self.frame.after(0, lambda: self._apply_profile_summary(result))

        threading.Thread(target=worker, name="career-profile-ai", daemon=True).start()

    def _apply_profile_summary(self, result: dict) -> None:
        summary = str(result.get("capability_summary", "")).strip()
        missing = result.get("missing_information", [])
        directions = result.get("career_directions", [])
        if summary:
            self._set_text(self.capability_text, summary)
        extras: list[str] = []
        if isinstance(directions, list) and directions:
            extras.append("建议方向：" + "、".join(map(str, directions)))
        if isinstance(missing, list) and missing:
            extras.append("待补充：" + "；".join(map(str, missing)))
        if extras:
            current = self._get_text(self.capability_text)
            self._set_text(self.capability_text, current + "\n\n" + "\n".join(extras))
        self.status_variable.set("AI能力提炼完成但尚未保存；核对后请手动保存职业档案")
        messagebox.showinfo(
            "提炼完成",
            "AI已把整理结果放入表单，但尚未保存。请核对事实、数字和技术熟练程度；"
            "确认无误后，手动点击“保存职业档案”才会写入本机。",
        )

    def _status_from_label(self, label: str) -> ApplicationStatus:
        return next(status for status, value in STATUS_LABELS.items() if value == label)

    def _opportunity_from_form(self) -> JobOpportunity:
        opportunity_id = self.selected_opportunity_id or f"job_{uuid4().hex[:12]}"
        try:
            priority = int(self.priority_variable.get().strip() or "0")
        except ValueError as exc:
            raise ValueError("人工优先级请输入0到100之间的整数") from exc
        existing = self.repository.get_opportunity(opportunity_id)
        return JobOpportunity(
            opportunity_id=opportunity_id,
            company_name=self.company_variable.get().strip(),
            job_title=self.job_title_variable.get().strip(),
            city=self.city_variable.get().strip(),
            salary_text=self.salary_variable.get().strip(),
            source=self.source_variable.get().strip(),
            source_url=self.source_url_variable.get().strip(),
            source_title=existing.source_title if existing else "",
            source_external_id=existing.source_external_id if existing else "",
            company_identity_key=(
                existing.company_identity_key if existing else ""
            ),
            company_identity_source=(
                existing.company_identity_source if existing else ""
            ),
            recruiter_name=self.recruiter_variable.get().strip(),
            employment_type=existing.employment_type if existing else "",
            jd_text=self._get_text(self.jd_text),
            status=self._status_from_label(self.status_label_variable.get()),
            priority_manual=priority,
            company_stage=self._get_text(self.company_stage_text),
            industry_outlook=self._get_text(self.industry_text),
            work_schedule=self._get_text(self.schedule_text),
            interview_format=self._get_text(self.interview_format_text),
            written_test=self._get_text(self.written_test_text),
            interview_difficulty=self._get_text(self.difficulty_text),
            interview_topics=self._get_text(self.topics_text),
            role_responsibilities=self._get_text(self.responsibilities_text),
            company_notes=self._get_text(self.company_notes_text),
            research_sources=self._get_text(self.research_sources_text),
            next_action=self.next_action_variable.get().strip(),
            created_at=existing.created_at if existing else JobOpportunity(opportunity_id).created_at,
        )

    def _save_opportunity(self, show_confirmation: bool = True) -> JobOpportunity | None:
        previous = (
            self.repository.get_opportunity(self.selected_opportunity_id)
            if self.selected_opportunity_id
            else None
        )
        try:
            opportunity = self._opportunity_from_form()
            self.repository.upsert_opportunity(opportunity)
            self.selected_opportunity_id = opportunity.opportunity_id
            if opportunity.jd_text.strip():
                self.requirement_ledger_service.sync_opportunity(
                    opportunity.opportunity_id
                )
            if previous is None or previous.status != opportunity.status:
                self.repository.add_event(
                    opportunity.opportunity_id,
                    "status_changed",
                    f"阶段更新为：{STATUS_LABELS[opportunity.status]}",
                )
        except (ValueError, OSError) as exc:
            messagebox.showerror("岗位信息无效", str(exc))
            return None
        self._refresh_opportunities()
        self.status_variable.set(f"已保存：{opportunity.company_name}｜{opportunity.job_title}")
        if show_confirmation:
            messagebox.showinfo("保存成功", "岗位、公司情报和投递阶段已保存。")
        return opportunity

    def _new_opportunity(self) -> None:
        self.selected_opportunity_id = ""
        for variable in (
            self.company_variable,
            self.job_title_variable,
            self.city_variable,
            self.salary_variable,
            self.source_variable,
            self.source_url_variable,
            self.recruiter_variable,
            self.next_action_variable,
        ):
            variable.set("")
        self.status_label_variable.set(STATUS_LABELS[ApplicationStatus.DISCOVERED])
        self.priority_variable.set("0")
        for widget in (
            self.jd_text,
            self.company_stage_text,
            self.industry_text,
            self.schedule_text,
            self.interview_format_text,
            self.written_test_text,
            self.difficulty_text,
            self.topics_text,
            self.responsibilities_text,
            self.company_notes_text,
            self.research_sources_text,
        ):
            self._set_text(widget, "")
        self._set_readonly_text(self.assessment_text, "")
        self.decision_dossier_tab.clear()
        self._set_readonly_text(self.evidence_audit_text, "")
        self._set_readonly_text(self.resume_draft_text, "")
        self._set_readonly_text(self.application_message_text, "")
        self._set_readonly_text(self.requirement_ledger_text, "")
        self._set_readonly_text(self.learning_gap_text, "")
        self.application_status_variable.set("尚未生成投递草稿")
        self.current_assessment_text = ""

    def _opportunity_selected(self, _event=None) -> None:
        selection = self.opportunity_tree.selection()
        if not selection:
            return
        self._load_opportunity(selection[0])

    def _load_opportunity(self, opportunity_id: str) -> None:
        opportunity = self.repository.get_opportunity(opportunity_id)
        if opportunity is None:
            return
        self.selected_opportunity_id = opportunity_id
        mapping = (
            (self.company_variable, opportunity.company_name),
            (self.job_title_variable, opportunity.job_title),
            (self.city_variable, opportunity.city),
            (self.salary_variable, opportunity.salary_text),
            (self.source_variable, opportunity.source),
            (self.source_url_variable, opportunity.source_url),
            (self.recruiter_variable, opportunity.recruiter_name),
            (self.priority_variable, str(opportunity.priority_manual)),
            (self.next_action_variable, opportunity.next_action),
        )
        for variable, value in mapping:
            variable.set(value)
        self.status_label_variable.set(STATUS_LABELS[opportunity.status])
        text_mapping = (
            (self.jd_text, opportunity.jd_text),
            (self.company_stage_text, opportunity.company_stage),
            (self.industry_text, opportunity.industry_outlook),
            (self.schedule_text, opportunity.work_schedule),
            (self.interview_format_text, opportunity.interview_format),
            (self.written_test_text, opportunity.written_test),
            (self.difficulty_text, opportunity.interview_difficulty),
            (self.topics_text, opportunity.interview_topics),
            (self.responsibilities_text, opportunity.role_responsibilities),
            (self.company_notes_text, opportunity.company_notes),
            (self.research_sources_text, opportunity.research_sources),
        )
        for widget, value in text_mapping:
            self._set_text(widget, value)
        evidence = self.repository.list_research_evidence_context(opportunity_id)
        evidence_text = "\n\n".join(
            (
                f"{item.category}｜{item.stance}｜可信度{item.confidence}%｜{item.captured_at}\n"
                f"{item.source_title}\n{item.summary}\n{item.source_url}"
            )
            for item in evidence
        )
        self._set_readonly_text(
            self.evidence_audit_text,
            evidence_text or "尚无可追溯研究证据。",
        )
        self._load_application_draft(opportunity_id)
        self._refresh_requirement_views(opportunity_id)
        self.decision_dossier_tab.load(opportunity_id)
        self.interview_lab_tab.load(opportunity_id)
        self.offer_decision_tab.load(opportunity_id)
        assessment = self.repository.get_assessment(opportunity_id)
        self.current_assessment_text = format_assessment(assessment) if assessment else ""
        self._set_readonly_text(
            self.assessment_text,
            self.current_assessment_text or "尚未分析。请先保存岗位，然后运行规则快速评分或AI深度分析。",
        )

    def _sync_current_requirements(self) -> None:
        opportunity = self._save_opportunity(show_confirmation=False)
        if opportunity is None:
            return
        if not opportunity.jd_text.strip():
            messagebox.showinfo("缺少JD", "请先采集或粘贴完整岗位JD。")
            return
        try:
            result = self.requirement_ledger_service.sync_opportunity(
                opportunity.opportunity_id
            )
        except (ValueError, OSError) as exc:
            messagebox.showerror("岗位要求提取失败", str(exc))
            return
        self._refresh_requirement_views(opportunity.opportunity_id)
        self.decision_dossier_tab.load(opportunity.opportunity_id)
        self.status_variable.set(
            f"已保存{result['requirementCount']}条结构化岗位要求"
        )

    def _refresh_learning_gaps(self) -> None:
        self._refresh_requirement_views(self.selected_opportunity_id)
        self.status_variable.set("已根据当前全职岗位刷新学习缺口")

    def _record_current_hr_requirements(self) -> None:
        opportunity = self._save_opportunity(show_confirmation=False)
        if opportunity is None:
            return
        message = self.hr_requirement_message_text.get("1.0", tk.END).strip()
        try:
            result = self.requirement_ledger_service.record_hr_message(
                opportunity.opportunity_id,
                message,
            )
        except (ValueError, OSError) as exc:
            messagebox.showerror("保存HR要求失败", str(exc))
            return
        self.hr_requirement_message_text.delete("1.0", tk.END)
        self._refresh_requirement_views(opportunity.opportunity_id)
        self.status_variable.set(
            f"已从HR原话新增识别{result['newRequirementCount']}条要求；"
            f"该岗位累计{result['totalHrRequirementCount']}条HR要求"
        )

    def _refresh_requirement_views(self, opportunity_id: str) -> None:
        category_labels = {
            "responsibility": "工作职责",
            "skill": "技能要求",
            "education": "学历要求",
            "experience": "经验要求",
            "certificate": "证书要求",
            "language": "语言要求",
            "work_condition": "工作条件",
            "other": "其他要求",
        }
        importance_labels = {
            "required": "硬性/明确要求",
            "preferred": "加分项",
            "unknown": "未明确",
        }
        source_labels = {
            "jd": "公开JD",
            "hr_chat": "HR聊天",
            "manual": "人工录入",
            "model": "模型建议",
            "research": "公开研究",
        }
        requirements = (
            self.repository.list_job_requirements(opportunity_id)
            if opportunity_id
            else []
        )
        requirement_lines = []
        for item in requirements:
            requirement_lines.append(
                f"【{category_labels.get(item.category, item.category)}｜"
                f"{importance_labels.get(item.importance, item.importance)}｜"
                f"{source_labels.get(item.source_kind, item.source_kind)}｜"
                f"可信度{item.confidence}%】{item.canonical_name}\n"
                f"{item.requirement_text}"
            )
        self._set_readonly_text(
            self.requirement_ledger_text,
            "\n\n".join(requirement_lines)
            or "尚无结构化要求。需要先获得完整JD。",
        )

        report = self.requirement_ledger_service.learning_gap_report(limit=30)
        gap_lines = [
            f"已分析全职岗位：{report['analyzedFullTimeJobs']}；"
            f"具备结构化要求：{report['jobsWithStructuredRequirements']}；"
            f"已纳入HR原话：{report['hrMessageCount']}条；"
            f"已排除过期/关闭/非全职岗位：{report['excludedStaleOrClosedJobs']}",
            str(report["dataWarning"]),
        ]
        if report["directionSummaries"]:
            gap_lines.append("\n按求职方向汇总：")
            for summary in report["directionSummaries"]:
                gap_lines.append(
                    f"\n【{summary['direction']}】"
                    f"{summary['jobCount']}个岗位，"
                    f"{summary['structuredJobCount']}个已有结构化要求，"
                    f"{summary['hrMessageCount']}条HR原话"
                )
                top_skills = summary["topSkills"][:5]
                if not top_skills:
                    gap_lines.append("- 暂无可归纳的能力缺口")
                for item in top_skills:
                    gap_lines.append(
                        f"- {item['skill']}｜{item['jobCount']}岗/"
                        f"{item['companyCount']}司｜频次分"
                        f"{item['jobFrequencyScore']}｜优先级"
                        f"{item['priorityScore']}"
                    )
                if summary["interviewFocus"]:
                    gap_lines.append("  高频面试准备：")
                    for focus in summary["interviewFocus"][:3]:
                        question = focus["questions"][0]
                        gap_lines.append(
                            f"  · {focus['skill']}：{question}"
                        )
        for label, key in (
            ("现在优先补齐", "recommendedNow"),
            ("中期系统学习", "mediumTerm"),
            ("长期能力建设", "longTerm"),
        ):
            values = report[key]
            gap_lines.append(f"\n{label}：")
            if not values:
                gap_lines.append("- 暂无足够证据")
            for item in values:
                gap_lines.append(
                    f"- {item['skill']}｜优先级{item['priorityScore']}｜"
                    f"涉及{item['jobCount']}个岗位/{item['companyCount']}家公司｜"
                    f"岗位频次分{item['jobFrequencyScore']}\n"
                    f"  建议重点：{item['learningFocus']}"
                )
        if report["hardConstraints"]:
            gap_lines.append("\n需要单独核验的硬约束：")
            for item in report["hardConstraints"][:10]:
                gap_lines.append(
                    f"- {item['company']}｜{item['jobTitle']}：{item['requirement']}"
                )
        self._set_readonly_text(self.learning_gap_text, "\n".join(gap_lines))

    def _load_application_draft(self, opportunity_id: str) -> None:
        drafts = self.repository.list_application_drafts(opportunity_id)
        if not drafts:
            self._set_readonly_text(self.resume_draft_text, "尚未生成岗位专属简历草稿。")
            self._set_readonly_text(self.application_message_text, "尚未生成首轮沟通草稿。")
            self.application_status_variable.set("尚未生成投递草稿")
            return
        draft = drafts[0]
        self._set_readonly_text(self.resume_draft_text, draft.resume_markdown)
        self._set_readonly_text(self.application_message_text, draft.message_draft)
        payload = self.application_draft_service.get(draft.draft_id)
        if payload["approvalCurrent"]:
            label = "已批准（真实投递仍关闭）"
        elif draft.status == "approved":
            label = "批准已失效，需要按最新事实重新生成并批准"
        else:
            label = "待用户批准"
        self.application_status_variable.set(f"{label}｜{draft.draft_id}")

    def _generate_application_draft(self) -> None:
        if not self._save_profile(show_confirmation=False):
            return
        opportunity = self._save_opportunity(show_confirmation=False)
        if opportunity is None:
            return
        assessment = self.repository.get_assessment(opportunity.opportunity_id)
        candidate_evidence = self._analysis_candidate_evidence()
        if self._assessment_needs_refresh(
            assessment,
            opportunity,
            candidate_evidence,
        ):
            assessment = analyze_opportunity(
                self.profile,
                opportunity,
                self.scoring_settings,
                candidate_evidence=candidate_evidence,
            )
            self.repository.save_assessment(assessment)
        try:
            draft = self.application_draft_service.create(opportunity.opportunity_id)
        except (ValueError, OSError) as exc:
            messagebox.showerror("无法生成投递草稿", str(exc))
            return
        self._load_application_draft(opportunity.opportunity_id)
        self.decision_dossier_tab.load(opportunity.opportunity_id)
        self.status_variable.set("岗位专属简历和沟通草稿已生成，等待人工核对")
        messagebox.showinfo(
            "草稿已生成",
            f"已创建 {draft['draft_id']}。当前不会投递，也不会向HR发送消息。",
        )

    def _approve_application_draft(self) -> None:
        if not self.selected_opportunity_id:
            messagebox.showinfo("请选择岗位", "请先选择一个岗位。")
            return
        drafts = self.repository.list_application_drafts(self.selected_opportunity_id)
        if not drafts:
            messagebox.showinfo("没有草稿", "请先生成岗位专属草稿。")
            return
        draft = drafts[0]
        if not messagebox.askyesno(
            "批准投递草稿",
            "确认批准当前岗位的简历和沟通草稿？\n\n"
            "批准只记录在本机，真实投递和消息发送仍然关闭。",
        ):
            return
        try:
            self.application_draft_service.approve(
                draft.draft_id,
                confirmation=APPROVAL_CONFIRMATION,
                note="用户在桌面端逐岗位批准",
            )
        except (ValueError, OSError) as exc:
            messagebox.showerror("草稿批准失败", str(exc))
            return
        self._load_application_draft(self.selected_opportunity_id)
        self.decision_dossier_tab.load(self.selected_opportunity_id)
        self.status_variable.set("当前岗位投递草稿已批准；真实投递仍关闭")

    @staticmethod
    def _load_json_object(path: Path) -> dict[str, object]:
        if path.stat().st_size > 2 * 1024 * 1024:
            raise ValueError("执行请求或结果文件不能超过2MB")
        payload = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(payload, dict):
            raise ValueError("文件根节点必须是JSON对象")
        return payload

    def _export_platform_application_request(self) -> None:
        if not self.selected_opportunity_id:
            messagebox.showinfo("请选择岗位", "请先选择一个岗位。")
            return
        drafts = self.repository.list_application_drafts(self.selected_opportunity_id)
        if not drafts:
            messagebox.showinfo("没有草稿", "请先生成并批准岗位专属草稿。")
            return
        resume_value = filedialog.askopenfilename(
            title="选择本次投递绑定的PDF或Word简历",
            filetypes=[
                ("简历文件", "*.pdf *.docx"),
                ("PDF", "*.pdf"),
                ("Word", "*.docx"),
            ],
        )
        if not resume_value:
            return
        try:
            request_payload = self.platform_application_preview_service.create(
                drafts[0].draft_id,
                resume_path=Path(resume_value),
            )
            request_directory = (
                self.repository.path.parent / "candidate_application_requests"
            )
            request_directory.mkdir(parents=True, exist_ok=True)
            request_path = request_directory / (
                f"{request_payload['previewId']}.json"
            )
            request_path.write_text(
                json.dumps(request_payload, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except (ValueError, OSError, json.JSONDecodeError) as exc:
            messagebox.showerror("无法导出安全预填请求", str(exc))
            return
        self.status_variable.set("安全预填请求已导出；最终投递仍未授权")
        messagebox.showinfo(
            "安全预填请求已导出",
            f"请求文件：\n{request_path}\n\n"
            "请用候选人申请隔离执行器的 run-review-session 打开。"
            "执行器会停在唯一最终控件前等待本机批准。",
        )

    def _approve_platform_execution_result(self) -> None:
        request_value = filedialog.askopenfilename(
            title="选择原始安全预填请求",
            filetypes=[("JSON", "*.json")],
        )
        if not request_value:
            return
        result_value = filedialog.askopenfilename(
            title="选择隔离执行器生成的网页预览结果",
            filetypes=[("JSON", "*.json")],
        )
        if not result_value:
            return
        try:
            request_payload = self._load_json_object(Path(request_value))
            result_payload = self._load_json_object(Path(result_value))
            self.platform_application_preview_service.register_execution_result(
                request_payload=request_payload,
                result_payload=result_payload,
            )
        except (ValueError, OSError, json.JSONDecodeError) as exc:
            messagebox.showerror("网页预览不可批准", str(exc))
            return
        final_control = result_payload.get("final_control")
        control_label = (
            str(final_control.get("label", "")).strip()
            if isinstance(final_control, dict)
            else ""
        )
        review_text = (
            f"页面：{result_payload.get('page_title', '')}\n"
            f"网址：{result_payload.get('current_url', '')}\n"
            f"最终控件：{control_label}\n"
            f"页面快照：{result_payload.get('page_snapshot_hash', '')}\n\n"
            "请同时核对仍保持打开的浏览器窗口中每个已填字段和附件。"
            "确认后只对当前页面和当前控件执行一次；无需输入额外确认语。"
        )
        if not messagebox.askyesno("批准单次最终投递", review_text):
            return
        try:
            grant_path = (
                self.platform_application_preview_service.write_execution_grant(
                    request_payload=request_payload,
                    result_payload=result_payload,
                    trusted_desktop_confirmation=True,
                )
            )
        except (ValueError, PermissionError, OSError) as exc:
            messagebox.showerror("单次投递批准失败", str(exc))
            return
        self.status_variable.set("已批准当前页面的单次动作；执行结果仍需页面确认")
        messagebox.showinfo(
            "单次凭证已发放",
            f"凭证已安全写入：\n{grant_path}\n\n"
            "等待中的隔离执行器会先再次核对页面和控件，再消费凭证并点击一次。"
            "若页面未明确显示成功，系统不会自动重试。",
        )

    def _refresh_application_automation_status(self) -> None:
        campaigns = (
            self.platform_application_preview_service.list_automation_campaigns(
                include_inactive=False
            )
        )
        runtime = self.candidate_automation_store.runtime_status()
        settings = self.candidate_automation_store.load_settings()
        interlock = self.platform_application_preview_service.external_write_status()
        runtime_label = (
            "后台关闭"
            if not runtime["enabled"]
            else "后台暂停"
            if runtime["paused"]
            else "后台运行"
        )
        external_label = (
            "外部执行开"
            if settings.get("executionEnabled") is True
            else "外部执行关"
        )
        mode_label = (
            "全自动"
            if settings.get("executionMode") == "full_automatic"
            else "半自动"
        )
        interlock_label = (
            "真实外发硬锁开"
            if interlock.get("globalExternalWritesEnabled") is True
            else "真实外发硬锁关"
        )
        professional_reply_label = (
            "专业回复自动"
            if settings.get("groundedProfessionalRepliesEnabled") is True
            else "专业回复复核"
        )
        hr_reply_label = (
            "低风险HR回复自动"
            if settings.get("hrReplyExecutionEnabled") is True
            else "HR回复仅草稿"
        )
        work_counts = runtime["workCounts"]
        reply_counts = runtime["replyCounts"]
        queue_label = (
            f"待投递{int(work_counts.get('pending', 0))}｜"
            f"待回复{int(reply_counts.get('ready_for_automation', 0))}｜"
            f"需人工{int(work_counts.get('manual_review', 0)) + int(reply_counts.get('manual_review', 0)) + int(reply_counts.get('needs_user', 0)) + int(reply_counts.get('blocked', 0)) + int(reply_counts.get('awaiting_external_authorization', 0))}"
        )
        health_label = (
            f"｜注意：{str(runtime['lastError'])[:80]}"
            if runtime["lastError"]
            else ""
        )
        if not campaigns:
            self.application_automation_status_variable.set(
                f"{mode_label}｜自动授权未开启｜{runtime_label}｜{external_label}｜{interlock_label}｜"
                f"{professional_reply_label}｜{hr_reply_label}｜{queue_label}{health_label}"
            )
            return
        campaign = campaigns[0]
        self.application_automation_status_variable.set(
            f"{mode_label}｜自动授权有效｜"
            f"投递 {campaign['reservedApplications']}/{campaign['maxApplications']}｜"
            f"沟通 {campaign['reservedHrMessages']}/{campaign['maxHrMessages']}｜"
            f"{runtime_label}｜{external_label}｜{interlock_label}｜{queue_label}{health_label}"
            f"｜{professional_reply_label}｜{hr_reply_label}"
        )

    def _show_candidate_automation_queues(self) -> None:
        runtime = self.candidate_automation_store.runtime_status()
        work_items = self.candidate_automation_store.list_work_items(50)
        replies = self.candidate_automation_store.list_reply_queue(50)
        window = tk.Toplevel(self.frame)
        window.title("候选人自动化队列")
        window.geometry("980x680")
        text = ScrolledText(window, wrap=tk.WORD)
        text.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)
        payload = {
            "runtime": runtime,
            "applicationQueue": work_items,
            "hrReplyQueue": replies,
        }
        text.insert(
            tk.END,
            json.dumps(payload, ensure_ascii=False, indent=2),
        )
        text.configure(state=tk.DISABLED)

    def _show_candidate_external_action_ledger(self) -> None:
        payload = CandidateExternalActionLedgerService(
            self.repository,
            self.candidate_automation_store,
        ).snapshot(limit=300)
        window = tk.Toplevel(self.frame)
        window.title("候选人外发台账")
        window.geometry("1120x760")
        text = ScrolledText(window, wrap=tk.WORD)
        text.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)
        entries = payload["entries"]
        if not entries:
            text.insert(tk.END, "尚无外部动作记录。\n")
        for index, item in enumerate(entries, start=1):
            action_label = (
                "岗位投递/首轮沟通"
                if item["actionKind"] == "application"
                else "HR回复"
            )
            text.insert(
                tk.END,
                (
                    f"{index}. {item['companyName']}｜{item['jobTitle']}｜{action_label}\n"
                    f"状态：{item['status']}｜发送时间：{item['sentAt'] or '尚未确认发送'}\n"
                    f"发送内容：{item['messageText'] or '无文字内容/尚未生成'}\n"
                    f"结果：{item['result'] or '暂无'}\n"
                    f"记录编号：{item['actionId']}\n"
                    + ("─" * 88)
                    + "\n"
                ),
            )
        text.configure(state=tk.DISABLED)

    def _show_candidate_automation_readiness(self) -> None:
        career_reader = CareerDatabaseReadOnlyReader(self.repository.path)
        automation_reader = CandidateAutomationStatusReader(
            self.repository.path.with_name("candidate_automation.sqlite3"),
            execution_approval_database_path=self.repository.path.with_name(
                "candidate_execution_approvals.sqlite3"
            ),
        )
        payload = CandidateAutomationReadinessService(
            career_reader,
            automation_reader,
        ).inspect()
        lines = [
            (
                f"自检结果：{payload['status']}｜"
                f"阻断项 {payload['blockerCount']}｜"
                f"提醒项 {payload['warningCount']}"
            ),
            "",
        ]
        for item in payload["checks"]:
            labels = {
                "passed": "通过",
                "blocked": "阻断",
                "warning": "提醒",
            }
            lines.append(
                f"[{labels[str(item['status'])]}] "
                f"{item['name']}：{item['detail']}"
            )
        messagebox.showinfo("候选人自动化试用前自检", "\n".join(lines))

    def _configure_candidate_automation(self) -> None:
        settings = self.candidate_automation_store.load_settings()
        values: dict[str, int] = {}
        prompts = (
            (
                "minimumTotalScore",
                "最低综合评分",
                "只有综合评分达到多少才进入自动投递队列？",
                0,
                100,
                65,
            ),
            (
                "minimumFitScore",
                "最低岗位匹配分",
                "只有岗位匹配分达到多少才进入自动投递队列？",
                0,
                100,
                60,
            ),
            (
                "maximumBlockingGaps",
                "最大阻断缺口数",
                "最多允许多少个阻断型能力缺口？",
                0,
                20,
                0,
            ),
            (
                "pollSeconds",
                "后台轮询间隔",
                "后台每隔多少秒执行一个周期？",
                15,
                3600,
                60,
            ),
            (
                "maximumEnqueuePerTick",
                "单周期新增岗位数",
                "每个后台周期最多新增多少个待处理岗位？串行模式建议为1。",
                1,
                1000,
                1,
            ),
        )
        for key, title, prompt, minimum, maximum, default in prompts:
            value = simpledialog.askinteger(
                title,
                prompt,
                initialvalue=int(settings.get(key, default)),
                minvalue=minimum,
                maxvalue=maximum,
                parent=self.frame,
            )
            if value is None:
                return
            values[key] = value
        updated = {**settings, **values}
        updated["groundedProfessionalRepliesEnabled"] = messagebox.askyesno(
            "企业定向专业回复",
            (
                "是否允许“同时引用候选人事实与企业研究、没有缺失事实或"
                "复核原因、且通过风险检查”的深度技术回复进入全天自动队列？\n\n"
                "薪资、时间承诺、身份资料和无法唯一绑定的会话仍不会自动回复。"
            ),
            parent=self.frame,
        )
        updated["hrReplyExecutionEnabled"] = messagebox.askyesno(
            "低风险HR回复自动发送",
            (
                "是否允许已唯一绑定会话、没有新消息、通过风险白名单且文字固定的HR回复，"
                "在活动消息额度内自动发送？\n\n"
                "薪资承诺、面试时间、身份资料、联系方式、无法唯一绑定的会话和页面验证"
                "仍会停在人工处理。"
            ),
            parent=self.frame,
        )
        try:
            CandidateAutomationConfig(
                minimum_total_score=values["minimumTotalScore"],
                minimum_fit_score=values["minimumFitScore"],
                maximum_blocking_gaps=values["maximumBlockingGaps"],
                poll_seconds=values["pollSeconds"],
                project_browser_inbox_minimum_interval_seconds=int(
                    updated.get(
                        "projectBrowserInboxMinimumIntervalSeconds",
                        15 * 60,
                    )
                ),
                discovery_minimum_interval_seconds=int(
                    updated.get(
                        "discoveryMinimumIntervalSeconds",
                        30 * 60,
                    )
                ),
                discovery_cycle_cooldown_seconds=int(
                    updated.get(
                        "discoveryCycleCooldownSeconds",
                        12 * 60 * 60,
                    )
                ),
                schedule_jitter_seconds=int(
                    updated.get("scheduleJitterSeconds", 5 * 60)
                ),
                platform_security_cooldown_seconds=int(
                    updated.get("platformSecurityCooldownSeconds", 60 * 60)
                ),
                discovery_enabled=updated.get("discoveryEnabled") is not False,
                inbox_sync_enabled=updated.get("inboxSyncEnabled") is not False,
                hr_reply_execution_enabled=(
                    updated.get("hrReplyExecutionEnabled") is True
                ),
                grounded_professional_replies_enabled=(
                    updated.get("groundedProfessionalRepliesEnabled") is True
                ),
                execution_enabled=updated.get("executionEnabled") is True,
                execution_mode=str(
                    updated.get("executionMode", "semi_automatic")
                ),
                resume_path=str(updated.get("resumePath", "")),
                maximum_enqueue_per_tick=int(
                    values["maximumEnqueuePerTick"]
                ),
            ).validate()
        except ValueError as exc:
            messagebox.showerror("自动化参数无效", str(exc))
            return
        self.candidate_automation_store.save_settings(updated)
        self._refresh_application_automation_status()
        messagebox.showinfo("自动化参数已保存", "新参数会在下一个后台周期生效。")

    def _show_candidate_automation_metrics(self) -> None:
        payload = CandidateAutomationAnalyticsService(
            self.repository,
            self.candidate_automation_store,
        ).snapshot(record=False)
        window = tk.Toplevel(self.frame)
        window.title("候选人自动化转化指标")
        window.geometry("900x640")
        text = ScrolledText(window, wrap=tk.WORD)
        text.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)
        text.insert(tk.END, json.dumps(payload, ensure_ascii=False, indent=2))
        text.configure(state=tk.DISABLED)

    def _preview_candidate_automation_maintenance(self) -> None:
        payload = self.candidate_automation_store.maintenance(
            retention_days=180,
            apply=False,
        )
        eligible = payload["eligible"]
        messagebox.showinfo(
            "历史数据维护预览",
            "本操作没有删除任何数据。\n\n"
            f"可清理的已结束投递任务：{eligible['workItems']}\n"
            f"可清理的已结束回复任务：{eligible['replyItems']}\n"
            f"可清理的旧事件：{eligible['events']}\n"
            f"可清理的无引用旧消息：{eligible['messages']}\n\n"
            "人工复核、等待决策和被阻断的数据始终保留。"
            "真正清理只能通过显式 maintenance --apply 命令执行。",
        )

    def _reset_candidate_automation_health(self) -> None:
        health = self.candidate_automation_store.list_subsystem_health()
        unhealthy = [
            name
            for name, item in health.items()
            if item["status"] != "healthy"
        ]
        if not unhealthy:
            messagebox.showinfo("通道状态正常", "当前没有处于退避或人工处理状态的通道。")
            return
        if not messagebox.askyesno(
            "重试失败通道",
            "仅在已经完成登录、验证或修复网络问题后使用。\n\n"
            f"将清除退避状态：{'、'.join(unhealthy)}\n"
            "这不会开启外部执行，也不会立即投递或发送消息。",
        ):
            return
        self.candidate_automation_store.reset_subsystem_health()
        self._refresh_application_automation_status()
        messagebox.showinfo("通道已可重试", "相关通道会在下一个后台周期重新检查。")

    def _poll_candidate_automation_status(self) -> None:
        try:
            self._refresh_application_automation_status()
            self.dashboard_tab.refresh()
            if (
                self.notebook.select() == str(self.pipeline_page)
                and self.pipeline_notebook.select()
                == str(self.communication_tab.frame)
            ):
                self.communication_tab.refresh()
        finally:
            self.frame.after(5_000, self._poll_candidate_automation_status)

    def _start_candidate_automation_monitor(self) -> None:
        runtime = self.candidate_automation_store.runtime_status()
        if runtime["ownerId"]:
            messagebox.showinfo("后台闭环已运行", "已有候选人自动化进程持有运行租约。")
            return
        self.candidate_automation_store.set_runtime_state(
            enabled=True,
            paused=False,
        )
        log_directory = (
            self.repository.path.parent / "candidate_automation_runtime" / "logs"
        )
        log_directory.mkdir(parents=True, exist_ok=True)
        stdout_path = log_directory / "candidate_automation_stdout.log"
        stderr_path = log_directory / "candidate_automation_stderr.log"
        command = [
            sys.executable,
            "-m",
            "desktop_reply_agent.candidate_automation_cli",
            "run",
        ]
        creationflags = (
            subprocess.CREATE_NO_WINDOW
            if sys.platform == "win32"
            else 0
        )
        try:
            with stdout_path.open("a", encoding="utf-8") as stdout, stderr_path.open(
                "a", encoding="utf-8"
            ) as stderr:
                subprocess.Popen(
                    command,
                    cwd=Path(__file__).resolve().parents[4],
                    stdout=stdout,
                    stderr=stderr,
                    creationflags=creationflags,
                )
        except OSError as exc:
            self.candidate_automation_store.set_runtime_state(
                enabled=False,
                paused=True,
                last_error=str(exc),
            )
            messagebox.showerror("后台闭环启动失败", str(exc))
            return
        self._refresh_application_automation_status()
        messagebox.showinfo(
            "后台闭环已启动",
            "岗位探索、入站同步和队列编排已启动。"
            "只有外部执行总开关和有效自动授权同时开启时才会真实投递或沟通。",
        )

    def _pause_candidate_automation_monitor(self) -> None:
        self.candidate_automation_store.set_runtime_state(paused=True)
        self._refresh_application_automation_status()
        messagebox.showinfo("后台闭环已暂停", "不会领取新的投递或回复任务。")

    def _disable_candidate_automation_monitor(self) -> None:
        self.candidate_automation_store.set_runtime_state(
            enabled=False,
            paused=True,
        )
        self._refresh_application_automation_status()
        messagebox.showinfo(
            "后台闭环已关闭",
            "后台进程会在当前有界轮询结束后自行退出，不会强制终止浏览器。",
        )

    def _enable_candidate_full_automatic_mode(self) -> None:
        if not messagebox.askyesno(
            "启用全自动模式",
            (
                "全自动模式只在活动开始时审核平台、岗位关键词、时限和额度。"
                "活动生效后，符合门槛的岗位将按“研究一家、生成一条、执行一条、"
                "记录结果、再处理下一家”的顺序运行，不再逐条弹窗。\n\n"
                "平台验证、登录异常、页面不唯一、事实变化和结果不明仍会自动停住。"
            ),
            parent=self.frame,
        ):
            return
        settings = self.candidate_automation_store.load_settings()
        settings["executionMode"] = "full_automatic"
        settings["maximumEnqueuePerTick"] = 1
        self.candidate_automation_store.save_settings(settings)
        self._refresh_application_automation_status()
        messagebox.showinfo(
            "已选择全自动模式",
            "请继续解锁真实外发硬锁、创建限额活动并启动后台闭环。",
        )

    def _enable_candidate_semi_automatic_mode(self) -> None:
        settings = self.candidate_automation_store.load_settings()
        settings["executionMode"] = "semi_automatic"
        settings["executionEnabled"] = False
        settings["hrReplyExecutionEnabled"] = False
        settings["maximumEnqueuePerTick"] = 1
        self.candidate_automation_store.save_settings(settings)
        self._refresh_application_automation_status()
        messagebox.showinfo(
            "已选择半自动模式",
            "系统继续检索、研究和生成草稿，但不会无人值守执行投递或发送。",
        )

    def _enable_candidate_external_write_interlock(self) -> None:
        confirmation_text = "确认开启候选人真实外部写入总锁"
        entered = simpledialog.askstring(
            "解锁真实外发硬锁",
            (
                "该操作只解锁最外层硬锁，不会立即发送。后续仍需创建限额活动、"
                "开启外部执行并启动后台闭环。\n\n"
                f"请输入完整确认语：\n{confirmation_text}"
            ),
            parent=self.frame,
        )
        if entered is None:
            return
        try:
            self.platform_application_preview_service.set_global_external_writes_enabled(
                True,
                confirmation=entered,
                trusted_desktop_confirmation=True,
            )
        except (ValueError, PermissionError, OSError) as exc:
            messagebox.showerror("真实外发硬锁未开启", str(exc))
            return
        self._refresh_application_automation_status()
        messagebox.showinfo(
            "真实外发硬锁已开启",
            (
                "现在可以创建一次审核的限额活动。系统仍按岗位范围、额度、"
                "页面唯一控件、内容指纹和失败不重试规则执行。"
            ),
        )

    def _disable_candidate_external_write_interlock(self) -> None:
        if not messagebox.askyesno(
            "立即锁定并暂停",
            (
                "将关闭真实外发硬锁、暂停全部活动并停止领取新的外部动作。"
                "已经开始但结果未知的动作不会自动重试。"
            ),
            parent=self.frame,
        ):
            return
        self.platform_application_preview_service.set_global_external_writes_enabled(
            False
        )
        settings = self.candidate_automation_store.load_settings()
        settings["executionEnabled"] = False
        settings["hrReplyExecutionEnabled"] = False
        self.candidate_automation_store.save_settings(settings)
        self.candidate_automation_store.set_runtime_state(paused=True)
        self._refresh_application_automation_status()
        messagebox.showinfo(
            "真实外发已锁定",
            "新的投递和消息发送均已停止；只读研究、草稿和台账仍可使用。",
        )

    def _enable_candidate_external_execution(self) -> None:
        settings = self.candidate_automation_store.load_settings()
        if settings.get("executionMode") != "full_automatic":
            messagebox.showinfo(
                "当前为半自动模式",
                "半自动模式不会无人值守发送。请先选择“全自动模式”。",
            )
            return
        interlock = self.platform_application_preview_service.external_write_status()
        if interlock.get("globalExternalWritesEnabled") is not True:
            messagebox.showinfo(
                "真实外发硬锁仍关闭",
                "请先使用“解锁真实外发（一次确认）”，再创建限额自动活动。",
            )
            return
        campaigns = (
            self.platform_application_preview_service.list_automation_campaigns(
                include_inactive=False
            )
        )
        if not campaigns:
            messagebox.showinfo(
                "缺少自动授权",
                "请先设置平台、岗位关键词和投递/沟通额度。",
            )
            return
        if not messagebox.askyesno(
            "开启外部执行总开关",
            "开启后，后台闭环可以在有效自动授权和额度内真实投递或发起沟通。\n\n"
            "岗位评分、事实当前性、页面快照、去重和失败不重试仍然生效。",
        ):
            return
        if messagebox.askyesno(
            "绑定自动投递简历",
            "是否为全天自动投递绑定一个固定 PDF/DOCX 简历？\n"
            "选择“否”时使用招聘平台当前已保存的在线简历。",
        ):
            resume_value = filedialog.askopenfilename(
                title="选择全天自动投递简历",
                filetypes=[
                    ("简历文件", "*.pdf *.docx"),
                    ("PDF", "*.pdf"),
                    ("Word", "*.docx"),
                ],
            )
            if not resume_value:
                return
            settings["resumePath"] = str(Path(resume_value).resolve())
        settings["executionEnabled"] = True
        self.candidate_automation_store.save_settings(settings)
        self._refresh_application_automation_status()
        messagebox.showinfo("外部执行已开启", "后台闭环现在可以在授权范围内领取外部动作。")

    def _disable_candidate_external_execution(self) -> None:
        settings = self.candidate_automation_store.load_settings()
        settings["executionEnabled"] = False
        self.candidate_automation_store.save_settings(settings)
        self._refresh_application_automation_status()
        messagebox.showinfo("外部执行已关闭", "岗位探索、消息监控和草稿队列仍可继续运行。")

    def _enable_application_automation(self) -> None:
        interlock = self.platform_application_preview_service.external_write_status()
        if interlock.get("globalExternalWritesEnabled") is not True:
            messagebox.showinfo(
                "真实外发硬锁仍关闭",
                "请先使用“解锁真实外发（一次确认）”，再创建24小时限额活动。",
            )
            return
        if not self.selected_opportunity_id:
            messagebox.showinfo(
                "请选择岗位",
                "请先选择一个目标平台上的岗位，用于确定平台插件范围。",
            )
            return
        opportunity = self.repository.get_opportunity(self.selected_opportunity_id)
        if opportunity is None:
            messagebox.showerror("岗位不存在", "当前岗位记录已经不存在。")
            return
        default_terms = self.profile.target_roles or [opportunity.job_title]
        terms_value = simpledialog.askstring(
            "24小时自动模式",
            "允许自动处理的岗位关键词（用逗号分隔）：",
            initialvalue="，".join(default_terms),
            parent=self.frame,
        )
        if terms_value is None:
            return
        job_title_terms = _split_values(terms_value)
        max_applications = simpledialog.askinteger(
            "24小时自动模式",
            "24小时内最多自动投递多少个岗位？",
            initialvalue=30,
            minvalue=0,
            maxvalue=200,
            parent=self.frame,
        )
        if max_applications is None:
            return
        max_hr_messages = simpledialog.askinteger(
            "24小时自动模式",
            "24小时内最多自动发起多少次HR沟通？",
            initialvalue=60,
            minvalue=0,
            maxvalue=500,
            parent=self.frame,
        )
        if max_hr_messages is None:
            return
        expiry = datetime.now().astimezone() + timedelta(hours=24)
        summary = (
            f"平台岗位示例：{opportunity.source_url}\n"
            f"岗位关键词：{'、'.join(job_title_terms)}\n"
            f"自动投递上限：{max_applications}\n"
            f"自动HR沟通上限：{max_hr_messages}\n"
            f"截止时间：{expiry.isoformat(timespec='minutes')}\n\n"
            "在此范围内不再逐岗位弹窗确认。本次开启会暂停已有自动授权；"
            "之后可随时点击“暂停全部自动投递/沟通”。"
        )
        if not messagebox.askyesno("开启24小时限额自动模式", summary):
            return
        try:
            self.platform_application_preview_service.pause_all_automation_campaigns()
            campaign = (
                self.platform_application_preview_service.create_automation_campaign(
                    opportunity_id=opportunity.opportunity_id,
                    job_title_terms=job_title_terms,
                    expires_at=expiry.isoformat(),
                    max_applications=max_applications,
                    max_hr_messages=max_hr_messages,
                )
            )
        except (ValueError, PermissionError, OSError) as exc:
            messagebox.showerror("无法开启自动模式", str(exc))
            return
        self._refresh_application_automation_status()
        self.status_variable.set("24小时限额自动模式已开启")
        messagebox.showinfo(
            "自动模式已开启",
            f"授权编号：{campaign['campaignId']}\n"
            "后续自动执行只会处理匹配平台、关键词和剩余额度的岗位。",
        )

    def _pause_application_automation(self) -> None:
        count = (
            self.platform_application_preview_service.pause_all_automation_campaigns()
        )
        self.candidate_automation_store.set_runtime_state(paused=True)
        self._refresh_application_automation_status()
        self.status_variable.set("候选人自动投递和沟通已暂停")
        messagebox.showinfo(
            "自动模式已暂停",
            f"已暂停 {count} 个有效自动授权。正在执行且已经消费的单个动作不会重试。",
        )

    def _delete_opportunity(self) -> None:
        if not self.selected_opportunity_id:
            return
        opportunity = self.repository.get_opportunity(self.selected_opportunity_id)
        if opportunity is None:
            return
        if not messagebox.askyesno(
            "删除岗位",
            f"确认删除“{opportunity.company_name}｜{opportunity.job_title}”及其分析记录吗？",
        ):
            return
        self.repository.delete_opportunity(self.selected_opportunity_id)
        self._new_opportunity()
        self._refresh_opportunities()

    def _analyze_rule_based(self) -> None:
        opportunity = self._save_opportunity(show_confirmation=False)
        if opportunity is None or not self._save_profile(show_confirmation=False):
            return
        assessment = analyze_opportunity(
            self.profile,
            opportunity,
            self.scoring_settings,
            candidate_evidence=self._analysis_candidate_evidence(),
        )
        self.repository.save_assessment(assessment)
        self.current_assessment_text = format_assessment(assessment)
        self._set_readonly_text(self.assessment_text, self.current_assessment_text)
        self._refresh_opportunities()
        self.opportunity_notebook.select(self.assessment_page)
        self.status_variable.set("岗位快速评分完成")

    def _analyze_with_ai(self) -> None:
        opportunity = self._save_opportunity(show_confirmation=False)
        if opportunity is None or not self._save_profile(show_confirmation=False):
            return
        candidate_evidence = self._analysis_candidate_evidence()
        base = analyze_opportunity(
            self.profile,
            opportunity,
            self.scoring_settings,
            candidate_evidence=candidate_evidence,
        )
        self.status_variable.set("正在进行AI岗位分析，请稍候……")

        def worker() -> None:
            try:
                assessment = self.ai_service.enrich_assessment(
                    self.profile,
                    opportunity,
                    base,
                    candidate_evidence,
                )
            except Exception as exc:
                self.frame.after(0, lambda: self._show_background_error("AI岗位分析失败", exc))
                return
            self.frame.after(0, lambda: self._apply_assessment(assessment))

        threading.Thread(target=worker, name="career-opportunity-ai", daemon=True).start()

    def _apply_assessment(self, assessment) -> None:
        self.repository.save_assessment(assessment)
        self.current_assessment_text = format_assessment(assessment)
        self._set_readonly_text(self.assessment_text, self.current_assessment_text)
        self._refresh_opportunities()
        self.opportunity_notebook.select(self.assessment_page)
        self.status_variable.set("AI岗位分析完成")

    def _copy_hr_context(self) -> None:
        opportunity = self._save_opportunity(show_confirmation=False)
        if opportunity is None or not self._save_profile(show_confirmation=False):
            return
        assessment = self.repository.get_assessment(opportunity.opportunity_id)
        candidate_evidence = self._analysis_candidate_evidence()
        if self._assessment_needs_refresh(
            assessment,
            opportunity,
            candidate_evidence,
        ):
            assessment = analyze_opportunity(
                self.profile,
                opportunity,
                self.scoring_settings,
                candidate_evidence=candidate_evidence,
            )
            self.repository.save_assessment(assessment)
        context = CareerConversationContextBuilder(self.repository).build(
            opportunity.opportunity_id
        )
        pyperclip.copy("\n".join(context.rules))
        self.status_variable.set("HR沟通上下文已复制，可绑定到招聘联系人")
        messagebox.showinfo(
            "已复制",
            "已复制该岗位专属的候选人事实、匹配结论和沟通边界。",
        )

    def _bind_recruiter(self) -> None:
        if self.engagement_repository is None:
            messagebox.showerror("无法绑定", "联系人配置仓库尚未接入求职中心。")
            return
        opportunity = self._save_opportunity(show_confirmation=False)
        if opportunity is None or not self._save_profile(show_confirmation=False):
            return
        if not opportunity.recruiter_name.strip():
            messagebox.showwarning(
                "缺少HR称呼",
                "请先填写招聘软件聊天标题中能准确识别的HR昵称，再执行绑定。",
            )
            return
        profiles = self.engagement_repository.load()
        contact_id = f"career_{opportunity.opportunity_id}"
        existing = profiles.contacts.get(contact_id)
        contact = ContactProfile(
            contact_id=contact_id,
            display_name=opportunity.recruiter_name.strip(),
            aliases=list(
                dict.fromkeys(
                    [
                        opportunity.recruiter_name.strip(),
                        *([] if existing is None else existing.aliases),
                    ]
                )
            ),
            scenario_id="recruitment_job_seeker",
            enabled=True,
            persona_id="professional",
            relationship_mode="招聘HR",
            counterpart_summary="",
            contact_instructions="",
            career_opportunity_id=opportunity.opportunity_id,
            auto_reply_low_risk=False if existing is None else existing.auto_reply_low_risk,
            proactive_allowed=True if existing is None else existing.proactive_allowed,
            monitor_enabled=True,
            initiative_enabled=False if existing is None else existing.initiative_enabled,
        )
        contact.validate()
        profiles.contacts[contact_id] = contact
        self.engagement_repository.save(profiles)
        profiles = self.engagement_repository.load()
        if self.on_engagement_changed is not None:
            self.on_engagement_changed(profiles)
        self.status_variable.set("岗位档案已绑定到招聘联系人")
        messagebox.showinfo(
            "绑定成功",
            "已保存岗位绑定并开启监控。画像、JD、分析、证据和草稿状态会在每次生成时"
            "动态读取；招聘场景真实外发仍保持关闭。",
        )

    def _refresh_opportunities(self) -> None:
        opportunities = self.repository.list_opportunities()
        scores = self.repository.assessment_scores()
        score_states = {
            item.opportunity_id: assessment_freshness(
                self.repository,
                item.opportunity_id,
            )
            for item in opportunities
        }
        self.opportunity_tree.delete(*self.opportunity_tree.get_children())
        self.pipeline_tree.delete(*self.pipeline_tree.get_children())
        ranked = sorted(
            opportunities,
            key=lambda item: (
                (
                    scores.get(item.opportunity_id, -1)
                    if score_states[item.opportunity_id]["current"]
                    else -1
                ),
                item.priority_manual,
            ),
            reverse=True,
        )
        for opportunity in ranked:
            score = scores.get(opportunity.opportunity_id)
            score_text = (
                str(score)
                if score is not None
                and score_states[opportunity.opportunity_id]["current"]
                else (
                    f"{score}（已过期）"
                    if score is not None
                    else "—"
                )
            )
            values = (
                opportunity.company_name,
                opportunity.job_title,
                score_text,
                STATUS_LABELS[opportunity.status],
            )
            self.opportunity_tree.insert(
                "", tk.END, iid=opportunity.opportunity_id, values=values
            )
            self.pipeline_tree.insert(
                "",
                tk.END,
                iid=opportunity.opportunity_id,
                values=(
                    score_text,
                    opportunity.company_name,
                    opportunity.job_title,
                    STATUS_LABELS[opportunity.status],
                    opportunity.recruiter_name,
                    opportunity.next_action,
                ),
            )
        if self.selected_opportunity_id:
            try:
                self.decision_dossier_tab.load(self.selected_opportunity_id)
            except ValueError:
                self.decision_dossier_tab.clear()
        self.dashboard_tab.refresh()

    def _open_pipeline_opportunity(self, _event=None) -> None:
        selection = self.pipeline_tree.selection()
        if not selection:
            return
        self._load_opportunity(selection[0])
        self.notebook.select(self.opportunity_page)

    def _show_background_error(self, title: str, exc: Exception) -> None:
        self.status_variable.set(str(exc))
        messagebox.showerror(title, str(exc))
