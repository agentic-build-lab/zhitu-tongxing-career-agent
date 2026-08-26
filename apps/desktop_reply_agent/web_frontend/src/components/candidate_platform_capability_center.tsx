import {
  CheckCircle2,
  CircleAlert,
  ClipboardList,
  Database,
  FileUser,
  LockKeyhole,
  RefreshCw,
  ShieldCheck,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";

import {
  loadCandidatePlatformCapabilityWorkspace,
} from "../candidate_platform_capability_api";
import type {
  CandidatePlatformCapabilityState,
  CandidatePlatformCapabilityStatus,
  CandidatePlatformCapabilityWorkspace,
} from "../candidate_platform_capability_api";
import "./candidate_platform_capability_center.css";
import { BossSafetyCenter } from "./boss_safety_center";
import { CandidateAutomationObservability } from "./candidate_automation_observability";
import { CandidateApplicationProfileCenter } from "./candidate_application_profile_center";


export interface CandidatePlatformCapabilityCenterProps {
  live: boolean;
  notify?: (message: string, tone?: "success" | "error" | "info") => void;
}

const STATUS_LABELS: Record<CandidatePlatformCapabilityStatus, string> = {
  not_declared: "未声明",
  risk_paused: "风控暂停",
  not_installed: "仅声明 · 未安装",
  not_logged_in: "已安装 · 待登录",
  not_tested: "已登录 · 未实测",
  read_only_available: "只读能力可用",
  unavailable: "当前不可用",
};

const CAPABILITY_LABELS: Record<string, string> = {
  login_status: "登录状态",
  search: "岗位搜索",
  detail: "完整岗位说明",
  inbox: "候选人收件箱",
  conversation_target: "会话定位",
  reply_preview: "回复预览",
  application_prefill_preview: "申请预填预览",
};

function timeLabel(value: string): string {
  if (!value) return "尚无成功记录";
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) return value;
  return new Intl.DateTimeFormat("zh-CN", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  }).format(parsed);
}

function TruthItem({
  label,
  value,
}: {
  label: string;
  value: boolean;
}) {
  return (
    <div className="candidate-platform-truth-item" data-value={value ? "true" : "false"}>
      <span>{label}</span>
      <strong>{value ? "是" : "否"}</strong>
    </div>
  );
}

function CapabilityList({ platform }: { platform: CandidatePlatformCapabilityState }) {
  const tested = new Set(platform.testedCapabilities);
  const capabilities = platform.declaredCapabilities.length
    ? platform.declaredCapabilities
    : platform.contractCapabilities;
  return (
    <div className="candidate-platform-capability-list" aria-label="能力证据">
      {capabilities.map((capability) => (
        <span
          key={capability}
          className={tested.has(capability) ? "is-tested" : "is-contract-only"}
        >
          {tested.has(capability) ? <CheckCircle2 size={14} /> : <Database size={14} />}
          {CAPABILITY_LABELS[capability] || capability}
          <small>{tested.has(capability) ? "已记录测试证据" : "仅契约/声明"}</small>
        </span>
      ))}
    </div>
  );
}

function PlatformCard({ platform }: { platform: CandidatePlatformCapabilityState }) {
  return (
    <article
      className="candidate-platform-capability-card"
      data-status={platform.statusCode}
      aria-labelledby={`platform-${platform.platformId}`}
    >
      <header>
        <div className="candidate-platform-logo" aria-hidden="true">
          {platform.displayName.slice(0, 1)}
        </div>
        <div>
          <h3 id={`platform-${platform.platformId}`}>{platform.displayName}</h3>
          <p>{platform.platformId} · v{platform.connectorVersion}</p>
        </div>
        <span className="candidate-platform-status">
          {platform.riskPaused && <CircleAlert size={15} />}
          {STATUS_LABELS[platform.statusCode]}
        </span>
      </header>

      <div className="candidate-platform-live-evidence" data-tested={platform.liveSiteTested ? "true" : "false"}>
        <ShieldCheck size={18} />
        <div>
          <strong>{platform.liveSiteTested ? "已记录实站验收" : "未实站测试"}</strong>
          <p>{platform.verificationLabel}</p>
        </div>
      </div>

      {platform.yamlEnabledHint && (
        <p className="candidate-platform-yaml-warning">
          YAML 中的 enabled 只是声明提示，不代表已安装、已登录、已实测或可用。
        </p>
      )}
      {platform.riskPaused && (
        <p className="candidate-platform-risk-warning" role="alert">
          已检测到验证码或风控状态。当前连接器暂停，不会尝试绕过或继续访问。
        </p>
      )}

      <div className="candidate-platform-truth-grid" aria-label="平台能力真值">
        <TruthItem label="已声明" value={platform.declared} />
        <TruthItem label="已安装" value={platform.installed} />
        <TruthItem label="已登录" value={platform.loggedIn} />
        <TruthItem label="已实测" value={platform.tested} />
        <TruthItem label="只读" value={platform.readOnly} />
        <TruthItem label="可预填" value={platform.prefill} />
        <TruthItem label="可沟通预览" value={platform.communication} />
        <TruthItem label="风控暂停" value={platform.riskPaused} />
      </div>

      <CapabilityList platform={platform} />

      <footer>
        <div>
          <span>最近成功</span>
          <strong>{timeLabel(platform.lastSuccessAt)}</strong>
        </div>
        <div>
          <span>浏览器隔离</span>
          <strong>{platform.profileScope}</strong>
        </div>
        <p><LockKeyhole size={15} /> 本真值面板不直接外发；发送由独立自动化控制器执行</p>
      </footer>
    </article>
  );
}

export function CandidatePlatformCapabilityCenter({
  live,
  notify,
}: CandidatePlatformCapabilityCenterProps) {
  const [workspace, setWorkspace] =
    useState<CandidatePlatformCapabilityWorkspace | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [activeArea, setActiveArea] = useState<"profile" | "automation" | "platforms">("profile");

  const load = useCallback(async (signal?: AbortSignal) => {
    if (!live) {
      setWorkspace(null);
      setError("");
      return;
    }
    setLoading(true);
    setError("");
    try {
      const next = await loadCandidatePlatformCapabilityWorkspace(signal);
      setWorkspace(next);
    } catch (value) {
      if (signal?.aborted) return;
      const message = value instanceof Error ? value.message : "平台能力真值读取失败";
      setError(message);
      notify?.(message, "error");
    } finally {
      if (!signal?.aborted) setLoading(false);
    }
  }, [live, notify]);

  useEffect(() => {
    const controller = new AbortController();
    void load(controller.signal);
    return () => controller.abort();
  }, [load]);

  const summary = useMemo(() => workspace?.summary, [workspace]);

  return (
    <>
      <nav className="candidate-platform-area-tabs" role="tablist" aria-label="平台与网申分区">
        <button type="button" role="tab" aria-selected={activeArea === "profile"} className={activeArea === "profile" ? "active" : ""} onClick={() => setActiveArea("profile")}><FileUser size={17} /><span>网申资料</span><small>简历提取与字段复用</small></button>
        <button type="button" role="tab" aria-selected={activeArea === "platforms"} className={activeArea === "platforms" ? "active" : ""} onClick={() => setActiveArea("platforms")}><Database size={17} /><span>平台能力</span><small>安装、登录与实测状态</small></button>
        <button type="button" role="tab" aria-selected={activeArea === "automation"} className={activeArea === "automation" ? "active" : ""} onClick={() => setActiveArea("automation")}><ClipboardList size={17} /><span>自动化与安全</span><small>风控、队列与执行记录</small></button>
      </nav>
      {activeArea === "profile" && <CandidateApplicationProfileCenter live={live} notify={notify} />}
      {activeArea === "automation" && <><BossSafetyCenter live={live} notify={notify} /><CandidateAutomationObservability live={live} notify={notify} /></>}
      {activeArea === "platforms" && <section className="candidate-platform-capability-center" aria-labelledby="candidate-platform-capability-title">
      <header className="candidate-platform-capability-header">
        <div>
          <span className="candidate-platform-eyebrow">平台能力与真实状态</span>
          <h2 id="candidate-platform-capability-title">平台连接能力真值</h2>
          <p>逐项区分声明、安装、登录、测试和只读能力；不再把 YAML enabled 显示成平台可用。</p>
        </div>
        <div className="candidate-platform-header-actions">
          <button type="button" disabled={!live || loading} onClick={() => void load()}>
            <RefreshCw size={16} className={loading ? "is-spinning" : ""} />
            {loading ? "正在核验" : "刷新本地状态"}
          </button>
        </div>
      </header>

      <div className="candidate-platform-policy-banner">
        <ShieldCheck size={21} />
        <p>
          平台真值读取不直接外发；验证码与风控立即暂停，已授权的投递与回复由独立自动化控制器执行。
        </p>
      </div>

      {!live && (
        <div className="candidate-platform-empty" role="status">
          演示模式不构造平台登录、测试或可用状态，也不会展示伪造的智联连接结果。
        </div>
      )}
      {live && loading && !workspace && (
        <div className="candidate-platform-empty" role="status">正在读取 SQLite v21 平台能力真值…</div>
      )}
      {live && error && (
        <div className="candidate-platform-error" role="alert">
          <CircleAlert size={19} />
          <span>{error}</span>
          <button type="button" onClick={() => void load()}>重试</button>
        </div>
      )}

      {workspace && summary && (
        <>
          <dl className="candidate-platform-summary" aria-label="平台能力摘要">
            <div><dt>平台记录</dt><dd>{summary.platformCount}</dd></div>
            <div><dt>已安装</dt><dd>{summary.installedCount}</dd></div>
            <div><dt>已登录</dt><dd>{summary.loggedInCount}</dd></div>
            <div><dt>已实测</dt><dd>{summary.testedCount}</dd></div>
            <div><dt>只读可用</dt><dd>{summary.readOnlyAvailableCount}</dd></div>
            <div><dt>风控暂停</dt><dd>{summary.riskPausedCount}</dd></div>
          </dl>
          <div className="candidate-platform-capability-grid" aria-live="polite">
            {workspace.platforms.map((platform) => (
              <PlatformCard
                key={platform.platformId}
                platform={platform}
              />
            ))}
          </div>
        </>
      )}
      </section>}
    </>
  );
}
