import type {
  CandidateContributionHypothesis,
  CandidateContributionHypothesisWorkspace,
  CandidateHypothesisLearningTask,
} from "./api";

export interface CandidateContributionDemoOpportunity {
  id: string;
  company: string;
  title: string;
}

const SOURCE_FINGERPRINT = "4d6f6e4bdf29358115f0d78579cd9e75f5cc68b3b6d97ac52c7a19ff72ac1f40";
const TRIGGER_HASH = "8b243d17dcbf8188151a325b6f88edb8617bbb689708a5f4c0f741ca24161f78";
const CREATED_AT = "2026-08-01T02:30:00+00:00";

function hypothesis(
  opportunity: CandidateContributionDemoOpportunity,
  suffix: string,
  values: Partial<CandidateContributionHypothesis>,
): CandidateContributionHypothesis {
  return {
    hypothesis_id: `demo_contribution_${opportunity.id}_${suffix}`,
    profile_id: "primary",
    opportunity_id: opportunity.id,
    source_evidence_id: "candidate_evidence_shared_paper_001",
    source_claim_ids: ["candidate_claim_shared_method", "candidate_claim_shared_evaluation"],
    source_fingerprint: SOURCE_FINGERPRINT,
    trigger_kind: "jd",
    trigger_reference: `job:${opportunity.id}`,
    trigger_text_hash: TRIGGER_HASH,
    title: `时序异常检测论文 × ${opportunity.title}`,
    hypothesis_text: "",
    inference_basis: [
      {
        kind: "candidate_claims",
        referenceIds: ["candidate_claim_shared_method", "candidate_claim_shared_evaluation"],
        sourceEvidenceId: "candidate_evidence_shared_paper_001",
        sourceStatus: "user_confirmed",
      },
      {
        kind: "job_requirements",
        referenceIds: [`requirement_${opportunity.id}_01`, `requirement_${opportunity.id}_02`],
        opportunityId: opportunity.id,
      },
      {
        kind: "positioning_inference",
        matchedTerms: ["异常检测", "时序数据", "工程验证"],
        primaryFocus: `围绕 ${opportunity.company} 的 ${opportunity.title} 要求组织已确认事实`,
        notCandidateFact: true,
      },
    ],
    confidence: 68,
    follow_up_points: [],
    review_topics: [],
    minimal_verification_tasks: [],
    status: "draft",
    use_scopes: [],
    revision: 1,
    created_by: "codex",
    confirmed_by: "",
    rejection_reason: "",
    created_at: CREATED_AT,
    updated_at: CREATED_AT,
    confirmed_at: "",
    rejected_at: "",
    hypothesisIsCandidateFact: false,
    allowedWhileUnconfirmed: ["learning", "memory_prompt"],
    copyPolicy: {
      hypothesisIsCandidateFact: false,
      copyOnlyBoundConfirmedClaims: true,
    },
    ...values,
  };
}

export function candidateContributionHypothesisWorkspaceDemo(
  opportunity: CandidateContributionDemoOpportunity,
): CandidateContributionHypothesisWorkspace {
  const algorithmRole = /算法|模型|机器|AI|ai|research/i.test(opportunity.title);
  const primaryFocus = algorithmRole
    ? "可以优先回忆本人如何设计时序窗口、选择基线并解释误报与漏报；具体指标仍以绑定声明为准。"
    : "可以优先回忆本人如何把异常检测方案接入业务链路、处理数据质量与上线验证；具体分工仍以绑定声明为准。";
  const reviewHypothesis = hypothesis(opportunity, "paper", {
    hypothesis_text: primaryFocus,
    confidence: algorithmRole ? 78 : 69,
    follow_up_points: algorithmRole
      ? ["为什么选择这个时序窗口与损失函数？", "误报率变化如何影响最终方案选择？"]
      : ["如何处理线上数据漂移与告警噪声？", "从实验原型到业务接入，本人的边界是什么？"],
    review_topics: ["重新核对消融实验表格与评价口径", "复述本人分工、关键取舍和局限"],
    minimal_verification_tasks: ["找到论文方法段和实验表中的对应锚点", "用自己的话录入一次完整方案复述"],
    status: "needs_review",
    revision: 2,
    updated_at: "2026-08-01T03:10:00+00:00",
  });
  const projectHypothesis = hypothesis(opportunity, "project", {
    source_evidence_id: "candidate_evidence_shared_project_002",
    source_claim_ids: ["candidate_claim_project_pipeline", "candidate_claim_project_test"],
    title: `设备预测维护项目 × ${opportunity.title}`,
    hypothesis_text: algorithmRole
      ? "可围绕特征构造、离线验证和模型误差分析组织项目讲述，但还需本人核对实际负责范围。"
      : "可围绕数据链路、异常降级和现场验证组织项目讲述，但还需本人核对实际负责范围。",
    confidence: algorithmRole ? 64 : 76,
    follow_up_points: ["遇到过哪次失败，如何定位？", "哪些模块由本人完成，哪些来自团队？"],
    review_topics: ["数据链路图与故障降级流程", "上线前后的验证记录"],
    minimal_verification_tasks: ["找回一项可复查的实现或测试记录"],
  });
  const confirmedHypothesis = hypothesis(opportunity, "confirmed", {
    source_evidence_id: "candidate_evidence_shared_project_003",
    source_claim_ids: ["candidate_claim_project_metric"],
    title: `质量分析工具 × ${opportunity.title}`,
    hypothesis_text: "可用已确认的质量分析工具经历说明问题拆解和验证方法；岗位化表述本身仍不是新的候选人事实。",
    confidence: 84,
    follow_up_points: ["指标口径如何定义并复核？"],
    review_topics: ["准备指标口径的简短解释"],
    minimal_verification_tasks: ["复查绑定声明与原始记录的一致性"],
    status: "confirmed",
    use_scopes: ["analysis", "interview"],
    revision: 3,
    confirmed_by: "user",
    confirmed_at: "2026-08-01T03:20:00+00:00",
    updated_at: "2026-08-01T03:20:00+00:00",
  });
  const learningTasks: CandidateHypothesisLearningTask[] = [
    ...reviewHypothesis.review_topics.map((content, index) => ({
      task_id: `demo_learning_${opportunity.id}_review_${index}`,
      hypothesis_id: reviewHypothesis.hypothesis_id,
      task_kind: "review_checklist" as const,
      content,
      source_fingerprint: SOURCE_FINGERPRINT,
      status: "pending" as const,
      revision: 1,
      completion_evidence: "",
      created_at: CREATED_AT,
      updated_at: CREATED_AT,
      completed_at: "",
    })),
    ...reviewHypothesis.follow_up_points.map((content, index) => ({
      task_id: `demo_learning_${opportunity.id}_question_${index}`,
      hypothesis_id: reviewHypothesis.hypothesis_id,
      task_kind: "deep_dive_question" as const,
      content,
      source_fingerprint: SOURCE_FINGERPRINT,
      status: "pending" as const,
      revision: 1,
      completion_evidence: "",
      created_at: CREATED_AT,
      updated_at: CREATED_AT,
      completed_at: "",
    })),
    ...reviewHypothesis.minimal_verification_tasks.map((content, index) => ({
      task_id: `demo_learning_${opportunity.id}_verify_${index}`,
      hypothesis_id: reviewHypothesis.hypothesis_id,
      task_kind: "minimal_verification" as const,
      content,
      source_fingerprint: SOURCE_FINGERPRINT,
      status: "pending" as const,
      revision: 1,
      completion_evidence: "",
      created_at: CREATED_AT,
      updated_at: CREATED_AT,
      completed_at: "",
    })),
  ];
  return {
    contractVersion: "candidate_contribution_hypothesis_learning_v1",
    opportunityId: opportunity.id,
    hypotheses: [reviewHypothesis, projectHypothesis, confirmedHypothesis],
    learningTasks,
    completionPolicy: "完成状态只能来自本人操作和本人提供的练习或核对证据。",
    externalWritePerformed: false,
  };
}
