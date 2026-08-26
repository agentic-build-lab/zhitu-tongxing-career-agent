from __future__ import annotations

from argparse import Namespace
import asyncio
from contextlib import contextmanager
import json
import sqlite3
from types import SimpleNamespace

import pytest

from candidate_application_executor import cli
from candidate_platform_plugins import (
    BrowserProfileInUse,
    PlatformAccessControlStore,
    reserve_browser_profile,
)


class _AccessStoreStub:
    def __init__(self, _path) -> None:
        self.grant = SimpleNamespace(access_id="access_test")

    def reserve_access(self, **_kwargs):
        return self.grant

    def mark_started(self, _grant) -> None:
        return None

    def finish_access(self, _grant, **_kwargs):
        return {}

    def require_manual_action(self, **_kwargs):
        return {}


def _request_stub(tmp_path):
    return SimpleNamespace(
        access_control_database_path=str(tmp_path / "approvals.sqlite3"),
        automation_control_database_path=str(tmp_path / "candidate_automation.sqlite3"),
        access_entry_point="candidate_application_executor:test",
        expected_action_kind="application",
        access_request_fingerprint="a" * 64,
    )


def _allow_platform_access(monkeypatch) -> None:
    monkeypatch.setattr(cli, "PlatformAccessControlStore", _AccessStoreStub)
    monkeypatch.setattr(
        cli,
        "read_boss_automation_policy",
        lambda _path: {"allowed": True, "reasonCode": "allowed", "reason": "test"},
    )
    monkeypatch.setattr(
        cli,
        "resolve_owner_login_profile_directory",
        lambda requested: requested,
    )


def test_executor_returns_blocked_when_profile_is_already_in_use(tmp_path, monkeypatch) -> None:
    _allow_platform_access(monkeypatch)
    profile_directory = tmp_path / "boss_jobs"
    output_path = tmp_path / "result.json"
    args = Namespace(
        profile_directory=profile_directory,
        output=output_path,
    )

    with reserve_browser_profile(profile_directory, owner="manual_login"):
        return_code = asyncio.run(
            cli._run_preview(
                args,
                _request_stub(tmp_path),
                wait_for_approval=False,
                use_automation_campaign=False,
            )
        )

    payload = json.loads(output_path.read_text(encoding="utf-8"))
    assert return_code == 7
    assert payload["status"] == "blocked"
    assert "正在被其他" in payload["reason"]


def test_executor_blocks_second_profile_before_access_or_browser(
    tmp_path,
    monkeypatch,
) -> None:
    local_app_data = tmp_path / "LocalAppData"
    monkeypatch.setenv("LOCALAPPDATA", str(local_app_data))
    output_path = tmp_path / "result.json"
    args = Namespace(
        profile_directory=tmp_path / "second_boss_profile",
        output=output_path,
    )
    monkeypatch.setattr(
        cli,
        "PlatformAccessControlStore",
        lambda _path: (_ for _ in ()).throw(
            AssertionError("profile mismatch must block before access reservation")
        ),
    )
    monkeypatch.setattr(
        cli,
        "_run_preview_with_reserved_profile",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("profile mismatch must block before browser runner")
        ),
    )

    return_code = asyncio.run(
        cli._run_preview(
            args,
            _request_stub(tmp_path),
            wait_for_approval=False,
            use_automation_campaign=False,
        )
    )

    payload = json.loads(output_path.read_text(encoding="utf-8"))
    assert return_code == 7
    assert payload["status"] == "blocked"
    assert payload["reasonCode"] == "project_browser_profile_mismatch"
    assert payload["externalWritePerformed"] is False


def test_executor_holds_profile_lease_during_preview(tmp_path, monkeypatch) -> None:
    _allow_platform_access(monkeypatch)
    profile_directory = tmp_path / "boss_jobs"
    output_path = tmp_path / "result.json"
    args = Namespace(
        profile_directory=profile_directory,
        output=output_path,
    )

    async def reserved_preview(
        _args,
        _request,
        *,
        profile_directory,
        wait_for_approval,
        use_automation_campaign,
    ) -> int:
        with pytest.raises(BrowserProfileInUse):
            with reserve_browser_profile(profile_directory, owner="competitor"):
                pass
        return 0

    monkeypatch.setattr(
        cli,
        "_run_preview_with_reserved_profile",
        reserved_preview,
    )

    return_code = asyncio.run(
        cli._run_preview(
            args,
            _request_stub(tmp_path),
            wait_for_approval=False,
            use_automation_campaign=False,
        )
    )

    assert return_code == 0


def test_profile_busy_is_terminal_and_is_not_retried(tmp_path, monkeypatch) -> None:
    _allow_platform_access(monkeypatch)
    output_path = tmp_path / "result.json"
    profile_directory = tmp_path / "boss_jobs"
    args = Namespace(profile_directory=profile_directory, output=output_path)
    lease_attempts = 0

    @contextmanager
    def busy_profile(_profile_directory, *, owner):
        nonlocal lease_attempts
        lease_attempts += 1
        assert owner == "candidate_application_executor"
        raise BrowserProfileInUse("profile busy")
        yield

    monkeypatch.setattr(cli, "reserve_browser_profile", busy_profile)
    monkeypatch.setattr(
        cli,
        "_run_preview_with_reserved_profile",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("busy profile must block before runner")
        ),
    )

    return_code = asyncio.run(
        cli._run_preview(
            args,
            _request_stub(tmp_path),
            wait_for_approval=False,
            use_automation_campaign=False,
        )
    )

    assert return_code == 7
    assert lease_attempts == 1
    assert json.loads(output_path.read_text(encoding="utf-8"))["status"] == "blocked"


def test_runner_preparation_exception_releases_profile_lease(
    tmp_path,
    monkeypatch,
) -> None:
    _allow_platform_access(monkeypatch)
    profile_directory = tmp_path / "boss_jobs"
    args = Namespace(
        profile_directory=profile_directory,
        output=tmp_path / "result.json",
    )

    async def preparation_failure(*_args, **_kwargs) -> int:
        raise RuntimeError("preparation failed")

    monkeypatch.setattr(
        cli,
        "_run_preview_with_reserved_profile",
        preparation_failure,
    )

    with pytest.raises(RuntimeError, match="preparation failed"):
        asyncio.run(
            cli._run_preview(
                args,
                _request_stub(tmp_path),
                wait_for_approval=False,
                use_automation_campaign=False,
            )
        )

    with reserve_browser_profile(profile_directory, owner="next_safe_invocation"):
        pass


def test_live_executor_fails_before_browser_when_global_interlock_is_closed(
    tmp_path,
    monkeypatch,
) -> None:
    approval_database = tmp_path / "approvals.sqlite3"
    output_path = tmp_path / "result.json"
    args = Namespace(
        approval_database=approval_database,
        output=output_path,
    )
    request = type(
        "Request",
        (),
        {"approval_database_path": str(approval_database)},
    )()

    monkeypatch.setattr(
        cli,
        "BrowserUsePreviewRunner",
        lambda **_kwargs: (_ for _ in ()).throw(
            AssertionError("硬锁关闭时不得构造浏览器执行器")
        ),
    )

    return_code = asyncio.run(
        cli._run_preview_with_reserved_profile(
            args,
            request,
            profile_directory=tmp_path / "profile",
            wait_for_approval=False,
            use_automation_campaign=True,
        )
    )

    payload = json.loads(output_path.read_text(encoding="utf-8"))
    assert return_code == 8
    assert payload["status"] == "blocked"
    assert payload["globalExternalWritesEnabled"] is False


def test_executor_active_browser_policy_blocks_before_profile_or_browser(
    tmp_path,
    monkeypatch,
) -> None:
    automation_path = tmp_path / "candidate_automation.sqlite3"
    with sqlite3.connect(automation_path) as connection:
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
            INSERT INTO candidate_automation_runtime VALUES
                ('candidate_automation', 1, 0);
            INSERT INTO candidate_automation_settings VALUES
                ('candidate_automation',
                 '{"bossActiveBrowserAutomationEnabled": false}');
            INSERT INTO candidate_automation_subsystems VALUES
                ('boss_platform_active_browser', 'healthy', '');
            """
        )
    approvals_path = tmp_path / "approvals.sqlite3"
    output_path = tmp_path / "result.json"
    request = SimpleNamespace(
        access_control_database_path=str(approvals_path),
        automation_control_database_path=str(automation_path),
        access_entry_point="candidate_application_executor:test",
        expected_action_kind="application",
        access_request_fingerprint="b" * 64,
    )
    args = Namespace(
        profile_directory=tmp_path / "profile",
        output=output_path,
    )
    monkeypatch.setattr(
        cli,
        "_run_preview_with_reserved_profile",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("policy block must occur before browser")
        ),
    )
    monkeypatch.setattr(
        cli,
        "resolve_owner_login_profile_directory",
        lambda requested: requested,
    )

    return_code = asyncio.run(
        cli._run_preview(
            args,
            request,
            wait_for_approval=False,
            use_automation_campaign=False,
        )
    )

    assert return_code == 9
    payload = json.loads(output_path.read_text(encoding="utf-8"))
    assert payload["status"] == "blocked"
    ledger = PlatformAccessControlStore(approvals_path).snapshot()[
        "recentAccesses"
    ]
    assert ledger[0]["resultCategory"] == "active_browser_disabled"
