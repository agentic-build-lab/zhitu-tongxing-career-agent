from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
import sqlite3

import pytest

from desktop_reply_agent.source_document_multimodal_models import (
    BoundingBox,
    ExternalImageAnalysisAuthorization,
    OcrSpan,
    VisualInferenceDraft,
)
from desktop_reply_agent.source_document_multimodal_schema import (
    SOURCE_DOCUMENT_MULTIMODAL_MIGRATION_NAME,
    apply_source_document_multimodal_schema_v16,
    apply_source_document_multimodal_schema_v16_draft,
    rollback_source_document_multimodal_schema_v16,
    rollback_source_document_multimodal_schema_v16_draft,
)


EXPECTED_TABLES = {
    "source_document_image_analysis_authorizations",
    "source_document_multimodal_ingestion_runs",
    "source_document_structure_segments_v2",
    "source_document_ocr_spans_v2",
    "source_document_visual_inference_drafts_v2",
    "source_document_multimodal_audit_events",
}


def test_v16_draft_schema_is_additive_idempotent_and_does_not_claim_user_version(
    tmp_path: Path,
) -> None:
    connection = sqlite3.connect(tmp_path / "schema.sqlite3")
    try:
        connection.execute("PRAGMA user_version = 15")
        apply_source_document_multimodal_schema_v16_draft(connection)
        apply_source_document_multimodal_schema_v16_draft(connection)
        tables = {
            str(row[0])
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        assert EXPECTED_TABLES <= tables
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 15
    finally:
        connection.close()


def test_v16_draft_rollback_requires_explicit_data_loss_confirmation(
    tmp_path: Path,
) -> None:
    connection = sqlite3.connect(tmp_path / "rollback.sqlite3")
    try:
        apply_source_document_multimodal_schema_v16_draft(connection)
        with pytest.raises(PermissionError, match="allow_data_loss"):
            rollback_source_document_multimodal_schema_v16_draft(connection)
        rollback_source_document_multimodal_schema_v16_draft(
            connection,
            allow_data_loss=True,
        )
        tables = {
            str(row[0])
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        assert EXPECTED_TABLES.isdisjoint(tables)
    finally:
        connection.close()


def test_formal_v16_schema_claims_version_records_migration_and_rolls_back(
    tmp_path: Path,
) -> None:
    connection = sqlite3.connect(tmp_path / "formal.sqlite3")
    try:
        connection.execute(
            """
            CREATE TABLE schema_migrations(
                version INTEGER PRIMARY KEY,
                migration_name TEXT NOT NULL,
                applied_at TEXT NOT NULL
            )
            """
        )
        connection.execute("PRAGMA user_version = 15")
        apply_source_document_multimodal_schema_v16(connection)
        apply_source_document_multimodal_schema_v16(connection)
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 16
        migration = connection.execute(
            "SELECT migration_name FROM schema_migrations WHERE version = 16"
        ).fetchone()
        assert migration == (SOURCE_DOCUMENT_MULTIMODAL_MIGRATION_NAME,)
        with pytest.raises(PermissionError, match="discards OCR"):
            rollback_source_document_multimodal_schema_v16(connection)
        rollback_source_document_multimodal_schema_v16(
            connection,
            allow_data_loss=True,
        )
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 15
        assert connection.execute(
            "SELECT 1 FROM schema_migrations WHERE version = 16"
        ).fetchone() is None
        tables = {
            str(row[0])
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        assert EXPECTED_TABLES.isdisjoint(tables)
    finally:
        connection.close()


def test_formal_v16_rejects_newer_database(tmp_path: Path) -> None:
    connection = sqlite3.connect(tmp_path / "newer.sqlite3")
    try:
        connection.execute("PRAGMA user_version = 17")
        with pytest.raises(RuntimeError, match="newer"):
            apply_source_document_multimodal_schema_v16(connection)
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 17
        tables = {
            str(row[0])
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        assert EXPECTED_TABLES.isdisjoint(tables)
    finally:
        connection.close()


def test_ocr_and_visual_models_cannot_claim_confirmed_candidate_facts() -> None:
    common = {
        "run_id": "run_1",
        "document_id": "document_1",
        "page_index": 1,
        "image_index": 1,
        "bounding_box": BoundingBox(0, 0, 10, 10, 10, 10),
    }
    ocr = OcrSpan(
        span_id="span_1",
        text="recognized",
        engine="fake_ocr",
        engine_version="1.0",
        confidence=0.95,
        rotation_degrees=0,
        fact_status="confirmed",
        **common,
    )
    with pytest.raises(ValueError, match="cannot directly become"):
        ocr.validate()

    visual = VisualInferenceDraft(
        draft_id="draft_1",
        summary="diagram inference",
        analyzer="fake_visual",
        analyzer_version="1.0",
        confidence=0.99,
        external_analyzer=False,
        review_state="accepted",
        **common,
    )
    with pytest.raises(ValueError, match="always remain pending"):
        visual.validate()


def test_external_authorization_expiry_is_enforced() -> None:
    now = datetime.now(timezone.utc)
    expired = ExternalImageAnalysisAuthorization(
        authorization_id="authorization_expired",
        document_id="document_1",
        analyzer="external_visual",
        purpose="Selected visual review",
        granted_by="user",
        expires_at=(now - timedelta(seconds=1)).isoformat(),
    )
    active = ExternalImageAnalysisAuthorization(
        authorization_id="authorization_active",
        document_id="document_1",
        analyzer="external_visual",
        purpose="Selected visual review",
        granted_by="user",
        expires_at=(now + timedelta(minutes=1)).isoformat(),
    )
    assert expired.is_active_at(now) is False
    assert active.is_active_at(now) is True
