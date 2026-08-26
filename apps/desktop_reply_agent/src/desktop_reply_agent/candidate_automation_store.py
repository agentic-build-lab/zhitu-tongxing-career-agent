from __future__ import annotations

import json
import secrets
import sqlite3
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path
from typing import Any
from uuid import uuid4

from .candidate_conversation_identity import (
    conversation_identity_fingerprint,
    conversation_message_key,
    exact_identity_match,
    normalize_account_scope,
    normalize_platform_id,
    scoped_conversation_id,
)
from .candidate_follow_up_policy import (
    is_explicit_rejection,
    minimum_follow_up_time,
    parse_utc_datetime,
    validate_follow_up_message,
)
from .candidate_reply_intent import (
    classify_inbound_reply_intent,
    inbound_reply_priority,
)

ACTIVE_WORK_STATUSES = frozenset({"pending", "claimed", "cooldown"})
TERMINAL_WORK_STATUSES = frozenset(
    {"completed", "skipped", "failed", "manual_review", "cancelled"}
)
RUNTIME_ID = "candidate_automation"
DEFAULT_CANDIDATE_ACCOUNT_SCOPE = "project_browser_profile:boss_jobs_candidate"
CANDIDATE_AUTOMATION_SCHEMA_VERSION = 3
CONVERSION_EVENT_TYPES = frozenset(
    {
        "job_discovered",
        "job_verified",
        "research_ready",
        "resume_ready",
        "outreach_ready",
        "application_confirmed",
        "first_outreach_confirmed",
        "recruiter_reply_observed",
        "qualified_reply_observed",
        "resume_requested",
        "resume_sent_confirmed",
        "candidate_reply_confirmed",
        "interview_invited",
        "interview_confirmed",
        "offer_received",
        "rejected",
        "external_result_unknown",
    }
)
CANDIDATE_AUTOMATION_REQUIRED_TABLES = frozenset(
    {
        "candidate_automation_runtime",
        "candidate_automation_settings",
        "candidate_automation_work_items",
        "candidate_automation_events",
        "candidate_automation_cursors",
        "candidate_automation_subsystems",
        "candidate_automation_metric_snapshots",
        "candidate_conversations",
        "candidate_messages",
        "candidate_reply_queue",
        "candidate_follow_up_plans",
        "candidate_conversion_events",
        "candidate_outreach_experiment_assignments",
    }
)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _utc_text(value: datetime | None = None) -> str:
    return (value or _utc_now()).astimezone(timezone.utc).isoformat()


def _utc_datetime(value: object) -> datetime | None:
    normalized = str(value or "").strip()
    if not normalized:
        return None
    try:
        parsed = datetime.fromisoformat(normalized.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(timezone.utc)


def _platform_message_sent_at(time_text: object) -> str:
    """Accept only an explicit absolute timestamp reported by the platform."""

    parsed = _utc_datetime(time_text)
    return _utc_text(parsed) if parsed is not None else ""


def _canonical_json(value: object) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def _token_hash(value: str) -> str:
    return sha256(value.encode("utf-8")).hexdigest()


def _message_text(value: object, *, maximum: int = 2400) -> str:
    """Normalize chat text without flattening intentional paragraph breaks."""

    normalized = str(value or "").replace("\r\n", "\n").replace("\r", "\n")
    paragraphs = [" ".join(part.split()) for part in normalized.split("\n")]
    compact: list[str] = []
    for paragraph in paragraphs:
        if paragraph:
            compact.append(paragraph)
        elif compact and compact[-1] != "":
            compact.append("")
    return "\n".join(compact).strip()[:maximum]


@dataclass(frozen=True, slots=True)
class CandidateAutomationWorkItem:
    work_item_id: str
    opportunity_id: str
    campaign_id: str
    dedupe_key: str
    business_key: str
    status: str
    stage: str
    priority: int
    attempt_count: int
    max_attempts: int
    next_attempt_at: str
    lease_expires_at: str
    request_path: str
    result_path: str
    last_error: str
    outcome: str
    created_at: str
    updated_at: str
    completed_at: str

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


class CandidateAutomationStore:
    """Durable queue, idempotency ledger, inbox and runtime control plane."""

    def __init__(self, database_path: Path) -> None:
        self.database_path = database_path
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self._backup_before_migration()
        self._initialize()

    def _backup_before_migration(self) -> None:
        """Create a consistent SQLite backup before an additive schema upgrade."""

        if not self.database_path.is_file() or self.database_path.stat().st_size == 0:
            return
        source = sqlite3.connect(self.database_path, timeout=10)
        try:
            current_version = int(source.execute("PRAGMA user_version").fetchone()[0])
            if current_version > CANDIDATE_AUTOMATION_SCHEMA_VERSION:
                return
            if current_version == CANDIDATE_AUTOMATION_SCHEMA_VERSION:
                return
            quick_check = [
                str(row[0]) for row in source.execute("PRAGMA quick_check").fetchall()
            ]
            if quick_check != ["ok"]:
                raise RuntimeError(
                    "候选人自动化数据库完整性检查未通过，已停止迁移并保留原文件"
                )
            timestamp = _utc_now().strftime("%Y%m%dT%H%M%S%fZ")
            target = (
                self.database_path.parent
                / "backups"
                / (
                    f"{self.database_path.stem}_before_v"
                    f"{CANDIDATE_AUTOMATION_SCHEMA_VERSION}_{timestamp}.sqlite3"
                )
            )
            target.parent.mkdir(parents=True, exist_ok=True)
            backup = sqlite3.connect(target)
            try:
                source.backup(backup)
            finally:
                backup.close()
        finally:
            source.close()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database_path, timeout=10)
        connection.row_factory = sqlite3.Row
        return connection

    def _initialize(self) -> None:
        with self._connect() as connection:
            schema_version = int(
                connection.execute("PRAGMA user_version").fetchone()[0]
            )
            if schema_version > CANDIDATE_AUTOMATION_SCHEMA_VERSION:
                raise RuntimeError(
                    "candidate automation database schema is newer than this application"
                )
            connection.executescript(
                """
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS candidate_automation_runtime (
                    runtime_id TEXT PRIMARY KEY,
                    enabled INTEGER NOT NULL,
                    paused INTEGER NOT NULL,
                    owner_id TEXT NOT NULL DEFAULT '',
                    owner_lease_expires_at TEXT NOT NULL DEFAULT '',
                    last_heartbeat_at TEXT NOT NULL DEFAULT '',
                    last_tick_at TEXT NOT NULL DEFAULT '',
                    last_error TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS candidate_automation_settings (
                    settings_id TEXT PRIMARY KEY,
                    settings_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS candidate_automation_work_items (
                    work_item_id TEXT PRIMARY KEY,
                    opportunity_id TEXT NOT NULL,
                    campaign_id TEXT NOT NULL,
                    dedupe_key TEXT NOT NULL UNIQUE,
                    business_key TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL,
                    stage TEXT NOT NULL,
                    priority INTEGER NOT NULL,
                    attempt_count INTEGER NOT NULL DEFAULT 0,
                    max_attempts INTEGER NOT NULL DEFAULT 3,
                    next_attempt_at TEXT NOT NULL DEFAULT '',
                    claim_token_hash TEXT NOT NULL DEFAULT '',
                    claimed_at TEXT NOT NULL DEFAULT '',
                    lease_expires_at TEXT NOT NULL DEFAULT '',
                    external_started_at TEXT NOT NULL DEFAULT '',
                    request_path TEXT NOT NULL DEFAULT '',
                    result_path TEXT NOT NULL DEFAULT '',
                    last_error TEXT NOT NULL DEFAULT '',
                    outcome TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    completed_at TEXT NOT NULL DEFAULT ''
                );
                CREATE INDEX IF NOT EXISTS candidate_automation_work_queue_idx
                    ON candidate_automation_work_items(
                        status, next_attempt_at, priority DESC, created_at
                    );
                CREATE TABLE IF NOT EXISTS candidate_automation_events (
                    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    event_type TEXT NOT NULL,
                    work_item_id TEXT NOT NULL DEFAULT '',
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS candidate_automation_events_idx
                    ON candidate_automation_events(created_at, event_id);
                CREATE TABLE IF NOT EXISTS candidate_automation_cursors (
                    cursor_key TEXT PRIMARY KEY,
                    cursor_value INTEGER NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS candidate_automation_subsystems (
                    subsystem_name TEXT PRIMARY KEY,
                    status TEXT NOT NULL,
                    consecutive_failures INTEGER NOT NULL DEFAULT 0,
                    next_attempt_at TEXT NOT NULL DEFAULT '',
                    last_success_at TEXT NOT NULL DEFAULT '',
                    last_failure_at TEXT NOT NULL DEFAULT '',
                    last_error TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS candidate_automation_metric_snapshots (
                    snapshot_date TEXT PRIMARY KEY,
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS candidate_conversations (
                    conversation_id TEXT PRIMARY KEY,
                    platform_id TEXT NOT NULL,
                    account_scope TEXT NOT NULL DEFAULT '',
                    platform_conversation_id TEXT NOT NULL DEFAULT '',
                    identity_fingerprint TEXT NOT NULL DEFAULT '',
                    recruiter_name TEXT NOT NULL,
                    company_name TEXT NOT NULL,
                    job_title TEXT NOT NULL,
                    opportunity_id TEXT NOT NULL DEFAULT '',
                    unread_count INTEGER NOT NULL DEFAULT 0,
                    list_preview_text TEXT NOT NULL DEFAULT '',
                    list_preview_fingerprint TEXT NOT NULL DEFAULT '',
                    last_message_fingerprint TEXT NOT NULL DEFAULT '',
                    last_message_at TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'active',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS candidate_messages (
                    message_fingerprint TEXT PRIMARY KEY,
                    message_key TEXT NOT NULL DEFAULT '',
                    conversation_id TEXT NOT NULL,
                    external_message_id TEXT NOT NULL DEFAULT '',
                    conversation_identity_fingerprint TEXT NOT NULL DEFAULT '',
                    direction TEXT NOT NULL,
                    message_text TEXT NOT NULL,
                    observed_at TEXT NOT NULL,
                    platform_time_text TEXT NOT NULL DEFAULT '',
                    platform_sent_at TEXT NOT NULL DEFAULT '',
                    is_baseline INTEGER NOT NULL DEFAULT 0,
                    message_origin TEXT NOT NULL DEFAULT 'observed_snapshot',
                    action_type TEXT NOT NULL DEFAULT '',
                    platform_confirmation_ref TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    FOREIGN KEY(conversation_id)
                        REFERENCES candidate_conversations(conversation_id)
                );
                CREATE INDEX IF NOT EXISTS candidate_messages_conversation_idx
                    ON candidate_messages(conversation_id, observed_at);
                CREATE TABLE IF NOT EXISTS candidate_reply_queue (
                    reply_id TEXT PRIMARY KEY,
                    conversation_id TEXT NOT NULL,
                    trigger_message_fingerprint TEXT NOT NULL UNIQUE,
                    trigger_message_key TEXT NOT NULL DEFAULT '',
                    business_key TEXT NOT NULL DEFAULT '',
                    opportunity_id TEXT NOT NULL DEFAULT '',
                    reply_text TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL,
                    risk_level TEXT NOT NULL,
                    intent TEXT NOT NULL DEFAULT 'other',
                    priority INTEGER NOT NULL DEFAULT 400,
                    reason TEXT NOT NULL DEFAULT '',
                    claim_token_hash TEXT NOT NULL DEFAULT '',
                    claimed_at TEXT NOT NULL DEFAULT '',
                    lease_expires_at TEXT NOT NULL DEFAULT '',
                    external_started_at TEXT NOT NULL DEFAULT '',
                    request_path TEXT NOT NULL DEFAULT '',
                    result_path TEXT NOT NULL DEFAULT '',
                    communication_queue_intent_id TEXT NOT NULL DEFAULT '',
                    communication_draft_id TEXT NOT NULL DEFAULT '',
                    communication_version_id TEXT NOT NULL DEFAULT '',
                    approved_content_fingerprint TEXT NOT NULL DEFAULT '',
                    approved_body_sha256 TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    sent_at TEXT NOT NULL DEFAULT '',
                    FOREIGN KEY(conversation_id)
                        REFERENCES candidate_conversations(conversation_id)
                );
                CREATE TABLE IF NOT EXISTS candidate_follow_up_plans (
                    follow_up_id TEXT PRIMARY KEY,
                    idempotency_key TEXT NOT NULL UNIQUE,
                    conversation_id TEXT NOT NULL,
                    opportunity_id TEXT NOT NULL,
                    sequence_number INTEGER NOT NULL CHECK(sequence_number IN (1, 2)),
                    action_type TEXT NOT NULL CHECK(
                        action_type IN ('follow_up_1', 'follow_up_2')
                    ),
                    anchor_message_fingerprint TEXT NOT NULL,
                    conversation_state_fingerprint TEXT NOT NULL,
                    message_text TEXT NOT NULL,
                    message_fingerprint TEXT NOT NULL,
                    new_signal_summary TEXT NOT NULL,
                    new_signal_fingerprint TEXT NOT NULL,
                    evidence_refs_json TEXT NOT NULL,
                    not_before_at TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL CHECK(status IN ('local_draft', 'cancelled')),
                    external_write INTEGER NOT NULL DEFAULT 0 CHECK(external_write = 0),
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    UNIQUE(conversation_id, sequence_number),
                    FOREIGN KEY(conversation_id)
                        REFERENCES candidate_conversations(conversation_id)
                );
                CREATE INDEX IF NOT EXISTS candidate_follow_up_status_idx
                    ON candidate_follow_up_plans(status, created_at DESC);
                CREATE INDEX IF NOT EXISTS candidate_reply_queue_status_idx
                    ON candidate_reply_queue(status, created_at);
                CREATE TABLE IF NOT EXISTS candidate_conversion_events (
                    event_id TEXT PRIMARY KEY,
                    idempotency_key TEXT NOT NULL UNIQUE,
                    event_type TEXT NOT NULL,
                    opportunity_id TEXT NOT NULL DEFAULT '',
                    platform_id TEXT NOT NULL DEFAULT '',
                    account_scope TEXT NOT NULL DEFAULT '',
                    conversation_id TEXT NOT NULL DEFAULT '',
                    source_fingerprint TEXT NOT NULL DEFAULT '',
                    occurred_at TEXT NOT NULL,
                    attribution_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS candidate_conversion_event_time_idx
                    ON candidate_conversion_events(occurred_at, event_id);
                CREATE INDEX IF NOT EXISTS candidate_conversion_event_opportunity_idx
                    ON candidate_conversion_events(
                        opportunity_id, event_type, occurred_at
                    );
                CREATE TABLE IF NOT EXISTS candidate_outreach_experiment_assignments (
                    assignment_id TEXT PRIMARY KEY,
                    assignment_key TEXT NOT NULL UNIQUE,
                    experiment_id TEXT NOT NULL,
                    opportunity_id TEXT NOT NULL,
                    platform_id TEXT NOT NULL,
                    account_scope TEXT NOT NULL,
                    variant_id TEXT NOT NULL,
                    dimensions_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS candidate_outreach_experiment_idx
                    ON candidate_outreach_experiment_assignments(
                        experiment_id, variant_id, created_at
                    );
                CREATE TRIGGER IF NOT EXISTS trg_candidate_conversion_events_no_update
                BEFORE UPDATE ON candidate_conversion_events
                BEGIN SELECT RAISE(ABORT, 'conversion events are append-only'); END;
                CREATE TRIGGER IF NOT EXISTS trg_candidate_conversion_events_no_delete
                BEFORE DELETE ON candidate_conversion_events
                BEGIN SELECT RAISE(ABORT, 'conversion events are append-only'); END;
                CREATE TRIGGER IF NOT EXISTS trg_candidate_outreach_assignments_no_update
                BEFORE UPDATE ON candidate_outreach_experiment_assignments
                BEGIN SELECT RAISE(ABORT, 'outreach assignments are immutable'); END;
                CREATE TRIGGER IF NOT EXISTS trg_candidate_outreach_assignments_no_delete
                BEFORE DELETE ON candidate_outreach_experiment_assignments
                BEGIN SELECT RAISE(ABORT, 'outreach assignments are immutable'); END;
                """
            )
            reply_columns = {
                str(row["name"])
                for row in connection.execute(
                    "PRAGMA table_info(candidate_reply_queue)"
                ).fetchall()
            }
            reply_column_definitions = {
                "trigger_message_key": "TEXT NOT NULL DEFAULT ''",
                "business_key": "TEXT NOT NULL DEFAULT ''",
                "intent": "TEXT NOT NULL DEFAULT 'other'",
                "priority": "INTEGER NOT NULL DEFAULT 400",
                "claim_token_hash": "TEXT NOT NULL DEFAULT ''",
                "claimed_at": "TEXT NOT NULL DEFAULT ''",
                "lease_expires_at": "TEXT NOT NULL DEFAULT ''",
                "external_started_at": "TEXT NOT NULL DEFAULT ''",
                "request_path": "TEXT NOT NULL DEFAULT ''",
                "result_path": "TEXT NOT NULL DEFAULT ''",
                "communication_queue_intent_id": "TEXT NOT NULL DEFAULT ''",
                "communication_draft_id": "TEXT NOT NULL DEFAULT ''",
                "communication_version_id": "TEXT NOT NULL DEFAULT ''",
                "approved_content_fingerprint": "TEXT NOT NULL DEFAULT ''",
                "approved_body_sha256": "TEXT NOT NULL DEFAULT ''",
            }
            for name, definition in reply_column_definitions.items():
                if name not in reply_columns:
                    connection.execute(
                        f"ALTER TABLE candidate_reply_queue "
                        f"ADD COLUMN {name} {definition}"
                    )
            conversation_columns = {
                str(row["name"])
                for row in connection.execute(
                    "PRAGMA table_info(candidate_conversations)"
                ).fetchall()
            }
            conversation_column_definitions = {
                "account_scope": "TEXT NOT NULL DEFAULT ''",
                "platform_conversation_id": "TEXT NOT NULL DEFAULT ''",
                "identity_fingerprint": "TEXT NOT NULL DEFAULT ''",
                "list_preview_text": "TEXT NOT NULL DEFAULT ''",
                "list_preview_fingerprint": "TEXT NOT NULL DEFAULT ''",
            }
            for name, definition in conversation_column_definitions.items():
                if name not in conversation_columns:
                    connection.execute(
                        f"ALTER TABLE candidate_conversations "
                        f"ADD COLUMN {name} {definition}"
                    )
            work_columns = {
                str(row["name"])
                for row in connection.execute(
                    "PRAGMA table_info(candidate_automation_work_items)"
                ).fetchall()
            }
            if "business_key" not in work_columns:
                connection.execute(
                    "ALTER TABLE candidate_automation_work_items "
                    "ADD COLUMN business_key TEXT NOT NULL DEFAULT ''"
                )
            connection.execute(
                """
                CREATE UNIQUE INDEX IF NOT EXISTS
                    candidate_automation_work_business_key_idx
                ON candidate_automation_work_items(business_key)
                WHERE business_key <> ''
                """
            )
            connection.execute(
                """
                CREATE UNIQUE INDEX IF NOT EXISTS
                    candidate_reply_communication_intent_idx
                ON candidate_reply_queue(communication_queue_intent_id)
                WHERE communication_queue_intent_id <> ''
                """
            )
            connection.execute(
                """
                CREATE UNIQUE INDEX IF NOT EXISTS
                    candidate_reply_business_key_idx
                ON candidate_reply_queue(business_key)
                WHERE business_key <> ''
                """
            )
            message_columns = {
                str(row["name"])
                for row in connection.execute(
                    "PRAGMA table_info(candidate_messages)"
                ).fetchall()
            }
            message_column_definitions = {
                "message_key": "TEXT NOT NULL DEFAULT ''",
                "external_message_id": "TEXT NOT NULL DEFAULT ''",
                "conversation_identity_fingerprint": "TEXT NOT NULL DEFAULT ''",
                "platform_time_text": "TEXT NOT NULL DEFAULT ''",
                "platform_sent_at": "TEXT NOT NULL DEFAULT ''",
                # Rows created before platform-time provenance existed are
                # historical observations. Preserve the fact that HR replied,
                # but do not reinterpret their import time as a recent reply.
                "is_baseline": "INTEGER NOT NULL DEFAULT 1",
                "message_origin": "TEXT NOT NULL DEFAULT 'observed_snapshot'",
                "action_type": "TEXT NOT NULL DEFAULT ''",
                "platform_confirmation_ref": "TEXT NOT NULL DEFAULT ''",
            }
            for name, definition in message_column_definitions.items():
                if name not in message_columns:
                    connection.execute(
                        f"ALTER TABLE candidate_messages "
                        f"ADD COLUMN {name} {definition}"
                    )
            conversation_rows = connection.execute(
                "SELECT * FROM candidate_conversations"
            ).fetchall()
            for row in conversation_rows:
                platform_id = normalize_platform_id(row["platform_id"])
                account_scope = normalize_account_scope(
                    row["account_scope"],
                    platform_id=platform_id,
                )
                platform_conversation_id = (
                    str(row["platform_conversation_id"]).strip()
                    or str(row["conversation_id"])
                )
                identity_fingerprint = conversation_identity_fingerprint(
                    platform_id=platform_id,
                    account_scope=account_scope,
                    platform_conversation_id=platform_conversation_id,
                    company_name=row["company_name"],
                    job_title=row["job_title"],
                )
                connection.execute(
                    """
                    UPDATE candidate_conversations
                    SET platform_id = ?, account_scope = ?,
                        platform_conversation_id = ?, identity_fingerprint = ?
                    WHERE conversation_id = ?
                    """,
                    (
                        platform_id,
                        account_scope,
                        platform_conversation_id,
                        identity_fingerprint,
                        row["conversation_id"],
                    ),
                )
            message_rows = connection.execute(
                """
                SELECT m.message_fingerprint, m.conversation_id,
                       c.platform_id, c.account_scope, c.identity_fingerprint
                FROM candidate_messages m
                JOIN candidate_conversations c
                  ON c.conversation_id = m.conversation_id
                """
            ).fetchall()
            for row in message_rows:
                message_key = conversation_message_key(
                    platform_id=str(row["platform_id"]),
                    account_scope=str(row["account_scope"]),
                    conversation_id=str(row["conversation_id"]),
                    message_fingerprint=str(row["message_fingerprint"]),
                )
                connection.execute(
                    """
                    UPDATE candidate_messages
                    SET message_key = ?, conversation_identity_fingerprint = ?
                    WHERE message_fingerprint = ?
                    """,
                    (
                        message_key,
                        row["identity_fingerprint"],
                        row["message_fingerprint"],
                    ),
                )
            reply_rows = connection.execute(
                """
                SELECT q.reply_id, q.trigger_message_fingerprint,
                       q.conversation_id, c.platform_id, c.account_scope,
                       m.message_text
                FROM candidate_reply_queue q
                JOIN candidate_conversations c
                  ON c.conversation_id = q.conversation_id
                JOIN candidate_messages m
                  ON m.message_fingerprint = q.trigger_message_fingerprint
                """
            ).fetchall()
            for row in reply_rows:
                trigger_key = conversation_message_key(
                    platform_id=str(row["platform_id"]),
                    account_scope=str(row["account_scope"]),
                    conversation_id=str(row["conversation_id"]),
                    message_fingerprint=str(row["trigger_message_fingerprint"]),
                )
                intent = classify_inbound_reply_intent(row["message_text"])
                connection.execute(
                    """
                    UPDATE candidate_reply_queue
                    SET trigger_message_key = ?, intent = ?, priority = ?
                    WHERE reply_id = ?
                    """,
                    (
                        trigger_key,
                        intent,
                        inbound_reply_priority(intent),
                        row["reply_id"],
                    ),
                )
            connection.executescript(
                """
                CREATE UNIQUE INDEX IF NOT EXISTS
                    candidate_conversation_platform_scope_idx
                ON candidate_conversations(
                    platform_id, account_scope, platform_conversation_id
                ) WHERE platform_conversation_id <> '';
                CREATE UNIQUE INDEX IF NOT EXISTS candidate_message_key_idx
                ON candidate_messages(message_key) WHERE message_key <> '';
                CREATE UNIQUE INDEX IF NOT EXISTS candidate_reply_trigger_key_idx
                ON candidate_reply_queue(trigger_message_key)
                WHERE trigger_message_key <> '';
                CREATE INDEX IF NOT EXISTS candidate_reply_priority_idx
                ON candidate_reply_queue(status, priority DESC, created_at);
                """
            )
            # This synthetic namespace is only produced after a visible BOSS
            # confirmation. Recover old mirrors without treating ordinary
            # browser snapshots as business-confirmed sends.
            connection.execute(
                """
                UPDATE candidate_messages
                SET message_origin = 'platform_confirmed',
                    action_type = 'first_outreach',
                    platform_confirmation_ref = CASE
                        WHEN platform_confirmation_ref = ''
                        THEN 'legacy_reconciled:' || message_fingerprint
                        ELSE platform_confirmation_ref
                    END
                WHERE direction = 'candidate'
                  AND conversation_id LIKE 'initial_outreach:%'
                  AND message_origin = 'observed_snapshot'
                  AND action_type = ''
                """
            )
            now = _utc_text()
            connection.execute(
                """
                INSERT OR IGNORE INTO candidate_automation_runtime(
                    runtime_id, enabled, paused, created_at, updated_at
                ) VALUES (?, 0, 1, ?, ?)
                """,
                (RUNTIME_ID, now, now),
            )
            connection.execute(
                """
                INSERT OR IGNORE INTO candidate_automation_settings(
                    settings_id, settings_json, updated_at
                ) VALUES (?, ?, ?)
                """,
                (
                    RUNTIME_ID,
                    _canonical_json(
                        {
                            "minimumTotalScore": 65,
                            "minimumFitScore": 60,
                            "maximumBlockingGaps": 0,
                            "pollSeconds": 60,
                            "projectBrowserInboxMinimumIntervalSeconds": 900,
                            "discoveryMinimumIntervalSeconds": 1800,
                            "discoveryCycleCooldownSeconds": 43200,
                            "scheduleJitterSeconds": 300,
                            "platformSecurityCooldownSeconds": 3600,
                            "discoveryEnabled": True,
                            "inboxSyncEnabled": True,
                            "projectBrowserInboxPollingEnabled": False,
                            "hrReplyExecutionEnabled": False,
                            "groundedProfessionalRepliesEnabled": False,
                            "executionEnabled": False,
                            "executionMode": "semi_automatic",
                            "masterExternalAutomationEnabled": False,
                            "automationPlatformScopes": ["boss_jobs_candidate"],
                            "automationActionScopes": ["application", "hr_message"],
                            "resumePath": "",
                            "maximumEnqueuePerTick": 1,
                            "bossBrowserVisible": True,
                            "bossActiveBrowserAutomationEnabled": False,
                            "zhilianActiveBrowserAutomationEnabled": False,
                            "zhilianAutoApplyConfigured": False,
                            "zhilianApplicationIntervalSeconds": 30,
                            "zhilianApplicationIntervalJitterSeconds": 0,
                            "zhilianMaximumApplications": 30,
                        }
                    ),
                    now,
                ),
            )
            self._recover_expired_owner(connection, now)
            self._recover_expired_claims(connection, now)
            self._recover_expired_reply_claims(connection, now)
            connection.execute(
                f"PRAGMA user_version = {CANDIDATE_AUTOMATION_SCHEMA_VERSION}"
            )

    @staticmethod
    def _recover_expired_owner(
        connection: sqlite3.Connection,
        now: str,
    ) -> None:
        """Recover a stale runtime lease only inside an explicit write flow."""

        connection.execute(
            """
            UPDATE candidate_automation_runtime
            SET owner_id = '', owner_lease_expires_at = '', updated_at = ?
            WHERE runtime_id = ? AND owner_id <> ''
                AND owner_lease_expires_at <= ?
            """,
            (now, RUNTIME_ID, now),
        )

    @staticmethod
    def work_dedupe_key(
        *,
        platform: str = "",
        account_scope: str = "",
        stable_target: str = "",
        action_kind: str = "application",
        target_fingerprint: str = "",
        opportunity_id: str = "",
        campaign_id: str = "",
        source_fingerprint: str = "",
        profile_fingerprint: str = "",
    ) -> str:
        # Legacy callers may still supply campaign/profile/source/content
        # fingerprints. They are intentionally excluded: changing campaign,
        # resume, profile or JD must never authorize a second application to
        # the same stable platform target and account.
        del campaign_id, profile_fingerprint
        del source_fingerprint, target_fingerprint
        action = action_kind.strip()
        if action not in {"application", "hr_message"}:
            raise ValueError("外部动作业务幂等类型无效")
        target = stable_target.strip() or opportunity_id.strip()
        if not target:
            raise ValueError("外部动作业务幂等键缺少稳定目标")
        material = _canonical_json(
            {
                "version": "candidate_external_action_v2",
                "platform": platform.strip() or "candidate_platform",
                "accountScope": (
                    account_scope.strip() or DEFAULT_CANDIDATE_ACCOUNT_SCOPE
                ),
                "stableTarget": target,
                "actionKind": action,
            }
        )
        return sha256(material.encode("utf-8")).hexdigest()

    @staticmethod
    def reply_business_key(
        *,
        platform: str,
        account_scope: str,
        conversation_id: str,
        trigger_message_fingerprint: str,
    ) -> str:
        material = _canonical_json(
            {
                "version": "candidate_external_action_v2",
                "platform": platform.strip(),
                "accountScope": (
                    account_scope.strip() or DEFAULT_CANDIDATE_ACCOUNT_SCOPE
                ),
                "stableTarget": conversation_id.strip(),
                "actionKind": "hr_message",
                "targetFingerprint": trigger_message_fingerprint.strip(),
            }
        )
        return sha256(material.encode("utf-8")).hexdigest()

    def _record_event(
        self,
        connection: sqlite3.Connection,
        event_type: str,
        *,
        work_item_id: str = "",
        payload: dict[str, object] | None = None,
    ) -> None:
        connection.execute(
            """
            INSERT INTO candidate_automation_events(
                event_type, work_item_id, payload_json, created_at
            ) VALUES (?, ?, ?, ?)
            """,
            (
                event_type.strip(),
                work_item_id.strip(),
                _canonical_json(payload or {}),
                _utc_text(),
            ),
        )

    def record_control_event(
        self,
        event_type: str,
        *,
        payload: dict[str, object] | None = None,
    ) -> None:
        """Append one local control-plane audit event.

        Control events never imply that a platform request or external write
        occurred. They only preserve who changed a durable local switch and
        why.
        """

        normalized = event_type.strip()
        if not normalized or len(normalized) > 160:
            raise ValueError("control event type is invalid")
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            self._record_event(
                connection,
                normalized,
                payload=payload,
            )

    def runtime_status(self) -> dict[str, object]:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM candidate_automation_runtime WHERE runtime_id = ?",
                (RUNTIME_ID,),
            ).fetchone()
            counts = {
                item["status"]: int(item["count"])
                for item in connection.execute(
                    """
                    SELECT status, COUNT(*) AS count
                    FROM candidate_automation_work_items
                    GROUP BY status
                    """
                ).fetchall()
            }
            reply_counts = {
                item["status"]: int(item["count"])
                for item in connection.execute(
                    """
                    SELECT status, COUNT(*) AS count
                    FROM candidate_reply_queue
                    GROUP BY status
                    """
                ).fetchall()
            }
        return {
            "enabled": bool(row["enabled"]),
            "paused": bool(row["paused"]),
            "ownerId": row["owner_id"],
            "ownerLeaseExpiresAt": row["owner_lease_expires_at"],
            "lastHeartbeatAt": row["last_heartbeat_at"],
            "lastTickAt": row["last_tick_at"],
            "lastError": row["last_error"],
            "workCounts": counts,
            "replyCounts": reply_counts,
            "subsystemHealth": self.list_subsystem_health(),
        }

    def list_subsystem_health(self) -> dict[str, dict[str, object]]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT * FROM candidate_automation_subsystems
                ORDER BY subsystem_name
                """
            ).fetchall()
        return {
            str(row["subsystem_name"]): {
                "status": row["status"],
                "consecutiveFailures": int(row["consecutive_failures"]),
                "nextAttemptAt": row["next_attempt_at"],
                "lastSuccessAt": row["last_success_at"],
                "lastFailureAt": row["last_failure_at"],
                "lastError": row["last_error"],
            }
            for row in rows
        }

    def subsystem_ready(self, subsystem_name: str) -> bool:
        name = subsystem_name.strip()
        if not name:
            raise ValueError("自动化子系统名称不能为空")
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT status, next_attempt_at
                FROM candidate_automation_subsystems
                WHERE subsystem_name = ?
                """,
                (name,),
            ).fetchone()
        if row is None:
            return True
        # A platform security or identity challenge is not a transient network
        # error.  Never turn it back into an automatic request just because a
        # timer elapsed; only reset_subsystem_health(), after the owner has
        # resolved the issue, may reopen this gate.
        if str(row["status"]) == "manual_action_required":
            return False
        return (
            not str(row["next_attempt_at"])
            or str(row["next_attempt_at"]) <= _utc_text()
        )

    def subsystem_schedule(
        self,
        subsystem_name: str,
        *,
        minimum_interval_seconds: int,
        jitter_seconds: int = 0,
    ) -> dict[str, object]:
        """Return a persistent due decision for platform-facing read workflows."""

        name = subsystem_name.strip()
        if not name:
            raise ValueError("自动化子系统名称不能为空")
        interval = max(0, min(int(minimum_interval_seconds), 24 * 60 * 60))
        jitter_limit = max(0, min(int(jitter_seconds), 6 * 60 * 60))
        now = _utc_now()
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT status, next_attempt_at, last_success_at
                FROM candidate_automation_subsystems
                WHERE subsystem_name = ?
                """,
                (name,),
            ).fetchone()
        if row is None:
            return {
                "due": True,
                "reason": "never_run",
                "nextAttemptAt": _utc_text(now),
            }
        if str(row["status"]) == "manual_action_required":
            return {
                "due": False,
                "reason": "manual_action_required",
                "nextAttemptAt": str(row["next_attempt_at"]),
            }
        next_attempt_text = str(row["next_attempt_at"]).strip()
        if next_attempt_text:
            try:
                retry_at = datetime.fromisoformat(
                    next_attempt_text.replace("Z", "+00:00")
                )
                if retry_at.tzinfo is None:
                    retry_at = retry_at.replace(tzinfo=timezone.utc)
                retry_at = retry_at.astimezone(timezone.utc)
            except ValueError:
                retry_at = now
            if retry_at > now:
                scheduled_after_success = str(row["status"]) == "healthy"
                return {
                    "due": False,
                    "reason": (
                        "scheduled" if scheduled_after_success else "cooldown"
                    ),
                    "nextAttemptAt": retry_at.isoformat(),
                }
        last_success_text = str(row["last_success_at"]).strip()
        if not last_success_text:
            return {
                "due": True,
                "reason": "never_succeeded",
                "nextAttemptAt": _utc_text(now),
            }
        try:
            last_success = datetime.fromisoformat(
                last_success_text.replace("Z", "+00:00")
            )
            if last_success.tzinfo is None:
                last_success = last_success.replace(tzinfo=timezone.utc)
            last_success = last_success.astimezone(timezone.utc)
        except ValueError:
            return {
                "due": True,
                "reason": "invalid_last_success",
                "nextAttemptAt": _utc_text(now),
            }
        jitter = (
            int(
                sha256(
                    f"{name}|{last_success_text}".encode("utf-8")
                ).hexdigest()[:8],
                16,
            )
            % (jitter_limit + 1)
            if jitter_limit
            else 0
        )
        due_at = last_success + timedelta(seconds=interval + jitter)
        return {
            "due": now >= due_at,
            "reason": "due" if now >= due_at else "scheduled",
            "nextAttemptAt": due_at.isoformat(),
        }

    def record_subsystem_success(
        self,
        subsystem_name: str,
        *,
        next_attempt_after_seconds: int = 0,
    ) -> dict[str, object]:
        name = subsystem_name.strip()
        if not name:
            raise ValueError("自动化子系统名称不能为空")
        now_value = _utc_now()
        now = _utc_text(now_value)
        delay = max(
            0,
            min(int(next_attempt_after_seconds), 7 * 24 * 60 * 60),
        )
        next_attempt = (
            _utc_text(now_value + timedelta(seconds=delay))
            if delay
            else ""
        )
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO candidate_automation_subsystems(
                    subsystem_name, status, consecutive_failures,
                    next_attempt_at, last_success_at, updated_at
                ) VALUES (?, 'healthy', 0, ?, ?, ?)
                ON CONFLICT(subsystem_name) DO UPDATE SET
                    status = 'healthy',
                    consecutive_failures = 0,
                    next_attempt_at = excluded.next_attempt_at,
                    last_success_at = excluded.last_success_at,
                    last_error = '',
                    updated_at = excluded.updated_at
                """,
                (name, next_attempt, now, now),
            )
        return self.list_subsystem_health()[name]

    def record_subsystem_failure(
        self,
        subsystem_name: str,
        error: str,
        *,
        manual_action_required: bool = False,
        retry_after_seconds: int | None = None,
    ) -> dict[str, object]:
        name = subsystem_name.strip()
        if not name:
            raise ValueError("自动化子系统名称不能为空")
        now_value = _utc_now()
        now = _utc_text(now_value)
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                """
                SELECT consecutive_failures
                FROM candidate_automation_subsystems
                WHERE subsystem_name = ?
                """,
                (name,),
            ).fetchone()
            failures = int(row["consecutive_failures"]) + 1 if row else 1
            if retry_after_seconds is None:
                delay = (
                    15 * 60
                    if manual_action_required
                    else min(60 * 60, 60 * (2 ** min(failures - 1, 6)))
                )
            else:
                delay = max(30, min(int(retry_after_seconds), 24 * 60 * 60))
            next_attempt = _utc_text(
                now_value + timedelta(seconds=delay)
            )
            status = (
                "manual_action_required"
                if manual_action_required
                else "cooldown"
            )
            connection.execute(
                """
                INSERT INTO candidate_automation_subsystems(
                    subsystem_name, status, consecutive_failures,
                    next_attempt_at, last_failure_at, last_error, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(subsystem_name) DO UPDATE SET
                    status = excluded.status,
                    consecutive_failures = excluded.consecutive_failures,
                    next_attempt_at = excluded.next_attempt_at,
                    last_failure_at = excluded.last_failure_at,
                    last_error = excluded.last_error,
                    updated_at = excluded.updated_at
                """,
                (
                    name,
                    status,
                    failures,
                    next_attempt,
                    now,
                    " ".join(error.split())[:1000],
                    now,
                ),
            )
        return self.list_subsystem_health()[name]

    def reset_subsystem_health(
        self,
        subsystem_name: str | None = None,
    ) -> dict[str, dict[str, object]]:
        """Clear a cooldown after the operator has resolved its root cause."""
        name = (subsystem_name or "").strip()
        now = _utc_text()
        with self._connect() as connection:
            if name:
                connection.execute(
                    """
                    UPDATE candidate_automation_subsystems
                    SET status = 'ready', consecutive_failures = 0,
                        next_attempt_at = '', last_error = '', updated_at = ?
                    WHERE subsystem_name = ?
                    """,
                    (now, name),
                )
            else:
                connection.execute(
                    """
                    UPDATE candidate_automation_subsystems
                    SET status = 'ready', consecutive_failures = 0,
                        next_attempt_at = '', last_error = '', updated_at = ?
                    """,
                    (now,),
                )
        return self.list_subsystem_health()

    def maintenance(
        self,
        *,
        retention_days: int = 180,
        apply: bool = False,
    ) -> dict[str, object]:
        days = max(30, min(int(retention_days), 3650))
        cutoff = _utc_text(_utc_now() - timedelta(days=days))
        count_queries = {
            "workItems": (
                """
                SELECT COUNT(*) FROM candidate_automation_work_items
                WHERE updated_at < ? AND status IN (
                    'completed', 'skipped', 'failed', 'cancelled'
                ) AND external_started_at = ''
                """
            ),
            "replyItems": (
                """
                SELECT COUNT(*) FROM candidate_reply_queue
                WHERE updated_at < ? AND status IN ('sent', 'superseded')
                  AND external_started_at = ''
                """
            ),
            "events": (
                """
                SELECT COUNT(*) FROM candidate_automation_events
                WHERE created_at < ?
                """
            ),
            "messages": (
                """
                SELECT COUNT(*) FROM candidate_messages m
                WHERE m.created_at < ?
                  AND NOT EXISTS (
                    SELECT 1 FROM candidate_reply_queue q
                    WHERE q.trigger_message_fingerprint = m.message_fingerprint
                      AND NOT (
                        q.updated_at < ?
                        AND q.status IN ('sent', 'superseded')
                        AND q.external_started_at = ''
                      )
                  )
                """
            ),
        }
        with self._connect() as connection:
            preview = {
                name: int(
                    connection.execute(
                        query,
                        (
                            (cutoff, cutoff)
                            if name == "messages"
                            else (cutoff,)
                        ),
                    ).fetchone()[0]
                )
                for name, query in count_queries.items()
            }
            deleted = {name: 0 for name in preview}
            if apply:
                connection.execute("BEGIN IMMEDIATE")
                deleted["events"] = connection.execute(
                    """
                    DELETE FROM candidate_automation_events
                    WHERE created_at < ?
                    """,
                    (cutoff,),
                ).rowcount
                deleted["workItems"] = connection.execute(
                    """
                    DELETE FROM candidate_automation_work_items
                    WHERE updated_at < ? AND status IN (
                        'completed', 'skipped', 'failed', 'cancelled'
                    ) AND external_started_at = ''
                    """,
                    (cutoff,),
                ).rowcount
                deleted["replyItems"] = connection.execute(
                    """
                    DELETE FROM candidate_reply_queue
                    WHERE updated_at < ? AND status IN ('sent', 'superseded')
                      AND external_started_at = ''
                    """,
                    (cutoff,),
                ).rowcount
                deleted["messages"] = connection.execute(
                    """
                    DELETE FROM candidate_messages
                    WHERE created_at < ?
                      AND NOT EXISTS (
                        SELECT 1 FROM candidate_reply_queue q
                        WHERE q.trigger_message_fingerprint =
                            candidate_messages.message_fingerprint
                      )
                    """,
                    (cutoff,),
                ).rowcount
                connection.execute(
                    """
                    DELETE FROM candidate_conversations
                    WHERE updated_at < ?
                      AND NOT EXISTS (
                        SELECT 1 FROM candidate_messages m
                        WHERE m.conversation_id =
                            candidate_conversations.conversation_id
                      )
                      AND NOT EXISTS (
                        SELECT 1 FROM candidate_reply_queue q
                        WHERE q.conversation_id =
                            candidate_conversations.conversation_id
                      )
                    """,
                    (cutoff,),
                )
        return {
            "mode": "applied" if apply else "preview",
            "retentionDays": days,
            "cutoff": cutoff,
            "eligible": preview,
            "deleted": deleted,
            "manualReviewPreserved": True,
            "needsUserPreserved": True,
            "blockedPreserved": True,
            "externalOutcomeLedgerPreserved": True,
        }

    def save_metrics_snapshot(
        self,
        snapshot_date: str,
        payload: dict[str, object],
    ) -> None:
        date_value = snapshot_date.strip()
        if len(date_value) != 10:
            raise ValueError("自动化指标快照日期无效")
        encoded = _canonical_json(payload)
        if len(encoded.encode("utf-8")) > 500_000:
            raise ValueError("自动化指标快照过大")
        now = _utc_text()
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO candidate_automation_metric_snapshots(
                    snapshot_date, payload_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?)
                ON CONFLICT(snapshot_date) DO UPDATE SET
                    payload_json = excluded.payload_json,
                    updated_at = excluded.updated_at
                """,
                (date_value, encoded, now, now),
            )

    def record_conversion_event(
        self,
        *,
        event_type: str,
        opportunity_id: str = "",
        platform_id: str = "",
        account_scope: str = "",
        conversation_id: str = "",
        source_fingerprint: str = "",
        occurred_at: str = "",
        attribution: dict[str, object] | None = None,
        idempotency_key: str = "",
    ) -> dict[str, object]:
        normalized_type = event_type.strip()
        if normalized_type not in CONVERSION_EVENT_TYPES:
            raise ValueError("求职转化事件类型无效")
        timestamp = occurred_at.strip() or _utc_text()
        if _utc_datetime(timestamp) is None:
            raise ValueError("求职转化事件时间必须包含时区")
        normalized_attribution = attribution or {}
        if not isinstance(normalized_attribution, dict):
            raise ValueError("求职转化归因必须是对象")
        encoded = _canonical_json(normalized_attribution)
        if len(encoded.encode("utf-8")) > 100_000:
            raise ValueError("求职转化归因过大")
        binding = {
            "eventType": normalized_type,
            "opportunityId": opportunity_id.strip(),
            "platformId": platform_id.strip(),
            "accountScope": account_scope.strip(),
            "conversationId": conversation_id.strip(),
            "sourceFingerprint": source_fingerprint.strip(),
            "occurredAt": timestamp,
        }
        normalized_key = idempotency_key.strip() or sha256(
            _canonical_json(binding).encode("utf-8")
        ).hexdigest()
        if len(normalized_key) != 64 or any(
            character not in "0123456789abcdef" for character in normalized_key
        ):
            raise ValueError("求职转化事件幂等键必须是SHA-256")
        event_id = "candidate_conversion_event_" + uuid4().hex
        created_at = _utc_text()
        with self._connect() as connection:
            connection.execute(
                """
                INSERT OR IGNORE INTO candidate_conversion_events(
                    event_id, idempotency_key, event_type, opportunity_id,
                    platform_id, account_scope, conversation_id,
                    source_fingerprint, occurred_at, attribution_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    event_id,
                    normalized_key,
                    normalized_type,
                    opportunity_id.strip(),
                    platform_id.strip(),
                    account_scope.strip(),
                    conversation_id.strip(),
                    source_fingerprint.strip(),
                    timestamp,
                    encoded,
                    created_at,
                ),
            )
            row = connection.execute(
                """
                SELECT * FROM candidate_conversion_events
                WHERE idempotency_key = ?
                """,
                (normalized_key,),
            ).fetchone()
        if row is None:
            raise RuntimeError("求职转化事件未能持久化")
        existing_binding = {
            "eventType": str(row["event_type"]),
            "opportunityId": str(row["opportunity_id"]),
            "platformId": str(row["platform_id"]),
            "accountScope": str(row["account_scope"]),
            "conversationId": str(row["conversation_id"]),
            "sourceFingerprint": str(row["source_fingerprint"]),
            "occurredAt": str(row["occurred_at"]),
        }
        if existing_binding != binding or str(row["attribution_json"]) != encoded:
            raise ValueError("求职转化事件幂等键已经绑定到不同事实")
        return self._conversion_event_from_row(row)

    @staticmethod
    def _conversion_event_from_row(row: sqlite3.Row) -> dict[str, object]:
        attribution = json.loads(str(row["attribution_json"]))
        return {
            "eventId": str(row["event_id"]),
            "idempotencyKey": str(row["idempotency_key"]),
            "eventType": str(row["event_type"]),
            "opportunityId": str(row["opportunity_id"]),
            "platformId": str(row["platform_id"]),
            "accountScope": str(row["account_scope"]),
            "conversationId": str(row["conversation_id"]),
            "sourceFingerprint": str(row["source_fingerprint"]),
            "occurredAt": str(row["occurred_at"]),
            "attribution": attribution if isinstance(attribution, dict) else {},
            "createdAt": str(row["created_at"]),
        }

    def list_conversion_events(
        self,
        *,
        limit: int = 5000,
        opportunity_id: str = "",
    ) -> list[dict[str, object]]:
        bounded_limit = max(1, min(int(limit), 50_000))
        with self._connect() as connection:
            if opportunity_id.strip():
                rows = connection.execute(
                    """
                    SELECT * FROM candidate_conversion_events
                    WHERE opportunity_id = ?
                    ORDER BY occurred_at, event_id LIMIT ?
                    """,
                    (opportunity_id.strip(), bounded_limit),
                ).fetchall()
            else:
                rows = connection.execute(
                    """
                    SELECT * FROM candidate_conversion_events
                    ORDER BY occurred_at, event_id LIMIT ?
                    """,
                    (bounded_limit,),
                ).fetchall()
        return [self._conversion_event_from_row(row) for row in rows]

    def get_or_create_outreach_assignment(
        self,
        *,
        experiment_id: str,
        opportunity_id: str,
        platform_id: str,
        account_scope: str,
        variants: tuple[str, ...],
        dimensions: dict[str, object] | None = None,
    ) -> dict[str, object]:
        normalized_variants = tuple(
            dict.fromkeys(value.strip() for value in variants if value.strip())
        )
        if not normalized_variants:
            raise ValueError("首聊实验至少需要一个版本")
        if not all(
            value in {"short", "balanced", "technical"}
            for value in normalized_variants
        ):
            raise ValueError("首聊实验版本无效")
        binding = {
            "experimentId": experiment_id.strip(),
            "opportunityId": opportunity_id.strip(),
            "platformId": platform_id.strip(),
            "accountScope": account_scope.strip(),
        }
        if not all(binding.values()):
            raise ValueError("首聊实验缺少岗位、平台或账号绑定")
        assignment_key = sha256(
            _canonical_json(binding).encode("utf-8")
        ).hexdigest()
        variant_index = int(assignment_key[:16], 16) % len(normalized_variants)
        variant_id = normalized_variants[variant_index]
        encoded_dimensions = _canonical_json(dimensions or {})
        assignment_id = "candidate_outreach_assignment_" + uuid4().hex
        created_at = _utc_text()
        with self._connect() as connection:
            connection.execute(
                """
                INSERT OR IGNORE INTO candidate_outreach_experiment_assignments(
                    assignment_id, assignment_key, experiment_id,
                    opportunity_id, platform_id, account_scope, variant_id,
                    dimensions_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    assignment_id,
                    assignment_key,
                    binding["experimentId"],
                    binding["opportunityId"],
                    binding["platformId"],
                    binding["accountScope"],
                    variant_id,
                    encoded_dimensions,
                    created_at,
                ),
            )
            row = connection.execute(
                """
                SELECT * FROM candidate_outreach_experiment_assignments
                WHERE assignment_key = ?
                """,
                (assignment_key,),
            ).fetchone()
        if row is None:
            raise RuntimeError("首聊实验分配未能持久化")
        if (
            str(row["experiment_id"]) != binding["experimentId"]
            or str(row["opportunity_id"]) != binding["opportunityId"]
            or str(row["platform_id"]) != binding["platformId"]
            or str(row["account_scope"]) != binding["accountScope"]
            or str(row["dimensions_json"]) != encoded_dimensions
        ):
            raise ValueError("首聊实验分配已经绑定到不同上下文")
        dimensions_payload = json.loads(str(row["dimensions_json"]))
        return {
            "assignmentId": str(row["assignment_id"]),
            "assignmentKey": str(row["assignment_key"]),
            "experimentId": str(row["experiment_id"]),
            "opportunityId": str(row["opportunity_id"]),
            "platformId": str(row["platform_id"]),
            "accountScope": str(row["account_scope"]),
            "variantId": str(row["variant_id"]),
            "dimensions": (
                dimensions_payload if isinstance(dimensions_payload, dict) else {}
            ),
            "createdAt": str(row["created_at"]),
        }

    def list_outreach_assignments(
        self,
        *,
        limit: int = 5000,
    ) -> list[dict[str, object]]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT * FROM candidate_outreach_experiment_assignments
                ORDER BY created_at, assignment_id LIMIT ?
                """,
                (max(1, min(int(limit), 50_000)),),
            ).fetchall()
        results: list[dict[str, object]] = []
        for row in rows:
            dimensions = json.loads(str(row["dimensions_json"]))
            results.append(
                {
                    "assignmentId": str(row["assignment_id"]),
                    "assignmentKey": str(row["assignment_key"]),
                    "experimentId": str(row["experiment_id"]),
                    "opportunityId": str(row["opportunity_id"]),
                    "platformId": str(row["platform_id"]),
                    "accountScope": str(row["account_scope"]),
                    "variantId": str(row["variant_id"]),
                    "dimensions": dimensions if isinstance(dimensions, dict) else {},
                    "createdAt": str(row["created_at"]),
                }
            )
        return results

    def list_metrics_snapshots(self, limit: int = 30) -> list[dict[str, object]]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT snapshot_date, payload_json, created_at, updated_at
                FROM candidate_automation_metric_snapshots
                ORDER BY snapshot_date DESC LIMIT ?
                """,
                (max(1, min(int(limit), 3650)),),
            ).fetchall()
        results: list[dict[str, object]] = []
        for row in rows:
            payload = json.loads(row["payload_json"])
            results.append(
                {
                    "snapshotDate": row["snapshot_date"],
                    "payload": payload if isinstance(payload, dict) else {},
                    "createdAt": row["created_at"],
                    "updatedAt": row["updated_at"],
                }
            )
        return results

    def confirmed_external_action_counts(self) -> dict[str, int]:
        """Count deduplicated business actions, never raw platform accesses."""

        with self._connect() as connection:
            application_count = int(
                connection.execute(
                    """
                    SELECT COUNT(*) FROM candidate_automation_work_items
                    WHERE status = 'completed'
                        AND outcome LIKE '%页面明确确认%'
                    """
                ).fetchone()[0]
            )
            message_count = int(
                connection.execute(
                    """
                    SELECT COUNT(*) FROM candidate_messages
                    WHERE direction = 'candidate'
                      AND message_origin = 'platform_confirmed'
                      AND platform_confirmation_ref <> ''
                      AND action_type IN (
                          'first_outreach', 'follow_up_1', 'follow_up_2',
                          'recruiter_reply'
                      )
                    """
                ).fetchone()[0]
            )
        return {
            "applications": application_count,
            "hrMessages": message_count,
        }

    def confirmed_external_action_projection(self) -> dict[str, object]:
        """Explain business-confirmed actions with per-type and 24-hour counts."""

        cutoff = _utc_text(_utc_now() - timedelta(hours=24))
        with self._connect() as connection:
            message_rows = connection.execute(
                """
                SELECT action_type, COUNT(*) AS action_count,
                       SUM(CASE WHEN created_at >= ? THEN 1 ELSE 0 END) AS last24_count
                FROM candidate_messages
                WHERE direction = 'candidate'
                  AND message_origin = 'platform_confirmed'
                  AND platform_confirmation_ref <> ''
                  AND action_type IN (
                      'first_outreach', 'follow_up_1', 'follow_up_2',
                      'recruiter_reply'
                  )
                GROUP BY action_type
                """,
                (cutoff,),
            ).fetchall()
            application = connection.execute(
                """
                SELECT COUNT(*) AS action_count,
                       SUM(CASE WHEN completed_at >= ? THEN 1 ELSE 0 END) AS last24_count
                FROM candidate_automation_work_items
                WHERE status = 'completed'
                  AND outcome LIKE '%页面明确确认%'
                """,
                (cutoff,),
            ).fetchone()
        by_type = {
            "application": int(application["action_count"] or 0),
            "first_outreach": 0,
            "follow_up_1": 0,
            "follow_up_2": 0,
            "recruiter_reply": 0,
        }
        last24_by_type = {
            "application": int(application["last24_count"] or 0),
            "first_outreach": 0,
            "follow_up_1": 0,
            "follow_up_2": 0,
            "recruiter_reply": 0,
        }
        for row in message_rows:
            action_type = str(row["action_type"])
            by_type[action_type] = int(row["action_count"] or 0)
            last24_by_type[action_type] = int(row["last24_count"] or 0)
        return {
            "source": "reconciled_business_records",
            "deduplicated": True,
            "byActionType": by_type,
            "total": sum(by_type.values()),
            "last24Hours": {
                "byActionType": last24_by_type,
                "total": sum(last24_by_type.values()),
            },
        }

    def load_settings(self) -> dict[str, object]:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT settings_json FROM candidate_automation_settings
                WHERE settings_id = ?
                """,
                (RUNTIME_ID,),
            ).fetchone()
        payload = json.loads(row["settings_json"])
        return payload if isinstance(payload, dict) else {}

    def save_settings(self, settings: dict[str, object]) -> dict[str, object]:
        encoded = _canonical_json(settings)
        if len(encoded.encode("utf-8")) > 100_000:
            raise ValueError("候选人自动化设置过大")
        now = _utc_text()
        with self._connect() as connection:
            connection.execute(
                """
                UPDATE candidate_automation_settings
                SET settings_json = ?, updated_at = ?
                WHERE settings_id = ?
                """,
                (encoded, now, RUNTIME_ID),
            )
            self._record_event(
                connection,
                "settings_updated",
                payload={"executionEnabled": settings.get("executionEnabled")},
            )
        return self.load_settings()

    def set_runtime_state(
        self,
        *,
        enabled: bool | None = None,
        paused: bool | None = None,
        last_error: str | None = None,
    ) -> dict[str, object]:
        assignments = ["updated_at = ?"]
        parameters: list[object] = [_utc_text()]
        if enabled is not None:
            assignments.append("enabled = ?")
            parameters.append(int(enabled))
        if paused is not None:
            assignments.append("paused = ?")
            parameters.append(int(paused))
        if last_error is not None:
            assignments.append("last_error = ?")
            parameters.append(" ".join(last_error.split())[:1000])
        parameters.append(RUNTIME_ID)
        with self._connect() as connection:
            connection.execute(
                f"""
                UPDATE candidate_automation_runtime
                SET {", ".join(assignments)}
                WHERE runtime_id = ?
                """,
                parameters,
            )
            self._record_event(
                connection,
                "runtime_state_changed",
                payload={"enabled": enabled, "paused": paused},
            )
        return self.runtime_status()

    def freeze_for_optimization(self) -> dict[str, object]:
        """Atomically stop local execution and invalidate every active lease."""

        now = _utc_text()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            settings_row = connection.execute(
                """
                SELECT settings_json FROM candidate_automation_settings
                WHERE settings_id = ?
                """,
                (RUNTIME_ID,),
            ).fetchone()
            settings = (
                json.loads(str(settings_row["settings_json"]))
                if settings_row is not None
                else {}
            )
            settings.update(
                {
                    "executionEnabled": False,
                    "hrReplyExecutionEnabled": False,
                    "groundedProfessionalRepliesEnabled": False,
                }
            )
            connection.execute(
                """
                UPDATE candidate_automation_settings
                SET settings_json = ?, updated_at = ?
                WHERE settings_id = ?
                """,
                (_canonical_json(settings), now, RUNTIME_ID),
            )
            work_unknown = connection.execute(
                """
                UPDATE candidate_automation_work_items
                SET status = 'manual_review', claim_token_hash = '',
                    lease_expires_at = '', updated_at = ?,
                    last_error = 'optimization_freeze_external_outcome_unknown'
                WHERE status = 'claimed' AND external_started_at <> ''
                """,
                (now,),
            ).rowcount
            work_released = connection.execute(
                """
                UPDATE candidate_automation_work_items
                SET status = 'pending', claim_token_hash = '',
                    lease_expires_at = '', next_attempt_at = ?, updated_at = ?
                WHERE status = 'claimed' AND external_started_at = ''
                """,
                (now, now),
            ).rowcount
            reply_unknown = connection.execute(
                """
                UPDATE candidate_reply_queue
                SET status = 'manual_review', claim_token_hash = '',
                    lease_expires_at = '', updated_at = ?,
                    reason = 'optimization_freeze_external_outcome_unknown'
                WHERE status = 'executing' AND external_started_at <> ''
                """,
                (now,),
            ).rowcount
            reply_released = connection.execute(
                """
                UPDATE candidate_reply_queue
                SET status = 'ready_for_automation', claim_token_hash = '',
                    lease_expires_at = '', updated_at = ?,
                    reason = 'optimization_freeze_before_external_execution'
                WHERE status = 'executing' AND external_started_at = ''
                """,
                (now,),
            ).rowcount
            connection.execute(
                """
                UPDATE candidate_automation_runtime
                SET enabled = 0, paused = 1, owner_id = '',
                    owner_lease_expires_at = '', updated_at = ?
                WHERE runtime_id = ?
                """,
                (now, RUNTIME_ID),
            )
            active_work_claims = int(
                connection.execute(
                    """
                    SELECT COUNT(*) FROM candidate_automation_work_items
                    WHERE status = 'claimed'
                    """
                ).fetchone()[0]
            )
            active_reply_claims = int(
                connection.execute(
                    """
                    SELECT COUNT(*) FROM candidate_reply_queue
                    WHERE status = 'executing'
                    """
                ).fetchone()[0]
            )
            runtime = connection.execute(
                """
                SELECT enabled, paused, owner_id
                FROM candidate_automation_runtime
                WHERE runtime_id = ?
                """,
                (RUNTIME_ID,),
            ).fetchone()
            self._record_event(
                connection,
                "optimization_freeze",
                payload={
                    "workReleased": int(work_released),
                    "workUnknown": int(work_unknown),
                    "replyReleased": int(reply_released),
                    "replyUnknown": int(reply_unknown),
                },
            )
        verified = bool(
            runtime is not None
            and runtime["enabled"] == 0
            and runtime["paused"] == 1
            and not runtime["owner_id"]
            and active_work_claims == 0
            and active_reply_claims == 0
        )
        return {
            "runtimeDisabled": bool(runtime is not None and runtime["enabled"] == 0),
            "runtimePaused": bool(runtime is not None and runtime["paused"] == 1),
            "ownerLeaseActive": bool(runtime is not None and runtime["owner_id"]),
            "activeWorkClaims": active_work_claims,
            "activeReplyClaims": active_reply_claims,
            "workClaimsReleased": int(work_released),
            "workClaimsMovedToManualReview": int(work_unknown),
            "replyClaimsReleased": int(reply_released),
            "replyClaimsMovedToManualReview": int(reply_unknown),
            "executionEnabled": False,
            "hrReplyExecutionEnabled": False,
            "groundedProfessionalRepliesEnabled": False,
            "verifiedFrozen": verified,
        }

    def record_tick(self, *, error: str = "") -> None:
        now = _utc_text()
        with self._connect() as connection:
            connection.execute(
                """
                UPDATE candidate_automation_runtime
                SET last_tick_at = ?, last_error = ?, updated_at = ?
                WHERE runtime_id = ?
                """,
                (now, " ".join(error.split())[:1000], now, RUNTIME_ID),
            )

    def load_cursor(self, cursor_key: str) -> int:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT cursor_value FROM candidate_automation_cursors
                WHERE cursor_key = ?
                """,
                (cursor_key.strip(),),
            ).fetchone()
        return int(row["cursor_value"]) if row is not None else 0

    def save_cursor(self, cursor_key: str, cursor_value: int) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO candidate_automation_cursors(
                    cursor_key, cursor_value, updated_at
                ) VALUES (?, ?, ?)
                ON CONFLICT(cursor_key) DO UPDATE SET
                    cursor_value = MAX(cursor_value, excluded.cursor_value),
                    updated_at = excluded.updated_at
                """,
                (cursor_key.strip(), max(0, int(cursor_value)), _utc_text()),
            )

    def acquire_owner(
        self,
        owner_id: str,
        *,
        lease_seconds: int = 90,
    ) -> bool:
        owner = owner_id.strip()
        if not owner:
            raise ValueError("自动化运行实例标识不能为空")
        now_value = _utc_now()
        now = _utc_text(now_value)
        expiry = _utc_text(now_value + timedelta(seconds=max(30, lease_seconds)))
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM candidate_automation_runtime WHERE runtime_id = ?",
                (RUNTIME_ID,),
            ).fetchone()
            if (
                row["owner_id"]
                and row["owner_id"] != owner
                and row["owner_lease_expires_at"] > now
            ):
                return False
            connection.execute(
                """
                UPDATE candidate_automation_runtime
                SET owner_id = ?, owner_lease_expires_at = ?,
                    last_heartbeat_at = ?, updated_at = ?
                WHERE runtime_id = ?
                """,
                (owner, expiry, now, now, RUNTIME_ID),
            )
        return True

    def heartbeat_owner(
        self,
        owner_id: str,
        *,
        lease_seconds: int = 90,
    ) -> bool:
        now_value = _utc_now()
        now = _utc_text(now_value)
        expiry = _utc_text(now_value + timedelta(seconds=max(30, lease_seconds)))
        with self._connect() as connection:
            cursor = connection.execute(
                """
                UPDATE candidate_automation_runtime
                SET owner_lease_expires_at = ?, last_heartbeat_at = ?,
                    updated_at = ?
                WHERE runtime_id = ? AND owner_id = ?
                """,
                (expiry, now, now, RUNTIME_ID, owner_id.strip()),
            )
        return cursor.rowcount == 1

    def release_owner(self, owner_id: str) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                UPDATE candidate_automation_runtime
                SET owner_id = '', owner_lease_expires_at = '', updated_at = ?
                WHERE runtime_id = ? AND owner_id = ?
                """,
                (_utc_text(), RUNTIME_ID, owner_id.strip()),
            )

    def enqueue(
        self,
        *,
        opportunity_id: str,
        campaign_id: str,
        dedupe_key: str,
        business_key: str = "",
        priority: int,
        max_attempts: int = 3,
        initial_status: str = "pending",
    ) -> tuple[CandidateAutomationWorkItem, bool]:
        if not opportunity_id.strip() or not campaign_id.strip():
            raise ValueError("自动化任务必须绑定岗位和自动授权")
        if len(dedupe_key.strip()) != 64:
            raise ValueError("自动化任务去重键无效")
        normalized_business_key = business_key.strip() or dedupe_key.strip()
        if len(normalized_business_key) != 64:
            raise ValueError("自动化任务业务幂等键无效")
        normalized_status = initial_status.strip()
        if normalized_status not in {"pending", "awaiting_human_approval"}:
            raise ValueError("自动化任务初始状态无效")
        now = _utc_text()
        work_item_id = f"candidate_auto_{uuid4().hex}"
        created = False
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                """
                SELECT * FROM candidate_automation_work_items
                WHERE business_key = ? OR dedupe_key = ?
                   OR (
                        business_key = '' AND opportunity_id = ?
                        AND (
                            status IN (
                                'pending', 'awaiting_human_approval',
                                'claimed', 'cooldown',
                                'reconciliation_pending'
                            )
                            OR (
                                external_started_at <> ''
                                AND status IN ('completed', 'manual_review')
                            )
                        )
                   )
                ORDER BY created_at ASC
                LIMIT 1
                """,
                (
                    normalized_business_key,
                    dedupe_key.strip(),
                    opportunity_id.strip(),
                ),
            ).fetchone()
            if existing is None:
                connection.execute(
                    """
                    INSERT INTO candidate_automation_work_items(
                        work_item_id, opportunity_id, campaign_id, dedupe_key,
                        business_key, status, stage, priority, max_attempts,
                        next_attempt_at, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, 'evaluate', ?, ?, ?, ?, ?)
                    """,
                    (
                        work_item_id,
                        opportunity_id.strip(),
                        campaign_id.strip(),
                        dedupe_key.strip(),
                        normalized_business_key,
                        normalized_status,
                        max(0, min(int(priority), 1000)),
                        max(1, min(int(max_attempts), 10)),
                        now,
                        now,
                        now,
                    ),
                )
                existing = connection.execute(
                    """
                    SELECT * FROM candidate_automation_work_items
                    WHERE work_item_id = ?
                    """,
                    (work_item_id,),
                ).fetchone()
                self._record_event(
                    connection,
                    "work_enqueued",
                    work_item_id=work_item_id,
                    payload={
                        "opportunityId": opportunity_id,
                        "initialStatus": normalized_status,
                    },
                )
                created = True
        return self._work_item(existing), created

    def approve_work_item(self, work_item_id: str) -> CandidateAutomationWorkItem:
        """Release exactly one reviewed application into the executable queue."""

        identifier = work_item_id.strip()
        if not identifier:
            raise ValueError("待批准投递任务标识不能为空")
        now = _utc_text()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            cursor = connection.execute(
                """
                UPDATE candidate_automation_work_items
                SET status = 'pending', stage = 'human_approved',
                    updated_at = ?
                WHERE work_item_id = ?
                  AND status = 'awaiting_human_approval'
                  AND external_started_at = ''
                """,
                (now, identifier),
            )
            if cursor.rowcount != 1:
                raise ValueError("投递任务不存在、已处理或不处于待人工核验状态")
            row = connection.execute(
                """
                SELECT * FROM candidate_automation_work_items
                WHERE work_item_id = ?
                """,
                (identifier,),
            ).fetchone()
            self._record_event(
                connection,
                "work_human_approved",
                work_item_id=identifier,
                payload={"nextStatus": "pending"},
            )
        return self._work_item(row)

    def retry_after_research_package_repair(
        self,
        work_item_id: str,
        *,
        evidence_ref: str,
        campaign_id: str = "",
    ) -> CandidateAutomationWorkItem:
        """Requeue one local research-gate failure after its evidence was repaired.

        This deliberately cannot reopen an item whose platform execution started.
        Unknown or partially completed external writes therefore stay terminal.
        """

        identifier = work_item_id.strip()
        normalized_evidence_ref = evidence_ref.strip()
        normalized_campaign_id = campaign_id.strip()
        if not identifier:
            raise ValueError("待重试投递任务标识不能为空")
        if not normalized_evidence_ref:
            raise ValueError("本地研究包修复必须绑定证据引用")
        now = _utc_text()
        expected_outcome = (
            "逐公司研究包尚未通过质量门：需要当前精确JD、公司主来源、"
            "未来工作对象、源码证据映射和分段首聊；未启动外部写入"
        )
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            cursor = connection.execute(
                """
                UPDATE candidate_automation_work_items
                SET status = 'pending', stage = 'evaluate',
                    next_attempt_at = ?, completed_at = '', outcome = '',
                    last_error = '', updated_at = ?,
                    campaign_id = CASE
                        WHEN ? <> '' THEN ?
                        ELSE campaign_id
                    END
                WHERE work_item_id = ?
                  AND status = 'manual_review'
                  AND stage = 'evaluate'
                  AND external_started_at = ''
                  AND request_path = ''
                  AND result_path = ''
                  AND attempt_count < max_attempts
                  AND outcome = ?
                """,
                (
                    now,
                    now,
                    normalized_campaign_id,
                    normalized_campaign_id,
                    identifier,
                    expected_outcome,
                ),
            )
            if cursor.rowcount != 1:
                raise ValueError(
                    "任务不是可安全重试的本地研究包失败，或外部执行已开始"
                )
            row = connection.execute(
                """
                SELECT * FROM candidate_automation_work_items
                WHERE work_item_id = ?
                """,
                (identifier,),
            ).fetchone()
            self._record_event(
                connection,
                "work_requeued_after_research_package_repair",
                work_item_id=identifier,
                payload={
                    "evidenceRef": normalized_evidence_ref[:1000],
                    "campaignId": normalized_campaign_id,
                },
            )
        return self._work_item(row)

    def retry_pre_external_terminal_item(
        self,
        work_item_id: str,
        *,
        expected_outcome: str,
        campaign_id: str,
        evidence_ref: str,
        extend_attempt_budget: bool = False,
    ) -> CandidateAutomationWorkItem:
        """Rebind a terminal local decision only when platform execution never began.

        The caller must supply the exact observed terminal outcome and a fresh
        bounded campaign.  Request/result paths and ``external_started_at``
        must all still be empty, so an unknown or partial external action can
        never be reopened through this path.
        """

        identifier = work_item_id.strip()
        normalized_outcome = expected_outcome.strip()
        normalized_campaign_id = campaign_id.strip()
        normalized_evidence_ref = evidence_ref.strip()
        if not all(
            (
                identifier,
                normalized_outcome,
                normalized_campaign_id,
                normalized_evidence_ref,
            )
        ):
            raise ValueError(
                "pre-external retry requires work item, exact outcome, "
                "fresh campaign and evidence reference"
            )
        now = _utc_text()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            previous = connection.execute(
                """
                SELECT status, campaign_id FROM candidate_automation_work_items
                WHERE work_item_id = ?
                """,
                (identifier,),
            ).fetchone()
            cursor = connection.execute(
                """
                UPDATE candidate_automation_work_items
                SET status = 'pending', stage = 'evaluate', campaign_id = ?,
                    next_attempt_at = ?, completed_at = '', outcome = '',
                    last_error = '', updated_at = ?,
                    max_attempts = CASE
                        WHEN ? = 1 AND attempt_count >= max_attempts
                            THEN MIN(attempt_count + 1, 10)
                        ELSE max_attempts
                    END
                WHERE work_item_id = ?
                  AND status IN ('manual_review', 'skipped', 'failed')
                  AND external_started_at = ''
                  AND request_path = ''
                  AND result_path = ''
                  AND (attempt_count < max_attempts OR ? = 1)
                  AND outcome = ?
                """,
                (
                    normalized_campaign_id,
                    now,
                    now,
                    int(bool(extend_attempt_budget)),
                    identifier,
                    int(bool(extend_attempt_budget)),
                    normalized_outcome,
                ),
            )
            if cursor.rowcount != 1:
                raise ValueError(
                    "work item is not an exact pre-external terminal decision"
                )
            row = connection.execute(
                """
                SELECT * FROM candidate_automation_work_items
                WHERE work_item_id = ?
                """,
                (identifier,),
            ).fetchone()
            self._record_event(
                connection,
                "work_requeued_after_pre_external_reauthorization",
                work_item_id=identifier,
                payload={
                    "previousStatus": (
                        str(previous["status"]) if previous is not None else ""
                    ),
                    "previousCampaignId": (
                        str(previous["campaign_id"]) if previous is not None else ""
                    ),
                    "campaignId": normalized_campaign_id,
                    "attemptBudgetExtended": bool(extend_attempt_budget),
                    "outcomeFingerprint": sha256(
                        normalized_outcome.encode("utf-8")
                    ).hexdigest(),
                    "evidenceRef": normalized_evidence_ref[:1000],
                },
            )
        return self._work_item(row)

    @staticmethod
    def _recover_expired_claims(
        connection: sqlite3.Connection,
        now: str,
    ) -> None:
        connection.execute(
            """
            UPDATE candidate_automation_work_items
            SET status = 'manual_review', claim_token_hash = '',
                lease_expires_at = '', updated_at = ?,
                last_error = 'external_execution_outcome_unknown_after_restart'
            WHERE status = 'claimed' AND lease_expires_at <= ?
                AND external_started_at <> ''
            """,
            (now, now),
        )
        connection.execute(
            """
            UPDATE candidate_automation_work_items
            SET status = CASE
                    WHEN attempt_count >= max_attempts THEN 'failed'
                    ELSE 'pending'
                END,
                claim_token_hash = '', lease_expires_at = '', updated_at = ?,
                next_attempt_at = ?
            WHERE status = 'claimed' AND lease_expires_at <= ?
                AND external_started_at = ''
            """,
            (now, now, now),
        )

    def claim_next(
        self,
        *,
        lease_seconds: int = 900,
    ) -> tuple[CandidateAutomationWorkItem, str] | None:
        now_value = _utc_now()
        now = _utc_text(now_value)
        expiry = _utc_text(
            now_value + timedelta(seconds=max(60, min(lease_seconds, 3600)))
        )
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            self._recover_expired_claims(connection, now)
            row = connection.execute(
                """
                SELECT * FROM candidate_automation_work_items
                WHERE status IN ('pending', 'cooldown')
                    AND next_attempt_at <= ?
                    AND attempt_count < max_attempts
                ORDER BY priority DESC, created_at ASC
                LIMIT 1
                """,
                (now,),
            ).fetchone()
            if row is None:
                return None
            token = secrets.token_urlsafe(48)
            cursor = connection.execute(
                """
                UPDATE candidate_automation_work_items
                SET status = 'claimed', attempt_count = attempt_count + 1,
                    claim_token_hash = ?, claimed_at = ?,
                    lease_expires_at = ?, updated_at = ?
                WHERE work_item_id = ?
                    AND status IN ('pending', 'cooldown')
                """,
                (
                    _token_hash(token),
                    now,
                    expiry,
                    now,
                    row["work_item_id"],
                ),
            )
            if cursor.rowcount != 1:
                return None
            claimed = connection.execute(
                """
                SELECT * FROM candidate_automation_work_items
                WHERE work_item_id = ?
                """,
                (row["work_item_id"],),
            ).fetchone()
        return self._work_item(claimed), token

    def update_claim(
        self,
        work_item_id: str,
        claim_token: str,
        *,
        stage: str,
        request_path: str = "",
        result_path: str = "",
        external_started: bool = False,
    ) -> CandidateAutomationWorkItem:
        token_hash = _token_hash(claim_token)
        now = _utc_text()
        with self._connect() as connection:
            cursor = connection.execute(
                """
                UPDATE candidate_automation_work_items
                SET stage = ?,
                    request_path = CASE WHEN ? <> '' THEN ? ELSE request_path END,
                    result_path = CASE WHEN ? <> '' THEN ? ELSE result_path END,
                    external_started_at = CASE
                        WHEN ? = 1 AND external_started_at = '' THEN ?
                        ELSE external_started_at
                    END,
                    updated_at = ?
                WHERE work_item_id = ? AND status = 'claimed'
                    AND claim_token_hash = ?
                """,
                (
                    stage.strip(),
                    request_path,
                    request_path,
                    result_path,
                    result_path,
                    int(external_started),
                    now,
                    now,
                    work_item_id.strip(),
                    token_hash,
                ),
            )
            if cursor.rowcount != 1:
                raise PermissionError("自动化任务租约无效或已经过期")
            row = connection.execute(
                """
                SELECT * FROM candidate_automation_work_items
                WHERE work_item_id = ?
                """,
                (work_item_id.strip(),),
            ).fetchone()
        return self._work_item(row)

    def finish_claim(
        self,
        work_item_id: str,
        claim_token: str,
        *,
        status: str,
        outcome: str,
        error: str = "",
        retry_delay_seconds: int = 0,
    ) -> CandidateAutomationWorkItem:
        if status not in {
            "completed",
            "skipped",
            "failed",
            "manual_review",
            "cooldown",
            "reconciliation_pending",
        }:
            raise ValueError("自动化任务终态无效")
        token_hash = _token_hash(claim_token)
        now_value = _utc_now()
        now = _utc_text(now_value)
        next_attempt = (
            _utc_text(now_value + timedelta(seconds=max(1, retry_delay_seconds)))
            if status == "cooldown"
            else ""
        )
        completed_at = (
            "" if status in {"cooldown", "reconciliation_pending"} else now
        )
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            cursor = connection.execute(
                """
                UPDATE candidate_automation_work_items
                SET status = ?, outcome = ?, last_error = ?,
                    next_attempt_at = ?, completed_at = ?,
                    claim_token_hash = '', lease_expires_at = '',
                    updated_at = ?
                WHERE work_item_id = ? AND status = 'claimed'
                    AND claim_token_hash = ?
                """,
                (
                    status,
                    " ".join(outcome.split())[:2000],
                    " ".join(error.split())[:2000],
                    next_attempt,
                    completed_at,
                    now,
                    work_item_id.strip(),
                    token_hash,
                ),
            )
            if cursor.rowcount != 1:
                raise PermissionError("自动化任务租约无效或已被其他进程完成")
            row = connection.execute(
                """
                SELECT * FROM candidate_automation_work_items
                WHERE work_item_id = ?
                """,
                (work_item_id.strip(),),
            ).fetchone()
            self._record_event(
                connection,
                f"work_{status}",
                work_item_id=work_item_id,
                payload={"outcome": outcome, "error": error},
            )
        return self._work_item(row)

    def list_work_items(self, limit: int = 100) -> list[dict[str, object]]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT * FROM candidate_automation_work_items
                ORDER BY created_at DESC LIMIT ?
                """,
                (max(1, min(int(limit), 1000)),),
            ).fetchall()
        return [self._work_item(row).to_dict() for row in rows]

    def list_work_reconciliation_pending(
        self,
        limit: int = 100,
    ) -> list[CandidateAutomationWorkItem]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT * FROM candidate_automation_work_items
                WHERE status = 'reconciliation_pending'
                ORDER BY updated_at ASC
                LIMIT ?
                """,
                (max(1, min(int(limit), 1000)),),
            ).fetchall()
        return [self._work_item(row) for row in rows]

    def record_work_reconciliation_failure(
        self,
        work_item_id: str,
        error: str,
    ) -> CandidateAutomationWorkItem:
        now = _utc_text()
        with self._connect() as connection:
            cursor = connection.execute(
                """
                UPDATE candidate_automation_work_items
                SET last_error = ?, updated_at = ?
                WHERE work_item_id = ?
                  AND status = 'reconciliation_pending'
                """,
                (
                    " ".join(error.split())[:2000],
                    now,
                    work_item_id.strip(),
                ),
            )
            if cursor.rowcount != 1:
                raise ValueError("待对账自动化任务不存在或状态已经变化")
            row = connection.execute(
                """
                SELECT * FROM candidate_automation_work_items
                WHERE work_item_id = ?
                """,
                (work_item_id.strip(),),
            ).fetchone()
            self._record_event(
                connection,
                "work_reconciliation_failed",
                work_item_id=work_item_id,
                payload={"error": error},
            )
        return self._work_item(row)

    def resolve_work_reconciliation(
        self,
        work_item_id: str,
        *,
        outcome: str,
    ) -> CandidateAutomationWorkItem:
        now = _utc_text()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            cursor = connection.execute(
                """
                UPDATE candidate_automation_work_items
                SET status = 'completed', outcome = ?, last_error = '',
                    completed_at = ?, updated_at = ?
                WHERE work_item_id = ?
                  AND status = 'reconciliation_pending'
                """,
                (
                    " ".join(outcome.split())[:2000],
                    now,
                    now,
                    work_item_id.strip(),
                ),
            )
            if cursor.rowcount != 1:
                raise ValueError("待对账自动化任务不存在或状态已经变化")
            row = connection.execute(
                """
                SELECT * FROM candidate_automation_work_items
                WHERE work_item_id = ?
                """,
                (work_item_id.strip(),),
            ).fetchone()
            self._record_event(
                connection,
                "work_reconciliation_completed",
                work_item_id=work_item_id,
                payload={"outcome": outcome},
            )
        return self._work_item(row)

    def record_inbox_snapshot(
        self,
        snapshot: dict[str, Any],
        *,
        enqueue_replies: bool = True,
    ) -> dict[str, int]:
        platform_id = normalize_platform_id(snapshot.get("platformId", "boss_jobs"))
        account_scope = normalize_account_scope(
            snapshot.get("accountScope", ""),
            platform_id=platform_id,
        )
        conversations = snapshot.get("conversations")
        active = snapshot.get("activeConversation")
        values = [item for item in conversations or [] if isinstance(item, dict)]
        if isinstance(active, dict):
            values.append(active)
        inserted_messages = 0
        new_inbound = 0
        now = _utc_text()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            prepared_values: list[tuple[dict[str, Any], str, str]] = []
            unread_by_conversation: dict[str, int] = {}
            for value in values:
                platform_conversation_id = str(
                    value.get("conversationId", "")
                ).strip()
                if not platform_conversation_id:
                    continue
                existing = connection.execute(
                    """
                    SELECT conversation_id FROM candidate_conversations
                    WHERE platform_id = ? AND account_scope = ?
                      AND platform_conversation_id = ?
                    """,
                    (platform_id, account_scope, platform_conversation_id),
                ).fetchone()
                if existing is not None:
                    candidate_conversation_id = str(existing["conversation_id"])
                else:
                    direct = connection.execute(
                        """
                        SELECT platform_id, account_scope, platform_conversation_id
                        FROM candidate_conversations WHERE conversation_id = ?
                        """,
                        (platform_conversation_id,),
                    ).fetchone()
                    if direct is None or (
                        str(direct["platform_id"]) == platform_id
                        and str(direct["account_scope"]) in {"", account_scope}
                        and str(direct["platform_conversation_id"])
                        in {"", platform_conversation_id}
                    ):
                        candidate_conversation_id = platform_conversation_id
                    else:
                        candidate_conversation_id = scoped_conversation_id(
                            platform_id=platform_id,
                            account_scope=account_scope,
                            platform_conversation_id=platform_conversation_id,
                        )
                prepared_values.append(
                    (value, candidate_conversation_id, platform_conversation_id)
                )
                try:
                    unread_count = max(
                        0,
                        min(int(value.get("unreadCount", 0) or 0), 999),
                    )
                except (TypeError, ValueError):
                    unread_count = 0
                unread_by_conversation[candidate_conversation_id] = max(
                    unread_by_conversation.get(candidate_conversation_id, 0),
                    unread_count,
                )
            existing_conversation_ids = {
                conversation_id
                for conversation_id in unread_by_conversation
                if connection.execute(
                    """
                    SELECT 1
                    FROM candidate_conversations
                    WHERE conversation_id = ?
                    """,
                    (conversation_id,),
                ).fetchone()
                is not None
            }
            historical_conversation_ids = {
                conversation_id
                for conversation_id, unread_count in unread_by_conversation.items()
                if conversation_id not in existing_conversation_ids
                and unread_count == 0
            }
            for value, conversation_id, platform_conversation_id in prepared_values:
                conversation_is_baseline = (
                    not enqueue_replies
                    or conversation_id in historical_conversation_ids
                )
                current_conversation = connection.execute(
                    "SELECT * FROM candidate_conversations WHERE conversation_id = ?",
                    (conversation_id,),
                ).fetchone()
                observed_company_name = " ".join(
                    str(value.get("companyName", "")).split()
                )[:200]
                observed_job_title = " ".join(
                    str(value.get("jobTitle", "")).split()
                )[:200]
                identity_conflict = bool(
                    current_conversation is not None
                    and str(current_conversation["opportunity_id"]).strip()
                    and (
                        (
                            observed_company_name
                            and not exact_identity_match(
                                observed_company_name,
                                current_conversation["company_name"],
                            )
                        )
                        or (
                            observed_job_title
                            and not exact_identity_match(
                                observed_job_title,
                                current_conversation["job_title"],
                            )
                        )
                    )
                )
                recruiter_name = (
                    " ".join(str(value.get("recruiterName", "")).split())[:200]
                    or (
                        str(current_conversation["recruiter_name"])
                        if current_conversation is not None
                        else ""
                    )
                )
                company_name = (
                    (
                        str(current_conversation["company_name"])
                        if identity_conflict and current_conversation is not None
                        else observed_company_name
                    )
                    or (
                        str(current_conversation["company_name"])
                        if current_conversation is not None
                        else ""
                    )
                )
                job_title = (
                    (
                        str(current_conversation["job_title"])
                        if identity_conflict and current_conversation is not None
                        else observed_job_title
                    )
                    or (
                        str(current_conversation["job_title"])
                        if current_conversation is not None
                        else ""
                    )
                )
                identity_fingerprint = conversation_identity_fingerprint(
                    platform_id=platform_id,
                    account_scope=account_scope,
                    platform_conversation_id=platform_conversation_id,
                    company_name=company_name,
                    job_title=job_title,
                )
                messages = [
                    item
                    for item in value.get("messages", [])
                    if isinstance(item, dict)
                ]
                last_message = value.get("lastMessage")
                if isinstance(last_message, dict):
                    messages.append(last_message)
                last_fingerprint = ""
                last_observed_at = ""
                preview_text = _message_text(
                    value.get("listPreviewText", ""), maximum=500
                )
                preview_fingerprint = str(
                    value.get("listPreviewFingerprint", "")
                ).strip().casefold()
                detail_captured = value.get("detailCaptured") is True
                if len(preview_fingerprint) != 64:
                    preview_fingerprint = ""
                if not detail_captured:
                    # A list-row preview is only a change detector.  Persist it
                    # after the detail pane has been captured, otherwise a
                    # transient parser failure would make an opened/read HR
                    # message disappear from the next poll.
                    preview_text = ""
                    preview_fingerprint = ""
                for message in messages:
                    fingerprint = str(
                        message.get("messageFingerprint", "")
                    ).strip().casefold()
                    text = " ".join(str(message.get("text", "")).split())[:2000]
                    direction = str(message.get("direction", "")).strip()
                    external_message_id = str(
                        message.get("externalMessageId", "")
                    ).strip()
                    time_text = " ".join(
                        str(message.get("timeText", "")).split()
                    )[:80]
                    platform_sent_at = _platform_message_sent_at(time_text)
                    message_origin = str(
                        message.get("messageOrigin", "observed_snapshot")
                    ).strip()
                    if message_origin not in {
                        "observed_snapshot",
                        "platform_confirmed",
                    }:
                        message_origin = "observed_snapshot"
                    action_type = str(message.get("actionType", "")).strip()
                    if action_type not in {
                        "", "first_outreach", "follow_up_1", "follow_up_2",
                        "recruiter_reply",
                    }:
                        action_type = ""
                    platform_confirmation_ref = str(
                        message.get("platformConfirmationRef", "")
                    ).strip()[:500]
                    if message_origin != "platform_confirmed":
                        action_type = ""
                        platform_confirmation_ref = ""
                    if len(fingerprint) != 64:
                        fingerprint = sha256(
                            "|".join(
                                (
                                    conversation_id,
                                    external_message_id,
                                    direction,
                                    time_text,
                                    text,
                                )
                            ).encode("utf-8")
                        ).hexdigest()
                    message_key = conversation_message_key(
                        platform_id=platform_id,
                        account_scope=account_scope,
                        conversation_id=conversation_id,
                        message_fingerprint=fingerprint,
                    )
                    fingerprint_owner = connection.execute(
                        """
                        SELECT conversation_id FROM candidate_messages
                        WHERE message_fingerprint = ?
                        """,
                        (fingerprint,),
                    ).fetchone()
                    if (
                        fingerprint_owner is not None
                        and str(fingerprint_owner["conversation_id"]) != conversation_id
                    ):
                        fingerprint = sha256(
                            ("scoped_message|" + message_key).encode("utf-8")
                        ).hexdigest()
                        message_key = conversation_message_key(
                            platform_id=platform_id,
                            account_scope=account_scope,
                            conversation_id=conversation_id,
                            message_fingerprint=fingerprint,
                        )
                    observed_at = str(
                        message.get("observedAt", snapshot.get("observedAt", now))
                    ).strip()
                    if (
                        not text
                        or direction not in {"candidate", "recruiter", "unknown"}
                    ):
                        continue
                    cursor = connection.execute(
                        """
                        INSERT OR IGNORE INTO candidate_messages(
                            message_fingerprint, message_key, conversation_id,
                            external_message_id,
                            conversation_identity_fingerprint, direction,
                            message_text, observed_at, platform_time_text,
                            platform_sent_at, is_baseline, message_origin,
                            action_type, platform_confirmation_ref, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            fingerprint,
                            message_key,
                            conversation_id,
                            external_message_id[:500],
                            identity_fingerprint,
                            direction,
                            text,
                            observed_at or now,
                            time_text,
                            platform_sent_at,
                            int(conversation_is_baseline),
                            message_origin,
                            action_type,
                            platform_confirmation_ref,
                            now,
                        ),
                    )
                    if cursor.rowcount == 1:
                        inserted_messages += 1
                        if direction == "recruiter":
                            new_inbound += 1
                            if not conversation_is_baseline:
                                intent = classify_inbound_reply_intent(text)
                                priority = inbound_reply_priority(intent)
                                connection.execute(
                                    """
                                    UPDATE candidate_reply_queue
                                    SET status = 'superseded',
                                        reason = 'newer_inbound_message',
                                        updated_at = ?
                                    WHERE conversation_id = ?
                                        AND status IN (
                                            'needs_draft',
                                            'ready_for_automation',
                                            'needs_user',
                                            'awaiting_external_authorization',
                                            'blocked', 'manual_review'
                                        )
                                    """,
                                    (now, conversation_id),
                                )
                                connection.execute(
                                    """
                                    UPDATE candidate_reply_queue
                                    SET status = 'reconciliation_pending',
                                        reason = 'newer_inbound_during_execution',
                                        updated_at = ?
                                    WHERE conversation_id = ?
                                      AND status = 'executing'
                                    """,
                                    (now, conversation_id),
                                )
                                connection.execute(
                                    """
                                    INSERT OR IGNORE INTO candidate_reply_queue(
                                        reply_id, conversation_id,
                                        trigger_message_fingerprint,
                                        trigger_message_key, business_key,
                                        status, risk_level, intent, priority,
                                        created_at, updated_at
                                    ) VALUES (
                                        ?, ?, ?, ?, ?, 'needs_draft',
                                        'unclassified', ?, ?, ?, ?
                                    )
                                    """,
                                    (
                                        f"candidate_reply_{uuid4().hex}",
                                        conversation_id,
                                        fingerprint,
                                        message_key,
                                        self.reply_business_key(
                                            platform=platform_id,
                                            account_scope=account_scope,
                                            conversation_id=conversation_id,
                                            trigger_message_fingerprint=fingerprint,
                                        ),
                                        intent,
                                        priority,
                                        now,
                                        now,
                                    ),
                                )
                    if observed_at >= last_observed_at:
                        last_observed_at = observed_at
                        last_fingerprint = fingerprint
                connection.execute(
                    """
                    INSERT INTO candidate_conversations(
                        conversation_id, platform_id, account_scope,
                        platform_conversation_id, identity_fingerprint,
                        recruiter_name,
                        company_name, job_title, unread_count,
                        list_preview_text, list_preview_fingerprint,
                        last_message_fingerprint, last_message_at, status,
                        created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(conversation_id) DO UPDATE SET
                        platform_id = excluded.platform_id,
                        account_scope = excluded.account_scope,
                        platform_conversation_id = excluded.platform_conversation_id,
                        identity_fingerprint = excluded.identity_fingerprint,
                        status = excluded.status,
                        recruiter_name = excluded.recruiter_name,
                        company_name = excluded.company_name,
                        job_title = excluded.job_title,
                        unread_count = excluded.unread_count,
                        list_preview_text = CASE
                            WHEN excluded.list_preview_fingerprint <> ''
                            THEN excluded.list_preview_text
                            ELSE list_preview_text
                        END,
                        list_preview_fingerprint = CASE
                            WHEN excluded.list_preview_fingerprint <> ''
                            THEN excluded.list_preview_fingerprint
                            ELSE list_preview_fingerprint
                        END,
                        last_message_fingerprint = CASE
                            WHEN excluded.last_message_at >= last_message_at
                            THEN excluded.last_message_fingerprint
                            ELSE last_message_fingerprint
                        END,
                        last_message_at = MAX(last_message_at, excluded.last_message_at),
                        updated_at = excluded.updated_at
                    """,
                    (
                        conversation_id,
                        platform_id,
                        account_scope,
                        platform_conversation_id,
                        identity_fingerprint,
                        recruiter_name,
                        company_name,
                        job_title,
                        unread_by_conversation.get(conversation_id, 0),
                        preview_text,
                        preview_fingerprint,
                        last_fingerprint,
                        last_observed_at,
                        "identity_conflict" if identity_conflict else "active",
                        now,
                        now,
                    ),
                )
        return {
            "conversations": len(
                {
                    conversation_id
                    for _value, conversation_id, _platform_id in prepared_values
                }
            ),
            "insertedMessages": inserted_messages,
            "newInboundMessages": new_inbound,
        }

    def conversation_preview_fingerprints(
        self,
        *,
        platform_id: str = "",
        account_scope: str = "",
    ) -> dict[str, str]:
        """Return list-row preview cursors for bounded inbox change detection."""

        where = "WHERE list_preview_fingerprint <> ''"
        parameters: list[object] = []
        if platform_id.strip() or account_scope.strip():
            normalized_platform = normalize_platform_id(platform_id or "boss_jobs")
            normalized_scope = normalize_account_scope(
                account_scope,
                platform_id=normalized_platform,
            )
            where += " AND platform_id = ? AND account_scope = ?"
            parameters.extend((normalized_platform, normalized_scope))
        with self._connect() as connection:
            rows = connection.execute(
                f"""
                SELECT conversation_id, platform_conversation_id,
                       list_preview_fingerprint
                FROM candidate_conversations
                {where}
                """,
                parameters,
            ).fetchall()
        return {
            str(row["platform_conversation_id"] or row["conversation_id"]): str(
                row["list_preview_fingerprint"]
            )
            for row in rows
        }

    def resolve_conversation_id(
        self,
        *,
        platform_id: str,
        account_scope: str,
        platform_conversation_id: str,
    ) -> str:
        normalized_platform = normalize_platform_id(platform_id)
        normalized_scope = normalize_account_scope(
            account_scope,
            platform_id=normalized_platform,
        )
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT conversation_id FROM candidate_conversations
                WHERE platform_id = ? AND account_scope = ?
                  AND platform_conversation_id = ?
                """,
                (
                    normalized_platform,
                    normalized_scope,
                    platform_conversation_id.strip(),
                ),
            ).fetchone()
        return str(row["conversation_id"]) if row is not None else ""

    def record_confirmed_outgoing_message(
        self,
        *,
        conversation_id: str,
        opportunity_id: str,
        recruiter_name: str,
        company_name: str,
        job_title: str,
        message_text: str,
        platform_confirmation_ref: str,
        action_type: str,
        observed_at: str = "",
        platform_id: str = "boss_jobs",
        account_scope: str = "",
    ) -> dict[str, object]:
        """Idempotently mirror one platform-confirmed outgoing message locally."""

        normalized_conversation = conversation_id.strip()
        normalized_text = " ".join(message_text.split())[:2000]
        confirmation_ref = platform_confirmation_ref.strip()[:500]
        normalized_action_type = action_type.strip()
        if normalized_action_type not in {
            "first_outreach", "follow_up_1", "follow_up_2", "recruiter_reply",
        }:
            raise ValueError("confirmed outgoing message action type is invalid")
        if not normalized_conversation or not normalized_text or not confirmation_ref:
            raise ValueError("confirmed outgoing message is missing its binding")
        timestamp = observed_at.strip() or _utc_text()
        normalized_platform = normalize_platform_id(platform_id)
        normalized_scope = normalize_account_scope(
            account_scope,
            platform_id=normalized_platform,
        )
        fingerprint = sha256(
            "|".join(
                (
                    "platform_confirmed_outgoing",
                    normalized_conversation,
                    confirmation_ref,
                    normalized_text,
                )
            ).encode("utf-8")
        ).hexdigest()
        recorded = self.record_inbox_snapshot(
            {
                "schemaVersion": 1,
                "platformId": normalized_platform,
                "accountScope": normalized_scope,
                "observedAt": timestamp,
                "conversations": [
                    {
                        "conversationId": normalized_conversation,
                        "recruiterName": recruiter_name,
                        "companyName": company_name,
                        "jobTitle": job_title,
                        "unreadCount": 0,
                        "messages": [
                            {
                                "direction": "candidate",
                                "text": normalized_text,
                                "timeText": "",
                                "externalMessageId": confirmation_ref,
                                "observedAt": timestamp,
                                "messageFingerprint": fingerprint,
                                "messageOrigin": "platform_confirmed",
                                "actionType": normalized_action_type,
                                "platformConfirmationRef": confirmation_ref,
                            }
                        ],
                    }
                ],
                "activeConversation": None,
            },
            enqueue_replies=False,
        )
        local_conversation_id = self.resolve_conversation_id(
            platform_id=normalized_platform,
            account_scope=normalized_scope,
            platform_conversation_id=normalized_conversation,
        ) or normalized_conversation
        bound = self.bind_conversation_opportunity(
            local_conversation_id,
            opportunity_id,
        )
        return {
            **recorded,
            "conversationId": local_conversation_id,
            "platformConversationId": normalized_conversation,
            "accountScope": normalized_scope,
            "messageFingerprint": fingerprint,
            "opportunityBound": bound
            or any(
                item.get("conversation_id") == local_conversation_id
                and item.get("opportunity_id") == opportunity_id.strip()
                for item in self.list_conversations(limit=1000)
            ),
        }

    @staticmethod
    def _follow_up_plan(row: sqlite3.Row) -> dict[str, object]:
        payload = dict(row)
        evidence = json.loads(str(payload.pop("evidence_refs_json", "[]")))
        payload["evidence_refs"] = evidence if isinstance(evidence, list) else []
        payload["external_write"] = bool(payload.get("external_write", 0))
        return payload

    def list_follow_up_plans(
        self,
        *,
        conversation_id: str = "",
        limit: int = 200,
    ) -> list[dict[str, object]]:
        query = "SELECT * FROM candidate_follow_up_plans"
        parameters: list[object] = []
        if conversation_id.strip():
            query += " WHERE conversation_id = ?"
            parameters.append(conversation_id.strip())
        query += " ORDER BY created_at DESC, follow_up_id DESC LIMIT ?"
        parameters.append(max(1, min(int(limit), 1000)))
        with self._connect() as connection:
            rows = connection.execute(query, parameters).fetchall()
        return [self._follow_up_plan(row) for row in rows]

    def create_follow_up_plan(
        self,
        *,
        conversation_id: str,
        opportunity_id: str,
        sequence_number: int,
        message_text: str,
        new_signal_summary: str,
        evidence_refs: list[str],
        not_before_at: str = "",
    ) -> tuple[dict[str, object], bool]:
        """Create one local-only, state-bound no-reply follow-up plan."""

        normalized_conversation = conversation_id.strip()
        normalized_opportunity = opportunity_id.strip()
        normalized_message = validate_follow_up_message(message_text)
        normalized_signal = " ".join(new_signal_summary.split())[:1000]
        if sequence_number not in {1, 2}:
            raise ValueError("follow-up sequence must be 1 or 2")
        if not all(
            (
                normalized_conversation,
                normalized_opportunity,
                normalized_message,
                normalized_signal,
            )
        ):
            raise ValueError("follow-up plan is missing its exact binding")
        normalized_evidence: list[str] = []
        for raw in evidence_refs:
            value = " ".join(str(raw).split())[:500]
            if value and value not in normalized_evidence:
                normalized_evidence.append(value)
        if not normalized_evidence or len(normalized_evidence) > 20:
            raise ValueError("follow-up requires one to twenty new evidence references")
        normalized_not_before = not_before_at.strip()
        if normalized_not_before and parse_utc_datetime(normalized_not_before) is None:
            raise ValueError("follow-up not-before time must include a timezone")

        action_type = f"follow_up_{sequence_number}"
        message_hash = sha256(normalized_message.encode("utf-8")).hexdigest()
        signal_hash = sha256(
            _canonical_json(
                {"summary": normalized_signal, "evidenceRefs": normalized_evidence}
            ).encode("utf-8")
        ).hexdigest()
        now = _utc_text()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            conversation = connection.execute(
                """
                SELECT * FROM candidate_conversations WHERE conversation_id = ?
                """,
                (normalized_conversation,),
            ).fetchone()
            if conversation is None:
                raise ValueError("follow-up conversation has not been synced locally")
            if str(conversation["opportunity_id"]).strip() != normalized_opportunity:
                raise ValueError("follow-up conversation is not exactly bound to this job")
            messages = connection.execute(
                """
                SELECT rowid AS ingestion_order, * FROM candidate_messages
                WHERE conversation_id = ?
                ORDER BY observed_at ASC, created_at ASC, rowid ASC
                """,
                (normalized_conversation,),
            ).fetchall()
            confirmed_candidates = [
                row
                for row in messages
                if str(row["direction"]) == "candidate"
                and str(row["message_origin"]) == "platform_confirmed"
                and str(row["action_type"]) in {
                    "first_outreach", "follow_up_1", "follow_up_2",
                    "recruiter_reply",
                }
            ]
            if not confirmed_candidates:
                raise ValueError("follow-up requires a platform-confirmed first message")
            anchor = confirmed_candidates[-1]
            confirmed_action_types = {
                str(row["action_type"]) for row in confirmed_candidates
            }
            anchor_action_type = str(anchor["action_type"])
            allowed_anchor_types = (
                {"first_outreach", "recruiter_reply"}
                if sequence_number == 1
                else {"follow_up_1", "recruiter_reply"}
            )
            if anchor_action_type not in allowed_anchor_types:
                raise ValueError("follow-up sequence does not match the latest confirmed action")
            if sequence_number == 1 and "follow_up_1" in confirmed_action_types:
                raise ValueError("the first follow-up was already confirmed on the platform")
            if sequence_number == 2 and "follow_up_1" not in confirmed_action_types:
                raise ValueError("the second follow-up requires a confirmed first follow-up")
            if sequence_number == 2 and "follow_up_2" in confirmed_action_types:
                raise ValueError("the second follow-up was already confirmed on the platform")
            anchor_order = int(anchor["ingestion_order"])
            later_messages = [
                row for row in messages if int(row["ingestion_order"]) > anchor_order
            ]
            if any(str(row["direction"]) == "recruiter" for row in later_messages):
                raise ValueError("recruiter has replied; use the recruiter-reply workflow")
            if any(str(row["direction"]) == "unknown" for row in later_messages):
                raise ValueError("conversation has an unknown-direction message; resync first")
            earlier_recruiter_messages = [
                row
                for row in messages
                if int(row["ingestion_order"]) < anchor_order
                and str(row["direction"]) == "recruiter"
            ]
            if earlier_recruiter_messages and is_explicit_rejection(
                earlier_recruiter_messages[-1]["message_text"]
            ):
                raise ValueError("recruiter explicitly rejected or closed the role")
            if any(
                str(row["direction"]) == "candidate"
                and str(row["message_text"]) == normalized_message
                for row in messages
            ):
                raise ValueError("follow-up must not repeat a previous candidate message")
            anchor_time_text = str(
                anchor["platform_sent_at"] or anchor["observed_at"]
            )
            minimum_time = minimum_follow_up_time(
                anchor_time_text,
                sequence_number,
            )
            if not normalized_not_before:
                normalized_not_before = minimum_time.isoformat()
            else:
                not_before_time = parse_utc_datetime(normalized_not_before)
                if not_before_time is not None:
                    if not_before_time < minimum_time:
                        delay_hours = 36 if sequence_number == 1 else 72
                        raise ValueError(
                            f"follow-up {sequence_number} must wait at least "
                            f"{delay_hours} hours after its anchor"
                        )
            previous_signal = connection.execute(
                """
                SELECT new_signal_fingerprint FROM candidate_follow_up_plans
                WHERE conversation_id = ? AND sequence_number < ?
                ORDER BY sequence_number DESC LIMIT 1
                """,
                (normalized_conversation, sequence_number),
            ).fetchone()
            if previous_signal is not None and str(
                previous_signal["new_signal_fingerprint"]
            ) == signal_hash:
                raise ValueError("follow-up must add a signal distinct from the prior plan")
            conversation_state_hash = sha256(
                _canonical_json(
                    [
                        {
                            "fingerprint": str(row["message_fingerprint"]),
                            "direction": str(row["direction"]),
                            "origin": str(row["message_origin"]),
                            "actionType": str(row["action_type"]),
                        }
                        for row in messages
                    ]
                ).encode("utf-8")
            ).hexdigest()
            idempotency_key = sha256(
                "|".join(
                    (
                        normalized_conversation,
                        str(sequence_number),
                        str(anchor["message_fingerprint"]),
                        conversation_state_hash,
                        message_hash,
                        signal_hash,
                        normalized_not_before,
                    )
                ).encode("utf-8")
            ).hexdigest()
            existing = connection.execute(
                """
                SELECT * FROM candidate_follow_up_plans
                WHERE conversation_id = ? AND sequence_number = ?
                """,
                (normalized_conversation, sequence_number),
            ).fetchone()
            if existing is not None:
                if str(existing["idempotency_key"]) == idempotency_key:
                    return self._follow_up_plan(existing), False
                raise ValueError("a different plan already exists for this follow-up sequence")
            follow_up_id = f"candidate_follow_up_{uuid4().hex}"
            connection.execute(
                """
                INSERT INTO candidate_follow_up_plans(
                    follow_up_id, idempotency_key, conversation_id,
                    opportunity_id, sequence_number, action_type,
                    anchor_message_fingerprint, conversation_state_fingerprint,
                    message_text, message_fingerprint, new_signal_summary,
                    new_signal_fingerprint, evidence_refs_json, not_before_at,
                    status, external_write, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                          'local_draft', 0, ?, ?)
                """,
                (
                    follow_up_id, idempotency_key, normalized_conversation,
                    normalized_opportunity, sequence_number, action_type,
                    str(anchor["message_fingerprint"]), conversation_state_hash,
                    normalized_message, message_hash, normalized_signal,
                    signal_hash, _canonical_json(normalized_evidence),
                    normalized_not_before, now, now,
                ),
            )
            row = connection.execute(
                "SELECT * FROM candidate_follow_up_plans WHERE follow_up_id = ?",
                (follow_up_id,),
            ).fetchone()
        return self._follow_up_plan(row), True

    def cancel_follow_up_plan(self, follow_up_id: str) -> dict[str, object]:
        normalized_id = follow_up_id.strip()
        with self._connect() as connection:
            cursor = connection.execute(
                """
                UPDATE candidate_follow_up_plans
                SET status = 'cancelled', updated_at = ?
                WHERE follow_up_id = ? AND status = 'local_draft'
                """,
                (_utc_text(), normalized_id),
            )
            row = connection.execute(
                "SELECT * FROM candidate_follow_up_plans WHERE follow_up_id = ?",
                (normalized_id,),
            ).fetchone()
        if row is None:
            raise ValueError("follow-up plan does not exist")
        if cursor.rowcount == 0 and str(row["status"]) != "cancelled":
            raise ValueError("follow-up plan cannot be cancelled in its current state")
        return self._follow_up_plan(row)

    def list_conversations(self, limit: int = 100) -> list[dict[str, object]]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT c.*,
                       (
                           SELECT COUNT(*)
                           FROM candidate_messages m
                           WHERE m.conversation_id = c.conversation_id
                       ) AS message_count,
                       (
                           SELECT COUNT(*)
                           FROM candidate_reply_queue q
                           WHERE q.conversation_id = c.conversation_id
                             AND q.status IN (
                                 'needs_draft',
                                 'ready_for_automation',
                                 'needs_user',
                                 'awaiting_external_authorization',
                                 'blocked',
                                 'manual_review',
                                 'reconciliation_pending'
                             )
                       ) AS pending_reply_count
                FROM candidate_conversations c
                ORDER BY c.last_message_at DESC, c.updated_at DESC
                LIMIT ?
                """,
                (max(1, min(int(limit), 1000)),),
            ).fetchall()
        return [dict(row) for row in rows]

    def bind_conversation_opportunity(
        self,
        conversation_id: str,
        opportunity_id: str,
    ) -> bool:
        """Bind an unbound conversation once; never silently rebind it."""

        normalized_conversation = conversation_id.strip()
        normalized_opportunity = opportunity_id.strip()
        if not normalized_conversation or not normalized_opportunity:
            return False
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT opportunity_id
                FROM candidate_conversations
                WHERE conversation_id = ?
                """,
                (normalized_conversation,),
            ).fetchone()
            if row is None or str(row["opportunity_id"]).strip():
                return False
            cursor = connection.execute(
                """
                UPDATE candidate_conversations
                SET opportunity_id = ?, updated_at = ?
                WHERE conversation_id = ? AND opportunity_id = ''
                """,
                (
                    normalized_opportunity,
                    _utc_text(),
                    normalized_conversation,
                ),
            )
        return cursor.rowcount == 1

    def list_conversation_messages(
        self,
        conversation_id: str,
        limit: int = 200,
    ) -> list[dict[str, object]]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                WITH recent AS (
                    SELECT rowid AS ingestion_order, *
                    FROM candidate_messages
                    WHERE conversation_id = ?
                    ORDER BY observed_at DESC, created_at DESC, rowid DESC
                    LIMIT ?
                )
                SELECT *
                FROM recent
                ORDER BY observed_at ASC, created_at ASC, ingestion_order ASC
                """,
                (
                    conversation_id.strip(),
                    max(1, min(int(limit), 1000)),
                ),
            ).fetchall()
        return [dict(row) for row in rows]

    def conversation_reply_activity(
        self,
        conversation_id: str,
    ) -> dict[str, object]:
        """Derive reply state from the complete, stably ordered conversation."""

        normalized_id = conversation_id.strip()
        if not normalized_id:
            return {
                "replyState": "unknown",
                "candidateMessageCount": 0,
                "recruiterMessageCount": 0,
                "replyCount": 0,
                "lastReplyAt": "",
                "lastRecruiterObservedAt": "",
            }
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT rowid AS ingestion_order, *
                FROM candidate_messages
                WHERE conversation_id = ?
                ORDER BY observed_at ASC, created_at ASC, rowid ASC
                """,
                (normalized_id,),
            ).fetchall()

        candidate_seen = False
        candidate_count = 0
        recruiter_count = 0
        reply_count = 0
        unknown_count = 0
        last_reply_at = ""
        last_reply_time: datetime | None = None
        last_recruiter_observed_at = ""
        last_recruiter_observed_time: datetime | None = None
        for row in rows:
            direction = str(row["direction"])
            if direction == "candidate":
                candidate_seen = True
                candidate_count += 1
                continue
            if direction != "recruiter":
                unknown_count += 1
                continue

            recruiter_count += 1
            observed_at = str(row["observed_at"]).strip()
            observed_time = _utc_datetime(observed_at)
            if observed_time is not None and (
                last_recruiter_observed_time is None
                or observed_time >= last_recruiter_observed_time
            ):
                last_recruiter_observed_time = observed_time
                last_recruiter_observed_at = observed_at
            if not candidate_seen:
                continue

            reply_count += 1
            reliable_reply_at = str(row["platform_sent_at"]).strip()
            if not reliable_reply_at and not bool(row["is_baseline"]):
                reliable_reply_at = observed_at
            reliable_reply_time = _utc_datetime(reliable_reply_at)
            if reliable_reply_time is not None and (
                last_reply_time is None or reliable_reply_time >= last_reply_time
            ):
                last_reply_time = reliable_reply_time
                last_reply_at = reliable_reply_at

        if reply_count:
            reply_state = "replied"
        elif candidate_count:
            reply_state = "awaiting_reply"
        elif recruiter_count:
            reply_state = "hr_contacted_first"
        elif unknown_count:
            reply_state = "unknown"
        else:
            reply_state = "unknown"
        return {
            "replyState": reply_state,
            "candidateMessageCount": candidate_count,
            "recruiterMessageCount": recruiter_count,
            "replyCount": reply_count,
            "lastReplyAt": last_reply_at,
            "lastRecruiterObservedAt": last_recruiter_observed_at,
        }

    def list_reply_queue(self, limit: int = 100) -> list[dict[str, object]]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT q.*, c.platform_id, c.recruiter_name,
                       c.account_scope, c.platform_conversation_id,
                       c.identity_fingerprint AS conversation_identity_fingerprint,
                       c.company_name, c.job_title,
                       c.opportunity_id AS conversation_opportunity_id,
                       c.last_message_fingerprint,
                       m.message_text AS trigger_message_text,
                       m.observed_at AS trigger_observed_at
                FROM candidate_reply_queue q
                JOIN candidate_conversations c
                    ON c.conversation_id = q.conversation_id
                JOIN candidate_messages m ON m.message_key = q.trigger_message_key
                ORDER BY q.created_at ASC
                LIMIT ?
                """,
                (max(1, min(int(limit), 1000)),),
            ).fetchall()
        return [dict(row) for row in rows]

    def inbound_attention_summary(self) -> dict[str, object]:
        """Return the durable interrupt signal for unresolved recruiter messages."""

        open_statuses = (
            "needs_draft",
            "ready_for_automation",
            "needs_user",
            "awaiting_external_authorization",
            "blocked",
            "manual_review",
            "executing",
            "reconciliation_pending",
        )
        placeholders = ", ".join("?" for _ in open_statuses)
        with self._connect() as connection:
            rows = connection.execute(
                f"""
                SELECT q.reply_id, q.status, q.risk_level, q.intent, q.priority,
                       q.trigger_message_fingerprint, q.trigger_message_key,
                       c.conversation_id, c.platform_conversation_id,
                       c.platform_id, c.account_scope,
                       c.identity_fingerprint AS conversation_identity_fingerprint,
                       c.opportunity_id,
                       c.recruiter_name, c.company_name, c.job_title,
                       m.message_text, m.observed_at
                FROM candidate_reply_queue q
                JOIN candidate_conversations c
                  ON c.conversation_id = q.conversation_id
                JOIN candidate_messages m ON m.message_key = q.trigger_message_key
                WHERE q.status IN ({placeholders})
                ORDER BY q.priority DESC, m.observed_at DESC, q.created_at DESC
                LIMIT 1000
                """,
                open_statuses,
            ).fetchall()
        items = [dict(row) for row in rows]
        latest = items[0] if items else None
        return {
            "required": bool(items),
            "preemptOutbound": bool(items),
            "openCount": len(items),
            "latest": latest,
            "reason": (
                "存在尚未完成的招聘者入站消息，先处理回复，再继续岗位发现或投递"
                if items
                else "没有待处理的招聘者入站消息"
            ),
        }

    def get_reply(self, reply_id: str) -> dict[str, object] | None:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT q.*, c.platform_id, c.account_scope,
                       c.platform_conversation_id,
                       c.identity_fingerprint AS conversation_identity_fingerprint,
                       c.status AS conversation_status,
                       c.recruiter_name, c.company_name, c.job_title,
                       c.opportunity_id AS conversation_opportunity_id,
                       c.last_message_fingerprint,
                       m.message_text AS trigger_message_text,
                       m.observed_at AS trigger_observed_at
                FROM candidate_reply_queue q
                JOIN candidate_conversations c
                    ON c.conversation_id = q.conversation_id
                JOIN candidate_messages m ON m.message_key = q.trigger_message_key
                WHERE q.reply_id = ?
                """,
                (reply_id.strip(),),
            ).fetchone()
        return dict(row) if row is not None else None

    def get_reply_by_communication_intent(
        self,
        queue_intent_id: str,
    ) -> dict[str, object] | None:
        normalized_id = queue_intent_id.strip()
        if not normalized_id:
            return None
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT reply_id FROM candidate_reply_queue
                WHERE communication_queue_intent_id = ?
                """,
                (normalized_id,),
            ).fetchone()
        return self.get_reply(str(row["reply_id"])) if row is not None else None

    def bridge_approved_communication_reply(
        self,
        *,
        queue_intent_id: str,
        communication_draft_id: str,
        communication_version_id: str,
        approved_content_fingerprint: str,
        conversation_id: str,
        trigger_message_fingerprint: str,
        opportunity_id: str,
        reply_text: str,
    ) -> dict[str, object]:
        """Bind a locally approved draft to its exact durable reply row.

        This transition is deliberately not claimable by the executor. A later,
        current external authorization must move the row to ready_for_automation.
        """

        values = {
            "queue_intent_id": queue_intent_id.strip(),
            "communication_draft_id": communication_draft_id.strip(),
            "communication_version_id": communication_version_id.strip(),
            "approved_content_fingerprint": approved_content_fingerprint.strip(),
            "conversation_id": conversation_id.strip(),
            "trigger_message_fingerprint": trigger_message_fingerprint.strip(),
            "opportunity_id": opportunity_id.strip(),
        }
        if any(not value for value in values.values()):
            raise ValueError("批准草稿桥接缺少精确绑定字段")
        for name in (
            "approved_content_fingerprint",
            "trigger_message_fingerprint",
        ):
            if len(values[name]) != 64:
                raise ValueError("批准草稿桥接指纹无效")
        normalized_text = _message_text(reply_text, maximum=2400)
        if not normalized_text:
            raise ValueError("批准草稿正文不能为空")
        body_hash = sha256(normalized_text.encode("utf-8")).hexdigest()
        now = _utc_text()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                """
                SELECT * FROM candidate_reply_queue
                WHERE communication_queue_intent_id = ?
                """,
                (values["queue_intent_id"],),
            ).fetchone()
            if existing is not None:
                expected = {
                    "communication_draft_id": values["communication_draft_id"],
                    "communication_version_id": values["communication_version_id"],
                    "approved_content_fingerprint": values[
                        "approved_content_fingerprint"
                    ],
                    "approved_body_sha256": body_hash,
                    "conversation_id": values["conversation_id"],
                    "trigger_message_fingerprint": values[
                        "trigger_message_fingerprint"
                    ],
                    "opportunity_id": values["opportunity_id"],
                }
                if any(str(existing[key]) != value for key, value in expected.items()):
                    raise ValueError("同一批准意图已经绑定到不同的回复内容")
                reply_id = str(existing["reply_id"])
            else:
                row = connection.execute(
                    """
                    SELECT q.reply_id, q.status,
                           q.communication_queue_intent_id,
                           c.opportunity_id AS conversation_opportunity_id,
                           c.last_message_fingerprint,
                           m.direction, m.message_text
                    FROM candidate_reply_queue q
                    JOIN candidate_conversations c
                      ON c.conversation_id = q.conversation_id
                    JOIN candidate_messages m ON m.message_key = q.trigger_message_key
                    WHERE q.conversation_id = ?
                      AND q.trigger_message_fingerprint = ?
                    """,
                    (
                        values["conversation_id"],
                        values["trigger_message_fingerprint"],
                    ),
                ).fetchone()
                if row is None:
                    raise ValueError("没有找到与草稿消息精确对应的真实回复队列")
                if str(row["conversation_opportunity_id"]) != values["opportunity_id"]:
                    raise ValueError("真实会话绑定岗位与批准草稿不一致")
                if str(row["last_message_fingerprint"]) != values[
                    "trigger_message_fingerprint"
                ]:
                    raise ValueError("招聘者已发来更新消息，旧草稿不得桥接")
                if str(row["direction"]) != "recruiter":
                    raise ValueError("批准草稿没有绑定招聘者入站消息")
                if str(row["communication_queue_intent_id"]).strip():
                    raise ValueError("真实回复队列已经绑定其他批准意图")
                if str(row["status"]) not in {
                    "needs_draft",
                    "needs_user",
                    "blocked",
                    "ready_for_automation",
                }:
                    raise ValueError("真实回复队列状态不允许桥接批准草稿")
                reply_id = str(row["reply_id"])
                cursor = connection.execute(
                    """
                    UPDATE candidate_reply_queue
                    SET status = 'awaiting_external_authorization',
                        risk_level = 'user_approved',
                        reason = 'approved_draft_awaits_current_external_authorization',
                        reply_text = ?, opportunity_id = ?,
                        communication_queue_intent_id = ?,
                        communication_draft_id = ?,
                        communication_version_id = ?,
                        approved_content_fingerprint = ?,
                        approved_body_sha256 = ?, updated_at = ?
                    WHERE reply_id = ?
                      AND trigger_message_fingerprint = ?
                      AND communication_queue_intent_id = ''
                    """,
                    (
                        normalized_text,
                        values["opportunity_id"],
                        values["queue_intent_id"],
                        values["communication_draft_id"],
                        values["communication_version_id"],
                        values["approved_content_fingerprint"],
                        body_hash,
                        now,
                        reply_id,
                        values["trigger_message_fingerprint"],
                    ),
                )
                if cursor.rowcount != 1:
                    raise ValueError("真实回复队列已变化，请刷新后重新核验")
                self._record_event(
                    connection,
                    "communication_reply_bridged",
                    payload={
                        "replyId": reply_id,
                        "queueIntentId": values["queue_intent_id"],
                        "draftId": values["communication_draft_id"],
                        "versionId": values["communication_version_id"],
                        "externalWrite": False,
                    },
                )
        result = self.get_reply(reply_id)
        if result is None:
            raise RuntimeError("桥接后的真实回复队列无法读取")
        return result

    def authorize_bridged_reply(
        self,
        *,
        reply_id: str,
        queue_intent_id: str,
        expected_content_fingerprint: str,
    ) -> dict[str, object]:
        """Apply a current, exact authorization without performing a send."""

        normalized_reply_id = reply_id.strip()
        normalized_intent_id = queue_intent_id.strip()
        normalized_fingerprint = expected_content_fingerprint.strip()
        now = _utc_text()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                """
                SELECT q.*, c.last_message_fingerprint
                FROM candidate_reply_queue q
                JOIN candidate_conversations c
                  ON c.conversation_id = q.conversation_id
                WHERE q.reply_id = ?
                """,
                (normalized_reply_id,),
            ).fetchone()
            if row is None:
                raise ValueError("HR回复任务不存在")
            if str(row["status"]) != "awaiting_external_authorization":
                raise ValueError("HR回复任务不在等待外部授权状态")
            if str(row["communication_queue_intent_id"]) != normalized_intent_id:
                raise ValueError("外部授权没有绑定精确批准意图")
            if str(row["approved_content_fingerprint"]) != normalized_fingerprint:
                raise ValueError("外部授权正文指纹与批准版本不一致")
            if str(row["last_message_fingerprint"]) != str(
                row["trigger_message_fingerprint"]
            ):
                raise ValueError("招聘者已发来更新消息，旧回复不得授权")
            reply_text = _message_text(row["reply_text"], maximum=2400)
            if sha256(reply_text.encode("utf-8")).hexdigest() != str(
                row["approved_body_sha256"]
            ):
                raise ValueError("待发送正文已变化，必须重新批准")
            cursor = connection.execute(
                """
                UPDATE candidate_reply_queue
                SET status = 'ready_for_automation', updated_at = ?,
                    reason = 'current_external_authorization_verified'
                WHERE reply_id = ?
                  AND status = 'awaiting_external_authorization'
                  AND communication_queue_intent_id = ?
                """,
                (now, normalized_reply_id, normalized_intent_id),
            )
            if cursor.rowcount != 1:
                raise ValueError("HR回复任务授权状态已变化")
            self._record_event(
                connection,
                "communication_reply_authorized",
                payload={
                    "replyId": normalized_reply_id,
                    "queueIntentId": normalized_intent_id,
                    "externalWrite": False,
                },
            )
        result = self.get_reply(normalized_reply_id)
        if result is None:
            raise RuntimeError("授权后的HR回复任务无法读取")
        return result

    @staticmethod
    def _recover_expired_reply_claims(
        connection: sqlite3.Connection,
        now: str,
    ) -> None:
        connection.execute(
            """
            UPDATE candidate_reply_queue
            SET status = 'manual_review', claim_token_hash = '',
                lease_expires_at = '', updated_at = ?,
                reason = 'hr_message_outcome_unknown_after_restart'
            WHERE status = 'executing' AND lease_expires_at <= ?
                AND external_started_at <> ''
            """,
            (now, now),
        )
        connection.execute(
            """
            UPDATE candidate_reply_queue
            SET status = 'ready_for_automation', claim_token_hash = '',
                lease_expires_at = '', updated_at = ?,
                reason = 'recovered_before_external_execution'
            WHERE status = 'executing' AND lease_expires_at <= ?
                AND external_started_at = ''
            """,
            (now, now),
        )

    def claim_next_reply(
        self,
        *,
        lease_seconds: int = 900,
    ) -> tuple[dict[str, object], str] | None:
        now_value = _utc_now()
        now = _utc_text(now_value)
        expiry = _utc_text(
            now_value + timedelta(seconds=max(60, min(lease_seconds, 3600)))
        )
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            self._recover_expired_reply_claims(connection, now)
            row = connection.execute(
                """
                SELECT reply_id FROM candidate_reply_queue
                WHERE status = 'ready_for_automation'
                ORDER BY created_at ASC LIMIT 1
                """
            ).fetchone()
            if row is None:
                return None
            token = secrets.token_urlsafe(48)
            cursor = connection.execute(
                """
                UPDATE candidate_reply_queue
                SET status = 'executing', claim_token_hash = ?,
                    claimed_at = ?, lease_expires_at = ?, updated_at = ?
                WHERE reply_id = ? AND status = 'ready_for_automation'
                """,
                (_token_hash(token), now, expiry, now, row["reply_id"]),
            )
            if cursor.rowcount != 1:
                return None
        claimed = self.get_reply(str(row["reply_id"]))
        if claimed is None:
            raise RuntimeError("已领取的HR回复任务无法读取")
        return claimed, token

    def update_reply_claim(
        self,
        reply_id: str,
        claim_token: str,
        *,
        external_started: bool = False,
        request_path: str = "",
        result_path: str = "",
    ) -> dict[str, object]:
        now = _utc_text()
        with self._connect() as connection:
            cursor = connection.execute(
                """
                UPDATE candidate_reply_queue
                SET external_started_at = CASE
                        WHEN ? = 1 AND external_started_at = '' THEN ?
                        ELSE external_started_at
                    END,
                    request_path = CASE WHEN ? <> '' THEN ? ELSE request_path END,
                    result_path = CASE WHEN ? <> '' THEN ? ELSE result_path END,
                    updated_at = ?
                WHERE reply_id = ? AND status = 'executing'
                    AND claim_token_hash = ?
                """,
                (
                    int(external_started),
                    now,
                    request_path,
                    request_path,
                    result_path,
                    result_path,
                    now,
                    reply_id.strip(),
                    _token_hash(claim_token),
                ),
            )
            if cursor.rowcount != 1:
                raise PermissionError("HR回复任务租约无效或已经过期")
        result = self.get_reply(reply_id)
        if result is None:
            raise ValueError("HR回复任务不存在")
        return result

    def finish_reply_claim(
        self,
        reply_id: str,
        claim_token: str,
        *,
        status: str,
        reason: str,
    ) -> dict[str, object]:
        if status not in {
            "sent",
            "manual_review",
            "superseded",
            "ready_for_automation",
            "reconciliation_pending",
        }:
            raise ValueError("HR回复任务终态无效")
        now = _utc_text()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            cursor = connection.execute(
                """
                UPDATE candidate_reply_queue
                SET status = ?, reason = ?, claim_token_hash = '',
                    lease_expires_at = '', updated_at = ?,
                    sent_at = CASE WHEN ? = 'sent' THEN ? ELSE sent_at END
                WHERE reply_id = ? AND status = 'executing'
                    AND claim_token_hash = ?
                """,
                (
                    status,
                    " ".join(reason.split())[:1000],
                    now,
                    status,
                    now,
                    reply_id.strip(),
                    _token_hash(claim_token),
                ),
            )
            if cursor.rowcount != 1:
                raise PermissionError("HR回复任务租约无效或已被其他进程完成")
            self._record_event(
                connection,
                f"reply_{status}",
                payload={"replyId": reply_id, "reason": reason},
            )
        result = self.get_reply(reply_id)
        if result is None:
            raise ValueError("HR回复任务不存在")
        return result

    def list_reply_reconciliation_pending(
        self,
        limit: int = 100,
    ) -> list[dict[str, object]]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT reply_id FROM candidate_reply_queue
                WHERE status = 'reconciliation_pending'
                ORDER BY updated_at ASC
                LIMIT ?
                """,
                (max(1, min(int(limit), 1000)),),
            ).fetchall()
        values: list[dict[str, object]] = []
        for row in rows:
            item = self.get_reply(str(row["reply_id"]))
            if item is not None:
                values.append(item)
        return values

    def record_reply_reconciliation_failure(
        self,
        reply_id: str,
        error: str,
    ) -> dict[str, object]:
        now = _utc_text()
        with self._connect() as connection:
            cursor = connection.execute(
                """
                UPDATE candidate_reply_queue
                SET reason = ?, updated_at = ?
                WHERE reply_id = ?
                  AND status = 'reconciliation_pending'
                """,
                (
                    " ".join(error.split())[:1000],
                    now,
                    reply_id.strip(),
                ),
            )
            if cursor.rowcount != 1:
                raise ValueError("待对账HR回复不存在或状态已经变化")
            self._record_event(
                connection,
                "reply_reconciliation_failed",
                payload={"replyId": reply_id, "error": error},
            )
        result = self.get_reply(reply_id)
        if result is None:
            raise ValueError("HR回复任务不存在")
        return result

    def resolve_reply_reconciliation(
        self,
        reply_id: str,
        *,
        reason: str,
    ) -> dict[str, object]:
        now = _utc_text()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            cursor = connection.execute(
                """
                UPDATE candidate_reply_queue
                SET status = 'sent', reason = ?, sent_at = ?, updated_at = ?
                WHERE reply_id = ?
                  AND status = 'reconciliation_pending'
                """,
                (
                    " ".join(reason.split())[:1000],
                    now,
                    now,
                    reply_id.strip(),
                ),
            )
            if cursor.rowcount != 1:
                raise ValueError("待对账HR回复不存在或状态已经变化")
            self._record_event(
                connection,
                "reply_reconciliation_completed",
                payload={"replyId": reply_id, "reason": reason},
            )
        result = self.get_reply(reply_id)
        if result is None:
            raise ValueError("HR回复任务不存在")
        return result

    def update_reply(
        self,
        reply_id: str,
        *,
        status: str,
        risk_level: str,
        reason: str,
        reply_text: str = "",
        opportunity_id: str = "",
    ) -> dict[str, object]:
        allowed_statuses = {
            "ready_for_automation",
            "needs_user",
            "blocked",
            "superseded",
            "sent",
            "manual_review",
        }
        if status not in allowed_statuses:
            raise ValueError("候选人回复队列状态无效")
        normalized_text = _message_text(reply_text, maximum=2400)
        if status == "ready_for_automation" and not normalized_text:
            raise ValueError("可自动发送的候选人回复不能为空")
        now = _utc_text()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                "SELECT * FROM candidate_reply_queue WHERE reply_id = ?",
                (reply_id.strip(),),
            ).fetchone()
            if existing is None:
                raise ValueError("候选人回复队列记录不存在")
            if str(existing["communication_queue_intent_id"]).strip():
                if status != "superseded":
                    raise ValueError("已批准沟通版本只能通过精确授权转换执行状态")
                existing_text = _message_text(existing["reply_text"], maximum=2400)
                if normalized_text and normalized_text != existing_text:
                    raise ValueError("已批准沟通版本正文不可直接修改")
                normalized_text = existing_text
                opportunity_id = str(existing["opportunity_id"])
            cursor = connection.execute(
                """
                UPDATE candidate_reply_queue
                SET status = ?, risk_level = ?, reason = ?,
                    reply_text = ?, opportunity_id = ?, updated_at = ?,
                    sent_at = CASE WHEN ? = 'sent' THEN ? ELSE sent_at END
                WHERE reply_id = ?
                """,
                (
                    status,
                    risk_level.strip()[:40],
                    " ".join(reason.split())[:1000],
                    normalized_text,
                    opportunity_id.strip(),
                    now,
                    status,
                    now,
                    reply_id.strip(),
                ),
            )
            if cursor.rowcount != 1:
                raise ValueError("候选人回复队列记录不存在")
            row = connection.execute(
                "SELECT * FROM candidate_reply_queue WHERE reply_id = ?",
                (reply_id.strip(),),
            ).fetchone()
        return dict(row)

    @staticmethod
    def _work_item(row: sqlite3.Row) -> CandidateAutomationWorkItem:
        return CandidateAutomationWorkItem(
            work_item_id=row["work_item_id"],
            opportunity_id=row["opportunity_id"],
            campaign_id=row["campaign_id"],
            dedupe_key=row["dedupe_key"],
            business_key=row["business_key"],
            status=row["status"],
            stage=row["stage"],
            priority=int(row["priority"]),
            attempt_count=int(row["attempt_count"]),
            max_attempts=int(row["max_attempts"]),
            next_attempt_at=row["next_attempt_at"],
            lease_expires_at=row["lease_expires_at"],
            request_path=row["request_path"],
            result_path=row["result_path"],
            last_error=row["last_error"],
            outcome=row["outcome"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            completed_at=row["completed_at"],
        )
