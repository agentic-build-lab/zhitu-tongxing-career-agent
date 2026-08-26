from __future__ import annotations

from dataclasses import asdict, dataclass
import re
from typing import Any
from urllib.parse import urlparse

from .application_readiness import ApplicationReadinessService
from .assessment_freshness import assessment_freshness
from .career_analysis import infer_employment_type
from .company_research_source_matrix import CompanyResearchPlanningService
from .company_research import CompanyResearchService
from .company_research_bootstrap import CompanyResearchBootstrapService
from .company_research_v2_models import (
    RESEARCH_TOPIC_DIMENSIONS,
    ResearchTopic,
    semantic_fingerprint,
    sanitize_public_reference_url,
    utc_now_iso,
)
from .interview_lab import InterviewLabRepository
from .opportunity_compensation import build_opportunity_compensation
from .opportunity_query_service import (
    build_application_strategy,
    build_location_context,
)
from .requirement_intelligence_v2 import RequirementIntelligenceV2Service
from .resume_studio import ResumeStudioRepository


COMPANY_360_WORKSPACE_CONTRACT_VERSION = "2.0"


_TOPIC_LABELS: dict[str, str] = {
    ResearchTopic.COMPANY_IDENTITY.value: "公司主体",
    ResearchTopic.COMPANY_BUSINESS.value: "公司与业务",
    ResearchTopic.PRODUCT_CUSTOMER.value: "产品与客户",
    ResearchTopic.INDUSTRY_COMPETITION.value: "行业与竞争",
    ResearchTopic.COMPANY_STAGE_FINANCING_OPERATIONS.value: "公司阶段、融资与经营",
    ResearchTopic.MANAGEMENT_PUBLIC_DIRECTION.value: "管理团队公开方向",
    ResearchTopic.ORGANIZATION_STABILITY.value: "组织稳定性",
    ResearchTopic.RECRUITING_TEAM.value: "招聘团队",
    ResearchTopic.EMPLOYMENT_RELATIONSHIP.value: "招聘与用工关系",
    ResearchTopic.ROLE_BUSINESS_CONNECTION.value: "岗位与业务联系",
    ResearchTopic.WORK_CULTURE.value: "工作文化",
    ResearchTopic.EMPLOYEE_REVIEW.value: "员工评价",
    ResearchTopic.COMPENSATION_SCHEDULE.value: "薪酬与作息",
    ResearchTopic.LEGAL_OPERATIONAL_REGULATORY_RISK.value: "法律、经营与监管风险",
    ResearchTopic.ROLE_RESPONSIBILITIES.value: "岗位职责",
    ResearchTopic.INTERVIEW_WRITTEN_TEST.value: "面试与笔试",
}

_LEGACY_TOPIC_BY_CATEGORY: dict[str, str] = {
    "company_overview": ResearchTopic.COMPANY_BUSINESS.value,
    "current_products": ResearchTopic.PRODUCT_CUSTOMER.value,
    "company_stage": ResearchTopic.COMPANY_STAGE_FINANCING_OPERATIONS.value,
    "industry_outlook": ResearchTopic.INDUSTRY_COMPETITION.value,
    "capital_activity": ResearchTopic.COMPANY_STAGE_FINANCING_OPERATIONS.value,
    "organization_stability": ResearchTopic.ORGANIZATION_STABILITY.value,
    "work_schedule": ResearchTopic.COMPENSATION_SCHEDULE.value,
    "salary_benefits": ResearchTopic.COMPENSATION_SCHEDULE.value,
    "salary_growth": ResearchTopic.COMPENSATION_SCHEDULE.value,
    "travel_requirements": ResearchTopic.ROLE_RESPONSIBILITIES.value,
    "interview_format": ResearchTopic.INTERVIEW_WRITTEN_TEST.value,
    "written_test": ResearchTopic.INTERVIEW_WRITTEN_TEST.value,
    "interview_difficulty": ResearchTopic.INTERVIEW_WRITTEN_TEST.value,
    "interview_topics": ResearchTopic.INTERVIEW_WRITTEN_TEST.value,
    "role_responsibilities": ResearchTopic.ROLE_RESPONSIBILITIES.value,
    "employment_relationship": ResearchTopic.EMPLOYMENT_RELATIONSHIP.value,
    "role_business_connection": ResearchTopic.ROLE_BUSINESS_CONNECTION.value,
    "employee_review": ResearchTopic.EMPLOYEE_REVIEW.value,
    "risk": ResearchTopic.LEGAL_OPERATIONAL_REGULATORY_RISK.value,
}


def _legacy_research_evidence_payload(item: object) -> dict[str, Any] | None:
    category = str(getattr(item, "category", "")).strip()
    topic = _LEGACY_TOPIC_BY_CATEGORY.get(category)
    if not topic:
        return None
    source_type = str(getattr(item, "source_type", "public_web"))
    source_category = (
        "official_regulatory"
        if source_type == "government_registry"
        else "company_first_party"
        if source_type == "company_official"
        else "recruitment_platform"
        if source_type == "recruitment_platform"
        else "employee_review_interview"
        if source_type == "employee_review"
        else "authoritative_news_industry"
        if source_type == "news_media"
        else "unclassified"
    )
    claim_type = str(getattr(item, "claim_type", "reported_claim"))
    source_url = _safe_public_url(getattr(item, "source_url", ""))
    source_host = (urlparse(source_url).hostname or "").casefold()
    if source_host.startswith("www."):
        source_host = source_host[4:]
    return {
        "evidenceId": str(getattr(item, "evidence_id", "")),
        "dimension": RESEARCH_TOPIC_DIMENSIONS[topic],
        "researchTopic": topic,
        "legacyCategory": category,
        "summary": str(getattr(item, "summary", "")),
        "sourceUrl": source_url,
        "sourceTitle": _safe_source_title(getattr(item, "source_title", "")),
        "publishedAt": str(getattr(item, "published_at", "")),
        "capturedAt": str(getattr(item, "captured_at", "")),
        "sourceCategory": source_category,
        "sourceTier": str(getattr(item, "source_tier", "secondary")),
        "sourceFamily": source_host or "legacy_public_research",
        "confidence": int(getattr(item, "confidence", 0)),
        "claimType": claim_type,
        "stance": str(getattr(item, "stance", "neutral")),
        "relation": "supplementary",
        "verificationStatus": (
            "verified" if claim_type == "verified_fact" else "pending"
        ),
        "criticality": "normal",
        "legacyEvidence": True,
    }


def _safe_public_url(value: object) -> str:
    raw = str(value or "").strip()
    if not raw:
        return ""
    try:
        return sanitize_public_reference_url(raw)
    except ValueError:
        return ""


def _safe_source_title(value: object) -> str:
    raw = str(value or "").strip()
    if (
        not raw
        or raw.casefold().startswith(("local:", "file:"))
        or raw.startswith(("/", "\\"))
        or re.match(r"^[a-zA-Z]:[\\/]", raw)
        or "\\" in raw
        or "/" in raw
    ):
        return ""
    return raw[:1_000]


_CANDIDATE_WEB_FORBIDDEN_KEYS = frozenset(
    {
        "personalconstraints",
        "privatecandidateconstraints",
        "privatelocation",
        "privatecandidatelocation",
        "exactcandidatelocation",
        "candidateexactlocation",
        "candidateaddress",
        "homeaddress",
        "residentialaddress",
        "exactaddress",
        "addresstext",
        "sourcepath",
        "localpath",
        "filepath",
        "filesystempath",
        "absolutepath",
        "sourcefilepath",
        "localfilepath",
        "sourcefile",
        "localfile",
    }
)
_CANDIDATE_WEB_LOCATION_COMPONENT_KEYS = frozenset(
    {
        "latitude",
        "longitude",
        "coordinates",
        "stationtext",
        "landmarktext",
    }
)
_PUBLIC_URL_IN_TEXT = re.compile(r"(?i)https?://[^\s<>\"']+")
_LOCAL_PATH_IN_TEXT = re.compile(
    r"(?i)(?<![a-z0-9])(?:"
    r"local:|file:(?://)?|[a-z]:[\\/]|\\\\|"
    r"/(?:home|users|tmp|var/tmp|private|mnt|workspace|root|opt|etc|srv)(?:/|$)"
    r")[^\s<>\"']*"
)
_GENERIC_POSIX_PATH_IN_TEXT = re.compile(
    r"(?<![:/a-zA-Z0-9])/(?:[^\s<>\"';,]+(?:/[^\s<>\"';,]+)*)"
    r"(?=$|[\s<>\"';,])"
)
_CREDENTIAL_PAIR_IN_TEXT = re.compile(
    r"(?i)(?:^|(?<=[?&\s]))(?:access[_-]?token|api[_-]?key|auth|"
    r"authorization|credential|password|secret|security[_-]?token|sig|"
    r"signature)\s*=\s*[^&\s]+"
)
_CANDIDATE_PRECISE_ADDRESS_IN_TEXT = re.compile(
    r"(?i)(?P<label>(?:my\s+(?:home|residential|exact|precise)\s+address|"
    r"candidate(?:'s)?\s+(?:home\s+)?address|home\s+address|i\s+live\s+at|"
    r"我的(?:家庭|精确|详细|居住)?(?:住址|地址)|"
    r"候选人(?:精确|家庭|居住)?地址|家庭住址|现居地址|"
    r"我(?:目前)?住在|我家(?:住)?在|住址为|地址为|居住地是)"
    r"\s*(?:is|at|[:：=]|是|为)?\s*)(?P<value>[^\n,，;；]+)"
)


def _normalized_web_key(value: object) -> str:
    return re.sub(r"[^a-z0-9]", "", str(value).casefold())


def _sanitize_candidate_web_text(
    value: str,
    *,
    forbidden_texts: tuple[str, ...],
) -> str:
    sanitized = value
    for forbidden in forbidden_texts:
        if forbidden:
            sanitized = re.sub(
                re.escape(forbidden),
                "[redacted_private_value]",
                sanitized,
                flags=re.IGNORECASE,
            )

    def replace_url(match: re.Match[str]) -> str:
        raw = match.group(0)
        trailing = ""
        while raw and raw[-1] in ".,;:!?)]}":
            trailing = raw[-1] + trailing
            raw = raw[:-1]
        try:
            public_url = sanitize_public_reference_url(raw)
        except ValueError:
            public_url = "[redacted_credential_url]"
        return public_url + trailing

    sanitized = _PUBLIC_URL_IN_TEXT.sub(replace_url, sanitized)
    sanitized = _LOCAL_PATH_IN_TEXT.sub("[redacted_local_path]", sanitized)
    sanitized = _GENERIC_POSIX_PATH_IN_TEXT.sub(
        "[redacted_local_path]",
        sanitized,
    )
    sanitized = _CREDENTIAL_PAIR_IN_TEXT.sub(
        "[redacted_credential]",
        sanitized,
    )
    sanitized = _CANDIDATE_PRECISE_ADDRESS_IN_TEXT.sub(
        lambda match: f"{match.group('label')}[redacted_private_value]",
        sanitized,
    )
    return sanitized


def _sanitize_candidate_web_payload(
    payload: dict[str, Any],
    *,
    forbidden_texts: tuple[str, ...] = (),
) -> dict[str, Any]:
    """Return a recursively redacted DTO safe for the local Candidate Web UI."""

    omitted = object()

    def sanitize(value: object, path: tuple[str, ...]) -> object:
        if isinstance(value, dict):
            result: dict[str, object] = {}
            for raw_key, child in value.items():
                public_key = str(raw_key)
                normalized_key = _normalized_web_key(public_key)
                if normalized_key in _CANDIDATE_WEB_FORBIDDEN_KEYS:
                    continue
                candidate_location_scope = any(
                    any(
                        marker in ancestor
                        for marker in (
                            "candidate",
                            "private",
                            "home",
                            "residential",
                            "exactlocation",
                        )
                    )
                    for ancestor in path
                )
                if (
                    candidate_location_scope
                    and normalized_key in _CANDIDATE_WEB_LOCATION_COMPONENT_KEYS
                ):
                    continue
                sanitized_child = sanitize(
                    child,
                    (*path, normalized_key),
                )
                if sanitized_child is not omitted:
                    result[public_key] = sanitized_child
            return result
        if isinstance(value, (list, tuple)):
            result_items: list[object] = []
            for child in value:
                sanitized_child = sanitize(child, path)
                if sanitized_child is not omitted:
                    result_items.append(sanitized_child)
            return result_items
        if isinstance(value, str):
            return _sanitize_candidate_web_text(
                value,
                forbidden_texts=forbidden_texts,
            )
        return value

    sanitized = sanitize(payload, ())
    return sanitized if isinstance(sanitized, dict) else {}


def _field(payload: dict[str, object], *names: str, default: object = "") -> object:
    for name in names:
        if name in payload:
            return payload[name]
    return default


@dataclass(frozen=True, slots=True)
class Company360Workspace:
    generated_at: str
    identity: dict[str, Any]
    company_summary: dict[str, Any]
    research: dict[str, Any]
    opportunities: list[dict[str, Any]]
    requirements: dict[str, Any]
    materials: dict[str, Any]
    communications: dict[str, Any]
    interview_plan: dict[str, Any]
    safety: dict[str, Any]
    input_fingerprint: str

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "contractVersion": COMPANY_360_WORKSPACE_CONTRACT_VERSION,
            "generatedAt": self.generated_at,
            "identity": self.identity,
            "companySummary": self.company_summary,
            "research": self.research,
            "opportunities": self.opportunities,
            "requirements": self.requirements,
            "materials": self.materials,
            "communications": self.communications,
            "interviewPlan": self.interview_plan,
            "safety": self.safety,
            "inputFingerprint": self.input_fingerprint,
        }


class Company360WorkspaceService:
    """Compose one local, read-only Company360 view across candidate workflows."""

    def __init__(self, career_repository, *, conversation_store: object | None = None) -> None:
        self.career_repository = career_repository
        self.research_repository = career_repository.company_research_v2()
        self.conversation_store = conversation_store

    def build(
        self,
        opportunity_id: str,
        *,
        profile_id: str = "primary",
        include_candidate_private_content: bool = False,
        max_opportunities: int = 200,
    ) -> dict[str, Any]:
        return self.build_dto(
            opportunity_id,
            profile_id=profile_id,
            include_candidate_private_content=include_candidate_private_content,
            max_opportunities=max_opportunities,
        ).to_public_dict()

    def build_dto(
        self,
        opportunity_id: str,
        *,
        profile_id: str = "primary",
        include_candidate_private_content: bool = False,
        max_opportunities: int = 200,
    ) -> Company360Workspace:
        normalized_id = opportunity_id.strip()
        if not normalized_id:
            raise ValueError("opportunity_id is required")
        if self.career_repository.get_opportunity(normalized_id) is None:
            raise ValueError("opportunity does not exist")
        return self._build_consistent(
            anchor_opportunity_id=normalized_id,
            explicit_entity_id="",
            profile_id=profile_id,
            include_candidate_private_content=include_candidate_private_content,
            max_opportunities=max_opportunities,
            retries_remaining=1,
        )

    def build_for_entity(
        self,
        entity_id: str,
        *,
        anchor_opportunity_id: str = "",
        profile_id: str = "primary",
        include_candidate_private_content: bool = False,
        max_opportunities: int = 200,
    ) -> dict[str, Any]:
        normalized_entity_id = entity_id.strip()
        if not normalized_entity_id:
            raise ValueError("entity_id is required")
        if self.research_repository.get_entity(normalized_entity_id) is None:
            raise ValueError("company entity does not exist")
        normalized_anchor = anchor_opportunity_id.strip()
        if normalized_anchor and self.career_repository.get_opportunity(normalized_anchor) is None:
            raise ValueError("anchor opportunity does not exist")
        return self._build_consistent(
            anchor_opportunity_id=normalized_anchor,
            explicit_entity_id=normalized_entity_id,
            profile_id=profile_id,
            include_candidate_private_content=include_candidate_private_content,
            max_opportunities=max_opportunities,
            retries_remaining=1,
        ).to_public_dict()

    def build_candidate_web_workspace(
        self,
        opportunity_id: str,
        *,
        profile_id: str = "primary",
        include_candidate_private_content: bool = False,
        max_opportunities: int = 200,
    ) -> dict[str, Any]:
        """Adapt the internal 2.0 workspace to the frozen Candidate Web v1 DTO."""

        normalized_id = opportunity_id.strip()
        opportunity = self.career_repository.get_opportunity(normalized_id)
        base_safety = {
            "readOnly": True,
            "externalSearch": False,
            "externalWrite": False,
            "crossJobSharingRequiresVerifiedIdentity": True,
            "applicationSubmissionEnabled": False,
            "messageSendingEnabled": False,
            "exactCandidateLocationIncluded": False,
            "unverifiedCompanyNameMergingAllowed": False,
        }
        if not normalized_id or opportunity is None:
            empty = {
                "contractVersion": "company_360_workspace_v1",
                "availability": "not_found",
                "opportunityContext": {
                    "opportunityId": normalized_id,
                    "companyName": "",
                    "jobTitle": "",
                    "entityId": "",
                    "identityStatus": "not_found",
                    "identitySharingAllowed": False,
                    "reason": "opportunity_not_found",
                },
                "company": None,
                "summary": {"researchBasicComplete": False},
                "completionPercent": 0.0,
                "readinessStatus": "researching",
                "dimensions": [],
                "evidence": [],
                "sourceCoverage": {},
                "conflicts": [],
                "gaps": [{"code": "opportunity_not_found"}],
                "nextActions": [],
                "opportunities": [],
                "candidateDecision": None,
                "artifacts": {
                    "resumeVersions": [],
                    "firstContactDrafts": [],
                    "conversations": [],
                    "interviewPlans": [],
                },
                "requirementsIntelligence": None,
                "safety": base_safety,
            }
            empty["inputFingerprint"] = semantic_fingerprint(empty)
            return empty

        # A displayed company name is enough to open an isolated research
        # workspace, but never enough to verify or merge a legal entity.
        CompanyResearchBootstrapService(
            self.career_repository
        ).ensure_for_opportunity(normalized_id)

        internal = self.build(
            normalized_id,
            profile_id=profile_id,
            include_candidate_private_content=include_candidate_private_content,
            max_opportunities=max_opportunities,
        )
        identity = internal["identity"]
        research = internal["research"]
        availability = (
            "available"
            if identity.get("state") == "verified"
            else "identity_unverified"
        )
        flattened_opportunities: list[dict[str, Any]] = []
        current_projection: dict[str, Any] | None = None
        for item in internal["opportunities"]:
            opportunity_payload = dict(item["opportunity"])
            readiness = item["applicationRecommendation"].get(
                "readiness", {}
            )
            candidate_recommendation = item["candidateMatch"].get(
                "recommendation", ""
            )
            adapted = {
                **opportunity_payload,
                "applicationStage": opportunity_payload.get("status", ""),
                "researchState": research.get(
                    "readinessStatus", "researching"
                ),
                "workflowStage": (
                    "application_ready"
                    if isinstance(readiness, dict)
                    and readiness.get("applicationReady") is True
                    else "draft_ready"
                    if isinstance(readiness, dict)
                    and readiness.get("draftReady") is True
                    else "research"
                ),
                "recommendation": candidate_recommendation,
                "candidateMatch": item["candidateMatch"],
                "commute": item["commute"],
                "applicationRecommendation": item[
                    "applicationRecommendation"
                ],
                "requirements": item["requirements"],
                "compensationAndConditions": item[
                    "compensationAndConditions"
                ],
                "opportunity": opportunity_payload,
            }
            flattened_opportunities.append(adapted)
            if opportunity_payload["opportunityId"] == normalized_id:
                current_projection = adapted
        materials = internal["materials"]
        communications = internal["communications"]
        interview_by_opportunity = internal["interviewPlan"].get(
            "byOpportunity", {}
        )
        interview_plans = [
            {"opportunityId": item_id, **payload}
            for item_id, payload in interview_by_opportunity.items()
        ]
        summary = {
            **internal["companySummary"],
            **(
                research.get("summary", {})
                if isinstance(research.get("summary"), dict)
                else {}
            ),
        }
        requirements_intelligence = internal["requirements"].get(
            "intelligence"
        )
        web_evidence = [
            {
                **item,
                "sourceUrl": _safe_public_url(item.get("sourceUrl")),
                "sourceTitle": _safe_source_title(item.get("sourceTitle")),
            }
            for item in research.get("evidence", [])
        ]
        existing_evidence_ids = {
            str(item.get("evidenceId", "")) for item in web_evidence
        }
        for legacy in self.career_repository.list_research_evidence_context(
            normalized_id
        ):
            adapted_legacy = _legacy_research_evidence_payload(legacy)
            if (
                adapted_legacy is not None
                and adapted_legacy["evidenceId"] not in existing_evidence_ids
            ):
                web_evidence.append(adapted_legacy)
                existing_evidence_ids.add(str(adapted_legacy["evidenceId"]))
        decision_support = self._decision_support(
            opportunity=opportunity,
            evidence=web_evidence,
        )
        web_source_coverage: dict[str, dict[str, int]] = {}
        for category in sorted(
            {
                str(item.get("sourceCategory", "unclassified"))
                for item in web_evidence
            }
        ):
            category_items = [
                item
                for item in web_evidence
                if str(item.get("sourceCategory", "unclassified")) == category
            ]
            web_source_coverage[category] = {
                "records": len(category_items),
                "sourceFamilies": len(
                    {
                        str(item.get("sourceFamily", ""))
                        for item in category_items
                        if str(item.get("sourceFamily", ""))
                    }
                ),
                "verifiedRecords": sum(
                    item.get("verificationStatus") == "verified"
                    or item.get("claimType") == "verified_fact"
                    for item in category_items
                ),
            }
        evidence_by_id = {
            str(item.get("evidenceId", "")): item for item in web_evidence
        }
        web_topics = []
        for topic in research.get("topics", []):
            web_topics.append(
                {
                    **topic,
                    "claims": [
                        evidence_by_id.get(
                            str(item.get("evidenceId", "")),
                            {
                                **item,
                                "sourceUrl": _safe_public_url(
                                    item.get("sourceUrl")
                                ),
                                "sourceTitle": _safe_source_title(
                                    item.get("sourceTitle")
                                ),
                            },
                        )
                        for item in topic.get("claims", [])
                    ],
                }
            )
        public_safety = {
            **base_safety,
            "candidatePrivateContentIncluded": bool(
                include_candidate_private_content
            ),
            "conversationBindingPolicy": "explicit_opportunity_id_only",
        }
        research_service = CompanyResearchService(self.career_repository)
        research_policy = self.career_repository.load_company_research_policy(
            profile_id
        )
        public_safety["externalSearch"] = bool(research_policy.enabled)
        result = {
            "contractVersion": "company_360_workspace_v1",
            "availability": availability,
            "opportunityContext": {
                "opportunityId": normalized_id,
                "companyName": opportunity.company_name,
                "jobTitle": opportunity.job_title,
                "entityId": str(
                    (identity.get("entity") or {}).get("entityId", "")
                    if isinstance(identity.get("entity"), dict)
                    else ""
                ),
                "identityStatus": str(identity.get("state", "unbound")),
                "identitySharingAllowed": bool(
                    identity.get("crossJobSharingAllowed", False)
                ),
                "reason": str(identity.get("reason", "identity_unknown")),
            },
            "snapshotId": research.get("snapshotId"),
            "entityId": (
                (identity.get("entity") or {}).get("entityId")
                if isinstance(identity.get("entity"), dict)
                else None
            ),
            "version": research.get("snapshotVersion"),
            "company": identity.get("entity"),
            "summary": summary,
            "completionPercent": research.get("completionPercent", 0.0),
            "readinessStatus": research.get("readinessStatus", "researching"),
            "dimensions": research.get("dimensions", []),
            "topics": web_topics,
            "evidence": web_evidence,
            "sourceCoverage": web_source_coverage,
            "conflicts": research.get("conflicts", []),
            "freshness": research.get("freshness", {}),
            "gaps": research.get("gaps", []),
            "nextActions": research.get("nextActions", []),
            "researchPlanning": research.get("planning", {}),
            "researchPolicy": research_policy.to_public_dict(),
            "researchPhases": {
                "initial": research_service.build_phase_plan(
                    normalized_id,
                    phase="initial",
                ),
                "deep": research_service.build_phase_plan(
                    normalized_id,
                    phase="deep",
                ),
            },
            "opportunities": flattened_opportunities,
            "candidateDecision": (
                {
                    "opportunityId": normalized_id,
                    "candidateMatch": current_projection["candidateMatch"],
                    "commute": current_projection["commute"],
                    "applicationRecommendation": current_projection[
                        "applicationRecommendation"
                    ],
                }
                if current_projection is not None
                else None
            ),
            "companyDecisionSupport": decision_support,
            "artifacts": {
                "resumeVersions": materials.get("resumeDocuments", []),
                "firstContactDrafts": materials.get(
                    "applicationDrafts", []
                ),
                "conversations": communications.get("conversations", []),
                "interviewPlans": interview_plans,
            },
            "requirementsIntelligence": requirements_intelligence,
            "safety": public_safety,
            "createdAt": internal["generatedAt"],
            "internalWorkspaceFingerprint": internal["inputFingerprint"],
        }
        profile = self.career_repository.load_profile(profile_id)
        result = _sanitize_candidate_web_payload(
            result,
            forbidden_texts=(profile.personal_constraints.strip(),),
        )
        result["inputFingerprint"] = semantic_fingerprint(
            {
                key: value
                for key, value in result.items()
                if key not in {"generatedAt", "inputFingerprint"}
            }
        )
        return result

    @staticmethod
    def _decision_support(*, opportunity, evidence: list[dict[str, Any]]) -> dict[str, Any]:
        """Build a compact decision aid without turning unknowns into facts."""

        active = [
            item
            for item in evidence
            if str(item.get("verificationStatus", "pending"))
            not in {"rejected", "superseded", "stale"}
        ]
        topics = {
            str(item.get("researchTopic", ""))
            for item in active
            if str(item.get("researchTopic", ""))
        }
        verified = [
            item
            for item in active
            if item.get("verificationStatus") == "verified"
            or item.get("claimType") == "verified_fact"
        ]
        source_families = {
            str(item.get("sourceFamily", ""))
            for item in active
            if str(item.get("sourceFamily", ""))
        }
        negative = [
            str(item.get("summary", "")).strip()
            for item in active
            if item.get("stance") == "negative"
            or item.get("relation") == "contradicting"
        ]
        positive = [
            str(item.get("summary", "")).strip()
            for item in active
            if item.get("stance") == "positive"
            or item.get("relation") == "supporting"
        ]
        decision_areas = (
            ("公司做什么", {"company_business", "product_customer"}),
            (
                "行业与发展",
                {"industry_competition", "company_stage_financing_operations"},
            ),
            (
                "岗位为何存在",
                {"role_business_connection", "role_responsibilities"},
            ),
            ("招聘与用工关系", {"employment_relationship"}),
            ("薪资与成长", {"compensation_schedule"}),
            ("面试与笔试", {"interview_written_test"}),
            ("员工体验", {"employee_review", "work_culture"}),
            (
                "司法、监管与经营风险",
                {"legal_operational_regulatory_risk"},
            ),
        )
        unknowns = [
            label
            for label, area_topics in decision_areas
            if topics.isdisjoint(area_topics)
        ]
        relationship_type = str(
            getattr(opportunity, "hiring_relationship_type", "unknown")
            or "unknown"
        )
        relationship_labels = {
            "direct_hire": "疑似企业直聘",
            "headhunter": "疑似猎头代招",
            "staffing_outsourcing": "疑似人力服务或外包招聘",
            "labor_dispatch": "疑似劳务派遣",
            "project_outsourcing": "疑似项目外包",
            "unknown": "尚未确认",
        }
        coverage_percent = round(
            (len(decision_areas) - len(unknowns)) / len(decision_areas) * 100
        )
        if any(item.get("verificationStatus") == "conflict" for item in active):
            verdict = "evidence_conflict"
            verdict_label = "证据存在冲突，暂不下结论"
        elif negative:
            verdict = "cautious_review"
            verdict_label = "发现风险信号，建议核实后再推进"
        elif coverage_percent >= 75 and len(source_families) >= 3:
            verdict = "decision_supporting"
            verdict_label = "已有较完整依据，可辅助判断"
        else:
            verdict = "insufficient"
            verdict_label = "信息仍不足，继续系统调研"
        return {
            "verdict": verdict,
            "verdictLabel": verdict_label,
            "coveragePercent": coverage_percent,
            "evidenceCount": len(active),
            "verifiedCount": len(verified),
            "reportedCount": len(active) - len(verified),
            "independentSourceCount": len(source_families),
            "employmentRelationship": {
                "type": relationship_type,
                "label": relationship_labels.get(relationship_type, "尚未确认"),
                "confidence": int(
                    getattr(opportunity, "hiring_relationship_confidence", 0)
                    or 0
                ),
                "signals": list(
                    getattr(opportunity, "hiring_relationship_signals", []) or []
                )[:5],
            },
            "positiveSignals": [item for item in positive if item][:3],
            "riskSignals": [item for item in negative if item][:3],
            "decisiveUnknowns": unknowns,
            "nextRecommendation": (
                f"优先补齐：{'、'.join(unknowns[:3])}"
                if unknowns
                else "核对最新时效与冲突后，再结合岗位匹配度决定是否推进"
            ),
            "guardrail": "未知不等于没有；负面结论必须保留来源并交叉核验。",
        }

    def _build_consistent(
        self,
        *,
        anchor_opportunity_id: str,
        explicit_entity_id: str,
        profile_id: str,
        include_candidate_private_content: bool,
        max_opportunities: int,
        retries_remaining: int,
    ) -> Company360Workspace:
        workspace, entity_id, starting_research_fingerprint = self._build_once(
            anchor_opportunity_id=anchor_opportunity_id,
            explicit_entity_id=explicit_entity_id,
            profile_id=profile_id.strip() or "primary",
            include_candidate_private_content=include_candidate_private_content,
            max_opportunities=max_opportunities,
        )
        if entity_id:
            ending = self.research_repository.build_company_360_snapshot(
                entity_id,
                persist=False,
            )
            if ending.input_fingerprint != starting_research_fingerprint:
                if retries_remaining:
                    return self._build_consistent(
                        anchor_opportunity_id=anchor_opportunity_id,
                        explicit_entity_id=explicit_entity_id,
                        profile_id=profile_id,
                        include_candidate_private_content=include_candidate_private_content,
                        max_opportunities=max_opportunities,
                        retries_remaining=retries_remaining - 1,
                    )
                raise RuntimeError("company research changed while building Company360")
        return workspace

    def _build_once(
        self,
        *,
        anchor_opportunity_id: str,
        explicit_entity_id: str,
        profile_id: str,
        include_candidate_private_content: bool,
        max_opportunities: int,
    ) -> tuple[Company360Workspace, str, str]:
        if isinstance(max_opportunities, bool) or not 1 <= int(max_opportunities) <= 500:
            raise ValueError("max_opportunities must be between 1 and 500")
        binding = (
            self.research_repository.get_opportunity_binding(anchor_opportunity_id)
            if anchor_opportunity_id
            else None
        )
        shared_entity = (
            self.research_repository.shared_entity_for_opportunity(
                anchor_opportunity_id
            )
            if anchor_opportunity_id
            else None
        )
        entity = shared_entity
        if entity is None and explicit_entity_id:
            entity = self.research_repository.get_entity(explicit_entity_id)
        if entity is None and binding is not None:
            entity = self.research_repository.get_entity(binding.entity_id)

        research_snapshot = (
            self.research_repository.build_company_360_snapshot(
                entity.entity_id,
                persist=False,
            )
            if entity is not None
            else None
        )
        if shared_entity is not None:
            identity_state = "verified"
            opportunity_ids = list(
                research_snapshot.payload.get("verifiedOpportunityIds", [])
            )
            if anchor_opportunity_id not in opportunity_ids:
                opportunity_ids.append(anchor_opportunity_id)
            cross_job_sharing = True
            identity_reason = "stable_verified_entity_and_binding"
        elif entity is not None:
            identity_state = (
                "verification_invalid"
                if binding is not None and binding.binding_status == "verified"
                else "pending"
            )
            opportunity_ids = [anchor_opportunity_id] if anchor_opportunity_id else []
            cross_job_sharing = False
            identity_reason = "cross_job_sharing_blocked_until_identity_is_verified"
        else:
            identity_state = "unbound"
            opportunity_ids = [anchor_opportunity_id] if anchor_opportunity_id else []
            cross_job_sharing = False
            identity_reason = "opportunity_has_no_company_entity_binding"
        opportunity_ids = sorted(
            {
                str(item).strip()
                for item in opportunity_ids
                if str(item).strip()
                and self.career_repository.get_opportunity(str(item).strip()) is not None
            }
        )
        if len(opportunity_ids) > int(max_opportunities):
            raise ValueError("company opportunity count exceeds max_opportunities")

        identity = {
            "state": identity_state,
            "reason": identity_reason,
            "crossJobSharingAllowed": cross_job_sharing,
            "anchorOpportunityId": anchor_opportunity_id or None,
            "binding": binding.to_public_dict() if binding is not None else None,
            "entity": entity.to_public_dict() if entity is not None else None,
            "opportunityIds": opportunity_ids,
        }
        research = self._research_projection(research_snapshot)
        planning = (
            CompanyResearchPlanningService(self.career_repository).plan(
                entity.entity_id,
                opportunity_id=anchor_opportunity_id,
            )
            if entity is not None
            else {
                "state": "identity_required",
                "mode": "plan_only_no_network",
                "entries": [],
            }
        )
        research["planning"] = planning

        opportunities = [
            self._opportunity_projection(opportunity_id)
            for opportunity_id in opportunity_ids
        ]
        requirements = self._requirements_projection(
            anchor_opportunity_id=(
                anchor_opportunity_id
                or (opportunity_ids[0] if opportunity_ids else "")
            ),
            opportunity_projections=opportunities,
            profile_id=profile_id,
        )
        materials = self._materials_projection(
            opportunity_ids,
            profile_id=profile_id,
            include_candidate_private_content=include_candidate_private_content,
        )
        communications = self._communications_projection(
            opportunity_ids,
            include_candidate_private_content=include_candidate_private_content,
        )
        interview_plan = self._interview_projection(
            opportunity_ids,
            requirements=requirements,
        )
        company_summary = self._company_summary(
            identity=identity,
            research=research,
            opportunities=opportunities,
        )
        safety = {
            "readOnly": True,
            "externalSearchPerformed": False,
            "externalWritePerformed": False,
            "applicationSubmissionEnabled": False,
            "messageSendingEnabled": False,
            "candidatePrivateContentIncluded": bool(
                include_candidate_private_content
            ),
            "exactCandidateLocationIncluded": False,
            "unverifiedCompanyNameMergingAllowed": False,
            "conversationBindingPolicy": "explicit_opportunity_id_only",
        }
        fingerprint_input = {
            "contractVersion": COMPANY_360_WORKSPACE_CONTRACT_VERSION,
            "identity": identity,
            "companySummary": company_summary,
            "research": research,
            "opportunities": opportunities,
            "requirements": requirements,
            "materials": materials,
            "communications": communications,
            "interviewPlan": interview_plan,
            "safety": safety,
        }
        workspace = Company360Workspace(
            generated_at=utc_now_iso(),
            identity=identity,
            company_summary=company_summary,
            research=research,
            opportunities=opportunities,
            requirements=requirements,
            materials=materials,
            communications=communications,
            interview_plan=interview_plan,
            safety=safety,
            input_fingerprint=semantic_fingerprint(fingerprint_input),
        )
        return (
            workspace,
            entity.entity_id if entity is not None else "",
            research_snapshot.input_fingerprint if research_snapshot is not None else "",
        )

    @staticmethod
    def _research_projection(snapshot) -> dict[str, Any]:
        if snapshot is None:
            return {
                "state": "identity_required",
                "readinessStatus": "researching",
                "completionPercent": 0.0,
                "summary": {"researchBasicComplete": False},
                "topics": [
                    {
                        "researchTopic": topic,
                        "label": _TOPIC_LABELS[topic],
                        "dimension": dimension,
                        "state": "unknown",
                        "claims": [],
                        "sourceCategories": [],
                        "lastCapturedAt": "",
                        "nextRefreshAt": "",
                    }
                    for topic, dimension in RESEARCH_TOPIC_DIMENSIONS.items()
                ],
                "dimensions": [],
                "evidence": [],
                "sourceCoverage": {},
                "conflicts": [],
                "freshness": {"staleDimensionCount": 0, "nextRefreshAt": ""},
                "gaps": [{"code": "identity_required"}],
                "nextActions": ["verify_company_identity"],
            }
        payload = snapshot.payload
        dimensions = list(payload.get("dimensions", []))
        evidence = list(payload.get("evidence", []))
        conflicts = list(payload.get("conflicts", []))
        dimension_by_id = {
            str(item.get("dimension", "")): item for item in dimensions
        }
        topics: list[dict[str, Any]] = []
        for topic, dimension in RESEARCH_TOPIC_DIMENSIONS.items():
            topic_evidence = [
                item for item in evidence if item.get("researchTopic") == topic
            ]
            dimension_state = dimension_by_id.get(dimension, {})
            topics.append(
                {
                    "researchTopic": topic,
                    "label": _TOPIC_LABELS[topic],
                    "dimension": dimension,
                    "state": dimension_state.get("state", "unknown"),
                    "claims": topic_evidence,
                    "sourceCategories": sorted(
                        {
                            str(item.get("sourceCategory", ""))
                            for item in topic_evidence
                            if str(item.get("sourceCategory", ""))
                        }
                    ),
                    "lastCapturedAt": max(
                        (
                            str(item.get("capturedAt", ""))
                            for item in topic_evidence
                        ),
                        default="",
                    ),
                    "nextRefreshAt": dimension_state.get("nextRefreshAt", ""),
                    "conflictIds": [
                        item.get("conflictId")
                        for item in conflicts
                        if item.get("dimension") == dimension
                        and item.get("status") == "open"
                    ],
                }
            )
        future_refreshes = sorted(
            str(item.get("nextRefreshAt", ""))
            for item in dimensions
            if str(item.get("nextRefreshAt", ""))
            and item.get("state") != "stale"
        )
        return {
            "state": "available",
            "snapshotId": snapshot.snapshot_id,
            "snapshotVersion": snapshot.version,
            "inputFingerprint": snapshot.input_fingerprint,
            "readinessStatus": snapshot.readiness_status,
            "completionPercent": snapshot.completion_percent,
            "summary": payload.get("summary", {}),
            "topics": topics,
            "dimensions": dimensions,
            "evidence": evidence,
            "sourceCoverage": payload.get("sourceCoverage", {}),
            "conflicts": conflicts,
            "freshness": {
                "staleDimensionCount": sum(
                    item.get("state") == "stale" for item in dimensions
                ),
                "nextRefreshAt": future_refreshes[0] if future_refreshes else "",
            },
            "gaps": payload.get("gaps", []),
            "nextActions": payload.get("nextActions", []),
            "researchRuns": payload.get("researchRuns", []),
            "readinessPolicy": payload.get("readinessPolicy", {}),
        }

    def _opportunity_projection(self, opportunity_id: str) -> dict[str, Any]:
        opportunity = self.career_repository.get_opportunity(opportunity_id)
        if opportunity is None:
            raise RuntimeError("bound opportunity disappeared while building Company360")
        requirements = self.career_repository.list_job_requirements(opportunity_id)
        assessment = self.career_repository.get_assessment(opportunity_id)
        freshness = assessment_freshness(self.career_repository, opportunity_id)
        readiness = ApplicationReadinessService(self.career_repository).evaluate(
            opportunity_id
        )
        strategy = build_application_strategy(
            assessment if freshness.get("current") else None,
            self.career_repository.load_scoring_settings(),
        )
        compensation = build_opportunity_compensation(opportunity, requirements)
        return {
            "opportunity": {
                "opportunityId": opportunity.opportunity_id,
                "companyName": opportunity.company_name,
                "jobTitle": opportunity.job_title,
                "city": opportunity.city,
                "salaryText": opportunity.salary_text,
                "employmentType": infer_employment_type(opportunity),
                "status": opportunity.status.value,
                "source": opportunity.source,
                "sourceUrl": _safe_public_url(opportunity.source_url),
                "sourceTitle": _safe_source_title(opportunity.source_title),
                "dataQualityState": opportunity.data_quality_state,
                "updatedAt": opportunity.updated_at,
                "lastVerifiedAt": opportunity.last_verified_at,
                "expiresAt": opportunity.expires_at,
                "jdAvailable": bool(opportunity.jd_text.strip()),
                "jdExcerpt": opportunity.jd_text.strip()[:2_000],
                "roleResponsibilities": opportunity.role_responsibilities,
            },
            "candidateMatch": {
                "assessmentAvailable": assessment is not None,
                "assessmentCurrent": bool(freshness.get("current")),
                "freshness": freshness,
                "totalScore": assessment.total_score if assessment else None,
                "weightedScore": assessment.weighted_score if assessment else None,
                "scoreBreakdown": (
                    {
                        "fit": assessment.fit_score,
                        "salary": assessment.salary_score,
                        "company": assessment.company_score,
                        "competition": assessment.competition_score,
                        "longTerm": assessment.long_term_score,
                    }
                    if assessment
                    else None
                ),
                "matchedSkills": list(assessment.matched_skills) if assessment else [],
                "verifiedMatchedSkills": (
                    list(assessment.verified_matched_skills)
                    if assessment
                    else []
                ),
                "evidenceGapSkills": (
                    list(assessment.evidence_gap_skills)
                    if assessment
                    else []
                ),
                "skillEvidenceMaturity": (
                    dict(assessment.skill_evidence_maturity)
                    if assessment
                    else {}
                ),
                "quickLearnGaps": list(assessment.quick_learn_gaps) if assessment else [],
                "blockingGaps": list(assessment.blocking_gaps) if assessment else [],
                "recommendation": assessment.recommendation if assessment else "",
                "explanation": assessment.explanation if assessment else "",
            },
            "commute": build_location_context(
                self.career_repository,
                opportunity_id,
            ),
            "applicationRecommendation": {
                "strategy": strategy,
                "readiness": readiness,
                "liveSubmissionEnabled": False,
            },
            "requirements": {
                "count": len(requirements),
                "items": [asdict(item) for item in requirements],
            },
            "compensationAndConditions": {
                "compensation": compensation,
                "workSchedule": opportunity.work_schedule,
                "interviewFormat": opportunity.interview_format,
                "writtenTest": opportunity.written_test,
                "interviewDifficulty": opportunity.interview_difficulty,
                "interviewTopics": opportunity.interview_topics,
            },
        }

    def _requirements_projection(
        self,
        *,
        anchor_opportunity_id: str,
        opportunity_projections: list[dict[str, Any]],
        profile_id: str,
    ) -> dict[str, Any]:
        by_opportunity = {
            str(item["opportunity"]["opportunityId"]): item["requirements"]
            for item in opportunity_projections
        }
        if not anchor_opportunity_id:
            return {
                "state": "no_bound_opportunities",
                "byOpportunity": by_opportunity,
                "companyPanel": None,
                "consumerViews": None,
            }
        intelligence = RequirementIntelligenceV2Service(
            self.career_repository
        ).build(
            anchor_opportunity_id,
            profile_id=profile_id,
            market_limit=200,
        )
        return {
            "state": "available",
            "contractVersion": intelligence["contractVersion"],
            "inputFingerprint": intelligence["inputFingerprint"],
            "byOpportunity": by_opportunity,
            "intelligence": intelligence,
            "jobPanel": intelligence["jobPanel"],
            "companyPanel": intelligence["companyPanel"],
            "market": intelligence["market"],
            "consumerViews": intelligence["consumerViews"],
        }

    def _materials_projection(
        self,
        opportunity_ids: list[str],
        *,
        profile_id: str,
        include_candidate_private_content: bool,
    ) -> dict[str, Any]:
        studio = ResumeStudioRepository(self.career_repository)
        documents: list[dict[str, Any]] = []
        for document in studio.list_documents(profile_id):
            if (
                document.document_kind == "job_variant"
                and document.opportunity_id not in opportunity_ids
            ):
                continue
            head = studio.head_revision(document.resume_id)
            documents.append(
                {
                    "resumeId": document.resume_id,
                    "documentKey": document.document_key,
                    "documentKind": document.document_kind,
                    "opportunityId": document.opportunity_id or None,
                    "title": document.title,
                    "headRevisionId": document.head_revision_id or None,
                    "headRevision": (
                        {
                            "revisionId": head.revision_id,
                            "version": head.version,
                            "status": head.status,
                            "contentHash": head.content_hash,
                            "candidateFactsFingerprint": head.candidate_facts_fingerprint,
                            "analysisContextFingerprint": head.analysis_context_fingerprint,
                            "createdBy": head.created_by,
                            "updatedAt": head.updated_at,
                        }
                        if head is not None
                        else None
                    ),
                    "updatedAt": document.updated_at,
                }
            )
        drafts: list[dict[str, Any]] = []
        for opportunity_id in opportunity_ids:
            for draft in self.career_repository.list_application_drafts(
                opportunity_id,
                limit=50,
            ):
                drafts.append(
                    {
                        "draftId": draft.draft_id,
                        "opportunityId": draft.opportunity_id,
                        "status": draft.status,
                        "version": draft.version,
                        "contentHash": draft.content_hash,
                        "sourceFingerprint": draft.source_fingerprint,
                        "profileFingerprint": draft.profile_fingerprint,
                        "analysisContextFingerprint": draft.analysis_context_fingerprint,
                        "resumeRevisionId": draft.resume_revision_id or None,
                        "firstMessageAvailable": bool(draft.message_draft.strip()),
                        "firstMessage": (
                            draft.message_draft
                            if include_candidate_private_content
                            else None
                        ),
                        "resumeContentIncluded": False,
                        "updatedAt": draft.updated_at,
                    }
                )
        return {
            "resumeDocuments": documents,
            "applicationDrafts": drafts,
            "candidatePrivateContentIncluded": bool(
                include_candidate_private_content
            ),
            "resumeBodiesIncluded": False,
        }

    def _communications_projection(
        self,
        opportunity_ids: list[str],
        *,
        include_candidate_private_content: bool,
    ) -> dict[str, Any]:
        events_by_opportunity: dict[str, list[dict[str, Any]]] = {}
        for opportunity_id in opportunity_ids:
            events_by_opportunity[opportunity_id] = [
                {
                    "eventId": item.event_id,
                    "eventType": item.event_type,
                    "occurredAt": item.occurred_at,
                    "noteAvailable": bool(item.note.strip()),
                    "note": (
                        item.note if include_candidate_private_content else None
                    ),
                }
                for item in self.career_repository.list_events(opportunity_id)
            ]
        if self.conversation_store is None:
            return {
                "state": "conversation_store_not_injected",
                "bindingPolicy": "explicit_opportunity_id_only",
                "conversations": [],
                "applicationEventsByOpportunity": events_by_opportunity,
            }
        list_conversations = getattr(
            self.conversation_store, "list_conversations", None
        )
        list_messages = getattr(
            self.conversation_store, "list_conversation_messages", None
        )
        if not callable(list_conversations) or not callable(list_messages):
            return {
                "state": "conversation_store_incompatible",
                "bindingPolicy": "explicit_opportunity_id_only",
                "conversations": [],
                "applicationEventsByOpportunity": events_by_opportunity,
            }
        try:
            raw_conversations = list_conversations(limit=1_000)
            conversations: list[dict[str, Any]] = []
            for raw in raw_conversations:
                if not isinstance(raw, dict):
                    continue
                opportunity_id = str(
                    _field(raw, "opportunity_id", "opportunityId")
                ).strip()
                if opportunity_id not in opportunity_ids:
                    continue
                conversation_id = str(
                    _field(raw, "conversation_id", "conversationId")
                ).strip()
                messages: list[dict[str, Any]] = []
                if include_candidate_private_content and conversation_id:
                    for message in list_messages(conversation_id, limit=200):
                        if not isinstance(message, dict):
                            continue
                        messages.append(
                            {
                                "messageFingerprint": _field(
                                    message,
                                    "message_fingerprint",
                                    "messageFingerprint",
                                ),
                                "direction": _field(message, "direction"),
                                "messageText": _field(
                                    message, "message_text", "messageText"
                                ),
                                "observedAt": _field(
                                    message, "observed_at", "observedAt"
                                ),
                                "platformSentAt": _field(
                                    message,
                                    "platform_sent_at",
                                    "platformSentAt",
                                ),
                            }
                        )
                conversations.append(
                    {
                        "conversationId": conversation_id,
                        "opportunityId": opportunity_id,
                        "platformId": _field(raw, "platform_id", "platformId"),
                        "recruiterName": _field(
                            raw, "recruiter_name", "recruiterName"
                        ),
                        "companyName": _field(
                            raw, "company_name", "companyName"
                        ),
                        "jobTitle": _field(raw, "job_title", "jobTitle"),
                        "status": _field(raw, "status"),
                        "unreadCount": _field(
                            raw, "unread_count", "unreadCount", default=0
                        ),
                        "messageCount": _field(
                            raw, "message_count", "messageCount", default=0
                        ),
                        "pendingReplyCount": _field(
                            raw,
                            "pending_reply_count",
                            "pendingReplyCount",
                            default=0,
                        ),
                        "lastMessageAt": _field(
                            raw, "last_message_at", "lastMessageAt"
                        ),
                        "messagesIncluded": bool(
                            include_candidate_private_content
                        ),
                        "messages": messages,
                    }
                )
        except Exception:
            return {
                "state": "conversation_store_unavailable",
                "bindingPolicy": "explicit_opportunity_id_only",
                "conversations": [],
                "applicationEventsByOpportunity": events_by_opportunity,
            }
        return {
            "state": "available",
            "bindingPolicy": "explicit_opportunity_id_only",
            "conversations": conversations,
            "applicationEventsByOpportunity": events_by_opportunity,
        }

    def _interview_projection(
        self,
        opportunity_ids: list[str],
        *,
        requirements: dict[str, Any],
    ) -> dict[str, Any]:
        repository = InterviewLabRepository(self.career_repository)
        by_opportunity: dict[str, dict[str, Any]] = {}
        for opportunity_id in opportunity_ids:
            opportunity = self.career_repository.get_opportunity(opportunity_id)
            sessions = repository.list_sessions(opportunity_id)
            by_opportunity[opportunity_id] = {
                "jobInterviewFormat": opportunity.interview_format if opportunity else "",
                "jobWrittenTest": opportunity.written_test if opportunity else "",
                "jobInterviewDifficulty": (
                    opportunity.interview_difficulty if opportunity else ""
                ),
                "jobInterviewTopics": opportunity.interview_topics if opportunity else "",
                "sessions": [
                    {
                        "sessionId": item.session_id,
                        "mode": item.mode,
                        "sessionPurpose": item.session_purpose,
                        "roundType": item.round_type,
                        "difficulty": item.difficulty,
                        "questionCount": item.question_count,
                        "status": item.status,
                        "currentOrdinal": item.current_ordinal,
                        "revision": item.revision,
                        "createdAt": item.created_at,
                        "updatedAt": item.updated_at,
                        "completedAt": item.completed_at,
                    }
                    for item in sessions
                ],
            }
        consumer_views = requirements.get("consumerViews")
        return {
            "state": "available" if opportunity_ids else "no_bound_opportunities",
            "byOpportunity": by_opportunity,
            "requirementInterviewView": (
                consumer_views.get("interview")
                if isinstance(consumer_views, dict)
                else None
            ),
            "requirementLearningView": (
                consumer_views.get("learning")
                if isinstance(consumer_views, dict)
                else None
            ),
            "calendarScheduleState": "not_implemented_in_t005",
            "externalCommitmentsEnabled": False,
        }

    @staticmethod
    def _company_summary(
        *,
        identity: dict[str, Any],
        research: dict[str, Any],
        opportunities: list[dict[str, Any]],
    ) -> dict[str, Any]:
        entity = identity.get("entity")
        dimensions = research.get("dimensions", [])
        conflicts = research.get("conflicts", [])
        risk = next(
            (
                item
                for item in dimensions
                if item.get("dimension") == "legal_regulatory_risk"
            ),
            {},
        )
        return {
            "legalName": entity.get("legalName", "") if isinstance(entity, dict) else "",
            "identityState": identity.get("state"),
            "readinessStatus": research.get("readinessStatus"),
            "completionPercent": research.get("completionPercent", 0.0),
            "researchBasicComplete": bool(
                research.get("summary", {}).get("researchBasicComplete", False)
                if isinstance(research.get("summary"), dict)
                else False
            ),
            "verifiedDimensionCount": sum(
                item.get("state") == "verified" for item in dimensions
            ),
            "researchTopicCount": len(research.get("topics", [])),
            "activeEvidenceCount": len(research.get("evidence", [])),
            "openConflictCount": sum(
                item.get("status") == "open" for item in conflicts
            ),
            "legalRegulatoryRiskState": risk.get("state", "unknown"),
            "opportunityCount": len(opportunities),
            "whyStillResearching": (
                research.get("summary", {}).get("whyStillResearching", [])
                if isinstance(research.get("summary"), dict)
                else []
            ),
        }
