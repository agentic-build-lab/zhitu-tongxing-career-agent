from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
import json
from typing import Any, Iterable


COMMUNICATION_SCHEMA_VERSION = 19
COMMUNICATION_MIGRATION_NAME = "candidate_communication_center_v19"

COMMUNICATION_TONES = frozenset(
    {
        "concise_direct",
        "professional_technical",
        "traditional_industry_intelligent",
    }
)
COMMUNICATION_TONE_LABELS = {
    "concise_direct": "简洁直接",
    "professional_technical": "专业技术",
    "traditional_industry_intelligent": "传统行业智能化",
}
COMMUNICATION_KINDS = frozenset({"initial_outreach", "hr_reply"})
COMMUNICATION_DRAFT_STATUSES = frozenset(
    {"local_draft", "approved_for_queue"}
)
COMMUNICATION_CHANGE_KINDS = frozenset(
    {"generated", "regenerated", "user_edit"}
)
COMMUNICATION_EVENT_TYPES = frozenset(
    {
        "draft_saved",
        "draft_regenerated",
        "draft_user_edited",
        "approved_for_queue",
    }
)
COMMUNICATION_HANDOFF_KINDS = frozenset({"requirement", "learning"})
STYLE_SAMPLE_SOURCE_KINDS = frozenset(
    {"user_provided", "approved_history"}
)
SENSITIVE_CONFIRMATION_FIELDS = frozenset(
    {
        "salary",
        "time_commitment",
        "contact_details",
        "attachment",
        "identity_material",
        "location_commitment",
    }
)
QUEUE_CONSEQUENCE = (
    "仅批准进入统一执行器待处理队列；当前操作不发送消息。只有运行器、"
    "外部执行和 HR 专用开关均开启并再次通过发送前校验后，才可能真实发送。"
)


def canonical_json(value: object) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def stable_fingerprint(value: object) -> str:
    return sha256(canonical_json(value).encode("utf-8")).hexdigest()


def message_fingerprint(message: str) -> str:
    return stable_fingerprint({"message": " ".join(message.split())})


def _clean_text(value: str, *, label: str, maximum: int) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{label}必须是字符串")
    cleaned = " ".join(value.split())
    if len(cleaned) > maximum:
        raise ValueError(f"{label}不能超过{maximum}个字符")
    return cleaned


def _clean_tuple(
    values: Iterable[str],
    *,
    label: str,
    maximum_items: int = 100,
    maximum_length: int = 1000,
) -> tuple[str, ...]:
    if isinstance(values, (str, bytes)):
        raise ValueError(f"{label}必须是字符串序列")
    cleaned: list[str] = []
    for raw in values:
        value = _clean_text(str(raw), label=label, maximum=maximum_length)
        if value and value not in cleaned:
            cleaned.append(value)
    if len(cleaned) > maximum_items:
        raise ValueError(f"{label}最多包含{maximum_items}项")
    return tuple(cleaned)


def _require_sha256(value: str, label: str) -> None:
    if len(value) != 64 or any(ch not in "0123456789abcdef" for ch in value):
        raise ValueError(f"{label}必须是小写 SHA-256 指纹")


def _require_aware_iso(value: str, label: str) -> None:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"{label}必须是 ISO-8601 时间") from exc
    if parsed.tzinfo is None:
        raise ValueError(f"{label}必须包含时区")


@dataclass(frozen=True, slots=True)
class CommunicationContextBindings:
    candidate_facts_fingerprint: str
    opportunity_source_fingerprint: str
    requirements_fingerprint: str
    research_evidence_fingerprint: str
    style_profile_fingerprint: str
    inbound_message_fingerprint: str
    analysis_context_fingerprint: str

    def validate(self) -> None:
        for label, value in (
            ("候选人事实", self.candidate_facts_fingerprint),
            ("岗位来源", self.opportunity_source_fingerprint),
            ("岗位要求", self.requirements_fingerprint),
            ("企业证据", self.research_evidence_fingerprint),
            ("语言风格", self.style_profile_fingerprint),
            ("HR 消息", self.inbound_message_fingerprint),
            ("分析上下文", self.analysis_context_fingerprint),
        ):
            _require_sha256(value, f"{label}指纹")

    def to_dict(self) -> dict[str, str]:
        return {
            "candidateFactsFingerprint": self.candidate_facts_fingerprint,
            "opportunitySourceFingerprint": self.opportunity_source_fingerprint,
            "requirementsFingerprint": self.requirements_fingerprint,
            "researchEvidenceFingerprint": self.research_evidence_fingerprint,
            "styleProfileFingerprint": self.style_profile_fingerprint,
            "inboundMessageFingerprint": self.inbound_message_fingerprint,
            "analysisContextFingerprint": self.analysis_context_fingerprint,
        }


@dataclass(frozen=True, slots=True)
class CommunicationContent:
    direct_response: str
    related_evidence: tuple[str, ...]
    company_connection: str
    light_question: str
    candidate_claim_ids: tuple[str, ...] = ()
    research_evidence_ids: tuple[str, ...] = ()
    requirement_ids: tuple[str, ...] = ()
    missing_facts: tuple[str, ...] = ()
    pending_hypotheses: tuple[str, ...] = ()
    requirement_handoffs: tuple[str, ...] = ()
    learning_handoffs: tuple[str, ...] = ()
    required_confirmations: tuple[str, ...] = ()
    confirmed_sensitive_fields: tuple[str, ...] = ()

    @property
    def body_text(self) -> str:
        evidence = "；".join(self.related_evidence)
        return "\n".join(
            part
            for part in (
                self.direct_response,
                evidence,
                self.company_connection,
                self.light_question,
            )
            if part
        )

    @property
    def content_fingerprint(self) -> str:
        return stable_fingerprint(self.to_dict())

    def validate(self) -> None:
        direct = _clean_text(
            self.direct_response,
            label="直接回应",
            maximum=500,
        )
        company = _clean_text(
            self.company_connection,
            label="企业连接",
            maximum=800,
        )
        question = _clean_text(
            self.light_question,
            label="轻量提问",
            maximum=300,
        )
        if not direct or not company:
            raise ValueError("沟通正文必须包含直接回应和岗位连接")
        if question and not question.endswith(("？", "?")):
            raise ValueError("轻量提问必须是一个问题")
        evidence = _clean_tuple(
            self.related_evidence,
            label="相关证据",
            maximum_items=5,
            maximum_length=1200,
        )
        claim_ids = _clean_tuple(
            self.candidate_claim_ids,
            label="候选人声明引用",
            maximum_items=5,
            maximum_length=120,
        )
        if len(evidence) != len(claim_ids):
            raise ValueError("每一条候选人相关证据必须精确绑定一个已确认原子声明")
        _clean_tuple(
            self.research_evidence_ids,
            label="企业证据引用",
            maximum_items=5,
            maximum_length=120,
        )
        _clean_tuple(
            self.requirement_ids,
            label="岗位要求引用",
            maximum_items=20,
            maximum_length=120,
        )
        metadata = (
            (self.missing_facts, "缺失事实"),
            (self.pending_hypotheses, "待核对假设"),
            (self.requirement_handoffs, "岗位要求交接"),
            (self.learning_handoffs, "学习交接"),
        )
        body_normalized = "".join(self.body_text.casefold().split())
        for values, label in metadata:
            for value in _clean_tuple(values, label=label, maximum_items=50):
                marker = "".join(value.casefold().split())
                if len(marker) >= 6 and marker in body_normalized:
                    raise ValueError(f"{label}只能保留在审阅元数据中，不能进入待发送正文")
        required = _clean_tuple(
            self.required_confirmations,
            label="本人确认项",
            maximum_items=len(SENSITIVE_CONFIRMATION_FIELDS),
            maximum_length=80,
        )
        confirmed = _clean_tuple(
            self.confirmed_sensitive_fields,
            label="已确认敏感项",
            maximum_items=len(SENSITIVE_CONFIRMATION_FIELDS),
            maximum_length=80,
        )
        if any(value not in SENSITIVE_CONFIRMATION_FIELDS for value in required):
            raise ValueError("本人确认项类型无效")
        if any(value not in SENSITIVE_CONFIRMATION_FIELDS for value in confirmed):
            raise ValueError("已确认敏感项类型无效")
        if not set(confirmed).issubset(required):
            raise ValueError("已确认敏感项必须来自当前草稿要求的本人确认项")
        if len(self.body_text) > 2400:
            raise ValueError("HR 沟通正文不能超过2400个字符")

    def to_dict(self) -> dict[str, Any]:
        return {
            "structure": [
                "direct_response",
                "related_evidence",
                "company_connection",
                "light_question",
            ],
            "directResponse": self.direct_response,
            "relatedEvidence": list(self.related_evidence),
            "companyConnection": self.company_connection,
            "lightQuestion": self.light_question,
            "bodyText": self.body_text,
            "candidateClaimIds": list(self.candidate_claim_ids),
            "researchEvidenceIds": list(self.research_evidence_ids),
            "requirementIds": list(self.requirement_ids),
            "missingFacts": list(self.missing_facts),
            "pendingHypotheses": list(self.pending_hypotheses),
            "requirementHandoffs": list(self.requirement_handoffs),
            "learningHandoffs": list(self.learning_handoffs),
            "requiredConfirmations": list(self.required_confirmations),
            "confirmedSensitiveFields": list(self.confirmed_sensitive_fields),
        }


@dataclass(frozen=True, slots=True)
class CommunicationQualityAudit:
    template_similarity: float
    redundancy_score: float
    excessive_courtesy: bool
    mechanical_bullets: bool
    irrelevant_restatement: bool
    naturalness_score: int
    matched_template_fingerprint: str = ""
    blockers: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()

    def validate(self) -> None:
        for label, value in (
            ("模板相似度", self.template_similarity),
            ("冗余度", self.redundancy_score),
        ):
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError(f"{label}必须是数值")
            if not 0 <= float(value) <= 1:
                raise ValueError(f"{label}必须在0到1之间")
        if not 0 <= self.naturalness_score <= 100:
            raise ValueError("自然度评分必须在0到100之间")
        if self.matched_template_fingerprint:
            _require_sha256(self.matched_template_fingerprint, "命中模板")
        _clean_tuple(self.blockers, label="质量阻断项", maximum_items=20)
        _clean_tuple(self.warnings, label="质量提醒", maximum_items=20)

    def to_dict(self) -> dict[str, Any]:
        return {
            "templateSimilarity": round(float(self.template_similarity), 6),
            "redundancyScore": round(float(self.redundancy_score), 6),
            "excessiveCourtesy": self.excessive_courtesy,
            "mechanicalBullets": self.mechanical_bullets,
            "irrelevantRestatement": self.irrelevant_restatement,
            "naturalnessScore": self.naturalness_score,
            "matchedTemplateFingerprint": self.matched_template_fingerprint,
            "blockers": list(self.blockers),
            "warnings": list(self.warnings),
        }


@dataclass(frozen=True, slots=True)
class CandidateCommunicationDraft:
    draft_id: str
    profile_id: str
    opportunity_id: str
    conversation_key: str
    inbound_message_id: str
    inbound_message_fingerprint: str
    inbound_received_at: str
    question_category: str
    communication_kind: str
    status: str
    current_version_id: str
    revision: int
    created_at: str
    updated_at: str

    def validate(self) -> None:
        for label, value, maximum in (
            ("沟通草稿标识", self.draft_id, 160),
            ("候选人档案标识", self.profile_id, 120),
            ("岗位标识", self.opportunity_id, 160),
            ("会话标识", self.conversation_key, 240),
            ("HR 消息标识", self.inbound_message_id, 240),
            ("问题类别", self.question_category, 120),
            ("当前版本标识", self.current_version_id, 160),
        ):
            if not _clean_text(value, label=label, maximum=maximum):
                raise ValueError(f"{label}不能为空")
        if self.communication_kind not in COMMUNICATION_KINDS:
            raise ValueError("沟通类型无效")
        _require_sha256(self.inbound_message_fingerprint, "HR 消息")
        _require_aware_iso(self.inbound_received_at, "HR 消息接收时间")
        _require_aware_iso(self.created_at, "沟通草稿创建时间")
        _require_aware_iso(self.updated_at, "沟通草稿更新时间")
        if self.status not in COMMUNICATION_DRAFT_STATUSES:
            raise ValueError("沟通草稿状态无效")
        if isinstance(self.revision, bool) or self.revision < 1:
            raise ValueError("沟通草稿 CAS 版本必须是正整数")


@dataclass(frozen=True, slots=True)
class CandidateCommunicationVersion:
    version_id: str
    draft_id: str
    version_number: int
    parent_version_id: str
    change_kind: str
    tone: str
    content: CommunicationContent
    bindings: CommunicationContextBindings
    quality_audit: CommunicationQualityAudit
    content_fingerprint: str
    created_by: str
    created_at: str

    def validate(self) -> None:
        if not _clean_text(self.version_id, label="沟通版本标识", maximum=160):
            raise ValueError("沟通版本标识不能为空")
        if not _clean_text(self.draft_id, label="沟通草稿标识", maximum=160):
            raise ValueError("沟通草稿标识不能为空")
        if isinstance(self.version_number, bool) or self.version_number < 1:
            raise ValueError("沟通版本号必须是正整数")
        if self.version_number == 1 and self.parent_version_id:
            raise ValueError("首个沟通版本不能存在父版本")
        if self.version_number > 1 and not self.parent_version_id:
            raise ValueError("后续沟通版本必须绑定父版本")
        if self.change_kind not in COMMUNICATION_CHANGE_KINDS:
            raise ValueError("沟通版本变更类型无效")
        if self.tone not in COMMUNICATION_TONES:
            raise ValueError("沟通语气无效")
        if self.created_by not in {"system", "reasoner", "user"}:
            raise ValueError("沟通版本创建者无效")
        if self.change_kind == "user_edit" and self.created_by != "user":
            raise ValueError("用户编辑版本只能由本人创建")
        self.content.validate()
        self.bindings.validate()
        self.quality_audit.validate()
        _require_sha256(self.content_fingerprint, "沟通正文")
        if self.content_fingerprint != self.content.content_fingerprint:
            raise ValueError("沟通正文指纹与结构化内容不一致")


@dataclass(frozen=True, slots=True)
class CandidateCommunicationQueueIntent:
    queue_intent_id: str
    draft_id: str
    version_id: str
    approved_by: str
    status: str
    content_fingerprint: str
    candidate_facts_fingerprint: str
    opportunity_source_fingerprint: str
    analysis_context_fingerprint: str
    inbound_message_fingerprint: str
    confirmed_sensitive_fields: tuple[str, ...]
    consequence: str
    external_write: bool
    created_at: str

    def validate(self) -> None:
        if self.approved_by != "user":
            raise ValueError("批准入队必须由本人执行")
        if self.status != "awaiting_unified_executor":
            raise ValueError("沟通入队状态无效")
        if self.consequence != QUEUE_CONSEQUENCE:
            raise ValueError("沟通入队后果说明不完整")
        if self.external_write:
            raise ValueError("批准入队不能产生任何外部写入")
        for label, value in (
            ("正文", self.content_fingerprint),
            ("候选人事实", self.candidate_facts_fingerprint),
            ("岗位", self.opportunity_source_fingerprint),
            ("分析", self.analysis_context_fingerprint),
            ("消息", self.inbound_message_fingerprint),
        ):
            _require_sha256(value, f"{label}指纹")
        confirmed = _clean_tuple(
            self.confirmed_sensitive_fields,
            label="已确认敏感项",
            maximum_items=len(SENSITIVE_CONFIRMATION_FIELDS),
        )
        if any(value not in SENSITIVE_CONFIRMATION_FIELDS for value in confirmed):
            raise ValueError("已确认敏感项类型无效")


@dataclass(frozen=True, slots=True)
class CandidateCommunicationEvent:
    event_id: str
    draft_id: str
    event_sequence: int
    event_type: str
    actor: str
    version_id: str
    from_status: str
    to_status: str
    content_fingerprint: str
    consequence: str
    external_write: bool
    created_at: str

    def validate(self) -> None:
        if self.event_type not in COMMUNICATION_EVENT_TYPES:
            raise ValueError("沟通审计事件类型无效")
        if isinstance(self.event_sequence, bool) or self.event_sequence < 1:
            raise ValueError("沟通审计事件序号必须是正整数")
        if self.event_type == "approved_for_queue" and self.actor != "user":
            raise ValueError("批准入队事件必须由本人创建")
        if self.external_write:
            raise ValueError("沟通中心本地事件不能标记为外部写入")
        _require_sha256(self.content_fingerprint, "事件正文")


@dataclass(frozen=True, slots=True)
class CandidateLanguageStyleSample:
    sample_id: str
    profile_id: str
    source_kind: str
    source_reference: str
    sample_text: str
    sample_fingerprint: str
    actor: str
    created_at: str

    def validate(self) -> None:
        if self.source_kind not in STYLE_SAMPLE_SOURCE_KINDS:
            raise ValueError("语言风格样本只能来自本人主动提供或已批准历史")
        if self.actor != "user":
            raise ValueError("语言风格样本必须由本人授权")
        text = _clean_text(self.sample_text, label="语言风格样本", maximum=4000)
        if len(text) < 2:
            raise ValueError("语言风格样本过短")
        _require_sha256(self.sample_fingerprint, "语言风格样本")
        if self.sample_fingerprint != stable_fingerprint({"text": text}):
            raise ValueError("语言风格样本指纹不一致")


@dataclass(frozen=True, slots=True)
class CandidateLanguageStyleProfile:
    profile_id: str
    sample_count: int
    average_length: int
    greeting_rate: float
    average_sentence_length: int
    professional_level: str
    bullet_rate: float
    fingerprint: str

    def validate(self) -> None:
        if self.sample_count < 0 or self.average_length < 0:
            raise ValueError("语言风格统计不能为负数")
        if self.average_sentence_length < 0:
            raise ValueError("平均句长不能为负数")
        if not 0 <= self.greeting_rate <= 1 or not 0 <= self.bullet_rate <= 1:
            raise ValueError("语言风格比例必须在0到1之间")
        if self.professional_level not in {"plain", "professional", "technical"}:
            raise ValueError("语言专业程度无效")
        _require_sha256(self.fingerprint, "语言风格档案")

    def to_dict(self) -> dict[str, Any]:
        return {
            "profileId": self.profile_id,
            "sampleCount": self.sample_count,
            "averageLength": self.average_length,
            "greetingRate": round(self.greeting_rate, 6),
            "averageSentenceLength": self.average_sentence_length,
            "professionalLevel": self.professional_level,
            "bulletRate": round(self.bullet_rate, 6),
            "fingerprint": self.fingerprint,
        }


@dataclass(frozen=True, slots=True)
class CandidateCommunicationHandoff:
    handoff_id: str
    draft_id: str
    handoff_kind: str
    source_message_fingerprint: str
    topic: str
    detail: str
    status: str
    candidate_fact: bool
    external_write: bool
    created_at: str

    def validate(self) -> None:
        if self.handoff_kind not in COMMUNICATION_HANDOFF_KINDS:
            raise ValueError("沟通交接类型无效")
        if self.status != "proposed":
            raise ValueError("HR 新问题只能先生成待审阅交接项")
        if self.candidate_fact:
            raise ValueError("HR 新问题不能自动成为候选人事实")
        if self.external_write:
            raise ValueError("沟通交接不能产生外部写入")
        _require_sha256(self.source_message_fingerprint, "交接来源消息")
        if not _clean_text(self.topic, label="交接主题", maximum=300):
            raise ValueError("交接主题不能为空")
        if not _clean_text(self.detail, label="交接详情", maximum=1200):
            raise ValueError("交接详情不能为空")
