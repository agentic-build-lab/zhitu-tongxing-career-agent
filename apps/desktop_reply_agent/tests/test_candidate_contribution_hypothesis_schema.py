from __future__ import annotations

from pathlib import Path
import sqlite3

import pytest

from desktop_reply_agent.candidate_contribution_hypothesis_schema import (
    CANDIDATE_CONTRIBUTION_HYPOTHESIS_MIGRATION_NAME,
    apply_candidate_contribution_hypothesis_schema_v17,
    rollback_candidate_contribution_hypothesis_schema_v17,
)


EXPECTED_TABLES = {
    "candidate_contribution_hypotheses",
    "candidate_contribution_hypothesis_scopes",
    "candidate_hypothesis_learning_tasks",
    "candidate_contribution_hypothesis_events",
}


def test_formal_v17_is_idempotent_recorded_and_explicitly_reversible(
    tmp_path: Path,
) -> None:
    connection = sqlite3.connect(tmp_path / "formal.sqlite3")
    try:
        connection.execute(
            """
            CREATE TABLE schema_migrations(
                version INTEGER PRIMARY KEY,
                migration_name TEXT NOT NULL,
                applied_at TEXT NOT NULL
            )
            """
        )
        connection.execute("PRAGMA user_version = 16")
        apply_candidate_contribution_hypothesis_schema_v17(connection)
        apply_candidate_contribution_hypothesis_schema_v17(connection)

        assert connection.execute("PRAGMA user_version").fetchone()[0] == 17
        assert connection.execute(
            "SELECT migration_name FROM schema_migrations WHERE version = 17"
        ).fetchone() == (CANDIDATE_CONTRIBUTION_HYPOTHESIS_MIGRATION_NAME,)
        tables = {
            str(row[0])
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        assert EXPECTED_TABLES <= tables

        with pytest.raises(PermissionError, match="discards hypotheses"):
            rollback_candidate_contribution_hypothesis_schema_v17(connection)
        rollback_candidate_contribution_hypothesis_schema_v17(
            connection,
            allow_data_loss=True,
        )
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 16
        assert connection.execute(
            "SELECT 1 FROM schema_migrations WHERE version = 17"
        ).fetchone() is None
    finally:
        connection.close()


def test_formal_v17_rejects_newer_database(tmp_path: Path) -> None:
    connection = sqlite3.connect(tmp_path / "newer.sqlite3")
    try:
        connection.execute("PRAGMA user_version = 18")
        with pytest.raises(RuntimeError, match="newer"):
            apply_candidate_contribution_hypothesis_schema_v17(connection)
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 18
    finally:
        connection.close()
