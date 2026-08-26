from __future__ import annotations

import json
import re
import sqlite3


COMPANY_RESEARCH_V2_SCHEMA_VERSION = 14


_SCHEMA_STATEMENTS = (
    """
    CREATE TABLE IF NOT EXISTS company_entities (
        entity_id TEXT NOT NULL,
        version INTEGER NOT NULL CHECK(version >= 1),
        is_current INTEGER NOT NULL CHECK(is_current IN (0, 1)),
        legal_name TEXT NOT NULL,
        aliases_json TEXT NOT NULL,
        official_domains_json TEXT NOT NULL,
        unified_social_credit_code TEXT NOT NULL,
        registered_address_json TEXT NOT NULL,
        identity_confidence INTEGER NOT NULL CHECK(identity_confidence BETWEEN 0 AND 100),
        verification_status TEXT NOT NULL CHECK(
            verification_status IN ('pending', 'verified', 'rejected', 'conflict')
        ),
        stable_identity_key TEXT NOT NULL,
        payload_json TEXT NOT NULL,
        fingerprint TEXT NOT NULL,
        actor TEXT NOT NULL,
        source TEXT NOT NULL,
        created_at TEXT NOT NULL,
        PRIMARY KEY(entity_id, version)
    )
    """,
    """
    CREATE UNIQUE INDEX IF NOT EXISTS idx_company_entity_current
    ON company_entities(entity_id)
    WHERE is_current = 1
    """,
    """
    CREATE UNIQUE INDEX IF NOT EXISTS idx_company_entity_stable_identity_current
    ON company_entities(stable_identity_key)
    WHERE is_current = 1 AND stable_identity_key <> ''
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_company_entity_legal_name
    ON company_entities(legal_name, is_current)
    """,
    """
    CREATE TABLE IF NOT EXISTS opportunity_company_entity_bindings (
        opportunity_id TEXT NOT NULL,
        version INTEGER NOT NULL CHECK(version >= 1),
        is_current INTEGER NOT NULL CHECK(is_current IN (0, 1)),
        entity_id TEXT NOT NULL,
        entity_version INTEGER NOT NULL CHECK(entity_version >= 1),
        binding_status TEXT NOT NULL CHECK(
            binding_status IN ('pending', 'verified', 'rejected')
        ),
        confidence INTEGER NOT NULL CHECK(confidence BETWEEN 0 AND 100),
        evidence_ids_json TEXT NOT NULL,
        payload_json TEXT NOT NULL,
        fingerprint TEXT NOT NULL,
        actor TEXT NOT NULL,
        source TEXT NOT NULL,
        created_at TEXT NOT NULL,
        PRIMARY KEY(opportunity_id, version),
        FOREIGN KEY(entity_id, entity_version)
            REFERENCES company_entities(entity_id, version)
            ON DELETE RESTRICT
    )
    """,
    """
    CREATE UNIQUE INDEX IF NOT EXISTS idx_opportunity_company_entity_binding_current
    ON opportunity_company_entity_bindings(opportunity_id)
    WHERE is_current = 1
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_opportunity_company_entity_binding_entity
    ON opportunity_company_entity_bindings(entity_id, binding_status, is_current)
    """,
    """
    CREATE TABLE IF NOT EXISTS company_research_runs_v2 (
        run_id TEXT NOT NULL,
        version INTEGER NOT NULL CHECK(version >= 1),
        is_current INTEGER NOT NULL CHECK(is_current IN (0, 1)),
        entity_id TEXT NOT NULL,
        opportunity_id TEXT NOT NULL,
        status TEXT NOT NULL CHECK(
            status IN ('planned', 'running', 'completed', 'failed', 'cancelled')
        ),
        source_matrix_json TEXT NOT NULL,
        requested_dimensions_json TEXT NOT NULL,
        payload_json TEXT NOT NULL,
        fingerprint TEXT NOT NULL,
        created_at TEXT NOT NULL,
        PRIMARY KEY(run_id, version)
    )
    """,
    """
    CREATE UNIQUE INDEX IF NOT EXISTS idx_company_research_run_v2_current
    ON company_research_runs_v2(run_id)
    WHERE is_current = 1
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_company_research_run_v2_entity
    ON company_research_runs_v2(entity_id, created_at DESC, run_id)
    """,
    """
    CREATE TABLE IF NOT EXISTS company_research_evidence_v2 (
        evidence_id TEXT PRIMARY KEY,
        entity_id TEXT NOT NULL,
        opportunity_id TEXT NOT NULL,
        dimension TEXT NOT NULL,
        research_topic TEXT NOT NULL,
        source_category TEXT NOT NULL,
        source_kind TEXT NOT NULL DEFAULT '',
        provider_id TEXT NOT NULL DEFAULT '',
        supplementary_only INTEGER NOT NULL DEFAULT 0 CHECK(
            supplementary_only IN (0, 1)
        ),
        source_url TEXT NOT NULL,
        source_title TEXT NOT NULL,
        published_at TEXT NOT NULL,
        captured_at TEXT NOT NULL,
        source_tier TEXT NOT NULL,
        confidence INTEGER NOT NULL CHECK(confidence BETWEEN 0 AND 100),
        claim_type TEXT NOT NULL,
        stance TEXT NOT NULL,
        relation TEXT NOT NULL,
        source_family TEXT NOT NULL,
        content_hash TEXT NOT NULL,
        verification_status TEXT NOT NULL CHECK(
            verification_status IN (
                'pending', 'verified', 'rejected', 'conflict', 'stale', 'superseded'
            )
        ),
        criticality TEXT NOT NULL,
        anonymous INTEGER NOT NULL CHECK(anonymous IN (0, 1)),
        supersedes_evidence_id TEXT NOT NULL,
        conclusion_id TEXT NOT NULL,
        contradiction_group_id TEXT NOT NULL,
        origin_kind TEXT NOT NULL,
        legacy_evidence_id TEXT NOT NULL,
        legacy_category TEXT NOT NULL,
        migration_note TEXT NOT NULL,
        payload_json TEXT NOT NULL,
        fingerprint TEXT NOT NULL,
        created_at TEXT NOT NULL
    )
    """,
    """
    CREATE UNIQUE INDEX IF NOT EXISTS idx_company_research_evidence_v2_legacy
    ON company_research_evidence_v2(legacy_evidence_id)
    WHERE legacy_evidence_id <> ''
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_company_research_evidence_v2_entity_dimension
    ON company_research_evidence_v2(
        entity_id, dimension, verification_status, captured_at DESC, evidence_id
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_company_research_evidence_v2_opportunity
    ON company_research_evidence_v2(opportunity_id, captured_at DESC, evidence_id)
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_company_research_evidence_v2_source_family
    ON company_research_evidence_v2(entity_id, source_family, source_category)
    """,
    """
    CREATE TABLE IF NOT EXISTS company_research_conflicts_v2 (
        conflict_id TEXT NOT NULL,
        version INTEGER NOT NULL CHECK(version >= 1),
        is_current INTEGER NOT NULL CHECK(is_current IN (0, 1)),
        entity_id TEXT NOT NULL,
        dimension TEXT NOT NULL,
        severity TEXT NOT NULL CHECK(severity IN ('minor', 'major', 'critical')),
        status TEXT NOT NULL CHECK(status IN ('open', 'resolved', 'dismissed')),
        evidence_ids_json TEXT NOT NULL,
        payload_json TEXT NOT NULL,
        fingerprint TEXT NOT NULL,
        actor TEXT NOT NULL,
        created_at TEXT NOT NULL,
        PRIMARY KEY(conflict_id, version)
    )
    """,
    """
    CREATE UNIQUE INDEX IF NOT EXISTS idx_company_research_conflict_v2_current
    ON company_research_conflicts_v2(conflict_id)
    WHERE is_current = 1
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_company_research_conflict_v2_entity
    ON company_research_conflicts_v2(entity_id, status, severity, dimension)
    """,
    """
    CREATE TABLE IF NOT EXISTS company_research_dimension_states_v2 (
        entity_id TEXT NOT NULL,
        dimension TEXT NOT NULL,
        version INTEGER NOT NULL CHECK(version >= 1),
        is_current INTEGER NOT NULL CHECK(is_current IN (0, 1)),
        state TEXT NOT NULL CHECK(
            state IN ('verified', 'reported', 'conflict', 'unknown', 'stale')
        ),
        refresh_interval_days INTEGER NOT NULL CHECK(
            refresh_interval_days BETWEEN 1 AND 3650
        ),
        last_refreshed_at TEXT NOT NULL,
        next_refresh_at TEXT NOT NULL,
        evidence_ids_json TEXT NOT NULL,
        unresolved_conflict_ids_json TEXT NOT NULL,
        payload_json TEXT NOT NULL,
        fingerprint TEXT NOT NULL,
        actor TEXT NOT NULL,
        created_at TEXT NOT NULL,
        PRIMARY KEY(entity_id, dimension, version)
    )
    """,
    """
    CREATE UNIQUE INDEX IF NOT EXISTS idx_company_research_dimension_v2_current
    ON company_research_dimension_states_v2(entity_id, dimension)
    WHERE is_current = 1
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_company_research_dimension_v2_refresh
    ON company_research_dimension_states_v2(state, next_refresh_at, entity_id)
    WHERE is_current = 1
    """,
    """
    CREATE TABLE IF NOT EXISTS company_360_snapshots_v2 (
        snapshot_id TEXT NOT NULL,
        version INTEGER NOT NULL CHECK(version >= 1),
        is_current INTEGER NOT NULL CHECK(is_current IN (0, 1)),
        entity_id TEXT NOT NULL,
        input_fingerprint TEXT NOT NULL,
        completion_percent REAL NOT NULL CHECK(
            completion_percent BETWEEN 0 AND 100
        ),
        readiness_status TEXT NOT NULL CHECK(
            readiness_status IN ('ready', 'researching')
        ),
        payload_json TEXT NOT NULL,
        created_at TEXT NOT NULL,
        PRIMARY KEY(snapshot_id, version)
    )
    """,
    """
    CREATE UNIQUE INDEX IF NOT EXISTS idx_company_360_snapshot_v2_current
    ON company_360_snapshots_v2(entity_id)
    WHERE is_current = 1
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_company_360_snapshot_v2_readiness
    ON company_360_snapshots_v2(readiness_status, completion_percent DESC, entity_id)
    WHERE is_current = 1
    """,
    """
    CREATE TABLE IF NOT EXISTS company_research_v2_audit_events (
        audit_id TEXT PRIMARY KEY,
        entity_id TEXT NOT NULL,
        opportunity_id TEXT NOT NULL,
        event_type TEXT NOT NULL,
        target_id TEXT NOT NULL,
        payload_json TEXT NOT NULL,
        actor TEXT NOT NULL,
        created_at TEXT NOT NULL
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_company_research_v2_audit_entity
    ON company_research_v2_audit_events(entity_id, created_at DESC, audit_id)
    """,
)


_TABLES_IN_DROP_ORDER = (
    "company_research_v2_audit_events",
    "company_360_snapshots_v2",
    "company_research_dimension_states_v2",
    "company_research_conflicts_v2",
    "company_research_evidence_v2",
    "company_research_runs_v2",
    "opportunity_company_entity_bindings",
    "company_entities",
)


def apply_company_research_v2_schema_v14(connection: sqlite3.Connection) -> None:
    """Apply v14 atomically and quarantine every legacy evidence row."""

    connection.execute("SAVEPOINT company_research_v2_schema_v14")
    try:
        for statement in _SCHEMA_STATEMENTS:
            connection.execute(statement)
        _repair_pre_release_v14_shape(connection)
        _migrate_legacy_evidence_as_pending_unbound(connection)
        _repair_pre_release_v14_collection_metadata(connection)
        _repair_pre_release_v14_evidence_sources(connection)
    except Exception:
        connection.execute("ROLLBACK TO SAVEPOINT company_research_v2_schema_v14")
        connection.execute("RELEASE SAVEPOINT company_research_v2_schema_v14")
        raise
    connection.execute("RELEASE SAVEPOINT company_research_v2_schema_v14")


def _repair_pre_release_v14_shape(connection: sqlite3.Connection) -> None:
    """Repair the known pre-release v14 table shape without inventing a topic."""

    columns = {
        str(row[1])
        for row in connection.execute(
            "PRAGMA table_info(company_research_evidence_v2)"
        ).fetchall()
    }
    if "research_topic" in columns:
        return
    connection.execute(
        """
        ALTER TABLE company_research_evidence_v2
        ADD COLUMN research_topic TEXT NOT NULL DEFAULT ''
        """
    )
    from .company_research_v2_models import (
        DEFAULT_RESEARCH_TOPIC_BY_DIMENSION,
        semantic_fingerprint,
    )

    rows = connection.execute(
        """
        SELECT evidence_id, dimension, origin_kind, payload_json
        FROM company_research_evidence_v2
        """
    ).fetchall()
    for row in rows:
        dimension = str(row["dimension"] if isinstance(row, sqlite3.Row) else row[1])
        origin_kind = str(row["origin_kind"] if isinstance(row, sqlite3.Row) else row[2])
        topic = (
            "unknown"
            if origin_kind == "legacy_migration" or dimension == "unknown"
            else DEFAULT_RESEARCH_TOPIC_BY_DIMENSION.get(dimension, "")
        )
        if not topic:
            raise RuntimeError(
                "pre-release v14 evidence has an unsupported dimension; shape repair stopped"
            )
        payload_text = str(
            row["payload_json"] if isinstance(row, sqlite3.Row) else row[3]
        )
        payload = json.loads(payload_text)
        if not isinstance(payload, dict):
            raise RuntimeError(
                "pre-release v14 evidence payload is not an object; shape repair stopped"
            )
        payload["research_topic"] = topic
        payload_json = json.dumps(
            payload,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        evidence_id = str(
            row["evidence_id"] if isinstance(row, sqlite3.Row) else row[0]
        )
        connection.execute(
            """
            UPDATE company_research_evidence_v2
            SET research_topic = ?, payload_json = ?, fingerprint = ?
            WHERE evidence_id = ?
            """,
            (topic, payload_json, semantic_fingerprint(payload), evidence_id),
        )


def _repair_pre_release_v14_evidence_sources(
    connection: sqlite3.Connection,
) -> None:
    """Canonicalize citation URLs/families without retaining access credentials."""

    from urllib.parse import urlparse, urlunparse

    from .company_research_v2_models import (
        normalized_source_family,
        sanitize_public_reference_url,
        semantic_fingerprint,
    )

    rows = connection.execute(
        """
        SELECT evidence_id, source_url, source_family, origin_kind, payload_json
        FROM company_research_evidence_v2
        """
    ).fetchall()
    for row in rows:
        evidence_id = str(
            row["evidence_id"] if isinstance(row, sqlite3.Row) else row[0]
        )
        source_url = str(
            row["source_url"] if isinstance(row, sqlite3.Row) else row[1]
        )
        source_family = str(
            row["source_family"] if isinstance(row, sqlite3.Row) else row[2]
        )
        origin_kind = str(
            row["origin_kind"] if isinstance(row, sqlite3.Row) else row[3]
        )
        if source_url.startswith("legacy:"):
            safe_url = source_url
        else:
            parsed = urlparse(source_url)
            if parsed.scheme not in {"http", "https"} or not parsed.hostname:
                raise RuntimeError(
                    f"pre-release v14 evidence has an unsafe URL: {evidence_id}"
                )
            host = parsed.hostname
            if parsed.port is not None:
                host = f"{host}:{parsed.port}"
            without_userinfo = urlunparse(
                (
                    parsed.scheme,
                    host,
                    parsed.path,
                    parsed.params,
                    parsed.query,
                    "",
                )
            )
            safe_url = sanitize_public_reference_url(without_userinfo)
        safe_family = (
            source_family
            if origin_kind == "legacy_migration"
            else normalized_source_family(safe_url)
        )
        payload_text = str(
            row["payload_json"] if isinstance(row, sqlite3.Row) else row[4]
        )
        payload = json.loads(payload_text)
        if not isinstance(payload, dict):
            raise RuntimeError(
                f"pre-release v14 evidence payload is not an object: {evidence_id}"
            )
        if (
            safe_url == source_url
            and safe_family == source_family
            and payload.get("source_url") == safe_url
            and payload.get("source_family") == safe_family
        ):
            continue
        payload["source_url"] = safe_url
        payload["source_family"] = safe_family
        payload_json = json.dumps(
            payload,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        connection.execute(
            """
            UPDATE company_research_evidence_v2
            SET source_url = ?, source_family = ?, payload_json = ?, fingerprint = ?
            WHERE evidence_id = ?
            """,
            (
                safe_url,
                safe_family,
                payload_json,
                semantic_fingerprint(payload),
                evidence_id,
            ),
        )


def _repair_pre_release_v14_collection_metadata(
    connection: sqlite3.Connection,
) -> None:
    """Add typed provider provenance to databases created by pre-release v14."""

    columns = {
        str(row[1])
        for row in connection.execute(
            "PRAGMA table_info(company_research_evidence_v2)"
        ).fetchall()
    }
    additions = (
        ("source_kind", "TEXT NOT NULL DEFAULT ''"),
        ("provider_id", "TEXT NOT NULL DEFAULT ''"),
        (
            "supplementary_only",
            "INTEGER NOT NULL DEFAULT 0 CHECK(supplementary_only IN (0, 1))",
        ),
    )
    for column, definition in additions:
        if column not in columns:
            connection.execute(
                f"ALTER TABLE company_research_evidence_v2 ADD COLUMN {column} {definition}"
            )
    rows = connection.execute(
        """
        SELECT evidence_id, source_kind, provider_id, supplementary_only,
               payload_json
        FROM company_research_evidence_v2
        """
    ).fetchall()
    from .company_research_v2_models import (
        normalize_provider_identifier,
        semantic_fingerprint,
    )

    for row in rows:
        payload_text = str(
            row["payload_json"] if isinstance(row, sqlite3.Row) else row[4]
        )
        payload = json.loads(payload_text)
        if not isinstance(payload, dict):
            raise RuntimeError("pre-release v14 evidence payload is not an object")
        stored_source_kind = str(
            row["source_kind"] if isinstance(row, sqlite3.Row) else row[1]
        )
        stored_provider_id = str(
            row["provider_id"] if isinstance(row, sqlite3.Row) else row[2]
        )
        stored_supplementary_only = bool(
            row["supplementary_only"] if isinstance(row, sqlite3.Row) else row[3]
        )
        source_kind = (
            stored_source_kind.strip()
            or str(payload.get("source_kind", "")).strip()
        )
        if source_kind and not re.fullmatch(
            r"[a-z0-9][a-z0-9_.-]{0,99}", source_kind
        ):
            source_kind = ""
        raw_provider_id = (
            stored_provider_id.strip()
            or str(payload.get("provider_id", "")).strip()
        )
        try:
            provider_id = normalize_provider_identifier(raw_provider_id)
        except ValueError:
            provider_id = ""
        supplementary_only = (
            stored_supplementary_only
            or bool(payload.get("supplementary_only", False))
            or source_kind == "commercial_registry_aggregator"
        )
        if (
            stored_source_kind == source_kind
            and stored_provider_id == provider_id
            and stored_supplementary_only == supplementary_only
            and payload.get("source_kind") == source_kind
            and payload.get("provider_id") == provider_id
            and bool(payload.get("supplementary_only", False))
            == supplementary_only
        ):
            continue
        payload["source_kind"] = source_kind
        payload["provider_id"] = provider_id
        payload["supplementary_only"] = supplementary_only
        payload_json = json.dumps(
            payload,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        evidence_id = str(
            row["evidence_id"] if isinstance(row, sqlite3.Row) else row[0]
        )
        connection.execute(
            """
            UPDATE company_research_evidence_v2
            SET source_kind = ?, provider_id = ?, supplementary_only = ?,
                payload_json = ?, fingerprint = ?
            WHERE evidence_id = ?
            """,
            (
                source_kind,
                provider_id,
                int(supplementary_only),
                payload_json,
                semantic_fingerprint(payload),
                evidence_id,
            ),
        )


def _migrate_legacy_evidence_as_pending_unbound(
    connection: sqlite3.Connection,
) -> None:
    """Preserve provenance without guessing a legal entity or verification state."""

    table_exists = connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
        ("company_research_evidence",),
    ).fetchone()
    if table_exists is None:
        return
    connection.execute(
        """
        INSERT OR IGNORE INTO company_research_evidence_v2(
            evidence_id, entity_id, opportunity_id, dimension,
            research_topic, source_category, source_url, source_title, published_at,
            captured_at, source_tier, confidence, claim_type, stance,
            relation, source_family, content_hash, verification_status,
            criticality, anonymous, supersedes_evidence_id,
            conclusion_id, contradiction_group_id, origin_kind, legacy_evidence_id,
            legacy_category, migration_note, payload_json, fingerprint,
            created_at
        )
        SELECT
            'legacy_v1:' || evidence_id,
            '',
            opportunity_id,
            'unknown',
            'unknown',
            'unclassified',
            CASE
                WHEN (
                    lower(source_url) LIKE 'http://%'
                    OR lower(source_url) LIKE 'https://%'
                ) AND source_url NOT LIKE '%://%@%'
                THEN source_url
                ELSE 'legacy:' || evidence_id
            END,
            CASE
                WHEN trim(source_title) <> ''
                THEN replace(replace(trim(source_title), char(13), ' '), char(10), ' ')
                ELSE 'Legacy evidence'
            END,
            CASE
                WHEN trim(published_at) = '' OR julianday(published_at) IS NOT NULL
                THEN published_at ELSE ''
            END,
            CASE
                WHEN julianday(captured_at) IS NOT NULL AND instr(captured_at, 'T') > 0
                THEN captured_at
                ELSE strftime('%Y-%m-%dT%H:%M:%f+00:00', 'now')
            END,
            'unknown',
            CASE
                WHEN confidence < 0 THEN 0
                WHEN confidence > 100 THEN 100
                ELSE confidence
            END,
            'reported_claim',
            CASE
                WHEN stance IN ('positive', 'neutral', 'negative', 'mixed') THEN stance
                ELSE 'neutral'
            END,
            'neutral',
            'legacy_unclassified:' || evidence_id,
            CASE
                WHEN length(content_hash) = 64
                 AND lower(content_hash) NOT GLOB '*[^0-9a-f]*'
                THEN lower(content_hash) ELSE ''
            END,
            'pending',
            'normal',
            CASE WHEN category = 'employee_review' THEN 1 ELSE 0 END,
            CASE
                WHEN trim(supersedes_evidence_id) <> ''
                THEN 'legacy_v1:' || supersedes_evidence_id
                ELSE ''
            END,
            '',
            '',
            'legacy_migration',
            evidence_id,
            category,
            'Migrated pending and unbound; entity, category, family and claim require review.',
            json_object(
                'entity_id', '',
                'opportunity_id', opportunity_id,
                'summary', summary,
                'source_url', CASE
                    WHEN (
                        lower(source_url) LIKE 'http://%'
                        OR lower(source_url) LIKE 'https://%'
                    ) AND source_url NOT LIKE '%://%@%'
                    THEN source_url
                    ELSE 'legacy:' || evidence_id
                END,
                'source_title', CASE
                    WHEN trim(source_title) <> ''
                    THEN replace(
                        replace(trim(source_title), char(13), ' '),
                        char(10), ' '
                    )
                    ELSE 'Legacy evidence'
                END,
                'source_family', 'legacy_unclassified:' || evidence_id,
                'dimension', 'unknown',
                'research_topic', 'unknown',
                'source_category', 'unclassified',
                'source_tier', 'unknown',
                'published_at', CASE
                    WHEN trim(published_at) = '' OR julianday(published_at) IS NOT NULL
                    THEN published_at ELSE ''
                END,
                'captured_at', CASE
                    WHEN julianday(captured_at) IS NOT NULL AND instr(captured_at, 'T') > 0
                    THEN captured_at
                    ELSE strftime('%Y-%m-%dT%H:%M:%f+00:00', 'now')
                END,
                'confidence', CASE
                    WHEN confidence < 0 THEN 0
                    WHEN confidence > 100 THEN 100
                    ELSE confidence
                END,
                'claim_type', 'reported_claim',
                'stance', CASE
                    WHEN stance IN ('positive', 'neutral', 'negative', 'mixed')
                    THEN stance ELSE 'neutral'
                END,
                'relation', 'neutral',
                'verification_status', 'pending',
                'criticality', 'normal',
                'anonymous', CASE WHEN category = 'employee_review' THEN 1 ELSE 0 END,
                'content_hash', CASE
                    WHEN length(content_hash) = 64
                     AND lower(content_hash) NOT GLOB '*[^0-9a-f]*'
                    THEN lower(content_hash) ELSE ''
                END,
                'excerpt', source_excerpt,
                'supersedes_evidence_id', CASE
                    WHEN trim(supersedes_evidence_id) <> ''
                    THEN 'legacy_v1:' || supersedes_evidence_id ELSE ''
                END,
                'conclusion_id', '',
                'contradiction_group_id', '',
                'origin_kind', 'legacy_migration',
                'legacy_category', category,
                'migration_note', 'Migrated pending and unbound; entity, category, family and claim require review.'
            ),
            lower(hex(randomblob(32))),
            CASE
                WHEN julianday(captured_at) IS NOT NULL AND instr(captured_at, 'T') > 0
                THEN captured_at
                ELSE strftime('%Y-%m-%dT%H:%M:%f+00:00', 'now')
            END
        FROM company_research_evidence
        """
    )


def rollback_company_research_v2_schema_v14(
    connection: sqlite3.Connection,
    *,
    allow_data_loss: bool = False,
) -> None:
    """Explicit down migration; a caller-provided backup is mandatory policy."""

    if not allow_data_loss:
        raise PermissionError("v14 rollback requires allow_data_loss=True after backup")
    connection.execute("SAVEPOINT rollback_company_research_v2_schema_v14")
    try:
        for table_name in _TABLES_IN_DROP_ORDER:
            connection.execute(f"DROP TABLE IF EXISTS {table_name}")
        connection.execute(
            "DELETE FROM schema_migrations WHERE version = ?",
            (COMPANY_RESEARCH_V2_SCHEMA_VERSION,),
        )
        connection.execute("PRAGMA user_version = 13")
    except Exception:
        connection.execute("ROLLBACK TO SAVEPOINT rollback_company_research_v2_schema_v14")
        connection.execute("RELEASE SAVEPOINT rollback_company_research_v2_schema_v14")
        raise
    connection.execute("RELEASE SAVEPOINT rollback_company_research_v2_schema_v14")
