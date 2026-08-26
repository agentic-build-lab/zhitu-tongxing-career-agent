from __future__ import annotations

from contextlib import contextmanager
from copy import copy
from functools import cmp_to_key
import re
import sys
from typing import Any, Iterable, Iterator, Protocol

from .assessment_freshness import assessment_freshness
from .career_analysis import infer_employment_type, infer_work_mode
from .career_models import (
    CareerScoringSettings,
    JobOpportunity,
    JobRequirement,
    OpportunityAssessment,
    assessment_input_fingerprint as build_assessment_input_fingerprint,
    candidate_preferences_fingerprint,
    effective_application_lane,
    effective_assessment_gate,
)
from .career_preference_signals import matched_industry_preferences
from .career_workflow import CORE_RESEARCH_CATEGORIES, CareerWorkflowService
from .employment_relationship import (
    RELATIONSHIP_TYPES,
    assess_employment_relationship,
    relationship_is_excluded,
)
from .opportunity_compensation import build_opportunity_compensation
from .recruiter_activity import recruiter_activity_signal


UNKNOWN_POLICIES = frozenset({"exclude", "include", "only"})
SORT_DIRECTIONS = frozenset({"asc", "desc"})
SORT_UNKNOWN_POSITIONS = frozenset({"first", "last"})

FILTER_FIELDS = frozenset(
    {
        "query",
        "includeArchived",
        "applicationStages",
        "researchStates",
        "workflowStages",
        "provinceCodes",
        "cityCodes",
        "districtCodes",
        "countyCodes",
        "nearbyRadiusKmMax",
        "commuteMinutesMax",
        "commuteStates",
        "monthlySalaryLowKMin",
        "monthlySalaryLowKMax",
        "salaryMonthsMin",
        "salaryMonthsMax",
        "fixedAnnualCashLowWanMin",
        "fixedAnnualCashLowWanMax",
        "estimatedTotalAnnualIncomeLowWanMin",
        "estimatedTotalAnnualIncomeLowWanMax",
        "industries",
        "companyStages",
        "employmentTypes",
        "hiringRelationshipTypes",
        "workModes",
        "workSchedules",
        "travelStates",
        "interviewFormats",
        "writtenTestStates",
        "scoreMinimums",
        "applicationLanes",
        "researchConfidenceStates",
        "riskStates",
        "educationLevels",
        "majors",
        "requiredExperienceYearsMin",
        "requiredExperienceYearsMax",
        "keySkillGaps",
        "hrActivityStates",
        "replyStates",
        "jdFreshnessStates",
        "platforms",
        "applicationChannels",
        "compensationComponentCodes",
        "compensationComponentStates",
        "unknownPolicy",
    }
)

SORT_FIELDS = frozenset(
    {
        "updatedAt",
        "totalScore",
        "fitScore",
        "salaryScore",
        "companyScore",
        "competitionScore",
        "longTermScore",
        "monthlySalaryLowK",
        "salaryMonths",
        "fixedAnnualCashLowWan",
        "estimatedTotalAnnualIncomeLowWan",
        "commuteMinutes",
        "nearbyRadiusKm",
        "researchConfidence",
        "hrActivityScore",
        "applicationStage",
        "researchState",
        "workflowStage",
    }
)

SCORE_FIELDS = frozenset(
    {"total", "fit", "salary", "company", "competition", "longTerm", "commute"}
)
COMPENSATION_COMPONENT_CODES = frozenset(
    {
        "deterministic_bonus",
        "signing_bonus",
        "performance_bonus_range",
        "cash_allowance",
        "equity",
        "non_cash_benefits",
    }
)
COMPENSATION_COMPONENT_STATES = frozenset(
    {"known", "missing", "unquantified", "unknown"}
)


class JobFilterPresetConflictError(ValueError):
    def __init__(self, message: str) -> None:
        self.expected_version: int | None = None
        self.current_version: int | None = None
        match = re.search(r"expected=(\d+),\s*current=(\d+)", message)
        if match is not None:
            self.expected_version = int(match.group(1))
            self.current_version = int(match.group(2))
        super().__init__("saved job filter preset changed; refresh and retry")


class CandidateJobFilterPresetRepository(Protocol):
    def save_candidate_job_filter_preset(
        self,
        preset_id: str,
        name: str,
        query: dict[str, Any],
        sort: list[dict[str, Any]],
        profile_id: str = "primary",
        expected_version: int | None = None,
    ) -> dict[str, Any]: ...

    def get_candidate_job_filter_preset(
        self,
        preset_id: str,
    ) -> dict[str, Any] | None: ...

    def list_candidate_job_filter_presets(
        self,
        profile_id: str = "primary",
    ) -> list[dict[str, Any]]: ...

    def delete_candidate_job_filter_preset(
        self,
        preset_id: str,
        expected_version: int | None = None,
    ) -> bool: ...


class _OpportunityQueryRepositoryCache:
    """Request-scoped cache for the read-heavy opportunity projection.

    Building one row intentionally reuses mature workflow, assessment,
    compensation, and research services.  Those services ask for several of
    the same immutable values, and CareerRepository normally opens a fresh
    SQLite connection for every read.  Caching only an explicit allowlist
    avoids cross-request staleness while keeping the shared domain services as
    the single source of truth.
    """

    _CACHEABLE_METHODS = frozenset(
        {
            "assessment_input_fingerprint",
            "candidate_facts_fingerprint",
            "confirmed_candidate_evidence_aggregates",
            "confirmed_candidate_evidence_fingerprint",
            "get_assessment",
            "get_opportunity",
            "list_application_drafts",
            "list_codex_artifacts",
            "list_events",
            "list_job_requirements",
            "list_opportunities",
            "list_research_evidence_context",
            "load_candidate_preferences",
            "load_profile",
            "load_scoring_settings",
        }
    )

    def __init__(self, repository: Any) -> None:
        self._repository = repository
        self._snapshot_repository: Any | None = None
        self._snapshot_connection: Any | None = None
        self._source_connection_context: Any | None = None
        self._cache: dict[tuple[Any, ...], Any] = {}

    def __enter__(self) -> _OpportunityQueryRepositoryCache:
        source_context = self._repository._connection()
        connection = source_context.__enter__()
        try:
            connection.execute("PRAGMA query_only = ON")
            connection.execute("BEGIN DEFERRED")
            snapshot_repository = copy(self._repository)
            snapshot_repository._connection = self._shared_connection
        except BaseException:
            source_context.__exit__(*sys.exc_info())
            raise
        self._source_connection_context = source_context
        self._snapshot_connection = connection
        self._snapshot_repository = snapshot_repository
        return self

    def __exit__(
        self,
        exception_type: type[BaseException] | None,
        exception: BaseException | None,
        traceback: object,
    ) -> None:
        source_context = self._source_connection_context
        connection = self._snapshot_connection
        try:
            if connection is not None and connection.in_transaction:
                connection.rollback()
        finally:
            self._snapshot_repository = None
            self._snapshot_connection = None
            self._source_connection_context = None
            self._cache.clear()
            if source_context is not None:
                source_context.__exit__(
                    exception_type,
                    exception,
                    traceback,
                )

    @contextmanager
    def _shared_connection(self) -> Iterator[Any]:
        if self._snapshot_connection is None:
            raise RuntimeError("opportunity query snapshot is not active")
        yield self._snapshot_connection

    def _cached_call(
        self,
        name: str,
        args: tuple[Any, ...],
        kwargs: dict[str, Any],
        factory: Any,
    ) -> Any:
        key = (name, args, tuple(sorted(kwargs.items())))
        try:
            hash(key)
        except TypeError:
            return factory()
        if key not in self._cache:
            self._cache[key] = factory()
        return self._cache[key]

    def assessment_input_fingerprint(self, opportunity_id: str) -> str:
        """Build the fingerprint from request-cached authoritative inputs."""

        normalized_id = opportunity_id.strip()

        def build() -> str:
            opportunity = self.get_opportunity(normalized_id)
            if opportunity is None:
                raise ValueError("opportunity does not exist")
            return build_assessment_input_fingerprint(
                candidate_facts_fingerprint=self.candidate_facts_fingerprint(
                    purpose="analysis"
                ),
                opportunity=opportunity,
                requirements=self.list_job_requirements(normalized_id),
                evidence=self.list_research_evidence_context(normalized_id),
                scoring_settings=self.load_scoring_settings(),
                candidate_preferences_fingerprint=(
                    candidate_preferences_fingerprint(
                        self.load_candidate_preferences()
                    )
                ),
            )

        return self._cached_call(
            "assessment_input_fingerprint",
            (normalized_id,),
            {},
            build,
        )

    def __getattr__(self, name: str) -> Any:
        target = self._snapshot_repository or self._repository
        value = getattr(target, name)
        if name not in self._CACHEABLE_METHODS or not callable(value):
            return value

        def cached(*args: Any, **kwargs: Any) -> Any:
            return self._cached_call(
                name,
                args,
                kwargs,
                lambda: value(*args, **kwargs),
            )

        return cached


def _bounded_text(value: Any, *, field: str, maximum: int = 500) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{field} must be a string")
    normalized = value.strip()
    if len(normalized) > maximum or any(character in normalized for character in "\r\n"):
        raise ValueError(f"{field} is too long or contains a line break")
    return normalized


def _string_list(value: Any, *, field: str) -> list[str]:
    if not isinstance(value, list) or len(value) > 100:
        raise ValueError(f"{field} must be a list with at most 100 values")
    result = []
    for item in value:
        normalized = _bounded_text(item, field=field, maximum=160)
        if normalized:
            result.append(normalized)
    return list(dict.fromkeys(result))


def _finite_number(value: Any, *, field: str, minimum: float = 0) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{field} must be a number")
    normalized = float(value)
    if normalized != normalized or normalized in {float("inf"), float("-inf")}:
        raise ValueError(f"{field} must be finite")
    if normalized < minimum:
        raise ValueError(f"{field} must be at least {minimum:g}")
    return normalized


def normalize_job_query(filters: dict[str, Any] | None) -> dict[str, Any]:
    if filters is None:
        return {"unknownPolicy": "exclude"}
    if not isinstance(filters, dict):
        raise ValueError("filters must be an object")
    unknown = sorted(set(filters) - FILTER_FIELDS)
    if unknown:
        raise ValueError("unsupported job filter fields: " + ", ".join(unknown))
    normalized: dict[str, Any] = {}
    list_fields = FILTER_FIELDS & {
        "applicationStages",
        "researchStates",
        "workflowStages",
        "provinceCodes",
        "cityCodes",
        "districtCodes",
        "countyCodes",
        "commuteStates",
        "industries",
        "companyStages",
        "employmentTypes",
        "hiringRelationshipTypes",
        "workModes",
        "workSchedules",
        "travelStates",
        "interviewFormats",
        "writtenTestStates",
        "applicationLanes",
        "researchConfidenceStates",
        "riskStates",
        "educationLevels",
        "majors",
        "keySkillGaps",
        "hrActivityStates",
        "replyStates",
        "jdFreshnessStates",
        "platforms",
        "applicationChannels",
        "compensationComponentCodes",
        "compensationComponentStates",
    }
    numeric_fields = FILTER_FIELDS & {
        "nearbyRadiusKmMax",
        "commuteMinutesMax",
        "monthlySalaryLowKMin",
        "monthlySalaryLowKMax",
        "salaryMonthsMin",
        "salaryMonthsMax",
        "fixedAnnualCashLowWanMin",
        "fixedAnnualCashLowWanMax",
        "estimatedTotalAnnualIncomeLowWanMin",
        "estimatedTotalAnnualIncomeLowWanMax",
        "requiredExperienceYearsMin",
        "requiredExperienceYearsMax",
    }
    for key, value in filters.items():
        if key in list_fields:
            normalized[key] = _string_list(value, field=key)
            if key == "compensationComponentCodes" and any(
                item not in COMPENSATION_COMPONENT_CODES
                for item in normalized[key]
            ):
                raise ValueError("unsupported compensation component code")
            if key == "compensationComponentStates" and any(
                item not in COMPENSATION_COMPONENT_STATES
                for item in normalized[key]
            ):
                raise ValueError("unsupported compensation component state")
            if key == "hiringRelationshipTypes" and any(
                item not in RELATIONSHIP_TYPES for item in normalized[key]
            ):
                raise ValueError("unsupported hiring relationship type")
        elif key in numeric_fields:
            normalized[key] = _finite_number(value, field=key)
        elif key == "query":
            normalized[key] = _bounded_text(value, field=key, maximum=2_000)
        elif key == "includeArchived":
            if not isinstance(value, bool):
                raise ValueError("includeArchived must be a boolean")
            normalized[key] = value
        elif key == "unknownPolicy":
            policy = _bounded_text(value, field=key, maximum=20)
            if policy not in UNKNOWN_POLICIES:
                raise ValueError("unknownPolicy must be exclude, include, or only")
            normalized[key] = policy
        elif key == "scoreMinimums":
            if not isinstance(value, dict):
                raise ValueError("scoreMinimums must be an object")
            unknown_scores = sorted(set(value) - SCORE_FIELDS)
            if unknown_scores:
                raise ValueError("unsupported score fields: " + ", ".join(unknown_scores))
            normalized[key] = {
                score: _finite_number(minimum, field=f"scoreMinimums.{score}")
                for score, minimum in value.items()
            }
    normalized.setdefault("unknownPolicy", "exclude")
    return normalized


def normalize_job_sort(sort: list[dict[str, Any]] | None) -> list[dict[str, str]]:
    if sort is None or sort == []:
        return [
            {"field": "totalScore", "direction": "desc", "unknowns": "last"},
            {"field": "updatedAt", "direction": "desc", "unknowns": "last"},
        ]
    if not isinstance(sort, list) or len(sort) > 5:
        raise ValueError("sort must contain at most five fields")
    normalized: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in sort:
        if not isinstance(item, dict) or set(item) - {"field", "direction", "unknowns"}:
            raise ValueError("each sort item accepts only field, direction, and unknowns")
        field = _bounded_text(item.get("field", ""), field="sort.field", maximum=80)
        direction = _bounded_text(
            item.get("direction", "asc"), field="sort.direction", maximum=8
        )
        unknowns = _bounded_text(
            item.get("unknowns", "last"), field="sort.unknowns", maximum=8
        )
        if field not in SORT_FIELDS:
            raise ValueError(f"unsupported job sort field: {field}")
        if direction not in SORT_DIRECTIONS or unknowns not in SORT_UNKNOWN_POSITIONS:
            raise ValueError("sort direction/unknowns is invalid")
        if field not in seen:
            seen.add(field)
            normalized.append(
                {"field": field, "direction": direction, "unknowns": unknowns}
            )
    return normalized


class CandidateJobFilterPresetService:
    def __init__(self, repository: CandidateJobFilterPresetRepository) -> None:
        self.repository = repository

    def save(
        self,
        *,
        preset_id: str,
        name: str,
        filters: dict[str, Any] | None,
        sort: list[dict[str, Any]] | None,
        profile_id: str = "primary",
        expected_version: int | None = None,
    ) -> dict[str, Any]:
        try:
            return self.repository.save_candidate_job_filter_preset(
                _bounded_text(preset_id, field="presetId", maximum=128),
                _bounded_text(name, field="name", maximum=120),
                normalize_job_query(filters),
                normalize_job_sort(sort),
                profile_id=_bounded_text(profile_id, field="profileId", maximum=128)
                or "primary",
                expected_version=expected_version,
            )
        except ValueError as exc:
            if "expected=" in str(exc) and "current=" in str(exc):
                raise JobFilterPresetConflictError(str(exc)) from exc
            raise

    def get(self, preset_id: str) -> dict[str, Any] | None:
        return self.repository.get_candidate_job_filter_preset(
            _bounded_text(preset_id, field="presetId", maximum=128)
        )

    def list(self, profile_id: str = "primary") -> list[dict[str, Any]]:
        return self.repository.list_candidate_job_filter_presets(
            _bounded_text(profile_id, field="profileId", maximum=128) or "primary"
        )

    def delete(self, preset_id: str, *, expected_version: int | None = None) -> bool:
        try:
            return self.repository.delete_candidate_job_filter_preset(
                _bounded_text(preset_id, field="presetId", maximum=128),
                expected_version=expected_version,
            )
        except ValueError as exc:
            if "expected=" in str(exc) and "current=" in str(exc):
                raise JobFilterPresetConflictError(str(exc)) from exc
            raise


def _public_payload(value: Any) -> dict[str, Any] | None:
    if value is None:
        return None
    serializer = getattr(value, "to_public_dict", None)
    if callable(serializer):
        payload = serializer()
    elif isinstance(value, dict):
        payload = value
    else:
        return None
    return payload if isinstance(payload, dict) else None


def _optional_repository_value(
    repository: Any,
    names: Iterable[str],
    *args: Any,
) -> Any:
    for name in names:
        method = getattr(repository, name, None)
        if callable(method):
            try:
                return method(*args)
            except (LookupError, ValueError):
                return None
    return None


def build_location_context(repository: Any, opportunity_id: str) -> dict[str, Any]:
    # Location state belongs to its privacy-aware repository, not the general
    # career repository.  This adapter also works with ReadOnlyCareerRepository
    # because every call below is a read.
    from .candidate_location_repository import CandidateLocationRepository

    location_repository = (
        repository
        if isinstance(repository, CandidateLocationRepository)
        else CandidateLocationRepository(repository)
    )
    location = _public_payload(
        location_repository.get_opportunity_location(opportunity_id)
    )
    commute = _public_payload(
        location_repository.get_commute_assessment("primary", opportunity_id)
    )
    return {
        "opportunityLocation": location,
        "commute": commute
        or {
            "state": "unknown",
            "oneWayMinutesRange": None,
            "straightLineKm": None,
            "confidence": "unknown",
            "reasonCodes": ["commute_not_assessed"],
        },
    }


def _division_code(location: dict[str, Any] | None, level: str) -> str | None:
    if not location:
        return None
    division = location.get(level)
    if not isinstance(division, dict):
        return None
    value = str(division.get("code", "")).strip()
    return value or None


def _commute_minutes(commute: dict[str, Any]) -> float | None:
    if commute.get("state") != "route":
        return None
    value = commute.get("oneWayMinutesRange")
    if not isinstance(value, dict):
        return None
    maximum = value.get("max")
    return float(maximum) if isinstance(maximum, (int, float)) else None


def _experience_range(requirements: list[JobRequirement]) -> tuple[float | None, float | None]:
    values: list[tuple[float, float]] = []
    pattern = re.compile(r"(\d+(?:\.\d+)?)\s*(?:[-~—–至到]\s*(\d+(?:\.\d+)?))?\s*年")
    for requirement in requirements:
        if requirement.category != "experience":
            continue
        match = pattern.search(requirement.requirement_text)
        if match is None:
            continue
        low = float(match.group(1))
        high = float(match.group(2) or match.group(1))
        if 0 <= low <= high <= 80:
            values.append((low, high))
    if not values:
        return None, None
    return min(item[0] for item in values), max(item[1] for item in values)


def _work_mode(opportunity: JobOpportunity) -> str | None:
    return infer_work_mode(opportunity) or None


def _application_channel(opportunity: JobOpportunity) -> str | None:
    provenance = opportunity.field_provenance.get("application_channel", {})
    if isinstance(provenance, dict):
        value = str(
            provenance.get("value", provenance.get("channel", ""))
        ).strip()
        if value:
            return value
    # The import adapter's source is a valid, attributable fallback channel;
    # absence remains unknown instead of being promoted to a default platform.
    return opportunity.source.strip() or None


def _compensation_component_states(
    compensation: dict[str, Any],
) -> dict[str, str]:
    supported = (
        "deterministic_bonus",
        "signing_bonus",
        "performance_bonus_range",
        "cash_allowance",
        "equity",
        "non_cash_benefits",
    )
    states = {code: "missing" for code in supported}
    for item in compensation.get("components", []):
        code = str(item.get("code", ""))
        if code not in states:
            continue
        cash_range = item.get("annualCashRangeWan")
        if item.get("includedInEstimatedTotal") and isinstance(cash_range, dict):
            states[code] = "known"
        elif item.get("state") in {"disclosed_unquantified", "disclosed_unvalued"}:
            states[code] = "unquantified"
        elif item.get("state") == "variable_sourced_range":
            states[code] = "known"
        else:
            states[code] = str(item.get("state", "unknown")) or "unknown"
    return states


def _travel_state(requirements: list[JobRequirement], evidence: list[Any]) -> str | None:
    text = " ".join(
        [
            requirement.requirement_text
            for requirement in requirements
            if requirement.category == "work_condition"
        ]
        + [
            str(getattr(item, "summary", ""))
            for item in evidence
            if getattr(item, "category", "") == "travel_requirements"
        ]
    ).casefold()
    if not text:
        return None
    if any(term in text for term in ("无需出差", "不出差", "no travel")):
        return "none"
    if any(term in text for term in ("频繁出差", "高频出差", "frequent travel")):
        return "frequent"
    if any(term in text for term in ("出差", "travel")):
        return "required"
    return "unknown"


def _written_test_state(value: str) -> str | None:
    normalized = value.casefold().strip()
    if not normalized:
        return None
    if any(term in normalized for term in ("无", "没有", "none", "no")):
        return "none"
    return "required"


def _research_context(evidence: list[Any]) -> dict[str, Any]:
    verified = {
        str(getattr(item, "category", ""))
        for item in evidence
        if getattr(item, "claim_type", "") == "verified_fact"
        and int(getattr(item, "confidence", 0)) >= 60
    }
    if not evidence:
        state = "missing"
    elif CORE_RESEARCH_CATEGORIES <= verified:
        state = "decision_ready"
    else:
        state = "partial"
    confidence = (
        round(sum(int(getattr(item, "confidence", 0)) for item in evidence) / len(evidence), 2)
        if evidence
        else None
    )
    if confidence is None:
        confidence_state = "unknown"
    elif confidence >= 80:
        confidence_state = "high"
    elif confidence >= 60:
        confidence_state = "medium"
    else:
        confidence_state = "low"
    verified_negative = any(
        getattr(item, "category", "") in {"risk", "employee_review"}
        and getattr(item, "stance", "") == "negative"
        and getattr(item, "claim_type", "") == "verified_fact"
        and int(getattr(item, "confidence", 0)) >= 70
        for item in evidence
    )
    reported_negative = any(
        getattr(item, "category", "") in {"risk", "employee_review"}
        and getattr(item, "stance", "") == "negative"
        and getattr(item, "claim_type", "") != "verified_fact"
        and int(getattr(item, "confidence", 0)) >= 70
        for item in evidence
    )
    risk_state = (
        "verified_negative"
        if verified_negative
        else "reported_negative"
        if reported_negative
        else "no_verified_negative"
        if "risk" in verified
        else "unknown"
    )
    return {
        "state": state,
        "confidence": confidence,
        "confidenceState": confidence_state,
        "riskState": risk_state,
        "verifiedCategories": sorted(verified),
        "missingCoreCategories": sorted(CORE_RESEARCH_CATEGORIES - verified),
    }


def build_application_strategy(
    assessment: OpportunityAssessment | None,
    settings: CareerScoringSettings,
) -> dict[str, Any]:
    thresholds = {
        "fit": settings.fit_minimum_score,
        "salary": settings.salary_minimum_score,
        "company": settings.company_minimum_score,
        "competition": settings.competition_minimum_score,
        "longTerm": settings.long_term_minimum_score,
    }
    if assessment is None:
        return {
            "lane": "hold",
            "sourceLane": "hold",
            "gateState": "unknown",
            "thresholds": thresholds,
            "criticalFloor": settings.critical_component_score,
            "gatePenalty": None,
            "reasons": ["assessment_missing"],
            "evidenceCompensationActions": [],
            "unknowns": ["assessment"],
            "scores": {key: None for key in thresholds},
            "stretch": {"allowed": False, "reason": "assessment_missing"},
            "hardConstraintsOverridden": False,
        }
    gate_state, gate_reasons = effective_assessment_gate(assessment, settings)
    source_lane, lane_reasons = effective_application_lane(assessment, settings)
    if gate_state == "excluded":
        lane = "excluded"
    elif gate_state == "needs_research":
        lane = "hold"
    elif gate_state == "review" and source_lane != "stretch":
        lane = "hold"
    else:
        lane = source_lane
    stretch_allowed = lane == "stretch" and gate_state == "review"
    scorecard_unknowns = [
        component
        for component, item in assessment.scorecard.items()
        if isinstance(item, dict) and item.get("status") == "unknown"
    ]
    return {
        "lane": lane,
        "sourceLane": source_lane,
        "gateState": gate_state,
        "thresholds": thresholds,
        "criticalFloor": settings.critical_component_score,
        "gatePenalty": assessment.gate_penalty,
        "reasons": list(dict.fromkeys([*lane_reasons, *gate_reasons])),
        "evidenceCompensationActions": list(assessment.evidence_compensation_actions),
        "unknowns": scorecard_unknowns,
        "scores": {
            "fit": assessment.fit_score,
            "salary": assessment.salary_score,
            "company": assessment.company_score,
            "competition": assessment.competition_score,
            "longTerm": assessment.long_term_score,
        },
        "stretch": {
            "allowed": stretch_allowed,
            "policy": "experience_shortfall_1_to_3_years_only",
            "reason": (
                "experience_gap_visible_and_requires_job_by_job_user_review"
                if stretch_allowed
                else "not_an_eligible_experience_only_stretch"
            ),
        },
        "hardConstraintsOverridden": False,
    }


def build_next_action(
    workflow: dict[str, Any],
    missing: list[dict[str, Any]],
) -> dict[str, Any]:
    work_type = str(workflow.get("nextWorkType", "")).strip()
    blockers = [str(item) for item in workflow.get("blockers", [])]
    missing_codes = [str(item.get("code", "")) for item in missing if item.get("code")]
    if work_type:
        return {
            "code": work_type,
            "label": work_type.replace("_", " "),
            "executable": True,
            "executionKind": "audited_local_work_item",
            "reason": blockers[0] if blockers else "workflow_selected_next_local_work",
            "missingData": missing_codes,
            "generatedBecause": "workflow_next_work_type",
            "externalSideEffect": False,
        }
    return {
        "code": "human_review_required" if workflow.get("humanGate") else "no_action",
        "label": "human review required" if workflow.get("humanGate") else "no generated action",
        "executable": False,
        "executionKind": "none",
        "reason": blockers[0] if blockers else "workflow_has_no_executable_local_step",
        "missingData": missing_codes,
        "generatedBecause": (
            "workflow_human_gate" if workflow.get("humanGate") else "workflow_terminal_or_waiting"
        ),
        "externalSideEffect": False,
    }


def _score_payload(assessment: OpportunityAssessment | None) -> dict[str, Any]:
    if assessment is None:
        return {
            "total": None,
            "fit": None,
            "salary": None,
            "company": None,
            "competition": None,
            "longTerm": None,
            "commute": None,
        }
    return {
        "total": assessment.total_score,
        "fit": assessment.fit_score,
        "salary": assessment.salary_score,
        "company": assessment.company_score,
        "competition": assessment.competition_score,
        "longTerm": assessment.long_term_score,
        "commute": None,
    }


def _build_row(repository: Any, opportunity: JobOpportunity) -> dict[str, Any]:
    saved_assessment = repository.get_assessment(opportunity.opportunity_id)
    score_freshness = assessment_freshness(
        repository,
        opportunity.opportunity_id,
    )
    assessment = (
        saved_assessment if saved_assessment is not None and score_freshness["current"] else None
    )
    requirements = repository.list_job_requirements(opportunity.opportunity_id)
    evidence = repository.list_research_evidence_context(opportunity.opportunity_id)
    workflow = CareerWorkflowService(repository).plan(opportunity.opportunity_id)
    settings = repository.load_scoring_settings()
    compensation = build_opportunity_compensation(opportunity, requirements)
    component_states = _compensation_component_states(compensation)
    location = build_location_context(repository, opportunity.opportunity_id)
    commute = location["commute"]
    research = _research_context(evidence)
    strategy = build_application_strategy(assessment, settings)
    activity = recruiter_activity_signal(opportunity).to_dict()
    activity["recruiterName"] = opportunity.recruiter_name
    experience_low, experience_high = _experience_range(requirements)
    scores = _score_payload(assessment)
    missing = []
    if not opportunity.salary_text.strip():
        missing.append({"code": "salary", "reason": "salary_not_disclosed"})
    if assessment is None:
        missing.append({"code": "assessment", "reason": "assessment_missing"})
    missing.extend(
        {"code": f"research_{code}", "reason": "verified_research_missing"}
        for code in research["missingCoreCategories"]
    )
    fixed_cash = compensation["fixedAnnualCash"]
    total_income = compensation["estimatedTotalAnnualIncome"]
    monthly = compensation["monthlySalary"]
    months = compensation["salaryMonths"]
    annual_floor = fixed_cash.get("lowWan")
    salary_floor = monthly.get("lowK")
    profile = repository.load_profile()
    if salary_floor is None or not profile.salary_min_k:
        salary_floor_state = "unknown" if salary_floor is None else "not_configured"
        salary_floor_meets = None
    else:
        salary_floor_meets = float(salary_floor) >= profile.salary_min_k
        salary_floor_state = "meets" if salary_floor_meets else "below_floor"
    work_mode = _work_mode(opportunity)
    city_text = opportunity.city.strip()
    if work_mode == "remote":
        city_state = "remote_unrestricted"
    elif not profile.preferred_cities or not city_text:
        city_state = "unknown" if not city_text else "not_configured"
    else:
        folded_city = city_text.casefold().replace("市", "")
        city_state = (
            "preferred"
            if any(
                candidate.casefold().replace("市", "") in folded_city
                or folded_city in candidate.casefold().replace("市", "")
                for candidate in profile.preferred_cities
            )
            else "outside_preference"
        )
    employment_type = infer_employment_type(opportunity)
    hiring_relationship = assess_employment_relationship(opportunity)
    hiring_relationship_excluded = relationship_is_excluded(
        hiring_relationship,
        profile.excluded_industries,
    )
    hiring_relationship_state = (
        "excluded"
        if hiring_relationship_excluded
        else "confirmed"
        if hiring_relationship.relationship_type == "direct_hire"
        else "review"
        if hiring_relationship.requires_manual_review
        else "unknown"
    )
    employment_state = (
        "unknown"
        if not employment_type
        else "not_configured"
        if not profile.preferred_employment_types
        else "preferred"
        if employment_type in profile.preferred_employment_types
        else "hard_mismatch"
    )
    industry_matches = matched_industry_preferences(
        profile.preferred_industries,
        opportunity.industry_outlook,
        opportunity.company_notes,
        opportunity.jd_text,
    )
    hard_mismatch = (
        salary_floor_meets is False
        or employment_state == "hard_mismatch"
        or hiring_relationship_state == "excluded"
    )
    preference_state = (
        "mismatch"
        if hard_mismatch
        else "partial"
        if city_state == "outside_preference" or hiring_relationship_state == "review"
        else "unknown"
        if salary_floor_state == "unknown"
        else "meets"
    )
    return {
        "opportunityId": opportunity.opportunity_id,
        "companyName": opportunity.company_name,
        "jobTitle": opportunity.job_title,
        "city": opportunity.city,
        "salaryText": opportunity.salary_text,
        "source": opportunity.source,
        "applicationChannel": _application_channel(opportunity),
        "sourceUrl": opportunity.source_url,
        "updatedAt": opportunity.updated_at,
        "applicationStage": opportunity.status.value,
        "researchState": research["state"],
        "workflowStage": str(workflow.get("stage", "")),
        "jdFreshnessState": (
            "stale" if opportunity.data_quality_state == "stale" else opportunity.data_quality_state
        ),
        "dataQualityState": opportunity.data_quality_state,
        "employmentType": employment_type,
        "hiringRelationship": hiring_relationship.to_dict(),
        "industry": opportunity.industry_outlook or None,
        "companyStage": opportunity.company_stage or None,
        "workMode": work_mode,
        "workSchedule": opportunity.work_schedule or None,
        "travelState": _travel_state(requirements, evidence),
        "interviewFormat": opportunity.interview_format or None,
        "writtenTestState": _written_test_state(opportunity.written_test),
        "location": location,
        "compensation": compensation,
        "compensationComponentStates": component_states,
        "scores": scores,
        "scoreState": score_freshness["state"],
        "research": research,
        "requirements": {
            "educationLevels": [
                item.canonical_name for item in requirements if item.category == "education"
            ],
            "majors": [
                item.canonical_name
                for item in requirements
                if item.category in {"education", "other"}
                and "专业" in item.requirement_text
            ],
            "experienceYearsMin": experience_low,
            "experienceYearsMax": experience_high,
            "keySkillGaps": (
                list(dict.fromkeys([*assessment.blocking_gaps, *assessment.quick_learn_gaps]))
                if assessment
                else []
            ),
        },
        "hrActivity": activity,
        "preferenceJudgment": {
            "state": preference_state,
            "salaryFloor": {
                "state": salary_floor_state,
                "listedLowerK": salary_floor,
                "candidateMinimumK": profile.salary_min_k or None,
                "meets": salary_floor_meets,
            },
            "cityState": city_state,
            "employmentTypeState": employment_state,
            "hiringRelationshipState": hiring_relationship_state,
            "matchedIndustries": list(industry_matches),
            "viewBasis": {
                "endpoint": f"/api/v1/jobs/{opportunity.opportunity_id}/decision-workspace",
                "sections": ["candidatePreferences", "compensationAndConditions", "commute"],
            },
        },
        "applicationStrategy": {
            **strategy,
            "viewBasis": {
                "endpoint": f"/api/v1/jobs/{opportunity.opportunity_id}/decision-workspace",
                "sections": ["applicationStrategy", "candidateFit", "requirements", "research"],
            },
        },
        "nextAction": build_next_action(workflow, missing),
        "unknowns": missing,
        "_sort": {
            "updatedAt": opportunity.updated_at or None,
            "totalScore": scores["total"],
            "fitScore": scores["fit"],
            "salaryScore": scores["salary"],
            "companyScore": scores["company"],
            "competitionScore": scores["competition"],
            "longTermScore": scores["longTerm"],
            "monthlySalaryLowK": salary_floor,
            "salaryMonths": months.get("low"),
            "fixedAnnualCashLowWan": annual_floor,
            "estimatedTotalAnnualIncomeLowWan": total_income.get("lowWan"),
            "commuteMinutes": _commute_minutes(commute),
            "nearbyRadiusKm": commute.get("straightLineKm"),
            "researchConfidence": research["confidence"],
            "hrActivityScore": activity.get("score"),
            "applicationStage": opportunity.status.value,
            "researchState": research["state"],
            "workflowStage": str(workflow.get("stage", "")),
        },
    }


def _contains_any(actual: Any, expected: list[str]) -> tuple[bool, bool]:
    if actual is None or actual == "" or actual == "unknown" or actual == []:
        return False, False
    if isinstance(actual, list):
        folded = {str(item).casefold() for item in actual}
        return True, bool(folded & {item.casefold() for item in expected})
    value = str(actual).casefold()
    return True, any(item.casefold() in value or value in item.casefold() for item in expected)


def _numeric_compare(actual: Any, expected: float, operator: str) -> tuple[bool, bool]:
    if actual is None or isinstance(actual, bool) or not isinstance(actual, (int, float)):
        return False, False
    return True, float(actual) >= expected if operator == "min" else float(actual) <= expected


def _matches(row: dict[str, Any], filters: dict[str, Any]) -> bool:
    if (
        not filters.get("includeArchived", False)
        and row["applicationStage"] == "archived"
    ):
        return False
    query = str(filters.get("query", "")).casefold()
    if query and query not in " ".join(
        (row["companyName"], row["jobTitle"], row["city"], row["salaryText"])
    ).casefold():
        return False

    predicates: list[tuple[bool, bool]] = []
    direct_lists = {
        "applicationStages": row["applicationStage"],
        "researchStates": row["researchState"],
        "workflowStages": row["workflowStage"],
        "commuteStates": row["location"]["commute"].get("state"),
        "industries": row["industry"],
        "companyStages": row["companyStage"],
        "employmentTypes": row["employmentType"],
        "hiringRelationshipTypes": row["hiringRelationship"].get("type"),
        "workModes": row["workMode"],
        "workSchedules": row["workSchedule"],
        "travelStates": row["travelState"],
        "interviewFormats": row["interviewFormat"],
        "writtenTestStates": row["writtenTestState"],
        "applicationLanes": row["applicationStrategy"]["lane"],
        "researchConfidenceStates": row["research"]["confidenceState"],
        "riskStates": row["research"]["riskState"],
        "educationLevels": row["requirements"]["educationLevels"],
        "majors": row["requirements"]["majors"],
        "keySkillGaps": row["requirements"]["keySkillGaps"],
        "hrActivityStates": row["hrActivity"].get("bucket"),
        "replyStates": row["hrActivity"].get("replyState"),
        "jdFreshnessStates": row["jdFreshnessState"],
        "platforms": row["source"],
        "applicationChannels": row["applicationChannel"],
    }
    for field, actual in direct_lists.items():
        expected = filters.get(field)
        if expected:
            predicates.append(_contains_any(actual, expected))

    opportunity_location = row["location"].get("opportunityLocation")
    for field, level in (
        ("provinceCodes", "province"),
        ("cityCodes", "city"),
        ("districtCodes", "district"),
        ("countyCodes", "county"),
    ):
        expected = filters.get(field)
        if expected:
            predicates.append(_contains_any(_division_code(opportunity_location, level), expected))

    component_codes = filters.get("compensationComponentCodes", [])
    component_states = filters.get("compensationComponentStates", [])
    if component_codes:
        selected_states = [
            row["compensationComponentStates"].get(code, "missing")
            for code in component_codes
        ]
        if component_states:
            predicates.append(
                (
                    True,
                    any(state in component_states for state in selected_states),
                )
            )
        else:
            # A requested component that is not disclosed is unknown.  The
            # global unknown policy decides whether that row remains visible.
            predicates.append(
                (
                    any(state != "missing" for state in selected_states),
                    any(state != "missing" for state in selected_states),
                )
            )
    elif component_states:
        predicates.append(
            (
                True,
                any(
                    state in component_states
                    for state in row["compensationComponentStates"].values()
                ),
            )
        )

    compensation = row["compensation"]
    numeric_fields = {
        "nearbyRadiusKmMax": (row["location"]["commute"].get("straightLineKm"), "max"),
        "commuteMinutesMax": (_commute_minutes(row["location"]["commute"]), "max"),
        "monthlySalaryLowKMin": (compensation["monthlySalary"].get("lowK"), "min"),
        "monthlySalaryLowKMax": (compensation["monthlySalary"].get("lowK"), "max"),
        "salaryMonthsMin": (compensation["salaryMonths"].get("low"), "min"),
        "salaryMonthsMax": (compensation["salaryMonths"].get("high"), "max"),
        "fixedAnnualCashLowWanMin": (compensation["fixedAnnualCash"].get("lowWan"), "min"),
        "fixedAnnualCashLowWanMax": (compensation["fixedAnnualCash"].get("lowWan"), "max"),
        "estimatedTotalAnnualIncomeLowWanMin": (
            compensation["estimatedTotalAnnualIncome"].get("lowWan"),
            "min",
        ),
        "estimatedTotalAnnualIncomeLowWanMax": (
            compensation["estimatedTotalAnnualIncome"].get("lowWan"),
            "max",
        ),
        "requiredExperienceYearsMin": (row["requirements"]["experienceYearsMin"], "min"),
        "requiredExperienceYearsMax": (row["requirements"]["experienceYearsMax"], "max"),
    }
    for field, (actual, operator) in numeric_fields.items():
        if field in filters:
            predicates.append(_numeric_compare(actual, filters[field], operator))
    for score, minimum in filters.get("scoreMinimums", {}).items():
        predicates.append(_numeric_compare(row["scores"].get(score), minimum, "min"))

    if any(known and not passed for known, passed in predicates):
        return False
    has_unknown = any(not known for known, _passed in predicates)
    policy = filters.get("unknownPolicy", "exclude")
    if policy == "exclude" and has_unknown:
        return False
    if policy == "only" and not has_unknown:
        return False
    return True


def _compare_values(left: Any, right: Any) -> int:
    if isinstance(left, str) and isinstance(right, str):
        left, right = left.casefold(), right.casefold()
    try:
        return -1 if left < right else 1 if left > right else 0
    except TypeError:
        left_text, right_text = str(left), str(right)
        return -1 if left_text < right_text else 1 if left_text > right_text else 0


def _sort_rows(rows: list[dict[str, Any]], sort: list[dict[str, str]]) -> None:
    def compare(left: dict[str, Any], right: dict[str, Any]) -> int:
        for item in sort:
            field = item["field"]
            left_value = left["_sort"].get(field)
            right_value = right["_sort"].get(field)
            left_unknown = left_value is None
            right_unknown = right_value is None
            if left_unknown != right_unknown:
                return (
                    -1
                    if (left_unknown and item["unknowns"] == "first")
                    or (right_unknown and item["unknowns"] == "last")
                    else 1
                )
            if left_unknown:
                continue
            result = _compare_values(left_value, right_value)
            if result:
                return -result if item["direction"] == "desc" else result
        return _compare_values(left["opportunityId"], right["opportunityId"])

    rows.sort(key=cmp_to_key(compare))


class OpportunityQueryService:
    """One server-side query/filter/sort contract for every local client."""

    def __init__(self, repository: Any) -> None:
        self.repository = repository

    def query(
        self,
        *,
        filters: dict[str, Any] | None = None,
        sort: list[dict[str, Any]] | None = None,
        limit: int = 50,
    ) -> dict[str, Any]:
        normalized_filters = normalize_job_query(filters)
        normalized_sort = normalize_job_sort(sort)
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 200:
            raise ValueError("limit must be an integer from 1 to 200")
        with _OpportunityQueryRepositoryCache(self.repository) as request_repository:
            rows = [
                _build_row(request_repository, opportunity)
                for opportunity in request_repository.list_opportunities()
            ]
        filtered = [row for row in rows if _matches(row, normalized_filters)]
        _sort_rows(filtered, normalized_sort)
        result = filtered[:limit]
        for row in result:
            row.pop("_sort", None)
        return {
            "contractVersion": "1.0",
            "items": result,
            "count": len(result),
            "matchedCount": len(filtered),
            "totalCount": len(rows),
            "filters": normalized_filters,
            "sort": normalized_sort,
            "unknownSemantics": {
                "unknownIsZero": False,
                "unknownIsPass": False,
                "policy": normalized_filters["unknownPolicy"],
            },
            "capabilities": {
                "filterFields": sorted(FILTER_FIELDS),
                "sortFields": sorted(SORT_FIELDS),
                "savedPresets": all(
                    callable(getattr(self.repository, method, None))
                    for method in (
                        "save_candidate_job_filter_preset",
                        "get_candidate_job_filter_preset",
                        "list_candidate_job_filter_presets",
                        "delete_candidate_job_filter_preset",
                    )
                ),
            },
            "safety": {
                "readOnly": True,
                "externalWritesEnabled": False,
            },
        }
