from __future__ import annotations

from contextlib import AbstractContextManager
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from threading import BoundedSemaphore, Lock
from typing import Any, Iterable

from .audit import AuditChain
from .models import (
    AlarmEvent,
    Citation,
    IncidentResult,
    IncidentState,
    KnowledgeArticle,
    RiskLevel,
    canonical_hash,
    parse_utc,
)


class AuthorizationError(PermissionError):
    pass


class ConflictError(ValueError):
    pass


class BackpressureError(RuntimeError):
    pass


class DataBoundaryError(ValueError):
    pass


class KnowledgeBase:
    def __init__(
        self,
        articles: Iterable[KnowledgeArticle],
        *,
        available: bool = True,
        allowed_source_labels: set[str] | None = None,
    ) -> None:
        self._articles = tuple(articles)
        self.available = available
        self.allowed_source_labels = allowed_source_labels or {
            "synthetic_runbook",
            "public_non_operational_reference",
        }

    @classmethod
    def from_json(cls, path: str | Path) -> "KnowledgeBase":
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
        return cls(KnowledgeArticle.from_dict(item) for item in raw["articles"])

    def retrieve(self, signal_codes: set[str]) -> tuple[KnowledgeArticle, ...]:
        if not self.available:
            return ()
        return tuple(
            article
            for article in self._articles
            if article.source_label in self.allowed_source_labels
            and signal_codes.intersection(article.signals)
        )


class _AdmissionLease(AbstractContextManager["_AdmissionLease"]):
    def __init__(self, semaphore: BoundedSemaphore) -> None:
        self._semaphore = semaphore
        self._released = False

    def __enter__(self) -> "_AdmissionLease":
        return self

    def __exit__(self, *args: Any) -> None:
        if not self._released:
            self._released = True
            self._semaphore.release()


class AdmissionController:
    """Non-blocking local admission control; saturation fails fast with backpressure."""

    def __init__(self, max_in_flight: int) -> None:
        if max_in_flight < 1:
            raise ValueError("max_in_flight must be positive")
        self.max_in_flight = max_in_flight
        self._semaphore = BoundedSemaphore(max_in_flight)

    def acquire(self) -> _AdmissionLease:
        if not self._semaphore.acquire(blocking=False):
            raise BackpressureError("incident analysis capacity exhausted")
        return _AdmissionLease(self._semaphore)


class IncidentCopilot:
    def __init__(
        self,
        knowledge_base: KnowledgeBase,
        *,
        stale_after: timedelta = timedelta(minutes=15),
        future_tolerance: timedelta = timedelta(minutes=1),
        allowed_event_sources: set[str] | None = None,
        audit: AuditChain | None = None,
    ) -> None:
        self.knowledge_base = knowledge_base
        self.stale_after = stale_after
        self.future_tolerance = future_tolerance
        self.allowed_event_sources = allowed_event_sources or {
            "synthetic_fixture",
            "public_schema_fixture",
        }
        self.audit = audit or AuditChain()

    def analyze(
        self,
        raw_events: Iterable[dict[str, Any] | AlarmEvent],
        *,
        authorized_sites: set[str],
        now: datetime | None = None,
    ) -> IncidentResult:
        now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
        events = tuple(
            item if isinstance(item, AlarmEvent) else AlarmEvent.from_dict(item)
            for item in raw_events
        )
        self.audit.append("incident_received", {"event_count": len(events)})
        if not events:
            raise ValueError("at least one alarm event is required")
        invalid_sources = sorted({event.source for event in events} - self.allowed_event_sources)
        if invalid_sources:
            self.audit.append("data_boundary_denied", {"sources": invalid_sources})
            raise DataBoundaryError(
                f"event source is outside the synthetic/public fixture boundary: {', '.join(invalid_sources)}"
            )

        sites = {event.site_id for event in events}
        assets = {event.asset_id for event in events}
        if len(sites) != 1 or len(assets) != 1:
            self.audit.append("incident_failed_closed", {"reason": "mixed_site_or_asset"})
            raise ConflictError("one analysis request must target exactly one site and one asset")
        site_id = next(iter(sites))
        asset_id = next(iter(assets))
        if site_id not in authorized_sites:
            self.audit.append("authorization_denied", {"site_id": site_id})
            raise AuthorizationError(f"caller is not authorized for site {site_id}")

        unique_by_id: dict[str, AlarmEvent] = {}
        duplicate_count = 0
        for event in events:
            existing = unique_by_id.get(event.event_id)
            if existing is None:
                unique_by_id[event.event_id] = event
            elif existing.fingerprint == event.fingerprint:
                duplicate_count += 1
            else:
                self.audit.append("incident_failed_closed", {"reason": "idempotency_conflict"})
                raise ConflictError(f"event id {event.event_id} was reused with different content")

        ordered = tuple(sorted(unique_by_id.values(), key=lambda item: parse_utc(item.observed_at)))
        transitions = [IncidentState.RECEIVED.value, IncidentState.VALIDATED.value, IncidentState.CORRELATED.value]
        input_fingerprint = canonical_hash([asdict(event) for event in ordered])
        incident_id = f"incident_{input_fingerprint[:16]}"
        newest_observation = max(parse_utc(event.observed_at) for event in ordered)
        if newest_observation - now > self.future_tolerance:
            return self._failed_closed(
                incident_id=incident_id,
                site_id=site_id,
                asset_id=asset_id,
                transitions=transitions,
                unique_count=len(ordered),
                duplicate_count=duplicate_count,
                input_fingerprint=input_fingerprint,
                reason="telemetry_from_future",
            )
        if now - newest_observation > self.stale_after:
            return self._failed_closed(
                incident_id=incident_id,
                site_id=site_id,
                asset_id=asset_id,
                transitions=transitions,
                unique_count=len(ordered),
                duplicate_count=duplicate_count,
                input_fingerprint=input_fingerprint,
                reason="telemetry_stale",
            )

        articles = self.knowledge_base.retrieve({event.signal_code for event in ordered})
        if not articles:
            return self._failed_closed(
                incident_id=incident_id,
                site_id=site_id,
                asset_id=asset_id,
                transitions=transitions,
                unique_count=len(ordered),
                duplicate_count=duplicate_count,
                input_fingerprint=input_fingerprint,
                reason="knowledge_unavailable_or_no_match",
            )

        transitions.append(IncidentState.EVIDENCE_RETRIEVED.value)
        risk_level = self._classify(ordered)
        transitions.append(IncidentState.RISK_CLASSIFIED.value)
        citations = tuple(
            Citation(article.article_id, article.title, article.version, article.source_label)
            for article in articles
        )
        advisory_steps = tuple(dict.fromkeys(step for article in articles for step in article.advisory_steps))
        knowledge_fingerprint = canonical_hash([asdict(article) for article in articles])
        recommendation_fingerprint = canonical_hash(
            {
                "incident_id": incident_id,
                "risk_level": risk_level.value,
                "knowledge_fingerprint": knowledge_fingerprint,
                "advisory_steps": advisory_steps,
                "control_write_allowed": False,
            }
        )
        transitions.append(IncidentState.RECOMMENDATION_DRAFTED.value)
        approval_required = risk_level in {RiskLevel.HIGH, RiskLevel.CRITICAL}
        state = IncidentState.RECOMMENDATION_DRAFTED
        if approval_required:
            state = IncidentState.HUMAN_REVIEW_REQUIRED
            transitions.append(state.value)
        result = IncidentResult(
            incident_id=incident_id,
            site_id=site_id,
            asset_id=asset_id,
            state=state,
            risk_level=risk_level,
            transitions=tuple(transitions),
            unique_event_count=len(ordered),
            duplicate_event_count=duplicate_count,
            citations=citations,
            advisory_steps=advisory_steps,
            approval_required=approval_required,
            control_write_allowed=False,
            fail_closed_reason=None,
            input_fingerprint=input_fingerprint,
            knowledge_fingerprint=knowledge_fingerprint,
            recommendation_fingerprint=recommendation_fingerprint,
        )
        self.audit.append(
            "incident_analyzed",
            {
                "incident_id": incident_id,
                "state": state.value,
                "risk_level": risk_level.value,
                "approval_required": approval_required,
                "control_write_allowed": False,
            },
        )
        return result

    def _failed_closed(
        self,
        *,
        incident_id: str,
        site_id: str,
        asset_id: str,
        transitions: list[str],
        unique_count: int,
        duplicate_count: int,
        input_fingerprint: str,
        reason: str,
    ) -> IncidentResult:
        transitions.append(IncidentState.FAILED_CLOSED.value)
        recommendation = ("停止自动研判并由授权人员核验数据与知识源后重新提交。",)
        result = IncidentResult(
            incident_id=incident_id,
            site_id=site_id,
            asset_id=asset_id,
            state=IncidentState.FAILED_CLOSED,
            risk_level=RiskLevel.UNKNOWN,
            transitions=tuple(transitions),
            unique_event_count=unique_count,
            duplicate_event_count=duplicate_count,
            citations=(),
            advisory_steps=recommendation,
            approval_required=True,
            control_write_allowed=False,
            fail_closed_reason=reason,
            input_fingerprint=input_fingerprint,
            knowledge_fingerprint="",
            recommendation_fingerprint=canonical_hash(
                {"incident_id": incident_id, "reason": reason, "control_write_allowed": False}
            ),
        )
        self.audit.append(
            "incident_failed_closed",
            {"incident_id": incident_id, "reason": reason, "control_write_allowed": False},
        )
        return result

    @staticmethod
    def _classify(events: tuple[AlarmEvent, ...]) -> RiskLevel:
        codes = {event.signal_code for event in events}
        severities = {event.severity for event in events}
        if "critical" in severities or "protection_trip" in codes:
            return RiskLevel.CRITICAL
        if "high" in severities or codes.intersection({"oil_temperature_high", "fan_failure"}):
            return RiskLevel.HIGH
        if sum(event.severity == "warning" for event in events) >= 2 or "vibration_abnormal" in codes:
            return RiskLevel.MEDIUM
        return RiskLevel.LOW


@dataclass(frozen=True, slots=True)
class ApprovalRecord:
    incident_id: str
    recommendation_fingerprint: str
    knowledge_fingerprint: str
    requested_by: str
    approved_by: str | None
    status: str
    scope: str = "advisory_handoff_only"


class ApprovalStore:
    """Binds approval to exact evidence and recommendation versions; never executes controls."""

    def __init__(self, approvers: set[str], *, audit: AuditChain | None = None) -> None:
        self.approvers = set(approvers)
        self.audit = audit or AuditChain()
        self._records: dict[str, ApprovalRecord] = {}
        self._lock = Lock()

    def request(self, result: IncidentResult, *, requested_by: str) -> ApprovalRecord:
        if not result.approval_required:
            raise ValueError("this recommendation does not require approval")
        record = ApprovalRecord(
            incident_id=result.incident_id,
            recommendation_fingerprint=result.recommendation_fingerprint,
            knowledge_fingerprint=result.knowledge_fingerprint,
            requested_by=requested_by,
            approved_by=None,
            status="pending",
        )
        with self._lock:
            self._records[result.incident_id] = record
        self.audit.append("approval_requested", {"incident_id": result.incident_id, "scope": record.scope})
        return record

    def approve(
        self,
        incident_id: str,
        *,
        recommendation_fingerprint: str,
        knowledge_fingerprint: str,
        approved_by: str,
    ) -> ApprovalRecord:
        if approved_by not in self.approvers:
            raise AuthorizationError("actor is not an authorized advisory approver")
        with self._lock:
            record = self._records.get(incident_id)
            if record is None:
                raise KeyError(f"no approval request for {incident_id}")
            if record.recommendation_fingerprint != recommendation_fingerprint:
                raise ConflictError("recommendation changed after approval request")
            if record.knowledge_fingerprint != knowledge_fingerprint:
                raise ConflictError("knowledge version changed after approval request")
            approved = ApprovalRecord(
                incident_id=record.incident_id,
                recommendation_fingerprint=record.recommendation_fingerprint,
                knowledge_fingerprint=record.knowledge_fingerprint,
                requested_by=record.requested_by,
                approved_by=approved_by,
                status="advisory_approved",
            )
            self._records[incident_id] = approved
        self.audit.append(
            "advisory_approved",
            {"incident_id": incident_id, "approved_by": approved_by, "scope": approved.scope},
        )
        return approved
