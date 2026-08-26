"""One-time approval grants for a single snapshotted final application action."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path
from urllib.parse import urlparse
import hmac
import json
import secrets
import sqlite3


EXECUTION_APPROVAL_CONFIRMATION = "确认执行该页面的单次最终投递"
GLOBAL_EXTERNAL_WRITE_ENABLE_CONFIRMATION = "确认开启候选人真实外部写入总锁"
APPROVAL_TTL_SECONDS = 12 * 60 * 60
MAX_CAMPAIGN_SECONDS = 48 * 60 * 60
TERMINAL_STATUSES = frozenset({"succeeded", "failed", "manual_review", "blocked"})
EXECUTION_CONTROL_ID = "candidate_external_writes"
EXECUTION_APPROVAL_SCHEMA_VERSION = 1
EXECUTION_APPROVAL_REQUIRED_TABLES = frozenset(
    {
        "execution_previews",
        "application_automation_campaigns",
        "execution_controls",
    }
)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _utc_text(value: datetime | None = None) -> str:
    return (value or _utc_now()).astimezone(timezone.utc).isoformat()


def _parse_utc(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("授权截止时间必须包含时区")
    return parsed.astimezone(timezone.utc)


def _valid_sha256(value: str) -> str:
    normalized = value.strip().lower()
    if len(normalized) != 64 or any(character not in "0123456789abcdef" for character in normalized):
        raise ValueError("执行绑定必须是64位SHA-256")
    return normalized


def _token_hash(value: str) -> str:
    return sha256(value.encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class ExecutionApprovalGrant:
    execution_preview_id: str
    token: str
    expires_at: str
    binding_hash: str
    page_snapshot_hash: str
    final_control_hash: str


class PlatformExecutionApprovalStore:
    """Fail-closed SQLite store for preview review and one-time submission."""

    def __init__(
        self,
        database_path: Path,
        *,
        recover_incomplete_submissions: bool = True,
    ) -> None:
        self.database_path = database_path
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize(
            recover_incomplete_submissions=recover_incomplete_submissions
        )

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database_path, timeout=10)
        connection.row_factory = sqlite3.Row
        return connection

    def _initialize(self, *, recover_incomplete_submissions: bool) -> None:
        with self._connect() as connection:
            schema_version = int(
                connection.execute("PRAGMA user_version").fetchone()[0]
            )
            if schema_version > EXECUTION_APPROVAL_SCHEMA_VERSION:
                raise RuntimeError(
                    "execution approval database schema is newer than this application"
                )
            connection.executescript(
                """
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS execution_previews (
                    execution_preview_id TEXT PRIMARY KEY,
                    request_preview_id TEXT NOT NULL,
                    binding_hash TEXT NOT NULL,
                    page_snapshot_hash TEXT NOT NULL,
                    final_control_hash TEXT NOT NULL,
                    target_url TEXT NOT NULL,
                    final_control_json TEXT NOT NULL,
                    ready INTEGER NOT NULL,
                    status TEXT NOT NULL,
                    approval_token_hash TEXT NOT NULL DEFAULT '',
                    approval_expires_at TEXT NOT NULL DEFAULT '',
                    approved_at TEXT NOT NULL DEFAULT '',
                    consumed_at TEXT NOT NULL DEFAULT '',
                    completed_at TEXT NOT NULL DEFAULT '',
                    outcome TEXT NOT NULL DEFAULT '',
                    review_reason TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS execution_previews_status_idx
                    ON execution_previews(status, created_at);
                CREATE TABLE IF NOT EXISTS application_automation_campaigns (
                    campaign_id TEXT PRIMARY KEY,
                    plugin_name TEXT NOT NULL,
                    allowed_domain TEXT NOT NULL,
                    job_title_terms_json TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    max_applications INTEGER NOT NULL,
                    max_hr_messages INTEGER NOT NULL,
                    reserved_applications INTEGER NOT NULL DEFAULT 0,
                    reserved_hr_messages INTEGER NOT NULL DEFAULT 0,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS automation_campaigns_status_idx
                    ON application_automation_campaigns(status, expires_at);
                CREATE TABLE IF NOT EXISTS execution_controls (
                    control_id TEXT PRIMARY KEY,
                    global_external_writes_enabled INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL
                );
                """
            )
            columns = {
                str(row["name"])
                for row in connection.execute(
                    "PRAGMA table_info(execution_previews)"
                ).fetchall()
            }
            if "authorization_mode" not in columns:
                connection.execute(
                    "ALTER TABLE execution_previews "
                    "ADD COLUMN authorization_mode TEXT NOT NULL DEFAULT ''"
                )
            if "campaign_id" not in columns:
                connection.execute(
                    "ALTER TABLE execution_previews "
                    "ADD COLUMN campaign_id TEXT NOT NULL DEFAULT ''"
                )
            connection.execute(
                """
                INSERT OR IGNORE INTO execution_controls(
                    control_id, global_external_writes_enabled, updated_at
                ) VALUES (?, 0, ?)
                """,
                (EXECUTION_CONTROL_ID, _utc_text()),
            )
            if recover_incomplete_submissions:
                connection.execute(
                    """
                    UPDATE execution_previews
                    SET status = 'manual_review',
                        review_reason = 'previous_submit_outcome_unknown',
                        updated_at = ?
                    WHERE status = 'consumed' AND completed_at = ''
                    """,
                    (_utc_text(),),
                )
            connection.execute(
                f"PRAGMA user_version = {EXECUTION_APPROVAL_SCHEMA_VERSION}"
            )

    @staticmethod
    def _global_external_writes_enabled(
        connection: sqlite3.Connection,
    ) -> bool:
        row = connection.execute(
            """
            SELECT global_external_writes_enabled
            FROM execution_controls
            WHERE control_id = ?
            """,
            (EXECUTION_CONTROL_ID,),
        ).fetchone()
        return bool(row is not None and row["global_external_writes_enabled"] == 1)

    def external_write_status(self) -> dict[str, object]:
        with self._connect() as connection:
            enabled = self._global_external_writes_enabled(connection)
        return {
            "globalExternalWritesEnabled": enabled,
            "globalInterlockState": "unlocked" if enabled else "locked",
            "controlSource": "candidate_execution_approvals",
        }

    def set_global_external_writes_enabled(
        self,
        enabled: bool,
        *,
        confirmation: str = "",
    ) -> dict[str, object]:
        requested = bool(enabled)
        if requested and confirmation.strip() != GLOBAL_EXTERNAL_WRITE_ENABLE_CONFIRMATION:
            raise ValueError(
                "开启真实外部写入总锁必须明确输入："
                f"{GLOBAL_EXTERNAL_WRITE_ENABLE_CONFIRMATION}"
            )
        now = _utc_text()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                """
                UPDATE execution_controls
                SET global_external_writes_enabled = ?, updated_at = ?
                WHERE control_id = ?
                """,
                (int(requested), now, EXECUTION_CONTROL_ID),
            )
            if not requested:
                connection.execute(
                    """
                    UPDATE application_automation_campaigns
                    SET status = 'paused', updated_at = ?
                    WHERE status = 'active'
                    """,
                    (now,),
                )
                connection.execute(
                    """
                    UPDATE execution_previews
                    SET status = 'blocked', approval_token_hash = '',
                        review_reason = 'global_external_write_interlock_locked',
                        updated_at = ?
                    WHERE status = 'approved'
                    """,
                    (now,),
                )
        return self.external_write_status()

    def freeze_for_optimization(self) -> dict[str, object]:
        """Establish the hard lock, revoke grants and verify approval state."""

        self.set_global_external_writes_enabled(False)
        with self._connect() as connection:
            active_campaigns = int(
                connection.execute(
                    """
                    SELECT COUNT(*) FROM application_automation_campaigns
                    WHERE status = 'active'
                    """
                ).fetchone()[0]
            )
            approved_actions = int(
                connection.execute(
                    """
                    SELECT COUNT(*) FROM execution_previews
                    WHERE status = 'approved'
                    """
                ).fetchone()[0]
            )
            in_flight_consumed_actions = int(
                connection.execute(
                    """
                    SELECT COUNT(*) FROM execution_previews
                    WHERE consumed_at <> '' AND completed_at = ''
                    """
                ).fetchone()[0]
            )
            locked = not self._global_external_writes_enabled(connection)
        verified = bool(
            locked
            and active_campaigns == 0
            and approved_actions == 0
            and in_flight_consumed_actions == 0
        )
        return {
            "globalExternalWritesEnabled": not locked,
            "activeAutomationCampaigns": active_campaigns,
            "unconsumedApprovedActions": approved_actions,
            "inFlightConsumedActions": in_flight_consumed_actions,
            "verifiedFrozen": verified,
        }

    @staticmethod
    def execution_preview_id(
        *,
        request_preview_id: str,
        binding_hash: str,
        page_snapshot_hash: str,
        final_control_hash: str,
    ) -> str:
        material = "|".join(
            (
                _valid_sha256(request_preview_id),
                _valid_sha256(binding_hash),
                _valid_sha256(page_snapshot_hash),
                _valid_sha256(final_control_hash),
            )
        )
        return sha256(material.encode("utf-8")).hexdigest()

    def register_preview(
        self,
        *,
        request_preview_id: str,
        binding_hash: str,
        page_snapshot_hash: str,
        final_control_hash: str,
        target_url: str,
        final_control: dict[str, object],
        ready: bool,
        review_reason: str = "",
    ) -> dict[str, object]:
        request_id = _valid_sha256(request_preview_id)
        binding = _valid_sha256(binding_hash)
        page_snapshot = _valid_sha256(page_snapshot_hash)
        control_hash = _valid_sha256(final_control_hash)
        parsed = urlparse(target_url.strip())
        if parsed.scheme != "https" or not parsed.hostname:
            raise ValueError("执行预览目标必须是完整HTTPS网址")
        serialized_control = json.dumps(
            final_control,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        if len(serialized_control) > 20_000:
            raise ValueError("最终控件快照过大")
        execution_id = self.execution_preview_id(
            request_preview_id=request_id,
            binding_hash=binding,
            page_snapshot_hash=page_snapshot,
            final_control_hash=control_hash,
        )
        now = _utc_text()
        status = "awaiting_review" if ready else "blocked"
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                "SELECT * FROM execution_previews WHERE execution_preview_id = ?",
                (execution_id,),
            ).fetchone()
            if existing is not None:
                return self._public_payload(existing)
            connection.execute(
                """
                INSERT INTO execution_previews (
                    execution_preview_id, request_preview_id, binding_hash,
                    page_snapshot_hash, final_control_hash, target_url,
                    final_control_json, ready, status, review_reason,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    execution_id,
                    request_id,
                    binding,
                    page_snapshot,
                    control_hash,
                    target_url.strip(),
                    serialized_control,
                    int(ready),
                    status,
                    review_reason.strip()[:1000],
                    now,
                    now,
                ),
            )
            row = connection.execute(
                "SELECT * FROM execution_previews WHERE execution_preview_id = ?",
                (execution_id,),
            ).fetchone()
        return self._public_payload(row)

    def approve(
        self,
        execution_preview_id: str,
        *,
        confirmation: str,
        expected_binding_hash: str,
        trusted_desktop_confirmation: bool = False,
    ) -> ExecutionApprovalGrant:
        if (
            not trusted_desktop_confirmation
            and confirmation.strip() != EXECUTION_APPROVAL_CONFIRMATION
        ):
            raise ValueError(
                f"最终投递批准必须明确输入：{EXECUTION_APPROVAL_CONFIRMATION}"
            )
        binding = _valid_sha256(expected_binding_hash)
        token = secrets.token_urlsafe(48)
        expires_at = _utc_now() + timedelta(seconds=APPROVAL_TTL_SECONDS)
        now = _utc_text()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM execution_previews WHERE execution_preview_id = ?",
                (execution_preview_id.strip(),),
            ).fetchone()
            if row is None:
                raise ValueError("执行预览不存在")
            if row["status"] != "awaiting_review" or row["ready"] != 1:
                raise ValueError("执行预览当前不可批准")
            if not hmac.compare_digest(str(row["binding_hash"]), binding):
                raise ValueError("执行预览与当前批准草稿绑定不一致")
            connection.execute(
                """
                UPDATE execution_previews
                SET status = 'approved', approval_token_hash = ?,
                    approval_expires_at = ?, approved_at = ?, updated_at = ?,
                    authorization_mode = 'interactive', campaign_id = ''
                WHERE execution_preview_id = ? AND status = 'awaiting_review'
                """,
                (
                    _token_hash(token),
                    _utc_text(expires_at),
                    now,
                    now,
                    execution_preview_id.strip(),
                ),
            )
        return ExecutionApprovalGrant(
            execution_preview_id=execution_preview_id.strip(),
            token=token,
            expires_at=_utc_text(expires_at),
            binding_hash=binding,
            page_snapshot_hash=str(row["page_snapshot_hash"]),
            final_control_hash=str(row["final_control_hash"]),
        )

    def create_automation_campaign(
        self,
        *,
        plugin_name: str,
        allowed_domain: str,
        job_title_terms: list[str],
        expires_at: str,
        max_applications: int,
        max_hr_messages: int,
    ) -> dict[str, object]:
        plugin = plugin_name.strip()
        domain = allowed_domain.strip().casefold().lstrip(".")
        terms = list(
            dict.fromkeys(
                " ".join(term.casefold().split())
                for term in job_title_terms
                if " ".join(term.split())
            )
        )
        if not plugin:
            raise ValueError("自动授权必须绑定招聘平台插件")
        if not domain or "." not in domain or "/" in domain or ":" in domain:
            raise ValueError("自动授权平台域名无效")
        if not terms or len(terms) > 20:
            raise ValueError("自动授权需要1至20个岗位关键词")
        if any(len(term) > 100 for term in terms):
            raise ValueError("岗位关键词不能超过100个字符")
        application_limit = int(max_applications)
        message_limit = int(max_hr_messages)
        if not 0 <= application_limit <= 200:
            raise ValueError("当天自动投递额度必须在0至200之间")
        if not 0 <= message_limit <= 500:
            raise ValueError("当天自动沟通额度必须在0至500之间")
        if application_limit + message_limit <= 0:
            raise ValueError("自动投递和自动沟通额度不能同时为0")
        expiry = _parse_utc(expires_at)
        now_value = _utc_now()
        if expiry <= now_value:
            raise ValueError("自动授权截止时间必须晚于当前时间")
        if expiry > now_value + timedelta(seconds=MAX_CAMPAIGN_SECONDS):
            raise ValueError("单次自动授权最长不能超过48小时")
        created_at = _utc_text(now_value)
        campaign_material = json.dumps(
            {
                "plugin": plugin,
                "domain": domain,
                "terms": terms,
                "expiresAt": _utc_text(expiry),
                "createdAt": created_at,
                "nonce": secrets.token_hex(16),
            },
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        campaign_id = sha256(campaign_material.encode("utf-8")).hexdigest()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            if not self._global_external_writes_enabled(connection):
                raise PermissionError("真实外部写入总锁已关闭，不能创建自动授权")
            connection.execute(
                """
                INSERT INTO application_automation_campaigns (
                    campaign_id, plugin_name, allowed_domain,
                    job_title_terms_json, expires_at, max_applications,
                    max_hr_messages, status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 'active', ?, ?)
                """,
                (
                    campaign_id,
                    plugin,
                    domain,
                    json.dumps(terms, ensure_ascii=False, separators=(",", ":")),
                    _utc_text(expiry),
                    application_limit,
                    message_limit,
                    created_at,
                    created_at,
                ),
            )
            row = connection.execute(
                "SELECT * FROM application_automation_campaigns "
                "WHERE campaign_id = ?",
                (campaign_id,),
            ).fetchone()
        return self._campaign_payload(row)

    def list_automation_campaigns(
        self,
        *,
        include_inactive: bool = True,
    ) -> list[dict[str, object]]:
        now = _utc_text()
        with self._connect() as connection:
            connection.execute(
                """
                UPDATE application_automation_campaigns
                SET status = 'expired', updated_at = ?
                WHERE status = 'active' AND expires_at <= ?
                """,
                (now, now),
            )
            query = (
                "SELECT * FROM application_automation_campaigns "
                "ORDER BY created_at DESC"
            )
            if not include_inactive:
                query = (
                    "SELECT * FROM application_automation_campaigns "
                    "WHERE status = 'active' ORDER BY created_at DESC"
                )
            rows = connection.execute(query).fetchall()
        return [self._campaign_payload(row) for row in rows]

    def pause_automation_campaign(self, campaign_id: str) -> dict[str, object]:
        now = _utc_text()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            cursor = connection.execute(
                """
                UPDATE application_automation_campaigns
                SET status = 'paused', updated_at = ?
                WHERE campaign_id = ? AND status = 'active'
                """,
                (now, campaign_id.strip()),
            )
            if cursor.rowcount != 1:
                raise ValueError("自动授权不存在或已停止")
            row = connection.execute(
                "SELECT * FROM application_automation_campaigns "
                "WHERE campaign_id = ?",
                (campaign_id.strip(),),
            ).fetchone()
        return self._campaign_payload(row)

    def pause_all_automation_campaigns(self) -> int:
        now = _utc_text()
        with self._connect() as connection:
            cursor = connection.execute(
                """
                UPDATE application_automation_campaigns
                SET status = 'paused', updated_at = ?
                WHERE status = 'active'
                """,
                (now,),
            )
        return int(cursor.rowcount)

    def find_matching_automation_campaign(
        self,
        *,
        plugin_name: str,
        target_url: str,
        job_title: str,
        campaign_id: str = "",
        action_kind: str = "",
    ) -> dict[str, object] | None:
        if action_kind not in {"", "application", "hr_message"}:
            raise ValueError("自动授权动作类型无效")
        host = (urlparse(target_url.strip()).hostname or "").casefold()
        normalized_title = " ".join(job_title.casefold().split())
        if not host or not normalized_title:
            return None
        now = _utc_text()
        with self._connect() as connection:
            if not self._global_external_writes_enabled(connection):
                return None
            connection.execute(
                """
                UPDATE application_automation_campaigns
                SET status = 'expired', updated_at = ?
                WHERE status = 'active' AND expires_at <= ?
                """,
                (now, now),
            )
            parameters: list[object] = [plugin_name.strip(), now]
            query = """
                SELECT * FROM application_automation_campaigns
                WHERE status = 'active' AND plugin_name = ? AND expires_at > ?
            """
            if campaign_id.strip():
                query += " AND campaign_id = ?"
                parameters.append(campaign_id.strip())
            query += " ORDER BY created_at DESC"
            campaigns = connection.execute(query, parameters).fetchall()
        for campaign in campaigns:
            domain = str(campaign["allowed_domain"])
            if host != domain and not host.endswith(f".{domain}"):
                continue
            terms = json.loads(str(campaign["job_title_terms_json"]))
            if not any(term == "*" or term in normalized_title for term in terms):
                continue
            application_remaining = int(campaign["reserved_applications"]) < int(
                campaign["max_applications"]
            )
            message_remaining = int(campaign["reserved_hr_messages"]) < int(
                campaign["max_hr_messages"]
            )
            if (
                (action_kind == "application" and application_remaining)
                or (action_kind == "hr_message" and message_remaining)
                or (
                    not action_kind
                    and (application_remaining or message_remaining)
                )
            ):
                return self._campaign_payload(campaign)
        return None

    def approve_from_automation_campaign(
        self,
        execution_preview_id: str,
        *,
        plugin_name: str,
        job_title: str,
        action_kind: str,
        campaign_id: str = "",
    ) -> ExecutionApprovalGrant:
        if action_kind not in {"application", "hr_message"}:
            raise ValueError("自动授权动作类型无效")
        normalized_title = " ".join(job_title.casefold().split())
        if not normalized_title:
            raise ValueError("自动授权请求缺少岗位名称")
        token = secrets.token_urlsafe(48)
        now_value = _utc_now()
        now = _utc_text(now_value)
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            if not self._global_external_writes_enabled(connection):
                raise PermissionError("真实外部写入总锁已关闭，不能批准自动执行")
            preview = connection.execute(
                "SELECT * FROM execution_previews WHERE execution_preview_id = ?",
                (execution_preview_id.strip(),),
            ).fetchone()
            if preview is None:
                raise ValueError("执行预览不存在")
            if preview["status"] != "awaiting_review" or preview["ready"] != 1:
                raise ValueError("执行预览当前不可自动授权")
            host = (urlparse(str(preview["target_url"])).hostname or "").casefold()
            campaigns = connection.execute(
                f"""
                SELECT * FROM application_automation_campaigns
                WHERE status = 'active' AND plugin_name = ? AND expires_at > ?
                {"AND campaign_id = ?" if campaign_id.strip() else ""}
                ORDER BY created_at DESC
                """,
                (
                    (plugin_name.strip(), now, campaign_id.strip())
                    if campaign_id.strip()
                    else (plugin_name.strip(), now)
                ),
            ).fetchall()
            selected = None
            for campaign in campaigns:
                domain = str(campaign["allowed_domain"])
                if host != domain and not host.endswith(f".{domain}"):
                    continue
                terms = json.loads(str(campaign["job_title_terms_json"]))
                if not any(term == "*" or term in normalized_title for term in terms):
                    continue
                if action_kind == "application":
                    if int(campaign["reserved_applications"]) >= int(
                        campaign["max_applications"]
                    ):
                        continue
                elif int(campaign["reserved_hr_messages"]) >= int(
                    campaign["max_hr_messages"]
                ):
                    continue
                selected = campaign
                break
            if selected is None:
                raise PermissionError("没有覆盖该平台、岗位与动作额度的有效自动授权")
            counter = (
                "reserved_applications"
                if action_kind == "application"
                else "reserved_hr_messages"
            )
            maximum = (
                "max_applications"
                if action_kind == "application"
                else "max_hr_messages"
            )
            reserved = connection.execute(
                f"""
                UPDATE application_automation_campaigns
                SET {counter} = {counter} + 1, updated_at = ?
                WHERE campaign_id = ? AND status = 'active'
                    AND expires_at > ? AND {counter} < {maximum}
                """,
                (now, selected["campaign_id"], now),
            )
            if reserved.rowcount != 1:
                raise PermissionError("自动授权额度发生并发竞争，请重新评估岗位")
            expiry_text = str(selected["expires_at"])
            approved = connection.execute(
                """
                UPDATE execution_previews
                SET status = 'approved', approval_token_hash = ?,
                    approval_expires_at = ?, approved_at = ?, updated_at = ?,
                    authorization_mode = 'automation_campaign',
                    campaign_id = ?
                WHERE execution_preview_id = ? AND status = 'awaiting_review'
                """,
                (
                    _token_hash(token),
                    expiry_text,
                    now,
                    now,
                    selected["campaign_id"],
                    execution_preview_id.strip(),
                ),
            )
            if approved.rowcount != 1:
                raise PermissionError("网页预览状态已变化，自动授权未执行")
        return ExecutionApprovalGrant(
            execution_preview_id=execution_preview_id.strip(),
            token=token,
            expires_at=expiry_text,
            binding_hash=str(preview["binding_hash"]),
            page_snapshot_hash=str(preview["page_snapshot_hash"]),
            final_control_hash=str(preview["final_control_hash"]),
        )

    def consume(
        self,
        grant: ExecutionApprovalGrant,
        *,
        observed_binding_hash: str,
        observed_page_snapshot_hash: str,
        observed_final_control_hash: str,
    ) -> dict[str, object]:
        binding = _valid_sha256(observed_binding_hash)
        page_snapshot = _valid_sha256(observed_page_snapshot_hash)
        control_hash = _valid_sha256(observed_final_control_hash)
        now = _utc_text()
        error = ""
        public: dict[str, object] = {}
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            if not self._global_external_writes_enabled(connection):
                error = "真实外部写入总锁已关闭，最终外部动作被阻止"
                row = None
            else:
                row = connection.execute(
                    "SELECT * FROM execution_previews "
                    "WHERE execution_preview_id = ?",
                    (grant.execution_preview_id,),
                ).fetchone()
            if not error and row is None:
                error = "执行预览不存在"
            elif not error and row["status"] != "approved":
                error = "一次性批准已经使用、失效或不在可执行状态"
            elif not error and (
                row["approval_expires_at"] <= now or grant.expires_at <= now
            ):
                error = "一次性批准已经过期"
            elif not error and not hmac.compare_digest(
                str(row["approval_token_hash"]),
                _token_hash(grant.token),
            ):
                error = "一次性批准凭证无效"
            elif not error and not all(
                (
                    hmac.compare_digest(str(row["binding_hash"]), binding),
                    hmac.compare_digest(str(row["page_snapshot_hash"]), page_snapshot),
                    hmac.compare_digest(str(row["final_control_hash"]), control_hash),
                    hmac.compare_digest(grant.binding_hash, binding),
                    hmac.compare_digest(grant.page_snapshot_hash, page_snapshot),
                    hmac.compare_digest(grant.final_control_hash, control_hash),
                )
            ):
                error = "岗位、页面或最终控件已变化，必须重新生成预览"
            elif not error:
                cursor = connection.execute(
                    """
                    UPDATE execution_previews
                    SET status = 'consumed', consumed_at = ?, updated_at = ?,
                        approval_token_hash = ''
                    WHERE execution_preview_id = ? AND status = 'approved'
                    """,
                    (now, now, grant.execution_preview_id),
                )
                if cursor.rowcount != 1:
                    error = "一次性批准发生并发消费，必须人工检查"
                else:
                    updated = connection.execute(
                        "SELECT * FROM execution_previews WHERE execution_preview_id = ?",
                        (grant.execution_preview_id,),
                    ).fetchone()
                    public = self._public_payload(
                        updated,
                        global_external_writes_enabled=True,
                    )
        if error:
            raise PermissionError(error)
        return public

    def record_outcome(
        self,
        execution_preview_id: str,
        *,
        outcome: str,
        confirmed: bool,
    ) -> dict[str, object]:
        normalized_outcome = " ".join(outcome.split())[:1000]
        if not normalized_outcome:
            raise ValueError("执行结果不能为空")
        now = _utc_text()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM execution_previews WHERE execution_preview_id = ?",
                (execution_preview_id.strip(),),
            ).fetchone()
            if row is None:
                raise ValueError("执行预览不存在")
            if row["status"] != "consumed":
                raise ValueError("只有已经消费一次性批准的动作才能记录结果")
            status = "succeeded" if confirmed else "manual_review"
            connection.execute(
                """
                UPDATE execution_previews
                SET status = ?, outcome = ?, completed_at = ?, updated_at = ?,
                    review_reason = CASE
                        WHEN ? = 1 THEN ''
                        ELSE 'submit_outcome_not_confirmed'
                    END
                WHERE execution_preview_id = ? AND status = 'consumed'
                """,
                (
                    status,
                    normalized_outcome,
                    now,
                    now,
                    int(confirmed),
                    execution_preview_id.strip(),
                ),
            )
            updated = connection.execute(
                "SELECT * FROM execution_previews WHERE execution_preview_id = ?",
                (execution_preview_id.strip(),),
            ).fetchone()
        return self._public_payload(updated)

    def reconcile_manual_review_outcome(
        self,
        execution_preview_id: str,
        *,
        outcome: str,
        confirmed: bool,
    ) -> dict[str, object]:
        """Record an explicit human reconciliation of an ambiguous submission."""

        normalized_outcome = " ".join(outcome.split())[:1000]
        if not normalized_outcome:
            raise ValueError("人工对账结果不能为空")
        now = _utc_text()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM execution_previews WHERE execution_preview_id = ?",
                (execution_preview_id.strip(),),
            ).fetchone()
            if row is None:
                raise ValueError("执行预览不存在")
            if row["status"] != "manual_review":
                raise ValueError("只有待人工对账的动作才能补录结果")
            status = "succeeded" if confirmed else "failed"
            connection.execute(
                """
                UPDATE execution_previews
                SET status = ?, outcome = ?, completed_at = ?, updated_at = ?,
                    review_reason = ''
                WHERE execution_preview_id = ? AND status = 'manual_review'
                """,
                (
                    status,
                    normalized_outcome,
                    now,
                    now,
                    execution_preview_id.strip(),
                ),
            )
            updated = connection.execute(
                "SELECT * FROM execution_previews WHERE execution_preview_id = ?",
                (execution_preview_id.strip(),),
            ).fetchone()
        return self._public_payload(updated)

    def get(self, execution_preview_id: str) -> dict[str, object] | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM execution_previews WHERE execution_preview_id = ?",
                (execution_preview_id.strip(),),
            ).fetchone()
        return self._public_payload(row) if row is not None else None

    def _public_payload(
        self,
        row: sqlite3.Row,
        *,
        global_external_writes_enabled: bool | None = None,
    ) -> dict[str, object]:
        enabled = global_external_writes_enabled
        if enabled is None:
            with self._connect() as connection:
                enabled = self._global_external_writes_enabled(connection)
        return {
            "executionPreviewId": row["execution_preview_id"],
            "requestPreviewId": row["request_preview_id"],
            "bindingHash": row["binding_hash"],
            "pageSnapshotHash": row["page_snapshot_hash"],
            "finalControlHash": row["final_control_hash"],
            "targetUrl": row["target_url"],
            "finalControl": json.loads(row["final_control_json"]),
            "ready": bool(row["ready"]),
            "status": row["status"],
            "approvalExpiresAt": row["approval_expires_at"],
            "approvedAt": row["approved_at"],
            "consumedAt": row["consumed_at"],
            "completedAt": row["completed_at"],
            "outcome": row["outcome"],
            "reviewReason": row["review_reason"],
            "createdAt": row["created_at"],
            "updatedAt": row["updated_at"],
            "liveSubmitEnabled": row["status"] == "approved" and enabled,
            "globalExternalWritesEnabled": enabled,
            "authorizationMode": row["authorization_mode"],
            "campaignId": row["campaign_id"],
        }

    @staticmethod
    def _campaign_payload(row: sqlite3.Row) -> dict[str, object]:
        return {
            "campaignId": row["campaign_id"],
            "pluginName": row["plugin_name"],
            "allowedDomain": row["allowed_domain"],
            "jobTitleTerms": json.loads(row["job_title_terms_json"]),
            "expiresAt": row["expires_at"],
            "maxApplications": int(row["max_applications"]),
            "maxHrMessages": int(row["max_hr_messages"]),
            "reservedApplications": int(row["reserved_applications"]),
            "reservedHrMessages": int(row["reserved_hr_messages"]),
            "status": row["status"],
            "createdAt": row["created_at"],
            "updatedAt": row["updated_at"],
        }
