from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import sqlite3
from types import SimpleNamespace

from candidate_platform_plugins import (
    GLOBAL_EXTERNAL_WRITE_ENABLE_CONFIRMATION,
    PlatformExecutionApprovalStore,
)

from desktop_reply_agent.safety_status import RuntimeSafetyState, SafetyStatusReader


@dataclass
class _Repository:
    path: Path
    fail_health: bool = False

    def integrity_report(self) -> dict[str, object]:
        if self.fail_health:
            raise sqlite3.DatabaseError("broken")
        return {
            "healthy": True,
            "quickCheck": ["ok"],
            "foreignKeyViolationCount": 0,
            "schemaVersion": 7,
            "expectedSchemaVersion": 7,
            "journalMode": "wal",
            "databaseSizeBytes": 2048,
        }

    def list_codex_work_items(self, limit: int = 500) -> list[object]:
        assert limit == 500
        return []


class _ConfigRepository:
    def __init__(self, provider: str = "deepseek", auto_send: bool = False) -> None:
        self.provider = provider
        self.auto_send = auto_send

    def load(self):
        profile = SimpleNamespace(auto_send_low_risk=self.auto_send)
        return SimpleNamespace(
            model=SimpleNamespace(provider=self.provider),
            current_profile=lambda: profile,
        )


class _FailingConfigRepository:
    def load(self):
        raise ValueError("corrupt config")


class _ApiKeyStore:
    def __init__(self, values: dict[str, str] | None = None) -> None:
        self.values = values or {}

    def get(self, provider: str) -> str:
        return self.values.get(provider, "")


def _write_project_safety_files(
    root: Path,
    *,
    message_live: bool = False,
    job_live: bool = False,
) -> None:
    executable = root / "work" / "career-agent-mcp.exe"
    executable.parent.mkdir(parents=True)
    executable.write_bytes(b"offline-test")
    codex_directory = root / ".codex"
    codex_directory.mkdir()
    (codex_directory / "config.toml").write_text(
        "\n".join(
            (
                "[mcp_servers.ai_career_agent]",
                f'command = "{executable.as_posix()}"',
                "enabled = true",
                'default_tools_approval_mode = "writes"',
                'enabled_tools = ["career_get_status", "jobs_list"]',
            )
        ),
        encoding="utf-8",
    )
    extension_source = root / "apps" / "browser_companion_extension" / "src"
    extension_source.mkdir(parents=True)
    (extension_source.parent / "manifest.json").write_text(
        '{"manifest_version": 3, "version": "0.2.9"}',
        encoding="utf-8",
    )
    (extension_source / "action_preflight.js").write_text(
        f"const LIVE_SEND_BUILD_ENABLED = {str(message_live).lower()};",
        encoding="utf-8",
    )
    (extension_source / "job_action_preflight.js").write_text(
        f"const LIVE_JOB_ACTION_BUILD_ENABLED = {str(job_live).lower()};",
        encoding="utf-8",
    )
    native_source = (
        root
        / "apps"
        / "browser_companion_native_host"
        / "src"
        / "browser_companion_native_host"
    )
    native_source.mkdir(parents=True)
    (native_source / "action_store.py").write_text(
        "schema = \"CHECK(mode = 'dry_run')\"\n"
        "def enqueue(mode):\n"
        "    if mode != \"dry_run\":\n"
        "        raise RuntimeError\n",
        encoding="utf-8",
    )


def _reader(
    tmp_path: Path,
    *,
    repository: _Repository | None = None,
    config_repository=None,
    api_key_store=None,
    browser_database_path: Path | None = None,
) -> SafetyStatusReader:
    return SafetyStatusReader(
        repository or _Repository(tmp_path / "local" / "career_center.sqlite3"),
        config_repository or _ConfigRepository(),
        api_key_store or _ApiKeyStore(),
        project_root=tmp_path,
        browser_database_path=browser_database_path
        or tmp_path / "local" / "browser" / "bridge.sqlite3",
    )


def test_safe_snapshot_reports_local_boundaries_without_exposing_api_key(
    tmp_path: Path,
) -> None:
    _write_project_safety_files(tmp_path)
    repository = _Repository(tmp_path / "local" / "career_center.sqlite3")
    backup_directory = repository.path.parent / "backups"
    backup_directory.mkdir(parents=True)
    (backup_directory / "career_center_v7.sqlite3").write_bytes(b"backup")
    secret = "never-print-this-key"
    reader = _reader(
        tmp_path,
        repository=repository,
        config_repository=_ConfigRepository(provider="deepseek"),
        api_key_store=_ApiKeyStore({"deepseek": secret}),
    )

    snapshot = reader.collect(RuntimeSafetyState())

    assert snapshot.overall_level == "safe"
    assert snapshot.item("database").summary == "健康，架构版本 v7"
    assert snapshot.item("backup").level == "safe"
    assert snapshot.item("codex_mcp").level == "safe"
    assert "本次未启动" in snapshot.item("codex_mcp").summary
    assert snapshot.item("browser_companion").summary == "版本 0.2.9，仅允许 dry-run"
    assert snapshot.item("model_provider").level == "safe"
    assert snapshot.item("candidate_external_write_lock").level == "safe"
    assert snapshot.item("automatic_send").summary == "配置关闭"
    assert snapshot.item("controller").summary.startswith("未运行")
    assert secret not in repr(snapshot)


def test_unreadable_local_state_fails_closed_and_does_not_create_browser_database(
    tmp_path: Path,
) -> None:
    browser_database = tmp_path / "must_not_be_created" / "bridge.sqlite3"
    reader = _reader(
        tmp_path,
        repository=_Repository(
            tmp_path / "missing" / "career_center.sqlite3",
            fail_health=True,
        ),
        config_repository=_FailingConfigRepository(),
        browser_database_path=browser_database,
    )

    snapshot = reader.collect(
        RuntimeSafetyState(controller_running=False, automation_paused=False)
    )

    assert snapshot.item("database").level == "danger"
    assert snapshot.item("codex_mcp").summary.endswith("按未启用处理")
    candidate_lock = snapshot.item("candidate_external_write_lock")
    assert candidate_lock.level == "attention"
    assert "失败关闭" in candidate_lock.summary
    assert snapshot.item("model_provider").summary.endswith("按不可用处理")
    assert "失败关闭" in snapshot.item("automatic_send").summary
    assert not browser_database.exists()
    assert not browser_database.parent.exists()


def test_general_auto_send_is_highlighted_only_when_effective(tmp_path: Path) -> None:
    _write_project_safety_files(tmp_path)
    reader = _reader(
        tmp_path,
        config_repository=_ConfigRepository(auto_send=True),
    )

    stopped = reader.collect(
        RuntimeSafetyState(controller_running=False, automation_paused=False)
    )
    active = reader.collect(
        RuntimeSafetyState(controller_running=True, automation_paused=False)
    )
    paused = reader.collect(
        RuntimeSafetyState(controller_running=True, automation_paused=True)
    )

    assert "控制器未运行" in stopped.item("automatic_send").summary
    assert "当前可能生效" in active.item("automatic_send").summary
    assert "控制器已暂停" in paused.item("automatic_send").summary
    assert active.item("controller").summary == "运行中，自动操控未暂停"
    assert paused.item("controller").summary == "运行中，但自动操控已暂停"


def test_enabled_browser_live_build_is_a_candidate_action_blocker(tmp_path: Path) -> None:
    _write_project_safety_files(tmp_path, job_live=True)
    reader = _reader(tmp_path)

    snapshot = reader.collect()

    assert snapshot.item("browser_companion").level == "danger"
    candidate_lock = snapshot.item("candidate_external_write_lock")
    assert candidate_lock.level == "danger"
    assert "禁止进入真实平台测试" in candidate_lock.summary


def test_enabled_execution_interlock_is_reported_as_global_danger(
    tmp_path: Path,
) -> None:
    _write_project_safety_files(tmp_path)
    repository = _Repository(tmp_path / "local" / "career_center.sqlite3")
    approval_database = repository.path.with_name(
        "candidate_execution_approvals.sqlite3"
    )
    store = PlatformExecutionApprovalStore(approval_database)
    store.set_global_external_writes_enabled(
        True,
        confirmation=GLOBAL_EXTERNAL_WRITE_ENABLE_CONFIRMATION,
    )
    reader = _reader(tmp_path, repository=repository)

    snapshot = reader.collect()

    candidate_lock = snapshot.item("candidate_external_write_lock")
    assert candidate_lock.level == "danger"
    assert "执行审批库全局硬锁：开启" in candidate_lock.details


def test_browser_queue_is_opened_read_only_and_non_dry_rows_are_blocked(
    tmp_path: Path,
) -> None:
    _write_project_safety_files(tmp_path)
    browser_database = tmp_path / "browser" / "bridge.sqlite3"
    browser_database.parent.mkdir()
    with sqlite3.connect(browser_database) as connection:
        connection.executescript(
            """
            CREATE TABLE browser_actions (
                id TEXT PRIMARY KEY,
                status TEXT NOT NULL,
                mode TEXT NOT NULL
            );
            CREATE TABLE browser_job_actions (
                id TEXT PRIMARY KEY,
                status TEXT NOT NULL,
                mode TEXT NOT NULL
            );
            INSERT INTO browser_actions VALUES ('unsafe', 'pending', 'live');
            """
        )
    original_size = browser_database.stat().st_size
    reader = _reader(tmp_path, browser_database_path=browser_database)

    snapshot = reader.collect()

    assert snapshot.item("browser_companion").level == "danger"
    assert snapshot.item("candidate_external_write_lock").level == "danger"
    assert browser_database.stat().st_size == original_size


def test_unexpected_aggregation_error_still_returns_all_fail_closed_rows(
    tmp_path: Path,
    monkeypatch,
) -> None:
    _write_project_safety_files(tmp_path)
    reader = _reader(tmp_path)

    def fail_database_status():
        raise RuntimeError("unexpected secret-bearing detail")

    monkeypatch.setattr(reader, "_database_status", fail_database_status)
    snapshot = reader.collect(
        RuntimeSafetyState(controller_running=True, automation_paused=True)
    )

    assert snapshot.overall_level == "danger"
    assert len(snapshot.items) == 8
    assert snapshot.item("candidate_external_write_lock").summary.endswith(
        "按锁定处理"
    )
    assert snapshot.item("automatic_send").summary.endswith("按不生效处理")
    assert snapshot.item("controller").summary == "运行中，但自动操控已暂停"
    assert "unexpected secret-bearing detail" not in repr(snapshot)
