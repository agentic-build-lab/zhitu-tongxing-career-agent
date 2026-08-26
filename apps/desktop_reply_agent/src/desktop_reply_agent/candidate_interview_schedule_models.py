from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timezone
from hashlib import sha256
import json
import re
from typing import Any, Mapping
from urllib.parse import urlparse
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


INTERVIEW_EVENT_TYPES = frozenset({"interview", "written_test"})
INTERVIEW_ATTENDANCE_MODES = frozenset({"online", "offline", "hybrid"})
INTERVIEW_CONFIRMATION_STATUSES = frozenset(
    {
        "pending_confirmation",
        "confirmed",
        "reschedule_requested",
        "declined",
        "cancelled",
    }
)
INTERVIEW_PROPOSERS = frozenset({"hr", "user", "system"})
PREPARATION_WINDOW_KINDS = frozenset({"available", "unavailable", "rest"})
PREPARATION_TASK_TYPES = frozenset(
    {
        "knowledge_card",
        "concept_explanation",
        "quick_notes",
        "project_recall",
        "company_scenario",
        "coding_practice",
        "mock_qa",
        "error_review",
        "spaced_review",
    }
)
PREPARATION_TASK_SCOPES = frozenset(
    {"shared_skill", "company_specific", "job_specific"}
)
PREPARATION_TASK_STATUSES = frozenset(
    {"scheduled", "unscheduled", "completed", "cancelled"}
)
SCHEDULE_CREATORS = frozenset({"system", "codex", "deepseek", "zhipu"})
COMPLETION_ACTORS = frozenset({"user", "practice", "assessment"})
MASTERY_EVIDENCE_TYPES = frozenset(
    {
        "user_self_report",
        "practice_result",
        "assessment_score",
        "interview_evaluation",
    }
)


class CandidateScheduleConflictError(RuntimeError):
    """Raised when optimistic concurrency or immutable bindings are stale."""


class CandidateScheduleAuthorizationError(PermissionError):
    """Raised when an AI/system actor attempts a user-only decision."""


class CandidateScheduleStateError(RuntimeError):
    """Raised when persisted candidate scheduling state is inconsistent."""

_IDENTIFIER_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,159}$")
_SHA256_PATTERN = re.compile(r"^[0-9a-f]{64}$")
_IANA_TIMEZONE_PATTERN = re.compile(
    r"^(?:UTC|Etc/[A-Za-z0-9_+.-]+|[A-Za-z][A-Za-z0-9_+.-]*/[A-Za-z0-9_+./-]+)$"
)
_PRIVATE_LOCATOR_PATTERN = re.compile(
    r"(?i)(?:(?<![a-z0-9])[a-z]:[\\/]|\\\\[^\\\s]+[\\/]|"
    r"(?<![a-z0-9_])(?:file|local):/{0,2}|"
    r"/(?:home|users|private|tmp|var|etc)/|"
    r"(?:token|api[_-]?key|secret|password)\s*[:=]\s*[^\s&]+)"
)
_SENSITIVE_KEY_PATTERN = re.compile(
    r"(?i)^(?:api[_-]?key|access[_-]?token|refresh[_-]?token|token|secret|"
    r"password|authorization|cookie|session[_-]?(?:id|token))$"
)


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def canonical_json(payload: object) -> str:
    return json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def semantic_fingerprint(payload: object) -> str:
    return sha256(canonical_json(payload).encode("utf-8")).hexdigest()


def _identifier(value: str, label: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{label} must be a string")
    normalized = value.strip()
    if not _IDENTIFIER_PATTERN.fullmatch(normalized):
        raise ValueError(f"{label} must be a safe identifier of at most 160 characters")
    return normalized


def _optional_identifier(value: str, label: str) -> str:
    if not value:
        return ""
    return _identifier(value, label)


def _sha256(value: str, label: str) -> str:
    if not isinstance(value, str) or not _SHA256_PATTERN.fullmatch(
        value.strip().casefold()
    ):
        raise ValueError(f"{label} must be a lowercase SHA-256 fingerprint")
    return value.strip().casefold()


def _text(value: str, label: str, maximum: int, *, allow_empty: bool = False) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{label} must be a string")
    normalized = value.strip()
    if (not allow_empty and not normalized) or len(normalized) > maximum:
        raise ValueError(f"{label} has an invalid length")
    if "\x00" in normalized or "\r" in normalized:
        raise ValueError(f"{label} contains a forbidden control character")
    if _PRIVATE_LOCATOR_PATTERN.search(normalized):
        raise ValueError(f"{label} must not contain private paths or credentials")
    return normalized


def _string_list(
    values: object,
    label: str,
    *,
    maximum_items: int = 200,
    item_maximum: int = 1000,
    identifiers: bool = False,
    require_nonempty: bool = False,
) -> list[str]:
    if not isinstance(values, list) or len(values) > maximum_items:
        raise ValueError(f"{label} must be a list with at most {maximum_items} items")
    result: list[str] = []
    for value in values:
        normalized = (
            _identifier(value, label)
            if identifiers
            else _text(value, label, item_maximum)
        )
        if normalized not in result:
            result.append(normalized)
    if require_nonempty and not result:
        raise ValueError(f"{label} must not be empty")
    return result


def _source_list(values: object, label: str) -> list[str]:
    result = _string_list(values, label, maximum_items=100, item_maximum=2000)
    for value in result:
        parsed = urlparse(value)
        if parsed.scheme:
            if parsed.scheme not in {"http", "https"} or not parsed.netloc:
                raise ValueError(f"{label} URL values must use http or https")
    return result


def _score(value: int, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 100:
        raise ValueError(f"{label} must be an integer from 0 to 100")
    return value


def _positive_revision(value: int, label: str = "revision") -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{label} must be a positive integer")
    return value


def parse_aware_datetime(value: str, label: str) -> datetime:
    if not isinstance(value, str):
        raise ValueError(f"{label} must be an ISO-8601 datetime")
    normalized = value.strip().replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError as error:
        raise ValueError(f"{label} must be an ISO-8601 datetime") from error
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(f"{label} must include an explicit UTC offset")
    return parsed


def validate_timezone(value: str) -> str:
    normalized = _text(value, "timezone", 100)
    if not _IANA_TIMEZONE_PATTERN.fullmatch(normalized):
        raise ValueError("timezone must be an IANA timezone name")
    try:
        ZoneInfo(normalized)
    except ZoneInfoNotFoundError:
        # Some isolated Windows runtimes do not ship the optional IANA tzdata
        # package. The explicit offset on every stored timestamp remains the
        # authoritative instant; retain the syntactically valid IANA name so a
        # runtime with tzdata can perform the stronger offset check later.
        pass
    return normalized


def _validate_datetime_in_timezone(value: str, timezone_name: str, label: str) -> datetime:
    parsed = parse_aware_datetime(value, label)
    try:
        expected = parsed.astimezone(ZoneInfo(timezone_name)).utcoffset()
    except ZoneInfoNotFoundError:
        expected = parsed.utcoffset()
    if parsed.utcoffset() != expected:
        raise ValueError(f"{label} UTC offset does not match timezone")
    return parsed


def _date(value: str, label: str) -> date:
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError) as error:
        raise ValueError(f"{label} must be an ISO date") from error


def _strict_payload(
    payload: Mapping[str, Any],
    dataclass_type: type,
    *,
    required: set[str],
) -> dict[str, Any]:
    if not isinstance(payload, Mapping):
        raise ValueError("payload must be a JSON object")
    allowed = set(dataclass_type.__dataclass_fields__)
    unknown = set(payload) - allowed
    missing = required - set(payload)
    if unknown:
        raise ValueError("payload contains unknown fields: " + ", ".join(sorted(unknown)))
    if missing:
        raise ValueError("payload is missing fields: " + ", ".join(sorted(missing)))
    return {name: payload[name] for name in allowed if name in payload}


@dataclass(frozen=True, slots=True)
class CandidateInterviewEvent:
    event_id: str
    opportunity_id: str
    company_name: str
    job_title: str
    round_name: str
    event_type: str
    attendance_mode: str
    location_address: str
    meeting_url: str
    starts_at: str
    ends_at: str
    timezone: str
    response_deadline_at: str
    travel_buffer_before_minutes: int
    travel_buffer_after_minutes: int
    confirmation_status: str
    proposed_by: str
    source_conversation_id: str
    source_message_fingerprint: str
    revision: int = 1
    confirmed_by: str = ""
    confirmed_at: str = ""
    created_at: str = field(default_factory=utc_now_iso)
    updated_at: str = field(default_factory=utc_now_iso)

    def validate(self) -> None:
        _identifier(self.event_id, "event_id")
        _identifier(self.opportunity_id, "opportunity_id")
        _text(self.company_name, "company_name", 300)
        _text(self.job_title, "job_title", 300)
        _text(self.round_name, "round_name", 160)
        if self.event_type not in INTERVIEW_EVENT_TYPES:
            raise ValueError("event_type must be interview or written_test")
        if self.attendance_mode not in INTERVIEW_ATTENDANCE_MODES:
            raise ValueError("attendance_mode must be online, offline, or hybrid")
        address = _text(
            self.location_address,
            "location_address",
            1000,
            allow_empty=True,
        )
        meeting_url = _text(
            self.meeting_url, "meeting_url", 2000, allow_empty=True
        )
        if self.attendance_mode in {"offline", "hybrid"} and not address:
            raise ValueError("offline and hybrid events require a location address")
        if self.attendance_mode in {"online", "hybrid"}:
            parsed_url = urlparse(meeting_url)
            if parsed_url.scheme != "https" or not parsed_url.netloc:
                raise ValueError("online and hybrid events require an HTTPS meeting URL")
        timezone_name = validate_timezone(self.timezone)
        starts_at = _validate_datetime_in_timezone(
            self.starts_at, timezone_name, "starts_at"
        )
        ends_at = _validate_datetime_in_timezone(self.ends_at, timezone_name, "ends_at")
        deadline = _validate_datetime_in_timezone(
            self.response_deadline_at,
            timezone_name,
            "response_deadline_at",
        )
        if ends_at <= starts_at:
            raise ValueError("ends_at must be after starts_at")
        if deadline > starts_at:
            raise ValueError("response_deadline_at must not be after starts_at")
        for label, value in (
            ("travel_buffer_before_minutes", self.travel_buffer_before_minutes),
            ("travel_buffer_after_minutes", self.travel_buffer_after_minutes),
        ):
            if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 1440:
                raise ValueError(f"{label} must be an integer from 0 to 1440")
        if self.confirmation_status not in INTERVIEW_CONFIRMATION_STATUSES:
            raise ValueError("confirmation_status is invalid")
        if self.proposed_by not in INTERVIEW_PROPOSERS:
            raise ValueError("proposed_by is invalid")
        _optional_identifier(self.source_conversation_id, "source_conversation_id")
        _sha256(self.source_message_fingerprint, "source_message_fingerprint")
        _positive_revision(self.revision)
        if (
            self.proposed_by == "hr"
            and self.revision == 1
            and self.confirmation_status != "pending_confirmation"
        ):
            raise ValueError("HR time proposals must start as pending_confirmation")
        if self.confirmation_status == "confirmed":
            if self.confirmed_by != "user" or not self.confirmed_at.strip():
                raise ValueError("only the user may confirm an interview event")
            parse_aware_datetime(self.confirmed_at, "confirmed_at")
        elif self.confirmed_by or self.confirmed_at:
            raise ValueError("unconfirmed events must not have confirmation metadata")
        parse_aware_datetime(self.created_at, "created_at")
        parse_aware_datetime(self.updated_at, "updated_at")

    def to_dict(self) -> dict[str, Any]:
        self.validate()
        return asdict(self)

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "CandidateInterviewEvent":
        values = _strict_payload(
            payload,
            cls,
            required={
                "event_id",
                "opportunity_id",
                "company_name",
                "job_title",
                "round_name",
                "event_type",
                "attendance_mode",
                "location_address",
                "meeting_url",
                "starts_at",
                "ends_at",
                "timezone",
                "response_deadline_at",
                "travel_buffer_before_minutes",
                "travel_buffer_after_minutes",
                "confirmation_status",
                "proposed_by",
                "source_conversation_id",
                "source_message_fingerprint",
            },
        )
        item = cls(**values)
        item.validate()
        return item


@dataclass(frozen=True, slots=True)
class CandidatePreparationBudget:
    budget_id: str
    profile_id: str
    period_start: str
    period_end: str
    timezone: str
    total_minutes: int
    daily_max_minutes: int
    minimum_break_minutes: int
    supersedes_budget_id: str = ""
    created_by: str = "user"
    revision: int = 1
    created_at: str = field(default_factory=utc_now_iso)

    def validate(self) -> None:
        _identifier(self.budget_id, "budget_id")
        _identifier(self.profile_id, "profile_id")
        start = _date(self.period_start, "period_start")
        end = _date(self.period_end, "period_end")
        if end < start or (end - start).days > 365:
            raise ValueError("budget period must span 1 to 366 calendar days")
        validate_timezone(self.timezone)
        if (
            isinstance(self.total_minutes, bool)
            or not isinstance(self.total_minutes, int)
            or not 0 <= self.total_minutes <= 100_800
        ):
            raise ValueError("total_minutes must be an integer from 0 to 100800")
        if (
            isinstance(self.daily_max_minutes, bool)
            or not isinstance(self.daily_max_minutes, int)
            or not 0 <= self.daily_max_minutes <= 1440
        ):
            raise ValueError("daily_max_minutes must be an integer from 0 to 1440")
        if (
            isinstance(self.minimum_break_minutes, bool)
            or not isinstance(self.minimum_break_minutes, int)
            or not 0 <= self.minimum_break_minutes <= 240
        ):
            raise ValueError("minimum_break_minutes must be an integer from 0 to 240")
        _optional_identifier(self.supersedes_budget_id, "supersedes_budget_id")
        if self.supersedes_budget_id == self.budget_id:
            raise ValueError("a budget cannot supersede itself")
        if self.created_by != "user":
            raise ValueError("only the user may save a preparation budget")
        _positive_revision(self.revision)
        parse_aware_datetime(self.created_at, "created_at")

    def to_dict(self) -> dict[str, Any]:
        self.validate()
        return asdict(self)

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "CandidatePreparationBudget":
        values = _strict_payload(
            payload,
            cls,
            required={
                "budget_id",
                "profile_id",
                "period_start",
                "period_end",
                "timezone",
                "total_minutes",
                "daily_max_minutes",
                "minimum_break_minutes",
            },
        )
        item = cls(**values)
        item.validate()
        return item


@dataclass(frozen=True, slots=True)
class CandidatePreparationWindow:
    window_id: str
    budget_id: str
    window_kind: str
    starts_at: str
    ends_at: str
    timezone: str
    note: str = ""
    created_by: str = "user"
    created_at: str = field(default_factory=utc_now_iso)

    def validate(self) -> None:
        _identifier(self.window_id, "window_id")
        _identifier(self.budget_id, "budget_id")
        if self.window_kind not in PREPARATION_WINDOW_KINDS:
            raise ValueError("window_kind must be available, unavailable, or rest")
        timezone_name = validate_timezone(self.timezone)
        start = _validate_datetime_in_timezone(self.starts_at, timezone_name, "starts_at")
        end = _validate_datetime_in_timezone(self.ends_at, timezone_name, "ends_at")
        if end <= start:
            raise ValueError("window ends_at must be after starts_at")
        if start.date() != end.date():
            raise ValueError("preparation windows must stay within one local day")
        _text(self.note, "note", 1000, allow_empty=True)
        if self.created_by != "user":
            raise ValueError("only the user may save availability windows")
        parse_aware_datetime(self.created_at, "created_at")

    def to_dict(self) -> dict[str, Any]:
        self.validate()
        return asdict(self)

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "CandidatePreparationWindow":
        values = _strict_payload(
            payload,
            cls,
            required={
                "window_id",
                "budget_id",
                "window_kind",
                "starts_at",
                "ends_at",
                "timezone",
            },
        )
        item = cls(**values)
        item.validate()
        return item


@dataclass(frozen=True, slots=True)
class PreparationTaskRequest:
    request_id: str
    opportunity_id: str
    company_name: str
    canonical_skill_key: str
    task_type: str
    task_scope: str
    title: str
    why_learn: str
    requirement_refs: list[str]
    possible_questions: list[str]
    source_refs: list[str]
    mastery_evidence_refs: list[str]
    prerequisite_skill_keys: list[str]
    estimated_minutes: int
    due_at: str
    role_value_score: int
    pass_probability_score: int

    def validate(self) -> None:
        _identifier(self.request_id, "request_id")
        _identifier(self.opportunity_id, "opportunity_id")
        _text(self.company_name, "company_name", 300)
        _identifier(self.canonical_skill_key, "canonical_skill_key")
        if self.task_type not in PREPARATION_TASK_TYPES:
            raise ValueError("task_type is invalid")
        if self.task_scope not in PREPARATION_TASK_SCOPES:
            raise ValueError("task_scope is invalid")
        _text(self.title, "title", 300)
        _text(self.why_learn, "why_learn", 3000)
        _string_list(
            self.requirement_refs,
            "requirement_refs",
            identifiers=True,
            require_nonempty=True,
        )
        _string_list(
            self.possible_questions,
            "possible_questions",
            maximum_items=100,
            item_maximum=2000,
        )
        _source_list(self.source_refs, "source_refs")
        _string_list(
            self.mastery_evidence_refs,
            "mastery_evidence_refs",
            identifiers=True,
        )
        prerequisites = _string_list(
            self.prerequisite_skill_keys,
            "prerequisite_skill_keys",
            identifiers=True,
        )
        if self.canonical_skill_key in prerequisites:
            raise ValueError("a task cannot depend on its own skill key")
        if (
            isinstance(self.estimated_minutes, bool)
            or not isinstance(self.estimated_minutes, int)
            or not 5 <= self.estimated_minutes <= 1440
        ):
            raise ValueError("estimated_minutes must be an integer from 5 to 1440")
        parse_aware_datetime(self.due_at, "due_at")
        _score(self.role_value_score, "role_value_score")
        _score(self.pass_probability_score, "pass_probability_score")

    def to_dict(self) -> dict[str, Any]:
        self.validate()
        payload = asdict(self)
        for field_name in (
            "requirement_refs",
            "possible_questions",
            "source_refs",
            "mastery_evidence_refs",
            "prerequisite_skill_keys",
        ):
            values = payload[field_name]
            payload[field_name] = list(dict.fromkeys(values))
        return payload


@dataclass(frozen=True, slots=True)
class CandidateLearningScheduleRun:
    run_id: str
    budget_id: str
    supersedes_run_id: str
    input_fingerprint: str
    policy_version: str
    total_budget_minutes: int
    scheduled_minutes: int
    unscheduled_task_count: int
    created_by: str
    created_at: str = field(default_factory=utc_now_iso)

    def validate(self) -> None:
        _identifier(self.run_id, "run_id")
        _identifier(self.budget_id, "budget_id")
        _optional_identifier(self.supersedes_run_id, "supersedes_run_id")
        if self.supersedes_run_id == self.run_id:
            raise ValueError("a schedule run cannot supersede itself")
        _sha256(self.input_fingerprint, "input_fingerprint")
        _text(self.policy_version, "policy_version", 100)
        for label, value in (
            ("total_budget_minutes", self.total_budget_minutes),
            ("scheduled_minutes", self.scheduled_minutes),
            ("unscheduled_task_count", self.unscheduled_task_count),
        ):
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ValueError(f"{label} must be a non-negative integer")
        if self.scheduled_minutes > self.total_budget_minutes:
            raise ValueError("scheduled_minutes must not exceed total_budget_minutes")
        if self.created_by not in SCHEDULE_CREATORS:
            raise ValueError("schedule creator is invalid")
        parse_aware_datetime(self.created_at, "created_at")

    def to_dict(self) -> dict[str, Any]:
        self.validate()
        return asdict(self)


@dataclass(frozen=True, slots=True)
class CandidateScheduledLearningTask:
    task_id: str
    schedule_run_id: str
    canonical_skill_key: str
    task_type: str
    task_scope: str
    title: str
    why_learn: str
    opportunity_ids: list[str]
    company_names: list[str]
    requirement_refs: list[str]
    possible_questions: list[str]
    source_refs: list[str]
    mastery_evidence_refs: list[str]
    prerequisite_task_ids: list[str]
    estimated_minutes: int
    due_at: str
    scheduled_start_at: str
    scheduled_end_at: str
    status: str
    unscheduled_reason: str
    role_value_score: int
    pass_probability_score: int
    skill_reuse_count: int
    priority_explanation: str
    reused_from_task_id: str
    revision: int
    created_by: str
    completed_by: str = ""
    completed_at: str = ""
    created_at: str = field(default_factory=utc_now_iso)
    updated_at: str = field(default_factory=utc_now_iso)

    def validate(self) -> None:
        _identifier(self.task_id, "task_id")
        _identifier(self.schedule_run_id, "schedule_run_id")
        _identifier(self.canonical_skill_key, "canonical_skill_key")
        if self.task_type not in PREPARATION_TASK_TYPES:
            raise ValueError("task_type is invalid")
        if self.task_scope not in PREPARATION_TASK_SCOPES:
            raise ValueError("task_scope is invalid")
        _text(self.title, "title", 300)
        _text(self.why_learn, "why_learn", 3000)
        opportunity_ids = _string_list(
            self.opportunity_ids,
            "opportunity_ids",
            identifiers=True,
            require_nonempty=True,
        )
        _string_list(
            self.company_names,
            "company_names",
            maximum_items=100,
            item_maximum=300,
            require_nonempty=True,
        )
        _string_list(
            self.requirement_refs,
            "requirement_refs",
            identifiers=True,
            require_nonempty=True,
        )
        _string_list(
            self.possible_questions,
            "possible_questions",
            maximum_items=200,
            item_maximum=2000,
        )
        _source_list(self.source_refs, "source_refs")
        _string_list(
            self.mastery_evidence_refs,
            "mastery_evidence_refs",
            identifiers=True,
        )
        prerequisites = _string_list(
            self.prerequisite_task_ids,
            "prerequisite_task_ids",
            identifiers=True,
        )
        if self.task_id in prerequisites:
            raise ValueError("a task cannot depend on itself")
        if self.task_scope != "shared_skill" and len(opportunity_ids) != 1:
            raise ValueError("company/job-specific tasks must bind exactly one opportunity")
        if (
            isinstance(self.estimated_minutes, bool)
            or not isinstance(self.estimated_minutes, int)
            or not 5 <= self.estimated_minutes <= 1440
        ):
            raise ValueError("estimated_minutes must be an integer from 5 to 1440")
        due = parse_aware_datetime(self.due_at, "due_at")
        if self.status not in PREPARATION_TASK_STATUSES:
            raise ValueError("task status is invalid")
        if self.status in {"scheduled", "completed"}:
            start = parse_aware_datetime(self.scheduled_start_at, "scheduled_start_at")
            end = parse_aware_datetime(self.scheduled_end_at, "scheduled_end_at")
            if end <= start or end > due:
                raise ValueError("scheduled task time must be ordered and finish by due_at")
            if int((end - start).total_seconds() // 60) != self.estimated_minutes:
                raise ValueError("scheduled duration must match estimated_minutes")
            if self.unscheduled_reason:
                raise ValueError("scheduled tasks must not have an unscheduled reason")
        elif self.scheduled_start_at or self.scheduled_end_at:
            raise ValueError("unscheduled/cancelled tasks must not reserve time")
        elif self.status == "unscheduled":
            _text(self.unscheduled_reason, "unscheduled_reason", 1000)
        _score(self.role_value_score, "role_value_score")
        _score(self.pass_probability_score, "pass_probability_score")
        if (
            isinstance(self.skill_reuse_count, bool)
            or not isinstance(self.skill_reuse_count, int)
            or self.skill_reuse_count < 1
        ):
            raise ValueError("skill_reuse_count must be a positive integer")
        _text(self.priority_explanation, "priority_explanation", 2000)
        _optional_identifier(self.reused_from_task_id, "reused_from_task_id")
        _positive_revision(self.revision)
        if self.created_by not in SCHEDULE_CREATORS:
            raise ValueError("task creator is invalid")
        if self.status == "completed":
            if self.completed_by not in COMPLETION_ACTORS or not self.completed_at:
                raise ValueError("only user, practice, or assessment evidence may complete a task")
            if not self.mastery_evidence_refs:
                raise ValueError("completed tasks require mastery evidence")
            parse_aware_datetime(self.completed_at, "completed_at")
        elif self.completed_by or self.completed_at:
            raise ValueError("incomplete tasks must not have completion metadata")
        parse_aware_datetime(self.created_at, "created_at")
        parse_aware_datetime(self.updated_at, "updated_at")

    def to_dict(self) -> dict[str, Any]:
        self.validate()
        payload = asdict(self)
        for field_name in (
            "opportunity_ids",
            "company_names",
            "requirement_refs",
            "possible_questions",
            "source_refs",
            "mastery_evidence_refs",
            "prerequisite_task_ids",
        ):
            payload[field_name] = list(dict.fromkeys(payload[field_name]))
        return payload


@dataclass(frozen=True, slots=True)
class CandidateMasteryEvidence:
    evidence_id: str
    task_id: str
    evidence_type: str
    source_ref: str
    summary: str
    score: int | None
    created_by: str
    created_at: str = field(default_factory=utc_now_iso)

    def validate(self) -> None:
        _identifier(self.evidence_id, "evidence_id")
        _identifier(self.task_id, "task_id")
        if self.evidence_type not in MASTERY_EVIDENCE_TYPES:
            raise ValueError("mastery evidence type is invalid")
        _text(self.source_ref, "source_ref", 2000)
        _text(self.summary, "summary", 4000)
        if self.score is not None:
            _score(self.score, "score")
        if self.created_by not in COMPLETION_ACTORS:
            raise ValueError("AI and system actors cannot create mastery evidence")
        if self.created_by == "practice" and self.evidence_type not in {
            "practice_result",
            "interview_evaluation",
        }:
            raise ValueError("practice completion requires practice evidence")
        if self.created_by == "assessment" and self.evidence_type not in {
            "assessment_score",
            "interview_evaluation",
        }:
            raise ValueError("assessment completion requires assessment evidence")
        parse_aware_datetime(self.created_at, "created_at")

    def to_dict(self) -> dict[str, Any]:
        self.validate()
        return asdict(self)


@dataclass(frozen=True, slots=True)
class InterviewConflictAlternative:
    action: str
    target_event_id: str
    explanation: str
    requires_user_confirmation: bool = True
    external_commitment: bool = False

    def validate(self) -> None:
        if self.action not in {"request_reschedule", "ask_user_to_choose"}:
            raise ValueError("conflict alternative action is invalid")
        _identifier(self.target_event_id, "target_event_id")
        _text(self.explanation, "explanation", 2000)
        if not self.requires_user_confirmation or self.external_commitment:
            raise ValueError("conflict alternatives must remain non-committing user proposals")


@dataclass(frozen=True, slots=True)
class CandidateInterviewConflict:
    conflict_id: str
    first_event_id: str
    second_event_id: str
    overlap_start_at: str
    overlap_end_at: str
    includes_travel_buffer: bool
    alternatives: list[InterviewConflictAlternative]

    def validate(self) -> None:
        _identifier(self.conflict_id, "conflict_id")
        _identifier(self.first_event_id, "first_event_id")
        _identifier(self.second_event_id, "second_event_id")
        if self.first_event_id == self.second_event_id:
            raise ValueError("a conflict requires two distinct events")
        start = parse_aware_datetime(self.overlap_start_at, "overlap_start_at")
        end = parse_aware_datetime(self.overlap_end_at, "overlap_end_at")
        if end <= start:
            raise ValueError("conflict overlap must be positive")
        if not isinstance(self.includes_travel_buffer, bool):
            raise ValueError("includes_travel_buffer must be boolean")
        if len(self.alternatives) < 2:
            raise ValueError("a conflict must offer at least two alternatives")
        for alternative in self.alternatives:
            alternative.validate()


@dataclass(frozen=True, slots=True)
class PreparationBudgetRecommendation:
    recommended_total_minutes: int
    recommended_daily_max_minutes: int
    rationale: str
    advisory_only: bool = True

    def validate(self) -> None:
        for label, value, upper in (
            ("recommended_total_minutes", self.recommended_total_minutes, 100_800),
            ("recommended_daily_max_minutes", self.recommended_daily_max_minutes, 1440),
        ):
            if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= upper:
                raise ValueError(f"{label} is invalid")
        _text(self.rationale, "rationale", 2000)
        if not self.advisory_only:
            raise ValueError("AI budget recommendations must remain advisory")


@dataclass(frozen=True, slots=True)
class CandidateLearningSchedule:
    run: CandidateLearningScheduleRun
    tasks: list[CandidateScheduledLearningTask]
    conflicts: list[CandidateInterviewConflict]

    def validate(self) -> None:
        self.run.validate()
        task_ids: set[str] = set()
        scheduled_minutes = 0
        unscheduled_count = 0
        for task in self.tasks:
            task.validate()
            if task.schedule_run_id != self.run.run_id:
                raise ValueError("task does not belong to schedule run")
            if task.task_id in task_ids:
                raise ValueError("schedule contains duplicate task ids")
            task_ids.add(task.task_id)
            if task.status in {"scheduled", "completed"}:
                scheduled_minutes += task.estimated_minutes
            if task.status == "unscheduled":
                unscheduled_count += 1
        if scheduled_minutes != self.run.scheduled_minutes:
            raise ValueError("run scheduled minutes do not match tasks")
        if unscheduled_count != self.run.unscheduled_task_count:
            raise ValueError("run unscheduled count does not match tasks")
        for task in self.tasks:
            if not set(task.prerequisite_task_ids).issubset(task_ids):
                raise ValueError("task has an unknown prerequisite")
        for conflict in self.conflicts:
            conflict.validate()

    def to_dict(self) -> dict[str, Any]:
        self.validate()
        return {
            "run": self.run.to_dict(),
            "tasks": [task.to_dict() for task in self.tasks],
            "conflicts": [
                {
                    **asdict(conflict),
                    "alternatives": [asdict(item) for item in conflict.alternatives],
                }
                for conflict in self.conflicts
            ],
        }


def reject_sensitive_payload(value: object, label: str = "payload") -> None:
    """Reject credentials/private locators before audit payloads reach SQLite."""

    if isinstance(value, str):
        if _PRIVATE_LOCATOR_PATTERN.search(value):
            raise ValueError(f"{label} contains a private path or credential")
        return
    if isinstance(value, Mapping):
        for key, item in value.items():
            if isinstance(key, str) and _SENSITIVE_KEY_PATTERN.fullmatch(key.strip()):
                raise ValueError(f"{label} contains a credential field")
            reject_sensitive_payload(item, f"{label}.{key}")
        return
    if isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            reject_sensitive_payload(item, f"{label}[{index}]")
