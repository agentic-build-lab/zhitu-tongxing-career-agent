from __future__ import annotations

from collections import defaultdict
from dataclasses import asdict, dataclass, is_dataclass
from datetime import datetime, timezone
from hashlib import sha256
import json
import re
from typing import Any, Iterable, Mapping
from urllib.parse import parse_qsl, urlparse

from .candidate_evidence import CandidateEvidenceService
from .career_models import CandidateProfile, JobOpportunity, JobRequirement
from .career_store import CareerRepository
from .job_requirement_ledger import (
    RESPONSIBILITY_THEME_CODES,
    SKILL_CATALOG,
    candidate_text_covers_skill,
    education_requirement_satisfied,
    responsibility_theme_names,
)


REQUIREMENT_INTELLIGENCE_CONTRACT_VERSION = "2.0"

REQUIREMENT_CATEGORIES: tuple[tuple[str, str], ...] = (
    ("responsibility", "入职后职责"),
    ("required_skill", "必需技能"),
    ("preferred_skill", "加分技能"),
    ("education", "学历"),
    ("major", "专业"),
    ("experience_years", "年限"),
    ("language", "语言"),
    ("certificate", "证书"),
    ("soft_skill", "软技能"),
    ("work_condition", "工作条件"),
    ("interview_format", "面试方式"),
    ("written_test", "笔试"),
    ("hr_supplement", "HR 后续补充"),
    ("unknown", "未知项"),
)
CATEGORY_LABELS = dict(REQUIREMENT_CATEGORIES)
CATEGORY_ORDER = {
    category: index for index, (category, _label) in enumerate(REQUIREMENT_CATEGORIES)
}

CANDIDATE_STATE_CATALOG: tuple[tuple[str, str], ...] = (
    ("confirmed_mastery", "已确认掌握"),
    ("declared_only", "只有声明"),
    ("weak_evidence", "证据较弱"),
    ("not_mastered", "尚未掌握"),
    ("not_quickly_learnable", "不可快速补齐"),
)
CANDIDATE_STATE_LABELS = dict(CANDIDATE_STATE_CATALOG)

COMPETENCY_CATEGORIES = frozenset(
    {
        "required_skill",
        "preferred_skill",
        "language",
        "certificate",
        "soft_skill",
    }
)
HARD_CONSTRAINT_CATEGORIES = frozenset(
    {"education", "major", "experience_years", "work_condition"}
)
LEARNING_ELIGIBLE_CATEGORIES = frozenset(
    {
        "required_skill",
        "preferred_skill",
        "language",
        "certificate",
        "soft_skill",
    }
)
INTERVIEW_RELEVANT_CATEGORIES = frozenset(
    {
        "responsibility",
        "required_skill",
        "preferred_skill",
        "language",
        "certificate",
        "soft_skill",
        "interview_format",
        "written_test",
        "hr_supplement",
    }
)
MARKET_ELIGIBLE_SOURCE_KINDS = frozenset(
    {"jd", "hr_chat", "manual", "research"}
)
MAX_COMPANY_OPPORTUNITIES = 200
MAX_COMPANY_REQUIREMENTS = 500

MAJOR_PATTERNS = (
    "计算机",
    "软件工程",
    "人工智能",
    "自动化",
    "电子信息",
    "数学",
    "统计",
    "通信工程",
    "电气工程",
    "控制科学",
    "相关专业",
)
SOFT_SKILL_PATTERNS: dict[str, tuple[str, ...]] = {
    "沟通表达": ("沟通", "表达"),
    "团队协作": ("团队协作", "团队合作", "跨团队", "跨部门协作"),
    "责任心": ("责任心", "责任感"),
    "自驱力": ("自驱", "主动性"),
    "学习能力": ("学习能力", "快速学习"),
    "抗压能力": ("抗压", "承压"),
    "逻辑与问题解决": ("逻辑思维", "解决问题", "问题分析"),
}


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _normalized_text(value: object) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def _semantic_key(value: object) -> str:
    return re.sub(r"[^0-9a-z\u4e00-\u9fff]+", "", _normalized_text(value).casefold())


def _semantic_fingerprint(value: Any) -> str:
    material = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return sha256(material.encode("utf-8")).hexdigest()


def _stable_id(prefix: str, *parts: object) -> str:
    material = "|".join(_normalized_text(part) for part in parts)
    return f"{prefix}_{sha256(material.encode('utf-8')).hexdigest()[:20]}"


def _safe_public_url(value: object) -> str:
    normalized = _normalized_text(value)
    if not normalized or len(normalized) > 2_000:
        return ""
    parsed = urlparse(normalized)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return ""
    if parsed.username or parsed.password:
        return ""
    sensitive_query_keys = {
        "access_token",
        "api_key",
        "apikey",
        "auth",
        "authorization",
        "cookie",
        "key",
        "password",
        "secret",
        "session",
        "sessionid",
        "signature",
        "token",
    }
    if any(
        key.casefold() in sensitive_query_keys
        for key, _value in parse_qsl(parsed.query, keep_blank_values=True)
    ):
        return ""
    return normalized


def _sentences(text: str) -> list[str]:
    parts = re.split(r"[\r\n。；;]+|(?=\d+[、.])", text)
    return list(
        dict.fromkeys(
            _normalized_text(item).strip("-•· ")
            for item in parts
            if _normalized_text(item).strip("-•· ")
        )
    )


def _necessity(value: str) -> str:
    if value == "required":
        return "required"
    if value == "preferred":
        return "preferred"
    return "descriptive"


def _necessity_rank(value: str) -> int:
    return {"required": 0, "preferred": 1, "descriptive": 2}.get(value, 3)


def _public_mapping(value: object) -> dict[str, Any]:
    if isinstance(value, Mapping):
        return dict(value)
    serializer = getattr(value, "to_public_dict", None)
    if callable(serializer):
        payload = serializer()
        return dict(payload) if isinstance(payload, Mapping) else {}
    if is_dataclass(value):
        payload = asdict(value)
        return dict(payload) if isinstance(payload, Mapping) else {}
    return {}


@dataclass(frozen=True, slots=True)
class _CompanyIdentity:
    opportunity_id: str
    sample_key: str
    state: str
    entity_id: str
    legal_name: str
    reason: str

    @property
    def verified(self) -> bool:
        return self.state == "verified" and bool(self.entity_id)

    def to_public_dict(self) -> dict[str, object]:
        return {
            "state": self.state,
            "entityId": self.entity_id or None,
            "legalName": self.legal_name,
            "crossJobSharingAllowed": self.verified,
            "reason": self.reason,
        }


class RequirementIntelligenceV2Service:
    """Build one safe, read-only requirement contract for all local consumers.

    The service reads the existing requirement ledger and confirmed candidate
    evidence on every call. It neither performs external research nor creates
    learning plans. Company requirements are shared across opportunities only
    when the optional Company Research v2 repository returns a stable verified
    entity for each opportunity.
    """

    def __init__(self, repository: CareerRepository) -> None:
        self.repository = repository

    def build(
        self,
        opportunity_id: str,
        *,
        profile_id: str = "primary",
        market_limit: int = 100,
    ) -> dict[str, Any]:
        normalized_opportunity_id = _normalized_text(opportunity_id)
        if not normalized_opportunity_id:
            raise ValueError("opportunityId is required")
        opportunity = self.repository.get_opportunity(normalized_opportunity_id)
        if opportunity is None:
            raise ValueError("岗位不存在")
        context = self._build_context(
            profile_id=profile_id,
            extra_opportunity=opportunity,
        )
        market = self._build_market_snapshot(
            context,
            limit=self._market_limit(market_limit),
        )
        job_panel = self._build_job_panel(
            opportunity,
            context["requirementsByOpportunity"][normalized_opportunity_id],
            market,
        )
        company_panel = self._build_company_panel(
            opportunity,
            context,
            market,
        )
        input_fingerprint = _semantic_fingerprint(
            {
                "contractVersion": REQUIREMENT_INTELLIGENCE_CONTRACT_VERSION,
                "profileId": profile_id,
                "candidateEvidenceFingerprint": context[
                    "candidateEvidenceFingerprint"
                ],
                "jobPanel": job_panel,
                "companyPanel": company_panel,
                "marketFingerprint": market["inputFingerprint"],
            }
        )
        consumers = self._build_consumer_views(
            opportunity,
            job_panel["requirements"],
            market,
            input_fingerprint=input_fingerprint,
        )
        return {
            "contractVersion": REQUIREMENT_INTELLIGENCE_CONTRACT_VERSION,
            "inputFingerprint": input_fingerprint,
            "generatedAt": _utc_now(),
            "profileId": profile_id,
            "jobPanel": job_panel,
            "companyPanel": company_panel,
            "market": market,
            "consumerViews": consumers,
            "candidateStateCatalog": [
                {"code": code, "label": label}
                for code, label in CANDIDATE_STATE_CATALOG
            ],
            "safety": {
                "readOnly": True,
                "externalSearch": False,
                "externalWrite": False,
                "learningPlansAutoActivated": False,
                "hardConstraintsNeverBecomeLearningTasks": True,
                "companyNameDeduplicationAllowed": False,
            },
        }

    def job_panel(
        self,
        opportunity_id: str,
        *,
        profile_id: str = "primary",
    ) -> dict[str, Any]:
        return self.build(opportunity_id, profile_id=profile_id)["jobPanel"]

    def company_panel(
        self,
        opportunity_id: str,
        *,
        profile_id: str = "primary",
    ) -> dict[str, Any]:
        return self.build(opportunity_id, profile_id=profile_id)["companyPanel"]

    def market_snapshot(
        self,
        *,
        profile_id: str = "primary",
        limit: int = 100,
    ) -> dict[str, Any]:
        return self._build_market_snapshot(
            self._build_context(profile_id=profile_id),
            limit=self._market_limit(limit),
        )

    @staticmethod
    def _market_limit(value: int) -> int:
        if type(value) is not int or not 1 <= value <= 200:
            raise ValueError("limit must be an integer between 1 and 200")
        return value

    def _build_context(
        self,
        *,
        profile_id: str,
        extra_opportunity: JobOpportunity | None = None,
    ) -> dict[str, Any]:
        if profile_id != "primary":
            raise PermissionError("only the primary candidate profile is available")
        profile = self.repository.load_profile(profile_id)
        evidence = CandidateEvidenceService(self.repository).confirmed_snapshot(
            profile_id,
            purpose="analysis",
        )
        market_opportunities = [
            item
            for item in self.repository.list_opportunities()
            if self._market_eligible_opportunity(item)
        ]
        by_id = {item.opportunity_id: item for item in market_opportunities}
        if extra_opportunity is not None:
            by_id.setdefault(extra_opportunity.opportunity_id, extra_opportunity)
        opportunities = [by_id[key] for key in sorted(by_id)]
        identities = {
            item.opportunity_id: self._company_identity(item)
            for item in opportunities
        }
        requirements_by_opportunity = {
            item.opportunity_id: self._requirement_items(
                item,
                profile=profile,
                confirmed_claims=[
                    claim
                    for claim in evidence.get("claims", [])
                    if isinstance(claim, dict)
                ],
            )
            for item in opportunities
        }
        return {
            "profile": profile,
            "candidateEvidenceFingerprint": str(evidence.get("fingerprint", "")),
            "marketOpportunityIds": {
                item.opportunity_id for item in market_opportunities
            },
            "opportunities": opportunities,
            "identities": identities,
            "requirementsByOpportunity": requirements_by_opportunity,
        }

    @staticmethod
    def _market_eligible_opportunity(opportunity: JobOpportunity) -> bool:
        status = getattr(opportunity.status, "value", str(opportunity.status))
        return (
            status not in {"rejected", "archived"}
            and opportunity.data_quality_state != "stale"
        )

    def _company_identity(self, opportunity: JobOpportunity) -> _CompanyIdentity:
        fallback = _CompanyIdentity(
            opportunity_id=opportunity.opportunity_id,
            sample_key=f"unverified_opportunity:{opportunity.opportunity_id}",
            state="unverified",
            entity_id="",
            legal_name=opportunity.company_name,
            reason=(
                "No stable verified Company Research v2 entity is bound; "
                "this opportunity remains an independent company sample."
            ),
        )
        factory = getattr(self.repository, "company_research_v2", None)
        if not callable(factory):
            return fallback
        try:
            research_repository = factory()
            resolver = getattr(
                research_repository,
                "shared_entity_for_opportunity",
                None,
            )
            if not callable(resolver):
                return fallback
            entity = resolver(opportunity.opportunity_id)
        except Exception:
            return _CompanyIdentity(
                **{
                    **asdict(fallback),
                    "reason": (
                        "Company Research v2 identity lookup was unavailable; "
                        "cross-job sharing remains disabled."
                    ),
                }
            )
        if entity is None:
            return fallback
        payload = _public_mapping(entity)
        entity_id = _normalized_text(
            getattr(entity, "entity_id", "") or payload.get("entityId", "")
        )
        legal_name = _normalized_text(
            getattr(entity, "legal_name", "") or payload.get("legalName", "")
        )
        verification_status = _normalized_text(
            getattr(entity, "verification_status", "")
            or payload.get("verificationStatus", "")
        )
        stable_identity_key = _normalized_text(
            getattr(entity, "stable_identity_key", "")
            or payload.get("stableIdentityKey", "")
        )
        stable_and_verified = bool(
            getattr(entity, "is_stable_and_verified", False)
        ) or bool(
            entity_id
            and verification_status == "verified"
            and stable_identity_key
        )
        if not stable_and_verified or not entity_id:
            return fallback
        return _CompanyIdentity(
            opportunity_id=opportunity.opportunity_id,
            sample_key=f"verified_entity:{entity_id}",
            state="verified",
            entity_id=entity_id,
            legal_name=legal_name or opportunity.company_name,
            reason="Stable verified Company Research v2 entity permits cross-job sharing.",
        )

    def _requirement_items(
        self,
        opportunity: JobOpportunity,
        *,
        profile: CandidateProfile,
        confirmed_claims: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        persisted = self.repository.list_job_requirements(
            opportunity.opportunity_id
        )
        items = [
            self._persisted_item(
                requirement,
                opportunity,
                profile=profile,
                confirmed_claims=confirmed_claims,
            )
            for requirement in persisted
        ]
        items.extend(
            self._derived_items(
                opportunity,
                profile=profile,
                confirmed_claims=confirmed_claims,
            )
        )
        deduplicated: dict[tuple[str, str, str, str], dict[str, Any]] = {}
        for item in items:
            key = (
                str(item["category"]),
                _semantic_key(item["canonicalName"]),
                _semantic_key(item["originalText"]),
                str(item["sourceKind"]),
            )
            existing = deduplicated.get(key)
            if existing is None or (
                bool(existing.get("derived")) and not bool(item.get("derived"))
            ):
                deduplicated[key] = item
        result = list(deduplicated.values())
        result.sort(
            key=lambda item: (
                CATEGORY_ORDER.get(str(item["category"]), 999),
                _necessity_rank(str(item["necessity"])),
                _semantic_key(item["canonicalName"]),
                str(item["requirementId"]),
            )
        )
        return result

    def _persisted_item(
        self,
        requirement: JobRequirement,
        opportunity: JobOpportunity,
        *,
        profile: CandidateProfile,
        confirmed_claims: list[dict[str, Any]],
    ) -> dict[str, Any]:
        category = self._category_for_requirement(requirement)
        item = self._base_item(
            requirement_id=requirement.requirement_id,
            opportunity=opportunity,
            category=category,
            canonical_name=requirement.canonical_name,
            original_text=requirement.requirement_text,
            necessity=_necessity(requirement.importance),
            learnability=requirement.learnability,
            source_kind=requirement.source_kind,
            captured_at=requirement.captured_at,
            confidence=requirement.confidence,
            derived=False,
        )
        item["candidateComparison"] = self._candidate_comparison(
            item,
            profile=profile,
            confirmed_claims=confirmed_claims,
        )
        return item

    def _derived_items(
        self,
        opportunity: JobOpportunity,
        *,
        profile: CandidateProfile,
        confirmed_claims: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        derived: list[dict[str, Any]] = []

        def add(
            category: str,
            canonical_name: str,
            original_text: str,
            *,
            necessity: str = "descriptive",
            learnability: str = "unknown",
            source_kind: str = "jd",
            confidence: int = 85,
        ) -> None:
            original = _normalized_text(original_text)
            canonical = _normalized_text(canonical_name)
            if not original or not canonical:
                return
            requirement_id = _stable_id(
                "requirement_v2",
                opportunity.opportunity_id,
                category,
                canonical,
                original,
                source_kind,
            )
            item = self._base_item(
                requirement_id=requirement_id,
                opportunity=opportunity,
                category=category,
                canonical_name=canonical,
                original_text=original,
                necessity=necessity,
                learnability=learnability,
                source_kind=source_kind,
                captured_at=(opportunity.updated_at or opportunity.captured_at),
                confidence=confidence,
                derived=True,
            )
            item["candidateComparison"] = self._candidate_comparison(
                item,
                profile=profile,
                confirmed_claims=confirmed_claims,
            )
            derived.append(item)

        for sentence in _sentences(opportunity.jd_text):
            if "专业" in sentence:
                matches = [value for value in MAJOR_PATTERNS if value in sentence]
                if matches:
                    add(
                        "major",
                        " / ".join(matches),
                        sentence,
                        necessity=(
                            "preferred"
                            if any(marker in sentence for marker in ("优先", "加分"))
                            else "required"
                        ),
                        learnability="constraint",
                        confidence=92,
                    )
            for canonical, aliases in SOFT_SKILL_PATTERNS.items():
                if any(alias in sentence for alias in aliases):
                    add(
                        "soft_skill",
                        canonical,
                        sentence,
                        necessity=(
                            "preferred"
                            if any(marker in sentence for marker in ("优先", "加分"))
                            else "required"
                        ),
                        learnability="medium",
                        confidence=86,
                    )

        if opportunity.work_schedule.strip():
            add(
                "work_condition",
                "工作安排",
                opportunity.work_schedule,
                learnability="constraint",
                confidence=90,
            )
        if opportunity.interview_format.strip():
            add(
                "interview_format",
                "面试方式",
                opportunity.interview_format,
                confidence=90,
            )
        if opportunity.written_test.strip():
            add(
                "written_test",
                "笔试安排",
                opportunity.written_test,
                confidence=90,
            )
        if not any(item["category"] == "responsibility" for item in derived):
            for sentence in _sentences(opportunity.role_responsibilities):
                add(
                    "responsibility",
                    sentence[:120],
                    sentence,
                    necessity="descriptive",
                    confidence=88,
                )
        return derived

    @staticmethod
    def _category_for_requirement(requirement: JobRequirement) -> str:
        if requirement.category == "skill":
            if requirement.importance == "required":
                return "required_skill"
            if requirement.importance == "preferred":
                return "preferred_skill"
            return "unknown"
        direct = {
            "responsibility": "responsibility",
            "education": "education",
            "experience": "experience_years",
            "language": "language",
            "certificate": "certificate",
            "work_condition": "work_condition",
        }
        if requirement.category in direct:
            return direct[requirement.category]
        text = " ".join(
            (requirement.canonical_name, requirement.requirement_text)
        ).casefold()
        if requirement.source_kind == "hr_chat":
            return "hr_supplement"
        if "专业" in text:
            return "major"
        if any(alias in text for values in SOFT_SKILL_PATTERNS.values() for alias in values):
            return "soft_skill"
        if "面试" in text:
            return "interview_format"
        if any(marker in text for marker in ("笔试", "机考", "在线测评", "作业题")):
            return "written_test"
        return "unknown"

    def _base_item(
        self,
        *,
        requirement_id: str,
        opportunity: JobOpportunity,
        category: str,
        canonical_name: str,
        original_text: str,
        necessity: str,
        learnability: str,
        source_kind: str,
        captured_at: str,
        confidence: int,
        derived: bool,
    ) -> dict[str, Any]:
        public_url = (
            _safe_public_url(opportunity.source_url)
            if source_kind in {"jd", "research"}
            else ""
        )
        hard_constraint = (
            category in HARD_CONSTRAINT_CATEGORIES
            or learnability == "constraint"
        )
        market_eligible = source_kind in MARKET_ELIGIBLE_SOURCE_KINDS
        return {
            "requirementId": requirement_id,
            "opportunityId": opportunity.opportunity_id,
            "category": category if category in CATEGORY_LABELS else "unknown",
            "categoryLabel": CATEGORY_LABELS.get(category, CATEGORY_LABELS["unknown"]),
            "canonicalName": _normalized_text(canonical_name)[:200],
            "originalText": _normalized_text(original_text)[:1_500],
            "necessity": necessity,
            "learnability": learnability,
            "hardConstraint": hard_constraint,
            "learningTaskEligible": bool(
                category in LEARNING_ELIGIBLE_CATEGORIES
                and not hard_constraint
                and source_kind != "model"
            ),
            "sourceKind": source_kind,
            "capturedAt": captured_at,
            "confidence": max(0, min(int(confidence), 100)),
            "derived": derived,
            "eligibleForMarketStatistics": market_eligible,
            "source": {
                "referenceType": "job_requirement",
                "referenceId": requirement_id,
                "opportunityId": opportunity.opportunity_id,
                "publicUrl": public_url or None,
                "sourceTitle": (
                    _normalized_text(opportunity.source_title) or None
                    if public_url
                    else None
                ),
                "certainty": (
                    "model_inference"
                    if source_kind == "model"
                    else (
                        "reported_claim"
                        if source_kind == "research"
                        else "reported_requirement"
                    )
                ),
                "safeForLocalConsumers": True,
            },
        }

    def _candidate_comparison(
        self,
        item: dict[str, Any],
        *,
        profile: CandidateProfile,
        confirmed_claims: list[dict[str, Any]],
    ) -> dict[str, Any] | None:
        category = str(item["category"])
        canonical = str(item["canonicalName"])
        original = str(item["originalText"])
        matching_claims = [
            claim
            for claim in confirmed_claims
            if self._claim_matches(canonical, original, claim)
        ]
        evidence_refs = [
            {
                "claimId": str(claim.get("claimId", "")),
                "evidenceId": str(claim.get("evidenceId", "")),
                "evidenceType": str(claim.get("evidenceType", "")),
            }
            for claim in matching_claims
        ]
        strong_claims = [
            claim
            for claim in matching_claims
            if str(claim.get("sourceRef", "")).strip()
            and (
                str(claim.get("evidenceType", ""))
                in {"project", "work", "publication", "certificate", "education"}
                or bool(claim.get("metrics"))
            )
        ]

        state: str | None = None
        basis = "not_applicable"
        if strong_claims:
            state = "confirmed_mastery"
            basis = "confirmed_candidate_evidence"
        elif matching_claims:
            state = "weak_evidence"
            basis = "confirmed_claim_without_strong_artifact"
        elif category in COMPETENCY_CATEGORIES:
            profile_text = self._profile_text(profile)
            if self._candidate_text_matches(canonical, original, profile_text):
                state = "declared_only"
                basis = "candidate_profile_declaration"
            elif str(item["learnability"]) in {"long", "constraint"}:
                state = "not_quickly_learnable"
                basis = "missing_and_not_quickly_learnable"
            else:
                state = "not_mastered"
                basis = "no_candidate_evidence"
        elif category == "education":
            if education_requirement_satisfied(profile.education, canonical):
                state = "declared_only"
                basis = "candidate_profile_declaration"
            else:
                state = "not_quickly_learnable"
                basis = "hard_constraint_not_confirmed"
        elif category == "major":
            if self._candidate_text_matches(
                canonical,
                original,
                profile.major.casefold(),
            ):
                state = "declared_only"
                basis = "candidate_profile_declaration"
            else:
                state = "not_quickly_learnable"
                basis = "hard_constraint_not_confirmed"
        elif category in {"experience_years", "work_condition"}:
            state = "not_quickly_learnable"
            basis = "hard_constraint_not_safely_inferred"
        if state is None:
            return None
        return {
            "state": state,
            "label": CANDIDATE_STATE_LABELS[state],
            "basis": basis,
            "evidenceRefs": evidence_refs,
        }

    @staticmethod
    def _profile_text(profile: CandidateProfile) -> str:
        return " ".join(
            [
                *profile.skills,
                profile.projects,
                profile.work_experience,
                profile.certificates,
                profile.capability_summary,
                profile.education,
                profile.major,
            ]
        ).casefold()

    @staticmethod
    def _candidate_text_matches(
        canonical: str,
        original: str,
        candidate_text: str,
    ) -> bool:
        if canonical in SKILL_CATALOG:
            return candidate_text_covers_skill(canonical, candidate_text)
        canonical_key = _semantic_key(canonical)
        if canonical_key and canonical_key in _semantic_key(candidate_text):
            return True
        tokens = [
            token
            for token in re.split(r"[/、，,\s]+", canonical)
            if len(_semantic_key(token)) >= 2
        ]
        return bool(tokens) and any(
            _semantic_key(token) in _semantic_key(candidate_text)
            for token in tokens
        )

    def _claim_matches(
        self,
        canonical: str,
        original: str,
        claim: dict[str, Any],
    ) -> bool:
        claim_text = " ".join(
            [
                str(claim.get("statement", "")),
                str(claim.get("canonicalName", "")),
                *[str(value) for value in claim.get("skills", [])],
                *[str(value) for value in claim.get("technicalStack", [])],
                *[str(value) for value in claim.get("tags", [])],
            ]
        ).casefold()
        return self._candidate_text_matches(canonical, original, claim_text)

    def _build_market_snapshot(
        self,
        context: dict[str, Any],
        *,
        limit: int,
    ) -> dict[str, Any]:
        market_ids: set[str] = context["marketOpportunityIds"]
        opportunities = [
            item
            for item in context["opportunities"]
            if item.opportunity_id in market_ids
        ]
        identities: dict[str, _CompanyIdentity] = context["identities"]
        requirements_by_opportunity: dict[str, list[dict[str, Any]]] = context[
            "requirementsByOpportunity"
        ]
        buckets: dict[
            tuple[str, str],
            dict[str, Any],
        ] = {}
        jobs_with_requirements: set[str] = set()
        for opportunity in opportunities:
            items = requirements_by_opportunity[opportunity.opportunity_id]
            if any(item["eligibleForMarketStatistics"] for item in items):
                jobs_with_requirements.add(opportunity.opportunity_id)
            for item in items:
                if not item["eligibleForMarketStatistics"]:
                    continue
                for signal in self._market_signals(item):
                    key = (signal["category"], signal["signalId"])
                    bucket = buckets.setdefault(
                        key,
                        {
                            "category": signal["category"],
                            "categoryLabel": CATEGORY_LABELS[signal["category"]],
                            "signalId": signal["signalId"],
                            "canonicalName": signal["canonicalName"],
                            "occurrences": [],
                        },
                    )
                    bucket["occurrences"].append(
                        {
                            "opportunity": opportunity,
                            "identity": identities[opportunity.opportunity_id],
                            "item": item,
                        }
                    )

        company_sample_keys = {
            identities[item.opportunity_id].sample_key for item in opportunities
        }
        all_statistics = [
            self._market_statistic(
                bucket,
                eligible_job_count=len(opportunities),
                company_sample_count=len(company_sample_keys),
            )
            for bucket in buckets.values()
        ]
        all_statistics.sort(
            key=lambda item: (
                CATEGORY_ORDER.get(str(item["category"]), 999),
                -int(item["jobCount"]),
                -int(item["companyCount"]),
                _semantic_key(item["canonicalName"]),
            )
        )
        sample_dates = [
            str(item["capturedAt"])
            for opportunity in opportunities
            for item in requirements_by_opportunity[opportunity.opportunity_id]
            if item["eligibleForMarketStatistics"] and item["capturedAt"]
        ]
        verified_opportunities = sum(
            1 for item in opportunities if identities[item.opportunity_id].verified
        )
        semantic_payload = {
            "contractVersion": REQUIREMENT_INTELLIGENCE_CONTRACT_VERSION,
            "eligibleOpportunityIds": [item.opportunity_id for item in opportunities],
            "identitySamples": {
                item.opportunity_id: identities[item.opportunity_id].sample_key
                for item in opportunities
            },
            "statistics": all_statistics,
            "candidateEvidenceFingerprint": context[
                "candidateEvidenceFingerprint"
            ],
        }
        statistics = all_statistics[:limit]
        market_common = [
            item
            for item in statistics
            if item["jobCount"] >= 2 and item["companyCount"] >= 2
        ]
        return {
            "contractVersion": REQUIREMENT_INTELLIGENCE_CONTRACT_VERSION,
            "inputFingerprint": _semantic_fingerprint(semantic_payload),
            "coverage": {
                "eligibleJobCount": len(opportunities),
                "jobsWithStructuredRequirements": len(jobs_with_requirements),
                "jobCoveragePercent": round(
                    len(jobs_with_requirements) / max(1, len(opportunities)) * 100
                ),
                "deduplicatedCompanySampleCount": len(company_sample_keys),
                "totalSignalCount": len(all_statistics),
                "returnedSignalCount": len(statistics),
                "truncated": len(all_statistics) > len(statistics),
            },
            "sampleWindow": {
                "from": min(sample_dates) if sample_dates else None,
                "to": max(sample_dates) if sample_dates else None,
            },
            "identity": {
                "verifiedOpportunityCount": verified_opportunities,
                "unverifiedOpportunityCount": (
                    len(opportunities) - verified_opportunities
                ),
                "companyNameDeduplicationAllowed": False,
                "deduplicationPolicy": (
                    "Verified T-005 entity IDs are shared; every unverified "
                    "opportunity remains an independent company sample."
                ),
            },
            "statistics": statistics,
            "marketCommonSignals": market_common,
            "sharedConsumerSignals": {
                "interview": [
                    self._consumer_signal(item)
                    for item in market_common
                    if item["category"] in INTERVIEW_RELEVANT_CATEGORIES
                ],
                "learning": [
                    self._consumer_signal(item)
                    for item in market_common
                    if item["category"] in LEARNING_ELIGIBLE_CATEGORIES
                ],
            },
        }

    @staticmethod
    def _market_signals(item: dict[str, Any]) -> list[dict[str, str]]:
        category = str(item["category"])
        canonical = str(item["canonicalName"])
        if category == "responsibility":
            themes = responsibility_theme_names(str(item["originalText"]))
            if themes:
                return [
                    {
                        "category": category,
                        "canonicalName": theme,
                        "signalId": (
                            "responsibility_theme:"
                            + RESPONSIBILITY_THEME_CODES.get(
                                theme,
                                _semantic_key(theme),
                            )
                        ),
                    }
                    for theme in themes
                ]
        if category == "hr_supplement":
            canonical = str(item["originalText"])[:160]
        canonical_key = _semantic_key(canonical) or _semantic_key(
            item["requirementId"]
        )
        signal_id = _stable_id(
            "requirement_signal",
            category,
            canonical_key,
        )
        return [
            {
                "category": category,
                "canonicalName": canonical,
                "signalId": signal_id,
            }
        ]

    @staticmethod
    def _market_statistic(
        bucket: dict[str, Any],
        *,
        eligible_job_count: int,
        company_sample_count: int,
    ) -> dict[str, Any]:
        occurrences: list[dict[str, Any]] = bucket["occurrences"]
        opportunity_ids = sorted(
            {
                occurrence["opportunity"].opportunity_id
                for occurrence in occurrences
            }
        )
        company_keys = sorted(
            {occurrence["identity"].sample_key for occurrence in occurrences}
        )
        requirement_ids = sorted(
            {
                str(occurrence["item"]["requirementId"])
                for occurrence in occurrences
            }
        )
        source_kinds = sorted(
            {
                str(occurrence["item"]["sourceKind"])
                for occurrence in occurrences
            }
        )
        captured = sorted(
            {
                str(occurrence["item"]["capturedAt"])
                for occurrence in occurrences
                if occurrence["item"]["capturedAt"]
            }
        )
        per_job_necessity: dict[str, set[str]] = defaultdict(set)
        for occurrence in occurrences:
            per_job_necessity[
                occurrence["opportunity"].opportunity_id
            ].add(str(occurrence["item"]["necessity"]))
        required_jobs = sum(
            1 for values in per_job_necessity.values() if "required" in values
        )
        preferred_jobs = sum(
            1
            for values in per_job_necessity.values()
            if "required" not in values and "preferred" in values
        )
        descriptive_jobs = len(per_job_necessity) - required_jobs - preferred_jobs
        sources: list[dict[str, Any]] = []
        seen_sources: set[tuple[str, str]] = set()
        for occurrence in occurrences:
            item = occurrence["item"]
            key = (str(item["requirementId"]), str(item["sourceKind"]))
            if key in seen_sources:
                continue
            seen_sources.add(key)
            sources.append(
                {
                    "requirementId": item["requirementId"],
                    "opportunityId": item["opportunityId"],
                    "sourceKind": item["sourceKind"],
                    "capturedAt": item["capturedAt"],
                    "source": item["source"],
                }
            )
        return {
            "signalId": bucket["signalId"],
            "category": bucket["category"],
            "categoryLabel": bucket["categoryLabel"],
            "canonicalName": bucket["canonicalName"],
            "jobCount": len(opportunity_ids),
            "jobCoveragePercent": round(
                len(opportunity_ids) / max(1, eligible_job_count) * 100
            ),
            "companyCount": len(company_keys),
            "companyCoveragePercent": round(
                len(company_keys) / max(1, company_sample_count) * 100
            ),
            "requiredJobCount": required_jobs,
            "preferredJobCount": preferred_jobs,
            "descriptiveJobCount": descriptive_jobs,
            "opportunityIds": opportunity_ids[:200],
            "requirementIds": requirement_ids[:200],
            "sourceKinds": source_kinds,
            "sampleWindow": {
                "from": captured[0] if captured else None,
                "to": captured[-1] if captured else None,
            },
            "sources": sources[:12],
        }

    @staticmethod
    def _consumer_signal(statistic: dict[str, Any]) -> dict[str, Any]:
        return {
            "signalId": statistic["signalId"],
            "category": statistic["category"],
            "canonicalName": statistic["canonicalName"],
            "jobCount": statistic["jobCount"],
            "companyCount": statistic["companyCount"],
            "jobCoveragePercent": statistic["jobCoveragePercent"],
        }

    def _build_job_panel(
        self,
        opportunity: JobOpportunity,
        requirements: list[dict[str, Any]],
        market: dict[str, Any],
    ) -> dict[str, Any]:
        contexts_by_requirement: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for statistic in market["statistics"]:
            for requirement_id in statistic["requirementIds"]:
                contexts_by_requirement[requirement_id].append(
                    {
                        "signalId": statistic["signalId"],
                        "jobCount": statistic["jobCount"],
                        "companyCount": statistic["companyCount"],
                        "jobCoveragePercent": statistic[
                            "jobCoveragePercent"
                        ],
                        "classification": (
                            "market_common"
                            if statistic["jobCount"] >= 2
                            and statistic["companyCount"] >= 2
                            else "insufficient_sample"
                        ),
                    }
                )
        public_requirements = [
            {
                **item,
                "marketContext": contexts_by_requirement.get(
                    str(item["requirementId"]),
                    [],
                ),
            }
            for item in requirements
        ]
        sections = self._category_sections(public_requirements)
        return {
            "opportunityId": opportunity.opportunity_id,
            "companyName": opportunity.company_name,
            "jobTitle": opportunity.job_title,
            "requirementCount": len(public_requirements),
            "requirements": public_requirements,
            "sections": sections,
            "questionsAnswered": {
                "postHireResponsibilities": [
                    item["requirementId"]
                    for item in public_requirements
                    if item["category"] == "responsibility"
                ],
                "requiredCapabilities": [
                    item["requirementId"]
                    for item in public_requirements
                    if item["category"]
                    in {"required_skill", "preferred_skill", "language", "certificate", "soft_skill"}
                ],
                "possibleInterviewTopics": [
                    item["requirementId"]
                    for item in public_requirements
                    if item["category"] in INTERVIEW_RELEVANT_CATEGORIES
                ],
                "candidateGaps": [
                    item["requirementId"]
                    for item in public_requirements
                    if isinstance(item.get("candidateComparison"), dict)
                    and item["candidateComparison"]["state"]
                    in {
                        "declared_only",
                        "weak_evidence",
                        "not_mastered",
                        "not_quickly_learnable",
                    }
                ],
            },
        }

    @staticmethod
    def _category_sections(
        requirements: Iterable[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for item in requirements:
            grouped[str(item["category"])].append(item)
        return [
            {
                "category": category,
                "label": label,
                "informationState": "known" if grouped[category] else "unknown",
                "count": len(grouped[category]),
                "items": grouped[category],
            }
            for category, label in REQUIREMENT_CATEGORIES
        ]

    def _build_company_panel(
        self,
        target: JobOpportunity,
        context: dict[str, Any],
        market: dict[str, Any],
    ) -> dict[str, Any]:
        target_identity: _CompanyIdentity = context["identities"][
            target.opportunity_id
        ]
        if target_identity.verified:
            all_member_opportunity_ids = sorted(
                item.opportunity_id
                for item in context["opportunities"]
                if context["identities"][item.opportunity_id].verified
                and context["identities"][item.opportunity_id].entity_id
                == target_identity.entity_id
            )
        else:
            all_member_opportunity_ids = [target.opportunity_id]
        member_opportunity_ids = [
            target.opportunity_id,
            *[
                opportunity_id
                for opportunity_id in all_member_opportunity_ids
                if opportunity_id != target.opportunity_id
            ],
        ][:MAX_COMPANY_OPPORTUNITIES]
        total_requirement_count = sum(
            len(context["requirementsByOpportunity"][opportunity_id])
            for opportunity_id in all_member_opportunity_ids
        )
        all_requirements = [
            item
            for opportunity_id in member_opportunity_ids
            for item in context["requirementsByOpportunity"][opportunity_id]
        ]
        requirements = all_requirements[:MAX_COMPANY_REQUIREMENTS]
        requirement_ids = {str(item["requirementId"]) for item in requirements}
        relevant_statistics = [
            item
            for item in market["statistics"]
            if requirement_ids.intersection(item["requirementIds"])
        ]
        if target_identity.verified:
            specificity_state = "available"
            company_specific = [
                item for item in relevant_statistics if item["companyCount"] == 1
            ]
        else:
            specificity_state = "identity_unverified"
            company_specific = []
        market_common = [
            item
            for item in relevant_statistics
            if item["jobCount"] >= 2 and item["companyCount"] >= 2
        ]
        return {
            "identity": target_identity.to_public_dict(),
            "opportunityIds": member_opportunity_ids,
            "opportunityCount": len(all_member_opportunity_ids),
            "returnedOpportunityCount": len(member_opportunity_ids),
            "requirementCount": total_requirement_count,
            "returnedRequirementCount": len(requirements),
            "truncated": (
                len(all_member_opportunity_ids) > len(member_opportunity_ids)
                or total_requirement_count > len(requirements)
            ),
            "crossJobRequirementSharing": target_identity.verified,
            "sections": self._category_sections(requirements),
            "specificity": {
                "state": specificity_state,
                "reason": (
                    "Company-specific conclusions require a stable verified entity."
                    if not target_identity.verified
                    else "Signals are compared by verified entity ID, never by company name."
                ),
                "marketCommonSignals": market_common,
                "companySpecificSignals": company_specific,
            },
        }

    def _build_consumer_views(
        self,
        opportunity: JobOpportunity,
        requirements: list[dict[str, Any]],
        market: dict[str, Any],
        *,
        input_fingerprint: str,
    ) -> dict[str, Any]:
        interview_refs = [
            {
                "requirementId": item["requirementId"],
                "category": item["category"],
                "canonicalName": item["canonicalName"],
                "necessity": item["necessity"],
                "sourceKind": item["sourceKind"],
            }
            for item in requirements
            if item["category"] in INTERVIEW_RELEVANT_CATEGORIES
        ]
        learning_actions: list[dict[str, Any]] = []
        hard_constraint_exclusions: list[dict[str, Any]] = []
        for item in requirements:
            comparison = item.get("candidateComparison")
            state = (
                str(comparison.get("state", ""))
                if isinstance(comparison, dict)
                else ""
            )
            if item["hardConstraint"]:
                hard_constraint_exclusions.append(
                    {
                        "requirementId": item["requirementId"],
                        "category": item["category"],
                        "canonicalName": item["canonicalName"],
                        "reason": "Hard constraints cannot be represented as short-term learning tasks.",
                    }
                )
                continue
            if not item["learningTaskEligible"] or state in {
                "",
                "confirmed_mastery",
                "not_quickly_learnable",
            }:
                continue
            action_type = (
                "build_verifiable_evidence"
                if state in {"declared_only", "weak_evidence"}
                else "learn_and_practice"
            )
            learning_actions.append(
                {
                    "actionId": _stable_id(
                        "requirement_learning_action",
                        item["requirementId"],
                        action_type,
                    ),
                    "requirementId": item["requirementId"],
                    "category": item["category"],
                    "canonicalName": item["canonicalName"],
                    "candidateState": state,
                    "actionType": action_type,
                    "state": "draft_proposal",
                    "autoActivated": False,
                    "externalSideEffect": False,
                }
            )
        shared = {
            "contractVersion": REQUIREMENT_INTELLIGENCE_CONTRACT_VERSION,
            "inputFingerprint": input_fingerprint,
            "opportunityId": opportunity.opportunity_id,
        }
        return {
            "interview": {
                **shared,
                "requirements": interview_refs,
                "marketCommonSignals": market[
                    "sharedConsumerSignals"
                ]["interview"],
            },
            "learning": {
                **shared,
                "actions": learning_actions,
                "hardConstraintExclusions": hard_constraint_exclusions,
                "marketReusableSignals": market[
                    "sharedConsumerSignals"
                ]["learning"],
                "reviewRequired": True,
            },
        }
