from __future__ import annotations

from dataclasses import asdict, dataclass, field
from hashlib import sha256
import json
from typing import Any

from .career_models import utc_now_iso


INTERVIEW_SESSION_MODES = frozenset(
    {"user_practice", "hr_assessment", "ai_demonstration"}
)
INTERVIEW_SESSION_PURPOSES = frozenset({"practice", "actual_interview"})
INTERVIEW_SESSION_STATUSES = frozenset(
    {"draft", "active", "paused", "completed", "cancelled"}
)
INTERVIEW_ROUND_TYPES = frozenset(
    {
        "hr_screen",
        "technical",
        "project_deep_dive",
        "manager",
        "pressure",
        "final",
        "written_test",
        "comprehensive",
    }
)
INTERVIEW_DIFFICULTIES = frozenset({"introductory", "normal", "hard", "pressure"})
INTERVIEW_REASONER_PROVIDERS = frozenset({"deepseek", "zhipu", "codex"})
INTERVIEW_TURN_SPEAKERS = frozenset(
    {"user_candidate", "ai_candidate", "interviewer"}
)

# Models propose every component score, but the local service owns the weights
# and the final total. This prevents a provider from silently changing the
# evaluation policy by returning a persuasive-looking total.
INTERVIEW_SCORE_WEIGHTS: dict[str, int] = {
    "relevance": 20,
    "structure": 15,
    "technical_accuracy": 25,
    "evidence_quality": 20,
    "clarity": 10,
    "honesty": 10,
}


def _clean_strings(values: list[object]) -> list[str]:
    return list(dict.fromkeys(str(value).strip() for value in values if str(value).strip()))


def _require_identifier(value: str, label: str) -> None:
    if not value.strip():
        raise ValueError(f"{label}不能为空")
    if len(value) > 160:
        raise ValueError(f"{label}过长")


def _require_fingerprint(value: str, label: str) -> None:
    if len(value.strip()) != 64:
        raise ValueError(f"{label}必须是64位语义指纹")


def _json_hash(payload: object) -> str:
    material = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return sha256(material.encode("utf-8")).hexdigest()


def calculate_interview_score(dimension_scores: dict[str, int]) -> int:
    if set(dimension_scores) != set(INTERVIEW_SCORE_WEIGHTS):
        missing = sorted(set(INTERVIEW_SCORE_WEIGHTS) - set(dimension_scores))
        extra = sorted(set(dimension_scores) - set(INTERVIEW_SCORE_WEIGHTS))
        details = []
        if missing:
            details.append("缺少：" + "、".join(missing))
        if extra:
            details.append("未知：" + "、".join(extra))
        raise ValueError("面试评分维度不完整（" + "；".join(details) + "）")
    for name, value in dimension_scores.items():
        if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 100:
            raise ValueError(f"面试评分维度{name}必须是0到100之间的整数")
    return round(
        sum(
            dimension_scores[name] * weight
            for name, weight in INTERVIEW_SCORE_WEIGHTS.items()
        )
        / 100
    )


@dataclass(frozen=True, slots=True)
class InterviewReasonerSelection:
    provider: str
    model: str

    def validate(self) -> None:
        if self.provider not in INTERVIEW_REASONER_PROVIDERS:
            raise ValueError("面试推理器必须是deepseek、zhipu或codex")
        if not self.model.strip():
            raise ValueError("面试推理器模型名称不能为空")
        if len(self.model) > 160:
            raise ValueError("面试推理器模型名称过长")

    def to_dict(self) -> dict[str, str]:
        self.validate()
        return asdict(self)

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "InterviewReasonerSelection":
        selection = cls(
            provider=str(payload.get("provider", "")).strip(),
            model=str(payload.get("model", "")).strip(),
        )
        selection.validate()
        return selection


@dataclass(frozen=True, slots=True)
class InterviewContextBindings:
    interview_evidence_fingerprint: str
    opportunity_source_fingerprint: str
    requirements_fingerprint: str
    research_evidence_fingerprint: str
    assessment_fingerprint: str
    stage_baseline: str = ""
    contract_version: str = "1.0"

    def validate(self) -> None:
        _require_fingerprint(
            self.interview_evidence_fingerprint,
            "面试用途候选人证据指纹",
        )
        _require_fingerprint(self.opportunity_source_fingerprint, "岗位来源指纹")
        _require_fingerprint(self.requirements_fingerprint, "岗位要求指纹")
        _require_fingerprint(self.research_evidence_fingerprint, "公司研究指纹")
        _require_fingerprint(self.assessment_fingerprint, "岗位评估指纹")
        if not self.contract_version.strip():
            raise ValueError("面试上下文合同版本不能为空")

    def fingerprint(self) -> str:
        self.validate()
        return _json_hash(asdict(self))

    def to_dict(self) -> dict[str, str]:
        self.validate()
        return {**asdict(self), "fingerprint": self.fingerprint()}

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "InterviewContextBindings":
        bindings = cls(
            interview_evidence_fingerprint=str(
                payload.get("interview_evidence_fingerprint", "")
            ),
            opportunity_source_fingerprint=str(
                payload.get("opportunity_source_fingerprint", "")
            ),
            requirements_fingerprint=str(payload.get("requirements_fingerprint", "")),
            research_evidence_fingerprint=str(
                payload.get("research_evidence_fingerprint", "")
            ),
            assessment_fingerprint=str(payload.get("assessment_fingerprint", "")),
            stage_baseline=str(payload.get("stage_baseline", "")),
            contract_version=str(payload.get("contract_version", "1.0")),
        )
        bindings.validate()
        supplied = str(payload.get("fingerprint", "")).strip()
        if supplied and supplied != bindings.fingerprint():
            raise ValueError("面试上下文绑定指纹与字段不一致")
        return bindings


@dataclass(frozen=True, slots=True)
class InterviewSession:
    session_id: str
    opportunity_id: str
    mode: str
    session_purpose: str
    round_type: str
    difficulty: str
    question_count: int
    interviewer_reasoner: InterviewReasonerSelection
    candidate_reasoner: InterviewReasonerSelection
    evaluator_reasoner: InterviewReasonerSelection
    context_bindings: InterviewContextBindings
    status: str = "draft"
    current_ordinal: int = 0
    revision: int = 1
    created_at: str = field(default_factory=utc_now_iso)
    updated_at: str = field(default_factory=utc_now_iso)
    completed_at: str = ""

    def validate(self) -> None:
        _require_identifier(self.session_id, "面试会话标识")
        _require_identifier(self.opportunity_id, "岗位标识")
        if self.mode not in INTERVIEW_SESSION_MODES:
            raise ValueError("面试会话模式无效")
        if self.session_purpose not in INTERVIEW_SESSION_PURPOSES:
            raise ValueError("面试会话用途无效")
        if self.round_type not in INTERVIEW_ROUND_TYPES:
            raise ValueError("面试轮次类型无效")
        if self.difficulty not in INTERVIEW_DIFFICULTIES:
            raise ValueError("面试难度无效")
        if self.status not in INTERVIEW_SESSION_STATUSES:
            raise ValueError("面试会话状态无效")
        if not 1 <= self.question_count <= 20:
            raise ValueError("面试题目数量必须在1到20之间")
        if not 0 <= self.current_ordinal <= self.question_count:
            raise ValueError("面试当前题号无效")
        if self.revision < 1:
            raise ValueError("面试会话版本必须大于0")
        self.interviewer_reasoner.validate()
        self.candidate_reasoner.validate()
        self.evaluator_reasoner.validate()
        self.context_bindings.validate()
        if self.status == "completed" and not self.completed_at.strip():
            raise ValueError("已完成面试会话必须记录完成时间")

    def to_dict(self) -> dict[str, Any]:
        self.validate()
        payload = asdict(self)
        payload["interviewer_reasoner"] = self.interviewer_reasoner.to_dict()
        payload["candidate_reasoner"] = self.candidate_reasoner.to_dict()
        payload["evaluator_reasoner"] = self.evaluator_reasoner.to_dict()
        payload["context_bindings"] = self.context_bindings.to_dict()
        return payload

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "InterviewSession":
        values = {
            name: payload[name]
            for name in cls.__dataclass_fields__
            if name in payload
        }
        values["interviewer_reasoner"] = InterviewReasonerSelection.from_dict(
            dict(values.get("interviewer_reasoner", {}))
        )
        values["candidate_reasoner"] = InterviewReasonerSelection.from_dict(
            dict(values.get("candidate_reasoner", {}))
        )
        values["evaluator_reasoner"] = InterviewReasonerSelection.from_dict(
            dict(values.get("evaluator_reasoner", {}))
        )
        values["context_bindings"] = InterviewContextBindings.from_dict(
            dict(values.get("context_bindings", {}))
        )
        session = cls(**values)
        session.validate()
        return session


@dataclass(frozen=True, slots=True)
class InterviewQuestion:
    question_id: str
    session_id: str
    ordinal: int
    question_type: str
    question_text: str
    difficulty: str
    competency_tags: list[str] = field(default_factory=list)
    requirement_refs: list[str] = field(default_factory=list)
    candidate_claim_refs: list[str] = field(default_factory=list)
    research_evidence_refs: list[str] = field(default_factory=list)
    rubric: dict[str, Any] = field(default_factory=dict)
    expected_minutes: int = 3
    parent_question_id: str = ""
    created_by: str = "system"
    created_at: str = field(default_factory=utc_now_iso)

    def validate(self) -> None:
        _require_identifier(self.question_id, "面试题目标识")
        _require_identifier(self.session_id, "面试会话标识")
        if self.ordinal < 1:
            raise ValueError("面试题号必须大于0")
        if not self.question_type.strip():
            raise ValueError("面试题型不能为空")
        if not self.question_text.strip():
            raise ValueError("面试问题不能为空")
        if len(self.question_text) > 4000:
            raise ValueError("面试问题过长")
        if self.difficulty not in INTERVIEW_DIFFICULTIES:
            raise ValueError("面试问题难度无效")
        if not 1 <= self.expected_minutes <= 60:
            raise ValueError("建议答题时间必须在1到60分钟之间")
        if not isinstance(self.rubric, dict) or not self.rubric:
            raise ValueError("面试问题必须包含隐藏评分标准")
        if not self.created_by.strip():
            raise ValueError("面试问题必须记录创建者")

    def to_dict(self) -> dict[str, Any]:
        self.validate()
        payload = asdict(self)
        for key in (
            "competency_tags",
            "requirement_refs",
            "candidate_claim_refs",
            "research_evidence_refs",
        ):
            payload[key] = _clean_strings(list(payload[key]))
        return payload

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "InterviewQuestion":
        values = {
            name: payload[name]
            for name in cls.__dataclass_fields__
            if name in payload
        }
        question = cls(**values)
        question.validate()
        return question


@dataclass(frozen=True, slots=True)
class InterviewTurn:
    turn_id: str
    session_id: str
    question_id: str
    sequence: int
    speaker: str
    content: str
    used_claim_ids: list[str] = field(default_factory=list)
    used_requirement_ids: list[str] = field(default_factory=list)
    used_research_evidence_ids: list[str] = field(default_factory=list)
    provider: str = "user"
    model: str = ""
    content_hash: str = ""
    created_at: str = field(default_factory=utc_now_iso)

    def validate(self) -> None:
        _require_identifier(self.turn_id, "面试回答标识")
        _require_identifier(self.session_id, "面试会话标识")
        _require_identifier(self.question_id, "面试题目标识")
        if self.sequence < 1:
            raise ValueError("面试对话序号必须大于0")
        if self.speaker not in INTERVIEW_TURN_SPEAKERS:
            raise ValueError("面试对话角色无效")
        if not self.content.strip():
            raise ValueError("面试回答不能为空")
        if len(self.content) > 20_000:
            raise ValueError("面试回答不能超过20000字")
        expected_hash = sha256(self.content.strip().encode("utf-8")).hexdigest()
        if self.content_hash and self.content_hash != expected_hash:
            raise ValueError("面试回答内容哈希不一致")

    def to_dict(self) -> dict[str, Any]:
        self.validate()
        payload = asdict(self)
        payload["used_claim_ids"] = _clean_strings(self.used_claim_ids)
        payload["used_requirement_ids"] = _clean_strings(
            self.used_requirement_ids
        )
        payload["used_research_evidence_ids"] = _clean_strings(
            self.used_research_evidence_ids
        )
        payload["content_hash"] = sha256(
            self.content.strip().encode("utf-8")
        ).hexdigest()
        return payload

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "InterviewTurn":
        values = {
            name: payload[name]
            for name in cls.__dataclass_fields__
            if name in payload
        }
        turn = cls(**values)
        turn.validate()
        return turn


@dataclass(frozen=True, slots=True)
class InterviewEvaluation:
    evaluation_id: str
    session_id: str
    question_id: str
    answer_turn_id: str
    dimension_scores: dict[str, int]
    total_score: int
    strengths: list[str] = field(default_factory=list)
    weaknesses: list[str] = field(default_factory=list)
    missing_points: list[str] = field(default_factory=list)
    evidence_findings: list[dict[str, Any]] = field(default_factory=list)
    pending_confirmation_claims: list[str] = field(default_factory=list)
    improved_answer: str = ""
    improved_answer_claim_ids: list[str] = field(default_factory=list)
    coaching_actions: list[str] = field(default_factory=list)
    follow_up_question: str = ""
    provider: str = ""
    model: str = ""
    context_fingerprint: str = ""
    created_at: str = field(default_factory=utc_now_iso)

    def validate(self) -> None:
        _require_identifier(self.evaluation_id, "面试评分标识")
        _require_identifier(self.session_id, "面试会话标识")
        _require_identifier(self.question_id, "面试题目标识")
        _require_identifier(self.answer_turn_id, "面试回答标识")
        expected_total = calculate_interview_score(self.dimension_scores)
        if self.total_score != expected_total:
            raise ValueError("面试总分必须由本地六维权重重新计算")
        if self.context_fingerprint:
            _require_fingerprint(self.context_fingerprint, "面试评分上下文指纹")
        if len(self.improved_answer) > 20_000:
            raise ValueError("面试改进回答不能超过20000字")
        if not isinstance(self.evidence_findings, list):
            raise ValueError("事实核对结果必须是列表")

    def to_dict(self) -> dict[str, Any]:
        self.validate()
        payload = asdict(self)
        for key in (
            "strengths",
            "weaknesses",
            "missing_points",
            "pending_confirmation_claims",
            "improved_answer_claim_ids",
            "coaching_actions",
        ):
            payload[key] = _clean_strings(list(payload[key]))
        return payload

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "InterviewEvaluation":
        values = {
            name: payload[name]
            for name in cls.__dataclass_fields__
            if name in payload
        }
        values["dimension_scores"] = {
            str(name): value
            for name, value in dict(values.get("dimension_scores", {})).items()
        }
        evaluation = cls(**values)
        evaluation.validate()
        return evaluation


@dataclass(frozen=True, slots=True)
class InterviewSessionReport:
    report_id: str
    session_id: str
    evaluations_fingerprint: str
    average_score: int
    dimension_averages: dict[str, int]
    summary: str
    strongest_dimensions: list[str] = field(default_factory=list)
    weakest_dimensions: list[str] = field(default_factory=list)
    recurring_issues: list[str] = field(default_factory=list)
    pending_confirmation_claims: list[str] = field(default_factory=list)
    preparation_plan: list[str] = field(default_factory=list)
    readiness: str = ""
    report_type: str = "candidate_coaching"
    requirement_coverage: dict[str, Any] = field(default_factory=dict)
    evidence_gaps: list[str] = field(default_factory=list)
    contradictions: list[str] = field(default_factory=list)
    pending_verification: list[str] = field(default_factory=list)
    suggested_next_checks: list[str] = field(default_factory=list)
    compliance_warnings: list[str] = field(default_factory=list)
    human_decision_required: bool = False
    automated_hiring_decision: bool = False
    recommendation: str = ""
    provider: str = ""
    model: str = ""
    context_fingerprint: str = ""
    created_at: str = field(default_factory=utc_now_iso)

    def validate(self) -> None:
        _require_identifier(self.report_id, "面试复盘标识")
        _require_identifier(self.session_id, "面试会话标识")
        _require_fingerprint(self.evaluations_fingerprint, "面试评分集合指纹")
        if not 0 <= self.average_score <= 100:
            raise ValueError("面试平均分必须在0到100之间")
        if set(self.dimension_averages) != set(INTERVIEW_SCORE_WEIGHTS):
            raise ValueError("面试复盘维度平均分不完整")
        if any(
            isinstance(value, bool)
            or not isinstance(value, int)
            or not 0 <= value <= 100
            for value in self.dimension_averages.values()
        ):
            raise ValueError("面试复盘维度平均分无效")
        if not self.summary.strip():
            raise ValueError("面试复盘摘要不能为空")
        if self.report_type not in {"candidate_coaching", "hr_assessment"}:
            raise ValueError("面试报告类型无效")
        if not isinstance(self.requirement_coverage, dict):
            raise ValueError("岗位要求覆盖结果必须是对象")
        if self.automated_hiring_decision:
            raise ValueError("面试实验室禁止生成自动录用或淘汰决策")
        if self.report_type == "hr_assessment":
            if not self.human_decision_required:
                raise ValueError("企业人才评估必须由人工完成最终决策")
            if self.recommendation != "needs_human_review":
                raise ValueError("企业人才评估只能建议人工复核")
            if self.readiness:
                raise ValueError("企业人才评估不得复用求职者训练就绪度")
        if self.context_fingerprint:
            _require_fingerprint(self.context_fingerprint, "面试复盘上下文指纹")

    def to_dict(self) -> dict[str, Any]:
        self.validate()
        payload = asdict(self)
        for key in (
            "strongest_dimensions",
            "weakest_dimensions",
            "recurring_issues",
            "pending_confirmation_claims",
            "preparation_plan",
            "evidence_gaps",
            "contradictions",
            "pending_verification",
            "suggested_next_checks",
            "compliance_warnings",
        ):
            payload[key] = _clean_strings(list(payload[key]))
        return payload

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "InterviewSessionReport":
        values = {
            name: payload[name]
            for name in cls.__dataclass_fields__
            if name in payload
        }
        values["dimension_averages"] = {
            str(name): value
            for name, value in dict(values.get("dimension_averages", {})).items()
        }
        report = cls(**values)
        report.validate()
        return report


def evaluations_fingerprint(evaluations: list[InterviewEvaluation]) -> str:
    semantic = []
    for item in sorted(evaluations, key=lambda value: value.answer_turn_id):
        payload = item.to_dict()
        payload.pop("created_at", None)
        semantic.append(payload)
    return _json_hash(semantic)
