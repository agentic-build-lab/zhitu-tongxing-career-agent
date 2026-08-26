from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any, Iterable

from .candidate_resume_delivery import (
    CandidateResumeDeliveryService,
    CandidateResumeDeliveryStore,
    resume_delivery_filename,
)
from .resume_document_export import ResumeDocumentExportService
from .resume_product_models import (
    ResumePresentation,
    ResumePresentationSettings,
    ResumeProductConflictError,
    ResumeRenderArtifact,
    semantic_fingerprint,
)
from .resume_product_repository import ResumeProductRepository
from .resume_studio import ResumeStudioService
from .resume_template_registry import ResumeAppearanceSettings


class ResumePresentationWorkflowService:
    """Persist, approve and export one exact resume presentation contract."""

    def __init__(
        self,
        career_repository: object,
        *,
        product_repository: ResumeProductRepository | None = None,
        studio_service: ResumeStudioService | None = None,
        export_service: ResumeDocumentExportService | None = None,
        delivery_service: CandidateResumeDeliveryService | None = None,
        project_root: Path | None = None,
    ) -> None:
        database_path = getattr(career_repository, "path", None)
        if product_repository is None and database_path is None:
            raise ValueError("career repository must expose its local database path")
        self.studio_service = studio_service or ResumeStudioService(
            career_repository
        )
        self.product_repository = product_repository or ResumeProductRepository(
            database_path
        )
        self.export_service = export_service or ResumeDocumentExportService(
            project_root=project_root,
            formal_export_validator=(
                self.studio_service.validate_formal_export_revision
            ),
            template_registry=self.product_repository.template_registry,
        )
        self.delivery_service = delivery_service
        if self.delivery_service is None and database_path is not None:
            self.delivery_service = CandidateResumeDeliveryService(
                CandidateResumeDeliveryStore(
                    Path(database_path).with_name(
                        "candidate_resume_delivery.sqlite3"
                    )
                ),
                staging_root=self.export_service.output_root / "_delivery",
            )

    @staticmethod
    def _appearance(settings: ResumePresentationSettings) -> ResumeAppearanceSettings:
        return ResumeAppearanceSettings(
            template_id=settings.template_id,
            font_size_pt=settings.font_size_pt,
            density=settings.density,
            theme_color=settings.theme_color,
            photo_enabled=settings.photo_enabled,
        )

    def _revision(self, revision_id: str):  # type: ignore[no-untyped-def]
        revision = self.studio_service.repository.get_revision(revision_id)
        if revision is None:
            raise KeyError(f"resume revision not found: {revision_id}")
        return revision

    def workspace(
        self,
        *,
        resume_revision_id: str,
        mode: str,
    ) -> dict[str, Any]:
        revision = self._revision(resume_revision_id)
        presentation = self.product_repository.get_presentation_for_revision(
            resume_revision_id=resume_revision_id,
            mode=mode,
        )
        plan = None
        if presentation is not None:
            plan = self.product_repository.template_registry.build_render_plan(
                revision.content,
                self._appearance(presentation.settings),
            )
            if plan.render_fingerprint != presentation.render_fingerprint:
                raise ResumeProductConflictError(
                    "resume presentation render contract",
                    presentation.render_fingerprint,
                    plan.render_fingerprint,
                )
        return {
            "contractVersion": "candidate_resume_presentation_web_v1",
            "resumeRevisionId": revision.revision_id,
            "resumeId": revision.resume_id,
            "revisionStatus": revision.status,
            "presentation": (
                presentation.to_dict() if presentation is not None else None
            ),
            "renderPlan": plan.to_dict() if plan is not None else None,
            "formalExportAllowed": bool(
                presentation is not None
                and presentation.status == "approved"
                and revision.status == "approved"
                and presentation.approved_render_fingerprint
                == presentation.render_fingerprint
            ),
            "externalWritePerformed": False,
        }

    def create(
        self,
        *,
        resume_revision_id: str,
        settings: ResumePresentationSettings,
    ) -> ResumePresentation:
        return self.product_repository.create_presentation(
            resume_revision_id=resume_revision_id,
            settings=settings,
            actor="user",
        )

    def save(
        self,
        presentation_id: str,
        *,
        settings: ResumePresentationSettings,
        expected_revision: int,
    ) -> ResumePresentation:
        return self.product_repository.save_presentation(
            presentation_id,
            settings=settings,
            expected_revision=expected_revision,
            actor="user",
        )

    def approve(
        self,
        presentation_id: str,
        *,
        expected_revision: int,
        expected_render_fingerprint: str,
    ) -> ResumePresentation:
        return self.product_repository.approve_presentation(
            presentation_id,
            expected_revision=expected_revision,
            expected_render_fingerprint=expected_render_fingerprint,
            actor="user",
        )

    def export_formal(
        self,
        presentation_id: str,
        *,
        expected_presentation_revision: int,
        expected_render_fingerprint: str,
        formats: Iterable[str] = ("docx", "pdf"),
    ) -> dict[str, Any]:
        presentation = self.product_repository.get_presentation(presentation_id)
        if presentation.revision != expected_presentation_revision:
            raise ResumeProductConflictError(
                "resume presentation",
                expected_presentation_revision,
                presentation.revision,
            )
        if presentation.render_fingerprint != expected_render_fingerprint:
            raise ResumeProductConflictError(
                "resume render fingerprint",
                expected_render_fingerprint,
                presentation.render_fingerprint,
            )
        if presentation.status != "approved":
            raise PermissionError("formal export requires an approved presentation")
        revision = self._revision(presentation.resume_revision_id)
        normalized_formats = tuple(
            dict.fromkeys(str(value).strip().casefold() for value in formats)
        )
        if not normalized_formats or any(
            value not in {"docx", "pdf"} for value in normalized_formats
        ):
            raise ValueError("formal presentation export supports docx and pdf")
        result = self.export_service.export_revision(
            revision,
            formats=normalized_formats,
            file_stem=resume_delivery_filename(
                revision.content.target_company,
                revision.content.target_job_title,
                ".pdf",
            )[:-4],
            review_copy=False,
            overwrite=True,
            appearance=self._appearance(presentation.settings),
        )
        if result["renderFingerprint"] != presentation.render_fingerprint:
            raise ResumeProductConflictError(
                "formal export render fingerprint",
                presentation.render_fingerprint,
                result["renderFingerprint"],
            )
        public_files: dict[str, dict[str, Any]] = {}
        document = self.studio_service.repository.get_document(revision.resume_id)
        if document is None:
            raise ValueError("formal resume revision document is missing")
        for format_name in normalized_formats:
            details = result["files"][format_name]
            digest = str(details["sha256"])
            artifact = ResumeRenderArtifact(
                artifact_id=(
                    "resume-artifact:"
                    + semantic_fingerprint(
                        {
                            "presentationId": presentation.presentation_id,
                            "presentationRevision": presentation.revision,
                            "kind": format_name,
                            "sha256": digest,
                        }
                    )
                ),
                presentation_id=presentation.presentation_id,
                presentation_revision=presentation.revision,
                resume_revision_id=presentation.resume_revision_id,
                resume_id=presentation.resume_id,
                mode=presentation.settings.mode,
                template_id=presentation.settings.template_id,
                source_content_hash=presentation.source_content_hash,
                render_fingerprint=presentation.render_fingerprint,
                artifact_kind=format_name,
                artifact_state="formal",
                artifact_sha256=digest,
                text_sha256=str(details["readbackTextSha256"]),
                byte_size=int(details["bytes"]),
                page_count=int(details["pageCount"]),
                ordered_block_ids=[str(value) for value in result["orderedBlockIds"]],
                fact_refs=[str(value) for value in result["factRefs"]],
                metadata={
                    "contentAddressed": True,
                    "renderContract": "resume_render_plan_v1",
                    "format": format_name,
                    "displayFilename": resume_delivery_filename(
                        revision.content.target_company,
                        revision.content.target_job_title,
                        "." + format_name,
                    ),
                },
            )
            existing = None
            try:
                existing = self.product_repository.get_render_artifact(
                    artifact.artifact_id
                )
            except KeyError:
                pass
            if existing is None:
                self.product_repository.record_render_artifact(artifact)
            elif existing != replace(
                artifact,
                created_at=existing.created_at,
            ):
                raise ResumeProductConflictError(
                    "resume render artifact",
                    artifact.to_dict(),
                    existing.to_dict(),
                )
            delivery_artifact = None
            if self.delivery_service is not None and document.opportunity_id:
                delivery_artifact = self.delivery_service.stage_artifact(
                    str(details["path"]),
                    opportunity_id=document.opportunity_id,
                    resume_revision_id=revision.revision_id,
                    company_name=revision.content.target_company,
                    job_title=revision.content.target_job_title,
                    source_content_hash=revision.content_hash,
                    opportunity_source_fingerprint=(
                        revision.opportunity_source_fingerprint
                    ),
                    analysis_context_fingerprint=(
                        revision.analysis_context_fingerprint
                    ),
                )
            public_files[format_name] = {
                "artifactId": artifact.artifact_id,
                "deliveryArtifactId": (
                    delivery_artifact.artifact_id
                    if delivery_artifact is not None
                    else ""
                ),
                "displayName": resume_delivery_filename(
                    revision.content.target_company,
                    revision.content.target_job_title,
                    "." + format_name,
                ),
                "sha256": artifact.artifact_sha256,
                "textSha256": artifact.text_sha256,
                "bytes": artifact.byte_size,
                "pageCount": artifact.page_count,
            }
        return {
            "contractVersion": "candidate_resume_formal_export_v1",
            "presentationId": presentation.presentation_id,
            "presentationRevision": presentation.revision,
            "resumeRevisionId": presentation.resume_revision_id,
            "renderFingerprint": presentation.render_fingerprint,
            "orderedBlockIds": list(result["orderedBlockIds"]),
            "factRefs": list(result["factRefs"]),
            "files": public_files,
            "contentAddressedStorage": True,
            "externalWritePerformed": False,
        }
