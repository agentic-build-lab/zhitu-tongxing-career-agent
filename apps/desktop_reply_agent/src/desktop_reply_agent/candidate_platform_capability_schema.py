from __future__ import annotations

import sqlite3

from .candidate_interview_schedule_schema import (
    CANDIDATE_INTERVIEW_SCHEDULE_MIGRATION_NAME,
    CANDIDATE_INTERVIEW_SCHEDULE_SCHEMA_VERSION,
)
from .candidate_platform_capability_models import (
    CANDIDATE_PLATFORM_CAPABILITY_MIGRATION_NAME,
    CANDIDATE_PLATFORM_CAPABILITY_SCHEMA_VERSION,
)


_REQUIRED_BASE_TABLES = frozenset({"schema_migrations"})
_REQUIRED_COLUMNS = {
    "candidate_platform_capability_states": {
        "platform_id",
        "connector_version",
        "profile_scope",
        "declared",
        "declaration_enabled_hint",
        "installed",
        "logged_in",
        "tested",
        "read_only",
        "prefill",
        "communication",
        "risk_paused",
        "declared_capabilities_json",
        "tested_capabilities_json",
        "last_success_at",
        "last_error_code",
        "last_observed_at",
        "revision",
        "external_writes_enabled",
    },
    "candidate_platform_capability_events": {
        "event_id",
        "platform_id",
        "action",
        "actor",
        "from_revision",
        "to_revision",
        "payload_json",
        "created_at",
    },
}
_REQUIRED_INDEXES = frozenset(
    {
        "idx_candidate_platform_capability_availability",
        "idx_candidate_platform_capability_events_platform",
    }
)
_REQUIRED_TRIGGERS = frozenset(
    {
        "trg_candidate_platform_capability_binding_immutable",
        "trg_candidate_platform_capability_revision_cas",
        "trg_candidate_platform_capability_external_write_insert",
        "trg_candidate_platform_capability_external_write_update",
        "trg_candidate_platform_capability_delete_blocked",
        "trg_candidate_platform_capability_event_append_only_update",
        "trg_candidate_platform_capability_event_append_only_delete",
    }
)
_DROP_ORDER = (
    "candidate_platform_capability_events",
    "candidate_platform_capability_states",
)


_SCHEMA_STATEMENTS = (
    """
    CREATE TABLE IF NOT EXISTS candidate_platform_capability_states (
        platform_id TEXT PRIMARY KEY CHECK(
            length(platform_id) BETWEEN 2 AND 64
            AND platform_id = lower(platform_id)
            AND platform_id NOT GLOB '*[^a-z0-9_-]*'
        ),
        connector_version TEXT NOT NULL CHECK(
            length(connector_version) BETWEEN 1 AND 100
        ),
        profile_scope TEXT NOT NULL UNIQUE CHECK(
            profile_scope = 'project_browser_profile:' || platform_id
        ),
        declared INTEGER NOT NULL CHECK(declared IN (0, 1)),
        declaration_enabled_hint INTEGER NOT NULL CHECK(
            declaration_enabled_hint IN (0, 1)
        ),
        installed INTEGER NOT NULL CHECK(installed IN (0, 1)),
        logged_in INTEGER NOT NULL CHECK(logged_in IN (0, 1)),
        tested INTEGER NOT NULL CHECK(tested IN (0, 1)),
        read_only INTEGER NOT NULL CHECK(read_only IN (0, 1)),
        prefill INTEGER NOT NULL CHECK(prefill IN (0, 1)),
        communication INTEGER NOT NULL CHECK(communication IN (0, 1)),
        risk_paused INTEGER NOT NULL CHECK(risk_paused IN (0, 1)),
        declared_capabilities_json TEXT NOT NULL CHECK(
            json_valid(declared_capabilities_json)
            AND json_type(declared_capabilities_json) = 'array'
        ),
        tested_capabilities_json TEXT NOT NULL CHECK(
            json_valid(tested_capabilities_json)
            AND json_type(tested_capabilities_json) = 'array'
        ),
        last_success_at TEXT NOT NULL DEFAULT '',
        last_error_code TEXT NOT NULL DEFAULT '',
        last_observed_at TEXT NOT NULL,
        revision INTEGER NOT NULL CHECK(revision >= 1),
        external_writes_enabled INTEGER NOT NULL DEFAULT 0 CHECK(
            external_writes_enabled = 0
        ),
        CHECK(installed <= declared),
        CHECK(logged_in <= installed),
        CHECK(tested <= installed),
        CHECK(tested = 0 OR last_success_at <> '')
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_candidate_platform_capability_availability
    ON candidate_platform_capability_states(
        risk_paused, declared, installed, logged_in, tested, platform_id
    )
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_candidate_platform_capability_binding_immutable
    BEFORE UPDATE ON candidate_platform_capability_states
    WHEN NEW.platform_id <> OLD.platform_id
      OR NEW.profile_scope <> OLD.profile_scope
    BEGIN
        SELECT RAISE(ABORT, 'platform capability binding is immutable');
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_candidate_platform_capability_revision_cas
    BEFORE UPDATE ON candidate_platform_capability_states
    WHEN NEW.revision <> OLD.revision + 1
    BEGIN
        SELECT RAISE(ABORT, 'platform capability revision must advance by one');
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_candidate_platform_capability_external_write_insert
    BEFORE INSERT ON candidate_platform_capability_states
    WHEN NEW.external_writes_enabled <> 0
    BEGIN
        SELECT RAISE(ABORT, 'T013 platform external writes remain disabled');
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_candidate_platform_capability_external_write_update
    BEFORE UPDATE ON candidate_platform_capability_states
    WHEN NEW.external_writes_enabled <> 0
    BEGIN
        SELECT RAISE(ABORT, 'T013 platform external writes remain disabled');
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_candidate_platform_capability_delete_blocked
    BEFORE DELETE ON candidate_platform_capability_states
    BEGIN
        SELECT RAISE(ABORT, 'platform capability state cannot be deleted');
    END
    """,
    """
    CREATE TABLE IF NOT EXISTS candidate_platform_capability_events (
        event_id TEXT PRIMARY KEY CHECK(
            length(event_id) = 36 AND event_id GLOB 'evt_[0-9a-f]*'
        ),
        platform_id TEXT NOT NULL,
        action TEXT NOT NULL CHECK(length(action) BETWEEN 2 AND 100),
        actor TEXT NOT NULL CHECK(
            actor IN ('system', 'connector', 'user', 'migration')
        ),
        from_revision INTEGER NOT NULL CHECK(from_revision >= 0),
        to_revision INTEGER NOT NULL CHECK(to_revision = from_revision + 1),
        payload_json TEXT NOT NULL CHECK(
            json_valid(payload_json) AND json_type(payload_json) = 'object'
        ),
        created_at TEXT NOT NULL,
        FOREIGN KEY(platform_id)
            REFERENCES candidate_platform_capability_states(platform_id)
            ON DELETE RESTRICT,
        UNIQUE(platform_id, to_revision)
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_candidate_platform_capability_events_platform
    ON candidate_platform_capability_events(platform_id, to_revision, event_id)
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_candidate_platform_capability_event_append_only_update
    BEFORE UPDATE ON candidate_platform_capability_events
    BEGIN
        SELECT RAISE(ABORT, 'platform capability events are append-only');
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_candidate_platform_capability_event_append_only_delete
    BEFORE DELETE ON candidate_platform_capability_events
    BEGIN
        SELECT RAISE(ABORT, 'platform capability events are append-only');
    END
    """,
)


def _objects(connection: sqlite3.Connection, object_type: str) -> set[str]:
    return {
        str(row[0])
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type = ?",
            (object_type,),
        )
    }


def _migration_identity(
    connection: sqlite3.Connection,
    version: int,
) -> str:
    row = connection.execute(
        "SELECT migration_name FROM schema_migrations WHERE version = ?",
        (version,),
    ).fetchone()
    return str(row[0]) if row is not None else ""


def _require_v20_predecessor(connection: sqlite3.Connection) -> None:
    missing = sorted(_REQUIRED_BASE_TABLES - _objects(connection, "table"))
    if missing:
        raise RuntimeError(
            "candidate platform capability v21 requires base tables: "
            + ", ".join(missing)
        )
    predecessor = _migration_identity(
        connection,
        CANDIDATE_INTERVIEW_SCHEDULE_SCHEMA_VERSION,
    )
    if predecessor != CANDIDATE_INTERVIEW_SCHEDULE_MIGRATION_NAME:
        raise RuntimeError(
            "candidate platform capability v21 requires the exact v20 migration identity"
        )


def verify_candidate_platform_capability_schema(
    connection: sqlite3.Connection,
) -> None:
    tables = _objects(connection, "table")
    missing_tables = sorted(set(_REQUIRED_COLUMNS) - tables)
    if missing_tables:
        raise RuntimeError(
            "candidate platform capability v21 missing tables: "
            + ", ".join(missing_tables)
        )
    for table_name, expected in _REQUIRED_COLUMNS.items():
        actual = {
            str(row[1])
            for row in connection.execute(f"PRAGMA table_info({table_name})")
        }
        missing = sorted(expected - actual)
        if missing:
            raise RuntimeError(
                f"candidate platform capability v21 table {table_name} "
                "missing columns: "
                + ", ".join(missing)
            )
    missing_indexes = sorted(_REQUIRED_INDEXES - _objects(connection, "index"))
    if missing_indexes:
        raise RuntimeError(
            "candidate platform capability v21 missing indexes: "
            + ", ".join(missing_indexes)
        )
    missing_triggers = sorted(_REQUIRED_TRIGGERS - _objects(connection, "trigger"))
    if missing_triggers:
        raise RuntimeError(
            "candidate platform capability v21 missing triggers: "
            + ", ".join(missing_triggers)
        )


def apply_candidate_platform_capability_schema(
    connection: sqlite3.Connection,
) -> None:
    """Install additive v21 objects without changing the database version."""

    if "schema_migrations" not in _objects(connection, "table"):
        raise RuntimeError("candidate platform capability schema requires schema_migrations")
    for statement in _SCHEMA_STATEMENTS:
        connection.execute(statement)
    verify_candidate_platform_capability_schema(connection)


def apply_candidate_platform_capability_schema_v21(
    connection: sqlite3.Connection,
) -> None:
    """Migrate only the exact, identity-verified v20 predecessor to v21."""

    current_version = int(connection.execute("PRAGMA user_version").fetchone()[0])
    if current_version != CANDIDATE_INTERVIEW_SCHEDULE_SCHEMA_VERSION:
        raise RuntimeError(
            "candidate platform capability v21 requires schema version exactly 20"
        )
    _require_v20_predecessor(connection)
    connection.execute("SAVEPOINT candidate_platform_capability_schema_v21")
    try:
        apply_candidate_platform_capability_schema(connection)
        connection.execute(
            """
            INSERT INTO schema_migrations(version, migration_name, applied_at)
            VALUES (?, ?, strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
            """,
            (
                CANDIDATE_PLATFORM_CAPABILITY_SCHEMA_VERSION,
                CANDIDATE_PLATFORM_CAPABILITY_MIGRATION_NAME,
            ),
        )
        if _migration_identity(
            connection,
            CANDIDATE_PLATFORM_CAPABILITY_SCHEMA_VERSION,
        ) != CANDIDATE_PLATFORM_CAPABILITY_MIGRATION_NAME:
            raise RuntimeError(
                "candidate platform capability v21 migration identity mismatch"
            )
        connection.execute(
            f"PRAGMA user_version = {CANDIDATE_PLATFORM_CAPABILITY_SCHEMA_VERSION}"
        )
        connection.execute(
            "RELEASE SAVEPOINT candidate_platform_capability_schema_v21"
        )
    except Exception:
        connection.execute(
            "ROLLBACK TO SAVEPOINT candidate_platform_capability_schema_v21"
        )
        connection.execute(
            "RELEASE SAVEPOINT candidate_platform_capability_schema_v21"
        )
        raise


def rollback_candidate_platform_capability_schema_v21(
    connection: sqlite3.Connection,
    *,
    allow_data_loss: bool = False,
    authorization_phrase: str = "",
) -> None:
    """Rollback to v20 only with explicit, exact data-loss authorization."""

    required_phrase = "ROLLBACK_CANDIDATE_PLATFORM_CAPABILITY_V21_TO_V20"
    if not allow_data_loss or authorization_phrase != required_phrase:
        raise PermissionError(
            "v21 rollback discards platform capability truth and audit events; "
            f"set allow_data_loss and provide {required_phrase}"
        )
    current_version = int(connection.execute("PRAGMA user_version").fetchone()[0])
    if current_version != CANDIDATE_PLATFORM_CAPABILITY_SCHEMA_VERSION:
        raise RuntimeError("platform capability rollback requires schema version 21")
    if _migration_identity(
        connection,
        CANDIDATE_PLATFORM_CAPABILITY_SCHEMA_VERSION,
    ) != CANDIDATE_PLATFORM_CAPABILITY_MIGRATION_NAME:
        raise RuntimeError("platform capability v21 migration identity mismatch")
    _require_v20_predecessor(connection)
    connection.execute("SAVEPOINT rollback_candidate_platform_capability_v21")
    try:
        for trigger_name in _REQUIRED_TRIGGERS:
            connection.execute(f"DROP TRIGGER IF EXISTS {trigger_name}")
        for table_name in _DROP_ORDER:
            connection.execute(f"DROP TABLE IF EXISTS {table_name}")
        connection.execute(
            "DELETE FROM schema_migrations WHERE version = ?",
            (CANDIDATE_PLATFORM_CAPABILITY_SCHEMA_VERSION,),
        )
        connection.execute(
            f"PRAGMA user_version = {CANDIDATE_INTERVIEW_SCHEDULE_SCHEMA_VERSION}"
        )
        connection.execute(
            "RELEASE SAVEPOINT rollback_candidate_platform_capability_v21"
        )
    except Exception:
        connection.execute(
            "ROLLBACK TO SAVEPOINT rollback_candidate_platform_capability_v21"
        )
        connection.execute(
            "RELEASE SAVEPOINT rollback_candidate_platform_capability_v21"
        )
        raise
