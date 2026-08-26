from __future__ import annotations

import json
from pathlib import Path
import time

from desktop_reply_agent.candidate_web_server import CandidateWebServer
from desktop_reply_agent.boss_platform_access import BossPlatformAccessController
from desktop_reply_agent.candidate_automation_store import CandidateAutomationStore
from desktop_reply_agent.career_store import CareerRepository
from desktop_reply_agent.config import app_data_directory


def _write_status(payload: dict[str, object]) -> None:
    path = app_data_directory() / "boss_owner_verification_recovery.json"
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    temporary.replace(path)


def _recover_repaired_heartbeat_failure(
    repository: CareerRepository,
) -> None:
    controller = BossPlatformAccessController(
        CandidateAutomationStore(
            repository.path.with_name("candidate_automation.sqlite3")
        )
    )
    snapshot = controller.access_store.snapshot()
    if snapshot["safety"]["reasonCode"] != "network_lease_heartbeat_lost":
        return
    recent = snapshot["recentAccesses"]
    if not (
        snapshot["lease"]["active"] is False
        and len(recent) >= 2
        and recent[0]["resultCategory"] == "network_lease_heartbeat_lost"
        and recent[0]["externalWriteIntent"] is False
        and recent[0]["externalWriteConfirmed"] is False
        and recent[1]["resultCategory"] == "security_verification"
        and recent[1]["externalWriteIntent"] is False
        and recent[1]["externalWriteConfirmed"] is False
    ):
        raise RuntimeError("owner heartbeat recovery audit did not pass")
    controller.access_store.require_manual_action(
        reason_code="security_verification",
        reason_detail=(
            "The preceding owner window was closed by a repaired local heartbeat "
            "contract; the earlier exact BOSS access requested security verification."
        ),
        evidence_summary=(
            f"recovered local heartbeat failure {recent[0]['accessId']}; "
            f"preserved security signal {recent[1]['accessId']}; no external writes"
        ),
    )


def main() -> int:
    workspace_root = Path(__file__).resolve().parents[1]
    static_root = workspace_root / "apps" / "desktop_reply_agent" / "web_frontend" / "dist"
    repository = CareerRepository()
    _recover_repaired_heartbeat_failure(repository)
    with CandidateWebServer(
        repository,
        static_root=static_root,
        port=0,
    ) as server:
        result = server.start_platform_login_session("boss_jobs")
        _write_status(result)
        if result.get("status") != "started":
            return 2
        while server._boss_owner_session_status().get("active") is True:
            time.sleep(0.25)
    _write_status(
        {
            "status": "closed",
            "platformId": "boss_jobs",
            "externalWritePerformed": False,
        }
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
