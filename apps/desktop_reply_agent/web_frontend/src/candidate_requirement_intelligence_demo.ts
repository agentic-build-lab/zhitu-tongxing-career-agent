import type {
  CandidateOpportunityQueryItem,
  CandidateRequirementCategory,
  CandidateRequirementComparisonState,
  CandidateRequirementIntelligenceItem,
  CandidateRequirementIntelligenceWorkspace,
  CandidateRequirementMarketStatistic,
  CandidateRequirementSection,
} from "./api";

const CATEGORY_LABELS: Array<[CandidateRequirementCategory, string]> = [
  ["responsibility", "入职后职责"],
  ["required_skill", "必需技能"],
  ["preferred_skill", "加分技能"],
  ["education", "学历"],
  ["major", "专业"],
  ["experience_years", "年限"],
  ["language", "语言"],
  ["certificate", "证书"],
  ["soft_skill", "软技能"],
  ["work_condition", "工作条件"],
  ["interview_format", "面试方式"],
  ["written_test", "笔试"],
  ["hr_supplement", "HR 后续补充"],
  ["unknown", "未知项"],
];

function item(
  opportunityId: string,
  category: CandidateRequirementCategory,
  canonicalName: string,
  originalText: string,
  state: CandidateRequirementComparisonState,
  options: Partial<CandidateRequirementIntelligenceItem> = {},
): CandidateRequirementIntelligenceItem {
  const requirementId = `demo_requirement_${category}_${canonicalName.length}`;
  const hardConstraint = ["education", "major", "experience_years", "work_condition"].includes(category);
  return {
    requirementId,
    opportunityId,
    category,
    categoryLabel: CATEGORY_LABELS.find(([code]) => code === category)?.[1] || "未知项",
    canonicalName,
    originalText,
    necessity: category === "preferred_skill" ? "preferred" : category === "responsibility" ? "descriptive" : "required",
    learnability: hardConstraint ? "constraint" : "medium",
    hardConstraint,
    learningTaskEligible: !hardConstraint && ["required_skill", "preferred_skill", "language", "certificate", "soft_skill"].includes(category),
    sourceKind: category === "hr_supplement" ? "hr_chat" : "jd",
    capturedAt: "2026-08-01T09:00:00+08:00",
    confidence: 88,
    derived: false,
    eligibleForMarketStatistics: true,
    source: {
      referenceType: "job_requirement",
      referenceId: requirementId,
      opportunityId,
      certainty: category === "hr_supplement" ? "reported_requirement" : "reported_requirement",
      safeForLocalConsumers: true,
    },
    candidateComparison: state ? {
      state: state as NonNullable<CandidateRequirementIntelligenceItem["candidateComparison"]>["state"],
      label: {
        confirmed_mastery: "已确认掌握",
        declared_only: "只有声明",
        weak_evidence: "证据较弱",
        not_mastered: "尚未掌握",
        not_quickly_learnable: "不可快速补齐",
      }[state] || "未知",
      basis: state === "confirmed_mastery" ? "confirmed_candidate_evidence" : "demo_candidate_comparison",
      evidenceRefs: state === "confirmed_mastery" ? [{ claimId: "demo_claim", evidenceId: "demo_evidence", evidenceType: "project" }] : [],
    } : null,
    marketContext: [],
    ...options,
  };
}

function sections(items: CandidateRequirementIntelligenceItem[]): CandidateRequirementSection[] {
  return CATEGORY_LABELS.map(([category, label]) => {
    const categoryItems = items.filter((value) => value.category === category);
    return {
      category,
      label,
      informationState: categoryItems.length ? "known" : "unknown",
      count: categoryItems.length,
      items: categoryItems,
    };
  });
}

function statistic(
  category: CandidateRequirementCategory,
  canonicalName: string,
  jobCount: number,
  companyCount: number,
): CandidateRequirementMarketStatistic {
  return {
    signalId: `demo_signal_${category}_${canonicalName.length}`,
    category,
    categoryLabel: CATEGORY_LABELS.find(([code]) => code === category)?.[1] || "未知项",
    canonicalName,
    jobCount,
    jobCoveragePercent: Math.round(jobCount / 12 * 100),
    companyCount,
    companyCoveragePercent: Math.round(companyCount / 9 * 100),
    requiredJobCount: Math.max(1, jobCount - 1),
    preferredJobCount: jobCount > 1 ? 1 : 0,
    descriptiveJobCount: 0,
    opportunityIds: [],
    requirementIds: [],
    sourceKinds: ["jd", "hr_chat"],
    sampleWindow: { from: "2026-07-01T00:00:00+08:00", to: "2026-08-01T09:00:00+08:00" },
    sources: [],
  };
}

export function candidateRequirementIntelligenceDemo(
  opportunity: CandidateOpportunityQueryItem,
): CandidateRequirementIntelligenceWorkspace {
  const items = [
    item(opportunity.opportunityId, "responsibility", "企业知识检索与 Agent 工作流", "负责企业知识检索、工具调用、结果审计和失败降级。", "confirmed_mastery"),
    item(opportunity.opportunityId, "required_skill", "Python 与 RAG", "熟练使用 Python，具备 RAG 项目经验。", "weak_evidence"),
    item(opportunity.opportunityId, "preferred_skill", "工业场景理解", "有制造或能源行业智能化经验优先。", "not_mastered"),
    item(opportunity.opportunityId, "education", "本科及以上", "计算机、自动化或相关专业本科及以上。", "not_quickly_learnable"),
    item(opportunity.opportunityId, "interview_format", "技术面试", "两轮线上技术面试，后续形式待 HR 确认。", "declared_only"),
    item(opportunity.opportunityId, "written_test", "Python 编程题", "包含一场限时 Python 编程题。", "not_mastered"),
    item(opportunity.opportunityId, "hr_supplement", "现场出勤频率", "HR 补充：每周至少三天现场办公。", "not_quickly_learnable"),
  ];
  const statistics = [
    statistic("required_skill", "Python", 10, 8),
    statistic("required_skill", "RAG", 7, 6),
    statistic("responsibility", "工具调用与结果审计", 5, 5),
    statistic("education", "本科及以上", 8, 7),
    statistic("experience_years", "3 年相关经验", 6, 5),
  ];
  const market = {
    contractVersion: "2.0" as const,
    inputFingerprint: "demo_market_requirement_intelligence_v2",
    coverage: {
      eligibleJobCount: 12,
      jobsWithStructuredRequirements: 11,
      jobCoveragePercent: 92,
      deduplicatedCompanySampleCount: 9,
      totalSignalCount: statistics.length,
      returnedSignalCount: statistics.length,
      truncated: false,
    },
    sampleWindow: { from: "2026-07-01T00:00:00+08:00", to: "2026-08-01T09:00:00+08:00" },
    identity: {
      verifiedOpportunityCount: 8,
      unverifiedOpportunityCount: 4,
      companyNameDeduplicationAllowed: false as const,
      deduplicationPolicy: "仅稳定主体 ID 去重；同名但未核实的岗位仍作为独立样本。",
    },
    statistics,
    marketCommonSignals: statistics.slice(0, 4),
    sharedConsumerSignals: {},
  };
  return {
    contractVersion: "2.0",
    inputFingerprint: `demo_requirement_intelligence_${opportunity.opportunityId}`,
    generatedAt: "2026-08-01T09:00:00+08:00",
    profileId: "primary",
    jobPanel: {
      opportunityId: opportunity.opportunityId,
      companyName: opportunity.companyName,
      jobTitle: opportunity.jobTitle,
      requirementCount: items.length,
      requirements: items,
      sections: sections(items),
      questionsAnswered: {
        postHireResponsibilities: items.filter((value) => value.category === "responsibility").map((value) => value.requirementId),
        requiredCapabilities: items.filter((value) => ["required_skill", "preferred_skill"].includes(value.category)).map((value) => value.requirementId),
        possibleInterviewTopics: items.filter((value) => ["responsibility", "required_skill", "preferred_skill", "interview_format", "written_test", "hr_supplement"].includes(value.category)).map((value) => value.requirementId),
        candidateGaps: items.filter((value) => value.candidateComparison && value.candidateComparison.state !== "confirmed_mastery").map((value) => value.requirementId),
      },
    },
    companyPanel: {
      identity: { state: "verified", crossJobSharingAllowed: true },
      opportunityIds: [opportunity.opportunityId],
      opportunityCount: 1,
      requirementCount: items.length,
      crossJobRequirementSharing: true,
      sections: sections(items),
      specificity: {
        state: "available",
        reason: "演示中仅按稳定主体 ID 比较，不按公司名称合并。",
        marketCommonSignals: statistics.slice(0, 3),
        companySpecificSignals: [statistic("preferred_skill", "工业场景理解", 1, 1)],
      },
    },
    market,
    consumerViews: {
      interview: { requirements: items.map((value) => ({ requirementId: value.requirementId })) },
      learning: {
        actions: items.filter((value) => value.learningTaskEligible && value.candidateComparison?.state !== "confirmed_mastery").map((value) => ({ requirementId: value.requirementId, actionType: "learn_and_practice", state: "draft_proposal" })),
        hardConstraintExclusions: items.filter((value) => value.hardConstraint).map((value) => ({ requirementId: value.requirementId, reason: "硬约束不能伪装为短期学习任务。" })),
        reviewRequired: true,
      },
    },
    candidateStateCatalog: [
      { code: "confirmed_mastery", label: "已确认掌握" },
      { code: "declared_only", label: "只有声明" },
      { code: "weak_evidence", label: "证据较弱" },
      { code: "not_mastered", label: "尚未掌握" },
      { code: "not_quickly_learnable", label: "不可快速补齐" },
    ],
    safety: {
      readOnly: true,
      externalSearch: false,
      externalWrite: false,
      learningPlansAutoActivated: false,
      hardConstraintsNeverBecomeLearningTasks: true,
      companyNameDeduplicationAllowed: false,
    },
  };
}
