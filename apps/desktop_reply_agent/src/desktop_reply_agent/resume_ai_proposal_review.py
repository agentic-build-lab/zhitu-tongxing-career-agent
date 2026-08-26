from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .career_resume_reasoner import ResumeProposalReasoner
from .resume_ai_proposal import (
    ResumeAiProposalService,
    ValidatedResumeAiProposalDraft,
    _context_fingerprint,
)
from .resume_models import ResumeRevision
from .resume_product_models import (
    PreparedResumeProposalApplication,
    ResumeAiProposal as ResumeAiReviewProposal,
    ResumeProductConflictError,
    ResumeProductStateError,
    ResumeProposalBlock,
    ResumeProposalBlockDraft,
    ResumeProposalEvent,
    public_resume_block,
)
from .resume_product_repository import ResumeProductRepository
from .resume_studio import ResumeStudioService


@dataclass(frozen=True, slots=True)
class AppliedResumeAiProposal:
    """A locally applied, user-confirmed proposal result."""

    proposal: ResumeAiReviewProposal
    revision: ResumeRevision
    recovered_after_interruption: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "proposal": self.proposal.to_dict(),
            "revisionId": self.revision.revision_id,
            "resumeId": self.revision.resume_id,
            "contentHash": self.revision.content_hash,
            "status": self.revision.status,
            "createdBy": self.revision.created_by,
            "recoveredAfterInterruption": self.recovered_after_interruption,
            "externalWritePerformed": False,
        }


@dataclass(frozen=True, slots=True)
class _LiveProposalContext:
    candidate_facts_fingerprint: str
    opportunity_source_fingerprint: str
    analysis_context_fingerprint: str
    context_fingerprint: str


class ResumeAiProposalReviewService:
    """Orchestrate model output through an auditable, user-only block ledger.

    Creating a proposal never appends a resume revision. A revision is created
    only after every changed block has an explicit user decision. Applying the
    accepted blocks is entirely local and performs no application, message, or
    other external write.
    """

    def __init__(
        self,
        career_repository: object,
        reasoner: ResumeProposalReasoner,
        *,
        studio_service: ResumeStudioService | None = None,
        product_repository: ResumeProductRepository | None = None,
        proposal_service: ResumeAiProposalService | None = None,
    ) -> None:
        self.career_repository = career_repository
        self.studio_service = studio_service or ResumeStudioService(
            career_repository
        )
        database_path = getattr(career_repository, "path", None)
        if product_repository is None and database_path is None:
            raise ValueError(
                "career repository must expose its local database path"
            )
        self.product_repository = product_repository or ResumeProductRepository(
            database_path
        )
        self.proposal_service = proposal_service or ResumeAiProposalService(
            career_repository,
            reasoner,
            studio_service=self.studio_service,
        )

    @staticmethod
    def _ledger_blocks(
        draft: ValidatedResumeAiProposalDraft,
    ) -> list[ResumeProposalBlockDraft]:
        base_blocks = draft.base_revision.content.blocks
        proposed_blocks = draft.proposed_content.blocks
        base_by_id = {
            block.block_id: (index, block)
            for index, block in enumerate(base_blocks)
        }
        proposed_by_id = {
            block.block_id: (index, block)
            for index, block in enumerate(proposed_blocks)
        }
        ledger_blocks: list[ResumeProposalBlockDraft] = []
        for reasoning in draft.reasoning:
            block_id = str(reasoning["blockId"])
            proposed_entry = proposed_by_id.get(block_id)
            if proposed_entry is None:
                raise ResumeProductStateError(
                    "validated proposal reasoning references a missing block"
                )
            proposed_ordinal, proposed_block = proposed_entry
            base_entry = base_by_id.get(block_id)
            base_ordinal = base_entry[0] if base_entry is not None else -1
            before_block = (
                public_resume_block(base_entry[1].to_dict())
                if base_entry is not None
                else None
            )
            block = ResumeProposalBlockDraft(
                block_id=block_id,
                operation=str(reasoning["operation"]),
                base_ordinal=base_ordinal,
                proposed_ordinal=proposed_ordinal,
                before_block=before_block,
                proposed_block=public_resume_block(
                    proposed_block.to_dict()
                ),
                reason=str(reasoning["reason"]),
                candidate_fact_refs=list(
                    reasoning["candidateFactRefs"]
                ),
                job_requirement_refs=list(reasoning["requirementRefs"]),
                company_evidence_refs=list(
                    reasoning["researchEvidenceRefs"]
                ),
            )
            block.validate()
            ledger_blocks.append(block)
        if not ledger_blocks:
            raise ResumeProductStateError(
                "AI resume proposal must contain at least one changed block"
            )
        return ledger_blocks

    def _live_context(
        self,
        base_revision_id: str,
        *,
        require_current_head: bool,
    ) -> _LiveProposalContext:
        context = self.proposal_service.build_context(
            base_revision_id,
            require_current_head=require_current_head,
        )
        bindings = context.get("bindings")
        if not isinstance(bindings, dict):
            raise ResumeProductStateError(
                "resume proposal context is missing live bindings"
            )
        return _LiveProposalContext(
            candidate_facts_fingerprint=str(
                bindings.get("candidateFactsFingerprint", "")
            ),
            opportunity_source_fingerprint=str(
                bindings.get("opportunitySourceFingerprint", "")
            ),
            analysis_context_fingerprint=str(
                bindings.get("analysisContextFingerprint", "")
            ),
            context_fingerprint=_context_fingerprint(context),
        )

    @staticmethod
    def _assert_same_context(
        expected: _LiveProposalContext,
        current: _LiveProposalContext,
    ) -> None:
        fields = (
            "candidate_facts_fingerprint",
            "opportunity_source_fingerprint",
            "analysis_context_fingerprint",
            "context_fingerprint",
        )
        for field_name in fields:
            expected_value = getattr(expected, field_name)
            current_value = getattr(current, field_name)
            if expected_value != current_value:
                raise ResumeProductConflictError(
                    f"resume proposal {field_name}",
                    expected_value,
                    current_value,
                )

    def create_proposal(
        self,
        base_revision_id: str,
        *,
        focus: str = "",
    ) -> ResumeAiReviewProposal:
        draft = self.proposal_service.prepare_review_draft(
            base_revision_id,
            focus=focus,
        )
        live = self._live_context(
            draft.base_revision.revision_id,
            require_current_head=True,
        )
        if live.context_fingerprint != draft.context_fingerprint:
            raise ResumeProductConflictError(
                "resume proposal generation context",
                draft.context_fingerprint,
                live.context_fingerprint,
            )
        return self.product_repository.create_ai_proposal(
            base_revision_id=draft.base_revision.revision_id,
            provider=draft.provider,
            model=draft.model,
            context_fingerprint=draft.context_fingerprint,
            blocks=self._ledger_blocks(draft),
            valid_candidate_fact_refs=(
                draft.valid_candidate_fact_refs
            ),
            valid_job_requirement_refs=(
                draft.valid_job_requirement_refs
            ),
            valid_company_evidence_refs=(
                draft.valid_company_evidence_refs
            ),
        )

    def get_proposal(self, proposal_id: str) -> ResumeAiReviewProposal:
        return self.product_repository.get_ai_proposal(proposal_id)

    def list_blocks(self, proposal_id: str) -> list[ResumeProposalBlock]:
        return self.product_repository.list_proposal_blocks(proposal_id)

    def list_events(self, proposal_id: str) -> list[ResumeProposalEvent]:
        return self.product_repository.list_proposal_events(proposal_id)

    def decide_block(
        self,
        proposal_id: str,
        block_id: str,
        *,
        decision: str,
        expected_proposal_revision: int,
        expected_block_revision: int,
        note: str = "",
    ) -> tuple[ResumeAiReviewProposal, ResumeProposalBlock]:
        return self.product_repository.decide_proposal_block(
            proposal_id,
            block_id,
            decision=decision,
            expected_proposal_revision=expected_proposal_revision,
            expected_block_revision=expected_block_revision,
            actor="user",
            note=note,
        )

    def prepare_application(
        self,
        proposal_id: str,
    ) -> PreparedResumeProposalApplication:
        proposal = self.product_repository.get_ai_proposal(proposal_id)
        live = self._live_context(
            proposal.base_revision_id,
            require_current_head=True,
        )
        return self.product_repository.prepare_proposal_application(
            proposal_id,
            current_candidate_facts_fingerprint=(
                live.candidate_facts_fingerprint
            ),
            current_opportunity_source_fingerprint=(
                live.opportunity_source_fingerprint
            ),
            current_analysis_context_fingerprint=(
                live.analysis_context_fingerprint
            ),
            current_context_fingerprint=live.context_fingerprint,
        )

    def apply_proposal(
        self,
        proposal_id: str,
        *,
        expected_proposal_revision: int,
    ) -> AppliedResumeAiProposal:
        proposal = self.product_repository.get_ai_proposal(proposal_id)
        if proposal.status == "applied":
            if expected_proposal_revision not in {
                proposal.revision,
                proposal.revision - 1,
            }:
                raise ResumeProductConflictError(
                    "AI resume proposal",
                    expected_proposal_revision,
                    proposal.revision,
                )
            applied = self.studio_service.repository.get_revision(
                proposal.applied_revision_id
            )
            if applied is None or applied.content_hash != proposal.applied_content_hash:
                raise ResumeProductStateError(
                    "applied resume proposal revision is missing or corrupt"
                )
            return AppliedResumeAiProposal(
                proposal=proposal,
                revision=applied,
                recovered_after_interruption=True,
            )
        if proposal.status != "ready_to_apply":
            raise ResumeProductStateError(
                "all proposal blocks require a user decision before apply"
            )
        if proposal.revision != expected_proposal_revision:
            raise ResumeProductConflictError(
                "AI resume proposal",
                expected_proposal_revision,
                proposal.revision,
            )

        base = self.studio_service.repository.get_revision(
            proposal.base_revision_id
        )
        if base is None:
            raise ResumeProductStateError(
                "resume proposal base revision no longer exists"
            )
        head = self.studio_service.repository.head_revision(proposal.resume_id)
        if head is None:
            raise ResumeProductStateError("resume document has no head revision")

        recovered = False
        if head.revision_id == proposal.base_revision_id:
            before_save = self._live_context(
                proposal.base_revision_id,
                require_current_head=True,
            )
            prepared = self.product_repository.prepare_proposal_application(
                proposal_id,
                current_candidate_facts_fingerprint=(
                    before_save.candidate_facts_fingerprint
                ),
                current_opportunity_source_fingerprint=(
                    before_save.opportunity_source_fingerprint
                ),
                current_analysis_context_fingerprint=(
                    before_save.analysis_context_fingerprint
                ),
                current_context_fingerprint=before_save.context_fingerprint,
            )
            immediately_before_save = self._live_context(
                proposal.base_revision_id,
                require_current_head=True,
            )
            self._assert_same_context(before_save, immediately_before_save)
            applied = self.studio_service.save_revision(
                proposal.resume_id,
                prepared.merged_content,
                expected_head_revision_id=proposal.base_revision_id,
                created_by="user",
                confirm_fact_preserving=True,
            )
            expected_merged_content_hash = prepared.merged_content_hash
        elif head.parent_revision_id == proposal.base_revision_id:
            recovered = True
            before_save = self._live_context(
                proposal.base_revision_id,
                require_current_head=False,
            )
            applied = head
            # The repository recomputes the canonical merge and verifies this
            # hash before it records the recovered apply event.
            expected_merged_content_hash = head.content_hash
        else:
            raise ResumeProductConflictError(
                "resume proposal base head",
                proposal.base_revision_id,
                head.revision_id,
            )

        after_save = self._live_context(
            proposal.base_revision_id,
            require_current_head=False,
        )
        self._assert_same_context(before_save, after_save)
        updated = self.product_repository.mark_proposal_applied(
            proposal_id,
            applied_revision_id=applied.revision_id,
            expected_proposal_revision=expected_proposal_revision,
            expected_merged_content_hash=expected_merged_content_hash,
            current_candidate_facts_fingerprint=(
                after_save.candidate_facts_fingerprint
            ),
            current_opportunity_source_fingerprint=(
                after_save.opportunity_source_fingerprint
            ),
            current_analysis_context_fingerprint=(
                after_save.analysis_context_fingerprint
            ),
            current_context_fingerprint=after_save.context_fingerprint,
            actor="user",
        )
        if applied.created_by != "user" or applied.status == "approved":
            raise ResumeProductStateError(
                "applied AI proposal must remain an unapproved user revision"
            )
        return AppliedResumeAiProposal(
            proposal=updated,
            revision=applied,
            recovered_after_interruption=recovered,
        )
