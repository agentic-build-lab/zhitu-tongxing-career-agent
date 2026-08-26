from __future__ import annotations

import sqlite3


CANDIDATE_CONTRIBUTION_HYPOTHESIS_SCHEMA_VERSION = 17
CANDIDATE_CONTRIBUTION_HYPOTHESIS_MIGRATION_NAME = (
    "candidate_contribution_hypotheses_and_learning_tasks"
)


CONTRIBUTION_HYPOTHESIS_SCHEMA_STATEMENTS = (
    """
    CREATE TABLE IF NOT EXISTS candidate_contribution_hypotheses (
        hypothesis_id TEXT PRIMARY KEY,
        profile_id TEXT NOT NULL,
        opportunity_id TEXT NOT NULL,
        source_evidence_id TEXT NOT NULL,
        source_claim_ids_json TEXT NOT NULL,
        source_fingerprint TEXT NOT NULL,
        trigger_kind TEXT NOT NULL CHECK(
            trigger_kind IN ('jd', 'hr_question', 'interview_direction')
        ),
        trigger_reference TEXT NOT NULL,
        trigger_text_hash TEXT NOT NULL,
        title TEXT NOT NULL,
        hypothesis_text TEXT NOT NULL,
        inference_basis_json TEXT NOT NULL,
        confidence INTEGER NOT NULL CHECK(confidence BETWEEN 0 AND 100),
        follow_up_points_json TEXT NOT NULL,
        review_topics_json TEXT NOT NULL,
        minimal_verification_tasks_json TEXT NOT NULL,
        status TEXT NOT NULL CHECK(
            status IN ('draft', 'needs_review', 'confirmed', 'rejected')
        ),
        revision INTEGER NOT NULL CHECK(revision >= 1),
        created_by TEXT NOT NULL CHECK(created_by IN ('system', 'codex', 'user')),
        confirmed_by TEXT NOT NULL DEFAULT '',
        rejection_reason TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        confirmed_at TEXT NOT NULL DEFAULT '',
        rejected_at TEXT NOT NULL DEFAULT '',
        FOREIGN KEY(opportunity_id) REFERENCES job_opportunities(opportunity_id)
            ON DELETE RESTRICT,
        FOREIGN KEY(source_evidence_id)
            REFERENCES candidate_evidence_records(evidence_id) ON DELETE RESTRICT,
        UNIQUE(
            opportunity_id, source_evidence_id, trigger_kind,
            trigger_reference, trigger_text_hash, source_fingerprint
        )
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_candidate_contribution_hypotheses_scope
    ON candidate_contribution_hypotheses(
        profile_id, opportunity_id, status, updated_at DESC, hypothesis_id
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS candidate_contribution_hypothesis_scopes (
        hypothesis_id TEXT NOT NULL,
        use_scope TEXT NOT NULL CHECK(
            use_scope IN ('analysis', 'resume', 'recruiter_chat', 'interview')
        ),
        granted_by TEXT NOT NULL CHECK(granted_by = 'user'),
        granted_at TEXT NOT NULL,
        PRIMARY KEY(hypothesis_id, use_scope),
        FOREIGN KEY(hypothesis_id)
            REFERENCES candidate_contribution_hypotheses(hypothesis_id)
            ON DELETE CASCADE
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS candidate_hypothesis_learning_tasks (
        task_id TEXT PRIMARY KEY,
        hypothesis_id TEXT NOT NULL,
        task_kind TEXT NOT NULL CHECK(
            task_kind IN (
                'review_checklist', 'deep_dive_question', 'minimal_verification'
            )
        ),
        content TEXT NOT NULL,
        source_fingerprint TEXT NOT NULL,
        status TEXT NOT NULL CHECK(status IN ('pending', 'completed', 'dismissed')),
        revision INTEGER NOT NULL CHECK(revision >= 1),
        completion_evidence TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        completed_at TEXT NOT NULL DEFAULT '',
        FOREIGN KEY(hypothesis_id)
            REFERENCES candidate_contribution_hypotheses(hypothesis_id)
            ON DELETE CASCADE,
        UNIQUE(hypothesis_id, task_kind, content, source_fingerprint)
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_candidate_hypothesis_learning_tasks_queue
    ON candidate_hypothesis_learning_tasks(status, updated_at, task_id)
    """,
    """
    CREATE TABLE IF NOT EXISTS candidate_contribution_hypothesis_events (
        event_id TEXT PRIMARY KEY,
        hypothesis_id TEXT NOT NULL,
        action TEXT NOT NULL,
        actor TEXT NOT NULL CHECK(actor IN ('system', 'codex', 'user')),
        from_status TEXT NOT NULL,
        to_status TEXT NOT NULL,
        before_fingerprint TEXT NOT NULL,
        after_fingerprint TEXT NOT NULL,
        metadata_json TEXT NOT NULL,
        created_at TEXT NOT NULL,
        FOREIGN KEY(hypothesis_id)
            REFERENCES candidate_contribution_hypotheses(hypothesis_id)
            ON DELETE RESTRICT
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_candidate_contribution_hypothesis_events
    ON candidate_contribution_hypothesis_events(hypothesis_id, created_at, event_id)
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_candidate_contribution_hypothesis_state_insert
    BEFORE INSERT ON candidate_contribution_hypotheses
    WHEN NOT (
        (
            NEW.status = 'confirmed'
            AND NEW.confirmed_by = 'user'
            AND NEW.confirmed_at <> ''
            AND NEW.rejection_reason = ''
            AND NEW.rejected_at = ''
        )
        OR (
            NEW.status = 'rejected'
            AND NEW.confirmed_by = ''
            AND NEW.confirmed_at = ''
            AND NEW.rejection_reason <> ''
            AND NEW.rejected_at <> ''
        )
        OR (
            NEW.status IN ('draft', 'needs_review')
            AND NEW.confirmed_by = ''
            AND NEW.confirmed_at = ''
            AND NEW.rejection_reason = ''
            AND NEW.rejected_at = ''
        )
    )
    BEGIN
        SELECT RAISE(ABORT, 'invalid contribution hypothesis lifecycle fields');
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_candidate_contribution_hypothesis_state_update
    BEFORE UPDATE ON candidate_contribution_hypotheses
    WHEN NOT (
        (
            NEW.status = 'confirmed'
            AND NEW.confirmed_by = 'user'
            AND NEW.confirmed_at <> ''
            AND NEW.rejection_reason = ''
            AND NEW.rejected_at = ''
        )
        OR (
            NEW.status = 'rejected'
            AND NEW.confirmed_by = ''
            AND NEW.confirmed_at = ''
            AND NEW.rejection_reason <> ''
            AND NEW.rejected_at <> ''
        )
        OR (
            NEW.status IN ('draft', 'needs_review')
            AND NEW.confirmed_by = ''
            AND NEW.confirmed_at = ''
            AND NEW.rejection_reason = ''
            AND NEW.rejected_at = ''
        )
    )
    BEGIN
        SELECT RAISE(ABORT, 'invalid contribution hypothesis lifecycle fields');
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_candidate_contribution_scope_confirmed_insert
    BEFORE INSERT ON candidate_contribution_hypothesis_scopes
    WHEN NOT EXISTS (
        SELECT 1 FROM candidate_contribution_hypotheses
        WHERE hypothesis_id = NEW.hypothesis_id
          AND status = 'confirmed'
          AND confirmed_by = 'user'
          AND confirmed_at <> ''
    )
    BEGIN
        SELECT RAISE(ABORT, 'use scope requires a user-confirmed hypothesis');
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_candidate_contribution_scope_parent_update
    BEFORE UPDATE ON candidate_contribution_hypotheses
    WHEN NEW.status <> 'confirmed' AND EXISTS (
        SELECT 1 FROM candidate_contribution_hypothesis_scopes
        WHERE hypothesis_id = NEW.hypothesis_id
    )
    BEGIN
        SELECT RAISE(ABORT, 'non-confirmed hypothesis cannot retain use scopes');
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_candidate_hypothesis_learning_task_state_insert
    BEFORE INSERT ON candidate_hypothesis_learning_tasks
    WHEN NOT (
        (NEW.status = 'completed' AND NEW.completion_evidence <> '' AND NEW.completed_at <> '')
        OR (NEW.status IN ('pending', 'dismissed') AND NEW.completion_evidence = '' AND NEW.completed_at = '')
    )
    BEGIN
        SELECT RAISE(ABORT, 'invalid hypothesis learning task lifecycle fields');
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_candidate_hypothesis_learning_task_state_update
    BEFORE UPDATE ON candidate_hypothesis_learning_tasks
    WHEN NOT (
        (NEW.status = 'completed' AND NEW.completion_evidence <> '' AND NEW.completed_at <> '')
        OR (NEW.status IN ('pending', 'dismissed') AND NEW.completion_evidence = '' AND NEW.completed_at = '')
    )
    BEGIN
        SELECT RAISE(ABORT, 'invalid hypothesis learning task lifecycle fields');
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_candidate_contribution_event_semantics_insert
    BEFORE INSERT ON candidate_contribution_hypothesis_events
    WHEN NOT (
        (
            NEW.action = 'generated'
            AND NEW.from_status = ''
            AND NEW.to_status = 'draft'
            AND NEW.before_fingerprint = ''
            AND length(NEW.after_fingerprint) = 64
        )
        OR (
            NEW.action = 'edited'
            AND NEW.actor = 'user'
            AND NEW.to_status = 'draft'
            AND length(NEW.before_fingerprint) = 64
            AND length(NEW.after_fingerprint) = 64
        )
        OR (
            NEW.action = 'marked_needs_review'
            AND NEW.actor = 'user'
            AND NEW.to_status = 'needs_review'
            AND length(NEW.before_fingerprint) = 64
            AND length(NEW.after_fingerprint) = 64
        )
        OR (
            NEW.action = 'confirmed_with_use_scopes'
            AND NEW.actor = 'user'
            AND NEW.to_status = 'confirmed'
            AND length(NEW.before_fingerprint) = 64
            AND length(NEW.after_fingerprint) = 64
        )
        OR (
            NEW.action = 'rejected'
            AND NEW.actor = 'user'
            AND NEW.to_status = 'rejected'
            AND length(NEW.before_fingerprint) = 64
            AND length(NEW.after_fingerprint) = 64
        )
        OR (
            NEW.action = 'learning_task_completed'
            AND NEW.actor = 'user'
            AND NEW.from_status = NEW.to_status
            AND length(NEW.before_fingerprint) = 64
            AND NEW.before_fingerprint = NEW.after_fingerprint
        )
    )
    BEGIN
        SELECT RAISE(ABORT, 'invalid contribution hypothesis event semantics');
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_candidate_contribution_event_append_only_update
    BEFORE UPDATE ON candidate_contribution_hypothesis_events
    BEGIN
        SELECT RAISE(ABORT, 'contribution hypothesis events are append-only');
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_candidate_contribution_event_append_only_delete
    BEFORE DELETE ON candidate_contribution_hypothesis_events
    BEGIN
        SELECT RAISE(ABORT, 'contribution hypothesis events are append-only');
    END
    """,
)


def apply_candidate_contribution_hypothesis_schema(
    connection: sqlite3.Connection,
) -> None:
    """Apply the additive hypothesis ledger inside the caller's transaction."""

    for statement in CONTRIBUTION_HYPOTHESIS_SCHEMA_STATEMENTS:
        connection.execute(statement)


def _table_exists(connection: sqlite3.Connection, table_name: str) -> bool:
    return (
        connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
            (table_name,),
        ).fetchone()
        is not None
    )


def apply_candidate_contribution_hypothesis_schema_v17(
    connection: sqlite3.Connection,
) -> None:
    """Install the contribution-hypothesis ledger as formal schema v17."""

    current_version = int(connection.execute("PRAGMA user_version").fetchone()[0])
    if current_version > CANDIDATE_CONTRIBUTION_HYPOTHESIS_SCHEMA_VERSION:
        raise RuntimeError("career database schema is newer than contribution hypotheses v17")
    connection.execute("SAVEPOINT candidate_contribution_hypothesis_v17")
    try:
        apply_candidate_contribution_hypothesis_schema(connection)
        if _table_exists(connection, "schema_migrations"):
            connection.execute(
                """
                INSERT OR IGNORE INTO schema_migrations(
                    version, migration_name, applied_at
                ) VALUES (?, ?, strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
                """,
                (
                    CANDIDATE_CONTRIBUTION_HYPOTHESIS_SCHEMA_VERSION,
                    CANDIDATE_CONTRIBUTION_HYPOTHESIS_MIGRATION_NAME,
                ),
            )
        connection.execute(
            f"PRAGMA user_version = {CANDIDATE_CONTRIBUTION_HYPOTHESIS_SCHEMA_VERSION}"
        )
        connection.execute("RELEASE SAVEPOINT candidate_contribution_hypothesis_v17")
    except Exception:
        connection.execute("ROLLBACK TO SAVEPOINT candidate_contribution_hypothesis_v17")
        connection.execute("RELEASE SAVEPOINT candidate_contribution_hypothesis_v17")
        raise


def rollback_candidate_contribution_hypothesis_schema_v17(
    connection: sqlite3.Connection,
    *,
    allow_data_loss: bool = False,
) -> None:
    if not allow_data_loss:
        raise PermissionError(
            "rolling back contribution hypotheses v17 discards hypotheses, scopes, learning tasks and audit events"
        )
    connection.execute("SAVEPOINT rollback_candidate_contribution_hypothesis_v17")
    try:
        for table_name in (
            "candidate_contribution_hypothesis_events",
            "candidate_hypothesis_learning_tasks",
            "candidate_contribution_hypothesis_scopes",
            "candidate_contribution_hypotheses",
        ):
            connection.execute(f"DROP TABLE IF EXISTS {table_name}")
        if _table_exists(connection, "schema_migrations"):
            connection.execute(
                "DELETE FROM schema_migrations WHERE version = ?",
                (CANDIDATE_CONTRIBUTION_HYPOTHESIS_SCHEMA_VERSION,),
            )
        connection.execute("PRAGMA user_version = 16")
        connection.execute(
            "RELEASE SAVEPOINT rollback_candidate_contribution_hypothesis_v17"
        )
    except Exception:
        connection.execute(
            "ROLLBACK TO SAVEPOINT rollback_candidate_contribution_hypothesis_v17"
        )
        connection.execute(
            "RELEASE SAVEPOINT rollback_candidate_contribution_hypothesis_v17"
        )
        raise
