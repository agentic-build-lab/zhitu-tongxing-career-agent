"""Persistent platform safety state, network lease, and access audit ledger.

The store intentionally lives beside the execution-approval database so the
desktop application, Web service, and isolated executor all share one safety
boundary.  It does not automate a recruitment platform.  It only decides
whether a caller may start one already-authorized network session and records
the outcome.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path
import json
import secrets
import sqlite3


BOSS_PLATFORM_ID = "boss_jobs"
BOSS_OWNER_VERIFIED_CONFIRMATION = "确认已在BOSS官方客户端完成人工检查"
BOSS_REOPEN_CONFIRMATION = "确认仅重新开放系统安全门"
ORPHANED_READ_ACCESS_RECOVERY_CONFIRMATION = (
    "确认原只读平台进程已经停止"
)
PLATFORM_SAFETY_STATES = frozenset(
    {"healthy", "cooldown", "manual_action_required", "owner_verified", "ready"}
)
PLATFORM_ACCESS_TERMINAL_STATES = frozenset(
    {"blocked", "completed", "failed", "unknown_outcome", "cancelled"}
)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _utc_text(value: datetime | None = None) -> str:
    return (value or _utc_now()).astimezone(timezone.utc).isoformat()


def _parse_utc(value: object) -> datetime | None:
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


def _token_hash(value: str) -> str:
    return sha256(value.encode("utf-8")).hexdigest()


class PlatformAccessBlocked(RuntimeError):
    """Raised before networking when the persistent safety gate is closed."""

    def __init__(self, reason_code: str, message: str, *, access_id: str = "") -> None:
        super().__init__(message)
        self.reason_code = reason_code
        self.access_id = access_id


class PlatformNetworkLeaseBusy(PlatformAccessBlocked):
    """Raised when another process owns the one platform network lease."""


@dataclass(frozen=True, slots=True)
class PlatformAccessGrant:
    access_id: str
    platform_id: str
    entry_point: str
    operation_kind: str
    lease_id: str
    lease_token: str
    expires_at: str
    external_write_intent: bool


class PlatformAccessControlStore:
    """Additive SQLite safety schema shared by every platform-facing process."""

    def __init__(self, database_path: Path) -> None:
        self.database_path = Path(database_path)
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database_path, timeout=10)
        connection.row_factory = sqlite3.Row
        return connection

    def _initialize(self) -> None:
        now = _utc_text()
        with self._connect() as connection:
            connection.executescript(
                """
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS platform_safety_states (
                    platform_id TEXT PRIMARY KEY,
                    state TEXT NOT NULL,
                    reason_code TEXT NOT NULL DEFAULT '',
                    reason_detail TEXT NOT NULL DEFAULT '',
                    evidence_summary TEXT NOT NULL DEFAULT '',
                    release_condition TEXT NOT NULL DEFAULT '',
                    cooldown_until TEXT NOT NULL DEFAULT '',
                    owner_verified_at TEXT NOT NULL DEFAULT '',
                    reopened_at TEXT NOT NULL DEFAULT '',
                    last_transition_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS platform_network_leases (
                    platform_id TEXT PRIMARY KEY,
                    lease_id TEXT NOT NULL,
                    lease_token_hash TEXT NOT NULL,
                    access_id TEXT NOT NULL,
                    owner_id TEXT NOT NULL,
                    entry_point TEXT NOT NULL,
                    operation_kind TEXT NOT NULL,
                    acquired_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS platform_access_ledger (
                    access_id TEXT PRIMARY KEY,
                    platform_id TEXT NOT NULL,
                    entry_point TEXT NOT NULL,
                    operation_kind TEXT NOT NULL,
                    target_kind TEXT NOT NULL DEFAULT '',
                    request_fingerprint TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL,
                    result_category TEXT NOT NULL DEFAULT '',
                    result_detail TEXT NOT NULL DEFAULT '',
                    safety_state TEXT NOT NULL DEFAULT '',
                    lease_id TEXT NOT NULL DEFAULT '',
                    external_write_intent INTEGER NOT NULL DEFAULT 0,
                    external_write_confirmed INTEGER NOT NULL DEFAULT 0,
                    platform_confirmation_ref TEXT NOT NULL DEFAULT '',
                    requested_at TEXT NOT NULL,
                    started_at TEXT NOT NULL DEFAULT '',
                    completed_at TEXT NOT NULL DEFAULT '',
                    evidence_summary TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS platform_access_recent_idx
                    ON platform_access_ledger(platform_id, requested_at DESC);
                CREATE INDEX IF NOT EXISTS platform_access_idempotency_idx
                    ON platform_access_ledger(
                        platform_id, request_fingerprint, external_write_intent
                    );
                """
            )
            # New installations and upgrades fail closed.  A prior subsystem
            # timer is never interpreted as proof that the account recovered.
            connection.execute(
                """
                INSERT OR IGNORE INTO platform_safety_states(
                    platform_id, state, reason_code, reason_detail,
                    evidence_summary, release_condition,
                    last_transition_at, updated_at
                ) VALUES (?, 'manual_action_required',
                    'initial_owner_review_required',
                    '主动平台通道尚未经过账号所有者确认和系统重新开放',
                    '安全状态表首次建立；未把历史退避计时视为恢复证据',
                    '先在官方客户端人工确认，再单独重新开放系统安全门',
                    ?, ?)
                """,
                (BOSS_PLATFORM_ID, now, now),
            )
            self._recover_expired_lease(connection, BOSS_PLATFORM_ID, now)

    @staticmethod
    def _safety_payload(row: sqlite3.Row) -> dict[str, object]:
        return {
            "platformId": str(row["platform_id"]),
            "state": str(row["state"]),
            "reasonCode": str(row["reason_code"]),
            "reasonDetail": str(row["reason_detail"]),
            "evidenceSummary": str(row["evidence_summary"]),
            "releaseCondition": str(row["release_condition"]),
            "cooldownUntil": str(row["cooldown_until"]),
            "ownerVerifiedAt": str(row["owner_verified_at"]),
            "reopenedAt": str(row["reopened_at"]),
            "lastTransitionAt": str(row["last_transition_at"]),
            "updatedAt": str(row["updated_at"]),
            "networkAllowed": str(row["state"]) in {"healthy", "ready"},
        }

    def safety_status(self, platform_id: str = BOSS_PLATFORM_ID) -> dict[str, object]:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM platform_safety_states WHERE platform_id = ?",
                (platform_id.strip().casefold(),),
            ).fetchone()
        if row is None:
            raise RuntimeError("platform safety state is not initialized")
        return self._safety_payload(row)

    def _transition(
        self,
        platform_id: str,
        *,
        state: str,
        reason_code: str,
        reason_detail: str,
        evidence_summary: str,
        release_condition: str,
        cooldown_until: str = "",
        owner_verified_at: str | None = None,
        reopened_at: str | None = None,
    ) -> dict[str, object]:
        normalized_state = state.strip().casefold()
        if normalized_state not in PLATFORM_SAFETY_STATES:
            raise ValueError("invalid platform safety state")
        now = _utc_text()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM platform_safety_states WHERE platform_id = ?",
                (platform_id,),
            ).fetchone()
            if row is None:
                raise RuntimeError("platform safety state is not initialized")
            next_owner_verified_at = (
                str(row["owner_verified_at"])
                if owner_verified_at is None
                else owner_verified_at
            )
            next_reopened_at = (
                str(row["reopened_at"])
                if reopened_at is None
                else reopened_at
            )
            connection.execute(
                """
                UPDATE platform_safety_states
                SET state = ?, reason_code = ?, reason_detail = ?,
                    evidence_summary = ?, release_condition = ?,
                    cooldown_until = ?, owner_verified_at = ?, reopened_at = ?,
                    last_transition_at = ?, updated_at = ?
                WHERE platform_id = ?
                """,
                (
                    normalized_state,
                    reason_code.strip()[:120],
                    " ".join(reason_detail.split())[:2000],
                    " ".join(evidence_summary.split())[:2000],
                    " ".join(release_condition.split())[:1000],
                    cooldown_until.strip()[:80],
                    next_owner_verified_at,
                    next_reopened_at,
                    now,
                    now,
                    platform_id,
                ),
            )
        return self.safety_status(platform_id)

    def require_manual_action(
        self,
        *,
        platform_id: str = BOSS_PLATFORM_ID,
        reason_code: str,
        reason_detail: str,
        evidence_summary: str = "",
    ) -> dict[str, object]:
        return self._transition(
            platform_id,
            state="manual_action_required",
            reason_code=reason_code or "platform_security_response",
            reason_detail=reason_detail,
            evidence_summary=evidence_summary,
            release_condition=(
                "账号所有者先在官方客户端确认恢复；系统安全门随后由独立操作重新开放"
            ),
            owner_verified_at="",
            reopened_at="",
        )

    def enter_cooldown(
        self,
        *,
        platform_id: str = BOSS_PLATFORM_ID,
        reason_code: str,
        reason_detail: str,
        cooldown_seconds: int,
        evidence_summary: str = "",
    ) -> dict[str, object]:
        until = _utc_text(
            _utc_now() + timedelta(seconds=max(1, min(int(cooldown_seconds), 86400)))
        )
        return self._transition(
            platform_id,
            state="cooldown",
            reason_code=reason_code or "platform_transient_failure",
            reason_detail=reason_detail,
            evidence_summary=evidence_summary,
            release_condition=(
                "冷却计时仅供解释；不会自动恢复网络访问，需人工检查后进入所有者确认流程"
            ),
            cooldown_until=until,
            owner_verified_at="",
            reopened_at="",
        )

    def record_recoverable_local_failure(
        self,
        *,
        platform_id: str = BOSS_PLATFORM_ID,
        reason_code: str,
        reason_detail: str,
        evidence_summary: str = "",
    ) -> dict[str, object]:
        """Keep the gate ready after a proven local, pre-write failure.

        The failed access remains terminal in the ledger and cannot be retried.
        A later, separately authorized operation can start without falsely
        recording an account-owner platform-security check.
        """
        return self._transition(
            platform_id,
            state="ready",
            reason_code=reason_code or "recoverable_local_failure",
            reason_detail=reason_detail,
            evidence_summary=evidence_summary,
            release_condition=(
                "same access is terminal and cannot retry; a new explicit operation "
                "may use the platform gate"
            ),
            cooldown_until="",
            owner_verified_at="",
            reopened_at="",
        )

    def mark_owner_verified(
        self,
        *,
        confirmation: str,
        note: str,
        platform_id: str = BOSS_PLATFORM_ID,
    ) -> dict[str, object]:
        if confirmation.strip() != BOSS_OWNER_VERIFIED_CONFIRMATION:
            raise ValueError("owner verification confirmation phrase does not match")
        current = self.safety_status(platform_id)
        if current["state"] not in {"manual_action_required", "cooldown"}:
            raise ValueError("platform is not waiting for owner verification")
        now = _utc_text()
        return self._transition(
            platform_id,
            state="owner_verified",
            reason_code="owner_verified_official_client",
            reason_detail=note or "账号所有者已在官方客户端完成人工检查",
            evidence_summary=(
                "该状态只记录所有者声明，不代表系统已联网验证，也不会自动开放主动通道"
            ),
            release_condition="由独立操作重新开放系统安全门；主动自动化总开关仍需单独配置",
            owner_verified_at=now,
            reopened_at="",
        )

    def reopen_after_owner_verification(
        self,
        *,
        confirmation: str,
        note: str,
        platform_id: str = BOSS_PLATFORM_ID,
    ) -> dict[str, object]:
        if confirmation.strip() != BOSS_REOPEN_CONFIRMATION:
            raise ValueError("platform reopen confirmation phrase does not match")
        current = self.safety_status(platform_id)
        if current["state"] != "owner_verified":
            raise ValueError("owner verification must be recorded before reopening")
        now = _utc_text()
        return self._transition(
            platform_id,
            state="ready",
            reason_code="system_gate_reopened",
            reason_detail=note or "系统安全门已在所有者确认后单独重新开放",
            evidence_summary=(
                "重新开放安全门不修改主动浏览器开关、不解除运行时暂停、也不执行平台访问"
            ),
            release_condition="无",
            owner_verified_at=str(current["ownerVerifiedAt"]),
            reopened_at=now,
        )

    @staticmethod
    def _recover_expired_lease(
        connection: sqlite3.Connection,
        platform_id: str,
        now: str,
    ) -> None:
        row = connection.execute(
            "SELECT * FROM platform_network_leases WHERE platform_id = ?",
            (platform_id,),
        ).fetchone()
        if row is None or str(row["expires_at"]) > now:
            return
        access_id = str(row["access_id"])
        connection.execute(
            """
            UPDATE platform_access_ledger
            SET status = CASE
                    WHEN external_write_intent = 1 THEN 'unknown_outcome'
                    ELSE 'failed'
                END,
                result_category = CASE
                    WHEN external_write_intent = 1 THEN 'process_lost_unknown_outcome'
                    ELSE 'expired_network_lease'
                END,
                result_detail = '跨进程网络租约过期；外部写入意图不得自动重试',
                completed_at = ?, updated_at = ?
            WHERE access_id = ? AND status IN ('reserved', 'started')
            """,
            (now, now, access_id),
        )
        connection.execute(
            "DELETE FROM platform_network_leases WHERE platform_id = ?",
            (platform_id,),
        )

    @staticmethod
    def _insert_blocked(
        connection: sqlite3.Connection,
        *,
        access_id: str,
        platform_id: str,
        entry_point: str,
        operation_kind: str,
        target_kind: str,
        request_fingerprint: str,
        result_category: str,
        result_detail: str,
        safety_state: str,
        external_write_intent: bool,
        now: str,
    ) -> None:
        connection.execute(
            """
            INSERT INTO platform_access_ledger(
                access_id, platform_id, entry_point, operation_kind,
                target_kind, request_fingerprint, status,
                result_category, result_detail, safety_state,
                external_write_intent, requested_at, completed_at,
                created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, 'blocked', ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                access_id,
                platform_id,
                entry_point,
                operation_kind,
                target_kind,
                request_fingerprint,
                result_category,
                result_detail,
                safety_state,
                int(external_write_intent),
                now,
                now,
                now,
                now,
            ),
        )

    def reserve_access(
        self,
        *,
        platform_id: str = BOSS_PLATFORM_ID,
        entry_point: str,
        operation_kind: str,
        owner_id: str,
        target_kind: str = "",
        request_fingerprint: str = "",
        external_write_intent: bool = False,
        lease_seconds: int = 20 * 60,
        allow_owner_verification_recovery: bool = False,
    ) -> PlatformAccessGrant:
        platform = platform_id.strip().casefold()
        entry = entry_point.strip()[:160]
        operation = operation_kind.strip()[:120]
        owner = owner_id.strip()[:200]
        fingerprint = request_fingerprint.strip().casefold()[:128]
        if not platform or not entry or not operation or not owner:
            raise ValueError("platform access reservation is incomplete")
        now_value = _utc_now()
        now = _utc_text(now_value)
        access_id = secrets.token_hex(24)
        lease_id = secrets.token_hex(24)
        lease_token = secrets.token_urlsafe(48)
        expires_at = _utc_text(
            now_value + timedelta(seconds=max(30, min(int(lease_seconds), 24 * 60 * 60)))
        )
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            self._recover_expired_lease(connection, platform, now)
            state_row = connection.execute(
                "SELECT * FROM platform_safety_states WHERE platform_id = ?",
                (platform,),
            ).fetchone()
            if state_row is None:
                raise RuntimeError("platform safety state is not initialized")
            safety_state = str(state_row["state"])
            owner_verification_recovery = bool(
                allow_owner_verification_recovery
                and platform == BOSS_PLATFORM_ID
                and entry == "candidate_web:owner_login_window"
                and operation == "owner_verification_window"
                and external_write_intent is False
                and safety_state == "manual_action_required"
                and str(state_row["reason_code"])
                in {
                    "captcha",
                    "security_verification",
                    "login_required",
                    "user_observed_reload_loop",
                    "existing_unknown_outcome_requires_reconciliation",
                }
            )
            if (
                safety_state not in {"healthy", "ready"}
                and not owner_verification_recovery
            ):
                detail = (
                    f"平台安全状态为{safety_state}；计时到期不会自动重新开放"
                )
                self._insert_blocked(
                    connection,
                    access_id=access_id,
                    platform_id=platform,
                    entry_point=entry,
                    operation_kind=operation,
                    target_kind=target_kind[:120],
                    request_fingerprint=fingerprint,
                    result_category="safety_state_blocked",
                    result_detail=detail,
                    safety_state=safety_state,
                    external_write_intent=external_write_intent,
                    now=now,
                )
                raise PlatformAccessBlocked(
                    "safety_state_blocked", detail, access_id=access_id
                )
            if external_write_intent and fingerprint:
                previous = connection.execute(
                    """
                    SELECT status FROM platform_access_ledger
                    WHERE platform_id = ? AND request_fingerprint = ?
                        AND external_write_intent = 1
                        AND status IN ('reserved', 'started', 'completed', 'unknown_outcome')
                    ORDER BY requested_at DESC LIMIT 1
                    """,
                    (platform, fingerprint),
                ).fetchone()
                if previous is not None:
                    detail = (
                        "相同外部动作已有保留、执行、完成或未知结果记录；禁止自动重试"
                    )
                    self._insert_blocked(
                        connection,
                        access_id=access_id,
                        platform_id=platform,
                        entry_point=entry,
                        operation_kind=operation,
                        target_kind=target_kind[:120],
                        request_fingerprint=fingerprint,
                        result_category="duplicate_or_unknown_external_action",
                        result_detail=detail,
                        safety_state=safety_state,
                        external_write_intent=True,
                        now=now,
                    )
                    raise PlatformAccessBlocked(
                        "duplicate_or_unknown_external_action",
                        detail,
                        access_id=access_id,
                    )
            active = connection.execute(
                "SELECT * FROM platform_network_leases WHERE platform_id = ?",
                (platform,),
            ).fetchone()
            if active is not None:
                detail = (
                    "已有岗位发现、收件箱、登录窗口或外部执行进程占用唯一平台网络租约"
                )
                self._insert_blocked(
                    connection,
                    access_id=access_id,
                    platform_id=platform,
                    entry_point=entry,
                    operation_kind=operation,
                    target_kind=target_kind[:120],
                    request_fingerprint=fingerprint,
                    result_category="network_lease_busy",
                    result_detail=detail,
                    safety_state=safety_state,
                    external_write_intent=external_write_intent,
                    now=now,
                )
                raise PlatformNetworkLeaseBusy(
                    "network_lease_busy", detail, access_id=access_id
                )
            connection.execute(
                """
                INSERT INTO platform_access_ledger(
                    access_id, platform_id, entry_point, operation_kind,
                    target_kind, request_fingerprint, status, safety_state,
                    lease_id, external_write_intent, requested_at,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, 'reserved', ?, ?, ?, ?, ?, ?)
                """,
                (
                    access_id,
                    platform,
                    entry,
                    operation,
                    target_kind[:120],
                    fingerprint,
                    safety_state,
                    lease_id,
                    int(external_write_intent),
                    now,
                    now,
                    now,
                ),
            )
            connection.execute(
                """
                INSERT INTO platform_network_leases(
                    platform_id, lease_id, lease_token_hash, access_id,
                    owner_id, entry_point, operation_kind,
                    acquired_at, expires_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    platform,
                    lease_id,
                    _token_hash(lease_token),
                    access_id,
                    owner,
                    entry,
                    operation,
                    now,
                    expires_at,
                    now,
                ),
            )
        return PlatformAccessGrant(
            access_id=access_id,
            platform_id=platform,
            entry_point=entry,
            operation_kind=operation,
            lease_id=lease_id,
            lease_token=lease_token,
            expires_at=expires_at,
            external_write_intent=bool(external_write_intent),
        )

    def record_blocked_access(
        self,
        *,
        entry_point: str,
        operation_kind: str,
        reason_code: str,
        reason_detail: str,
        platform_id: str = BOSS_PLATFORM_ID,
        target_kind: str = "",
        request_fingerprint: str = "",
        external_write_intent: bool = False,
    ) -> dict[str, object]:
        """Record a fail-closed policy decision made before lease reservation."""

        now = _utc_text()
        access_id = secrets.token_hex(24)
        safety_state = str(self.safety_status(platform_id)["state"])
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            self._insert_blocked(
                connection,
                access_id=access_id,
                platform_id=platform_id,
                entry_point=entry_point.strip()[:160],
                operation_kind=operation_kind.strip()[:120],
                target_kind=target_kind.strip()[:120],
                request_fingerprint=request_fingerprint.strip().casefold()[:128],
                result_category=reason_code.strip()[:160],
                result_detail=reason_detail,
                safety_state=safety_state,
                external_write_intent=external_write_intent,
                now=now,
            )
        return self.get_access(access_id)

    @staticmethod
    def _require_lease(
        connection: sqlite3.Connection,
        grant: PlatformAccessGrant,
    ) -> sqlite3.Row:
        row = connection.execute(
            "SELECT * FROM platform_network_leases WHERE platform_id = ?",
            (grant.platform_id,),
        ).fetchone()
        if (
            row is None
            or str(row["lease_id"]) != grant.lease_id
            or str(row["access_id"]) != grant.access_id
            or str(row["lease_token_hash"]) != _token_hash(grant.lease_token)
        ):
            raise PlatformAccessBlocked(
                "network_lease_lost",
                "平台网络租约已丢失；必须停止当前操作",
                access_id=grant.access_id,
            )
        return row

    def mark_started(self, grant: PlatformAccessGrant) -> None:
        now = _utc_text()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            self._require_lease(connection, grant)
            changed = connection.execute(
                """
                UPDATE platform_access_ledger
                SET status = 'started', started_at = ?, updated_at = ?
                WHERE access_id = ? AND status = 'reserved'
                """,
                (now, now, grant.access_id),
            ).rowcount
            if changed != 1:
                raise PlatformAccessBlocked(
                    "access_not_reserved",
                    "平台访问账本不再处于可启动状态",
                    access_id=grant.access_id,
                )

    def heartbeat(self, grant: PlatformAccessGrant, *, lease_seconds: int = 20 * 60) -> bool:
        now_value = _utc_now()
        now = _utc_text(now_value)
        expires_at = _utc_text(
            now_value + timedelta(seconds=max(30, min(int(lease_seconds), 24 * 60 * 60)))
        )
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            # A late heartbeat must never revive an already-expired lease.  It
            # is important that the same transaction first converts the
            # abandoned ledger row to a terminal state and removes the lease.
            self._recover_expired_lease(connection, grant.platform_id, now)
            safety = connection.execute(
                "SELECT state, reason_code FROM platform_safety_states "
                "WHERE platform_id = ?",
                (grant.platform_id,),
            ).fetchone()
            owner_verification_recovery = bool(
                safety is not None
                and grant.platform_id == BOSS_PLATFORM_ID
                and grant.entry_point == "candidate_web:owner_login_window"
                and grant.operation_kind == "owner_verification_window"
                and grant.external_write_intent is False
                and str(safety["state"]) == "manual_action_required"
                and str(safety["reason_code"])
                in {
                    "captcha",
                    "security_verification",
                    "login_required",
                    "user_observed_reload_loop",
                    "existing_unknown_outcome_requires_reconciliation",
                }
            )
            if (
                safety is None
                or (
                    str(safety["state"]) not in {"healthy", "ready"}
                    and not owner_verification_recovery
                )
            ):
                return False
            try:
                self._require_lease(connection, grant)
            except PlatformAccessBlocked:
                return False
            connection.execute(
                """
                UPDATE platform_network_leases
                SET expires_at = ?, updated_at = ?
                WHERE platform_id = ? AND lease_id = ?
                """,
                (expires_at, now, grant.platform_id, grant.lease_id),
            )
        return True

    def finish_lost_access(
        self,
        grant: PlatformAccessGrant,
        *,
        result_category: str = "network_lease_heartbeat_lost",
        result_detail: str = "",
    ) -> dict[str, object]:
        """Terminalize an access whose lease can no longer be authenticated.

        This intentionally does not require lease ownership: a lost owner can
        no longer present a valid lease.  It only updates that owner's ledger
        row, and deletes a lease row when it still exactly matches the supplied
        grant.  A newer owner's lease is never touched.
        """

        now = _utc_text()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT external_write_intent FROM platform_access_ledger "
                "WHERE access_id = ?",
                (grant.access_id,),
            ).fetchone()
            if row is None:
                raise ValueError("platform access record does not exist")
            connection.execute(
                """
                UPDATE platform_access_ledger
                SET status = CASE
                        WHEN external_write_intent = 1 THEN 'unknown_outcome'
                        ELSE 'failed'
                    END,
                    result_category = ?, result_detail = ?,
                    completed_at = CASE
                        WHEN completed_at = '' THEN ? ELSE completed_at END,
                    updated_at = ?
                WHERE access_id = ? AND status IN ('reserved', 'started')
                """,
                (
                    result_category.strip()[:160],
                    " ".join(result_detail.split())[:2000],
                    now,
                    now,
                    grant.access_id,
                ),
            )
            connection.execute(
                """
                DELETE FROM platform_network_leases
                WHERE platform_id = ? AND lease_id = ? AND access_id = ?
                    AND lease_token_hash = ?
                """,
                (
                    grant.platform_id,
                    grant.lease_id,
                    grant.access_id,
                    _token_hash(grant.lease_token),
                ),
            )
        return self.get_access(grant.access_id)

    def recover_confirmed_orphaned_read_access(
        self,
        access_id: str,
        *,
        confirmation: str,
        note: str,
        platform_id: str = BOSS_PLATFORM_ID,
    ) -> dict[str, object]:
        """Terminalize one operator-confirmed orphaned read-only access.

        This recovery is intentionally unavailable for any external-write
        intent. It requires the exact active access id and an explicit
        confirmation that the owning process has been audited as absent. The
        matching lease and ledger row are closed atomically, so a newer access
        or another platform can never be released accidentally.
        """

        normalized_access_id = access_id.strip()
        normalized_platform = platform_id.strip()
        normalized_note = " ".join(note.split())
        if confirmation.strip() != ORPHANED_READ_ACCESS_RECOVERY_CONFIRMATION:
            raise ValueError("orphaned read-access recovery confirmation does not match")
        if not normalized_access_id or not normalized_note:
            raise ValueError("access id and recovery note are required")
        now = _utc_text()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM platform_access_ledger WHERE access_id = ?",
                (normalized_access_id,),
            ).fetchone()
            if row is None:
                raise ValueError("platform access record does not exist")
            if str(row["platform_id"]) != normalized_platform:
                raise ValueError("platform access record belongs to another platform")
            if str(row["status"]) not in {"reserved", "started"}:
                raise ValueError("platform access record is already terminal")
            if bool(row["external_write_intent"]):
                raise ValueError("external-write access cannot use read-only orphan recovery")
            lease = connection.execute(
                "SELECT * FROM platform_network_leases WHERE platform_id = ?",
                (normalized_platform,),
            ).fetchone()
            if lease is None or str(lease["access_id"]) != normalized_access_id:
                raise ValueError("the exact access does not own the active platform lease")
            connection.execute(
                """
                UPDATE platform_access_ledger
                SET status = 'failed',
                    result_category = 'operator_confirmed_orphaned_read_process',
                    result_detail = ?,
                    evidence_summary = ?,
                    completed_at = ?, updated_at = ?
                WHERE access_id = ? AND status IN ('reserved', 'started')
                  AND external_write_intent = 0
                """,
                (
                    normalized_note[:2000],
                    "exact access id; read-only intent; owning process audited absent",
                    now,
                    now,
                    normalized_access_id,
                ),
            )
            connection.execute(
                """
                DELETE FROM platform_network_leases
                WHERE platform_id = ? AND access_id = ?
                """,
                (normalized_platform, normalized_access_id),
            )
        return self.get_access(normalized_access_id)

    def finish_access(
        self,
        grant: PlatformAccessGrant,
        *,
        status: str,
        result_category: str,
        result_detail: str = "",
        evidence_summary: str = "",
        external_write_confirmed: bool = False,
        platform_confirmation_ref: str = "",
    ) -> dict[str, object]:
        normalized_status = status.strip().casefold()
        if normalized_status not in PLATFORM_ACCESS_TERMINAL_STATES:
            raise ValueError("invalid terminal platform access status")
        if external_write_confirmed and normalized_status != "completed":
            raise ValueError("confirmed external writes must be completed")
        now = _utc_text()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            self._require_lease(connection, grant)
            connection.execute(
                """
                UPDATE platform_access_ledger
                SET status = ?, result_category = ?, result_detail = ?,
                    evidence_summary = ?, external_write_confirmed = ?,
                    platform_confirmation_ref = ?, completed_at = ?, updated_at = ?
                WHERE access_id = ? AND status IN ('reserved', 'started')
                """,
                (
                    normalized_status,
                    result_category.strip()[:160],
                    " ".join(result_detail.split())[:2000],
                    " ".join(evidence_summary.split())[:2000],
                    int(external_write_confirmed),
                    platform_confirmation_ref.strip()[:256],
                    now,
                    now,
                    grant.access_id,
                ),
            )
            connection.execute(
                "DELETE FROM platform_network_leases WHERE platform_id = ? AND lease_id = ?",
                (grant.platform_id, grant.lease_id),
            )
        return self.get_access(grant.access_id)

    def get_access(self, access_id: str) -> dict[str, object]:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM platform_access_ledger WHERE access_id = ?",
                (access_id,),
            ).fetchone()
        if row is None:
            raise ValueError("platform access record does not exist")
        return {
            "accessId": str(row["access_id"]),
            "platformId": str(row["platform_id"]),
            "entryPoint": str(row["entry_point"]),
            "operationKind": str(row["operation_kind"]),
            "targetKind": str(row["target_kind"]),
            "status": str(row["status"]),
            "resultCategory": str(row["result_category"]),
            "resultDetail": str(row["result_detail"]),
            "safetyState": str(row["safety_state"]),
            "externalWriteIntent": bool(row["external_write_intent"]),
            "externalWriteConfirmed": bool(row["external_write_confirmed"]),
            "platformConfirmationRef": str(row["platform_confirmation_ref"]),
            "requestedAt": str(row["requested_at"]),
            "startedAt": str(row["started_at"]),
            "completedAt": str(row["completed_at"]),
            "evidenceSummary": str(row["evidence_summary"]),
        }

    def reconcile_unknown_external_write(
        self,
        access_id: str,
        *,
        platform_confirmation_ref: str,
        result_detail: str,
        evidence_summary: str = "",
    ) -> dict[str, object]:
        """Resolve one unknown write after the account owner verifies the UI.

        This never performs platform access.  The original unknown category and
        detail are retained in the evidence summary so the lifecycle remains
        auditable, while the single ledger row becomes the one counted
        confirmed outcome rather than creating a duplicate write record.
        """

        normalized_access_id = access_id.strip()
        confirmation_ref = platform_confirmation_ref.strip()[:500]
        if not normalized_access_id or not confirmation_ref:
            raise ValueError("unknown-outcome reconciliation requires an access and confirmation")
        now = _utc_text()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM platform_access_ledger WHERE access_id = ?",
                (normalized_access_id,),
            ).fetchone()
            if row is None:
                raise ValueError("platform access record does not exist")
            if (
                str(row["status"]) == "completed"
                and bool(row["external_write_confirmed"])
                and str(row["platform_confirmation_ref"]) == confirmation_ref
            ):
                pass
            else:
                if not (
                    str(row["status"]) == "unknown_outcome"
                    and bool(row["external_write_intent"])
                    and not bool(row["external_write_confirmed"])
                ):
                    raise ValueError(
                        "only an unconfirmed unknown external write can be reconciled"
                    )
                original = (
                    f"originalCategory={row['result_category']};"
                    f"originalDetail={row['result_detail']}"
                )
                combined_evidence = ";".join(
                    value
                    for value in (
                        str(row["evidence_summary"]).strip(),
                        original,
                        " ".join(evidence_summary.split())[:2000],
                    )
                    if value
                )[:4000]
                connection.execute(
                    """
                    UPDATE platform_access_ledger
                    SET status = 'completed',
                        result_category = 'user_reconciled_platform_confirmed',
                        result_detail = ?, evidence_summary = ?,
                        external_write_confirmed = 1,
                        platform_confirmation_ref = ?, updated_at = ?
                    WHERE access_id = ?
                    """,
                    (
                        " ".join(result_detail.split())[:2000],
                        combined_evidence,
                        confirmation_ref,
                        now,
                        normalized_access_id,
                    ),
                )
            self._converge_reconciled_unknown_write_safety(
                connection,
                platform_id=str(row["platform_id"]),
                access_id=normalized_access_id,
                now=now,
            )
        return self.get_access(normalized_access_id)

    @staticmethod
    def _converge_reconciled_unknown_write_safety(
        connection: sqlite3.Connection,
        *,
        platform_id: str,
        access_id: str,
        now: str,
    ) -> bool:
        """Close only the breaker whose named unknown write is now reconciled.

        This is a local state convergence, not a platform recovery shortcut.  It
        never enables an automation setting, unpauses a runtime, unlocks the
        external-write interlock, or performs network access.  Security, login,
        CAPTCHA, lease-loss, and other manual-action reasons remain untouched.
        """

        safety = connection.execute(
            "SELECT * FROM platform_safety_states WHERE platform_id = ?",
            (platform_id,),
        ).fetchone()
        if safety is None or not (
            str(safety["state"]) == "manual_action_required"
            and str(safety["reason_code"])
            == "existing_unknown_outcome_requires_reconciliation"
        ):
            return False
        named_evidence = " ".join(
            (
                str(safety["reason_detail"]),
                str(safety["evidence_summary"]),
            )
        )
        if access_id not in named_evidence:
            return False
        unresolved = connection.execute(
            """
            SELECT COUNT(*)
            FROM platform_access_ledger
            WHERE platform_id = ?
              AND external_write_intent = 1
              AND external_write_confirmed = 0
              AND status = 'unknown_outcome'
            """,
            (platform_id,),
        ).fetchone()
        if unresolved is None or int(unresolved[0] or 0) != 0:
            return False
        connection.execute(
            """
            UPDATE platform_safety_states
            SET state = 'ready',
                reason_code = 'unknown_external_write_reconciled',
                reason_detail = ?, evidence_summary = ?,
                release_condition = ?, cooldown_until = '',
                owner_verified_at = '', reopened_at = '',
                last_transition_at = ?, updated_at = ?
            WHERE platform_id = ?
              AND state = 'manual_action_required'
              AND reason_code = 'existing_unknown_outcome_requires_reconciliation'
            """,
            (
                "账本中指定的未知外写已由账号所有者完成只读对账",
                f"reconciled_access={access_id}; no unresolved unknown external writes",
                "外部写入仍由独立全局锁、运行时暂停和活动授权控制",
                now,
                now,
                platform_id,
            ),
        )
        return True

    def converge_reconciled_unknown_write_safety(
        self,
        *,
        platform_id: str = BOSS_PLATFORM_ID,
    ) -> dict[str, object]:
        """Repair a stale reconciliation breaker without changing raw ledger rows.

        Any other unconfirmed unknown write keeps the breaker closed and is
        returned as a bounded audit projection.  The projection deliberately
        omits request fingerprints and other execution material: it exists so a
        local safety UI can explain why convergence stopped, not so a caller can
        replay the action.
        """

        normalized_platform = platform_id.strip().casefold()
        now = _utc_text()
        converged = False
        unresolved_rows: list[sqlite3.Row] = []
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            safety = connection.execute(
                "SELECT * FROM platform_safety_states WHERE platform_id = ?",
                (normalized_platform,),
            ).fetchone()
            if safety is None:
                raise RuntimeError("platform safety state is not initialized")
            if (
                str(safety["state"]) == "manual_action_required"
                and str(safety["reason_code"])
                == "existing_unknown_outcome_requires_reconciliation"
            ):
                named_evidence = " ".join(
                    (
                        str(safety["reason_detail"]),
                        str(safety["evidence_summary"]),
                    )
                )
                rows = connection.execute(
                    """
                    SELECT access_id
                    FROM platform_access_ledger
                    WHERE platform_id = ?
                      AND status = 'completed'
                      AND external_write_intent = 1
                      AND external_write_confirmed = 1
                      AND result_category = 'user_reconciled_platform_confirmed'
                    ORDER BY updated_at DESC
                    """,
                    (normalized_platform,),
                ).fetchall()
                for row in rows:
                    candidate_access_id = str(row["access_id"])
                    if candidate_access_id not in named_evidence:
                        continue
                    converged = self._converge_reconciled_unknown_write_safety(
                        connection,
                        platform_id=normalized_platform,
                        access_id=candidate_access_id,
                        now=now,
                    )
                    break
            unresolved_rows = connection.execute(
                """
                SELECT access_id, entry_point, operation_kind, status,
                       result_category, result_detail, requested_at
                FROM platform_access_ledger
                WHERE platform_id = ?
                  AND external_write_intent = 1
                  AND external_write_confirmed = 0
                  AND status = 'unknown_outcome'
                ORDER BY requested_at
                """,
                (normalized_platform,),
            ).fetchall()
        return {
            "converged": converged,
            "safety": self.safety_status(normalized_platform),
            "blockingUnknownExternalWrites": [
                {
                    "accessId": str(row["access_id"]),
                    "entryPoint": str(row["entry_point"]),
                    "operationKind": str(row["operation_kind"]),
                    "status": str(row["status"]),
                    "resultCategory": str(row["result_category"]),
                    "resultDetail": str(row["result_detail"]),
                    "requestedAt": str(row["requested_at"]),
                }
                for row in unresolved_rows
            ],
        }

    def snapshot(
        self,
        *,
        platform_id: str = BOSS_PLATFORM_ID,
        recent_limit: int = 20,
    ) -> dict[str, object]:
        now = _utc_text()
        cutoff = _utc_text(_utc_now() - timedelta(hours=24))
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            self._recover_expired_lease(connection, platform_id, now)
            safety = connection.execute(
                "SELECT * FROM platform_safety_states WHERE platform_id = ?",
                (platform_id,),
            ).fetchone()
            lease = connection.execute(
                "SELECT * FROM platform_network_leases WHERE platform_id = ?",
                (platform_id,),
            ).fetchone()
            counts = connection.execute(
                """
                SELECT
                    COUNT(*) AS total,
                    SUM(CASE WHEN started_at <> '' THEN 1 ELSE 0 END) AS started,
                    SUM(CASE WHEN external_write_confirmed = 1 THEN 1 ELSE 0 END)
                        AS confirmed_writes
                FROM platform_access_ledger
                WHERE platform_id = ? AND requested_at >= ?
                """,
                (platform_id, cutoff),
            ).fetchone()
            rows = connection.execute(
                """
                SELECT * FROM platform_access_ledger
                WHERE platform_id = ?
                ORDER BY requested_at DESC LIMIT ?
                """,
                (platform_id, max(1, min(int(recent_limit), 100))),
            ).fetchall()
        if safety is None:
            raise RuntimeError("platform safety state is not initialized")
        recent = [self.get_access(str(row["access_id"])) for row in rows]
        return {
            "safety": self._safety_payload(safety),
            "lease": {
                "active": lease is not None,
                "entryPoint": str(lease["entry_point"]) if lease is not None else "",
                "operationKind": str(lease["operation_kind"]) if lease is not None else "",
                "acquiredAt": str(lease["acquired_at"]) if lease is not None else "",
                "expiresAt": str(lease["expires_at"]) if lease is not None else "",
            },
            "last24Hours": {
                "reservationCount": int(counts["total"] or 0),
                "startedCount": int(counts["started"] or 0),
                "confirmedExternalWriteCount": int(counts["confirmed_writes"] or 0),
            },
            "recentAccesses": recent,
        }


def read_boss_automation_policy(database_path: Path) -> dict[str, object]:
    """Read the desktop runtime gate without creating or migrating its database."""

    path = Path(database_path)
    if not path.is_file():
        return {
            "allowed": False,
            "reasonCode": "automation_database_unavailable",
            "reason": "候选人自动化安全数据库不存在，平台访问失败关闭",
        }
    uri = f"{path.resolve().as_uri()}?mode=ro"
    try:
        connection = sqlite3.connect(uri, uri=True, timeout=5)
        connection.row_factory = sqlite3.Row
        try:
            runtime = connection.execute(
                """
                SELECT enabled, paused FROM candidate_automation_runtime
                WHERE runtime_id = 'candidate_automation'
                """
            ).fetchone()
            settings_row = connection.execute(
                """
                SELECT settings_json FROM candidate_automation_settings
                WHERE settings_id = 'candidate_automation'
                """
            ).fetchone()
            gate = connection.execute(
                """
                SELECT status, last_error FROM candidate_automation_subsystems
                WHERE subsystem_name = 'boss_platform_active_browser'
                """
            ).fetchone()
        finally:
            connection.close()
    except (OSError, sqlite3.Error, ValueError):
        return {
            "allowed": False,
            "reasonCode": "automation_database_unavailable",
            "reason": "无法只读核验候选人自动化安全数据库，平台访问失败关闭",
        }
    if runtime is None or settings_row is None:
        return {
            "allowed": False,
            "reasonCode": "automation_policy_missing",
            "reason": "候选人自动化运行时或设置缺失，平台访问失败关闭",
        }
    try:
        settings = json.loads(str(settings_row["settings_json"]))
    except (TypeError, ValueError, json.JSONDecodeError):
        settings = {}
    if not isinstance(settings, dict):
        settings = {}
    if settings.get("bossActiveBrowserAutomationEnabled") is not True:
        return {
            "allowed": False,
            "reasonCode": "active_browser_disabled",
            "reason": "BOSS主动浏览器总开关为关闭",
        }
    if not bool(runtime["enabled"]) or bool(runtime["paused"]):
        return {
            "allowed": False,
            "reasonCode": "runtime_paused",
            "reason": "候选人自动化运行时已禁用或暂停",
        }
    if gate is not None and str(gate["status"]) == "manual_action_required":
        return {
            "allowed": False,
            "reasonCode": "legacy_hard_breaker_open",
            "reason": str(gate["last_error"]) or "BOSS统一平台门要求人工处理",
        }
    return {
        "allowed": True,
        "reasonCode": "allowed",
        "reason": "候选人自动化设置、运行时和旧平台硬门均允许",
    }
