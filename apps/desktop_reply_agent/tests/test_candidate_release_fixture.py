from __future__ import annotations

import json
import sqlite3
from time import perf_counter

import pytest

from desktop_reply_agent.candidate_automation_store import CandidateAutomationStore
from desktop_reply_agent.candidate_communication_repository import (
    CandidateCommunicationRepository,
)
from desktop_reply_agent.candidate_evidence import CandidateEvidenceService
from desktop_reply_agent.candidate_interview_schedule_repository import (
    CandidateInterviewScheduleRepository,
)
from desktop_reply_agent.candidate_interview_scheduling_service import (
    CandidateInterviewSchedulingService,
)
from desktop_reply_agent.candidate_platform_capability_repository import (
    CandidatePlatformCapabilityRepository,
)
from desktop_reply_agent.candidate_release_fixture import (
    CandidateReleaseFixtureBuilder,
    candidate_release_business_summary,
    scan_candidate_release_safety,
)
from desktop_reply_agent.candidate_web_projection import CandidateWebProjection
from desktop_reply_agent.career_store import CAREER_SCHEMA_VERSION, CareerRepository
from desktop_reply_agent.opportunity_query_service import OpportunityQueryService
from desktop_reply_agent.source_document_repository import SourceDocumentRepository


def test_release_fixture_is_deterministic_complete_and_safe(tmp_path) -> None:
    manifests = []
    for database_name in ("release_a.sqlite3", "release_b.sqlite3"):
        database_path = tmp_path / database_name
        started_at = perf_counter()
        manifest = CandidateReleaseFixtureBuilder(database_path).build()
        elapsed_seconds = perf_counter() - started_at

        assert elapsed_seconds < 20
        assert manifest.career_schema_version == CAREER_SCHEMA_VERSION
        assert manifest.opportunity_count == 200
        assert manifest.document_count == 100
        assert manifest.company_count == 12
        assert manifest.interview_count == 12
        assert manifest.confirmed_candidate_evidence_count == 1
        assert manifest.rejected_candidate_evidence_count == 1
        assert manifest.company_conflict_count == 1
        assert manifest.stale_company_evidence_count == 1
        assert manifest.communication_draft_count == 1
        assert manifest.interview_conflict_count >= 1
        assert manifest.preparation_budget_count == 1
        assert manifest.platform_capability_state_count == 2
        assert manifest.available_platform_count == 1
        assert manifest.external_writes_enabled is False
        assert manifest.contains_private_paths is False

        repository = CareerRepository(database_path)
        health = repository.integrity_report()
        assert health["healthy"] is True
        assert health["schemaVersion"] == CAREER_SCHEMA_VERSION
        assert len(repository.list_opportunities()) == 200

        documents = SourceDocumentRepository(repository).list_documents(limit=150)
        assert len(documents) == 100
        assert all(document.source_path.startswith("fixture://") for document in documents)
        assert all(document.codex_access_granted is False for document in documents)

        interviews = CandidateInterviewScheduleRepository(
            database_path
        ).list_interview_events()
        assert len(interviews) == 12
        assert all(
            event.proposed_by == "hr"
            and event.confirmation_status == "pending_confirmation"
            and not event.confirmed_by
            for event in interviews
        )
        assert CandidateInterviewSchedulingService().detect_conflicts(interviews)
        assert len(
            CandidateInterviewScheduleRepository(database_path).list_budgets(
                profile_id="primary"
            )
        ) == 1

        evidence = CandidateEvidenceService(repository)
        confirmed = evidence.confirmed_snapshot(purpose="recruiter_chat")
        assert [item["claimId"] for item in confirmed["claims"]] == [
            "release_claim_confirmed"
        ]
        assert evidence.list(status="rejected")[0]["record"]["evidence_id"] == (
            "release_evidence_rejected"
        )

        company_repository = repository.company_research_v2()
        assert company_repository.get_conflict("release_company_conflict") is not None
        assert company_repository.get_evidence(
            "release_company_evidence_stale"
        ).verification_status == "stale"

        communications = CandidateCommunicationRepository(
            repository
        ).list_recent_drafts()
        assert len(communications) == 1
        assert communications[0].status == "local_draft"

        platform_states = CandidatePlatformCapabilityRepository(
            database_path
        ).list_states()
        assert [state.platform_id for state in platform_states] == ["boss", "zhilian"]
        assert [state.platform_id for state in platform_states if state.available] == [
            "zhilian"
        ]

        safety = scan_candidate_release_safety(database_path)
        assert safety.external_writes_enabled is False
        assert safety.contains_private_paths is False
        assert safety.application_commitment_count == 0
        assert safety.deterministic_fingerprint == manifest.safety_scan_fingerprint
        assert (
            candidate_release_business_summary(
                database_path
            ).deterministic_fingerprint
            == manifest.business_summary_fingerprint
        )

        projection_started_at = perf_counter()
        projection = CandidateWebProjection(
            repository,
            CandidateAutomationStore(
                database_path.with_name(f"{database_path.stem}_automation.sqlite3")
            ),
        ).snapshot()
        projection_seconds = perf_counter() - projection_started_at
        projection_bytes = len(
            json.dumps(
                projection,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
        )
        assert projection["snapshotContract"]["contractVersion"] == (
            "candidate_workspace_summary_v2"
        )
        assert projection_seconds < 2
        assert projection_bytes < 192 * 1024

        query_started_at = perf_counter()
        page = OpportunityQueryService(repository).query(
            sort=[{"field": "updatedAt", "direction": "desc"}],
            limit=50,
        )
        assert perf_counter() - query_started_at < 2
        assert page["totalCount"] == 200
        assert page["count"] == 50
        assert len(page["items"]) == 50
        manifests.append(manifest)

    assert manifests[0].to_dict() == manifests[1].to_dict()

    # Prove the safety result is data-derived: mutate only a disposable fixture
    # after all deterministic comparisons and require both violations to surface.
    unsafe_database = tmp_path / "release_a.sqlite3"
    with sqlite3.connect(unsafe_database) as connection:
        connection.execute(
            """
            CREATE TABLE release_safety_probe(
                external_write INTEGER NOT NULL,
                payload_json TEXT NOT NULL
            )
            """
        )
        connection.execute(
            """
            INSERT INTO release_safety_probe(external_write, payload_json)
            VALUES (1, '{"privatePath":"C:\\Users\\fixture\\resume.md"}')
            """
        )
    unsafe_scan = scan_candidate_release_safety(unsafe_database)
    assert unsafe_scan.external_writes_enabled is True
    assert unsafe_scan.contains_private_paths is True


def test_release_fixture_refuses_real_or_populated_database(tmp_path) -> None:
    database_path = tmp_path / "populated.sqlite3"
    repository = CareerRepository(database_path)
    repository.upsert_opportunity(
        CandidateReleaseFixtureBuilder._opportunity(0)
    )

    with pytest.raises(RuntimeError, match="empty isolated database"):
        CandidateReleaseFixtureBuilder(database_path).build()


@pytest.mark.parametrize(
    ("opportunity_count", "document_count", "interview_count"),
    ((199, 100, 12), (200, 99, 12), (200, 100, 1)),
)
def test_release_fixture_enforces_t014_minimums(
    tmp_path,
    opportunity_count: int,
    document_count: int,
    interview_count: int,
) -> None:
    with pytest.raises(ValueError):
        CandidateReleaseFixtureBuilder(tmp_path / "minimum.sqlite3").build(
            opportunity_count=opportunity_count,
            document_count=document_count,
            interview_count=interview_count,
        )
