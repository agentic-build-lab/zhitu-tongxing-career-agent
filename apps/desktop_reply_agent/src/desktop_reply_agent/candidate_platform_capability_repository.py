from __future__ import annotations

import json
from pathlib import Path
import secrets
import sqlite3
from typing import Any

from .candidate_platform_capability_models import (
    CANDIDATE_PLATFORM_CAPABILITY_MIGRATION_NAME,
    CANDIDATE_PLATFORM_CAPABILITY_SCHEMA_VERSION,
    CandidatePlatformCapabilityConflictError,
    CandidatePlatformCapabilityEvent,
    CandidatePlatformCapabilityState,
    CandidatePlatformCapabilityStateError,
    canonical_json,
)
from .candidate_platform_capability_schema import (
    verify_candidate_platform_capability_schema,
)


class CandidatePlatformCapabilityRepository:
    """Auditable SQLite boundary for truthful platform capability state."""

    def __init__(self, database_path: Path | str) -> None:
        self.database_path = Path(database_path)

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database_path, timeout=10)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 10000")
        return connection

    def verify_schema(self) -> None:
        with self._connect() as connection:
            version = int(connection.execute("PRAGMA user_version").fetchone()[0])
            if version != CANDIDATE_PLATFORM_CAPABILITY_SCHEMA_VERSION:
                raise CandidatePlatformCapabilityStateError(
                    "candidate platform capability repository requires schema version 21"
                )
            verify_candidate_platform_capability_schema(connection)
            row = connection.execute(
                "SELECT migration_name FROM schema_migrations WHERE version = ?",
                (CANDIDATE_PLATFORM_CAPABILITY_SCHEMA_VERSION,),
            ).fetchone()
            if row is None or str(row[0]) != (
                CANDIDATE_PLATFORM_CAPABILITY_MIGRATION_NAME
            ):
                raise CandidatePlatformCapabilityStateError(
                    "candidate platform capability v21 migration identity is missing"
                )

    @staticmethod
    def _state_from_row(row: sqlite3.Row) -> CandidatePlatformCapabilityState:
        state = CandidatePlatformCapabilityState(
            platform_id=str(row["platform_id"]),
            connector_version=str(row["connector_version"]),
            profile_scope=str(row["profile_scope"]),
            declared=bool(row["declared"]),
            declaration_enabled_hint=bool(row["declaration_enabled_hint"]),
            installed=bool(row["installed"]),
            logged_in=bool(row["logged_in"]),
            tested=bool(row["tested"]),
            read_only=bool(row["read_only"]),
            prefill=bool(row["prefill"]),
            communication=bool(row["communication"]),
            risk_paused=bool(row["risk_paused"]),
            declared_capabilities=tuple(
                json.loads(str(row["declared_capabilities_json"]))
            ),
            tested_capabilities=tuple(
                json.loads(str(row["tested_capabilities_json"]))
            ),
            last_success_at=str(row["last_success_at"]),
            last_error_code=str(row["last_error_code"]),
            last_observed_at=str(row["last_observed_at"]),
            revision=int(row["revision"]),
            external_writes_enabled=bool(row["external_writes_enabled"]),
        )
        state.validate()
        return state

    @staticmethod
    def _event_from_row(row: sqlite3.Row) -> CandidatePlatformCapabilityEvent:
        event = CandidatePlatformCapabilityEvent(
            event_id=str(row["event_id"]),
            platform_id=str(row["platform_id"]),
            action=str(row["action"]),
            actor=str(row["actor"]),
            from_revision=int(row["from_revision"]),
            to_revision=int(row["to_revision"]),
            payload=json.loads(str(row["payload_json"])),
            created_at=str(row["created_at"]),
        )
        event.validate()
        return event

    @staticmethod
    def _event(
        *,
        platform_id: str,
        action: str,
        actor: str,
        from_revision: int,
        to_revision: int,
        payload: dict[str, Any],
        created_at: str,
    ) -> CandidatePlatformCapabilityEvent:
        event = CandidatePlatformCapabilityEvent(
            event_id="evt_" + secrets.token_hex(16),
            platform_id=platform_id,
            action=action,
            actor=actor,
            from_revision=from_revision,
            to_revision=to_revision,
            payload=payload,
            created_at=created_at,
        )
        event.validate()
        return event

    @staticmethod
    def _insert_event(
        connection: sqlite3.Connection,
        event: CandidatePlatformCapabilityEvent,
    ) -> None:
        connection.execute(
            """
            INSERT INTO candidate_platform_capability_events(
                event_id, platform_id, action, actor, from_revision,
                to_revision, payload_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                event.event_id,
                event.platform_id,
                event.action,
                event.actor,
                event.from_revision,
                event.to_revision,
                canonical_json(event.payload),
                event.created_at,
            ),
        )

    def create(
        self,
        state: CandidatePlatformCapabilityState,
        *,
        action: str,
        actor: str,
        payload: dict[str, Any],
    ) -> CandidatePlatformCapabilityState:
        state.validate()
        if state.revision != 1:
            raise ValueError("initial platform capability revision must equal 1")
        event = self._event(
            platform_id=state.platform_id,
            action=action,
            actor=actor,
            from_revision=0,
            to_revision=1,
            payload=payload,
            created_at=state.last_observed_at,
        )
        try:
            with self._connect() as connection:
                connection.execute(
                    """
                    INSERT INTO candidate_platform_capability_states(
                        platform_id, connector_version, profile_scope,
                        declared, declaration_enabled_hint, installed,
                        logged_in, tested, read_only, prefill, communication,
                        risk_paused, declared_capabilities_json,
                        tested_capabilities_json, last_success_at,
                        last_error_code, last_observed_at, revision,
                        external_writes_enabled
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0)
                    """,
                    (
                        state.platform_id,
                        state.connector_version,
                        state.profile_scope,
                        int(state.declared),
                        int(state.declaration_enabled_hint),
                        int(state.installed),
                        int(state.logged_in),
                        int(state.tested),
                        int(state.read_only),
                        int(state.prefill),
                        int(state.communication),
                        int(state.risk_paused),
                        canonical_json(list(state.declared_capabilities)),
                        canonical_json(list(state.tested_capabilities)),
                        state.last_success_at,
                        state.last_error_code,
                        state.last_observed_at,
                        state.revision,
                    ),
                )
                self._insert_event(connection, event)
        except sqlite3.IntegrityError as exc:
            raise CandidatePlatformCapabilityStateError(str(exc)) from exc
        return state

    def update(
        self,
        state: CandidatePlatformCapabilityState,
        *,
        expected_revision: int,
        action: str,
        actor: str,
        payload: dict[str, Any],
    ) -> CandidatePlatformCapabilityState:
        state.validate()
        if state.revision != expected_revision + 1:
            raise ValueError("updated capability revision must advance by one")
        event = self._event(
            platform_id=state.platform_id,
            action=action,
            actor=actor,
            from_revision=expected_revision,
            to_revision=state.revision,
            payload=payload,
            created_at=state.last_observed_at,
        )
        try:
            with self._connect() as connection:
                row = connection.execute(
                    """
                    SELECT revision FROM candidate_platform_capability_states
                    WHERE platform_id = ?
                    """,
                    (state.platform_id,),
                ).fetchone()
                if row is None:
                    raise KeyError(
                        f"platform capability state not found: {state.platform_id}"
                    )
                current_revision = int(row["revision"])
                if current_revision != expected_revision:
                    raise CandidatePlatformCapabilityConflictError(
                        expected_revision,
                        current_revision,
                    )
                cursor = connection.execute(
                    """
                    UPDATE candidate_platform_capability_states
                    SET connector_version = ?, profile_scope = ?, declared = ?,
                        declaration_enabled_hint = ?, installed = ?, logged_in = ?,
                        tested = ?, read_only = ?, prefill = ?, communication = ?,
                        risk_paused = ?, declared_capabilities_json = ?,
                        tested_capabilities_json = ?, last_success_at = ?,
                        last_error_code = ?, last_observed_at = ?, revision = ?,
                        external_writes_enabled = 0
                    WHERE platform_id = ? AND revision = ?
                    """,
                    (
                        state.connector_version,
                        state.profile_scope,
                        int(state.declared),
                        int(state.declaration_enabled_hint),
                        int(state.installed),
                        int(state.logged_in),
                        int(state.tested),
                        int(state.read_only),
                        int(state.prefill),
                        int(state.communication),
                        int(state.risk_paused),
                        canonical_json(list(state.declared_capabilities)),
                        canonical_json(list(state.tested_capabilities)),
                        state.last_success_at,
                        state.last_error_code,
                        state.last_observed_at,
                        state.revision,
                        state.platform_id,
                        expected_revision,
                    ),
                )
                if cursor.rowcount != 1:
                    latest = connection.execute(
                        """
                        SELECT revision FROM candidate_platform_capability_states
                        WHERE platform_id = ?
                        """,
                        (state.platform_id,),
                    ).fetchone()
                    raise CandidatePlatformCapabilityConflictError(
                        expected_revision,
                        int(latest[0]) if latest else 0,
                    )
                self._insert_event(connection, event)
        except sqlite3.IntegrityError as exc:
            raise CandidatePlatformCapabilityStateError(str(exc)) from exc
        return state

    def get(self, platform_id: str) -> CandidatePlatformCapabilityState | None:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT * FROM candidate_platform_capability_states
                WHERE platform_id = ?
                """,
                (platform_id.strip().casefold(),),
            ).fetchone()
        return self._state_from_row(row) if row is not None else None

    def list_states(self) -> list[CandidatePlatformCapabilityState]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT * FROM candidate_platform_capability_states
                ORDER BY platform_id
                """
            ).fetchall()
        return [self._state_from_row(row) for row in rows]

    def list_events(
        self,
        platform_id: str,
    ) -> list[CandidatePlatformCapabilityEvent]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT * FROM candidate_platform_capability_events
                WHERE platform_id = ?
                ORDER BY to_revision, event_id
                """,
                (platform_id.strip().casefold(),),
            ).fetchall()
        return [self._event_from_row(row) for row in rows]

