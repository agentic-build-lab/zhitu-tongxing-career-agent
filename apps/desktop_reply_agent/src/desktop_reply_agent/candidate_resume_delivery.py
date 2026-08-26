from __future__ import annotations

import json
import re
import shutil
import sqlite3
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from typing import Any
from uuid import uuid4

RESUME_DELIVERY_SCHEMA_VERSION = 2
RESUME_DELIVERY_CONTRACT_VERSION = "candidate_resume_delivery_v2"
ALLOWED_RESUME_SUFFIXES = frozenset({".pdf", ".docx"})
MAX_RESUME_BYTES = 10 * 1024 * 1024
_INVALID_FILENAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_RECRUITER_SUFFIX = re.compile(
    r"(?:招聘专员|招聘经理|人事经理|HRBP|HR|先生|女士)$",
    flags=re.IGNORECASE,
)


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def canonical_json(value: object) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def _immutable_reply_binding_hash(value: dict[str, object]) -> str:
    required = (
        "replyId",
        "opportunityId",
        "platformId",
        "accountScope",
        "conversationId",
        "triggerMessageFingerprint",
        "triggerMessageKey",
        "artifactId",
        "planId",
        "resumeRevisionId",
        "artifactSha256",
        "displayFilename",
    )
    immutable = {key: str(value.get(key, "")).strip() for key in required}
    return sha256(canonical_json(immutable).encode("utf-8")).hexdigest()


def file_sha256(path: Path) -> str:
    digest = sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _clean_filename_part(value: object, *, maximum: int) -> str:
    normalized = " ".join(str(value or "").split()).strip(" .-_—｜|()（）[]【】")
    normalized = _INVALID_FILENAME.sub("", normalized)
    normalized = _RECRUITER_SUFFIX.sub("", normalized).strip(" .-_—｜|")
    if len(normalized) > maximum:
        normalized = normalized[:maximum].rstrip(" .-_—｜|")
    return normalized


def resume_delivery_filename(
    company_name: object,
    job_title: object,
    suffix: object = ".pdf",
) -> str:
    """Build a stable Chinese platform-visible name without numeric counters.

    Recruiter names never participate in the name.  The immutable artifact hash
    remains the real identity; this name is only the platform-visible label.
    """

    normalized_suffix = str(suffix or ".pdf").strip().casefold()
    if not normalized_suffix.startswith("."):
        normalized_suffix = "." + normalized_suffix
    if normalized_suffix not in ALLOWED_RESUME_SUFFIXES:
        raise ValueError("简历文件名只支持PDF或DOCX")
    company = _clean_filename_part(company_name, maximum=32)
    job = _clean_filename_part(job_title, maximum=36)
    if not company and not job:
        return f"简历{normalized_suffix}"
    if not company or not job:
        raise ValueError("岗位专属简历文件名必须包含公司和岗位")
    return f"简历（{company}-{job}）{normalized_suffix}"


@dataclass(frozen=True, slots=True)
class ResumeInventoryObservation:
    platform_id: str
    account_scope: str
    capacity: int
    reserve_slots: int
    active_count: int
    sent_copy_retained_after_delete: bool | None
    observed_at: str = field(default_factory=utc_now_iso)

    def validate(self) -> None:
        if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{1,63}", self.platform_id):
            raise ValueError("platform_id格式无效")
        if not self.account_scope.startswith("project_browser_profile:"):
            raise ValueError("简历库存必须绑定项目专用浏览器账号范围")
        if not 1 <= self.capacity <= 100:
            raise ValueError("平台简历容量必须在1至100之间")
        if not 0 <= self.reserve_slots < self.capacity:
            raise ValueError("预留槽位必须小于平台容量")
        if not 0 <= self.active_count <= self.capacity:
            raise ValueError("平台当前简历数量超出容量")
        if self.sent_copy_retained_after_delete not in {True, False, None}:
            raise ValueError("删除后已发附件保留语义必须为真、假或未知")
        datetime.fromisoformat(self.observed_at.replace("Z", "+00:00"))

    @property
    def target_active_count(self) -> int:
        return self.capacity - self.reserve_slots


@dataclass(frozen=True, slots=True)
class ResumeDeliveryArtifact:
    artifact_id: str
    opportunity_id: str
    resume_revision_id: str
    company_name: str
    job_title: str
    display_filename: str
    staged_path: str
    sha256: str
    size_bytes: int
    source_content_hash: str
    opportunity_source_fingerprint: str
    analysis_context_fingerprint: str
    created_at: str = field(default_factory=utc_now_iso)

    def validate(self) -> None:
        if not self.artifact_id.startswith("resume_delivery_artifact_"):
            raise ValueError("简历交付产物标识无效")
        if not all(
            str(value).strip()
            for value in (
                self.opportunity_id,
                self.resume_revision_id,
                self.company_name,
                self.job_title,
                self.display_filename,
                self.staged_path,
                self.source_content_hash,
                self.opportunity_source_fingerprint,
                self.analysis_context_fingerprint,
            )
        ):
            raise ValueError("简历交付产物缺少岗位或事实绑定")
        if not re.fullmatch(r"[0-9a-f]{64}", self.sha256):
            raise ValueError("简历交付产物哈希无效")
        if not 0 < self.size_bytes <= MAX_RESUME_BYTES:
            raise ValueError("简历交付产物大小无效")
        path = Path(self.staged_path).resolve(strict=True)
        if path.suffix.casefold() not in ALLOWED_RESUME_SUFFIXES:
            raise ValueError("简历交付产物格式无效")
        if path.name != self.display_filename:
            raise ValueError("简历交付路径与平台可见文件名不一致")
        if path.stat().st_size != self.size_bytes or file_sha256(path) != self.sha256:
            raise ValueError("简历交付产物字节已经变化")

    def to_dict(self) -> dict[str, Any]:
        self.validate()
        return {
            **asdict(self),
            "contractVersion": RESUME_DELIVERY_CONTRACT_VERSION,
        }


@dataclass(frozen=True, slots=True)
class ResumeSlotRecord:
    platform_id: str
    account_scope: str
    remote_resume_id: str
    artifact_id: str
    display_filename: str
    sha256: str
    state: str
    sent_confirmed: bool
    pending_recruiter_request: bool
    uploaded_at: str
    last_sent_at: str = ""

    def validate(self) -> None:
        if self.state not in {"active", "delete_pending", "deleted", "unknown"}:
            raise ValueError("平台简历槽位状态无效")
        if not all(
            str(value).strip()
            for value in (
                self.platform_id,
                self.account_scope,
                self.remote_resume_id,
                self.artifact_id,
                self.display_filename,
                self.sha256,
                self.uploaded_at,
            )
        ):
            raise ValueError("平台简历槽位缺少绑定")
        if not re.fullmatch(r"[0-9a-f]{64}", self.sha256):
            raise ValueError("平台简历槽位哈希无效")


@dataclass(frozen=True, slots=True)
class ResumeCapacityPlan:
    plan_id: str
    platform_id: str
    account_scope: str
    artifact_id: str
    action: str
    eviction_remote_resume_ids: tuple[str, ...]
    active_before: int
    active_after: int
    capacity: int
    reserve_slots: int
    blocked_reason: str = ""

    @property
    def executable(self) -> bool:
        return not self.blocked_reason

    def to_dict(self) -> dict[str, Any]:
        return {
            **asdict(self),
            "eviction_remote_resume_ids": list(self.eviction_remote_resume_ids),
            "executable": self.executable,
            "contractVersion": RESUME_DELIVERY_CONTRACT_VERSION,
            "externalWritePerformed": False,
        }


class CandidateResumeDeliveryStore:
    """Durable truth for local artifacts and platform resume slots.

    This store records plans and confirmed observations.  It never controls a
    recruiting platform itself.
    """

    def __init__(self, database_path: Path | str) -> None:
        self.database_path = Path(database_path)
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self._backup_before_migration()
        self._ensure_schema()

    def _backup_before_migration(self) -> None:
        if not self.database_path.is_file() or self.database_path.stat().st_size == 0:
            return
        source = sqlite3.connect(self.database_path, timeout=10)
        try:
            version = int(source.execute("PRAGMA user_version").fetchone()[0])
            if version >= RESUME_DELIVERY_SCHEMA_VERSION:
                return
            if [str(row[0]) for row in source.execute("PRAGMA quick_check")] != ["ok"]:
                raise RuntimeError("简历交付数据库完整性检查未通过，已停止迁移")
            timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
            target = (
                self.database_path.parent
                / "backups"
                / (
                    f"{self.database_path.stem}_before_v"
                    f"{RESUME_DELIVERY_SCHEMA_VERSION}_{timestamp}.sqlite3"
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
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 10000")
        return connection

    def _ensure_schema(self) -> None:
        with self._connect() as connection:
            version = int(connection.execute("PRAGMA user_version").fetchone()[0])
            if version not in {0, 1, RESUME_DELIVERY_SCHEMA_VERSION}:
                raise RuntimeError("简历交付数据库版本不兼容")
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS resume_delivery_inventory (
                    platform_id TEXT NOT NULL,
                    account_scope TEXT NOT NULL,
                    capacity INTEGER NOT NULL,
                    reserve_slots INTEGER NOT NULL,
                    active_count INTEGER NOT NULL,
                    delete_retains_sent_copy INTEGER,
                    observed_at TEXT NOT NULL,
                    revision INTEGER NOT NULL,
                    PRIMARY KEY(platform_id, account_scope)
                );
                CREATE TABLE IF NOT EXISTS resume_delivery_artifacts (
                    artifact_id TEXT PRIMARY KEY,
                    opportunity_id TEXT NOT NULL,
                    resume_revision_id TEXT NOT NULL,
                    company_name TEXT NOT NULL,
                    job_title TEXT NOT NULL,
                    display_filename TEXT NOT NULL,
                    staged_path TEXT NOT NULL,
                    sha256 TEXT NOT NULL,
                    size_bytes INTEGER NOT NULL,
                    source_content_hash TEXT NOT NULL,
                    opportunity_source_fingerprint TEXT NOT NULL,
                    analysis_context_fingerprint TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    UNIQUE(opportunity_id, resume_revision_id, sha256)
                );
                CREATE TABLE IF NOT EXISTS resume_delivery_slots (
                    platform_id TEXT NOT NULL,
                    account_scope TEXT NOT NULL,
                    remote_resume_id TEXT NOT NULL,
                    artifact_id TEXT NOT NULL,
                    display_filename TEXT NOT NULL,
                    sha256 TEXT NOT NULL,
                    state TEXT NOT NULL,
                    sent_confirmed INTEGER NOT NULL,
                    pending_recruiter_request INTEGER NOT NULL,
                    uploaded_at TEXT NOT NULL,
                    last_sent_at TEXT NOT NULL DEFAULT '',
                    revision INTEGER NOT NULL,
                    PRIMARY KEY(platform_id, account_scope, remote_resume_id),
                    FOREIGN KEY(artifact_id) REFERENCES resume_delivery_artifacts(artifact_id)
                );
                CREATE TABLE IF NOT EXISTS resume_delivery_plans (
                    plan_id TEXT PRIMARY KEY,
                    platform_id TEXT NOT NULL,
                    account_scope TEXT NOT NULL,
                    artifact_id TEXT NOT NULL,
                    action TEXT NOT NULL,
                    eviction_ids_json TEXT NOT NULL,
                    active_before INTEGER NOT NULL,
                    active_after INTEGER NOT NULL,
                    capacity INTEGER NOT NULL,
                    reserve_slots INTEGER NOT NULL,
                    blocked_reason TEXT NOT NULL,
                    state TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY(artifact_id) REFERENCES resume_delivery_artifacts(artifact_id)
                );
                CREATE TABLE IF NOT EXISTS resume_delivery_reply_bindings (
                    reply_id TEXT PRIMARY KEY,
                    opportunity_id TEXT NOT NULL,
                    platform_id TEXT NOT NULL DEFAULT '',
                    account_scope TEXT NOT NULL DEFAULT '',
                    conversation_id TEXT NOT NULL DEFAULT '',
                    trigger_message_fingerprint TEXT NOT NULL DEFAULT '',
                    trigger_message_key TEXT NOT NULL DEFAULT '',
                    artifact_id TEXT NOT NULL,
                    resume_revision_id TEXT NOT NULL DEFAULT '',
                    artifact_sha256 TEXT NOT NULL DEFAULT '',
                    display_filename TEXT NOT NULL DEFAULT '',
                    plan_id TEXT NOT NULL,
                    binding_fingerprint TEXT NOT NULL DEFAULT '',
                    state TEXT NOT NULL,
                    platform_confirmation_ref TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    FOREIGN KEY(artifact_id) REFERENCES resume_delivery_artifacts(artifact_id),
                    FOREIGN KEY(plan_id) REFERENCES resume_delivery_plans(plan_id)
                );
                CREATE TABLE IF NOT EXISTS resume_delivery_events (
                    event_id TEXT PRIMARY KEY,
                    event_kind TEXT NOT NULL,
                    entity_id TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TRIGGER IF NOT EXISTS trg_resume_delivery_events_no_update
                BEFORE UPDATE ON resume_delivery_events
                BEGIN SELECT RAISE(ABORT, 'resume delivery events are append-only'); END;
                CREATE TRIGGER IF NOT EXISTS trg_resume_delivery_events_no_delete
                BEFORE DELETE ON resume_delivery_events
                BEGIN SELECT RAISE(ABORT, 'resume delivery events are append-only'); END;
                CREATE INDEX IF NOT EXISTS idx_resume_delivery_slots_active
                ON resume_delivery_slots(platform_id, account_scope, state, uploaded_at);
                CREATE INDEX IF NOT EXISTS idx_resume_delivery_artifacts_opportunity
                ON resume_delivery_artifacts(opportunity_id, created_at);
                """
            )
            binding_columns = {
                str(row["name"])
                for row in connection.execute(
                    "PRAGMA table_info(resume_delivery_reply_bindings)"
                ).fetchall()
            }
            binding_definitions = {
                "platform_id": "TEXT NOT NULL DEFAULT ''",
                "account_scope": "TEXT NOT NULL DEFAULT ''",
                "conversation_id": "TEXT NOT NULL DEFAULT ''",
                "trigger_message_fingerprint": "TEXT NOT NULL DEFAULT ''",
                "trigger_message_key": "TEXT NOT NULL DEFAULT ''",
                "resume_revision_id": "TEXT NOT NULL DEFAULT ''",
                "artifact_sha256": "TEXT NOT NULL DEFAULT ''",
                "display_filename": "TEXT NOT NULL DEFAULT ''",
                "binding_fingerprint": "TEXT NOT NULL DEFAULT ''",
                "platform_confirmation_ref": "TEXT NOT NULL DEFAULT ''",
            }
            for name, definition in binding_definitions.items():
                if name not in binding_columns:
                    connection.execute(
                        "ALTER TABLE resume_delivery_reply_bindings "
                        f"ADD COLUMN {name} {definition}"
                    )
            legacy_rows = connection.execute(
                """
                SELECT b.reply_id, b.state, b.artifact_id, b.plan_id,
                       a.resume_revision_id, a.sha256, a.display_filename,
                       p.platform_id, p.account_scope
                FROM resume_delivery_reply_bindings b
                JOIN resume_delivery_artifacts a ON a.artifact_id = b.artifact_id
                JOIN resume_delivery_plans p ON p.plan_id = b.plan_id
                WHERE b.binding_fingerprint = ''
                """
            ).fetchall()
            for row in legacy_rows:
                connection.execute(
                    """
                    UPDATE resume_delivery_reply_bindings
                    SET platform_id = ?, account_scope = ?,
                        resume_revision_id = ?, artifact_sha256 = ?,
                        display_filename = ?, state = 'legacy_incomplete'
                    WHERE reply_id = ?
                    """,
                    (
                        row["platform_id"],
                        row["account_scope"],
                        row["resume_revision_id"],
                        row["sha256"],
                        row["display_filename"],
                        row["reply_id"],
                    ),
                )
            connection.executescript(
                """
                CREATE UNIQUE INDEX IF NOT EXISTS idx_resume_reply_binding_fingerprint
                ON resume_delivery_reply_bindings(binding_fingerprint)
                WHERE binding_fingerprint <> '';
                CREATE INDEX IF NOT EXISTS idx_resume_reply_exact_message
                ON resume_delivery_reply_bindings(
                    platform_id, account_scope, conversation_id,
                    trigger_message_key, state
                );
                """
            )
            connection.execute(
                f"PRAGMA user_version = {RESUME_DELIVERY_SCHEMA_VERSION}"
            )

    @staticmethod
    def _event(
        connection: sqlite3.Connection,
        event_kind: str,
        entity_id: str,
        payload: dict[str, Any],
    ) -> None:
        connection.execute(
            """
            INSERT INTO resume_delivery_events(
                event_id, event_kind, entity_id, payload_json, created_at
            ) VALUES (?, ?, ?, ?, ?)
            """,
            (
                "resume_delivery_event_" + uuid4().hex,
                event_kind,
                entity_id,
                canonical_json(payload),
                utc_now_iso(),
            ),
        )

    def record_inventory(self, observation: ResumeInventoryObservation) -> None:
        observation.validate()
        retained = (
            None
            if observation.sent_copy_retained_after_delete is None
            else int(observation.sent_copy_retained_after_delete)
        )
        with self._connect() as connection:
            current = connection.execute(
                """
                SELECT revision FROM resume_delivery_inventory
                WHERE platform_id = ? AND account_scope = ?
                """,
                (observation.platform_id, observation.account_scope),
            ).fetchone()
            revision = int(current[0]) + 1 if current is not None else 1
            connection.execute(
                """
                INSERT INTO resume_delivery_inventory(
                    platform_id, account_scope, capacity, reserve_slots,
                    active_count, delete_retains_sent_copy, observed_at, revision
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(platform_id, account_scope) DO UPDATE SET
                    capacity = excluded.capacity,
                    reserve_slots = excluded.reserve_slots,
                    active_count = excluded.active_count,
                    delete_retains_sent_copy = excluded.delete_retains_sent_copy,
                    observed_at = excluded.observed_at,
                    revision = excluded.revision
                """,
                (
                    observation.platform_id,
                    observation.account_scope,
                    observation.capacity,
                    observation.reserve_slots,
                    observation.active_count,
                    retained,
                    observation.observed_at,
                    revision,
                ),
            )
            self._event(
                connection,
                "inventory_observed",
                f"{observation.platform_id}:{observation.account_scope}",
                asdict(observation),
            )

    def get_inventory(
        self,
        platform_id: str,
        account_scope: str,
    ) -> ResumeInventoryObservation | None:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT * FROM resume_delivery_inventory
                WHERE platform_id = ? AND account_scope = ?
                """,
                (platform_id, account_scope),
            ).fetchone()
        if row is None:
            return None
        raw_retained = row["delete_retains_sent_copy"]
        return ResumeInventoryObservation(
            platform_id=str(row["platform_id"]),
            account_scope=str(row["account_scope"]),
            capacity=int(row["capacity"]),
            reserve_slots=int(row["reserve_slots"]),
            active_count=int(row["active_count"]),
            sent_copy_retained_after_delete=(
                None if raw_retained is None else bool(raw_retained)
            ),
            observed_at=str(row["observed_at"]),
        )

    def add_artifact(self, artifact: ResumeDeliveryArtifact) -> ResumeDeliveryArtifact:
        artifact.validate()
        with self._connect() as connection:
            existing = connection.execute(
                """
                SELECT * FROM resume_delivery_artifacts
                WHERE opportunity_id = ? AND resume_revision_id = ? AND sha256 = ?
                """,
                (artifact.opportunity_id, artifact.resume_revision_id, artifact.sha256),
            ).fetchone()
            if existing is not None:
                return self._artifact_from_row(existing)
            connection.execute(
                """
                INSERT INTO resume_delivery_artifacts VALUES(
                    ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
                )
                """,
                (
                    artifact.artifact_id,
                    artifact.opportunity_id,
                    artifact.resume_revision_id,
                    artifact.company_name,
                    artifact.job_title,
                    artifact.display_filename,
                    artifact.staged_path,
                    artifact.sha256,
                    artifact.size_bytes,
                    artifact.source_content_hash,
                    artifact.opportunity_source_fingerprint,
                    artifact.analysis_context_fingerprint,
                    artifact.created_at,
                ),
            )
            self._event(
                connection,
                "artifact_registered",
                artifact.artifact_id,
                artifact.to_dict(),
            )
        return artifact

    @staticmethod
    def _artifact_from_row(row: sqlite3.Row) -> ResumeDeliveryArtifact:
        return ResumeDeliveryArtifact(
            artifact_id=str(row["artifact_id"]),
            opportunity_id=str(row["opportunity_id"]),
            resume_revision_id=str(row["resume_revision_id"]),
            company_name=str(row["company_name"]),
            job_title=str(row["job_title"]),
            display_filename=str(row["display_filename"]),
            staged_path=str(row["staged_path"]),
            sha256=str(row["sha256"]),
            size_bytes=int(row["size_bytes"]),
            source_content_hash=str(row["source_content_hash"]),
            opportunity_source_fingerprint=str(row["opportunity_source_fingerprint"]),
            analysis_context_fingerprint=str(row["analysis_context_fingerprint"]),
            created_at=str(row["created_at"]),
        )

    def get_artifact(self, artifact_id: str) -> ResumeDeliveryArtifact | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM resume_delivery_artifacts WHERE artifact_id = ?",
                (artifact_id,),
            ).fetchone()
        return self._artifact_from_row(row) if row is not None else None

    def latest_artifact_for_opportunity(
        self,
        opportunity_id: str,
    ) -> ResumeDeliveryArtifact | None:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT * FROM resume_delivery_artifacts
                WHERE opportunity_id = ?
                ORDER BY created_at DESC, artifact_id DESC
                LIMIT 1
                """,
                (opportunity_id.strip(),),
            ).fetchone()
        return self._artifact_from_row(row) if row is not None else None

    def upsert_slot(self, slot: ResumeSlotRecord, *, event_kind: str) -> None:
        slot.validate()
        with self._connect() as connection:
            current = connection.execute(
                """
                SELECT revision FROM resume_delivery_slots
                WHERE platform_id = ? AND account_scope = ? AND remote_resume_id = ?
                """,
                (slot.platform_id, slot.account_scope, slot.remote_resume_id),
            ).fetchone()
            revision = int(current[0]) + 1 if current is not None else 1
            connection.execute(
                """
                INSERT INTO resume_delivery_slots(
                    platform_id, account_scope, remote_resume_id, artifact_id,
                    display_filename, sha256, state, sent_confirmed,
                    pending_recruiter_request, uploaded_at, last_sent_at, revision
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(platform_id, account_scope, remote_resume_id) DO UPDATE SET
                    artifact_id = excluded.artifact_id,
                    display_filename = excluded.display_filename,
                    sha256 = excluded.sha256,
                    state = excluded.state,
                    sent_confirmed = excluded.sent_confirmed,
                    pending_recruiter_request = excluded.pending_recruiter_request,
                    uploaded_at = excluded.uploaded_at,
                    last_sent_at = excluded.last_sent_at,
                    revision = excluded.revision
                """,
                (
                    slot.platform_id,
                    slot.account_scope,
                    slot.remote_resume_id,
                    slot.artifact_id,
                    slot.display_filename,
                    slot.sha256,
                    slot.state,
                    int(slot.sent_confirmed),
                    int(slot.pending_recruiter_request),
                    slot.uploaded_at,
                    slot.last_sent_at,
                    revision,
                ),
            )
            self._event(connection, event_kind, slot.remote_resume_id, asdict(slot))

    def list_slots(
        self, platform_id: str, account_scope: str
    ) -> list[ResumeSlotRecord]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT * FROM resume_delivery_slots
                WHERE platform_id = ? AND account_scope = ?
                ORDER BY uploaded_at, remote_resume_id
                """,
                (platform_id, account_scope),
            ).fetchall()
        return [
            ResumeSlotRecord(
                platform_id=str(row["platform_id"]),
                account_scope=str(row["account_scope"]),
                remote_resume_id=str(row["remote_resume_id"]),
                artifact_id=str(row["artifact_id"]),
                display_filename=str(row["display_filename"]),
                sha256=str(row["sha256"]),
                state=str(row["state"]),
                sent_confirmed=bool(row["sent_confirmed"]),
                pending_recruiter_request=bool(row["pending_recruiter_request"]),
                uploaded_at=str(row["uploaded_at"]),
                last_sent_at=str(row["last_sent_at"]),
            )
            for row in rows
        ]

    def set_artifact_pending_request(
        self,
        *,
        platform_id: str,
        account_scope: str,
        artifact_id: str,
        pending: bool,
        reply_id: str,
    ) -> int:
        """Protect every active remote copy used by an open resume request."""

        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT remote_resume_id FROM resume_delivery_slots
                WHERE platform_id = ? AND account_scope = ?
                  AND artifact_id = ? AND state = 'active'
                """,
                (platform_id.strip(), account_scope.strip(), artifact_id.strip()),
            ).fetchall()
            if not rows:
                return 0
            connection.execute(
                """
                UPDATE resume_delivery_slots
                SET pending_recruiter_request = ?, revision = revision + 1
                WHERE platform_id = ? AND account_scope = ?
                  AND artifact_id = ? AND state = 'active'
                """,
                (
                    int(pending),
                    platform_id.strip(),
                    account_scope.strip(),
                    artifact_id.strip(),
                ),
            )
            self._event(
                connection,
                (
                    "artifact_pending_request_set"
                    if pending
                    else "artifact_pending_request_cleared"
                ),
                artifact_id.strip(),
                {
                    "artifactId": artifact_id.strip(),
                    "platformId": platform_id.strip(),
                    "accountScope": account_scope.strip(),
                    "replyId": reply_id.strip(),
                    "remoteResumeIds": [str(row[0]) for row in rows],
                },
            )
            return len(rows)

    def save_plan(self, plan: ResumeCapacityPlan) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO resume_delivery_plans VALUES(
                    ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'prepared', ?
                )
                """,
                (
                    plan.plan_id,
                    plan.platform_id,
                    plan.account_scope,
                    plan.artifact_id,
                    plan.action,
                    canonical_json(list(plan.eviction_remote_resume_ids)),
                    plan.active_before,
                    plan.active_after,
                    plan.capacity,
                    plan.reserve_slots,
                    plan.blocked_reason,
                    utc_now_iso(),
                ),
            )
            self._event(
                connection, "capacity_plan_prepared", plan.plan_id, plan.to_dict()
            )

    def get_plan_scope(self, plan_id: str) -> tuple[str, str] | None:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT platform_id, account_scope
                FROM resume_delivery_plans WHERE plan_id = ?
                """,
                (plan_id.strip(),),
            ).fetchone()
        if row is None:
            return None
        return str(row["platform_id"]), str(row["account_scope"])

    def get_plan(self, plan_id: str) -> ResumeCapacityPlan | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM resume_delivery_plans WHERE plan_id = ?",
                (plan_id.strip(),),
            ).fetchone()
        if row is None:
            return None
        raw_evictions = json.loads(str(row["eviction_ids_json"]))
        evictions = (
            tuple(str(item) for item in raw_evictions)
            if isinstance(raw_evictions, list)
            else ()
        )
        return ResumeCapacityPlan(
            plan_id=str(row["plan_id"]),
            platform_id=str(row["platform_id"]),
            account_scope=str(row["account_scope"]),
            artifact_id=str(row["artifact_id"]),
            action=str(row["action"]),
            eviction_remote_resume_ids=evictions,
            active_before=int(row["active_before"]),
            active_after=int(row["active_after"]),
            capacity=int(row["capacity"]),
            reserve_slots=int(row["reserve_slots"]),
            blocked_reason=str(row["blocked_reason"]),
        )

    def bind_reply(
        self,
        *,
        reply_id: str,
        opportunity_id: str,
        platform_id: str,
        account_scope: str,
        conversation_id: str,
        trigger_message_fingerprint: str,
        trigger_message_key: str,
        artifact_id: str,
        plan_id: str,
    ) -> None:
        normalized = {
            "replyId": reply_id.strip(),
            "opportunityId": opportunity_id.strip(),
            "platformId": platform_id.strip(),
            "accountScope": account_scope.strip(),
            "conversationId": conversation_id.strip(),
            "triggerMessageFingerprint": trigger_message_fingerprint.strip().casefold(),
            "triggerMessageKey": trigger_message_key.strip().casefold(),
            "artifactId": artifact_id.strip(),
            "planId": plan_id.strip(),
        }
        if not all(normalized.values()):
            raise ValueError("招聘者简历请求缺少账号、会话、消息或附件绑定")
        if not re.fullmatch(r"[0-9a-f]{64}", normalized["triggerMessageFingerprint"]):
            raise ValueError("招聘者简历请求消息指纹无效")
        if not re.fullmatch(r"[0-9a-f]{64}", normalized["triggerMessageKey"]):
            raise ValueError("招聘者简历请求复合消息键无效")
        with self._connect() as connection:
            artifact = connection.execute(
                "SELECT * FROM resume_delivery_artifacts WHERE artifact_id = ?",
                (normalized["artifactId"],),
            ).fetchone()
            plan = connection.execute(
                "SELECT * FROM resume_delivery_plans WHERE plan_id = ?",
                (normalized["planId"],),
            ).fetchone()
            if artifact is None or plan is None:
                raise ValueError("招聘者简历请求绑定的交付产物或容量计划不存在")
            if str(artifact["opportunity_id"]) != normalized["opportunityId"]:
                raise ValueError("简历交付产物与招聘者请求岗位不一致")
            if (
                str(plan["artifact_id"]) != normalized["artifactId"]
                or str(plan["platform_id"]) != normalized["platformId"]
                or str(plan["account_scope"]) != normalized["accountScope"]
                or str(plan["blocked_reason"])
            ):
                raise ValueError("简历容量计划与账号、产物或可执行状态不一致")
            immutable = {
                **normalized,
                "resumeRevisionId": str(artifact["resume_revision_id"]),
                "artifactSha256": str(artifact["sha256"]),
                "displayFilename": str(artifact["display_filename"]),
            }
            binding_fingerprint = _immutable_reply_binding_hash(immutable)
            existing = connection.execute(
                """
                SELECT binding_fingerprint
                FROM resume_delivery_reply_bindings WHERE reply_id = ?
                """,
                (normalized["replyId"],),
            ).fetchone()
            if existing is not None:
                if str(existing["binding_fingerprint"]) != binding_fingerprint:
                    raise ValueError("招聘者简历请求已经绑定到另一不可变交付产物")
                return
            connection.execute(
                """
                INSERT INTO resume_delivery_reply_bindings(
                    reply_id, opportunity_id, platform_id, account_scope,
                    conversation_id, trigger_message_fingerprint,
                    trigger_message_key, artifact_id, resume_revision_id,
                    artifact_sha256, display_filename, plan_id,
                    binding_fingerprint, state, platform_confirmation_ref,
                    created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                          'prepared', '', ?)
                """,
                (
                    normalized["replyId"],
                    normalized["opportunityId"],
                    normalized["platformId"],
                    normalized["accountScope"],
                    normalized["conversationId"],
                    normalized["triggerMessageFingerprint"],
                    normalized["triggerMessageKey"],
                    normalized["artifactId"],
                    immutable["resumeRevisionId"],
                    immutable["artifactSha256"],
                    immutable["displayFilename"],
                    normalized["planId"],
                    binding_fingerprint,
                    utc_now_iso(),
                ),
            )
            self._event(
                connection,
                "reply_attachment_bound",
                reply_id.strip(),
                {
                    **immutable,
                    "bindingFingerprint": binding_fingerprint,
                },
            )

    def get_reply_binding(self, reply_id: str) -> dict[str, str] | None:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT *
                FROM resume_delivery_reply_bindings WHERE reply_id = ?
                """,
                (reply_id.strip(),),
            ).fetchone()
        if row is None:
            return None
        return {key: str(row[key]) for key in row.keys()}

    def list_reply_bindings(
        self,
        *,
        platform_id: str = "",
        account_scope: str = "",
        limit: int = 200,
    ) -> list[dict[str, str]]:
        clauses: list[str] = []
        parameters: list[object] = []
        if platform_id.strip():
            clauses.append("platform_id = ?")
            parameters.append(platform_id.strip())
        if account_scope.strip():
            clauses.append("account_scope = ?")
            parameters.append(account_scope.strip())
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        parameters.append(max(1, min(int(limit), 1000)))
        with self._connect() as connection:
            rows = connection.execute(
                f"""
                SELECT * FROM resume_delivery_reply_bindings
                {where}
                ORDER BY created_at DESC, reply_id DESC
                LIMIT ?
                """,
                parameters,
            ).fetchall()
        return [{key: str(row[key]) for key in row.keys()} for row in rows]

    def mark_reply_outcome(
        self,
        reply_id: str,
        *,
        state: str,
        platform_confirmation_ref: str = "",
    ) -> bool:
        if state not in {"sent_confirmed", "unknown"}:
            raise ValueError("简历回复交付结果状态无效")
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT state FROM resume_delivery_reply_bindings
                WHERE reply_id = ?
                """,
                (reply_id.strip(),),
            ).fetchone()
            if row is None:
                return False
            current = str(row["state"])
            if current == "sent_confirmed":
                return True
            if current == "unknown" and state != "unknown":
                raise ValueError("结果不明确的简历外写禁止自动改判或重试")
            if state == "sent_confirmed" and not platform_confirmation_ref.strip():
                raise ValueError("简历附件发送确认必须包含平台回显引用")
            if current not in {"prepared", state}:
                raise ValueError("简历附件交付状态不允许继续外写")
            connection.execute(
                """
                UPDATE resume_delivery_reply_bindings
                SET state = ?, platform_confirmation_ref = ?
                WHERE reply_id = ? AND state = ?
                """,
                (
                    state,
                    platform_confirmation_ref.strip()[:500],
                    reply_id.strip(),
                    current,
                ),
            )
            self._event(
                connection,
                "reply_attachment_" + state,
                reply_id.strip(),
                {
                    "replyId": reply_id.strip(),
                    "fromState": current,
                    "toState": state,
                    "platformConfirmationRef": platform_confirmation_ref.strip(),
                    "automaticRetryAllowed": False,
                },
            )
        return True


class CandidateResumeDeliveryService:
    def __init__(
        self,
        store: CandidateResumeDeliveryStore,
        *,
        staging_root: Path | str,
    ) -> None:
        self.store = store
        self.staging_root = Path(staging_root).resolve()
        self.staging_root.mkdir(parents=True, exist_ok=True)

    def stage_artifact(
        self,
        source_path: Path | str,
        *,
        opportunity_id: str,
        resume_revision_id: str,
        company_name: str,
        job_title: str,
        source_content_hash: str,
        opportunity_source_fingerprint: str,
        analysis_context_fingerprint: str,
    ) -> ResumeDeliveryArtifact:
        source = Path(source_path).resolve(strict=True)
        suffix = source.suffix.casefold()
        if suffix not in ALLOWED_RESUME_SUFFIXES:
            raise ValueError("平台交付简历只允许PDF或DOCX")
        size = source.stat().st_size
        if not 0 < size <= MAX_RESUME_BYTES:
            raise ValueError("平台交付简历必须大于0字节且不能超过10MB")
        digest = file_sha256(source)
        display_name = resume_delivery_filename(company_name, job_title, suffix)
        target_directory = (self.staging_root / digest).resolve()
        if not target_directory.is_relative_to(self.staging_root):
            raise ValueError("简历交付暂存路径越界")
        target_directory.mkdir(parents=True, exist_ok=True)
        target = target_directory / display_name
        if target.exists():
            if file_sha256(target) != digest:
                raise ValueError("同名简历交付产物与不可变哈希冲突")
        else:
            temporary = target.with_suffix(target.suffix + ".tmp")
            shutil.copyfile(source, temporary)
            if file_sha256(temporary) != digest:
                temporary.unlink(missing_ok=True)
                raise RuntimeError("简历交付暂存写入后哈希不一致")
            temporary.replace(target)
        artifact = ResumeDeliveryArtifact(
            artifact_id="resume_delivery_artifact_" + uuid4().hex,
            opportunity_id=opportunity_id.strip(),
            resume_revision_id=resume_revision_id.strip(),
            company_name=" ".join(company_name.split()),
            job_title=" ".join(job_title.split()),
            display_filename=display_name,
            staged_path=str(target),
            sha256=digest,
            size_bytes=size,
            source_content_hash=source_content_hash.strip(),
            opportunity_source_fingerprint=opportunity_source_fingerprint.strip(),
            analysis_context_fingerprint=analysis_context_fingerprint.strip(),
        )
        return self.store.add_artifact(artifact)

    def plan_capacity(
        self,
        *,
        platform_id: str,
        account_scope: str,
        artifact_id: str,
    ) -> ResumeCapacityPlan:
        artifact = self.store.get_artifact(artifact_id)
        if artifact is None:
            raise ValueError("待上传简历交付产物不存在")
        artifact.validate()
        inventory = self.store.get_inventory(platform_id, account_scope)
        slots = self.store.list_slots(platform_id, account_scope)
        active = [slot for slot in slots if slot.state == "active"]
        existing = next(
            (slot for slot in active if slot.sha256 == artifact.sha256), None
        )
        if existing is not None:
            plan = ResumeCapacityPlan(
                plan_id="resume_capacity_plan_" + uuid4().hex,
                platform_id=platform_id,
                account_scope=account_scope,
                artifact_id=artifact_id,
                action="reuse_existing",
                eviction_remote_resume_ids=(),
                active_before=len(active),
                active_after=len(active),
                capacity=inventory.capacity if inventory else 0,
                reserve_slots=inventory.reserve_slots if inventory else 0,
            )
            self.store.save_plan(plan)
            return plan
        if inventory is None:
            plan = ResumeCapacityPlan(
                plan_id="resume_capacity_plan_" + uuid4().hex,
                platform_id=platform_id,
                account_scope=account_scope,
                artifact_id=artifact_id,
                action="blocked",
                eviction_remote_resume_ids=(),
                active_before=len(active),
                active_after=len(active),
                capacity=0,
                reserve_slots=0,
                blocked_reason="platform_resume_capacity_unknown",
            )
            self.store.save_plan(plan)
            return plan
        # The latest platform observation is authoritative for capacity, while
        # slot records are the deletion-safety ledger.  A mismatch is unsafe.
        if inventory.active_count != len(active):
            plan = ResumeCapacityPlan(
                plan_id="resume_capacity_plan_" + uuid4().hex,
                platform_id=platform_id,
                account_scope=account_scope,
                artifact_id=artifact_id,
                action="blocked",
                eviction_remote_resume_ids=(),
                active_before=inventory.active_count,
                active_after=inventory.active_count,
                capacity=inventory.capacity,
                reserve_slots=inventory.reserve_slots,
                blocked_reason="platform_resume_inventory_mismatch",
            )
            self.store.save_plan(plan)
            return plan
        target = inventory.target_active_count
        eviction_count = max(0, len(active) + 1 - target)
        if eviction_count == 0:
            plan = ResumeCapacityPlan(
                plan_id="resume_capacity_plan_" + uuid4().hex,
                platform_id=platform_id,
                account_scope=account_scope,
                artifact_id=artifact_id,
                action="upload",
                eviction_remote_resume_ids=(),
                active_before=len(active),
                active_after=len(active) + 1,
                capacity=inventory.capacity,
                reserve_slots=inventory.reserve_slots,
            )
            self.store.save_plan(plan)
            return plan
        if inventory.sent_copy_retained_after_delete is not True:
            reason = (
                "platform_delete_would_remove_sent_copy"
                if inventory.sent_copy_retained_after_delete is False
                else "platform_delete_semantics_unknown"
            )
            plan = ResumeCapacityPlan(
                plan_id="resume_capacity_plan_" + uuid4().hex,
                platform_id=platform_id,
                account_scope=account_scope,
                artifact_id=artifact_id,
                action="blocked",
                eviction_remote_resume_ids=(),
                active_before=len(active),
                active_after=len(active),
                capacity=inventory.capacity,
                reserve_slots=inventory.reserve_slots,
                blocked_reason=reason,
            )
            self.store.save_plan(plan)
            return plan
        evictable: list[ResumeSlotRecord] = []
        for slot in active:
            if not slot.sent_confirmed or slot.pending_recruiter_request:
                continue
            local = self.store.get_artifact(slot.artifact_id)
            if local is None:
                continue
            try:
                local.validate()
            except (OSError, ValueError):
                continue
            if local.sha256 == slot.sha256:
                evictable.append(slot)
        if len(evictable) < eviction_count:
            plan = ResumeCapacityPlan(
                plan_id="resume_capacity_plan_" + uuid4().hex,
                platform_id=platform_id,
                account_scope=account_scope,
                artifact_id=artifact_id,
                action="blocked",
                eviction_remote_resume_ids=(),
                active_before=len(active),
                active_after=len(active),
                capacity=inventory.capacity,
                reserve_slots=inventory.reserve_slots,
                blocked_reason="no_replayable_sent_resume_available_for_eviction",
            )
            self.store.save_plan(plan)
            return plan
        chosen = tuple(slot.remote_resume_id for slot in evictable[:eviction_count])
        plan = ResumeCapacityPlan(
            plan_id="resume_capacity_plan_" + uuid4().hex,
            platform_id=platform_id,
            account_scope=account_scope,
            artifact_id=artifact_id,
            action="evict_then_upload",
            eviction_remote_resume_ids=chosen,
            active_before=len(active),
            active_after=len(active) - len(chosen) + 1,
            capacity=inventory.capacity,
            reserve_slots=inventory.reserve_slots,
        )
        self.store.save_plan(plan)
        return plan

    def plan_reply_delivery(
        self,
        *,
        platform_id: str,
        account_scope: str,
        artifact_id: str,
    ) -> ResumeCapacityPlan:
        """Plan the delivery surface used by one recruiter conversation.

        A BOSS chat file is uploaded directly to one bound conversation; it is
        not selected from the account's application-resume library.  Therefore
        it must not be blocked by an unknown library capacity or trigger slot
        eviction.  Existing matching library slots are still marked pending by
        ``prepare_reply_attachment`` so a concurrent cleanup cannot remove a
        copy that may be useful to the open recruiter request.

        Platforms whose application flow selects a stored resume continue to
        use the account-scoped capacity planner.
        """

        if platform_id.strip() != "boss_jobs_candidate":
            return self.plan_capacity(
                platform_id=platform_id,
                account_scope=account_scope,
                artifact_id=artifact_id,
            )
        artifact = self.store.get_artifact(artifact_id)
        if artifact is None:
            raise ValueError("待发送简历交付产物不存在")
        artifact.validate()
        inventory = self.store.get_inventory(platform_id, account_scope)
        active_count = len(
            [
                slot
                for slot in self.store.list_slots(platform_id, account_scope)
                if slot.state == "active"
            ]
        )
        plan = ResumeCapacityPlan(
            plan_id="resume_capacity_plan_" + uuid4().hex,
            platform_id=platform_id.strip(),
            account_scope=account_scope.strip(),
            artifact_id=artifact_id,
            action="direct_conversation_upload",
            eviction_remote_resume_ids=(),
            active_before=active_count,
            active_after=active_count,
            capacity=inventory.capacity if inventory else 0,
            reserve_slots=inventory.reserve_slots if inventory else 0,
        )
        self.store.save_plan(plan)
        return plan

    def attachment_payload(self, artifact_id: str) -> dict[str, object]:
        artifact = self.store.get_artifact(artifact_id)
        if artifact is None:
            raise ValueError("简历交付产物不存在")
        artifact.validate()
        return {
            "available": True,
            "path": artifact.staged_path,
            "sha256": artifact.sha256,
            "sizeBytes": artifact.size_bytes,
            "displayName": artifact.display_filename,
            "artifactId": artifact.artifact_id,
            "blocker": "",
        }

    def prepare_reply_attachment(
        self,
        *,
        reply_id: str,
        opportunity_id: str,
        platform_id: str,
        account_scope: str,
        conversation_id: str,
        message_fingerprint: str,
        message_key: str,
    ) -> dict[str, object]:
        existing = self.store.get_reply_binding(reply_id)
        if existing is not None:
            expected = {
                "opportunity_id": opportunity_id.strip(),
                "platform_id": platform_id.strip(),
                "account_scope": account_scope.strip(),
                "conversation_id": conversation_id.strip(),
                "trigger_message_fingerprint": message_fingerprint.strip().casefold(),
                "trigger_message_key": message_key.strip().casefold(),
            }
            if any(
                str(existing.get(key, "")) != value for key, value in expected.items()
            ):
                raise ValueError("重复准备简历时账号、会话、消息或岗位绑定发生变化")
            if existing.get("state") != "prepared":
                return {
                    "ready": False,
                    "blocker": "reply_attachment_"
                    + str(existing.get("state", "unknown")),
                    "externalWritePerformed": False,
                }
            artifact = self.store.get_artifact(str(existing["artifact_id"]))
            plan = self.store.get_plan(str(existing["plan_id"]))
            if artifact is None or plan is None:
                return {
                    "ready": False,
                    "blocker": "reply_attachment_binding_incomplete",
                    "externalWritePerformed": False,
                }
            artifact.validate()
            if (
                artifact.resume_revision_id != existing.get("resume_revision_id")
                or artifact.sha256 != existing.get("artifact_sha256")
                or artifact.display_filename != existing.get("display_filename")
            ):
                return {
                    "ready": False,
                    "blocker": "reply_attachment_immutable_binding_mismatch",
                    "externalWritePerformed": False,
                }
            return {
                "ready": True,
                "attachment": self.attachment_payload(artifact.artifact_id),
                "capacityPlan": plan.to_dict(),
                "bindingFingerprint": existing.get("binding_fingerprint", ""),
                "externalWritePerformed": False,
            }
        artifact = self.store.latest_artifact_for_opportunity(opportunity_id)
        if artifact is None:
            return {
                "ready": False,
                "blocker": "job_specific_formal_resume_artifact_missing",
                "externalWritePerformed": False,
            }
        artifact.validate()
        plan = self.plan_reply_delivery(
            platform_id=platform_id,
            account_scope=account_scope,
            artifact_id=artifact.artifact_id,
        )
        if not plan.executable:
            return {
                "ready": False,
                "blocker": plan.blocked_reason,
                "capacityPlan": plan.to_dict(),
                "externalWritePerformed": False,
            }
        if plan.action == "evict_then_upload":
            return {
                "ready": False,
                "blocker": "resume_inventory_eviction_adapter_unavailable",
                "capacityPlan": plan.to_dict(),
                "externalWritePerformed": False,
            }
        self.store.bind_reply(
            reply_id=reply_id,
            opportunity_id=opportunity_id,
            platform_id=platform_id,
            account_scope=account_scope,
            conversation_id=conversation_id,
            trigger_message_fingerprint=message_fingerprint,
            trigger_message_key=message_key,
            artifact_id=artifact.artifact_id,
            plan_id=plan.plan_id,
        )
        self.store.set_artifact_pending_request(
            platform_id=platform_id,
            account_scope=account_scope,
            artifact_id=artifact.artifact_id,
            pending=True,
            reply_id=reply_id,
        )
        binding = self.store.get_reply_binding(reply_id) or {}
        return {
            "ready": True,
            "attachment": self.attachment_payload(artifact.artifact_id),
            "capacityPlan": plan.to_dict(),
            "bindingFingerprint": binding.get("binding_fingerprint", ""),
            "externalWritePerformed": False,
        }

    def attachment_for_reply(self, reply_id: str) -> dict[str, object]:
        binding = self.store.get_reply_binding(reply_id)
        if binding is None:
            return {
                "available": False,
                "path": "",
                "sha256": "",
                "sizeBytes": 0,
                "displayName": "",
                "artifactId": "",
                "blocker": "reply_attachment_not_prepared",
            }
        if binding.get("state") != "prepared":
            return {
                "available": False,
                "path": "",
                "sha256": "",
                "sizeBytes": 0,
                "displayName": "",
                "artifactId": str(binding.get("artifact_id", "")),
                "blocker": "reply_attachment_" + str(binding.get("state", "unknown")),
            }
        artifact = self.store.get_artifact(binding["artifact_id"])
        plan = self.store.get_plan(binding["plan_id"])
        if artifact is None or plan is None:
            return {
                "available": False,
                "path": "",
                "sha256": "",
                "sizeBytes": 0,
                "displayName": "",
                "artifactId": str(binding.get("artifact_id", "")),
                "blocker": "reply_attachment_binding_incomplete",
            }
        artifact.validate()
        immutable_binding = {
            "replyId": binding.get("reply_id", ""),
            "opportunityId": binding.get("opportunity_id", ""),
            "platformId": binding.get("platform_id", ""),
            "accountScope": binding.get("account_scope", ""),
            "conversationId": binding.get("conversation_id", ""),
            "triggerMessageFingerprint": binding.get("trigger_message_fingerprint", ""),
            "triggerMessageKey": binding.get("trigger_message_key", ""),
            "artifactId": binding.get("artifact_id", ""),
            "planId": binding.get("plan_id", ""),
            "resumeRevisionId": binding.get("resume_revision_id", ""),
            "artifactSha256": binding.get("artifact_sha256", ""),
            "displayFilename": binding.get("display_filename", ""),
        }
        if (
            _immutable_reply_binding_hash(immutable_binding)
            != binding.get("binding_fingerprint")
            or artifact.opportunity_id != binding.get("opportunity_id")
            or artifact.resume_revision_id != binding.get("resume_revision_id")
            or artifact.sha256 != binding.get("artifact_sha256")
            or artifact.display_filename != binding.get("display_filename")
            or plan.platform_id != binding.get("platform_id")
            or plan.account_scope != binding.get("account_scope")
            or plan.artifact_id != artifact.artifact_id
            or not plan.executable
            or plan.action == "evict_then_upload"
        ):
            return {
                "available": False,
                "path": "",
                "sha256": "",
                "sizeBytes": 0,
                "displayName": "",
                "artifactId": artifact.artifact_id,
                "blocker": "reply_attachment_immutable_binding_mismatch",
            }
        return {
            **self.attachment_payload(artifact.artifact_id),
            "bindingFingerprint": str(binding.get("binding_fingerprint", "")),
            "platformId": str(binding.get("platform_id", "")),
            "accountScope": str(binding.get("account_scope", "")),
            "conversationId": str(binding.get("conversation_id", "")),
            "triggerMessageFingerprint": str(
                binding.get("trigger_message_fingerprint", "")
            ),
            "triggerMessageKey": str(binding.get("trigger_message_key", "")),
            "resumeRevisionId": str(binding.get("resume_revision_id", "")),
        }

    def mark_reply_sent_confirmed(
        self,
        reply_id: str,
        *,
        platform_confirmation_ref: str,
    ) -> bool:
        binding = self.store.get_reply_binding(reply_id)
        result = self.store.mark_reply_outcome(
            reply_id,
            state="sent_confirmed",
            platform_confirmation_ref=platform_confirmation_ref,
        )
        if result and binding is not None:
            scope = self.store.get_plan_scope(binding["plan_id"])
            if scope is not None:
                self.store.set_artifact_pending_request(
                    platform_id=scope[0],
                    account_scope=scope[1],
                    artifact_id=binding["artifact_id"],
                    pending=False,
                    reply_id=reply_id,
                )
        return result

    def mark_reply_unknown(self, reply_id: str) -> bool:
        return self.store.mark_reply_outcome(reply_id, state="unknown")
