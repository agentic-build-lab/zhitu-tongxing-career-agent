from __future__ import annotations

from pathlib import Path
import argparse
import json
import sys

from candidate_platform_plugins import PlatformExecutionApprovalStore

from .boss_platform_access import BossPlatformAccessController
from .boss_safety_center import BossSafetyCenterService
from .candidate_automation_store import CandidateAutomationStore
from .config import app_data_directory
from .zhilian_auto_apply import (
    ZhilianApplyLedger,
    ZhilianAutoApplyConfig,
    ZhilianControlStore,
)
from .zhilian_auto_apply_cli import _arm_zhilian, _control_blockers, _disarm_zhilian


DEFAULT_CONFIG_PATH = Path("config/zhilian_auto_apply.json")
PARALLEL_ARM_CONFIRMATION = "I_AUTHORIZE_BOSS_AND_ZHILIAN_AUTOMATION"


def _print(payload: object) -> None:
    rendered = json.dumps(payload, ensure_ascii=False, indent=2)
    encoding = getattr(sys.stdout, "encoding", None) or "utf-8"
    try:
        rendered.encode(encoding)
    except (LookupError, UnicodeEncodeError):
        rendered = json.dumps(payload, ensure_ascii=True, indent=2)
    print(rendered)


def _paths() -> tuple[
    CandidateAutomationStore,
    BossPlatformAccessController,
    ZhilianControlStore,
    PlatformExecutionApprovalStore,
    ZhilianApplyLedger,
]:
    root = app_data_directory()
    boss_store = CandidateAutomationStore(root / "candidate_automation.sqlite3")
    zhilian_database = root / "zhilian_auto_apply.sqlite3"
    return (
        boss_store,
        BossPlatformAccessController(boss_store),
        ZhilianControlStore(zhilian_database),
        PlatformExecutionApprovalStore(
            root / "zhilian_execution_approvals.sqlite3"
        ),
        ZhilianApplyLedger(zhilian_database),
    )


def _boss_snapshot(
    store: CandidateAutomationStore,
    access_controller: BossPlatformAccessController,
) -> dict[str, object]:
    settings = store.load_settings()
    runtime = store.runtime_status()
    approval_store = PlatformExecutionApprovalStore(
        access_controller.access_store.database_path
    )
    external_write = approval_store.external_write_status()
    campaigns = approval_store.list_automation_campaigns(include_inactive=False)
    access = access_controller.access_store.snapshot(recent_limit=5)
    boss_campaign = next(
        (
            item
            for item in campaigns
            if item.get("pluginName") == "boss_jobs_candidate"
            and (
                int(item.get("maxApplications", 0)) > 0
                or int(item.get("maxHrMessages", 0)) > 0
            )
        ),
        None,
    )
    effective = bool(
        settings.get("masterExternalAutomationEnabled") is True
        and settings.get("bossActiveBrowserAutomationEnabled") is True
        and settings.get("executionEnabled") is True
        and settings.get("executionMode") == "full_automatic"
        and runtime.get("enabled") is True
        and runtime.get("paused") is not True
        and external_write.get("globalExternalWritesEnabled") is True
        and dict(access.get("safety", {})).get("networkAllowed") is True
        and boss_campaign is not None
    )
    return {
        "armed": effective,
        "masterSwitchConfigured": (
            settings.get("masterExternalAutomationEnabled") is True
        ),
        "runtime": runtime,
        "platformScopes": settings.get("automationPlatformScopes", []),
        "actionScopes": settings.get("automationActionScopes", []),
        "externalWriteInterlock": external_write,
        "activeCampaigns": campaigns,
        "safety": access.get("safety", {}),
        "networkLease": access.get("lease", {}),
        "legacySharedZhilianScope": (
            "zhilian_candidate"
            in list(settings.get("automationPlatformScopes", []))
        ),
    }


def _arm_boss(
    store: CandidateAutomationStore,
    access_controller: BossPlatformAccessController,
    *,
    note: str,
) -> dict[str, object]:
    before = _boss_snapshot(store, access_controller)
    if before["armed"] is True:
        return {"alreadyArmed": True, "status": before}

    if dict(before.get("networkLease", {})).get("active") is True:
        raise ValueError(
            "BOSS currently has an active platform operation. Wait for that "
            "single operation to finish before changing its controller."
        )
    if (
        before["masterSwitchConfigured"] is True
        and str(dict(before.get("runtime", {})).get("ownerId", ""))
    ):
        raise ValueError(
            "BOSS has a running orchestrator but its authorization is incomplete. "
            "Use one-click stop and let that process exit before starting again."
        )

    service = BossSafetyCenterService(store, access_controller)
    service.set_master_automation_enabled(
        False,
        actor="user",
        source="parallel_job_automation_cli",
        note="Normalize the stopped BOSS controller before one-click start.",
    )
    store.set_runtime_state(enabled=False, paused=True)
    settings = store.load_settings()
    settings.update(
        {
            "automationPlatformScopes": ["boss_jobs_candidate"],
            "automationActionScopes": ["application", "hr_message"],
            "zhilianActiveBrowserAutomationEnabled": False,
        }
    )
    store.save_settings(settings)
    try:
        workspace = service.set_master_automation_enabled(
            True,
            owner_confirmed=False,
            actor="user",
            source="parallel_job_automation_cli",
            note=note,
        )
    except Exception:
        service.set_master_automation_enabled(
            False,
            actor="system",
            source="parallel_job_automation_cli",
            note="BOSS one-click arm failed and was closed safely.",
        )
        store.set_runtime_state(enabled=False, paused=True)
        raise
    after = _boss_snapshot(store, access_controller)
    if after["armed"] is not True:
        service.set_master_automation_enabled(
            False,
            actor="system",
            source="parallel_job_automation_cli",
            note="BOSS post-arm consistency check failed.",
        )
        store.set_runtime_state(enabled=False, paused=True)
        raise ValueError("BOSS failed its post-arm consistency check.")
    return {"alreadyArmed": False, "workspace": workspace, "status": after}


def _disarm_boss(
    store: CandidateAutomationStore,
    access_controller: BossPlatformAccessController,
) -> dict[str, object]:
    service = BossSafetyCenterService(store, access_controller)
    workspace = service.set_master_automation_enabled(
        False,
        actor="user",
        source="parallel_job_automation_cli",
        note="Account owner requested one-click graceful stop.",
    )
    runtime = store.set_runtime_state(enabled=False, paused=True)
    return {"workspace": workspace, "runtime": runtime}


def _combined_status(
    store: CandidateAutomationStore,
    access_controller: BossPlatformAccessController,
    control_store: ZhilianControlStore,
    zhilian_approvals: PlatformExecutionApprovalStore,
    ledger: ZhilianApplyLedger,
    *,
    expected_zhilian_config_hash: str = "",
) -> dict[str, object]:
    boss = _boss_snapshot(store, access_controller)
    zhilian_blockers = _control_blockers(
        control_store,
        zhilian_approvals,
        ledger,
        expected_config_hash=expected_zhilian_config_hash,
    )
    zhilian_control = control_store.status()
    zhilian_armed = bool(
        zhilian_control.get("armed") is True and not zhilian_blockers
    )
    return {
        "status": (
            "both_armed"
            if boss["armed"] is True and zhilian_armed
            else "partially_armed"
            if boss["armed"] is True or zhilian_control.get("armed") is True
            else "stopped"
        ),
        "parallelSupported": True,
        "crossPlatformParallelism": "boss_and_zhilian",
        "withinPlatformExecution": "serial_single_sender",
        "boss": boss,
        "zhilian": {
            "armed": zhilian_armed,
            "control": zhilian_control,
            "externalWriteInterlock": (
                zhilian_approvals.external_write_status()
            ),
            "blockers": zhilian_blockers,
            "unknownOutcomes": ledger.unresolved_unknowns(),
        },
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="One controller for parallel BOSS and Zhilian job automation."
    )
    commands = parser.add_subparsers(dest="command", required=True)
    status = commands.add_parser("status")
    status.add_argument("--config", type=Path, default=DEFAULT_CONFIG_PATH)
    arm = commands.add_parser("arm")
    arm.add_argument("--config", type=Path, default=DEFAULT_CONFIG_PATH)
    arm.add_argument("--confirm", required=True)
    commands.add_parser("disarm")
    return parser


def main() -> int:
    args = build_parser().parse_args()
    (
        boss_store,
        access_controller,
        control_store,
        zhilian_approvals,
        ledger,
    ) = _paths()

    if args.command == "disarm":
        zhilian = _disarm_zhilian(
            control_store,
            zhilian_approvals,
            actor="user",
            note="Account owner requested one-click graceful stop.",
        )
        boss = _disarm_boss(boss_store, access_controller)
        _print(
            {
                "status": "graceful_stop_requested",
                "boss": boss,
                "zhilian": zhilian,
                "processesKilled": False,
                "networkAccessPerformed": False,
                "externalWritePerformed": False,
            }
        )
        return 0

    config = ZhilianAutoApplyConfig.from_json(args.config.resolve(strict=True))
    if args.command == "status":
        _print(
            _combined_status(
                boss_store,
                access_controller,
                control_store,
                zhilian_approvals,
                ledger,
                expected_zhilian_config_hash=(
                    config.fingerprint()
                    if control_store.status().get("armed") is True
                    else ""
                ),
            )
        )
        return 0

    if args.confirm.strip() != PARALLEL_ARM_CONFIRMATION:
        _print(
            {
                "status": "blocked",
                "reasonCode": "explicit_confirmation_required",
                "reason": f"Required confirmation: {PARALLEL_ARM_CONFIRMATION}",
                "networkAccessPerformed": False,
                "externalWritePerformed": False,
            }
        )
        return 2
    if ledger.unresolved_unknowns():
        _print(
            {
                "status": "blocked",
                "reasonCode": "unresolved_zhilian_unknown_outcome",
                "reason": "A Zhilian application outcome still needs manual reconciliation.",
                "networkAccessPerformed": False,
                "externalWritePerformed": False,
            }
        )
        return 3

    boss_was_armed = _boss_snapshot(boss_store, access_controller)["armed"] is True
    boss_armed_by_command = False
    try:
        boss = _arm_boss(
            boss_store,
            access_controller,
            note=(
                "Account owner used the one-click BOSS + Zhilian start control. "
                "BOSS retains its configured application/message scope."
            ),
        )
        boss_armed_by_command = boss.get("alreadyArmed") is not True
        zhilian = _arm_zhilian(
            control_store,
            zhilian_approvals,
            ledger,
            config,
            actor="user",
            note=(
                "Account owner used the one-click BOSS + Zhilian start control. "
                "Zhilian is authorized for applications only and never messages."
            ),
        )
    except Exception as exc:
        _disarm_zhilian(
            control_store,
            zhilian_approvals,
            actor="system",
            note="Parallel one-click arm failed and Zhilian was closed safely.",
        )
        if boss_armed_by_command:
            _disarm_boss(boss_store, access_controller)
        _print(
            {
                "status": "blocked",
                "reasonCode": "parallel_arm_failed",
                "reason": str(exc),
                "preexistingBossLeftRunning": boss_was_armed,
                "networkAccessPerformed": False,
                "externalWritePerformed": False,
            }
        )
        return 3

    status = _combined_status(
        boss_store,
        access_controller,
        control_store,
        zhilian_approvals,
        ledger,
        expected_zhilian_config_hash=config.fingerprint(),
    )
    if status["status"] != "both_armed":
        _disarm_zhilian(
            control_store,
            zhilian_approvals,
            actor="system",
            note="Parallel post-arm consistency check failed.",
        )
        if boss_armed_by_command:
            _disarm_boss(boss_store, access_controller)
        _print(
            {
                "status": "blocked",
                "reasonCode": "parallel_post_arm_consistency_failed",
                "details": status,
                "networkAccessPerformed": False,
                "externalWritePerformed": False,
            }
        )
        return 3
    _print(
        {
            **status,
            "bossArm": boss,
            "zhilianArm": zhilian,
            "networkAccessPerformed": False,
            "externalWritePerformed": False,
            "nextStep": "Start one independent process per platform.",
        }
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
