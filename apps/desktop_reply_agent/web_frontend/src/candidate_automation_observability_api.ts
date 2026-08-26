export interface CandidateConversionStage {
  stage: string;
  opportunities: number;
  fromPreviousRate: number | null;
  comparableToPrevious: boolean;
  comparisonNote?: string;
}

export interface CandidateConversionWorkspace {
  generatedAt: string;
  eventCount: number;
  eventCounts: Record<string, number>;
  funnel: CandidateConversionStage[];
  dataCompleteness: {
    confirmedOutboundEvents: number;
    missingAttribution: Record<string, number>;
    complete: boolean;
  };
  recommendations: string[];
}

export interface CandidatePipelineWorkspace {
  generatedAt: string;
  serviceLevelsSeconds: {
    detectInbound: number;
    prepareDraft: number;
    readyToRespond: number;
  };
  lanes: {
    replyLane: {
      openCount: number;
      selectedReplyId: string;
      selectedKind: string;
    };
    readLane: {
      publicResearchMayContinue: boolean;
      localDraftingMayContinue: boolean;
      platformNavigationPaused: boolean;
      reason: string;
    };
    serialWriter: {
      singleWriter: boolean;
      action: string;
      reason: string;
      applicationAllowed: boolean;
      replyAllowed: boolean;
    };
  };
}

export interface CandidateGoldPathState {
  tracePassed: boolean;
  liveReady: boolean;
  blockers: string[];
  truthBoundary: string;
}

export interface CandidateGoldPathWorkspace {
  localFixture: CandidateGoldPathState;
  live: CandidateGoldPathState;
}

export interface CandidateAutomationObservabilityWorkspace {
  conversion: CandidateConversionWorkspace;
  pipelines: CandidatePipelineWorkspace;
  goldPath: CandidateGoldPathWorkspace;
}

function object(value: unknown, label: string): Record<string, unknown> {
  if (!value || typeof value !== "object" || Array.isArray(value)) {
    throw new Error(`${label}返回格式无效`);
  }
  return value as Record<string, unknown>;
}

function number(value: unknown, label: string): number {
  if (typeof value !== "number" || !Number.isFinite(value) || value < 0) {
    throw new Error(`${label}必须是非负数`);
  }
  return value;
}

function boolean(value: unknown, label: string): boolean {
  if (typeof value !== "boolean") throw new Error(`${label}必须是布尔值`);
  return value;
}

function text(value: unknown, label: string): string {
  if (typeof value !== "string") throw new Error(`${label}必须是字符串`);
  return value;
}

function strings(value: unknown, label: string): string[] {
  if (!Array.isArray(value) || value.some((item) => typeof item !== "string")) {
    throw new Error(`${label}必须是字符串数组`);
  }
  return [...value];
}

async function bootstrap(signal?: AbortSignal): Promise<void> {
  const response = await fetch("/api/session", {
    method: "GET",
    cache: "no-store",
    credentials: "same-origin",
    headers: { Accept: "application/json" },
    signal,
  });
  if (!response.ok) throw new Error("本地安全会话失效，请刷新页面后重试");
}

async function getData(path: string, signal?: AbortSignal): Promise<unknown> {
  const response = await fetch(path, {
    method: "GET",
    cache: "no-store",
    credentials: "same-origin",
    headers: { Accept: "application/json" },
    signal,
  });
  const payload = object(await response.json().catch(() => ({})), path);
  if (!response.ok || payload.data === undefined) {
    throw new Error(
      typeof payload.error === "string"
        ? payload.error
        : `候选人自动化状态读取失败（${response.status}）`,
    );
  }
  if (payload.externalWrite !== false) {
    throw new Error("候选人自动化可观测接口必须保持只读");
  }
  return payload.data;
}

function conversion(value: unknown): CandidateConversionWorkspace {
  const item = object(value, "转化归因");
  const completeness = object(item.dataCompleteness, "归因完整度");
  const missing = object(completeness.missingAttribution, "缺失归因");
  if (!Array.isArray(item.funnel)) throw new Error("转化漏斗必须是数组");
  return {
    generatedAt: text(item.generatedAt, "generatedAt"),
    eventCount: number(item.eventCount, "eventCount"),
    eventCounts: Object.fromEntries(
      Object.entries(object(item.eventCounts, "eventCounts")).map(([key, count]) => [
        key,
        number(count, `eventCounts.${key}`),
      ]),
    ),
    funnel: item.funnel.map((raw) => {
      const stage = object(raw, "漏斗阶段");
      const rate = stage.fromPreviousRate;
      if (rate !== null && typeof rate !== "number") {
        throw new Error("漏斗转化率格式无效");
      }
      return {
        stage: text(stage.stage, "stage"),
        opportunities: number(stage.opportunities, "opportunities"),
        fromPreviousRate: rate as number | null,
        comparableToPrevious: boolean(
          stage.comparableToPrevious,
          "comparableToPrevious",
        ),
        comparisonNote:
          typeof stage.comparisonNote === "string" ? stage.comparisonNote : undefined,
      };
    }),
    dataCompleteness: {
      confirmedOutboundEvents: number(
        completeness.confirmedOutboundEvents,
        "confirmedOutboundEvents",
      ),
      missingAttribution: Object.fromEntries(
        Object.entries(missing).map(([key, count]) => [
          key,
          number(count, `missingAttribution.${key}`),
        ]),
      ),
      complete: boolean(completeness.complete, "complete"),
    },
    recommendations: strings(item.recommendations, "recommendations"),
  };
}

function pipelines(value: unknown): CandidatePipelineWorkspace {
  const item = object(value, "流水线");
  const levels = object(item.serviceLevelsSeconds, "响应目标");
  const lanes = object(item.lanes, "流水线通道");
  const reply = object(lanes.replyLane, "回复通道");
  const read = object(lanes.readLane, "只读通道");
  const writer = object(lanes.serialWriter, "串行写入器");
  return {
    generatedAt: text(item.generatedAt, "generatedAt"),
    serviceLevelsSeconds: {
      detectInbound: number(levels.detectInbound, "detectInbound"),
      prepareDraft: number(levels.prepareDraft, "prepareDraft"),
      readyToRespond: number(levels.readyToRespond, "readyToRespond"),
    },
    lanes: {
      replyLane: {
        openCount: number(reply.openCount, "openCount"),
        selectedReplyId: text(reply.selectedReplyId, "selectedReplyId"),
        selectedKind: text(reply.selectedKind, "selectedKind"),
      },
      readLane: {
        publicResearchMayContinue: boolean(
          read.publicResearchMayContinue,
          "publicResearchMayContinue",
        ),
        localDraftingMayContinue: boolean(
          read.localDraftingMayContinue,
          "localDraftingMayContinue",
        ),
        platformNavigationPaused: boolean(
          read.platformNavigationPaused,
          "platformNavigationPaused",
        ),
        reason: text(read.reason, "reason"),
      },
      serialWriter: {
        singleWriter: boolean(writer.singleWriter, "singleWriter"),
        action: text(writer.action, "action"),
        reason: text(writer.reason, "reason"),
        applicationAllowed: boolean(writer.applicationAllowed, "applicationAllowed"),
        replyAllowed: boolean(writer.replyAllowed, "replyAllowed"),
      },
    },
  };
}

function goldState(value: unknown, label: string): CandidateGoldPathState {
  const item = object(value, label);
  return {
    tracePassed: boolean(item.tracePassed, `${label}.tracePassed`),
    liveReady: boolean(item.liveReady, `${label}.liveReady`),
    blockers: strings(item.blockers, `${label}.blockers`),
    truthBoundary: text(item.truthBoundary, `${label}.truthBoundary`),
  };
}

function goldPath(value: unknown): CandidateGoldPathWorkspace {
  const item = object(value, "黄金路径");
  return {
    localFixture: goldState(item.localFixture, "localFixture"),
    live: goldState(item.live, "live"),
  };
}

export async function loadCandidateAutomationObservability(
  signal?: AbortSignal,
): Promise<CandidateAutomationObservabilityWorkspace> {
  await bootstrap(signal);
  const [conversionValue, pipelineValue, goldValue] = await Promise.all([
    getData("/api/candidate-conversion/workspace", signal),
    getData("/api/candidate-automation/pipelines", signal),
    getData("/api/candidate-automation/gold-path", signal),
  ]);
  return {
    conversion: conversion(conversionValue),
    pipelines: pipelines(pipelineValue),
    goldPath: goldPath(goldValue),
  };
}
