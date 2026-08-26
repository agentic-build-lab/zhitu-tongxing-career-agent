export type PageId =
  | "dashboard"
  | "opportunities"
  | "pipeline"
  | "strategy"
  | "evidence"
  | "requirements"
  | "resumes"
  | "communications"
  | "interview"
  | "platforms";

export interface Metric {
  key: string;
  label: string;
  value: number;
  detail: string;
  tone: string;
}

export interface RequirementItem {
  skill: string;
  learnability: string;
  priorityScore: number;
  jobCount: number;
  companyCount: number;
  jobFrequencyScore: number;
  companyFrequencyScore: number;
  importanceScore?: number;
  averageJobScore?: number;
  opportunityIds?: string[];
  companies: string[];
  learningFocus: string;
  evidence: string[];
  likelyInterviewQuestions: string[];
}

export interface RequirementMarketItem {
  skillId: string;
  skill: string;
  options: string[];
  jobCount: number;
  companyCount: number;
  jdJobCount: number;
  hrJobCount: number;
  jobFrequencyScore: number;
  companyFrequencyScore: number;
  requiredJobCount: number;
  preferredJobCount: number;
  averageImportanceScore: number;
  interviewLikelihoodScore: number;
  marketImportanceScore: number;
  personalLearningPriorityScore: number;
  candidateCoverageState: "covered" | "declared" | "gap";
  evidenceState: string;
  evidenceMaturityScore: number;
  evidenceLabel: string;
  confirmedClaimCount: number;
  learnability: string;
  learningFocus: string;
  companies: string[];
  opportunityIds: string[];
  requirementEvidence: string[];
}

export interface ResponsibilityThemeItem {
  theme: string;
  themeCode?: string;
  jobCount?: number;
  companyCount: number;
  jdJobCount?: number;
  hrJobCount?: number;
  jobFrequencyScore?: number;
  companyFrequencyScore?: number;
  averageImportanceScore?: number;
  marketImportanceScore?: number;
  companies: string[];
  opportunityIds?: string[];
  evidence?: string[];
}

export interface HardConstraintItem {
  company: string;
  jobTitle: string;
  requirement: string;
  category?: "education" | "experience" | "work_condition" | string;
  opportunityId?: string;
}

export interface OpportunityScoreComponent {
  label: string;
  score: number;
  weight: number;
  minimum: number;
  critical: number;
  status: "pass" | "review" | "excluded" | "unknown";
  factors: string[];
}

export type RecruiterActivityBucket =
  | "today"
  | "within_3_days"
  | "within_7_days"
  | "within_30_days"
  | "older"
  | "unknown";

export type RecruiterReplyState =
  | "replied"
  | "awaiting_reply"
  | "hr_contacted_first"
  | "not_contacted"
  | "unknown";

export interface RecruiterActivity {
  activityBucket: RecruiterActivityBucket;
  activityLabel: string;
  rawActivityText: string;
  activityObservedAt: string;
  activitySource: string;
  replyState: RecruiterReplyState;
  replyObserved: boolean;
  lastRecruiterReplyAt: string;
  replyCount: number;
  signalUpdatedAt: string;
  freshness: "fresh" | "stale" | "unknown";
  nextRefreshAt: string;
  score: number;
  priorityContribution: number;
  reason: string;
}

export interface Opportunity {
  id: string;
  company: string;
  title: string;
  city: string;
  salary: string;
  platform: string;
  recruiter: string;
  recruiterActivity?: RecruiterActivity;
  status: string;
  score: number | null;
  scoreState?: string;
  assessment?: {
    effectiveScore: number;
    weightedScore: number;
    recommendation: string;
    explanation: string;
    scorecard: Record<string, OpportunityScoreComponent>;
    gateState: "pass" | "review" | "needs_research" | "excluded" | "legacy";
    gatePenalty: number;
    gateFailures: string[];
    exclusionReasons: string[];
    blockingGaps: string[];
    applicationLane: "primary" | "stretch" | "hold" | "excluded" | "legacy";
    applicationLaneReasons: string[];
    evidenceCompensationActions: string[];
  } | null;
  priority: number;
  nextAction: string;
  active: boolean;
  hasJd: boolean;
  salaryPreference: {
    score: number;
    state: string;
    label: string;
    salary_low_k?: number | null;
    salary_high_k?: number | null;
    salary_months_low?: number | null;
    salary_months_high?: number | null;
    annual_cash_low_wan?: number | null;
    annual_cash_high_wan?: number | null;
    annualization_basis?: string;
  };
  workScenarioPreference: {
    score: number;
    state: string;
    label: string;
    matched_scenarios?: string[];
    highlights?: string[];
  };
}

export interface Conversation {
  conversation_id: string;
  platform_id: string;
  recruiter_name: string;
  company_name: string;
  job_title: string;
  opportunity_id: string;
  unread_count: number;
  message_count: number;
  pending_reply_count: number;
  last_message_at: string;
}

export interface Reply {
  reply_id: string;
  conversation_id: string;
  opportunity_id: string;
  reply_text: string;
  trigger_message_text: string;
  status: string;
  risk_level: string;
  reason: string;
  communication_queue_intent_id?: string;
  communication_draft_id?: string;
  communication_version_id?: string;
  approved_content_fingerprint?: string;
  updated_at: string;
}

export interface CandidateDocument {
  document_id: string;
  document_kind: string;
  owner_type: string;
  owner_id: string;
  display_name: string;
  file_suffix: string;
  file_sha256?: string;
  text_sha256?: string;
  byte_size: number;
  extracted_characters: number;
  segment_count: number;
  extraction_method: string;
  extractor_version: string;
  extraction_status: string;
  warnings: string[];
  codex_access_granted: boolean;
  content_fingerprint?: string;
  created_at: string;
  updated_at: string;
}

export interface CandidateEvidenceRecord {
  evidence_id: string;
  profile_id: string;
  evidence_type: string;
  title: string;
  objective: string;
  responsibilities: string[];
  technical_stack: string[];
  challenges: string[];
  actions: string[];
  verifiable_results: string[];
  retrospective: string;
  source_references: string[];
  source_kind: string;
  status: string;
  supersedes_evidence_id: string;
  rejection_reason: string;
  version: number;
  created_at: string;
  updated_at: string;
  confirmed_at: string;
  rejected_at: string;
}

export interface CandidateClaim {
  claim_id: string;
  evidence_id: string;
  claim_type: string;
  statement: string;
  canonical_name: string;
  skills: string[];
  tags: string[];
  metrics: string[];
  source_reference: string;
  use_scopes: string[];
  status: string;
  rejection_reason: string;
  version: number;
  created_at: string;
  updated_at: string;
  confirmed_at: string;
  rejected_at: string;
}

export interface CandidateEvidenceBundle {
  record: CandidateEvidenceRecord;
  claims: CandidateClaim[];
}

export interface LearningGap {
  gap_id: string;
  plan_id: string;
  canonical_name: string;
  gap_type: string;
  coverage_state: string;
  priority_score: number;
  learnability: string;
  confidence: number;
  requirement_refs: string[];
  evaluation_refs: string[];
  candidate_claim_refs: string[];
  rationale_codes: string[];
}

export interface LearningTask {
  task_id: string;
  plan_id: string;
  gap_id: string;
  task_type: string;
  status: string;
  title: string;
  objective: string;
  steps: string[];
  success_criteria: string[];
  estimated_minutes: number;
  revision: number;
  created_by: string;
}

export interface LearningPlanSnapshot {
  plan: {
    plan_id: string;
    profile_id: string;
    opportunity_id: string;
    status: string;
    policy_version: string;
    weekly_minutes: number;
    duration_days: number;
    revision: number;
    created_by: string;
    updated_at: string;
  };
  freshness: {
    state: "current" | "stale";
    current: boolean;
    storedFingerprint: string;
    currentFingerprint: string;
  };
  gaps: LearningGap[];
  tasks: LearningTask[];
  attempts: Array<Record<string, unknown>>;
  liveExternalWritesEnabled: boolean;
}

export type InterviewEvidenceReadinessState =
  | "interview_ready"
  | "review_required"
  | "scope_not_authorized";

export interface InterviewEvidencePositioningItem {
  evidenceId: string;
  title: string;
  evidenceType: string;
  recordVersion: number;
  candidateEvidenceStatus: string;
  readinessState: InterviewEvidenceReadinessState;
  readinessLabel: string;
  maturityCode: string;
  maturityLabel: string;
  relevanceScore: number;
  recommendedUse: "main" | "support" | "optional";
  primaryFocus: string;
  primaryFocusLabel: string;
  roleAngle: string;
  matchedTerms: string[];
  requirementRefs: string[];
  sourceGroundedPoints: string[];
  supportedInterviewClaims: Array<{
    claimId: string;
    statement: string;
  }>;
  pendingContributions: string[];
  relearnChecklist: string[];
  deepDiveQuestions: string[];
  answerOutline: string[];
  boundaries: string[];
  interviewScopedDraftClaimCount: number;
  confirmedInterviewClaimCount: number;
}

export interface InterviewEvidencePack {
  schemaVersion: string;
  packId: string;
  fingerprint: string;
  opportunityId: string;
  companyName: string;
  jobTitle: string;
  focusAreas: Array<{
    code: string;
    label: string;
    score: number;
  }>;
  requirementSummary: string[];
  readiness: {
    interviewReady: number;
    reviewRequired: number;
    scopeNotAuthorized: number;
    totalPositioned: number;
    summary: string;
  };
  evidenceItems: InterviewEvidencePositioningItem[];
  truthPolicy: string;
  nextActions: string[];
  liveExternalWritesEnabled: false;
}

export interface ApplicationDraft {
  draft_id: string;
  opportunity_id: string;
  resume_markdown: string;
  message_draft: string;
  status: "draft" | "approved" | "cancelled";
  approval_note: string;
  resume_revision_id: string;
  version: number;
  created_at: string;
  updated_at: string;
  contentCurrent: boolean;
  sourceCurrent: boolean;
  profileCurrent: boolean;
  analysisContextCurrent: boolean;
  resumeRevisionCurrent: boolean;
  approvalCurrent: boolean;
  liveExecutionEnabled: false;
  nextStep: string;
}

export interface WorkspaceSnapshot {
  workspaceId: string;
  workspaceName: string;
  workspaceMode: string;
  profile: {
    profileFingerprint: string;
    preferenceFingerprint: string;
    preferenceVersion: number;
    factFingerprint: string;
    displayName: string;
    targetRoles: string[];
    skills: string[];
    education: string;
    currentCity: string;
    preferredCities: string[];
    preferredIndustries: string[];
    preferredWorkScenarios: string[];
    excludedIndustries: string[];
    preferredCompanyStages?: string[];
    preferredEmploymentTypes?: string[];
    preferredWorkModes?: string[];
    acceptableWorkSchedules?: string[];
    salaryFloorK: number;
    salaryCeilingK: number;
    salaryTargetMinK: number;
    salaryTargetMaxK: number;
    careerGoal: string;
    personalConstraints?: string;
  };
  dashboard: {
    candidate_name: string;
    target_roles: string[];
    metrics: Metric[];
    actions: Array<{ title: string; detail: string; target: string; tone: string }>;
    workspace_health: number;
    health_detail: string;
    automation_state: string;
    automation_detail: string;
    research_coverage: number;
    current_assessment_count: number;
    resume_document_count: number;
    approved_resume_count: number;
  };
  opportunities: Opportunity[];
  requirements: {
    analyzedFullTimeJobs: number;
    jobsWithStructuredRequirements: number;
    hrMessageCount: number;
    excludedStaleOrClosedJobs: number;
    dataWarning: string;
    statisticsMeta?: {
      schemaVersion: string;
      formulaVersion: string;
      eligibleJobCount: number;
      structuredJobCount: number;
      companyCount: number;
      coveragePercent: number;
      marketImportanceFormula: string;
      learningPriorityFormula: string;
      evidenceScale: string;
      responsibilityThemeVersion?: string;
      responsibilityJobCount?: number;
      responsibilityCoveragePercent?: number;
      unclassifiedResponsibilityCount?: number;
      fingerprint: string;
    };
    skillStatistics?: RequirementMarketItem[];
    recommendedNow: RequirementItem[];
    mediumTerm: RequirementItem[];
    longTerm: RequirementItem[];
    hardConstraints: HardConstraintItem[];
    responsibilityStatistics?: ResponsibilityThemeItem[];
    commonResponsibilities?: ResponsibilityThemeItem[];
  };
  resumes: Array<{
    document: Record<string, unknown>;
    headRevision: Record<string, unknown> | null;
    revisionCount: number;
    revisions: Array<Record<string, unknown>>;
  }>;
  conversations: Conversation[];
  messagesByConversation: Record<string, Array<Record<string, unknown>>>;
  replies: Reply[];
  candidateDocuments: CandidateDocument[];
  candidateEvidence: CandidateEvidenceBundle[];
  learningPlans: LearningPlanSnapshot[];
  interviewEvidencePacks: InterviewEvidencePack[];
  applicationDrafts: ApplicationDraft[];
  platforms: Array<Record<string, unknown>>;
  platformWarnings: string[];
  automation: {
    runtime: Record<string, unknown>;
    settings: Record<string, unknown>;
    workItems?: Array<Record<string, unknown>>;
  };
}
