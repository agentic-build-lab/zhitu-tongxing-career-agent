from __future__ import annotations

from dataclasses import replace
import json
from pathlib import Path
import sqlite3
from typing import Any, Iterable, Mapping
from uuid import uuid4

from .resume_models import ResumeBlock, ResumeContent, resume_content_hash
from .resume_template_registry import (
    ResumeAppearanceSettings,
    ResumeRenderPlan,
    ResumeTemplateRegistry,
)
from .resume_product_models import (
    PreparedResumeProposalApplication,
    ResumeAiProposal,
    ResumePresentation,
    ResumePresentationSettings,
    ResumeProductAuthorizationError,
    ResumeProductConflictError,
    ResumeProductStateError,
    ResumeProposalBlock,
    ResumeProposalBlockDraft,
    ResumeProposalEvent,
    ResumeRenderArtifact,
    ResumeVariantLineage,
    canonical_json,
    public_resume_block,
    utc_now_iso,
)
from .resume_product_schema import verify_resume_product_schema


_AI_ACTORS = frozenset({"deepseek", "zhipu", "codex"})
_PRODUCT_TABLES = frozenset(
    {
        "resume_presentations",
        "resume_render_artifacts",
        "resume_variant_lineage",
        "resume_ai_proposals",
        "resume_ai_proposal_blocks",
        "resume_ai_proposal_events",
    }
)


def _new_identifier(prefix: str) -> str:
    return f"{prefix}:{uuid4().hex}"


def _json_object(value: str, label: str) -> dict[str, Any]:
    try:
        payload = json.loads(value)
    except (TypeError, json.JSONDecodeError) as error:
        raise ResumeProductStateError(f"{label}不是有效JSON") from error
    if not isinstance(payload, dict):
        raise ResumeProductStateError(f"{label}必须是JSON对象")
    return payload


def _json_list(value: str, label: str) -> list[Any]:
    try:
        payload = json.loads(value)
    except (TypeError, json.JSONDecodeError) as error:
        raise ResumeProductStateError(f"{label}不是有效JSON") from error
    if not isinstance(payload, list):
        raise ResumeProductStateError(f"{label}必须是JSON数组")
    return payload


class ResumeProductRepository:
    """Standalone v18 persistence boundary for resume product state.

    The repository intentionally accepts a database path instead of a CareerStore.
    That keeps the migration independently testable and prevents the v18 approval
    contract from being bypassed by older store methods during staged rollout.
    """

    def __init__(
        self,
        database_path: Path | str,
        *,
        template_registry: ResumeTemplateRegistry | None = None,
    ) -> None:
        self.database_path = Path(database_path)
        self.template_registry = template_registry or ResumeTemplateRegistry()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database_path, timeout=10)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 10000")
        return connection

    def verify_schema(self) -> None:
        with self._connect() as connection:
            try:
                verify_resume_product_schema(connection)
                migration = connection.execute(
                    """
                    SELECT migration_name FROM schema_migrations
                    WHERE version = 18
                    """
                ).fetchone()
            except (RuntimeError, sqlite3.DatabaseError) as error:
                raise ResumeProductStateError(str(error)) from error
        if migration is None or str(migration[0]) != (
            "resume_presentations_artifacts_lineage_and_ai_proposal_ledger"
        ):
            raise ResumeProductStateError(
                "resume product v18 migration identity is missing or invalid"
            )

    def _render_plan(
        self,
        content: ResumeContent,
        settings: ResumePresentationSettings,
    ) -> ResumeRenderPlan:
        plan = self.template_registry.build_render_plan(
            content,
            ResumeAppearanceSettings(
                template_id=settings.template_id,
                font_size_pt=settings.font_size_pt,
                density=settings.density,
                theme_color=settings.theme_color,
                photo_enabled=settings.photo_enabled,
            ),
        )
        if plan.presentation_mode != settings.mode:
            raise ResumeProductStateError(
                "展示模式必须与模板注册表的ATS能力保持一致"
            )
        return plan

    @staticmethod
    def _load_revision(
        connection: sqlite3.Connection, revision_id: str
    ) -> tuple[sqlite3.Row, ResumeContent, dict[str, Any]]:
        row = connection.execute(
            """
            SELECT revision_id, resume_id, parent_revision_id, version,
                   content_json, content_hash, candidate_facts_fingerprint,
                   opportunity_source_fingerprint,
                   analysis_context_fingerprint, status,
                   approved_content_hash,
                   approved_candidate_facts_fingerprint,
                   approved_opportunity_source_fingerprint,
                   approved_analysis_context_fingerprint,
                   approved_at
            FROM resume_revisions
            WHERE revision_id = ?
            """,
            (revision_id,),
        ).fetchone()
        if row is None:
            raise KeyError(f"resume revision not found: {revision_id}")
        raw_content = _json_object(str(row["content_json"]), "简历修订内容")
        content = ResumeContent.from_dict(raw_content)
        if resume_content_hash(content) != str(row["content_hash"]):
            raise ResumeProductStateError("简历修订内容哈希与存储绑定不一致")
        return row, content, raw_content

    @staticmethod
    def _require_approved_revision_binding(
        connection: sqlite3.Connection,
        *,
        revision_id: str,
        require_current_head: bool = True,
    ) -> sqlite3.Row:
        row = connection.execute(
            """
            SELECT revision_id, resume_id, content_hash,
                   candidate_facts_fingerprint,
                   opportunity_source_fingerprint,
                   analysis_context_fingerprint, status,
                   approved_content_hash,
                   approved_candidate_facts_fingerprint,
                   approved_opportunity_source_fingerprint,
                   approved_analysis_context_fingerprint,
                   approved_at
            FROM resume_revisions
            WHERE revision_id = ?
            """,
            (revision_id,),
        ).fetchone()
        if row is None:
            raise KeyError(f"resume revision not found: {revision_id}")
        approved = (
            str(row["status"]) == "approved"
            and str(row["approved_content_hash"]) == str(row["content_hash"])
            and str(row["approved_candidate_facts_fingerprint"])
            == str(row["candidate_facts_fingerprint"])
            and str(row["approved_opportunity_source_fingerprint"])
            == str(row["opportunity_source_fingerprint"])
            and str(row["approved_analysis_context_fingerprint"])
            == str(row["analysis_context_fingerprint"])
            and bool(str(row["approved_at"]).strip())
        )
        if not approved:
            raise ResumeProductAuthorizationError(
                "正式简历展示和产物必须绑定已批准且指纹仍一致的内容修订"
            )
        if require_current_head:
            ResumeProductRepository._require_current_head(
                connection,
                resume_id=str(row["resume_id"]),
                revision_id=revision_id,
            )
        return row

    @staticmethod
    def _require_current_head(
        connection: sqlite3.Connection,
        *,
        resume_id: str,
        revision_id: str,
    ) -> None:
        row = connection.execute(
            "SELECT head_revision_id FROM resume_documents WHERE resume_id = ?",
            (resume_id,),
        ).fetchone()
        if row is None:
            raise KeyError(f"resume document not found: {resume_id}")
        current = str(row["head_revision_id"])
        if current != revision_id:
            raise ResumeProductConflictError("resume head", revision_id, current)

    @staticmethod
    def _presentation_from_row(row: sqlite3.Row) -> ResumePresentation:
        presentation = ResumePresentation(
            presentation_id=str(row["presentation_id"]),
            resume_revision_id=str(row["resume_revision_id"]),
            resume_id=str(row["resume_id"]),
            source_content_hash=str(row["source_content_hash"]),
            settings=ResumePresentationSettings(
                mode=str(row["mode"]),
                template_id=str(row["template_id"]),
                font_size_pt=float(row["font_size_pt"]),
                density=str(row["density"]),
                theme_color=str(row["theme_color"]),
                photo_enabled=bool(row["photo_enabled"]),
            ),
            status=str(row["status"]),
            revision=int(row["revision"]),
            render_fingerprint=str(row["render_fingerprint"]),
            created_by=str(row["created_by"]),
            approved_render_fingerprint=str(
                row["approved_render_fingerprint"]
            ),
            approved_by=str(row["approved_by"]),
            approved_at=str(row["approved_at"]),
            created_at=str(row["created_at"]),
            updated_at=str(row["updated_at"]),
        )
        presentation.validate()
        return presentation

    @staticmethod
    def _artifact_from_row(row: sqlite3.Row) -> ResumeRenderArtifact:
        artifact = ResumeRenderArtifact(
            artifact_id=str(row["artifact_id"]),
            presentation_id=str(row["presentation_id"]),
            presentation_revision=int(row["presentation_revision"]),
            resume_revision_id=str(row["resume_revision_id"]),
            resume_id=str(row["resume_id"]),
            mode=str(row["mode"]),
            template_id=str(row["template_id"]),
            source_content_hash=str(row["source_content_hash"]),
            render_fingerprint=str(row["render_fingerprint"]),
            artifact_kind=str(row["artifact_kind"]),
            artifact_state=str(row["artifact_state"]),
            artifact_sha256=str(row["artifact_sha256"]),
            text_sha256=str(row["text_sha256"]),
            byte_size=int(row["byte_size"]),
            page_count=int(row["page_count"]),
            ordered_block_ids=[
                str(value)
                for value in _json_list(
                    str(row["ordered_block_ids_json"]), "渲染内容块顺序"
                )
            ],
            fact_refs=[
                str(value)
                for value in _json_list(str(row["fact_refs_json"]), "渲染事实引用")
            ],
            created_by=str(row["created_by"]),
            metadata=_json_object(str(row["metadata_json"]), "渲染元数据"),
            created_at=str(row["created_at"]),
        )
        artifact.validate()
        return artifact

    @staticmethod
    def _lineage_from_row(row: sqlite3.Row) -> ResumeVariantLineage:
        lineage = ResumeVariantLineage(
            resume_id=str(row["resume_id"]),
            initial_revision_id=str(row["initial_revision_id"]),
            source_master_revision_id=str(row["source_master_revision_id"]),
            source_master_content_hash=str(row["source_master_content_hash"]),
            source_candidate_facts_fingerprint=str(
                row["source_candidate_facts_fingerprint"]
            ),
            fingerprint=str(row["fingerprint"]),
            created_by=str(row["created_by"]),
            created_at=str(row["created_at"]),
        )
        lineage.validate()
        return lineage

    @staticmethod
    def _proposal_from_row(row: sqlite3.Row) -> ResumeAiProposal:
        proposal = ResumeAiProposal(
            proposal_id=str(row["proposal_id"]),
            base_revision_id=str(row["base_revision_id"]),
            resume_id=str(row["resume_id"]),
            base_content_hash=str(row["base_content_hash"]),
            base_candidate_facts_fingerprint=str(
                row["base_candidate_facts_fingerprint"]
            ),
            base_opportunity_source_fingerprint=str(
                row["base_opportunity_source_fingerprint"]
            ),
            base_analysis_context_fingerprint=str(
                row["base_analysis_context_fingerprint"]
            ),
            provider=str(row["provider"]),
            model=str(row["model"]),
            context_fingerprint=str(row["context_fingerprint"]),
            status=str(row["status"]),
            revision=int(row["revision"]),
            applied_revision_id=str(row["applied_revision_id"]),
            applied_content_hash=str(row["applied_content_hash"]),
            applied_by=str(row["applied_by"]),
            applied_at=str(row["applied_at"]),
            created_at=str(row["created_at"]),
            updated_at=str(row["updated_at"]),
        )
        proposal.validate()
        return proposal

    @staticmethod
    def _proposal_block_from_row(row: sqlite3.Row) -> ResumeProposalBlock:
        before_payload = _json_object(
            str(row["before_block_json"]), "提案原始内容块"
        )
        before = None if before_payload == {} else before_payload
        draft = ResumeProposalBlockDraft(
            block_id=str(row["block_id"]),
            operation=str(row["operation"]),
            base_ordinal=int(row["base_ordinal"]),
            proposed_ordinal=int(row["proposed_ordinal"]),
            before_block=before,
            proposed_block=_json_object(
                str(row["proposed_block_json"]), "提案目标内容块"
            ),
            reason=str(row["reasoning"]),
            candidate_fact_refs=[
                str(value)
                for value in _json_list(
                    str(row["candidate_fact_refs_json"]), "候选人事实引用"
                )
            ],
            job_requirement_refs=[
                str(value)
                for value in _json_list(
                    str(row["job_requirement_refs_json"]), "JD要求引用"
                )
            ],
            company_evidence_refs=[
                str(value)
                for value in _json_list(
                    str(row["company_evidence_refs_json"]), "企业证据引用"
                )
            ],
        )
        block = ResumeProposalBlock(
            proposal_id=str(row["proposal_id"]),
            draft=draft,
            decision=str(row["decision"]),
            decision_revision=int(row["decision_revision"]),
            decided_by=str(row["decided_by"]),
            decision_note=str(row["decision_note"]),
            decided_at=str(row["decided_at"]),
        )
        block.validate()
        return block

    @staticmethod
    def _proposal_event_from_row(row: sqlite3.Row) -> ResumeProposalEvent:
        event = ResumeProposalEvent(
            event_id=str(row["event_id"]),
            proposal_id=str(row["proposal_id"]),
            event_sequence=int(row["event_sequence"]),
            block_id=str(row["block_id"]),
            action=str(row["action"]),
            actor=str(row["actor"]),
            from_status=str(row["from_status"]),
            to_status=str(row["to_status"]),
            from_revision=int(row["from_revision"]),
            to_revision=int(row["to_revision"]),
            metadata=_json_object(str(row["metadata_json"]), "提案事件元数据"),
            created_at=str(row["created_at"]),
        )
        event.validate()
        return event

    @staticmethod
    def _append_event(
        connection: sqlite3.Connection,
        *,
        proposal_id: str,
        block_id: str = "",
        action: str,
        actor: str,
        from_status: str,
        to_status: str,
        from_revision: int,
        to_revision: int,
        metadata: Mapping[str, Any] | None = None,
        created_at: str | None = None,
    ) -> ResumeProposalEvent:
        event_sequence = int(
            connection.execute(
                """
                SELECT COALESCE(MAX(event_sequence), 0) + 1
                FROM resume_ai_proposal_events
                WHERE proposal_id = ?
                """,
                (proposal_id,),
            ).fetchone()[0]
        )
        event = ResumeProposalEvent(
            event_id=_new_identifier("resume-proposal-event"),
            proposal_id=proposal_id,
            event_sequence=event_sequence,
            block_id=block_id,
            action=action,
            actor=actor,
            from_status=from_status,
            to_status=to_status,
            from_revision=from_revision,
            to_revision=to_revision,
            metadata=dict(metadata or {}),
            created_at=created_at or utc_now_iso(),
        )
        event.validate()
        connection.execute(
            """
            INSERT INTO resume_ai_proposal_events(
                event_id, proposal_id, event_sequence, block_id, action, actor,
                from_status, to_status, from_revision, to_revision,
                metadata_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                event.event_id,
                event.proposal_id,
                event.event_sequence,
                event.block_id,
                event.action,
                event.actor,
                event.from_status,
                event.to_status,
                event.from_revision,
                event.to_revision,
                canonical_json(event.metadata),
                event.created_at,
            ),
        )
        return event

    def create_presentation(
        self,
        *,
        resume_revision_id: str,
        settings: ResumePresentationSettings,
        actor: str = "user",
        presentation_id: str = "",
    ) -> ResumePresentation:
        settings.validate()
        now = utc_now_iso()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            revision, content, _ = self._load_revision(connection, resume_revision_id)
            if settings.template_id != content.template_id:
                raise ResumeProductStateError(
                    "展示模板必须来自绑定修订，不能在presentation层更换模板"
                )
            plan = self._render_plan(content, settings)
            if plan.source_content_hash != str(revision["content_hash"]):
                raise ResumeProductStateError(
                    "展示计划内容哈希与绑定修订不一致"
                )
            fingerprint = plan.render_fingerprint
            presentation = ResumePresentation(
                presentation_id=presentation_id or _new_identifier("resume-presentation"),
                resume_revision_id=resume_revision_id,
                resume_id=str(revision["resume_id"]),
                source_content_hash=str(revision["content_hash"]),
                settings=settings,
                status="draft",
                revision=1,
                render_fingerprint=fingerprint,
                created_by=actor,
                created_at=now,
                updated_at=now,
            )
            presentation.validate()
            connection.execute(
                """
                INSERT INTO resume_presentations(
                    presentation_id, resume_revision_id, resume_id, mode,
                    template_id, source_content_hash, font_size_pt, density,
                    theme_color, photo_enabled, status, revision,
                    render_fingerprint, created_by,
                    approved_render_fingerprint, approved_by, approved_at,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', '', '', ?, ?)
                """,
                (
                    presentation.presentation_id,
                    presentation.resume_revision_id,
                    presentation.resume_id,
                    settings.mode,
                    settings.template_id,
                    presentation.source_content_hash,
                    float(settings.font_size_pt),
                    settings.density,
                    settings.theme_color,
                    int(settings.photo_enabled),
                    presentation.status,
                    presentation.revision,
                    presentation.render_fingerprint,
                    presentation.created_by,
                    now,
                    now,
                ),
            )
        return presentation

    def get_presentation(self, presentation_id: str) -> ResumePresentation:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM resume_presentations WHERE presentation_id = ?",
                (presentation_id,),
            ).fetchone()
        if row is None:
            raise KeyError(f"resume presentation not found: {presentation_id}")
        return self._presentation_from_row(row)

    def get_presentation_for_revision(
        self, *, resume_revision_id: str, mode: str
    ) -> ResumePresentation | None:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT * FROM resume_presentations
                WHERE resume_revision_id = ? AND mode = ?
                """,
                (resume_revision_id, mode),
            ).fetchone()
        return self._presentation_from_row(row) if row is not None else None

    def save_presentation(
        self,
        presentation_id: str,
        *,
        settings: ResumePresentationSettings,
        expected_revision: int,
        actor: str = "user",
    ) -> ResumePresentation:
        del actor  # Any valid creator may edit a draft; approval remains user-only.
        settings.validate()
        now = utc_now_iso()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM resume_presentations WHERE presentation_id = ?",
                (presentation_id,),
            ).fetchone()
            if row is None:
                raise KeyError(f"resume presentation not found: {presentation_id}")
            current = self._presentation_from_row(row)
            if current.revision != expected_revision:
                raise ResumeProductConflictError(
                    "resume presentation", expected_revision, current.revision
                )
            if (
                settings.mode != current.settings.mode
                or settings.template_id != current.settings.template_id
            ):
                raise ResumeProductStateError(
                    "presentation模式和修订模板是不可变绑定"
                )
            _revision, content, _raw = self._load_revision(
                connection,
                current.resume_revision_id,
            )
            plan = self._render_plan(content, settings)
            if plan.source_content_hash != current.source_content_hash:
                raise ResumeProductStateError(
                    "展示计划内容哈希与绑定修订不一致"
                )
            fingerprint = plan.render_fingerprint
            cursor = connection.execute(
                """
                UPDATE resume_presentations
                SET font_size_pt = ?, density = ?, theme_color = ?,
                    photo_enabled = ?, status = 'draft',
                    revision = revision + 1, render_fingerprint = ?,
                    approved_render_fingerprint = '', approved_by = '',
                    approved_at = '', updated_at = ?
                WHERE presentation_id = ? AND revision = ?
                """,
                (
                    float(settings.font_size_pt),
                    settings.density,
                    settings.theme_color,
                    int(settings.photo_enabled),
                    fingerprint,
                    now,
                    presentation_id,
                    expected_revision,
                ),
            )
            if cursor.rowcount != 1:
                fresh = connection.execute(
                    "SELECT revision FROM resume_presentations WHERE presentation_id = ?",
                    (presentation_id,),
                ).fetchone()
                raise ResumeProductConflictError(
                    "resume presentation",
                    expected_revision,
                    None if fresh is None else int(fresh["revision"]),
                )
            updated = connection.execute(
                "SELECT * FROM resume_presentations WHERE presentation_id = ?",
                (presentation_id,),
            ).fetchone()
        assert updated is not None
        return self._presentation_from_row(updated)

    def approve_presentation(
        self,
        presentation_id: str,
        *,
        expected_revision: int,
        expected_render_fingerprint: str,
        actor: str = "user",
    ) -> ResumePresentation:
        if actor != "user":
            raise ResumeProductAuthorizationError(
                "AI或系统不能批准简历展示，必须由用户批准"
            )
        now = utc_now_iso()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM resume_presentations WHERE presentation_id = ?",
                (presentation_id,),
            ).fetchone()
            if row is None:
                raise KeyError(f"resume presentation not found: {presentation_id}")
            current = self._presentation_from_row(row)
            if current.revision != expected_revision:
                raise ResumeProductConflictError(
                    "resume presentation", expected_revision, current.revision
                )
            if current.render_fingerprint != expected_render_fingerprint:
                raise ResumeProductConflictError(
                    "resume render fingerprint",
                    expected_render_fingerprint,
                    current.render_fingerprint,
                )
            approved_revision = self._require_approved_revision_binding(
                connection,
                revision_id=current.resume_revision_id,
            )
            if str(approved_revision["content_hash"]) != current.source_content_hash:
                raise ResumeProductStateError(
                    "简历展示内容哈希与已批准内容修订不一致"
                )
            cursor = connection.execute(
                """
                UPDATE resume_presentations
                SET status = 'approved', revision = revision + 1,
                    approved_render_fingerprint = render_fingerprint,
                    approved_by = 'user', approved_at = ?, updated_at = ?
                WHERE presentation_id = ? AND revision = ?
                  AND render_fingerprint = ?
                """,
                (
                    now,
                    now,
                    presentation_id,
                    expected_revision,
                    expected_render_fingerprint,
                ),
            )
            if cursor.rowcount != 1:
                raise ResumeProductConflictError(
                    "resume presentation", expected_revision, "changed"
                )
            updated = connection.execute(
                "SELECT * FROM resume_presentations WHERE presentation_id = ?",
                (presentation_id,),
            ).fetchone()
        assert updated is not None
        return self._presentation_from_row(updated)

    def record_render_artifact(
        self, artifact: ResumeRenderArtifact
    ) -> ResumeRenderArtifact:
        artifact.validate()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM resume_presentations WHERE presentation_id = ?",
                (artifact.presentation_id,),
            ).fetchone()
            if row is None:
                raise KeyError(
                    f"resume presentation not found: {artifact.presentation_id}"
                )
            presentation = self._presentation_from_row(row)
            exact_binding = (
                artifact.presentation_revision == presentation.revision
                and artifact.resume_revision_id == presentation.resume_revision_id
                and artifact.resume_id == presentation.resume_id
                and artifact.mode == presentation.settings.mode
                and artifact.template_id == presentation.settings.template_id
                and artifact.source_content_hash == presentation.source_content_hash
                and artifact.render_fingerprint == presentation.render_fingerprint
            )
            if not exact_binding:
                raise ResumeProductConflictError(
                    "render artifact presentation binding",
                    presentation.render_fingerprint,
                    artifact.render_fingerprint,
                )
            _, content, _ = self._load_revision(
                connection, presentation.resume_revision_id
            )
            plan = self._render_plan(content, presentation.settings)
            if plan.render_fingerprint != presentation.render_fingerprint:
                raise ResumeProductStateError(
                    "持久展示与当前模板注册表渲染计划不一致"
                )
            expected_order = [str(block["blockId"]) for block in plan.blocks]
            expected_refs = list(plan.fact_refs)
            if artifact.ordered_block_ids != expected_order:
                raise ResumeProductStateError(
                    "渲染产物内容块顺序必须与绑定修订完全一致"
                )
            if artifact.fact_refs != expected_refs:
                raise ResumeProductStateError(
                    "渲染产物事实引用必须与绑定修订可见内容完全一致"
                )
            if artifact.artifact_state == "formal" and (
                presentation.status != "approved"
                or presentation.approved_render_fingerprint
                != presentation.render_fingerprint
            ):
                raise ResumeProductAuthorizationError(
                    "正式渲染产物必须绑定用户批准的精确渲染指纹"
                )
            if artifact.artifact_state == "formal":
                approved_revision = self._require_approved_revision_binding(
                    connection,
                    revision_id=presentation.resume_revision_id,
                )
                if (
                    str(approved_revision["content_hash"])
                    != presentation.source_content_hash
                ):
                    raise ResumeProductStateError(
                        "正式渲染产物与已批准内容修订不一致"
                    )
            connection.execute(
                """
                INSERT INTO resume_render_artifacts(
                    artifact_id, presentation_id, presentation_revision,
                    resume_revision_id, resume_id, mode, template_id,
                    source_content_hash, render_fingerprint, artifact_kind,
                    artifact_state, artifact_sha256, text_sha256, byte_size,
                    page_count, ordered_block_ids_json, fact_refs_json,
                    created_by, metadata_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    artifact.artifact_id,
                    artifact.presentation_id,
                    artifact.presentation_revision,
                    artifact.resume_revision_id,
                    artifact.resume_id,
                    artifact.mode,
                    artifact.template_id,
                    artifact.source_content_hash,
                    artifact.render_fingerprint,
                    artifact.artifact_kind,
                    artifact.artifact_state,
                    artifact.artifact_sha256,
                    artifact.text_sha256,
                    artifact.byte_size,
                    artifact.page_count,
                    canonical_json(artifact.ordered_block_ids),
                    canonical_json(artifact.fact_refs),
                    artifact.created_by,
                    canonical_json(artifact.metadata),
                    artifact.created_at,
                ),
            )
        return artifact

    def get_render_artifact(self, artifact_id: str) -> ResumeRenderArtifact:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM resume_render_artifacts WHERE artifact_id = ?",
                (artifact_id,),
            ).fetchone()
        if row is None:
            raise KeyError(f"resume render artifact not found: {artifact_id}")
        return self._artifact_from_row(row)

    def list_render_artifacts(
        self, presentation_id: str
    ) -> list[ResumeRenderArtifact]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT * FROM resume_render_artifacts
                WHERE presentation_id = ?
                ORDER BY created_at, artifact_id
                """,
                (presentation_id,),
            ).fetchall()
        return [self._artifact_from_row(row) for row in rows]

    def record_variant_lineage(
        self, lineage: ResumeVariantLineage
    ) -> ResumeVariantLineage:
        lineage.validate()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                """
                INSERT INTO resume_variant_lineage(
                    resume_id, initial_revision_id, source_master_revision_id,
                    source_master_content_hash,
                    source_candidate_facts_fingerprint, fingerprint,
                    created_by, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    lineage.resume_id,
                    lineage.initial_revision_id,
                    lineage.source_master_revision_id,
                    lineage.source_master_content_hash,
                    lineage.source_candidate_facts_fingerprint,
                    lineage.fingerprint,
                    lineage.created_by,
                    lineage.created_at,
                ),
            )
        return lineage

    def get_variant_lineage(self, resume_id: str) -> ResumeVariantLineage | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM resume_variant_lineage WHERE resume_id = ?",
                (resume_id,),
            ).fetchone()
        return self._lineage_from_row(row) if row is not None else None

    @staticmethod
    def _validate_proposal_draft(
        draft: ResumeProposalBlockDraft,
        *,
        base_by_id: dict[str, tuple[int, dict[str, Any]]],
        legal_candidate_refs: set[str],
        valid_job_requirement_refs: set[str],
        valid_company_evidence_refs: set[str],
    ) -> None:
        draft.validate()
        if not set(draft.candidate_fact_refs) <= legal_candidate_refs:
            invented = sorted(set(draft.candidate_fact_refs) - legal_candidate_refs)
            raise ResumeProductStateError(
                "AI简历提案引用了未绑定的候选人事实: " + ", ".join(invented)
            )
        if not set(draft.job_requirement_refs) <= valid_job_requirement_refs:
            unknown = sorted(
                set(draft.job_requirement_refs) - valid_job_requirement_refs
            )
            raise ResumeProductStateError(
                "AI简历提案引用了未知JD要求: " + ", ".join(unknown)
            )
        if not set(draft.company_evidence_refs) <= valid_company_evidence_refs:
            unknown = sorted(
                set(draft.company_evidence_refs) - valid_company_evidence_refs
            )
            raise ResumeProductStateError(
                "AI简历提案引用了未知企业证据: " + ", ".join(unknown)
            )

        current = base_by_id.get(draft.block_id)
        proposed = public_resume_block(draft.proposed_block)
        before = (
            public_resume_block(draft.before_block)
            if draft.before_block is not None
            else None
        )
        if draft.operation == "add":
            if current is not None:
                raise ResumeProductStateError("新增提案不能复用现有内容块标识")
            return
        if current is None:
            raise ResumeProductStateError("非新增提案必须绑定现有内容块")
        base_ordinal, base_block = current
        if draft.base_ordinal != base_ordinal or before != base_block:
            raise ResumeProductConflictError(
                f"resume proposal block {draft.block_id}", base_block, before
            )
        if proposed["blockId"] != base_block["blockId"]:
            raise ResumeProductStateError("提案不能替换内容块标识")
        if proposed["sectionKind"] != base_block["sectionKind"]:
            raise ResumeProductStateError("提案不能跨章节替换内容块")

        if draft.operation == "reorder":
            if proposed != base_block or draft.proposed_ordinal == base_ordinal:
                raise ResumeProductStateError("reorder只能更改内容块顺序")
        elif draft.operation == "hide":
            expected = dict(base_block)
            expected["visible"] = False
            if not base_block["visible"] or proposed != expected:
                raise ResumeProductStateError("hide只能隐藏原本可见的内容块")
        elif draft.operation == "rewrite":
            if proposed == base_block and draft.proposed_ordinal == base_ordinal:
                raise ResumeProductStateError("rewrite必须产生实际内容或顺序变化")

    def create_ai_proposal(
        self,
        *,
        base_revision_id: str,
        provider: str,
        model: str,
        context_fingerprint: str,
        blocks: Iterable[ResumeProposalBlockDraft],
        valid_candidate_fact_refs: Iterable[str] = (),
        valid_job_requirement_refs: Iterable[str] = (),
        valid_company_evidence_refs: Iterable[str] = (),
        proposal_id: str = "",
    ) -> ResumeAiProposal:
        if provider not in _AI_ACTORS:
            raise ResumeProductAuthorizationError(
                "AI简历提案只能由登记的AI provider创建"
            )
        drafts = list(blocks)
        if not drafts:
            raise ResumeProductStateError("AI简历提案至少需要一个逐块建议")
        if len({draft.block_id for draft in drafts}) != len(drafts):
            raise ResumeProductStateError("同一提案每个内容块只能有一条推理记录")
        requirement_refs = set(valid_job_requirement_refs)
        evidence_refs = set(valid_company_evidence_refs)
        supplied_candidate_refs = set(valid_candidate_fact_refs)
        if any(
            not isinstance(reference, str)
            or not reference.startswith(("profile:", "claim:"))
            for reference in supplied_candidate_refs
        ):
            raise ResumeProductStateError(
                "AI简历提案合法候选人事实只能来自profile或已确认claim"
            )
        now = utc_now_iso()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            revision, content, _ = self._load_revision(connection, base_revision_id)
            resume_id = str(revision["resume_id"])
            self._require_current_head(
                connection, resume_id=resume_id, revision_id=base_revision_id
            )
            if any(
                block.fact_state == "fact_review_required"
                for block in content.blocks
            ):
                raise ResumeProductStateError(
                    "AI简历提案不能基于仍待事实核对的内容修订"
                )
            base_by_id = {
                block.block_id: (ordinal, public_resume_block(block.to_dict()))
                for ordinal, block in enumerate(content.blocks)
            }
            legal_candidate_refs = supplied_candidate_refs | {
                reference
                for block in content.blocks
                for reference in block.fact_refs
                if reference.startswith(("profile:", "claim:"))
            }
            for draft in drafts:
                self._validate_proposal_draft(
                    draft,
                    base_by_id=base_by_id,
                    legal_candidate_refs=legal_candidate_refs,
                    valid_job_requirement_refs=requirement_refs,
                    valid_company_evidence_refs=evidence_refs,
                )
            proposal = ResumeAiProposal(
                proposal_id=proposal_id or _new_identifier("resume-proposal"),
                base_revision_id=base_revision_id,
                resume_id=resume_id,
                base_content_hash=str(revision["content_hash"]),
                base_candidate_facts_fingerprint=str(
                    revision["candidate_facts_fingerprint"]
                ),
                base_opportunity_source_fingerprint=str(
                    revision["opportunity_source_fingerprint"]
                ),
                base_analysis_context_fingerprint=str(
                    revision["analysis_context_fingerprint"]
                ),
                provider=provider,
                model=model,
                context_fingerprint=context_fingerprint,
                status="pending",
                revision=1,
                created_at=now,
                updated_at=now,
            )
            proposal.validate()
            connection.execute(
                """
                INSERT INTO resume_ai_proposals(
                    proposal_id, base_revision_id, resume_id, base_content_hash,
                    base_candidate_facts_fingerprint,
                    base_opportunity_source_fingerprint,
                    base_analysis_context_fingerprint,
                    provider, model, context_fingerprint, status, revision,
                    applied_revision_id, applied_content_hash, applied_by,
                    applied_at, created_at, updated_at
                ) VALUES (
                    ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', 1,
                    '', '', '', '', ?, ?
                )
                """,
                (
                    proposal.proposal_id,
                    proposal.base_revision_id,
                    proposal.resume_id,
                    proposal.base_content_hash,
                    proposal.base_candidate_facts_fingerprint,
                    proposal.base_opportunity_source_fingerprint,
                    proposal.base_analysis_context_fingerprint,
                    proposal.provider,
                    proposal.model,
                    proposal.context_fingerprint,
                    now,
                    now,
                ),
            )
            for draft in drafts:
                connection.execute(
                    """
                    INSERT INTO resume_ai_proposal_blocks(
                        proposal_id, block_id, operation, base_ordinal,
                        proposed_ordinal, before_block_json,
                        proposed_block_json, reasoning,
                        candidate_fact_refs_json, job_requirement_refs_json,
                        company_evidence_refs_json, decision,
                        decision_revision, decided_by, decision_note, decided_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', 1, '', '', '')
                    """,
                    (
                        proposal.proposal_id,
                        draft.block_id,
                        draft.operation,
                        draft.base_ordinal,
                        draft.proposed_ordinal,
                        canonical_json(draft.before_block or {}),
                        canonical_json(draft.proposed_block),
                        draft.reason.strip(),
                        canonical_json(draft.candidate_fact_refs),
                        canonical_json(draft.job_requirement_refs),
                        canonical_json(draft.company_evidence_refs),
                    ),
                )
            self._append_event(
                connection,
                proposal_id=proposal.proposal_id,
                action="created",
                actor=provider,
                from_status="",
                to_status="pending",
                from_revision=0,
                to_revision=1,
                metadata={"blockCount": len(drafts)},
                created_at=now,
            )
        return proposal

    def get_ai_proposal(self, proposal_id: str) -> ResumeAiProposal:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM resume_ai_proposals WHERE proposal_id = ?",
                (proposal_id,),
            ).fetchone()
        if row is None:
            raise KeyError(f"AI resume proposal not found: {proposal_id}")
        return self._proposal_from_row(row)

    def list_proposal_blocks(self, proposal_id: str) -> list[ResumeProposalBlock]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT * FROM resume_ai_proposal_blocks
                WHERE proposal_id = ?
                ORDER BY proposed_ordinal, block_id
                """,
                (proposal_id,),
            ).fetchall()
        return [self._proposal_block_from_row(row) for row in rows]

    def list_proposal_events(self, proposal_id: str) -> list[ResumeProposalEvent]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT * FROM resume_ai_proposal_events
                WHERE proposal_id = ?
                ORDER BY event_sequence
                """,
                (proposal_id,),
            ).fetchall()
        return [self._proposal_event_from_row(row) for row in rows]

    def decide_proposal_block(
        self,
        proposal_id: str,
        block_id: str,
        *,
        decision: str,
        expected_proposal_revision: int,
        expected_block_revision: int,
        actor: str = "user",
        note: str = "",
    ) -> tuple[ResumeAiProposal, ResumeProposalBlock]:
        if actor != "user":
            raise ResumeProductAuthorizationError(
                "AI不能接受或拒绝自己的提案内容块"
            )
        if decision not in {"accepted", "rejected"}:
            raise ValueError("用户决定必须是accepted或rejected")
        now = utc_now_iso()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            proposal_row = connection.execute(
                "SELECT * FROM resume_ai_proposals WHERE proposal_id = ?",
                (proposal_id,),
            ).fetchone()
            if proposal_row is None:
                raise KeyError(f"AI resume proposal not found: {proposal_id}")
            proposal = self._proposal_from_row(proposal_row)
            if proposal.status == "applied":
                raise ResumeProductStateError("已应用提案的用户决定不可再修改")
            if proposal.revision != expected_proposal_revision:
                raise ResumeProductConflictError(
                    "AI resume proposal",
                    expected_proposal_revision,
                    proposal.revision,
                )
            block_row = connection.execute(
                """
                SELECT * FROM resume_ai_proposal_blocks
                WHERE proposal_id = ? AND block_id = ?
                """,
                (proposal_id, block_id),
            ).fetchone()
            if block_row is None:
                raise KeyError(f"AI resume proposal block not found: {block_id}")
            block = self._proposal_block_from_row(block_row)
            if block.decision_revision != expected_block_revision:
                raise ResumeProductConflictError(
                    "AI resume proposal block",
                    expected_block_revision,
                    block.decision_revision,
                )
            validated_block = replace(
                block,
                decision=decision,
                decision_revision=expected_block_revision + 1,
                decided_by="user",
                decision_note=note.strip(),
                decided_at=now,
            )
            validated_block.validate()
            cursor = connection.execute(
                """
                UPDATE resume_ai_proposal_blocks
                SET decision = ?, decision_revision = decision_revision + 1,
                    decided_by = 'user', decision_note = ?, decided_at = ?
                WHERE proposal_id = ? AND block_id = ?
                  AND decision_revision = ?
                """,
                (
                    decision,
                    validated_block.decision_note.strip(),
                    now,
                    proposal_id,
                    block_id,
                    expected_block_revision,
                ),
            )
            if cursor.rowcount != 1:
                raise ResumeProductConflictError(
                    "AI resume proposal block", expected_block_revision, "changed"
                )
            pending_count = int(
                connection.execute(
                    """
                    SELECT COUNT(*) FROM resume_ai_proposal_blocks
                    WHERE proposal_id = ? AND decision = 'pending'
                    """,
                    (proposal_id,),
                ).fetchone()[0]
            )
            next_status = "ready_to_apply" if pending_count == 0 else "pending"
            cursor = connection.execute(
                """
                UPDATE resume_ai_proposals
                SET status = ?, revision = revision + 1, updated_at = ?
                WHERE proposal_id = ? AND revision = ?
                """,
                (next_status, now, proposal_id, expected_proposal_revision),
            )
            if cursor.rowcount != 1:
                raise ResumeProductConflictError(
                    "AI resume proposal", expected_proposal_revision, "changed"
                )
            next_revision = expected_proposal_revision + 1
            self._append_event(
                connection,
                proposal_id=proposal_id,
                block_id=block_id,
                action="block_decided",
                actor="user",
                from_status=proposal.status,
                to_status=next_status,
                from_revision=expected_proposal_revision,
                to_revision=next_revision,
                metadata={
                    "decision": decision,
                    "decisionRevision": expected_block_revision + 1,
                    "note": validated_block.decision_note.strip(),
                },
                created_at=now,
            )
            if proposal.status == "pending" and next_status == "ready_to_apply":
                self._append_event(
                    connection,
                    proposal_id=proposal_id,
                    action="ready_to_apply",
                    actor="user",
                    from_status="ready_to_apply",
                    to_status="ready_to_apply",
                    from_revision=next_revision,
                    to_revision=next_revision,
                    metadata={"pendingBlockCount": 0},
                    created_at=now,
                )
            updated_proposal_row = connection.execute(
                "SELECT * FROM resume_ai_proposals WHERE proposal_id = ?",
                (proposal_id,),
            ).fetchone()
            updated_block_row = connection.execute(
                """
                SELECT * FROM resume_ai_proposal_blocks
                WHERE proposal_id = ? AND block_id = ?
                """,
                (proposal_id, block_id),
            ).fetchone()
        assert updated_proposal_row is not None and updated_block_row is not None
        return (
            self._proposal_from_row(updated_proposal_row),
            self._proposal_block_from_row(updated_block_row),
        )

    @staticmethod
    def _merge_application(
        *,
        proposal: ResumeAiProposal,
        content: ResumeContent,
        blocks: list[ResumeProposalBlock],
    ) -> PreparedResumeProposalApplication:
        if any(block.decision == "pending" for block in blocks):
            raise ResumeProductStateError("全部逐块提案都由用户决定后才能应用")
        chosen: list[ResumeBlock] = list(content.blocks)
        insertions: list[tuple[int, int, ResumeBlock]] = []
        accepted: list[str] = []
        rejected: list[str] = []
        by_id = {block.draft.block_id: block for block in blocks}
        for base_ordinal, base_block in enumerate(content.blocks):
            ledger_block = by_id.get(base_block.block_id)
            if ledger_block is None or ledger_block.decision == "rejected":
                if ledger_block is not None:
                    rejected.append(base_block.block_id)
                continue
            accepted.append(base_block.block_id)
            proposed = public_resume_block(ledger_block.draft.proposed_block)
            chosen = [
                current
                for current in chosen
                if current.block_id != base_block.block_id
            ]
            fact_material_changed = (
                proposed["title"] != base_block.title
                or proposed["text"] != base_block.text
                or proposed["factRefs"] != base_block.fact_refs
            )
            insertions.append(
                (
                    ledger_block.draft.proposed_ordinal,
                    base_ordinal,
                    ResumeBlock(
                        block_id=proposed["blockId"],
                        section_kind=proposed["sectionKind"],
                        title=proposed["title"],
                        text=proposed["text"],
                        fact_refs=list(proposed["factRefs"]),
                        fact_state=(
                            "presentation_reviewed"
                            if fact_material_changed
                            else base_block.fact_state
                        ),
                        visible=bool(proposed["visible"]),
                    ),
                )
            )
        for stable_index, ledger_block in enumerate(blocks, start=len(content.blocks)):
            if ledger_block.draft.operation != "add":
                continue
            if ledger_block.decision == "rejected":
                rejected.append(ledger_block.draft.block_id)
                continue
            accepted.append(ledger_block.draft.block_id)
            proposed = public_resume_block(ledger_block.draft.proposed_block)
            insertions.append(
                (
                    ledger_block.draft.proposed_ordinal,
                    stable_index,
                    ResumeBlock(
                        block_id=proposed["blockId"],
                        section_kind=proposed["sectionKind"],
                        title=proposed["title"],
                        text=proposed["text"],
                        fact_refs=list(proposed["factRefs"]),
                        fact_state="presentation_reviewed",
                        visible=bool(proposed["visible"]),
                    ),
                )
            )
        # Apply accepted moves with remove-and-insert semantics.  Descending
        # insertion keeps each proposed ordinal stable while rejected blocks
        # retain their relative order, including partial acceptance of a
        # multi-block reorder proposal.
        for proposed_ordinal, _stable_index, block in sorted(
            insertions,
            key=lambda item: (item[0], item[1], item[2].block_id),
            reverse=True,
        ):
            chosen.insert(min(proposed_ordinal, len(chosen)), block)
        merged = ResumeContent(
            blocks=chosen,
            template_id=content.template_id,
            target_job_title=content.target_job_title,
            target_company=content.target_company,
            schema_version=content.schema_version,
        )
        merged.validate()
        payload = merged.to_dict()
        prepared = PreparedResumeProposalApplication(
            proposal_id=proposal.proposal_id,
            base_revision_id=proposal.base_revision_id,
            resume_id=proposal.resume_id,
            base_content_hash=proposal.base_content_hash,
            merged_content=payload,
            merged_content_hash=resume_content_hash(payload),
            accepted_block_ids=accepted,
            rejected_block_ids=rejected,
        )
        prepared.validate()
        return prepared

    @staticmethod
    def _require_proposal_bindings_current(
        *,
        proposal: ResumeAiProposal,
        revision: sqlite3.Row,
        current_candidate_facts_fingerprint: str,
        current_opportunity_source_fingerprint: str,
        current_analysis_context_fingerprint: str,
        current_context_fingerprint: str,
    ) -> None:
        bindings = (
            (
                "candidate facts fingerprint",
                proposal.base_candidate_facts_fingerprint,
                str(revision["candidate_facts_fingerprint"]),
                current_candidate_facts_fingerprint,
            ),
            (
                "opportunity source fingerprint",
                proposal.base_opportunity_source_fingerprint,
                str(revision["opportunity_source_fingerprint"]),
                current_opportunity_source_fingerprint,
            ),
            (
                "analysis context fingerprint",
                proposal.base_analysis_context_fingerprint,
                str(revision["analysis_context_fingerprint"]),
                current_analysis_context_fingerprint,
            ),
        )
        for label, stored, revision_value, current in bindings:
            if stored != revision_value:
                raise ResumeProductStateError(
                    f"AI resume proposal stored {label} is corrupt"
                )
            if current != stored:
                raise ResumeProductConflictError(label, stored, current)
        if current_context_fingerprint != proposal.context_fingerprint:
            raise ResumeProductConflictError(
                "AI resume proposal context fingerprint",
                proposal.context_fingerprint,
                current_context_fingerprint,
            )

    def prepare_proposal_application(
        self,
        proposal_id: str,
        *,
        current_candidate_facts_fingerprint: str,
        current_opportunity_source_fingerprint: str,
        current_analysis_context_fingerprint: str,
        current_context_fingerprint: str,
    ) -> PreparedResumeProposalApplication:
        with self._connect() as connection:
            proposal_row = connection.execute(
                "SELECT * FROM resume_ai_proposals WHERE proposal_id = ?",
                (proposal_id,),
            ).fetchone()
            if proposal_row is None:
                raise KeyError(f"AI resume proposal not found: {proposal_id}")
            proposal = self._proposal_from_row(proposal_row)
            if proposal.status != "ready_to_apply":
                raise ResumeProductStateError(
                    "AI简历提案仅在全部逐块决定后才能准备应用"
                )
            revision, content, _ = self._load_revision(
                connection, proposal.base_revision_id
            )
            if str(revision["content_hash"]) != proposal.base_content_hash:
                raise ResumeProductConflictError(
                    "AI resume proposal base content hash",
                    proposal.base_content_hash,
                    str(revision["content_hash"]),
                )
            self._require_proposal_bindings_current(
                proposal=proposal,
                revision=revision,
                current_candidate_facts_fingerprint=(
                    current_candidate_facts_fingerprint
                ),
                current_opportunity_source_fingerprint=(
                    current_opportunity_source_fingerprint
                ),
                current_analysis_context_fingerprint=(
                    current_analysis_context_fingerprint
                ),
                current_context_fingerprint=current_context_fingerprint,
            )
            self._require_current_head(
                connection,
                resume_id=proposal.resume_id,
                revision_id=proposal.base_revision_id,
            )
            block_rows = connection.execute(
                """
                SELECT * FROM resume_ai_proposal_blocks
                WHERE proposal_id = ?
                ORDER BY proposed_ordinal, block_id
                """,
                (proposal_id,),
            ).fetchall()
            blocks = [self._proposal_block_from_row(row) for row in block_rows]
        return self._merge_application(
            proposal=proposal, content=content, blocks=blocks
        )

    def mark_proposal_applied(
        self,
        proposal_id: str,
        *,
        applied_revision_id: str,
        expected_proposal_revision: int,
        expected_merged_content_hash: str,
        current_candidate_facts_fingerprint: str,
        current_opportunity_source_fingerprint: str,
        current_analysis_context_fingerprint: str,
        current_context_fingerprint: str,
        actor: str = "user",
    ) -> ResumeAiProposal:
        if actor != "user":
            raise ResumeProductAuthorizationError(
                "AI不能正式应用自己的简历提案"
            )
        now = utc_now_iso()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            proposal_row = connection.execute(
                "SELECT * FROM resume_ai_proposals WHERE proposal_id = ?",
                (proposal_id,),
            ).fetchone()
            if proposal_row is None:
                raise KeyError(f"AI resume proposal not found: {proposal_id}")
            proposal = self._proposal_from_row(proposal_row)
            if proposal.status != "ready_to_apply":
                raise ResumeProductStateError("提案状态已变化，不能标记为已应用")
            if proposal.revision != expected_proposal_revision:
                raise ResumeProductConflictError(
                    "AI resume proposal",
                    expected_proposal_revision,
                    proposal.revision,
                )
            base_row, base_content, _ = self._load_revision(
                connection, proposal.base_revision_id
            )
            if str(base_row["content_hash"]) != proposal.base_content_hash:
                raise ResumeProductConflictError(
                    "AI resume proposal base content hash",
                    proposal.base_content_hash,
                    str(base_row["content_hash"]),
                )
            self._require_proposal_bindings_current(
                proposal=proposal,
                revision=base_row,
                current_candidate_facts_fingerprint=(
                    current_candidate_facts_fingerprint
                ),
                current_opportunity_source_fingerprint=(
                    current_opportunity_source_fingerprint
                ),
                current_analysis_context_fingerprint=(
                    current_analysis_context_fingerprint
                ),
                current_context_fingerprint=current_context_fingerprint,
            )
            block_rows = connection.execute(
                """
                SELECT * FROM resume_ai_proposal_blocks
                WHERE proposal_id = ?
                ORDER BY proposed_ordinal, block_id
                """,
                (proposal_id,),
            ).fetchall()
            prepared = self._merge_application(
                proposal=proposal,
                content=base_content,
                blocks=[
                    self._proposal_block_from_row(row) for row in block_rows
                ],
            )
            if prepared.merged_content_hash != expected_merged_content_hash:
                raise ResumeProductConflictError(
                    "prepared resume content hash",
                    expected_merged_content_hash,
                    prepared.merged_content_hash,
                )
            self._require_current_head(
                connection,
                resume_id=proposal.resume_id,
                revision_id=applied_revision_id,
            )
            applied_row, applied_content, _ = self._load_revision(
                connection, applied_revision_id
            )
            if str(applied_row["resume_id"]) != proposal.resume_id:
                raise ResumeProductStateError("应用后的修订不属于提案绑定文档")
            if str(applied_row["parent_revision_id"]) != proposal.base_revision_id:
                raise ResumeProductStateError("应用后的修订必须直接继承提案基础修订")
            applied_hash = resume_content_hash(applied_content)
            if applied_hash != prepared.merged_content_hash:
                raise ResumeProductConflictError(
                    "applied resume content hash",
                    prepared.merged_content_hash,
                    applied_hash,
                )
            cursor = connection.execute(
                """
                UPDATE resume_ai_proposals
                SET status = 'applied', revision = revision + 1,
                    applied_revision_id = ?, applied_content_hash = ?,
                    applied_by = 'user', applied_at = ?, updated_at = ?
                WHERE proposal_id = ? AND revision = ?
                  AND status = 'ready_to_apply'
                """,
                (
                    applied_revision_id,
                    applied_hash,
                    now,
                    now,
                    proposal_id,
                    expected_proposal_revision,
                ),
            )
            if cursor.rowcount != 1:
                raise ResumeProductConflictError(
                    "AI resume proposal", expected_proposal_revision, "changed"
                )
            self._append_event(
                connection,
                proposal_id=proposal_id,
                action="applied",
                actor="user",
                from_status="ready_to_apply",
                to_status="applied",
                from_revision=expected_proposal_revision,
                to_revision=expected_proposal_revision + 1,
                metadata={
                    "appliedRevisionId": applied_revision_id,
                    "appliedContentHash": applied_hash,
                },
                created_at=now,
            )
            updated_row = connection.execute(
                "SELECT * FROM resume_ai_proposals WHERE proposal_id = ?",
                (proposal_id,),
            ).fetchone()
        assert updated_row is not None
        return self._proposal_from_row(updated_row)
