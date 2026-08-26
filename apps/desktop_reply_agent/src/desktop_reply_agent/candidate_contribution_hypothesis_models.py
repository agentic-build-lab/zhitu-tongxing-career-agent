from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from hashlib import sha256
import json
import re
from typing import Any


CONTRIBUTION_HYPOTHESIS_STATUSES = frozenset(
    {"draft", "needs_review", "confirmed", "rejected"}
)
CONTRIBUTION_HYPOTHESIS_TRIGGER_KINDS = frozenset(
    {"jd", "hr_question", "interview_direction"}
)
CONTRIBUTION_HYPOTHESIS_USE_SCOPES = frozenset(
    {"analysis", "resume", "recruiter_chat", "interview"}
)
HYPOTHESIS_LEARNING_TASK_KINDS = frozenset(
    {"review_checklist", "deep_dive_question", "minimal_verification"}
)
HYPOTHESIS_LEARNING_TASK_STATUSES = frozenset(
    {"pending", "completed", "dismissed"}
)
CONTRIBUTION_HYPOTHESIS_EVENT_ACTIONS = frozenset(
    {
        "generated",
        "edited",
        "marked_needs_review",
        "confirmed_with_use_scopes",
        "rejected",
        "learning_task_completed",
    }
)
_IDENTIFIER_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,159}$")
_SHA256_PATTERN = re.compile(r"^[0-9a-f]{64}$")
_PRIVATE_LOCATOR_PATTERN = re.compile(
    r"(?i)(?:[a-z]:[\\/]|\\\\[^\\\s]+[\\/]|(?:file|local):/{0,2}|"
    r"/(?:home|users|private|tmp|var|etc)/|"
    r"(?:token|api[_-]?key|secret|password)\s*=\s*[^\s&]+)"
)


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def semantic_fingerprint(payload: object) -> str:
    material = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return sha256(material.encode("utf-8")).hexdigest()


def _require_identifier(value: str, label: str) -> str:
    normalized = value.strip()
    if not _IDENTIFIER_PATTERN.fullmatch(normalized):
        raise ValueError(f"{label}必须是长度不超过160的安全标识")
    return normalized


def _require_text(value: str, label: str, maximum: int) -> str:
    normalized = value.strip()
    if not normalized or len(normalized) > maximum:
        raise ValueError(f"{label}不能为空且不能超过{maximum}个字符")
    if any(character in normalized for character in ("\x00", "\r")):
        raise ValueError(f"{label}包含不允许的控制字符")
    return normalized


def _reject_private_locator(value: str, label: str) -> None:
    if _PRIVATE_LOCATOR_PATTERN.search(value):
        raise ValueError(f"{label} must not contain a private path or credential-like value")


def _validated_strings(
    values: list[str],
    label: str,
    *,
    maximum_items: int = 40,
    maximum_length: int = 1000,
) -> list[str]:
    if not isinstance(values, list) or len(values) > maximum_items:
        raise ValueError(f"{label}必须是数量不超过{maximum_items}的字符串列表")
    result: list[str] = []
    for raw in values:
        if not isinstance(raw, str):
            raise ValueError(f"{label}必须是字符串列表")
        value = raw.strip()
        if not value:
            continue
        if len(value) > maximum_length or "\x00" in value or "\r" in value:
            raise ValueError(f"{label}包含过长或无效内容")
        if value not in result:
            result.append(value)
    return result


@dataclass(frozen=True, slots=True)
class ContributionHypothesis:
    hypothesis_id: str
    profile_id: str
    opportunity_id: str
    source_evidence_id: str
    source_claim_ids: list[str]
    source_fingerprint: str
    trigger_kind: str
    trigger_reference: str
    trigger_text_hash: str
    title: str
    hypothesis_text: str
    inference_basis: list[dict[str, Any]]
    confidence: int
    follow_up_points: list[str] = field(default_factory=list)
    review_topics: list[str] = field(default_factory=list)
    minimal_verification_tasks: list[str] = field(default_factory=list)
    status: str = "draft"
    use_scopes: list[str] = field(default_factory=list)
    revision: int = 1
    created_by: str = "system"
    confirmed_by: str = ""
    rejection_reason: str = ""
    created_at: str = field(default_factory=utc_now_iso)
    updated_at: str = field(default_factory=utc_now_iso)
    confirmed_at: str = ""
    rejected_at: str = ""

    def validate(self) -> None:
        _require_identifier(self.hypothesis_id, "贡献假设标识")
        _require_identifier(self.profile_id, "候选人标识")
        _require_identifier(self.opportunity_id, "岗位标识")
        _require_identifier(self.source_evidence_id, "来源证据标识")
        claim_ids = _validated_strings(
            self.source_claim_ids,
            "来源声明",
            maximum_items=100,
            maximum_length=160,
        )
        if not claim_ids:
            raise ValueError("贡献假设必须绑定至少一条来源声明")
        if claim_ids != self.source_claim_ids:
            raise ValueError("source claim ids must already be normalized and unique")
        for claim_id in claim_ids:
            _require_identifier(claim_id, "来源声明标识")
        if not _SHA256_PATTERN.fullmatch(self.source_fingerprint.strip().casefold()):
            raise ValueError("来源指纹必须是64位SHA-256")
        if self.trigger_kind not in CONTRIBUTION_HYPOTHESIS_TRIGGER_KINDS:
            raise ValueError("贡献假设触发类型无效")
        _require_identifier(self.trigger_reference, "触发引用")
        if not _SHA256_PATTERN.fullmatch(self.trigger_text_hash.strip().casefold()):
            raise ValueError("触发文本指纹必须是64位SHA-256")
        _require_text(self.title, "贡献假设标题", 300)
        hypothesis_text = _require_text(self.hypothesis_text, "贡献假设内容", 4000)
        _reject_private_locator(hypothesis_text, "contribution hypothesis text")
        if not isinstance(self.inference_basis, list) or not self.inference_basis:
            raise ValueError("贡献假设必须保留推断依据")
        if len(self.inference_basis) > 50:
            raise ValueError("贡献假设推断依据不能超过50条")
        for item in self.inference_basis:
            if not isinstance(item, dict):
                raise ValueError("贡献假设推断依据必须是对象列表")
            if not str(item.get("kind", "")).strip():
                raise ValueError("每条推断依据必须标明类型")
            if len(json.dumps(item, ensure_ascii=False)) > 4000:
                raise ValueError("单条推断依据过长")
        basis_by_kind = {
            str(item.get("kind", "")): item for item in self.inference_basis
        }
        if len(self.inference_basis) != 3 or set(basis_by_kind) != {
            "candidate_claims",
            "job_requirements",
            "positioning_inference",
        }:
            raise ValueError("contribution hypothesis inference basis kinds are invalid")
        candidate_basis = basis_by_kind["candidate_claims"]
        candidate_references = _validated_strings(
            candidate_basis.get("referenceIds", []),
            "candidate claim inference references",
            maximum_items=100,
            maximum_length=160,
        )
        if set(candidate_references) != set(claim_ids):
            raise ValueError("candidate claim inference references do not match the binding")
        for reference in candidate_references:
            _require_identifier(reference, "candidate claim inference reference")
        if (
            str(candidate_basis.get("sourceEvidenceId", "")).strip()
            != self.source_evidence_id
        ):
            raise ValueError("candidate claim inference evidence binding is invalid")
        requirement_basis = basis_by_kind["job_requirements"]
        if (
            str(requirement_basis.get("opportunityId", "")).strip()
            != self.opportunity_id
        ):
            raise ValueError("job requirement inference opportunity binding is invalid")
        for reference in _validated_strings(
            requirement_basis.get("referenceIds", []),
            "job requirement inference references",
            maximum_items=200,
            maximum_length=160,
        ):
            _require_identifier(reference, "job requirement inference reference")
        positioning_basis = basis_by_kind["positioning_inference"]
        if positioning_basis.get("notCandidateFact") is not True:
            raise ValueError("positioning inference must be explicitly marked non-factual")
        _validated_strings(
            positioning_basis.get("matchedTerms", []),
            "positioning matched terms",
            maximum_items=100,
            maximum_length=300,
        )
        if type(self.confidence) is not int or not 0 <= self.confidence <= 100:
            raise ValueError("贡献假设置信度必须在0到100之间")
        _validated_strings(self.follow_up_points, "可能追问", maximum_items=30)
        _validated_strings(self.review_topics, "复习内容", maximum_items=30)
        _validated_strings(
            self.minimal_verification_tasks,
            "最小验证任务",
            maximum_items=30,
        )
        if self.status not in CONTRIBUTION_HYPOTHESIS_STATUSES:
            raise ValueError("贡献假设状态无效")
        scopes = _validated_strings(
            self.use_scopes,
            "贡献假设用途",
            maximum_items=len(CONTRIBUTION_HYPOTHESIS_USE_SCOPES),
            maximum_length=50,
        )
        if any(scope not in CONTRIBUTION_HYPOTHESIS_USE_SCOPES for scope in scopes):
            raise ValueError("贡献假设用途无效")
        if scopes != self.use_scopes:
            raise ValueError("contribution hypothesis scopes must be normalized and unique")
        if self.status == "confirmed":
            if not scopes or self.confirmed_by != "user" or not self.confirmed_at:
                raise ValueError("已确认贡献假设必须由用户选择至少一个用途")
            if self.rejection_reason or self.rejected_at:
                raise ValueError("已确认贡献假设不能带有拒绝信息")
        else:
            if scopes:
                raise ValueError("未确认贡献假设不能获得任何用途授权")
            if self.confirmed_by or self.confirmed_at:
                raise ValueError("未确认贡献假设不能带有确认信息")
        if self.status == "rejected":
            if not self.rejection_reason.strip() or not self.rejected_at:
                raise ValueError("已拒绝贡献假设必须记录原因和时间")
        elif self.rejection_reason or self.rejected_at:
            raise ValueError("非拒绝状态不能带有拒绝信息")
        if type(self.revision) is not int or self.revision < 1:
            raise ValueError("贡献假设修订号必须大于等于1")
        if self.created_by not in {"system", "codex", "user"}:
            raise ValueError("贡献假设创建者无效")

    def to_dict(self) -> dict[str, Any]:
        self.validate()
        payload = asdict(self)
        payload["copyPolicy"] = {
            "hypothesisIsCandidateFact": False,
            "copyOnlyBoundConfirmedClaims": True,
        }
        return payload


@dataclass(frozen=True, slots=True)
class HypothesisLearningTask:
    task_id: str
    hypothesis_id: str
    task_kind: str
    content: str
    source_fingerprint: str
    status: str = "pending"
    revision: int = 1
    completion_evidence: str = ""
    created_at: str = field(default_factory=utc_now_iso)
    updated_at: str = field(default_factory=utc_now_iso)
    completed_at: str = ""

    def validate(self) -> None:
        _require_identifier(self.task_id, "复习任务标识")
        _require_identifier(self.hypothesis_id, "贡献假设标识")
        if self.task_kind not in HYPOTHESIS_LEARNING_TASK_KINDS:
            raise ValueError("复习任务类型无效")
        _require_text(self.content, "复习任务内容", 2000)
        if not _SHA256_PATTERN.fullmatch(self.source_fingerprint.strip().casefold()):
            raise ValueError("复习任务来源指纹必须是64位SHA-256")
        if self.status not in HYPOTHESIS_LEARNING_TASK_STATUSES:
            raise ValueError("复习任务状态无效")
        if type(self.revision) is not int or self.revision < 1:
            raise ValueError("复习任务修订号必须大于等于1")
        if self.status == "completed":
            _require_text(self.completion_evidence, "复习完成证据", 2000)
            if not self.completed_at:
                raise ValueError("已完成复习任务必须记录完成时间")
        elif self.completion_evidence or self.completed_at:
            raise ValueError("未完成复习任务不能带有完成证据")

    def to_dict(self) -> dict[str, Any]:
        self.validate()
        return asdict(self)


@dataclass(frozen=True, slots=True)
class ContributionHypothesisEvent:
    event_id: str
    hypothesis_id: str
    action: str
    actor: str
    from_status: str
    to_status: str
    before_fingerprint: str
    after_fingerprint: str
    metadata: dict[str, Any] = field(default_factory=dict)
    created_at: str = field(default_factory=utc_now_iso)

    def validate(self) -> None:
        _require_identifier(self.event_id, "贡献假设事件标识")
        _require_identifier(self.hypothesis_id, "贡献假设标识")
        _require_text(self.action, "贡献假设事件动作", 80)
        if self.action not in CONTRIBUTION_HYPOTHESIS_EVENT_ACTIONS:
            raise ValueError("contribution hypothesis event action is invalid")
        if self.actor not in {"system", "codex", "user"}:
            raise ValueError("贡献假设事件操作者无效")
        for status in (self.from_status, self.to_status):
            if status and status not in CONTRIBUTION_HYPOTHESIS_STATUSES:
                raise ValueError("贡献假设事件状态无效")
        for value in (self.before_fingerprint, self.after_fingerprint):
            if value and not _SHA256_PATTERN.fullmatch(value.strip().casefold()):
                raise ValueError("贡献假设事件指纹必须是64位SHA-256")
        if not isinstance(self.metadata, dict):
            raise ValueError("贡献假设事件元数据必须是对象")
        if len(json.dumps(self.metadata, ensure_ascii=False)) > 8000:
            raise ValueError("贡献假设事件元数据过长")

    def to_dict(self) -> dict[str, Any]:
        self.validate()
        return asdict(self)
