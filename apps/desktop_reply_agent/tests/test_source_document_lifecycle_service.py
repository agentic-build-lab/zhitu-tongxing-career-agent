from __future__ import annotations

from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path

import pytest

from desktop_reply_agent.candidate_evidence import CandidateEvidenceService
from desktop_reply_agent.career_store import CAREER_SCHEMA_VERSION, CareerRepository
from desktop_reply_agent.source_document_lifecycle_models import (
    DocumentRetentionPolicy,
)
from desktop_reply_agent.source_document_lifecycle_repository import (
    SourceDocumentLifecycleRepository,
)
from desktop_reply_agent.source_document_lifecycle_service import (
    PURGED_CONTENT_DIGEST,
    SourceDocumentLifecycleService,
)
from desktop_reply_agent.source_document_models import (
    DocumentAnalysisRun,
    SourceDocument,
    SourceDocumentSegment,
)
from desktop_reply_agent.source_document_multimodal_models import (
    ExternalImageAnalysisAuthorization,
)
from desktop_reply_agent.source_document_multimodal_repository import (
    SourceDocumentMultimodalRepository,
)
from desktop_reply_agent.source_document_repository import SourceDocumentRepository


def _save_document(
    repository: CareerRepository,
    source_path: Path,
    *,
    document_id: str = "document_lifecycle",
    granted: bool = True,
) -> tuple[SourceDocument, SourceDocumentSegment]:
    source_path.parent.mkdir(parents=True, exist_ok=True)
    source_path.write_text("page one lifecycle evidence", encoding="utf-8")
    text = source_path.read_text(encoding="utf-8")
    segment = SourceDocumentSegment(
        segment_id=f"segment_{document_id}",
        document_id=document_id,
        ordinal=1,
        locator={"kind": "pdf_page", "page": 1},
        text=text,
    ).with_hashes()
    document = SourceDocument(
        document_id=document_id,
        document_kind="candidate",
        owner_type="candidate_profile",
        owner_id="primary",
        display_name="private_project.txt",
        file_suffix=".txt",
        source_path=str(source_path.resolve()),
        file_sha256=sha256(source_path.read_bytes()).hexdigest(),
        text_sha256=sha256(text.encode("utf-8")).hexdigest(),
        byte_size=len(source_path.read_bytes()),
        extracted_characters=len(text),
        segment_count=1,
        extraction_method="utf8_text",
        extractor_version="lifecycle_fixture_v1",
        extraction_status="extracted",
        codex_access_granted=granted,
    )
    SourceDocumentRepository(repository).save_import(document, [segment])
    return document, segment


def _save_candidate_dependencies(
    repository: CareerRepository,
    document: SourceDocument,
    segment: SourceDocumentSegment,
) -> tuple[str, str, str]:
    source_reference = "candidate_source:" + sha256(b"fixture-anchor").hexdigest()
    evidence_service = CandidateEvidenceService(repository)
    confirmed = evidence_service.create_draft(
        evidence_id="candidate_evidence_confirmed_lifecycle",
        evidence_type="project",
        title="Confirmed project",
        objective="Build a local auditable document workflow",
        source_references=[source_reference],
        source_kind="model_suggestion",
        claims=[
            {
                "claim_id": "candidate_claim_confirmed_lifecycle",
                "claim_type": "experience",
                "statement": "Built a local auditable document workflow",
                "source_reference": source_reference,
                "use_scopes": ["analysis", "resume"],
            }
        ],
    )
    evidence_service.confirm(
        confirmed["record"]["evidence_id"],
        expected_version=1,
    )
    draft = evidence_service.create_draft(
        evidence_id="candidate_evidence_draft_lifecycle",
        evidence_type="project",
        title="Draft project",
        objective="Pending user review",
        source_references=[source_reference],
        source_kind="model_suggestion",
        claims=[
            {
                "claim_id": "candidate_claim_draft_lifecycle",
                "claim_type": "experience",
                "statement": "Pending unconfirmed source statement",
                "source_reference": source_reference,
                "use_scopes": ["analysis"],
            }
        ],
    )
    source_repository = SourceDocumentRepository(repository)
    run = DocumentAnalysisRun(
        analysis_run_id="candidate_document_analysis_lifecycle",
        document_id=document.document_id,
        analysis_kind="candidate_evidence",
        provider="fixture",
        model="fixture-model",
        input_fingerprint=sha256(b"input").hexdigest(),
        output_fingerprint=sha256(b"output").hexdigest(),
        used_segment_ids=[segment.segment_id],
        result={},
        status="processing",
    )
    claimed, created = source_repository.claim_analysis_run(run)
    assert created is True
    source_repository.complete_analysis_run(
        claimed.analysis_run_id,
        {
            "evidenceDraftIds": [
                confirmed["record"]["evidence_id"],
                draft["record"]["evidence_id"],
            ],
            "sourceAnchors": [
                {
                    "sourceReference": source_reference,
                    "segmentId": segment.segment_id,
                    "excerptSha256": sha256(b"excerpt").hexdigest(),
                }
            ],
        },
    )
    with repository._connection() as connection:
        connection.execute(
            """
            INSERT INTO resume_documents(
                resume_id, document_key, profile_id, document_kind,
                opportunity_id, title, head_revision_id, created_at, updated_at
            ) VALUES ('resume_lifecycle', 'master:primary', 'primary', 'master',
                      '', 'Master resume', 'resume_revision_lifecycle', ?, ?)
            """,
            (document.created_at, document.updated_at),
        )
        connection.execute(
            """
            INSERT INTO resume_revisions(
                revision_id, resume_id, parent_revision_id, version,
                content_json, content_hash, candidate_facts_fingerprint,
                status, created_by, created_at, updated_at
            ) VALUES ('resume_revision_lifecycle', 'resume_lifecycle', '', 1,
                      ?, ?, ?, 'approved', 'user', ?, ?)
            """,
            (
                json.dumps(
                    {"candidateEvidenceId": confirmed["record"]["evidence_id"]}
                ),
                sha256(b"resume").hexdigest(),
                sha256(b"facts").hexdigest(),
                document.created_at,
                document.updated_at,
            ),
        )
    return (
        confirmed["record"]["evidence_id"],
        draft["record"]["evidence_id"],
        source_reference,
    )


def test_v15_repository_integration_remove_hide_restore_without_regrant(
    tmp_path: Path,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    document, _ = _save_document(repository, tmp_path / "user" / "source.txt")
    source_repository = SourceDocumentRepository(repository)
    lifecycle = SourceDocumentLifecycleService(repository)

    assert CAREER_SCHEMA_VERSION >= 18
    health = repository.integrity_report()
    assert health["schemaVersion"] == CAREER_SCHEMA_VERSION
    assert health["sourceDocumentLifecycle"]["healthy"] is True
    assert lifecycle.repository.get_state(document.document_id).status == "active"

    removed = lifecycle.remove(document.document_id, expected_version=1)
    assert removed["status"] == "removed"
    assert source_repository.get_document(document.document_id) is None
    assert source_repository.list_documents() == []
    hidden = source_repository.get_document(
        document.document_id,
        include_inactive=True,
    )
    assert hidden is not None and hidden.codex_access_granted is False
    replay = lifecycle.remove(document.document_id, expected_version=1)
    assert replay["idempotentReplay"] is True

    restored = lifecycle.restore(document.document_id, expected_version=2)
    assert restored["status"] == "active"
    assert restored["codexAccessGranted"] is False
    visible = source_repository.get_document(document.document_id)
    assert visible is not None and visible.codex_access_granted is False
    with pytest.raises(RuntimeError, match="changed"):
        lifecycle.remove(document.document_id, expected_version=1)


def test_remove_revokes_external_image_authorization_without_restore_regrant(
    tmp_path: Path,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    document, _ = _save_document(repository, tmp_path / "user" / "source.txt")
    multimodal = SourceDocumentMultimodalRepository(repository)
    authorization = ExternalImageAnalysisAuthorization(
        authorization_id="authorization_lifecycle",
        document_id=document.document_id,
        analyzer="external_visual",
        purpose="Review selected diagrams only",
        granted_by="user",
        expires_at=(datetime.now(timezone.utc) + timedelta(hours=1)).isoformat(),
    )
    multimodal.save_authorization(authorization)

    lifecycle = SourceDocumentLifecycleService(repository)
    removed = lifecycle.remove(document.document_id, expected_version=1)
    assert removed["status"] == "removed"
    revoked = multimodal.get_authorization(authorization.authorization_id)
    assert revoked is not None and revoked.status == "revoked"
    assert repository.integrity_report()["sourceDocumentMultimodal"]["healthy"] is True

    lifecycle.restore(document.document_id, expected_version=2)
    still_revoked = multimodal.get_authorization(authorization.authorization_id)
    assert still_revoked is not None and still_revoked.status == "revoked"


def test_read_only_impact_preview_and_analysis_projection_are_path_free(
    tmp_path: Path,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    document, segment = _save_document(repository, tmp_path / "user" / "source.txt")
    _save_candidate_dependencies(repository, document, segment)
    writable = SourceDocumentLifecycleService(repository)
    writable.remove(document.document_id, expected_version=1)
    read_only = SourceDocumentLifecycleService(repository, read_only=True)

    report = read_only.preview_purge(
        document.document_id,
        expected_version=2,
        persist=False,
    )
    assert report["persisted"] is False
    assert len(report["confirmedFacts"]) == 1
    assert len(report["draftEvidence"]) == 1
    assert report["dependentArtifacts"][0]["artifactType"] == "resume_revision"
    assert any(item["kind"] == "analysis_runs" for item in report["clearedBySystem"])
    assert any(
        item["kind"] == "source_file_outside_managed_vault"
        for item in report["userActionRequired"]
    )
    assert any(
        item["kind"] == "user_downloaded_copies"
        for item in report["userActionRequired"]
    )
    assert "source.txt" not in json.dumps(report, ensure_ascii=False)
    with pytest.raises(PermissionError, match="read-only"):
        read_only.preview_purge(
            document.document_id,
            expected_version=2,
            persist=True,
        )

    # Analysis projection is also available from a verified read-only handle.
    restored = writable.restore(document.document_id, expected_version=2)
    projection = read_only.analysis_projection(
        document.document_id,
        cache_hit=True,
    )
    assert restored["status"] == "active"
    assert projection["analysis"]["usedSegments"][0]["segmentId"] == segment.segment_id
    assert projection["analysis"]["usedSegments"][0]["locator"]["page"] == 1
    assert projection["analysis"]["returnedCharacters"] == len(segment.text)
    assert projection["analysis"]["estimatedTokens"] == segment.token_estimate
    assert projection["analysis"]["tokenCountIsEstimated"] is True
    assert projection["analysis"]["cacheHit"] is True
    assert projection["analysis"]["estimatedTokensSaved"] == segment.token_estimate


def test_remove_blocks_inflight_analysis_completion(tmp_path: Path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    document, segment = _save_document(repository, tmp_path / "user" / "source.txt")
    source_repository = SourceDocumentRepository(repository)
    run = DocumentAnalysisRun(
        analysis_run_id="inflight_analysis_lifecycle",
        document_id=document.document_id,
        analysis_kind="candidate_evidence",
        provider="fixture",
        model="fixture-model",
        input_fingerprint=sha256(b"inflight-input").hexdigest(),
        output_fingerprint=sha256(b"inflight-output").hexdigest(),
        used_segment_ids=[segment.segment_id],
        result={},
        status="processing",
    )
    source_repository.claim_analysis_run(run)

    SourceDocumentLifecycleService(repository).remove(
        document.document_id,
        expected_version=1,
    )

    with pytest.raises(PermissionError, match="revoked"):
        source_repository.complete_analysis_run(
            run.analysis_run_id,
            {"privateResult": "must not be committed after removal"},
        )
    stored = source_repository.get_analysis_run(
        run.analysis_run_id,
        include_inactive=True,
    )
    assert stored is not None and stored.status == "processing"
    assert stored.result == {}


def test_confirmed_fact_cancel_preserves_document_and_fact_chain(tmp_path: Path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    document, segment = _save_document(repository, tmp_path / "user" / "source.txt")
    confirmed_id, _, _ = _save_candidate_dependencies(repository, document, segment)
    lifecycle = SourceDocumentLifecycleService(repository)
    lifecycle.remove(document.document_id, expected_version=1)
    report = lifecycle.preview_purge(document.document_id, expected_version=2)

    result = lifecycle.purge(
        report["reportId"],
        expected_lifecycle_version=report["lifecycleVersion"],
        confirmed_fact_action="cancel",
        artifact_actions={},
    )

    assert result["purged"] is False
    assert result["reasonCode"] == "confirmed_facts_preserved"
    assert lifecycle.repository.get_state(document.document_id).status == "removed"
    assert SourceDocumentRepository(repository).get_document(
        document.document_id,
        include_inactive=True,
    ) is not None
    assert CandidateEvidenceService(repository).get(confirmed_id)["record"][
        "status"
    ] == "user_confirmed"


def test_purge_deactivates_confirmed_facts_deletes_drafts_and_content(
    tmp_path: Path,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    user_source = tmp_path / "user" / "source.txt"
    document, segment = _save_document(repository, user_source)
    confirmed_id, draft_id, _ = _save_candidate_dependencies(
        repository,
        document,
        segment,
    )
    lifecycle = SourceDocumentLifecycleService(repository)
    lifecycle.remove(document.document_id, expected_version=1)
    report = lifecycle.preview_purge(document.document_id, expected_version=2)
    artifact = report["dependentArtifacts"][0]

    result = lifecycle.purge(
        report["reportId"],
        expected_lifecycle_version=report["lifecycleVersion"],
        confirmed_fact_action="deactivate",
        artifact_actions={artifact["actionKey"]: "invalidated"},
    )

    assert result["purged"] is True
    assert result["confirmedFactsDeactivated"] == 1
    assert result["draftEvidenceDeleted"] == 1
    assert user_source.exists() is True  # arbitrary user paths are never deleted
    state = lifecycle.repository.get_state(document.document_id)
    assert state.status == "purged"
    assert state.content_fingerprint == PURGED_CONTENT_DIGEST
    assert state.file_sha256 == PURGED_CONTENT_DIGEST
    assert state.source_path_hash == PURGED_CONTENT_DIGEST
    assert state.display_name == "Purged document"
    assert SourceDocumentRepository(repository).get_document(
        document.document_id,
        include_inactive=True,
    ) is None
    confirmed = CandidateEvidenceService(repository).get(confirmed_id)
    assert confirmed["record"]["status"] == "rejected"
    assert confirmed["claims"][0]["status"] == "rejected"
    with pytest.raises(ValueError):
        CandidateEvidenceService(repository).get(draft_id)
    with repository._connection() as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM source_document_segments WHERE document_id = ?",
            (document.document_id,),
        ).fetchone()[0] == 0
        assert connection.execute(
            "SELECT COUNT(*) FROM document_analysis_runs WHERE document_id = ?",
            (document.document_id,),
        ).fetchone()[0] == 0
        revision = connection.execute(
            "SELECT status, approved_at FROM resume_revisions WHERE revision_id = ?",
            (artifact["artifactId"],),
        ).fetchone()
        assert tuple(revision) == ("fact_review_required", "")
        minimal = connection.execute(
            "SELECT * FROM source_document_minimal_audit_records"
        ).fetchone()
        assert minimal is not None
        assert "source.txt" not in str(dict(minimal))
    assert lifecycle.repository.list_artifact_invalidations(
        document.document_id
    )[0]["action"] == "invalidated"
    replay = lifecycle.purge(
        report["reportId"],
        expected_lifecycle_version=report["lifecycleVersion"],
        confirmed_fact_action="deactivate",
        artifact_actions={artifact["actionKey"]: "invalidated"},
    )
    assert replay["idempotentReplay"] is True


def test_managed_file_is_restored_when_database_purge_rolls_back(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    vault = tmp_path / "managed_vault"
    managed_source = vault / "document.txt"
    document, _ = _save_document(repository, managed_source)
    lifecycle = SourceDocumentLifecycleService(
        repository,
        managed_vault_root=vault,
    )
    lifecycle.remove(document.document_id, expected_version=1)
    report = lifecycle.preview_purge(document.document_id, expected_version=2)

    def fail_after_file_stage(connection, document_id):
        raise RuntimeError("injected transaction failure")

    monkeypatch.setattr(
        SourceDocumentLifecycleService,
        "_delete_optional_document_data",
        staticmethod(fail_after_file_stage),
    )
    with pytest.raises(RuntimeError, match="injected"):
        lifecycle.purge(
            report["reportId"],
            expected_lifecycle_version=report["lifecycleVersion"],
            confirmed_fact_action="not_applicable",
            artifact_actions={},
        )

    assert managed_source.read_text(encoding="utf-8") == "page one lifecycle evidence"
    assert lifecycle.repository.get_state(document.document_id).status == "purge_pending"
    assert SourceDocumentRepository(repository).get_document(
        document.document_id,
        include_inactive=True,
    ) is not None


def test_successful_purge_removes_only_managed_file_index_and_cache(
    tmp_path: Path,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    vault = tmp_path / "managed_vault"
    managed_source = vault / "document.txt"
    document, _ = _save_document(repository, managed_source)
    with repository._connection() as connection:
        connection.execute(
            """
            CREATE TABLE source_document_index_entries(
                entry_id TEXT PRIMARY KEY, document_id TEXT NOT NULL, body TEXT NOT NULL
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE source_document_cache_entries(
                entry_id TEXT PRIMARY KEY, document_id TEXT NOT NULL, body TEXT NOT NULL
            )
            """
        )
        connection.execute(
            "INSERT INTO source_document_index_entries VALUES ('index_1', ?, 'private index')",
            (document.document_id,),
        )
        connection.execute(
            "INSERT INTO source_document_cache_entries VALUES ('cache_1', ?, 'private cache')",
            (document.document_id,),
        )
    lifecycle = SourceDocumentLifecycleService(
        repository,
        managed_vault_root=vault,
    )
    lifecycle.remove(document.document_id, expected_version=1)
    report = lifecycle.preview_purge(document.document_id, expected_version=2)
    kinds = {item["kind"] for item in report["clearedBySystem"]}
    assert {"managed_original_file", "index_entries", "document_cache"} <= kinds

    lifecycle.purge(
        report["reportId"],
        expected_lifecycle_version=report["lifecycleVersion"],
        confirmed_fact_action="not_applicable",
        artifact_actions={},
    )

    assert managed_source.exists() is False
    with repository._connection() as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM source_document_index_entries"
        ).fetchone()[0] == 0
        assert connection.execute(
            "SELECT COUNT(*) FROM source_document_cache_entries"
        ).fetchone()[0] == 0


def test_purge_discovers_and_clears_system_saved_resume_exports(
    tmp_path: Path,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    source_path = tmp_path / "user" / "source.txt"
    document, segment = _save_document(repository, source_path)
    _save_candidate_dependencies(repository, document, segment)
    export_root = tmp_path / "outputs" / "resumes"
    export_root.mkdir(parents=True)
    markdown = export_root / "candidate_resume.md"
    pdf = export_root / "candidate_resume.pdf"
    manifest = export_root / "candidate_resume_export_manifest.json"
    markdown.write_text("private derived resume", encoding="utf-8")
    pdf.write_bytes(b"private derived PDF")
    manifest.write_text(
        json.dumps(
            {
                "revisionId": "resume_revision_lifecycle",
                "files": {
                    "markdown": {"path": str(markdown)},
                    "pdf": {"path": str(pdf)},
                },
            }
        ),
        encoding="utf-8",
    )
    lifecycle = SourceDocumentLifecycleService(
        repository,
        managed_export_root=export_root,
    )
    lifecycle.remove(document.document_id, expected_version=1)
    report = lifecycle.preview_purge(document.document_id, expected_version=2)
    exported = next(
        item
        for item in report["clearedBySystem"]
        if item["kind"] == "system_saved_resume_exports"
    )
    assert exported["count"] == 3
    assert exported["revisionCount"] == 1
    assert "candidate_resume" not in json.dumps(report, ensure_ascii=False)
    resume_artifact = next(
        item
        for item in report["dependentArtifacts"]
        if item["artifactType"] == "resume_revision"
    )

    lifecycle.purge(
        report["reportId"],
        expected_lifecycle_version=report["lifecycleVersion"],
        confirmed_fact_action="deactivate",
        artifact_actions={resume_artifact["actionKey"]: "invalidated"},
    )

    assert source_path.exists() is True
    assert markdown.exists() is False
    assert pdf.exists() is False
    assert manifest.exists() is False


def test_finite_policy_cas_and_retention_cleanup(tmp_path: Path) -> None:
    now = datetime(2026, 8, 1, 12, tzinfo=timezone.utc)
    repository = CareerRepository(tmp_path / "career.sqlite3")
    document, _ = _save_document(repository, tmp_path / "user" / "source.txt")
    lifecycle = SourceDocumentLifecycleService(repository, clock=lambda: now)
    current = lifecycle.repository.get_current_policy()
    updated = DocumentRetentionPolicy(
        version=current.version + 1,
        removed_document_retention_days=7,
        backup_retention_days=1,
        minimal_audit_retention_days=30,
        impact_report_ttl_days=1,
        actor="user",
        created_at=now.isoformat(),
    )
    lifecycle.repository.save_policy(updated, expected_version=current.version)
    with pytest.raises(RuntimeError, match="changed"):
        lifecycle.repository.save_policy(
            DocumentRetentionPolicy(
                version=current.version + 1,
                actor="user",
                created_at=now.isoformat(),
            ),
            expected_version=current.version,
        )

    lifecycle.remove(document.document_id, expected_version=1)
    report = lifecycle.preview_purge(document.document_id, expected_version=2)
    later = SourceDocumentLifecycleService(
        repository,
        clock=lambda: now + timedelta(days=2),
    )
    cleanup = later.cleanup_expired_retention()
    assert cleanup["expiredReports"] == 1
    assert cleanup["returnedToRemoved"] == 1
    assert later.repository.get_state(document.document_id).status == "removed"


def test_verified_read_only_repository_rejects_policy_write(tmp_path: Path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    read_only = SourceDocumentLifecycleRepository(repository, read_only=True)
    current = read_only.get_current_policy()
    with pytest.raises(PermissionError, match="read-only"):
        read_only.save_policy(
            DocumentRetentionPolicy(
                version=current.version + 1,
                actor="user",
            ),
            expected_version=current.version,
        )
