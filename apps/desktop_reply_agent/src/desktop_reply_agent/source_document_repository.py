from __future__ import annotations

from contextlib import contextmanager
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
from typing import Any, Iterator

from .source_document_models import (
    DocumentAnalysisRun,
    SourceDocument,
    SourceDocumentSegment,
    utc_now_iso,
)


class SourceDocumentRepository:
    """Persistence boundary for immutable, locally imported documents."""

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

    @staticmethod
    def _document_from_row(row: sqlite3.Row) -> SourceDocument:
        document = SourceDocument(
            document_id=str(row["document_id"]),
            document_kind=str(row["document_kind"]),
            owner_type=str(row["owner_type"]),
            owner_id=str(row["owner_id"]),
            display_name=str(row["display_name"]),
            file_suffix=str(row["file_suffix"]),
            source_path=str(row["source_path"]),
            file_sha256=str(row["file_sha256"]),
            text_sha256=str(row["text_sha256"]),
            byte_size=int(row["byte_size"]),
            extracted_characters=int(row["extracted_characters"]),
            segment_count=int(row["segment_count"]),
            extraction_method=str(row["extraction_method"]),
            extractor_version=str(row["extractor_version"]),
            extraction_status=str(row["extraction_status"]),
            warnings=list(json.loads(str(row["warnings_json"]))),
            codex_access_granted=bool(row["codex_access_granted"]),
            created_at=str(row["created_at"]),
            updated_at=str(row["updated_at"]),
        )
        document.validate()
        return document

    @staticmethod
    def _segment_from_row(row: sqlite3.Row) -> SourceDocumentSegment:
        segment = SourceDocumentSegment(
            segment_id=str(row["segment_id"]),
            document_id=str(row["document_id"]),
            ordinal=int(row["ordinal"]),
            locator=dict(json.loads(str(row["locator_json"]))),
            heading=str(row["heading"]),
            text=str(row["text"]),
            text_sha256=str(row["text_sha256"]),
            character_count=int(row["character_count"]),
            token_estimate=int(row["token_estimate"]),
            created_at=str(row["created_at"]),
        )
        segment.validate()
        return segment

    @staticmethod
    def _analysis_run_from_row(row: sqlite3.Row) -> DocumentAnalysisRun:
        run = DocumentAnalysisRun(
            analysis_run_id=str(row["analysis_run_id"]),
            document_id=str(row["document_id"]),
            analysis_kind=str(row["analysis_kind"]),
            provider=str(row["provider"]),
            model=str(row["model"]),
            input_fingerprint=str(row["input_fingerprint"]),
            output_fingerprint=str(row["output_fingerprint"]),
            used_segment_ids=list(json.loads(str(row["used_segment_ids_json"]))),
            result=dict(json.loads(str(row["result_json"]))),
            status=str(row["status"]),
            created_at=str(row["created_at"]),
            updated_at=str(row["updated_at"]),
        )
        run.validate()
        return run

    def save_import(
        self,
        document: SourceDocument,
        segments: list[SourceDocumentSegment],
    ) -> tuple[SourceDocument, list[SourceDocumentSegment], bool]:
        document.validate()
        for segment in segments:
            segment.validate()
            if segment.document_id != document.document_id:
                raise ValueError("资料片段不属于待保存文档")
        if document.segment_count != len(segments):
            raise ValueError("资料文档分段数量与实际片段不一致")
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            existing_row = connection.execute(
                """
                SELECT * FROM source_documents
                WHERE document_kind = ? AND owner_type = ? AND owner_id = ?
                  AND file_sha256 = ?
                """,
                (
                    document.document_kind,
                    document.owner_type,
                    document.owner_id,
                    document.file_sha256,
                ),
            ).fetchone()
            if existing_row is not None:
                existing = self._document_from_row(existing_row)
                lifecycle_row = connection.execute(
                    """
                    SELECT status FROM source_document_lifecycle_states
                    WHERE document_id = ?
                    """,
                    (existing.document_id,),
                ).fetchone()
                if lifecycle_row is not None and str(lifecycle_row["status"]) != "active":
                    raise RuntimeError(
                        "the same document is removed; restore it before importing again"
                    )
                segment_rows = connection.execute(
                    """
                    SELECT * FROM source_document_segments
                    WHERE document_id = ? ORDER BY ordinal
                    """,
                    (existing.document_id,),
                ).fetchall()
                existing_segments = [self._segment_from_row(row) for row in segment_rows]
                if existing.text_sha256 != document.text_sha256:
                    raise RuntimeError("相同文件指纹对应的提取文字不一致，已拒绝复用")
                return existing, existing_segments, False
            connection.execute(
                """
                INSERT INTO source_documents(
                    document_id, document_kind, owner_type, owner_id,
                    display_name, file_suffix, source_path, file_sha256,
                    text_sha256, byte_size, extracted_characters, segment_count,
                    extraction_method, extractor_version, extraction_status,
                    warnings_json, codex_access_granted, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    document.document_id,
                    document.document_kind,
                    document.owner_type,
                    document.owner_id,
                    document.display_name,
                    document.file_suffix,
                    document.source_path,
                    document.file_sha256,
                    document.text_sha256,
                    document.byte_size,
                    document.extracted_characters,
                    document.segment_count,
                    document.extraction_method,
                    document.extractor_version,
                    document.extraction_status,
                    json.dumps(document.warnings, ensure_ascii=False),
                    int(document.codex_access_granted),
                    document.created_at,
                    document.updated_at,
                ),
            )
            connection.executemany(
                """
                INSERT INTO source_document_segments(
                    segment_id, document_id, ordinal, locator_json, heading,
                    text, text_sha256, character_count, token_estimate, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        segment.segment_id,
                        segment.document_id,
                        segment.ordinal,
                        json.dumps(segment.locator, ensure_ascii=False, sort_keys=True),
                        segment.heading,
                        segment.text,
                        segment.text_sha256,
                        segment.character_count,
                        segment.token_estimate,
                        segment.created_at,
                    )
                    for segment in segments
                ],
            )
            connection.execute(
                """
                INSERT INTO source_document_lifecycle_states(
                    document_id, status, version, content_fingerprint,
                    file_sha256, display_name, source_path_hash,
                    created_at, updated_at
                ) VALUES (?, 'active', 1, ?, ?, ?, ?, ?, ?)
                """,
                (
                    document.document_id,
                    document.content_fingerprint,
                    document.file_sha256,
                    document.display_name,
                    sha256(document.source_path.encode("utf-8")).hexdigest(),
                    document.created_at,
                    document.updated_at,
                ),
            )
        return document, segments, True

    def get_document(
        self,
        document_id: str,
        *,
        include_inactive: bool = False,
    ) -> SourceDocument | None:
        lifecycle_filter = (
            ""
            if include_inactive
            else """
            AND EXISTS (
                SELECT 1 FROM source_document_lifecycle_states AS lifecycle
                WHERE lifecycle.document_id = source_documents.document_id
                  AND lifecycle.status = 'active'
            )
            """
        )
        with self._connection() as connection:
            row = connection.execute(
                f"""
                SELECT * FROM source_documents
                WHERE document_id = ? {lifecycle_filter}
                """,
                (document_id.strip(),),
            ).fetchone()
        return self._document_from_row(row) if row is not None else None

    def list_documents(
        self,
        *,
        document_kind: str = "",
        owner_type: str = "",
        owner_id: str = "",
        codex_access_only: bool = False,
        include_inactive: bool = False,
        limit: int = 100,
    ) -> list[SourceDocument]:
        clauses: list[str] = []
        parameters: list[Any] = []
        if document_kind.strip():
            clauses.append("document_kind = ?")
            parameters.append(document_kind.strip())
        if owner_type.strip():
            clauses.append("owner_type = ?")
            parameters.append(owner_type.strip())
        if owner_id.strip():
            clauses.append("owner_id = ?")
            parameters.append(owner_id.strip())
        if codex_access_only:
            clauses.append("codex_access_granted = 1")
        if not include_inactive:
            clauses.append(
                """
                EXISTS (
                    SELECT 1 FROM source_document_lifecycle_states AS lifecycle
                    WHERE lifecycle.document_id = source_documents.document_id
                      AND lifecycle.status = 'active'
                )
                """
            )
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        bounded_limit = max(1, min(int(limit), 500))
        with self._connection() as connection:
            rows = connection.execute(
                f"""
                SELECT * FROM source_documents {where}
                ORDER BY updated_at DESC, document_id LIMIT ?
                """,
                (*parameters, bounded_limit),
            ).fetchall()
        return [self._document_from_row(row) for row in rows]

    def list_segments(self, document_id: str) -> list[SourceDocumentSegment]:
        with self._connection() as connection:
            rows = connection.execute(
                """
                SELECT segment.* FROM source_document_segments AS segment
                JOIN source_document_lifecycle_states AS lifecycle
                  ON lifecycle.document_id = segment.document_id
                WHERE segment.document_id = ? AND lifecycle.status = 'active'
                ORDER BY segment.ordinal, segment.segment_id
                """,
                (document_id.strip(),),
            ).fetchall()
        return [self._segment_from_row(row) for row in rows]

    def get_segments(
        self,
        document_id: str,
        segment_ids: list[str],
    ) -> list[SourceDocumentSegment]:
        normalized_ids = list(
            dict.fromkeys(value.strip() for value in segment_ids if value.strip())
        )
        if not normalized_ids or len(normalized_ids) > 100:
            raise ValueError("资料片段读取数量必须在1到100之间")
        placeholders = ",".join("?" for _ in normalized_ids)
        with self._connection() as connection:
            rows = connection.execute(
                f"""
                SELECT segment.* FROM source_document_segments AS segment
                JOIN source_document_lifecycle_states AS lifecycle
                  ON lifecycle.document_id = segment.document_id
                WHERE segment.document_id = ? AND lifecycle.status = 'active'
                  AND segment.segment_id IN ({placeholders})
                ORDER BY segment.ordinal, segment.segment_id
                """,
                (document_id.strip(), *normalized_ids),
            ).fetchall()
        result = [self._segment_from_row(row) for row in rows]
        if {item.segment_id for item in result} != set(normalized_ids):
            raise ValueError("资料片段不存在或不属于当前文档")
        return result

    def set_codex_access(
        self,
        document_id: str,
        granted: bool,
        *,
        actor: str = "user",
    ) -> SourceDocument:
        if actor.strip().casefold() != "user":
            raise ValueError("只有用户可以授权或撤销Codex读取资料文档")
        now = utc_now_iso()
        with self._connection() as connection:
            updated = connection.execute(
                """
                UPDATE source_documents
                SET codex_access_granted = ?, updated_at = ?
                WHERE document_id = ?
                  AND EXISTS (
                      SELECT 1 FROM source_document_lifecycle_states AS lifecycle
                      WHERE lifecycle.document_id = source_documents.document_id
                        AND lifecycle.status = 'active'
                  )
                """,
                (int(bool(granted)), now, document_id.strip()),
            )
            if updated.rowcount != 1:
                raise ValueError("资料文档不存在")
            row = connection.execute(
                "SELECT * FROM source_documents WHERE document_id = ?",
                (document_id.strip(),),
            ).fetchone()
        assert row is not None
        return self._document_from_row(row)

    def claim_analysis_run(
        self,
        run: DocumentAnalysisRun,
    ) -> tuple[DocumentAnalysisRun, bool]:
        processing = replace(run, status="processing", result={})
        processing.validate()
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            authorized = connection.execute(
                """
                SELECT 1 FROM source_documents AS document
                JOIN source_document_lifecycle_states AS lifecycle
                  ON lifecycle.document_id = document.document_id
                WHERE document.document_id = ?
                  AND document.codex_access_granted = 1
                  AND lifecycle.status = 'active'
                """,
                (processing.document_id,),
            ).fetchone()
            if authorized is None:
                raise PermissionError(
                    "source document is removed or is not authorized for analysis"
                )
            existing = connection.execute(
                """
                SELECT * FROM document_analysis_runs
                WHERE document_id = ? AND analysis_kind = ? AND provider = ?
                  AND model = ? AND input_fingerprint = ? AND output_fingerprint = ?
                """,
                (
                    processing.document_id,
                    processing.analysis_kind,
                    processing.provider,
                    processing.model,
                    processing.input_fingerprint,
                    processing.output_fingerprint,
                ),
            ).fetchone()
            if existing is not None:
                return self._analysis_run_from_row(existing), False
            known_segments = {
                str(row["segment_id"])
                for row in connection.execute(
                    "SELECT segment_id FROM source_document_segments WHERE document_id = ?",
                    (processing.document_id,),
                ).fetchall()
            }
            if not set(processing.used_segment_ids).issubset(known_segments):
                raise ValueError("文档分析引用了不存在或跨文档的资料片段")
            connection.execute(
                """
                INSERT INTO document_analysis_runs(
                    analysis_run_id, document_id, analysis_kind, provider, model,
                    input_fingerprint, output_fingerprint, used_segment_ids_json,
                    result_json, status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    processing.analysis_run_id,
                    processing.document_id,
                    processing.analysis_kind,
                    processing.provider,
                    processing.model,
                    processing.input_fingerprint,
                    processing.output_fingerprint,
                    json.dumps(processing.used_segment_ids, ensure_ascii=False),
                    "{}",
                    processing.status,
                    processing.created_at,
                    processing.updated_at,
                ),
            )
        return processing, True

    def complete_analysis_run(
        self,
        analysis_run_id: str,
        result: dict[str, Any],
    ) -> DocumentAnalysisRun:
        if not isinstance(result, dict):
            raise ValueError("文档分析结果必须是JSON对象")
        now = utc_now_iso()
        with self._connection() as connection:
            updated = connection.execute(
                """
                UPDATE document_analysis_runs
                SET result_json = ?, status = 'completed', updated_at = ?
                WHERE analysis_run_id = ? AND status = 'processing'
                  AND EXISTS (
                      SELECT 1 FROM source_documents AS document
                      JOIN source_document_lifecycle_states AS lifecycle
                        ON lifecycle.document_id = document.document_id
                      WHERE document.document_id = document_analysis_runs.document_id
                        AND document.codex_access_granted = 1
                        AND lifecycle.status = 'active'
                  )
                """,
                (
                    json.dumps(result, ensure_ascii=False, sort_keys=True),
                    now,
                    analysis_run_id.strip(),
                ),
            )
            if updated.rowcount != 1:
                existing = connection.execute(
                    "SELECT * FROM document_analysis_runs WHERE analysis_run_id = ?",
                    (analysis_run_id.strip(),),
                ).fetchone()
                if existing is None:
                    raise ValueError("文档分析记录不存在")
                parsed = self._analysis_run_from_row(existing)
                authorized = connection.execute(
                    """
                    SELECT 1 FROM source_documents AS document
                    JOIN source_document_lifecycle_states AS lifecycle
                      ON lifecycle.document_id = document.document_id
                    WHERE document.document_id = ?
                      AND document.codex_access_granted = 1
                      AND lifecycle.status = 'active'
                    """,
                    (parsed.document_id,),
                ).fetchone()
                if authorized is None:
                    raise PermissionError(
                        "source document access was revoked before analysis completed"
                    )
                if parsed.status != "completed":
                    raise RuntimeError("文档分析状态已变化，无法完成")
                return parsed
            row = connection.execute(
                "SELECT * FROM document_analysis_runs WHERE analysis_run_id = ?",
                (analysis_run_id.strip(),),
            ).fetchone()
        assert row is not None
        return self._analysis_run_from_row(row)

    def fail_analysis_run(
        self,
        analysis_run_id: str,
        error_summary: str,
    ) -> DocumentAnalysisRun:
        summary = error_summary.strip()[:1000]
        now = utc_now_iso()
        with self._connection() as connection:
            connection.execute(
                """
                UPDATE document_analysis_runs
                SET result_json = ?, status = 'failed', updated_at = ?
                WHERE analysis_run_id = ? AND status = 'processing'
                """,
                (
                    json.dumps({"error": summary}, ensure_ascii=False),
                    now,
                    analysis_run_id.strip(),
                ),
            )
            row = connection.execute(
                "SELECT * FROM document_analysis_runs WHERE analysis_run_id = ?",
                (analysis_run_id.strip(),),
            ).fetchone()
        if row is None:
            raise ValueError("文档分析记录不存在")
        return self._analysis_run_from_row(row)

    def get_analysis_run(
        self,
        analysis_run_id: str,
        *,
        include_inactive: bool = False,
    ) -> DocumentAnalysisRun | None:
        lifecycle_filter = (
            ""
            if include_inactive
            else """
            AND EXISTS (
                SELECT 1 FROM source_document_lifecycle_states AS lifecycle
                WHERE lifecycle.document_id = document_analysis_runs.document_id
                  AND lifecycle.status = 'active'
            )
            """
        )
        with self._connection() as connection:
            row = connection.execute(
                f"""
                SELECT * FROM document_analysis_runs
                WHERE analysis_run_id = ? {lifecycle_filter}
                """,
                (analysis_run_id.strip(),),
            ).fetchone()
        return self._analysis_run_from_row(row) if row is not None else None

    def list_completed_analysis_runs_by_input(
        self,
        *,
        document_id: str,
        analysis_kind: str,
        provider: str,
        model: str,
        input_fingerprint: str,
        limit: int = 20,
    ) -> list[DocumentAnalysisRun]:
        """Return newest completed runs for one exact model input.

        Output-level proposal idempotency may legitimately create a different
        run from the orchestrator's input cache.  Returning a bounded list lets
        the caller select its own cache envelope without weakening the existing
        uniqueness rule that also includes ``output_fingerprint``.
        """

        normalized_document_id = document_id.strip()
        normalized_analysis_kind = analysis_kind.strip()
        normalized_provider = provider.strip().casefold()
        normalized_model = model.strip()
        normalized_fingerprint = input_fingerprint.strip().casefold()
        if not all(
            (
                normalized_document_id,
                normalized_analysis_kind,
                normalized_provider,
                normalized_model,
            )
        ):
            raise ValueError("文档分析缓存查询条件不能为空")
        if len(normalized_fingerprint) != 64 or any(
            character not in "0123456789abcdef"
            for character in normalized_fingerprint
        ):
            raise ValueError("文档分析缓存输入指纹必须是64位SHA-256")
        bounded_limit = max(1, min(int(limit), 100))
        with self._connection() as connection:
            rows = connection.execute(
                """
                SELECT * FROM document_analysis_runs
                WHERE document_id = ? AND analysis_kind = ? AND provider = ?
                  AND model = ? AND input_fingerprint = ?
                  AND status = 'completed'
                  AND EXISTS (
                      SELECT 1 FROM source_document_lifecycle_states AS lifecycle
                      WHERE lifecycle.document_id = document_analysis_runs.document_id
                        AND lifecycle.status = 'active'
                  )
                ORDER BY updated_at DESC, analysis_run_id DESC
                LIMIT ?
                """,
                (
                    normalized_document_id,
                    normalized_analysis_kind,
                    normalized_provider,
                    normalized_model,
                    normalized_fingerprint,
                    bounded_limit,
                ),
            ).fetchall()
        return [self._analysis_run_from_row(row) for row in rows]
