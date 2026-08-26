from __future__ import annotations

from pathlib import Path
from threading import Event

from candidate_platform_plugins import (
    BOSS_OWNER_VERIFIED_CONFIRMATION,
    BOSS_REOPEN_CONFIRMATION,
)

from desktop_reply_agent.boss_safety_center import BossSafetyCenterService
from desktop_reply_agent.candidate_web_server import CandidateWebServer
from desktop_reply_agent.career_store import CareerRepository


def _unavailable_process_inspection() -> dict[str, object]:
    return {
        "inspectionAvailable": False,
        # These legacy fallback values must never become authoritative absence.
        "count": 0,
        "present": False,
        "inspectionReason": "process_inspector_unavailable",
    }


def test_unavailable_process_inspection_projects_unknown_not_absent() -> None:
    status = BossSafetyCenterService._dedicated_browser_observability(
        _unavailable_process_inspection(),
        {"inspectionAvailable": True, "active": False},
        {"active": False},
        [],
    )

    assert status["inspectionAvailable"] is False
    assert status["count"] is None
    assert status["present"] is None
    assert status["status"] == "inspection_unavailable"
    assert status["evidenceLevel"] == "unknown"


def test_owner_window_lease_outweighs_unavailable_process_inspection() -> None:
    active_access = {
        "entryPoint": "candidate_web:owner_login_window",
        "operationKind": "owner_verification_window",
        "status": "started",
    }
    status = BossSafetyCenterService._dedicated_browser_observability(
        _unavailable_process_inspection(),
        {"inspectionAvailable": True, "active": False},
        {
            "active": True,
            "entryPoint": active_access["entryPoint"],
            "operationKind": active_access["operationKind"],
        },
        [active_access],
    )

    assert status["count"] is None
    assert status["present"] is None
    assert status["status"] == "owner_window_lease_active"
    assert status["evidenceLevel"] == "persistent_lease"
    assert status["ownerWindowLeaseActive"] is True
    assert status["ownerWindowLedgerActive"] is True


def test_server_owner_session_is_projected_without_opening_a_real_browser(
    tmp_path: Path,
) -> None:
    started = Event()
    release = Event()

    class _BlockingBrowserRuntime:
        def run_login_session(
            self,
            adapter_id: str,
            url: str,
            *,
            stop_event: Event | None = None,
        ) -> None:
            assert adapter_id == "boss_jobs"
            assert url == "https://www.zhipin.com/"
            started.set()
            while not release.wait(timeout=0.01):
                if stop_event is not None and stop_event.is_set():
                    return

    repository = CareerRepository(tmp_path / "career.sqlite3")
    static_root = tmp_path / "dist"
    static_root.mkdir()
    (static_root / "index.html").write_text("<main />", encoding="utf-8")

    try:
        with CandidateWebServer(
            repository,
            static_root=static_root,
            port=0,
            browser_runtime=_BlockingBrowserRuntime(),
        ) as server:
            server.boss_access.mark_owner_verified(
                confirmation=BOSS_OWNER_VERIFIED_CONFIRMATION,
                note="observability test owner verification",
            )
            server.boss_access.reopen_system_gate(
                confirmation=BOSS_REOPEN_CONFIRMATION,
                note="observability test system reopen",
            )
            server.boss_safety_center._dedicated_browser_processes = (
                _unavailable_process_inspection
            )

            result = server.start_platform_login_session("boss_jobs")
            assert result["status"] == "started"
            assert started.wait(timeout=2)

            process = server.boss_safety_center.workspace()[
                "dedicatedBrowserProcess"
            ]
            assert process["count"] is None
            assert process["present"] is None
            assert process["status"] == "owner_session_active"
            assert process["evidenceLevel"] == "server_runtime"
            assert process["ownerSessionInspectionAvailable"] is True
            assert process["ownerSessionActive"] is True
            assert process["ownerWindowLeaseActive"] is True
            assert process["ownerWindowLedgerActive"] is True
            release.set()
    finally:
        release.set()
