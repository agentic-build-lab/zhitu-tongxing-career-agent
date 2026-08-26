from __future__ import annotations

from collections.abc import Iterator
import json
from pathlib import Path
from threading import Event
import time
from typing import Any
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest
from candidate_platform_plugins import (
    BOSS_OWNER_VERIFIED_CONFIRMATION,
    BOSS_REOPEN_CONFIRMATION,
)

from desktop_reply_agent.boss_job_adapter import BossVerificationRequired
from desktop_reply_agent.candidate_web_server import CandidateWebServer
from desktop_reply_agent.career_store import CareerRepository


def _request(request: Request) -> tuple[int, dict[str, Any]]:
    try:
        with urlopen(request, timeout=5) as response:
            return response.status, json.load(response)
    except HTTPError as error:
        return error.code, json.load(error)


def _wait_until(predicate, *, timeout: float = 2.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return bool(predicate())


def _reopen_owner_window_gate(server: CandidateWebServer) -> None:
    server.boss_access.mark_owner_verified(
        confirmation=BOSS_OWNER_VERIFIED_CONFIRMATION,
        note="test owner verification",
    )
    server.boss_access.reopen_system_gate(
        confirmation=BOSS_REOPEN_CONFIRMATION,
        note="test system gate reopen",
    )


@pytest.fixture()
def platform_server(tmp_path: Path) -> Iterator[tuple[str, dict[str, str]]]:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    static_root = tmp_path / "dist"
    static_root.mkdir()
    (static_root / "index.html").write_text(
        "<main>candidate platform truth</main>", encoding="utf-8"
    )
    with CandidateWebServer(repository, static_root=static_root, port=0) as server:
        host, port = server.address
        root = f"http://{host}:{port}"
        with urlopen(
            Request(f"{root}/api/session", headers={"Origin": root}),
            timeout=5,
        ) as response:
            session = json.load(response)
            cookie = response.headers["Set-Cookie"].split(";", 1)[0]
        yield root, {
            "Cookie": cookie,
            "Origin": root,
            "X-CSRF-Token": str(session["csrfToken"]),
        }


def test_platform_truth_http_is_authenticated_query_free_and_read_only(
    platform_server,
) -> None:
    root, headers = platform_server
    status, payload = _request(
        Request(
            f"{root}/api/candidate-platform-capabilities/workspace",
            headers=headers,
        )
    )
    assert status == 200
    workspace = payload["data"]
    assert workspace["contractVersion"] == "candidate_platform_capability_web_v1"
    assert workspace["schemaVersion"] == 21
    assert workspace["externalWrite"] is False
    assert workspace["policy"]["externalWritesEnabled"] is False
    zhilian = next(
        item for item in workspace["platforms"]
        if item["platformId"] == "zhilian_candidate"
    )
    assert zhilian["available"] is False
    assert zhilian["liveSiteTested"] is False

    unauthorized, _ = _request(
        Request(f"{root}/api/candidate-platform-capabilities/workspace")
    )
    assert unauthorized in {401, 403}

    invalid, _ = _request(
        Request(
            f"{root}/api/candidate-platform-capabilities/workspace?enabled=true",
            headers=headers,
        )
    )
    assert invalid == 400


def test_conversion_pipeline_and_gold_path_endpoints_are_local_read_only(
    platform_server,
) -> None:
    root, headers = platform_server
    for path in (
        "/api/candidate-conversion/workspace",
        "/api/candidate-automation/pipelines",
        "/api/candidate-automation/gold-path",
    ):
        status, payload = _request(Request(f"{root}{path}", headers=headers))
        assert status == 200
        assert payload["externalWrite"] is False
        invalid, _ = _request(
            Request(f"{root}{path}?mutate=true", headers=headers)
        )
        assert invalid == 400

    _, gold = _request(
        Request(f"{root}/api/candidate-automation/gold-path", headers=headers)
    )
    assert gold["data"]["localFixture"]["tracePassed"] is True
    assert gold["data"]["live"]["liveReady"] is False

    _, pipelines = _request(
        Request(f"{root}/api/candidate-automation/pipelines", headers=headers)
    )
    assert pipelines["data"]["lanes"]["serialWriter"]["singleWriter"] is True


def test_boss_safety_center_refresh_is_local_and_two_step_reopen_does_not_enable_boss(
    platform_server,
) -> None:
    root, headers = platform_server
    status, initial = _request(
        Request(f"{root}/api/boss-safety-center/workspace", headers=headers)
    )
    assert status == 200
    workspace = initial["data"]
    assert workspace["contractVersion"] == "boss_safety_center_v1"
    assert workspace["localRefreshOnly"] is True
    assert workspace["safety"]["state"] == "manual_action_required"
    assert workspace["activeChannel"]["effective"] is False
    assert workspace["networkEntrances"]["allProjectInitiatedPathsRequireSharedLease"] is True

    def post(path: str, confirmation: str) -> tuple[int, dict[str, Any]]:
        return _request(
            Request(
                f"{root}{path}",
                data=json.dumps(
                    {"confirmation": confirmation, "note": "http contract test"}
                ).encode("utf-8"),
                headers={**headers, "Content-Type": "application/json"},
                method="POST",
            )
        )

    wrong_order, rejected = post(
        "/api/boss-safety-center/reopen",
        BOSS_REOPEN_CONFIRMATION,
    )
    assert wrong_order == 409
    assert rejected["networkAccessPerformed"] is False

    owner_status, owner = post(
        "/api/boss-safety-center/owner-verified",
        BOSS_OWNER_VERIFIED_CONFIRMATION,
    )
    assert owner_status == 200
    assert owner["workspace"]["safety"]["state"] == "owner_verified"
    assert owner["networkAccessPerformed"] is False

    reopen_status, reopened = post(
        "/api/boss-safety-center/reopen",
        BOSS_REOPEN_CONFIRMATION,
    )
    assert reopen_status == 200
    assert reopened["workspace"]["safety"]["state"] == "ready"
    assert reopened["workspace"]["activeChannel"]["configured"] is False
    assert reopened["workspace"]["activeChannel"]["effective"] is False
    assert reopened["networkAccessPerformed"] is False


def test_master_switch_recovers_once_and_enables_serial_outreach(
    platform_server,
) -> None:
    root, headers = platform_server

    def post(enabled: bool, owner_confirmed: bool) -> tuple[int, dict[str, Any]]:
        return _request(
            Request(
                f"{root}/api/boss-safety-center/master-switch",
                data=json.dumps(
                    {
                        "enabled": enabled,
                        "ownerConfirmed": owner_confirmed,
                        "note": "one-switch HTTP contract test",
                    }
                ).encode("utf-8"),
                headers={**headers, "Content-Type": "application/json"},
                method="POST",
            )
        )

    rejected_status, rejected = post(True, False)
    assert rejected_status == 409
    assert rejected["networkAccessPerformed"] is False

    enabled_status, enabled = post(True, True)
    assert enabled_status == 200
    workspace = enabled["workspace"]
    assert workspace["safety"]["state"] == "ready"
    assert workspace["automationMasterSwitch"]["enabled"] is True
    assert workspace["automationMasterSwitch"]["effective"] is True
    assert workspace["automationMasterSwitch"]["automaticJobDiscoveryEnabled"] is True
    assert workspace["automationMasterSwitch"]["automaticApplicationsEnabled"] is True
    assert workspace["automationMasterSwitch"]["automaticMessagesEnabled"] is True
    assert workspace["automationMasterSwitch"]["advisoryOnlyConstraints"] is True
    assert workspace["automationMasterSwitch"]["serialExecution"] is True
    assert workspace["runtime"]["paused"] is False
    assert enabled["networkAccessPerformed"] is False

    disabled_status, disabled = post(False, False)
    assert disabled_status == 200
    workspace = disabled["workspace"]
    assert workspace["automationMasterSwitch"]["enabled"] is False
    assert workspace["automationMasterSwitch"]["effective"] is False
    assert workspace["automationMasterSwitch"]["mode"] == "read_only"
    assert workspace["automationMasterSwitch"]["automaticJobDiscoveryEnabled"] is True
    assert workspace["automationMasterSwitch"]["automaticApplicationsEnabled"] is False
    assert workspace["automationMasterSwitch"]["automaticMessagesEnabled"] is False
    assert workspace["activeChannel"]["jobDiscoveryEffective"] is True
    assert workspace["runtime"]["paused"] is False
    assert disabled["networkAccessPerformed"] is False


def test_legacy_application_modes_alias_the_single_master_switch(
    platform_server,
) -> None:
    root, headers = platform_server

    def post(mode: str, owner_confirmed: bool) -> tuple[int, dict[str, Any]]:
        return _request(
            Request(
                f"{root}/api/boss-safety-center/application-mode",
                data=json.dumps(
                    {
                        "mode": mode,
                        "ownerConfirmed": owner_confirmed,
                        "note": "application mode HTTP contract test",
                    }
                ).encode("utf-8"),
                headers={**headers, "Content-Type": "application/json"},
                method="POST",
            )
        )

    rejected_status, rejected = post("full_automatic", False)
    assert rejected_status == 409
    assert rejected["networkAccessPerformed"] is False

    review_status, review = post("automatic_with_review", True)
    assert review_status == 200
    workspace = review["workspace"]
    assert workspace["applicationAutomation"]["effective"] is True
    assert workspace["applicationAutomation"]["humanFinalReviewRequired"] is False
    assert workspace["applicationAutomation"]["automaticSubmissionEnabled"] is True
    assert workspace["applicationAutomation"]["automaticJobDiscoveryEnabled"] is True
    assert review["networkAccessPerformed"] is False

    automatic_status, automatic = post("full_automatic", True)
    assert automatic_status == 200
    workspace = automatic["workspace"]
    assert workspace["applicationAutomation"]["effective"] is True
    assert workspace["applicationAutomation"]["humanFinalReviewRequired"] is False
    assert workspace["applicationAutomation"]["automaticSubmissionEnabled"] is True
    assert workspace["applicationAutomation"]["automaticGroundedRepliesEnabled"] is True
    assert workspace["applicationAutomation"]["passiveInboxSnapshotSyncEnabled"] is True
    assert workspace["applicationAutomation"]["activeInboxPollingEnabled"] is False
    assert workspace["applicationAutomation"]["minimumApplicationIntervalSeconds"] == 900
    assert workspace["automationMasterSwitch"]["enabled"] is True
    assert automatic["networkAccessPerformed"] is False


def test_passive_job_intake_http_imports_local_evidence_without_boss_navigation(
    platform_server,
) -> None:
    root, headers = platform_server
    jd_text = (
        "岗位职责：负责智能体工作流、检索增强生成、评测体系与线上服务治理，"
        "同产品和业务团队拆解需求并建立可复现实验。"
        "任职要求：熟悉Python、SQL、LLM应用工程、数据分析、自动化测试与风险控制，"
        "能够记录证据、技术决策和交付结果，具备跨团队沟通能力。"
    )
    status, imported = _request(
        Request(
            f"{root}/api/passive-job-intake/jobs",
            data=json.dumps(
                {
                    "originKind": "user_pasted_jd",
                    "companyName": "HTTP示例公司",
                    "jobTitle": "AI工程师",
                    "city": "北京",
                    "salaryText": "",
                    "employmentType": "",
                    "sourceUrl": "",
                    "sourceTitle": "用户粘贴",
                    "jdText": jd_text,
                }
            ).encode("utf-8"),
            headers={**headers, "Content-Type": "application/json"},
            method="POST",
        )
    )
    assert status == 201
    data = imported["data"]
    assert data["networkAccessPerformed"] is False
    assert data["bossNavigationPerformed"] is False
    opportunity_id = data["pipeline"]["opportunityId"]

    read_status, pipeline = _request(
        Request(
            f"{root}/api/passive-job-intake/pipeline/{opportunity_id}",
            headers=headers,
        )
    )
    assert read_status == 200
    assert pipeline["data"]["opportunityId"] == opportunity_id
    assert pipeline["data"]["networkAccessPerformed"] is False


def test_platform_login_session_uses_bounded_project_browser_and_never_sends(
    tmp_path: Path,
) -> None:
    completed = Event()
    calls: list[tuple[str, str]] = []

    class _BrowserRuntime:
        def run_login_session(
            self,
            adapter_id: str,
            url: str,
            *,
            stop_event: Event | None = None,
        ) -> None:
            calls.append((adapter_id, url))
            completed.set()

    repository = CareerRepository(tmp_path / "career.sqlite3")
    static_root = tmp_path / "dist"
    static_root.mkdir()
    (static_root / "index.html").write_text("<main />", encoding="utf-8")
    with CandidateWebServer(
        repository,
        static_root=static_root,
        port=0,
        browser_runtime=_BrowserRuntime(),
    ) as server:
        _reopen_owner_window_gate(server)
        result = server.start_platform_login_session("boss_jobs")
        assert completed.wait(2)
        assert _wait_until(lambda: not server._platform_login_sessions)
        access_snapshot = server.boss_access.access_store.snapshot()

    assert result == {
        "status": "started",
        "platformId": "boss_jobs",
        "externalWritePerformed": False,
    }
    assert calls == [
        (
            "boss_jobs",
            "https://www.zhipin.com/",
        )
    ]
    assert access_snapshot["lease"]["active"] is False
    assert access_snapshot["recentAccesses"][0]["status"] == "completed"
    assert access_snapshot["recentAccesses"][0]["resultCategory"] == (
        "owner_window_closed"
    )


def test_platform_login_session_heartbeats_for_long_owner_window(
    tmp_path: Path,
) -> None:
    browser_started = Event()
    close_browser = Event()
    two_heartbeats = Event()
    heartbeat_calls: list[int] = []

    class _BrowserRuntime:
        def run_login_session(
            self,
            adapter_id: str,
            url: str,
            *,
            stop_event: Event | None = None,
        ) -> None:
            assert adapter_id == "boss_jobs"
            assert url == "https://www.zhipin.com/"
            assert stop_event is not None
            browser_started.set()
            while not close_browser.wait(0.01):
                assert stop_event.is_set() is False

    repository = CareerRepository(tmp_path / "career.sqlite3")
    static_root = tmp_path / "dist"
    static_root.mkdir()
    (static_root / "index.html").write_text("<main />", encoding="utf-8")
    with CandidateWebServer(
        repository,
        static_root=static_root,
        port=0,
        browser_runtime=_BrowserRuntime(),
    ) as server:
        server._platform_login_heartbeat_seconds = 0.02
        server._platform_login_lease_seconds = 30
        _reopen_owner_window_gate(server)
        real_heartbeat = server.boss_access.heartbeat

        def heartbeat(*args, **kwargs) -> bool:
            renewed = real_heartbeat(*args, **kwargs)
            heartbeat_calls.append(1)
            if len(heartbeat_calls) >= 2:
                two_heartbeats.set()
            return renewed

        server.boss_access.heartbeat = heartbeat
        result = server.start_platform_login_session("boss_jobs")
        assert result["status"] == "started"
        assert browser_started.wait(2)
        assert two_heartbeats.wait(2)
        assert server.boss_access.access_store.snapshot()["lease"]["active"] is True
        close_browser.set()
        assert _wait_until(lambda: not server._platform_login_sessions)
        access_snapshot = server.boss_access.access_store.snapshot()

    assert len(heartbeat_calls) >= 2
    assert access_snapshot["lease"]["active"] is False
    assert access_snapshot["recentAccesses"][0]["status"] == "completed"
    assert access_snapshot["recentAccesses"][0]["resultCategory"] == (
        "owner_window_closed"
    )


def test_owner_login_completion_closes_window_and_resumes_read_only_discovery(
    tmp_path: Path,
) -> None:
    browser_started = Event()
    browser_stopped = Event()

    class _BrowserRuntime:
        def run_login_session(
            self,
            adapter_id: str,
            url: str,
            *,
            stop_event: Event | None = None,
        ) -> None:
            assert adapter_id == "boss_jobs"
            assert url == "https://www.zhipin.com/"
            assert stop_event is not None
            browser_started.set()
            assert stop_event.wait(2)
            browser_stopped.set()

    repository = CareerRepository(tmp_path / "career.sqlite3")
    static_root = tmp_path / "dist"
    static_root.mkdir()
    (static_root / "index.html").write_text("<main />", encoding="utf-8")
    with CandidateWebServer(
        repository,
        static_root=static_root,
        port=0,
        browser_runtime=_BrowserRuntime(),
    ) as server:
        _reopen_owner_window_gate(server)
        workspace = server.boss_safety_center.set_master_automation_enabled(False)
        assert workspace["runtime"]["paused"] is False
        assert workspace["automationMasterSwitch"][
            "automaticJobDiscoveryEnabled"
        ] is True

        started = server.start_platform_login_session("boss_jobs")
        assert started["status"] == "started"
        assert browser_started.wait(2)
        assert server.automation_store.runtime_status()["paused"] is True

        completed = server.complete_platform_login_session("boss_jobs")
        assert browser_stopped.wait(2)
        assert completed == {
            "status": "completed",
            "platformId": "boss_jobs",
            "readOnlyRuntimeResumed": True,
            "networkAccessPerformed": False,
            "externalWritePerformed": False,
        }
        assert server.automation_store.runtime_status()["paused"] is False
        assert _wait_until(lambda: not server._platform_login_sessions)
        access_snapshot = server.boss_access.access_store.snapshot()

    assert access_snapshot["lease"]["active"] is False
    assert access_snapshot["recentAccesses"][0]["status"] == "completed"
    assert access_snapshot["recentAccesses"][0]["resultCategory"] == (
        "owner_login_confirmed"
    )


def test_owner_login_window_auto_closes_after_stable_visible_signed_in_state(
    tmp_path: Path,
) -> None:
    browser_started = Event()
    browser_stopped = Event()
    probe_calls: list[int] = []

    class _BrowserRuntime:
        def run_login_session(
            self,
            adapter_id: str,
            url: str,
            *,
            stop_event: Event | None = None,
        ) -> None:
            assert adapter_id == "boss_jobs"
            assert url == "https://www.zhipin.com/"
            assert stop_event is not None
            browser_started.set()
            assert stop_event.wait(2)
            browser_stopped.set()

    def probe() -> bool:
        probe_calls.append(1)
        return True

    repository = CareerRepository(tmp_path / "career.sqlite3")
    static_root = tmp_path / "dist"
    static_root.mkdir()
    (static_root / "index.html").write_text("<main />", encoding="utf-8")
    with CandidateWebServer(
        repository,
        static_root=static_root,
        port=0,
        browser_runtime=_BrowserRuntime(),
        owner_login_completion_probe_factory=lambda: probe,
    ) as server:
        server._platform_login_completion_poll_seconds = 0.01
        server._platform_login_completion_stability_checks = 2
        _reopen_owner_window_gate(server)
        workspace = server.boss_safety_center.set_master_automation_enabled(False)
        assert workspace["runtime"]["paused"] is False

        started = server.start_platform_login_session("boss_jobs")
        assert started["status"] == "started"
        assert browser_started.wait(2)
        assert browser_stopped.wait(2)
        assert _wait_until(lambda: not server._platform_login_sessions)
        assert server.automation_store.runtime_status()["paused"] is False
        access_snapshot = server.boss_access.access_store.snapshot()

    assert len(probe_calls) >= 2
    assert access_snapshot["lease"]["active"] is False
    assert access_snapshot["recentAccesses"][0]["status"] == "completed"
    assert access_snapshot["recentAccesses"][0]["resultCategory"] == (
        "owner_login_auto_confirmed"
    )


def test_owner_login_visible_completion_requires_candidate_route_and_nav() -> None:
    matcher = CandidateWebServer._boss_owner_login_completed
    assert matcher(
        "https://www.zhipin.com/web/geek/job",
        ("职位", "消息", "我的简历"),
    ) is True
    assert matcher(
        "https://www.zhipin.com/web/geek/job",
        ("职位", "消息", "登录/注册"),
    ) is False
    assert matcher(
        "https://www.zhipin.com/web/user/safe/verify",
        ("消息", "我的简历"),
    ) is False


def test_platform_login_session_lost_heartbeat_stops_and_fails_closed(
    tmp_path: Path,
) -> None:
    browser_started = Event()
    browser_stopped = Event()

    class _BrowserRuntime:
        def run_login_session(
            self,
            adapter_id: str,
            url: str,
            *,
            stop_event: Event | None = None,
        ) -> None:
            assert stop_event is not None
            browser_started.set()
            assert stop_event.wait(2)
            browser_stopped.set()

    repository = CareerRepository(tmp_path / "career.sqlite3")
    static_root = tmp_path / "dist"
    static_root.mkdir()
    (static_root / "index.html").write_text("<main />", encoding="utf-8")
    with CandidateWebServer(
        repository,
        static_root=static_root,
        port=0,
        browser_runtime=_BrowserRuntime(),
    ) as server:
        server._platform_login_heartbeat_seconds = 0.02
        _reopen_owner_window_gate(server)
        server.boss_access.heartbeat = lambda *_args, **_kwargs: False

        result = server.start_platform_login_session("boss_jobs")
        assert result["status"] == "started"
        assert browser_started.wait(2)
        assert browser_stopped.wait(2)
        assert _wait_until(lambda: not server._platform_login_sessions)
        access_snapshot = server.boss_access.access_store.snapshot()

    assert access_snapshot["lease"]["active"] is False
    assert access_snapshot["safety"]["state"] == "manual_action_required"
    assert access_snapshot["safety"]["reasonCode"] == (
        "network_lease_heartbeat_lost"
    )
    assert access_snapshot["recentAccesses"][0]["status"] == "failed"
    assert access_snapshot["recentAccesses"][0]["resultCategory"] == (
        "network_lease_heartbeat_lost"
    )


def test_candidate_web_shutdown_cancels_owner_window_and_releases_lease(
    tmp_path: Path,
) -> None:
    browser_started = Event()
    browser_stopped = Event()

    class _BrowserRuntime:
        def run_login_session(
            self,
            adapter_id: str,
            url: str,
            *,
            stop_event: Event | None = None,
        ) -> None:
            assert stop_event is not None
            browser_started.set()
            assert stop_event.wait(2)
            browser_stopped.set()

    repository = CareerRepository(tmp_path / "career.sqlite3")
    static_root = tmp_path / "dist"
    static_root.mkdir()
    (static_root / "index.html").write_text("<main />", encoding="utf-8")
    server = CandidateWebServer(
        repository,
        static_root=static_root,
        port=0,
        browser_runtime=_BrowserRuntime(),
    )
    server.start()
    _reopen_owner_window_gate(server)
    result = server.start_platform_login_session("boss_jobs")
    assert result["status"] == "started"
    assert browser_started.wait(2)

    server.close()

    assert browser_stopped.is_set()
    access_snapshot = server.boss_access.access_store.snapshot()
    assert access_snapshot["lease"]["active"] is False
    assert access_snapshot["recentAccesses"][0]["status"] == "cancelled"
    assert access_snapshot["recentAccesses"][0]["resultCategory"] == (
        "owner_window_server_shutdown"
    )


def test_platform_login_session_has_server_side_relaunch_cooldown(
    tmp_path: Path,
) -> None:
    completed = Event()

    class _BrowserRuntime:
        def run_login_session(
            self,
            adapter_id: str,
            url: str,
            *,
            stop_event: Event | None = None,
        ) -> None:
            completed.set()

    repository = CareerRepository(tmp_path / "career.sqlite3")
    static_root = tmp_path / "dist"
    static_root.mkdir()
    (static_root / "index.html").write_text("<main />", encoding="utf-8")
    with CandidateWebServer(
        repository,
        static_root=static_root,
        port=0,
        browser_runtime=_BrowserRuntime(),
    ) as server:
        _reopen_owner_window_gate(server)
        first = server.start_platform_login_session("boss_jobs")
        assert completed.wait(2)
        second = server.start_platform_login_session("boss_jobs")

    assert first["status"] == "started"
    assert second["status"] in {"already_running", "cooldown"}
    if second["status"] == "cooldown":
        assert 1 <= int(second["retryAfterSeconds"]) <= 600
    assert second["externalWritePerformed"] is False


def test_platform_login_session_refuses_to_open_during_security_hold(
    tmp_path: Path,
) -> None:
    calls: list[tuple[str, str]] = []

    class _BrowserRuntime:
        def run_login_session(
            self,
            adapter_id: str,
            url: str,
            *,
            stop_event: Event | None = None,
        ) -> None:
            calls.append((adapter_id, url))

    repository = CareerRepository(tmp_path / "career.sqlite3")
    static_root = tmp_path / "dist"
    static_root.mkdir()
    (static_root / "index.html").write_text("<main />", encoding="utf-8")
    with CandidateWebServer(
        repository,
        static_root=static_root,
        port=0,
        browser_runtime=_BrowserRuntime(),
    ) as server:
        server.automation_store.record_subsystem_failure(
            "boss_platform_active_browser",
            "access restriction page",
            manual_action_required=True,
        )
        result = server.start_platform_login_session("boss_jobs")

    assert result["status"] == "security_hold"
    assert result["externalWritePerformed"] is False
    assert calls == []


def test_owner_verification_url_uses_recorded_boss_trigger_and_rejects_other_hosts() -> None:
    trigger = (
        "https://www.zhipin.com/web/passport/zp/security.html?token=local"
    )
    assert CandidateWebServer._boss_owner_verification_url(
        {"reasonDetail": f"verification needed [verification_url={trigger}]"}
    ) == trigger
    assert CandidateWebServer._boss_owner_verification_url(
        {
            "reasonDetail": (
                "verification needed "
                "[verification_url=https://example.com/security]"
            )
        }
    ) == "https://www.zhipin.com/"


@pytest.mark.parametrize("reason_code", ["security_verification", "captcha"])
def test_platform_login_session_opens_for_explicit_security_verification(
    tmp_path: Path,
    reason_code: str,
) -> None:
    completed = Event()
    calls: list[tuple[str, str]] = []

    class _BrowserRuntime:
        def run_login_session(
            self,
            adapter_id: str,
            url: str,
            *,
            stop_event: Event | None = None,
        ) -> None:
            calls.append((adapter_id, url))
            completed.set()

    repository = CareerRepository(tmp_path / "career.sqlite3")
    static_root = tmp_path / "dist"
    static_root.mkdir()
    (static_root / "index.html").write_text("<main />", encoding="utf-8")
    with CandidateWebServer(
        repository,
        static_root=static_root,
        port=0,
        browser_runtime=_BrowserRuntime(),
    ) as server:
        _reopen_owner_window_gate(server)
        trigger = server.boss_access.reserve(
            entry_point="test:security_trigger",
            operation_kind="job_discovery",
            owner_controlled_window=True,
        )
        if reason_code == "captcha":
            server.boss_access.access_store.finish_access(
                trigger,
                status="blocked",
                result_category="captcha",
                result_detail="captcha requires the account owner",
            )
            server.boss_access.access_store.require_manual_action(
                reason_code="captcha",
                reason_detail="captcha requires the account owner",
            )
        else:
            server.boss_access.fail(
                trigger,
                BossVerificationRequired("security verification required"),
            )

        result = server.start_platform_login_session("boss_jobs")
        assert completed.wait(2)
        assert _wait_until(lambda: not server._platform_login_sessions)
        snapshot = server.boss_access.access_store.snapshot()

    assert result["status"] == "started"
    assert calls == [("boss_jobs", "https://www.zhipin.com/")]
    assert snapshot["safety"]["state"] == "manual_action_required"
    assert snapshot["lease"]["active"] is False


def test_platform_login_session_opens_for_user_observed_reload_recovery(
    tmp_path: Path,
) -> None:
    completed = Event()
    calls: list[tuple[str, str]] = []

    class _BrowserRuntime:
        def run_login_session(
            self,
            adapter_id: str,
            url: str,
            *,
            stop_event: Event | None = None,
        ) -> None:
            calls.append((adapter_id, url))
            completed.set()

    repository = CareerRepository(tmp_path / "career.sqlite3")
    static_root = tmp_path / "dist"
    static_root.mkdir()
    (static_root / "index.html").write_text("<main />", encoding="utf-8")
    with CandidateWebServer(
        repository,
        static_root=static_root,
        port=0,
        browser_runtime=_BrowserRuntime(),
    ) as server:
        server.automation_store.record_subsystem_failure(
            "boss_platform_active_browser",
            "owner observed a reload loop",
            manual_action_required=True,
        )
        server.boss_access.access_store.require_manual_action(
            reason_code="user_observed_reload_loop",
            reason_detail="owner observed a reload loop",
        )

        result = server.start_platform_login_session("boss_jobs")
        assert completed.wait(2)
        assert _wait_until(lambda: not server._platform_login_sessions)
        snapshot = server.boss_access.access_store.snapshot()

    assert result["status"] == "started"
    assert calls == [("boss_jobs", "https://www.zhipin.com/")]
    assert snapshot["safety"]["state"] == "manual_action_required"
    assert snapshot["lease"]["active"] is False
