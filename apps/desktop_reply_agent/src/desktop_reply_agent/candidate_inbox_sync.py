from __future__ import annotations

import json
import sqlite3
from hashlib import sha256
from pathlib import Path
from typing import Any

from .browser_companion_sync import default_bridge_database_path
from .candidate_automation_store import CandidateAutomationStore

INBOX_CURSOR_PREFIX = "boss_candidate_inbox"


class CandidateInboxSyncError(RuntimeError):
    pass


class CandidateInboxSyncService:
    """Import bounded candidate-side BOSS chat snapshots from the local bridge."""

    def __init__(
        self,
        store: CandidateAutomationStore,
        bridge_database_path: Path | None = None,
    ) -> None:
        self.store = store
        self.bridge_database_path = (
            bridge_database_path or default_bridge_database_path()
        )

    def _connect_read_only(self) -> sqlite3.Connection:
        uri = self.bridge_database_path.resolve().as_uri() + "?mode=ro"
        connection = sqlite3.connect(uri, uri=True, timeout=3)
        connection.row_factory = sqlite3.Row
        return connection

    def _bridge_identity(self) -> str:
        if not self.bridge_database_path.is_file():
            return ""
        try:
            with self._connect_read_only() as connection:
                row = connection.execute(
                    """
                    SELECT metadata_value FROM bridge_metadata
                    WHERE metadata_key = 'instance_id'
                    """
                ).fetchone()
        except sqlite3.Error as exc:
            raise CandidateInboxSyncError(
                f"无法读取浏览器伴侣身份：{exc}"
            ) from exc
        if row is not None and str(row["metadata_value"]).strip():
            return str(row["metadata_value"]).strip()
        stat = self.bridge_database_path.stat()
        material = "|".join(
            (
                str(self.bridge_database_path.resolve()),
                str(getattr(stat, "st_ctime_ns", 0)),
                str(stat.st_size),
            )
        )
        return "legacy_" + sha256(material.encode("utf-8")).hexdigest()[:24]

    @staticmethod
    def _cursor_key(bridge_identity: str) -> str:
        digest = sha256(bridge_identity.encode("utf-8")).hexdigest()[:24]
        return f"{INBOX_CURSOR_PREFIX}:{digest}"

    @staticmethod
    def _bounded_inbox(
        payload: dict[str, Any],
        *,
        account_scope: str,
    ) -> dict[str, Any] | None:
        inbox = payload.get("candidateInbox")
        if not isinstance(inbox, dict):
            return None
        conversations = inbox.get("conversations")
        active = inbox.get("activeConversation")
        if not isinstance(conversations, list):
            conversations = []
        bounded = {
            "schemaVersion": 1,
            "platformId": "boss_jobs_candidate",
            "accountScope": account_scope,
            "observedAt": str(payload.get("observedAt", ""))[:80],
            "conversations": [
                item for item in conversations[:200] if isinstance(item, dict)
            ],
            "activeConversation": active if isinstance(active, dict) else None,
        }
        return bounded

    def sync(self, *, limit: int = 500) -> dict[str, int]:
        identity = self._bridge_identity()
        if not identity:
            return {
                "scannedEvents": 0,
                "snapshots": 0,
                "insertedMessages": 0,
                "newInboundMessages": 0,
            }
        cursor_key = self._cursor_key(identity)
        account_scope = (
            "project_browser_profile:boss_jobs_candidate:"
            + sha256(identity.encode("utf-8")).hexdigest()[:24]
        )
        cursor = self.store.load_cursor(cursor_key)
        try:
            with self._connect_read_only() as connection:
                rows = connection.execute(
                    """
                    SELECT id, payload_json
                    FROM browser_events
                    WHERE id > ? AND event_type = 'page_snapshot'
                        AND platform_id = 'boss_jobs'
                    ORDER BY id ASC LIMIT ?
                    """,
                    (cursor, max(1, min(int(limit), 2000))),
                ).fetchall()
        except sqlite3.Error as exc:
            raise CandidateInboxSyncError(
                f"读取BOSS求职端会话快照失败：{exc}"
            ) from exc
        snapshots = 0
        inserted = 0
        inbound = 0
        maximum_id = cursor
        for row in rows:
            maximum_id = max(maximum_id, int(row["id"]))
            try:
                payload = json.loads(row["payload_json"])
            except (TypeError, json.JSONDecodeError):
                continue
            if not isinstance(payload, dict):
                continue
            inbox = self._bounded_inbox(payload, account_scope=account_scope)
            if inbox is None:
                continue
            result = self.store.record_inbox_snapshot(
                inbox,
                enqueue_replies=cursor > 0,
            )
            snapshots += 1
            inserted += result["insertedMessages"]
            inbound += result["newInboundMessages"]
        self.store.save_cursor(cursor_key, maximum_id)
        return {
            "scannedEvents": len(rows),
            "snapshots": snapshots,
            "insertedMessages": inserted,
            "newInboundMessages": inbound,
        }
