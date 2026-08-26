from __future__ import annotations

import sqlite3

import json

from .candidate_location_models import semantic_fingerprint


CANDIDATE_LOCATION_SCHEMA_VERSION = 13


_SCHEMA_STATEMENTS = (
    """
    CREATE TABLE IF NOT EXISTS recruitment_process_preferences (
        profile_id TEXT NOT NULL,
        version INTEGER NOT NULL CHECK(version >= 1),
        is_current INTEGER NOT NULL CHECK(is_current IN (0, 1)),
        payload_json TEXT NOT NULL,
        fingerprint TEXT NOT NULL,
        actor TEXT NOT NULL,
        source TEXT NOT NULL,
        created_at TEXT NOT NULL,
        PRIMARY KEY(profile_id, version)
    )
    """,
    """
    CREATE UNIQUE INDEX IF NOT EXISTS idx_recruitment_process_current
    ON recruitment_process_preferences(profile_id)
    WHERE is_current = 1
    """,
    """
    CREATE TABLE IF NOT EXISTS candidate_location_anchors (
        anchor_id TEXT NOT NULL,
        profile_id TEXT NOT NULL,
        version INTEGER NOT NULL CHECK(version >= 1),
        is_current INTEGER NOT NULL CHECK(is_current IN (0, 1)),
        payload_json TEXT NOT NULL,
        fingerprint TEXT NOT NULL,
        actor TEXT NOT NULL,
        source TEXT NOT NULL,
        created_at TEXT NOT NULL,
        PRIMARY KEY(anchor_id, version)
    )
    """,
    """
    CREATE UNIQUE INDEX IF NOT EXISTS idx_candidate_location_anchor_current
    ON candidate_location_anchors(profile_id, anchor_id)
    WHERE is_current = 1
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_candidate_location_anchor_profile
    ON candidate_location_anchors(profile_id, created_at DESC, anchor_id)
    """,
    """
    CREATE TABLE IF NOT EXISTS candidate_location_private_values (
        anchor_id TEXT NOT NULL,
        anchor_version INTEGER NOT NULL,
        payload_json TEXT NOT NULL,
        storage_authorization_id TEXT NOT NULL,
        created_at TEXT NOT NULL,
        PRIMARY KEY(anchor_id, anchor_version),
        FOREIGN KEY(anchor_id, anchor_version)
            REFERENCES candidate_location_anchors(anchor_id, version)
            ON DELETE CASCADE
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_candidate_location_private_authorization
    ON candidate_location_private_values(storage_authorization_id)
    """,
    """
    CREATE TABLE IF NOT EXISTS preferred_regions (
        region_id TEXT NOT NULL,
        profile_id TEXT NOT NULL,
        version INTEGER NOT NULL CHECK(version >= 1),
        is_current INTEGER NOT NULL CHECK(is_current IN (0, 1)),
        payload_json TEXT NOT NULL,
        fingerprint TEXT NOT NULL,
        actor TEXT NOT NULL,
        source TEXT NOT NULL,
        created_at TEXT NOT NULL,
        PRIMARY KEY(region_id, version)
    )
    """,
    """
    CREATE UNIQUE INDEX IF NOT EXISTS idx_preferred_region_current
    ON preferred_regions(profile_id, region_id)
    WHERE is_current = 1
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_preferred_region_profile
    ON preferred_regions(profile_id, is_current, created_at DESC, region_id)
    """,
    """
    CREATE TABLE IF NOT EXISTS commute_preferences (
        profile_id TEXT NOT NULL,
        version INTEGER NOT NULL CHECK(version >= 1),
        is_current INTEGER NOT NULL CHECK(is_current IN (0, 1)),
        payload_json TEXT NOT NULL,
        fingerprint TEXT NOT NULL,
        actor TEXT NOT NULL,
        source TEXT NOT NULL,
        created_at TEXT NOT NULL,
        PRIMARY KEY(profile_id, version)
    )
    """,
    """
    CREATE UNIQUE INDEX IF NOT EXISTS idx_commute_preference_current
    ON commute_preferences(profile_id)
    WHERE is_current = 1
    """,
    """
    CREATE TABLE IF NOT EXISTS opportunity_locations (
        opportunity_id TEXT NOT NULL,
        version INTEGER NOT NULL CHECK(version >= 1),
        is_current INTEGER NOT NULL CHECK(is_current IN (0, 1)),
        payload_json TEXT NOT NULL,
        fingerprint TEXT NOT NULL,
        actor TEXT NOT NULL,
        created_at TEXT NOT NULL,
        PRIMARY KEY(opportunity_id, version),
        FOREIGN KEY(opportunity_id)
            REFERENCES job_opportunities(opportunity_id)
            ON DELETE CASCADE
    )
    """,
    """
    CREATE UNIQUE INDEX IF NOT EXISTS idx_opportunity_location_current
    ON opportunity_locations(opportunity_id)
    WHERE is_current = 1
    """,
    """
    CREATE TABLE IF NOT EXISTS commute_assessments (
        assessment_id TEXT PRIMARY KEY,
        profile_id TEXT NOT NULL,
        opportunity_id TEXT NOT NULL,
        is_current INTEGER NOT NULL CHECK(is_current IN (0, 1)),
        state TEXT NOT NULL,
        payload_json TEXT NOT NULL,
        input_fingerprint TEXT NOT NULL,
        created_at TEXT NOT NULL,
        FOREIGN KEY(opportunity_id)
            REFERENCES job_opportunities(opportunity_id)
            ON DELETE CASCADE
    )
    """,
    """
    CREATE UNIQUE INDEX IF NOT EXISTS idx_commute_assessment_current
    ON commute_assessments(profile_id, opportunity_id)
    WHERE is_current = 1
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_commute_assessment_history
    ON commute_assessments(profile_id, opportunity_id, created_at DESC)
    """,
    """
    CREATE TABLE IF NOT EXISTS candidate_location_storage_authorizations (
        authorization_id TEXT PRIMARY KEY,
        profile_id TEXT NOT NULL,
        max_precision TEXT NOT NULL,
        purpose TEXT NOT NULL,
        status TEXT NOT NULL CHECK(status IN ('granted', 'revoked')),
        granted_at TEXT NOT NULL,
        revoked_at TEXT NOT NULL DEFAULT '',
        purged_at TEXT NOT NULL DEFAULT ''
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_location_storage_authorization_profile
    ON candidate_location_storage_authorizations(
        profile_id, status, granted_at DESC, authorization_id
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS route_authorizations (
        authorization_id TEXT PRIMARY KEY,
        profile_id TEXT NOT NULL,
        provider_name TEXT NOT NULL,
        max_precision TEXT NOT NULL,
        purpose TEXT NOT NULL,
        single_use INTEGER NOT NULL CHECK(single_use IN (0, 1)),
        status TEXT NOT NULL CHECK(status IN ('granted', 'revoked', 'consumed')),
        granted_at TEXT NOT NULL,
        consumed_at TEXT NOT NULL DEFAULT '',
        revoked_at TEXT NOT NULL DEFAULT ''
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_route_authorization_profile
    ON route_authorizations(
        profile_id, provider_name, status, granted_at DESC, authorization_id
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS location_privacy_audit_events (
        audit_id TEXT PRIMARY KEY,
        profile_id TEXT NOT NULL,
        event_type TEXT NOT NULL,
        authorization_id TEXT NOT NULL,
        anchor_id TEXT NOT NULL,
        precision TEXT NOT NULL,
        provider_name TEXT NOT NULL,
        purpose TEXT NOT NULL,
        payload_json TEXT NOT NULL,
        created_at TEXT NOT NULL
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_location_privacy_audit_profile
    ON location_privacy_audit_events(profile_id, created_at DESC, audit_id)
    """,
    """
    CREATE TABLE IF NOT EXISTS candidate_saved_job_filters (
        preset_id TEXT PRIMARY KEY,
        profile_id TEXT NOT NULL,
        name TEXT NOT NULL,
        query_json TEXT NOT NULL,
        sort_json TEXT NOT NULL,
        version INTEGER NOT NULL CHECK(version >= 1),
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_candidate_saved_job_filter_profile
    ON candidate_saved_job_filters(profile_id, updated_at DESC, preset_id)
    """,
)


_TABLES_IN_DROP_ORDER = (
    "candidate_saved_job_filters",
    "location_privacy_audit_events",
    "route_authorizations",
    "candidate_location_storage_authorizations",
    "commute_assessments",
    "opportunity_locations",
    "commute_preferences",
    "preferred_regions",
    "candidate_location_private_values",
    "candidate_location_anchors",
    "recruitment_process_preferences",
)


def apply_candidate_location_schema_v13(connection: sqlite3.Connection) -> None:
    """Apply all v13 tables atomically, including DDL failure rollback."""

    connection.execute("SAVEPOINT candidate_location_schema_v13")
    try:
        for statement in _SCHEMA_STATEMENTS:
            connection.execute(statement)
        _backfill_legacy_opportunity_locations(connection)
    except Exception:
        connection.execute("ROLLBACK TO SAVEPOINT candidate_location_schema_v13")
        connection.execute("RELEASE SAVEPOINT candidate_location_schema_v13")
        raise
    connection.execute("RELEASE SAVEPOINT candidate_location_schema_v13")


def _backfill_legacy_opportunity_locations(
    connection: sqlite3.Connection,
) -> None:
    """Retain legacy city text without inventing codes, hierarchy, or minutes."""

    rows = connection.execute(
        """
        SELECT opportunity_id, payload_json, created_at
        FROM job_opportunities
        WHERE opportunity_id NOT IN (
            SELECT opportunity_id FROM opportunity_locations WHERE is_current = 1
        )
        ORDER BY opportunity_id
        """
    ).fetchall()
    for row in rows:
        legacy = json.loads(row["payload_json"])
        raw_city = str(legacy.get("city", "")).strip()
        if not raw_city:
            continue
        source_url = str(legacy.get("source_url", "")).strip()
        payload = {
            "raw_text": raw_city,
            "source_type": "legacy_opportunity_city",
            "source_reference": source_url or f"opportunity:{row['opportunity_id']}",
            "country": None,
            "province": None,
            "city": None,
            "district": None,
            "county": None,
            "structured_precision": "unknown",
            "address_sufficient_for_routing": False,
            "latitude": None,
            "longitude": None,
        }
        connection.execute(
            """
            INSERT INTO opportunity_locations(
                opportunity_id, version, is_current, payload_json,
                fingerprint, actor, created_at
            ) VALUES (?, 1, 1, ?, ?, 'schema_v13_migration', ?)
            """,
            (
                str(row["opportunity_id"]),
                json.dumps(
                    payload,
                    ensure_ascii=False,
                    sort_keys=True,
                    separators=(",", ":"),
                ),
                semantic_fingerprint(payload),
                str(row["created_at"]),
            ),
        )


def rollback_candidate_location_schema_v13(
    connection: sqlite3.Connection,
    *,
    allow_data_loss: bool = False,
) -> None:
    """Explicit down migration; callers must first preserve a database backup."""

    if not allow_data_loss:
        raise PermissionError("回滚v13前必须明确确认已保留备份")
    connection.execute("SAVEPOINT rollback_candidate_location_schema_v13")
    try:
        for table_name in _TABLES_IN_DROP_ORDER:
            connection.execute(f"DROP TABLE IF EXISTS {table_name}")
        connection.execute(
            "DELETE FROM schema_migrations WHERE version = ?",
            (CANDIDATE_LOCATION_SCHEMA_VERSION,),
        )
        connection.execute("PRAGMA user_version = 12")
    except Exception:
        connection.execute(
            "ROLLBACK TO SAVEPOINT rollback_candidate_location_schema_v13"
        )
        connection.execute("RELEASE SAVEPOINT rollback_candidate_location_schema_v13")
        raise
    connection.execute("RELEASE SAVEPOINT rollback_candidate_location_schema_v13")
