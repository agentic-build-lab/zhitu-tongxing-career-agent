from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, time
from typing import Sequence

from .engagement_profiles import ContactProfile
from .models import ChatMessage, MessageDirection
from .store import SendEvent


@dataclass(frozen=True, slots=True)
class InitiativeDecision:
    allowed: bool
    reason: str


class InitiativePlanner:
    @staticmethod
    def evaluate(
        contact: ContactProfile,
        recent_messages: Sequence[ChatMessage],
        send_events: Sequence[SendEvent],
        now: datetime,
        conversation_id: str,
    ) -> InitiativeDecision:
        if not contact.enabled or not contact.monitor_enabled:
            return InitiativeDecision(False, "联系人未启用轮询监控")
        if not contact.initiative_enabled or not contact.proactive_allowed:
            return InitiativeDecision(False, "联系人未允许主动聊天")
        if contact.chat_kind == "group":
            return InitiativeDecision(False, "群聊默认不主动开场")
        if not InitiativePlanner._inside_allowed_window(
            now.time(),
            InitiativePlanner._parse_time(contact.initiative_allowed_start),
            InitiativePlanner._parse_time(contact.initiative_allowed_end),
        ):
            return InitiativeDecision(False, "当前处于主动聊天静默时段")

        successful_events = [
            event
            for event in send_events
            if event.success
            and event.conversation_id == conversation_id
        ]
        initiative_events = [
            event
            for event in successful_events
            if event.incoming_fingerprint.startswith("proactive:initiative_")
        ]
        today = now.date()
        today_count = 0
        last_initiative: datetime | None = None
        for event in initiative_events:
            occurred = datetime.fromisoformat(event.sent_at.replace("Z", "+00:00"))
            occurred_local = (
                occurred.astimezone(now.tzinfo)
                if now.tzinfo
                else occurred.astimezone()
            )
            if occurred_local.date() == today:
                today_count += 1
            if last_initiative is None or occurred > last_initiative:
                last_initiative = occurred
        if today_count >= contact.initiative_daily_limit:
            return InitiativeDecision(False, "已达到今日主动聊天上限")

        last_outgoing = InitiativePlanner._latest_event_time(successful_events)
        if last_outgoing is not None:
            comparable_now = now if now.tzinfo else now.astimezone()
            elapsed_minutes = (
                comparable_now.astimezone(last_outgoing.tzinfo) - last_outgoing
            ).total_seconds() / 60
            if elapsed_minutes < contact.initiative_min_interval_minutes:
                return InitiativeDecision(False, "距离上一条已发送消息仍处于冷却时间")

        if last_initiative is not None:
            comparable_now = now
            if comparable_now.tzinfo is None:
                comparable_now = comparable_now.astimezone()
            elapsed_minutes = (
                comparable_now.astimezone(last_initiative.tzinfo) - last_initiative
            ).total_seconds() / 60
            if elapsed_minutes < contact.initiative_min_interval_minutes:
                return InitiativeDecision(False, "仍在主动聊天冷却时间内")
            incoming_after = any(
                message.direction is MessageDirection.OTHER
                and message.observed_at
                and datetime.fromisoformat(message.observed_at.replace("Z", "+00:00"))
                > last_initiative
                for message in recent_messages
            )
            if not incoming_after:
                return InitiativeDecision(False, "上一条主动消息尚未收到回复")

        return InitiativeDecision(True, "满足主动聊天条件")

    @staticmethod
    def _latest_event_time(events: Sequence[SendEvent]) -> datetime | None:
        timestamps = [
            datetime.fromisoformat(event.sent_at.replace("Z", "+00:00"))
            for event in events
        ]
        return max(timestamps, default=None)

    @staticmethod
    def _parse_time(value: str) -> time:
        return time.fromisoformat(value)

    @staticmethod
    def _inside_allowed_window(current: time, start: time, end: time) -> bool:
        if start <= end:
            return start <= current <= end
        return current >= start or current <= end
