import type { CandidateClaim, CandidateDocument, WorkspaceSnapshot } from "./types";

interface CandidateWebSession {
  csrfToken: string;
}

let candidateWebSessionPromise: Promise<CandidateWebSession> | undefined;

async function candidateWebSession(
  forceRefresh = false,
): Promise<CandidateWebSession> {
  if (forceRefresh) candidateWebSessionPromise = undefined;
  if (!candidateWebSessionPromise) {
    candidateWebSessionPromise = fetch("/api/session", {
      cache: "no-store",
      credentials: "same-origin",
    }).then(async (response) => {
      const payload = (await response.json().catch(() => ({}))) as {
        csrfToken?: string;
        error?: string;
      };
      if (!response.ok || !payload.csrfToken) {
        throw new Error(
          payload.error || `本地安全会话初始化失败（${response.status}）`,
        );
      }
      return { csrfToken: payload.csrfToken };
    });
  }
  return candidateWebSessionPromise;
}

async function candidateFetch(
  path: string,
  init: RequestInit = {},
  retrySession = true,
): Promise<Response> {
  const method = (init.method || "GET").toUpperCase();
  const headers = new Headers(init.headers);
  if (method !== "GET" && method !== "HEAD") {
    const session = await candidateWebSession();
    headers.set("X-CSRF-Token", session.csrfToken);
  }
  const response = await fetch(path, {
    ...init,
    credentials: "same-origin",
    headers,
  });
  if (
    retrySession
    && method !== "GET"
    && method !== "HEAD"
    && response.status === 401
  ) {
    await candidateWebSession(true);
    return candidateFetch(path, init, false);
  }
  return response;
}

export interface SearchPreferences {
  targetRoles: string[];
  preferredCities: string[];
  preferredIndustries: string[];
  preferredWorkScenarios: string[];
  excludedIndustries: string[];
  preferredCompanyStages: string[];
  preferredEmploymentTypes: string[];
  preferredWorkModes: string[];
  acceptableWorkSchedules: string[];
  salaryFloorK: number;
  salaryCeilingK: number;
  salaryTargetMinK: number;
  salaryTargetMaxK: number;
  careerGoal: string;
  personalConstraints: string;
}

export type PreferenceDraftSource =
  | "dashboard"
  | "strategy"
  | "ai_assistant"
  | "history_undo"
  | "local_api"
  | "mcp";

export type PreferenceDraftCreateSource =
  | "dashboard"
  | "strategy"
  | "ai_assistant";

export interface CandidatePreferenceDiff {
  field: keyof SearchPreferences;
  before: SearchPreferences[keyof SearchPreferences] | null;
  after: SearchPreferences[keyof SearchPreferences] | null;
}

export interface CandidatePreferenceImpact {
  affectedJobCount: number;
  reassessmentScope: "current_opportunities";
  opportunityIds: string[];
}

export interface CandidatePreferenceAuthorization {
  required: boolean;
  granted: boolean;
  authorizedBy: string;
  note: string;
  authorizedAt: string;
}

export interface CandidatePreferenceHistory {
  historyId: string;
  version: number;
  previousVersion: number;
  preferenceFingerprint: string;
  preferences: SearchPreferences;
  actor: string;
  source: string;
  action: string;
  draftId: string;
  createdAt: string;
}

export interface CandidatePreferenceAudit {
  auditId: string;
  eventType: string;
  actor: string;
  source: string;
  draftId: string;
  profileId: string;
  details: Record<string, unknown>;
  createdAt: string;
}

export interface CandidatePreferencePreset {
  presetId: string;
  name: string;
  preferences: SearchPreferences;
  version: number;
  createdAt: string;
  updatedAt: string;
}

export interface CandidatePreferenceSnapshot {
  profileId: string;
  version: number;
  preferenceFingerprint: string;
  factFingerprint: string;
  preferences: SearchPreferences;
  actor: string;
  source: string;
  updatedAt: string;
  history: CandidatePreferenceHistory[];
  presets?: CandidatePreferencePreset[];
  undo: {
    available: boolean;
    targetVersion: number;
  };
}

export interface CandidatePreferenceDraft {
  draftId: string;
  profileId: string;
  status: "draft" | "applied" | "conflicted";
  action: "patch" | "undo";
  basePreferenceFingerprint: string;
  patch: Partial<SearchPreferences>;
  beforePreferences: SearchPreferences;
  afterPreferences: SearchPreferences;
  afterPreferenceFingerprint: string;
  diff: CandidatePreferenceDiff[];
  impact: CandidatePreferenceImpact;
  actor: string;
  source: string;
  authorization: CandidatePreferenceAuthorization;
  appliedVersion: number | null;
  createdAt: string;
  updatedAt: string;
  canApply: boolean;
}

export interface CandidatePreferenceApplyResult {
  applied: true;
  preferences: CandidatePreferenceSnapshot;
  draft: CandidatePreferenceDraft;
  assessmentRefresh: {
    refreshedCount: number;
    failedCount: number;
    assessments: unknown[];
    errors: unknown[];
  };
  reassessmentPending: boolean;
  errorPresent: boolean;
  audit: CandidatePreferenceAudit;
}

export interface AdministrativeDivisionRef {
  code: string;
  name: string;
  catalogSource?: string;
  catalogAsOf?: string;
}

export type CandidateInterviewMode = "online" | "onsite" | "hybrid";
export type CandidateInterviewTimePeriod = "morning" | "afternoon" | "evening";
export interface CandidateInterviewAvailabilityWindow {
  weekday: number;
  startTime: string;
  endTime: string;
}
export type CandidateWrittenTestType =
  | "coding"
  | "take_home"
  | "aptitude"
  | "case_study"
  | "domain_knowledge"
  | "other";
export type CandidateOnsiteTravelWillingness =
  | "unknown"
  | "none"
  | "local_only"
  | "regional"
  | "domestic";
export type CandidateLocationPrecision =
  | "country"
  | "province"
  | "city"
  | "district"
  | "county"
  | "station"
  | "landmark"
  | "exact";
export type CandidatePrivateLocationPrecision = "station" | "landmark" | "exact";
export type CandidateTransportMode =
  | "walking"
  | "bicycle"
  | "public_transit"
  | "driving"
  | "ride_hailing";

export interface CandidateRecruitmentProcessPreference {
  profileId: string;
  version: number;
  interviewModes: CandidateInterviewMode[];
  maxInterviewRounds: number;
  acceptsWrittenTest: boolean | null;
  writtenTestTypes: CandidateWrittenTestType[];
  takeHomeMaxMinutes: number;
  onsiteTravelWillingness: CandidateOnsiteTravelWillingness;
  interviewAutoSchedulingEnabled: boolean;
  interviewTimezone: string;
  interviewAvailabilityWindows: CandidateInterviewAvailabilityWindow[];
  interviewPreferredTimePeriods: CandidateInterviewTimePeriod[];
  interviewDefaultDurationMinutes: number;
  interviewMinimumGapMinutes: number;
  interviewMaxPerDay: number;
  separateOnsiteLocationsByDay: boolean;
  actor: string;
  source: string;
  createdAt: string;
}

export interface CandidateLocationAnchorPublic {
  anchorId: string;
  profileId: string;
  version: number;
  label: string;
  country: AdministrativeDivisionRef | null;
  province: AdministrativeDivisionRef | null;
  city: AdministrativeDivisionRef | null;
  district: AdministrativeDivisionRef | null;
  county: AdministrativeDivisionRef | null;
  savedPrecision: CandidateLocationPrecision;
  hasPrivateLocation: boolean;
  actor: string;
  source: string;
  createdAt: string;
}

export interface CandidatePreferredRegion {
  regionId: string;
  profileId: string;
  version: number;
  country: AdministrativeDivisionRef | null;
  province: AdministrativeDivisionRef | null;
  city: AdministrativeDivisionRef | null;
  district: AdministrativeDivisionRef | null;
  county: AdministrativeDivisionRef | null;
  priority: number;
  acceptsRemote: boolean;
  actor: string;
  source: string;
  createdAt: string;
}

export interface CandidateCommutePreference {
  profileId: string;
  version: number;
  nearbySearchEnabled: boolean;
  maxOneWayMinutes: number;
  transportModes: CandidateTransportMode[];
  maxTransfers: number;
  onsiteDaysPerWeek: number | null;
  commuteWeight: number;
  actor: string;
  source: string;
  createdAt: string;
}

export interface CandidateLocationStorageAuthorization {
  authorizationId: string;
  profileId: string;
  maxPrecision: CandidateLocationPrecision;
  purpose: string;
  status: "granted" | "revoked";
  grantedAt: string;
  revokedAt: string;
  purgedAt: string;
}

export interface CandidateRouteAuthorization {
  authorizationId: string;
  profileId: string;
  providerName: string;
  maxPrecision: CandidatePrivateLocationPrecision;
  purpose: string;
  singleUse: boolean;
  status: "granted" | "consumed" | "revoked";
  grantedAt: string;
  consumedAt: string;
  revokedAt: string;
}

export interface CandidateRouteProviderCapability {
  providerName: string;
  transportModes: CandidateTransportMode[];
  maxPrecision: CandidatePrivateLocationPrecision;
  available: boolean;
}

export interface CandidateLocationPreferencesSnapshot {
  contractVersion: "1.0";
  profileId: string;
  fingerprints: {
    recruitmentProcess: string;
    locationAnchors: string;
    preferredRegions: string;
    commute: string;
  };
  recruitmentProcessPreference: CandidateRecruitmentProcessPreference | null;
  candidateLocationAnchors: CandidateLocationAnchorPublic[];
  preferredRegions: CandidatePreferredRegion[];
  commutePreference: CandidateCommutePreference | null;
  authorizations: {
    locationStorage: CandidateLocationStorageAuthorization[];
    route: CandidateRouteAuthorization[];
  };
  providerCapabilities: CandidateRouteProviderCapability[];
  privacy: {
    exactLocationReturned: false;
    modelContextIncludesExactLocation: false;
  };
}

export type CandidateCommuteAssessmentReasonCode =
  | "provider_unavailable"
  | "address_insufficient"
  | "route_authorization_required"
  | "route_authorization_revoked"
  | "provider_mismatch"
  | "precision_not_authorized"
  | "unsupported_transport_mode"
  | "provider_error"
  | "administrative_only"
  | "straight_line_only";

export interface CandidateCommuteAssessment {
  assessmentId: string;
  profileId: string;
  opportunityId: string;
  state: "route" | "straight_line" | "administrative" | "unknown";
  transportMode: CandidateTransportMode | "";
  oneWayMinutesRange: { min: number; max: number } | null;
  straightLineKm: number | null;
  providerName: string;
  confidence: "high" | "medium" | "low" | "unknown";
  meetsPreference: boolean | null;
  annualCommuteHoursRange: { min: number; max: number } | null;
  reasonCodes: CandidateCommuteAssessmentReasonCode[];
  createdAt: string;
}

export interface CandidatePrivateLocationValueRequest {
  expectedAnchorVersion: number;
  storageAuthorizationId: string;
  precision: CandidatePrivateLocationPrecision;
  addressText?: string;
  stationText?: string;
  landmarkText?: string;
  coordinates?: { latitude: number; longitude: number };
}

export interface CandidateOneTimeOrigin {
  precision: CandidatePrivateLocationPrecision;
  addressText?: string;
  stationText?: string;
  landmarkText?: string;
  coordinates?: { latitude: number; longitude: number };
}

export interface CandidateOneTimeCommuteAssessmentRequest {
  routeAuthorizationId: string;
  transportMode: CandidateTransportMode;
  oneTimeOrigin: CandidateOneTimeOrigin;
}

export interface CandidateRecruitmentProcessPreferenceInput {
  interviewModes: CandidateInterviewMode[];
  maxInterviewRounds: number;
  acceptsWrittenTest: boolean | null;
  writtenTestTypes: CandidateWrittenTestType[];
  takeHomeMaxMinutes: number;
  onsiteTravelWillingness: CandidateOnsiteTravelWillingness;
  interviewAutoSchedulingEnabled: boolean;
  interviewTimezone: string;
  interviewAvailabilityWindows: CandidateInterviewAvailabilityWindow[];
  interviewPreferredTimePeriods: CandidateInterviewTimePeriod[];
  interviewDefaultDurationMinutes: number;
  interviewMinimumGapMinutes: number;
  interviewMaxPerDay: number;
  separateOnsiteLocationsByDay: boolean;
}

export interface CandidateCommutePreferenceInput {
  nearbySearchEnabled: boolean;
  maxOneWayMinutes: number;
  transportModes: CandidateTransportMode[];
  maxTransfers: number;
  onsiteDaysPerWeek: number | null;
  /** Integer percentage from 0 through 100. */
  commuteWeight: number;
}

export interface CandidateLocationAnchorPublicInput {
  label: string;
  country: AdministrativeDivisionRef | null;
  province: AdministrativeDivisionRef | null;
  city: AdministrativeDivisionRef | null;
  district: AdministrativeDivisionRef | null;
  county: AdministrativeDivisionRef | null;
  savedPrecision: CandidateLocationPrecision;
}

export interface CandidatePreferredRegionInput {
  country: AdministrativeDivisionRef | null;
  province: AdministrativeDivisionRef | null;
  city: AdministrativeDivisionRef | null;
  district: AdministrativeDivisionRef | null;
  county: AdministrativeDivisionRef | null;
  priority: number;
  acceptsRemote: boolean;
}

export interface CandidateCommuteAssessmentRequest {
  transportMode: CandidateTransportMode;
  routeAuthorizationId?: string;
  useSavedOrigin?: boolean;
  anchorId?: string;
  oneTimeOrigin?: CandidateOneTimeOrigin;
}

export type CandidateUnknownPolicy = "exclude" | "include" | "only";
export type CandidateJobSortDirection = "asc" | "desc";
export type CandidateJobSortUnknownPosition = "first" | "last";

export type CandidateJobSortField =
  | "updatedAt"
  | "totalScore"
  | "fitScore"
  | "salaryScore"
  | "companyScore"
  | "competitionScore"
  | "longTermScore"
  | "monthlySalaryLowK"
  | "salaryMonths"
  | "fixedAnnualCashLowWan"
  | "estimatedTotalAnnualIncomeLowWan"
  | "commuteMinutes"
  | "nearbyRadiusKm"
  | "researchConfidence"
  | "hrActivityScore"
  | "applicationStage"
  | "researchState"
  | "workflowStage";

export interface CandidateJobSortItem {
  field: CandidateJobSortField;
  direction: CandidateJobSortDirection;
  unknowns: CandidateJobSortUnknownPosition;
}

export interface CandidateJobQueryFilters {
  query?: string;
  includeArchived?: boolean;
  applicationStages?: string[];
  researchStates?: string[];
  workflowStages?: string[];
  provinceCodes?: string[];
  cityCodes?: string[];
  districtCodes?: string[];
  countyCodes?: string[];
  nearbyRadiusKmMax?: number;
  commuteMinutesMax?: number;
  commuteStates?: string[];
  monthlySalaryLowKMin?: number;
  monthlySalaryLowKMax?: number;
  salaryMonthsMin?: number;
  salaryMonthsMax?: number;
  fixedAnnualCashLowWanMin?: number;
  fixedAnnualCashLowWanMax?: number;
  estimatedTotalAnnualIncomeLowWanMin?: number;
  estimatedTotalAnnualIncomeLowWanMax?: number;
  industries?: string[];
  companyStages?: string[];
  employmentTypes?: string[];
  hiringRelationshipTypes?: Array<
    "direct_hire" | "headhunter" | "staffing_outsourcing" | "labor_dispatch" | "project_outsourcing" | "unknown"
  >;
  workModes?: string[];
  workSchedules?: string[];
  travelStates?: string[];
  interviewFormats?: string[];
  writtenTestStates?: string[];
  scoreMinimums?: Partial<Record<
    "total" | "fit" | "salary" | "company" | "competition" | "longTerm" | "commute",
    number
  >>;
  applicationLanes?: string[];
  researchConfidenceStates?: string[];
  riskStates?: string[];
  educationLevels?: string[];
  majors?: string[];
  requiredExperienceYearsMin?: number;
  requiredExperienceYearsMax?: number;
  keySkillGaps?: string[];
  hrActivityStates?: string[];
  replyStates?: string[];
  jdFreshnessStates?: string[];
  platforms?: string[];
  applicationChannels?: string[];
  compensationComponentCodes?: string[];
  compensationComponentStates?: string[];
  unknownPolicy: CandidateUnknownPolicy;
}

export interface CandidateCompensationSource {
  sourceId: string;
  origin: string;
  reference: string;
  excerpt: string;
}

export interface CandidateAnnualCashRange {
  state: string;
  lowWan: number | null;
  highWan: number | null;
}

export interface CandidateCompensationComponent {
  code: string;
  label: string;
  state: string;
  annualCashRangeWan: { low: number; high: number } | null;
  includedInEstimatedTotal: boolean;
  calculation: string;
  source: CandidateCompensationSource;
}

export interface CandidateOpportunityCompensation {
  contractVersion: string;
  currency: string;
  displayUnit: string;
  monthlySalary: {
    state: string;
    lowK: number | null;
    highK: number | null;
    source: CandidateCompensationSource | null;
  };
  salaryMonths: {
    state: string;
    low: number | null;
    high: number | null;
    guaranteed: boolean;
    source: CandidateCompensationSource | null;
  };
  fixedAnnualCash: CandidateAnnualCashRange & { basis: string };
  estimatedTotalAnnualIncome: CandidateAnnualCashRange & {
    includedComponentCodes: string[];
    notGuaranteed: true;
  };
  components: CandidateCompensationComponent[];
  excludedUnknownComponentCodes: string[];
  sources: CandidateCompensationSource[];
  policy: {
    fixedAndEstimatedSeparated: true;
    onlySourcedJdHrUserCashEntersEstimate: true;
    unknownPerformanceEquityAndBenefitsExcluded: true;
  };
}

export interface CandidateOpportunityViewBasis {
  endpoint?: string;
  sections: string[];
}

export interface CandidateOpportunityQueryItem {
  opportunityId: string;
  companyName: string;
  jobTitle: string;
  city: string;
  salaryText: string;
  source: string;
  applicationChannel: string | null;
  sourceUrl: string;
  updatedAt: string;
  applicationStage: string;
  researchState: "missing" | "partial" | "decision_ready";
  workflowStage: string;
  jdFreshnessState: string;
  dataQualityState: string;
  employmentType: string | null;
  hiringRelationship: {
    type: "direct_hire" | "headhunter" | "staffing_outsourcing" | "labor_dispatch" | "project_outsourcing" | "unknown";
    label: string;
    confidence: number;
    riskState: "clear" | "review" | "high" | "unknown";
    signals: string[];
    contractEntity: string | null;
    worksiteEntity: string | null;
    requiresManualReview: boolean;
    verificationQuestions: string[];
  };
  industry: string | null;
  companyStage: string | null;
  workMode: string | null;
  workSchedule: string | null;
  travelState: string | null;
  interviewFormat: string | null;
  writtenTestState: string | null;
  location: {
    opportunityLocation?: Record<string, unknown> | null;
    commute: CandidateCommuteAssessment;
    [key: string]: unknown;
  };
  compensation: CandidateOpportunityCompensation;
  compensationComponentStates: Record<string, string>;
  scores: {
    total: number | null;
    fit: number | null;
    salary: number | null;
    company: number | null;
    competition: number | null;
    longTerm: number | null;
    commute: number | null;
  };
  scoreState?: string;
  research: {
    state: string;
    confidence: number | null;
    confidenceState: string;
    riskState: string;
    missingCoreCategories: string[];
    [key: string]: unknown;
  };
  requirements: {
    educationLevels: string[];
    majors: string[];
    experienceYearsMin: number | null;
    experienceYearsMax: number | null;
    keySkillGaps: string[];
  };
  hrActivity: Record<string, unknown>;
  preferenceJudgment: {
    state: "meets" | "partial" | "mismatch" | "unknown";
    salaryFloor: Record<string, unknown>;
    cityState: string;
    employmentTypeState: string;
    hiringRelationshipState: "confirmed" | "review" | "excluded" | "unknown";
    matchedIndustries: string[];
    viewBasis: CandidateOpportunityViewBasis;
  };
  applicationStrategy: {
    lane: "primary" | "stretch" | "hold" | "excluded";
    sourceLane: string;
    gateState: string;
    thresholds: Record<string, number>;
    criticalFloor: number;
    gatePenalty: number;
    reasons: string[];
    evidenceCompensationActions: string[];
    stretch: { allowed: boolean; policy: string; reason: string };
    hardConstraintsOverridden: false;
    viewBasis: CandidateOpportunityViewBasis;
  };
  nextAction: CandidateOpportunityNextAction;
  unknowns: Array<{ code: string; reason: string }>;
}

export interface CandidateJobQueryResponse {
  contractVersion: "1.0";
  items: CandidateOpportunityQueryItem[];
  count: number;
  matchedCount: number;
  totalCount: number;
  filters: CandidateJobQueryFilters;
  sort: CandidateJobSortItem[];
  unknownSemantics: {
    unknownIsZero: false;
    unknownIsPass: false;
    policy: CandidateUnknownPolicy;
  };
  capabilities: {
    filterFields: string[];
    sortFields: string[];
    savedPresets: boolean;
  };
  safety: { readOnly: true; externalWritesEnabled: false };
}

export interface CandidateOpportunityNextAction {
  code: string;
  label: string;
  executable: boolean;
  executionKind: string;
  reason: string;
  missingData: string[];
  generatedBecause: string;
  externalSideEffect: false;
}

export interface CandidateOpportunityDecisionWorkspace {
  contractVersion: string;
  generatedAt?: string;
  opportunity: {
    opportunityId: string;
    companyName: string;
    jobTitle: string;
    city: string;
    salaryText: string;
    employmentType: string | null;
    status: string;
    dataQualityState: string;
    source: string;
    sourceUrl: string;
    sourceTitle: string;
    updatedAt: string;
    lastVerifiedAt: string;
    expiresAt: string;
  };
  decision: {
    code: string;
    label?: string;
    reasons: string[];
    viewBasis: CandidateOpportunityViewBasis;
    [key: string]: unknown;
  };
  preferenceJudgment: Record<string, unknown>;
  applicationStrategy: CandidateOpportunityQueryItem["applicationStrategy"];
  candidatePreferences: Record<string, unknown>;
  freshness: Record<string, unknown>;
  candidateFit: {
    assessmentAvailable: boolean;
    assessmentCurrent: boolean;
    totalScore: number | null;
    effectiveScore: number | null;
    weightedScore: number | null;
    gatePenalty: number | null;
    scoreBreakdown: Record<string, number | null> | null;
    matchedSkills: string[];
    verifiedMatchedSkills?: string[];
    evidenceGapSkills?: string[];
    skillEvidenceMaturity?: Record<string, number>;
    quickLearnGaps: string[];
    blockingGaps: string[];
    applicationLane: string;
    applicationLaneReasons: string[];
    evidenceCompensationActions: string[];
    interviewFocus: string[];
    recommendation: string;
    explanation: string;
    [key: string]: unknown;
  };
  requirements: {
    count: number;
    items: Array<Record<string, unknown>>;
    candidateEvidenceMap: Array<Record<string, unknown>>;
    mappingRule: string;
    [key: string]: unknown;
  };
  research: {
    evidenceCount: number;
    verifiedCoveragePercent: number;
    missingVerifiedCoreCategories: string[];
    verifiedNegativeRisks: Array<Record<string, unknown>>;
    reportedNegativeRisks: Array<Record<string, unknown>>;
    citations: Array<Record<string, unknown>>;
    nextResearchCategories: string[];
    [key: string]: unknown;
  };
  compensationAndConditions: {
    salaryText: string;
    compensation: CandidateOpportunityCompensation;
    fixedAnnualCash: CandidateOpportunityCompensation["fixedAnnualCash"];
    estimatedTotalAnnualIncome: CandidateOpportunityCompensation["estimatedTotalAnnualIncome"];
    city: string;
    employmentType: string | null;
    workSchedule: string;
    travelRequirements: Array<Record<string, unknown>>;
    salaryBenefitsEvidence: Array<Record<string, unknown>>;
    interviewFormat: string;
    writtenTest: string;
    interviewDifficulty: string;
    interviewTopics: string;
  };
  commute: Record<string, unknown>;
  jobDescriptionAndRequirements: {
    jdText: string;
    roleResponsibilities: string;
    requirements: Array<Record<string, unknown>>;
    source: Record<string, unknown>;
  };
  recruitmentProcess: {
    candidatePreference: CandidateRecruitmentProcessPreference | null;
    job: Record<string, string | null>;
  };
  application: Record<string, unknown>;
  workflow: Record<string, unknown>;
  stages: {
    applicationStage: string;
    researchState: "missing" | "partial" | "decision_ready";
    workflowStage: string;
  };
  missingInformation: Array<Record<string, unknown>>;
  conflictsAndUnknowns: {
    conflicts: Array<unknown>;
    unknowns: Array<Record<string, unknown>>;
  };
  sources: Array<{
    sourceId: string;
    origin: string;
    reference: string;
    title: string;
    claimType?: string;
  }>;
  nextAction: CandidateOpportunityNextAction;
  bindings: Record<string, unknown>;
  safety: {
    readOnly: true;
    liveExternalWritesEnabled: false;
    messageSendingEnabled: false;
    applicationSubmissionEnabled: false;
    humanReviewRequiredBeforeExternalAction: true;
  };
  dossierFingerprint: string;
}

export type CandidateRequirementCategory =
  | "responsibility"
  | "required_skill"
  | "preferred_skill"
  | "education"
  | "major"
  | "experience_years"
  | "language"
  | "certificate"
  | "soft_skill"
  | "work_condition"
  | "interview_format"
  | "written_test"
  | "hr_supplement"
  | "unknown";

export type CandidateRequirementNecessity =
  | "required"
  | "preferred"
  | "descriptive";

export type CandidateRequirementComparisonState =
  | "confirmed_mastery"
  | "declared_only"
  | "weak_evidence"
  | "not_mastered"
  | "not_quickly_learnable";

export interface CandidateRequirementIntelligenceItem {
  requirementId: string;
  opportunityId: string;
  category: CandidateRequirementCategory;
  categoryLabel: string;
  canonicalName: string;
  originalText: string;
  necessity: CandidateRequirementNecessity;
  learnability: string;
  hardConstraint: boolean;
  learningTaskEligible: boolean;
  sourceKind: string;
  capturedAt: string;
  confidence: number;
  derived: boolean;
  eligibleForMarketStatistics: boolean;
  source: {
    referenceType?: string;
    referenceId?: string;
    opportunityId?: string;
    publicUrl?: string | null;
    sourceTitle?: string | null;
    certainty?: string;
    safeForLocalConsumers?: boolean;
    [key: string]: unknown;
  };
  candidateComparison?: {
    state: CandidateRequirementComparisonState;
    label: string;
    basis: string;
    evidenceRefs: Array<Record<string, string>>;
  } | null;
  marketContext?: Array<{
    signalId: string;
    jobCount: number;
    companyCount: number;
    jobCoveragePercent: number;
    classification: "market_common" | "insufficient_sample" | string;
  }>;
}

export interface CandidateRequirementSection {
  category: CandidateRequirementCategory;
  label: string;
  informationState: "known" | "unknown";
  count: number;
  items: CandidateRequirementIntelligenceItem[];
}

export interface CandidateRequirementMarketStatistic {
  signalId: string;
  category: CandidateRequirementCategory;
  categoryLabel: string;
  canonicalName: string;
  jobCount: number;
  jobCoveragePercent: number;
  companyCount: number;
  companyCoveragePercent: number;
  requiredJobCount: number;
  preferredJobCount: number;
  descriptiveJobCount: number;
  opportunityIds: string[];
  requirementIds: string[];
  sourceKinds: string[];
  sampleWindow: { from: string | null; to: string | null };
  sources: Array<Record<string, unknown>>;
}

export interface CandidateRequirementMarketWorkspace {
  contractVersion: "2.0";
  inputFingerprint: string;
  coverage: {
    eligibleJobCount: number;
    jobsWithStructuredRequirements: number;
    jobCoveragePercent: number;
    deduplicatedCompanySampleCount: number;
    totalSignalCount: number;
    returnedSignalCount: number;
    truncated: boolean;
  };
  sampleWindow: { from: string | null; to: string | null };
  identity: {
    verifiedOpportunityCount: number;
    unverifiedOpportunityCount: number;
    companyNameDeduplicationAllowed: false;
    deduplicationPolicy: string;
  };
  statistics: CandidateRequirementMarketStatistic[];
  marketCommonSignals: CandidateRequirementMarketStatistic[];
  sharedConsumerSignals: Record<string, unknown>;
}

export interface CandidateRequirementIntelligenceWorkspace {
  contractVersion: "2.0";
  inputFingerprint: string;
  generatedAt: string;
  profileId: string;
  jobPanel: {
    opportunityId: string;
    companyName: string;
    jobTitle: string;
    requirementCount: number;
    requirements: CandidateRequirementIntelligenceItem[];
    sections: CandidateRequirementSection[];
    questionsAnswered: {
      postHireResponsibilities: string[];
      requiredCapabilities: string[];
      possibleInterviewTopics: string[];
      candidateGaps: string[];
    };
  };
  companyPanel: {
    identity: Record<string, unknown>;
    opportunityIds: string[];
    opportunityCount: number;
    requirementCount: number;
    crossJobRequirementSharing: boolean;
    sections: CandidateRequirementSection[];
    specificity: {
      state: string;
      reason: string;
      marketCommonSignals: CandidateRequirementMarketStatistic[];
      companySpecificSignals: CandidateRequirementMarketStatistic[];
    };
    [key: string]: unknown;
  };
  market: CandidateRequirementMarketWorkspace;
  consumerViews: {
    interview?: Record<string, unknown>;
    learning?: {
      actions?: Array<Record<string, unknown>>;
      hardConstraintExclusions?: Array<Record<string, unknown>>;
      marketReusableSignals?: Array<Record<string, unknown>>;
      reviewRequired?: boolean;
      [key: string]: unknown;
    };
    [key: string]: unknown;
  };
  candidateStateCatalog: Array<{ code: string; label: string }>;
  safety: {
    readOnly: true;
    externalSearch: false;
    externalWrite: false;
    learningPlansAutoActivated: false;
    hardConstraintsNeverBecomeLearningTasks: true;
    companyNameDeduplicationAllowed: false;
  };
}

export type CandidateCompany360Availability =
  | "available"
  | "identity_unverified"
  | "not_found";

export type CandidateCompany360DimensionState =
  | "verified"
  | "reported"
  | "conflict"
  | "unknown"
  | "stale";

export type CandidateCompany360ResearchTopic =
  | "company_identity"
  | "company_business"
  | "product_customer"
  | "industry_competition"
  | "company_stage_financing_operations"
  | "management_public_direction"
  | "organization_stability"
  | "recruiting_team"
  | "employment_relationship"
  | "role_business_connection"
  | "work_culture"
  | "employee_review"
  | "compensation_schedule"
  | "legal_operational_regulatory_risk"
  | "role_responsibilities"
  | "interview_written_test";

export interface CandidateCompany360OpportunityContext {
  opportunityId: string;
  companyName: string;
  jobTitle: string;
  entityId: string;
  identityStatus: string;
  identitySharingAllowed: boolean;
  reason: string;
}

export interface CandidateCompany360Company {
  entityId?: string;
  version?: number;
  legalName?: string;
  aliases?: string[];
  officialDomains?: string[];
  unifiedSocialCreditCode?: string;
  registeredAddress?: {
    raw_text?: string;
    country?: string;
    province?: string;
    city?: string;
    district_or_county?: string;
    [key: string]: unknown;
  } | null;
  identityConfidence?: number;
  verificationStatus?: string;
  verificationEvidenceIds?: string[];
  verificationNote?: string;
  stableIdentityKey?: string;
  createdAt?: string;
  [key: string]: unknown;
}

export interface CandidateCompany360Dimension {
  dimension: string;
  label?: string;
  weight?: number;
  state?: CandidateCompany360DimensionState | string;
  refreshIntervalDays?: number;
  lastRefreshedAt?: string;
  nextRefreshAt?: string;
  evidenceIds?: string[];
  unresolvedConflictIds?: string[];
  note?: string;
  [key: string]: unknown;
}

export interface CandidateCompany360Evidence {
  evidenceId?: string;
  dimension?: string;
  researchTopic?: CandidateCompany360ResearchTopic | string;
  summary?: string;
  sourceUrl?: string;
  sourceTitle?: string;
  publishedAt?: string;
  capturedAt?: string;
  sourceCategory?: string;
  sourceTier?: string;
  sourceFamily?: string;
  confidence?: number;
  claimType?: string;
  stance?: string;
  relation?: string;
  verificationStatus?: string;
  criticality?: string;
  supersedesEvidenceId?: string;
  conclusionId?: string;
  contradictionGroupId?: string;
  [key: string]: unknown;
}

export interface CandidateCompany360Conflict {
  conflictId?: string;
  dimension?: string;
  severity?: string;
  status?: string;
  evidenceIds?: string[];
  resolutionNote?: string;
  [key: string]: unknown;
}

export interface CandidateCompany360Opportunity {
  opportunityId?: string;
  companyName?: string;
  jobTitle?: string;
  status?: string;
  applicationStage?: string;
  researchState?: string;
  workflowStage?: string;
  recommendation?: string;
  requirements?: Array<Record<string, unknown>> | Record<string, unknown> | null;
  [key: string]: unknown;
}

export interface CandidateCompany360Artifacts {
  resumeVersions?: Array<Record<string, unknown>>;
  firstContactDrafts?: Array<Record<string, unknown>>;
  conversations?: Array<Record<string, unknown>>;
  interviewPlans?: Array<Record<string, unknown>>;
  [key: string]: unknown;
}

export interface CandidateCompany360RequirementItem {
  requirementId?: string;
  category?: string;
  categoryLabel?: string;
  canonicalName?: string;
  originalText?: string;
  necessity?: string;
  learnability?: string;
  hardConstraint?: boolean;
  sourceKind?: string;
  confidence?: number;
  candidateComparison?: {
    state?: string;
    label?: string;
    reason?: string;
    [key: string]: unknown;
  } | null;
  [key: string]: unknown;
}

export interface CandidateCompany360RequirementIntelligence {
  contractVersion?: string;
  jobPanel?: {
    opportunityId?: string;
    companyName?: string;
    jobTitle?: string;
    requirements?: CandidateCompany360RequirementItem[];
    sections?: Array<{
      category?: string;
      label?: string;
      informationState?: string;
      count?: number;
      items?: CandidateCompany360RequirementItem[];
      [key: string]: unknown;
    }>;
    [key: string]: unknown;
  } | null;
  companyPanel?: Record<string, unknown> | null;
  market?: Record<string, unknown> | null;
  consumerViews?: Record<string, unknown> | null;
  [key: string]: unknown;
}

export interface CandidateCompany360ResearchPlanEntry {
  researchTopic?: CandidateCompany360ResearchTopic | string;
  topicLabel?: string;
  dimension?: string;
  currentState?: CandidateCompany360DimensionState | string;
  sourceKind?: string;
  sourceCategory?: string;
  sourceTier?: string;
  query?: string;
  status?: "planned" | "blocked_authorization" | string;
  authorizationRequired?: boolean;
  supplementaryOnly?: boolean;
  canSupportVerifiedFact?: boolean;
  blockedReason?: string;
  [key: string]: unknown;
}

export interface CandidateCompany360ResearchPlanning {
  contractVersion?: string;
  mode?: "plan_only_no_network" | string;
  state?: string;
  requestedTopics?: string[];
  requestedDimensions?: string[];
  entries?: CandidateCompany360ResearchPlanEntry[];
  plannedCount?: number;
  blockedCount?: number;
  executionPolicy?: Record<string, unknown>;
  [key: string]: unknown;
}

export interface CandidateCompanyResearchPolicy {
  contractVersion: "candidate_company_research_policy_v1";
  profileId: string;
  version: number;
  enabled: boolean;
  strategy: "light_all_then_deep_on_reply" | "reply_then_deep" | "manual_only";
  freeSourcesOnly: true;
  updatedAt?: string;
  initialResearch?: Record<string, unknown>;
  deepResearch?: Record<string, unknown>;
  guardrails?: Record<string, unknown>;
}

export interface CandidateCompanyResearchPhasePlan {
  contractVersion: "company_research_phase_plan_v1";
  phase: "initial" | "deep";
  phaseLabel: string;
  opportunityId: string;
  companyName: string;
  jobTitle: string;
  recruiterReplyObserved: boolean;
  recruiterLastReplyAt?: string;
  eligibleForAutomaticRun: boolean;
  eligibilityReason: string;
  categories: string[];
  collectedCategories: string[];
  decisionReadyCategories: string[];
  missingCategories: string[];
  needsVerificationCategories: string[];
  tasks: Array<{ category: string; label: string; query: string; scope: string }>;
  progress: { collected: number; total: number; percent: number };
  evidenceRules?: Record<string, unknown>;
}

export interface CandidateCompany360Workspace {
  contractVersion: "company_360_workspace_v1";
  availability: CandidateCompany360Availability;
  opportunityContext: CandidateCompany360OpportunityContext;
  snapshotId?: string;
  entityId?: string;
  version?: number;
  inputFingerprint?: string;
  completionPercent?: number;
  readinessStatus?: "ready" | "researching" | string;
  createdAt?: string;
  company?: CandidateCompany360Company | null;
  summary?: {
    researchBasicComplete?: boolean;
    whyStillResearching?: string[];
    [key: string]: unknown;
  } | null;
  dimensions?: CandidateCompany360Dimension[];
  evidence?: CandidateCompany360Evidence[];
  sourceCoverage?: Record<string, {
    records?: number;
    sourceFamilies?: number;
    verifiedRecords?: number;
    [key: string]: unknown;
  }>;
  conflicts?: CandidateCompany360Conflict[];
  gaps?: Array<{ code?: string; message?: string; [key: string]: unknown }>;
  nextActions?: string[];
  researchPlanning?: CandidateCompany360ResearchPlanning | null;
  researchPolicy?: CandidateCompanyResearchPolicy;
  researchPhases?: {
    initial?: CandidateCompanyResearchPhasePlan;
    deep?: CandidateCompanyResearchPhasePlan;
  };
  opportunities?: CandidateCompany360Opportunity[];
  candidateDecision?: Record<string, unknown> | null;
  companyDecisionSupport?: {
    verdict?: string;
    verdictLabel?: string;
    coveragePercent?: number;
    evidenceCount?: number;
    verifiedCount?: number;
    reportedCount?: number;
    independentSourceCount?: number;
    employmentRelationship?: {
      type?: string;
      label?: string;
      confidence?: number;
      signals?: string[];
    };
    positiveSignals?: string[];
    riskSignals?: string[];
    decisiveUnknowns?: string[];
    nextRecommendation?: string;
    guardrail?: string;
  } | null;
  artifacts?: CandidateCompany360Artifacts | null;
  requirementsIntelligence?: CandidateCompany360RequirementIntelligence | null;
  safety?: {
    readOnly?: boolean;
    externalSearch?: boolean;
    externalWrite?: boolean;
    crossJobSharingRequiresVerifiedIdentity?: boolean;
    [key: string]: unknown;
  };
  [key: string]: unknown;
}

export interface CandidateJobFilterPreset {
  presetId: string;
  profileId: string;
  name: string;
  query: CandidateJobQueryFilters;
  sort: CandidateJobSortItem[];
  version: number;
  createdAt: string;
  updatedAt: string;
}

export type CandidateContributionHypothesisStatus =
  | "draft"
  | "needs_review"
  | "confirmed"
  | "rejected";

export type CandidateContributionHypothesisUseScope =
  | "analysis"
  | "resume"
  | "recruiter_chat"
  | "interview";

export type CandidateContributionHypothesisTriggerKind =
  | "jd"
  | "hr_question"
  | "interview_direction";

export interface CandidateContributionHypothesisInferenceBasis {
  kind: string;
  referenceIds?: string[];
  sourceEvidenceId?: string;
  sourceStatus?: string;
  opportunityId?: string;
  matchedTerms?: string[];
  primaryFocus?: string;
  notCandidateFact?: boolean;
  [key: string]: unknown;
}

export interface CandidateContributionHypothesis {
  hypothesis_id: string;
  profile_id: string;
  opportunity_id: string;
  source_evidence_id: string;
  source_claim_ids: string[];
  source_fingerprint: string;
  trigger_kind: CandidateContributionHypothesisTriggerKind;
  trigger_reference: string;
  trigger_text_hash: string;
  title: string;
  hypothesis_text: string;
  inference_basis: CandidateContributionHypothesisInferenceBasis[];
  confidence: number;
  follow_up_points: string[];
  review_topics: string[];
  minimal_verification_tasks: string[];
  status: CandidateContributionHypothesisStatus;
  use_scopes: CandidateContributionHypothesisUseScope[];
  revision: number;
  created_by: "system" | "codex" | "user";
  confirmed_by: string;
  rejection_reason: string;
  created_at: string;
  updated_at: string;
  confirmed_at: string;
  rejected_at: string;
  hypothesisIsCandidateFact?: false;
  allowedWhileUnconfirmed?: Array<"learning" | "memory_prompt">;
  copyPolicy?: {
    hypothesisIsCandidateFact: false;
    copyOnlyBoundConfirmedClaims: true;
  };
}

export interface CandidateHypothesisLearningTask {
  task_id: string;
  hypothesis_id: string;
  task_kind:
    | "review_checklist"
    | "deep_dive_question"
    | "minimal_verification";
  content: string;
  source_fingerprint: string;
  status: "pending" | "completed" | "dismissed";
  revision: number;
  completion_evidence: string;
  created_at: string;
  updated_at: string;
  completed_at: string;
}

export interface CandidateContributionHypothesisWorkspace {
  contractVersion: "candidate_contribution_hypothesis_learning_v1";
  opportunityId: string;
  hypotheses: CandidateContributionHypothesis[];
  learningTasks: CandidateHypothesisLearningTask[];
  completionPolicy: string;
  externalWritePerformed: false;
}

export interface CandidateContributionHypothesisGenerationItem {
  created: boolean;
  hypothesis: CandidateContributionHypothesis;
}

export interface CandidateContributionHypothesisReviewResult {
  hypothesis: CandidateContributionHypothesis;
  learningTasks: CandidateHypothesisLearningTask[];
}

export interface CandidateContributionHypothesisConfirmationResult {
  hypothesis: CandidateContributionHypothesis;
  recruiterChatExplanation: string;
  externalWritePerformed: false;
}

export class CandidateApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly details: Record<string, unknown>;
  readonly requestId: string;

  constructor({
    status,
    code,
    message,
    details = {},
    requestId = "",
  }: {
    status: number;
    code: string;
    message: string;
    details?: Record<string, unknown>;
    requestId?: string;
  }) {
    super(message);
    this.name = "CandidateApiError";
    this.status = status;
    this.code = code;
    this.details = details;
    this.requestId = requestId;
  }
}

async function jsonRequest<T>(
  path: string,
  init: RequestInit = {},
): Promise<T> {
  const response = await candidateFetch(path, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...(init.headers || {}),
    },
  });
  const payload = (await response.json().catch(() => ({}))) as {
    detail?: string;
    error?: string | {
      code?: string;
      message?: string;
      details?: Record<string, unknown>;
    };
    requestId?: string;
    meta?: { requestId?: string };
  };
  if (!response.ok) {
    const structuredError = typeof payload.error === "object" ? payload.error : undefined;
    throw new CandidateApiError({
      status: response.status,
      code: structuredError?.code
        || (typeof payload.error === "string" ? payload.error : "candidate_api_error"),
      message: structuredError?.message
        || payload.detail
        || (typeof payload.error === "string" ? payload.error : "")
        || `本地操作失败（${response.status}）`,
      details: structuredError?.details,
      requestId: payload.meta?.requestId
        || payload.requestId
        || response.headers.get("X-Request-ID")
        || "",
    });
  }
  return payload as T;
}

async function preferenceRequest<T>(
  path: string,
  init: RequestInit = {},
): Promise<T> {
  const payload = await jsonRequest<{ data: T }>(path, init);
  return payload.data;
}

async function workspaceMutation(
  path: string,
  init: RequestInit,
): Promise<WorkspaceSnapshot> {
  const payload = await jsonRequest<{ workspace: WorkspaceSnapshot }>(path, init);
  return payload.workspace;
}

export async function loadWorkspace(signal?: AbortSignal): Promise<WorkspaceSnapshot> {
  const response = await candidateFetch("/api/workspace", { signal, cache: "no-store" });
  if (!response.ok) throw new Error(`本地工作区接口返回 ${response.status}`);
  return response.json() as Promise<WorkspaceSnapshot>;
}

export async function saveSearchPreferences(
  expectedProfileFingerprint: string,
  preferences: SearchPreferences,
): Promise<WorkspaceSnapshot> {
  const payload = await jsonRequest<{ workspace: WorkspaceSnapshot }>(
    "/api/profile/preferences",
    {
      method: "POST",
      body: JSON.stringify({
        expectedProfileFingerprint,
        preferences,
      }),
    },
  );
  return payload.workspace;
}

export async function loadCandidatePreferences(
  signal?: AbortSignal,
): Promise<CandidatePreferenceSnapshot> {
  return preferenceRequest<CandidatePreferenceSnapshot>(
    "/api/profile/preferences",
    { signal, cache: "no-store" },
  );
}

export async function createCandidatePreferencePreset(
  name: string,
  preferences: SearchPreferences,
): Promise<CandidatePreferencePreset> {
  return preferenceRequest<CandidatePreferencePreset>(
    "/api/profile/preference_presets",
    {
      method: "POST",
      body: JSON.stringify({
        action: "create",
        profileId: "primary",
        name,
        preferences,
      }),
    },
  );
}

export async function renameCandidatePreferencePreset(
  presetId: string,
  expectedVersion: number,
  name: string,
): Promise<CandidatePreferencePreset> {
  return preferenceRequest<CandidatePreferencePreset>(
    "/api/profile/preference_presets",
    {
      method: "POST",
      body: JSON.stringify({
        action: "rename",
        profileId: "primary",
        presetId,
        expectedVersion,
        name,
      }),
    },
  );
}

export async function updateCandidatePreferencePreset(
  presetId: string,
  expectedVersion: number,
  preferences: SearchPreferences,
): Promise<CandidatePreferencePreset> {
  return preferenceRequest<CandidatePreferencePreset>(
    "/api/profile/preference_presets",
    {
      method: "POST",
      body: JSON.stringify({
        action: "update",
        profileId: "primary",
        presetId,
        expectedVersion,
        preferences,
      }),
    },
  );
}

export async function deleteCandidatePreferencePreset(
  presetId: string,
  expectedVersion: number,
): Promise<{ deleted: true; presetId: string }> {
  return preferenceRequest<{ deleted: true; presetId: string }>(
    "/api/profile/preference_presets",
    {
      method: "POST",
      body: JSON.stringify({
        action: "delete",
        profileId: "primary",
        presetId,
        expectedVersion,
      }),
    },
  );
}

export async function loadCandidateLocationPreferences(
  signal?: AbortSignal,
): Promise<CandidateLocationPreferencesSnapshot> {
  return preferenceRequest<CandidateLocationPreferencesSnapshot>(
    "/api/profile/location_preferences",
    { signal, cache: "no-store" },
  );
}

export async function saveCandidateRecruitmentProcessPreference({
  expectedVersion,
  expectedFingerprint,
  preference,
}: {
  expectedVersion: number;
  expectedFingerprint: string;
  preference: CandidateRecruitmentProcessPreferenceInput;
}): Promise<CandidateLocationPreferencesSnapshot> {
  return preferenceRequest<CandidateLocationPreferencesSnapshot>(
    "/api/profile/recruitment_process_preference",
    {
      method: "PUT",
      body: JSON.stringify({
        expectedVersion,
        expectedFingerprint,
        source: "strategy",
        preference,
      }),
    },
  );
}

export async function saveCandidateCommutePreference({
  expectedVersion,
  expectedFingerprint,
  preference,
}: {
  expectedVersion: number;
  expectedFingerprint: string;
  preference: CandidateCommutePreferenceInput;
}): Promise<CandidateLocationPreferencesSnapshot> {
  return preferenceRequest<CandidateLocationPreferencesSnapshot>(
    "/api/profile/commute_preference",
    {
      method: "PUT",
      body: JSON.stringify({
        expectedVersion,
        expectedFingerprint,
        source: "strategy",
        preference: {
          ...preference,
          commuteWeight: Math.round(preference.commuteWeight),
        },
      }),
    },
  );
}

export async function saveCandidateLocationAnchor({
  expectedFingerprint,
  expectedVersion,
  anchorId,
  anchor,
}: {
  expectedFingerprint: string;
  expectedVersion?: number;
  anchorId?: string;
  anchor: CandidateLocationAnchorPublicInput;
}): Promise<CandidateLocationPreferencesSnapshot> {
  const path = anchorId
    ? `/api/profile/location_anchors/${encodeURIComponent(anchorId)}`
    : "/api/profile/location_anchors";
  return preferenceRequest<CandidateLocationPreferencesSnapshot>(
    path,
    {
      method: anchorId ? "PUT" : "POST",
      body: JSON.stringify({
        expectedFingerprint,
        ...(anchorId ? { expectedVersion } : {}),
        source: "strategy",
        anchor,
      }),
    },
  );
}

export async function saveCandidatePreferredRegion({
  expectedFingerprint,
  expectedVersion,
  regionId,
  region,
}: {
  expectedFingerprint: string;
  expectedVersion?: number;
  regionId?: string;
  region: CandidatePreferredRegionInput;
}): Promise<CandidateLocationPreferencesSnapshot> {
  const path = regionId
    ? `/api/profile/preferred_regions/${encodeURIComponent(regionId)}`
    : "/api/profile/preferred_regions";
  return preferenceRequest<CandidateLocationPreferencesSnapshot>(
    path,
    {
      method: regionId ? "PUT" : "POST",
      body: JSON.stringify({
        expectedFingerprint,
        ...(regionId ? { expectedVersion } : {}),
        source: "strategy",
        region,
      }),
    },
  );
}

export async function grantCandidateLocationStorageAuthorization({
  maxPrecision,
  purpose,
}: {
  maxPrecision: CandidateLocationPrecision;
  purpose: string;
}): Promise<CandidateLocationPreferencesSnapshot> {
  return preferenceRequest<CandidateLocationPreferencesSnapshot>(
    "/api/profile/location_storage_authorizations",
    { method: "POST", body: JSON.stringify({ maxPrecision, purpose }) },
  );
}

export async function revokeCandidateLocationStorageAuthorization(
  authorizationId: string,
): Promise<CandidateLocationPreferencesSnapshot> {
  return preferenceRequest<CandidateLocationPreferencesSnapshot>(
    `/api/profile/location_storage_authorizations/${encodeURIComponent(authorizationId)}/revoke`,
    { method: "POST", body: JSON.stringify({ purgePrivateValues: true }) },
  );
}

export async function grantCandidateRouteAuthorization({
  providerName,
  maxPrecision,
  purpose,
}: {
  providerName: string;
  maxPrecision: CandidatePrivateLocationPrecision;
  purpose: string;
}): Promise<CandidateLocationPreferencesSnapshot> {
  return preferenceRequest<CandidateLocationPreferencesSnapshot>(
    "/api/profile/route_authorizations",
    {
      method: "POST",
      body: JSON.stringify({ providerName, maxPrecision, purpose, singleUse: true }),
    },
  );
}

export async function revokeCandidateRouteAuthorization(
  authorizationId: string,
): Promise<CandidateLocationPreferencesSnapshot> {
  return preferenceRequest<CandidateLocationPreferencesSnapshot>(
    `/api/profile/route_authorizations/${encodeURIComponent(authorizationId)}/revoke`,
    { method: "POST", body: "{}" },
  );
}

export async function saveCandidatePrivateLocationValue({
  anchorId,
  value,
}: {
  anchorId: string;
  value: CandidatePrivateLocationValueRequest;
}): Promise<CandidateLocationPreferencesSnapshot> {
  return preferenceRequest<CandidateLocationPreferencesSnapshot>(
    `/api/profile/location_anchors/${encodeURIComponent(anchorId)}/private`,
    { method: "POST", body: JSON.stringify(value) },
  );
}

export async function purgeCandidatePrivateLocationValue({
  anchorId,
  expectedAnchorVersion,
  storageAuthorizationId,
}: {
  anchorId: string;
  expectedAnchorVersion: number;
  storageAuthorizationId: string;
}): Promise<CandidateLocationPreferencesSnapshot> {
  return preferenceRequest<CandidateLocationPreferencesSnapshot>(
    `/api/profile/location_anchors/${encodeURIComponent(anchorId)}/private/purge`,
    {
      method: "POST",
      body: JSON.stringify({ expectedAnchorVersion, storageAuthorizationId }),
    },
  );
}

export async function assessCandidateCommute({
  opportunityId,
  request,
}: {
  opportunityId: string;
  request: CandidateCommuteAssessmentRequest;
}): Promise<CandidateCommuteAssessment> {
  return preferenceRequest<CandidateCommuteAssessment>(
    `/api/opportunities/${encodeURIComponent(opportunityId)}/commute_assessments`,
    { method: "POST", body: JSON.stringify(request) },
  );
}

export async function queryCandidateJobs({
  filters,
  sort,
  limit = 100,
}: {
  filters: CandidateJobQueryFilters;
  sort: CandidateJobSortItem[];
  limit?: number;
}): Promise<CandidateJobQueryResponse> {
  const result = await preferenceRequest<CandidateJobQueryResponse>(
    "/api/jobs/query",
    {
      method: "POST",
      body: JSON.stringify({ filters, sort, limit }),
    },
  );
  if (!result || !Array.isArray(result.items)) {
    throw new Error("本地服务返回的岗位查询格式无效，请升级或重启本地服务。");
  }
  return result;
}

export async function loadCandidateOpportunityDecisionWorkspace(
  opportunityId: string,
  signal?: AbortSignal,
): Promise<CandidateOpportunityDecisionWorkspace> {
  const result = await preferenceRequest<CandidateOpportunityDecisionWorkspace>(
    `/api/jobs/${encodeURIComponent(opportunityId)}/decision-workspace`,
    {
      method: "POST",
      body: JSON.stringify({}),
      signal,
      cache: "no-store",
    },
  );
  if (!result || typeof result !== "object" || !result.opportunity) {
    throw new Error("本地服务返回的岗位决策工作区格式无效，请升级或重启本地服务。");
  }
  return result;
}

export async function loadCandidateCompany360Workspace(
  opportunityId: string,
  signal?: AbortSignal,
): Promise<CandidateCompany360Workspace> {
  const result = await preferenceRequest<CandidateCompany360Workspace>(
    `/api/jobs/${encodeURIComponent(opportunityId)}/company-360-workspace`,
    {
      method: "POST",
      body: JSON.stringify({}),
      signal,
      cache: "no-store",
    },
  );
  if (
    !result
    || typeof result !== "object"
    || result.contractVersion !== "company_360_workspace_v1"
    || !["available", "identity_unverified", "not_found"].includes(result.availability)
    || !result.opportunityContext
  ) {
    throw new Error("本地服务返回的公司全景工作区格式无效，请升级或重启本地服务。");
  }
  return result;
}

export async function saveCandidateCompanyResearchPolicy({
  expectedVersion,
  enabled,
  strategy,
}: {
  expectedVersion: number;
  enabled: boolean;
  strategy: CandidateCompanyResearchPolicy["strategy"];
}): Promise<CandidateCompanyResearchPolicy> {
  return preferenceRequest<CandidateCompanyResearchPolicy>(
    "/api/company-research/policy",
    {
      method: "POST",
      body: JSON.stringify({
        profileId: "primary",
        expectedVersion,
        enabled,
        strategy,
      }),
    },
  );
}

export async function executeCandidateCompanyResearch(
  opportunityId: string,
  phase: "initial" | "deep",
): Promise<Record<string, unknown>> {
  return preferenceRequest<Record<string, unknown>>(
    `/api/jobs/${encodeURIComponent(opportunityId)}/company-research-execute`,
    {
      method: "POST",
      body: JSON.stringify({ phase, maximumResults: 5 }),
    },
  );
}

export async function loadCandidateContributionHypothesisWorkspace(
  opportunityId: string,
  signal?: AbortSignal,
): Promise<CandidateContributionHypothesisWorkspace> {
  const result = await preferenceRequest<CandidateContributionHypothesisWorkspace>(
    `/api/jobs/${encodeURIComponent(opportunityId)}/contribution-hypotheses-workspace`,
    {
      method: "POST",
      body: JSON.stringify({}),
      signal,
      cache: "no-store",
    },
  );
  if (
    !result
    || result.contractVersion !== "candidate_contribution_hypothesis_learning_v1"
    || result.opportunityId !== opportunityId
    || !Array.isArray(result.hypotheses)
    || !Array.isArray(result.learningTasks)
  ) {
    throw new Error("候选贡献假设工作区格式无效，请升级或重启本地服务。");
  }
  return result;
}

export async function generateCandidateContributionHypotheses(
  opportunityId: string,
): Promise<CandidateContributionHypothesisGenerationItem[]> {
  const result = await preferenceRequest<CandidateContributionHypothesisGenerationItem[]>(
    `/api/jobs/${encodeURIComponent(opportunityId)}/contribution-hypotheses/generate`,
    {
      method: "POST",
      body: JSON.stringify({
        sourceEvidenceIds: [],
        triggerKind: "jd",
      }),
    },
  );
  if (!Array.isArray(result)) {
    throw new Error("候选贡献假设生成结果格式无效，请刷新后重试。");
  }
  return result;
}

export async function editCandidateContributionHypothesis({
  hypothesisId,
  expectedRevision,
  hypothesisText,
  confidence,
  followUpPoints,
  reviewTopics,
  minimalVerificationTasks,
}: {
  hypothesisId: string;
  expectedRevision: number;
  hypothesisText: string;
  confidence: number;
  followUpPoints: string[];
  reviewTopics: string[];
  minimalVerificationTasks: string[];
}): Promise<CandidateContributionHypothesis> {
  return preferenceRequest<CandidateContributionHypothesis>(
    `/api/contribution-hypotheses/${encodeURIComponent(hypothesisId)}/edit`,
    {
      method: "POST",
      body: JSON.stringify({
        expectedRevision,
        hypothesisText,
        confidence,
        followUpPoints,
        reviewTopics,
        minimalVerificationTasks,
      }),
    },
  );
}

export async function markCandidateContributionHypothesisNeedsReview(
  hypothesisId: string,
  expectedRevision: number,
): Promise<CandidateContributionHypothesisReviewResult> {
  return preferenceRequest<CandidateContributionHypothesisReviewResult>(
    `/api/contribution-hypotheses/${encodeURIComponent(hypothesisId)}/needs-review`,
    {
      method: "POST",
      body: JSON.stringify({ expectedRevision }),
    },
  );
}

export async function confirmCandidateContributionHypothesis(
  hypothesisId: string,
  expectedRevision: number,
  useScopes: CandidateContributionHypothesisUseScope[],
): Promise<CandidateContributionHypothesisConfirmationResult> {
  return preferenceRequest<CandidateContributionHypothesisConfirmationResult>(
    `/api/contribution-hypotheses/${encodeURIComponent(hypothesisId)}/confirm`,
    {
      method: "POST",
      body: JSON.stringify({ expectedRevision, useScopes }),
    },
  );
}

export async function rejectCandidateContributionHypothesis(
  hypothesisId: string,
  expectedRevision: number,
  reason: string,
): Promise<CandidateContributionHypothesis> {
  return preferenceRequest<CandidateContributionHypothesis>(
    `/api/contribution-hypotheses/${encodeURIComponent(hypothesisId)}/reject`,
    {
      method: "POST",
      body: JSON.stringify({ expectedRevision, reason }),
    },
  );
}

export async function completeCandidateHypothesisLearningTask(
  taskId: string,
  expectedRevision: number,
  completionEvidence: string,
): Promise<CandidateHypothesisLearningTask> {
  return preferenceRequest<CandidateHypothesisLearningTask>(
    `/api/hypothesis-learning-tasks/${encodeURIComponent(taskId)}/complete`,
    {
      method: "POST",
      body: JSON.stringify({ expectedRevision, completionEvidence }),
    },
  );
}

export async function loadCandidateRequirementIntelligenceWorkspace(
  opportunityId: string,
  signal?: AbortSignal,
): Promise<CandidateRequirementIntelligenceWorkspace> {
  const result = await preferenceRequest<CandidateRequirementIntelligenceWorkspace>(
    `/api/jobs/${encodeURIComponent(opportunityId)}/requirement-intelligence-workspace`,
    {
      method: "POST",
      body: JSON.stringify({}),
      signal,
      cache: "no-store",
    },
  );
  if (
    !result
    || result.contractVersion !== "2.0"
    || !result.jobPanel
    || !Array.isArray(result.jobPanel.sections)
    || !result.market
  ) {
    throw new Error("岗位要求情报格式无效，请升级或重启本地服务。");
  }
  return result;
}

export async function loadCandidateRequirementMarketWorkspace(
  limit = 100,
  signal?: AbortSignal,
): Promise<CandidateRequirementMarketWorkspace> {
  const result = await preferenceRequest<CandidateRequirementMarketWorkspace>(
    "/api/requirements/intelligence/market-workspace",
    {
      method: "POST",
      body: JSON.stringify({ limit }),
      signal,
      cache: "no-store",
    },
  );
  if (
    !result
    || result.contractVersion !== "2.0"
    || !Array.isArray(result.statistics)
    || !result.coverage
  ) {
    throw new Error("市场要求情报格式无效，请升级或重启本地服务。");
  }
  return result;
}

export async function listCandidateJobFilterPresets(
  profileId = "primary",
): Promise<CandidateJobFilterPreset[]> {
  const result = await preferenceRequest<CandidateJobFilterPreset[]>(
    `/api/job-filter-presets?profileId=${encodeURIComponent(profileId)}`,
    { cache: "no-store" },
  );
  if (!Array.isArray(result)) {
    throw new Error("本地服务返回的筛选预设格式无效，请升级或重启本地服务。");
  }
  return result;
}

export async function loadCandidateJobFilterPreset(
  presetId: string,
): Promise<CandidateJobFilterPreset> {
  const result = await preferenceRequest<CandidateJobFilterPreset>(
    `/api/job-filter-presets/${encodeURIComponent(presetId)}`,
    { cache: "no-store" },
  );
  if (!result || typeof result !== "object" || !result.presetId) {
    throw new Error("本地服务返回的筛选预设格式无效，请升级或重启本地服务。");
  }
  return result;
}

export async function saveCandidateJobFilterPreset({
  presetId,
  name,
  filters,
  sort,
  expectedVersion,
}: {
  presetId: string;
  name: string;
  filters: CandidateJobQueryFilters;
  sort: CandidateJobSortItem[];
  expectedVersion: number;
}): Promise<CandidateJobFilterPreset> {
  const result = await preferenceRequest<CandidateJobFilterPreset>(
    `/api/job-filter-presets/${encodeURIComponent(presetId)}`,
    {
      method: "PUT",
      body: JSON.stringify({
        name,
        filters,
        sort,
        profileId: "primary",
        expectedVersion,
      }),
    },
  );
  if (!result || typeof result !== "object" || !result.presetId) {
    throw new Error("本地服务返回的筛选预设格式无效，请升级或重启本地服务。");
  }
  return result;
}

export async function deleteCandidateJobFilterPreset({
  presetId,
  expectedVersion,
}: {
  presetId: string;
  expectedVersion: number;
}): Promise<{ presetId: string; deleted: boolean }> {
  const result = await preferenceRequest<{ presetId: string; deleted: boolean }>(
    `/api/job-filter-presets/${encodeURIComponent(presetId)}?expectedVersion=${expectedVersion}`,
    { method: "DELETE" },
  );
  if (!result || typeof result !== "object" || result.deleted !== true) {
    throw new Error("本地服务未确认筛选预设已删除。");
  }
  return result;
}

export async function createCandidatePreferenceDraft({
  expectedPreferenceFingerprint,
  patch,
  source,
}: {
  expectedPreferenceFingerprint: string;
  patch: Partial<SearchPreferences>;
  source: PreferenceDraftCreateSource;
}): Promise<CandidatePreferenceDraft> {
  return preferenceRequest<CandidatePreferenceDraft>(
    "/api/profile/preference_drafts",
    {
      method: "POST",
      body: JSON.stringify({
        profileId: "primary",
        expectedPreferenceFingerprint,
        patch,
        source,
      }),
    },
  );
}

export async function loadCandidatePreferenceDraft(
  draftId: string,
  signal?: AbortSignal,
): Promise<CandidatePreferenceDraft> {
  return preferenceRequest<CandidatePreferenceDraft>(
    `/api/profile/preference_drafts/${encodeURIComponent(draftId)}`,
    { signal, cache: "no-store" },
  );
}

export async function applyCandidatePreferenceDraft({
  draftId,
  expectedPreferenceFingerprint,
  authorizationNote,
}: {
  draftId: string;
  expectedPreferenceFingerprint: string;
  authorizationNote?: string;
}): Promise<CandidatePreferenceApplyResult> {
  return preferenceRequest<CandidatePreferenceApplyResult>(
    `/api/profile/preference_drafts/${encodeURIComponent(draftId)}/apply`,
    {
      method: "POST",
      body: JSON.stringify({
        expectedPreferenceFingerprint,
        confirmed: true,
        ...(authorizationNote?.trim()
          ? { authorizationNote: authorizationNote.trim() }
          : {}),
      }),
    },
  );
}

export async function importCandidateDocument(
  file: File,
): Promise<{ workspace: WorkspaceSnapshot; created: boolean }> {
  const response = await candidateFetch("/api/documents/import", {
    method: "POST",
    headers: {
      "Content-Type": "application/octet-stream",
      "X-File-Name": encodeURIComponent(file.name),
    },
    body: file,
  });
  const payload = (await response.json().catch(() => ({}))) as {
    workspace?: WorkspaceSnapshot;
    created?: boolean;
    detail?: string;
    error?: string;
  };
  if (
    !response.ok
    || !payload.workspace
    || typeof payload.created !== "boolean"
  ) {
    throw new Error(payload.detail || payload.error || `资料导入失败（${response.status}）`);
  }
  return {
    workspace: payload.workspace,
    created: payload.created,
  };
}

export async function setCandidateDocumentAccess(
  documentId: string,
  granted: boolean,
): Promise<WorkspaceSnapshot> {
  return workspaceMutation(
    `/api/documents/${encodeURIComponent(documentId)}/access`,
    {
      method: "POST",
      body: JSON.stringify({ granted }),
    },
  );
}

export type CandidateDocumentLifecycleStatus =
  | "active"
  | "removed"
  | "purge_pending"
  | "purged";

export interface CandidateDocumentLifecycleState {
  contractVersion: "source_document_lifecycle_v1";
  documentId: string;
  status: CandidateDocumentLifecycleStatus;
  version: number;
  displayName: string;
  contentFingerprint: string;
  fileSha256: string;
  codexAccessAllowed: boolean | null;
  removedAt: string;
  restoredAt: string;
  purgeScheduledAt: string;
  purgedAt: string;
  lastImpactReportId: string;
  createdAt: string;
  updatedAt: string;
}

export interface CandidateDocumentAnalysisSegment {
  segmentId: string;
  ordinal: number;
  locator: Record<string, unknown>;
  characterCount: number;
  estimatedTokens: number;
  tokenCountIsEstimated: true;
}

export interface CandidateDocumentAnalysisProjection {
  documentId: string;
  lifecycleStatus: CandidateDocumentLifecycleStatus;
  contentAvailable: boolean;
  extraction?: {
    status: string;
    characters: number;
    segmentCount: number;
  };
  authorization?: { codexAccessGranted: boolean };
  analysis?: {
    status: string;
    analysisRunId: string;
    usedSegments: CandidateDocumentAnalysisSegment[];
    returnedCharacters: number;
    estimatedTokens: number;
    tokenCountIsEstimated: true;
    cacheHit: boolean;
    estimatedTokensSaved: number;
  };
  review?: {
    draftFactCount: number;
    confirmedFactCount: number;
    confirmationRequired: boolean;
    draftGenerationStatus: string;
    userConfirmationStatus: string;
  };
  tokenCountIsEstimated?: true;
  externalCallsPerformed: false;
}

export interface CandidateDocumentRetentionPolicy {
  contractVersion: "source_document_lifecycle_v1";
  policyId: string;
  version: number;
  removedDocumentRetentionDays: number;
  backupRetentionDays: number;
  minimalAuditRetentionDays: number;
  impactReportTtlDays: number;
  actor: string;
  createdAt: string;
  tokenAccountingIsEstimated: true;
  retentionIsFinite: true;
}

export interface CandidateDocumentLifecycleItem {
  document: CandidateDocument;
  lifecycle: CandidateDocumentLifecycleState;
  analysisProjection: CandidateDocumentAnalysisProjection;
}

export interface CandidateDocumentLifecycleWorkspace {
  contractVersion: "candidate_document_vault_v1";
  summary: {
    documentCount: number;
    activeCount: number;
    removedCount: number;
    pendingPurgeCount: number;
    pendingOcrCount: number;
    pendingAnalysisCount: number;
    pendingConfirmationCount: number;
  };
  retentionPolicy: CandidateDocumentRetentionPolicy;
  analysisAvailable: boolean;
  documents: CandidateDocumentLifecycleItem[];
  externalCallsPerformed: false;
}

export interface CandidateDocumentPurgeArtifact {
  artifactType: string;
  artifactId: string;
  actionKey: string;
  allowedActions: Array<"delete" | "invalidated" | "regenerate">;
}

export interface CandidateDocumentPurgeImpactReport {
  contractVersion: "source_document_lifecycle_v1";
  reportId: string;
  documentId: string;
  reportVersion: number;
  lifecycleVersion: number;
  dependencyFingerprint: string;
  reportFingerprint: string;
  status: "preview" | "cancelled" | "executed" | "expired";
  clearedBySystem: Array<Record<string, unknown>>;
  retainedUntil: Array<Record<string, unknown>>;
  userActionRequired: Array<Record<string, unknown>>;
  confirmedFacts: Array<Record<string, unknown>>;
  draftEvidence: Array<Record<string, unknown>>;
  dependentArtifacts: CandidateDocumentPurgeArtifact[];
  analysisSelection: Array<Record<string, unknown>>;
  retentionPolicyVersion: number;
  retentionIsFinite: true;
  externalCallsPerformed: false;
  expiresAt: string;
  createdAt: string;
  updatedAt: string;
}

export interface CandidateDocumentLifecycleMutation<T> {
  data: T;
  workspace: WorkspaceSnapshot;
  documentWorkspace: CandidateDocumentLifecycleWorkspace;
}

export async function loadCandidateDocumentLifecycleWorkspace(
  signal?: AbortSignal,
): Promise<CandidateDocumentLifecycleWorkspace> {
  return preferenceRequest<CandidateDocumentLifecycleWorkspace>(
    "/api/documents/lifecycle-workspace",
    { signal, cache: "no-store" },
  );
}

export async function updateCandidateDocumentRetentionPolicy(
  request: {
    expectedVersion: number;
    removedDocumentRetentionDays: number;
    backupRetentionDays: number;
    minimalAuditRetentionDays: number;
    impactReportTtlDays: number;
  },
): Promise<CandidateDocumentLifecycleMutation<CandidateDocumentRetentionPolicy>> {
  return jsonRequest(
    "/api/documents/retention-policy",
    { method: "POST", body: JSON.stringify(request) },
  );
}

export async function removeCandidateDocument(
  documentId: string,
  expectedVersion: number,
): Promise<CandidateDocumentLifecycleMutation<CandidateDocumentLifecycleState>> {
  return jsonRequest(
    `/api/documents/${encodeURIComponent(documentId)}/remove`,
    {
      method: "POST",
      body: JSON.stringify({ expectedVersion }),
    },
  );
}

export async function restoreCandidateDocument(
  documentId: string,
  expectedVersion: number,
): Promise<CandidateDocumentLifecycleMutation<CandidateDocumentLifecycleState>> {
  return jsonRequest(
    `/api/documents/${encodeURIComponent(documentId)}/restore`,
    {
      method: "POST",
      body: JSON.stringify({ expectedVersion }),
    },
  );
}

export async function previewCandidateDocumentPurge(
  documentId: string,
  expectedVersion: number,
): Promise<CandidateDocumentLifecycleMutation<CandidateDocumentPurgeImpactReport>> {
  return jsonRequest(
    `/api/documents/${encodeURIComponent(documentId)}/purge-preview`,
    {
      method: "POST",
      body: JSON.stringify({ expectedVersion }),
    },
  );
}

export async function loadCandidateDocumentPurgeReport(
  reportId: string,
  signal?: AbortSignal,
): Promise<CandidateDocumentPurgeImpactReport> {
  return preferenceRequest<CandidateDocumentPurgeImpactReport>(
    `/api/documents/purge-reports/${encodeURIComponent(reportId)}`,
    { signal, cache: "no-store" },
  );
}

export async function cancelCandidateDocumentPurge(
  reportId: string,
  expectedLifecycleVersion: number,
): Promise<CandidateDocumentLifecycleMutation<{
  cancelled: true;
  idempotentReplay: boolean;
  state: CandidateDocumentLifecycleState;
}>> {
  return jsonRequest(
    `/api/documents/purge-reports/${encodeURIComponent(reportId)}/cancel`,
    {
      method: "POST",
      body: JSON.stringify({ expectedLifecycleVersion }),
    },
  );
}

export async function executeCandidateDocumentPurge(
  reportId: string,
  request: {
    expectedLifecycleVersion: number;
    confirmedFactAction: "deactivate" | "cancel" | "not_applicable";
    artifactActions: Record<string, "delete" | "invalidated" | "regenerate">;
  },
): Promise<CandidateDocumentLifecycleMutation<{
  purged: boolean;
  cancelled: boolean;
  idempotentReplay?: boolean;
  state: CandidateDocumentLifecycleState;
  clearedBySystem?: Array<Record<string, unknown>>;
  retainedUntil?: Array<Record<string, unknown>>;
  userActionRequired?: Array<Record<string, unknown>>;
}>> {
  return jsonRequest(
    `/api/documents/purge-reports/${encodeURIComponent(reportId)}/execute`,
    { method: "POST", body: JSON.stringify(request) },
  );
}

export async function analyzeCandidateDocument(
  documentId: string,
  expectedVersion: number,
  forceRefresh = false,
): Promise<CandidateDocumentLifecycleMutation<{
  analysisProjection: CandidateDocumentAnalysisProjection;
  cacheHit: boolean;
  modelCallPerformed: boolean;
  externalCallsPerformed: boolean;
}>> {
  return jsonRequest(
    `/api/documents/${encodeURIComponent(documentId)}/analyze`,
    {
      method: "POST",
      body: JSON.stringify({ expectedVersion, forceRefresh }),
    },
  );
}

export const CANDIDATE_DOCUMENT_MULTIMODAL_WEB_CONTRACT_VERSION =
  "candidate_document_multimodal_web_v1" as const;

export interface CandidateDocumentMultimodalBoundingBox {
  x: number;
  y: number;
  width: number;
  height: number;
  imageWidth: number;
  imageHeight: number;
}

export interface CandidateDocumentMultimodalRun {
  runId: string;
  documentId: string;
  status: "completed" | "partial" | "ocr_required";
  detectedMime: string;
  fileSuffix: string;
  extractorVersion: string;
  warnings: string[];
  structureSegmentCount: number;
  ocrSpanCount: number;
  visualDraftCount: number;
  createdAt: string;
}

export interface CandidateDocumentOcrReviewItem {
  itemType: "ocr_span";
  spanId: string;
  fingerprint: string;
  text: string;
  pageIndex: number;
  imageIndex: number;
  boundingBox: CandidateDocumentMultimodalBoundingBox;
  engine: string;
  engineVersion: string;
  confidence: number;
  lowConfidenceThreshold: number;
  lowConfidence: boolean;
  rotationDegrees: 0 | 90 | 180 | 270;
  reviewState: "pending" | "accepted" | "rejected";
  factStatus: "draft_only";
  resumeEligible: false;
  recruiterChatEligible: false;
}

export interface CandidateDocumentVisualReviewItem {
  itemType: "visual_inference";
  draftId: string;
  fingerprint: string;
  summary: string;
  pageIndex: number;
  imageIndex: number;
  boundingBox: CandidateDocumentMultimodalBoundingBox | null;
  analyzer: string;
  analyzerVersion: string;
  confidence: number;
  lowConfidenceThreshold: number;
  lowConfidence: boolean;
  externalAnalyzer: boolean;
  authorizationId: string;
  reviewState: "pending";
  factStatus: "draft_only";
  resumeEligible: false;
  recruiterChatEligible: false;
}

export interface CandidateDocumentExternalVisualAuthorization {
  authorizationId: string;
  documentId: string;
  analyzer: string;
  purpose: string;
  status: "granted" | "revoked";
  expiresAt: string;
  createdAt: string;
  externalCallPerformed: false;
}

export interface CandidateDocumentMultimodalSummary {
  documentId: string;
  run: CandidateDocumentMultimodalRun;
  pendingOcrCount: number;
  pendingVisualCount: number;
  lowConfidenceCount: number;
  externalVisualAuthorizationCount: number;
  reviewFingerprint: string;
}

export interface CandidateDocumentMultimodalCapabilities {
  supportedExtensions: {
    p0: string[];
    p1: string[];
    conditional: string[];
  };
  blockedExtensions: string[];
  legacyDocRequiresSafeLocalConverter: true;
  legacyDocConverterAvailable: boolean;
  maxBytes: number;
  maxPixels: number;
  maxPages: number;
  docxEmbeddedImageOcrOptIn: true;
  externalVisualDefaultEnabled: false;
  externalVisualAuthorizationRequired: true;
  externalVisualAnalyzers: string[];
}

export interface CandidateDocumentMultimodalWorkspace {
  contractVersion: typeof CANDIDATE_DOCUMENT_MULTIMODAL_WEB_CONTRACT_VERSION;
  summary: {
    documentCount: number;
    pendingOcrCount: number;
    pendingVisualCount: number;
    lowConfidenceCount: number;
    externalVisualAuthorizationCount: number;
  };
  capabilities: CandidateDocumentMultimodalCapabilities;
  documents: CandidateDocumentMultimodalSummary[];
  safety: {
    macrosExecuted: false;
    formulaScriptsExecuted: false;
    archiveExtractionAllowed: false;
    externalVisualDefaultEnabled: false;
    unconfirmedResumeUseAllowed: false;
    unconfirmedRecruiterChatUseAllowed: false;
  };
  externalCallsPerformed: false;
}

export interface CandidateDocumentMultimodalReviewWorkspace {
  contractVersion: typeof CANDIDATE_DOCUMENT_MULTIMODAL_WEB_CONTRACT_VERSION;
  documentId: string;
  reviewFingerprint: string;
  run: CandidateDocumentMultimodalRun;
  pendingReview: {
    ocrSpanCount: number;
    visualDraftCount: number;
    lowConfidenceCount: number;
  };
  ocrSpans: CandidateDocumentOcrReviewItem[];
  visualDrafts: CandidateDocumentVisualReviewItem[];
  externalVisualAnalysis: {
    defaultEnabled: false;
    authorizationRequired: true;
    activeAuthorization: CandidateDocumentExternalVisualAuthorization | null;
    availableAnalyzers: string[];
  };
  safety: {
    reviewRequiredBeforeEvidenceDraft: true;
    evidenceDraftRequiresSeparateFactConfirmation: true;
    unconfirmedResumeUseAllowed: false;
    unconfirmedRecruiterChatUseAllowed: false;
  };
  externalCallsPerformed: false;
}

export interface CandidateDocumentMultimodalImportResponse {
  data: {
    contractVersion: typeof CANDIDATE_DOCUMENT_MULTIMODAL_WEB_CONTRACT_VERSION;
    created: boolean;
    document: CandidateDocument;
    pendingReview: {
      ocrSpanCount: number;
      visualDraftCount: number;
      lowConfidenceCount: number;
    };
    providerCalls: {
      ocr: number;
      pdfRasterizer: number;
      visual: 0;
      legacyDocConverter: number;
    };
    externalVisualAnalysisEnabled: false;
    externalCallsPerformed: false;
  };
  workspace: WorkspaceSnapshot;
  documentWorkspace: CandidateDocumentLifecycleWorkspace;
  multimodalWorkspace: CandidateDocumentMultimodalWorkspace;
}

export async function importCandidateMultimodalDocument(
  file: File,
  options: {
    enableOcr: boolean;
    docxEmbeddedImageOcr: boolean;
    enableLegacyDocConversion: boolean;
    enableVisualAnalysis?: false;
  },
): Promise<CandidateDocumentMultimodalImportResponse> {
  return jsonRequest<CandidateDocumentMultimodalImportResponse>(
    "/api/documents/multimodal-import",
    {
      method: "POST",
      headers: {
        "Content-Type": "application/octet-stream",
        "X-File-Name": encodeURIComponent(file.name),
        "X-Enable-OCR": String(options.enableOcr),
        "X-DOCX-Embedded-Image-OCR": String(options.docxEmbeddedImageOcr),
        "X-Enable-Legacy-DOC-Conversion": String(options.enableLegacyDocConversion),
        // External visual analysis is deliberately impossible at import time.
        "X-Enable-Visual-Analysis": "false",
      },
      body: file,
    },
  );
}

export async function loadCandidateDocumentMultimodalWorkspace(
  signal?: AbortSignal,
): Promise<CandidateDocumentMultimodalWorkspace> {
  return preferenceRequest<CandidateDocumentMultimodalWorkspace>(
    "/api/documents/multimodal-workspace",
    { signal, cache: "no-store" },
  );
}

export async function loadCandidateDocumentMultimodalReview(
  documentId: string,
  signal?: AbortSignal,
): Promise<CandidateDocumentMultimodalReviewWorkspace> {
  return preferenceRequest<CandidateDocumentMultimodalReviewWorkspace>(
    `/api/documents/${encodeURIComponent(documentId)}/multimodal-review`,
    { signal, cache: "no-store" },
  );
}

export async function reviewCandidateDocumentMultimodalItem(
  documentId: string,
  itemId: string,
  request: {
    itemType: "ocr_span" | "visual_inference";
    expectedFingerprint: string;
    expectedReviewFingerprint: string;
    decision: "accept_as_evidence_draft" | "reject";
    correctedText?: string;
  },
): Promise<{
  data: {
    itemId: string;
    decision: "accept_as_evidence_draft" | "reject";
    evidenceDraftId: string;
    candidateFactCreated: false;
    resumeEligible: false;
    recruiterChatEligible: false;
  };
  workspace: WorkspaceSnapshot;
  multimodalWorkspace: CandidateDocumentMultimodalWorkspace;
  reviewWorkspace: CandidateDocumentMultimodalReviewWorkspace;
}> {
  return jsonRequest(
    `/api/documents/${encodeURIComponent(documentId)}/multimodal-review/items/${encodeURIComponent(itemId)}`,
    { method: "POST", body: JSON.stringify(request) },
  );
}

export async function grantCandidateDocumentExternalVisualAuthorization(
  documentId: string,
  request: {
    expectedDocumentFingerprint: string;
    analyzer: string;
    purpose: string;
    expiresAt: string;
    confirmed: true;
  },
): Promise<{
  data: CandidateDocumentExternalVisualAuthorization;
  multimodalWorkspace: CandidateDocumentMultimodalWorkspace;
  reviewWorkspace: CandidateDocumentMultimodalReviewWorkspace;
}> {
  return jsonRequest(
    `/api/documents/${encodeURIComponent(documentId)}/external-visual-authorizations`,
    { method: "POST", body: JSON.stringify(request) },
  );
}

export async function revokeCandidateDocumentExternalVisualAuthorization(
  documentId: string,
  authorizationId: string,
): Promise<{
  data: CandidateDocumentExternalVisualAuthorization;
  multimodalWorkspace: CandidateDocumentMultimodalWorkspace;
  reviewWorkspace: CandidateDocumentMultimodalReviewWorkspace;
}> {
  return jsonRequest(
    `/api/documents/${encodeURIComponent(documentId)}/external-visual-authorizations/${encodeURIComponent(authorizationId)}/revoke`,
    { method: "POST", body: JSON.stringify({ confirmed: true }) },
  );
}

export async function runCandidateDocumentExternalVisualAnalysis(
  documentId: string,
  request: {
    expectedDocumentFingerprint: string;
    authorizationId: string;
    selections: Array<{
      pageIndex: number;
      imageIndex: number;
      boundingBox: CandidateDocumentMultimodalBoundingBox;
    }>;
  },
): Promise<{
  data: {
    selectedRegionCount: number;
    externalCallPerformed: true;
    candidateFactCreated: false;
    resumeEligible: false;
    recruiterChatEligible: false;
  };
  multimodalWorkspace: CandidateDocumentMultimodalWorkspace;
  reviewWorkspace: CandidateDocumentMultimodalReviewWorkspace;
}> {
  return jsonRequest(
    `/api/documents/${encodeURIComponent(documentId)}/external-visual-analysis`,
    { method: "POST", body: JSON.stringify(request) },
  );
}

export interface CandidateEvidenceDraftInput {
  expectedVersion: number;
  evidenceType: string;
  title: string;
  objective: string;
  responsibilities: string[];
  technicalStack: string[];
  challenges: string[];
  actions: string[];
  verifiableResults: string[];
  retrospective: string;
  sourceReferences: string[];
  claims: CandidateClaim[];
}

export async function saveCandidateEvidenceDraft(
  evidenceId: string,
  draft: CandidateEvidenceDraftInput,
): Promise<WorkspaceSnapshot> {
  return workspaceMutation(
    `/api/evidence/${encodeURIComponent(evidenceId)}/draft`,
    {
      method: "POST",
      body: JSON.stringify(draft),
    },
  );
}

export async function confirmCandidateEvidence(
  evidenceId: string,
  expectedVersion: number,
): Promise<WorkspaceSnapshot> {
  return workspaceMutation(
    `/api/evidence/${encodeURIComponent(evidenceId)}/confirm`,
    {
      method: "POST",
      body: JSON.stringify({ expectedVersion }),
    },
  );
}

export async function rejectCandidateEvidence(
  evidenceId: string,
  expectedVersion: number,
  reason: string,
): Promise<WorkspaceSnapshot> {
  return workspaceMutation(
    `/api/evidence/${encodeURIComponent(evidenceId)}/reject`,
    {
      method: "POST",
      body: JSON.stringify({ expectedVersion, reason }),
    },
  );
}

export async function activateLearningPlan(
  planId: string,
  expectedVersion: number,
): Promise<WorkspaceSnapshot> {
  return workspaceMutation(
    `/api/learning/plans/${encodeURIComponent(planId)}/activate`,
    {
      method: "POST",
      body: JSON.stringify({ expectedVersion }),
    },
  );
}

export async function completeLearningTask(
  taskId: string,
  expectedVersion: number,
): Promise<WorkspaceSnapshot> {
  return workspaceMutation(
    `/api/learning/tasks/${encodeURIComponent(taskId)}/complete`,
    {
      method: "POST",
      body: JSON.stringify({ expectedVersion }),
    },
  );
}

export async function completeLearningPlan(
  planId: string,
  expectedVersion: number,
): Promise<WorkspaceSnapshot> {
  return workspaceMutation(
    `/api/learning/plans/${encodeURIComponent(planId)}/complete`,
    {
      method: "POST",
      body: JSON.stringify({ expectedVersion }),
    },
  );
}

export async function updateReply(
  replyId: string,
  action: "draft" | "approve" | "supersede",
  replyText: string,
  binding?: {
    queueIntentId?: string;
    expectedContentFingerprint?: string;
  },
): Promise<void> {
  await jsonRequest(`/api/replies/${encodeURIComponent(replyId)}/${action}`, {
    method: "POST",
    body: JSON.stringify({ replyText, ...binding }),
  });
}

export async function approveCandidateApplicationWorkItem(
  workItemId: string,
): Promise<WorkspaceSnapshot> {
  const payload = await jsonRequest<{ workspace: WorkspaceSnapshot }>(
    `/api/candidate-automation/work-items/${encodeURIComponent(workItemId)}/approve`,
    {
      method: "POST",
      body: JSON.stringify({}),
    },
  );
  return payload.workspace;
}

export async function syncRequirements(): Promise<WorkspaceSnapshot> {
  const payload = await jsonRequest<{ workspace: WorkspaceSnapshot }>(
    "/api/requirements/sync",
    { method: "POST" },
  );
  return payload.workspace;
}

export const CANDIDATE_RESUME_RENDER_PLAN_CONTRACT_VERSION =
  "resume_render_plan_v1" as const;

export interface CandidateResumeTemplateDefinition {
  templateId: string;
  displayName: string;
  description: string;
  audience: string;
  atsLevel: "strict" | "compatible" | "human_reading";
  columnCount: 1 | 2;
  supportsPhoto: boolean;
  defaultDensity: "comfortable" | "compact";
  defaultFontSizePt: number;
  defaultThemeColor: string;
  allowedThemeColors: string[];
  page: {
    size: "A4";
    widthMm: 210;
    heightMm: 297;
    marginMm: [number, number, number, number];
  };
  sectionOrder: string[];
  designNotes: string[];
}

export interface CandidateResumeTemplateRegistryWorkspace {
  contractVersion: "resume_template_registry_v1";
  registryVersion: number;
  templates: CandidateResumeTemplateDefinition[];
  safety: {
    templateChangesFacts: false;
    webDocxPdfShareOneRenderPlan: true;
    atsTextMustRemainSelectable: true;
    externalWrite: false;
  };
}

export interface CandidateResumeContentBlock {
  blockId: string;
  sectionKind: string;
  title: string;
  text: string;
  factRefs: string[];
  factState: "canonical" | "presentation_reviewed" | "fact_review_required";
  visible: boolean;
}

export interface CandidateResumeContent {
  schemaVersion: number;
  templateId: string;
  targetJobTitle: string;
  targetCompany: string;
  blocks: CandidateResumeContentBlock[];
}

export interface CandidateResumeRevisionWorkspace {
  contractVersion: "candidate_resume_revision_workspace_v1";
  document: {
    resumeId: string;
    documentKey: string;
    profileId: string;
    documentKind: "master" | "job_variant";
    opportunityId: string;
    title: string;
    headRevisionId: string;
    createdAt: string;
    updatedAt: string;
  };
  revision: {
    revisionId: string;
    resumeId: string;
    parentRevisionId: string;
    version: number;
    content: CandidateResumeContent;
    contentHash: string;
    candidateFactsFingerprint: string;
    opportunitySourceFingerprint: string;
    analysisContextFingerprint: string;
    status: "draft" | "fact_review_required" | "approved" | "archived";
    createdBy: string;
    approvedBindings: {
      contentHash: string;
      candidateFactsFingerprint: string;
      opportunitySourceFingerprint: string;
      analysisContextFingerprint: string;
      approvedAt: string;
    };
    createdAt: string;
    updatedAt: string;
  };
  isHeadRevision: boolean;
  revisionCount: number;
  history: Array<{
    revisionId: string;
    parentRevisionId: string;
    version: number;
    status: string;
    createdBy: string;
    contentHash: string;
    candidateFactsFingerprint: string;
    opportunitySourceFingerprint: string;
    analysisContextFingerprint: string;
    approvedAt: string;
    createdAt: string;
    updatedAt: string;
  }>;
  previewOnly: boolean;
  formalExportAllowed: boolean;
  formalExportBlockedReason: string;
  externalWritePerformed: false;
}

export interface CandidateResumeRenderPlan {
  contractVersion: typeof CANDIDATE_RESUME_RENDER_PLAN_CONTRACT_VERSION;
  registryVersion: number;
  template: CandidateResumeTemplateDefinition;
  contentSchemaVersion: number;
  targetJobTitle: string;
  targetCompany: string;
  appearance: {
    fontSizePt: number;
    density: "comfortable" | "compact";
    themeColor: string;
    photoEnabled: boolean;
    sectionOrder: string[];
  };
  presentationMode: "ats" | "human_reading";
  styleTokens: {
    fontFamily: string[];
    bodyFontSizePt: number;
    bodyLineHeight: number;
    titleFontSizePt: number;
    sectionHeadingFontSizePt: number;
    paragraphSpaceAfterPt: number;
    sectionSpaceBeforePt: number;
    themeColor: string;
    headingKeepWithNext: true;
    paragraphWidowOrphanControl: true;
  };
  sections: Array<{
    sectionKind: string;
    label: string;
    blocks: CandidateResumeContentBlock[];
  }>;
  blocks: CandidateResumeContentBlock[];
  orderedBlockIds: string[];
  factRefs: string[];
  sourceContentHash: string;
  renderFingerprint: string;
  revisionId: string;
  resumeId: string;
  revisionStatus: string;
  persistedRenderFingerprint: string;
  appearanceChangedFromPersistedRevision: boolean;
  previewOnly: boolean;
  formalExportAllowed: boolean;
  formalExportBlockedReasons: string[];
  externalWritePerformed: false;
}

export interface CandidateResumeRenderSettings {
  templateId: string;
  fontSizePt: number;
  density: "comfortable" | "compact";
  themeColor: string;
  photoEnabled: boolean;
  hiddenSections: string[];
  sectionOrder: string[];
}

export type CandidateResumePresentationMode = "ats" | "human_reading";

export interface CandidateResumePresentationSettings {
  mode: CandidateResumePresentationMode;
  templateId: string;
  fontSizePt: number;
  density: "comfortable" | "compact";
  themeColor: string;
  photoEnabled: boolean;
}

export interface CandidateResumePresentation {
  presentationId: string;
  resumeRevisionId: string;
  resumeId: string;
  sourceContentHash: string;
  settings: CandidateResumePresentationSettings;
  status: "draft" | "approved";
  revision: number;
  renderFingerprint: string;
  createdBy: string;
  approvedRenderFingerprint: string;
  approvedBy: string;
  approvedAt: string;
  createdAt: string;
  updatedAt: string;
}

export interface CandidateResumePresentationWorkspace {
  contractVersion: "candidate_resume_presentation_web_v1";
  resumeRevisionId: string;
  resumeId: string;
  revisionStatus: CandidateResumeRevisionWorkspace["revision"]["status"];
  presentation: CandidateResumePresentation | null;
  renderPlan: Record<string, unknown> | null;
  formalExportAllowed: boolean;
  approvalConfirmation: string;
  formalExportConfirmation: string;
  approvalConsequence: {
    bindsExactRenderFingerprint: true;
    createsExternalApplicationOrMessage: false;
  };
  formalExportConsequence: {
    writesOnlyProjectLocalFiles: true;
    createsExternalApplicationOrMessage: false;
  };
  externalWritePerformed: false;
}

export interface CandidateResumeFormalExport {
  contractVersion: "candidate_resume_formal_export_web_v1";
  presentationId: string;
  presentationRevision: number;
  resumeRevisionId: string;
  renderFingerprint: string;
  orderedBlockIds: string[];
  factRefs: string[];
  files: Record<"docx" | "pdf", {
    artifactId: string;
    sha256: string;
    textSha256: string;
    bytes: number;
    pageCount: number;
    downloadUrl?: string;
  }>;
  contentAddressedStorage: true;
  externalWritePerformed: false;
}

export const RESUME_PRESENTATION_APPROVAL_CONFIRMATION =
  "确认批准当前简历版式" as const;
export const RESUME_FORMAL_EXPORT_CONFIRMATION =
  "确认生成正式简历文件" as const;

export interface CandidateResumeRevisionDiff {
  fromRevisionId: string;
  toRevisionId: string;
  addedBlockIds: string[];
  removedBlockIds: string[];
  changedBlocks: Array<{
    blockId: string;
    fields: string[];
    factBindingChanged: boolean;
    wordingChanged: boolean;
  }>;
  orderChanged: boolean;
  targetChanged: boolean;
  templateChanged: boolean;
  fromTemplateId: string;
  toTemplateId: string;
  externalWritePerformed: false;
}

export type CandidateResumeAiProposalStatus =
  | "pending"
  | "ready_to_apply"
  | "applied";

export interface CandidateResumeAiProposalBlock {
  proposalId: string;
  blockId: string;
  operation: "reorder" | "hide" | "rewrite" | "add";
  baseOrdinal: number;
  proposedOrdinal: number;
  beforeBlock: CandidateResumeContentBlock | null;
  proposedBlock: CandidateResumeContentBlock;
  reason: string;
  candidateFactRefs: string[];
  jobRequirementRefs: string[];
  companyEvidenceRefs: string[];
  decision: "pending" | "accepted" | "rejected";
  decisionRevision: number;
  decidedBy: string;
  decisionNote: string;
  decidedAt: string;
}

export interface CandidateResumeAiProposalWorkspace {
  contractVersion: "candidate_resume_ai_proposal_web_v1";
  availability: "available";
  proposal: {
    proposalId: string;
    baseRevisionId: string;
    resumeId: string;
    baseContentHash: string;
    baseCandidateFactsFingerprint: string;
    baseOpportunitySourceFingerprint: string;
    baseAnalysisContextFingerprint: string;
    provider: "deepseek" | "zhipu" | "codex";
    model: string;
    contextFingerprint: string;
    status: CandidateResumeAiProposalStatus;
    revision: number;
    appliedRevisionId: string;
    appliedContentHash: string;
    appliedBy: string;
    appliedAt: string;
    createdAt: string;
    updatedAt: string;
  };
  proposalId: string;
  baseRevisionId: string;
  baseContentHash: string;
  contextFingerprint: string;
  status: CandidateResumeAiProposalStatus;
  stale: boolean;
  blocks: CandidateResumeAiProposalBlock[];
  events: Array<{
    eventId: string;
    proposalId: string;
    eventSequence: number;
    blockId: string;
    action: string;
    actor: string;
    fromStatus: string;
    toStatus: string;
    fromRevision: number;
    toRevision: number;
    metadata: Record<string, unknown>;
    createdAt: string;
  }>;
  decisionCounts: {
    pending: number;
    accepted: number;
    rejected: number;
  };
  referenceCatalog: {
    candidateFacts: Array<{
      referenceId: string;
      title: string;
      statement: string;
      evidenceType: string;
    }>;
    jobRequirements: Array<{
      requirementId?: string;
      canonicalName?: string;
      requirementText?: string;
      category?: string;
      importance?: string;
      sourceKind?: string;
      confidence?: number;
      [key: string]: unknown;
    }>;
    companyEvidence: Array<{
      evidenceId?: string;
      title?: string;
      summary?: string;
      sourceType?: string;
      confidence?: number;
      [key: string]: unknown;
    }>;
  };
  actions: {
    canDecide: boolean;
    canPrepare: boolean;
    canApply: boolean;
    requiresExplicitUserConfirmation: true;
  };
  applyConsequence: {
    createsLocalRevision: true;
    createdBy: "user";
    revisionRemainsUnapproved: true;
    approvalRequiredAfterApply: true;
    externalApplicationOrMessage: false;
  };
  formalExportAllowed: false;
  externalWritePerformed: false;
}

export interface CandidateResumeAiPreparedApplication {
  proposalId: string;
  baseRevisionId: string;
  resumeId: string;
  baseContentHash: string;
  mergedContent: CandidateResumeContent;
  mergedContentHash: string;
  acceptedBlockIds: string[];
  rejectedBlockIds: string[];
}

export const RESUME_AI_APPLY_CONFIRMATION =
  "确认应用已接受的 AI 简历提案" as const;

export async function loadCandidateResumeTemplates(
  signal?: AbortSignal,
): Promise<CandidateResumeTemplateRegistryWorkspace> {
  return preferenceRequest(
    "/api/resume-templates",
    { signal, cache: "no-store" },
  );
}

export async function loadCandidateResumeRevision(
  revisionId: string,
  signal?: AbortSignal,
): Promise<CandidateResumeRevisionWorkspace> {
  return preferenceRequest(
    `/api/resumes/${encodeURIComponent(revisionId)}`,
    { signal, cache: "no-store" },
  );
}

export async function renderCandidateResumePlan(
  revisionId: string,
  settings: CandidateResumeRenderSettings,
): Promise<CandidateResumeRenderPlan> {
  return preferenceRequest(
    `/api/resumes/${encodeURIComponent(revisionId)}/render-plan`,
    { method: "POST", body: JSON.stringify(settings) },
  );
}

export async function loadCandidateResumePresentation(
  revisionId: string,
  mode: CandidateResumePresentationMode,
  signal?: AbortSignal,
): Promise<CandidateResumePresentationWorkspace> {
  return preferenceRequest(
    `/api/resumes/${encodeURIComponent(revisionId)}/presentation?mode=${encodeURIComponent(mode)}`,
    { signal, cache: "no-store" },
  );
}

export async function createCandidateResumePresentation(
  revisionId: string,
  settings: CandidateResumePresentationSettings,
): Promise<CandidateResumePresentationWorkspace> {
  return preferenceRequest(
    `/api/resumes/${encodeURIComponent(revisionId)}/presentation`,
    { method: "POST", body: JSON.stringify({ settings }) },
  );
}

export async function saveCandidateResumePresentation(
  presentationId: string,
  expectedRevision: number,
  settings: CandidateResumePresentationSettings,
): Promise<CandidateResumePresentationWorkspace> {
  return preferenceRequest(
    `/api/resume-presentations/${encodeURIComponent(presentationId)}/save`,
    {
      method: "POST",
      body: JSON.stringify({ expectedRevision, settings }),
    },
  );
}

export async function approveCandidateResumePresentation(
  presentationId: string,
  request: {
    expectedRevision: number;
    expectedRenderFingerprint: string;
    confirmation: typeof RESUME_PRESENTATION_APPROVAL_CONFIRMATION;
  },
): Promise<CandidateResumePresentationWorkspace> {
  return preferenceRequest(
    `/api/resume-presentations/${encodeURIComponent(presentationId)}/approve`,
    { method: "POST", body: JSON.stringify(request) },
  );
}

export async function exportCandidateResumePresentation(
  presentationId: string,
  request: {
    expectedRevision: number;
    expectedRenderFingerprint: string;
    formats: Array<"docx" | "pdf">;
    confirmation: typeof RESUME_FORMAL_EXPORT_CONFIRMATION;
  },
): Promise<CandidateResumeFormalExport> {
  return preferenceRequest(
    `/api/resume-presentations/${encodeURIComponent(presentationId)}/export`,
    { method: "POST", body: JSON.stringify(request) },
  );
}

export async function diffCandidateResumeRevision(
  revisionId: string,
  fromRevisionId: string,
): Promise<CandidateResumeRevisionDiff> {
  return preferenceRequest(
    `/api/resumes/${encodeURIComponent(revisionId)}/diff`,
    { method: "POST", body: JSON.stringify({ fromRevisionId }) },
  );
}

export async function saveCandidateResumeRevision(
  revisionId: string,
  request: {
    expectedHeadRevisionId: string;
    expectedContentHash: string;
    expectedCandidateFactsFingerprint: string;
    content: CandidateResumeContent;
    confirmFactPreserving: boolean;
  },
): Promise<CandidateResumeRevisionWorkspace> {
  return preferenceRequest(
    `/api/resumes/${encodeURIComponent(revisionId)}/save`,
    { method: "POST", body: JSON.stringify(request) },
  );
}

export async function approveCandidateResumeRevision(
  revisionId: string,
  request: {
    expectedHeadRevisionId: string;
    expectedContentHash: string;
    expectedCandidateFactsFingerprint: string;
    confirmation: string;
  },
): Promise<CandidateResumeRevisionWorkspace> {
  return preferenceRequest(
    `/api/resumes/${encodeURIComponent(revisionId)}/approve`,
    { method: "POST", body: JSON.stringify(request) },
  );
}

export async function generateCandidateResumeAiProposal(
  revisionId: string,
  request: {
    expectedHeadRevisionId: string;
    expectedContentHash: string;
    expectedCandidateFactsFingerprint: string;
    focus: string;
  },
): Promise<CandidateResumeAiProposalWorkspace> {
  return preferenceRequest(
    `/api/resumes/${encodeURIComponent(revisionId)}/ai-proposals/generate`,
    { method: "POST", body: JSON.stringify(request) },
  );
}

export async function loadCandidateResumeAiProposal(
  proposalId: string,
  signal?: AbortSignal,
): Promise<CandidateResumeAiProposalWorkspace> {
  return preferenceRequest(
    `/api/resume-ai-proposals/${encodeURIComponent(proposalId)}`,
    { signal, cache: "no-store" },
  );
}

export async function decideCandidateResumeAiProposalBlock(
  proposalId: string,
  blockId: string,
  request: {
    decision: "accepted" | "rejected";
    expectedProposalRevision: number;
    expectedBlockRevision: number;
    note: string;
  },
): Promise<CandidateResumeAiProposalWorkspace> {
  return preferenceRequest(
    `/api/resume-ai-proposals/${encodeURIComponent(proposalId)}/blocks/${encodeURIComponent(blockId)}/decision`,
    { method: "POST", body: JSON.stringify(request) },
  );
}

export async function prepareCandidateResumeAiProposal(
  proposalId: string,
  expectedProposalRevision: number,
): Promise<{
  workspace: CandidateResumeAiProposalWorkspace;
  preparedApplication: CandidateResumeAiPreparedApplication;
  formalExportAllowed: false;
  externalWritePerformed: false;
}> {
  return preferenceRequest(
    `/api/resume-ai-proposals/${encodeURIComponent(proposalId)}/prepare`,
    {
      method: "POST",
      body: JSON.stringify({ expectedProposalRevision }),
    },
  );
}

export async function applyCandidateResumeAiProposal(
  proposalId: string,
  request: {
    expectedProposalRevision: number;
    confirmation: typeof RESUME_AI_APPLY_CONFIRMATION;
  },
): Promise<{
  workspace: CandidateResumeAiProposalWorkspace;
  applied: {
    proposal: CandidateResumeAiProposalWorkspace["proposal"];
    revisionId: string;
    resumeId: string;
    contentHash: string;
    status: string;
    createdBy: "user";
    recoveredAfterInterruption: boolean;
    externalWritePerformed: false;
  };
  revisionWorkspace: CandidateResumeRevisionWorkspace;
  formalExportAllowed: false;
  externalWritePerformed: false;
}> {
  return preferenceRequest(
    `/api/resume-ai-proposals/${encodeURIComponent(proposalId)}/apply`,
    { method: "POST", body: JSON.stringify(request) },
  );
}

export async function createResumeMaster(): Promise<WorkspaceSnapshot> {
  const payload = await jsonRequest<{ workspace: WorkspaceSnapshot }>(
    "/api/resumes/master",
    { method: "POST" },
  );
  return payload.workspace;
}

export async function createResumeVariant(
  opportunityId: string,
): Promise<WorkspaceSnapshot> {
  const payload = await jsonRequest<{ workspace: WorkspaceSnapshot }>(
    "/api/resumes/variant",
    {
      method: "POST",
      body: JSON.stringify({ opportunityId }),
    },
  );
  return payload.workspace;
}

export async function createApplicationDraft(
  opportunityId: string,
  resumeRevisionId = "",
): Promise<WorkspaceSnapshot> {
  return workspaceMutation(
    `/api/applications/${encodeURIComponent(opportunityId)}/draft`,
    {
      method: "POST",
      body: JSON.stringify({ resumeRevisionId }),
    },
  );
}

export async function auditResume(
  revisionId: string,
): Promise<{
  score: number;
  blocking: boolean;
  issues: Array<Record<string, unknown>>;
  supportedAndShown: string[];
  supportedNotShown: string[];
  unsupportedRequirements: string[];
}> {
  const payload = await jsonRequest<{
    report: {
      score: number;
      blocking: boolean;
      issues: Array<Record<string, unknown>>;
      supportedAndShown: string[];
      supportedNotShown: string[];
      unsupportedRequirements: string[];
    };
  }>(`/api/resumes/${encodeURIComponent(revisionId)}/audit`, {
    method: "POST",
  });
  return payload.report;
}

export async function exportResume(
  revisionId: string,
): Promise<Record<string, unknown>> {
  const payload = await jsonRequest<{ result: Record<string, unknown> }>(
    `/api/resumes/${encodeURIComponent(revisionId)}/export`,
    { method: "POST" },
  );
  return payload.result;
}

export async function setPlatformEnabled(
  name: string,
  enabled: boolean,
): Promise<WorkspaceSnapshot> {
  const payload = await jsonRequest<{ workspace: WorkspaceSnapshot }>(
    `/api/platforms/${encodeURIComponent(name)}/enabled`,
    {
      method: "POST",
      body: JSON.stringify({ enabled }),
    },
  );
  return payload.workspace;
}

export async function importPlatformPlugin(
  file: File,
): Promise<WorkspaceSnapshot> {
  const payload = await jsonRequest<{ workspace: WorkspaceSnapshot }>(
    "/api/platforms/import",
    {
      method: "POST",
      body: JSON.stringify({
        filename: file.name,
        content: await file.text(),
      }),
    },
  );
  return payload.workspace;
}

export const INTERVIEW_EVENT_CONFIRMATION =
  "confirm_local_interview_event_without_hr_message" as const;
export const PREPARATION_BUDGET_CONFIRMATION =
  "confirm_save_candidate_preparation_budget" as const;
export const USER_MASTERY_CONFIRMATION =
  "confirm_complete_learning_task_with_user_evidence" as const;
export const ASSESSMENT_MASTERY_CONFIRMATION =
  "confirm_complete_learning_task_from_interview_assessment" as const;

export type CandidatePreparationTaskType =
  | "knowledge_card"
  | "concept_explanation"
  | "quick_notes"
  | "project_recall"
  | "company_scenario"
  | "coding_practice"
  | "mock_qa"
  | "error_review"
  | "spaced_review";

export interface CandidateInterviewPlanningSafety {
  candidateOnly: true;
  primaryCandidateOnly: true;
  externalWritePerformed: false;
  hrMessageSent: false;
  hrCommitmentPerformed: false;
  scheduleConfirmationRequiresUser: true;
  learningCompletionRequiresUserPracticeOrAssessmentEvidence: true;
  aiCanMarkMastery: false;
}

export interface CandidateInterviewEvent {
  eventId: string;
  opportunityId: string;
  companyName: string;
  jobTitle: string;
  roundName: string;
  eventType: "interview" | "written_test";
  attendanceMode: "online" | "offline" | "hybrid";
  locationAddress: string;
  meetingUrl: string;
  startsAt: string;
  endsAt: string;
  timezone: string;
  responseDeadlineAt: string;
  travelBufferBeforeMinutes: number;
  travelBufferAfterMinutes: number;
  confirmationStatus: string;
  proposedBy: "hr" | "user";
  sourceConversationId: string;
  sourceMessageFingerprint: string;
  revision: number;
  externalCommitment: false;
}

export interface CandidateInterviewConflictAlternative {
  action: "request_reschedule" | "ask_user_to_choose";
  targetEventId: string;
  explanation: string;
  requiresUserConfirmation: true;
  externalCommitment: false;
}

export interface CandidateInterviewConflict {
  conflictId: string;
  firstEventId: string;
  secondEventId: string;
  overlapStartAt: string;
  overlapEndAt: string;
  includesTravelBuffer: boolean;
  alternatives: CandidateInterviewConflictAlternative[];
  externalCommitment: false;
}

export interface CandidatePreparationWindow {
  windowId: string;
  windowKind: "available" | "unavailable" | "rest";
  startsAt: string;
  endsAt: string;
  timezone: string;
  note: string;
}

export interface CandidatePreparationBudget {
  budgetId: string;
  profileId: "primary";
  periodStart: string;
  periodEnd: string;
  timezone: string;
  totalMinutes: number;
  dailyMaxMinutes: number;
  minimumBreakMinutes: number;
  supersedesBudgetId: string;
  revision: number;
  createdBy: "user";
  createdAt: string;
  windows: CandidatePreparationWindow[];
}

export interface CandidateScheduledLearningTask {
  taskId: string;
  scheduleRunId: string;
  canonicalSkillKey: string;
  taskType: CandidatePreparationTaskType;
  taskScope: "shared_skill" | "company_specific" | "job_specific";
  title: string;
  whyLearn: string;
  opportunityIds: string[];
  companyNames: string[];
  requirementRefs: string[];
  possibleQuestions: string[];
  sourceRefs: string[];
  masteryEvidenceRefs: string[];
  prerequisiteTaskIds: string[];
  estimatedMinutes: number;
  dueAt: string;
  scheduledStartAt: string;
  scheduledEndAt: string;
  status: "scheduled" | "unscheduled" | "completed" | "cancelled";
  unscheduledReason: string;
  roleValueScore: number;
  passProbabilityScore: number;
  skillReuseCount: number;
  priorityExplanation: string;
  reusedFromTaskId: string;
  revision: number;
  completedBy: string;
  completionRequiresEvidence: true;
  aiCanMarkComplete: false;
}

export interface CandidateLearningScheduleRun {
  runId: string;
  budgetId: string;
  supersedesRunId: string;
  policyVersion: string;
  totalBudgetMinutes: number;
  scheduledMinutes: number;
  unscheduledTaskCount: number;
  createdBy: string;
  createdAt: string;
}

export interface CandidateInterviewLabQuestion {
  questionId: string;
  ordinal: number;
  questionType: string;
  questionText: string;
  difficulty: string;
  competencyTags: string[];
  requirementRefs: string[];
  candidateClaimRefs: string[];
  researchEvidenceRefs: string[];
  expectedMinutes: number;
}

export interface CandidateInterviewLabTurn {
  turnId: string;
  questionId: string;
  speaker: "user_candidate" | "ai_candidate" | "interviewer";
  content: string;
  createdAt: string;
}

export interface CandidateInterviewLabEvaluation {
  evaluationId: string;
  questionId: string;
  answerTurnId: string;
  dimensionScores: Record<string, number>;
  totalScore: number;
  strengths: string[];
  weaknesses: string[];
  missingPoints: string[];
  evidenceFindings: Array<Record<string, unknown>>;
  pendingConfirmationClaims: string[];
  improvedAnswer: string;
  coachingActions: string[];
  followUpQuestion: string;
}

export interface CandidateInterviewLabReport {
  reportId: string;
  averageScore: number;
  dimensionAverages: Record<string, number>;
  summary: string;
  strongestDimensions: string[];
  weakestDimensions: string[];
  recurringIssues: string[];
  preparationPlan: string[];
  readiness: string;
}

export interface CandidateInterviewLabDetail {
  session: {
    sessionId: string;
    opportunityId: string;
    mode: "user_practice";
    roundType: string;
    difficulty: string;
    questionCount: number;
    status: string;
    currentOrdinal: number;
    revision: number;
  };
  freshness: { current: boolean; state: string; changedBindings: string[] };
  questions: CandidateInterviewLabQuestion[];
  turns: CandidateInterviewLabTurn[];
  evaluations: CandidateInterviewLabEvaluation[];
  report: CandidateInterviewLabReport | null;
  requirementCoverage: Record<string, unknown>;
  safety: {
    candidateFactsRemainReadOnly: true;
    aiDemonstrationCountsAsCandidatePerformance: false;
    externalWritePerformed: false;
    hrCommitmentPerformed: false;
  };
}

export interface CandidateInterviewPlanningWorkspace {
  contractVersion: "candidate_interview_planning_web_v1";
  profileId: "primary";
  available: boolean;
  unavailableReason: string;
  events: CandidateInterviewEvent[];
  conflicts: CandidateInterviewConflict[];
  opportunities: Array<{
    opportunityId: string;
    companyName: string;
    jobTitle: string;
    requirements: Array<{
      requirementId: string;
      canonicalName: string;
      requirementText: string;
      importance: string;
    }>;
  }>;
  budget: CandidatePreparationBudget | null;
  schedule: {
    run: CandidateLearningScheduleRun;
    tasks: CandidateScheduledLearningTask[];
  } | null;
  taskTypes: CandidatePreparationTaskType[];
  interviewLab: {
    reasonerAvailable: boolean;
    sessions: Array<{
      sessionId: string;
      opportunityId: string;
      status: string;
      roundType: string;
      difficulty: string;
      revision: number;
    }>;
  };
  safety: CandidateInterviewPlanningSafety;
}

export interface CandidatePreparationTaskRequest {
  opportunityId: string;
  canonicalSkillKey: string;
  taskType: CandidatePreparationTaskType;
  taskScope: "shared_skill" | "company_specific" | "job_specific";
  title: string;
  whyLearn: string;
  requirementRefs: string[];
  possibleQuestions: string[];
  sourceRefs: string[];
  prerequisiteSkillKeys: string[];
  estimatedMinutes: number;
  dueAt: string;
  roleValueScore: number;
  passProbabilityScore: number;
}

interface CandidateInterviewLabResponse {
  contractVersion: "candidate_interview_planning_web_v1";
  interviewSession: CandidateInterviewLabDetail;
  safety: CandidateInterviewPlanningSafety;
  retryOfSessionId?: string;
  turn?: CandidateInterviewLabTurn;
  evaluation?: CandidateInterviewLabEvaluation;
}

export function loadCandidateInterviewPlanningWorkspace(
  signal?: AbortSignal,
): Promise<CandidateInterviewPlanningWorkspace> {
  return preferenceRequest("/api/interview-planning/workspace", {
    signal,
    cache: "no-store",
  });
}

export function createCandidateInterviewEvent(request: {
  opportunityId: string;
  roundName: string;
  eventType: "interview" | "written_test";
  attendanceMode: "online" | "offline" | "hybrid";
  locationAddress: string;
  meetingUrl: string;
  startsAt: string;
  endsAt: string;
  timezone: string;
  responseDeadlineAt: string;
  travelBufferBeforeMinutes: number;
  travelBufferAfterMinutes: number;
  sourceConversationId: string;
  sourceMessageFingerprint: string;
  proposedBy: "hr" | "user";
}): Promise<CandidateInterviewPlanningWorkspace> {
  return preferenceRequest("/api/interview-planning/events", {
    method: "POST",
    body: JSON.stringify(request),
  });
}

export function confirmCandidateInterviewEvent(
  eventId: string,
  expectedRevision: number,
): Promise<CandidateInterviewPlanningWorkspace> {
  return preferenceRequest(
    `/api/interview-planning/events/${encodeURIComponent(eventId)}/confirm`,
    {
      method: "POST",
      body: JSON.stringify({
        expectedRevision,
        confirmation: INTERVIEW_EVENT_CONFIRMATION,
      }),
    },
  );
}

export function saveCandidatePreparationBudget(request: {
  expectedCurrentBudgetId: string;
  periodStart: string;
  periodEnd: string;
  timezone: string;
  totalMinutes: number;
  dailyMaxMinutes: number;
  minimumBreakMinutes: number;
  windows: Array<{
    windowKind: "available" | "unavailable" | "rest";
    startsAt: string;
    endsAt: string;
    note: string;
  }>;
}): Promise<CandidateInterviewPlanningWorkspace> {
  return preferenceRequest("/api/interview-planning/budgets", {
    method: "POST",
    body: JSON.stringify({
      ...request,
      confirmation: PREPARATION_BUDGET_CONFIRMATION,
    }),
  });
}

export function recommendCandidatePreparationBudget(request: {
  availableDayCount: number;
  requests: CandidatePreparationTaskRequest[];
}): Promise<{
  contractVersion: "candidate_interview_planning_web_v1";
  recommendation: {
    recommendedTotalMinutes: number;
    recommendedDailyMaxMinutes: number;
    rationale: string;
    advisoryOnly: true;
    userCanEdit: true;
  };
  safety: CandidateInterviewPlanningSafety;
}> {
  return preferenceRequest("/api/interview-planning/budget-recommendations", {
    method: "POST",
    body: JSON.stringify(request),
  });
}

export function generateCandidatePreparationSchedule(request: {
  budgetId: string;
  expectedLatestRunId: string;
  requests: CandidatePreparationTaskRequest[];
}): Promise<CandidateInterviewPlanningWorkspace> {
  return preferenceRequest("/api/interview-planning/schedules", {
    method: "POST",
    body: JSON.stringify(request),
  });
}

export function completeCandidatePreparationTask(
  taskId: string,
  request: {
    expectedRevision: number;
    sourceRef: string;
    summary: string;
    score: number | null;
  },
): Promise<CandidateInterviewPlanningWorkspace> {
  return preferenceRequest(
    `/api/interview-planning/tasks/${encodeURIComponent(taskId)}/complete`,
    {
      method: "POST",
      body: JSON.stringify({ ...request, confirmation: USER_MASTERY_CONFIRMATION }),
    },
  );
}

export function completeCandidatePreparationTaskFromInterview(
  taskId: string,
  request: { expectedRevision: number; evaluationId: string },
): Promise<CandidateInterviewPlanningWorkspace> {
  return preferenceRequest(
    `/api/interview-planning/tasks/${encodeURIComponent(taskId)}/complete-from-interview`,
    {
      method: "POST",
      body: JSON.stringify({
        ...request,
        confirmation: ASSESSMENT_MASTERY_CONFIRMATION,
      }),
    },
  );
}

export function loadCandidateInterviewLabSession(
  sessionId: string,
  signal?: AbortSignal,
): Promise<CandidateInterviewLabResponse> {
  return preferenceRequest(
    `/api/interview-planning/interview-lab/sessions/${encodeURIComponent(sessionId)}`,
    { signal, cache: "no-store" },
  );
}

export function createCandidateInterviewLabSession(request: {
  opportunityId: string;
  roundType: string;
  difficulty: string;
  questionCount: number;
}): Promise<CandidateInterviewLabResponse> {
  return preferenceRequest("/api/interview-planning/interview-lab/sessions", {
    method: "POST",
    body: JSON.stringify(request),
  });
}

function mutateCandidateInterviewLabSession(
  sessionId: string,
  action: "questions" | "answers" | "evaluations" | "complete" | "retry",
  request: Record<string, unknown>,
): Promise<CandidateInterviewLabResponse> {
  return preferenceRequest(
    `/api/interview-planning/interview-lab/sessions/${encodeURIComponent(sessionId)}/${action}`,
    { method: "POST", body: JSON.stringify(request) },
  );
}

export function generateCandidateInterviewLabQuestions(
  sessionId: string,
  expectedRevision: number,
): Promise<CandidateInterviewLabResponse> {
  return mutateCandidateInterviewLabSession(sessionId, "questions", { expectedRevision });
}

export function submitCandidateInterviewLabAnswer(
  sessionId: string,
  request: { expectedRevision: number; questionId: string; answerText: string },
): Promise<CandidateInterviewLabResponse> {
  return mutateCandidateInterviewLabSession(sessionId, "answers", request);
}

export function evaluateCandidateInterviewLabAnswer(
  sessionId: string,
  request: { expectedRevision: number; answerTurnId: string },
): Promise<CandidateInterviewLabResponse> {
  return mutateCandidateInterviewLabSession(sessionId, "evaluations", request);
}

export function completeCandidateInterviewLabSession(
  sessionId: string,
  expectedRevision: number,
): Promise<CandidateInterviewLabResponse> {
  return mutateCandidateInterviewLabSession(sessionId, "complete", { expectedRevision });
}

export function retryCandidateInterviewLabSession(
  sessionId: string,
  expectedRevision: number,
): Promise<CandidateInterviewLabResponse> {
  return mutateCandidateInterviewLabSession(sessionId, "retry", { expectedRevision });
}
