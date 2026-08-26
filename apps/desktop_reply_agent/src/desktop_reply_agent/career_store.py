from __future__ import annotations

from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
from typing import Any, Iterator
from uuid import uuid4

from .candidate_location_schema import apply_candidate_location_schema_v13
from .candidate_communication_schema import apply_candidate_communication_schema_v19
from .candidate_interview_schedule_schema import (
    apply_candidate_interview_schedule_schema_v20,
)
from .candidate_platform_capability_schema import (
    apply_candidate_platform_capability_schema_v21,
)
from .company_research_v2_schema import apply_company_research_v2_schema_v14
from .candidate_contribution_hypothesis_schema import (
    apply_candidate_contribution_hypothesis_schema_v17,
)
from .source_document_lifecycle_schema import (
    apply_source_document_lifecycle_schema_v15,
)
from .source_document_multimodal_schema import (
    apply_source_document_multimodal_schema_v16,
)
from .resume_product_schema import apply_resume_product_schema_v18
from .career_models import (
    CANDIDATE_PREFERENCE_FIELDS,
    ApplicationEvent,
    ApplicationDraft,
    ApplicationStatus,
    CandidateClaim,
    CandidateEvidenceRecord,
    CandidateEvidenceStatus,
    CandidatePreferences,
    CandidateProfile,
    CareerScoringSettings,
    CompanyResearchEvidence,
    CodexArtifact,
    CodexAuditEvent,
    CodexWorkItem,
    JobRequirement,
    JobOpportunity,
    OpportunityAssessment,
    assessment_input_fingerprint as build_assessment_input_fingerprint,
    analysis_context_fingerprint as build_analysis_context_fingerprint,
    application_draft_content_hash,
    candidate_preferences_fingerprint,
    candidate_profile_fingerprint,
    company_scope_key,
    confirmed_candidate_evidence_fingerprint as build_confirmed_candidate_evidence_fingerprint,
    opportunity_source_fingerprint,
    stable_company_scope_key,
)
from .config import app_data_directory


CAREER_SCHEMA_VERSION = 21
CAREER_HEALTH_TABLES = (
    "companies",
    "candidate_preferences",
    "candidate_preference_drafts",
    "candidate_preference_history",
    "candidate_preference_presets",
    "candidate_preference_audit_events",
    "candidate_company_research_policies",
    "recruitment_process_preferences",
    "candidate_location_anchors",
    "candidate_location_private_values",
    "preferred_regions",
    "commute_preferences",
    "opportunity_locations",
    "commute_assessments",
    "candidate_location_storage_authorizations",
    "route_authorizations",
    "location_privacy_audit_events",
    "candidate_saved_job_filters",
    "candidate_evidence_records",
    "candidate_claims",
    "job_opportunities",
    "company_research_evidence",
    "company_entities",
    "opportunity_company_entity_bindings",
    "company_research_runs_v2",
    "company_research_evidence_v2",
    "company_research_conflicts_v2",
    "company_research_dimension_states_v2",
    "company_360_snapshots_v2",
    "company_research_v2_audit_events",
    "job_requirements",
    "application_drafts",
    "resume_documents",
    "resume_revisions",
    "interview_sessions",
    "interview_questions",
    "interview_turns",
    "interview_evaluations",
    "interview_session_reports",
    "offer_packages",
    "offer_versions",
    "offer_term_claims",
    "offer_term_resolutions",
    "offer_scenarios",
    "offer_decision_preferences",
    "source_documents",
    "source_document_segments",
    "document_analysis_runs",
    "offer_claim_source_anchors",
    "source_document_lifecycle_states",
    "source_document_retention_policies",
    "source_document_purge_reports",
    "source_document_artifact_invalidations",
    "source_document_minimal_audit_records",
    "source_document_lifecycle_audit_events",
    "source_document_image_analysis_authorizations",
    "source_document_multimodal_ingestion_runs",
    "source_document_structure_segments_v2",
    "source_document_ocr_spans_v2",
    "source_document_visual_inference_drafts_v2",
    "source_document_multimodal_audit_events",
    "candidate_contribution_hypotheses",
    "candidate_contribution_hypothesis_scopes",
    "candidate_hypothesis_learning_tasks",
    "candidate_contribution_hypothesis_events",
    "resume_presentations",
    "resume_render_artifacts",
    "resume_variant_lineage",
    "resume_ai_proposals",
    "resume_ai_proposal_blocks",
    "resume_ai_proposal_events",
    "candidate_communication_drafts",
    "candidate_communication_versions",
    "candidate_communication_queue_intents",
    "candidate_communication_events",
    "candidate_language_style_samples",
    "candidate_communication_handoffs",
    "candidate_interview_events",
    "candidate_preparation_budgets",
    "candidate_preparation_windows",
    "candidate_learning_schedule_runs",
    "candidate_scheduled_learning_tasks",
    "candidate_mastery_evidence",
    "candidate_schedule_audit_events",
    "candidate_platform_capability_states",
    "candidate_platform_capability_events",
    "learning_plans",
    "learning_gaps",
    "learning_tasks",
    "learning_attempts",
    "integration_states",
    "discovery_task_runs",
    "codex_work_items",
    "codex_artifacts",
    "codex_audit_events",
)


class CareerRepository:
    """Local career workspace with auditable opportunity and application history."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or app_data_directory() / "career_center.sqlite3"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._create_pre_migration_backup_if_needed()
        self._initialize()

    def _create_pre_migration_backup_if_needed(self) -> None:
        if not self.path.exists() or self.path.stat().st_size == 0:
            return
        source_uri = f"{self.path.resolve().as_uri()}?mode=ro"
        source = sqlite3.connect(source_uri, uri=True, timeout=5.0)
        try:
            source.execute("PRAGMA query_only = ON")
            current_version = int(source.execute("PRAGMA user_version").fetchone()[0])
            if current_version > CAREER_SCHEMA_VERSION:
                raise RuntimeError(
                    "career database schema is newer than this application"
                )
            quick_check = [
                str(row[0]) for row in source.execute("PRAGMA quick_check").fetchall()
            ]
            if quick_check != ["ok"]:
                raise RuntimeError(
                    "职业数据库完整性检查未通过，已停止自动迁移并保留原文件"
                )
            if current_version == CAREER_SCHEMA_VERSION:
                return
            timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
            target = (
                self.path.parent
                / "backups"
                / (
                    f"{self.path.stem}_before_v{CAREER_SCHEMA_VERSION}_"
                    f"{timestamp}.sqlite3"
                )
            )
            target.parent.mkdir(parents=True, exist_ok=True)
            backup = sqlite3.connect(target)
            try:
                source.backup(backup)
            finally:
                backup.close()
        finally:
            source.close()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=5.0)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 5000")
        return connection

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        connection = self._connect()
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def _initialize(self) -> None:
        with self._connection() as connection:
            connection.execute("PRAGMA journal_mode = WAL")
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS candidate_profiles (
                    profile_id TEXT PRIMARY KEY,
                    payload_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS candidate_preferences (
                    profile_id TEXT PRIMARY KEY,
                    version INTEGER NOT NULL,
                    payload_json TEXT NOT NULL,
                    fingerprint TEXT NOT NULL,
                    actor TEXT NOT NULL,
                    source TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS candidate_preference_drafts (
                    draft_id TEXT PRIMARY KEY,
                    profile_id TEXT NOT NULL,
                    base_fingerprint TEXT NOT NULL,
                    patch_json TEXT NOT NULL,
                    before_json TEXT NOT NULL,
                    after_json TEXT NOT NULL,
                    diff_json TEXT NOT NULL,
                    impact_json TEXT NOT NULL,
                    actor TEXT NOT NULL,
                    source TEXT NOT NULL,
                    action TEXT NOT NULL,
                    status TEXT NOT NULL,
                    applied_version INTEGER NOT NULL DEFAULT 0,
                    authorization_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_candidate_preference_drafts_profile
                ON candidate_preference_drafts(
                    profile_id, created_at DESC, draft_id
                );

                CREATE TABLE IF NOT EXISTS candidate_preference_history (
                    history_id TEXT PRIMARY KEY,
                    profile_id TEXT NOT NULL,
                    version INTEGER NOT NULL,
                    previous_version INTEGER NOT NULL,
                    fingerprint TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    actor TEXT NOT NULL,
                    source TEXT NOT NULL,
                    action TEXT NOT NULL,
                    draft_id TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    UNIQUE(profile_id, version)
                );

                CREATE INDEX IF NOT EXISTS idx_candidate_preference_history_profile
                ON candidate_preference_history(
                    profile_id, version DESC, history_id
                );

                CREATE TABLE IF NOT EXISTS candidate_preference_presets (
                    preset_id TEXT PRIMARY KEY,
                    profile_id TEXT NOT NULL,
                    name TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    version INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    UNIQUE(profile_id, name)
                );

                CREATE INDEX IF NOT EXISTS idx_candidate_preference_presets_profile
                ON candidate_preference_presets(
                    profile_id, updated_at DESC, preset_id
                );

                CREATE TABLE IF NOT EXISTS candidate_company_research_policies (
                    profile_id TEXT PRIMARY KEY,
                    version INTEGER NOT NULL,
                    enabled INTEGER NOT NULL,
                    strategy TEXT NOT NULL,
                    free_sources_only INTEGER NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS candidate_preference_audit_events (
                    audit_id TEXT PRIMARY KEY,
                    profile_id TEXT NOT NULL,
                    draft_id TEXT NOT NULL,
                    actor TEXT NOT NULL,
                    source TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_candidate_preference_audit_profile
                ON candidate_preference_audit_events(
                    profile_id, created_at DESC, audit_id
                );

                CREATE TABLE IF NOT EXISTS candidate_evidence_records (
                    evidence_id TEXT PRIMARY KEY,
                    profile_id TEXT NOT NULL,
                    evidence_type TEXT NOT NULL,
                    title TEXT NOT NULL,
                    status TEXT NOT NULL,
                    version INTEGER NOT NULL,
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_candidate_evidence_profile_status
                ON candidate_evidence_records(
                    profile_id, status, updated_at DESC, evidence_id
                );

                CREATE TABLE IF NOT EXISTS candidate_claims (
                    claim_id TEXT PRIMARY KEY,
                    evidence_id TEXT NOT NULL,
                    claim_type TEXT NOT NULL,
                    statement TEXT NOT NULL,
                    status TEXT NOT NULL,
                    version INTEGER NOT NULL,
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    FOREIGN KEY(evidence_id) REFERENCES candidate_evidence_records(evidence_id)
                        ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_candidate_claims_evidence_status
                ON candidate_claims(evidence_id, status, claim_id);

                CREATE TABLE IF NOT EXISTS career_settings (
                    settings_id TEXT PRIMARY KEY,
                    payload_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS companies (
                    company_key TEXT PRIMARY KEY,
                    display_name TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS job_opportunities (
                    opportunity_id TEXT PRIMARY KEY,
                    company_name TEXT NOT NULL,
                    job_title TEXT NOT NULL,
                    status TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_job_opportunities_status
                ON job_opportunities(status, updated_at DESC);

                CREATE TABLE IF NOT EXISTS opportunity_assessments (
                    opportunity_id TEXT PRIMARY KEY,
                    total_score INTEGER NOT NULL,
                    payload_json TEXT NOT NULL,
                    generated_at TEXT NOT NULL,
                    FOREIGN KEY(opportunity_id) REFERENCES job_opportunities(opportunity_id)
                        ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS application_events (
                    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    opportunity_id TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    note TEXT NOT NULL,
                    occurred_at TEXT NOT NULL,
                    FOREIGN KEY(opportunity_id) REFERENCES job_opportunities(opportunity_id)
                        ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_application_events_opportunity
                ON application_events(opportunity_id, event_id DESC);

                CREATE TABLE IF NOT EXISTS company_research_evidence (
                    evidence_id TEXT PRIMARY KEY,
                    opportunity_id TEXT NOT NULL,
                    category TEXT NOT NULL,
                    source_url TEXT NOT NULL,
                    source_title TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    confidence INTEGER NOT NULL,
                    stance TEXT NOT NULL,
                    claim_type TEXT NOT NULL DEFAULT 'reported_claim',
                    source_type TEXT NOT NULL DEFAULT 'public_web',
                    source_tier TEXT NOT NULL DEFAULT 'secondary',
                    published_at TEXT NOT NULL DEFAULT '',
                    source_excerpt TEXT NOT NULL DEFAULT '',
                    content_hash TEXT NOT NULL DEFAULT '',
                    scope TEXT NOT NULL DEFAULT 'job',
                    company_key TEXT NOT NULL DEFAULT '',
                    citation_key TEXT NOT NULL DEFAULT '',
                    supersedes_evidence_id TEXT NOT NULL DEFAULT '',
                    captured_at TEXT NOT NULL,
                    FOREIGN KEY(opportunity_id) REFERENCES job_opportunities(opportunity_id)
                        ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_company_research_opportunity
                ON company_research_evidence(opportunity_id, captured_at DESC);

                CREATE TABLE IF NOT EXISTS job_requirements (
                    requirement_id TEXT PRIMARY KEY,
                    opportunity_id TEXT NOT NULL,
                    category TEXT NOT NULL,
                    canonical_name TEXT NOT NULL,
                    requirement_text TEXT NOT NULL,
                    importance TEXT NOT NULL,
                    learnability TEXT NOT NULL,
                    source_kind TEXT NOT NULL,
                    confidence INTEGER NOT NULL,
                    captured_at TEXT NOT NULL,
                    FOREIGN KEY(opportunity_id) REFERENCES job_opportunities(opportunity_id)
                        ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_job_requirements_opportunity
                ON job_requirements(opportunity_id, category, canonical_name);

                CREATE TABLE IF NOT EXISTS application_drafts (
                    draft_id TEXT PRIMARY KEY,
                    opportunity_id TEXT NOT NULL,
                    resume_markdown TEXT NOT NULL,
                    message_draft TEXT NOT NULL,
                    status TEXT NOT NULL,
                    approval_note TEXT NOT NULL,
                    content_hash TEXT NOT NULL DEFAULT '',
                    source_fingerprint TEXT NOT NULL DEFAULT '',
                    profile_fingerprint TEXT NOT NULL DEFAULT '',
                    analysis_context_fingerprint TEXT NOT NULL DEFAULT '',
                    resume_revision_id TEXT NOT NULL DEFAULT '',
                    resume_revision_content_hash TEXT NOT NULL DEFAULT '',
                    approved_content_hash TEXT NOT NULL DEFAULT '',
                    approved_source_fingerprint TEXT NOT NULL DEFAULT '',
                    approved_profile_fingerprint TEXT NOT NULL DEFAULT '',
                    approved_analysis_context_fingerprint TEXT NOT NULL DEFAULT '',
                    approved_resume_revision_id TEXT NOT NULL DEFAULT '',
                    approved_resume_revision_content_hash TEXT NOT NULL DEFAULT '',
                    approved_at TEXT NOT NULL DEFAULT '',
                    version INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    FOREIGN KEY(opportunity_id) REFERENCES job_opportunities(opportunity_id)
                        ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_application_drafts_opportunity
                ON application_drafts(opportunity_id, updated_at DESC);

                CREATE TABLE IF NOT EXISTS resume_documents (
                    resume_id TEXT PRIMARY KEY,
                    document_key TEXT NOT NULL UNIQUE,
                    profile_id TEXT NOT NULL,
                    document_kind TEXT NOT NULL,
                    opportunity_id TEXT NOT NULL DEFAULT '',
                    title TEXT NOT NULL,
                    head_revision_id TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_resume_documents_profile
                ON resume_documents(profile_id, document_kind, updated_at DESC);

                CREATE TABLE IF NOT EXISTS resume_revisions (
                    revision_id TEXT PRIMARY KEY,
                    resume_id TEXT NOT NULL,
                    parent_revision_id TEXT NOT NULL DEFAULT '',
                    version INTEGER NOT NULL,
                    content_json TEXT NOT NULL,
                    content_hash TEXT NOT NULL,
                    candidate_facts_fingerprint TEXT NOT NULL,
                    opportunity_source_fingerprint TEXT NOT NULL DEFAULT '',
                    analysis_context_fingerprint TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL,
                    created_by TEXT NOT NULL,
                    approved_content_hash TEXT NOT NULL DEFAULT '',
                    approved_candidate_facts_fingerprint TEXT NOT NULL DEFAULT '',
                    approved_opportunity_source_fingerprint TEXT NOT NULL DEFAULT '',
                    approved_analysis_context_fingerprint TEXT NOT NULL DEFAULT '',
                    approved_at TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    FOREIGN KEY(resume_id) REFERENCES resume_documents(resume_id)
                        ON DELETE CASCADE,
                    UNIQUE(resume_id, version)
                );

                CREATE INDEX IF NOT EXISTS idx_resume_revisions_document
                ON resume_revisions(resume_id, version DESC);

                CREATE TABLE IF NOT EXISTS interview_sessions (
                    session_id TEXT PRIMARY KEY,
                    opportunity_id TEXT NOT NULL,
                    mode TEXT NOT NULL,
                    status TEXT NOT NULL,
                    revision INTEGER NOT NULL,
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    completed_at TEXT NOT NULL DEFAULT '',
                    FOREIGN KEY(opportunity_id) REFERENCES job_opportunities(opportunity_id)
                        ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_interview_sessions_opportunity
                ON interview_sessions(opportunity_id, updated_at DESC, session_id);

                CREATE TABLE IF NOT EXISTS interview_questions (
                    question_id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL,
                    ordinal INTEGER NOT NULL,
                    parent_question_id TEXT NOT NULL DEFAULT '',
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY(session_id) REFERENCES interview_sessions(session_id)
                        ON DELETE CASCADE,
                    UNIQUE(session_id, ordinal)
                );

                CREATE INDEX IF NOT EXISTS idx_interview_questions_session
                ON interview_questions(session_id, ordinal, question_id);

                CREATE TABLE IF NOT EXISTS interview_turns (
                    turn_id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL,
                    question_id TEXT NOT NULL,
                    sequence INTEGER NOT NULL,
                    speaker TEXT NOT NULL,
                    content_hash TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY(session_id) REFERENCES interview_sessions(session_id)
                        ON DELETE CASCADE,
                    FOREIGN KEY(question_id) REFERENCES interview_questions(question_id)
                        ON DELETE CASCADE,
                    UNIQUE(session_id, sequence)
                );

                CREATE INDEX IF NOT EXISTS idx_interview_turns_session
                ON interview_turns(session_id, sequence, turn_id);

                CREATE TABLE IF NOT EXISTS interview_evaluations (
                    evaluation_id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL,
                    question_id TEXT NOT NULL,
                    answer_turn_id TEXT NOT NULL UNIQUE,
                    total_score INTEGER NOT NULL,
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY(session_id) REFERENCES interview_sessions(session_id)
                        ON DELETE CASCADE,
                    FOREIGN KEY(question_id) REFERENCES interview_questions(question_id)
                        ON DELETE CASCADE,
                    FOREIGN KEY(answer_turn_id) REFERENCES interview_turns(turn_id)
                        ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_interview_evaluations_session
                ON interview_evaluations(session_id, created_at, evaluation_id);

                CREATE TABLE IF NOT EXISTS interview_session_reports (
                    report_id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL UNIQUE,
                    evaluations_fingerprint TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY(session_id) REFERENCES interview_sessions(session_id)
                        ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS offer_packages (
                    offer_id TEXT PRIMARY KEY,
                    opportunity_id TEXT NOT NULL,
                    lifecycle_status TEXT NOT NULL,
                    current_version_id TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    FOREIGN KEY(opportunity_id) REFERENCES job_opportunities(opportunity_id)
                        ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_offer_packages_opportunity
                ON offer_packages(opportunity_id, updated_at DESC, offer_id);

                CREATE TABLE IF NOT EXISTS offer_versions (
                    offer_version_id TEXT PRIMARY KEY,
                    offer_id TEXT NOT NULL,
                    version INTEGER NOT NULL,
                    supersedes_version_id TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL,
                    source_label TEXT NOT NULL,
                    source_fingerprint TEXT NOT NULL,
                    terms_fingerprint TEXT NOT NULL,
                    created_by TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    confirmed_at TEXT NOT NULL DEFAULT '',
                    FOREIGN KEY(offer_id) REFERENCES offer_packages(offer_id)
                        ON DELETE CASCADE,
                    UNIQUE(offer_id, version)
                );

                CREATE INDEX IF NOT EXISTS idx_offer_versions_offer
                ON offer_versions(offer_id, version DESC, offer_version_id);

                CREATE TABLE IF NOT EXISTS offer_term_claims (
                    claim_id TEXT PRIMARY KEY,
                    offer_version_id TEXT NOT NULL,
                    term_code TEXT NOT NULL,
                    value_json TEXT NOT NULL,
                    claim_type TEXT NOT NULL,
                    source_type TEXT NOT NULL,
                    source_reference TEXT NOT NULL DEFAULT '',
                    source_excerpt TEXT NOT NULL DEFAULT '',
                    confidence INTEGER NOT NULL,
                    review_status TEXT NOT NULL,
                    content_hash TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY(offer_version_id) REFERENCES offer_versions(offer_version_id)
                        ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_offer_term_claims_version
                ON offer_term_claims(offer_version_id, term_code, claim_id);

                CREATE TABLE IF NOT EXISTS offer_term_resolutions (
                    offer_version_id TEXT NOT NULL,
                    term_code TEXT NOT NULL,
                    selected_claim_id TEXT NOT NULL DEFAULT '',
                    resolution_status TEXT NOT NULL,
                    user_note TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY(offer_version_id, term_code),
                    FOREIGN KEY(offer_version_id) REFERENCES offer_versions(offer_version_id)
                        ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS offer_scenarios (
                    scenario_id TEXT PRIMARY KEY,
                    offer_version_id TEXT NOT NULL,
                    version INTEGER NOT NULL,
                    payload_json TEXT NOT NULL,
                    fingerprint TEXT NOT NULL,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    FOREIGN KEY(offer_version_id) REFERENCES offer_versions(offer_version_id)
                        ON DELETE CASCADE,
                    UNIQUE(offer_version_id, version)
                );

                CREATE TABLE IF NOT EXISTS offer_decision_preferences (
                    preference_id TEXT PRIMARY KEY,
                    profile_id TEXT NOT NULL,
                    version INTEGER NOT NULL,
                    payload_json TEXT NOT NULL,
                    fingerprint TEXT NOT NULL,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    UNIQUE(profile_id, version)
                );

                CREATE TABLE IF NOT EXISTS source_documents (
                    document_id TEXT PRIMARY KEY,
                    document_kind TEXT NOT NULL,
                    owner_type TEXT NOT NULL,
                    owner_id TEXT NOT NULL,
                    display_name TEXT NOT NULL,
                    file_suffix TEXT NOT NULL,
                    source_path TEXT NOT NULL,
                    file_sha256 TEXT NOT NULL,
                    text_sha256 TEXT NOT NULL,
                    byte_size INTEGER NOT NULL,
                    extracted_characters INTEGER NOT NULL,
                    segment_count INTEGER NOT NULL,
                    extraction_method TEXT NOT NULL,
                    extractor_version TEXT NOT NULL,
                    extraction_status TEXT NOT NULL,
                    warnings_json TEXT NOT NULL,
                    codex_access_granted INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    UNIQUE(document_kind, owner_type, owner_id, file_sha256)
                );

                CREATE INDEX IF NOT EXISTS idx_source_documents_owner
                ON source_documents(
                    document_kind, owner_type, owner_id, updated_at DESC, document_id
                );

                CREATE TABLE IF NOT EXISTS source_document_segments (
                    segment_id TEXT PRIMARY KEY,
                    document_id TEXT NOT NULL,
                    ordinal INTEGER NOT NULL,
                    locator_json TEXT NOT NULL,
                    heading TEXT NOT NULL DEFAULT '',
                    text TEXT NOT NULL,
                    text_sha256 TEXT NOT NULL,
                    character_count INTEGER NOT NULL,
                    token_estimate INTEGER NOT NULL,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY(document_id) REFERENCES source_documents(document_id)
                        ON DELETE CASCADE,
                    UNIQUE(document_id, ordinal)
                );

                CREATE INDEX IF NOT EXISTS idx_source_document_segments_document
                ON source_document_segments(document_id, ordinal, segment_id);

                CREATE TABLE IF NOT EXISTS document_analysis_runs (
                    analysis_run_id TEXT PRIMARY KEY,
                    document_id TEXT NOT NULL,
                    analysis_kind TEXT NOT NULL,
                    provider TEXT NOT NULL,
                    model TEXT NOT NULL,
                    input_fingerprint TEXT NOT NULL,
                    output_fingerprint TEXT NOT NULL,
                    used_segment_ids_json TEXT NOT NULL,
                    result_json TEXT NOT NULL,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    FOREIGN KEY(document_id) REFERENCES source_documents(document_id)
                        ON DELETE CASCADE,
                    UNIQUE(
                        document_id, analysis_kind, provider, model,
                        input_fingerprint, output_fingerprint
                    )
                );

                CREATE INDEX IF NOT EXISTS idx_document_analysis_runs_document
                ON document_analysis_runs(
                    document_id, analysis_kind, updated_at DESC, analysis_run_id
                );

                CREATE TABLE IF NOT EXISTS offer_claim_source_anchors (
                    claim_id TEXT PRIMARY KEY,
                    document_id TEXT NOT NULL,
                    segment_id TEXT NOT NULL,
                    excerpt_sha256 TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY(claim_id) REFERENCES offer_term_claims(claim_id)
                        ON DELETE CASCADE,
                    FOREIGN KEY(document_id) REFERENCES source_documents(document_id)
                        ON DELETE RESTRICT,
                    FOREIGN KEY(segment_id) REFERENCES source_document_segments(segment_id)
                        ON DELETE RESTRICT
                );

                CREATE TABLE IF NOT EXISTS learning_plans (
                    plan_id TEXT PRIMARY KEY,
                    profile_id TEXT NOT NULL,
                    opportunity_id TEXT NOT NULL DEFAULT '',
                    source_session_ids_json TEXT NOT NULL,
                    status TEXT NOT NULL,
                    input_fingerprint TEXT NOT NULL,
                    policy_version TEXT NOT NULL,
                    weekly_minutes INTEGER NOT NULL,
                    duration_days INTEGER NOT NULL,
                    revision INTEGER NOT NULL,
                    created_by TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    activated_at TEXT NOT NULL DEFAULT '',
                    completed_at TEXT NOT NULL DEFAULT ''
                );

                CREATE INDEX IF NOT EXISTS idx_learning_plans_scope
                ON learning_plans(
                    profile_id, opportunity_id, updated_at DESC, plan_id
                );

                CREATE TABLE IF NOT EXISTS learning_gaps (
                    gap_id TEXT PRIMARY KEY,
                    plan_id TEXT NOT NULL,
                    canonical_name TEXT NOT NULL,
                    gap_type TEXT NOT NULL,
                    coverage_state TEXT NOT NULL,
                    priority_score INTEGER NOT NULL,
                    learnability TEXT NOT NULL,
                    confidence INTEGER NOT NULL,
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY(plan_id) REFERENCES learning_plans(plan_id)
                        ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_learning_gaps_plan
                ON learning_gaps(plan_id, priority_score DESC, gap_id);

                CREATE TABLE IF NOT EXISTS learning_tasks (
                    task_id TEXT PRIMARY KEY,
                    plan_id TEXT NOT NULL,
                    gap_id TEXT NOT NULL,
                    task_type TEXT NOT NULL,
                    status TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    revision INTEGER NOT NULL,
                    created_by TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    completed_at TEXT NOT NULL DEFAULT '',
                    FOREIGN KEY(plan_id) REFERENCES learning_plans(plan_id)
                        ON DELETE CASCADE,
                    FOREIGN KEY(gap_id) REFERENCES learning_gaps(gap_id)
                        ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_learning_tasks_plan
                ON learning_tasks(plan_id, status, task_id);

                CREATE TABLE IF NOT EXISTS learning_attempts (
                    attempt_id TEXT PRIMARY KEY,
                    task_id TEXT NOT NULL,
                    source_session_id TEXT NOT NULL DEFAULT '',
                    result TEXT NOT NULL,
                    content_hash TEXT NOT NULL,
                    created_by TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY(task_id) REFERENCES learning_tasks(task_id)
                        ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_learning_attempts_task
                ON learning_attempts(task_id, created_at, attempt_id);

                CREATE TABLE IF NOT EXISTS integration_cursors (
                    source_key TEXT PRIMARY KEY,
                    cursor_value INTEGER NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS integration_states (
                    state_key TEXT PRIMARY KEY,
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS discovery_task_runs (
                    cycle INTEGER NOT NULL,
                    task_id TEXT NOT NULL,
                    status TEXT NOT NULL,
                    claim_token_hash TEXT NOT NULL DEFAULT '',
                    lease_expires_at TEXT NOT NULL DEFAULT '',
                    attempt_count INTEGER NOT NULL DEFAULT 0,
                    detected_result_count INTEGER NOT NULL DEFAULT 0,
                    last_error TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY(cycle, task_id)
                );

                CREATE INDEX IF NOT EXISTS idx_discovery_task_runs_status
                ON discovery_task_runs(status, lease_expires_at, cycle, task_id);

                CREATE TABLE IF NOT EXISTS codex_work_items (
                    work_item_id TEXT PRIMARY KEY,
                    work_type TEXT NOT NULL,
                    opportunity_id TEXT NOT NULL,
                    conversation_key TEXT NOT NULL,
                    dedupe_key TEXT NOT NULL DEFAULT '',
                    priority INTEGER NOT NULL,
                    status TEXT NOT NULL,
                    assigned_actor TEXT NOT NULL,
                    risk_level TEXT NOT NULL,
                    input_json TEXT NOT NULL,
                    result_json TEXT NOT NULL,
                    attempt_count INTEGER NOT NULL,
                    max_attempts INTEGER NOT NULL DEFAULT 3,
                    claim_token_hash TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    claimed_at TEXT NOT NULL,
                    lease_expires_at TEXT NOT NULL,
                    completed_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_codex_work_queue
                ON codex_work_items(status, priority DESC, created_at, work_item_id);

                CREATE INDEX IF NOT EXISTS idx_codex_work_opportunity
                ON codex_work_items(opportunity_id, created_at DESC);

                CREATE TABLE IF NOT EXISTS codex_artifacts (
                    artifact_id TEXT PRIMARY KEY,
                    artifact_type TEXT NOT NULL,
                    created_by TEXT NOT NULL,
                    content_json TEXT NOT NULL,
                    opportunity_id TEXT NOT NULL,
                    conversation_key TEXT NOT NULL,
                    work_item_id TEXT NOT NULL,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_codex_artifacts_opportunity
                ON codex_artifacts(opportunity_id, updated_at DESC, artifact_id);

                CREATE TABLE IF NOT EXISTS codex_audit_events (
                    audit_id TEXT PRIMARY KEY,
                    actor TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    work_item_id TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_codex_audit_work_item
                ON codex_audit_events(work_item_id, created_at DESC, audit_id);

                CREATE TABLE IF NOT EXISTS schema_migrations (
                    version INTEGER PRIMARY KEY,
                    migration_name TEXT NOT NULL,
                    applied_at TEXT NOT NULL
                );
                """
            )
            self._apply_compatibility_migrations(connection)
            apply_candidate_location_schema_v13(connection)
            apply_company_research_v2_schema_v14(connection)
            if int(connection.execute("PRAGMA user_version").fetchone()[0]) <= 15:
                apply_source_document_lifecycle_schema_v15(connection)
            if int(connection.execute("PRAGMA user_version").fetchone()[0]) <= 16:
                apply_source_document_multimodal_schema_v16(connection)
            if int(connection.execute("PRAGMA user_version").fetchone()[0]) <= 17:
                apply_candidate_contribution_hypothesis_schema_v17(connection)
            if int(connection.execute("PRAGMA user_version").fetchone()[0]) <= 18:
                apply_resume_product_schema_v18(connection)
            if int(connection.execute("PRAGMA user_version").fetchone()[0]) <= 19:
                apply_candidate_communication_schema_v19(connection)
            if int(connection.execute("PRAGMA user_version").fetchone()[0]) <= 20:
                apply_candidate_interview_schedule_schema_v20(connection)
            if int(connection.execute("PRAGMA user_version").fetchone()[0]) == 20:
                apply_candidate_platform_capability_schema_v21(connection)
            self._repair_active_work_item_duplicates(connection)
            connection.execute(
                """
                CREATE UNIQUE INDEX IF NOT EXISTS idx_codex_work_active_dedupe
                ON codex_work_items(dedupe_key)
                WHERE dedupe_key <> '' AND status IN ('pending', 'claimed')
                """
            )
            connection.execute(f"PRAGMA user_version = {CAREER_SCHEMA_VERSION}")
            connection.executemany(
                """
                INSERT OR IGNORE INTO schema_migrations(
                    version, migration_name, applied_at
                ) VALUES (?, ?, ?)
                """,
                [
                    (8, "candidate_evidence_center", datetime.now(timezone.utc).isoformat()),
                    (
                        9,
                        "immutable_discovery_cycle_plan_and_leases",
                        datetime.now(timezone.utc).isoformat(),
                    ),
                    (
                        10,
                        "resume_interview_and_offer_workspaces",
                        datetime.now(timezone.utc).isoformat(),
                    ),
                    (
                        11,
                        "source_documents_and_learning_plans",
                        datetime.now(timezone.utc).isoformat(),
                    ),
                    (
                        12,
                        "versioned_candidate_preferences",
                        datetime.now(timezone.utc).isoformat(),
                    ),
                    (
                        13,
                        "candidate_location_and_commute_preferences",
                        datetime.now(timezone.utc).isoformat(),
                    ),
                    (
                        14,
                        "company_research_v2_and_company_360",
                        datetime.now(timezone.utc).isoformat(),
                    ),
                    (
                        15,
                        "source_document_lifecycle_and_retention",
                        datetime.now(timezone.utc).isoformat(),
                    ),
                    (
                        16,
                        "source_document_multimodal_ingestion_and_review",
                        datetime.now(timezone.utc).isoformat(),
                    ),
                    (
                        17,
                        "candidate_contribution_hypotheses_and_learning_tasks",
                        datetime.now(timezone.utc).isoformat(),
                    ),
                    (
                        18,
                        "resume_presentations_artifacts_lineage_and_ai_proposal_ledger",
                        datetime.now(timezone.utc).isoformat(),
                    ),
                ],
            )

    @staticmethod
    def _table_columns(
        connection: sqlite3.Connection,
        table_name: str,
    ) -> set[str]:
        return {
            str(row["name"])
            for row in connection.execute(
                f"PRAGMA table_info({table_name})"
            ).fetchall()
        }

    @classmethod
    def _ensure_column(
        cls,
        connection: sqlite3.Connection,
        table_name: str,
        column_name: str,
        definition: str,
    ) -> None:
        if column_name in cls._table_columns(connection, table_name):
            return
        connection.execute(
            f"ALTER TABLE {table_name} ADD COLUMN {column_name} {definition}"
        )

    def _apply_compatibility_migrations(
        self,
        connection: sqlite3.Connection,
    ) -> None:
        starting_version = int(
            connection.execute("PRAGMA user_version").fetchone()[0]
        )
        for column_name, definition in (
            ("claim_type", "TEXT NOT NULL DEFAULT 'reported_claim'"),
            ("source_type", "TEXT NOT NULL DEFAULT 'public_web'"),
            ("source_tier", "TEXT NOT NULL DEFAULT 'secondary'"),
            ("published_at", "TEXT NOT NULL DEFAULT ''"),
            ("source_excerpt", "TEXT NOT NULL DEFAULT ''"),
            ("content_hash", "TEXT NOT NULL DEFAULT ''"),
            ("scope", "TEXT NOT NULL DEFAULT 'job'"),
            ("company_key", "TEXT NOT NULL DEFAULT ''"),
            ("citation_key", "TEXT NOT NULL DEFAULT ''"),
            ("supersedes_evidence_id", "TEXT NOT NULL DEFAULT ''"),
        ):
            self._ensure_column(
                connection,
                "company_research_evidence",
                column_name,
                definition,
            )
        for column_name, definition in (
            ("content_hash", "TEXT NOT NULL DEFAULT ''"),
            ("source_fingerprint", "TEXT NOT NULL DEFAULT ''"),
            ("profile_fingerprint", "TEXT NOT NULL DEFAULT ''"),
            ("analysis_context_fingerprint", "TEXT NOT NULL DEFAULT ''"),
            ("approved_content_hash", "TEXT NOT NULL DEFAULT ''"),
            ("approved_source_fingerprint", "TEXT NOT NULL DEFAULT ''"),
            ("approved_profile_fingerprint", "TEXT NOT NULL DEFAULT ''"),
            (
                "approved_analysis_context_fingerprint",
                "TEXT NOT NULL DEFAULT ''",
            ),
            ("approved_at", "TEXT NOT NULL DEFAULT ''"),
            ("version", "INTEGER NOT NULL DEFAULT 1"),
            ("resume_revision_id", "TEXT NOT NULL DEFAULT ''"),
            ("resume_revision_content_hash", "TEXT NOT NULL DEFAULT ''"),
            ("approved_resume_revision_id", "TEXT NOT NULL DEFAULT ''"),
            (
                "approved_resume_revision_content_hash",
                "TEXT NOT NULL DEFAULT ''",
            ),
        ):
            self._ensure_column(
                connection,
                "application_drafts",
                column_name,
                definition,
            )
        for column_name, definition in (
            ("dedupe_key", "TEXT NOT NULL DEFAULT ''"),
            ("max_attempts", "INTEGER NOT NULL DEFAULT 3"),
            ("claim_token_hash", "TEXT NOT NULL DEFAULT ''"),
        ):
            self._ensure_column(
                connection,
                "codex_work_items",
                column_name,
                definition,
            )
        connection.execute(
            """
            UPDATE codex_work_items
            SET status = 'pending', assigned_actor = '', claimed_at = '',
                lease_expires_at = '', claim_token_hash = ''
            WHERE status = 'claimed' AND claim_token_hash = ''
            """
        )
        self._backfill_evidence_metadata(connection)
        self._rebuild_companies(connection)
        self._migrate_candidate_preferences(connection)
        self._backfill_draft_fingerprints(connection)
        if starting_version < 7:
            connection.execute(
                """
                INSERT OR IGNORE INTO schema_migrations(
                    version, migration_name, applied_at
                ) VALUES (7, 'stable_company_identity_isolation', ?)
                """,
                (datetime.now(timezone.utc).isoformat(),),
            )

    @staticmethod
    def _migrate_candidate_preferences(connection: sqlite3.Connection) -> None:
        """Split legacy embedded preferences into schema-v12 versioned rows."""

        rows = connection.execute(
            """
            SELECT profile_id, payload_json, updated_at
            FROM candidate_profiles
            ORDER BY profile_id
            """
        ).fetchall()
        for row in rows:
            profile = CandidateProfile.from_dict(json.loads(row["payload_json"]))
            existing = connection.execute(
                """
                SELECT profile_id FROM candidate_preferences
                WHERE profile_id = ?
                """,
                (profile.profile_id,),
            ).fetchone()
            if existing is None:
                timestamp = str(row["updated_at"] or datetime.now(timezone.utc).isoformat())
                preferences = CandidatePreferences.from_profile(
                    profile,
                    version=1,
                    actor="system",
                    source="schema_v12_migration",
                    created_at=timestamp,
                    updated_at=timestamp,
                )
                payload_json = json.dumps(
                    preferences.semantic_dict(),
                    ensure_ascii=False,
                    sort_keys=True,
                )
                fingerprint = candidate_preferences_fingerprint(preferences)
                connection.execute(
                    """
                    INSERT INTO candidate_preferences(
                        profile_id, version, payload_json, fingerprint,
                        actor, source, created_at, updated_at
                    ) VALUES (?, 1, ?, ?, 'system', 'schema_v12_migration', ?, ?)
                    """,
                    (
                        profile.profile_id,
                        payload_json,
                        fingerprint,
                        timestamp,
                        timestamp,
                    ),
                )
                connection.execute(
                    """
                    INSERT OR IGNORE INTO candidate_preference_history(
                        history_id, profile_id, version, previous_version,
                        fingerprint, payload_json, actor, source, action,
                        draft_id, created_at
                    ) VALUES (?, ?, 1, 0, ?, ?, 'system',
                              'schema_v12_migration', 'migration', '', ?)
                    """,
                    (
                        uuid4().hex,
                        profile.profile_id,
                        fingerprint,
                        payload_json,
                        timestamp,
                    ),
                )
            fact_payload = profile.to_dict()
            for field_name in CANDIDATE_PREFERENCE_FIELDS:
                fact_payload.pop(field_name, None)
            connection.execute(
                """
                UPDATE candidate_profiles SET payload_json = ?
                WHERE profile_id = ?
                """,
                (
                    json.dumps(fact_payload, ensure_ascii=False, sort_keys=True),
                    profile.profile_id,
                ),
            )

    @staticmethod
    def _repair_active_work_item_duplicates(
        connection: sqlite3.Connection,
    ) -> None:
        duplicates = connection.execute(
            """
            SELECT dedupe_key
            FROM codex_work_items
            WHERE dedupe_key <> '' AND status IN ('pending', 'claimed')
            GROUP BY dedupe_key HAVING COUNT(*) > 1
            """
        ).fetchall()
        now = datetime.now(timezone.utc).isoformat()
        for duplicate in duplicates:
            rows = connection.execute(
                """
                SELECT work_item_id FROM codex_work_items
                WHERE dedupe_key = ? AND status IN ('pending', 'claimed')
                ORDER BY created_at, work_item_id
                """,
                (duplicate["dedupe_key"],),
            ).fetchall()
            for row in rows[1:]:
                connection.execute(
                    """
                    UPDATE codex_work_items
                    SET status = 'cancelled', assigned_actor = '', claimed_at = '',
                        lease_expires_at = '', claim_token_hash = '', updated_at = ?,
                        result_json = ?
                    WHERE work_item_id = ?
                    """,
                    (
                        now,
                        json.dumps(
                            {"reason": "迁移时合并重复活动任务"},
                            ensure_ascii=False,
                        ),
                        row["work_item_id"],
                    ),
                )

    @staticmethod
    def _analysis_context_from_connection(
        connection: sqlite3.Connection,
        opportunity_id: str,
    ) -> str:
        requirement_rows = connection.execute(
            """
            SELECT * FROM job_requirements
            WHERE opportunity_id = ?
            ORDER BY category, canonical_name, requirement_id
            """,
            (opportunity_id,),
        ).fetchall()
        requirements = [JobRequirement(**dict(row)) for row in requirement_rows]

        opportunity_row = connection.execute(
            """
            SELECT payload_json FROM job_opportunities
            WHERE opportunity_id = ?
            """,
            (opportunity_id,),
        ).fetchone()
        stable_scope_key = ""
        if opportunity_row is not None:
            opportunity = JobOpportunity.from_dict(
                json.loads(opportunity_row["payload_json"])
            )
            stable_scope_key = stable_company_scope_key(opportunity)
        evidence_rows = connection.execute(
            """
            SELECT evidence_id, opportunity_id, category, source_url,
                   source_title, summary, confidence, stance, claim_type,
                   source_type, source_tier, published_at, source_excerpt,
                   content_hash, scope, company_key, citation_key,
                   supersedes_evidence_id, captured_at
            FROM company_research_evidence
            WHERE (opportunity_id = ? AND scope = 'job')
               OR (? <> '' AND scope = 'company' AND company_key = ?)
            ORDER BY captured_at DESC, evidence_id
            """,
            (opportunity_id, stable_scope_key, stable_scope_key),
        ).fetchall()
        unique_evidence = {
            str(row["evidence_id"]): CompanyResearchEvidence(**dict(row))
            for row in evidence_rows
        }
        superseded_ids = {
            item.supersedes_evidence_id
            for item in unique_evidence.values()
            if item.supersedes_evidence_id
        }
        evidence = [
            item
            for evidence_id, item in unique_evidence.items()
            if evidence_id not in superseded_ids
        ]

        assessment_row = connection.execute(
            """
            SELECT payload_json FROM opportunity_assessments
            WHERE opportunity_id = ?
            """,
            (opportunity_id,),
        ).fetchone()
        assessment = (
            OpportunityAssessment.from_dict(json.loads(assessment_row["payload_json"]))
            if assessment_row is not None
            else None
        )
        settings_row = connection.execute(
            """
            SELECT payload_json FROM career_settings
            WHERE settings_id = 'scoring'
            """
        ).fetchone()
        settings = (
            CareerScoringSettings.from_dict(json.loads(settings_row["payload_json"]))
            if settings_row is not None
            else CareerScoringSettings()
        )
        return build_analysis_context_fingerprint(
            requirements=requirements,
            evidence=evidence,
            assessment=assessment,
            scoring_settings=settings,
        )

    @classmethod
    def _backfill_draft_fingerprints(
        cls,
        connection: sqlite3.Connection,
    ) -> None:
        profile_row = connection.execute(
            """
            SELECT payload_json FROM candidate_profiles
            ORDER BY updated_at DESC, profile_id
            LIMIT 1
            """
        ).fetchone()
        profile_fingerprint = ""
        if profile_row is not None:
            profile_fingerprint = candidate_profile_fingerprint(
                CandidateProfile.from_dict(json.loads(profile_row["payload_json"]))
            )
        rows = connection.execute(
            """
            SELECT draft_id, opportunity_id, resume_markdown, message_draft,
                   content_hash, source_fingerprint, profile_fingerprint,
                   analysis_context_fingerprint
            FROM application_drafts
            """
        ).fetchall()
        for row in rows:
            opportunity_row = connection.execute(
                "SELECT payload_json FROM job_opportunities WHERE opportunity_id = ?",
                (row["opportunity_id"],),
            ).fetchone()
            content_hash = row["content_hash"] or application_draft_content_hash(
                row["resume_markdown"],
                row["message_draft"],
            )
            source_fingerprint = row["source_fingerprint"]
            if not source_fingerprint:
                if opportunity_row is not None:
                    opportunity = JobOpportunity.from_dict(
                        json.loads(opportunity_row["payload_json"])
                    )
                    source_fingerprint = opportunity_source_fingerprint(opportunity)
            draft_profile_fingerprint = (
                row["profile_fingerprint"] or profile_fingerprint
            )
            draft_analysis_context_fingerprint = row[
                "analysis_context_fingerprint"
            ]
            if not draft_analysis_context_fingerprint and opportunity_row is not None:
                draft_analysis_context_fingerprint = (
                    cls._analysis_context_from_connection(
                        connection,
                        str(row["opportunity_id"]),
                    )
                )
            connection.execute(
                """
                UPDATE application_drafts
                SET content_hash = ?, source_fingerprint = ?,
                    profile_fingerprint = ?, analysis_context_fingerprint = ?
                WHERE draft_id = ?
                """,
                (
                    content_hash,
                    source_fingerprint,
                    draft_profile_fingerprint,
                    draft_analysis_context_fingerprint,
                    row["draft_id"],
                ),
            )

    @staticmethod
    def _backfill_evidence_metadata(connection: sqlite3.Connection) -> None:
        rows = connection.execute(
            """
            SELECT evidence_id, opportunity_id, category, source_url,
                   source_title, summary, content_hash, company_key,
                   citation_key, scope
            FROM company_research_evidence
            """
        ).fetchall()
        company_categories = {
            "company_overview",
            "company_stage",
            "industry_outlook",
            "company_scale",
            "financing",
            "risk",
            "employee_review",
            "benefits",
            "work_schedule",
        }
        for row in rows:
            material = "|".join(
                (
                    row["category"],
                    row["source_url"],
                    row["source_title"],
                    row["summary"],
                )
            )
            content_hash = row["content_hash"] or sha256(
                material.encode("utf-8")
            ).hexdigest()
            opportunity_row = connection.execute(
                "SELECT payload_json FROM job_opportunities WHERE opportunity_id = ?",
                (row["opportunity_id"],),
            ).fetchone()
            stable_scope_key = ""
            if opportunity_row is not None:
                opportunity = JobOpportunity.from_dict(
                    json.loads(opportunity_row["payload_json"])
                )
                stable_scope_key = stable_company_scope_key(opportunity)
            company_intended = (
                row["category"] in company_categories or row["scope"] == "company"
            )
            scope = "company" if company_intended and stable_scope_key else "job"
            company_key = stable_scope_key if scope == "company" else ""
            citation_key = row["citation_key"] or f"E-{content_hash[:10].upper()}"
            connection.execute(
                """
                UPDATE company_research_evidence
                SET content_hash = ?, company_key = ?, scope = ?, citation_key = ?
                WHERE evidence_id = ?
                """,
                (
                    content_hash,
                    company_key,
                    scope,
                    citation_key,
                    row["evidence_id"],
                ),
            )

    @staticmethod
    def _rebuild_companies(connection: sqlite3.Connection) -> None:
        """Rebuild the derived index without treating a display name as identity."""

        rows = connection.execute(
            "SELECT payload_json FROM job_opportunities ORDER BY opportunity_id"
        ).fetchall()
        companies: dict[str, tuple[str, str]] = {}
        for row in rows:
            opportunity = JobOpportunity.from_dict(json.loads(row["payload_json"]))
            scope_key = company_scope_key(opportunity)
            existing = companies.get(scope_key)
            if existing is None or opportunity.updated_at > existing[1]:
                companies[scope_key] = (
                    opportunity.company_name,
                    opportunity.updated_at,
                )
        connection.execute("DELETE FROM companies")
        connection.executemany(
            """
            INSERT INTO companies(company_key, display_name, updated_at)
            VALUES (?, ?, ?)
            """,
            [
                (scope_key, display_name, updated_at)
                for scope_key, (display_name, updated_at) in companies.items()
            ],
        )

    def company_research_v2(self):
        """Return the typed v14 storage adapter without importing it at startup."""

        from .company_research_v2_repository import CompanyResearchV2Repository

        return CompanyResearchV2Repository(self)

    def load_company_research_policy(self, profile_id: str = "primary"):
        """Load the opt-in company research policy without starting any search."""

        from .company_research_policy import policy_from_storage

        normalized_id = profile_id.strip() or "primary"
        with self._connection() as connection:
            row = connection.execute(
                """
                SELECT profile_id, version, enabled, strategy,
                       free_sources_only, updated_at
                FROM candidate_company_research_policies
                WHERE profile_id = ?
                """,
                (normalized_id,),
            ).fetchone()
        if row is None:
            return policy_from_storage({"profile_id": normalized_id})
        return policy_from_storage(
            {
                "profile_id": str(row["profile_id"]),
                "version": int(row["version"]),
                "enabled": bool(row["enabled"]),
                "strategy": str(row["strategy"]),
                "free_sources_only": bool(row["free_sources_only"]),
                "updated_at": str(row["updated_at"]),
            }
        )

    def save_company_research_policy(
        self,
        *,
        profile_id: str = "primary",
        expected_version: int,
        enabled: bool,
        strategy: str,
    ):
        """CAS-save the free-source-only research policy."""

        from .company_research_policy import CompanyResearchPolicy

        normalized_id = profile_id.strip() or "primary"
        if isinstance(expected_version, bool) or expected_version < 0:
            raise ValueError("企业调研策略版本无效")
        candidate = CompanyResearchPolicy(
            profile_id=normalized_id,
            enabled=enabled is True,
            strategy=strategy.strip(),
            free_sources_only=True,
        )
        candidate.validate()
        now = datetime.now(timezone.utc).isoformat()
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                """
                SELECT version FROM candidate_company_research_policies
                WHERE profile_id = ?
                """,
                (normalized_id,),
            ).fetchone()
            current_version = int(row["version"]) if row is not None else 0
            if current_version != expected_version:
                return None
            stored = CompanyResearchPolicy(
                profile_id=normalized_id,
                version=current_version + 1,
                enabled=enabled is True,
                strategy=strategy.strip(),
                free_sources_only=True,
                updated_at=now,
            )
            stored.validate()
            connection.execute(
                """
                INSERT INTO candidate_company_research_policies(
                    profile_id, version, enabled, strategy,
                    free_sources_only, updated_at
                ) VALUES (?, ?, ?, ?, 1, ?)
                ON CONFLICT(profile_id) DO UPDATE SET
                    version = excluded.version,
                    enabled = excluded.enabled,
                    strategy = excluded.strategy,
                    free_sources_only = 1,
                    updated_at = excluded.updated_at
                """,
                (
                    stored.profile_id,
                    stored.version,
                    1 if stored.enabled else 0,
                    stored.strategy,
                    stored.updated_at,
                ),
            )
        return stored

    def integrity_report(self) -> dict[str, object]:
        """Return a read-only, non-sensitive database health summary."""

        with self._connection() as connection:
            quick_check_rows = connection.execute("PRAGMA quick_check").fetchall()
            foreign_key_rows = connection.execute(
                "PRAGMA foreign_key_check"
            ).fetchall()
            journal_mode = str(
                connection.execute("PRAGMA journal_mode").fetchone()[0]
            )
            user_version = int(
                connection.execute("PRAGMA user_version").fetchone()[0]
            )
            table_counts = {
                table_name: int(
                    connection.execute(
                        f"SELECT COUNT(*) FROM {table_name}"
                    ).fetchone()[0]
                )
                for table_name in CAREER_HEALTH_TABLES
            }
            lifecycle_invariants = {
                "sourceDocumentsWithoutLifecycle": int(
                    connection.execute(
                        """
                        SELECT COUNT(*) FROM source_documents AS document
                        LEFT JOIN source_document_lifecycle_states AS lifecycle
                          ON lifecycle.document_id = document.document_id
                        WHERE lifecycle.document_id IS NULL
                        """
                    ).fetchone()[0]
                ),
                "inactiveDocumentsWithCodexAccess": int(
                    connection.execute(
                        """
                        SELECT COUNT(*) FROM source_documents AS document
                        JOIN source_document_lifecycle_states AS lifecycle
                          ON lifecycle.document_id = document.document_id
                        WHERE lifecycle.status <> 'active'
                          AND document.codex_access_granted = 1
                        """
                    ).fetchone()[0]
                ),
                "purgedDocumentsWithContent": int(
                    connection.execute(
                        """
                        SELECT COUNT(*)
                        FROM source_document_lifecycle_states AS lifecycle
                        JOIN source_documents AS document
                          ON document.document_id = lifecycle.document_id
                        WHERE lifecycle.status = 'purged'
                        """
                    ).fetchone()[0]
                ),
                "currentRetentionPolicyCount": int(
                    connection.execute(
                        """
                        SELECT COUNT(*) FROM source_document_retention_policies
                        WHERE policy_id = 'default' AND is_current = 1
                        """
                    ).fetchone()[0]
                ),
            }
            multimodal_invariants = {
                "runsWithoutSourceDocument": int(
                    connection.execute(
                        """
                        SELECT COUNT(*)
                        FROM source_document_multimodal_ingestion_runs AS run
                        LEFT JOIN source_documents AS document
                          ON document.document_id = run.document_id
                        WHERE document.document_id IS NULL
                        """
                    ).fetchone()[0]
                ),
                "activeAuthorizationsForInactiveDocument": int(
                    connection.execute(
                        """
                        SELECT COUNT(*)
                        FROM source_document_image_analysis_authorizations AS auth
                        LEFT JOIN source_document_lifecycle_states AS lifecycle
                          ON lifecycle.document_id = auth.document_id
                        WHERE auth.status = 'granted'
                          AND (
                              lifecycle.document_id IS NULL
                              OR lifecycle.status <> 'active'
                          )
                        """
                    ).fetchone()[0]
                ),
                "acceptedOcrStillDraftOnly": int(
                    connection.execute(
                        """
                        SELECT COUNT(*) FROM source_document_ocr_spans_v2
                        WHERE review_state = 'accepted' AND fact_status <> 'draft_only'
                        """
                    ).fetchone()[0]
                ),
                "nonPendingVisualDrafts": int(
                    connection.execute(
                        """
                        SELECT COUNT(*) FROM source_document_visual_inference_drafts_v2
                        WHERE review_state <> 'pending' OR fact_status <> 'draft_only'
                        """
                    ).fetchone()[0]
                ),
            }
            contribution_hypothesis_invariants = {
                "nonConfirmedHypothesesWithScopes": int(
                    connection.execute(
                        """
                        SELECT COUNT(*)
                        FROM candidate_contribution_hypothesis_scopes AS scope
                        JOIN candidate_contribution_hypotheses AS hypothesis
                          ON hypothesis.hypothesis_id = scope.hypothesis_id
                        WHERE hypothesis.status <> 'confirmed'
                           OR hypothesis.confirmed_by <> 'user'
                        """
                    ).fetchone()[0]
                ),
                "confirmedHypothesesWithoutUserConfirmation": int(
                    connection.execute(
                        """
                        SELECT COUNT(*) FROM candidate_contribution_hypotheses
                        WHERE status = 'confirmed'
                          AND (confirmed_by <> 'user' OR confirmed_at = '')
                        """
                    ).fetchone()[0]
                ),
                "hypothesesWithoutGeneratedEvent": int(
                    connection.execute(
                        """
                        SELECT COUNT(*)
                        FROM candidate_contribution_hypotheses AS hypothesis
                        WHERE NOT EXISTS (
                            SELECT 1
                            FROM candidate_contribution_hypothesis_events AS event
                            WHERE event.hypothesis_id = hypothesis.hypothesis_id
                              AND event.action = 'generated'
                        )
                        """
                    ).fetchone()[0]
                ),
                "invalidCompletedLearningTasks": int(
                    connection.execute(
                        """
                        SELECT COUNT(*) FROM candidate_hypothesis_learning_tasks
                        WHERE status = 'completed'
                          AND (completion_evidence = '' OR completed_at = '')
                        """
                    ).fetchone()[0]
                ),
            }
            resume_product_invariants = {
                "invalidPresentationBindings": int(
                    connection.execute(
                        """
                        SELECT COUNT(*)
                        FROM resume_presentations AS presentation
                        LEFT JOIN resume_revisions AS revision
                          ON revision.revision_id = presentation.resume_revision_id
                        WHERE revision.revision_id IS NULL
                           OR revision.resume_id <> presentation.resume_id
                           OR revision.content_hash <> presentation.source_content_hash
                           OR COALESCE(
                                json_extract(revision.content_json, '$.templateId'),
                                json_extract(revision.content_json, '$.template_id'),
                                ''
                              ) <> presentation.template_id
                           OR (
                                presentation.status = 'approved'
                                AND (
                                    presentation.approved_by <> 'user'
                                    OR presentation.approved_at = ''
                                    OR presentation.approved_render_fingerprint
                                       <> presentation.render_fingerprint
                                    OR revision.status <> 'approved'
                                    OR revision.approved_content_hash
                                       <> revision.content_hash
                                    OR revision.approved_candidate_facts_fingerprint
                                       <> revision.candidate_facts_fingerprint
                                    OR revision.approved_opportunity_source_fingerprint
                                       <> revision.opportunity_source_fingerprint
                                    OR revision.approved_analysis_context_fingerprint
                                       <> revision.analysis_context_fingerprint
                                    OR revision.approved_at = ''
                                )
                              )
                           OR (
                                presentation.status = 'draft'
                                AND (
                                    presentation.approved_by <> ''
                                    OR presentation.approved_at <> ''
                                    OR presentation.approved_render_fingerprint <> ''
                                )
                              )
                        """
                    ).fetchone()[0]
                ),
                "invalidRenderArtifactBindings": int(
                    connection.execute(
                        """
                        SELECT COUNT(*)
                        FROM resume_render_artifacts AS artifact
                        LEFT JOIN resume_presentations AS presentation
                          ON presentation.presentation_id = artifact.presentation_id
                        LEFT JOIN resume_revisions AS revision
                          ON revision.revision_id = artifact.resume_revision_id
                        WHERE presentation.presentation_id IS NULL
                           OR presentation.resume_revision_id <> artifact.resume_revision_id
                           OR presentation.resume_id <> artifact.resume_id
                           OR presentation.mode <> artifact.mode
                           OR presentation.template_id <> artifact.template_id
                           OR presentation.source_content_hash <> artifact.source_content_hash
                           OR revision.revision_id IS NULL
                           OR revision.resume_id <> artifact.resume_id
                           OR revision.content_hash <> artifact.source_content_hash
                           OR (
                                artifact.artifact_state = 'formal'
                                AND (
                                    revision.status <> 'approved'
                                    OR revision.approved_content_hash
                                       <> revision.content_hash
                                    OR revision.approved_candidate_facts_fingerprint
                                       <> revision.candidate_facts_fingerprint
                                    OR revision.approved_opportunity_source_fingerprint
                                       <> revision.opportunity_source_fingerprint
                                    OR revision.approved_analysis_context_fingerprint
                                       <> revision.analysis_context_fingerprint
                                    OR revision.approved_at = ''
                                )
                              )
                        """
                    ).fetchone()[0]
                ),
                "invalidVariantLineageBindings": int(
                    connection.execute(
                        """
                        SELECT COUNT(*)
                        FROM resume_variant_lineage AS lineage
                        LEFT JOIN resume_revisions AS initial_revision
                          ON initial_revision.revision_id = lineage.initial_revision_id
                        LEFT JOIN resume_documents AS variant_document
                          ON variant_document.resume_id = lineage.resume_id
                        LEFT JOIN resume_revisions AS source_revision
                          ON source_revision.revision_id = lineage.source_master_revision_id
                        LEFT JOIN resume_documents AS master_document
                          ON master_document.resume_id = source_revision.resume_id
                        WHERE initial_revision.revision_id IS NULL
                           OR initial_revision.resume_id <> lineage.resume_id
                           OR initial_revision.version <> 1
                           OR initial_revision.candidate_facts_fingerprint
                              <> lineage.source_candidate_facts_fingerprint
                           OR variant_document.document_kind <> 'job_variant'
                           OR source_revision.revision_id IS NULL
                           OR source_revision.content_hash
                              <> lineage.source_master_content_hash
                           OR source_revision.candidate_facts_fingerprint
                              <> lineage.source_candidate_facts_fingerprint
                           OR master_document.document_kind <> 'master'
                           OR variant_document.profile_id <> master_document.profile_id
                        """
                    ).fetchone()[0]
                ),
                "proposalsWithoutCreatedEvent": int(
                    connection.execute(
                        """
                        SELECT COUNT(*)
                        FROM resume_ai_proposals AS proposal
                        WHERE NOT EXISTS (
                            SELECT 1 FROM resume_ai_proposal_events AS event
                            WHERE event.proposal_id = proposal.proposal_id
                              AND event.action = 'created'
                        )
                        """
                    ).fetchone()[0]
                ),
                "invalidProposalSourceBindings": int(
                    connection.execute(
                        """
                        SELECT COUNT(*)
                        FROM resume_ai_proposals AS proposal
                        LEFT JOIN resume_revisions AS revision
                          ON revision.revision_id = proposal.base_revision_id
                        WHERE revision.revision_id IS NULL
                           OR revision.resume_id <> proposal.resume_id
                           OR revision.content_hash <> proposal.base_content_hash
                           OR revision.candidate_facts_fingerprint
                              <> proposal.base_candidate_facts_fingerprint
                           OR revision.opportunity_source_fingerprint
                              <> proposal.base_opportunity_source_fingerprint
                           OR revision.analysis_context_fingerprint
                              <> proposal.base_analysis_context_fingerprint
                        """
                    ).fetchone()[0]
                ),
                "readyOrAppliedProposalsWithPendingBlocks": int(
                    connection.execute(
                        """
                        SELECT COUNT(*)
                        FROM resume_ai_proposals AS proposal
                        WHERE proposal.status IN ('ready_to_apply', 'applied')
                          AND EXISTS (
                              SELECT 1 FROM resume_ai_proposal_blocks AS block
                              WHERE block.proposal_id = proposal.proposal_id
                                AND block.decision = 'pending'
                          )
                        """
                    ).fetchone()[0]
                ),
                "invalidAppliedProposalBindings": int(
                    connection.execute(
                        """
                        SELECT COUNT(*)
                        FROM resume_ai_proposals AS proposal
                        LEFT JOIN resume_revisions AS revision
                          ON revision.revision_id = proposal.applied_revision_id
                        WHERE proposal.status = 'applied'
                          AND (
                              proposal.applied_by <> 'user'
                              OR proposal.applied_at = ''
                              OR revision.revision_id IS NULL
                              OR revision.resume_id <> proposal.resume_id
                              OR revision.parent_revision_id <> proposal.base_revision_id
                              OR revision.content_hash <> proposal.applied_content_hash
                          )
                        """
                    ).fetchone()[0]
                ),
                "invalidProposalCandidateFactRefs": int(
                    connection.execute(
                        """
                        SELECT COUNT(*)
                        FROM resume_ai_proposal_blocks AS block,
                             json_each(block.candidate_fact_refs_json) AS reference
                        WHERE CAST(reference.value AS TEXT) NOT LIKE 'profile:%'
                          AND CAST(reference.value AS TEXT) NOT LIKE 'claim:%'
                        """
                    ).fetchone()[0]
                ),
                "invalidProposalEventChains": int(
                    connection.execute(
                        """
                        SELECT COUNT(*)
                        FROM resume_ai_proposal_events AS event
                        WHERE (
                            event.event_sequence = 1
                            AND (
                                event.action <> 'created'
                                OR event.from_status <> ''
                                OR event.from_revision <> 0
                            )
                        )
                        OR (
                            event.event_sequence > 1
                            AND NOT EXISTS (
                                SELECT 1
                                FROM resume_ai_proposal_events AS previous
                                WHERE previous.proposal_id = event.proposal_id
                                  AND previous.event_sequence =
                                        event.event_sequence - 1
                                  AND previous.to_status = event.from_status
                                  AND previous.to_revision = event.from_revision
                            )
                        )
                        OR event.event_sequence <> (
                            SELECT COUNT(*)
                            FROM resume_ai_proposal_events AS prior
                            WHERE prior.proposal_id = event.proposal_id
                              AND prior.event_sequence <= event.event_sequence
                        )
                        """
                    ).fetchone()[0]
                ),
                "proposalStateWithoutMatchingLastEvent": int(
                    connection.execute(
                        """
                        SELECT COUNT(*)
                        FROM resume_ai_proposals AS proposal
                        WHERE NOT EXISTS (
                            SELECT 1
                            FROM resume_ai_proposal_events AS event
                            WHERE event.proposal_id = proposal.proposal_id
                              AND event.event_sequence = (
                                  SELECT MAX(latest.event_sequence)
                                  FROM resume_ai_proposal_events AS latest
                                  WHERE latest.proposal_id = proposal.proposal_id
                              )
                              AND event.to_status = proposal.status
                              AND event.to_revision = proposal.revision
                        )
                        """
                    ).fetchone()[0]
                ),
            }
        sidecar_paths = (
            self.path,
            self.path.with_name(f"{self.path.name}-wal"),
            self.path.with_name(f"{self.path.name}-shm"),
        )
        size_bytes = sum(
            path.stat().st_size for path in sidecar_paths if path.exists()
        )
        quick_check = [str(row[0]) for row in quick_check_rows]
        company_research_v2_health = self.company_research_v2().health_report()
        lifecycle_healthy = (
            lifecycle_invariants["sourceDocumentsWithoutLifecycle"] == 0
            and lifecycle_invariants["inactiveDocumentsWithCodexAccess"] == 0
            and lifecycle_invariants["purgedDocumentsWithContent"] == 0
            and lifecycle_invariants["currentRetentionPolicyCount"] == 1
        )
        multimodal_healthy = all(value == 0 for value in multimodal_invariants.values())
        contribution_hypotheses_healthy = all(
            value == 0 for value in contribution_hypothesis_invariants.values()
        )
        resume_product_healthy = all(
            value == 0 for value in resume_product_invariants.values()
        )
        return {
            "healthy": (
                quick_check == ["ok"]
                and not foreign_key_rows
                and bool(company_research_v2_health["healthy"])
                and lifecycle_healthy
                and multimodal_healthy
                and contribution_hypotheses_healthy
                and resume_product_healthy
            ),
            "quickCheck": quick_check,
            "foreignKeyViolationCount": len(foreign_key_rows),
            "schemaVersion": user_version,
            "expectedSchemaVersion": CAREER_SCHEMA_VERSION,
            "journalMode": journal_mode,
            "databaseSizeBytes": size_bytes,
            "tableCounts": table_counts,
            "companyResearchV2": company_research_v2_health,
            "sourceDocumentLifecycle": {
                "healthy": lifecycle_healthy,
                "invariants": lifecycle_invariants,
            },
            "sourceDocumentMultimodal": {
                "healthy": multimodal_healthy,
                "invariants": multimodal_invariants,
            },
            "candidateContributionHypotheses": {
                "healthy": contribution_hypotheses_healthy,
                "invariants": contribution_hypothesis_invariants,
            },
            "resumeProduct": {
                "healthy": resume_product_healthy,
                "invariants": resume_product_invariants,
            },
            "path": str(self.path),
        }

    def create_backup(self, destination: Path | None = None) -> dict[str, object]:
        """Create a consistent SQLite snapshot, including committed WAL data."""

        health = self.integrity_report()
        if not health["healthy"]:
            raise RuntimeError("数据库完整性检查未通过，已拒绝覆盖式备份")
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        target = destination or (
            self.path.parent
            / "backups"
            / f"{self.path.stem}_v{CAREER_SCHEMA_VERSION}_{timestamp}.sqlite3"
        )
        target = target.resolve()
        if target == self.path.resolve():
            raise ValueError("备份路径不能与当前数据库相同")
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            raise FileExistsError(f"备份文件已存在：{target}")
        source = self._connect()
        backup = sqlite3.connect(target)
        try:
            source.backup(backup)
        finally:
            backup.close()
            source.close()
        digest = sha256(target.read_bytes()).hexdigest()
        return {
            "path": str(target),
            "sha256": digest,
            "sizeBytes": target.stat().st_size,
            "schemaVersion": CAREER_SCHEMA_VERSION,
            "createdAt": datetime.now(timezone.utc).isoformat(),
        }

    def load_integration_cursor(self, source_key: str) -> int:
        normalized = source_key.strip()
        if not normalized:
            raise ValueError("集成游标名称不能为空")
        with self._connection() as connection:
            row = connection.execute(
                "SELECT cursor_value FROM integration_cursors WHERE source_key = ?",
                (normalized,),
            ).fetchone()
        return int(row["cursor_value"]) if row is not None else 0

    def save_integration_cursor(self, source_key: str, cursor_value: int) -> None:
        normalized = source_key.strip()
        if not normalized:
            raise ValueError("集成游标名称不能为空")
        value = max(0, int(cursor_value))
        updated_at = datetime.now(timezone.utc).isoformat()
        with self._connection() as connection:
            connection.execute(
                """
                INSERT INTO integration_cursors(source_key, cursor_value, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(source_key) DO UPDATE SET
                    cursor_value = MAX(integration_cursors.cursor_value, excluded.cursor_value),
                    updated_at = excluded.updated_at
                """,
                (normalized, value, updated_at),
            )

    @staticmethod
    def _decode_integration_state(payload_json: str, state_key: str) -> dict[str, Any]:
        try:
            payload = json.loads(payload_json)
        except json.JSONDecodeError as exc:
            raise RuntimeError(f"集成状态{state_key}已损坏，已停止执行") from exc
        if not isinstance(payload, dict):
            raise RuntimeError(f"集成状态{state_key}格式无效，已停止执行")
        return payload

    def load_integration_state(self, state_key: str) -> dict[str, Any] | None:
        normalized = state_key.strip()
        if not normalized:
            raise ValueError("集成状态名称不能为空")
        with self._connection() as connection:
            row = connection.execute(
                "SELECT payload_json FROM integration_states WHERE state_key = ?",
                (normalized,),
            ).fetchone()
        if row is None:
            return None
        return self._decode_integration_state(str(row["payload_json"]), normalized)

    def create_integration_state_if_absent(
        self,
        state_key: str,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        """Atomically bind immutable integration state and return the stored value."""

        normalized = state_key.strip()
        if not normalized:
            raise ValueError("集成状态名称不能为空")
        if not isinstance(payload, dict):
            raise ValueError("集成状态必须是对象")
        payload_json = json.dumps(payload, ensure_ascii=False, sort_keys=True)
        now = datetime.now(timezone.utc).isoformat()
        with self._connection() as connection:
            connection.execute(
                """
                INSERT OR IGNORE INTO integration_states(
                    state_key, payload_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?)
                """,
                (normalized, payload_json, now, now),
            )
            row = connection.execute(
                "SELECT payload_json FROM integration_states WHERE state_key = ?",
                (normalized,),
            ).fetchone()
        if row is None:
            raise RuntimeError("集成状态创建失败")
        return self._decode_integration_state(str(row["payload_json"]), normalized)

    def save_integration_state(
        self,
        state_key: str,
        payload: dict[str, Any],
    ) -> None:
        normalized = state_key.strip()
        if not normalized:
            raise ValueError("集成状态名称不能为空")
        if not isinstance(payload, dict):
            raise ValueError("集成状态必须是对象")
        payload_json = json.dumps(payload, ensure_ascii=False, sort_keys=True)
        now = datetime.now(timezone.utc).isoformat()
        with self._connection() as connection:
            connection.execute(
                """
                INSERT INTO integration_states(
                    state_key, payload_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?)
                ON CONFLICT(state_key) DO UPDATE SET
                    payload_json = excluded.payload_json,
                    updated_at = excluded.updated_at
                """,
                (normalized, payload_json, now, now),
            )

    def delete_integration_state(self, state_key: str) -> bool:
        normalized = state_key.strip()
        if not normalized:
            raise ValueError("集成状态名称不能为空")
        with self._connection() as connection:
            deleted = connection.execute(
                "DELETE FROM integration_states WHERE state_key = ?",
                (normalized,),
            )
        return deleted.rowcount == 1

    def claim_discovery_task(
        self,
        cycle: int,
        task_id: str,
        *,
        lease_seconds: int = 600,
    ) -> str:
        """Atomically claim one discovery task across processes and restarts."""

        normalized_cycle = max(0, int(cycle))
        normalized_task_id = task_id.strip()
        if not normalized_task_id:
            raise ValueError("搜索任务标识不能为空")
        now = datetime.now(timezone.utc)
        now_text = now.isoformat()
        lease_expires_at = (
            now + timedelta(seconds=max(60, min(int(lease_seconds), 3600)))
        ).isoformat()
        claim_token = f"discovery_{uuid4().hex}{uuid4().hex}"
        claim_token_hash = sha256(claim_token.encode("utf-8")).hexdigest()
        with self._connection() as connection:
            claimed = connection.execute(
                """
                INSERT INTO discovery_task_runs(
                    cycle, task_id, status, claim_token_hash,
                    lease_expires_at, attempt_count, detected_result_count,
                    last_error, created_at, updated_at
                ) VALUES (?, ?, 'claimed', ?, ?, 1, 0, '', ?, ?)
                ON CONFLICT(cycle, task_id) DO UPDATE SET
                    status = 'claimed',
                    claim_token_hash = excluded.claim_token_hash,
                    lease_expires_at = excluded.lease_expires_at,
                    attempt_count = discovery_task_runs.attempt_count + 1,
                    last_error = '',
                    updated_at = excluded.updated_at
                WHERE discovery_task_runs.status <> 'completed'
                  AND (
                    discovery_task_runs.status = 'pending'
                    OR discovery_task_runs.lease_expires_at <= excluded.updated_at
                  )
                """,
                (
                    normalized_cycle,
                    normalized_task_id,
                    claim_token_hash,
                    lease_expires_at,
                    now_text,
                    now_text,
                ),
            )
            if claimed.rowcount == 1:
                return claim_token
            row = connection.execute(
                """
                SELECT status, lease_expires_at FROM discovery_task_runs
                WHERE cycle = ? AND task_id = ?
                """,
                (normalized_cycle, normalized_task_id),
            ).fetchone()
        if row is not None and str(row["status"]) == "completed":
            raise RuntimeError("搜索任务已经完成，请刷新计划状态")
        lease_text = str(row["lease_expires_at"]) if row is not None else ""
        raise RuntimeError(
            "搜索任务正在另一个窗口执行或处于失败冷却期"
            + (f"（租约至{lease_text}）" if lease_text else "")
        )

    def complete_discovery_task(
        self,
        cycle: int,
        task_id: str,
        claim_token: str,
        *,
        detected_result_count: int,
        result_cursor_key: str,
    ) -> None:
        normalized_task_id = task_id.strip()
        token_hash = sha256(claim_token.encode("utf-8")).hexdigest()
        detected = max(0, int(detected_result_count))
        now = datetime.now(timezone.utc).isoformat()
        cursor_key = result_cursor_key.strip()
        if not normalized_task_id or not claim_token or not cursor_key:
            raise ValueError("完成搜索任务所需的绑定信息不完整")
        with self._connection() as connection:
            completed = connection.execute(
                """
                UPDATE discovery_task_runs
                SET status = 'completed', claim_token_hash = '',
                    lease_expires_at = '', detected_result_count = ?,
                    last_error = '', updated_at = ?
                WHERE cycle = ? AND task_id = ? AND status = 'claimed'
                  AND claim_token_hash = ?
                """,
                (detected, now, max(0, int(cycle)), normalized_task_id, token_hash),
            )
            if completed.rowcount != 1:
                raise RuntimeError("搜索任务租约已失效，不能写入完成标记")
            connection.execute(
                """
                INSERT INTO integration_cursors(source_key, cursor_value, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(source_key) DO UPDATE SET
                    cursor_value = MAX(integration_cursors.cursor_value, excluded.cursor_value),
                    updated_at = excluded.updated_at
                """,
                (cursor_key, detected + 1, now),
            )

    def cooldown_discovery_task(
        self,
        cycle: int,
        task_id: str,
        claim_token: str,
        *,
        error: str,
        cooldown_seconds: int = 120,
    ) -> bool:
        normalized_task_id = task_id.strip()
        if not normalized_task_id or not claim_token:
            return False
        token_hash = sha256(claim_token.encode("utf-8")).hexdigest()
        now = datetime.now(timezone.utc)
        with self._connection() as connection:
            updated = connection.execute(
                """
                UPDATE discovery_task_runs
                SET status = 'cooldown', claim_token_hash = '',
                    lease_expires_at = ?, last_error = ?, updated_at = ?
                WHERE cycle = ? AND task_id = ? AND status = 'claimed'
                  AND claim_token_hash = ?
                """,
                (
                    (
                        now
                        + timedelta(
                            seconds=max(30, min(int(cooldown_seconds), 3600))
                        )
                    ).isoformat(),
                    error.strip()[:1000],
                    now.isoformat(),
                    max(0, int(cycle)),
                    normalized_task_id,
                    token_hash,
                ),
            )
        return updated.rowcount == 1

    def release_discovery_task_cooldowns(self, cycle: int) -> int:
        """Allow an explicit successful manual probe to resume paused tasks."""

        now = datetime.now(timezone.utc).isoformat()
        with self._connection() as connection:
            released = connection.execute(
                """
                UPDATE discovery_task_runs
                SET status = 'pending', lease_expires_at = '',
                    last_error = '', updated_at = ?
                WHERE cycle = ? AND status = 'cooldown'
                """,
                (now, max(0, int(cycle))),
            )
        return released.rowcount

    @staticmethod
    def _profile_fact_payload(profile: CandidateProfile) -> dict[str, Any]:
        payload = profile.to_dict()
        for field_name in CANDIDATE_PREFERENCE_FIELDS:
            payload.pop(field_name, None)
        return payload

    @staticmethod
    def _preferences_from_row(row: sqlite3.Row) -> CandidatePreferences:
        payload = json.loads(row["payload_json"])
        payload.update(
            {
                "profile_id": str(row["profile_id"]),
                "version": int(row["version"]),
                "actor": str(row["actor"]),
                "source": str(row["source"]),
                "created_at": str(row["created_at"]),
                "updated_at": str(row["updated_at"]),
            }
        )
        return CandidatePreferences.from_dict(payload)

    @classmethod
    def _load_preferences_from_connection(
        cls,
        connection: sqlite3.Connection,
        profile_id: str,
        *,
        fallback_profile: CandidateProfile | None = None,
    ) -> CandidatePreferences:
        row = connection.execute(
            """
            SELECT profile_id, version, payload_json, actor, source,
                   created_at, updated_at
            FROM candidate_preferences WHERE profile_id = ?
            """,
            (profile_id,),
        ).fetchone()
        if row is not None:
            return cls._preferences_from_row(row)
        if fallback_profile is not None:
            return CandidatePreferences.from_profile(fallback_profile)
        return CandidatePreferences(profile_id=profile_id)

    @classmethod
    def _load_profile_from_connection(
        cls,
        connection: sqlite3.Connection,
        profile_id: str,
    ) -> CandidateProfile:
        row = connection.execute(
            """
            SELECT payload_json FROM candidate_profiles WHERE profile_id = ?
            """,
            (profile_id,),
        ).fetchone()
        profile = (
            CandidateProfile.from_dict(json.loads(row["payload_json"]))
            if row is not None
            else CandidateProfile(profile_id=profile_id)
        )
        preferences = cls._load_preferences_from_connection(
            connection,
            profile_id,
            fallback_profile=profile,
        )
        return preferences.apply_to_profile(profile)

    @classmethod
    def _write_profile_facts_to_connection(
        cls,
        connection: sqlite3.Connection,
        profile: CandidateProfile,
        *,
        updated_at: str,
    ) -> None:
        profile.updated_at = updated_at
        connection.execute(
            """
            INSERT INTO candidate_profiles(profile_id, payload_json, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(profile_id) DO UPDATE SET
                payload_json = excluded.payload_json,
                updated_at = excluded.updated_at
            """,
            (
                profile.profile_id,
                json.dumps(
                    cls._profile_fact_payload(profile),
                    ensure_ascii=False,
                    sort_keys=True,
                ),
                updated_at,
            ),
        )

    @classmethod
    def _write_preferences_to_connection(
        cls,
        connection: sqlite3.Connection,
        preferences: CandidatePreferences,
        *,
        actor: str,
        source: str,
        action: str,
        draft_id: str = "",
        authorization: dict[str, Any] | None = None,
        now: str | None = None,
    ) -> tuple[CandidatePreferences, dict[str, Any]]:
        normalized_actor = actor.strip() or "system"
        normalized_source = source.strip() or "unknown"
        timestamp = now or datetime.now(timezone.utc).isoformat()
        current_row = connection.execute(
            """
            SELECT profile_id, version, payload_json, actor, source,
                   created_at, updated_at
            FROM candidate_preferences WHERE profile_id = ?
            """,
            (preferences.profile_id,),
        ).fetchone()
        current = cls._preferences_from_row(current_row) if current_row else None
        previous_version = current.version if current is not None else 0
        created_at = current.created_at if current is not None else timestamp
        stored = CandidatePreferences.from_dict(
            {
                **preferences.semantic_dict(),
                "profile_id": preferences.profile_id,
                "version": previous_version + 1,
                "actor": normalized_actor,
                "source": normalized_source,
                "created_at": created_at,
                "updated_at": timestamp,
            }
        )
        semantic_payload = stored.semantic_dict()
        payload_json = json.dumps(
            semantic_payload,
            ensure_ascii=False,
            sort_keys=True,
        )
        fingerprint = candidate_preferences_fingerprint(stored)
        connection.execute(
            """
            INSERT INTO candidate_preferences(
                profile_id, version, payload_json, fingerprint,
                actor, source, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(profile_id) DO UPDATE SET
                version = excluded.version,
                payload_json = excluded.payload_json,
                fingerprint = excluded.fingerprint,
                actor = excluded.actor,
                source = excluded.source,
                updated_at = excluded.updated_at
            """,
            (
                stored.profile_id,
                stored.version,
                payload_json,
                fingerprint,
                stored.actor,
                stored.source,
                stored.created_at,
                stored.updated_at,
            ),
        )
        history_id = f"preference_history_{uuid4().hex}"
        connection.execute(
            """
            INSERT INTO candidate_preference_history(
                history_id, profile_id, version, previous_version,
                fingerprint, payload_json, actor, source, action,
                draft_id, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                history_id,
                stored.profile_id,
                stored.version,
                previous_version,
                fingerprint,
                payload_json,
                stored.actor,
                stored.source,
                action,
                draft_id,
                timestamp,
            ),
        )
        audit_id = f"preference_audit_{uuid4().hex}"
        audit_payload = {
            "action": action,
            "previousVersion": previous_version,
            "version": stored.version,
            "beforePreferenceFingerprint": (
                candidate_preferences_fingerprint(current) if current else ""
            ),
            "preferenceFingerprint": fingerprint,
            "authorization": authorization or {},
        }
        connection.execute(
            """
            INSERT INTO candidate_preference_audit_events(
                audit_id, profile_id, draft_id, actor, source,
                event_type, payload_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                audit_id,
                stored.profile_id,
                draft_id,
                stored.actor,
                stored.source,
                f"preference_{action}",
                json.dumps(audit_payload, ensure_ascii=False, sort_keys=True),
                timestamp,
            ),
        )
        return stored, {
            "auditId": audit_id,
            "profileId": stored.profile_id,
            "draftId": draft_id,
            "actor": stored.actor,
            "source": stored.source,
            "eventType": f"preference_{action}",
            "details": audit_payload,
            "createdAt": timestamp,
        }

    def load_candidate_preferences(
        self,
        profile_id: str = "primary",
    ) -> CandidatePreferences:
        normalized_id = profile_id.strip() or "primary"
        with self._connection() as connection:
            profile = self._load_profile_from_connection(connection, normalized_id)
            return self._load_preferences_from_connection(
                connection,
                normalized_id,
                fallback_profile=profile,
            )

    def load_profile(self, profile_id: str = "primary") -> CandidateProfile:
        normalized_id = profile_id.strip() or "primary"
        with self._connection() as connection:
            return self._load_profile_from_connection(connection, normalized_id)

    def save_profile(self, profile: CandidateProfile) -> None:
        """Persist a legacy combined profile without stale cross-domain writes.

        Candidate facts and mutable preferences now have independent versioning.
        On an existing profile, a caller that changes both domains without CAS is
        treated as a facts-only writer.  Explicit full-form editors must use
        ``save_profile_with_preferences_if_current`` so a stale facts snapshot
        cannot overwrite a newer preference version.
        """

        profile.validate()
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            fact_row = connection.execute(
                "SELECT profile_id FROM candidate_profiles WHERE profile_id = ?",
                (profile.profile_id,),
            ).fetchone()
            preference_row = connection.execute(
                "SELECT profile_id FROM candidate_preferences WHERE profile_id = ?",
                (profile.profile_id,),
            ).fetchone()
            existing = self._load_profile_from_connection(
                connection,
                profile.profile_id,
            )
            facts_changed = (
                fact_row is None
                or candidate_profile_fingerprint(existing)
                != candidate_profile_fingerprint(profile)
            )
            preferences_changed = (
                preference_row is None
                or candidate_preferences_fingerprint(existing)
                != candidate_preferences_fingerprint(profile)
            )
            if not facts_changed:
                profile.updated_at = existing.updated_at
            else:
                self._write_profile_facts_to_connection(
                    connection,
                    profile,
                    updated_at=datetime.now(timezone.utc).isoformat(),
                )
            if preferences_changed and (fact_row is None or not facts_changed):
                self._write_preferences_to_connection(
                    connection,
                    CandidatePreferences.from_profile(profile),
                    actor="user",
                    source="candidate_profile_compat",
                    action="create" if preference_row is None else "legacy_update",
                )

    def save_profile_facts(self, profile: CandidateProfile) -> None:
        """Persist only immutable/evidence-backed candidate facts.

        Preference rows, versions, history and audit records are never read for
        authorization and are never written by this method.
        """

        profile.validate()
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            existing = self._load_profile_from_connection(
                connection,
                profile.profile_id,
            )
            fact_row = connection.execute(
                "SELECT profile_id FROM candidate_profiles WHERE profile_id = ?",
                (profile.profile_id,),
            ).fetchone()
            if (
                fact_row is not None
                and candidate_profile_fingerprint(existing)
                == candidate_profile_fingerprint(profile)
            ):
                profile.updated_at = existing.updated_at
                return
            self._write_profile_facts_to_connection(
                connection,
                profile,
                updated_at=datetime.now(timezone.utc).isoformat(),
            )

    def save_profile_with_preferences_if_current(
        self,
        profile: CandidateProfile,
        *,
        expected_fact_fingerprint: str,
        expected_preference_fingerprint: str,
    ) -> bool:
        """Atomically save an explicit full-form edit using two-domain CAS."""

        profile.validate()
        normalized_fact = expected_fact_fingerprint.strip()
        normalized_preferences = expected_preference_fingerprint.strip()
        if len(normalized_fact) != 64 or len(normalized_preferences) != 64:
            return False
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            existing = self._load_profile_from_connection(
                connection,
                profile.profile_id,
            )
            if (
                candidate_profile_fingerprint(existing) != normalized_fact
                or candidate_preferences_fingerprint(existing)
                != normalized_preferences
            ):
                return False
            facts_changed = (
                candidate_profile_fingerprint(existing)
                != candidate_profile_fingerprint(profile)
            )
            preferences_changed = (
                candidate_preferences_fingerprint(existing)
                != candidate_preferences_fingerprint(profile)
            )
            if facts_changed:
                self._write_profile_facts_to_connection(
                    connection,
                    profile,
                    updated_at=datetime.now(timezone.utc).isoformat(),
                )
            else:
                profile.updated_at = existing.updated_at
            if preferences_changed:
                self._write_preferences_to_connection(
                    connection,
                    CandidatePreferences.from_profile(profile),
                    actor="user",
                    source="desktop_profile_form",
                    action="full_form_update",
                )
        return True

    def save_profile_if_current(
        self,
        profile: CandidateProfile,
        expected_fingerprint: str,
    ) -> bool:
        """Fail-closed CAS for the legacy preference editor.

        The token is always a preference fingerprint.  Facts are required to be
        unchanged and are never written by this compatibility method.
        """

        profile.validate()
        normalized_expected = expected_fingerprint.strip()
        if len(normalized_expected) != 64:
            return False
        with self._connection() as connection:
            # Acquire the write reservation before reading so another editor cannot
            # commit between the fingerprint check and this save.
            connection.execute("BEGIN IMMEDIATE")
            existing = self._load_profile_from_connection(
                connection,
                profile.profile_id,
            )
            current_fact_fingerprint = candidate_profile_fingerprint(existing)
            current_preference_fingerprint = candidate_preferences_fingerprint(existing)
            if current_preference_fingerprint != normalized_expected:
                return False
            facts_changed = (
                current_fact_fingerprint != candidate_profile_fingerprint(profile)
            )
            preferences_changed = (
                current_preference_fingerprint
                != candidate_preferences_fingerprint(profile)
            )
            if facts_changed:
                return False
            if not preferences_changed:
                profile.updated_at = existing.updated_at
                return True
            profile.updated_at = existing.updated_at
            self._write_preferences_to_connection(
                connection,
                CandidatePreferences.from_profile(profile),
                actor="user",
                source="legacy_profile_cas",
                action="legacy_update",
            )
        return True

    @staticmethod
    def _preference_draft_from_row(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "draft_id": str(row["draft_id"]),
            "profile_id": str(row["profile_id"]),
            "base_fingerprint": str(row["base_fingerprint"]),
            "patch": json.loads(row["patch_json"]),
            "before_preferences": json.loads(row["before_json"]),
            "after_preferences": json.loads(row["after_json"]),
            "diff": json.loads(row["diff_json"]),
            "impact": json.loads(row["impact_json"]),
            "actor": str(row["actor"]),
            "source": str(row["source"]),
            "action": str(row["action"]),
            "status": str(row["status"]),
            "applied_version": int(row["applied_version"]),
            "authorization": json.loads(row["authorization_json"]),
            "created_at": str(row["created_at"]),
            "updated_at": str(row["updated_at"]),
        }

    def create_candidate_preference_draft_if_current(
        self,
        draft: dict[str, Any],
    ) -> tuple[bool, str]:
        """Persist one proposal only if its preference base is still current."""

        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            current = self._load_preferences_from_connection(
                connection,
                str(draft["profile_id"]),
            )
            current_fingerprint = candidate_preferences_fingerprint(current)
            if current_fingerprint != str(draft["base_fingerprint"]):
                return False, current_fingerprint
            connection.execute(
                """
                INSERT INTO candidate_preference_drafts(
                    draft_id, profile_id, base_fingerprint, patch_json,
                    before_json, after_json, diff_json, impact_json,
                    actor, source, action, status, applied_version,
                    authorization_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'draft', 0,
                          '{}', ?, ?)
                """,
                (
                    str(draft["draft_id"]),
                    str(draft["profile_id"]),
                    str(draft["base_fingerprint"]),
                    json.dumps(draft["patch"], ensure_ascii=False, sort_keys=True),
                    json.dumps(
                        draft["before_preferences"],
                        ensure_ascii=False,
                        sort_keys=True,
                    ),
                    json.dumps(
                        draft["after_preferences"],
                        ensure_ascii=False,
                        sort_keys=True,
                    ),
                    json.dumps(draft["diff"], ensure_ascii=False, sort_keys=True),
                    json.dumps(draft["impact"], ensure_ascii=False, sort_keys=True),
                    str(draft["actor"]),
                    str(draft["source"]),
                    str(draft["action"]),
                    str(draft["created_at"]),
                    str(draft["updated_at"]),
                ),
            )
            audit_payload = {
                "action": str(draft["action"]),
                "basePreferenceFingerprint": str(draft["base_fingerprint"]),
                "diff": draft["diff"],
                "impact": draft["impact"],
            }
            connection.execute(
                """
                INSERT INTO candidate_preference_audit_events(
                    audit_id, profile_id, draft_id, actor, source,
                    event_type, payload_json, created_at
                ) VALUES (?, ?, ?, ?, ?, 'preference_draft_created', ?, ?)
                """,
                (
                    f"preference_audit_{uuid4().hex}",
                    str(draft["profile_id"]),
                    str(draft["draft_id"]),
                    str(draft["actor"]),
                    str(draft["source"]),
                    json.dumps(audit_payload, ensure_ascii=False, sort_keys=True),
                    str(draft["created_at"]),
                ),
            )
        return True, current_fingerprint

    def get_candidate_preference_draft(
        self,
        draft_id: str,
    ) -> dict[str, Any] | None:
        with self._connection() as connection:
            row = connection.execute(
                """
                SELECT * FROM candidate_preference_drafts WHERE draft_id = ?
                """,
                (draft_id.strip(),),
            ).fetchone()
        return self._preference_draft_from_row(row) if row is not None else None

    def apply_candidate_preference_draft_if_current(
        self,
        draft_id: str,
        *,
        expected_fingerprint: str,
        actor: str,
        source: str,
        authorization: dict[str, Any],
    ) -> dict[str, Any]:
        """CAS-apply one persisted draft and append version/history/audit rows."""

        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            fact_row_before = connection.execute(
                """
                SELECT payload_json, updated_at FROM candidate_profiles
                WHERE profile_id = (
                    SELECT profile_id FROM candidate_preference_drafts
                    WHERE draft_id = ?
                )
                """,
                (draft_id.strip(),),
            ).fetchone()
            row = connection.execute(
                """
                SELECT * FROM candidate_preference_drafts WHERE draft_id = ?
                """,
                (draft_id.strip(),),
            ).fetchone()
            if row is None:
                return {"state": "not_found"}
            draft = self._preference_draft_from_row(row)
            if draft["status"] != "draft":
                return {"state": "not_applicable", "draft": draft}
            current = self._load_preferences_from_connection(
                connection,
                str(draft["profile_id"]),
            )
            current_fingerprint = candidate_preferences_fingerprint(current)
            if (
                current_fingerprint != expected_fingerprint
                or current_fingerprint != str(draft["base_fingerprint"])
            ):
                return {
                    "state": "conflict",
                    "current_fingerprint": current_fingerprint,
                    "draft": draft,
                }
            after = CandidatePreferences.from_dict(
                {
                    **dict(draft["after_preferences"]),
                    "profile_id": str(draft["profile_id"]),
                }
            )
            expected_after_fingerprint = candidate_preferences_fingerprint(after)
            stored, audit = self._write_preferences_to_connection(
                connection,
                after,
                actor=actor,
                source=source,
                action=str(draft["action"]),
                draft_id=str(draft["draft_id"]),
                authorization=authorization,
            )
            if candidate_preferences_fingerprint(stored) != expected_after_fingerprint:
                raise RuntimeError("偏好草稿应用后指纹不一致")
            connection.execute(
                """
                UPDATE candidate_preference_drafts
                SET status = 'applied', applied_version = ?,
                    authorization_json = ?, updated_at = ?
                WHERE draft_id = ? AND status = 'draft'
                """,
                (
                    stored.version,
                    json.dumps(authorization, ensure_ascii=False, sort_keys=True),
                    stored.updated_at,
                    str(draft["draft_id"]),
                ),
            )
            applied_row = connection.execute(
                """
                SELECT * FROM candidate_preference_drafts WHERE draft_id = ?
                """,
                (str(draft["draft_id"]),),
            ).fetchone()
            fact_row_after = connection.execute(
                """
                SELECT payload_json, updated_at FROM candidate_profiles
                WHERE profile_id = ?
                """,
                (str(draft["profile_id"]),),
            ).fetchone()
            fact_snapshot_before = (
                tuple(fact_row_before) if fact_row_before is not None else None
            )
            fact_snapshot_after = (
                tuple(fact_row_after) if fact_row_after is not None else None
            )
            if fact_snapshot_before != fact_snapshot_after:
                raise RuntimeError("偏好事务不得修改候选人事实行")
            return {
                "state": "applied",
                "preferences": stored,
                "draft": self._preference_draft_from_row(applied_row),
                "audit": audit,
                "fact_payload_unchanged": True,
            }

    def list_candidate_preference_history(
        self,
        profile_id: str = "primary",
        *,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        with self._connection() as connection:
            rows = connection.execute(
                """
                SELECT * FROM candidate_preference_history
                WHERE profile_id = ?
                ORDER BY version DESC, history_id DESC
                LIMIT ?
                """,
                (profile_id.strip() or "primary", max(1, min(int(limit), 100))),
            ).fetchall()
        return [
            {
                "history_id": str(row["history_id"]),
                "profile_id": str(row["profile_id"]),
                "version": int(row["version"]),
                "previous_version": int(row["previous_version"]),
                "fingerprint": str(row["fingerprint"]),
                "preferences": json.loads(row["payload_json"]),
                "actor": str(row["actor"]),
                "source": str(row["source"]),
                "action": str(row["action"]),
                "draft_id": str(row["draft_id"]),
                "created_at": str(row["created_at"]),
            }
            for row in rows
        ]

    @staticmethod
    def _candidate_preference_preset_from_row(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "preset_id": str(row["preset_id"]),
            "profile_id": str(row["profile_id"]),
            "name": str(row["name"]),
            "preferences": json.loads(row["payload_json"]),
            "version": int(row["version"]),
            "created_at": str(row["created_at"]),
            "updated_at": str(row["updated_at"]),
        }

    def list_candidate_preference_presets(
        self,
        profile_id: str = "primary",
    ) -> list[dict[str, Any]]:
        with self._connection() as connection:
            rows = connection.execute(
                """
                SELECT * FROM candidate_preference_presets
                WHERE profile_id = ?
                ORDER BY updated_at DESC, preset_id
                """,
                (profile_id.strip() or "primary",),
            ).fetchall()
        return [self._candidate_preference_preset_from_row(row) for row in rows]

    def create_candidate_preference_preset(
        self,
        *,
        preset_id: str,
        profile_id: str,
        name: str,
        preferences: dict[str, Any],
        created_at: str,
    ) -> dict[str, Any]:
        try:
            with self._connection() as connection:
                connection.execute(
                    """
                    INSERT INTO candidate_preference_presets(
                        preset_id, profile_id, name, payload_json,
                        version, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, 1, ?, ?)
                    """,
                    (
                        preset_id,
                        profile_id,
                        name,
                        json.dumps(preferences, ensure_ascii=False, sort_keys=True),
                        created_at,
                        created_at,
                    ),
                )
                row = connection.execute(
                    "SELECT * FROM candidate_preference_presets WHERE preset_id = ?",
                    (preset_id,),
                ).fetchone()
        except sqlite3.IntegrityError as exc:
            raise ValueError("偏好方案名称已存在") from exc
        if row is None:
            raise RuntimeError("偏好方案保存失败")
        return self._candidate_preference_preset_from_row(row)

    def update_candidate_preference_preset(
        self,
        preset_id: str,
        *,
        profile_id: str,
        expected_version: int,
        name: str | None,
        preferences: dict[str, Any] | None,
        updated_at: str,
    ) -> dict[str, Any] | None:
        try:
            with self._connection() as connection:
                connection.execute("BEGIN IMMEDIATE")
                current = connection.execute(
                    """
                    SELECT * FROM candidate_preference_presets
                    WHERE preset_id = ? AND profile_id = ?
                    """,
                    (preset_id.strip(), profile_id.strip() or "primary"),
                ).fetchone()
                if current is None:
                    return None
                if int(current["version"]) != int(expected_version):
                    raise ValueError("偏好方案已变化，请刷新后重试")
                next_name = name if name is not None else str(current["name"])
                next_preferences = (
                    preferences
                    if preferences is not None
                    else json.loads(current["payload_json"])
                )
                connection.execute(
                    """
                    UPDATE candidate_preference_presets
                    SET name = ?, payload_json = ?, version = version + 1,
                        updated_at = ?
                    WHERE preset_id = ? AND profile_id = ? AND version = ?
                    """,
                    (
                        next_name,
                        json.dumps(next_preferences, ensure_ascii=False, sort_keys=True),
                        updated_at,
                        preset_id.strip(),
                        profile_id.strip() or "primary",
                        int(expected_version),
                    ),
                )
                row = connection.execute(
                    """
                    SELECT * FROM candidate_preference_presets
                    WHERE preset_id = ? AND profile_id = ?
                    """,
                    (preset_id.strip(), profile_id.strip() or "primary"),
                ).fetchone()
        except sqlite3.IntegrityError as exc:
            raise ValueError("偏好方案名称已存在") from exc
        if row is None:
            return None
        return self._candidate_preference_preset_from_row(row)

    def delete_candidate_preference_preset(
        self,
        preset_id: str,
        *,
        profile_id: str,
        expected_version: int,
    ) -> bool:
        with self._connection() as connection:
            cursor = connection.execute(
                """
                DELETE FROM candidate_preference_presets
                WHERE preset_id = ? AND profile_id = ? AND version = ?
                """,
                (
                    preset_id.strip(),
                    profile_id.strip() or "primary",
                    int(expected_version),
                ),
            )
        return cursor.rowcount == 1

    def get_candidate_preference_history_version(
        self,
        profile_id: str,
        version: int,
    ) -> dict[str, Any] | None:
        with self._connection() as connection:
            row = connection.execute(
                """
                SELECT * FROM candidate_preference_history
                WHERE profile_id = ? AND version = ?
                """,
                (profile_id.strip() or "primary", int(version)),
            ).fetchone()
        if row is None:
            return None
        return {
            "history_id": str(row["history_id"]),
            "profile_id": str(row["profile_id"]),
            "version": int(row["version"]),
            "previous_version": int(row["previous_version"]),
            "fingerprint": str(row["fingerprint"]),
            "preferences": json.loads(row["payload_json"]),
            "actor": str(row["actor"]),
            "source": str(row["source"]),
            "action": str(row["action"]),
            "draft_id": str(row["draft_id"]),
            "created_at": str(row["created_at"]),
        }

    def list_candidate_preference_audit_events(
        self,
        profile_id: str = "primary",
        *,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        with self._connection() as connection:
            rows = connection.execute(
                """
                SELECT * FROM candidate_preference_audit_events
                WHERE profile_id = ?
                ORDER BY created_at DESC, audit_id DESC
                LIMIT ?
                """,
                (profile_id.strip() or "primary", max(1, min(int(limit), 200))),
            ).fetchall()
        return [
            {
                "auditId": str(row["audit_id"]),
                "profileId": str(row["profile_id"]),
                "draftId": str(row["draft_id"]),
                "actor": str(row["actor"]),
                "source": str(row["source"]),
                "eventType": str(row["event_type"]),
                "details": json.loads(row["payload_json"]),
                "createdAt": str(row["created_at"]),
            }
            for row in rows
        ]

    def record_candidate_preference_audit_event(
        self,
        *,
        profile_id: str,
        draft_id: str,
        actor: str,
        source: str,
        event_type: str,
        details: dict[str, Any],
    ) -> dict[str, Any]:
        timestamp = datetime.now(timezone.utc).isoformat()
        audit_id = f"preference_audit_{uuid4().hex}"
        with self._connection() as connection:
            connection.execute(
                """
                INSERT INTO candidate_preference_audit_events(
                    audit_id, profile_id, draft_id, actor, source,
                    event_type, payload_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    audit_id,
                    profile_id.strip() or "primary",
                    draft_id.strip(),
                    actor.strip(),
                    source.strip(),
                    event_type.strip(),
                    json.dumps(details, ensure_ascii=False, sort_keys=True),
                    timestamp,
                ),
            )
        return {
            "auditId": audit_id,
            "profileId": profile_id.strip() or "primary",
            "draftId": draft_id.strip(),
            "actor": actor.strip(),
            "source": source.strip(),
            "eventType": event_type.strip(),
            "details": details,
            "createdAt": timestamp,
        }

    @staticmethod
    def _candidate_evidence_record_from_row(
        row: sqlite3.Row,
    ) -> CandidateEvidenceRecord:
        return CandidateEvidenceRecord.from_dict(json.loads(row["payload_json"]))

    @staticmethod
    def _candidate_claim_from_row(row: sqlite3.Row) -> CandidateClaim:
        return CandidateClaim.from_dict(json.loads(row["payload_json"]))

    @staticmethod
    def _candidate_status_value(
        status: CandidateEvidenceStatus | str,
    ) -> str:
        return (
            status.value
            if isinstance(status, CandidateEvidenceStatus)
            else CandidateEvidenceStatus(status).value
        )

    @classmethod
    def _validate_candidate_evidence_aggregate(
        cls,
        record: CandidateEvidenceRecord,
        claims: list[CandidateClaim],
        *,
        required_status: CandidateEvidenceStatus,
    ) -> None:
        record.validate()
        if cls._candidate_status_value(record.status) != required_status.value:
            raise ValueError(f"候选人证据必须处于{required_status.value}状态")
        claim_ids: set[str] = set()
        for claim in claims:
            claim.validate()
            if claim.evidence_id != record.evidence_id:
                raise ValueError("候选人声明与目标证据不一致")
            if cls._candidate_status_value(claim.status) != required_status.value:
                raise ValueError(
                    f"候选人声明必须处于{required_status.value}状态"
                )
            if claim.claim_id in claim_ids:
                raise ValueError("同一候选人证据内不能出现重复声明标识")
            claim_ids.add(claim.claim_id)

    @staticmethod
    def _validate_candidate_evidence_supersession(
        connection: sqlite3.Connection,
        record: CandidateEvidenceRecord,
        *,
        require_confirmed_target: bool,
    ) -> None:
        target_id = record.supersedes_evidence_id.strip()
        if not target_id:
            return
        target_row = connection.execute(
            """
            SELECT profile_id, status FROM candidate_evidence_records
            WHERE evidence_id = ?
            """,
            (target_id,),
        ).fetchone()
        if target_row is None:
            raise ValueError("被取代的候选人证据不存在")
        if str(target_row["profile_id"]) != record.profile_id:
            raise ValueError("候选人证据不能跨档案取代其他记录")
        if require_confirmed_target and str(target_row["status"]) != (
            CandidateEvidenceStatus.USER_CONFIRMED.value
        ):
            raise ValueError("只有已确认的旧证据才能被新证据取代")

    def create_candidate_evidence_draft(
        self,
        record: CandidateEvidenceRecord,
        claims: list[CandidateClaim],
    ) -> None:
        """Atomically create an untrusted draft aggregate.

        Imported or model-produced material must enter through this method and
        can therefore never arrive already confirmed.
        """

        self._validate_candidate_evidence_aggregate(
            record,
            claims,
            required_status=CandidateEvidenceStatus.DRAFT,
        )
        if record.version != 1 or any(claim.version != 1 for claim in claims):
            raise ValueError("新建候选人证据及声明的版本必须为1")
        with self._connection() as connection:
            self._validate_candidate_evidence_supersession(
                connection,
                record,
                require_confirmed_target=False,
            )
            connection.execute(
                """
                INSERT INTO candidate_evidence_records(
                    evidence_id, profile_id, evidence_type, title, status,
                    version, payload_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record.evidence_id,
                    record.profile_id,
                    record.evidence_type,
                    record.title,
                    CandidateEvidenceStatus.DRAFT.value,
                    record.version,
                    json.dumps(record.to_dict(), ensure_ascii=False),
                    record.created_at,
                    record.updated_at,
                ),
            )
            connection.executemany(
                """
                INSERT INTO candidate_claims(
                    claim_id, evidence_id, claim_type, statement, status,
                    version, payload_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        claim.claim_id,
                        claim.evidence_id,
                        claim.claim_type,
                        claim.statement,
                        CandidateEvidenceStatus.DRAFT.value,
                        claim.version,
                        json.dumps(claim.to_dict(), ensure_ascii=False),
                        claim.created_at,
                        claim.updated_at,
                    )
                    for claim in claims
                ],
            )

    def get_candidate_evidence_record(
        self,
        evidence_id: str,
    ) -> CandidateEvidenceRecord | None:
        with self._connection() as connection:
            row = connection.execute(
                """
                SELECT payload_json FROM candidate_evidence_records
                WHERE evidence_id = ?
                """,
                (evidence_id.strip(),),
            ).fetchone()
        return self._candidate_evidence_record_from_row(row) if row else None

    def list_candidate_evidence_records(
        self,
        *,
        profile_id: str = "primary",
        status: str = "",
    ) -> list[CandidateEvidenceRecord]:
        normalized_profile_id = profile_id.strip()
        if not normalized_profile_id:
            raise ValueError("候选人档案标识不能为空")
        values: list[object] = [normalized_profile_id]
        status_filter = ""
        if status:
            status_filter = " AND status = ?"
            values.append(CandidateEvidenceStatus(status).value)
        with self._connection() as connection:
            rows = connection.execute(
                f"""
                SELECT payload_json FROM candidate_evidence_records
                WHERE profile_id = ?{status_filter}
                ORDER BY updated_at DESC, evidence_id
                """,
                values,
            ).fetchall()
        return [self._candidate_evidence_record_from_row(row) for row in rows]

    def list_candidate_claims(self, evidence_id: str) -> list[CandidateClaim]:
        with self._connection() as connection:
            rows = connection.execute(
                """
                SELECT payload_json FROM candidate_claims
                WHERE evidence_id = ?
                ORDER BY claim_id
                """,
                (evidence_id.strip(),),
            ).fetchall()
        return [self._candidate_claim_from_row(row) for row in rows]

    def update_candidate_evidence_draft(
        self,
        record: CandidateEvidenceRecord,
        claims: list[CandidateClaim],
        *,
        expected_version: int,
    ) -> None:
        """Replace one aggregate using optimistic concurrency.

        Every semantic edit is forced back to draft, invalidating prior
        confirmation before any downstream consumer can use the revision.
        """

        self._validate_candidate_evidence_aggregate(
            record,
            claims,
            required_status=CandidateEvidenceStatus.DRAFT,
        )
        if record.version != expected_version + 1:
            raise ValueError("更新后的候选人证据版本必须恰好增加1")
        if any(claim.version < 1 for claim in claims):
            raise ValueError("候选人声明版本无效")
        with self._connection() as connection:
            current = connection.execute(
                """
                SELECT profile_id, version, created_at
                FROM candidate_evidence_records WHERE evidence_id = ?
                """,
                (record.evidence_id,),
            ).fetchone()
            if current is None:
                raise ValueError("候选人证据不存在")
            if int(current["version"]) != int(expected_version):
                raise RuntimeError("候选人证据已被其他操作更新，请刷新后重试")
            if str(current["profile_id"]) != record.profile_id:
                raise ValueError("候选人证据不能移动到其他档案")
            if str(current["created_at"]) != record.created_at:
                raise ValueError("候选人证据创建时间不能被修改")
            self._validate_candidate_evidence_supersession(
                connection,
                record,
                require_confirmed_target=False,
            )
            updated = connection.execute(
                """
                UPDATE candidate_evidence_records
                SET evidence_type = ?, title = ?, status = ?, version = ?,
                    payload_json = ?, updated_at = ?
                WHERE evidence_id = ? AND version = ?
                """,
                (
                    record.evidence_type,
                    record.title,
                    CandidateEvidenceStatus.DRAFT.value,
                    record.version,
                    json.dumps(record.to_dict(), ensure_ascii=False),
                    record.updated_at,
                    record.evidence_id,
                    expected_version,
                ),
            )
            if updated.rowcount != 1:
                raise RuntimeError("候选人证据已被其他操作更新，请刷新后重试")
            connection.execute(
                "DELETE FROM candidate_claims WHERE evidence_id = ?",
                (record.evidence_id,),
            )
            connection.executemany(
                """
                INSERT INTO candidate_claims(
                    claim_id, evidence_id, claim_type, statement, status,
                    version, payload_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        claim.claim_id,
                        claim.evidence_id,
                        claim.claim_type,
                        claim.statement,
                        CandidateEvidenceStatus.DRAFT.value,
                        claim.version,
                        json.dumps(claim.to_dict(), ensure_ascii=False),
                        claim.created_at,
                        claim.updated_at,
                    )
                    for claim in claims
                ],
            )

    def confirm_candidate_evidence(
        self,
        evidence_id: str,
        *,
        expected_version: int,
        actor: str = "user",
    ) -> tuple[CandidateEvidenceRecord, list[CandidateClaim]]:
        if actor.strip().casefold() != "user":
            raise PermissionError("只有用户可以确认候选人能力证据")
        normalized_id = evidence_id.strip()
        now = datetime.now(timezone.utc).isoformat()
        with self._connection() as connection:
            record_row = connection.execute(
                "SELECT * FROM candidate_evidence_records WHERE evidence_id = ?",
                (normalized_id,),
            ).fetchone()
            if record_row is None:
                raise ValueError("候选人证据不存在")
            record = self._candidate_evidence_record_from_row(record_row)
            if int(record.version) != int(expected_version):
                raise RuntimeError("候选人证据已被其他操作更新，请刷新后重试")
            if self._candidate_status_value(record.status) != (
                CandidateEvidenceStatus.DRAFT.value
            ):
                raise ValueError("只有草稿候选人证据可以确认")
            claim_rows = connection.execute(
                """
                SELECT * FROM candidate_claims
                WHERE evidence_id = ? ORDER BY claim_id
                """,
                (normalized_id,),
            ).fetchall()
            claims = [self._candidate_claim_from_row(row) for row in claim_rows]
            if not claims:
                raise ValueError("候选人证据至少需要一条原子声明才能确认")
            if any(
                self._candidate_status_value(claim.status)
                != CandidateEvidenceStatus.DRAFT.value
                for claim in claims
            ):
                raise ValueError("候选人证据中的声明状态不一致，无法确认")
            self._validate_candidate_evidence_supersession(
                connection,
                record,
                require_confirmed_target=True,
            )
            confirmed_record = replace(
                record,
                status=CandidateEvidenceStatus.USER_CONFIRMED,
                version=record.version + 1,
                updated_at=now,
                confirmed_at=now,
                rejected_at="",
                rejection_reason="",
            )
            confirmed_claims = [
                replace(
                    claim,
                    status=CandidateEvidenceStatus.USER_CONFIRMED,
                    version=claim.version + 1,
                    updated_at=now,
                    confirmed_at=now,
                    rejected_at="",
                    rejection_reason="",
                )
                for claim in claims
            ]
            confirmed_record.validate()
            for claim in confirmed_claims:
                claim.validate()
            updated = connection.execute(
                """
                UPDATE candidate_evidence_records
                SET status = ?, version = ?, payload_json = ?, updated_at = ?
                WHERE evidence_id = ? AND version = ? AND status = 'draft'
                """,
                (
                    CandidateEvidenceStatus.USER_CONFIRMED.value,
                    confirmed_record.version,
                    json.dumps(confirmed_record.to_dict(), ensure_ascii=False),
                    now,
                    normalized_id,
                    expected_version,
                ),
            )
            if updated.rowcount != 1:
                raise RuntimeError("候选人证据已被其他操作更新，请刷新后重试")
            for claim in confirmed_claims:
                claim_update = connection.execute(
                    """
                    UPDATE candidate_claims
                    SET status = ?, version = ?, payload_json = ?, updated_at = ?
                    WHERE claim_id = ? AND evidence_id = ? AND status = 'draft'
                    """,
                    (
                        CandidateEvidenceStatus.USER_CONFIRMED.value,
                        claim.version,
                        json.dumps(claim.to_dict(), ensure_ascii=False),
                        now,
                        claim.claim_id,
                        normalized_id,
                    ),
                )
                if claim_update.rowcount != 1:
                    raise RuntimeError("候选人声明已被其他操作更新，请刷新后重试")
        return confirmed_record, confirmed_claims

    def reject_candidate_evidence(
        self,
        evidence_id: str,
        *,
        expected_version: int,
        reason: str,
    ) -> tuple[CandidateEvidenceRecord, list[CandidateClaim]]:
        normalized_reason = reason.strip()
        if not normalized_reason or len(normalized_reason) > 1000:
            raise ValueError("拒绝候选人证据时必须提供不超过1000个字符的原因")
        normalized_id = evidence_id.strip()
        now = datetime.now(timezone.utc).isoformat()
        with self._connection() as connection:
            record_row = connection.execute(
                "SELECT * FROM candidate_evidence_records WHERE evidence_id = ?",
                (normalized_id,),
            ).fetchone()
            if record_row is None:
                raise ValueError("候选人证据不存在")
            record = self._candidate_evidence_record_from_row(record_row)
            if record.version != expected_version:
                raise RuntimeError("候选人证据已被其他操作更新，请刷新后重试")
            if self._candidate_status_value(record.status) == (
                CandidateEvidenceStatus.REJECTED.value
            ):
                raise ValueError("候选人证据已经被拒绝")
            claims = [
                self._candidate_claim_from_row(row)
                for row in connection.execute(
                    "SELECT * FROM candidate_claims WHERE evidence_id = ? ORDER BY claim_id",
                    (normalized_id,),
                ).fetchall()
            ]
            rejected_record = replace(
                record,
                status=CandidateEvidenceStatus.REJECTED,
                rejection_reason=normalized_reason,
                version=record.version + 1,
                updated_at=now,
                confirmed_at="",
                rejected_at=now,
            )
            rejected_claims = [
                replace(
                    claim,
                    status=CandidateEvidenceStatus.REJECTED,
                    rejection_reason=normalized_reason,
                    version=claim.version + 1,
                    updated_at=now,
                    confirmed_at="",
                    rejected_at=now,
                )
                for claim in claims
            ]
            rejected_record.validate()
            for claim in rejected_claims:
                claim.validate()
            updated = connection.execute(
                """
                UPDATE candidate_evidence_records
                SET status = ?, version = ?, payload_json = ?, updated_at = ?
                WHERE evidence_id = ? AND version = ? AND status <> 'rejected'
                """,
                (
                    CandidateEvidenceStatus.REJECTED.value,
                    rejected_record.version,
                    json.dumps(rejected_record.to_dict(), ensure_ascii=False),
                    now,
                    normalized_id,
                    expected_version,
                ),
            )
            if updated.rowcount != 1:
                raise RuntimeError("候选人证据已被其他操作更新，请刷新后重试")
            for claim in rejected_claims:
                connection.execute(
                    """
                    UPDATE candidate_claims
                    SET status = ?, version = ?, payload_json = ?, updated_at = ?
                    WHERE claim_id = ? AND evidence_id = ?
                    """,
                    (
                        CandidateEvidenceStatus.REJECTED.value,
                        claim.version,
                        json.dumps(claim.to_dict(), ensure_ascii=False),
                        now,
                        claim.claim_id,
                        normalized_id,
                    ),
                )
        return rejected_record, rejected_claims

    def delete_candidate_evidence(
        self,
        evidence_id: str,
        *,
        expected_version: int,
    ) -> bool:
        with self._connection() as connection:
            deleted = connection.execute(
                """
                DELETE FROM candidate_evidence_records
                WHERE evidence_id = ? AND version = ?
                """,
                (evidence_id.strip(), expected_version),
            )
        return deleted.rowcount == 1

    def confirmed_candidate_evidence_aggregates(
        self,
        profile_id: str = "primary",
        *,
        purpose: str = "all",
    ) -> list[tuple[CandidateEvidenceRecord, list[CandidateClaim]]]:
        if purpose not in {
            "all",
            "analysis",
            "resume",
            "recruiter_chat",
            "interview",
        }:
            raise ValueError("候选人证据使用目的无效")
        records = self.list_candidate_evidence_records(
            profile_id=profile_id,
            status=CandidateEvidenceStatus.USER_CONFIRMED.value,
        )
        superseded_ids = {
            record.supersedes_evidence_id.strip()
            for record in records
            if record.supersedes_evidence_id.strip()
        }
        aggregates: list[tuple[CandidateEvidenceRecord, list[CandidateClaim]]] = []
        for record in sorted(
            records,
            key=lambda item: (item.evidence_type, item.title.casefold(), item.evidence_id),
        ):
            if record.evidence_id in superseded_ids:
                continue
            claims = [
                claim
                for claim in self.list_candidate_claims(record.evidence_id)
                if self._candidate_status_value(claim.status)
                == CandidateEvidenceStatus.USER_CONFIRMED.value
                and (purpose == "all" or purpose in claim.use_scopes)
            ]
            claims.sort(key=lambda item: (item.claim_type, item.statement, item.claim_id))
            if claims:
                aggregates.append((record, claims))
        return aggregates

    def confirmed_candidate_evidence_fingerprint(
        self,
        profile_id: str = "primary",
        *,
        purpose: str = "all",
    ) -> str:
        """Return a stable digest of active, confirmed evidence semantics."""

        return build_confirmed_candidate_evidence_fingerprint(
            self.confirmed_candidate_evidence_aggregates(
                profile_id,
                purpose=purpose,
            )
        )

    def candidate_facts_fingerprint(
        self,
        profile_id: str = "primary",
        *,
        purpose: str = "all",
    ) -> str:
        """Bind legacy profile fields and confirmed structured evidence together.

        Existing installations without confirmed evidence keep the historical
        profile fingerprint byte-for-byte.  Once the user confirms structured
        evidence, every derived artifact can be invalidated by semantic fact
        changes without depending on operational timestamps.
        """

        profile_fingerprint = candidate_profile_fingerprint(
            self.load_profile(profile_id)
        )
        aggregates = self.confirmed_candidate_evidence_aggregates(
            profile_id,
            purpose=purpose,
        )
        if not aggregates:
            return profile_fingerprint
        evidence_fingerprint = build_confirmed_candidate_evidence_fingerprint(
            aggregates
        )
        material = json.dumps(
            {
                "profileFingerprint": profile_fingerprint,
                "candidateEvidenceFingerprint": evidence_fingerprint,
            },
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        return sha256(material.encode("utf-8")).hexdigest()

    def load_scoring_settings(self) -> CareerScoringSettings:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT payload_json FROM career_settings WHERE settings_id = 'scoring'"
            ).fetchone()
        if row is None:
            return CareerScoringSettings()
        return CareerScoringSettings.from_dict(json.loads(row["payload_json"]))

    def save_scoring_settings(self, settings: CareerScoringSettings) -> None:
        payload = settings.to_dict()
        updated_at = datetime.now(timezone.utc).isoformat()
        with self._connection() as connection:
            connection.execute(
                """
                INSERT INTO career_settings(settings_id, payload_json, updated_at)
                VALUES ('scoring', ?, ?)
                ON CONFLICT(settings_id) DO UPDATE SET
                    payload_json = excluded.payload_json,
                    updated_at = excluded.updated_at
                """,
                (json.dumps(payload, ensure_ascii=False), updated_at),
            )

    def upsert_opportunity(self, opportunity: JobOpportunity) -> bool:
        """Persist an opportunity and report whether its semantic payload changed."""

        opportunity.validate()
        changed = True
        with self._connection() as connection:
            existing_row = connection.execute(
                "SELECT payload_json FROM job_opportunities WHERE opportunity_id = ?",
                (opportunity.opportunity_id,),
            ).fetchone()
            if existing_row is not None:
                existing = JobOpportunity.from_dict(
                    json.loads(existing_row["payload_json"])
                )
                incoming_payload = opportunity.to_dict()
                existing_payload = existing.to_dict()
                for field_name in ("created_at", "updated_at"):
                    incoming_payload.pop(field_name, None)
                    existing_payload.pop(field_name, None)
                opportunity.created_at = existing.created_at
                if incoming_payload == existing_payload:
                    opportunity.updated_at = existing.updated_at
                    changed = False
            if changed:
                opportunity.updated_at = datetime.now(timezone.utc).isoformat()
                payload = opportunity.to_dict()
                connection.execute(
                    """
                    INSERT INTO job_opportunities(
                        opportunity_id, company_name, job_title, status,
                        payload_json, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(opportunity_id) DO UPDATE SET
                        company_name = excluded.company_name,
                        job_title = excluded.job_title,
                        status = excluded.status,
                        payload_json = excluded.payload_json,
                        updated_at = excluded.updated_at
                    """,
                    (
                        opportunity.opportunity_id,
                        opportunity.company_name,
                        opportunity.job_title,
                        opportunity.status.value,
                        json.dumps(payload, ensure_ascii=False),
                        opportunity.created_at,
                        opportunity.updated_at,
                    ),
                )
                self._rebuild_companies(connection)
            # Lazy import avoids a module cycle.  Reuse this transaction so a
            # job and its raw-only compatibility location are atomic and do not
            # require three extra SQLite connections per import.
            from .candidate_location_repository import CandidateLocationRepository

            CandidateLocationRepository(self).sync_legacy_opportunity_location(
                opportunity,
                connection=connection,
            )
        return changed

    def get_opportunity(self, opportunity_id: str) -> JobOpportunity | None:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT payload_json FROM job_opportunities WHERE opportunity_id = ?",
                (opportunity_id,),
            ).fetchone()
        if row is None:
            return None
        return JobOpportunity.from_dict(json.loads(row["payload_json"]))

    def list_opportunities(self) -> list[JobOpportunity]:
        with self._connection() as connection:
            rows = connection.execute(
                """
                SELECT payload_json FROM job_opportunities
                ORDER BY updated_at DESC, opportunity_id
                """
            ).fetchall()
        return [JobOpportunity.from_dict(json.loads(row["payload_json"])) for row in rows]

    def archive_opportunities_batch(
        self,
        requests: list[dict[str, str]],
        *,
        reason_code: str,
        reason_note: str,
        actor: str,
    ) -> dict[str, Any]:
        """Archive inactive opportunities atomically while preserving their audit history."""

        normalized_reason = reason_code.strip()
        allowed_reasons = {
            "closed",
            "manual_cleanup",
            "refresh_required",
            "scope_mismatch",
            "superseded",
        }
        if normalized_reason not in allowed_reasons:
            raise ValueError("岗位归档理由无效")
        normalized_note = reason_note.strip()[:1000]
        normalized_actor = actor.strip() or "codex"
        if not requests:
            raise ValueError("至少需要选择一个岗位")
        if len(requests) > 200:
            raise ValueError("单次最多归档 200 个岗位")

        normalized_requests: list[dict[str, str]] = []
        seen_ids: set[str] = set()
        for request in requests:
            opportunity_id = str(request.get("opportunity_id", "")).strip()
            if not opportunity_id:
                raise ValueError("岗位标识不能为空")
            if opportunity_id in seen_ids:
                continue
            seen_ids.add(opportunity_id)
            normalized_requests.append(
                {
                    "opportunity_id": opportunity_id,
                    "expected_status": str(request.get("expected_status", "")).strip(),
                    "expected_updated_at": str(
                        request.get("expected_updated_at", "")
                    ).strip(),
                    "evidence_url": str(request.get("evidence_url", "")).strip(),
                    "verified_at": str(request.get("verified_at", "")).strip(),
                    "superseded_by": str(request.get("superseded_by", "")).strip(),
                }
            )

        protected_statuses = {
            ApplicationStatus.APPLIED,
            ApplicationStatus.HR_CHAT,
            ApplicationStatus.WRITTEN_TEST,
            ApplicationStatus.INTERVIEW,
            ApplicationStatus.OFFER,
        }
        now = datetime.now(timezone.utc).isoformat()
        archived: list[dict[str, str]] = []
        already_archived: list[str] = []
        conflicts: list[dict[str, str]] = []
        blocked: list[dict[str, str]] = []
        missing: list[str] = []
        cancelled_work_item_ids: list[str] = []

        with self._connection() as connection:
            for request in normalized_requests:
                opportunity_id = request["opportunity_id"]
                row = connection.execute(
                    """
                    SELECT payload_json FROM job_opportunities
                    WHERE opportunity_id = ?
                    """,
                    (opportunity_id,),
                ).fetchone()
                if row is None:
                    missing.append(opportunity_id)
                    continue
                opportunity = JobOpportunity.from_dict(json.loads(row["payload_json"]))
                expected_status = request["expected_status"]
                expected_updated_at = request["expected_updated_at"]
                if expected_status and opportunity.status.value != expected_status:
                    conflicts.append(
                        {
                            "opportunityId": opportunity_id,
                            "field": "status",
                            "expected": expected_status,
                            "actual": opportunity.status.value,
                        }
                    )
                    continue
                if expected_updated_at and opportunity.updated_at != expected_updated_at:
                    conflicts.append(
                        {
                            "opportunityId": opportunity_id,
                            "field": "updated_at",
                            "expected": expected_updated_at,
                            "actual": opportunity.updated_at,
                        }
                    )
                    continue
                if opportunity.status is ApplicationStatus.ARCHIVED:
                    already_archived.append(opportunity_id)
                    continue
                if opportunity.status in protected_statuses:
                    blocked.append(
                        {
                            "opportunityId": opportunity_id,
                            "status": opportunity.status.value,
                            "reason": "active_candidate_relationship",
                        }
                    )
                    continue
                if normalized_reason == "closed" and (
                    not request["evidence_url"] or not request["verified_at"]
                ):
                    blocked.append(
                        {
                            "opportunityId": opportunity_id,
                            "status": opportunity.status.value,
                            "reason": "closed_requires_evidence",
                        }
                    )
                    continue
                if normalized_reason == "superseded" and not request["superseded_by"]:
                    blocked.append(
                        {
                            "opportunityId": opportunity_id,
                            "status": opportunity.status.value,
                            "reason": "superseded_requires_canonical_id",
                        }
                    )
                    continue

                previous_status = opportunity.status.value
                previous_next_action = opportunity.next_action
                opportunity.status = ApplicationStatus.ARCHIVED
                opportunity.next_action = "等待重新核验后再进入活跃候选池"
                opportunity.updated_at = now
                payload = opportunity.to_dict()
                connection.execute(
                    """
                    UPDATE job_opportunities
                    SET status = ?, payload_json = ?, updated_at = ?
                    WHERE opportunity_id = ?
                    """,
                    (
                        opportunity.status.value,
                        json.dumps(payload, ensure_ascii=False),
                        opportunity.updated_at,
                        opportunity_id,
                    ),
                )

                event_payload = {
                    "actor": normalized_actor,
                    "reasonCode": normalized_reason,
                    "reasonNote": normalized_note,
                    "previousStatus": previous_status,
                    "previousNextAction": previous_next_action,
                    "evidenceUrl": request["evidence_url"],
                    "verifiedAt": request["verified_at"],
                    "supersededBy": request["superseded_by"],
                }
                connection.execute(
                    """
                    INSERT INTO application_events(
                        opportunity_id, event_type, note, occurred_at
                    ) VALUES (?, 'status_changed', ?, ?)
                    """,
                    (
                        opportunity_id,
                        json.dumps(event_payload, ensure_ascii=False),
                        now,
                    ),
                )

                pending_rows = connection.execute(
                    """
                    SELECT work_item_id FROM codex_work_items
                    WHERE opportunity_id = ? AND status = 'pending'
                    ORDER BY created_at, work_item_id
                    """,
                    (opportunity_id,),
                ).fetchall()
                for pending_row in pending_rows:
                    work_item_id = str(pending_row["work_item_id"])
                    cancellation_payload = {
                        "reason": (
                            f"opportunity_archived:{normalized_reason}; "
                            f"{normalized_note}"
                        )[:1000]
                    }
                    connection.execute(
                        """
                        UPDATE codex_work_items
                        SET status = 'cancelled', result_json = ?, updated_at = ?,
                            assigned_actor = '', claimed_at = '',
                            lease_expires_at = '', claim_token_hash = ''
                        WHERE work_item_id = ? AND status = 'pending'
                        """,
                        (
                            json.dumps(cancellation_payload, ensure_ascii=False),
                            now,
                            work_item_id,
                        ),
                    )
                    self._insert_codex_audit(
                        connection,
                        actor=normalized_actor,
                        event_type="work_cancelled",
                        work_item_id=work_item_id,
                        payload=cancellation_payload,
                        created_at=now,
                    )
                    cancelled_work_item_ids.append(work_item_id)

                archived.append(
                    {
                        "opportunityId": opportunity_id,
                        "previousStatus": previous_status,
                        "updatedAt": opportunity.updated_at,
                    }
                )
            self._rebuild_companies(connection)

        return {
            "requestedCount": len(normalized_requests),
            "archivedCount": len(archived),
            "alreadyArchivedCount": len(already_archived),
            "cancelledWorkItemCount": len(cancelled_work_item_ids),
            "archived": archived,
            "alreadyArchived": already_archived,
            "conflicts": conflicts,
            "blocked": blocked,
            "missing": missing,
            "cancelledWorkItemIds": cancelled_work_item_ids,
            "reasonCode": normalized_reason,
            "reasonNote": normalized_note,
            "archivedAt": now,
        }

    def delete_opportunity(self, opportunity_id: str) -> None:
        with self._connection() as connection:
            current = connection.execute(
                """
                SELECT payload_json FROM job_opportunities
                WHERE opportunity_id = ?
                """,
                (opportunity_id,),
            ).fetchone()
            if current is None:
                return
            current_opportunity = JobOpportunity.from_dict(
                json.loads(current["payload_json"])
            )
            sibling_rows = connection.execute(
                """
                SELECT opportunity_id, payload_json FROM job_opportunities
                WHERE opportunity_id <> ?
                ORDER BY updated_at DESC, opportunity_id
                """,
                (opportunity_id,),
            ).fetchall()
            siblings_by_identity: dict[str, str] = {}
            for sibling in sibling_rows:
                sibling_opportunity = JobOpportunity.from_dict(
                    json.loads(sibling["payload_json"])
                )
                sibling_identity = stable_company_scope_key(sibling_opportunity)
                if sibling_identity:
                    siblings_by_identity.setdefault(
                        sibling_identity,
                        str(sibling["opportunity_id"]),
                    )
            anchored_identities = connection.execute(
                """
                SELECT DISTINCT company_key FROM company_research_evidence
                WHERE opportunity_id = ? AND scope = 'company'
                  AND company_key <> ''
                """,
                (opportunity_id,),
            ).fetchall()
            for anchored_identity in anchored_identities:
                company_key = str(anchored_identity["company_key"])
                sibling_id = siblings_by_identity.get(company_key, "")
                if sibling_id:
                    connection.execute(
                        """
                        UPDATE company_research_evidence
                        SET opportunity_id = ?
                        WHERE opportunity_id = ? AND scope = 'company'
                          AND company_key = ?
                        """,
                        (sibling_id, opportunity_id, company_key),
                    )
            connection.execute(
                "DELETE FROM job_opportunities WHERE opportunity_id = ?",
                (opportunity_id,),
            )
            self._rebuild_companies(connection)

    def save_assessment(self, assessment: OpportunityAssessment) -> None:
        candidate_evidence = self.confirmed_candidate_evidence_aggregates(
            purpose="analysis"
        )
        expected_candidate_evidence_fingerprint = (
            self.confirmed_candidate_evidence_fingerprint(purpose="analysis")
            if candidate_evidence
            else ""
        )
        assessment.input_fingerprint = (
            self.assessment_input_fingerprint(assessment.opportunity_id)
            if assessment.candidate_evidence_fingerprint
            == expected_candidate_evidence_fingerprint
            else ""
        )
        payload = assessment.to_dict()
        with self._connection() as connection:
            connection.execute(
                """
                INSERT INTO opportunity_assessments(
                    opportunity_id, total_score, payload_json, generated_at
                ) VALUES (?, ?, ?, ?)
                ON CONFLICT(opportunity_id) DO UPDATE SET
                    total_score = excluded.total_score,
                    payload_json = excluded.payload_json,
                    generated_at = excluded.generated_at
                """,
                (
                    assessment.opportunity_id,
                    assessment.total_score,
                    json.dumps(payload, ensure_ascii=False),
                    assessment.generated_at,
                ),
            )

    def get_assessment(self, opportunity_id: str) -> OpportunityAssessment | None:
        with self._connection() as connection:
            row = connection.execute(
                """
                SELECT payload_json FROM opportunity_assessments
                WHERE opportunity_id = ?
                """,
                (opportunity_id,),
            ).fetchone()
        if row is None:
            return None
        return OpportunityAssessment.from_dict(json.loads(row["payload_json"]))

    def delete_assessment(self, opportunity_id: str) -> None:
        with self._connection() as connection:
            connection.execute(
                "DELETE FROM opportunity_assessments WHERE opportunity_id = ?",
                (opportunity_id.strip(),),
            )

    def assessment_scores(self) -> dict[str, int]:
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT opportunity_id, total_score FROM opportunity_assessments"
            ).fetchall()
        return {row["opportunity_id"]: int(row["total_score"]) for row in rows}

    def add_event(
        self,
        opportunity_id: str,
        event_type: str,
        note: str,
        occurred_at: str = "",
    ) -> int:
        if self.get_opportunity(opportunity_id) is None:
            raise ValueError("岗位不存在，无法记录投递事件")
        timestamp = occurred_at or datetime.now(timezone.utc).isoformat()
        with self._connection() as connection:
            cursor = connection.execute(
                """
                INSERT INTO application_events(
                    opportunity_id, event_type, note, occurred_at
                ) VALUES (?, ?, ?, ?)
                """,
                (opportunity_id, event_type.strip(), note.strip(), timestamp),
            )
            return int(cursor.lastrowid)

    def list_events(self, opportunity_id: str) -> list[ApplicationEvent]:
        with self._connection() as connection:
            rows = connection.execute(
                """
                SELECT event_id, opportunity_id, event_type, note, occurred_at
                FROM application_events
                WHERE opportunity_id = ?
                ORDER BY event_id DESC
                """,
                (opportunity_id,),
            ).fetchall()
        return [
            ApplicationEvent(
                event_id=int(row["event_id"]),
                opportunity_id=row["opportunity_id"],
                event_type=row["event_type"],
                note=row["note"],
                occurred_at=row["occurred_at"],
            )
            for row in rows
        ]

    def save_research_evidence(self, evidence: CompanyResearchEvidence) -> None:
        evidence.validate()
        opportunity = self.get_opportunity(evidence.opportunity_id)
        if opportunity is None:
            raise ValueError("岗位不存在，无法保存企业研究证据")
        stable_scope_key = stable_company_scope_key(opportunity)
        if evidence.scope == "company" and (
            not stable_scope_key or evidence.company_key != stable_scope_key
        ):
            raise ValueError("公司级证据缺少与岗位匹配的稳定公司身份")
        if evidence.scope == "job" and evidence.company_key:
            raise ValueError("岗位级证据不得携带跨岗位公司身份")
        with self._connection() as connection:
            connection.execute(
                """
                INSERT INTO company_research_evidence(
                    evidence_id, opportunity_id, category, source_url,
                    source_title, summary, confidence, stance, claim_type,
                    source_type, source_tier, published_at, source_excerpt,
                    content_hash, scope, company_key, citation_key,
                    supersedes_evidence_id, captured_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(evidence_id) DO UPDATE SET
                    category = excluded.category,
                    source_url = excluded.source_url,
                    source_title = excluded.source_title,
                    summary = excluded.summary,
                    confidence = excluded.confidence,
                    stance = excluded.stance,
                    claim_type = excluded.claim_type,
                    source_type = excluded.source_type,
                    source_tier = excluded.source_tier,
                    published_at = excluded.published_at,
                    source_excerpt = excluded.source_excerpt,
                    content_hash = excluded.content_hash,
                    scope = excluded.scope,
                    company_key = excluded.company_key,
                    citation_key = excluded.citation_key,
                    supersedes_evidence_id = excluded.supersedes_evidence_id,
                    captured_at = excluded.captured_at
                """,
                (
                    evidence.evidence_id,
                    evidence.opportunity_id,
                    evidence.category,
                    evidence.source_url,
                    evidence.source_title,
                    evidence.summary,
                    evidence.confidence,
                    evidence.stance,
                    evidence.claim_type,
                    evidence.source_type,
                    evidence.source_tier,
                    evidence.published_at,
                    evidence.source_excerpt,
                    evidence.content_hash,
                    evidence.scope,
                    evidence.company_key,
                    evidence.citation_key,
                    evidence.supersedes_evidence_id,
                    evidence.captured_at,
                ),
            )

    def list_research_evidence(
        self,
        opportunity_id: str,
    ) -> list[CompanyResearchEvidence]:
        with self._connection() as connection:
            rows = connection.execute(
                """
                SELECT evidence_id, opportunity_id, category, source_url,
                       source_title, summary, confidence, stance, claim_type,
                       source_type, source_tier, published_at, source_excerpt,
                       content_hash, scope, company_key, citation_key,
                       supersedes_evidence_id, captured_at
                FROM company_research_evidence
                WHERE opportunity_id = ?
                ORDER BY captured_at DESC, evidence_id
                """,
                (opportunity_id,),
            ).fetchall()
        return [CompanyResearchEvidence(**dict(row)) for row in rows]

    def list_research_evidence_context(
        self,
        opportunity_id: str,
    ) -> list[CompanyResearchEvidence]:
        """Read job evidence plus company-scoped evidence from sibling jobs."""

        opportunity = self.get_opportunity(opportunity_id)
        if opportunity is None:
            raise ValueError("岗位不存在")
        stable_scope_key = stable_company_scope_key(opportunity)
        with self._connection() as connection:
            rows = connection.execute(
                """
                SELECT evidence_id, opportunity_id, category, source_url,
                       source_title, summary, confidence, stance, claim_type,
                       source_type, source_tier, published_at, source_excerpt,
                       content_hash, scope, company_key, citation_key,
                       supersedes_evidence_id, captured_at
                FROM company_research_evidence
                WHERE (opportunity_id = ? AND scope = 'job')
                   OR (? <> '' AND scope = 'company' AND company_key = ?)
                ORDER BY captured_at DESC, evidence_id
                """,
                (opportunity_id, stable_scope_key, stable_scope_key),
            ).fetchall()
        unique: dict[str, CompanyResearchEvidence] = {}
        for row in rows:
            evidence = CompanyResearchEvidence(**dict(row))
            unique[evidence.evidence_id] = evidence
        superseded_ids = {
            evidence.supersedes_evidence_id
            for evidence in unique.values()
            if evidence.supersedes_evidence_id
        }
        return [
            evidence
            for evidence in unique.values()
            if evidence.evidence_id not in superseded_ids
        ]

    def replace_job_requirements(
        self,
        opportunity_id: str,
        requirements: list[JobRequirement],
        *,
        source_kind: str = "jd",
    ) -> None:
        if self.get_opportunity(opportunity_id) is None:
            raise ValueError("岗位不存在，无法保存岗位要求")
        for requirement in requirements:
            requirement.validate()
            if requirement.opportunity_id != opportunity_id:
                raise ValueError("岗位要求与目标岗位不一致")
            if requirement.source_kind != source_kind:
                raise ValueError("岗位要求来源与本次替换范围不一致")
        with self._connection() as connection:
            connection.execute(
                "DELETE FROM job_requirements WHERE opportunity_id = ? AND source_kind = ?",
                (opportunity_id, source_kind),
            )
            connection.executemany(
                """
                INSERT INTO job_requirements(
                    requirement_id, opportunity_id, category, canonical_name,
                    requirement_text, importance, learnability, source_kind,
                    confidence, captured_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        item.requirement_id,
                        item.opportunity_id,
                        item.category,
                        item.canonical_name,
                        item.requirement_text,
                        item.importance,
                        item.learnability,
                        item.source_kind,
                        item.confidence,
                        item.captured_at,
                    )
                    for item in requirements
                ],
            )

    def list_job_requirements(
        self,
        opportunity_id: str = "",
    ) -> list[JobRequirement]:
        with self._connection() as connection:
            if opportunity_id:
                rows = connection.execute(
                    """
                    SELECT * FROM job_requirements
                    WHERE opportunity_id = ?
                    ORDER BY category, canonical_name, requirement_id
                    """,
                    (opportunity_id,),
                ).fetchall()
            else:
                rows = connection.execute(
                    """
                    SELECT * FROM job_requirements
                    ORDER BY opportunity_id, category, canonical_name, requirement_id
                    """
                ).fetchall()
        return [JobRequirement(**dict(row)) for row in rows]

    def analysis_context_fingerprint(self, opportunity_id: str) -> str:
        """Return the current semantic context bound to application drafts."""

        normalized_id = opportunity_id.strip()
        if self.get_opportunity(normalized_id) is None:
            raise ValueError("岗位不存在")
        return build_analysis_context_fingerprint(
            requirements=self.list_job_requirements(normalized_id),
            evidence=self.list_research_evidence_context(normalized_id),
            assessment=self.get_assessment(normalized_id),
            scoring_settings=self.load_scoring_settings(),
        )

    def assessment_input_fingerprint(self, opportunity_id: str) -> str:
        """Bind every current semantic input that can affect job assessment."""

        normalized_id = opportunity_id.strip()
        opportunity = self.get_opportunity(normalized_id)
        if opportunity is None:
            raise ValueError("岗位不存在")
        return build_assessment_input_fingerprint(
            candidate_facts_fingerprint=self.candidate_facts_fingerprint(
                purpose="analysis"
            ),
            opportunity=opportunity,
            requirements=self.list_job_requirements(normalized_id),
            evidence=self.list_research_evidence_context(normalized_id),
            scoring_settings=self.load_scoring_settings(),
            candidate_preferences_fingerprint=candidate_preferences_fingerprint(
                self.load_candidate_preferences()
            ),
        )

    def save_application_draft(
        self,
        draft: ApplicationDraft,
        *,
        expected_version: int | None = None,
    ) -> None:
        draft.validate()
        if self.get_opportunity(draft.opportunity_id) is None:
            raise ValueError("岗位不存在，无法保存投递草稿")
        with self._connection() as connection:
            if expected_version is not None:
                if draft.version != expected_version + 1:
                    raise ValueError("投递草稿更新后的版本号必须恰好增加1")
                connection.execute("BEGIN IMMEDIATE")
                updated = connection.execute(
                    """
                    UPDATE application_drafts SET
                        resume_markdown = ?, message_draft = ?, status = ?,
                        approval_note = ?, content_hash = ?, source_fingerprint = ?,
                        profile_fingerprint = ?, analysis_context_fingerprint = ?,
                        resume_revision_id = ?, resume_revision_content_hash = ?,
                        approved_content_hash = ?, approved_source_fingerprint = ?,
                        approved_profile_fingerprint = ?,
                        approved_analysis_context_fingerprint = ?,
                        approved_resume_revision_id = ?,
                        approved_resume_revision_content_hash = ?,
                        approved_at = ?, version = ?, updated_at = ?
                    WHERE draft_id = ? AND version = ?
                    """,
                    (
                        draft.resume_markdown,
                        draft.message_draft,
                        draft.status,
                        draft.approval_note,
                        draft.content_hash,
                        draft.source_fingerprint,
                        draft.profile_fingerprint,
                        draft.analysis_context_fingerprint,
                        draft.resume_revision_id,
                        draft.resume_revision_content_hash,
                        draft.approved_content_hash,
                        draft.approved_source_fingerprint,
                        draft.approved_profile_fingerprint,
                        draft.approved_analysis_context_fingerprint,
                        draft.approved_resume_revision_id,
                        draft.approved_resume_revision_content_hash,
                        draft.approved_at,
                        draft.version,
                        draft.updated_at,
                        draft.draft_id,
                        expected_version,
                    ),
                )
                if updated.rowcount != 1:
                    raise ValueError("投递草稿已被其他操作更新，请刷新后重试")
                return
            connection.execute(
                """
                INSERT INTO application_drafts(
                    draft_id, opportunity_id, resume_markdown, message_draft,
                    status, approval_note, content_hash, source_fingerprint,
                    profile_fingerprint, analysis_context_fingerprint,
                    resume_revision_id, resume_revision_content_hash,
                    approved_content_hash, approved_source_fingerprint,
                    approved_profile_fingerprint,
                    approved_analysis_context_fingerprint,
                    approved_resume_revision_id,
                    approved_resume_revision_content_hash,
                    approved_at, version, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(draft_id) DO UPDATE SET
                    resume_markdown = excluded.resume_markdown,
                    message_draft = excluded.message_draft,
                    status = excluded.status,
                    approval_note = excluded.approval_note,
                    content_hash = excluded.content_hash,
                    source_fingerprint = excluded.source_fingerprint,
                    profile_fingerprint = excluded.profile_fingerprint,
                    analysis_context_fingerprint = excluded.analysis_context_fingerprint,
                    resume_revision_id = excluded.resume_revision_id,
                    resume_revision_content_hash = excluded.resume_revision_content_hash,
                    approved_content_hash = excluded.approved_content_hash,
                    approved_source_fingerprint = excluded.approved_source_fingerprint,
                    approved_profile_fingerprint = excluded.approved_profile_fingerprint,
                    approved_analysis_context_fingerprint = excluded.approved_analysis_context_fingerprint,
                    approved_resume_revision_id = excluded.approved_resume_revision_id,
                    approved_resume_revision_content_hash = excluded.approved_resume_revision_content_hash,
                    approved_at = excluded.approved_at,
                    version = excluded.version,
                    updated_at = excluded.updated_at
                """,
                (
                    draft.draft_id,
                    draft.opportunity_id,
                    draft.resume_markdown,
                    draft.message_draft,
                    draft.status,
                    draft.approval_note,
                    draft.content_hash,
                    draft.source_fingerprint,
                    draft.profile_fingerprint,
                    draft.analysis_context_fingerprint,
                    draft.resume_revision_id,
                    draft.resume_revision_content_hash,
                    draft.approved_content_hash,
                    draft.approved_source_fingerprint,
                    draft.approved_profile_fingerprint,
                    draft.approved_analysis_context_fingerprint,
                    draft.approved_resume_revision_id,
                    draft.approved_resume_revision_content_hash,
                    draft.approved_at,
                    draft.version,
                    draft.created_at,
                    draft.updated_at,
                ),
            )

    def get_application_draft(self, draft_id: str) -> ApplicationDraft | None:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT * FROM application_drafts WHERE draft_id = ?",
                (draft_id.strip(),),
            ).fetchone()
        return ApplicationDraft(**dict(row)) if row is not None else None

    def list_application_drafts(
        self,
        opportunity_id: str = "",
        *,
        limit: int = 0,
    ) -> list[ApplicationDraft]:
        if isinstance(limit, bool) or not isinstance(limit, int) or limit < 0:
            raise ValueError("投递草稿查询上限必须是非负整数")
        with self._connection() as connection:
            if opportunity_id:
                query = """
                    SELECT * FROM application_drafts
                    WHERE opportunity_id = ?
                    ORDER BY updated_at DESC, draft_id
                """
                parameters: tuple[object, ...] = (opportunity_id,)
            else:
                query = """
                    SELECT * FROM application_drafts
                    ORDER BY updated_at DESC, draft_id
                """
                parameters = ()
            if limit:
                query += " LIMIT ?"
                parameters = (*parameters, limit)
            rows = connection.execute(query, parameters).fetchall()
        return [ApplicationDraft(**dict(row)) for row in rows]

    @staticmethod
    def _codex_work_item_from_row(row: sqlite3.Row) -> CodexWorkItem:
        payload = dict(row)
        payload["input_payload"] = json.loads(payload.pop("input_json"))
        payload["result_payload"] = json.loads(payload.pop("result_json"))
        return CodexWorkItem(**payload)

    def save_codex_work_item(self, item: CodexWorkItem) -> None:
        item.validate()
        if item.opportunity_id and self.get_opportunity(item.opportunity_id) is None:
            raise ValueError("岗位不存在，无法创建Codex工作项")
        with self._connection() as connection:
            connection.execute(
                """
                INSERT INTO codex_work_items(
                    work_item_id, work_type, opportunity_id, conversation_key,
                    dedupe_key, priority, status, assigned_actor, risk_level, input_json,
                    result_json, attempt_count, max_attempts, claim_token_hash,
                    created_at, updated_at,
                    claimed_at, lease_expires_at, completed_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(work_item_id) DO UPDATE SET
                    status = excluded.status,
                    assigned_actor = excluded.assigned_actor,
                    result_json = excluded.result_json,
                    attempt_count = excluded.attempt_count,
                    max_attempts = excluded.max_attempts,
                    claim_token_hash = excluded.claim_token_hash,
                    updated_at = excluded.updated_at,
                    claimed_at = excluded.claimed_at,
                    lease_expires_at = excluded.lease_expires_at,
                    completed_at = excluded.completed_at
                """,
                (
                    item.work_item_id,
                    item.work_type,
                    item.opportunity_id,
                    item.conversation_key,
                    item.dedupe_key,
                    item.priority,
                    item.status,
                    item.assigned_actor,
                    item.risk_level,
                    json.dumps(item.input_payload, ensure_ascii=False),
                    json.dumps(item.result_payload, ensure_ascii=False),
                    item.attempt_count,
                    item.max_attempts,
                    item.claim_token_hash,
                    item.created_at,
                    item.updated_at,
                    item.claimed_at,
                    item.lease_expires_at,
                    item.completed_at,
                ),
            )

    def create_codex_work_item(
        self,
        item: CodexWorkItem,
    ) -> tuple[bool, CodexWorkItem]:
        """Atomically insert one active deduplicated work item."""
        item.validate()
        if item.opportunity_id and self.get_opportunity(item.opportunity_id) is None:
            raise ValueError("岗位不存在，无法创建Codex工作项")
        try:
            with self._connection() as connection:
                connection.execute(
                    """
                    INSERT INTO codex_work_items(
                        work_item_id, work_type, opportunity_id, conversation_key,
                        dedupe_key, priority, status, assigned_actor, risk_level,
                        input_json, result_json, attempt_count, max_attempts,
                        claim_token_hash, created_at, updated_at,
                        claimed_at, lease_expires_at, completed_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        item.work_item_id,
                        item.work_type,
                        item.opportunity_id,
                        item.conversation_key,
                        item.dedupe_key,
                        item.priority,
                        item.status,
                        item.assigned_actor,
                        item.risk_level,
                        json.dumps(item.input_payload, ensure_ascii=False),
                        json.dumps(item.result_payload, ensure_ascii=False),
                        item.attempt_count,
                        item.max_attempts,
                        item.claim_token_hash,
                        item.created_at,
                        item.updated_at,
                        item.claimed_at,
                        item.lease_expires_at,
                        item.completed_at,
                    ),
                )
            return True, item
        except sqlite3.IntegrityError:
            if not item.dedupe_key:
                raise
            with self._connection() as connection:
                row = connection.execute(
                    """
                    SELECT * FROM codex_work_items
                    WHERE dedupe_key = ? AND status IN ('pending', 'claimed')
                    ORDER BY created_at, work_item_id
                    LIMIT 1
                    """,
                    (item.dedupe_key,),
                ).fetchone()
            if row is None:
                raise
            return False, self._codex_work_item_from_row(row)

    def get_codex_work_item(self, work_item_id: str) -> CodexWorkItem | None:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT * FROM codex_work_items WHERE work_item_id = ?",
                (work_item_id.strip(),),
            ).fetchone()
        return self._codex_work_item_from_row(row) if row is not None else None

    def list_codex_work_items(
        self,
        *,
        status: str = "",
        opportunity_id: str = "",
        limit: int = 50,
    ) -> list[CodexWorkItem]:
        clauses: list[str] = []
        values: list[object] = []
        if status:
            clauses.append("status = ?")
            values.append(status)
        if opportunity_id:
            clauses.append("opportunity_id = ?")
            values.append(opportunity_id)
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        values.append(max(1, min(int(limit), 500)))
        with self._connection() as connection:
            rows = connection.execute(
                f"""
                SELECT * FROM codex_work_items{where}
                ORDER BY
                    CASE status WHEN 'pending' THEN 0 WHEN 'claimed' THEN 1 ELSE 2 END,
                    priority DESC, created_at, work_item_id
                LIMIT ?
                """,
                values,
            ).fetchall()
        return [self._codex_work_item_from_row(row) for row in rows]

    def find_active_codex_work_item(
        self,
        *,
        opportunity_id: str,
        work_type: str,
    ) -> CodexWorkItem | None:
        """Read one exact active workflow task without a bounded queue scan."""

        with self._connection() as connection:
            row = connection.execute(
                """
                SELECT * FROM codex_work_items
                WHERE opportunity_id = ? AND work_type = ?
                  AND status IN ('pending', 'claimed')
                ORDER BY
                    CASE status WHEN 'claimed' THEN 0 ELSE 1 END,
                    created_at, work_item_id
                LIMIT 1
                """,
                (opportunity_id.strip(), work_type.strip()),
            ).fetchone()
        return self._codex_work_item_from_row(row) if row is not None else None

    def find_active_company_research_work_item(
        self,
        scope_key: str,
    ) -> CodexWorkItem | None:
        """Find active research only inside one verified company/job scope."""

        normalized_scope_key = scope_key.strip()
        if not normalized_scope_key:
            return None
        selected_work_item_id = ""
        with self._connection() as connection:
            rows = connection.execute(
                """
                SELECT work.work_item_id, job.payload_json
                FROM codex_work_items AS work
                JOIN job_opportunities AS job
                  ON job.opportunity_id = work.opportunity_id
                WHERE work.work_type = 'company_research'
                  AND work.status IN ('pending', 'claimed')
                ORDER BY
                    CASE work.status WHEN 'claimed' THEN 0 ELSE 1 END,
                    work.created_at, work.work_item_id
                """
            ).fetchall()
            for row in rows:
                opportunity = JobOpportunity.from_dict(
                    json.loads(row["payload_json"])
                )
                if company_scope_key(opportunity) == normalized_scope_key:
                    selected_work_item_id = str(row["work_item_id"])
                    break
        return (
            self.get_codex_work_item(selected_work_item_id)
            if selected_work_item_id
            else None
        )

    def claim_next_codex_work_item(
        self,
        *,
        actor: str,
        lease_minutes: int = 30,
    ) -> tuple[CodexWorkItem, str] | None:
        normalized_actor = actor.strip()
        if not normalized_actor:
            raise ValueError("领取Codex工作项必须提供操作者")
        now = datetime.now(timezone.utc)
        now_iso = now.isoformat()
        lease_expires_at = (
            now + timedelta(minutes=max(1, min(int(lease_minutes), 240)))
        ).isoformat()
        with self._connection() as connection:
            expired_rows = connection.execute(
                """
                SELECT work_item_id, attempt_count, max_attempts
                FROM codex_work_items
                WHERE status = 'claimed' AND lease_expires_at <> ''
                  AND lease_expires_at <= ?
                """,
                (now_iso,),
            ).fetchall()
            for expired in expired_rows:
                exhausted = int(expired["attempt_count"]) >= int(
                    expired["max_attempts"]
                )
                new_status = "dead_letter" if exhausted else "pending"
                result_json = (
                    json.dumps(
                        {"reason": "领取租约过期且已达到最大尝试次数"},
                        ensure_ascii=False,
                    )
                    if exhausted
                    else "{}"
                )
                connection.execute(
                    """
                    UPDATE codex_work_items
                    SET status = ?, assigned_actor = '', claimed_at = '',
                        lease_expires_at = '', claim_token_hash = '',
                        result_json = ?, updated_at = ?
                    WHERE work_item_id = ? AND status = 'claimed'
                    """,
                    (
                        new_status,
                        result_json,
                        now_iso,
                        expired["work_item_id"],
                    ),
                )
                self._insert_codex_audit(
                    connection,
                    actor="system",
                    event_type=(
                        "work_dead_lettered" if exhausted else "work_lease_expired"
                    ),
                    work_item_id=expired["work_item_id"],
                    payload={
                        "attemptCount": int(expired["attempt_count"]),
                        "maxAttempts": int(expired["max_attempts"]),
                    },
                    created_at=now_iso,
                )
            row = connection.execute(
                """
                SELECT work_item_id FROM codex_work_items
                WHERE status = 'pending' AND attempt_count < max_attempts
                ORDER BY priority DESC, created_at, work_item_id
                LIMIT 1
                """
            ).fetchone()
            if row is None:
                return None
            claim_token = uuid4().hex + uuid4().hex
            claim_token_hash = sha256(claim_token.encode("utf-8")).hexdigest()
            updated = connection.execute(
                """
                UPDATE codex_work_items
                SET status = 'claimed', assigned_actor = ?, claimed_at = ?,
                    lease_expires_at = ?, attempt_count = attempt_count + 1,
                    claim_token_hash = ?, updated_at = ?
                WHERE work_item_id = ? AND status = 'pending'
                  AND attempt_count < max_attempts
                """,
                (
                    normalized_actor,
                    now_iso,
                    lease_expires_at,
                    claim_token_hash,
                    now_iso,
                    row["work_item_id"],
                ),
            )
            if updated.rowcount != 1:
                return None
            self._insert_codex_audit(
                connection,
                actor=normalized_actor,
                event_type="work_claimed",
                work_item_id=row["work_item_id"],
                payload={"leaseExpiresAt": lease_expires_at},
                created_at=now_iso,
            )
            claimed = connection.execute(
                "SELECT * FROM codex_work_items WHERE work_item_id = ?",
                (row["work_item_id"],),
            ).fetchone()
        if claimed is None:
            return None
        return self._codex_work_item_from_row(claimed), claim_token

    @staticmethod
    def _claim_token_hash(claim_token: str) -> str:
        normalized = claim_token.strip()
        if len(normalized) < 32:
            raise ValueError("领取令牌无效")
        return sha256(normalized.encode("utf-8")).hexdigest()

    @staticmethod
    def _insert_codex_audit(
        connection: sqlite3.Connection,
        *,
        actor: str,
        event_type: str,
        work_item_id: str,
        payload: dict[str, object],
        created_at: str,
    ) -> None:
        connection.execute(
            """
            INSERT INTO codex_audit_events(
                audit_id, actor, event_type, payload_json,
                work_item_id, created_at
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                f"codex_audit_{uuid4().hex}",
                actor,
                event_type,
                json.dumps(payload, ensure_ascii=False),
                work_item_id,
                created_at,
            ),
        )

    def validate_codex_work_item_claim(
        self,
        work_item_id: str,
        *,
        actor: str,
        claim_token: str,
    ) -> CodexWorkItem | None:
        now = datetime.now(timezone.utc).isoformat()
        token_hash = self._claim_token_hash(claim_token)
        with self._connection() as connection:
            row = connection.execute(
                """
                SELECT * FROM codex_work_items
                WHERE work_item_id = ? AND status = 'claimed'
                  AND assigned_actor = ? AND claim_token_hash = ?
                  AND lease_expires_at > ?
                """,
                (work_item_id.strip(), actor.strip(), token_hash, now),
            ).fetchone()
        return self._codex_work_item_from_row(row) if row is not None else None

    def renew_codex_work_item_claim(
        self,
        work_item_id: str,
        *,
        actor: str,
        claim_token: str,
        lease_minutes: int = 30,
    ) -> CodexWorkItem | None:
        now = datetime.now(timezone.utc)
        now_iso = now.isoformat()
        expires_at = (
            now + timedelta(minutes=max(1, min(int(lease_minutes), 240)))
        ).isoformat()
        token_hash = self._claim_token_hash(claim_token)
        with self._connection() as connection:
            updated = connection.execute(
                """
                UPDATE codex_work_items
                SET lease_expires_at = ?, updated_at = ?
                WHERE work_item_id = ? AND status = 'claimed'
                  AND assigned_actor = ? AND claim_token_hash = ?
                  AND lease_expires_at > ?
                """,
                (
                    expires_at,
                    now_iso,
                    work_item_id.strip(),
                    actor.strip(),
                    token_hash,
                    now_iso,
                ),
            )
            if updated.rowcount != 1:
                return None
            self._insert_codex_audit(
                connection,
                actor=actor.strip(),
                event_type="work_lease_renewed",
                work_item_id=work_item_id.strip(),
                payload={"leaseExpiresAt": expires_at},
                created_at=now_iso,
            )
            row = connection.execute(
                "SELECT * FROM codex_work_items WHERE work_item_id = ?",
                (work_item_id.strip(),),
            ).fetchone()
        return self._codex_work_item_from_row(row) if row is not None else None

    def transition_codex_work_item_claim(
        self,
        work_item_id: str,
        *,
        actor: str,
        claim_token: str,
        status: str,
        result_payload: dict[str, object],
        event_type: str,
    ) -> CodexWorkItem | None:
        if status not in {"completed", "failed"}:
            raise ValueError("不支持的工作项终态")
        now = datetime.now(timezone.utc).isoformat()
        token_hash = self._claim_token_hash(claim_token)
        completed_at = now if status == "completed" else ""
        with self._connection() as connection:
            updated = connection.execute(
                """
                UPDATE codex_work_items
                SET status = ?, result_json = ?, updated_at = ?,
                    completed_at = ?, lease_expires_at = '',
                    claim_token_hash = ''
                WHERE work_item_id = ? AND status = 'claimed'
                  AND assigned_actor = ? AND claim_token_hash = ?
                  AND lease_expires_at > ?
                """,
                (
                    status,
                    json.dumps(result_payload, ensure_ascii=False),
                    now,
                    completed_at,
                    work_item_id.strip(),
                    actor.strip(),
                    token_hash,
                    now,
                ),
            )
            if updated.rowcount != 1:
                return None
            self._insert_codex_audit(
                connection,
                actor=actor.strip(),
                event_type=event_type,
                work_item_id=work_item_id.strip(),
                payload=result_payload,
                created_at=now,
            )
            row = connection.execute(
                "SELECT * FROM codex_work_items WHERE work_item_id = ?",
                (work_item_id.strip(),),
            ).fetchone()
        return self._codex_work_item_from_row(row) if row is not None else None

    def cancel_codex_work_item(
        self,
        work_item_id: str,
        *,
        actor: str,
        reason: str,
        claim_token: str = "",
    ) -> CodexWorkItem | None:
        now = datetime.now(timezone.utc).isoformat()
        normalized_actor = actor.strip()
        normalized_id = work_item_id.strip()
        with self._connection() as connection:
            current = connection.execute(
                "SELECT * FROM codex_work_items WHERE work_item_id = ?",
                (normalized_id,),
            ).fetchone()
            if current is None or current["status"] not in {"pending", "claimed"}:
                return None
            if current["status"] == "claimed" and normalized_actor != "user":
                token_hash = self._claim_token_hash(claim_token)
                if (
                    current["assigned_actor"] != normalized_actor
                    or current["claim_token_hash"] != token_hash
                    or not current["lease_expires_at"]
                    or current["lease_expires_at"] <= now
                ):
                    return None
            expected_status = str(current["status"])
            updated = connection.execute(
                """
                UPDATE codex_work_items
                SET status = 'cancelled', result_json = ?, updated_at = ?,
                    assigned_actor = '', claimed_at = '', lease_expires_at = '',
                    claim_token_hash = ''
                WHERE work_item_id = ? AND status = ?
                """,
                (
                    json.dumps({"reason": reason.strip()[:1000]}, ensure_ascii=False),
                    now,
                    normalized_id,
                    expected_status,
                ),
            )
            if updated.rowcount != 1:
                return None
            self._insert_codex_audit(
                connection,
                actor=normalized_actor,
                event_type="work_cancelled",
                work_item_id=normalized_id,
                payload={"reason": reason.strip()[:1000]},
                created_at=now,
            )
            row = connection.execute(
                "SELECT * FROM codex_work_items WHERE work_item_id = ?",
                (normalized_id,),
            ).fetchone()
        return self._codex_work_item_from_row(row) if row is not None else None

    def save_codex_artifact(self, artifact: CodexArtifact) -> None:
        artifact.validate()
        if artifact.opportunity_id and self.get_opportunity(artifact.opportunity_id) is None:
            raise ValueError("岗位不存在，无法保存Codex产物")
        with self._connection() as connection:
            connection.execute(
                """
                INSERT INTO codex_artifacts(
                    artifact_id, artifact_type, created_by, content_json,
                    opportunity_id, conversation_key, work_item_id, status,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(artifact_id) DO UPDATE SET
                    content_json = excluded.content_json,
                    status = excluded.status,
                    updated_at = excluded.updated_at
                """,
                (
                    artifact.artifact_id,
                    artifact.artifact_type,
                    artifact.created_by,
                    json.dumps(artifact.content_payload, ensure_ascii=False),
                    artifact.opportunity_id,
                    artifact.conversation_key,
                    artifact.work_item_id,
                    artifact.status,
                    artifact.created_at,
                    artifact.updated_at,
                ),
            )

    def save_codex_artifact_for_claim(
        self,
        artifact: CodexArtifact,
        *,
        actor: str,
        claim_token: str,
        mirrored_draft: ApplicationDraft | None = None,
        mirrored_assessment: OpportunityAssessment | None = None,
    ) -> bool:
        """Atomically validate a live claim and persist its complete artifact bundle."""

        artifact.validate()
        if mirrored_draft is not None:
            mirrored_draft.validate()
        if mirrored_assessment is not None:
            mirrored_assessment.validate()
        now = datetime.now(timezone.utc).isoformat()
        token_hash = self._claim_token_hash(claim_token)
        with self._connection() as connection:
            claim = connection.execute(
                """
                SELECT work_item_id FROM codex_work_items
                WHERE work_item_id = ? AND status = 'claimed'
                  AND assigned_actor = ? AND claim_token_hash = ?
                  AND lease_expires_at > ?
                """,
                (artifact.work_item_id, actor.strip(), token_hash, now),
            ).fetchone()
            if claim is None:
                return False
            connection.execute(
                """
                INSERT INTO codex_artifacts(
                    artifact_id, artifact_type, created_by, content_json,
                    opportunity_id, conversation_key, work_item_id, status,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    artifact.artifact_id,
                    artifact.artifact_type,
                    artifact.created_by,
                    json.dumps(artifact.content_payload, ensure_ascii=False),
                    artifact.opportunity_id,
                    artifact.conversation_key,
                    artifact.work_item_id,
                    artifact.status,
                    artifact.created_at,
                    artifact.updated_at,
                ),
            )
            if mirrored_draft is not None:
                connection.execute(
                    """
                    INSERT INTO application_drafts(
                        draft_id, opportunity_id, resume_markdown, message_draft,
                        status, approval_note, content_hash, source_fingerprint,
                        profile_fingerprint, analysis_context_fingerprint,
                        approved_content_hash, approved_source_fingerprint,
                        approved_profile_fingerprint,
                        approved_analysis_context_fingerprint,
                        approved_at, version, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        mirrored_draft.draft_id,
                        mirrored_draft.opportunity_id,
                        mirrored_draft.resume_markdown,
                        mirrored_draft.message_draft,
                        mirrored_draft.status,
                        mirrored_draft.approval_note,
                        mirrored_draft.content_hash,
                        mirrored_draft.source_fingerprint,
                        mirrored_draft.profile_fingerprint,
                        mirrored_draft.analysis_context_fingerprint,
                        mirrored_draft.approved_content_hash,
                        mirrored_draft.approved_source_fingerprint,
                        mirrored_draft.approved_profile_fingerprint,
                        mirrored_draft.approved_analysis_context_fingerprint,
                        mirrored_draft.approved_at,
                        mirrored_draft.version,
                        mirrored_draft.created_at,
                        mirrored_draft.updated_at,
                    ),
                )
            if mirrored_assessment is not None:
                connection.execute(
                    """
                    INSERT INTO opportunity_assessments(
                        opportunity_id, total_score, payload_json, generated_at
                    ) VALUES (?, ?, ?, ?)
                    ON CONFLICT(opportunity_id) DO UPDATE SET
                        total_score = excluded.total_score,
                        payload_json = excluded.payload_json,
                        generated_at = excluded.generated_at
                    """,
                    (
                        mirrored_assessment.opportunity_id,
                        mirrored_assessment.total_score,
                        json.dumps(
                            mirrored_assessment.to_dict(),
                            ensure_ascii=False,
                        ),
                        mirrored_assessment.generated_at,
                    ),
                )
            self._insert_codex_audit(
                connection,
                actor=actor.strip(),
                event_type="artifact_submitted",
                work_item_id=artifact.work_item_id,
                payload={
                    "artifactId": artifact.artifact_id,
                    "artifactType": artifact.artifact_type,
                    "mirroredApplicationDraftId": (
                        mirrored_draft.draft_id if mirrored_draft else ""
                    ),
                    "mirroredAssessmentOpportunityId": (
                        mirrored_assessment.opportunity_id
                        if mirrored_assessment
                        else ""
                    ),
                },
                created_at=now,
            )
        return True

    def list_codex_artifacts(
        self,
        *,
        opportunity_id: str = "",
        work_item_id: str = "",
        limit: int = 50,
    ) -> list[CodexArtifact]:
        clauses: list[str] = []
        values: list[object] = []
        if opportunity_id:
            clauses.append("opportunity_id = ?")
            values.append(opportunity_id)
        if work_item_id:
            clauses.append("work_item_id = ?")
            values.append(work_item_id)
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        values.append(max(1, min(int(limit), 500)))
        with self._connection() as connection:
            rows = connection.execute(
                f"""
                SELECT * FROM codex_artifacts{where}
                ORDER BY updated_at DESC, artifact_id
                LIMIT ?
                """,
                values,
            ).fetchall()
        artifacts: list[CodexArtifact] = []
        for row in rows:
            payload = dict(row)
            payload["content_payload"] = json.loads(payload.pop("content_json"))
            artifacts.append(CodexArtifact(**payload))
        return artifacts

    def save_codex_audit_event(self, event: CodexAuditEvent) -> None:
        event.validate()
        with self._connection() as connection:
            connection.execute(
                """
                INSERT INTO codex_audit_events(
                    audit_id, actor, event_type, payload_json,
                    work_item_id, created_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    event.audit_id,
                    event.actor,
                    event.event_type,
                    json.dumps(event.payload, ensure_ascii=False),
                    event.work_item_id,
                    event.created_at,
                ),
            )

    def list_codex_audit_events(
        self,
        *,
        work_item_id: str = "",
        limit: int = 100,
    ) -> list[CodexAuditEvent]:
        query = "SELECT * FROM codex_audit_events"
        values: list[object] = []
        if work_item_id:
            query += " WHERE work_item_id = ?"
            values.append(work_item_id)
        query += " ORDER BY created_at DESC, audit_id LIMIT ?"
        values.append(max(1, min(int(limit), 1000)))
        with self._connection() as connection:
            rows = connection.execute(query, values).fetchall()
        events: list[CodexAuditEvent] = []
        for row in rows:
            payload = dict(row)
            payload["payload"] = json.loads(payload.pop("payload_json"))
            events.append(CodexAuditEvent(**payload))
        return events

    @staticmethod
    def _candidate_job_filter_payload(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "presetId": str(row["preset_id"]),
            "profileId": str(row["profile_id"]),
            "name": str(row["name"]),
            "query": json.loads(row["query_json"]),
            "sort": json.loads(row["sort_json"]),
            "version": int(row["version"]),
            "createdAt": str(row["created_at"]),
            "updatedAt": str(row["updated_at"]),
        }

    def save_candidate_job_filter_preset(
        self,
        preset_id: str,
        name: str,
        query: dict[str, Any],
        sort: list[dict[str, Any]],
        *,
        profile_id: str = "primary",
        expected_version: int | None = None,
    ) -> dict[str, Any]:
        normalized_id = preset_id.strip()
        normalized_profile_id = profile_id.strip() or "primary"
        normalized_name = name.strip()
        if (
            not normalized_id
            or len(normalized_id) > 128
            or any(character in normalized_id for character in "\r\n")
        ):
            raise ValueError("岗位筛选预设标识不能为空、过长或包含换行")
        if (
            not normalized_name
            or len(normalized_name) > 200
            or any(character in normalized_name for character in "\r\n")
        ):
            raise ValueError("岗位筛选预设名称不能为空、过长或包含换行")
        if not isinstance(query, dict) or not isinstance(sort, list) or any(
            not isinstance(item, dict) for item in sort
        ):
            raise ValueError("岗位筛选预设query必须是对象且sort必须是对象列表")
        query_json = json.dumps(
            query,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        sort_json = json.dumps(
            sort,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        if len(query_json) > 100_000 or len(sort_json) > 20_000:
            raise ValueError("岗位筛选预设内容过大")
        timestamp = datetime.now(timezone.utc).isoformat()
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            current = connection.execute(
                """
                SELECT * FROM candidate_saved_job_filters
                WHERE preset_id = ?
                """,
                (normalized_id,),
            ).fetchone()
            current_version = int(current["version"]) if current is not None else 0
            if expected_version is not None and expected_version != current_version:
                raise ValueError(
                    "岗位筛选预设版本冲突："
                    f"expected={expected_version}, current={current_version}"
                )
            if current is not None and str(current["profile_id"]) != normalized_profile_id:
                raise ValueError("岗位筛选预设标识已属于另一候选人档案")
            created_at = str(current["created_at"]) if current is not None else timestamp
            connection.execute(
                """
                INSERT INTO candidate_saved_job_filters(
                    preset_id, profile_id, name, query_json, sort_json,
                    version, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(preset_id) DO UPDATE SET
                    profile_id = excluded.profile_id,
                    name = excluded.name,
                    query_json = excluded.query_json,
                    sort_json = excluded.sort_json,
                    version = excluded.version,
                    updated_at = excluded.updated_at
                """,
                (
                    normalized_id,
                    normalized_profile_id,
                    normalized_name,
                    query_json,
                    sort_json,
                    current_version + 1,
                    created_at,
                    timestamp,
                ),
            )
            row = connection.execute(
                "SELECT * FROM candidate_saved_job_filters WHERE preset_id = ?",
                (normalized_id,),
            ).fetchone()
        return self._candidate_job_filter_payload(row)

    def get_candidate_job_filter_preset(
        self,
        preset_id: str,
    ) -> dict[str, Any] | None:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT * FROM candidate_saved_job_filters WHERE preset_id = ?",
                (preset_id.strip(),),
            ).fetchone()
        return self._candidate_job_filter_payload(row) if row is not None else None

    def list_candidate_job_filter_presets(
        self,
        profile_id: str = "primary",
    ) -> list[dict[str, Any]]:
        with self._connection() as connection:
            rows = connection.execute(
                """
                SELECT * FROM candidate_saved_job_filters
                WHERE profile_id = ?
                ORDER BY updated_at DESC, preset_id
                """,
                (profile_id.strip() or "primary",),
            ).fetchall()
        return [self._candidate_job_filter_payload(row) for row in rows]

    def delete_candidate_job_filter_preset(
        self,
        preset_id: str,
        *,
        expected_version: int | None = None,
    ) -> bool:
        normalized_id = preset_id.strip()
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            current = connection.execute(
                """
                SELECT version FROM candidate_saved_job_filters
                WHERE preset_id = ?
                """,
                (normalized_id,),
            ).fetchone()
            if current is None:
                return False
            current_version = int(current["version"])
            if expected_version is not None and expected_version != current_version:
                raise ValueError(
                    "岗位筛选预设版本冲突："
                    f"expected={expected_version}, current={current_version}"
                )
            return (
                connection.execute(
                    "DELETE FROM candidate_saved_job_filters WHERE preset_id = ?",
                    (normalized_id,),
                ).rowcount
                == 1
            )
