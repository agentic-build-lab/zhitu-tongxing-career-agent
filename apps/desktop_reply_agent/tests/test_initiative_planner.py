from __future__ import annotations

from datetime import datetime, timezone

from desktop_reply_agent.engagement_profiles import ContactProfile
from desktop_reply_agent.initiative_planner import InitiativePlanner
from desktop_reply_agent.models import ChatMessage, MessageDirection
from desktop_reply_agent.store import SendEvent


def contact() -> ContactProfile:
    return ContactProfile(
        "friend",
        "朋友",
        proactive_allowed=True,
        monitor_enabled=True,
        initiative_enabled=True,
        initiative_min_interval_minutes=60,
        initiative_daily_limit=2,
        initiative_allowed_start="08:00",
        initiative_allowed_end="23:00",
    )


def event(
    sent_at: str,
    fingerprint: str = "proactive:initiative_friend:abc",
) -> SendEvent:
    return SendEvent(
        1,
        "conversation",
        fingerprint,
        "最近怎么样",
        "proactive_automatic",
        True,
        "",
        sent_at,
    )


def message(direction: MessageDirection, observed_at: str) -> ChatMessage:
    return ChatMessage(direction, "测试", 0, 0, 1, 1, observed_at)


def test_allows_first_initiative_inside_time_window() -> None:
    decision = InitiativePlanner.evaluate(
        contact(), [], [], datetime(2026, 7, 11, 10, tzinfo=timezone.utc), "conversation"
    )
    assert decision.allowed is True


def test_blocks_during_quiet_hours() -> None:
    decision = InitiativePlanner.evaluate(
        contact(), [], [], datetime(2026, 7, 11, 2, tzinfo=timezone.utc), "conversation"
    )
    assert decision.allowed is False
    assert "静默" in decision.reason


def test_blocks_unanswered_previous_initiative() -> None:
    decision = InitiativePlanner.evaluate(
        contact(),
        [message(MessageDirection.SELF, "2026-07-11T09:00:00+00:00")],
        [event("2026-07-11T09:00:00+00:00")],
        datetime(2026, 7, 11, 11, tzinfo=timezone.utc),
        "conversation",
    )
    assert decision.allowed is False
    assert "尚未收到回复" in decision.reason


def test_allows_after_reply_and_cooldown() -> None:
    decision = InitiativePlanner.evaluate(
        contact(),
        [message(MessageDirection.OTHER, "2026-07-11T10:00:00+00:00")],
        [event("2026-07-11T09:00:00+00:00")],
        datetime(2026, 7, 11, 11, tzinfo=timezone.utc),
        "conversation",
    )
    assert decision.allowed is True


def test_blocks_immediate_initiative_after_normal_reply() -> None:
    decision = InitiativePlanner.evaluate(
        contact(),
        [message(MessageDirection.OTHER, "2026-07-11T10:00:00+00:00")],
        [event("2026-07-11T10:30:00+00:00", "incoming-message-fingerprint")],
        datetime(2026, 7, 11, 11, tzinfo=timezone.utc),
        "conversation",
    )
    assert decision.allowed is False
    assert "冷却" in decision.reason
