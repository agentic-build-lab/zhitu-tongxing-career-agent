from __future__ import annotations

import json
import sqlite3

from desktop_reply_agent.candidate_automation_store import CandidateAutomationStore
from desktop_reply_agent.candidate_inbox_sync import CandidateInboxSyncService


def _bridge(path) -> None:
    with sqlite3.connect(path) as connection:
        connection.executescript(
            """
            CREATE TABLE bridge_metadata (
                metadata_key TEXT PRIMARY KEY,
                metadata_value TEXT NOT NULL
            );
            CREATE TABLE browser_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                event_type TEXT NOT NULL,
                platform_id TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            INSERT INTO bridge_metadata(metadata_key, metadata_value)
            VALUES ('instance_id', 'bridge_test');
            """
        )


def _event(
    path,
    message_id: str,
    text: str,
    *,
    conversation_id: str = "conversation_a",
    unread_count: int = 1,
) -> None:
    payload = {
        "platformId": "boss_jobs",
        "observedAt": "2026-07-26T12:00:00+00:00",
        "candidateInbox": {
            "conversations": [
                {
                    "conversationId": conversation_id,
                    "recruiterName": "王女士",
                    "companyName": "甲公司",
                    "jobTitle": "AI工程师",
                    "unreadCount": unread_count,
                    "lastMessage": {
                        "direction": "recruiter",
                        "text": text,
                        "externalMessageId": message_id,
                        "timeText": "刚刚",
                    },
                }
            ],
            "activeConversation": None,
        },
    }
    with sqlite3.connect(path) as connection:
        connection.execute(
            """
            INSERT INTO browser_events(
                event_type, platform_id, payload_json, created_at
            ) VALUES ('page_snapshot', 'boss_jobs', ?, ?)
            """,
            (json.dumps(payload, ensure_ascii=False), payload["observedAt"]),
        )


def test_first_sync_is_baseline_and_only_later_messages_enter_reply_queue(
    tmp_path,
) -> None:
    bridge = tmp_path / "bridge.sqlite3"
    _bridge(bridge)
    _event(bridge, "message_1", "历史消息")
    store = CandidateAutomationStore(tmp_path / "automation.sqlite3")
    service = CandidateInboxSyncService(store, bridge)

    baseline = service.sync()
    _event(bridge, "message_2", "您好，有兴趣了解吗")
    incremental = service.sync()

    assert baseline["newInboundMessages"] == 1
    assert store.list_reply_queue()[0]["trigger_message_text"] == "您好，有兴趣了解吗"
    assert incremental["newInboundMessages"] == 1
    assert service.sync()["scannedEvents"] == 0


def test_newly_visible_read_conversation_is_an_incremental_baseline(
    tmp_path,
) -> None:
    bridge = tmp_path / "bridge.sqlite3"
    _bridge(bridge)
    _event(bridge, "message_1", "初始会话")
    store = CandidateAutomationStore(tmp_path / "automation.sqlite3")
    service = CandidateInboxSyncService(store, bridge)
    service.sync()

    _event(
        bridge,
        "historical_message",
        "此前已经读过的历史来信",
        conversation_id="conversation_b",
        unread_count=0,
    )
    service.sync()

    assert store.list_reply_queue() == []
    historical = store.list_conversation_messages("conversation_b")
    assert len(historical) == 1
    assert historical[0]["is_baseline"] == 1

    _event(
        bridge,
        "new_message",
        "刚刚到达的新来信",
        conversation_id="conversation_b",
        unread_count=1,
    )
    service.sync()

    queue = store.list_reply_queue()
    assert len(queue) == 1
    assert queue[0]["trigger_message_text"] == "刚刚到达的新来信"
    current = store.list_conversation_messages("conversation_b")
    assert [item["is_baseline"] for item in current] == [1, 0]
