from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterable
from datetime import datetime, timezone
from hashlib import sha256

from .candidate_automation_store import (
    DEFAULT_CANDIDATE_ACCOUNT_SCOPE,
    CandidateAutomationStore,
)
from .career_models import ApplicationStatus, JobOpportunity
from .career_store import CareerRepository

FUNNEL_STAGES = (
    "job_discovered",
    "job_verified",
    "research_ready",
    "outreach_ready",
    "application_confirmed",
    "first_outreach_confirmed",
    "recruiter_reply_observed",
    "qualified_reply_observed",
    "interview_invited",
    "interview_confirmed",
    "offer_received",
)

OUTCOME_EVENTS = frozenset(
    {
        "recruiter_reply_observed",
        "qualified_reply_observed",
        "resume_requested",
        "interview_invited",
        "interview_confirmed",
        "offer_received",
    }
)

RESUME_TERMS = ("简历", "附件", "resume", "邮箱")
INTERVIEW_TERMS = ("面试", "视频", "腾讯会议", "会议", "时间", "邀约")
REJECTION_TERMS = ("不合适", "不匹配", "暂不考虑", "已招到", "岗位关闭")


def _content_hash(value: str) -> str:
    return sha256(value.encode("utf-8")).hexdigest()


def _variant_for_message(message: str) -> str:
    length = len(message.strip())
    if length <= 120:
        return "short"
    if length <= 260:
        return "balanced"
    return "technical"


def _hour_bucket(value: str) -> str:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return "unknown"
    hour = parsed.astimezone(timezone.utc).hour
    if hour < 4:
        return "00-03_utc"
    if hour < 8:
        return "04-07_utc"
    if hour < 12:
        return "08-11_utc"
    if hour < 16:
        return "12-15_utc"
    if hour < 20:
        return "16-19_utc"
    return "20-23_utc"


def _is_qualified_reply(text: str) -> bool:
    normalized = " ".join(text.split()).casefold()
    if any(term in normalized for term in REJECTION_TERMS):
        return False
    if any(term in normalized for term in (*RESUME_TERMS, *INTERVIEW_TERMS)):
        return True
    greetings = {"你好", "您好", "在吗", "收到", "谢谢", "好的", "可以"}
    return len(normalized) >= 12 and normalized not in greetings


class CandidateConversionAttributionService:
    """Build a version-aware funnel from durable local and platform-confirmed facts.

    Reading a snapshot never mutates state. ``sync_from_local_truth`` is the
    explicit, idempotent local materialization step used by the standalone
    controller after it has reconciled platform outcomes.
    """

    def __init__(
        self,
        repository: CareerRepository,
        store: CandidateAutomationStore,
    ) -> None:
        self.repository = repository
        self.store = store

    def assign_outreach_variant(
        self,
        opportunity: JobOpportunity,
        *,
        platform_id: str,
        account_scope: str = DEFAULT_CANDIDATE_ACCOUNT_SCOPE,
    ) -> dict[str, object]:
        return self.store.get_or_create_outreach_assignment(
            experiment_id="first_outreach_length_v1",
            opportunity_id=opportunity.opportunity_id,
            platform_id=platform_id,
            account_scope=account_scope,
            variants=("short", "balanced", "technical"),
            dimensions={
                "company": opportunity.company_name,
                "jobTitle": opportunity.job_title,
                "searchDirectionIds": list(opportunity.search_direction_ids),
            },
        )

    def _record(
        self,
        *,
        event_type: str,
        opportunity_id: str,
        occurred_at: str,
        source_fingerprint: str,
        attribution: dict[str, object],
        platform_id: str = "",
        conversation_id: str = "",
        account_scope: str = "",
    ) -> None:
        self.store.record_conversion_event(
            event_type=event_type,
            opportunity_id=opportunity_id,
            platform_id=platform_id,
            account_scope=account_scope,
            conversation_id=conversation_id,
            source_fingerprint=source_fingerprint,
            occurred_at=occurred_at,
            attribution=attribution,
        )

    def sync_from_local_truth(self) -> dict[str, int]:
        before = len(self.store.list_conversion_events(limit=50_000))
        opportunities = {
            item.opportunity_id: item for item in self.repository.list_opportunities()
        }
        for opportunity in opportunities.values():
            base = {
                "company": opportunity.company_name,
                "jobTitle": opportunity.job_title,
                "jobSource": opportunity.source,
                "jobSourceExternalId": opportunity.source_external_id,
                "jdFingerprint": _content_hash(opportunity.jd_text.strip())
                if opportunity.jd_text.strip()
                else "",
                "searchDirectionIds": list(opportunity.search_direction_ids),
            }
            self._record(
                event_type="job_discovered",
                opportunity_id=opportunity.opportunity_id,
                occurred_at=opportunity.created_at,
                source_fingerprint=opportunity.opportunity_id,
                attribution=base,
                platform_id=opportunity.source,
            )
            if opportunity.data_quality_state == "qualified":
                self._record(
                    event_type="job_verified",
                    opportunity_id=opportunity.opportunity_id,
                    occurred_at=(opportunity.last_verified_at or opportunity.updated_at),
                    source_fingerprint=(
                        base["jdFingerprint"] or opportunity.opportunity_id
                    ),
                    attribution=base,
                    platform_id=opportunity.source,
                )
            research = self.repository.list_research_evidence_context(
                opportunity.opportunity_id
            )
            if research:
                evidence_ids = sorted(item.evidence_id for item in research)
                self._record(
                    event_type="research_ready",
                    opportunity_id=opportunity.opportunity_id,
                    occurred_at=min(item.captured_at for item in research),
                    source_fingerprint=_content_hash("|".join(evidence_ids)),
                    attribution={**base, "researchEvidenceCount": len(research)},
                    platform_id=opportunity.source,
                )
            for draft in self.repository.list_application_drafts(
                opportunity.opportunity_id
            ):
                if draft.status != "approved":
                    continue
                draft_attribution = {
                    **base,
                    "applicationDraftId": draft.draft_id,
                    "applicationDraftVersion": draft.version,
                    "outreachContentHash": draft.content_hash,
                    "resumeRevisionId": draft.resume_revision_id,
                    "resumeRevisionContentHash": draft.resume_revision_content_hash,
                    "outreachVariant": _variant_for_message(draft.message_draft),
                }
                self._record(
                    event_type="outreach_ready",
                    opportunity_id=opportunity.opportunity_id,
                    occurred_at=(draft.approved_at or draft.updated_at),
                    source_fingerprint=draft.draft_id,
                    attribution=draft_attribution,
                    platform_id=opportunity.source,
                )
                if draft.resume_revision_id:
                    self._record(
                        event_type="resume_ready",
                        opportunity_id=opportunity.opportunity_id,
                        occurred_at=(draft.approved_at or draft.updated_at),
                        source_fingerprint=draft.resume_revision_id,
                        attribution=draft_attribution,
                        platform_id=opportunity.source,
                    )
            status_event = {
                ApplicationStatus.INTERVIEW: "interview_confirmed",
                ApplicationStatus.OFFER: "offer_received",
                ApplicationStatus.REJECTED: "rejected",
            }.get(opportunity.status)
            if status_event:
                self._record(
                    event_type=status_event,
                    opportunity_id=opportunity.opportunity_id,
                    occurred_at=opportunity.updated_at,
                    source_fingerprint=f"status:{opportunity.status.value}",
                    attribution=base,
                    platform_id=opportunity.source,
                )
            if opportunity.recruiter_reply_count > 0:
                self._record(
                    event_type="recruiter_reply_observed",
                    opportunity_id=opportunity.opportunity_id,
                    occurred_at=(
                        opportunity.recruiter_last_reply_at
                        or opportunity.updated_at
                    ),
                    source_fingerprint=(
                        f"opportunity_reply_count:{opportunity.recruiter_reply_count}"
                    ),
                    attribution={
                        **base,
                        "historicalAggregate": True,
                        "recruiterReplyCount": opportunity.recruiter_reply_count,
                    },
                    platform_id=opportunity.source,
                )

            for event in self.repository.list_events(opportunity.opportunity_id):
                mapped = {
                    "application_submitted": "application_confirmed",
                    "hr_message": "recruiter_reply_observed",
                    "interview_scheduled": "interview_confirmed",
                    "offer_received": "offer_received",
                    "rejected": "rejected",
                }.get(event.event_type)
                if mapped:
                    self._record(
                        event_type=mapped,
                        opportunity_id=opportunity.opportunity_id,
                        occurred_at=event.occurred_at,
                        source_fingerprint=f"career_event:{event.event_id}",
                        attribution={**base, "careerEventId": event.event_id},
                        platform_id=opportunity.source,
                    )

        conversations = self.store.list_conversations(limit=1000)
        for conversation in conversations:
            opportunity_id = str(conversation.get("opportunity_id", "")).strip()
            if not opportunity_id:
                continue
            opportunity = opportunities.get(opportunity_id)
            base = {
                "company": str(conversation.get("company_name", "")),
                "jobTitle": str(conversation.get("job_title", "")),
                "jobSource": opportunity.source if opportunity else "",
                "searchDirectionIds": (
                    list(opportunity.search_direction_ids) if opportunity else []
                ),
            }
            platform_id = str(conversation.get("platform_id", ""))
            conversation_id = str(conversation.get("conversation_id", ""))
            candidate_seen = False
            for message in self.store.list_conversation_messages(
                conversation_id, limit=1000
            ):
                direction = str(message.get("direction", ""))
                text = str(message.get("message_text", ""))
                fingerprint = str(message.get("message_fingerprint", ""))
                occurred_at = str(
                    message.get("platform_sent_at")
                    or message.get("observed_at")
                    or message.get("created_at")
                )
                if direction == "candidate":
                    candidate_seen = True
                    if (
                        message.get("message_origin") == "platform_confirmed"
                        and message.get("action_type") == "first_outreach"
                    ):
                        self._record(
                            event_type="first_outreach_confirmed",
                            opportunity_id=opportunity_id,
                            occurred_at=occurred_at,
                            source_fingerprint=fingerprint,
                            attribution={
                                **base,
                                "outreachContentHash": _content_hash(text),
                                "outreachVariant": _variant_for_message(text),
                                "sendHourBucket": _hour_bucket(occurred_at),
                                "platformConfirmationRef": str(
                                    message.get("platform_confirmation_ref", "")
                                ),
                            },
                            platform_id=platform_id,
                            conversation_id=conversation_id,
                            account_scope=DEFAULT_CANDIDATE_ACCOUNT_SCOPE,
                        )
                    elif (
                        message.get("message_origin") == "platform_confirmed"
                        and message.get("action_type") == "recruiter_reply"
                    ):
                        self._record(
                            event_type="candidate_reply_confirmed",
                            opportunity_id=opportunity_id,
                            occurred_at=occurred_at,
                            source_fingerprint=fingerprint,
                            attribution={**base, "replyContentHash": _content_hash(text)},
                            platform_id=platform_id,
                            conversation_id=conversation_id,
                            account_scope=DEFAULT_CANDIDATE_ACCOUNT_SCOPE,
                        )
                    continue
                if (
                    direction != "recruiter"
                    or not candidate_seen
                    or bool(message.get("is_baseline"))
                ):
                    continue
                reply_attribution = {**base, "messageFingerprint": fingerprint}
                self._record(
                    event_type="recruiter_reply_observed",
                    opportunity_id=opportunity_id,
                    occurred_at=occurred_at,
                    source_fingerprint=fingerprint,
                    attribution=reply_attribution,
                    platform_id=platform_id,
                    conversation_id=conversation_id,
                    account_scope=DEFAULT_CANDIDATE_ACCOUNT_SCOPE,
                )
                if _is_qualified_reply(text):
                    self._record(
                        event_type="qualified_reply_observed",
                        opportunity_id=opportunity_id,
                        occurred_at=occurred_at,
                        source_fingerprint=fingerprint,
                        attribution=reply_attribution,
                        platform_id=platform_id,
                        conversation_id=conversation_id,
                        account_scope=DEFAULT_CANDIDATE_ACCOUNT_SCOPE,
                    )
                normalized = text.casefold()
                if any(term in normalized for term in RESUME_TERMS):
                    self._record(
                        event_type="resume_requested",
                        opportunity_id=opportunity_id,
                        occurred_at=occurred_at,
                        source_fingerprint=fingerprint,
                        attribution=reply_attribution,
                        platform_id=platform_id,
                        conversation_id=conversation_id,
                        account_scope=DEFAULT_CANDIDATE_ACCOUNT_SCOPE,
                    )
                if any(term in normalized for term in INTERVIEW_TERMS):
                    self._record(
                        event_type="interview_invited",
                        opportunity_id=opportunity_id,
                        occurred_at=occurred_at,
                        source_fingerprint=fingerprint,
                        attribution=reply_attribution,
                        platform_id=platform_id,
                        conversation_id=conversation_id,
                        account_scope=DEFAULT_CANDIDATE_ACCOUNT_SCOPE,
                    )
        after = len(self.store.list_conversion_events(limit=50_000))
        return {"before": before, "after": after, "created": after - before}

    @staticmethod
    def _group_performance(
        enriched: Iterable[dict[str, object]],
        dimension: str,
    ) -> list[dict[str, object]]:
        groups: dict[str, dict[str, set[str]]] = defaultdict(
            lambda: defaultdict(set)
        )
        for event in enriched:
            attribution = event.get("effectiveAttribution", {})
            value = attribution.get(dimension, "") if isinstance(attribution, dict) else ""
            if isinstance(value, list):
                values = [str(item) for item in value if str(item)] or ["unknown"]
            else:
                values = [str(value).strip() or "unknown"]
            opportunity_id = str(event.get("opportunityId", ""))
            if not opportunity_id:
                continue
            for item in values:
                groups[item][str(event["eventType"])].add(opportunity_id)
        results: list[dict[str, object]] = []
        for value, event_sets in groups.items():
            sent = event_sets["first_outreach_confirmed"] | event_sets[
                "application_confirmed"
            ]
            replies = event_sets["recruiter_reply_observed"]
            qualified = event_sets["qualified_reply_observed"]
            interviews = event_sets["interview_invited"] | event_sets[
                "interview_confirmed"
            ]
            if not sent and not replies and not interviews:
                continue
            results.append(
                {
                    "value": value,
                    "sent": len(sent),
                    "replies": len(replies),
                    "qualifiedReplies": len(qualified),
                    "interviews": len(interviews),
                    "replyRate": round(len(replies) / len(sent) * 100) if sent else 0,
                    "qualifiedReplyRate": (
                        round(len(qualified) / len(sent) * 100) if sent else 0
                    ),
                    "interviewRate": (
                        round(len(interviews) / len(sent) * 100) if sent else 0
                    ),
                }
            )
        return sorted(results, key=lambda item: (-int(item["sent"]), str(item["value"])))

    def snapshot(self) -> dict[str, object]:
        events = self.store.list_conversion_events(limit=50_000)
        by_opportunity: dict[str, set[str]] = defaultdict(set)
        latest_anchor: dict[str, dict[str, object]] = {}
        enriched: list[dict[str, object]] = []
        anchor_types = {
            "outreach_ready",
            "application_confirmed",
            "first_outreach_confirmed",
        }
        for event in events:
            opportunity_id = str(event.get("opportunityId", ""))
            event_type = str(event.get("eventType", ""))
            attribution = dict(event.get("attribution", {}))
            if event_type in anchor_types:
                latest_anchor[opportunity_id] = {
                    **latest_anchor.get(opportunity_id, {}),
                    **attribution,
                }
            effective = {
                **latest_anchor.get(opportunity_id, {}),
                **attribution,
            }
            enriched.append({**event, "effectiveAttribution": effective})
            if opportunity_id:
                by_opportunity[opportunity_id].add(event_type)
        funnel = [
            {
                "stage": stage,
                "opportunities": sum(
                    stage in event_types for event_types in by_opportunity.values()
                ),
            }
            for stage in FUNNEL_STAGES
        ]
        for index, stage in enumerate(funnel):
            previous = funnel[index - 1]["opportunities"] if index else 0
            current = int(stage["opportunities"])
            comparable = bool(index and previous and current <= int(previous))
            stage["fromPreviousRate"] = (
                round(current / int(previous) * 100) if comparable else None
            )
            stage["comparableToPrevious"] = comparable
            if index and current > int(previous):
                stage["comparisonNote"] = "历史前序阶段记录不完整，禁止计算误导性转化率"
        event_counts = Counter(str(event["eventType"]) for event in events)
        missing = Counter()
        sent_events = [
            item
            for item in enriched
            if item["eventType"]
            in {"first_outreach_confirmed", "application_confirmed"}
        ]
        for item in sent_events:
            attribution = item["effectiveAttribution"]
            for field in (
                "jdFingerprint",
                "outreachContentHash",
                "resumeRevisionId",
                "searchDirectionIds",
            ):
                if not attribution.get(field):
                    missing[field] += 1
        recommendations: list[str] = []
        sent_count = len(
            {
                str(item["opportunityId"])
                for item in sent_events
                if item.get("opportunityId")
            }
        )
        qualified_count = event_counts["qualified_reply_observed"]
        if sent_count >= 5 and qualified_count == 0:
            recommendations.append(
                "已有至少5个已确认外写但没有高质量回复，优先复核岗位筛选、简历首屏和首聊证据映射。"
            )
        if missing:
            recommendations.append(
                "部分历史投递缺少精确版本绑定；旧数据保留为历史事实，后续发送必须写入JD、简历和话术指纹。"
            )
        return {
            "generatedAt": datetime.now(timezone.utc).isoformat(),
            "eventCount": len(events),
            "eventCounts": dict(event_counts),
            "funnel": funnel,
            "performance": {
                "outreachVariant": self._group_performance(
                    enriched, "outreachVariant"
                ),
                "resumeRevision": self._group_performance(
                    enriched, "resumeRevisionId"
                ),
                "searchDirection": self._group_performance(
                    enriched, "searchDirectionIds"
                ),
                "platform": self._group_performance(enriched, "jobSource"),
                "sendHourBucket": self._group_performance(
                    enriched, "sendHourBucket"
                ),
            },
            "dataCompleteness": {
                "confirmedOutboundEvents": len(sent_events),
                "missingAttribution": dict(missing),
                "complete": not bool(missing),
            },
            "experimentAssignments": self.store.list_outreach_assignments(
                limit=5000
            ),
            "recommendations": recommendations,
        }
