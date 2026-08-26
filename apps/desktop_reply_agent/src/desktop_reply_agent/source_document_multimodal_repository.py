from __future__ import annotations

from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sqlite3
from typing import Any, Iterator
from uuid import uuid4

from .source_document_multimodal_models import (
    DocumentStructureSegment,
    ExternalImageAnalysisAuthorization,
    MultimodalIngestionBundle,
    MultimodalIngestionRun,
    OcrSpan,
    VisualInferenceDraft,
    semantic_fingerprint,
    utc_now_iso,
)
from .source_document_multimodal_schema import (
    apply_source_document_multimodal_schema_v16_draft,
)


_IDENTIFIER_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,159}")


def _table_exists(connection: sqlite3.Connection, table_name: str) -> bool:
    return (
        connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
            (table_name,),
        ).fetchone()
        is not None
    )


def _identifier(value: str, label: str) -> str:
    normalized = str(value).strip()
    if not _IDENTIFIER_PATTERN.fullmatch(normalized):
        raise ValueError(f"{label} is invalid")
    return normalized


def _json_object(value: dict[str, Any], label: str, maximum_bytes: int = 16_000) -> str:
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be a JSON object")
    try:
        encoded = json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label} must be JSON serializable") from exc
    if len(encoded.encode("utf-8")) > maximum_bytes:
        raise ValueError(f"{label} is too large")
    if "\x00" in encoded:
        raise ValueError(f"{label} contains a null byte")
    return encoded


class SourceDocumentMultimodalRepository:
    """Audited persistence boundary for T-008 draft artifacts.

    The repository deliberately does not mutate ``PRAGMA user_version``.  The
    application-level v16 migration is owned by the later integration task;
    isolated callers and tests may explicitly install the additive draft
    tables with :meth:`initialize_draft_schema`.
    """

    def __init__(self, database: Path | object) -> None:
        raw_path = getattr(database, "path", database)
        self.path = Path(raw_path)

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=5.0)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 5000")
        return connection

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        connection = self._connect()
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def initialize_draft_schema(self) -> None:
        with self._connection() as connection:
            apply_source_document_multimodal_schema_v16_draft(connection)

    @staticmethod
    def _append_audit(
        connection: sqlite3.Connection,
        *,
        document_id: str,
        event_type: str,
        target_id: str,
        actor: str,
        payload: dict[str, Any],
    ) -> None:
        normalized_document_id = _identifier(document_id, "document_id")
        normalized_event_type = _identifier(event_type, "event_type")
        normalized_target_id = _identifier(target_id, "target_id")
        normalized_actor = _identifier(actor, "actor")
        payload_json = _json_object(payload, "audit payload", 12_000)
        connection.execute(
            """
            INSERT INTO source_document_multimodal_audit_events(
                audit_id, document_id, event_type, target_id,
                actor, payload_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                f"multimodal_audit_{uuid4().hex}",
                normalized_document_id,
                normalized_event_type,
                normalized_target_id,
                normalized_actor,
                payload_json,
                utc_now_iso(),
            ),
        )

    def append_audit_event(
        self,
        *,
        document_id: str,
        event_type: str,
        target_id: str,
        actor: str,
        payload: dict[str, Any],
    ) -> None:
        with self._connection() as connection:
            self._append_audit(
                connection,
                document_id=document_id,
                event_type=event_type,
                target_id=target_id,
                actor=actor,
                payload=payload,
            )

    @staticmethod
    def _authorization_from_row(
        row: sqlite3.Row,
    ) -> ExternalImageAnalysisAuthorization:
        payload = json.loads(str(row["payload_json"]))
        authorization = ExternalImageAnalysisAuthorization.from_dict(dict(payload))
        if authorization.fingerprint() != str(row["fingerprint"]):
            raise RuntimeError("external image authorization fingerprint mismatch")
        if (
            authorization.authorization_id != str(row["authorization_id"])
            or authorization.document_id != str(row["document_id"])
            or authorization.status != str(row["status"])
        ):
            raise RuntimeError("external image authorization row is inconsistent")
        return authorization

    def save_authorization(
        self,
        authorization: ExternalImageAnalysisAuthorization,
        *,
        actor: str = "user",
    ) -> tuple[ExternalImageAnalysisAuthorization, bool]:
        authorization.validate()
        if _identifier(actor, "actor") != authorization.granted_by:
            raise ValueError("authorization actor must match granted_by")
        now = utc_now_iso()
        payload_json = json.dumps(
            authorization.to_dict(),
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        fingerprint = authorization.fingerprint()
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            if _table_exists(connection, "source_document_lifecycle_states"):
                lifecycle = connection.execute(
                    """
                    SELECT status FROM source_document_lifecycle_states
                    WHERE document_id = ?
                    """,
                    (authorization.document_id,),
                ).fetchone()
                if lifecycle is None or str(lifecycle["status"]) != "active":
                    raise ValueError(
                        "external image analysis can only be authorized for an active source document"
                    )
            existing = connection.execute(
                """
                SELECT * FROM source_document_image_analysis_authorizations
                WHERE authorization_id = ?
                """,
                (authorization.authorization_id,),
            ).fetchone()
            if existing is not None:
                parsed = self._authorization_from_row(existing)
                if parsed.fingerprint() != fingerprint:
                    raise RuntimeError("authorization id already belongs to another grant")
                return parsed, False
            connection.execute(
                """
                INSERT INTO source_document_image_analysis_authorizations(
                    authorization_id, document_id, analyzer, purpose,
                    granted_by, status, expires_at, payload_json,
                    fingerprint, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    authorization.authorization_id,
                    authorization.document_id,
                    authorization.analyzer,
                    authorization.purpose,
                    authorization.granted_by,
                    authorization.status,
                    authorization.expires_at,
                    payload_json,
                    fingerprint,
                    authorization.created_at,
                    now,
                ),
            )
            self._append_audit(
                connection,
                document_id=authorization.document_id,
                event_type="external_image_authorization_granted",
                target_id=authorization.authorization_id,
                actor=actor,
                payload={
                    "analyzer": authorization.analyzer,
                    "expires_at": authorization.expires_at,
                    "authorization_fingerprint": fingerprint,
                },
            )
        return authorization, True

    def get_authorization(
        self,
        authorization_id: str,
    ) -> ExternalImageAnalysisAuthorization | None:
        normalized = _identifier(authorization_id, "authorization_id")
        with self._connection() as connection:
            row = connection.execute(
                """
                SELECT * FROM source_document_image_analysis_authorizations
                WHERE authorization_id = ?
                """,
                (normalized,),
            ).fetchone()
        return self._authorization_from_row(row) if row is not None else None

    def revoke_authorization(
        self,
        authorization_id: str,
        *,
        actor: str = "user",
    ) -> ExternalImageAnalysisAuthorization:
        normalized = _identifier(authorization_id, "authorization_id")
        normalized_actor = _identifier(actor, "actor")
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                """
                SELECT * FROM source_document_image_analysis_authorizations
                WHERE authorization_id = ?
                """,
                (normalized,),
            ).fetchone()
            if row is None:
                raise ValueError("external image authorization does not exist")
            current = self._authorization_from_row(row)
            if current.granted_by != normalized_actor:
                raise ValueError("only the granting user can revoke this authorization")
            if current.status == "revoked":
                return current
            revoked = replace(current, status="revoked")
            revoked.validate()
            now = utc_now_iso()
            connection.execute(
                """
                UPDATE source_document_image_analysis_authorizations
                SET status = 'revoked', payload_json = ?, fingerprint = ?, updated_at = ?
                WHERE authorization_id = ? AND status = 'granted'
                """,
                (
                    json.dumps(
                        revoked.to_dict(),
                        ensure_ascii=False,
                        sort_keys=True,
                        separators=(",", ":"),
                    ),
                    revoked.fingerprint(),
                    now,
                    normalized,
                ),
            )
            self._append_audit(
                connection,
                document_id=revoked.document_id,
                event_type="external_image_authorization_revoked",
                target_id=revoked.authorization_id,
                actor=normalized_actor,
                payload={"analyzer": revoked.analyzer},
            )
        return revoked

    @staticmethod
    def _run_from_row(row: sqlite3.Row) -> MultimodalIngestionRun:
        run = MultimodalIngestionRun.from_dict(
            dict(json.loads(str(row["payload_json"])))
        )
        if run.fingerprint() != str(row["fingerprint"]):
            raise RuntimeError("multimodal ingestion run fingerprint mismatch")
        for key, expected in (
            ("run_id", run.run_id),
            ("document_id", run.document_id),
            ("input_fingerprint", run.input_fingerprint),
            ("artifact_fingerprint", run.artifact_fingerprint),
        ):
            if str(row[key]) != expected:
                raise RuntimeError("multimodal ingestion run row is inconsistent")
        return run

    @staticmethod
    def _segment_from_row(row: sqlite3.Row) -> DocumentStructureSegment:
        item = DocumentStructureSegment.from_dict(
            dict(json.loads(str(row["payload_json"])))
        )
        if item.fingerprint() != str(row["fingerprint"]):
            raise RuntimeError("document structure segment fingerprint mismatch")
        return item

    @staticmethod
    def _ocr_span_from_row(row: sqlite3.Row) -> OcrSpan:
        item = OcrSpan.from_dict(dict(json.loads(str(row["payload_json"]))))
        if item.fingerprint() != str(row["fingerprint"]):
            raise RuntimeError("OCR span fingerprint mismatch")
        return item

    @staticmethod
    def _visual_draft_from_row(row: sqlite3.Row) -> VisualInferenceDraft:
        item = VisualInferenceDraft.from_dict(
            dict(json.loads(str(row["payload_json"])))
        )
        if item.fingerprint() != str(row["fingerprint"]):
            raise RuntimeError("visual inference draft fingerprint mismatch")
        return item

    @classmethod
    def _bundle_for_run(
        cls,
        connection: sqlite3.Connection,
        run_row: sqlite3.Row,
    ) -> MultimodalIngestionBundle:
        run = cls._run_from_row(run_row)
        segment_rows = connection.execute(
            """
            SELECT * FROM source_document_structure_segments_v2
            WHERE run_id = ? ORDER BY ordinal, segment_id
            """,
            (run.run_id,),
        ).fetchall()
        ocr_rows = connection.execute(
            """
            SELECT * FROM source_document_ocr_spans_v2
            WHERE run_id = ? ORDER BY page_index, image_index, span_id
            """,
            (run.run_id,),
        ).fetchall()
        visual_rows = connection.execute(
            """
            SELECT * FROM source_document_visual_inference_drafts_v2
            WHERE run_id = ? ORDER BY page_index, image_index, draft_id
            """,
            (run.run_id,),
        ).fetchall()
        bundle = MultimodalIngestionBundle(
            run=run,
            structure_segments=tuple(cls._segment_from_row(row) for row in segment_rows),
            ocr_spans=tuple(cls._ocr_span_from_row(row) for row in ocr_rows),
            visual_drafts=tuple(cls._visual_draft_from_row(row) for row in visual_rows),
        )
        bundle.validate()
        return bundle

    def get_bundle_by_input_fingerprint(
        self,
        input_fingerprint: str,
    ) -> MultimodalIngestionBundle | None:
        normalized = str(input_fingerprint).strip().casefold()
        if not re.fullmatch(r"[0-9a-f]{64}", normalized):
            raise ValueError("input_fingerprint must be a SHA-256 hex digest")
        with self._connection() as connection:
            row = connection.execute(
                """
                SELECT * FROM source_document_multimodal_ingestion_runs
                WHERE input_fingerprint = ?
                """,
                (normalized,),
            ).fetchone()
            if row is None:
                return None
            return self._bundle_for_run(connection, row)

    def get_bundle(self, run_id: str) -> MultimodalIngestionBundle | None:
        normalized = _identifier(run_id, "run_id")
        with self._connection() as connection:
            row = connection.execute(
                """
                SELECT * FROM source_document_multimodal_ingestion_runs
                WHERE run_id = ?
                """,
                (normalized,),
            ).fetchone()
            if row is None:
                return None
            return self._bundle_for_run(connection, row)

    def save_bundle(
        self,
        bundle: MultimodalIngestionBundle,
        *,
        actor: str = "system",
    ) -> tuple[MultimodalIngestionBundle, bool]:
        bundle.validate()
        normalized_actor = _identifier(actor, "actor")
        if any(
            item.review_state != "pending" or item.reviewed_by
            for item in bundle.ocr_spans
        ):
            raise ValueError("new OCR ingestion artifacts must start pending and unreviewed")
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            existing_row = connection.execute(
                """
                SELECT * FROM source_document_multimodal_ingestion_runs
                WHERE input_fingerprint = ?
                """,
                (bundle.run.input_fingerprint,),
            ).fetchone()
            if existing_row is not None:
                existing = self._bundle_for_run(connection, existing_row)
                if (
                    existing.run.document_id != bundle.run.document_id
                    or existing.run.file_sha256 != bundle.run.file_sha256
                    or existing.run.artifact_fingerprint
                    != bundle.run.artifact_fingerprint
                ):
                    raise RuntimeError(
                        "input fingerprint collision or nondeterministic ingestion output"
                    )
                return existing, False

            for draft in bundle.visual_drafts:
                if not draft.external_analyzer:
                    continue
                authorization_row = connection.execute(
                    """
                    SELECT * FROM source_document_image_analysis_authorizations
                    WHERE authorization_id = ?
                    """,
                    (draft.authorization_id,),
                ).fetchone()
                if authorization_row is None:
                    raise ValueError(
                        "external visual draft requires a persisted authorization"
                    )
                authorization = self._authorization_from_row(authorization_row)
                if (
                    authorization.document_id != draft.document_id
                    or authorization.analyzer != draft.analyzer
                    or not authorization.is_active_at(datetime.now(timezone.utc))
                ):
                    raise ValueError(
                        "external visual draft authorization is inactive or mismatched"
                    )

            run = bundle.run
            connection.execute(
                """
                INSERT INTO source_document_multimodal_ingestion_runs(
                    run_id, document_id, input_fingerprint, artifact_fingerprint,
                    file_sha256, detected_mime, file_suffix, byte_size,
                    extractor_version, status, options_json, warnings_json,
                    structure_segment_count, ocr_span_count, visual_draft_count,
                    payload_json, fingerprint, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run.run_id,
                    run.document_id,
                    run.input_fingerprint,
                    run.artifact_fingerprint,
                    run.file_sha256,
                    run.detected_mime,
                    run.file_suffix,
                    run.byte_size,
                    run.extractor_version,
                    run.status,
                    json.dumps(run.options, ensure_ascii=False, sort_keys=True),
                    json.dumps(run.warnings, ensure_ascii=False),
                    run.structure_segment_count,
                    run.ocr_span_count,
                    run.visual_draft_count,
                    json.dumps(
                        run.to_dict(),
                        ensure_ascii=False,
                        sort_keys=True,
                        separators=(",", ":"),
                    ),
                    run.fingerprint(),
                    run.created_at,
                ),
            )
            connection.executemany(
                """
                INSERT INTO source_document_structure_segments_v2(
                    segment_id, run_id, document_id, ordinal, text, text_sha256,
                    locator_json, source_kind, fact_status, payload_json,
                    fingerprint, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        item.segment_id,
                        item.run_id,
                        item.document_id,
                        item.ordinal,
                        item.text,
                        item.text_sha256,
                        json.dumps(item.locator, ensure_ascii=False, sort_keys=True),
                        item.source_kind,
                        item.fact_status,
                        json.dumps(
                            item.to_dict(),
                            ensure_ascii=False,
                            sort_keys=True,
                            separators=(",", ":"),
                        ),
                        item.fingerprint(),
                        item.created_at,
                    )
                    for item in bundle.structure_segments
                ],
            )
            connection.executemany(
                """
                INSERT INTO source_document_ocr_spans_v2(
                    span_id, run_id, document_id, page_index, image_index,
                    text, bounding_box_json, engine, engine_version, confidence,
                    rotation_degrees, review_state, reviewed_by,
                    low_confidence_threshold, fact_status, payload_json,
                    fingerprint, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        item.span_id,
                        item.run_id,
                        item.document_id,
                        item.page_index,
                        item.image_index,
                        item.text,
                        json.dumps(item.bounding_box.to_dict(), sort_keys=True),
                        item.engine,
                        item.engine_version,
                        float(item.confidence),
                        item.rotation_degrees,
                        item.review_state,
                        item.reviewed_by,
                        float(item.low_confidence_threshold),
                        item.fact_status,
                        json.dumps(
                            item.to_dict(),
                            ensure_ascii=False,
                            sort_keys=True,
                            separators=(",", ":"),
                        ),
                        item.fingerprint(),
                        item.created_at,
                    )
                    for item in bundle.ocr_spans
                ],
            )
            connection.executemany(
                """
                INSERT INTO source_document_visual_inference_drafts_v2(
                    draft_id, run_id, document_id, page_index, image_index,
                    summary, bounding_box_json, analyzer, analyzer_version,
                    confidence, external_analyzer, authorization_id,
                    review_state, claim_type, fact_status, payload_json,
                    fingerprint, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        item.draft_id,
                        item.run_id,
                        item.document_id,
                        item.page_index,
                        item.image_index,
                        item.summary,
                        json.dumps(
                            item.bounding_box.to_dict() if item.bounding_box else None,
                            sort_keys=True,
                        ),
                        item.analyzer,
                        item.analyzer_version,
                        float(item.confidence),
                        int(item.external_analyzer),
                        item.authorization_id,
                        item.review_state,
                        item.claim_type,
                        item.fact_status,
                        json.dumps(
                            item.to_dict(),
                            ensure_ascii=False,
                            sort_keys=True,
                            separators=(",", ":"),
                        ),
                        item.fingerprint(),
                        item.created_at,
                    )
                    for item in bundle.visual_drafts
                ],
            )
            self._append_audit(
                connection,
                document_id=run.document_id,
                event_type="multimodal_ingestion_persisted",
                target_id=run.run_id,
                actor=normalized_actor,
                payload={
                    "input_fingerprint": run.input_fingerprint,
                    "artifact_fingerprint": run.artifact_fingerprint,
                    "detected_mime": run.detected_mime,
                    "status": run.status,
                    "structure_segment_count": run.structure_segment_count,
                    "ocr_span_count": run.ocr_span_count,
                    "visual_draft_count": run.visual_draft_count,
                },
            )
        return bundle, True

    def list_audit_events(
        self,
        document_id: str,
        *,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        normalized = _identifier(document_id, "document_id")
        bounded_limit = max(1, min(int(limit), 500))
        with self._connection() as connection:
            rows = connection.execute(
                """
                SELECT * FROM source_document_multimodal_audit_events
                WHERE document_id = ?
                ORDER BY created_at, audit_id LIMIT ?
                """,
                (normalized, bounded_limit),
            ).fetchall()
        return [
            {
                "audit_id": str(row["audit_id"]),
                "document_id": str(row["document_id"]),
                "event_type": str(row["event_type"]),
                "target_id": str(row["target_id"]),
                "actor": str(row["actor"]),
                "payload": dict(json.loads(str(row["payload_json"]))),
                "created_at": str(row["created_at"]),
            }
            for row in rows
        ]

    def authorization_is_active(
        self,
        authorization_id: str,
        *,
        document_id: str,
        analyzer: str,
        now: datetime | None = None,
    ) -> ExternalImageAnalysisAuthorization | None:
        authorization = self.get_authorization(authorization_id)
        if authorization is None:
            return None
        instant = now or datetime.now(timezone.utc)
        if (
            authorization.document_id != _identifier(document_id, "document_id")
            or authorization.analyzer != str(analyzer).strip()
            or not authorization.is_active_at(instant)
        ):
            return None
        return authorization


__all__ = ["SourceDocumentMultimodalRepository"]
