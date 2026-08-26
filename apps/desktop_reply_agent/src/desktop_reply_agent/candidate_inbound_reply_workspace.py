from __future__ import annotations

import re
from collections.abc import Mapping
from urllib.parse import urlsplit, urlunsplit

from .candidate_automation_store import CandidateAutomationStore
from .candidate_conversation_identity import (
    compatible_bound_identity,
    exact_identity_match,
    normalized_identity,
)
from .candidate_evidence import CandidateEvidenceService
from .candidate_reply_intent import (
    classify_inbound_reply_intent,
    inbound_reply_priority,
)
from .career_models import JobOpportunity
from .career_store import CareerRepository

OPEN_REPLY_STATUSES = frozenset(
    {
        "needs_draft",
        "ready_for_automation",
        "needs_user",
        "awaiting_external_authorization",
        "blocked",
        "manual_review",
        "executing",
        "reconciliation_pending",
    }
)

_WINDOWS_PATH = re.compile(r"(?i)(?:[a-z]:\\|\\\\)[^\s<>\"']+")
_LOCAL_UNIX_PATH = re.compile(
    r"(?i)(?:/users/|/home/|/var/|/private/|/tmp/)[^\s<>\"']+"
)
_EMAIL = re.compile(r"(?i)\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b")
_PHONE = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")


def _compact(value: object, maximum: int = 2000) -> str:
    text = " ".join(str(value or "").split())[:maximum]
    text = _WINDOWS_PATH.sub("[本地路径已隐藏]", text)
    text = _LOCAL_UNIX_PATH.sub("[本地路径已隐藏]", text)
    text = _EMAIL.sub("[邮箱已隐藏]", text)
    return _PHONE.sub("[手机号已隐藏]", text)


def _public_url(value: object) -> str:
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


class InboundReplyIntentClassifier:
    """Deterministic first-pass routing for one real recruiter message."""

    @staticmethod
    def classify(message: object) -> str:
        return classify_inbound_reply_intent(message)


class CandidateInboundReplyWorkspaceService:
    """Bind a real inbound message to one job and build a safe reply packet.

    Recruiter display names are labels only.  They are never used as a unique
    lookup key because different employers can have the same recruiter name.
    """

    def __init__(
        self,
        repository: CareerRepository,
        store: CandidateAutomationStore,
    ) -> None:
        self.repository = repository
        self.store = store
        self.evidence = CandidateEvidenceService(repository)

    def _resolve_conversation(
        self,
        conversation: Mapping[str, object],
        *,
        bind_if_verified: bool = False,
    ) -> dict[str, object]:
        conversation_id = str(conversation.get("conversation_id", "")).strip()
        bound_id = str(conversation.get("opportunity_id", "")).strip()
        company_name = str(conversation.get("company_name", "")).strip()
        job_title = str(conversation.get("job_title", "")).strip()
        recruiter_name = str(conversation.get("recruiter_name", "")).strip()

        opportunity: JobOpportunity | None = None
        source = ""
        if bound_id:
            opportunity = self.repository.get_opportunity(bound_id)
            source = "stored_conversation_binding"
            if opportunity is None:
                return {
                    "status": "identity_conflict",
                    "reason": "会话保存的岗位标识已不存在，必须人工重新核对",
                    "source": source,
                    "opportunity": None,
                }
        elif conversation_id.startswith("initial_outreach:"):
            candidate_id = conversation_id.split(":", 1)[1].strip()
            opportunity = self.repository.get_opportunity(candidate_id)
            source = "confirmed_outreach_conversation_id"
        if opportunity is None and company_name and job_title:
            matches = [
                item
                for item in self.repository.list_opportunities()
                if exact_identity_match(item.company_name, company_name)
                and exact_identity_match(item.job_title, job_title)
            ]
            if len(matches) == 1:
                opportunity = matches[0]
                source = "unique_exact_company_job"

        if opportunity is None:
            return {
                "status": "unresolved",
                "reason": "公司与岗位组合不能唯一定位；招聘者姓名不会被当作唯一键",
                "source": source,
                "opportunity": None,
            }
        if not compatible_bound_identity(company_name, opportunity.company_name):
            return {
                "status": "identity_conflict",
                "reason": "会话公司与本地岗位公司不一致，禁止自动错绑",
                "source": source,
                "opportunity": opportunity,
            }
        if not compatible_bound_identity(job_title, opportunity.job_title):
            return {
                "status": "identity_conflict",
                "reason": "会话岗位与本地岗位名称不一致，禁止自动错绑",
                "source": source,
                "opportunity": opportunity,
            }
        if not bound_id and bind_if_verified:
            self.store.bind_conversation_opportunity(
                conversation_id,
                opportunity.opportunity_id,
            )
        recruiter_changed = bool(
            recruiter_name
            and opportunity.recruiter_name
            and not exact_identity_match(recruiter_name, opportunity.recruiter_name)
        )
        return {
            "status": "review_required" if recruiter_changed else "verified",
            "reason": (
                "公司与岗位已唯一绑定，但招聘者显示名发生变化；可能是同公司交接"
                if recruiter_changed
                else "已通过会话标识、公司与岗位复合身份完成绑定"
            ),
            "source": source,
            "opportunity": opportunity,
        }

    @staticmethod
    def _office_address(research: list[object]) -> dict[str, str]:
        for item in research:
            category = normalized_identity(getattr(item, "category", ""))
            summary = str(getattr(item, "summary", ""))
            claim_type = str(getattr(item, "claim_type", ""))
            location_signal = category in {
                "address", "location", "office", "workplace", "地址", "地点", "办公地址",
            } or any(term in summary for term in ("办公地址", "公司地址", "工作地址"))
            if location_signal and claim_type == "verified_fact":
                return {
                    "status": "verified",
                    "text": _compact(summary, 500),
                    "evidenceId": str(getattr(item, "evidence_id", "")),
                    "sourceUrl": _public_url(getattr(item, "source_url", "")),
                }
        return {
            "status": "unknown",
            "text": "尚无已核验的详细办公地址",
            "evidenceId": "",
            "sourceUrl": "",
        }

    def _candidate_evidence(
        self,
        *,
        intent: str,
        message: str,
        opportunity: JobOpportunity,
        requirements: list[object],
    ) -> list[dict[str, object]]:
        if intent not in {
            "project_question",
            "technical_question",
            "experience_question",
        }:
            return []
        snapshot = self.evidence.confirmed_snapshot(
            "primary",
            purpose="recruiter_chat",
        )
        inbound = _compact(message, 4000).casefold()
        job_context = " ".join(
            (
                opportunity.job_title,
                opportunity.jd_text,
                opportunity.role_responsibilities,
                *(
                    str(getattr(item, "canonical_name", ""))
                    + " "
                    + str(getattr(item, "requirement_text", ""))
                    for item in requirements
                ),
            )
        ).casefold()
        scored: list[tuple[int, str, dict[str, object], list[str]]] = []
        claims = snapshot.get("claims", [])
        for raw in claims if isinstance(claims, list) else []:
            if not isinstance(raw, Mapping):
                continue
            terms = [
                _compact(item, 120).casefold()
                for item in (
                    raw.get("canonicalName", ""),
                    *(raw.get("skills", []) if isinstance(raw.get("skills"), list) else []),
                    *(raw.get("technicalStack", []) if isinstance(raw.get("technicalStack"), list) else []),
                    *(raw.get("tags", []) if isinstance(raw.get("tags"), list) else []),
                )
                if _compact(item, 120)
            ]
            matched_message = sorted({term for term in terms if term in inbound})
            matched_job = sorted({term for term in terms if term in job_context})
            evidence_type = str(raw.get("evidenceType", ""))
            claim_type = str(raw.get("claimType", ""))
            score = 8 * len(matched_message) + 2 * len(matched_job)
            if intent == "project_question" and evidence_type in {"project", "publication"}:
                score += 3
            if intent == "technical_question" and claim_type in {"skill", "experience", "quantified_result"}:
                score += 2
            if intent == "experience_question" and claim_type in {"experience", "responsibility", "achievement"}:
                score += 2
            if score <= 0:
                continue
            scored.append(
                (
                    score,
                    str(raw.get("evidenceId", "")),
                    {
                        "claimId": _compact(raw.get("claimId", ""), 120),
                        "evidenceId": _compact(raw.get("evidenceId", ""), 120),
                        "evidenceType": _compact(evidence_type, 80),
                        "title": _compact(raw.get("title", ""), 300),
                        "claimType": _compact(claim_type, 80),
                        "statement": _compact(raw.get("statement", ""), 1000),
                        "skills": [_compact(item, 120) for item in raw.get("skills", [])[:20]],
                        "technicalStack": [
                            _compact(item, 120) for item in raw.get("technicalStack", [])[:20]
                        ],
                        "metrics": [_compact(item, 200) for item in raw.get("metrics", [])[:10]],
                        "whyRelevant": (
                            "命中当前消息：" + "、".join(matched_message)
                            if matched_message
                            else "命中当前岗位要求：" + "、".join(matched_job)
                        ),
                        "confirmedAtomicClaim": True,
                    },
                    matched_message,
                )
            )
        scored.sort(key=lambda item: (-item[0], -len(item[3]), item[1], str(item[2]["claimId"])))
        selected: list[dict[str, object]] = []
        used_evidence: set[str] = set()
        for _score, evidence_id, payload, _matched in scored:
            if evidence_id in used_evidence:
                continue
            used_evidence.add(evidence_id)
            selected.append(payload)
            if len(selected) >= 3:
                break
        return selected

    def _item(
        self,
        queue_item: Mapping[str, object],
        conversations: Mapping[str, Mapping[str, object]],
    ) -> dict[str, object]:
        conversation_id = str(queue_item.get("conversation_id", ""))
        conversation = conversations.get(conversation_id, queue_item)
        resolution = self._resolve_conversation(conversation)
        opportunity = resolution.get("opportunity")
        message_text = str(queue_item.get("trigger_message_text", ""))
        message_fingerprint = str(queue_item.get("trigger_message_fingerprint", ""))
        received_at = str(queue_item.get("trigger_observed_at", ""))
        intent = InboundReplyIntentClassifier.classify(message_text)
        priority = int(
            queue_item.get("priority", 0) or inbound_reply_priority(intent)
        )
        messages = self.store.list_conversation_messages(conversation_id, limit=50)
        can_create = resolution["status"] == "verified" and isinstance(
            opportunity,
            JobOpportunity,
        )
        requirements = (
            self.repository.list_job_requirements(opportunity.opportunity_id)
            if isinstance(opportunity, JobOpportunity)
            else []
        )
        research = (
            self.repository.list_research_evidence_context(opportunity.opportunity_id)
            if isinstance(opportunity, JobOpportunity)
            else []
        )
        recommended = (
            self._candidate_evidence(
                intent=intent,
                message=message_text,
                opportunity=opportunity,
                requirements=requirements,
            )
            if isinstance(opportunity, JobOpportunity)
            else []
        )
        research_projection = [
            {
                "evidenceId": _compact(getattr(item, "evidence_id", ""), 120),
                "category": _compact(getattr(item, "category", ""), 100),
                "factType": _compact(getattr(item, "claim_type", ""), 80),
                "sourceTitle": _compact(getattr(item, "source_title", ""), 300),
                "sourceUrl": _public_url(getattr(item, "source_url", "")),
                "summary": _compact(getattr(item, "summary", ""), 700),
            }
            for item in research
            if str(getattr(item, "claim_type", "")) in {"verified_fact", "reported_claim"}
        ][:10]
        opportunity_id = opportunity.opportunity_id if isinstance(opportunity, JobOpportunity) else ""
        return {
            "replyId": _compact(queue_item.get("reply_id", ""), 120),
            "status": _compact(queue_item.get("status", ""), 80),
            "riskLevel": _compact(queue_item.get("risk_level", ""), 80),
            "conversationId": _compact(conversation_id, 240),
            "platformConversationId": _compact(
                conversation.get("platform_conversation_id", conversation_id),
                240,
            ),
            "platformId": _compact(conversation.get("platform_id", ""), 80),
            "accountScope": _compact(conversation.get("account_scope", ""), 240),
            "conversationIdentityFingerprint": _compact(
                conversation.get("identity_fingerprint", ""),
                64,
            ),
            "recruiterName": _compact(conversation.get("recruiter_name", ""), 200),
            "companyName": _compact(conversation.get("company_name", ""), 300),
            "jobTitle": _compact(conversation.get("job_title", ""), 300),
            "opportunityId": _compact(opportunity_id, 240),
            "messageFingerprint": _compact(message_fingerprint, 64),
            "messageKey": _compact(queue_item.get("trigger_message_key", ""), 64),
            "messageText": _compact(message_text, 2000),
            "receivedAt": _compact(received_at, 80),
            "intent": intent,
            "priority": priority,
            "binding": {
                "status": resolution["status"],
                "reason": _compact(resolution["reason"], 500),
                "source": _compact(resolution["source"], 120),
                "recruiterNameUsedAsKey": False,
            },
            "canCreateDraft": can_create,
            "draftPrefill": (
                {
                    "opportunityId": opportunity_id,
                    "conversationKey": conversation_id,
                    "inboundMessageId": message_fingerprint,
                    "messageText": _compact(message_text, 4000),
                    "receivedAt": _compact(received_at, 80),
                    "tone": "professional_technical",
                    "selectedCandidateClaimIds": [
                        str(item["claimId"]) for item in recommended
                    ],
                    "selectedResearchEvidenceIds": [
                        str(item["evidenceId"])
                        for item in research_projection[:3]
                    ],
                }
                if can_create
                else None
            ),
            "opportunity": (
                {
                    "city": _compact(opportunity.city, 200),
                    "salary": _compact(opportunity.salary_text, 200),
                    "publishedAt": _compact(opportunity.published_at, 80),
                    "sourceUrl": _public_url(opportunity.source_url),
                    "jdExcerpt": _compact(opportunity.jd_text, 1500),
                    "responsibilities": _compact(opportunity.role_responsibilities, 1200),
                    "officeAddress": self._office_address(research),
                }
                if isinstance(opportunity, JobOpportunity)
                else None
            ),
            "requirements": [
                {
                    "requirementId": _compact(getattr(item, "requirement_id", ""), 120),
                    "category": _compact(getattr(item, "category", ""), 80),
                    "name": _compact(getattr(item, "canonical_name", ""), 200),
                    "text": _compact(getattr(item, "requirement_text", ""), 600),
                    "importance": _compact(getattr(item, "importance", ""), 80),
                }
                for item in requirements[:20]
            ],
            "companyResearch": research_projection,
            "recommendedCandidateEvidence": recommended,
            "messageHistory": [
                {
                    "fingerprint": _compact(item.get("message_fingerprint", ""), 64),
                    "direction": _compact(item.get("direction", ""), 40),
                    "text": _compact(item.get("message_text", ""), 2000),
                    "observedAt": _compact(item.get("observed_at", ""), 80),
                    "platformTimeText": _compact(item.get("platform_time_text", ""), 80),
                    "baseline": bool(item.get("is_baseline", 0)),
                }
                for item in messages
            ],
            "externalWrite": False,
        }

    def workspace(self, limit: int = 100) -> dict[str, object]:
        conversations = {
            str(item.get("conversation_id", "")): item
            for item in self.store.list_conversations(limit=max(limit, 100))
        }
        open_items = [
            item
            for item in self.store.list_reply_queue(limit=max(limit, 100))
            if str(item.get("status", "")) in OPEN_REPLY_STATUSES
        ]
        open_items.sort(
            key=lambda item: (
                int(item.get("priority", 0) or 0),
                str(item.get("trigger_observed_at", "")),
                str(item.get("created_at", "")),
            ),
            reverse=True,
        )
        items = [
            self._item(item, conversations)
            for item in open_items[: max(1, min(int(limit), 200))]
        ]
        return {
            "attentionRequired": bool(items),
            "preemptOutbound": bool(items),
            "openCount": len(items),
            "items": items,
            "identityPolicy": (
                "platform + account_scope + conversation_id + company + job + "
                "message_key"
            ),
            "recruiterNameLookupAllowed": False,
            "externalWrite": False,
        }

    def validate_draft_binding(
        self,
        *,
        opportunity_id: str,
        conversation_id: str,
        message_fingerprint: str,
        message_text: str,
        received_at: str,
    ) -> None:
        conversations = {
            str(item.get("conversation_id", "")): item
            for item in self.store.list_conversations(limit=1000)
        }
        conversation = conversations.get(conversation_id)
        if conversation is None:
            raise ValueError("入站会话不存在，禁止仅凭招聘者姓名创建回复草稿")
        resolution = self._resolve_conversation(
            conversation,
            bind_if_verified=True,
        )
        opportunity = resolution.get("opportunity")
        if resolution.get("status") != "verified" or not isinstance(
            opportunity,
            JobOpportunity,
        ):
            raise ValueError(str(resolution.get("reason", "入站会话身份未核验")))
        if opportunity.opportunity_id != opportunity_id:
            raise ValueError("草稿岗位与入站会话绑定岗位不一致")
        messages = self.store.list_conversation_messages(conversation_id, limit=1000)
        matching = [
            item
            for item in messages
            if str(item.get("message_fingerprint", "")) == message_fingerprint
            and str(item.get("direction", "")) == "recruiter"
        ]
        if len(matching) != 1:
            raise ValueError("HR 消息指纹不能唯一定位到该会话")
        message = matching[0]
        if str(message.get("conversation_identity_fingerprint", "")) != str(
            conversation.get("identity_fingerprint", "")
        ):
            raise ValueError("HR 消息记录与当前平台账号会话身份不一致")
        if " ".join(str(message.get("message_text", "")).split()) != " ".join(message_text.split()):
            raise ValueError("HR 消息正文与本地指纹绑定内容不一致")
        if received_at.strip() != str(message.get("observed_at", "")).strip():
            raise ValueError("HR 消息接收时间与本地记录不一致")
        active = [
            item
            for item in self.store.list_reply_queue(limit=1000)
            if str(item.get("conversation_id", "")) == conversation_id
            and str(item.get("trigger_message_fingerprint", "")) == message_fingerprint
            and str(item.get("status", "")) in OPEN_REPLY_STATUSES
        ]
        if len(active) != 1:
            raise ValueError("该消息已被更新、处理或替代，请刷新工作台")
        if str(active[0].get("trigger_message_key", "")) != str(
            message.get("message_key", "")
        ):
            raise ValueError("HR 消息复合键与回复队列不一致，请重新同步")

    def has_conversation(self, conversation_id: str) -> bool:
        normalized_id = conversation_id.strip()
        if not normalized_id:
            return False
        return any(
            str(item.get("conversation_id", "")) == normalized_id
            for item in self.store.list_conversations(limit=1000)
        )
