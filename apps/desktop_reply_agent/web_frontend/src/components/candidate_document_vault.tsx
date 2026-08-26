import {
  ArchiveRestore,
  Bot,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  CircleAlert,
  Clock3,
  Database,
  Eye,
  FileSearch,
  FileScan,
  FileText,
  Images,
  LockKeyhole,
  RefreshCw,
  RotateCcw,
  ShieldAlert,
  SlidersHorizontal,
  Sparkles,
  Trash2,
  UnlockKeyhole,
  X,
} from "lucide-react";
import {
  type ReactNode,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";

import {
  analyzeCandidateDocument,
  cancelCandidateDocumentPurge,
  executeCandidateDocumentPurge,
  loadCandidateDocumentLifecycleWorkspace,
  loadCandidateDocumentMultimodalWorkspace,
  loadCandidateDocumentPurgeReport,
  previewCandidateDocumentPurge,
  removeCandidateDocument,
  restoreCandidateDocument,
  setCandidateDocumentAccess,
  updateCandidateDocumentRetentionPolicy,
} from "../api";
import type {
  CandidateDocumentLifecycleItem,
  CandidateDocumentLifecycleWorkspace,
  CandidateDocumentMultimodalSummary,
  CandidateDocumentMultimodalWorkspace,
  CandidateDocumentPurgeImpactReport,
} from "../api";
import type { CandidateDocument, WorkspaceSnapshot } from "../types";
import { CandidateMultimodalReviewDrawer } from "./candidate_multimodal_review_drawer";

const VAULT_EXPANDED_STORAGE_KEY = "candidate_document_vault_expanded_v1";

type ArtifactAction = "delete" | "invalidated" | "regenerate";
type FactAction = "deactivate" | "cancel" | "not_applicable";

interface CandidateDocumentVaultProps {
  snapshot: WorkspaceSnapshot;
  live: boolean;
  busy: boolean;
  children: ReactNode;
  onSnapshot: (snapshot: WorkspaceSnapshot) => void;
  onBusyChange: (label: string) => void;
  notify: (
    message: string,
    tone?: "success" | "error" | "info",
  ) => void;
}

function fileSizeLabel(bytes: number) {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) {
    return `${Math.max(0.1, bytes / 1024).toFixed(1)} KB`;
  }
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

function localDate(value: unknown) {
  if (typeof value !== "string" || !value.trim()) return "未提供";
  const parsed = new Date(value);
  return Number.isNaN(parsed.valueOf())
    ? value
    : parsed.toLocaleString("zh-CN", { hour12: false });
}

function readableKind(value: unknown) {
  const labels: Record<string, string> = {
    source_document_record: "系统内文档记录",
    managed_original_file: "保险箱内原文件",
    system_saved_resume_exports: "系统保存的简历/导出副本",
    parsed_segments: "解析/OCR/视觉片段",
    analysis_runs: "分析结果",
    analysis_cache: "分析指纹缓存",
    multimodal_runs: "多模态处理记录",
    structured_segments: "结构化片段",
    ocr_results: "OCR 结果",
    visual_drafts: "视觉识别草稿",
    image_authorizations: "图片分析授权",
    multimodal_audit: "多模态审计记录",
    index_entries: "检索索引",
    document_cache: "文档缓存",
    removed_document_recovery_window: "移出后的恢复窗口",
    backup_snapshots: "数据库备份",
    minimal_audit_hash: "最小审计哈希",
    impact_report: "本次删除影响报告",
    user_downloaded_copies: "已下载到你的设备的文件",
    source_file_outside_managed_vault: "保险箱外的用户原文件",
    dependent_artifact_choices: "关联简历/导出物",
    confirmed_fact_choice: "已确认事实",
    resume_revision: "系统保存的简历修订",
    codex_artifact: "智能助手派生产物",
    application_draft: "系统保存的投递草稿",
  };
  const normalized = String(value ?? "");
  return labels[normalized] || normalized || "未命名对象";
}

function extractionLabel(status: string) {
  const labels: Record<string, string> = {
    extracted: "提取完成",
    ocr_required: "等待 OCR",
    pending: "等待提取",
    failed: "提取失败",
  };
  return labels[status] || status || "未开始提取";
}

function analysisLabel(status: string) {
  const labels: Record<string, string> = {
    not_started: "待分析",
    processing: "分析中",
    completed: "分析完成",
    succeeded: "分析完成",
    failed: "分析失败",
  };
  return labels[status] || status || "待分析";
}

function locatorLabel(locator: Record<string, unknown>) {
  const preferred = [
    "page",
    "page_start",
    "page_end",
    "sheet",
    "section",
    "line_start",
    "line_end",
    "paragraph",
    "block",
  ];
  const entries = Object.entries(locator).sort(
    ([left], [right]) => preferred.indexOf(left) - preferred.indexOf(right),
  );
  if (!entries.length) return "文档片段";
  return entries
    .map(([key, value]) => `${key}: ${String(value)}`)
    .join(" · ");
}

function demoWorkspace(documents: CandidateDocument[]): CandidateDocumentLifecycleWorkspace {
  const now = new Date().toISOString();
  const items: CandidateDocumentLifecycleItem[] = documents.map((document) => ({
    document,
    lifecycle: {
      contractVersion: "source_document_lifecycle_v1",
      documentId: document.document_id,
      status: "active",
      version: 1,
      displayName: document.display_name,
      contentFingerprint: document.content_fingerprint || "",
      fileSha256: document.file_sha256 || "",
      codexAccessAllowed: document.codex_access_granted,
      removedAt: "",
      restoredAt: "",
      purgeScheduledAt: "",
      purgedAt: "",
      lastImpactReportId: "",
      createdAt: document.created_at || now,
      updatedAt: document.updated_at || now,
    },
    analysisProjection: {
      documentId: document.document_id,
      lifecycleStatus: "active",
      contentAvailable: true,
      extraction: {
        status: document.extraction_status,
        characters: document.extracted_characters,
        segmentCount: document.segment_count,
      },
      authorization: {
        codexAccessGranted: document.codex_access_granted,
      },
      analysis: {
        status: "not_started",
        analysisRunId: "",
        usedSegments: [],
        returnedCharacters: 0,
        estimatedTokens: 0,
        tokenCountIsEstimated: true,
        cacheHit: false,
        estimatedTokensSaved: 0,
      },
      review: {
        draftFactCount: 0,
        confirmedFactCount: 0,
        confirmationRequired: false,
        draftGenerationStatus: "no_pending_drafts",
        userConfirmationStatus: "not_applicable",
      },
      externalCallsPerformed: false,
    },
  }));
  const pendingOcrCount = documents.filter(
    (document) => document.extraction_status === "ocr_required",
  ).length;
  return {
    contractVersion: "candidate_document_vault_v1",
    summary: {
      documentCount: items.length,
      activeCount: items.length,
      removedCount: 0,
      pendingPurgeCount: 0,
      pendingOcrCount,
      pendingAnalysisCount: items.length - pendingOcrCount,
      pendingConfirmationCount: 0,
    },
    retentionPolicy: {
      contractVersion: "source_document_lifecycle_v1",
      policyId: "default",
      version: 1,
      removedDocumentRetentionDays: 30,
      backupRetentionDays: 30,
      minimalAuditRetentionDays: 180,
      impactReportTtlDays: 7,
      actor: "system",
      createdAt: now,
      tokenAccountingIsEstimated: true,
      retentionIsFinite: true,
    },
    analysisAvailable: false,
    documents: items,
    externalCallsPerformed: false,
  };
}

function demoMultimodalWorkspace(): CandidateDocumentMultimodalWorkspace {
  return {
    contractVersion: "candidate_document_multimodal_web_v1",
    summary: {
      documentCount: 0,
      pendingOcrCount: 0,
      pendingVisualCount: 0,
      lowConfidenceCount: 0,
      externalVisualAuthorizationCount: 0,
    },
    capabilities: {
      supportedExtensions: {
        p0: ["png", "jpg", "jpeg", "webp", "bmp", "tif", "tiff", "pdf", "docx"],
        p1: ["csv", "xlsx", "pptx", "html", "htm", "rtf", "odt"],
        conditional: ["doc"],
      },
      blockedExtensions: ["zip", "rar", "7z", "docm", "xlsm", "pptm", "exe"],
      legacyDocRequiresSafeLocalConverter: true,
      legacyDocConverterAvailable: false,
      maxBytes: 20 * 1024 * 1024,
      maxPixels: 80_000_000,
      maxPages: 500,
      docxEmbeddedImageOcrOptIn: true,
      externalVisualDefaultEnabled: false,
      externalVisualAuthorizationRequired: true,
      externalVisualAnalyzers: [],
    },
    documents: [],
    safety: {
      macrosExecuted: false,
      formulaScriptsExecuted: false,
      archiveExtractionAllowed: false,
      externalVisualDefaultEnabled: false,
      unconfirmedResumeUseAllowed: false,
      unconfirmedRecruiterChatUseAllowed: false,
    },
    externalCallsPerformed: false,
  };
}

function SummaryChips({
  workspace,
  multimodalWorkspace,
}: {
  workspace: CandidateDocumentLifecycleWorkspace;
  multimodalWorkspace: CandidateDocumentMultimodalWorkspace | null;
}) {
  const { summary } = workspace;
  const pendingOcr = multimodalWorkspace
    ? multimodalWorkspace.summary.pendingOcrCount
    : summary.pendingOcrCount;
  const pendingVisual = multimodalWorkspace?.summary.pendingVisualCount ?? 0;
  const pendingConfirmation = summary.pendingConfirmationCount
    + pendingOcr
    + pendingVisual;
  return <div className="vault-summary-chips" aria-label="资料保险箱摘要">
    <span><FileText size={14} /><b>{summary.documentCount}</b> 份文档</span>
    <span className={pendingOcr ? "attention" : ""}>
      <FileSearch size={14} /><b>{pendingOcr}</b> 待 OCR
    </span>
    <span className={summary.pendingAnalysisCount ? "attention" : ""}>
      <Bot size={14} /><b>{summary.pendingAnalysisCount}</b> 待分析
    </span>
    <span className={pendingConfirmation ? "attention" : ""}>
      <Clock3 size={14} /><b>{pendingConfirmation}</b> 待确认
    </span>
    {pendingVisual > 0 && <span className="attention visual"><Images size={14} /><b>{pendingVisual}</b> 视觉草稿</span>}
    {(multimodalWorkspace?.summary.lowConfidenceCount ?? 0) > 0 && <span className="danger"><CircleAlert size={14} /><b>{multimodalWorkspace?.summary.lowConfidenceCount}</b> 低置信</span>}
  </div>;
}

function MultimodalCapabilityPanel({
  workspace,
  loading,
  error,
  onRetry,
}: {
  workspace: CandidateDocumentMultimodalWorkspace | null;
  loading: boolean;
  error: string;
  onRetry: () => void;
}) {
  if (loading && !workspace) {
    return <div className="vault-multimodal-loading" role="status">
      <RefreshCw className="spin" size={18} />
      正在读取多模态格式、OCR 与视觉安全能力…
    </div>;
  }

  if (error) {
    return <div className="vault-multimodal-error" role="alert">
      <CircleAlert size={18} />
      <div>
        <strong>多模态资料状态暂时不可用</strong>
        <small>{error}。当前页面不会用演示数据冒充真实 OCR 或视觉结果。</small>
      </div>
      <button disabled={loading} onClick={onRetry}>
        <RefreshCw size={14} /> 重试
      </button>
    </div>;
  }

  if (!workspace) return null;
  const { capabilities, safety } = workspace;
  return <section className="vault-multimodal-capabilities" aria-label="多模态资料导入能力与安全边界">
    <header>
      <div className="vault-multimodal-capability-icon"><FileScan size={19} /></div>
      <div>
        <strong>图片、扫描件与办公文档安全导入</strong>
        <small>先结构化、OCR、定位并进入待核对区；不会在导入时运行外部视觉分析。</small>
      </div>
      {loading && <span role="status"><RefreshCw className="spin" size={13} /> 正在同步</span>}
    </header>
    <div className="vault-multimodal-capability-grid">
      <section>
        <span>P0 · OCR / 图片</span>
        <strong>{capabilities.supportedExtensions.p0.map((item) => item.toUpperCase()).join(" · ")}</strong>
        <small>支持扫描 PDF、旋转校正与真实 MIME 校验；DOCX 内嵌图片 OCR 由本人按需开启。</small>
      </section>
      <section>
        <span>P1 · 安全结构提取</span>
        <strong>{capabilities.supportedExtensions.p1.map((item) => item.toUpperCase()).join(" · ")}</strong>
        <small>保留工作表、幻灯片和区域定位；{capabilities.supportedExtensions.conditional.map((item) => `.${item}`).join("、")} 仅在配置安全本地转换器后处理{capabilities.legacyDocConverterAvailable ? "（当前可用）" : "（当前不可用时会拒绝）"}。</small>
      </section>
      <section className="safety">
        <span>资源与执行边界</span>
        <strong>≤ {fileSizeLabel(capabilities.maxBytes)} · ≤ {capabilities.maxPages} 页 · ≤ {capabilities.maxPixels.toLocaleString("zh-CN")} 像素</strong>
        <small>拒绝损坏文件、路径穿越与解压炸弹；不执行宏、公式脚本或嵌入程序，不解压归档包。已阻止：{capabilities.blockedExtensions.map((item) => `.${item}`).join("、")}。</small>
      </section>
    </div>
    <footer>
      <span><Eye size={14} /> 外部视觉默认关闭，必须由本人对指定文档、有限期限和具体区域授权</span>
      <span><LockKeyhole size={14} /> 未确认 OCR / 视觉结果不得进入简历或 HR 回复草稿</span>
      {(!safety.macrosExecuted && !safety.formulaScriptsExecuted && !safety.archiveExtractionAllowed)
        && <span><ShieldAlert size={14} /> 宏、公式脚本、归档解包均未执行</span>}
    </footer>
  </section>;
}

function DocumentCard({
  item,
  analysisAvailable,
  busy,
  onAccess,
  onAnalyze,
  onRemove,
  onRestore,
  onPurge,
  multimodalSummary,
  onOpenMultimodalReview,
}: {
  item: CandidateDocumentLifecycleItem;
  analysisAvailable: boolean;
  busy: boolean;
  onAccess: (item: CandidateDocumentLifecycleItem) => void;
  onAnalyze: (item: CandidateDocumentLifecycleItem) => void;
  onRemove: (item: CandidateDocumentLifecycleItem) => void;
  onRestore: (item: CandidateDocumentLifecycleItem) => void;
  onPurge: (item: CandidateDocumentLifecycleItem) => void;
  multimodalSummary?: CandidateDocumentMultimodalSummary;
  onOpenMultimodalReview?: (
    item: CandidateDocumentLifecycleItem,
    summary: CandidateDocumentMultimodalSummary,
  ) => void;
}) {
  const { document, lifecycle, analysisProjection } = item;
  const extraction = analysisProjection.extraction;
  const analysis = analysisProjection.analysis;
  const review = analysisProjection.review;
  const active = lifecycle.status === "active";
  const pendingPurge = lifecycle.status === "purge_pending";
  const mayAnalyze = active
    && document.codex_access_granted
    && document.extraction_status !== "ocr_required"
    && document.segment_count > 0
    && analysisAvailable;

  return <section className={`document-card lifecycle-${lifecycle.status}`}>
    <div className="document-icon"><FileText size={22} /></div>
    <div className="document-copy">
      <div className="document-name-line">
        <strong>{document.display_name}</strong>
        {!active && <span className={`vault-state state-${lifecycle.status}`}>
          {pendingPurge ? "等待删除确认" : "已移出"}
        </span>}
      </div>
      <small>
        {document.file_suffix.toUpperCase()} · {fileSizeLabel(document.byte_size)} · {document.segment_count} 个受限片段
      </small>
      <div className="document-stage-row" aria-label="资料处理状态">
        <span className={document.extraction_status === "ocr_required" ? "waiting" : "complete"}>
          {extractionLabel(extraction?.status || document.extraction_status)}
        </span>
        <span className={document.codex_access_granted && active ? "complete" : "waiting"}>
          {document.codex_access_granted && active ? "已授权" : "未授权"}
        </span>
        <span className={analysis?.status === "completed" || analysis?.status === "succeeded" ? "complete" : "waiting"}>
          {analysisLabel(analysis?.status || "not_started")}
        </span>
        <span className={review?.draftFactCount ? "waiting" : "complete"}>
          {review?.draftFactCount ? `${review.draftFactCount} 条草稿` : "无待核草稿"}
        </span>
        <span className={review?.confirmationRequired ? "waiting" : "complete"}>
          {review?.confirmationRequired ? "等待本人确认" : "确认状态清晰"}
        </span>
        {multimodalSummary && (
          multimodalSummary.pendingOcrCount + multimodalSummary.pendingVisualCount > 0
        ) && <span className={multimodalSummary.lowConfidenceCount ? "danger" : "waiting"}>
          {multimodalSummary.pendingOcrCount} OCR · {multimodalSummary.pendingVisualCount} 视觉待核
        </span>}
      </div>
      {multimodalSummary && multimodalSummary.lowConfidenceCount > 0 && <div className="document-low-confidence-alert">
        <CircleAlert size={14} /> {multimodalSummary.lowConfidenceCount} 条低置信结果必须重点核对
      </div>}
      {document.warnings?.length > 0 && <em>{document.warnings[0]}</em>}

      {analysis && <details className="document-analysis-details">
        <summary>
          分析用量与实际片段
          <small>
            {analysis.returnedCharacters} 字符 · 约 {analysis.estimatedTokens} Token
          </small>
        </summary>
        <div className="analysis-usage-grid">
          <span><b>{analysis.returnedCharacters}</b><small>返回字符</small></span>
          <span><b>约 {analysis.estimatedTokens}</b><small>估算 Token</small></span>
          <span><b>{analysis.cacheHit ? "已命中" : "未命中"}</b><small>指纹缓存</small></span>
          <span><b>约 {analysis.estimatedTokensSaved}</b><small>节省 Token</small></span>
        </div>
        <p className="token-estimate-note">
          Token 均为估算值。系统默认只发送检索到的相关片段，不会把整份文档直接交给模型。
        </p>
        {analysis.usedSegments.length > 0
          ? <ol className="analysis-segment-list">
            {analysis.usedSegments.map((segment) => <li key={segment.segmentId}>
              <strong>片段 {segment.ordinal}</strong>
              <small>{locatorLabel(segment.locator)}</small>
              <span>{segment.characterCount} 字符 · 约 {segment.estimatedTokens} Token</span>
            </li>)}
          </ol>
          : <div className="analysis-empty-state">
            <FileSearch size={18} /> 尚无模型实际使用的片段；完成分析后会显示页码/段落定位。
          </div>}
      </details>}
    </div>
    <div className="document-access lifecycle-actions">
      {active && <>
        <span className={document.codex_access_granted ? "granted" : "locked"}>
          {document.codex_access_granted
            ? <UnlockKeyhole size={13} />
            : <LockKeyhole size={13} />}
          {document.codex_access_granted ? "已授权受限读取" : "默认未授权"}
        </span>
        <button disabled={busy} onClick={() => onAccess(item)}>
          {document.codex_access_granted ? "撤销授权" : "授权给智能助手"}
        </button>
        <button
          className="vault-analysis-button"
          disabled={busy || !mayAnalyze}
          title={
            !analysisAvailable
              ? "当前 Web 进程尚未配置分析模型"
              : !document.codex_access_granted
                ? "请先授权智能助手读取相关片段"
                : document.extraction_status === "ocr_required"
                  ? "请先完成 OCR"
                  : "分析资料并生成待本人核对的事实草稿"
          }
          onClick={() => onAnalyze(item)}
        >
          <Sparkles size={14} /> {analysis?.status === "completed" ? "再次分析" : "分析资料"}
        </button>
        {multimodalSummary && (
          multimodalSummary.pendingOcrCount + multimodalSummary.pendingVisualCount > 0
        ) && <button
          className="vault-multimodal-review-button"
          disabled={busy}
          onClick={() => onOpenMultimodalReview?.(item, multimodalSummary)}
        >
          <FileScan size={14} /> 核对 OCR / 视觉
        </button>}
        <button className="vault-remove-button" disabled={busy} onClick={() => onRemove(item)}>
          <ArchiveRestore size={14} /> 移出保险箱
        </button>
      </>}
      {!active && <>
        {!pendingPurge && <button className="vault-restore-button" disabled={busy} onClick={() => onRestore(item)}>
          <RotateCcw size={14} /> 恢复
        </button>}
        <button className="danger-text" disabled={busy} onClick={() => onPurge(item)}>
          <Trash2 size={14} /> {pendingPurge ? "继续删除确认" : "彻底删除"}
        </button>
      </>}
    </div>
  </section>;
}

function PurgeImpactDialog({
  report,
  busy,
  factAction,
  artifactActions,
  onFactAction,
  onArtifactAction,
  onCancel,
  onExecute,
}: {
  report: CandidateDocumentPurgeImpactReport;
  busy: boolean;
  factAction: FactAction;
  artifactActions: Record<string, ArtifactAction>;
  onFactAction: (value: FactAction) => void;
  onArtifactAction: (key: string, value: ArtifactAction) => void;
  onCancel: () => void;
  onExecute: () => void;
}) {
  const titleRef = useRef<HTMLHeadingElement>(null);
  useEffect(() => {
    titleRef.current?.focus();
  }, [report.reportId]);
  useEffect(() => {
    const handleKey = (event: KeyboardEvent) => {
      if (event.key === "Escape" && !busy) {
        event.preventDefault();
        onCancel();
      }
    };
    window.addEventListener("keydown", handleKey);
    return () => window.removeEventListener("keydown", handleKey);
  }, [busy, onCancel]);

  const confirmedFactsExist = report.confirmedFacts.length > 0;
  const executeLabel = confirmedFactsExist && factAction === "cancel"
    ? "保留事实并取消删除"
    : "确认彻底删除";
  return <div className="vault-dialog-backdrop">
    <section
      className="vault-purge-dialog"
      role="dialog"
      aria-modal="true"
      aria-labelledby="vault-purge-title"
    >
      <header>
        <div>
          <span><ShieldAlert size={18} /> PERMANENT PURGE IMPACT</span>
          <h2 id="vault-purge-title" ref={titleRef} tabIndex={-1}>彻底删除前，请核对影响范围</h2>
          <p>报告有效至 {localDate(report.expiresAt)}。删除会原子处理系统可控内容，不会静默破坏事实链。</p>
        </div>
        <button className="icon-button" aria-label="取消永久删除" disabled={busy} onClick={onCancel}><X size={19} /></button>
      </header>

      <div className="purge-impact-columns">
        <section>
          <h3><Trash2 size={16} /> 系统立即清除</h3>
          {report.clearedBySystem.map((item, index) => <p key={`${String(item.kind)}-${index}`}>
            <strong>{readableKind(item.kind)}</strong>
            <small>
              {typeof item.count === "number" ? `${item.count} 项` : ""}
              {typeof item.characters === "number" ? ` · ${item.characters} 字符` : ""}
              {typeof item.estimatedTokens === "number" ? ` · 约 ${item.estimatedTokens} Token` : ""}
            </small>
          </p>)}
        </section>
        <section>
          <h3><Clock3 size={16} /> 有限期保留</h3>
          {report.retainedUntil.map((item, index) => <p key={`${String(item.kind)}-${index}`}>
            <strong>{readableKind(item.kind)}</strong>
            <small>
              保留 {String(item.retentionDays ?? "-")} 天 · 预计清除 {localDate(item.estimatedPurgeAt || item.estimatedPurgeEligibleAt)}
            </small>
          </p>)}
        </section>
        <section>
          <h3><CircleAlert size={16} /> 需要你处理</h3>
          {report.userActionRequired.map((item, index) => <p key={`${String(item.kind)}-${index}`}>
            <strong>{readableKind(item.kind)}</strong>
            <small>{String(item.instruction || "需要明确选择后才能继续")}</small>
          </p>)}
        </section>
      </div>

      <section className="purge-dependency-summary">
        <span><b>{report.draftEvidence.length}</b> 条证据草稿（将删除）</span>
        <span><b>{report.confirmedFacts.length}</b> 条已确认事实</span>
        <span><b>{report.dependentArtifacts.length}</b> 个关联简历/导出物</span>
        <span><b>{report.analysisSelection.length}</b> 个解析/视觉片段</span>
      </section>

      {confirmedFactsExist && <fieldset className="purge-fact-choice">
        <legend>已确认事实如何处理（必须明确选择）</legend>
        <label>
          <input
            type="radio"
            name="confirmed-fact-action"
            checked={factAction === "cancel"}
            onChange={() => onFactAction("cancel")}
          />
          <span><strong>保留事实并取消删除</strong><small>文档保持“已移出”，不会破坏已确认事实链。</small></span>
        </label>
        <label>
          <input
            type="radio"
            name="confirmed-fact-action"
            checked={factAction === "deactivate"}
            onChange={() => onFactAction("deactivate")}
          />
          <span><strong>停用关联事实并继续删除</strong><small>事实不再用于简历、沟通或判断；保留最小审计哈希至有限日期。</small></span>
        </label>
      </fieldset>}

      {report.dependentArtifacts.length > 0 && <section className="purge-artifact-choices">
        <h3>关联简历与导出物处理</h3>
        {report.dependentArtifacts.map((artifact) => <label key={artifact.actionKey}>
          <span><strong>{readableKind(artifact.artifactType)}</strong><small>{artifact.artifactId}</small></span>
          <select
            value={artifactActions[artifact.actionKey] || "invalidated"}
            onChange={(event) => onArtifactAction(artifact.actionKey, event.target.value as ArtifactAction)}
          >
            {artifact.allowedActions.includes("invalidated") && <option value="invalidated">失效并清除私密正文</option>}
            {artifact.allowedActions.includes("regenerate") && <option value="regenerate">标记重新生成</option>}
            {artifact.allowedActions.includes("delete") && <option value="delete">删除系统副本</option>}
          </select>
        </label>)}
      </section>}

      <div className="purge-download-warning">
        <CircleAlert size={17} />
        <p><strong>系统无法删除你已经下载或复制到其他位置的文件。</strong>完成后请自行检查下载目录、邮件附件、网盘与外部备份。</p>
      </div>
      <footer>
        <button disabled={busy} onClick={onCancel}>取消删除并返回</button>
        <button className="danger" disabled={busy} onClick={onExecute}>
          <Trash2 size={15} /> {busy ? "正在处理…" : executeLabel}
        </button>
      </footer>
    </section>
  </div>;
}

export function CandidateDocumentVault({
  snapshot,
  live,
  busy: parentBusy,
  children,
  onSnapshot,
  onBusyChange,
  notify,
}: CandidateDocumentVaultProps) {
  const [expanded, setExpanded] = useState(() => {
    try {
      return window.localStorage.getItem(VAULT_EXPANDED_STORAGE_KEY) !== "false";
    } catch {
      return true;
    }
  });
  const [workspace, setWorkspace] = useState<CandidateDocumentLifecycleWorkspace | null>(
    () => live ? null : demoWorkspace(snapshot.candidateDocuments ?? []),
  );
  const [multimodalWorkspace, setMultimodalWorkspace] = useState<CandidateDocumentMultimodalWorkspace | null>(
    () => live ? null : demoMultimodalWorkspace(),
  );
  const [loadError, setLoadError] = useState("");
  const [loading, setLoading] = useState(live);
  const [multimodalLoadError, setMultimodalLoadError] = useState("");
  const [multimodalLoading, setMultimodalLoading] = useState(live);
  const [actionBusy, setActionBusy] = useState("");
  const [report, setReport] = useState<CandidateDocumentPurgeImpactReport | null>(null);
  const [factAction, setFactAction] = useState<FactAction>("not_applicable");
  const [artifactActions, setArtifactActions] = useState<Record<string, ArtifactAction>>({});
  const [policyEditing, setPolicyEditing] = useState(false);
  const [policyDraft, setPolicyDraft] = useState({
    removedDocumentRetentionDays: 30,
    backupRetentionDays: 30,
    minimalAuditRetentionDays: 180,
    impactReportTtlDays: 7,
  });
  const [selectedMultimodalReview, setSelectedMultimodalReview] = useState<{
    document: CandidateDocument;
    summary: CandidateDocumentMultimodalSummary;
  } | null>(null);
  const activeRequest = useRef(0);

  const snapshotFingerprint = useMemo(
    () => (snapshot.candidateDocuments ?? [])
      .map((document) => `${document.document_id}:${document.updated_at}`)
      .sort()
      .join("|"),
    [snapshot.candidateDocuments],
  );

  const refresh = useCallback(async () => {
    if (!live) {
      setWorkspace(demoWorkspace(snapshot.candidateDocuments ?? []));
      setLoadError("");
      setLoading(false);
      return;
    }
    const requestId = activeRequest.current + 1;
    activeRequest.current = requestId;
    setLoading(true);
    try {
      const next = await loadCandidateDocumentLifecycleWorkspace();
      if (activeRequest.current !== requestId) return;
      setWorkspace(next);
      setLoadError("");
    } catch (value) {
      if (activeRequest.current !== requestId) return;
      setLoadError(value instanceof Error ? value.message : "资料生命周期加载失败");
    } finally {
      if (activeRequest.current === requestId) setLoading(false);
    }
  }, [live, snapshotFingerprint]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  const refreshMultimodal = useCallback(async () => {
    if (!live) {
      setMultimodalWorkspace(demoMultimodalWorkspace());
      setMultimodalLoadError("");
      setMultimodalLoading(false);
      return;
    }
    setMultimodalLoading(true);
    try {
      const next = await loadCandidateDocumentMultimodalWorkspace();
      setMultimodalWorkspace(next);
      setMultimodalLoadError("");
    } catch (value) {
      setMultimodalLoadError(
        value instanceof Error ? value.message : "多模态资料状态加载失败",
      );
    } finally {
      setMultimodalLoading(false);
    }
  }, [live, snapshotFingerprint]);

  useEffect(() => {
    void refreshMultimodal();
  }, [refreshMultimodal]);

  const toggleExpanded = () => {
    const next = !expanded;
    setExpanded(next);
    try {
      window.localStorage.setItem(VAULT_EXPANDED_STORAGE_KEY, String(next));
    } catch {
      // A disabled device-local store must not block the vault itself.
    }
  };

  const beginAction = (label: string) => {
    setActionBusy(label);
    onBusyChange(label);
  };
  const endAction = () => {
    setActionBusy("");
    onBusyChange("");
  };
  const applyMutation = (result: {
    workspace: WorkspaceSnapshot;
    documentWorkspace: CandidateDocumentLifecycleWorkspace;
  }) => {
    onSnapshot(result.workspace);
    setWorkspace(result.documentWorkspace);
    setLoadError("");
  };

  const runMutation = async (
    label: string,
    operation: () => Promise<{
      workspace: WorkspaceSnapshot;
      documentWorkspace: CandidateDocumentLifecycleWorkspace;
    }>,
    success: string,
  ) => {
    if (!live) {
      notify(`演示模式只展示“${label}”入口，不会写入资料或调用模型。`, "info");
      return;
    }
    if (actionBusy || parentBusy) return;
    beginAction(label);
    try {
      const result = await operation();
      applyMutation(result);
      notify(success, "success");
    } catch (value) {
      notify(value instanceof Error ? value.message : `${label}失败`, "error");
      await refresh();
    } finally {
      endAction();
    }
  };

  const openReport = (nextReport: CandidateDocumentPurgeImpactReport) => {
    setReport(nextReport);
    setFactAction(nextReport.confirmedFacts.length ? "cancel" : "not_applicable");
    setArtifactActions(Object.fromEntries(
      nextReport.dependentArtifacts.map((artifact) => [
        artifact.actionKey,
        artifact.allowedActions.includes("invalidated")
          ? "invalidated"
          : artifact.allowedActions[0],
      ]),
    ));
  };

  const requestPurge = async (item: CandidateDocumentLifecycleItem) => {
    if (!live) {
      notify("演示模式不会生成真实删除影响报告。", "info");
      return;
    }
    if (actionBusy || parentBusy) return;
    beginAction("生成删除影响报告");
    try {
      if (
        item.lifecycle.status === "purge_pending"
        && item.lifecycle.lastImpactReportId
      ) {
        openReport(await loadCandidateDocumentPurgeReport(item.lifecycle.lastImpactReportId));
      } else {
        const result = await previewCandidateDocumentPurge(
          item.document.document_id,
          item.lifecycle.version,
        );
        applyMutation(result);
        openReport(result.data);
      }
    } catch (value) {
      notify(value instanceof Error ? value.message : "删除影响报告生成失败", "error");
      await refresh();
    } finally {
      endAction();
    }
  };

  const cancelReport = useCallback(async () => {
    if (!report || actionBusy) return;
    if (!live || report.status !== "preview") {
      setReport(null);
      return;
    }
    beginAction("取消永久删除");
    try {
      const result = await cancelCandidateDocumentPurge(
        report.reportId,
        report.lifecycleVersion,
      );
      applyMutation(result);
      setReport(null);
      notify("已取消永久删除，文档仍处于“已移出”状态。", "success");
    } catch (value) {
      notify(value instanceof Error ? value.message : "取消永久删除失败", "error");
      await refresh();
    } finally {
      endAction();
    }
  }, [report, actionBusy, live]);

  const executePurge = async () => {
    if (!report || actionBusy || !live) return;
    beginAction("执行永久删除");
    try {
      const result = await executeCandidateDocumentPurge(report.reportId, {
        expectedLifecycleVersion: report.lifecycleVersion,
        confirmedFactAction: factAction,
        artifactActions,
      });
      applyMutation(result);
      setReport(null);
      notify(
        result.data.purged
          ? "系统可控内容已清除；请按提示自行删除已下载副本。"
          : "已保留确认事实并取消永久删除。",
        "success",
      );
    } catch (value) {
      notify(value instanceof Error ? value.message : "永久删除失败", "error");
      await refresh();
    } finally {
      endAction();
    }
  };

  const openPolicyEditor = () => {
    if (!workspace) return;
    setPolicyDraft({
      removedDocumentRetentionDays: workspace.retentionPolicy.removedDocumentRetentionDays,
      backupRetentionDays: workspace.retentionPolicy.backupRetentionDays,
      minimalAuditRetentionDays: workspace.retentionPolicy.minimalAuditRetentionDays,
      impactReportTtlDays: workspace.retentionPolicy.impactReportTtlDays,
    });
    setPolicyEditing(true);
  };

  const savePolicy = async () => {
    if (!workspace || !live || actionBusy || parentBusy) return;
    beginAction("保存资料保留策略");
    try {
      const result = await updateCandidateDocumentRetentionPolicy({
        expectedVersion: workspace.retentionPolicy.version,
        ...policyDraft,
      });
      applyMutation(result);
      setPolicyEditing(false);
      notify("有限期保留策略已更新，后续影响报告会使用新版本。", "success");
    } catch (value) {
      notify(value instanceof Error ? value.message : "保留策略保存失败", "error");
      await refresh();
    } finally {
      endAction();
    }
  };

  const effectiveBusy = Boolean(actionBusy) || parentBusy;
  const activeItems = workspace?.documents.filter(
    (item) => item.lifecycle.status === "active",
  ) ?? [];
  const removedItems = workspace?.documents.filter(
    (item) => item.lifecycle.status !== "active",
  ) ?? [];
  const multimodalByDocument = useMemo(
    () => new Map(
      (multimodalWorkspace?.documents ?? []).map((item) => [item.documentId, item]),
    ),
    [multimodalWorkspace],
  );

  return <>
    <article className="panel document-vault">
      <div className="panel-title vault-lifecycle-title">
        <div>
          <span>资料保险箱</span>
          <small>移出会立即撤销授权；恢复不会重新授权；永久删除前必须核对影响报告。</small>
        </div>
        <button
          className="vault-collapse-toggle"
          type="button"
          aria-expanded={expanded}
          aria-controls="candidate-document-vault-content"
          onClick={toggleExpanded}
        >
          {expanded ? <ChevronUp size={17} /> : <ChevronDown size={17} />}
          {expanded ? "收起" : "展开"}
        </button>
      </div>

      {!expanded && workspace && <SummaryChips
        workspace={workspace}
        multimodalWorkspace={multimodalWorkspace}
      />}
      {!expanded && !workspace && <div className="vault-summary-loading">正在读取文档摘要…</div>}

      {expanded && <div id="candidate-document-vault-content">
        {children}
        <MultimodalCapabilityPanel
          workspace={multimodalWorkspace}
          loading={multimodalLoading}
          error={multimodalLoadError}
          onRetry={() => void refreshMultimodal()}
        />
        {loading && !workspace && <div className="vault-loading-state" role="status">
          <RefreshCw className="spin" size={19} /> 正在读取文档生命周期与分析状态…
        </div>}
        {loadError && <div className="vault-load-error" role="alert">
          <CircleAlert size={18} />
          <div><strong>生命周期状态暂时不可用</strong><small>{loadError}</small></div>
          <button disabled={loading} onClick={() => void refresh()}><RefreshCw size={14} /> 重试</button>
        </div>}
        {workspace && <>
          <SummaryChips
            workspace={workspace}
            multimodalWorkspace={multimodalWorkspace}
          />
          <section className="vault-retention-policy">
            <Database size={17} />
            <div>
              <strong>保留策略为有限期，可审计</strong>
              <small>
                移出恢复 {workspace.retentionPolicy.removedDocumentRetentionDays} 天 · 备份 {workspace.retentionPolicy.backupRetentionDays} 天 · 最小审计哈希 {workspace.retentionPolicy.minimalAuditRetentionDays} 天 · 影响报告 {workspace.retentionPolicy.impactReportTtlDays} 天
              </small>
            </div>
            <div className="vault-retention-actions">
              <span>保留策略第 {workspace.retentionPolicy.version} 版</span>
              <button disabled={effectiveBusy || !live} onClick={openPolicyEditor}>
                <SlidersHorizontal size={13} /> 调整
              </button>
            </div>
          </section>
          {policyEditing && <section className="vault-retention-editor">
            <header><strong>调整有限期保留策略</strong><small>所有项目都必须有明确天数，不能设置为无限期。</small></header>
            <div>
              <label><span>移出恢复窗口</span><input type="number" min={1} max={3650} value={policyDraft.removedDocumentRetentionDays} onChange={(event) => setPolicyDraft((current) => ({ ...current, removedDocumentRetentionDays: Number(event.target.value) }))} /><small>天</small></label>
              <label><span>数据库备份</span><input type="number" min={1} max={3650} value={policyDraft.backupRetentionDays} onChange={(event) => setPolicyDraft((current) => ({ ...current, backupRetentionDays: Number(event.target.value) }))} /><small>天</small></label>
              <label><span>最小审计哈希</span><input type="number" min={30} max={3650} value={policyDraft.minimalAuditRetentionDays} onChange={(event) => setPolicyDraft((current) => ({ ...current, minimalAuditRetentionDays: Number(event.target.value) }))} /><small>天</small></label>
              <label><span>影响报告</span><input type="number" min={1} max={30} value={policyDraft.impactReportTtlDays} onChange={(event) => setPolicyDraft((current) => ({ ...current, impactReportTtlDays: Number(event.target.value) }))} /><small>天</small></label>
            </div>
            <footer><button disabled={effectiveBusy} onClick={() => setPolicyEditing(false)}>取消</button><button className="primary" disabled={effectiveBusy} onClick={() => void savePolicy()}>保存策略</button></footer>
          </section>}

          {activeItems.length > 0 && <section className="vault-document-section">
            <header><div><strong>保险箱内文档</strong><small>{activeItems.length} 份可见文档</small></div></header>
            <div className="document-grid">
              {activeItems.map((item) => <DocumentCard
                key={item.document.document_id}
                item={item}
                analysisAvailable={workspace.analysisAvailable}
                busy={effectiveBusy}
                onAccess={(target) => void runMutation(
                  target.document.codex_access_granted ? "撤销资料授权" : "授权资料",
                  async () => {
                    const nextSnapshot = await setCandidateDocumentAccess(
                      target.document.document_id,
                      !target.document.codex_access_granted,
                    );
                    onSnapshot(nextSnapshot);
                    return {
                      workspace: nextSnapshot,
                      documentWorkspace: await loadCandidateDocumentLifecycleWorkspace(),
                    };
                  },
                  target.document.codex_access_granted
                    ? "已撤销智能助手对该文档的读取授权。"
                    : "已授权智能助手按需读取相关片段；事实仍需本人确认。",
                )}
                onAnalyze={(target) => void runMutation(
                  "分析资料",
                  () => analyzeCandidateDocument(
                    target.document.document_id,
                    target.lifecycle.version,
                  ),
                  "资料分析完成；生成的事实仍是待本人确认草稿。",
                )}
                onRemove={(target) => void runMutation(
                  "移出保险箱",
                  () => removeCandidateDocument(
                    target.document.document_id,
                    target.lifecycle.version,
                  ),
                  "文档已移出并立即撤销智能助手读取授权，可在下方恢复。",
                )}
                onRestore={(target) => void runMutation(
                  "恢复文档",
                  () => restoreCandidateDocument(
                    target.document.document_id,
                    target.lifecycle.version,
                  ),
                  "文档已恢复；为安全起见仍保持未授权。",
                )}
                onPurge={(target) => void requestPurge(target)}
                multimodalSummary={multimodalByDocument.get(item.document.document_id)}
                onOpenMultimodalReview={(target, summary) => setSelectedMultimodalReview({
                  document: target.document,
                  summary,
                })}
              />)}
            </div>
          </section>}

          {!activeItems.length && <div className="evidence-empty vault-empty-active">
            <FileText size={28} />
            <strong>保险箱当前没有可见文档</strong>
            <p>{removedItems.length ? `${removedItems.length} 份文档已移出，可在下方恢复或彻底删除。` : "将 PDF、Word、Markdown、文本或 JSON 拖入上方即可开始。"}</p>
          </div>}

          {removedItems.length > 0 && <section className="vault-document-section removed-documents">
            <header>
              <div><strong>已移出文档</strong><small>{removedItems.length} 份 · 均已撤销智能助手读取授权</small></div>
              <span>恢复区</span>
            </header>
            <div className="document-grid">
              {removedItems.map((item) => <DocumentCard
                key={item.document.document_id}
                item={item}
                analysisAvailable={false}
                busy={effectiveBusy}
                onAccess={() => undefined}
                onAnalyze={() => undefined}
                onRemove={() => undefined}
                onRestore={(target) => void runMutation(
                  "恢复文档",
                  () => restoreCandidateDocument(
                    target.document.document_id,
                    target.lifecycle.version,
                  ),
                  "文档已恢复；为安全起见仍保持未授权。",
                )}
                onPurge={(target) => void requestPurge(target)}
              />)}
            </div>
          </section>}
        </>}
      </div>}
    </article>

    {report && <PurgeImpactDialog
      report={report}
      busy={effectiveBusy}
      factAction={factAction}
      artifactActions={artifactActions}
      onFactAction={setFactAction}
      onArtifactAction={(key, value) => setArtifactActions((current) => ({
        ...current,
        [key]: value,
      }))}
      onCancel={() => void cancelReport()}
      onExecute={() => void executePurge()}
    />}
    {selectedMultimodalReview && <CandidateMultimodalReviewDrawer
      document={selectedMultimodalReview.document}
      summary={selectedMultimodalReview.summary}
      live={live}
      onClose={() => setSelectedMultimodalReview(null)}
      onWorkspace={onSnapshot}
      onMultimodalWorkspace={(nextWorkspace) => {
        setMultimodalWorkspace(nextWorkspace);
        const nextSummary = nextWorkspace.documents.find(
          (item) => item.documentId === selectedMultimodalReview.document.document_id,
        );
        if (nextSummary) {
          setSelectedMultimodalReview((current) => current
            ? { ...current, summary: nextSummary }
            : current);
        }
      }}
      notify={notify}
    />}
  </>;
}
