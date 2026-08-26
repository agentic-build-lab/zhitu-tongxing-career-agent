from __future__ import annotations

from datetime import datetime, timezone
from hashlib import sha256
import json
import sqlite3


SOURCE_DOCUMENT_LIFECYCLE_SCHEMA_VERSION = 15
SOURCE_DOCUMENT_LIFECYCLE_MIGRATION_NAME = (
    "source_document_lifecycle_and_retention"
)


def _table_exists(connection: sqlite3.Connection, table_name: str) -> bool:
    return (
        connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
            (table_name,),
        ).fetchone()
        is not None
    )


def _table_columns(connection: sqlite3.Connection, table_name: str) -> set[str]:
    return {
        str(row[1])
        for row in connection.execute(f"PRAGMA table_info({table_name})").fetchall()
    }


def _ensure_column(
    connection: sqlite3.Connection,
    table_name: str,
    column_name: str,
    definition: str,
) -> None:
    if not _table_exists(connection, table_name):
        return
    if column_name in _table_columns(connection, table_name):
        return
    connection.execute(
        f"ALTER TABLE {table_name} ADD COLUMN {column_name} {definition}"
    )


def _repair_pre_release_v15_shape(connection: sqlite3.Connection) -> None:
    """Repair additive columns from known pre-release v15 prototypes.

    Released v14 databases have none of these tables. This path exists for
    local prototype databases that already declared user_version 15 but did
    not yet contain the complete lifecycle/retention contract.
    """

    lifecycle_columns = {
        "status": "TEXT NOT NULL DEFAULT 'active'",
        "version": "INTEGER NOT NULL DEFAULT 1",
        "content_fingerprint": "TEXT NOT NULL DEFAULT ''",
        "file_sha256": "TEXT NOT NULL DEFAULT ''",
        "display_name": "TEXT NOT NULL DEFAULT 'Document'",
        "source_path_hash": "TEXT NOT NULL DEFAULT ''",
        "removed_at": "TEXT NOT NULL DEFAULT ''",
        "restored_at": "TEXT NOT NULL DEFAULT ''",
        "purge_scheduled_at": "TEXT NOT NULL DEFAULT ''",
        "purged_at": "TEXT NOT NULL DEFAULT ''",
        "last_impact_report_id": "TEXT NOT NULL DEFAULT ''",
        "created_at": "TEXT NOT NULL DEFAULT ''",
        "updated_at": "TEXT NOT NULL DEFAULT ''",
    }
    for column_name, definition in lifecycle_columns.items():
        _ensure_column(
            connection,
            "source_document_lifecycle_states",
            column_name,
            definition,
        )
    retention_columns = {
        "version": "INTEGER NOT NULL DEFAULT 1",
        "is_current": "INTEGER NOT NULL DEFAULT 1",
        "removed_document_retention_days": "INTEGER NOT NULL DEFAULT 30",
        "backup_retention_days": "INTEGER NOT NULL DEFAULT 30",
        "minimal_audit_retention_days": "INTEGER NOT NULL DEFAULT 180",
        "impact_report_ttl_days": "INTEGER NOT NULL DEFAULT 7",
        "actor": "TEXT NOT NULL DEFAULT 'system'",
        "created_at": "TEXT NOT NULL DEFAULT ''",
    }
    for column_name, definition in retention_columns.items():
        _ensure_column(
            connection,
            "source_document_retention_policies",
            column_name,
            definition,
        )


def _execute_script_statements(
    connection: sqlite3.Connection,
    script: str,
) -> None:
    """Execute DDL without ``executescript``'s implicit transaction commit."""

    pending = ""
    for line in script.splitlines():
        pending += line + "\n"
        if not sqlite3.complete_statement(pending):
            continue
        statement = pending.strip()
        pending = ""
        if statement:
            connection.execute(statement)
    if pending.strip():
        raise ValueError("incomplete source document lifecycle schema statement")


def _document_fingerprint(row: sqlite3.Row) -> str:
    material = json.dumps(
        {
            "documentId": str(row["document_id"]),
            "fileSha256": str(row["file_sha256"]),
            "textSha256": str(row["text_sha256"]),
            "extractionStatus": str(row["extraction_status"]),
            "segmentCount": int(row["segment_count"]),
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return sha256(material.encode("utf-8")).hexdigest()


def apply_source_document_lifecycle_schema_v15(
    connection: sqlite3.Connection,
) -> None:
    """Apply the additive v15 document lifecycle schema in one savepoint.

    The lifecycle row intentionally has no foreign key to ``source_documents``:
    it becomes the content-free tombstone after a user-confirmed purge removes
    the source document and every system-controlled content copy.
    """

    current_version = int(connection.execute("PRAGMA user_version").fetchone()[0])
    if current_version > SOURCE_DOCUMENT_LIFECYCLE_SCHEMA_VERSION:
        raise RuntimeError("career database schema is newer than document lifecycle v15")
    connection.execute("SAVEPOINT source_document_lifecycle_v15")
    try:
        _repair_pre_release_v15_shape(connection)
        _execute_script_statements(
            connection,
            """
            CREATE TABLE IF NOT EXISTS source_document_lifecycle_states (
                document_id TEXT PRIMARY KEY,
                status TEXT NOT NULL CHECK(
                    status IN ('active', 'removed', 'purge_pending', 'purged')
                ),
                version INTEGER NOT NULL CHECK(version >= 1),
                content_fingerprint TEXT NOT NULL,
                file_sha256 TEXT NOT NULL,
                display_name TEXT NOT NULL,
                source_path_hash TEXT NOT NULL,
                removed_at TEXT NOT NULL DEFAULT '',
                restored_at TEXT NOT NULL DEFAULT '',
                purge_scheduled_at TEXT NOT NULL DEFAULT '',
                purged_at TEXT NOT NULL DEFAULT '',
                last_impact_report_id TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_source_document_lifecycle_status
            ON source_document_lifecycle_states(status, updated_at DESC, document_id);

            CREATE TABLE IF NOT EXISTS source_document_retention_policies (
                policy_id TEXT NOT NULL,
                version INTEGER NOT NULL CHECK(version >= 1),
                is_current INTEGER NOT NULL CHECK(is_current IN (0, 1)),
                removed_document_retention_days INTEGER NOT NULL CHECK(
                    removed_document_retention_days BETWEEN 1 AND 3650
                ),
                backup_retention_days INTEGER NOT NULL CHECK(
                    backup_retention_days BETWEEN 1 AND 3650
                ),
                minimal_audit_retention_days INTEGER NOT NULL CHECK(
                    minimal_audit_retention_days BETWEEN 30 AND 3650
                ),
                impact_report_ttl_days INTEGER NOT NULL CHECK(
                    impact_report_ttl_days BETWEEN 1 AND 30
                ),
                actor TEXT NOT NULL,
                created_at TEXT NOT NULL,
                PRIMARY KEY(policy_id, version)
            );

            CREATE UNIQUE INDEX IF NOT EXISTS idx_source_document_retention_current
            ON source_document_retention_policies(policy_id)
            WHERE is_current = 1;

            CREATE TABLE IF NOT EXISTS source_document_purge_reports (
                report_id TEXT PRIMARY KEY,
                document_id TEXT NOT NULL,
                report_version INTEGER NOT NULL CHECK(report_version >= 1),
                lifecycle_version INTEGER NOT NULL CHECK(lifecycle_version >= 1),
                dependency_fingerprint TEXT NOT NULL,
                report_fingerprint TEXT NOT NULL,
                status TEXT NOT NULL CHECK(
                    status IN ('preview', 'cancelled', 'executed', 'expired')
                ),
                payload_json TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE(document_id, report_version)
            );

            CREATE INDEX IF NOT EXISTS idx_source_document_purge_reports_document
            ON source_document_purge_reports(
                document_id, report_version DESC, report_id
            );

            CREATE TABLE IF NOT EXISTS source_document_artifact_invalidations (
                invalidation_id TEXT PRIMARY KEY,
                document_id TEXT NOT NULL,
                report_id TEXT NOT NULL,
                artifact_type TEXT NOT NULL,
                artifact_id TEXT NOT NULL,
                action TEXT NOT NULL CHECK(
                    action IN ('deleted', 'invalidated', 'regenerate')
                ),
                reason_code TEXT NOT NULL,
                created_at TEXT NOT NULL,
                UNIQUE(report_id, artifact_type, artifact_id)
            );

            CREATE INDEX IF NOT EXISTS idx_source_document_artifact_invalidations
            ON source_document_artifact_invalidations(
                document_id, artifact_type, artifact_id
            );

            CREATE TABLE IF NOT EXISTS source_document_minimal_audit_records (
                audit_id TEXT PRIMARY KEY,
                document_id_hash TEXT NOT NULL,
                document_content_hash TEXT NOT NULL,
                report_hash TEXT NOT NULL,
                event_type TEXT NOT NULL,
                retained_payload_json TEXT NOT NULL,
                retain_until TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_source_document_minimal_audit_retention
            ON source_document_minimal_audit_records(retain_until, audit_id);

            CREATE TABLE IF NOT EXISTS source_document_lifecycle_audit_events (
                audit_id TEXT PRIMARY KEY,
                document_id TEXT NOT NULL,
                event_type TEXT NOT NULL,
                actor TEXT NOT NULL,
                lifecycle_version INTEGER NOT NULL,
                details_json TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_source_document_lifecycle_audit_document
            ON source_document_lifecycle_audit_events(
                document_id, created_at DESC, audit_id
            );
            """,
        )

        now = datetime.now(timezone.utc).isoformat()
        connection.execute(
            """
            INSERT OR IGNORE INTO source_document_retention_policies(
                policy_id, version, is_current,
                removed_document_retention_days, backup_retention_days,
                minimal_audit_retention_days, impact_report_ttl_days,
                actor, created_at
            ) VALUES ('default', 1, 1, 30, 30, 180, 7, 'system', ?)
            """,
            (now,),
        )
        if _table_exists(connection, "source_documents"):
            connection.row_factory = sqlite3.Row
            for row in connection.execute(
                "SELECT * FROM source_documents ORDER BY document_id"
            ).fetchall():
                source_path_hash = sha256(
                    str(row["source_path"]).encode("utf-8")
                ).hexdigest()
                connection.execute(
                    """
                    INSERT OR IGNORE INTO source_document_lifecycle_states(
                        document_id, status, version, content_fingerprint,
                        file_sha256, display_name, source_path_hash,
                        created_at, updated_at
                    ) VALUES (?, 'active', 1, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        str(row["document_id"]),
                        _document_fingerprint(row),
                        str(row["file_sha256"]),
                        str(row["display_name"]),
                        source_path_hash,
                        str(row["created_at"] or now),
                        str(row["updated_at"] or now),
                    ),
                )
                connection.execute(
                    """
                    UPDATE source_document_lifecycle_states
                    SET content_fingerprint = CASE
                            WHEN content_fingerprint = '' THEN ?
                            ELSE content_fingerprint END,
                        file_sha256 = CASE
                            WHEN file_sha256 = '' THEN ? ELSE file_sha256 END,
                        display_name = CASE
                            WHEN display_name IN ('', 'Document') THEN ?
                            ELSE display_name END,
                        source_path_hash = CASE
                            WHEN source_path_hash = '' THEN ?
                            ELSE source_path_hash END,
                        created_at = CASE
                            WHEN created_at = '' THEN ? ELSE created_at END,
                        updated_at = CASE
                            WHEN updated_at = '' THEN ? ELSE updated_at END
                    WHERE document_id = ?
                    """,
                    (
                        _document_fingerprint(row),
                        str(row["file_sha256"]),
                        str(row["display_name"]),
                        source_path_hash,
                        str(row["created_at"] or now),
                        str(row["updated_at"] or now),
                        str(row["document_id"]),
                    ),
                )

        if _table_exists(connection, "schema_migrations"):
            connection.execute(
                """
                INSERT OR IGNORE INTO schema_migrations(
                    version, migration_name, applied_at
                ) VALUES (?, ?, ?)
                """,
                (
                    SOURCE_DOCUMENT_LIFECYCLE_SCHEMA_VERSION,
                    SOURCE_DOCUMENT_LIFECYCLE_MIGRATION_NAME,
                    now,
                ),
            )
        connection.execute(
            f"PRAGMA user_version = {SOURCE_DOCUMENT_LIFECYCLE_SCHEMA_VERSION}"
        )
        connection.execute("RELEASE SAVEPOINT source_document_lifecycle_v15")
    except Exception:
        connection.execute("ROLLBACK TO SAVEPOINT source_document_lifecycle_v15")
        connection.execute("RELEASE SAVEPOINT source_document_lifecycle_v15")
        raise


def rollback_source_document_lifecycle_schema_v15(
    connection: sqlite3.Connection,
    *,
    allow_data_loss: bool = False,
) -> None:
    if not allow_data_loss:
        raise PermissionError(
            "rolling back document lifecycle v15 discards purge reports and audit state"
        )
    connection.execute("SAVEPOINT rollback_source_document_lifecycle_v15")
    try:
        _execute_script_statements(
            connection,
            """
            DROP TABLE IF EXISTS source_document_lifecycle_audit_events;
            DROP TABLE IF EXISTS source_document_minimal_audit_records;
            DROP TABLE IF EXISTS source_document_artifact_invalidations;
            DROP TABLE IF EXISTS source_document_purge_reports;
            DROP TABLE IF EXISTS source_document_retention_policies;
            DROP TABLE IF EXISTS source_document_lifecycle_states;
            """,
        )
        if _table_exists(connection, "schema_migrations"):
            connection.execute(
                "DELETE FROM schema_migrations WHERE version = ?",
                (SOURCE_DOCUMENT_LIFECYCLE_SCHEMA_VERSION,),
            )
        connection.execute("PRAGMA user_version = 14")
        connection.execute("RELEASE SAVEPOINT rollback_source_document_lifecycle_v15")
    except Exception:
        connection.execute(
            "ROLLBACK TO SAVEPOINT rollback_source_document_lifecycle_v15"
        )
        connection.execute("RELEASE SAVEPOINT rollback_source_document_lifecycle_v15")
        raise
