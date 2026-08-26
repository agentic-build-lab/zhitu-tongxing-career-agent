import {
  ArrowLeft,
  BookOpenCheck,
  CheckCircle2,
  CircleAlert,
  FilePenLine,
  FileText,
  GraduationCap,
  ListChecks,
  LoaderCircle,
  RefreshCw,
  Save,
  ShieldCheck,
  Sparkles,
  Target,
  X,
  XCircle,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { FormEvent } from "react";
import {
  CandidateApiError,
  completeCandidateHypothesisLearningTask,
  confirmCandidateContributionHypothesis,
  editCandidateContributionHypothesis,
  generateCandidateContributionHypotheses,
  loadCandidateContributionHypothesisWorkspace,
  markCandidateContributionHypothesisNeedsReview,
  rejectCandidateContributionHypothesis,
} from "../api";
import type {
  CandidateContributionHypothesis,
  CandidateContributionHypothesisInferenceBasis,
  CandidateContributionHypothesisUseScope,
  CandidateContributionHypothesisWorkspace,
  CandidateHypothesisLearningTask,
} from "../api";
import {
  candidateContributionHypothesisWorkspaceDemo,
} from "../candidate_contribution_hypotheses_demo";
import type {
  CandidateContributionDemoOpportunity,
} from "../candidate_contribution_hypotheses_demo";

interface CandidateContributionHypothesesOverlayProps {
  opportunities: CandidateContributionDemoOpportunity[];
  initialOpportunityId: string;
  live: boolean;
  onClose: () => void;
  notify: (message: string, tone?: "success" | "error" | "info") => void;
}

type LoadState = "loading" | "ready" | "empty" | "error";
type EditorMode = "edit" | "confirm" | "reject" | null;

interface HypothesisEditDraft {
  hypothesisText: string;
  confidence: number;
  followUpPoints: string;
  reviewTopics: string;
  minimalVerificationTasks: string;
}

const STATUS_LABELS: Record<string, string> = {
  draft: "待本人核对",
  needs_review: "做过，细节需复习",
  confirmed: "已由本人确认",
  rejected: "已拒绝",
};

const TRIGGER_LABELS: Record<string, string> = {
  jd: "岗位说明",
  hr_question: "HR 问题",
  interview_direction: "面试方向",
};

const TASK_KIND_LABELS: Record<string, string> = {
  review_checklist: "复习清单",
  deep_dive_question: "深挖题",
  minimal_verification: "最小验证",
};

const USE_SCOPE_OPTIONS: Array<{
  value: CandidateContributionHypothesisUseScope;
  label: string;
  description: string;
}> = [
  { value: "analysis", label: "内部分析", description: "用于岗位匹配和内部组织思路" },
  { value: "resume", label: "简历", description: "只允许组织绑定的已确认声明" },
  {
    value: "recruiter_chat",
    label: "HR 回复草稿",
    description: "允许回复草稿引用；不会因此直接发送",
  },
  { value: "interview", label: "面试", description: "用于本人面试准备和回答结构" },
];

function splitLines(value: string): string[] {
  return value
    .split("\n")
    .map((item) => item.trim())
    .filter((item, index, values) => Boolean(item) && values.indexOf(item) === index);
}

function editDraft(hypothesis: CandidateContributionHypothesis): HypothesisEditDraft {
  return {
    hypothesisText: hypothesis.hypothesis_text,
    confidence: hypothesis.confidence,
    followUpPoints: hypothesis.follow_up_points.join("\n"),
    reviewTopics: hypothesis.review_topics.join("\n"),
    minimalVerificationTasks: hypothesis.minimal_verification_tasks.join("\n"),
  };
}

function updateHypothesis(
  workspace: CandidateContributionHypothesisWorkspace,
  hypothesis: CandidateContributionHypothesis,
  learningTasks?: CandidateHypothesisLearningTask[],
): CandidateContributionHypothesisWorkspace {
  return {
    ...workspace,
    hypotheses: workspace.hypotheses.map((item) => (
      item.hypothesis_id === hypothesis.hypothesis_id ? hypothesis : item
    )),
    learningTasks: learningTasks
      ? [
        ...workspace.learningTasks.filter(
          (item) => item.hypothesis_id !== hypothesis.hypothesis_id,
        ),
        ...learningTasks,
      ]
      : workspace.learningTasks,
  };
}

function basisText(item: CandidateContributionHypothesisInferenceBasis): string {
  if (item.kind === "candidate_claims") {
    const count = Array.isArray(item.referenceIds) ? item.referenceIds.length : 0;
    return `候选人来源声明 ${count} 条 · 来源状态 ${String(item.sourceStatus || "未知")}`;
  }
  if (item.kind === "job_requirements") {
    const count = Array.isArray(item.referenceIds) ? item.referenceIds.length : 0;
    return `目标岗位要求 ${count} 条 · 岗位 ${String(item.opportunityId || "未知")}`;
  }
  if (item.kind === "positioning_inference") {
    const terms = Array.isArray(item.matchedTerms) ? item.matchedTerms.join("、") : "暂无匹配词";
    return `${String(item.primaryFocus || "岗位化组织推断")} · 匹配：${terms}`;
  }
  return `保留的推断依据 · ${item.kind}`;
}

function isConcurrencyConflict(value: unknown): boolean {
  return (
    value instanceof CandidateApiError
    && [409, 412].includes(value.status)
  ) || (
    value instanceof Error
    && /其他操作更新|来源.*变化|来源.*替代|重新生成/.test(value.message)
  );
}

function LearningTasks({
  tasks,
  busy,
  evidence,
  onEvidence,
  onComplete,
}: {
  tasks: CandidateHypothesisLearningTask[];
  busy: string;
  evidence: Record<string, string>;
  onEvidence: (taskId: string, value: string) => void;
  onComplete: (task: CandidateHypothesisLearningTask) => void;
}) {
  if (!tasks.length) return null;
  return <section className="contribution-learning-section">
    <header>
      <div><ListChecks size={17} /><span><strong>本人复习任务</strong><small>复习清单、深挖题和最小验证均保留来源指纹</small></span></div>
      <em>{tasks.filter((item) => item.status === "completed").length}/{tasks.length} 已完成</em>
    </header>
    <div className="contribution-learning-list">
      {tasks.map((task) => <article className={`contribution-learning-task ${task.status}`} key={task.task_id}>
        <span className="contribution-task-kind">{TASK_KIND_LABELS[task.task_kind] || task.task_kind}</span>
        <div>
          <strong>{task.content}</strong>
          <small>任务版本 {task.revision} · 来源 {task.source_fingerprint.slice(0, 10)}…</small>
          {task.status === "completed" ? <p><CheckCircle2 size={14} /> 本人完成证据：{task.completion_evidence}</p> : <label>
            <span>本人提供完成证据</span>
            <textarea
              rows={2}
              value={evidence[task.task_id] || ""}
              onChange={(event) => onEvidence(task.task_id, event.target.value)}
              placeholder="例如：已核对论文第 4 页表 2，并能复述本人负责的实验与局限。"
            />
          </label>}
        </div>
        {task.status === "pending" && <button
          className="secondary"
          type="button"
          disabled={Boolean(busy) || (evidence[task.task_id] || "").trim().length < 2}
          onClick={() => onComplete(task)}
        >
          <CheckCircle2 size={14} />
          {busy === `task:${task.task_id}` ? "正在记录…" : "凭本人证据完成"}
        </button>}
      </article>)}
    </div>
  </section>;
}

export function CandidateContributionHypothesesOverlay({
  opportunities,
  initialOpportunityId,
  live,
  onClose,
  notify,
}: CandidateContributionHypothesesOverlayProps) {
  const fallbackOpportunity = opportunities.find((item) => item.id === initialOpportunityId)
    ?? opportunities[0];
  const [opportunityId, setOpportunityId] = useState(fallbackOpportunity?.id ?? "");
  const [workspace, setWorkspace] = useState<CandidateContributionHypothesisWorkspace | null>(null);
  const [loadState, setLoadState] = useState<LoadState>("loading");
  const [loadError, setLoadError] = useState("");
  const [operationError, setOperationError] = useState("");
  const [conflict, setConflict] = useState("");
  const [busy, setBusy] = useState("");
  const [editor, setEditor] = useState<{ id: string; mode: EditorMode }>({ id: "", mode: null });
  const [draft, setDraft] = useState<HypothesisEditDraft | null>(null);
  const [useScopes, setUseScopes] = useState<CandidateContributionHypothesisUseScope[]>([]);
  const [rejectionReason, setRejectionReason] = useState("");
  const [taskEvidence, setTaskEvidence] = useState<Record<string, string>>({});
  const demoWorkspaces = useRef(new Map<string, CandidateContributionHypothesisWorkspace>());
  const dialogRef = useRef<HTMLDivElement>(null);
  const closeRef = useRef<HTMLButtonElement>(null);
  const previousFocus = useRef<HTMLElement | null>(null);
  const selectedOpportunity = opportunities.find((item) => item.id === opportunityId)
    ?? fallbackOpportunity;

  const commitWorkspace = useCallback((next: CandidateContributionHypothesisWorkspace) => {
    setWorkspace(next);
    setLoadState(next.hypotheses.length ? "ready" : "empty");
    if (!live) demoWorkspaces.current.set(next.opportunityId, next);
  }, [live]);

  const load = useCallback(async (signal?: AbortSignal) => {
    if (!opportunityId || !selectedOpportunity) {
      setWorkspace(null);
      setLoadState("empty");
      return;
    }
    setLoadState("loading");
    setLoadError("");
    setOperationError("");
    setConflict("");
    try {
      let next: CandidateContributionHypothesisWorkspace;
      if (live) {
        next = await loadCandidateContributionHypothesisWorkspace(opportunityId, signal);
      } else {
        next = demoWorkspaces.current.get(opportunityId)
          ?? candidateContributionHypothesisWorkspaceDemo(selectedOpportunity);
      }
      if (!signal?.aborted) commitWorkspace(next);
    } catch (value) {
      if (signal?.aborted) return;
      setWorkspace(null);
      setLoadState("error");
      setLoadError(value instanceof Error ? value.message : "候选贡献假设工作区加载失败");
    }
  }, [commitWorkspace, live, opportunityId, selectedOpportunity]);

  useEffect(() => {
    const controller = new AbortController();
    setEditor({ id: "", mode: null });
    setTaskEvidence({});
    void load(controller.signal);
    return () => controller.abort();
  }, [load]);

  useEffect(() => {
    previousFocus.current = document.activeElement instanceof HTMLElement
      ? document.activeElement
      : null;
    const oldOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    closeRef.current?.focus();
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        onClose();
        return;
      }
      if (event.key !== "Tab") return;
      const focusable = Array.from(dialogRef.current?.querySelectorAll<HTMLElement>(
        "button:not([disabled]), select:not([disabled]), textarea:not([disabled]), input:not([disabled]), [href]",
      ) ?? []).filter((item) => item.offsetParent !== null);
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
      document.body.style.overflow = oldOverflow;
      previousFocus.current?.focus();
    };
  }, [onClose]);

  const closeEditor = () => {
    setEditor({ id: "", mode: null });
    setDraft(null);
    setUseScopes([]);
    setRejectionReason("");
  };

  const openEditor = (hypothesis: CandidateContributionHypothesis, mode: Exclude<EditorMode, null>) => {
    setEditor({ id: hypothesis.hypothesis_id, mode });
    setOperationError("");
    if (mode === "edit") setDraft(editDraft(hypothesis));
    if (mode === "confirm") setUseScopes([...hypothesis.use_scopes]);
    if (mode === "reject") setRejectionReason("");
  };

  const runMutation = async (
    key: string,
    operation: () => Promise<void> | void,
    success: string,
  ) => {
    if (busy) return;
    setBusy(key);
    setOperationError("");
    setConflict("");
    try {
      await operation();
      closeEditor();
      notify(success, "success");
    } catch (value) {
      const message = value instanceof Error ? value.message : "操作失败，请重试。";
      if (isConcurrencyConflict(value)) setConflict(message);
      else setOperationError(message);
      notify(message, "error");
    } finally {
      setBusy("");
    }
  };

  const generate = () => void runMutation("generate", async () => {
    if (!selectedOpportunity) throw new Error("请先选择目标岗位。");
    if (live) {
      await generateCandidateContributionHypotheses(selectedOpportunity.id);
      const next = await loadCandidateContributionHypothesisWorkspace(selectedOpportunity.id);
      commitWorkspace(next);
      return;
    }
    const next = candidateContributionHypothesisWorkspaceDemo(selectedOpportunity);
    commitWorkspace(next);
  }, live ? "已根据当前岗位刷新候选贡献假设。" : "演示数据已在当前内存会话中刷新。");

  const saveEdit = (event: FormEvent, hypothesis: CandidateContributionHypothesis) => {
    event.preventDefault();
    if (!workspace || !draft) return;
    void runMutation(`edit:${hypothesis.hypothesis_id}`, async () => {
      let updated: CandidateContributionHypothesis;
      if (live) {
        updated = await editCandidateContributionHypothesis({
          hypothesisId: hypothesis.hypothesis_id,
          expectedRevision: hypothesis.revision,
          hypothesisText: draft.hypothesisText,
          confidence: draft.confidence,
          followUpPoints: splitLines(draft.followUpPoints),
          reviewTopics: splitLines(draft.reviewTopics),
          minimalVerificationTasks: splitLines(draft.minimalVerificationTasks),
        });
      } else {
        updated = {
          ...hypothesis,
          hypothesis_text: draft.hypothesisText.trim(),
          confidence: draft.confidence,
          follow_up_points: splitLines(draft.followUpPoints),
          review_topics: splitLines(draft.reviewTopics),
          minimal_verification_tasks: splitLines(draft.minimalVerificationTasks),
          status: "draft",
          use_scopes: [],
          revision: hypothesis.revision + 1,
          confirmed_by: "",
          confirmed_at: "",
          rejection_reason: "",
          rejected_at: "",
          updated_at: new Date().toISOString(),
        };
      }
      commitWorkspace(updateHypothesis(workspace, updated));
    }, "贡献假设已保存为待本人核对状态。");
  };

  const markNeedsReview = (hypothesis: CandidateContributionHypothesis) => void runMutation(
    `review:${hypothesis.hypothesis_id}`,
    async () => {
      if (!workspace) return;
      let updated: CandidateContributionHypothesis;
      let tasks: CandidateHypothesisLearningTask[];
      if (live) {
        const result = await markCandidateContributionHypothesisNeedsReview(
          hypothesis.hypothesis_id,
          hypothesis.revision,
        );
        updated = result.hypothesis;
        tasks = result.learningTasks;
      } else {
        updated = {
          ...hypothesis,
          status: "needs_review",
          use_scopes: [],
          revision: hypothesis.revision + 1,
          confirmed_by: "",
          confirmed_at: "",
          updated_at: new Date().toISOString(),
        };
        const materials: Array<[CandidateHypothesisLearningTask["task_kind"], string]> = [
          ...hypothesis.review_topics.map((value): ["review_checklist", string] => ["review_checklist", value]),
          ...hypothesis.follow_up_points.map((value): ["deep_dive_question", string] => ["deep_dive_question", value]),
          ...hypothesis.minimal_verification_tasks.map((value): ["minimal_verification", string] => ["minimal_verification", value]),
        ];
        const effectiveMaterials: Array<[
          CandidateHypothesisLearningTask["task_kind"],
          string,
        ]> = materials.length
          ? materials
          : [["minimal_verification", "核对本人分工、关键选择、可验证结果和已遗忘细节"]];
        tasks = effectiveMaterials
          .map(([taskKind, content], index) => ({
            task_id: `demo_learning_${hypothesis.hypothesis_id}_${index}`,
            hypothesis_id: hypothesis.hypothesis_id,
            task_kind: taskKind,
            content,
            source_fingerprint: hypothesis.source_fingerprint,
            status: "pending",
            revision: 1,
            completion_evidence: "",
            created_at: new Date().toISOString(),
            updated_at: new Date().toISOString(),
            completed_at: "",
          }));
      }
      commitWorkspace(updateHypothesis(workspace, updated, tasks));
    },
    "已标记“做过但细节需复习”，复习任务已就绪。",
  );

  const confirmHypothesis = (event: FormEvent, hypothesis: CandidateContributionHypothesis) => {
    event.preventDefault();
    if (!workspace || !useScopes.length) return;
    void runMutation(`confirm:${hypothesis.hypothesis_id}`, async () => {
      let updated: CandidateContributionHypothesis;
      if (live) {
        const result = await confirmCandidateContributionHypothesis(
          hypothesis.hypothesis_id,
          hypothesis.revision,
          useScopes,
        );
        updated = result.hypothesis;
      } else {
        updated = {
          ...hypothesis,
          status: "confirmed",
          use_scopes: [...useScopes].sort(),
          revision: hypothesis.revision + 1,
          confirmed_by: "user",
          confirmed_at: new Date().toISOString(),
          updated_at: new Date().toISOString(),
        };
      }
      commitWorkspace(updateHypothesis(workspace, updated));
    }, "本人确认已记录；四类用途仍按本次独立勾选生效。");
  };

  const rejectHypothesis = (event: FormEvent, hypothesis: CandidateContributionHypothesis) => {
    event.preventDefault();
    if (!workspace || rejectionReason.trim().length < 2) return;
    void runMutation(`reject:${hypothesis.hypothesis_id}`, async () => {
      let updated: CandidateContributionHypothesis;
      if (live) {
        updated = await rejectCandidateContributionHypothesis(
          hypothesis.hypothesis_id,
          hypothesis.revision,
          rejectionReason,
        );
      } else {
        updated = {
          ...hypothesis,
          status: "rejected",
          use_scopes: [],
          revision: hypothesis.revision + 1,
          confirmed_by: "",
          confirmed_at: "",
          rejection_reason: rejectionReason.trim(),
          rejected_at: new Date().toISOString(),
          updated_at: new Date().toISOString(),
        };
      }
      commitWorkspace(updateHypothesis(workspace, updated));
    }, "贡献假设已拒绝并保留审计原因。");
  };

  const completeTask = (task: CandidateHypothesisLearningTask) => void runMutation(
    `task:${task.task_id}`,
    async () => {
      if (!workspace) return;
      const evidence = (taskEvidence[task.task_id] || "").trim();
      let updated: CandidateHypothesisLearningTask;
      if (live) {
        updated = await completeCandidateHypothesisLearningTask(
          task.task_id,
          task.revision,
          evidence,
        );
      } else {
        updated = {
          ...task,
          status: "completed",
          revision: task.revision + 1,
          completion_evidence: evidence,
          completed_at: new Date().toISOString(),
          updated_at: new Date().toISOString(),
        };
      }
      commitWorkspace({
        ...workspace,
        learningTasks: workspace.learningTasks.map((item) => (
          item.task_id === updated.task_id ? updated : item
        )),
      });
      setTaskEvidence((current) => ({ ...current, [task.task_id]: "" }));
    },
    "复习任务已凭本人提供的证据完成。",
  );

  const statusCounts = useMemo(() => ({
    pending: workspace?.hypotheses.filter((item) => ["draft", "needs_review"].includes(item.status)).length ?? 0,
    confirmed: workspace?.hypotheses.filter((item) => item.status === "confirmed").length ?? 0,
    tasks: workspace?.learningTasks.filter((item) => item.status === "pending").length ?? 0,
  }), [workspace]);

  return <div className="contribution-overlay-backdrop">
    <div
      className="contribution-overlay"
      ref={dialogRef}
      role="dialog"
      aria-modal="true"
      aria-labelledby="contribution-overlay-title"
      aria-describedby="contribution-overlay-description"
    >
      <header className="contribution-overlay-header">
        <button className="contribution-back" type="button" onClick={onClose} aria-label="返回面试与学习">
          <ArrowLeft size={18} /><span>返回面试与学习</span>
        </button>
        <div>
          <span>T-009 · PROJECT / PAPER MEMORY ASSIST</span>
          <h1 id="contribution-overlay-title">项目 / 论文贡献假设</h1>
          <p id="contribution-overlay-description">按岗位组织回忆、追问和最小验证；事实底稿不会被岗位化推断改写。</p>
        </div>
        <span className={`contribution-mode ${live ? "live" : "demo"}`}>{live ? "真实私有工作区" : "演示模式 · 仅内存"}</span>
        <button ref={closeRef} className="contribution-close" type="button" onClick={onClose} aria-label="关闭贡献假设工作台"><X size={19} /></button>
      </header>

      <div className="contribution-overlay-layout">
        <aside className="contribution-job-sidebar" aria-label="目标岗位">
          <label htmlFor="contribution-job-select">按岗位查看</label>
          <select
            id="contribution-job-select"
            value={opportunityId}
            disabled={Boolean(busy)}
            onChange={(event) => setOpportunityId(event.target.value)}
          >
            {!opportunities.length && <option value="">暂无岗位</option>}
            {opportunities.map((item) => <option value={item.id} key={item.id}>{item.company} · {item.title}</option>)}
          </select>
          <nav>
            {opportunities.map((item) => <button
              type="button"
              className={item.id === opportunityId ? "active" : ""}
              key={item.id}
              disabled={Boolean(busy)}
              onClick={() => setOpportunityId(item.id)}
            >
              <span>{item.company.slice(0, 1)}</span>
              <span><strong>{item.title}</strong><small>{item.company}</small></span>
            </button>)}
          </nav>
          <div className="contribution-job-summary">
            <section><strong>{statusCounts.pending}</strong><small>待核对 / 复习</small></section>
            <section><strong>{statusCounts.confirmed}</strong><small>本人已确认</small></section>
            <section><strong>{statusCounts.tasks}</strong><small>待完成任务</small></section>
          </div>
        </aside>

        <main className="contribution-main" aria-busy={loadState === "loading"}>
          <section className="contribution-policy-banner">
            <ShieldCheck size={21} />
            <div><strong>贡献假设不是候选人事实</strong><p>未确认内容仅用于学习 / 回忆；确认也只授权本次勾选的用途，岗位化推断不会写回事实底稿。</p></div>
          </section>

          <header className="contribution-toolbar">
            <div>
              <span>当前岗位</span>
              <h2>{selectedOpportunity ? `${selectedOpportunity.company} · ${selectedOpportunity.title}` : "尚未选择岗位"}</h2>
              <small>同一项目或论文可因岗位不同形成不同重点；来源声明和来源指纹保持不变。</small>
            </div>
            <button className="primary" type="button" disabled={!selectedOpportunity || Boolean(busy)} onClick={generate}>
              {busy === "generate" ? <LoaderCircle className="spin" size={16} /> : <Sparkles size={16} />}
              {busy === "generate" ? "正在生成…" : "按当前岗位说明生成 / 刷新"}
            </button>
          </header>

          {conflict && <section className="contribution-conflict" role="alert">
            <CircleAlert size={19} />
            <div><strong>检测到并发更新或来源变化</strong><p>{conflict}</p></div>
            <button className="secondary" type="button" onClick={() => void load()}><RefreshCw size={14} /> 刷新最新版本</button>
          </section>}
          {operationError && <section className="contribution-operation-error" role="alert"><XCircle size={18} /><span>{operationError}</span></section>}

          {loadState === "loading" && <div className="contribution-load-state" role="status"><LoaderCircle className="spin" size={28} /><strong>正在读取候选贡献假设…</strong><p>正在加载岗位、来源声明和本人复习任务。</p></div>}
          {loadState === "error" && <div className="contribution-load-state error" role="alert"><CircleAlert size={28} /><strong>真实工作区加载失败</strong><p>{loadError}</p><small>真实模式不会回退到演示数据。</small><button className="secondary" type="button" onClick={() => void load()}><RefreshCw size={14} /> 重新加载</button></div>}
          {loadState === "empty" && <div className="contribution-load-state empty"><FileText size={30} /><strong>当前岗位还没有贡献假设</strong><p>可从项目、论文和工作证据生成岗位化回忆提示；生成结果仍需本人逐条核对。</p><button className="primary" type="button" disabled={!selectedOpportunity || Boolean(busy)} onClick={generate}><Sparkles size={15} /> 生成第一批假设</button></div>}

          {loadState === "ready" && workspace && <div className="contribution-card-list">
            {workspace.hypotheses.map((hypothesis) => {
              const hypothesisTasks = workspace.learningTasks.filter(
                (item) => item.hypothesis_id === hypothesis.hypothesis_id,
              );
              const unconfirmed = hypothesis.status !== "confirmed";
              return <article className={`contribution-card status-${hypothesis.status}`} key={hypothesis.hypothesis_id}>
                <header className="contribution-card-header">
                  <div>
                    <span className={`contribution-status status-${hypothesis.status}`}>{STATUS_LABELS[hypothesis.status] || hypothesis.status}</span>
                    <h3>{hypothesis.title}</h3>
                    <small>{TRIGGER_LABELS[hypothesis.trigger_kind] || hypothesis.trigger_kind} · 版本 {hypothesis.revision} · 更新 {new Date(hypothesis.updated_at).toLocaleString("zh-CN")}</small>
                  </div>
                  <div className="contribution-confidence" aria-label={`置信度 ${hypothesis.confidence}%`}>
                    <strong>{hypothesis.confidence}</strong><span>%</span><small>推断置信度</small>
                  </div>
                </header>

                {unconfirmed ? <section className="contribution-unconfirmed">
                  <BookOpenCheck size={17} />
                  <div><strong>仅限学习 / 回忆</strong><span>待本人核对的岗位化推断，不作为本人事实。</span></div>
                </section> : <section className="contribution-confirmed-scopes">
                  <CheckCircle2 size={17} />
                  <div><strong>本人已确认的独立用途</strong><span>{hypothesis.use_scopes.map((scope) => USE_SCOPE_OPTIONS.find((item) => item.value === scope)?.label || scope).join(" · ")}</span></div>
                </section>}

                <section className="contribution-hypothesis-text">
                  <span><Target size={16} /> 岗位化贡献假设</span>
                  <p>{hypothesis.hypothesis_text}</p>
                </section>

                <div className="contribution-detail-grid">
                  <section>
                    <h4>推断依据</h4>
                    {hypothesis.inference_basis.map((item, index) => <p key={`${item.kind}:${index}`}><span>{index + 1}</span>{basisText(item)}</p>)}
                  </section>
                  <section>
                    <h4>可能被追问</h4>
                    {hypothesis.follow_up_points.length ? <ul>{hypothesis.follow_up_points.map((item) => <li key={item}>{item}</li>)}</ul> : <small>暂无追问草稿</small>}
                  </section>
                  <section>
                    <h4>需要复习</h4>
                    {hypothesis.review_topics.length ? <ul>{hypothesis.review_topics.map((item) => <li key={item}>{item}</li>)}</ul> : <small>暂无复习项</small>}
                  </section>
                  <section>
                    <h4>最小验证任务</h4>
                    {hypothesis.minimal_verification_tasks.length ? <ul>{hypothesis.minimal_verification_tasks.map((item) => <li key={item}>{item}</li>)}</ul> : <small>暂无验证任务</small>}
                  </section>
                </div>

                <section className="contribution-source-declaration">
                  <FileText size={16} />
                  <div><strong>来源声明</strong><p>证据 {hypothesis.source_evidence_id} · 绑定声明 {hypothesis.source_claim_ids.length} 条 · 指纹 {hypothesis.source_fingerprint.slice(0, 12)}…</p><small>只能复用绑定的、仍有效且已由本人确认的原子声明；不能复制这段假设冒充经历。</small></div>
                </section>

                {hypothesis.status === "rejected" && <p className="contribution-rejection"><XCircle size={15} /> 拒绝原因：{hypothesis.rejection_reason}</p>}

                {hypothesis.status !== "rejected" && <div className="contribution-actions">
                  <button type="button" className="secondary" disabled={Boolean(busy)} onClick={() => openEditor(hypothesis, "edit")}><FilePenLine size={14} /> 逐条编辑</button>
                  {hypothesis.status !== "needs_review" && <button type="button" className="secondary" disabled={Boolean(busy)} onClick={() => markNeedsReview(hypothesis)}><GraduationCap size={14} /> 做过但细节需复习</button>}
                  <button type="button" className="primary" disabled={Boolean(busy)} onClick={() => openEditor(hypothesis, "confirm")}><CheckCircle2 size={14} /> {hypothesis.status === "confirmed" ? "调整用途" : "本人确认并选用途"}</button>
                  <button type="button" className="danger-subtle" disabled={Boolean(busy)} onClick={() => openEditor(hypothesis, "reject")}><XCircle size={14} /> 拒绝</button>
                </div>}

                {editor.id === hypothesis.hypothesis_id && editor.mode === "edit" && draft && <form className="contribution-editor" onSubmit={(event) => saveEdit(event, hypothesis)}>
                  <header><div><FilePenLine size={17} /><span><strong>编辑这条假设</strong><small>保存后回到待本人核对状态，已有用途同时清空。</small></span></div><button type="button" onClick={closeEditor} aria-label="关闭编辑"><X size={16} /></button></header>
                  <label><span>岗位化贡献假设</span><textarea required maxLength={4000} rows={5} value={draft.hypothesisText} onChange={(event) => setDraft({ ...draft, hypothesisText: event.target.value })} /></label>
                  <label><span>置信度（0–100）</span><input type="number" min={0} max={100} value={draft.confidence} onChange={(event) => setDraft({ ...draft, confidence: Number(event.target.value) })} /></label>
                  <div className="contribution-editor-grid">
                    <label><span>可能被追问（每行一条）</span><textarea rows={4} value={draft.followUpPoints} onChange={(event) => setDraft({ ...draft, followUpPoints: event.target.value })} /></label>
                    <label><span>需要复习（每行一条）</span><textarea rows={4} value={draft.reviewTopics} onChange={(event) => setDraft({ ...draft, reviewTopics: event.target.value })} /></label>
                    <label><span>最小验证任务（每行一条）</span><textarea rows={4} value={draft.minimalVerificationTasks} onChange={(event) => setDraft({ ...draft, minimalVerificationTasks: event.target.value })} /></label>
                  </div>
                  <footer><button type="button" className="secondary" onClick={closeEditor}>取消</button><button className="primary" disabled={Boolean(busy) || !draft.hypothesisText.trim()}><Save size={14} /> {busy.startsWith("edit:") ? "正在保存…" : "保存为待核对"}</button></footer>
                </form>}

                {editor.id === hypothesis.hypothesis_id && editor.mode === "confirm" && <form className="contribution-editor contribution-confirm-editor" onSubmit={(event) => confirmHypothesis(event, hypothesis)}>
                  <header><div><CheckCircle2 size={17} /><span><strong>本人确认并独立选择用途</strong><small>四个 scope 互不联动，至少明确勾选一个。</small></span></div><button type="button" onClick={closeEditor} aria-label="关闭用途确认"><X size={16} /></button></header>
                  <fieldset>
                    <legend>允许用途</legend>
                    {USE_SCOPE_OPTIONS.map((option) => <label key={option.value}>
                      <input
                        type="checkbox"
                        checked={useScopes.includes(option.value)}
                        onChange={(event) => setUseScopes((current) => event.target.checked
                          ? [...current, option.value]
                          : current.filter((item) => item !== option.value))}
                      />
                      <span><strong>{option.label}</strong><small>{option.description}</small></span>
                    </label>)}
                  </fieldset>
                  <p className="contribution-confirm-warning"><ShieldCheck size={15} /> 我已核对这条岗位化推断与绑定来源；假设本身不是新增经历。</p>
                  <footer><button type="button" className="secondary" onClick={closeEditor}>取消</button><button className="primary" disabled={Boolean(busy) || !useScopes.length}>{busy.startsWith("confirm:") ? "正在确认…" : "本人确认所选用途"}</button></footer>
                </form>}

                {editor.id === hypothesis.hypothesis_id && editor.mode === "reject" && <form className="contribution-editor contribution-reject-editor" onSubmit={(event) => rejectHypothesis(event, hypothesis)}>
                  <header><div><XCircle size={17} /><span><strong>拒绝这条贡献假设</strong><small>原因会保留在审计记录中。</small></span></div><button type="button" onClick={closeEditor} aria-label="关闭拒绝表单"><X size={16} /></button></header>
                  <label><span>拒绝原因</span><textarea required maxLength={1000} rows={3} value={rejectionReason} onChange={(event) => setRejectionReason(event.target.value)} placeholder="例如：把团队工作误写成了本人贡献，需要重新整理来源。" /></label>
                  <footer><button type="button" className="secondary" onClick={closeEditor}>取消</button><button className="danger" disabled={Boolean(busy) || rejectionReason.trim().length < 2}>{busy.startsWith("reject:") ? "正在记录…" : "确认拒绝并留痕"}</button></footer>
                </form>}

                <LearningTasks
                  tasks={hypothesisTasks}
                  busy={busy}
                  evidence={taskEvidence}
                  onEvidence={(taskId, value) => setTaskEvidence((current) => ({ ...current, [taskId]: value }))}
                  onComplete={completeTask}
                />
              </article>;
            })}
            <footer className="contribution-completion-policy"><ShieldCheck size={15} />{workspace.completionPolicy}</footer>
          </div>}
        </main>
      </div>
    </div>
  </div>;
}
