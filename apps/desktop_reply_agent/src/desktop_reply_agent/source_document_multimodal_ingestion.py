from __future__ import annotations

from dataclasses import dataclass, field
from hashlib import sha256
from html.parser import HTMLParser
from io import BytesIO, StringIO
import csv
import json
import math
from pathlib import Path, PurePosixPath
import re
from typing import Any, Protocol, Sequence
from xml.etree import ElementTree
from zipfile import BadZipFile, ZipFile

from PIL import Image, ImageOps, UnidentifiedImageError

from .source_document_multimodal_models import (
    BoundingBox,
    DocumentStructureSegment,
    ExternalImageAnalysisAuthorization,
    FACT_STATUS_DRAFT_ONLY,
    LOW_CONFIDENCE_THRESHOLD,
    MULTIMODAL_INGESTION_CONTRACT_VERSION,
    MultimodalIngestionBundle,
    MultimodalIngestionRun,
    OcrSpan,
    VisualInferenceDraft,
    semantic_fingerprint,
    utc_now_iso,
)
from .source_document_multimodal_repository import (
    SourceDocumentMultimodalRepository,
)


MULTIMODAL_EXTRACTOR_VERSION = "source_document_multimodal_extractor_v1"
MAX_INPUT_BYTES = 40 * 1024 * 1024
MAX_ARCHIVE_ENTRIES = 5_000
MAX_ARCHIVE_ENTRY_BYTES = 32 * 1024 * 1024
MAX_ARCHIVE_UNCOMPRESSED_BYTES = 128 * 1024 * 1024
MAX_ARCHIVE_COMPRESSION_RATIO = 200
MAX_IMAGE_FRAMES = 100
MAX_IMAGE_PIXELS_PER_FRAME = 40_000_000
MAX_IMAGE_PIXELS_TOTAL = 120_000_000
MAX_PDF_PAGES = 500
MAX_EMBEDDED_IMAGES = 200
MAX_STRUCTURE_SEGMENTS = 10_000
MAX_STRUCTURE_TEXT_CHARACTERS = 240_000
MAX_SEGMENT_CHARACTERS = 8_000
MAX_SPANS_PER_IMAGE = 2_000
MAX_VISUAL_DRAFTS_PER_IMAGE = 100
MAX_WORKBOOK_SHEETS = 100
MAX_TABLE_ROWS = 20_000
MAX_TABLE_COLUMNS = 1_000


SUPPORTED_SUFFIX_TO_MIME = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".bmp": "image/bmp",
    ".tif": "image/tiff",
    ".tiff": "image/tiff",
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".csv": "text/csv",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".html": "text/html",
    ".htm": "text/html",
    ".rtf": "application/rtf",
    ".odt": "application/vnd.oasis.opendocument.text",
    ".doc": "application/msword",
}


IMAGE_MIMES = frozenset(
    {"image/png", "image/jpeg", "image/webp", "image/bmp", "image/tiff"}
)
OOXML_MIMES = frozenset(
    {
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    }
)


@dataclass(frozen=True, slots=True)
class OcrRecognition:
    text: str
    bounding_box: BoundingBox
    confidence: float

    def validate(self) -> None:
        if not isinstance(self.text, str) or not self.text.strip():
            raise ValueError("OCR recognition text is required")
        if len(self.text.strip()) > MAX_SEGMENT_CHARACTERS or "\x00" in self.text:
            raise ValueError("OCR recognition text is too large or invalid")
        self.bounding_box.validate()
        if (
            not isinstance(self.confidence, (int, float))
            or not math.isfinite(float(self.confidence))
            or not 0 <= float(self.confidence) <= 1
        ):
            raise ValueError("OCR recognition confidence must be between 0 and 1")


@dataclass(frozen=True, slots=True)
class VisualRecognition:
    summary: str
    confidence: float
    bounding_box: BoundingBox | None = None

    def validate(self) -> None:
        if not isinstance(self.summary, str) or not self.summary.strip():
            raise ValueError("visual recognition summary is required")
        if len(self.summary.strip()) > MAX_SEGMENT_CHARACTERS or "\x00" in self.summary:
            raise ValueError("visual recognition summary is too large or invalid")
        if (
            not isinstance(self.confidence, (int, float))
            or not math.isfinite(float(self.confidence))
            or not 0 <= float(self.confidence) <= 1
        ):
            raise ValueError("visual recognition confidence must be between 0 and 1")
        if self.bounding_box is not None:
            self.bounding_box.validate()


@dataclass(frozen=True, slots=True)
class ImageAnalysisContext:
    document_id: str
    detected_mime: str
    source_kind: str
    page_index: int
    image_index: int
    rotation_degrees: int
    width: int
    height: int


@dataclass(frozen=True, slots=True)
class RasterizedPage:
    page_index: int
    image: Image.Image
    rotation_degrees: int = 0


class LocalOcrProvider(Protocol):
    provider_id: str
    version: str
    local_only: bool

    def recognize(
        self,
        image: Image.Image,
        *,
        context: ImageAnalysisContext,
    ) -> Sequence[OcrRecognition]: ...


class LocalPdfRasterizer(Protocol):
    provider_id: str
    version: str
    local_only: bool

    def rasterize(
        self,
        pdf_bytes: bytes,
        *,
        page_indices: Sequence[int],
        max_pixels_per_page: int,
    ) -> Sequence[RasterizedPage]: ...


class VisualAnalyzer(Protocol):
    provider_id: str
    version: str
    external: bool
    local_only: bool

    def analyze(
        self,
        image: Image.Image,
        *,
        context: ImageAnalysisContext,
    ) -> Sequence[VisualRecognition]: ...


class LocalLegacyDocConverter(Protocol):
    provider_id: str
    version: str
    local_only: bool

    def convert_to_docx(self, legacy_doc_bytes: bytes) -> bytes: ...


@dataclass(frozen=True, slots=True)
class VisualAnalysisSelection:
    """One exact image region explicitly selected by the user.

    Coordinates use the corrected source image coordinate space.  Keeping the
    full image dimensions in the selection lets the service reject stale or
    widened requests before any pixels are passed to an analyzer.
    """

    page_index: int
    image_index: int
    bounding_box: BoundingBox

    def validate(self) -> None:
        if type(self.page_index) is not int or self.page_index < 0:
            raise ValueError("visual selection page index must be non-negative")
        if type(self.image_index) is not int or self.image_index < 1:
            raise ValueError("visual selection image index must be positive")
        self.bounding_box.validate()
        for value in (
            self.bounding_box.x,
            self.bounding_box.y,
            self.bounding_box.width,
            self.bounding_box.height,
        ):
            if not float(value).is_integer():
                raise ValueError("visual selection coordinates must be integers")

    def to_dict(self) -> dict[str, Any]:
        self.validate()
        return {
            "page_index": self.page_index,
            "image_index": self.image_index,
            "bounding_box": self.bounding_box.to_dict(),
        }


@dataclass(frozen=True, slots=True)
class MultimodalIngestionOptions:
    enable_ocr: bool = True
    docx_embedded_image_ocr: bool = False
    enable_visual_analysis: bool = False
    external_visual_authorization_id: str = ""
    visual_selections: tuple[VisualAnalysisSelection, ...] = ()
    enable_legacy_doc_conversion: bool = False
    low_confidence_threshold: float = LOW_CONFIDENCE_THRESHOLD

    def validate(self) -> None:
        for value in (
            self.enable_ocr,
            self.docx_embedded_image_ocr,
            self.enable_visual_analysis,
            self.enable_legacy_doc_conversion,
        ):
            if type(value) is not bool:
                raise ValueError("ingestion feature switches must be booleans")
        if (
            not isinstance(self.low_confidence_threshold, (int, float))
            or not math.isfinite(float(self.low_confidence_threshold))
            or not 0 < float(self.low_confidence_threshold) <= 1
        ):
            raise ValueError("low confidence threshold must be between 0 and 1")
        authorization_id = self.external_visual_authorization_id.strip()
        if authorization_id and not re.fullmatch(
            r"[A-Za-z0-9][A-Za-z0-9._:-]{0,159}", authorization_id
        ):
            raise ValueError("external visual authorization id is invalid")
        if (
            not isinstance(self.visual_selections, tuple)
            or len(self.visual_selections) > 100
        ):
            raise ValueError("visual selections must be a tuple with at most 100 items")
        normalized_selections: list[str] = []
        for selection in self.visual_selections:
            if not isinstance(selection, VisualAnalysisSelection):
                raise ValueError("visual selections must contain exact bounded regions")
            selection.validate()
            normalized_selections.append(semantic_fingerprint(selection.to_dict()))
        if len(set(normalized_selections)) != len(normalized_selections):
            raise ValueError("visual selection regions cannot contain duplicates")


@dataclass(frozen=True, slots=True)
class MultimodalIngestionResult:
    bundle: MultimodalIngestionBundle
    created: bool
    provider_calls: dict[str, int] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "bundle": self.bundle.to_dict(),
            "created": self.created,
            "provider_calls": dict(self.provider_calls),
        }


@dataclass(frozen=True, slots=True)
class _RawSegment:
    text: str
    locator: dict[str, Any]
    source_kind: str


@dataclass(frozen=True, slots=True)
class _ImageUnit:
    image: Image.Image
    source_kind: str
    page_index: int
    image_index: int
    rotation_degrees: int


@dataclass(frozen=True, slots=True)
class _Extraction:
    segments: tuple[_RawSegment, ...] = ()
    images: tuple[_ImageUnit, ...] = ()
    warnings: tuple[str, ...] = ()
    requires_ocr: bool = False


def _provider_identifier(value: object, label: str) -> str:
    normalized = str(value).strip()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,119}", normalized):
        raise ValueError(f"{label} is invalid")
    return normalized


def _provider_contract(
    provider: object | None,
    *,
    kind: str,
    local_required: bool = False,
    external_attribute: bool = False,
) -> dict[str, Any] | None:
    if provider is None:
        return None
    provider_id = _provider_identifier(getattr(provider, "provider_id", ""), f"{kind} id")
    version = _provider_identifier(getattr(provider, "version", ""), f"{kind} version")
    contract: dict[str, Any] = {
        "kind": kind,
        "provider_id": provider_id,
        "version": version,
    }
    if local_required:
        if getattr(provider, "local_only", None) is not True:
            raise ValueError(f"{kind} must explicitly declare local_only=True")
        contract["local_only"] = True
    if external_attribute:
        if type(getattr(provider, "external", None)) is not bool:
            raise ValueError(f"{kind} must explicitly declare whether it is external")
        is_external = bool(getattr(provider, "external"))
        contract["external"] = is_external
        if not is_external:
            if getattr(provider, "local_only", None) is not True:
                raise ValueError(
                    f"non-external {kind} must explicitly declare local_only=True"
                )
            contract["local_only"] = True
    contract["fingerprint"] = semantic_fingerprint(contract)
    return contract


def _safe_suffix(path: Path) -> str:
    suffix = path.suffix.casefold()
    if suffix not in SUPPORTED_SUFFIX_TO_MIME:
        if suffix in {".zip", ".7z", ".rar", ".tar", ".gz"}:
            raise ValueError("archives are not accepted as candidate source documents")
        raise ValueError("unsupported candidate source document format")
    return suffix


def _validate_zip(archive: ZipFile, *, label: str) -> tuple[str, ...]:
    entries = archive.infolist()
    if not entries or len(entries) > MAX_ARCHIVE_ENTRIES:
        raise ValueError(f"{label} archive entry count is invalid")
    names: list[str] = []
    total = 0
    seen: set[str] = set()
    for entry in entries:
        normalized_name = entry.filename.replace("\\", "/")
        pure_name = PurePosixPath(normalized_name)
        folded = normalized_name.casefold()
        if (
            not normalized_name
            or pure_name.is_absolute()
            or ".." in pure_name.parts
            or normalized_name.startswith("/")
            or re.match(r"^[A-Za-z]:", normalized_name)
        ):
            raise ValueError(f"{label} contains a path traversal entry")
        if folded in seen:
            raise ValueError(f"{label} contains duplicate archive paths")
        seen.add(folded)
        if entry.flag_bits & 0x1:
            raise ValueError(f"encrypted {label} files are not supported")
        if entry.file_size < 0 or entry.file_size > MAX_ARCHIVE_ENTRY_BYTES:
            raise ValueError(f"{label} contains an oversized entry")
        total += entry.file_size
        if total > MAX_ARCHIVE_UNCOMPRESSED_BYTES:
            raise ValueError(f"{label} expands beyond the safe limit")
        if (
            entry.file_size > 1_000_000
            and (
                entry.compress_size <= 0
                or entry.file_size / entry.compress_size > MAX_ARCHIVE_COMPRESSION_RATIO
            )
        ):
            raise ValueError(f"{label} has an unsafe compression ratio")
        names.append(normalized_name)
    return tuple(names)


def _detect_zip_mime(content: bytes) -> str:
    try:
        with ZipFile(BytesIO(content)) as archive:
            names = _validate_zip(archive, label="office document")
            folded = {name.casefold() for name in names}
            ooxml_parts = {
                "word/document.xml": (
                    SUPPORTED_SUFFIX_TO_MIME[".docx"],
                    "/word/document.xml",
                    "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml",
                ),
                "xl/workbook.xml": (
                    SUPPORTED_SUFFIX_TO_MIME[".xlsx"],
                    "/xl/workbook.xml",
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml",
                ),
                "ppt/presentation.xml": (
                    SUPPORTED_SUFFIX_TO_MIME[".pptx"],
                    "/ppt/presentation.xml",
                    "application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml",
                ),
            }
            detected_part = next(
                (part for part in ooxml_parts if part in folded),
                "",
            )
            if detected_part:
                content_types_name = next(
                    (
                        name
                        for name in names
                        if name.casefold() == "[content_types].xml"
                    ),
                    "",
                )
                if not content_types_name:
                    return "application/zip"
                root = _xml_from_archive(
                    archive,
                    content_types_name,
                    label="office document",
                )
                expected_mime, expected_part_name, expected_content_type = ooxml_parts[
                    detected_part
                ]
                content_type = next(
                    (
                        str(node.attrib.get("ContentType", ""))
                        for node in root
                        if _local_name(node.tag) == "Override"
                        and str(node.attrib.get("PartName", "")).casefold()
                        == expected_part_name.casefold()
                    ),
                    "",
                )
                if content_type != expected_content_type:
                    return "application/zip"
                return expected_mime
            if "mimetype" in folded:
                actual = next(name for name in names if name.casefold() == "mimetype")
                mime = archive.read(actual).decode("ascii", errors="strict").strip()
                if mime == SUPPORTED_SUFFIX_TO_MIME[".odt"]:
                    return mime
    except (BadZipFile, UnicodeDecodeError) as exc:
        raise ValueError("office document container is damaged") from exc
    return "application/zip"


def _decode_utf8(content: bytes, label: str) -> str:
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError(f"{label} must use UTF-8 encoding") from exc
    if "\x00" in text:
        raise ValueError(f"{label} contains binary null bytes")
    disallowed = sum(
        1
        for character in text
        if ord(character) < 32 and character not in "\n\r\t\f"
    )
    if disallowed:
        raise ValueError(f"{label} contains unsafe binary control characters")
    return text


def detect_content_mime(content: bytes, *, suffix: str) -> str:
    """Detect a bounded set of formats from content, never from the filename."""

    if not content:
        raise ValueError("candidate source document cannot be empty")
    if content.startswith(b"\x89PNG\r\n\x1a\n"):
        detected = "image/png"
    elif content.startswith(b"\xff\xd8\xff"):
        detected = "image/jpeg"
    elif len(content) >= 12 and content[:4] == b"RIFF" and content[8:12] == b"WEBP":
        detected = "image/webp"
    elif content.startswith(b"BM"):
        detected = "image/bmp"
    elif content.startswith((b"II*\x00", b"MM\x00*")):
        detected = "image/tiff"
    elif content.startswith(b"%PDF-"):
        detected = "application/pdf"
    elif content.startswith(b"PK\x03\x04"):
        detected = _detect_zip_mime(content)
    elif content.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
        detected = "application/msword"
    elif content.lstrip().startswith(b"{\\rtf"):
        detected = "application/rtf"
    else:
        # Text formats do not have stable magic bytes.  Decode and classify the
        # content first so an HTML document renamed to ``.csv`` is still caught
        # as a MIME/suffix mismatch.
        text = _decode_utf8(content, "text document")
        prefix = text.lstrip().casefold()[:2_000]
        if (
            prefix.startswith("<!doctype html")
            or prefix.startswith("<html")
            or re.search(r"<(head|body|main|article|section|p|table)(\s|>)", prefix)
        ):
            detected = "text/html"
        elif suffix == ".csv":
            try:
                rows = list(csv.reader(StringIO(text), strict=True))
            except csv.Error as exc:
                raise ValueError("CSV structure is invalid") from exc
            if not rows or max((len(row) for row in rows), default=0) < 1:
                raise ValueError("CSV document has no cells")
            detected = "text/csv"
        else:
            detected = "application/octet-stream"

    expected = SUPPORTED_SUFFIX_TO_MIME[suffix]
    if detected != expected:
        raise ValueError(
            f"file content MIME {detected} does not match suffix {suffix} ({expected})"
        )
    return detected


def _xml_from_archive(archive: ZipFile, name: str, *, label: str) -> ElementTree.Element:
    try:
        raw = archive.read(name)
    except KeyError as exc:
        raise ValueError(f"{label} is missing {name}") from exc
    if re.search(br"<!\s*(?:DOCTYPE|ENTITY)\b", raw, flags=re.IGNORECASE):
        raise ValueError(f"{label} contains a forbidden XML entity declaration")
    try:
        return ElementTree.fromstring(raw)
    except ElementTree.ParseError as exc:
        raise ValueError(f"{label} contains invalid XML") from exc


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _node_text(node: ElementTree.Element) -> str:
    return "".join(node.itertext()).replace("\x00", "").strip()


def _formula_like(value: str) -> bool:
    return bool(value) and value[0] in "=+-@"


def _image_rotation(image: Image.Image) -> int:
    try:
        orientation = int(image.getexif().get(274, 1))
    except (AttributeError, TypeError, ValueError):
        orientation = 1
    return {3: 180, 5: 90, 6: 90, 7: 270, 8: 270}.get(orientation, 0)


def _validated_image_copy(
    image: Image.Image,
    *,
    total_pixels_so_far: int,
) -> tuple[Image.Image, int, int]:
    width, height = image.size
    pixels = int(width) * int(height)
    if width < 1 or height < 1 or pixels > MAX_IMAGE_PIXELS_PER_FRAME:
        raise ValueError("image dimensions exceed the safe per-frame pixel limit")
    if total_pixels_so_far + pixels > MAX_IMAGE_PIXELS_TOTAL:
        raise ValueError("image frames exceed the total pixel limit")
    rotation = _image_rotation(image)
    transposed = ImageOps.exif_transpose(image)
    transposed.load()
    if transposed.mode not in {"RGB", "RGBA", "L"}:
        transposed = transposed.convert("RGB")
    else:
        transposed = transposed.copy()
    return transposed, pixels, rotation


def _image_units(
    content: bytes,
    *,
    detected_mime: str,
    source_kind: str,
    page_index_start: int = 1,
    image_index_start: int = 1,
) -> tuple[_ImageUnit, ...]:
    try:
        with Image.open(BytesIO(content)) as opened:
            actual_mime = Image.MIME.get(str(opened.format).upper(), "")
            if actual_mime != detected_mime:
                raise ValueError("image decoder format does not match detected MIME")
            frame_count = int(getattr(opened, "n_frames", 1))
            if not 1 <= frame_count <= MAX_IMAGE_FRAMES:
                raise ValueError("image frame count exceeds the safe limit")
            units: list[_ImageUnit] = []
            total_pixels = 0
            for frame_offset in range(frame_count):
                opened.seek(frame_offset)
                copied, pixels, rotation = _validated_image_copy(
                    opened,
                    total_pixels_so_far=total_pixels,
                )
                total_pixels += pixels
                units.append(
                    _ImageUnit(
                        image=copied,
                        source_kind=source_kind,
                        page_index=page_index_start + frame_offset,
                        image_index=image_index_start + frame_offset,
                        rotation_degrees=rotation,
                    )
                )
            return tuple(units)
    except (UnidentifiedImageError, OSError) as exc:
        raise ValueError("image file is damaged or unsupported by the safe decoder") from exc


def _office_security_warnings(
    names: Sequence[str],
    archive: ZipFile,
    *,
    label: str,
) -> tuple[str, ...]:
    folded = {name.casefold() for name in names}
    forbidden_markers = (
        "vbaproject.bin",
        "/activex/",
        "/embeddings/",
        "oleobject",
        "/macros/",
        "/scripts/",
        "/basic/",
        "/object ",
        "/objectreplacements/",
    )
    if any(any(marker in f"/{name}" for marker in forbidden_markers) for name in folded):
        raise ValueError(f"{label} contains a macro, script, ActiveX or embedded OLE object")

    external_relationships = 0
    for name in names:
        if not name.casefold().endswith(".rels"):
            continue
        root = _xml_from_archive(archive, name, label=label)
        for relationship in root:
            if str(relationship.attrib.get("TargetMode", "")).casefold() == "external":
                external_relationships += 1
    if external_relationships:
        return (
            f"{external_relationships} external relationship(s) were recorded but never opened",
        )
    return ()


def _docx_extraction(
    content: bytes,
    *,
    include_images: bool,
) -> _Extraction:
    try:
        with ZipFile(BytesIO(content)) as archive:
            names = _validate_zip(archive, label="DOCX")
            warnings = list(_office_security_warnings(names, archive, label="DOCX"))
            root = _xml_from_archive(archive, "word/document.xml", label="DOCX")
            body = next((node for node in root if _local_name(node.tag) == "body"), None)
            if body is None:
                raise ValueError("DOCX body is missing")
            segments: list[_RawSegment] = []
            paragraph_index = 0
            table_index = 0
            for child in body:
                local = _local_name(child.tag)
                if local == "p":
                    paragraph_index += 1
                    text = _node_text(child)
                    if text:
                        segments.append(
                            _RawSegment(
                                text=text,
                                locator={
                                    "kind": "docx_paragraph",
                                    "paragraph": paragraph_index,
                                },
                                source_kind="docx_text",
                            )
                        )
                elif local == "tbl":
                    table_index += 1
                    rows = [node for node in child if _local_name(node.tag) == "tr"]
                    for row_index, row in enumerate(rows, start=1):
                        cells = [node for node in row if _local_name(node.tag) == "tc"]
                        for cell_index, cell in enumerate(cells, start=1):
                            text = _node_text(cell)
                            if text:
                                segments.append(
                                    _RawSegment(
                                        text=text,
                                        locator={
                                            "kind": "docx_table_cell",
                                            "table": table_index,
                                            "row": row_index,
                                            "cell": cell_index,
                                        },
                                        source_kind="docx_table",
                                    )
                                )
            images: list[_ImageUnit] = []
            media_names = sorted(
                name for name in names if name.casefold().startswith("word/media/")
            )
            if len(media_names) > MAX_EMBEDDED_IMAGES:
                raise ValueError("DOCX embedded image count exceeds the safe limit")
            if include_images:
                next_image_index = 1
                unsupported_image_count = 0
                non_image_object_count = 0
                for media_name in media_names:
                    media_bytes = archive.read(media_name)
                    media_suffix = PurePosixPath(media_name).suffix.casefold()
                    if media_suffix not in SUPPORTED_SUFFIX_TO_MIME:
                        unsupported_image_count += 1
                        next_image_index += 1
                        continue
                    expected = SUPPORTED_SUFFIX_TO_MIME[media_suffix]
                    if expected not in IMAGE_MIMES:
                        non_image_object_count += 1
                        next_image_index += 1
                        continue
                    detected = detect_content_mime(media_bytes, suffix=media_suffix)
                    units = _image_units(
                        media_bytes,
                        detected_mime=detected,
                        source_kind="docx_embedded_image",
                        page_index_start=0,
                        image_index_start=next_image_index,
                    )
                    # DOCX does not expose a reliable rendered page number without
                    # executing a layout engine, so page_index=0 is explicit.
                    images.extend(
                        _ImageUnit(
                            image=unit.image,
                            source_kind=unit.source_kind,
                            page_index=0,
                            image_index=unit.image_index,
                            rotation_degrees=unit.rotation_degrees,
                        )
                        for unit in units
                    )
                    next_image_index += max(1, len(units))
                if unsupported_image_count:
                    warnings.append(
                        f"{unsupported_image_count} embedded image(s) used an unsupported format and were skipped"
                    )
                if non_image_object_count:
                    warnings.append(
                        f"{non_image_object_count} embedded object(s) were not treated as images"
                    )
            if not segments and not images:
                raise ValueError("DOCX contains no safe text or selected images")
            return _Extraction(
                segments=tuple(segments),
                images=tuple(images),
                warnings=tuple(warnings),
                requires_ocr=bool(images),
            )
    except BadZipFile as exc:
        raise ValueError("DOCX container is damaged") from exc


def _pdf_extraction(
    content: bytes,
    *,
    rasterizer: LocalPdfRasterizer | None,
    enable_ocr: bool,
    visual_page_indices: Sequence[int] = (),
) -> _Extraction:
    try:
        from pypdf import PdfReader
    except ImportError as exc:
        raise RuntimeError("pypdf is required for safe PDF inspection") from exc
    try:
        reader = PdfReader(BytesIO(content), strict=True)
        if reader.is_encrypted:
            try:
                unlocked = reader.decrypt("")
            except Exception:
                unlocked = 0
            if not unlocked:
                raise ValueError("encrypted PDF files are not supported")
        page_count = len(reader.pages)
        if not 1 <= page_count <= MAX_PDF_PAGES:
            raise ValueError("PDF page count exceeds the safe limit")
        segments: list[_RawSegment] = []
        blank_pages: list[int] = []
        for page_index, page in enumerate(reader.pages, start=1):
            text = (page.extract_text() or "").replace("\x00", "").strip()
            if text:
                segments.append(
                    _RawSegment(
                        text=text,
                        locator={"kind": "pdf_page", "page": page_index},
                        source_kind="pdf_text",
                    )
                )
            else:
                blank_pages.append(page_index)
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError("PDF is damaged or cannot be safely parsed") from exc

    requested_visual_pages = tuple(dict.fromkeys(visual_page_indices))
    if any(
        type(page_index) is not int or not 1 <= page_index <= page_count
        for page_index in requested_visual_pages
    ):
        raise ValueError("one or more selected visual pages do not exist in the PDF")
    warnings: list[str] = []
    images: list[_ImageUnit] = []
    pages_to_rasterize = tuple(
        dict.fromkeys(
            (
                *(blank_pages if enable_ocr else ()),
                *requested_visual_pages,
            )
        )
    )
    if pages_to_rasterize:
        if rasterizer is not None:
            rasterized = list(
                rasterizer.rasterize(
                    content,
                    page_indices=pages_to_rasterize,
                    max_pixels_per_page=MAX_IMAGE_PIXELS_PER_FRAME,
                )
            )
            if len(rasterized) != len(pages_to_rasterize):
                raise ValueError("local PDF rasterizer did not return every requested page")
            seen: set[int] = set()
            total_pixels = 0
            for item in rasterized:
                if not isinstance(item, RasterizedPage):
                    raise ValueError("local PDF rasterizer returned an invalid page")
                if item.page_index not in pages_to_rasterize or item.page_index in seen:
                    raise ValueError("local PDF rasterizer returned an unexpected page index")
                if item.rotation_degrees not in {0, 90, 180, 270}:
                    raise ValueError("local PDF rasterizer returned an invalid rotation")
                seen.add(item.page_index)
                copied, pixels, detected_rotation = _validated_image_copy(
                    item.image,
                    total_pixels_so_far=total_pixels,
                )
                total_pixels += pixels
                images.append(
                    _ImageUnit(
                        image=copied,
                        source_kind="scanned_pdf_page",
                        page_index=item.page_index,
                        image_index=1,
                        rotation_degrees=(
                            item.rotation_degrees
                            if item.rotation_degrees
                            else detected_rotation
                        ),
                    )
                )
        elif requested_visual_pages:
            raise ValueError(
                "selected PDF visual regions require an explicitly configured local rasterizer"
            )
        elif blank_pages:
            warnings.append(
                f"{len(blank_pages)} PDF page(s) require an explicitly configured local rasterizer and OCR provider"
            )
    return _Extraction(
        segments=tuple(segments),
        images=tuple(images),
        warnings=tuple(warnings),
        requires_ocr=bool(blank_pages),
    )


def _column_index(cell_reference: str) -> int:
    match = re.fullmatch(r"([A-Za-z]{1,4})([1-9][0-9]*)", cell_reference)
    if not match:
        raise ValueError("XLSX contains an invalid cell reference")
    result = 0
    for character in match.group(1).upper():
        result = result * 26 + ord(character) - 64
    if result > MAX_TABLE_COLUMNS:
        raise ValueError("XLSX column count exceeds the safe limit")
    return result


def _safe_package_target(base: str, target: str) -> str:
    normalized = target.replace("\\", "/")
    if re.match(r"^[A-Za-z][A-Za-z0-9+.-]*:", normalized):
        raise ValueError("office relationship target is external")
    if normalized.startswith("/"):
        candidate = PurePosixPath(normalized.lstrip("/"))
    else:
        candidate = PurePosixPath(base).parent / PurePosixPath(normalized)
    parts: list[str] = []
    for part in candidate.parts:
        if part in {"", "."}:
            continue
        if part == "..":
            if not parts:
                raise ValueError("office relationship target escapes its package")
            parts.pop()
        else:
            parts.append(part)
    return "/".join(parts)


def _relationships(
    archive: ZipFile,
    name: str,
    *,
    source_part: str,
    label: str,
) -> dict[str, str]:
    root = _xml_from_archive(archive, name, label=label)
    result: dict[str, str] = {}
    for item in root:
        rel_id = str(item.attrib.get("Id", ""))
        if not rel_id:
            continue
        if str(item.attrib.get("TargetMode", "")).casefold() == "external":
            continue
        target = str(item.attrib.get("Target", ""))
        result[rel_id] = _safe_package_target(source_part, target)
    return result


def _xlsx_extraction(content: bytes) -> _Extraction:
    try:
        with ZipFile(BytesIO(content)) as archive:
            names = _validate_zip(archive, label="XLSX")
            name_lookup = {name.casefold(): name for name in names}
            warnings = list(_office_security_warnings(names, archive, label="XLSX"))
            workbook = _xml_from_archive(archive, "xl/workbook.xml", label="XLSX")
            rels = _relationships(
                archive,
                "xl/_rels/workbook.xml.rels",
                source_part="xl/workbook.xml",
                label="XLSX",
            )
            shared_strings: list[str] = []
            shared_name = name_lookup.get("xl/sharedstrings.xml")
            if shared_name:
                shared_root = _xml_from_archive(archive, shared_name, label="XLSX")
                for item in shared_root:
                    if _local_name(item.tag) == "si":
                        shared_strings.append(_node_text(item))
            sheets = [node for node in workbook.iter() if _local_name(node.tag) == "sheet"]
            if not 1 <= len(sheets) <= MAX_WORKBOOK_SHEETS:
                raise ValueError("XLSX sheet count exceeds the safe limit")
            segments: list[_RawSegment] = []
            for sheet_index, sheet in enumerate(sheets, start=1):
                sheet_name = str(sheet.attrib.get("name", f"Sheet{sheet_index}"))[:300]
                rel_id = next(
                    (
                        value
                        for key, value in sheet.attrib.items()
                        if _local_name(key) == "id"
                    ),
                    "",
                )
                target = rels.get(rel_id)
                if not target or target.casefold() not in name_lookup:
                    raise ValueError("XLSX worksheet relationship is missing")
                sheet_root = _xml_from_archive(
                    archive,
                    name_lookup[target.casefold()],
                    label="XLSX",
                )
                for cell in (node for node in sheet_root.iter() if _local_name(node.tag) == "c"):
                    reference = str(cell.attrib.get("r", ""))
                    column = _column_index(reference)
                    row_match = re.search(r"([1-9][0-9]*)$", reference)
                    if row_match is None or int(row_match.group(1)) > MAX_TABLE_ROWS:
                        raise ValueError("XLSX row count exceeds the safe limit")
                    row_index = int(row_match.group(1))
                    cell_type = str(cell.attrib.get("t", ""))
                    formula_node = next(
                        (node for node in cell if _local_name(node.tag) == "f"),
                        None,
                    )
                    value_node = next(
                        (node for node in cell if _local_name(node.tag) == "v"),
                        None,
                    )
                    inline_node = next(
                        (node for node in cell if _local_name(node.tag) == "is"),
                        None,
                    )
                    raw_value = _node_text(value_node) if value_node is not None else ""
                    if cell_type == "s" and raw_value:
                        try:
                            shared_index = int(raw_value)
                            value = shared_strings[shared_index]
                        except (ValueError, IndexError) as exc:
                            raise ValueError("XLSX shared string reference is invalid") from exc
                    elif cell_type == "inlineStr" and inline_node is not None:
                        value = _node_text(inline_node)
                    elif cell_type == "b":
                        value = "TRUE" if raw_value == "1" else "FALSE"
                    else:
                        value = raw_value
                    formula_present = formula_node is not None
                    if formula_present and not value:
                        value = "[formula present; not evaluated]"
                    if not value:
                        continue
                    segments.append(
                        _RawSegment(
                            text=f"{sheet_name}!{reference}: {value}",
                            locator={
                                "kind": "xlsx_cell",
                                "sheet": sheet_name,
                                "sheet_index": sheet_index,
                                "cell": reference,
                                "row": row_index,
                                "column": column,
                                "formula_present": formula_present,
                                "formula_evaluated": False,
                            },
                            source_kind="xlsx_cell",
                        )
                    )
            if not segments:
                raise ValueError("XLSX contains no safe cell values")
            if any(segment.locator.get("formula_present") for segment in segments):
                warnings.append("workbook formulas were never evaluated; cached values were read only")
            return _Extraction(segments=tuple(segments), warnings=tuple(warnings))
    except BadZipFile as exc:
        raise ValueError("XLSX container is damaged") from exc


def _pptx_extraction(content: bytes) -> _Extraction:
    try:
        with ZipFile(BytesIO(content)) as archive:
            names = _validate_zip(archive, label="PPTX")
            name_lookup = {name.casefold(): name for name in names}
            warnings = list(_office_security_warnings(names, archive, label="PPTX"))
            presentation = _xml_from_archive(
                archive,
                "ppt/presentation.xml",
                label="PPTX",
            )
            rels = _relationships(
                archive,
                "ppt/_rels/presentation.xml.rels",
                source_part="ppt/presentation.xml",
                label="PPTX",
            )
            slide_nodes = [
                node for node in presentation.iter() if _local_name(node.tag) == "sldId"
            ]
            if not 1 <= len(slide_nodes) <= MAX_PDF_PAGES:
                raise ValueError("PPTX slide count exceeds the safe limit")
            segments: list[_RawSegment] = []
            for slide_index, slide_node in enumerate(slide_nodes, start=1):
                rel_id = next(
                    (value for value in slide_node.attrib.values() if value in rels),
                    "",
                )
                target = rels.get(rel_id)
                if not target or target.casefold() not in name_lookup:
                    raise ValueError("PPTX slide relationship is missing")
                slide = _xml_from_archive(
                    archive,
                    name_lookup[target.casefold()],
                    label="PPTX",
                )
                shape_index = 0
                for shape in (
                    node for node in slide.iter() if _local_name(node.tag) == "sp"
                ):
                    shape_index += 1
                    paragraph_index = 0
                    for paragraph in (
                        node for node in shape.iter() if _local_name(node.tag) == "p"
                    ):
                        paragraph_index += 1
                        text = _node_text(paragraph)
                        if text:
                            segments.append(
                                _RawSegment(
                                    text=text,
                                    locator={
                                        "kind": "pptx_text_region",
                                        "slide": slide_index,
                                        "shape": shape_index,
                                        "paragraph": paragraph_index,
                                    },
                                    source_kind="pptx_text",
                                )
                            )
                table_index = 0
                for table in (
                    node for node in slide.iter() if _local_name(node.tag) == "tbl"
                ):
                    table_index += 1
                    rows = [node for node in table if _local_name(node.tag) == "tr"]
                    for row_index, row in enumerate(rows, start=1):
                        cells = [node for node in row if _local_name(node.tag) == "tc"]
                        for cell_index, cell in enumerate(cells, start=1):
                            text = _node_text(cell)
                            if text:
                                segments.append(
                                    _RawSegment(
                                        text=text,
                                        locator={
                                            "kind": "pptx_table_cell",
                                            "slide": slide_index,
                                            "table": table_index,
                                            "row": row_index,
                                            "cell": cell_index,
                                        },
                                        source_kind="pptx_table",
                                    )
                                )
            if not segments:
                raise ValueError("PPTX contains no safe text")
            return _Extraction(segments=tuple(segments), warnings=tuple(warnings))
    except BadZipFile as exc:
        raise ValueError("PPTX container is damaged") from exc


def _csv_extraction(content: bytes) -> _Extraction:
    text = _decode_utf8(content, "CSV document")
    try:
        dialect = csv.Sniffer().sniff(text[:16_384], delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    try:
        rows = csv.reader(StringIO(text), dialect=dialect, strict=True)
        segments: list[_RawSegment] = []
        for row_index, row in enumerate(rows, start=1):
            if row_index > MAX_TABLE_ROWS:
                raise ValueError("CSV row count exceeds the safe limit")
            if len(row) > MAX_TABLE_COLUMNS:
                raise ValueError("CSV column count exceeds the safe limit")
            for cell_index, value in enumerate(row, start=1):
                normalized = value.replace("\x00", "").strip()
                if not normalized:
                    continue
                segments.append(
                    _RawSegment(
                        text=normalized,
                        locator={
                            "kind": "csv_cell",
                            "sheet": "CSV",
                            "row": row_index,
                            "cell": cell_index,
                            "formula_like_text": _formula_like(normalized),
                            "formula_evaluated": False,
                        },
                        source_kind="csv_cell",
                    )
                )
    except csv.Error as exc:
        raise ValueError("CSV structure is invalid") from exc
    if not segments:
        raise ValueError("CSV contains no non-empty cells")
    warnings = (
        ("formula-like CSV cells were preserved as inert text and never executed",)
        if any(segment.locator["formula_like_text"] for segment in segments)
        else ()
    )
    return _Extraction(segments=tuple(segments), warnings=warnings)


class _SafeHtmlTextParser(HTMLParser):
    _TARGET_TAGS = frozenset(
        {"h1", "h2", "h3", "h4", "h5", "h6", "p", "li", "pre", "blockquote", "td", "th", "caption"}
    )
    _SKIP_TAGS = frozenset({"script", "style", "template", "noscript", "object", "embed", "iframe"})

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.skip_depth = 0
        self.stack: list[tuple[str, list[str], dict[str, Any]]] = []
        self.segments: list[_RawSegment] = []
        self.counts: dict[str, int] = {}
        self.row = 0
        self.cell = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        normalized = tag.casefold()
        if normalized in self._SKIP_TAGS:
            self.skip_depth += 1
            return
        if self.skip_depth:
            return
        if normalized == "tr":
            self.row += 1
            self.cell = 0
        if normalized in {"td", "th"}:
            self.cell += 1
        if normalized in self._TARGET_TAGS:
            if len(self.stack) >= 256:
                raise ValueError("HTML nesting exceeds the safe limit")
            self.counts[normalized] = self.counts.get(normalized, 0) + 1
            if sum(self.counts.values()) > MAX_STRUCTURE_SEGMENTS:
                raise ValueError("HTML structural element count exceeds the safe limit")
            locator: dict[str, Any] = {
                "kind": "html_element",
                "tag": normalized,
                "element_index": self.counts[normalized],
            }
            if normalized in {"td", "th"}:
                locator.update({"row": self.row, "cell": self.cell})
            self.stack.append((normalized, [], locator))

    def handle_endtag(self, tag: str) -> None:
        normalized = tag.casefold()
        if normalized in self._SKIP_TAGS:
            if self.skip_depth:
                self.skip_depth -= 1
            return
        if self.skip_depth or not self.stack:
            return
        if self.stack[-1][0] != normalized:
            return
        _, chunks, locator = self.stack.pop()
        text = " ".join("".join(chunks).split())
        if text:
            self.segments.append(
                _RawSegment(
                    text=text,
                    locator=locator,
                    source_kind="html_structure",
                )
            )

    def handle_data(self, data: str) -> None:
        if self.skip_depth:
            return
        for _, chunks, _ in self.stack:
            chunks.append(data)


def _html_extraction(content: bytes) -> _Extraction:
    text = _decode_utf8(content, "HTML document")
    parser = _SafeHtmlTextParser()
    try:
        parser.feed(text)
        parser.close()
    except Exception as exc:
        raise ValueError("HTML structure is invalid") from exc
    if not parser.segments:
        raise ValueError("HTML contains no safe structural text")
    return _Extraction(
        segments=tuple(parser.segments),
        warnings=("scripts, embedded objects, frames and styles were ignored",),
    )


def _rtf_plain_text(content: bytes) -> str:
    text = content.decode("latin-1")
    folded = text.casefold()
    if any(marker in folded for marker in (r"\object", r"\objdata", r"\datastore")):
        raise ValueError("RTF contains an embedded object or OLE payload")
    output: list[str] = []
    skip_destinations = {
        "fonttbl",
        "colortbl",
        "stylesheet",
        "info",
        "pict",
        "field",
        "filetbl",
        "xmlnstbl",
    }
    skip_depth = 0
    depth = 0
    index = 0
    while index < len(text):
        character = text[index]
        if character == "{":
            depth += 1
            if depth > 512:
                raise ValueError("RTF nesting exceeds the safe limit")
            index += 1
            continue
        if character == "}":
            if skip_depth and depth == skip_depth:
                skip_depth = 0
            depth = max(0, depth - 1)
            index += 1
            continue
        if skip_depth:
            index += 1
            continue
        if character != "\\":
            output.append(character)
            index += 1
            continue
        if index + 1 >= len(text):
            break
        escaped = text[index + 1]
        if escaped in "{}\\":
            output.append(escaped)
            index += 2
            continue
        if escaped == "'" and index + 3 < len(text):
            try:
                output.append(bytes.fromhex(text[index + 2 : index + 4]).decode("cp1252"))
            except (ValueError, UnicodeDecodeError):
                output.append("�")
            index += 4
            continue
        match = re.match(r"\\([A-Za-z]+)(-?\d+)? ?", text[index:])
        if not match:
            index += 2
            continue
        word = match.group(1).casefold()
        parameter = match.group(2)
        if word in skip_destinations:
            skip_depth = depth
        elif word in {"par", "line"}:
            output.append("\n")
        elif word == "tab":
            output.append("\t")
        elif word == "u" and parameter is not None:
            value = int(parameter)
            if value < 0:
                value += 65536
            output.append(chr(value))
        index += len(match.group(0))
    return "\n".join(line.strip() for line in "".join(output).splitlines() if line.strip())


def _rtf_extraction(content: bytes) -> _Extraction:
    text = _rtf_plain_text(content).strip()
    if not text:
        raise ValueError("RTF contains no safe text")
    segments = tuple(
        _RawSegment(
            text=paragraph,
            locator={"kind": "rtf_paragraph", "paragraph": index},
            source_kind="rtf_text",
        )
        for index, paragraph in enumerate(text.splitlines(), start=1)
        if paragraph.strip()
    )
    return _Extraction(
        segments=segments,
        warnings=("RTF fields and non-text destinations were ignored",),
    )


def _odt_extraction(content: bytes) -> _Extraction:
    try:
        with ZipFile(BytesIO(content)) as archive:
            names = _validate_zip(archive, label="ODT")
            warnings = list(_office_security_warnings(names, archive, label="ODT"))
            root = _xml_from_archive(archive, "content.xml", label="ODT")
            segments: list[_RawSegment] = []

            def walk(node: ElementTree.Element, *, in_table: bool = False) -> None:
                local = _local_name(node.tag)
                current_in_table = in_table or local == "table"
                if local in {"p", "h"} and not in_table:
                    text = _node_text(node)
                    if text:
                        segments.append(
                            _RawSegment(
                                text=text,
                                locator={
                                    "kind": "odt_block",
                                    "element": local,
                                    "block": 1
                                    + sum(
                                        1
                                        for item in segments
                                        if item.locator.get("kind") == "odt_block"
                                    ),
                                },
                                source_kind="odt_text",
                            )
                        )
                    return
                if local == "table":
                    table_index = 1 + sum(
                        1
                        for item in segments
                        if item.locator.get("kind") == "odt_table_cell"
                        and item.locator.get("row") == 1
                        and item.locator.get("cell") == 1
                    )
                    rows = [child for child in node if _local_name(child.tag) == "table-row"]
                    for row_index, row in enumerate(rows, start=1):
                        cells = [
                            child
                            for child in row
                            if _local_name(child.tag) == "table-cell"
                        ]
                        for cell_index, cell in enumerate(cells, start=1):
                            text = _node_text(cell)
                            if text:
                                segments.append(
                                    _RawSegment(
                                        text=text,
                                        locator={
                                            "kind": "odt_table_cell",
                                            "table": table_index,
                                            "row": row_index,
                                            "cell": cell_index,
                                        },
                                        source_kind="odt_table",
                                    )
                                )
                    return
                for child in node:
                    walk(child, in_table=current_in_table)

            walk(root)
            if not segments:
                raise ValueError("ODT contains no safe text")
            return _Extraction(segments=tuple(segments), warnings=tuple(warnings))
    except BadZipFile as exc:
        raise ValueError("ODT container is damaged") from exc


def _split_text(text: str) -> list[str]:
    normalized = text.replace("\x00", "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not normalized:
        return []
    if len(normalized) <= MAX_SEGMENT_CHARACTERS:
        return [normalized]
    parts: list[str] = []
    start = 0
    while start < len(normalized):
        end = min(start + MAX_SEGMENT_CHARACTERS, len(normalized))
        if end < len(normalized):
            boundary = max(
                normalized.rfind(marker, start + MAX_SEGMENT_CHARACTERS // 2, end)
                for marker in ("\n", "。", "；", ";", " ")
            )
            if boundary >= start:
                end = boundary + 1
        part = normalized[start:end].strip()
        if part:
            parts.append(part)
        start = end
    return parts


def _finalize_segments(
    raw_segments: Sequence[_RawSegment],
    *,
    document_id: str,
    run_id: str,
    created_at: str,
) -> tuple[DocumentStructureSegment, ...]:
    result: list[DocumentStructureSegment] = []
    character_count = 0
    for raw in raw_segments:
        text_parts = _split_text(raw.text)
        for part_index, text in enumerate(text_parts, start=1):
            character_count += len(text)
            if character_count > MAX_STRUCTURE_TEXT_CHARACTERS:
                raise ValueError("extracted text exceeds the safe character limit")
            ordinal = len(result) + 1
            if ordinal > MAX_STRUCTURE_SEGMENTS:
                raise ValueError("extracted structure segment count exceeds the safe limit")
            locator = dict(raw.locator)
            if len(text_parts) > 1:
                locator["part"] = part_index
            text_hash = sha256(text.encode("utf-8")).hexdigest()
            segment_id = "multimodal_segment_" + sha256(
                f"{run_id}:{ordinal}:{text_hash}".encode("utf-8")
            ).hexdigest()[:32]
            item = DocumentStructureSegment(
                segment_id=segment_id,
                run_id=run_id,
                document_id=document_id,
                ordinal=ordinal,
                text=text,
                locator=locator,
                source_kind=raw.source_kind,
                text_sha256=text_hash,
                fact_status=FACT_STATUS_DRAFT_ONLY,
                created_at=created_at,
            )
            item.validate()
            result.append(item)
    return tuple(result)


class SourceDocumentMultimodalIngestionService:
    """Offline-first, bounded and audited source-document ingestion.

    OCR, PDF rasterization and legacy Word conversion are dependency-injected
    local providers.  The service never downloads a model or performs a
    network request.  An external visual analyzer is called only after an
    exact active authorization is read from the repository.
    """

    def __init__(
        self,
        repository: SourceDocumentMultimodalRepository,
        *,
        ocr_provider: LocalOcrProvider | None = None,
        pdf_rasterizer: LocalPdfRasterizer | None = None,
        visual_analyzer: VisualAnalyzer | None = None,
        legacy_doc_converter: LocalLegacyDocConverter | None = None,
    ) -> None:
        self.repository = repository
        self.ocr_provider = ocr_provider
        self.pdf_rasterizer = pdf_rasterizer
        self.visual_analyzer = visual_analyzer
        self.legacy_doc_converter = legacy_doc_converter
        self._ocr_contract = _provider_contract(
            ocr_provider,
            kind="ocr_provider",
            local_required=True,
        )
        self._rasterizer_contract = _provider_contract(
            pdf_rasterizer,
            kind="pdf_rasterizer",
            local_required=True,
        )
        self._visual_contract = _provider_contract(
            visual_analyzer,
            kind="visual_analyzer",
            external_attribute=True,
        )
        self._converter_contract = _provider_contract(
            legacy_doc_converter,
            kind="legacy_doc_converter",
            local_required=True,
        )

    def _resolve_visual_authorization(
        self,
        *,
        document_id: str,
        options: MultimodalIngestionOptions,
    ) -> ExternalImageAnalysisAuthorization | None:
        if not options.enable_visual_analysis or self.visual_analyzer is None:
            return None
        if getattr(self.visual_analyzer, "external") is not True:
            if options.external_visual_authorization_id:
                raise ValueError("local visual analysis must not claim external authorization")
            return None
        if not options.external_visual_authorization_id:
            return None
        if not options.visual_selections:
            raise ValueError(
                "external visual analysis requires one or more exact selected regions"
            )
        return self.repository.authorization_is_active(
            options.external_visual_authorization_id,
            document_id=document_id,
            analyzer=self._visual_contract["provider_id"],  # type: ignore[index]
        )

    def _extract(
        self,
        content: bytes,
        *,
        detected_mime: str,
        options: MultimodalIngestionOptions,
    ) -> _Extraction:
        if detected_mime in IMAGE_MIMES:
            standalone_units = _image_units(
                content,
                detected_mime=detected_mime,
                source_kind="standalone_image",
            )
            return _Extraction(
                images=tuple(
                    _ImageUnit(
                        image=unit.image,
                        source_kind=unit.source_kind,
                        page_index=0,
                        image_index=unit.image_index,
                        rotation_degrees=unit.rotation_degrees,
                    )
                    for unit in standalone_units
                ),
                requires_ocr=True,
            )
        if detected_mime == "application/pdf":
            return _pdf_extraction(
                content,
                rasterizer=self.pdf_rasterizer,
                enable_ocr=options.enable_ocr and self.ocr_provider is not None,
                visual_page_indices=tuple(
                    selection.page_index
                    for selection in options.visual_selections
                    if selection.page_index > 0
                )
                if options.enable_visual_analysis
                else (),
            )
        if detected_mime == SUPPORTED_SUFFIX_TO_MIME[".docx"]:
            return _docx_extraction(
                content,
                include_images=(
                    options.docx_embedded_image_ocr
                    or options.enable_visual_analysis
                ),
            )
        if detected_mime == "text/csv":
            return _csv_extraction(content)
        if detected_mime == SUPPORTED_SUFFIX_TO_MIME[".xlsx"]:
            return _xlsx_extraction(content)
        if detected_mime == SUPPORTED_SUFFIX_TO_MIME[".pptx"]:
            return _pptx_extraction(content)
        if detected_mime == "text/html":
            return _html_extraction(content)
        if detected_mime == "application/rtf":
            return _rtf_extraction(content)
        if detected_mime == SUPPORTED_SUFFIX_TO_MIME[".odt"]:
            return _odt_extraction(content)
        if detected_mime == "application/msword":
            if not options.enable_legacy_doc_conversion:
                raise ValueError("legacy .doc requires an explicit safe local converter")
            if self.legacy_doc_converter is None:
                raise ValueError("no safe local legacy .doc converter is configured")
            converted = self.legacy_doc_converter.convert_to_docx(content)
            if not isinstance(converted, bytes) or not converted:
                raise ValueError("legacy .doc converter returned invalid output")
            if len(converted) > MAX_INPUT_BYTES:
                raise ValueError("converted DOCX exceeds the safe size limit")
            converted_mime = detect_content_mime(converted, suffix=".docx")
            if converted_mime != SUPPORTED_SUFFIX_TO_MIME[".docx"]:
                raise ValueError("legacy .doc converter did not return DOCX")
            extracted = _docx_extraction(
                converted,
                include_images=(
                    options.docx_embedded_image_ocr
                    or options.enable_visual_analysis
                ),
            )
            return _Extraction(
                segments=extracted.segments,
                images=extracted.images,
                warnings=(
                    "legacy .doc was converted by an explicitly configured local converter",
                    *extracted.warnings,
                ),
                requires_ocr=extracted.requires_ocr,
            )
        raise ValueError("unsupported detected MIME")

    def ingest(
        self,
        path: Path,
        *,
        document_id: str,
        options: MultimodalIngestionOptions | None = None,
        actor: str = "user",
    ) -> MultimodalIngestionResult:
        try:
            return self._ingest_impl(
                path,
                document_id=document_id,
                options=options,
                actor=actor,
            )
        except Exception as exc:
            normalized_document_id = str(document_id).strip()
            normalized_actor = str(actor).strip()
            if (
                re.fullmatch(
                    r"[A-Za-z0-9][A-Za-z0-9._:-]{0,159}",
                    normalized_document_id,
                )
                and re.fullmatch(
                    r"[A-Za-z0-9][A-Za-z0-9._:-]{0,159}",
                    normalized_actor,
                )
            ):
                try:
                    self.repository.append_audit_event(
                        document_id=normalized_document_id,
                        event_type="multimodal_ingestion_failed",
                        target_id=normalized_document_id,
                        actor=normalized_actor,
                        payload={
                            # Provider exception messages can contain paths or
                            # request details.  Persist only the bounded class
                            # and a contract fingerprint, never the message.
                            "error_type": type(exc).__name__[:120],
                            "failure_contract_fingerprint": semantic_fingerprint(
                                {
                                    "error_type": type(exc).__name__[:120],
                                    "extractor_version": MULTIMODAL_EXTRACTOR_VERSION,
                                }
                            ),
                        },
                    )
                except Exception:
                    # Audit storage must not replace the original safe parser or
                    # provider error (for example when migrations are pending).
                    pass
            raise

    def _ingest_impl(
        self,
        path: Path,
        *,
        document_id: str,
        options: MultimodalIngestionOptions | None = None,
        actor: str = "user",
    ) -> MultimodalIngestionResult:
        selected_options = options or MultimodalIngestionOptions()
        selected_options.validate()
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,159}", document_id.strip()):
            raise ValueError("document_id is invalid")
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,159}", actor.strip()):
            raise ValueError("actor is invalid")
        resolved = Path(path).expanduser().resolve()
        if not resolved.is_file():
            raise ValueError("candidate source document does not exist")
        suffix = _safe_suffix(resolved)
        byte_size = resolved.stat().st_size
        if not 1 <= byte_size <= MAX_INPUT_BYTES:
            raise ValueError("candidate source document size exceeds the 40MB limit")
        content = resolved.read_bytes()
        if len(content) != byte_size:
            raise RuntimeError("candidate source document changed while being read")
        file_sha256 = sha256(content).hexdigest()
        detected_mime = detect_content_mime(content, suffix=suffix)
        authorization = self._resolve_visual_authorization(
            document_id=document_id.strip(),
            options=selected_options,
        )
        visual_external = bool(
            self.visual_analyzer is not None
            and getattr(self.visual_analyzer, "external") is True
        )
        visual_authorized = not visual_external or authorization is not None
        safe_options: dict[str, Any] = {
            "contract_version": MULTIMODAL_INGESTION_CONTRACT_VERSION,
            "enable_ocr": selected_options.enable_ocr,
            "docx_embedded_image_ocr": selected_options.docx_embedded_image_ocr,
            "enable_visual_analysis": selected_options.enable_visual_analysis,
            "enable_legacy_doc_conversion": selected_options.enable_legacy_doc_conversion,
            "low_confidence_threshold": float(selected_options.low_confidence_threshold),
            "providers": {
                "ocr": self._ocr_contract,
                "pdf_rasterizer": self._rasterizer_contract,
                "visual": self._visual_contract,
                "legacy_doc_converter": self._converter_contract,
            },
            "external_visual_authorization_fingerprint": (
                authorization.fingerprint() if authorization else ""
            ),
            "external_visual_authorized": visual_authorized,
            "visual_selections": [
                selection.to_dict()
                for selection in selected_options.visual_selections
            ],
            "limits_fingerprint": semantic_fingerprint(
                {
                    "max_input_bytes": MAX_INPUT_BYTES,
                    "max_archive_entries": MAX_ARCHIVE_ENTRIES,
                    "max_archive_uncompressed_bytes": MAX_ARCHIVE_UNCOMPRESSED_BYTES,
                    "max_image_frames": MAX_IMAGE_FRAMES,
                    "max_image_pixels_per_frame": MAX_IMAGE_PIXELS_PER_FRAME,
                    "max_image_pixels_total": MAX_IMAGE_PIXELS_TOTAL,
                    "max_pdf_pages": MAX_PDF_PAGES,
                    "max_structure_segments": MAX_STRUCTURE_SEGMENTS,
                }
            ),
        }
        input_fingerprint = semantic_fingerprint(
            {
                "document_id": document_id.strip(),
                "file_sha256": file_sha256,
                "detected_mime": detected_mime,
                "file_suffix": suffix,
                "extractor_version": MULTIMODAL_EXTRACTOR_VERSION,
                "options": safe_options,
            }
        )
        cached = self.repository.get_bundle_by_input_fingerprint(input_fingerprint)
        if cached is not None:
            self.repository.append_audit_event(
                document_id=document_id.strip(),
                event_type="multimodal_ingestion_cache_hit",
                target_id=cached.run.run_id,
                actor=actor.strip(),
                payload={"input_fingerprint": input_fingerprint},
            )
            return MultimodalIngestionResult(
                bundle=cached,
                created=False,
                provider_calls={
                    "ocr": 0,
                    "pdf_rasterizer": 0,
                    "visual": 0,
                    "legacy_doc_converter": 0,
                },
            )

        provider_calls = {
            "ocr": 0,
            "pdf_rasterizer": 0,
            "visual": 0,
            "legacy_doc_converter": 0,
        }
        extraction = self._extract(
            content,
            detected_mime=detected_mime,
            options=selected_options,
        )
        if any(unit.source_kind == "scanned_pdf_page" for unit in extraction.images):
            provider_calls["pdf_rasterizer"] = 1
        if (
            detected_mime == "application/msword"
            and selected_options.enable_legacy_doc_conversion
            and self.legacy_doc_converter is not None
        ):
            provider_calls["legacy_doc_converter"] = 1
        warnings = list(extraction.warnings)
        if sha256(resolved.read_bytes()).hexdigest() != file_sha256:
            raise RuntimeError("candidate source document changed during ingestion")
        created_at = utc_now_iso()
        run_id = f"multimodal_run_{input_fingerprint[:32]}"
        structure_segments = _finalize_segments(
            extraction.segments,
            document_id=document_id.strip(),
            run_id=run_id,
            created_at=created_at,
        )

        ocr_spans: list[OcrSpan] = []
        visual_drafts: list[VisualInferenceDraft] = []
        if extraction.images and selected_options.enable_ocr:
            if self.ocr_provider is None:
                warnings.append("OCR was requested but no explicit local OCR provider is configured")
            else:
                for unit in extraction.images:
                    context = ImageAnalysisContext(
                        document_id=document_id.strip(),
                        detected_mime=detected_mime,
                        source_kind=unit.source_kind,
                        page_index=unit.page_index,
                        image_index=unit.image_index,
                        rotation_degrees=unit.rotation_degrees,
                        width=unit.image.width,
                        height=unit.image.height,
                    )
                    provider_calls["ocr"] += 1
                    recognitions = list(
                        self.ocr_provider.recognize(unit.image.copy(), context=context)
                    )
                    if len(recognitions) > MAX_SPANS_PER_IMAGE:
                        raise ValueError("OCR provider returned too many spans for one image")
                    for recognition_index, recognition in enumerate(recognitions, start=1):
                        if not isinstance(recognition, OcrRecognition):
                            raise ValueError("OCR provider returned an invalid recognition")
                        recognition.validate()
                        if (
                            recognition.bounding_box.image_width != unit.image.width
                            or recognition.bounding_box.image_height != unit.image.height
                        ):
                            raise ValueError("OCR bounding box dimensions do not match the image")
                        normalized_text = recognition.text.strip()
                        span_id = "multimodal_ocr_" + sha256(
                            json.dumps(
                                {
                                    "run_id": run_id,
                                    "page": unit.page_index,
                                    "image": unit.image_index,
                                    "index": recognition_index,
                                    "text": normalized_text,
                                    "box": recognition.bounding_box.to_dict(),
                                },
                                sort_keys=True,
                                ensure_ascii=False,
                            ).encode("utf-8")
                        ).hexdigest()[:32]
                        span = OcrSpan(
                            span_id=span_id,
                            run_id=run_id,
                            document_id=document_id.strip(),
                            text=normalized_text,
                            page_index=unit.page_index,
                            image_index=unit.image_index,
                            bounding_box=recognition.bounding_box,
                            engine=self._ocr_contract["provider_id"],  # type: ignore[index]
                            engine_version=self._ocr_contract["version"],  # type: ignore[index]
                            confidence=float(recognition.confidence),
                            rotation_degrees=unit.rotation_degrees,
                            review_state="pending",
                            reviewed_by="",
                            fact_status=FACT_STATUS_DRAFT_ONLY,
                            low_confidence_threshold=float(
                                selected_options.low_confidence_threshold
                            ),
                            created_at=created_at,
                        )
                        span.validate()
                        ocr_spans.append(span)

        if extraction.images and selected_options.enable_visual_analysis:
            if self.visual_analyzer is None:
                warnings.append("visual analysis was requested but no analyzer is configured")
            elif visual_external and authorization is None:
                warnings.append(
                    "external visual analysis was skipped because no exact active user authorization was found"
                )
            else:
                analysis_inputs: list[
                    tuple[_ImageUnit, Image.Image, BoundingBox | None]
                ] = []
                if selected_options.visual_selections:
                    units_by_locator = {
                        (unit.page_index, unit.image_index): unit
                        for unit in extraction.images
                    }
                    for selection in selected_options.visual_selections:
                        unit = units_by_locator.get(
                            (selection.page_index, selection.image_index)
                        )
                        if unit is None:
                            raise ValueError(
                                "one or more selected visual regions do not exist in the document"
                            )
                        box = selection.bounding_box
                        if (
                            box.image_width != unit.image.width
                            or box.image_height != unit.image.height
                        ):
                            raise ValueError(
                                "selected visual region dimensions no longer match the source image"
                            )
                        left = int(box.x)
                        top = int(box.y)
                        right = left + int(box.width)
                        bottom = top + int(box.height)
                        cropped = unit.image.crop((left, top, right, bottom))
                        cropped.load()
                        if cropped.width < 1 or cropped.height < 1:
                            raise ValueError("selected visual region is empty")
                        analysis_inputs.append((unit, cropped, box))
                else:
                    analysis_inputs.extend(
                        (unit, unit.image.copy(), None)
                        for unit in extraction.images
                    )
                for unit, analyzer_image, selected_box in analysis_inputs:
                    context = ImageAnalysisContext(
                        document_id=document_id.strip(),
                        detected_mime=detected_mime,
                        source_kind=unit.source_kind,
                        page_index=unit.page_index,
                        image_index=unit.image_index,
                        rotation_degrees=unit.rotation_degrees,
                        width=analyzer_image.width,
                        height=analyzer_image.height,
                    )
                    provider_calls["visual"] += 1
                    recognitions = list(
                        self.visual_analyzer.analyze(analyzer_image, context=context)
                    )
                    if len(recognitions) > MAX_VISUAL_DRAFTS_PER_IMAGE:
                        raise ValueError("visual analyzer returned too many drafts for one image")
                    for recognition_index, recognition in enumerate(recognitions, start=1):
                        if not isinstance(recognition, VisualRecognition):
                            raise ValueError("visual analyzer returned an invalid recognition")
                        recognition.validate()
                        recognized_box = recognition.bounding_box
                        if recognized_box is not None and (
                            recognized_box.image_width != analyzer_image.width
                            or recognized_box.image_height != analyzer_image.height
                        ):
                            raise ValueError(
                                "visual bounding box dimensions do not match the analyzed region"
                            )
                        if selected_box is not None:
                            if recognized_box is None:
                                persisted_box = selected_box
                            else:
                                persisted_box = BoundingBox(
                                    x=float(selected_box.x) + float(recognized_box.x),
                                    y=float(selected_box.y) + float(recognized_box.y),
                                    width=float(recognized_box.width),
                                    height=float(recognized_box.height),
                                    image_width=selected_box.image_width,
                                    image_height=selected_box.image_height,
                                )
                                persisted_box.validate()
                        else:
                            persisted_box = recognized_box
                        summary = recognition.summary.strip()
                        draft_id = "multimodal_visual_" + sha256(
                            json.dumps(
                                {
                                    "run_id": run_id,
                                    "page": unit.page_index,
                                    "image": unit.image_index,
                                    "index": recognition_index,
                                    "summary": summary,
                                    "box": (
                                        persisted_box.to_dict()
                                        if persisted_box
                                        else None
                                    ),
                                },
                                sort_keys=True,
                                ensure_ascii=False,
                            ).encode("utf-8")
                        ).hexdigest()[:32]
                        draft = VisualInferenceDraft(
                            draft_id=draft_id,
                            run_id=run_id,
                            document_id=document_id.strip(),
                            summary=summary,
                            page_index=unit.page_index,
                            image_index=unit.image_index,
                            bounding_box=persisted_box,
                            analyzer=self._visual_contract["provider_id"],  # type: ignore[index]
                            analyzer_version=self._visual_contract["version"],  # type: ignore[index]
                            confidence=float(recognition.confidence),
                            external_analyzer=visual_external,
                            authorization_id=(
                                authorization.authorization_id if authorization else ""
                            ),
                            review_state="pending",
                            claim_type="model_inference_draft",
                            fact_status=FACT_STATUS_DRAFT_ONLY,
                            created_at=created_at,
                        )
                        draft.validate()
                        visual_drafts.append(draft)

        requires_ocr_without_results = extraction.requires_ocr and not ocr_spans
        if requires_ocr_without_results:
            status = "ocr_required" if not structure_segments else "partial"
        elif warnings and extraction.requires_ocr:
            status = "partial"
        else:
            status = "completed"
        artifact_fingerprint = semantic_fingerprint(
            {
                "segments": [item.fingerprint() for item in structure_segments],
                "ocr_spans": [item.fingerprint() for item in ocr_spans],
                "visual_drafts": [item.fingerprint() for item in visual_drafts],
            }
        )
        run = MultimodalIngestionRun(
            run_id=run_id,
            document_id=document_id.strip(),
            input_fingerprint=input_fingerprint,
            artifact_fingerprint=artifact_fingerprint,
            file_sha256=file_sha256,
            detected_mime=detected_mime,
            file_suffix=suffix,
            byte_size=len(content),
            extractor_version=MULTIMODAL_EXTRACTOR_VERSION,
            status=status,
            options=safe_options,
            warnings=warnings,
            structure_segment_count=len(structure_segments),
            ocr_span_count=len(ocr_spans),
            visual_draft_count=len(visual_drafts),
            created_at=created_at,
        )
        bundle = MultimodalIngestionBundle(
            run=run,
            structure_segments=structure_segments,
            ocr_spans=tuple(ocr_spans),
            visual_drafts=tuple(visual_drafts),
        )
        bundle.validate()
        saved, created = self.repository.save_bundle(bundle, actor=actor.strip())
        if visual_external and selected_options.enable_visual_analysis and authorization is None:
            self.repository.append_audit_event(
                document_id=document_id.strip(),
                event_type="external_visual_analysis_blocked",
                target_id=run_id,
                actor=actor.strip(),
                payload={
                    "analyzer": self._visual_contract["provider_id"],  # type: ignore[index]
                    "reason": "missing_or_inactive_exact_authorization",
                    "provider_calls": 0,
                },
            )
        elif visual_external and provider_calls["visual"]:
            self.repository.append_audit_event(
                document_id=document_id.strip(),
                event_type="external_visual_analysis_called",
                target_id=run_id,
                actor=actor.strip(),
                payload={
                    "analyzer": self._visual_contract["provider_id"],  # type: ignore[index]
                    "authorization_id": authorization.authorization_id,  # type: ignore[union-attr]
                    "image_call_count": provider_calls["visual"],
                    "selected_region_count": len(selected_options.visual_selections),
                    "selection_fingerprints": [
                        semantic_fingerprint(selection.to_dict())
                        for selection in selected_options.visual_selections
                    ],
                },
            )
        return MultimodalIngestionResult(
            bundle=saved,
            created=created,
            provider_calls=provider_calls,
        )


__all__ = [
    "ImageAnalysisContext",
    "LocalLegacyDocConverter",
    "LocalOcrProvider",
    "LocalPdfRasterizer",
    "MAX_ARCHIVE_COMPRESSION_RATIO",
    "MAX_IMAGE_FRAMES",
    "MAX_IMAGE_PIXELS_PER_FRAME",
    "MAX_INPUT_BYTES",
    "MULTIMODAL_EXTRACTOR_VERSION",
    "MultimodalIngestionOptions",
    "MultimodalIngestionResult",
    "OcrRecognition",
    "RasterizedPage",
    "SourceDocumentMultimodalIngestionService",
    "VisualAnalysisSelection",
    "VisualAnalyzer",
    "VisualRecognition",
    "detect_content_mime",
]
