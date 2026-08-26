from __future__ import annotations

from io import BytesIO
import json
import sqlite3
import struct

import pytest

from browser_companion_native_host.action_store import (
    MAX_DISPATCH_ATTEMPTS,
    BrowserActionStore,
    LiveBrowserActionDisabled,
)
from browser_companion_native_host.processor import NativeMessageProcessor
from browser_companion_native_host.protocol import (
    MAX_EXTENSION_MESSAGE_BYTES,
    NativeMessagingProtocolError,
    read_message,
    write_message,
)


def _binding(action: dict[str, object]) -> dict[str, object]:
    return {
        "platformId": action["platformId"],
        "actionId": action["id"],
        "actionType": (
            action["actionType"] if action["type"] == "job_action" else "send_message"
        ),
        "dispatchToken": action["dispatchToken"],
    }


def _expire_action(store: BrowserActionStore, table_name: str, action_id: str) -> None:
    with store._connect() as connection:
        connection.execute(
            f"UPDATE {table_name} SET lease_expires_at = ? WHERE id = ?",
            ("2000-01-01T00:00:00+00:00", action_id),
        )


def test_native_message_protocol_round_trip() -> None:
    stream = BytesIO()
    write_message(stream, {"type": "health_check", "payload": {"中文": "正常"}})
    stream.seek(0)

    assert read_message(stream) == {
        "type": "health_check",
        "payload": {"中文": "正常"},
    }


def test_native_message_input_is_limited_to_two_megabytes() -> None:
    stream = BytesIO(struct.pack("=I", MAX_EXTENSION_MESSAGE_BYTES + 1))

    with pytest.raises(NativeMessagingProtocolError):
        read_message(stream)


def test_bridge_instance_identity_is_stable_until_database_is_recreated(tmp_path) -> None:
    database_path = tmp_path / "bridge.sqlite3"
    BrowserActionStore(database_path)
    with sqlite3.connect(database_path) as connection:
        first = connection.execute(
            """
            SELECT metadata_value FROM bridge_metadata
            WHERE metadata_key = 'instance_id'
            """
        ).fetchone()[0]

    BrowserActionStore(database_path)
    with sqlite3.connect(database_path) as connection:
        second = connection.execute(
            """
            SELECT metadata_value FROM bridge_metadata
            WHERE metadata_key = 'instance_id'
            """
        ).fetchone()[0]

    assert first.startswith("bridge_")
    assert second == first


def test_live_browser_action_is_disabled(tmp_path) -> None:
    store = BrowserActionStore(tmp_path / "bridge.sqlite3")

    with pytest.raises(LiveBrowserActionDisabled):
        store.enqueue_send_action(
            platform_id="boss_jobs",
            conversation_id="test-conversation",
            recipient="测试HR",
            message_text="您好",
            mode="execute",
        )


def test_dry_run_action_reaches_preflight_without_sending(tmp_path) -> None:
    store = BrowserActionStore(tmp_path / "bridge.sqlite3")
    processor = NativeMessageProcessor(store)
    action = store.enqueue_send_action(
        platform_id="boss_jobs",
        conversation_id="test-conversation",
        recipient="测试HR",
        message_text="您好，我想进一步了解这个岗位。",
    )

    response = processor.handle(
        {
            "type": "page_snapshot",
            "payload": {"platformId": "boss_jobs", "pageType": "沟通列表"},
        }
    )

    assert response["liveSendEnabled"] is False
    dispatched = response["actions"][0]
    assert dispatched["id"] == action.id
    assert dispatched["mode"] == "dry_run"
    assert dispatched["attemptCount"] == 1
    assert len(dispatched["dispatchToken"]) >= 32
    assert dispatched["leaseExpiresAt"]

    processor.handle(
        {
            "type": "action_ack",
            "payload": {**_binding(dispatched), "acknowledgedAt": "2026-07-13T00:00:00Z"},
        }
    )
    processor.handle(
        {
            "type": "preflight_result",
            "payload": {
                **_binding(dispatched),
                "ready": True,
                "domMutationPerformed": False,
            },
        }
    )
    stored = store.list_actions()[0]
    assert stored["status"] == "preflight_ready"
    assert stored["dispatch_token"] == ""
    assert dispatched["dispatchToken"] not in stored["preflight_json"]


@pytest.mark.parametrize(
    "message_type",
    ["preflight_result", "action_ack", "poll_actions"],
)
def test_recruiter_action_protocol_messages_are_rejected(
    tmp_path,
    message_type: str,
) -> None:
    store = BrowserActionStore(tmp_path / "bridge.sqlite3")
    processor = NativeMessageProcessor(store)

    with pytest.raises(ValueError, match="BOSS 求职方动作"):
        processor.handle(
            {
                "type": message_type,
                "payload": {"platformId": "boss_recruiter"},
            }
        )


def test_recruiter_snapshot_is_rejected_as_cross_product_input(tmp_path) -> None:
    store = BrowserActionStore(tmp_path / "bridge.sqlite3")
    processor = NativeMessageProcessor(store)

    with pytest.raises(ValueError, match="不允许该平台快照"):
        processor.handle(
            {
                "type": "page_snapshot",
                "payload": {"platformId": "boss_recruiter"},
            }
        )

    assert store.list_events() == []


def test_unknown_platform_snapshot_is_rejected_without_recording(tmp_path) -> None:
    store = BrowserActionStore(tmp_path / "bridge.sqlite3")
    processor = NativeMessageProcessor(store)

    with pytest.raises(ValueError, match="不允许该平台快照"):
        processor.handle(
            {
                "type": "page_snapshot",
                "payload": {"platformId": "unknown_platform"},
            }
        )

    assert store.list_events() == []


def test_local_poll_dispatches_without_page_refresh(tmp_path) -> None:
    store = BrowserActionStore(tmp_path / "bridge.sqlite3")
    processor = NativeMessageProcessor(store)
    action = store.enqueue_send_action(
        platform_id="boss_jobs",
        conversation_id="idle-page-test",
        recipient="虚构测试HR",
        message_text="这条消息只用于本机预检。",
    )

    response = processor.handle(
        {
            "type": "poll_actions",
            "payload": {
                "platformId": "boss_jobs",
                "pageUrl": "https://www.zhipin.com/",
            },
        }
    )

    assert response["actions"][0]["id"] == action.id
    assert response["actions"][0]["dispatchToken"]
    assert response["liveSendEnabled"] is False


def test_job_action_reaches_dom_preflight_without_clicking(tmp_path) -> None:
    store = BrowserActionStore(tmp_path / "bridge.sqlite3")
    processor = NativeMessageProcessor(store)
    action = store.enqueue_job_action(
        platform_id="boss_jobs",
        opportunity_id="job_a",
        action_type="favorite_job",
        target_url="https://www.zhipin.com/job_detail/example.html",
        expected_label="甲公司｜AI工程师",
    )

    response = processor.handle(
        {
            "type": "poll_actions",
            "payload": {
                "platformId": "boss_jobs",
                "pageUrl": "https://www.zhipin.com/job_detail/example.html",
            },
        }
    )

    dispatched = response["actions"][0]
    assert dispatched["id"] == action.id
    assert dispatched["type"] == "job_action"
    processor.handle(
        {
            "type": "preflight_result",
            "payload": {
                **_binding(dispatched),
                "ready": True,
                "domMutationPerformed": False,
            },
        }
    )
    assert store.get_job_action(action.id)["status"] == "preflight_ready"


def test_live_job_action_is_disabled(tmp_path) -> None:
    store = BrowserActionStore(tmp_path / "bridge.sqlite3")

    with pytest.raises(LiveBrowserActionDisabled):
        store.enqueue_job_action(
            platform_id="boss_jobs",
            opportunity_id="job_a",
            action_type="submit_application",
            target_url="https://www.zhipin.com/job_detail/example.html",
            expected_label="甲公司｜AI工程师",
            mode="execute",
        )


def test_dispatch_crash_requeues_dry_run_with_new_token(tmp_path) -> None:
    store = BrowserActionStore(tmp_path / "bridge.sqlite3")
    action = store.enqueue_send_action(
        platform_id="boss_jobs",
        conversation_id="crash-test",
        recipient="测试HR",
        message_text="仅做崩溃恢复测试。",
    )
    first = store.dispatch_pending("boss_jobs")[0].extension_payload()
    _expire_action(store, "browser_actions", action.id)

    second = store.dispatch_pending("boss_jobs")[0].extension_payload()

    assert second["id"] == first["id"]
    assert second["dispatchToken"] != first["dispatchToken"]
    assert second["attemptCount"] == 2


def test_stale_dispatch_token_cannot_complete_requeued_action(tmp_path) -> None:
    store = BrowserActionStore(tmp_path / "bridge.sqlite3")
    action = store.enqueue_send_action(
        platform_id="boss_jobs",
        conversation_id="stale-token",
        recipient="测试HR",
        message_text="仅做旧令牌测试。",
    )
    first = store.dispatch_pending("boss_jobs")[0].extension_payload()
    _expire_action(store, "browser_actions", action.id)
    second = store.dispatch_pending("boss_jobs")[0].extension_payload()

    with pytest.raises(ValueError, match="令牌"):
        store.record_preflight({**_binding(first), "ready": True})

    assert store.get_action(action.id)["status"] == "dispatched"
    store.record_preflight({**_binding(second), "ready": True})
    assert store.get_action(action.id)["status"] == "preflight_ready"


def test_ack_and_preflight_reject_wrong_binding_and_duplicates(tmp_path) -> None:
    store = BrowserActionStore(tmp_path / "bridge.sqlite3")
    action = store.enqueue_job_action(
        platform_id="boss_jobs",
        opportunity_id="binding-test",
        action_type="favorite_job",
        target_url="https://www.zhipin.com/job_detail/binding.html",
        expected_label="测试公司｜测试岗位",
    )
    dispatched = store.dispatch_pending_job_actions("boss_jobs")[0].extension_payload()

    with pytest.raises(ValueError, match="平台"):
        store.record_ack({**_binding(dispatched), "platformId": "other_platform"})
    with pytest.raises(ValueError, match="类型"):
        store.record_ack({**_binding(dispatched), "actionType": "contact_hr"})

    store.record_ack(_binding(dispatched))
    with pytest.raises(ValueError, match="重复|过期"):
        store.record_ack(_binding(dispatched))

    store.record_preflight({**_binding(dispatched), "ready": False})
    with pytest.raises(ValueError, match="重复|过期"):
        store.record_preflight({**_binding(dispatched), "ready": True})
    assert store.get_job_action(action.id)["status"] == "preflight_blocked"


def test_retry_limit_moves_action_to_manual_review(tmp_path) -> None:
    store = BrowserActionStore(tmp_path / "bridge.sqlite3")
    action = store.enqueue_send_action(
        platform_id="boss_jobs",
        conversation_id="retry-limit",
        recipient="测试HR",
        message_text="仅做重试上限测试。",
    )

    tokens: set[str] = set()
    for expected_attempt in range(1, MAX_DISPATCH_ATTEMPTS + 1):
        dispatched = store.dispatch_pending("boss_jobs")[0]
        assert dispatched.attempt_count == expected_attempt
        tokens.add(dispatched.dispatch_token)
        _expire_action(store, "browser_actions", action.id)
        store.recover_expired_dispatches()

    stored = store.get_action(action.id)
    assert len(tokens) == MAX_DISPATCH_ATTEMPTS
    assert stored["status"] == "manual_review"
    assert stored["review_reason"] == "dispatch_attempt_limit_reached"
    assert store.dispatch_pending("boss_jobs") == []


def test_expired_future_live_action_is_never_automatically_retried(tmp_path) -> None:
    store = BrowserActionStore(tmp_path / "bridge.sqlite3")
    now = "2000-01-01T00:00:00+00:00"
    with store._connect() as connection:
        connection.execute("PRAGMA ignore_check_constraints = ON")
        connection.execute(
            """
            INSERT INTO browser_actions (
                id, platform_id, conversation_id, recipient, message_text,
                mode, status, created_at, updated_at, dispatch_token,
                lease_expires_at, attempt_count
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "future-live-action",
                "boss_jobs",
                "future-live",
                "测试HR",
                "不会真实发送",
                "execute",
                "dispatched",
                now,
                now,
                "future-live-token",
                now,
                1,
            ),
        )

    store.recover_expired_dispatches()

    stored = store.get_action("future-live-action")
    assert stored["status"] == "manual_review"
    assert stored["review_reason"] == "live_action_outcome_unknown"
    assert store.dispatch_pending("boss_jobs") == []


def test_legacy_database_is_migrated_and_stranded_dispatch_is_recovered(tmp_path) -> None:
    database_path = tmp_path / "legacy.sqlite3"
    with sqlite3.connect(database_path) as connection:
        connection.execute(
            """
            CREATE TABLE browser_actions (
                id TEXT PRIMARY KEY,
                platform_id TEXT NOT NULL,
                conversation_id TEXT NOT NULL,
                recipient TEXT NOT NULL,
                message_text TEXT NOT NULL,
                mode TEXT NOT NULL CHECK(mode = 'dry_run'),
                status TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                preflight_json TEXT NOT NULL DEFAULT '{}'
            )
            """
        )
        connection.execute(
            """
            INSERT INTO browser_actions (
                id, platform_id, conversation_id, recipient, message_text,
                mode, status, created_at, updated_at
            ) VALUES ('legacy-action', 'boss_jobs', 'legacy', '测试HR',
                      '旧库恢复测试', 'dry_run', 'dispatched',
                      '2026-01-01T00:00:00+00:00', '2026-01-01T00:00:00+00:00')
            """
        )

    store = BrowserActionStore(database_path)
    dispatched = store.dispatch_pending("boss_jobs")

    assert dispatched[0].id == "legacy-action"
    assert dispatched[0].attempt_count == 1
    assert dispatched[0].dispatch_token
    columns = {
        row["name"]
        for row in store._connect().execute("PRAGMA table_info(browser_actions)").fetchall()
    }
    assert {"dispatch_token", "lease_expires_at", "attempt_count", "review_reason"} <= columns
