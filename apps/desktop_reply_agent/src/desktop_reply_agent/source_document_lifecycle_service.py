from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3
from typing import Any, Callable
from uuid import uuid4

from .career_models import application_draft_content_hash
from .resume_models import ResumeContent, resume_content_hash
from .source_document_lifecycle_models import (
    DocumentLifecycleState,
    DocumentPurgeImpactReport,
    semantic_fingerprint,
)
from .source_document_lifecycle_repository import (
    SourceDocumentLifecycleRepository,
)
from .source_document_multimodal_models import (
    ExternalImageAnalysisAuthorization,
)


PURGED_CONTENT_DIGEST = sha256(b"source-document-content-purged").hexdigest()
PURGED_DISPLAY_NAME = "Purged document"
ARTIFACT_ACTIONS = frozenset({"delete", "invalidated", "regenerate"})


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime) -> str:
    if value.tzinfo is None:
        raise ValueError("lifecycle timestamps must include a timezone")
    return value.astimezone(timezone.utc).isoformat()


def _parse_timestamp(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("lifecycle timestamps must include a timezone")
    return parsed.astimezone(timezone.utc)


def _table_exists(connection: sqlite3.Connection, table_name: str) -> bool:
    return (
        connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
            (table_name,),
        ).fetchone()
        is not None
    )


def _file_sha256(path: Path) -> str:
    digest = sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def _json_object(value: object) -> dict[str, Any]:
    try:
        parsed = json.loads(str(value))
    except (TypeError, ValueError, json.JSONDecodeError):
        return {}
    return dict(parsed) if isinstance(parsed, dict) else {}


def _safe_locator(value: object) -> object:
    if isinstance(value, dict):
        return {
            str(key): _safe_locator(item)
            for key, item in value.items()
            if str(key).casefold()
            not in {"path", "source_path", "file_path", "absolute_path"}
        }
    if isinstance(value, list):
        return [_safe_locator(item) for item in value]
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


class SourceDocumentLifecycleService:
    """Remove, restore and purge local documents without dangling fact chains.

    This service performs no network or model calls. A source file is treated
    as system-managed only when it resolves inside the explicitly supplied
    managed vault root; arbitrary import paths are never deleted.
    """

    def __init__(
        self,
        database: Path | object,
        *,
        read_only: bool = False,
        managed_vault_root: Path | None = None,
        managed_export_root: Path | None = None,
        clock: Callable[[], datetime] = _utc_now,
    ) -> None:
        self.repository = SourceDocumentLifecycleRepository(
            database,
            read_only=read_only,
        )
        self.path = self.repository.path
        self.read_only = bool(read_only)
        self.managed_vault_root = (
            managed_vault_root.resolve(strict=False)
            if managed_vault_root is not None
            else None
        )
        self.managed_export_root = (
            managed_export_root.resolve(strict=False)
            if managed_export_root is not None
            else None
        )
        self.clock = clock

    def _now(self) -> datetime:
        value = self.clock()
        if value.tzinfo is None:
            raise ValueError("lifecycle clock must return a timezone-aware datetime")
        return value.astimezone(timezone.utc)

    @staticmethod
    def _require_user(actor: str) -> str:
        normalized = actor.strip().casefold()
        if normalized != "user":
            raise PermissionError("only the user can change document lifecycle state")
        return normalized

    @staticmethod
    def _state_row(
        connection: sqlite3.Connection,
        document_id: str,
    ) -> sqlite3.Row:
        row = connection.execute(
            "SELECT * FROM source_document_lifecycle_states WHERE document_id = ?",
            (document_id.strip(),),
        ).fetchone()
        if row is None:
            raise ValueError("source document lifecycle state does not exist")
        return row

    @staticmethod
    def _policy_row(connection: sqlite3.Connection) -> sqlite3.Row:
        row = connection.execute(
            """
            SELECT * FROM source_document_retention_policies
            WHERE policy_id = 'default' AND is_current = 1
            """
        ).fetchone()
        if row is None:
            raise RuntimeError("current source document retention policy is missing")
        return row

    @staticmethod
    def _audit(
        connection: sqlite3.Connection,
        *,
        document_id: str,
        event_type: str,
        actor: str,
        lifecycle_version: int,
        details: dict[str, Any],
        now: str,
    ) -> None:
        connection.execute(
            """
            INSERT INTO source_document_lifecycle_audit_events(
                audit_id, document_id, event_type, actor,
                lifecycle_version, details_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                f"document_lifecycle_audit_{uuid4().hex}",
                document_id,
                event_type,
                actor,
                lifecycle_version,
                json.dumps(details, ensure_ascii=False, sort_keys=True),
                now,
            ),
        )

    def remove(
        self,
        document_id: str,
        *,
        expected_version: int,
        actor: str = "user",
    ) -> dict[str, Any]:
        actor = self._require_user(actor)
        now = _iso(self._now())
        with self.repository.transaction(write=True) as connection:
            row = self._state_row(connection, document_id)
            current = self.repository.state_from_row(row)
            if current.status == "removed" and expected_version in {
                current.version,
                current.version - 1,
            }:
                return {**current.to_public_dict(), "idempotentReplay": True}
            if current.version != expected_version:
                raise RuntimeError("document lifecycle changed; reload and retry")
            if current.status != "active":
                raise RuntimeError("only an active document can be removed")
            new_version = current.version + 1
            updated = connection.execute(
                """
                UPDATE source_document_lifecycle_states
                SET status = 'removed', version = ?, removed_at = ?,
                    restored_at = '', purge_scheduled_at = '',
                    last_impact_report_id = '', updated_at = ?
                WHERE document_id = ? AND version = ? AND status = 'active'
                """,
                (new_version, now, now, current.document_id, current.version),
            )
            if updated.rowcount != 1:
                raise RuntimeError("document lifecycle changed; reload and retry")
            revoked = connection.execute(
                """
                UPDATE source_documents
                SET codex_access_granted = 0, updated_at = ?
                WHERE document_id = ?
                """,
                (now, current.document_id),
            )
            if revoked.rowcount != 1:
                raise RuntimeError("source document disappeared during removal")
            revoked_image_authorizations = 0
            if _table_exists(
                connection,
                "source_document_image_analysis_authorizations",
            ):
                authorization_rows = connection.execute(
                    """
                    SELECT * FROM source_document_image_analysis_authorizations
                    WHERE document_id = ? AND status = 'granted'
                    ORDER BY authorization_id
                    """,
                    (current.document_id,),
                ).fetchall()
                for authorization_row in authorization_rows:
                    authorization = ExternalImageAnalysisAuthorization.from_dict(
                        _json_object(authorization_row["payload_json"])
                    )
                    if (
                        authorization.authorization_id
                        != str(authorization_row["authorization_id"])
                        or authorization.document_id != current.document_id
                        or authorization.status != "granted"
                    ):
                        raise RuntimeError(
                            "image analysis authorization row is inconsistent"
                        )
                    revoked_authorization = replace(
                        authorization,
                        status="revoked",
                    )
                    revoked_authorization.validate()
                    changed = connection.execute(
                        """
                        UPDATE source_document_image_analysis_authorizations
                        SET status = 'revoked', payload_json = ?, fingerprint = ?,
                            updated_at = ?
                        WHERE authorization_id = ? AND status = 'granted'
                        """,
                        (
                            json.dumps(
                                revoked_authorization.to_dict(),
                                ensure_ascii=False,
                                sort_keys=True,
                                separators=(",", ":"),
                            ),
                            revoked_authorization.fingerprint(),
                            now,
                            revoked_authorization.authorization_id,
                        ),
                    )
                    if changed.rowcount != 1:
                        raise RuntimeError(
                            "image analysis authorization changed during removal"
                        )
                    revoked_image_authorizations += 1
                    connection.execute(
                        """
                        INSERT INTO source_document_multimodal_audit_events(
                            audit_id, document_id, event_type, target_id,
                            actor, payload_json, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            f"multimodal_audit_{uuid4().hex}",
                            current.document_id,
                            "external_image_authorization_revoked_on_remove",
                            revoked_authorization.authorization_id,
                            actor,
                            json.dumps(
                                {"reason": "source_document_removed"},
                                ensure_ascii=False,
                                sort_keys=True,
                            ),
                            now,
                        ),
                    )
            self._audit(
                connection,
                document_id=current.document_id,
                event_type="removed_and_codex_access_revoked",
                actor=actor,
                lifecycle_version=new_version,
                details={
                    "codexAccessRevoked": True,
                    "imageAnalysisAuthorizationsRevoked": revoked_image_authorizations,
                },
                now=now,
            )
            result_row = self._state_row(connection, current.document_id)
            result = self.repository.state_from_row(result_row)
        return {**result.to_public_dict(), "idempotentReplay": False}

    def restore(
        self,
        document_id: str,
        *,
        expected_version: int,
        actor: str = "user",
    ) -> dict[str, Any]:
        actor = self._require_user(actor)
        now = _iso(self._now())
        with self.repository.transaction(write=True) as connection:
            current = self.repository.state_from_row(
                self._state_row(connection, document_id)
            )
            if (
                current.status == "active"
                and current.restored_at
                and expected_version in {current.version, current.version - 1}
            ):
                return {
                    **current.to_public_dict(),
                    "codexAccessGranted": False,
                    "idempotentReplay": True,
                }
            if current.version != expected_version:
                raise RuntimeError("document lifecycle changed; reload and retry")
            if current.status == "active":
                raise RuntimeError("document is already active and was not restored")
            if current.status != "removed":
                raise RuntimeError("only a removed document can be restored")
            if connection.execute(
                "SELECT 1 FROM source_documents WHERE document_id = ?",
                (current.document_id,),
            ).fetchone() is None:
                raise RuntimeError("purged document content cannot be restored")
            new_version = current.version + 1
            updated = connection.execute(
                """
                UPDATE source_document_lifecycle_states
                SET status = 'active', version = ?, restored_at = ?,
                    purge_scheduled_at = '', last_impact_report_id = '',
                    updated_at = ?
                WHERE document_id = ? AND version = ? AND status = 'removed'
                """,
                (new_version, now, now, current.document_id, current.version),
            )
            if updated.rowcount != 1:
                raise RuntimeError("document lifecycle changed; reload and retry")
            # Restoration only changes visibility. It must not silently grant
            # Codex access that the remove operation explicitly revoked.
            connection.execute(
                """
                UPDATE source_documents
                SET codex_access_granted = 0, updated_at = ?
                WHERE document_id = ?
                """,
                (now, current.document_id),
            )
            self._audit(
                connection,
                document_id=current.document_id,
                event_type="restored_without_codex_reauthorization",
                actor=actor,
                lifecycle_version=new_version,
                details={"codexAccessGranted": False},
                now=now,
            )
            result = self.repository.state_from_row(
                self._state_row(connection, current.document_id)
            )
        return {
            **result.to_public_dict(),
            "codexAccessGranted": False,
            "idempotentReplay": False,
        }

    def _is_managed_source(self, raw_path: str) -> tuple[bool, Path | None]:
        if self.managed_vault_root is None or not raw_path.strip():
            return False, None
        candidate = Path(raw_path).resolve(strict=False)
        try:
            managed = os.path.commonpath(
                (str(self.managed_vault_root), str(candidate))
            ) == str(self.managed_vault_root)
        except ValueError:
            managed = False
        return (managed, candidate if managed else None)

    def _managed_resume_export_files(
        self,
        artifacts: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """Discover system-owned resume exports without exposing their paths.

        Export manifests live below an explicitly configured project output
        root.  Manifest paths are treated as untrusted input and every file is
        resolved and containment-checked before it can enter a purge set.
        """

        root = self.managed_export_root
        revision_ids = {
            str(item["artifactId"])
            for item in artifacts
            if item.get("artifactType") == "resume_revision"
        }
        if root is None or not revision_ids or not root.is_dir():
            return []
        result: list[dict[str, Any]] = []
        seen: set[Path] = set()
        try:
            manifests = sorted(root.rglob("*_export_manifest.json"))[:2_000]
        except OSError:
            return []
        for unresolved_manifest in manifests:
            try:
                manifest = unresolved_manifest.resolve(strict=True)
                manifest.relative_to(root)
                if ".purge_quarantine" in manifest.parts:
                    continue
                if not manifest.is_file() or manifest.stat().st_size > 1_000_000:
                    continue
                payload = json.loads(manifest.read_text(encoding="utf-8"))
            except (OSError, ValueError, UnicodeError, json.JSONDecodeError):
                continue
            if (
                not isinstance(payload, dict)
                or str(payload.get("revisionId", "")) not in revision_ids
            ):
                continue
            candidates: list[tuple[str, Path]] = [("manifest", manifest)]
            files = payload.get("files")
            if isinstance(files, dict):
                for value in files.values():
                    if not isinstance(value, dict):
                        continue
                    raw_path = value.get("path")
                    if isinstance(raw_path, str) and raw_path.strip():
                        candidates.append(("export", Path(raw_path)))
            for file_kind, unresolved_path in candidates:
                try:
                    path = unresolved_path.resolve(strict=True)
                    relative = path.relative_to(root)
                    if not path.is_file() or path in seen:
                        continue
                    content_hash = _file_sha256(path)
                    size = path.stat().st_size
                except (OSError, ValueError):
                    continue
                seen.add(path)
                result.append(
                    {
                        "path": path,
                        "relativePathHash": sha256(
                            str(relative).replace("\\", "/").encode("utf-8")
                        ).hexdigest(),
                        "sha256": content_hash,
                        "bytes": size,
                        "fileKind": file_kind,
                        "revisionId": str(payload["revisionId"]),
                    }
                )
        return result

    @staticmethod
    def _analysis_source_catalog(
        connection: sqlite3.Connection,
        document_id: str,
    ) -> tuple[list[sqlite3.Row], set[str], set[str]]:
        runs = connection.execute(
            """
            SELECT * FROM document_analysis_runs
            WHERE document_id = ? ORDER BY created_at, analysis_run_id
            """,
            (document_id,),
        ).fetchall()
        evidence_ids: set[str] = set()
        references: set[str] = set()
        for run in runs:
            payload = _json_object(run["result_json"])
            if payload.get("cacheKind") == "orchestrator_input_cache":
                payload = (
                    dict(payload["response"])
                    if isinstance(payload.get("response"), dict)
                    else payload
                )
            values = payload.get("evidenceDraftIds", [])
            if isinstance(values, list):
                evidence_ids.update(str(value).strip() for value in values if str(value).strip())
            anchors = payload.get("sourceAnchors", [])
            if isinstance(anchors, list):
                for item in anchors:
                    if isinstance(item, dict) and str(item.get("sourceReference", "")).strip():
                        references.add(str(item["sourceReference"]).strip())
        return list(runs), evidence_ids, references

    @staticmethod
    def _candidate_fact_dependencies(
        connection: sqlite3.Connection,
        *,
        document_id: str,
        segment_ids: set[str],
        evidence_ids: set[str],
        source_references: set[str],
    ) -> tuple[list[dict[str, str]], list[dict[str, str]], set[str]]:
        confirmed: list[dict[str, str]] = []
        drafts: list[dict[str, str]] = []
        linked_evidence_ids: set[str] = set()
        match_values = {document_id, *segment_ids, *source_references}
        for row in connection.execute(
            "SELECT * FROM candidate_evidence_records ORDER BY evidence_id"
        ).fetchall():
            evidence_id = str(row["evidence_id"])
            payload_text = str(row["payload_json"])
            linked = evidence_id in evidence_ids or any(
                value and value in payload_text for value in match_values
            )
            if not linked:
                continue
            linked_evidence_ids.add(evidence_id)
            record_status = str(row["status"])
            claim_rows = connection.execute(
                """
                SELECT claim_id, status FROM candidate_claims
                WHERE evidence_id = ? ORDER BY claim_id
                """,
                (evidence_id,),
            ).fetchall()
            target = confirmed if record_status == "user_confirmed" else drafts
            if claim_rows:
                for claim in claim_rows:
                    item = {
                        "factType": "candidate_claim",
                        "factId": str(claim["claim_id"]),
                        "evidenceId": evidence_id,
                        "status": str(claim["status"]),
                    }
                    (confirmed if str(claim["status"]) == "user_confirmed" else drafts).append(item)
            else:
                target.append(
                    {
                        "factType": "candidate_evidence",
                        "factId": evidence_id,
                        "evidenceId": evidence_id,
                        "status": record_status,
                    }
                )
        return confirmed, drafts, linked_evidence_ids

    @staticmethod
    def _offer_fact_dependencies(
        connection: sqlite3.Connection,
        document_id: str,
    ) -> tuple[list[dict[str, str]], list[dict[str, str]], set[str]]:
        rows = connection.execute(
            """
            SELECT claim.claim_id, claim.offer_version_id, claim.review_status
            FROM offer_claim_source_anchors AS anchor
            JOIN offer_term_claims AS claim ON claim.claim_id = anchor.claim_id
            WHERE anchor.document_id = ? ORDER BY claim.claim_id
            """,
            (document_id,),
        ).fetchall()
        confirmed: list[dict[str, str]] = []
        drafts: list[dict[str, str]] = []
        claim_ids: set[str] = set()
        for row in rows:
            claim_id = str(row["claim_id"])
            claim_ids.add(claim_id)
            item = {
                "factType": "offer_term_claim",
                "factId": claim_id,
                "offerVersionId": str(row["offer_version_id"]),
                "status": str(row["review_status"]),
            }
            (confirmed if item["status"] == "user_confirmed" else drafts).append(item)
        return confirmed, drafts, claim_ids

    @staticmethod
    def _artifact_dependencies(
        connection: sqlite3.Connection,
        match_values: set[str],
    ) -> list[dict[str, Any]]:
        artifacts: list[dict[str, Any]] = []
        for row in connection.execute(
            "SELECT revision_id, content_json FROM resume_revisions ORDER BY revision_id"
        ).fetchall():
            content = str(row["content_json"])
            if any(value and value in content for value in match_values):
                artifact_id = str(row["revision_id"])
                artifacts.append(
                    {
                        "artifactType": "resume_revision",
                        "artifactId": artifact_id,
                        "actionKey": f"resume_revision:{artifact_id}",
                        "allowedActions": sorted(ARTIFACT_ACTIONS),
                    }
                )
        for row in connection.execute(
            "SELECT artifact_id, content_json FROM codex_artifacts ORDER BY artifact_id"
        ).fetchall():
            content = str(row["content_json"])
            if any(value and value in content for value in match_values):
                artifact_id = str(row["artifact_id"])
                artifacts.append(
                    {
                        "artifactType": "codex_artifact",
                        "artifactId": artifact_id,
                        "actionKey": f"codex_artifact:{artifact_id}",
                        "allowedActions": sorted(ARTIFACT_ACTIONS),
                    }
                )
        for row in connection.execute(
            """
            SELECT draft_id, resume_markdown, message_draft,
                   resume_revision_id FROM application_drafts ORDER BY draft_id
            """
        ).fetchall():
            content = "\n".join(str(row[key]) for key in row.keys())
            if any(value and value in content for value in match_values):
                artifact_id = str(row["draft_id"])
                artifacts.append(
                    {
                        "artifactType": "application_draft",
                        "artifactId": artifact_id,
                        "actionKey": f"application_draft:{artifact_id}",
                        "allowedActions": sorted(ARTIFACT_ACTIONS),
                    }
                )
        return artifacts

    @staticmethod
    def _optional_document_counts(
        connection: sqlite3.Connection,
        document_id: str,
    ) -> dict[str, int]:
        table_categories = {
            "source_document_multimodal_ingestion_runs": "multimodal_runs",
            "source_document_structure_segments_v2": "structured_segments",
            "source_document_ocr_spans_v2": "ocr_results",
            "source_document_visual_inference_drafts_v2": "visual_drafts",
            "source_document_image_analysis_authorizations": "image_authorizations",
            "source_document_multimodal_audit_events": "multimodal_audit",
            "source_document_index_entries": "index_entries",
            "source_document_cache_entries": "document_cache",
        }
        result: dict[str, int] = {}
        for table_name, category in table_categories.items():
            if not _table_exists(connection, table_name):
                continue
            columns = {
                str(row["name"])
                for row in connection.execute(
                    f"PRAGMA table_info({table_name})"
                ).fetchall()
            }
            if "document_id" not in columns:
                continue
            count = int(
                connection.execute(
                    f"SELECT COUNT(*) FROM {table_name} WHERE document_id = ?",
                    (document_id,),
                ).fetchone()[0]
            )
            if count:
                result[category] = count
        return result

    def _impact_payload(
        self,
        connection: sqlite3.Connection,
        *,
        document_id: str,
        now: datetime,
    ) -> tuple[dict[str, Any], str]:
        document = connection.execute(
            "SELECT * FROM source_documents WHERE document_id = ?",
            (document_id,),
        ).fetchone()
        if document is None:
            raise ValueError("source document content no longer exists")
        segments = connection.execute(
            """
            SELECT segment_id, locator_json, character_count, token_estimate
            FROM source_document_segments WHERE document_id = ?
            ORDER BY ordinal, segment_id
            """,
            (document_id,),
        ).fetchall()
        segment_ids = {str(row["segment_id"]) for row in segments}
        runs, evidence_ids, source_references = self._analysis_source_catalog(
            connection,
            document_id,
        )
        candidate_confirmed, candidate_drafts, linked_evidence_ids = (
            self._candidate_fact_dependencies(
                connection,
                document_id=document_id,
                segment_ids=segment_ids,
                evidence_ids=evidence_ids,
                source_references=source_references,
            )
        )
        offer_confirmed, offer_drafts, offer_claim_ids = (
            self._offer_fact_dependencies(connection, document_id)
        )
        confirmed = candidate_confirmed + offer_confirmed
        drafts = candidate_drafts + offer_drafts
        match_values = {
            document_id,
            *segment_ids,
            *source_references,
            *linked_evidence_ids,
            *offer_claim_ids,
            *(item["factId"] for item in confirmed + drafts),
        }
        artifacts = self._artifact_dependencies(connection, match_values)
        managed_export_files = self._managed_resume_export_files(artifacts)
        optional_counts = self._optional_document_counts(connection, document_id)
        policy = self._policy_row(connection)
        managed, managed_path = self._is_managed_source(str(document["source_path"]))
        managed_file_exists = bool(
            managed_path is not None and managed_path.is_file()
        )
        cache_count = sum(
            1
            for row in runs
            if str(row["analysis_run_id"]).startswith("document_input_cache_")
            or _json_object(row["result_json"]).get("cacheKind")
            == "orchestrator_input_cache"
        )
        ordinary_run_count = len(runs) - cache_count
        cleared: list[dict[str, Any]] = [
            {"kind": "source_document_record", "count": 1},
            {
                "kind": "parsed_segments",
                "count": len(segments),
                "characters": sum(int(row["character_count"]) for row in segments),
                "estimatedTokens": sum(int(row["token_estimate"]) for row in segments),
                "tokenCountIsEstimated": True,
            },
            {"kind": "analysis_runs", "count": ordinary_run_count},
            {"kind": "analysis_cache", "count": cache_count},
        ]
        cleared.extend(
            {"kind": category, "count": count}
            for category, count in sorted(optional_counts.items())
        )
        if managed_file_exists:
            cleared.append({"kind": "managed_original_file", "count": 1})
        if managed_export_files:
            cleared.append(
                {
                    "kind": "system_saved_resume_exports",
                    "count": len(managed_export_files),
                    "bytes": sum(
                        int(item["bytes"]) for item in managed_export_files
                    ),
                    "revisionCount": len(
                        {
                            str(item["revisionId"])
                            for item in managed_export_files
                        }
                    ),
                }
            )
        minimal_until = now + timedelta(
            days=int(policy["minimal_audit_retention_days"])
        )
        backup_until = now + timedelta(days=int(policy["backup_retention_days"]))
        report_until = now + timedelta(days=int(policy["impact_report_ttl_days"]))
        lifecycle_row = self._state_row(connection, document_id)
        removed_base = (
            _parse_timestamp(str(lifecycle_row["removed_at"]))
            if str(lifecycle_row["removed_at"])
            else now
        )
        recovery_until = removed_base + timedelta(
            days=int(policy["removed_document_retention_days"])
        )
        retained = [
            {
                "kind": "removed_document_recovery_window",
                "retentionDays": int(policy["removed_document_retention_days"]),
                "estimatedPurgeEligibleAt": _iso(recovery_until),
                "manualConfirmedPurgeOverridesWindow": True,
            },
            {
                "kind": "backup_snapshots",
                "retentionDays": int(policy["backup_retention_days"]),
                "estimatedPurgeAt": _iso(backup_until),
            },
            {
                "kind": "minimal_audit_hash",
                "retentionDays": int(policy["minimal_audit_retention_days"]),
                "estimatedPurgeAt": _iso(minimal_until),
            },
            {
                "kind": "impact_report",
                "retentionDays": int(policy["impact_report_ttl_days"]),
                "estimatedPurgeAt": _iso(report_until),
            },
        ]
        user_actions: list[dict[str, Any]] = [
            {
                "kind": "user_downloaded_copies",
                "reasonCode": "outside_system_control",
                "systemCanDelete": False,
                "instruction": "Delete any downloaded source or export copies on your device if desired.",
            }
        ]
        if not managed_file_exists:
            user_actions.append(
                {
                    "kind": "source_file_outside_managed_vault",
                    "reasonCode": "outside_managed_vault",
                    "systemCanDelete": False,
                    "instruction": "The imported source path is user-controlled and will not be deleted by the system.",
                }
            )
        if artifacts:
            user_actions.append(
                {
                    "kind": "dependent_artifact_choices",
                    "count": len(artifacts),
                    "reasonCode": "explicit_action_required",
                }
            )
        if confirmed:
            user_actions.append(
                {
                    "kind": "confirmed_fact_choice",
                    "count": len(confirmed),
                    "allowedActions": ["deactivate", "cancel"],
                }
            )
        payload: dict[str, Any] = {
            "clearedBySystem": cleared,
            "retainedUntil": retained,
            "userActionRequired": user_actions,
            "confirmedFacts": confirmed,
            "draftEvidence": drafts,
            "dependentArtifacts": artifacts,
            "analysisSelection": [
                {
                    "segmentId": str(row["segment_id"]),
                    "locator": _safe_locator(_json_object(row["locator_json"])),
                    "characterCount": int(row["character_count"]),
                    "estimatedTokens": int(row["token_estimate"]),
                    "tokenCountIsEstimated": True,
                }
                for row in segments
            ],
            "retentionPolicyVersion": int(policy["version"]),
            "retentionIsFinite": True,
            "externalCallsPerformed": False,
        }
        dependency_material = {
            "documentId": document_id,
            "contentFingerprint": str(
                self._state_row(connection, document_id)["content_fingerprint"]
            ),
            "segments": sorted(segment_ids),
            "runs": [
                {
                    "id": str(row["analysis_run_id"]),
                    "status": str(row["status"]),
                    "output": str(row["output_fingerprint"]),
                }
                for row in runs
            ],
            "confirmedFacts": confirmed,
            "draftEvidence": drafts,
            "dependentArtifacts": artifacts,
            "optionalCounts": optional_counts,
            "managedFileExists": managed_file_exists,
            "managedResumeExports": [
                {
                    "relativePathHash": str(item["relativePathHash"]),
                    "sha256": str(item["sha256"]),
                    "bytes": int(item["bytes"]),
                    "fileKind": str(item["fileKind"]),
                    "revisionId": str(item["revisionId"]),
                }
                for item in managed_export_files
            ],
            "retentionPolicyVersion": int(policy["version"]),
        }
        return payload, semantic_fingerprint(dependency_material)

    def preview_purge(
        self,
        document_id: str,
        *,
        expected_version: int,
        actor: str = "user",
        persist: bool = True,
    ) -> dict[str, Any]:
        actor = self._require_user(actor)
        if not isinstance(persist, bool):
            raise ValueError("persist must be a boolean")
        now_dt = self._now()
        now = _iso(now_dt)
        with self.repository.transaction(write=persist) as connection:
            current = self.repository.state_from_row(
                self._state_row(connection, document_id)
            )
            pending_retry = (
                current.status == "purge_pending"
                and expected_version in {current.version, current.version - 1}
            )
            if current.version != expected_version and not pending_retry:
                raise RuntimeError("document lifecycle changed; reload and retry")
            if current.status not in {"removed", "purge_pending"}:
                raise RuntimeError("remove the document before requesting permanent purge")
            payload, dependency_fingerprint = self._impact_payload(
                connection,
                document_id=current.document_id,
                now=now_dt,
            )
            policy = self._policy_row(connection)
            expires_at = _iso(
                now_dt + timedelta(days=int(policy["impact_report_ttl_days"]))
            )
            if not persist:
                report_version = int(
                    connection.execute(
                        """
                        SELECT COALESCE(MAX(report_version), 0) + 1
                        FROM source_document_purge_reports WHERE document_id = ?
                        """,
                        (current.document_id,),
                    ).fetchone()[0]
                )
                report_id = "ephemeral_purge_report_" + semantic_fingerprint(
                    {
                        "documentId": current.document_id,
                        "lifecycleVersion": current.version,
                        "dependencyFingerprint": dependency_fingerprint,
                    }
                )[:32]
                report = DocumentPurgeImpactReport(
                    report_id=report_id,
                    document_id=current.document_id,
                    report_version=report_version,
                    lifecycle_version=current.version,
                    dependency_fingerprint=dependency_fingerprint,
                    report_fingerprint=semantic_fingerprint(
                        {
                            "reportId": report_id,
                            "payload": payload,
                            "expiresAt": expires_at,
                        }
                    ),
                    status="preview",
                    payload=payload,
                    expires_at=expires_at,
                    created_at=now,
                    updated_at=now,
                )
                return {**report.to_public_dict(), "persisted": False}

            if current.status == "purge_pending":
                existing_row = connection.execute(
                    """
                    SELECT * FROM source_document_purge_reports
                    WHERE report_id = ? AND status = 'preview'
                    """,
                    (current.last_impact_report_id,),
                ).fetchone()
                if existing_row is not None:
                    existing = self.repository.report_from_row(existing_row)
                    if (
                        existing.dependency_fingerprint == dependency_fingerprint
                        and _parse_timestamp(existing.expires_at) > now_dt
                    ):
                        return {**existing.to_public_dict(), "persisted": True, "idempotentReplay": True}
                raise RuntimeError("purge preview changed or expired; cancel and preview again")

            report_version = int(
                connection.execute(
                    """
                    SELECT COALESCE(MAX(report_version), 0) + 1
                    FROM source_document_purge_reports WHERE document_id = ?
                    """,
                    (current.document_id,),
                ).fetchone()[0]
            )
            lifecycle_version = current.version + 1
            report_id = f"document_purge_report_{uuid4().hex}"
            report_fingerprint = semantic_fingerprint(
                {
                    "reportId": report_id,
                    "documentId": current.document_id,
                    "lifecycleVersion": lifecycle_version,
                    "dependencyFingerprint": dependency_fingerprint,
                    "payload": payload,
                    "expiresAt": expires_at,
                }
            )
            connection.execute(
                """
                INSERT INTO source_document_purge_reports(
                    report_id, document_id, report_version, lifecycle_version,
                    dependency_fingerprint, report_fingerprint, status,
                    payload_json, expires_at, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, 'preview', ?, ?, ?, ?)
                """,
                (
                    report_id,
                    current.document_id,
                    report_version,
                    lifecycle_version,
                    dependency_fingerprint,
                    report_fingerprint,
                    json.dumps(payload, ensure_ascii=False, sort_keys=True),
                    expires_at,
                    now,
                    now,
                ),
            )
            updated = connection.execute(
                """
                UPDATE source_document_lifecycle_states
                SET status = 'purge_pending', version = ?,
                    purge_scheduled_at = ?, last_impact_report_id = ?, updated_at = ?
                WHERE document_id = ? AND version = ? AND status = 'removed'
                """,
                (
                    lifecycle_version,
                    now,
                    report_id,
                    now,
                    current.document_id,
                    current.version,
                ),
            )
            if updated.rowcount != 1:
                raise RuntimeError("document lifecycle changed; reload and retry")
            self._audit(
                connection,
                document_id=current.document_id,
                event_type="purge_impact_previewed",
                actor=actor,
                lifecycle_version=lifecycle_version,
                details={
                    "reportId": report_id,
                    "dependencyFingerprint": dependency_fingerprint,
                    "confirmedFactCount": len(payload["confirmedFacts"]),
                    "artifactCount": len(payload["dependentArtifacts"]),
                },
                now=now,
            )
            report = DocumentPurgeImpactReport(
                report_id=report_id,
                document_id=current.document_id,
                report_version=report_version,
                lifecycle_version=lifecycle_version,
                dependency_fingerprint=dependency_fingerprint,
                report_fingerprint=report_fingerprint,
                status="preview",
                payload=payload,
                expires_at=expires_at,
                created_at=now,
                updated_at=now,
            )
        return {**report.to_public_dict(), "persisted": True, "idempotentReplay": False}

    def cancel_purge(
        self,
        report_id: str,
        *,
        expected_lifecycle_version: int,
        actor: str = "user",
    ) -> dict[str, Any]:
        actor = self._require_user(actor)
        now = _iso(self._now())
        with self.repository.transaction(write=True) as connection:
            report_row = connection.execute(
                "SELECT * FROM source_document_purge_reports WHERE report_id = ?",
                (report_id.strip(),),
            ).fetchone()
            if report_row is None:
                raise ValueError("purge report does not exist")
            report = self.repository.report_from_row(report_row)
            state = self.repository.state_from_row(
                self._state_row(connection, report.document_id)
            )
            if (
                report.status == "cancelled"
                and state.status == "removed"
                and expected_lifecycle_version
                in {state.version, state.version - 1}
            ):
                return {"cancelled": True, "idempotentReplay": True, "state": state.to_public_dict()}
            if state.version != expected_lifecycle_version:
                raise RuntimeError("document lifecycle changed; reload and retry")
            if report.status != "preview" or state.status != "purge_pending":
                raise RuntimeError("purge report is no longer cancellable")
            new_version = state.version + 1
            connection.execute(
                """
                UPDATE source_document_purge_reports
                SET status = 'cancelled', updated_at = ? WHERE report_id = ?
                """,
                (now, report.report_id),
            )
            connection.execute(
                """
                UPDATE source_document_lifecycle_states
                SET status = 'removed', version = ?, purge_scheduled_at = '',
                    last_impact_report_id = ?, updated_at = ?
                WHERE document_id = ? AND version = ? AND status = 'purge_pending'
                """,
                (new_version, report.report_id, now, state.document_id, state.version),
            )
            self._audit(
                connection,
                document_id=state.document_id,
                event_type="purge_cancelled",
                actor=actor,
                lifecycle_version=new_version,
                details={"reportId": report.report_id},
                now=now,
            )
            result = self.repository.state_from_row(
                self._state_row(connection, state.document_id)
            )
        return {"cancelled": True, "idempotentReplay": False, "state": result.to_public_dict()}

    @staticmethod
    def _deactivate_confirmed_facts(
        connection: sqlite3.Connection,
        payload: dict[str, Any],
        *,
        now: str,
    ) -> int:
        candidate_evidence_ids = {
            str(item.get("evidenceId", "")).strip()
            for item in payload.get("confirmedFacts", [])
            if isinstance(item, dict)
            and item.get("factType") in {"candidate_claim", "candidate_evidence"}
            and str(item.get("evidenceId", "")).strip()
        }
        changed = 0
        for evidence_id in sorted(candidate_evidence_ids):
            row = connection.execute(
                "SELECT * FROM candidate_evidence_records WHERE evidence_id = ?",
                (evidence_id,),
            ).fetchone()
            if row is None:
                continue
            record_payload = _json_object(row["payload_json"])
            next_version = int(row["version"]) + 1
            record_payload.update(
                {
                    "status": "rejected",
                    "version": next_version,
                    "rejection_reason": "source_document_purged_by_user",
                    "confirmed_at": "",
                    "rejected_at": now,
                    "updated_at": now,
                }
            )
            connection.execute(
                """
                UPDATE candidate_evidence_records
                SET status = 'rejected', version = ?, payload_json = ?, updated_at = ?
                WHERE evidence_id = ?
                """,
                (
                    next_version,
                    json.dumps(record_payload, ensure_ascii=False, sort_keys=True),
                    now,
                    evidence_id,
                ),
            )
            claim_rows = connection.execute(
                "SELECT * FROM candidate_claims WHERE evidence_id = ?",
                (evidence_id,),
            ).fetchall()
            for claim in claim_rows:
                claim_payload = _json_object(claim["payload_json"])
                claim_version = int(claim["version"]) + 1
                claim_payload.update(
                    {
                        "status": "rejected",
                        "version": claim_version,
                        "rejection_reason": "source_document_purged_by_user",
                        "confirmed_at": "",
                        "rejected_at": now,
                        "updated_at": now,
                    }
                )
                connection.execute(
                    """
                    UPDATE candidate_claims
                    SET status = 'rejected', version = ?, payload_json = ?, updated_at = ?
                    WHERE claim_id = ?
                    """,
                    (
                        claim_version,
                        json.dumps(claim_payload, ensure_ascii=False, sort_keys=True),
                        now,
                        str(claim["claim_id"]),
                    ),
                )
            changed += 1
        offer_claim_ids = {
            str(item.get("factId", "")).strip()
            for item in payload.get("confirmedFacts", [])
            if isinstance(item, dict)
            and item.get("factType") == "offer_term_claim"
            and str(item.get("factId", "")).strip()
        }
        for claim_id in sorted(offer_claim_ids):
            connection.execute(
                """
                UPDATE offer_term_claims
                SET review_status = 'rejected', content_hash = ''
                WHERE claim_id = ?
                """,
                (claim_id,),
            )
            connection.execute(
                """
                UPDATE offer_term_resolutions
                SET selected_claim_id = '', resolution_status = 'unknown',
                    user_note = 'source document purged by user', updated_at = ?
                WHERE selected_claim_id = ?
                """,
                (now, claim_id),
            )
            changed += 1
        return changed

    @staticmethod
    def _delete_draft_facts(
        connection: sqlite3.Connection,
        payload: dict[str, Any],
    ) -> int:
        evidence_ids = {
            str(item.get("evidenceId", "")).strip()
            for item in payload.get("draftEvidence", [])
            if isinstance(item, dict)
            and item.get("factType") in {"candidate_claim", "candidate_evidence"}
            and str(item.get("evidenceId", "")).strip()
        }
        changed = 0
        for evidence_id in sorted(evidence_ids):
            deleted = connection.execute(
                """
                DELETE FROM candidate_evidence_records
                WHERE evidence_id = ? AND status <> 'user_confirmed'
                """,
                (evidence_id,),
            )
            changed += max(0, deleted.rowcount)
        offer_claim_ids = {
            str(item.get("factId", "")).strip()
            for item in payload.get("draftEvidence", [])
            if isinstance(item, dict)
            and item.get("factType") == "offer_term_claim"
            and str(item.get("factId", "")).strip()
        }
        for claim_id in sorted(offer_claim_ids):
            connection.execute(
                "DELETE FROM offer_term_resolutions WHERE selected_claim_id = ?",
                (claim_id,),
            )
            connection.execute(
                "DELETE FROM offer_claim_source_anchors WHERE claim_id = ?",
                (claim_id,),
            )
            deleted = connection.execute(
                """
                DELETE FROM offer_term_claims
                WHERE claim_id = ? AND review_status <> 'user_confirmed'
                """,
                (claim_id,),
            )
            changed += max(0, deleted.rowcount)
        return changed

    @staticmethod
    def _normalize_artifact_actions(
        artifacts: list[dict[str, Any]],
        actions: dict[str, str],
    ) -> dict[str, str]:
        if not isinstance(actions, dict):
            raise ValueError("artifact_actions must be an object")
        normalized: dict[str, str] = {}
        ids = [str(item["artifactId"]) for item in artifacts]
        for artifact in artifacts:
            key = str(artifact["actionKey"])
            artifact_id = str(artifact["artifactId"])
            raw = actions.get(key)
            if raw is None and ids.count(artifact_id) == 1:
                raw = actions.get(artifact_id)
            action = str(raw or "").strip().casefold()
            if action not in ARTIFACT_ACTIONS:
                raise ValueError(f"artifact action is required for {key}")
            normalized[key] = action
        known_keys = {str(item["actionKey"]) for item in artifacts} | set(ids)
        unknown = sorted(str(key) for key in actions if str(key) not in known_keys)
        if unknown:
            raise ValueError("unknown artifact action keys: " + ", ".join(unknown))
        return normalized

    @staticmethod
    def _apply_artifact_action(
        connection: sqlite3.Connection,
        *,
        artifact: dict[str, Any],
        action: str,
        now: str,
    ) -> None:
        artifact_type = str(artifact["artifactType"])
        artifact_id = str(artifact["artifactId"])
        if artifact_type == "resume_revision":
            row = connection.execute(
                """
                SELECT resume_id, content_json, content_hash
                FROM resume_revisions WHERE revision_id = ?
                """,
                (artifact_id,),
            ).fetchone()
            if row is None:
                return
            resume_id = str(row["resume_id"])
            if action == "delete":
                connection.execute(
                    "DELETE FROM resume_revisions WHERE revision_id = ?",
                    (artifact_id,),
                )
                head = connection.execute(
                    """
                    SELECT revision_id FROM resume_revisions
                    WHERE resume_id = ? ORDER BY version DESC LIMIT 1
                    """,
                    (resume_id,),
                ).fetchone()
                connection.execute(
                    """
                    UPDATE resume_documents SET head_revision_id = ?, updated_at = ?
                    WHERE resume_id = ?
                    """,
                    (str(head["revision_id"]) if head else "", now, resume_id),
                )
            else:
                content_json = str(row["content_json"])
                content_hash = str(row["content_hash"])
                try:
                    content_payload = _json_object(content_json)
                    blocks = content_payload.get("blocks", [])
                    if isinstance(blocks, list):
                        for block in blocks:
                            if isinstance(block, dict):
                                block["factState"] = "fact_review_required"
                    content = ResumeContent.from_dict(content_payload)
                    content_json = json.dumps(
                        content.to_dict(),
                        ensure_ascii=False,
                        sort_keys=True,
                        separators=(",", ":"),
                    )
                    content_hash = resume_content_hash(content)
                except (TypeError, ValueError, json.JSONDecodeError):
                    # Legacy malformed rows are still made unusable through
                    # revision status and approval clearing. Migration repair
                    # must not invent or rewrite their private body.
                    pass
                connection.execute(
                    """
                    UPDATE resume_revisions
                    SET content_json = ?, content_hash = ?,
                        status = 'fact_review_required',
                        approved_content_hash = '',
                        approved_candidate_facts_fingerprint = '',
                        approved_opportunity_source_fingerprint = '',
                        approved_analysis_context_fingerprint = '',
                        approved_at = '', updated_at = ?
                    WHERE revision_id = ?
                    """,
                    (content_json, content_hash, now, artifact_id),
                )
            return
        if artifact_type == "codex_artifact":
            if action == "delete":
                connection.execute(
                    "DELETE FROM codex_artifacts WHERE artifact_id = ?",
                    (artifact_id,),
                )
            else:
                replacement = {
                    "invalidated": True,
                    "reasonCode": "source_document_purged",
                    "regenerationRequired": action == "regenerate",
                }
                connection.execute(
                    """
                    UPDATE codex_artifacts
                    SET content_json = ?, status = 'cancelled', updated_at = ?
                    WHERE artifact_id = ?
                    """,
                    (
                        json.dumps(replacement, ensure_ascii=False, sort_keys=True),
                        now,
                        artifact_id,
                    ),
                )
            return
        if artifact_type == "application_draft":
            if action == "delete":
                connection.execute(
                    "DELETE FROM application_drafts WHERE draft_id = ?",
                    (artifact_id,),
                )
            else:
                resume_text = "[invalidated after source document purge]"
                message_text = "[regeneration required]"
                connection.execute(
                    """
                    UPDATE application_drafts
                    SET resume_markdown = ?, message_draft = ?, status = 'cancelled',
                        approval_note = 'source document purged by user',
                        content_hash = ?, approved_content_hash = '',
                        approved_source_fingerprint = '',
                        approved_profile_fingerprint = '',
                        approved_analysis_context_fingerprint = '',
                        approved_resume_revision_id = '',
                        approved_resume_revision_content_hash = '',
                        approved_at = '', version = version + 1, updated_at = ?
                    WHERE draft_id = ?
                    """,
                    (
                        resume_text,
                        message_text,
                        application_draft_content_hash(resume_text, message_text),
                        now,
                        artifact_id,
                    ),
                )
            return
        raise ValueError(f"unsupported artifact type: {artifact_type}")

    @staticmethod
    def _delete_optional_document_data(
        connection: sqlite3.Connection,
        document_id: str,
    ) -> None:
        # Children are deleted before multimodal runs because the draft v16
        # tables do not all use a source_documents foreign key.
        table_names = (
            "source_document_visual_inference_drafts_v2",
            "source_document_ocr_spans_v2",
            "source_document_structure_segments_v2",
            "source_document_multimodal_ingestion_runs",
            "source_document_image_analysis_authorizations",
            "source_document_multimodal_audit_events",
            "source_document_index_entries",
            "source_document_cache_entries",
        )
        for table_name in table_names:
            if not _table_exists(connection, table_name):
                continue
            columns = {
                str(row["name"])
                for row in connection.execute(
                    f"PRAGMA table_info({table_name})"
                ).fetchall()
            }
            if "document_id" in columns:
                connection.execute(
                    f"DELETE FROM {table_name} WHERE document_id = ?",
                    (document_id,),
                )

    def purge(
        self,
        report_id: str,
        *,
        expected_lifecycle_version: int,
        confirmed_fact_action: str,
        artifact_actions: dict[str, str],
        actor: str = "user",
    ) -> dict[str, Any]:
        actor = self._require_user(actor)
        normalized_fact_action = confirmed_fact_action.strip().casefold()
        if normalized_fact_action not in {"deactivate", "cancel", "not_applicable"}:
            raise ValueError(
                "confirmed_fact_action must be deactivate, cancel, or not_applicable"
            )
        now_dt = self._now()
        now = _iso(now_dt)
        staged_files: list[tuple[Path, Path]] = []
        managed_source_staged = False
        final_result: dict[str, Any] | None = None
        database_committed = False
        try:
            with self.repository.transaction(write=True) as connection:
                report_row = connection.execute(
                    "SELECT * FROM source_document_purge_reports WHERE report_id = ?",
                    (report_id.strip(),),
                ).fetchone()
                if report_row is None:
                    raise ValueError("purge report does not exist")
                report = self.repository.report_from_row(report_row)
                state = self.repository.state_from_row(
                    self._state_row(connection, report.document_id)
                )
                if report.status == "executed" and state.status == "purged":
                    return {
                        "purged": True,
                        "idempotentReplay": True,
                        "reportId": report.report_id,
                        "state": state.to_public_dict(),
                    }
                if state.version != expected_lifecycle_version:
                    raise RuntimeError("document lifecycle changed; reload and retry")
                if report.status != "preview" or state.status != "purge_pending":
                    raise RuntimeError("purge report is no longer executable")
                if report.lifecycle_version != state.version:
                    raise RuntimeError("purge report lifecycle version is stale")
                if _parse_timestamp(report.expires_at) <= now_dt:
                    raise RuntimeError("purge report expired; preview the impact again")
                current_payload, current_dependency = self._impact_payload(
                    connection,
                    document_id=state.document_id,
                    now=now_dt,
                )
                if current_dependency != report.dependency_fingerprint:
                    raise RuntimeError("purge dependencies changed; preview the impact again")
                confirmed = current_payload["confirmedFacts"]
                if confirmed and normalized_fact_action == "cancel":
                    new_version = state.version + 1
                    connection.execute(
                        """
                        UPDATE source_document_purge_reports
                        SET status = 'cancelled', updated_at = ? WHERE report_id = ?
                        """,
                        (now, report.report_id),
                    )
                    connection.execute(
                        """
                        UPDATE source_document_lifecycle_states
                        SET status = 'removed', version = ?, purge_scheduled_at = '',
                            updated_at = ? WHERE document_id = ? AND version = ?
                        """,
                        (new_version, now, state.document_id, state.version),
                    )
                    self._audit(
                        connection,
                        document_id=state.document_id,
                        event_type="purge_cancelled_to_preserve_confirmed_facts",
                        actor=actor,
                        lifecycle_version=new_version,
                        details={"reportId": report.report_id},
                        now=now,
                    )
                    cancelled_state = self.repository.state_from_row(
                        self._state_row(connection, state.document_id)
                    )
                    final_result = {
                        "purged": False,
                        "cancelled": True,
                        "reasonCode": "confirmed_facts_preserved",
                        "reportId": report.report_id,
                        "state": cancelled_state.to_public_dict(),
                    }
                else:
                    if confirmed and normalized_fact_action != "deactivate":
                        raise ValueError(
                            "confirmed facts require explicit deactivate or cancel"
                        )
                    if not confirmed and normalized_fact_action == "cancel":
                        raise ValueError("cancel is only a confirmed-fact preservation choice")
                    normalized_artifacts = self._normalize_artifact_actions(
                        current_payload["dependentArtifacts"],
                        artifact_actions,
                    )
                    document_row = connection.execute(
                        "SELECT source_path FROM source_documents WHERE document_id = ?",
                        (state.document_id,),
                    ).fetchone()
                    assert document_row is not None
                    managed, managed_path = self._is_managed_source(
                        str(document_row["source_path"])
                    )
                    if managed and managed_path is not None and managed_path.is_file():
                        assert self.managed_vault_root is not None
                        quarantine = self.managed_vault_root / ".purge_quarantine"
                        quarantine.mkdir(parents=True, exist_ok=True)
                        staged_source = quarantine / f"{uuid4().hex}.purge"
                        os.replace(managed_path, staged_source)
                        staged_files.append((managed_path, staged_source))
                        managed_source_staged = True

                    managed_export_files = self._managed_resume_export_files(
                        current_payload["dependentArtifacts"]
                    )
                    if managed_export_files:
                        assert self.managed_export_root is not None
                        export_quarantine = (
                            self.managed_export_root / ".purge_quarantine"
                        )
                        export_quarantine.mkdir(parents=True, exist_ok=True)
                        for export_file in managed_export_files:
                            original_export = export_file["path"]
                            assert isinstance(original_export, Path)
                            staged_export = (
                                export_quarantine / f"{uuid4().hex}.purge"
                            )
                            os.replace(original_export, staged_export)
                            staged_files.append(
                                (original_export, staged_export)
                            )

                    deactivated_count = self._deactivate_confirmed_facts(
                        connection,
                        current_payload,
                        now=now,
                    )
                    draft_deleted_count = self._delete_draft_facts(
                        connection,
                        current_payload,
                    )
                    for artifact in current_payload["dependentArtifacts"]:
                        key = str(artifact["actionKey"])
                        action = normalized_artifacts[key]
                        self._apply_artifact_action(
                            connection,
                            artifact=artifact,
                            action=action,
                            now=now,
                        )
                        connection.execute(
                            """
                            INSERT INTO source_document_artifact_invalidations(
                                invalidation_id, document_id, report_id,
                                artifact_type, artifact_id, action,
                                reason_code, created_at
                            ) VALUES (?, ?, ?, ?, ?, ?, 'source_document_purged', ?)
                            """,
                            (
                                f"document_artifact_invalidation_{uuid4().hex}",
                                state.document_id,
                                report.report_id,
                                str(artifact["artifactType"]),
                                str(artifact["artifactId"]),
                                action,
                                now,
                            ),
                        )
                    connection.execute(
                        "DELETE FROM offer_claim_source_anchors WHERE document_id = ?",
                        (state.document_id,),
                    )
                    self._delete_optional_document_data(connection, state.document_id)
                    deleted = connection.execute(
                        "DELETE FROM source_documents WHERE document_id = ?",
                        (state.document_id,),
                    )
                    if deleted.rowcount != 1:
                        raise RuntimeError("source document disappeared during purge")
                    policy = self._policy_row(connection)
                    minimal_until = _iso(
                        now_dt
                        + timedelta(days=int(policy["minimal_audit_retention_days"]))
                    )
                    connection.execute(
                        """
                        INSERT INTO source_document_minimal_audit_records(
                            audit_id, document_id_hash, document_content_hash,
                            report_hash, event_type, retained_payload_json,
                            retain_until, created_at
                        ) VALUES (?, ?, ?, ?, 'purged', ?, ?, ?)
                        """,
                        (
                            f"document_minimal_audit_{uuid4().hex}",
                            sha256(state.document_id.encode("utf-8")).hexdigest(),
                            state.content_fingerprint,
                            report.report_fingerprint,
                            json.dumps(
                                {
                                    "confirmedFactsDeactivated": deactivated_count,
                                    "draftEvidenceDeleted": draft_deleted_count,
                                    "artifactsProcessed": len(
                                        current_payload["dependentArtifacts"]
                                    ),
                                },
                                sort_keys=True,
                            ),
                            minimal_until,
                            now,
                        ),
                    )
                    new_version = state.version + 1
                    connection.execute(
                        """
                        UPDATE source_document_lifecycle_states
                        SET status = 'purged', version = ?,
                            content_fingerprint = ?, file_sha256 = ?,
                            display_name = ?, source_path_hash = ?,
                            purged_at = ?, updated_at = ?
                        WHERE document_id = ? AND version = ?
                          AND status = 'purge_pending'
                        """,
                        (
                            new_version,
                            PURGED_CONTENT_DIGEST,
                            PURGED_CONTENT_DIGEST,
                            PURGED_DISPLAY_NAME,
                            PURGED_CONTENT_DIGEST,
                            now,
                            now,
                            state.document_id,
                            state.version,
                        ),
                    )
                    connection.execute(
                        """
                        UPDATE source_document_purge_reports
                        SET status = 'executed', updated_at = ? WHERE report_id = ?
                        """,
                        (now, report.report_id),
                    )
                    self._audit(
                        connection,
                        document_id=state.document_id,
                        event_type="purged",
                        actor=actor,
                        lifecycle_version=new_version,
                        details={
                            "reportId": report.report_id,
                            "confirmedFactsDeactivated": deactivated_count,
                            "draftEvidenceDeleted": draft_deleted_count,
                            "artifactsProcessed": len(
                                current_payload["dependentArtifacts"]
                            ),
                            "managedOriginalCleared": managed_source_staged,
                            "managedResumeExportFilesCleared": len(
                                staged_files
                            ) - int(managed_source_staged),
                        },
                        now=now,
                    )
                    final_state = self.repository.state_from_row(
                        self._state_row(connection, state.document_id)
                    )
                    final_result = {
                        "purged": True,
                        "cancelled": False,
                        "idempotentReplay": False,
                        "reportId": report.report_id,
                        "state": final_state.to_public_dict(),
                        "clearedBySystem": current_payload["clearedBySystem"],
                        "retainedUntil": current_payload["retainedUntil"],
                        "userActionRequired": current_payload["userActionRequired"],
                        "confirmedFactsDeactivated": deactivated_count,
                        "draftEvidenceDeleted": draft_deleted_count,
                        "artifactsProcessed": len(
                            current_payload["dependentArtifacts"]
                        ),
                        "externalCallsPerformed": False,
                    }
            database_committed = True
            deletion_pending = 0
            quarantine_directories: set[Path] = set()
            for _, staged_file in staged_files:
                quarantine_directories.add(staged_file.parent)
                try:
                    staged_file.unlink(missing_ok=True)
                except OSError:
                    deletion_pending += 1
            for quarantine_directory in quarantine_directories:
                try:
                    quarantine_directory.rmdir()
                except OSError:
                    pass
            if deletion_pending:
                # Quarantined files are outside application read paths. Surface
                # local cleanup debt without restoring private content after
                # the database purge has committed.
                assert final_result is not None
                final_result["managedFileDeletionPending"] = True
                final_result["managedFileDeletionPendingCount"] = (
                    deletion_pending
                )
            assert final_result is not None
            return final_result
        except Exception:
            if not database_committed:
                quarantine_directories: set[Path] = set()
                for original_file, staged_file in reversed(staged_files):
                    quarantine_directories.add(staged_file.parent)
                    if staged_file.exists() and not original_file.exists():
                        original_file.parent.mkdir(parents=True, exist_ok=True)
                        os.replace(staged_file, original_file)
                for quarantine_directory in quarantine_directories:
                    try:
                        quarantine_directory.rmdir()
                    except OSError:
                        pass
            raise

    def analysis_projection(
        self,
        document_id: str,
        *,
        analysis_run_id: str = "",
        cache_hit: bool | None = None,
    ) -> dict[str, Any]:
        if cache_hit is not None and not isinstance(cache_hit, bool):
            raise ValueError("cache_hit must be a boolean when supplied")
        with self.repository.transaction() as connection:
            state = self.repository.state_from_row(
                self._state_row(connection, document_id)
            )
            document = connection.execute(
                "SELECT * FROM source_documents WHERE document_id = ?",
                (document_id.strip(),),
            ).fetchone()
            if state.status == "purged" or document is None:
                return {
                    "documentId": state.document_id,
                    "lifecycleStatus": state.status,
                    "contentAvailable": False,
                    "tokenCountIsEstimated": True,
                    "externalCallsPerformed": False,
                }
            parameters: list[object] = [state.document_id]
            run_filter = ""
            if analysis_run_id.strip():
                run_filter = " AND analysis_run_id = ?"
                parameters.append(analysis_run_id.strip())
            run = connection.execute(
                f"""
                SELECT * FROM document_analysis_runs
                WHERE document_id = ?{run_filter}
                ORDER BY updated_at DESC, analysis_run_id DESC LIMIT 1
                """,
                parameters,
            ).fetchone()
            used_ids = (
                [str(value) for value in json.loads(str(run["used_segment_ids_json"]))]
                if run is not None
                else []
            )
            segment_rows: list[sqlite3.Row] = []
            if used_ids:
                placeholders = ",".join("?" for _ in used_ids)
                segment_rows = connection.execute(
                    f"""
                    SELECT segment_id, ordinal, locator_json, character_count,
                           token_estimate FROM source_document_segments
                    WHERE document_id = ? AND segment_id IN ({placeholders})
                    ORDER BY ordinal, segment_id
                    """,
                    (state.document_id, *used_ids),
                ).fetchall()
            estimated_tokens = sum(int(row["token_estimate"]) for row in segment_rows)
            returned_characters = sum(int(row["character_count"]) for row in segment_rows)
            stored_response: dict[str, Any] = {}
            if run is not None:
                run_payload = _json_object(run["result_json"])
                stored_response = (
                    dict(run_payload["response"])
                    if run_payload.get("cacheKind") == "orchestrator_input_cache"
                    and isinstance(run_payload.get("response"), dict)
                    else run_payload
                )
            stored_usage = stored_response.get("analysisUsage", {})
            if isinstance(stored_usage, dict):
                returned_characters = int(
                    stored_usage.get("returnedCharacters", returned_characters) or 0
                )
                estimated_tokens = int(
                    stored_usage.get("estimatedTokens", estimated_tokens) or 0
                )
            inferred_cache_hit = bool(
                stored_response.get("cacheHit", False)
                or (
                    isinstance(stored_usage, dict)
                    and stored_usage.get("cacheHit", False)
                )
            )
            effective_cache_hit = inferred_cache_hit if cache_hit is None else cache_hit
            _, evidence_ids, source_references = self._analysis_source_catalog(
                connection,
                state.document_id,
            )
            confirmed, drafts, _ = self._candidate_fact_dependencies(
                connection,
                document_id=state.document_id,
                segment_ids={str(row["segment_id"]) for row in segment_rows},
                evidence_ids=evidence_ids,
                source_references=source_references,
            )
            return {
                "documentId": state.document_id,
                "lifecycleStatus": state.status,
                "contentAvailable": True,
                "extraction": {
                    "status": str(document["extraction_status"]),
                    "characters": int(document["extracted_characters"]),
                    "segmentCount": int(document["segment_count"]),
                },
                "authorization": {
                    "codexAccessGranted": bool(document["codex_access_granted"])
                    and state.status == "active"
                },
                "analysis": {
                    "status": str(run["status"]) if run is not None else "not_started",
                    "analysisRunId": str(run["analysis_run_id"]) if run is not None else "",
                    "usedSegments": [
                        {
                            "segmentId": str(row["segment_id"]),
                            "ordinal": int(row["ordinal"]),
                            "locator": _safe_locator(_json_object(row["locator_json"])),
                            "characterCount": int(row["character_count"]),
                            "estimatedTokens": int(row["token_estimate"]),
                            "tokenCountIsEstimated": True,
                        }
                        for row in segment_rows
                    ],
                    "returnedCharacters": returned_characters,
                    "estimatedTokens": estimated_tokens,
                    "tokenCountIsEstimated": True,
                    "cacheHit": effective_cache_hit,
                    "estimatedTokensSaved": estimated_tokens if effective_cache_hit else 0,
                },
                "review": {
                    "draftFactCount": len(drafts),
                    "confirmedFactCount": len(confirmed),
                    "confirmationRequired": bool(drafts),
                    "draftGenerationStatus": (
                        "drafts_generated" if drafts else "no_pending_drafts"
                    ),
                    "userConfirmationStatus": (
                        "pending"
                        if drafts
                        else ("confirmed" if confirmed else "not_applicable")
                    ),
                },
                "externalCallsPerformed": False,
            }

    def cleanup_expired_retention(
        self,
        *,
        actor: str = "system",
    ) -> dict[str, int]:
        if actor.strip().casefold() not in {"system", "user"}:
            raise ValueError("retention cleanup actor is invalid")
        now_dt = self._now()
        now = _iso(now_dt)
        with self.repository.transaction(write=True) as connection:
            expired_reports = connection.execute(
                """
                SELECT report_id, document_id, lifecycle_version
                FROM source_document_purge_reports
                WHERE status = 'preview' AND expires_at <= ?
                """,
                (now,),
            ).fetchall()
            returned_to_removed = 0
            for report in expired_reports:
                connection.execute(
                    """
                    UPDATE source_document_purge_reports
                    SET status = 'expired', updated_at = ? WHERE report_id = ?
                    """,
                    (now, str(report["report_id"])),
                )
                changed = connection.execute(
                    """
                    UPDATE source_document_lifecycle_states
                    SET status = 'removed', version = version + 1,
                        purge_scheduled_at = '', updated_at = ?
                    WHERE document_id = ? AND status = 'purge_pending'
                      AND last_impact_report_id = ?
                    """,
                    (
                        now,
                        str(report["document_id"]),
                        str(report["report_id"]),
                    ),
                )
                returned_to_removed += max(0, changed.rowcount)
            audits_deleted = connection.execute(
                "DELETE FROM source_document_minimal_audit_records WHERE retain_until <= ?",
                (now,),
            ).rowcount
            policy = self._policy_row(connection)
            report_cutoff = _iso(
                now_dt - timedelta(days=int(policy["impact_report_ttl_days"]))
            )
            deletable_reports = [
                str(row["report_id"])
                for row in connection.execute(
                    """
                    SELECT report_id FROM source_document_purge_reports
                    WHERE status IN ('expired', 'cancelled', 'executed')
                      AND updated_at <= ?
                    """,
                    (report_cutoff,),
                ).fetchall()
            ]
            reports_deleted = 0
            if deletable_reports:
                placeholders = ",".join("?" for _ in deletable_reports)
                connection.execute(
                    f"""
                    UPDATE source_document_lifecycle_states
                    SET last_impact_report_id = ''
                    WHERE last_impact_report_id IN ({placeholders})
                    """,
                    deletable_reports,
                )
                connection.execute(
                    f"""
                    DELETE FROM source_document_artifact_invalidations
                    WHERE report_id IN ({placeholders})
                    """,
                    deletable_reports,
                )
                reports_deleted = connection.execute(
                    f"""
                    DELETE FROM source_document_purge_reports
                    WHERE report_id IN ({placeholders})
                    """,
                    deletable_reports,
                ).rowcount

        backups_deleted = 0
        backup_directory = (self.path.parent / "backups").resolve(strict=False)
        if backup_directory.is_dir():
            cutoff = now_dt - timedelta(days=int(policy["backup_retention_days"]))
            patterns = (
                f"{self.path.stem}_before_v*.sqlite3",
                f"{self.path.stem}_v*.sqlite3",
            )
            for pattern in patterns:
                for candidate in backup_directory.glob(pattern):
                    resolved = candidate.resolve(strict=False)
                    try:
                        inside = os.path.commonpath(
                            (str(backup_directory), str(resolved))
                        ) == str(backup_directory)
                    except ValueError:
                        inside = False
                    if not inside or not resolved.is_file():
                        continue
                    modified = datetime.fromtimestamp(
                        resolved.stat().st_mtime,
                        tz=timezone.utc,
                    )
                    if modified <= cutoff:
                        resolved.unlink()
                        backups_deleted += 1
        return {
            "expiredReports": len(expired_reports),
            "returnedToRemoved": returned_to_removed,
            "minimalAuditsDeleted": max(0, audits_deleted),
            "reportsDeleted": max(0, reports_deleted),
            "backupsDeleted": backups_deleted,
        }
