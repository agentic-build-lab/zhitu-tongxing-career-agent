import { CircleAlert, ShieldCheck, Target } from "lucide-react";
import type { Opportunity } from "../types";

interface OpportunityScorecardProps {
  opportunity?: Opportunity;
}

const gateLabels: Record<string, string> = {
  pass: "五项均已通过",
  review: "单项未达标，已扣分",
  needs_research: "资料不足，暂不判定",
  excluded: "触发硬门槛，暂不投递",
  legacy: "旧版评分，等待刷新",
};

const laneLabels: Record<string, string> = {
  primary: "主投",
  stretch: "冲刺",
  hold: "暂缓",
  excluded: "排除",
  legacy: "待刷新",
};

const dimensionMethods = [
  ["岗位匹配", "岗位技能覆盖、学历/经验/届次等硬要求，以及职位、专业和城市偏好"],
  ["薪资", "先统一折算年基础现金（含 13/14 薪），再比较可接受下限和核心目标区间"],
  ["公司情况", "公司阶段、行业前景、作息、面试信息完整度及已核实风险"],
  ["竞争可达性", "学历与经验门槛、技能覆盖、候选人证据强度和高竞争信号"],
  ["长期发展", "行业/技术成长信号、个人偏好场景、工作方式与长期风险"],
] as const;

export function OpportunityScorecard({
  opportunity,
}: OpportunityScorecardProps) {
  const assessment = opportunity?.assessment;
  if (!opportunity || !assessment) {
    return <section className="panel opportunity-scorecard scorecard-empty">
      <CircleAlert size={20} />
      <div>
        <strong>当前岗位没有可用的新版评分卡</strong>
        <small>评分可能缺失或已过期；重新同步岗位说明与岗位分析后会显示五项门槛。</small>
      </div>
    </section>;
  }
  const components = ["fit", "salary", "company", "competition", "longTerm"]
    .map((key) => [key, assessment.scorecard[key]] as const)
    .filter(([, value]) => Boolean(value));
  const reasons = [
    ...assessment.exclusionReasons,
    ...assessment.gateFailures,
  ].filter((value, index, values) => value && values.indexOf(value) === index);
  const effectiveScore = assessment.effectiveScore ?? opportunity.score ?? 0;
  const weightedScore = assessment.weightedScore
    ?? Math.min(100, effectiveScore + assessment.gatePenalty);
  const applicationLane = assessment.applicationLane ?? "hold";
  return <section className="panel opportunity-scorecard">
    <header className={`scorecard-decision decision-${assessment.gateState} lane-${applicationLane}`}>
      <span>
        {applicationLane === "stretch"
          ? <Target size={20} />
          : assessment.gateState === "pass"
          ? <ShieldCheck size={20} />
          : <CircleAlert size={20} />}
      </span>
      <div>
        <strong>{opportunity.company} · {opportunity.title}</strong>
        <small>
          <b className={`application-lane lane-${applicationLane}`}>
            投递策略：{laneLabels[applicationLane] || applicationLane}
          </b>
          评估门槛：{gateLabels[assessment.gateState] || assessment.gateState}
        </small>
        <small>{assessment.recommendation}</small>
      </div>
      <b>{effectiveScore}</b>
      <em>
        原始加权 {weightedScore} → 有效 {effectiveScore}
        {assessment.gatePenalty ? ` · 门槛扣 ${assessment.gatePenalty}` : ""}
      </em>
    </header>
    <details className="scorecard-method">
      <summary><strong>五项判断口径</strong><span>展开评分方法</span></summary>
      <div>
        {dimensionMethods.map(([label, detail]) => <span key={label}>
          <b>{label}</b>
          <small>{detail}</small>
        </span>)}
      </div>
      <p>权重只决定通过门槛后的综合排序；任何单项资料未知、低于及格线或跌破极低淘汰线，都会单独触发补充调查、扣分或排除。</p>
    </details>
    <div className="scorecard-components">
      {components.map(([key, item]) => <article
        key={key}
        className={`score-component component-${item.status}`}
      >
        <header>
          <span>{item.label}</span>
          <b>{item.score}</b>
        </header>
        <div className="score-track">
          <i style={{ width: `${item.score}%` }} />
          <span
            style={{ left: `${item.minimum}%` }}
            title={`及格线 ${item.minimum}`}
          />
        </div>
        <div className="score-threshold">
          <small>权重 {item.weight}%</small>
          <strong>及格 {item.minimum}</strong>
        </div>
        <ul>
          {item.factors.slice(0, 3).map((factor) => <li key={factor}>{factor}</li>)}
        </ul>
      </article>)}
    </div>
    <div className={`application-guidance guidance-${applicationLane}`}>
      <strong>
        {applicationLane === "stretch"
          ? "冲刺申请说明"
          : `投递策略：${laneLabels[applicationLane] || applicationLane}`}
      </strong>
      <p>
        {assessment.applicationLaneReasons?.length
          ? assessment.applicationLaneReasons.join("；")
          : "等待服务器生成投递策略理由。"}
      </p>
      {assessment.evidenceCompensationActions?.length
        ? <ol>
          {assessment.evidenceCompensationActions.map((action) => <li key={action}>{action}</li>)}
        </ol>
        : null}
    </div>
    <footer className="scorecard-rationale">
      <Target size={17} />
      <div>
        <strong>{reasons.length ? "当前阻断与扣分依据" : "当前判断依据完整"}</strong>
        <p>{reasons.length ? reasons.join("；") : assessment.explanation}</p>
      </div>
    </footer>
  </section>;
}
