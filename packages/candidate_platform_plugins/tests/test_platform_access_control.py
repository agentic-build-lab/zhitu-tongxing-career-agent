from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sqlite3

import pytest

from candidate_platform_plugins import (
    BOSS_OWNER_VERIFIED_CONFIRMATION,
    BOSS_REOPEN_CONFIRMATION,
    ORPHANED_READ_ACCESS_RECOVERY_CONFIRMATION,
    PlatformAccessBlocked,
    PlatformAccessControlStore,
    PlatformNetworkLeaseBusy,
    read_boss_automation_policy,
)


def _ready_store(path: Path) -> PlatformAccessControlStore:
    store = PlatformAccessControlStore(path)
    store.mark_owner_verified(
        confirmation=BOSS_OWNER_VERIFIED_CONFIRMATION,
        note="owner checked the official client",
    )
    store.reopen_after_owner_verification(
        confirmation=BOSS_REOPEN_CONFIRMATION,
        note="separate system reopen",
    )
    return store


def test_new_store_is_fail_closed_and_two_explicit_steps_are_required(
    tmp_path: Path,
) -> None:
    store = PlatformAccessControlStore(tmp_path / "approvals.sqlite3")

    assert store.safety_status()["state"] == "manual_action_required"
    with pytest.raises(PlatformAccessBlocked, match="不会自动重新开放"):
        store.reserve_access(
            entry_point="test",
            operation_kind="job_discovery",
            owner_id="process-a",
        )

    verified = store.mark_owner_verified(
        confirmation=BOSS_OWNER_VERIFIED_CONFIRMATION,
        note="checked only in official client",
    )
    assert verified["state"] == "owner_verified"
    assert verified["networkAllowed"] is False
    with pytest.raises(PlatformAccessBlocked):
        store.reserve_access(
            entry_point="test",
            operation_kind="job_discovery",
            owner_id="process-a",
        )

    ready = store.reopen_after_owner_verification(
        confirmation=BOSS_REOPEN_CONFIRMATION,
        note="system gate reopened separately",
    )
    assert ready["state"] == "ready"
    assert ready["networkAllowed"] is True


def test_manual_action_timer_never_changes_persistent_state(tmp_path: Path) -> None:
    path = tmp_path / "approvals.sqlite3"
    store = PlatformAccessControlStore(path)
    store.enter_cooldown(
        reason_code="network_failure",
        reason_detail="temporary failure",
        cooldown_seconds=30,
    )
    with sqlite3.connect(path) as connection:
        connection.execute(
            """
            UPDATE platform_safety_states
            SET cooldown_until = '2000-01-01T00:00:00+00:00'
            WHERE platform_id = 'boss_jobs'
            """
        )

    restarted = PlatformAccessControlStore(path)
    assert restarted.safety_status()["state"] == "cooldown"
    with pytest.raises(PlatformAccessBlocked):
        restarted.reserve_access(
            entry_point="after-restart",
            operation_kind="inbox",
            owner_id="process-b",
        )


@pytest.mark.parametrize(
    "reason_code",
    [
        "captcha",
        "security_verification",
        "user_observed_reload_loop",
        "existing_unknown_outcome_requires_reconciliation",
    ],
)
def test_security_hold_allows_only_nonwriting_owner_verification_window(
    tmp_path: Path,
    reason_code: str,
) -> None:
    store = _ready_store(tmp_path / "approvals.sqlite3")
    store.require_manual_action(
        reason_code=reason_code,
        reason_detail="official platform requested owner verification",
    )

    grant = store.reserve_access(
        entry_point="candidate_web:owner_login_window",
        operation_kind="owner_verification_window",
        owner_id="candidate-web",
        external_write_intent=False,
        allow_owner_verification_recovery=True,
    )
    store.mark_started(grant)
    assert store.heartbeat(grant, lease_seconds=30) is True
    completed = store.finish_access(
        grant,
        status="completed",
        result_category="owner_window_closed",
    )

    assert completed["externalWriteConfirmed"] is False
    assert store.safety_status()["state"] == "manual_action_required"


@pytest.mark.parametrize(
    ("entry_point", "operation_kind", "external_write_intent"),
    [
        ("candidate_automation:job_discovery", "job_discovery", False),
        ("candidate_web:owner_login_window", "application", False),
        ("candidate_web:owner_login_window", "owner_verification_window", True),
    ],
)
def test_security_hold_owner_recovery_exception_is_not_broadened(
    tmp_path: Path,
    entry_point: str,
    operation_kind: str,
    external_write_intent: bool,
) -> None:
    store = _ready_store(tmp_path / "approvals.sqlite3")
    store.require_manual_action(
        reason_code="security_verification",
        reason_detail="official platform requested owner verification",
    )

    with pytest.raises(PlatformAccessBlocked) as blocked:
        store.reserve_access(
            entry_point=entry_point,
            operation_kind=operation_kind,
            owner_id="test-owner",
            external_write_intent=external_write_intent,
            allow_owner_verification_recovery=True,
        )
    assert blocked.value.reason_code == "safety_state_blocked"


def test_owner_can_reconcile_one_unknown_external_write_without_new_access(
    tmp_path: Path,
) -> None:
    store = _ready_store(tmp_path / "approvals.sqlite3")
    grant = store.reserve_access(
        entry_point="candidate_application_executor:hr_message",
        operation_kind="hr_message",
        owner_id="executor",
        request_fingerprint="bound-message-fingerprint",
        external_write_intent=True,
    )
    store.mark_started(grant)
    unknown = store.finish_access(
        grant,
        status="unknown_outcome",
        result_category="external_write_not_platform_confirmed",
        result_detail="visible confirmation was absent",
    )
    assert unknown["externalWriteConfirmed"] is False

    reconciled = store.reconcile_unknown_external_write(
        grant.access_id,
        platform_confirmation_ref="owner_visible_chat:2026-08-09",
        result_detail="Account owner confirmed the exact outgoing message in BOSS",
        evidence_summary="manual read-only reconciliation",
    )

    assert reconciled["status"] == "completed"
    assert reconciled["resultCategory"] == "user_reconciled_platform_confirmed"
    assert reconciled["externalWriteConfirmed"] is True
    assert reconciled["platformConfirmationRef"] == "owner_visible_chat:2026-08-09"
    assert "originalCategory=external_write_not_platform_confirmed" in reconciled[
        "evidenceSummary"
    ]
    assert (
        store.reconcile_unknown_external_write(
            grant.access_id,
            platform_confirmation_ref="owner_visible_chat:2026-08-09",
            result_detail="same confirmation",
        )["status"]
        == "completed"
    )


def test_reconciled_named_unknown_write_converges_only_its_stale_breaker(
    tmp_path: Path,
) -> None:
    store = _ready_store(tmp_path / "approvals.sqlite3")
    grant = store.reserve_access(
        entry_point="candidate_application_executor:hr_message",
        operation_kind="hr_message",
        owner_id="executor",
        request_fingerprint="named-unknown-message",
        external_write_intent=True,
    )
    store.mark_started(grant)
    store.finish_access(
        grant,
        status="unknown_outcome",
        result_category="external_write_not_platform_confirmed",
        result_detail="visible confirmation was absent",
    )
    store.require_manual_action(
        reason_code="existing_unknown_outcome_requires_reconciliation",
        reason_detail=f"Review the bound message [access={grant.access_id}]",
        evidence_summary=f"review only; access={grant.access_id}",
    )

    store.reconcile_unknown_external_write(
        grant.access_id,
        platform_confirmation_ref="owner_visible_chat:confirmed",
        result_detail="owner confirmed the exact outgoing message",
    )

    safety = store.safety_status()
    assert safety["state"] == "ready"
    assert safety["reasonCode"] == "unknown_external_write_reconciled"
    assert safety["networkAllowed"] is True


def test_stale_breaker_stays_closed_and_projects_other_unknown_writes(
    tmp_path: Path,
) -> None:
    store = _ready_store(tmp_path / "approvals.sqlite3")
    grant = store.reserve_access(
        entry_point="candidate_application_executor:hr_message",
        operation_kind="hr_message",
        owner_id="executor",
        request_fingerprint="named-unknown-message-with-other-blocker",
        external_write_intent=True,
    )
    store.mark_started(grant)
    store.finish_access(
        grant,
        status="unknown_outcome",
        result_category="external_write_not_platform_confirmed",
        result_detail="visible confirmation was absent",
    )
    store.require_manual_action(
        reason_code="existing_unknown_outcome_requires_reconciliation",
        reason_detail=f"Review the bound message [access={grant.access_id}]",
        evidence_summary=f"review only; access={grant.access_id}",
    )
    with sqlite3.connect(store.database_path) as connection:
        connection.execute(
            """
            INSERT INTO platform_access_ledger(
                access_id, platform_id, entry_point, operation_kind, status,
                result_category, result_detail, external_write_intent,
                external_write_confirmed, requested_at, created_at, updated_at
            ) VALUES (
                'other-unknown-application', 'boss_jobs',
                'candidate_application_executor:application', 'application',
                'unknown_outcome', 'external_write_not_platform_confirmed',
                'application confirmation was absent', 1, 0,
                '2026-08-09T00:00:00+00:00',
                '2026-08-09T00:00:00+00:00',
                '2026-08-09T00:00:00+00:00'
            )
            """
        )

    store.reconcile_unknown_external_write(
        grant.access_id,
        platform_confirmation_ref="owner_visible_chat:confirmed",
        result_detail="owner confirmed the exact outgoing message",
    )
    projection = store.converge_reconciled_unknown_write_safety()

    assert projection["converged"] is False
    assert projection["safety"]["state"] == "manual_action_required"
    assert projection["blockingUnknownExternalWrites"] == [
        {
            "accessId": "other-unknown-application",
            "entryPoint": "candidate_application_executor:application",
            "operationKind": "application",
            "status": "unknown_outcome",
            "resultCategory": "external_write_not_platform_confirmed",
            "resultDetail": "application confirmation was absent",
            "requestedAt": "2026-08-09T00:00:00+00:00",
        }
    ]


def test_reconciliation_does_not_clear_an_unrelated_manual_breaker(
    tmp_path: Path,
) -> None:
    store = _ready_store(tmp_path / "approvals.sqlite3")
    grant = store.reserve_access(
        entry_point="candidate_application_executor:hr_message",
        operation_kind="hr_message",
        owner_id="executor",
        request_fingerprint="unrelated-security-breaker",
        external_write_intent=True,
    )
    store.mark_started(grant)
    store.finish_access(
        grant,
        status="unknown_outcome",
        result_category="external_write_not_platform_confirmed",
        result_detail="visible confirmation was absent",
    )
    store.require_manual_action(
        reason_code="security_verification",
        reason_detail="official platform verification is required",
        evidence_summary=f"access={grant.access_id}",
    )

    store.reconcile_unknown_external_write(
        grant.access_id,
        platform_confirmation_ref="owner_visible_chat:confirmed",
        result_detail="owner confirmed the exact outgoing message",
    )

    safety = store.safety_status()
    assert safety["state"] == "manual_action_required"
    assert safety["reasonCode"] == "security_verification"

def test_two_store_instances_cannot_hold_parallel_platform_network_leases(
    tmp_path: Path,
) -> None:
    path = tmp_path / "approvals.sqlite3"
    first = _ready_store(path)
    second = PlatformAccessControlStore(path)

    def reserve(store: PlatformAccessControlStore, owner: str):
        return store.reserve_access(
            entry_point=owner,
            operation_kind="read",
            owner_id=owner,
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [
            pool.submit(reserve, first, "service-a"),
            pool.submit(reserve, second, "service-b"),
        ]
    grants = []
    failures = []
    for future in futures:
        try:
            grants.append(future.result())
        except PlatformNetworkLeaseBusy as exc:
            failures.append(exc)

    assert len(grants) == 1
    assert len(failures) == 1
    first.finish_access(
        grants[0],
        status="completed",
        result_category="read_completed",
    )


def test_expired_external_write_lease_becomes_unknown_and_cannot_retry(
    tmp_path: Path,
) -> None:
    path = tmp_path / "approvals.sqlite3"
    store = _ready_store(path)
    grant = store.reserve_access(
        entry_point="executor",
        operation_kind="application",
        owner_id="executor-a",
        request_fingerprint="a" * 64,
        external_write_intent=True,
        lease_seconds=30,
    )
    store.mark_started(grant)
    with sqlite3.connect(path) as connection:
        connection.execute(
            """
            UPDATE platform_network_leases
            SET expires_at = '2000-01-01T00:00:00+00:00'
            WHERE platform_id = 'boss_jobs'
            """
        )

    restarted = PlatformAccessControlStore(path)
    assert restarted.get_access(grant.access_id)["status"] == "unknown_outcome"
    with pytest.raises(PlatformAccessBlocked, match="禁止自动重试"):
        restarted.reserve_access(
            entry_point="executor-restart",
            operation_kind="application",
            owner_id="executor-b",
            request_fingerprint="a" * 64,
            external_write_intent=True,
        )


def test_heartbeat_cannot_revive_expired_read_lease(tmp_path: Path) -> None:
    path = tmp_path / "approvals.sqlite3"
    store = _ready_store(path)
    grant = store.reserve_access(
        entry_point="candidate_web:owner_login_window",
        operation_kind="owner_verification_window",
        owner_id="candidate-web",
        lease_seconds=30,
    )
    store.mark_started(grant)
    with sqlite3.connect(path) as connection:
        connection.execute(
            """
            UPDATE platform_network_leases
            SET expires_at = '2000-01-01T00:00:00+00:00'
            WHERE platform_id = 'boss_jobs'
            """
        )

    assert store.heartbeat(grant, lease_seconds=30) is False
    assert store.get_access(grant.access_id)["status"] == "failed"
    assert store.get_access(grant.access_id)["resultCategory"] == (
        "expired_network_lease"
    )
    assert store.snapshot()["lease"]["active"] is False


def test_operator_can_recover_only_the_exact_orphaned_read_access(
    tmp_path: Path,
) -> None:
    store = _ready_store(tmp_path / "approvals.sqlite3")
    grant = store.reserve_access(
        entry_point="candidate_automation:exact_job_verification",
        operation_kind="exact_job_verification",
        owner_id="dead-process",
    )
    store.mark_started(grant)

    recovered = store.recover_confirmed_orphaned_read_access(
        grant.access_id,
        confirmation=ORPHANED_READ_ACCESS_RECOVERY_CONFIRMATION,
        note="audited Windows process list; exact controller process is absent",
    )

    assert recovered["status"] == "failed"
    assert recovered["resultCategory"] == (
        "operator_confirmed_orphaned_read_process"
    )
    assert store.snapshot()["lease"]["active"] is False


def test_orphan_recovery_never_terminalizes_an_external_write(
    tmp_path: Path,
) -> None:
    store = _ready_store(tmp_path / "approvals.sqlite3")
    grant = store.reserve_access(
        entry_point="candidate_application_executor:application",
        operation_kind="application",
        owner_id="unknown-process",
        request_fingerprint="b" * 64,
        external_write_intent=True,
    )
    store.mark_started(grant)

    with pytest.raises(ValueError, match="external-write"):
        store.recover_confirmed_orphaned_read_access(
            grant.access_id,
            confirmation=ORPHANED_READ_ACCESS_RECOVERY_CONFIRMATION,
            note="must remain unknown instead of being recovered as a read",
        )

    assert store.get_access(grant.access_id)["status"] == "started"
    assert store.snapshot()["lease"]["active"] is True


def _automation_policy_database(
    path: Path,
    *,
    active: bool,
    paused: bool,
    gate_status: str = "healthy",
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(path) as connection:
        connection.executescript(
            """
            CREATE TABLE candidate_automation_runtime(
                runtime_id TEXT PRIMARY KEY, enabled INTEGER, paused INTEGER
            );
            CREATE TABLE candidate_automation_settings(
                settings_id TEXT PRIMARY KEY, settings_json TEXT
            );
            CREATE TABLE candidate_automation_subsystems(
                subsystem_name TEXT PRIMARY KEY, status TEXT, last_error TEXT
            );
            """
        )
        connection.execute(
            "INSERT INTO candidate_automation_runtime VALUES "
            "('candidate_automation', 1, ?)",
            (int(paused),),
        )
        connection.execute(
            "INSERT INTO candidate_automation_settings VALUES "
            "('candidate_automation', ?)",
            (
                '{"bossActiveBrowserAutomationEnabled": true}'
                if active
                else '{"bossActiveBrowserAutomationEnabled": false}',
            ),
        )
        connection.execute(
            "INSERT INTO candidate_automation_subsystems VALUES "
            "('boss_platform_active_browser', ?, 'risk evidence')",
            (gate_status,),
        )


@pytest.mark.parametrize(
    ("active", "paused", "gate_status", "reason_code"),
    [
        (False, False, "healthy", "active_browser_disabled"),
        (True, True, "healthy", "runtime_paused"),
        (True, False, "manual_action_required", "legacy_hard_breaker_open"),
    ],
)
def test_read_only_automation_policy_fails_closed_for_each_independent_gate(
    tmp_path: Path,
    active: bool,
    paused: bool,
    gate_status: str,
    reason_code: str,
) -> None:
    path = tmp_path / "candidate_automation.sqlite3"
    _automation_policy_database(
        path,
        active=active,
        paused=paused,
        gate_status=gate_status,
    )

    policy = read_boss_automation_policy(path)

    assert policy["allowed"] is False
    assert policy["reasonCode"] == reason_code


def test_read_only_automation_policy_allows_only_when_all_gates_are_open(
    tmp_path: Path,
) -> None:
    path = tmp_path / "candidate_automation.sqlite3"
    _automation_policy_database(
        path,
        active=True,
        paused=False,
        gate_status="healthy",
    )

    assert read_boss_automation_policy(path)["allowed"] is True
