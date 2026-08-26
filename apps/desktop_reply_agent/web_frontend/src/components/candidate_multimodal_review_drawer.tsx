import {
  AlertTriangle,
  BrainCircuit,
  CheckCircle2,
  Eye,
  FileScan,
  Image as ImageIcon,
  LockKeyhole,
  MapPin,
  RefreshCw,
  RotateCw,
  ShieldCheck,
  X,
  XCircle,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import {
  grantCandidateDocumentExternalVisualAuthorization,
  loadCandidateDocumentMultimodalReview,
  reviewCandidateDocumentMultimodalItem,
  revokeCandidateDocumentExternalVisualAuthorization,
} from "../api";
import type {
  CandidateDocumentMultimodalBoundingBox,
  CandidateDocumentMultimodalReviewWorkspace,
  CandidateDocumentMultimodalSummary,
  CandidateDocumentMultimodalWorkspace,
  CandidateDocumentOcrReviewItem,
  CandidateDocumentVisualReviewItem,
} from "../api";
import type { CandidateDocument, WorkspaceSnapshot } from "../types";

type ReviewItem = CandidateDocumentOcrReviewItem | CandidateDocumentVisualReviewItem;
type ReviewFilter = "all" | "ocr" | "visual" | "low_confidence";

interface CandidateMultimodalReviewDrawerProps {
  document: CandidateDocument;
  summary: CandidateDocumentMultimodalSummary;
  live: boolean;
  onClose: () => void;
  onWorkspace: (workspace: WorkspaceSnapshot) => void;
  onMultimodalWorkspace: (workspace: CandidateDocumentMultimodalWorkspace) => void;
  notify: (
    message: string,
    tone?: "success" | "error" | "info",
  ) => void;
}

function percentage(value: number) {
  return `${Math.round(Math.max(0, Math.min(1, value)) * 100)}%`;
}

function locationLabel(pageIndex: number, imageIndex: number) {
  const page = pageIndex > 0 ? `第 ${pageIndex} 页` : "独立图片";
  return `${page} · 图片序号 ${imageIndex}`;
}

function boundingBoxLabel(box: CandidateDocumentMultimodalBoundingBox | null) {
  if (!box) return "整张图片（无局部坐标）";
  return `x ${Math.round(box.x)}, y ${Math.round(box.y)}, 宽 ${Math.round(box.width)}, 高 ${Math.round(box.height)} px · 原图 ${box.imageWidth}×${box.imageHeight}`;
}

function ReviewItemCard({
  item,
  correctedText,
  busy,
  onCorrectedText,
  onReview,
}: {
  item: ReviewItem;
  correctedText: string;
  busy: boolean;
  onCorrectedText: (value: string) => void;
  onReview: (
    item: ReviewItem,
    decision: "accept_as_evidence_draft" | "reject",
  ) => void;
}) {
  const isOcr = item.itemType === "ocr_span";
  const lowConfidence = item.lowConfidence;
  const content = isOcr ? item.text : item.summary;
  const engine = isOcr
    ? `${item.engine} ${item.engineVersion}`
    : `${item.analyzer} ${item.analyzerVersion}`;
  const itemId = isOcr ? item.spanId : item.draftId;
  return <article
    className={`multimodal-review-item ${lowConfidence ? "low-confidence" : ""}`}
    data-review-item-id={itemId}
  >
    <header>
      <div className={`multimodal-item-icon ${isOcr ? "ocr" : "visual"}`}>
        {isOcr ? <FileScan size={19} /> : <BrainCircuit size={19} />}
      </div>
      <div>
        <span>{isOcr ? "OCR 文字识别" : "视觉模型推断草稿"}</span>
        <strong>{locationLabel(item.pageIndex, item.imageIndex)}</strong>
      </div>
      <em className={lowConfidence ? "low" : "normal"}>
        {lowConfidence && <AlertTriangle size={13} />}
        置信度 {percentage(item.confidence)}
      </em>
    </header>

    {lowConfidence && <div className="multimodal-low-confidence-warning" role="alert">
      <AlertTriangle size={16} />
      <p><strong>低置信结果，必须重点核对</strong><small>低于 {percentage(item.lowConfidenceThreshold)} 阈值；系统不会自动接受，也不会写入候选人事实。</small></p>
    </div>}

    <div className="multimodal-item-metadata">
      <span><MapPin size={13} /> {boundingBoxLabel(item.boundingBox)}</span>
      <span><RotateCw size={13} /> {isOcr ? `旋转校正 ${item.rotationDegrees}°` : "视觉区域保持原定位"}</span>
      <span><ShieldCheck size={13} /> 引擎 {engine}</span>
      {!isOcr && <span><Eye size={13} /> {item.externalAnalyzer ? "外部视觉分析（已绑定文档授权）" : "本地视觉分析"}</span>}
    </div>

    <label className="multimodal-correction-field">
      <span>{isOcr ? "识别文字（核对或修正）" : "模型推断（核对或修正）"}</span>
      <textarea
        value={correctedText || content}
        disabled={busy}
        rows={isOcr ? 4 : 3}
        maxLength={8000}
        onChange={(event) => onCorrectedText(event.target.value)}
      />
    </label>

    <div className="multimodal-fact-boundary">
      <LockKeyhole size={15} />
      <p><strong>当前仍是 `draft_only`</strong><small>核对通过只会生成证据草稿；还需在证据中心另行本人确认，才可能用于简历或 HR 回复草稿。不会直接发送。</small></p>
    </div>
    <footer>
      <button disabled={busy} onClick={() => onReview(item, "reject")}>
        <XCircle size={14} /> 拒绝此结果
      </button>
      <button
        className="primary"
        disabled={busy || !(correctedText || content).trim()}
        onClick={() => onReview(item, "accept_as_evidence_draft")}
      >
        <CheckCircle2 size={14} /> 核对后生成证据草稿
      </button>
    </footer>
  </article>;
}

export function CandidateMultimodalReviewDrawer({
  document,
  summary,
  live,
  onClose,
  onWorkspace,
  onMultimodalWorkspace,
  notify,
}: CandidateMultimodalReviewDrawerProps) {
  const [review, setReview] = useState<CandidateDocumentMultimodalReviewWorkspace | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState("");
  const [filter, setFilter] = useState<ReviewFilter>("all");
  const [corrected, setCorrected] = useState<Record<string, string>>({});
  const [authorizationOpen, setAuthorizationOpen] = useState(false);
  const [authorizationConfirmed, setAuthorizationConfirmed] = useState(false);
  const [analyzer, setAnalyzer] = useState("");
  const [purpose, setPurpose] = useState("仅核对当前文档中由本人选择的图表、架构图或流程图区域");
  const [expiresAt, setExpiresAt] = useState(() => {
    const tomorrow = new Date(Date.now() + 24 * 60 * 60 * 1000);
    return tomorrow.toISOString().slice(0, 16);
  });
  const titleRef = useRef<HTMLHeadingElement>(null);
  const drawerRef = useRef<HTMLElement>(null);
  const previouslyFocused = useRef<HTMLElement | null>(null);

  const loadReview = useCallback(async (signal?: AbortSignal) => {
    if (!live) {
      setLoading(false);
      setError("演示模式不读取真实 OCR 或视觉草稿。");
      return;
    }
    setLoading(true);
    try {
      const next = await loadCandidateDocumentMultimodalReview(
        document.document_id,
        signal,
      );
      setReview(next);
      setAnalyzer((current) => current || next.externalVisualAnalysis.availableAnalyzers[0] || "");
      setCorrected(Object.fromEntries([
        ...next.ocrSpans.map((item) => [item.spanId, item.text]),
        ...next.visualDrafts.map((item) => [item.draftId, item.summary]),
      ]));
      setError("");
    } catch (value) {
      if (value instanceof DOMException && value.name === "AbortError") return;
      setError(value instanceof Error ? value.message : "多模态待核对资料加载失败");
    } finally {
      if (!signal?.aborted) setLoading(false);
    }
  }, [document.document_id, live]);

  useEffect(() => {
    previouslyFocused.current = window.document.activeElement instanceof HTMLElement
      ? window.document.activeElement
      : null;
    titleRef.current?.focus();
    const controller = new AbortController();
    void loadReview(controller.signal);
    return () => {
      controller.abort();
      previouslyFocused.current?.focus();
    };
  }, [loadReview]);

  useEffect(() => {
    const handleKey = (event: KeyboardEvent) => {
      if (event.key === "Escape" && !busy) {
        event.preventDefault();
        onClose();
        return;
      }
      if (event.key === "Tab") {
        const focusable = Array.from(
          drawerRef.current?.querySelectorAll<HTMLElement>(
            'button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
          ) ?? [],
        ).filter((element) => !element.hasAttribute("hidden"));
        if (!focusable.length) {
          event.preventDefault();
          titleRef.current?.focus();
          return;
        }
        const first = focusable[0];
        const last = focusable[focusable.length - 1];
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
      }
    };
    window.addEventListener("keydown", handleKey);
    return () => window.removeEventListener("keydown", handleKey);
  }, [busy, onClose]);

  const items = useMemo<ReviewItem[]>(() => review
    ? [...review.ocrSpans, ...review.visualDrafts]
    : [], [review]);
  const filtered = items.filter((item) => {
    if (filter === "ocr") return item.itemType === "ocr_span";
    if (filter === "visual") return item.itemType === "visual_inference";
    if (filter === "low_confidence") return item.lowConfidence;
    return true;
  });
  const authorizationExpiryError = useMemo(() => {
    const parsed = new Date(expiresAt);
    if (!expiresAt || Number.isNaN(parsed.valueOf())) return "请选择有效的到期时间";
    if (parsed.valueOf() <= Date.now() + 5 * 60 * 1000) return "到期时间至少应晚于当前时间 5 分钟";
    return "";
  }, [expiresAt]);

  const reviewItem = async (
    item: ReviewItem,
    decision: "accept_as_evidence_draft" | "reject",
  ) => {
    if (!review || busy || !live) return;
    const itemId = item.itemType === "ocr_span" ? item.spanId : item.draftId;
    setBusy(itemId);
    try {
      const response = await reviewCandidateDocumentMultimodalItem(
        document.document_id,
        itemId,
        {
          itemType: item.itemType,
          expectedFingerprint: item.fingerprint,
          expectedReviewFingerprint: review.reviewFingerprint,
          decision,
          ...(decision === "accept_as_evidence_draft"
            ? { correctedText: (corrected[itemId] || "").trim() }
            : {}),
        },
      );
      setReview(response.reviewWorkspace);
      onWorkspace(response.workspace);
      onMultimodalWorkspace(response.multimodalWorkspace);
      notify(
        decision === "reject"
          ? "已拒绝该识别结果。"
          : "已生成待本人确认的证据草稿；尚不能用于简历或 HR 回复草稿。",
        "success",
      );
    } catch (value) {
      notify(value instanceof Error ? value.message : "待核对结果保存失败", "error");
      await loadReview();
    } finally {
      setBusy("");
    }
  };

  const grantAuthorization = async () => {
    if (
      !review
      || busy
      || !authorizationConfirmed
      || !analyzer
      || !purpose.trim()
      || authorizationExpiryError
      || !live
    ) return;
    setBusy("authorization");
    try {
      const response = await grantCandidateDocumentExternalVisualAuthorization(
        document.document_id,
        {
          expectedDocumentFingerprint: document.content_fingerprint || "",
          analyzer,
          purpose: purpose.trim(),
          expiresAt: new Date(expiresAt).toISOString(),
          confirmed: true,
        },
      );
      setReview(response.reviewWorkspace);
      onMultimodalWorkspace(response.multimodalWorkspace);
      setAuthorizationOpen(false);
      setAuthorizationConfirmed(false);
      notify("已仅为当前文档保存有限期授权；授权本身没有发送图片。", "success");
    } catch (value) {
      notify(value instanceof Error ? value.message : "外部视觉授权失败", "error");
    } finally {
      setBusy("");
    }
  };

  const revokeAuthorization = async () => {
    const active = review?.externalVisualAnalysis.activeAuthorization;
    if (!active || busy || !live) return;
    setBusy("authorization");
    try {
      const response = await revokeCandidateDocumentExternalVisualAuthorization(
        document.document_id,
        active.authorizationId,
      );
      setReview(response.reviewWorkspace);
      onMultimodalWorkspace(response.multimodalWorkspace);
      notify("已撤销当前文档的外部视觉分析授权。", "success");
    } catch (value) {
      notify(value instanceof Error ? value.message : "撤销外部视觉授权失败", "error");
    } finally {
      setBusy("");
    }
  };

  return <div className="multimodal-review-backdrop">
    <section
      ref={drawerRef}
      className="multimodal-review-drawer"
      role="dialog"
      aria-modal="true"
      aria-labelledby="multimodal-review-title"
    >
      <header className="multimodal-review-header">
        <div className="multimodal-review-header-icon"><ImageIcon size={22} /></div>
        <div>
          <span>图文资料核对 · 仅生成草稿</span>
          <h2 id="multimodal-review-title" tabIndex={-1} ref={titleRef}>OCR 与视觉结果待核对</h2>
          <p>{document.display_name} · {summary.pendingOcrCount} 条 OCR · {summary.pendingVisualCount} 条视觉草稿</p>
        </div>
        <button aria-label="关闭多模态待核对面板" disabled={Boolean(busy)} onClick={onClose}><X size={19} /></button>
      </header>

      <div className="multimodal-review-boundary">
        <LockKeyhole size={19} />
        <p><strong>未经本人确认，不得进入简历或 HR 回复草稿</strong><small>OCR 和视觉解释先留在独立 `draft_only` 区。这里“核对通过”只生成证据草稿，仍需证据中心的第二次本人确认。</small></p>
      </div>

      {loading && <div className="multimodal-review-loading" role="status"><RefreshCw className="spin" size={18} /> 正在读取页码、坐标、引擎与置信度…</div>}
      {error && <div className="multimodal-review-error" role="alert">
        <AlertTriangle size={18} /><p><strong>待核对资料暂时不可用</strong><small>{error}</small></p><button disabled={loading} onClick={() => void loadReview()}><RefreshCw size={14} /> 重试</button>
      </div>}

      {review && <>
        <section className="external-visual-authorization-panel">
          <header>
            <div><Eye size={18} /><span><strong>外部视觉分析默认关闭</strong><small>OCR 负责文字；图表、架构图和流程图的非文字信息才需要可选视觉分析。</small></span></div>
            <em className={review.externalVisualAnalysis.activeAuthorization ? "granted" : "off"}>
              {review.externalVisualAnalysis.activeAuthorization ? "当前文档已授权" : "未授权 · 不会发送图片"}
            </em>
          </header>
          {review.externalVisualAnalysis.activeAuthorization
            ? <div className="external-visual-active">
              <p><strong>{review.externalVisualAnalysis.activeAuthorization.analyzer}</strong><small>仅限当前文档 · 到期 {new Date(review.externalVisualAnalysis.activeAuthorization.expiresAt).toLocaleString("zh-CN", { hour12: false })}</small></p>
              <button disabled={Boolean(busy)} onClick={() => void revokeAuthorization()}>撤销授权</button>
            </div>
            : <>
              <p className="external-visual-explanation"><ShieldCheck size={15} /> 必须由你对这份指定文档单独授权；授权不会自动运行分析，也不会授权其他文档。真正发送前还需选择具体页、图片和坐标区域。</p>
              {!authorizationOpen && <button
                disabled={Boolean(busy) || !review.externalVisualAnalysis.availableAnalyzers.length}
                onClick={() => setAuthorizationOpen(true)}
              >为当前文档设置有限期授权</button>}
              {authorizationOpen && <div className="external-visual-authorization-form">
                <label><span>视觉分析器</span><select value={analyzer} onChange={(event) => setAnalyzer(event.target.value)}>{review.externalVisualAnalysis.availableAnalyzers.map((value) => <option value={value} key={value}>{value}</option>)}</select></label>
                <label><span>授权目的</span><textarea rows={2} maxLength={500} value={purpose} onChange={(event) => setPurpose(event.target.value)} /></label>
                <label>
                  <span>到期时间</span>
                  <input
                    type="datetime-local"
                    value={expiresAt}
                    aria-invalid={Boolean(authorizationExpiryError)}
                    aria-describedby="external-visual-expiry-help"
                    onChange={(event) => setExpiresAt(event.target.value)}
                  />
                  <small id="external-visual-expiry-help" className={authorizationExpiryError ? "field-error" : ""}>
                    {authorizationExpiryError || "到期后自动失效；可随时提前撤销。"}
                  </small>
                </label>
                <label className="external-visual-confirm"><input type="checkbox" checked={authorizationConfirmed} onChange={(event) => setAuthorizationConfirmed(event.target.checked)} /><span>我确认只授权当前文档；授权本身不会启动分析或发送图片。</span></label>
                <footer><button onClick={() => setAuthorizationOpen(false)}>取消</button><button className="primary" disabled={!authorizationConfirmed || !purpose.trim() || !analyzer || Boolean(authorizationExpiryError) || Boolean(busy)} onClick={() => void grantAuthorization()}>保存当前文档授权</button></footer>
              </div>}
            </>}
        </section>

        <nav className="multimodal-review-filters" aria-label="待核对类型">
          {([
            ["all", "全部", items.length],
            ["ocr", "OCR", review.ocrSpans.length],
            ["visual", "视觉草稿", review.visualDrafts.length],
            ["low_confidence", "低置信", review.pendingReview.lowConfidenceCount],
          ] as Array<[ReviewFilter, string, number]>).map(([value, label, count]) => <button
            key={value}
            className={filter === value ? "active" : ""}
            aria-pressed={filter === value}
            onClick={() => setFilter(value)}
          >{label} <b>{count}</b></button>)}
        </nav>

        <main className="multimodal-review-list">
          {filtered.map((item) => {
            const itemId = item.itemType === "ocr_span" ? item.spanId : item.draftId;
            return <ReviewItemCard
              key={`${item.itemType}:${itemId}`}
              item={item}
              correctedText={corrected[itemId] || ""}
              busy={Boolean(busy)}
              onCorrectedText={(value) => setCorrected((current) => ({ ...current, [itemId]: value }))}
              onReview={(target, decision) => void reviewItem(target, decision)}
            />;
          })}
          {!filtered.length && <div className="multimodal-review-empty"><CheckCircle2 size={25} /><strong>当前筛选下没有待核对结果</strong><p>识别结果不会因为列表为空而自动成为候选人事实。</p></div>}
        </main>
      </>}
    </section>
  </div>;
}
