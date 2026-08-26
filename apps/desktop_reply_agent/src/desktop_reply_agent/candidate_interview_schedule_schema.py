from __future__ import annotations

import sqlite3


CANDIDATE_INTERVIEW_SCHEDULE_SCHEMA_VERSION = 20
CANDIDATE_INTERVIEW_SCHEDULE_MIGRATION_NAME = (
    "candidate_interview_calendar_budget_and_adaptive_learning_schedule"
)

_REQUIRED_BASE_TABLES = frozenset({"job_opportunities", "schema_migrations"})

_REQUIRED_COLUMNS = {
    "candidate_interview_events": {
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
        "revision",
        "confirmed_by",
        "confirmed_at",
        "created_at",
        "updated_at",
    },
    "candidate_preparation_budgets": {
        "budget_id",
        "profile_id",
        "period_start",
        "period_end",
        "timezone",
        "total_minutes",
        "daily_max_minutes",
        "minimum_break_minutes",
        "supersedes_budget_id",
        "created_by",
        "revision",
        "created_at",
    },
    "candidate_preparation_windows": {
        "window_id",
        "budget_id",
        "window_kind",
        "starts_at",
        "ends_at",
        "timezone",
        "note",
        "created_by",
        "created_at",
    },
    "candidate_learning_schedule_runs": {
        "run_id",
        "budget_id",
        "supersedes_run_id",
        "input_fingerprint",
        "policy_version",
        "total_budget_minutes",
        "scheduled_minutes",
        "unscheduled_task_count",
        "created_by",
        "created_at",
    },
    "candidate_scheduled_learning_tasks": {
        "task_id",
        "schedule_run_id",
        "canonical_skill_key",
        "task_type",
        "task_scope",
        "title",
        "why_learn",
        "opportunity_ids_json",
        "company_names_json",
        "requirement_refs_json",
        "possible_questions_json",
        "source_refs_json",
        "mastery_evidence_refs_json",
        "prerequisite_task_ids_json",
        "estimated_minutes",
        "due_at",
        "scheduled_start_at",
        "scheduled_end_at",
        "status",
        "unscheduled_reason",
        "role_value_score",
        "pass_probability_score",
        "skill_reuse_count",
        "priority_explanation",
        "reused_from_task_id",
        "revision",
        "created_by",
        "completed_by",
        "completed_at",
        "created_at",
        "updated_at",
    },
    "candidate_mastery_evidence": {
        "evidence_id",
        "task_id",
        "evidence_type",
        "source_ref",
        "summary",
        "score",
        "created_by",
        "created_at",
    },
    "candidate_schedule_audit_events": {
        "audit_id",
        "entity_type",
        "entity_id",
        "action",
        "actor",
        "payload_json",
        "created_at",
    },
}

_REQUIRED_INDEXES = frozenset(
    {
        "idx_candidate_interview_events_time",
        "idx_candidate_interview_events_status",
        "idx_candidate_preparation_budgets_profile",
        "idx_candidate_preparation_windows_budget",
        "idx_candidate_learning_schedule_runs_budget",
        "idx_candidate_scheduled_learning_tasks_run",
        "idx_candidate_scheduled_learning_tasks_skill",
        "idx_candidate_mastery_evidence_task",
        "idx_candidate_schedule_audit_entity",
    }
)

_REQUIRED_TRIGGERS = frozenset(
    {
        "trg_candidate_interview_hr_proposal_pending_insert",
        "trg_candidate_interview_confirmation_insert",
        "trg_candidate_interview_confirmation_update",
        "trg_candidate_interview_event_binding_immutable",
        "trg_candidate_interview_event_cas_update",
        "trg_candidate_preparation_budget_append_only_update",
        "trg_candidate_preparation_budget_append_only_delete",
        "trg_candidate_preparation_window_append_only_update",
        "trg_candidate_preparation_window_append_only_delete",
        "trg_candidate_learning_schedule_run_append_only_update",
        "trg_candidate_learning_schedule_run_append_only_delete",
        "trg_candidate_learning_task_binding_immutable",
        "trg_candidate_learning_task_cas_update",
        "trg_candidate_learning_task_completion_insert",
        "trg_candidate_learning_task_completion_update",
        "trg_candidate_mastery_evidence_actor_insert",
        "trg_candidate_mastery_evidence_append_only_update",
        "trg_candidate_mastery_evidence_append_only_delete",
        "trg_candidate_schedule_audit_append_only_update",
        "trg_candidate_schedule_audit_append_only_delete",
    }
)


_SCHEMA_STATEMENTS = (
    """
    CREATE TABLE IF NOT EXISTS candidate_interview_events (
        event_id TEXT PRIMARY KEY,
        opportunity_id TEXT NOT NULL,
        company_name TEXT NOT NULL,
        job_title TEXT NOT NULL,
        round_name TEXT NOT NULL,
        event_type TEXT NOT NULL CHECK(event_type IN ('interview', 'written_test')),
        attendance_mode TEXT NOT NULL CHECK(
            attendance_mode IN ('online', 'offline', 'hybrid')
        ),
        location_address TEXT NOT NULL DEFAULT '',
        meeting_url TEXT NOT NULL DEFAULT '',
        starts_at TEXT NOT NULL,
        ends_at TEXT NOT NULL,
        timezone TEXT NOT NULL,
        response_deadline_at TEXT NOT NULL,
        travel_buffer_before_minutes INTEGER NOT NULL CHECK(
            travel_buffer_before_minutes BETWEEN 0 AND 1440
        ),
        travel_buffer_after_minutes INTEGER NOT NULL CHECK(
            travel_buffer_after_minutes BETWEEN 0 AND 1440
        ),
        confirmation_status TEXT NOT NULL CHECK(
            confirmation_status IN (
                'pending_confirmation', 'confirmed', 'reschedule_requested',
                'declined', 'cancelled'
            )
        ),
        proposed_by TEXT NOT NULL CHECK(proposed_by IN ('hr', 'user', 'system')),
        source_conversation_id TEXT NOT NULL DEFAULT '',
        source_message_fingerprint TEXT NOT NULL CHECK(
            length(source_message_fingerprint) = 64
            AND lower(source_message_fingerprint) NOT GLOB '*[^0-9a-f]*'
        ),
        revision INTEGER NOT NULL CHECK(revision >= 1),
        confirmed_by TEXT NOT NULL DEFAULT '',
        confirmed_at TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        UNIQUE(
            opportunity_id, source_message_fingerprint, starts_at, event_type
        ),
        CHECK(
            (attendance_mode = 'online' AND meeting_url <> '')
            OR (attendance_mode = 'offline' AND location_address <> '')
            OR (
                attendance_mode = 'hybrid'
                AND meeting_url <> ''
                AND location_address <> ''
            )
        ),
        CHECK(
            (
                confirmation_status = 'confirmed'
                AND confirmed_by = 'user'
                AND confirmed_at <> ''
            )
            OR (
                confirmation_status <> 'confirmed'
                AND confirmed_by = ''
                AND confirmed_at = ''
            )
        ),
        FOREIGN KEY(opportunity_id)
            REFERENCES job_opportunities(opportunity_id) ON DELETE RESTRICT
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_candidate_interview_events_time
    ON candidate_interview_events(starts_at, ends_at, event_id)
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_candidate_interview_events_status
    ON candidate_interview_events(
        confirmation_status, response_deadline_at, opportunity_id, event_id
    )
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_candidate_interview_hr_proposal_pending_insert
    BEFORE INSERT ON candidate_interview_events
    WHEN NEW.proposed_by = 'hr'
      AND NEW.confirmation_status <> 'pending_confirmation'
    BEGIN
        SELECT RAISE(ABORT, 'HR time proposals must remain pending confirmation');
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_candidate_interview_confirmation_insert
    BEFORE INSERT ON candidate_interview_events
    WHEN NEW.confirmation_status = 'confirmed'
      AND (NEW.confirmed_by <> 'user' OR NEW.confirmed_at = '')
    BEGIN
        SELECT RAISE(ABORT, 'only the user may confirm an interview event');
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_candidate_interview_confirmation_update
    BEFORE UPDATE ON candidate_interview_events
    WHEN NEW.confirmation_status = 'confirmed'
      AND (
          OLD.confirmation_status = 'confirmed'
          OR NEW.confirmed_by <> 'user'
          OR NEW.confirmed_at = ''
      )
    BEGIN
        SELECT RAISE(
            ABORT,
            'interview confirmation must be a one-time explicit user action'
        );
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_candidate_interview_event_binding_immutable
    BEFORE UPDATE ON candidate_interview_events
    WHEN NEW.event_id <> OLD.event_id
      OR NEW.opportunity_id <> OLD.opportunity_id
      OR NEW.company_name <> OLD.company_name
      OR NEW.job_title <> OLD.job_title
      OR NEW.round_name <> OLD.round_name
      OR NEW.event_type <> OLD.event_type
      OR NEW.attendance_mode <> OLD.attendance_mode
      OR NEW.location_address <> OLD.location_address
      OR NEW.meeting_url <> OLD.meeting_url
      OR NEW.starts_at <> OLD.starts_at
      OR NEW.ends_at <> OLD.ends_at
      OR NEW.timezone <> OLD.timezone
      OR NEW.response_deadline_at <> OLD.response_deadline_at
      OR NEW.travel_buffer_before_minutes <> OLD.travel_buffer_before_minutes
      OR NEW.travel_buffer_after_minutes <> OLD.travel_buffer_after_minutes
      OR NEW.proposed_by <> OLD.proposed_by
      OR NEW.source_conversation_id <> OLD.source_conversation_id
      OR NEW.source_message_fingerprint <> OLD.source_message_fingerprint
      OR NEW.created_at <> OLD.created_at
    BEGIN
        SELECT RAISE(ABORT, 'interview source and time binding is immutable');
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_candidate_interview_event_cas_update
    BEFORE UPDATE ON candidate_interview_events
    WHEN NEW.revision <> OLD.revision + 1
    BEGIN
        SELECT RAISE(ABORT, 'interview event revision must advance by one');
    END
    """,
    """
    CREATE TABLE IF NOT EXISTS candidate_preparation_budgets (
        budget_id TEXT PRIMARY KEY,
        profile_id TEXT NOT NULL,
        period_start TEXT NOT NULL,
        period_end TEXT NOT NULL,
        timezone TEXT NOT NULL,
        total_minutes INTEGER NOT NULL CHECK(total_minutes BETWEEN 0 AND 100800),
        daily_max_minutes INTEGER NOT NULL CHECK(
            daily_max_minutes BETWEEN 0 AND 1440
        ),
        minimum_break_minutes INTEGER NOT NULL CHECK(
            minimum_break_minutes BETWEEN 0 AND 240
        ),
        supersedes_budget_id TEXT,
        created_by TEXT NOT NULL CHECK(created_by = 'user'),
        revision INTEGER NOT NULL CHECK(revision >= 1),
        created_at TEXT NOT NULL,
        CHECK(supersedes_budget_id IS NULL OR supersedes_budget_id <> budget_id),
        FOREIGN KEY(supersedes_budget_id)
            REFERENCES candidate_preparation_budgets(budget_id) ON DELETE SET NULL
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_candidate_preparation_budgets_profile
    ON candidate_preparation_budgets(profile_id, created_at DESC, budget_id)
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_candidate_preparation_budget_append_only_update
    BEFORE UPDATE ON candidate_preparation_budgets
    BEGIN
        SELECT RAISE(ABORT, 'preparation budgets are immutable snapshots');
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_candidate_preparation_budget_append_only_delete
    BEFORE DELETE ON candidate_preparation_budgets
    BEGIN
        SELECT RAISE(ABORT, 'preparation budgets are immutable snapshots');
    END
    """,
    """
    CREATE TABLE IF NOT EXISTS candidate_preparation_windows (
        window_id TEXT PRIMARY KEY,
        budget_id TEXT NOT NULL,
        window_kind TEXT NOT NULL CHECK(
            window_kind IN ('available', 'unavailable', 'rest')
        ),
        starts_at TEXT NOT NULL,
        ends_at TEXT NOT NULL,
        timezone TEXT NOT NULL,
        note TEXT NOT NULL DEFAULT '',
        created_by TEXT NOT NULL CHECK(created_by = 'user'),
        created_at TEXT NOT NULL,
        FOREIGN KEY(budget_id)
            REFERENCES candidate_preparation_budgets(budget_id) ON DELETE RESTRICT
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_candidate_preparation_windows_budget
    ON candidate_preparation_windows(budget_id, starts_at, ends_at, window_id)
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_candidate_preparation_window_append_only_update
    BEFORE UPDATE ON candidate_preparation_windows
    BEGIN
        SELECT RAISE(ABORT, 'preparation windows are immutable snapshots');
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_candidate_preparation_window_append_only_delete
    BEFORE DELETE ON candidate_preparation_windows
    BEGIN
        SELECT RAISE(ABORT, 'preparation windows are immutable snapshots');
    END
    """,
    """
    CREATE TABLE IF NOT EXISTS candidate_learning_schedule_runs (
        run_id TEXT PRIMARY KEY,
        budget_id TEXT NOT NULL,
        supersedes_run_id TEXT,
        input_fingerprint TEXT NOT NULL CHECK(
            length(input_fingerprint) = 64
            AND lower(input_fingerprint) NOT GLOB '*[^0-9a-f]*'
        ),
        policy_version TEXT NOT NULL,
        total_budget_minutes INTEGER NOT NULL CHECK(total_budget_minutes >= 0),
        scheduled_minutes INTEGER NOT NULL CHECK(
            scheduled_minutes >= 0
            AND scheduled_minutes <= total_budget_minutes
        ),
        unscheduled_task_count INTEGER NOT NULL CHECK(unscheduled_task_count >= 0),
        created_by TEXT NOT NULL CHECK(
            created_by IN ('system', 'codex', 'deepseek', 'zhipu')
        ),
        created_at TEXT NOT NULL,
        CHECK(supersedes_run_id IS NULL OR supersedes_run_id <> run_id),
        FOREIGN KEY(budget_id)
            REFERENCES candidate_preparation_budgets(budget_id) ON DELETE RESTRICT,
        FOREIGN KEY(supersedes_run_id)
            REFERENCES candidate_learning_schedule_runs(run_id) ON DELETE SET NULL
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_candidate_learning_schedule_runs_budget
    ON candidate_learning_schedule_runs(budget_id, created_at DESC, run_id)
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_candidate_learning_schedule_run_append_only_update
    BEFORE UPDATE ON candidate_learning_schedule_runs
    BEGIN
        SELECT RAISE(ABORT, 'learning schedule runs are immutable');
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_candidate_learning_schedule_run_append_only_delete
    BEFORE DELETE ON candidate_learning_schedule_runs
    BEGIN
        SELECT RAISE(ABORT, 'learning schedule runs are immutable');
    END
    """,
    """
    CREATE TABLE IF NOT EXISTS candidate_scheduled_learning_tasks (
        task_id TEXT PRIMARY KEY,
        schedule_run_id TEXT NOT NULL,
        canonical_skill_key TEXT NOT NULL,
        task_type TEXT NOT NULL CHECK(
            task_type IN (
                'knowledge_card', 'concept_explanation', 'quick_notes',
                'project_recall', 'company_scenario', 'coding_practice',
                'mock_qa', 'error_review', 'spaced_review'
            )
        ),
        task_scope TEXT NOT NULL CHECK(
            task_scope IN ('shared_skill', 'company_specific', 'job_specific')
        ),
        title TEXT NOT NULL,
        why_learn TEXT NOT NULL,
        opportunity_ids_json TEXT NOT NULL CHECK(
            json_valid(opportunity_ids_json)
            AND json_type(opportunity_ids_json) = 'array'
            AND json_array_length(opportunity_ids_json) >= 1
        ),
        company_names_json TEXT NOT NULL CHECK(
            json_valid(company_names_json)
            AND json_type(company_names_json) = 'array'
            AND json_array_length(company_names_json) >= 1
        ),
        requirement_refs_json TEXT NOT NULL CHECK(
            json_valid(requirement_refs_json)
            AND json_type(requirement_refs_json) = 'array'
            AND json_array_length(requirement_refs_json) >= 1
        ),
        possible_questions_json TEXT NOT NULL CHECK(
            json_valid(possible_questions_json)
            AND json_type(possible_questions_json) = 'array'
        ),
        source_refs_json TEXT NOT NULL CHECK(
            json_valid(source_refs_json) AND json_type(source_refs_json) = 'array'
        ),
        mastery_evidence_refs_json TEXT NOT NULL CHECK(
            json_valid(mastery_evidence_refs_json)
            AND json_type(mastery_evidence_refs_json) = 'array'
        ),
        prerequisite_task_ids_json TEXT NOT NULL CHECK(
            json_valid(prerequisite_task_ids_json)
            AND json_type(prerequisite_task_ids_json) = 'array'
        ),
        estimated_minutes INTEGER NOT NULL CHECK(
            estimated_minutes BETWEEN 5 AND 1440
        ),
        due_at TEXT NOT NULL,
        scheduled_start_at TEXT NOT NULL DEFAULT '',
        scheduled_end_at TEXT NOT NULL DEFAULT '',
        status TEXT NOT NULL CHECK(
            status IN ('scheduled', 'unscheduled', 'completed', 'cancelled')
        ),
        unscheduled_reason TEXT NOT NULL DEFAULT '',
        role_value_score INTEGER NOT NULL CHECK(role_value_score BETWEEN 0 AND 100),
        pass_probability_score INTEGER NOT NULL CHECK(
            pass_probability_score BETWEEN 0 AND 100
        ),
        skill_reuse_count INTEGER NOT NULL CHECK(skill_reuse_count >= 1),
        priority_explanation TEXT NOT NULL,
        reused_from_task_id TEXT NOT NULL DEFAULT '',
        revision INTEGER NOT NULL CHECK(revision >= 1),
        created_by TEXT NOT NULL CHECK(
            created_by IN ('system', 'codex', 'deepseek', 'zhipu')
        ),
        completed_by TEXT NOT NULL DEFAULT '',
        completed_at TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        CHECK(
            (
                status IN ('scheduled', 'completed')
                AND scheduled_start_at <> ''
                AND scheduled_end_at <> ''
                AND unscheduled_reason = ''
            )
            OR (
                status = 'unscheduled'
                AND scheduled_start_at = ''
                AND scheduled_end_at = ''
                AND unscheduled_reason <> ''
            )
            OR (
                status = 'cancelled'
                AND scheduled_start_at = ''
                AND scheduled_end_at = ''
            )
        ),
        CHECK(
            (
                status = 'completed'
                AND completed_by IN ('user', 'practice', 'assessment')
                AND completed_at <> ''
                AND json_array_length(mastery_evidence_refs_json) >= 1
            )
            OR (
                status <> 'completed'
                AND completed_by = ''
                AND completed_at = ''
            )
        ),
        FOREIGN KEY(schedule_run_id)
            REFERENCES candidate_learning_schedule_runs(run_id) ON DELETE RESTRICT
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_candidate_scheduled_learning_tasks_run
    ON candidate_scheduled_learning_tasks(
        schedule_run_id, status, scheduled_start_at, task_id
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_candidate_scheduled_learning_tasks_skill
    ON candidate_scheduled_learning_tasks(
        canonical_skill_key, task_type, task_scope, created_at DESC, task_id
    )
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_candidate_learning_task_binding_immutable
    BEFORE UPDATE ON candidate_scheduled_learning_tasks
    WHEN NEW.task_id <> OLD.task_id
      OR NEW.schedule_run_id <> OLD.schedule_run_id
      OR NEW.canonical_skill_key <> OLD.canonical_skill_key
      OR NEW.task_type <> OLD.task_type
      OR NEW.task_scope <> OLD.task_scope
      OR NEW.title <> OLD.title
      OR NEW.why_learn <> OLD.why_learn
      OR NEW.opportunity_ids_json <> OLD.opportunity_ids_json
      OR NEW.company_names_json <> OLD.company_names_json
      OR NEW.requirement_refs_json <> OLD.requirement_refs_json
      OR NEW.possible_questions_json <> OLD.possible_questions_json
      OR NEW.source_refs_json <> OLD.source_refs_json
      OR NEW.prerequisite_task_ids_json <> OLD.prerequisite_task_ids_json
      OR NEW.estimated_minutes <> OLD.estimated_minutes
      OR NEW.due_at <> OLD.due_at
      OR NEW.scheduled_start_at <> OLD.scheduled_start_at
      OR NEW.scheduled_end_at <> OLD.scheduled_end_at
      OR NEW.unscheduled_reason <> OLD.unscheduled_reason
      OR NEW.role_value_score <> OLD.role_value_score
      OR NEW.pass_probability_score <> OLD.pass_probability_score
      OR NEW.skill_reuse_count <> OLD.skill_reuse_count
      OR NEW.priority_explanation <> OLD.priority_explanation
      OR NEW.reused_from_task_id <> OLD.reused_from_task_id
      OR NEW.created_by <> OLD.created_by
      OR NEW.created_at <> OLD.created_at
    BEGIN
        SELECT RAISE(ABORT, 'scheduled learning task planning fields are immutable');
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_candidate_learning_task_cas_update
    BEFORE UPDATE ON candidate_scheduled_learning_tasks
    WHEN NEW.revision <> OLD.revision + 1
    BEGIN
        SELECT RAISE(ABORT, 'scheduled learning task revision must advance by one');
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_candidate_learning_task_completion_insert
    BEFORE INSERT ON candidate_scheduled_learning_tasks
    WHEN NEW.status = 'completed'
    BEGIN
        SELECT RAISE(ABORT, 'tasks must be completed through evidence workflow');
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_candidate_learning_task_completion_update
    BEFORE UPDATE ON candidate_scheduled_learning_tasks
    WHEN NEW.status = 'completed'
      AND (
          OLD.status <> 'scheduled'
          OR NEW.completed_by NOT IN ('user', 'practice', 'assessment')
          OR NEW.completed_at = ''
          OR json_array_length(NEW.mastery_evidence_refs_json) < 1
      )
    BEGIN
        SELECT RAISE(
            ABORT,
            'only user/practice/assessment evidence may complete a scheduled task'
        );
    END
    """,
    """
    CREATE TABLE IF NOT EXISTS candidate_mastery_evidence (
        evidence_id TEXT PRIMARY KEY,
        task_id TEXT NOT NULL,
        evidence_type TEXT NOT NULL CHECK(
            evidence_type IN (
                'user_self_report', 'practice_result', 'assessment_score',
                'interview_evaluation'
            )
        ),
        source_ref TEXT NOT NULL,
        summary TEXT NOT NULL,
        score INTEGER CHECK(score IS NULL OR score BETWEEN 0 AND 100),
        created_by TEXT NOT NULL CHECK(
            created_by IN ('user', 'practice', 'assessment')
        ),
        created_at TEXT NOT NULL,
        FOREIGN KEY(task_id)
            REFERENCES candidate_scheduled_learning_tasks(task_id) ON DELETE RESTRICT
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_candidate_mastery_evidence_task
    ON candidate_mastery_evidence(task_id, created_at, evidence_id)
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_candidate_mastery_evidence_actor_insert
    BEFORE INSERT ON candidate_mastery_evidence
    WHEN NEW.created_by NOT IN ('user', 'practice', 'assessment')
    BEGIN
        SELECT RAISE(ABORT, 'AI cannot create candidate mastery evidence');
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_candidate_mastery_evidence_append_only_update
    BEFORE UPDATE ON candidate_mastery_evidence
    BEGIN
        SELECT RAISE(ABORT, 'mastery evidence is append-only');
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_candidate_mastery_evidence_append_only_delete
    BEFORE DELETE ON candidate_mastery_evidence
    BEGIN
        SELECT RAISE(ABORT, 'mastery evidence is append-only');
    END
    """,
    """
    CREATE TABLE IF NOT EXISTS candidate_schedule_audit_events (
        audit_id INTEGER PRIMARY KEY AUTOINCREMENT,
        entity_type TEXT NOT NULL CHECK(
            entity_type IN ('interview_event', 'budget', 'schedule_run', 'learning_task')
        ),
        entity_id TEXT NOT NULL,
        action TEXT NOT NULL,
        actor TEXT NOT NULL CHECK(
            actor IN (
                'user', 'system', 'hr', 'practice', 'assessment',
                'codex', 'deepseek', 'zhipu'
            )
        ),
        payload_json TEXT NOT NULL CHECK(
            json_valid(payload_json) AND json_type(payload_json) = 'object'
        ),
        created_at TEXT NOT NULL
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_candidate_schedule_audit_entity
    ON candidate_schedule_audit_events(
        entity_type, entity_id, audit_id
    )
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_candidate_schedule_audit_append_only_update
    BEFORE UPDATE ON candidate_schedule_audit_events
    BEGIN
        SELECT RAISE(ABORT, 'candidate schedule audit events are append-only');
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_candidate_schedule_audit_append_only_delete
    BEFORE DELETE ON candidate_schedule_audit_events
    BEGIN
        SELECT RAISE(ABORT, 'candidate schedule audit events are append-only');
    END
    """,
)

_DROP_ORDER = (
    "candidate_schedule_audit_events",
    "candidate_mastery_evidence",
    "candidate_scheduled_learning_tasks",
    "candidate_learning_schedule_runs",
    "candidate_preparation_windows",
    "candidate_preparation_budgets",
    "candidate_interview_events",
)


def _existing_objects(connection: sqlite3.Connection, object_type: str) -> set[str]:
    return {
        str(row[0])
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type = ?", (object_type,)
        )
    }


def _require_base_tables(connection: sqlite3.Connection) -> None:
    missing = sorted(_REQUIRED_BASE_TABLES - _existing_objects(connection, "table"))
    if missing:
        raise RuntimeError(
            "candidate interview schedule v20 requires base tables: "
            + ", ".join(missing)
        )


def verify_candidate_interview_schedule_schema(connection: sqlite3.Connection) -> None:
    existing_tables = _existing_objects(connection, "table")
    missing_tables = sorted(set(_REQUIRED_COLUMNS) - existing_tables)
    if missing_tables:
        raise RuntimeError(
            "candidate interview schedule v20 missing tables: "
            + ", ".join(missing_tables)
        )
    for table_name, required_columns in _REQUIRED_COLUMNS.items():
        current_columns = {
            str(row[1])
            for row in connection.execute(f"PRAGMA table_info({table_name})")
        }
        missing_columns = sorted(required_columns - current_columns)
        if missing_columns:
            raise RuntimeError(
                f"candidate interview schedule v20 table {table_name} missing columns: "
                + ", ".join(missing_columns)
            )
    missing_indexes = sorted(_REQUIRED_INDEXES - _existing_objects(connection, "index"))
    if missing_indexes:
        raise RuntimeError(
            "candidate interview schedule v20 missing indexes: "
            + ", ".join(missing_indexes)
        )
    missing_triggers = sorted(
        _REQUIRED_TRIGGERS - _existing_objects(connection, "trigger")
    )
    if missing_triggers:
        raise RuntimeError(
            "candidate interview schedule v20 missing triggers: "
            + ", ".join(missing_triggers)
        )


def apply_candidate_interview_schedule_schema(connection: sqlite3.Connection) -> None:
    """Install the additive v20 tables without changing ``user_version``."""

    _require_base_tables(connection)
    for statement in _SCHEMA_STATEMENTS:
        connection.execute(statement)
    verify_candidate_interview_schedule_schema(connection)


def apply_candidate_interview_schedule_schema_v20(
    connection: sqlite3.Connection,
) -> None:
    """Apply the formal migration only on the exact v19 predecessor."""

    current_version = int(connection.execute("PRAGMA user_version").fetchone()[0])
    if current_version not in {19, CANDIDATE_INTERVIEW_SCHEDULE_SCHEMA_VERSION}:
        raise RuntimeError(
            "candidate interview schedule v20 requires schema version exactly 19"
        )
    if current_version == CANDIDATE_INTERVIEW_SCHEDULE_SCHEMA_VERSION:
        migration = connection.execute(
            "SELECT migration_name FROM schema_migrations WHERE version = ?",
            (CANDIDATE_INTERVIEW_SCHEDULE_SCHEMA_VERSION,),
        ).fetchone()
        if migration is None or str(migration[0]) != (
            CANDIDATE_INTERVIEW_SCHEDULE_MIGRATION_NAME
        ):
            raise RuntimeError(
                "schema version 20 is owned by a different or incomplete migration"
            )
        verify_candidate_interview_schedule_schema(connection)
        return
    connection.execute("SAVEPOINT candidate_interview_schedule_schema_v20")
    try:
        apply_candidate_interview_schedule_schema(connection)
        connection.execute(
            """
            INSERT OR IGNORE INTO schema_migrations(
                version, migration_name, applied_at
            ) VALUES (?, ?, strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
            """,
            (
                CANDIDATE_INTERVIEW_SCHEDULE_SCHEMA_VERSION,
                CANDIDATE_INTERVIEW_SCHEDULE_MIGRATION_NAME,
            ),
        )
        migration = connection.execute(
            "SELECT migration_name FROM schema_migrations WHERE version = ?",
            (CANDIDATE_INTERVIEW_SCHEDULE_SCHEMA_VERSION,),
        ).fetchone()
        if migration is None or str(migration[0]) != (
            CANDIDATE_INTERVIEW_SCHEDULE_MIGRATION_NAME
        ):
            raise RuntimeError(
                "candidate interview schedule v20 migration identity mismatch"
            )
        connection.execute(
            f"PRAGMA user_version = {CANDIDATE_INTERVIEW_SCHEDULE_SCHEMA_VERSION}"
        )
        connection.execute("RELEASE SAVEPOINT candidate_interview_schedule_schema_v20")
    except Exception:
        connection.execute("ROLLBACK TO SAVEPOINT candidate_interview_schedule_schema_v20")
        connection.execute("RELEASE SAVEPOINT candidate_interview_schedule_schema_v20")
        raise


def rollback_candidate_interview_schedule_schema_v20(
    connection: sqlite3.Connection,
    *,
    allow_data_loss: bool = False,
) -> None:
    """Rollback v20 to exactly v19 after explicit data-loss approval."""

    if not allow_data_loss:
        raise PermissionError(
            "rolling back candidate schedule v20 discards interview, budget, plan, and mastery audit state"
        )
    current_version = int(connection.execute("PRAGMA user_version").fetchone()[0])
    if current_version != CANDIDATE_INTERVIEW_SCHEDULE_SCHEMA_VERSION:
        raise RuntimeError(
            "candidate interview schedule rollback requires schema version exactly 20"
        )
    migration = connection.execute(
        "SELECT migration_name FROM schema_migrations WHERE version = ?",
        (CANDIDATE_INTERVIEW_SCHEDULE_SCHEMA_VERSION,),
    ).fetchone()
    if migration is None or str(migration[0]) != (
        CANDIDATE_INTERVIEW_SCHEDULE_MIGRATION_NAME
    ):
        raise RuntimeError("candidate interview schedule v20 migration identity mismatch")
    connection.execute("SAVEPOINT rollback_candidate_interview_schedule_schema_v20")
    try:
        for trigger_name in _REQUIRED_TRIGGERS:
            connection.execute(f"DROP TRIGGER IF EXISTS {trigger_name}")
        for table_name in _DROP_ORDER:
            connection.execute(f"DROP TABLE IF EXISTS {table_name}")
        connection.execute(
            "DELETE FROM schema_migrations WHERE version = ?",
            (CANDIDATE_INTERVIEW_SCHEDULE_SCHEMA_VERSION,),
        )
        connection.execute("PRAGMA user_version = 19")
        connection.execute("RELEASE SAVEPOINT rollback_candidate_interview_schedule_schema_v20")
    except Exception:
        connection.execute("ROLLBACK TO SAVEPOINT rollback_candidate_interview_schedule_schema_v20")
        connection.execute("RELEASE SAVEPOINT rollback_candidate_interview_schedule_schema_v20")
        raise
