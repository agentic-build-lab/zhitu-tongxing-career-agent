import { CircleAlert, FileClock, LockKeyhole, RefreshCw, SendHorizontal, ShieldCheck } from "lucide-react";
import { useCallback, useEffect, useState } from "react";

import {
  loadBossSafetyCenter,
  setBossAutomationMasterSwitch,
} from "../boss_safety_center_api";
import type { BossSafetyCenterWorkspace } from "../boss_safety_center_api";
import "./boss_safety_center.css";
import { PassiveJobIntakePanel } from "./passive_job_intake_panel";


const STATE_LABELS: Record<string, string> = {
  healthy: "健康",
  cooldown: "冷却停止",
  manual_action_required: "硬熔断 · 等待账号所有者处理",
  owner_verified: "所有者已确认 · 系统仍关闭",
  ready: "安全门已重新开放",
};

function timeLabel(value: string): string {
  if (!value) return "无";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString("zh-CN", { hour12: false });
}

function dedicatedBrowserStatus(workspace: BossSafetyCenterWorkspace): {
  label: string;
  evidence: string;
} {
  const process = workspace.dedicatedBrowserProcess;
  const status = process.status || (
    process.inspectionAvailable
      ? process.present
        ? "detected"
        : "not_detected"
      : workspace.lease.active
        ? "owner_window_lease_active"
        : "inspection_unavailable"
  );
  switch (status) {
    case "detected":
      return {
        label: `已检出 ${process.count ?? 1} 个`,
        evidence: "证据：本机进程检查",
      };
    case "owner_session_active":
      return {
        label: "窗口会话运行中",
        evidence: "证据：服务端内存会话；进程数量未确认",
      };
    case "owner_window_lease_active":
      return {
        label: "租约占用（进程未确认）",
        evidence: "证据：跨进程单一网络租约",
      };
    case "owner_window_ledger_active":
      return {
        label: "账本显示访问进行中",
        evidence: "证据：访问审计账本；进程数量未确认",
      };
    case "not_detected":
      return {
        label: "未检出",
        evidence: "证据：本机进程检查可用",
      };
    default:
      return {
        label: "检查不可用",
        evidence: workspace.lease.active
          ? "跨进程租约仍占用；不能据此判断窗口已关闭"
          : "无可靠进程证据；不能据此判断窗口已关闭",
      };
  }
}

export function BossSafetyCenter({
  live,
  notify,
}: {
  live: boolean;
  notify?: (message: string, tone?: "success" | "error" | "info") => void;
}) {
  const [workspace, setWorkspace] = useState<BossSafetyCenterWorkspace | null>(null);
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const load = useCallback(async (signal?: AbortSignal) => {
    if (!live) return;
    setLoading(true);
    setError("");
    try {
      setWorkspace(await loadBossSafetyCenter(signal));
    } catch (value) {
      if (signal?.aborted) return;
      const message = value instanceof Error ? value.message : "BOSS安全中心读取失败";
      setError(message);
    } finally {
      if (!signal?.aborted) setLoading(false);
    }
  }, [live]);

  useEffect(() => {
    const controller = new AbortController();
    void load(controller.signal);
    return () => controller.abort();
  }, [load]);

  const toggleMasterSwitch = useCallback(async () => {
    if (!workspace) return;
    const enabled = !workspace.automationMasterSwitch.enabled;
    if (enabled && !window.confirm(
      "开启后，系统会串行分析公司和岗位，并自动投递、发送事实绑定的首次沟通及处理低风险招聘者回复。验证码、真人验证或结果不明确时会立即停止；同一动作不会自动重试。",
    )) return;
    setBusy(true);
    try {
      const next = await setBossAutomationMasterSwitch(
        enabled,
        enabled,
        enabled ? "用户通过本地工作台开启自动投递总开关" : "用户关闭自动投递总开关",
      );
      setWorkspace(next);
      notify?.(enabled ? "自动投递总开关已开启" : "已切换为只读模式", "success");
    } catch (value) {
      notify?.(value instanceof Error ? value.message : "自动投递总开关更新失败", "error");
    } finally {
      setBusy(false);
    }
  }, [notify, workspace]);

  if (!live) return null;
  if (error && !workspace) {
    return <div className="boss-safety-error"><CircleAlert size={18} />{error}</div>;
  }
  if (!workspace) {
    return <div className="boss-safety-loading">正在读取本地 BOSS 安全状态…</div>;
  }

  const recent = workspace.recentAccesses.slice(0, 6);
  const browserStatus = dedicatedBrowserStatus(workspace);
  return (
    <section className="boss-safety-center" aria-labelledby="boss-safety-title">
      <header>
        <div>
          <span>BOSS 安全控制中心</span>
          <h3 id="boss-safety-title">BOSS 安全中心</h3>
          <p>只读取本地 SQLite 和进程状态；这里的刷新不会打开或刷新 BOSS。</p>
        </div>
        <button type="button" disabled={loading || busy} onClick={() => void load()}>
          <RefreshCw size={16} className={loading ? "is-spinning" : ""} />
          {loading ? "正在读取" : "刷新本地状态"}
        </button>
      </header>

      <div className="boss-safety-state" data-state={workspace.safety.state}>
        <LockKeyhole size={22} />
        <div>
          <strong>{STATE_LABELS[workspace.safety.state] || workspace.safety.state}</strong>
          <p>{workspace.safety.reasonDetail || "尚无熔断原因"}</p>
          <small>{workspace.safety.evidenceSummary}</small>
        </div>
      </div>

      {workspace.safetyConvergence.blockedByUnknownExternalWriteCount > 0 && (
        <div className="boss-safety-unresolved" role="alert">
          <CircleAlert size={20} />
          <div>
            <strong>
              仍有 {workspace.safetyConvergence.blockedByUnknownExternalWriteCount} 条结果不明的外写，安全门不会自动收敛
            </strong>
            <p>必须由账号所有者在官方客户端逐条对账；系统不会重试、换号或并发执行。</p>
            <ul>
              {workspace.safetyConvergence.blockingUnknownExternalWrites.map((item) => (
                <li key={item.accessId}>
                  {item.operationKind} · {timeLabel(item.requestedAt)} · {item.resultDetail || item.resultCategory}
                </li>
              ))}
            </ul>
          </div>
        </div>
      )}

      <dl className="boss-safety-metrics">
        <div><dt>运行时</dt><dd>{workspace.runtime.paused ? "已暂停" : "运行中"}</dd></div>
        <div><dt>主动通道</dt><dd>{workspace.activeChannel.effective ? "有效开启" : "有效关闭"}</dd></div>
        <div><dt>24h 实际访问</dt><dd>{workspace.last24Hours.startedCount}</dd></div>
        <div>
          <dt>专用 Chrome</dt>
          <dd className="boss-browser-process-status">
            {browserStatus.label}
            <small>{browserStatus.evidence}</small>
          </dd>
        </div>
        <div><dt>确认投递</dt><dd>{workspace.confirmedExternalActions.applications}</dd></div>
        <div><dt>确认发信</dt><dd>{workspace.confirmedExternalActions.hrMessages}</dd></div>
        <div><dt>网络租约</dt><dd>{workspace.lease.active ? "占用中" : "空闲"}</dd></div>
        <div><dt>入口治理</dt><dd>{workspace.networkEntrances.triggerPathCount} / {workspace.networkEntrances.primitiveCount}</dd></div>
      </dl>

      <div className="boss-safety-evidence" role="note">
        <div>
          <span>经核对的业务动作（去重）</span>
          <strong>
            投递 {workspace.confirmedExternalActionProjection.byActionType.application} ·
            首聊 {workspace.confirmedExternalActionProjection.byActionType.first_outreach} ·
            跟进 {workspace.confirmedExternalActionProjection.byActionType.follow_up_1
              + workspace.confirmedExternalActionProjection.byActionType.follow_up_2} ·
            招聘者回复 {workspace.confirmedExternalActionProjection.byActionType.recruiter_reply}
          </strong>
        </div>
        <div>
          <span>24h 平台访问原始确认事件（不是业务动作数）</span>
          <strong>
            {workspace.confirmedExternalActionProjection.rawAccessLedger.confirmedExternalWriteEvents}
            {workspace.confirmedExternalActionProjection.requiresReconciliation
              ? ` · 尚有 ${workspace.confirmedExternalActionProjection.unmatchedRawConfirmedEvents} 条待归因`
              : " · 已与业务记录对齐"}
          </strong>
        </div>
      </div>

      <div className="boss-safety-evidence">
        <div>
          <span>最近一次实际平台访问</span>
          <strong>{workspace.lastPlatformAccess
            ? `${timeLabel(workspace.lastPlatformAccess.startedAt)} · ${workspace.lastPlatformAccess.entryPoint}`
            : "账本中暂无已启动访问"}</strong>
        </div>
        <div>
          <span>解除条件</span>
          <strong>{workspace.safety.releaseCondition || "无"}</strong>
        </div>
        <div>
          <span>旧平台门</span>
          <strong>{workspace.legacyPlatformGate.status} · 计时不会自动恢复</strong>
        </div>
      </div>

      <div className="boss-manual-send-control" data-enabled={workspace.automationMasterSwitch.enabled}>
        <SendHorizontal size={22} />
        <div>
          <strong>自动投递总开关</strong>
          <p>{workspace.automationMasterSwitch.effective
            ? "已开启：串行分析岗位并自动投递、首次沟通和处理低风险招聘者回复。"
            : workspace.automationMasterSwitch.enabled
              ? "总开关已开启，但执行通道当前暂停。"
              : "只读模式：可以研究和写稿，不会投递或交流。"}</p>
          <small>岗位门槛和履历缺口只作提示；验证码、真人验证、结果不明确及重复动作仍会立即停止。</small>
          {workspace.automationMasterSwitch.blockers.length > 0 && (
            <ul>{workspace.automationMasterSwitch.blockers.map((item) => <li key={item}>{item}</li>)}</ul>
          )}
        </div>
        <button
          type="button"
          role="switch"
          aria-checked={workspace.automationMasterSwitch.enabled}
          disabled={busy || !workspace.controls.canToggleAutomationMasterSwitch}
          onClick={() => void toggleMasterSwitch()}
        >
          <span aria-hidden="true" />
          {workspace.automationMasterSwitch.enabled ? "关闭" : "开启"}
        </button>
      </div>

      <div className="boss-passive-workflow">
        <ShieldCheck size={20} />
        <div>
          <strong>不依赖 BOSS 主动爬取的本地链路</strong>
          <ol>{workspace.passiveWorkflow.stages.map((stage) => <li key={stage}>{stage}</li>)}</ol>
        </div>
      </div>

      <PassiveJobIntakePanel notify={notify} />

      <details className="boss-access-ledger">
        <summary><FileClock size={16} /> 最近访问审计账本（{recent.length}）</summary>
        {recent.length === 0 ? <p>暂无记录。</p> : (
          <ul>{recent.map((item) => (
            <li key={item.accessId}>
              <strong>{item.entryPoint}</strong>
              <span>{item.status} · {item.resultCategory || "未落结果"}</span>
              <time>{timeLabel(item.requestedAt)}</time>
            </li>
          ))}</ul>
        )}
      </details>
    </section>
  );
}
