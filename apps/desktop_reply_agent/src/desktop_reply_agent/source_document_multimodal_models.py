from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from hashlib import sha256
import json
import math
import re
from typing import Any


MULTIMODAL_INGESTION_CONTRACT_VERSION = "1.0"
MULTIMODAL_SCHEMA_DRAFT_VERSION = 16
LOW_CONFIDENCE_THRESHOLD = 0.85
FACT_STATUS_DRAFT_ONLY = "draft_only"


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def semantic_fingerprint(payload: object) -> str:
    encoded = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return sha256(encoded).hexdigest()


def _clean_text(value: str, label: str, maximum: int, *, required: bool = False) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{label} must be a string")
    normalized = value.strip()
    if required and not normalized:
        raise ValueError(f"{label} is required")
    if len(normalized) > maximum or "\x00" in normalized:
        raise ValueError(f"{label} is too long or contains a null byte")
    return normalized


def _identifier(value: str, label: str) -> str:
    normalized = _clean_text(value, label, 160, required=True)
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]*", normalized):
        raise ValueError(f"{label} contains unsupported characters")
    return normalized


def _sha256(value: str, label: str) -> str:
    normalized = _clean_text(value, label, 64, required=True).casefold()
    if not re.fullmatch(r"[0-9a-f]{64}", normalized):
        raise ValueError(f"{label} must be a SHA-256 hex digest")
    return normalized


def _timestamp(value: str, label: str, *, optional: bool = False) -> str:
    normalized = _clean_text(value, label, 64, required=not optional)
    if optional and not normalized:
        return ""
    try:
        parsed = datetime.fromisoformat(normalized.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"{label} must be an ISO-8601 timestamp") from exc
    if parsed.tzinfo is None:
        raise ValueError(f"{label} must include a timezone")
    return normalized


def _safe_json_object(value: dict[str, Any], label: str, maximum_bytes: int) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be an object")
    try:
        encoded = json.dumps(value, ensure_ascii=False, sort_keys=True).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label} must be JSON serializable") from exc
    if len(encoded) > maximum_bytes:
        raise ValueError(f"{label} is too large")
    return dict(value)


@dataclass(frozen=True, slots=True)
class BoundingBox:
    x: float
    y: float
    width: float
    height: float
    image_width: int
    image_height: int

    def validate(self) -> None:
        values = (self.x, self.y, self.width, self.height)
        if any(not isinstance(value, (int, float)) or not math.isfinite(float(value)) for value in values):
            raise ValueError("bounding box coordinates must be finite numbers")
        if self.x < 0 or self.y < 0 or self.width <= 0 or self.height <= 0:
            raise ValueError("bounding box must have a positive area inside the image")
        if type(self.image_width) is not int or type(self.image_height) is not int:
            raise ValueError("image dimensions must be integers")
        if self.image_width < 1 or self.image_height < 1:
            raise ValueError("image dimensions must be positive")
        tolerance = 0.01
        if self.x + self.width > self.image_width + tolerance:
            raise ValueError("bounding box exceeds image width")
        if self.y + self.height > self.image_height + tolerance:
            raise ValueError("bounding box exceeds image height")

    def to_dict(self) -> dict[str, float | int]:
        self.validate()
        # JSON distinguishes ``0`` from ``0.0`` when semantic fingerprints are
        # computed.  Canonicalize numeric types so a persisted/read-back box has
        # exactly the same fingerprint even when a provider supplied integers.
        return {
            "x": float(self.x),
            "y": float(self.y),
            "width": float(self.width),
            "height": float(self.height),
            "image_width": int(self.image_width),
            "image_height": int(self.image_height),
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "BoundingBox":
        item = cls(
            x=float(payload.get("x", 0)),
            y=float(payload.get("y", 0)),
            width=float(payload.get("width", 0)),
            height=float(payload.get("height", 0)),
            image_width=int(payload.get("image_width", 0)),
            image_height=int(payload.get("image_height", 0)),
        )
        item.validate()
        return item


@dataclass(frozen=True, slots=True)
class DocumentStructureSegment:
    segment_id: str
    run_id: str
    document_id: str
    ordinal: int
    text: str
    locator: dict[str, Any]
    source_kind: str
    text_sha256: str
    fact_status: str = FACT_STATUS_DRAFT_ONLY
    created_at: str = field(default_factory=utc_now_iso)

    def validate(self) -> None:
        _identifier(self.segment_id, "segment_id")
        _identifier(self.run_id, "run_id")
        _identifier(self.document_id, "document_id")
        if type(self.ordinal) is not int or not 1 <= self.ordinal <= 10_000:
            raise ValueError("segment ordinal must be between 1 and 10000")
        text = _clean_text(self.text, "segment text", 8_000, required=True)
        if text != self.text:
            raise ValueError("segment text must already be normalized")
        locator = _safe_json_object(self.locator, "segment locator", 16_000)
        if not str(locator.get("kind", "")).strip():
            raise ValueError("segment locator requires a kind")
        _clean_text(self.source_kind, "source_kind", 64, required=True)
        if _sha256(self.text_sha256, "text_sha256") != sha256(text.encode("utf-8")).hexdigest():
            raise ValueError("segment text fingerprint does not match")
        if self.fact_status != FACT_STATUS_DRAFT_ONLY:
            raise ValueError("parsed text remains draft-only candidate material")
        _timestamp(self.created_at, "created_at")

    def fingerprint(self) -> str:
        self.validate()
        return semantic_fingerprint(
            {
                "segment_id": self.segment_id,
                "run_id": self.run_id,
                "document_id": self.document_id,
                "ordinal": self.ordinal,
                "text_sha256": self.text_sha256,
                "locator": self.locator,
                "source_kind": self.source_kind,
                "fact_status": self.fact_status,
            }
        )

    def to_dict(self) -> dict[str, Any]:
        self.validate()
        return asdict(self)

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "DocumentStructureSegment":
        item = cls(
            segment_id=str(payload.get("segment_id", "")),
            run_id=str(payload.get("run_id", "")),
            document_id=str(payload.get("document_id", "")),
            ordinal=int(payload.get("ordinal", 0)),
            text=str(payload.get("text", "")),
            locator=dict(payload.get("locator", {})),
            source_kind=str(payload.get("source_kind", "")),
            text_sha256=str(payload.get("text_sha256", "")),
            fact_status=str(payload.get("fact_status", FACT_STATUS_DRAFT_ONLY)),
            created_at=str(payload.get("created_at", utc_now_iso())),
        )
        item.validate()
        return item


OCR_REVIEW_STATES = frozenset({"pending", "accepted", "rejected"})


@dataclass(frozen=True, slots=True)
class OcrSpan:
    span_id: str
    run_id: str
    document_id: str
    text: str
    page_index: int
    image_index: int
    bounding_box: BoundingBox
    engine: str
    engine_version: str
    confidence: float
    rotation_degrees: int
    review_state: str = "pending"
    reviewed_by: str = ""
    fact_status: str = FACT_STATUS_DRAFT_ONLY
    low_confidence_threshold: float = LOW_CONFIDENCE_THRESHOLD
    created_at: str = field(default_factory=utc_now_iso)

    def validate(self) -> None:
        _identifier(self.span_id, "span_id")
        _identifier(self.run_id, "run_id")
        _identifier(self.document_id, "document_id")
        _clean_text(self.text, "OCR text", 8_000, required=True)
        if type(self.page_index) is not int or self.page_index < 0:
            raise ValueError("page_index must be a non-negative integer")
        if type(self.image_index) is not int or self.image_index < 1:
            raise ValueError("image_index must be a positive integer")
        self.bounding_box.validate()
        _clean_text(self.engine, "OCR engine", 120, required=True)
        _clean_text(self.engine_version, "OCR engine version", 120, required=True)
        if not isinstance(self.confidence, (int, float)) or not math.isfinite(float(self.confidence)):
            raise ValueError("OCR confidence must be finite")
        if not 0 <= float(self.confidence) <= 1:
            raise ValueError("OCR confidence must be between 0 and 1")
        if self.rotation_degrees not in {0, 90, 180, 270}:
            raise ValueError("rotation_degrees must be 0, 90, 180 or 270")
        if self.review_state not in OCR_REVIEW_STATES:
            raise ValueError("OCR review_state is invalid")
        reviewed_by = _clean_text(self.reviewed_by, "reviewed_by", 160)
        if self.review_state == "accepted" and not reviewed_by:
            raise ValueError("accepted OCR text requires an explicit human reviewer")
        if float(self.confidence) < float(self.low_confidence_threshold) and self.review_state != "pending":
            raise ValueError("low-confidence OCR text must remain pending")
        if not 0 < float(self.low_confidence_threshold) <= 1:
            raise ValueError("low_confidence_threshold must be between 0 and 1")
        if self.fact_status != FACT_STATUS_DRAFT_ONLY:
            raise ValueError("OCR recognition cannot directly become a candidate fact")
        _timestamp(self.created_at, "created_at")

    @property
    def low_confidence(self) -> bool:
        return float(self.confidence) < float(self.low_confidence_threshold)

    def fingerprint(self) -> str:
        self.validate()
        return semantic_fingerprint(
            {
                "span_id": self.span_id,
                "run_id": self.run_id,
                "document_id": self.document_id,
                "text": self.text,
                "page_index": self.page_index,
                "image_index": self.image_index,
                "bounding_box": self.bounding_box.to_dict(),
                "engine": self.engine,
                "engine_version": self.engine_version,
                "confidence": float(self.confidence),
                "rotation_degrees": self.rotation_degrees,
                "review_state": self.review_state,
                "reviewed_by": self.reviewed_by,
                "fact_status": self.fact_status,
                "low_confidence_threshold": float(self.low_confidence_threshold),
            }
        )

    def to_dict(self) -> dict[str, Any]:
        self.validate()
        payload = asdict(self)
        payload["low_confidence"] = self.low_confidence
        return payload

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "OcrSpan":
        item = cls(
            span_id=str(payload.get("span_id", "")),
            run_id=str(payload.get("run_id", "")),
            document_id=str(payload.get("document_id", "")),
            text=str(payload.get("text", "")),
            page_index=int(payload.get("page_index", 0)),
            image_index=int(payload.get("image_index", 0)),
            bounding_box=BoundingBox.from_dict(dict(payload.get("bounding_box", {}))),
            engine=str(payload.get("engine", "")),
            engine_version=str(payload.get("engine_version", "")),
            confidence=float(payload.get("confidence", 0)),
            rotation_degrees=int(payload.get("rotation_degrees", 0)),
            review_state=str(payload.get("review_state", "pending")),
            reviewed_by=str(payload.get("reviewed_by", "")),
            fact_status=str(payload.get("fact_status", FACT_STATUS_DRAFT_ONLY)),
            low_confidence_threshold=float(
                payload.get("low_confidence_threshold", LOW_CONFIDENCE_THRESHOLD)
            ),
            created_at=str(payload.get("created_at", utc_now_iso())),
        )
        item.validate()
        return item


@dataclass(frozen=True, slots=True)
class VisualInferenceDraft:
    draft_id: str
    run_id: str
    document_id: str
    summary: str
    page_index: int
    image_index: int
    bounding_box: BoundingBox | None
    analyzer: str
    analyzer_version: str
    confidence: float
    external_analyzer: bool
    authorization_id: str = ""
    review_state: str = "pending"
    claim_type: str = "model_inference_draft"
    fact_status: str = FACT_STATUS_DRAFT_ONLY
    created_at: str = field(default_factory=utc_now_iso)

    def validate(self) -> None:
        _identifier(self.draft_id, "draft_id")
        _identifier(self.run_id, "run_id")
        _identifier(self.document_id, "document_id")
        _clean_text(self.summary, "visual inference summary", 8_000, required=True)
        if type(self.page_index) is not int or self.page_index < 0:
            raise ValueError("page_index must be a non-negative integer")
        if type(self.image_index) is not int or self.image_index < 1:
            raise ValueError("image_index must be a positive integer")
        if self.bounding_box is not None:
            self.bounding_box.validate()
        _clean_text(self.analyzer, "visual analyzer", 120, required=True)
        _clean_text(self.analyzer_version, "visual analyzer version", 120, required=True)
        if not isinstance(self.confidence, (int, float)) or not 0 <= float(self.confidence) <= 1:
            raise ValueError("visual confidence must be between 0 and 1")
        if self.external_analyzer:
            _identifier(self.authorization_id, "authorization_id")
        elif self.authorization_id:
            raise ValueError("local visual analysis must not claim external authorization")
        if self.review_state != "pending":
            raise ValueError("visual inference must always remain pending")
        if self.claim_type != "model_inference_draft":
            raise ValueError("visual output must be a model inference draft")
        if self.fact_status != FACT_STATUS_DRAFT_ONLY:
            raise ValueError("visual inference cannot directly become a candidate fact")
        _timestamp(self.created_at, "created_at")

    def fingerprint(self) -> str:
        self.validate()
        return semantic_fingerprint(
            {
                "draft_id": self.draft_id,
                "run_id": self.run_id,
                "document_id": self.document_id,
                "summary": self.summary,
                "page_index": self.page_index,
                "image_index": self.image_index,
                "bounding_box": self.bounding_box.to_dict() if self.bounding_box else None,
                "analyzer": self.analyzer,
                "analyzer_version": self.analyzer_version,
                "confidence": float(self.confidence),
                "external_analyzer": self.external_analyzer,
                "authorization_id": self.authorization_id,
                "review_state": self.review_state,
                "claim_type": self.claim_type,
                "fact_status": self.fact_status,
            }
        )

    def to_dict(self) -> dict[str, Any]:
        self.validate()
        payload = asdict(self)
        payload["bounding_box"] = (
            self.bounding_box.to_dict() if self.bounding_box is not None else None
        )
        return payload

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "VisualInferenceDraft":
        box_payload = payload.get("bounding_box")
        item = cls(
            draft_id=str(payload.get("draft_id", "")),
            run_id=str(payload.get("run_id", "")),
            document_id=str(payload.get("document_id", "")),
            summary=str(payload.get("summary", "")),
            page_index=int(payload.get("page_index", 0)),
            image_index=int(payload.get("image_index", 0)),
            bounding_box=(
                BoundingBox.from_dict(dict(box_payload))
                if isinstance(box_payload, dict)
                else None
            ),
            analyzer=str(payload.get("analyzer", "")),
            analyzer_version=str(payload.get("analyzer_version", "")),
            confidence=float(payload.get("confidence", 0)),
            external_analyzer=bool(payload.get("external_analyzer", False)),
            authorization_id=str(payload.get("authorization_id", "")),
            review_state=str(payload.get("review_state", "pending")),
            claim_type=str(payload.get("claim_type", "model_inference_draft")),
            fact_status=str(payload.get("fact_status", FACT_STATUS_DRAFT_ONLY)),
            created_at=str(payload.get("created_at", utc_now_iso())),
        )
        item.validate()
        return item


@dataclass(frozen=True, slots=True)
class ExternalImageAnalysisAuthorization:
    authorization_id: str
    document_id: str
    analyzer: str
    purpose: str
    granted_by: str
    status: str = "granted"
    expires_at: str = ""
    created_at: str = field(default_factory=utc_now_iso)

    def validate(self) -> None:
        _identifier(self.authorization_id, "authorization_id")
        _identifier(self.document_id, "document_id")
        _clean_text(self.analyzer, "analyzer", 120, required=True)
        _clean_text(self.purpose, "authorization purpose", 500, required=True)
        _clean_text(self.granted_by, "granted_by", 160, required=True)
        if self.status not in {"granted", "revoked"}:
            raise ValueError("authorization status is invalid")
        _timestamp(self.expires_at, "expires_at", optional=True)
        _timestamp(self.created_at, "created_at")

    def is_active_at(self, now: datetime) -> bool:
        self.validate()
        if self.status != "granted":
            return False
        if not self.expires_at:
            return True
        expires = datetime.fromisoformat(self.expires_at.replace("Z", "+00:00"))
        return expires > now

    def fingerprint(self) -> str:
        self.validate()
        return semantic_fingerprint(
            {
                "authorization_id": self.authorization_id,
                "document_id": self.document_id,
                "analyzer": self.analyzer,
                "purpose": self.purpose,
                "granted_by": self.granted_by,
                "status": self.status,
                "expires_at": self.expires_at,
            }
        )

    def to_dict(self) -> dict[str, Any]:
        self.validate()
        return asdict(self)

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "ExternalImageAnalysisAuthorization":
        item = cls(
            authorization_id=str(payload.get("authorization_id", "")),
            document_id=str(payload.get("document_id", "")),
            analyzer=str(payload.get("analyzer", "")),
            purpose=str(payload.get("purpose", "")),
            granted_by=str(payload.get("granted_by", "")),
            status=str(payload.get("status", "granted")),
            expires_at=str(payload.get("expires_at", "")),
            created_at=str(payload.get("created_at", utc_now_iso())),
        )
        item.validate()
        return item


INGESTION_STATUSES = frozenset({"completed", "partial", "ocr_required"})


@dataclass(frozen=True, slots=True)
class MultimodalIngestionRun:
    run_id: str
    document_id: str
    input_fingerprint: str
    artifact_fingerprint: str
    file_sha256: str
    detected_mime: str
    file_suffix: str
    byte_size: int
    extractor_version: str
    status: str
    options: dict[str, Any]
    warnings: list[str]
    structure_segment_count: int
    ocr_span_count: int
    visual_draft_count: int
    created_at: str = field(default_factory=utc_now_iso)

    def validate(self) -> None:
        _identifier(self.run_id, "run_id")
        _identifier(self.document_id, "document_id")
        _sha256(self.input_fingerprint, "input_fingerprint")
        _sha256(self.artifact_fingerprint, "artifact_fingerprint")
        _sha256(self.file_sha256, "file_sha256")
        _clean_text(self.detected_mime, "detected_mime", 160, required=True)
        suffix = _clean_text(self.file_suffix, "file_suffix", 16, required=True)
        if not suffix.startswith(".") or suffix != suffix.casefold():
            raise ValueError("file_suffix must be lowercase and start with a dot")
        if type(self.byte_size) is not int or not 1 <= self.byte_size <= 40 * 1024 * 1024:
            raise ValueError("byte_size is outside the ingestion limit")
        _clean_text(self.extractor_version, "extractor_version", 120, required=True)
        if self.status not in INGESTION_STATUSES:
            raise ValueError("ingestion status is invalid")
        _safe_json_object(self.options, "ingestion options", 16_000)
        if len(self.warnings) > 100:
            raise ValueError("too many ingestion warnings")
        for warning in self.warnings:
            _clean_text(str(warning), "ingestion warning", 1_000, required=True)
        for count in (
            self.structure_segment_count,
            self.ocr_span_count,
            self.visual_draft_count,
        ):
            if type(count) is not int or not 0 <= count <= 100_000:
                raise ValueError("artifact count is invalid")
        _timestamp(self.created_at, "created_at")

    def fingerprint(self) -> str:
        self.validate()
        return semantic_fingerprint(
            {
                "run_id": self.run_id,
                "document_id": self.document_id,
                "input_fingerprint": self.input_fingerprint,
                "artifact_fingerprint": self.artifact_fingerprint,
                "file_sha256": self.file_sha256,
                "detected_mime": self.detected_mime,
                "file_suffix": self.file_suffix,
                "byte_size": self.byte_size,
                "extractor_version": self.extractor_version,
                "status": self.status,
                "options": self.options,
                "warnings": self.warnings,
                "structure_segment_count": self.structure_segment_count,
                "ocr_span_count": self.ocr_span_count,
                "visual_draft_count": self.visual_draft_count,
            }
        )

    def to_dict(self) -> dict[str, Any]:
        self.validate()
        return asdict(self)

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "MultimodalIngestionRun":
        item = cls(
            run_id=str(payload.get("run_id", "")),
            document_id=str(payload.get("document_id", "")),
            input_fingerprint=str(payload.get("input_fingerprint", "")),
            artifact_fingerprint=str(payload.get("artifact_fingerprint", "")),
            file_sha256=str(payload.get("file_sha256", "")),
            detected_mime=str(payload.get("detected_mime", "")),
            file_suffix=str(payload.get("file_suffix", "")),
            byte_size=int(payload.get("byte_size", 0)),
            extractor_version=str(payload.get("extractor_version", "")),
            status=str(payload.get("status", "")),
            options=dict(payload.get("options", {})),
            warnings=list(payload.get("warnings", [])),
            structure_segment_count=int(payload.get("structure_segment_count", 0)),
            ocr_span_count=int(payload.get("ocr_span_count", 0)),
            visual_draft_count=int(payload.get("visual_draft_count", 0)),
            created_at=str(payload.get("created_at", utc_now_iso())),
        )
        item.validate()
        return item


@dataclass(frozen=True, slots=True)
class MultimodalIngestionBundle:
    run: MultimodalIngestionRun
    structure_segments: tuple[DocumentStructureSegment, ...] = ()
    ocr_spans: tuple[OcrSpan, ...] = ()
    visual_drafts: tuple[VisualInferenceDraft, ...] = ()

    def validate(self) -> None:
        self.run.validate()
        for item in (*self.structure_segments, *self.ocr_spans, *self.visual_drafts):
            item.validate()
            if item.document_id != self.run.document_id or item.run_id != self.run.run_id:
                raise ValueError("ingestion artifact does not belong to the bundle")
        if self.run.structure_segment_count != len(self.structure_segments):
            raise ValueError("structure segment count does not match")
        if self.run.ocr_span_count != len(self.ocr_spans):
            raise ValueError("OCR span count does not match")
        if self.run.visual_draft_count != len(self.visual_drafts):
            raise ValueError("visual draft count does not match")
        expected = semantic_fingerprint(
            {
                "segments": [item.fingerprint() for item in self.structure_segments],
                "ocr_spans": [item.fingerprint() for item in self.ocr_spans],
                "visual_drafts": [item.fingerprint() for item in self.visual_drafts],
            }
        )
        if expected != self.run.artifact_fingerprint:
            raise ValueError("artifact fingerprint does not match the bundle")

    def fingerprint(self) -> str:
        self.validate()
        return semantic_fingerprint(
            {
                "run": self.run.fingerprint(),
                "artifact_fingerprint": self.run.artifact_fingerprint,
            }
        )

    def to_dict(self) -> dict[str, Any]:
        self.validate()
        return {
            "contract_version": MULTIMODAL_INGESTION_CONTRACT_VERSION,
            "run": self.run.to_dict(),
            "structure_segments": [item.to_dict() for item in self.structure_segments],
            "ocr_spans": [item.to_dict() for item in self.ocr_spans],
            "visual_drafts": [item.to_dict() for item in self.visual_drafts],
        }
