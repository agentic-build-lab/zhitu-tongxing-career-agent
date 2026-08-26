from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone
import json
from pathlib import Path

import pytest

from power_operations_incident_copilot import (
    AdmissionController,
    ApprovalStore,
    AuditChain,
    AuthorizationError,
    BackpressureError,
    ConflictError,
    DataBoundaryError,
    IncidentCopilot,
    IncidentState,
    KnowledgeBase,
    RiskLevel,
)


ROOT = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 8, 3, 10, 10, tzinfo=timezone.utc)


def load_scenario(case_id: str) -> dict:
    scenarios = json.loads((ROOT / "fixtures" / "scenarios.json").read_text(encoding="utf-8"))["scenarios"]
    return next(item for item in scenarios if item["case_id"] == case_id)


def new_copilot(*, available: bool = True, audit: AuditChain | None = None) -> IncidentCopilot:
    kb = KnowledgeBase.from_json(ROOT / "fixtures" / "knowledge_base.json")
    kb.available = available
    return IncidentCopilot(kb, audit=audit)


def test_deduplicates_and_orders_events_with_citations() -> None:
    scenario = load_scenario("duplicate_and_out_of_order_high_risk")
    result = new_copilot().analyze(scenario["events"], authorized_sites={"synthetic-site-a"}, now=NOW)
    assert result.unique_event_count == 2
    assert result.duplicate_event_count == 1
    assert result.risk_level is RiskLevel.HIGH
    assert result.state is IncidentState.HUMAN_REVIEW_REQUIRED
    assert result.citations
    assert result.control_write_allowed is False


def test_same_event_id_with_changed_content_fails_closed() -> None:
    event = load_scenario("critical_protection_event")["events"][0]
    changed = dict(event, severity="warning")
    with pytest.raises(ConflictError, match="reused"):
        new_copilot().analyze([event, changed], authorized_sites={"synthetic-site-b"}, now=NOW)


def test_stale_telemetry_fails_closed_without_citations() -> None:
    scenario = load_scenario("stale_telemetry_fails_closed")
    result = new_copilot().analyze(
        scenario["events"],
        authorized_sites={"synthetic-site-d"},
        now=datetime(2026, 8, 3, 10, 30, tzinfo=timezone.utc),
    )
    assert result.state is IncidentState.FAILED_CLOSED
    assert result.fail_closed_reason == "telemetry_stale"
    assert result.control_write_allowed is False
    assert result.approval_required is True


def test_future_telemetry_fails_closed() -> None:
    event = load_scenario("critical_protection_event")["events"][0]
    future_event = dict(event, observed_at="2026-08-03T10:20:00Z")
    result = new_copilot().analyze([future_event], authorized_sites={"synthetic-site-b"}, now=NOW)
    assert result.state is IncidentState.FAILED_CLOSED
    assert result.fail_closed_reason == "telemetry_from_future"
    assert result.control_write_allowed is False


def test_non_fixture_event_source_is_rejected() -> None:
    event = load_scenario("critical_protection_event")["events"][0]
    external_event = dict(event, source="live_scada")
    with pytest.raises(DataBoundaryError, match="outside"):
        new_copilot().analyze([external_event], authorized_sites={"synthetic-site-b"}, now=NOW)


def test_missing_knowledge_fails_closed() -> None:
    scenario = load_scenario("critical_protection_event")
    result = new_copilot(available=False).analyze(
        scenario["events"], authorized_sites={"synthetic-site-b"}, now=NOW
    )
    assert result.state is IncidentState.FAILED_CLOSED
    assert result.fail_closed_reason == "knowledge_unavailable_or_no_match"


def test_site_acl_denies_cross_site_access() -> None:
    scenario = load_scenario("critical_protection_event")
    with pytest.raises(AuthorizationError):
        new_copilot().analyze(scenario["events"], authorized_sites={"synthetic-site-a"}, now=NOW)


def test_mixed_assets_are_rejected() -> None:
    event = load_scenario("critical_protection_event")["events"][0]
    other = dict(event, event_id="evt-other", asset_id="feeder-08")
    with pytest.raises(ConflictError, match="one site and one asset"):
        new_copilot().analyze([event, other], authorized_sites={"synthetic-site-b"}, now=NOW)


def test_high_risk_approval_is_bound_to_exact_recommendation_and_knowledge() -> None:
    scenario = load_scenario("critical_protection_event")
    audit = AuditChain()
    result = new_copilot(audit=audit).analyze(
        scenario["events"], authorized_sites={"synthetic-site-b"}, now=NOW
    )
    approvals = ApprovalStore({"operator-01"}, audit=audit)
    approvals.request(result, requested_by="analyst-01")
    with pytest.raises(ConflictError, match="recommendation changed"):
        approvals.approve(
            result.incident_id,
            recommendation_fingerprint="stale-fingerprint",
            knowledge_fingerprint=result.knowledge_fingerprint,
            approved_by="operator-01",
        )
    approved = approvals.approve(
        result.incident_id,
        recommendation_fingerprint=result.recommendation_fingerprint,
        knowledge_fingerprint=result.knowledge_fingerprint,
        approved_by="operator-01",
    )
    assert approved.status == "advisory_approved"
    assert approved.scope == "advisory_handoff_only"
    assert audit.verify()


def test_unlisted_approver_is_denied() -> None:
    scenario = load_scenario("critical_protection_event")
    result = new_copilot().analyze(scenario["events"], authorized_sites={"synthetic-site-b"}, now=NOW)
    approvals = ApprovalStore({"operator-01"})
    approvals.request(result, requested_by="analyst-01")
    with pytest.raises(AuthorizationError):
        approvals.approve(
            result.incident_id,
            recommendation_fingerprint=result.recommendation_fingerprint,
            knowledge_fingerprint=result.knowledge_fingerprint,
            approved_by="outsider",
        )


def test_admission_controller_rejects_when_saturated_and_recovers() -> None:
    controller = AdmissionController(max_in_flight=1)
    with controller.acquire():
        with pytest.raises(BackpressureError):
            controller.acquire()
    with controller.acquire():
        pass


def test_audit_chain_replay_and_tamper_detection() -> None:
    audit = AuditChain()
    audit.append("one", {"value": 1})
    audit.append("two", {"value": 2})
    assert len(audit.replay()) == 2
    audit._entries[0] = replace(audit._entries[0], payload={"value": 999})
    assert audit.verify() is False
    with pytest.raises(ValueError, match="integrity"):
        audit.replay()
