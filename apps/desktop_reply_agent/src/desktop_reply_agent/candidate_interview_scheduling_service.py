from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone, tzinfo
from typing import Any, Iterable, Sequence
from uuid import uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .candidate_location_models import RecruitmentProcessPreference

from .candidate_interview_schedule_models import (
    CandidateInterviewConflict,
    CandidateInterviewEvent,
    CandidateLearningSchedule,
    CandidateLearningScheduleRun,
    CandidatePreparationBudget,
    CandidatePreparationWindow,
    CandidateScheduledLearningTask,
    InterviewConflictAlternative,
    PreparationBudgetRecommendation,
    PreparationTaskRequest,
    SCHEDULE_CREATORS,
    canonical_json,
    parse_aware_datetime,
    semantic_fingerprint,
    utc_now_iso,
)


CANDIDATE_SCHEDULING_POLICY_VERSION = "2.0"
_ACTIVE_EVENT_STATUSES = frozenset(
    {"pending_confirmation", "confirmed", "reschedule_requested"}
)
_TIME_PERIOD_BOUNDS = {
    "morning": (time(8, 0), time(12, 0)),
    "afternoon": (time(13, 0), time(18, 0)),
    "evening": (time(18, 0), time(23, 59)),
}
_FIXED_ZONE_OFFSETS = {
    "Asia/Shanghai": timezone(timedelta(hours=8), name="Asia/Shanghai"),
    "Asia/Chongqing": timezone(timedelta(hours=8), name="Asia/Chongqing"),
    "Asia/Hong_Kong": timezone(timedelta(hours=8), name="Asia/Hong_Kong"),
    "Asia/Singapore": timezone(timedelta(hours=8), name="Asia/Singapore"),
    "UTC": timezone.utc,
}


@dataclass(slots=True)
class _MergedTaskRequest:
    group_key: str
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
    prerequisite_skill_keys: list[str]
    estimated_minutes: int
    due_at: str
    role_value_score: int
    pass_probability_score: int
    request_ids: list[str]


def _ordered_unique(values: Iterable[str]) -> list[str]:
    return list(dict.fromkeys(value for value in values if value))


def _utc(value: str) -> datetime:
    return parse_aware_datetime(value, "datetime").astimezone(timezone.utc)


def _merge_intervals(
    intervals: Iterable[tuple[datetime, datetime]],
) -> list[tuple[datetime, datetime]]:
    ordered = sorted((start, end) for start, end in intervals if end > start)
    merged: list[tuple[datetime, datetime]] = []
    for start, end in ordered:
        if not merged or start > merged[-1][1]:
            merged.append((start, end))
            continue
        merged[-1] = (merged[-1][0], max(merged[-1][1], end))
    return merged


def _subtract_intervals(
    available: Sequence[tuple[datetime, datetime]],
    blocked: Sequence[tuple[datetime, datetime]],
) -> list[tuple[datetime, datetime]]:
    result = list(available)
    for block_start, block_end in _merge_intervals(blocked):
        next_result: list[tuple[datetime, datetime]] = []
        for start, end in result:
            if block_end <= start or block_start >= end:
                next_result.append((start, end))
                continue
            if block_start > start:
                next_result.append((start, min(block_start, end)))
            if block_end < end:
                next_result.append((max(block_end, start), end))
        result = next_result
    return _merge_intervals(result)


class CandidateInterviewSchedulingService:
    """Deterministic candidate-side conflict detection and learning scheduler.

    This service never sends messages, confirms calendar commitments, or marks
    learning mastery. It produces reviewable proposals bound to user budget
    snapshots; persistence and user-only completion are handled separately.
    """

    @staticmethod
    def _interview_zone(
        preference: RecruitmentProcessPreference,
    ) -> tzinfo | None:
        try:
            return ZoneInfo(preference.interview_timezone)
        except ZoneInfoNotFoundError:
            # Windows and isolated runtimes may not ship the optional tzdata
            # package.  Only named zones with a stable, non-DST offset are safe
            # to fall back; every stored event still carries an explicit offset.
            return _FIXED_ZONE_OFFSETS.get(preference.interview_timezone)

    @staticmethod
    def _attendance_allowed(
        attendance_mode: str,
        preference: RecruitmentProcessPreference,
    ) -> bool:
        if not preference.interview_modes:
            return True
        mapped = "onsite" if attendance_mode == "offline" else attendance_mode
        return mapped in preference.interview_modes

    @staticmethod
    def _event_local_date(
        event: CandidateInterviewEvent,
        zone: tzinfo,
    ) -> date:
        return _utc(event.starts_at).astimezone(zone).date()

    @staticmethod
    def _onsite_location_conflict(
        *,
        attendance_mode: str,
        location_address: str,
        local_day: date,
        events: Sequence[CandidateInterviewEvent],
        zone: tzinfo,
        preference: RecruitmentProcessPreference,
    ) -> bool:
        if (
            not preference.separate_onsite_locations_by_day
            or attendance_mode not in {"offline", "hybrid"}
        ):
            return False
        normalized_address = " ".join(location_address.casefold().split())
        for event in events:
            if event.confirmation_status not in _ACTIVE_EVENT_STATUSES:
                continue
            if event.attendance_mode not in {"offline", "hybrid"}:
                continue
            if CandidateInterviewSchedulingService._event_local_date(
                event, zone
            ) != local_day:
                continue
            existing_address = " ".join(
                event.location_address.casefold().split()
            )
            if not normalized_address or not existing_address:
                return True
            if normalized_address != existing_address:
                return True
        return False

    @staticmethod
    def _daily_event_count(
        events: Sequence[CandidateInterviewEvent],
        local_day: date,
        zone: tzinfo,
    ) -> int:
        return sum(
            1
            for event in events
            if event.confirmation_status in _ACTIVE_EVENT_STATUSES
            and CandidateInterviewSchedulingService._event_local_date(
                event, zone
            )
            == local_day
        )

    @staticmethod
    def _slot_conflicts(
        *,
        starts_at: datetime,
        ends_at: datetime,
        travel_buffer_before_minutes: int,
        travel_buffer_after_minutes: int,
        events: Sequence[CandidateInterviewEvent],
        preference: RecruitmentProcessPreference,
    ) -> bool:
        candidate_start = starts_at.astimezone(timezone.utc) - timedelta(
            minutes=(
                travel_buffer_before_minutes
                + preference.interview_minimum_gap_minutes
            )
        )
        candidate_end = ends_at.astimezone(timezone.utc) + timedelta(
            minutes=(
                travel_buffer_after_minutes
                + preference.interview_minimum_gap_minutes
            )
        )
        for event in events:
            if event.confirmation_status not in _ACTIVE_EVENT_STATUSES:
                continue
            existing_start = _utc(event.starts_at) - timedelta(
                minutes=event.travel_buffer_before_minutes
            )
            existing_end = _utc(event.ends_at) + timedelta(
                minutes=event.travel_buffer_after_minutes
            )
            if candidate_end > existing_start and candidate_start < existing_end:
                return True
        return False

    @staticmethod
    def _availability_candidates(
        *,
        preference: RecruitmentProcessPreference,
        zone: tzinfo,
        earliest: datetime,
        latest: datetime,
        duration_minutes: int,
        travel_buffer_before_minutes: int,
        travel_buffer_after_minutes: int,
    ) -> list[tuple[datetime, datetime, str]]:
        windows_by_weekday: dict[int, list[dict[str, object]]] = {}
        for window in preference.interview_availability_windows:
            windows_by_weekday.setdefault(int(window["weekday"]), []).append(window)
        result: list[tuple[datetime, datetime, str]] = []
        current_day = earliest.astimezone(zone).date()
        final_day = latest.astimezone(zone).date()
        while current_day <= final_day:
            for window in windows_by_weekday.get(current_day.isoweekday(), []):
                window_start = datetime.combine(
                    current_day,
                    time.fromisoformat(str(window["start_time"])),
                    tzinfo=zone,
                )
                window_end = datetime.combine(
                    current_day,
                    time.fromisoformat(str(window["end_time"])),
                    tzinfo=zone,
                )
                periods = list(preference.interview_preferred_time_periods)
                periods.extend(
                    value
                    for value in _TIME_PERIOD_BOUNDS
                    if value not in periods
                )
                for period in periods:
                    period_start, period_end = _TIME_PERIOD_BOUNDS[period]
                    candidate_start = max(
                        window_start,
                        datetime.combine(current_day, period_start, tzinfo=zone),
                        earliest.astimezone(zone),
                    )
                    candidate_limit = min(
                        window_end,
                        datetime.combine(current_day, period_end, tzinfo=zone),
                        latest.astimezone(zone),
                    )
                    while candidate_start < candidate_limit:
                        candidate_end = candidate_start + timedelta(
                            minutes=duration_minutes
                        )
                        effective_start = candidate_start - timedelta(
                            minutes=travel_buffer_before_minutes
                        )
                        effective_end = candidate_end + timedelta(
                            minutes=travel_buffer_after_minutes
                        )
                        if (
                            candidate_end <= candidate_limit
                            and effective_start >= window_start
                            and effective_end <= window_end
                        ):
                            result.append(
                                (candidate_start, candidate_end, period)
                            )
                        candidate_start += timedelta(minutes=30)
            current_day += timedelta(days=1)
        return list(dict.fromkeys(result))

    def propose_interview_slots(
        self,
        *,
        preference: RecruitmentProcessPreference,
        events: Sequence[CandidateInterviewEvent],
        earliest_at: str,
        latest_at: str,
        attendance_mode: str,
        location_address: str = "",
        duration_minutes: int = 0,
        travel_buffer_before_minutes: int = 0,
        travel_buffer_after_minutes: int = 0,
        maximum_slots: int = 3,
    ) -> dict[str, object]:
        """Return policy-bound local proposals without sending or confirming."""

        preference.validate()
        for event in events:
            event.validate()
        if attendance_mode not in {"online", "offline", "hybrid"}:
            raise ValueError("attendance_mode is invalid")
        if attendance_mode in {"offline", "hybrid"} and not location_address.strip():
            return {
                "canAutoSchedule": False,
                "requiresUser": True,
                "reason": "线下面试地址未知，无法计算可靠排期",
                "slots": [],
                "policyFingerprint": preference.fingerprint(),
                "externalCommitment": False,
            }
        if not preference.interview_auto_scheduling_enabled:
            return {
                "canAutoSchedule": False,
                "requiresUser": True,
                "reason": "用户尚未开启面试自动排期",
                "slots": [],
                "policyFingerprint": preference.fingerprint(),
                "externalCommitment": False,
            }
        if not self._attendance_allowed(attendance_mode, preference):
            return {
                "canAutoSchedule": False,
                "requiresUser": True,
                "reason": "面试形式超出用户预设范围",
                "slots": [],
                "policyFingerprint": preference.fingerprint(),
                "externalCommitment": False,
            }
        zone = self._interview_zone(preference)
        if zone is None:
            return {
                "canAutoSchedule": False,
                "requiresUser": True,
                "reason": "当前运行环境无法核验用户设置的面试时区",
                "slots": [],
                "policyFingerprint": preference.fingerprint(),
                "externalCommitment": False,
            }
        earliest = parse_aware_datetime(earliest_at, "earliest_at")
        latest = parse_aware_datetime(latest_at, "latest_at")
        if latest <= earliest or latest - earliest > timedelta(days=62):
            raise ValueError("interview search range must span at most 62 days")
        duration = duration_minutes or preference.interview_default_duration_minutes
        if type(duration) is not int or not 15 <= duration <= 480:
            raise ValueError("duration_minutes must be between 15 and 480")
        if type(maximum_slots) is not int or not 1 <= maximum_slots <= 20:
            raise ValueError("maximum_slots must be between 1 and 20")
        for label, value in (
            ("travel_buffer_before_minutes", travel_buffer_before_minutes),
            ("travel_buffer_after_minutes", travel_buffer_after_minutes),
        ):
            if type(value) is not int or not 0 <= value <= 1440:
                raise ValueError(f"{label} must be between 0 and 1440")
        raw_candidates = self._availability_candidates(
            preference=preference,
            zone=zone,
            earliest=earliest,
            latest=latest,
            duration_minutes=duration,
            travel_buffer_before_minutes=travel_buffer_before_minutes,
            travel_buffer_after_minutes=travel_buffer_after_minutes,
        )
        eligible: list[tuple[int, datetime, datetime, str]] = []
        for start, end, period in raw_candidates:
            local_day = start.astimezone(zone).date()
            day_count = self._daily_event_count(events, local_day, zone)
            if day_count >= preference.interview_max_per_day:
                continue
            if self._onsite_location_conflict(
                attendance_mode=attendance_mode,
                location_address=location_address,
                local_day=local_day,
                events=events,
                zone=zone,
                preference=preference,
            ):
                continue
            if self._slot_conflicts(
                starts_at=start,
                ends_at=end,
                travel_buffer_before_minutes=travel_buffer_before_minutes,
                travel_buffer_after_minutes=travel_buffer_after_minutes,
                events=events,
                preference=preference,
            ):
                continue
            eligible.append((day_count, start, end, period))
        eligible.sort(key=lambda item: (item[0], item[1], item[2]))
        slots = [
            {
                "startsAt": start.isoformat(),
                "endsAt": end.isoformat(),
                "timePeriod": period,
            }
            for _, start, end, period in eligible[:maximum_slots]
        ]
        return {
            "canAutoSchedule": bool(slots),
            "requiresUser": not slots,
            "reason": (
                "已按用户预设时间、现有面试、间隔和地点约束生成候选时段"
                if slots
                else "预设范围内没有无冲突时段"
            ),
            "slots": slots,
            "policyFingerprint": preference.fingerprint(),
            "externalCommitment": False,
        }

    def evaluate_auto_confirmation(
        self,
        *,
        event: CandidateInterviewEvent,
        preference: RecruitmentProcessPreference,
        existing_events: Sequence[CandidateInterviewEvent],
        expected_policy_fingerprint: str,
    ) -> dict[str, object]:
        """Check whether one HR proposal is covered by prior user policy."""

        event.validate()
        preference.validate()
        current_fingerprint = preference.fingerprint()
        blockers: list[str] = []
        if expected_policy_fingerprint != current_fingerprint:
            blockers.append("用户面试排期设置已经变化")
        if event.proposed_by != "hr" or event.confirmation_status != "pending_confirmation":
            blockers.append("当前事件不是待确认的招聘者面试提议")
        proposal = self.propose_interview_slots(
            preference=preference,
            events=[
                item for item in existing_events if item.event_id != event.event_id
            ],
            earliest_at=event.starts_at,
            latest_at=event.ends_at,
            attendance_mode=event.attendance_mode,
            location_address=event.location_address,
            duration_minutes=int(
                (_utc(event.ends_at) - _utc(event.starts_at)).total_seconds() // 60
            ),
            travel_buffer_before_minutes=event.travel_buffer_before_minutes,
            travel_buffer_after_minutes=event.travel_buffer_after_minutes,
            maximum_slots=1,
        )
        proposed_slots = proposal.get("slots", [])
        exact_match = bool(
            isinstance(proposed_slots, list)
            and proposed_slots
            and proposed_slots[0].get("startsAt") == event.starts_at
            and proposed_slots[0].get("endsAt") == event.ends_at
        )
        if not exact_match:
            blockers.append(str(proposal.get("reason", "面试时间不在授权范围内")))
        return {
            "canAutoConfirm": not blockers,
            "requiresUser": bool(blockers),
            "blockers": list(dict.fromkeys(blockers)),
            "eventId": event.event_id,
            "policyFingerprint": current_fingerprint,
            "externalCommitment": False,
        }

    def allocate_interview_requests(
        self,
        *,
        preference: RecruitmentProcessPreference,
        events: Sequence[CandidateInterviewEvent],
        requests: Sequence[dict[str, Any]],
    ) -> dict[str, object]:
        """Allocate several opportunities while spreading load across days."""

        if len(requests) > 50:
            raise ValueError("at most 50 interview requests may be allocated")
        reserved = list(events)
        assignments: list[dict[str, object]] = []
        for index, request in enumerate(requests):
            if not isinstance(request, dict):
                raise ValueError("interview allocation request must be an object")
            unknown = set(request) - {
                "requestId",
                "opportunityId",
                "companyName",
                "jobTitle",
                "roundName",
                "earliestAt",
                "latestAt",
                "attendanceMode",
                "locationAddress",
                "durationMinutes",
                "travelBufferBeforeMinutes",
                "travelBufferAfterMinutes",
            }
            if unknown:
                raise ValueError("interview allocation request contains unknown fields")
            request_id = " ".join(str(request.get("requestId", "")).split())
            opportunity_id = " ".join(
                str(request.get("opportunityId", "")).split()
            )
            company_name = " ".join(
                str(request.get("companyName", "")).split()
            )
            if not request_id or not opportunity_id or not company_name:
                raise ValueError("interview allocation request lacks an exact binding")
            proposal = self.propose_interview_slots(
                preference=preference,
                events=reserved,
                earliest_at=str(request.get("earliestAt", "")),
                latest_at=str(request.get("latestAt", "")),
                attendance_mode=str(request.get("attendanceMode", "online")),
                location_address=str(request.get("locationAddress", "")),
                duration_minutes=int(request.get("durationMinutes", 0) or 0),
                travel_buffer_before_minutes=int(
                    request.get("travelBufferBeforeMinutes", 0) or 0
                ),
                travel_buffer_after_minutes=int(
                    request.get("travelBufferAfterMinutes", 0) or 0
                ),
                maximum_slots=1,
            )
            slots = proposal.get("slots", [])
            if not isinstance(slots, list) or not slots:
                assignments.append(
                    {
                        "requestId": request_id,
                        "opportunityId": opportunity_id,
                        "status": "requires_user",
                        "reason": proposal.get("reason", "没有可用时段"),
                    }
                )
                continue
            slot = slots[0]
            assignment = {
                "requestId": request_id,
                "opportunityId": opportunity_id,
                "companyName": company_name,
                "status": "allocated",
                **slot,
            }
            assignments.append(assignment)
            attendance_mode = str(request.get("attendanceMode", "online"))
            starts_at = str(slot["startsAt"])
            ends_at = str(slot["endsAt"])
            synthetic_id = "proposal:" + semantic_fingerprint(
                {
                    "requestId": request_id,
                    "startsAt": starts_at,
                    "index": index,
                }
            )[:32]
            reserved.append(
                CandidateInterviewEvent(
                    event_id=synthetic_id,
                    opportunity_id=opportunity_id,
                    company_name=company_name,
                    job_title=(
                        " ".join(str(request.get("jobTitle", "")).split())
                        or "待确认岗位"
                    ),
                    round_name=(
                        " ".join(str(request.get("roundName", "")).split())
                        or "面试"
                    ),
                    event_type="interview",
                    attendance_mode=attendance_mode,
                    location_address=str(request.get("locationAddress", "")),
                    meeting_url=(
                        "https://local.invalid/pending-interview"
                        if attendance_mode in {"online", "hybrid"}
                        else ""
                    ),
                    starts_at=starts_at,
                    ends_at=ends_at,
                    timezone=preference.interview_timezone,
                    response_deadline_at=starts_at,
                    travel_buffer_before_minutes=int(
                        request.get("travelBufferBeforeMinutes", 0) or 0
                    ),
                    travel_buffer_after_minutes=int(
                        request.get("travelBufferAfterMinutes", 0) or 0
                    ),
                    confirmation_status="pending_confirmation",
                    proposed_by="system",
                    source_conversation_id="",
                    source_message_fingerprint=semantic_fingerprint(
                        {"requestId": request_id, "opportunityId": opportunity_id}
                    ),
                )
            )
        return {
            "assignments": assignments,
            "allAllocated": bool(assignments)
            and all(item["status"] == "allocated" for item in assignments),
            "policyFingerprint": preference.fingerprint(),
            "externalCommitment": False,
        }

    def recommend_budget(
        self,
        requests: Sequence[PreparationTaskRequest],
        *,
        available_day_count: int,
    ) -> PreparationBudgetRecommendation:
        if isinstance(available_day_count, bool) or available_day_count < 1:
            raise ValueError("available_day_count must be a positive integer")
        for request in requests:
            request.validate()
        merged = self._merge_requests(requests)
        total = sum(request.estimated_minutes for request in merged)
        daily = min(240, max(30, (total + available_day_count - 1) // available_day_count))
        recommendation = PreparationBudgetRecommendation(
            recommended_total_minutes=total,
            recommended_daily_max_minutes=daily,
            rationale=(
                f"Advisory estimate for {len(merged)} deduplicated tasks across "
                f"{available_day_count} available days; the user must save or edit it."
            ),
            advisory_only=True,
        )
        recommendation.validate()
        return recommendation

    def detect_conflicts(
        self, events: Sequence[CandidateInterviewEvent]
    ) -> list[CandidateInterviewConflict]:
        active: list[
            tuple[CandidateInterviewEvent, datetime, datetime, datetime, datetime]
        ] = []
        for event in events:
            event.validate()
            if event.confirmation_status not in _ACTIVE_EVENT_STATUSES:
                continue
            start = _utc(event.starts_at)
            end = _utc(event.ends_at)
            effective_start = start - timedelta(
                minutes=event.travel_buffer_before_minutes
            )
            effective_end = end + timedelta(
                minutes=event.travel_buffer_after_minutes
            )
            active.append((event, start, end, effective_start, effective_end))
        active.sort(key=lambda item: (item[3], item[4], item[0].event_id))
        conflicts: list[CandidateInterviewConflict] = []
        for first_index, first in enumerate(active):
            for second in active[first_index + 1 :]:
                if second[3] >= first[4]:
                    break
                overlap_start = max(first[3], second[3])
                overlap_end = min(first[4], second[4])
                if overlap_end <= overlap_start:
                    continue
                first_event, first_start, first_end, _, _ = first
                second_event, second_start, second_end, _, _ = second
                direct_overlap = min(first_end, second_end) > max(
                    first_start, second_start
                )
                pair = sorted([first_event.event_id, second_event.event_id])
                conflict_id = "conflict:" + semantic_fingerprint(
                    {
                        "events": pair,
                        "overlapStart": overlap_start.isoformat(),
                        "overlapEnd": overlap_end.isoformat(),
                    }
                )[:32]
                alternatives = [
                    InterviewConflictAlternative(
                        action="request_reschedule",
                        target_event_id=second_event.event_id,
                        explanation=(
                            f"Keep {first_event.company_name} {first_event.round_name}; "
                            f"prepare a reschedule request for {second_event.company_name}. "
                            "Nothing is sent until the user decides."
                        ),
                    ),
                    InterviewConflictAlternative(
                        action="request_reschedule",
                        target_event_id=first_event.event_id,
                        explanation=(
                            f"Keep {second_event.company_name} {second_event.round_name}; "
                            f"prepare a reschedule request for {first_event.company_name}. "
                            "Nothing is sent until the user decides."
                        ),
                    ),
                    InterviewConflictAlternative(
                        action="ask_user_to_choose",
                        target_event_id=first_event.event_id,
                        explanation=(
                            "Leave both events pending and ask the user to choose a priority; "
                            "do not make an HR commitment."
                        ),
                    ),
                ]
                conflict = CandidateInterviewConflict(
                    conflict_id=conflict_id,
                    first_event_id=first_event.event_id,
                    second_event_id=second_event.event_id,
                    overlap_start_at=overlap_start.isoformat(),
                    overlap_end_at=overlap_end.isoformat(),
                    includes_travel_buffer=not direct_overlap,
                    alternatives=alternatives,
                )
                conflict.validate()
                conflicts.append(conflict)
        return conflicts

    @staticmethod
    def _group_key(request: PreparationTaskRequest) -> str:
        if request.task_scope == "shared_skill":
            return ":".join(
                (request.task_scope, request.canonical_skill_key, request.task_type)
            )
        return ":".join(
            (
                request.task_scope,
                request.opportunity_id,
                request.canonical_skill_key,
                request.task_type,
            )
        )

    def _merge_requests(
        self, requests: Sequence[PreparationTaskRequest]
    ) -> list[_MergedTaskRequest]:
        grouped: dict[str, _MergedTaskRequest] = {}
        for request in requests:
            request.validate()
            group_key = self._group_key(request)
            current = grouped.get(group_key)
            if current is None:
                grouped[group_key] = _MergedTaskRequest(
                    group_key=group_key,
                    canonical_skill_key=request.canonical_skill_key,
                    task_type=request.task_type,
                    task_scope=request.task_scope,
                    title=request.title,
                    why_learn=request.why_learn,
                    opportunity_ids=[request.opportunity_id],
                    company_names=[request.company_name],
                    requirement_refs=list(request.requirement_refs),
                    possible_questions=list(request.possible_questions),
                    source_refs=list(request.source_refs),
                    mastery_evidence_refs=list(request.mastery_evidence_refs),
                    prerequisite_skill_keys=list(request.prerequisite_skill_keys),
                    estimated_minutes=request.estimated_minutes,
                    due_at=request.due_at,
                    role_value_score=request.role_value_score,
                    pass_probability_score=request.pass_probability_score,
                    request_ids=[request.request_id],
                )
                continue
            current.opportunity_ids = _ordered_unique(
                [*current.opportunity_ids, request.opportunity_id]
            )
            current.company_names = _ordered_unique(
                [*current.company_names, request.company_name]
            )
            current.requirement_refs = _ordered_unique(
                [*current.requirement_refs, *request.requirement_refs]
            )
            current.possible_questions = _ordered_unique(
                [*current.possible_questions, *request.possible_questions]
            )
            current.source_refs = _ordered_unique(
                [*current.source_refs, *request.source_refs]
            )
            current.mastery_evidence_refs = _ordered_unique(
                [*current.mastery_evidence_refs, *request.mastery_evidence_refs]
            )
            current.prerequisite_skill_keys = _ordered_unique(
                [*current.prerequisite_skill_keys, *request.prerequisite_skill_keys]
            )
            current.request_ids = _ordered_unique(
                [*current.request_ids, request.request_id]
            )
            current.estimated_minutes = max(
                current.estimated_minutes, request.estimated_minutes
            )
            if _utc(request.due_at) < _utc(current.due_at):
                current.due_at = request.due_at
            current.role_value_score = max(
                current.role_value_score, request.role_value_score
            )
            current.pass_probability_score = max(
                current.pass_probability_score, request.pass_probability_score
            )
        return list(grouped.values())

    @staticmethod
    def _event_blocks(
        events: Sequence[CandidateInterviewEvent],
    ) -> list[tuple[datetime, datetime]]:
        blocks: list[tuple[datetime, datetime]] = []
        for event in events:
            event.validate()
            if event.confirmation_status not in _ACTIVE_EVENT_STATUSES:
                continue
            blocks.append(
                (
                    _utc(event.starts_at)
                    - timedelta(minutes=event.travel_buffer_before_minutes),
                    _utc(event.ends_at)
                    + timedelta(minutes=event.travel_buffer_after_minutes),
                )
            )
        return blocks

    @staticmethod
    def _available_segments(
        windows: Sequence[CandidatePreparationWindow],
        events: Sequence[CandidateInterviewEvent],
    ) -> tuple[list[tuple[datetime, datetime]], list[tuple[datetime, datetime]]]:
        available: list[tuple[datetime, datetime]] = []
        blocked: list[tuple[datetime, datetime]] = []
        for window in windows:
            window.validate()
            interval = (_utc(window.starts_at), _utc(window.ends_at))
            if window.window_kind == "available":
                available.append(interval)
            else:
                blocked.append(interval)
        blocked.extend(CandidateInterviewSchedulingService._event_blocks(events))
        return _subtract_intervals(_merge_intervals(available), blocked), blocked

    @staticmethod
    def _find_slot(
        *,
        base_segments: Sequence[tuple[datetime, datetime]],
        occupied: Sequence[tuple[datetime, datetime]],
        duration_minutes: int,
        due_at: datetime,
        budget: CandidatePreparationBudget,
        daily_used: dict[str, int],
        windows: Sequence[CandidatePreparationWindow],
    ) -> tuple[datetime, datetime] | None:
        segments = _subtract_intervals(base_segments, occupied)
        duration = timedelta(minutes=duration_minutes)
        for start, end in segments:
            candidate_end = start + duration
            if candidate_end > end or candidate_end > due_at:
                continue
            local_timezone = CandidateInterviewSchedulingService._timezone_for_slot(
                start, windows
            )
            local_start = start.astimezone(local_timezone)
            local_end = candidate_end.astimezone(local_timezone)
            if local_start.date() != local_end.date():
                continue
            day_key = local_start.date().isoformat()
            if daily_used.get(day_key, 0) + duration_minutes > budget.daily_max_minutes:
                continue
            return start, candidate_end
        return None

    @staticmethod
    def _timezone_for_slot(
        instant: datetime,
        windows: Sequence[CandidatePreparationWindow],
    ) -> tzinfo:
        for window in windows:
            if window.window_kind != "available":
                continue
            if _utc(window.starts_at) <= instant < _utc(window.ends_at):
                offset = parse_aware_datetime(window.starts_at, "starts_at").tzinfo
                if offset is not None:
                    return offset
        return timezone.utc

    @staticmethod
    def _task_identifier(run_id: str, group_key: str) -> str:
        return "prep_task:" + semantic_fingerprint(
            {"runId": run_id, "groupKey": group_key}
        )[:32]

    @staticmethod
    def _priority_key(request: _MergedTaskRequest) -> tuple[datetime, int, int, int, str]:
        return (
            _utc(request.due_at),
            -request.role_value_score,
            -request.pass_probability_score,
            -len(request.opportunity_ids),
            request.group_key,
        )

    def generate_schedule(
        self,
        *,
        budget: CandidatePreparationBudget,
        windows: Sequence[CandidatePreparationWindow],
        events: Sequence[CandidateInterviewEvent],
        requests: Sequence[PreparationTaskRequest],
        created_by: str = "system",
        run_id: str = "",
        supersedes_run_id: str = "",
        previous_tasks: Sequence[CandidateScheduledLearningTask] = (),
        created_at: str | None = None,
    ) -> CandidateLearningSchedule:
        budget.validate()
        if created_by not in SCHEDULE_CREATORS:
            raise ValueError("schedule creator is invalid")
        timestamp = created_at or utc_now_iso()
        parse_aware_datetime(timestamp, "created_at")
        schedule_run_id = run_id or f"schedule_run:{uuid4().hex}"
        for window in windows:
            window.validate()
            if window.budget_id != budget.budget_id:
                raise ValueError("availability window belongs to another budget")
            if window.timezone != budget.timezone:
                raise ValueError("availability window timezone differs from budget")
        for event in events:
            event.validate()

        merged = self._merge_requests(requests)
        # A newly imported near-term interview tightens the preparation deadline
        # for every task bound to that opportunity. This is what makes replanning
        # react to calendar changes even when the underlying learning gaps did
        # not change.
        event_deadlines: dict[str, str] = {}
        for event in events:
            if event.confirmation_status not in _ACTIVE_EVENT_STATUSES:
                continue
            current = event_deadlines.get(event.opportunity_id)
            if current is None or _utc(event.starts_at) < _utc(current):
                event_deadlines[event.opportunity_id] = event.starts_at
        for request in merged:
            applicable = [
                event_deadlines[opportunity_id]
                for opportunity_id in request.opportunity_ids
                if opportunity_id in event_deadlines
            ]
            if applicable:
                earliest_event = min(applicable, key=_utc)
                if _utc(earliest_event) < _utc(request.due_at):
                    request.due_at = earliest_event
        task_id_by_group = {
            request.group_key: self._task_identifier(
                schedule_run_id, request.group_key
            )
            for request in merged
        }
        groups_by_skill: dict[str, list[str]] = {}
        for request in merged:
            groups_by_skill.setdefault(request.canonical_skill_key, []).append(
                request.group_key
            )
        dependencies: dict[str, set[str]] = {}
        for request in merged:
            dependencies[request.group_key] = {
                dependency_group
                for skill_key in request.prerequisite_skill_keys
                for dependency_group in groups_by_skill.get(skill_key, [])
                if dependency_group != request.group_key
            }

        previous_by_key: dict[tuple[str, str, str, tuple[str, ...]], CandidateScheduledLearningTask] = {}
        for previous in previous_tasks:
            previous.validate()
            key = (
                previous.canonical_skill_key,
                previous.task_type,
                previous.task_scope,
                tuple(sorted(previous.opportunity_ids))
                if previous.task_scope != "shared_skill"
                else (),
            )
            previous_by_key[key] = previous

        base_segments, static_blocks = self._available_segments(windows, events)
        occupied = list(static_blocks)
        daily_used: dict[str, int] = {}
        scheduled_total = 0
        task_by_group: dict[str, CandidateScheduledLearningTask] = {}
        pending = {request.group_key: request for request in merged}
        processed: set[str] = set()

        def create_task(
            request: _MergedTaskRequest,
            *,
            status: str,
            start: datetime | None,
            end: datetime | None,
            unscheduled_reason: str,
        ) -> CandidateScheduledLearningTask:
            key = (
                request.canonical_skill_key,
                request.task_type,
                request.task_scope,
                tuple(sorted(request.opportunity_ids))
                if request.task_scope != "shared_skill"
                else (),
            )
            previous = previous_by_key.get(key)
            reuse_count = len(set(request.opportunity_ids))
            explanation = (
                f"deadline={request.due_at}; roleValue={request.role_value_score}; "
                f"passProbability={request.pass_probability_score}; "
                f"sharedAcross={reuse_count}; prerequisites="
                f"{len(dependencies[request.group_key])}"
            )
            task = CandidateScheduledLearningTask(
                task_id=task_id_by_group[request.group_key],
                schedule_run_id=schedule_run_id,
                canonical_skill_key=request.canonical_skill_key,
                task_type=request.task_type,
                task_scope=request.task_scope,
                title=request.title,
                why_learn=request.why_learn,
                opportunity_ids=sorted(set(request.opportunity_ids)),
                company_names=sorted(set(request.company_names)),
                requirement_refs=_ordered_unique(request.requirement_refs),
                possible_questions=_ordered_unique(request.possible_questions),
                source_refs=_ordered_unique(request.source_refs),
                mastery_evidence_refs=_ordered_unique(
                    request.mastery_evidence_refs
                ),
                prerequisite_task_ids=sorted(
                    task_id_by_group[group_key]
                    for group_key in dependencies[request.group_key]
                ),
                estimated_minutes=request.estimated_minutes,
                due_at=request.due_at,
                scheduled_start_at=(
                    start.astimezone(self._timezone_for_slot(start, windows)).isoformat()
                    if start
                    else ""
                ),
                scheduled_end_at=(
                    end.astimezone(self._timezone_for_slot(start, windows)).isoformat()
                    if end and start
                    else ""
                ),
                status=status,
                unscheduled_reason=unscheduled_reason,
                role_value_score=request.role_value_score,
                pass_probability_score=request.pass_probability_score,
                skill_reuse_count=reuse_count,
                priority_explanation=explanation,
                reused_from_task_id=previous.task_id if previous else "",
                revision=1,
                created_by=created_by,
                created_at=timestamp,
                updated_at=timestamp,
            )
            task.validate()
            return task

        while pending:
            ready = [
                request
                for group_key, request in pending.items()
                if dependencies[group_key].issubset(processed)
            ]
            if not ready:
                for group_key in sorted(pending):
                    request = pending[group_key]
                    task_by_group[group_key] = create_task(
                        request,
                        status="unscheduled",
                        start=None,
                        end=None,
                        unscheduled_reason="dependency_cycle",
                    )
                    processed.add(group_key)
                pending.clear()
                break
            request = min(ready, key=self._priority_key)
            group_key = request.group_key
            failed_dependencies = [
                dependency
                for dependency in dependencies[group_key]
                if task_by_group[dependency].status == "unscheduled"
            ]
            if failed_dependencies:
                task = create_task(
                    request,
                    status="unscheduled",
                    start=None,
                    end=None,
                    unscheduled_reason="blocked_by_unscheduled_prerequisite",
                )
            elif scheduled_total + request.estimated_minutes > budget.total_minutes:
                task = create_task(
                    request,
                    status="unscheduled",
                    start=None,
                    end=None,
                    unscheduled_reason="total_budget_exhausted",
                )
            else:
                slot = self._find_slot(
                    base_segments=base_segments,
                    occupied=occupied,
                    duration_minutes=request.estimated_minutes,
                    due_at=_utc(request.due_at),
                    budget=budget,
                    daily_used=daily_used,
                    windows=windows,
                )
                if slot is None:
                    task = create_task(
                        request,
                        status="unscheduled",
                        start=None,
                        end=None,
                        unscheduled_reason="no_available_slot_before_deadline",
                    )
                else:
                    start, end = slot
                    task = create_task(
                        request,
                        status="scheduled",
                        start=start,
                        end=end,
                        unscheduled_reason="",
                    )
                    scheduled_total += request.estimated_minutes
                    local_day = start.astimezone(
                        self._timezone_for_slot(start, windows)
                    ).date().isoformat()
                    daily_used[local_day] = (
                        daily_used.get(local_day, 0) + request.estimated_minutes
                    )
                    break_delta = timedelta(minutes=budget.minimum_break_minutes)
                    occupied.append((start - break_delta, end + break_delta))
            task_by_group[group_key] = task
            processed.add(group_key)
            del pending[group_key]

        tasks = list(task_by_group.values())
        tasks.sort(
            key=lambda task: (
                task.status == "unscheduled",
                task.scheduled_start_at or task.due_at,
                task.task_id,
            )
        )
        input_payload = {
            "budget": budget.to_dict(),
            "windows": [window.to_dict() for window in windows],
            "events": [event.to_dict() for event in events],
            "requests": [request.to_dict() for request in requests],
            "policyVersion": CANDIDATE_SCHEDULING_POLICY_VERSION,
            "supersedesRunId": supersedes_run_id,
        }
        # Canonicalization is intentionally explicit for stable audit/replanning.
        canonical_json(input_payload)
        run = CandidateLearningScheduleRun(
            run_id=schedule_run_id,
            budget_id=budget.budget_id,
            supersedes_run_id=supersedes_run_id,
            input_fingerprint=semantic_fingerprint(input_payload),
            policy_version=CANDIDATE_SCHEDULING_POLICY_VERSION,
            total_budget_minutes=budget.total_minutes,
            scheduled_minutes=scheduled_total,
            unscheduled_task_count=sum(
                task.status == "unscheduled" for task in tasks
            ),
            created_by=created_by,
            created_at=timestamp,
        )
        conflicts = self.detect_conflicts(events)
        schedule = CandidateLearningSchedule(run=run, tasks=tasks, conflicts=conflicts)
        schedule.validate()
        return schedule
