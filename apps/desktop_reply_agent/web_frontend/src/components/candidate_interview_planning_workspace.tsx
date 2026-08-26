import {
  CalendarClock,
  CheckCircle2,
  CircleAlert,
  Clock3,
  GraduationCap,
  ListChecks,
  RefreshCw,
  ShieldCheck,
  Sparkles,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";
import type { FormEvent, KeyboardEvent } from "react";
import {
  completeCandidateInterviewLabSession,
  completeCandidatePreparationTask,
  completeCandidatePreparationTaskFromInterview,
  confirmCandidateInterviewEvent,
  createCandidateInterviewEvent,
  createCandidateInterviewLabSession,
  evaluateCandidateInterviewLabAnswer,
  generateCandidateInterviewLabQuestions,
  generateCandidatePreparationSchedule,
  loadCandidateInterviewLabSession,
  loadCandidateInterviewPlanningWorkspace,
  recommendCandidatePreparationBudget,
  retryCandidateInterviewLabSession,
  saveCandidatePreparationBudget,
  submitCandidateInterviewLabAnswer,
} from "../api";
import type {
  CandidateInterviewLabDetail,
  CandidateInterviewPlanningWorkspace,
  CandidatePreparationTaskRequest,
  CandidatePreparationTaskType,
  CandidateScheduledLearningTask,
} from "../api";

interface CandidateInterviewPlanningWorkspaceProps {
  live: boolean;
  opportunities: Array<{ id: string; company: string; title: string }>;
  notify: (message: string, tone?: "success" | "error" | "info") => void;
}

type WorkspaceTab = "calendar" | "budget" | "schedule" | "lab";

const TASK_TYPE_LABELS: Record<CandidatePreparationTaskType, string> = {
  knowledge_card: "知识卡片",
  concept_explanation: "概念讲解",
  quick_notes: "速记笔记",
  project_recall: "项目回忆",
  company_scenario: "企业场景题",
  coding_practice: "编码练习",
  mock_qa: "模拟问答",
  error_review: "错题复盘",
  spaced_review: "间隔复习",
};

const TABS: Array<{ id: WorkspaceTab; label: string }> = [
  { id: "calendar", label: "面试日程" },
  { id: "budget", label: "时间预算" },
  { id: "schedule", label: "自适应计划" },
  { id: "lab", label: "真人练习" },
];

const DIMENSION_LABELS: Record<string, string> = {
  relevance: "切题度",
  structure: "结构",
  technicalAccuracy: "专业深度",
  evidenceQuality: "证据质量",
  clarity: "表达清晰度",
  honesty: "事实诚实度",
  evidence: "证据",
  depth: "专业深度",
  communication: "表达",
  risk_control: "事实边界",
};

function splitLines(value: string): string[] {
  return value
    .split(/[,，\n]/)
    .map((item) => item.trim())
    .filter(Boolean);
}

function awareIso(value: string): string {
  const parsed = new Date(value);
  if (!value || Number.isNaN(parsed.getTime())) {
    throw new Error("请填写有效的日期和时间");
  }
  return parsed.toISOString();
}

async function sha256(value: string): Promise<string> {
  const bytes = new TextEncoder().encode(value);
  const digest = await crypto.subtle.digest("SHA-256", bytes);
  return Array.from(new Uint8Array(digest))
    .map((item) => item.toString(16).padStart(2, "0"))
    .join("");
}

function formatDateTime(value: string): string {
  if (!value) return "尚未安排";
  const parsed = new Date(value);
  return Number.isNaN(parsed.getTime())
    ? value
    : new Intl.DateTimeFormat("zh-CN", {
        month: "numeric",
        day: "numeric",
        hour: "2-digit",
        minute: "2-digit",
      }).format(parsed);
}

export function CandidateInterviewPlanningWorkspace({
  live,
  opportunities,
  notify,
}: CandidateInterviewPlanningWorkspaceProps) {
  const [workspace, setWorkspace] =
    useState<CandidateInterviewPlanningWorkspace | null>(null);
  const [loadError, setLoadError] = useState("");
  const [busy, setBusy] = useState("");
  const [tab, setTab] = useState<WorkspaceTab>("calendar");
  const [eventDraft, setEventDraft] = useState({
    opportunityId: opportunities[0]?.id ?? "",
    roundName: "",
    eventType: "interview" as "interview" | "written_test",
    attendanceMode: "online" as "online" | "offline" | "hybrid",
    locationAddress: "",
    meetingUrl: "",
    startsAt: "",
    endsAt: "",
    responseDeadlineAt: "",
    travelBufferBeforeMinutes: 0,
    travelBufferAfterMinutes: 0,
  });
  const [budgetDraft, setBudgetDraft] = useState({
    periodStart: "",
    periodEnd: "",
    totalMinutes: 300,
    dailyMaxMinutes: 120,
    minimumBreakMinutes: 15,
    windowKind: "available" as "available" | "unavailable" | "rest",
    windowStartsAt: "",
    windowEndsAt: "",
    note: "",
  });
  const [budgetWindows, setBudgetWindows] = useState<Array<{
    windowKind: "available" | "unavailable" | "rest";
    startsAt: string;
    endsAt: string;
    note: string;
  }>>([]);
  const [requestDraft, setRequestDraft] = useState({
    opportunityId: opportunities[0]?.id ?? "",
    canonicalSkillKey: "",
    taskType: "knowledge_card" as CandidatePreparationTaskType,
    taskScope: "shared_skill" as "shared_skill" | "company_specific" | "job_specific",
    title: "",
    whyLearn: "",
    requirementRefs: "",
    possibleQuestions: "",
    sourceRefs: "candidate_web_manual_request",
    prerequisiteSkillKeys: "",
    estimatedMinutes: 30,
    dueAt: "",
    roleValueScore: 70,
    passProbabilityScore: 60,
  });
  const [scheduleRequests, setScheduleRequests] =
    useState<CandidatePreparationTaskRequest[]>([]);
  const [availableDayCount, setAvailableDayCount] = useState(5);
  const [budgetRecommendation, setBudgetRecommendation] = useState<{
    recommendedTotalMinutes: number;
    recommendedDailyMaxMinutes: number;
    rationale: string;
  } | null>(null);
  const [completionTaskId, setCompletionTaskId] = useState("");
  const [completionDraft, setCompletionDraft] = useState({
    sourceRef: "candidate_web_user_practice",
    summary: "",
    score: "",
  });
  const [labSession, setLabSession] =
    useState<CandidateInterviewLabDetail | null>(null);
  const [labDraft, setLabDraft] = useState({
    opportunityId: opportunities[0]?.id ?? "",
    roundType: "technical",
    difficulty: "normal",
    questionCount: 1,
  });
  const [answerText, setAnswerText] = useState("");

  const refresh = useCallback(async (signal?: AbortSignal) => {
    if (!live) return;
    try {
      const loaded = await loadCandidateInterviewPlanningWorkspace(signal);
      setWorkspace(loaded);
      setLoadError("");
    } catch (value) {
      if (value instanceof DOMException && value.name === "AbortError") return;
      setLoadError(value instanceof Error ? value.message : "面试排程读取失败");
    }
  }, [live]);

  useEffect(() => {
    const controller = new AbortController();
    void refresh(controller.signal);
    return () => controller.abort();
  }, [refresh]);

  useEffect(() => {
    const firstOpportunityId = opportunities[0]?.id ?? "";
    if (!eventDraft.opportunityId && firstOpportunityId) {
      setEventDraft((current) => ({ ...current, opportunityId: firstOpportunityId }));
    }
    if (!requestDraft.opportunityId && firstOpportunityId) {
      setRequestDraft((current) => ({ ...current, opportunityId: firstOpportunityId }));
    }
    if (!labDraft.opportunityId && firstOpportunityId) {
      setLabDraft((current) => ({ ...current, opportunityId: firstOpportunityId }));
    }
  }, [eventDraft.opportunityId, labDraft.opportunityId, opportunities, requestDraft.opportunityId]);

  const mutate = async <T,>(
    label: string,
    operation: () => Promise<T>,
    success: string,
    consume: (value: T) => void,
  ) => {
    setBusy(label);
    try {
      const value = await operation();
      consume(value);
      notify(success);
    } catch (error) {
      notify(error instanceof Error ? error.message : `${label}失败`, "error");
    } finally {
      setBusy("");
    }
  };

  const tabKeyboard = (event: KeyboardEvent<HTMLDivElement>) => {
    if (!['ArrowLeft', 'ArrowRight'].includes(event.key)) return;
    event.preventDefault();
    const index = TABS.findIndex((item) => item.id === tab);
    const delta = event.key === "ArrowRight" ? 1 : -1;
    const next = TABS[(index + delta + TABS.length) % TABS.length];
    setTab(next.id);
    document.getElementById(`interview-planning-tab-${next.id}`)?.focus();
  };

  const submitEvent = async (event: FormEvent) => {
    event.preventDefault();
    const fingerprint = await sha256(JSON.stringify(eventDraft));
    await mutate(
      "create-event",
      () => createCandidateInterviewEvent({
        ...eventDraft,
        startsAt: awareIso(eventDraft.startsAt),
        endsAt: awareIso(eventDraft.endsAt),
        responseDeadlineAt: awareIso(eventDraft.responseDeadlineAt),
        timezone: "UTC",
        sourceConversationId: "",
        sourceMessageFingerprint: fingerprint,
        proposedBy: "user",
      }),
      "已保存为本地待确认日程；没有回复 HR。",
      setWorkspace,
    );
  };

  const submitBudget = async (event: FormEvent) => {
    event.preventDefault();
    if (!budgetWindows.length) {
      notify("请先加入至少一个可学习、不可用或休息时间窗。", "error");
      return;
    }
    await mutate(
      "save-budget",
      () => saveCandidatePreparationBudget({
        expectedCurrentBudgetId: workspace?.budget?.budgetId ?? "",
        periodStart: budgetDraft.periodStart,
        periodEnd: budgetDraft.periodEnd,
        timezone: "UTC",
        totalMinutes: budgetDraft.totalMinutes,
        dailyMaxMinutes: budgetDraft.dailyMaxMinutes,
        minimumBreakMinutes: budgetDraft.minimumBreakMinutes,
        windows: budgetWindows,
      }),
      "本人已保存新的不可变时间预算版本。",
      (value) => {
        setWorkspace(value);
        setBudgetWindows([]);
      },
    );
  };

  const addBudgetWindow = () => {
    try {
      const startsAt = awareIso(budgetDraft.windowStartsAt);
      const endsAt = awareIso(budgetDraft.windowEndsAt);
      if (new Date(endsAt) <= new Date(startsAt)) {
        throw new Error("时间窗结束时间必须晚于开始时间");
      }
      setBudgetWindows((current) => [...current, {
        windowKind: budgetDraft.windowKind,
        startsAt,
        endsAt,
        note: budgetDraft.note.trim(),
      }]);
      setBudgetDraft((current) => ({
        ...current,
        windowStartsAt: "",
        windowEndsAt: "",
        note: "",
      }));
      notify("时间窗已加入本次预算快照。", "info");
    } catch (error) {
      notify(error instanceof Error ? error.message : "时间窗无效", "error");
    }
  };

  const addScheduleRequest = (event: FormEvent) => {
    event.preventDefault();
    const request: CandidatePreparationTaskRequest = {
      opportunityId: requestDraft.opportunityId,
      canonicalSkillKey: requestDraft.canonicalSkillKey.trim(),
      taskType: requestDraft.taskType,
      taskScope: requestDraft.taskScope,
      title: requestDraft.title.trim(),
      whyLearn: requestDraft.whyLearn.trim(),
      requirementRefs: splitLines(requestDraft.requirementRefs),
      possibleQuestions: splitLines(requestDraft.possibleQuestions),
      sourceRefs: splitLines(requestDraft.sourceRefs),
      prerequisiteSkillKeys: splitLines(requestDraft.prerequisiteSkillKeys),
      estimatedMinutes: requestDraft.estimatedMinutes,
      dueAt: awareIso(requestDraft.dueAt),
      roleValueScore: requestDraft.roleValueScore,
      passProbabilityScore: requestDraft.passProbabilityScore,
    };
    if (!request.requirementRefs.length) {
      notify("至少填写一个岗位要求引用标识。", "error");
      return;
    }
    setScheduleRequests((current) => [...current, request]);
    setRequestDraft((current) => ({
      ...current,
      canonicalSkillKey: "",
      title: "",
      whyLearn: "",
      requirementRefs: "",
      possibleQuestions: "",
      prerequisiteSkillKeys: "",
    }));
    notify("学习请求已加入待排程清单。", "info");
  };

  const runSchedule = async () => {
    if (!workspace?.budget || !scheduleRequests.length) return;
    await mutate(
      "generate-schedule",
      () => generateCandidatePreparationSchedule({
        budgetId: workspace.budget!.budgetId,
        expectedLatestRunId: workspace.schedule?.run.runId ?? "",
        requests: scheduleRequests,
      }),
      "已按截止时间、岗位价值、通过概率、前置关系和技能复用重新排程。",
      (value) => {
        setWorkspace(value);
        setScheduleRequests([]);
      },
    );
  };

  const recommendBudget = async () => {
    if (!scheduleRequests.length) return;
    await mutate(
      "recommend-budget",
      () => recommendCandidatePreparationBudget({
        availableDayCount,
        requests: scheduleRequests,
      }),
      "预算建议已按去重后的任务生成；是否采用仍由本人决定。",
      (value) => setBudgetRecommendation(value.recommendation),
    );
  };

  const completeTask = async (task: CandidateScheduledLearningTask) => {
    await mutate(
      `complete-task-${task.taskId}`,
      () => completeCandidatePreparationTask(task.taskId, {
        expectedRevision: task.revision,
        sourceRef: completionDraft.sourceRef,
        summary: completionDraft.summary,
        score: completionDraft.score === "" ? null : Number(completionDraft.score),
      }),
      "本人练习证据已记录，任务已完成。",
      (value) => {
        setWorkspace(value);
        setCompletionTaskId("");
        setCompletionDraft((current) => ({ ...current, summary: "", score: "" }));
      },
    );
  };

  const openLabSession = async (sessionId: string) => {
    await mutate(
      `load-lab-${sessionId}`,
      () => loadCandidateInterviewLabSession(sessionId),
      "练习记录已载入。",
      (value) => setLabSession(value.interviewSession),
    );
  };

  const createLab = async (event: FormEvent) => {
    event.preventDefault();
    await mutate(
      "create-lab",
      () => createCandidateInterviewLabSession(labDraft),
      "真人练习会话已创建；没有 AI 代答。",
      (value) => setLabSession(value.interviewSession),
    );
  };

  const currentQuestion = useMemo(() => {
    if (!labSession) return undefined;
    return labSession.questions.find(
      (question) => !labSession.turns.some(
        (turn) => turn.questionId === question.questionId && turn.speaker === "user_candidate",
      ),
    ) ?? labSession.questions[0];
  }, [labSession]);

  const pendingEvaluationTurn = useMemo(() => {
    if (!labSession) return undefined;
    return [...labSession.turns].reverse().find(
      (turn) => turn.speaker === "user_candidate"
        && !labSession.evaluations.some((item) => item.answerTurnId === turn.turnId),
    );
  }, [labSession]);

  const latestEvaluation = labSession?.evaluations.at(-1);
  const schedulableTasks = workspace?.schedule?.tasks.filter(
    (task) => task.status === "scheduled",
  ) ?? [];
  const planningOpportunityOptions = workspace?.opportunities.map((item) => ({
    id: item.opportunityId,
    company: item.companyName,
    title: item.jobTitle,
  })) ?? opportunities;
  const selectedRequirementOptions = workspace?.opportunities.find(
    (item) => item.opportunityId === requestDraft.opportunityId,
  )?.requirements ?? [];

  if (!live) {
    return <article className="panel interview-planning-shell interview-planning-unavailable">
      <ShieldCheck size={24} />
      <div><span>仅使用真实数据</span><h2>面试排程与真人练习</h2>
        <p>演示模式不会构造日程、冲突、预算、评分或掌握证据。切换到真实本地工作区后再使用。</p></div>
    </article>;
  }

  if (!workspace && !loadError) {
    return <article className="panel interview-planning-shell interview-planning-loading">
      <RefreshCw className="spin" size={22} /><p>正在读取真实面试排程与练习记录…</p>
    </article>;
  }

  if (loadError) {
    return <article className="panel interview-planning-shell interview-planning-unavailable">
      <CircleAlert size={24} /><div><h2>面试排程暂不可用</h2><p>{loadError}</p></div>
      <button type="button" onClick={() => void refresh()}>重新读取</button>
    </article>;
  }

  if (!workspace?.available) {
    return <article className="panel interview-planning-shell interview-planning-unavailable">
      <CircleAlert size={24} /><div><span>不使用演示数据替代</span><h2>面试排程数据尚未就绪</h2>
        <p>{workspace?.unavailableReason || "需要先完成本地数据迁移。"}</p></div>
    </article>;
  }

  return <section className="panel interview-planning-shell" aria-labelledby="interview-planning-title">
    <header className="interview-planning-header">
      <div><span>面试安排与练习控制</span><h2 id="interview-planning-title">面试日程、准备预算与真人练习</h2>
        <p>HR 提议只进入待确认；冲突建议不代替本人承诺；只有真人练习或评估证据能完成任务。</p></div>
      <div className="interview-planning-safety"><ShieldCheck size={17} /><span><strong>候选人主档案</strong><small>零 HR 消息 · 零外部承诺 · AI 不判定掌握</small></span></div>
    </header>

    <div className="interview-planning-tabs" role="tablist" aria-label="面试规划功能" onKeyDown={tabKeyboard}>
      {TABS.map((item) => <button
        id={`interview-planning-tab-${item.id}`}
        role="tab"
        aria-selected={tab === item.id}
        aria-controls={`interview-planning-panel-${item.id}`}
        tabIndex={tab === item.id ? 0 : -1}
        className={tab === item.id ? "selected" : ""}
        key={item.id}
        onClick={() => setTab(item.id)}
      >{item.label}</button>)}
    </div>

    {tab === "calendar" && <div id="interview-planning-panel-calendar" role="tabpanel" className="interview-planning-panel">
      <section className="interview-planning-grid">
        <form className="interview-planning-form" onSubmit={(event) => void submitEvent(event)}>
          <header><CalendarClock size={18} /><div><h3>添加本地日程提议</h3><small>点击保存后仍是待本人确认，不会回复 HR</small></div></header>
          <label><span>岗位</span><select required value={eventDraft.opportunityId} onChange={(event) => setEventDraft({ ...eventDraft, opportunityId: event.target.value })}>
            <option value="">请选择岗位</option>{planningOpportunityOptions.map((item) => <option value={item.id} key={item.id}>{item.company} · {item.title}</option>)}
          </select></label>
          <label><span>轮次</span><input required maxLength={160} value={eventDraft.roundName} onChange={(event) => setEventDraft({ ...eventDraft, roundName: event.target.value })} placeholder="例如：技术一面" /></label>
          <div className="interview-planning-form-row"><label><span>类型</span><select value={eventDraft.eventType} onChange={(event) => setEventDraft({ ...eventDraft, eventType: event.target.value as "interview" | "written_test" })}><option value="interview">面试</option><option value="written_test">笔试</option></select></label>
            <label><span>形式</span><select value={eventDraft.attendanceMode} onChange={(event) => setEventDraft({ ...eventDraft, attendanceMode: event.target.value as "online" | "offline" | "hybrid" })}><option value="online">线上</option><option value="offline">线下</option><option value="hybrid">混合</option></select></label></div>
          <label><span>开始</span><input required type="datetime-local" value={eventDraft.startsAt} onChange={(event) => setEventDraft({ ...eventDraft, startsAt: event.target.value })} /></label>
          <label><span>结束</span><input required type="datetime-local" value={eventDraft.endsAt} onChange={(event) => setEventDraft({ ...eventDraft, endsAt: event.target.value })} /></label>
          <label><span>回复截止</span><input required type="datetime-local" value={eventDraft.responseDeadlineAt} onChange={(event) => setEventDraft({ ...eventDraft, responseDeadlineAt: event.target.value })} /></label>
          <div className="interview-planning-form-row"><label><span>前置交通缓冲（分钟）</span><input type="number" min={0} max={1440} value={eventDraft.travelBufferBeforeMinutes} onChange={(event) => setEventDraft({ ...eventDraft, travelBufferBeforeMinutes: Number(event.target.value) })} /></label>
            <label><span>后置交通缓冲（分钟）</span><input type="number" min={0} max={1440} value={eventDraft.travelBufferAfterMinutes} onChange={(event) => setEventDraft({ ...eventDraft, travelBufferAfterMinutes: Number(event.target.value) })} /></label></div>
          <label><span>地址（线下时填写）</span><input value={eventDraft.locationAddress} onChange={(event) => setEventDraft({ ...eventDraft, locationAddress: event.target.value })} /></label>
          <label><span>会议链接（线上时填写）</span><input value={eventDraft.meetingUrl} onChange={(event) => setEventDraft({ ...eventDraft, meetingUrl: event.target.value })} /></label>
          <button className="primary" type="submit" disabled={Boolean(busy) || !planningOpportunityOptions.length}>保存为待确认日程</button>
        </form>
        <div className="interview-event-list">
          <header><h3>真实日程</h3><span>{workspace.events.length} 条</span></header>
          {!workspace.events.length && <div className="interview-planning-empty"><CalendarClock size={25} /><strong>还没有面试或笔试日程</strong><p>收到 HR 时间提议或本人添加后才会出现。</p></div>}
          {workspace.events.map((item) => <article key={item.eventId} className={item.confirmationStatus === "confirmed" ? "confirmed" : "pending"}>
            <header><div><span>{item.companyName} · {item.jobTitle}</span><h4>{item.roundName}</h4></div><em>{item.confirmationStatus === "confirmed" ? "本人已确认" : "待本人确认"}</em></header>
            <p>{formatDateTime(item.startsAt)} — {formatDateTime(item.endsAt)} · {item.attendanceMode === "offline" ? "线下" : "线上/混合"}</p>
            <small>含交通缓冲 {item.travelBufferBeforeMinutes}+{item.travelBufferAfterMinutes} 分钟 · 来源 {item.proposedBy === "hr" ? "HR 提议" : "本人添加"}</small>
            {item.confirmationStatus === "pending_confirmation" && <button type="button" disabled={Boolean(busy)} onClick={() => void mutate(
              `confirm-event-${item.eventId}`,
              () => confirmCandidateInterviewEvent(item.eventId, item.revision),
              "本人已确认本地日程；仍未向 HR 发送消息。",
              setWorkspace,
            )}><CheckCircle2 size={14} /> 本人确认此时间</button>}
          </article>)}
        </div>
      </section>
      {workspace.conflicts.length > 0 && <section className="interview-conflict-list"><header><CircleAlert size={18} /><div><h3>发现 {workspace.conflicts.length} 组时间冲突</h3><small>包括交通缓冲；以下方案均不会自动联系 HR</small></div></header>
        {workspace.conflicts.map((conflict) => <article key={conflict.conflictId}><strong>{formatDateTime(conflict.overlapStartAt)} — {formatDateTime(conflict.overlapEndAt)}</strong><small>{conflict.includesTravelBuffer ? "交通缓冲参与冲突计算" : "面试时段直接重叠"}</small><ul>{conflict.alternatives.map((alternative) => <li key={`${alternative.action}:${alternative.targetEventId}`}>{alternative.explanation}<em>需本人决定</em></li>)}</ul></article>)}
      </section>}
    </div>}

    {tab === "budget" && <div id="interview-planning-panel-budget" role="tabpanel" className="interview-planning-panel interview-planning-grid">
      <form className="interview-planning-form" onSubmit={(event) => void submitBudget(event)}>
        <header><Clock3 size={18} /><div><h3>新建不可变预算快照</h3><small>旧版本保留审计，不在原记录上覆盖</small></div></header>
        <div className="interview-planning-form-row"><label><span>周期开始</span><input required type="date" value={budgetDraft.periodStart} onChange={(event) => setBudgetDraft({ ...budgetDraft, periodStart: event.target.value })} /></label><label><span>周期结束</span><input required type="date" value={budgetDraft.periodEnd} onChange={(event) => setBudgetDraft({ ...budgetDraft, periodEnd: event.target.value })} /></label></div>
        <div className="interview-planning-form-row"><label><span>总预算（分钟）</span><input type="number" min={0} max={100800} value={budgetDraft.totalMinutes} onChange={(event) => setBudgetDraft({ ...budgetDraft, totalMinutes: Number(event.target.value) })} /></label><label><span>每日上限（分钟）</span><input type="number" min={0} max={1440} value={budgetDraft.dailyMaxMinutes} onChange={(event) => setBudgetDraft({ ...budgetDraft, dailyMaxMinutes: Number(event.target.value) })} /></label></div>
        <label><span>任务间最短休息（分钟）</span><input type="number" min={0} max={240} value={budgetDraft.minimumBreakMinutes} onChange={(event) => setBudgetDraft({ ...budgetDraft, minimumBreakMinutes: Number(event.target.value) })} /></label>
        <fieldset><legend>时间窗</legend><label><span>性质</span><select value={budgetDraft.windowKind} onChange={(event) => setBudgetDraft({ ...budgetDraft, windowKind: event.target.value as "available" | "unavailable" | "rest" })}><option value="available">可学习</option><option value="unavailable">不可用</option><option value="rest">休息</option></select></label><label><span>开始</span><input type="datetime-local" value={budgetDraft.windowStartsAt} onChange={(event) => setBudgetDraft({ ...budgetDraft, windowStartsAt: event.target.value })} /></label><label><span>结束</span><input type="datetime-local" value={budgetDraft.windowEndsAt} onChange={(event) => setBudgetDraft({ ...budgetDraft, windowEndsAt: event.target.value })} /></label><label><span>备注</span><input value={budgetDraft.note} onChange={(event) => setBudgetDraft({ ...budgetDraft, note: event.target.value })} /></label><button type="button" onClick={addBudgetWindow}>加入时间窗</button>
          {budgetWindows.length > 0 && <div className="interview-budget-window-drafts">{budgetWindows.map((item, index) => <article key={`${item.startsAt}:${item.endsAt}:${index}`}><span>{item.windowKind === "available" ? "可学习" : item.windowKind === "rest" ? "休息" : "不可用"}</span><small>{formatDateTime(item.startsAt)} — {formatDateTime(item.endsAt)}</small><button type="button" aria-label={`移除第 ${index + 1} 个时间窗`} onClick={() => setBudgetWindows((current) => current.filter((_, currentIndex) => currentIndex !== index))}>移除</button></article>)}</div>}
        </fieldset>
        <button className="primary" disabled={Boolean(busy) || !budgetWindows.length} type="submit">本人确认并保存 {budgetWindows.length} 个时间窗</button>
      </form>
      <div className="interview-budget-current">
        <header><h3>当前预算版本</h3>{workspace.budget && <span>版本 {workspace.budget.revision}</span>}</header>
        {!workspace.budget ? <div className="interview-planning-empty"><Clock3 size={25} /><strong>还没有准备时间预算</strong><p>先由本人确认周期、每日上限与可用/不可用/休息时间。</p></div> : <>
          <section className="interview-budget-metrics"><div><strong>{workspace.budget.totalMinutes}</strong><small>总分钟</small></div><div><strong>{workspace.budget.dailyMaxMinutes}</strong><small>每日上限</small></div><div><strong>{workspace.budget.minimumBreakMinutes}</strong><small>最短休息</small></div></section>
          <p>{workspace.budget.periodStart} — {workspace.budget.periodEnd} · {workspace.budget.timezone}</p>
          {workspace.budget.windows.map((item) => <article key={item.windowId}><em>{item.windowKind === "available" ? "可学习" : item.windowKind === "rest" ? "休息" : "不可用"}</em><span>{formatDateTime(item.startsAt)} — {formatDateTime(item.endsAt)}</span><small>{item.note || "无备注"}</small></article>)}
        </>}
      </div>
    </div>}

    {tab === "schedule" && <div id="interview-planning-panel-schedule" role="tabpanel" className="interview-planning-panel">
      <section className="interview-task-type-catalog"><header><ListChecks size={18} /><div><h3>九类准备任务</h3><small>同一技能选择“跨岗位复用”时自动去重</small></div></header><div>{workspace.taskTypes.map((type) => <span key={type}>{TASK_TYPE_LABELS[type]}</span>)}</div></section>
      <section className="interview-planning-grid">
        <form className="interview-planning-form" onSubmit={addScheduleRequest}>
          <header><GraduationCap size={18} /><div><h3>加入待排程学习请求</h3><small>排序考虑截止时间、岗位价值、通过概率、复用和前置关系</small></div></header>
          <label><span>岗位</span><select required value={requestDraft.opportunityId} onChange={(event) => setRequestDraft({ ...requestDraft, opportunityId: event.target.value, requirementRefs: "" })}><option value="">请选择岗位</option>{planningOpportunityOptions.map((item) => <option value={item.id} key={item.id}>{item.company} · {item.title}</option>)}</select></label>
          <label><span>从已解析岗位要求带入</span><select value="" onChange={(event) => {
            const requirement = selectedRequirementOptions.find((item) => item.requirementId === event.target.value);
            if (!requirement) return;
            setRequestDraft((current) => ({
              ...current,
              canonicalSkillKey: current.canonicalSkillKey || requirement.requirementId,
              title: current.title || `准备：${requirement.canonicalName}`,
              whyLearn: current.whyLearn || requirement.requirementText,
              requirementRefs: Array.from(new Set([...splitLines(current.requirementRefs), requirement.requirementId])).join("\n"),
            }));
          }}><option value="">选择要求（可多次带入）</option>{selectedRequirementOptions.map((item) => <option value={item.requirementId} key={item.requirementId}>{item.canonicalName} · {item.importance}</option>)}</select></label>
          <div className="interview-planning-form-row"><label><span>技能键</span><input required pattern="[A-Za-z0-9][A-Za-z0-9_.:-]*" value={requestDraft.canonicalSkillKey} onChange={(event) => setRequestDraft({ ...requestDraft, canonicalSkillKey: event.target.value })} placeholder="system_design" /></label><label><span>任务类型</span><select value={requestDraft.taskType} onChange={(event) => setRequestDraft({ ...requestDraft, taskType: event.target.value as CandidatePreparationTaskType })}>{workspace.taskTypes.map((type) => <option value={type} key={type}>{TASK_TYPE_LABELS[type]}</option>)}</select></label></div>
          <label><span>复用范围</span><select value={requestDraft.taskScope} onChange={(event) => setRequestDraft({ ...requestDraft, taskScope: event.target.value as "shared_skill" | "company_specific" | "job_specific" })}><option value="shared_skill">跨岗位共享技能（自动去重）</option><option value="company_specific">企业专属</option><option value="job_specific">岗位专属</option></select></label>
          <label><span>任务标题</span><input required value={requestDraft.title} onChange={(event) => setRequestDraft({ ...requestDraft, title: event.target.value })} /></label>
          <label><span>为什么要学</span><textarea required value={requestDraft.whyLearn} onChange={(event) => setRequestDraft({ ...requestDraft, whyLearn: event.target.value })} /></label>
          <label><span>岗位要求引用（逗号/换行）</span><textarea required value={requestDraft.requirementRefs} onChange={(event) => setRequestDraft({ ...requestDraft, requirementRefs: event.target.value })} placeholder="requirement:..." /></label>
          <label><span>可能问题（逗号/换行）</span><textarea value={requestDraft.possibleQuestions} onChange={(event) => setRequestDraft({ ...requestDraft, possibleQuestions: event.target.value })} /></label>
          <label><span>来源引用</span><input value={requestDraft.sourceRefs} onChange={(event) => setRequestDraft({ ...requestDraft, sourceRefs: event.target.value })} /></label>
          <label><span>前置技能键（逗号/换行）</span><input value={requestDraft.prerequisiteSkillKeys} onChange={(event) => setRequestDraft({ ...requestDraft, prerequisiteSkillKeys: event.target.value })} /></label>
          <div className="interview-planning-form-row"><label><span>预计分钟</span><input type="number" min={5} max={1440} value={requestDraft.estimatedMinutes} onChange={(event) => setRequestDraft({ ...requestDraft, estimatedMinutes: Number(event.target.value) })} /></label><label><span>完成截止</span><input required type="datetime-local" value={requestDraft.dueAt} onChange={(event) => setRequestDraft({ ...requestDraft, dueAt: event.target.value })} /></label></div>
          <div className="interview-planning-form-row"><label><span>岗位价值 {requestDraft.roleValueScore}</span><input type="range" min={0} max={100} value={requestDraft.roleValueScore} onChange={(event) => setRequestDraft({ ...requestDraft, roleValueScore: Number(event.target.value) })} /></label><label><span>通过概率影响 {requestDraft.passProbabilityScore}</span><input type="range" min={0} max={100} value={requestDraft.passProbabilityScore} onChange={(event) => setRequestDraft({ ...requestDraft, passProbabilityScore: Number(event.target.value) })} /></label></div>
          <button type="submit">加入清单（{scheduleRequests.length}）</button>
          <div className="interview-budget-recommendation">
            <label><span>预计可准备天数</span><input type="number" min={1} max={366} value={availableDayCount} onChange={(event) => setAvailableDayCount(Number(event.target.value))} /></label>
            <button type="button" disabled={Boolean(busy) || !scheduleRequests.length} onClick={() => void recommendBudget()}>生成可编辑预算建议</button>
            {budgetRecommendation && <article><div><strong>建议总计 {budgetRecommendation.recommendedTotalMinutes} 分钟</strong><small>每日上限 {budgetRecommendation.recommendedDailyMaxMinutes} 分钟 · 仅供参考</small></div><button type="button" onClick={() => {
              setBudgetDraft((current) => ({
                ...current,
                totalMinutes: budgetRecommendation.recommendedTotalMinutes,
                dailyMaxMinutes: budgetRecommendation.recommendedDailyMaxMinutes,
              }));
              setTab("budget");
              notify("建议值已带入预算编辑器，你仍可自由修改后再确认。", "info");
            }}>带入预算编辑</button></article>}
          </div>
          <button className="primary" type="button" disabled={Boolean(busy) || !workspace.budget || !scheduleRequests.length} onClick={() => void runSchedule()}>按当前不可变预算生成计划</button>
        </form>
        <div className="interview-schedule-list">
          <header><h3>当前学习计划</h3>{workspace.schedule && <span>{workspace.schedule.run.scheduledMinutes}/{workspace.schedule.run.totalBudgetMinutes} 分钟</span>}</header>
          {!workspace.schedule?.tasks.length && <div className="interview-planning-empty"><ListChecks size={25} /><strong>还没有自适应学习计划</strong><p>先保存预算，再加入真实岗位要求驱动的任务请求。</p></div>}
          {workspace.schedule?.tasks.map((task) => <article key={task.taskId} className={task.status}>
            <header><div><span>{TASK_TYPE_LABELS[task.taskType]} · {task.taskScope === "shared_skill" ? "跨岗位复用" : "岗位专属"}</span><h4>{task.title}</h4></div><em>{task.status === "completed" ? "已完成" : task.status === "unscheduled" ? "未排入" : "已排程"}</em></header>
            <p>{task.whyLearn}</p><small>{task.status === "unscheduled" ? `原因：${task.unscheduledReason}` : `${formatDateTime(task.scheduledStartAt)} · ${task.estimatedMinutes} 分钟`} · 覆盖 {task.skillReuseCount} 个岗位</small>
            <details><summary>排序与证据边界</summary><p>{task.priorityExplanation}</p><p>任务完成必须附本人练习或 InterviewLab 评估；AI 不能直接标记掌握。</p></details>
            {task.status === "scheduled" && <button type="button" onClick={() => setCompletionTaskId(completionTaskId === task.taskId ? "" : task.taskId)}>提交本人练习证据</button>}
            {completionTaskId === task.taskId && <div className="interview-task-completion"><label><span>证据来源</span><input value={completionDraft.sourceRef} onChange={(event) => setCompletionDraft({ ...completionDraft, sourceRef: event.target.value })} /></label><label><span>本人练习摘要</span><textarea required value={completionDraft.summary} onChange={(event) => setCompletionDraft({ ...completionDraft, summary: event.target.value })} /></label><label><span>可选自评分</span><input type="number" min={0} max={100} value={completionDraft.score} onChange={(event) => setCompletionDraft({ ...completionDraft, score: event.target.value })} /></label><button className="primary" disabled={!completionDraft.summary || Boolean(busy)} type="button" onClick={() => void completeTask(task)}>本人确认完成</button></div>}
          </article>)}
        </div>
      </section>
    </div>}

    {tab === "lab" && <div id="interview-planning-panel-lab" role="tabpanel" className="interview-planning-panel">
      <section className="interview-lab-boundary"><ShieldCheck size={18} /><div><strong>只记录真人回答</strong><p>隐藏评分 rubric 不下发；AI 示例不计入候选人表现；评估只用于本人复盘，不产生录用决策。</p></div></section>
      {!workspace.interviewLab.reasonerAvailable ? <div className="interview-planning-empty"><CircleAlert size={25} /><strong>真实面试推理器尚未配置</strong><p>不会用演示问题或虚构评分替代。</p></div> : <section className="interview-planning-grid">
        <div>
          <form className="interview-planning-form" onSubmit={(event) => void createLab(event)}>
            <header><Sparkles size={18} /><div><h3>开始真人练习</h3><small>候选人本人作答，系统只负责出题、六维评分与复盘</small></div></header>
            <label><span>岗位</span><select required value={labDraft.opportunityId} onChange={(event) => setLabDraft({ ...labDraft, opportunityId: event.target.value })}><option value="">请选择岗位</option>{planningOpportunityOptions.map((item) => <option value={item.id} key={item.id}>{item.company} · {item.title}</option>)}</select></label>
            <div className="interview-planning-form-row"><label><span>轮次</span><select value={labDraft.roundType} onChange={(event) => setLabDraft({ ...labDraft, roundType: event.target.value })}><option value="hr_screen">HR 初筛</option><option value="technical">技术面</option><option value="project_deep_dive">项目深挖</option><option value="manager">主管面</option><option value="pressure">压力面</option><option value="final">终面</option><option value="written_test">笔试</option><option value="comprehensive">综合面</option></select></label><label><span>难度</span><select value={labDraft.difficulty} onChange={(event) => setLabDraft({ ...labDraft, difficulty: event.target.value })}><option value="introductory">入门</option><option value="normal">标准</option><option value="hard">困难</option><option value="pressure">压力</option></select></label></div>
            <label><span>题数</span><input type="number" min={1} max={20} value={labDraft.questionCount} onChange={(event) => setLabDraft({ ...labDraft, questionCount: Number(event.target.value) })} /></label>
            <button className="primary" disabled={Boolean(busy) || !planningOpportunityOptions.length} type="submit">创建真人练习</button>
          </form>
          {workspace.interviewLab.sessions.length > 0 && <div className="interview-lab-history"><h3>历史练习</h3>{workspace.interviewLab.sessions.map((item) => <button type="button" className={labSession?.session.sessionId === item.sessionId ? "selected" : ""} key={item.sessionId} onClick={() => void openLabSession(item.sessionId)}><span>{item.roundType} · {item.difficulty}</span><em>{item.status}</em></button>)}</div>}
        </div>
        <div className="interview-lab-session">
          {!labSession && <div className="interview-planning-empty"><GraduationCap size={25} /><strong>请选择或创建真人练习</strong><p>完整闭环：本人回答 → 六维评分 → 事实核对 → 改进回答 → 报告 → 重练。</p></div>}
          {labSession && <>
            <header><div><span>真人练习 · 修订 {labSession.session.revision}</span><h3>{labSession.session.roundType} · {labSession.session.difficulty}</h3></div><em>{labSession.session.status}</em></header>
            {!labSession.questions.length && <button className="primary" type="button" disabled={Boolean(busy)} onClick={() => void mutate("lab-questions", () => generateCandidateInterviewLabQuestions(labSession.session.sessionId, labSession.session.revision), "真实题库已按当前岗位事实生成。", (value) => setLabSession(value.interviewSession))}>生成岗位事实驱动题库</button>}
            {currentQuestion && labSession.session.status !== "completed" && <article className="interview-lab-question"><span>第 {currentQuestion.ordinal} 题 · {currentQuestion.questionType}</span><h4>{currentQuestion.questionText}</h4><small>建议 {currentQuestion.expectedMinutes} 分钟 · 评分标准在完成前保持隐藏</small>
              {!labSession.turns.some((turn) => turn.questionId === currentQuestion.questionId && turn.speaker === "user_candidate") && <><label><span>本人回答</span><textarea rows={8} value={answerText} onChange={(event) => setAnswerText(event.target.value)} placeholder="请用本人真实经历作答；不确定内容请明确标注。" /></label><button className="primary" type="button" disabled={!answerText.trim() || Boolean(busy)} onClick={() => void mutate("lab-answer", () => submitCandidateInterviewLabAnswer(labSession.session.sessionId, { expectedRevision: labSession.session.revision, questionId: currentQuestion.questionId, answerText }), "本人回答已保存，尚未评分。", (value) => { setLabSession(value.interviewSession); setAnswerText(""); })}>提交本人回答</button></>}
            </article>}
            {pendingEvaluationTurn && <button className="primary" type="button" disabled={Boolean(busy)} onClick={() => void mutate("lab-evaluate", () => evaluateCandidateInterviewLabAnswer(labSession.session.sessionId, { expectedRevision: labSession.session.revision, answerTurnId: pendingEvaluationTurn.turnId }), "六维评分与事实核对已完成。", (value) => setLabSession(value.interviewSession))}>进行六维评分与事实核对</button>}
            {latestEvaluation && <article className="interview-lab-evaluation"><header><div><span>六维表现复盘</span><h4>综合分 {latestEvaluation.totalScore}</h4></div></header><div className="interview-dimension-grid">{Object.entries(latestEvaluation.dimensionScores).map(([name, score]) => <div key={name}><strong>{score}</strong><small>{DIMENSION_LABELS[name] || name}</small></div>)}</div>
              <section><h5>事实核对</h5>{latestEvaluation.evidenceFindings.length ? latestEvaluation.evidenceFindings.map((finding, index) => <p key={index}>{String(finding.note || finding.state || "需本人核对")}</p>) : <p>本轮未发现新的事实边界问题。</p>}{latestEvaluation.pendingConfirmationClaims.map((item) => <p key={item}>待本人确认：{item}</p>)}</section>
              <section><h5>改进回答</h5><p>{latestEvaluation.improvedAnswer}</p></section>
              <section><h5>下一步训练</h5><ul>{latestEvaluation.coachingActions.map((item) => <li key={item}>{item}</li>)}</ul></section>
              {schedulableTasks.length > 0 && <label className="interview-assessment-task"><span>将本次真人评估作为任务掌握证据</span><select value={completionTaskId} onChange={(event) => setCompletionTaskId(event.target.value)}><option value="">选择任务</option>{schedulableTasks.map((task) => <option value={task.taskId} key={task.taskId}>{task.title}</option>)}</select><button type="button" disabled={!completionTaskId || Boolean(busy)} onClick={() => {
                const task = schedulableTasks.find((item) => item.taskId === completionTaskId);
                if (!task) return;
                void mutate("complete-from-interview", () => completeCandidatePreparationTaskFromInterview(task.taskId, { expectedRevision: task.revision, evaluationId: latestEvaluation.evaluationId }), "本人确认采用真人评估证据，学习任务已完成。", (value) => { setWorkspace(value); setCompletionTaskId(""); });
              }}>本人确认采用此评估</button></label>}
            </article>}
            {labSession.questions.length > 0 && labSession.evaluations.length === labSession.questions.length && labSession.session.status !== "completed" && <button className="primary" type="button" disabled={Boolean(busy)} onClick={() => void mutate("lab-complete", () => completeCandidateInterviewLabSession(labSession.session.sessionId, labSession.session.revision), "练习报告已生成。", (value) => setLabSession(value.interviewSession))}>完成练习并生成报告</button>}
            {labSession.report && <article className="interview-lab-report"><header><div><span>练习报告</span><h4>平均分 {labSession.report.averageScore} · {labSession.report.readiness}</h4></div></header><p>{labSession.report.summary}</p><ul>{labSession.report.preparationPlan.map((item) => <li key={item}>{item}</li>)}</ul><button className="primary" type="button" disabled={Boolean(busy)} onClick={() => void mutate("lab-retry", () => retryCandidateInterviewLabSession(labSession.session.sessionId, labSession.session.revision), "已基于同一岗位创建重练会话。", (value) => setLabSession(value.interviewSession))}><RefreshCw size={14} /> 针对弱项重新练习</button></article>}
          </>}
        </div>
      </section>}
    </div>}
  </section>;
}
