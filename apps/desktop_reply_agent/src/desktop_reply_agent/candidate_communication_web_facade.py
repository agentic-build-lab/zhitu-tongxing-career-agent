from __future__ import annotations

import re
from typing import Any, Iterable, Mapping
from urllib.parse import urlsplit, urlunsplit

from .candidate_communication_models import (
    COMMUNICATION_TONE_LABELS,
    COMMUNICATION_TONES,
    QUEUE_CONSEQUENCE,
    SENSITIVE_CONFIRMATION_FIELDS,
    CandidateCommunicationDraft,
    CandidateCommunicationVersion,
    message_fingerprint,
    stable_fingerprint,
)
from .candidate_communication_service import CandidateCommunicationCenterService
from .candidate_automation_store import CandidateAutomationStore
from .candidate_communication_execution_bridge import (
    CandidateCommunicationExecutionBridge,
)
from .candidate_evidence import CandidateEvidenceService
from .candidate_inbound_reply_workspace import (
    CandidateInboundReplyWorkspaceService,
)
from .career_store import CareerRepository


CANDIDATE_COMMUNICATION_WEB_CONTRACT = "candidate_communication_web_v1"

_IDENTIFIER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9:._-]{0,239}$")
_WINDOWS_PATH = re.compile(r"(?i)(?:[a-z]:\\|\\\\)[^\s<>\"']+")
_LOCAL_UNIX_PATH = re.compile(
    r"(?i)(?:/users/|/home/|/var/|/private/|/tmp/)[^\s<>\"']+"
)
_EMAIL = re.compile(r"(?i)\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b")
_PHONE = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")
_IDENTITY = re.compile(r"(?<!\d)\d{17}[0-9Xx](?!\d)")
_LONG_SECRET = re.compile(r"\b[A-Za-z0-9_-]{40,}\b")

_PRIVATE_OUTPUT_KEYS = frozenset(
    {
        "path",
        "localPath",
        "sourcePath",
        "absolutePath",
        "pendingHypotheses",
        "inboundMessage",
        "sampleText",
        "profileId",
    }
)


def _strict_object(
    value: object,
    *,
    label: str,
    required: Iterable[str] = (),
    optional: Iterable[str] = (),
) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise ValueError(f"{label}必须是对象")
    payload = {str(key): item for key, item in value.items()}
    allowed = set(required) | set(optional)
    unknown = sorted(set(payload) - allowed)
    if unknown:
        raise ValueError(f"{label}包含未知字段：" + "、".join(unknown[:10]))
    missing = sorted(key for key in required if key not in payload)
    if missing:
        raise ValueError(f"{label}缺少字段：" + "、".join(missing))
    return payload


def _string(
    value: object,
    *,
    label: str,
    maximum: int,
    allow_empty: bool = False,
) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{label}必须是字符串")
    normalized = " ".join(value.split())
    if not normalized and not allow_empty:
        raise ValueError(f"{label}不能为空")
    if len(normalized) > maximum:
        raise ValueError(f"{label}不能超过{maximum}个字符")
    return normalized


def _identifier(value: object, label: str) -> str:
    identifier = _string(value, label=label, maximum=240)
    if not _IDENTIFIER.fullmatch(identifier):
        raise ValueError(f"{label}格式无效")
    return identifier


def _integer(value: object, *, label: str, minimum: int = 1) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise ValueError(f"{label}必须是不小于{minimum}的整数")
    return value


def _strings(
    value: object,
    *,
    label: str,
    maximum_items: int,
    maximum_length: int,
) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, list):
        raise ValueError(f"{label}必须是数组")
    if len(value) > maximum_items:
        raise ValueError(f"{label}最多包含{maximum_items}项")
    items: list[str] = []
    for raw in value:
        item = _string(raw, label=label, maximum=maximum_length)
        if item not in items:
            items.append(item)
    return tuple(items)


def _fingerprint(value: object, label: str) -> str:
    fingerprint = _string(value, label=label, maximum=64)
    if not re.fullmatch(r"[0-9a-f]{64}", fingerprint):
        raise ValueError(f"{label}必须是小写 SHA-256 指纹")
    return fingerprint


def _public_text(value: object, maximum: int = 1200) -> str:
    text = " ".join(str(value or "").split())[:maximum]
    text = _WINDOWS_PATH.sub("[本地路径已隐藏]", text)
    text = _LOCAL_UNIX_PATH.sub("[本地路径已隐藏]", text)
    text = _EMAIL.sub("[邮箱已隐藏]", text)
    text = _PHONE.sub("[手机号已隐藏]", text)
    text = _IDENTITY.sub("[身份号码已隐藏]", text)
    text = _LONG_SECRET.sub("[敏感值已隐藏]", text)
    return text


def _public_url(value: object) -> str:
    """Expose only a public HTTP(S) location, never credentials or query secrets."""
    try:
        parts = urlsplit(str(value or "").strip())
    except ValueError:
        return ""
    if parts.scheme not in {"http", "https"} or not parts.hostname:
        return ""
    try:
        host = parts.hostname.encode("idna").decode("ascii")
        port = f":{parts.port}" if parts.port is not None else ""
    except (UnicodeError, ValueError):
        return ""
    return urlunsplit((parts.scheme, f"{host}{port}", parts.path, "", ""))


def _assert_public_projection(value: object, *, key: str = "") -> None:
    if key in _PRIVATE_OUTPUT_KEYS:
        raise RuntimeError(f"候选人沟通公开投影包含私密字段：{key}")
    if isinstance(value, Mapping):
        for nested_key, nested_value in value.items():
            _assert_public_projection(nested_value, key=str(nested_key))
        return
    if isinstance(value, (list, tuple)):
        for item in value:
            _assert_public_projection(item, key=key)
        return
    if isinstance(value, str) and (
        _WINDOWS_PATH.search(value) or _LOCAL_UNIX_PATH.search(value)
    ):
        raise RuntimeError("候选人沟通公开投影包含本地路径")


class CandidateCommunicationWebFacade:
    """Strict candidate-only Web DTO boundary for the v19 communication core."""

    def __init__(
        self,
        career_repository: CareerRepository,
        *,
        communication_service: CandidateCommunicationCenterService | None = None,
        automation_store: CandidateAutomationStore | None = None,
    ) -> None:
        self.career_repository = career_repository
        self.service = communication_service or CandidateCommunicationCenterService(
            career_repository
        )
        self.repository = self.service.repository
        self.execution_bridge = (
            CandidateCommunicationExecutionBridge(self.repository, automation_store)
            if automation_store is not None
            else None
        )
        self.inbound_workspace = (
            CandidateInboundReplyWorkspaceService(
                career_repository,
                automation_store,
            )
            if automation_store is not None
            else None
        )

    @staticmethod
    def _safety_projection() -> dict[str, Any]:
        return {
            "candidateOnly": True,
            "localDraftOnlyUntilUserApproval": True,
            "runtimeEnabled": False,
            "externalExecutionEnabled": False,
            "hrSendEnabled": False,
            "externalWrite": False,
            "unconfirmedHypothesesIncludedInBody": False,
            "privateValuesExposed": False,
        }

    @staticmethod
    def _style_projection(profile: object) -> dict[str, Any]:
        return {
            "sampleCount": int(getattr(profile, "sample_count", 0)),
            "averageLength": int(getattr(profile, "average_length", 0)),
            "greetingRate": float(getattr(profile, "greeting_rate", 0)),
            "averageSentenceLength": int(
                getattr(profile, "average_sentence_length", 0)
            ),
            "professionalLevel": str(
                getattr(profile, "professional_level", "professional")
            ),
            "bulletRate": float(getattr(profile, "bullet_rate", 0)),
            "fingerprint": str(getattr(profile, "fingerprint", "")),
            "allowedSources": ["user_provided", "approved_history"],
        }

    def _research_references(
        self,
        draft: CandidateCommunicationDraft,
        version: CandidateCommunicationVersion,
    ) -> list[dict[str, Any]]:
        evidence = {
            item.evidence_id: item
            for item in self.career_repository.list_research_evidence_context(
                draft.opportunity_id
            )
        }
        references: list[dict[str, Any]] = []
        for evidence_id in version.content.research_evidence_ids:
            item = evidence.get(evidence_id)
            if item is None:
                references.append(
                    {
                        "evidenceId": evidence_id,
                        "status": "stale",
                        "factType": "unknown",
                        "sourceTitle": "证据已变化，请重新生成",
                        "sourceUrl": "",
                        "summary": "",
                    }
                )
                continue
            source_url = _public_url(item.source_url)
            references.append(
                {
                    "evidenceId": item.evidence_id,
                    "status": "active",
                    "factType": item.claim_type,
                    "sourceTitle": _public_text(item.source_title, 300),
                    "sourceUrl": source_url,
                    "summary": _public_text(item.summary, 600),
                }
            )
        return references

    def _requirement_references(
        self,
        draft: CandidateCommunicationDraft,
        version: CandidateCommunicationVersion,
    ) -> list[dict[str, Any]]:
        requirements = {
            item.requirement_id: item
            for item in self.career_repository.list_job_requirements(
                draft.opportunity_id
            )
        }
        return [
            {
                "requirementId": requirement_id,
                "label": _public_text(
                    requirements[requirement_id].canonical_name,
                    200,
                )
                if requirement_id in requirements
                else "要求已变化，请重新生成",
                "status": "active" if requirement_id in requirements else "stale",
                "candidateFact": False,
            }
            for requirement_id in version.content.requirement_ids
        ]

    @staticmethod
    def _safe_content(version: CandidateCommunicationVersion) -> dict[str, Any]:
        content = version.content
        sensitive = bool(content.required_confirmations)
        safe_evidence = [
            (
                "已确认的敏感候选人声明（具体值不在公开 DTO 中返回）"
                if sensitive
                else _public_text(statement, 1000)
            )
            for statement in content.related_evidence
        ]
        safe_body = "\n".join(
            part
            for part in (
                _public_text(content.direct_response, 500),
                "；".join(safe_evidence),
                _public_text(content.company_connection, 800),
                _public_text(content.light_question, 300),
            )
            if part
        )
        return {
            "structure": [
                {
                    "key": "direct_response",
                    "label": "直接回应",
                    "text": _public_text(content.direct_response, 500),
                },
                {
                    "key": "related_evidence",
                    "label": "相关证据",
                    "items": safe_evidence,
                },
                {
                    "key": "company_connection",
                    "label": "企业连接",
                    "text": _public_text(content.company_connection, 800),
                },
                {
                    "key": "light_question",
                    "label": "轻量提问",
                    "text": _public_text(content.light_question, 300),
                },
            ],
            "bodyText": safe_body,
            "bodyContainsMaskedSensitiveValues": sensitive,
            "candidateClaimReferences": [
                {
                    "claimId": claim_id,
                    "statement": safe_evidence[index],
                    "confirmedAtomicClaim": True,
                    "allowedPurpose": "recruiter_chat",
                    "sensitiveValueMasked": sensitive,
                }
                for index, claim_id in enumerate(content.candidate_claim_ids)
            ],
            "missingFacts": [
                _public_text(item, 500) for item in content.missing_facts
            ],
            "hypothesisReview": {
                "count": len(content.pending_hypotheses),
                "items": [
                    {
                        "reference": f"pending-hypothesis-{index + 1}",
                        "status": "awaiting_user_confirmation",
                        "includedInBody": False,
                        "textExposed": False,
                    }
                    for index in range(len(content.pending_hypotheses))
                ],
            },
            "requirementHandoffs": [
                _public_text(item, 500) for item in content.requirement_handoffs
            ],
            "learningHandoffs": [
                _public_text(item, 500) for item in content.learning_handoffs
            ],
            "requiredConfirmations": [
                {
                    "field": field,
                    "confirmed": field in content.confirmed_sensitive_fields,
                }
                for field in content.required_confirmations
            ],
        }

    def _draft_projection(
        self,
        draft: CandidateCommunicationDraft,
        version: CandidateCommunicationVersion,
    ) -> dict[str, Any]:
        queue = self.repository.get_queue_intent(draft.draft_id)
        versions = self.repository.list_versions(draft.draft_id)
        events = self.repository.list_events(draft.draft_id)
        handoffs = self.repository.list_handoffs(draft.draft_id)
        candidate_snapshot = CandidateEvidenceService(
            self.career_repository
        ).confirmed_snapshot(draft.profile_id, purpose="recruiter_chat")
        available_claims: list[dict[str, Any]] = []
        for raw in candidate_snapshot.get("claims", []):
            if not isinstance(raw, Mapping):
                continue
            claim_id = str(raw.get("claimId", "")).strip()
            if not claim_id:
                continue
            tags = {
                str(item).strip()
                for item in raw.get("tags", [])
                if str(item).strip()
            } if isinstance(raw.get("tags", []), list) else set()
            sensitive_fields = sorted(tags & SENSITIVE_CONFIRMATION_FIELDS)
            statement = (
                "已确认的敏感候选人声明（具体值不在公开 DTO 中返回）"
                if sensitive_fields
                else _public_text(raw.get("statement", ""), 1000)
            )
            available_claims.append(
                {
                    "claimId": claim_id,
                    "claimType": _public_text(raw.get("claimType", "other"), 80),
                    "statement": statement,
                    "sensitiveFields": sensitive_fields,
                    "confirmedAtomicClaim": True,
                    "allowedPurpose": "recruiter_chat",
                }
            )
        all_research = self.career_repository.list_research_evidence_context(
            draft.opportunity_id
        )
        available_research = [
            {
                "evidenceId": item.evidence_id,
                "factType": item.claim_type,
                "sourceTitle": _public_text(item.source_title, 300),
                "sourceUrl": _public_url(item.source_url),
                "summary": _public_text(item.summary, 600),
            }
            for item in all_research
            if item.claim_type in {"verified_fact", "reported_claim"}
        ]
        projection = {
            "contractVersion": CANDIDATE_COMMUNICATION_WEB_CONTRACT,
            "draft": {
                "draftId": draft.draft_id,
                "opportunityId": draft.opportunity_id,
                "conversationBindingFingerprint": stable_fingerprint(
                    {"conversation": draft.conversation_key}
                ),
                "inboundMessageFingerprint": draft.inbound_message_fingerprint,
                "inboundReceivedAt": draft.inbound_received_at,
                "questionCategory": draft.question_category,
                "communicationKind": draft.communication_kind,
                "status": draft.status,
                "currentVersionId": draft.current_version_id,
                "revision": draft.revision,
                "createdAt": draft.created_at,
                "updatedAt": draft.updated_at,
            },
            "version": {
                "versionId": version.version_id,
                "versionNumber": version.version_number,
                "parentVersionId": version.parent_version_id,
                "changeKind": version.change_kind,
                "tone": version.tone,
                "content": self._safe_content(version),
                "researchReferences": self._research_references(draft, version),
                "requirementReferences": self._requirement_references(draft, version),
                "qualityAudit": version.quality_audit.to_dict(),
                "contentFingerprint": version.content_fingerprint,
                "bindings": version.bindings.to_dict(),
                "createdBy": version.created_by,
                "createdAt": version.created_at,
            },
            "availableReferences": {
                "candidateClaims": available_claims,
                "researchEvidence": available_research,
                "candidateFactsFingerprint": str(
                    candidate_snapshot.get("fingerprint", "")
                ),
            },
            "versions": [
                {
                    "versionId": item.version_id,
                    "versionNumber": item.version_number,
                    "parentVersionId": item.parent_version_id,
                    "changeKind": item.change_kind,
                    "tone": item.tone,
                    "contentFingerprint": item.content_fingerprint,
                    "qualityBlockerCount": len(item.quality_audit.blockers),
                    "createdBy": item.created_by,
                    "createdAt": item.created_at,
                    "current": item.version_id == draft.current_version_id,
                }
                for item in versions
            ],
            "handoffs": [
                {
                    "handoffId": item.handoff_id,
                    "kind": item.handoff_kind,
                    "topic": _public_text(item.topic, 300),
                    "detail": _public_text(item.detail, 800),
                    "status": item.status,
                    "candidateFact": False,
                    "externalWrite": False,
                }
                for item in handoffs
            ],
            "events": [
                {
                    "sequence": item.event_sequence,
                    "type": item.event_type,
                    "actor": item.actor,
                    "fromStatus": item.from_status,
                    "toStatus": item.to_status,
                    "consequence": _public_text(item.consequence, 800),
                    "externalWrite": False,
                    "createdAt": item.created_at,
                }
                for item in events
            ],
            "queue": (
                {
                    "queueIntentId": queue.queue_intent_id,
                    "status": queue.status,
                    "consequence": queue.consequence,
                    "externalWrite": False,
                    "createdAt": queue.created_at,
                }
                if queue is not None
                else None
            ),
            "executionBridge": (
                self.execution_bridge.projection(draft.draft_id)
                if self.execution_bridge is not None
                else {
                    "applicable": draft.communication_kind == "hr_reply",
                    "linked": False,
                    "status": "automation_store_unavailable",
                    "requiresCurrentExternalAuthorization": True,
                    "externalWrite": False,
                }
            ),
            "approvalConsequence": QUEUE_CONSEQUENCE,
            "safety": self._safety_projection(),
            "externalWrite": False,
        }
        _assert_public_projection(projection)
        return projection

    def workspace(
        self,
        *,
        draft_id: str = "",
        conversation_key: str = "",
    ) -> dict[str, Any]:
        recent_drafts = self.repository.list_recent_drafts(
            profile_id="primary",
            limit=30,
        )
        draft: CandidateCommunicationDraft | None = None
        if draft_id:
            draft = self.repository.get_draft(_identifier(draft_id, "沟通草稿标识"))
        elif conversation_key:
            key = _identifier(conversation_key, "会话标识")
            draft = self.repository.get_latest_for_conversation(key)
        elif recent_drafts:
            draft = recent_drafts[0]
        if draft is not None and draft.profile_id != "primary":
            raise PermissionError(
                "沟通草稿不属于当前主候选人档案"
            )
        profile = self.repository.build_style_profile("primary")
        recent_projection: list[dict[str, Any]] = []
        for item in recent_drafts:
            opportunity = self.career_repository.get_opportunity(
                item.opportunity_id
            )
            item_version = self.repository.get_version(item.current_version_id)
            if item_version is None:
                raise RuntimeError("沟通草稿缺少当前版本")
            recent_projection.append(
                {
                    "draftId": item.draft_id,
                    "conversationKey": item.conversation_key,
                    "opportunityId": item.opportunity_id,
                    "companyName": _public_text(
                        opportunity.company_name if opportunity else "岗位已变化",
                        300,
                    ),
                    "jobTitle": _public_text(
                        opportunity.job_title if opportunity else "",
                        300,
                    ),
                    "communicationKind": item.communication_kind,
                    "tone": item_version.tone,
                    "status": item.status,
                    "revision": item.revision,
                    "inboundReceivedAt": item.inbound_received_at,
                    "current": draft is not None and item.draft_id == draft.draft_id,
                }
            )
        workspace: dict[str, Any] = {
            "contractVersion": CANDIDATE_COMMUNICATION_WEB_CONTRACT,
            "tones": [
                {"value": value, "label": COMMUNICATION_TONE_LABELS[value]}
                for value in sorted(COMMUNICATION_TONES)
            ],
            "styleProfile": self._style_projection(profile),
            "stateChain": self.service.state_chain(),
            "recentDrafts": recent_projection,
            "inbound": (
                self.inbound_workspace.workspace()
                if self.inbound_workspace is not None
                else {
                    "attentionRequired": False,
                    "preemptOutbound": False,
                    "openCount": 0,
                    "items": [],
                    "identityPolicy": (
                        "conversation_id + company + job + message_fingerprint"
                    ),
                    "recruiterNameLookupAllowed": False,
                    "externalWrite": False,
                }
            ),
            "workspace": None,
            "emptyState": draft is None,
            "emptyStateMessage": (
                "当前没有可审阅的 HR 沟通草稿。收到真实消息或主动保存首轮话术后再开始。"
                if draft is None
                else ""
            ),
            "safety": self._safety_projection(),
            "externalWrite": False,
        }
        if draft is not None:
            version = self.repository.get_current_version(draft.draft_id)
            if version is None:
                raise RuntimeError("沟通草稿缺少当前版本")
            workspace["workspace"] = self._draft_projection(draft, version)
        _assert_public_projection(workspace)
        return workspace

    def save_draft(self, raw_payload: object) -> dict[str, Any]:
        payload = _strict_object(
            raw_payload,
            label="保存沟通草稿请求",
            required=(
                "opportunityId",
                "conversationKey",
                "inboundMessageId",
                "inboundMessage",
                "inboundReceivedAt",
                "tone",
            ),
            optional=(
                "communicationKind",
                "selectedCandidateClaimIds",
                "selectedResearchEvidenceIds",
                "pendingHypotheses",
            ),
        )
        tone = _string(payload["tone"], label="沟通语气", maximum=80)
        if tone not in COMMUNICATION_TONES:
            raise ValueError("沟通语气无效")
        opportunity_id = _identifier(payload["opportunityId"], "岗位标识")
        conversation_key = _identifier(payload["conversationKey"], "会话标识")
        inbound_message_id = _identifier(payload["inboundMessageId"], "HR 消息标识")
        inbound_message = _string(
            payload["inboundMessage"],
            label="HR 消息",
            maximum=4000,
        )
        inbound_received_at = _string(
            payload["inboundReceivedAt"],
            label="HR 消息接收时间",
            maximum=80,
        )
        if (
            self.inbound_workspace is not None
            and self.inbound_workspace.has_conversation(conversation_key)
        ):
            self.inbound_workspace.validate_draft_binding(
                opportunity_id=opportunity_id,
                conversation_id=conversation_key,
                message_fingerprint=inbound_message_id,
                message_text=inbound_message,
                received_at=inbound_received_at,
            )
        result = self.service.create_draft(
            opportunity_id=opportunity_id,
            conversation_key=conversation_key,
            inbound_message_id=inbound_message_id,
            inbound_message=inbound_message,
            inbound_received_at=inbound_received_at,
            tone=tone,
            communication_kind=_string(
                payload.get("communicationKind", "hr_reply"),
                label="沟通类型",
                maximum=40,
            ),
            selected_candidate_claim_ids=(
                _strings(
                    payload["selectedCandidateClaimIds"],
                    label="候选人原子声明引用",
                    maximum_items=5,
                    maximum_length=120,
                )
                if "selectedCandidateClaimIds" in payload
                else None
            ),
            selected_research_evidence_ids=(
                _strings(
                    payload["selectedResearchEvidenceIds"],
                    label="企业证据引用",
                    maximum_items=5,
                    maximum_length=120,
                )
                if "selectedResearchEvidenceIds" in payload
                else None
            ),
            pending_hypotheses=_strings(
                payload.get("pendingHypotheses"),
                label="待核对假设",
                maximum_items=20,
                maximum_length=1000,
            ),
        )
        return self.workspace(draft_id=str(result["draft"]["draftId"]))

    def regenerate_draft(
        self,
        draft_id: str,
        raw_payload: object,
    ) -> dict[str, Any]:
        payload = _strict_object(
            raw_payload,
            label="重生成沟通草稿请求",
            required=("expectedRevision", "inboundMessage", "tone"),
            optional=(
                "selectedCandidateClaimIds",
                "selectedResearchEvidenceIds",
                "pendingHypotheses",
            ),
        )
        tone = _string(payload["tone"], label="沟通语气", maximum=80)
        if tone not in COMMUNICATION_TONES:
            raise ValueError("沟通语气无效")
        self.service.regenerate_draft(
            draft_id=_identifier(draft_id, "沟通草稿标识"),
            expected_revision=_integer(
                payload["expectedRevision"],
                label="草稿 CAS 版本",
            ),
            inbound_message=_string(
                payload["inboundMessage"],
                label="HR 消息",
                maximum=4000,
            ),
            tone=tone,
            selected_candidate_claim_ids=(
                _strings(
                    payload["selectedCandidateClaimIds"],
                    label="候选人原子声明引用",
                    maximum_items=5,
                    maximum_length=120,
                )
                if "selectedCandidateClaimIds" in payload
                else None
            ),
            selected_research_evidence_ids=(
                _strings(
                    payload["selectedResearchEvidenceIds"],
                    label="企业证据引用",
                    maximum_items=5,
                    maximum_length=120,
                )
                if "selectedResearchEvidenceIds" in payload
                else None
            ),
            pending_hypotheses=_strings(
                payload.get("pendingHypotheses"),
                label="待核对假设",
                maximum_items=20,
                maximum_length=1000,
            ),
        )
        return self.workspace(draft_id=draft_id)

    def edit_draft(
        self,
        draft_id: str,
        raw_payload: object,
    ) -> dict[str, Any]:
        payload = _strict_object(
            raw_payload,
            label="编辑沟通草稿请求",
            required=(
                "expectedRevision",
                "inboundMessage",
                "tone",
                "directResponse",
                "lightQuestion",
                "selectedCandidateClaimIds",
                "selectedResearchEvidenceIds",
                "confirmedSensitiveFields",
            ),
            optional=("pendingHypotheses",),
        )
        tone = _string(payload["tone"], label="沟通语气", maximum=80)
        if tone not in COMMUNICATION_TONES:
            raise ValueError("沟通语气无效")
        self.service.user_edit_draft(
            draft_id=_identifier(draft_id, "沟通草稿标识"),
            expected_revision=_integer(
                payload["expectedRevision"],
                label="草稿 CAS 版本",
            ),
            inbound_message=_string(
                payload["inboundMessage"],
                label="HR 消息",
                maximum=4000,
            ),
            tone=tone,
            direct_response=_string(
                payload["directResponse"],
                label="直接回应",
                maximum=500,
            ),
            light_question=_string(
                payload["lightQuestion"],
                label="轻量提问",
                maximum=300,
            ),
            selected_candidate_claim_ids=_strings(
                payload["selectedCandidateClaimIds"],
                label="候选人原子声明引用",
                maximum_items=5,
                maximum_length=120,
            ),
            selected_research_evidence_ids=_strings(
                payload["selectedResearchEvidenceIds"],
                label="企业证据引用",
                maximum_items=5,
                maximum_length=120,
            ),
            confirmed_sensitive_fields=_strings(
                payload["confirmedSensitiveFields"],
                label="本人确认项",
                maximum_items=6,
                maximum_length=80,
            ),
            pending_hypotheses=_strings(
                payload.get("pendingHypotheses"),
                label="待核对假设",
                maximum_items=20,
                maximum_length=1000,
            ),
        )
        return self.workspace(draft_id=draft_id)

    @staticmethod
    def _approval_request(raw_payload: object) -> dict[str, Any]:
        payload = _strict_object(
            raw_payload,
            label="批准入队请求",
            required=(
                "expectedRevision",
                "inboundMessage",
                "expectedContentFingerprint",
                "expectedCandidateFactsFingerprint",
                "expectedOpportunitySourceFingerprint",
                "expectedAnalysisContextFingerprint",
                "expectedInboundMessageFingerprint",
                "confirmedSensitiveFields",
            ),
        )
        return {
            "expected_revision": _integer(
                payload["expectedRevision"],
                label="草稿 CAS 版本",
            ),
            "inbound_message": _string(
                payload["inboundMessage"],
                label="HR 消息",
                maximum=4000,
            ),
            "expected_content_fingerprint": _fingerprint(
                payload["expectedContentFingerprint"],
                "正文指纹",
            ),
            "expected_candidate_facts_fingerprint": _fingerprint(
                payload["expectedCandidateFactsFingerprint"],
                "候选人事实指纹",
            ),
            "expected_opportunity_source_fingerprint": _fingerprint(
                payload["expectedOpportunitySourceFingerprint"],
                "岗位指纹",
            ),
            "expected_analysis_context_fingerprint": _fingerprint(
                payload["expectedAnalysisContextFingerprint"],
                "分析上下文指纹",
            ),
            "expected_inbound_message_fingerprint": _fingerprint(
                payload["expectedInboundMessageFingerprint"],
                "HR 消息指纹",
            ),
            "confirmed_sensitive_fields": _strings(
                payload["confirmedSensitiveFields"],
                label="本人确认项",
                maximum_items=6,
                maximum_length=80,
            ),
        }

    def approve_queue_preview(
        self,
        draft_id: str,
        raw_payload: object,
    ) -> dict[str, Any]:
        normalized_id = _identifier(draft_id, "沟通草稿标识")
        request = self._approval_request(raw_payload)
        draft = self.repository.get_draft(normalized_id)
        version = self.repository.get_current_version(normalized_id)
        if draft is None or version is None:
            raise ValueError("沟通草稿不存在")
        blockers: list[str] = []
        if draft.status != "local_draft":
            blockers.append("草稿已经批准入队")
        if draft.revision != request["expected_revision"]:
            blockers.append("草稿 CAS 版本已变化")
        for expected, current, label in (
            (
                request["expected_content_fingerprint"],
                version.content_fingerprint,
                "正文",
            ),
            (
                request["expected_candidate_facts_fingerprint"],
                version.bindings.candidate_facts_fingerprint,
                "候选人事实",
            ),
            (
                request["expected_opportunity_source_fingerprint"],
                version.bindings.opportunity_source_fingerprint,
                "岗位",
            ),
            (
                request["expected_analysis_context_fingerprint"],
                version.bindings.analysis_context_fingerprint,
                "分析上下文",
            ),
            (
                request["expected_inbound_message_fingerprint"],
                version.bindings.inbound_message_fingerprint,
                "HR 消息",
            ),
        ):
            if expected != current:
                blockers.append(f"{label}指纹不一致")
        if message_fingerprint(str(request["inbound_message"])) != version.bindings.inbound_message_fingerprint:
            blockers.append("当前 HR 消息与草稿绑定不一致")
        try:
            current_context = self.service.context_builder.build(
                opportunity_id=draft.opportunity_id,
                inbound_message=str(request["inbound_message"]),
                profile_id=draft.profile_id,
            )
            current_bindings = self.service._bindings(current_context)
            if current_bindings.analysis_context_fingerprint != version.bindings.analysis_context_fingerprint:
                blockers.append("候选人事实、岗位、企业证据或语言风格已经变化")
        except (RuntimeError, ValueError) as exc:
            blockers.append(_public_text(exc, 500))
        blockers.extend(_public_text(item, 500) for item in version.content.missing_facts)
        blockers.extend(_public_text(item, 500) for item in version.quality_audit.blockers)
        confirmed = tuple(request["confirmed_sensitive_fields"])
        if confirmed != version.content.confirmed_sensitive_fields:
            blockers.append("本人确认项与当前已审阅版本不一致")
        if not set(version.content.required_confirmations).issubset(confirmed):
            blockers.append("薪资、时间、联系方式、附件、身份或地点承诺尚未全部确认")
        if self.execution_bridge is not None and draft.communication_kind == "hr_reply":
            bridge_preview = self.execution_bridge.preview(draft.draft_id)
            blockers.extend(
                _public_text(item, 500)
                for item in bridge_preview.get("blockers", [])
            )
        preview = {
            "contractVersion": CANDIDATE_COMMUNICATION_WEB_CONTRACT,
            "draftId": draft.draft_id,
            "versionId": version.version_id,
            "expectedRevision": draft.revision,
            "canApprove": not blockers,
            "blockers": list(dict.fromkeys(blockers)),
            "nextStatus": "awaiting_unified_executor" if not blockers else "local_draft",
            "consequence": QUEUE_CONSEQUENCE,
            "wouldSendNow": False,
            "externalWrite": False,
            "safety": self._safety_projection(),
        }
        _assert_public_projection(preview)
        return preview

    def approve_for_queue(
        self,
        draft_id: str,
        raw_payload: object,
    ) -> dict[str, Any]:
        request = self._approval_request(raw_payload)
        preview = self.approve_queue_preview(draft_id, raw_payload)
        if preview["canApprove"] is not True:
            raise ValueError(
                "沟通草稿尚不能批准入队："
                + "；".join(map(str, preview["blockers"]))
            )
        self.service.approve_for_queue(
            draft_id=_identifier(draft_id, "沟通草稿标识"),
            actor="user",
            **request,
        )
        if self.execution_bridge is not None:
            draft = self.repository.get_draft(draft_id)
            if draft is not None and draft.communication_kind == "hr_reply":
                try:
                    self.execution_bridge.bridge_draft(draft_id)
                except (RuntimeError, ValueError):
                    # Approval is an immutable local fact. If the exact live
                    # binding changes in this narrow window, expose the blocked
                    # bridge projection instead of pretending it was rolled back.
                    pass
        return self.workspace(draft_id=draft_id)

    def save_style_sample(self, raw_payload: object) -> dict[str, Any]:
        payload = _strict_object(
            raw_payload,
            label="语言风格样本请求",
            required=("text",),
        )
        self.service.add_user_style_sample(
            _string(payload["text"], label="语言风格样本", maximum=4000),
            actor="user",
        )
        return self.workspace()
