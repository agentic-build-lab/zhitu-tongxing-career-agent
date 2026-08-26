import {
  Activity,
  CheckCircle2,
  CircleAlert,
  GitBranch,
  RefreshCw,
  ShieldCheck,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";

import {
  loadCandidateAutomationObservability,
} from "../candidate_automation_observability_api";
import type {
  CandidateAutomationObservabilityWorkspace,
} from "../candidate_automation_observability_api";
import "./candidate_automation_observability.css";


const STAGE_LABELS: Record<string, string> = {
  job_discovered: "发现岗位",
  job_verified: "岗位说明已核验",
  research_ready: "企业研究就绪",
  outreach_ready: "专属材料就绪",
  application_confirmed: "投递已确认",
  first_outreach_confirmed: "首聊已确认",
  recruiter_reply_observed: "HR 已回复",
  qualified_reply_observed: "高质量回复",
  interview_invited: "面试邀约",
  interview_confirmed: "面试已确认",
  offer_received: "Offer",
};

const WRITER_LABELS: Record<string, string> = {
  idle: "当前空闲",
  recruiter_reply: "优先回复招聘者",
  hold_for_reply_preparation: "等待回复准备完成",
  application: "可处理普通投递",
};

export function CandidateAutomationObservability({
  live,
  notify,
}: {
  live: boolean;
  notify?: (message: string, tone?: "success" | "error" | "info") => void;
}) {
  const [workspace, setWorkspace] =
    useState<CandidateAutomationObservabilityWorkspace | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");

  const load = useCallback(async (signal?: AbortSignal) => {
    if (!live) return;
    setLoading(true);
    setError("");
    try {
      setWorkspace(await loadCandidateAutomationObservability(signal));
    } catch (value) {
      if (signal?.aborted) return;
      const message = value instanceof Error ? value.message : "自动化可观测状态读取失败";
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

  const visibleFunnel = useMemo(
    () => workspace?.conversion.funnel.filter((stage) => stage.opportunities > 0) ?? [],
    [workspace],
  );
  const missingTotal = useMemo(
    () => Object.values(workspace?.conversion.dataCompleteness.missingAttribution ?? {})
      .reduce((sum, count) => sum + count, 0),
    [workspace],
  );

  return (
    <section className="candidate-automation-observability" aria-labelledby="candidate-automation-observability-title">
      <header>
        <div>
          <span className="candidate-platform-eyebrow">CONVERSION &amp; PIPELINE TRUTH</span>
          <h2 id="candidate-automation-observability-title">投递转化与三条流水线</h2>
          <p>只统计平台明确确认的外写，并区分本地测试通过与真实平台能力。</p>
        </div>
        <button type="button" disabled={!live || loading} onClick={() => void load()}>
          <RefreshCw size={16} className={loading ? "is-spinning" : ""} />
          {loading ? "正在刷新" : "刷新本地事实"}
        </button>
      </header>

      {!live && <div className="candidate-automation-empty">演示模式不构造转化率或实站能力。</div>}
      {error && <div className="candidate-automation-error" role="alert"><CircleAlert size={18} />{error}</div>}
      {live && loading && !workspace && <div className="candidate-automation-empty">正在读取转化账本与调度状态…</div>}

      {workspace && (
        <>
          <div className="candidate-automation-lanes">
            <article>
              <Activity size={20} />
              <span><strong>招聘者回复</strong><small>{workspace.pipelines.lanes.replyLane.openCount} 条待处理</small></span>
            </article>
            <article>
              <GitBranch size={20} />
              <span><strong>研究与写稿</strong><small>{workspace.pipelines.lanes.readLane.publicResearchMayContinue ? "公开研究可继续" : "当前不可用"}</small></span>
            </article>
            <article>
              <ShieldCheck size={20} />
              <span><strong>单写入器</strong><small>{WRITER_LABELS[workspace.pipelines.lanes.serialWriter.action] || workspace.pipelines.lanes.serialWriter.action}</small></span>
            </article>
          </div>

          <div className="candidate-automation-content-grid">
            <article className="candidate-automation-funnel">
              <h3>历史转化漏斗</h3>
              <div>
                {visibleFunnel.map((stage) => (
                  <span key={stage.stage} title={stage.comparisonNote || ""}>
                    <small>{STAGE_LABELS[stage.stage] || stage.stage}</small>
                    <strong>{stage.opportunities}</strong>
                    <em>{stage.comparableToPrevious ? `${stage.fromPreviousRate}%` : "历史不可比"}</em>
                  </span>
                ))}
              </div>
            </article>

            <article className="candidate-automation-truth" data-ready={workspace.goldPath.live.liveReady}>
              <h3>黄金路径验收</h3>
              <p>{workspace.goldPath.live.liveReady
                ? <><CheckCircle2 size={17} />真实平台链路已通过</>
                : <><CircleAlert size={17} />真实平台链路尚未通过</>}</p>
              <small>本地契约：{workspace.goldPath.localFixture.tracePassed ? "通过" : "未通过"}</small>
              {!workspace.goldPath.live.liveReady && (
                <ul>{workspace.goldPath.live.blockers.slice(0, 4).map((item) => <li key={item}>{item}</li>)}</ul>
              )}
            </article>
          </div>

          <div className="candidate-automation-attribution" data-complete={workspace.conversion.dataCompleteness.complete}>
            <CircleAlert size={18} />
            <div>
              <strong>{workspace.conversion.dataCompleteness.complete ? "版本归因完整" : "历史版本归因不完整"}</strong>
              <p>已确认外写 {workspace.conversion.dataCompleteness.confirmedOutboundEvents} 次；缺失字段计数 {missingTotal}。旧数据不猜测补齐，后续发送自动绑定岗位说明、简历与话术指纹。</p>
            </div>
          </div>
        </>
      )}
    </section>
  );
}
