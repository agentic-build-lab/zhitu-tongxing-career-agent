from __future__ import annotations

from dataclasses import replace
from datetime import datetime
import json
from pathlib import Path
import re
import sqlite3
from typing import Any, Iterable

from .candidate_interview_schedule_models import (
    COMPLETION_ACTORS,
    CandidateInterviewEvent,
    CandidateLearningSchedule,
    CandidateLearningScheduleRun,
    CandidateMasteryEvidence,
    CandidatePreparationBudget,
    CandidatePreparationWindow,
    CandidateScheduleAuthorizationError,
    CandidateScheduleConflictError,
    CandidateScheduledLearningTask,
    CandidateScheduleStateError,
    canonical_json,
    parse_aware_datetime,
    reject_sensitive_payload,
    utc_now_iso,
)
from .candidate_interview_schedule_schema import (
    CANDIDATE_INTERVIEW_SCHEDULE_MIGRATION_NAME,
    CANDIDATE_INTERVIEW_SCHEDULE_SCHEMA_VERSION,
    verify_candidate_interview_schedule_schema,
)


class CandidateInterviewScheduleRepository:
    """Auditable persistence boundary for candidate-side v20 scheduling state."""

    def __init__(self, database_path: Path | str) -> None:
        self.database_path = Path(database_path)

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database_path, timeout=10)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 10000")
        return connection

    def verify_schema(self) -> None:
        with self._connect() as connection:
            version = int(connection.execute("PRAGMA user_version").fetchone()[0])
            if version < CANDIDATE_INTERVIEW_SCHEDULE_SCHEMA_VERSION:
                raise CandidateScheduleStateError(
                    "candidate interview scheduling requires schema version 20 or later"
                )
            try:
                verify_candidate_interview_schedule_schema(connection)
                migration = connection.execute(
                    "SELECT migration_name FROM schema_migrations WHERE version = ?",
                    (CANDIDATE_INTERVIEW_SCHEDULE_SCHEMA_VERSION,),
                ).fetchone()
            except (RuntimeError, sqlite3.DatabaseError) as error:
                raise CandidateScheduleStateError(str(error)) from error
        if migration is None or str(migration[0]) != (
            CANDIDATE_INTERVIEW_SCHEDULE_MIGRATION_NAME
        ):
            raise CandidateScheduleStateError(
                "candidate interview schedule v20 migration identity is missing"
            )

    @staticmethod
    def _audit(
        connection: sqlite3.Connection,
        *,
        entity_type: str,
        entity_id: str,
        action: str,
        actor: str,
        payload: dict[str, Any],
        created_at: str,
    ) -> None:
        reject_sensitive_payload(payload, "candidate schedule audit payload")
        connection.execute(
            """
            INSERT INTO candidate_schedule_audit_events(
                entity_type, entity_id, action, actor, payload_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                entity_type,
                entity_id,
                action,
                actor,
                canonical_json(payload),
                created_at,
            ),
        )

    @staticmethod
    def _event_from_row(row: sqlite3.Row) -> CandidateInterviewEvent:
        event = CandidateInterviewEvent(
            event_id=str(row["event_id"]),
            opportunity_id=str(row["opportunity_id"]),
            company_name=str(row["company_name"]),
            job_title=str(row["job_title"]),
            round_name=str(row["round_name"]),
            event_type=str(row["event_type"]),
            attendance_mode=str(row["attendance_mode"]),
            location_address=str(row["location_address"]),
            meeting_url=str(row["meeting_url"]),
            starts_at=str(row["starts_at"]),
            ends_at=str(row["ends_at"]),
            timezone=str(row["timezone"]),
            response_deadline_at=str(row["response_deadline_at"]),
            travel_buffer_before_minutes=int(row["travel_buffer_before_minutes"]),
            travel_buffer_after_minutes=int(row["travel_buffer_after_minutes"]),
            confirmation_status=str(row["confirmation_status"]),
            proposed_by=str(row["proposed_by"]),
            source_conversation_id=str(row["source_conversation_id"]),
            source_message_fingerprint=str(row["source_message_fingerprint"]),
            revision=int(row["revision"]),
            confirmed_by=str(row["confirmed_by"]),
            confirmed_at=str(row["confirmed_at"]),
            created_at=str(row["created_at"]),
            updated_at=str(row["updated_at"]),
        )
        event.validate()
        return event

    @staticmethod
    def _budget_from_row(row: sqlite3.Row) -> CandidatePreparationBudget:
        budget = CandidatePreparationBudget(
            budget_id=str(row["budget_id"]),
            profile_id=str(row["profile_id"]),
            period_start=str(row["period_start"]),
            period_end=str(row["period_end"]),
            timezone=str(row["timezone"]),
            total_minutes=int(row["total_minutes"]),
            daily_max_minutes=int(row["daily_max_minutes"]),
            minimum_break_minutes=int(row["minimum_break_minutes"]),
            supersedes_budget_id=str(row["supersedes_budget_id"] or ""),
            created_by=str(row["created_by"]),
            revision=int(row["revision"]),
            created_at=str(row["created_at"]),
        )
        budget.validate()
        return budget

    @staticmethod
    def _window_from_row(row: sqlite3.Row) -> CandidatePreparationWindow:
        window = CandidatePreparationWindow(
            window_id=str(row["window_id"]),
            budget_id=str(row["budget_id"]),
            window_kind=str(row["window_kind"]),
            starts_at=str(row["starts_at"]),
            ends_at=str(row["ends_at"]),
            timezone=str(row["timezone"]),
            note=str(row["note"]),
            created_by=str(row["created_by"]),
            created_at=str(row["created_at"]),
        )
        window.validate()
        return window

    @staticmethod
    def _run_from_row(row: sqlite3.Row) -> CandidateLearningScheduleRun:
        run = CandidateLearningScheduleRun(
            run_id=str(row["run_id"]),
            budget_id=str(row["budget_id"]),
            supersedes_run_id=str(row["supersedes_run_id"] or ""),
            input_fingerprint=str(row["input_fingerprint"]),
            policy_version=str(row["policy_version"]),
            total_budget_minutes=int(row["total_budget_minutes"]),
            scheduled_minutes=int(row["scheduled_minutes"]),
            unscheduled_task_count=int(row["unscheduled_task_count"]),
            created_by=str(row["created_by"]),
            created_at=str(row["created_at"]),
        )
        run.validate()
        return run

    @staticmethod
    def _json_string_list(value: str, label: str) -> list[str]:
        try:
            payload = json.loads(value)
        except (TypeError, json.JSONDecodeError) as error:
            raise CandidateScheduleStateError(f"{label} is invalid JSON") from error
        if not isinstance(payload, list) or not all(
            isinstance(item, str) for item in payload
        ):
            raise CandidateScheduleStateError(f"{label} must be a string list")
        return payload

    @classmethod
    def _task_from_row(cls, row: sqlite3.Row) -> CandidateScheduledLearningTask:
        task = CandidateScheduledLearningTask(
            task_id=str(row["task_id"]),
            schedule_run_id=str(row["schedule_run_id"]),
            canonical_skill_key=str(row["canonical_skill_key"]),
            task_type=str(row["task_type"]),
            task_scope=str(row["task_scope"]),
            title=str(row["title"]),
            why_learn=str(row["why_learn"]),
            opportunity_ids=cls._json_string_list(
                str(row["opportunity_ids_json"]), "opportunity ids"
            ),
            company_names=cls._json_string_list(
                str(row["company_names_json"]), "company names"
            ),
            requirement_refs=cls._json_string_list(
                str(row["requirement_refs_json"]), "requirement refs"
            ),
            possible_questions=cls._json_string_list(
                str(row["possible_questions_json"]), "possible questions"
            ),
            source_refs=cls._json_string_list(
                str(row["source_refs_json"]), "source refs"
            ),
            mastery_evidence_refs=cls._json_string_list(
                str(row["mastery_evidence_refs_json"]), "mastery evidence refs"
            ),
            prerequisite_task_ids=cls._json_string_list(
                str(row["prerequisite_task_ids_json"]), "prerequisite task ids"
            ),
            estimated_minutes=int(row["estimated_minutes"]),
            due_at=str(row["due_at"]),
            scheduled_start_at=str(row["scheduled_start_at"]),
            scheduled_end_at=str(row["scheduled_end_at"]),
            status=str(row["status"]),
            unscheduled_reason=str(row["unscheduled_reason"]),
            role_value_score=int(row["role_value_score"]),
            pass_probability_score=int(row["pass_probability_score"]),
            skill_reuse_count=int(row["skill_reuse_count"]),
            priority_explanation=str(row["priority_explanation"]),
            reused_from_task_id=str(row["reused_from_task_id"]),
            revision=int(row["revision"]),
            created_by=str(row["created_by"]),
            completed_by=str(row["completed_by"]),
            completed_at=str(row["completed_at"]),
            created_at=str(row["created_at"]),
            updated_at=str(row["updated_at"]),
        )
        task.validate()
        return task

    @staticmethod
    def _evidence_from_row(row: sqlite3.Row) -> CandidateMasteryEvidence:
        evidence = CandidateMasteryEvidence(
            evidence_id=str(row["evidence_id"]),
            task_id=str(row["task_id"]),
            evidence_type=str(row["evidence_type"]),
            source_ref=str(row["source_ref"]),
            summary=str(row["summary"]),
            score=None if row["score"] is None else int(row["score"]),
            created_by=str(row["created_by"]),
            created_at=str(row["created_at"]),
        )
        evidence.validate()
        return evidence

    def create_interview_event(
        self, event: CandidateInterviewEvent
    ) -> CandidateInterviewEvent:
        event.validate()
        actor = "hr" if event.proposed_by == "hr" else (
            "user" if event.proposed_by == "user" else "system"
        )
        try:
            with self._connect() as connection:
                connection.execute(
                    """
                    INSERT INTO candidate_interview_events(
                        event_id, opportunity_id, company_name, job_title,
                        round_name, event_type, attendance_mode,
                        location_address, meeting_url, starts_at, ends_at,
                        timezone, response_deadline_at,
                        travel_buffer_before_minutes,
                        travel_buffer_after_minutes, confirmation_status,
                        proposed_by, source_conversation_id,
                        source_message_fingerprint, revision, confirmed_by,
                        confirmed_at, created_at, updated_at
                    ) VALUES (
                        ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                        ?, ?, ?, ?, ?, ?
                    )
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
                        event.confirmation_status,
                        event.proposed_by,
                        event.source_conversation_id,
                        event.source_message_fingerprint,
                        event.revision,
                        event.confirmed_by,
                        event.confirmed_at,
                        event.created_at,
                        event.updated_at,
                    ),
                )
                self._audit(
                    connection,
                    entity_type="interview_event",
                    entity_id=event.event_id,
                    action="created_pending_confirmation"
                    if event.confirmation_status == "pending_confirmation"
                    else "created",
                    actor=actor,
                    payload={
                        "opportunityId": event.opportunity_id,
                        "confirmationStatus": event.confirmation_status,
                        "sourceMessageFingerprint": event.source_message_fingerprint,
                        "externalCommitment": False,
                    },
                    created_at=event.created_at,
                )
        except sqlite3.IntegrityError as error:
            raise CandidateScheduleConflictError(str(error)) from error
        return event

    def get_interview_event(self, event_id: str) -> CandidateInterviewEvent | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM candidate_interview_events WHERE event_id = ?",
                (event_id,),
            ).fetchone()
        return None if row is None else self._event_from_row(row)

    def list_interview_events(
        self,
        *,
        opportunity_id: str = "",
        include_terminal: bool = False,
    ) -> list[CandidateInterviewEvent]:
        clauses: list[str] = []
        parameters: list[str] = []
        if opportunity_id:
            clauses.append("opportunity_id = ?")
            parameters.append(opportunity_id)
        if not include_terminal:
            clauses.append("confirmation_status NOT IN ('declined', 'cancelled')")
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        with self._connect() as connection:
            rows = connection.execute(
                f"""
                SELECT * FROM candidate_interview_events{where}
                ORDER BY starts_at, response_deadline_at, event_id
                """,
                parameters,
            ).fetchall()
        return [self._event_from_row(row) for row in rows]

    def confirm_interview_event(
        self,
        event_id: str,
        *,
        expected_revision: int,
        actor: str,
        confirmed_at: str | None = None,
    ) -> CandidateInterviewEvent:
        if actor != "user":
            raise CandidateScheduleAuthorizationError(
                "AI and system actors cannot confirm interview commitments"
            )
        timestamp = confirmed_at or utc_now_iso()
        parse_aware_datetime(timestamp, "confirmed_at")
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM candidate_interview_events WHERE event_id = ?",
                (event_id,),
            ).fetchone()
            if row is None:
                raise KeyError(f"interview event not found: {event_id}")
            current = self._event_from_row(row)
            if current.revision != expected_revision:
                raise CandidateScheduleConflictError("interview event revision is stale")
            if current.confirmation_status != "pending_confirmation":
                raise CandidateScheduleConflictError(
                    "only pending interview proposals may be confirmed"
                )
            updated = replace(
                current,
                confirmation_status="confirmed",
                revision=current.revision + 1,
                confirmed_by="user",
                confirmed_at=timestamp,
                updated_at=timestamp,
            )
            updated.validate()
            cursor = connection.execute(
                """
                UPDATE candidate_interview_events
                SET confirmation_status = 'confirmed',
                    revision = revision + 1,
                    confirmed_by = 'user',
                    confirmed_at = ?,
                    updated_at = ?
                WHERE event_id = ?
                  AND revision = ?
                  AND confirmation_status = 'pending_confirmation'
                """,
                (timestamp, timestamp, event_id, expected_revision),
            )
            if cursor.rowcount != 1:
                raise CandidateScheduleConflictError("interview event revision is stale")
            self._audit(
                connection,
                entity_type="interview_event",
                entity_id=event_id,
                action="confirmed",
                actor="user",
                payload={
                    "fromRevision": expected_revision,
                    "toRevision": expected_revision + 1,
                    "externalCommitment": False,
                },
                created_at=timestamp,
            )
        return updated

    def confirm_interview_event_under_user_policy(
        self,
        event_id: str,
        *,
        expected_revision: int,
        policy_fingerprint: str,
        decision: dict[str, object],
        confirmed_at: str | None = None,
    ) -> CandidateInterviewEvent:
        """Commit a slot covered by an explicit, fingerprinted user policy.

        ``confirmed_by`` remains ``user`` because the authority is the user's
        saved policy.  The append-only audit record distinguishes this from an
        interactive click and records the exact policy fingerprint.
        """

        if decision.get("canAutoConfirm") is not True:
            raise CandidateScheduleAuthorizationError(
                "interview slot is not covered by the saved user policy"
            )
        if str(decision.get("eventId", "")) != event_id:
            raise CandidateScheduleAuthorizationError(
                "interview policy decision is bound to another event"
            )
        if str(decision.get("policyFingerprint", "")) != policy_fingerprint:
            raise CandidateScheduleAuthorizationError(
                "interview policy fingerprint changed"
            )
        if not re.fullmatch(r"[0-9a-f]{64}", policy_fingerprint):
            raise CandidateScheduleAuthorizationError(
                "interview policy fingerprint is invalid"
            )
        timestamp = confirmed_at or utc_now_iso()
        parse_aware_datetime(timestamp, "confirmed_at")
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM candidate_interview_events WHERE event_id = ?",
                (event_id,),
            ).fetchone()
            if row is None:
                raise KeyError(f"interview event not found: {event_id}")
            current = self._event_from_row(row)
            if current.revision != expected_revision:
                raise CandidateScheduleConflictError("interview event revision is stale")
            if current.confirmation_status != "pending_confirmation":
                raise CandidateScheduleConflictError(
                    "only pending interview proposals may be confirmed"
                )
            updated = replace(
                current,
                confirmation_status="confirmed",
                revision=current.revision + 1,
                confirmed_by="user",
                confirmed_at=timestamp,
                updated_at=timestamp,
            )
            updated.validate()
            cursor = connection.execute(
                """
                UPDATE candidate_interview_events
                SET confirmation_status = 'confirmed',
                    revision = revision + 1,
                    confirmed_by = 'user', confirmed_at = ?, updated_at = ?
                WHERE event_id = ? AND revision = ?
                  AND confirmation_status = 'pending_confirmation'
                """,
                (timestamp, timestamp, event_id, expected_revision),
            )
            if cursor.rowcount != 1:
                raise CandidateScheduleConflictError("interview event revision is stale")
            self._audit(
                connection,
                entity_type="interview_event",
                entity_id=event_id,
                action="confirmed_under_user_policy",
                actor="system",
                payload={
                    "fromRevision": expected_revision,
                    "toRevision": expected_revision + 1,
                    "authorizationMode": "saved_user_interview_policy",
                    "policyFingerprint": policy_fingerprint,
                    "externalCommitment": True,
                },
                created_at=timestamp,
            )
        return updated

    def create_budget_snapshot(
        self,
        budget: CandidatePreparationBudget,
        windows: Iterable[CandidatePreparationWindow],
    ) -> tuple[CandidatePreparationBudget, list[CandidatePreparationWindow]]:
        budget.validate()
        materialized = list(windows)
        if budget.total_minutes > 0 and not any(
            window.window_kind == "available" for window in materialized
        ):
            raise ValueError("a non-zero budget requires at least one available window")
        period_start = datetime.fromisoformat(budget.period_start).date()
        period_end = datetime.fromisoformat(budget.period_end).date()
        for window in materialized:
            window.validate()
            if window.budget_id != budget.budget_id:
                raise ValueError("availability window belongs to a different budget")
            if window.timezone != budget.timezone:
                raise ValueError("availability window timezone differs from budget")
            local_date = parse_aware_datetime(window.starts_at, "starts_at").date()
            if not period_start <= local_date <= period_end:
                raise ValueError("availability window lies outside budget period")
        try:
            with self._connect() as connection:
                if budget.supersedes_budget_id:
                    previous = connection.execute(
                        """
                        SELECT profile_id FROM candidate_preparation_budgets
                        WHERE budget_id = ?
                        """,
                        (budget.supersedes_budget_id,),
                    ).fetchone()
                    if previous is None or str(previous["profile_id"]) != budget.profile_id:
                        raise CandidateScheduleConflictError(
                            "superseded budget is missing or belongs to another profile"
                        )
                connection.execute(
                    """
                    INSERT INTO candidate_preparation_budgets(
                        budget_id, profile_id, period_start, period_end,
                        timezone, total_minutes, daily_max_minutes,
                        minimum_break_minutes, supersedes_budget_id,
                        created_by, revision, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'user', ?, ?)
                    """,
                    (
                        budget.budget_id,
                        budget.profile_id,
                        budget.period_start,
                        budget.period_end,
                        budget.timezone,
                        budget.total_minutes,
                        budget.daily_max_minutes,
                        budget.minimum_break_minutes,
                        budget.supersedes_budget_id or None,
                        budget.revision,
                        budget.created_at,
                    ),
                )
                connection.executemany(
                    """
                    INSERT INTO candidate_preparation_windows(
                        window_id, budget_id, window_kind, starts_at, ends_at,
                        timezone, note, created_by, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, 'user', ?)
                    """,
                    [
                        (
                            window.window_id,
                            window.budget_id,
                            window.window_kind,
                            window.starts_at,
                            window.ends_at,
                            window.timezone,
                            window.note,
                            window.created_at,
                        )
                        for window in materialized
                    ],
                )
                self._audit(
                    connection,
                    entity_type="budget",
                    entity_id=budget.budget_id,
                    action="snapshot_created",
                    actor="user",
                    payload={
                        "totalMinutes": budget.total_minutes,
                        "dailyMaxMinutes": budget.daily_max_minutes,
                        "minimumBreakMinutes": budget.minimum_break_minutes,
                        "windowCount": len(materialized),
                        "supersedesBudgetId": budget.supersedes_budget_id,
                    },
                    created_at=budget.created_at,
                )
        except sqlite3.IntegrityError as error:
            raise CandidateScheduleConflictError(str(error)) from error
        return budget, materialized

    def get_budget(
        self, budget_id: str
    ) -> tuple[CandidatePreparationBudget, list[CandidatePreparationWindow]] | None:
        with self._connect() as connection:
            budget_row = connection.execute(
                "SELECT * FROM candidate_preparation_budgets WHERE budget_id = ?",
                (budget_id,),
            ).fetchone()
            if budget_row is None:
                return None
            window_rows = connection.execute(
                """
                SELECT * FROM candidate_preparation_windows
                WHERE budget_id = ?
                ORDER BY starts_at, ends_at, window_id
                """,
                (budget_id,),
            ).fetchall()
        return self._budget_from_row(budget_row), [
            self._window_from_row(row) for row in window_rows
        ]

    def list_budgets(
        self,
        *,
        profile_id: str,
        limit: int = 50,
    ) -> list[CandidatePreparationBudget]:
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 200:
            raise ValueError("budget list limit must be between 1 and 200")
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT * FROM candidate_preparation_budgets
                WHERE profile_id = ?
                ORDER BY created_at DESC, rowid DESC
                LIMIT ?
                """,
                (profile_id, limit),
            ).fetchall()
        return [self._budget_from_row(row) for row in rows]

    def save_schedule(
        self, schedule: CandidateLearningSchedule
    ) -> CandidateLearningSchedule:
        schedule.validate()
        try:
            with self._connect() as connection:
                budget = connection.execute(
                    """
                    SELECT total_minutes FROM candidate_preparation_budgets
                    WHERE budget_id = ?
                    """,
                    (schedule.run.budget_id,),
                ).fetchone()
                if budget is None:
                    raise CandidateScheduleConflictError("schedule budget does not exist")
                if int(budget["total_minutes"]) != schedule.run.total_budget_minutes:
                    raise CandidateScheduleConflictError(
                        "schedule budget snapshot no longer matches"
                    )
                if schedule.run.supersedes_run_id:
                    prior = connection.execute(
                        """
                        SELECT 1 FROM candidate_learning_schedule_runs
                        WHERE run_id = ?
                        """,
                        (schedule.run.supersedes_run_id,),
                    ).fetchone()
                    if prior is None:
                        raise CandidateScheduleConflictError(
                            "superseded schedule run does not exist"
                        )
                opportunity_ids = sorted(
                    {
                        opportunity_id
                        for task in schedule.tasks
                        for opportunity_id in task.opportunity_ids
                    }
                )
                if opportunity_ids:
                    placeholders = ",".join("?" for _ in opportunity_ids)
                    found = {
                        str(row[0])
                        for row in connection.execute(
                            f"""
                            SELECT opportunity_id FROM job_opportunities
                            WHERE opportunity_id IN ({placeholders})
                            """,
                            opportunity_ids,
                        )
                    }
                    missing = sorted(set(opportunity_ids) - found)
                    if missing:
                        raise CandidateScheduleConflictError(
                            "schedule references unknown opportunities: "
                            + ", ".join(missing)
                        )
                run = schedule.run
                connection.execute(
                    """
                    INSERT INTO candidate_learning_schedule_runs(
                        run_id, budget_id, supersedes_run_id,
                        input_fingerprint, policy_version,
                        total_budget_minutes, scheduled_minutes,
                        unscheduled_task_count, created_by, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run.run_id,
                        run.budget_id,
                        run.supersedes_run_id or None,
                        run.input_fingerprint,
                        run.policy_version,
                        run.total_budget_minutes,
                        run.scheduled_minutes,
                        run.unscheduled_task_count,
                        run.created_by,
                        run.created_at,
                    ),
                )
                connection.executemany(
                    """
                    INSERT INTO candidate_scheduled_learning_tasks(
                        task_id, schedule_run_id, canonical_skill_key,
                        task_type, task_scope, title, why_learn,
                        opportunity_ids_json, company_names_json,
                        requirement_refs_json, possible_questions_json,
                        source_refs_json, mastery_evidence_refs_json,
                        prerequisite_task_ids_json, estimated_minutes, due_at,
                        scheduled_start_at, scheduled_end_at, status,
                        unscheduled_reason, role_value_score,
                        pass_probability_score, skill_reuse_count,
                        priority_explanation, reused_from_task_id, revision,
                        created_by, completed_by, completed_at, created_at,
                        updated_at
                    ) VALUES (
                        ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                        ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
                    )
                    """,
                    [
                        (
                            task.task_id,
                            task.schedule_run_id,
                            task.canonical_skill_key,
                            task.task_type,
                            task.task_scope,
                            task.title,
                            task.why_learn,
                            canonical_json(task.opportunity_ids),
                            canonical_json(task.company_names),
                            canonical_json(task.requirement_refs),
                            canonical_json(task.possible_questions),
                            canonical_json(task.source_refs),
                            canonical_json(task.mastery_evidence_refs),
                            canonical_json(task.prerequisite_task_ids),
                            task.estimated_minutes,
                            task.due_at,
                            task.scheduled_start_at,
                            task.scheduled_end_at,
                            task.status,
                            task.unscheduled_reason,
                            task.role_value_score,
                            task.pass_probability_score,
                            task.skill_reuse_count,
                            task.priority_explanation,
                            task.reused_from_task_id,
                            task.revision,
                            task.created_by,
                            task.completed_by,
                            task.completed_at,
                            task.created_at,
                            task.updated_at,
                        )
                        for task in schedule.tasks
                    ],
                )
                self._audit(
                    connection,
                    entity_type="schedule_run",
                    entity_id=run.run_id,
                    action="generated",
                    actor=run.created_by,
                    payload={
                        "inputFingerprint": run.input_fingerprint,
                        "scheduledMinutes": run.scheduled_minutes,
                        "unscheduledTaskCount": run.unscheduled_task_count,
                        "taskCount": len(schedule.tasks),
                        "conflictCount": len(schedule.conflicts),
                        "externalCommitment": False,
                    },
                    created_at=run.created_at,
                )
        except sqlite3.IntegrityError as error:
            raise CandidateScheduleConflictError(str(error)) from error
        return schedule

    def get_schedule_run(
        self, run_id: str
    ) -> tuple[CandidateLearningScheduleRun, list[CandidateScheduledLearningTask]] | None:
        with self._connect() as connection:
            run_row = connection.execute(
                "SELECT * FROM candidate_learning_schedule_runs WHERE run_id = ?",
                (run_id,),
            ).fetchone()
            if run_row is None:
                return None
            task_rows = connection.execute(
                """
                SELECT * FROM candidate_scheduled_learning_tasks
                WHERE schedule_run_id = ?
                ORDER BY
                    CASE WHEN scheduled_start_at = '' THEN 1 ELSE 0 END,
                    scheduled_start_at,
                    due_at,
                    task_id
                """,
                (run_id,),
            ).fetchall()
        return self._run_from_row(run_row), [self._task_from_row(row) for row in task_rows]

    def list_schedule_runs(
        self,
        *,
        budget_id: str = "",
        limit: int = 50,
    ) -> list[CandidateLearningScheduleRun]:
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 200:
            raise ValueError("schedule run list limit must be between 1 and 200")
        where = " WHERE budget_id = ?" if budget_id else ""
        parameters: tuple[object, ...] = (
            (budget_id, limit) if budget_id else (limit,)
        )
        with self._connect() as connection:
            rows = connection.execute(
                f"""
                SELECT * FROM candidate_learning_schedule_runs{where}
                ORDER BY created_at DESC, rowid DESC
                LIMIT ?
                """,
                parameters,
            ).fetchall()
        return [self._run_from_row(row) for row in rows]

    def get_learning_task(
        self, task_id: str
    ) -> CandidateScheduledLearningTask | None:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT * FROM candidate_scheduled_learning_tasks
                WHERE task_id = ?
                """,
                (task_id,),
            ).fetchone()
        return None if row is None else self._task_from_row(row)

    def profile_owns_schedule_run(self, run_id: str, profile_id: str) -> bool:
        with self._connect() as connection:
            return connection.execute(
                """
                SELECT 1
                FROM candidate_learning_schedule_runs AS run
                JOIN candidate_preparation_budgets AS budget
                  ON budget.budget_id = run.budget_id
                WHERE run.run_id = ? AND budget.profile_id = ?
                """,
                (run_id, profile_id),
            ).fetchone() is not None

    def profile_owns_learning_task(self, task_id: str, profile_id: str) -> bool:
        with self._connect() as connection:
            return connection.execute(
                """
                SELECT 1
                FROM candidate_scheduled_learning_tasks AS task
                JOIN candidate_learning_schedule_runs AS run
                  ON run.run_id = task.schedule_run_id
                JOIN candidate_preparation_budgets AS budget
                  ON budget.budget_id = run.budget_id
                WHERE task.task_id = ? AND budget.profile_id = ?
                """,
                (task_id, profile_id),
            ).fetchone() is not None

    def list_mastery_evidence(self, task_id: str) -> list[CandidateMasteryEvidence]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT * FROM candidate_mastery_evidence
                WHERE task_id = ?
                ORDER BY created_at, evidence_id
                """,
                (task_id,),
            ).fetchall()
        return [self._evidence_from_row(row) for row in rows]

    def complete_learning_task(
        self,
        task_id: str,
        *,
        expected_revision: int,
        actor: str,
        evidence: CandidateMasteryEvidence,
        completed_at: str | None = None,
    ) -> CandidateScheduledLearningTask:
        if actor not in COMPLETION_ACTORS:
            raise CandidateScheduleAuthorizationError(
                "AI and system actors cannot complete learning tasks or assert mastery"
            )
        evidence.validate()
        if evidence.task_id != task_id or evidence.created_by != actor:
            raise CandidateScheduleAuthorizationError(
                "completion actor and evidence binding must match the task"
            )
        timestamp = completed_at or utc_now_iso()
        parse_aware_datetime(timestamp, "completed_at")
        try:
            with self._connect() as connection:
                row = connection.execute(
                    """
                    SELECT * FROM candidate_scheduled_learning_tasks
                    WHERE task_id = ?
                    """,
                    (task_id,),
                ).fetchone()
                if row is None:
                    raise KeyError(f"learning task not found: {task_id}")
                current = self._task_from_row(row)
                if current.revision != expected_revision:
                    raise CandidateScheduleConflictError("learning task revision is stale")
                if current.status != "scheduled":
                    raise CandidateScheduleConflictError(
                        "only scheduled tasks may be completed"
                    )
                evidence_refs = list(
                    dict.fromkeys(current.mastery_evidence_refs + [evidence.evidence_id])
                )
                updated = replace(
                    current,
                    status="completed",
                    mastery_evidence_refs=evidence_refs,
                    revision=current.revision + 1,
                    completed_by=actor,
                    completed_at=timestamp,
                    updated_at=timestamp,
                )
                updated.validate()
                connection.execute(
                    """
                    INSERT INTO candidate_mastery_evidence(
                        evidence_id, task_id, evidence_type, source_ref,
                        summary, score, created_by, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        evidence.evidence_id,
                        evidence.task_id,
                        evidence.evidence_type,
                        evidence.source_ref,
                        evidence.summary,
                        evidence.score,
                        evidence.created_by,
                        evidence.created_at,
                    ),
                )
                cursor = connection.execute(
                    """
                    UPDATE candidate_scheduled_learning_tasks
                    SET status = 'completed',
                        mastery_evidence_refs_json = ?,
                        revision = revision + 1,
                        completed_by = ?,
                        completed_at = ?,
                        updated_at = ?
                    WHERE task_id = ?
                      AND revision = ?
                      AND status = 'scheduled'
                    """,
                    (
                        canonical_json(evidence_refs),
                        actor,
                        timestamp,
                        timestamp,
                        task_id,
                        expected_revision,
                    ),
                )
                if cursor.rowcount != 1:
                    raise CandidateScheduleConflictError("learning task revision is stale")
                self._audit(
                    connection,
                    entity_type="learning_task",
                    entity_id=task_id,
                    action="completed_with_mastery_evidence",
                    actor=actor,
                    payload={
                        "evidenceId": evidence.evidence_id,
                        "evidenceType": evidence.evidence_type,
                        "fromRevision": expected_revision,
                        "toRevision": expected_revision + 1,
                    },
                    created_at=timestamp,
                )
        except sqlite3.IntegrityError as error:
            raise CandidateScheduleConflictError(str(error)) from error
        return updated

    def list_audit_events(
        self, *, entity_type: str, entity_id: str
    ) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT audit_id, entity_type, entity_id, action, actor,
                       payload_json, created_at
                FROM candidate_schedule_audit_events
                WHERE entity_type = ? AND entity_id = ?
                ORDER BY audit_id
                """,
                (entity_type, entity_id),
            ).fetchall()
        return [
            {
                "auditId": int(row["audit_id"]),
                "entityType": str(row["entity_type"]),
                "entityId": str(row["entity_id"]),
                "action": str(row["action"]),
                "actor": str(row["actor"]),
                "payload": json.loads(str(row["payload_json"])),
                "createdAt": str(row["created_at"]),
            }
            for row in rows
        ]
