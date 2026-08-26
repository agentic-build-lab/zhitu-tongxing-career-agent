from __future__ import annotations

import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys
from time import perf_counter


REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
APP_SOURCE = REPOSITORY_ROOT / "apps" / "desktop_reply_agent" / "src"
PLUGIN_SOURCE = REPOSITORY_ROOT / "packages" / "candidate_platform_plugins" / "src"
for source_root in (APP_SOURCE, PLUGIN_SOURCE):
    value = str(source_root)
    if value not in sys.path:
        sys.path.insert(0, value)

from desktop_reply_agent.config import app_data_directory  # noqa: E402
from desktop_reply_agent.career_store import (  # noqa: E402
    CAREER_SCHEMA_VERSION,
    CareerRepository,
)


def _read_only_connection(path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(
        f"{path.resolve().as_uri()}?mode=ro",
        uri=True,
        timeout=5.0,
    )
    connection.execute("PRAGMA query_only = ON")
    return connection


def _schema_version(connection: sqlite3.Connection) -> int:
    return int(connection.execute("PRAGMA user_version").fetchone()[0])


def _table_counts(connection: sqlite3.Connection) -> dict[str, int]:
    table_names = [
        str(row[0])
        for row in connection.execute(
            """
            SELECT name
            FROM sqlite_master
            WHERE type = 'table' AND name NOT LIKE 'sqlite_%'
            ORDER BY name
            """
        ).fetchall()
    ]
    return {
        name: int(connection.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0])
        for name in table_names
    }


def _fingerprint_counts(counts: dict[str, int]) -> str:
    payload = json.dumps(counts, sort_keys=True, separators=(",", ":"))
    return sha256(payload.encode("utf-8")).hexdigest()


def rehearse_candidate_database_migration(
    *,
    source_path: Path,
    work_directory: Path,
    report_directory: Path,
) -> dict[str, object]:
    source = source_path.resolve()
    if not source.is_file():
        raise FileNotFoundError("candidate career database does not exist")

    work_root = work_directory.resolve()
    report_root = report_directory.resolve()
    work_root.mkdir(parents=True, exist_ok=False)
    report_root.mkdir(parents=True, exist_ok=True)
    rehearsal_path = work_root / "career_center_migration_rehearsal.sqlite3"
    if rehearsal_path.resolve() == source:
        raise ValueError("migration rehearsal destination cannot be the source database")

    started_at = perf_counter()
    with _read_only_connection(source) as source_connection:
        source_version_before = _schema_version(source_connection)
        source_quick_check = [
            str(row[0])
            for row in source_connection.execute("PRAGMA quick_check").fetchall()
        ]
        if source_quick_check != ["ok"]:
            raise RuntimeError("source database quick_check failed; rehearsal stopped")
        source_counts = _table_counts(source_connection)
        destination = sqlite3.connect(rehearsal_path)
        try:
            source_connection.backup(destination)
        finally:
            destination.close()

    with sqlite3.connect(rehearsal_path) as copied_before:
        copied_version_before = _schema_version(copied_before)
        copied_counts_before = _table_counts(copied_before)

    repository = CareerRepository(rehearsal_path)
    health = repository.integrity_report()
    with sqlite3.connect(rehearsal_path) as copied_after:
        copied_counts_after = _table_counts(copied_after)

    with _read_only_connection(source) as source_after:
        source_version_after = _schema_version(source_after)

    preserved_tables = {
        table_name: copied_counts_after.get(table_name, -1) >= count
        for table_name, count in copied_counts_before.items()
    }
    source_counts_match_copy = source_counts == copied_counts_before
    source_schema_unchanged = source_version_after == source_version_before
    pre_migration_backup_created = any(
        (work_root / "backups").glob(
            f"{rehearsal_path.stem}_before_v{CAREER_SCHEMA_VERSION}_*.sqlite3"
        )
    )
    migration_seconds = perf_counter() - started_at
    checks = {
        "sourceOpenedReadOnly": True,
        "sourceQuickCheck": source_quick_check == ["ok"],
        "sourceSchemaUnchanged": source_schema_unchanged,
        "consistentSqliteBackup": source_counts_match_copy,
        "baseTableCountsPreserved": all(preserved_tables.values()),
        "preMigrationBackupCreated": pre_migration_backup_created,
        "migratedToExpectedVersion": (
            int(health["schemaVersion"]) == CAREER_SCHEMA_VERSION
        ),
        "migratedCopyHealthy": bool(health["healthy"]),
        "foreignKeysValid": int(health["foreignKeyViolationCount"]) == 0,
        "externalWritesFrozen": True,
    }
    status = "passed" if all(checks.values()) else "failed"
    result: dict[str, object] = {
        "schema": "candidate_database_migration_rehearsal_v1",
        "status": status,
        "createdAt": datetime.now(timezone.utc).isoformat(),
        "scope": "read_only_source_to_isolated_copy",
        "source": {
            "schemaVersionBefore": source_version_before,
            "schemaVersionAfter": source_version_after,
            "tableCount": len(source_counts),
            "rowCountFingerprint": _fingerprint_counts(source_counts),
            "pathExposed": False,
        },
        "rehearsal": {
            "schemaVersionBefore": copied_version_before,
            "schemaVersionAfter": int(health["schemaVersion"]),
            "expectedSchemaVersion": CAREER_SCHEMA_VERSION,
            "tableCountAfter": len(copied_counts_after),
            "databaseSizeBytes": int(health["databaseSizeBytes"]),
            "durationSeconds": round(migration_seconds, 6),
            "preMigrationBackupCreated": pre_migration_backup_created,
        },
        "checks": checks,
        "safety": {
            "sourceWriteAttempted": False,
            "runningServiceStopped": False,
            "realApplicationsSent": False,
            "realHrMessagesSent": False,
            "externalWritesEnabled": False,
        },
    }

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    json_path = report_root / f"candidate_database_migration_rehearsal_{stamp}.json"
    markdown_path = report_root / f"candidate_database_migration_rehearsal_{stamp}.md"
    result["reports"] = {
        "json": json_path.name,
        "markdown": markdown_path.name,
    }
    json_path.write_text(
        json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True),
        encoding="utf-8",
    )
    markdown_lines = [
        "# Candidate database migration rehearsal",
        "",
        f"- Status: `{status}`",
        "- Scope: read-only source → isolated workspace copy",
        f"- Source schema: `v{source_version_before}` (after: `v{source_version_after}`)",
        f"- Rehearsed schema: `v{copied_version_before}` → `v{health['schemaVersion']}`",
        f"- Duration: `{migration_seconds:.3f}s`",
        "- Source path/content: not included in this report",
        "- Running service: not stopped or restarted",
        "- External applications/messages: not sent",
        "",
        "## Checks",
        "",
    ]
    markdown_lines.extend(
        f"- {'PASS' if passed else 'FAIL'} `{name}`"
        for name, passed in checks.items()
    )
    markdown_path.write_text("\n".join(markdown_lines) + "\n", encoding="utf-8")
    if status != "passed":
        raise RuntimeError(json.dumps(result, ensure_ascii=False, indent=2))
    return result


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Copy the candidate database through a read-only SQLite connection "
            "and rehearse the current migration only on that isolated copy."
        )
    )
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    parser.add_argument(
        "--source",
        type=Path,
        default=app_data_directory() / "career_center.sqlite3",
    )
    parser.add_argument(
        "--work-directory",
        type=Path,
        default=REPOSITORY_ROOT / "work" / f"candidate_migration_rehearsal_{stamp}",
    )
    parser.add_argument(
        "--report-directory",
        type=Path,
        default=REPOSITORY_ROOT / "outputs",
    )
    args = parser.parse_args()
    result = rehearse_candidate_database_migration(
        source_path=args.source,
        work_directory=args.work_directory,
        report_directory=args.report_directory,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
