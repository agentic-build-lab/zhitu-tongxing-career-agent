export const CANDIDATE_PLATFORM_CAPABILITY_WEB_CONTRACT =
  "candidate_platform_capability_web_v1";

export type CandidatePlatformCapabilityStatus =
  | "not_declared"
  | "risk_paused"
  | "not_installed"
  | "not_logged_in"
  | "not_tested"
  | "read_only_available"
  | "unavailable";

export interface CandidatePlatformCapabilityState {
  platformId: string;
  displayName: string;
  connectorVersion: string;
  profileScope: string;
  connectorCodePresent: boolean;
  declared: boolean;
  yamlEnabledHint: boolean;
  installed: boolean;
  loggedIn: boolean;
  tested: boolean;
  readOnly: boolean;
  prefill: boolean;
  communication: boolean;
  riskPaused: boolean;
  lastSuccessAt: string;
  lastErrorCode: string;
  lastObservedAt: string;
  revision: number;
  available: boolean;
  availabilityReasonCodes: string[];
  declaredCapabilities: string[];
  testedCapabilities: string[];
  contractReadOnly: boolean;
  contractCapabilities: string[];
  liveSiteTested: boolean;
  verificationLevel:
    | "offline_fixture_only"
    | "runtime_evidence_without_live_site_attestation"
    | "not_tested";
  verificationLabel: string;
  statusCode: CandidatePlatformCapabilityStatus;
  externalWritesEnabled: false;
  externalWrite: false;
}

export interface CandidatePlatformCapabilityWorkspace {
  contractVersion: typeof CANDIDATE_PLATFORM_CAPABILITY_WEB_CONTRACT;
  schemaVersion: 21;
  generatedAt: string;
  summary: {
    platformCount: number;
    declaredCount: number;
    installedCount: number;
    loggedInCount: number;
    testedCount: number;
    readOnlyAvailableCount: number;
    riskPausedCount: number;
    liveSiteTestedCount: number;
  };
  platforms: CandidatePlatformCapabilityState[];
  policy: {
    candidateOnly: true;
    yamlEnabledDoesNotMeanAvailable: true;
    declaredDoesNotMeanInstalled: true;
    installedDoesNotMeanLoggedIn: true;
    loggedInDoesNotMeanTested: true;
    testedDoesNotMeanLiveSiteTested: true;
    captchaAndRiskRequirePause: true;
    readAndPreviewOnly: true;
    externalWritesEnabled: false;
  };
  externalWrite: false;
}

function record(value: unknown, label: string): Record<string, unknown> {
  if (!value || typeof value !== "object" || Array.isArray(value)) {
    throw new Error(`${label} 必须是对象`);
  }
  return value as Record<string, unknown>;
}

function text(value: unknown, label: string): string {
  if (typeof value !== "string") throw new Error(`${label} 必须是字符串`);
  return value;
}

function boolean(value: unknown, label: string): boolean {
  if (typeof value !== "boolean") throw new Error(`${label} 必须是布尔值`);
  return value;
}

function integer(value: unknown, label: string): number {
  if (!Number.isInteger(value) || Number(value) < 0) {
    throw new Error(`${label} 必须是非负整数`);
  }
  return Number(value);
}

function strings(value: unknown, label: string): string[] {
  if (!Array.isArray(value) || value.some((item) => typeof item !== "string")) {
    throw new Error(`${label} 必须是字符串数组`);
  }
  return [...value] as string[];
}

const STATUS_CODES = new Set<CandidatePlatformCapabilityStatus>([
  "not_declared",
  "risk_paused",
  "not_installed",
  "not_logged_in",
  "not_tested",
  "read_only_available",
  "unavailable",
]);

function validatePlatform(value: unknown): CandidatePlatformCapabilityState {
  const item = record(value, "平台能力状态");
  const platformId = text(item.platformId, "platformId");
  const declared = boolean(item.declared, "declared");
  const installed = boolean(item.installed, "installed");
  const loggedIn = boolean(item.loggedIn, "loggedIn");
  const tested = boolean(item.tested, "tested");
  const readOnly = boolean(item.readOnly, "readOnly");
  const riskPaused = boolean(item.riskPaused, "riskPaused");
  const available = boolean(item.available, "available");
  const expectedAvailable =
    declared && installed && loggedIn && tested && readOnly && !riskPaused;
  if (available !== expectedAvailable) {
    throw new Error("平台 available 与能力真值不一致");
  }
  if (item.externalWritesEnabled !== false || item.externalWrite !== false) {
    throw new Error("平台外部写入边界必须保持关闭");
  }
  const yamlEnabledHint = boolean(item.yamlEnabledHint, "yamlEnabledHint");
  if (
    yamlEnabledHint
    && available
    && !(installed && loggedIn && tested && readOnly && !riskPaused)
  ) {
    throw new Error("YAML enabled 提示不能单独映射成可用");
  }
  const liveSiteTested = boolean(item.liveSiteTested, "liveSiteTested");
  if (platformId === "zhilian_candidate" && liveSiteTested !== false) {
    throw new Error("智联当前不得标记为已通过实站测试");
  }
  const statusCode = text(
    item.statusCode,
    "statusCode",
  ) as CandidatePlatformCapabilityStatus;
  if (!STATUS_CODES.has(statusCode)) throw new Error("statusCode 无效");
  const verificationLevel = text(
    item.verificationLevel,
    "verificationLevel",
  ) as CandidatePlatformCapabilityState["verificationLevel"];
  if (
    ![
      "offline_fixture_only",
      "runtime_evidence_without_live_site_attestation",
      "not_tested",
    ].includes(verificationLevel)
  ) {
    throw new Error("verificationLevel 无效");
  }
  return {
    platformId,
    displayName: text(item.displayName, "displayName"),
    connectorVersion: text(item.connectorVersion, "connectorVersion"),
    profileScope: text(item.profileScope, "profileScope"),
    connectorCodePresent: boolean(
      item.connectorCodePresent,
      "connectorCodePresent",
    ),
    declared,
    yamlEnabledHint,
    installed,
    loggedIn,
    tested,
    readOnly,
    prefill: boolean(item.prefill, "prefill"),
    communication: boolean(item.communication, "communication"),
    riskPaused,
    lastSuccessAt: text(item.lastSuccessAt, "lastSuccessAt"),
    lastErrorCode: text(item.lastErrorCode, "lastErrorCode"),
    lastObservedAt: text(item.lastObservedAt, "lastObservedAt"),
    revision: integer(item.revision, "revision"),
    available,
    availabilityReasonCodes: strings(
      item.availabilityReasonCodes,
      "availabilityReasonCodes",
    ),
    declaredCapabilities: strings(
      item.declaredCapabilities,
      "declaredCapabilities",
    ),
    testedCapabilities: strings(
      item.testedCapabilities,
      "testedCapabilities",
    ),
    contractReadOnly: boolean(item.contractReadOnly, "contractReadOnly"),
    contractCapabilities: strings(
      item.contractCapabilities,
      "contractCapabilities",
    ),
    liveSiteTested,
    verificationLevel,
    verificationLabel: text(item.verificationLabel, "verificationLabel"),
    statusCode,
    externalWritesEnabled: false,
    externalWrite: false,
  };
}

function summaryCount(
  summary: Record<string, unknown>,
  key: keyof CandidatePlatformCapabilityWorkspace["summary"],
): number {
  return integer(summary[key], `summary.${key}`);
}

export function validateCandidatePlatformCapabilityWorkspace(
  value: unknown,
): CandidatePlatformCapabilityWorkspace {
  const workspace = record(value, "平台能力工作区");
  if (
    workspace.contractVersion !== CANDIDATE_PLATFORM_CAPABILITY_WEB_CONTRACT
  ) {
    throw new Error("平台能力工作区契约版本不匹配");
  }
  if (workspace.schemaVersion !== 21) {
    throw new Error("平台能力工作区必须来自 schema v21");
  }
  if (workspace.externalWrite !== false) {
    throw new Error("平台能力工作区禁止外部写入");
  }
  const policy = record(workspace.policy, "平台能力策略");
  for (const key of [
    "candidateOnly",
    "yamlEnabledDoesNotMeanAvailable",
    "declaredDoesNotMeanInstalled",
    "installedDoesNotMeanLoggedIn",
    "loggedInDoesNotMeanTested",
    "testedDoesNotMeanLiveSiteTested",
    "captchaAndRiskRequirePause",
    "readAndPreviewOnly",
  ]) {
    if (policy[key] !== true) throw new Error(`平台能力策略 ${key} 必须为 true`);
  }
  if (policy.externalWritesEnabled !== false) {
    throw new Error("平台能力策略不得开启外部写入");
  }
  if (!Array.isArray(workspace.platforms)) {
    throw new Error("platforms 必须是数组");
  }
  const platforms = workspace.platforms.map(validatePlatform);
  const summary = record(workspace.summary, "平台能力摘要");
  const projectedSummary = {
    platformCount: summaryCount(summary, "platformCount"),
    declaredCount: summaryCount(summary, "declaredCount"),
    installedCount: summaryCount(summary, "installedCount"),
    loggedInCount: summaryCount(summary, "loggedInCount"),
    testedCount: summaryCount(summary, "testedCount"),
    readOnlyAvailableCount: summaryCount(summary, "readOnlyAvailableCount"),
    riskPausedCount: summaryCount(summary, "riskPausedCount"),
    liveSiteTestedCount: summaryCount(summary, "liveSiteTestedCount"),
  };
  const expectedSummary = {
    platformCount: platforms.length,
    declaredCount: platforms.filter((item) => item.declared).length,
    installedCount: platforms.filter((item) => item.installed).length,
    loggedInCount: platforms.filter((item) => item.loggedIn).length,
    testedCount: platforms.filter((item) => item.tested).length,
    readOnlyAvailableCount: platforms.filter((item) => item.available).length,
    riskPausedCount: platforms.filter((item) => item.riskPaused).length,
    liveSiteTestedCount: platforms.filter((item) => item.liveSiteTested).length,
  };
  if (JSON.stringify(projectedSummary) !== JSON.stringify(expectedSummary)) {
    throw new Error("平台能力摘要与逐平台真值不一致");
  }
  return {
    contractVersion: CANDIDATE_PLATFORM_CAPABILITY_WEB_CONTRACT,
    schemaVersion: 21,
    generatedAt: text(workspace.generatedAt, "generatedAt"),
    summary: projectedSummary,
    platforms,
    policy: {
      candidateOnly: true,
      yamlEnabledDoesNotMeanAvailable: true,
      declaredDoesNotMeanInstalled: true,
      installedDoesNotMeanLoggedIn: true,
      loggedInDoesNotMeanTested: true,
      testedDoesNotMeanLiveSiteTested: true,
      captchaAndRiskRequirePause: true,
      readAndPreviewOnly: true,
      externalWritesEnabled: false,
    },
    externalWrite: false,
  };
}

async function bootstrapCandidateSession(signal?: AbortSignal): Promise<string> {
  const response = await fetch("/api/session", {
    method: "GET",
    cache: "no-store",
    credentials: "same-origin",
    headers: { Accept: "application/json" },
    signal,
  });
  const payload = (await response.json().catch(() => ({}))) as {
    csrfToken?: string;
  };
  if (!response.ok || !payload.csrfToken) {
    throw new Error("本地安全会话失效，请刷新页面后重试");
  }
  return payload.csrfToken;
}

export async function loadCandidatePlatformCapabilityWorkspace(
  signal?: AbortSignal,
): Promise<CandidatePlatformCapabilityWorkspace> {
  await bootstrapCandidateSession(signal);
  const response = await fetch("/api/candidate-platform-capabilities/workspace", {
    method: "GET",
    cache: "no-store",
    credentials: "same-origin",
    headers: { Accept: "application/json" },
    signal,
  });
  const payload = (await response.json().catch(() => ({}))) as {
    data?: unknown;
    error?: string;
  };
  if (response.status === 401) {
    throw new Error("本地候选人安全会话已失效，请刷新后重试");
  }
  if (!response.ok || payload.data === undefined) {
    throw new Error(
      payload.error || `平台能力真值读取失败（${response.status}）`,
    );
  }
  return validateCandidatePlatformCapabilityWorkspace(payload.data);
}

export type BossLoginSessionResult = {
  status: "started" | "already_running" | "cooldown" | "security_hold";
  retryAfterSeconds: number;
};

export async function startBossLoginSession(): Promise<BossLoginSessionResult> {
  const csrfToken = await bootstrapCandidateSession();
  const response = await fetch("/api/platforms/boss_jobs/login-session", {
    method: "POST",
    credentials: "same-origin",
    headers: {
      Accept: "application/json",
      "Content-Type": "application/json",
      "X-CSRF-Token": csrfToken,
    },
    body: "{}",
  });
  const payload = (await response.json().catch(() => ({}))) as {
    result?: { status?: string; retryAfterSeconds?: number };
    error?: string;
  };
  if (!response.ok) {
    throw new Error(
      payload.error === "candidate_automation_must_be_paused"
        ? "请先暂停后台自动化，再打开本人验证窗口"
        : payload.error || `验证窗口启动失败（${response.status}）`,
    );
  }
  const status = payload.result?.status;
  return {
    status:
      status === "already_running" || status === "cooldown" || status === "security_hold"
        ? status
        : "started",
    retryAfterSeconds: Math.max(0, Number(payload.result?.retryAfterSeconds || 0)),
  };
}
