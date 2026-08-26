from __future__ import annotations

from pathlib import Path

from desktop_reply_agent.candidate_interview_reply_commitment import (
    CandidateInterviewReplyCommitmentService,
)
from desktop_reply_agent.candidate_interview_schedule_models import (
    CandidateInterviewEvent,
    semantic_fingerprint,
)
from desktop_reply_agent.candidate_interview_schedule_repository import (
    CandidateInterviewScheduleRepository,
)
from desktop_reply_agent.candidate_location_models import (
    RecruitmentProcessPreference,
)
from desktop_reply_agent.candidate_location_repository import (
    CandidateLocationRepository,
)
from desktop_reply_agent.career_models import JobOpportunity
from desktop_reply_agent.career_store import CareerRepository


def _setup(tmp_path: Path):  # type: ignore[no-untyped-def]
    career = CareerRepository(tmp_path / "career.sqlite3")
    career.upsert_opportunity(
        JobOpportunity(
            "job-interview",
            company_name="甲公司",
            job_title="AI工程师",
            source_url="https://www.zhipin.com/job_detail/interview.html",
        )
    )
    locations = CandidateLocationRepository(career)
    preference = locations.save_recruitment_process_preference(
        RecruitmentProcessPreference(
            interview_modes=["online", "onsite"],
            interview_auto_scheduling_enabled=True,
            interview_timezone="Asia/Shanghai",
            interview_availability_windows=[
                {"weekday": day, "startTime": "08:00", "endTime": "22:00"}
                for day in range(1, 6)
            ],
            interview_preferred_time_periods=["morning", "afternoon"],
            interview_default_duration_minutes=60,
            interview_minimum_gap_minutes=120,
            interview_max_per_day=1,
            separate_onsite_locations_by_day=True,
            actor="user",
            source="local_api",
        )
    )
    schedules = CandidateInterviewScheduleRepository(career.path)
    fingerprint = semantic_fingerprint({"message": "周一下午两点线上面试"})
    event = CandidateInterviewEvent(
        event_id="event:job-interview",
        opportunity_id="job-interview",
        company_name="甲公司",
        job_title="AI工程师",
        round_name="初试",
        event_type="interview",
        attendance_mode="online",
        location_address="",
        meeting_url="https://meet.example.com/interview",
        starts_at="2026-08-17T14:00:00+08:00",
        ends_at="2026-08-17T15:00:00+08:00",
        timezone="Asia/Shanghai",
        response_deadline_at="2026-08-16T18:00:00+08:00",
        travel_buffer_before_minutes=0,
        travel_buffer_after_minutes=0,
        confirmation_status="pending_confirmation",
        proposed_by="hr",
        source_conversation_id="conversation:job-interview",
        source_message_fingerprint=fingerprint,
    )
    schedules.create_interview_event(event)
    service = CandidateInterviewReplyCommitmentService(
        tmp_path / "candidate_interview_reply_commitments.sqlite3",
        schedule_repository=schedules,
        location_repository=locations,
    )
    return service, schedules, preference, fingerprint


def test_saved_user_policy_drives_reply_and_calendar_atomic_saga(
    tmp_path: Path,
) -> None:
    service, schedules, preference, fingerprint = _setup(tmp_path)

    prepared = service.prepare_schedule_reply(
        reply_id="reply-interview",
        opportunity_id="job-interview",
        conversation_id="conversation:job-interview",
        message_fingerprint=fingerprint,
    )

    assert prepared["ready"] is True
    assert prepared["policyFingerprint"] == preference.fingerprint()
    assert prepared["replyText"] == "好的，8月17日下午2点可以，我会准时参加线上面试。"
    assert service.revalidate_before_send("reply-interview")["allowed"] is True

    reconciled = service.reconcile_after_platform_confirmation(
        "reply-interview",
        platform_confirmation_ref="boss-confirmation-1",
    )

    assert reconciled["calendarRecorded"] is True
    event = schedules.get_interview_event("event:job-interview")
    assert event is not None
    assert event.confirmation_status == "confirmed"
    assert event.confirmed_by == "user"
    assert event.revision == 2


def test_policy_change_blocks_before_external_send(tmp_path: Path) -> None:
    service, _schedules, preference, fingerprint = _setup(tmp_path)
    service.prepare_schedule_reply(
        reply_id="reply-interview",
        opportunity_id="job-interview",
        conversation_id="conversation:job-interview",
        message_fingerprint=fingerprint,
    )
    service.location_repository.save_recruitment_process_preference(
        RecruitmentProcessPreference(
            interview_modes=["online"],
            interview_auto_scheduling_enabled=False,
            actor="user",
            source="local_api",
        ),
        expected_version=preference.version,
        expected_fingerprint=preference.fingerprint(),
    )

    decision = service.revalidate_before_send("reply-interview")

    assert decision["applicable"] is True
    assert decision["allowed"] is False
    assert decision["blocker"] == "interview_policy_or_calendar_changed"

