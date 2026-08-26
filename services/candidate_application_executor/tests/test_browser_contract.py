from __future__ import annotations

from pathlib import Path
import asyncio
from types import SimpleNamespace

import pytest

from candidate_application_executor import browser_use_runner
from candidate_application_executor.browser_contract import (
    BOSS_DIRECT_CONNECTION_ARGUMENT,
    bind_and_validate_system_chrome,
    ordinary_direct_browser_profile_kwargs,
    owner_login_profile_directory,
    resolve_owner_login_profile_directory,
    system_chrome_executable,
)
from candidate_application_executor.browser_use_runner import BrowserUsePreviewRunner


def test_owner_login_profile_contract_uses_desktop_runtime_path(
    tmp_path,
    monkeypatch,
) -> None:
    local_app_data = tmp_path / "LocalAppData"
    expected = (
        local_app_data
        / "desktop_reply_agent"
        / "browser_runtime"
        / "profiles"
        / "boss_jobs"
    )

    assert owner_login_profile_directory(
        {"LOCALAPPDATA": str(local_app_data)}
    ) == expected

    monkeypatch.setenv("LOCALAPPDATA", str(local_app_data))
    assert resolve_owner_login_profile_directory(None) == expected.resolve()
    assert resolve_owner_login_profile_directory(expected) == expected.resolve()
    with pytest.raises(ValueError, match="owner-login profile"):
        resolve_owner_login_profile_directory(tmp_path / "second_boss_profile")


def test_system_chrome_resolution_matches_owner_login_order(tmp_path) -> None:
    program_files = tmp_path / "ProgramFiles"
    chrome = program_files / "Google" / "Chrome" / "Application" / "chrome.exe"
    chrome.parent.mkdir(parents=True)
    chrome.write_bytes(b"")

    assert system_chrome_executable(
        {
            "ProgramFiles": str(program_files),
            "ProgramFiles(x86)": "",
            "LOCALAPPDATA": "",
        }
    ) == chrome.resolve()


def test_browser_use_profile_is_same_persistent_profile_and_has_no_stealth(
    tmp_path,
) -> None:
    from browser_use import BrowserProfile, BrowserSession

    profile_directory = tmp_path / "boss_jobs"
    chrome = tmp_path / "Google" / "Chrome" / "Application" / "chrome.exe"
    chrome.parent.mkdir(parents=True)
    chrome.write_bytes(b"")
    profile = BrowserProfile(
        **ordinary_direct_browser_profile_kwargs(
            profile_directory,
            allowed_domains=["zhipin.com", "*.zhipin.com"],
        )
    )
    session = BrowserSession(browser_profile=profile)
    try:
        bind_and_validate_system_chrome(
            session.browser_profile,
            profile_directory=profile_directory,
            chrome_executable=chrome,
        )

        arguments = session.browser_profile.get_args()
        normalized = "\n".join(arguments).casefold()
        assert Path(session.browser_profile.user_data_dir) == profile_directory.resolve()
        assert Path(session.browser_profile.executable_path) == chrome.resolve()
        assert session.browser_profile.ignore_default_args is True
        assert arguments.count(BOSS_DIRECT_CONNECTION_ARGUMENT) == 1
        assert "automationcontrolled" not in normalized
        assert "stealth" not in normalized
        assert "--proxy-server=" not in normalized
        assert session.browser_profile.proxy is None
        assert session.browser_profile.use_cloud is False
        assert session.browser_profile.user_agent is None
    finally:
        asyncio.run(session.stop())


class _FakeBrowserProfile:
    def __init__(self, **kwargs) -> None:
        for key, value in kwargs.items():
            setattr(self, key, value)
        self.executable_path = None
        self.user_agent = None

    def get_args(self) -> list[str]:
        return [
            *self.args,
            f"--user-data-dir={self.user_data_dir}",
            "--profile-directory=Default",
        ]


class _FakeBrowserSession:
    latest = None

    def __init__(self, *, browser_profile) -> None:
        self.browser_profile = browser_profile
        self.stop_count = 0
        type(self).latest = self

    async def stop(self) -> None:
        self.stop_count += 1


class _AgentPreparationFailure:
    def __init__(self, **_kwargs) -> None:
        raise RuntimeError("agent preparation failed")


def test_agent_preparation_failure_always_stops_browser_session(
    tmp_path,
    monkeypatch,
) -> None:
    monkeypatch.setattr(browser_use_runner, "build_guarded_tools", lambda _blocked: object())
    monkeypatch.setattr(
        BrowserUsePreviewRunner,
        "_browser_use_runtime_types",
        staticmethod(
            lambda: (
                _AgentPreparationFailure,
                _FakeBrowserProfile,
                _FakeBrowserSession,
            )
        ),
    )
    runner = BrowserUsePreviewRunner(
        profile_directory=tmp_path / "boss_jobs",
        approval_store=SimpleNamespace(),
        llm=object(),
        browser_executable=tmp_path / "chrome.exe",
    )
    request = SimpleNamespace(
        allowed_domains=("zhipin.com",),
        task_prompt="offline test",
        attachment_path="",
        max_steps=1,
    )

    with pytest.raises(RuntimeError, match="agent preparation failed"):
        asyncio.run(runner.run_preview(request))

    assert _FakeBrowserSession.latest is not None
    assert _FakeBrowserSession.latest.stop_count == 1


def test_llm_preparation_failure_always_stops_browser_session(
    tmp_path,
    monkeypatch,
) -> None:
    class _AgentMustNotStart:
        def __init__(self, **_kwargs) -> None:
            raise AssertionError("Agent must not start when LLM preparation fails")

    monkeypatch.setattr(browser_use_runner, "build_guarded_tools", lambda _blocked: object())
    monkeypatch.setattr(
        browser_use_runner,
        "create_llm_from_environment",
        lambda: (_ for _ in ()).throw(RuntimeError("llm preparation failed")),
    )
    monkeypatch.setattr(
        BrowserUsePreviewRunner,
        "_browser_use_runtime_types",
        staticmethod(
            lambda: (
                _AgentMustNotStart,
                _FakeBrowserProfile,
                _FakeBrowserSession,
            )
        ),
    )
    runner = BrowserUsePreviewRunner(
        profile_directory=tmp_path / "boss_jobs",
        approval_store=SimpleNamespace(),
        browser_executable=tmp_path / "chrome.exe",
    )
    request = SimpleNamespace(
        allowed_domains=("zhipin.com",),
        task_prompt="offline test",
        attachment_path="",
        max_steps=1,
    )

    with pytest.raises(RuntimeError, match="llm preparation failed"):
        asyncio.run(runner.run_preview(request))

    assert _FakeBrowserSession.latest is not None
    assert _FakeBrowserSession.latest.stop_count == 1
