import {
  AlertTriangle,
  BriefcaseBusiness,
  Building2,
  CheckCircle2,
  ChevronRight,
  CircleAlert,
  Clock3,
  FileSearch,
  FlaskConical,
  Gauge,
  LoaderCircle,
  RefreshCw,
  Route,
  ShieldCheck,
  Target,
  WalletCards,
  XCircle,
} from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import {
  loadCandidateOpportunityDecisionWorkspace,
} from "../api";
import type {
  CandidateCommuteAssessment,
  CandidateCompensationComponent,
  CandidateOpportunityDecisionWorkspace,
  CandidateOpportunityQueryItem,
} from "../api";
import { candidateOpportunityDecisionWorkspaceDemo } from "../candidate_opportunity_demo";
import type { WorkspaceSnapshot } from "../types";
import { CandidateRequirementIntelligencePanel } from "./candidate_requirement_intelligence_panel";

export type CandidateOpportunityDetailSection =
  | "summary"
  | "preference"
  | "compensation"
  | "commute"
  | "requirements"
  | "research"
  | "recruitment"
  | "sources"
  | "next_action";

const DETAIL_SECTIONS: Array<{
  value: CandidateOpportunityDetailSection;
  label: string;
}> = [
  { value: "summary", label: "决策摘要" },
  { value: "preference", label: "偏好与策略" },
  { value: "compensation", label: "薪酬" },
  { value: "commute", label: "通勤" },
  { value: "requirements", label: "岗位说明与要求" },
  { value: "research", label: "企业研究" },
  { value: "recruitment", label: "面试 / 笔试" },
  { value: "sources", label: "来源、冲突与未知" },
  { value: "next_action", label: "下一步" },
];

const APPLICATION_STAGE_LABELS: Record<string, string> = {
  discovered: "已发现",
  researching: "调研中",
  ready: "准备投递",
  applied: "已投递",
  hr_chat: "HR 沟通",
  written_test: "笔试",
  interview: "面试",
  offer: "Offer",
  rejected: "已拒绝",
  archived: "已归档",
};

const RESEARCH_STATE_LABELS: Record<string, string> = {
  missing: "研究缺失",
  partial: "部分研究",
  decision_ready: "研究可决策",
};

const WORKFLOW_STAGE_LABELS: Record<string, string> = {
  action_ready: "行动就绪",
  needs_job_detail: "待补岗位说明",
  review: "待复核",
  drafting: "正在准备材料",
  waiting: "等待后续",
  completed: "已完成",
  unknown: "未知",
};

const SCORE_DIMENSION_LABELS: Record<string, string> = {
  fit: "岗位匹配",
  salary: "薪资匹配",
  company: "公司质量",
  competition: "竞争强度",
  longTerm: "长期价值",
  long_term: "长期价值",
  commute: "通勤成本",
};

const RECRUITMENT_FIELD_LABELS: Record<string, string> = {
  interviewFormat: "面试形式",
  writtenTest: "笔试安排",
  writtenTestState: "笔试状态",
  interviewDifficulty: "面试难度",
  interviewTopics: "面试重点",
};

const LANE_LABELS: Record<string, string> = {
  primary: "主投",
  stretch: "冲刺",
  hold: "暂缓",
  excluded: "排除",
};

const SOURCE_FACT_TYPE_LABELS: Record<string, string> = {
  verified_fact: "已核实事实",
  reported_claim: "外部说法",
  model_inference: "模型推断",
  user_statement: "本人陈述",
};

function finiteNumber(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function recordValue(value: unknown): Record<string, unknown> {
  return value && typeof value === "object" && !Array.isArray(value)
    ? value as Record<string, unknown>
    : {};
}

function displayText(value: unknown, fallback = "未知") {
  if (value === null || value === undefined || value === "") return fallback;
  if (typeof value === "boolean") return value ? "是" : "否";
  if (typeof value === "string" || typeof value === "number") return String(value);
  return fallback;
}

function displayList(value: unknown): string[] {
  return Array.isArray(value)
    ? value.map((item) => displayText(item, "")).filter(Boolean)
    : [];
}

function displayRange(low: number | null, high: number | null, suffix: string) {
  if (low === null || high === null) return "未知";
  return low === high ? `${low}${suffix}` : `${low}–${high}${suffix}`;
}

function displayOpenRange(low: number | null, high: number | null, suffix: string) {
  if (low === null && high === null) return "未知";
  if (low !== null && high === null) return `≥ ${low}${suffix}`;
  if (low === null && high !== null) return `≤ ${high}${suffix}`;
  return displayRange(low, high, suffix);
}

function CandidateValueList({ values, empty }: { values: string[]; empty: string }) {
  if (!values.length) return <div className="opportunity-detail-empty"><CircleAlert size={17} /><span>{empty}</span></div>;
  return <ul className="opportunity-detail-list">{values.map((value, index) => <li key={`${value}_${index}`}>{value}</li>)}</ul>;
}

function CandidateBasis({ sections }: { sections: string[] }) {
  return <div className="opportunity-basis"><strong>查看依据</strong>{sections.length
    ? sections.map((section) => <span key={section}>{section}</span>)
    : <span>未知</span>}</div>;
}

function CandidateCompensationProjection({
  workspace,
}: {
  workspace: CandidateOpportunityDecisionWorkspace;
}) {
  const compensation = workspace.compensationAndConditions.compensation;
  const fixed = workspace.compensationAndConditions.fixedAnnualCash;
  const estimated = workspace.compensationAndConditions.estimatedTotalAnnualIncome;
  const projectionOwner = workspace.contractVersion.includes("demo") ? "演示投影夹具" : "服务端计算";
  const fixedKnown = fixed.state !== "unknown" && fixed.lowWan !== null && fixed.highWan !== null;
  const estimatedKnown = estimated.state !== "unknown" && estimated.lowWan !== null && estimated.highWan !== null;
  return <div className="opportunity-compensation-view">
    <div className="opportunity-compensation-pair">
      <article className="fixed-cash-card">
        <span>固定年现金</span>
        <strong>{fixedKnown ? displayRange(fixed.lowWan, fixed.highWan, " 万/年") : "未知"}</strong>
        <small>口径：{displayText(fixed.basis)} · {projectionOwner}</small>
      </article>
      <article className="estimated-income-card">
        <span>估算总年收入区间</span>
        <strong>{estimatedKnown ? displayRange(estimated.lowWan, estimated.highWan, " 万/年") : "未知"}</strong>
        <small>非保证收入 · 只包含有来源且可量化的现金项</small>
      </article>
    </div>
    <div className="opportunity-compensation-policy"><ShieldCheck size={17} /><span><strong>固定与估算分开</strong>未知绩效、股权和非现金福利不会被当作确定收入，也不会静默进入总额。</span></div>
    <section className="opportunity-component-section">
      <header><strong>组成项与溯源</strong><span>{compensation.components.length} 项</span></header>
      {compensation.components.length ? <div className="opportunity-component-grid">{compensation.components.map((component) => <CandidateCompensationComponentCard key={`${component.code}_${component.source.sourceId}`} component={component} />)}</div> : <div className="opportunity-detail-empty"><WalletCards size={18} /><span>没有有来源的额外薪酬组成项。</span></div>}
    </section>
    <section className="opportunity-source-lines">
      <header><strong>薪资基础来源</strong></header>
      {compensation.sources.length ? compensation.sources.map((source) => <article key={source.sourceId}><span>{source.origin || "未知来源"}</span><div><strong>{source.reference || source.sourceId}</strong><p>{source.excerpt || "来源原文未提供"}</p></div></article>) : <div className="opportunity-detail-empty"><AlertTriangle size={17} /><span>固定薪资来源未知，因此不应展示为确定收入。</span></div>}
    </section>
  </div>;
}

function CandidateCompensationComponentCard({ component }: { component: CandidateCompensationComponent }) {
  const range = component.annualCashRangeWan;
  return <article className={component.includedInEstimatedTotal ? "included" : "excluded"}>
    <header><strong>{component.label}</strong><em>{component.includedInEstimatedTotal ? "计入估算" : "不计入估算"}</em></header>
    <b>{range ? displayRange(range.low, range.high, " 万/年") : "金额未知"}</b>
    <small>{component.state} · {component.calculation}</small>
    <p><span>{component.source.origin || "未知来源"}</span>{component.source.excerpt || "无可展示来源摘录"}</p>
  </article>;
}

function CandidateCommuteDetail({ workspace }: { workspace: CandidateOpportunityDecisionWorkspace }) {
  const commuteContainer = recordValue(workspace.commute);
  const commute = recordValue(commuteContainer.commute) as Partial<CandidateCommuteAssessment>;
  const state = typeof commute.state === "string" ? commute.state : "unknown";
  const minutes = state === "route" ? recordValue(commute.oneWayMinutesRange) : {};
  const minuteLow = finiteNumber(minutes.min);
  const minuteHigh = finiteNumber(minutes.max);
  const straightLineKm = state === "straight_line" ? finiteNumber(commute.straightLineKm) : null;
  const annual = state === "route" ? recordValue(commute.annualCommuteHoursRange) : {};
  const annualLow = finiteNumber(annual.min);
  const annualHigh = finiteNumber(annual.max);
  const result = state === "route" && minuteLow !== null && minuteHigh !== null
    ? displayRange(minuteLow, minuteHigh, " 分钟/单程")
    : state === "straight_line" && straightLineKm !== null
      ? `${straightLineKm} 公里直线距离（不是路线）`
      : state === "administrative"
        ? "仅行政区匹配，通勤未知"
        : "通勤未知";
  return <div className="opportunity-commute-detail">
    <article className={`commute-state-${state}`}><Route size={22} /><div><span>通勤评估</span><strong>{result}</strong><small>提供方：{displayText(commute.providerName, "未配置")} · 置信度：{displayText(commute.confidence)}</small></div></article>
    {state !== "route" && <div className="opportunity-honest-unknown"><AlertTriangle size={17} /><span>当前没有真实路线结果，系统不会用行政区或直线距离编造分钟数。</span></div>}
    {state === "route" && annualLow !== null && annualHigh !== null && <div className="annual-commute-card"><Clock3 size={17} /><span>按已确认到岗天数估算：{displayRange(annualLow, annualHigh, " 小时/年")}</span></div>}
    <CandidateValueList values={displayList(commute.reasonCodes)} empty="当前没有更多通勤依据。" />
  </div>;
}

function CandidateSummary({ workspace }: { workspace: CandidateOpportunityDecisionWorkspace }) {
  const score = workspace.candidateFit.effectiveScore;
  const lane = workspace.applicationStrategy.lane;
  const scoreKeys = Array.from(new Set([
    ...Object.keys(workspace.applicationStrategy.thresholds || {}),
    ...Object.keys(workspace.candidateFit.scoreBreakdown || {}),
  ]));
  return <div className="opportunity-summary-view">
    <section className="opportunity-decision-hero">
      <span className={`lane-${lane}`}><Target size={24} /></span>
      <div><small>当前服务端决策</small><h3>{LANE_LABELS[lane] || displayText(workspace.decision.label || workspace.decision.code)}</h3><p>{workspace.decision.reasons.join("；") || workspace.candidateFit.recommendation || "未知"}</p></div>
      <strong>{score === null ? "未知" : score}</strong>
    </section>
    <div className="opportunity-stage-grid">
      <article><span>投递阶段</span><strong>{APPLICATION_STAGE_LABELS[workspace.stages.applicationStage] || displayText(workspace.stages.applicationStage)}</strong><small>来自投递流程</small></article>
      <article><span>研究状态</span><strong>{RESEARCH_STATE_LABELS[workspace.stages.researchState] || displayText(workspace.stages.researchState)}</strong><small>来自企业研究</small></article>
      <article><span>工作流阶段</span><strong>{WORKFLOW_STAGE_LABELS[workspace.stages.workflowStage] || "未知"}</strong><small>来自系统任务</small></article>
    </div>
    <section className="opportunity-score-breakdown">
      <header><strong>五维与门槛</strong><span>未知不是 0 分，也不是通过</span></header>
      <div>{scoreKeys.map((key) => {
        const value = workspace.candidateFit.scoreBreakdown?.[key] ?? null;
        const threshold = finiteNumber(workspace.applicationStrategy.thresholds[key]);
        return <article key={key}><span>{SCORE_DIMENSION_LABELS[key] || "其他维度"}</span><strong>{finiteNumber(value) ?? "未知"}</strong><small>及格线 {threshold ?? "未知"} · 极低线 {workspace.applicationStrategy.criticalFloor ?? "未知"}</small></article>;
      })}</div>
      {!scoreKeys.length && <div className="opportunity-detail-empty"><Gauge size={18} /><span>评分卡和阈值未知；不会显示为 0 或通过。</span></div>}
    </section>
    <section className="opportunity-score-factors"><header><strong>服务端评分因素</strong><span>事实、差距与解释均来自决策工作区</span></header><div>
      <article><strong>岗位说明与画像文本命中</strong><CandidateValueList values={workspace.candidateFit.matchedSkills} empty="文本命中项未知。" /></article>
      <article><strong>可核验证据技能</strong><CandidateValueList values={workspace.candidateFit.verifiedMatchedSkills || []} empty="暂无已确认的技能证据。" /></article>
      <article><strong>仅声明待补证据</strong><CandidateValueList values={workspace.candidateFit.evidenceGapSkills || []} empty="暂无仅声明待补证据项。" /></article>
      <article><strong>可快速补齐</strong><CandidateValueList values={workspace.candidateFit.quickLearnGaps} empty="快速补齐项未知。" /></article>
      <article><strong>阻断差距</strong><CandidateValueList values={workspace.candidateFit.blockingGaps} empty="没有已识别阻断差距；不等于没有未知。" /></article>
      <article><strong>面试重点</strong><CandidateValueList values={workspace.candidateFit.interviewFocus} empty="面试重点未知。" /></article>
    </div><p><strong>服务端解释：</strong>{workspace.candidateFit.explanation || workspace.candidateFit.recommendation || "未知"}</p></section>
    <CandidateBasis sections={workspace.decision.viewBasis.sections} />
  </div>;
}

function CandidatePreferenceAndStrategy({
  workspace,
  item,
}: {
  workspace: CandidateOpportunityDecisionWorkspace;
  item: CandidateOpportunityQueryItem;
}) {
  const preferences = workspace.candidatePreferences;
  const hardConstraints = recordValue(preferences.hardConstraints);
  const salary = recordValue(preferences.salary);
  const commutePreference = recordValue(preferences.commutePreference);
  const recruitmentPreference = recordValue(preferences.recruitmentProcessPreference);
  const targetSalaryMinimum = finiteNumber(salary.targetMinimumMonthlyK);
  const targetSalaryMaximum = finiteNumber(salary.targetMaximumMonthlyK);
  const salaryTarget = targetSalaryMinimum === null && targetSalaryMaximum === null
    ? "未知"
    : displayOpenRange(targetSalaryMinimum, targetSalaryMaximum, "K/月");
  const travelEvidence = workspace.compensationAndConditions.travelRequirements
    .map((value) => displayText(value.summary || value.title || value.category, ""))
    .filter(Boolean);
  const commuteState = recordValue(workspace.commute.commute).state;
  return <div className="opportunity-preference-view">
    <div className="opportunity-preference-columns">
      <section><header><BriefcaseBusiness size={18} /><strong>偏好判断</strong></header><dl>
        <div><dt>目标岗位</dt><dd>{displayList(preferences.targetRoles).join("、") || "未知"}</dd></div>
        <div><dt>意向城市</dt><dd>{displayList(preferences.preferredCities).join("、") || "未知"}</dd></div>
        <div><dt>行业</dt><dd>{displayList(preferences.preferredIndustries).join("、") || "未知"}</dd></div>
        <div><dt>工作场景</dt><dd>{displayList(preferences.preferredWorkScenarios).join("、") || "未知"}</dd></div>
        <div><dt>公司阶段</dt><dd>{displayList(preferences.preferredCompanyStages).join("、") || "未知"}</dd></div>
        <div><dt>用工类型</dt><dd>{displayList(preferences.preferredEmploymentTypes).join("、") || "未知"}</dd></div>
        <div><dt>办公方式</dt><dd>{displayList(preferences.preferredWorkModes).join("、") || "未知"}</dd></div>
        <div><dt>作息</dt><dd>{displayList(preferences.acceptableWorkSchedules).join("、") || "未知"}</dd></div>
        <div><dt>核心薪资目标</dt><dd>{salaryTarget}</dd></div>
        <div><dt>通勤上限</dt><dd>{displayText(commutePreference.maxOneWayMinutes, "未知")} {finiteNumber(commutePreference.maxOneWayMinutes) === null ? "" : "分钟/单程"}</dd></div>
        <div><dt>招聘流程</dt><dd>面试 {displayList(recruitmentPreference.interviewModes).join("、") || "未知"} · 笔试 {recruitmentPreference.acceptsWrittenTest === null || recruitmentPreference.acceptsWrittenTest === undefined ? "未知" : recruitmentPreference.acceptsWrittenTest ? "接受" : "不接受"}</dd></div>
        <div><dt>个人硬约束</dt><dd>{displayText(hardConstraints.personalConstraints)}</dd></div>
      </dl><CandidateBasis sections={workspace.decision.viewBasis.sections} /></section>
      <section><header><Target size={18} /><strong>投递策略</strong></header><div className={`opportunity-lane-callout lane-${workspace.applicationStrategy.lane}`}><b>{LANE_LABELS[workspace.applicationStrategy.lane] || workspace.applicationStrategy.lane}</b><p>{workspace.applicationStrategy.reasons.join("；") || "未知"}</p></div><dl>
        <div><dt>门槛扣分</dt><dd>{workspace.applicationStrategy.gatePenalty}</dd></div>
        <div><dt>硬约束被覆盖</dt><dd>{workspace.applicationStrategy.hardConstraintsOverridden ? "异常：是" : "否"}</dd></div>
        <div><dt>冲刺政策</dt><dd>{workspace.applicationStrategy.stretch.allowed ? "允许 1–3 年经验差距的逐岗位人工复核" : "不满足冲刺例外"}</dd></div>
      </dl><CandidateValueList values={workspace.applicationStrategy.evidenceCompensationActions} empty="暂无证据补位动作。" /><CandidateBasis sections={workspace.applicationStrategy.viewBasis.sections} /></section>
    </div>
    <section className="opportunity-condition-comparison"><header><strong>岗位条件交叉检查</strong><span>岗位事实与候选人偏好分栏，不把未知当作符合</span></header><div>
      <article><span>固定 / 估算年收入</span><strong>{displayRange(item.compensation.fixedAnnualCash.lowWan, item.compensation.fixedAnnualCash.highWan, "万/年")} / {displayRange(item.compensation.estimatedTotalAnnualIncome.lowWan, item.compensation.estimatedTotalAnnualIncome.highWan, "万/年")}</strong></article>
      <article><span>公司阶段 / 行业</span><strong>{item.companyStage || "未知"} / {item.industry || "未知"}</strong></article>
      <article><span>办公 / 用工 / 作息</span><strong>{item.workMode || "未知"} / {item.employmentType || "未知"} / {item.workSchedule || "未知"}</strong></article>
      <article><span>招聘 / 用工关系</span><strong>{item.hiringRelationship.label} / 置信度 {item.hiringRelationship.confidence}%</strong></article>
      <article><span>出差</span><strong>{item.travelState || travelEvidence.join("、") || "未知"}</strong></article>
      <article><span>通勤评估</span><strong>{displayText(commuteState)}</strong></article>
      <article><span>面试 / 笔试</span><strong>{item.interviewFormat || "未知"} / {item.writtenTestState || "未知"}</strong></article>
    </div></section>
    <section className="opportunity-review-gate"><header><strong>用工主体核验</strong><span>{item.hiringRelationship.requiresManualReview ? "自动投递已暂停，需人工确认" : item.hiringRelationship.type === "direct_hire" ? "已识别为直聘" : "证据不足，暂不作派遣判断"}</span></header><dl>
      <div><dt>劳动合同主体</dt><dd>{item.hiringRelationship.contractEntity || "未知"}</dd></div>
      <div><dt>实际工作单位</dt><dd>{item.hiringRelationship.worksiteEntity || "未知"}</dd></div>
    </dl><CandidateValueList values={item.hiringRelationship.signals} empty="未识别到足够的第三方用工证据。" />{item.hiringRelationship.verificationQuestions.length > 0 && <><strong>建议向招聘方确认</strong><CandidateValueList values={item.hiringRelationship.verificationQuestions} empty="暂无。" /></>}</section>
  </div>;
}

function CandidateRequirementDetail({
  workspace,
  item,
  live,
}: {
  workspace: CandidateOpportunityDecisionWorkspace;
  item: CandidateOpportunityQueryItem;
  live: boolean;
}) {
  const items = workspace.requirements.items;
  const source = recordValue(workspace.jobDescriptionAndRequirements.source);
  const sourceKnown = Object.values(source).some((value) => typeof value === "string" && value.trim());
  return <div className="opportunity-requirement-view">
    <section><header><strong>岗位说明原文与职责</strong><span>{sourceKnown ? "有来源" : "来源未知"}</span></header><p className="opportunity-long-copy">{workspace.jobDescriptionAndRequirements.jdText || "岗位说明未提供，不能猜测岗位要求。"}</p>{workspace.jobDescriptionAndRequirements.roleResponsibilities && <p className="opportunity-long-copy secondary-copy">{workspace.jobDescriptionAndRequirements.roleResponsibilities}</p>}</section>
    <section><header><strong>结构化要求</strong><span>{workspace.requirements.count} 项</span></header>{items.length ? <div className="opportunity-requirement-list">{items.map((item, index) => <article key={displayText(item.requirementId, String(index))}><span>{displayText(item.category)}</span><div><strong>{displayText(item.canonicalName || item.requirement_text)}</strong><p>{displayText(item.requirementText || item.requirement_text)}</p><small>重要性 {displayText(item.importance)} · 可学习性 {displayText(item.learnability)} · 来源 {displayText(item.sourceKind || item.source_kind)}</small></div></article>)}</div> : <div className="opportunity-detail-empty"><FileSearch size={18} /><span>结构化要求未知；不会当作没有要求。</span></div>}<p className="mapping-rule">{workspace.requirements.mappingRule}</p></section>
    <CandidateRequirementIntelligencePanel item={item} live={live} />
  </div>;
}

function CandidateResearchDetail({
  workspace,
  item,
  onOpenCompany360,
}: {
  workspace: CandidateOpportunityDecisionWorkspace;
  item: CandidateOpportunityQueryItem;
  onOpenCompany360: (item: CandidateOpportunityQueryItem) => void;
}) {
  const verifiedRisks = workspace.research.verifiedNegativeRisks.map((item) => displayText(item.summary || item.title || item.category));
  const reportedRisks = workspace.research.reportedNegativeRisks.map((item) => displayText(item.summary || item.title || item.category));
  return <div className="opportunity-research-view">
    <section className="opportunity-company-360-entry"><header><Building2 size={18} /><strong>企业一页式档案</strong></header><p>从主体核验、8 个研究维度和 16 个主题，继续查看该公司岗位、求职决策与行动资料。</p><button className="primary" type="button" onClick={() => onOpenCompany360(item)}>打开公司全景 <ChevronRight size={15} /></button></section>
    <div className="opportunity-research-metrics"><article><span>证据数</span><strong>{workspace.research.evidenceCount}</strong></article><article><span>核实覆盖率</span><strong>{workspace.research.verifiedCoveragePercent}%</strong></article><article><span>待研究核心项</span><strong>{workspace.research.missingVerifiedCoreCategories.length}</strong></article></div>
    <section><header><ShieldCheck size={17} /><strong>已核实风险</strong></header><CandidateValueList values={verifiedRisks} empty="没有已核实负面风险；这不等于没有风险。" /></section>
    <section><header><AlertTriangle size={17} /><strong>仅报告、待交叉验证</strong></header><CandidateValueList values={reportedRisks} empty="暂无仅报告风险。" /></section>
    <section><header><FlaskConical size={17} /><strong>下一轮研究</strong></header><CandidateValueList values={workspace.research.nextResearchCategories} empty="没有生成下一轮研究分类。" /></section>
  </div>;
}

function CandidateRecruitmentDetail({ workspace }: { workspace: CandidateOpportunityDecisionWorkspace }) {
  const candidate = workspace.recruitmentProcess.candidatePreference;
  const job = workspace.recruitmentProcess.job;
  return <div className="opportunity-recruitment-view">
    <section><header><strong>候选人流程偏好</strong></header>{candidate ? <dl><div><dt>面试方式</dt><dd>{candidate.interviewModes.join("、") || "未知"}</dd></div><div><dt>轮数上限</dt><dd>{candidate.maxInterviewRounds || "未知"}</dd></div><div><dt>接受笔试</dt><dd>{candidate.acceptsWrittenTest === null ? "未知" : candidate.acceptsWrittenTest ? "接受" : "不接受"}</dd></div><div><dt>作业预算</dt><dd>{candidate.acceptsWrittenTest === true ? `${candidate.takeHomeMaxMinutes} 分钟` : "不适用 / 未知"}</dd></div><div><dt>现场出行</dt><dd>{candidate.onsiteTravelWillingness || "未知"}</dd></div></dl> : <div className="opportunity-detail-empty"><CircleAlert size={17} /><span>招聘流程偏好尚未设置。</span></div>}</section>
    <section><header><strong>岗位披露流程</strong></header><dl>{Object.entries(job).map(([key, value]) => <div key={key}><dt>{RECRUITMENT_FIELD_LABELS[key] || "其他安排"}</dt><dd>{displayText(value)}</dd></div>)}</dl></section>
  </div>;
}

function CandidateSourcesDetail({ workspace }: { workspace: CandidateOpportunityDecisionWorkspace }) {
  const conflicts = workspace.conflictsAndUnknowns.conflicts.map((value) => displayText(value));
  const unknowns = workspace.conflictsAndUnknowns.unknowns.map((item) => `${displayText(item.code)}：${displayText(item.reason)}`);
  return <div className="opportunity-sources-view">
    <section><header><strong>统一来源</strong><span>{workspace.sources.length} 条</span></header>{workspace.sources.length ? workspace.sources.map((source) => <article key={source.sourceId}><span>{source.origin || "来源未知"}</span><div><strong>{source.title || source.reference || source.sourceId}</strong><p>{source.reference}</p><small>{SOURCE_FACT_TYPE_LABELS[source.claimType || ""] || source.claimType || "事实类型未标注"}</small></div></article>) : <div className="opportunity-detail-empty"><AlertTriangle size={17} /><span>没有可追溯来源。</span></div>}</section>
    <section><header><strong>冲突</strong></header><CandidateValueList values={conflicts} empty="当前没有已记录冲突。" /></section>
    <section><header><strong>未知项</strong></header><CandidateValueList values={unknowns} empty="当前没有显式未知项。" /></section>
  </div>;
}

function CandidateNextActionDetail({ workspace }: { workspace: CandidateOpportunityDecisionWorkspace }) {
  const action = workspace.nextAction;
  return <div className="opportunity-next-action-view">
    <article className={action.executable ? "executable" : "blocked"}><span>{action.executable ? <CheckCircle2 size={23} /> : <AlertTriangle size={23} />}</span><div><small>服务端生成的下一步</small><h3>{action.label || "未知"}</h3><p>{action.reason || "生成原因未知"}</p></div></article>
    <dl><div><dt>动作代码</dt><dd>{action.code || "未知"}</dd></div><div><dt>执行类型</dt><dd>{action.executionKind || "未知"}</dd></div><div><dt>生成原因</dt><dd>{action.generatedBecause || "未知"}</dd></div><div><dt>外部副作用</dt><dd>{action.externalSideEffect ? "异常：存在" : "无"}</dd></div></dl>
    <section><header><strong>仍缺数据</strong></header><CandidateValueList values={action.missingData} empty="没有额外缺失数据。" /></section>
    <div className="opportunity-review-gate"><ShieldCheck size={18} /><span>详情抽屉只读；任何外部投递或消息仍需独立审核流程。</span></div>
  </div>;
}

export function CandidateOpportunityDetailDrawer({
  item,
  initialSection,
  live,
  snapshot,
  onOpenCompany360,
  onClose,
}: {
  item: CandidateOpportunityQueryItem;
  initialSection: CandidateOpportunityDetailSection;
  live: boolean;
  snapshot: WorkspaceSnapshot;
  onOpenCompany360: (item: CandidateOpportunityQueryItem) => void;
  onClose: () => void;
}) {
  const [activeSection, setActiveSection] = useState(initialSection);
  const [loadState, setLoadState] = useState<"loading" | "ready" | "error">("loading");
  const [workspace, setWorkspace] = useState<CandidateOpportunityDecisionWorkspace | null>(null);
  const [reloadToken, setReloadToken] = useState(0);
  const dialogRef = useRef<HTMLElement>(null);
  const closeRef = useRef<HTMLButtonElement>(null);
  const onCloseRef = useRef(onClose);

  useEffect(() => { onCloseRef.current = onClose; }, [onClose]);

  useEffect(() => {
    const abortController = new AbortController();
    setLoadState("loading");
    setWorkspace(null);
    const load = async () => {
      try {
        const value = live
          ? await loadCandidateOpportunityDecisionWorkspace(item.opportunityId, abortController.signal)
          : candidateOpportunityDecisionWorkspaceDemo(snapshot, item);
        if (abortController.signal.aborted) return;
        setWorkspace(value);
        setLoadState("ready");
      } catch {
        if (abortController.signal.aborted) return;
        setLoadState("error");
      }
    };
    void load();
    return () => abortController.abort();
  }, [item, live, snapshot, reloadToken]);

  useEffect(() => {
    const previouslyFocused = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    closeRef.current?.focus();
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        onCloseRef.current();
        return;
      }
      if (event.key !== "Tab" || !dialogRef.current) return;
      const focusable = Array.from(dialogRef.current.querySelectorAll<HTMLElement>('button:not([disabled]), a[href], input:not([disabled]), select:not([disabled]), [tabindex]:not([tabindex="-1"])')).filter((element) => element.offsetParent !== null);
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
      document.body.style.overflow = previousOverflow;
      previouslyFocused?.focus();
    };
  }, []);

  const stages = workspace?.stages;
  const sectionContent = useMemo(() => {
    if (!workspace) return null;
    if (activeSection === "summary") return <CandidateSummary workspace={workspace} />;
    if (activeSection === "preference") return <CandidatePreferenceAndStrategy workspace={workspace} item={item} />;
    if (activeSection === "compensation") return <CandidateCompensationProjection workspace={workspace} />;
    if (activeSection === "commute") return <CandidateCommuteDetail workspace={workspace} />;
    if (activeSection === "requirements") return <CandidateRequirementDetail workspace={workspace} item={item} live={live} />;
    if (activeSection === "research") return <CandidateResearchDetail workspace={workspace} item={item} onOpenCompany360={onOpenCompany360} />;
    if (activeSection === "recruitment") return <CandidateRecruitmentDetail workspace={workspace} />;
    if (activeSection === "sources") return <CandidateSourcesDetail workspace={workspace} />;
    return <CandidateNextActionDetail workspace={workspace} />;
  }, [activeSection, item, live, onOpenCompany360, workspace]);

  return <div className="opportunity-detail-backdrop" onMouseDown={(event) => { if (event.target === event.currentTarget) onClose(); }}>
    <section ref={dialogRef} className="opportunity-detail-drawer" role="dialog" aria-modal="true" aria-labelledby="opportunity-detail-title">
      <header className="opportunity-detail-header">
        <div className="opportunity-detail-logo"><Building2 size={22} /></div>
        <div><span>岗位决策工作区</span><h2 id="opportunity-detail-title">{item.companyName} · {item.jobTitle}</h2><p>{item.city || "地点未知"} · {item.salaryText || "薪资未知"}</p></div>
        <button ref={closeRef} className="drawer-close" type="button" aria-label="关闭岗位详情抽屉" onClick={onClose}><XCircle size={21} /></button>
      </header>
      <div className="opportunity-stage-strip" aria-label="岗位三阶段">
        <span><b>投递</b>{stages ? APPLICATION_STAGE_LABELS[stages.applicationStage] || "未知" : "加载中"}</span>
        <span><b>研究</b>{stages ? RESEARCH_STATE_LABELS[stages.researchState] || "未知" : "加载中"}</span>
        <span><b>工作流</b>{stages ? WORKFLOW_STAGE_LABELS[stages.workflowStage] || "未知" : "加载中"}</span>
      </div>
      <div className="opportunity-detail-tabs" role="tablist" aria-label="岗位详情分区">
        {DETAIL_SECTIONS.map((section) => <button key={section.value} type="button" role="tab" aria-selected={activeSection === section.value} tabIndex={activeSection === section.value ? 0 : -1} className={activeSection === section.value ? "active" : ""} onClick={() => setActiveSection(section.value)}>{section.label}</button>)}
      </div>
      <div className="opportunity-detail-body">
        {loadState === "loading" && <div className="opportunity-detail-state" role="status"><LoaderCircle className="spin" size={24} /><strong>正在按需加载岗位依据…</strong><p>列表只保留摘要；详情在打开抽屉后才读取。</p></div>}
        {loadState === "error" && <div className="opportunity-detail-state error" role="alert"><AlertTriangle size={24} /><strong>岗位详情加载失败</strong><p>未用演示数据替代真实数据，也没有改变岗位状态。</p><button className="secondary" type="button" onClick={() => setReloadToken((value) => value + 1)}><RefreshCw size={15} />重试</button></div>}
        {loadState === "ready" && workspace && <div role="tabpanel" className="opportunity-detail-panel">{sectionContent}</div>}
      </div>
      <footer className="opportunity-detail-footer"><span><ShieldCheck size={15} />只读决策工作区 · 指纹 {workspace?.dossierFingerprint?.slice(0, 12) || "加载中"}</span><button className="secondary" type="button" onClick={onClose}>关闭<ChevronRight size={15} /></button></footer>
    </section>
  </div>;
}
