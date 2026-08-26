export const CANDIDATE_COMMUNICATION_WEB_CONTRACT = "candidate_communication_web_v1";
export const CANDIDATE_FOLLOW_UP_WEB_CONTRACT = "candidate_follow_up_web_v1";

export interface CandidateFollowUpConversation {
  conversationId: string;
  opportunityId: string;
  recruiterName: string;
  companyName: string;
  jobTitle: string;
  state:
    | "recruiter_reply_required"
    | "resync_required"
    | "first_outreach_not_confirmed"
    | "follow_up_available"
    | "local_plan_exists"
    | "proactive_sequence_stopped";
  nextActionType: "" | "first_outreach" | "follow_up_1" | "follow_up_2" | "recruiter_reply";
  reason: string;
  latestConfirmedActionType: string;
  latestConfirmedMessageFingerprint: string;
  candidateMessageCount: number;
  externalWrite: false;
}

export interface CandidateFollowUpPlan {
  followUpId: string;
  idempotencyKey: string;
  conversationId: string;
  opportunityId: string;
  sequenceNumber: 1 | 2;
  actionType: "follow_up_1" | "follow_up_2";
  anchorMessageFingerprint: string;
  conversationStateFingerprint: string;
  messageText: string;
  messageFingerprint: string;
  newSignalSummary: string;
  newSignalFingerprint: string;
  evidenceRefs: string[];
  notBeforeAt: string;
  status: "local_draft" | "cancelled";
  externalWrite: false;
  createdAt: string;
  updatedAt: string;
}

export interface CandidateFollowUpWorkspace {
  contractVersion: typeof CANDIDATE_FOLLOW_UP_WEB_CONTRACT;
  externalWrite: false;
  safety: {
    localPlanningOnly: true;
    queuesExternalAction: false;
    reservesPlatformQuota: false;
    sendsMessage: false;
    requiresNewSignal: true;
    stopsOnRecruiterReply: true;
  };
  actionTypes: Array<"first_outreach" | "follow_up_1" | "follow_up_2" | "recruiter_reply">;
  plans: CandidateFollowUpPlan[];
  conversations: CandidateFollowUpConversation[];
}

export interface CandidateFollowUpCreateRequest {
  conversationId: string;
  opportunityId: string;
  sequenceNumber: 1 | 2;
  messageText: string;
  newSignalSummary: string;
  evidenceRefs: string[];
  notBeforeAt?: string;
}

export type CandidateCommunicationTone =
  | "concise_direct"
  | "professional_technical"
  | "traditional_industry_intelligent";

export type CandidateCommunicationConfirmationField =
  | "salary"
  | "time_commitment"
  | "contact_details"
  | "attachment"
  | "identity_material"
  | "location_commitment";

export interface CandidateCommunicationSafety {
  candidateOnly: true;
  localDraftOnlyUntilUserApproval: true;
  runtimeEnabled: false;
  externalExecutionEnabled: false;
  hrSendEnabled: false;
  externalWrite: false;
  unconfirmedHypothesesIncludedInBody: false;
  privateValuesExposed: false;
}

export interface CandidateCommunicationStyleProfile {
  sampleCount: number;
  averageLength: number;
  greetingRate: number;
  averageSentenceLength: number;
  professionalLevel: "plain" | "professional" | "technical";
  bulletRate: number;
  fingerprint: string;
  allowedSources: Array<"user_provided" | "approved_history">;
}

export interface CandidateInboundReplyItem {
  replyId: string;
  status: string;
  riskLevel: string;
  conversationId: string;
  platformConversationId: string;
  platformId: string;
  accountScope: string;
  conversationIdentityFingerprint: string;
  recruiterName: string;
  companyName: string;
  jobTitle: string;
  opportunityId: string;
  messageFingerprint: string;
  messageKey: string;
  messageText: string;
  receivedAt: string;
  intent:
    | "greeting"
    | "resume_request"
    | "project_question"
    | "technical_question"
    | "experience_question"
    | "interview_scheduling"
    | "compensation"
    | "location"
    | "contact_request"
    | "rejection"
    | "protected_information"
    | "other";
  priority: number;
  binding: {
    status: "verified" | "review_required" | "unresolved" | "identity_conflict";
    reason: string;
    source: string;
    recruiterNameUsedAsKey: false;
  };
  canCreateDraft: boolean;
  draftPrefill: null | {
    opportunityId: string;
    conversationKey: string;
    inboundMessageId: string;
    messageText: string;
    receivedAt: string;
    tone: CandidateCommunicationTone;
    selectedCandidateClaimIds: string[];
    selectedResearchEvidenceIds: string[];
  };
  opportunity: null | {
    city: string;
    salary: string;
    publishedAt: string;
    sourceUrl: string;
    jdExcerpt: string;
    responsibilities: string;
    officeAddress: {
      status: "verified" | "unknown";
      text: string;
      evidenceId: string;
      sourceUrl: string;
    };
  };
  requirements: Array<{
    requirementId: string;
    category: string;
    name: string;
    text: string;
    importance: string;
  }>;
  companyResearch: Array<{
    evidenceId: string;
    category: string;
    factType: "verified_fact" | "reported_claim";
    sourceTitle: string;
    sourceUrl: string;
    summary: string;
  }>;
  recommendedCandidateEvidence: Array<{
    claimId: string;
    evidenceId: string;
    evidenceType: string;
    title: string;
    claimType: string;
    statement: string;
    skills: string[];
    technicalStack: string[];
    metrics: string[];
    whyRelevant: string;
    confirmedAtomicClaim: true;
  }>;
  messageHistory: Array<{
    fingerprint: string;
    direction: "candidate" | "recruiter" | "unknown";
    text: string;
    observedAt: string;
    platformTimeText: string;
    baseline: boolean;
  }>;
  externalWrite: false;
}

export interface CandidateInboundReplyWorkspace {
  attentionRequired: boolean;
  preemptOutbound: boolean;
  openCount: number;
  items: CandidateInboundReplyItem[];
  identityPolicy: "platform + account_scope + conversation_id + company + job + message_key";
  recruiterNameLookupAllowed: false;
  externalWrite: false;
}

export interface CandidateCommunicationQualityAudit {
  templateSimilarity: number;
  redundancyScore: number;
  excessiveCourtesy: boolean;
  mechanicalBullets: boolean;
  irrelevantRestatement: boolean;
  naturalnessScore: number;
  matchedTemplateFingerprint: string;
  blockers: string[];
  warnings: string[];
}

export interface CandidateCommunicationContentSection {
  key:
    | "direct_response"
    | "related_evidence"
    | "company_connection"
    | "light_question";
  label: string;
  text?: string;
  items?: string[];
}

export interface CandidateCommunicationCandidateReference {
  claimId: string;
  statement: string;
  confirmedAtomicClaim: true;
  allowedPurpose: "recruiter_chat";
  sensitiveValueMasked: boolean;
}

export interface CandidateCommunicationResearchReference {
  evidenceId: string;
  status: "active" | "stale";
  factType: "verified_fact" | "reported_claim" | "unknown";
  sourceTitle: string;
  sourceUrl: string;
  summary: string;
}

export interface CandidateCommunicationRequirementReference {
  requirementId: string;
  label: string;
  status: "active" | "stale";
  candidateFact: false;
}

export interface CandidateCommunicationContent {
  structure: CandidateCommunicationContentSection[];
  bodyText: string;
  bodyContainsMaskedSensitiveValues: boolean;
  candidateClaimReferences: CandidateCommunicationCandidateReference[];
  missingFacts: string[];
  hypothesisReview: {
    count: number;
    items: Array<{
      reference: string;
      status: "awaiting_user_confirmation";
      includedInBody: false;
      textExposed: false;
    }>;
  };
  requirementHandoffs: string[];
  learningHandoffs: string[];
  requiredConfirmations: Array<{
    field: CandidateCommunicationConfirmationField;
    confirmed: boolean;
  }>;
}

export interface CandidateCommunicationDraftWorkspace {
  contractVersion: typeof CANDIDATE_COMMUNICATION_WEB_CONTRACT;
  draft: {
    draftId: string;
    opportunityId: string;
    conversationBindingFingerprint: string;
    inboundMessageFingerprint: string;
    inboundReceivedAt: string;
    questionCategory: string;
    communicationKind: "initial_outreach" | "hr_reply";
    status: "local_draft" | "approved_for_queue";
    currentVersionId: string;
    revision: number;
    createdAt: string;
    updatedAt: string;
  };
  version: {
    versionId: string;
    versionNumber: number;
    parentVersionId: string;
    changeKind: "generated" | "regenerated" | "user_edit";
    tone: CandidateCommunicationTone;
    content: CandidateCommunicationContent;
    researchReferences: CandidateCommunicationResearchReference[];
    requirementReferences: CandidateCommunicationRequirementReference[];
    qualityAudit: CandidateCommunicationQualityAudit;
    contentFingerprint: string;
    bindings: {
      candidateFactsFingerprint: string;
      opportunitySourceFingerprint: string;
      requirementsFingerprint: string;
      researchEvidenceFingerprint: string;
      styleProfileFingerprint: string;
      inboundMessageFingerprint: string;
      analysisContextFingerprint: string;
    };
    createdBy: "system" | "reasoner" | "user";
    createdAt: string;
  };
  availableReferences: {
    candidateClaims: Array<{
      claimId: string;
      claimType: string;
      statement: string;
      sensitiveFields: CandidateCommunicationConfirmationField[];
      confirmedAtomicClaim: true;
      allowedPurpose: "recruiter_chat";
    }>;
    researchEvidence: Array<{
      evidenceId: string;
      factType: "verified_fact" | "reported_claim";
      sourceTitle: string;
      sourceUrl: string;
      summary: string;
    }>;
    candidateFactsFingerprint: string;
  };
  versions: Array<{
    versionId: string;
    versionNumber: number;
    parentVersionId: string;
    changeKind: "generated" | "regenerated" | "user_edit";
    tone: CandidateCommunicationTone;
    contentFingerprint: string;
    qualityBlockerCount: number;
    createdBy: "system" | "reasoner" | "user";
    createdAt: string;
    current: boolean;
  }>;
  handoffs: Array<{
    handoffId: string;
    kind: "requirement" | "learning";
    topic: string;
    detail: string;
    status: "proposed";
    candidateFact: false;
    externalWrite: false;
  }>;
  events: Array<{
    sequence: number;
    type: string;
    actor: string;
    fromStatus: string;
    toStatus: string;
    consequence: string;
    externalWrite: false;
    createdAt: string;
  }>;
  queue: null | {
    queueIntentId: string;
    status: "awaiting_unified_executor";
    consequence: string;
    externalWrite: false;
    createdAt: string;
  };
  executionBridge: {
    applicable: boolean;
    linked: boolean;
    status: string;
    canAuthorizeExternal?: boolean;
    requiresCurrentExternalAuthorization: boolean;
    claimableNow?: boolean;
    blockers?: string[];
    externalWrite: false;
  };
  approvalConsequence: string;
  safety: CandidateCommunicationSafety;
  externalWrite: false;
}

export interface CandidateCommunicationWorkspace {
  contractVersion: typeof CANDIDATE_COMMUNICATION_WEB_CONTRACT;
  tones: Array<{ value: CandidateCommunicationTone; label: string }>;
  styleProfile: CandidateCommunicationStyleProfile;
  inbound: CandidateInboundReplyWorkspace;
  recentDrafts: Array<{
    draftId: string;
    conversationKey: string;
    opportunityId: string;
    companyName: string;
    jobTitle: string;
    communicationKind: "initial_outreach" | "hr_reply";
    tone: CandidateCommunicationTone;
    status: "local_draft" | "approved_for_queue";
    revision: number;
    inboundReceivedAt: string;
    current: boolean;
  }>;
  stateChain: {
    localDraft: { label: string; consequence: string };
    approvedForQueue: { label: string; consequence: string };
    realSend: { label: string; consequence: string };
    runtimeEnabled: false;
    externalExecutionEnabled: false;
    hrSendEnabled: false;
    externalWrite: false;
  };
  workspace: CandidateCommunicationDraftWorkspace | null;
  emptyState: boolean;
  emptyStateMessage: string;
  safety: CandidateCommunicationSafety;
  externalWrite: false;
}

export interface CandidateCommunicationApprovalPreview {
  contractVersion: typeof CANDIDATE_COMMUNICATION_WEB_CONTRACT;
  draftId: string;
  versionId: string;
  expectedRevision: number;
  canApprove: boolean;
  blockers: string[];
  nextStatus: "awaiting_unified_executor" | "local_draft";
  consequence: string;
  wouldSendNow: false;
  externalWrite: false;
  safety: CandidateCommunicationSafety;
}

export interface CandidateCommunicationSaveRequest {
  opportunityId: string;
  conversationKey: string;
  inboundMessageId: string;
  inboundMessage: string;
  inboundReceivedAt: string;
  tone: CandidateCommunicationTone;
  communicationKind?: "initial_outreach" | "hr_reply";
  selectedCandidateClaimIds?: string[];
  selectedResearchEvidenceIds?: string[];
  pendingHypotheses?: string[];
}

export interface CandidateCommunicationRegenerateRequest {
  expectedRevision: number;
  inboundMessage: string;
  tone: CandidateCommunicationTone;
  selectedCandidateClaimIds?: string[];
  selectedResearchEvidenceIds?: string[];
  pendingHypotheses?: string[];
}

export interface CandidateCommunicationEditRequest
  extends CandidateCommunicationRegenerateRequest {
  directResponse: string;
  lightQuestion: string;
  selectedCandidateClaimIds: string[];
  selectedResearchEvidenceIds: string[];
  confirmedSensitiveFields: CandidateCommunicationConfirmationField[];
}

export interface CandidateCommunicationApprovalRequest {
  expectedRevision: number;
  inboundMessage: string;
  expectedContentFingerprint: string;
  expectedCandidateFactsFingerprint: string;
  expectedOpportunitySourceFingerprint: string;
  expectedAnalysisContextFingerprint: string;
  expectedInboundMessageFingerprint: string;
  confirmedSensitiveFields: CandidateCommunicationConfirmationField[];
}

interface CandidateCommunicationSession {
  csrfToken: string;
}

let candidateCommunicationSessionPromise:
  | Promise<CandidateCommunicationSession>
  | undefined;

async function candidateCommunicationSession(
  forceRefresh = false,
): Promise<CandidateCommunicationSession> {
  if (forceRefresh) candidateCommunicationSessionPromise = undefined;
  if (!candidateCommunicationSessionPromise) {
    candidateCommunicationSessionPromise = fetch("/api/session", {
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
  return candidateCommunicationSessionPromise;
}

async function candidateCommunicationFetch(
  path: string,
  init: RequestInit = {},
  retrySession = true,
): Promise<Response> {
  const method = (init.method || "GET").toUpperCase();
  const headers = new Headers(init.headers);
  if (method !== "GET" && method !== "HEAD") {
    const session = await candidateCommunicationSession();
    headers.set("X-CSRF-Token", session.csrfToken);
    headers.set("Content-Type", "application/json");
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
    await candidateCommunicationSession(true);
    return candidateCommunicationFetch(path, init, false);
  }
  return response;
}

async function candidateCommunicationData<T>(
  response: Response,
): Promise<T> {
  const payload = (await response.json().catch(() => ({}))) as {
    data?: T;
    error?: string;
  };
  if (!response.ok || !payload.data) {
    throw new Error(
      payload.error || `候选人沟通请求失败（${response.status}）`,
    );
  }
  const data = payload.data as T & {
    contractVersion?: string;
    externalWrite?: boolean;
  };
  if (
    data.contractVersion !== CANDIDATE_COMMUNICATION_WEB_CONTRACT
    || data.externalWrite !== false
  ) {
    throw new Error("候选人沟通响应契约或外部写入边界无效");
  }
  return payload.data;
}

function candidateCommunicationQuery(
  values: Record<string, string | undefined>,
): string {
  const query = new URLSearchParams();
  Object.entries(values).forEach(([key, value]) => {
    if (value) query.set(key, value);
  });
  const suffix = query.toString();
  return suffix ? `?${suffix}` : "";
}

export async function loadCandidateCommunicationWorkspace(options: {
  draftId?: string;
  conversationKey?: string;
} = {}): Promise<CandidateCommunicationWorkspace> {
  const response = await candidateCommunicationFetch(
    `/api/candidate-communication/workspace${candidateCommunicationQuery({
      draftId: options.draftId,
      conversationKey: options.conversationKey,
    })}`,
  );
  return candidateCommunicationData<CandidateCommunicationWorkspace>(response);
}

export async function saveCandidateCommunicationDraft(
  request: CandidateCommunicationSaveRequest,
): Promise<CandidateCommunicationWorkspace> {
  const response = await candidateCommunicationFetch(
    "/api/candidate-communication/drafts",
    { method: "POST", body: JSON.stringify(request) },
  );
  return candidateCommunicationData<CandidateCommunicationWorkspace>(response);
}

export async function regenerateCandidateCommunicationDraft(
  draftId: string,
  request: CandidateCommunicationRegenerateRequest,
): Promise<CandidateCommunicationWorkspace> {
  const response = await candidateCommunicationFetch(
    `/api/candidate-communication/drafts/${encodeURIComponent(draftId)}/regenerate`,
    { method: "POST", body: JSON.stringify(request) },
  );
  return candidateCommunicationData<CandidateCommunicationWorkspace>(response);
}

export async function editCandidateCommunicationDraft(
  draftId: string,
  request: CandidateCommunicationEditRequest,
): Promise<CandidateCommunicationWorkspace> {
  const response = await candidateCommunicationFetch(
    `/api/candidate-communication/drafts/${encodeURIComponent(draftId)}/edit`,
    { method: "POST", body: JSON.stringify(request) },
  );
  return candidateCommunicationData<CandidateCommunicationWorkspace>(response);
}

export async function previewCandidateCommunicationApproval(
  draftId: string,
  request: CandidateCommunicationApprovalRequest,
): Promise<CandidateCommunicationApprovalPreview> {
  const response = await candidateCommunicationFetch(
    `/api/candidate-communication/drafts/${encodeURIComponent(draftId)}/approval-preview`,
    { method: "POST", body: JSON.stringify(request) },
  );
  return candidateCommunicationData<CandidateCommunicationApprovalPreview>(response);
}

export async function approveCandidateCommunicationQueue(
  draftId: string,
  request: CandidateCommunicationApprovalRequest,
): Promise<CandidateCommunicationWorkspace> {
  const response = await candidateCommunicationFetch(
    `/api/candidate-communication/drafts/${encodeURIComponent(draftId)}/approve-queue`,
    { method: "POST", body: JSON.stringify(request) },
  );
  return candidateCommunicationData<CandidateCommunicationWorkspace>(response);
}

export async function saveCandidateCommunicationStyleSample(
  text: string,
): Promise<CandidateCommunicationWorkspace> {
  const response = await candidateCommunicationFetch(
    "/api/candidate-communication/style-samples",
    { method: "POST", body: JSON.stringify({ text }) },
  );
  return candidateCommunicationData<CandidateCommunicationWorkspace>(response);
}

async function candidateFollowUpData(
  response: Response,
): Promise<CandidateFollowUpWorkspace> {
  const payload = (await response.json().catch(() => ({}))) as {
    data?: CandidateFollowUpWorkspace;
    error?: string;
  };
  if (!response.ok || !payload.data) {
    throw new Error(payload.error || `主动跟进请求失败（${response.status}）`);
  }
  if (
    payload.data.contractVersion !== CANDIDATE_FOLLOW_UP_WEB_CONTRACT
    || payload.data.externalWrite !== false
    || payload.data.safety.sendsMessage !== false
    || payload.data.safety.queuesExternalAction !== false
  ) {
    throw new Error("主动跟进响应契约或本地规划边界无效");
  }
  return payload.data;
}

export async function loadCandidateFollowUpWorkspace(): Promise<CandidateFollowUpWorkspace> {
  return candidateFollowUpData(await candidateCommunicationFetch(
    "/api/candidate-follow-ups/workspace",
  ));
}

export async function createCandidateFollowUpPlan(
  request: CandidateFollowUpCreateRequest,
): Promise<CandidateFollowUpWorkspace> {
  return candidateFollowUpData(await candidateCommunicationFetch(
    "/api/candidate-follow-ups/plans",
    { method: "POST", body: JSON.stringify(request) },
  ));
}

export async function cancelCandidateFollowUpPlan(
  followUpId: string,
): Promise<CandidateFollowUpWorkspace> {
  return candidateFollowUpData(await candidateCommunicationFetch(
    `/api/candidate-follow-ups/plans/${encodeURIComponent(followUpId)}/cancel`,
    { method: "POST", body: "{}" },
  ));
}
