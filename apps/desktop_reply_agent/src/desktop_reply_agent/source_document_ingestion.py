from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path, PurePosixPath
import re
from typing import Any, Iterable
from uuid import uuid4
from xml.etree import ElementTree
from zipfile import BadZipFile, ZipFile

from .source_document_models import SourceDocument, SourceDocumentSegment
from .source_document_repository import SourceDocumentRepository


MAX_DOCUMENT_BYTES = 20 * 1024 * 1024
MAX_EXTRACTED_CHARACTERS = 120_000
MAX_DOCUMENT_SEGMENTS = 2_000
MAX_SEGMENT_CHARACTERS = 4_000
MAX_PDF_PAGES = 500
MAX_DOCX_ARCHIVE_ENTRIES = 2_000
MAX_DOCX_UNCOMPRESSED_BYTES = 64 * 1024 * 1024
MAX_DOCX_ENTRY_BYTES = 32 * 1024 * 1024
MAX_DOCX_COMPRESSION_RATIO = 200
SUPPORTED_DOCUMENT_SUFFIXES = frozenset({".txt", ".md", ".json", ".docx", ".pdf"})
EXTRACTOR_VERSION = "source_document_extractor_v2"


_WORD_NAMESPACE = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_W = f"{{{_WORD_NAMESPACE}}}"


@dataclass(frozen=True, slots=True)
class _ExtractedSegment:
    text: str
    locator: dict[str, Any]
    heading: str = ""


@dataclass(frozen=True, slots=True)
class _ExtractionResult:
    segments: tuple[_ExtractedSegment, ...]
    method: str
    status: str = "extracted"
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class SourceDocumentImportResult:
    document: SourceDocument
    segments: tuple[SourceDocumentSegment, ...]
    created: bool

    def to_dict(self, *, include_private_path: bool = False) -> dict[str, Any]:
        return {
            "document": self.document.to_dict(
                include_private_path=include_private_path
            ),
            "segments": [segment.to_dict() for segment in self.segments],
            "created": self.created,
        }


def _validated_path(path: Path) -> Path:
    resolved = path.expanduser().resolve()
    if not resolved.is_file():
        raise ValueError("资料文件不存在")
    suffix = resolved.suffix.casefold()
    if suffix not in SUPPORTED_DOCUMENT_SUFFIXES:
        raise ValueError("仅支持 TXT、Markdown、JSON、DOCX 和 PDF 文件")
    byte_size = resolved.stat().st_size
    if byte_size < 1:
        raise ValueError("资料文件不能为空")
    if byte_size > MAX_DOCUMENT_BYTES:
        raise ValueError("资料文件不能超过 20MB")
    return resolved


def _unicode_scalar_text(text: str) -> str:
    """Return text that is safe for UTF-8, SQLite, and JSON persistence.

    Some PDF font maps expose UTF-16 code units instead of Unicode scalar
    values.  Preserve valid surrogate pairs as their intended supplementary
    character and replace only unpaired surrogates, whose original character
    cannot be recovered safely.
    """

    if not any("\ud800" <= character <= "\udfff" for character in text):
        return text

    result: list[str] = []
    index = 0
    while index < len(text):
        code_point = ord(text[index])
        if 0xD800 <= code_point <= 0xDBFF and index + 1 < len(text):
            low_surrogate = ord(text[index + 1])
            if 0xDC00 <= low_surrogate <= 0xDFFF:
                scalar = (
                    0x10000
                    + ((code_point - 0xD800) << 10)
                    + (low_surrogate - 0xDC00)
                )
                result.append(chr(scalar))
                index += 2
                continue
        if 0xD800 <= code_point <= 0xDFFF:
            result.append("\ufffd")
        else:
            result.append(text[index])
        index += 1
    return "".join(result)


def _unicode_scalar_json(value: Any) -> Any:
    """Sanitize strings nested in a segment locator before JSON encoding."""

    if isinstance(value, str):
        return _unicode_scalar_text(value)
    if isinstance(value, dict):
        return {
            _unicode_scalar_text(str(key)): _unicode_scalar_json(item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_unicode_scalar_json(item) for item in value]
    if isinstance(value, tuple):
        return tuple(_unicode_scalar_json(item) for item in value)
    return value


def _normalized_text(text: str) -> str:
    return (
        _unicode_scalar_text(text)
        .replace("\x00", "")
        .replace("\r\n", "\n")
        .replace("\r", "\n")
        .strip()
    )


def _read_utf8_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError("文本资料必须使用 UTF-8 编码") from exc


def _split_segment(segment: _ExtractedSegment) -> Iterable[_ExtractedSegment]:
    text = _normalized_text(segment.text)
    if not text:
        return
    locator = _unicode_scalar_json(segment.locator)
    heading = _unicode_scalar_text(segment.heading)
    if len(text) <= MAX_SEGMENT_CHARACTERS:
        yield _ExtractedSegment(text=text, locator=dict(locator), heading=heading)
        return

    start = 0
    part = 1
    while start < len(text):
        hard_end = min(start + MAX_SEGMENT_CHARACTERS, len(text))
        end = hard_end
        if hard_end < len(text):
            candidates = [
                text.rfind(marker, start, hard_end)
                for marker in ("\n", "。", "；", ";", "，", ",", " ")
            ]
            boundary = max(candidates)
            if boundary >= start + MAX_SEGMENT_CHARACTERS // 2:
                end = boundary + 1
        piece = text[start:end].strip()
        if piece:
            part_locator = dict(locator)
            part_locator.update(
                {
                    "part": part,
                    "character_start": start,
                    "character_end": end,
                }
            )
            yield _ExtractedSegment(
                text=piece,
                locator=part_locator,
                heading=heading,
            )
            part += 1
        start = end


def _finalize_segments(
    document_id: str,
    raw_segments: Iterable[_ExtractedSegment],
) -> list[SourceDocumentSegment]:
    flattened: list[_ExtractedSegment] = []
    characters = 0
    for raw_segment in raw_segments:
        for segment in _split_segment(raw_segment):
            characters += len(segment.text)
            if characters > MAX_EXTRACTED_CHARACTERS:
                raise ValueError("资料文件提取文字不能超过 12 万字符")
            flattened.append(segment)
            if len(flattened) > MAX_DOCUMENT_SEGMENTS:
                raise ValueError("资料文件分段不能超过 2000 段")

    result: list[SourceDocumentSegment] = []
    for ordinal, segment in enumerate(flattened, start=1):
        text_hash = sha256(segment.text.encode("utf-8")).hexdigest()
        segment_id = "source_segment_" + sha256(
            f"{document_id}:{ordinal}:{text_hash}".encode("utf-8")
        ).hexdigest()[:32]
        built = SourceDocumentSegment(
            segment_id=segment_id,
            document_id=document_id,
            ordinal=ordinal,
            locator=segment.locator,
            text=segment.text,
            heading=segment.heading,
        ).with_hashes()
        built.validate()
        result.append(built)
    return result


def _text_segments(text: str, *, kind: str) -> list[_ExtractedSegment]:
    lines = text.splitlines()
    segments: list[_ExtractedSegment] = []
    current: list[str] = []
    start_line = 1
    heading = ""

    def flush(end_line: int) -> None:
        nonlocal current
        content = "\n".join(current).strip()
        if content:
            segments.append(
                _ExtractedSegment(
                    text=content,
                    locator={
                        "kind": f"{kind}_lines",
                        "line_start": start_line,
                        "line_end": end_line,
                    },
                    heading=heading,
                )
            )
        current = []

    for line_number, line in enumerate(lines, start=1):
        stripped = line.strip()
        if not stripped:
            flush(line_number - 1)
            start_line = line_number + 1
            continue
        if not current:
            start_line = line_number
        current.append(line)
        if kind == "markdown" and re.match(r"^#{1,6}\s+\S", stripped):
            heading = re.sub(r"^#{1,6}\s+", "", stripped).strip()
    flush(len(lines))
    return segments


def _json_pointer_token(value: object) -> str:
    return str(value).replace("~", "~0").replace("/", "~1")


def _json_segments(text: str) -> list[_ExtractedSegment]:
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError("JSON 资料格式无效") from exc

    if isinstance(payload, dict) and payload:
        result: list[_ExtractedSegment] = []
        for key, value in payload.items():
            rendered = json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True)
            result.append(
                _ExtractedSegment(
                    text=f"{key}: {rendered}",
                    locator={
                        "kind": "json_pointer",
                        "pointer": f"/{_json_pointer_token(key)}",
                    },
                    heading=str(key)[:500],
                )
            )
        return result
    return [
        _ExtractedSegment(
            text=json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True),
            locator={"kind": "json_pointer", "pointer": ""},
        )
    ]


def _safe_docx_xml(path: Path) -> bytes:
    try:
        with ZipFile(path) as archive:
            entries = archive.infolist()
            if len(entries) > MAX_DOCX_ARCHIVE_ENTRIES:
                raise ValueError("DOCX 压缩包条目过多")
            total_uncompressed = 0
            for entry in entries:
                name = entry.filename.replace("\\", "/")
                pure_name = PurePosixPath(name)
                if pure_name.is_absolute() or ".." in pure_name.parts:
                    raise ValueError("DOCX 包含不安全的压缩路径")
                if entry.flag_bits & 0x1:
                    raise ValueError("不支持加密的 DOCX 文件")
                if entry.file_size > MAX_DOCX_ENTRY_BYTES:
                    raise ValueError("DOCX 单个压缩条目过大")
                total_uncompressed += entry.file_size
                if total_uncompressed > MAX_DOCX_UNCOMPRESSED_BYTES:
                    raise ValueError("DOCX 解压后内容过大")
                if (
                    entry.file_size > 1_000_000
                    and entry.compress_size > 0
                    and entry.file_size / entry.compress_size > MAX_DOCX_COMPRESSION_RATIO
                ):
                    raise ValueError("DOCX 压缩比异常，已拒绝解析")
            try:
                xml = archive.read("word/document.xml")
            except KeyError as exc:
                raise ValueError("DOCX 缺少主文档内容") from exc
    except BadZipFile as exc:
        raise ValueError("DOCX 文件结构无效或已损坏") from exc
    if b"<!DOCTYPE" in xml.upper() or b"<!ENTITY" in xml.upper():
        raise ValueError("DOCX XML 包含不允许的实体声明")
    return xml


def _word_text(node: ElementTree.Element) -> str:
    paragraphs: list[str] = []
    for paragraph in node.iter(f"{_W}p"):
        text = "".join(
            item.text or "" for item in paragraph.iter(f"{_W}t")
        ).strip()
        if text:
            paragraphs.append(text)
    return " / ".join(paragraphs)


def _docx_segments(path: Path) -> list[_ExtractedSegment]:
    xml = _safe_docx_xml(path)
    try:
        root = ElementTree.fromstring(xml)
    except ElementTree.ParseError as exc:
        raise ValueError("DOCX 主文档 XML 无效") from exc
    body = root.find(f"{_W}body")
    if body is None:
        raise ValueError("DOCX 缺少正文结构")

    result: list[_ExtractedSegment] = []
    paragraph_index = 0
    table_index = 0
    current_heading = ""
    for child in list(body):
        if child.tag == f"{_W}p":
            paragraph_index += 1
            text = _word_text(child)
            if not text:
                continue
            style = child.find(f"{_W}pPr/{_W}pStyle")
            style_name = style.get(f"{_W}val", "") if style is not None else ""
            if style_name.casefold().startswith("heading") or style_name.startswith("标题"):
                current_heading = text[:500]
            result.append(
                _ExtractedSegment(
                    text=text,
                    locator={
                        "kind": "docx_paragraph",
                        "paragraph": paragraph_index,
                    },
                    heading=current_heading,
                )
            )
        elif child.tag == f"{_W}tbl":
            table_index += 1
            rows = child.findall(f"{_W}tr")
            for row_index, row in enumerate(rows, start=1):
                cells = [
                    _word_text(cell).strip()
                    for cell in row.findall(f"{_W}tc")
                ]
                if not any(cells):
                    continue
                result.append(
                    _ExtractedSegment(
                        text=" | ".join(cells),
                        locator={
                            "kind": "docx_table_row",
                            "table": table_index,
                            "row": row_index,
                            "cell_count": len(cells),
                        },
                        heading=current_heading,
                    )
                )
    if not result:
        raise ValueError("没有从 DOCX 中提取到正文文字")
    return result


def _pdf_segments(path: Path) -> _ExtractionResult:
    try:
        from pypdf import PdfReader
    except ImportError as exc:
        raise RuntimeError("缺少 PDF 解析依赖 pypdf") from exc

    try:
        reader = PdfReader(str(path))
        if reader.is_encrypted and not reader.decrypt(""):
            raise ValueError("不支持需要密码的 PDF 文件")
        if len(reader.pages) > MAX_PDF_PAGES:
            raise ValueError("PDF 页数不能超过 500 页")
        segments: list[_ExtractedSegment] = []
        blank_pages: list[int] = []
        for page_number, page in enumerate(reader.pages, start=1):
            text = _normalized_text(page.extract_text() or "")
            if not text:
                blank_pages.append(page_number)
                continue
            segments.append(
                _ExtractedSegment(
                    text=text,
                    locator={"kind": "pdf_page", "page": page_number},
                )
            )
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError("PDF 文字解析失败") from exc

    if not segments:
        return _ExtractionResult(
            segments=(),
            method="pypdf_text",
            status="ocr_required",
            warnings=("PDF 未包含可提取文字，需要人工选择 OCR；系统不会下载模型。",),
        )
    warnings: tuple[str, ...] = ()
    if blank_pages:
        page_summary = "、".join(str(value) for value in blank_pages[:20])
        suffix = "等" if len(blank_pages) > 20 else ""
        warnings = (f"PDF 第 {page_summary} 页{suffix}未提取到文字。",)
    return _ExtractionResult(
        segments=tuple(segments),
        method="pypdf_text",
        warnings=warnings,
    )


def _extract(path: Path) -> _ExtractionResult:
    suffix = path.suffix.casefold()
    if suffix == ".txt":
        text = _read_utf8_text(path)
        return _ExtractionResult(
            segments=tuple(_text_segments(text, kind="text")),
            method="utf8_text",
        )
    if suffix == ".md":
        text = _read_utf8_text(path)
        return _ExtractionResult(
            segments=tuple(_text_segments(text, kind="markdown")),
            method="utf8_markdown",
        )
    if suffix == ".json":
        text = _read_utf8_text(path)
        return _ExtractionResult(
            segments=tuple(_json_segments(text)),
            method="json_standard_library",
        )
    if suffix == ".docx":
        return _ExtractionResult(
            segments=tuple(_docx_segments(path)),
            method="docx_ooxml",
        )
    if suffix == ".pdf":
        return _pdf_segments(path)
    raise ValueError("不支持的资料文件格式")


class SourceDocumentIngestionService:
    """Import user-selected files into the immutable local document ledger.

    The service performs no OCR, network request, model call, or model download.
    Codex access is an explicit property supplied by the caller and defaults to
    disabled.
    """

    def __init__(self, repository: SourceDocumentRepository) -> None:
        self.repository = repository

    def import_document(
        self,
        path: Path,
        *,
        document_kind: str = "generic",
        owner_type: str = "none",
        owner_id: str = "",
        codex_access_granted: bool = False,
    ) -> SourceDocumentImportResult:
        resolved = _validated_path(path)
        file_bytes = resolved.read_bytes()
        if len(file_bytes) > MAX_DOCUMENT_BYTES:
            raise ValueError("资料文件不能超过 20MB")
        file_sha256 = sha256(file_bytes).hexdigest()
        extraction = _extract(resolved)
        if sha256(resolved.read_bytes()).hexdigest() != file_sha256:
            raise RuntimeError("资料文件在提取期间发生变化，请重新导入")
        document_id = f"source_document_{uuid4().hex}"
        segments = _finalize_segments(document_id, extraction.segments)
        if extraction.status == "extracted" and not segments:
            raise ValueError("没有从资料文件中提取到文字")

        joined_text = "\n".join(segment.text for segment in segments)
        text_sha256 = sha256(joined_text.encode("utf-8")).hexdigest() if segments else ""
        document = SourceDocument(
            document_id=document_id,
            document_kind=document_kind,
            owner_type=owner_type,
            owner_id=owner_id,
            display_name=resolved.name,
            file_suffix=resolved.suffix.casefold(),
            source_path=str(resolved),
            file_sha256=file_sha256,
            text_sha256=text_sha256,
            byte_size=len(file_bytes),
            extracted_characters=sum(segment.character_count for segment in segments),
            segment_count=len(segments),
            extraction_method=extraction.method,
            extractor_version=EXTRACTOR_VERSION,
            extraction_status=extraction.status,
            warnings=list(extraction.warnings),
            codex_access_granted=bool(codex_access_granted),
        )
        document.validate()
        saved_document, saved_segments, created = self.repository.save_import(
            document,
            segments,
        )
        return SourceDocumentImportResult(
            document=saved_document,
            segments=tuple(saved_segments),
            created=created,
        )


def import_source_document(
    repository: SourceDocumentRepository,
    path: Path,
    **kwargs: Any,
) -> SourceDocumentImportResult:
    """Small functional entry point for adapters that do not own a service."""

    return SourceDocumentIngestionService(repository).import_document(path, **kwargs)
