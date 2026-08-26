from __future__ import annotations

from pathlib import Path
import sqlite3

import pytest

from desktop_reply_agent.candidate_interview_schedule_schema import (
    CANDIDATE_INTERVIEW_SCHEDULE_MIGRATION_NAME,
)
from desktop_reply_agent.candidate_platform_capability_models import (
    CANDIDATE_PLATFORM_CAPABILITY_MIGRATION_NAME,
    CandidatePlatformCapabilityAuthorizationError,
    CandidatePlatformCapabilityConflictError,
    CandidatePlatformCapabilityEvent,
)
from desktop_reply_agent.candidate_platform_capability_repository import (
    CandidatePlatformCapabilityRepository,
)
from desktop_reply_agent.candidate_platform_capability_schema import (
    apply_candidate_platform_capability_schema_v21,
    rollback_candidate_platform_capability_schema_v21,
    verify_candidate_platform_capability_schema,
)
from desktop_reply_agent.candidate_platform_capability_service import (
    RISK_CLEAR_CONFIRMATION,
    RISK_PAUSE_ERROR_CODES,
    CandidatePlatformCapabilityService,
)
from desktop_reply_agent.candidate_platform_connector import (
    PLATFORM_OPERATIONS,
    PlatformConnectorCapabilities,
    PlatformSessionSnapshot,
)
from desktop_reply_agent.career_store import CAREER_SCHEMA_VERSION, CareerRepository


NOW = "2026-08-01T08:00:00+08:00"


def _create_v20_database(path: Path, *, predecessor_name: str | None = None) -> None:
    migration_name = predecessor_name or CANDIDATE_INTERVIEW_SCHEDULE_MIGRATION_NAME
    with sqlite3.connect(path) as connection:
        connection.executescript(
            """
            CREATE TABLE schema_migrations (
                version INTEGER PRIMARY KEY,
                migration_name TEXT NOT NULL,
                applied_at TEXT NOT NULL
            );
            PRAGMA user_version = 20;
            """
        )
        connection.execute(
            """
            INSERT INTO schema_migrations(version, migration_name, applied_at)
            VALUES (20, ?, '2026-08-01T00:00:00Z')
            """,
            (migration_name,),
        )


@pytest.fixture()
def platform_capability_database(
    tmp_path: Path,
) -> tuple[Path, CandidatePlatformCapabilityRepository, CandidatePlatformCapabilityService]:
    path = tmp_path / "candidate_platform_capability.sqlite3"
    _create_v20_database(path)
    with sqlite3.connect(path) as connection:
        apply_candidate_platform_capability_schema_v21(connection)
    repository = CandidatePlatformCapabilityRepository(path)
    repository.verify_schema()
    return path, repository, CandidatePlatformCapabilityService(repository)


def _capabilities() -> PlatformConnectorCapabilities:
    return PlatformConnectorCapabilities(
        platform_id="zhilian_candidate",
        connector_version="1.0.0-preview",
        operations=tuple(sorted(PLATFORM_OPERATIONS)),
        read_only=True,
        project_profile_scope="project_browser_profile:zhilian_candidate",
        network_route_id="project_direct:zhilian_candidate",
        external_writes_enabled=False,
    )


def test_candidate_platform_rejects_non_direct_or_mismatched_network_route() -> None:
    for route_id in (
        "project_proxy:zhilian_candidate",
        "project_direct:boss_jobs_candidate",
        "project_shared",
    ):
        capabilities = PlatformConnectorCapabilities(
            platform_id="zhilian_candidate",
            connector_version="1.0.0-preview",
            operations=("login_status",),
            read_only=True,
            project_profile_scope="project_browser_profile:zhilian_candidate",
            network_route_id=route_id,
            external_writes_enabled=False,
        )
        with pytest.raises(ValueError, match="direct route"):
            capabilities.validate()


def _logged_in_snapshot() -> PlatformSessionSnapshot:
    return PlatformSessionSnapshot(
        platform_id="zhilian_candidate",
        profile_scope="project_browser_profile:zhilian_candidate",
        login_state="logged_in",
        observed_url="https://www.zhaopin.com/",
        observed_at=NOW,
        external_write_performed=False,
    )


def _declare_and_install(
    service: CandidatePlatformCapabilityService,
):
    declared = service.declare_from_manifest(
        platform_id="zhilian_candidate",
        connector_version="1.0.0-preview",
        declared_capabilities=tuple(PLATFORM_OPERATIONS),
        yaml_enabled_hint=True,
        observed_at=NOW,
    )
    installed = service.record_installed_connector(
        _capabilities(),
        expected_revision=declared.revision,
        observed_at=NOW,
    )
    return declared, installed


def test_v21_migration_requires_exact_v20_identity_and_records_exact_v21_identity(
    tmp_path: Path,
) -> None:
    path = tmp_path / "valid.sqlite3"
    _create_v20_database(path)

    with sqlite3.connect(path) as connection:
        apply_candidate_platform_capability_schema_v21(connection)
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 21
        assert connection.execute(
            "SELECT migration_name FROM schema_migrations WHERE version = 21"
        ).fetchone()[0] == CANDIDATE_PLATFORM_CAPABILITY_MIGRATION_NAME
        verify_candidate_platform_capability_schema(connection)

    wrong_path = tmp_path / "wrong_identity.sqlite3"
    _create_v20_database(wrong_path, predecessor_name="not_the_v20_migration")
    with sqlite3.connect(wrong_path) as connection:
        with pytest.raises(RuntimeError, match="exact v20 migration identity"):
            apply_candidate_platform_capability_schema_v21(connection)

    version_path = tmp_path / "wrong_version.sqlite3"
    _create_v20_database(version_path)
    with sqlite3.connect(version_path) as connection:
        connection.execute("PRAGMA user_version = 19")
        with pytest.raises(RuntimeError, match="exactly 20"):
            apply_candidate_platform_capability_schema_v21(connection)


def test_v21_rollback_is_explicit_destructive_and_returns_to_v20(tmp_path: Path) -> None:
    path = tmp_path / "rollback.sqlite3"
    _create_v20_database(path)
    with sqlite3.connect(path) as connection:
        apply_candidate_platform_capability_schema_v21(connection)
        with pytest.raises(PermissionError, match="discards platform capability"):
            rollback_candidate_platform_capability_schema_v21(connection)
        with pytest.raises(PermissionError):
            rollback_candidate_platform_capability_schema_v21(
                connection,
                allow_data_loss=True,
                authorization_phrase="wrong_phrase",
            )
        rollback_candidate_platform_capability_schema_v21(
            connection,
            allow_data_loss=True,
            authorization_phrase=(
                "ROLLBACK_CANDIDATE_PLATFORM_CAPABILITY_V21_TO_V20"
            ),
        )
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 20
        assert connection.execute(
            "SELECT migration_name FROM schema_migrations WHERE version = 20"
        ).fetchone()[0] == CANDIDATE_INTERVIEW_SCHEDULE_MIGRATION_NAME
        assert connection.execute(
            "SELECT COUNT(*) FROM schema_migrations WHERE version = 21"
        ).fetchone()[0] == 0


def test_yaml_enabled_is_only_a_hint_and_never_means_platform_available(
    platform_capability_database,
) -> None:
    _, _, service = platform_capability_database
    declared, installed = _declare_and_install(service)

    assert declared.declaration_enabled_hint is True
    assert declared.installed is False
    assert declared.available is False
    assert "not_installed" in declared.availability_reason_codes
    assert installed.installed is True
    assert installed.logged_in is False
    assert installed.available is False
    assert service.workspace()["policy"]["yamlEnabledDoesNotMeanAvailable"] is True


def test_capability_truth_advances_only_after_runtime_evidence(
    platform_capability_database,
) -> None:
    _, repository, service = platform_capability_database
    _, installed = _declare_and_install(service)
    logged_in = service.record_session_observation(
        _logged_in_snapshot(),
        expected_revision=installed.revision,
    )

    assert logged_in.logged_in is True
    assert logged_in.tested is False
    searched = service.record_operation_success(
        "zhilian_candidate",
        "search",
        expected_revision=logged_in.revision,
        succeeded_at=NOW,
    )
    detailed = service.record_operation_success(
        "zhilian_candidate",
        "detail",
        expected_revision=searched.revision,
        succeeded_at=NOW,
    )
    assert detailed.tested is True
    assert detailed.available is True
    assert detailed.prefill is False
    assert detailed.communication is False

    state = service.record_operation_success(
        "zhilian_candidate",
        "application_prefill_preview",
        expected_revision=detailed.revision,
        succeeded_at=NOW,
    )
    assert state.prefill is True
    for operation in ("inbox", "conversation_target", "reply_preview"):
        state = service.record_operation_success(
            "zhilian_candidate",
            operation,
            expected_revision=state.revision,
            succeeded_at=NOW,
        )
    assert state.communication is True
    assert state.external_writes_enabled is False
    assert [event.to_revision for event in repository.list_events("zhilian_candidate")] == list(
        range(1, state.revision + 1)
    )


def test_risk_pause_stops_availability_and_only_user_can_clear_it(
    platform_capability_database,
) -> None:
    _, _, service = platform_capability_database
    _, installed = _declare_and_install(service)
    state = service.record_session_observation(
        _logged_in_snapshot(),
        expected_revision=installed.revision,
    )
    state = service.record_operation_success(
        "zhilian_candidate",
        "search",
        expected_revision=state.revision,
        succeeded_at=NOW,
    )
    state = service.record_operation_success(
        "zhilian_candidate",
        "detail",
        expected_revision=state.revision,
        succeeded_at=NOW,
    )
    paused = service.record_operation_failure(
        "zhilian_candidate",
        "search",
        "verification_required",
        expected_revision=state.revision,
        risk_paused=True,
        observed_at=NOW,
    )

    assert paused.risk_paused is True
    assert paused.logged_in is False
    assert paused.available is False
    with pytest.raises(CandidatePlatformCapabilityAuthorizationError):
        service.clear_risk_pause(
            "zhilian_candidate",
            expected_revision=paused.revision,
            actor="connector",
            confirmation=RISK_CLEAR_CONFIRMATION,
            observed_at=NOW,
        )
    cleared = service.clear_risk_pause(
        "zhilian_candidate",
        expected_revision=paused.revision,
        actor="user",
        confirmation=RISK_CLEAR_CONFIRMATION,
        observed_at=NOW,
    )
    assert cleared.risk_paused is False
    assert cleared.logged_in is False
    assert cleared.last_error_code == "login_recheck_required"
    assert cleared.available is False


@pytest.mark.parametrize("error_code", sorted(RISK_PAUSE_ERROR_CODES))
def test_known_platform_risk_signal_forces_pause_without_caller_opt_in(
    platform_capability_database,
    error_code: str,
) -> None:
    _, _, service = platform_capability_database
    _, installed = _declare_and_install(service)
    logged_in = service.record_session_observation(
        _logged_in_snapshot(),
        expected_revision=installed.revision,
    )

    paused = service.record_operation_failure(
        "zhilian_candidate",
        "search",
        error_code,
        expected_revision=logged_in.revision,
        risk_paused=False,
        observed_at=NOW,
    )

    assert paused.risk_paused is True
    assert paused.logged_in is False
    assert paused.available is False


def test_connector_update_cannot_clear_existing_risk_pause(
    platform_capability_database,
) -> None:
    _, _, service = platform_capability_database
    _, installed = _declare_and_install(service)
    logged_in = service.record_session_observation(
        _logged_in_snapshot(),
        expected_revision=installed.revision,
    )
    paused = service.record_operation_failure(
        "zhilian_candidate",
        "search",
        "http_403",
        expected_revision=logged_in.revision,
        risk_paused=False,
        observed_at=NOW,
    )

    updated = service.declare_from_manifest(
        platform_id="zhilian_candidate",
        connector_version="2.0.0-preview",
        declared_capabilities=tuple(PLATFORM_OPERATIONS),
        yaml_enabled_hint=True,
        observed_at=NOW,
    )

    assert paused.risk_paused is True
    assert updated.risk_paused is True
    assert updated.available is False


def test_revision_conflicts_and_database_guards_are_fail_closed(
    platform_capability_database,
) -> None:
    path, repository, service = platform_capability_database
    declared, installed = _declare_and_install(service)

    with pytest.raises(CandidatePlatformCapabilityConflictError):
        service.record_installed_connector(
            _capabilities(),
            expected_revision=declared.revision,
            observed_at=NOW,
        )

    with sqlite3.connect(path) as connection:
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                """
                UPDATE candidate_platform_capability_states
                SET external_writes_enabled = 1, revision = revision + 1
                WHERE platform_id = 'zhilian_candidate'
                """
            )
        event_id = repository.list_events("zhilian_candidate")[0].event_id
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            connection.execute(
                "UPDATE candidate_platform_capability_events SET actor = 'user' WHERE event_id = ?",
                (event_id,),
            )
        with pytest.raises(sqlite3.IntegrityError, match="cannot be deleted"):
            connection.execute(
                "DELETE FROM candidate_platform_capability_states WHERE platform_id = 'zhilian_candidate'"
            )

    assert installed.revision == 2


def test_audit_event_rejects_private_local_locator() -> None:
    event = CandidatePlatformCapabilityEvent(
        event_id="evt_" + "a" * 32,
        platform_id="zhilian_candidate",
        action="operation_test_succeeded",
        actor="connector",
        from_revision=1,
        to_revision=2,
        payload={"evidence": r"C:\\Users\\candidate\\private_snapshot.html"},
        created_at=NOW,
    )

    with pytest.raises(ValueError, match="local path"):
        event.validate()


def test_v21_is_integrated_in_fresh_career_store_health_and_backup(
    tmp_path: Path,
) -> None:
    database_path = tmp_path / "career.sqlite3"
    repository = CareerRepository(database_path)
    capability_repository = CandidatePlatformCapabilityRepository(database_path)
    capability_repository.verify_schema()
    service = CandidatePlatformCapabilityService(capability_repository)
    declared = service.declare_from_manifest(
        platform_id="zhilian_candidate",
        connector_version="1.0.0-preview",
        declared_capabilities=tuple(PLATFORM_OPERATIONS),
        yaml_enabled_hint=True,
        observed_at=NOW,
    )

    report = repository.integrity_report()
    assert CAREER_SCHEMA_VERSION == 21
    assert report["schemaVersion"] == 21
    assert report["expectedSchemaVersion"] == 21
    assert report["healthy"] is True
    assert report["tableCounts"]["candidate_platform_capability_states"] == 1
    assert report["tableCounts"]["candidate_platform_capability_events"] == 1
    assert declared.available is False

    with sqlite3.connect(database_path) as connection:
        migrations = dict(
            connection.execute(
                "SELECT version, migration_name FROM schema_migrations WHERE version IN (20, 21)"
            ).fetchall()
        )
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 21
    assert migrations[20] == CANDIDATE_INTERVIEW_SCHEDULE_MIGRATION_NAME
    assert migrations[21] == CANDIDATE_PLATFORM_CAPABILITY_MIGRATION_NAME

    backup_path = tmp_path / "outputs" / "career_v21_backup.sqlite3"
    backup = repository.create_backup(backup_path)
    assert backup["schemaVersion"] == 21
    assert backup["sha256"]
    with sqlite3.connect(backup_path) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 21
        assert connection.execute(
            "SELECT COUNT(*) FROM candidate_platform_capability_states"
        ).fetchone()[0] == 1
        assert connection.execute(
            "SELECT migration_name FROM schema_migrations WHERE version = 21"
        ).fetchone()[0] == CANDIDATE_PLATFORM_CAPABILITY_MIGRATION_NAME
    assert CareerRepository(backup_path).integrity_report()["healthy"] is True


def test_career_store_v20_upgrade_creates_pre_v21_backup_with_exact_identity(
    tmp_path: Path,
) -> None:
    database_path = tmp_path / "career.sqlite3"
    CareerRepository(database_path)
    with sqlite3.connect(database_path) as connection:
        rollback_candidate_platform_capability_schema_v21(
            connection,
            allow_data_loss=True,
            authorization_phrase=(
                "ROLLBACK_CANDIDATE_PLATFORM_CAPABILITY_V21_TO_V20"
            ),
        )
        connection.execute(
            """
            INSERT OR REPLACE INTO candidate_profiles(
                profile_id, payload_json, updated_at
            ) VALUES ('pre_v21_profile', '{}', ?)
            """,
            (NOW,),
        )
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 20
        assert connection.execute(
            "SELECT 1 FROM sqlite_master WHERE name = 'candidate_platform_capability_states'"
        ).fetchone() is None

    migrated = CareerRepository(database_path)
    assert migrated.integrity_report()["schemaVersion"] == 21
    with sqlite3.connect(database_path) as connection:
        assert connection.execute(
            "SELECT migration_name FROM schema_migrations WHERE version = 21"
        ).fetchone()[0] == CANDIDATE_PLATFORM_CAPABILITY_MIGRATION_NAME
        assert connection.execute(
            "SELECT COUNT(*) FROM candidate_profiles WHERE profile_id = 'pre_v21_profile'"
        ).fetchone()[0] == 1

    backups = list((tmp_path / "backups").glob("career_before_v21_*.sqlite3"))
    assert len(backups) == 1
    with sqlite3.connect(backups[0]) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 20
        assert connection.execute(
            "SELECT migration_name FROM schema_migrations WHERE version = 20"
        ).fetchone()[0] == CANDIDATE_INTERVIEW_SCHEDULE_MIGRATION_NAME
        assert connection.execute(
            "SELECT 1 FROM schema_migrations WHERE version = 21"
        ).fetchone() is None
        assert connection.execute(
            "SELECT 1 FROM sqlite_master WHERE name = 'candidate_platform_capability_states'"
        ).fetchone() is None
        assert connection.execute(
            "SELECT COUNT(*) FROM candidate_profiles WHERE profile_id = 'pre_v21_profile'"
        ).fetchone()[0] == 1
