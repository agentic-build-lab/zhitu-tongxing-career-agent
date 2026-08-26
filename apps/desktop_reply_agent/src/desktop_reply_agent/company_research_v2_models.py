from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from hashlib import sha256
import json
import re
from typing import Any, Iterable
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse


COMPANY_RESEARCH_V2_CONTRACT_VERSION = "2.0"


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def semantic_fingerprint(payload: Any) -> str:
    material = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return sha256(material.encode("utf-8")).hexdigest()


def _clean_text(value: str, field_name: str, maximum_length: int) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be a string")
    normalized = value.strip()
    if len(normalized) > maximum_length or any(char in normalized for char in "\r\n"):
        raise ValueError(f"{field_name} is too long or contains a newline")
    return normalized


def _clean_multiline(value: str, field_name: str, maximum_length: int) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be a string")
    normalized = value.strip()
    if len(normalized) > maximum_length or "\x00" in normalized:
        raise ValueError(f"{field_name} is too long or contains a null byte")
    return normalized


def _enum_value(value: str | Enum) -> str:
    return value.value if isinstance(value, Enum) else str(value)


def _normalized_unique_texts(
    values: Iterable[str],
    *,
    field_name: str,
    maximum_length: int,
) -> list[str]:
    normalized: list[str] = []
    seen: set[str] = set()
    for value in values:
        item = _clean_text(str(value), field_name, maximum_length)
        key = item.casefold()
        if item and key not in seen:
            normalized.append(item)
            seen.add(key)
    return normalized


def normalize_official_domain(value: str) -> str:
    raw = _clean_text(value, "official_domain", 253).lower()
    parsed = urlparse(raw if "://" in raw else f"https://{raw}")
    host = (parsed.hostname or "").rstrip(".")
    if (
        not host
        or parsed.username
        or parsed.password
        or parsed.port is not None
        or ".." in host
        or not re.fullmatch(r"[a-z0-9.-]+", host)
        or "." not in host
    ):
        raise ValueError("official_domain must be a bare public DNS hostname")
    return host[4:] if host.startswith("www.") else host


def _validate_timestamp(value: str, field_name: str, *, optional: bool = False) -> str:
    normalized = _clean_text(value, field_name, 64)
    if optional and not normalized:
        return ""
    try:
        parsed = datetime.fromisoformat(normalized.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"{field_name} must be an ISO-8601 timestamp") from exc
    if parsed.tzinfo is None:
        raise ValueError(f"{field_name} must include a timezone")
    return normalized


def _validate_published_at(value: str) -> str:
    normalized = _clean_text(value, "published_at", 64)
    if not normalized:
        return ""
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", normalized):
        try:
            datetime.strptime(normalized, "%Y-%m-%d")
        except ValueError as exc:
            raise ValueError("published_at must be an ISO date or timestamp") from exc
        return normalized
    return _validate_timestamp(normalized, "published_at")


_SENSITIVE_QUERY_KEY_PARTS = frozenset(
    {
        "accesskey",
        "accesstoken",
        "apikey",
        "auth",
        "authorization",
        "credential",
        "key",
        "password",
        "secret",
        "securitytoken",
        "sig",
        "signature",
        "token",
    }
)


def _query_key_is_sensitive(value: str) -> bool:
    compact = re.sub(r"[^a-z0-9]", "", value.casefold())
    return any(part == compact or compact.endswith(part) for part in _SENSITIVE_QUERY_KEY_PARTS)


def sanitize_public_reference_url(value: str, *, allow_legacy: bool = False) -> str:
    """Return a citation-safe URL without access credentials or fragments."""

    normalized = _clean_text(value, "source_url", 2_000)
    parsed = urlparse(normalized)
    if (
        parsed.scheme in {"http", "https"}
        and parsed.netloc
        and not parsed.username
        and not parsed.password
    ):
        safe_query = urlencode(
            [
                (key, query_value)
                for key, query_value in parse_qsl(
                    parsed.query,
                    keep_blank_values=True,
                )
                if not _query_key_is_sensitive(key)
            ],
            doseq=True,
        )
        return urlunparse(
            (
                parsed.scheme.lower(),
                parsed.netloc.lower(),
                parsed.path,
                parsed.params,
                safe_query,
                "",
            )
        )
    if allow_legacy and normalized.startswith("legacy:"):
        return normalized
    raise ValueError("source_url must be an HTTP(S) URL")


def normalized_source_family(source_url: str) -> str:
    """Derive the independently-counted source family from a sanitized URL."""

    parsed = urlparse(source_url)
    host = (parsed.hostname or "").casefold().rstrip(".")
    if host.startswith("www."):
        host = host[4:]
    if not host:
        raise ValueError("source_url must have a public hostname")
    return host


_PROVIDER_CREDENTIAL_MARKER = re.compile(
    r"(?:^|[_.-])(?:access[_-]?token|api[_-]?key|auth|authorization|"
    r"credential|password|secret|security[_-]?token|sig|signature|token|key)"
    r"(?:$|[_.-])"
)


def normalize_provider_identifier(value: str) -> str:
    """Validate a public provider label that can never be a path or secret."""

    normalized = _clean_text(value, "provider_id", 64)
    if not normalized:
        return ""
    if (
        not re.fullmatch(r"[a-z0-9][a-z0-9_.-]{0,63}", normalized)
        or _PROVIDER_CREDENTIAL_MARKER.search(normalized)
    ):
        raise ValueError(
            "provider_id must be a credential-free lowercase identifier"
        )
    return normalized


class EntityVerificationStatus(str, Enum):
    PENDING = "pending"
    VERIFIED = "verified"
    REJECTED = "rejected"
    CONFLICT = "conflict"


class BindingStatus(str, Enum):
    PENDING = "pending"
    VERIFIED = "verified"
    REJECTED = "rejected"


class ResearchRunStatus(str, Enum):
    PLANNED = "planned"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class ResearchDimension(str, Enum):
    IDENTITY = "identity"
    BUSINESS_PRODUCT_CUSTOMER = "business_product_customer"
    OPERATIONS_DEVELOPMENT = "operations_development"
    ORGANIZATION_RECRUITING = "organization_recruiting"
    CULTURE_EMPLOYEE_REVIEW = "culture_employee_review"
    COMPENSATION_SCHEDULE = "compensation_schedule"
    LEGAL_REGULATORY_RISK = "legal_regulatory_risk"
    INTERVIEW_WRITTEN_TEST = "interview_written_test"


class ResearchTopic(str, Enum):
    COMPANY_IDENTITY = "company_identity"
    COMPANY_BUSINESS = "company_business"
    PRODUCT_CUSTOMER = "product_customer"
    INDUSTRY_COMPETITION = "industry_competition"
    COMPANY_STAGE_FINANCING_OPERATIONS = "company_stage_financing_operations"
    MANAGEMENT_PUBLIC_DIRECTION = "management_public_direction"
    ORGANIZATION_STABILITY = "organization_stability"
    RECRUITING_TEAM = "recruiting_team"
    EMPLOYMENT_RELATIONSHIP = "employment_relationship"
    ROLE_BUSINESS_CONNECTION = "role_business_connection"
    WORK_CULTURE = "work_culture"
    EMPLOYEE_REVIEW = "employee_review"
    COMPENSATION_SCHEDULE = "compensation_schedule"
    LEGAL_OPERATIONAL_REGULATORY_RISK = "legal_operational_regulatory_risk"
    ROLE_RESPONSIBILITIES = "role_responsibilities"
    INTERVIEW_WRITTEN_TEST = "interview_written_test"


RESEARCH_TOPIC_DIMENSIONS: dict[str, str] = {
    ResearchTopic.COMPANY_IDENTITY.value: ResearchDimension.IDENTITY.value,
    ResearchTopic.COMPANY_BUSINESS.value: ResearchDimension.BUSINESS_PRODUCT_CUSTOMER.value,
    ResearchTopic.PRODUCT_CUSTOMER.value: ResearchDimension.BUSINESS_PRODUCT_CUSTOMER.value,
    ResearchTopic.INDUSTRY_COMPETITION.value: ResearchDimension.BUSINESS_PRODUCT_CUSTOMER.value,
    ResearchTopic.COMPANY_STAGE_FINANCING_OPERATIONS.value: ResearchDimension.OPERATIONS_DEVELOPMENT.value,
    ResearchTopic.MANAGEMENT_PUBLIC_DIRECTION.value: ResearchDimension.OPERATIONS_DEVELOPMENT.value,
    ResearchTopic.ORGANIZATION_STABILITY.value: ResearchDimension.ORGANIZATION_RECRUITING.value,
    ResearchTopic.RECRUITING_TEAM.value: ResearchDimension.ORGANIZATION_RECRUITING.value,
    ResearchTopic.EMPLOYMENT_RELATIONSHIP.value: ResearchDimension.ORGANIZATION_RECRUITING.value,
    ResearchTopic.ROLE_BUSINESS_CONNECTION.value: ResearchDimension.ORGANIZATION_RECRUITING.value,
    ResearchTopic.WORK_CULTURE.value: ResearchDimension.CULTURE_EMPLOYEE_REVIEW.value,
    ResearchTopic.EMPLOYEE_REVIEW.value: ResearchDimension.CULTURE_EMPLOYEE_REVIEW.value,
    ResearchTopic.COMPENSATION_SCHEDULE.value: ResearchDimension.COMPENSATION_SCHEDULE.value,
    ResearchTopic.LEGAL_OPERATIONAL_REGULATORY_RISK.value: ResearchDimension.LEGAL_REGULATORY_RISK.value,
    ResearchTopic.ROLE_RESPONSIBILITIES.value: ResearchDimension.ORGANIZATION_RECRUITING.value,
    ResearchTopic.INTERVIEW_WRITTEN_TEST.value: ResearchDimension.INTERVIEW_WRITTEN_TEST.value,
}


DEFAULT_RESEARCH_TOPIC_BY_DIMENSION: dict[str, str] = {
    ResearchDimension.IDENTITY.value: ResearchTopic.COMPANY_IDENTITY.value,
    ResearchDimension.BUSINESS_PRODUCT_CUSTOMER.value: ResearchTopic.COMPANY_BUSINESS.value,
    ResearchDimension.OPERATIONS_DEVELOPMENT.value: ResearchTopic.COMPANY_STAGE_FINANCING_OPERATIONS.value,
    ResearchDimension.ORGANIZATION_RECRUITING.value: ResearchTopic.ORGANIZATION_STABILITY.value,
    ResearchDimension.CULTURE_EMPLOYEE_REVIEW.value: ResearchTopic.WORK_CULTURE.value,
    ResearchDimension.COMPENSATION_SCHEDULE.value: ResearchTopic.COMPENSATION_SCHEDULE.value,
    ResearchDimension.LEGAL_REGULATORY_RISK.value: ResearchTopic.LEGAL_OPERATIONAL_REGULATORY_RISK.value,
    ResearchDimension.INTERVIEW_WRITTEN_TEST.value: ResearchTopic.INTERVIEW_WRITTEN_TEST.value,
}


RESEARCH_DIMENSION_WEIGHTS: dict[str, int] = {
    ResearchDimension.IDENTITY.value: 15,
    ResearchDimension.BUSINESS_PRODUCT_CUSTOMER.value: 15,
    ResearchDimension.OPERATIONS_DEVELOPMENT.value: 15,
    ResearchDimension.ORGANIZATION_RECRUITING.value: 10,
    ResearchDimension.CULTURE_EMPLOYEE_REVIEW.value: 10,
    ResearchDimension.COMPENSATION_SCHEDULE.value: 10,
    ResearchDimension.LEGAL_REGULATORY_RISK.value: 15,
    ResearchDimension.INTERVIEW_WRITTEN_TEST.value: 10,
}


RESEARCH_DIMENSION_LABELS: dict[str, str] = {
    ResearchDimension.IDENTITY.value: "主体",
    ResearchDimension.BUSINESS_PRODUCT_CUSTOMER.value: "业务/产品/客户",
    ResearchDimension.OPERATIONS_DEVELOPMENT.value: "经营/发展",
    ResearchDimension.ORGANIZATION_RECRUITING.value: "组织/招聘",
    ResearchDimension.CULTURE_EMPLOYEE_REVIEW.value: "文化/员工评价",
    ResearchDimension.COMPENSATION_SCHEDULE.value: "薪酬/作息",
    ResearchDimension.LEGAL_REGULATORY_RISK.value: "法律/监管风险",
    ResearchDimension.INTERVIEW_WRITTEN_TEST.value: "面试/笔试",
}


DEFAULT_DIMENSION_REFRESH_DAYS: dict[str, int] = {
    ResearchDimension.IDENTITY.value: 180,
    ResearchDimension.BUSINESS_PRODUCT_CUSTOMER.value: 90,
    ResearchDimension.OPERATIONS_DEVELOPMENT.value: 30,
    ResearchDimension.ORGANIZATION_RECRUITING.value: 30,
    ResearchDimension.CULTURE_EMPLOYEE_REVIEW.value: 30,
    ResearchDimension.COMPENSATION_SCHEDULE.value: 30,
    ResearchDimension.LEGAL_REGULATORY_RISK.value: 14,
    ResearchDimension.INTERVIEW_WRITTEN_TEST.value: 45,
}


class DimensionState(str, Enum):
    VERIFIED = "verified"
    REPORTED = "reported"
    CONFLICT = "conflict"
    UNKNOWN = "unknown"
    STALE = "stale"


class SourceCategory(str, Enum):
    OFFICIAL_REGULATORY = "official_regulatory"
    COMPANY_FIRST_PARTY = "company_first_party"
    RECRUITMENT_PLATFORM = "recruitment_platform"
    AUTHORITATIVE_NEWS_INDUSTRY = "authoritative_news_industry"
    EMPLOYEE_REVIEW_INTERVIEW = "employee_review_interview"
    UNCLASSIFIED = "unclassified"


INDEPENDENT_SOURCE_CATEGORIES = frozenset(
    item.value for item in SourceCategory if item is not SourceCategory.UNCLASSIFIED
)


class SourceTier(str, Enum):
    PRIMARY = "primary"
    SECONDARY = "secondary"
    COMMUNITY = "community"
    UNKNOWN = "unknown"


class EvidenceClaimType(str, Enum):
    VERIFIED_FACT = "verified_fact"
    REPORTED_CLAIM = "reported_claim"
    MODEL_INFERENCE = "model_inference"


class EvidenceVerificationStatus(str, Enum):
    PENDING = "pending"
    VERIFIED = "verified"
    REJECTED = "rejected"
    CONFLICT = "conflict"
    STALE = "stale"
    SUPERSEDED = "superseded"


class EvidenceStance(str, Enum):
    POSITIVE = "positive"
    NEUTRAL = "neutral"
    NEGATIVE = "negative"
    MIXED = "mixed"


class EvidenceRelation(str, Enum):
    SUPPORTING = "supporting"
    CONTRADICTING = "contradicting"
    NEUTRAL = "neutral"


class EvidenceCriticality(str, Enum):
    NORMAL = "normal"
    MAJOR = "major"
    CRITICAL = "critical"


class ConflictSeverity(str, Enum):
    MINOR = "minor"
    MAJOR = "major"
    CRITICAL = "critical"


class ConflictStatus(str, Enum):
    OPEN = "open"
    RESOLVED = "resolved"
    DISMISSED = "dismissed"


@dataclass(slots=True)
class RegisteredAddress:
    raw_text: str = ""
    country: str = ""
    province: str = ""
    city: str = ""
    district_or_county: str = ""

    def validate(self) -> None:
        self.raw_text = _clean_text(self.raw_text, "registered_address.raw_text", 1_000)
        self.country = _clean_text(self.country, "registered_address.country", 100)
        self.province = _clean_text(self.province, "registered_address.province", 100)
        self.city = _clean_text(self.city, "registered_address.city", 100)
        self.district_or_county = _clean_text(
            self.district_or_county,
            "registered_address.district_or_county",
            100,
        )

    def to_dict(self) -> dict[str, str]:
        self.validate()
        return {
            "raw_text": self.raw_text,
            "country": self.country,
            "province": self.province,
            "city": self.city,
            "district_or_county": self.district_or_county,
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any] | None) -> RegisteredAddress:
        payload = payload or {}
        item = cls(
            raw_text=str(payload.get("raw_text", "")),
            country=str(payload.get("country", "")),
            province=str(payload.get("province", "")),
            city=str(payload.get("city", "")),
            district_or_county=str(payload.get("district_or_county", "")),
        )
        item.validate()
        return item


@dataclass(slots=True)
class CompanyEntity:
    entity_id: str
    legal_name: str
    aliases: list[str] = field(default_factory=list)
    official_domains: list[str] = field(default_factory=list)
    unified_social_credit_code: str = ""
    registered_address: RegisteredAddress = field(default_factory=RegisteredAddress)
    identity_confidence: int = 0
    verification_status: str = EntityVerificationStatus.PENDING.value
    verification_evidence_ids: list[str] = field(default_factory=list)
    verification_note: str = ""
    version: int = 0
    actor: str = ""
    source: str = ""
    created_at: str = field(default_factory=utc_now_iso)

    def validate(self) -> None:
        self.entity_id = _clean_text(self.entity_id, "entity_id", 128)
        self.legal_name = _clean_text(self.legal_name, "legal_name", 300)
        if not self.entity_id or not self.legal_name:
            raise ValueError("entity_id and legal_name are required")
        self.aliases = _normalized_unique_texts(
            self.aliases,
            field_name="alias",
            maximum_length=300,
        )
        self.official_domains = list(
            dict.fromkeys(normalize_official_domain(value) for value in self.official_domains)
        )
        self.unified_social_credit_code = _clean_text(
            self.unified_social_credit_code.upper(),
            "unified_social_credit_code",
            18,
        )
        if self.unified_social_credit_code and not re.fullmatch(
            r"[0-9A-HJ-NPQRTUWXY]{18}", self.unified_social_credit_code
        ):
            raise ValueError("unified_social_credit_code is invalid")
        self.registered_address.validate()
        if type(self.identity_confidence) is not int or not 0 <= self.identity_confidence <= 100:
            raise ValueError("identity_confidence must be between 0 and 100")
        self.verification_status = _enum_value(self.verification_status)
        if self.verification_status not in {item.value for item in EntityVerificationStatus}:
            raise ValueError("verification_status is invalid")
        self.verification_evidence_ids = _normalized_unique_texts(
            self.verification_evidence_ids,
            field_name="verification_evidence_id",
            maximum_length=128,
        )
        self.verification_note = _clean_multiline(
            self.verification_note, "verification_note", 2_000
        )
        if self.verification_status == EntityVerificationStatus.VERIFIED.value:
            if self.identity_confidence < 80:
                raise ValueError("verified company identity requires confidence >= 80")
            if not (self.unified_social_credit_code or self.official_domains):
                raise ValueError("verified company identity requires a stable identifier")
            if not self.verification_evidence_ids:
                raise ValueError("verified company identity requires evidence")
        if self.version < 0:
            raise ValueError("version must not be negative")
        self.actor = _clean_text(self.actor, "actor", 100)
        self.source = _clean_text(self.source, "source", 200)
        _validate_timestamp(self.created_at, "created_at")

    @property
    def stable_identity_key(self) -> str:
        self.validate()
        if self.verification_status != EntityVerificationStatus.VERIFIED.value:
            return ""
        if self.unified_social_credit_code:
            return f"cn_uscc:{self.unified_social_credit_code}"
        if self.official_domains:
            return f"official_domain:{sorted(self.official_domains)[0]}"
        return ""

    @property
    def is_stable_and_verified(self) -> bool:
        return bool(self.stable_identity_key)

    def semantic_dict(self) -> dict[str, Any]:
        self.validate()
        return {
            "legal_name": self.legal_name,
            "aliases": list(self.aliases),
            "official_domains": list(self.official_domains),
            "unified_social_credit_code": self.unified_social_credit_code,
            "registered_address": self.registered_address.to_dict(),
            "identity_confidence": self.identity_confidence,
            "verification_status": self.verification_status,
            "verification_evidence_ids": list(self.verification_evidence_ids),
            "verification_note": self.verification_note,
        }

    def fingerprint(self) -> str:
        return semantic_fingerprint(self.semantic_dict())

    def to_storage_dict(self) -> dict[str, Any]:
        return self.semantic_dict()

    def to_public_dict(self) -> dict[str, Any]:
        self.validate()
        return {
            "entityId": self.entity_id,
            "version": self.version,
            "legalName": self.legal_name,
            "aliases": list(self.aliases),
            "officialDomains": list(self.official_domains),
            "unifiedSocialCreditCode": self.unified_social_credit_code,
            "registeredAddress": self.registered_address.to_dict(),
            "identityConfidence": self.identity_confidence,
            "verificationStatus": self.verification_status,
            "verificationEvidenceIds": list(self.verification_evidence_ids),
            "verificationNote": self.verification_note,
            "stableIdentityKey": self.stable_identity_key,
            "actor": self.actor,
            "source": self.source,
            "createdAt": self.created_at,
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> CompanyEntity:
        item = cls(
            entity_id=str(payload.get("entity_id", "")),
            legal_name=str(payload.get("legal_name", "")),
            aliases=list(payload.get("aliases", [])),
            official_domains=list(payload.get("official_domains", [])),
            unified_social_credit_code=str(payload.get("unified_social_credit_code", "")),
            registered_address=RegisteredAddress.from_dict(payload.get("registered_address")),
            identity_confidence=int(payload.get("identity_confidence", 0)),
            verification_status=str(payload.get("verification_status", "pending")),
            verification_evidence_ids=list(payload.get("verification_evidence_ids", [])),
            verification_note=str(payload.get("verification_note", "")),
            version=int(payload.get("version", 0)),
            actor=str(payload.get("actor", "")),
            source=str(payload.get("source", "")),
            created_at=str(payload.get("created_at", utc_now_iso())),
        )
        item.validate()
        return item


@dataclass(slots=True)
class OpportunityEntityBinding:
    opportunity_id: str
    entity_id: str
    entity_version: int
    binding_status: str = BindingStatus.PENDING.value
    confidence: int = 0
    evidence_ids: list[str] = field(default_factory=list)
    version: int = 0
    actor: str = ""
    source: str = ""
    created_at: str = field(default_factory=utc_now_iso)

    def validate(self) -> None:
        self.opportunity_id = _clean_text(self.opportunity_id, "opportunity_id", 128)
        self.entity_id = _clean_text(self.entity_id, "entity_id", 128)
        if not self.opportunity_id or not self.entity_id or self.entity_version < 1:
            raise ValueError("opportunity_id, entity_id and entity_version are required")
        self.binding_status = _enum_value(self.binding_status)
        if self.binding_status not in {item.value for item in BindingStatus}:
            raise ValueError("binding_status is invalid")
        if type(self.confidence) is not int or not 0 <= self.confidence <= 100:
            raise ValueError("confidence must be between 0 and 100")
        self.evidence_ids = _normalized_unique_texts(
            self.evidence_ids,
            field_name="evidence_id",
            maximum_length=128,
        )
        if self.binding_status == BindingStatus.VERIFIED.value and (
            self.confidence < 80 or not self.evidence_ids
        ):
            raise ValueError("verified binding requires confidence >= 80 and evidence")
        if self.version < 0:
            raise ValueError("version must not be negative")
        self.actor = _clean_text(self.actor, "actor", 100)
        self.source = _clean_text(self.source, "source", 200)
        _validate_timestamp(self.created_at, "created_at")

    def semantic_dict(self) -> dict[str, Any]:
        self.validate()
        return {
            "entity_id": self.entity_id,
            "entity_version": self.entity_version,
            "binding_status": self.binding_status,
            "confidence": self.confidence,
            "evidence_ids": list(self.evidence_ids),
        }

    def fingerprint(self) -> str:
        return semantic_fingerprint(self.semantic_dict())

    def to_storage_dict(self) -> dict[str, Any]:
        return self.semantic_dict()

    def to_public_dict(self) -> dict[str, Any]:
        self.validate()
        return {
            "opportunityId": self.opportunity_id,
            "entityId": self.entity_id,
            "entityVersion": self.entity_version,
            "bindingStatus": self.binding_status,
            "confidence": self.confidence,
            "evidenceIds": list(self.evidence_ids),
            "version": self.version,
            "actor": self.actor,
            "source": self.source,
            "createdAt": self.created_at,
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> OpportunityEntityBinding:
        item = cls(
            opportunity_id=str(payload.get("opportunity_id", "")),
            entity_id=str(payload.get("entity_id", "")),
            entity_version=int(payload.get("entity_version", 0)),
            binding_status=str(payload.get("binding_status", "pending")),
            confidence=int(payload.get("confidence", 0)),
            evidence_ids=list(payload.get("evidence_ids", [])),
            version=int(payload.get("version", 0)),
            actor=str(payload.get("actor", "")),
            source=str(payload.get("source", "")),
            created_at=str(payload.get("created_at", utc_now_iso())),
        )
        item.validate()
        return item


@dataclass(slots=True)
class CompanyResearchRun:
    run_id: str
    entity_id: str
    opportunity_id: str = ""
    status: str = ResearchRunStatus.PLANNED.value
    source_matrix: list[str] = field(
        default_factory=lambda: sorted(INDEPENDENT_SOURCE_CATEGORIES)
    )
    requested_dimensions: list[str] = field(
        default_factory=lambda: list(RESEARCH_DIMENSION_WEIGHTS)
    )
    query_plan: list[dict[str, str]] = field(default_factory=list)
    error_code: str = ""
    error_message: str = ""
    version: int = 0
    started_at: str = ""
    finished_at: str = ""
    created_at: str = field(default_factory=utc_now_iso)

    def validate(self) -> None:
        self.run_id = _clean_text(self.run_id, "run_id", 128)
        self.entity_id = _clean_text(self.entity_id, "entity_id", 128)
        self.opportunity_id = _clean_text(self.opportunity_id, "opportunity_id", 128)
        if not self.run_id or not self.entity_id:
            raise ValueError("run_id and entity_id are required")
        self.status = _enum_value(self.status)
        if self.status not in {item.value for item in ResearchRunStatus}:
            raise ValueError("research run status is invalid")
        self.source_matrix = list(dict.fromkeys(_enum_value(item) for item in self.source_matrix))
        if not self.source_matrix or any(
            item not in INDEPENDENT_SOURCE_CATEGORIES for item in self.source_matrix
        ):
            raise ValueError("source_matrix must use the five independent source categories")
        self.requested_dimensions = list(
            dict.fromkeys(_enum_value(item) for item in self.requested_dimensions)
        )
        if not self.requested_dimensions or any(
            item not in RESEARCH_DIMENSION_WEIGHTS for item in self.requested_dimensions
        ):
            raise ValueError("requested_dimensions contains an invalid dimension")
        normalized_plan: list[dict[str, str]] = []
        for entry in self.query_plan:
            if not isinstance(entry, dict):
                raise ValueError("query_plan entries must be objects")
            dimension = _clean_text(str(entry.get("dimension", "")), "dimension", 64)
            source_category = _clean_text(
                str(entry.get("source_category", "")), "source_category", 64
            )
            query = _clean_text(str(entry.get("query", "")), "query", 1_000)
            if dimension not in self.requested_dimensions:
                raise ValueError("query_plan dimension is not requested")
            if source_category not in self.source_matrix:
                raise ValueError("query_plan source category is not in the source matrix")
            if not query:
                raise ValueError("query_plan query must not be empty")
            normalized_entry = {
                "dimension": dimension,
                "source_category": source_category,
                "query": query,
            }
            research_topic = _clean_text(
                str(entry.get("research_topic", "")),
                "research_topic",
                64,
            )
            if research_topic:
                if RESEARCH_TOPIC_DIMENSIONS.get(research_topic) != dimension:
                    raise ValueError(
                        "query_plan research topic does not belong to its dimension"
                    )
                normalized_entry["research_topic"] = research_topic
            source_kind = _clean_text(
                str(entry.get("source_kind", "")), "source_kind", 100
            )
            if source_kind:
                normalized_entry["source_kind"] = source_kind
            authorization_state = _clean_text(
                str(entry.get("authorization_state", "")),
                "authorization_state",
                64,
            )
            if authorization_state:
                if authorization_state not in {
                    "public",
                    "authorized",
                    "authorized_or_public",
                    "blocked_authorization",
                }:
                    raise ValueError("query_plan authorization state is invalid")
                normalized_entry["authorization_state"] = authorization_state
            normalized_plan.append(normalized_entry)
        self.query_plan = normalized_plan
        self.error_code = _clean_text(self.error_code, "error_code", 100)
        self.error_message = _clean_multiline(self.error_message, "error_message", 2_000)
        if self.version < 0:
            raise ValueError("version must not be negative")
        self.started_at = _validate_timestamp(self.started_at, "started_at", optional=True)
        self.finished_at = _validate_timestamp(self.finished_at, "finished_at", optional=True)
        _validate_timestamp(self.created_at, "created_at")

    def semantic_dict(self) -> dict[str, Any]:
        self.validate()
        return {
            "entity_id": self.entity_id,
            "opportunity_id": self.opportunity_id,
            "status": self.status,
            "source_matrix": list(self.source_matrix),
            "requested_dimensions": list(self.requested_dimensions),
            "query_plan": list(self.query_plan),
            "error_code": self.error_code,
            "error_message": self.error_message,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
        }

    def fingerprint(self) -> str:
        return semantic_fingerprint(self.semantic_dict())

    def to_storage_dict(self) -> dict[str, Any]:
        return self.semantic_dict()

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> CompanyResearchRun:
        item = cls(
            run_id=str(payload.get("run_id", "")),
            entity_id=str(payload.get("entity_id", "")),
            opportunity_id=str(payload.get("opportunity_id", "")),
            status=str(payload.get("status", "planned")),
            source_matrix=list(payload.get("source_matrix", sorted(INDEPENDENT_SOURCE_CATEGORIES))),
            requested_dimensions=list(payload.get("requested_dimensions", RESEARCH_DIMENSION_WEIGHTS)),
            query_plan=list(payload.get("query_plan", [])),
            error_code=str(payload.get("error_code", "")),
            error_message=str(payload.get("error_message", "")),
            version=int(payload.get("version", 0)),
            started_at=str(payload.get("started_at", "")),
            finished_at=str(payload.get("finished_at", "")),
            created_at=str(payload.get("created_at", utc_now_iso())),
        )
        item.validate()
        return item


@dataclass(slots=True)
class CompanyResearchEvidenceV2:
    evidence_id: str
    summary: str
    source_url: str
    source_title: str
    source_family: str
    dimension: str
    source_category: str
    source_kind: str = ""
    provider_id: str = ""
    supplementary_only: bool = False
    research_topic: str = ""
    entity_id: str = ""
    opportunity_id: str = ""
    source_tier: str = SourceTier.UNKNOWN.value
    published_at: str = ""
    captured_at: str = field(default_factory=utc_now_iso)
    confidence: int = 0
    claim_type: str = EvidenceClaimType.REPORTED_CLAIM.value
    stance: str = EvidenceStance.NEUTRAL.value
    relation: str = EvidenceRelation.NEUTRAL.value
    verification_status: str = EvidenceVerificationStatus.PENDING.value
    criticality: str = EvidenceCriticality.NORMAL.value
    anonymous: bool = False
    content_hash: str = ""
    excerpt: str = ""
    supersedes_evidence_id: str = ""
    conclusion_id: str = ""
    contradiction_group_id: str = ""
    origin_kind: str = "source_document"
    legacy_category: str = ""
    migration_note: str = ""
    created_at: str = field(default_factory=utc_now_iso)

    def validate(self) -> None:
        self.evidence_id = _clean_text(self.evidence_id, "evidence_id", 128)
        self.entity_id = _clean_text(self.entity_id, "entity_id", 128)
        self.opportunity_id = _clean_text(self.opportunity_id, "opportunity_id", 128)
        self.summary = _clean_multiline(self.summary, "summary", 10_000)
        self.source_title = _clean_text(self.source_title, "source_title", 1_000)
        supplied_source_family = _clean_text(
            self.source_family, "source_family", 256
        )
        self.origin_kind = _clean_text(self.origin_kind, "origin_kind", 64)
        if not self.evidence_id or not self.summary or not self.source_title:
            raise ValueError("evidence id, summary and title are required")
        self.source_url = sanitize_public_reference_url(
            self.source_url,
            allow_legacy=self.origin_kind == "legacy_migration",
        )
        self.source_family = (
            supplied_source_family
            if self.origin_kind == "legacy_migration"
            else normalized_source_family(self.source_url)
        )
        if not self.source_family:
            raise ValueError("source family is required")
        self.dimension = _enum_value(self.dimension)
        if self.dimension not in RESEARCH_DIMENSION_WEIGHTS and not (
            self.origin_kind == "legacy_migration" and self.dimension == "unknown"
        ):
            raise ValueError("evidence dimension is invalid")
        self.research_topic = _enum_value(self.research_topic)
        if not self.research_topic:
            self.research_topic = (
                "unknown"
                if self.origin_kind == "legacy_migration"
                else DEFAULT_RESEARCH_TOPIC_BY_DIMENSION[self.dimension]
            )
        if self.research_topic == "unknown":
            if self.origin_kind != "legacy_migration":
                raise ValueError("unknown research topic is migration-only")
        elif self.research_topic not in RESEARCH_TOPIC_DIMENSIONS:
            raise ValueError("research_topic is invalid")
        elif RESEARCH_TOPIC_DIMENSIONS[self.research_topic] != self.dimension:
            raise ValueError("research_topic does not belong to the evidence dimension")
        self.source_category = _enum_value(self.source_category)
        if self.source_category not in {item.value for item in SourceCategory}:
            raise ValueError("source_category is invalid")
        if (
            self.source_category == SourceCategory.UNCLASSIFIED.value
            and self.origin_kind != "legacy_migration"
        ):
            raise ValueError("unclassified source category is migration-only")
        self.source_kind = _clean_text(self.source_kind, "source_kind", 100)
        self.provider_id = normalize_provider_identifier(self.provider_id)
        if self.source_kind and not re.fullmatch(
            r"[a-z0-9][a-z0-9_.-]*", self.source_kind
        ):
            raise ValueError(
                "source_kind must be a credential-free lowercase identifier"
            )
        # Commercial registry aggregators are an optional, authorized
        # supplementary lane.  This policy is derived from the typed source
        # kind instead of trusting a caller-controlled boolean, so a direct
        # repository caller cannot promote an aggregator into a primary fact
        # source by passing ``supplementary_only=False``.
        self.supplementary_only = bool(
            self.supplementary_only
            or self.source_kind == "commercial_registry_aggregator"
        )
        self.source_tier = _enum_value(self.source_tier)
        if self.source_tier not in {item.value for item in SourceTier}:
            raise ValueError("source_tier is invalid")
        self.published_at = _validate_published_at(self.published_at)
        self.captured_at = _validate_timestamp(self.captured_at, "captured_at")
        if type(self.confidence) is not int or not 0 <= self.confidence <= 100:
            raise ValueError("confidence must be between 0 and 100")
        self.claim_type = _enum_value(self.claim_type)
        if self.claim_type not in {item.value for item in EvidenceClaimType}:
            raise ValueError("claim_type is invalid")
        self.stance = _enum_value(self.stance)
        if self.stance not in {item.value for item in EvidenceStance}:
            raise ValueError("stance is invalid")
        self.relation = _enum_value(self.relation)
        if self.relation not in {item.value for item in EvidenceRelation}:
            raise ValueError("relation is invalid")
        self.verification_status = _enum_value(self.verification_status)
        if self.verification_status not in {item.value for item in EvidenceVerificationStatus}:
            raise ValueError("verification_status is invalid")
        self.criticality = _enum_value(self.criticality)
        if self.criticality not in {item.value for item in EvidenceCriticality}:
            raise ValueError("criticality is invalid")
        self.anonymous = bool(self.anonymous)
        self.content_hash = _clean_text(self.content_hash.lower(), "content_hash", 128)
        if self.content_hash and not re.fullmatch(r"[0-9a-f]{64}", self.content_hash):
            raise ValueError("content_hash must be a sha256 hex digest")
        self.excerpt = _clean_multiline(self.excerpt, "excerpt", 10_000)
        self.supersedes_evidence_id = _clean_text(
            self.supersedes_evidence_id, "supersedes_evidence_id", 128
        )
        self.conclusion_id = _clean_text(self.conclusion_id, "conclusion_id", 128)
        self.contradiction_group_id = _clean_text(
            self.contradiction_group_id, "contradiction_group_id", 128
        )
        self.legacy_category = _clean_text(self.legacy_category, "legacy_category", 100)
        self.migration_note = _clean_text(self.migration_note, "migration_note", 1_000)
        if self.origin_kind == "search_summary" and (
            self.claim_type != EvidenceClaimType.REPORTED_CLAIM.value
            or self.verification_status != EvidenceVerificationStatus.PENDING.value
        ):
            raise ValueError("search summaries must first be stored as pending reported claims")
        if self.source_category == SourceCategory.EMPLOYEE_REVIEW_INTERVIEW.value and (
            self.verification_status == EvidenceVerificationStatus.VERIFIED.value
            or self.claim_type == EvidenceClaimType.VERIFIED_FACT.value
        ):
            raise ValueError("employee review/interview evidence cannot be marked verified")
        if (
            self.research_topic == ResearchTopic.MANAGEMENT_PUBLIC_DIRECTION.value
            and self.source_category == SourceCategory.EMPLOYEE_REVIEW_INTERVIEW.value
        ):
            raise ValueError(
                "management public direction cannot be inferred from employee reviews"
            )
        if self.verification_status == EvidenceVerificationStatus.VERIFIED.value and (
            self.claim_type != EvidenceClaimType.VERIFIED_FACT.value
            or self.confidence < 70
            or not self.entity_id
        ):
            raise ValueError("verified evidence requires an entity, verified_fact and confidence >= 70")
        _validate_timestamp(self.created_at, "created_at")

    @property
    def is_key_negative(self) -> bool:
        return self.stance == EvidenceStance.NEGATIVE.value or self.criticality in {
            EvidenceCriticality.MAJOR.value,
            EvidenceCriticality.CRITICAL.value,
        }

    def semantic_dict(self) -> dict[str, Any]:
        self.validate()
        return {
            "entity_id": self.entity_id,
            "opportunity_id": self.opportunity_id,
            "summary": self.summary,
            "source_url": self.source_url,
            "source_title": self.source_title,
            "source_family": self.source_family,
            "dimension": self.dimension,
            "research_topic": self.research_topic,
            "source_category": self.source_category,
            "source_kind": self.source_kind,
            "provider_id": self.provider_id,
            "supplementary_only": self.supplementary_only,
            "source_tier": self.source_tier,
            "published_at": self.published_at,
            "captured_at": self.captured_at,
            "confidence": self.confidence,
            "claim_type": self.claim_type,
            "stance": self.stance,
            "relation": self.relation,
            "verification_status": self.verification_status,
            "criticality": self.criticality,
            "anonymous": self.anonymous,
            "content_hash": self.content_hash,
            "excerpt": self.excerpt,
            "supersedes_evidence_id": self.supersedes_evidence_id,
            "conclusion_id": self.conclusion_id,
            "contradiction_group_id": self.contradiction_group_id,
            "origin_kind": self.origin_kind,
            "legacy_category": self.legacy_category,
            "migration_note": self.migration_note,
        }

    def fingerprint(self) -> str:
        return semantic_fingerprint(self.semantic_dict())

    def to_storage_dict(self) -> dict[str, Any]:
        return self.semantic_dict()

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> CompanyResearchEvidenceV2:
        item = cls(
            evidence_id=str(payload.get("evidence_id", "")),
            entity_id=str(payload.get("entity_id", "")),
            opportunity_id=str(payload.get("opportunity_id", "")),
            summary=str(payload.get("summary", "")),
            source_url=str(payload.get("source_url", "")),
            source_title=str(payload.get("source_title", "")),
            source_family=str(payload.get("source_family", "")),
            dimension=str(payload.get("dimension", "unknown")),
            research_topic=str(payload.get("research_topic", "")),
            source_category=str(payload.get("source_category", "unclassified")),
            source_kind=str(payload.get("source_kind", "")),
            provider_id=str(payload.get("provider_id", "")),
            supplementary_only=bool(payload.get("supplementary_only", False)),
            source_tier=str(payload.get("source_tier", "unknown")),
            published_at=str(payload.get("published_at", "")),
            captured_at=str(payload.get("captured_at", utc_now_iso())),
            confidence=int(payload.get("confidence", 0)),
            claim_type=str(payload.get("claim_type", "reported_claim")),
            stance=str(payload.get("stance", "neutral")),
            relation=str(payload.get("relation", "neutral")),
            verification_status=str(payload.get("verification_status", "pending")),
            criticality=str(payload.get("criticality", "normal")),
            anonymous=bool(payload.get("anonymous", False)),
            content_hash=str(payload.get("content_hash", "")),
            excerpt=str(payload.get("excerpt", "")),
            supersedes_evidence_id=str(payload.get("supersedes_evidence_id", "")),
            conclusion_id=str(payload.get("conclusion_id", "")),
            contradiction_group_id=str(payload.get("contradiction_group_id", "")),
            origin_kind=str(payload.get("origin_kind", "source_document")),
            legacy_category=str(payload.get("legacy_category", "")),
            migration_note=str(payload.get("migration_note", "")),
            created_at=str(payload.get("created_at", utc_now_iso())),
        )
        item.validate()
        return item


@dataclass(slots=True)
class CompanyResearchConflict:
    conflict_id: str
    entity_id: str
    dimension: str
    evidence_ids: list[str]
    severity: str = ConflictSeverity.MINOR.value
    status: str = ConflictStatus.OPEN.value
    resolution_note: str = ""
    selected_evidence_ids: list[str] = field(default_factory=list)
    version: int = 0
    actor: str = ""
    created_at: str = field(default_factory=utc_now_iso)

    def validate(self) -> None:
        self.conflict_id = _clean_text(self.conflict_id, "conflict_id", 128)
        self.entity_id = _clean_text(self.entity_id, "entity_id", 128)
        self.dimension = _enum_value(self.dimension)
        if not self.conflict_id or not self.entity_id:
            raise ValueError("conflict_id and entity_id are required")
        if self.dimension not in RESEARCH_DIMENSION_WEIGHTS:
            raise ValueError("conflict dimension is invalid")
        self.evidence_ids = _normalized_unique_texts(
            self.evidence_ids, field_name="evidence_id", maximum_length=128
        )
        if len(self.evidence_ids) < 2:
            raise ValueError("a conflict requires at least two evidence records")
        self.severity = _enum_value(self.severity)
        if self.severity not in {item.value for item in ConflictSeverity}:
            raise ValueError("conflict severity is invalid")
        self.status = _enum_value(self.status)
        if self.status not in {item.value for item in ConflictStatus}:
            raise ValueError("conflict status is invalid")
        self.resolution_note = _clean_multiline(
            self.resolution_note, "resolution_note", 5_000
        )
        self.selected_evidence_ids = _normalized_unique_texts(
            self.selected_evidence_ids,
            field_name="selected_evidence_id",
            maximum_length=128,
        )
        if any(item not in self.evidence_ids for item in self.selected_evidence_ids):
            raise ValueError("selected evidence must belong to the conflict")
        if self.status != ConflictStatus.OPEN.value and not self.resolution_note:
            raise ValueError("resolved or dismissed conflict requires a resolution note")
        if self.version < 0:
            raise ValueError("version must not be negative")
        self.actor = _clean_text(self.actor, "actor", 100)
        _validate_timestamp(self.created_at, "created_at")

    def semantic_dict(self) -> dict[str, Any]:
        self.validate()
        return {
            "entity_id": self.entity_id,
            "dimension": self.dimension,
            "evidence_ids": list(self.evidence_ids),
            "severity": self.severity,
            "status": self.status,
            "resolution_note": self.resolution_note,
            "selected_evidence_ids": list(self.selected_evidence_ids),
        }

    def fingerprint(self) -> str:
        return semantic_fingerprint(self.semantic_dict())

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> CompanyResearchConflict:
        item = cls(
            conflict_id=str(payload.get("conflict_id", "")),
            entity_id=str(payload.get("entity_id", "")),
            dimension=str(payload.get("dimension", "")),
            evidence_ids=list(payload.get("evidence_ids", [])),
            severity=str(payload.get("severity", "minor")),
            status=str(payload.get("status", "open")),
            resolution_note=str(payload.get("resolution_note", "")),
            selected_evidence_ids=list(payload.get("selected_evidence_ids", [])),
            version=int(payload.get("version", 0)),
            actor=str(payload.get("actor", "")),
            created_at=str(payload.get("created_at", utc_now_iso())),
        )
        item.validate()
        return item


@dataclass(slots=True)
class CompanyResearchDimensionState:
    entity_id: str
    dimension: str
    state: str = DimensionState.UNKNOWN.value
    refresh_interval_days: int = 0
    last_refreshed_at: str = ""
    next_refresh_at: str = ""
    evidence_ids: list[str] = field(default_factory=list)
    unresolved_conflict_ids: list[str] = field(default_factory=list)
    note: str = ""
    version: int = 0
    actor: str = ""
    created_at: str = field(default_factory=utc_now_iso)

    def validate(self) -> None:
        self.entity_id = _clean_text(self.entity_id, "entity_id", 128)
        self.dimension = _enum_value(self.dimension)
        if not self.entity_id or self.dimension not in RESEARCH_DIMENSION_WEIGHTS:
            raise ValueError("entity_id and a valid dimension are required")
        self.state = _enum_value(self.state)
        if self.state not in {item.value for item in DimensionState}:
            raise ValueError("dimension state is invalid")
        if self.refresh_interval_days == 0:
            self.refresh_interval_days = DEFAULT_DIMENSION_REFRESH_DAYS[self.dimension]
        if (
            type(self.refresh_interval_days) is not int
            or not 1 <= self.refresh_interval_days <= 3_650
        ):
            raise ValueError("refresh_interval_days must be between 1 and 3650")
        self.last_refreshed_at = _validate_timestamp(
            self.last_refreshed_at, "last_refreshed_at", optional=True
        )
        self.next_refresh_at = _validate_timestamp(
            self.next_refresh_at, "next_refresh_at", optional=True
        )
        self.evidence_ids = _normalized_unique_texts(
            self.evidence_ids, field_name="evidence_id", maximum_length=128
        )
        self.unresolved_conflict_ids = _normalized_unique_texts(
            self.unresolved_conflict_ids,
            field_name="conflict_id",
            maximum_length=128,
        )
        if self.state in {DimensionState.VERIFIED.value, DimensionState.REPORTED.value} and not self.evidence_ids:
            raise ValueError("verified/reported dimension state requires evidence")
        if self.state == DimensionState.CONFLICT.value and not self.unresolved_conflict_ids:
            raise ValueError("conflict dimension state requires an open conflict")
        self.note = _clean_multiline(self.note, "note", 2_000)
        if self.version < 0:
            raise ValueError("version must not be negative")
        self.actor = _clean_text(self.actor, "actor", 100)
        _validate_timestamp(self.created_at, "created_at")

    def semantic_dict(self) -> dict[str, Any]:
        self.validate()
        return {
            "state": self.state,
            "refresh_interval_days": self.refresh_interval_days,
            "last_refreshed_at": self.last_refreshed_at,
            "next_refresh_at": self.next_refresh_at,
            "evidence_ids": list(self.evidence_ids),
            "unresolved_conflict_ids": list(self.unresolved_conflict_ids),
            "note": self.note,
        }

    def fingerprint(self) -> str:
        return semantic_fingerprint(self.semantic_dict())

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> CompanyResearchDimensionState:
        item = cls(
            entity_id=str(payload.get("entity_id", "")),
            dimension=str(payload.get("dimension", "")),
            state=str(payload.get("state", "unknown")),
            refresh_interval_days=int(payload.get("refresh_interval_days", 0)),
            last_refreshed_at=str(payload.get("last_refreshed_at", "")),
            next_refresh_at=str(payload.get("next_refresh_at", "")),
            evidence_ids=list(payload.get("evidence_ids", [])),
            unresolved_conflict_ids=list(payload.get("unresolved_conflict_ids", [])),
            note=str(payload.get("note", "")),
            version=int(payload.get("version", 0)),
            actor=str(payload.get("actor", "")),
            created_at=str(payload.get("created_at", utc_now_iso())),
        )
        item.validate()
        return item


@dataclass(slots=True)
class Company360Snapshot:
    snapshot_id: str
    entity_id: str
    input_fingerprint: str
    completion_percent: float
    readiness_status: str
    payload: dict[str, Any]
    version: int = 0
    created_at: str = field(default_factory=utc_now_iso)

    def validate(self) -> None:
        self.snapshot_id = _clean_text(self.snapshot_id, "snapshot_id", 128)
        self.entity_id = _clean_text(self.entity_id, "entity_id", 128)
        self.input_fingerprint = _clean_text(
            self.input_fingerprint.lower(), "input_fingerprint", 64
        )
        if not self.snapshot_id or not self.entity_id:
            raise ValueError("snapshot_id and entity_id are required")
        if not re.fullmatch(r"[0-9a-f]{64}", self.input_fingerprint):
            raise ValueError("input_fingerprint must be a sha256 hex digest")
        if not isinstance(self.completion_percent, (int, float)) or not 0 <= float(
            self.completion_percent
        ) <= 100:
            raise ValueError("completion_percent must be between 0 and 100")
        self.readiness_status = _clean_text(self.readiness_status, "readiness_status", 32)
        if self.readiness_status not in {"ready", "researching"}:
            raise ValueError("readiness_status is invalid")
        if not isinstance(self.payload, dict):
            raise ValueError("snapshot payload must be an object")
        if self.version < 0:
            raise ValueError("version must not be negative")
        _validate_timestamp(self.created_at, "created_at")

    def to_public_dict(self) -> dict[str, Any]:
        self.validate()
        return {
            "contractVersion": COMPANY_RESEARCH_V2_CONTRACT_VERSION,
            "snapshotId": self.snapshot_id,
            "entityId": self.entity_id,
            "version": self.version,
            "inputFingerprint": self.input_fingerprint,
            "completionPercent": self.completion_percent,
            "readinessStatus": self.readiness_status,
            **self.payload,
            "createdAt": self.created_at,
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> Company360Snapshot:
        item = cls(
            snapshot_id=str(payload.get("snapshot_id", "")),
            entity_id=str(payload.get("entity_id", "")),
            input_fingerprint=str(payload.get("input_fingerprint", "")),
            completion_percent=float(payload.get("completion_percent", 0)),
            readiness_status=str(payload.get("readiness_status", "researching")),
            payload=dict(payload.get("payload", {})),
            version=int(payload.get("version", 0)),
            created_at=str(payload.get("created_at", utc_now_iso())),
        )
        item.validate()
        return item
