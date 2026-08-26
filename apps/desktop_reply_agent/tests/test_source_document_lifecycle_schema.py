from __future__ import annotations

from datetime import datetime, timezone
from hashlib import sha256
import sqlite3

import pytest

from desktop_reply_agent.career_store import CAREER_SCHEMA_VERSION, CareerRepository
from desktop_reply_agent.candidate_communication_schema import (
    rollback_candidate_communication_schema_v19,
)
from desktop_reply_agent.candidate_interview_schedule_schema import (
    rollback_candidate_interview_schedule_schema_v20,
)
from desktop_reply_agent.candidate_platform_capability_schema import (
    rollback_candidate_platform_capability_schema_v21,
)
from desktop_reply_agent.source_document_lifecycle_models import (
    DocumentLifecycleState,
    DocumentPurgeImpactReport,
    DocumentRetentionPolicy,
    semantic_fingerprint,
)
from desktop_reply_agent.source_document_lifecycle_schema import (
    apply_source_document_lifecycle_schema_v15,
    rollback_source_document_lifecycle_schema_v15,
)
from desktop_reply_agent.source_document_multimodal_schema import (
    rollback_source_document_multimodal_schema_v16,
)
from desktop_reply_agent.candidate_contribution_hypothesis_schema import (
    rollback_candidate_contribution_hypothesis_schema_v17,
)
from desktop_reply_agent.resume_product_schema import (
    rollback_resume_product_schema_v18,
)
from desktop_reply_agent.source_document_models import (
    SourceDocument,
    SourceDocumentSegment,
)
from desktop_reply_agent.source_document_repository import SourceDocumentRepository


def _rollback_post_v18(connection: sqlite3.Connection) -> None:
    version = int(connection.execute("PRAGMA user_version").fetchone()[0])
    if version == 21:
        rollback_candidate_platform_capability_schema_v21(
            connection,
            allow_data_loss=True,
            authorization_phrase=(
                "ROLLBACK_CANDIDATE_PLATFORM_CAPABILITY_V21_TO_V20"
            ),
        )
        version = 20
    if version == 20:
        rollback_candidate_interview_schedule_schema_v20(
            connection,
            allow_data_loss=True,
        )
        version = 19
    if version == 19:
        rollback_candidate_communication_schema_v19(
            connection,
            allow_data_loss=True,
        )


def _insert_document(
    connection: sqlite3.Connection,
    *,
    document_id: str = "document_lifecycle_fixture",
    segment_count: object = 1,
) -> None:
    now = datetime.now(timezone.utc).isoformat()
    connection.execute(
        """
        INSERT INTO source_documents(
            document_id, document_kind, owner_type, owner_id,
            display_name, file_suffix, source_path, file_sha256,
            text_sha256, byte_size, extracted_characters, segment_count,
            extraction_method, extractor_version, extraction_status,
            warnings_json, codex_access_granted, created_at, updated_at
        ) VALUES (?, 'candidate', 'candidate_profile', 'primary',
                  '项目资料.txt', '.txt', 'C:\\private\\project.txt', ?,
                  ?, 20, 10, ?, 'utf8_text', 'fixture-v1', 'extracted',
                  '[]', 1, ?, ?)
        """,
        (
            document_id,
            sha256(b"file").hexdigest(),
            sha256(b"text").hexdigest(),
            segment_count,
            now,
            now,
        ),
    )


def test_v15_schema_backfills_content_free_lifecycle_and_finite_policy(
    tmp_path,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    with repository._connection() as connection:
        _rollback_post_v18(connection)
        rollback_resume_product_schema_v18(connection, allow_data_loss=True)
        rollback_candidate_contribution_hypothesis_schema_v17(
            connection,
            allow_data_loss=True,
        )
        rollback_source_document_multimodal_schema_v16(
            connection,
            allow_data_loss=True,
        )
        _insert_document(connection)
        apply_source_document_lifecycle_schema_v15(connection)
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 15
        state = connection.execute(
            "SELECT * FROM source_document_lifecycle_states"
        ).fetchone()
        assert state["status"] == "active"
        assert state["version"] == 1
        assert state["source_path_hash"] == sha256(
            r"C:\private\project.txt".encode("utf-8")
        ).hexdigest()
        assert "private" not in str(dict(state)).casefold()
        policy = connection.execute(
            """
            SELECT * FROM source_document_retention_policies
            WHERE policy_id = 'default' AND is_current = 1
            """
        ).fetchone()
        assert policy["removed_document_retention_days"] == 30
        assert policy["backup_retention_days"] == 30
        assert policy["minimal_audit_retention_days"] == 180
        assert policy["impact_report_ttl_days"] == 7


def test_career_repository_migrates_v14_document_and_creates_v15_backup(
    tmp_path,
) -> None:
    database_path = tmp_path / "career.sqlite3"
    repository = CareerRepository(database_path)
    text = "legacy v14 document"
    segment = SourceDocumentSegment(
        segment_id="legacy_v14_segment",
        document_id="legacy_v14_document",
        ordinal=1,
        locator={"kind": "text_lines", "line_start": 1, "line_end": 1},
        text=text,
    ).with_hashes()
    document = SourceDocument(
        document_id="legacy_v14_document",
        document_kind="candidate",
        owner_type="candidate_profile",
        owner_id="primary",
        display_name="legacy.txt",
        file_suffix=".txt",
        source_path=r"C:\private\legacy.txt",
        file_sha256=sha256(b"legacy file").hexdigest(),
        text_sha256=sha256(text.encode("utf-8")).hexdigest(),
        byte_size=len(text),
        extracted_characters=len(text),
        segment_count=1,
        extraction_method="utf8_text",
        extractor_version="legacy-v14",
        extraction_status="extracted",
    )
    SourceDocumentRepository(repository).save_import(document, [segment])
    with repository._connection() as connection:
        _rollback_post_v18(connection)
        rollback_resume_product_schema_v18(connection, allow_data_loss=True)
        rollback_candidate_contribution_hypothesis_schema_v17(
            connection,
            allow_data_loss=True,
        )
        rollback_source_document_multimodal_schema_v16(
            connection,
            allow_data_loss=True,
        )
        rollback_source_document_lifecycle_schema_v15(
            connection,
            allow_data_loss=True,
        )

    migrated = CareerRepository(database_path)

    assert migrated.integrity_report()["schemaVersion"] == CAREER_SCHEMA_VERSION
    with migrated._connection() as connection:
        state = connection.execute(
            """
            SELECT status, source_path_hash
            FROM source_document_lifecycle_states
            WHERE document_id = 'legacy_v14_document'
            """
        ).fetchone()
    assert state["status"] == "active"
    assert state["source_path_hash"] == sha256(
        document.source_path.encode("utf-8")
    ).hexdigest()
    assert list(
        (tmp_path / "backups").glob(
            f"career_before_v{CAREER_SCHEMA_VERSION}_*.sqlite3"
        )
    )


def test_pre_release_v15_lifecycle_shape_is_repaired_without_path_copy(
    tmp_path,
) -> None:
    database_path = tmp_path / "career.sqlite3"
    repository = CareerRepository(database_path)
    with repository._connection() as connection:
        _insert_document(connection, document_id="pre_release_document")
        connection.execute("DROP TABLE source_document_lifecycle_states")
        connection.execute(
            """
            CREATE TABLE source_document_lifecycle_states(
                document_id TEXT PRIMARY KEY,
                status TEXT NOT NULL
            )
            """
        )
        connection.execute(
            """
            INSERT INTO source_document_lifecycle_states(document_id, status)
            VALUES ('pre_release_document', 'active')
            """
        )
        rollback_candidate_platform_capability_schema_v21(
            connection,
            allow_data_loss=True,
            authorization_phrase=(
                "ROLLBACK_CANDIDATE_PLATFORM_CAPABILITY_V21_TO_V20"
            ),
        )
        connection.execute("PRAGMA user_version = 15")

    reopened = CareerRepository(database_path)

    with reopened._connection() as connection:
        state = connection.execute(
            """
            SELECT * FROM source_document_lifecycle_states
            WHERE document_id = 'pre_release_document'
            """
        ).fetchone()
    assert state["version"] == 1
    assert state["content_fingerprint"]
    assert state["source_path_hash"] == sha256(
        r"C:\private\project.txt".encode("utf-8")
    ).hexdigest()
    assert "private" not in str(dict(state)).casefold()


def test_v15_migration_rolls_back_every_table_on_backfill_failure(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    with repository._connection() as connection:
        _rollback_post_v18(connection)
        rollback_resume_product_schema_v18(connection, allow_data_loss=True)
        rollback_candidate_contribution_hypothesis_schema_v17(
            connection,
            allow_data_loss=True,
        )
        rollback_source_document_multimodal_schema_v16(
            connection,
            allow_data_loss=True,
        )
        rollback_source_document_lifecycle_schema_v15(
            connection,
            allow_data_loss=True,
        )
        _insert_document(connection, segment_count="invalid_integer")
        with pytest.raises(ValueError):
            apply_source_document_lifecycle_schema_v15(connection)
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 14
        assert connection.execute(
            """
            SELECT 1 FROM sqlite_master
            WHERE type = 'table' AND name = 'source_document_lifecycle_states'
            """
        ).fetchone() is None


def test_v15_rollback_requires_explicit_data_loss_confirmation(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    with repository._connection() as connection:
        _rollback_post_v18(connection)
        rollback_resume_product_schema_v18(connection, allow_data_loss=True)
        rollback_candidate_contribution_hypothesis_schema_v17(
            connection,
            allow_data_loss=True,
        )
        rollback_source_document_multimodal_schema_v16(
            connection,
            allow_data_loss=True,
        )
        apply_source_document_lifecycle_schema_v15(connection)
        with pytest.raises(PermissionError, match="discards purge reports"):
            rollback_source_document_lifecycle_schema_v15(connection)
        rollback_source_document_lifecycle_schema_v15(
            connection,
            allow_data_loss=True,
        )
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 14


def test_lifecycle_models_are_versioned_bounded_and_path_free() -> None:
    now = datetime.now(timezone.utc).isoformat()
    state = DocumentLifecycleState(
        document_id="document_fixture",
        status="removed",
        version=2,
        content_fingerprint=sha256(b"content").hexdigest(),
        file_sha256=sha256(b"file").hexdigest(),
        display_name="Project Notes.pdf",
        source_path_hash=sha256(b"private path").hexdigest(),
        removed_at=now,
        created_at=now,
        updated_at=now,
    )
    public_state = state.to_public_dict()
    assert public_state["status"] == "removed"
    assert public_state["codexAccessAllowed"] is False
    assert "path" not in str(public_state).casefold()

    policy = DocumentRetentionPolicy(actor="user", created_at=now)
    assert policy.to_public_dict()["retentionIsFinite"] is True
    with pytest.raises(ValueError, match="out of range"):
        DocumentRetentionPolicy(
            minimal_audit_retention_days=0,
            created_at=now,
        ).validate()

    payload = {
        "clearedBySystem": [],
        "retainedUntil": [],
        "userActionRequired": [],
        "confirmedFacts": [],
        "draftEvidence": [],
        "dependentArtifacts": [],
    }
    report = DocumentPurgeImpactReport(
        report_id="purge_report_fixture",
        document_id="document_fixture",
        report_version=1,
        lifecycle_version=2,
        dependency_fingerprint=semantic_fingerprint(payload),
        report_fingerprint=semantic_fingerprint(
            {"documentId": "document_fixture", "payload": payload}
        ),
        status="preview",
        payload=payload,
        expires_at=now,
        created_at=now,
        updated_at=now,
    )
    assert report.to_public_dict()["status"] == "preview"
