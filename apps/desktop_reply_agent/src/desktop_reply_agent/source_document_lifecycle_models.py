from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from hashlib import sha256
import json
import re
from typing import Any


DOCUMENT_LIFECYCLE_CONTRACT_VERSION = "source_document_lifecycle_v1"
DOCUMENT_LIFECYCLE_STATUSES = frozenset(
    {"active", "removed", "purge_pending", "purged"}
)
PURGE_REPORT_STATUSES = frozenset(
    {"preview", "cancelled", "executed", "expired"}
)


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def semantic_fingerprint(value: object) -> str:
    material = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return sha256(material.encode("utf-8")).hexdigest()


def _identifier(value: object, field_name: str) -> str:
    normalized = str(value).strip()
    if not normalized or len(normalized) > 160 or any(
        character in normalized for character in "\r\n\x00"
    ):
        raise ValueError(f"{field_name} must be a bounded identifier")
    return normalized


def _timestamp(value: object, field_name: str, *, optional: bool = False) -> str:
    normalized = str(value).strip()
    if optional and not normalized:
        return ""
    try:
        parsed = datetime.fromisoformat(normalized.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"{field_name} must be an ISO-8601 timestamp") from exc
    if parsed.tzinfo is None:
        raise ValueError(f"{field_name} must include a timezone")
    return normalized


def _sha256(value: object, field_name: str, *, optional: bool = False) -> str:
    normalized = str(value).strip().casefold()
    if optional and not normalized:
        return ""
    if not re.fullmatch(r"[0-9a-f]{64}", normalized):
        raise ValueError(f"{field_name} must be a SHA-256 digest")
    return normalized


@dataclass(slots=True)
class DocumentLifecycleState:
    document_id: str
    status: str
    version: int
    content_fingerprint: str
    file_sha256: str
    display_name: str
    source_path_hash: str
    removed_at: str = ""
    restored_at: str = ""
    purge_scheduled_at: str = ""
    purged_at: str = ""
    last_impact_report_id: str = ""
    created_at: str = field(default_factory=utc_now_iso)
    updated_at: str = field(default_factory=utc_now_iso)

    def validate(self) -> None:
        self.document_id = _identifier(self.document_id, "document_id")
        self.status = str(self.status).strip()
        if self.status not in DOCUMENT_LIFECYCLE_STATUSES:
            raise ValueError("document lifecycle status is invalid")
        if type(self.version) is not int or self.version < 1:
            raise ValueError("document lifecycle version must be positive")
        self.content_fingerprint = _sha256(
            self.content_fingerprint, "content_fingerprint"
        )
        self.file_sha256 = _sha256(self.file_sha256, "file_sha256")
        self.source_path_hash = _sha256(
            self.source_path_hash, "source_path_hash"
        )
        self.display_name = " ".join(str(self.display_name).split())[:260]
        if not self.display_name:
            raise ValueError("display_name is required")
        self.removed_at = _timestamp(
            self.removed_at, "removed_at", optional=True
        )
        self.restored_at = _timestamp(
            self.restored_at, "restored_at", optional=True
        )
        self.purge_scheduled_at = _timestamp(
            self.purge_scheduled_at, "purge_scheduled_at", optional=True
        )
        self.purged_at = _timestamp(
            self.purged_at, "purged_at", optional=True
        )
        if self.last_impact_report_id:
            self.last_impact_report_id = _identifier(
                self.last_impact_report_id, "last_impact_report_id"
            )
        self.created_at = _timestamp(self.created_at, "created_at")
        self.updated_at = _timestamp(self.updated_at, "updated_at")

    def to_public_dict(self) -> dict[str, object]:
        self.validate()
        return {
            "contractVersion": DOCUMENT_LIFECYCLE_CONTRACT_VERSION,
            "documentId": self.document_id,
            "status": self.status,
            "version": self.version,
            "displayName": self.display_name,
            "contentFingerprint": self.content_fingerprint,
            "fileSha256": self.file_sha256,
            "codexAccessAllowed": False if self.status != "active" else None,
            "removedAt": self.removed_at,
            "restoredAt": self.restored_at,
            "purgeScheduledAt": self.purge_scheduled_at,
            "purgedAt": self.purged_at,
            "lastImpactReportId": self.last_impact_report_id,
            "createdAt": self.created_at,
            "updatedAt": self.updated_at,
        }


@dataclass(slots=True)
class DocumentRetentionPolicy:
    policy_id: str = "default"
    version: int = 1
    removed_document_retention_days: int = 30
    backup_retention_days: int = 30
    minimal_audit_retention_days: int = 180
    impact_report_ttl_days: int = 7
    actor: str = "system"
    created_at: str = field(default_factory=utc_now_iso)

    def validate(self) -> None:
        self.policy_id = _identifier(self.policy_id, "policy_id")
        if type(self.version) is not int or self.version < 1:
            raise ValueError("retention policy version must be positive")
        for value, label, minimum, maximum in (
            (
                self.removed_document_retention_days,
                "removed_document_retention_days",
                1,
                3650,
            ),
            (self.backup_retention_days, "backup_retention_days", 1, 3650),
            (
                self.minimal_audit_retention_days,
                "minimal_audit_retention_days",
                30,
                3650,
            ),
            (self.impact_report_ttl_days, "impact_report_ttl_days", 1, 30),
        ):
            if type(value) is not int or not minimum <= value <= maximum:
                raise ValueError(f"{label} is out of range")
        self.actor = str(self.actor).strip().casefold()
        if self.actor not in {"user", "system"}:
            raise ValueError("retention policy actor is invalid")
        self.created_at = _timestamp(self.created_at, "created_at")

    def semantic_dict(self) -> dict[str, object]:
        self.validate()
        return {
            "removedDocumentRetentionDays": self.removed_document_retention_days,
            "backupRetentionDays": self.backup_retention_days,
            "minimalAuditRetentionDays": self.minimal_audit_retention_days,
            "impactReportTtlDays": self.impact_report_ttl_days,
        }

    def to_public_dict(self) -> dict[str, object]:
        return {
            "contractVersion": DOCUMENT_LIFECYCLE_CONTRACT_VERSION,
            "policyId": self.policy_id,
            "version": self.version,
            **self.semantic_dict(),
            "actor": self.actor,
            "createdAt": self.created_at,
            "tokenAccountingIsEstimated": True,
            "retentionIsFinite": True,
        }


@dataclass(slots=True)
class DocumentPurgeImpactReport:
    report_id: str
    document_id: str
    report_version: int
    lifecycle_version: int
    dependency_fingerprint: str
    report_fingerprint: str
    status: str
    payload: dict[str, Any]
    expires_at: str
    created_at: str = field(default_factory=utc_now_iso)
    updated_at: str = field(default_factory=utc_now_iso)

    def validate(self) -> None:
        self.report_id = _identifier(self.report_id, "report_id")
        self.document_id = _identifier(self.document_id, "document_id")
        if type(self.report_version) is not int or self.report_version < 1:
            raise ValueError("report_version must be positive")
        if type(self.lifecycle_version) is not int or self.lifecycle_version < 1:
            raise ValueError("lifecycle_version must be positive")
        self.dependency_fingerprint = _sha256(
            self.dependency_fingerprint, "dependency_fingerprint"
        )
        self.report_fingerprint = _sha256(
            self.report_fingerprint, "report_fingerprint"
        )
        self.status = str(self.status).strip()
        if self.status not in PURGE_REPORT_STATUSES:
            raise ValueError("purge report status is invalid")
        if not isinstance(self.payload, dict):
            raise ValueError("purge report payload must be an object")
        for required in (
            "clearedBySystem",
            "retainedUntil",
            "userActionRequired",
            "confirmedFacts",
            "draftEvidence",
            "dependentArtifacts",
        ):
            if not isinstance(self.payload.get(required), list):
                raise ValueError(f"purge report requires {required}")
        self.expires_at = _timestamp(self.expires_at, "expires_at")
        self.created_at = _timestamp(self.created_at, "created_at")
        self.updated_at = _timestamp(self.updated_at, "updated_at")

    def to_public_dict(self) -> dict[str, Any]:
        self.validate()
        return {
            "contractVersion": DOCUMENT_LIFECYCLE_CONTRACT_VERSION,
            "reportId": self.report_id,
            "documentId": self.document_id,
            "reportVersion": self.report_version,
            "lifecycleVersion": self.lifecycle_version,
            "dependencyFingerprint": self.dependency_fingerprint,
            "reportFingerprint": self.report_fingerprint,
            "status": self.status,
            **self.payload,
            "expiresAt": self.expires_at,
            "createdAt": self.created_at,
            "updatedAt": self.updated_at,
        }
