from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import Enum
from hashlib import sha256
import json
import re
from typing import Any
from urllib.parse import urlparse


OPPORTUNITY_ASSESSMENT_POLICY_VERSION = (
    "learn_after_application_skill_gap_v8"
)

CANDIDATE_PREFERENCE_FIELDS = (
    "target_roles",
    "preferred_cities",
    "preferred_industries",
    "preferred_work_scenarios",
    "excluded_industries",
    "preferred_company_stages",
    "preferred_employment_types",
    "preferred_work_modes",
    "acceptable_work_schedules",
    "salary_min_k",
    "salary_max_k",
    "salary_target_min_k",
    "salary_target_max_k",
    "career_goal",
    "personal_constraints",
)


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _clean_values(values: list[str]) -> list[str]:
    return list(dict.fromkeys(value.strip() for value in values if value.strip()))


def application_draft_content_hash(resume_markdown: str, message_draft: str) -> str:
    """Return the immutable digest used by approval and execution gates."""

    material = "\x1f".join((resume_markdown.strip(), message_draft.strip()))
    return sha256(material.encode("utf-8")).hexdigest()


def candidate_profile_fingerprint(profile: "CandidateProfile") -> str:
    """Bind derived outputs to candidate facts, excluding mutable preferences.

    The historical name remains public for compatibility.  Since schema v12 it
    is deliberately a facts-only fingerprint; preference concurrency uses
    ``candidate_preferences_fingerprint`` instead.
    """

    payload = asdict(profile)
    payload.pop("updated_at", None)
    for field_name in CANDIDATE_PREFERENCE_FIELDS:
        payload.pop(field_name, None)
    material = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return sha256(material.encode("utf-8")).hexdigest()


def candidate_preferences_fingerprint(
    preferences: "CandidatePreferences | CandidateProfile",
) -> str:
    """Return a semantic digest for only mutable job-search preferences."""

    payload = {
        field_name: getattr(preferences, field_name)
        for field_name in CANDIDATE_PREFERENCE_FIELDS
    }
    material = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return sha256(material.encode("utf-8")).hexdigest()


def opportunity_source_fingerprint(opportunity: "JobOpportunity") -> str:
    """Fingerprint the exact target/JD facts a draft was generated against."""

    parsed_source_url = urlparse(opportunity.source_url.strip())
    canonical_source_url = opportunity.source_url.strip()
    if (
        parsed_source_url.hostname
        and parsed_source_url.hostname.casefold()
        in {"zhipin.com", "www.zhipin.com", "m.zhipin.com"}
        and "/job_detail/" in parsed_source_url.path
    ):
        # BOSS appends a fresh ``_security_check`` timestamp while opening the
        # same exact job.  Bind drafts to the stable job path/external id, not
        # to that navigation-only query string.
        canonical_source_url = parsed_source_url._replace(
            query="",
            fragment="",
        ).geturl()

    fields = [
        opportunity.opportunity_id.strip(),
        opportunity.source_external_id.strip(),
        opportunity.company_name.strip(),
        opportunity.company_identity_key.strip(),
        opportunity.company_identity_source.strip(),
        opportunity.job_title.strip(),
        opportunity.city.strip(),
        opportunity.salary_text.strip(),
        opportunity.employment_type.strip(),
        opportunity.hiring_relationship_type.strip(),
        opportunity.contract_entity_text.strip(),
        opportunity.worksite_entity_text.strip(),
        canonical_source_url,
        opportunity.jd_text.strip(),
        opportunity.role_responsibilities.strip(),
        opportunity.listing_status.strip(),
    ]
    # Older imported records may not have a source title; bind it whenever a
    # sourced detail collector has supplied one.
    source_title = getattr(opportunity, "source_title", "").strip()
    if source_title:
        fields.append(source_title)
    material = "\x1f".join(fields)
    return sha256(material.encode("utf-8")).hexdigest()


def opportunity_analysis_fingerprint(opportunity: "JobOpportunity") -> str:
    """Bind only opportunity facts that can change a career assessment."""

    return _semantic_hash(
        {
            "source": opportunity_source_fingerprint(opportunity),
            "companyStage": opportunity.company_stage,
            "industryOutlook": opportunity.industry_outlook,
            "workSchedule": opportunity.work_schedule,
            "interviewFormat": opportunity.interview_format,
            "writtenTest": opportunity.written_test,
            "interviewDifficulty": opportunity.interview_difficulty,
            "interviewTopics": opportunity.interview_topics,
            "companyNotes": opportunity.company_notes,
            "hiringRelationshipType": opportunity.hiring_relationship_type,
            "hiringRelationshipConfidence": opportunity.hiring_relationship_confidence,
            "hiringRelationshipSignals": opportunity.hiring_relationship_signals,
            "contractEntityText": opportunity.contract_entity_text,
            "worksiteEntityText": opportunity.worksite_entity_text,
        }
    )


STABLE_COMPANY_IDENTITY_SOURCES = frozenset(
    {
        "platform_company_url",
        "platform_company_id",
        "official_domain",
        "unified_social_credit_code",
        "manual_verified",
    }
)


def _normalized_identity_url(value: str) -> str:
    raw = value.strip()
    parsed = urlparse(raw if "://" in raw else f"https://{raw}")
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("稳定公司网址身份必须是有效的HTTP或HTTPS网址")
    host = parsed.netloc.casefold().split("@")[-1]
    if host.startswith("www."):
        host = host[4:]
    path = re.sub(r"/+", "/", parsed.path).rstrip("/")
    return f"{host}{path}"


def normalize_company_identity(
    identity_key: str,
    identity_source: str,
) -> tuple[str, str]:
    """Validate and normalize a company identity that is safe to share."""

    key = identity_key.strip()
    source = identity_source.casefold().strip()
    if not key and not source:
        return "", ""
    if not key or not source:
        raise ValueError("稳定公司身份键与来源必须同时提供")
    if source not in STABLE_COMPANY_IDENTITY_SOURCES:
        raise ValueError("公司身份来源不是允许跨岗位传播的稳定来源")
    if source in {"platform_company_url", "official_domain"}:
        key = _normalized_identity_url(key)
        if source == "official_domain":
            key = key.split("/", 1)[0]
    elif source == "unified_social_credit_code":
        key = re.sub(r"\s+", "", key).upper()
        if not re.fullmatch(r"[0-9A-Z]{18}", key):
            raise ValueError("统一社会信用代码必须为18位数字或大写字母")
    elif source == "manual_verified":
        key = " ".join(key.casefold().split())
    else:
        # Platform IDs must be namespaced by the adapter/platform, for example
        # ``boss:abc123``. This prevents identical opaque IDs from colliding.
        key = key.strip()
        if ":" not in key:
            raise ValueError("平台公司ID必须包含平台命名空间，例如boss:company_id")
    if not key:
        raise ValueError("稳定公司身份键不能为空")
    return key, source


def stable_company_scope_key(opportunity: "JobOpportunity") -> str:
    """Return a cross-job scope only when identity provenance is stable."""

    key, source = normalize_company_identity(
        opportunity.company_identity_key,
        opportunity.company_identity_source,
    )
    return f"company:{source}:{key}" if key else ""


def company_scope_key(opportunity: "JobOpportunity") -> str:
    """Return a stable company scope, otherwise an isolated job scope."""

    return stable_company_scope_key(opportunity) or f"job:{opportunity.opportunity_id.strip()}"


def _semantic_hash(payload: Any) -> str:
    """Hash a normalized semantic payload without operational timestamps."""

    def normalize(value: Any) -> Any:
        if isinstance(value, str):
            return value.strip()
        if isinstance(value, dict):
            return {
                str(key): normalize(item)
                for key, item in sorted(value.items(), key=lambda pair: str(pair[0]))
            }
        if isinstance(value, (list, tuple)):
            return [normalize(item) for item in value]
        return value

    material = json.dumps(
        normalize(payload),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return sha256(material.encode("utf-8")).hexdigest()


def job_requirements_fingerprint(requirements: list["JobRequirement"]) -> str:
    """Bind requirement IDs and semantic fields while ignoring capture time."""

    semantic_items: list[dict[str, Any]] = []
    for requirement in requirements:
        payload = asdict(requirement)
        payload.pop("captured_at", None)
        semantic_items.append(payload)
    semantic_items.sort(
        key=lambda item: (
            str(item.get("requirement_id", "")),
            json.dumps(item, ensure_ascii=False, sort_keys=True),
        )
    )
    return _semantic_hash(semantic_items)


def research_evidence_fingerprint(
    evidence: list["CompanyResearchEvidence"],
) -> str:
    """Bind active evidence by semantic content hash, not capture metadata."""

    content_hashes: set[str] = set()
    for item in evidence:
        content_hash = item.content_hash.strip()
        if not content_hash:
            # Compatibility fallback for records created before content hashes
            # were mandatory.  It intentionally excludes identity, capture time,
            # citation labels and supersession links.
            payload = asdict(item)
            for field_name in (
                "evidence_id",
                "captured_at",
                "citation_key",
                "supersedes_evidence_id",
                "content_hash",
            ):
                payload.pop(field_name, None)
            content_hash = _semantic_hash(payload)
        content_hashes.add(content_hash)
    return _semantic_hash(sorted(content_hashes))


def opportunity_assessment_fingerprint(
    assessment: "OpportunityAssessment | None",
) -> str:
    """Bind every authoritative assessment judgment except generation time."""

    if assessment is None:
        return _semantic_hash(None)
    payload = asdict(assessment)
    payload.pop("generated_at", None)
    return _semantic_hash(payload)


def scoring_settings_fingerprint(settings: "CareerScoringSettings") -> str:
    """Bind the complete scoring policy used to interpret an assessment."""

    return _semantic_hash(asdict(settings))


def assessment_input_fingerprint(
    *,
    candidate_facts_fingerprint: str,
    opportunity: "JobOpportunity",
    requirements: list["JobRequirement"],
    evidence: list["CompanyResearchEvidence"],
    scoring_settings: "CareerScoringSettings",
    candidate_preferences_fingerprint: str = "",
) -> str:
    """Return the single semantic binding for a saved opportunity assessment."""

    return _semantic_hash(
        {
            "assessmentPolicyVersion": OPPORTUNITY_ASSESSMENT_POLICY_VERSION,
            "candidateFacts": candidate_facts_fingerprint,
            "candidatePreferences": candidate_preferences_fingerprint,
            "opportunity": opportunity_analysis_fingerprint(opportunity),
            "requirements": job_requirements_fingerprint(requirements),
            "researchEvidence": research_evidence_fingerprint(evidence),
            "scoringSettings": scoring_settings_fingerprint(scoring_settings),
        }
    )


def analysis_context_fingerprint(
    *,
    requirements: list["JobRequirement"],
    evidence: list["CompanyResearchEvidence"],
    assessment: "OpportunityAssessment | None",
    scoring_settings: "CareerScoringSettings",
) -> str:
    """Return the unified semantic context digest for application authorization."""

    return _semantic_hash(
        {
            "requirements": job_requirements_fingerprint(requirements),
            "research_evidence": research_evidence_fingerprint(evidence),
            "assessment": opportunity_assessment_fingerprint(assessment),
            "scoring_settings": scoring_settings_fingerprint(scoring_settings),
        }
    )


class ApplicationStatus(str, Enum):
    DISCOVERED = "discovered"
    RESEARCHING = "researching"
    READY = "ready"
    APPLIED = "applied"
    HR_CHAT = "hr_chat"
    WRITTEN_TEST = "written_test"
    INTERVIEW = "interview"
    OFFER = "offer"
    REJECTED = "rejected"
    ARCHIVED = "archived"


@dataclass(slots=True)
class CandidateProfile:
    profile_id: str = "primary"
    display_name: str = ""
    email: str = ""
    phone: str = ""
    current_city: str = ""
    github: str = ""
    portfolio_url: str = ""
    education: str = ""
    major: str = ""
    graduation_year: str = ""
    target_roles: list[str] = field(default_factory=list)
    preferred_cities: list[str] = field(default_factory=list)
    preferred_industries: list[str] = field(default_factory=list)
    preferred_work_scenarios: list[str] = field(default_factory=list)
    excluded_industries: list[str] = field(default_factory=list)
    preferred_company_stages: list[str] = field(default_factory=list)
    preferred_employment_types: list[str] = field(default_factory=lambda: ["全职"])
    preferred_work_modes: list[str] = field(default_factory=list)
    acceptable_work_schedules: list[str] = field(default_factory=list)
    salary_min_k: int = 0
    salary_max_k: int = 0
    salary_target_min_k: int = 0
    salary_target_max_k: int = 0
    skills: list[str] = field(default_factory=list)
    projects: str = ""
    work_experience: str = ""
    certificates: str = ""
    links: str = ""
    career_goal: str = ""
    personal_constraints: str = ""
    capability_summary: str = ""
    updated_at: str = field(default_factory=utc_now_iso)

    def validate(self) -> None:
        self.profile_id = self.profile_id.strip() or "primary"
        self.display_name = self.display_name.strip()
        self.email = self.email.strip()
        self.phone = self.phone.strip()
        self.current_city = self.current_city.strip()
        self.github = self.github.strip()
        self.portfolio_url = self.portfolio_url.strip()
        if len(self.email) > 254:
            raise ValueError("邮箱不能超过254个字符")
        if self.email:
            email_parts = self.email.split("@")
            if (
                len(email_parts) != 2
                or not all(email_parts)
                or any(character.isspace() for character in self.email)
            ):
                raise ValueError("邮箱格式不正确")
        if len(self.phone) > 50:
            raise ValueError("联系电话不能超过50个字符")
        if self.phone:
            if any(character in self.phone for character in "\r\n"):
                raise ValueError("联系电话不能包含换行")
            if sum(character.isdigit() for character in self.phone) < 6:
                raise ValueError("联系电话至少需要包含6位数字")
        if len(self.current_city) > 100 or any(
            character in self.current_city for character in "\r\n"
        ):
            raise ValueError("当前城市不能超过100个字符或包含换行")
        self._validate_optional_link(self.github, "GitHub")
        self._validate_optional_link(self.portfolio_url, "作品集网址")
        self.target_roles = _clean_values(self.target_roles)
        self.preferred_cities = _clean_values(self.preferred_cities)
        self.preferred_industries = _clean_values(self.preferred_industries)
        self.preferred_work_scenarios = _clean_values(
            self.preferred_work_scenarios
        )
        self.excluded_industries = _clean_values(self.excluded_industries)
        self.preferred_company_stages = _clean_values(self.preferred_company_stages)
        self.preferred_employment_types = _clean_values(self.preferred_employment_types)
        self.preferred_work_modes = _clean_values(self.preferred_work_modes)
        self.acceptable_work_schedules = _clean_values(self.acceptable_work_schedules)
        self.skills = _clean_values(self.skills)
        salary_values = (
            self.salary_min_k,
            self.salary_max_k,
            self.salary_target_min_k,
            self.salary_target_max_k,
        )
        if any(value < 0 for value in salary_values):
            raise ValueError("期望薪资不能为负数")
        if self.salary_max_k and self.salary_min_k > self.salary_max_k:
            raise ValueError("最低期望薪资不能高于最高期望薪资")
        if (
            self.salary_target_max_k
            and self.salary_target_min_k > self.salary_target_max_k
        ):
            raise ValueError("核心目标薪资下限不能高于上限")
        if (
            self.salary_min_k
            and self.salary_target_min_k
            and self.salary_target_min_k < self.salary_min_k
        ):
            raise ValueError("核心目标薪资下限不能低于可接受薪资下限")
        if (
            self.salary_max_k
            and self.salary_target_max_k
            and self.salary_target_max_k > self.salary_max_k
        ):
            raise ValueError("核心目标薪资上限不能高于可接受薪资上限")

    @staticmethod
    def _validate_optional_link(value: str, label: str) -> None:
        if len(value) > 500:
            raise ValueError(f"{label}不能超过500个字符")
        if not value:
            return
        if any(character.isspace() for character in value):
            raise ValueError(f"{label}不能包含空白字符")
        if label == "GitHub" and value.startswith("@") and len(value) > 1:
            return
        parsed = urlparse(value if "://" in value else f"https://{value}")
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise ValueError(f"{label}格式不正确")

    def to_dict(self) -> dict[str, Any]:
        self.validate()
        return asdict(self)

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "CandidateProfile":
        values = {
            name: payload[name]
            for name in cls.__dataclass_fields__
            if name in payload
        }
        profile = cls(**values)
        profile.validate()
        return profile


@dataclass(slots=True)
class CandidatePreferences:
    """Versioned mutable search preferences, persisted apart from facts."""

    profile_id: str = "primary"
    version: int = 0
    target_roles: list[str] = field(default_factory=list)
    preferred_cities: list[str] = field(default_factory=list)
    preferred_industries: list[str] = field(default_factory=list)
    preferred_work_scenarios: list[str] = field(default_factory=list)
    excluded_industries: list[str] = field(default_factory=list)
    preferred_company_stages: list[str] = field(default_factory=list)
    preferred_employment_types: list[str] = field(default_factory=lambda: ["全职"])
    preferred_work_modes: list[str] = field(default_factory=list)
    acceptable_work_schedules: list[str] = field(default_factory=list)
    salary_min_k: int = 0
    salary_max_k: int = 0
    salary_target_min_k: int = 0
    salary_target_max_k: int = 0
    career_goal: str = ""
    personal_constraints: str = ""
    actor: str = ""
    source: str = ""
    created_at: str = field(default_factory=utc_now_iso)
    updated_at: str = field(default_factory=utc_now_iso)

    def validate(self) -> None:
        self.profile_id = self.profile_id.strip() or "primary"
        if self.version < 0:
            raise ValueError("偏好版本号不能为负数")
        self.actor = self.actor.strip()
        self.source = self.source.strip()
        self.career_goal = self.career_goal.strip()
        self.personal_constraints = self.personal_constraints.strip()
        if len(self.career_goal) > 2_000:
            raise ValueError("careerGoal不能超过2000个字符")
        if len(self.personal_constraints) > 2_000:
            raise ValueError("personalConstraints不能超过2000个字符")
        compatibility_profile = CandidateProfile(
            profile_id=self.profile_id,
            target_roles=list(self.target_roles),
            preferred_cities=list(self.preferred_cities),
            preferred_industries=list(self.preferred_industries),
            preferred_work_scenarios=list(self.preferred_work_scenarios),
            excluded_industries=list(self.excluded_industries),
            preferred_company_stages=list(self.preferred_company_stages),
            preferred_employment_types=list(self.preferred_employment_types),
            preferred_work_modes=list(self.preferred_work_modes),
            acceptable_work_schedules=list(self.acceptable_work_schedules),
            salary_min_k=self.salary_min_k,
            salary_max_k=self.salary_max_k,
            salary_target_min_k=self.salary_target_min_k,
            salary_target_max_k=self.salary_target_max_k,
        )
        compatibility_profile.validate()
        for field_name in CANDIDATE_PREFERENCE_FIELDS:
            if field_name in {"career_goal", "personal_constraints"}:
                continue
            setattr(self, field_name, getattr(compatibility_profile, field_name))

    def semantic_dict(self) -> dict[str, Any]:
        self.validate()
        return {
            field_name: getattr(self, field_name)
            for field_name in CANDIDATE_PREFERENCE_FIELDS
        }

    def to_dict(self) -> dict[str, Any]:
        self.validate()
        return asdict(self)

    def apply_to_profile(self, profile: CandidateProfile) -> CandidateProfile:
        self.validate()
        for field_name in CANDIDATE_PREFERENCE_FIELDS:
            value = getattr(self, field_name)
            setattr(profile, field_name, list(value) if isinstance(value, list) else value)
        profile.validate()
        return profile

    @classmethod
    def from_profile(
        cls,
        profile: CandidateProfile,
        *,
        version: int = 0,
        actor: str = "",
        source: str = "",
        created_at: str = "",
        updated_at: str = "",
    ) -> "CandidatePreferences":
        values: dict[str, Any] = {
            field_name: (
                list(getattr(profile, field_name))
                if isinstance(getattr(profile, field_name), list)
                else getattr(profile, field_name)
            )
            for field_name in CANDIDATE_PREFERENCE_FIELDS
        }
        preferences = cls(
            profile_id=profile.profile_id,
            version=version,
            actor=actor,
            source=source,
            created_at=created_at or utc_now_iso(),
            updated_at=updated_at or utc_now_iso(),
            **values,
        )
        preferences.validate()
        return preferences

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "CandidatePreferences":
        values = {
            name: payload[name]
            for name in cls.__dataclass_fields__
            if name in payload
        }
        preferences = cls(**values)
        preferences.validate()
        return preferences


class CandidateEvidenceStatus(str, Enum):
    """Lifecycle state for candidate facts that require explicit user review."""

    DRAFT = "draft"
    USER_CONFIRMED = "user_confirmed"
    REJECTED = "rejected"


CANDIDATE_EVIDENCE_TYPES = frozenset(
    {
        "project",
        "publication",
        "work",
        "education",
        "certificate",
        "skill",
        "other",
    }
)
CANDIDATE_EVIDENCE_SOURCE_KINDS = frozenset(
    {"manual", "profile_import", "document_import", "model_suggestion"}
)
CANDIDATE_CLAIM_TYPES = frozenset(
    {
        "skill",
        "responsibility",
        "quantified_result",
        "experience",
        "education",
        "certificate",
        "achievement",
        "other",
    }
)
CANDIDATE_CLAIM_USE_SCOPES = frozenset(
    {"analysis", "resume", "recruiter_chat", "interview"}
)


def _validated_string_list(
    values: list[str],
    *,
    field_name: str,
    maximum_items: int = 50,
    maximum_length: int = 1000,
) -> list[str]:
    if not isinstance(values, list):
        raise ValueError(f"{field_name}必须是字符串列表")
    normalized: list[str] = []
    for raw in values:
        if not isinstance(raw, str):
            raise ValueError(f"{field_name}只能包含字符串")
        value = raw.strip()
        if not value:
            continue
        if len(value) > maximum_length:
            raise ValueError(f"{field_name}单项不能超过{maximum_length}个字符")
        if value not in normalized:
            normalized.append(value)
    if len(normalized) > maximum_items:
        raise ValueError(f"{field_name}不能超过{maximum_items}项")
    return normalized


def _candidate_evidence_status(value: CandidateEvidenceStatus | str) -> CandidateEvidenceStatus:
    try:
        return value if isinstance(value, CandidateEvidenceStatus) else CandidateEvidenceStatus(value)
    except ValueError as exc:
        raise ValueError("候选人证据状态必须是draft、user_confirmed或rejected") from exc


@dataclass(frozen=True, slots=True)
class CandidateEvidenceRecord:
    """One user-reviewable source record about the candidate's capabilities."""

    evidence_id: str
    profile_id: str = "primary"
    evidence_type: str = "other"
    title: str = ""
    objective: str = ""
    responsibilities: list[str] = field(default_factory=list)
    technical_stack: list[str] = field(default_factory=list)
    challenges: list[str] = field(default_factory=list)
    actions: list[str] = field(default_factory=list)
    verifiable_results: list[str] = field(default_factory=list)
    retrospective: str = ""
    source_references: list[str] = field(default_factory=list)
    source_kind: str = "manual"
    status: CandidateEvidenceStatus = CandidateEvidenceStatus.DRAFT
    supersedes_evidence_id: str = ""
    rejection_reason: str = ""
    version: int = 1
    created_at: str = field(default_factory=utc_now_iso)
    updated_at: str = field(default_factory=utc_now_iso)
    confirmed_at: str = ""
    rejected_at: str = ""

    def validate(self) -> None:
        evidence_id = self.evidence_id.strip()
        profile_id = self.profile_id.strip()
        title = self.title.strip()
        if not evidence_id or len(evidence_id) > 128:
            raise ValueError("候选人证据标识不能为空且不能超过128个字符")
        if not profile_id or len(profile_id) > 128:
            raise ValueError("候选人档案标识不能为空且不能超过128个字符")
        if self.evidence_type not in CANDIDATE_EVIDENCE_TYPES:
            raise ValueError("候选人证据类型无效")
        if not title or len(title) > 200:
            raise ValueError("候选人证据标题不能为空且不能超过200个字符")
        if len(self.objective.strip()) > 2000:
            raise ValueError("候选人证据目标不能超过2000个字符")
        if len(self.retrospective.strip()) > 4000:
            raise ValueError("候选人证据复盘不能超过4000个字符")
        normalized_lists = (
            _validated_string_list(self.responsibilities, field_name="本人职责"),
            _validated_string_list(
                self.technical_stack,
                field_name="技术栈",
                maximum_items=100,
                maximum_length=200,
            ),
            _validated_string_list(self.challenges, field_name="项目难点"),
            _validated_string_list(self.actions, field_name="关键行动"),
            _validated_string_list(self.verifiable_results, field_name="可验证结果"),
            _validated_string_list(
                self.source_references,
                field_name="来源引用",
                maximum_items=100,
                maximum_length=2000,
            ),
        )
        if not any(
            (
                self.objective.strip(),
                self.retrospective.strip(),
                *(item for values in normalized_lists for item in values),
            )
        ):
            raise ValueError("候选人证据必须包含目标、职责、技术、难点、行动、结果、复盘或来源")
        if self.source_kind not in CANDIDATE_EVIDENCE_SOURCE_KINDS:
            raise ValueError("候选人证据来源类型无效")
        status = _candidate_evidence_status(self.status)
        if self.version < 1:
            raise ValueError("候选人证据版本必须大于等于1")
        if self.supersedes_evidence_id.strip() == evidence_id:
            raise ValueError("候选人证据不能取代自身")
        if status is CandidateEvidenceStatus.DRAFT:
            if self.confirmed_at.strip() or self.rejected_at.strip():
                raise ValueError("草稿证据不能携带确认或拒绝时间")
        elif status is CandidateEvidenceStatus.USER_CONFIRMED:
            if not self.confirmed_at.strip() or self.rejected_at.strip():
                raise ValueError("已确认候选人证据必须有确认时间且不能有拒绝时间")
            if self.rejection_reason.strip():
                raise ValueError("已确认候选人证据不能携带拒绝原因")
        else:
            if not self.rejected_at.strip() or not self.rejection_reason.strip():
                raise ValueError("已拒绝候选人证据必须有拒绝时间和原因")
            if self.confirmed_at.strip():
                raise ValueError("已拒绝候选人证据不能携带确认时间")

    def to_dict(self) -> dict[str, Any]:
        self.validate()
        payload = asdict(self)
        payload["status"] = _candidate_evidence_status(self.status).value
        return payload

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "CandidateEvidenceRecord":
        values = {
            name: payload[name]
            for name in cls.__dataclass_fields__
            if name in payload
        }
        values["status"] = _candidate_evidence_status(
            values.get("status", CandidateEvidenceStatus.DRAFT.value)
        )
        record = cls(**values)
        record.validate()
        return record


@dataclass(frozen=True, slots=True)
class CandidateClaim:
    """One atomic statement supported by a candidate evidence record."""

    claim_id: str
    evidence_id: str
    claim_type: str
    statement: str
    canonical_name: str = ""
    skills: list[str] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)
    metrics: list[str] = field(default_factory=list)
    source_reference: str = ""
    use_scopes: list[str] = field(default_factory=lambda: ["analysis"])
    status: CandidateEvidenceStatus = CandidateEvidenceStatus.DRAFT
    rejection_reason: str = ""
    version: int = 1
    created_at: str = field(default_factory=utc_now_iso)
    updated_at: str = field(default_factory=utc_now_iso)
    confirmed_at: str = ""
    rejected_at: str = ""

    def validate(self) -> None:
        if not self.claim_id.strip() or len(self.claim_id.strip()) > 128:
            raise ValueError("候选人声明标识不能为空且不能超过128个字符")
        if not self.evidence_id.strip() or len(self.evidence_id.strip()) > 128:
            raise ValueError("候选人声明必须绑定有效证据标识")
        if self.claim_type not in CANDIDATE_CLAIM_TYPES:
            raise ValueError("候选人声明类型无效")
        if not self.statement.strip() or len(self.statement.strip()) > 2000:
            raise ValueError("候选人声明不能为空且不能超过2000个字符")
        if len(self.canonical_name.strip()) > 200:
            raise ValueError("候选人声明规范名称不能超过200个字符")
        _validated_string_list(
            self.skills,
            field_name="声明技能",
            maximum_items=100,
            maximum_length=200,
        )
        _validated_string_list(
            self.tags,
            field_name="声明标签",
            maximum_items=100,
            maximum_length=200,
        )
        _validated_string_list(
            self.metrics,
            field_name="声明量化指标",
            maximum_items=50,
            maximum_length=500,
        )
        if len(self.source_reference.strip()) > 2000:
            raise ValueError("候选人声明来源引用不能超过2000个字符")
        scopes = _validated_string_list(
            self.use_scopes,
            field_name="声明使用范围",
            maximum_items=len(CANDIDATE_CLAIM_USE_SCOPES),
            maximum_length=50,
        )
        if not scopes or "analysis" not in scopes:
            raise ValueError("候选人声明至少必须允许analysis内部分析用途")
        if any(scope not in CANDIDATE_CLAIM_USE_SCOPES for scope in scopes):
            raise ValueError("候选人声明使用范围无效")
        status = _candidate_evidence_status(self.status)
        if self.version < 1:
            raise ValueError("候选人声明版本必须大于等于1")
        if status is CandidateEvidenceStatus.DRAFT:
            if self.confirmed_at.strip() or self.rejected_at.strip():
                raise ValueError("草稿声明不能携带确认或拒绝时间")
        elif status is CandidateEvidenceStatus.USER_CONFIRMED:
            if not self.confirmed_at.strip() or self.rejected_at.strip():
                raise ValueError("已确认声明必须有确认时间且不能有拒绝时间")
            if self.rejection_reason.strip():
                raise ValueError("已确认声明不能携带拒绝原因")
        else:
            if not self.rejected_at.strip() or not self.rejection_reason.strip():
                raise ValueError("已拒绝声明必须有拒绝时间和原因")
            if self.confirmed_at.strip():
                raise ValueError("已拒绝声明不能携带确认时间")

    def to_dict(self) -> dict[str, Any]:
        self.validate()
        payload = asdict(self)
        payload["status"] = _candidate_evidence_status(self.status).value
        return payload

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "CandidateClaim":
        values = {
            name: payload[name]
            for name in cls.__dataclass_fields__
            if name in payload
        }
        values["status"] = _candidate_evidence_status(
            values.get("status", CandidateEvidenceStatus.DRAFT.value)
        )
        claim = cls(**values)
        claim.validate()
        return claim


def confirmed_candidate_evidence_fingerprint(
    aggregates: list[tuple[CandidateEvidenceRecord, list[CandidateClaim]]],
) -> str:
    """Hash confirmed candidate semantics while excluding operational timestamps."""

    semantic_records: list[dict[str, Any]] = []
    for record, claims in aggregates:
        if _candidate_evidence_status(record.status) is not CandidateEvidenceStatus.USER_CONFIRMED:
            continue
        confirmed_claims = [
            claim
            for claim in claims
            if _candidate_evidence_status(claim.status)
            is CandidateEvidenceStatus.USER_CONFIRMED
        ]
        if not confirmed_claims:
            continue
        record_payload = record.to_dict()
        for key in (
            "status",
            "version",
            "created_at",
            "updated_at",
            "confirmed_at",
            "rejected_at",
            "rejection_reason",
        ):
            record_payload.pop(key, None)
        claim_payloads: list[dict[str, Any]] = []
        for claim in confirmed_claims:
            claim_payload = claim.to_dict()
            for key in (
                "status",
                "version",
                "created_at",
                "updated_at",
                "confirmed_at",
                "rejected_at",
                "rejection_reason",
            ):
                claim_payload.pop(key, None)
            claim_payloads.append(claim_payload)
        claim_payloads.sort(
            key=lambda item: (
                str(item.get("claim_id", "")),
                json.dumps(item, ensure_ascii=False, sort_keys=True),
            )
        )
        semantic_records.append({"record": record_payload, "claims": claim_payloads})
    semantic_records.sort(
        key=lambda item: (
            str(item["record"].get("evidence_id", "")),
            json.dumps(item, ensure_ascii=False, sort_keys=True),
        )
    )
    return _semantic_hash(semantic_records)


@dataclass(slots=True)
class CareerScoringSettings:
    strategy_mode: str = "manual"
    fit_weight: int = 40
    salary_weight: int = 20
    company_weight: int = 20
    competition_weight: int = 10
    long_term_weight: int = 10
    unknown_salary_score: int = 50
    unknown_company_score: int = 35
    hard_constraint_penalty: int = 25
    manual_priority_weight: int = 20
    fit_minimum_score: int = 60
    salary_minimum_score: int = 55
    company_minimum_score: int = 50
    competition_minimum_score: int = 55
    long_term_minimum_score: int = 55
    critical_component_score: int = 35
    component_gate_penalty: int = 12

    def validate(self) -> None:
        if self.strategy_mode not in {
            "manual",
            "auto",
            "brand_growth",
            "balanced",
            "conversion_first",
        }:
            raise ValueError("求职策略模式无效")
        weights = (
            self.fit_weight,
            self.salary_weight,
            self.company_weight,
            self.competition_weight,
            self.long_term_weight,
        )
        if any(value < 0 for value in weights):
            raise ValueError("评分权重不能为负数")
        if sum(weights) != 100:
            raise ValueError("五项评分权重之和必须等于100")
        for label, value in (
            ("未知薪资保守分", self.unknown_salary_score),
            ("未知公司保守分", self.unknown_company_score),
            ("硬性门槛扣分", self.hard_constraint_penalty),
            ("人工优先级影响", self.manual_priority_weight),
            ("岗位匹配及格分", self.fit_minimum_score),
            ("薪资及格分", self.salary_minimum_score),
            ("公司情况及格分", self.company_minimum_score),
            ("竞争可达性及格分", self.competition_minimum_score),
            ("长期价值及格分", self.long_term_minimum_score),
            ("单项极低淘汰线", self.critical_component_score),
            ("单项未达标扣分", self.component_gate_penalty),
        ):
            if not 0 <= value <= 100:
                raise ValueError(f"{label}必须在0到100之间")
        if any(
            self.critical_component_score >= minimum
            for minimum in (
                self.fit_minimum_score,
                self.salary_minimum_score,
                self.company_minimum_score,
                self.competition_minimum_score,
                self.long_term_minimum_score,
            )
        ):
            raise ValueError("单项极低淘汰线必须低于所有单项及格分")

    def to_dict(self) -> dict[str, Any]:
        self.validate()
        return asdict(self)

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "CareerScoringSettings":
        values = {
            name: payload[name]
            for name in cls.__dataclass_fields__
            if name in payload
        }
        settings = cls(**values)
        settings.validate()
        return settings


@dataclass(slots=True)
class JobOpportunity:
    opportunity_id: str
    company_name: str = ""
    job_title: str = ""
    city: str = ""
    salary_text: str = ""
    source: str = ""
    source_url: str = ""
    source_title: str = ""
    source_external_id: str = ""
    search_direction_ids: list[str] = field(default_factory=list)
    search_directions: list[str] = field(default_factory=list)
    discovery_keywords: list[str] = field(default_factory=list)
    discovery_task_ids: list[str] = field(default_factory=list)
    company_identity_key: str = ""
    company_identity_source: str = ""
    recruiter_name: str = ""
    recruiter_activity_text: str = ""
    recruiter_activity_observed_at: str = ""
    recruiter_activity_source: str = ""
    recruiter_last_reply_at: str = ""
    recruiter_reply_count: int = 0
    employment_type: str = ""
    hiring_relationship_type: str = "unknown"
    hiring_relationship_confidence: int = 0
    hiring_relationship_signals: list[str] = field(default_factory=list)
    contract_entity_text: str = ""
    worksite_entity_text: str = ""
    jd_text: str = ""
    data_quality_state: str = "lead"
    published_at: str = ""
    captured_at: str = field(default_factory=utc_now_iso)
    last_verified_at: str = ""
    expires_at: str = ""
    listing_status: str = "active_public"
    listing_status_reason: str = ""
    listing_status_observed_at: str = ""
    listing_status_source: str = ""
    field_provenance: dict[str, dict[str, Any]] = field(default_factory=dict)
    status: ApplicationStatus = ApplicationStatus.DISCOVERED
    priority_manual: int = 0
    company_stage: str = ""
    industry_outlook: str = ""
    work_schedule: str = ""
    interview_format: str = ""
    written_test: str = ""
    interview_difficulty: str = ""
    interview_topics: str = ""
    role_responsibilities: str = ""
    company_notes: str = ""
    research_sources: str = ""
    next_action: str = ""
    created_at: str = field(default_factory=utc_now_iso)
    updated_at: str = field(default_factory=utc_now_iso)

    def validate(self) -> None:
        from .job_listing_status import (
            LISTING_STATUSES,
            UNKNOWN,
            is_terminal_listing_status,
            normalize_listing_status,
        )

        self.opportunity_id = self.opportunity_id.strip()
        self.company_name = self.company_name.strip()
        self.job_title = self.job_title.strip()
        self.employment_type = self.employment_type.strip()
        self.contract_entity_text = self.contract_entity_text.strip()[:80]
        self.worksite_entity_text = self.worksite_entity_text.strip()[:80]
        self.recruiter_name = self.recruiter_name.strip()
        self.recruiter_activity_text = self.recruiter_activity_text.strip()[:80]
        self.recruiter_activity_observed_at = (
            self.recruiter_activity_observed_at.strip()
        )
        self.recruiter_activity_source = self.recruiter_activity_source.strip()[:80]
        self.recruiter_last_reply_at = self.recruiter_last_reply_at.strip()
        if (
            not isinstance(self.recruiter_reply_count, int)
            or isinstance(self.recruiter_reply_count, bool)
            or self.recruiter_reply_count < 0
        ):
            raise ValueError("HR回复计数必须是非负整数")
        self.search_direction_ids = _clean_values(self.search_direction_ids)
        self.search_directions = _clean_values(self.search_directions)
        self.discovery_keywords = _clean_values(self.discovery_keywords)
        self.discovery_task_ids = _clean_values(self.discovery_task_ids)
        if len(self.search_direction_ids) != len(self.search_directions):
            raise ValueError("岗位搜索方向标识与名称必须一一对应")
        (
            self.company_identity_key,
            self.company_identity_source,
        ) = normalize_company_identity(
            self.company_identity_key,
            self.company_identity_source,
        )
        if not self.opportunity_id:
            raise ValueError("岗位标识不能为空")
        if not self.company_name:
            raise ValueError("公司名称不能为空")
        if not self.job_title:
            raise ValueError("岗位名称不能为空")
        if not 0 <= self.priority_manual <= 100:
            raise ValueError("人工优先级必须在 0 到 100 之间")
        if isinstance(self.status, str):
            self.status = ApplicationStatus(self.status)
        self.listing_status = normalize_listing_status(self.listing_status)
        self.listing_status_reason = self.listing_status_reason.strip()[:500]
        self.listing_status_observed_at = self.listing_status_observed_at.strip()
        self.listing_status_source = self.listing_status_source.strip()[:120]
        if self.listing_status not in LISTING_STATUSES:
            self.listing_status = UNKNOWN
        if is_terminal_listing_status(self.listing_status):
            self.data_quality_state = "stale"
        elif self.expires_at and self.expires_at <= utc_now_iso():
            self.data_quality_state = "stale"
        elif max(
            len(self.jd_text.strip()),
            len(self.role_responsibilities.strip()),
        ) >= 80:
            self.data_quality_state = "qualified"
        elif self.source_url.strip():
            self.data_quality_state = "detail_pending"
        else:
            self.data_quality_state = "lead"
        if self.data_quality_state not in {
            "lead",
            "detail_pending",
            "qualified",
            "stale",
        }:
            raise ValueError("岗位数据质量状态无效")
        if not isinstance(self.field_provenance, dict):
            raise ValueError("岗位字段来源必须为对象")
        from .employment_relationship import refresh_employment_relationship

        refresh_employment_relationship(self)

    def to_dict(self) -> dict[str, Any]:
        self.validate()
        payload = asdict(self)
        payload["status"] = self.status.value
        return payload

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "JobOpportunity":
        values = {
            name: payload[name]
            for name in cls.__dataclass_fields__
            if name in payload
        }
        values["status"] = ApplicationStatus(
            str(values.get("status", ApplicationStatus.DISCOVERED.value))
        )
        opportunity = cls(**values)
        opportunity.validate()
        return opportunity


@dataclass(slots=True)
class OpportunityAssessment:
    opportunity_id: str
    total_score: int
    fit_score: int
    salary_score: int
    company_score: int
    competition_score: int
    long_term_score: int
    weighted_score: int | None = None
    matched_skills: list[str] = field(default_factory=list)
    quick_learn_gaps: list[str] = field(default_factory=list)
    blocking_gaps: list[str] = field(default_factory=list)
    interview_focus: list[str] = field(default_factory=list)
    research_gaps: list[str] = field(default_factory=list)
    recommendation: str = ""
    explanation: str = ""
    role_summary: str = ""
    hr_questions: list[str] = field(default_factory=list)
    likely_interview_questions: list[str] = field(default_factory=list)
    short_preparation_plan: list[str] = field(default_factory=list)
    research_queries: list[str] = field(default_factory=list)
    requirement_summary: list[str] = field(default_factory=list)
    competition_factors: list[str] = field(default_factory=list)
    scorecard: dict[str, dict[str, Any]] = field(default_factory=dict)
    gate_state: str = "legacy"
    gate_penalty: int = 0
    gate_failures: list[str] = field(default_factory=list)
    exclusion_reasons: list[str] = field(default_factory=list)
    application_lane: str = "legacy"
    application_lane_reasons: list[str] = field(default_factory=list)
    evidence_compensation_actions: list[str] = field(default_factory=list)
    # ``matched_skills`` is retained as the legacy JD/profile text-overlap
    # field.  The fields below make the evidence boundary explicit without a
    # database migration because assessments are stored as versioned JSON.
    verified_matched_skills: list[str] = field(default_factory=list)
    evidence_gap_skills: list[str] = field(default_factory=list)
    skill_evidence_maturity: dict[str, int] = field(default_factory=dict)
    candidate_evidence_fingerprint: str = ""
    input_fingerprint: str = ""
    generated_at: str = field(default_factory=utc_now_iso)

    def validate(self) -> None:
        if not self.opportunity_id.strip():
            raise ValueError("岗位分析缺少岗位标识")
        for value in (
            self.total_score,
            self.fit_score,
            self.salary_score,
            self.company_score,
            self.competition_score,
            self.long_term_score,
        ):
            if (
                not isinstance(value, int)
                or isinstance(value, bool)
                or not 0 <= value <= 100
            ):
                raise ValueError("岗位评分必须在 0 到 100 之间")
        if (
            self.weighted_score is not None
            and (
                not isinstance(self.weighted_score, int)
                or isinstance(self.weighted_score, bool)
                or not 0 <= self.weighted_score <= 100
            )
        ):
            raise ValueError("岗位原始加权分必须在 0 到 100 之间")
        list_fields = (
            self.matched_skills,
            self.quick_learn_gaps,
            self.blocking_gaps,
            self.interview_focus,
            self.research_gaps,
            self.hr_questions,
            self.likely_interview_questions,
            self.short_preparation_plan,
            self.research_queries,
            self.requirement_summary,
            self.competition_factors,
            self.gate_failures,
            self.exclusion_reasons,
            self.application_lane_reasons,
            self.evidence_compensation_actions,
            self.verified_matched_skills,
            self.evidence_gap_skills,
        )
        if any(
            not isinstance(values, list)
            or not all(isinstance(item, str) for item in values)
            for values in list_fields
        ):
            raise ValueError("岗位分析列表字段必须是字符串数组")
        if not isinstance(self.scorecard, dict) or any(
            not isinstance(key, str) or not isinstance(value, dict)
            for key, value in self.scorecard.items()
        ):
            raise ValueError("岗位评分卡必须是对象")
        if not isinstance(self.skill_evidence_maturity, dict) or any(
            not isinstance(key, str)
            or not key.strip()
            or not isinstance(value, int)
            or isinstance(value, bool)
            or not 0 <= value <= 100
            for key, value in self.skill_evidence_maturity.items()
        ):
            raise ValueError("技能证据成熟度必须是0到100的整数映射")
        if (
            self.candidate_evidence_fingerprint
            and len(self.candidate_evidence_fingerprint) != 64
        ):
            raise ValueError("岗位分析候选人证据指纹无效")
        if self.input_fingerprint and len(self.input_fingerprint) != 64:
            raise ValueError("岗位分析输入指纹无效")
        if self.gate_state not in {
            "legacy",
            "pass",
            "review",
            "needs_research",
            "excluded",
        }:
            raise ValueError("岗位评分门槛状态无效")
        if self.application_lane not in {
            "legacy",
            "primary",
            "stretch",
            "hold",
            "excluded",
        }:
            raise ValueError("岗位投递策略无效")
        if not 0 <= self.gate_penalty <= 100:
            raise ValueError("岗位评分门槛扣分必须在0到100之间")

    def to_dict(self) -> dict[str, Any]:
        self.validate()
        return asdict(self)

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "OpportunityAssessment":
        values = {
            name: payload[name]
            for name in cls.__dataclass_fields__
            if name in payload
        }
        assessment = cls(**values)
        assessment.validate()
        return assessment


def effective_assessment_gate(
    assessment: OpportunityAssessment,
    settings: CareerScoringSettings,
) -> tuple[str, list[str]]:
    """Evaluate both current and legacy assessments against component gates."""

    component_specs = (
        ("fit", "岗位匹配", assessment.fit_score, settings.fit_minimum_score),
        ("salary", "薪资", assessment.salary_score, settings.salary_minimum_score),
        ("company", "公司情况", assessment.company_score, settings.company_minimum_score),
        (
            "competition",
            "竞争可达性",
            assessment.competition_score,
            settings.competition_minimum_score,
        ),
        (
            "longTerm",
            "长期发展价值",
            assessment.long_term_score,
            settings.long_term_minimum_score,
        ),
    )
    failures: list[str] = []
    exclusions: list[str] = list(assessment.exclusion_reasons)
    unknowns: list[str] = []
    for component, label, score, default_minimum in component_specs:
        scorecard_item = assessment.scorecard.get(component, {})
        minimum = default_minimum
        status = str(scorecard_item.get("status", "")).strip()
        if score < settings.critical_component_score:
            exclusions.append(
                f"{label}{score}分，低于极低淘汰线"
                f"{settings.critical_component_score}分"
            )
        elif score < minimum:
            failures.append(f"{label}{score}分，未达到及格线{minimum}分")
        if status == "excluded":
            exclusions.append(f"{label}存在已确认的服务端淘汰条件")
        elif status == "unknown":
            unknowns.append(f"{label}资料不足，不能视为通过")
        elif status == "review":
            failures.append(f"{label}存在待人工复核条件")

    if exclusions:
        return "excluded", list(dict.fromkeys(exclusions))
    if unknowns:
        return "needs_research", list(dict.fromkeys(unknowns))
    if failures:
        return "review", list(
            dict.fromkeys([*failures, *assessment.gate_failures])
        )
    return "pass", []


def effective_application_lane(
    assessment: OpportunityAssessment,
    settings: CareerScoringSettings,
) -> tuple[str, list[str]]:
    """Return the server-derived application strategy with a safe legacy fallback.

    ``gate_state`` answers whether evidence and component thresholds pass.
    ``application_lane`` answers whether the candidate should invest in this
    opportunity.  Keeping them separate lets a narrowly defined experience
    shortfall remain visible as a stretch application without pretending that
    the JD requirement was met.
    """

    if assessment.application_lane != "legacy":
        return (
            assessment.application_lane,
            list(dict.fromkeys(assessment.application_lane_reasons)),
        )

    gate_state, gate_reasons = effective_assessment_gate(assessment, settings)
    if gate_state == "excluded":
        return "excluded", gate_reasons
    if gate_state != "pass":
        return "hold", gate_reasons
    if assessment.total_score >= 65:
        return "primary", ["五项门槛均通过且有效综合分达到65分"]
    return "hold", [
        f"有效综合分{assessment.total_score}分，低于主投基准65分"
    ]


@dataclass(frozen=True, slots=True)
class ApplicationEvent:
    event_id: int
    opportunity_id: str
    event_type: str
    note: str
    occurred_at: str


@dataclass(frozen=True, slots=True)
class CompanyResearchEvidence:
    evidence_id: str
    opportunity_id: str
    category: str
    source_url: str
    source_title: str
    summary: str
    confidence: int = 70
    stance: str = "neutral"
    claim_type: str = "reported_claim"
    source_type: str = "public_web"
    source_tier: str = "secondary"
    published_at: str = ""
    source_excerpt: str = ""
    content_hash: str = ""
    scope: str = "job"
    company_key: str = ""
    citation_key: str = ""
    supersedes_evidence_id: str = ""
    captured_at: str = field(default_factory=utc_now_iso)

    def validate(self) -> None:
        if not self.evidence_id.strip():
            raise ValueError("研究证据标识不能为空")
        if not self.opportunity_id.strip():
            raise ValueError("研究证据缺少岗位标识")
        if not self.category.strip():
            raise ValueError("研究证据缺少分类")
        if not self.source_url.strip():
            raise ValueError("研究证据缺少来源链接")
        if not self.source_title.strip():
            raise ValueError("研究证据缺少来源标题")
        if not self.summary.strip():
            raise ValueError("研究证据缺少摘要")
        if not 0 <= self.confidence <= 100:
            raise ValueError("研究证据可信度必须在0到100之间")
        if self.stance not in {"positive", "neutral", "negative", "mixed"}:
            raise ValueError("研究证据倾向必须为positive、neutral、negative或mixed")
        if self.claim_type not in {
            "verified_fact",
            "reported_claim",
            "model_inference",
            "unknown",
        }:
            raise ValueError("研究证据事实类型无效")
        if self.source_type not in {
            "company_official",
            "government_registry",
            "recruitment_platform",
            "employee_review",
            "news_media",
            "public_web",
            "manual",
        }:
            raise ValueError("研究证据来源类型无效")
        if self.source_tier not in {"primary", "secondary", "community", "unknown"}:
            raise ValueError("研究证据来源等级无效")
        if self.claim_type == "verified_fact" and (
            self.confidence < 60
            or self.source_tier in {"community", "unknown"}
            or self.source_type == "employee_review"
        ):
            raise ValueError(
                "已核实事实必须来自非社区来源、可信度不低于60；员工评价只能作为外部说法"
            )
        if self.scope not in {"company", "job"}:
            raise ValueError("研究证据作用域必须为company或job")
        if self.scope == "company" and not self.company_key.strip():
            raise ValueError("公司级研究证据必须绑定稳定公司身份")
        if self.scope == "job" and self.company_key.strip():
            raise ValueError("岗位级研究证据不得携带公司级身份")
        if len(self.source_excerpt) > 1000:
            raise ValueError("研究证据原文摘录不能超过1000字")
        if self.content_hash and len(self.content_hash) != 64:
            raise ValueError("研究证据内容哈希无效")
        if self.citation_key and not self.citation_key.startswith("E-"):
            raise ValueError("研究证据引用号无效")


@dataclass(frozen=True, slots=True)
class JobRequirement:
    requirement_id: str
    opportunity_id: str
    category: str
    canonical_name: str
    requirement_text: str
    importance: str = "unknown"
    learnability: str = "unknown"
    source_kind: str = "jd"
    confidence: int = 80
    captured_at: str = field(default_factory=utc_now_iso)

    def validate(self) -> None:
        if not self.requirement_id.strip():
            raise ValueError("岗位要求标识不能为空")
        if not self.opportunity_id.strip():
            raise ValueError("岗位要求缺少岗位标识")
        if self.category not in {
            "responsibility",
            "skill",
            "education",
            "experience",
            "certificate",
            "language",
            "work_condition",
            "other",
        }:
            raise ValueError("岗位要求分类无效")
        if not self.canonical_name.strip():
            raise ValueError("岗位要求规范名称不能为空")
        if not self.requirement_text.strip():
            raise ValueError("岗位要求原文不能为空")
        if self.importance not in {"required", "preferred", "unknown"}:
            raise ValueError("岗位要求重要性无效")
        if self.learnability not in {"quick", "medium", "long", "constraint", "unknown"}:
            raise ValueError("岗位要求学习难度无效")
        if self.source_kind not in {
            "jd",
            "hr_chat",
            "manual",
            "model",
            "research",
        }:
            raise ValueError("岗位要求来源类型无效")
        if not 0 <= self.confidence <= 100:
            raise ValueError("岗位要求可信度必须在0到100之间")


@dataclass(frozen=True, slots=True)
class ApplicationDraft:
    draft_id: str
    opportunity_id: str
    resume_markdown: str
    message_draft: str
    status: str = "draft"
    approval_note: str = ""
    content_hash: str = ""
    source_fingerprint: str = ""
    profile_fingerprint: str = ""
    analysis_context_fingerprint: str = ""
    resume_revision_id: str = ""
    resume_revision_content_hash: str = ""
    approved_content_hash: str = ""
    approved_source_fingerprint: str = ""
    approved_profile_fingerprint: str = ""
    approved_analysis_context_fingerprint: str = ""
    approved_resume_revision_id: str = ""
    approved_resume_revision_content_hash: str = ""
    approved_at: str = ""
    version: int = 1
    created_at: str = field(default_factory=utc_now_iso)
    updated_at: str = field(default_factory=utc_now_iso)

    def validate(self) -> None:
        if not self.draft_id.strip():
            raise ValueError("投递草稿标识不能为空")
        if not self.opportunity_id.strip():
            raise ValueError("投递草稿缺少岗位标识")
        if not self.resume_markdown.strip():
            raise ValueError("投递草稿缺少岗位专属简历内容")
        if not self.message_draft.strip():
            raise ValueError("投递草稿缺少首轮沟通内容")
        if self.status not in {"draft", "approved", "cancelled"}:
            raise ValueError("投递草稿状态无效")
        expected_hash = application_draft_content_hash(
            self.resume_markdown,
            self.message_draft,
        )
        if self.content_hash and self.content_hash != expected_hash:
            raise ValueError("投递草稿内容哈希与正文不一致")
        if self.source_fingerprint and len(self.source_fingerprint) != 64:
            raise ValueError("投递草稿岗位来源指纹无效")
        if self.profile_fingerprint and len(self.profile_fingerprint) != 64:
            raise ValueError("投递草稿候选人画像指纹无效")
        if (
            self.analysis_context_fingerprint
            and len(self.analysis_context_fingerprint) != 64
        ):
            raise ValueError("投递草稿分析上下文指纹无效")
        if self.resume_revision_content_hash and len(
            self.resume_revision_content_hash
        ) != 64:
            raise ValueError("投递草稿简历修订内容哈希无效")
        if bool(self.resume_revision_id) != bool(self.resume_revision_content_hash):
            raise ValueError("投递草稿简历修订标识与内容哈希必须同时存在")
        if self.status == "approved" and (
            self.approved_content_hash != expected_hash
            or self.approved_source_fingerprint != self.source_fingerprint
            or self.approved_profile_fingerprint != self.profile_fingerprint
            or self.approved_analysis_context_fingerprint
            != self.analysis_context_fingerprint
            or not self.profile_fingerprint
            or not self.analysis_context_fingerprint
            or not self.approved_at.strip()
            or (
                bool(self.resume_revision_id)
                and (
                    self.approved_resume_revision_id != self.resume_revision_id
                    or self.approved_resume_revision_content_hash
                    != self.resume_revision_content_hash
                )
            )
        ):
            raise ValueError(
                "已批准草稿缺少与内容、岗位、画像和分析上下文绑定的批准记录"
            )
        if self.version < 1:
            raise ValueError("投递草稿版本必须大于0")


@dataclass(frozen=True, slots=True)
class CodexWorkItem:
    work_item_id: str
    work_type: str
    opportunity_id: str = ""
    conversation_key: str = ""
    dedupe_key: str = ""
    priority: int = 50
    status: str = "pending"
    assigned_actor: str = ""
    risk_level: str = "read"
    input_payload: dict[str, Any] = field(default_factory=dict)
    result_payload: dict[str, Any] = field(default_factory=dict)
    attempt_count: int = 0
    max_attempts: int = 3
    claim_token_hash: str = ""
    created_at: str = field(default_factory=utc_now_iso)
    updated_at: str = field(default_factory=utc_now_iso)
    claimed_at: str = ""
    lease_expires_at: str = ""
    completed_at: str = ""

    def validate(self) -> None:
        if not self.work_item_id.strip():
            raise ValueError("Codex工作项标识不能为空")
        if not self.work_type.strip():
            raise ValueError("Codex工作项类型不能为空")
        if len(self.dedupe_key) > 128:
            raise ValueError("Codex工作项去重键不能超过128字")
        if not 0 <= self.priority <= 100:
            raise ValueError("Codex工作项优先级必须在0到100之间")
        if self.status not in {
            "pending",
            "claimed",
            "completed",
            "failed",
            "cancelled",
            "dead_letter",
        }:
            raise ValueError("Codex工作项状态无效")
        if self.risk_level not in {"read", "draft", "external_write"}:
            raise ValueError("Codex工作项风险等级无效")
        if self.attempt_count < 0:
            raise ValueError("Codex工作项尝试次数不能为负数")
        if not 1 <= self.max_attempts <= 20:
            raise ValueError("Codex工作项最大尝试次数必须在1到20之间")
        if self.claim_token_hash and len(self.claim_token_hash) != 64:
            raise ValueError("Codex工作项领取令牌哈希无效")


@dataclass(frozen=True, slots=True)
class CodexArtifact:
    artifact_id: str
    artifact_type: str
    created_by: str
    content_payload: dict[str, Any]
    opportunity_id: str = ""
    conversation_key: str = ""
    work_item_id: str = ""
    status: str = "draft"
    created_at: str = field(default_factory=utc_now_iso)
    updated_at: str = field(default_factory=utc_now_iso)

    def validate(self) -> None:
        if not self.artifact_id.strip():
            raise ValueError("Codex产物标识不能为空")
        if not self.artifact_type.strip():
            raise ValueError("Codex产物类型不能为空")
        if not self.created_by.strip():
            raise ValueError("Codex产物必须记录创建者")
        if not isinstance(self.content_payload, dict) or not self.content_payload:
            raise ValueError("Codex产物内容不能为空")
        if self.status not in {"draft", "reviewed", "approved", "cancelled"}:
            raise ValueError("Codex产物状态无效")


@dataclass(frozen=True, slots=True)
class CodexAuditEvent:
    audit_id: str
    actor: str
    event_type: str
    payload: dict[str, Any]
    work_item_id: str = ""
    created_at: str = field(default_factory=utc_now_iso)

    def validate(self) -> None:
        if not self.audit_id.strip():
            raise ValueError("Codex审计事件标识不能为空")
        if not self.actor.strip():
            raise ValueError("Codex审计事件必须记录操作者")
        if not self.event_type.strip():
            raise ValueError("Codex审计事件类型不能为空")
