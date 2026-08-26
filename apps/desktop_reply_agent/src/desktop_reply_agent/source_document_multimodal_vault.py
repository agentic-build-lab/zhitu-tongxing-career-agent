from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
import re
from typing import Any, Iterable

from .source_document_models import (
    MAX_SOURCE_DOCUMENT_BYTES,
    MAX_SOURCE_DOCUMENT_CHARACTERS,
    MAX_SOURCE_DOCUMENT_SEGMENT_CHARACTERS,
    MAX_SOURCE_DOCUMENT_SEGMENTS,
    SOURCE_DOCUMENT_KINDS,
    SOURCE_DOCUMENT_OWNER_TYPES,
    SOURCE_DOCUMENT_FILE_SUFFIXES,
    SourceDocument,
    SourceDocumentSegment,
    utc_now_iso,
)
from .source_document_multimodal_ingestion import (
    MultimodalIngestionOptions,
    SourceDocumentMultimodalIngestionService,
)
from .source_document_multimodal_models import MultimodalIngestionBundle
from .source_document_repository import SourceDocumentRepository


MULTIMODAL_VAULT_CONTRACT_VERSION = "source_document_multimodal_vault_v1"
MULTIMODAL_VAULT_MAX_BYTES = MAX_SOURCE_DOCUMENT_BYTES
MULTIMODAL_VAULT_MAX_CHARACTERS = MAX_SOURCE_DOCUMENT_CHARACTERS
MULTIMODAL_VAULT_MAX_SEGMENTS = MAX_SOURCE_DOCUMENT_SEGMENTS
MULTIMODAL_VAULT_MAX_SEGMENT_CHARACTERS = (
    MAX_SOURCE_DOCUMENT_SEGMENT_CHARACTERS
)

_IDENTIFIER_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,159}")
_MAIN_VAULT_SUFFIXES = SOURCE_DOCUMENT_FILE_SUFFIXES
_PRIVATE_LOCATOR_PATTERN = re.compile(
    r"(?i)(?:[a-z]:[\\/]|\\\\[^\\\s]+[\\/]|(?:file|local):/{0,2}|"
    r"/(?:home|users|private|tmp|var|etc)/)"
)


def _identifier(value: str, label: str) -> str:
    normalized = str(value).strip()
    if not _IDENTIFIER_PATTERN.fullmatch(normalized):
        raise ValueError(f"{label} is invalid")
    return normalized


def _validated_owner(
    *,
    document_kind: str,
    owner_type: str,
    owner_id: str,
) -> tuple[str, str, str]:
    normalized_kind = str(document_kind).strip()
    normalized_owner_type = str(owner_type).strip()
    normalized_owner_id = str(owner_id).strip()
    if normalized_kind not in SOURCE_DOCUMENT_KINDS:
        raise ValueError("source document kind is invalid")
    if normalized_owner_type not in SOURCE_DOCUMENT_OWNER_TYPES:
        raise ValueError("source document owner type is invalid")
    if normalized_owner_type == "none":
        if normalized_owner_id:
            raise ValueError("unowned source documents cannot carry an owner id")
    else:
        _identifier(normalized_owner_id, "owner_id")
    return normalized_kind, normalized_owner_type, normalized_owner_id


def _document_identity(
    *,
    document_kind: str,
    owner_type: str,
    owner_id: str,
    file_sha256: str,
) -> str:
    material = json.dumps(
        {
            "document_kind": document_kind,
            "owner_type": owner_type,
            "owner_id": owner_id,
            "file_sha256": file_sha256,
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return "source_document_multimodal_" + sha256(
        material.encode("utf-8")
    ).hexdigest()[:32]


def _split_structured_text(text: str) -> Iterable[tuple[str, int, int]]:
    normalized = str(text).strip()
    start = 0
    while start < len(normalized):
        hard_end = min(start + MULTIMODAL_VAULT_MAX_SEGMENT_CHARACTERS, len(normalized))
        end = hard_end
        if hard_end < len(normalized):
            newline = normalized.rfind("\n", start, hard_end)
            if newline >= start + MULTIMODAL_VAULT_MAX_SEGMENT_CHARACTERS // 2:
                end = newline + 1
        piece = normalized[start:end].strip()
        if piece:
            yield piece, start, end
        start = end


def _project_structure_segments(
    bundle: MultimodalIngestionBundle,
) -> tuple[SourceDocumentSegment, ...]:
    projected: list[SourceDocumentSegment] = []
    for source_segment in bundle.structure_segments:
        parts = list(_split_structured_text(source_segment.text))
        for part_index, (text, start, end) in enumerate(parts, start=1):
            ordinal = len(projected) + 1
            if ordinal > MULTIMODAL_VAULT_MAX_SEGMENTS:
                raise ValueError("structured text exceeds the main vault segment limit")
            locator = dict(source_segment.locator)
            locator.update(
                {
                    "multimodal_run_id": bundle.run.run_id,
                    "multimodal_segment_id": source_segment.segment_id,
                    "multimodal_part": part_index,
                    "multimodal_character_start": start,
                    "multimodal_character_end": end,
                }
            )
            segment_hash = sha256(
                json.dumps(
                    {
                        "document_id": bundle.run.document_id,
                        "ordinal": ordinal,
                        "source_segment_id": source_segment.segment_id,
                        "part": part_index,
                        "text_sha256": sha256(text.encode("utf-8")).hexdigest(),
                    },
                    ensure_ascii=False,
                    sort_keys=True,
                    separators=(",", ":"),
                ).encode("utf-8")
            ).hexdigest()
            projected.append(
                SourceDocumentSegment(
                    segment_id=f"source_document_segment_{segment_hash[:32]}",
                    document_id=bundle.run.document_id,
                    ordinal=ordinal,
                    locator=locator,
                    text=text,
                    created_at=bundle.run.created_at,
                ).with_hashes()
            )
    if sum(item.character_count for item in projected) > MULTIMODAL_VAULT_MAX_CHARACTERS:
        raise ValueError("structured text exceeds the main vault character limit")
    return tuple(projected)


def _safe_warnings(
    bundle: MultimodalIngestionBundle,
    *,
    original_suffix: str,
    projected_suffix: str,
) -> list[str]:
    warnings: list[str] = []
    for raw_warning in bundle.run.warnings:
        warning = str(raw_warning).strip()
        if not warning:
            continue
        if _PRIVATE_LOCATOR_PATTERN.search(warning):
            warning = "A private-locator warning was withheld from the public vault record."
        if warning not in warnings:
            warnings.append(warning[:1000])
        if len(warnings) >= 24:
            break
    if len(bundle.run.warnings) > 24:
        warnings.append("Additional multimodal warnings remain available in the audited draft run.")
    if original_suffix != projected_suffix:
        warnings.append(
            f"Original {original_suffix} content is represented as a structured-text projection."
        )
    if bundle.ocr_spans:
        warnings.append(
            f"{len(bundle.ocr_spans)} OCR span(s) remain pending review and were not copied into main vault text."
        )
    if bundle.visual_drafts:
        warnings.append(
            f"{len(bundle.visual_drafts)} visual inference draft(s) remain pending review and were not copied into main vault text."
        )
    if not bundle.structure_segments:
        warnings.append(
            "No safe structured text was available; the main vault document remains OCR-required."
        )
    return warnings[:30]


@dataclass(frozen=True, slots=True)
class SourceDocumentMultimodalVaultResult:
    document: SourceDocument
    segments: tuple[SourceDocumentSegment, ...]
    bundle: MultimodalIngestionBundle | None
    created: bool
    multimodal_created: bool
    provider_calls: dict[str, int]

    def to_dict(self) -> dict[str, Any]:
        self.document.validate()
        for segment in self.segments:
            segment.validate()
        bundle_reference: dict[str, Any] | None = None
        if self.bundle is not None:
            self.bundle.validate()
            bundle_reference = {
                "run_id": self.bundle.run.run_id,
                "input_fingerprint": self.bundle.run.input_fingerprint,
                "artifact_fingerprint": self.bundle.run.artifact_fingerprint,
                "bundle_fingerprint": self.bundle.fingerprint(),
                "structure_segment_ids": [
                    item.segment_id for item in self.bundle.structure_segments
                ],
                "ocr_span_ids": [item.span_id for item in self.bundle.ocr_spans],
                "visual_draft_ids": [
                    item.draft_id for item in self.bundle.visual_drafts
                ],
            }
        return {
            "contract_version": MULTIMODAL_VAULT_CONTRACT_VERSION,
            "document": self.document.to_dict(include_private_path=False),
            "main_segment_references": [
                {
                    "segment_id": item.segment_id,
                    "ordinal": item.ordinal,
                    "text_sha256": item.text_sha256,
                    "character_count": item.character_count,
                }
                for item in self.segments
            ],
            "bundle_reference": bundle_reference,
            "pending_review": {
                "ocr_span_count": (
                    len(self.bundle.ocr_spans) if self.bundle is not None else 0
                ),
                "visual_draft_count": (
                    len(self.bundle.visual_drafts) if self.bundle is not None else 0
                ),
            },
            "created": self.created,
            "multimodal_created": self.multimodal_created,
            "provider_calls": dict(self.provider_calls),
            "external_write_performed": False,
        }


class SourceDocumentMultimodalVaultService:
    """Project safe structured multimodal text into the main source vault.

    OCR spans and visual inferences remain in the audited multimodal draft
    tables.  This bridge never treats either artifact class as a main-vault
    segment, even when an OCR provider reports high confidence.
    """

    def __init__(
        self,
        source_repository: SourceDocumentRepository,
        multimodal_ingestion: SourceDocumentMultimodalIngestionService,
    ) -> None:
        self.source_repository = source_repository
        self.multimodal_ingestion = multimodal_ingestion
        if self.source_repository.path.resolve() != (
            self.multimodal_ingestion.repository.path.resolve()
        ):
            raise ValueError("main vault and multimodal drafts must share one database")

    def _existing_document(
        self,
        *,
        document_kind: str,
        owner_type: str,
        owner_id: str,
        file_sha256: str,
    ) -> SourceDocument | None:
        with self.source_repository._connection() as connection:
            row = connection.execute(
                """
                SELECT * FROM source_documents
                WHERE document_kind = ? AND owner_type = ? AND owner_id = ?
                  AND file_sha256 = ?
                """,
                (document_kind, owner_type, owner_id, file_sha256),
            ).fetchone()
            if row is None:
                return None
            lifecycle = connection.execute(
                """
                SELECT status FROM source_document_lifecycle_states
                WHERE document_id = ?
                """,
                (str(row["document_id"]),),
            ).fetchone()
            if lifecycle is None or str(lifecycle["status"]) != "active":
                raise RuntimeError(
                    "the same document is removed; restore it before importing again"
                )
            return self.source_repository._document_from_row(row)

    def _bundle_for_document(
        self,
        document_id: str,
    ) -> MultimodalIngestionBundle | None:
        repository = self.multimodal_ingestion.repository
        with repository._connection() as connection:
            row = connection.execute(
                """
                SELECT run_id FROM source_document_multimodal_ingestion_runs
                WHERE document_id = ? ORDER BY created_at, run_id LIMIT 1
                """,
                (document_id,),
            ).fetchone()
        return repository.get_bundle(str(row["run_id"])) if row is not None else None

    def import_document(
        self,
        path: Path,
        *,
        document_kind: str = "generic",
        owner_type: str = "none",
        owner_id: str = "",
        codex_access_granted: bool = False,
        options: MultimodalIngestionOptions | None = None,
        actor: str = "user",
    ) -> SourceDocumentMultimodalVaultResult:
        normalized_kind, normalized_owner_type, normalized_owner_id = _validated_owner(
            document_kind=document_kind,
            owner_type=owner_type,
            owner_id=owner_id,
        )
        normalized_actor = _identifier(actor, "actor")
        if type(codex_access_granted) is not bool:
            raise ValueError("codex_access_granted must be a boolean")
        selected_options = options or MultimodalIngestionOptions()
        selected_options.validate()
        resolved = Path(path).expanduser().resolve()
        if not resolved.is_file():
            raise ValueError("candidate source document does not exist")
        byte_size = resolved.stat().st_size
        if not 1 <= byte_size <= MULTIMODAL_VAULT_MAX_BYTES:
            raise ValueError("main source vault imports must be between 1 byte and 40MB")
        preflight_bytes = resolved.read_bytes()
        if len(preflight_bytes) != byte_size:
            raise RuntimeError("candidate source document changed during preflight")
        file_sha256 = sha256(preflight_bytes).hexdigest()

        # Main-vault deduplication must happen before multimodal ingestion.  It
        # prevents retries from creating a run with no corresponding document.
        existing = self._existing_document(
            document_kind=normalized_kind,
            owner_type=normalized_owner_type,
            owner_id=normalized_owner_id,
            file_sha256=file_sha256,
        )
        if existing is not None:
            return SourceDocumentMultimodalVaultResult(
                document=existing,
                segments=tuple(
                    self.source_repository.list_segments(existing.document_id)
                ),
                bundle=self._bundle_for_document(existing.document_id),
                created=False,
                multimodal_created=False,
                provider_calls={
                    "ocr": 0,
                    "pdf_rasterizer": 0,
                    "visual": 0,
                    "legacy_doc_converter": 0,
                },
            )

        document_id = _document_identity(
            document_kind=normalized_kind,
            owner_type=normalized_owner_type,
            owner_id=normalized_owner_id,
            file_sha256=file_sha256,
        )
        multimodal_result = self.multimodal_ingestion.ingest(
            resolved,
            document_id=document_id,
            options=selected_options,
            actor=normalized_actor,
        )
        bundle = multimodal_result.bundle
        if bundle.run.file_sha256 != file_sha256:
            raise RuntimeError("candidate source document changed before ingestion")
        segments = _project_structure_segments(bundle)
        joined_text = "\n".join(segment.text for segment in segments)
        original_suffix = bundle.run.file_suffix
        projected_suffix = (
            original_suffix if original_suffix in _MAIN_VAULT_SUFFIXES else ".txt"
        )
        warnings = _safe_warnings(
            bundle,
            original_suffix=original_suffix,
            projected_suffix=projected_suffix,
        )
        now = utc_now_iso()
        document = SourceDocument(
            document_id=document_id,
            document_kind=normalized_kind,
            owner_type=normalized_owner_type,
            owner_id=normalized_owner_id,
            display_name=resolved.name,
            file_suffix=projected_suffix,
            source_path=str(resolved),
            file_sha256=bundle.run.file_sha256,
            text_sha256=(
                sha256(joined_text.encode("utf-8")).hexdigest() if segments else ""
            ),
            byte_size=bundle.run.byte_size,
            extracted_characters=sum(item.character_count for item in segments),
            segment_count=len(segments),
            extraction_method=(
                "multimodal_structure_projection"
                if segments
                else "multimodal_pending_review"
            ),
            extractor_version=bundle.run.extractor_version,
            extraction_status="extracted" if segments else "ocr_required",
            warnings=warnings,
            codex_access_granted=codex_access_granted,
            created_at=now,
            updated_at=now,
        )
        document.validate()
        try:
            saved_document, saved_segments, created = self.source_repository.save_import(
                document,
                list(segments),
            )
        except Exception:
            # The multimodal run is an ingestion cache, not a durable orphan.
            # If main-vault persistence fails, remove the staged run and its
            # cascade-owned artifacts unless another concurrent importer has
            # already linked the deterministic document identity.
            try:
                with self.multimodal_ingestion.repository._connection() as connection:
                    connection.execute("BEGIN IMMEDIATE")
                    linked = connection.execute(
                        "SELECT 1 FROM source_documents WHERE document_id = ?",
                        (document_id,),
                    ).fetchone()
                    if linked is None:
                        connection.execute(
                            """
                            DELETE FROM source_document_multimodal_ingestion_runs
                            WHERE run_id = ? AND document_id = ?
                            """,
                            (bundle.run.run_id, document_id),
                        )
            except Exception:
                # Preserve the original persistence failure; the database
                # health report will expose any run that could not be cleaned.
                pass
            raise
        return SourceDocumentMultimodalVaultResult(
            document=saved_document,
            segments=tuple(saved_segments),
            bundle=bundle,
            created=created,
            multimodal_created=multimodal_result.created,
            provider_calls=dict(multimodal_result.provider_calls),
        )


__all__ = [
    "MULTIMODAL_VAULT_CONTRACT_VERSION",
    "SourceDocumentMultimodalVaultResult",
    "SourceDocumentMultimodalVaultService",
]
