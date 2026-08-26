from __future__ import annotations

import sqlite3

import pytest

from desktop_reply_agent.application_draft import ApplicationDraftService
from desktop_reply_agent.career_analysis import analyze_opportunity
from desktop_reply_agent.career_models import (
    ApplicationDraft,
    ApplicationStatus,
    CandidateProfile,
    CareerScoringSettings,
    JobOpportunity,
    application_draft_content_hash,
    candidate_preferences_fingerprint,
    candidate_profile_fingerprint,
    opportunity_source_fingerprint,
)
from desktop_reply_agent.career_store import CAREER_SCHEMA_VERSION, CareerRepository
from desktop_reply_agent.company_research import CompanyResearchService
from desktop_reply_agent.candidate_platform_capability_schema import (
    rollback_candidate_platform_capability_schema_v21,
)


def _rollback_v21(connection: sqlite3.Connection) -> None:
    rollback_candidate_platform_capability_schema_v21(
        connection,
        allow_data_loss=True,
        authorization_phrase=(
            "ROLLBACK_CANDIDATE_PLATFORM_CAPABILITY_V21_TO_V20"
        ),
    )


def test_newer_schema_is_rejected_without_writes_or_backup(tmp_path) -> None:
    database_path = tmp_path / "career.sqlite3"
    with sqlite3.connect(database_path) as connection:
        connection.execute("CREATE TABLE future_sentinel(value TEXT NOT NULL)")
        connection.execute("INSERT INTO future_sentinel VALUES ('preserve-me')")
        connection.execute(f"PRAGMA user_version = {CAREER_SCHEMA_VERSION + 1}")
    before = {
        path.name: (path.read_bytes(), path.stat().st_mtime_ns)
        for path in tmp_path.iterdir()
        if path.is_file()
    }

    with pytest.raises(RuntimeError, match="schema is newer"):
        CareerRepository(database_path)

    after = {
        path.name: (path.read_bytes(), path.stat().st_mtime_ns)
        for path in tmp_path.iterdir()
        if path.is_file()
    }
    assert after == before
    assert not (tmp_path / "backups").exists()
    with sqlite3.connect(database_path) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == (
            CAREER_SCHEMA_VERSION + 1
        )
        assert connection.execute(
            "SELECT value FROM future_sentinel"
        ).fetchone()[0] == "preserve-me"


def test_career_repository_round_trip_and_cascade(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    profile = CandidateProfile(
        display_name="测试用户",
        target_roles=["AI工程师"],
        preferred_cities=["上海"],
        skills=["Python", "PyTorch"],
    )
    repository.save_profile(profile)
    job = JobOpportunity(
        "job_a",
        company_name="甲公司",
        job_title="AI工程师",
        status=ApplicationStatus.HR_CHAT,
        jd_text="熟悉Python和PyTorch",
        next_action="确认一面时间",
    )
    repository.upsert_opportunity(job)
    repository.save_assessment(analyze_opportunity(profile, job))
    repository.add_event("job_a", "hr_message", "HR邀请一面")

    loaded_profile = repository.load_profile()
    loaded_job = repository.get_opportunity("job_a")

    assert loaded_profile.preferred_cities == ["上海"]
    assert loaded_job is not None
    assert loaded_job.status is ApplicationStatus.HR_CHAT
    assert repository.get_assessment("job_a") is not None
    assert repository.list_events("job_a")[0].note == "HR邀请一面"

    repository.delete_opportunity("job_a")
    assert repository.get_assessment("job_a") is None
    assert repository.list_events("job_a") == []


def test_updating_opportunity_preserves_created_at(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    job = JobOpportunity("job_a", company_name="甲公司", job_title="工程师")
    original_created_at = job.created_at
    repository.upsert_opportunity(job)
    job.status = ApplicationStatus.APPLIED
    repository.upsert_opportunity(job)

    loaded = repository.get_opportunity("job_a")

    assert loaded is not None
    assert loaded.created_at == original_created_at
    assert loaded.status is ApplicationStatus.APPLIED


def test_saving_unchanged_opportunity_preserves_version_timestamp(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.upsert_opportunity(
        JobOpportunity(
            "job_a",
            company_name="甲公司",
            job_title="AI工程师",
            jd_text="负责AI Agent系统设计、工具调用、任务恢复、质量评测与安全审计。" * 3,
        )
    )
    existing = repository.get_opportunity("job_a")
    assert existing is not None

    reconstructed = JobOpportunity.from_dict(existing.to_dict())
    repository.upsert_opportunity(reconstructed)

    saved = repository.get_opportunity("job_a")
    assert saved is not None
    assert saved.created_at == existing.created_at
    assert saved.updated_at == existing.updated_at


def test_scoring_settings_round_trip(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    settings = CareerScoringSettings(
        fit_weight=30,
        salary_weight=30,
        company_weight=15,
        competition_weight=5,
        long_term_weight=20,
        unknown_salary_score=25,
        manual_priority_weight=10,
    )

    repository.save_scoring_settings(settings)
    loaded = repository.load_scoring_settings()

    assert loaded.salary_weight == 30
    assert loaded.long_term_weight == 20
    assert loaded.unknown_salary_score == 25
    assert loaded.manual_priority_weight == 10


def test_saving_unchanged_profile_does_not_make_derivations_stale(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    profile = CandidateProfile(
        education="本科",
        major="自动化",
        target_roles=["AI工程师"],
        skills=["Python"],
        projects="Agent项目",
        career_goal="从事AI应用工程",
    )
    repository.save_profile(profile)
    first_updated_at = profile.updated_at

    unchanged = repository.load_profile()
    repository.save_profile(unchanged)

    assert unchanged.updated_at == first_updated_at
    assert repository.load_profile().updated_at == first_updated_at


def test_profile_compare_and_swap_rejects_stale_writer(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.save_profile(
        CandidateProfile(
            display_name="Alice",
            target_roles=["AI Engineer"],
            preferred_industries=["Software"],
            skills=["Python"],
        )
    )
    stale_edit = repository.load_profile()
    stale_fingerprint = candidate_preferences_fingerprint(stale_edit)

    concurrent_edit = repository.load_profile()
    concurrent_edit.skills.append("RAG")
    concurrent_edit.projects = "Grounded agent project"
    repository.save_profile(concurrent_edit)

    stale_edit.target_roles = ["AI Solutions Engineer"]
    stale_edit.preferred_industries = ["Restaurant"]
    saved = repository.save_profile_if_current(stale_edit, stale_fingerprint)

    current = repository.load_profile()
    assert saved is False
    assert current.target_roles == ["AI Engineer"]
    assert current.preferred_industries == ["Software"]
    assert current.skills == ["Python", "RAG"]
    assert current.projects == "Grounded agent project"


def test_profile_compare_and_swap_semantic_noop_preserves_timestamp(
    tmp_path,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.save_profile(
        CandidateProfile(
            display_name="Alice",
            target_roles=["AI Solutions Engineer"],
            preferred_industries=["Restaurant"],
            salary_min_k=10,
            salary_max_k=30,
            salary_target_min_k=15,
            salary_target_max_k=25,
        )
    )
    current = repository.load_profile()
    original_updated_at = current.updated_at
    expected_fingerprint = candidate_preferences_fingerprint(current)
    semantically_identical = CandidateProfile.from_dict(current.to_dict())

    saved = repository.save_profile_if_current(
        semantically_identical,
        expected_fingerprint,
    )

    assert saved is True
    assert semantically_identical.updated_at == original_updated_at
    assert repository.load_profile().updated_at == original_updated_at


def test_preference_cas_never_accepts_a_facts_fingerprint(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.save_profile(
        CandidateProfile(
            display_name="Alice",
            skills=["Python"],
            target_roles=["AI Engineer"],
        )
    )
    stale = repository.load_profile()
    facts_fingerprint = candidate_profile_fingerprint(stale)

    concurrent = repository.load_profile()
    concurrent.target_roles = ["Agent Engineer"]
    repository.save_profile(concurrent)
    assert candidate_profile_fingerprint(repository.load_profile()) == (
        facts_fingerprint
    )

    stale.target_roles = ["ML Engineer"]
    assert repository.save_profile_if_current(stale, facts_fingerprint) is False
    assert repository.load_profile().target_roles == ["Agent Engineer"]


def test_database_health_and_consistent_backup(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.upsert_opportunity(
        JobOpportunity("job_backup", company_name="甲公司", job_title="工程师")
    )
    destination = tmp_path / "outputs" / "career_backup.sqlite3"

    health = repository.integrity_report()
    backup = repository.create_backup(destination)
    restored = CareerRepository(destination)

    assert health["healthy"] is True
    assert health["schemaVersion"] == health["expectedSchemaVersion"]
    assert health["tableCounts"]["companies"] == 1
    assert backup["sha256"]
    assert restored.get_opportunity("job_backup") is not None
    assert restored.integrity_report()["healthy"] is True


def test_v5_draft_context_is_backfilled_but_legacy_approval_is_fail_closed(
    tmp_path,
) -> None:
    database_path = tmp_path / "career.sqlite3"
    repository = CareerRepository(database_path)
    opportunity = JobOpportunity(
        "job_a",
        company_name="甲公司",
        job_title="AI工程师",
        source_url="https://example.com/jobs/a",
    )
    repository.upsert_opportunity(opportunity)
    content_hash = application_draft_content_hash("旧版简历", "旧版消息")
    source_fingerprint = opportunity_source_fingerprint(opportunity)
    profile_fingerprint = candidate_profile_fingerprint(repository.load_profile())
    context_fingerprint = repository.analysis_context_fingerprint("job_a")
    repository.save_application_draft(
        ApplicationDraft(
            draft_id="legacy_approved",
            opportunity_id="job_a",
            resume_markdown="旧版简历",
            message_draft="旧版消息",
            status="approved",
            content_hash=content_hash,
            source_fingerprint=source_fingerprint,
            profile_fingerprint=profile_fingerprint,
            analysis_context_fingerprint=context_fingerprint,
            approved_content_hash=content_hash,
            approved_source_fingerprint=source_fingerprint,
            approved_profile_fingerprint=profile_fingerprint,
            approved_analysis_context_fingerprint=context_fingerprint,
            approved_at="2026-07-01T00:00:00+00:00",
        )
    )

    with sqlite3.connect(database_path) as connection:
        _rollback_v21(connection)
        connection.executescript(
            """
            PRAGMA foreign_keys = OFF;
            ALTER TABLE application_drafts RENAME TO application_drafts_v6;
            CREATE TABLE application_drafts (
                draft_id TEXT PRIMARY KEY,
                opportunity_id TEXT NOT NULL,
                resume_markdown TEXT NOT NULL,
                message_draft TEXT NOT NULL,
                status TEXT NOT NULL,
                approval_note TEXT NOT NULL,
                content_hash TEXT NOT NULL DEFAULT '',
                source_fingerprint TEXT NOT NULL DEFAULT '',
                profile_fingerprint TEXT NOT NULL DEFAULT '',
                approved_content_hash TEXT NOT NULL DEFAULT '',
                approved_source_fingerprint TEXT NOT NULL DEFAULT '',
                approved_profile_fingerprint TEXT NOT NULL DEFAULT '',
                approved_at TEXT NOT NULL DEFAULT '',
                version INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            INSERT INTO application_drafts(
                draft_id, opportunity_id, resume_markdown, message_draft,
                status, approval_note, content_hash, source_fingerprint,
                profile_fingerprint, approved_content_hash,
                approved_source_fingerprint, approved_profile_fingerprint,
                approved_at, version, created_at, updated_at
            )
            SELECT
                draft_id, opportunity_id, resume_markdown, message_draft,
                status, approval_note, content_hash, source_fingerprint,
                profile_fingerprint, approved_content_hash,
                approved_source_fingerprint, approved_profile_fingerprint,
                approved_at, version, created_at, updated_at
            FROM application_drafts_v6;
            DROP TABLE application_drafts_v6;
            PRAGMA user_version = 5;
            """
        )

    migrated = CareerRepository(database_path)
    stored = migrated.get_application_draft("legacy_approved")
    assert stored is not None
    assert stored.analysis_context_fingerprint == (
        migrated.analysis_context_fingerprint("job_a")
    )
    assert stored.approved_analysis_context_fingerprint == ""
    payload = ApplicationDraftService(migrated).get("legacy_approved")
    assert payload["analysisContextCurrent"] is True
    assert payload["approvalCurrent"] is False
    assert migrated.integrity_report()["schemaVersion"] == CAREER_SCHEMA_VERSION


def test_v6_migration_isolates_legacy_name_scoped_company_evidence(
    tmp_path,
) -> None:
    database_path = tmp_path / "career.sqlite3"
    repository = CareerRepository(database_path)
    for job_id in ("job_a", "job_b"):
        repository.upsert_opportunity(
            JobOpportunity(
                job_id,
                company_name="同名科技",
                job_title="AI工程师",
            )
        )
    service = CompanyResearchService(repository)
    recorded = service.record(
        opportunity_id="job_a",
        category="company_stage",
        source_url="https://example.com/company-stage",
        source_title="公司阶段资料",
        summary="甲主体处于成长期。",
        confidence=80,
        claim_type="verified_fact",
    )["evidence"]

    with sqlite3.connect(database_path) as connection:
        _rollback_v21(connection)
        connection.execute(
            """
            UPDATE company_research_evidence
            SET scope = 'company', company_key = '同名科技'
            WHERE evidence_id = ?
            """,
            (recorded["evidence_id"],),
        )
        connection.executescript(
            """
            DELETE FROM schema_migrations WHERE version = 7;
            PRAGMA user_version = 6;
            """
        )

    migrated = CareerRepository(database_path)
    own_context = migrated.list_research_evidence_context("job_a")

    assert migrated.integrity_report()["schemaVersion"] == CAREER_SCHEMA_VERSION
    assert len(own_context) == 1
    assert own_context[0].evidence_id == recorded["evidence_id"]
    assert own_context[0].scope == "job"
    assert own_context[0].company_key == ""
    assert migrated.list_research_evidence_context("job_b") == []
    assert migrated.integrity_report()["tableCounts"]["companies"] == 2
    with sqlite3.connect(database_path) as connection:
        migration = connection.execute(
            "SELECT migration_name FROM schema_migrations WHERE version = 7"
        ).fetchone()
        company_keys = {
            row[0]
            for row in connection.execute(
                "SELECT company_key FROM companies ORDER BY company_key"
            ).fetchall()
        }
    assert migration == ("stable_company_identity_isolation",)
    assert company_keys == {"job:job_a", "job:job_b"}
    assert list(
        (tmp_path / "backups").glob(
            f"career_before_v{CAREER_SCHEMA_VERSION}_*.sqlite3"
        )
    )

    repeated = CompanyResearchService(migrated).record(
        opportunity_id="job_a",
        category="company_stage",
        source_url="https://example.com/company-stage",
        source_title="公司阶段资料",
        summary="甲主体处于成长期。",
        confidence=80,
        claim_type="verified_fact",
    )["evidence"]
    assert repeated["evidence_id"] == recorded["evidence_id"]
    assert len(migrated.list_research_evidence("job_a")) == 1
