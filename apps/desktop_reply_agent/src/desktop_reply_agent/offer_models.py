from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import Enum
from hashlib import sha256
import json
import math
from typing import Any


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def semantic_fingerprint(value: Any) -> str:
    """Hash semantic JSON while excluding representation-specific whitespace."""

    material = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )
    return sha256(material.encode("utf-8")).hexdigest()


class OfferLifecycleStatus(str, Enum):
    ACTIVE = "active"
    ACCEPTED = "accepted"
    DECLINED = "declined"
    WITHDRAWN = "withdrawn"
    EXPIRED = "expired"


class OfferVersionStatus(str, Enum):
    DRAFT = "draft"
    USER_CONFIRMED = "user_confirmed"
    SUPERSEDED = "superseded"


class OfferClaimType(str, Enum):
    """Only source claims belong in the authoritative Offer fact ledger."""

    DOCUMENT_FACT = "document_fact"
    RECRUITER_REPORTED = "recruiter_reported"
    UNKNOWN = "unknown"


class OfferSourceType(str, Enum):
    OFFER_DOCUMENT = "offer_document"
    CONTRACT_DOCUMENT = "contract_document"
    RECRUITER_WRITTEN = "recruiter_written"
    RECRUITER_VERBAL = "recruiter_verbal"
    MANUAL = "manual"


class OfferReviewStatus(str, Enum):
    UNREVIEWED = "unreviewed"
    USER_CONFIRMED = "user_confirmed"
    REJECTED = "rejected"


class OfferResolutionStatus(str, Enum):
    CONFIRMED = "confirmed"
    UNKNOWN = "unknown"
    CONFLICT = "conflict"


class OfferScenarioStatus(str, Enum):
    ACTIVE = "active"
    SUPERSEDED = "superseded"


class OfferKnowledgeKind(str, Enum):
    SOURCE_CLAIM = "source_claim"
    USER_ASSUMPTION = "user_assumption"
    SYSTEM_CALCULATION = "system_calculation"
    MODEL_INFERENCE = "model_inference"


MONEY_TERM_CODES = frozenset(
    {
        "base_salary_amount_minor",
        "annual_allowance_minor",
        "signing_bonus_minor",
        "variable_bonus_min_minor",
        "variable_bonus_max_minor",
        "equity_annual_reference_minor",
    }
)
NUMBER_TERM_CODES = frozenset(
    {
        "guaranteed_salary_months",
        "weekly_hours_min",
        "weekly_hours_max",
        "office_days_per_week",
        "probation_salary_ratio_bps",
    }
)
TEXT_TERM_CODES = frozenset(
    {
        "currency",
        "base_salary_period",
        "work_location",
        "work_mode",
        "contract_type",
        "reply_deadline",
        "probation_duration",
        "noncompete_terms",
        "role_scope",
        "team_and_manager",
        "promotion_path",
    }
)
OFFER_TERM_CODES = MONEY_TERM_CODES | NUMBER_TERM_CODES | TEXT_TERM_CODES


def _validate_term_value(term_code: str, value: Any, claim_type: OfferClaimType) -> None:
    if term_code not in OFFER_TERM_CODES:
        raise ValueError(f"不支持的Offer条款代码：{term_code}")
    if claim_type is OfferClaimType.UNKNOWN:
        if value is not None:
            raise ValueError("未知条款的值必须为null")
        return
    if value is None:
        raise ValueError("事实或HR说法必须包含条款值")
    if term_code in MONEY_TERM_CODES:
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise ValueError(f"{term_code}必须是非负整数最小货币单位")
    elif term_code in NUMBER_TERM_CODES:
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or isinstance(value, float) and not math.isfinite(value)
            or value < 0
        ):
            raise ValueError(f"{term_code}必须是非负数")
        if term_code == "office_days_per_week" and value > 7:
            raise ValueError("每周到岗天数不能超过7")
        if term_code == "probation_salary_ratio_bps" and value > 10_000:
            raise ValueError("试用期薪资比例不能超过10000个基点")
    elif not isinstance(value, str) or not value.strip():
        raise ValueError(f"{term_code}必须是非空文本")
    if term_code == "currency" and len(str(value).strip()) != 3:
        raise ValueError("币种必须使用三位ISO代码，例如CNY")
    if term_code == "base_salary_period" and value not in {"month", "year"}:
        raise ValueError("基础薪资周期只能是month或year")


@dataclass(frozen=True, slots=True)
class OfferPackage:
    offer_id: str
    opportunity_id: str
    lifecycle_status: OfferLifecycleStatus = OfferLifecycleStatus.ACTIVE
    current_version_id: str = ""
    created_at: str = field(default_factory=utc_now_iso)
    updated_at: str = field(default_factory=utc_now_iso)

    def validate(self) -> None:
        if not self.offer_id.strip() or not self.opportunity_id.strip():
            raise ValueError("Offer及岗位标识不能为空")
        OfferLifecycleStatus(self.lifecycle_status)


@dataclass(frozen=True, slots=True)
class OfferVersion:
    offer_version_id: str
    offer_id: str
    version: int
    supersedes_version_id: str = ""
    status: OfferVersionStatus = OfferVersionStatus.DRAFT
    source_label: str = ""
    source_fingerprint: str = ""
    terms_fingerprint: str = ""
    created_by: str = "user"
    created_at: str = field(default_factory=utc_now_iso)
    confirmed_at: str = ""

    def validate(self) -> None:
        if not self.offer_version_id.strip() or not self.offer_id.strip():
            raise ValueError("Offer版本标识不能为空")
        if self.version < 1:
            raise ValueError("Offer版本号必须大于等于1")
        status = OfferVersionStatus(self.status)
        if self.source_fingerprint and len(self.source_fingerprint) != 64:
            raise ValueError("Offer来源指纹无效")
        if self.terms_fingerprint and len(self.terms_fingerprint) != 64:
            raise ValueError("Offer条款指纹无效")
        if status is OfferVersionStatus.USER_CONFIRMED and (
            not self.terms_fingerprint or not self.confirmed_at
        ):
            raise ValueError("已确认Offer版本必须包含条款指纹和确认时间")


@dataclass(frozen=True, slots=True)
class OfferTermClaim:
    claim_id: str
    offer_version_id: str
    term_code: str
    value: Any
    claim_type: OfferClaimType
    source_type: OfferSourceType
    source_reference: str = ""
    source_excerpt: str = ""
    confidence: int = 80
    review_status: OfferReviewStatus = OfferReviewStatus.UNREVIEWED
    content_hash: str = ""
    created_at: str = field(default_factory=utc_now_iso)

    def validate(self) -> None:
        if not self.claim_id.strip() or not self.offer_version_id.strip():
            raise ValueError("Offer条款声明标识不能为空")
        claim_type = OfferClaimType(self.claim_type)
        source_type = OfferSourceType(self.source_type)
        OfferReviewStatus(self.review_status)
        _validate_term_value(self.term_code, self.value, claim_type)
        if not 0 <= self.confidence <= 100:
            raise ValueError("Offer条款可信度必须在0到100之间")
        if len(self.source_excerpt) > 1000:
            raise ValueError("Offer条款来源摘录不能超过1000个字符")
        if claim_type is not OfferClaimType.UNKNOWN and not self.source_reference.strip():
            raise ValueError("Offer事实或HR说法必须包含可追溯来源标识")
        if claim_type is OfferClaimType.DOCUMENT_FACT and source_type not in {
            OfferSourceType.OFFER_DOCUMENT,
            OfferSourceType.CONTRACT_DOCUMENT,
            OfferSourceType.MANUAL,
        }:
            raise ValueError("书面事实必须来自Offer、合同或人工核对来源")
        if claim_type is OfferClaimType.RECRUITER_REPORTED and source_type not in {
            OfferSourceType.RECRUITER_WRITTEN,
            OfferSourceType.RECRUITER_VERBAL,
            OfferSourceType.MANUAL,
        }:
            raise ValueError("HR说法必须来自书面、口头或人工记录")
        expected_hash = semantic_fingerprint(self.semantic_payload())
        if self.content_hash and self.content_hash != expected_hash:
            raise ValueError("Offer条款声明内容与内容哈希不一致")

    def semantic_payload(self) -> dict[str, Any]:
        return {
            "termCode": self.term_code,
            "value": self.value,
            "claimType": OfferClaimType(self.claim_type).value,
            "sourceType": OfferSourceType(self.source_type).value,
            "sourceReference": self.source_reference.strip(),
            "sourceExcerpt": self.source_excerpt.strip(),
            "confidence": self.confidence,
            "reviewStatus": OfferReviewStatus(self.review_status).value,
        }

    def with_content_hash(self) -> "OfferTermClaim":
        payload = asdict(self)
        payload["content_hash"] = semantic_fingerprint(self.semantic_payload())
        return OfferTermClaim(**payload)


@dataclass(frozen=True, slots=True)
class OfferTermResolution:
    offer_version_id: str
    term_code: str
    selected_claim_id: str = ""
    resolution_status: OfferResolutionStatus = OfferResolutionStatus.UNKNOWN
    user_note: str = ""
    updated_at: str = field(default_factory=utc_now_iso)

    def validate(self) -> None:
        if not self.offer_version_id.strip() or self.term_code not in OFFER_TERM_CODES:
            raise ValueError("Offer条款决议标识无效")
        status = OfferResolutionStatus(self.resolution_status)
        if status is OfferResolutionStatus.CONFIRMED and not self.selected_claim_id.strip():
            raise ValueError("已确认条款必须选择一条来源声明")
        if status is not OfferResolutionStatus.CONFIRMED and self.selected_claim_id.strip():
            raise ValueError("未知或冲突条款不能绑定已选择声明")
        if len(self.user_note) > 1000:
            raise ValueError("Offer条款决议备注不能超过1000个字符")


SCENARIO_KEYS = frozenset(
    {
        "expected_weekly_hours_min",
        "expected_weekly_hours_max",
        "one_way_commute_minutes_min",
        "one_way_commute_minutes_max",
        "office_days_per_week",
        "working_weeks_per_year",
        "bonus_realization_bps",
        "equity_haircut_bps",
        "monthly_commute_cost_minor",
    }
)


def validate_scenario_payload(payload: dict[str, Any]) -> None:
    unknown = sorted(set(payload) - SCENARIO_KEYS)
    if unknown:
        raise ValueError("未知Offer情景字段：" + "、".join(unknown))
    for key, value in payload.items():
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or isinstance(value, float) and not math.isfinite(value)
            or value < 0
        ):
            raise ValueError(f"Offer情景字段{key}必须是非负数")
    if payload.get("office_days_per_week", 0) > 7:
        raise ValueError("情景中的每周到岗天数不能超过7")
    if payload.get("working_weeks_per_year", 0) > 52:
        raise ValueError("情景中的年度工作周数不能超过52")
    for key in ("bonus_realization_bps", "equity_haircut_bps"):
        if payload.get(key, 0) > 10_000:
            raise ValueError(f"{key}不能超过10000个基点")
    for lower, upper in (
        ("expected_weekly_hours_min", "expected_weekly_hours_max"),
        ("one_way_commute_minutes_min", "one_way_commute_minutes_max"),
    ):
        if lower in payload and upper in payload and payload[lower] > payload[upper]:
            raise ValueError(f"{lower}不能高于{upper}")


@dataclass(frozen=True, slots=True)
class OfferScenario:
    scenario_id: str
    offer_version_id: str
    version: int
    assumptions: dict[str, Any]
    fingerprint: str = ""
    status: OfferScenarioStatus = OfferScenarioStatus.ACTIVE
    created_at: str = field(default_factory=utc_now_iso)
    updated_at: str = field(default_factory=utc_now_iso)

    def validate(self) -> None:
        if not self.scenario_id.strip() or not self.offer_version_id.strip():
            raise ValueError("Offer情景标识不能为空")
        if self.version < 1:
            raise ValueError("Offer情景版本必须大于等于1")
        OfferScenarioStatus(self.status)
        validate_scenario_payload(self.assumptions)
        expected = semantic_fingerprint(self.assumptions)
        if self.fingerprint and self.fingerprint != expected:
            raise ValueError("Offer情景指纹与用户假设不一致")

    def with_fingerprint(self) -> "OfferScenario":
        payload = asdict(self)
        payload["fingerprint"] = semantic_fingerprint(self.assumptions)
        return OfferScenario(**payload)


@dataclass(frozen=True, slots=True)
class OfferDecisionPreferences:
    preference_id: str
    profile_id: str = "primary"
    version: int = 1
    compensation_weight: int = 30
    workload_weight: int = 20
    commute_weight: int = 10
    growth_weight: int = 25
    risk_weight: int = 15
    minimum_annual_cash_minor: int = 0
    maximum_weekly_hours: float = 0
    maximum_one_way_commute_minutes: float = 0
    fingerprint: str = ""
    status: OfferScenarioStatus = OfferScenarioStatus.ACTIVE
    created_at: str = field(default_factory=utc_now_iso)
    updated_at: str = field(default_factory=utc_now_iso)

    def validate(self) -> None:
        if not self.preference_id.strip() or not self.profile_id.strip():
            raise ValueError("Offer比较偏好标识不能为空")
        if self.version < 1:
            raise ValueError("Offer比较偏好版本必须大于等于1")
        weights = self.weights()
        if any(value < 0 for value in weights.values()) or sum(weights.values()) != 100:
            raise ValueError("Offer比较五项权重必须为非负数且总和等于100")
        if (
            self.minimum_annual_cash_minor < 0
            or self.maximum_weekly_hours < 0
            or self.maximum_one_way_commute_minutes < 0
            or not math.isfinite(float(self.maximum_weekly_hours))
            or not math.isfinite(float(self.maximum_one_way_commute_minutes))
        ):
            raise ValueError("Offer比较硬约束不能为负数")
        OfferScenarioStatus(self.status)
        expected = semantic_fingerprint(self.semantic_payload())
        if self.fingerprint and self.fingerprint != expected:
            raise ValueError("Offer比较偏好指纹无效")

    def weights(self) -> dict[str, int]:
        return {
            "compensation": self.compensation_weight,
            "workload": self.workload_weight,
            "commute": self.commute_weight,
            "growth": self.growth_weight,
            "risk": self.risk_weight,
        }

    def semantic_payload(self) -> dict[str, Any]:
        return {
            "profileId": self.profile_id,
            "weights": self.weights(),
            "minimumAnnualCashMinor": int(self.minimum_annual_cash_minor),
            "maximumWeeklyHours": float(self.maximum_weekly_hours),
            "maximumOneWayCommuteMinutes": float(
                self.maximum_one_way_commute_minutes
            ),
        }

    def with_fingerprint(self) -> "OfferDecisionPreferences":
        payload = asdict(self)
        payload["fingerprint"] = semantic_fingerprint(self.semantic_payload())
        return OfferDecisionPreferences(**payload)


@dataclass(frozen=True, slots=True)
class OfferMetric:
    code: str
    value: Any = None
    unit: str = ""
    state: str = "unknown"
    formula_id: str = ""
    input_refs: tuple[str, ...] = ()
    missing_inputs: tuple[str, ...] = ()
    knowledge_kind: OfferKnowledgeKind = OfferKnowledgeKind.SYSTEM_CALCULATION

    def validate(self) -> None:
        if self.state not in {"complete", "partial", "unknown"}:
            raise ValueError("Offer计算指标状态无效")
        if self.knowledge_kind is not OfferKnowledgeKind.SYSTEM_CALCULATION:
            raise ValueError("OfferMetric只能表示确定性系统计算")


@dataclass(frozen=True, slots=True)
class OfferInference:
    offer_version_id: str
    dimension: str
    score: int
    statement: str
    input_fingerprint: str
    evidence_refs: tuple[str, ...]
    knowledge_kind: OfferKnowledgeKind = OfferKnowledgeKind.MODEL_INFERENCE

    def validate(self) -> None:
        if self.dimension not in {"growth", "risk"}:
            raise ValueError("模型推断维度只能是growth或risk")
        if not 0 <= self.score <= 100:
            raise ValueError("模型推断评分必须在0到100之间")
        if not self.statement.strip() or not self.evidence_refs:
            raise ValueError("模型推断必须包含说明和证据引用")
        if len(self.input_fingerprint) != 64:
            raise ValueError("模型推断输入指纹无效")
        if self.knowledge_kind is not OfferKnowledgeKind.MODEL_INFERENCE:
            raise ValueError("OfferInference不能冒充事实或用户假设")


@dataclass(frozen=True, slots=True)
class OfferCalculation:
    offer_version_id: str
    offer_fingerprint: str
    scenario_id: str
    scenario_fingerprint: str
    input_fingerprint: str
    currency: str
    metrics: dict[str, OfferMetric]
    confirmed_facts: dict[str, Any]
    fact_provenance: dict[str, dict[str, Any]]
    user_assumptions: dict[str, Any]
    missing_terms: tuple[str, ...]
    calculation_policy_version: str = "offer_calc_v1"

    def to_dict(self) -> dict[str, Any]:
        return {
            "offerVersionId": self.offer_version_id,
            "offerFingerprint": self.offer_fingerprint,
            "scenarioId": self.scenario_id,
            "scenarioFingerprint": self.scenario_fingerprint,
            "inputFingerprint": self.input_fingerprint,
            "currency": self.currency,
            "metrics": {
                key: {
                    **asdict(metric),
                    "knowledge_kind": metric.knowledge_kind.value,
                }
                for key, metric in self.metrics.items()
            },
            "confirmedFacts": self.confirmed_facts,
            "factProvenance": self.fact_provenance,
            "userAssumptions": self.user_assumptions,
            "missingTerms": list(self.missing_terms),
            "calculationPolicyVersion": self.calculation_policy_version,
        }
