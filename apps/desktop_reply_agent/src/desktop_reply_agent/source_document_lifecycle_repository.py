from __future__ import annotations

from contextlib import contextmanager
import json
from pathlib import Path
import sqlite3
from typing import Iterator

from .source_document_lifecycle_models import (
    DocumentLifecycleState,
    DocumentPurgeImpactReport,
    DocumentRetentionPolicy,
)


class SourceDocumentLifecycleRepository:
    """SQLite boundary for document lifecycle state and finite retention data."""

    def __init__(self, database: Path | object, *, read_only: bool = False) -> None:
        raw_path = getattr(database, "path", database)
        self.path = Path(raw_path)
        self.read_only = bool(read_only)

    def _connect(self) -> sqlite3.Connection:
        if self.read_only:
            connection = sqlite3.connect(
                f"{self.path.resolve().as_uri()}?mode=ro",
                uri=True,
                timeout=5.0,
            )
            connection.execute("PRAGMA query_only = ON")
        else:
            connection = sqlite3.connect(self.path, timeout=5.0)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 5000")
        return connection

    @contextmanager
    def transaction(
        self,
        *,
        write: bool = False,
    ) -> Iterator[sqlite3.Connection]:
        if write and self.read_only:
            raise PermissionError("document lifecycle repository is read-only")
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    @staticmethod
    def state_from_row(row: sqlite3.Row) -> DocumentLifecycleState:
        state = DocumentLifecycleState(
            document_id=str(row["document_id"]),
            status=str(row["status"]),
            version=int(row["version"]),
            content_fingerprint=str(row["content_fingerprint"]),
            file_sha256=str(row["file_sha256"]),
            display_name=str(row["display_name"]),
            source_path_hash=str(row["source_path_hash"]),
            removed_at=str(row["removed_at"]),
            restored_at=str(row["restored_at"]),
            purge_scheduled_at=str(row["purge_scheduled_at"]),
            purged_at=str(row["purged_at"]),
            last_impact_report_id=str(row["last_impact_report_id"]),
            created_at=str(row["created_at"]),
            updated_at=str(row["updated_at"]),
        )
        state.validate()
        return state

    @staticmethod
    def policy_from_row(row: sqlite3.Row) -> DocumentRetentionPolicy:
        policy = DocumentRetentionPolicy(
            policy_id=str(row["policy_id"]),
            version=int(row["version"]),
            removed_document_retention_days=int(
                row["removed_document_retention_days"]
            ),
            backup_retention_days=int(row["backup_retention_days"]),
            minimal_audit_retention_days=int(
                row["minimal_audit_retention_days"]
            ),
            impact_report_ttl_days=int(row["impact_report_ttl_days"]),
            actor=str(row["actor"]),
            created_at=str(row["created_at"]),
        )
        policy.validate()
        return policy

    @staticmethod
    def report_from_row(row: sqlite3.Row) -> DocumentPurgeImpactReport:
        report = DocumentPurgeImpactReport(
            report_id=str(row["report_id"]),
            document_id=str(row["document_id"]),
            report_version=int(row["report_version"]),
            lifecycle_version=int(row["lifecycle_version"]),
            dependency_fingerprint=str(row["dependency_fingerprint"]),
            report_fingerprint=str(row["report_fingerprint"]),
            status=str(row["status"]),
            payload=dict(json.loads(str(row["payload_json"]))),
            expires_at=str(row["expires_at"]),
            created_at=str(row["created_at"]),
            updated_at=str(row["updated_at"]),
        )
        report.validate()
        return report

    def get_state(self, document_id: str) -> DocumentLifecycleState | None:
        with self.transaction() as connection:
            row = connection.execute(
                "SELECT * FROM source_document_lifecycle_states WHERE document_id = ?",
                (document_id.strip(),),
            ).fetchone()
        return self.state_from_row(row) if row is not None else None

    def list_states(
        self,
        *,
        include_purged: bool = False,
        limit: int = 500,
    ) -> list[DocumentLifecycleState]:
        where = "" if include_purged else "WHERE status <> 'purged'"
        bounded_limit = max(1, min(int(limit), 1000))
        with self.transaction() as connection:
            rows = connection.execute(
                f"""
                SELECT * FROM source_document_lifecycle_states {where}
                ORDER BY updated_at DESC, document_id LIMIT ?
                """,
                (bounded_limit,),
            ).fetchall()
        return [self.state_from_row(row) for row in rows]

    def get_current_policy(
        self,
        policy_id: str = "default",
    ) -> DocumentRetentionPolicy:
        with self.transaction() as connection:
            row = connection.execute(
                """
                SELECT * FROM source_document_retention_policies
                WHERE policy_id = ? AND is_current = 1
                """,
                (policy_id.strip(),),
            ).fetchone()
        if row is None:
            raise ValueError("document retention policy does not exist")
        return self.policy_from_row(row)

    def save_policy(
        self,
        policy: DocumentRetentionPolicy,
        *,
        expected_version: int,
    ) -> DocumentRetentionPolicy:
        policy.validate()
        if policy.actor != "user":
            raise ValueError("only the user can change document retention policy")
        if policy.version != expected_version + 1:
            raise ValueError("retention policy version must advance by one")
        with self.transaction(write=True) as connection:
            current = connection.execute(
                """
                SELECT version FROM source_document_retention_policies
                WHERE policy_id = ? AND is_current = 1
                """,
                (policy.policy_id,),
            ).fetchone()
            if current is None or int(current["version"]) != expected_version:
                raise RuntimeError("document retention policy changed; reload and retry")
            connection.execute(
                """
                UPDATE source_document_retention_policies SET is_current = 0
                WHERE policy_id = ? AND version = ? AND is_current = 1
                """,
                (policy.policy_id, expected_version),
            )
            connection.execute(
                """
                INSERT INTO source_document_retention_policies(
                    policy_id, version, is_current,
                    removed_document_retention_days, backup_retention_days,
                    minimal_audit_retention_days, impact_report_ttl_days,
                    actor, created_at
                ) VALUES (?, ?, 1, ?, ?, ?, ?, ?, ?)
                """,
                (
                    policy.policy_id,
                    policy.version,
                    policy.removed_document_retention_days,
                    policy.backup_retention_days,
                    policy.minimal_audit_retention_days,
                    policy.impact_report_ttl_days,
                    policy.actor,
                    policy.created_at,
                ),
            )
        return policy

    def get_report(self, report_id: str) -> DocumentPurgeImpactReport | None:
        with self.transaction() as connection:
            row = connection.execute(
                "SELECT * FROM source_document_purge_reports WHERE report_id = ?",
                (report_id.strip(),),
            ).fetchone()
        return self.report_from_row(row) if row is not None else None

    def list_artifact_invalidations(self, document_id: str) -> list[dict[str, str]]:
        with self.transaction() as connection:
            rows = connection.execute(
                """
                SELECT invalidation_id, report_id, artifact_type, artifact_id,
                       action, reason_code, created_at
                FROM source_document_artifact_invalidations
                WHERE document_id = ? ORDER BY created_at, invalidation_id
                """,
                (document_id.strip(),),
            ).fetchall()
        return [{key: str(row[key]) for key in row.keys()} for row in rows]

