import type {
  CandidateCompany360Dimension,
  CandidateCompany360Evidence,
  CandidateCompany360Workspace,
  CandidateOpportunityQueryItem,
} from "./api";
import type { WorkspaceSnapshot } from "./types";

const DEMO_DIMENSIONS: CandidateCompany360Dimension[] = [
  { dimension: "identity", label: "主体", weight: 15, state: "verified", refreshIntervalDays: 180, lastRefreshedAt: "2026-07-30T09:00:00+08:00", nextRefreshAt: "2027-01-26T09:00:00+08:00", evidenceIds: ["demo_identity"], unresolvedConflictIds: [], note: "演示主体已由官网域名与公开登记信息交叉核验。" },
  { dimension: "business_product_customer", label: "业务/产品/客户", weight: 15, state: "verified", refreshIntervalDays: 90, lastRefreshedAt: "2026-07-30T09:10:00+08:00", nextRefreshAt: "2026-10-28T09:10:00+08:00", evidenceIds: ["demo_business", "demo_product_customer", "demo_industry"], unresolvedConflictIds: [], note: "业务、产品与行业位置已有两类来源。" },
  { dimension: "operations_development", label: "经营/发展", weight: 15, state: "reported", refreshIntervalDays: 30, lastRefreshedAt: "2026-07-29T13:20:00+08:00", nextRefreshAt: "2026-08-28T13:20:00+08:00", evidenceIds: ["demo_operations", "demo_management"], unresolvedConflictIds: [], note: "经营阶段和管理公开方向仍只有外部说法。" },
  { dimension: "organization_recruiting", label: "组织/招聘", weight: 10, state: "verified", refreshIntervalDays: 30, lastRefreshedAt: "2026-07-31T10:30:00+08:00", nextRefreshAt: "2026-08-30T10:30:00+08:00", evidenceIds: ["demo_organization", "demo_recruiting", "demo_role"], unresolvedConflictIds: [], note: "岗位职责与招聘团队信号已按当前岗位核对。" },
  { dimension: "culture_employee_review", label: "文化/员工评价", weight: 10, state: "conflict", refreshIntervalDays: 30, lastRefreshedAt: "2026-07-27T18:00:00+08:00", nextRefreshAt: "2026-08-26T18:00:00+08:00", evidenceIds: ["demo_culture", "demo_employee_review"], unresolvedConflictIds: ["demo_culture_conflict"], note: "公开文化表述与匿名员工评价存在冲突。" },
  { dimension: "compensation_schedule", label: "薪酬/作息", weight: 10, state: "reported", refreshIntervalDays: 30, lastRefreshedAt: "2026-07-31T11:00:00+08:00", nextRefreshAt: "2026-08-30T11:00:00+08:00", evidenceIds: ["demo_compensation"], unresolvedConflictIds: [], note: "薪酬范围来自岗位页，作息尚待 HR 确认。" },
  { dimension: "legal_regulatory_risk", label: "法律/监管风险", weight: 15, state: "verified", refreshIntervalDays: 14, lastRefreshedAt: "2026-07-31T16:00:00+08:00", nextRefreshAt: "2026-08-14T16:00:00+08:00", evidenceIds: ["demo_legal"], unresolvedConflictIds: [], note: "演示风险结论已由监管与行业来源交叉核验。" },
  { dimension: "interview_written_test", label: "面试/笔试", weight: 10, state: "stale", refreshIntervalDays: 45, lastRefreshedAt: "2026-05-01T14:00:00+08:00", nextRefreshAt: "2026-06-15T14:00:00+08:00", evidenceIds: ["demo_interview"], unresolvedConflictIds: [], note: "旧面经已经过期，不能当作当前流程。" },
];

const TOPIC_FIXTURES: Array<{
  id: string;
  dimension: string;
  topic: CandidateCompany360Evidence["researchTopic"];
  summary: string;
  category: string;
  tier: string;
  confidence: number;
  claimType: string;
  verification: string;
  stance?: string;
  relation?: string;
  publishedAt?: string;
  supersedesEvidenceId?: string;
  contradictionGroupId?: string;
}> = [
  { id: "demo_identity", dimension: "identity", topic: "company_identity", summary: "演示：法定主体、官网域名和岗位发布主体一致。", category: "official_regulatory", tier: "primary", confidence: 94, claimType: "verified_fact", verification: "verified", publishedAt: "2026-07-28" },
  { id: "demo_business", dimension: "business_product_customer", topic: "company_business", summary: "演示：公司面向企业客户提供 AI Agent 工作流产品。", category: "company_first_party", tier: "primary", confidence: 88, claimType: "verified_fact", verification: "verified", publishedAt: "2026-07-18" },
  { id: "demo_product_customer", dimension: "business_product_customer", topic: "product_customer", summary: "演示：公开案例覆盖知识运营与客服质检，具体客户收入贡献未知。", category: "authoritative_news_industry", tier: "secondary", confidence: 76, claimType: "reported_claim", verification: "pending", publishedAt: "2026-07-11" },
  { id: "demo_industry", dimension: "business_product_customer", topic: "industry_competition", summary: "演示：处于企业智能体平台赛道，竞争格局仍在变化。", category: "authoritative_news_industry", tier: "secondary", confidence: 81, claimType: "verified_fact", verification: "verified", publishedAt: "2026-07-20" },
  { id: "demo_operations", dimension: "operations_development", topic: "company_stage_financing_operations", summary: "演示：公开资料称公司处于扩张期；融资轮次与经营现金流未知。", category: "authoritative_news_industry", tier: "secondary", confidence: 63, claimType: "reported_claim", verification: "pending", publishedAt: "2026-06-30" },
  { id: "demo_management", dimension: "operations_development", topic: "management_public_direction", summary: "演示：管理层公开强调可评估、可审计的 Agent 交付，不推断私人性格。", category: "company_first_party", tier: "primary", confidence: 72, claimType: "reported_claim", verification: "pending", publishedAt: "2026-07-08" },
  { id: "demo_organization", dimension: "organization_recruiting", topic: "organization_stability", summary: "演示：近三个月同类岗位持续招聘；团队规模和离职率未知。", category: "recruitment_platform", tier: "secondary", confidence: 79, claimType: "verified_fact", verification: "verified", publishedAt: "2026-07-30" },
  { id: "demo_recruiting", dimension: "organization_recruiting", topic: "recruiting_team", summary: "演示：招聘信息反复提及工程可靠性、评估体系和客户交付。", category: "recruitment_platform", tier: "secondary", confidence: 84, claimType: "verified_fact", verification: "verified", publishedAt: "2026-07-31" },
  { id: "demo_culture", dimension: "culture_employee_review", topic: "work_culture", summary: "演示：公司公开材料强调自主协作和结果复盘。", category: "company_first_party", tier: "primary", confidence: 68, claimType: "reported_claim", verification: "conflict", stance: "positive", relation: "supporting", publishedAt: "2026-07-06", contradictionGroupId: "demo_culture_group" },
  { id: "demo_employee_review", dimension: "culture_employee_review", topic: "employee_review", summary: "演示：匿名评价提到交付节奏波动；样本少且身份未核实。", category: "employee_review_interview", tier: "community", confidence: 42, claimType: "reported_claim", verification: "conflict", stance: "negative", relation: "contradicting", publishedAt: "2026-06-19", contradictionGroupId: "demo_culture_group" },
  { id: "demo_compensation", dimension: "compensation_schedule", topic: "compensation_schedule", summary: "演示：岗位页披露 25–40K，薪资月数、绩效和作息未知。", category: "recruitment_platform", tier: "secondary", confidence: 74, claimType: "reported_claim", verification: "pending", publishedAt: "2026-07-31" },
  { id: "demo_legal", dimension: "legal_regulatory_risk", topic: "legal_operational_regulatory_risk", summary: "演示：当前核验样本未发现重大监管处罚；这不代表绝对无风险。", category: "official_regulatory", tier: "primary", confidence: 91, claimType: "verified_fact", verification: "verified", publishedAt: "2026-07-31" },
  { id: "demo_role", dimension: "organization_recruiting", topic: "role_responsibilities", summary: "演示：岗位职责聚焦工具调用、RAG 评估和线上可靠性。", category: "recruitment_platform", tier: "secondary", confidence: 90, claimType: "verified_fact", verification: "verified", publishedAt: "2026-07-31" },
  { id: "demo_interview", dimension: "interview_written_test", topic: "interview_written_test", summary: "演示：旧面经称有系统设计轮，但已过刷新期，当前轮次未知。", category: "employee_review_interview", tier: "community", confidence: 39, claimType: "reported_claim", verification: "stale", publishedAt: "2026-04-20", supersedesEvidenceId: "demo_interview_older" },
];

function demoEvidence(companyName: string): CandidateCompany360Evidence[] {
  return TOPIC_FIXTURES.map((item) => ({
    evidenceId: item.id,
    dimension: item.dimension,
    researchTopic: item.topic,
    summary: item.summary.replace("公司", companyName),
    sourceUrl: `https://research.example.com/${item.topic}?access_token=demo-never-render#private-fragment`,
    sourceTitle: `${companyName} · ${item.topic} 演示来源`,
    publishedAt: item.publishedAt || "",
    capturedAt: "2026-08-01T09:30:00+08:00",
    sourceCategory: item.category,
    sourceTier: item.tier,
    sourceFamily: `${item.category}:${item.topic}`,
    confidence: item.confidence,
    claimType: item.claimType,
    stance: item.stance || "neutral",
    relation: item.relation || "neutral",
    verificationStatus: item.verification,
    criticality: item.dimension === "legal_regulatory_risk" ? "critical" : "normal",
    supersedesEvidenceId: item.supersedesEvidenceId || "",
    conclusionId: `conclusion:${item.topic}`,
    contradictionGroupId: item.contradictionGroupId || "",
  }));
}

function isolatedWorkspace(
  item: CandidateOpportunityQueryItem,
): CandidateCompany360Workspace {
  return {
    contractVersion: "company_360_workspace_v1",
    availability: "identity_unverified",
    opportunityContext: {
      opportunityId: item.opportunityId,
      companyName: item.companyName,
      jobTitle: item.jobTitle,
      entityId: "",
      identityStatus: "pending",
      identitySharingAllowed: false,
      reason: "演示主体尚未核验；当前页面仅展示这个岗位自己的安全上下文。",
    },
    completionPercent: 0,
    readinessStatus: "researching",
    company: null,
    summary: {
      researchBasicComplete: false,
      whyStillResearching: ["公司主体尚未稳定核验", "证据不能跨岗位共享"],
    },
    dimensions: DEMO_DIMENSIONS.map((dimension) => ({ ...dimension, state: "unknown", evidenceIds: [], unresolvedConflictIds: [], note: "主体未核验，尚无可共享研究结论。" })),
    evidence: [],
    sourceCoverage: {},
    conflicts: [],
    gaps: [
      { code: "identity_unverified", message: "公司主体尚未稳定核验" },
      { code: "cross_job_sharing_blocked", message: "不同岗位证据保持隔离" },
    ],
    nextActions: ["核验法定全称及统一社会信用代码或官网域名", "确认当前岗位与主体绑定"],
    opportunities: [{
      opportunityId: item.opportunityId,
      companyName: item.companyName,
      jobTitle: item.jobTitle,
      status: item.applicationStage,
      applicationStage: item.applicationStage,
      researchState: item.researchState,
      workflowStage: item.workflowStage,
      recommendation: item.nextAction.label,
      requirements: null,
    }],
    candidateDecision: {
      scores: item.scores,
      applicationStrategy: item.applicationStrategy,
      commute: item.location.commute,
      recommendation: item.nextAction,
    },
    artifacts: { resumeVersions: [], firstContactDrafts: [], conversations: [], interviewPlans: [] },
    requirementsIntelligence: null,
    safety: { readOnly: true, externalSearch: false, externalWrite: false, crossJobSharingRequiresVerifiedIdentity: true },
  };
}

export function candidateCompany360WorkspaceDemo(
  snapshot: WorkspaceSnapshot,
  item: CandidateOpportunityQueryItem,
): CandidateCompany360Workspace {
  if (item.opportunityId === "job_4") return isolatedWorkspace(item);
  const companyOpportunities = snapshot.opportunities.filter((opportunity) => opportunity.company === item.companyName);
  const resumeVersions = snapshot.resumes
    .filter((resume) => String(resume.document.target_company || "") === item.companyName || String(resume.document.opportunity_id || "") === item.opportunityId)
    .map((resume) => ({
      resumeId: resume.document.resume_id,
      title: resume.document.title,
      documentKind: resume.document.document_kind,
      revisionCount: resume.revisionCount,
      status: resume.headRevision?.status,
      version: resume.headRevision?.version,
    }));
  const firstContactDrafts = snapshot.applicationDrafts
    .filter((draft) => draft.opportunity_id === item.opportunityId)
    .map((draft) => ({
      draftId: draft.draft_id,
      status: draft.status,
      messageDraft: draft.message_draft,
      nextStep: draft.nextStep,
    }));
  const conversations = snapshot.conversations
    .filter((conversation) => conversation.opportunity_id === item.opportunityId)
    .map((conversation) => ({
      conversationId: conversation.conversation_id,
      recruiterName: conversation.recruiter_name,
      platformId: conversation.platform_id,
      messageCount: conversation.message_count,
      pendingReplyCount: conversation.pending_reply_count,
      lastMessageAt: conversation.last_message_at,
    }));
  const requirementItems = [
    { requirementId: "demo_req_responsibility", category: "responsibility", categoryLabel: "入职后职责", canonicalName: "设计 Agent 状态机", originalText: "设计可评估、可回退的 Agent 工作流", necessity: "required", learnability: "quick", sourceKind: "jd", confidence: 92, candidateComparison: { state: "confirmed_mastery", label: "已确认掌握", reason: "已确认项目证据" } },
    { requirementId: "demo_req_python", category: "required_skill", categoryLabel: "必需技能", canonicalName: "Python", originalText: "熟练使用 Python 开发后端服务", necessity: "required", learnability: "quick", sourceKind: "jd", confidence: 96, candidateComparison: { state: "confirmed_mastery", label: "已确认掌握", reason: "候选人事实与项目证据一致" } },
    { requirementId: "demo_req_evaluation", category: "preferred_skill", categoryLabel: "加分技能", canonicalName: "模型评估", originalText: "有模型评估与线上可观测经验优先", necessity: "preferred", learnability: "quick", sourceKind: "jd", confidence: 84, candidateComparison: { state: "not_mastered", label: "尚未掌握", reason: "尚无已确认事实" } },
    { requirementId: "demo_req_hr", category: "hr_supplement", categoryLabel: "HR 后续补充", canonicalName: "客户现场沟通", originalText: "HR 补充：偶尔需要参与客户现场沟通", necessity: "descriptive", learnability: "unknown", sourceKind: "hr_chat", confidence: 78, candidateComparison: { state: "declared_only", label: "只有声明", reason: "只有候选人声明，证据尚弱" } },
    { requirementId: "demo_req_unknown", category: "unknown", categoryLabel: "未知项", canonicalName: "笔试时长", originalText: "笔试形式与时长尚未披露", necessity: "unknown", learnability: "unknown", sourceKind: "unknown", confidence: 0, candidateComparison: { state: "weak_evidence", label: "证据较弱", reason: "岗位与 HR 均未明确" } },
  ];
  const requirementCategories = [
    ["responsibility", "入职后职责"], ["required_skill", "必需技能"], ["preferred_skill", "加分技能"], ["education", "学历"], ["major", "专业"], ["experience_years", "年限"], ["language", "语言"], ["certificate", "证书"], ["soft_skill", "软技能"], ["work_condition", "工作条件"], ["interview_format", "面试方式"], ["written_test", "笔试"], ["hr_supplement", "HR 后续补充"], ["unknown", "未知项"],
  ] as const;
  return {
    contractVersion: "company_360_workspace_v1",
    availability: "available",
    opportunityContext: {
      opportunityId: item.opportunityId,
      companyName: item.companyName,
      jobTitle: item.jobTitle,
      entityId: `demo_entity_${item.companyName}`,
      identityStatus: "verified",
      identitySharingAllowed: true,
      reason: "演示主体已核验，可在同一主体的岗位间共享当前证据。",
    },
    snapshotId: `company_360:demo_entity_${item.companyName}`,
    entityId: `demo_entity_${item.companyName}`,
    version: 3,
    inputFingerprint: "demo-company-360-fixture",
    completionPercent: 67.5,
    readinessStatus: "researching",
    createdAt: "2026-08-01T09:45:00+08:00",
    company: {
      entityId: `demo_entity_${item.companyName}`,
      version: 2,
      legalName: `${item.companyName}（演示主体）有限公司`,
      aliases: [item.companyName],
      officialDomains: ["company.example.com"],
      unifiedSocialCreditCode: "91310000DEMO000001",
      registeredAddress: { raw_text: "上海市 · 详细地址未在演示夹具中提供", country: "中国", province: "上海市", city: "上海市", district_or_county: "未知" },
      identityConfidence: 94,
      verificationStatus: "verified",
      verificationEvidenceIds: ["demo_identity"],
      verificationNote: "仅用于前端交互演示，不代表真实工商资料。",
      stableIdentityKey: "official_domain:company.example.com",
      createdAt: "2026-07-30T09:00:00+08:00",
    },
    summary: {
      researchBasicComplete: false,
      whyStillResearching: ["经营/发展仍为外部说法", "文化/员工评价存在冲突", "面试/笔试证据已经过期"],
    },
    dimensions: DEMO_DIMENSIONS.map((dimension) => ({ ...dimension, evidenceIds: [...(dimension.evidenceIds || [])], unresolvedConflictIds: [...(dimension.unresolvedConflictIds || [])] })),
    evidence: demoEvidence(item.companyName),
    sourceCoverage: {
      official_regulatory: { records: 2, sourceFamilies: 2, verifiedRecords: 2 },
      company_first_party: { records: 3, sourceFamilies: 3, verifiedRecords: 1 },
      recruitment_platform: { records: 4, sourceFamilies: 3, verifiedRecords: 3 },
      authoritative_news_industry: { records: 3, sourceFamilies: 3, verifiedRecords: 1 },
      employee_review_interview: { records: 2, sourceFamilies: 2, verifiedRecords: 0 },
    },
    conflicts: [{
      conflictId: "demo_culture_conflict",
      dimension: "culture_employee_review",
      severity: "major",
      status: "open",
      evidenceIds: ["demo_culture", "demo_employee_review"],
      resolutionNote: "尚未解决：需增加独立样本，并区分团队与时间范围。",
    }],
    gaps: [
      { code: "dimension_reported", message: "经营/发展：外部说法" },
      { code: "dimension_conflict", message: "文化/员工评价：存在冲突" },
      { code: "dimension_stale", message: "面试/笔试：已过期" },
    ],
    nextActions: ["补充经营状态的独立来源", "解决文化与员工评价冲突", "刷新当前面试与笔试流程"],
    researchPlanning: {
      contractVersion: "2.0",
      mode: "plan_only_no_network",
      plannedCount: 6,
      blockedCount: 1,
      entries: [
        { researchTopic: "legal_operational_regulatory_risk", topicLabel: "法律、经营与监管风险", dimension: "legal_regulatory_risk", currentState: "reported", sourceKind: "government_registry", sourceCategory: "official_regulatory", sourceTier: "primary", status: "planned" },
        { researchTopic: "legal_operational_regulatory_risk", topicLabel: "法律、经营与监管风险", dimension: "legal_regulatory_risk", currentState: "reported", sourceKind: "regulatory_notice", sourceCategory: "official_regulatory", sourceTier: "primary", status: "planned" },
        { researchTopic: "legal_operational_regulatory_risk", topicLabel: "法律、经营与监管风险", dimension: "legal_regulatory_risk", currentState: "reported", sourceKind: "commercial_registry_aggregator", sourceCategory: "official_regulatory", sourceTier: "secondary", status: "blocked_authorization", authorizationRequired: true },
        { researchTopic: "work_culture", topicLabel: "工作文化", dimension: "culture_employee_review", currentState: "conflict", sourceKind: "company_official_site", sourceCategory: "company_first_party", sourceTier: "primary", status: "planned" },
        { researchTopic: "employee_review", topicLabel: "员工评价", dimension: "culture_employee_review", currentState: "conflict", sourceKind: "employee_review", sourceCategory: "employee_review_interview", sourceTier: "community", status: "planned" },
        { researchTopic: "interview_written_test", topicLabel: "面试与笔试", dimension: "interview_written_test", currentState: "stale", sourceKind: "interview_experience", sourceCategory: "employee_review_interview", sourceTier: "community", status: "planned" },
        { researchTopic: "interview_written_test", topicLabel: "面试与笔试", dimension: "interview_written_test", currentState: "stale", sourceKind: "recruitment_job_page", sourceCategory: "recruitment_platform", sourceTier: "secondary", status: "planned" },
      ],
    },
    opportunities: companyOpportunities.map((opportunity) => ({
      opportunityId: opportunity.id,
      companyName: opportunity.company,
      jobTitle: opportunity.title,
      status: opportunity.status,
      applicationStage: opportunity.status,
      researchState: opportunity.hasJd ? "partial" : "missing",
      workflowStage: opportunity.nextAction ? "action_ready" : "unknown",
      recommendation: opportunity.nextAction || "未知",
      requirements: opportunity.id === item.opportunityId ? [
        { category: "responsibility", importance: "required", text: "构建可评估的 Agent 工作流", sourceKind: "jd" },
        { category: "skill", importance: "required", text: "Python、RAG 与工具调用", sourceKind: "jd" },
        { category: "condition", importance: "unknown", text: "具体作息尚待 HR 确认", sourceKind: "unknown" },
      ] : null,
    })),
    candidateDecision: {
      scores: item.scores,
      preferenceJudgment: item.preferenceJudgment,
      applicationStrategy: item.applicationStrategy,
      commute: item.location.commute,
      recommendation: item.nextAction,
      unknowns: item.unknowns,
    },
    artifacts: {
      resumeVersions,
      firstContactDrafts,
      conversations,
      interviewPlans: item.opportunityId === "job_1" ? [{ planId: "demo_interview_plan", title: "二面：Agent 可靠性", status: "planned", startsAt: "2026-08-06T14:00:00+08:00", mode: "online" }] : [],
    },
    requirementsIntelligence: {
      contractVersion: "2.0",
      jobPanel: {
        opportunityId: item.opportunityId,
        companyName: item.companyName,
        jobTitle: item.jobTitle,
        requirements: requirementItems,
        sections: requirementCategories.map(([category, label]) => {
          const items = requirementItems.filter((requirement) => requirement.category === category);
          return { category, label, informationState: items.length ? "known" : "unknown", count: items.length, items };
        }),
      },
      companyPanel: { identityState: "verified", crossJobRequirementSharing: true },
      market: { coveragePercent: 83, companyCount: 12 },
      consumerViews: { company360: { opportunityId: item.opportunityId }, interview: { possibleInterviewTopics: ["demo_req_python", "demo_req_evaluation"] } },
    },
    safety: { readOnly: true, externalSearch: false, externalWrite: false, crossJobSharingRequiresVerifiedIdentity: true },
  };
}
