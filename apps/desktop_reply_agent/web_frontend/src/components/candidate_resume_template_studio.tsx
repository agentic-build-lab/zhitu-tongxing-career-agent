import {
  AlertTriangle,
  ArrowDown,
  ArrowUp,
  Bot,
  Check,
  CheckCircle2,
  ChevronRight,
  CircleAlert,
  Columns3,
  Eye,
  FileCheck2,
  FileDiff,
  FileSearch,
  FileText,
  Image as ImageIcon,
  LayoutTemplate,
  LockKeyhole,
  Palette,
  RefreshCw,
  Save,
  ShieldCheck,
  Sparkles,
  Type,
  X,
  XCircle,
} from "lucide-react";
import {
  type CSSProperties,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";

import {
  applyCandidateResumeAiProposal,
  approveCandidateResumePresentation,
  approveCandidateResumeRevision,
  auditResume,
  createCandidateResumePresentation,
  decideCandidateResumeAiProposalBlock,
  diffCandidateResumeRevision,
  exportCandidateResumePresentation,
  generateCandidateResumeAiProposal,
  loadCandidateResumeAiProposal,
  loadCandidateResumePresentation,
  loadCandidateResumeRevision,
  loadCandidateResumeTemplates,
  loadWorkspace,
  prepareCandidateResumeAiProposal,
  renderCandidateResumePlan,
  RESUME_FORMAL_EXPORT_CONFIRMATION,
  RESUME_AI_APPLY_CONFIRMATION,
  RESUME_PRESENTATION_APPROVAL_CONFIRMATION,
  saveCandidateResumePresentation,
  saveCandidateResumeRevision,
} from "../api";
import type {
  CandidateResumeAiPreparedApplication,
  CandidateResumeAiProposalBlock,
  CandidateResumeAiProposalWorkspace,
  CandidateResumeContentBlock,
  CandidateResumeFormalExport,
  CandidateResumeRenderPlan,
  CandidateResumeRenderSettings,
  CandidateResumePresentationSettings,
  CandidateResumePresentationWorkspace,
  CandidateResumeRevisionDiff,
  CandidateResumeRevisionWorkspace,
  CandidateResumeTemplateDefinition,
  CandidateResumeTemplateRegistryWorkspace,
} from "../api";
import type { WorkspaceSnapshot } from "../types";

const RESUME_APPROVAL_CONFIRMATION = "确认批准该简历版本";

const SECTION_LABELS: Record<string, string> = {
  identity: "个人信息",
  summary: "个人概述",
  skills: "核心技能",
  project: "项目经历",
  work: "工作与实习经历",
  research: "论文与研究",
  education: "教育背景",
  certificate: "证书与荣誉",
  links: "作品与链接",
  other: "其他经历",
};

type Notify = (message: string, tone?: "success" | "error" | "info") => void;

interface CandidateResumeTemplateStudioProps {
  revisionId: string;
  live: boolean;
  parentBusy: boolean;
  onSnapshot: (snapshot: WorkspaceSnapshot) => void;
  notify: Notify;
}

function templateMode(template: CandidateResumeTemplateDefinition | undefined) {
  return template?.atsLevel === "strict" ? "ats" : "human_reading";
}

function initialSettings(
  registry: CandidateResumeTemplateRegistryWorkspace,
  workspace: CandidateResumeRevisionWorkspace,
  presentationWorkspace?: CandidateResumePresentationWorkspace | null,
): CandidateResumeRenderSettings {
  const template = registry.templates.find(
    (item) => item.templateId === workspace.revision.content.templateId,
  ) ?? registry.templates[0];
  const kindsWithBlocks = new Set(
    workspace.revision.content.blocks.map((block) => block.sectionKind),
  );
  const hiddenSections = template.sectionOrder.filter((sectionKind) => (
    kindsWithBlocks.has(sectionKind)
    && !workspace.revision.content.blocks.some(
      (block) => block.sectionKind === sectionKind && block.visible,
    )
  ));
  const persistedSectionOrder = workspace.revision.content.blocks.reduce<string[]>(
    (result, block) => result.includes(block.sectionKind)
      ? result
      : [...result, block.sectionKind],
    [],
  );
  const sectionOrder = [
    ...persistedSectionOrder,
    ...template.sectionOrder.filter((value) => !persistedSectionOrder.includes(value)),
  ];
  const presentation = presentationWorkspace?.presentation;
  const persistedAppearance = presentation
    && presentation.resumeRevisionId === workspace.revision.revisionId
    && presentation.settings.templateId === template.templateId
      ? presentation.settings
      : null;
  return {
    templateId: template.templateId,
    fontSizePt: persistedAppearance?.fontSizePt ?? template.defaultFontSizePt,
    density: persistedAppearance?.density ?? template.defaultDensity,
    themeColor: persistedAppearance?.themeColor ?? template.defaultThemeColor,
    photoEnabled: persistedAppearance?.photoEnabled ?? false,
    hiddenSections,
    sectionOrder,
  };
}

function reorderContentBlocks(
  blocks: CandidateResumeContentBlock[],
  sectionOrder: string[],
) {
  const order = new Map(sectionOrder.map((sectionKind, index) => [sectionKind, index]));
  return blocks
    .map((block, index) => ({ block, index }))
    .sort((left, right) => (
      (order.get(left.block.sectionKind) ?? sectionOrder.length)
      - (order.get(right.block.sectionKind) ?? sectionOrder.length)
      || left.index - right.index
    ))
    .map(({ block }) => block);
}

function renderRequestSettings(
  workspace: CandidateResumeRevisionWorkspace,
  settings: CandidateResumeRenderSettings,
): CandidateResumeRenderSettings {
  return {
    ...settings,
    // Persisted invisible blocks are already excluded by the revision itself.
    // Sending them again as preview-only hidden sections would incorrectly
    // trip the server's appearance-change formal-export gate.
    hiddenSections: settings.hiddenSections.filter((sectionKind) => (
      workspace.revision.content.blocks.some((block) => (
        block.sectionKind === sectionKind && block.visible
      ))
    )),
  };
}

function presentationSettingsFrom(
  template: CandidateResumeTemplateDefinition,
  settings: CandidateResumeRenderSettings,
): CandidateResumePresentationSettings {
  return {
    mode: templateMode(template),
    templateId: settings.templateId,
    fontSizePt: settings.fontSizePt,
    density: settings.density,
    themeColor: settings.themeColor.toLowerCase(),
    photoEnabled: settings.photoEnabled,
  };
}

function renderPlanMatchesRequest(
  plan: CandidateResumeRenderPlan,
  workspace: CandidateResumeRevisionWorkspace,
  settings: CandidateResumeRenderSettings,
) {
  const flattenedBlockIds = plan.sections.flatMap((section) => (
    section.blocks.map((block) => block.blockId)
  ));
  return (
    plan.contractVersion === "resume_render_plan_v1"
    && plan.revisionId === workspace.revision.revisionId
    && plan.sourceContentHash === workspace.revision.contentHash
    && plan.template.templateId === settings.templateId
    && plan.appearance.fontSizePt === settings.fontSizePt
    && plan.appearance.density === settings.density
    && plan.appearance.themeColor.toLowerCase() === settings.themeColor.toLowerCase()
    && plan.appearance.photoEnabled === settings.photoEnabled
    && JSON.stringify(plan.appearance.sectionOrder) === JSON.stringify(settings.sectionOrder)
    && JSON.stringify(plan.orderedBlockIds) === JSON.stringify(flattenedBlockIds)
    && JSON.stringify(plan.blocks.map((block) => block.blockId)) === JSON.stringify(flattenedBlockIds)
    && new Set(plan.orderedBlockIds).size === plan.orderedBlockIds.length
    && plan.sections.every((section) => !settings.hiddenSections.includes(section.sectionKind))
    && plan.externalWritePerformed === false
  );
}

function validateRenderPlanResponse(
  plan: CandidateResumeRenderPlan,
  workspace: CandidateResumeRevisionWorkspace,
  settings: CandidateResumeRenderSettings,
) {
  if (!renderPlanMatchesRequest(plan, workspace, settings)) {
    throw new Error("服务端简历渲染计划与当前修订、设置或内容块顺序不一致");
  }
}

function focusableElements(root: HTMLElement | null) {
  if (!root) return [];
  return Array.from(root.querySelectorAll<HTMLElement>(
    'button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
  ));
}

function ResumeDiffDialog({
  currentRevisionId,
  history,
  initialFromRevisionId,
  loading,
  error,
  diff,
  onFromRevision,
  onClose,
}: {
  currentRevisionId: string;
  history: CandidateResumeRevisionWorkspace["history"];
  initialFromRevisionId: string;
  loading: boolean;
  error: string;
  diff: CandidateResumeRevisionDiff | null;
  onFromRevision: (revisionId: string) => void;
  onClose: () => void;
}) {
  const dialogRef = useRef<HTMLElement>(null);
  const titleRef = useRef<HTMLHeadingElement>(null);
  const previousFocus = useRef<HTMLElement | null>(null);

  useEffect(() => {
    previousFocus.current = window.document.activeElement instanceof HTMLElement
      ? window.document.activeElement
      : null;
    titleRef.current?.focus();
    return () => previousFocus.current?.focus();
  }, []);

  useEffect(() => {
    const handleKey = (event: KeyboardEvent) => {
      if (event.key === "Escape" && !loading) {
        event.preventDefault();
        onClose();
        return;
      }
      if (event.key !== "Tab") return;
      const items = focusableElements(dialogRef.current);
      if (!items.length) {
        event.preventDefault();
        titleRef.current?.focus();
        return;
      }
      const first = items[0];
      const last = items[items.length - 1];
      if (
        event.shiftKey
        && (window.document.activeElement === first || window.document.activeElement === titleRef.current)
      ) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && window.document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    };
    window.addEventListener("keydown", handleKey);
    return () => window.removeEventListener("keydown", handleKey);
  }, [loading, onClose]);

  const hasChanges = Boolean(diff && (
    diff.addedBlockIds.length
    || diff.removedBlockIds.length
    || diff.changedBlocks.length
    || diff.orderChanged
    || diff.targetChanged
    || diff.templateChanged
  ));

  return <div className="resume-diff-backdrop">
    <section
      ref={dialogRef}
      className="resume-diff-dialog"
      role="dialog"
      aria-modal="true"
      aria-labelledby="resume-diff-title"
    >
      <header>
        <div>
          <span><FileDiff size={16} /> SERVER REVISION DIFF</span>
          <h2 id="resume-diff-title" ref={titleRef} tabIndex={-1}>简历修订差异</h2>
          <p>差异只读取服务端修订，前端不会自行比较或补写正文。</p>
        </div>
        <button aria-label="关闭修订差异" disabled={loading} onClick={onClose}><X size={19} /></button>
      </header>
      <label className="resume-diff-revision-select">
        <span>对比来源版本</span>
        <select
          value={initialFromRevisionId}
          disabled={loading}
          onChange={(event) => onFromRevision(event.target.value)}
        >
          {history.filter((item) => item.revisionId !== currentRevisionId).map((item) => <option
            value={item.revisionId}
            key={item.revisionId}
          >v{item.version} · {item.status} · {item.createdBy}</option>)}
        </select>
      </label>
      {loading && <div className="resume-diff-state" role="status"><RefreshCw className="spin" size={18} /> 正在读取服务端差异…</div>}
      {error && <div className="resume-diff-state error" role="alert"><CircleAlert size={18} /> {error}</div>}
      {diff && !loading && <div className="resume-diff-content">
        <section className="resume-diff-summary">
          <span className={diff.templateChanged ? "changed" : ""}><b>{diff.templateChanged ? "已变化" : "未变化"}</b>模板</span>
          <span className={diff.targetChanged ? "changed" : ""}><b>{diff.targetChanged ? "已变化" : "未变化"}</b>岗位目标</span>
          <span className={diff.orderChanged ? "changed" : ""}><b>{diff.orderChanged ? "已变化" : "未变化"}</b>内容块顺序</span>
          <span><b>{diff.addedBlockIds.length}</b>新增块</span>
          <span><b>{diff.removedBlockIds.length}</b>移除块</span>
          <span><b>{diff.changedBlocks.length}</b>修改块</span>
        </section>
        {diff.templateChanged && <p className="resume-template-change">
          <LayoutTemplate size={15} /> {diff.fromTemplateId} <ChevronRight size={14} /> {diff.toTemplateId}
        </p>}
        {diff.changedBlocks.length > 0 && <section className="resume-diff-blocks">
          <h3>修改内容块</h3>
          {diff.changedBlocks.map((block) => <article key={block.blockId}>
            <strong>{block.blockId}</strong>
            <span>{block.fields.join(" · ")}</span>
            <small>{block.wordingChanged ? "措辞变化" : "措辞未变"} · {block.factBindingChanged ? "事实引用变化" : "事实引用未变"}</small>
          </article>)}
        </section>}
        {(diff.addedBlockIds.length > 0 || diff.removedBlockIds.length > 0) && <section className="resume-diff-lists">
          <div><strong>新增</strong>{diff.addedBlockIds.map((value) => <code key={value}>{value}</code>)}</div>
          <div><strong>移除</strong>{diff.removedBlockIds.map((value) => <code key={value}>{value}</code>)}</div>
        </section>}
        {!hasChanges && <div className="resume-diff-empty"><CheckCircle2 size={24} /><strong>两个版本没有语义差异</strong><small>模板、目标、顺序、内容块和事实引用均未变化。</small></div>}
      </div>}
      <footer><button disabled={loading} onClick={onClose}>关闭差异预览</button></footer>
    </section>
  </div>;
}

function ResumeAiProposalPanel({
  workspace,
  error,
  busy,
  focus,
  prepared,
  applyConfirmation,
  onFocus,
  onGenerate,
  onRefresh,
  onDecision,
  onPrepare,
  onApplyConfirmation,
  onApply,
}: {
  workspace: CandidateResumeAiProposalWorkspace | null;
  error: string;
  busy: string;
  focus: string;
  prepared: CandidateResumeAiPreparedApplication | null;
  applyConfirmation: string;
  onFocus: (value: string) => void;
  onGenerate: () => void;
  onRefresh: () => void;
  onDecision: (
    block: CandidateResumeAiProposalBlock,
    decision: "accepted" | "rejected",
  ) => void;
  onPrepare: () => void;
  onApplyConfirmation: (value: string) => void;
  onApply: () => void;
}) {
  const candidateFacts = new Map(
    workspace?.referenceCatalog.candidateFacts.map((item) => [
      item.referenceId,
      item,
    ]) ?? [],
  );
  const requirements = new Map(
    workspace?.referenceCatalog.jobRequirements.map((item) => [
      String(item.requirementId || ""),
      item,
    ]) ?? [],
  );
  const evidence = new Map(
    workspace?.referenceCatalog.companyEvidence.map((item) => [
      String(item.evidenceId || ""),
      item,
    ]) ?? [],
  );
  const statusLabel = workspace?.status === "ready_to_apply"
    ? "待应用"
    : workspace?.status === "applied"
      ? "已应用（未批准）"
      : workspace
        ? "逐块审阅中"
        : "尚未生成";

  const referenceGroup = (
    title: string,
    refs: string[],
    kind: "requirement" | "evidence" | "fact",
  ) => <section>
    <strong>{title}</strong>
    {!refs.length && <small className="resume-ai-no-reference">本次修改未使用此类引用</small>}
    {refs.map((reference) => {
      let detail = "";
      if (kind === "requirement") {
        const item = requirements.get(reference);
        detail = String(item?.requirementText || item?.canonicalName || "当前上下文未返回引用正文");
      } else if (kind === "evidence") {
        const item = evidence.get(reference);
        detail = String(item?.summary || item?.title || "当前上下文未返回证据摘要");
      } else {
        const item = candidateFacts.get(reference);
        detail = String(item?.statement || item?.title || "当前上下文未返回事实正文");
      }
      return <span className="resume-ai-reference" key={reference}>
        <code>{reference}</code><small>{detail}</small>
      </span>;
    })}
  </section>;

  return <section className="resume-ai-proposal-panel">
    <header>
      <div><Bot size={18} /><span><strong>逐块 AI 简历提案</strong><small>理由和三类引用必须完整，AI 没有批准权。</small></span></div>
      <em className={workspace ? workspace.status : "idle"}>
        {statusLabel}
      </em>
    </header>
    {!workspace && <div className="resume-ai-generate" role="region" aria-label="生成 AI 简历优化提案">
      <div>
        <strong><Sparkles size={15} /> 从当前 HEAD 生成事实约束提案</strong>
        <p>只把服务端已确认候选人事实用于正文；岗位说明与企业研究仅用于取舍和表达重点。未配置模型时会明确停用，不会展示演示数据或拼接假提案。</p>
      </div>
      <label>
        <span>优化重点（可选）</span>
        <textarea
          value={focus}
          maxLength={1000}
          disabled={Boolean(busy)}
          placeholder="例如：突出离线评测和可靠性交付；不要新增任何经历或数字"
          onChange={(event) => onFocus(event.target.value)}
        />
        <small>{focus.length}/1000</small>
      </label>
      <button className="primary" disabled={Boolean(busy)} onClick={onGenerate}>
        {busy === "generate" ? <RefreshCw className="spin" size={14} /> : <Sparkles size={14} />}
        {busy === "generate" ? "正在校验并生成…" : "生成逐块提案"}
      </button>
    </div>}
    {error && <div className="resume-ai-error" role="alert">
      <CircleAlert size={17} /><span><strong>AI 提案操作未完成</strong><small>{error}</small></span>
    </div>}
    {workspace && <>
      <div className="resume-ai-proposal-summary">
        <span><strong>{workspace.decisionCounts.pending}</strong>待决定</span>
        <span><strong>{workspace.decisionCounts.accepted}</strong>已接受</span>
        <span><strong>{workspace.decisionCounts.rejected}</strong>已拒绝</span>
        <span><strong>{workspace.proposal.provider}</strong>{workspace.proposal.model}</span>
        <button disabled={Boolean(busy)} onClick={onRefresh}><RefreshCw className={busy === "refresh" ? "spin" : ""} size={13} /> 刷新绑定</button>
      </div>
      {workspace.stale && <div className="resume-ai-stale" role="alert">
        <AlertTriangle size={17} /> 提案绑定的基础修订或上下文已经变化，不能接受、应用或正式导出。
      </div>}
      {!workspace.stale && workspace.status === "pending" && <p className="resume-ai-consequence">
        当前仅保存提案 ledger，没有写入简历修订。每个变化块都必须由本人接受或拒绝。
      </p>}
      <div className="resume-ai-blocks">
        {workspace.blocks.map((block) => <article key={block.blockId}>
          <header><span>{block.operation}</span><strong>{block.proposedBlock.title || block.blockId}</strong><em>{block.decision}</em></header>
          <p>{block.proposedBlock.text}</p>
          <section><strong>修改理由</strong><p>{block.reason}</p></section>
          <div className="resume-ai-reference-groups">
            {referenceGroup("岗位说明 / 结构化要求", block.jobRequirementRefs, "requirement")}
            {referenceGroup("企业研究证据", block.companyEvidenceRefs, "evidence")}
            {referenceGroup("已确认候选人事实", block.candidateFactRefs, "fact")}
          </div>
          <footer>
            <button
              disabled={workspace.stale || block.decision !== "pending" || Boolean(busy)}
              onClick={() => onDecision(block, "rejected")}
            ><XCircle size={14} /> 拒绝此块</button>
            <button
              className="primary"
              disabled={workspace.stale || block.decision !== "pending" || Boolean(busy)}
              onClick={() => onDecision(block, "accepted")}
            ><CheckCircle2 size={14} /> 接受此块</button>
          </footer>
        </article>)}
      </div>
      {workspace.status === "ready_to_apply" && <section className="resume-ai-apply-gate">
        <header><ShieldCheck size={16} /><span><strong>决定已完整，仍未写入简历</strong><small>先预览服务端合并摘要，再输入完整确认短语应用已接受块。</small></span></header>
        {workspace.decisionCounts.accepted === 0 ? <p className="resume-ai-all-rejected"><CheckCircle2 size={15} /> 所有变化均已拒绝，无需创建空修订；当前简历保持不变。</p> : <>
          <button disabled={Boolean(busy) || !workspace.actions.canPrepare} onClick={onPrepare}>
            {busy === "prepare" ? <RefreshCw className="spin" size={14} /> : <FileDiff size={14} />}
            {busy === "prepare" ? "正在准备合并…" : "预览服务端合并摘要"}
          </button>
          {prepared && <div className="resume-ai-prepared">
            <strong>合并摘要已冻结</strong>
            <span>{prepared.acceptedBlockIds.length} 个接受块 · {prepared.rejectedBlockIds.length} 个拒绝块</span>
            <code>{prepared.mergedContentHash}</code>
            <small>这不是批准：应用后只会创建 `user` 本地修订，状态仍未批准，正式导出继续阻断。</small>
          </div>}
          <label className="resume-ai-apply-confirmation">
            <span>输入：{RESUME_AI_APPLY_CONFIRMATION}</span>
            <input
              value={applyConfirmation}
              disabled={Boolean(busy) || !prepared}
              autoComplete="off"
              onChange={(event) => onApplyConfirmation(event.target.value)}
            />
          </label>
          <button
            className="primary"
            disabled={Boolean(busy) || !prepared || !workspace.actions.canApply || applyConfirmation.trim() !== RESUME_AI_APPLY_CONFIRMATION}
            onClick={onApply}
          ><CheckCircle2 size={14} /> {busy === "apply" ? "正在创建未批准修订…" : "应用接受块（仍需另行批准）"}</button>
        </>}
      </section>}
      {workspace.status === "applied" && <div className="resume-ai-applied" role="status">
        <CheckCircle2 size={18} /><span><strong>接受块已写入新的本地修订</strong><small>该修订由 user 创建且仍未批准；请在上方重新审阅、批准后，正式导出才可能开放。没有执行投递、发送消息或任何外部写入。</small></span>
      </div>}
    </>}
  </section>;
}

type ResumePageStyle = CSSProperties & Record<`--resume-${string}`, string>;

function CandidateResumeA4Preview({ plan }: { plan: CandidateResumeRenderPlan }) {
  const margin = plan.template.page.marginMm;
  const style: ResumePageStyle = {
    width: `${plan.template.page.widthMm}mm`,
    minHeight: `${plan.template.page.heightMm}mm`,
    padding: `${margin[0]}mm ${margin[1]}mm ${margin[2]}mm ${margin[3]}mm`,
    fontFamily: plan.styleTokens.fontFamily.join(", "),
    fontSize: `${plan.styleTokens.bodyFontSizePt}pt`,
    lineHeight: plan.styleTokens.bodyLineHeight,
    "--resume-theme": plan.styleTokens.themeColor,
    "--resume-title-size": `${plan.styleTokens.titleFontSizePt}pt`,
    "--resume-heading-size": `${plan.styleTokens.sectionHeadingFontSizePt}pt`,
    "--resume-paragraph-gap": `${plan.styleTokens.paragraphSpaceAfterPt}pt`,
    "--resume-section-gap": `${plan.styleTokens.sectionSpaceBeforePt}pt`,
    "--resume-page-height": `${plan.template.page.heightMm}mm`,
  };
  return <div className="resume-a4-stage" aria-label="服务端 A4 简历渲染计划预览">
    <article
      className={`resume-a4-sheet template-${plan.template.templateId} mode-${plan.presentationMode} density-${plan.appearance.density}`}
      style={style}
      data-render-contract={plan.contractVersion}
      data-render-fingerprint={plan.renderFingerprint}
      data-heading-keep-with-next={plan.styleTokens.headingKeepWithNext}
      data-widow-orphan-control={plan.styleTokens.paragraphWidowOrphanControl}
    >
      {plan.appearance.photoEnabled && <div className="resume-photo-placeholder" aria-label="照片布局占位，当前渲染计划未提供照片文件">
        <ImageIcon size={20} /><span>照片位</span>
      </div>}
      {plan.sections.map((section) => <section
        className={`resume-plan-section section-${section.sectionKind}`}
        key={section.sectionKind}
      >
        <h2>{section.label}</h2>
        {section.blocks.map((block) => <article
          className={`resume-plan-block fact-state-${block.factState}`}
          key={block.blockId}
        >
          {block.title && <h3>{block.title}</h3>}
          <p>{block.text}</p>
        </article>)}
      </section>)}
      {!plan.sections.length && <div className="resume-a4-empty">
        <FileText size={28} /><strong>服务端渲染计划没有可见内容块</strong><small>请恢复至少一个模块后重新请求预览。</small>
      </div>}
    </article>
  </div>;
}

export function CandidateResumeTemplateStudio({
  revisionId,
  live,
  parentBusy,
  onSnapshot,
  notify,
}: CandidateResumeTemplateStudioProps) {
  const [registry, setRegistry] = useState<CandidateResumeTemplateRegistryWorkspace | null>(null);
  const [workspace, setWorkspace] = useState<CandidateResumeRevisionWorkspace | null>(null);
  const [settings, setSettings] = useState<CandidateResumeRenderSettings | null>(null);
  const [presentationWorkspace, setPresentationWorkspace] = useState<CandidateResumePresentationWorkspace | null>(null);
  const [presentationLoading, setPresentationLoading] = useState(false);
  const [presentationError, setPresentationError] = useState("");
  const [presentationApprovalPhrase, setPresentationApprovalPhrase] = useState("");
  const [formalExportPhrase, setFormalExportPhrase] = useState("");
  const [formalExportResult, setFormalExportResult] = useState<CandidateResumeFormalExport | null>(null);
  const [visibilityTouched, setVisibilityTouched] = useState<string[]>([]);
  const [renderPlan, setRenderPlan] = useState<CandidateResumeRenderPlan | null>(null);
  const [loading, setLoading] = useState(false);
  const [loadError, setLoadError] = useState("");
  const [planLoading, setPlanLoading] = useState(false);
  const [planError, setPlanError] = useState("");
  const [operationBusy, setOperationBusy] = useState("");
  const [saveConfirmed, setSaveConfirmed] = useState(false);
  const [approvalPhrase, setApprovalPhrase] = useState("");
  const [auditSummary, setAuditSummary] = useState("");
  const [diffOpen, setDiffOpen] = useState(false);
  const [diffFromRevisionId, setDiffFromRevisionId] = useState("");
  const [diffLoading, setDiffLoading] = useState(false);
  const [diffError, setDiffError] = useState("");
  const [diff, setDiff] = useState<CandidateResumeRevisionDiff | null>(null);
  const [proposalWorkspace, setProposalWorkspace] = useState<CandidateResumeAiProposalWorkspace | null>(null);
  const [proposalFocus, setProposalFocus] = useState("");
  const [proposalBusy, setProposalBusy] = useState("");
  const [proposalError, setProposalError] = useState("");
  const [proposalPrepared, setProposalPrepared] = useState<CandidateResumeAiPreparedApplication | null>(null);
  const [proposalApplyConfirmation, setProposalApplyConfirmation] = useState("");
  const loadRequest = useRef(0);
  const planRequest = useRef(0);

  const loadStudio = useCallback(async () => {
    if (!live || !revisionId) {
      setRegistry(null);
      setWorkspace(null);
      setSettings(null);
      setPresentationWorkspace(null);
      setPresentationError("");
      setPresentationApprovalPhrase("");
      setFormalExportPhrase("");
      setFormalExportResult(null);
      setRenderPlan(null);
      setLoading(false);
      setLoadError("");
      setProposalWorkspace(null);
      setProposalPrepared(null);
      setProposalApplyConfirmation("");
      setProposalError("");
      return;
    }
    const requestId = loadRequest.current + 1;
    loadRequest.current = requestId;
    setLoading(true);
    setLoadError("");
    try {
      const [nextRegistry, nextWorkspace] = await Promise.all([
        loadCandidateResumeTemplates(),
        loadCandidateResumeRevision(revisionId),
      ]);
      if (loadRequest.current !== requestId) return;
      const persistedTemplate = nextRegistry.templates.find(
        (item) => item.templateId === nextWorkspace.revision.content.templateId,
      ) ?? nextRegistry.templates[0];
      const nextPresentation = await loadCandidateResumePresentation(
        nextWorkspace.revision.revisionId,
        templateMode(persistedTemplate),
      );
      if (loadRequest.current !== requestId) return;
      setRegistry(nextRegistry);
      setWorkspace(nextWorkspace);
      setPresentationWorkspace(nextPresentation);
      setPresentationError("");
      setSettings(initialSettings(nextRegistry, nextWorkspace, nextPresentation));
      setVisibilityTouched([]);
      setSaveConfirmed(false);
      setApprovalPhrase("");
      setPresentationApprovalPhrase("");
      setFormalExportPhrase("");
      setFormalExportResult(null);
      setProposalWorkspace((current) => (
        current
        && (
          current.baseRevisionId === nextWorkspace.revision.revisionId
          || (
            current.status === "applied"
            && current.proposal.appliedRevisionId
              === nextWorkspace.revision.revisionId
          )
        )
          ? current
          : null
      ));
      setProposalPrepared(null);
      setProposalApplyConfirmation("");
      setProposalError("");
    } catch (value) {
      if (loadRequest.current !== requestId) return;
      setLoadError(value instanceof Error ? value.message : "简历模板工作台加载失败");
      setRegistry(null);
      setWorkspace(null);
      setSettings(null);
      setPresentationWorkspace(null);
      setRenderPlan(null);
    } finally {
      if (loadRequest.current === requestId) setLoading(false);
    }
  }, [live, revisionId]);

  useEffect(() => {
    void loadStudio();
  }, [loadStudio]);

  const settingsFingerprint = settings ? JSON.stringify(settings) : "";
  useEffect(() => {
    if (!live || !workspace || !settings) return;
    const requestId = planRequest.current + 1;
    planRequest.current = requestId;
    setPlanLoading(true);
    setPlanError("");
    setRenderPlan(null);
    const timer = window.setTimeout(() => {
      void renderCandidateResumePlan(
        workspace.revision.revisionId,
        renderRequestSettings(workspace, settings),
      )
        .then((next) => {
          if (planRequest.current !== requestId) return;
          validateRenderPlanResponse(next, workspace, settings);
          setRenderPlan(next);
        })
        .catch((value) => {
          if (planRequest.current !== requestId) return;
          setRenderPlan(null);
          setPlanError(value instanceof Error ? value.message : "A4 渲染计划加载失败");
        })
        .finally(() => {
          if (planRequest.current === requestId) setPlanLoading(false);
        });
    }, 180);
    return () => window.clearTimeout(timer);
  }, [live, workspace?.revision.revisionId, settingsFingerprint]);

  const selectedTemplate = useMemo(() => registry?.templates.find(
    (item) => item.templateId === settings?.templateId,
  ), [registry, settings?.templateId]);
  const effectiveBusy = parentBusy || Boolean(operationBusy) || Boolean(proposalBusy);
  const blocksBySection = useMemo(() => {
    const result = new Map<string, CandidateResumeContentBlock[]>();
    for (const block of workspace?.revision.content.blocks ?? []) {
      result.set(block.sectionKind, [...(result.get(block.sectionKind) ?? []), block]);
    }
    return result;
  }, [workspace]);
  const persistableChanges = Boolean(workspace && settings && (() => {
    const reordered = reorderContentBlocks(
      workspace.revision.content.blocks,
      settings.sectionOrder,
    );
    return workspace.revision.content.templateId !== settings.templateId
      || reordered.some((block, index) => (
        block.blockId !== workspace.revision.content.blocks[index]?.blockId
      ))
      || visibilityTouched.some((sectionKind) => (
        workspace.revision.content.blocks.some((block) => (
          block.sectionKind === sectionKind
          && block.visible === settings.hiddenSections.includes(sectionKind)
        ))
      ));
  })());
  const planMatchesCurrentSettings = Boolean(
    renderPlan
    && workspace
    && settings
    && renderPlanMatchesRequest(renderPlan, workspace, settings),
  );
  const currentPresentationSettings = selectedTemplate && settings
    ? presentationSettingsFrom(selectedTemplate, settings)
    : null;
  const persistedPresentation = presentationWorkspace?.presentation ?? null;
  const presentationMatchesCurrentSettings = Boolean(
    persistedPresentation
    && currentPresentationSettings
    && persistedPresentation.resumeRevisionId === workspace?.revision.revisionId
    && JSON.stringify(persistedPresentation.settings)
      === JSON.stringify(currentPresentationSettings)
    && persistedPresentation.renderFingerprint === renderPlan?.renderFingerprint,
  );
  const presentationDirty = Boolean(
    currentPresentationSettings
    && (!persistedPresentation || !presentationMatchesCurrentSettings),
  );
  const presentationFormalAllowed = Boolean(
    workspace?.revision.status === "approved"
    && presentationWorkspace?.formalExportAllowed
    && persistedPresentation?.status === "approved"
    && presentationMatchesCurrentSettings
    && planMatchesCurrentSettings,
  );

  const chooseTemplate = (template: CandidateResumeTemplateDefinition) => {
    setSettings((current) => current ? {
      ...current,
      templateId: template.templateId,
      fontSizePt: template.defaultFontSizePt,
      density: template.defaultDensity,
      themeColor: template.defaultThemeColor,
      photoEnabled: current.photoEnabled && template.supportsPhoto,
      sectionOrder: [...template.sectionOrder],
    } : current);
  };

  const choosePresentationMode = (mode: "ats" | "human_reading") => {
    const template = registry?.templates.find((item) => (
      mode === "ats" ? item.atsLevel === "strict" : item.atsLevel !== "strict"
    ));
    if (template) chooseTemplate(template);
  };

  const toggleSection = (sectionKind: string) => {
    setVisibilityTouched((current) => current.includes(sectionKind)
      ? current
      : [...current, sectionKind]);
    setSettings((current) => {
      if (!current) return current;
      const hidden = current.hiddenSections.includes(sectionKind);
      return {
        ...current,
        hiddenSections: hidden
          ? current.hiddenSections.filter((value) => value !== sectionKind)
          : [...current.hiddenSections, sectionKind],
      };
    });
  };

  const moveSection = (index: number, direction: -1 | 1) => {
    setSettings((current) => {
      if (!current) return current;
      const target = index + direction;
      if (target < 0 || target >= current.sectionOrder.length) return current;
      const next = [...current.sectionOrder];
      [next[index], next[target]] = [next[target], next[index]];
      return { ...current, sectionOrder: next };
    });
  };

  const refreshGlobalWorkspace = async () => {
    try {
      onSnapshot(await loadWorkspace());
    } catch {
      notify("简历版本已保存，但左侧文档摘要暂未刷新；重新进入页面即可同步。", "info");
    }
  };

  const applyRevisionWorkspace = async (
    next: CandidateResumeRevisionWorkspace,
    success: string,
  ) => {
    setWorkspace(next);
    let nextPresentation: CandidateResumePresentationWorkspace | null = null;
    if (registry) {
      const persistedTemplate = registry.templates.find(
        (item) => item.templateId === next.revision.content.templateId,
      ) ?? registry.templates[0];
      try {
        nextPresentation = await loadCandidateResumePresentation(
          next.revision.revisionId,
          templateMode(persistedTemplate),
        );
        setPresentationError("");
      } catch (value) {
        setPresentationError(value instanceof Error ? value.message : "简历版式状态加载失败");
      }
      setSettings(initialSettings(registry, next, nextPresentation));
    }
    setPresentationWorkspace(nextPresentation);
    setVisibilityTouched([]);
    setSaveConfirmed(false);
    setApprovalPhrase("");
    setPresentationApprovalPhrase("");
    setFormalExportPhrase("");
    setFormalExportResult(null);
    setAuditSummary("");
    notify(success, "success");
    await refreshGlobalWorkspace();
  };

  const savePersistableAppearance = async () => {
    if (!live || !workspace || !settings || effectiveBusy || !saveConfirmed) return;
    setOperationBusy("save");
    try {
      const touched = new Set(visibilityTouched);
      const visibilityUpdatedBlocks = workspace.revision.content.blocks.map((block) => ({
        ...block,
        visible: touched.has(block.sectionKind)
          ? !settings.hiddenSections.includes(block.sectionKind)
          : block.visible,
      }));
      const content = {
        ...workspace.revision.content,
        templateId: settings.templateId,
        blocks: reorderContentBlocks(visibilityUpdatedBlocks, settings.sectionOrder),
      };
      const next = await saveCandidateResumeRevision(
        workspace.revision.revisionId,
        {
          expectedHeadRevisionId: workspace.revision.revisionId,
          expectedContentHash: workspace.revision.contentHash,
          expectedCandidateFactsFingerprint: workspace.revision.candidateFactsFingerprint,
          content,
          confirmFactPreserving: true,
        },
      );
      await applyRevisionWorkspace(
        next,
        "模板、模块显隐与章节顺序已保存为新的不可变修订（内容修订）；外观需在内容批准后另行保存为版式修订。",
      );
    } catch (value) {
      notify(value instanceof Error ? value.message : "简历设置保存失败", "error");
    } finally {
      setOperationBusy("");
    }
  };

  const approveRevision = async () => {
    if (
      !live
      || !workspace
      || effectiveBusy
      || approvalPhrase.trim() !== RESUME_APPROVAL_CONFIRMATION
      || persistableChanges
    ) return;
    setOperationBusy("approve");
    try {
      const next = await approveCandidateResumeRevision(
        workspace.revision.revisionId,
        {
          expectedHeadRevisionId: workspace.revision.revisionId,
          expectedContentHash: workspace.revision.contentHash,
          expectedCandidateFactsFingerprint: workspace.revision.candidateFactsFingerprint,
          confirmation: RESUME_APPROVAL_CONFIRMATION,
        },
      );
      await applyRevisionWorkspace(next, "简历事实内容已由本人批准；还需保存并批准当前字号、密度、主题色和照片版式后才能正式导出。");
    } catch (value) {
      notify(value instanceof Error ? value.message : "简历版本批准失败", "error");
    } finally {
      setOperationBusy("");
    }
  };

  const runAudit = async () => {
    if (!workspace || effectiveBusy || !live) return;
    setOperationBusy("audit");
    try {
      const report = await auditResume(workspace.revision.revisionId);
      setAuditSummary(report.blocking
        ? `ATS ${report.score} 分 · ${report.issues.length} 个问题，其中存在阻断项`
        : `ATS ${report.score} 分 · ${report.issues.length} 条提示 · ${report.unsupportedRequirements.length} 项要求暂无证据`);
      notify("ATS 与事实引用检查已完成。", "success");
    } catch (value) {
      notify(value instanceof Error ? value.message : "ATS 检查失败", "error");
    } finally {
      setOperationBusy("");
    }
  };

  const savePresentation = async () => {
    if (
      !workspace
      || workspace.revision.status !== "approved"
      || !selectedTemplate
      || !currentPresentationSettings
      || !planMatchesCurrentSettings
      || persistableChanges
      || !presentationDirty
      || effectiveBusy
      || !live
    ) return;
    setOperationBusy("presentation-save");
    setPresentationLoading(true);
    try {
      const next = persistedPresentation
        ? await saveCandidateResumePresentation(
          persistedPresentation.presentationId,
          persistedPresentation.revision,
          currentPresentationSettings,
        )
        : await createCandidateResumePresentation(
          workspace.revision.revisionId,
          currentPresentationSettings,
        );
      setPresentationWorkspace(next);
      setPresentationError("");
      setPresentationApprovalPhrase("");
      setFormalExportPhrase("");
      setFormalExportResult(null);
      notify("当前字号、密度、主题色和照片设置已保存为本地版式草稿。", "success");
    } catch (value) {
      const message = value instanceof Error ? value.message : "简历版式保存失败";
      setPresentationError(message);
      notify(message, "error");
    } finally {
      setPresentationLoading(false);
      setOperationBusy("");
    }
  };

  const approvePresentation = async () => {
    if (
      !persistedPresentation
      || persistedPresentation.status !== "draft"
      || !presentationMatchesCurrentSettings
      || presentationApprovalPhrase.trim() !== RESUME_PRESENTATION_APPROVAL_CONFIRMATION
      || effectiveBusy
      || !live
    ) return;
    setOperationBusy("presentation-approve");
    setPresentationLoading(true);
    try {
      const next = await approveCandidateResumePresentation(
        persistedPresentation.presentationId,
        {
          expectedRevision: persistedPresentation.revision,
          expectedRenderFingerprint: persistedPresentation.renderFingerprint,
          confirmation: RESUME_PRESENTATION_APPROVAL_CONFIRMATION,
        },
      );
      setPresentationWorkspace(next);
      setPresentationError("");
      setPresentationApprovalPhrase("");
      setFormalExportResult(null);
      notify("当前版式与精确渲染指纹已由本人批准。", "success");
    } catch (value) {
      const message = value instanceof Error ? value.message : "简历版式批准失败";
      setPresentationError(message);
      notify(message, "error");
    } finally {
      setPresentationLoading(false);
      setOperationBusy("");
    }
  };

  const exportFormal = async () => {
    if (
      !persistedPresentation
      || !presentationFormalAllowed
      || formalExportPhrase.trim() !== RESUME_FORMAL_EXPORT_CONFIRMATION
      || effectiveBusy
      || !live
    ) return;
    setOperationBusy("export");
    try {
      const result = await exportCandidateResumePresentation(
        persistedPresentation.presentationId,
        {
          expectedRevision: persistedPresentation.revision,
          expectedRenderFingerprint: persistedPresentation.renderFingerprint,
          formats: ["docx", "pdf"],
          confirmation: RESUME_FORMAL_EXPORT_CONFIRMATION,
        },
      );
      setFormalExportResult(result);
      setFormalExportPhrase("");
      notify("服务端已生成绑定当前批准内容与版式的正式 DOCX/PDF。", "success");
    } catch (value) {
      notify(value instanceof Error ? value.message : "正式导出失败", "error");
    } finally {
      setOperationBusy("");
    }
  };

  const loadDiff = useCallback(async (fromRevisionId: string) => {
    if (!workspace || !fromRevisionId || !live) return;
    setDiffFromRevisionId(fromRevisionId);
    setDiffLoading(true);
    setDiffError("");
    setDiff(null);
    try {
      setDiff(await diffCandidateResumeRevision(
        workspace.revision.revisionId,
        fromRevisionId,
      ));
    } catch (value) {
      setDiffError(value instanceof Error ? value.message : "修订差异加载失败");
    } finally {
      setDiffLoading(false);
    }
  }, [live, workspace]);

  const openDiff = () => {
    if (!workspace) return;
    const fromRevisionId = workspace.revision.parentRevisionId
      || workspace.history.find((item) => item.revisionId !== workspace.revision.revisionId)?.revisionId
      || "";
    if (!fromRevisionId) {
      notify("当前简历只有一个修订，暂无可比较版本。", "info");
      return;
    }
    setDiffOpen(true);
    void loadDiff(fromRevisionId);
  };

  const generateProposal = async () => {
    if (!live || !workspace || !workspace.isHeadRevision || effectiveBusy) return;
    setProposalBusy("generate");
    setProposalError("");
    setProposalPrepared(null);
    setProposalApplyConfirmation("");
    try {
      const next = await generateCandidateResumeAiProposal(
        workspace.revision.revisionId,
        {
          expectedHeadRevisionId: workspace.revision.revisionId,
          expectedContentHash: workspace.revision.contentHash,
          expectedCandidateFactsFingerprint: workspace.revision.candidateFactsFingerprint,
          focus: proposalFocus.trim(),
        },
      );
      if (
        next.contractVersion !== "candidate_resume_ai_proposal_web_v1"
        || next.baseRevisionId !== workspace.revision.revisionId
        || next.baseContentHash !== workspace.revision.contentHash
        || next.externalWritePerformed !== false
      ) throw new Error("服务端返回的 AI 提案与当前简历绑定不一致");
      setProposalWorkspace(next);
      notify("AI 只创建了逐块审阅提案；当前简历修订尚未改变。", "success");
    } catch (value) {
      setProposalWorkspace(null);
      setProposalError(value instanceof Error ? value.message : "智能简历提案生成失败；没有创建演示提案");
    } finally {
      setProposalBusy("");
    }
  };

  const refreshProposal = async () => {
    if (!proposalWorkspace || effectiveBusy) return;
    setProposalBusy("refresh");
    setProposalError("");
    try {
      const next = await loadCandidateResumeAiProposal(proposalWorkspace.proposalId);
      if (
        next.contractVersion !== "candidate_resume_ai_proposal_web_v1"
        || next.proposalId !== proposalWorkspace.proposalId
        || next.externalWritePerformed !== false
      ) throw new Error("服务端返回了不一致的 AI 提案详情");
      setProposalWorkspace(next);
      if (next.stale) {
        setProposalPrepared(null);
        setProposalApplyConfirmation("");
      }
    } catch (value) {
      setProposalError(value instanceof Error ? value.message : "AI 简历提案刷新失败");
    } finally {
      setProposalBusy("");
    }
  };

  const decideProposalBlock = async (
    block: CandidateResumeAiProposalBlock,
    decision: "accepted" | "rejected",
  ) => {
    if (!proposalWorkspace || proposalWorkspace.stale || effectiveBusy) return;
    setProposalBusy(`decision:${block.blockId}`);
    setProposalError("");
    setProposalPrepared(null);
    setProposalApplyConfirmation("");
    try {
      const next = await decideCandidateResumeAiProposalBlock(
        proposalWorkspace.proposalId,
        block.blockId,
        {
          decision,
          expectedProposalRevision: proposalWorkspace.proposal.revision,
          expectedBlockRevision: block.decisionRevision,
          note: "",
        },
      );
      setProposalWorkspace(next);
      notify(
        decision === "accepted"
          ? "该变化块已接受；尚未写入简历修订。"
          : "该变化块已拒绝；不会写入简历修订。",
        "success",
      );
    } catch (value) {
      setProposalError(value instanceof Error ? value.message : "AI 提案逐块决定失败");
    } finally {
      setProposalBusy("");
    }
  };

  const prepareProposal = async () => {
    if (!proposalWorkspace?.actions.canPrepare || effectiveBusy) return;
    setProposalBusy("prepare");
    setProposalError("");
    setProposalApplyConfirmation("");
    try {
      const result = await prepareCandidateResumeAiProposal(
        proposalWorkspace.proposalId,
        proposalWorkspace.proposal.revision,
      );
      if (
        result.externalWritePerformed !== false
        || result.formalExportAllowed !== false
        || result.workspace.proposalId !== proposalWorkspace.proposalId
        || result.preparedApplication.proposalId !== proposalWorkspace.proposalId
      ) throw new Error("服务端返回了不一致的 AI 提案合并摘要");
      setProposalWorkspace(result.workspace);
      setProposalPrepared(result.preparedApplication);
      notify("合并摘要已就绪，但仍未创建或批准简历修订。", "success");
    } catch (value) {
      setProposalPrepared(null);
      setProposalError(value instanceof Error ? value.message : "AI 提案合并摘要准备失败");
    } finally {
      setProposalBusy("");
    }
  };

  const applyProposal = async () => {
    if (
      !proposalWorkspace?.actions.canApply
      || !proposalPrepared
      || proposalApplyConfirmation.trim() !== RESUME_AI_APPLY_CONFIRMATION
      || effectiveBusy
    ) return;
    setProposalBusy("apply");
    setProposalError("");
    try {
      const result = await applyCandidateResumeAiProposal(
        proposalWorkspace.proposalId,
        {
          expectedProposalRevision: proposalWorkspace.proposal.revision,
          confirmation: RESUME_AI_APPLY_CONFIRMATION,
        },
      );
      if (
        result.externalWritePerformed !== false
        || result.formalExportAllowed !== false
        || result.applied.externalWritePerformed !== false
        || result.applied.createdBy !== "user"
        || result.revisionWorkspace.revision.status === "approved"
        || result.revisionWorkspace.formalExportAllowed
      ) throw new Error("AI 提案应用结果违反未批准修订安全边界");
      setProposalWorkspace(result.workspace);
      setProposalPrepared(null);
      setProposalApplyConfirmation("");
      await applyRevisionWorkspace(
        result.revisionWorkspace,
        "已创建本人本地修订，但该版本仍未批准；请继续审阅后再决定是否批准。",
      );
    } catch (value) {
      setProposalError(value instanceof Error ? value.message : "AI 提案应用失败");
    } finally {
      setProposalBusy("");
    }
  };

  if (!revisionId) {
    return <section className="panel resume-template-studio resume-studio-empty">
      <FileText size={31} /><strong>请选择一份有修订记录的简历</strong><p>选择后才会按需读取模板、修订与服务端 A4 渲染计划。</p>
    </section>;
  }

  if (!live) {
    return <section className="panel resume-template-studio resume-studio-empty demo">
      <LockKeyhole size={31} /><strong>演示模式不构造简历正文或模板预览</strong><p>真实 A4 预览必须来自服务端校验后的渲染计划；当前不会用全局画像或示例数据代替。</p>
    </section>;
  }

  if (loading) {
    return <section className="panel resume-template-studio resume-studio-empty" role="status">
      <RefreshCw className="spin" size={28} /><strong>正在读取模板注册表与简历修订…</strong><p>随后会单独请求服务端 A4 渲染计划。</p>
    </section>;
  }

  if (loadError || !registry || !workspace || !settings || !selectedTemplate) {
    return <section className="panel resume-template-studio resume-studio-empty error" role="alert">
      <CircleAlert size={29} /><strong>简历模板工作台暂时不可用</strong><p>{loadError || "服务端没有返回完整的模板或修订契约。"}</p><button onClick={() => void loadStudio()}><RefreshCw size={14} /> 重试</button>
    </section>;
  }

  const currentMode = templateMode(selectedTemplate);
  const revisionStatusLabel = {
    draft: "草稿",
    fact_review_required: "待核对事实",
    approved: "已批准",
    archived: "已归档",
  }[workspace.revision.status];
  const planFormalAllowed = presentationFormalAllowed;
  const formalBlockedReasons = [
    workspace.revision.status !== "approved" ? "简历事实内容尚未批准" : "",
    persistableChanges ? "模板、显隐或顺序仍有未保存修改" : "",
    !planMatchesCurrentSettings ? "服务端 A4 渲染计划尚未匹配当前设置" : "",
    !persistedPresentation ? "当前修订尚未保存版式草稿" : "",
    persistedPresentation && !presentationMatchesCurrentSettings ? "当前外观与已保存版式不一致" : "",
    persistedPresentation?.status === "draft" ? "当前版式尚未由本人批准" : "",
    presentationError,
  ].filter(Boolean);
  return <section className="resume-template-studio" aria-label="简历模板与 A4 预览工作台">
    <header className="resume-studio-commandbar">
      <div>
        <span>简历排版方案 · 以本地服务为准</span>
        <h2>{workspace.document.title}</h2>
        <p>第 {workspace.revision.version} 版 · {revisionStatusLabel} · {workspace.isHeadRevision ? "当前修订" : "历史修订"}</p>
      </div>
      <div className="resume-studio-command-actions">
        <button disabled={effectiveBusy} onClick={() => void runAudit()}><FileSearch size={15} /> ATS / 事实检查</button>
        <button disabled={effectiveBusy || workspace.revisionCount < 2} onClick={openDiff}><FileDiff size={15} /> 差异预览</button>
        <button className="primary" disabled={effectiveBusy || !planFormalAllowed || formalExportPhrase.trim() !== RESUME_FORMAL_EXPORT_CONFIRMATION} onClick={() => void exportFormal()}><FileCheck2 size={15} /> {operationBusy === "export" ? "正在导出…" : "正式导出"}</button>
      </div>
    </header>

    <div className={`resume-formal-export-gate ${planFormalAllowed ? "allowed" : "blocked"}`}>
      {planFormalAllowed ? <CheckCircle2 size={18} /> : <LockKeyhole size={18} />}
      <div>
        <strong>{planFormalAllowed ? "服务端允许正式导出" : "当前仅可预览，正式导出已阻断"}</strong>
        <small>{planFormalAllowed
          ? `内容与版式批准绑定有效 · 渲染指纹 ${renderPlan?.renderFingerprint.slice(0, 12)}`
          : (formalBlockedReasons.join("；") || planError || "等待服务端渲染计划判断")}</small>
      </div>
      <span>正式导出：{planFormalAllowed ? "已允许" : "已阻断"}</span>
    </div>

    <nav className="resume-presentation-switch" aria-label="简历呈现模式">
      <button className={currentMode === "ats" ? "active" : ""} aria-pressed={currentMode === "ats"} onClick={() => choosePresentationMode("ats")}>
        <FileText size={16} /><span><strong>ATS 投递模式</strong><small>单栏、无照片、稳定文本顺序</small></span>
      </button>
      <button className={currentMode === "human_reading" ? "active" : ""} aria-pressed={currentMode === "human_reading"} onClick={() => choosePresentationMode("human_reading")}>
        <Eye size={16} /><span><strong>人工阅读模式</strong><small>仍保持文字可选择与事实边界</small></span>
      </button>
      <em>实际模式：{renderPlan?.presentationMode === "ats" ? "ATS" : renderPlan ? "人工阅读" : "等待计划"}</em>
    </nav>

    <section className="resume-template-library">
      <header><div><LayoutTemplate size={17} /><span><strong>模板库</strong><small>{registry.templates.length} 个原创模板 · 模板库第 {registry.registryVersion} 版</small></span></div><small>模板只控制版式，不改变候选人事实</small></header>
      <div>
        {registry.templates.map((template) => <button
          className={template.templateId === settings.templateId ? "selected" : ""}
          key={template.templateId}
          aria-pressed={template.templateId === settings.templateId}
          onClick={() => chooseTemplate(template)}
        >
          <span className="resume-template-thumbnail" style={{ "--thumbnail-theme": template.defaultThemeColor } as CSSProperties}>
            <i /><i /><i /><i />
          </span>
          <span><strong>{template.displayName}</strong><small>{template.description}</small></span>
          <span className="resume-template-tags"><em>{template.atsLevel === "strict" ? "严格 ATS" : "ATS 兼容"}</em><em>{template.columnCount} 栏</em><em>{template.supportsPhoto ? "可选照片" : "无照片"}</em></span>
          {template.templateId === settings.templateId && <Check size={17} />}
        </button>)}
      </div>
    </section>

    <div className="resume-studio-workbench">
      <aside className="resume-appearance-panel">
        <header><Palette size={17} /><span><strong>版式控制</strong><small>每次变化都重新请求服务端渲染计划</small></span></header>
        <label className="resume-font-control">
          <span><Type size={14} /> 正文字号 <b>{settings.fontSizePt.toFixed(1)} 磅</b></span>
          <input type="range" min={9} max={12} step={0.5} value={settings.fontSizePt} onChange={(event) => setSettings((current) => current ? { ...current, fontSizePt: Number(event.target.value) } : current)} />
          <small>服务端允许 9–12 磅</small>
        </label>
        <fieldset className="resume-density-control">
          <legend>内容密度</legend>
          {(["comfortable", "compact"] as const).map((density) => <button key={density} type="button" className={settings.density === density ? "active" : ""} aria-pressed={settings.density === density} onClick={() => setSettings((current) => current ? { ...current, density } : current)}>{density === "comfortable" ? "舒适" : "紧凑"}</button>)}
        </fieldset>
        <fieldset className="resume-theme-control">
          <legend>主题色</legend>
          {selectedTemplate.allowedThemeColors.map((color) => <button
            type="button"
            key={color}
            className={settings.themeColor === color ? "active" : ""}
            aria-label={`选择主题色 ${color}`}
            aria-pressed={settings.themeColor === color}
            style={{ backgroundColor: color }}
            onClick={() => setSettings((current) => current ? { ...current, themeColor: color } : current)}
          />)}
        </fieldset>
        <label className={`resume-photo-control ${selectedTemplate.supportsPhoto ? "" : "disabled"}`}>
          <input type="checkbox" disabled={!selectedTemplate.supportsPhoto} checked={settings.photoEnabled} onChange={(event) => setSettings((current) => current ? { ...current, photoEnabled: event.target.checked } : current)} />
          <span><ImageIcon size={14} /><strong>照片布局</strong><small>{selectedTemplate.supportsPhoto ? "保存版式后绑定到当前简历修订；ATS 模式禁止照片" : "所选模板不支持照片"}</small></span>
        </label>
        <section className="resume-section-controls">
          <header><Columns3 size={15} /><span><strong>模块显隐与顺序</strong><small>箭头操作支持键盘；保存时按章节顺序稳定重排内容块</small></span></header>
          {settings.sectionOrder.map((sectionKind, index) => {
            const count = blocksBySection.get(sectionKind)?.length ?? 0;
            const hidden = settings.hiddenSections.includes(sectionKind);
            const persistedHidden = count > 0 && !(blocksBySection.get(sectionKind) ?? []).some((block) => block.visible);
            return <div key={sectionKind}>
              <label><input type="checkbox" checked={!hidden} disabled={!count} onChange={() => toggleSection(sectionKind)} /><span><strong>{SECTION_LABELS[sectionKind] || sectionKind}</strong><small>{count ? `${count} 个内容块${persistedHidden && !hidden ? " · 保存后恢复显示" : ""}` : "当前无内容"}</small></span></label>
              <button aria-label={`上移${SECTION_LABELS[sectionKind] || sectionKind}`} disabled={index === 0} onClick={() => moveSection(index, -1)}><ArrowUp size={13} /></button>
              <button aria-label={`下移${SECTION_LABELS[sectionKind] || sectionKind}`} disabled={index === settings.sectionOrder.length - 1} onClick={() => moveSection(index, 1)}><ArrowDown size={13} /></button>
            </div>;
          })}
        </section>
      </aside>

      <main className="resume-plan-preview">
        <header>
          <div><strong>真实 A4 预览</strong><small>{selectedTemplate.page.widthMm} × {selectedTemplate.page.heightMm} 毫米 · 中文系统字体回退 · 文本可选择</small></div>
          <span>{planLoading ? <><RefreshCw className="spin" size={13} /> 正在刷新计划</> : renderPlan ? `渲染指纹 ${renderPlan.renderFingerprint.slice(0, 10)}` : "无计划"}</span>
        </header>
        {planError && <div className="resume-plan-error" role="alert"><CircleAlert size={17} /><p><strong>A4 渲染计划不可用</strong><small>{planError}。不会回退到前端拼接正文。</small></p><button onClick={() => setSettings((current) => current ? { ...current } : current)}><RefreshCw size={14} /> 重试</button></div>}
        {planLoading && !renderPlan && <div className="resume-plan-loading" role="status"><RefreshCw className="spin" size={21} /><strong>正在请求服务端渲染计划</strong><small>预览正文只会在校验成功后显示。</small></div>}
        {renderPlan && <CandidateResumeA4Preview plan={renderPlan} />}
      </main>

      <aside className="resume-approval-panel">
        <header><ShieldCheck size={17} /><span><strong>保存与本人批准</strong><small>使用内容哈希和事实指纹防止并发覆盖</small></span></header>
        {auditSummary && <p className="resume-audit-summary"><CheckCircle2 size={14} /> {auditSummary}</p>}
        <section className="resume-persistence-boundary">
          <strong>内容修订</strong>
          <p>模板选择、整个模块的显隐、章节顺序；不会扩充候选人事实。</p>
          <strong>版式修订</strong>
          <p>字号、密度、主题色和照片开关单独保存，并绑定精确服务端渲染指纹。</p>
        </section>
        <label className="resume-save-confirm">
          <input type="checkbox" checked={saveConfirmed} onChange={(event) => setSaveConfirmed(event.target.checked)} />
          <span>我确认保存操作只调整模板、显隐和章节顺序，不扩充、推断或改写候选人事实。</span>
        </label>
        <button className="secondary resume-save-button" disabled={effectiveBusy || !workspace.isHeadRevision || !persistableChanges || !saveConfirmed} onClick={() => void savePersistableAppearance()}><Save size={14} /> {operationBusy === "save" ? "正在保存…" : "保存模板、显隐与顺序"}</button>
        <section className="resume-approve-section">
          <label><span>内容批准确认短语</span><input value={approvalPhrase} placeholder={RESUME_APPROVAL_CONFIRMATION} onChange={(event) => setApprovalPhrase(event.target.value)} /></label>
          {persistableChanges && <p><AlertTriangle size={14} /> 先保存模板、显隐与顺序，再批准内容修订。</p>}
          <button className="primary" disabled={effectiveBusy || !workspace.isHeadRevision || workspace.revision.status === "approved" || approvalPhrase.trim() !== RESUME_APPROVAL_CONFIRMATION || persistableChanges} onClick={() => void approveRevision()}><ShieldCheck size={14} /> {operationBusy === "approve" ? "正在批准…" : "批准事实内容"}</button>
        </section>
        <section className="resume-approve-section resume-presentation-approval">
          <strong>版式状态：{persistedPresentation ? `${persistedPresentation.status} · r${persistedPresentation.revision}` : "尚未保存"}</strong>
          <small>{presentationMatchesCurrentSettings
            ? `已绑定 render ${persistedPresentation?.renderFingerprint.slice(0, 12)}`
            : "当前预览尚未绑定到已保存版式"}</small>
          {presentationError && <p role="alert"><CircleAlert size={14} /> {presentationError}</p>}
          <button
            className="secondary"
            disabled={effectiveBusy || presentationLoading || workspace.revision.status !== "approved" || persistableChanges || !planMatchesCurrentSettings || !presentationDirty}
            onClick={() => void savePresentation()}
          ><Save size={14} /> {operationBusy === "presentation-save" ? "正在保存版式…" : persistedPresentation ? "保存版式新修订" : "保存当前版式"}</button>
          <label><span>版式批准确认短语</span><input value={presentationApprovalPhrase} placeholder={RESUME_PRESENTATION_APPROVAL_CONFIRMATION} onChange={(event) => setPresentationApprovalPhrase(event.target.value)} /></label>
          <button
            className="primary"
            disabled={effectiveBusy || persistedPresentation?.status !== "draft" || !presentationMatchesCurrentSettings || presentationApprovalPhrase.trim() !== RESUME_PRESENTATION_APPROVAL_CONFIRMATION}
            onClick={() => void approvePresentation()}
          ><ShieldCheck size={14} /> {operationBusy === "presentation-approve" ? "正在批准版式…" : "批准当前版式"}</button>
        </section>
        <section className="resume-approve-section resume-formal-export-confirmation">
          <label><span>正式导出确认短语</span><input value={formalExportPhrase} placeholder={RESUME_FORMAL_EXPORT_CONFIRMATION} onChange={(event) => setFormalExportPhrase(event.target.value)} /></label>
          <p><LockKeyhole size={14} /> 只在项目本地生成绑定当前批准内容与版式的 DOCX/PDF；不会投递或发送消息。</p>
          <button className="primary" disabled={effectiveBusy || !planFormalAllowed || formalExportPhrase.trim() !== RESUME_FORMAL_EXPORT_CONFIRMATION} onClick={() => void exportFormal()}><FileCheck2 size={14} /> {operationBusy === "export" ? "正在导出…" : "生成正式 DOCX / PDF"}</button>
          {formalExportResult && <div className="resume-export-artifacts" role="status">
            <strong>正式产物已生成</strong>
            {(Object.entries(formalExportResult.files) as Array<["docx" | "pdf", CandidateResumeFormalExport["files"]["docx"]]>).map(([format, file]) => (
              file.downloadUrl
                ? <a key={format} href={file.downloadUrl} download>{format.toUpperCase()} · {(file.bytes / 1024).toFixed(1)} KB</a>
                : <span key={format}>{format.toUpperCase()} · artifact {file.artifactId.slice(-12)}</span>
            ))}
          </div>}
        </section>
        <button className="resume-reset-appearance" disabled={effectiveBusy} onClick={() => {
          setSettings(initialSettings(registry, workspace, presentationWorkspace));
          setVisibilityTouched([]);
          setSaveConfirmed(false);
        }}><RefreshCw size={13} /> 重置为持久外观</button>
        <small className="resume-approval-note">内容和版式分别保存、分别批准；正式产物记录不可变哈希、块顺序和事实引用。任何 stale 绑定都由服务端拒绝。</small>
      </aside>
    </div>

    <ResumeAiProposalPanel
      workspace={proposalWorkspace}
      error={proposalError}
      busy={proposalBusy}
      focus={proposalFocus}
      prepared={proposalPrepared}
      applyConfirmation={proposalApplyConfirmation}
      onFocus={setProposalFocus}
      onGenerate={() => void generateProposal()}
      onRefresh={() => void refreshProposal()}
      onDecision={(block, decision) => void decideProposalBlock(block, decision)}
      onPrepare={() => void prepareProposal()}
      onApplyConfirmation={setProposalApplyConfirmation}
      onApply={() => void applyProposal()}
    />

    {diffOpen && <ResumeDiffDialog
      currentRevisionId={workspace.revision.revisionId}
      history={workspace.history}
      initialFromRevisionId={diffFromRevisionId}
      loading={diffLoading}
      error={diffError}
      diff={diff}
      onFromRevision={(value) => void loadDiff(value)}
      onClose={() => setDiffOpen(false)}
    />}
  </section>;
}
