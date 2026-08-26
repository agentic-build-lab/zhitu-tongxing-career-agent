from __future__ import annotations

import sqlite3


RESUME_PRODUCT_SCHEMA_VERSION = 18
RESUME_PRODUCT_MIGRATION_NAME = (
    "resume_presentations_artifacts_lineage_and_ai_proposal_ledger"
)

_REQUIRED_BASE_TABLES = frozenset({"resume_documents", "resume_revisions"})

_REQUIRED_PRODUCT_COLUMNS = {
    "resume_presentations": {
        "presentation_id", "resume_revision_id", "resume_id", "mode",
        "template_id", "source_content_hash", "font_size_pt", "density",
        "theme_color", "photo_enabled", "status", "revision",
        "render_fingerprint", "created_by", "approved_render_fingerprint",
        "approved_by", "approved_at", "created_at", "updated_at",
    },
    "resume_render_artifacts": {
        "artifact_id", "presentation_id", "presentation_revision",
        "resume_revision_id", "resume_id", "mode", "template_id",
        "source_content_hash", "render_fingerprint", "artifact_kind",
        "artifact_state", "artifact_sha256", "text_sha256", "byte_size",
        "page_count", "ordered_block_ids_json", "fact_refs_json",
        "created_by", "metadata_json", "created_at",
    },
    "resume_variant_lineage": {
        "resume_id", "initial_revision_id", "source_master_revision_id",
        "source_master_content_hash", "source_candidate_facts_fingerprint",
        "fingerprint", "created_by", "created_at",
    },
    "resume_ai_proposals": {
        "proposal_id", "base_revision_id", "resume_id", "base_content_hash",
        "base_candidate_facts_fingerprint",
        "base_opportunity_source_fingerprint",
        "base_analysis_context_fingerprint", "provider", "model",
        "context_fingerprint", "status", "revision", "applied_revision_id",
        "applied_content_hash", "applied_by", "applied_at", "created_at",
        "updated_at",
    },
    "resume_ai_proposal_blocks": {
        "proposal_id", "block_id", "operation", "base_ordinal",
        "proposed_ordinal", "before_block_json", "proposed_block_json",
        "reasoning", "candidate_fact_refs_json",
        "job_requirement_refs_json", "company_evidence_refs_json",
        "decision", "decision_revision", "decided_by", "decision_note",
        "decided_at",
    },
    "resume_ai_proposal_events": {
        "event_id", "proposal_id", "event_sequence", "block_id", "action", "actor",
        "from_status", "to_status", "from_revision", "to_revision",
        "metadata_json", "created_at",
    },
}

_REQUIRED_PRODUCT_TRIGGERS = frozenset(
    {
        "trg_resume_presentation_revision_binding_insert",
        "trg_resume_presentation_binding_immutable",
        "trg_resume_presentation_cas_update",
        "trg_resume_presentation_approved_insert_requires_revision",
        "trg_resume_presentation_approval_requires_revision",
        "trg_resume_render_artifact_binding_insert",
        "trg_resume_render_artifact_append_only_update",
        "trg_resume_render_artifact_append_only_delete",
        "trg_resume_variant_lineage_binding_insert",
        "trg_resume_variant_lineage_immutable_update",
        "trg_resume_variant_lineage_immutable_delete",
        "trg_resume_ai_proposal_base_binding_insert",
        "trg_resume_ai_proposal_binding_immutable",
        "trg_resume_ai_proposal_cas_update",
        "trg_resume_ai_proposal_no_delete",
        "trg_resume_ai_proposal_block_pending_insert",
        "trg_resume_ai_proposal_block_reasoning_immutable",
        "trg_resume_ai_proposal_block_cas_update",
        "trg_resume_ai_proposal_block_frozen_after_apply",
        "trg_resume_ai_proposal_block_no_delete",
        "trg_resume_ai_proposal_ready_requires_decisions",
        "trg_resume_ai_proposal_applied_revision_binding",
        "trg_resume_ai_proposal_event_semantics_insert",
        "trg_resume_ai_proposal_event_append_only_update",
        "trg_resume_ai_proposal_event_append_only_delete",
    }
)

_REQUIRED_PRODUCT_INDEXES = frozenset(
    {
        "idx_resume_presentations_revision",
        "idx_resume_render_artifacts_presentation",
        "idx_resume_variant_lineage_master",
        "idx_resume_ai_proposals_revision",
        "idx_resume_ai_proposal_blocks_decision",
        "idx_resume_ai_proposal_events",
        "idx_resume_ai_proposal_event_sequence",
    }
)

_REPLACED_DRAFT_TRIGGERS = frozenset(
    {
        "trg_resume_render_artifact_binding_insert",
        "trg_resume_variant_lineage_binding_insert",
        "trg_resume_ai_proposal_base_binding_insert",
        "trg_resume_ai_proposal_binding_immutable",
        "trg_resume_ai_proposal_event_semantics_insert",
    }
)


_SCHEMA_STATEMENTS = (
    """
    CREATE TABLE IF NOT EXISTS resume_presentations (
        presentation_id TEXT PRIMARY KEY,
        resume_revision_id TEXT NOT NULL,
        resume_id TEXT NOT NULL,
        mode TEXT NOT NULL CHECK(mode IN ('ats', 'human_reading')),
        template_id TEXT NOT NULL,
        source_content_hash TEXT NOT NULL CHECK(
            length(source_content_hash) = 64
            AND lower(source_content_hash) NOT GLOB '*[^0-9a-f]*'
        ),
        font_size_pt REAL NOT NULL CHECK(font_size_pt BETWEEN 9 AND 12),
        density TEXT NOT NULL CHECK(density IN ('comfortable', 'compact')),
        theme_color TEXT NOT NULL CHECK(
            length(theme_color) = 7 AND substr(theme_color, 1, 1) = '#'
        ),
        photo_enabled INTEGER NOT NULL CHECK(photo_enabled IN (0, 1)),
        status TEXT NOT NULL CHECK(status IN ('draft', 'approved')),
        revision INTEGER NOT NULL CHECK(revision >= 1),
        render_fingerprint TEXT NOT NULL CHECK(
            length(render_fingerprint) = 64
            AND lower(render_fingerprint) NOT GLOB '*[^0-9a-f]*'
        ),
        created_by TEXT NOT NULL CHECK(
            created_by IN ('system', 'renderer', 'user', 'deepseek', 'zhipu', 'codex')
        ),
        approved_render_fingerprint TEXT NOT NULL DEFAULT '',
        approved_by TEXT NOT NULL DEFAULT '',
        approved_at TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        UNIQUE(resume_revision_id, mode),
        CHECK(mode <> 'ats' OR photo_enabled = 0),
        CHECK(
            (
                status = 'draft'
                AND approved_render_fingerprint = ''
                AND approved_by = ''
                AND approved_at = ''
            )
            OR (
                status = 'approved'
                AND approved_render_fingerprint = render_fingerprint
                AND length(approved_render_fingerprint) = 64
                AND approved_by = 'user'
                AND approved_at <> ''
            )
        ),
        FOREIGN KEY(resume_revision_id)
            REFERENCES resume_revisions(revision_id) ON DELETE RESTRICT,
        FOREIGN KEY(resume_id)
            REFERENCES resume_documents(resume_id) ON DELETE RESTRICT
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_resume_presentations_revision
    ON resume_presentations(resume_revision_id, mode, status, presentation_id)
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_resume_presentation_revision_binding_insert
    BEFORE INSERT ON resume_presentations
    WHEN NOT EXISTS (
        SELECT 1
        FROM resume_revisions AS revision
        WHERE revision.revision_id = NEW.resume_revision_id
          AND revision.resume_id = NEW.resume_id
          AND revision.content_hash = NEW.source_content_hash
          AND COALESCE(
                json_extract(revision.content_json, '$.templateId'),
                json_extract(revision.content_json, '$.template_id'),
                ''
              ) = NEW.template_id
    )
    BEGIN
        SELECT RAISE(
            ABORT,
            'resume presentation must use the bound revision template and content hash'
        );
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_resume_presentation_binding_immutable
    BEFORE UPDATE ON resume_presentations
    WHEN NEW.presentation_id <> OLD.presentation_id
      OR NEW.resume_revision_id <> OLD.resume_revision_id
      OR NEW.resume_id <> OLD.resume_id
      OR NEW.mode <> OLD.mode
      OR NEW.template_id <> OLD.template_id
      OR NEW.source_content_hash <> OLD.source_content_hash
      OR NEW.created_by <> OLD.created_by
      OR NEW.created_at <> OLD.created_at
    BEGIN
        SELECT RAISE(ABORT, 'resume presentation revision binding is immutable');
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_resume_presentation_cas_update
    BEFORE UPDATE ON resume_presentations
    WHEN NEW.revision <> OLD.revision + 1
    BEGIN
        SELECT RAISE(ABORT, 'resume presentation revision must advance by one');
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_resume_presentation_approved_insert_requires_revision
    BEFORE INSERT ON resume_presentations
    WHEN NEW.status = 'approved'
      AND NOT EXISTS (
        SELECT 1
        FROM resume_revisions AS revision
        WHERE revision.revision_id = NEW.resume_revision_id
          AND revision.resume_id = NEW.resume_id
          AND revision.status = 'approved'
          AND revision.content_hash = NEW.source_content_hash
          AND revision.approved_content_hash = revision.content_hash
          AND revision.approved_candidate_facts_fingerprint =
                revision.candidate_facts_fingerprint
          AND revision.approved_opportunity_source_fingerprint =
                revision.opportunity_source_fingerprint
          AND revision.approved_analysis_context_fingerprint =
                revision.analysis_context_fingerprint
          AND revision.approved_at <> ''
      )
    BEGIN
        SELECT RAISE(
            ABORT,
            'resume presentation approval requires an approved bound revision'
        );
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_resume_presentation_approval_requires_revision
    BEFORE UPDATE ON resume_presentations
    WHEN NEW.status = 'approved'
      AND NOT EXISTS (
        SELECT 1
        FROM resume_revisions AS revision
        WHERE revision.revision_id = NEW.resume_revision_id
          AND revision.resume_id = NEW.resume_id
          AND revision.status = 'approved'
          AND revision.content_hash = NEW.source_content_hash
          AND revision.approved_content_hash = revision.content_hash
          AND revision.approved_candidate_facts_fingerprint =
                revision.candidate_facts_fingerprint
          AND revision.approved_opportunity_source_fingerprint =
                revision.opportunity_source_fingerprint
          AND revision.approved_analysis_context_fingerprint =
                revision.analysis_context_fingerprint
          AND revision.approved_at <> ''
      )
    BEGIN
        SELECT RAISE(
            ABORT,
            'resume presentation approval requires an approved bound revision'
        );
    END
    """,
    """
    CREATE TABLE IF NOT EXISTS resume_render_artifacts (
        artifact_id TEXT PRIMARY KEY,
        presentation_id TEXT NOT NULL,
        presentation_revision INTEGER NOT NULL CHECK(presentation_revision >= 1),
        resume_revision_id TEXT NOT NULL,
        resume_id TEXT NOT NULL,
        mode TEXT NOT NULL CHECK(mode IN ('ats', 'human_reading')),
        template_id TEXT NOT NULL,
        source_content_hash TEXT NOT NULL CHECK(
            length(source_content_hash) = 64
            AND lower(source_content_hash) NOT GLOB '*[^0-9a-f]*'
        ),
        render_fingerprint TEXT NOT NULL CHECK(
            length(render_fingerprint) = 64
            AND lower(render_fingerprint) NOT GLOB '*[^0-9a-f]*'
        ),
        artifact_kind TEXT NOT NULL CHECK(artifact_kind IN ('web', 'docx', 'pdf')),
        artifact_state TEXT NOT NULL CHECK(artifact_state IN ('review', 'formal')),
        artifact_sha256 TEXT NOT NULL CHECK(
            length(artifact_sha256) = 64
            AND lower(artifact_sha256) NOT GLOB '*[^0-9a-f]*'
        ),
        text_sha256 TEXT NOT NULL CHECK(
            length(text_sha256) = 64
            AND lower(text_sha256) NOT GLOB '*[^0-9a-f]*'
        ),
        byte_size INTEGER NOT NULL CHECK(byte_size >= 0),
        page_count INTEGER NOT NULL CHECK(
            page_count >= 0 AND (artifact_kind <> 'pdf' OR page_count >= 1)
        ),
        ordered_block_ids_json TEXT NOT NULL CHECK(
            json_valid(ordered_block_ids_json)
            AND json_type(ordered_block_ids_json) = 'array'
        ),
        fact_refs_json TEXT NOT NULL CHECK(
            json_valid(fact_refs_json) AND json_type(fact_refs_json) = 'array'
        ),
        created_by TEXT NOT NULL CHECK(
            created_by IN ('system', 'renderer', 'user', 'deepseek', 'zhipu', 'codex')
        ),
        metadata_json TEXT NOT NULL CHECK(
            json_valid(metadata_json) AND json_type(metadata_json) = 'object'
        ),
        created_at TEXT NOT NULL,
        FOREIGN KEY(presentation_id)
            REFERENCES resume_presentations(presentation_id) ON DELETE RESTRICT,
        FOREIGN KEY(resume_revision_id)
            REFERENCES resume_revisions(revision_id) ON DELETE RESTRICT,
        FOREIGN KEY(resume_id)
            REFERENCES resume_documents(resume_id) ON DELETE RESTRICT
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_resume_render_artifacts_presentation
    ON resume_render_artifacts(
        presentation_id, artifact_state, created_at DESC, artifact_id
    )
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_resume_render_artifact_binding_insert
    BEFORE INSERT ON resume_render_artifacts
    WHEN NOT EXISTS (
        SELECT 1
        FROM resume_presentations AS presentation
        WHERE presentation.presentation_id = NEW.presentation_id
          AND presentation.revision = NEW.presentation_revision
          AND presentation.resume_revision_id = NEW.resume_revision_id
          AND presentation.resume_id = NEW.resume_id
          AND presentation.mode = NEW.mode
          AND presentation.template_id = NEW.template_id
          AND presentation.source_content_hash = NEW.source_content_hash
          AND presentation.render_fingerprint = NEW.render_fingerprint
              AND (
                NEW.artifact_state = 'review'
                OR (
                    presentation.status = 'approved'
                    AND presentation.approved_render_fingerprint = NEW.render_fingerprint
                    AND EXISTS (
                        SELECT 1
                        FROM resume_revisions AS revision
                        WHERE revision.revision_id = NEW.resume_revision_id
                          AND revision.resume_id = NEW.resume_id
                          AND revision.status = 'approved'
                          AND revision.content_hash = NEW.source_content_hash
                          AND revision.approved_content_hash = revision.content_hash
                          AND revision.approved_candidate_facts_fingerprint =
                                revision.candidate_facts_fingerprint
                          AND revision.approved_opportunity_source_fingerprint =
                                revision.opportunity_source_fingerprint
                          AND revision.approved_analysis_context_fingerprint =
                                revision.analysis_context_fingerprint
                          AND revision.approved_at <> ''
                    )
                )
              )
    )
    BEGIN
        SELECT RAISE(
            ABORT,
            'render artifact must bind the current presentation and formal approval'
        );
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_resume_render_artifact_append_only_update
    BEFORE UPDATE ON resume_render_artifacts
    BEGIN
        SELECT RAISE(ABORT, 'resume render artifacts are immutable');
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_resume_render_artifact_append_only_delete
    BEFORE DELETE ON resume_render_artifacts
    BEGIN
        SELECT RAISE(ABORT, 'resume render artifacts are immutable');
    END
    """,
    """
    CREATE TABLE IF NOT EXISTS resume_variant_lineage (
        resume_id TEXT PRIMARY KEY,
        initial_revision_id TEXT NOT NULL UNIQUE,
        source_master_revision_id TEXT NOT NULL,
        source_master_content_hash TEXT NOT NULL CHECK(
            length(source_master_content_hash) = 64
            AND lower(source_master_content_hash) NOT GLOB '*[^0-9a-f]*'
        ),
        source_candidate_facts_fingerprint TEXT NOT NULL CHECK(
            length(source_candidate_facts_fingerprint) = 64
            AND lower(source_candidate_facts_fingerprint) NOT GLOB '*[^0-9a-f]*'
        ),
        fingerprint TEXT NOT NULL CHECK(
            length(fingerprint) = 64
            AND lower(fingerprint) NOT GLOB '*[^0-9a-f]*'
        ),
        created_by TEXT NOT NULL CHECK(created_by IN ('system', 'user')),
        created_at TEXT NOT NULL,
        FOREIGN KEY(resume_id)
            REFERENCES resume_documents(resume_id) ON DELETE RESTRICT,
        FOREIGN KEY(initial_revision_id)
            REFERENCES resume_revisions(revision_id) ON DELETE RESTRICT,
        FOREIGN KEY(source_master_revision_id)
            REFERENCES resume_revisions(revision_id) ON DELETE RESTRICT
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_resume_variant_lineage_master
    ON resume_variant_lineage(source_master_revision_id, resume_id)
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_resume_variant_lineage_binding_insert
    BEFORE INSERT ON resume_variant_lineage
    WHEN NOT EXISTS (
        SELECT 1
        FROM resume_revisions AS initial_revision
        JOIN resume_documents AS variant_document
          ON variant_document.resume_id = initial_revision.resume_id
        WHERE initial_revision.revision_id = NEW.initial_revision_id
          AND initial_revision.resume_id = NEW.resume_id
          AND initial_revision.version = 1
          AND variant_document.document_kind = 'job_variant'
    )
    OR NOT EXISTS (
        SELECT 1
        FROM resume_revisions AS source_revision
        JOIN resume_documents AS master_document
          ON master_document.resume_id = source_revision.resume_id
        WHERE source_revision.revision_id = NEW.source_master_revision_id
          AND source_revision.content_hash = NEW.source_master_content_hash
          AND source_revision.candidate_facts_fingerprint =
                NEW.source_candidate_facts_fingerprint
          AND master_document.document_kind = 'master'
    )
    OR NOT EXISTS (
        SELECT 1
        FROM resume_revisions AS initial_revision
        JOIN resume_documents AS variant_document
          ON variant_document.resume_id = initial_revision.resume_id
        JOIN resume_revisions AS source_revision
          ON source_revision.revision_id = NEW.source_master_revision_id
        JOIN resume_documents AS master_document
          ON master_document.resume_id = source_revision.resume_id
        WHERE initial_revision.revision_id = NEW.initial_revision_id
          AND initial_revision.candidate_facts_fingerprint =
                NEW.source_candidate_facts_fingerprint
          AND variant_document.profile_id = master_document.profile_id
    )
    BEGIN
        SELECT RAISE(
            ABORT,
            'resume variant lineage must bind revision one to an exact master revision'
        );
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_resume_variant_lineage_immutable_update
    BEFORE UPDATE ON resume_variant_lineage
    BEGIN
        SELECT RAISE(ABORT, 'resume variant lineage is immutable');
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_resume_variant_lineage_immutable_delete
    BEFORE DELETE ON resume_variant_lineage
    BEGIN
        SELECT RAISE(ABORT, 'resume variant lineage is immutable');
    END
    """,
    """
    CREATE TABLE IF NOT EXISTS resume_ai_proposals (
        proposal_id TEXT PRIMARY KEY,
        base_revision_id TEXT NOT NULL,
        resume_id TEXT NOT NULL,
        base_content_hash TEXT NOT NULL CHECK(
            length(base_content_hash) = 64
            AND lower(base_content_hash) NOT GLOB '*[^0-9a-f]*'
        ),
        base_candidate_facts_fingerprint TEXT NOT NULL CHECK(
            length(base_candidate_facts_fingerprint) = 64
            AND lower(base_candidate_facts_fingerprint) NOT GLOB '*[^0-9a-f]*'
        ),
        base_opportunity_source_fingerprint TEXT NOT NULL CHECK(
            base_opportunity_source_fingerprint = '' OR (
                length(base_opportunity_source_fingerprint) = 64
                AND lower(base_opportunity_source_fingerprint)
                    NOT GLOB '*[^0-9a-f]*'
            )
        ),
        base_analysis_context_fingerprint TEXT NOT NULL CHECK(
            base_analysis_context_fingerprint = '' OR (
                length(base_analysis_context_fingerprint) = 64
                AND lower(base_analysis_context_fingerprint)
                    NOT GLOB '*[^0-9a-f]*'
            )
        ),
        provider TEXT NOT NULL CHECK(provider IN ('deepseek', 'zhipu', 'codex')),
        model TEXT NOT NULL,
        context_fingerprint TEXT NOT NULL CHECK(
            length(context_fingerprint) = 64
            AND lower(context_fingerprint) NOT GLOB '*[^0-9a-f]*'
        ),
        status TEXT NOT NULL CHECK(
            status IN ('pending', 'ready_to_apply', 'applied')
        ),
        revision INTEGER NOT NULL CHECK(revision >= 1),
        applied_revision_id TEXT NOT NULL DEFAULT '',
        applied_content_hash TEXT NOT NULL DEFAULT '',
        applied_by TEXT NOT NULL DEFAULT '',
        applied_at TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        CHECK(
            (
                status <> 'applied'
                AND applied_revision_id = ''
                AND applied_content_hash = ''
                AND applied_by = ''
                AND applied_at = ''
            )
            OR (
                status = 'applied'
                AND applied_revision_id <> ''
                AND length(applied_content_hash) = 64
                AND lower(applied_content_hash) NOT GLOB '*[^0-9a-f]*'
                AND applied_by = 'user'
                AND applied_at <> ''
            )
        ),
        FOREIGN KEY(base_revision_id)
            REFERENCES resume_revisions(revision_id) ON DELETE RESTRICT,
        FOREIGN KEY(resume_id)
            REFERENCES resume_documents(resume_id) ON DELETE RESTRICT
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_resume_ai_proposals_revision
    ON resume_ai_proposals(base_revision_id, status, created_at DESC, proposal_id)
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_resume_ai_proposal_base_binding_insert
    BEFORE INSERT ON resume_ai_proposals
    WHEN NOT EXISTS (
        SELECT 1
        FROM resume_revisions AS revision
        WHERE revision.revision_id = NEW.base_revision_id
          AND revision.resume_id = NEW.resume_id
          AND revision.content_hash = NEW.base_content_hash
          AND revision.candidate_facts_fingerprint =
                NEW.base_candidate_facts_fingerprint
          AND revision.opportunity_source_fingerprint =
                NEW.base_opportunity_source_fingerprint
          AND revision.analysis_context_fingerprint =
                NEW.base_analysis_context_fingerprint
    )
    BEGIN
        SELECT RAISE(ABORT, 'AI resume proposal base revision binding is invalid');
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_resume_ai_proposal_binding_immutable
    BEFORE UPDATE ON resume_ai_proposals
    WHEN NEW.proposal_id <> OLD.proposal_id
      OR NEW.base_revision_id <> OLD.base_revision_id
      OR NEW.resume_id <> OLD.resume_id
      OR NEW.base_content_hash <> OLD.base_content_hash
      OR NEW.base_candidate_facts_fingerprint <>
            OLD.base_candidate_facts_fingerprint
      OR NEW.base_opportunity_source_fingerprint <>
            OLD.base_opportunity_source_fingerprint
      OR NEW.base_analysis_context_fingerprint <>
            OLD.base_analysis_context_fingerprint
      OR NEW.provider <> OLD.provider
      OR NEW.model <> OLD.model
      OR NEW.context_fingerprint <> OLD.context_fingerprint
      OR NEW.created_at <> OLD.created_at
    BEGIN
        SELECT RAISE(ABORT, 'AI resume proposal source binding is immutable');
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_resume_ai_proposal_cas_update
    BEFORE UPDATE ON resume_ai_proposals
    WHEN NEW.revision <> OLD.revision + 1
    BEGIN
        SELECT RAISE(ABORT, 'AI resume proposal revision must advance by one');
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_resume_ai_proposal_no_delete
    BEFORE DELETE ON resume_ai_proposals
    BEGIN
        SELECT RAISE(ABORT, 'AI resume proposal ledger cannot be deleted');
    END
    """,
    """
    CREATE TABLE IF NOT EXISTS resume_ai_proposal_blocks (
        proposal_id TEXT NOT NULL,
        block_id TEXT NOT NULL,
        operation TEXT NOT NULL CHECK(
            operation IN ('reorder', 'hide', 'rewrite', 'add')
        ),
        base_ordinal INTEGER NOT NULL CHECK(base_ordinal >= -1),
        proposed_ordinal INTEGER NOT NULL CHECK(proposed_ordinal >= 0),
        before_block_json TEXT NOT NULL CHECK(
            json_valid(before_block_json)
            AND json_type(before_block_json) = 'object'
        ),
        proposed_block_json TEXT NOT NULL CHECK(
            json_valid(proposed_block_json)
            AND json_type(proposed_block_json) = 'object'
        ),
        reasoning TEXT NOT NULL,
        candidate_fact_refs_json TEXT NOT NULL CHECK(
            json_valid(candidate_fact_refs_json)
            AND json_type(candidate_fact_refs_json) = 'array'
            AND json_array_length(candidate_fact_refs_json) >= 1
        ),
        job_requirement_refs_json TEXT NOT NULL CHECK(
            json_valid(job_requirement_refs_json)
            AND json_type(job_requirement_refs_json) = 'array'
        ),
        company_evidence_refs_json TEXT NOT NULL CHECK(
            json_valid(company_evidence_refs_json)
            AND json_type(company_evidence_refs_json) = 'array'
        ),
        decision TEXT NOT NULL CHECK(
            decision IN ('pending', 'accepted', 'rejected')
        ),
        decision_revision INTEGER NOT NULL CHECK(decision_revision >= 1),
        decided_by TEXT NOT NULL DEFAULT '',
        decision_note TEXT NOT NULL DEFAULT '',
        decided_at TEXT NOT NULL DEFAULT '',
        PRIMARY KEY(proposal_id, block_id),
        CHECK(
            (
                decision = 'pending'
                AND decided_by = ''
                AND decision_note = ''
                AND decided_at = ''
            )
            OR (
                decision IN ('accepted', 'rejected')
                AND decided_by = 'user'
                AND decided_at <> ''
            )
        ),
        FOREIGN KEY(proposal_id)
            REFERENCES resume_ai_proposals(proposal_id) ON DELETE RESTRICT
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_resume_ai_proposal_blocks_decision
    ON resume_ai_proposal_blocks(proposal_id, decision, proposed_ordinal, block_id)
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_resume_ai_proposal_block_pending_insert
    BEFORE INSERT ON resume_ai_proposal_blocks
    WHEN NEW.decision <> 'pending' OR NEW.decision_revision <> 1
    BEGIN
        SELECT RAISE(ABORT, 'AI resume proposal blocks must start pending');
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_resume_ai_proposal_block_reasoning_immutable
    BEFORE UPDATE ON resume_ai_proposal_blocks
    WHEN NEW.proposal_id <> OLD.proposal_id
      OR NEW.block_id <> OLD.block_id
      OR NEW.operation <> OLD.operation
      OR NEW.base_ordinal <> OLD.base_ordinal
      OR NEW.proposed_ordinal <> OLD.proposed_ordinal
      OR NEW.before_block_json <> OLD.before_block_json
      OR NEW.proposed_block_json <> OLD.proposed_block_json
      OR NEW.reasoning <> OLD.reasoning
      OR NEW.candidate_fact_refs_json <> OLD.candidate_fact_refs_json
      OR NEW.job_requirement_refs_json <> OLD.job_requirement_refs_json
      OR NEW.company_evidence_refs_json <> OLD.company_evidence_refs_json
    BEGIN
        SELECT RAISE(ABORT, 'AI resume proposal block reasoning is immutable');
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_resume_ai_proposal_block_cas_update
    BEFORE UPDATE ON resume_ai_proposal_blocks
    WHEN NEW.decision_revision <> OLD.decision_revision + 1
    BEGIN
        SELECT RAISE(ABORT, 'AI resume proposal block revision must advance by one');
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_resume_ai_proposal_block_frozen_after_apply
    BEFORE UPDATE ON resume_ai_proposal_blocks
    WHEN EXISTS (
        SELECT 1 FROM resume_ai_proposals
        WHERE proposal_id = NEW.proposal_id AND status = 'applied'
    )
    BEGIN
        SELECT RAISE(ABORT, 'applied AI resume proposal decisions are frozen');
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_resume_ai_proposal_block_no_delete
    BEFORE DELETE ON resume_ai_proposal_blocks
    BEGIN
        SELECT RAISE(ABORT, 'AI resume proposal blocks cannot be deleted');
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_resume_ai_proposal_ready_requires_decisions
    BEFORE UPDATE ON resume_ai_proposals
    WHEN NEW.status IN ('ready_to_apply', 'applied')
      AND EXISTS (
        SELECT 1 FROM resume_ai_proposal_blocks
        WHERE proposal_id = NEW.proposal_id AND decision = 'pending'
      )
    BEGIN
        SELECT RAISE(ABORT, 'all AI resume proposal blocks require a user decision');
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_resume_ai_proposal_applied_revision_binding
    BEFORE UPDATE ON resume_ai_proposals
    WHEN NEW.status = 'applied'
      AND NOT EXISTS (
        SELECT 1
        FROM resume_revisions AS revision
        WHERE revision.revision_id = NEW.applied_revision_id
          AND revision.resume_id = NEW.resume_id
          AND revision.parent_revision_id = NEW.base_revision_id
          AND revision.content_hash = NEW.applied_content_hash
      )
    BEGIN
        SELECT RAISE(
            ABORT,
            'applied AI resume proposal must bind its exact child revision'
        );
    END
    """,
    """
    CREATE TABLE IF NOT EXISTS resume_ai_proposal_events (
        event_id TEXT PRIMARY KEY,
        proposal_id TEXT NOT NULL,
        event_sequence INTEGER NOT NULL CHECK(event_sequence >= 1),
        block_id TEXT NOT NULL DEFAULT '',
        action TEXT NOT NULL CHECK(
            action IN ('created', 'block_decided', 'ready_to_apply', 'applied')
        ),
        actor TEXT NOT NULL CHECK(
            actor IN ('system', 'renderer', 'user', 'deepseek', 'zhipu', 'codex')
        ),
        from_status TEXT NOT NULL,
        to_status TEXT NOT NULL CHECK(
            to_status IN ('pending', 'ready_to_apply', 'applied')
        ),
        from_revision INTEGER NOT NULL CHECK(from_revision >= 0),
        to_revision INTEGER NOT NULL CHECK(to_revision >= 1),
        metadata_json TEXT NOT NULL CHECK(
            json_valid(metadata_json) AND json_type(metadata_json) = 'object'
        ),
        created_at TEXT NOT NULL,
        UNIQUE(proposal_id, event_sequence),
        FOREIGN KEY(proposal_id)
            REFERENCES resume_ai_proposals(proposal_id) ON DELETE RESTRICT
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_resume_ai_proposal_events
    ON resume_ai_proposal_events(proposal_id, event_sequence)
    """,
    """
    CREATE UNIQUE INDEX IF NOT EXISTS idx_resume_ai_proposal_event_sequence
    ON resume_ai_proposal_events(proposal_id, event_sequence)
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_resume_ai_proposal_event_semantics_insert
    BEFORE INSERT ON resume_ai_proposal_events
    WHEN NOT (
        NEW.event_sequence = COALESCE((
            SELECT MAX(event_sequence) + 1
            FROM resume_ai_proposal_events
            WHERE proposal_id = NEW.proposal_id
        ), 1)
        AND EXISTS (
            SELECT 1 FROM resume_ai_proposals AS proposal
            WHERE proposal.proposal_id = NEW.proposal_id
              AND proposal.status = NEW.to_status
              AND proposal.revision = NEW.to_revision
        )
        AND
        (
        (
            NEW.action = 'created'
            AND NEW.actor IN ('deepseek', 'zhipu', 'codex')
            AND NEW.block_id = ''
            AND NEW.from_status = ''
            AND NEW.to_status = 'pending'
            AND NEW.from_revision = 0
            AND NEW.to_revision = 1
        )
        OR (
            NEW.action = 'block_decided'
            AND NEW.actor = 'user'
            AND NEW.block_id <> ''
            AND NEW.from_status IN ('pending', 'ready_to_apply')
            AND NEW.to_status IN ('pending', 'ready_to_apply')
            AND NEW.to_revision = NEW.from_revision + 1
        )
        OR (
            NEW.action = 'ready_to_apply'
            AND NEW.actor = 'user'
            AND NEW.block_id = ''
            AND NEW.from_status = 'ready_to_apply'
            AND NEW.to_status = 'ready_to_apply'
            AND NEW.to_revision = NEW.from_revision
        )
        OR (
            NEW.action = 'applied'
            AND NEW.actor = 'user'
            AND NEW.block_id = ''
            AND NEW.from_status = 'ready_to_apply'
            AND NEW.to_status = 'applied'
            AND NEW.to_revision = NEW.from_revision + 1
        )
        )
    )
    BEGIN
        SELECT RAISE(ABORT, 'invalid AI resume proposal event semantics');
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_resume_ai_proposal_event_append_only_update
    BEFORE UPDATE ON resume_ai_proposal_events
    BEGIN
        SELECT RAISE(ABORT, 'AI resume proposal events are append-only');
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_resume_ai_proposal_event_append_only_delete
    BEFORE DELETE ON resume_ai_proposal_events
    BEGIN
        SELECT RAISE(ABORT, 'AI resume proposal events are append-only');
    END
    """,
)

_DROP_ORDER = (
    "resume_ai_proposal_events",
    "resume_ai_proposal_blocks",
    "resume_ai_proposals",
    "resume_variant_lineage",
    "resume_render_artifacts",
    "resume_presentations",
)


def _table_exists(connection: sqlite3.Connection, table_name: str) -> bool:
    return (
        connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
            (table_name,),
        ).fetchone()
        is not None
    )


def _require_base_tables(connection: sqlite3.Connection) -> None:
    existing = {
        str(row[0])
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        )
    }
    missing = sorted(_REQUIRED_BASE_TABLES - existing)
    if missing:
        raise RuntimeError(
            "resume product v18 requires existing resume tables: "
            + ", ".join(missing)
        )


def _ensure_draft_v18_binding_columns(connection: sqlite3.Connection) -> None:
    """Upgrade databases created by an earlier unreleased v18 draft."""

    if not _table_exists(connection, "resume_ai_proposals"):
        return
    columns = {
        str(row[1])
        for row in connection.execute("PRAGMA table_info(resume_ai_proposals)")
    }
    for column_name in (
        "base_candidate_facts_fingerprint",
        "base_opportunity_source_fingerprint",
        "base_analysis_context_fingerprint",
    ):
        if column_name not in columns:
            connection.execute(
                f"ALTER TABLE resume_ai_proposals "
                f"ADD COLUMN {column_name} TEXT NOT NULL DEFAULT ''"
            )
    connection.execute(
        """
        UPDATE resume_ai_proposals
        SET base_candidate_facts_fingerprint = COALESCE((
                SELECT revision.candidate_facts_fingerprint
                FROM resume_revisions AS revision
                WHERE revision.revision_id = resume_ai_proposals.base_revision_id
            ), ''),
            base_opportunity_source_fingerprint = COALESCE((
                SELECT revision.opportunity_source_fingerprint
                FROM resume_revisions AS revision
                WHERE revision.revision_id = resume_ai_proposals.base_revision_id
            ), ''),
            base_analysis_context_fingerprint = COALESCE((
                SELECT revision.analysis_context_fingerprint
                FROM resume_revisions AS revision
                WHERE revision.revision_id = resume_ai_proposals.base_revision_id
            ), '')
        WHERE base_candidate_facts_fingerprint = ''
        """
    )
    invalid = int(
        connection.execute(
            """
            SELECT COUNT(*) FROM resume_ai_proposals
            WHERE length(base_candidate_facts_fingerprint) <> 64
            """
        ).fetchone()[0]
    )
    if invalid:
        raise RuntimeError(
            "cannot upgrade v18 AI proposals with missing candidate bindings"
        )
    if _table_exists(connection, "resume_ai_proposal_events"):
        event_columns = {
            str(row[1])
            for row in connection.execute(
                "PRAGMA table_info(resume_ai_proposal_events)"
            )
        }
        if "event_sequence" not in event_columns:
            connection.execute(
                """
                ALTER TABLE resume_ai_proposal_events
                ADD COLUMN event_sequence INTEGER NOT NULL DEFAULT 0
                """
            )
            connection.execute(
                """
                UPDATE resume_ai_proposal_events AS event
                SET event_sequence = (
                    SELECT COUNT(*)
                    FROM resume_ai_proposal_events AS candidate
                    WHERE candidate.proposal_id = event.proposal_id
                      AND (
                        candidate.created_at < event.created_at
                        OR (
                            candidate.created_at = event.created_at
                            AND candidate.rowid <= event.rowid
                        )
                      )
                )
                """
            )


def verify_resume_product_schema(connection: sqlite3.Connection) -> None:
    existing_tables = {
        str(row[0])
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        )
    }
    missing_tables = sorted(set(_REQUIRED_PRODUCT_COLUMNS) - existing_tables)
    if missing_tables:
        raise RuntimeError(
            "resume product v18 missing tables: " + ", ".join(missing_tables)
        )
    for table_name, required_columns in _REQUIRED_PRODUCT_COLUMNS.items():
        current_columns = {
            str(row[1])
            for row in connection.execute(f"PRAGMA table_info({table_name})")
        }
        missing_columns = sorted(required_columns - current_columns)
        if missing_columns:
            raise RuntimeError(
                f"resume product v18 table {table_name} missing columns: "
                + ", ".join(missing_columns)
            )
    triggers = {
        str(row[0])
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'trigger'"
        )
    }
    missing_triggers = sorted(_REQUIRED_PRODUCT_TRIGGERS - triggers)
    if missing_triggers:
        raise RuntimeError(
            "resume product v18 missing triggers: " + ", ".join(missing_triggers)
        )
    indexes = {
        str(row[0])
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'index'"
        )
    }
    missing_indexes = sorted(_REQUIRED_PRODUCT_INDEXES - indexes)
    if missing_indexes:
        raise RuntimeError(
            "resume product v18 missing indexes: " + ", ".join(missing_indexes)
        )
def apply_resume_product_schema(connection: sqlite3.Connection) -> None:
    """Install the additive tables without changing ``PRAGMA user_version``."""

    _require_base_tables(connection)
    _ensure_draft_v18_binding_columns(connection)
    for trigger_name in _REPLACED_DRAFT_TRIGGERS:
        connection.execute(f"DROP TRIGGER IF EXISTS {trigger_name}")
    for statement in _SCHEMA_STATEMENTS:
        connection.execute(statement)
    verify_resume_product_schema(connection)


def apply_resume_product_schema_v18(connection: sqlite3.Connection) -> None:
    """Apply the formal v18 migration after v17, atomically and idempotently."""

    current_version = int(connection.execute("PRAGMA user_version").fetchone()[0])
    if current_version > RESUME_PRODUCT_SCHEMA_VERSION:
        raise RuntimeError("career database schema is newer than resume product v18")
    if current_version < 17:
        raise RuntimeError("resume product v18 requires career database schema v17")
    connection.execute("SAVEPOINT resume_product_schema_v18")
    try:
        apply_resume_product_schema(connection)
        if _table_exists(connection, "schema_migrations"):
            connection.execute(
                """
                INSERT OR IGNORE INTO schema_migrations(
                    version, migration_name, applied_at
                ) VALUES (?, ?, strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
                """,
                (RESUME_PRODUCT_SCHEMA_VERSION, RESUME_PRODUCT_MIGRATION_NAME),
            )
            migration = connection.execute(
                "SELECT migration_name FROM schema_migrations WHERE version = ?",
                (RESUME_PRODUCT_SCHEMA_VERSION,),
            ).fetchone()
            if (
                migration is None
                or str(migration[0]) != RESUME_PRODUCT_MIGRATION_NAME
            ):
                raise RuntimeError("resume product v18 migration identity mismatch")
        connection.execute(f"PRAGMA user_version = {RESUME_PRODUCT_SCHEMA_VERSION}")
        connection.execute("RELEASE SAVEPOINT resume_product_schema_v18")
    except Exception:
        connection.execute("ROLLBACK TO SAVEPOINT resume_product_schema_v18")
        connection.execute("RELEASE SAVEPOINT resume_product_schema_v18")
        raise


def rollback_resume_product_schema_v18(
    connection: sqlite3.Connection,
    *,
    allow_data_loss: bool = False,
) -> None:
    """Drop only the additive v18 ledger after explicit data-loss approval."""

    if not allow_data_loss:
        raise PermissionError(
            "rolling back resume product v18 discards presentations, immutable artifacts, lineage and proposal audit state"
        )
    current_version = int(connection.execute("PRAGMA user_version").fetchone()[0])
    if current_version != RESUME_PRODUCT_SCHEMA_VERSION:
        raise RuntimeError(
            "resume product v18 rollback requires schema version exactly 18"
        )
    if _table_exists(connection, "schema_migrations"):
        migration = connection.execute(
            "SELECT migration_name FROM schema_migrations WHERE version = ?",
            (RESUME_PRODUCT_SCHEMA_VERSION,),
        ).fetchone()
        if migration is None or str(migration[0]) != RESUME_PRODUCT_MIGRATION_NAME:
            raise RuntimeError("resume product v18 migration identity mismatch")
    connection.execute("SAVEPOINT rollback_resume_product_schema_v18")
    try:
        for table_name in _DROP_ORDER:
            connection.execute(f"DROP TABLE IF EXISTS {table_name}")
        if _table_exists(connection, "schema_migrations"):
            connection.execute(
                "DELETE FROM schema_migrations WHERE version = ?",
                (RESUME_PRODUCT_SCHEMA_VERSION,),
            )
        connection.execute("PRAGMA user_version = 17")
        connection.execute("RELEASE SAVEPOINT rollback_resume_product_schema_v18")
    except Exception:
        connection.execute("ROLLBACK TO SAVEPOINT rollback_resume_product_schema_v18")
        connection.execute("RELEASE SAVEPOINT rollback_resume_product_schema_v18")
        raise
