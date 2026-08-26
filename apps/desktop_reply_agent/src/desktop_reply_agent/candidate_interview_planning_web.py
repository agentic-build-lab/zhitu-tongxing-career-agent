from __future__ import annotations

from dataclasses import asdict
import re
from typing import Any, Mapping, Sequence
from uuid import uuid4

from .candidate_interview_schedule_models import (
    PREPARATION_TASK_TYPES,
    CandidateInterviewEvent,
    CandidateMasteryEvidence,
    CandidatePreparationBudget,
    CandidatePreparationWindow,
    CandidateScheduleConflictError,
    CandidateScheduleStateError,
    PreparationTaskRequest,
    semantic_fingerprint,
    utc_now_iso,
)
from .candidate_interview_schedule_repository import (
    CandidateInterviewScheduleRepository,
)
from .candidate_interview_scheduling_service import (
    CandidateInterviewSchedulingService,
)
from .career_store import CareerRepository
from .interview_lab import InterviewLabService


CANDIDATE_INTERVIEW_PLANNING_WEB_CONTRACT = (
    "candidate_interview_planning_web_v1"
)
CONFIRM_LOCAL_INTERVIEW_EVENT = (
    "confirm_local_interview_event_without_hr_message"
)
CONFIRM_PREPARATION_BUDGET = "confirm_save_candidate_preparation_budget"
CONFIRM_USER_MASTERY_EVIDENCE = (
    "confirm_complete_learning_task_with_user_evidence"
)
CONFIRM_ASSESSMENT_MASTERY_EVIDENCE = (
    "confirm_complete_learning_task_from_interview_assessment"
)

_IDENTIFIER_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,159}$")
_SHA256_PATTERN = re.compile(r"^[0-9a-f]{64}$")


class CandidateInterviewPlanningUnavailableError(RuntimeError):
    """Raised when v20 or a configured interview reasoner is unavailable."""


class CandidateInterviewPlanningAuthorizationError(PermissionError):
    """Raised when a record is outside the primary candidate scope."""


def _strict(
    payload: Mapping[str, Any],
    *,
    allowed: set[str],
    required: set[str],
    label: str,
) -> None:
    if not isinstance(payload, Mapping):
        raise ValueError(f"{label} must be a JSON object")
    unknown = set(payload) - allowed
    missing = required - set(payload)
    if unknown:
        raise ValueError(f"{label} contains unknown fields: " + ", ".join(sorted(unknown)))
    if missing:
        raise ValueError(f"{label} is missing fields: " + ", ".join(sorted(missing)))


def _identifier(value: object, label: str) -> str:
    if not isinstance(value, str) or not _IDENTIFIER_PATTERN.fullmatch(value.strip()):
        raise ValueError(f"{label} must be a safe identifier")
    return value.strip()


def _text(
    value: object,
    label: str,
    maximum: int,
    *,
    allow_empty: bool = False,
) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{label} must be a string")
    normalized = value.strip()
    if (not allow_empty and not normalized) or len(normalized) > maximum:
        raise ValueError(f"{label} has an invalid length")
    if "\x00" in normalized or "\r" in normalized:
        raise ValueError(f"{label} contains forbidden control characters")
    return normalized


def _integer(
    value: object,
    label: str,
    *,
    minimum: int,
    maximum: int,
) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{label} must be an integer")
    if not minimum <= value <= maximum:
        raise ValueError(f"{label} must be between {minimum} and {maximum}")
    return value


def _string_list(
    value: object,
    label: str,
    *,
    maximum_items: int,
    item_maximum: int,
    identifiers: bool = False,
) -> list[str]:
    if not isinstance(value, list) or len(value) > maximum_items:
        raise ValueError(f"{label} must be a bounded list")
    result: list[str] = []
    for item in value:
        normalized = (
            _identifier(item, label)
            if identifiers
            else _text(item, label, item_maximum)
        )
        if normalized not in result:
            result.append(normalized)
    return result


def _camel_key(value: str) -> str:
    parts = value.split("_")
    return parts[0] + "".join(part[:1].upper() + part[1:] for part in parts[1:])


def _camelize(value: object) -> object:
    if isinstance(value, dict):
        return {_camel_key(str(key)): _camelize(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_camelize(item) for item in value]
    return value


class CandidateInterviewPlanningWebFacade:
    """Strict DTO and ownership facade for T-012 Candidate Web routes."""

    def __init__(
        self,
        career_repository: CareerRepository,
        *,
        interview_lab: InterviewLabService | None = None,
        reasoner_selection: Mapping[str, str] | None = None,
    ) -> None:
        self.career_repository = career_repository
        self.repository = CandidateInterviewScheduleRepository(
            career_repository.path
        )
        self.scheduler = CandidateInterviewSchedulingService()
        self.interview_lab = interview_lab or InterviewLabService(
            career_repository
        )
        selection = dict(reasoner_selection or {})
        self.reasoner_selection = {
            "provider": str(selection.get("provider", "")).strip().casefold(),
            "model": str(selection.get("model", "")).strip(),
        }

    @property
    def profile_id(self) -> str:
        profile_id = self.career_repository.load_profile().profile_id.strip()
        if profile_id != "primary":
            raise CandidateInterviewPlanningAuthorizationError(
                "Candidate Web scheduling is restricted to the primary candidate"
            )
        return profile_id

    def _require_v20(self) -> None:
        try:
            self.repository.verify_schema()
        except CandidateScheduleStateError as error:
            raise CandidateInterviewPlanningUnavailableError(str(error)) from error

    def _opportunity(self, opportunity_id: object):
        normalized = _identifier(opportunity_id, "opportunityId")
        opportunity = self.career_repository.get_opportunity(normalized)
        if opportunity is None:
            raise KeyError(f"opportunity not found: {normalized}")
        return opportunity

    @staticmethod
    def _event_dto(event: CandidateInterviewEvent) -> dict[str, Any]:
        return {
            "eventId": event.event_id,
            "opportunityId": event.opportunity_id,
            "companyName": event.company_name,
            "jobTitle": event.job_title,
            "roundName": event.round_name,
            "eventType": event.event_type,
            "attendanceMode": event.attendance_mode,
            "locationAddress": event.location_address,
            "meetingUrl": event.meeting_url,
            "startsAt": event.starts_at,
            "endsAt": event.ends_at,
            "timezone": event.timezone,
            "responseDeadlineAt": event.response_deadline_at,
            "travelBufferBeforeMinutes": event.travel_buffer_before_minutes,
            "travelBufferAfterMinutes": event.travel_buffer_after_minutes,
            "confirmationStatus": event.confirmation_status,
            "proposedBy": event.proposed_by,
            "sourceConversationId": event.source_conversation_id,
            "sourceMessageFingerprint": event.source_message_fingerprint,
            "revision": event.revision,
            "confirmedBy": event.confirmed_by,
            "confirmedAt": event.confirmed_at,
            "createdAt": event.created_at,
            "updatedAt": event.updated_at,
            "externalCommitment": False,
        }

    @staticmethod
    def _budget_dto(
        budget: CandidatePreparationBudget,
        windows: Sequence[CandidatePreparationWindow],
    ) -> dict[str, Any]:
        return {
            "budgetId": budget.budget_id,
            "profileId": budget.profile_id,
            "periodStart": budget.period_start,
            "periodEnd": budget.period_end,
            "timezone": budget.timezone,
            "totalMinutes": budget.total_minutes,
            "dailyMaxMinutes": budget.daily_max_minutes,
            "minimumBreakMinutes": budget.minimum_break_minutes,
            "supersedesBudgetId": budget.supersedes_budget_id,
            "revision": budget.revision,
            "createdBy": budget.created_by,
            "createdAt": budget.created_at,
            "windows": [
                {
                    "windowId": item.window_id,
                    "windowKind": item.window_kind,
                    "startsAt": item.starts_at,
                    "endsAt": item.ends_at,
                    "timezone": item.timezone,
                    "note": item.note,
                }
                for item in windows
            ],
        }

    @staticmethod
    def _task_dto(task) -> dict[str, Any]:
        payload = _camelize(task.to_dict())
        assert isinstance(payload, dict)
        payload["completionRequiresEvidence"] = True
        payload["aiCanMarkComplete"] = False
        return payload

    @staticmethod
    def _run_dto(run) -> dict[str, Any]:
        payload = _camelize(run.to_dict())
        assert isinstance(payload, dict)
        return payload

    @staticmethod
    def _conflict_dto(conflict) -> dict[str, Any]:
        payload = _camelize(asdict(conflict))
        assert isinstance(payload, dict)
        payload["externalCommitment"] = False
        return payload

    def _interview_session_projection(self, raw: dict[str, Any]) -> dict[str, Any]:
        projected = _camelize(raw)
        if not isinstance(projected, dict):
            raise RuntimeError("interview session projection must be an object")
        questions = projected.get("questions", [])
        if isinstance(questions, list):
            for question in questions:
                if isinstance(question, dict):
                    question.pop("rubric", None)
        projected["safety"] = {
            "candidateFactsRemainReadOnly": True,
            "aiDemonstrationCountsAsCandidatePerformance": False,
            "externalWritePerformed": False,
            "hrCommitmentPerformed": False,
        }
        return projected

    def _interview_sessions(self) -> list[dict[str, Any]]:
        sessions = self.interview_lab.list_sessions()
        result: list[dict[str, Any]] = []
        for item in sessions:
            opportunity_id = str(item.get("opportunity_id", ""))
            if not opportunity_id or self.career_repository.get_opportunity(
                opportunity_id
            ) is None:
                continue
            projected = _camelize(item)
            if isinstance(projected, dict):
                result.append(projected)
        return result

    def _opportunity_options(self) -> list[dict[str, Any]]:
        """Expose only scheduling-safe job and requirement selectors."""

        return [
            {
                "opportunityId": opportunity.opportunity_id,
                "companyName": opportunity.company_name,
                "jobTitle": opportunity.job_title,
                "requirements": [
                    {
                        "requirementId": requirement.requirement_id,
                        "canonicalName": requirement.canonical_name,
                        "requirementText": requirement.requirement_text,
                        "importance": requirement.importance,
                    }
                    for requirement in self.career_repository.list_job_requirements(
                        opportunity.opportunity_id
                    )
                ],
            }
            for opportunity in self.career_repository.list_opportunities()
        ]

    def workspace(self) -> dict[str, Any]:
        profile_id = self.profile_id
        try:
            self._require_v20()
        except CandidateInterviewPlanningUnavailableError as error:
            return {
                "contractVersion": CANDIDATE_INTERVIEW_PLANNING_WEB_CONTRACT,
                "profileId": profile_id,
                "available": False,
                "unavailableReason": str(error),
                "events": [],
                "conflicts": [],
                "opportunities": self._opportunity_options(),
                "budget": None,
                "schedule": None,
                "taskTypes": sorted(PREPARATION_TASK_TYPES),
                "interviewLab": {
                    "reasonerAvailable": bool(
                        self.reasoner_selection["provider"]
                        and self.reasoner_selection["model"]
                    ),
                    "sessions": self._interview_sessions(),
                },
                "safety": self._safety(),
            }
        events = self.repository.list_interview_events(include_terminal=True)
        conflicts = self.scheduler.detect_conflicts(events)
        budgets = self.repository.list_budgets(profile_id=profile_id)
        budget_payload = None
        schedule_payload = None
        if budgets:
            current = self.repository.get_budget(budgets[0].budget_id)
            if current is None:
                raise CandidateScheduleStateError("latest budget snapshot is missing")
            budget_payload = self._budget_dto(*current)
            runs = self.repository.list_schedule_runs(
                budget_id=budgets[0].budget_id
            )
            if runs:
                saved = self.repository.get_schedule_run(runs[0].run_id)
                if saved is None:
                    raise CandidateScheduleStateError("latest schedule run is missing")
                run, tasks = saved
                schedule_payload = {
                    "run": self._run_dto(run),
                    "tasks": [self._task_dto(task) for task in tasks],
                }
        return {
            "contractVersion": CANDIDATE_INTERVIEW_PLANNING_WEB_CONTRACT,
            "profileId": profile_id,
            "available": True,
            "unavailableReason": "",
            "events": [self._event_dto(event) for event in events],
            "conflicts": [self._conflict_dto(item) for item in conflicts],
            "opportunities": self._opportunity_options(),
            "budget": budget_payload,
            "schedule": schedule_payload,
            "taskTypes": sorted(PREPARATION_TASK_TYPES),
            "interviewLab": {
                "reasonerAvailable": bool(
                    self.reasoner_selection["provider"]
                    and self.reasoner_selection["model"]
                ),
                "sessions": self._interview_sessions(),
            },
            "safety": self._safety(),
        }

    @staticmethod
    def _safety() -> dict[str, Any]:
        return {
            "candidateOnly": True,
            "primaryCandidateOnly": True,
            "externalWritePerformed": False,
            "hrMessageSent": False,
            "hrCommitmentPerformed": False,
            "scheduleConfirmationRequiresUser": True,
            "learningCompletionRequiresUserPracticeOrAssessmentEvidence": True,
            "aiCanMarkMastery": False,
        }

    def create_event(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        self._require_v20()
        _strict(
            payload,
            allowed={
                "opportunityId", "roundName", "eventType", "attendanceMode",
                "locationAddress", "meetingUrl", "startsAt", "endsAt",
                "timezone", "responseDeadlineAt", "travelBufferBeforeMinutes",
                "travelBufferAfterMinutes", "sourceConversationId",
                "sourceMessageFingerprint", "proposedBy",
            },
            required={
                "opportunityId", "roundName", "eventType", "attendanceMode",
                "locationAddress", "meetingUrl", "startsAt", "endsAt",
                "timezone", "responseDeadlineAt", "travelBufferBeforeMinutes",
                "travelBufferAfterMinutes", "sourceConversationId",
                "sourceMessageFingerprint", "proposedBy",
            },
            label="interview event proposal",
        )
        opportunity = self._opportunity(payload["opportunityId"])
        proposed_by = _text(payload["proposedBy"], "proposedBy", 20)
        if proposed_by not in {"hr", "user"}:
            raise ValueError("proposedBy must be hr or user")
        fingerprint = _text(
            payload["sourceMessageFingerprint"],
            "sourceMessageFingerprint",
            64,
        ).casefold()
        if not _SHA256_PATTERN.fullmatch(fingerprint):
            raise ValueError("sourceMessageFingerprint must be SHA-256")
        now = utc_now_iso()
        event = CandidateInterviewEvent(
            event_id=f"candidate_event:{uuid4().hex}",
            opportunity_id=opportunity.opportunity_id,
            company_name=opportunity.company_name,
            job_title=opportunity.job_title,
            round_name=_text(payload["roundName"], "roundName", 160),
            event_type=_text(payload["eventType"], "eventType", 30),
            attendance_mode=_text(
                payload["attendanceMode"], "attendanceMode", 30
            ),
            location_address=_text(
                payload["locationAddress"],
                "locationAddress",
                1000,
                allow_empty=True,
            ),
            meeting_url=_text(
                payload["meetingUrl"], "meetingUrl", 2000, allow_empty=True
            ),
            starts_at=_text(payload["startsAt"], "startsAt", 100),
            ends_at=_text(payload["endsAt"], "endsAt", 100),
            timezone=_text(payload["timezone"], "timezone", 100),
            response_deadline_at=_text(
                payload["responseDeadlineAt"], "responseDeadlineAt", 100
            ),
            travel_buffer_before_minutes=_integer(
                payload["travelBufferBeforeMinutes"],
                "travelBufferBeforeMinutes",
                minimum=0,
                maximum=1440,
            ),
            travel_buffer_after_minutes=_integer(
                payload["travelBufferAfterMinutes"],
                "travelBufferAfterMinutes",
                minimum=0,
                maximum=1440,
            ),
            confirmation_status="pending_confirmation",
            proposed_by=proposed_by,
            source_conversation_id=_text(
                payload["sourceConversationId"],
                "sourceConversationId",
                160,
                allow_empty=proposed_by == "user",
            ),
            source_message_fingerprint=fingerprint,
            created_at=now,
            updated_at=now,
        )
        self.repository.create_interview_event(event)
        return self.workspace()

    def confirm_event(
        self, event_id: str, payload: Mapping[str, Any]
    ) -> dict[str, Any]:
        self._require_v20()
        _strict(
            payload,
            allowed={"expectedRevision", "confirmation"},
            required={"expectedRevision", "confirmation"},
            label="interview confirmation",
        )
        if payload["confirmation"] != CONFIRM_LOCAL_INTERVIEW_EVENT:
            raise ValueError("explicit local interview confirmation is required")
        normalized_id = _identifier(event_id, "eventId")
        event = self.repository.get_interview_event(normalized_id)
        if event is None or self.career_repository.get_opportunity(
            event.opportunity_id
        ) is None:
            raise KeyError(f"interview event not found: {normalized_id}")
        self.repository.confirm_interview_event(
            normalized_id,
            expected_revision=_integer(
                payload["expectedRevision"],
                "expectedRevision",
                minimum=1,
                maximum=1_000_000,
            ),
            actor="user",
        )
        return self.workspace()

    def save_budget(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        self._require_v20()
        _strict(
            payload,
            allowed={
                "expectedCurrentBudgetId", "periodStart", "periodEnd",
                "timezone", "totalMinutes", "dailyMaxMinutes",
                "minimumBreakMinutes", "windows", "confirmation",
            },
            required={
                "expectedCurrentBudgetId", "periodStart", "periodEnd",
                "timezone", "totalMinutes", "dailyMaxMinutes",
                "minimumBreakMinutes", "windows", "confirmation",
            },
            label="preparation budget",
        )
        if payload["confirmation"] != CONFIRM_PREPARATION_BUDGET:
            raise ValueError("explicit preparation budget confirmation is required")
        expected = _text(
            payload["expectedCurrentBudgetId"],
            "expectedCurrentBudgetId",
            160,
            allow_empty=True,
        )
        current = self.repository.list_budgets(profile_id=self.profile_id, limit=1)
        current_id = current[0].budget_id if current else ""
        if expected != current_id:
            raise CandidateScheduleConflictError("preparation budget head is stale")
        raw_windows = payload["windows"]
        if not isinstance(raw_windows, list) or len(raw_windows) > 100:
            raise ValueError("windows must contain at most 100 items")
        budget_id = f"candidate_budget:{uuid4().hex}"
        now = utc_now_iso()
        timezone_name = _text(payload["timezone"], "timezone", 100)
        windows: list[CandidatePreparationWindow] = []
        for raw in raw_windows:
            if not isinstance(raw, Mapping):
                raise ValueError("each preparation window must be an object")
            _strict(
                raw,
                allowed={"windowKind", "startsAt", "endsAt", "note"},
                required={"windowKind", "startsAt", "endsAt", "note"},
                label="preparation window",
            )
            windows.append(
                CandidatePreparationWindow(
                    window_id=f"candidate_window:{uuid4().hex}",
                    budget_id=budget_id,
                    window_kind=_text(raw["windowKind"], "windowKind", 30),
                    starts_at=_text(raw["startsAt"], "startsAt", 100),
                    ends_at=_text(raw["endsAt"], "endsAt", 100),
                    timezone=timezone_name,
                    note=_text(raw["note"], "note", 1000, allow_empty=True),
                    created_at=now,
                )
            )
        budget = CandidatePreparationBudget(
            budget_id=budget_id,
            profile_id=self.profile_id,
            period_start=_text(payload["periodStart"], "periodStart", 10),
            period_end=_text(payload["periodEnd"], "periodEnd", 10),
            timezone=timezone_name,
            total_minutes=_integer(
                payload["totalMinutes"], "totalMinutes", minimum=0, maximum=100_800
            ),
            daily_max_minutes=_integer(
                payload["dailyMaxMinutes"],
                "dailyMaxMinutes",
                minimum=0,
                maximum=1440,
            ),
            minimum_break_minutes=_integer(
                payload["minimumBreakMinutes"],
                "minimumBreakMinutes",
                minimum=0,
                maximum=240,
            ),
            supersedes_budget_id=current_id,
            created_at=now,
        )
        self.repository.create_budget_snapshot(budget, windows)
        return self.workspace()

    def _preparation_requests(
        self, raw_requests: object
    ) -> list[PreparationTaskRequest]:
        if not isinstance(raw_requests, list) or not 1 <= len(raw_requests) <= 200:
            raise ValueError("requests must contain between 1 and 200 items")
        requests: list[PreparationTaskRequest] = []
        for index, raw in enumerate(raw_requests):
            if not isinstance(raw, Mapping):
                raise ValueError("each learning request must be an object")
            _strict(
                raw,
                allowed={
                    "opportunityId", "canonicalSkillKey", "taskType",
                    "taskScope", "title", "whyLearn", "requirementRefs",
                    "possibleQuestions", "sourceRefs", "prerequisiteSkillKeys",
                    "estimatedMinutes", "dueAt", "roleValueScore",
                    "passProbabilityScore",
                },
                required={
                    "opportunityId", "canonicalSkillKey", "taskType",
                    "taskScope", "title", "whyLearn", "requirementRefs",
                    "possibleQuestions", "sourceRefs", "prerequisiteSkillKeys",
                    "estimatedMinutes", "dueAt", "roleValueScore",
                    "passProbabilityScore",
                },
                label="learning request",
            )
            opportunity = self._opportunity(raw["opportunityId"])
            requests.append(
                PreparationTaskRequest(
                    request_id=(
                        "web_request:"
                        + semantic_fingerprint(
                            {"index": index, "payload": dict(raw)}
                        )[:32]
                    ),
                    opportunity_id=opportunity.opportunity_id,
                    company_name=opportunity.company_name,
                    canonical_skill_key=_identifier(
                        raw["canonicalSkillKey"], "canonicalSkillKey"
                    ),
                    task_type=_text(raw["taskType"], "taskType", 40),
                    task_scope=_text(raw["taskScope"], "taskScope", 40),
                    title=_text(raw["title"], "title", 300),
                    why_learn=_text(raw["whyLearn"], "whyLearn", 3000),
                    requirement_refs=_string_list(
                        raw["requirementRefs"],
                        "requirementRefs",
                        maximum_items=200,
                        item_maximum=160,
                        identifiers=True,
                    ),
                    possible_questions=_string_list(
                        raw["possibleQuestions"],
                        "possibleQuestions",
                        maximum_items=100,
                        item_maximum=2000,
                    ),
                    source_refs=_string_list(
                        raw["sourceRefs"],
                        "sourceRefs",
                        maximum_items=100,
                        item_maximum=2000,
                    ),
                    mastery_evidence_refs=[],
                    prerequisite_skill_keys=_string_list(
                        raw["prerequisiteSkillKeys"],
                        "prerequisiteSkillKeys",
                        maximum_items=100,
                        item_maximum=160,
                        identifiers=True,
                    ),
                    estimated_minutes=_integer(
                        raw["estimatedMinutes"],
                        "estimatedMinutes",
                        minimum=5,
                        maximum=1440,
                    ),
                    due_at=_text(raw["dueAt"], "dueAt", 100),
                    role_value_score=_integer(
                        raw["roleValueScore"],
                        "roleValueScore",
                        minimum=0,
                        maximum=100,
                    ),
                    pass_probability_score=_integer(
                        raw["passProbabilityScore"],
                        "passProbabilityScore",
                        minimum=0,
                        maximum=100,
                    ),
                )
            )
        return requests

    def recommend_budget(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        self._require_v20()
        _strict(
            payload,
            allowed={"availableDayCount", "requests"},
            required={"availableDayCount", "requests"},
            label="preparation budget recommendation",
        )
        recommendation = self.scheduler.recommend_budget(
            self._preparation_requests(payload["requests"]),
            available_day_count=_integer(
                payload["availableDayCount"],
                "availableDayCount",
                minimum=1,
                maximum=366,
            ),
        )
        return {
            "contractVersion": CANDIDATE_INTERVIEW_PLANNING_WEB_CONTRACT,
            "recommendation": {
                "recommendedTotalMinutes": recommendation.recommended_total_minutes,
                "recommendedDailyMaxMinutes": (
                    recommendation.recommended_daily_max_minutes
                ),
                "rationale": recommendation.rationale,
                "advisoryOnly": True,
                "userCanEdit": True,
            },
            "safety": self._safety(),
        }

    def generate_schedule(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        self._require_v20()
        _strict(
            payload,
            allowed={"budgetId", "expectedLatestRunId", "requests"},
            required={"budgetId", "expectedLatestRunId", "requests"},
            label="adaptive learning schedule",
        )
        budget_id = _identifier(payload["budgetId"], "budgetId")
        budget_snapshot = self.repository.get_budget(budget_id)
        if budget_snapshot is None or budget_snapshot[0].profile_id != self.profile_id:
            raise CandidateInterviewPlanningAuthorizationError(
                "budget is outside the primary candidate scope"
            )
        latest_runs = self.repository.list_schedule_runs(
            budget_id=budget_id,
            limit=1,
        )
        latest_run_id = latest_runs[0].run_id if latest_runs else ""
        expected = _text(
            payload["expectedLatestRunId"],
            "expectedLatestRunId",
            160,
            allow_empty=True,
        )
        if expected != latest_run_id:
            raise CandidateScheduleConflictError("learning schedule head is stale")
        requests = self._preparation_requests(payload["requests"])
        previous_tasks = []
        if latest_run_id:
            previous = self.repository.get_schedule_run(latest_run_id)
            if previous is None or not self.repository.profile_owns_schedule_run(
                latest_run_id, self.profile_id
            ):
                raise CandidateInterviewPlanningAuthorizationError(
                    "previous schedule is outside the primary candidate scope"
                )
            previous_tasks = previous[1]
        budget, windows = budget_snapshot
        schedule = self.scheduler.generate_schedule(
            budget=budget,
            windows=windows,
            events=self.repository.list_interview_events(),
            requests=requests,
            created_by="system",
            supersedes_run_id=latest_run_id,
            previous_tasks=previous_tasks,
        )
        self.repository.save_schedule(schedule)
        return self.workspace()

    def complete_task_with_user_evidence(
        self, task_id: str, payload: Mapping[str, Any]
    ) -> dict[str, Any]:
        self._require_v20()
        _strict(
            payload,
            allowed={
                "expectedRevision", "sourceRef", "summary", "score", "confirmation"
            },
            required={
                "expectedRevision", "sourceRef", "summary", "score", "confirmation"
            },
            label="user mastery evidence",
        )
        if payload["confirmation"] != CONFIRM_USER_MASTERY_EVIDENCE:
            raise ValueError("explicit user mastery confirmation is required")
        normalized_id = _identifier(task_id, "taskId")
        if not self.repository.profile_owns_learning_task(normalized_id, self.profile_id):
            raise CandidateInterviewPlanningAuthorizationError(
                "learning task is outside the primary candidate scope"
            )
        score = payload["score"]
        if score is not None:
            score = _integer(score, "score", minimum=0, maximum=100)
        evidence = CandidateMasteryEvidence(
            evidence_id=f"mastery_evidence:{uuid4().hex}",
            task_id=normalized_id,
            evidence_type="user_self_report",
            source_ref=_text(payload["sourceRef"], "sourceRef", 2000),
            summary=_text(payload["summary"], "summary", 4000),
            score=score,
            created_by="user",
        )
        self.repository.complete_learning_task(
            normalized_id,
            expected_revision=_integer(
                payload["expectedRevision"],
                "expectedRevision",
                minimum=1,
                maximum=1_000_000,
            ),
            actor="user",
            evidence=evidence,
        )
        return self.workspace()

    def _require_reasoner(self) -> dict[str, str]:
        if not self.reasoner_selection["provider"] or not self.reasoner_selection["model"]:
            raise CandidateInterviewPlanningUnavailableError(
                "no interview reasoner is configured; no demo fallback is used"
            )
        return self.reasoner_selection

    @staticmethod
    def _session_revision(raw: dict[str, Any]) -> int:
        session = raw.get("session")
        if not isinstance(session, dict):
            raise RuntimeError("InterviewLab session payload is invalid")
        return int(session.get("revision", 0))

    def _owned_session(self, session_id: str) -> dict[str, Any]:
        normalized = _identifier(session_id, "sessionId")
        raw = self.interview_lab.get_session(normalized)
        session = raw.get("session", {})
        opportunity_id = str(session.get("opportunity_id", ""))
        if not opportunity_id or self.career_repository.get_opportunity(
            opportunity_id
        ) is None:
            raise CandidateInterviewPlanningAuthorizationError(
                "InterviewLab session is outside the candidate opportunity scope"
            )
        if str(session.get("mode", "")) != "user_practice":
            raise CandidateInterviewPlanningAuthorizationError(
                "Candidate Web exposes only real user-practice sessions"
            )
        return raw

    def interview_session(self, session_id: str) -> dict[str, Any]:
        return {
            "contractVersion": CANDIDATE_INTERVIEW_PLANNING_WEB_CONTRACT,
            "interviewSession": self._interview_session_projection(
                self._owned_session(session_id)
            ),
            "safety": self._safety(),
        }

    def create_interview_session(
        self, payload: Mapping[str, Any]
    ) -> dict[str, Any]:
        _strict(
            payload,
            allowed={"opportunityId", "roundType", "difficulty", "questionCount"},
            required={"opportunityId", "roundType", "difficulty", "questionCount"},
            label="InterviewLab session",
        )
        selection = self._require_reasoner()
        opportunity = self._opportunity(payload["opportunityId"])
        created = self.interview_lab.create_session(
            opportunity_id=opportunity.opportunity_id,
            mode="user_practice",
            session_purpose="practice",
            round_type=_text(payload["roundType"], "roundType", 50),
            difficulty=_text(payload["difficulty"], "difficulty", 30),
            question_count=_integer(
                payload["questionCount"],
                "questionCount",
                minimum=1,
                maximum=20,
            ),
            interviewer_reasoner=selection,
            candidate_reasoner=selection,
            evaluator_reasoner=selection,
        )
        return {
            "contractVersion": CANDIDATE_INTERVIEW_PLANNING_WEB_CONTRACT,
            "interviewSession": self._interview_session_projection(created),
            "safety": self._safety(),
        }

    def _assert_session_cas(
        self, session_id: str, expected_revision: object
    ) -> dict[str, Any]:
        raw = self._owned_session(session_id)
        expected = _integer(
            expected_revision,
            "expectedRevision",
            minimum=1,
            maximum=1_000_000,
        )
        if self._session_revision(raw) != expected:
            raise CandidateScheduleConflictError("InterviewLab session revision is stale")
        return raw

    def generate_interview_questions(
        self, session_id: str, payload: Mapping[str, Any]
    ) -> dict[str, Any]:
        _strict(
            payload,
            allowed={"expectedRevision"},
            required={"expectedRevision"},
            label="InterviewLab question generation",
        )
        self._require_reasoner()
        self._assert_session_cas(session_id, payload["expectedRevision"])
        generated = self.interview_lab.generate_question_set(session_id)
        return {
            "contractVersion": CANDIDATE_INTERVIEW_PLANNING_WEB_CONTRACT,
            "interviewSession": self._interview_session_projection(generated),
            "safety": self._safety(),
        }

    def submit_interview_answer(
        self, session_id: str, payload: Mapping[str, Any]
    ) -> dict[str, Any]:
        _strict(
            payload,
            allowed={"expectedRevision", "questionId", "answerText"},
            required={"expectedRevision", "questionId", "answerText"},
            label="InterviewLab user answer",
        )
        self._assert_session_cas(session_id, payload["expectedRevision"])
        turn = self.interview_lab.submit_user_answer(
            session_id,
            _identifier(payload["questionId"], "questionId"),
            _text(payload["answerText"], "answerText", 20_000),
        )
        return {
            "contractVersion": CANDIDATE_INTERVIEW_PLANNING_WEB_CONTRACT,
            "turn": _camelize(turn),
            "interviewSession": self._interview_session_projection(
                self._owned_session(session_id)
            ),
            "safety": self._safety(),
        }

    def evaluate_interview_answer(
        self, session_id: str, payload: Mapping[str, Any]
    ) -> dict[str, Any]:
        _strict(
            payload,
            allowed={"expectedRevision", "answerTurnId"},
            required={"expectedRevision", "answerTurnId"},
            label="InterviewLab evaluation",
        )
        self._require_reasoner()
        self._assert_session_cas(session_id, payload["expectedRevision"])
        evaluation = self.interview_lab.evaluate_answer(
            session_id,
            _identifier(payload["answerTurnId"], "answerTurnId"),
        )
        return {
            "contractVersion": CANDIDATE_INTERVIEW_PLANNING_WEB_CONTRACT,
            "evaluation": _camelize(evaluation),
            "interviewSession": self._interview_session_projection(
                self._owned_session(session_id)
            ),
            "safety": self._safety(),
        }

    def complete_interview_session(
        self, session_id: str, payload: Mapping[str, Any]
    ) -> dict[str, Any]:
        _strict(
            payload,
            allowed={"expectedRevision"},
            required={"expectedRevision"},
            label="InterviewLab completion",
        )
        self._require_reasoner()
        self._assert_session_cas(session_id, payload["expectedRevision"])
        completed = self.interview_lab.complete_session(session_id)
        return {
            "contractVersion": CANDIDATE_INTERVIEW_PLANNING_WEB_CONTRACT,
            "interviewSession": self._interview_session_projection(completed),
            "safety": self._safety(),
        }

    def retry_interview_session(
        self, session_id: str, payload: Mapping[str, Any]
    ) -> dict[str, Any]:
        _strict(
            payload,
            allowed={"expectedRevision"},
            required={"expectedRevision"},
            label="InterviewLab retry",
        )
        current = self._assert_session_cas(session_id, payload["expectedRevision"])
        session = current["session"]
        if session.get("status") != "completed" or current.get("report") is None:
            raise ValueError("retry requires a completed reviewed practice session")
        selection = self._require_reasoner()
        created = self.interview_lab.create_session(
            opportunity_id=str(session["opportunity_id"]),
            mode="user_practice",
            session_purpose="practice",
            round_type=str(session["round_type"]),
            difficulty=str(session["difficulty"]),
            question_count=int(session["question_count"]),
            interviewer_reasoner=selection,
            candidate_reasoner=selection,
            evaluator_reasoner=selection,
        )
        return {
            "contractVersion": CANDIDATE_INTERVIEW_PLANNING_WEB_CONTRACT,
            "retryOfSessionId": session_id,
            "interviewSession": self._interview_session_projection(created),
            "safety": self._safety(),
        }

    def complete_task_from_interview_assessment(
        self, task_id: str, payload: Mapping[str, Any]
    ) -> dict[str, Any]:
        self._require_v20()
        _strict(
            payload,
            allowed={"expectedRevision", "evaluationId", "confirmation"},
            required={"expectedRevision", "evaluationId", "confirmation"},
            label="assessment mastery evidence",
        )
        if payload["confirmation"] != CONFIRM_ASSESSMENT_MASTERY_EVIDENCE:
            raise ValueError("explicit assessment mastery confirmation is required")
        normalized_task_id = _identifier(task_id, "taskId")
        if not self.repository.profile_owns_learning_task(
            normalized_task_id, self.profile_id
        ):
            raise CandidateInterviewPlanningAuthorizationError(
                "learning task is outside the primary candidate scope"
            )
        evaluation_id = _identifier(payload["evaluationId"], "evaluationId")
        matched = None
        for session in self.interview_lab.repository.list_sessions():
            if session.mode != "user_practice":
                continue
            if self.career_repository.get_opportunity(session.opportunity_id) is None:
                continue
            for evaluation in self.interview_lab.repository.list_evaluations(
                session.session_id
            ):
                if evaluation.evaluation_id != evaluation_id:
                    continue
                turn = self.interview_lab.repository.get_turn(
                    evaluation.answer_turn_id
                )
                if turn is None or turn.speaker != "user_candidate":
                    raise CandidateInterviewPlanningAuthorizationError(
                        "only a real user answer evaluation can prove mastery"
                    )
                matched = evaluation
                break
            if matched is not None:
                break
        if matched is None:
            raise KeyError(f"InterviewLab evaluation not found: {evaluation_id}")
        evidence = CandidateMasteryEvidence(
            evidence_id=f"mastery_evidence:{uuid4().hex}",
            task_id=normalized_task_id,
            evidence_type="interview_evaluation",
            source_ref=evaluation_id,
            summary=(
                f"Six-dimension InterviewLab assessment score {matched.total_score}; "
                + "; ".join(matched.coaching_actions[:5])
            ),
            score=matched.total_score,
            created_by="assessment",
        )
        self.repository.complete_learning_task(
            normalized_task_id,
            expected_revision=_integer(
                payload["expectedRevision"],
                "expectedRevision",
                minimum=1,
                maximum=1_000_000,
            ),
            actor="assessment",
            evidence=evidence,
        )
        return self.workspace()
