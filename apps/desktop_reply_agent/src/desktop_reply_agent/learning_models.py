from __future__ import annotations

from dataclasses import asdict, dataclass, field
from hashlib import sha256
import json
from typing import Any

from .career_models import utc_now_iso


LEARNING_PLAN_STATUSES = frozenset({"draft", "active", "completed", "cancelled"})
LEARNING_GAP_TYPES = frozenset({"skill", "interview_behavior", "constraint"})
LEARNING_COVERAGE_STATES = frozenset(
    {
        "missing_claim",
        "confirmed_claim",
        "needs_validation",
        "practice_weak",
        "practice_strong",
        "not_tested",
        "constraint",
    }
)
LEARNING_TASK_TYPES = frozenset({"study", "implementation", "mock_interview", "review"})
LEARNING_TASK_STATUSES = frozenset(
    {"draft", "active", "evidence_ready", "completed", "cancelled"}
)
LEARNING_ATTEMPT_RESULTS = frozenset({"needs_practice", "evidence_ready"})
LEARNING_POLICY_VERSION = "1.1"


def semantic_fingerprint(value: object) -> str:
    material = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return sha256(material.encode("utf-8")).hexdigest()


def _identifier(value: str, label: str) -> str:
    normalized = value.strip()
    if not normalized:
        raise ValueError(f"{label}不能为空")
    if len(normalized) > 160:
        raise ValueError(f"{label}过长")
    return normalized


def _strings(values: list[object]) -> list[str]:
    return list(dict.fromkeys(str(value).strip() for value in values if str(value).strip()))


def _score(value: int | None, label: str) -> None:
    if value is None:
        return
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 100:
        raise ValueError(f"{label}必须是0到100之间的整数或未知")


@dataclass(frozen=True, slots=True)
class LearningPlan:
    plan_id: str
    profile_id: str
    opportunity_id: str
    source_session_ids: list[str]
    status: str
    input_fingerprint: str
    policy_version: str
    weekly_minutes: int
    duration_days: int
    revision: int
    created_by: str
    created_at: str = field(default_factory=utc_now_iso)
    updated_at: str = field(default_factory=utc_now_iso)
    activated_at: str = ""
    completed_at: str = ""

    def validate(self) -> None:
        _identifier(self.plan_id, "学习计划标识")
        _identifier(self.profile_id, "候选人画像标识")
        if len(self.opportunity_id) > 160:
            raise ValueError("岗位标识过长")
        if self.status not in LEARNING_PLAN_STATUSES:
            raise ValueError("学习计划状态无效")
        if len(self.input_fingerprint.strip()) != 64:
            raise ValueError("学习计划输入指纹必须是64位")
        if not self.policy_version.strip():
            raise ValueError("学习计划策略版本不能为空")
        if isinstance(self.weekly_minutes, bool) or not isinstance(self.weekly_minutes, int):
            raise ValueError("每周学习时间必须是整数")
        if not 30 <= self.weekly_minutes <= 10_080:
            raise ValueError("每周学习时间必须在30到10080分钟之间")
        if isinstance(self.duration_days, bool) or not isinstance(self.duration_days, int):
            raise ValueError("学习计划周期必须是整数")
        if not 1 <= self.duration_days <= 365:
            raise ValueError("学习计划周期必须在1到365天之间")
        if isinstance(self.revision, bool) or not isinstance(self.revision, int) or self.revision < 1:
            raise ValueError("学习计划版本必须大于0")
        if self.status == "active" and not self.activated_at.strip():
            raise ValueError("已激活计划必须记录激活时间")
        if self.status == "completed" and not self.completed_at.strip():
            raise ValueError("已完成计划必须记录完成时间")
        _identifier(self.created_by, "学习计划创建者")

    def to_dict(self) -> dict[str, Any]:
        self.validate()
        payload = asdict(self)
        payload["source_session_ids"] = _strings(self.source_session_ids)
        return payload

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "LearningPlan":
        values = {
            name: payload[name]
            for name in cls.__dataclass_fields__
            if name in payload
        }
        values["source_session_ids"] = _strings(
            list(values.get("source_session_ids", []))
        )
        plan = cls(**values)
        plan.validate()
        return plan


@dataclass(frozen=True, slots=True)
class LearningGap:
    gap_id: str
    plan_id: str
    canonical_name: str
    gap_type: str
    coverage_state: str
    priority_score: int
    learnability: str
    confidence: int
    requirement_refs: list[str] = field(default_factory=list)
    evaluation_refs: list[str] = field(default_factory=list)
    candidate_claim_refs: list[str] = field(default_factory=list)
    demand_score: int | None = None
    demand_job_count: int = 0
    demand_company_count: int = 0
    demand_job_frequency_score: int | None = None
    interview_deficit_score: int | None = None
    rationale_codes: list[str] = field(default_factory=list)
    created_at: str = field(default_factory=utc_now_iso)

    def validate(self) -> None:
        _identifier(self.gap_id, "学习缺口标识")
        _identifier(self.plan_id, "学习计划标识")
        _identifier(self.canonical_name, "学习缺口名称")
        if self.gap_type not in LEARNING_GAP_TYPES:
            raise ValueError("学习缺口类型无效")
        if self.coverage_state not in LEARNING_COVERAGE_STATES:
            raise ValueError("学习缺口覆盖状态无效")
        _score(self.priority_score, "学习缺口优先级")
        _score(self.confidence, "学习缺口置信度")
        _score(self.demand_score, "岗位需求强度")
        if self.demand_job_count < 0 or self.demand_company_count < 0:
            raise ValueError("岗位与公司覆盖数不能为负数")
        _score(self.demand_job_frequency_score, "岗位需求频次")
        _score(self.interview_deficit_score, "面试缺口分数")
        if self.learnability not in {"quick", "medium", "long", "constraint", "unknown"}:
            raise ValueError("学习难度无效")
        if self.gap_type == "constraint" and self.learnability != "constraint":
            raise ValueError("硬约束必须标记为constraint")
        if self.gap_type == "constraint" and self.coverage_state != "constraint":
            raise ValueError("硬约束不得伪装成可学习缺口")

    def to_dict(self) -> dict[str, Any]:
        self.validate()
        payload = asdict(self)
        for key in (
            "requirement_refs",
            "evaluation_refs",
            "candidate_claim_refs",
            "rationale_codes",
        ):
            payload[key] = _strings(list(payload[key]))
        return payload

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "LearningGap":
        values = {
            name: payload[name]
            for name in cls.__dataclass_fields__
            if name in payload
        }
        for key in (
            "requirement_refs",
            "evaluation_refs",
            "candidate_claim_refs",
            "rationale_codes",
        ):
            values[key] = _strings(list(values.get(key, [])))
        gap = cls(**values)
        gap.validate()
        return gap


@dataclass(frozen=True, slots=True)
class LearningTask:
    task_id: str
    plan_id: str
    gap_id: str
    task_type: str
    status: str
    title: str
    objective: str
    steps: list[str]
    success_criteria: list[str]
    estimated_minutes: int
    revision: int
    created_by: str
    created_at: str = field(default_factory=utc_now_iso)
    updated_at: str = field(default_factory=utc_now_iso)
    completed_at: str = ""

    def validate(self) -> None:
        _identifier(self.task_id, "学习任务标识")
        _identifier(self.plan_id, "学习计划标识")
        _identifier(self.gap_id, "学习缺口标识")
        if self.task_type not in LEARNING_TASK_TYPES:
            raise ValueError("学习任务类型无效")
        if self.status not in LEARNING_TASK_STATUSES:
            raise ValueError("学习任务状态无效")
        if not self.title.strip() or len(self.title) > 300:
            raise ValueError("学习任务标题不能为空且不能超过300字")
        if not self.objective.strip() or len(self.objective) > 3000:
            raise ValueError("学习任务目标不能为空且不能超过3000字")
        if not _strings(self.steps):
            raise ValueError("学习任务必须包含步骤")
        if not _strings(self.success_criteria):
            raise ValueError("学习任务必须包含验收标准")
        if isinstance(self.estimated_minutes, bool) or not isinstance(self.estimated_minutes, int):
            raise ValueError("学习任务预计时间必须是整数")
        if not 15 <= self.estimated_minutes <= 10_080:
            raise ValueError("学习任务预计时间必须在15到10080分钟之间")
        if isinstance(self.revision, bool) or not isinstance(self.revision, int) or self.revision < 1:
            raise ValueError("学习任务版本必须大于0")
        _identifier(self.created_by, "学习任务创建者")
        if self.status == "completed" and not self.completed_at.strip():
            raise ValueError("已完成任务必须记录完成时间")

    def to_dict(self) -> dict[str, Any]:
        self.validate()
        payload = asdict(self)
        payload["steps"] = _strings(self.steps)
        payload["success_criteria"] = _strings(self.success_criteria)
        return payload

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "LearningTask":
        values = {
            name: payload[name]
            for name in cls.__dataclass_fields__
            if name in payload
        }
        values["steps"] = _strings(list(values.get("steps", [])))
        values["success_criteria"] = _strings(
            list(values.get("success_criteria", []))
        )
        task = cls(**values)
        task.validate()
        return task


@dataclass(frozen=True, slots=True)
class LearningAttempt:
    attempt_id: str
    task_id: str
    source_session_id: str
    result: str
    content_hash: str
    created_by: str
    created_at: str = field(default_factory=utc_now_iso)

    def validate(self) -> None:
        _identifier(self.attempt_id, "学习尝试标识")
        _identifier(self.task_id, "学习任务标识")
        if self.source_session_id:
            _identifier(self.source_session_id, "来源面试会话标识")
        if self.result not in LEARNING_ATTEMPT_RESULTS:
            raise ValueError("学习尝试结果无效")
        if len(self.content_hash.strip()) != 64:
            raise ValueError("学习尝试内容哈希必须是64位")
        _identifier(self.created_by, "学习尝试创建者")

    def to_dict(self) -> dict[str, Any]:
        self.validate()
        return asdict(self)

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "LearningAttempt":
        values = {
            name: payload[name]
            for name in cls.__dataclass_fields__
            if name in payload
        }
        attempt = cls(**values)
        attempt.validate()
        return attempt
