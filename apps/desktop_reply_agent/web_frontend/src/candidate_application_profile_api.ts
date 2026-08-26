export const CANDIDATE_APPLICATION_PROFILE_CONTRACT =
  "candidate_application_profile_v1";

export interface CandidateApplicationProfileField {
  label: string;
  itemIndex: number;
  status: "saved";
  sensitive: boolean;
  valuePreview: "已保存" | "已提取";
}

export interface CandidateApplicationProfileSection {
  key: string;
  label: string;
  itemCount: number;
  fieldCount: number;
  fields: CandidateApplicationProfileField[];
}

export interface CandidateApplicationProfileWorkspace {
  contractVersion: typeof CANDIDATE_APPLICATION_PROFILE_CONTRACT;
  profileId: string;
  version: number;
  completionPercent: number;
  readyFieldCount: number;
  sectionCount: number;
  attachmentCount: number;
  sections: CandidateApplicationProfileSection[];
  missingRequired: Array<{ key: string; label: string }>;
  pendingImport: null | {
    draftId: string;
    sourceFilename: string;
    detectedLabels: string[];
    warnings: string[];
    createdAt: string;
    valuesIncluded: false;
  };
  updatedAt: string;
  privacy: {
    storage: "local_only";
    actualValuesIncludedInWorkspace: false;
    candidateNameDisplayed: false;
  };
  safety: {
    externalWritePerformed: false;
    finalSubmitEnabled: false;
    reviewRequiredBeforeApply: true;
  };
}

export interface CandidateApplicationMappingPreview {
  contractVersion: "candidate_application_mapping_preview_v1";
  fields: Array<{
    fieldId: string;
    label: string;
    required: boolean;
    sourceLabel: string;
    sourceSection: string;
    confidence: number;
    action: "auto_fill" | "review_required" | "missing_required" | "unmatched";
    highRisk: boolean;
    valueIncluded: false;
  }>;
  summary: {
    total: number;
    autoFill: number;
    reviewRequired: number;
    missingRequired: number;
    unmatched: number;
  };
  actualValuesIncluded: false;
  externalWritePerformed: false;
  finalSubmitEnabled: false;
}

export interface CandidateApplicationProfileLocalExport {
  filename: string;
  localPath: string;
  byteCount: number;
  profileVersion: number;
  writtenAt: string;
  actualValuesIncludedInResponse: false;
  candidateNameDisplayed: false;
  externalWritePerformed: false;
  finalSubmitEnabled: false;
  format?: "OpenJobAutofillProfileBackup";
  upstream?: {
    name: "OpenJobAutofill";
    license: "MIT";
    pinnedCommit: string;
  };
}

async function session(signal?: AbortSignal): Promise<string> {
  const response = await fetch("/api/session", {
    method: "GET",
    cache: "no-store",
    credentials: "same-origin",
    headers: { Accept: "application/json" },
    signal,
  });
  const payload = (await response.json().catch(() => ({}))) as {
    csrfToken?: string;
    error?: string;
  };
  if (!response.ok || !payload.csrfToken) {
    throw new Error(payload.error || "本地安全会话失效，请刷新页面后重试");
  }
  return payload.csrfToken;
}

function validateWorkspace(value: unknown): CandidateApplicationProfileWorkspace {
  if (!value || typeof value !== "object" || Array.isArray(value)) {
    throw new Error("网申资料工作区格式无效");
  }
  const workspace = value as CandidateApplicationProfileWorkspace;
  if (workspace.contractVersion !== CANDIDATE_APPLICATION_PROFILE_CONTRACT) {
    throw new Error("网申资料工作区版本不匹配，请重启本地服务");
  }
  if (
    workspace.privacy?.actualValuesIncludedInWorkspace !== false
    || workspace.privacy?.candidateNameDisplayed !== false
    || workspace.safety?.externalWritePerformed !== false
    || workspace.safety?.finalSubmitEnabled !== false
  ) {
    throw new Error("网申资料工作区违反本地脱敏或发送边界");
  }
  if (!Array.isArray(workspace.sections) || !Array.isArray(workspace.missingRequired)) {
    throw new Error("网申资料工作区缺少字段清单");
  }
  return workspace;
}

async function workspaceResponse(response: Response): Promise<CandidateApplicationProfileWorkspace> {
  const payload = (await response.json().catch(() => ({}))) as {
    data?: unknown;
    error?: string;
    detail?: string;
  };
  if (!response.ok || payload.data === undefined) {
    throw new Error(
      payload.detail || payload.error || `网申资料操作失败（${response.status}）`,
    );
  }
  return validateWorkspace(payload.data);
}

export async function loadCandidateApplicationProfileWorkspace(
  signal?: AbortSignal,
): Promise<CandidateApplicationProfileWorkspace> {
  await session(signal);
  return workspaceResponse(await fetch("/api/application-profile/workspace", {
    method: "GET",
    cache: "no-store",
    credentials: "same-origin",
    headers: { Accept: "application/json" },
    signal,
  }));
}

export async function importCandidateApplicationProfile(
  file: File,
): Promise<CandidateApplicationProfileWorkspace> {
  const csrfToken = await session();
  return workspaceResponse(await fetch("/api/application-profile/import", {
    method: "POST",
    credentials: "same-origin",
    headers: {
      Accept: "application/json",
      "Content-Type": "application/octet-stream",
      "X-CSRF-Token": csrfToken,
      "X-File-Name": encodeURIComponent(file.name),
    },
    body: file,
  }));
}

export async function applyCandidateApplicationProfileImport(
  draftId: string,
): Promise<CandidateApplicationProfileWorkspace> {
  const csrfToken = await session();
  return workspaceResponse(await fetch(
    `/api/application-profile/imports/${encodeURIComponent(draftId)}/apply`,
    {
      method: "POST",
      credentials: "same-origin",
      headers: {
        Accept: "application/json",
        "Content-Type": "application/json",
        "X-CSRF-Token": csrfToken,
      },
      body: JSON.stringify({ confirmed: true }),
    },
  ));
}

export async function previewCandidateApplicationMapping(
  formFields: Array<Record<string, unknown>>,
): Promise<CandidateApplicationMappingPreview> {
  const csrfToken = await session();
  const response = await fetch("/api/application-profile/mapping-preview", {
    method: "POST",
    credentials: "same-origin",
    headers: {
      Accept: "application/json",
      "Content-Type": "application/json",
      "X-CSRF-Token": csrfToken,
    },
    body: JSON.stringify({ formFields }),
  });
  const payload = (await response.json().catch(() => ({}))) as {
    data?: CandidateApplicationMappingPreview;
    error?: string;
  };
  if (!response.ok || !payload.data) {
    throw new Error(payload.error || `网申字段映射预览失败（${response.status}）`);
  }
  if (
    payload.data.actualValuesIncluded !== false
    || payload.data.externalWritePerformed !== false
    || payload.data.finalSubmitEnabled !== false
  ) {
    throw new Error("网申字段映射预览违反只读边界");
  }
  return payload.data;
}

export async function writeCandidateApplicationProfileExport(): Promise<CandidateApplicationProfileLocalExport> {
  const csrfToken = await session();
  const response = await fetch("/api/application-profile/extension-export-local", {
    method: "POST",
    credentials: "same-origin",
    headers: {
      Accept: "application/json",
      "Content-Type": "application/json",
      "X-CSRF-Token": csrfToken,
    },
    body: JSON.stringify({ confirmed: true }),
  });
  const payload = (await response.json().catch(() => ({}))) as {
    data?: CandidateApplicationProfileLocalExport;
    error?: string;
  };
  if (!response.ok || !payload.data) {
    throw new Error(payload.error || `网申助手资料导出失败（${response.status}）`);
  }
  if (
    payload.data.actualValuesIncludedInResponse !== false
    || payload.data.candidateNameDisplayed !== false
    || payload.data.externalWritePerformed !== false
    || payload.data.finalSubmitEnabled !== false
    || !/^D:\\/i.test(payload.data.localPath)
  ) {
    throw new Error("网申助手资料没有写入受控的 D 盘本机目录");
  }
  return payload.data;
}

export async function writeOpenJobAutofillProfileExport(): Promise<CandidateApplicationProfileLocalExport> {
  const csrfToken = await session();
  const response = await fetch("/api/application-profile/openjobautofill-export-local", {
    method: "POST",
    credentials: "same-origin",
    headers: {
      Accept: "application/json",
      "Content-Type": "application/json",
      "X-CSRF-Token": csrfToken,
    },
    body: JSON.stringify({ confirmed: true }),
  });
  const payload = (await response.json().catch(() => ({}))) as {
    data?: CandidateApplicationProfileLocalExport;
    error?: string;
  };
  if (!response.ok || !payload.data) {
    throw new Error(payload.error || `网申助手资料导出失败（${response.status}）`);
  }
  if (
    payload.data.actualValuesIncludedInResponse !== false
    || payload.data.candidateNameDisplayed !== false
    || payload.data.externalWritePerformed !== false
    || payload.data.finalSubmitEnabled !== false
    || payload.data.format !== "OpenJobAutofillProfileBackup"
    || payload.data.upstream?.license !== "MIT"
    || !/^D:\\/i.test(payload.data.localPath)
  ) {
    throw new Error("网申助手资料没有写入受控的 D 盘本机目录");
  }
  return payload.data;
}
