from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from enum import Enum
from hashlib import sha256
import json
from typing import Any


class IncidentState(str, Enum):
    RECEIVED = "received"
    VALIDATED = "validated"
    CORRELATED = "correlated"
    EVIDENCE_RETRIEVED = "evidence_retrieved"
    RISK_CLASSIFIED = "risk_classified"
    RECOMMENDATION_DRAFTED = "recommendation_drafted"
    HUMAN_REVIEW_REQUIRED = "human_review_required"
    FAILED_CLOSED = "failed_closed"


class RiskLevel(str, Enum):
    UNKNOWN = "unknown"
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


_SEVERITIES = {"info", "warning", "high", "critical"}


def parse_utc(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("timestamp must include an explicit timezone")
    return parsed.astimezone(timezone.utc)


def canonical_hash(value: Any) -> str:
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return sha256(payload.encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class AlarmEvent:
    event_id: str
    site_id: str
    asset_id: str
    signal_code: str
    severity: str
    observed_at: str
    source: str = "synthetic_fixture"
    schema_version: str = "power_alarm_v1"
    value: float | None = None

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "AlarmEvent":
        required = ("event_id", "site_id", "asset_id", "signal_code", "severity", "observed_at")
        missing = [name for name in required if not str(raw.get(name, "")).strip()]
        if missing:
            raise ValueError(f"missing required alarm fields: {', '.join(missing)}")
        severity = str(raw["severity"]).lower()
        if severity not in _SEVERITIES:
            raise ValueError(f"unsupported severity: {severity}")
        parse_utc(str(raw["observed_at"]))
        return cls(
            event_id=str(raw["event_id"]),
            site_id=str(raw["site_id"]),
            asset_id=str(raw["asset_id"]),
            signal_code=str(raw["signal_code"]),
            severity=severity,
            observed_at=str(raw["observed_at"]),
            source=str(raw.get("source", "synthetic_fixture")),
            schema_version=str(raw.get("schema_version", "power_alarm_v1")),
            value=float(raw["value"]) if raw.get("value") is not None else None,
        )

    @property
    def fingerprint(self) -> str:
        return canonical_hash(asdict(self))


@dataclass(frozen=True, slots=True)
class KnowledgeArticle:
    article_id: str
    title: str
    version: str
    signals: tuple[str, ...]
    advisory_steps: tuple[str, ...]
    source_label: str

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "KnowledgeArticle":
        return cls(
            article_id=str(raw["article_id"]),
            title=str(raw["title"]),
            version=str(raw["version"]),
            signals=tuple(str(item) for item in raw["signals"]),
            advisory_steps=tuple(str(item) for item in raw["advisory_steps"]),
            source_label=str(raw.get("source_label", "synthetic_runbook")),
        )


@dataclass(frozen=True, slots=True)
class Citation:
    article_id: str
    title: str
    version: str
    source_label: str


@dataclass(frozen=True, slots=True)
class IncidentResult:
    incident_id: str
    site_id: str
    asset_id: str
    state: IncidentState
    risk_level: RiskLevel
    transitions: tuple[str, ...]
    unique_event_count: int
    duplicate_event_count: int
    citations: tuple[Citation, ...]
    advisory_steps: tuple[str, ...]
    approval_required: bool
    control_write_allowed: bool
    fail_closed_reason: str | None
    input_fingerprint: str
    knowledge_fingerprint: str
    recommendation_fingerprint: str
    data_boundary: str = "synthetic_or_public_schema_only"
    execution_boundary: str = "advisory_only_no_scada_or_ems_write"

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["state"] = self.state.value
        data["risk_level"] = self.risk_level.value
        return data

