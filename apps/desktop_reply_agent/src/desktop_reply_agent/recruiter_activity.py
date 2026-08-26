from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import re
from typing import Iterable

from .career_models import ApplicationStatus, JobOpportunity
from .career_store import CareerRepository
from .candidate_automation_store import CandidateAutomationStore


ACTIVITY_BUCKETS = (
    "today",
    "within_3_days",
    "within_7_days",
    "within_30_days",
    "older",
    "unknown",
)

REPLY_STATES = (
    "replied",
    "hr_contacted_first",
    "awaiting_reply",
    "not_contacted",
    "unknown",
)

_REPLY_STATE_LABELS = {
    "replied": "已观察到HR回复",
    "hr_contacted_first": "HR主动来信",
    "awaiting_reply": "等待HR回复",
    "not_contacted": "尚未联系",
    "unknown": "沟通状态未知",
}

_BUCKET_LABELS = {
    "today": "今日活跃",
    "within_3_days": "3日内活跃",
    "within_7_days": "7日内活跃",
    "within_30_days": "30日内活跃",
    "older": "超过30日",
    "unknown": "活跃度未知",
}

_BUCKET_SCORES = {
    "today": 100,
    "within_3_days": 88,
    "within_7_days": 72,
    "within_30_days": 48,
    "older": 20,
    "unknown": 50,
}

_PORTFOLIO_CONTRIBUTIONS = {
    "today": 80,
    "within_3_days": 60,
    "within_7_days": 35,
    "within_30_days": 10,
    "older": -20,
    "unknown": 0,
}


def _utc_datetime(value: str, *, fallback: datetime | None = None) -> datetime | None:
    normalized = value.strip()
    if not normalized:
        return fallback
    try:
        parsed = datetime.fromisoformat(normalized.replace("Z", "+00:00"))
    except ValueError:
        return fallback
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def extract_recruiter_activity_text(value: object) -> str:
    """Extract only a bounded platform activity label from visible text."""

    text = re.sub(r"\s+", " ", str(value or "")).strip()
    if not text:
        return ""
    patterns = (
        r"(?:刚刚|当前|现在)?在线",
        r"(?:刚刚|今日|今天|本日)活跃",
        r"(?:[123]|一|二|三)日内活跃",
        r"近(?:[123]|一|二|三)日活跃",
        r"(?:一周|本周|7日|七日|近7日)内?活跃",
        r"(?:超过30日|很久未|近期未)活跃",
        r"(?:一个月|30日|三十日|近30日|本月)内?活跃",
    )
    for pattern in patterns:
        match = re.search(pattern, text, flags=re.IGNORECASE)
        if match:
            return match.group(0)[:80]
    return ""


def activity_observation_is_newer(candidate: str, current: str) -> bool:
    """Keep activity observations monotonic when bridge events are replayed."""

    candidate_time = _utc_datetime(candidate)
    current_time = _utc_datetime(current)
    if candidate_time is not None and current_time is not None:
        return candidate_time >= current_time
    if candidate_time is not None:
        return True
    if current_time is not None:
        return False
    return candidate.strip() >= current.strip()


def _reported_age_days(activity_text: str) -> float | None:
    normalized = re.sub(r"\s+", "", activity_text).casefold()
    if not normalized:
        return None
    if any(term in normalized for term in ("在线", "刚刚活跃", "今日活跃", "今天活跃", "本日活跃")):
        return 0
    if any(term in normalized for term in ("1日内", "一日内")):
        return 1
    if any(term in normalized for term in ("2日内", "二日内")):
        return 2
    if any(term in normalized for term in ("3日内", "三日内", "近3日", "近三日")):
        return 3
    if any(term in normalized for term in ("一周", "本周", "7日", "七日", "近7日")):
        return 7
    if any(term in normalized for term in ("超过30日", "很久未", "近期未")):
        return 31
    if any(term in normalized for term in ("一个月", "30日", "三十日", "近30日", "本月")):
        return 30
    return None


def _bucket_for_age(age_days: float | None) -> str:
    if age_days is None:
        return "unknown"
    if age_days < 1:
        return "today"
    if age_days <= 3:
        return "within_3_days"
    if age_days <= 7:
        return "within_7_days"
    if age_days <= 30:
        return "within_30_days"
    return "older"


@dataclass(frozen=True, slots=True)
class RecruiterActivitySignal:
    bucket: str
    label: str
    activity_text: str
    observed_at: str
    source: str
    score: int
    portfolio_contribution: int
    reply_contribution: int
    reply_observed: bool
    reply_state: str
    last_reply_at: str
    reply_count: int
    fresh: bool
    next_refresh_at: str
    reason: str

    def to_dict(self) -> dict[str, object]:
        return {
            "bucket": self.bucket,
            "label": self.label,
            "activityText": self.activity_text,
            "observedAt": self.observed_at,
            "source": self.source,
            "score": self.score,
            "portfolioContribution": self.portfolio_contribution,
            "replyContribution": self.reply_contribution,
            "replyObserved": self.reply_observed,
            "replyState": self.reply_state,
            "lastReplyAt": self.last_reply_at,
            "replyCount": self.reply_count,
            "fresh": self.fresh,
            "nextRefreshAt": self.next_refresh_at,
            "reason": self.reason,
        }


def recruiter_activity_signal(
    opportunity: JobOpportunity,
    *,
    now: datetime | None = None,
    reply_state: str = "",
) -> RecruiterActivitySignal:
    """Derive a time-decaying activity signal without changing qualification gates."""

    current = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    observed = _utc_datetime(opportunity.recruiter_activity_observed_at)
    reported_age = _reported_age_days(opportunity.recruiter_activity_text)
    observation_age = (
        max(0.0, (current - observed).total_seconds() / 86_400)
        if observed is not None
        else 0.0
    )
    # Platform labels are ranges rather than exact timestamps. Keep the reported
    # bucket stable until its refresh TTL expires; adding the range upper bound
    # to elapsed time would make "3日内活跃" degrade seconds after capture.
    bucket = _bucket_for_age(reported_age)
    reply_observed = bool(
        opportunity.recruiter_reply_count > 0
        or opportunity.recruiter_last_reply_at.strip()
    )
    normalized_reply_state = reply_state.strip()
    if normalized_reply_state not in REPLY_STATES:
        normalized_reply_state = "replied" if reply_observed else "unknown"
    refresh_hours = {
        "today": 24,
        "within_3_days": 36,
        "within_7_days": 72,
        "within_30_days": 168,
        "older": 168,
        "unknown": 24,
    }[bucket]
    next_refresh = (observed or current) + timedelta(hours=refresh_hours)
    fresh = observed is not None and current <= next_refresh
    label = (
        _BUCKET_LABELS[bucket]
        if fresh or bucket == "unknown"
        else f"待刷新（上次{_BUCKET_LABELS[bucket]}）"
    )
    last_reply = _utc_datetime(opportunity.recruiter_last_reply_at)
    reply_age = (
        max(0.0, (current - last_reply).total_seconds() / 86_400)
        if last_reply is not None
        else None
    )
    reply_contribution = (
        100
        if reply_age is not None and reply_age < 1
        else 80
        if reply_age is not None and reply_age <= 3
        else 60
        if reply_age is not None and reply_age <= 7
        else 25
        if reply_age is not None and reply_age <= 30
        else 0
    )
    response_label = _REPLY_STATE_LABELS[normalized_reply_state]
    reason = f"{label}；{response_label}"
    if observed is None:
        reason += "；等待下一次岗位或会话快照"
    elif not fresh:
        reason += "；活跃信号已到复核时间"
    return RecruiterActivitySignal(
        bucket=bucket,
        label=label,
        activity_text=opportunity.recruiter_activity_text,
        observed_at=opportunity.recruiter_activity_observed_at,
        source=opportunity.recruiter_activity_source,
        score=_BUCKET_SCORES[bucket] if fresh else 50,
        portfolio_contribution=(
            (_PORTFOLIO_CONTRIBUTIONS[bucket] if fresh else 0)
            + reply_contribution
        ),
        reply_contribution=reply_contribution,
        reply_observed=reply_observed,
        reply_state=normalized_reply_state,
        last_reply_at=opportunity.recruiter_last_reply_at,
        reply_count=max(0, opportunity.recruiter_reply_count),
        fresh=fresh,
        next_refresh_at=next_refresh.isoformat(),
        reason=reason,
    )


class RecruiterActivityWorkflowService:
    """Continuously merge read-only platform and inbox observations into jobs."""

    ACTIVE_STATUSES = {
        ApplicationStatus.DISCOVERED,
        ApplicationStatus.RESEARCHING,
        ApplicationStatus.READY,
        ApplicationStatus.APPLIED,
        ApplicationStatus.HR_CHAT,
        ApplicationStatus.WRITTEN_TEST,
        ApplicationStatus.INTERVIEW,
        ApplicationStatus.OFFER,
    }

    def __init__(
        self,
        repository: CareerRepository,
        automation_store: CandidateAutomationStore,
    ) -> None:
        self.repository = repository
        self.automation_store = automation_store

    @staticmethod
    def _normalized(value: object) -> str:
        return re.sub(r"\s+", "", str(value or "")).casefold()

    def _match_opportunity(
        self,
        conversation: dict[str, object],
        opportunities: Iterable[JobOpportunity],
    ) -> JobOpportunity | None:
        bound_id = str(conversation.get("opportunity_id", "")).strip()
        if bound_id:
            return next(
                (
                    item
                    for item in opportunities
                    if item.opportunity_id == bound_id
                ),
                None,
            )
        company = self._normalized(conversation.get("company_name"))
        title = self._normalized(conversation.get("job_title"))
        matches = []
        for item in opportunities:
            item_company = self._normalized(item.company_name)
            item_title = self._normalized(item.job_title)
            if not company or not title or not item_company or not item_title:
                continue
            if (
                (company in item_company or item_company in company)
                and (title in item_title or item_title in title)
            ):
                matches.append(item)
        return matches[0] if len(matches) == 1 else None

    def refresh_current(self) -> dict[str, object]:
        opportunities = [
            item
            for item in self.repository.list_opportunities()
            if item.status in self.ACTIVE_STATUSES
        ]
        conversations = self.automation_store.list_conversations(500)
        opportunities_by_id = {
            item.opportunity_id: item for item in opportunities
        }
        reply_state_priority = {
            "not_contacted": 0,
            "unknown": 1,
            "hr_contacted_first": 2,
            "awaiting_reply": 3,
            "replied": 4,
        }
        conversation_activity: dict[str, dict[str, object]] = {
            item.opportunity_id: {
                "replyState": (
                    "replied"
                    if (
                        item.recruiter_reply_count > 0
                        or item.recruiter_last_reply_at
                    )
                    else "not_contacted"
                ),
                "replyCount": 0,
                "lastReplyAt": "",
                "recruiterName": item.recruiter_name,
                "conversationCount": 0,
            }
            for item in opportunities
        }
        updated = 0
        bound = 0
        ambiguous = 0
        for conversation in conversations:
            opportunity = self._match_opportunity(conversation, opportunities)
            if opportunity is None:
                ambiguous += 1
                continue
            if self.automation_store.bind_conversation_opportunity(
                str(conversation["conversation_id"]),
                opportunity.opportunity_id,
            ):
                bound += 1
            activity = self.automation_store.conversation_reply_activity(
                str(conversation["conversation_id"])
            )
            aggregate = conversation_activity[opportunity.opportunity_id]
            aggregate["conversationCount"] = (
                int(aggregate["conversationCount"]) + 1
            )
            reply_state = str(activity.get("replyState", "unknown"))
            if reply_state not in reply_state_priority:
                reply_state = "unknown"
            current_state = str(aggregate["replyState"])
            if (
                reply_state_priority[reply_state]
                > reply_state_priority[current_state]
            ):
                aggregate["replyState"] = reply_state
            aggregate["replyCount"] = (
                int(aggregate["replyCount"])
                + max(0, int(activity.get("replyCount", 0) or 0))
            )
            last_reply_at = str(activity.get("lastReplyAt", "")).strip()
            current_last_reply_at = str(aggregate["lastReplyAt"]).strip()
            parsed_last_reply = _utc_datetime(last_reply_at)
            parsed_current_reply = _utc_datetime(current_last_reply_at)
            if parsed_last_reply is not None and (
                parsed_current_reply is None
                or parsed_last_reply >= parsed_current_reply
            ):
                aggregate["lastReplyAt"] = last_reply_at
            recruiter_name = str(conversation.get("recruiter_name", "")).strip()
            if recruiter_name:
                aggregate["recruiterName"] = recruiter_name

        signals: list[RecruiterActivitySignal] = []
        for opportunity_id, aggregate in conversation_activity.items():
            opportunity = opportunities_by_id[opportunity_id]
            changed = False
            recruiter_name = str(aggregate["recruiterName"]).strip()
            if recruiter_name and recruiter_name != opportunity.recruiter_name:
                opportunity.recruiter_name = recruiter_name
                changed = True
            reply_count = max(
                opportunity.recruiter_reply_count,
                int(aggregate["replyCount"]),
            )
            if reply_count != opportunity.recruiter_reply_count:
                opportunity.recruiter_reply_count = reply_count
                changed = True
            last_reply_at = str(aggregate["lastReplyAt"]).strip()
            current_reply_time = _utc_datetime(
                opportunity.recruiter_last_reply_at
            )
            last_reply_time = _utc_datetime(last_reply_at)
            if last_reply_time is not None and (
                current_reply_time is None
                or last_reply_time >= current_reply_time
            ) and last_reply_at != opportunity.recruiter_last_reply_at:
                opportunity.recruiter_last_reply_at = last_reply_at
                changed = True
            if changed and self.repository.upsert_opportunity(opportunity):
                updated += 1
            signals.append(
                recruiter_activity_signal(
                    opportunity,
                    reply_state=str(aggregate["replyState"]),
                )
            )

        bucket_counts = {
            bucket: sum(signal.bucket == bucket for signal in signals)
            for bucket in ACTIVITY_BUCKETS
        }
        reply_state_counts = {
            state: sum(signal.reply_state == state for signal in signals)
            for state in REPLY_STATES
        }
        return {
            "status": "completed",
            "scannedOpportunities": len(opportunities),
            "scannedConversations": len(conversations),
            "updatedOpportunities": updated,
            "boundConversations": bound,
            "ambiguousConversations": ambiguous,
            "replyObserved": sum(signal.reply_observed for signal in signals),
            "refreshDue": sum(not signal.fresh for signal in signals),
            "bucketCounts": bucket_counts,
            "replyStateCounts": reply_state_counts,
            "opportunitySignals": {
                opportunity.opportunity_id: signal.to_dict()
                for opportunity, signal in zip(opportunities, signals)
            },
        }
