from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from hashlib import sha256
import json
from typing import Any, Iterable


RESUME_DOCUMENT_KINDS = frozenset({"master", "job_variant"})
RESUME_REVISION_STATUSES = frozenset(
    {"draft", "fact_review_required", "approved", "archived"}
)
RESUME_FACT_STATES = frozenset(
    {"canonical", "presentation_reviewed", "fact_review_required"}
)
RESUME_SECTION_KINDS = frozenset(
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
RESUME_CREATED_BY = frozenset({"rules", "user", "deepseek", "zhipu", "codex"})
RESUME_CONTENT_SCHEMA_VERSION = 1


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _clean_strings(values: Iterable[str]) -> list[str]:
    return list(dict.fromkeys(value.strip() for value in values if value.strip()))


def _canonical_json(payload: Any) -> str:
    return json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def resume_content_hash(content: "ResumeContent | dict[str, Any]") -> str:
    payload = content.to_dict() if isinstance(content, ResumeContent) else content
    return sha256(_canonical_json(payload).encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class ResumeBlock:
    block_id: str
    section_kind: str
    title: str
    text: str
    fact_refs: list[str] = field(default_factory=list)
    fact_state: str = "canonical"
    visible: bool = True

    def validate(self) -> None:
        if not self.block_id.strip() or len(self.block_id.strip()) > 128:
            raise ValueError("简历内容块标识不能为空且不能超过128个字符")
        if self.section_kind not in RESUME_SECTION_KINDS:
            raise ValueError("简历内容块章节类型无效")
        if len(self.title.strip()) > 200:
            raise ValueError("简历内容块标题不能超过200个字符")
        if not self.text.strip() or len(self.text.strip()) > 6000:
            raise ValueError("简历内容块正文不能为空且不能超过6000个字符")
        refs = _clean_strings(self.fact_refs)
        if len(refs) != len(self.fact_refs) or len(refs) > 100:
            raise ValueError("简历内容块事实引用重复、为空或过多")
        if any(len(value) > 256 or ":" not in value for value in refs):
            raise ValueError("简历内容块事实引用格式无效")
        if self.fact_state not in RESUME_FACT_STATES:
            raise ValueError("简历内容块事实核对状态无效")

    def to_dict(self) -> dict[str, Any]:
        self.validate()
        return {
            "blockId": self.block_id,
            "sectionKind": self.section_kind,
            "title": self.title,
            "text": self.text,
            "factRefs": list(self.fact_refs),
            "factState": self.fact_state,
            "visible": self.visible,
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "ResumeBlock":
        block = cls(
            block_id=str(payload.get("blockId", payload.get("block_id", ""))),
            section_kind=str(
                payload.get("sectionKind", payload.get("section_kind", "other"))
            ),
            title=str(payload.get("title", "")),
            text=str(payload.get("text", "")),
            fact_refs=[
                str(value)
                for value in payload.get("factRefs", payload.get("fact_refs", []))
            ],
            fact_state=str(
                payload.get("factState", payload.get("fact_state", "canonical"))
            ),
            visible=bool(payload.get("visible", True)),
        )
        block.validate()
        return block


@dataclass(frozen=True, slots=True)
class ResumeContent:
    blocks: list[ResumeBlock]
    template_id: str = "ats_single_column"
    target_job_title: str = ""
    target_company: str = ""
    schema_version: int = RESUME_CONTENT_SCHEMA_VERSION

    def validate(self) -> None:
        if self.schema_version != RESUME_CONTENT_SCHEMA_VERSION:
            raise ValueError("不支持的简历内容结构版本")
        if not self.template_id.strip() or len(self.template_id.strip()) > 100:
            raise ValueError("简历模板标识无效")
        if len(self.target_job_title.strip()) > 200 or len(self.target_company.strip()) > 200:
            raise ValueError("简历目标岗位或公司名称过长")
        if not self.blocks:
            raise ValueError("简历至少需要一个内容块")
        if len(self.blocks) > 200:
            raise ValueError("简历内容块不能超过200个")
        identifiers: set[str] = set()
        for block in self.blocks:
            block.validate()
            if block.block_id in identifiers:
                raise ValueError("简历内容块标识不能重复")
            identifiers.add(block.block_id)

    def to_dict(self) -> dict[str, Any]:
        self.validate()
        return {
            "schemaVersion": self.schema_version,
            "templateId": self.template_id,
            "targetJobTitle": self.target_job_title,
            "targetCompany": self.target_company,
            "blocks": [block.to_dict() for block in self.blocks],
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "ResumeContent":
        raw_blocks = payload.get("blocks", [])
        if not isinstance(raw_blocks, list):
            raise ValueError("简历内容块必须是列表")
        content = cls(
            blocks=[ResumeBlock.from_dict(value) for value in raw_blocks],
            template_id=str(
                payload.get("templateId", payload.get("template_id", "ats_single_column"))
            ),
            target_job_title=str(
                payload.get("targetJobTitle", payload.get("target_job_title", ""))
            ),
            target_company=str(
                payload.get("targetCompany", payload.get("target_company", ""))
            ),
            schema_version=int(
                payload.get("schemaVersion", payload.get("schema_version", 1))
            ),
        )
        content.validate()
        return content


@dataclass(frozen=True, slots=True)
class ResumeDocument:
    resume_id: str
    document_key: str
    profile_id: str
    document_kind: str
    opportunity_id: str
    title: str
    head_revision_id: str = ""
    created_at: str = field(default_factory=utc_now_iso)
    updated_at: str = field(default_factory=utc_now_iso)

    def validate(self) -> None:
        if not self.resume_id.strip() or not self.document_key.strip():
            raise ValueError("简历文档标识和业务键不能为空")
        if not self.profile_id.strip():
            raise ValueError("简历文档必须绑定候选人档案")
        if self.document_kind not in RESUME_DOCUMENT_KINDS:
            raise ValueError("简历文档类型无效")
        if self.document_kind == "master" and self.opportunity_id.strip():
            raise ValueError("事实母版不能绑定岗位")
        if self.document_kind == "job_variant" and not self.opportunity_id.strip():
            raise ValueError("岗位定制简历必须绑定岗位")
        if not self.title.strip() or len(self.title.strip()) > 200:
            raise ValueError("简历文档标题不能为空且不能超过200个字符")


@dataclass(frozen=True, slots=True)
class ResumeRevision:
    revision_id: str
    resume_id: str
    parent_revision_id: str
    version: int
    content: ResumeContent
    content_hash: str
    candidate_facts_fingerprint: str
    opportunity_source_fingerprint: str = ""
    analysis_context_fingerprint: str = ""
    status: str = "draft"
    created_by: str = "rules"
    approved_content_hash: str = ""
    approved_candidate_facts_fingerprint: str = ""
    approved_opportunity_source_fingerprint: str = ""
    approved_analysis_context_fingerprint: str = ""
    approved_at: str = ""
    created_at: str = field(default_factory=utc_now_iso)
    updated_at: str = field(default_factory=utc_now_iso)

    def validate(self) -> None:
        if not self.revision_id.strip() or not self.resume_id.strip():
            raise ValueError("简历修订标识和文档标识不能为空")
        if self.version < 1:
            raise ValueError("简历修订版本必须大于0")
        self.content.validate()
        if self.content_hash != resume_content_hash(self.content):
            raise ValueError("简历修订内容哈希不一致")
        if len(self.candidate_facts_fingerprint) != 64:
            raise ValueError("简历修订候选人事实指纹无效")
        for value, label in (
            (self.opportunity_source_fingerprint, "岗位来源"),
            (self.analysis_context_fingerprint, "分析上下文"),
        ):
            if value and len(value) != 64:
                raise ValueError(f"简历修订{label}指纹无效")
        if self.status not in RESUME_REVISION_STATUSES:
            raise ValueError("简历修订状态无效")
        if self.created_by not in RESUME_CREATED_BY:
            raise ValueError("简历修订创建方无效")
        if self.status == "approved" and (
            self.approved_content_hash != self.content_hash
            or self.approved_candidate_facts_fingerprint
            != self.candidate_facts_fingerprint
            or self.approved_opportunity_source_fingerprint
            != self.opportunity_source_fingerprint
            or self.approved_analysis_context_fingerprint
            != self.analysis_context_fingerprint
            or not self.approved_at.strip()
        ):
            raise ValueError("已批准简历没有完整绑定当前内容和事实指纹")

    def to_record(self) -> dict[str, Any]:
        self.validate()
        payload = asdict(self)
        payload.pop("content")
        payload["content_json"] = _canonical_json(self.content.to_dict())
        return payload

    @classmethod
    def from_record(cls, payload: dict[str, Any]) -> "ResumeRevision":
        values = dict(payload)
        raw_content = values.pop("content_json", values.pop("content", {}))
        if isinstance(raw_content, str):
            raw_content = json.loads(raw_content)
        values["content"] = ResumeContent.from_dict(raw_content)
        revision = cls(**{
            name: values[name]
            for name in cls.__dataclass_fields__
            if name in values
        })
        revision.validate()
        return revision


@dataclass(frozen=True, slots=True)
class ResumeAuditIssue:
    code: str
    severity: str
    message: str
    block_id: str = ""

    def to_dict(self) -> dict[str, str]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class ResumeAuditReport:
    score: int
    issues: list[ResumeAuditIssue]
    supported_and_shown: list[str] = field(default_factory=list)
    supported_not_shown: list[str] = field(default_factory=list)
    unsupported_requirements: list[str] = field(default_factory=list)

    @property
    def blocking(self) -> bool:
        return any(issue.severity == "block" for issue in self.issues)

    def to_dict(self) -> dict[str, Any]:
        return {
            "score": self.score,
            "blocking": self.blocking,
            "issues": [issue.to_dict() for issue in self.issues],
            "supportedAndShown": list(self.supported_and_shown),
            "supportedNotShown": list(self.supported_not_shown),
            "unsupportedRequirements": list(self.unsupported_requirements),
        }
