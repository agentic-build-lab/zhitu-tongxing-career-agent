import {
  AlertTriangle,
  ArrowLeft,
  BriefcaseBusiness,
  Building2,
  CheckCircle2,
  CircleAlert,
  Clock3,
  ExternalLink,
  FileText,
  Gauge,
  Landmark,
  Layers3,
  LoaderCircle,
  MessageSquareText,
  RefreshCw,
  Route,
  Scale,
  ShieldCheck,
  Sparkles,
  Target,
  Users,
  X,
} from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import {
  executeCandidateCompanyResearch,
  loadCandidateCompany360Workspace,
  saveCandidateCompanyResearchPolicy,
} from "../api";
import type {
  CandidateCompany360Dimension,
  CandidateCompany360Evidence,
  CandidateCompany360Opportunity,
  CandidateCompany360Workspace,
  CandidateOpportunityQueryItem,
} from "../api";
import { candidateCompany360WorkspaceDemo } from "../candidate_company_360_demo";
import type { WorkspaceSnapshot } from "../types";

const DIMENSIONS = [
  { value: "identity", label: "主体", weight: 15 },
  { value: "business_product_customer", label: "业务/产品/客户", weight: 15 },
  { value: "operations_development", label: "经营/发展", weight: 15 },
  { value: "organization_recruiting", label: "组织/招聘", weight: 10 },
  { value: "culture_employee_review", label: "文化/员工评价", weight: 10 },
  { value: "compensation_schedule", label: "薪酬/作息", weight: 10 },
  { value: "legal_regulatory_risk", label: "法律/监管风险", weight: 15 },
  { value: "interview_written_test", label: "面试/笔试", weight: 10 },
] as const;

const RESEARCH_TOPICS = [
  { value: "company_identity", label: "公司主体", dimension: "identity" },
  { value: "company_business", label: "公司与业务", dimension: "business_product_customer" },
  { value: "product_customer", label: "产品与客户", dimension: "business_product_customer" },
  { value: "industry_competition", label: "行业与竞争", dimension: "business_product_customer" },
  { value: "company_stage_financing_operations", label: "阶段 / 融资 / 经营", dimension: "operations_development" },
  { value: "management_public_direction", label: "管理公开方向", dimension: "operations_development" },
  { value: "organization_stability", label: "组织稳定性", dimension: "organization_recruiting" },
  { value: "recruiting_team", label: "招聘团队", dimension: "organization_recruiting" },
  { value: "employment_relationship", label: "招聘与用工关系", dimension: "organization_recruiting" },
  { value: "role_business_connection", label: "岗位与业务联系", dimension: "organization_recruiting" },
  { value: "work_culture", label: "工作文化", dimension: "culture_employee_review" },
  { value: "employee_review", label: "员工评价", dimension: "culture_employee_review" },
  { value: "compensation_schedule", label: "薪酬与作息", dimension: "compensation_schedule" },
  { value: "legal_operational_regulatory_risk", label: "法律 / 经营 / 监管风险", dimension: "legal_regulatory_risk" },
  { value: "role_responsibilities", label: "岗位职责", dimension: "organization_recruiting" },
  { value: "interview_written_test", label: "面试与笔试", dimension: "interview_written_test" },
] as const;

const SECTIONS = [
  { id: "company-360-summary", label: "公司摘要" },
  { id: "company-360-research", label: "研究全景" },
  { id: "company-360-business", label: "业务与组织" },
  { id: "company-360-risk", label: "风险与证据" },
  { id: "company-360-jobs", label: "岗位与要求" },
  { id: "company-360-candidate", label: "候选人决策" },
  { id: "company-360-artifacts", label: "行动资产" },
] as const;

const DIMENSION_STATE_LABELS: Record<string, string> = {
  verified: "已核实",
  reported: "外部说法",
  conflict: "存在冲突",
  unknown: "未知",
  stale: "已过期",
};

const SOURCE_CATEGORY_LABELS: Record<string, string> = {
  official_regulatory: "官方 / 监管",
  company_first_party: "公司第一方",
  recruitment_platform: "招聘平台",
  authoritative_news_industry: "权威新闻 / 行业媒体",
  employee_review_interview: "员工评价 / 面经",
  unclassified: "未分类",
};

const SOURCE_TIER_LABELS: Record<string, string> = {
  primary: "一手来源",
  secondary: "二手来源",
  community: "社区来源",
};

const RESEARCH_SOURCE_LABELS: Record<string, string> = {
  government_registry: "政府登记公示",
  regulatory_notice: "监管与司法公开信息",
  company_official_site: "公司官网与公开材料",
  company_recruiting_site: "公司官方招聘页面",
  recruitment_job_page: "招聘平台岗位页",
  original_news_reporting: "权威媒体原创报道",
  industry_report: "行业研究与专业媒体",
  employee_review: "员工评价",
  interview_experience: "候选人面经",
  commercial_registry_aggregator: "经授权的商业工商平台",
  qichacha_labor_arbitration_api: "企查查劳动仲裁专用接口（1133/1134）",
};

const CLAIM_TYPE_LABELS: Record<string, string> = {
  verified_fact: "已核实事实",
  reported_claim: "外部说法",
  model_inference: "模型推断",
};

const VERIFICATION_LABELS: Record<string, string> = {
  pending: "待核验",
  verified: "已核验",
  rejected: "已拒绝",
  conflict: "有冲突",
  stale: "已过期",
  superseded: "已替代",
};

const APPLICATION_STAGE_LABELS: Record<string, string> = {
  discovered: "已发现",
  researching: "调研中",
  ready: "准备投递",
  applied: "已投递",
  hr_chat: "招聘方沟通",
  written_test: "笔试",
  interview: "面试",
  offer: "录用意向",
  rejected: "已拒绝",
  archived: "已归档",
};

const RESEARCH_STATE_LABELS: Record<string, string> = {
  missing: "研究缺失",
  partial: "部分研究",
  decision_ready: "可用于决策",
  researching: "继续调研",
  ready: "可用于决策",
};

const WORKFLOW_STAGE_LABELS: Record<string, string> = {
  application_ready: "可以投递",
  draft_ready: "材料可以准备",
  research: "继续调研",
  action_ready: "行动就绪",
  needs_job_detail: "待补岗位说明",
  review: "待复核",
  drafting: "正在准备材料",
  waiting: "等待后续",
  completed: "已完成",
  unknown: "未知",
};

const APPLICATION_LANE_LABELS: Record<string, string> = {
  primary: "优先投递",
  stretch: "谨慎冲刺",
  hold: "暂缓投递",
  excluded: "不建议投递",
  legacy: "旧策略待刷新",
};

const STANCE_LABELS: Record<string, string> = {
  positive: "正向",
  neutral: "中性",
  negative: "负向",
  mixed: "正反并存",
};

const RELATION_LABELS: Record<string, string> = {
  supporting: "支持当前结论",
  contradicting: "与当前结论矛盾",
  supplementary: "补充信息",
  unrelated: "不相关",
};

const SEVERITY_LABELS: Record<string, string> = {
  minor: "轻微",
  moderate: "一般",
  major: "重大",
  critical: "严重",
};

const CONFLICT_STATUS_LABELS: Record<string, string> = {
  open: "待处理",
  resolved: "已解决",
  dismissed: "已排除",
};

const INTERNAL_ACTION_LABELS: Record<string, string> = {
  verify_company_identity: "核验公司法定主体、信用代码或官网域名",
  identity_required: "先核验公司法定主体",
  identity_unverified: "公司主体尚未稳定核验",
  risk_unverified: "补充法律、司法与监管风险证据",
  opportunity_not_found: "岗位记录不存在，需要重新载入",
};

const IDENTITY_REASON_LABELS: Record<string, string> = {
  opportunity_has_no_company_entity_binding: "当前岗位尚未绑定经过核验的公司主体，因此不会与同名公司共享资料。",
  opportunity_not_found: "当前岗位记录不存在。",
  entity_not_found: "公司主体记录不存在。",
};

type UnknownRecord = Record<string, unknown>;

function recordValue(value: unknown): UnknownRecord {
  return value && typeof value === "object" && !Array.isArray(value)
    ? value as UnknownRecord
    : {};
}

function textValue(value: unknown, fallback = "未知"): string {
  if (typeof value === "string" && value.trim()) return value.trim();
  if (typeof value === "number" && Number.isFinite(value)) return String(value);
  if (typeof value === "boolean") return value ? "是" : "否";
  return fallback;
}

function firstText(record: UnknownRecord, keys: string[], fallback = "未知"): string {
  for (const key of keys) {
    const value = textValue(record[key], "");
    if (value) return value;
  }
  return fallback;
}

function listValue(value: unknown): string[] {
  if (!Array.isArray(value)) return [];
  return value
    .map((item) => {
      if (typeof item === "string") return item.trim();
      if (typeof item === "number") return String(item);
      const record = recordValue(item);
      return firstText(record, ["text", "requirementText", "requirement_text", "canonicalName", "skill", "name", "title", "label", "message", "summary"], "");
    })
    .filter(Boolean);
}

function dateValue(value: unknown): string {
  const raw = textValue(value, "");
  if (!raw) return "未知";
  const date = new Date(raw);
  if (Number.isNaN(date.getTime())) return raw;
  return new Intl.DateTimeFormat("zh-CN", { year: "numeric", month: "2-digit", day: "2-digit" }).format(date);
}

function researchActionText(value: unknown): string {
  const raw = textValue(value, "");
  if (!raw) return "尚未生成研究动作";
  if (INTERNAL_ACTION_LABELS[raw]) return INTERNAL_ACTION_LABELS[raw];
  return /^[a-z0-9_]+$/i.test(raw) ? "待处理研究任务" : raw;
}

function identityReasonText(value: unknown): string {
  const raw = textValue(value, "");
  if (!raw) return "共享原因未知";
  return IDENTITY_REASON_LABELS[raw] || (/^[a-z0-9_]+$/i.test(raw) ? "公司主体边界尚未完成核验。" : raw);
}

function candidateDecisionText(value: unknown): string {
  const raw = textValue(value, "");
  if (!raw) return "未知";
  if (raw === "assessment_missing" || raw === "assessment") return "尚无可靠岗位评分";
  return /^[a-z0-9_]+$/i.test(raw) ? "相关决策依据尚待补充" : raw;
}

export function candidateCompany360PublicUrl(rawUrl: unknown): { href: string; label: string } | null {
  if (typeof rawUrl !== "string" || !rawUrl.trim()) return null;
  try {
    const url = new URL(rawUrl);
    if (url.protocol !== "https:" && url.protocol !== "http:") return null;
    url.username = "";
    url.password = "";
    url.search = "";
    url.hash = "";
    const path = url.pathname === "/" ? "" : url.pathname;
    return { href: url.toString(), label: `${url.hostname}${path}` };
  } catch {
    return null;
  }
}

function DimensionBadge({ state }: { state: unknown }) {
  const normalized = textValue(state, "unknown");
  return <span className={`company-360-state state-${normalized}`}>{DIMENSION_STATE_LABELS[normalized] || normalized}</span>;
}

function UnknownBlock({ children }: { children: string }) {
  return <div className="company-360-unknown"><CircleAlert size={17} /><span>{children}</span></div>;
}

function ValueList({ values, empty }: { values: string[]; empty: string }) {
  return values.length
    ? <ul className="company-360-value-list">{values.map((value, index) => <li key={`${value}-${index}`}>{value}</li>)}</ul>
    : <UnknownBlock>{empty}</UnknownBlock>;
}

function topicState(evidence: CandidateCompany360Evidence[]): string {
  const active = evidence.filter((item) => !["rejected", "superseded"].includes(textValue(item.verificationStatus, "pending")));
  if (!active.length) return "unknown";
  if (active.some((item) => item.verificationStatus === "conflict")) return "conflict";
  if (active.some((item) => item.verificationStatus === "verified")) return "verified";
  if (active.every((item) => item.verificationStatus === "stale")) return "stale";
  return "reported";
}

function EvidenceSummaryList({
  evidence,
  topics,
  empty,
}: {
  evidence: CandidateCompany360Evidence[];
  topics: string[];
  empty: string;
}) {
  const items = evidence.filter((item) => topics.includes(textValue(item.researchTopic, "")));
  return items.length ? <div className="company-360-narrative-list">{items.map((item, index) => <article key={item.evidenceId || `${item.researchTopic}-${index}`}>
    <span><DimensionBadge state={item.verificationStatus === "pending" ? "reported" : item.verificationStatus} /></span>
    <div><strong>{RESEARCH_TOPICS.find((topic) => topic.value === item.researchTopic)?.label || textValue(item.researchTopic)}</strong><p>{textValue(item.summary, "这条结论尚无摘要。")}</p><small>{CLAIM_TYPE_LABELS[textValue(item.claimType, "")] || textValue(item.claimType, "事实类型未知")} · 置信度 {typeof item.confidence === "number" ? `${item.confidence}%` : "未知"}</small></div>
  </article>)}</div> : <UnknownBlock>{empty}</UnknownBlock>;
}

function CompanySummary({ workspace }: { workspace: CandidateCompany360Workspace }) {
  const company = workspace.company;
  const address = recordValue(company?.registeredAddress);
  const domains = Array.isArray(company?.officialDomains) ? company.officialDomains.filter((value): value is string => typeof value === "string" && Boolean(value)) : [];
  const aliases = Array.isArray(company?.aliases) ? company.aliases.filter((value): value is string => typeof value === "string" && Boolean(value)) : [];
  const evidenceCount = workspace.evidence?.length || 0;
  const nextAction = researchActionText(workspace.nextActions?.[0]);
  const decision = workspace.companyDecisionSupport;
  const relationship = decision?.employmentRelationship;
  const unknowns = decision?.decisiveUnknowns || [];
  return <section id="company-360-summary" className="company-360-section company-360-summary-section" aria-labelledby="company-360-summary-title">
    <header className="company-360-section-heading"><span><Building2 size={19} /></span><div><small>公司主体</small><h2 id="company-360-summary-title">公司摘要与主体边界</h2></div></header>
    {company ? <div className="company-360-company-card">
      <div className="company-360-company-name"><span>{textValue(company.legalName, workspace.opportunityContext.companyName).slice(0, 1)}</span><div><small>{company.verificationStatus === "verified" ? "已核验法定主体" : "招聘页面显示名称（待核验）"}</small><strong>{textValue(company.legalName, workspace.opportunityContext.companyName)}</strong><p>{aliases.length ? `别名：${aliases.join("、")}` : "别名尚无"}</p></div></div>
      <dl>
        <div><dt>主体状态</dt><dd><DimensionBadge state={company.verificationStatus === "verified" ? "verified" : "unknown"} /></dd></div>
        <div><dt>主体置信度</dt><dd>{typeof company.identityConfidence === "number" ? `${company.identityConfidence}%` : "未知"}</dd></div>
        <div><dt>统一社会信用代码</dt><dd>{textValue(company.unifiedSocialCreditCode)}</dd></div>
        <div><dt>官网域名</dt><dd>{domains.join("、") || "未知"}</dd></div>
        <div><dt>注册地址</dt><dd>{firstText(address, ["raw_text", "rawText"], [textValue(address.province, ""), textValue(address.city, ""), textValue(address.district_or_county, "")].filter(Boolean).join(" · ") || "未知")}</dd></div>
        <div><dt>核验说明</dt><dd>{textValue(company.verificationNote, "尚无核验说明")}</dd></div>
      </dl>
    </div> : <UnknownBlock>主体资料尚无；系统不会根据公司简称补写工商信息。</UnknownBlock>}
    {decision && <div className={`company-360-decision-brief decision-${textValue(decision.verdict, "insufficient")}`}>
      <header><div><small>企业判断摘要</small><strong>{textValue(decision.verdictLabel, "信息仍不足，继续系统调研")}</strong></div><span>{typeof decision.coveragePercent === "number" ? `${decision.coveragePercent}% 决策覆盖` : "覆盖未知"}</span></header>
      <div className="company-360-decision-metrics"><div><b>{decision.evidenceCount || 0}</b><small>有效证据</small></div><div><b>{decision.independentSourceCount || 0}</b><small>独立来源</small></div><div><b>{decision.verifiedCount || 0}</b><small>已核实</small></div><div><b>{decision.reportedCount || 0}</b><small>待核实说法</small></div></div>
      <div className="company-360-decision-grid"><article><strong>招聘与用工关系</strong><p>{textValue(relationship?.label, "尚未确认")}{typeof relationship?.confidence === "number" && relationship.confidence > 0 ? ` · 置信度 ${relationship.confidence}%` : ""}</p><small>{relationship?.signals?.slice(0, 2).join("；") || "需要结合招聘主体、合同主体、社保与工作地点核验"}</small></article><article><strong>决定性未知项</strong><p>{unknowns.slice(0, 4).join("、") || "主要决策维度已有记录"}</p><small>{textValue(decision.nextRecommendation, "继续补充可靠来源")}</small></article></div>
      <footer><ShieldCheck size={15} />{textValue(decision.guardrail, "未知不等于没有；负面结论需要交叉核验。")}</footer>
    </div>}
    <div className="company-360-summary-status"><div><small>研究完成度</small><strong>{Math.max(0, Math.min(100, Number(workspace.completionPercent) || 0))}%</strong></div><div><small>已收录证据</small><strong>{evidenceCount} 条</strong></div><div><small>当前最优先动作</small><strong>{nextAction}</strong></div></div>
    <div className="company-360-boundary-note"><ShieldCheck size={18} /><div><strong>{workspace.opportunityContext.identitySharingAllowed ? "同主体岗位证据允许共享" : "当前岗位已隔离"}</strong><p>{identityReasonText(workspace.opportunityContext.reason)}</p></div></div>
  </section>;
}

function ResearchTaskBoard({ workspace, evidence }: { workspace: CandidateCompany360Workspace; evidence: CandidateCompany360Evidence[] }) {
  const entries = workspace.researchPlanning?.entries || [];
  const identityRequired = !entries.length && !workspace.opportunityContext.identitySharingAllowed;
  const tasks = RESEARCH_TOPICS.map((topic) => {
    const topicEntries = entries.filter((entry) => entry.researchTopic === topic.value);
    const topicEvidence = evidence.filter((item) => item.researchTopic === topic.value);
    const state = topicEvidence.length ? topicState(topicEvidence) : textValue(topicEntries[0]?.currentState, "unknown");
    const sources = Array.from(new Set(topicEntries.filter((entry) => entry.status === "planned").map((entry) => RESEARCH_SOURCE_LABELS[textValue(entry.sourceKind, "")] || "其他已配置来源")));
    const blockedCount = topicEntries.filter((entry) => entry.status === "blocked_authorization").length;
    return { ...topic, state, sources, blockedCount, plannedCount: topicEntries.length - blockedCount };
  });
  const stateRank: Record<string, number> = { conflict: 0, stale: 1, unknown: 2, reported: 3, verified: 4 };
  const priorityRank: Record<string, number> = { company_identity: 0, legal_operational_regulatory_risk: 1, interview_written_test: 2 };
  const pending = entries.length ? tasks.filter((task) => task.state !== "verified").sort((left, right) => (stateRank[left.state] ?? 2) - (stateRank[right.state] ?? 2) || (priorityRank[left.value] ?? 9) - (priorityRank[right.value] ?? 9)) : [];
  const taskCount = identityRequired ? 1 : pending.length;
  return <details className="company-360-research-plan" open={!evidence.length}>
    <summary><div><strong>待办研究任务</strong><small>每个主题只显示一张任务卡，避免把所有查询一次铺满</small></div><span>{taskCount} 个主题 · {workspace.researchPlanning?.plannedCount || 0} 条来源计划</span></summary>
    <div className="company-360-research-plan-body">
      <p><ShieldCheck size={16} />这是尚未执行的查询计划，不代表已经搜索，也不代表没有查到记录。</p>
      {identityRequired ? <div><article><header><div><strong>核验公司法定主体</strong><small>所有后续研究的前置步骤</small></div><DimensionBadge state="unknown" /></header><p>先确认法定全称，并用统一社会信用代码、官方网站或官方登记信息建立稳定主体；完成前不合并同名公司资料。</p><footer><span>完成主体核验后自动生成14个主题的来源计划</span></footer></article></div> : pending.length ? <div>{pending.map((task) => <article key={task.value}><header><div><strong>{task.label}</strong><small>{DIMENSIONS.find((dimension) => dimension.value === task.dimension)?.label}</small></div><DimensionBadge state={task.state} /></header><p>{task.sources.length ? `建议来源：${task.sources.slice(0, 3).join("、")}` : "当前主题尚无可执行来源计划。"}</p><footer><span>{task.plannedCount} 条公开来源计划</span>{task.blockedCount > 0 && <em>{task.blockedCount} 条需本人授权</em>}</footer></article>)}</div> : <UnknownBlock>当前没有待办研究主题。</UnknownBlock>}
    </div>
  </details>;
}

function ResearchOverview({
  workspace,
  dimensions,
  evidence,
  displayCompletion,
  displayReadiness,
  live,
  actionState,
  actionMessage,
  onSavePolicy,
  onExecutePhase,
}: {
  workspace: CandidateCompany360Workspace;
  dimensions: CandidateCompany360Dimension[];
  evidence: CandidateCompany360Evidence[];
  displayCompletion: number;
  displayReadiness: "ready" | "researching";
  live: boolean;
  actionState: "idle" | "saving" | "researching";
  actionMessage: string;
  onSavePolicy: (enabled: boolean, strategy: "light_all_then_deep_on_reply" | "reply_then_deep" | "manual_only") => void;
  onExecutePhase: (phase: "initial" | "deep") => void;
}) {
  const why = workspace.summary?.whyStillResearching || [];
  const gaps = (workspace.gaps || []).map((item) => textValue(item.message, researchActionText(item.code)));
  const sourceCoverage = Object.entries(workspace.sourceCoverage || {});
  const policy = workspace.researchPolicy;
  const initial = workspace.researchPhases?.initial;
  const deep = workspace.researchPhases?.deep;
  const strategy = policy?.strategy || "light_all_then_deep_on_reply";
  return <section id="company-360-research" className="company-360-section" aria-labelledby="company-360-research-title">
    <header className="company-360-section-heading"><span><Gauge size={19} /></span><div><small>研究完成情况</small><h2 id="company-360-research-title">研究完成度与 8 个计分维度</h2></div></header>
    <div className="company-360-phase-control">
      <header><div><strong>分阶段企业调研</strong><small>免费公开来源优先；企查查等付费接口不会自动调用</small></div><span>{policy?.enabled ? "自动策略已开启" : "当前仅手动"}</span></header>
      <div className="company-360-policy-row">
        <label><input type="checkbox" checked={policy?.enabled === true} disabled={!live || actionState !== "idle"} onChange={(event) => onSavePolicy(event.target.checked, strategy)} /><span>启用自动调研</span></label>
        <select aria-label="企业调研触发策略" value={strategy} disabled={!live || actionState !== "idle"} onChange={(event) => onSavePolicy(policy?.enabled === true, event.target.value as typeof strategy)}>
          <option value="light_all_then_deep_on_reply">每家公司先初调，回复后深调</option>
          <option value="reply_then_deep">招聘者回复后再调研</option>
          <option value="manual_only">只按我的点击执行</option>
        </select>
      </div>
      <div className="company-360-phase-grid">
        {[initial, deep].filter(Boolean).map((phase) => {
          if (!phase) return null;
          const isDeep = phase.phase === "deep";
          const busy = actionState === "researching";
          return <article key={phase.phase}>
            <div><span>{isDeep ? "招聘者回复后" : "岗位发现后"}</span><strong>{phase.phaseLabel}</strong><p>{isDeep ? "口碑、薪资成长、笔面试、经营司法风险与资本动态" : "公司方向、当前产品、行业位置与岗位联系"}</p></div>
            <div className="company-360-phase-progress"><b>{phase.progress.percent}%</b><small>{phase.progress.collected}/{phase.progress.total} 项已收集</small></div>
            <footer><span>{phase.eligibilityReason}</span><button type="button" className={isDeep ? "secondary" : "primary"} disabled={!live || busy || phase.missingCategories.length === 0} onClick={() => onExecutePhase(phase.phase)}>{busy ? <LoaderCircle className="spin" size={15} /> : <RefreshCw size={15} />}{phase.missingCategories.length ? `补充下一项（剩 ${phase.missingCategories.length}）` : "已收集，等待核验"}</button></footer>
          </article>;
        })}
      </div>
      {actionMessage && <p className={`company-360-action-message ${actionState}`}>{actionMessage}</p>}
    </div>
    <div className="company-360-readiness-card">
      <div className="company-360-progress" style={{ "--company-progress": `${Math.max(0, Math.min(100, displayCompletion))}%` } as React.CSSProperties}><strong>{displayCompletion}%</strong><span>固定权重完成度</span></div>
      <div><span className={`company-360-readiness ${displayReadiness}`}>{displayReadiness === "ready" ? <CheckCircle2 size={16} /> : <RefreshCw size={16} />}{displayReadiness === "ready" ? "可用于决策" : "需要继续调研"}</span><h3>{displayReadiness === "ready" ? "主体、风险与冲突门槛已通过" : "仍有证据缺口或安全门未通过"}</h3><p>已核实计 100%，外部说法计 50%，冲突、未知、过期不计；主体未核验时总体固定为 0。</p></div>
    </div>
    <ResearchTaskBoard workspace={workspace} evidence={evidence} />
    <div className="company-360-dimension-grid">{dimensions.map((dimension) => <article key={dimension.dimension} className={`dimension-${textValue(dimension.state, "unknown")}`}>
      <header><span>{textValue(dimension.label, DIMENSIONS.find((item) => item.value === dimension.dimension)?.label || dimension.dimension)}</span><b>{typeof dimension.weight === "number" ? dimension.weight : DIMENSIONS.find((item) => item.value === dimension.dimension)?.weight || 0}%</b></header>
      <DimensionBadge state={dimension.state} />
      <p>{textValue(dimension.note, "尚无维度结论。")}</p>
      <small>刷新：{dateValue(dimension.lastRefreshedAt)} → {dateValue(dimension.nextRefreshAt)}</small>
    </article>)}</div>
    <div className="company-360-topic-panel"><header><div><strong>{RESEARCH_TOPICS.length} 个研究主题</strong><small>主题缺失会明确显示未知，不从相邻主题推断</small></div><span>{evidence.length} 条证据</span></header><div>{RESEARCH_TOPICS.map((topic) => {
      const items = evidence.filter((item) => item.researchTopic === topic.value);
      return <article key={topic.value}><div><strong>{topic.label}</strong><small>{DIMENSIONS.find((dimension) => dimension.value === topic.dimension)?.label}</small></div><DimensionBadge state={topicState(items)} /><em>{items.length ? `${items.length} 条` : "尚无"}</em></article>;
    })}</div></div>
    <div className="company-360-research-todos">
      <article><header><AlertTriangle size={17} /><strong>为何仍调研</strong></header><ValueList values={why} empty="服务端尚未提供继续调研原因。" /></article>
      <article><header><CircleAlert size={17} /><strong>证据缺口</strong></header><ValueList values={gaps} empty="尚无显式缺口；不等于所有信息均已核实。" /></article>
      <article><header><Target size={17} /><strong>下一步</strong></header><ValueList values={(workspace.nextActions || []).map(researchActionText)} empty="尚未生成下一步研究动作。" /></article>
    </div>
    <div className="company-360-source-coverage"><header><strong>来源矩阵覆盖</strong><span>同源转载不等于独立来源</span></header>{sourceCoverage.length ? <div>{sourceCoverage.map(([category, coverage]) => <article key={category}><strong>{SOURCE_CATEGORY_LABELS[category] || category}</strong><span>{coverage.records ?? 0} 条记录</span><span>{coverage.sourceFamilies ?? 0} 个独立来源组</span><em>{coverage.verifiedRecords ?? 0} 条已核验</em></article>)}</div> : <UnknownBlock>尚无来源覆盖统计。</UnknownBlock>}</div>
  </section>;
}

function BusinessAndOrganization({ evidence }: { evidence: CandidateCompany360Evidence[] }) {
  return <section id="company-360-business" className="company-360-section" aria-labelledby="company-360-business-title">
    <header className="company-360-section-heading"><span><BriefcaseBusiness size={19} /></span><div><small>业务与组织</small><h2 id="company-360-business-title">业务、经营、组织与用人信号</h2></div></header>
    <div className="company-360-domain-grid">
      <article><header><Layers3 size={18} /><div><strong>业务 / 产品 / 客户 / 行业</strong><small>公司事实与外部说法分开</small></div></header><EvidenceSummaryList evidence={evidence} topics={["company_business", "product_customer", "industry_competition"]} empty="业务、产品、客户和行业尚无证据。" /></article>
      <article><header><Landmark size={18} /><div><strong>经营与发展</strong><small>阶段、融资和经营状态</small></div></header><EvidenceSummaryList evidence={evidence} topics={["company_stage_financing_operations"]} empty="经营状态、融资与发展阶段未知。" /></article>
      <article><header><Sparkles size={18} /><div><strong>管理公开方向</strong><small>只总结公开战略和可验证决策</small></div></header><EvidenceSummaryList evidence={evidence} topics={["management_public_direction"]} empty="尚无管理层公开方向证据；不会推测私人性格。" /></article>
      <article><header><Users size={18} /><div><strong>组织、招聘与用人信号</strong><small>稳定性、用工关系、岗位职责及业务联系</small></div></header><EvidenceSummaryList evidence={evidence} topics={["organization_stability", "recruiting_team", "employment_relationship", "role_responsibilities", "role_business_connection"]} empty="组织稳定性、用工关系和招聘团队信号未知。" /></article>
    </div>
  </section>;
}

function EvidenceCard({ evidence }: { evidence: CandidateCompany360Evidence }) {
  const safeUrl = candidateCompany360PublicUrl(evidence.sourceUrl);
  const topicLabel = RESEARCH_TOPICS.find((topic) => topic.value === evidence.researchTopic)?.label || textValue(evidence.researchTopic);
  return <article className={`company-360-evidence-card evidence-${textValue(evidence.verificationStatus, "pending")}`}>
    <header><div><span>{SOURCE_CATEGORY_LABELS[textValue(evidence.sourceCategory, "")] || textValue(evidence.sourceCategory, "来源类别未知")}</span><strong>{textValue(evidence.sourceTitle, topicLabel)}</strong></div><DimensionBadge state={evidence.verificationStatus === "pending" ? "reported" : evidence.verificationStatus} /></header>
    <p>{textValue(evidence.summary, "证据摘要尚无。")}</p>
    <dl>
      <div><dt>研究主题</dt><dd>{topicLabel}</dd></div>
      <div><dt>发布日期 / 抓取</dt><dd>{dateValue(evidence.publishedAt)} / {dateValue(evidence.capturedAt)}</dd></div>
      <div><dt>来源等级 / 独立来源组</dt><dd>{SOURCE_TIER_LABELS[textValue(evidence.sourceTier, "")] || "等级未知"} / {textValue(evidence.sourceFamily)}</dd></div>
      <div><dt>置信度</dt><dd>{typeof evidence.confidence === "number" ? `${evidence.confidence}%` : "未知"}</dd></div>
      <div><dt>事实类型</dt><dd>{CLAIM_TYPE_LABELS[textValue(evidence.claimType, "")] || textValue(evidence.claimType)}</dd></div>
      <div><dt>核验状态</dt><dd>{VERIFICATION_LABELS[textValue(evidence.verificationStatus, "")] || textValue(evidence.verificationStatus)}</dd></div>
      <div><dt>正反证</dt><dd>{STANCE_LABELS[textValue(evidence.stance, "")] || "倾向未知"} / {RELATION_LABELS[textValue(evidence.relation, "")] || "关系未知"}</dd></div>
      <div><dt>替代 / 冲突</dt><dd>{evidence.supersedesEvidenceId ? `替代 ${evidence.supersedesEvidenceId}` : "尚无替代"} · {evidence.contradictionGroupId ? `冲突组 ${evidence.contradictionGroupId}` : "尚无冲突组"}</dd></div>
    </dl>
    {safeUrl ? <a href={safeUrl.href} target="_blank" rel="noopener noreferrer"><ExternalLink size={14} />{safeUrl.label}<small>查询参数与片段已隐藏</small></a> : <div className="company-360-unsafe-url"><ShieldCheck size={14} />来源链接缺失或协议不安全，未展示</div>}
  </article>;
}

function RiskAndEvidence({ workspace, evidence }: { workspace: CandidateCompany360Workspace; evidence: CandidateCompany360Evidence[] }) {
  const negative = evidence.filter((item) => item.stance === "negative" || item.relation === "contradicting");
  const positive = evidence.filter((item) => item.stance === "positive" || item.relation === "supporting");
  const risk = evidence.filter((item) => ["legal_operational_regulatory_risk", "work_culture", "employee_review", "compensation_schedule"].includes(textValue(item.researchTopic, "")));
  const checklist = [
    { label: "劳动仲裁 / 劳动争议", pattern: /劳动仲裁|劳动争议|劳资纠纷/ },
    { label: "法院诉讼 / 被执行信息", pattern: /法院|诉讼|裁判|被执行|执行信息/ },
    { label: "行政处罚 / 经营异常", pattern: /行政处罚|经营异常|监管处罚|失信/ },
    { label: "员工风评与工作文化", pattern: /员工|风评|工作文化|加班|离职/ },
  ].map((definition) => {
    const matched = risk.filter((item) => definition.pattern.test(`${textValue(item.summary, "")} ${textValue(item.sourceTitle, "")}`));
    return { ...definition, matched, state: topicState(matched) };
  });
  const laborProviderPlan = (workspace.researchPlanning?.entries || []).find(
    (entry) => entry.sourceKind === "qichacha_labor_arbitration_api",
  );
  const verifiedEvidenceCount = evidence.filter((item) => item.verificationStatus === "verified").length;
  const reportedEvidenceCount = evidence.filter((item) => item.claimType === "reported_claim" || item.verificationStatus === "pending").length;
  const staleOrConflictCount = evidence.filter((item) => item.verificationStatus === "stale" || item.verificationStatus === "conflict").length;
  const sourceFamilyCount = new Set(evidence.map((item) => textValue(item.sourceFamily, "")).filter(Boolean)).size;
  const latestCapture = evidence.map((item) => textValue(item.capturedAt, "")).filter(Boolean).sort().at(-1) || "";
  return <section id="company-360-risk" className="company-360-section" aria-labelledby="company-360-risk-title">
    <header className="company-360-section-heading"><span><Scale size={19} /></span><div><small>风险与证据</small><h2 id="company-360-risk-title">风险、风评、正反证与来源</h2></div></header>
    <div className="company-360-evidence-metrics" aria-label="企业研究证据统计"><div><strong>{evidence.length}</strong><small>证据记录</small></div><div><strong>{sourceFamilyCount}</strong><small>独立来源组</small></div><div><strong>{verifiedEvidenceCount}</strong><small>已核实</small></div><div><strong>{reportedEvidenceCount}</strong><small>待核实说法</small></div><div><strong>{staleOrConflictCount}</strong><small>过期或冲突</small></div><div><strong>{latestCapture ? dateValue(latestCapture) : "尚无"}</strong><small>最近抓取</small></div></div>
    <div className="company-360-verification-checklist"><header><div><strong>企业风险核验清单</strong><small>只有命中对应内容的证据才会改变该项状态</small></div></header><div>{checklist.map((item) => <article key={item.label}><div><strong>{item.label}</strong><small>{item.matched[0] ? textValue(item.matched[0].summary, "已有记录，摘要待补充") : "尚无对应核验记录，不能据此判断不存在"}</small></div><DimensionBadge state={item.state} /></article>)}</div></div>
    <div className="company-360-research-channels"><header><strong>研究来源与费用层级</strong><span>免费优先，付费仅作增强</span></header><div>
      <article className="default"><strong>默认：免费公开检索</strong><span>无需单独购买企业接口</span><p>自动检索公开网页、企业官网、招聘页面和可发现的政府/司法公开信息；搜索摘要先记为“外部说法”，不能直接冒充已核实事实。</p><em>默认可用</em></article>
      <article><strong>核验：一手与官方来源</strong><span>优先用于主体与风险确认</span><p>通过法定主体、统一社会信用代码、官方公示或公司一手材料交叉核验；同源转载只算一个来源组。</p><em>免费来源优先</em></article>
      <article><strong>可选：企查查劳动仲裁接口</strong><span>开庭公告 + 送达公告</span><p>只有本人配置并授权后才进入计划；商业聚合结果只作补充，系统不依赖它才能运行。</p><em>{laborProviderPlan?.status === "planned" ? "已授权" : "未配置，不影响免费检索"}</em></article>
    </div><small>无论免费还是付费，“未命中”都不等于从未发生；涉及劳动仲裁、诉讼与处罚的结论必须保留来源和核验状态。</small></div>
    <div className="company-360-risk-grid">
      <article><header><ShieldCheck size={18} /><strong>风险与风评</strong></header><EvidenceSummaryList evidence={risk} topics={["legal_operational_regulatory_risk", "work_culture", "employee_review", "compensation_schedule"]} empty="法律、经营、监管与风评尚无证据。" /></article>
      <article><header><CheckCircle2 size={18} /><strong>正向证据</strong></header><ValueList values={positive.map((item) => textValue(item.summary))} empty="尚无显式正向证据。" /></article>
      <article><header><AlertTriangle size={18} /><strong>反向 / 矛盾证据</strong></header><ValueList values={negative.map((item) => textValue(item.summary))} empty="尚无显式反向证据。" /></article>
    </div>
    <div className="company-360-conflicts"><header><strong>证据冲突</strong><span>{workspace.conflicts?.length || 0} 个</span></header>{workspace.conflicts?.length ? workspace.conflicts.map((conflict, index) => <article key={conflict.conflictId || index}><div><DimensionBadge state="conflict" /><strong>{DIMENSIONS.find((dimension) => dimension.value === conflict.dimension)?.label || textValue(conflict.dimension)}</strong></div><p>{textValue(conflict.resolutionNote, "尚无冲突解决说明。")}</p><small>严重度 {SEVERITY_LABELS[textValue(conflict.severity, "")] || "未知"} · 状态 {CONFLICT_STATUS_LABELS[textValue(conflict.status, "")] || "未知"} · 证据 {(conflict.evidenceIds || []).join("、") || "未知"}</small></article>) : <UnknownBlock>当前没有已记录冲突；不等于没有未知。</UnknownBlock>}</div>
    <div className="company-360-evidence-ledger"><header><div><strong>证据台账</strong><small>过期、替代、冲突记录保留可见；不计入当前核实结论</small></div><span>{evidence.length} 条</span></header>{evidence.length ? <div>{evidence.map((item, index) => <EvidenceCard key={item.evidenceId || index} evidence={item} />)}</div> : <UnknownBlock>尚无可展示证据。</UnknownBlock>}</div>
  </section>;
}

function requirementSummaries(opportunity: CandidateCompany360Opportunity): string[] {
  const requirements = opportunity.requirements;
  if (Array.isArray(requirements)) return listValue(requirements);
  const record = recordValue(requirements);
  const values = Object.values(record).flatMap((value) => listValue(value));
  return values;
}

function JobsAndRequirements({ workspace }: { workspace: CandidateCompany360Workspace }) {
  const opportunities = workspace.opportunities || [];
  const intelligence = recordValue(workspace.requirementsIntelligence);
  const jobPanel = recordValue(intelligence.jobPanel);
  const sections = Array.isArray(jobPanel.sections) ? jobPanel.sections.map(recordValue) : [];
  const jobRequirements = Array.isArray(jobPanel.requirements) ? jobPanel.requirements.map(recordValue) : [];
  const sectionRecords = (category: string) => {
    const section = sections.find((item) => item.category === category);
    return section && Array.isArray(section.items) ? section.items.map(recordValue) : [];
  };
  const requirementTexts = (records: UnknownRecord[]) => records.map((record) => {
    const canonical = firstText(record, ["canonicalName", "canonical_name", "name"], "");
    const original = firstText(record, ["originalText", "original_text", "text"], "");
    if (canonical && original && canonical !== original) return `${canonical}：${original}`;
    return canonical || original;
  }).filter(Boolean);
  const responsibilities = sections.length
    ? requirementTexts(sectionRecords("responsibility"))
    : listValue(intelligence.responsibilities);
  const requiredSkills = sections.length
    ? requirementTexts(sectionRecords("required_skill"))
    : listValue(intelligence.requiredSkills ?? intelligence.required_skills);
  const preferredSkills = sections.length
    ? requirementTexts(sectionRecords("preferred_skill"))
    : listValue(intelligence.preferredSkills ?? intelligence.preferred_skills);
  const hrSupplements = sections.length
    ? requirementTexts(sectionRecords("hr_supplement"))
    : listValue(intelligence.hrSupplements ?? intelligence.hr_supplements);
  const requirementUnknowns = sections.length
    ? requirementTexts(sectionRecords("unknown"))
    : listValue(intelligence.unknowns);
  const candidateStates = jobRequirements.length
    ? jobRequirements.map((requirement) => {
      const comparison = recordValue(requirement.candidateComparison);
      return {
        name: firstText(requirement, ["canonicalName", "canonical_name", "originalText"], "要求未知"),
        category: firstText(requirement, ["categoryLabel", "category"], "类别未知"),
        state: firstText(comparison, ["label", "state"], "候选人状态未知"),
        reason: firstText(comparison, ["reason"], "比对依据未知"),
      };
    })
    : Array.isArray(intelligence.candidateSkillStates) ? intelligence.candidateSkillStates.map(recordValue) : [];
  return <section id="company-360-jobs" className="company-360-section" aria-labelledby="company-360-jobs-title">
    <header className="company-360-section-heading"><span><FileText size={19} /></span><div><small>岗位与招聘流程</small><h2 id="company-360-jobs-title">公司全部岗位、要求与招聘流程</h2></div></header>
    {opportunities.length ? <div className="company-360-job-list">{opportunities.map((opportunity, index) => {
      const requirements = requirementSummaries(opportunity);
      const conditions = recordValue(opportunity.compensationAndConditions);
      const interviewFormat = firstText(conditions, ["interviewFormat"], "");
      const writtenTest = firstText(conditions, ["writtenTest"], "");
      const processLabel = writtenTest && interviewFormat
        ? "笔试与面试都有记录"
        : writtenTest
          ? "已有笔试记录，面试形式待核验"
          : interviewFormat
            ? "已有面试形式记录，笔试待核验"
            : "笔试与面试流程均待核验";
      return <article key={opportunity.opportunityId || index} className={opportunity.opportunityId === workspace.opportunityContext.opportunityId ? "current" : ""}><header><div><span>{opportunity.opportunityId === workspace.opportunityContext.opportunityId ? "当前岗位" : "同主体岗位"}</span><strong>{textValue(opportunity.jobTitle)}</strong><small>{textValue(opportunity.companyName, workspace.opportunityContext.companyName)}</small></div><em>{APPLICATION_STAGE_LABELS[textValue(opportunity.status, "")] || "阶段未知"}</em></header><dl><div><dt>投递 / 研究 / 工作流</dt><dd>{APPLICATION_STAGE_LABELS[textValue(opportunity.applicationStage, "")] || "投递未知"} / {RESEARCH_STATE_LABELS[textValue(opportunity.researchState, "")] || "研究未知"} / {WORKFLOW_STAGE_LABELS[textValue(opportunity.workflowStage, "")] || "流程未知"}</dd></div><div><dt>招聘流程</dt><dd>{processLabel}<small>笔试：{writtenTest || "待核验"} · 面试：{interviewFormat || "待核验"}</small></dd></div><div><dt>建议</dt><dd>{textValue(opportunity.recommendation, "尚无建议")}</dd></div></dl><ValueList values={requirements} empty="这个岗位的结构化要求尚无。" /></article>;
    })}</div> : <UnknownBlock>尚无可归属到已核验主体的岗位。</UnknownBlock>}
    <div className="company-360-requirements-intelligence"><header><div><strong>企业要求情报</strong><small>同一份结构化结果供公司全景与后续面试学习复用</small></div><span>{workspace.requirementsIntelligence ? "已连接" : "尚无"}</span></header>{workspace.requirementsIntelligence ? <div className="company-360-requirement-groups">
      <article><strong>入职后职责</strong><ValueList values={responsibilities} empty="职责未知。" /></article>
      <article><strong>必需技能</strong><ValueList values={requiredSkills} empty="必需技能未知。" /></article>
      <article><strong>加分技能</strong><ValueList values={preferredSkills} empty="加分技能未知。" /></article>
      <article><strong>HR 后续补充</strong><ValueList values={hrSupplements} empty="HR 尚无补充要求。" /></article>
      <article><strong>候选人要求状态</strong>{candidateStates.length ? <ul className="company-360-value-list">{candidateStates.map((state, index) => <li key={`${firstText(state, ["skill", "name"], String(index))}-${index}`}><b>{firstText(state, ["skill", "name"])}</b> · {firstText(state, ["state", "status"])}<small>{firstText(state, ["category"], "类别未知")} · {firstText(state, ["reason"], "比对依据未知")}</small></li>)}</ul> : <UnknownBlock>候选人要求映射尚无。</UnknownBlock>}</article>
      <article><strong>仍未知</strong><ValueList values={requirementUnknowns} empty="尚无显式未知项。" /></article>
    </div> : <UnknownBlock>企业要求情报尚无；不会把没有返回误作没有要求。</UnknownBlock>}</div>
  </section>;
}

function candidateDecisionValues(workspace: CandidateCompany360Workspace) {
  const decision = recordValue(workspace.candidateDecision);
  const candidateMatch = recordValue(decision.candidateMatch);
  const applicationRecommendation = recordValue(decision.applicationRecommendation);
  const readiness = recordValue(applicationRecommendation.readiness);
  const strategy = recordValue(decision.applicationStrategy ?? decision.application_strategy ?? applicationRecommendation.strategy);
  const scores = {
    ...recordValue(decision.scores ?? decision.scoreBreakdown ?? candidateMatch.scoreBreakdown ?? strategy.scores),
  };
  const totalScore = candidateMatch.totalScore ?? candidateMatch.weightedScore;
  if (typeof totalScore === "number" || typeof totalScore === "string") scores.total = totalScore;
  const commute = recordValue(decision.commute);
  const recommendationRecord = recordValue(decision.recommendation ?? decision.nextAction);
  const recommendationText = firstText(decision, ["recommendation"], "") || firstText(candidateMatch, ["recommendation"], "");
  const reasons = listValue(strategy.reasons ?? strategy.applicationLaneReasons).map(candidateDecisionText);
  const unknowns = Array.from(new Set([
    ...listValue(decision.unknowns),
    ...listValue(strategy.unknowns),
    ...listValue(candidateMatch.blockingGaps),
    ...listValue(readiness.blockers),
  ].map(candidateDecisionText)));
  return {
    scores,
    lane: firstText(strategy, ["lane", "applicationLane", "application_lane"]),
    reasons,
    commuteState: firstText(commute, ["state", "confidence"]),
    commuteMinutes: (() => {
      const range = recordValue(commute.oneWayMinutesRange ?? commute.one_way_minutes_range);
      const min = textValue(range.min, "");
      const max = textValue(range.max, "");
      return min || max ? `${min || "?"}–${max || "?"} 分钟/单程` : "未知";
    })(),
    recommendation: recommendationText || firstText(recommendationRecord, ["label", "recommendation", "nextAction", "next_action"], "未知"),
    recommendationReason: firstText(recommendationRecord, ["reason", "generatedBecause", "generated_because"], firstText(candidateMatch, ["explanation"], "生成原因未知")),
    unknowns,
  };
}

function CandidateDecision({ workspace }: { workspace: CandidateCompany360Workspace }) {
  const decision = candidateDecisionValues(workspace);
  const scoreLabels: Record<string, string> = { total: "总分", fit: "匹配", salary: "薪资", company: "公司", competition: "竞争", longTerm: "长期价值", commute: "通勤" };
  const scoreEntries = Object.entries(decision.scores).filter(([key, value]) => key in scoreLabels && (typeof value === "number" || typeof value === "string"));
  return <section id="company-360-candidate" className="company-360-section" aria-labelledby="company-360-candidate-title">
    <header className="company-360-section-heading"><span><Target size={19} /></span><div><small>求职决策</small><h2 id="company-360-candidate-title">匹配、通勤与投递建议</h2></div></header>
    {workspace.candidateDecision ? <div className="company-360-candidate-grid">
      <article><header><Gauge size={18} /><strong>候选人匹配</strong></header>{scoreEntries.length ? <div className="company-360-score-grid">{scoreEntries.map(([key, value]) => <span key={key}><small>{scoreLabels[key]}</small><b>{textValue(value)}</b></span>)}</div> : <UnknownBlock>匹配评分尚无。</UnknownBlock>}</article>
      <article><header><Route size={18} /><strong>通勤判断</strong></header><dl><div><dt>状态</dt><dd>{decision.commuteState}</dd></div><div><dt>单程时间</dt><dd>{decision.commuteMinutes}</dd></div></dl><p>路线未知时不当作 0 分或通过。</p></article>
      <article><header><BriefcaseBusiness size={18} /><strong>投递建议</strong></header><div className="company-360-lane"><span>{APPLICATION_LANE_LABELS[decision.lane] || "策略待确认"}</span><strong>{decision.recommendation}</strong><p>{candidateDecisionText(decision.recommendationReason)}</p></div><ValueList values={decision.reasons} empty="投递建议依据未知。" /></article>
      <article><header><CircleAlert size={18} /><strong>候选人侧未知</strong></header><ValueList values={decision.unknowns} empty="服务端没有返回候选人侧未知项。" /></article>
    </div> : <UnknownBlock>候选人决策档案尚无；不会根据企业研究生成候选人经历。</UnknownBlock>}
  </section>;
}

function ArtifactGroup({ title, empty, items }: { title: string; empty: string; items: Array<Record<string, unknown>> }) {
  return <article><header><strong>{title}</strong><span>{items.length}</span></header>{items.length ? <div>{items.map((item, index) => <section key={firstText(item, ["resumeId", "draftId", "conversationId", "planId", "id"], String(index))}><strong>{firstText(item, ["title", "messageDraft", "recruiterName", "jobTitle", "name"], `${title} ${index + 1}`)}</strong><p>{firstText(item, ["status", "nextStep", "platformId", "mode"], "状态未知")}</p><small>{firstText(item, ["startsAt", "lastMessageAt", "updatedAt", "version"], "时间 / 版本未知")}</small></section>)}</div> : <UnknownBlock>{empty}</UnknownBlock>}</article>;
}

function Artifacts({ workspace }: { workspace: CandidateCompany360Workspace }) {
  const artifacts = workspace.artifacts || {};
  const resumeVersions = artifacts.resumeVersions || [];
  const firstContactDrafts = artifacts.firstContactDrafts || [];
  const conversations = artifacts.conversations || [];
  const interviewPlans = artifacts.interviewPlans || [];
  return <section id="company-360-artifacts" className="company-360-section" aria-labelledby="company-360-artifacts-title">
    <header className="company-360-section-heading"><span><MessageSquareText size={19} /></span><div><small>行动资料</small><h2 id="company-360-artifacts-title">简历、首轮话术、HR 会话与面试计划</h2></div></header>
    <div className="company-360-artifact-grid">
      <ArtifactGroup title="简历版本" items={resumeVersions} empty="尚无该岗位简历版本。" />
      <ArtifactGroup title="首轮话术" items={firstContactDrafts} empty="尚无首轮话术草稿。" />
      <ArtifactGroup title="HR 会话" items={conversations} empty="尚无绑定到该岗位的 HR 会话。" />
      <ArtifactGroup title="面试计划" items={interviewPlans} empty="尚无面试计划。" />
    </div>
    <div className="company-360-safety"><ShieldCheck size={19} /><div><strong>只读公司全景</strong><p>公开信息调研 {workspace.safety?.externalSearch === true ? "已按策略开启" : "关闭"} · 外部写入 {workspace.safety?.externalWrite === false ? "关闭" : "状态未知"} · 跨岗位共享必须先核验主体。</p></div></div>
  </section>;
}

function Company360Content({ workspace, activeSection, live, actionState, actionMessage, onSavePolicy, onExecutePhase }: { workspace: CandidateCompany360Workspace; activeSection: string; live: boolean; actionState: "idle" | "saving" | "researching"; actionMessage: string; onSavePolicy: (enabled: boolean, strategy: "light_all_then_deep_on_reply" | "reply_then_deep" | "manual_only") => void; onExecutePhase: (phase: "initial" | "deep") => void }) {
  const dimensions = DIMENSIONS.map((definition) => workspace.dimensions?.find((item) => item.dimension === definition.value) || {
    dimension: definition.value,
    label: definition.label,
    weight: definition.weight,
    state: "unknown",
    evidenceIds: [],
    unresolvedConflictIds: [],
    note: "尚无该维度数据。",
  });
  const evidence = workspace.evidence || [];
  const identitySafe = workspace.availability === "available" && workspace.opportunityContext.identitySharingAllowed;
  const referencedEvidenceIds = new Set(dimensions.flatMap((dimension) => dimension.evidenceIds || []));
  const hasExpired = dimensions.some((dimension) => dimension.state === "stale") || evidence.some((item) => Boolean(item.evidenceId) && referencedEvidenceIds.has(item.evidenceId || "") && ["stale", "superseded"].includes(textValue(item.verificationStatus, "")));
  const hasOpenMajorConflict = (workspace.conflicts || []).some((conflict) => conflict.status === "open" && ["major", "critical"].includes(textValue(conflict.severity, "")));
  const displayReadiness = identitySafe && workspace.readinessStatus === "ready" && !hasExpired && !hasOpenMajorConflict ? "ready" : "researching";
  const displayCompletion = identitySafe && typeof workspace.completionPercent === "number" ? workspace.completionPercent : 0;
  const section = activeSection === "company-360-research"
    ? <ResearchOverview workspace={workspace} dimensions={dimensions} evidence={evidence} displayCompletion={displayCompletion} displayReadiness={displayReadiness} live={live} actionState={actionState} actionMessage={actionMessage} onSavePolicy={onSavePolicy} onExecutePhase={onExecutePhase} />
    : activeSection === "company-360-business"
      ? <BusinessAndOrganization evidence={evidence} />
      : activeSection === "company-360-risk"
        ? <RiskAndEvidence workspace={workspace} evidence={evidence} />
        : activeSection === "company-360-jobs"
          ? <JobsAndRequirements workspace={workspace} />
          : activeSection === "company-360-candidate"
            ? <CandidateDecision workspace={workspace} />
            : activeSection === "company-360-artifacts"
              ? <Artifacts workspace={workspace} />
              : <CompanySummary workspace={workspace} />;
  return <>
    {workspace.availability === "identity_unverified" && <div className="company-360-isolation" role="status"><ShieldCheck size={23} /><div><strong>主体未核验：已打开岗位隔离页</strong><p>当前只显示 {workspace.opportunityContext.companyName} · {workspace.opportunityContext.jobTitle} 的私有上下文。不会与同名公司或其他岗位共享证据。</p></div></div>}
    {workspace.availability === "not_found" && <div className="company-360-not-found"><CircleAlert size={27} /><h2>尚无公司全景档案</h2><p>当前岗位仍可查看，但企业主体、证据和行动资料均尚无；系统不会自动补写。</p></div>}
    {section}
  </>;
}

export function CandidateCompany360Overlay({
  item,
  live,
  snapshot,
  onClose,
}: {
  item: CandidateOpportunityQueryItem;
  live: boolean;
  snapshot: WorkspaceSnapshot;
  onClose: () => void;
}) {
  const [loadState, setLoadState] = useState<"loading" | "ready" | "error">("loading");
  const [workspace, setWorkspace] = useState<CandidateCompany360Workspace | null>(null);
  const [reloadToken, setReloadToken] = useState(0);
  const [activeSection, setActiveSection] = useState<string>(SECTIONS[0].id);
  const [actionState, setActionState] = useState<"idle" | "saving" | "researching">("idle");
  const [actionMessage, setActionMessage] = useState("");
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
          ? await loadCandidateCompany360Workspace(item.opportunityId, abortController.signal)
          : candidateCompany360WorkspaceDemo(snapshot, item);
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
  }, [item, live, reloadToken, snapshot]);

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
      const focusable = Array.from(dialogRef.current.querySelectorAll<HTMLElement>('button:not([disabled]), a[href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])')).filter((element) => element.offsetParent !== null);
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

  const title = useMemo(() => `${item.companyName} · 公司档案`, [item.companyName]);
  const jumpTo = (sectionId: string) => {
    setActiveSection(sectionId);
    dialogRef.current?.querySelector<HTMLElement>(".company-360-main")?.scrollTo({ top: 0, behavior: "smooth" });
  };
  const savePolicy = async (enabled: boolean, strategy: "light_all_then_deep_on_reply" | "reply_then_deep" | "manual_only") => {
    if (!live || !workspace?.researchPolicy) return;
    setActionState("saving");
    setActionMessage("正在保存调研策略…");
    try {
      await saveCandidateCompanyResearchPolicy({ expectedVersion: workspace.researchPolicy.version, enabled, strategy });
      setActionMessage("调研策略已保存。自动任务只使用免费公开来源，每个调度周期最多处理一项。");
      setReloadToken((value) => value + 1);
    } catch (error) {
      setActionMessage(error instanceof Error ? error.message : "调研策略保存失败。");
    } finally {
      setActionState("idle");
    }
  };
  const executePhase = async (phase: "initial" | "deep") => {
    if (!live) return;
    setActionState("researching");
    setActionMessage(`${phase === "initial" ? "初步" : "深度"}调研正在搜索免费公开来源，可能需要几十秒…`);
    try {
      const result = await executeCandidateCompanyResearch(item.opportunityId, phase);
      const status = textValue(result.status, "");
      setActionMessage(status === "completed" ? "已保存一项带来源的外部说法；仍需交叉核验后才能作为事实。" : status === "manual_verification_required" ? "本阶段已收集搜索证据，下一步是人工或独立来源核验。" : "本阶段当前没有新的搜索任务。");
      setReloadToken((value) => value + 1);
    } catch (error) {
      setActionMessage(error instanceof Error ? error.message : "企业调研执行失败。");
    } finally {
      setActionState("idle");
    }
  };

  return <div className="company-360-backdrop">
    <section ref={dialogRef} className="company-360-overlay" role="dialog" aria-modal="true" aria-labelledby="company-360-title">
      <header className="company-360-header">
        <button ref={closeRef} className="company-360-back" type="button" onClick={onClose}><ArrowLeft size={18} />返回岗位列表</button>
        <div><span>公司全景 · 只读</span><h1 id="company-360-title">{title}</h1><p>{item.jobTitle} · {item.city || "地点未知"} · {live ? "本地私有数据" : "页面演示数据"}</p></div>
        <button className="company-360-close" type="button" aria-label="关闭公司档案" onClick={onClose}><X size={21} /></button>
      </header>
      <div className="company-360-layout">
        <nav className="company-360-nav" role="tablist" aria-label="公司档案分区导航">{SECTIONS.map((section) => <button key={section.id} type="button" role="tab" className={activeSection === section.id ? "active" : ""} aria-selected={activeSection === section.id} aria-controls="company-360-active-panel" onClick={() => jumpTo(section.id)}>{section.label}</button>)}</nav>
        <main id="company-360-active-panel" className="company-360-main" role="tabpanel" tabIndex={-1}>
          {loadState === "loading" && <div className="company-360-load-state" role="status"><LoaderCircle className="spin" size={27} /><strong>正在按岗位加载公司档案…</strong><p>只读取当前主体和已核验可共享数据。</p></div>}
          {loadState === "error" && <div className="company-360-load-state error" role="alert"><AlertTriangle size={27} /><strong>公司档案加载失败</strong><p>本地数据读取失败；没有回退到演示数据，也没有改变岗位或企业状态。</p><button className="secondary" type="button" onClick={() => setReloadToken((value) => value + 1)}><RefreshCw size={15} />重试私有接口</button></div>}
          {loadState === "ready" && workspace && <Company360Content workspace={workspace} activeSection={activeSection} live={live} actionState={actionState} actionMessage={actionMessage} onSavePolicy={savePolicy} onExecutePhase={executePhase} />}
        </main>
      </div>
      <footer className="company-360-footer"><span><ShieldCheck size={15} />浏览档案只读 · 搜索仅在策略或本人点击后执行 · 外部写入关闭</span><span className="sr-only">只读 · 外部搜索关闭 · 外部写入关闭</span><span>Escape 返回 · 主体未核验时岗位隔离</span></footer>
    </section>
  </div>;
}
