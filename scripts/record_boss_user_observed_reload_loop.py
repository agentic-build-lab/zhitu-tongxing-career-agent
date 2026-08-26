from __future__ import annotations

import json

from desktop_reply_agent.boss_platform_access import BossPlatformAccessController
from desktop_reply_agent.candidate_automation_store import CandidateAutomationStore
from desktop_reply_agent.career_store import CareerRepository


def main() -> int:
    repository = CareerRepository()
    store = CandidateAutomationStore(
        repository.path.with_name("candidate_automation.sqlite3")
    )
    controller = BossPlatformAccessController(store)
    snapshot = controller.access_store.snapshot()
    if snapshot["lease"]["active"] is True:
        raise RuntimeError("cannot record reload-loop hold while a lease is active")
    recent = snapshot["recentAccesses"][0]
    if (
        recent["externalWriteIntent"] is not False
        or recent["externalWriteConfirmed"] is not False
    ):
        raise RuntimeError("reload-loop hold requires a no-write access record")
    store.set_runtime_state(paused=True)
    detail = (
        "账号所有者观察到项目专用 BOSS 页面频繁刷新；系统已停止并禁止自动重试。"
    )
    safety = controller.access_store.require_manual_action(
        reason_code="user_observed_reload_loop",
        reason_detail=detail,
        evidence_summary=(
            f"user report bound to access={recent['accessId']}; "
            "no external-write intent or confirmation; no active lease"
        ),
    )
    for subsystem in ("boss_platform_active_browser", "boss_job_discovery"):
        store.record_subsystem_failure(
            subsystem,
            detail,
            manual_action_required=True,
        )
    print(
        json.dumps(
            {
                "runtimePaused": store.runtime_status()["paused"],
                "safety": safety,
                "leaseActive": controller.access_store.snapshot()["lease"]["active"],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
