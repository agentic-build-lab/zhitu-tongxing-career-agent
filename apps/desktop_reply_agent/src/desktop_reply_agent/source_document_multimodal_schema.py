from __future__ import annotations

import sqlite3


SOURCE_DOCUMENT_MULTIMODAL_SCHEMA_VERSION = 16
SOURCE_DOCUMENT_MULTIMODAL_MIGRATION_NAME = (
    "source_document_multimodal_ingestion_and_review"
)
# Kept as a compatibility alias for isolated parser/repository tests.  Draft
# application deliberately does not claim the application schema version.
SOURCE_DOCUMENT_MULTIMODAL_SCHEMA_DRAFT_VERSION = 16


_SCHEMA_STATEMENTS = (
    """
    CREATE TABLE IF NOT EXISTS source_document_image_analysis_authorizations (
        authorization_id TEXT PRIMARY KEY,
        document_id TEXT NOT NULL,
        analyzer TEXT NOT NULL,
        purpose TEXT NOT NULL,
        granted_by TEXT NOT NULL,
        status TEXT NOT NULL CHECK(status IN ('granted', 'revoked')),
        expires_at TEXT NOT NULL,
        payload_json TEXT NOT NULL,
        fingerprint TEXT NOT NULL,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_source_document_image_authorization_lookup
    ON source_document_image_analysis_authorizations(
        document_id, analyzer, status, expires_at
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS source_document_multimodal_ingestion_runs (
        run_id TEXT PRIMARY KEY,
        document_id TEXT NOT NULL,
        input_fingerprint TEXT NOT NULL UNIQUE,
        artifact_fingerprint TEXT NOT NULL,
        file_sha256 TEXT NOT NULL,
        detected_mime TEXT NOT NULL,
        file_suffix TEXT NOT NULL,
        byte_size INTEGER NOT NULL CHECK(byte_size BETWEEN 1 AND 41943040),
        extractor_version TEXT NOT NULL,
        status TEXT NOT NULL CHECK(status IN ('completed', 'partial', 'ocr_required')),
        options_json TEXT NOT NULL,
        warnings_json TEXT NOT NULL,
        structure_segment_count INTEGER NOT NULL CHECK(structure_segment_count >= 0),
        ocr_span_count INTEGER NOT NULL CHECK(ocr_span_count >= 0),
        visual_draft_count INTEGER NOT NULL CHECK(visual_draft_count >= 0),
        payload_json TEXT NOT NULL,
        fingerprint TEXT NOT NULL,
        created_at TEXT NOT NULL
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_source_document_multimodal_run_document
    ON source_document_multimodal_ingestion_runs(document_id, created_at DESC, run_id)
    """,
    """
    CREATE TABLE IF NOT EXISTS source_document_structure_segments_v2 (
        segment_id TEXT PRIMARY KEY,
        run_id TEXT NOT NULL,
        document_id TEXT NOT NULL,
        ordinal INTEGER NOT NULL CHECK(ordinal BETWEEN 1 AND 10000),
        text TEXT NOT NULL,
        text_sha256 TEXT NOT NULL,
        locator_json TEXT NOT NULL,
        source_kind TEXT NOT NULL,
        fact_status TEXT NOT NULL CHECK(fact_status = 'draft_only'),
        payload_json TEXT NOT NULL,
        fingerprint TEXT NOT NULL,
        created_at TEXT NOT NULL,
        UNIQUE(run_id, ordinal),
        FOREIGN KEY(run_id)
            REFERENCES source_document_multimodal_ingestion_runs(run_id)
            ON DELETE CASCADE
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_source_document_structure_segment_document
    ON source_document_structure_segments_v2(document_id, ordinal, segment_id)
    """,
    """
    CREATE TABLE IF NOT EXISTS source_document_ocr_spans_v2 (
        span_id TEXT PRIMARY KEY,
        run_id TEXT NOT NULL,
        document_id TEXT NOT NULL,
        page_index INTEGER NOT NULL CHECK(page_index >= 0),
        image_index INTEGER NOT NULL CHECK(image_index >= 1),
        text TEXT NOT NULL,
        bounding_box_json TEXT NOT NULL,
        engine TEXT NOT NULL,
        engine_version TEXT NOT NULL,
        confidence REAL NOT NULL CHECK(confidence BETWEEN 0 AND 1),
        rotation_degrees INTEGER NOT NULL CHECK(rotation_degrees IN (0, 90, 180, 270)),
        review_state TEXT NOT NULL CHECK(review_state IN ('pending', 'accepted', 'rejected')),
        reviewed_by TEXT NOT NULL,
        low_confidence_threshold REAL NOT NULL CHECK(
            low_confidence_threshold > 0 AND low_confidence_threshold <= 1
        ),
        fact_status TEXT NOT NULL CHECK(fact_status = 'draft_only'),
        payload_json TEXT NOT NULL,
        fingerprint TEXT NOT NULL,
        created_at TEXT NOT NULL,
        CHECK(confidence >= low_confidence_threshold OR review_state = 'pending'),
        CHECK(review_state <> 'accepted' OR reviewed_by <> ''),
        FOREIGN KEY(run_id)
            REFERENCES source_document_multimodal_ingestion_runs(run_id)
            ON DELETE CASCADE
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_source_document_ocr_span_locator
    ON source_document_ocr_spans_v2(
        document_id, page_index, image_index, review_state, span_id
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS source_document_visual_inference_drafts_v2 (
        draft_id TEXT PRIMARY KEY,
        run_id TEXT NOT NULL,
        document_id TEXT NOT NULL,
        page_index INTEGER NOT NULL CHECK(page_index >= 0),
        image_index INTEGER NOT NULL CHECK(image_index >= 1),
        summary TEXT NOT NULL,
        bounding_box_json TEXT NOT NULL,
        analyzer TEXT NOT NULL,
        analyzer_version TEXT NOT NULL,
        confidence REAL NOT NULL CHECK(confidence BETWEEN 0 AND 1),
        external_analyzer INTEGER NOT NULL CHECK(external_analyzer IN (0, 1)),
        authorization_id TEXT NOT NULL,
        review_state TEXT NOT NULL CHECK(review_state = 'pending'),
        claim_type TEXT NOT NULL CHECK(claim_type = 'model_inference_draft'),
        fact_status TEXT NOT NULL CHECK(fact_status = 'draft_only'),
        payload_json TEXT NOT NULL,
        fingerprint TEXT NOT NULL,
        created_at TEXT NOT NULL,
        CHECK(external_analyzer = 0 OR authorization_id <> ''),
        FOREIGN KEY(run_id)
            REFERENCES source_document_multimodal_ingestion_runs(run_id)
            ON DELETE CASCADE
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_source_document_visual_draft_locator
    ON source_document_visual_inference_drafts_v2(
        document_id, page_index, image_index, review_state, draft_id
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS source_document_multimodal_audit_events (
        audit_id TEXT PRIMARY KEY,
        document_id TEXT NOT NULL,
        event_type TEXT NOT NULL,
        target_id TEXT NOT NULL,
        actor TEXT NOT NULL,
        payload_json TEXT NOT NULL,
        created_at TEXT NOT NULL
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_source_document_multimodal_audit_document
    ON source_document_multimodal_audit_events(document_id, created_at DESC, audit_id)
    """,
)


_DROP_ORDER = (
    "source_document_multimodal_audit_events",
    "source_document_visual_inference_drafts_v2",
    "source_document_ocr_spans_v2",
    "source_document_structure_segments_v2",
    "source_document_multimodal_ingestion_runs",
    "source_document_image_analysis_authorizations",
)


def _table_exists(connection: sqlite3.Connection, table_name: str) -> bool:
    return (
        connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
            (table_name,),
        ).fetchone()
        is not None
    )


def _apply_statements(connection: sqlite3.Connection) -> None:
    for statement in _SCHEMA_STATEMENTS:
        connection.execute(statement)


def apply_source_document_multimodal_schema_v16_draft(
    connection: sqlite3.Connection,
) -> None:
    """Apply the additive v16 draft without changing PRAGMA user_version."""

    connection.execute("SAVEPOINT source_document_multimodal_schema_v16")
    try:
        _apply_statements(connection)
    except Exception:
        connection.execute("ROLLBACK TO SAVEPOINT source_document_multimodal_schema_v16")
        connection.execute("RELEASE SAVEPOINT source_document_multimodal_schema_v16")
        raise
    connection.execute("RELEASE SAVEPOINT source_document_multimodal_schema_v16")


def apply_source_document_multimodal_schema_v16(
    connection: sqlite3.Connection,
) -> None:
    """Apply the formal additive v16 migration atomically."""

    current_version = int(connection.execute("PRAGMA user_version").fetchone()[0])
    if current_version > SOURCE_DOCUMENT_MULTIMODAL_SCHEMA_VERSION:
        raise RuntimeError("career database schema is newer than multimodal v16")
    connection.execute("SAVEPOINT source_document_multimodal_v16")
    try:
        _apply_statements(connection)
        if _table_exists(connection, "schema_migrations"):
            connection.execute(
                """
                INSERT OR IGNORE INTO schema_migrations(
                    version, migration_name, applied_at
                ) VALUES (?, ?, strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
                """,
                (
                    SOURCE_DOCUMENT_MULTIMODAL_SCHEMA_VERSION,
                    SOURCE_DOCUMENT_MULTIMODAL_MIGRATION_NAME,
                ),
            )
        connection.execute(
            f"PRAGMA user_version = {SOURCE_DOCUMENT_MULTIMODAL_SCHEMA_VERSION}"
        )
        connection.execute("RELEASE SAVEPOINT source_document_multimodal_v16")
    except Exception:
        connection.execute("ROLLBACK TO SAVEPOINT source_document_multimodal_v16")
        connection.execute("RELEASE SAVEPOINT source_document_multimodal_v16")
        raise


def rollback_source_document_multimodal_schema_v16_draft(
    connection: sqlite3.Connection,
    *,
    allow_data_loss: bool = False,
) -> None:
    if not allow_data_loss:
        raise PermissionError("v16 draft rollback requires allow_data_loss=True after backup")
    connection.execute("SAVEPOINT rollback_source_document_multimodal_schema_v16")
    try:
        for table_name in _DROP_ORDER:
            connection.execute(f"DROP TABLE IF EXISTS {table_name}")
    except Exception:
        connection.execute("ROLLBACK TO SAVEPOINT rollback_source_document_multimodal_schema_v16")
        connection.execute("RELEASE SAVEPOINT rollback_source_document_multimodal_schema_v16")
        raise
    connection.execute("RELEASE SAVEPOINT rollback_source_document_multimodal_schema_v16")


def rollback_source_document_multimodal_schema_v16(
    connection: sqlite3.Connection,
    *,
    allow_data_loss: bool = False,
) -> None:
    """Rollback formal v16 after an explicit backup/data-loss acknowledgement."""

    if not allow_data_loss:
        raise PermissionError(
            "rolling back multimodal v16 discards OCR, visual drafts and authorization audit state"
        )
    connection.execute("SAVEPOINT rollback_source_document_multimodal_v16_formal")
    try:
        for table_name in _DROP_ORDER:
            connection.execute(f"DROP TABLE IF EXISTS {table_name}")
        if _table_exists(connection, "schema_migrations"):
            connection.execute(
                "DELETE FROM schema_migrations WHERE version = ?",
                (SOURCE_DOCUMENT_MULTIMODAL_SCHEMA_VERSION,),
            )
        connection.execute("PRAGMA user_version = 15")
        connection.execute(
            "RELEASE SAVEPOINT rollback_source_document_multimodal_v16_formal"
        )
    except Exception:
        connection.execute(
            "ROLLBACK TO SAVEPOINT rollback_source_document_multimodal_v16_formal"
        )
        connection.execute(
            "RELEASE SAVEPOINT rollback_source_document_multimodal_v16_formal"
        )
        raise
