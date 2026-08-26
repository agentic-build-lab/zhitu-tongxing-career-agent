from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from hashlib import sha256
import json
from typing import Any


SOURCE_DOCUMENT_KINDS = frozenset({"candidate", "offer", "generic"})
SOURCE_DOCUMENT_OWNER_TYPES = frozenset(
    {"candidate_profile", "offer_version", "none"}
)
SOURCE_DOCUMENT_STATUSES = frozenset({"extracted", "ocr_required"})
DOCUMENT_ANALYSIS_KINDS = frozenset(
    {"candidate_evidence", "offer_terms", "generic_summary"}
)
DOCUMENT_ANALYSIS_STATUSES = frozenset({"processing", "completed", "failed"})
SOURCE_DOCUMENT_FILE_SUFFIXES = frozenset(
    {
        ".txt",
        ".md",
        ".json",
        ".docx",
        ".pdf",
        ".png",
        ".jpg",
        ".jpeg",
        ".webp",
        ".bmp",
        ".tif",
        ".tiff",
        ".csv",
        ".xlsx",
        ".pptx",
        ".html",
        ".htm",
        ".rtf",
        ".odt",
        ".doc",
    }
)
MAX_SOURCE_DOCUMENT_BYTES = 40 * 1024 * 1024
MAX_SOURCE_DOCUMENT_CHARACTERS = 240_000
MAX_SOURCE_DOCUMENT_SEGMENTS = 10_000
MAX_SOURCE_DOCUMENT_SEGMENT_CHARACTERS = 8_000


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def semantic_fingerprint(payload: object) -> str:
    material = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return sha256(material.encode("utf-8")).hexdigest()


def _require_identifier(value: str, label: str) -> None:
    normalized = value.strip()
    if not normalized or len(normalized) > 160:
        raise ValueError(f"{label}不能为空且不能超过160个字符")


def _require_sha256(value: str, label: str, *, allow_empty: bool = False) -> None:
    normalized = value.strip().casefold()
    if allow_empty and not normalized:
        return
    if len(normalized) != 64 or any(character not in "0123456789abcdef" for character in normalized):
        raise ValueError(f"{label}必须是64位SHA-256")


@dataclass(frozen=True, slots=True)
class SourceDocument:
    document_id: str
    document_kind: str
    owner_type: str
    owner_id: str
    display_name: str
    file_suffix: str
    source_path: str
    file_sha256: str
    text_sha256: str
    byte_size: int
    extracted_characters: int
    segment_count: int
    extraction_method: str
    extractor_version: str
    extraction_status: str
    warnings: list[str] = field(default_factory=list)
    codex_access_granted: bool = False
    created_at: str = field(default_factory=utc_now_iso)
    updated_at: str = field(default_factory=utc_now_iso)

    def validate(self) -> None:
        _require_identifier(self.document_id, "资料文档标识")
        if self.document_kind not in SOURCE_DOCUMENT_KINDS:
            raise ValueError("资料文档用途无效")
        if self.owner_type not in SOURCE_DOCUMENT_OWNER_TYPES:
            raise ValueError("资料文档归属类型无效")
        if self.owner_type == "none":
            if self.owner_id.strip():
                raise ValueError("无归属资料不能携带归属标识")
        else:
            _require_identifier(self.owner_id, "资料文档归属标识")
        if not self.display_name.strip() or len(self.display_name.strip()) > 260:
            raise ValueError("资料文档显示名不能为空且不能超过260个字符")
        if self.file_suffix not in SOURCE_DOCUMENT_FILE_SUFFIXES:
            raise ValueError("资料文档格式无效")
        if not self.source_path.strip():
            raise ValueError("资料文档本地路径不能为空")
        _require_sha256(self.file_sha256, "资料文件指纹")
        _require_sha256(
            self.text_sha256,
            "提取文字指纹",
            allow_empty=self.extraction_status == "ocr_required",
        )
        if not 0 <= self.byte_size <= MAX_SOURCE_DOCUMENT_BYTES:
            raise ValueError("资料文档大小无效")
        if not 0 <= self.extracted_characters <= MAX_SOURCE_DOCUMENT_CHARACTERS:
            raise ValueError("资料文档提取字符数无效")
        if not 0 <= self.segment_count <= MAX_SOURCE_DOCUMENT_SEGMENTS:
            raise ValueError("资料文档分段数量无效")
        if self.extraction_status not in SOURCE_DOCUMENT_STATUSES:
            raise ValueError("资料文档提取状态无效")
        if self.extraction_status == "extracted" and (
            not self.text_sha256.strip() or self.segment_count < 1
        ):
            raise ValueError("已提取资料必须包含文字指纹和至少一个片段")
        if self.extraction_status == "ocr_required" and (
            self.extracted_characters or self.segment_count
        ):
            raise ValueError("待OCR资料不能伪装成已提取文字")
        if not self.extraction_method.strip() or not self.extractor_version.strip():
            raise ValueError("资料文档必须记录提取方法与版本")
        if len(self.warnings) > 30 or any(len(str(item)) > 1000 for item in self.warnings):
            raise ValueError("资料文档警告数量或长度超限")

    def to_dict(self, *, include_private_path: bool = True) -> dict[str, Any]:
        self.validate()
        payload = asdict(self)
        if not include_private_path:
            payload.pop("source_path", None)
        return payload

    @property
    def content_fingerprint(self) -> str:
        self.validate()
        return semantic_fingerprint(
            {
                "documentId": self.document_id,
                "fileSha256": self.file_sha256,
                "textSha256": self.text_sha256,
                "extractorVersion": self.extractor_version,
                "status": self.extraction_status,
                "segmentCount": self.segment_count,
            }
        )


@dataclass(frozen=True, slots=True)
class SourceDocumentSegment:
    segment_id: str
    document_id: str
    ordinal: int
    locator: dict[str, Any]
    text: str
    text_sha256: str = ""
    heading: str = ""
    character_count: int = 0
    token_estimate: int = 0
    created_at: str = field(default_factory=utc_now_iso)

    def with_hashes(self) -> "SourceDocumentSegment":
        normalized = self.text.strip()
        digest = sha256(normalized.encode("utf-8")).hexdigest()
        return SourceDocumentSegment(
            segment_id=self.segment_id,
            document_id=self.document_id,
            ordinal=self.ordinal,
            locator=dict(self.locator),
            text=normalized,
            text_sha256=digest,
            heading=self.heading.strip(),
            character_count=len(normalized),
            # Chinese tokenization varies by provider.  One token per character
            # is deliberately conservative and the hard character budget remains
            # the authoritative limit.
            token_estimate=max(1, len(normalized)),
            created_at=self.created_at,
        )

    def validate(self) -> None:
        _require_identifier(self.segment_id, "资料片段标识")
        _require_identifier(self.document_id, "资料文档标识")
        if not 1 <= self.ordinal <= MAX_SOURCE_DOCUMENT_SEGMENTS:
            raise ValueError("资料片段序号无效")
        if not isinstance(self.locator, dict) or not str(self.locator.get("kind", "")).strip():
            raise ValueError("资料片段必须包含结构化定位")
        normalized = self.text.strip()
        if not normalized or len(normalized) > MAX_SOURCE_DOCUMENT_SEGMENT_CHARACTERS:
            raise ValueError("资料片段不能为空且不能超过8000字符")
        expected = sha256(normalized.encode("utf-8")).hexdigest()
        if self.text_sha256 != expected:
            raise ValueError("资料片段文字指纹不一致")
        if self.character_count != len(normalized):
            raise ValueError("资料片段字符数不一致")
        if self.token_estimate < 1:
            raise ValueError("资料片段Token估算无效")
        if len(self.heading.strip()) > 500:
            raise ValueError("资料片段标题过长")

    def to_dict(self) -> dict[str, Any]:
        self.validate()
        return asdict(self)


@dataclass(frozen=True, slots=True)
class DocumentAnalysisRun:
    analysis_run_id: str
    document_id: str
    analysis_kind: str
    provider: str
    model: str
    input_fingerprint: str
    output_fingerprint: str
    used_segment_ids: list[str]
    result: dict[str, Any]
    status: str = "completed"
    created_at: str = field(default_factory=utc_now_iso)
    updated_at: str = field(default_factory=utc_now_iso)

    def validate(self) -> None:
        _require_identifier(self.analysis_run_id, "文档分析记录标识")
        _require_identifier(self.document_id, "资料文档标识")
        if self.analysis_kind not in DOCUMENT_ANALYSIS_KINDS:
            raise ValueError("文档分析类型无效")
        if not self.provider.strip() or len(self.provider) > 80:
            raise ValueError("文档分析供应商无效")
        if not self.model.strip() or len(self.model) > 160:
            raise ValueError("文档分析模型无效")
        _require_sha256(self.input_fingerprint, "文档分析输入指纹")
        _require_sha256(self.output_fingerprint, "文档分析输出指纹")
        if self.status not in DOCUMENT_ANALYSIS_STATUSES:
            raise ValueError("文档分析状态无效")
        if not isinstance(self.result, dict):
            raise ValueError("文档分析结果必须是JSON对象")
        if not self.used_segment_ids or len(self.used_segment_ids) > 100:
            raise ValueError("文档分析必须绑定1到100个资料片段")
        if len(set(self.used_segment_ids)) != len(self.used_segment_ids):
            raise ValueError("文档分析片段不能重复")

    def to_dict(self) -> dict[str, Any]:
        self.validate()
        return asdict(self)
