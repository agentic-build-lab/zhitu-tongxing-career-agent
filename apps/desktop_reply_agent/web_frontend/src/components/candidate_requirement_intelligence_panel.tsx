import {
  AlertTriangle,
  BookOpenCheck,
  BrainCircuit,
  CheckCircle2,
  CircleAlert,
  FileQuestion,
  GraduationCap,
  LoaderCircle,
  RefreshCw,
  ShieldCheck,
  Sparkles,
  Target,
} from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import type { ReactNode } from "react";
import {
  loadCandidateRequirementIntelligenceWorkspace,
  loadCandidateRequirementMarketWorkspace,
} from "../api";
import type {
  CandidateOpportunityQueryItem,
  CandidateRequirementCategory,
  CandidateRequirementIntelligenceItem,
  CandidateRequirementIntelligenceWorkspace,
  CandidateRequirementMarketStatistic,
  CandidateRequirementMarketWorkspace,
} from "../api";
import { candidateRequirementIntelligenceDemo } from "../candidate_requirement_intelligence_demo";

const NECESSITY_LABELS: Record<string, string> = {
  required: "必需",
  preferred: "优先 / 加分",
  descriptive: "描述性信息",
};

const SOURCE_LABELS: Record<string, string> = {
  jd: "岗位说明",
  hr_chat: "HR 补充",
  research: "企业研究",
  manual: "本人录入",
  model: "模型推断",
};

const COMPARISON_LABELS: Record<string, string> = {
  confirmed_mastery: "已确认掌握",
  declared_only: "只有声明",
  weak_evidence: "证据较弱",
  not_mastered: "尚未掌握",
  not_quickly_learnable: "不可快速补齐",
};

const CAPABILITY_CATEGORIES = new Set<CandidateRequirementCategory>([
  "required_skill",
  "preferred_skill",
  "language",
  "certificate",
  "soft_skill",
]);

const CONSTRAINT_CATEGORIES = new Set<CandidateRequirementCategory>([
  "education",
  "major",
  "experience_years",
  "work_condition",
]);

function dateText(value: string | null | undefined) {
  if (!value) return "样本日期未知";
  const parsed = new Date(value);
  return Number.isNaN(parsed.getTime())
    ? value
    : new Intl.DateTimeFormat("zh-CN", { year: "numeric", month: "2-digit", day: "2-digit" }).format(parsed);
}

function requirementNames(
  references: string[],
  itemsById: Map<string, CandidateRequirementIntelligenceItem>,
) {
  return references
    .map((reference) => itemsById.get(reference)?.canonicalName || "")
    .filter(Boolean);
}

function RequirementQuestionCard({
  icon,
  title,
  subtitle,
  values,
}: {
  icon: ReactNode;
  title: string;
  subtitle: string;
  values: string[];
}) {
  return <article className="requirement-question-card">
    <header><span>{icon}</span><div><strong>{title}</strong><small>{subtitle}</small></div></header>
    {values.length
      ? <ul>{values.slice(0, 6).map((value) => <li key={value}>{value}</li>)}</ul>
      : <p><CircleAlert size={15} />尚无可靠信息，不能按“没有要求”处理。</p>}
  </article>;
}

function RequirementItemCard({
  item,
  learningAction,
}: {
  item: CandidateRequirementIntelligenceItem;
  learningAction?: Record<string, unknown>;
}) {
  const comparison = item.candidateComparison;
  const market = item.marketContext?.[0];
  return <article className={`requirement-intelligence-item comparison-${comparison?.state || "unknown"}`}>
    <header>
      <div><strong>{item.canonicalName || item.originalText || "未命名要求"}</strong><small>{item.originalText || "原文未知"}</small></div>
      <span>{NECESSITY_LABELS[item.necessity] || item.necessity}</span>
    </header>
    <div className="requirement-intelligence-meta">
      <span>来源：{SOURCE_LABELS[item.sourceKind] || item.sourceKind || "未知"}</span>
      <span>置信度：{item.confidence}%</span>
      <span>{item.derived ? "结构化派生" : "台账原项"}</span>
      {item.capturedAt && <span>采样：{dateText(item.capturedAt)}</span>}
    </div>
    <div className="requirement-candidate-comparison">
      <b>{comparison ? COMPARISON_LABELS[comparison.state] || comparison.label : "不适用 / 未比较"}</b>
      <small>{comparison?.basis || "该分类不直接判断掌握状态"}</small>
    </div>
    {item.hardConstraint
      ? <div className="requirement-hard-constraint"><ShieldCheck size={15} /><span>硬约束：不会伪装成短期学习任务，只能核实、解释或作为阻断差距。</span></div>
      : learningAction
        ? <div className="requirement-learning-proposal"><BookOpenCheck size={15} /><span>学习建议草稿：{String(learningAction.actionType || "待本人复核")}</span></div>
        : null}
    {market && <div className="requirement-market-context">
      <span>{market.classification === "market_common" ? "市场共性" : "样本不足"}</span>
      <small>{market.jobCount} 个去重岗位 · {market.companyCount} 个去重公司 · 岗位覆盖 {market.jobCoveragePercent}%</small>
    </div>}
  </article>;
}

function MarketStatisticsGroup({
  title,
  description,
  statistics,
}: {
  title: string;
  description: string;
  statistics: CandidateRequirementMarketStatistic[];
}) {
  return <section className="requirement-market-group">
    <header><div><strong>{title}</strong><small>{description}</small></div><span>{statistics.length} 项</span></header>
    {statistics.length
      ? <div className="requirement-market-statistics">{statistics.slice(0, 12).map((statistic) => <article key={statistic.signalId}>
          <div><strong>{statistic.canonicalName}</strong><small>{statistic.categoryLabel}</small></div>
          <b>{statistic.jobCoveragePercent}%</b>
          <p>{statistic.jobCount} 个岗位 / {statistic.companyCount} 个公司</p>
          <div className="requirement-market-bar"><i style={{ width: `${Math.max(2, Math.min(100, statistic.jobCoveragePercent))}%` }} /></div>
          <small>必需 {statistic.requiredJobCount} · 优先 {statistic.preferredJobCount} · 描述 {statistic.descriptiveJobCount}</small>
          <small>来源 {statistic.sourceKinds.join("、") || "未知"} · {dateText(statistic.sampleWindow.from)}—{dateText(statistic.sampleWindow.to)}</small>
        </article>)}</div>
      : <div className="requirement-intelligence-empty"><CircleAlert size={17} /><span>当前样本没有这一统计口径。</span></div>}
  </section>;
}

function RequirementIntelligenceContent({
  workspace,
  market,
}: {
  workspace: CandidateRequirementIntelligenceWorkspace;
  market: CandidateRequirementMarketWorkspace;
}) {
  const itemsById = useMemo(
    () => new Map(workspace.jobPanel.requirements.map((item) => [item.requirementId, item])),
    [workspace],
  );
  const questions = workspace.jobPanel.questionsAnswered;
  const actions = Array.isArray(workspace.consumerViews.learning?.actions)
    ? workspace.consumerViews.learning?.actions || []
    : [];
  const actionsByRequirement = new Map(
    actions.map((action) => [String(action.requirementId || ""), action]),
  );
  const capabilityStatistics = market.statistics.filter((item) => CAPABILITY_CATEGORIES.has(item.category));
  const constraintStatistics = market.statistics.filter((item) => CONSTRAINT_CATEGORIES.has(item.category));
  const processStatistics = market.statistics.filter((item) => !CAPABILITY_CATEGORIES.has(item.category) && !CONSTRAINT_CATEGORIES.has(item.category));
  const specificity = workspace.companyPanel.specificity;
  return <div className="requirement-intelligence-content">
    <section className="requirement-intelligence-policy"><BrainCircuit size={20} /><div><strong>同一份结构化要求，供公司全景、面试与学习复用</strong><p>岗位说明、招聘方补充和企业研究只描述岗位；不会写成候选人经历。市场频次按去重岗位和去重公司分别统计。</p></div></section>

    <div className="requirement-question-grid" aria-label="岗位要求四问">
      <RequirementQuestionCard icon={<Target size={18} />} title="入职后做什么" subtitle="职责，不等于候选人经历" values={requirementNames(questions.postHireResponsibilities, itemsById)} />
      <RequirementQuestionCard icon={<CheckCircle2 size={18} />} title="企业要求会什么" subtitle="必需、优先与描述性信息分开" values={requirementNames(questions.requiredCapabilities, itemsById)} />
      <RequirementQuestionCard icon={<FileQuestion size={18} />} title="面试可能问什么" subtitle="岗位要求与流程信号" values={requirementNames(questions.possibleInterviewTopics, itemsById)} />
      <RequirementQuestionCard icon={<BookOpenCheck size={18} />} title="我缺什么" subtitle="硬约束不会伪装成学习任务" values={requirementNames(questions.candidateGaps, itemsById)} />
    </div>

    <section className="requirement-category-section">
      <header><div><strong>逐岗位 14 类要求</strong><small>空分类保留为“未知”，不从相邻分类推断。</small></div><span>{workspace.jobPanel.requirementCount} 条</span></header>
      <div className="requirement-category-grid">{workspace.jobPanel.sections.map((section) => <article key={section.category} className={section.informationState === "known" ? "known" : "unknown"}>
        <header><strong>{section.label}</strong><span>{section.count || "未知"}</span></header>
        {section.items.length
          ? <div>{section.items.map((item) => <RequirementItemCard key={item.requirementId} item={item} learningAction={actionsByRequirement.get(item.requirementId)} />)}</div>
          : <p>尚无可靠信息</p>}
      </article>)}</div>
    </section>

    <section className="requirement-specificity-section">
      <header><div><strong>市场共性 vs 公司特异性</strong><small>{specificity.reason}</small></div><span>{specificity.state === "available" ? "主体已核实" : "主体未核实"}</span></header>
      <div>
        <article><strong>市场共性</strong>{specificity.marketCommonSignals.length ? <ul>{specificity.marketCommonSignals.slice(0, 10).map((item) => <li key={item.signalId}>{item.canonicalName}<small>{item.jobCount} 岗位 / {item.companyCount} 公司</small></li>)}</ul> : <p>样本尚不足以形成市场共性。</p>}</article>
        <article><strong>公司特异性</strong>{specificity.companySpecificSignals.length ? <ul>{specificity.companySpecificSignals.slice(0, 10).map((item) => <li key={item.signalId}>{item.canonicalName}<small>{item.categoryLabel}</small></li>)}</ul> : <p>{specificity.state === "identity_unverified" ? "主体未核实，禁止按同名公司归并。" : "当前没有可靠的公司特异信号。"}</p>}</article>
      </div>
    </section>

    <section className="requirement-market-overview">
      <header><div><strong>市场样本与覆盖</strong><small>{market.identity.deduplicationPolicy}</small></div><span>{market.coverage.jobCoveragePercent}% 结构化覆盖</span></header>
      <div className="requirement-market-metrics">
        <article><span>去重岗位</span><strong>{market.coverage.eligibleJobCount}</strong><small>{market.coverage.jobsWithStructuredRequirements} 个已有结构化要求</small></article>
        <article><span>去重公司样本</span><strong>{market.coverage.deduplicatedCompanySampleCount}</strong><small>未核实主体不按名称合并</small></article>
        <article><span>样本窗口</span><strong>{dateText(market.sampleWindow.from)}</strong><small>截至 {dateText(market.sampleWindow.to)}</small></article>
        <article><span>信号数</span><strong>{market.coverage.returnedSignalCount}</strong><small>{market.coverage.truncated ? "结果已截断" : "结果完整"}</small></article>
      </div>
      <MarketStatisticsGroup title="技能与能力统计" description="技能、语言、证书、软技能共用能力口径。" statistics={capabilityStatistics} />
      <MarketStatisticsGroup title="学历 / 专业 / 年限 / 工作条件" description="硬条件单独统计，绝不与技能频率混算。" statistics={constraintStatistics} />
      <MarketStatisticsGroup title="职责与招聘流程" description="职责主题、面试、笔试、HR 补充分开呈现。" statistics={processStatistics} />
    </section>

    <footer className="requirement-intelligence-safety"><ShieldCheck size={16} /><span>只读情报 · 无外部搜索 · 无外部写入 · 学习建议仅为草稿，不会自动激活。</span></footer>
  </div>;
}

export function CandidateRequirementIntelligencePanel({
  item,
  live,
}: {
  item: CandidateOpportunityQueryItem;
  live: boolean;
}) {
  const [state, setState] = useState<"loading" | "ready" | "error">("loading");
  const [workspace, setWorkspace] = useState<CandidateRequirementIntelligenceWorkspace | null>(null);
  const [market, setMarket] = useState<CandidateRequirementMarketWorkspace | null>(null);
  const [reloadToken, setReloadToken] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    setState("loading");
    setWorkspace(null);
    setMarket(null);
    const load = async () => {
      try {
        if (live) {
          const [jobValue, marketValue] = await Promise.all([
            loadCandidateRequirementIntelligenceWorkspace(item.opportunityId, controller.signal),
            loadCandidateRequirementMarketWorkspace(100, controller.signal),
          ]);
          if (controller.signal.aborted) return;
          setWorkspace(jobValue);
          setMarket(marketValue);
        } else {
          const demo = candidateRequirementIntelligenceDemo(item);
          setWorkspace(demo);
          setMarket(demo.market);
        }
        setState("ready");
      } catch {
        if (!controller.signal.aborted) setState("error");
      }
    };
    void load();
    return () => controller.abort();
  }, [item, live, reloadToken]);

  return <section className="requirement-intelligence-panel" aria-busy={state === "loading"}>
    <header className="requirement-intelligence-header"><div><Sparkles size={19} /><span><strong>企业要求情报</strong><small>岗位、公司与市场三层口径</small></span></div>{state === "ready" && <b>已连接</b>}</header>
    {state === "loading" && <div className="requirement-intelligence-state" role="status"><LoaderCircle className="spin" size={22} /><strong>正在读取岗位与市场要求情报…</strong><p>只在打开本页后按需加载。</p></div>}
    {state === "error" && <div className="requirement-intelligence-state error" role="alert"><AlertTriangle size={22} /><strong>要求情报加载失败</strong><p>真实模式不会回退到演示数据，也不会改变岗位或学习状态。</p><button type="button" className="secondary" onClick={() => setReloadToken((value) => value + 1)}><RefreshCw size={15} />重试</button></div>}
    {state === "ready" && workspace && market && <RequirementIntelligenceContent workspace={workspace} market={market} />}
    {state === "ready" && (!workspace || !market) && <div className="requirement-intelligence-state"><GraduationCap size={22} /><strong>当前没有可展示的要求情报</strong></div>}
  </section>;
}
