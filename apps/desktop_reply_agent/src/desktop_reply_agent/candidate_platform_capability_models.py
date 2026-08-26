from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from hashlib import sha256
import json
import re
from typing import Any

from .candidate_platform_connector import PLATFORM_OPERATIONS, reject_private_locator


CANDIDATE_PLATFORM_CAPABILITY_SCHEMA_VERSION = 21
CANDIDATE_PLATFORM_CAPABILITY_MIGRATION_NAME = (
    "candidate_platform_connector_capability_truth_and_zhilian_preview"
)
BASELINE_TESTED_OPERATIONS = frozenset({"login_status", "search", "detail"})
COMMUNICATION_TESTED_OPERATIONS = frozenset(
    {"inbox", "conversation_target", "reply_preview"}
)
_PLATFORM_ID = re.compile(r"[a-z0-9][a-z0-9_-]{1,63}")
_VERSION = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+-]{0,99}")
_ERROR_CODE = re.compile(r"[a-z][a-z0-9_]{1,99}")


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def canonical_json(value: object) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def _timestamp(value: str, label: str, *, allow_empty: bool = False) -> str:
    normalized = str(value).strip()
    if not normalized and allow_empty:
        return ""
    if not normalized:
        raise ValueError(f"{label} is required")
    parsed = datetime.fromisoformat(normalized.replace("Z", "+00:00"))
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(f"{label} must include a timezone")
    return normalized


def _capabilities(values: tuple[str, ...], label: str) -> tuple[str, ...]:
    normalized = tuple(dict.fromkeys(str(item).strip() for item in values))
    if normalized != values or not set(normalized) <= PLATFORM_OPERATIONS:
        raise ValueError(f"{label} contains unknown, empty, or duplicate operations")
    return normalized


@dataclass(frozen=True, slots=True)
class CandidatePlatformCapabilityState:
    platform_id: str
    connector_version: str
    profile_scope: str
    declared: bool
    declaration_enabled_hint: bool
    installed: bool
    logged_in: bool
    tested: bool
    read_only: bool
    prefill: bool
    communication: bool
    risk_paused: bool
    declared_capabilities: tuple[str, ...]
    tested_capabilities: tuple[str, ...]
    last_success_at: str = ""
    last_error_code: str = ""
    last_observed_at: str = field(default_factory=utc_now_iso)
    revision: int = 1
    external_writes_enabled: bool = False

    def validate(self) -> None:
        if not _PLATFORM_ID.fullmatch(self.platform_id):
            raise ValueError("platform_id must be a normalized lowercase identifier")
        if not _VERSION.fullmatch(self.connector_version):
            raise ValueError("connector_version is invalid")
        if self.profile_scope != f"project_browser_profile:{self.platform_id}":
            raise ValueError("platform capability must bind its project browser profile")
        for name in (
            "declared",
            "declaration_enabled_hint",
            "installed",
            "logged_in",
            "tested",
            "read_only",
            "prefill",
            "communication",
            "risk_paused",
            "external_writes_enabled",
        ):
            if type(getattr(self, name)) is not bool:
                raise ValueError(f"{name} must be a boolean")
        declared_capabilities = _capabilities(
            self.declared_capabilities,
            "declared_capabilities",
        )
        tested_capabilities = _capabilities(
            self.tested_capabilities,
            "tested_capabilities",
        )
        if not set(tested_capabilities) <= set(declared_capabilities):
            raise ValueError("tested capabilities must be declared first")
        if self.installed and not self.declared:
            raise ValueError("installed connector must also be declared")
        if self.logged_in and not self.installed:
            raise ValueError("logged-in connector must be installed")
        if self.risk_paused and self.logged_in:
            raise ValueError("risk-paused connector cannot remain logged in")
        expected_tested = BASELINE_TESTED_OPERATIONS <= set(tested_capabilities)
        if self.tested != expected_tested:
            raise ValueError("tested state must reflect the baseline tested operations")
        if self.tested and not self.installed:
            raise ValueError("tested connector must be installed")
        expected_prefill = (
            "application_prefill_preview" in tested_capabilities
        )
        if self.prefill != expected_prefill:
            raise ValueError("prefill state must reflect a tested prefill preview")
        expected_communication = COMMUNICATION_TESTED_OPERATIONS <= set(
            tested_capabilities
        )
        if self.communication != expected_communication:
            raise ValueError(
                "communication state must reflect all tested communication previews"
            )
        if tested_capabilities and not self.last_success_at:
            raise ValueError("tested capability state requires last_success_at")
        _timestamp(self.last_success_at, "last_success_at", allow_empty=True)
        _timestamp(self.last_observed_at, "last_observed_at")
        if self.last_error_code and not _ERROR_CODE.fullmatch(self.last_error_code):
            raise ValueError("last_error_code must be a bounded snake_case code")
        if type(self.revision) is not int or self.revision < 1:
            raise ValueError("capability revision must be a positive integer")
        if self.external_writes_enabled:
            raise ValueError("T013 connector capability cannot enable external writes")
        if self.communication and not self.read_only:
            raise ValueError("communication is a preview capability while read-only")

    @property
    def available(self) -> bool:
        self.validate()
        return (
            self.declared
            and self.installed
            and self.logged_in
            and self.tested
            and self.read_only
            and not self.risk_paused
        )

    @property
    def availability_reason_codes(self) -> tuple[str, ...]:
        reasons: list[str] = []
        if not self.declared:
            reasons.append("not_declared")
        if not self.installed:
            reasons.append("not_installed")
        if not self.logged_in:
            reasons.append("not_logged_in")
        if not self.tested:
            reasons.append("not_tested")
        if not self.read_only:
            reasons.append("read_only_policy_missing")
        if self.risk_paused:
            reasons.append("risk_paused")
        return tuple(reasons)

    @property
    def fingerprint(self) -> str:
        return sha256(
            canonical_json(self.to_dict(include_fingerprint=False)).encode("utf-8")
        ).hexdigest()

    def to_dict(self, *, include_fingerprint: bool = True) -> dict[str, Any]:
        self.validate()
        result: dict[str, Any] = {
            "platformId": self.platform_id,
            "connectorVersion": self.connector_version,
            "profileScope": self.profile_scope,
            "declared": self.declared,
            "yamlEnabledHint": self.declaration_enabled_hint,
            "installed": self.installed,
            "loggedIn": self.logged_in,
            "tested": self.tested,
            "readOnly": self.read_only,
            "prefill": self.prefill,
            "communication": self.communication,
            "riskPaused": self.risk_paused,
            "lastSuccessAt": self.last_success_at,
            "lastErrorCode": self.last_error_code,
            "lastObservedAt": self.last_observed_at,
            "declaredCapabilities": list(self.declared_capabilities),
            "testedCapabilities": list(self.tested_capabilities),
            "revision": self.revision,
            "available": self.available,
            "availabilityReasonCodes": list(self.availability_reason_codes),
            "externalWritesEnabled": False,
        }
        if include_fingerprint:
            result["fingerprint"] = self.fingerprint
        return result

    def evolve(
        self,
        *,
        observed_at: str | None = None,
        **changes: object,
    ) -> "CandidatePlatformCapabilityState":
        updated = replace(
            self,
            revision=self.revision + 1,
            last_observed_at=observed_at or utc_now_iso(),
            **changes,
        )
        updated.validate()
        return updated


@dataclass(frozen=True, slots=True)
class CandidatePlatformCapabilityEvent:
    event_id: str
    platform_id: str
    action: str
    actor: str
    from_revision: int
    to_revision: int
    payload: dict[str, Any]
    created_at: str = field(default_factory=utc_now_iso)

    def validate(self) -> None:
        if not re.fullmatch(r"evt_[0-9a-f]{32}", self.event_id):
            raise ValueError("capability event_id is invalid")
        if not _PLATFORM_ID.fullmatch(self.platform_id):
            raise ValueError("capability event platform_id is invalid")
        if not _ERROR_CODE.fullmatch(self.action):
            raise ValueError("capability event action is invalid")
        if self.actor not in {"system", "connector", "user", "migration"}:
            raise ValueError("capability event actor is invalid")
        if (
            type(self.from_revision) is not int
            or self.from_revision < 0
            or type(self.to_revision) is not int
            or self.to_revision != self.from_revision + 1
        ):
            raise ValueError("capability event revisions are invalid")
        if not isinstance(self.payload, dict) or len(canonical_json(self.payload)) > 8_000:
            raise ValueError("capability event payload is invalid or too large")
        reject_private_locator(self.payload, "capability event payload")
        _timestamp(self.created_at, "event created_at")

    def to_dict(self) -> dict[str, Any]:
        self.validate()
        return {
            "eventId": self.event_id,
            "platformId": self.platform_id,
            "action": self.action,
            "actor": self.actor,
            "fromRevision": self.from_revision,
            "toRevision": self.to_revision,
            "payload": dict(self.payload),
            "createdAt": self.created_at,
        }


class CandidatePlatformCapabilityConflictError(ValueError):
    def __init__(self, expected_revision: int, current_revision: int) -> None:
        self.expected_revision = expected_revision
        self.current_revision = current_revision
        super().__init__(
            "platform capability revision conflict: "
            f"expected={expected_revision}, current={current_revision}"
        )


class CandidatePlatformCapabilityStateError(ValueError):
    pass


class CandidatePlatformCapabilityAuthorizationError(PermissionError):
    pass
