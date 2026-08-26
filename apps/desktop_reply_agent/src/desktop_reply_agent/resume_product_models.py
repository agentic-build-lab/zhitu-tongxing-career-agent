from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from hashlib import sha256
import json
import re
from typing import Any, Mapping


RESUME_PRESENTATION_MODES = frozenset({"ats", "human_reading"})
RESUME_PRESENTATION_STATUSES = frozenset({"draft", "approved"})
RESUME_PRESENTATION_DENSITIES = frozenset({"comfortable", "compact"})
RESUME_RENDER_ARTIFACT_KINDS = frozenset({"web", "docx", "pdf"})
RESUME_RENDER_ARTIFACT_STATES = frozenset({"review", "formal"})
RESUME_AI_PROVIDERS = frozenset({"deepseek", "zhipu", "codex"})
RESUME_PROPOSAL_STATUSES = frozenset(
    {"pending", "ready_to_apply", "applied"}
)
RESUME_PROPOSAL_OPERATIONS = frozenset(
    {"reorder", "hide", "rewrite", "add"}
)
RESUME_PROPOSAL_DECISIONS = frozenset(
    {"pending", "accepted", "rejected"}
)
RESUME_PROPOSAL_EVENT_ACTIONS = frozenset(
    {"created", "block_decided", "ready_to_apply", "applied"}
)
RESUME_PRODUCT_ACTORS = frozenset(
    {"system", "renderer", "user", "deepseek", "zhipu", "codex"}
)
RESUME_SECTION_KINDS_V18 = frozenset(
    {
        "identity",
        "summary",
        "education",
        "skills",
        "project",
        "research",
        "work",
        "certificate",
        "links",
        "other",
    }
)

_IDENTIFIER_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,159}$")
_MODEL_NAME_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:/-]{0,199}$")
_TEMPLATE_PATTERN = re.compile(r"^[a-z][a-z0-9_]{2,63}$")
_SHA256_PATTERN = re.compile(r"^[0-9a-f]{64}$")
_HEX_COLOR_PATTERN = re.compile(r"^#[0-9a-f]{6}$")
_PRIVATE_LOCATOR_PATTERN = re.compile(
    r"(?i)(?:[a-z]:[\\/]|\\\\[^\\\s]+[\\/]|"
    r"(?<![a-z0-9_])(?:file|local):/{0,2}|"
    r"/(?:home|users|private|tmp|var|etc)/|"
    r"(?:token|api[_-]?key|secret|password)\s*[:=]\s*[^\s&]+)"
)
_SENSITIVE_KEY_PATTERN = re.compile(
    r"(?i)^(?:api[_-]?key|access[_-]?token|refresh[_-]?token|token|secret|"
    r"password|authorization|cookie|session[_-]?(?:id|token))$"
)
_RESUME_BLOCK_FIELDS = frozenset(
    {"blockId", "sectionKind", "title", "text", "factRefs", "visible"}
)
_FORBIDDEN_CANDIDATE_FACT_PREFIXES = (
    "jd:",
    "job_requirement:",
    "requirement:",
    "research:",
    "local_contact:",
)


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def canonical_json(payload: object) -> str:
    return json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def semantic_fingerprint(payload: object) -> str:
    return sha256(canonical_json(payload).encode("utf-8")).hexdigest()


def _require_identifier(value: str, label: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{label}必须是字符串")
    normalized = value.strip()
    if not _IDENTIFIER_PATTERN.fullmatch(normalized):
        raise ValueError(f"{label}必须是长度不超过160的安全标识")
    return normalized


def _require_sha256(value: str, label: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{label}必须是字符串")
    normalized = value.strip().casefold()
    if not _SHA256_PATTERN.fullmatch(normalized):
        raise ValueError(f"{label}必须是64位SHA-256")
    return normalized


def _require_text(
    value: str,
    label: str,
    maximum: int,
    *,
    allow_empty: bool = False,
) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{label}必须是字符串")
    normalized = value.strip()
    if (not allow_empty and not normalized) or len(normalized) > maximum:
        empty_text = "可以为空但" if allow_empty else "不能为空且"
        raise ValueError(f"{label}{empty_text}不能超过{maximum}个字符")
    if "\x00" in normalized or "\r" in normalized:
        raise ValueError(f"{label}包含不允许的控制字符")
    return normalized


def _reject_private_locator(value: object, label: str) -> None:
    if isinstance(value, str):
        if _PRIVATE_LOCATOR_PATTERN.search(value):
            raise ValueError(f"{label} must not contain a private path or credential")
        return
    if isinstance(value, Mapping):
        for key, item in value.items():
            if isinstance(key, str) and _SENSITIVE_KEY_PATTERN.fullmatch(
                key.strip()
            ):
                raise ValueError(f"{label} must not contain credential fields")
            _reject_private_locator(item, f"{label}.{key}")
        return
    if isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            _reject_private_locator(item, f"{label}[{index}]")


def _strict_payload(
    payload: Mapping[str, Any],
    *,
    allowed: set[str] | frozenset[str],
    required: set[str] | frozenset[str],
    label: str,
) -> None:
    if not isinstance(payload, Mapping):
        raise ValueError(f"{label}必须是JSON对象")
    unknown = set(payload) - set(allowed)
    if unknown:
        raise ValueError(f"{label}包含未知字段：" + "、".join(sorted(unknown)))
    missing = set(required) - set(payload)
    if missing:
        raise ValueError(f"{label}缺少字段：" + "、".join(sorted(missing)))


def _validated_references(
    values: object,
    label: str,
    *,
    maximum_items: int = 200,
    require_nonempty: bool = False,
) -> list[str]:
    if not isinstance(values, list) or len(values) > maximum_items:
        raise ValueError(f"{label}必须是数量不超过{maximum_items}的字符串列表")
    result: list[str] = []
    for raw in values:
        if not isinstance(raw, str):
            raise ValueError(f"{label}必须是字符串列表")
        normalized = _require_identifier(raw, label)
        if normalized in result:
            raise ValueError(f"{label}不能包含重复值")
        result.append(normalized)
    if require_nonempty and not result:
        raise ValueError(f"{label}不能为空")
    return result


def normalize_resume_block(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Validate the public, fact-bounded block shape stored in proposal rows."""

    _strict_payload(
        payload,
        allowed=_RESUME_BLOCK_FIELDS,
        required=_RESUME_BLOCK_FIELDS,
        label="简历提案内容块",
    )
    for field_name in ("blockId", "sectionKind", "title", "text"):
        if not isinstance(payload[field_name], str):
            raise ValueError(f"简历提案内容块{field_name}必须是字符串")
    block_id = _require_identifier(payload["blockId"], "内容块标识")
    section_kind = payload["sectionKind"].strip()
    if section_kind not in RESUME_SECTION_KINDS_V18:
        raise ValueError("简历提案内容块章节无效")
    title = _require_text(
        payload["title"],
        "内容块标题",
        200,
        allow_empty=True,
    )
    text = _require_text(payload["text"], "内容块正文", 6000)
    _reject_private_locator(title, "resume proposal block title")
    _reject_private_locator(text, "resume proposal block text")
    if not isinstance(payload["visible"], bool):
        raise ValueError("简历提案内容块visible必须是布尔值")
    fact_refs = _validated_references(
        payload["factRefs"],
        "内容块事实引用",
        maximum_items=100,
        require_nonempty=payload["visible"],
    )
    return {
        "blockId": block_id,
        "sectionKind": section_kind,
        "title": title,
        "text": text,
        "factRefs": fact_refs,
        "visible": payload["visible"],
    }


def public_resume_block(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Project a stored ResumeContent block to the strict proposal block shape."""

    aliases = {
        "blockId": payload.get("blockId", payload.get("block_id", "")),
        "sectionKind": payload.get(
            "sectionKind", payload.get("section_kind", "other")
        ),
        "title": payload.get("title", ""),
        "text": payload.get("text", payload.get("body", "")),
        "factRefs": payload.get("factRefs", payload.get("fact_refs", [])),
        "visible": payload.get("visible", True),
    }
    return normalize_resume_block(aliases)


@dataclass(frozen=True, slots=True)
class ResumePresentationSettings:
    mode: str
    template_id: str
    font_size_pt: float
    density: str
    theme_color: str
    photo_enabled: bool = False

    def validate(self) -> None:
        if self.mode not in RESUME_PRESENTATION_MODES:
            raise ValueError("简历展示模式必须是ats或human_reading")
        if not _TEMPLATE_PATTERN.fullmatch(self.template_id.strip()):
            raise ValueError("简历模板标识必须是明确的snake_case名称")
        if isinstance(self.font_size_pt, bool) or not isinstance(
            self.font_size_pt, (int, float)
        ):
            raise ValueError("简历正文字号必须是数字")
        if not 9 <= float(self.font_size_pt) <= 12:
            raise ValueError("简历正文字号必须在9到12磅之间")
        if self.density not in RESUME_PRESENTATION_DENSITIES:
            raise ValueError("简历密度设置无效")
        if not _HEX_COLOR_PATTERN.fullmatch(self.theme_color.strip().casefold()):
            raise ValueError("简历主题色必须是六位十六进制颜色")
        if not isinstance(self.photo_enabled, bool):
            raise ValueError("简历照片开关必须是布尔值")
        if self.mode == "ats" and self.photo_enabled:
            raise ValueError("ATS展示模式禁止照片")

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "ResumePresentationSettings":
        allowed = {
            "mode",
            "templateId",
            "fontSizePt",
            "density",
            "themeColor",
            "photoEnabled",
        }
        required = {
            "mode",
            "templateId",
            "fontSizePt",
            "density",
            "themeColor",
        }
        _strict_payload(
            payload,
            allowed=allowed,
            required=required,
            label="简历展示设置",
        )
        if isinstance(payload["fontSizePt"], bool) or not isinstance(
            payload["fontSizePt"], (int, float)
        ):
            raise ValueError("简历正文字号必须是数字")
        if "photoEnabled" in payload and not isinstance(
            payload["photoEnabled"], bool
        ):
            raise ValueError("简历照片开关必须是布尔值")
        for field_name in ("mode", "templateId", "density", "themeColor"):
            if not isinstance(payload[field_name], str):
                raise ValueError(f"简历展示设置{field_name}必须是字符串")
        settings = cls(
            mode=payload["mode"],
            template_id=payload["templateId"],
            font_size_pt=float(payload["fontSizePt"]),
            density=payload["density"],
            theme_color=payload["themeColor"].casefold(),
            photo_enabled=payload.get("photoEnabled", False),
        )
        settings.validate()
        return settings

    def settings_fingerprint(
        self,
        *,
        resume_revision_id: str,
        source_content_hash: str,
    ) -> str:
        self.validate()
        return semantic_fingerprint(
            {
                "contractVersion": "resume_presentation_settings_v18",
                "resumeRevisionId": _require_identifier(
                    resume_revision_id, "简历修订标识"
                ),
                "sourceContentHash": _require_sha256(
                    source_content_hash, "简历内容哈希"
                ),
                **self.to_dict(),
            }
        )

    def to_dict(self) -> dict[str, Any]:
        self.validate()
        return {
            "mode": self.mode,
            "templateId": self.template_id,
            "fontSizePt": float(self.font_size_pt),
            "density": self.density,
            "themeColor": self.theme_color.casefold(),
            "photoEnabled": self.photo_enabled,
        }


@dataclass(frozen=True, slots=True)
class ResumePresentation:
    presentation_id: str
    resume_revision_id: str
    resume_id: str
    source_content_hash: str
    settings: ResumePresentationSettings
    status: str
    revision: int
    render_fingerprint: str
    created_by: str
    approved_render_fingerprint: str = ""
    approved_by: str = ""
    approved_at: str = ""
    created_at: str = field(default_factory=utc_now_iso)
    updated_at: str = field(default_factory=utc_now_iso)

    def validate(self) -> None:
        _require_identifier(self.presentation_id, "简历展示标识")
        _require_identifier(self.resume_revision_id, "简历修订标识")
        _require_identifier(self.resume_id, "简历文档标识")
        _require_sha256(self.source_content_hash, "简历内容哈希")
        self.settings.validate()
        if self.status not in RESUME_PRESENTATION_STATUSES:
            raise ValueError("简历展示状态无效")
        if type(self.revision) is not int or self.revision < 1:
            raise ValueError("简历展示修订号必须大于等于1")
        _require_sha256(self.render_fingerprint, "简历展示渲染计划指纹")
        if self.created_by not in RESUME_PRODUCT_ACTORS:
            raise ValueError("简历展示创建者无效")
        if self.status == "approved":
            if (
                self.approved_by != "user"
                or not self.approved_at.strip()
                or self.approved_render_fingerprint != self.render_fingerprint
            ):
                raise ValueError("已批准简历展示必须由用户绑定当前渲染指纹")
        elif self.approved_by or self.approved_at or self.approved_render_fingerprint:
            raise ValueError("草稿简历展示不能带有批准信息")

    def to_dict(self) -> dict[str, Any]:
        self.validate()
        return {
            "presentationId": self.presentation_id,
            "resumeRevisionId": self.resume_revision_id,
            "resumeId": self.resume_id,
            "sourceContentHash": self.source_content_hash,
            "settings": self.settings.to_dict(),
            "status": self.status,
            "revision": self.revision,
            "renderFingerprint": self.render_fingerprint,
            "createdBy": self.created_by,
            "approvedRenderFingerprint": self.approved_render_fingerprint,
            "approvedBy": self.approved_by,
            "approvedAt": self.approved_at,
            "createdAt": self.created_at,
            "updatedAt": self.updated_at,
        }


@dataclass(frozen=True, slots=True)
class ResumeRenderArtifact:
    artifact_id: str
    presentation_id: str
    presentation_revision: int
    resume_revision_id: str
    resume_id: str
    mode: str
    template_id: str
    source_content_hash: str
    render_fingerprint: str
    artifact_kind: str
    artifact_state: str
    artifact_sha256: str
    text_sha256: str
    byte_size: int
    page_count: int
    ordered_block_ids: list[str]
    fact_refs: list[str]
    created_by: str = "renderer"
    metadata: dict[str, Any] = field(default_factory=dict)
    created_at: str = field(default_factory=utc_now_iso)

    def validate(self) -> None:
        for value, label in (
            (self.artifact_id, "渲染产物标识"),
            (self.presentation_id, "简历展示标识"),
            (self.resume_revision_id, "简历修订标识"),
            (self.resume_id, "简历文档标识"),
        ):
            _require_identifier(value, label)
        if type(self.presentation_revision) is not int or self.presentation_revision < 1:
            raise ValueError("渲染产物绑定的展示修订号无效")
        if self.mode not in RESUME_PRESENTATION_MODES:
            raise ValueError("渲染产物展示模式无效")
        if not _TEMPLATE_PATTERN.fullmatch(self.template_id.strip()):
            raise ValueError("渲染产物模板标识无效")
        for value, label in (
            (self.source_content_hash, "渲染产物内容哈希"),
            (self.render_fingerprint, "渲染产物渲染指纹"),
            (self.artifact_sha256, "渲染产物文件哈希"),
            (self.text_sha256, "渲染产物文本哈希"),
        ):
            _require_sha256(value, label)
        if self.artifact_kind not in RESUME_RENDER_ARTIFACT_KINDS:
            raise ValueError("渲染产物类型无效")
        if self.artifact_state not in RESUME_RENDER_ARTIFACT_STATES:
            raise ValueError("渲染产物状态无效")
        if type(self.byte_size) is not int or self.byte_size < 0:
            raise ValueError("渲染产物字节数无效")
        if type(self.page_count) is not int or self.page_count < 0:
            raise ValueError("渲染产物页数不能为负数")
        if self.artifact_kind == "pdf" and self.page_count < 1:
            raise ValueError("PDF渲染产物必须记录至少一页")
        ordered_ids = _validated_references(
            self.ordered_block_ids,
            "渲染产物内容块顺序",
            maximum_items=200,
            require_nonempty=True,
        )
        if ordered_ids != self.ordered_block_ids:
            raise ValueError("渲染产物内容块顺序必须预先规范化")
        refs = _validated_references(
            self.fact_refs,
            "渲染产物事实引用",
            maximum_items=500,
        )
        if refs != self.fact_refs:
            raise ValueError("渲染产物事实引用必须预先规范化")
        if self.created_by not in RESUME_PRODUCT_ACTORS:
            raise ValueError("渲染产物创建者无效")
        if not isinstance(self.metadata, dict):
            raise ValueError("渲染产物元数据必须是对象")
        if len(canonical_json(self.metadata)) > 16000:
            raise ValueError("渲染产物元数据过长")
        _reject_private_locator(self.metadata, "render artifact metadata")

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "ResumeRenderArtifact":
        fields = {
            "artifactId",
            "presentationId",
            "presentationRevision",
            "resumeRevisionId",
            "resumeId",
            "mode",
            "templateId",
            "sourceContentHash",
            "renderFingerprint",
            "artifactKind",
            "artifactState",
            "artifactSha256",
            "textSha256",
            "byteSize",
            "pageCount",
            "orderedBlockIds",
            "factRefs",
            "createdBy",
            "metadata",
            "createdAt",
        }
        required = fields - {"createdBy", "metadata", "createdAt"}
        _strict_payload(
            payload,
            allowed=fields,
            required=required,
            label="简历渲染产物",
        )
        if not isinstance(payload["orderedBlockIds"], list):
            raise ValueError("简历渲染产物orderedBlockIds必须是数组")
        if not isinstance(payload["factRefs"], list):
            raise ValueError("简历渲染产物factRefs必须是数组")
        if "metadata" in payload and not isinstance(payload["metadata"], Mapping):
            raise ValueError("简历渲染产物metadata必须是对象")
        for field_name in (
            "artifactId",
            "presentationId",
            "resumeRevisionId",
            "resumeId",
            "mode",
            "templateId",
            "sourceContentHash",
            "renderFingerprint",
            "artifactKind",
            "artifactState",
            "artifactSha256",
            "textSha256",
        ):
            if not isinstance(payload[field_name], str):
                raise ValueError(f"简历渲染产物{field_name}必须是字符串")
        for field_name in (
            "presentationRevision",
            "byteSize",
            "pageCount",
        ):
            if type(payload[field_name]) is not int:
                raise ValueError(f"简历渲染产物{field_name}必须是整数")
        for field_name in ("createdBy", "createdAt"):
            if field_name in payload and not isinstance(payload[field_name], str):
                raise ValueError(f"简历渲染产物{field_name}必须是字符串")
        artifact = cls(
            artifact_id=payload["artifactId"],
            presentation_id=payload["presentationId"],
            presentation_revision=payload["presentationRevision"],
            resume_revision_id=payload["resumeRevisionId"],
            resume_id=payload["resumeId"],
            mode=payload["mode"],
            template_id=payload["templateId"],
            source_content_hash=payload["sourceContentHash"],
            render_fingerprint=payload["renderFingerprint"],
            artifact_kind=payload["artifactKind"],
            artifact_state=payload["artifactState"],
            artifact_sha256=payload["artifactSha256"],
            text_sha256=payload["textSha256"],
            byte_size=payload["byteSize"],
            page_count=payload["pageCount"],
            ordered_block_ids=list(payload["orderedBlockIds"]),
            fact_refs=list(payload["factRefs"]),
            created_by=str(payload.get("createdBy", "renderer")),
            metadata=dict(payload.get("metadata", {})),
            created_at=str(payload.get("createdAt", utc_now_iso())),
        )
        artifact.validate()
        return artifact

    def to_dict(self) -> dict[str, Any]:
        self.validate()
        return {
            "artifactId": self.artifact_id,
            "presentationId": self.presentation_id,
            "presentationRevision": self.presentation_revision,
            "resumeRevisionId": self.resume_revision_id,
            "resumeId": self.resume_id,
            "mode": self.mode,
            "templateId": self.template_id,
            "sourceContentHash": self.source_content_hash,
            "renderFingerprint": self.render_fingerprint,
            "artifactKind": self.artifact_kind,
            "artifactState": self.artifact_state,
            "artifactSha256": self.artifact_sha256,
            "textSha256": self.text_sha256,
            "byteSize": self.byte_size,
            "pageCount": self.page_count,
            "orderedBlockIds": list(self.ordered_block_ids),
            "factRefs": list(self.fact_refs),
            "createdBy": self.created_by,
            "metadata": dict(self.metadata),
            "createdAt": self.created_at,
        }


@dataclass(frozen=True, slots=True)
class ResumeVariantLineage:
    resume_id: str
    initial_revision_id: str
    source_master_revision_id: str
    source_master_content_hash: str
    source_candidate_facts_fingerprint: str
    fingerprint: str
    created_by: str = "system"
    created_at: str = field(default_factory=utc_now_iso)

    @classmethod
    def create(
        cls,
        *,
        resume_id: str,
        initial_revision_id: str,
        source_master_revision_id: str,
        source_master_content_hash: str,
        source_candidate_facts_fingerprint: str,
        created_by: str = "system",
        created_at: str | None = None,
    ) -> "ResumeVariantLineage":
        payload = {
            "resumeId": _require_identifier(resume_id, "企业版简历文档标识"),
            "initialRevisionId": _require_identifier(
                initial_revision_id, "企业版首个修订标识"
            ),
            "sourceMasterRevisionId": _require_identifier(
                source_master_revision_id, "事实母版修订标识"
            ),
            "sourceMasterContentHash": _require_sha256(
                source_master_content_hash, "事实母版内容哈希"
            ),
            "sourceCandidateFactsFingerprint": _require_sha256(
                source_candidate_facts_fingerprint, "来源候选人事实指纹"
            ),
        }
        lineage = cls(
            resume_id=payload["resumeId"],
            initial_revision_id=payload["initialRevisionId"],
            source_master_revision_id=payload["sourceMasterRevisionId"],
            source_master_content_hash=payload["sourceMasterContentHash"],
            source_candidate_facts_fingerprint=payload[
                "sourceCandidateFactsFingerprint"
            ],
            fingerprint=semantic_fingerprint(payload),
            created_by=created_by,
            created_at=created_at or utc_now_iso(),
        )
        lineage.validate()
        return lineage

    def validate(self) -> None:
        payload = {
            "resumeId": _require_identifier(
                self.resume_id, "企业版简历文档标识"
            ),
            "initialRevisionId": _require_identifier(
                self.initial_revision_id, "企业版首个修订标识"
            ),
            "sourceMasterRevisionId": _require_identifier(
                self.source_master_revision_id, "事实母版修订标识"
            ),
            "sourceMasterContentHash": _require_sha256(
                self.source_master_content_hash, "事实母版内容哈希"
            ),
            "sourceCandidateFactsFingerprint": _require_sha256(
                self.source_candidate_facts_fingerprint, "来源候选人事实指纹"
            ),
        }
        if self.fingerprint != semantic_fingerprint(payload):
            raise ValueError("企业版简历来源指纹与绑定内容不一致")
        if self.created_by not in {"system", "user"}:
            raise ValueError("企业版简历来源只能由系统或用户记录")
        if not self.created_at.strip():
            raise ValueError("企业版简历来源必须记录创建时间")

    def to_dict(self) -> dict[str, Any]:
        self.validate()
        return {
            "resumeId": self.resume_id,
            "initialRevisionId": self.initial_revision_id,
            "sourceMasterRevisionId": self.source_master_revision_id,
            "sourceMasterContentHash": self.source_master_content_hash,
            "sourceCandidateFactsFingerprint": (
                self.source_candidate_facts_fingerprint
            ),
            "fingerprint": self.fingerprint,
            "createdBy": self.created_by,
            "createdAt": self.created_at,
        }


@dataclass(frozen=True, slots=True)
class ResumeProposalBlockDraft:
    block_id: str
    operation: str
    base_ordinal: int
    proposed_ordinal: int
    before_block: dict[str, Any] | None
    proposed_block: dict[str, Any]
    reason: str
    candidate_fact_refs: list[str]
    job_requirement_refs: list[str] = field(default_factory=list)
    company_evidence_refs: list[str] = field(default_factory=list)

    def validate(self) -> None:
        _require_identifier(self.block_id, "提案内容块标识")
        if self.operation not in RESUME_PROPOSAL_OPERATIONS:
            raise ValueError("简历提案内容块操作无效")
        if type(self.base_ordinal) is not int or self.base_ordinal < -1:
            raise ValueError("简历提案原始顺序无效")
        if type(self.proposed_ordinal) is not int or self.proposed_ordinal < 0:
            raise ValueError("简历提案目标顺序无效")
        before = (
            normalize_resume_block(self.before_block)
            if self.before_block is not None
            else None
        )
        proposed = normalize_resume_block(self.proposed_block)
        if proposed["blockId"] != self.block_id:
            raise ValueError("简历提案目标内容块标识不一致")
        if before is not None and before["blockId"] != self.block_id:
            raise ValueError("简历提案原始内容块标识不一致")
        if self.operation == "add":
            if before is not None or self.base_ordinal != -1:
                raise ValueError("新增内容块不能声明原始内容或原始顺序")
        elif before is None or self.base_ordinal < 0:
            raise ValueError("非新增提案必须包含原始内容和原始顺序")
        reason = _require_text(self.reason, "简历提案修改理由", 3000)
        _reject_private_locator(reason, "resume proposal reasoning")
        candidate_refs = _validated_references(
            self.candidate_fact_refs,
            "简历提案候选人事实引用",
            maximum_items=100,
            require_nonempty=True,
        )
        if candidate_refs != self.candidate_fact_refs:
            raise ValueError("候选人事实引用必须预先规范化")
        if any(
            reference.casefold().startswith(_FORBIDDEN_CANDIDATE_FACT_PREFIXES)
            for reference in candidate_refs
        ):
            raise ValueError("JD、企业研究或本地联系方式不能作为候选人事实")
        if any(
            not reference.startswith(("profile:", "claim:"))
            for reference in candidate_refs
        ):
            raise ValueError("候选人事实引用只能来自profile或已确认claim")
        if candidate_refs != proposed["factRefs"]:
            raise ValueError("修改理由的候选人事实引用必须与目标内容块一致")
        requirement_refs = _validated_references(
            self.job_requirement_refs,
            "简历提案JD要求引用",
            maximum_items=200,
        )
        evidence_refs = _validated_references(
            self.company_evidence_refs,
            "简历提案企业证据引用",
            maximum_items=200,
        )
        if requirement_refs != self.job_requirement_refs:
            raise ValueError("JD要求引用必须预先规范化")
        if evidence_refs != self.company_evidence_refs:
            raise ValueError("企业证据引用必须预先规范化")

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "ResumeProposalBlockDraft":
        fields = {
            "blockId",
            "operation",
            "baseOrdinal",
            "proposedOrdinal",
            "beforeBlock",
            "proposedBlock",
            "reason",
            "candidateFactRefs",
            "jobRequirementRefs",
            "companyEvidenceRefs",
        }
        _strict_payload(
            payload,
            allowed=fields,
            required=fields,
            label="简历逐块提案",
        )
        before = payload["beforeBlock"]
        if before is not None and not isinstance(before, Mapping):
            raise ValueError("简历提案beforeBlock必须是对象或null")
        proposed = payload["proposedBlock"]
        if not isinstance(proposed, Mapping):
            raise ValueError("简历提案proposedBlock必须是对象")
        for field_name in (
            "candidateFactRefs",
            "jobRequirementRefs",
            "companyEvidenceRefs",
        ):
            if not isinstance(payload[field_name], list):
                raise ValueError(f"简历提案{field_name}必须是数组")
        for field_name in ("blockId", "operation", "reason"):
            if not isinstance(payload[field_name], str):
                raise ValueError(f"简历提案{field_name}必须是字符串")
        for field_name in ("baseOrdinal", "proposedOrdinal"):
            if type(payload[field_name]) is not int:
                raise ValueError(f"简历提案{field_name}必须是整数")
        block = cls(
            block_id=payload["blockId"],
            operation=payload["operation"],
            base_ordinal=payload["baseOrdinal"],
            proposed_ordinal=payload["proposedOrdinal"],
            before_block=(dict(before) if before is not None else None),
            proposed_block=dict(proposed),
            reason=payload["reason"],
            candidate_fact_refs=list(payload["candidateFactRefs"]),
            job_requirement_refs=list(payload["jobRequirementRefs"]),
            company_evidence_refs=list(payload["companyEvidenceRefs"]),
        )
        block.validate()
        return block

    def to_dict(self) -> dict[str, Any]:
        self.validate()
        return {
            "blockId": self.block_id,
            "operation": self.operation,
            "baseOrdinal": self.base_ordinal,
            "proposedOrdinal": self.proposed_ordinal,
            "beforeBlock": (
                normalize_resume_block(self.before_block)
                if self.before_block is not None
                else None
            ),
            "proposedBlock": normalize_resume_block(self.proposed_block),
            "reason": self.reason.strip(),
            "candidateFactRefs": list(self.candidate_fact_refs),
            "jobRequirementRefs": list(self.job_requirement_refs),
            "companyEvidenceRefs": list(self.company_evidence_refs),
        }


@dataclass(frozen=True, slots=True)
class ResumeAiProposal:
    proposal_id: str
    base_revision_id: str
    resume_id: str
    base_content_hash: str
    base_candidate_facts_fingerprint: str
    base_opportunity_source_fingerprint: str
    base_analysis_context_fingerprint: str
    provider: str
    model: str
    context_fingerprint: str
    status: str
    revision: int
    applied_revision_id: str = ""
    applied_content_hash: str = ""
    applied_by: str = ""
    applied_at: str = ""
    created_at: str = field(default_factory=utc_now_iso)
    updated_at: str = field(default_factory=utc_now_iso)

    def validate(self) -> None:
        _require_identifier(self.proposal_id, "AI简历提案标识")
        _require_identifier(self.base_revision_id, "AI简历提案基础修订")
        _require_identifier(self.resume_id, "AI简历提案文档标识")
        _require_sha256(self.base_content_hash, "AI简历提案基础内容哈希")
        _require_sha256(
            self.base_candidate_facts_fingerprint,
            "AI简历提案候选人事实指纹",
        )
        for value, label in (
            (
                self.base_opportunity_source_fingerprint,
                "AI简历提案岗位来源指纹",
            ),
            (
                self.base_analysis_context_fingerprint,
                "AI简历提案分析上下文指纹",
            ),
        ):
            if value:
                _require_sha256(value, label)
        if self.provider not in RESUME_AI_PROVIDERS:
            raise ValueError("AI简历提案provider无效")
        if not _MODEL_NAME_PATTERN.fullmatch(self.model.strip()):
            raise ValueError("AI简历提案model名称无效")
        _reject_private_locator(self.model, "resume proposal model")
        _require_sha256(self.context_fingerprint, "AI简历提案上下文指纹")
        if self.status not in RESUME_PROPOSAL_STATUSES:
            raise ValueError("AI简历提案状态无效")
        if type(self.revision) is not int or self.revision < 1:
            raise ValueError("AI简历提案修订号必须大于等于1")
        if self.status == "applied":
            _require_identifier(self.applied_revision_id, "应用后的简历修订")
            _require_sha256(self.applied_content_hash, "应用后的简历内容哈希")
            if self.applied_by != "user" or not self.applied_at.strip():
                raise ValueError("AI简历提案只能由用户正式应用")
        elif (
            self.applied_revision_id
            or self.applied_content_hash
            or self.applied_by
            or self.applied_at
        ):
            raise ValueError("未应用的AI简历提案不能带有应用结果")

    def to_dict(self) -> dict[str, Any]:
        self.validate()
        return {
            "proposalId": self.proposal_id,
            "baseRevisionId": self.base_revision_id,
            "resumeId": self.resume_id,
            "baseContentHash": self.base_content_hash,
            "baseCandidateFactsFingerprint": (
                self.base_candidate_facts_fingerprint
            ),
            "baseOpportunitySourceFingerprint": (
                self.base_opportunity_source_fingerprint
            ),
            "baseAnalysisContextFingerprint": (
                self.base_analysis_context_fingerprint
            ),
            "provider": self.provider,
            "model": self.model,
            "contextFingerprint": self.context_fingerprint,
            "status": self.status,
            "revision": self.revision,
            "appliedRevisionId": self.applied_revision_id,
            "appliedContentHash": self.applied_content_hash,
            "appliedBy": self.applied_by,
            "appliedAt": self.applied_at,
            "createdAt": self.created_at,
            "updatedAt": self.updated_at,
        }


@dataclass(frozen=True, slots=True)
class ResumeProposalBlock:
    proposal_id: str
    draft: ResumeProposalBlockDraft
    decision: str
    decision_revision: int
    decided_by: str = ""
    decision_note: str = ""
    decided_at: str = ""

    def validate(self) -> None:
        _require_identifier(self.proposal_id, "AI简历提案标识")
        self.draft.validate()
        if self.decision not in RESUME_PROPOSAL_DECISIONS:
            raise ValueError("AI简历提案块决定无效")
        if type(self.decision_revision) is not int or self.decision_revision < 1:
            raise ValueError("AI简历提案块决定修订号无效")
        note = _require_text(
            self.decision_note,
            "AI简历提案块决定说明",
            2000,
            allow_empty=True,
        )
        _reject_private_locator(note, "resume proposal decision note")
        if self.decision == "pending":
            if self.decided_by or self.decided_at or note:
                raise ValueError("待决定内容块不能带有用户决定信息")
        elif self.decided_by != "user" or not self.decided_at.strip():
            raise ValueError("AI简历提案块只能由用户接受或拒绝")

    def to_dict(self) -> dict[str, Any]:
        self.validate()
        return {
            "proposalId": self.proposal_id,
            **self.draft.to_dict(),
            "decision": self.decision,
            "decisionRevision": self.decision_revision,
            "decidedBy": self.decided_by,
            "decisionNote": self.decision_note.strip(),
            "decidedAt": self.decided_at,
        }


@dataclass(frozen=True, slots=True)
class ResumeProposalEvent:
    event_id: str
    proposal_id: str
    event_sequence: int
    block_id: str
    action: str
    actor: str
    from_status: str
    to_status: str
    from_revision: int
    to_revision: int
    metadata: dict[str, Any] = field(default_factory=dict)
    created_at: str = field(default_factory=utc_now_iso)

    def validate(self) -> None:
        _require_identifier(self.event_id, "AI简历提案事件标识")
        _require_identifier(self.proposal_id, "AI简历提案标识")
        if type(self.event_sequence) is not int or self.event_sequence < 1:
            raise ValueError("AI简历提案事件序号无效")
        if self.block_id:
            _require_identifier(self.block_id, "AI简历提案事件内容块标识")
        if self.action not in RESUME_PROPOSAL_EVENT_ACTIONS:
            raise ValueError("AI简历提案事件动作无效")
        if self.actor not in RESUME_PRODUCT_ACTORS:
            raise ValueError("AI简历提案事件操作者无效")
        for value in (self.from_status, self.to_status):
            if value and value not in RESUME_PROPOSAL_STATUSES:
                raise ValueError("AI简历提案事件状态无效")
        if type(self.from_revision) is not int or self.from_revision < 0:
            raise ValueError("AI简历提案事件原修订号无效")
        if type(self.to_revision) is not int or self.to_revision < 1:
            raise ValueError("AI简历提案事件目标修订号无效")
        if not isinstance(self.metadata, dict) or len(canonical_json(self.metadata)) > 8000:
            raise ValueError("AI简历提案事件元数据无效或过长")
        _reject_private_locator(self.metadata, "resume proposal event metadata")

    def to_dict(self) -> dict[str, Any]:
        self.validate()
        return {
            "eventId": self.event_id,
            "proposalId": self.proposal_id,
            "eventSequence": self.event_sequence,
            "blockId": self.block_id,
            "action": self.action,
            "actor": self.actor,
            "fromStatus": self.from_status,
            "toStatus": self.to_status,
            "fromRevision": self.from_revision,
            "toRevision": self.to_revision,
            "metadata": dict(self.metadata),
            "createdAt": self.created_at,
        }


@dataclass(frozen=True, slots=True)
class PreparedResumeProposalApplication:
    proposal_id: str
    base_revision_id: str
    resume_id: str
    base_content_hash: str
    merged_content: dict[str, Any]
    merged_content_hash: str
    accepted_block_ids: list[str]
    rejected_block_ids: list[str]

    def validate(self) -> None:
        _require_identifier(self.proposal_id, "AI简历提案标识")
        _require_identifier(self.base_revision_id, "基础简历修订标识")
        _require_identifier(self.resume_id, "简历文档标识")
        _require_sha256(self.base_content_hash, "基础简历内容哈希")
        if not isinstance(self.merged_content, dict):
            raise ValueError("合并后的简历内容必须是对象")
        _reject_private_locator(self.merged_content, "prepared resume content")
        expected_hash = semantic_fingerprint(self.merged_content)
        if self.merged_content_hash != expected_hash:
            raise ValueError("合并后的简历内容哈希不一致")
        for values, label in (
            (self.accepted_block_ids, "接受内容块"),
            (self.rejected_block_ids, "拒绝内容块"),
        ):
            normalized = _validated_references(values, label, maximum_items=200)
            if normalized != values:
                raise ValueError(f"{label}必须预先规范化")
        if set(self.accepted_block_ids) & set(self.rejected_block_ids):
            raise ValueError("同一内容块不能同时接受和拒绝")

    def to_dict(self) -> dict[str, Any]:
        self.validate()
        return {
            "proposalId": self.proposal_id,
            "baseRevisionId": self.base_revision_id,
            "resumeId": self.resume_id,
            "baseContentHash": self.base_content_hash,
            "mergedContent": self.merged_content,
            "mergedContentHash": self.merged_content_hash,
            "acceptedBlockIds": list(self.accepted_block_ids),
            "rejectedBlockIds": list(self.rejected_block_ids),
        }


class ResumeProductConflictError(ValueError):
    def __init__(self, domain: str, expected: object, current: object) -> None:
        self.domain = domain
        self.expected = expected
        self.current = current
        super().__init__(f"{domain}版本冲突：expected={expected}, current={current}")


class ResumeProductAuthorizationError(PermissionError):
    pass


class ResumeProductStateError(ValueError):
    pass
