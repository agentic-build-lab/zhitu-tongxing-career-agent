from __future__ import annotations

from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
from zipfile import ZipFile

import pytest

from desktop_reply_agent.career_store import CareerRepository
from desktop_reply_agent.diagnostic_bundle import (
    DiagnosticBundleSecurityError,
    DiagnosticBundleService,
    _assert_no_sensitive_keys,
)


FIXED_TIME = datetime(2026, 7, 13, 4, 5, 6, tzinfo=timezone.utc)


def _seed_career_database(repository: CareerRepository) -> None:
    with sqlite3.connect(repository.path) as connection:
        connection.execute(
            """
            INSERT OR REPLACE INTO candidate_profiles(profile_id, payload_json, updated_at)
            VALUES (?, ?, ?)
            """,
            (
                "default",
                json.dumps(
                    {
                        "display_name": "private_candidate_name_94821",
                        "education": "private_candidate_education_94821",
                    }
                ),
                FIXED_TIME.isoformat(),
            ),
        )
        connection.execute(
            """
            INSERT INTO codex_audit_events(
                audit_id, actor, event_type, payload_json, work_item_id, created_at
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                "audit_1",
                "private_actor_name_94821",
                "work_failed",
                json.dumps(
                    {
                        "message_text": "private_audit_message_94821",
                        "api_key": "sk-testfixture0",
                    }
                ),
                "work_private_94821",
                FIXED_TIME.isoformat(),
            ),
        )


def _seed_browser_database(path: Path) -> None:
    with sqlite3.connect(path) as connection:
        connection.executescript(
            """
            CREATE TABLE browser_events (
                id INTEGER PRIMARY KEY,
                event_type TEXT NOT NULL,
                platform_id TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            CREATE TABLE browser_actions (
                id TEXT PRIMARY KEY,
                platform_id TEXT NOT NULL,
                conversation_id TEXT NOT NULL,
                recipient TEXT NOT NULL,
                message_text TEXT NOT NULL,
                mode TEXT NOT NULL,
                status TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE browser_job_actions (
                id TEXT PRIMARY KEY,
                platform_id TEXT NOT NULL,
                opportunity_id TEXT NOT NULL,
                action_type TEXT NOT NULL,
                target_url TEXT NOT NULL,
                expected_label TEXT NOT NULL,
                mode TEXT NOT NULL,
                status TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            """
        )
        connection.execute(
            """
            INSERT INTO browser_actions VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "action_1",
                "wechat",
                "private_conversation_94821",
                "private_recipient_94821",
                "private_message_body_94821",
                "dry_run",
                "blocked_security_violation",
                FIXED_TIME.isoformat(),
                FIXED_TIME.isoformat(),
            ),
        )
        connection.execute(
            """
            INSERT INTO browser_job_actions VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "job_action_1",
                "boss",
                "private_opportunity_94821",
                "favorite_job",
                "https://private.example/jobs/94821",
                "private_expected_label_94821",
                "dry_run",
                "preflight_ready",
                FIXED_TIME.isoformat(),
                FIXED_TIME.isoformat(),
            ),
        )


def _seed_conversation_database(path: Path) -> None:
    with sqlite3.connect(path) as connection:
        connection.executescript(
            """
            CREATE TABLE conversation_messages (
                message_id INTEGER PRIMARY KEY,
                text TEXT NOT NULL
            );
            CREATE TABLE send_events (
                event_id INTEGER PRIMARY KEY,
                conversation_id TEXT NOT NULL,
                reply_text TEXT NOT NULL,
                success INTEGER NOT NULL,
                error_message TEXT NOT NULL,
                sent_at TEXT NOT NULL
            );
            """
        )
        connection.execute(
            "INSERT INTO conversation_messages VALUES (?, ?)",
            (1, "private_chat_history_94821"),
        )
        connection.execute(
            "INSERT INTO send_events VALUES (?, ?, ?, ?, ?, ?)",
            (
                1,
                "private_conversation_94821",
                "private_reply_body_94821",
                0,
                "private_error_message_94821",
                FIXED_TIME.isoformat(),
            ),
        )


def _seed_safety_contract(project_root: Path) -> None:
    desktop_source = (
        project_root
        / "apps"
        / "desktop_reply_agent"
        / "src"
        / "desktop_reply_agent"
    )
    desktop_source.mkdir(parents=True, exist_ok=True)
    (desktop_source / "career_agent_gateway.py").write_text(
        """
class CareerAgentGateway:
    def status(self):
        return {
            "liveExternalWritesEnabled": False,
            "capabilities": {
                "sendMessages": False,
                "submitApplications": False,
            },
        }
""".strip(),
        encoding="utf-8",
    )
    (desktop_source / "codex_control.py").write_text(
        """
class CodexControlService:
    def status(self):
        return {
            "liveExternalWritesEnabled": False,
            "capabilities": {"executeLiveSend": False},
        }
""".strip(),
        encoding="utf-8",
    )
    native_source = (
        project_root
        / "apps"
        / "browser_companion_native_host"
        / "src"
        / "browser_companion_native_host"
    )
    native_source.mkdir(parents=True, exist_ok=True)
    (native_source / "action_store.py").write_text(
        """
class LiveBrowserActionDisabled(RuntimeError):
    pass

class BrowserActionStore:
    def enqueue_send_action(self, *, mode="dry_run"):
        if mode != "dry_run":
            raise LiveBrowserActionDisabled("disabled")

    def enqueue_job_action(self, *, mode="dry_run"):
        if mode != "dry_run":
            raise LiveBrowserActionDisabled("disabled")
""".strip(),
        encoding="utf-8",
    )
    extension_source = (
        project_root / "apps" / "browser_companion_extension" / "src"
    )
    extension_source.mkdir(parents=True, exist_ok=True)
    (extension_source / "action_preflight.js").write_text(
        "const LIVE_SEND_BUILD_ENABLED = false;\n",
        encoding="utf-8",
    )
    (extension_source / "job_action_preflight.js").write_text(
        "const LIVE_JOB_ACTION_BUILD_ENABLED = false;\n",
        encoding="utf-8",
    )


def _service(tmp_path: Path, **overrides: object) -> DiagnosticBundleService:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    _seed_career_database(repository)
    browser_path = tmp_path / "browser.sqlite3"
    conversation_path = tmp_path / "conversation.sqlite3"
    _seed_browser_database(browser_path)
    _seed_conversation_database(conversation_path)
    config_path = tmp_path / "config.json"
    config_path.write_text(
        json.dumps(
            {
                "active_profile": "private_profile_name_94821",
                "ocr": {"engine": "easyocr_external"},
                "model": {
                    "provider": "deepseek",
                    "style_prompt": "private_style_prompt_94821",
                },
                "memory": {"context_token_budget": 6000},
                "profiles": {
                    "private_profile_name_94821": {
                        "conversation_guard_text": "private_guard_94821"
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    _seed_safety_contract(tmp_path)
    parameters = {
        "project_root": tmp_path,
        "browser_database_path": browser_path,
        "config_path": config_path,
        "conversation_database_path": conversation_path,
        "clock": lambda: FIXED_TIME,
    }
    parameters.update(overrides)
    return DiagnosticBundleService(repository, **parameters)


def test_create_generates_redacted_manifested_bundle(tmp_path: Path) -> None:
    service = _service(tmp_path)

    result = service.create("support_bundle.zip")

    assert result.archive_path == (
        tmp_path / "outputs" / "diagnostics" / "support_bundle.zip"
    ).resolve()
    assert result.file_count == 7
    assert result.archive_sha256 == sha256(result.archive_path.read_bytes()).hexdigest()

    with ZipFile(result.archive_path) as archive:
        assert set(archive.namelist()) == {
            "version.json",
            "security_locks.json",
            "database_health.json",
            "configuration_structure.json",
            "browser_action_status_counts.json",
            "recent_events.json",
            "manifest.json",
        }
        contents = {name: archive.read(name) for name in archive.namelist()}

    manifest = json.loads(contents["manifest.json"])
    assert manifest["fileCount"] == 6
    assert manifest["manifestSelfHashExcluded"] is True
    assert {row["name"] for row in manifest["files"]} == set(contents) - {
        "manifest.json"
    }
    for row in manifest["files"]:
        assert row["sha256"] == sha256(contents[row["name"]]).hexdigest()

    locks = json.loads(contents["security_locks.json"])
    assert locks["verificationState"] == "verified_safe"
    assert locks["liveExternalWritesEnabled"] is False
    assert locks["browserActionsDryRunOnly"] is True
    assert locks["sourceDatabasesIncluded"] is False

    action_counts = json.loads(contents["browser_action_status_counts.json"])
    message_group = next(
        row for row in action_counts["actionGroups"] if row["actionGroup"] == "message"
    )
    assert message_group["total"] == 1
    assert message_group["statusCounts"] == [
        {"count": 1, "status": "blocked_security_violation"}
    ]

    recent = json.loads(contents["recent_events.json"])
    assert recent["auditEvents"] == [
        {
            "eventType": "work_failed",
            "linkedWorkItem": True,
            "occurredAt": FIXED_TIME.isoformat(),
            "source": "career_audit",
        }
    ]
    assert recent["errorMessagesIncluded"] is False
    assert recent["eventPayloadsIncluded"] is False

    combined_text = b"\n".join(contents.values()).decode("utf-8")
    for forbidden in (
        "private_candidate_name_94821",
        "private_candidate_education_94821",
        "private_actor_name_94821",
        "private_audit_message_94821",
        "sk-testfixture0",
        "private_conversation_94821",
        "private_recipient_94821",
        "private_message_body_94821",
        "private_opportunity_94821",
        "private_expected_label_94821",
        "private_chat_history_94821",
        "private_reply_body_94821",
        "private_error_message_94821",
        "private_profile_name_94821",
        "private_style_prompt_94821",
        "private_guard_94821",
    ):
        assert forbidden not in combined_text
    assert b"SQLite format 3" not in b"\n".join(contents.values())


@pytest.mark.parametrize(
    "bundle_name",
    (
        "../escape.zip",
        "nested/escape.zip",
        "nested\\escape.zip",
        "C:\\temp\\escape.zip",
        "not_a_zip.txt",
        "Uppercase.zip",
    ),
)
def test_create_rejects_paths_outside_diagnostics(
    tmp_path: Path, bundle_name: str
) -> None:
    service = _service(tmp_path)

    with pytest.raises(ValueError):
        service.create(bundle_name)

    assert not list(tmp_path.rglob("*.zip"))


def test_recursive_sensitive_key_detection_rejects_nested_fields() -> None:
    with pytest.raises(DiagnosticBundleSecurityError, match="敏感字段"):
        _assert_no_sensitive_keys(
            {"safe": [{"stillSafe": {"api_key": "not serialized"}}]}
        )


def test_content_scan_fails_closed_without_archive(tmp_path: Path) -> None:
    service = _service(
        tmp_path,
        component_versions={
            "diagnostic_bundle": "sk-testfixture0"
        },
    )

    with pytest.raises(DiagnosticBundleSecurityError, match="内容扫描失败"):
        service.create("blocked_bundle.zip")

    diagnostics = tmp_path / "outputs" / "diagnostics"
    assert not list(diagnostics.glob("*.zip"))
    assert not list(diagnostics.glob("*.tmp"))


def test_enabled_browser_send_gate_is_reported_as_unsafe(tmp_path: Path) -> None:
    service = _service(tmp_path)
    gate_path = (
        tmp_path
        / "apps"
        / "browser_companion_extension"
        / "src"
        / "action_preflight.js"
    )
    gate_path.write_text(
        "const LIVE_SEND_BUILD_ENABLED = true;\n",
        encoding="utf-8",
    )

    result = service.create("unsafe_gate.zip")

    with ZipFile(result.archive_path) as archive:
        locks = json.loads(archive.read("security_locks.json"))
    assert locks["verificationState"] == "unsafe"
    assert locks["messageSendEnabled"] is True
    assert locks["liveExternalWritesEnabled"] is True
    assert locks["browserActionsDryRunOnly"] is False


def test_missing_browser_gate_is_unverified_not_reported_safe(
    tmp_path: Path,
) -> None:
    service = _service(tmp_path)
    gate_path = (
        tmp_path
        / "apps"
        / "browser_companion_extension"
        / "src"
        / "job_action_preflight.js"
    )
    gate_path.unlink()

    result = service.create("missing_gate.zip")

    with ZipFile(result.archive_path) as archive:
        locks = json.loads(archive.read("security_locks.json"))
    assert locks["verificationState"] == "unverified"
    assert locks["applicationSubmitEnabled"] is None
    assert locks["liveExternalWritesEnabled"] is None
    assert locks["browserActionsDryRunOnly"] is None


def test_path_only_service_does_not_create_or_migrate_source_databases(
    tmp_path: Path,
) -> None:
    career_path = tmp_path / "missing_career.sqlite3"
    browser_path = tmp_path / "missing_browser.sqlite3"
    conversation_path = tmp_path / "missing_conversation.sqlite3"
    memory_path = tmp_path / "missing_memory.sqlite3"
    service = DiagnosticBundleService(
        career_path,
        project_root=tmp_path,
        browser_database_path=browser_path,
        config_path=tmp_path / "missing_config.json",
        conversation_database_path=conversation_path,
        memory_database_path=memory_path,
        clock=lambda: FIXED_TIME,
    )

    result = service.create("missing_sources.zip")

    assert result.archive_path.is_file()
    assert not career_path.exists()
    assert not browser_path.exists()
    assert not conversation_path.exists()
    assert not memory_path.exists()
    with ZipFile(result.archive_path) as archive:
        health = json.loads(archive.read("database_health.json"))
    assert {row["state"] for row in health["databases"]} == {"missing"}
