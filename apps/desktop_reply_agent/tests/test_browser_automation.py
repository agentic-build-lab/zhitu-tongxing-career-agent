from __future__ import annotations

import subprocess
from threading import Event

import pytest

from desktop_reply_agent.browser_automation import (
    BrowserAutomationError,
    BrowserPermission,
    BrowserPermissionError,
    BrowserRuntime,
    BrowserSessionOptions,
    require_permission,
    validate_navigation_url,
)


def test_browser_permissions_are_monotonic() -> None:
    require_permission(BrowserPermission.READ_ONLY, BrowserPermission.READ_ONLY)
    require_permission(
        BrowserPermission.SUBMIT_APPLICATION,
        BrowserPermission.PREPARE_APPLICATION,
    )
    with pytest.raises(BrowserPermissionError):
        require_permission(
            BrowserPermission.READ_ONLY,
            BrowserPermission.PREPARE_APPLICATION,
        )


def test_browser_profile_id_and_navigation_are_restricted() -> None:
    BrowserSessionOptions(adapter_id="boss_jobs").validate()
    assert validate_navigation_url("https://example.com/jobs") == "https://example.com/jobs"
    with pytest.raises(ValueError):
        BrowserSessionOptions(adapter_id="../../daily-profile").validate()
    with pytest.raises(ValueError):
        validate_navigation_url("javascript:alert(1)")


def test_manual_login_uses_isolated_profile_without_automation_flags(
    tmp_path, monkeypatch
) -> None:
    runtime = BrowserRuntime(tmp_path)
    executable = tmp_path / "chrome.exe"
    executable.touch()
    monkeypatch.setattr(runtime, "browser_executable", lambda _channel: executable)

    command = runtime.build_login_command("boss_jobs", "https://example.com/jobs")
    joined = " ".join(str(value) for value in command)

    assert command[0] == str(executable)
    assert "--new-window" in command
    assert "--user-data-dir=" in joined
    assert "--no-proxy-server" in joined
    assert "--disable-background-mode" in command
    assert "--hide-crash-restore-bubble" in command
    assert "--disable-session-crashed-bubble" in command
    assert "--disable-extensions" in command
    assert "--force-renderer-accessibility=complete" in command
    assert "--force-renderer-accessibility" not in command
    assert "--no-sandbox" not in joined
    assert "--enable-automation" not in joined
    assert "--remote-debugging" not in joined


def test_non_boss_browser_keeps_normal_system_proxy_policy(tmp_path, monkeypatch) -> None:
    runtime = BrowserRuntime(tmp_path)
    executable = tmp_path / "chrome.exe"
    executable.touch()
    monkeypatch.setattr(runtime, "browser_executable", lambda _channel: executable)

    command = runtime.build_login_command("generic_jobs", "https://example.com/jobs")

    assert "--no-proxy-server" not in command


def test_zhilian_owner_login_is_restored_to_primary_display(tmp_path, monkeypatch) -> None:
    runtime = BrowserRuntime(tmp_path)
    executable = tmp_path / "chrome.exe"
    executable.touch()
    monkeypatch.setattr(runtime, "browser_executable", lambda _channel: executable)

    command = runtime.build_login_command(
        "zhilian_candidate", "https://www.zhaopin.com/"
    )

    assert "--window-position=60,60" in command
    assert "--window-size=1280,900" in command


def test_zhilian_part_time_owner_login_uses_a_separate_direct_profile(
    tmp_path, monkeypatch
) -> None:
    runtime = BrowserRuntime(tmp_path)
    executable = tmp_path / "chrome.exe"
    executable.touch()
    monkeypatch.setattr(runtime, "browser_executable", lambda _channel: executable)

    command = runtime.build_login_command(
        "zhilian_candidate_part_time", "https://www.zhaopin.com/"
    )
    joined = " ".join(str(value) for value in command)
    user_data_arguments = [
        value for value in command if str(value).startswith("--user-data-dir=")
    ]

    assert f"--user-data-dir={tmp_path / 'profiles' / 'zhilian_candidate_part_time'}" in joined
    assert user_data_arguments == [
        f"--user-data-dir={tmp_path / 'profiles' / 'zhilian_candidate_part_time'}"
    ]
    assert "--no-proxy-server" in command
    assert "--window-position=60,60" in command
    assert "--window-size=1280,900" in command


def test_zhilian_part_time_bounded_session_runs_off_screen() -> None:
    arguments = BrowserRuntime.bounded_session_arguments(
        "zhilian_candidate_part_time",
        headless=False,
    )

    assert "--no-proxy-server" in arguments
    assert "--window-position=-10000,-10000" in arguments
    assert "--window-size=1280,900" in arguments


def test_zhilian_part_time_owner_login_and_automation_window_positions_differ(
    tmp_path, monkeypatch
) -> None:
    runtime = BrowserRuntime(tmp_path)
    executable = tmp_path / "chrome.exe"
    executable.touch()
    monkeypatch.setattr(runtime, "browser_executable", lambda _channel: executable)

    login_command = runtime.build_login_command(
        "zhilian_candidate_part_time", "https://www.zhaopin.com/"
    )
    automation_arguments = runtime.bounded_session_arguments(
        "zhilian_candidate_part_time",
        headless=False,
    )

    assert "--window-position=60,60" in login_command
    assert "--window-position=-10000,-10000" in automation_arguments


def test_browser_profile_cannot_be_used_by_two_sessions(tmp_path) -> None:
    runtime = BrowserRuntime(tmp_path)

    with runtime._reserve_profile("boss_jobs"):
        with pytest.raises(BrowserAutomationError, match="仍在运行"):
            with runtime._reserve_profile("boss_jobs"):
                pass


def test_browser_profile_cannot_be_used_by_another_runtime(tmp_path) -> None:
    first_runtime = BrowserRuntime(tmp_path)
    second_runtime = BrowserRuntime(tmp_path)

    with first_runtime._reserve_profile("boss_jobs"):
        with pytest.raises(BrowserAutomationError, match="外部执行器仍在运行"):
            with second_runtime._reserve_profile("boss_jobs"):
                pass


def test_login_stop_event_terminates_process_and_releases_profile_lock(
    tmp_path,
    monkeypatch,
) -> None:
    runtime = BrowserRuntime(tmp_path)
    stop_event = Event()

    class _FakeProcess:
        def __init__(self) -> None:
            self.terminated = False
            self.killed = False

        def poll(self):
            return -15 if self.terminated or self.killed else None

        def terminate(self) -> None:
            self.terminated = True

        def kill(self) -> None:
            self.killed = True

        def wait(self, timeout=None) -> int:
            if self.terminated or self.killed:
                return -15
            stop_event.set()
            raise subprocess.TimeoutExpired("fake-chrome", timeout)

    process = _FakeProcess()
    monkeypatch.setattr(
        runtime,
        "build_login_command",
        lambda _adapter_id, _url: ["fake-chrome"],
    )
    monkeypatch.setattr(
        "desktop_reply_agent.browser_automation.subprocess.Popen",
        lambda _command: process,
    )

    with pytest.raises(BrowserAutomationError, match="local safety lease ended"):
        runtime.run_login_session(
            "boss_jobs",
            "https://example.com/",
            stop_event=stop_event,
        )

    assert process.terminated is True
    assert process.killed is False
    with runtime._reserve_profile("boss_jobs"):
        pass


def test_visible_session_closes_process_and_releases_profile_lock(
    tmp_path,
    monkeypatch,
) -> None:
    runtime = BrowserRuntime(tmp_path)

    class _FakeProcess:
        def __init__(self) -> None:
            self.terminated = False

        def poll(self):
            return -15 if self.terminated else None

        def terminate(self) -> None:
            self.terminated = True

        def wait(self, timeout=None) -> int:
            return -15 if self.terminated else 0

        def kill(self) -> None:
            self.terminated = True

    process = _FakeProcess()
    cleaned_profiles = []
    monkeypatch.setattr(
        runtime,
        "_stop_profile_processes",
        lambda path: cleaned_profiles.append(path),
    )
    monkeypatch.setattr(
        runtime,
        "build_login_command",
        lambda _adapter_id, _url, browser_channel="chrome": [
            "fake-chrome",
            browser_channel,
        ],
    )
    monkeypatch.setattr(
        "desktop_reply_agent.browser_automation.subprocess.Popen",
        lambda _command: process,
    )

    with runtime.open_visible_session("boss_jobs", "https://example.com/") as opened:
        assert opened is process
        with pytest.raises(BrowserAutomationError, match="仍在运行"):
            with runtime._reserve_profile("boss_jobs"):
                pass

    assert process.terminated is True
    assert cleaned_profiles == [
        runtime.profile_path("boss_jobs"),
        runtime.profile_path("boss_jobs"),
    ]
    with runtime._reserve_profile("boss_jobs"):
        pass
