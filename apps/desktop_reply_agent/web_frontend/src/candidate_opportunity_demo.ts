import type {
  CandidateJobQueryFilters,
  CandidateJobQueryResponse,
  CandidateJobSortItem,
  CandidateOpportunityCompensation,
  CandidateOpportunityDecisionWorkspace,
  CandidateOpportunityQueryItem,
} from "./api";
import { candidateLocationDemoSnapshot } from "./candidate_location_demo";
import type { Opportunity, WorkspaceSnapshot } from "./types";

const DEMO_COMPENSATION_PROJECTIONS: Record<string, {
  monthlyLowK: number;
  monthlyHighK: number;
  salaryMonths: number;
  fixedAnnualLowWan: number;
  fixedAnnualHighWan: number;
}> = {
  job_1: { monthlyLowK: 25, monthlyHighK: 40, salaryMonths: 12, fixedAnnualLowWan: 30, fixedAnnualHighWan: 48 },
  job_2: { monthlyLowK: 22, monthlyHighK: 38, salaryMonths: 12, fixedAnnualLowWan: 26.4, fixedAnnualHighWan: 45.6 },
  job_3: { monthlyLowK: 28, monthlyHighK: 45, salaryMonths: 12, fixedAnnualLowWan: 33.6, fixedAnnualHighWan: 54 },
  job_4: { monthlyLowK: 20, monthlyHighK: 35, salaryMonths: 12, fixedAnnualLowWan: 24, fixedAnnualHighWan: 42 },
};

function demoCompensation(opportunity: Opportunity): CandidateOpportunityCompensation {
  const fixture = DEMO_COMPENSATION_PROJECTIONS[opportunity.id];
  const low = opportunity.salaryPreference.annual_cash_low_wan ?? fixture?.fixedAnnualLowWan ?? null;
  const high = opportunity.salaryPreference.annual_cash_high_wan ?? fixture?.fixedAnnualHighWan ?? null;
  const known = typeof low === "number" && typeof high === "number";
  const source = {
    sourceId: `demo:${opportunity.id}:salary_text`,
    origin: "demo_fixture",
    reference: "demo_fixture.compensationProjection",
    excerpt: opportunity.salary,
  };
  return {
    contractVersion: "1.0",
    currency: "CNY",
    displayUnit: "wan_per_year",
    monthlySalary: {
      state: opportunity.salary ? "sourced_range" : "unknown",
      lowK: opportunity.salaryPreference.salary_low_k ?? fixture?.monthlyLowK ?? null,
      highK: opportunity.salaryPreference.salary_high_k ?? fixture?.monthlyHighK ?? null,
      source: opportunity.salary ? source : null,
    },
    salaryMonths: {
      state: opportunity.salaryPreference.salary_months_low || fixture ? "demo_fixture" : "unknown",
      low: opportunity.salaryPreference.salary_months_low ?? fixture?.salaryMonths ?? null,
      high: opportunity.salaryPreference.salary_months_high ?? fixture?.salaryMonths ?? null,
      guaranteed: false,
      source: opportunity.salary ? source : null,
    },
    fixedAnnualCash: {
      state: known ? "demo_sourced_range" : "unknown",
      lowWan: low,
      highWan: high,
      basis: known ? "demo_workspace_salary_projection" : "salary_not_quantified",
    },
    estimatedTotalAnnualIncome: {
      state: known ? "demo_partial_estimate" : "unknown",
      lowWan: low,
      highWan: high,
      includedComponentCodes: [],
      notGuaranteed: true,
    },
    components: [{
      code: "performance_bonus",
      label: "绩效/年终奖金",
      state: "disclosed_unquantified",
      annualCashRangeWan: null,
      includedInEstimatedTotal: false,
      calculation: "amount_or_period_not_quantified",
      source,
    }],
    excludedUnknownComponentCodes: ["performance_bonus", "equity", "non_cash_benefits"],
    sources: opportunity.salary ? [source] : [],
    policy: {
      fixedAndEstimatedSeparated: true,
      onlySourcedJdHrUserCashEntersEstimate: true,
      unknownPerformanceEquityAndBenefitsExcluded: true,
    },
  };
}

function demoNextAction(opportunity: Opportunity) {
  const explicit = opportunity.nextAction.trim();
  return {
    code: explicit ? "review_demo_next_action" : "collect_missing_job_data",
    label: explicit || "补充岗位信息",
    executable: Boolean(explicit),
    executionKind: explicit ? "audited_local_work_item" : "none",
    reason: explicit ? "来自已保存的下一步安排" : "需要先补充岗位说明",
    missingData: opportunity.hasJd ? [] : ["job_description"],
    generatedBecause: explicit ? "saved_next_action" : "missing_job_description",
    externalSideEffect: false as const,
  };
}

function demoQueryItem(opportunity: Opportunity): CandidateOpportunityQueryItem {
  const compensation = demoCompensation(opportunity);
  const assessment = opportunity.assessment;
  const lane = assessment?.applicationLane && ["primary", "stretch", "hold", "excluded"].includes(assessment.applicationLane)
    ? assessment.applicationLane as "primary" | "stretch" | "hold" | "excluded"
    : "hold";
  return {
    opportunityId: opportunity.id,
    companyName: opportunity.company,
    jobTitle: opportunity.title,
    city: opportunity.city,
    salaryText: opportunity.salary,
    source: opportunity.platform || "demo_fixture",
    applicationChannel: opportunity.platform || null,
    sourceUrl: "",
    updatedAt: "2026-08-01T08:00:00+08:00",
    applicationStage: opportunity.status,
    researchState: opportunity.hasJd ? "partial" : "missing",
    workflowStage: opportunity.nextAction ? "action_ready" : "needs_job_detail",
    jdFreshnessState: opportunity.hasJd ? "current" : "unknown",
    dataQualityState: opportunity.hasJd ? "partial" : "unknown",
    employmentType: null,
    hiringRelationship: {
      type: "unknown",
      label: "用工主体待确认",
      confidence: 0,
      riskState: "unknown",
      signals: [],
      contractEntity: null,
      worksiteEntity: null,
      requiresManualReview: false,
      verificationQuestions: [],
    },
    industry: null,
    companyStage: null,
    workMode: null,
    workSchedule: null,
    travelState: null,
    interviewFormat: null,
    writtenTestState: null,
    location: {
      opportunityLocation: opportunity.city
        ? { city: { code: "", name: opportunity.city, catalogSource: "demo_workspace", catalogAsOf: "2026-08-01" } }
        : null,
      commute: {
        assessmentId: `demo_commute_${opportunity.id}`,
        profileId: "primary",
        opportunityId: opportunity.id,
        state: opportunity.city ? "administrative" : "unknown",
        transportMode: "",
        oneWayMinutesRange: null,
        straightLineKm: null,
        providerName: "",
        confidence: "unknown",
        meetsPreference: null,
        annualCommuteHoursRange: null,
        reasonCodes: opportunity.city ? ["provider_unavailable", "administrative_only"] : ["address_insufficient"],
        createdAt: "2026-08-01T08:00:00+08:00",
      },
    },
    compensation,
    compensationComponentStates: {
      deterministic_bonus: "missing",
      signing_bonus: "missing",
      performance_bonus_range: "unquantified",
      cash_allowance: "missing",
      equity: "unquantified",
      non_cash_benefits: "unquantified",
    },
    scores: {
      total: opportunity.score,
      fit: assessment?.scorecard.fit?.score ?? null,
      salary: assessment?.scorecard.salary?.score ?? null,
      company: assessment?.scorecard.company?.score ?? null,
      competition: assessment?.scorecard.competition?.score ?? null,
      longTerm: assessment?.scorecard.longTerm?.score ?? null,
      commute: null,
    },
    research: {
      state: opportunity.hasJd ? "partial" : "missing",
      confidence: null,
      confidenceState: "unknown",
      riskState: "unknown",
      missingCoreCategories: ["company", "role", "risk"],
    },
    requirements: {
      educationLevels: [],
      majors: [],
      experienceYearsMin: null,
      experienceYearsMax: null,
      keySkillGaps: assessment?.blockingGaps || [],
    },
    hrActivity: opportunity.recruiterActivity
      ? { recruiterName: opportunity.recruiter, ...opportunity.recruiterActivity }
      : { recruiterName: opportunity.recruiter },
    preferenceJudgment: {
      state: opportunity.salaryPreference.state === "below_floor" ? "mismatch" : "partial",
      salaryFloor: {
        state: opportunity.salaryPreference.state,
        listedLowerK: opportunity.salaryPreference.salary_low_k ?? null,
      },
      cityState: "unknown",
      employmentTypeState: "unknown",
      hiringRelationshipState: "unknown",
      matchedIndustries: opportunity.workScenarioPreference.matched_scenarios || [],
      viewBasis: {
        endpoint: `/api/jobs/${opportunity.id}/decision-workspace`,
        sections: ["candidatePreferences", "compensationAndConditions", "commute"],
      },
    },
    applicationStrategy: {
      lane,
      sourceLane: lane,
      gateState: assessment?.gateState || "needs_research",
      thresholds: Object.fromEntries(Object.entries(assessment?.scorecard || {}).map(([key, value]) => [key, value.minimum])),
      criticalFloor: Math.min(...Object.values(assessment?.scorecard || {}).map((item) => item.critical), 20),
      gatePenalty: assessment?.gatePenalty || 0,
      reasons: assessment?.applicationLaneReasons || ["演示岗位等待服务端策略刷新"],
      evidenceCompensationActions: assessment?.evidenceCompensationActions || [],
      stretch: {
        allowed: lane === "stretch",
        policy: "experience_shortfall_1_to_3_years_only",
        reason: lane === "stretch" ? "demo_visible_experience_gap" : "not_an_eligible_experience_only_stretch",
      },
      hardConstraintsOverridden: false,
      viewBasis: {
        endpoint: `/api/jobs/${opportunity.id}/decision-workspace`,
        sections: ["applicationStrategy", "candidateFit", "requirements", "research"],
      },
    },
    nextAction: demoNextAction(opportunity),
    unknowns: [
      ...(!opportunity.hasJd ? [{ code: "job_description", reason: "demo_job_detail_missing" }] : []),
      { code: "research_confidence", reason: "demo_research_not_verified" },
    ],
  };
}

export function candidateOpportunityQueryDemo(
  snapshot: WorkspaceSnapshot,
  filters: CandidateJobQueryFilters,
  sort: CandidateJobSortItem[],
): CandidateJobQueryResponse {
  const all = snapshot.opportunities
    .filter((item) => filters.includeArchived || item.active)
    .map(demoQueryItem);
  const query = filters.query?.trim().toLocaleLowerCase() || "";
  const items = all.filter((item) => {
    if (query && !`${item.companyName} ${item.jobTitle} ${item.city} ${item.source}`.toLocaleLowerCase().includes(query)) return false;
    let criterionCount = 0;
    let unknownCriterionCount = 0;
    const criterion = (known: boolean, matched: boolean) => {
      criterionCount += 1;
      if (!known) {
        unknownCriterionCount += 1;
        return filters.unknownPolicy !== "exclude";
      }
      return matched;
    };
    const listCriterion = (selected: string[] | undefined, actual: string | string[] | null | undefined) => {
      if (!selected?.length) return true;
      const values = Array.isArray(actual) ? actual.filter(Boolean) : actual ? [actual] : [];
      return criterion(values.length > 0, values.some((value) => selected.includes(value)));
    };
    const numberCriterion = (
      target: number | undefined,
      actual: number | null | undefined,
      compare: (actualValue: number, targetValue: number) => boolean,
    ) => typeof target !== "number" || criterion(typeof actual === "number", typeof actual === "number" && compare(actual, target));
    const location = item.location.opportunityLocation && typeof item.location.opportunityLocation === "object"
      ? item.location.opportunityLocation as Record<string, unknown>
      : {};
    const divisionCode = (field: string) => {
      const value = location[field];
      return value && typeof value === "object" && "code" in value ? String((value as { code?: unknown }).code || "") : "";
    };
    const hrValue = (...keys: string[]) => {
      for (const key of keys) {
        const value = item.hrActivity[key];
        if (typeof value === "string" && value) return value;
      }
      return "";
    };
    const commute = item.location.commute;
    const commuteMinutes = commute.state === "route" ? commute.oneWayMinutesRange?.max ?? null : null;
    const radiusKm = commute.state === "straight_line" ? commute.straightLineKm : null;
    const salary = item.compensation;
    const componentCodes = salary.components.map((component) => component.code);
    const componentStates = Object.values(item.compensationComponentStates);
    const scores = filters.scoreMinimums || {};
    const scoreChecks = (Object.entries(scores) as Array<[keyof typeof scores, number]>).every(([key, minimum]) => criterion(typeof item.scores[key] === "number", typeof item.scores[key] === "number" && item.scores[key]! >= minimum));

    const matched = [
      listCriterion(filters.applicationStages, item.applicationStage),
      listCriterion(filters.researchStates, item.researchState),
      listCriterion(filters.workflowStages, item.workflowStage),
      listCriterion(filters.provinceCodes, divisionCode("province")),
      listCriterion(filters.cityCodes, divisionCode("city")),
      listCriterion(filters.districtCodes, divisionCode("district")),
      listCriterion(filters.countyCodes, divisionCode("county")),
      numberCriterion(filters.nearbyRadiusKmMax, radiusKm, (actual, target) => actual <= target),
      numberCriterion(filters.commuteMinutesMax, commuteMinutes, (actual, target) => actual <= target),
      listCriterion(filters.commuteStates, commute.state),
      numberCriterion(filters.monthlySalaryLowKMin, salary.monthlySalary.lowK, (actual, target) => actual >= target),
      numberCriterion(filters.monthlySalaryLowKMax, salary.monthlySalary.lowK, (actual, target) => actual <= target),
      numberCriterion(filters.salaryMonthsMin, salary.salaryMonths.low, (actual, target) => actual >= target),
      numberCriterion(filters.salaryMonthsMax, salary.salaryMonths.low, (actual, target) => actual <= target),
      numberCriterion(filters.fixedAnnualCashLowWanMin, salary.fixedAnnualCash.lowWan, (actual, target) => actual >= target),
      numberCriterion(filters.fixedAnnualCashLowWanMax, salary.fixedAnnualCash.lowWan, (actual, target) => actual <= target),
      numberCriterion(filters.estimatedTotalAnnualIncomeLowWanMin, salary.estimatedTotalAnnualIncome.lowWan, (actual, target) => actual >= target),
      numberCriterion(filters.estimatedTotalAnnualIncomeLowWanMax, salary.estimatedTotalAnnualIncome.lowWan, (actual, target) => actual <= target),
      listCriterion(filters.industries, item.industry),
      listCriterion(filters.companyStages, item.companyStage),
      listCriterion(filters.employmentTypes, item.employmentType),
      listCriterion(filters.hiringRelationshipTypes, item.hiringRelationship.type),
      listCriterion(filters.workModes, item.workMode),
      listCriterion(filters.workSchedules, item.workSchedule),
      listCriterion(filters.travelStates, item.travelState),
      listCriterion(filters.interviewFormats, item.interviewFormat),
      listCriterion(filters.writtenTestStates, item.writtenTestState),
      scoreChecks,
      listCriterion(filters.applicationLanes, item.applicationStrategy.lane),
      listCriterion(filters.researchConfidenceStates, item.research.confidenceState),
      listCriterion(filters.riskStates, item.research.riskState),
      listCriterion(filters.educationLevels, item.requirements.educationLevels),
      listCriterion(filters.majors, item.requirements.majors),
      numberCriterion(filters.requiredExperienceYearsMin, item.requirements.experienceYearsMin, (actual, target) => actual >= target),
      numberCriterion(filters.requiredExperienceYearsMax, item.requirements.experienceYearsMax, (actual, target) => actual <= target),
      listCriterion(filters.keySkillGaps, item.requirements.keySkillGaps),
      listCriterion(filters.hrActivityStates, hrValue("bucket", "activityBucket", "activityState")),
      listCriterion(filters.replyStates, hrValue("replyState")),
      listCriterion(filters.jdFreshnessStates, item.jdFreshnessState),
      listCriterion(filters.platforms, item.source),
      listCriterion(filters.applicationChannels, item.applicationChannel),
      listCriterion(filters.compensationComponentCodes, componentCodes),
      listCriterion(filters.compensationComponentStates, componentStates),
    ].every(Boolean);
    if (!matched) return false;
    if (filters.unknownPolicy === "only") {
      return criterionCount ? unknownCriterionCount > 0 : item.unknowns.length > 0;
    }
    return true;
  }).sort((left, right) => {
    const sortValue = (item: CandidateOpportunityQueryItem, field: CandidateJobSortItem["field"]): string | number | null => {
      if (field === "updatedAt") return item.updatedAt || null;
      if (field === "totalScore") return item.scores.total;
      if (field === "fitScore") return item.scores.fit;
      if (field === "salaryScore") return item.scores.salary;
      if (field === "companyScore") return item.scores.company;
      if (field === "competitionScore") return item.scores.competition;
      if (field === "longTermScore") return item.scores.longTerm;
      if (field === "monthlySalaryLowK") return item.compensation.monthlySalary.lowK;
      if (field === "salaryMonths") return item.compensation.salaryMonths.low;
      if (field === "fixedAnnualCashLowWan") return item.compensation.fixedAnnualCash.lowWan;
      if (field === "estimatedTotalAnnualIncomeLowWan") return item.compensation.estimatedTotalAnnualIncome.lowWan;
      if (field === "commuteMinutes") return item.location.commute.oneWayMinutesRange?.max ?? null;
      if (field === "nearbyRadiusKm") return item.location.commute.straightLineKm;
      if (field === "researchConfidence") return item.research.confidence;
      if (field === "hrActivityScore") {
        const score = item.hrActivity.score ?? item.hrActivity.activityScore;
        return typeof score === "number" ? score : null;
      }
      if (field === "applicationStage") return item.applicationStage;
      if (field === "researchState") return item.researchState;
      return item.workflowStage;
    };
    for (const sortItem of sort) {
      const leftValue = sortValue(left, sortItem.field);
      const rightValue = sortValue(right, sortItem.field);
      const leftUnknown = leftValue === null || leftValue === "";
      const rightUnknown = rightValue === null || rightValue === "";
      if (leftUnknown !== rightUnknown) return leftUnknown === (sortItem.unknowns === "first") ? -1 : 1;
      if (leftUnknown || rightUnknown || leftValue === rightValue) continue;
      const comparison = typeof leftValue === "number" && typeof rightValue === "number"
        ? leftValue - rightValue
        : String(leftValue).localeCompare(String(rightValue), "zh-CN");
      return sortItem.direction === "asc" ? comparison : -comparison;
    }
    return left.companyName.localeCompare(right.companyName, "zh-CN");
  });
  return {
    contractVersion: "1.0",
    items,
    count: items.length,
    matchedCount: items.length,
    totalCount: all.length,
    filters,
    sort,
    unknownSemantics: { unknownIsZero: false, unknownIsPass: false, policy: filters.unknownPolicy },
    capabilities: { filterFields: [], sortFields: [], savedPresets: true },
    safety: { readOnly: true, externalWritesEnabled: false },
  };
}

export function candidateOpportunityDecisionWorkspaceDemo(
  snapshot: WorkspaceSnapshot,
  item: CandidateOpportunityQueryItem,
): CandidateOpportunityDecisionWorkspace {
  const opportunity = snapshot.opportunities.find((candidate) => candidate.id === item.opportunityId);
  const compensation = item.compensation;
  const missingInformation = item.unknowns.map((unknown) => ({ ...unknown }));
  return {
    contractVersion: "1.1-demo",
    generatedAt: "2026-08-01T08:00:00+08:00",
    opportunity: {
      opportunityId: item.opportunityId,
      companyName: item.companyName,
      jobTitle: item.jobTitle,
      city: item.city,
      salaryText: item.salaryText,
      employmentType: item.employmentType,
      status: item.applicationStage,
      dataQualityState: item.dataQualityState,
      source: item.source,
      sourceUrl: item.sourceUrl,
      sourceTitle: `${item.companyName} · ${item.jobTitle}`,
      updatedAt: item.updatedAt,
      lastVerifiedAt: "",
      expiresAt: "",
    },
    decision: {
      code: item.applicationStrategy.lane,
      label: item.applicationStrategy.lane,
      reasons: item.applicationStrategy.reasons,
      viewBasis: { sections: ["candidateFit", "requirements", "research", "compensationAndConditions"] },
    },
    preferenceJudgment: item.preferenceJudgment,
    applicationStrategy: item.applicationStrategy,
    candidatePreferences: {
      targetRoles: snapshot.profile.targetRoles,
      preferredCities: snapshot.profile.preferredCities,
      preferredIndustries: snapshot.profile.preferredIndustries,
      hardConstraints: { personalConstraints: snapshot.profile.personalConstraints || "" },
    },
    freshness: {
      inputsCurrent: false,
      analysisState: "demo_fixture",
      staleReasons: ["演示数据不代表真实服务结论"],
    },
    candidateFit: {
      assessmentAvailable: Boolean(opportunity?.assessment),
      assessmentCurrent: false,
      totalScore: item.scores.total,
      effectiveScore: item.scores.total,
      weightedScore: opportunity?.assessment?.weightedScore ?? null,
      gatePenalty: item.applicationStrategy.gatePenalty,
      scoreBreakdown: {
        fit: item.scores.fit,
        salary: item.scores.salary,
        company: item.scores.company,
        competition: item.scores.competition,
        longTerm: item.scores.longTerm,
      },
      matchedSkills: [],
      quickLearnGaps: [],
      blockingGaps: item.requirements.keySkillGaps,
      applicationLane: item.applicationStrategy.lane,
      applicationLaneReasons: item.applicationStrategy.reasons,
      evidenceCompensationActions: item.applicationStrategy.evidenceCompensationActions,
      interviewFocus: [],
      recommendation: opportunity?.assessment?.recommendation || "演示数据等待真实评分",
      explanation: opportunity?.assessment?.explanation || "未知",
    },
    requirements: {
      count: 0,
      items: [],
      candidateEvidenceMap: [],
      mappingRule: "演示岗位不虚构岗位要求；真实模式从决策工作区按来源读取。",
    },
    research: {
      evidenceCount: 0,
      verifiedCoveragePercent: 0,
      missingVerifiedCoreCategories: ["company", "role", "risk"],
      verifiedNegativeRisks: [],
      reportedNegativeRisks: [],
      citations: [],
      nextResearchCategories: ["company", "role", "risk"],
    },
    compensationAndConditions: {
      salaryText: item.salaryText,
      compensation,
      fixedAnnualCash: compensation.fixedAnnualCash,
      estimatedTotalAnnualIncome: compensation.estimatedTotalAnnualIncome,
      city: item.city,
      employmentType: item.employmentType,
      workSchedule: item.workSchedule || "",
      travelRequirements: [],
      salaryBenefitsEvidence: [],
      interviewFormat: item.interviewFormat || "",
      writtenTest: item.writtenTestState || "",
      interviewDifficulty: "",
      interviewTopics: "",
    },
    commute: item.location,
    jobDescriptionAndRequirements: {
      jdText: "",
      roleResponsibilities: "",
      requirements: [],
      source: { origin: "demo_fixture", sourceUrl: "", sourceTitle: "" },
    },
    recruitmentProcess: {
      candidatePreference: candidateLocationDemoSnapshot.recruitmentProcessPreference,
      job: { interviewFormat: item.interviewFormat, writtenTest: item.writtenTestState },
    },
    application: { lane: item.applicationStrategy.lane, ready: false },
    workflow: { stage: item.workflowStage },
    stages: {
      applicationStage: item.applicationStage,
      researchState: item.researchState,
      workflowStage: item.workflowStage,
    },
    missingInformation,
    conflictsAndUnknowns: { conflicts: [], unknowns: missingInformation },
    sources: compensation.sources.map((source) => ({
      sourceId: source.sourceId,
      origin: source.origin,
      reference: source.reference,
      title: source.excerpt,
    })),
    nextAction: item.nextAction,
    bindings: {},
    safety: {
      readOnly: true,
      liveExternalWritesEnabled: false,
      messageSendingEnabled: false,
      applicationSubmissionEnabled: false,
      humanReviewRequiredBeforeExternalAction: true,
    },
    dossierFingerprint: `demo_${item.opportunityId}`,
  };
}
