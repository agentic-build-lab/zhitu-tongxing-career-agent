import {
  ArrowRight,
  BookOpenCheck,
  Bot,
  BriefcaseBusiness,
  Building2,
  Cable,
  CheckCircle2,
  ChevronRight,
  CircleAlert,
  CircleGauge,
  Clock3,
  FileText,
  FileUp,
  FileUser,
  Filter,
  GraduationCap,
  LockKeyhole,
  MessageSquareText,
  Paperclip,
  RefreshCw,
  Save,
  Search,
  Send,
  ShieldCheck,
  Sparkles,
  Target,
  XCircle,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { DragEvent } from "react";
import {
  activateLearningPlan,
  approveCandidateApplicationWorkItem,
  completeLearningPlan,
  completeLearningTask,
  createApplicationDraft,
  createResumeMaster,
  createResumeVariant,
  confirmCandidateEvidence,
  importCandidateDocument,
  importCandidateMultimodalDocument,
  importPlatformPlugin,
  deleteCandidateJobFilterPreset,
  listCandidateJobFilterPresets,
  loadWorkspace,
  queryCandidateJobs,
  rejectCandidateEvidence,
  saveCandidateJobFilterPreset,
  saveCandidateEvidenceDraft,
  setPlatformEnabled,
  syncRequirements,
  updateReply,
} from "./api";
import type {
  CandidateJobFilterPreset,
  CandidateJobQueryFilters,
  CandidateJobQueryResponse,
  CandidateJobSortItem,
  CandidateOpportunityQueryItem,
} from "./api";
import { demoWorkspace } from "./demo_data";
import { candidateOpportunityQueryDemo } from "./candidate_opportunity_demo";
import {
  CandidateOpportunityDetailDrawer,
} from "./components/candidate_opportunity_detail_drawer";
import { CandidateCompany360Overlay } from "./components/candidate_company_360_overlay";
import { CandidateContributionHypothesesOverlay } from "./components/candidate_contribution_hypotheses_overlay";
import type {
  CandidateOpportunityDetailSection,
} from "./components/candidate_opportunity_detail_drawer";
import { CandidateOpportunityFilterPanel } from "./components/candidate_opportunity_filter_panel";
import { RequirementMarketChart } from "./components/requirement_market_chart";
import {
  HardConstraintPanel,
  ResponsibilityThemeChart,
} from "./components/requirement_risk_panels";
import { Sidebar } from "./sidebar";
import {
  useWorkspaceDensity,
  WorkspaceDensityControl,
} from "./components/workspace_density_control";
import { CandidatePreferenceEditor } from "./components/candidate_preference_editor";
import { CandidateRecruitmentLocationEditor } from "./components/candidate_recruitment_location_editor";
import { CandidateDocumentVault } from "./components/candidate_document_vault";
import { CandidateResumeTemplateStudio } from "./components/candidate_resume_template_studio";
import { CandidateInterviewPlanningWorkspace } from "./components/candidate_interview_planning_workspace";
import { CandidateCommunicationCenter } from "./components/candidate_communication_center";
import { CandidatePlatformCapabilityCenter } from "./components/candidate_platform_capability_center";
import {
  loadBossSafetyCenter,
  setBossAutomationMasterSwitch,
  setBossApplicationAutomationMode,
} from "./boss_safety_center_api";
import type { BossSafetyCenterWorkspace } from "./boss_safety_center_api";
import type { CandidatePreferenceField } from "./components/candidate_preference_editor";
import type {
  CandidateClaim,
  CandidateEvidenceBundle,
  LearningPlanSnapshot,
  PageId,
  Reply,
  RequirementItem,
  WorkspaceSnapshot,
} from "./types";

const statusLabels: Record<string, string> = {
  discovered: "待调研", researching: "调研中", ready: "准备投递", applied: "已投递",
  hr_chat: "HR 沟通", written_test: "笔试", interview: "面试", offer: "Offer",
  needs_user: "待我确认", manual_review: "人工复核", ready_for_automation: "已批准待发送",
  awaiting_external_authorization: "待当前发送授权",
  sent: "已发送", blocked: "阻断", superseded: "无需回复",
  needs_draft: "等待智能体起草",
};

const applicationLaneLabels: Record<string, string> = {
  primary: "主投",
  stretch: "冲刺",
  hold: "暂缓",
  excluded: "排除",
  legacy: "待刷新",
};

const workflowStageLabels: Record<string, string> = {
  action_ready: "行动就绪",
  needs_job_detail: "待补岗位说明",
  review: "待复核",
  drafting: "正在准备材料",
  waiting: "等待后续",
  completed: "已完成",
  unknown: "未知",
};

type ApplicationLaneFilter = "all" | "primary" | "stretch" | "hold" | "excluded";

type Notify = (message: string, tone?: "success" | "error" | "info") => void;

function dashboardTarget(target: string): PageId {
  const mapping: Record<string, PageId> = {
    communication: "communications",
    communications: "communications",
    resume: "resumes",
    resumes: "resumes",
    evidence: "evidence",
    documents: "evidence",
    learning: "interview",
    interview: "interview",
    browser: "platforms",
    platform: "platforms",
    platforms: "platforms",
    opportunity: "opportunities",
    opportunities: "opportunities",
    pipeline: "pipeline",
    requirements: "requirements",
    profile: "strategy",
    strategy: "strategy",
    dashboard: "dashboard",
  };
  return mapping[target] ?? "dashboard";
}

function PageHeader({ eyebrow, title, description, action }: { eyebrow: string; title: string; description: string; action?: React.ReactNode }) {
  return <header className="page-header">
    <div><span className="eyebrow">{eyebrow}</span><h1>{title}</h1><p>{description}</p></div>
    {action && <div className="page-actions">{action}</div>}
  </header>;
}

function CandidatePreferenceDrawer({
  snapshot,
  live,
  initialField,
  onSnapshot,
  onRefresh,
  notify,
  onClose,
}: {
  snapshot: WorkspaceSnapshot;
  live: boolean;
  initialField: CandidatePreferenceField;
  onSnapshot: (value: WorkspaceSnapshot) => void;
  onRefresh: () => Promise<void>;
  notify: Notify;
  onClose: () => void;
}) {
  const dialogRef = useRef<HTMLElement>(null);
  useEffect(() => {
    const previouslyFocused = document.activeElement instanceof HTMLElement
      ? document.activeElement
      : null;
    const previousBodyOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    const dialog = dialogRef.current;
    dialog?.querySelector<HTMLElement>("button, input, textarea, select")?.focus();
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        onClose();
        return;
      }
      if (event.key !== "Tab" || !dialog) return;
      const focusable = Array.from(dialog.querySelectorAll<HTMLElement>(
        'button:not([disabled]), input:not([disabled]), textarea:not([disabled]), select:not([disabled]), summary, [tabindex]:not([tabindex="-1"])',
      )).filter((element) => element.offsetParent !== null);
      if (!focusable.length) return;
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    };
    document.addEventListener("keydown", handleKeyDown);
    return () => {
      document.removeEventListener("keydown", handleKeyDown);
      document.body.style.overflow = previousBodyOverflow;
      previouslyFocused?.focus();
    };
  }, [onClose]);

  return <div
    className="preference-drawer-backdrop"
    onMouseDown={(event) => {
      if (event.target === event.currentTarget) onClose();
    }}
  >
    <section
      ref={dialogRef}
      className="preference-drawer"
      role="dialog"
      aria-modal="true"
      aria-labelledby="candidate-preference-drawer-title"
    >
      <header><div><span>快速修改偏好</span><h2 id="candidate-preference-drawer-title">编辑求职意向</h2><p>与求职策略页使用同一份偏好、版本和保存流程。</p></div><button className="drawer-close" aria-label="关闭偏好编辑抽屉" onClick={onClose}><XCircle size={20} /></button></header>
      <CandidatePreferenceEditor
        snapshot={snapshot}
        live={live}
        surface="dashboard"
        initialField={initialField}
        onSnapshot={onSnapshot}
        onRefresh={onRefresh}
        notify={notify}
        onApplied={onClose}
        variant="drawer"
      />
    </section>
  </div>;
}

function Dashboard({
  snapshot,
  live,
  navigate,
  onSnapshot,
  onRefresh,
  notify,
}: {
  snapshot: WorkspaceSnapshot;
  live: boolean;
  navigate: (page: PageId) => void;
  onSnapshot: (value: WorkspaceSnapshot) => void;
  onRefresh: () => Promise<void>;
  notify: Notify;
}) {
  const [editingField, setEditingField] = useState<CandidatePreferenceField | null>(null);
  const closePreferenceDrawer = useCallback(() => setEditingField(null), []);
  const d = snapshot.dashboard;
  const activeOpportunityCount = snapshot.opportunities.filter((item) => item.active).length;
  const archivedOpportunityCount = snapshot.requirements.excludedStaleOrClosedJobs
    || snapshot.opportunities.length - activeOpportunityCount;
  const salaryTarget = snapshot.profile.salaryTargetMinK || snapshot.profile.salaryTargetMaxK
    ? `${snapshot.profile.salaryTargetMinK || "?"}-${snapshot.profile.salaryTargetMaxK || "?"}K`
    : "待设置";
  const searchRange = snapshot.profile.salaryFloorK || snapshot.profile.salaryCeilingK
    ? `${snapshot.profile.salaryFloorK || "?"}-${snapshot.profile.salaryCeilingK || "?"}K`
    : "待设置";
  const scenario = snapshot.profile.preferredWorkScenarios[0] || "常规 AI 应用岗位";
  const topOpportunities = [...snapshot.opportunities]
    .filter((item) => item.active)
    .sort((left, right) => right.priority - left.priority)
    .slice(0, 3);
  return <div className="page dashboard-page">
    <header className="dashboard-hero">
      <div className="dashboard-hero-copy">
        <span className="dashboard-hero-kicker"><i />本地 AI 求职引擎正在运行</span>
        <h1>机会、进度和下一步，一眼看清</h1>
        <p>已汇总 {activeOpportunityCount} 个在跟岗位、{d.research_coverage} 份企业研究和 {d.current_assessment_count} 份岗位评估，优先展示今天最值得推进的机会。</p>
        <button className="primary" onClick={() => navigate("pipeline")}>进入岗位优先队列 <ArrowRight size={16} /></button>
      </div>
      <div className="dashboard-orbit" aria-hidden="true">
        <i className="dashboard-orbit-ring ring-one" />
        <i className="dashboard-orbit-ring ring-two" />
        <i className="dashboard-orbit-ring ring-three" />
        <svg className="dashboard-orbit-particles" viewBox="0 0 310 154" focusable="false">
          <defs>
            <radialGradient id="dashboard-particle-blue" cx="34%" cy="28%" r="70%">
              <stop offset="0" stopColor="#ffffff" />
              <stop offset="0.32" stopColor="#9ec0ff" />
              <stop offset="1" stopColor="#246bfd" />
            </radialGradient>
            <radialGradient id="dashboard-particle-violet" cx="34%" cy="28%" r="70%">
              <stop offset="0" stopColor="#ffffff" />
              <stop offset="0.34" stopColor="#c9b8ff" />
              <stop offset="1" stopColor="#7757e8" />
            </radialGradient>
            <radialGradient id="dashboard-particle-green" cx="34%" cy="28%" r="70%">
              <stop offset="0" stopColor="#ffffff" />
              <stop offset="0.34" stopColor="#9be9ce" />
              <stop offset="1" stopColor="#18a875" />
            </radialGradient>
          </defs>
          <g transform="rotate(14 155 77)">
            <circle className="particle particle-blue particle-large" r="5">
              <animateMotion dur="8.6s" repeatCount="indefinite" path="M17 77 A138 46 0 1 1 293 77 A138 46 0 1 1 17 77" />
            </circle>
            <circle className="particle particle-blue particle-small" r="3.2">
              <animateMotion begin="-4.3s" dur="8.6s" repeatCount="indefinite" path="M17 77 A138 46 0 1 1 293 77 A138 46 0 1 1 17 77" />
            </circle>
          </g>
          <g transform="rotate(-42 155 77)">
            <circle className="particle particle-violet particle-medium" r="4.2">
              <animateMotion dur="11.8s" repeatCount="indefinite" path="M40 77 A115 63 0 1 0 270 77 A115 63 0 1 0 40 77" />
            </circle>
            <circle className="particle particle-violet particle-small" r="3">
              <animateMotion begin="-5.9s" dur="11.8s" repeatCount="indefinite" path="M40 77 A115 63 0 1 0 270 77 A115 63 0 1 0 40 77" />
            </circle>
          </g>
          <circle className="particle particle-green particle-medium" r="4">
            <animateMotion dur="7.4s" repeatCount="indefinite" path="M81 77 A74 74 0 1 1 229 77 A74 74 0 1 1 81 77" />
          </circle>
        </svg>
        <span className="dashboard-orbit-core"><Sparkles size={30} /></span>
        <span className="dashboard-orbit-node node-jobs"><BriefcaseBusiness size={18} /></span>
        <span className="dashboard-orbit-node node-company"><Building2 size={18} /></span>
        <span className="dashboard-orbit-node node-resume"><FileUser size={18} /></span>
        <span className="dashboard-orbit-node node-message"><MessageSquareText size={18} /></span>
        <small className="dashboard-orbit-caption">岗位 · 企业 · 证据 · 沟通</small>
      </div>
    </header>
    <section className="metric-grid dashboard-metric-grid">
      {d.metrics.map((metric) => {
        const value = metric.key === "active" ? activeOpportunityCount : metric.value;
        const detail = metric.key === "active"
          ? `当前研究池 ${activeOpportunityCount} 个；历史归档 ${archivedOpportunityCount} 个`
          : metric.detail;
        const MetricIcon = metric.key === "active"
          ? BriefcaseBusiness
          : metric.key === "ready"
            ? Send
            : metric.key === "interview"
              ? GraduationCap
              : CheckCircle2;
        return <article className={`metric-card tone-${metric.tone}`} key={metric.key}><div className="metric-icon"><MetricIcon size={19} /></div><span>{metric.label}</span><strong>{value}</strong><small>{detail}</small></article>;
      })}
    </section>
    <section className="dashboard-grid">
      <article className="panel dashboard-focus-panel">
        <div className="panel-title"><div><span>今日重点</span><small>待您处理的事项与系统筛出的高优先机会</small></div><Target size={20} /></div>
        <div className="dashboard-focus-columns">
          <section className="dashboard-focus-section">
            <header><span>需要您处理</span><b>{d.actions.length}</b></header>
            {d.actions.slice(0, 3).map((action, index) => <button className="priority-row" key={`${action.title}-${index}`} onClick={() => navigate(dashboardTarget(action.target))}>
              <b>{index + 1}</b><span><strong>{action.title}</strong><small>{action.detail}</small></span><ChevronRight size={17} />
            </button>)}
            {!d.actions.length && <div className="dashboard-clear-state"><CheckCircle2 size={18} /><span><strong>当前没有待确认事项</strong><small>系统会继续监测岗位与沟通变化</small></span></div>}
          </section>
          <section className="dashboard-focus-section opportunity-focus-section">
            <header><span>高优先岗位</span><b>{topOpportunities.length}</b></header>
            {topOpportunities.map((opportunity) => {
              const score = opportunity.assessment?.effectiveScore ?? opportunity.score;
              return <button className="dashboard-opportunity-row" key={opportunity.id} onClick={() => navigate("pipeline")}>
                <span className="dashboard-score"><strong>{score ?? "—"}</strong><small>匹配分</small></span>
                <span className="dashboard-opportunity-copy"><strong>{opportunity.title}</strong><small>{opportunity.company} · {opportunity.city || "地区待确认"} · {opportunity.salary || "薪资待确认"}</small><em>{statusLabels[opportunity.status] ?? "待刷新"} · {opportunity.nextAction || "查看岗位详情"}</em></span>
                <ChevronRight size={17} />
              </button>;
            })}
            {!topOpportunities.length && <div className="dashboard-clear-state"><BriefcaseBusiness size={18} /><span><strong>还没有进入研究池的岗位</strong><small>导入岗位后会在这里显示评分与下一步</small></span></div>}
          </section>
        </div>
        <button className="dashboard-focus-footer" onClick={() => navigate("pipeline")}>查看完整岗位队列、评分与排序依据 <ArrowRight size={15} /></button>
      </article>
      <article className="panel health-panel">
        <div className="panel-title"><div><span>求职资产健康度</span><small>档案、证据、岗位评估与简历</small></div><ShieldCheck size={20} /></div>
        <div className="health-score"><strong>{d.workspace_health}</strong><span>/100</span></div>
        <div className="progress"><i style={{ width: `${d.workspace_health}%` }} /></div>
        <p>{d.health_detail}</p>
        <div className="health-line"><Bot size={17} /><span><strong>{d.automation_state}</strong><small>{d.automation_detail}</small></span></div>
        <div className="asset-stats"><span><b>{d.research_coverage}</b> 企业研究</span><span><b>{d.current_assessment_count}</b> 当前评估</span><span><b>{d.resume_document_count}</b> 简历文档</span><span><b>{d.approved_resume_count}</b> 已批准版本</span></div>
      </article>
    </section>
    <section className="module-grid dashboard-module-grid">
      {[
        ["资料与证据", `${(snapshot.candidateEvidence ?? []).filter((item) => item.record.status === "draft").length} 条草稿待核对`, FileText, "evidence"],
        ["企业要求情报", `${snapshot.requirements.jobsWithStructuredRequirements} 个岗位已统计`, BookOpenCheck, "requirements"],
        ["简历工作室", `${snapshot.resumes.length} 份简历文档`, FileUser, "resumes"],
        ["HR 沟通中心", `${snapshot.replies.filter((r) => ["needs_user", "manual_review", "needs_draft", "blocked", "awaiting_external_authorization"].includes(r.status)).length} 条待处理`, MessageSquareText, "communications"],
        ["平台连接中心", `${snapshot.platforms.length} 个连接器`, Cable, "platforms"],
      ].map(([title, detail, Icon, page]) => <button className="module-card" key={String(title)} onClick={() => navigate(page as PageId)}><Icon size={22} /><span><strong>{String(title)}</strong><small>{String(detail)}</small></span><ChevronRight size={17} /></button>)}
    </section>
    <details className="dashboard-intent-details">
      <summary><span><Target size={18} /><span><strong>当前求职策略</strong><small>{d.target_roles.slice(0, 3).join("、") || "尚未设置目标岗位"} · 需要时展开修改</small></span></span><ChevronRight size={18} /></summary>
      <section className="career-intent-strip">
        <div><button className="intent-edit" aria-label="编辑首选工作场景" onClick={() => setEditingField("preferredWorkScenarios")}>编辑</button><span>首选工作场景</span><strong>{scenario}</strong></div>
        <div><button className="intent-edit" aria-label="编辑核心薪资目标" onClick={() => setEditingField("salaryTargetMinK")}>编辑</button><span>核心薪资目标</span><strong>{salaryTarget}</strong></div>
        <div><button className="intent-edit" aria-label="编辑内部搜索范围" onClick={() => setEditingField("salaryFloorK")}>编辑</button><span>内部搜索范围</span><strong>{searchRange}</strong><small>不会直接作为对外报价</small></div>
        <div><button className="intent-edit" aria-label="编辑行业优先池" onClick={() => setEditingField("preferredIndustries")}>编辑</button><span>行业优先池</span><strong>{snapshot.profile.preferredIndustries.slice(0, 3).join("、") || "待设置"}</strong></div>
      </section>
    </details>
    {editingField && <CandidatePreferenceDrawer snapshot={snapshot} live={live} initialField={editingField} onSnapshot={onSnapshot} onRefresh={onRefresh} notify={notify} onClose={closePreferenceDrawer} />}
  </div>;
}

function listText(values: string[]) {
  return values.join("、");
}

function parseList(value: string) {
  return Array.from(new Set(value.split(/[\n,，、;；]+/).map((item) => item.trim()).filter(Boolean)));
}

function Strategy({
  snapshot,
  live,
  onSnapshot,
  onRefresh,
  notify,
}: {
  snapshot: WorkspaceSnapshot;
  live: boolean;
  onSnapshot: (value: WorkspaceSnapshot) => void;
  onRefresh: () => Promise<void>;
  notify: Notify;
}) {
  return <div className="page strategy-page">
    <PageHeader
      eyebrow="求职筛选与排序规则"
      title="求职策略"
      description="直接编辑与 AI 提案使用同一偏好版本；任何变化都会先展示精确差异和岗位重评估范围。"
    />
    <CandidatePreferenceEditor
      snapshot={snapshot}
      live={live}
      surface="strategy"
      onSnapshot={onSnapshot}
      onRefresh={onRefresh}
      notify={notify}
      variant="page"
    />
    <details className="strategy-advanced-location">
      <summary><span>精确位置、通勤与招聘流程（可选）</span><small>需要计算通勤或设置面试方式时再展开</small></summary>
      <CandidateRecruitmentLocationEditor
        live={live}
        opportunities={snapshot.opportunities}
        notify={notify}
      />
    </details>
  </div>;
}
const evidenceStatusLabels: Record<string, string> = {
  draft: "待本人核对",
  user_confirmed: "本人已确认",
  rejected: "已拒绝",
};

const evidenceTypeLabels: Record<string, string> = {
  project: "项目",
  publication: "论文与研究",
  work: "工作经历",
  education: "教育经历",
  certificate: "证书",
  skill: "技能",
  other: "其他",
};

const claimTypeLabels: Record<string, string> = {
  experience: "经历",
  responsibility: "职责",
  achievement: "成果",
  quantified_result: "量化结果",
  skill: "技能",
  education: "教育",
  certificate: "证书",
  other: "其他",
};

const evidenceScopeLabels: Record<string, string> = {
  analysis: "内部分析",
  resume: "简历",
  recruiter_chat: "HR 沟通",
  interview: "面试准备",
};

interface EvidenceEditorDraft {
  evidenceType: string;
  title: string;
  objective: string;
  responsibilities: string;
  technicalStack: string;
  challenges: string;
  actions: string;
  verifiableResults: string;
  retrospective: string;
  sourceReferences: string;
  claims: CandidateClaim[];
}

function evidenceEditorDraft(bundle: CandidateEvidenceBundle): EvidenceEditorDraft {
  const { record, claims } = bundle;
  return {
    evidenceType: record.evidence_type,
    title: record.title,
    objective: record.objective,
    responsibilities: listText(record.responsibilities),
    technicalStack: listText(record.technical_stack),
    challenges: listText(record.challenges),
    actions: listText(record.actions),
    verifiableResults: listText(record.verifiable_results),
    retrospective: record.retrospective,
    sourceReferences: record.source_references.join("\n"),
    claims: claims.map((claim) => ({
      ...claim,
      skills: [...claim.skills],
      tags: [...claim.tags],
      metrics: [...claim.metrics],
      use_scopes: [...claim.use_scopes],
    })),
  };
}

const candidateDocumentExtensions = new Set([
  "pdf", "docx", "md", "txt", "json",
  "png", "jpg", "jpeg", "webp", "bmp", "tif", "tiff",
  "csv", "xlsx", "pptx", "html", "htm", "rtf", "odt",
  "doc",
]);
const candidateMultimodalExtensions = new Set([
  "pdf", "docx", "png", "jpg", "jpeg", "webp", "bmp", "tif", "tiff",
  "csv", "xlsx", "pptx", "html", "htm", "rtf", "odt",
  "doc",
]);
const candidateDocumentMaxBytes = 20 * 1024 * 1024;
const candidateDocumentBatchLimit = 20;

interface DocumentUploadFailure {
  name: string;
  reason: string;
}

interface DocumentUploadProgress {
  active: boolean;
  completed: number;
  total: number;
  currentFile: string;
  created: string[];
  existing: string[];
  failed: DocumentUploadFailure[];
}

function CandidateEvidenceWorkspace({
  snapshot,
  live,
  onSnapshot,
  notify,
}: {
  snapshot: WorkspaceSnapshot;
  live: boolean;
  onSnapshot: (value: WorkspaceSnapshot) => void;
  notify: Notify;
}) {
  const documents = snapshot.candidateDocuments ?? [];
  const bundles = snapshot.candidateEvidence ?? [];
  const [activeEvidenceSection, setActiveEvidenceSection] = useState<"documents" | "evidence">("documents");
  const [statusFilter, setStatusFilter] = useState("all");
  const filteredBundles = useMemo(
    () => bundles.filter((item) => statusFilter === "all" || item.record.status === statusFilter),
    [bundles, statusFilter],
  );
  const [selectedId, setSelectedId] = useState(bundles[0]?.record.evidence_id ?? "");
  const selected = bundles.find((item) => item.record.evidence_id === selectedId);
  const publicationDraftsForBatchConfirmation = useMemo(() => {
    const byTitle = new Map<string, CandidateEvidenceBundle>();
    bundles.forEach((item) => {
      if (item.record.status !== "draft" || item.record.evidence_type !== "publication") return;
      const key = item.record.title.trim().toLocaleLowerCase();
      if (!key) return;
      const current = byTitle.get(key);
      if (
        !current
        || item.claims.length > current.claims.length
        || (
          item.claims.length === current.claims.length
          && item.record.version > current.record.version
        )
      ) {
        byTitle.set(key, item);
      }
    });
    return Array.from(byTitle.values()).sort((left, right) =>
      left.record.title.localeCompare(right.record.title, "zh-CN"),
    );
  }, [bundles]);
  const projectDraftsForBatchConfirmation = useMemo(
    () => bundles
      .filter((item) => item.record.status === "draft" && item.record.evidence_type === "project")
      .sort((left, right) => left.record.title.localeCompare(right.record.title, "zh-CN")),
    [bundles],
  );
  const [draft, setDraft] = useState<EvidenceEditorDraft | null>(() => selected ? evidenceEditorDraft(selected) : null);
  const [dirty, setDirty] = useState(false);
  const [busy, setBusy] = useState("");
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [confirmationChecked, setConfirmationChecked] = useState(false);
  const [rejectOpen, setRejectOpen] = useState(false);
  const [rejectionReason, setRejectionReason] = useState("");
  const [uploadProgress, setUploadProgress] = useState<DocumentUploadProgress | null>(null);
  const [dropActive, setDropActive] = useState(false);
  const [docxEmbeddedImageOcr, setDocxEmbeddedImageOcr] = useState(false);
  const fileInput = useRef<HTMLInputElement>(null);
  const dropDepth = useRef(0);
  const operationBusy = useRef(false);

  useEffect(() => {
    if (!filteredBundles.some((item) => item.record.evidence_id === selectedId)) {
      setSelectedId(filteredBundles[0]?.record.evidence_id ?? "");
    }
  }, [filteredBundles, selectedId]);

  useEffect(() => {
    setDraft(selected ? evidenceEditorDraft(selected) : null);
    setDirty(false);
    setConfirmOpen(false);
    setConfirmationChecked(false);
    setRejectOpen(false);
    setRejectionReason("");
  }, [selected?.record.evidence_id, selected?.record.version]);

  const mutate = async (label: string, operation: () => Promise<WorkspaceSnapshot>, success: string) => {
    if (operationBusy.current) {
      notify("另一项资料操作正在进行，请等待完成。", "info");
      return;
    }
    if (!live) {
      notify(`演示模式已验证“${label}”入口；真实工作区才会保存本地变更。`, "info");
      return;
    }
    operationBusy.current = true;
    setBusy(label);
    try {
      onSnapshot(await operation());
      notify(success);
    } catch (value) {
      notify(value instanceof Error ? value.message : `${label}失败`, "error");
    } finally {
      operationBusy.current = false;
      setBusy("");
    }
  };

  const importDocuments = async (files: File[]) => {
    if (!files.length) return;
    if (operationBusy.current) {
      notify("另一项资料操作正在进行，请等待完成后再添加。", "info");
      return;
    }
    if (files.length > candidateDocumentBatchLimit) {
      setUploadProgress({
        active: false,
        completed: files.length,
        total: files.length,
        currentFile: "",
        created: [],
        existing: [],
        failed: files.map((file) => ({
          name: file.name,
          reason: `一次最多 ${candidateDocumentBatchLimit} 个，本批未上传`,
        })),
      });
      notify(`一次最多添加 ${candidateDocumentBatchLimit} 个文件，请分批选择。`, "error");
      return;
    }
    if (!live) {
      notify(`演示模式已识别 ${files.length} 个文件，但不会上传或写入资料保险箱。`, "info");
      return;
    }

    const accepted: File[] = [];
    const failed: DocumentUploadFailure[] = [];
    files.forEach((file) => {
      const extension = file.name.includes(".") ? file.name.split(".").pop()?.toLowerCase() ?? "" : "";
      if (!candidateDocumentExtensions.has(extension)) {
        failed.push({ name: file.name, reason: "格式不支持" });
      } else if (file.size > candidateDocumentMaxBytes) {
        failed.push({ name: file.name, reason: "超过 20MB" });
      } else {
        accepted.push(file);
      }
    });

    const created: string[] = [];
    const existing: string[] = [];
    let completed = failed.length;
    operationBusy.current = true;
    setBusy("批量导入资料");
    setUploadProgress({
      active: accepted.length > 0,
      completed,
      total: files.length,
      currentFile: accepted[0]?.name ?? "",
      created: [],
      existing: [],
      failed: [...failed],
    });

    try {
      for (const file of accepted) {
        setUploadProgress({
          active: true,
          completed,
          total: files.length,
          currentFile: file.name,
          created: [...created],
          existing: [...existing],
          failed: [...failed],
        });
        try {
          const extension = file.name.includes(".")
            ? file.name.split(".").pop()?.toLowerCase() ?? ""
            : "";
          if (candidateMultimodalExtensions.has(extension)) {
            const result = await importCandidateMultimodalDocument(file, {
              enableOcr: true,
              docxEmbeddedImageOcr: extension === "docx" && docxEmbeddedImageOcr,
              enableLegacyDocConversion: extension === "doc",
              enableVisualAnalysis: false,
            });
            (result.data.created ? created : existing).push(file.name);
            onSnapshot(result.workspace);
          } else {
            const result = await importCandidateDocument(file);
            (result.created ? created : existing).push(file.name);
            onSnapshot(result.workspace);
          }
        } catch (value) {
          failed.push({
            name: file.name,
            reason: value instanceof Error ? value.message : "上传失败",
          });
        }
        completed += 1;
        setUploadProgress({
          active: completed < files.length,
          completed,
          total: files.length,
          currentFile: "",
          created: [...created],
          existing: [...existing],
          failed: [...failed],
        });
      }
    } finally {
      operationBusy.current = false;
      setBusy("");
    }

    const processed = created.length + existing.length;
    notify(
      failed.length
        ? `资料处理完成：新增 ${created.length} 个，复用已有 ${existing.length} 个，失败 ${failed.length} 个。`
        : `资料处理成功：新增 ${created.length} 个，复用已有 ${existing.length} 个。新增资料默认未授权，已有资料保留原授权状态。`,
      failed.length ? "info" : "success",
    );
    if (!processed && !failed.length) {
      notify("没有可处理的资料。", "info");
    }
  };

  const handleDocumentDrop = (event: DragEvent<HTMLElement>) => {
    event.preventDefault();
    event.stopPropagation();
    dropDepth.current = 0;
    setDropActive(false);
    if (!Array.from(event.dataTransfer.types).includes("Files")) return;
    if (operationBusy.current) {
      notify("当前操作尚未完成，本次拖入未处理，请稍后重试。", "info");
      return;
    }
    void importDocuments(Array.from(event.dataTransfer.files));
  };

  const updateRecord = (field: Exclude<keyof EvidenceEditorDraft, "claims">, value: string) => {
    setDraft((current) => current ? { ...current, [field]: value } : current);
    setDirty(true);
    setConfirmOpen(false);
    setConfirmationChecked(false);
  };

  const updateClaim = (
    index: number,
    field: "claim_type" | "statement" | "skills" | "tags" | "metrics" | "source_reference",
    value: string,
  ) => {
    setDraft((current) => {
      if (!current) return current;
      const claims = current.claims.map((claim, claimIndex) => {
        if (claimIndex !== index) return claim;
        if (field === "skills" || field === "tags" || field === "metrics") {
          return { ...claim, [field]: parseList(value) };
        }
        return { ...claim, [field]: value };
      });
      return { ...current, claims };
    });
    setDirty(true);
    setConfirmOpen(false);
    setConfirmationChecked(false);
  };

  const toggleClaimScope = (index: number, scope: string) => {
    if (scope === "analysis") return;
    setDraft((current) => {
      if (!current) return current;
      const claims = current.claims.map((claim, claimIndex) => {
        if (claimIndex !== index) return claim;
        const useScopes = claim.use_scopes.includes(scope)
          ? claim.use_scopes.filter((item) => item !== scope)
          : [...claim.use_scopes, scope];
        return { ...claim, use_scopes: Array.from(new Set(["analysis", ...useScopes])) };
      });
      return { ...current, claims };
    });
    setDirty(true);
    setConfirmOpen(false);
    setConfirmationChecked(false);
  };

  const addClaim = () => {
    if (!selected) return;
    const now = new Date().toISOString();
    setDraft((current) => current ? {
      ...current,
      claims: [...current.claims, {
        claim_id: "",
        evidence_id: selected.record.evidence_id,
        claim_type: "other",
        statement: "",
        canonical_name: "",
        skills: [],
        tags: [],
        metrics: [],
        source_reference: "",
        use_scopes: ["analysis"],
        status: "draft",
        rejection_reason: "",
        version: 1,
        created_at: now,
        updated_at: now,
        confirmed_at: "",
        rejected_at: "",
      }],
    } : current);
    setDirty(true);
  };

  const removeClaim = (index: number) => {
    setDraft((current) => current ? {
      ...current,
      claims: current.claims.filter((_claim, claimIndex) => claimIndex !== index),
    } : current);
    setDirty(true);
    setConfirmOpen(false);
    setConfirmationChecked(false);
  };

  const saveDraft = async () => {
    if (!selected || !draft) return;
    if (!draft.title.trim()) {
      notify("证据标题不能为空。", "error");
      return;
    }
    if (!draft.claims.length || draft.claims.some((claim) => !claim.statement.trim())) {
      notify("每条原子声明都需要填写完整；证据至少包含一条声明。", "error");
      return;
    }
    await mutate(
      "保存证据草稿",
      () => saveCandidateEvidenceDraft(selected.record.evidence_id, {
        expectedVersion: selected.record.version,
        evidenceType: draft.evidenceType,
        title: draft.title.trim(),
        objective: draft.objective.trim(),
        responsibilities: parseList(draft.responsibilities),
        technicalStack: parseList(draft.technicalStack),
        challenges: parseList(draft.challenges),
        actions: parseList(draft.actions),
        verifiableResults: parseList(draft.verifiableResults),
        retrospective: draft.retrospective.trim(),
        sourceReferences: parseList(draft.sourceReferences),
        claims: draft.claims.map((claim) => ({
          ...claim,
          statement: claim.statement.trim(),
          source_reference: claim.source_reference.trim(),
          use_scopes: Array.from(new Set(["analysis", ...claim.use_scopes])),
        })),
      }),
      "证据草稿已保存；它仍不会进入简历或 HR 沟通。",
    );
  };

  const confirmEvidence = async () => {
    if (!selected || !confirmationChecked) return;
    if (dirty) {
      notify("用途或内容仍有未保存修改，请先保存草稿再进入二次确认。", "error");
      return;
    }
    await mutate(
      "确认候选人证据",
      () => confirmCandidateEvidence(selected.record.evidence_id, selected.record.version),
      "证据已由本人确认；每条声明只会用于其单独勾选的用途。",
    );
  };

  const rejectEvidence = async () => {
    if (!selected || rejectionReason.trim().length < 2) {
      notify("请填写具体拒绝原因。", "error");
      return;
    }
    await mutate(
      "拒绝候选人证据",
      () => rejectCandidateEvidence(
        selected.record.evidence_id,
        selected.record.version,
        rejectionReason.trim(),
      ),
      "该证据及其声明已拒绝，不会进入任何候选人输出。",
    );
  };

  const confirmPublicationEvidenceBatch = async () => {
    if (!publicationDraftsForBatchConfirmation.length) return;
    if (operationBusy.current) {
      notify("另一项资料操作正在进行，请等待完成。", "info");
      return;
    }
    if (!live) {
      notify("演示模式只验证批量确认入口，不会修改候选人事实。", "info");
      return;
    }
    const titles = publicationDraftsForBatchConfirmation
      .map((item) => `· ${item.record.title}`)
      .join("\n");
    if (!window.confirm(
      `确认以下 ${publicationDraftsForBatchConfirmation.length} 篇论文均属于本人，并按草稿中已勾选的用途启用？\n\n${titles}\n\n本操作只确认署名、论文主题和草稿中已有的边界表述；不会自动确认具体代码、实验分工或当前熟练度。`,
    )) return;

    operationBusy.current = true;
    setBusy("批量确认论文证据");
    let nextSnapshot = snapshot;
    let completed = 0;
    try {
      for (const item of publicationDraftsForBatchConfirmation) {
        nextSnapshot = await confirmCandidateEvidence(
          item.record.evidence_id,
          item.record.version,
        );
        completed += 1;
      }
      onSnapshot(nextSnapshot);
      notify(`已确认 ${completed} 篇论文证据；具体个人分工和当前熟练度仍按原边界保留。`);
    } catch (value) {
      onSnapshot(nextSnapshot);
      notify(
        value instanceof Error
          ? `已确认 ${completed} 篇，随后停止：${value.message}`
          : `已确认 ${completed} 篇，剩余项目未完成。`,
        "error",
      );
    } finally {
      operationBusy.current = false;
      setBusy("");
    }
  };

  const confirmProjectEvidenceBatch = async () => {
    if (!projectDraftsForBatchConfirmation.length) return;
    if (operationBusy.current) {
      notify("另一项资料操作正在进行，请等待完成。", "info");
      return;
    }
    if (!live) {
      notify("演示模式只验证批量确认入口，不会修改候选人事实。", "info");
      return;
    }
    const titles = projectDraftsForBatchConfirmation
      .map((item) => `· ${item.record.title}`)
      .join("\n");
    if (!window.confirm(
      `确认本人实际参与以下 ${projectDraftsForBatchConfirmation.length} 个项目，并认可草稿中现有的职责、技术栈、行动、结果和用途边界？\n\n${titles}\n\n本操作不会把整个系统的全部能力自动归因于个人，也不会把未写入草稿或未经验证的实现、指标和熟练度追加为事实。`,
    )) return;

    operationBusy.current = true;
    setBusy("批量确认项目证据");
    let nextSnapshot = snapshot;
    let completed = 0;
    try {
      for (const item of projectDraftsForBatchConfirmation) {
        nextSnapshot = await confirmCandidateEvidence(
          item.record.evidence_id,
          item.record.version,
        );
        completed += 1;
      }
      onSnapshot(nextSnapshot);
      notify(`已确认 ${completed} 个项目证据；系统将按每条声明已勾选的用途使用。`);
    } catch (value) {
      onSnapshot(nextSnapshot);
      notify(
        value instanceof Error
          ? `已确认 ${completed} 个，随后停止：${value.message}`
          : `已确认 ${completed} 个，剩余项目未完成。`,
        "error",
      );
    } finally {
      operationBusy.current = false;
      setBusy("");
    }
  };

  const editable = selected?.record.status === "draft";
  const resumeClaimCount = draft?.claims.filter((claim) => claim.use_scopes.includes("resume")).length ?? 0;
  const recruiterClaimCount = draft?.claims.filter((claim) => claim.use_scopes.includes("recruiter_chat")).length ?? 0;
  const confirmedCount = bundles.filter((item) => item.record.status === "user_confirmed").length;
  const draftCount = bundles.filter((item) => item.record.status === "draft").length;

  return <div className="page evidence-page">
    <PageHeader
      eyebrow="资料来源与事实边界"
      title="资料与能力证据"
      description="资料只是来源，原子声明才是可使用的事实。导入、授权、核对用途和本人确认是四个独立步骤。"
      action={<>
        <input
          ref={fileInput}
          className="hidden-file-input"
          type="file"
          multiple
          accept=".txt,.md,.json,.doc,.docx,.pdf,.png,.jpg,.jpeg,.webp,.bmp,.tif,.tiff,.csv,.xlsx,.pptx,.html,.htm,.rtf,.odt"
          onChange={(event) => {
            const files = Array.from(event.target.files ?? []);
            if (files.length) void importDocuments(files);
            event.target.value = "";
          }}
        />
        <button className="primary" disabled={Boolean(busy)} onClick={() => { setActiveEvidenceSection("documents"); fileInput.current?.click(); }}>
          <FileUp size={16} /> {busy === "批量导入资料" ? "正在添加…" : "批量添加资料"}
        </button>
      </>}
    />
    <section className="evidence-safety-banner">
      <ShieldCheck size={22} />
      <div><strong>草稿不会进入简历，也不会提供给 HR</strong><p>“简历”和“HR 沟通”是每条声明的独立用途开关；授权智能助手读取资料不等于授权对外使用。</p></div>
      <span>本地事实边界</span>
    </section>
    <nav className="evidence-section-tabs" role="tablist" aria-label="资料与证据分区">
      <button type="button" role="tab" aria-selected={activeEvidenceSection === "documents"} className={activeEvidenceSection === "documents" ? "active" : ""} onClick={() => setActiveEvidenceSection("documents")}><Paperclip size={16} /><span>资料库</span><small>导入、授权与文件管理</small><b>{documents.length}</b></button>
      <button type="button" role="tab" aria-selected={activeEvidenceSection === "evidence"} className={activeEvidenceSection === "evidence" ? "active" : ""} onClick={() => setActiveEvidenceSection("evidence")}><ShieldCheck size={16} /><span>能力证据</span><small>声明、用途与本人确认</small><b>{bundles.length}</b></button>
    </nav>
    {activeEvidenceSection === "evidence" && publicationDraftsForBatchConfirmation.length > 0 && <section className="evidence-confirm-panel">
      <CheckCircle2 size={23} />
      <div>
        <h3>论文署名可一次确认</h3>
        <p>同题草稿会自动选择声明更完整、版本更新的一条；确认不会扩大具体代码、实验分工或当前熟练度。</p>
        <button
          className="primary"
          disabled={Boolean(busy)}
          onClick={() => void confirmPublicationEvidenceBatch()}
        >
          <CheckCircle2 size={15} /> {busy === "批量确认论文证据"
            ? "正在确认…"
            : `一键确认 ${publicationDraftsForBatchConfirmation.length} 篇论文`}
        </button>
      </div>
    </section>}
    {activeEvidenceSection === "evidence" && projectDraftsForBatchConfirmation.length > 0 && <section className="evidence-confirm-panel">
      <CheckCircle2 size={23} />
      <div>
        <h3>项目经历可一次确认</h3>
        <p>确认后，岗位分析、简历和 HR 开场只会使用每条声明已勾选的用途；未记录的职责和结果不会自动补写。</p>
        <button
          className="primary"
          disabled={Boolean(busy)}
          onClick={() => void confirmProjectEvidenceBatch()}
        >
          <CheckCircle2 size={15} /> {busy === "批量确认项目证据"
            ? "正在确认…"
            : `一键确认 ${projectDraftsForBatchConfirmation.length} 个项目`}
        </button>
      </div>
    </section>}
    <section className="evidence-metrics">
      <article><Paperclip size={20} /><span><strong>{documents.length}</strong><small>已导入资料</small></span></article>
      <article><LockKeyhole size={20} /><span><strong>{documents.filter((item) => !item.codex_access_granted).length}</strong><small>保持未授权</small></span></article>
      <article><Clock3 size={20} /><span><strong>{draftCount}</strong><small>草稿待本人核对</small></span></article>
      <article><CheckCircle2 size={20} /><span><strong>{confirmedCount}</strong><small>本人已确认</small></span></article>
    </section>

    {activeEvidenceSection === "documents" && <CandidateDocumentVault
      snapshot={snapshot}
      live={live}
      busy={Boolean(busy)}
      onSnapshot={onSnapshot}
      onBusyChange={setBusy}
      notify={notify}
    >
      <section
        className={`vault-upload-zone ${dropActive ? "drag-active" : ""} ${busy === "批量导入资料" ? "uploading" : ""}`}
        role="region"
        aria-label="添加资料到资料保险箱"
        aria-disabled={Boolean(busy)}
        onDragEnter={(event) => {
          event.preventDefault();
          event.stopPropagation();
          if (!Array.from(event.dataTransfer.types).includes("Files")) return;
          if (!busy) {
            dropDepth.current += 1;
            setDropActive(true);
          }
        }}
        onDragOver={(event) => {
          event.preventDefault();
          event.stopPropagation();
          if (!Array.from(event.dataTransfer.types).includes("Files")) return;
          event.dataTransfer.dropEffect = "copy";
          if (!busy) setDropActive(true);
        }}
        onDragLeave={(event) => {
          event.preventDefault();
          event.stopPropagation();
          dropDepth.current = Math.max(0, dropDepth.current - 1);
          if (dropDepth.current === 0) setDropActive(false);
        }}
        onDrop={handleDocumentDrop}
      >
        <div className="vault-upload-icon"><FileUp size={24} /></div>
        <div className="vault-upload-copy">
          <strong>{dropActive ? "松开即可添加到保险箱" : "拖拽资料到这里，或自行选择文件"}</strong>
          <small>支持图片、扫描 PDF、DOCX、CSV/XLSX、PPTX、HTML、RTF、ODT 与常规文本；旧版 DOC 仅使用已配置的安全本地转换器；单个不超过 20MB</small>
          <em><LockKeyhole size={12} /> 添加后默认未授权，不会自动提供给智能助手或 HR</em>
          <label className="vault-docx-ocr-option">
            <input
              type="checkbox"
              checked={docxEmbeddedImageOcr}
              onChange={(event) => setDocxEmbeddedImageOcr(event.target.checked)}
            />
            <span>对 DOCX 内嵌图片执行本地 OCR（可选）</span>
          </label>
        </div>
        <button
          className="primary vault-upload-button"
          type="button"
          disabled={Boolean(busy)}
          onClick={(event) => {
            event.stopPropagation();
            fileInput.current?.click();
          }}
        >
          <FileUp size={15} /> {busy === "批量导入资料" ? "正在添加…" : "添加资料"}
        </button>
      </section>
      {uploadProgress && <section
        className={`vault-upload-progress ${uploadProgress.active ? "active" : "complete"}`}
        role="status"
        aria-live="polite"
        aria-atomic="true"
      >
        <header>
          <div>
            <strong>{uploadProgress.active ? "正在添加资料" : "本批资料处理完成"}</strong>
            <small>
              {uploadProgress.active && uploadProgress.currentFile
                ? `当前：${uploadProgress.currentFile}`
                : `新增 ${uploadProgress.created.length} 个 · 已有 ${uploadProgress.existing.length} 个 · 失败 ${uploadProgress.failed.length} 个`}
            </small>
          </div>
          <span>{uploadProgress.completed} / {uploadProgress.total}</span>
        </header>
        <div
          className="vault-progress-track"
          role="progressbar"
          aria-label="资料处理进度"
          aria-valuemin={0}
          aria-valuemax={uploadProgress.total}
          aria-valuenow={uploadProgress.completed}
        >
          <i style={{ width: `${uploadProgress.total ? (uploadProgress.completed / uploadProgress.total) * 100 : 0}%` }} />
        </div>
        {!uploadProgress.active && uploadProgress.created.length > 0 && <p className="vault-upload-success">
          <CheckCircle2 size={14} /> 新增 {uploadProgress.created.length} 个文件，默认未授权
        </p>}
        {!uploadProgress.active && uploadProgress.existing.length > 0 && <p className="vault-upload-existing">
          <Paperclip size={14} /> {uploadProgress.existing.length} 个重复文件复用已有记录，并保留原授权状态
        </p>}
        {uploadProgress.failed.length > 0 && <div className="vault-upload-failures">
          {uploadProgress.failed.map((failure, index) => <p key={`${failure.name}-${index}`}>
            <XCircle size={13} /><span><strong>{failure.name}</strong><small>{failure.reason}</small></span>
          </p>)}
        </div>}
      </section>}
    </CandidateDocumentVault>}

    {activeEvidenceSection === "evidence" && <><section className="evidence-toolbar">
      <div><Filter size={15} /><span>证据状态</span>{[
        ["all", "全部"],
        ["draft", "待核对"],
        ["user_confirmed", "已确认"],
        ["rejected", "已拒绝"],
      ].map(([value, label]) => <button className={statusFilter === value ? "active" : ""} key={value} onClick={() => setStatusFilter(value)}>
        {label} <b>{value === "all" ? bundles.length : bundles.filter((item) => item.record.status === value).length}</b>
      </button>)}</div>
      <small>确认采用乐观版本校验；页面过期时会要求刷新，避免覆盖其他修改。</small>
    </section>

    <section className="evidence-workbench">
      <aside className="panel evidence-record-list">
        <div className="panel-title"><div><span>证据记录</span><small>{filteredBundles.length} 条符合筛选</small></div></div>
        {filteredBundles.map((item) => <button
          className={item.record.evidence_id === selectedId ? "selected" : ""}
          key={item.record.evidence_id}
          onClick={() => setSelectedId(item.record.evidence_id)}
        >
          <span className={`evidence-status-dot ${item.record.status}`} />
          <span><strong>{item.record.title}</strong><small>{evidenceTypeLabels[item.record.evidence_type] || item.record.evidence_type} · 第 {item.record.version} 版</small></span>
          <em className={`evidence-state ${item.record.status}`}>{evidenceStatusLabels[item.record.status] || item.record.status}</em>
        </button>)}
        {!filteredBundles.length && <div className="evidence-empty compact"><FileText size={24} /><strong>这个状态下没有证据</strong><p>授权资料后，智能助手可以提交证据草稿，但不能替你确认。</p></div>}
      </aside>

      <main className="panel evidence-editor">
        {selected && draft ? <>
          <header className="evidence-editor-header">
            <div><span>{evidenceTypeLabels[selected.record.evidence_type] || selected.record.evidence_type}</span><h2>{selected.record.title}</h2><small>记录第 {selected.record.version} 版 · {evidenceStatusLabels[selected.record.status] || selected.record.status}</small></div>
            <em className={`evidence-state ${selected.record.status}`}>{evidenceStatusLabels[selected.record.status] || selected.record.status}</em>
          </header>
          {selected.record.status === "rejected" && <div className="rejected-note"><XCircle size={17} /><span><strong>拒绝原因</strong><small>{selected.record.rejection_reason}</small></span></div>}
          <section className="evidence-record-fields">
            <label><span>证据类型</span><select disabled={!editable} value={draft.evidenceType} onChange={(event) => updateRecord("evidenceType", event.target.value)}>{Object.entries(evidenceTypeLabels).map(([value, label]) => <option value={value} key={value}>{label}</option>)}</select></label>
            <label className="wide"><span>标题</span><input disabled={!editable} value={draft.title} onChange={(event) => updateRecord("title", event.target.value)} /></label>
            <label className="wide"><span>目标 / 背景</span><textarea disabled={!editable} rows={3} value={draft.objective} onChange={(event) => updateRecord("objective", event.target.value)} /></label>
            <label><span>本人职责</span><textarea disabled={!editable} rows={4} value={draft.responsibilities} onChange={(event) => updateRecord("responsibilities", event.target.value)} /></label>
            <label><span>技术栈</span><textarea disabled={!editable} rows={4} value={draft.technicalStack} onChange={(event) => updateRecord("technicalStack", event.target.value)} /></label>
            <label><span>难点</span><textarea disabled={!editable} rows={4} value={draft.challenges} onChange={(event) => updateRecord("challenges", event.target.value)} /></label>
            <label><span>关键行动</span><textarea disabled={!editable} rows={4} value={draft.actions} onChange={(event) => updateRecord("actions", event.target.value)} /></label>
            <label className="wide"><span>可验证结果</span><textarea disabled={!editable} rows={3} value={draft.verifiableResults} onChange={(event) => updateRecord("verifiableResults", event.target.value)} /></label>
            <label className="wide"><span>复盘 / 边界</span><textarea disabled={!editable} rows={3} value={draft.retrospective} onChange={(event) => updateRecord("retrospective", event.target.value)} /></label>
          </section>
          <section className="source-anchor-box">
            <div><Paperclip size={16} /><span><strong>记录级来源锚点</strong><small>每行一个文档、页码、段落或可验证路径</small></span></div>
            {editable
              ? <textarea rows={3} value={draft.sourceReferences} onChange={(event) => updateRecord("sourceReferences", event.target.value)} placeholder="document:paper_1#page=3" />
              : <div className="source-anchor-list">{selected.record.source_references.map((source) => <code key={source}>{source}</code>)}</div>}
          </section>

          <section className="atomic-claims">
            <header><div><span>原子声明</span><small>每条事实单独设置用途；“简历”和“HR 沟通”互不联动</small></div>{editable && <button onClick={addClaim}>＋ 添加声明</button>}</header>
            {draft.claims.map((claim, index) => <article className="claim-editor-card" key={claim.claim_id || `new-${index}`}>
              <div className="claim-number">
                <span>{index + 1}</span>
                {editable && draft.claims.length > 1 && <button type="button" onClick={() => removeClaim(index)}>移除</button>}
              </div>
              <div className="claim-main">
                <div className="claim-row">
                  <label><span>声明类型</span><select disabled={!editable} value={claim.claim_type} onChange={(event) => updateClaim(index, "claim_type", event.target.value)}>{Object.entries(claimTypeLabels).map(([value, label]) => <option value={value} key={value}>{label}</option>)}</select></label>
                  <label className="claim-statement"><span>可核对陈述</span><textarea disabled={!editable} rows={2} value={claim.statement} onChange={(event) => updateClaim(index, "statement", event.target.value)} /></label>
                </div>
                <div className="claim-meta-grid">
                  <label><span>技能</span><input disabled={!editable} value={listText(claim.skills)} onChange={(event) => updateClaim(index, "skills", event.target.value)} /></label>
                  <label><span>标签</span><input disabled={!editable} value={listText(claim.tags)} onChange={(event) => updateClaim(index, "tags", event.target.value)} /></label>
                  <label><span>指标 / 可验证结果</span><input disabled={!editable} value={listText(claim.metrics)} onChange={(event) => updateClaim(index, "metrics", event.target.value)} /></label>
                </div>
                <label className="claim-source"><span>声明来源锚点</span><input disabled={!editable} value={claim.source_reference} onChange={(event) => updateClaim(index, "source_reference", event.target.value)} placeholder="document:paper_1#page=3" /></label>
                <div className="claim-scope-editor">
                  <div><strong>允许用途</strong><small>内部分析始终保留；其余三项必须分别决定</small></div>
                  {["analysis", "resume", "recruiter_chat", "interview"].map((scope) => <label className={claim.use_scopes.includes(scope) ? "checked" : ""} key={scope}>
                    <input
                      type="checkbox"
                      disabled={!editable || scope === "analysis"}
                      checked={claim.use_scopes.includes(scope)}
                      onChange={() => toggleClaimScope(index, scope)}
                    />
                    <span>{evidenceScopeLabels[scope]}</span>
                    {(scope === "resume" || scope === "recruiter_chat") && <small>{scope === "resume" ? "可写入简历" : "可用于回复 HR"}</small>}
                  </label>)}
                </div>
              </div>
            </article>)}
          </section>

          {editable && <footer className="evidence-editor-actions">
            <button className="secondary" disabled={Boolean(busy)} onClick={() => void saveDraft()}><Save size={15} /> {busy === "保存证据草稿" ? "正在保存…" : "保存草稿"}</button>
            <span className={dirty ? "unsaved" : ""}>{dirty ? "有未保存修改；保存后才能确认。" : "保存后仍是草稿，不进入任何对外输出。"}</span>
            <button className="danger-subtle" disabled={Boolean(busy)} onClick={() => { setRejectOpen(true); setConfirmOpen(false); }}>拒绝这条证据</button>
            <button className="primary" disabled={Boolean(busy) || dirty} onClick={() => { setConfirmOpen(true); setRejectOpen(false); setConfirmationChecked(false); }}>{dirty ? "请先保存草稿" : "进入二次确认"}</button>
          </footer>}

          {confirmOpen && editable && <section className="evidence-confirm-panel">
            <ShieldCheck size={23} />
            <div>
              <h3>第二步：确认记录事实与每条声明用途</h3>
              <p>本次将确认 {draft.claims.length} 条声明，其中 {resumeClaimCount} 条允许进入简历，{recruiterClaimCount} 条允许用于 HR 沟通。两个用途彼此独立。</p>
              <label><input type="checkbox" checked={confirmationChecked} onChange={(event) => setConfirmationChecked(event.target.checked)} /><span>我已逐条核对陈述、来源锚点和用途，并确认没有把待学习内容或推测当作本人事实。</span></label>
              <button className="primary" disabled={!confirmationChecked || Boolean(busy)} onClick={() => void confirmEvidence()}>
                <CheckCircle2 size={15} /> {busy === "确认候选人证据" ? "正在确认…" : "二次确认并启用所选用途"}
              </button>
            </div>
          </section>}

          {rejectOpen && editable && <section className="evidence-reject-panel">
            <XCircle size={22} />
            <div><h3>拒绝证据草稿</h3><p>请记录为什么不采用，便于后续审计和重新整理。</p><textarea rows={3} value={rejectionReason} onChange={(event) => setRejectionReason(event.target.value)} placeholder="例如：贡献范围表述过强，需要重新核对论文原文和作者分工。" /><button className="danger" disabled={Boolean(busy) || rejectionReason.trim().length < 2} onClick={() => void rejectEvidence()}>{busy === "拒绝候选人证据" ? "正在拒绝…" : "确认拒绝并记录原因"}</button></div>
          </section>}
        </> : <div className="evidence-empty editor"><FileText size={34} /><strong>选择一条证据记录</strong><p>这里会展示记录背景、原子声明、来源锚点和每条声明的独立用途。</p></div>}
      </main>
    </section></>}
  </div>;
}

const candidatePipelineStages = ["ready", "applied", "hr_chat", "written_test", "interview", "offer"];
const candidateDefaultSort: CandidateJobSortItem[] = [{ field: "totalScore", direction: "desc", unknowns: "last" }];

function candidateInitialFilters(pipeline: boolean): CandidateJobQueryFilters {
  return {
    unknownPolicy: "include",
    ...(pipeline ? { applicationStages: candidatePipelineStages } : {}),
  };
}

function candidateRange(low: number | null, high: number | null, suffix: string) {
  if (low === null || high === null) return "未知";
  return low === high ? `${low}${suffix}` : `${low}–${high}${suffix}`;
}

function candidateRecordText(record: Record<string, unknown>, keys: string[], fallback: string) {
  for (const key of keys) {
    const value = record[key];
    if (typeof value === "string" && value.trim()) return value;
  }
  return fallback;
}

const candidateStateLabels: Record<string, string> = {
  unknown: "未知",
  not_configured: "未配置",
  preferred: "符合偏好",
  outside_preference: "偏好外",
  remote_unrestricted: "远程不限地点",
  hard_mismatch: "硬约束不符",
  today: "今日活跃",
  within_3_days: "3日内活跃",
  within_7_days: "7日内活跃",
  within_30_days: "30日内活跃",
  older: "超过30日",
  replied: "HR 已回复",
  awaiting_reply: "等待 HR 回复",
  hr_contacted_first: "HR 主动联系",
  not_contacted: "尚未联系",
  current: "当前",
  stale: "已过期",
};

function candidateStateText(value: string) {
  return candidateStateLabels[value] || value || "未知";
}

function candidateSignalObservedText(record: Record<string, unknown>) {
  const raw = candidateRecordText(record, ["observedAt", "activityObservedAt", "signalUpdatedAt"], "");
  if (!raw) return "观察时间未知";
  const date = new Date(raw);
  if (Number.isNaN(date.getTime())) return `观察于 ${raw}`;
  const exact = new Intl.DateTimeFormat("zh-CN", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  }).format(date);
  const elapsedDays = Math.max(0, Math.floor((Date.now() - date.getTime()) / 86_400_000));
  const elapsed = elapsedDays === 0 ? "今天观察" : elapsedDays === 1 ? "昨天观察" : `${elapsedDays} 天前观察`;
  return `${exact}（${elapsed}）`;
}

function candidateScoreStateText(value: string | undefined, total: number | null | undefined) {
  if ((!value || value === "missing") && total !== null && total !== undefined) return "已有评分";
  if (!value || value === "missing") return "暂无评分";
  if (["stale", "legacy", "pending_refresh"].includes(value)) return "评分待刷新";
  return value === "current" ? "当前评分" : candidateStateText(value);
}

function ApplicationAutomationModeControl({
  snapshot,
  live,
  notify,
}: {
  snapshot: WorkspaceSnapshot;
  live: boolean;
  notify: Notify;
}) {
  const [workspace, setWorkspace] = useState<BossSafetyCenterWorkspace | null>(null);
  const [busy, setBusy] = useState("");
  const [workItems, setWorkItems] = useState<Array<Record<string, unknown>>>(
    snapshot.automation.workItems ?? [],
  );

  useEffect(() => {
    if (!live) return;
    const controller = new AbortController();
    void loadBossSafetyCenter(controller.signal)
      .then(setWorkspace)
      .catch((value) => notify(value instanceof Error ? value.message : "投递模式读取失败", "error"));
    return () => controller.abort();
  }, [live, notify]);

  const changeMode = async (mode: "automatic_with_review" | "full_automatic") => {
    const needsOwnerRecovery = workspace?.safety.state === "cooldown"
      || workspace?.safety.state === "manual_action_required";
    const confirmationText = needsOwnerRecovery
      ? "上一次 BOSS 页面访问结果不明确，系统已硬熔断。请先在 BOSS 官方客户端人工确认当前账号状态完全正常；确认后，本次操作会重新开放安全门。后续遇到验证或结果不明确仍会立即停止且不重试。"
      : "开启全自动后，只有通过全部事实、评分、简历、活动范围和平台安全门的岗位才会提交；遇到验证或结果不明确会立即停止且不重试。";
    if ((mode === "full_automatic" || needsOwnerRecovery) && !window.confirm(confirmationText)) return;
    if (!live) {
      notify(`演示模式：已切换为${mode === "full_automatic" ? "全自动投递" : "发送前人工核验"}。`, "info");
      return;
    }
    setBusy(mode);
    try {
      const next = await setBossApplicationAutomationMode(
        mode,
        true,
        needsOwnerRecovery
          ? "用户确认已在 BOSS 官方客户端人工检查，当前账号状态正常"
          : mode === "full_automatic"
          ? "用户明确委托系统对通过全部门槛的岗位执行全自动投递"
          : "用户选择自动准备并在发送前逐条人工核验",
      );
      setWorkspace(next);
      notify(mode === "full_automatic" ? "全自动投递已开启" : "发送前人工核验已开启", "success");
    } catch (value) {
      notify(value instanceof Error ? value.message : "投递模式切换失败", "error");
    } finally {
      setBusy("");
    }
  };

  const awaiting = workItems.filter((item) => item.status === "awaiting_human_approval");
  const approve = async (workItemId: string) => {
    setBusy(workItemId);
    try {
      const next = await approveCandidateApplicationWorkItem(workItemId);
      setWorkItems(next.automation.workItems ?? []);
      notify("当前岗位已通过最终核验，将按投递节流进入执行器。", "success");
    } catch (value) {
      notify(value instanceof Error ? value.message : "投递任务批准失败", "error");
    } finally {
      setBusy("");
    }
  };

  const mode = workspace?.applicationAutomation.mode
    ?? String(snapshot.automation.settings.executionMode || "semi_automatic");
  return <section className="panel application-automation-mode" data-mode={mode}>
    <header>
      <div><span>投递权限</span><h2>投递执行模式</h2></div>
      <small>只处理主投且通过全部门槛的岗位；BOSS 风控后立即停止。</small>
    </header>
    <div className="application-mode-options">
      <button type="button" className={mode === "full_automatic" ? "active" : ""} disabled={Boolean(busy)} onClick={() => void changeMode("full_automatic")}>
        <Bot size={18} /><span><strong>全自动投递</strong><small>无需逐条确认 · 当前委托模式</small></span>
      </button>
      <button type="button" className={mode === "automatic_with_review" ? "active" : ""} disabled={Boolean(busy)} onClick={() => void changeMode("automatic_with_review")}>
        <ShieldCheck size={18} /><span><strong>发送前人工核验</strong><small>自动准备 · 本人批准后执行</small></span>
      </button>
    </div>
    <div className="application-mode-policy">
      <span>单次最多入队 1 个</span>
      <span>投递间隔至少 {Math.round((workspace?.applicationAutomation.minimumApplicationIntervalSeconds ?? 1800) / 60)} 分钟</span>
      <span>不自动重试</span>
      <span>不自动换号</span>
      <span>后台主动查收 BOSS：关闭</span>
      <span>本地消息快照：{workspace?.applicationAutomation.passiveInboxSnapshotSyncEnabled ? "自动处理" : "关闭"}</span>
    </div>
    {awaiting.length > 0 && <div className="application-review-queue">
      <strong>等待最终核验 · {awaiting.length}</strong>
      {awaiting.map((item) => {
        const workItemId = String(item.work_item_id || "");
        const opportunityId = String(item.opportunity_id || "");
        const opportunity = snapshot.opportunities.find((value) => value.id === opportunityId);
        return <article key={workItemId}>
          <span><b>{opportunity?.company || "公司待刷新"}</b><small>{opportunity?.title || opportunityId}</small></span>
          <button type="button" disabled={Boolean(busy)} onClick={() => void approve(workItemId)}>{busy === workItemId ? "处理中…" : "核验通过并投递"}</button>
        </article>;
      })}
    </div>}
  </section>;
}

function Opportunities({
  snapshot,
  pipeline = false,
  live,
  notify,
}: {
  snapshot: WorkspaceSnapshot;
  pipeline?: boolean;
  live: boolean;
  notify: Notify;
}) {
  const initialFilters = useMemo(() => candidateInitialFilters(pipeline), [pipeline]);
  const [filters, setFilters] = useState<CandidateJobQueryFilters>(initialFilters);
  const [sort, setSort] = useState<CandidateJobSortItem[]>(candidateDefaultSort);
  const [response, setResponse] = useState<CandidateJobQueryResponse | null>(() => live
    ? null
    : candidateOpportunityQueryDemo(snapshot, initialFilters, candidateDefaultSort));
  const [queryState, setQueryState] = useState<"loading" | "ready" | "error">(live ? "loading" : "ready");
  const [queryError, setQueryError] = useState("");
  const [selectedId, setSelectedId] = useState("");
  const [drawer, setDrawer] = useState<{ item: CandidateOpportunityQueryItem; section: CandidateOpportunityDetailSection } | null>(null);
  const [company360Item, setCompany360Item] = useState<CandidateOpportunityQueryItem | null>(null);
  const [presets, setPresets] = useState<CandidateJobFilterPreset[]>([]);
  const [selectedPresetId, setSelectedPresetId] = useState("");
  const [presetBusy, setPresetBusy] = useState(false);
  const requestSequence = useRef(0);
  const notifyRef = useRef(notify);
  useEffect(() => { notifyRef.current = notify; }, [notify]);

  const runQuery = useCallback(async (
    nextFilters: CandidateJobQueryFilters,
    nextSort: CandidateJobSortItem[],
  ) => {
    const sequence = ++requestSequence.current;
    setQueryState("loading");
    setQueryError("");
    try {
      const next = live
        ? await queryCandidateJobs({ filters: nextFilters, sort: nextSort, limit: 200 })
        : candidateOpportunityQueryDemo(snapshot, nextFilters, nextSort);
      if (sequence !== requestSequence.current) return;
      setResponse(next);
      setQueryState("ready");
    } catch (value) {
      if (sequence !== requestSequence.current) return;
      setQueryState("error");
      setQueryError(value instanceof Error ? value.message : "岗位组合查询失败");
    }
  }, [live, snapshot]);

  useEffect(() => {
    setFilters(initialFilters);
    setSort(candidateDefaultSort);
    setSelectedPresetId("");
    void runQuery(initialFilters, candidateDefaultSort);
  }, [initialFilters, runQuery]);

  const refreshPresets = useCallback(async () => {
    if (!live) return;
    try {
      setPresets(await listCandidateJobFilterPresets("primary"));
    } catch (value) {
      notifyRef.current(value instanceof Error ? value.message : "筛选预设读取失败", "error");
    }
  }, [live]);

  useEffect(() => { void refreshPresets(); }, [refreshPresets]);

  const items = response?.items ?? [];
  const selectedItem = items.find((item) => item.opportunityId === selectedId) ?? items[0];
  useEffect(() => {
    if (!selectedItem) setSelectedId("");
    else if (selectedItem.opportunityId !== selectedId) setSelectedId(selectedItem.opportunityId);
  }, [selectedId, selectedItem]);

  const applyQuickLane = (lane: ApplicationLaneFilter) => {
    const next = { ...filters };
    if (lane === "all") delete next.applicationLanes;
    else next.applicationLanes = [lane];
    setFilters(next);
    setSelectedPresetId("");
    void runQuery(next, sort);
  };

  const selectPreset = (presetId: string) => {
    setSelectedPresetId(presetId);
    if (!presetId) return;
    const preset = presets.find((candidate) => candidate.presetId === presetId);
    if (!preset) return;
    setFilters(preset.query);
    setSort(preset.sort);
    void runQuery(preset.query, preset.sort);
  };

  const savePreset = async (name: string) => {
    setPresetBusy(true);
    const existing = presets.find((preset) => preset.presetId === selectedPresetId);
    const presetId = existing?.presetId ?? `candidate_${Date.now().toString(36)}`;
    try {
      if (live) {
        const saved = await saveCandidateJobFilterPreset({
          presetId,
          name,
          filters,
          sort,
          expectedVersion: existing?.version ?? 0,
        });
        setPresets((current) => [...current.filter((preset) => preset.presetId !== saved.presetId), saved].sort((a, b) => a.name.localeCompare(b.name, "zh-CN")));
        setSelectedPresetId(saved.presetId);
      } else {
        const now = new Date().toISOString();
        const saved: CandidateJobFilterPreset = {
          presetId,
          profileId: "primary",
          name,
          query: { ...filters },
          sort: sort.map((item) => ({ ...item })),
          version: (existing?.version ?? 0) + 1,
          createdAt: existing?.createdAt ?? now,
          updatedAt: now,
        };
        setPresets((current) => [...current.filter((preset) => preset.presetId !== saved.presetId), saved]);
        setSelectedPresetId(saved.presetId);
      }
      notify(live ? "筛选预设已保存到本地服务。" : "演示预设已保存到本次页面内存。", "success");
    } catch (value) {
      const code = typeof value === "object" && value && "code" in value ? String(value.code) : "";
      if (code === "job_filter_preset_conflict") {
        await refreshPresets();
        notify("预设已被其他操作更新，已刷新最新版本，请复核后再保存。", "error");
      } else {
        notify(value instanceof Error ? value.message : "筛选预设保存失败", "error");
      }
    } finally {
      setPresetBusy(false);
    }
  };

  const deletePreset = async () => {
    const existing = presets.find((preset) => preset.presetId === selectedPresetId);
    if (!existing) return;
    setPresetBusy(true);
    try {
      if (live) await deleteCandidateJobFilterPreset({ presetId: existing.presetId, expectedVersion: existing.version });
      setPresets((current) => current.filter((preset) => preset.presetId !== existing.presetId));
      setSelectedPresetId("");
      notify(live ? "筛选预设已删除。" : "演示预设已从本次页面内存删除。", "success");
    } catch (value) {
      notify(value instanceof Error ? value.message : "筛选预设删除失败", "error");
    } finally {
      setPresetBusy(false);
    }
  };

  const openBasis = (item: CandidateOpportunityQueryItem, section: CandidateOpportunityDetailSection) => {
    setDrawer({ item, section });
  };

  const openCompany360 = (item: CandidateOpportunityQueryItem) => {
    setDrawer(null);
    setCompany360Item(item);
  };

  return <div className="page candidate-opportunities-page">
    <PageHeader
      eyebrow={pipeline ? "投递流程与进展" : "岗位调研与比较"}
      title={pipeline ? "投递进度" : "岗位与企业"}
      description={pipeline ? "投递、研究和工作流三类阶段分别呈现；所有判断均可回看服务端依据。" : "用服务端投影统一比较偏好、固定与估算薪酬、通勤、研究完整度和投递策略。"}
      action={<button className="secondary" type="button" disabled={queryState === "loading"} onClick={() => void runQuery(filters, sort)}><RefreshCw className={queryState === "loading" ? "spin" : ""} size={15} />刷新结果</button>}
    />
    {pipeline
      ? <div className="stage-strip">{candidatePipelineStages.map((status) => <div key={status}><span>{statusLabels[status]}</span><strong>{items.filter((item) => item.applicationStage === status).length}</strong></div>)}</div>
      : <div className="strategy-strip" role="group" aria-label="按投递策略筛选">{([
        ["all", "全部"], ["primary", "主投"], ["stretch", "冲刺"], ["hold", "暂缓"], ["excluded", "排除"],
      ] as Array<[ApplicationLaneFilter, string]>).map(([lane, label]) => <button key={lane} type="button" className={(filters.applicationLanes?.[0] ?? "all") === lane ? "active" : ""} onClick={() => applyQuickLane(lane)}><span>{label}</span><strong>{lane === "all" ? response?.totalCount ?? 0 : items.filter((item) => item.applicationStrategy.lane === lane).length}</strong></button>)}</div>}

    <CandidateOpportunityFilterPanel
      filters={filters}
      sort={sort}
      busy={queryState === "loading"}
      matchedCount={response?.matchedCount ?? 0}
      totalCount={response?.totalCount ?? 0}
      presets={presets}
      selectedPresetId={selectedPresetId}
      presetBusy={presetBusy}
      onFiltersChange={(value) => { setFilters(value); setSelectedPresetId(""); }}
      onSortChange={(value) => { setSort(value); setSelectedPresetId(""); }}
      onApply={() => void runQuery(filters, sort)}
      onReset={() => { setFilters(initialFilters); setSort(candidateDefaultSort); setSelectedPresetId(""); void runQuery(initialFilters, candidateDefaultSort); }}
      onSelectPreset={selectPreset}
      onSavePreset={(name) => void savePreset(name)}
      onDeletePreset={() => void deletePreset()}
    />

    {response && <section className="opportunity-unknown-policy" aria-live="polite"><CircleAlert size={16} /><span><strong>未知值策略：{response.unknownSemantics.policy === "exclude" ? "排除" : response.unknownSemantics.policy === "only" ? "只看未知" : "包含"}</strong> 未知不是 0 分，也不是自动通过；排序中的未知位置独立控制。</span><em>只读查询 · 外部写入关闭</em></section>}
    {queryState === "error" && <section className="panel opportunity-query-error"><CircleAlert size={20} /><div><strong>岗位查询失败</strong><p>{queryError}</p></div><button className="secondary" type="button" onClick={() => void runQuery(filters, sort)}>重试</button></section>}
    <section className="panel table-panel candidate-opportunity-table-panel" aria-busy={queryState === "loading"}>
      {queryState === "loading" && !response && <div className="opportunity-query-loading"><RefreshCw className="spin" size={20} /><span>正在从本地服务读取岗位决策投影…</span></div>}
      {queryState === "ready" && !items.length && <div className="opportunity-query-empty"><Search size={22} /><div><strong>没有符合当前组合条件的岗位</strong><p>可调整未知值策略，或清除部分薪酬、地点和阶段条件。</p></div></div>}
      {items.length > 0 && <table><thead><tr><th>公司 / 岗位</th><th>来源 / 地点</th><th>薪酬投影</th><th>偏好判断</th><th>投递策略</th><th>评分</th><th>三类阶段</th><th>HR 信号</th><th>下一步</th></tr></thead><tbody>{items.map((item) => {
        const fixed = item.compensation.fixedAnnualCash;
        const estimated = item.compensation.estimatedTotalAnnualIncome;
        const hrName = candidateRecordText(item.hrActivity, ["recruiterName", "recruiter", "name"], "招聘者未知");
        const hrActivity = candidateRecordText(item.hrActivity, ["label", "activityLabel", "bucket", "activityBucket", "activityState"], "活跃未知");
        const rawHrActivity = candidateRecordText(item.hrActivity, ["activityText", "rawActivityText"], "");
        const replyState = candidateRecordText(item.hrActivity, ["replyLabel", "replyState"], "沟通未知");
        const signalFresh = item.hrActivity.fresh;
        const lane = item.applicationStrategy.lane;
        return <tr key={item.opportunityId} className={selectedItem?.opportunityId === item.opportunityId ? "selected-row" : ""} tabIndex={0} aria-selected={selectedItem?.opportunityId === item.opportunityId} onClick={() => setSelectedId(item.opportunityId)} onKeyDown={(event) => { if (event.key === "Enter" || event.key === " ") setSelectedId(item.opportunityId); }}>
          <td><strong>{item.companyName}</strong><small>{item.jobTitle}</small><div className="opportunity-row-actions"><button className="opportunity-open-detail" type="button" onClick={(event) => { event.stopPropagation(); openBasis(item, "summary"); }}>打开决策详情 <ChevronRight size={13} /></button><button className="company-360-row-entry" type="button" aria-label={`打开 ${item.companyName} ${item.jobTitle} 的公司全景`} onClick={(event) => { event.stopPropagation(); openCompany360(item); }}><Building2 size={13} />公司全景</button></div></td>
          <td><span className="platform-pill">{item.source || "来源未知"}</span><span className={`hiring-relationship-pill relationship-${item.hiringRelationship.riskState}`} title={item.hiringRelationship.signals.join("；") || "尚未识别到足够的用工关系证据"}>{item.hiringRelationship.label}</span><small>{item.city || "地点未知"}</small><small>{item.applicationChannel || "渠道未知"}</small></td>
          <td className="opportunity-compensation-cell"><span><b>固定</b>{candidateRange(fixed.lowWan, fixed.highWan, "万/年")}</span><span><b>估算</b>{candidateRange(estimated.lowWan, estimated.highWan, "万/年")}</span><small>{estimated.notGuaranteed ? "估算非保证" : ""} · 未量化项不计入</small></td>
          <td><span className={`preference-pill preference-${item.preferenceJudgment.state}`}>{({ meets: "符合", partial: "部分符合", mismatch: "不符合", unknown: "未知" } as Record<string, string>)[item.preferenceJudgment.state]}</span><small>{candidateStateText(item.preferenceJudgment.cityState)} · {candidateStateText(item.preferenceJudgment.employmentTypeState)}</small><small>用工关系：{candidateStateText(item.preferenceJudgment.hiringRelationshipState)}</small><button className="basis-link" type="button" aria-label={`查看 ${item.companyName} ${item.jobTitle} 的偏好判断依据`} onClick={(event) => { event.stopPropagation(); openBasis(item, "preference"); }}>查看依据</button></td>
          <td><span className={`application-lane lane-${lane}`}>{applicationLaneLabels[lane] || lane}</span><small className="lane-reason">{item.applicationStrategy.reasons[0] || "策略依据未知"}</small><button className="basis-link" type="button" aria-label={`查看 ${item.companyName} ${item.jobTitle} 的投递策略依据`} onClick={(event) => { event.stopPropagation(); openBasis(item, "preference"); }}>查看依据</button></td>
          <td className="opportunity-score-cell"><div className="opportunity-score-head"><b className="score">{item.scores.total ?? "—"}</b><span>{candidateScoreStateText(item.scoreState, item.scores.total)}</span></div><small>匹配 {item.scores.fit ?? "—"} · 薪资 {item.scores.salary ?? "—"}</small><details><summary>查看全部维度</summary><div><span>公司 {item.scores.company ?? "—"}</span><span>竞争 {item.scores.competition ?? "—"}</span><span>长期价值 {item.scores.longTerm ?? "—"}</span><span>通勤 {item.scores.commute ?? "—"}</span></div><p>“—”表示没有可靠评分，不按 0 分处理。</p></details></td>
          <td className="opportunity-stage-cell"><span><b>投递</b>{statusLabels[item.applicationStage] || item.applicationStage || "未知"}</span><span><b>研究</b>{({ missing: "缺失", partial: "部分", decision_ready: "可决策" } as Record<string, string>)[item.researchState] || item.researchState}</span><span><b>工作流</b>{workflowStageLabels[item.workflowStage] || "未知"}</span></td>
          <td className="recruiter-signal-cell"><strong>{hrName === "招聘者未知" ? "招聘联系信息待补充" : hrName}</strong><div className="recruiter-signal-badges"><span className="recruiter-activity-badge">{candidateStateText(hrActivity)}</span><span className="recruiter-reply-badge">{candidateStateText(replyState)}</span></div>{rawHrActivity && <small>平台当时显示：{rawHrActivity}</small>}<small>{candidateSignalObservedText(item.hrActivity)}</small>{signalFresh === false && <em>历史信号已保留，需要刷新</em>}<small>岗位信息 {candidateStateText(item.jdFreshnessState)}</small></td>
          <td className="opportunity-next-cell"><strong>{item.nextAction.label || "未知"}</strong><small>{item.nextAction.reason || "生成依据未知"}</small>{item.unknowns.length > 0 && <em>{item.unknowns.length} 项未知</em>}</td>
        </tr>;
      })}</tbody></table>}
    </section>
    {drawer && <CandidateOpportunityDetailDrawer item={drawer.item} initialSection={drawer.section} live={live} snapshot={snapshot} onOpenCompany360={openCompany360} onClose={() => setDrawer(null)} />}
    {company360Item && <CandidateCompany360Overlay item={company360Item} live={live} snapshot={snapshot} onClose={() => setCompany360Item(null)} />}
  </div>;
}

function Requirements({
  snapshot,
  live,
  onSnapshot,
  notify,
}: {
  snapshot: WorkspaceSnapshot;
  live: boolean;
  onSnapshot: (value: WorkspaceSnapshot) => void;
  notify: Notify;
}) {
  const groups = [["现在优先", snapshot.requirements.recommendedNow], ["中期学习", snapshot.requirements.mediumTerm], ["长期建设", snapshot.requirements.longTerm]] as Array<[string, RequirementItem[]]>;
  const all = groups.flatMap(([timeline, items]) => items.map((item) => ({ ...item, timeline })));
  const marketItems = snapshot.requirements.skillStatistics ?? [];
  const responsibilityItems = snapshot.requirements.responsibilityStatistics
    ?? snapshot.requirements.commonResponsibilities
    ?? [];
  const [selected, setSelected] = useState<(RequirementItem & { timeline: string }) | undefined>(all[0]);
  const [syncing, setSyncing] = useState(false);
  const selectSkill = (skill: string) => {
    const gapItem = all.find((item) => item.skill === skill);
    if (gapItem) {
      setSelected(gapItem);
      return;
    }
    const marketItem = marketItems.find((item) => item.skill === skill);
    if (!marketItem) return;
    setSelected({
      skill: marketItem.skill,
      learnability: marketItem.learnability,
      priorityScore: marketItem.personalLearningPriorityScore,
      jobCount: marketItem.jobCount,
      companyCount: marketItem.companyCount,
      jobFrequencyScore: marketItem.jobFrequencyScore,
      companyFrequencyScore: marketItem.companyFrequencyScore,
      importanceScore: marketItem.marketImportanceScore,
      companies: marketItem.companies,
      learningFocus: marketItem.learningFocus,
      evidence: marketItem.requirementEvidence,
      likelyInterviewQuestions: [],
      timeline: marketItem.candidateCoverageState === "covered" ? "证据已覆盖" : "市场共性",
    });
  };
  const sync = async () => {
    if (!live) {
      notify("演示模式已验证同步入口；连接本地工作区后会重新解析全部岗位说明。", "info");
      return;
    }
    setSyncing(true);
    try {
      onSnapshot(await syncRequirements());
      notify("岗位说明与要求情报已同步。");
    } catch (value) {
      notify(value instanceof Error ? value.message : "同步岗位说明失败", "error");
    } finally {
      setSyncing(false);
    }
  };
  return <div className="page">
    <PageHeader eyebrow="岗位要求与市场频次" title="企业要求情报" description="把多个企业和招聘方的要求汇总成频率、学习顺序与高概率面试问题。" action={<button className="secondary" disabled={syncing} onClick={() => void sync()}><RefreshCw size={15} /> {syncing ? "正在同步…" : "同步岗位说明"}</button>} />
    <section className="metric-grid compact">
      {[["在分析岗位", snapshot.requirements.analyzedFullTimeJobs], ["结构化要求岗位", snapshot.requirements.jobsWithStructuredRequirements], ["HR 原话", snapshot.requirements.hrMessageCount], ["覆盖率", `${Math.round(snapshot.requirements.jobsWithStructuredRequirements / Math.max(1, snapshot.requirements.analyzedFullTimeJobs) * 100)}%`]].map(([label, value]) => <article className="metric-card" key={String(label)}><span>{label}</span><strong>{value}</strong><small>{snapshot.requirements.dataWarning}</small></article>)}
    </section>
    <RequirementMarketChart
      items={marketItems}
      activeSkill={selected?.skill}
      onSelect={selectSkill}
      analyzedJobCount={snapshot.requirements.jobsWithStructuredRequirements}
      formula={snapshot.requirements.statisticsMeta?.marketImportanceFormula}
      learningFormula={snapshot.requirements.statisticsMeta?.learningPriorityFormula}
    />
    <section className="requirement-secondary-grid">
      <ResponsibilityThemeChart
        items={responsibilityItems}
        analyzedJobCount={
          snapshot.requirements.statisticsMeta?.responsibilityJobCount
          ?? snapshot.requirements.jobsWithStructuredRequirements
        }
      />
      <HardConstraintPanel items={snapshot.requirements.hardConstraints ?? []} />
    </section>
    <section className="split-view requirements-view">
      <div className="panel requirement-list">
        <div className="table-header"><span>学习顺序</span><span>高频要求</span><span>岗位</span><span>公司</span><span>频次</span><span>优先级</span></div>
        {all.map((item) => <button className={selected?.skill === item.skill ? "selected" : ""} key={item.skill} onClick={() => setSelected(item)}><span>{item.timeline}</span><strong>{item.skill}</strong><span>{item.jobCount}</span><span>{item.companyCount}</span><span>{item.jobFrequencyScore}%</span><b>{item.priorityScore}</b></button>)}
      </div>
      <aside className="panel detail-panel">
        {selected ? <><div className="detail-heading"><div><span>{selected.timeline}</span><h2>{selected.skill}</h2></div><b>{selected.priorityScore}</b></div>
          <div className="frequency-bars"><label>岗位频次 <span>{selected.jobFrequencyScore}%</span><i><b style={{ width: `${selected.jobFrequencyScore}%` }} /></i></label><label>公司频次 <span>{selected.companyFrequencyScore}%</span><i><b style={{ width: `${selected.companyFrequencyScore}%` }} /></i></label></div>
          <h3>建议学习重点</h3><p>{selected.learningFocus}</p><h3>企业证据</h3>{selected.evidence.map((v) => <p className="evidence" key={v}><CheckCircle2 size={15} />{v}</p>)}<h3>可能的面试问题</h3>{selected.likelyInterviewQuestions.map((v, i) => <p className="question" key={v}><b>{i + 1}</b>{v}</p>)}</> : <p>暂无要求数据</p>}
      </aside>
    </section>
  </div>;
}

function Resumes({
  snapshot,
  live,
  onSnapshot,
  notify,
}: {
  snapshot: WorkspaceSnapshot;
  live: boolean;
  onSnapshot: (value: WorkspaceSnapshot) => void;
  notify: Notify;
}) {
  const [selectedIndex, setSelectedIndex] = useState(0);
  const [targetOpportunityId, setTargetOpportunityId] = useState(snapshot.opportunities.find((item) => item.active)?.id ?? "");
  const [busy, setBusy] = useState("");
  const selected = snapshot.resumes[selectedIndex];
  const head = selected?.headRevision;
  const revisionId = String(head?.revision_id ?? head?.revisionId ?? "");
  const selectedDocumentOpportunityId = String(selected?.document.opportunity_id ?? "");
  const draftOpportunityId = targetOpportunityId || selectedDocumentOpportunityId;
  const draftOpportunity = snapshot.opportunities.find((item) => item.id === draftOpportunityId);
  const applicationDraft = (snapshot.applicationDrafts ?? []).find(
    (item) => item.opportunity_id === draftOpportunityId,
  );
  const applicationDraftInputsCurrent = Boolean(
    applicationDraft
      && applicationDraft.contentCurrent
      && applicationDraft.sourceCurrent
      && applicationDraft.profileCurrent
      && applicationDraft.analysisContextCurrent
      && applicationDraft.resumeRevisionCurrent,
  );
  const applicationDraftState = applicationDraft
    ? (
      applicationDraft.status === "cancelled"
        ? { className: "cancelled", label: `草稿 v${applicationDraft.version} · 已取消` }
        : applicationDraft.status === "approved"
          ? applicationDraft.approvalCurrent
            ? { className: "approved", label: `版本 v${applicationDraft.version} · 批准有效` }
            : { className: "stale", label: `版本 v${applicationDraft.version} · 原批准已失效` }
          : applicationDraftInputsCurrent
            ? { className: "current", label: `草稿 v${applicationDraft.version} · 输入有效` }
            : { className: "stale", label: `草稿 v${applicationDraft.version} · 需要重新生成` }
    )
    : undefined;
  const applicationDraftSafetyText = applicationDraft?.status === "cancelled"
    ? "该草稿已取消，本页面不会恢复或发送。"
    : applicationDraft?.status === "approved"
      ? applicationDraft.approvalCurrent
        ? "已由本人批准；本页面仍没有排队或发送入口。"
        : "原批准已失效，需要重新生成并由本人再次审核。"
      : "本地草稿，尚未批准，尚未发送。";
  const approvedBoundRevisionId = (
    selectedDocumentOpportunityId === draftOpportunityId
    && String(selected?.document.document_kind ?? "") === "job_variant"
    && String(head?.status ?? "") === "approved"
  ) ? revisionId : "";
  const selectResume = (index: number) => {
    setSelectedIndex(index);
    const opportunityId = String(
      snapshot.resumes[index]?.document.opportunity_id ?? "",
    );
    if (opportunityId) setTargetOpportunityId(opportunityId);
  };
  const selectTargetOpportunity = (opportunityId: string) => {
    setTargetOpportunityId(opportunityId);
    const matchingIndex = snapshot.resumes.findIndex(
      (item) => String(item.document.opportunity_id ?? "") === opportunityId,
    );
    if (matchingIndex >= 0) setSelectedIndex(matchingIndex);
  };
  const run = async (label: string, action: () => Promise<WorkspaceSnapshot>) => {
    if (!live) {
      notify(`演示模式已验证“${label}”入口；连接本地工作区后会写入版本库。`, "info");
      return;
    }
    setBusy(label);
    try {
      onSnapshot(await action());
      notify(`${label}已完成。`);
    } catch (value) {
      notify(value instanceof Error ? value.message : `${label}失败`, "error");
    } finally {
      setBusy("");
    }
  };
  return <div className="page">
    <PageHeader eyebrow="简历版本与岗位适配" title="简历工作室" description="事实母版、岗位专属版本、版本审核和导出都在同一个大画布中完成。" action={<><select className="action-select" value={targetOpportunityId} onChange={(event) => selectTargetOpportunity(event.target.value)}><option value="">选择目标岗位</option>{snapshot.opportunities.filter((item) => item.active).map((item) => <option key={item.id} value={item.id}>{item.company} · {item.title}</option>)}</select><button className="secondary" disabled={Boolean(busy)} onClick={() => void run("刷新事实母版", createResumeMaster)}>刷新事实母版</button><button className="primary" disabled={Boolean(busy) || !targetOpportunityId} onClick={() => void run("生成岗位版本", () => createResumeVariant(targetOpportunityId))}><Sparkles size={15} /> {busy === "生成岗位版本" ? "生成中…" : "生成岗位版本"}</button></>} />
    <section className="panel resume-document-selector" aria-label="简历文档选择">
      <div className="panel-title"><div><span>简历文档</span><small>{snapshot.resumes.length} 份 · 选择后按需读取真实 HEAD 修订</small></div></div>
      <div className="resume-document-tabs">
        {snapshot.resumes.map((item, index) => <button
          className={index === selectedIndex ? "selected" : ""}
          key={String(item.document.resume_id)}
          aria-pressed={index === selectedIndex}
          onClick={() => selectResume(index)}
        ><FileUser size={20} /><span><strong>{String(item.document.title || "未命名简历")}</strong><small>{String(item.document.document_kind)} · {item.revisionCount} 个版本</small></span><em>{String(item.headRevision?.status || "empty")}</em></button>)}
      </div>
    </section>
    <CandidateResumeTemplateStudio
      revisionId={revisionId}
      live={live}
      parentBusy={Boolean(busy)}
      onSnapshot={onSnapshot}
      notify={notify}
    />
    <section className="panel application-draft-panel">
      <header>
        <div>
          <span>投递草稿 · 仅保存在本地</span>
          <h2>岗位投递草稿与首轮话术</h2>
          <small>{draftOpportunity ? `${draftOpportunity.company} · ${draftOpportunity.title}` : "请先选择目标岗位"} · 这里不会批准、排队或发送任何外部消息</small>
        </div>
        <div>
          {applicationDraftState && <em className={applicationDraftState.className}>
            {applicationDraftState.label}
          </em>}
          <button
            className="secondary"
            disabled={Boolean(busy) || !draftOpportunityId}
            onClick={() => void run(
              "生成本地投递草稿",
              () => createApplicationDraft(draftOpportunityId, approvedBoundRevisionId),
            )}
          ><Sparkles size={15} /> {busy === "生成本地投递草稿" ? "生成中…" : "生成 / 刷新草稿"}</button>
        </div>
      </header>
      {applicationDraft ? <div className="application-draft-grid">
        <article>
          <div><MessageSquareText size={16} /><span><strong>首轮沟通话术</strong><small>以候选人事实、岗位说明与企业研究为边界</small></span></div>
          <textarea readOnly value={applicationDraft.message_draft} />
          <p><ShieldCheck size={14} /> {applicationDraftSafetyText}</p>
        </article>
        <article>
          <div><FileText size={16} /><span><strong>随岗简历文本</strong><small>{applicationDraft.resume_revision_id
            ? applicationDraft.resumeRevisionCurrent
              ? "已绑定本人批准且仍有效的岗位简历版本"
              : "绑定的岗位简历版本已经过期"
            : "基于当前事实生成的待审核文本"}</small></span></div>
          <pre>{applicationDraft.resume_markdown}</pre>
        </article>
      </div> : <div className="application-draft-empty">
        <MessageSquareText size={26} />
        <div><strong>还没有这个岗位的投递草稿</strong><p>系统会先检查岗位分析、企业研究和候选人事实；资料不足时会明确阻止生成，而不是补写未经确认的经历。</p></div>
      </div>}
    </section>
  </div>;
}

function ManualSendQuickControl({
  live,
  notify,
  onStateChange,
}: {
  live: boolean;
  notify: Notify;
  onStateChange: (effective: boolean) => void;
}) {
  const [workspace, setWorkspace] = useState<BossSafetyCenterWorkspace | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const apply = useCallback((next: BossSafetyCenterWorkspace) => {
    setWorkspace(next);
    onStateChange(next.automationMasterSwitch.effective);
  }, [onStateChange]);

  useEffect(() => {
    if (!live) return;
    const controller = new AbortController();
    void loadBossSafetyCenter(controller.signal)
      .then(apply)
      .catch((value) => {
        if (!controller.signal.aborted) {
          setError(value instanceof Error ? value.message : "自动投递总开关读取失败");
        }
      });
    return () => controller.abort();
  }, [apply, live]);

  const toggle = useCallback(async () => {
    if (!workspace) return;
    const enabled = !workspace.automationMasterSwitch.enabled;
    if (enabled && !window.confirm(
      "开启后会串行自动分析、投递和沟通。验证码、真人验证或结果不明确时立即停止，同一动作不会自动重试。",
    )) return;
    setBusy(true);
    setError("");
    try {
      const next = await setBossAutomationMasterSwitch(
        enabled,
        enabled,
        enabled ? "用户在工作台开启自动投递总开关" : "用户在工作台切换为只读模式",
      );
      apply(next);
      notify(enabled ? "自动投递总开关已开启" : "已切换为只读模式", "success");
    } catch (value) {
      const message = value instanceof Error ? value.message : "自动投递总开关更新失败";
      setError(message);
      notify(message, "error");
    } finally {
      setBusy(false);
    }
  }, [apply, notify, workspace]);

  if (!live) return null;
  return <section className="manual-send-quick panel" data-effective={workspace?.automationMasterSwitch.effective || false}>
    <div>
      {workspace?.automationMasterSwitch.effective ? <Send size={19} /> : <LockKeyhole size={19} />}
      <span>
        <strong>自动投递总开关</strong>
        <small>{workspace?.automationMasterSwitch.effective
          ? "已开启 · 串行分析、投递和沟通"
          : "只读模式 · 不投递、不交流"}</small>
      </span>
    </div>
    {error && <em>{error}</em>}
    <button
      type="button"
      role="switch"
      aria-checked={workspace?.automationMasterSwitch.enabled || false}
      disabled={busy || !workspace}
      onClick={() => void toggle()}
    >
      {busy ? "处理中…" : workspace?.automationMasterSwitch.enabled ? "关闭" : "开启"}
    </button>
  </section>;
}

function Communications({ snapshot, live, onRefresh, notify }: { snapshot: WorkspaceSnapshot; live: boolean; onRefresh: () => Promise<void>; notify: Notify }) {
  const [selectedId, setSelectedId] = useState(snapshot.conversations[0]?.conversation_id ?? "");
  const conversation = snapshot.conversations.find((item) => item.conversation_id === selectedId);
  const reply = snapshot.replies.find((item) => item.conversation_id === selectedId);
  const [draft, setDraft] = useState(reply?.reply_text ?? "");
  const [manualSendEffective, setManualSendEffective] = useState(false);
  useEffect(() => setDraft(reply?.reply_text ?? ""), [reply?.reply_id]);
  const act = async (action: "draft" | "approve" | "supersede") => {
    if (!reply) return;
    if (action === "approve" && live && !manualSendEffective) {
      notify("请先打开自动投递总开关", "error");
      return;
    }
    const labels = { draft: "草稿已保存", approve: live ? "已批准当前消息；执行器只处理这一条" : "回复已批准进入自动化队列", supersede: "已标记为无需回复" };
    if (!live) {
      notify(`演示模式：${labels[action]}；未发送任何外部消息。`, "info");
      return;
    }
    try {
      await updateReply(reply.reply_id, action, draft, {
        queueIntentId: reply.communication_queue_intent_id,
        expectedContentFingerprint: reply.approved_content_fingerprint,
      });
      await onRefresh();
      notify(labels[action]);
    } catch (value) {
      notify(value instanceof Error ? value.message : "回复操作失败", "error");
    }
  };
  if (live) {
    return <div className="page full-height-page">
      <PageHeader eyebrow="招聘沟通与回复审核" title="HR 沟通中心" description="进入页面后立即显示本地会话、待处理消息与回复草稿；真实发送仍由本人逐条确认。" />
      <ManualSendQuickControl live={live} notify={notify} onStateChange={setManualSendEffective} />
      <CandidateCommunicationCenter
        conversationKey={selectedId || undefined}
        notify={notify}
      />
      <section className="panel manual-platform-reply-queue">
        <header>
          <div><span>平台收件箱 · 仅限人工发送</span><h2>平台回复逐条发送</h2></div>
          <small>没有自动追发；发送结果不明确时停止并进入人工复核。</small>
        </header>
        {snapshot.conversations.length === 0 ? <p className="manual-platform-reply-empty">当前本地伴侣还没有同步到可回复的招聘者会话。</p> : <div className="manual-platform-reply-grid">
          <nav>{snapshot.conversations.map((item) => <button
            type="button"
            className={item.conversation_id === selectedId ? "selected" : ""}
            key={item.conversation_id}
            onClick={() => setSelectedId(item.conversation_id)}
          ><strong>{item.company_name}</strong><small>{item.job_title} · {item.recruiter_name}</small></button>)}</nav>
          <article>
            <strong>{conversation?.company_name || "请选择会话"}</strong>
            {reply ? <>
              <small>对方最新消息</small>
              <p>{reply.trigger_message_text}</p>
              <textarea value={draft} onChange={(event) => setDraft(event.target.value)} />
              <div>
                <button type="button" onClick={() => void act("supersede")}>无需回复</button>
                <button type="button" onClick={() => void act("draft")}>保存草稿</button>
                <button
                  className="primary"
                  type="button"
                  disabled={!manualSendEffective || !draft.trim()}
                  onClick={() => void act("approve")}
                ><Send size={14} /> {manualSendEffective ? "发送当前消息" : "人工发送已关闭"}</button>
              </div>
            </> : <p>当前会话没有待处理回复。</p>}
          </article>
        </div>}
      </section>
    </div>;
  }
  return <div className="page full-height-page">
    <PageHeader eyebrow="招聘沟通与回复审核" title="HR 沟通中心" description="像客服接待台一样查看跨平台会话，但回答始终以候选人证据、企业研究和岗位要求为依据。" />
    <section className="communication-layout panel">
      <aside className="conversation-list"><div className="list-search"><Search size={16} /><input placeholder="搜索公司、岗位或 HR" /></div>{snapshot.conversations.map((item) => <button className={item.conversation_id === selectedId ? "selected" : ""} key={item.conversation_id} onClick={() => setSelectedId(item.conversation_id)}><span className="company-avatar">{item.company_name.slice(0, 1)}</span><span><strong>{item.company_name}<time>{item.last_message_at}</time></strong><em>{item.job_title} · {item.recruiter_name}</em><small>{item.platform_id} · {item.message_count} 条消息</small></span>{item.unread_count > 0 && <b>{item.unread_count}</b>}</button>)}</aside>
      <main className="chat-area"><header><div><span className="company-avatar">{conversation?.company_name.slice(0, 1)}</span><div><strong>{conversation?.company_name || "暂无会话"}</strong><small>{conversation?.job_title} · {conversation?.recruiter_name}</small></div></div><span className="trace-badge"><ShieldCheck size={14} /> 企业资料已隔离</span></header><div className="messages">{(snapshot.messagesByConversation[selectedId] || []).map((message, index) => { const candidate = message.direction !== "recruiter"; return <div className={`message ${candidate ? "candidate" : "recruiter"}`} key={index}><div>{String(message.message_text || "")}</div><time>{String(message.observed_at || "")}</time></div>; })}</div></main>
      <aside className="reply-panel"><div className="reply-header"><span><Sparkles size={16} /> 智能体拟回复</span><em>{statusLabels[reply?.status || ""] || "暂无任务"}</em></div>{reply && <><div className="trigger"><small>招聘方本轮问题</small><p>{reply.trigger_message_text}</p></div><textarea value={draft} onChange={(e) => setDraft(e.target.value)} /><div className="reply-grounding"><ShieldCheck size={15} /><span><strong>专业回答依据</strong><small>候选人事实 · 岗位说明 · 企业研究 · 已确认项目证据</small></span></div><div className="reply-reason"><CircleAlert size={15} /><span>{reply.reason}</span></div><div className="reply-actions"><button onClick={() => act("supersede")}>无需回复</button><button onClick={() => act("draft")}>保存草稿</button><button className="primary" onClick={() => act("approve")}><Send size={14} /> 批准进入队列</button></div></>}</aside>
    </section>
  </div>;
}

function Interview({
  snapshot,
  live,
  onSnapshot,
  notify,
  navigate,
}: {
  snapshot: WorkspaceSnapshot;
  live: boolean;
  onSnapshot: (value: WorkspaceSnapshot) => void;
  notify: Notify;
  navigate: (page: PageId) => void;
}) {
  const items = [...snapshot.requirements.recommendedNow, ...snapshot.requirements.mediumTerm].slice(0, 8);
  const questions = items.flatMap((item) => item.likelyInterviewQuestions.slice(0, 1).map((q) => ({ skill: item.skill, q, focus: item.learningFocus })));
  const plans = snapshot.learningPlans ?? [];
  const evidencePacks = snapshot.interviewEvidencePacks ?? [];
  const preferredPlan = plans.find((item) => item.freshness.current && item.plan.status === "active")
    ?? plans.find((item) => item.freshness.current && item.plan.status === "draft")
    ?? plans[0];
  const [selectedPlanId, setSelectedPlanId] = useState(preferredPlan?.plan.plan_id ?? "");
  const preferredEvidencePack = evidencePacks.find(
    (item) => item.opportunityId === preferredPlan?.plan.opportunity_id,
  ) ?? evidencePacks[0];
  const [selectedEvidenceOpportunityId, setSelectedEvidenceOpportunityId] = useState(
    preferredEvidencePack?.opportunityId ?? "",
  );
  const selectedEvidencePack = evidencePacks.find(
    (item) => item.opportunityId === selectedEvidenceOpportunityId,
  ) ?? preferredEvidencePack;
  const [selectedEvidenceId, setSelectedEvidenceId] = useState(
    selectedEvidencePack?.evidenceItems[0]?.evidenceId ?? "",
  );
  const selectedEvidence = selectedEvidencePack?.evidenceItems.find(
    (item) => item.evidenceId === selectedEvidenceId,
  ) ?? selectedEvidencePack?.evidenceItems[0];
  const evidenceQuestions = selectedEvidence?.deepDiveQuestions.slice(0, 5).map((q) => ({
    skill: selectedEvidence.title,
    q,
    focus: selectedEvidence.roleAngle,
  })) ?? [];
  const practiceQuestions = [...evidenceQuestions, ...questions].slice(0, 8);
  const [practice, setPractice] = useState<typeof questions[number] | undefined>(
    practiceQuestions[0],
  );
  const [busy, setBusy] = useState("");
  const [contributionWorkspaceOpen, setContributionWorkspaceOpen] = useState(false);
  useEffect(() => {
    if (
      selectedPlanId
      && !plans.some((item) => item.plan.plan_id === selectedPlanId)
    ) {
      setSelectedPlanId(preferredPlan?.plan.plan_id ?? "");
    }
  }, [plans, preferredPlan?.plan.plan_id, selectedPlanId]);
  useEffect(() => {
    if (!evidencePacks.some((item) => item.opportunityId === selectedEvidenceOpportunityId)) {
      setSelectedEvidenceOpportunityId(preferredEvidencePack?.opportunityId ?? "");
    }
  }, [evidencePacks, preferredEvidencePack?.opportunityId, selectedEvidenceOpportunityId]);
  useEffect(() => {
    if (!selectedEvidencePack?.evidenceItems.some((item) => item.evidenceId === selectedEvidenceId)) {
      setSelectedEvidenceId(selectedEvidencePack?.evidenceItems[0]?.evidenceId ?? "");
    }
  }, [selectedEvidencePack?.packId, selectedEvidencePack?.evidenceItems, selectedEvidenceId]);
  useEffect(() => {
    setPractice(practiceQuestions[0]);
  }, [selectedEvidencePack?.packId, selectedEvidence?.evidenceId]);
  const selectedPlan: LearningPlanSnapshot | undefined = selectedPlanId
    ? plans.find((item) => item.plan.plan_id === selectedPlanId)
    : undefined;
  const planOpportunity = snapshot.opportunities.find(
    (item) => item.id === selectedPlan?.plan.opportunity_id,
  );
  const gapsById = new Map(selectedPlan?.gaps.map((item) => [item.gap_id, item]) ?? []);
  const planTasks = selectedPlan?.tasks ?? [];
  const completedTaskCount = planTasks.filter((item) => item.status === "completed").length;
  const planMinutes = planTasks.reduce((total, item) => total + item.estimated_minutes, 0);
  const completedMinutes = planTasks
    .filter((item) => item.status === "completed")
    .reduce((total, item) => total + item.estimated_minutes, 0);
  const progress = planMinutes ? Math.round(completedMinutes / planMinutes * 100) : 0;
  const practiceOutline = (
    practice
    && selectedEvidence
    && practice.skill === selectedEvidence.title
  )
    ? selectedEvidence.answerOutline
    : [
      "先给结论和适用边界",
      "用真实项目说明方案与关键取舍",
      "补充指标、失败处理和复盘结果",
      "联系目标企业业务说明落地顺序",
    ];
  const planStatusLabels: Record<string, string> = {
    draft: "待本人激活",
    active: "学习中",
    completed: "已完成",
    cancelled: "已取消",
  };
  const taskStatusLabels: Record<string, string> = {
    draft: "随计划待激活",
    active: "进行中",
    evidence_ready: "已有练习证据",
    completed: "已完成",
    cancelled: "已取消",
  };
  const evidenceUseLabels: Record<string, string> = {
    main: "主讲证据",
    support: "辅助证据",
    optional: "可选补充",
  };
  const evidenceReadinessLabels: Record<string, string> = {
    interview_ready: "可用于面试",
    review_required: "待本人核对",
    scope_not_authorized: "未授权面试用途",
  };
  const mutatePlan = async (
    label: string,
    operation: () => Promise<WorkspaceSnapshot>,
    success: string,
  ) => {
    if (!live) {
      notify(`演示模式已验证“${label}”入口；不会改变真实学习计划。`, "info");
      return;
    }
    setBusy(label);
    try {
      onSnapshot(await operation());
      notify(success);
    } catch (value) {
      notify(value instanceof Error ? value.message : `${label}失败`, "error");
    } finally {
      setBusy("");
    }
  };
  const allPlanTasksClosed = Boolean(planTasks.length)
    && planTasks.every((item) => ["completed", "cancelled"].includes(item.status));
  const contributionOpportunityId = selectedEvidencePack?.opportunityId
    ?? selectedPlan?.plan.opportunity_id
    ?? snapshot.opportunities.find((item) => item.active)?.id
    ?? snapshot.opportunities[0]?.id
    ?? "";
  return <div className="page"><PageHeader
    eyebrow="面试准备与学习"
    title="面试与学习"
    description="先按目标岗位选择最有说服力的论文与项目，再分别处理事实核对、技术复习、深挖追问和真人练习。"
    action={<div className="interview-header-actions">
      {evidencePacks.length > 0 && <label><span>证据适配岗位</span><select
        className="action-select"
        value={selectedEvidencePack?.opportunityId ?? ""}
        onChange={(event) => {
          const opportunityId = event.target.value;
          setSelectedEvidenceOpportunityId(opportunityId);
          const relatedPlan = plans.find((item) => item.plan.opportunity_id === opportunityId);
          setSelectedPlanId(relatedPlan?.plan.plan_id ?? "");
        }}
      >
        {evidencePacks.map((pack) => <option value={pack.opportunityId} key={pack.opportunityId}>
          {pack.companyName} · {pack.jobTitle}
        </option>)}
      </select></label>}
      {plans.length > 0 && <label><span>学习计划</span><select
        className="action-select"
        value={selectedPlan?.plan.plan_id ?? ""}
        onChange={(event) => setSelectedPlanId(event.target.value)}
      >
        {!selectedPlan && <option value="">当前证据岗位暂无学习计划</option>}
        {plans.map((item) => {
          const opportunity = snapshot.opportunities.find((job) => job.id === item.plan.opportunity_id);
          const target = opportunity ? `${opportunity.company} · ${opportunity.title}` : "全局求职方向";
          return <option value={item.plan.plan_id} key={item.plan.plan_id}>
            {target} · {planStatusLabels[item.plan.status] || item.plan.status}{item.freshness.current ? "" : " · 已过期"}
          </option>;
        })}
      </select></label>}
    </div>}
  />
    <CandidateInterviewPlanningWorkspace
      live={live}
      opportunities={snapshot.opportunities.map((item) => ({
        id: item.id,
        company: item.company,
        title: item.title,
      }))}
      notify={notify}
    />
    <section className="interview-overview-strip" aria-label="面试准备概览">
      <div><strong>{evidencePacks.length}</strong><small>岗位证据包</small></div>
      <div><strong>{plans.filter((item) => ["draft", "active"].includes(item.plan.status)).length}</strong><small>当前学习计划</small></div>
      <div><strong>{practiceQuestions.length}</strong><small>重点练习题</small></div>
      <p>首屏保留日程、预算、计划和真人练习；证据深挖与完整任务流按需展开。</p>
    </section>
    <details className="interview-advanced-workspace">
      <summary><span><BookOpenCheck size={18} /><span><strong>进阶准备：证据、学习任务与回答训练</strong><small>内容较多，准备面试时再展开</small></span></span><ChevronRight size={18} /></summary>
      <div>
    <section className="candidate-contribution-entry">
      <div className="candidate-contribution-entry-icon"><Sparkles size={22} /></div>
      <div>
        <span>项目与论文回忆辅助</span>
        <h2>按岗位核对项目 / 论文贡献假设</h2>
        <p>查看推断依据、置信度、追问、复习与最小验证；逐条编辑后，再由本人独立选择四类用途。</p>
      </div>
      <div className="candidate-contribution-entry-boundary"><ShieldCheck size={15} /> 未确认内容仅用于学习 / 回忆</div>
      <button className="primary" type="button" disabled={!snapshot.opportunities.length} onClick={() => setContributionWorkspaceOpen(true)}>
        打开贡献假设工作台 <ArrowRight size={15} />
      </button>
    </section>
    {selectedEvidencePack ? <article className="panel interview-evidence-pack">
      <header className="interview-evidence-pack-header">
        <div>
          <span>岗位专属证据定位</span>
          <h2>{selectedEvidencePack.companyName} · {selectedEvidencePack.jobTitle}</h2>
          <p>{selectedEvidencePack.truthPolicy}</p>
        </div>
        <div className="interview-evidence-readiness">
          <section><strong>{selectedEvidencePack.readiness.interviewReady}</strong><small>可直接使用</small></section>
          <section><strong>{selectedEvidencePack.readiness.reviewRequired}</strong><small>待本人核对</small></section>
          <section><strong>{selectedEvidencePack.readiness.scopeNotAuthorized}</strong><small>用途未授权</small></section>
        </div>
      </header>
      <div className="interview-evidence-context">
        <div><span>岗位重点</span>{selectedEvidencePack.focusAreas.map((focus) => <em key={focus.code}>{focus.label}</em>)}</div>
        <div><span>要求锚点</span>{selectedEvidencePack.requirementSummary.slice(0, 8).map((value) => <em key={value}>{value}</em>)}</div>
      </div>
      <section className="interview-evidence-layout">
        <aside className="interview-evidence-list">
          <header><span>论文与项目排序</span><small>相关度只决定讲述顺序，不改变事实状态</small></header>
          {selectedEvidencePack.evidenceItems.map((item) => <button
            className={item.evidenceId === selectedEvidence?.evidenceId ? "selected" : ""}
            key={item.evidenceId}
            onClick={() => setSelectedEvidenceId(item.evidenceId)}
          >
            <span className={`evidence-position-score use-${item.recommendedUse}`}>{item.relevanceScore}</span>
            <span><strong>{item.title}</strong><small>{evidenceTypeLabels[item.evidenceType] || item.evidenceType} · {item.primaryFocusLabel}</small></span>
            <em className={item.readinessState}>{evidenceReadinessLabels[item.readinessState] || item.readinessLabel}</em>
          </button>)}
        </aside>
        {selectedEvidence ? <main className="interview-evidence-detail">
          <header>
            <div><span>{evidenceUseLabels[selectedEvidence.recommendedUse]} · 相关度 {selectedEvidence.relevanceScore}</span><h3>{selectedEvidence.title}</h3><small>{selectedEvidence.maturityLabel}</small></div>
            <em className={selectedEvidence.readinessState}>{evidenceReadinessLabels[selectedEvidence.readinessState]}</em>
          </header>
          <section className="evidence-role-angle">
            <Target size={19} />
            <div><strong>针对这个岗位怎么讲</strong><p>{selectedEvidence.roleAngle}</p></div>
          </section>
          {selectedEvidence.supportedInterviewClaims.length > 0 ? <section className="evidence-position-block supported">
            <h4><CheckCircle2 size={16} /> 已确认、可作为本人事实</h4>
            {selectedEvidence.supportedInterviewClaims.map((claim) => <p key={claim.claimId}>{claim.statement}</p>)}
          </section> : <section className="evidence-position-block pending">
            <h4><CircleAlert size={16} /> 当前没有可直接使用的本人事实</h4>
            <p>下面内容只帮助恢复记忆和准备追问；必须先在“资料与能力证据”逐条确认。</p>
          </section>}
          <section className="interview-evidence-detail-grid">
            <div className="evidence-position-block grounded">
              <h4>原稿 / 工程可核对点</h4>
              <ul>{selectedEvidence.sourceGroundedPoints.map((value) => <li key={value}>{value}</li>)}</ul>
            </div>
            <div className="evidence-position-block pending">
              <h4>本人贡献待核对</h4>
              {selectedEvidence.pendingContributions.length
                ? <ul>{selectedEvidence.pendingContributions.map((value) => <li key={value}>{value}</li>)}</ul>
                : <p>暂无待核对贡献草稿。</p>}
            </div>
          </section>
          <section className="interview-evidence-detail-grid three">
            <div className="evidence-position-block review">
              <h4>复习清单</h4>
              <ol>{selectedEvidence.relearnChecklist.map((value) => <li key={value}>{value}</li>)}</ol>
            </div>
            <div className="evidence-position-block questions">
              <h4>面试官可能深挖</h4>
              <ol>{selectedEvidence.deepDiveQuestions.map((value) => <li key={value}>{value}</li>)}</ol>
            </div>
            <div className="evidence-position-block outline">
              <h4>专业回答骨架</h4>
              <ol>{selectedEvidence.answerOutline.map((value) => <li key={value}>{value}</li>)}</ol>
            </div>
          </section>
          <footer className="interview-evidence-boundary">
            <ShieldCheck size={18} />
            <div><strong>不能越过的边界</strong>{selectedEvidence.boundaries.map((value) => <p key={value}>{value}</p>)}</div>
            <button className="secondary" onClick={() => navigate("evidence")}>去核对证据 <ArrowRight size={14} /></button>
          </footer>
        </main> : <div className="evidence-empty editor"><FileText size={30} /><strong>暂无可定位证据</strong><p>先把论文或项目加入资料与能力证据。</p></div>}
      </section>
      <footer className="interview-evidence-next-actions">
        {selectedEvidencePack.nextActions.map((value) => <p key={value}><ChevronRight size={14} />{value}</p>)}
      </footer>
    </article> : <article className="panel learning-plan-empty">
      <FileText size={28} /><div><strong>还没有岗位证据定位包</strong><p>先保留至少一个有完整JD的岗位，并把论文或项目整理为候选人证据草稿。</p></div>
    </article>}
    {selectedPlan ? <article className={`panel learning-plan-card ${selectedPlan.freshness.current ? "" : "stale"}`}>
      <header className="learning-plan-header">
        <div>
          <span>{planOpportunity ? "岗位专属学习计划" : "全局学习计划"}</span>
          <h2>{planOpportunity ? `${planOpportunity.company} · ${planOpportunity.title}` : "候选人能力提升计划"}</h2>
          <small>策略第 {selectedPlan.plan.policy_version} 版 · {selectedPlan.plan.duration_days} 天 · 每周 {selectedPlan.plan.weekly_minutes} 分钟 · 修订 {selectedPlan.plan.revision}</small>
        </div>
        <div className="learning-plan-actions">
          <em className={`learning-plan-state ${selectedPlan.plan.status}`}>{planStatusLabels[selectedPlan.plan.status] || selectedPlan.plan.status}</em>
          <span className={`learning-plan-freshness ${selectedPlan.freshness.current ? "current" : "stale"}`}>
            {selectedPlan.freshness.current ? "绑定当前岗位与画像" : "输入已变化，需要重新生成"}
          </span>
          {selectedPlan.plan.status === "draft" && <button
            className="primary"
            disabled={Boolean(busy) || !selectedPlan.freshness.current || !planTasks.length}
            onClick={() => void mutatePlan(
              "激活学习计划",
              () => activateLearningPlan(selectedPlan.plan.plan_id, selectedPlan.plan.revision),
              "学习计划已由本人激活，任务进入进行中状态。",
            )}
          ><BookOpenCheck size={15} /> {busy === "激活学习计划" ? "正在激活…" : "本人确认并激活"}</button>}
          {selectedPlan.plan.status === "active" && <button
            className="secondary"
            disabled={Boolean(busy) || !selectedPlan.freshness.current || !allPlanTasksClosed}
            onClick={() => void mutatePlan(
              "完成学习计划",
              () => completeLearningPlan(selectedPlan.plan.plan_id, selectedPlan.plan.revision),
              "学习计划已由本人确认完成。",
            )}
          ><CheckCircle2 size={15} /> 完成整份计划</button>}
        </div>
      </header>
      <section className="learning-plan-metrics">
        <div><strong>{selectedPlan.gaps.length}</strong><small>岗位缺口</small></div>
        <div><strong>{planTasks.length}</strong><small>可执行任务</small></div>
        <div><strong>{Math.round(planMinutes / 60 * 10) / 10}h</strong><small>总时间预算</small></div>
        <div><strong>{completedTaskCount}/{planTasks.length}</strong><small>已完成任务</small></div>
        <div className="learning-plan-progress"><span><b style={{ width: `${progress}%` }} /></span><strong>{progress}%</strong><small>按任务分钟计算</small></div>
      </section>
      <section className="learning-gap-strip">
        {selectedPlan.gaps.map((gap) => <div
          className={`learning-gap-chip ${gap.coverage_state}`}
          key={gap.gap_id}
        >
          <span>{gap.rationale_codes.includes("responsibility_theme") ? "职责能力" : gap.gap_type === "constraint" ? "硬约束" : "技术/领域"}</span>
          <strong>{gap.canonical_name}</strong>
          <small>{gap.coverage_state === "needs_validation" ? "已有表述，待真人验证" : gap.coverage_state === "missing_claim" ? "缺少可确认能力证据" : gap.coverage_state} · 优先级 {gap.priority_score}</small>
        </div>)}
      </section>
      <section className="learning-task-list">
        <header><div><span>任务工作流</span><small>计划和任务都只能由本人激活或确认完成；智能助手只能提交草稿</small></div><strong>{planMinutes} 分钟</strong></header>
        {planTasks.map((task, index) => {
          const gap = gapsById.get(task.gap_id);
          const canComplete = selectedPlan.freshness.current
            && selectedPlan.plan.status === "active"
            && ["active", "evidence_ready"].includes(task.status);
          return <article className={`learning-task ${task.status}`} key={task.task_id}>
            <b>{index + 1}</b>
            <div>
              <span>{gap?.rationale_codes.includes("responsibility_theme") ? "职责能力" : task.task_type === "review" ? "论文复习" : "技能训练"} · {task.estimated_minutes} 分钟</span>
              <h3>{task.title}</h3>
              <p>{task.objective}</p>
              <details className="learning-task-details">
                <summary>展开学习步骤与验收标准</summary>
                <ol>{task.steps.map((step) => <li key={step}>{step}</li>)}</ol>
                <small>验收：{task.success_criteria.join("；")}</small>
              </details>
            </div>
            <aside>
              <em>{taskStatusLabels[task.status] || task.status}</em>
              {canComplete && <button
                className="secondary"
                disabled={Boolean(busy)}
                onClick={() => void mutatePlan(
                  `完成任务 ${task.task_id}`,
                  () => completeLearningTask(task.task_id, task.revision),
                  `已确认完成：${task.title}`,
                )}
              ><CheckCircle2 size={14} /> {busy === `完成任务 ${task.task_id}` ? "保存中…" : "本人确认完成"}</button>}
            </aside>
          </article>;
        })}
      </section>
    </article> : <article className="panel learning-plan-empty">
      <GraduationCap size={28} /><div><strong>还没有持久化学习计划</strong><p>先选定目标岗位，再由智能助手根据最新岗位说明、职责主题、候选人证据和真人练习生成计划草稿。</p></div>
    </article>}
    <section className="interview-grid"><article className="panel"><div className="panel-title"><div><span>本周学习冲刺</span><small>优先选择高频且可快速掌握的能力</small></div><GraduationCap size={20} /></div>{items.map((item, index) => <div className="learning-row" key={item.skill}><b>{index + 1}</b><span><strong>{item.skill}</strong><small>{item.learningFocus}</small></span><em>{item.priorityScore}</em></div>)}</article><article className="panel"><div className="panel-title"><div><span>岗位证据深挖题</span><small>先围绕当前论文或项目追问，再补岗位高频题</small></div><BriefcaseBusiness size={20} /></div>{practiceQuestions.map((item, index) => <div className="interview-question" key={`${item.skill}:${item.q}`}><span>{item.skill}</span><b>{index + 1}</b><p>{item.q}</p><button onClick={() => setPractice(item)}>进入模拟回答 <ArrowRight size={14} /></button></div>)}</article></section>
    {practice && <article className="panel practice-panel"><div><span className="eyebrow">回答训练台</span><h2>{practice.skill} · 回答训练</h2><p>{practice.q}</p></div><div><strong>专业回答结构</strong><ol>{practiceOutline.map((value) => <li key={value}>{value}</li>)}</ol><small>准备重点：{practice.focus}</small></div></article>}
      </div>
    </details>
    {contributionWorkspaceOpen && <CandidateContributionHypothesesOverlay
      opportunities={snapshot.opportunities.map((item) => ({
        id: item.id,
        company: item.company,
        title: item.title,
      }))}
      initialOpportunityId={contributionOpportunityId}
      live={live}
      notify={notify}
      onClose={() => setContributionWorkspaceOpen(false)}
    />}
  </div>;
}

function Platforms({
  snapshot,
  live,
  onSnapshot,
  notify,
}: {
  snapshot: WorkspaceSnapshot;
  live: boolean;
  onSnapshot: (value: WorkspaceSnapshot) => void;
  notify: Notify;
}) {
  const fileInput = useRef<HTMLInputElement>(null);
  const [expanded, setExpanded] = useState("");
  const [busy, setBusy] = useState("");
  const importPlugin = async (file: File) => {
    if (!live) {
      notify(`演示模式已读取 ${file.name}；真实模式会先做 CN、HTTPS、域名与权限校验再导入。`, "info");
      return;
    }
    setBusy("import");
    try {
      onSnapshot(await importPlatformPlugin(file));
      notify(`${file.name} 已通过安全校验并导入。`);
    } catch (value) {
      notify(value instanceof Error ? value.message : "平台插件导入失败", "error");
    } finally {
      setBusy("");
      if (fileInput.current) fileInput.current.value = "";
    }
  };
  const toggle = async (name: string, enabled: boolean) => {
    if (!live) {
      notify(`演示模式：连接器将${enabled ? "启用" : "停用"}；未改变真实配置。`, "info");
      return;
    }
    setBusy(name);
    try {
      onSnapshot(await setPlatformEnabled(name, enabled));
      notify(`连接器已${enabled ? "启用" : "停用"}。`);
    } catch (value) {
      notify(value instanceof Error ? value.message : "连接器状态更新失败", "error");
    } finally {
      setBusy("");
    }
  };
  return <div className="page"><PageHeader eyebrow="平台连接与权限" title="平台连接中心" description="不同平台只负责页面识别与字段准备，候选人档案、简历、对话和审计仍由统一工作区管理。" action={<><input ref={fileInput} className="hidden-file-input" type="file" accept=".yaml,.yml" onChange={(event) => { const file = event.target.files?.[0]; if (file) void importPlugin(file); }} /><button className="primary" disabled={Boolean(busy)} onClick={() => fileInput.current?.click()}><Cable size={16} /> {busy === "import" ? "正在校验…" : "导入第三方插件"}</button></>} />
    <section className="platform-summary"><div><Cable size={22} /><span><strong>{snapshot.platforms.length}</strong><small>已识别连接器</small></span></div><div><CheckCircle2 size={22} /><span><strong>{snapshot.platforms.filter((p) => p.enabled).length}</strong><small>当前启用</small></span></div><div><ShieldCheck size={22} /><span><strong>国内</strong><small>只启用国内岗位</small></span></div></section>
    <section className="platform-grid">{snapshot.platforms.map((platform) => { const name = String(platform.name); const capabilities = (platform.capabilities as string[]) || []; const isGeneric = name === "generic_structured_job_page"; return <article className="panel platform-card" key={name}><header><span className="platform-logo">{String(platform.display_name || "平台").slice(0, 1)}</span><div><h2>{String(platform.display_name)}</h2><p>{String(platform.is_builtin ? "系统内置" : "第三方插件")} · v{String(platform.version)}</p></div><em className={platform.enabled ? "enabled" : ""}>{platform.enabled ? "已启用" : "已停用"}</em></header><p>{String(platform.description || "")}</p><div className="capabilities">{capabilities.map((value) => <span key={value}>{({ collect_jobs: "岗位采集", fill_application: "申请预填", upload_resume: "简历选择", contact_hr: "HR沟通" } as Record<string, string>)[value] || value}</span>)}</div><footer><span>{platform.requires_login ? "需要独立登录会话" : "无需登录"}</span><div><button onClick={() => setExpanded(expanded === name ? "" : name)}>能力边界 <ChevronRight size={14} /></button>{!isGeneric && <button disabled={busy === name} onClick={() => void toggle(name, !Boolean(platform.enabled))}>{platform.enabled ? "停用" : "启用"}</button>}</div></footer>{expanded === name && <div className="capability-boundary"><strong>运行边界</strong><p>允许读取岗位、准备字段和生成预览；最终投递与消息发送由统一执行器按自动化策略、幂等记录和审计日志处理。登录、验证码或页面含义不明确时会停止。</p></div>}</article>; })}</section>
    <article className="panel architecture-note"><div><ShieldCheck size={24} /><span><h3>统一执行方式</h3><p>连接器 → 页面识别与预填 → 统一执行器 → 结果回执与幂等审计。新增平台不复制求职业务，只增加受限插件。</p></span></div><div className="flow"><span>平台插件</span><ArrowRight /><span>本地候选人数据</span><ArrowRight /><span>统一执行器</span><ArrowRight /><span>回执与审计</span></div></article>
  </div>;
}

export function App() {
  const query = new URLSearchParams(location.search);
  const demo = query.get("demo") === "1";
  const captureMode = query.get("capture") === "1";
  const capturePage = captureMode ? dashboardTarget(query.get("page") || "dashboard") : "dashboard";
  const [density, setDensity] = useWorkspaceDensity();
  const [snapshot, setSnapshot] = useState<WorkspaceSnapshot | null>(demo ? demoWorkspace : null);
  const [active, setActive] = useState<PageId>(capturePage);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState<{ message: string; tone: "success" | "error" | "info" } | null>(null);
  const notify: Notify = (message, tone = "success") => {
    setNotice({ message, tone });
    window.setTimeout(() => setNotice((current) => current?.message === message ? null : current), 4500);
  };
  const refresh = async () => {
    if (demo) return;
    try { setSnapshot(await loadWorkspace()); setError(""); } catch (value) { setError(value instanceof Error ? value.message : "无法连接本地工作区"); }
  };
  useEffect(() => { void refresh(); }, []);
  const pending = useMemo(() => snapshot?.replies.filter((item) => ["needs_user", "manual_review", "blocked"].includes(item.status)).length ?? 0, [snapshot]);
  if (!snapshot) return <main className="connection-gate"><div><span className="pulse" /><h1>{error ? "本地求职工作区连接失败" : "正在连接本地求职工作区…"}</h1><p>{error || "正在读取岗位、企业研究、简历、HR对话和平台连接器。"}</p>{error && <button onClick={() => void refresh()}>重新连接</button>}</div></main>;
  return <div className={captureMode ? "app-shell capture-shell" : "app-shell"}><Sidebar active={active} pendingReplies={pending} onNavigate={setActive} /><main className="app-main">
    <WorkspaceDensityControl density={density} onChange={setDensity} />
    {active === "dashboard" && <Dashboard snapshot={snapshot} live={!demo} navigate={setActive} onSnapshot={setSnapshot} onRefresh={refresh} notify={notify} />}
    {active === "strategy" && <Strategy snapshot={snapshot} live={!demo} onSnapshot={setSnapshot} onRefresh={refresh} notify={notify} />}
    {active === "evidence" && <CandidateEvidenceWorkspace snapshot={snapshot} live={!demo} onSnapshot={setSnapshot} notify={notify} />}
    {active === "opportunities" && <Opportunities key="opportunities" snapshot={snapshot} live={!demo} notify={notify} />}
    {active === "pipeline" && <Opportunities key="pipeline" snapshot={snapshot} pipeline live={!demo} notify={notify} />}
    {active === "requirements" && <Requirements snapshot={snapshot} live={!demo} onSnapshot={setSnapshot} notify={notify} />}
    {active === "resumes" && <Resumes snapshot={snapshot} live={!demo} onSnapshot={setSnapshot} notify={notify} />}
    {active === "communications" && <Communications snapshot={snapshot} live={!demo} onRefresh={refresh} notify={notify} />}
    {active === "interview" && <Interview snapshot={snapshot} live={!demo} onSnapshot={setSnapshot} notify={notify} navigate={setActive} />}
    {active === "platforms" && (demo
      ? <Platforms snapshot={snapshot} live={false} onSnapshot={setSnapshot} notify={notify} />
      : <CandidatePlatformCapabilityCenter live notify={notify} />)}
  </main>{notice && <button className={`toast toast-${notice.tone}`} onClick={() => setNotice(null)}><span>{notice.tone === "error" ? "!" : "✓"}</span>{notice.message}</button>}</div>;
}
