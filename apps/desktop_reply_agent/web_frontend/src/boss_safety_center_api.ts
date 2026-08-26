export const BOSS_SAFETY_CENTER_CONTRACT = "boss_safety_center_v1";
export type BossAccessRecord = {
  accessId: string;
  entryPoint: string;
  operationKind: string;
  status: string;
  resultCategory: string;
  requestedAt: string;
  startedAt: string;
  completedAt: string;
  externalWriteIntent: boolean;
  externalWriteConfirmed: boolean;
  evidenceSummary: string;
};

export type BossSafetyCenterWorkspace = {
  contractVersion: typeof BOSS_SAFETY_CENTER_CONTRACT;
  generatedAt: string;
  localRefreshOnly: true;
  runtime: { enabled: boolean; paused: boolean; lastTickAt: string; errorPresent: boolean };
  activeChannel: {
    configured: boolean;
    effective: boolean;
    jobDiscoveryEffective: boolean;
    applicationExecutionEffective: boolean;
    hrMessageExecutionEffective: boolean;
  };
  safety: {
    state: string;
    reasonCode: string;
    reasonDetail: string;
    evidenceSummary: string;
    releaseCondition: string;
    cooldownUntil: string;
    ownerVerifiedAt: string;
    reopenedAt: string;
    networkAllowed: boolean;
  };
  safetyConvergence: {
    performed: boolean;
    reason: string;
    blockedByUnknownExternalWriteCount: number;
    advisoryUnknownExternalWriteCount: number;
    persistentReasonDetail: string;
    blockingUnknownExternalWrites: Array<{
      accessId: string;
      entryPoint: string;
      operationKind: string;
      status: "unknown_outcome";
      resultCategory: string;
      resultDetail: string;
      requestedAt: string;
    }>;
    networkAccessPerformed: false;
    externalWritePerformed: false;
  };
  legacyPlatformGate: {
    status: string;
    lastFailureAt: string;
    nextAttemptAt: string;
    lastError: string;
    timerDoesNotReopen: boolean;
  };
  lease: { active: boolean; entryPoint: string; operationKind: string; acquiredAt: string; expiresAt: string };
  last24Hours: { reservationCount: number; startedCount: number; confirmedExternalWriteCount: number };
  lastPlatformAccess: BossAccessRecord | null;
  recentAccesses: BossAccessRecord[];
  dedicatedBrowserProcess: {
    inspectionAvailable: boolean;
    count: number | null;
    present: boolean | null;
    status?:
      | "detected"
      | "owner_session_active"
      | "owner_window_lease_active"
      | "owner_window_ledger_active"
      | "not_detected"
      | "inspection_unavailable";
    evidenceLevel?:
      | "direct_process"
      | "server_runtime"
      | "persistent_lease"
      | "access_ledger"
      | "unknown";
    inspectionReason?: string;
    ownerSessionInspectionAvailable?: boolean;
    ownerSessionActive?: boolean;
    ownerWindowLeaseActive?: boolean;
    ownerWindowLedgerActive?: boolean;
  };
  confirmedExternalActions: { applications: number; hrMessages: number };
  confirmedExternalActionProjection: {
    source: "reconciled_business_records";
    deduplicated: true;
    byActionType: {
      application: number;
      first_outreach: number;
      follow_up_1: number;
      follow_up_2: number;
      recruiter_reply: number;
    };
    total: number;
    last24Hours: {
      byActionType: Record<string, number>;
      total: number;
    };
    rawAccessLedger: {
      window: "last_24_hours";
      confirmedExternalWriteEvents: number;
      eventsAreNotBusinessActionCounts: true;
    };
    unmatchedRawConfirmedEvents: number;
    requiresReconciliation: boolean;
  };
  automationMasterSwitch: {
    enabled: boolean;
    effective: boolean;
    mode: "read_only" | "automatic_outreach";
    readOnlyWhenOff: true;
    automaticApplicationsEnabled: boolean;
    automaticMessagesEnabled: boolean;
    automaticJobDiscoveryEnabled: boolean;
    advisoryOnlyConstraints: boolean;
    serialExecution: true;
    blockers: string[];
  };
  manualExternalSend: {
    enabled: boolean;
    effective: boolean;
    mode: "manual_selected_only";
    automaticJobDiscoveryEnabled: boolean;
    automaticInboxPollingEnabled: boolean;
    automaticRepliesEnabled: boolean;
    blockers: string[];
  };
  applicationAutomation: {
    enabled: boolean;
    effective: boolean;
    mode: "semi_automatic" | "automatic_with_review" | "full_automatic";
    humanFinalReviewRequired: boolean;
    automaticSubmissionEnabled: boolean;
    automaticGroundedRepliesEnabled: boolean;
    automaticJobDiscoveryEnabled: boolean;
    passiveInboxSnapshotSyncEnabled: boolean;
    activeInboxPollingEnabled: boolean;
    minimumApplicationIntervalSeconds: number;
    maximumEnqueuePerTick: number;
  };
  controls: {
    canMarkOwnerVerified: boolean;
    canReopenSystemGate: boolean;
    canOpenOwnerWindow: boolean;
    reopenDoesNotEnableActiveBrowser: boolean;
    canToggleManualSend: boolean;
    manualSendEnableRequiresOwnerConfirmation: boolean;
    canSetApplicationAutomationMode: boolean;
    canToggleAutomationMasterSwitch: boolean;
  };
  networkEntrances: {
    primitiveCount: number;
    triggerPathCount: number;
    allProjectInitiatedPathsRequireSharedLease: boolean;
    passiveSnapshotIsNetworkEntrance: boolean;
  };
  passiveWorkflow: {
    bossActiveNavigationRequired: boolean;
    stages: string[];
    candidateFactsNeverComeFromJd: boolean;
    companyClaimsRequireSourceUrl: boolean;
    externalSendPerformed: boolean;
  };
};

async function sessionToken(signal?: AbortSignal): Promise<string> {
  const response = await fetch("/api/session", {
    cache: "no-store",
    credentials: "same-origin",
    headers: { Accept: "application/json" },
    signal,
  });
  const payload = (await response.json().catch(() => ({}))) as { csrfToken?: string };
  if (!response.ok || !payload.csrfToken) throw new Error("本地安全会话失效，请刷新后重试");
  return payload.csrfToken;
}

function validateWorkspace(value: unknown): BossSafetyCenterWorkspace {
  if (!value || typeof value !== "object") throw new Error("BOSS安全中心返回格式无效");
  const workspace = value as Partial<BossSafetyCenterWorkspace>;
  if (
    workspace.contractVersion !== BOSS_SAFETY_CENTER_CONTRACT
    || workspace.localRefreshOnly !== true
    || !workspace.runtime
    || !workspace.activeChannel
    || !workspace.safety
    || !workspace.dedicatedBrowserProcess
    || typeof workspace.dedicatedBrowserProcess.inspectionAvailable !== "boolean"
    || (
      workspace.dedicatedBrowserProcess.count !== null
      && typeof workspace.dedicatedBrowserProcess.count !== "number"
    )
    || (
      workspace.dedicatedBrowserProcess.present !== null
      && typeof workspace.dedicatedBrowserProcess.present !== "boolean"
    )
    || !workspace.manualExternalSend
    || !workspace.applicationAutomation
    || !workspace.automationMasterSwitch
    || !workspace.controls
    || !workspace.passiveWorkflow
    || !Array.isArray(workspace.recentAccesses)
  ) {
    throw new Error("BOSS安全中心契约不完整");
  }
  return workspace as BossSafetyCenterWorkspace;
}

export async function loadBossSafetyCenter(signal?: AbortSignal): Promise<BossSafetyCenterWorkspace> {
  await sessionToken(signal);
  const response = await fetch("/api/boss-safety-center/workspace", {
    cache: "no-store",
    credentials: "same-origin",
    headers: { Accept: "application/json" },
    signal,
  });
  const payload = (await response.json().catch(() => ({}))) as { data?: unknown; error?: string };
  if (!response.ok || payload.data === undefined) {
    throw new Error(payload.error || `BOSS安全中心读取失败（${response.status}）`);
  }
  return validateWorkspace(payload.data);
}

async function transition(path: string, body: Record<string, unknown>): Promise<BossSafetyCenterWorkspace> {
  const csrfToken = await sessionToken();
  const response = await fetch(path, {
    method: "POST",
    credentials: "same-origin",
    headers: {
      Accept: "application/json",
      "Content-Type": "application/json",
      "X-CSRF-Token": csrfToken,
    },
    body: JSON.stringify(body),
  });
  const payload = (await response.json().catch(() => ({}))) as { workspace?: unknown; error?: string };
  if (!response.ok || payload.workspace === undefined) {
    throw new Error(payload.error || `BOSS安全状态更新失败（${response.status}）`);
  }
  return validateWorkspace(payload.workspace);
}

export function setBossManualExternalSend(
  enabled: boolean,
  ownerConfirmed: boolean,
  note: string,
): Promise<BossSafetyCenterWorkspace> {
  return transition(
    "/api/boss-safety-center/manual-send",
    { enabled, ownerConfirmed, note },
  );
}

export function setBossAutomationMasterSwitch(
  enabled: boolean,
  ownerConfirmed: boolean,
  note: string,
): Promise<BossSafetyCenterWorkspace> {
  return transition(
    "/api/boss-safety-center/master-switch",
    { enabled, ownerConfirmed, note },
  );
}

export function setBossApplicationAutomationMode(
  mode: "automatic_with_review" | "full_automatic",
  ownerConfirmed: boolean,
  note: string,
): Promise<BossSafetyCenterWorkspace> {
  return transition(
    "/api/boss-safety-center/application-mode",
    { mode, ownerConfirmed, note },
  );
}
