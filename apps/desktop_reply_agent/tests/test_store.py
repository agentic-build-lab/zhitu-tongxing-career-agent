from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
import sqlite3

from desktop_reply_agent.models import ChatMessage, MessageDirection
from desktop_reply_agent.store import ConversationStore


def message(direction: MessageDirection, text: str, top: int = 0) -> ChatMessage:
    return ChatMessage(
        direction=direction,
        text=text,
        left=10,
        top=top,
        right=200,
        bottom=top + 20,
        observed_at="2026-07-11T00:00:00+00:00",
    )


def test_store_round_trips_recent_context_and_processed_state(tmp_path) -> None:
    store = ConversationStore(tmp_path / "conversation.sqlite3")
    store.append_messages(
        "wechat_alice",
        [
            message(MessageDirection.OTHER, "你好"),
            message(MessageDirection.SELF, "你好呀", 30),
            message(MessageDirection.OTHER, "想问个问题", 60),
        ],
    )

    recent = store.recent_context("wechat_alice", limit=2)
    assert [item.text for item in recent] == ["你好呀", "想问个问题"]
    assert recent[0].direction is MessageDirection.SELF

    assert not store.is_processed("wechat_alice", "incoming-1")
    store.mark_processed(
        "wechat_alice",
        "incoming-1",
        status="replied",
        reply_text="可以的",
    )
    assert store.is_processed("wechat_alice", "incoming-1")


def test_store_records_send_audit_and_counts_only_successes(tmp_path) -> None:
    store = ConversationStore(tmp_path / "conversation.sqlite3")
    sent_at = datetime(2026, 7, 11, 12, tzinfo=timezone.utc)
    store.record_send_event(
        "wechat_alice", "fp-1", "第一条", sent_at=sent_at, success=True
    )
    store.record_send_event(
        "wechat_alice",
        "fp-2",
        "失败内容",
        sent_at=sent_at,
        success=False,
        error_message="window changed",
    )
    store.record_send_event(
        "wechat_bob", "fp-3", "另一会话", sent_at=sent_at, success=True
    )

    expected_day = sent_at.astimezone().date()
    assert store.daily_send_count(day=expected_day) == 2
    assert (
        store.daily_send_count(
            conversation_id="wechat_alice",
            day=date.fromisoformat(expected_day.isoformat()),
        )
        == 1
    )
    events = store.recent_send_events(limit=3)
    assert [event.incoming_fingerprint for event in events] == [
        "fp-3",
        "fp-2",
        "fp-1",
    ]
    assert events[1].success is False
    assert events[1].error_message == "window changed"


def test_store_supports_concurrent_thread_writes(tmp_path) -> None:
    store = ConversationStore(tmp_path / "conversation.sqlite3")

    def append(index: int) -> None:
        store.append_message(
            "wechat_alice",
            message(MessageDirection.OTHER, f"message-{index}", index * 20),
        )

    with ThreadPoolExecutor(max_workers=4) as executor:
        list(executor.map(append, range(12)))

    assert len(store.recent_messages("wechat_alice", limit=20)) == 12


def test_store_round_trips_group_sender_name(tmp_path) -> None:
    store = ConversationStore(tmp_path / "conversation.sqlite3")
    incoming = message(MessageDirection.OTHER, "明天再确认")
    incoming = ChatMessage(
        incoming.direction,
        incoming.text,
        incoming.left,
        incoming.top,
        incoming.right,
        incoming.bottom,
        incoming.observed_at,
        "磊",
    )

    store.append_message("family_group", incoming)

    loaded = store.recent_messages("family_group", limit=1)[0]
    assert loaded.sender_name == "磊"


def test_store_migrates_legacy_message_table_with_sender_column(tmp_path) -> None:
    path = tmp_path / "legacy.sqlite3"
    with sqlite3.connect(path) as connection:
        connection.execute(
            """
            CREATE TABLE conversation_messages (
                message_id INTEGER PRIMARY KEY AUTOINCREMENT,
                conversation_id TEXT NOT NULL,
                direction TEXT NOT NULL,
                text TEXT NOT NULL,
                left_position INTEGER NOT NULL,
                top_position INTEGER NOT NULL,
                right_position INTEGER NOT NULL,
                bottom_position INTEGER NOT NULL,
                observed_at TEXT NOT NULL,
                fingerprint TEXT NOT NULL DEFAULT ''
            )
            """
        )

    store = ConversationStore(path)
    store.append_message("family_group", message(MessageDirection.OTHER, "你好"))

    assert store.recent_messages("family_group", 1)[0].sender_name == ""
