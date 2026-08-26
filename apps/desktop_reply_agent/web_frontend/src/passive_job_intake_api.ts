export const PASSIVE_JOB_INTAKE_CONTRACT = "passive_job_intake_v1";

export type PassiveJobOrigin = "public_url" | "user_pasted_jd" | "screenshot_ocr";

export type PassivePipelineStage = {
  key: string;
  label: string;
  state: string;
  count: number;
  nextAction: string;
};

export type PassiveJobPipeline = {
  opportunityId: string;
  companyName: string;
  jobTitle: string;
  dataQualityState: string;
  listingStatus: string;
  sourceUrlStoredOnly: boolean;
  stages: PassivePipelineStage[];
  externalWrite: false;
  networkAccessPerformed: false;
  bossNavigationPerformed: false;
};

export type PassiveJobImportRequest = {
  originKind: PassiveJobOrigin;
  companyName: string;
  jobTitle: string;
  city: string;
  salaryText: string;
  employmentType: string;
  sourceUrl: string;
  sourceTitle: string;
  jdText: string;
};

export type PassiveJobImportResult = {
  contractVersion: typeof PASSIVE_JOB_INTAKE_CONTRACT;
  created: number;
  updated: number;
  skipped: number;
  pipeline: PassiveJobPipeline;
  externalWrite: false;
  networkAccessPerformed: false;
  bossNavigationPerformed: false;
};

async function sessionToken(): Promise<string> {
  const response = await fetch("/api/session", {
    cache: "no-store",
    credentials: "same-origin",
    headers: { Accept: "application/json" },
  });
  const payload = (await response.json().catch(() => ({}))) as { csrfToken?: string };
  if (!response.ok || !payload.csrfToken) throw new Error("本地安全会话失效，请刷新后重试");
  return payload.csrfToken;
}

function validate(value: unknown): PassiveJobImportResult {
  if (!value || typeof value !== "object") throw new Error("岗位导入返回格式无效");
  const result = value as Partial<PassiveJobImportResult>;
  if (
    result.contractVersion !== PASSIVE_JOB_INTAKE_CONTRACT
    || result.externalWrite !== false
    || result.networkAccessPerformed !== false
    || result.bossNavigationPerformed !== false
    || !result.pipeline
    || !Array.isArray(result.pipeline.stages)
  ) {
    throw new Error("岗位导入安全契约不完整");
  }
  return result as PassiveJobImportResult;
}

export async function importPassiveJob(
  request: PassiveJobImportRequest,
): Promise<PassiveJobImportResult> {
  const csrfToken = await sessionToken();
  const response = await fetch("/api/passive-job-intake/jobs", {
    method: "POST",
    credentials: "same-origin",
    headers: {
      Accept: "application/json",
      "Content-Type": "application/json",
      "X-CSRF-Token": csrfToken,
    },
    body: JSON.stringify(request),
  });
  const payload = (await response.json().catch(() => ({}))) as {
    data?: unknown;
    error?: string;
    detail?: string;
  };
  if (!response.ok || payload.data === undefined) {
    throw new Error(payload.detail || payload.error || `岗位导入失败（${response.status}）`);
  }
  return validate(payload.data);
}
