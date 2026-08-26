from __future__ import annotations

import sqlite3

from .candidate_communication_models import (
    COMMUNICATION_MIGRATION_NAME,
    COMMUNICATION_SCHEMA_VERSION,
    QUEUE_CONSEQUENCE,
)


_REQUIRED_BASE_TABLES = {
    "job_opportunities",
    "candidate_evidence_records",
    "candidate_claims",
    "company_research_evidence",
    "job_requirements",
    "schema_migrations",
}

_TABLE_COLUMNS: dict[str, set[str]] = {
    "candidate_communication_drafts": {
        "draft_id",
        "profile_id",
        "opportunity_id",
        "conversation_key",
        "inbound_message_id",
        "inbound_message_fingerprint",
        "inbound_received_at",
        "question_category",
        "communication_kind",
        "status",
        "current_version_id",
        "revision",
        "created_at",
        "updated_at",
    },
    "candidate_communication_versions": {
        "version_id",
        "draft_id",
        "version_number",
        "parent_version_id",
        "change_kind",
        "tone",
        "direct_response",
        "related_evidence_json",
        "company_connection",
        "light_question",
        "body_text",
        "candidate_claim_ids_json",
        "research_evidence_ids_json",
        "requirement_ids_json",
        "missing_facts_json",
        "pending_hypotheses_json",
        "requirement_handoffs_json",
        "learning_handoffs_json",
        "required_confirmations_json",
        "confirmed_sensitive_fields_json",
        "content_json",
        "content_fingerprint",
        "candidate_facts_fingerprint",
        "opportunity_source_fingerprint",
        "requirements_fingerprint",
        "research_evidence_fingerprint",
        "style_profile_fingerprint",
        "inbound_message_fingerprint",
        "analysis_context_fingerprint",
        "bindings_json",
        "quality_audit_json",
        "quality_blocker_count",
        "created_by",
        "external_write",
        "created_at",
    },
    "candidate_communication_queue_intents": {
        "queue_intent_id",
        "draft_id",
        "version_id",
        "approved_by",
        "status",
        "content_fingerprint",
        "candidate_facts_fingerprint",
        "opportunity_source_fingerprint",
        "analysis_context_fingerprint",
        "inbound_message_fingerprint",
        "confirmed_sensitive_fields_json",
        "consequence",
        "external_write",
        "created_at",
    },
    "candidate_communication_events": {
        "event_id",
        "draft_id",
        "event_sequence",
        "event_type",
        "actor",
        "version_id",
        "from_status",
        "to_status",
        "content_fingerprint",
        "consequence",
        "external_write",
        "created_at",
    },
    "candidate_language_style_samples": {
        "sample_id",
        "profile_id",
        "source_kind",
        "source_reference",
        "sample_text",
        "sample_fingerprint",
        "actor",
        "created_at",
    },
    "candidate_communication_handoffs": {
        "handoff_id",
        "draft_id",
        "handoff_kind",
        "source_message_fingerprint",
        "topic",
        "detail",
        "status",
        "candidate_fact",
        "external_write",
        "created_at",
    },
}

_TRIGGERS = {
    "trg_candidate_communication_draft_initial_state",
    "trg_candidate_communication_draft_binding_immutable",
    "trg_candidate_communication_draft_cas_update",
    "trg_candidate_communication_version_binding_insert",
    "trg_candidate_communication_version_append_only_update",
    "trg_candidate_communication_version_append_only_delete",
    "trg_candidate_communication_queue_binding_insert",
    "trg_candidate_communication_queue_append_only_update",
    "trg_candidate_communication_queue_append_only_delete",
    "trg_candidate_communication_event_semantics_insert",
    "trg_candidate_communication_event_append_only_update",
    "trg_candidate_communication_event_append_only_delete",
    "trg_candidate_language_style_sample_provenance",
    "trg_candidate_language_style_sample_append_only_update",
    "trg_candidate_language_style_sample_append_only_delete",
    "trg_candidate_communication_handoff_semantics_insert",
    "trg_candidate_communication_handoff_append_only_update",
    "trg_candidate_communication_handoff_append_only_delete",
}

_INDEXES = {
    "idx_candidate_communication_conversation_latest",
    "idx_candidate_communication_versions_draft",
    "idx_candidate_communication_events_draft",
    "idx_candidate_language_style_samples_profile",
    "idx_candidate_communication_handoffs_draft",
}


def _quoted(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


_QUEUE_CONSEQUENCE_SQL = _quoted(QUEUE_CONSEQUENCE)

_SCHEMA_STATEMENTS = (
    """
    CREATE TABLE IF NOT EXISTS candidate_communication_drafts (
        draft_id TEXT PRIMARY KEY,
        profile_id TEXT NOT NULL,
        opportunity_id TEXT NOT NULL,
        conversation_key TEXT NOT NULL,
        inbound_message_id TEXT NOT NULL,
        inbound_message_fingerprint TEXT NOT NULL CHECK(length(inbound_message_fingerprint) = 64),
        inbound_received_at TEXT NOT NULL,
        question_category TEXT NOT NULL,
        communication_kind TEXT NOT NULL CHECK(communication_kind IN ('initial_outreach', 'hr_reply')),
        status TEXT NOT NULL CHECK(status IN ('local_draft', 'approved_for_queue')),
        current_version_id TEXT NOT NULL,
        revision INTEGER NOT NULL CHECK(revision >= 1),
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        UNIQUE(conversation_key, inbound_message_id),
        FOREIGN KEY(opportunity_id) REFERENCES job_opportunities(opportunity_id) ON DELETE RESTRICT
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS candidate_communication_versions (
        version_id TEXT PRIMARY KEY,
        draft_id TEXT NOT NULL,
        version_number INTEGER NOT NULL CHECK(version_number >= 1),
        parent_version_id TEXT,
        change_kind TEXT NOT NULL CHECK(change_kind IN ('generated', 'regenerated', 'user_edit')),
        tone TEXT NOT NULL CHECK(tone IN ('concise_direct', 'professional_technical', 'traditional_industry_intelligent')),
        direct_response TEXT NOT NULL,
        related_evidence_json TEXT NOT NULL CHECK(json_valid(related_evidence_json)),
        company_connection TEXT NOT NULL,
        light_question TEXT NOT NULL,
        body_text TEXT NOT NULL CHECK(length(body_text) > 0 AND length(body_text) <= 2400),
        candidate_claim_ids_json TEXT NOT NULL CHECK(json_valid(candidate_claim_ids_json)),
        research_evidence_ids_json TEXT NOT NULL CHECK(json_valid(research_evidence_ids_json)),
        requirement_ids_json TEXT NOT NULL CHECK(json_valid(requirement_ids_json)),
        missing_facts_json TEXT NOT NULL CHECK(json_valid(missing_facts_json)),
        pending_hypotheses_json TEXT NOT NULL CHECK(json_valid(pending_hypotheses_json)),
        requirement_handoffs_json TEXT NOT NULL CHECK(json_valid(requirement_handoffs_json)),
        learning_handoffs_json TEXT NOT NULL CHECK(json_valid(learning_handoffs_json)),
        required_confirmations_json TEXT NOT NULL CHECK(json_valid(required_confirmations_json)),
        confirmed_sensitive_fields_json TEXT NOT NULL CHECK(json_valid(confirmed_sensitive_fields_json)),
        content_json TEXT NOT NULL CHECK(json_valid(content_json)),
        content_fingerprint TEXT NOT NULL CHECK(length(content_fingerprint) = 64),
        candidate_facts_fingerprint TEXT NOT NULL CHECK(length(candidate_facts_fingerprint) = 64),
        opportunity_source_fingerprint TEXT NOT NULL CHECK(length(opportunity_source_fingerprint) = 64),
        requirements_fingerprint TEXT NOT NULL CHECK(length(requirements_fingerprint) = 64),
        research_evidence_fingerprint TEXT NOT NULL CHECK(length(research_evidence_fingerprint) = 64),
        style_profile_fingerprint TEXT NOT NULL CHECK(length(style_profile_fingerprint) = 64),
        inbound_message_fingerprint TEXT NOT NULL CHECK(length(inbound_message_fingerprint) = 64),
        analysis_context_fingerprint TEXT NOT NULL CHECK(length(analysis_context_fingerprint) = 64),
        bindings_json TEXT NOT NULL CHECK(json_valid(bindings_json)),
        quality_audit_json TEXT NOT NULL CHECK(json_valid(quality_audit_json)),
        quality_blocker_count INTEGER NOT NULL CHECK(quality_blocker_count >= 0),
        created_by TEXT NOT NULL CHECK(created_by IN ('system', 'reasoner', 'user')),
        external_write INTEGER NOT NULL DEFAULT 0 CHECK(external_write = 0),
        created_at TEXT NOT NULL,
        UNIQUE(draft_id, version_number),
        FOREIGN KEY(draft_id) REFERENCES candidate_communication_drafts(draft_id)
            DEFERRABLE INITIALLY DEFERRED,
        FOREIGN KEY(parent_version_id) REFERENCES candidate_communication_versions(version_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS candidate_communication_queue_intents (
        queue_intent_id TEXT PRIMARY KEY,
        draft_id TEXT NOT NULL UNIQUE,
        version_id TEXT NOT NULL UNIQUE,
        approved_by TEXT NOT NULL CHECK(approved_by = 'user'),
        status TEXT NOT NULL CHECK(status = 'awaiting_unified_executor'),
        content_fingerprint TEXT NOT NULL CHECK(length(content_fingerprint) = 64),
        candidate_facts_fingerprint TEXT NOT NULL CHECK(length(candidate_facts_fingerprint) = 64),
        opportunity_source_fingerprint TEXT NOT NULL CHECK(length(opportunity_source_fingerprint) = 64),
        analysis_context_fingerprint TEXT NOT NULL CHECK(length(analysis_context_fingerprint) = 64),
        inbound_message_fingerprint TEXT NOT NULL CHECK(length(inbound_message_fingerprint) = 64),
        confirmed_sensitive_fields_json TEXT NOT NULL CHECK(json_valid(confirmed_sensitive_fields_json)),
        consequence TEXT NOT NULL CHECK(consequence = """ + _QUEUE_CONSEQUENCE_SQL + """),
        external_write INTEGER NOT NULL DEFAULT 0 CHECK(external_write = 0),
        created_at TEXT NOT NULL,
        FOREIGN KEY(draft_id) REFERENCES candidate_communication_drafts(draft_id) ON DELETE RESTRICT,
        FOREIGN KEY(version_id) REFERENCES candidate_communication_versions(version_id) ON DELETE RESTRICT
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS candidate_communication_events (
        event_id TEXT PRIMARY KEY,
        draft_id TEXT NOT NULL,
        event_sequence INTEGER NOT NULL CHECK(event_sequence >= 1),
        event_type TEXT NOT NULL CHECK(event_type IN ('draft_saved', 'draft_regenerated', 'draft_user_edited', 'approved_for_queue')),
        actor TEXT NOT NULL CHECK(actor IN ('system', 'reasoner', 'user')),
        version_id TEXT NOT NULL,
        from_status TEXT NOT NULL,
        to_status TEXT NOT NULL,
        content_fingerprint TEXT NOT NULL CHECK(length(content_fingerprint) = 64),
        consequence TEXT NOT NULL,
        external_write INTEGER NOT NULL DEFAULT 0 CHECK(external_write = 0),
        created_at TEXT NOT NULL,
        UNIQUE(draft_id, event_sequence),
        FOREIGN KEY(draft_id) REFERENCES candidate_communication_drafts(draft_id) ON DELETE RESTRICT,
        FOREIGN KEY(version_id) REFERENCES candidate_communication_versions(version_id) ON DELETE RESTRICT
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS candidate_language_style_samples (
        sample_id TEXT PRIMARY KEY,
        profile_id TEXT NOT NULL,
        source_kind TEXT NOT NULL CHECK(source_kind IN ('user_provided', 'approved_history')),
        source_reference TEXT NOT NULL DEFAULT '',
        sample_text TEXT NOT NULL CHECK(length(sample_text) BETWEEN 2 AND 4000),
        sample_fingerprint TEXT NOT NULL CHECK(length(sample_fingerprint) = 64),
        actor TEXT NOT NULL CHECK(actor = 'user'),
        created_at TEXT NOT NULL,
        UNIQUE(profile_id, source_kind, sample_fingerprint)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS candidate_communication_handoffs (
        handoff_id TEXT PRIMARY KEY,
        draft_id TEXT NOT NULL,
        handoff_kind TEXT NOT NULL CHECK(handoff_kind IN ('requirement', 'learning')),
        source_message_fingerprint TEXT NOT NULL CHECK(length(source_message_fingerprint) = 64),
        topic TEXT NOT NULL,
        detail TEXT NOT NULL,
        status TEXT NOT NULL CHECK(status = 'proposed'),
        candidate_fact INTEGER NOT NULL DEFAULT 0 CHECK(candidate_fact = 0),
        external_write INTEGER NOT NULL DEFAULT 0 CHECK(external_write = 0),
        created_at TEXT NOT NULL,
        FOREIGN KEY(draft_id) REFERENCES candidate_communication_drafts(draft_id) ON DELETE RESTRICT
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_candidate_communication_conversation_latest
    ON candidate_communication_drafts(conversation_key, inbound_received_at DESC, created_at DESC)
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_candidate_communication_versions_draft
    ON candidate_communication_versions(draft_id, version_number DESC)
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_candidate_communication_events_draft
    ON candidate_communication_events(draft_id, event_sequence)
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_candidate_language_style_samples_profile
    ON candidate_language_style_samples(profile_id, created_at, sample_id)
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_candidate_communication_handoffs_draft
    ON candidate_communication_handoffs(draft_id, handoff_kind, created_at)
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_candidate_communication_draft_initial_state
    BEFORE INSERT ON candidate_communication_drafts
    BEGIN
        SELECT CASE
            WHEN NEW.status <> 'local_draft' OR NEW.revision <> 1
            THEN RAISE(ABORT, 'communication draft must start local at revision 1')
        END;
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_candidate_communication_draft_binding_immutable
    BEFORE UPDATE ON candidate_communication_drafts
    BEGIN
        SELECT CASE
            WHEN NEW.profile_id <> OLD.profile_id
              OR NEW.opportunity_id <> OLD.opportunity_id
              OR NEW.conversation_key <> OLD.conversation_key
              OR NEW.inbound_message_id <> OLD.inbound_message_id
              OR NEW.inbound_message_fingerprint <> OLD.inbound_message_fingerprint
              OR NEW.inbound_received_at <> OLD.inbound_received_at
              OR NEW.question_category <> OLD.question_category
              OR NEW.communication_kind <> OLD.communication_kind
              OR NEW.created_at <> OLD.created_at
            THEN RAISE(ABORT, 'communication draft bindings are immutable')
        END;
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_candidate_communication_draft_cas_update
    BEFORE UPDATE ON candidate_communication_drafts
    BEGIN
        SELECT CASE
            WHEN NEW.revision <> OLD.revision + 1
            THEN RAISE(ABORT, 'communication draft CAS revision mismatch')
        END;
        SELECT CASE
            WHEN OLD.status <> 'local_draft'
            THEN RAISE(ABORT, 'approved communication draft is frozen')
        END;
        SELECT CASE
            WHEN NEW.status NOT IN ('local_draft', 'approved_for_queue')
            THEN RAISE(ABORT, 'invalid communication draft transition')
        END;
        SELECT CASE
            WHEN NOT EXISTS (
                SELECT 1 FROM candidate_communication_versions AS version
                WHERE version.version_id = NEW.current_version_id
                  AND version.draft_id = NEW.draft_id
            )
            THEN RAISE(ABORT, 'current communication version does not belong to draft')
        END;
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_candidate_communication_version_binding_insert
    BEFORE INSERT ON candidate_communication_versions
    BEGIN
        SELECT CASE
            WHEN NOT EXISTS (
                SELECT 1 FROM candidate_communication_drafts AS draft
                WHERE draft.draft_id = NEW.draft_id
                  AND draft.status = 'local_draft'
                  AND draft.inbound_message_fingerprint = NEW.inbound_message_fingerprint
            )
            THEN RAISE(ABORT, 'communication version must bind an active local draft and exact message')
        END;
        SELECT CASE
            WHEN NEW.version_number = 1 AND COALESCE(NEW.parent_version_id, '') <> ''
            THEN RAISE(ABORT, 'first communication version cannot have parent')
        END;
        SELECT CASE
            WHEN NEW.version_number = 1 AND EXISTS (
                SELECT 1 FROM candidate_communication_versions WHERE draft_id = NEW.draft_id
            )
            THEN RAISE(ABORT, 'duplicate first communication version')
        END;
        SELECT CASE
            WHEN NEW.version_number > 1 AND NOT EXISTS (
                SELECT 1 FROM candidate_communication_drafts AS draft
                JOIN candidate_communication_versions AS parent
                  ON parent.version_id = draft.current_version_id
                WHERE draft.draft_id = NEW.draft_id
                  AND parent.version_id = NEW.parent_version_id
                  AND parent.draft_id = NEW.draft_id
                  AND NEW.version_number = parent.version_number + 1
            )
            THEN RAISE(ABORT, 'communication version parent or sequence mismatch')
        END;
        SELECT CASE
            WHEN NEW.change_kind = 'user_edit' AND NEW.created_by <> 'user'
            THEN RAISE(ABORT, 'user edit must be authored by user')
        END;
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_candidate_communication_version_append_only_update
    BEFORE UPDATE ON candidate_communication_versions
    BEGIN
        SELECT RAISE(ABORT, 'communication versions are append only');
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_candidate_communication_version_append_only_delete
    BEFORE DELETE ON candidate_communication_versions
    BEGIN
        SELECT RAISE(ABORT, 'communication versions are append only');
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_candidate_communication_queue_binding_insert
    BEFORE INSERT ON candidate_communication_queue_intents
    BEGIN
        SELECT CASE
            WHEN NEW.approved_by <> 'user' OR NEW.external_write <> 0
            THEN RAISE(ABORT, 'queue approval must be local and user-authored')
        END;
        SELECT CASE
            WHEN NEW.consequence <> """ + _QUEUE_CONSEQUENCE_SQL + """
            THEN RAISE(ABORT, 'queue consequence disclosure mismatch')
        END;
        SELECT CASE
            WHEN NOT EXISTS (
                SELECT 1
                FROM candidate_communication_drafts AS draft
                JOIN candidate_communication_versions AS version
                  ON version.version_id = draft.current_version_id
                WHERE draft.draft_id = NEW.draft_id
                  AND draft.status = 'approved_for_queue'
                  AND version.version_id = NEW.version_id
                  AND version.quality_blocker_count = 0
                  AND json_array_length(version.missing_facts_json) = 0
                  AND version.content_fingerprint = NEW.content_fingerprint
                  AND version.candidate_facts_fingerprint = NEW.candidate_facts_fingerprint
                  AND version.opportunity_source_fingerprint = NEW.opportunity_source_fingerprint
                  AND version.analysis_context_fingerprint = NEW.analysis_context_fingerprint
                  AND version.inbound_message_fingerprint = NEW.inbound_message_fingerprint
                  AND version.confirmed_sensitive_fields_json = NEW.confirmed_sensitive_fields_json
                  AND NOT EXISTS (
                    SELECT 1 FROM json_each(version.required_confirmations_json) AS required
                    WHERE required.value NOT IN (
                        SELECT confirmed.value
                        FROM json_each(NEW.confirmed_sensitive_fields_json) AS confirmed
                    )
                  )
            )
            THEN RAISE(ABORT, 'queue approval bindings, quality or confirmations mismatch')
        END;
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_candidate_communication_queue_append_only_update
    BEFORE UPDATE ON candidate_communication_queue_intents
    BEGIN
        SELECT RAISE(ABORT, 'communication queue intents are append only');
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_candidate_communication_queue_append_only_delete
    BEFORE DELETE ON candidate_communication_queue_intents
    BEGIN
        SELECT RAISE(ABORT, 'communication queue intents are append only');
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_candidate_communication_event_semantics_insert
    BEFORE INSERT ON candidate_communication_events
    BEGIN
        SELECT CASE
            WHEN NEW.event_sequence <> COALESCE((
                SELECT MAX(event_sequence) + 1
                FROM candidate_communication_events
                WHERE draft_id = NEW.draft_id
            ), 1)
            THEN RAISE(ABORT, 'communication event sequence mismatch')
        END;
        SELECT CASE
            WHEN NEW.external_write <> 0
            THEN RAISE(ABORT, 'communication events cannot be external writes')
        END;
        SELECT CASE
            WHEN NOT EXISTS (
                SELECT 1 FROM candidate_communication_versions AS version
                WHERE version.version_id = NEW.version_id
                  AND version.draft_id = NEW.draft_id
                  AND version.content_fingerprint = NEW.content_fingerprint
            )
            THEN RAISE(ABORT, 'communication event version binding mismatch')
        END;
        SELECT CASE
            WHEN NEW.event_type = 'approved_for_queue'
              AND (NEW.actor <> 'user' OR NEW.to_status <> 'approved_for_queue')
            THEN RAISE(ABORT, 'approved queue event must be user-authored')
        END;
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_candidate_communication_event_append_only_update
    BEFORE UPDATE ON candidate_communication_events
    BEGIN
        SELECT RAISE(ABORT, 'communication events are append only');
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_candidate_communication_event_append_only_delete
    BEFORE DELETE ON candidate_communication_events
    BEGIN
        SELECT RAISE(ABORT, 'communication events are append only');
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_candidate_language_style_sample_provenance
    BEFORE INSERT ON candidate_language_style_samples
    BEGIN
        SELECT CASE
            WHEN NEW.actor <> 'user'
              OR NEW.source_kind NOT IN ('user_provided', 'approved_history')
            THEN RAISE(ABORT, 'style sample provenance is not user-authorized')
        END;
        SELECT CASE
            WHEN NEW.source_kind = 'approved_history'
              AND NOT EXISTS (
                  SELECT 1
                  FROM candidate_communication_queue_intents AS queue
                  JOIN candidate_communication_versions AS version
                    ON version.version_id = queue.version_id
                  JOIN candidate_communication_drafts AS draft
                    ON draft.draft_id = queue.draft_id
                  WHERE version.version_id = NEW.source_reference
                    AND version.body_text = NEW.sample_text
                    AND draft.profile_id = NEW.profile_id
              )
            THEN RAISE(ABORT, 'approved history style sample lacks approval evidence')
        END;
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_candidate_language_style_sample_append_only_update
    BEFORE UPDATE ON candidate_language_style_samples
    BEGIN
        SELECT RAISE(ABORT, 'language style samples are append only');
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_candidate_language_style_sample_append_only_delete
    BEFORE DELETE ON candidate_language_style_samples
    BEGIN
        SELECT RAISE(ABORT, 'language style samples are append only');
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_candidate_communication_handoff_semantics_insert
    BEFORE INSERT ON candidate_communication_handoffs
    BEGIN
        SELECT CASE
            WHEN NEW.candidate_fact <> 0 OR NEW.external_write <> 0 OR NEW.status <> 'proposed'
            THEN RAISE(ABORT, 'HR question handoff must remain proposed non-fact local data')
        END;
        SELECT CASE
            WHEN NOT EXISTS (
                SELECT 1 FROM candidate_communication_drafts AS draft
                WHERE draft.draft_id = NEW.draft_id
                  AND draft.inbound_message_fingerprint = NEW.source_message_fingerprint
            )
            THEN RAISE(ABORT, 'HR question handoff source message mismatch')
        END;
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_candidate_communication_handoff_append_only_update
    BEFORE UPDATE ON candidate_communication_handoffs
    BEGIN
        SELECT RAISE(ABORT, 'communication handoffs are append only');
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_candidate_communication_handoff_append_only_delete
    BEFORE DELETE ON candidate_communication_handoffs
    BEGIN
        SELECT RAISE(ABORT, 'communication handoffs are append only');
    END
    """,
)

_DROP_ORDER = (
    "candidate_communication_handoffs",
    "candidate_language_style_samples",
    "candidate_communication_events",
    "candidate_communication_queue_intents",
    "candidate_communication_versions",
    "candidate_communication_drafts",
)


def _table_exists(connection: sqlite3.Connection, table_name: str) -> bool:
    return (
        connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
            (table_name,),
        ).fetchone()
        is not None
    )


def _require_base_tables(connection: sqlite3.Connection) -> None:
    existing = {
        str(row[0])
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        )
    }
    missing = sorted(_REQUIRED_BASE_TABLES - existing)
    if missing:
        raise RuntimeError(
            "candidate communication v19 requires career v18 tables: "
            + ", ".join(missing)
        )


def verify_candidate_communication_schema(
    connection: sqlite3.Connection,
) -> None:
    existing_tables = {
        str(row[0])
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        )
    }
    missing_tables = sorted(set(_TABLE_COLUMNS) - existing_tables)
    if missing_tables:
        raise RuntimeError(
            "candidate communication v19 missing tables: "
            + ", ".join(missing_tables)
        )
    for table_name, required_columns in _TABLE_COLUMNS.items():
        present = {
            str(row[1])
            for row in connection.execute(f"PRAGMA table_info({table_name})")
        }
        missing_columns = sorted(required_columns - present)
        if missing_columns:
            raise RuntimeError(
                f"candidate communication v19 table {table_name} missing columns: "
                + ", ".join(missing_columns)
            )
    triggers = {
        str(row[0])
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'trigger'"
        )
    }
    missing_triggers = sorted(_TRIGGERS - triggers)
    if missing_triggers:
        raise RuntimeError(
            "candidate communication v19 missing triggers: "
            + ", ".join(missing_triggers)
        )
    indexes = {
        str(row[0])
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'index'"
        )
    }
    missing_indexes = sorted(_INDEXES - indexes)
    if missing_indexes:
        raise RuntimeError(
            "candidate communication v19 missing indexes: "
            + ", ".join(missing_indexes)
        )


def apply_candidate_communication_schema(connection: sqlite3.Connection) -> None:
    """Install additive candidate-only communication tables without version change."""

    _require_base_tables(connection)
    for statement in _SCHEMA_STATEMENTS:
        connection.execute(statement)
    verify_candidate_communication_schema(connection)


def apply_candidate_communication_schema_v19(
    connection: sqlite3.Connection,
) -> None:
    """Apply v19 only on a v18 database; repeated v19 calls are identity-checked."""

    current_version = int(connection.execute("PRAGMA user_version").fetchone()[0])
    if current_version > COMMUNICATION_SCHEMA_VERSION:
        raise RuntimeError("career database schema is newer than communication v19")
    if current_version < 18:
        raise RuntimeError("candidate communication v19 requires schema v18")
    connection.execute("SAVEPOINT candidate_communication_schema_v19")
    try:
        apply_candidate_communication_schema(connection)
        connection.execute(
            """
            INSERT OR IGNORE INTO schema_migrations(
                version, migration_name, applied_at
            ) VALUES (?, ?, strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
            """,
            (COMMUNICATION_SCHEMA_VERSION, COMMUNICATION_MIGRATION_NAME),
        )
        migration = connection.execute(
            "SELECT migration_name FROM schema_migrations WHERE version = ?",
            (COMMUNICATION_SCHEMA_VERSION,),
        ).fetchone()
        if migration is None or str(migration[0]) != COMMUNICATION_MIGRATION_NAME:
            raise RuntimeError("candidate communication v19 migration identity mismatch")
        connection.execute(f"PRAGMA user_version = {COMMUNICATION_SCHEMA_VERSION}")
        connection.execute("RELEASE SAVEPOINT candidate_communication_schema_v19")
    except Exception:
        connection.execute("ROLLBACK TO SAVEPOINT candidate_communication_schema_v19")
        connection.execute("RELEASE SAVEPOINT candidate_communication_schema_v19")
        raise


def rollback_candidate_communication_schema_v19(
    connection: sqlite3.Connection,
    *,
    allow_data_loss: bool = False,
) -> None:
    """Rollback exactly v19 to v18 after explicit acknowledgement."""

    if not allow_data_loss:
        raise PermissionError(
            "rolling back communication v19 discards local drafts, versions, approvals, style samples and handoffs"
        )
    current_version = int(connection.execute("PRAGMA user_version").fetchone()[0])
    if current_version != COMMUNICATION_SCHEMA_VERSION:
        raise RuntimeError(
            "candidate communication v19 rollback requires schema version exactly 19"
        )
    migration = connection.execute(
        "SELECT migration_name FROM schema_migrations WHERE version = ?",
        (COMMUNICATION_SCHEMA_VERSION,),
    ).fetchone()
    if migration is None or str(migration[0]) != COMMUNICATION_MIGRATION_NAME:
        raise RuntimeError("candidate communication v19 migration identity mismatch")
    connection.execute("SAVEPOINT rollback_candidate_communication_schema_v19")
    try:
        for table_name in _DROP_ORDER:
            connection.execute(f"DROP TABLE IF EXISTS {table_name}")
        connection.execute(
            "DELETE FROM schema_migrations WHERE version = ?",
            (COMMUNICATION_SCHEMA_VERSION,),
        )
        connection.execute("PRAGMA user_version = 18")
        connection.execute("RELEASE SAVEPOINT rollback_candidate_communication_schema_v19")
    except Exception:
        connection.execute("ROLLBACK TO SAVEPOINT rollback_candidate_communication_schema_v19")
        connection.execute("RELEASE SAVEPOINT rollback_candidate_communication_schema_v19")
        raise
