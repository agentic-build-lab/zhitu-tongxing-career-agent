from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from pathlib import Path
import sqlite3

import pytest

from desktop_reply_agent.candidate_interview_schedule_models import (
    PREPARATION_TASK_TYPES,
    CandidateInterviewEvent,
    CandidateMasteryEvidence,
    CandidatePreparationBudget,
    CandidatePreparationWindow,
    CandidateScheduleAuthorizationError,
    PreparationTaskRequest,
    semantic_fingerprint,
)
from desktop_reply_agent.candidate_interview_schedule_repository import (
    CandidateInterviewScheduleRepository,
)
from desktop_reply_agent.candidate_location_models import (
    RecruitmentProcessPreference,
)
from desktop_reply_agent.candidate_interview_schedule_schema import (
    apply_candidate_interview_schedule_schema_v20,
    rollback_candidate_interview_schedule_schema_v20,
    verify_candidate_interview_schedule_schema,
)
from desktop_reply_agent.candidate_interview_scheduling_service import (
    CandidateInterviewSchedulingService,
)
from desktop_reply_agent.career_store import CareerRepository


NOW = "2026-08-01T08:00:00+08:00"


def _create_v19_database(path: Path) -> None:
    with sqlite3.connect(path) as connection:
        connection.executescript(
            """
            PRAGMA foreign_keys = ON;
            CREATE TABLE schema_migrations (
                version INTEGER PRIMARY KEY,
                migration_name TEXT NOT NULL,
                applied_at TEXT NOT NULL
            );
            INSERT INTO schema_migrations(version, migration_name, applied_at)
            VALUES (19, 'candidate_communication_center', '2026-08-01T00:00:00Z');
            CREATE TABLE job_opportunities (
                opportunity_id TEXT PRIMARY KEY,
                company_name TEXT NOT NULL,
                job_title TEXT NOT NULL,
                status TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            INSERT INTO job_opportunities VALUES
                ('opp:a', 'Alpha', 'AI Product Manager', 'active', '{}',
                 '2026-08-01T00:00:00Z', '2026-08-01T00:00:00Z'),
                ('opp:b', 'Beta', 'AI Product Manager', 'active', '{}',
                 '2026-08-01T00:00:00Z', '2026-08-01T00:00:00Z'),
                ('opp:c', 'Gamma', 'Backend Engineer', 'active', '{}',
                 '2026-08-01T00:00:00Z', '2026-08-01T00:00:00Z');
            PRAGMA user_version = 19;
            """
        )
        apply_candidate_interview_schedule_schema_v20(connection)


@pytest.fixture()
def schedule_database(
    tmp_path: Path,
) -> tuple[Path, CandidateInterviewScheduleRepository]:
    path = tmp_path / "candidate_schedule.sqlite3"
    _create_v19_database(path)
    repository = CandidateInterviewScheduleRepository(path)
    repository.verify_schema()
    return path, repository


def test_v20_repository_remains_available_in_current_v21_database(
    tmp_path: Path,
) -> None:
    path = tmp_path / "candidate_schedule_current.sqlite3"
    career_repository = CareerRepository(path)

    schedule_repository = CandidateInterviewScheduleRepository(path)
    schedule_repository.verify_schema()

    integrity = career_repository.integrity_report()
    assert integrity["schemaVersion"] == 21
    assert integrity["healthy"] is True


def _event(
    event_id: str,
    opportunity_id: str,
    *,
    company_name: str,
    starts_at: str,
    ends_at: str,
    before: int = 0,
    after: int = 0,
) -> CandidateInterviewEvent:
    return CandidateInterviewEvent(
        event_id=event_id,
        opportunity_id=opportunity_id,
        company_name=company_name,
        job_title="AI Product Manager",
        round_name="Second round",
        event_type="interview",
        attendance_mode="online",
        location_address="",
        meeting_url="https://meet.example.com/interview",
        starts_at=starts_at,
        ends_at=ends_at,
        timezone="Asia/Shanghai",
        response_deadline_at="2026-08-02T18:00:00+08:00",
        travel_buffer_before_minutes=before,
        travel_buffer_after_minutes=after,
        confirmation_status="pending_confirmation",
        proposed_by="hr",
        source_conversation_id=f"conversation:{event_id}",
        source_message_fingerprint=semantic_fingerprint(
            {"eventId": event_id, "startsAt": starts_at}
        ),
        created_at=NOW,
        updated_at=NOW,
    )


def _budget(
    *,
    total_minutes: int = 360,
    daily_max_minutes: int = 180,
    budget_id: str = "budget:one",
    supersedes_budget_id: str = "",
) -> CandidatePreparationBudget:
    return CandidatePreparationBudget(
        budget_id=budget_id,
        profile_id="profile:primary",
        period_start="2026-08-02",
        period_end="2026-08-06",
        timezone="Asia/Shanghai",
        total_minutes=total_minutes,
        daily_max_minutes=daily_max_minutes,
        minimum_break_minutes=15,
        supersedes_budget_id=supersedes_budget_id,
        created_at=NOW,
    )


def _windows(budget_id: str = "budget:one") -> list[CandidatePreparationWindow]:
    windows: list[CandidatePreparationWindow] = []
    for day in range(2, 7):
        windows.append(
            CandidatePreparationWindow(
                window_id=f"window:{day}:available",
                budget_id=budget_id,
                window_kind="available",
                starts_at=f"2026-08-{day:02d}T09:00:00+08:00",
                ends_at=f"2026-08-{day:02d}T18:00:00+08:00",
                timezone="Asia/Shanghai",
                created_at=NOW,
            )
        )
        windows.append(
            CandidatePreparationWindow(
                window_id=f"window:{day}:rest",
                budget_id=budget_id,
                window_kind="rest",
                starts_at=f"2026-08-{day:02d}T12:00:00+08:00",
                ends_at=f"2026-08-{day:02d}T13:00:00+08:00",
                timezone="Asia/Shanghai",
                note="Lunch break",
                created_at=NOW,
            )
        )
    return windows


def _auto_schedule_preference(
    *,
    max_per_day: int = 1,
    minimum_gap_minutes: int = 120,
) -> RecruitmentProcessPreference:
    return RecruitmentProcessPreference(
        interview_modes=["online", "onsite", "hybrid"],
        interview_auto_scheduling_enabled=True,
        interview_timezone="Asia/Shanghai",
        interview_availability_windows=[
            {"weekday": day, "startTime": "08:00", "endTime": "22:00"}
            for day in range(1, 6)
        ],
        interview_preferred_time_periods=["morning", "afternoon"],
        interview_default_duration_minutes=60,
        interview_minimum_gap_minutes=minimum_gap_minutes,
        interview_max_per_day=max_per_day,
        separate_onsite_locations_by_day=True,
        actor="user",
        source="local_api",
    )


def _request(
    request_id: str,
    opportunity_id: str,
    *,
    company_name: str,
    skill: str,
    task_type: str = "concept_explanation",
    scope: str = "job_specific",
    minutes: int = 60,
    due_at: str = "2026-08-05T18:00:00+08:00",
    value: int = 70,
    probability: int = 60,
    prerequisites: list[str] | None = None,
) -> PreparationTaskRequest:
    return PreparationTaskRequest(
        request_id=request_id,
        opportunity_id=opportunity_id,
        company_name=company_name,
        canonical_skill_key=skill,
        task_type=task_type,
        task_scope=scope,
        title=f"Prepare {skill}",
        why_learn=f"{skill} is required for the upcoming interview.",
        requirement_refs=[f"requirement:{request_id}"],
        possible_questions=[f"How would you apply {skill}?"],
        source_refs=["https://docs.example.com/reference"],
        mastery_evidence_refs=[],
        prerequisite_skill_keys=prerequisites or [],
        estimated_minutes=minutes,
        due_at=due_at,
        role_value_score=value,
        pass_probability_score=probability,
    )


def test_v20_migration_requires_exact_v19_and_rolls_back_only_to_v19(
    tmp_path: Path,
) -> None:
    path = tmp_path / "migration.sqlite3"
    with sqlite3.connect(path) as connection:
        connection.executescript(
            """
            CREATE TABLE schema_migrations (
                version INTEGER PRIMARY KEY,
                migration_name TEXT NOT NULL,
                applied_at TEXT NOT NULL
            );
            CREATE TABLE job_opportunities (
                opportunity_id TEXT PRIMARY KEY,
                company_name TEXT NOT NULL,
                job_title TEXT NOT NULL,
                status TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            PRAGMA user_version = 18;
            """
        )
        with pytest.raises(RuntimeError, match="exactly 19"):
            apply_candidate_interview_schedule_schema_v20(connection)
        connection.execute("PRAGMA user_version = 19")
        apply_candidate_interview_schedule_schema_v20(connection)
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 20
        verify_candidate_interview_schedule_schema(connection)
        apply_candidate_interview_schedule_schema_v20(connection)
        connection.execute(
            "UPDATE schema_migrations SET migration_name = 'other' WHERE version = 20"
        )
        with pytest.raises(RuntimeError, match="different or incomplete"):
            apply_candidate_interview_schedule_schema_v20(connection)
        connection.execute(
            """
            UPDATE schema_migrations
            SET migration_name =
                'candidate_interview_calendar_budget_and_adaptive_learning_schedule'
            WHERE version = 20
            """
        )
        with pytest.raises(PermissionError):
            rollback_candidate_interview_schedule_schema_v20(connection)
        rollback_candidate_interview_schedule_schema_v20(
            connection, allow_data_loss=True
        )
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 19
        assert connection.execute(
            """
            SELECT COUNT(*) FROM sqlite_master
            WHERE type = 'table' AND name LIKE 'candidate_%'
            """
        ).fetchone()[0] == 0


def test_hr_proposal_stays_pending_and_only_user_can_confirm(
    schedule_database: tuple[Path, CandidateInterviewScheduleRepository],
) -> None:
    _, repository = schedule_database
    event = repository.create_interview_event(
        _event(
            "event:alpha",
            "opp:a",
            company_name="Alpha",
            starts_at="2026-08-04T10:00:00+08:00",
            ends_at="2026-08-04T11:00:00+08:00",
        )
    )
    assert event.confirmation_status == "pending_confirmation"
    with pytest.raises(CandidateScheduleAuthorizationError):
        repository.confirm_interview_event(
            event.event_id,
            expected_revision=1,
            actor="codex",
        )
    assert repository.get_interview_event(event.event_id).confirmation_status == (
        "pending_confirmation"
    )
    confirmed = repository.confirm_interview_event(
        event.event_id,
        expected_revision=1,
        actor="user",
        confirmed_at="2026-08-01T09:00:00+08:00",
    )
    assert confirmed.confirmation_status == "confirmed"
    assert confirmed.confirmed_by == "user"
    assert confirmed.revision == 2


def test_database_rejects_hr_created_confirmed_commitment(
    schedule_database: tuple[Path, CandidateInterviewScheduleRepository],
) -> None:
    path, _ = schedule_database
    event = _event(
        "event:unsafe",
        "opp:a",
        company_name="Alpha",
        starts_at="2026-08-04T10:00:00+08:00",
        ends_at="2026-08-04T11:00:00+08:00",
    )
    with sqlite3.connect(path) as connection, pytest.raises(sqlite3.IntegrityError):
        connection.execute(
            """
            INSERT INTO candidate_interview_events(
                event_id, opportunity_id, company_name, job_title, round_name,
                event_type, attendance_mode, location_address, meeting_url,
                starts_at, ends_at, timezone, response_deadline_at,
                travel_buffer_before_minutes, travel_buffer_after_minutes,
                confirmation_status, proposed_by, source_conversation_id,
                source_message_fingerprint, revision, confirmed_by,
                confirmed_at, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1,
                      'user', ?, ?, ?)
            """,
            (
                event.event_id,
                event.opportunity_id,
                event.company_name,
                event.job_title,
                event.round_name,
                event.event_type,
                event.attendance_mode,
                event.location_address,
                event.meeting_url,
                event.starts_at,
                event.ends_at,
                event.timezone,
                event.response_deadline_at,
                event.travel_buffer_before_minutes,
                event.travel_buffer_after_minutes,
                "confirmed",
                "hr",
                event.source_conversation_id,
                event.source_message_fingerprint,
                NOW,
                NOW,
                NOW,
            ),
        )


def test_two_conflicting_interviews_return_non_committing_alternatives() -> None:
    service = CandidateInterviewSchedulingService()
    first = _event(
        "event:first",
        "opp:a",
        company_name="Alpha",
        starts_at="2026-08-04T10:00:00+08:00",
        ends_at="2026-08-04T11:00:00+08:00",
        after=45,
    )
    second = _event(
        "event:second",
        "opp:b",
        company_name="Beta",
        starts_at="2026-08-04T11:30:00+08:00",
        ends_at="2026-08-04T12:30:00+08:00",
        before=15,
    )
    conflicts = service.detect_conflicts([first, second])
    assert len(conflicts) == 1
    assert conflicts[0].includes_travel_buffer is True
    assert {item.target_event_id for item in conflicts[0].alternatives} == {
        first.event_id,
        second.event_id,
    }
    assert all(item.requires_user_confirmation for item in conflicts[0].alternatives)
    assert all(not item.external_commitment for item in conflicts[0].alternatives)
    assert first.confirmation_status == second.confirmation_status == (
        "pending_confirmation"
    )


def test_user_weekly_policy_spreads_three_interviews_across_days() -> None:
    service = CandidateInterviewSchedulingService()
    preference = _auto_schedule_preference(max_per_day=1)
    requests = [
        {
            "requestId": f"request:{index}",
            "opportunityId": f"opp:{index}",
            "companyName": f"Company {index}",
            "jobTitle": "AI Engineer",
            "earliestAt": "2026-08-17T08:00:00+08:00",
            "latestAt": "2026-08-21T22:00:00+08:00",
            "attendanceMode": "online",
            "durationMinutes": 60,
        }
        for index in range(1, 4)
    ]

    result = service.allocate_interview_requests(
        preference=preference,
        events=[],
        requests=requests,
    )

    assert result["allAllocated"] is True
    assert [
        datetime.fromisoformat(item["startsAt"]).date().isoformat()
        for item in result["assignments"]
    ] == ["2026-08-17", "2026-08-18", "2026-08-19"]
    assert all(item["timePeriod"] == "morning" for item in result["assignments"])
    assert result["externalCommitment"] is False


def test_same_day_allocator_uses_afternoon_after_morning_commitment() -> None:
    service = CandidateInterviewSchedulingService()
    preference = _auto_schedule_preference(
        max_per_day=2,
        minimum_gap_minutes=120,
    )
    morning = _event(
        "event:morning",
        "opp:a",
        company_name="Alpha",
        starts_at="2026-08-17T08:00:00+08:00",
        ends_at="2026-08-17T11:00:00+08:00",
    )

    proposal = service.propose_interview_slots(
        preference=preference,
        events=[morning],
        earliest_at="2026-08-17T08:00:00+08:00",
        latest_at="2026-08-17T22:00:00+08:00",
        attendance_mode="online",
        duration_minutes=60,
        maximum_slots=1,
    )

    assert proposal["canAutoSchedule"] is True
    assert proposal["slots"][0]["startsAt"] == "2026-08-17T13:00:00+08:00"
    assert proposal["slots"][0]["timePeriod"] == "afternoon"


def test_different_onsite_locations_are_separated_by_day() -> None:
    service = CandidateInterviewSchedulingService()
    preference = _auto_schedule_preference(max_per_day=2)
    first = CandidateInterviewEvent(
        **{
            **_event(
                "event:onsite-a",
                "opp:a",
                company_name="Alpha",
                starts_at="2026-08-17T09:00:00+08:00",
                ends_at="2026-08-17T10:00:00+08:00",
            ).to_dict(),
            "attendance_mode": "offline",
            "location_address": "北京市海淀区A园区",
            "meeting_url": "",
        }
    )

    proposal = service.propose_interview_slots(
        preference=preference,
        events=[first],
        earliest_at="2026-08-17T08:00:00+08:00",
        latest_at="2026-08-18T22:00:00+08:00",
        attendance_mode="offline",
        location_address="北京市朝阳区B园区",
        duration_minutes=60,
        travel_buffer_before_minutes=60,
        travel_buffer_after_minutes=60,
        maximum_slots=1,
    )

    assert proposal["canAutoSchedule"] is True
    assert proposal["slots"][0]["startsAt"].startswith("2026-08-18T")


def test_hr_time_can_auto_confirm_only_inside_unchanged_user_policy() -> None:
    service = CandidateInterviewSchedulingService()
    preference = _auto_schedule_preference()
    event = _event(
        "event:policy-covered",
        "opp:a",
        company_name="Alpha",
        starts_at="2026-08-17T10:00:00+08:00",
        ends_at="2026-08-17T11:00:00+08:00",
    )

    decision = service.evaluate_auto_confirmation(
        event=event,
        preference=preference,
        existing_events=[],
        expected_policy_fingerprint=preference.fingerprint(),
    )
    stale = service.evaluate_auto_confirmation(
        event=event,
        preference=preference,
        existing_events=[],
        expected_policy_fingerprint="0" * 64,
    )

    assert decision["canAutoConfirm"] is True
    assert decision["externalCommitment"] is False
    assert stale["canAutoConfirm"] is False
    assert stale["requiresUser"] is True


def test_schedule_respects_total_daily_break_and_unavailable_budget() -> None:
    service = CandidateInterviewSchedulingService()
    budget = _budget(total_minutes=150, daily_max_minutes=90)
    requests = [
        _request("a", "opp:a", company_name="Alpha", skill="rag", minutes=60),
        _request("b", "opp:b", company_name="Beta", skill="sql", minutes=60),
        _request("c", "opp:c", company_name="Gamma", skill="python", minutes=60),
    ]
    schedule = service.generate_schedule(
        budget=budget,
        windows=_windows(),
        events=[],
        requests=requests,
        run_id="schedule_run:budget",
        created_at=NOW,
    )
    assert schedule.run.scheduled_minutes == 120
    assert schedule.run.scheduled_minutes <= budget.total_minutes
    assert schedule.run.unscheduled_task_count == 1
    daily_minutes: dict[str, int] = defaultdict(int)
    for task in schedule.tasks:
        assert task.why_learn
        assert task.requirement_refs
        assert task.possible_questions
        assert task.source_refs
        if task.status == "scheduled":
            start = datetime.fromisoformat(task.scheduled_start_at)
            end = datetime.fromisoformat(task.scheduled_end_at)
            daily_minutes[start.date().isoformat()] += task.estimated_minutes
            assert not (start.hour < 13 and end.hour > 12)
    assert all(minutes <= budget.daily_max_minutes for minutes in daily_minutes.values())


def test_shared_skill_is_deduplicated_across_companies_with_specific_supplements() -> None:
    service = CandidateInterviewSchedulingService()
    requests = [
        _request(
            "shared-a",
            "opp:a",
            company_name="Alpha",
            skill="retrieval_augmented_generation",
            scope="shared_skill",
            minutes=45,
        ),
        _request(
            "shared-b",
            "opp:b",
            company_name="Beta",
            skill="retrieval_augmented_generation",
            scope="shared_skill",
            minutes=60,
        ),
        _request(
            "scenario-a",
            "opp:a",
            company_name="Alpha",
            skill="alpha_support_scenario",
            task_type="company_scenario",
            scope="company_specific",
            minutes=30,
        ),
        _request(
            "scenario-b",
            "opp:b",
            company_name="Beta",
            skill="beta_support_scenario",
            task_type="company_scenario",
            scope="company_specific",
            minutes=30,
        ),
    ]
    schedule = service.generate_schedule(
        budget=_budget(total_minutes=300, daily_max_minutes=180),
        windows=_windows(),
        events=[],
        requests=requests,
        run_id="schedule_run:reuse",
        created_at=NOW,
    )
    shared = [task for task in schedule.tasks if task.task_scope == "shared_skill"]
    assert len(shared) == 1
    assert shared[0].estimated_minutes == 60
    assert shared[0].opportunity_ids == ["opp:a", "opp:b"]
    assert shared[0].skill_reuse_count == 2
    assert len([task for task in schedule.tasks if task.task_scope == "company_specific"]) == 2


def test_all_nine_learning_content_types_are_supported() -> None:
    service = CandidateInterviewSchedulingService()
    requests = [
        _request(
            f"request-{index}",
            "opp:a",
            company_name="Alpha",
            skill=f"skill_{index}",
            task_type=task_type,
            minutes=20,
            due_at="2026-08-06T18:00:00+08:00",
        )
        for index, task_type in enumerate(sorted(PREPARATION_TASK_TYPES))
    ]
    schedule = service.generate_schedule(
        budget=_budget(total_minutes=500, daily_max_minutes=240),
        windows=_windows(),
        events=[],
        requests=requests,
        run_id="schedule_run:types",
        created_at=NOW,
    )
    assert {task.task_type for task in schedule.tasks} == PREPARATION_TASK_TYPES


def test_near_interview_replans_priority_and_preserves_previous_lineage() -> None:
    service = CandidateInterviewSchedulingService()
    budget = _budget(total_minutes=240, daily_max_minutes=180)
    far = _request(
        "far",
        "opp:a",
        company_name="Alpha",
        skill="long_term_design",
        due_at="2026-08-05T18:00:00+08:00",
        value=95,
        probability=90,
    )
    beta = _request(
        "beta",
        "opp:b",
        company_name="Beta",
        skill="urgent_case",
        due_at="2026-08-05T18:00:00+08:00",
        value=50,
        probability=50,
    )
    first = service.generate_schedule(
        budget=budget,
        windows=_windows(),
        events=[],
        requests=[far, beta],
        run_id="schedule_run:first",
        created_at=NOW,
    )
    assert first.tasks[0].opportunity_ids == ["opp:a"]
    near_event = _event(
        "event:near-beta",
        "opp:b",
        company_name="Beta",
        starts_at="2026-08-03T10:00:00+08:00",
        ends_at="2026-08-03T11:00:00+08:00",
    )
    replanned = service.generate_schedule(
        budget=budget,
        windows=_windows(),
        events=[near_event],
        requests=[far, beta],
        run_id="schedule_run:second",
        supersedes_run_id=first.run.run_id,
        previous_tasks=first.tasks,
        created_at="2026-08-01T09:00:00+08:00",
    )
    scheduled = [task for task in replanned.tasks if task.status == "scheduled"]
    assert replanned.run.supersedes_run_id == first.run.run_id
    assert scheduled[0].opportunity_ids == ["opp:b"]
    reused_far = next(task for task in replanned.tasks if "opp:a" in task.opportunity_ids)
    prior_far = next(task for task in first.tasks if "opp:a" in task.opportunity_ids)
    assert reused_far.reused_from_task_id == prior_far.task_id
    assert replanned.run.scheduled_minutes <= budget.total_minutes


def test_prerequisites_schedule_before_dependent_task() -> None:
    service = CandidateInterviewSchedulingService()
    concept = _request(
        "concept",
        "opp:c",
        company_name="Gamma",
        skill="python_basics",
        minutes=30,
        value=30,
    )
    coding = _request(
        "coding",
        "opp:c",
        company_name="Gamma",
        skill="python_coding",
        task_type="coding_practice",
        minutes=30,
        due_at="2026-08-03T12:00:00+08:00",
        value=100,
        prerequisites=["python_basics"],
    )
    schedule = service.generate_schedule(
        budget=_budget(total_minutes=120, daily_max_minutes=120),
        windows=_windows(),
        events=[],
        requests=[coding, concept],
        run_id="schedule_run:prerequisites",
        created_at=NOW,
    )
    by_skill = {task.canonical_skill_key: task for task in schedule.tasks}
    assert datetime.fromisoformat(
        by_skill["python_basics"].scheduled_end_at
    ) <= datetime.fromisoformat(by_skill["python_coding"].scheduled_start_at)
    assert by_skill["python_basics"].task_id in (
        by_skill["python_coding"].prerequisite_task_ids
    )


def test_ai_cannot_complete_or_assert_mastery_but_user_evidence_can(
    schedule_database: tuple[Path, CandidateInterviewScheduleRepository],
) -> None:
    path, repository = schedule_database
    budget = _budget(total_minutes=120, daily_max_minutes=120)
    repository.create_budget_snapshot(budget, _windows())
    schedule = CandidateInterviewSchedulingService().generate_schedule(
        budget=budget,
        windows=_windows(),
        events=[],
        requests=[
            _request(
                "mastery",
                "opp:a",
                company_name="Alpha",
                skill="evaluation",
                minutes=30,
            )
        ],
        run_id="schedule_run:mastery",
        created_at=NOW,
    )
    repository.save_schedule(schedule)
    task = schedule.tasks[0]
    user_evidence = CandidateMasteryEvidence(
        evidence_id="evidence:user",
        task_id=task.task_id,
        evidence_type="user_self_report",
        source_ref="practice-note:one",
        summary="Candidate completed the exercise and recorded the reasoning.",
        score=None,
        created_by="user",
        created_at="2026-08-02T10:00:00+08:00",
    )
    with pytest.raises(CandidateScheduleAuthorizationError):
        repository.complete_learning_task(
            task.task_id,
            expected_revision=1,
            actor="codex",
            evidence=user_evidence,
        )
    with sqlite3.connect(path) as connection, pytest.raises(sqlite3.IntegrityError):
        connection.execute(
            """
            UPDATE candidate_scheduled_learning_tasks
            SET status = 'completed', completed_by = 'codex',
                completed_at = ?, mastery_evidence_refs_json = '["fake"]',
                revision = revision + 1, updated_at = ?
            WHERE task_id = ?
            """,
            (NOW, NOW, task.task_id),
        )
    completed = repository.complete_learning_task(
        task.task_id,
        expected_revision=1,
        actor="user",
        evidence=user_evidence,
        completed_at="2026-08-02T10:05:00+08:00",
    )
    assert completed.status == "completed"
    assert completed.completed_by == "user"
    assert completed.mastery_evidence_refs == [user_evidence.evidence_id]
    assert repository.list_mastery_evidence(task.task_id) == [user_evidence]


def test_persisted_schedule_and_audit_round_trip(
    schedule_database: tuple[Path, CandidateInterviewScheduleRepository],
) -> None:
    _, repository = schedule_database
    budget = _budget(total_minutes=180, daily_max_minutes=90)
    repository.create_budget_snapshot(budget, _windows())
    event = repository.create_interview_event(
        _event(
            "event:roundtrip",
            "opp:a",
            company_name="Alpha",
            starts_at="2026-08-04T10:00:00+08:00",
            ends_at="2026-08-04T11:00:00+08:00",
        )
    )
    schedule = CandidateInterviewSchedulingService().generate_schedule(
        budget=budget,
        windows=_windows(),
        events=[event],
        requests=[
            _request(
                "roundtrip",
                "opp:a",
                company_name="Alpha",
                skill="product_metrics",
                minutes=45,
            )
        ],
        run_id="schedule_run:roundtrip",
        created_at=NOW,
    )
    repository.save_schedule(schedule)
    persisted = repository.get_schedule_run(schedule.run.run_id)
    assert persisted is not None
    assert persisted[0] == schedule.run
    assert persisted[1] == schedule.tasks
    audit = repository.list_audit_events(
        entity_type="schedule_run", entity_id=schedule.run.run_id
    )
    assert audit[-1]["payload"]["externalCommitment"] is False
