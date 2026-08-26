from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hmac
import json
import os
from pathlib import Path
import secrets
import sqlite3
from typing import Any
from urllib.parse import urlparse
from uuid import uuid4


DISPATCH_LEASE_SECONDS = 120
MAX_DISPATCH_ATTEMPTS = 3
ACTIVE_DISPATCH_STATUSES = frozenset({"dispatched", "acknowledged"})


class LiveBrowserActionDisabled(RuntimeError):
    pass


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _utc_text(value: datetime | None = None) -> str:
    return (value or _utc_now()).astimezone(timezone.utc).isoformat()


def default_database_path() -> Path:
    if configured_root := os.environ.get("AI_CAREER_AGENT_DATA_ROOT", "").strip():
        return Path(configured_root) / "browser_companion" / "bridge.sqlite3"
    root = Path(os.environ.get("LOCALAPPDATA", Path.home()))
    return root / "ai_career_agent" / "browser_companion" / "bridge.sqlite3"


@dataclass(frozen=True, slots=True)
class BrowserSendAction:
    id: str
    platform_id: str
    conversation_id: str
    recipient: str
    message_text: str
    mode: str
    status: str
    created_at: str
    dispatch_token: str = ""
    lease_expires_at: str = ""
    attempt_count: int = 0

    def extension_payload(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "type": "send_message",
            "platformId": self.platform_id,
            "conversationId": self.conversation_id,
            "recipient": self.recipient,
            "messageText": self.message_text,
            "mode": self.mode,
            "createdAt": self.created_at,
            "dispatchToken": self.dispatch_token,
            "leaseExpiresAt": self.lease_expires_at,
            "attemptCount": self.attempt_count,
        }


JOB_ACTION_TYPES = frozenset(
    {
        "open_job",
        "favorite_job",
        "follow_company",
        "submit_application",
        "contact_hr",
    }
)


@dataclass(frozen=True, slots=True)
class BrowserJobAction:
    id: str
    platform_id: str
    opportunity_id: str
    action_type: str
    target_url: str
    expected_label: str
    mode: str
    status: str
    created_at: str
    dispatch_token: str = ""
    lease_expires_at: str = ""
    attempt_count: int = 0

    def extension_payload(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "type": "job_action",
            "platformId": self.platform_id,
            "opportunityId": self.opportunity_id,
            "actionType": self.action_type,
            "targetUrl": self.target_url,
            "expectedLabel": self.expected_label,
            "mode": self.mode,
            "createdAt": self.created_at,
            "dispatchToken": self.dispatch_token,
            "leaseExpiresAt": self.lease_expires_at,
            "attemptCount": self.attempt_count,
        }


class BrowserActionStore:
    _ACTION_TABLES = ("browser_actions", "browser_job_actions")
    _DISPATCH_COLUMNS = {
        "dispatch_token": "TEXT NOT NULL DEFAULT ''",
        "lease_expires_at": "TEXT NOT NULL DEFAULT ''",
        "attempt_count": "INTEGER NOT NULL DEFAULT 0",
        "last_dispatch_at": "TEXT NOT NULL DEFAULT ''",
        "acknowledged_at": "TEXT NOT NULL DEFAULT ''",
        "review_reason": "TEXT NOT NULL DEFAULT ''",
    }

    def __init__(self, database_path: Path | None = None) -> None:
        self.database_path = database_path or default_database_path()
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database_path, timeout=10)
        connection.row_factory = sqlite3.Row
        return connection

    def _initialize(self) -> None:
        with self._connect() as connection:
            connection.executescript(
                """
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS browser_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    event_type TEXT NOT NULL,
                    platform_id TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS bridge_metadata (
                    metadata_key TEXT PRIMARY KEY,
                    metadata_value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS browser_actions (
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
                );
                CREATE INDEX IF NOT EXISTS browser_actions_queue_idx
                    ON browser_actions(platform_id, status, created_at);
                CREATE TABLE IF NOT EXISTS browser_job_actions (
                    id TEXT PRIMARY KEY,
                    platform_id TEXT NOT NULL,
                    opportunity_id TEXT NOT NULL,
                    action_type TEXT NOT NULL,
                    target_url TEXT NOT NULL,
                    expected_label TEXT NOT NULL,
                    mode TEXT NOT NULL CHECK(mode = 'dry_run'),
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    preflight_json TEXT NOT NULL DEFAULT '{}'
                );
                CREATE INDEX IF NOT EXISTS browser_job_actions_queue_idx
                    ON browser_job_actions(platform_id, status, created_at);
                """
            )
            connection.execute(
                """
                INSERT OR IGNORE INTO bridge_metadata(metadata_key, metadata_value)
                VALUES ('instance_id', ?)
                """,
                (f"bridge_{uuid4().hex}",),
            )
            for table_name in self._ACTION_TABLES:
                columns = {
                    row["name"]
                    for row in connection.execute(f"PRAGMA table_info({table_name})").fetchall()
                }
                for column_name, definition in self._DISPATCH_COLUMNS.items():
                    if column_name not in columns:
                        try:
                            connection.execute(
                                f"ALTER TABLE {table_name} ADD COLUMN {column_name} {definition}"
                            )
                        except sqlite3.OperationalError as exc:
                            # sendNativeMessage may start more than one short-lived host;
                            # another process can finish the same additive migration first.
                            if "duplicate column name" not in str(exc).lower():
                                raise

    @staticmethod
    def _validate_text(value: str, field_name: str, maximum_length: int) -> str:
        normalized = " ".join(value.split())
        if not normalized:
            raise ValueError(f"{field_name}不能为空")
        if len(normalized) > maximum_length:
            raise ValueError(f"{field_name}超过{maximum_length}字")
        return normalized

    def enqueue_send_action(
        self,
        *,
        platform_id: str,
        conversation_id: str,
        recipient: str,
        message_text: str,
        mode: str = "dry_run",
    ) -> BrowserSendAction:
        if mode != "dry_run":
            raise LiveBrowserActionDisabled("当前构建禁止创建真实浏览器发送动作")
        platform = self._validate_text(platform_id, "平台", 40)
        conversation = self._validate_text(conversation_id, "会话标识", 160)
        target = self._validate_text(recipient, "目标联系人", 120)
        message = self._validate_text(message_text, "消息", 500)
        action = BrowserSendAction(
            id=uuid4().hex,
            platform_id=platform,
            conversation_id=conversation,
            recipient=target,
            message_text=message,
            mode="dry_run",
            status="pending",
            created_at=_utc_text(),
        )
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO browser_actions (
                    id, platform_id, conversation_id, recipient, message_text,
                    mode, status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    action.id,
                    action.platform_id,
                    action.conversation_id,
                    action.recipient,
                    action.message_text,
                    action.mode,
                    action.status,
                    action.created_at,
                    action.created_at,
                ),
            )
        return action

    def enqueue_job_action(
        self,
        *,
        platform_id: str,
        opportunity_id: str,
        action_type: str,
        target_url: str,
        expected_label: str,
        mode: str = "dry_run",
    ) -> BrowserJobAction:
        if mode != "dry_run":
            raise LiveBrowserActionDisabled("当前构建禁止创建真实岗位操作")
        platform = self._validate_text(platform_id, "平台", 40)
        opportunity = self._validate_text(opportunity_id, "岗位标识", 160)
        normalized_action = self._validate_text(action_type, "岗位动作", 40)
        if normalized_action not in JOB_ACTION_TYPES:
            raise ValueError("不支持的岗位动作")
        url = self._validate_text(target_url, "目标岗位链接", 1000)
        parsed = urlparse(url)
        if parsed.scheme != "https" or not parsed.netloc:
            raise ValueError("目标岗位链接必须是完整HTTPS地址")
        label = self._validate_text(expected_label, "预期目标", 240)
        action = BrowserJobAction(
            id=uuid4().hex,
            platform_id=platform,
            opportunity_id=opportunity,
            action_type=normalized_action,
            target_url=url,
            expected_label=label,
            mode="dry_run",
            status="pending",
            created_at=_utc_text(),
        )
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO browser_job_actions (
                    id, platform_id, opportunity_id, action_type, target_url,
                    expected_label, mode, status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    action.id,
                    action.platform_id,
                    action.opportunity_id,
                    action.action_type,
                    action.target_url,
                    action.expected_label,
                    action.mode,
                    action.status,
                    action.created_at,
                    action.created_at,
                ),
            )
        return action

    def record_event(self, event_type: str, platform_id: str, payload: dict[str, Any]) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO browser_events (event_type, platform_id, payload_json, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (
                    event_type,
                    platform_id,
                    json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
                    _utc_text(),
                ),
            )

    @staticmethod
    def _recover_table(
        connection: sqlite3.Connection,
        table_name: str,
        now_text: str,
    ) -> None:
        expired_clause = "status IN ('dispatched', 'acknowledged') AND (lease_expires_at = '' OR lease_expires_at <= ?)"
        connection.execute(
            f"""
            UPDATE {table_name}
            SET status = 'pending', dispatch_token = '', lease_expires_at = '',
                acknowledged_at = '', updated_at = ?, review_reason = 'lease_expired_retry'
            WHERE {expired_clause} AND mode = 'dry_run' AND attempt_count < ?
            """,
            (now_text, now_text, MAX_DISPATCH_ATTEMPTS),
        )
        connection.execute(
            f"""
            UPDATE {table_name}
            SET status = 'manual_review', dispatch_token = '', lease_expires_at = '',
                updated_at = ?,
                review_reason = CASE
                    WHEN mode <> 'dry_run' THEN 'live_action_outcome_unknown'
                    ELSE 'dispatch_attempt_limit_reached'
                END
            WHERE {expired_clause} AND (mode <> 'dry_run' OR attempt_count >= ?)
            """,
            (now_text, now_text, MAX_DISPATCH_ATTEMPTS),
        )
        connection.execute(
            f"""
            UPDATE {table_name}
            SET status = 'manual_review', updated_at = ?,
                review_reason = 'dispatch_attempt_limit_reached'
            WHERE status = 'pending' AND attempt_count >= ?
            """,
            (now_text, MAX_DISPATCH_ATTEMPTS),
        )
        connection.execute(
            f"""
            UPDATE {table_name}
            SET status = 'manual_review', updated_at = ?,
                review_reason = 'live_action_requires_manual_review'
            WHERE status = 'pending' AND mode <> 'dry_run'
            """,
            (now_text,),
        )

    def recover_expired_dispatches(self, now: datetime | None = None) -> None:
        now_text = _utc_text(now)
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            for table_name in self._ACTION_TABLES:
                self._recover_table(connection, table_name, now_text)

    def _dispatch_rows(
        self,
        table_name: str,
        platform_id: str,
        limit: int,
        now: datetime | None = None,
    ) -> list[sqlite3.Row]:
        now_value = (now or _utc_now()).astimezone(timezone.utc)
        now_text = _utc_text(now_value)
        lease_text = _utc_text(now_value + timedelta(seconds=DISPATCH_LEASE_SECONDS))
        dispatched_rows: list[sqlite3.Row] = []
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            self._recover_table(connection, table_name, now_text)
            rows = connection.execute(
                f"""
                SELECT * FROM {table_name}
                WHERE platform_id = ? AND status = 'pending' AND mode = 'dry_run'
                  AND attempt_count < ?
                ORDER BY created_at ASC
                LIMIT ?
                """,
                (platform_id, MAX_DISPATCH_ATTEMPTS, max(1, min(limit, 3))),
            ).fetchall()
            for row in rows:
                dispatch_token = secrets.token_urlsafe(32)
                cursor = connection.execute(
                    f"""
                    UPDATE {table_name}
                    SET status = 'dispatched', dispatch_token = ?, lease_expires_at = ?,
                        attempt_count = attempt_count + 1, last_dispatch_at = ?,
                        acknowledged_at = '', updated_at = ?, review_reason = ''
                    WHERE id = ? AND status = 'pending' AND mode = 'dry_run'
                    """,
                    (dispatch_token, lease_text, now_text, now_text, row["id"]),
                )
                if cursor.rowcount != 1:
                    continue
                dispatched_rows.append(
                    connection.execute(
                        f"SELECT * FROM {table_name} WHERE id = ?",
                        (row["id"],),
                    ).fetchone()
                )
        return dispatched_rows

    def dispatch_pending(self, platform_id: str, limit: int = 3) -> list[BrowserSendAction]:
        rows = self._dispatch_rows("browser_actions", platform_id, limit)
        return [
            BrowserSendAction(
                id=row["id"],
                platform_id=row["platform_id"],
                conversation_id=row["conversation_id"],
                recipient=row["recipient"],
                message_text=row["message_text"],
                mode=row["mode"],
                status=row["status"],
                created_at=row["created_at"],
                dispatch_token=row["dispatch_token"],
                lease_expires_at=row["lease_expires_at"],
                attempt_count=row["attempt_count"],
            )
            for row in rows
        ]

    def dispatch_pending_job_actions(
        self,
        platform_id: str,
        limit: int = 3,
    ) -> list[BrowserJobAction]:
        rows = self._dispatch_rows("browser_job_actions", platform_id, limit)
        return [
            BrowserJobAction(
                id=row["id"],
                platform_id=row["platform_id"],
                opportunity_id=row["opportunity_id"],
                action_type=row["action_type"],
                target_url=row["target_url"],
                expected_label=row["expected_label"],
                mode=row["mode"],
                status=row["status"],
                created_at=row["created_at"],
                dispatch_token=row["dispatch_token"],
                lease_expires_at=row["lease_expires_at"],
                attempt_count=row["attempt_count"],
            )
            for row in rows
        ]

    @staticmethod
    def _binding_values(result: dict[str, Any]) -> tuple[str, str, str, str]:
        action_id = str(result.get("actionId", "")).strip()
        platform_id = str(result.get("platformId", "")).strip()
        action_type = str(result.get("actionType", "")).strip()
        dispatch_token = str(result.get("dispatchToken", "")).strip()
        if not all((action_id, platform_id, action_type, dispatch_token)):
            raise ValueError("动作回执缺少actionId、platformId、actionType或dispatchToken")
        return action_id, platform_id, action_type, dispatch_token

    @staticmethod
    def _locate_action(
        connection: sqlite3.Connection,
        action_id: str,
    ) -> tuple[str, sqlite3.Row] | None:
        matches: list[tuple[str, sqlite3.Row]] = []
        for table_name in BrowserActionStore._ACTION_TABLES:
            row = connection.execute(
                f"SELECT * FROM {table_name} WHERE id = ?",
                (action_id,),
            ).fetchone()
            if row is not None:
                matches.append((table_name, row))
        if len(matches) > 1:
            raise ValueError("动作标识发生冲突，必须人工检查")
        return matches[0] if matches else None

    @staticmethod
    def _validate_binding(
        table_name: str,
        row: sqlite3.Row,
        *,
        platform_id: str,
        action_type: str,
        dispatch_token: str,
        accepted_statuses: frozenset[str],
        now_text: str,
    ) -> str | None:
        expected_action_type = "send_message" if table_name == "browser_actions" else row["action_type"]
        if row["status"] not in accepted_statuses:
            return "动作不在可回执状态，可能是重复或过期回执"
        if row["mode"] != "dry_run":
            return "非模拟动作结果未知，必须人工检查"
        if row["platform_id"] != platform_id:
            return "回执平台与派发动作不一致"
        if expected_action_type != action_type:
            return "回执动作类型与派发动作不一致"
        if not hmac.compare_digest(str(row["dispatch_token"]), dispatch_token):
            return "派发令牌无效或已经过期"
        if not row["lease_expires_at"] or row["lease_expires_at"] <= now_text:
            return "派发租约已经过期"
        return None

    def record_ack(self, result: dict[str, Any]) -> None:
        action_id, platform_id, action_type, dispatch_token = self._binding_values(result)
        now_text = _utc_text()
        error: str | None = None
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            located = self._locate_action(connection, action_id)
            if located is None:
                error = "没有找到对应的模拟浏览器动作"
            else:
                table_name, row = located
                binding_error = self._validate_binding(
                    table_name,
                    row,
                    platform_id=platform_id,
                    action_type=action_type,
                    dispatch_token=dispatch_token,
                    accepted_statuses=frozenset({"dispatched"}),
                    now_text=now_text,
                )
                if binding_error:
                    error = binding_error
                    if binding_error == "派发租约已经过期":
                        self._recover_table(connection, table_name, now_text)
                    elif binding_error == "非模拟动作结果未知，必须人工检查":
                        connection.execute(
                            f"""
                            UPDATE {table_name}
                            SET status = 'manual_review', dispatch_token = '',
                                lease_expires_at = '', updated_at = ?,
                                review_reason = 'live_action_outcome_unknown'
                            WHERE id = ?
                            """,
                            (now_text, action_id),
                        )
                else:
                    connection.execute(
                        f"""
                        UPDATE {table_name}
                        SET status = 'acknowledged', acknowledged_at = ?, updated_at = ?
                        WHERE id = ? AND status = 'dispatched'
                        """,
                        (now_text, now_text, action_id),
                    )
        if error:
            raise ValueError(error)

    def record_preflight(self, result: dict[str, Any]) -> None:
        action_id, platform_id, action_type, dispatch_token = self._binding_values(result)
        now_text = _utc_text()
        error: str | None = None
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            located = self._locate_action(connection, action_id)
            if located is None:
                error = "没有找到对应的模拟浏览器动作"
            else:
                table_name, row = located
                binding_error = self._validate_binding(
                    table_name,
                    row,
                    platform_id=platform_id,
                    action_type=action_type,
                    dispatch_token=dispatch_token,
                    accepted_statuses=ACTIVE_DISPATCH_STATUSES,
                    now_text=now_text,
                )
                if binding_error:
                    error = binding_error
                    if binding_error == "派发租约已经过期":
                        self._recover_table(connection, table_name, now_text)
                    elif binding_error == "非模拟动作结果未知，必须人工检查":
                        connection.execute(
                            f"""
                            UPDATE {table_name}
                            SET status = 'manual_review', dispatch_token = '',
                                lease_expires_at = '', updated_at = ?,
                                review_reason = 'live_action_outcome_unknown'
                            WHERE id = ?
                            """,
                            (now_text, action_id),
                        )
                else:
                    if result.get("domMutationPerformed") is True:
                        status = "blocked_security_violation"
                    else:
                        status = "preflight_ready" if result.get("ready") is True else "preflight_blocked"
                    stored_result = dict(result)
                    stored_result.pop("dispatchToken", None)
                    connection.execute(
                        f"""
                        UPDATE {table_name}
                        SET status = ?, updated_at = ?, preflight_json = ?,
                            dispatch_token = '', lease_expires_at = ''
                        WHERE id = ? AND status IN ('dispatched', 'acknowledged')
                        """,
                        (
                            status,
                            now_text,
                            json.dumps(stored_result, ensure_ascii=False, separators=(",", ":")),
                            action_id,
                        ),
                    )
        if error:
            raise ValueError(error)

    def list_actions(self, limit: int = 20) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM browser_actions ORDER BY created_at DESC LIMIT ?",
                (max(1, min(limit, 100)),),
            ).fetchall()
        return [dict(row) for row in rows]

    def get_action(self, action_id: str) -> dict[str, Any] | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM browser_actions WHERE id = ?",
                (action_id.strip(),),
            ).fetchone()
        return dict(row) if row is not None else None

    def list_job_actions(self, limit: int = 20) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM browser_job_actions ORDER BY created_at DESC LIMIT ?",
                (max(1, min(limit, 100)),),
            ).fetchall()
        return [dict(row) for row in rows]

    def get_job_action(self, action_id: str) -> dict[str, Any] | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM browser_job_actions WHERE id = ?",
                (action_id.strip(),),
            ).fetchone()
        return dict(row) if row is not None else None

    def list_events(self, limit: int = 20) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT id, event_type, platform_id, payload_json, created_at
                FROM browser_events
                ORDER BY id DESC
                LIMIT ?
                """,
                (max(1, min(limit, 100)),),
            ).fetchall()
        return [dict(row) for row in rows]
