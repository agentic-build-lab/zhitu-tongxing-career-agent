from __future__ import annotations

from pathlib import Path


SCRIPT = Path(__file__).with_name("open_boss_owner_login.ps1")


def test_codex_owner_login_uses_only_the_authenticated_local_entrypoint() -> None:
    source = SCRIPT.read_text(encoding="utf-8")

    assert '"http://127.0.0.1:4328"' in source
    assert "/api/session" in source
    assert "/api/boss-safety-center/workspace" in source
    assert "/api/platforms/boss_jobs/login-session" in source
    assert '"Origin" = $workspaceOrigin' in source
    assert "zhipin.com" not in source.casefold()


def test_codex_owner_login_is_fail_closed_before_opening_the_window() -> None:
    source = SCRIPT.read_text(encoding="utf-8")

    assert "The server atomically pauses an already-running read-only discovery loop" in source
    assert "$result.externalWritePerformed -eq $true" in source
    assert '$result.status -in @("started", "already_running")' in source


def test_codex_can_complete_owner_login_and_resume_without_external_write() -> None:
    source = SCRIPT.read_text(encoding="utf-8")

    assert "[switch]$Complete" in source
    assert "/api/platforms/boss_jobs/login-session/complete" in source
    assert "$completeResult.externalWritePerformed -eq $true" in source
    assert "readOnlyRuntimeResumed" in source


def test_status_only_path_precedes_the_login_request() -> None:
    source = SCRIPT.read_text(encoding="utf-8")

    status_only = source.index("if ($StatusOnly)")
    login_request = source.index(
        '"$workspaceOrigin/api/platforms/boss_jobs/login-session"'
    )
    assert status_only < login_request
