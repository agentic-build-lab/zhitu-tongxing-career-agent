from __future__ import annotations

import asyncio
from hashlib import sha256
import json
from pathlib import Path
import sqlite3

import pytest

from career_agent_mcp import create_mcp_server
from desktop_reply_agent.career_agent_gateway import CareerAgentGateway
from desktop_reply_agent.codex_control import CodexControlService
from desktop_reply_agent.career_models import CandidateProfile, JobOpportunity
from desktop_reply_agent.career_read_only_reader import (
    CareerDatabaseReadOnlyReader,
    ReadOnlyCareerRepository,
)
from desktop_reply_agent.career_store import (
    CAREER_SCHEMA_VERSION,
    CareerRepository,
)


READ_ONLY_TOOL_ARGUMENTS = {
    "applications_get_draft": {"draft_id": "missing"},
    "applications_get_readiness": {"opportunity_id": "missing"},
    "applications_list_drafts": {},
    "artifacts_list": {},
    "candidate_get_profile": {},
    "candidate_get_strategy": {},
    "career_get_database_health": {},
    "career_get_status": {},
    "company_get_candidate_brief": {"opportunity_id": "missing"},
    "company_get_research_plan": {"opportunity_id": "missing"},
    "company_list_evidence": {"opportunity_id": "missing"},
    "interview_lab_get_context": {"session_id": "missing"},
    "interview_lab_get_session": {"session_id": "missing"},
    "interview_lab_list_sessions": {},
    "jobs_get": {"opportunity_id": "missing"},
    "jobs_get_decision_dossier": {"opportunity_id": "missing"},
    "jobs_get_filter_preset": {"preset_id": "missing"},
    "jobs_list": {},
    "jobs_list_filter_presets": {},
    "jobs_query": {},
    "learning_get_brief": {"plan_id": "missing"},
    "learning_get_detail": {
        "plan_id": "missing",
        "kind": "task",
        "entity_id": "missing",
    },
    "learning_list_plans": {},
    "offer_desk_calculate": {"offer_version_id": "missing"},
    "offer_desk_compare": {"offer_version_ids": ["missing"]},
    "offer_desk_get_package": {"offer_id": "missing"},
    "offer_desk_get_version": {"offer_version_id": "missing"},
    "offer_desk_list_packages": {},
    "requirements_get_learning_gaps": {},
    "requirements_get_intelligence_v2": {"opportunity_id": "missing"},
    "requirements_get_market_intelligence_v2": {},
    "requirements_list": {"opportunity_id": "missing"},
    "resume_studio_diff": {
        "from_revision_id": "missing-a",
        "to_revision_id": "missing-b",
    },
    "resume_studio_get_revision": {"revision_id": "missing"},
    "resume_studio_list_documents": {},
    "resume_studio_list_revisions": {"resume_id": "missing"},
    "source_documents_get_context": {"document_id": "missing"},
    "source_documents_list": {"owner_type": "candidate"},
    "work_get": {"work_item_id": "missing"},
    "work_list": {},
    "workflow_get_plan": {"opportunity_id": "missing"},
    "workflow_get_portfolio_plan": {},
}


def _directory_snapshot(root: Path) -> dict[str, tuple[int, str, int]]:
    return {
        path.relative_to(root).as_posix(): (
            path.stat().st_size,
            sha256(path.read_bytes()).hexdigest(),
            path.stat().st_mtime_ns,
        )
        for path in root.rglob("*")
        if path.is_file()
    }


async def _call(server, name: str, arguments: dict | None = None):
    _, structured = await server.call_tool(name, arguments or {})
    if isinstance(structured, dict) and set(structured) == {"result"}:
        return structured["result"]
    return structured


def test_server_and_read_only_tools_do_not_create_a_missing_database(
    tmp_path: Path,
) -> None:
    database_path = tmp_path / "missing" / "career.sqlite3"
    server = create_mcp_server(database_path)

    async def exercise_reads():
        tools = await server.list_tools()
        read_only_names = {
            tool.name
            for tool in tools
            if tool.annotations is not None and tool.annotations.readOnlyHint
        }
        assert read_only_names == set(READ_ONLY_TOOL_ARGUMENTS)
        status = await _call(server, "career_get_status")
        health = await _call(server, "career_get_database_health")
        controlled_errors: list[str] = []
        for name, arguments in READ_ONLY_TOOL_ARGUMENTS.items():
            if name in {"career_get_status", "career_get_database_health"}:
                continue
            with pytest.raises(Exception, match="not_initialized") as exc_info:
                await _call(server, name, arguments)
            controlled_errors.append(str(exc_info.value))
            assert not database_path.exists()
            assert not database_path.parent.exists()
        return status, health, controlled_errors

    status, health, controlled_errors = asyncio.run(exercise_reads())

    assert not database_path.exists()
    assert not database_path.parent.exists()
    assert status["status"] == "not_initialized"
    assert status["ready"] is False
    assert health["state"] == "not_initialized"
    assert health["initialized"] is False
    assert health["readOnly"] is True
    serialized = json.dumps(
        {"status": status, "health": health},
        ensure_ascii=False,
    )
    assert str(tmp_path) not in serialized
    assert "databasePath" not in serialized
    assert all(str(database_path) not in error for error in controlled_errors)


def test_old_schema_is_reported_without_migration_or_backup(tmp_path: Path) -> None:
    database_path = tmp_path / "career.sqlite3"
    with sqlite3.connect(database_path) as connection:
        connection.execute("CREATE TABLE legacy_sentinel(value TEXT NOT NULL)")
        connection.execute("INSERT INTO legacy_sentinel VALUES ('preserve-me')")
        connection.execute(f"PRAGMA user_version = {CAREER_SCHEMA_VERSION - 1}")
    original_bytes = database_path.read_bytes()
    server = create_mcp_server(database_path)

    async def exercise_reads():
        await server.list_tools()
        status = await _call(server, "career_get_status")
        health = await _call(server, "career_get_database_health")
        with pytest.raises(Exception, match="upgrade_required") as exc_info:
            await _call(server, "jobs_list")
        return status, health, str(exc_info.value)

    status, health, controlled_error = asyncio.run(exercise_reads())

    assert database_path.read_bytes() == original_bytes
    assert not (tmp_path / "backups").exists()
    with sqlite3.connect(database_path) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == (
            CAREER_SCHEMA_VERSION - 1
        )
        assert connection.execute(
            "SELECT value FROM legacy_sentinel"
        ).fetchone()[0] == "preserve-me"
    assert status["status"] == "upgrade_required"
    assert status["database"]["upgradeRequired"] is True
    assert health["state"] == "upgrade_required"
    assert str(database_path) not in controlled_error
    serialized = json.dumps(
        {"status": status, "health": health},
        ensure_ascii=False,
    )
    assert str(tmp_path) not in serialized
    assert "databasePath" not in serialized


def test_read_only_repository_uses_mode_ro_and_query_only(tmp_path: Path) -> None:
    database_path = tmp_path / "career.sqlite3"
    writer = CareerRepository(database_path)
    writer.save_profile(CandidateProfile(target_roles=["AI engineer"]))
    live_writer = sqlite3.connect(database_path)
    try:
        live_writer.execute("PRAGMA wal_autocheckpoint = 0")
        live_writer.execute("BEGIN IMMEDIATE")
        live_writer.rollback()
        assert database_path.with_name(f"{database_path.name}-wal").is_file()
        assert database_path.with_name(f"{database_path.name}-shm").is_file()

        reader = CareerDatabaseReadOnlyReader(database_path)
        assert reader.database_health()["state"] == "ready"
        repository = ReadOnlyCareerRepository(database_path)
        assert repository.load_profile().target_roles == ["AI engineer"]

        with repository._connection() as connection:
            assert connection.execute("PRAGMA query_only").fetchone()[0] == 1
            with pytest.raises(sqlite3.OperationalError, match="readonly"):
                connection.execute(
                    "INSERT INTO candidate_profiles"
                    "(profile_id, payload_json, updated_at) VALUES ('x', '{}', 'x')"
                )
    finally:
        live_writer.close()


def test_ready_database_all_read_tools_preserve_every_sibling_file(
    tmp_path: Path,
) -> None:
    database_path = tmp_path / "career.sqlite3"
    repository = CareerRepository(database_path)
    repository.save_profile(
        CandidateProfile(
            target_roles=["AI engineer"],
            preferred_cities=["北京"],
        )
    )
    control = CodexControlService(repository)
    control.enqueue(
        work_type="skill_gap_analysis",
        input_payload={"scope": "read-only-contract"},
        actor="user",
    )
    claimed = control.claim_next(actor="codex", lease_minutes=1)
    assert claimed is not None
    with sqlite3.connect(database_path) as connection:
        connection.execute(
            """
            UPDATE codex_work_items
            SET lease_expires_at = '2000-01-01T00:00:00+00:00'
            WHERE status = 'claimed'
            """
        )
        connection.commit()
        connection.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchall()
        assert connection.execute("PRAGMA journal_mode = DELETE").fetchone()[0] == (
            "delete"
        )

    # A writable gateway status used to load this corrupt sibling policy and
    # could trigger backup recovery.  The MCP read-only status must never open it.
    (tmp_path / "hr_automation_policy.json").write_text(
        "{corrupt-primary",
        encoding="utf-8",
    )
    (tmp_path / "hr_automation_policy.json.bak").write_text(
        "{corrupt-backup",
        encoding="utf-8",
    )
    assert not (tmp_path / "hr_recruitment.sqlite3").exists()
    server = create_mcp_server(database_path)
    before = _directory_snapshot(tmp_path)

    async def exercise_all_reads() -> None:
        tools = await server.list_tools()
        read_only_names = {
            tool.name
            for tool in tools
            if tool.annotations is not None and tool.annotations.readOnlyHint
        }
        assert read_only_names == set(READ_ONLY_TOOL_ARGUMENTS)
        for name, arguments in READ_ONLY_TOOL_ARGUMENTS.items():
            try:
                await _call(server, name, arguments)
            except Exception:
                # Missing fixture entities may fail closed; mutations may not.
                pass

    asyncio.run(exercise_all_reads())
    after = _directory_snapshot(tmp_path)

    assert after == before
    assert not (tmp_path / "hr_recruitment.sqlite3").exists()


def test_live_wal_reads_latest_commit_without_touching_source_files(
    tmp_path: Path,
) -> None:
    database_path = tmp_path / "career.sqlite3"
    CareerRepository(database_path)
    writer = sqlite3.connect(database_path)
    try:
        assert writer.execute("PRAGMA journal_mode = WAL").fetchone()[0] == "wal"
        writer.execute("PRAGMA wal_autocheckpoint = 0")
        opportunity = JobOpportunity(
            opportunity_id="job_live_wal",
            company_name="Live WAL Co",
            job_title="AI Engineer",
            city="北京",
            source_url="https://example.com/jobs/live-wal",
            jd_text="负责 AI Agent 工程、测试和本地安全边界。" * 8,
        )
        opportunity.validate()
        writer.execute(
            """
            INSERT INTO job_opportunities(
                opportunity_id, company_name, job_title, status,
                payload_json, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                opportunity.opportunity_id,
                opportunity.company_name,
                opportunity.job_title,
                opportunity.status.value,
                json.dumps(opportunity.to_dict(), ensure_ascii=False),
                opportunity.created_at,
                opportunity.updated_at,
            ),
        )
        writer.commit()
        assert writer.execute(
            "SELECT COUNT(*) FROM job_opportunities"
        ).fetchone()[0] == 1
        assert database_path.with_name(f"{database_path.name}-wal").is_file()
        assert database_path.with_name(f"{database_path.name}-shm").is_file()

        server = create_mcp_server(database_path)
        before = _directory_snapshot(tmp_path)

        async def read_latest_commit():
            status = await _call(server, "career_get_status")
            jobs = await _call(server, "jobs_list")
            return status, jobs

        status, jobs = asyncio.run(read_latest_commit())
        after = _directory_snapshot(tmp_path)

        assert status["status"] == "ready"
        assert status["jobCount"] == 1
        assert [item["opportunityId"] for item in jobs] == ["job_live_wal"]
        assert after == before
    finally:
        writer.close()


def test_clean_wal_main_without_sidecars_is_ready_without_creating_them(
    tmp_path: Path,
) -> None:
    database_path = tmp_path / "career.sqlite3"
    repository = CareerRepository(database_path)
    repository.save_profile(CandidateProfile(target_roles=["Clean WAL Role"]))
    with sqlite3.connect(database_path) as connection:
        connection.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchall()
        assert connection.execute("PRAGMA journal_mode = DELETE").fetchone()[0] == (
            "delete"
        )
    header_payload = bytearray(database_path.read_bytes())
    header_payload[18] = 2
    header_payload[19] = 2
    database_path.write_bytes(header_payload)
    assert database_path.read_bytes()[18] == 2
    assert not database_path.with_name(f"{database_path.name}-wal").exists()
    assert not database_path.with_name(f"{database_path.name}-shm").exists()
    before = _directory_snapshot(tmp_path)

    reader = CareerDatabaseReadOnlyReader(database_path)
    health = reader.database_health()
    status = reader.status()

    assert health["state"] == "ready"
    assert status["status"] == "ready"
    assert ReadOnlyCareerRepository(database_path).load_profile().target_roles == [
        "Clean WAL Role"
    ]
    assert _directory_snapshot(tmp_path) == before


def test_existing_wal_without_shm_fails_before_sqlite_connect(tmp_path: Path) -> None:
    database_path = tmp_path / "career.sqlite3"
    with sqlite3.connect(database_path) as connection:
        connection.execute("CREATE TABLE sentinel(value TEXT NOT NULL)")
    database_path.with_name(f"{database_path.name}-wal").write_bytes(b"pending-wal")
    assert not database_path.with_name(f"{database_path.name}-shm").exists()
    before = _directory_snapshot(tmp_path)

    health = CareerDatabaseReadOnlyReader(database_path).database_health()

    assert health["state"] == "unavailable"
    assert _directory_snapshot(tmp_path) == before


def test_local_write_tool_initializes_the_normal_gateway_lazily(
    tmp_path: Path,
) -> None:
    database_path = tmp_path / "nested" / "career.sqlite3"
    server = create_mcp_server(database_path)
    assert not database_path.exists()

    created = asyncio.run(
        _call(
            server,
            "work_enqueue",
            {
                "work_type": "skill_gap_analysis",
                "input_payload": {"focus": "temporary test database"},
            },
        )
    )

    assert created["created"] is True
    assert database_path.is_file()
    with sqlite3.connect(database_path) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == (
            CAREER_SCHEMA_VERSION
        )
    status = asyncio.run(_call(server, "career_get_status"))
    assert status["status"] == "ready"
    assert status["workItemCount"] == 1


def test_injected_gateway_remains_the_authoritative_test_boundary(
    tmp_path: Path,
) -> None:
    database_path = tmp_path / "must_not_exist.sqlite3"

    class InjectedGateway:
        calls = 0

        def status(self) -> dict[str, object]:
            self.calls += 1
            return {"service": "injected", "liveExternalWritesEnabled": False}

    injected = InjectedGateway()
    server = create_mcp_server(database_path, gateway=injected)  # type: ignore[arg-type]

    status = asyncio.run(_call(server, "career_get_status"))

    assert status["service"] == "injected"
    assert injected.calls == 1
    assert not database_path.exists()


def test_writable_gateway_health_projection_hides_database_path(
    tmp_path: Path,
) -> None:
    database_path = tmp_path / "career.sqlite3"
    gateway = CareerAgentGateway(database_path)
    health = gateway.database_health()

    assert health["state"] == "ready"
    assert health["readOnly"] is False
    serialized = json.dumps(health, ensure_ascii=False)
    assert str(tmp_path) not in serialized
    assert "databasePath" not in serialized
    assert "path" not in health
    assert "quickCheck" not in health

    def fail_with_private_detail() -> dict[str, object]:
        raise RuntimeError(f"private database failure at {database_path}")

    gateway.repository.integrity_report = fail_with_private_detail  # type: ignore[method-assign]
    unavailable = gateway.database_health()
    unavailable_serialized = json.dumps(unavailable, ensure_ascii=False)
    assert unavailable["state"] == "unavailable"
    assert unavailable["healthy"] is False
    assert str(database_path) not in unavailable_serialized
    assert "private database failure" not in unavailable_serialized
