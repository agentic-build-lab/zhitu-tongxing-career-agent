from __future__ import annotations

from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import sqlite3

import pytest

from candidate_platform_plugins import (
    BOSS_OWNER_VERIFIED_CONFIRMATION,
    BOSS_REOPEN_CONFIRMATION,
    EXECUTION_APPROVAL_SCHEMA_VERSION,
    PlatformAccessControlStore,
    PlatformExecutionApprovalStore,
)

from desktop_reply_agent.candidate_automation_status_reader import (
    CandidateAutomationStatusReader,
)
from desktop_reply_agent.candidate_automation_store import (
    CANDIDATE_AUTOMATION_SCHEMA_VERSION,
    CandidateAutomationStore,
)
from desktop_reply_agent.sqlite_read_only_connection import (
    open_sqlite_read_only,
    verify_sqlite_read_only_snapshot,
)


def _directory_fingerprint(directory: Path) -> dict[str, tuple[int, int, str]]:
    if not directory.exists():
        return {}
    return {
        path.relative_to(directory).as_posix(): (
            0 if path.name.endswith("-shm") else path.stat().st_size,
            0 if path.name.endswith("-shm") else path.stat().st_mtime_ns,
            (
                "sqlite_shm_runtime_locks"
                if path.name.endswith("-shm")
                else sha256(path.read_bytes()).hexdigest()
            ),
        )
        for path in sorted(directory.rglob("*"))
        if path.is_file()
    }


def _reader(directory: Path) -> CandidateAutomationStatusReader:
    return CandidateAutomationStatusReader(
        directory / "candidate_automation.sqlite3",
        execution_approval_database_path=(
            directory / "candidate_execution_approvals.sqlite3"
        ),
    )


def test_missing_status_is_not_initialized_without_creating_parent(
    tmp_path: Path,
) -> None:
    directory = tmp_path / "missing" / "nested"

    payload = _reader(directory).status()

    assert payload["database"]["state"] == "not_initialized"
    assert payload["executionApprovalDatabase"]["state"] == "not_initialized"
    assert payload["externalWriteInterlock"][
        "globalExternalWritesEnabled"
    ] is False
    assert payload["runtime"]["paused"] is True
    assert not directory.exists()


def test_old_schemas_require_upgrade_without_migration_or_backup(
    tmp_path: Path,
) -> None:
    directory = tmp_path / "old"
    directory.mkdir()
    automation_path = directory / "candidate_automation.sqlite3"
    approval_path = directory / "candidate_execution_approvals.sqlite3"
    for path in (automation_path, approval_path):
        with sqlite3.connect(path) as connection:
            connection.execute(
                "CREATE TABLE preserved_evidence(value TEXT NOT NULL)"
            )
            connection.execute(
                "INSERT INTO preserved_evidence VALUES ('keep')"
            )
            connection.execute("PRAGMA user_version = 0")
    before = _directory_fingerprint(directory)

    payload = _reader(directory).status()

    assert payload["database"]["state"] == "upgrade_required"
    assert payload["executionApprovalDatabase"]["state"] == "upgrade_required"
    assert payload["database"]["schemaVersion"] == 0
    assert payload["executionApprovalDatabase"]["schemaVersion"] == 0
    assert _directory_fingerprint(directory) == before
    with sqlite3.connect(automation_path) as connection:
        assert connection.execute(
            "SELECT value FROM preserved_evidence"
        ).fetchone()[0] == "keep"


def test_current_status_redacts_paths_errors_and_does_not_clear_lease(
    tmp_path: Path,
) -> None:
    directory = tmp_path / "current"
    automation_path = directory / "candidate_automation.sqlite3"
    approval_path = directory / "candidate_execution_approvals.sqlite3"
    store = CandidateAutomationStore(automation_path)
    PlatformExecutionApprovalStore(approval_path)
    settings = store.load_settings()
    settings["resumePath"] = str(tmp_path / "private" / "resume.pdf")
    store.save_settings(settings)
    work, created = store.enqueue(
        opportunity_id="job_status",
        campaign_id="campaign_status",
        dedupe_key="a" * 64,
        priority=100,
    )
    assert created is True
    expired_at = (
        datetime.now(timezone.utc) - timedelta(minutes=5)
    ).isoformat()
    connection = sqlite3.connect(automation_path)
    try:
        connection.execute(
            """
            UPDATE candidate_automation_runtime
            SET owner_id = 'private_owner', owner_lease_expires_at = ?,
                last_error = ?
            WHERE runtime_id = 'candidate_automation'
            """,
            (
                expired_at,
                f"Traceback: failed at {tmp_path / 'private' / 'worker.py'}",
            ),
        )
        connection.execute(
            """
            UPDATE candidate_automation_work_items
            SET outcome = ?, last_error = ?, request_path = ?, result_path = ?
            WHERE work_item_id = ?
            """,
            (
                f"private outcome from {tmp_path}",
                f"external exception at {tmp_path}",
                str(tmp_path / "private" / "request.json"),
                str(tmp_path / "private" / "result.json"),
                work.work_item_id,
            ),
        )
        connection.commit()
    finally:
        connection.close()
    before = _directory_fingerprint(directory)

    payload = _reader(directory).status()

    assert payload["database"]["state"] == "ready"
    assert payload["database"]["integrityVerified"] is True
    assert payload["runtime"]["ownerActive"] is False
    assert payload["runtime"]["ownerLeaseExpired"] is True
    assert payload["runtime"]["errorPresent"] is True
    assert payload["workItems"][0]["outcomePresent"] is True
    assert payload["settings"]["resumeConfigured"] is True
    serialized = json.dumps(payload, ensure_ascii=False)
    for forbidden in (
        str(tmp_path),
        "Traceback",
        "external exception",
        "private outcome",
        "databasePath",
        "quickCheck",
        "private_owner",
    ):
        assert forbidden not in serialized
    assert _directory_fingerprint(directory) == before
    with sqlite3.connect(automation_path) as connection:
        row = connection.execute(
            "SELECT owner_id, owner_lease_expires_at "
            "FROM candidate_automation_runtime"
        ).fetchone()
    assert row == ("private_owner", expired_at)


def test_status_projects_platform_safety_lease_ledger_without_mutation(
    tmp_path: Path,
) -> None:
    directory = tmp_path / "platform_access"
    automation_path = directory / "candidate_automation.sqlite3"
    approval_path = directory / "candidate_execution_approvals.sqlite3"
    CandidateAutomationStore(automation_path)
    PlatformExecutionApprovalStore(approval_path)
    access = PlatformAccessControlStore(approval_path)
    access.mark_owner_verified(
        confirmation=BOSS_OWNER_VERIFIED_CONFIRMATION,
        note="status reader test",
    )
    access.reopen_after_owner_verification(
        confirmation=BOSS_REOPEN_CONFIRMATION,
        note="status reader test reopen",
    )
    grant = access.reserve_access(
        entry_point="test:status_reader",
        operation_kind="read",
        owner_id="test",
    )
    access.mark_started(grant)
    access.finish_access(
        grant,
        status="completed",
        result_category="read_completed",
    )
    before = _directory_fingerprint(directory)

    payload = _reader(directory).status()

    assert payload["platformAccess"]["state"] == "ready"
    assert payload["platformAccess"]["safety"]["state"] == "ready"
    assert payload["platformAccess"]["lease"]["active"] is False
    assert payload["platformAccess"]["last24Hours"]["startedCount"] == 1
    assert payload["platformAccess"]["recentAccesses"][0]["status"] == (
        "completed"
    )
    assert _directory_fingerprint(directory) == before


def test_newer_schemas_are_incompatible_and_remain_unchanged(
    tmp_path: Path,
) -> None:
    directory = tmp_path / "newer"
    automation_path = directory / "candidate_automation.sqlite3"
    approval_path = directory / "candidate_execution_approvals.sqlite3"
    CandidateAutomationStore(automation_path)
    PlatformExecutionApprovalStore(approval_path)
    connection = sqlite3.connect(automation_path)
    try:
        connection.execute(
            f"PRAGMA user_version = {CANDIDATE_AUTOMATION_SCHEMA_VERSION + 1}"
        )
        connection.commit()
    finally:
        connection.close()
    connection = sqlite3.connect(approval_path)
    try:
        connection.execute(
            f"PRAGMA user_version = {EXECUTION_APPROVAL_SCHEMA_VERSION + 1}"
        )
        connection.commit()
    finally:
        connection.close()
    before = _directory_fingerprint(directory)

    payload = _reader(directory).status()

    assert payload["database"]["state"] == "incompatible_schema"
    assert payload["executionApprovalDatabase"]["state"] == "incompatible_schema"
    assert payload["externalWriteInterlock"][
        "globalExternalWritesEnabled"
    ] is False
    assert _directory_fingerprint(directory) == before


def test_clean_wal_mode_databases_without_sidecars_are_ready_and_unchanged(
    tmp_path: Path,
) -> None:
    source_directory = tmp_path / "clean_wal_source"
    source_automation = source_directory / "candidate_automation.sqlite3"
    source_approval = source_directory / "candidate_execution_approvals.sqlite3"
    CandidateAutomationStore(source_automation)
    PlatformExecutionApprovalStore(source_approval)
    for source_path in (source_automation, source_approval):
        connection = sqlite3.connect(source_path)
        try:
            assert connection.execute(
                "PRAGMA wal_checkpoint(TRUNCATE)"
            ).fetchone()[0] == 0
        finally:
            connection.close()
    directory = tmp_path / "clean_wal"
    directory.mkdir()
    for source_path in (source_automation, source_approval):
        target = directory / source_path.name
        shutil.copyfile(source_path, target)
        with target.open("rb") as stream:
            header = stream.read(20)
        assert header[18:20] == b"\x02\x02"
        assert not target.with_name(f"{target.name}-wal").exists()
        assert not target.with_name(f"{target.name}-shm").exists()
    before = _directory_fingerprint(directory)

    payload = _reader(directory).status()

    assert payload["database"]["state"] == "ready"
    assert payload["executionApprovalDatabase"]["state"] == "ready"
    assert _directory_fingerprint(directory) == before


@pytest.mark.parametrize("mutation", ["main_mtime", "wal_appeared"])
def test_immutable_snapshot_rejects_main_or_wal_race(
    tmp_path: Path,
    mutation: str,
) -> None:
    source_path = tmp_path / "race_source.sqlite3"
    CandidateAutomationStore(source_path)
    writer = sqlite3.connect(source_path)
    try:
        assert writer.execute(
            "PRAGMA wal_checkpoint(TRUNCATE)"
        ).fetchone()[0] == 0
    finally:
        writer.close()
    database_path = tmp_path / "race.sqlite3"
    shutil.copyfile(source_path, database_path)
    connection, snapshot = open_sqlite_read_only(database_path)
    try:
        assert snapshot.used_immutable is True
        assert connection.execute("PRAGMA user_version").fetchone()[0] == (
            CANDIDATE_AUTOMATION_SCHEMA_VERSION
        )
        if mutation == "main_mtime":
            stat = database_path.stat()
            os.utime(
                database_path,
                ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000_000),
            )
        else:
            database_path.with_name(
                f"{database_path.name}-wal"
            ).write_bytes(b"writer appeared")
        with pytest.raises(
            sqlite3.OperationalError,
            match="database changed during immutable read",
        ):
            verify_sqlite_read_only_snapshot(
                database_path,
                snapshot=snapshot,
            )
    finally:
        connection.close()


def test_corrupt_databases_return_controlled_path_free_status(
    tmp_path: Path,
) -> None:
    directory = tmp_path / "corrupt"
    directory.mkdir()
    raw_failure = f"Traceback at {tmp_path / 'private' / 'database.py'}"
    for name in (
        "candidate_automation.sqlite3",
        "candidate_execution_approvals.sqlite3",
    ):
        (directory / name).write_text(raw_failure, encoding="utf-8")
    before = _directory_fingerprint(directory)

    payload = _reader(directory).status()

    assert payload["database"]["state"] == "unavailable"
    assert payload["executionApprovalDatabase"]["state"] == "unavailable"
    serialized = json.dumps(payload, ensure_ascii=False)
    assert str(tmp_path) not in serialized
    assert "Traceback" not in serialized
    assert _directory_fingerprint(directory) == before


def test_wal_without_existing_shm_fails_closed_without_creating_sidecar(
    tmp_path: Path,
) -> None:
    source_directory = tmp_path / "wal_without_shm_source"
    CandidateAutomationStore(
        source_directory / "candidate_automation.sqlite3"
    )
    PlatformExecutionApprovalStore(
        source_directory / "candidate_execution_approvals.sqlite3"
    )
    directory = tmp_path / "wal_without_shm"
    directory.mkdir()
    automation_path = directory / "candidate_automation.sqlite3"
    approval_path = directory / "candidate_execution_approvals.sqlite3"
    for path in (automation_path, approval_path):
        shutil.copyfile(source_directory / path.name, path)
        path.with_name(f"{path.name}-wal").write_bytes(b"unavailable wal")
    before = _directory_fingerprint(directory)

    payload = _reader(directory).status()

    assert payload["database"]["state"] == "unavailable"
    assert payload["executionApprovalDatabase"]["state"] == "unavailable"
    assert _directory_fingerprint(directory) == before
    assert not automation_path.with_name(
        f"{automation_path.name}-shm"
    ).exists()
    assert not approval_path.with_name(
        f"{approval_path.name}-shm"
    ).exists()


def test_readers_see_committed_uncheckpointed_wal_without_mutation(
    tmp_path: Path,
) -> None:
    directory = tmp_path / "wal"
    automation_path = directory / "candidate_automation.sqlite3"
    approval_path = directory / "candidate_execution_approvals.sqlite3"
    CandidateAutomationStore(automation_path)
    PlatformExecutionApprovalStore(approval_path)
    now = datetime.now(timezone.utc)
    expires_at = (now + timedelta(hours=4)).isoformat()
    automation_writer = sqlite3.connect(automation_path)
    approval_writer = sqlite3.connect(approval_path)
    try:
        automation_writer.execute("PRAGMA wal_autocheckpoint = 0")
        approval_writer.execute("PRAGMA wal_autocheckpoint = 0")
        automation_writer.execute(
            "UPDATE candidate_automation_runtime SET enabled = 1, paused = 0 "
            "WHERE runtime_id = 'candidate_automation'"
        )
        automation_writer.execute(
            """
            INSERT INTO candidate_automation_work_items(
                work_item_id, opportunity_id, campaign_id, dedupe_key,
                status, stage, priority, created_at, updated_at
            ) VALUES (
                'wal_work', 'wal_job', 'wal_campaign', ?,
                'pending', 'queued', 100, ?, ?
            )
            """,
            ("w" * 64, now.isoformat(), now.isoformat()),
        )
        automation_writer.commit()
        approval_writer.execute(
            "UPDATE execution_controls SET global_external_writes_enabled = 1 "
            "WHERE control_id = 'candidate_external_writes'"
        )
        approval_writer.execute(
            """
            INSERT INTO application_automation_campaigns(
                campaign_id, plugin_name, allowed_domain,
                job_title_terms_json, expires_at, max_applications,
                max_hr_messages, status, created_at, updated_at
            ) VALUES (
                'wal_campaign', 'boss_jobs_candidate', 'zhipin.com',
                '["AI"]', ?, 2, 1, 'active', ?, ?
            )
            """,
            (expires_at, now.isoformat(), now.isoformat()),
        )
        approval_writer.commit()
        assert automation_path.with_name(
            f"{automation_path.name}-wal"
        ).is_file()
        assert approval_path.with_name(f"{approval_path.name}-wal").is_file()
        before = _directory_fingerprint(directory)

        payload = _reader(directory).status()

        assert payload["runtime"]["enabled"] is True
        assert payload["runtime"]["paused"] is False
        assert payload["runtime"]["workCounts"]["pending"] == 1
        assert payload["workItems"][0]["workItemId"] == "wal_work"
        assert payload["externalWriteInterlock"][
            "globalExternalWritesEnabled"
        ] is True
        assert payload["automationCampaigns"][0]["campaignId"] == "wal_campaign"
        assert _directory_fingerprint(directory) == before
    finally:
        automation_writer.close()
        approval_writer.close()


def test_runtime_status_is_read_only_and_writer_initialization_recovers_owner(
    tmp_path: Path,
) -> None:
    database_path = tmp_path / "candidate_automation.sqlite3"
    store = CandidateAutomationStore(database_path)
    expired_at = (
        datetime.now(timezone.utc) - timedelta(minutes=1)
    ).isoformat()
    with sqlite3.connect(database_path) as connection:
        connection.execute(
            """
            UPDATE candidate_automation_runtime
            SET owner_id = 'expired_owner', owner_lease_expires_at = ?
            """,
            (expired_at,),
        )

    status = store.runtime_status()

    assert status["ownerId"] == "expired_owner"
    assert "databasePath" not in status
    with sqlite3.connect(database_path) as connection:
        assert connection.execute(
            "SELECT owner_id FROM candidate_automation_runtime"
        ).fetchone()[0] == "expired_owner"

    CandidateAutomationStore(database_path)

    with sqlite3.connect(database_path) as connection:
        assert connection.execute(
            "SELECT owner_id FROM candidate_automation_runtime"
        ).fetchone()[0] == ""
