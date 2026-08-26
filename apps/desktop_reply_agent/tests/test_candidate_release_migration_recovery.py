from __future__ import annotations

import sqlite3

import pytest

from desktop_reply_agent.candidate_communication_schema import (
    rollback_candidate_communication_schema_v19,
)
from desktop_reply_agent.candidate_interview_schedule_schema import (
    rollback_candidate_interview_schedule_schema_v20,
)
from desktop_reply_agent.candidate_platform_capability_schema import (
    rollback_candidate_platform_capability_schema_v21,
)
from desktop_reply_agent.candidate_release_fixture import (
    CandidateReleaseFixtureBuilder,
    candidate_release_business_summary,
)
from desktop_reply_agent.career_store import CAREER_SCHEMA_VERSION, CareerRepository


def _table_count(database_path, table_name: str) -> int:
    with sqlite3.connect(database_path) as connection:
        return int(
            connection.execute(f"SELECT COUNT(*) FROM {table_name}").fetchone()[0]
        )


def test_v21_backup_and_authorized_rollback_chain_preserve_base_data(tmp_path) -> None:
    database_path = tmp_path / "release.sqlite3"
    manifest = CandidateReleaseFixtureBuilder(database_path).build()
    repository = CareerRepository(database_path)
    source_summary = candidate_release_business_summary(database_path)

    recovery_path = tmp_path / "recovery_snapshot.sqlite3"
    rollback_path = tmp_path / "rollback_probe.sqlite3"
    recovery = repository.create_backup(recovery_path)
    repository.create_backup(rollback_path)

    assert recovery["schemaVersion"] == CAREER_SCHEMA_VERSION
    assert len(str(recovery["sha256"])) == 64
    assert _table_count(recovery_path, "job_opportunities") == manifest.opportunity_count
    assert _table_count(recovery_path, "source_documents") == manifest.document_count
    assert _table_count(recovery_path, "candidate_interview_events") == manifest.interview_count
    recovery_summary = candidate_release_business_summary(recovery_path)
    assert recovery_summary.to_dict() == source_summary.to_dict()
    assert recovery_summary.deterministic_fingerprint == (
        manifest.business_summary_fingerprint
    )

    with sqlite3.connect(rollback_path) as connection:
        rollback_candidate_platform_capability_schema_v21(
            connection,
            allow_data_loss=True,
            authorization_phrase="ROLLBACK_CANDIDATE_PLATFORM_CAPABILITY_V21_TO_V20",
        )
        rollback_candidate_interview_schedule_schema_v20(
            connection,
            allow_data_loss=True,
        )
        rollback_candidate_communication_schema_v19(
            connection,
            allow_data_loss=True,
        )
        assert int(connection.execute("PRAGMA user_version").fetchone()[0]) == 18
        assert int(
            connection.execute("SELECT COUNT(*) FROM job_opportunities").fetchone()[0]
        ) == manifest.opportunity_count
        assert int(
            connection.execute("SELECT COUNT(*) FROM source_documents").fetchone()[0]
        ) == manifest.document_count

    remigrated = CareerRepository(rollback_path)
    report = remigrated.integrity_report()
    assert report["healthy"] is True
    assert report["schemaVersion"] == CAREER_SCHEMA_VERSION
    assert len(remigrated.list_opportunities()) == manifest.opportunity_count
    assert _table_count(rollback_path, "source_documents") == manifest.document_count

    # The untouched recovery snapshot still carries the schedule state that the
    # explicitly destructive rollback probe was allowed to discard.
    assert _table_count(recovery_path, "candidate_interview_events") == 12


def test_v21_rollback_refuses_implicit_data_loss(tmp_path) -> None:
    database_path = tmp_path / "release.sqlite3"
    CandidateReleaseFixtureBuilder(database_path).build()

    with sqlite3.connect(database_path) as connection:
        with pytest.raises(PermissionError, match="ROLLBACK_CANDIDATE"):
            rollback_candidate_platform_capability_schema_v21(connection)

    assert CareerRepository(database_path).integrity_report()["healthy"] is True
