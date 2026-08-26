from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
import sqlite3
from typing import Iterator

from .models import ChatMessage, MessageDirection, utc_now_iso


@dataclass(frozen=True, slots=True)
class SendEvent:
    event_id: int
    conversation_id: str
    incoming_fingerprint: str
    reply_text: str
    mode: str
    success: bool
    error_message: str
    sent_at: str


class ConversationStore:
    """File-backed SQLite persistence for context, deduplication and auditing.

    Each public operation creates and closes its own connection.  This avoids
    sharing SQLite connection objects between the UI and polling threads while
    WAL mode and a busy timeout keep short concurrent writes reliable.
    """

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        if str(path) == ":memory:":
            raise ValueError("ConversationStore requires a file-backed database")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=5.0)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 5000")
        return connection

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        connection = self._connect()
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def _initialize(self) -> None:
        with self._connection() as connection:
            connection.execute("PRAGMA journal_mode = WAL")
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS conversation_messages (
                    message_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    conversation_id TEXT NOT NULL,
                    direction TEXT NOT NULL,
                    text TEXT NOT NULL,
                    left_position INTEGER NOT NULL,
                    top_position INTEGER NOT NULL,
                    right_position INTEGER NOT NULL,
                    bottom_position INTEGER NOT NULL,
                    observed_at TEXT NOT NULL,
                    sender_name TEXT NOT NULL DEFAULT '',
                    fingerprint TEXT NOT NULL DEFAULT ''
                );

                CREATE INDEX IF NOT EXISTS idx_conversation_messages_recent
                ON conversation_messages(conversation_id, message_id DESC);

                CREATE TABLE IF NOT EXISTS processed_incoming (
                    conversation_id TEXT NOT NULL,
                    fingerprint TEXT NOT NULL,
                    status TEXT NOT NULL,
                    reply_text TEXT NOT NULL DEFAULT '',
                    processed_at TEXT NOT NULL,
                    PRIMARY KEY (conversation_id, fingerprint)
                );

                CREATE TABLE IF NOT EXISTS send_events (
                    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    conversation_id TEXT NOT NULL,
                    incoming_fingerprint TEXT NOT NULL,
                    reply_text TEXT NOT NULL,
                    mode TEXT NOT NULL,
                    success INTEGER NOT NULL CHECK (success IN (0, 1)),
                    error_message TEXT NOT NULL DEFAULT '',
                    sent_at TEXT NOT NULL,
                    sent_local_date TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_send_events_daily
                ON send_events(sent_local_date, success, conversation_id);
                """
            )
            columns = {
                row["name"]
                for row in connection.execute(
                    "PRAGMA table_info(conversation_messages)"
                ).fetchall()
            }
            if "sender_name" not in columns:
                connection.execute(
                    "ALTER TABLE conversation_messages "
                    "ADD COLUMN sender_name TEXT NOT NULL DEFAULT ''"
                )

    def append_message(
        self,
        conversation_id: str,
        message: ChatMessage,
        fingerprint: str = "",
    ) -> int:
        self._require_conversation_id(conversation_id)
        with self._connection() as connection:
            cursor = connection.execute(
                """
                INSERT INTO conversation_messages (
                    conversation_id, direction, text,
                    left_position, top_position, right_position, bottom_position,
                    observed_at, sender_name, fingerprint
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                self._message_values(conversation_id, message, fingerprint),
            )
            return int(cursor.lastrowid)

    def append_messages(
        self,
        conversation_id: str,
        messages: list[ChatMessage],
        fingerprint: str = "",
    ) -> list[int]:
        self._require_conversation_id(conversation_id)
        identifiers: list[int] = []
        with self._connection() as connection:
            for message in messages:
                cursor = connection.execute(
                    """
                    INSERT INTO conversation_messages (
                        conversation_id, direction, text,
                        left_position, top_position, right_position, bottom_position,
                        observed_at, sender_name, fingerprint
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    self._message_values(conversation_id, message, fingerprint),
                )
                identifiers.append(int(cursor.lastrowid))
        return identifiers

    def recent_messages(
        self,
        conversation_id: str,
        limit: int = 10,
    ) -> list[ChatMessage]:
        self._require_conversation_id(conversation_id)
        if limit < 1:
            raise ValueError("limit must be at least one")
        with self._connection() as connection:
            rows = connection.execute(
                """
                SELECT direction, text, left_position, top_position,
                       right_position, bottom_position, observed_at, sender_name
                FROM conversation_messages
                WHERE conversation_id = ?
                ORDER BY message_id DESC
                LIMIT ?
                """,
                (conversation_id, limit),
            ).fetchall()
        return [
            ChatMessage(
                direction=MessageDirection(row["direction"]),
                text=row["text"],
                left=row["left_position"],
                top=row["top_position"],
                right=row["right_position"],
                bottom=row["bottom_position"],
                observed_at=row["observed_at"],
                sender_name=row["sender_name"],
            )
            for row in reversed(rows)
        ]

    def recent_context(
        self,
        conversation_id: str,
        limit: int = 10,
    ) -> list[ChatMessage]:
        return self.recent_messages(conversation_id, limit=limit)

    def is_processed(self, conversation_id: str, fingerprint: str) -> bool:
        self._require_conversation_id(conversation_id)
        self._require_fingerprint(fingerprint)
        with self._connection() as connection:
            row = connection.execute(
                """
                SELECT 1
                FROM processed_incoming
                WHERE conversation_id = ? AND fingerprint = ?
                """,
                (conversation_id, fingerprint),
            ).fetchone()
        return row is not None

    def mark_processed(
        self,
        conversation_id: str,
        fingerprint: str,
        status: str = "replied",
        reply_text: str = "",
        processed_at: str = "",
    ) -> None:
        self._require_conversation_id(conversation_id)
        self._require_fingerprint(fingerprint)
        if not status.strip():
            raise ValueError("status cannot be empty")
        with self._connection() as connection:
            connection.execute(
                """
                INSERT INTO processed_incoming (
                    conversation_id, fingerprint, status, reply_text, processed_at
                ) VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(conversation_id, fingerprint) DO UPDATE SET
                    status = excluded.status,
                    reply_text = excluded.reply_text,
                    processed_at = excluded.processed_at
                """,
                (
                    conversation_id,
                    fingerprint,
                    status.strip(),
                    reply_text,
                    processed_at or utc_now_iso(),
                ),
            )

    def record_send_event(
        self,
        conversation_id: str,
        incoming_fingerprint: str,
        reply_text: str,
        mode: str = "manual",
        success: bool = True,
        error_message: str = "",
        sent_at: datetime | str | None = None,
    ) -> int:
        self._require_conversation_id(conversation_id)
        self._require_fingerprint(incoming_fingerprint)
        if not mode.strip():
            raise ValueError("mode cannot be empty")
        timestamp, local_day = self._timestamp_and_local_day(sent_at)
        with self._connection() as connection:
            cursor = connection.execute(
                """
                INSERT INTO send_events (
                    conversation_id, incoming_fingerprint, reply_text, mode,
                    success, error_message, sent_at, sent_local_date
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    conversation_id,
                    incoming_fingerprint,
                    reply_text,
                    mode.strip(),
                    int(success),
                    error_message,
                    timestamp,
                    local_day,
                ),
            )
            return int(cursor.lastrowid)

    def daily_send_count(
        self,
        conversation_id: str | None = None,
        day: date | str | None = None,
    ) -> int:
        if conversation_id is not None:
            self._require_conversation_id(conversation_id)
        if day is None:
            local_day = datetime.now().astimezone().date().isoformat()
        elif isinstance(day, date):
            local_day = day.isoformat()
        else:
            local_day = date.fromisoformat(day).isoformat()
        query = (
            "SELECT COUNT(*) FROM send_events "
            "WHERE sent_local_date = ? AND success = 1"
        )
        parameters: list[object] = [local_day]
        if conversation_id is not None:
            query += " AND conversation_id = ?"
            parameters.append(conversation_id)
        with self._connection() as connection:
            row = connection.execute(query, parameters).fetchone()
        return int(row[0])

    def recent_send_events(self, limit: int = 20) -> list[SendEvent]:
        if limit < 1:
            raise ValueError("limit must be at least one")
        with self._connection() as connection:
            rows = connection.execute(
                """
                SELECT event_id, conversation_id, incoming_fingerprint,
                       reply_text, mode, success, error_message, sent_at
                FROM send_events
                ORDER BY event_id DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [
            SendEvent(
                event_id=row["event_id"],
                conversation_id=row["conversation_id"],
                incoming_fingerprint=row["incoming_fingerprint"],
                reply_text=row["reply_text"],
                mode=row["mode"],
                success=bool(row["success"]),
                error_message=row["error_message"],
                sent_at=row["sent_at"],
            )
            for row in rows
        ]

    @staticmethod
    def _message_values(
        conversation_id: str,
        message: ChatMessage,
        fingerprint: str,
    ) -> tuple[object, ...]:
        return (
            conversation_id,
            message.direction.value,
            message.text,
            message.left,
            message.top,
            message.right,
            message.bottom,
            message.observed_at or utc_now_iso(),
            message.sender_name,
            fingerprint,
        )

    @staticmethod
    def _timestamp_and_local_day(
        value: datetime | str | None,
    ) -> tuple[str, str]:
        if value is None:
            timestamp = datetime.now().astimezone()
        elif isinstance(value, str):
            timestamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if timestamp.tzinfo is None:
                timestamp = timestamp.astimezone()
        else:
            timestamp = value
            if timestamp.tzinfo is None:
                timestamp = timestamp.astimezone()
        local_day = timestamp.astimezone().date().isoformat()
        utc_timestamp = timestamp.astimezone(timezone.utc).isoformat()
        return utc_timestamp, local_day

    @staticmethod
    def _require_conversation_id(conversation_id: str) -> None:
        if not conversation_id.strip():
            raise ValueError("conversation_id cannot be empty")

    @staticmethod
    def _require_fingerprint(fingerprint: str) -> None:
        if not fingerprint.strip():
            raise ValueError("fingerprint cannot be empty")
