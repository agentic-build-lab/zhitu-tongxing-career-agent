from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
import sqlite3
from typing import Any, Callable, Iterator

from .career_agent_gateway import CareerAgentGateway
from .candidate_automation_status_reader import (
    read_automation_master_switch_status,
)
from .codex_control import WORK_TYPE_RISK
from .career_store import (
    CAREER_HEALTH_TABLES,
    CAREER_SCHEMA_VERSION,
    CareerRepository,
)
from .sqlite_read_only_connection import (
    VerifiedSQLiteReadOnlyConnection,
    open_sqlite_read_only,
    sqlite_read_only_connection,
    verify_sqlite_read_only_snapshot,
)


READ_ONLY_GATEWAY_METHODS = frozenset(
    {
        "application_draft",
        "application_drafts",
        "application_readiness",
        "company_candidate_brief",
        "company_research_evidence",
        "company_research_plan",
        "interview_context",
        "interview_session",
        "interview_sessions",
        "job",
        "job_decision_dossier",
        "job_filter_preset",
        "job_filter_presets",
        "job_requirements",
        "jobs",
        "jobs_query",
        "learning_brief",
        "learning_detail",
        "learning_gaps",
        "learning_plans",
        "offer_calculate",
        "offer_compare",
        "offer_package",
        "offer_packages",
        "offer_version",
        "portfolio_plan",
        "profile",
        "resume_diff",
        "resume_documents",
        "resume_revision",
        "resume_revisions",
        "requirement_intelligence_market",
        "requirement_intelligence_workspace",
        "source_document_context",
        "source_documents",
        "strategy",
        "workflow_plan",
    }
)

READ_ONLY_CONTROL_METHODS = frozenset({"get", "list", "list_artifacts"})


class CareerDatabaseReadOnlyError(RuntimeError):
    """Stable, path-free failure returned by the read-only career boundary."""

    _MESSAGES = {
        "not_initialized": "career database is not initialized",
        "upgrade_required": "career database upgrade is required before reading",
        "incompatible_schema": "career database schema is newer than this application",
        "incomplete_schema": "career database schema is incomplete",
        "unhealthy": "career database integrity check failed",
        "unavailable": "career database is unavailable",
        "read_failed": "career database read failed",
    }

    def __init__(self, state: str) -> None:
        normalized = state if state in self._MESSAGES else "unavailable"
        self.state = normalized
        super().__init__(f"{normalized}: {self._MESSAGES[normalized]}")


class ReadOnlyCareerRepository(CareerRepository):
    """Career repository connection contract that can never create or mutate SQLite."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)

    def _connect(self) -> VerifiedSQLiteReadOnlyConnection:
        return VerifiedSQLiteReadOnlyConnection(
            self.path,
            timeout=5.0,
            foreign_keys=True,
        )

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        with sqlite_read_only_connection(
            self.path,
            timeout=5.0,
            foreign_keys=True,
        ) as connection:
            yield connection


class _ReadOnlyCodexControlReader:
    def __init__(self, owner: CareerDatabaseReadOnlyReader) -> None:
        self._owner = owner

    def __getattr__(self, name: str) -> Callable[..., Any]:
        if name not in READ_ONLY_CONTROL_METHODS:
            raise AttributeError(f"read-only control method is not allowed: {name}")

        def invoke(*args: Any, **kwargs: Any) -> Any:
            return self._owner._invoke_control(name, *args, **kwargs)

        return invoke


class CareerDatabaseReadOnlyReader:
    """Fail-closed MCP reader for one existing, current career database."""

    def __init__(self, database_path: Path) -> None:
        self.database_path = Path(database_path)
        self.control = _ReadOnlyCodexControlReader(self)

    @staticmethod
    def _health_payload(
        state: str,
        *,
        initialized: bool,
        schema_version: int | None = None,
        quick_check_passed: bool = False,
        foreign_key_violation_count: int = 0,
        journal_mode: str = "",
        database_size_bytes: int = 0,
        table_counts: dict[str, int] | None = None,
    ) -> dict[str, Any]:
        return {
            "state": state,
            "healthy": state == "ready",
            "initialized": initialized,
            "readOnly": True,
            "schemaVersion": schema_version,
            "expectedSchemaVersion": CAREER_SCHEMA_VERSION,
            "upgradeRequired": state == "upgrade_required",
            "quickCheckPassed": quick_check_passed,
            "foreignKeyViolationCount": foreign_key_violation_count,
            "journalMode": journal_mode,
            "databaseSizeBytes": max(0, int(database_size_bytes)),
            "tableCounts": table_counts or {},
        }

    def database_health(self) -> dict[str, Any]:
        if not self.database_path.is_file():
            return self._health_payload(
                "not_initialized",
                initialized=False,
            )

        connection: sqlite3.Connection | None = None
        snapshot = None
        try:
            connection, snapshot = open_sqlite_read_only(
                self.database_path,
                timeout=5.0,
                foreign_keys=True,
            )

            def checked(payload: dict[str, Any]) -> dict[str, Any]:
                verify_sqlite_read_only_snapshot(
                    self.database_path,
                    snapshot=snapshot,
                )
                return payload

            schema_version = int(
                connection.execute("PRAGMA user_version").fetchone()[0]
            )
            if schema_version < CAREER_SCHEMA_VERSION:
                return checked(
                    self._health_payload(
                        "upgrade_required",
                        initialized=True,
                        schema_version=schema_version,
                    )
                )
            if schema_version > CAREER_SCHEMA_VERSION:
                return checked(
                    self._health_payload(
                        "incompatible_schema",
                        initialized=True,
                        schema_version=schema_version,
                    )
                )

            table_names = {
                str(row[0])
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                ).fetchall()
            }
            if not set(CAREER_HEALTH_TABLES).issubset(table_names):
                return checked(
                    self._health_payload(
                        "incomplete_schema",
                        initialized=True,
                        schema_version=schema_version,
                    )
                )

            quick_check_passed = [
                str(row[0])
                for row in connection.execute("PRAGMA quick_check(1)").fetchall()
            ] == ["ok"]
            foreign_key_violation_count = len(
                connection.execute("PRAGMA foreign_key_check").fetchall()
            )
            journal_mode = str(
                connection.execute("PRAGMA journal_mode").fetchone()[0]
            )
            table_counts = {
                table_name: int(
                    connection.execute(
                        f"SELECT COUNT(*) FROM {table_name}"
                    ).fetchone()[0]
                )
                for table_name in CAREER_HEALTH_TABLES
            }
            size_bytes = sum(
                path.stat().st_size
                for path in (
                    self.database_path,
                    self.database_path.with_name(
                        f"{self.database_path.name}-wal"
                    ),
                    self.database_path.with_name(
                        f"{self.database_path.name}-shm"
                    ),
                )
                if path.exists()
            )
            state = (
                "ready"
                if quick_check_passed and foreign_key_violation_count == 0
                else "unhealthy"
            )
            return checked(
                self._health_payload(
                    state,
                    initialized=True,
                    schema_version=schema_version,
                    quick_check_passed=quick_check_passed,
                    foreign_key_violation_count=foreign_key_violation_count,
                    journal_mode=journal_mode,
                    database_size_bytes=size_bytes,
                    table_counts=table_counts,
                )
            )
        except (OSError, sqlite3.Error):
            return self._health_payload(
                "unavailable",
                initialized=True,
            )
        finally:
            if connection is not None:
                connection.close()

    def _require_gateway(self) -> CareerAgentGateway:
        health = self.database_health()
        state = str(health["state"])
        if state != "ready":
            raise CareerDatabaseReadOnlyError(state)
        repository = ReadOnlyCareerRepository(self.database_path)
        return CareerAgentGateway(
            self.database_path,
            repository=repository,
        )

    @staticmethod
    def _unavailable_status(health: dict[str, Any]) -> dict[str, Any]:
        state = str(health["state"])
        return {
            "service": "career_agent",
            "contractVersion": "1.0",
            "status": state,
            "ready": False,
            "callerCanPerformExternalWrites": False,
            "externalWriteCapabilityScope": "caller",
            "liveExternalWritesEnabled": False,
            "automationMasterSwitch": {
                "enabled": False,
                "effective": False,
                "mode": "read_only",
                "readOnlyWhenOff": True,
                "blockers": ["career_database_unavailable"],
            },
            "jobCount": 0,
            "workItemCount": 0,
            "database": health,
        }

    def status(self) -> dict[str, Any]:
        health = self.database_health()
        if health["state"] != "ready":
            return self._unavailable_status(health)
        try:
            repository = ReadOnlyCareerRepository(self.database_path)
            with repository._connection() as connection:
                job_count = int(
                    connection.execute(
                        "SELECT COUNT(*) FROM job_opportunities"
                    ).fetchone()[0]
                )
                work_item_count = int(
                    connection.execute(
                        "SELECT COUNT(*) FROM codex_work_items"
                    ).fetchone()[0]
                )
                queue_rows = connection.execute(
                    """
                    SELECT status, COUNT(*) AS item_count
                    FROM codex_work_items
                    GROUP BY status
                    """
                ).fetchall()
        except (OSError, sqlite3.Error):
            unavailable = self._health_payload(
                "unavailable",
                initialized=True,
                schema_version=int(health["schemaVersion"]),
            )
            return self._unavailable_status(unavailable)
        queue_counts = {
            str(row["status"]): int(row["item_count"])
            for row in queue_rows
        }
        capabilities = {
            "readProfile": True,
            "readJobs": True,
            "archiveJobs": True,
            "importSourcedPublicJobs": True,
            "readDecisionDossier": True,
            "recordJobDetails": True,
            "planJobPortfolio": True,
            "readSkillGaps": True,
            "manageResearchWork": True,
            "createDrafts": True,
            "candidatePlatformPlugins": True,
            "applicationBrowserPreview": True,
            "applicationOneTimeApprovalGrants": True,
            "applicationBoundedAutomationCampaigns": True,
            "resumeStudio": True,
            "jobSpecificResumeDeliveryArtifacts": True,
            "resumeDeliveryInventoryPlanning": True,
            "resumeCapacityAutoEvictionLiveVerified": False,
            "recruiterResumeAttachmentPlanning": True,
            "recruiterResumeAttachmentLiveVerified": False,
            "interviewLab": True,
            "interviewPolicyCommitmentSaga": True,
            "recruiterReadOnlySnapshotContract": True,
            "recruiterPlatformAdapters": False,
            "recruiterStablePlatformAccountBinding": False,
            "recruiterLiveExternalActions": False,
            "offerDesk": True,
            "sourceDocumentWorkspace": True,
            "codexDocumentProposals": True,
            "learningCenter": True,
            "compactContextFingerprints": True,
            "manageAutomationMasterSwitch": True,
            "approveDrafts": False,
            "sendMessages": False,
            "submitApplications": False,
        }
        master_switch = read_automation_master_switch_status(
            self.database_path
        )
        return {
            "service": "career_agent",
            "contractVersion": "1.0",
            "status": "ready",
            "ready": True,
            "callerCanPerformExternalWrites": False,
            "externalWriteCapabilityScope": "caller",
            "liveExternalWritesEnabled": master_switch["enabled"],
            "automationMasterSwitch": master_switch,
            "capabilities": capabilities,
            "jobCount": job_count,
            "workItemCount": work_item_count,
            "control": {
                "orchestrationMode": "codex_first",
                "primaryReasoner": "codex",
                "fallbackReasoners": ["deepseek", "zhipu"],
                "callerCanPerformExternalWrites": False,
                "externalWriteCapabilityScope": "caller",
                "liveExternalWritesEnabled": master_switch["enabled"],
                "automationMasterSwitch": master_switch,
                "supportedWorkTypes": WORK_TYPE_RISK,
                "queue": {
                    status: queue_counts.get(status, 0)
                    for status in (
                        "pending",
                        "claimed",
                        "completed",
                        "failed",
                        "cancelled",
                        "dead_letter",
                    )
                },
            },
            "database": health,
        }

    def _invoke(self, name: str, *args: Any, **kwargs: Any) -> Any:
        try:
            return getattr(self._require_gateway(), name)(*args, **kwargs)
        except CareerDatabaseReadOnlyError:
            raise
        except sqlite3.Error:
            raise CareerDatabaseReadOnlyError("read_failed") from None

    def _invoke_control(self, name: str, *args: Any, **kwargs: Any) -> Any:
        try:
            control = self._require_gateway().control
            return getattr(control, name)(*args, **kwargs)
        except CareerDatabaseReadOnlyError:
            raise
        except sqlite3.Error:
            raise CareerDatabaseReadOnlyError("read_failed") from None

    def __getattr__(self, name: str) -> Callable[..., Any]:
        if name not in READ_ONLY_GATEWAY_METHODS:
            raise AttributeError(f"read-only gateway method is not allowed: {name}")

        def invoke(*args: Any, **kwargs: Any) -> Any:
            return self._invoke(name, *args, **kwargs)

        return invoke
