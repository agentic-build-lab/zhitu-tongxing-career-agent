from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import re
import sqlite3

from candidate_platform_plugins import (
    EXECUTION_APPROVAL_REQUIRED_TABLES,
    EXECUTION_APPROVAL_SCHEMA_VERSION,
)

from .candidate_automation_store import (
    CANDIDATE_AUTOMATION_REQUIRED_TABLES,
    CANDIDATE_AUTOMATION_SCHEMA_VERSION,
    RUNTIME_ID,
)
from .sqlite_read_only_connection import (
    open_sqlite_read_only,
    verify_sqlite_read_only_snapshot,
)


_SAFE_IDENTIFIER = re.compile(r"^[A-Za-z0-9_.:@-]{1,256}$")
_LOCAL_PATH = re.compile(
    r"(?i)(?:(?<![a-z0-9])[a-z]:[\\/]|file:/{1,3}|\\\\|/(?:home|users|tmp|private)/)"
)
_PUBLIC_SETTING_KEYS = frozenset(
    {
        "minimumTotalScore",
        "minimumFitScore",
        "maximumBlockingGaps",
        "pollSeconds",
        "projectBrowserInboxMinimumIntervalSeconds",
        "discoveryMinimumIntervalSeconds",
        "discoveryCycleCooldownSeconds",
        "scheduleJitterSeconds",
        "platformSecurityCooldownSeconds",
        "discoveryEnabled",
        "inboxSyncEnabled",
        "projectBrowserInboxPollingEnabled",
        "hrReplyExecutionEnabled",
        "groundedProfessionalRepliesEnabled",
        "executionEnabled",
        "executionMode",
        "masterExternalAutomationEnabled",
        "maximumEnqueuePerTick",
        "bossBrowserVisible",
        "bossActiveBrowserAutomationEnabled",
        "zhilianActiveBrowserAutomationEnabled",
        "automationPlatformScopes",
        "automationActionScopes",
    }
)


def _utc_now_text() -> str:
    return datetime.now(timezone.utc).isoformat()


def _safe_identifier(value: object) -> str:
    normalized = str(value or "").strip()
    return normalized if _SAFE_IDENTIFIER.fullmatch(normalized) else ""


def _redact_text(value: object, maximum: int = 2000) -> str:
    normalized = " ".join(str(value or "").split())[:maximum]
    return "" if _LOCAL_PATH.search(normalized) else normalized


def _database_health(
    state: str,
    *,
    initialized: bool,
    schema_version: int | None,
    expected_schema_version: int,
    integrity_verified: bool = False,
) -> dict[str, object]:
    return {
        "state": state,
        "initialized": initialized,
        "readOnly": True,
        "schemaVersion": schema_version,
        "expectedSchemaVersion": expected_schema_version,
        "schemaCompatible": state == "ready",
        "upgradeRequired": state == "upgrade_required",
        "integrityVerified": integrity_verified,
    }


class CandidateAutomationStatusReader:
    """Read automation and approval diagnostics without any SQLite mutation."""

    def __init__(
        self,
        database_path: Path,
        *,
        execution_approval_database_path: Path | None = None,
    ) -> None:
        self.database_path = Path(database_path)
        self.execution_approval_database_path = (
            Path(execution_approval_database_path)
            if execution_approval_database_path is not None
            else self.database_path.with_name(
                "candidate_execution_approvals.sqlite3"
            )
        )

    @staticmethod
    def _empty_runtime() -> dict[str, object]:
        return {
            "enabled": False,
            "paused": True,
            "ownerActive": False,
            "ownerLeaseExpired": False,
            "ownerLeaseExpiresAt": "",
            "lastHeartbeatAt": "",
            "lastTickAt": "",
            "errorPresent": False,
            "workCounts": {},
            "replyCounts": {},
            "subsystemHealth": {},
        }

    @staticmethod
    def _empty_automation(
        state: str,
        *,
        initialized: bool,
        schema_version: int | None = None,
    ) -> dict[str, object]:
        return {
            "database": _database_health(
                state,
                initialized=initialized,
                schema_version=schema_version,
                expected_schema_version=CANDIDATE_AUTOMATION_SCHEMA_VERSION,
            ),
            "runtime": CandidateAutomationStatusReader._empty_runtime(),
            "settings": {},
            "workItems": [],
            "replyQueue": [],
        }

    @staticmethod
    def _empty_approval(
        state: str,
        *,
        initialized: bool,
        schema_version: int | None = None,
    ) -> dict[str, object]:
        verified_locked = state == "not_initialized"
        return {
            "database": _database_health(
                state,
                initialized=initialized,
                schema_version=schema_version,
                expected_schema_version=EXECUTION_APPROVAL_SCHEMA_VERSION,
            ),
            "externalWriteInterlock": {
                "state": state,
                "globalExternalWritesEnabled": False,
                "globalInterlockState": "locked",
                "verifiedLocked": verified_locked,
                "readOnly": True,
            },
            "automationCampaigns": [],
            "platformAccess": {
                "state": state,
                "safety": {},
                "lease": {"active": False},
                "last24Hours": {
                    "reservationCount": 0,
                    "startedCount": 0,
                    "confirmedExternalWriteCount": 0,
                },
                "recentAccesses": [],
            },
        }

    @staticmethod
    def _schema_state(
        connection: sqlite3.Connection,
        *,
        expected_version: int,
        required_tables: frozenset[str],
    ) -> tuple[str, int]:
        schema_version = int(
            connection.execute("PRAGMA user_version").fetchone()[0]
        )
        if schema_version < expected_version:
            return "upgrade_required", schema_version
        if schema_version > expected_version:
            return "incompatible_schema", schema_version
        table_names = {
            str(row[0])
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        if not required_tables.issubset(table_names):
            return "incomplete_schema", schema_version
        return "ready", schema_version

    @staticmethod
    def _integrity_verified(connection: sqlite3.Connection) -> bool:
        return [
            str(row[0])
            for row in connection.execute("PRAGMA quick_check(1)").fetchall()
        ] == ["ok"]

    @staticmethod
    def _public_settings(encoded: object) -> dict[str, object]:
        payload = json.loads(str(encoded))
        if not isinstance(payload, dict):
            raise ValueError("settings payload must be an object")
        public = {
            key: value
            for key, value in payload.items()
            if key in _PUBLIC_SETTING_KEYS
            and isinstance(value, (bool, int, float))
        }
        raw_platforms = payload.get("automationPlatformScopes")
        if isinstance(raw_platforms, list):
            public["automationPlatformScopes"] = list(
                dict.fromkeys(
                    str(value).strip()
                    for value in raw_platforms
                    if str(value).strip()
                    in {
                        "boss_jobs_candidate",
                        "zhilian_candidate",
                        "zhilian_candidate_part_time",
                    }
                )
            )
        raw_actions = payload.get("automationActionScopes")
        if isinstance(raw_actions, list):
            public["automationActionScopes"] = list(
                dict.fromkeys(
                    str(value).strip()
                    for value in raw_actions
                    if str(value).strip() in {"application", "hr_message"}
                )
            )
        execution_mode = str(payload.get("executionMode", "semi_automatic"))
        public["executionMode"] = (
            execution_mode
            if execution_mode in {"semi_automatic", "full_automatic"}
            else "semi_automatic"
        )
        public["resumeConfigured"] = bool(
            str(payload.get("resumePath", "")).strip()
        )
        return public

    @staticmethod
    def _lease_expired(expires_at: object) -> bool:
        normalized = str(expires_at or "").strip()
        if not normalized:
            return False
        try:
            parsed = datetime.fromisoformat(normalized.replace("Z", "+00:00"))
        except ValueError:
            return True
        if parsed.tzinfo is None:
            return True
        return parsed.astimezone(timezone.utc) <= datetime.now(timezone.utc)

    def _read_automation(
        self,
        *,
        work_limit: int,
        reply_limit: int,
    ) -> dict[str, object]:
        if not self.database_path.is_file():
            return self._empty_automation(
                "not_initialized",
                initialized=False,
            )
        connection: sqlite3.Connection | None = None
        snapshot = None
        try:
            connection, snapshot = open_sqlite_read_only(
                self.database_path,
                timeout=5.0,
            )

            def checked(payload: dict[str, object]) -> dict[str, object]:
                verify_sqlite_read_only_snapshot(
                    self.database_path,
                    snapshot=snapshot,
                )
                return payload

            state, schema_version = self._schema_state(
                connection,
                expected_version=CANDIDATE_AUTOMATION_SCHEMA_VERSION,
                required_tables=CANDIDATE_AUTOMATION_REQUIRED_TABLES,
            )
            if state != "ready":
                return checked(
                    self._empty_automation(
                        state,
                        initialized=True,
                        schema_version=schema_version,
                    )
                )
            if not self._integrity_verified(connection):
                return checked(
                    self._empty_automation(
                        "unhealthy",
                        initialized=True,
                        schema_version=schema_version,
                    )
                )
            runtime_row = connection.execute(
                "SELECT * FROM candidate_automation_runtime WHERE runtime_id = ?",
                (RUNTIME_ID,),
            ).fetchone()
            settings_row = connection.execute(
                "SELECT settings_json FROM candidate_automation_settings "
                "WHERE settings_id = ?",
                (RUNTIME_ID,),
            ).fetchone()
            if runtime_row is None or settings_row is None:
                return checked(
                    self._empty_automation(
                        "incomplete_schema",
                        initialized=True,
                        schema_version=schema_version,
                    )
                )
            work_counts = {
                str(row["status"]): int(row["item_count"])
                for row in connection.execute(
                    "SELECT status, COUNT(*) AS item_count "
                    "FROM candidate_automation_work_items GROUP BY status"
                ).fetchall()
            }
            reply_counts = {
                str(row["status"]): int(row["item_count"])
                for row in connection.execute(
                    "SELECT status, COUNT(*) AS item_count "
                    "FROM candidate_reply_queue GROUP BY status"
                ).fetchall()
            }
            subsystem_health = {
                str(row["subsystem_name"]): {
                    "status": str(row["status"]),
                    "consecutiveFailures": int(row["consecutive_failures"]),
                    "nextAttemptAt": str(row["next_attempt_at"]),
                    "lastSuccessAt": str(row["last_success_at"]),
                    "lastFailureAt": str(row["last_failure_at"]),
                    "errorPresent": bool(str(row["last_error"]).strip()),
                }
                for row in connection.execute(
                    "SELECT * FROM candidate_automation_subsystems "
                    "ORDER BY subsystem_name"
                ).fetchall()
            }
            owner_lease_expired = self._lease_expired(
                runtime_row["owner_lease_expires_at"]
            )
            owner_present = bool(str(runtime_row["owner_id"]).strip())
            runtime = {
                "enabled": bool(runtime_row["enabled"]),
                "paused": bool(runtime_row["paused"]),
                "ownerActive": bool(owner_present and not owner_lease_expired),
                "ownerLeaseExpired": bool(
                    owner_present and owner_lease_expired
                ),
                "ownerLeaseExpiresAt": str(
                    runtime_row["owner_lease_expires_at"]
                ),
                "lastHeartbeatAt": str(runtime_row["last_heartbeat_at"]),
                "lastTickAt": str(runtime_row["last_tick_at"]),
                "errorPresent": bool(str(runtime_row["last_error"]).strip()),
                "workCounts": work_counts,
                "replyCounts": reply_counts,
                "subsystemHealth": subsystem_health,
            }
            work_rows = connection.execute(
                """
                SELECT work_item_id, opportunity_id, campaign_id, status, stage,
                       priority, attempt_count, max_attempts, next_attempt_at,
                       lease_expires_at, outcome, created_at, updated_at,
                       completed_at
                FROM candidate_automation_work_items
                ORDER BY created_at DESC LIMIT ?
                """,
                (max(1, min(int(work_limit), 1000)),),
            ).fetchall()
            work_items = [
                {
                    "workItemId": _safe_identifier(row["work_item_id"]),
                    "opportunityId": _safe_identifier(row["opportunity_id"]),
                    "campaignId": _safe_identifier(row["campaign_id"]),
                    "status": str(row["status"]),
                    "stage": str(row["stage"]),
                    "priority": int(row["priority"]),
                    "attemptCount": int(row["attempt_count"]),
                    "maxAttempts": int(row["max_attempts"]),
                    "nextAttemptAt": str(row["next_attempt_at"]),
                    "leaseExpiresAt": str(row["lease_expires_at"]),
                    "outcomePresent": bool(str(row["outcome"]).strip()),
                    "createdAt": str(row["created_at"]),
                    "updatedAt": str(row["updated_at"]),
                    "completedAt": str(row["completed_at"]),
                }
                for row in work_rows
            ]
            reply_rows = connection.execute(
                """
                SELECT reply_id, conversation_id, opportunity_id, status,
                       risk_level, lease_expires_at, created_at, updated_at,
                       sent_at
                FROM candidate_reply_queue
                ORDER BY created_at ASC LIMIT ?
                """,
                (max(1, min(int(reply_limit), 1000)),),
            ).fetchall()
            reply_queue = [
                {
                    "replyId": _safe_identifier(row["reply_id"]),
                    "conversationId": _safe_identifier(row["conversation_id"]),
                    "opportunityId": _safe_identifier(row["opportunity_id"]),
                    "status": str(row["status"]),
                    "riskLevel": str(row["risk_level"]),
                    "leaseExpiresAt": str(row["lease_expires_at"]),
                    "createdAt": str(row["created_at"]),
                    "updatedAt": str(row["updated_at"]),
                    "sentAt": str(row["sent_at"]),
                }
                for row in reply_rows
            ]
            return checked({
                "database": _database_health(
                    "ready",
                    initialized=True,
                    schema_version=schema_version,
                    expected_schema_version=(
                        CANDIDATE_AUTOMATION_SCHEMA_VERSION
                    ),
                    integrity_verified=True,
                ),
                "runtime": runtime,
                "settings": self._public_settings(
                    settings_row["settings_json"]
                ),
                "workItems": work_items,
                "replyQueue": reply_queue,
            })
        except (OSError, sqlite3.Error, TypeError, ValueError, json.JSONDecodeError):
            return self._empty_automation(
                "unavailable",
                initialized=True,
            )
        finally:
            if connection is not None:
                connection.close()

    def _read_approval(self) -> dict[str, object]:
        path = self.execution_approval_database_path
        if not path.is_file():
            return self._empty_approval(
                "not_initialized",
                initialized=False,
            )
        connection: sqlite3.Connection | None = None
        snapshot = None
        try:
            connection, snapshot = open_sqlite_read_only(
                path,
                timeout=5.0,
            )

            def checked(payload: dict[str, object]) -> dict[str, object]:
                verify_sqlite_read_only_snapshot(
                    path,
                    snapshot=snapshot,
                )
                return payload

            state, schema_version = self._schema_state(
                connection,
                expected_version=EXECUTION_APPROVAL_SCHEMA_VERSION,
                required_tables=EXECUTION_APPROVAL_REQUIRED_TABLES,
            )
            if state != "ready":
                return checked(
                    self._empty_approval(
                        state,
                        initialized=True,
                        schema_version=schema_version,
                    )
                )
            if not self._integrity_verified(connection):
                return checked(
                    self._empty_approval(
                        "unhealthy",
                        initialized=True,
                        schema_version=schema_version,
                    )
                )
            control_row = connection.execute(
                "SELECT global_external_writes_enabled FROM execution_controls "
                "WHERE control_id = 'candidate_external_writes'"
            ).fetchone()
            if control_row is None:
                return checked(
                    self._empty_approval(
                        "incomplete_schema",
                        initialized=True,
                        schema_version=schema_version,
                    )
                )
            enabled = bool(control_row["global_external_writes_enabled"])
            now = _utc_now_text()
            campaign_rows = connection.execute(
                "SELECT * FROM application_automation_campaigns "
                "ORDER BY created_at DESC"
            ).fetchall()
            campaigns: list[dict[str, object]] = []
            for row in campaign_rows:
                stored_status = str(row["status"])
                effective_status = (
                    "expired"
                    if stored_status == "active"
                    and str(row["expires_at"]) <= now
                    else stored_status
                )
                terms = json.loads(str(row["job_title_terms_json"]))
                campaigns.append(
                    {
                        "campaignId": _safe_identifier(row["campaign_id"]),
                        "pluginName": _safe_identifier(row["plugin_name"]),
                        "allowedDomain": str(row["allowed_domain"]),
                        "jobTitleTermCount": (
                            len(terms) if isinstance(terms, list) else 0
                        ),
                        "wildcardScope": bool(
                            isinstance(terms, list) and "*" in terms
                        ),
                        "expiresAt": str(row["expires_at"]),
                        "maxApplications": int(row["max_applications"]),
                        "maxHrMessages": int(row["max_hr_messages"]),
                        "reservedApplications": int(
                            row["reserved_applications"]
                        ),
                        "reservedHrMessages": int(row["reserved_hr_messages"]),
                        "status": effective_status,
                        "createdAt": str(row["created_at"]),
                        "updatedAt": str(row["updated_at"]),
                    }
                )
            table_names = {
                str(row["name"])
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                ).fetchall()
            }
            platform_access: dict[str, object] = {
                "state": "not_initialized",
                "safety": {},
                "lease": {"active": False},
                "last24Hours": {
                    "reservationCount": 0,
                    "startedCount": 0,
                    "confirmedExternalWriteCount": 0,
                },
                "recentAccesses": [],
            }
            if {
                "platform_safety_states",
                "platform_network_leases",
                "platform_access_ledger",
            }.issubset(table_names):
                safety_row = connection.execute(
                    "SELECT * FROM platform_safety_states WHERE platform_id = 'boss_jobs'"
                ).fetchone()
                lease_row = connection.execute(
                    "SELECT * FROM platform_network_leases WHERE platform_id = 'boss_jobs'"
                ).fetchone()
                access_rows = connection.execute(
                    """
                    SELECT access_id, entry_point, operation_kind, status,
                        result_category, external_write_intent,
                        external_write_confirmed, requested_at, started_at,
                        completed_at, evidence_summary
                    FROM platform_access_ledger
                    WHERE platform_id = 'boss_jobs'
                    ORDER BY requested_at DESC LIMIT 30
                    """
                ).fetchall()
                cutoff = (
                    datetime.now(timezone.utc) - timedelta(hours=24)
                ).isoformat()
                access_counts = connection.execute(
                    """
                    SELECT COUNT(*) AS total,
                        SUM(CASE WHEN started_at <> '' THEN 1 ELSE 0 END) AS started,
                        SUM(CASE WHEN external_write_confirmed = 1 THEN 1 ELSE 0 END)
                            AS confirmed
                    FROM platform_access_ledger
                    WHERE platform_id = 'boss_jobs' AND requested_at >= ?
                    """,
                    (cutoff,),
                ).fetchone()
                platform_access = {
                    "state": "ready",
                    "safety": (
                        {
                            "state": str(safety_row["state"]),
                            "reasonCode": str(safety_row["reason_code"]),
                            "reasonDetail": _redact_text(safety_row["reason_detail"]),
                            "evidenceSummary": _redact_text(
                                safety_row["evidence_summary"]
                            ),
                            "releaseCondition": _redact_text(
                                safety_row["release_condition"]
                            ),
                            "cooldownUntil": str(safety_row["cooldown_until"]),
                            "ownerVerifiedAt": str(safety_row["owner_verified_at"]),
                            "reopenedAt": str(safety_row["reopened_at"]),
                        }
                        if safety_row is not None
                        else {}
                    ),
                    "lease": {
                        "active": bool(
                            lease_row is not None
                            and str(lease_row["expires_at"]) > now
                        ),
                        "entryPoint": (
                            _safe_identifier(lease_row["entry_point"])
                            if lease_row is not None
                            else ""
                        ),
                        "operationKind": (
                            _safe_identifier(lease_row["operation_kind"])
                            if lease_row is not None
                            else ""
                        ),
                        "expiresAt": (
                            str(lease_row["expires_at"])
                            if lease_row is not None
                            else ""
                        ),
                    },
                    "last24Hours": {
                        "reservationCount": int(access_counts["total"] or 0),
                        "startedCount": int(access_counts["started"] or 0),
                        "confirmedExternalWriteCount": int(
                            access_counts["confirmed"] or 0
                        ),
                    },
                    "recentAccesses": [
                        {
                            "accessId": _safe_identifier(row["access_id"]),
                            "entryPoint": _safe_identifier(row["entry_point"]),
                            "operationKind": _safe_identifier(row["operation_kind"]),
                            "status": _safe_identifier(row["status"]),
                            "resultCategory": _safe_identifier(row["result_category"]),
                            "externalWriteIntent": bool(row["external_write_intent"]),
                            "externalWriteConfirmed": bool(
                                row["external_write_confirmed"]
                            ),
                            "requestedAt": str(row["requested_at"]),
                            "startedAt": str(row["started_at"]),
                            "completedAt": str(row["completed_at"]),
                            "evidenceSummary": _redact_text(row["evidence_summary"]),
                        }
                        for row in access_rows
                    ],
                }
            return checked({
                "database": _database_health(
                    "ready",
                    initialized=True,
                    schema_version=schema_version,
                    expected_schema_version=EXECUTION_APPROVAL_SCHEMA_VERSION,
                    integrity_verified=True,
                ),
                "externalWriteInterlock": {
                    "state": "ready",
                    "globalExternalWritesEnabled": enabled,
                    "globalInterlockState": (
                        "unlocked" if enabled else "locked"
                    ),
                    "verifiedLocked": not enabled,
                    "readOnly": True,
                },
                "automationCampaigns": campaigns,
                "platformAccess": platform_access,
            })
        except (OSError, sqlite3.Error, TypeError, ValueError, json.JSONDecodeError):
            return self._empty_approval(
                "unavailable",
                initialized=True,
            )
        finally:
            if connection is not None:
                connection.close()

    def status(
        self,
        *,
        work_limit: int = 30,
        reply_limit: int = 30,
    ) -> dict[str, object]:
        automation = self._read_automation(
            work_limit=work_limit,
            reply_limit=reply_limit,
        )
        approval = self._read_approval()
        return {
            **automation,
            "executionApprovalDatabase": approval["database"],
            "externalWriteInterlock": approval["externalWriteInterlock"],
            "automationCampaigns": approval["automationCampaigns"],
            "platformAccess": approval["platformAccess"],
        }


def read_automation_master_switch_status(
    career_database_path: Path,
) -> dict[str, object]:
    """Project the sole external-automation switch without mutating SQLite."""

    automation = CandidateAutomationStatusReader(
        Path(career_database_path).with_name("candidate_automation.sqlite3"),
        execution_approval_database_path=Path(career_database_path).with_name(
            "candidate_execution_approvals.sqlite3"
        ),
    ).status(work_limit=1, reply_limit=1)
    settings = dict(automation.get("settings", {}))
    runtime = dict(automation.get("runtime", {}))
    interlock = dict(automation.get("externalWriteInterlock", {}))
    platform_access = dict(automation.get("platformAccess", {}))
    safety = dict(platform_access.get("safety", {}))
    raw_platforms = settings.get("automationPlatformScopes")
    raw_actions = settings.get("automationActionScopes")
    platforms = list(
        dict.fromkeys(
            str(value).strip()
            for value in (
                raw_platforms
                if isinstance(raw_platforms, list)
                else ["boss_jobs_candidate"]
            )
            if str(value).strip()
        )
    )
    actions = list(
        dict.fromkeys(
            str(value).strip()
            for value in (
                raw_actions
                if isinstance(raw_actions, list)
                else ["application", "hr_message"]
            )
            if str(value).strip()
        )
    )
    active_campaign_plugins = {
        str(item.get("pluginName", ""))
        for item in automation.get("automationCampaigns", [])
        if isinstance(item, dict)
        and item.get("status") == "active"
        and item.get("wildcardScope") is True
    }
    zhilian_platforms = {"zhilian_candidate", "zhilian_candidate_part_time"}
    expected_campaign_plugins = {
        "zhilian_candidate" if platform in zhilian_platforms else platform
        for platform in platforms
    }
    active_campaign = bool(
        platforms and expected_campaign_plugins <= active_campaign_plugins
    )
    boss_enabled = "boss_jobs_candidate" in platforms
    zhilian_enabled = bool(set(platforms) & zhilian_platforms)
    messages_enabled = "hr_message" in actions
    selected_channels_enabled = bool(
        (not boss_enabled or settings.get("bossActiveBrowserAutomationEnabled") is True)
        and (
            not zhilian_enabled
            or settings.get("zhilianActiveBrowserAutomationEnabled") is True
        )
    )
    enabled = bool(
        settings.get("masterExternalAutomationEnabled") is True
        and settings.get("executionMode") == "full_automatic"
        and settings.get("executionEnabled") is True
        and (settings.get("hrReplyExecutionEnabled") is True) == messages_enabled
        and selected_channels_enabled
        and interlock.get("globalExternalWritesEnabled") is True
        and active_campaign
    )
    effective = bool(
        enabled
        and runtime.get("enabled") is True
        and runtime.get("paused") is not True
        and (
            not boss_enabled
            or safety.get("state") in {"healthy", "ready"}
        )
    )
    read_only_discovery_enabled = bool(
        settings.get("discoveryEnabled") is True
        and (
            (
                boss_enabled
                and settings.get("bossActiveBrowserAutomationEnabled") is True
            )
            or (
                zhilian_enabled
                and settings.get("zhilianActiveBrowserAutomationEnabled") is True
            )
        )
    )
    blockers: list[str] = []
    if not enabled:
        blockers.append("master_switch_off")
    if (
        enabled
        and boss_enabled
        and safety.get("state") not in {"healthy", "ready"}
    ):
        blockers.append("platform_safety_check_required")
    if enabled and runtime.get("paused") is True:
        blockers.append("runtime_paused")
    return {
        "enabled": enabled,
        "effective": effective,
        "mode": (
            "apply_only"
            if enabled and not messages_enabled
            else "automatic_outreach"
            if enabled
            else "read_only"
        ),
        "readOnlyWhenOff": True,
        "platformScopes": platforms,
        "actionScopes": actions,
        "automaticJobDiscoveryEnabled": read_only_discovery_enabled,
        "automaticApplicationsEnabled": bool(enabled and "application" in actions),
        "automaticMessagesEnabled": bool(enabled and messages_enabled),
        "serialExecution": True,
        "blockers": blockers,
        "networkAccessPerformed": False,
        "externalWritePerformed": False,
    }
