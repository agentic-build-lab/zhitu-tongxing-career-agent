import {
  AlertTriangle,
  BellRing,
  BriefcaseBusiness,
  Building2,
  CheckCircle2,
  CircleAlert,
  ClipboardCheck,
  FileClock,
  Link2,
  LockKeyhole,
  MapPin,
  MessageSquareText,
  PencilLine,
  RefreshCw,
  Save,
  SendHorizontal,
  ShieldCheck,
  Sparkles,
  UserCheck,
  X,
} from "lucide-react";
import {
  type KeyboardEvent,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";

import {
  approveCandidateCommunicationQueue,
  editCandidateCommunicationDraft,
  loadCandidateCommunicationWorkspace,
  previewCandidateCommunicationApproval,
  regenerateCandidateCommunicationDraft,
  saveCandidateCommunicationDraft,
  saveCandidateCommunicationStyleSample,
} from "../candidate_communication_api";
import type {
  CandidateCommunicationApprovalPreview,
  CandidateCommunicationApprovalRequest,
  CandidateCommunicationConfirmationField,
  CandidateCommunicationEditRequest,
  CandidateInboundReplyItem,
  CandidateCommunicationRegenerateRequest,
  CandidateCommunicationSaveRequest,
  CandidateCommunicationTone,
  CandidateCommunicationWorkspace,
} from "../candidate_communication_api";
import { CandidateFollowUpPlanner } from "./candidate_follow_up_planner";

const CONFIRMATION_LABELS: Record<CandidateCommunicationConfirmationField, string> = {
  salary: "薪资信息",
  time_commitment: "时间、到岗或出差承诺",
  contact_details: "联系方式",
  attachment: "附件",
  identity_material: "身份资料",
  location_commitment: "地点、迁居或通勤承诺",
};

const QUALITY_LABELS = {
  templateSimilarity: "模板相似",
  redundancyScore: "冗余",
  naturalnessScore: "自然度",
};

const INBOUND_INTENT_LABELS: Record<CandidateInboundReplyItem["intent"], string> = {
  greeting: "普通问候",
  resume_request: "简历请求",
  project_question: "项目问题",
  technical_question: "技术问题",
  experience_question: "经历问题",
  interview_scheduling: "面试安排",
  compensation: "薪资问题",
  location: "地点问题",
  contact_request: "联系方式",
  rejection: "拒绝/关闭",
  protected_information: "受保护信息",
  other: "待澄清",
};

export interface CandidateCommunicationApi {
  load: typeof loadCandidateCommunicationWorkspace;
  saveDraft: typeof saveCandidateCommunicationDraft;
  regenerate: typeof regenerateCandidateCommunicationDraft;
  edit: typeof editCandidateCommunicationDraft;
  previewApproval: typeof previewCandidateCommunicationApproval;
  approveQueue: typeof approveCandidateCommunicationQueue;
  saveStyleSample: typeof saveCandidateCommunicationStyleSample;
}

const DEFAULT_API: CandidateCommunicationApi = {
  load: loadCandidateCommunicationWorkspace,
  saveDraft: saveCandidateCommunicationDraft,
  regenerate: regenerateCandidateCommunicationDraft,
  edit: editCandidateCommunicationDraft,
  previewApproval: previewCandidateCommunicationApproval,
  approveQueue: approveCandidateCommunicationQueue,
  saveStyleSample: saveCandidateCommunicationStyleSample,
};

type NoticeTone = "success" | "error" | "info";

export interface CandidateCommunicationCenterProps {
  draftId?: string;
  conversationKey?: string;
  api?: CandidateCommunicationApi;
  onWorkspaceChange?: (workspace: CandidateCommunicationWorkspace) => void;
  notify?: (message: string, tone?: NoticeTone) => void;
}

function lines(value: string) {
  return Array.from(new Set(
    value.split(/\r?\n/).map((item) => item.trim()).filter(Boolean),
  ));
}

function localDateTimeValue(date = new Date()) {
  const offset = date.getTimezoneOffset() * 60_000;
  return new Date(date.getTime() - offset).toISOString().slice(0, 16);
}

function sectionText(
  workspace: CandidateCommunicationWorkspace,
  key: "direct_response" | "company_connection" | "light_question",
) {
  return workspace.workspace?.version.content.structure.find(
    (section) => section.key === key,
  )?.text ?? "";
}

function percent(value: number) {
  return `${Math.round(Math.max(0, Math.min(1, value)) * 100)}%`;
}

export function CandidateCommunicationCenter({
  draftId,
  conversationKey,
  api = DEFAULT_API,
  onWorkspaceChange,
  notify,
}: CandidateCommunicationCenterProps) {
  const [workspace, setWorkspace] = useState<CandidateCommunicationWorkspace | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [tone, setTone] = useState<CandidateCommunicationTone>("concise_direct");
  const [inboundMessage, setInboundMessage] = useState("");
  const [editing, setEditing] = useState(false);
  const [directResponse, setDirectResponse] = useState("");
  const [lightQuestion, setLightQuestion] = useState("");
  const [selectedClaims, setSelectedClaims] = useState<string[]>([]);
  const [selectedResearch, setSelectedResearch] = useState<string[]>([]);
  const [confirmedSensitive, setConfirmedSensitive] = useState<
    CandidateCommunicationConfirmationField[]
  >([]);
  const [pendingHypotheses, setPendingHypotheses] = useState("");
  const [approvalPreview, setApprovalPreview] = useState<
    CandidateCommunicationApprovalPreview | null
  >(null);
  const [approvalAcknowledged, setApprovalAcknowledged] = useState(false);
  const [styleSample, setStyleSample] = useState("");
  const [selectedDraftId, setSelectedDraftId] = useState(draftId ?? "");
  const [newDraft, setNewDraft] = useState({
    opportunityId: "",
    conversationKey: conversationKey ?? "",
    inboundMessageId: "",
    inboundReceivedAt: localDateTimeValue(),
    inboundMessage: "",
    pendingHypotheses: "",
    communicationKind: "hr_reply" as "initial_outreach" | "hr_reply",
  });
  const editHeadingRef = useRef<HTMLHeadingElement>(null);
  const editButtonRef = useRef<HTMLButtonElement>(null);

  const updateWorkspace = useCallback((value: CandidateCommunicationWorkspace) => {
    if (value.externalWrite !== false || value.safety.externalWrite !== false) {
      throw new Error("候选人沟通响应违反外部写入关闭边界");
    }
    setWorkspace(value);
    onWorkspaceChange?.(value);
  }, [onWorkspaceChange]);

  const load = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      updateWorkspace(await api.load({
        draftId: selectedDraftId || undefined,
        conversationKey: selectedDraftId ? undefined : conversationKey,
      }));
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "候选人沟通工作区加载失败");
    } finally {
      setLoading(false);
    }
  }, [api, conversationKey, selectedDraftId, updateWorkspace]);

  useEffect(() => {
    setSelectedDraftId(draftId ?? "");
  }, [draftId]);

  useEffect(() => {
    void load();
  }, [load]);

  useEffect(() => {
    if (editing || busy) return undefined;
    const refresh = async () => {
      if (document.visibilityState !== "visible") return;
      try {
        updateWorkspace(await api.load({
          draftId: selectedDraftId || undefined,
          conversationKey: selectedDraftId ? undefined : conversationKey,
        }));
      } catch {
        // Keep the last known local workspace. The normal manual refresh path
        // remains responsible for surfacing connectivity errors.
      }
    };
    const interval = window.setInterval(() => void refresh(), 15_000);
    return () => window.clearInterval(interval);
  }, [api, busy, conversationKey, editing, selectedDraftId, updateWorkspace]);

  useEffect(() => {
    const current = workspace?.workspace;
    if (!current) return;
    setTone(current.version.tone);
    setDirectResponse(sectionText(workspace, "direct_response"));
    setLightQuestion(sectionText(workspace, "light_question"));
    setSelectedClaims(
      current.version.content.candidateClaimReferences.map((item) => item.claimId),
    );
    setSelectedResearch(
      current.version.researchReferences.map((item) => item.evidenceId),
    );
    setConfirmedSensitive(
      current.version.content.requiredConfirmations
        .filter((item) => item.confirmed)
        .map((item) => item.field),
    );
    setApprovalPreview(null);
    setApprovalAcknowledged(false);
  }, [workspace]);

  useEffect(() => {
    if (editing) editHeadingRef.current?.focus();
  }, [editing]);

  const current = workspace?.workspace ?? null;
  const currentContent = current?.version.content;
  const canMutate = current?.draft.status === "local_draft";

  const handleError = useCallback((caught: unknown, fallback: string) => {
    const message = caught instanceof Error ? caught.message : fallback;
    setError(message);
    notify?.(message, "error");
  }, [notify]);

  const run = useCallback(async (
    action: string,
    operation: () => Promise<CandidateCommunicationWorkspace>,
    success: string,
  ) => {
    setBusy(action);
    setError("");
    try {
      updateWorkspace(await operation());
      notify?.(success, "success");
    } catch (caught) {
      handleError(caught, `${success}失败`);
    } finally {
      setBusy("");
    }
  }, [handleError, notify, updateWorkspace]);

  const saveNewDraft = useCallback(async () => {
    let receivedAt = "";
    try {
      receivedAt = new Date(newDraft.inboundReceivedAt).toISOString();
    } catch {
      setError("HR 消息接收时间无效");
      return;
    }
    const request: CandidateCommunicationSaveRequest = {
      opportunityId: newDraft.opportunityId.trim(),
      conversationKey: newDraft.conversationKey.trim(),
      inboundMessageId: newDraft.inboundMessageId.trim(),
      inboundMessage: newDraft.inboundMessage.trim(),
      inboundReceivedAt: receivedAt,
      tone,
      communicationKind: newDraft.communicationKind,
      pendingHypotheses: lines(newDraft.pendingHypotheses),
    };
    setInboundMessage(request.inboundMessage);
    await run(
      "save-new",
      () => api.saveDraft(request),
      "沟通草稿已仅保存在本地",
    );
  }, [api, newDraft, run, tone]);

  const createFromInbound = useCallback(async (item: CandidateInboundReplyItem) => {
    const prefill = item.draftPrefill;
    if (!prefill || !item.canCreateDraft) {
      setError(item.binding.reason || "这条消息尚未完成精确会话绑定");
      return;
    }
    const request: CandidateCommunicationSaveRequest = {
      opportunityId: prefill.opportunityId,
      conversationKey: prefill.conversationKey,
      inboundMessageId: prefill.inboundMessageId,
      inboundMessage: prefill.messageText,
      inboundReceivedAt: prefill.receivedAt,
      tone: prefill.tone,
      communicationKind: "hr_reply",
      selectedCandidateClaimIds: prefill.selectedCandidateClaimIds,
      selectedResearchEvidenceIds: prefill.selectedResearchEvidenceIds,
    };
    setInboundMessage(prefill.messageText);
    await run(
      `inbound-${item.replyId}`,
      () => api.saveDraft(request),
      `已为 ${item.companyName} · ${item.jobTitle} 创建本地回复草稿`,
    );
  }, [api, run]);

  const regenerate = useCallback(async () => {
    if (!current) return;
    if (!inboundMessage.trim()) {
      setError("为防止旧任务错绑，请粘贴当前这一条 HR 消息后再重生成");
      return;
    }
    const request: CandidateCommunicationRegenerateRequest = {
      expectedRevision: current.draft.revision,
      inboundMessage: inboundMessage.trim(),
      tone,
      selectedCandidateClaimIds: selectedClaims,
      selectedResearchEvidenceIds: selectedResearch,
      pendingHypotheses: lines(pendingHypotheses),
    };
    await run(
      "regenerate",
      () => api.regenerate(current.draft.draftId, request),
      "新版本已重新生成并仅保存在本地",
    );
  }, [api, current, inboundMessage, pendingHypotheses, run, selectedClaims, selectedResearch, tone]);

  const saveEdit = useCallback(async () => {
    if (!current) return;
    if (!inboundMessage.trim()) {
      setError("请粘贴当前 HR 消息，以便服务端重新核对消息指纹");
      return;
    }
    const request: CandidateCommunicationEditRequest = {
      expectedRevision: current.draft.revision,
      inboundMessage: inboundMessage.trim(),
      tone,
      directResponse,
      lightQuestion,
      selectedCandidateClaimIds: selectedClaims,
      selectedResearchEvidenceIds: selectedResearch,
      confirmedSensitiveFields: confirmedSensitive,
      pendingHypotheses: lines(pendingHypotheses),
    };
    await run(
      "edit",
      () => api.edit(current.draft.draftId, request),
      "编辑已保存为新的不可变版本并重新完成质量审计",
    );
    setEditing(false);
  }, [api, confirmedSensitive, current, directResponse, inboundMessage, lightQuestion, pendingHypotheses, run, selectedClaims, selectedResearch, tone]);

  const approvalRequest = useCallback((): CandidateCommunicationApprovalRequest | null => {
    if (!current || !inboundMessage.trim()) return null;
    return {
      expectedRevision: current.draft.revision,
      inboundMessage: inboundMessage.trim(),
      expectedContentFingerprint: current.version.contentFingerprint,
      expectedCandidateFactsFingerprint: current.version.bindings.candidateFactsFingerprint,
      expectedOpportunitySourceFingerprint: current.version.bindings.opportunitySourceFingerprint,
      expectedAnalysisContextFingerprint: current.version.bindings.analysisContextFingerprint,
      expectedInboundMessageFingerprint: current.version.bindings.inboundMessageFingerprint,
      confirmedSensitiveFields: confirmedSensitive,
    };
  }, [confirmedSensitive, current, inboundMessage]);

  const previewApproval = useCallback(async () => {
    if (!current) return;
    const request = approvalRequest();
    if (!request) {
      setError("请粘贴当前 HR 消息后再进行批准预检");
      return;
    }
    setBusy("approval-preview");
    setError("");
    try {
      const preview = await api.previewApproval(current.draft.draftId, request);
      if (preview.externalWrite !== false || preview.wouldSendNow !== false) {
        throw new Error("批准预检违反外部执行关闭边界");
      }
      setApprovalPreview(preview);
      setApprovalAcknowledged(false);
    } catch (caught) {
      handleError(caught, "批准入队预检失败");
    } finally {
      setBusy("");
    }
  }, [api, approvalRequest, current, handleError]);

  const approveQueue = useCallback(async () => {
    if (!current || !approvalPreview?.canApprove || !approvalAcknowledged) return;
    const request = approvalRequest();
    if (!request) return;
    await run(
      "approve",
      () => api.approveQueue(current.draft.draftId, request),
      "当前版本已批准进入统一执行器待处理队列；没有发送消息",
    );
    setApprovalPreview(null);
    setApprovalAcknowledged(false);
  }, [api, approvalAcknowledged, approvalPreview, approvalRequest, current, run]);

  const saveStyle = useCallback(async () => {
    if (!styleSample.trim()) return;
    setBusy("style");
    setError("");
    try {
      await api.saveStyleSample(styleSample.trim());
      updateWorkspace(await api.load({ draftId: current?.draft.draftId }));
      setStyleSample("");
      notify?.("本人主动表达样本已加入语言风格档案", "success");
    } catch (caught) {
      handleError(caught, "语言风格样本保存失败");
    } finally {
      setBusy("");
    }
  }, [api, current?.draft.draftId, handleError, notify, styleSample, updateWorkspace]);

  const toggle = useCallback((values: string[], value: string) => (
    values.includes(value)
      ? values.filter((item) => item !== value)
      : [...values, value]
  ), []);

  const handleKeyDown = useCallback((event: KeyboardEvent<HTMLElement>) => {
    if (event.key === "Escape" && (editing || approvalPreview)) {
      event.preventDefault();
      setEditing(false);
      setApprovalPreview(null);
      setApprovalAcknowledged(false);
      editButtonRef.current?.focus();
    }
  }, [approvalPreview, editing]);

  const toneOptions = workspace?.tones ?? [
    { value: "concise_direct" as const, label: "简洁直接" },
    { value: "professional_technical" as const, label: "专业技术" },
    {
      value: "traditional_industry_intelligent" as const,
      label: "传统行业智能化",
    },
  ];

  const qualityFlags = useMemo(() => {
    const audit = current?.version.qualityAudit;
    if (!audit) return [];
    return [
      ["过度客套", audit.excessiveCourtesy],
      ["机械分点", audit.mechanicalBullets],
      ["无关复述", audit.irrelevantRestatement],
    ] as const;
  }, [current?.version.qualityAudit]);

  return (
    <section
      className="candidate-communication-center"
      onKeyDown={handleKeyDown}
      aria-labelledby="candidate-communication-title"
    >
      <header className="candidate-communication-header">
        <div>
          <span className="candidate-communication-eyebrow">
            <MessageSquareText size={16} aria-hidden="true" />
            候选人侧 · 企业化沟通中心
          </span>
          <h2 id="candidate-communication-title">每一条回复都先核对事实，再由本人批准</h2>
          <p>固定四段结构，不固定套话；岗位说明、企业说法和待核对假设都不会变成候选人经历。</p>
        </div>
        <span className="candidate-communication-offline-badge">
          <LockKeyhole size={15} aria-hidden="true" />
          外部执行关闭
        </span>
      </header>

      <div className="candidate-communication-safety" role="note">
        <ShieldCheck size={18} aria-hidden="true" />
        <span>
          <strong>保存只在本地；批准只进入待处理队列。</strong>
          <small>当前运行器、外部执行和 HR 专用发送开关均关闭，本页面任何操作都不会真实发送消息。</small>
        </span>
      </div>

      {!loading && workspace?.inbound.attentionRequired && (
        <section className="candidate-inbound-attention" aria-labelledby="candidate-inbound-title">
          <header>
            <BellRing size={19} aria-hidden="true" />
            <div>
              <span>入站消息已抢占后台投递</span>
              <h3 id="candidate-inbound-title">{workspace.inbound.openCount} 条招聘者消息需要优先处理</h3>
              <p>按平台账号、会话、公司、岗位和复合消息键绑定；招聘者姓名只作显示，不参与唯一定位。</p>
            </div>
          </header>
          <div className="candidate-inbound-list">
            {workspace.inbound.items.map((item) => (
              <article key={item.replyId} className={item.binding.status === "verified" ? "verified" : "needs-review"}>
                <header>
                  <div>
                    <span><Building2 size={15} />{item.companyName || "公司待核对"}</span>
                    <h4>{item.jobTitle || "岗位待核对"}</h4>
                    <small>
                      {item.recruiterName || "招聘者姓名未知"} · {INBOUND_INTENT_LABELS[item.intent]}
                      {" · "}{item.platformId}
                      {item.accountScope ? ` · 账号…${item.accountScope.slice(-8)}` : ""}
                      {" · "}{item.receivedAt}
                    </small>
                  </div>
                  <b>{item.binding.status === "verified" ? "身份已核验" : "需要核对"}</b>
                </header>
                <blockquote>{item.messageText}</blockquote>
                <p className="candidate-inbound-binding-note">{item.binding.reason}</p>

                {item.opportunity && (
                  <div className="candidate-inbound-job-facts">
                    <span><MapPin size={14} />{item.opportunity.city || "城市未知"}</span>
                    <span><BriefcaseBusiness size={14} />{item.opportunity.salary || "薪资未知"}</span>
                    <span>
                      <MapPin size={14} />
                      {item.opportunity.officeAddress.text}
                    </span>
                  </div>
                )}

                <div className="candidate-inbound-context-grid">
                  <section>
                    <h5>岗位要求</h5>
                    {item.requirements.length ? (
                      <ul>{item.requirements.slice(0, 6).map((requirement) => (
                        <li key={requirement.requirementId}>
                          <strong>{requirement.name}</strong>
                          <small>{requirement.text}</small>
                        </li>
                      ))}</ul>
                    ) : <p>尚无结构化岗位要求。</p>}
                  </section>
                  <section>
                    <h5>企业研究</h5>
                    {item.companyResearch.length ? (
                      <ul>{item.companyResearch.slice(0, 4).map((evidence) => (
                        <li key={evidence.evidenceId}>
                          <strong>{evidence.summary}</strong>
                          {evidence.sourceUrl ? (
                            <a href={evidence.sourceUrl} target="_blank" rel="noreferrer">{evidence.sourceTitle}</a>
                          ) : <small>{evidence.sourceTitle}</small>}
                        </li>
                      ))}</ul>
                    ) : <p>尚无可引用的企业研究证据。</p>}
                  </section>
                  <section>
                    <h5>建议引用的本人证据</h5>
                    {item.recommendedCandidateEvidence.length ? (
                      <ul>{item.recommendedCandidateEvidence.map((evidence) => (
                        <li key={evidence.claimId}>
                          <strong>{evidence.title}</strong>
                          <small>{evidence.statement}</small>
                          <em>{evidence.whyRelevant}</em>
                        </li>
                      ))}</ul>
                    ) : <p>当前是问候或事务问题，不应为了展示能力而硬塞项目。</p>}
                  </section>
                </div>

                <details>
                  <summary>查看完整岗位说明摘要与 {item.messageHistory.length} 条本地沟通历史</summary>
                  {item.opportunity?.jdExcerpt && <p>{item.opportunity.jdExcerpt}</p>}
                  <ol>{item.messageHistory.map((message) => (
                    <li key={message.fingerprint}>
                      <strong>{message.direction === "recruiter" ? "招聘者" : message.direction === "candidate" ? "我" : "方向待核对"}</strong>
                      <span>{message.text}</span>
                      <small>{message.observedAt}</small>
                    </li>
                  ))}</ol>
                </details>

                <footer>
                  <button
                    type="button"
                    className="primary"
                    disabled={!item.canCreateDraft || Boolean(busy)}
                    onClick={() => void createFromInbound(item)}
                  >
                    <Save size={16} />
                    {busy === `inbound-${item.replyId}` ? "正在创建…" : "基于这条消息创建本地草稿"}
                  </button>
                </footer>
              </article>
            ))}
          </div>
        </section>
      )}

      <CandidateFollowUpPlanner />

      {!loading && workspace && workspace.recentDrafts.length > 0 && (
        <nav className="candidate-communication-recent" aria-label="最近沟通草稿">
          {workspace.recentDrafts.map((item) => (
            <button
              type="button"
              key={item.draftId}
              className={item.current ? "active" : ""}
              aria-current={item.current ? "page" : undefined}
              onClick={() => setSelectedDraftId(item.draftId)}
            >
              <span><strong>{item.companyName}</strong><small>{item.jobTitle}</small></span>
              <em>{item.status === "local_draft" ? "本地草稿" : "已批准入队"}</em>
            </button>
          ))}
        </nav>
      )}

      {error && (
        <div className="candidate-communication-error" role="alert">
          <CircleAlert size={18} aria-hidden="true" />
          <span>{error}</span>
          <button type="button" onClick={() => setError("")} aria-label="关闭错误提示">
            <X size={16} aria-hidden="true" />
          </button>
        </div>
      )}

      {loading && (
        <div className="candidate-communication-loading" aria-live="polite">
          <RefreshCw className="spin" size={20} aria-hidden="true" />
          正在读取真实沟通工作区…
        </div>
      )}

      {!loading && workspace?.emptyState && (
        <form
          className="candidate-communication-empty"
          onSubmit={(event) => {
            event.preventDefault();
            void saveNewDraft();
          }}
        >
          <div className="candidate-communication-empty-copy">
            <MessageSquareText size={28} aria-hidden="true" />
            <h3>还没有真实沟通草稿</h3>
            <p>{workspace.emptyStateMessage}</p>
            <small>平台同步到招聘者消息后会自动出现在这里；不会展示演示消息，也无需普通用户填写技术标识。</small>
          </div>
          <details className="candidate-communication-manual-create">
          <summary>高级：从已知技术标识创建本地草稿</summary>
          <div>
          <div className="candidate-communication-new-grid">
            <label>
              <span>岗位标识</span>
              <input
                required
                value={newDraft.opportunityId}
                onChange={(event) => setNewDraft((value) => ({
                  ...value,
                  opportunityId: event.target.value,
                }))}
                placeholder="真实 opportunityId"
              />
            </label>
            <label>
              <span>会话标识</span>
              <input
                required
                value={newDraft.conversationKey}
                onChange={(event) => setNewDraft((value) => ({
                  ...value,
                  conversationKey: event.target.value,
                }))}
                placeholder="真实 conversationKey"
              />
            </label>
            <label>
              <span>HR 消息标识</span>
              <input
                required
                value={newDraft.inboundMessageId}
                onChange={(event) => setNewDraft((value) => ({
                  ...value,
                  inboundMessageId: event.target.value,
                }))}
                placeholder="当前这一条消息的唯一标识"
              />
            </label>
            <label>
              <span>接收时间</span>
              <input
                required
                type="datetime-local"
                value={newDraft.inboundReceivedAt}
                onChange={(event) => setNewDraft((value) => ({
                  ...value,
                  inboundReceivedAt: event.target.value,
                }))}
              />
            </label>
            <label>
              <span>沟通类型</span>
              <select
                value={newDraft.communicationKind}
                onChange={(event) => setNewDraft((value) => ({
                  ...value,
                  communicationKind: event.target.value as "initial_outreach" | "hr_reply",
                }))}
              >
                <option value="hr_reply">HR 问题回复</option>
                <option value="initial_outreach">企业化首轮话术</option>
              </select>
            </label>
            <label>
              <span>语气</span>
              <select
                value={tone}
                onChange={(event) => setTone(event.target.value as CandidateCommunicationTone)}
              >
                {toneOptions.map((item) => (
                  <option key={item.value} value={item.value}>{item.label}</option>
                ))}
              </select>
            </label>
          </div>
          <label className="candidate-communication-wide-field">
            <span>当前 HR 消息</span>
            <textarea
              required
              value={newDraft.inboundMessage}
              onChange={(event) => setNewDraft((value) => ({
                ...value,
                inboundMessage: event.target.value,
              }))}
              placeholder="只粘贴当前这一条真实消息；服务端会绑定消息指纹"
            />
          </label>
          <label className="candidate-communication-wide-field">
            <span>待核对假设（可选，每行一条）</span>
            <textarea
              value={newDraft.pendingHypotheses}
              onChange={(event) => setNewDraft((value) => ({
                ...value,
                pendingHypotheses: event.target.value,
              }))}
              placeholder="只进入本地审阅元数据；不会进入正文，公开 DTO 也不会返回原文"
            />
          </label>
          <button className="primary" type="submit" disabled={Boolean(busy)}>
            <Save size={16} aria-hidden="true" />
            {busy === "save-new" ? "正在保存…" : "保存本地草稿"}
          </button>
          </div>
          </details>
        </form>
      )}

      {!loading && current && currentContent && (
        <>
          <nav className="candidate-communication-state-chain" aria-label="沟通状态链">
            <span className="active">
              <Save size={16} aria-hidden="true" />
              <strong>1 保存草稿</strong>
              <small>只在本地</small>
            </span>
            <span className={current.draft.status === "approved_for_queue" ? "active" : ""}>
              <ClipboardCheck size={16} aria-hidden="true" />
              <strong>2 批准入队</strong>
              <small>等待统一执行器</small>
            </span>
            <span aria-disabled="true">
              <SendHorizontal size={16} aria-hidden="true" />
              <strong>3 真实发送</strong>
              <small>当前关闭且不属于本页面</small>
            </span>
          </nav>

          <div className="candidate-communication-toolbar">
            <fieldset>
              <legend>语气</legend>
              {toneOptions.map((item) => (
                <button
                  key={item.value}
                  type="button"
                  className={tone === item.value ? "active" : ""}
                  aria-pressed={tone === item.value}
                  onClick={() => setTone(item.value)}
                  disabled={!canMutate || Boolean(busy)}
                >
                  {item.label}
                </button>
              ))}
            </fieldset>
            <div>
              <button
                type="button"
                onClick={() => void regenerate()}
                disabled={!canMutate || Boolean(busy)}
              >
                <RefreshCw size={16} aria-hidden="true" />
                {busy === "regenerate" ? "重生成中…" : "重生成新版本"}
              </button>
              <button
                ref={editButtonRef}
                type="button"
                onClick={() => {
                  setEditing((value) => !value);
                  setApprovalPreview(null);
                }}
                disabled={!canMutate || Boolean(busy)}
              >
                <PencilLine size={16} aria-hidden="true" />
                编辑并再审计
              </button>
            </div>
          </div>

          <label className="candidate-communication-message-rebind">
            <span>
              <LockKeyhole size={15} aria-hidden="true" />
              当前 HR 消息（仅用于重新验证指纹，不会在公开 DTO 中回显）
            </span>
            <textarea
              value={inboundMessage}
              onChange={(event) => {
                setInboundMessage(event.target.value);
                setApprovalPreview(null);
              }}
              placeholder="刷新页面后，请重新粘贴与本草稿绑定的当前消息"
            />
          </label>

          <div className="candidate-communication-layout">
            <main>
              <section className="candidate-communication-four-part" aria-label="四段式回复正文">
                {currentContent.structure.map((section, index) => (
                  <article key={section.key}>
                    <span>{index + 1}</span>
                    <div>
                      <h3>{section.label}</h3>
                      {section.items ? (
                        section.items.length ? section.items.map((item) => (
                          <p key={item}>{item}</p>
                        )) : <p className="muted">本条尚无可引用的已确认原子声明。</p>
                      ) : <p>{section.text}</p>}
                    </div>
                  </article>
                ))}
              </section>

              {currentContent.bodyContainsMaskedSensitiveValues && (
                <p className="candidate-communication-masked-note">
                  <LockKeyhole size={15} aria-hidden="true" />
                  正文中的敏感声明已在公开 DTO 中遮蔽；批准仍绑定服务端原文和精确正文指纹。
                </p>
              )}

              <section className="candidate-communication-references">
                <header>
                  <Link2 size={17} aria-hidden="true" />
                  <div>
                    <h3>逐项引用</h3>
                    <p>候选人事实、企业证据和岗位要求分别呈现，不能互相替代。</p>
                  </div>
                </header>
                <div>
                  <article>
                    <h4>已确认候选人原子声明</h4>
                    {current.version.content.candidateClaimReferences.length ? (
                      current.version.content.candidateClaimReferences.map((item) => (
                        <div key={item.claimId} className="candidate-communication-reference-item">
                          <UserCheck size={15} aria-hidden="true" />
                          <span><strong>{item.statement}</strong><code>{item.claimId}</code></span>
                        </div>
                      ))
                    ) : <p className="muted">本版本没有引用候选人事实。</p>}
                  </article>
                  <article>
                    <h4>企业研究证据</h4>
                    {current.version.researchReferences.length ? (
                      current.version.researchReferences.map((item) => (
                        <div key={item.evidenceId} className="candidate-communication-reference-item">
                          <Link2 size={15} aria-hidden="true" />
                          <span>
                            <strong>{item.summary}</strong>
                            {item.sourceUrl ? (
                              <a href={item.sourceUrl} target="_blank" rel="noreferrer">
                                {item.sourceTitle}
                              </a>
                            ) : <small>{item.sourceTitle}</small>}
                          </span>
                        </div>
                      ))
                    ) : <p className="muted">缺少可引用企业证据，批准会被阻止。</p>}
                  </article>
                  <article>
                    <h4>岗位要求（不是候选人事实）</h4>
                    {current.version.requirementReferences.length ? (
                      current.version.requirementReferences.map((item) => (
                        <div key={item.requirementId} className="candidate-communication-reference-item">
                          <FileClock size={15} aria-hidden="true" />
                          <span><strong>{item.label}</strong><code>{item.requirementId}</code></span>
                        </div>
                      ))
                    ) : <p className="muted">本版本没有引用岗位要求。</p>}
                  </article>
                </div>
              </section>
            </main>

            <aside>
              <section className="candidate-communication-quality">
                <header>
                  <Sparkles size={17} aria-hidden="true" />
                  <div><h3>质量审计</h3><p>编辑后重新计算，不复用旧结果。</p></div>
                </header>
                <div className="candidate-communication-quality-metrics">
                  <span><strong>{QUALITY_LABELS.templateSimilarity}</strong><b>{percent(current.version.qualityAudit.templateSimilarity)}</b></span>
                  <span><strong>{QUALITY_LABELS.redundancyScore}</strong><b>{percent(current.version.qualityAudit.redundancyScore)}</b></span>
                  <span><strong>{QUALITY_LABELS.naturalnessScore}</strong><b>{current.version.qualityAudit.naturalnessScore}</b></span>
                </div>
                <ul>
                  {qualityFlags.map(([label, flagged]) => (
                    <li key={label} className={flagged ? "blocked" : "passed"}>
                      {flagged ? <AlertTriangle size={14} /> : <CheckCircle2 size={14} />}
                      {label}：{flagged ? "需修正" : "通过"}
                    </li>
                  ))}
                </ul>
                {current.version.qualityAudit.blockers.map((item) => (
                  <p key={item} className="candidate-communication-blocker">{item}</p>
                ))}
                {current.version.qualityAudit.warnings.map((item) => (
                  <p key={item} className="candidate-communication-warning">{item}</p>
                ))}
              </section>

              <section className="candidate-communication-review-ledger">
                <h3>事实与学习交接</h3>
                <div>
                  <strong>缺失事实</strong>
                  {currentContent.missingFacts.length ? (
                    <ul>{currentContent.missingFacts.map((item) => <li key={item}>{item}</li>)}</ul>
                  ) : <small>没有缺失事实</small>}
                </div>
                <div>
                  <strong>待核对假设</strong>
                  <p>{currentContent.hypothesisReview.count} 项；原文不在公开 DTO 中返回，且全部排除在正文外。</p>
                </div>
                <div>
                  <strong>新增要求 / 学习项</strong>
                  <ul>
                    {current.handoffs.map((item) => (
                      <li key={item.handoffId}>
                        {item.kind === "requirement" ? "岗位要求候选" : "面试学习候选"}：{item.topic}
                        <small>仅 proposed，不是候选人事实</small>
                      </li>
                    ))}
                  </ul>
                </div>
              </section>

              <section className="candidate-communication-version-history">
                <h3>版本历史</h3>
                <ol>
                  {[...current.versions].reverse().map((item) => (
                    <li key={item.versionId} className={item.current ? "current" : ""}>
                      <span><strong>v{item.versionNumber}</strong><small>{item.changeKind}</small></span>
                      <span><small>{item.qualityBlockerCount} 个阻断项</small><code>{item.contentFingerprint.slice(0, 10)}</code></span>
                    </li>
                  ))}
                </ol>
              </section>
            </aside>
          </div>

          {editing && (
            <section className="candidate-communication-edit-panel">
              <header>
                <div>
                  <span><PencilLine size={16} aria-hidden="true" /> 结构化编辑</span>
                  <h3 ref={editHeadingRef} tabIndex={-1}>编辑表达并重新执行事实与质量审计</h3>
                  <p>相关证据和企业连接仍由服务端按引用组装，不能在文本框里自由新增经历。</p>
                </div>
                <button
                  type="button"
                  onClick={() => {
                    setEditing(false);
                    editButtonRef.current?.focus();
                  }}
                  aria-label="关闭编辑面板"
                ><X size={17} /></button>
              </header>
              <div className="candidate-communication-edit-grid">
                <label>
                  <span>直接回应</span>
                  <textarea value={directResponse} onChange={(event) => setDirectResponse(event.target.value)} />
                </label>
                <label>
                  <span>轻量提问</span>
                  <textarea value={lightQuestion} onChange={(event) => setLightQuestion(event.target.value)} />
                </label>
              </div>
              <div className="candidate-communication-selection-grid">
                <fieldset>
                  <legend>候选人事实引用</legend>
                  {current.availableReferences.candidateClaims.map((item) => (
                    <label key={item.claimId}>
                      <input
                        type="checkbox"
                        checked={selectedClaims.includes(item.claimId)}
                        onChange={() => setSelectedClaims((values) => toggle(values, item.claimId))}
                      />
                      <span><strong>{item.statement}</strong><small>{item.claimId}</small></span>
                    </label>
                  ))}
                </fieldset>
                <fieldset>
                  <legend>企业研究引用</legend>
                  {current.availableReferences.researchEvidence.map((item) => (
                    <label key={item.evidenceId}>
                      <input
                        type="checkbox"
                        checked={selectedResearch.includes(item.evidenceId)}
                        onChange={() => setSelectedResearch((values) => toggle(values, item.evidenceId))}
                      />
                      <span><strong>{item.summary}</strong><small>{item.sourceTitle}</small></span>
                    </label>
                  ))}
                </fieldset>
              </div>
              <label className="candidate-communication-wide-field">
                <span>待核对假设（每行一项，不进入正文）</span>
                <textarea value={pendingHypotheses} onChange={(event) => setPendingHypotheses(event.target.value)} />
              </label>
              {currentContent.requiredConfirmations.length > 0 && (
                <fieldset className="candidate-communication-confirmations">
                  <legend>本人逐项确认</legend>
                  <p>勾选仅表示本人已核对当前版本绑定的敏感原子声明，不会立即发送。</p>
                  {currentContent.requiredConfirmations.map((item) => (
                    <label key={item.field}>
                      <input
                        type="checkbox"
                        checked={confirmedSensitive.includes(item.field)}
                        onChange={() => setConfirmedSensitive((values) => (
                          toggle(values, item.field) as CandidateCommunicationConfirmationField[]
                        ))}
                      />
                      <span>我已本人核对并确认：{CONFIRMATION_LABELS[item.field]}</span>
                    </label>
                  ))}
                </fieldset>
              )}
              <footer>
                <button type="button" onClick={() => setEditing(false)}>取消</button>
                <button className="primary" type="button" onClick={() => void saveEdit()} disabled={Boolean(busy)}>
                  <Save size={16} /> {busy === "edit" ? "保存中…" : "保存新版本并再审计"}
                </button>
              </footer>
            </section>
          )}

          <section className="candidate-communication-approval">
            <header>
              <ClipboardCheck size={18} aria-hidden="true" />
              <div><h3>批准入队</h3><p>{current.approvalConsequence}</p></div>
            </header>
            {!approvalPreview && canMutate && (
              <button type="button" onClick={() => void previewApproval()} disabled={Boolean(busy)}>
                <ShieldCheck size={16} />
                {busy === "approval-preview" ? "预检中…" : "先检查批准后果与全部绑定"}
              </button>
            )}
            {approvalPreview && (
              <div className={approvalPreview.canApprove ? "candidate-communication-approval-ready" : "candidate-communication-approval-blocked"}>
                <strong>{approvalPreview.canApprove ? "可以批准入队" : "暂不能批准"}</strong>
                {approvalPreview.blockers.length > 0 && (
                  <ul>{approvalPreview.blockers.map((item) => <li key={item}>{item}</li>)}</ul>
                )}
                <p><LockKeyhole size={15} /> 本次批准不会发送消息，下一状态仅为等待统一执行器。</p>
                {approvalPreview.canApprove && (
                  <label>
                    <input
                      type="checkbox"
                      checked={approvalAcknowledged}
                      onChange={(event) => setApprovalAcknowledged(event.target.checked)}
                    />
                    <span>我理解：批准只进入待处理队列；当前外部执行关闭，不会真实发送。</span>
                  </label>
                )}
                <div>
                  <button type="button" onClick={() => setApprovalPreview(null)}>返回修改</button>
                  {approvalPreview.canApprove && (
                    <button
                      className="primary"
                      type="button"
                      disabled={!approvalAcknowledged || Boolean(busy)}
                      onClick={() => void approveQueue()}
                    >
                      <ClipboardCheck size={16} />
                      {busy === "approve" ? "批准中…" : "批准进入待处理队列"}
                    </button>
                  )}
                </div>
              </div>
            )}
            {current.draft.status === "approved_for_queue" && current.queue && (
              <div className="candidate-communication-queued">
                <CheckCircle2 size={18} />
                <span>
                  <strong>已批准入队</strong>
                  <small>{current.queue.consequence}</small>
                  <small>
                    执行桥接：{current.executionBridge.linked
                      ? current.executionBridge.status
                      : "等待精确绑定"}；真实发送仍需当前外部授权。
                  </small>
                  {(current.executionBridge.blockers ?? []).map((item) => (
                    <small key={item}>{item}</small>
                  ))}
                </span>
              </div>
            )}
          </section>

          <section className="candidate-communication-style-profile">
            <header>
              <UserCheck size={17} aria-hidden="true" />
              <div>
                <h3>本人语言风格档案</h3>
                <p>只学习本人主动样本和已批准历史；当前 {workspace!.styleProfile.sampleCount} 条样本。</p>
              </div>
            </header>
            <div>
              <span>平均长度 <b>{workspace!.styleProfile.averageLength}</b></span>
              <span>平均句长 <b>{workspace!.styleProfile.averageSentenceLength}</b></span>
              <span>专业程度 <b>{workspace!.styleProfile.professionalLevel}</b></span>
            </div>
            <label>
              <span>主动提供一条本人表达样本</span>
              <textarea
                value={styleSample}
                onChange={(event) => setStyleSample(event.target.value)}
                placeholder="不会从未批准的智能草稿、岗位说明或招聘方消息中学习"
              />
            </label>
            <button type="button" onClick={() => void saveStyle()} disabled={!styleSample.trim() || Boolean(busy)}>
              <Save size={16} /> {busy === "style" ? "保存中…" : "加入风格档案"}
            </button>
          </section>
        </>
      )}

      <p className="candidate-communication-live-status" aria-live="polite">
        {busy ? "正在处理本地沟通数据…" : "外部执行保持关闭"}
      </p>
    </section>
  );
}
