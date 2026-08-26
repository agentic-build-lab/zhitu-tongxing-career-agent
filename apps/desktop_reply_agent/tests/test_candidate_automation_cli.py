from __future__ import annotations

from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sqlite3
import sys

import pytest

from candidate_platform_plugins import (
    BOSS_OWNER_VERIFIED_CONFIRMATION,
    BOSS_REOPEN_CONFIRMATION,
    GLOBAL_EXTERNAL_WRITE_ENABLE_CONFIRMATION,
    PlatformExecutionApprovalStore,
)

from desktop_reply_agent import candidate_automation_cli
from desktop_reply_agent.candidate_automation_store import CandidateAutomationStore
from desktop_reply_agent.career_store import CareerRepository


PROJECT_ROOT = Path(__file__).resolve().parents[3]


def test_cli_exposes_one_audited_master_switch_command() -> None:
    parsed = candidate_automation_cli.build_parser().parse_args(
        [
            "master-switch",
            "on",
            "--authorization",
            "I_EXPLICITLY_AUTHORIZED_THIS_AUTOMATION_MASTER_SWITCH_CHANGE",
            "--note",
            "User explicitly asked Codex to open the switch.",
        ]
    )

    assert parsed.command == "master-switch"
    assert parsed.state == "on"
    assert parsed.authorization.startswith("I_EXPLICITLY_AUTHORIZED")
    assert parsed.note


def test_cli_exposes_scoped_part_time_zhilian_configuration() -> None:
    parsed = candidate_automation_cli.build_parser().parse_args(
        [
            "scope-part-time-zhilian",
            "--authorization",
            "I_EXPLICITLY_AUTHORIZED_THIS_AUTOMATION_MASTER_SWITCH_CHANGE",
            "--note",
            "User explicitly requested the part-time Zhaopin apply-only switch.",
        ]
    )

    assert parsed.command == "scope-part-time-zhilian"
    assert parsed.authorization.startswith("I_EXPLICITLY_AUTHORIZED")
    assert parsed.note


def test_scope_part_time_zhilian_is_apply_only_and_stays_read_only(
    tmp_path: Path,
) -> None:
    store = CandidateAutomationStore(tmp_path / "candidate_automation.sqlite3")
    approvals = PlatformExecutionApprovalStore(
        tmp_path / "candidate_execution_approvals.sqlite3"
    )

    result = candidate_automation_cli._scope_part_time_zhilian(
        store,
        approvals,
        authorization=(
            "I_EXPLICITLY_AUTHORIZED_THIS_AUTOMATION_MASTER_SWITCH_CHANGE"
        ),
        note="User explicitly requested part-time Zhaopin applications only.",
    )

    settings = store.load_settings()
    assert result == {
        "status": "configured_read_only",
        "platformScopes": ["zhilian_candidate_part_time"],
        "actionScopes": ["application"],
        "masterSwitchEnabled": False,
        "bossEnabled": False,
        "messagesEnabled": False,
        "networkAccessPerformed": False,
        "externalWritePerformed": False,
    }
    assert settings["automationPlatformScopes"] == [
        "zhilian_candidate_part_time"
    ]
    assert settings["automationActionScopes"] == ["application"]
    assert settings["masterExternalAutomationEnabled"] is False
    assert settings["bossActiveBrowserAutomationEnabled"] is False
    assert settings["zhilianActiveBrowserAutomationEnabled"] is False
    assert settings["executionEnabled"] is False
    assert settings["hrReplyExecutionEnabled"] is False
    assert settings["groundedProfessionalRepliesEnabled"] is False
    assert approvals.external_write_status()[
        "globalExternalWritesEnabled"
    ] is False
    assert store.runtime_status()["paused"] is True


def test_scope_part_time_zhilian_refuses_while_external_write_lock_is_open(
    tmp_path: Path,
) -> None:
    store = CandidateAutomationStore(tmp_path / "candidate_automation.sqlite3")
    approvals = PlatformExecutionApprovalStore(
        tmp_path / "candidate_execution_approvals.sqlite3"
    )
    approvals.set_global_external_writes_enabled(
        True,
        confirmation=GLOBAL_EXTERNAL_WRITE_ENABLE_CONFIRMATION,
    )

    with pytest.raises(ValueError):
        candidate_automation_cli._scope_part_time_zhilian(
            store,
            approvals,
            authorization=(
                "I_EXPLICITLY_AUTHORIZED_THIS_AUTOMATION_MASTER_SWITCH_CHANGE"
            ),
            note="Attempted unsafe scope mutation.",
        )

    settings = store.load_settings()
    assert settings["automationPlatformScopes"] == ["boss_jobs_candidate"]
    assert settings["automationActionScopes"] == ["application", "hr_message"]


def test_scope_boss_restores_serial_application_and_message_scope(tmp_path: Path) -> None:
    store = CandidateAutomationStore(tmp_path / "candidate_automation.sqlite3")
    approvals = PlatformExecutionApprovalStore(
        tmp_path / "candidate_execution_approvals.sqlite3"
    )
    settings = store.load_settings()
    settings.update(
        {
            "automationPlatformScopes": ["zhilian_candidate_part_time"],
            "automationActionScopes": ["application"],
            "masterExternalAutomationEnabled": False,
        }
    )
    store.save_settings(settings)

    result = candidate_automation_cli._scope_boss(
        store,
        approvals,
        authorization="I_EXPLICITLY_AUTHORIZED_THIS_AUTOMATION_MASTER_SWITCH_CHANGE",
        note="User explicitly resumed the BOSS candidate workflow.",
    )

    assert result["status"] == "configured_read_only"
    assert result["networkAccessPerformed"] is False
    assert result["externalWritePerformed"] is False
    updated = store.load_settings()
    assert updated["automationPlatformScopes"] == ["boss_jobs_candidate"]
    assert updated["automationActionScopes"] == ["application", "hr_message"]
    assert updated["masterExternalAutomationEnabled"] is False
    assert store.runtime_status()["paused"] is True


def _isolated_environment(tmp_path: Path) -> dict[str, str]:
    environment = os.environ.copy()
    environment.pop("DESKTOP_REPLY_AGENT_DATA_ROOT", None)
    environment.pop("AI_CAREER_AGENT_DATA_ROOT", None)
    environment.update(
        {
            "LOCALAPPDATA": str(tmp_path / "local_app_data"),
            "PYTHONUTF8": "1",
            "CANDIDATE_EXECUTOR_MODEL_PROVIDER": "ollama",
            "CANDIDATE_EXECUTOR_MODEL": "test-model",
            "CANDIDATE_EXECUTOR_BASE_URL": "http://127.0.0.1:11434",
            "CANDIDATE_EXECUTOR_OPENAI_BASE_URL": "http://127.0.0.1:11434",
            "DEEPSEEK_API_KEY": "test-only",
            "ZAI_API_KEY": "test-only",
            "OPENAI_API_KEY": "test-only",
            "ANTHROPIC_API_KEY": "test-only",
            "GOOGLE_API_KEY": "test-only",
            "OLLAMA_HOST": "http://127.0.0.1:11434",
        }
    )
    source_paths = [
        PROJECT_ROOT / "apps" / "desktop_reply_agent" / "src",
        PROJECT_ROOT / "packages" / "candidate_platform_plugins" / "src",
    ]
    environment["PYTHONPATH"] = os.pathsep.join(
        str(path) for path in source_paths
    )
    return environment


def _run_command(
    tmp_path: Path,
    command: str,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "desktop_reply_agent.candidate_automation_cli",
            command,
        ],
        cwd=PROJECT_ROOT,
        env=_isolated_environment(tmp_path),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
        check=False,
    )


def _run_doctor(tmp_path: Path) -> subprocess.CompletedProcess[str]:
    return _run_command(tmp_path, "doctor")


def _database_file_fingerprint(
    directory: Path,
) -> dict[str, tuple[int, int, str]]:
    if not directory.exists():
        return {}
    return {
        path.name: (
            0 if path.name.endswith("-shm") else path.stat().st_size,
            0 if path.name.endswith("-shm") else path.stat().st_mtime_ns,
            (
                "sqlite_shm_runtime_locks"
                if path.name.endswith("-shm")
                else sha256(path.read_bytes()).hexdigest()
            ),
        )
        for path in directory.iterdir()
        if path.is_file()
    }


def test_doctor_module_exit_code_is_two_when_temporary_profile_is_blocked(
    tmp_path: Path,
) -> None:
    status_completed = _run_command(tmp_path, "status")
    assert status_completed.returncode == 0, status_completed.stderr
    status_payload = json.loads(status_completed.stdout)
    assert status_payload["database"]["state"] == "not_initialized"
    assert status_payload["executionApprovalDatabase"][
        "state"
    ] == "not_initialized"
    assert not (tmp_path / "local_app_data").exists()

    completed = _run_doctor(tmp_path)

    assert completed.returncode == 2, completed.stderr
    payload = json.loads(completed.stdout)
    assert payload["status"] == "blocked"
    assert payload["readyForCandidateTrial"] is False
    assert not (tmp_path / "local_app_data").exists()


def test_doctor_main_returns_zero_for_ready_result(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    class ReadyReadinessService:
        def __init__(self, *_args: object, **_kwargs: object) -> None:
            pass

        @staticmethod
        def inspect() -> dict[str, object]:
            return {
                "status": "ready",
                "readyForCandidateTrial": True,
            }

    monkeypatch.setattr(
        candidate_automation_cli,
        "_diagnostic_paths",
        lambda: (object(), object()),
    )
    monkeypatch.setattr(
        candidate_automation_cli,
        "CandidateAutomationReadinessService",
        ReadyReadinessService,
    )
    monkeypatch.setattr(sys, "argv", ["candidate-automation", "doctor"])

    assert candidate_automation_cli.main() == 0
    assert json.loads(capsys.readouterr().out)["status"] == "ready"


def test_doctor_module_keeps_database_errors_nonzero(tmp_path: Path) -> None:
    database_path = (
        tmp_path
        / "local_app_data"
        / "desktop_reply_agent"
        / "career_center.sqlite3"
    )
    database_path.parent.mkdir(parents=True)
    database_path.write_text("not a sqlite database", encoding="utf-8")

    original_bytes = database_path.read_bytes()
    original_mtime = database_path.stat().st_mtime_ns

    completed = _run_doctor(tmp_path)

    assert completed.returncode == 2
    payload = json.loads(completed.stdout)
    assert payload["status"] == "blocked"
    assert payload["careerDatabase"]["state"] == "unavailable"
    assert completed.stderr == ""
    assert database_path.read_bytes() == original_bytes
    assert database_path.stat().st_mtime_ns == original_mtime


def test_status_and_doctor_leave_all_diagnostic_databases_unchanged(
    tmp_path: Path,
) -> None:
    application_directory = (
        tmp_path / "local_app_data" / "desktop_reply_agent"
    )
    career_path = application_directory / "career_center.sqlite3"
    automation_path = application_directory / "candidate_automation.sqlite3"
    approval_path = application_directory / "candidate_execution_approvals.sqlite3"
    CareerRepository(career_path)
    CandidateAutomationStore(automation_path)
    PlatformExecutionApprovalStore(approval_path)
    now = datetime.now(timezone.utc).isoformat()
    expired_at = (
        datetime.now(timezone.utc) - timedelta(minutes=10)
    ).isoformat()
    connection = sqlite3.connect(automation_path)
    try:
        connection.execute(
            """
            UPDATE candidate_automation_runtime
            SET owner_id = 'expired_cli_owner', owner_lease_expires_at = ?
            """,
            (expired_at,),
        )
        connection.commit()
    finally:
        connection.close()
    connection = sqlite3.connect(approval_path)
    try:
        connection.execute(
            """
            INSERT INTO execution_previews(
                execution_preview_id, request_preview_id, binding_hash,
                page_snapshot_hash, final_control_hash, target_url,
                final_control_json, ready, status, consumed_at,
                authorization_mode, campaign_id, created_at, updated_at
            ) VALUES (
                'readonly_preview', 'readonly_request', ?, ?, ?,
                'https://www.zhipin.com/job_detail/readonly.html', '{}', 1,
                'consumed', ?, '', '', ?, ?
            )
            """,
            ("b" * 64, "c" * 64, "d" * 64, now, now, now),
        )
        connection.commit()
    finally:
        connection.close()
    before = _database_file_fingerprint(application_directory)

    status_completed = _run_command(tmp_path, "status")
    after_status = _database_file_fingerprint(application_directory)
    doctor_completed = _run_command(tmp_path, "doctor")
    after_doctor = _database_file_fingerprint(application_directory)

    assert status_completed.returncode == 0, status_completed.stderr
    status_payload = json.loads(status_completed.stdout)
    assert status_payload["database"]["state"] == "ready"
    assert status_payload["runtime"]["ownerLeaseExpired"] is True
    assert doctor_completed.returncode == 2, doctor_completed.stderr
    assert json.loads(doctor_completed.stdout)["status"] == "blocked"
    assert before == after_status == after_doctor
    assert str(tmp_path) not in status_completed.stdout
    assert str(tmp_path) not in doctor_completed.stdout
    with sqlite3.connect(automation_path) as connection:
        assert connection.execute(
            "SELECT owner_id FROM candidate_automation_runtime"
        ).fetchone()[0] == "expired_cli_owner"
    with sqlite3.connect(approval_path) as connection:
        assert connection.execute(
            "SELECT status FROM execution_previews "
            "WHERE execution_preview_id = 'readonly_preview'"
        ).fetchone()[0] == "consumed"


def test_freeze_for_optimization_establishes_lock_before_clearing_leases(
    tmp_path: Path,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    store = CandidateAutomationStore(tmp_path / "candidate_automation.sqlite3")
    approvals = PlatformExecutionApprovalStore(
        repository.path.with_name("candidate_execution_approvals.sqlite3")
    )
    approvals.set_global_external_writes_enabled(
        True,
        confirmation=GLOBAL_EXTERNAL_WRITE_ENABLE_CONFIRMATION,
    )
    approvals.create_automation_campaign(
        plugin_name="boss_jobs_candidate",
        allowed_domain="zhipin.com",
        job_title_terms=["AI工程师"],
        expires_at=(
            datetime.now(timezone.utc) + timedelta(hours=12)
        ).isoformat(),
        max_applications=1,
        max_hr_messages=1,
    )
    store.set_runtime_state(enabled=True, paused=False)
    assert store.acquire_owner("freeze_test_owner") is True
    store.enqueue(
        opportunity_id="job_freeze",
        campaign_id="campaign_freeze",
        dedupe_key="f" * 64,
        priority=100,
    )
    store.claim_next()

    result = candidate_automation_cli._freeze_for_optimization(
        approvals,
        store,
    )

    assert result["status"] == "frozen"
    assert result["safetyInvariantEstablished"] is True
    assert result["verifiedFrozen"] is True
    assert result["approval"]["activeAutomationCampaigns"] == 0
    assert result["runtime"]["activeWorkClaims"] == 0


def test_inbox_sync_consumes_local_snapshots_without_active_boss_polling(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    store = CandidateAutomationStore(tmp_path / "candidate_automation.sqlite3")
    settings = store.load_settings()
    settings.update(
        {
            "bossActiveBrowserAutomationEnabled": True,
            "inboxSyncEnabled": True,
            "projectBrowserInboxPollingEnabled": False,
        }
    )
    store.save_settings(settings)

    def unexpected_poll(*_args: object, **_kwargs: object) -> dict[str, object]:
        raise AssertionError("active BOSS inbox polling must remain disabled")

    monkeypatch.setattr(
        candidate_automation_cli.BossCandidateInboxPollingService,
        "sync",
        unexpected_poll,
    )
    orchestrator = candidate_automation_cli._orchestrator(
        repository,
        store,
        execute_override=False,
    )

    result = orchestrator.inbox_sync()

    assert result["status"] == "ok"
    assert result["projectBrowser"]["status"] == "disabled"
    access = orchestrator.boss_access_controller.access_store.snapshot()
    assert access["last24Hours"]["reservationCount"] == 0
    assert access["last24Hours"]["startedCount"] == 0


def test_project_browser_inbox_failure_requires_human_and_has_no_auto_retry(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    store = CandidateAutomationStore(tmp_path / "candidate_automation.sqlite3")
    settings = store.load_settings()
    settings.update(
        {
            "bossActiveBrowserAutomationEnabled": True,
            "inboxSyncEnabled": True,
            "projectBrowserInboxPollingEnabled": True,
        }
    )
    store.save_settings(settings)
    controller = candidate_automation_cli.BossPlatformAccessController(store)
    controller.mark_owner_verified(
        confirmation=BOSS_OWNER_VERIFIED_CONFIRMATION,
        note="synthetic owner verification",
    )
    controller.reopen_system_gate(
        confirmation=BOSS_REOPEN_CONFIRMATION,
        note="synthetic safety gate reopen",
    )
    store.set_runtime_state(enabled=True, paused=False)

    def failed_poll(*_args: object, **_kwargs: object) -> dict[str, object]:
        raise RuntimeError("synthetic DOM mismatch")

    monkeypatch.setattr(
        candidate_automation_cli.BossCandidateInboxPollingService,
        "sync",
        failed_poll,
    )
    orchestrator = candidate_automation_cli._orchestrator(
        repository,
        store,
        execute_override=False,
    )

    result = orchestrator.inbox_sync()

    assert result["projectBrowser"]["status"] == "manual_action_required"
    assert result["projectBrowser"]["nextAttemptAt"]
    health = store.list_subsystem_health()
    assert health["boss_inbox_project_browser"]["status"] == "manual_action_required"
    assert health["boss_platform_active_browser"]["status"] == "manual_action_required"
    assert controller.access_store.safety_status()["networkAllowed"] is False


def test_freeze_does_not_open_or_migrate_an_old_career_database(
    tmp_path: Path,
) -> None:
    application_directory = (
        tmp_path / "local_app_data" / "desktop_reply_agent"
    )
    application_directory.mkdir(parents=True)
    career_path = application_directory / "career_center.sqlite3"
    with sqlite3.connect(career_path) as connection:
        connection.execute("CREATE TABLE legacy_marker(value TEXT NOT NULL)")
        connection.execute("INSERT INTO legacy_marker(value) VALUES ('preserve')")
        connection.execute("PRAGMA user_version = 12")
    CandidateAutomationStore(
        application_directory / "candidate_automation.sqlite3"
    )
    PlatformExecutionApprovalStore(
        application_directory / "candidate_execution_approvals.sqlite3"
    )
    before = _database_file_fingerprint(application_directory)

    completed = subprocess.run(
        [
            "powershell.exe",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(PROJECT_ROOT / "scripts" / "control_candidate_automation.ps1"),
            "-Command",
            "freeze-for-optimization",
        ],
        cwd=PROJECT_ROOT,
        env=_isolated_environment(tmp_path),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
        check=False,
    )

    assert completed.returncode == 0, completed.stderr
    assert json.loads(completed.stdout)["verifiedFrozen"] is True
    with sqlite3.connect(career_path) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 12
        assert connection.execute(
            "SELECT value FROM legacy_marker"
        ).fetchone()[0] == "preserve"
    after = _database_file_fingerprint(application_directory)
    assert before[career_path.name] == after[career_path.name]


def test_freeze_wrapper_preserves_attention_exit_code_three(
    tmp_path: Path,
) -> None:
    application_directory = (
        tmp_path / "local_app_data" / "desktop_reply_agent"
    )
    repository = CareerRepository(application_directory / "career_center.sqlite3")
    CandidateAutomationStore(
        application_directory / "candidate_automation.sqlite3"
    )
    approval_path = application_directory / "candidate_execution_approvals.sqlite3"
    PlatformExecutionApprovalStore(approval_path)
    now = datetime.now(timezone.utc).isoformat()
    with sqlite3.connect(approval_path) as connection:
        connection.execute(
            """
            INSERT INTO execution_previews(
                execution_preview_id, request_preview_id, binding_hash,
                page_snapshot_hash, final_control_hash, target_url,
                final_control_json, ready, status, consumed_at,
                authorization_mode, campaign_id, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, '{}', 1, 'consumed', ?, '', '', ?, ?)
            """,
            (
                "attention_preview",
                "request_preview",
                "b" * 64,
                "c" * 64,
                "d" * 64,
                "https://www.zhipin.com/job_detail/attention.html",
                now,
                now,
                now,
            ),
        )

    completed = subprocess.run(
        [
            "powershell.exe",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(PROJECT_ROOT / "scripts" / "control_candidate_automation.ps1"),
            "-Command",
            "freeze-for-optimization",
        ],
        cwd=PROJECT_ROOT,
        env=_isolated_environment(tmp_path),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
        check=False,
    )

    assert repository.path.is_file()
    assert completed.returncode == 3, completed.stderr
    payload = json.loads(completed.stdout)
    assert payload["status"] == "attention"
    assert payload["verifiedFrozen"] is False
    assert "exit 3" in completed.stderr

def test_json_output_falls_back_to_ascii_escapes_for_gbk() -> None:
    payload = {"reason": "页面包含特殊符号️，已安全停止"}

    rendered = candidate_automation_cli._serialize_json_for_stdout(
        payload,
        encoding="gbk",
    )

    assert json.loads(rendered) == payload
    assert "\\ufe0f" in rendered
