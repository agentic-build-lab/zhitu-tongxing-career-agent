from __future__ import annotations

from dataclasses import asdict, is_dataclass, replace
from enum import Enum
from pathlib import Path
from typing import Any
from uuid import uuid4

from .application_draft import ApplicationDraftService
from .application_readiness import ApplicationReadinessService
from .assessment_freshness import assessment_freshness
from .career_store import CAREER_SCHEMA_VERSION, CareerRepository
from .career_preference_signals import salary_cash_range
from .career_models import (
    candidate_preferences_fingerprint,
    candidate_profile_fingerprint,
)
from .career_strategy import recommend_strategy
from .career_workflow import CareerWorkflowService
from .candidate_document_proposal import CandidateDocumentProposalService
from .candidate_preference_service import CandidatePreferenceService
from .codex_control import CodexControlService
from .company_research import CompanyResearchService
from .codex_interview_reasoner import CodexStaticInterviewReasoner
from .diagnostic_bundle import DiagnosticBundleService
from .browser_companion_sync import default_bridge_database_path
from .boss_platform_access import BossPlatformAccessController
from .boss_safety_center import (
    CODEX_MASTER_SWITCH_AUTHORIZATION,
    BossSafetyCenterService,
)
from .candidate_automation_status_reader import (
    read_automation_master_switch_status,
)
from .candidate_automation_store import CandidateAutomationStore
from .config import ConfigRepository
from .job_import_service import JobImportService
from .job_requirement_ledger import JobRequirementLedgerService
from .job_detail_recording import JobDetailRecordingService
from .job_source_adapter import BrowserJobListing
from .interview_lab import InterviewLabRepository, InterviewLabService
from .learning_context_packet import LearningContextPacketBuilder
from .learning_plan import LearningPlanService
from .offer_decision import OfferDecisionRepository, OfferDecisionService
from .offer_document_proposal import OfferDocumentProposalService
from .offer_models import (
    OfferClaimType,
    OfferReviewStatus,
    OfferSourceType,
    OfferTermClaim,
    OfferVersionStatus,
)
from .resume_studio import ResumeStudioService
from .resume_models import ResumeContent
from .document_context_projection import DocumentContextProjectionService
from .source_document_repository import SourceDocumentRepository


PRIVATE_PROFILE_FIELDS = {
    "display_name",
    "email",
    "phone",
    "current_city",
    "github",
    "portfolio_url",
    "personal_constraints",
    "projects",
    "work_experience",
    "certificates",
    "links",
}
PRIVATE_RESUME_FACT_REFERENCES = ("local_contact:", "profile:display_name")
PRIVATE_RESUME_PROFILE_FIELDS = (
    "display_name",
    "email",
    "phone",
    "current_city",
    "github",
    "portfolio_url",
)


def _json_compatible(value: Any) -> Any:
    if isinstance(value, Enum):
        return value.value
    if is_dataclass(value):
        return _json_compatible(asdict(value))
    if isinstance(value, dict):
        return {str(key): _json_compatible(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_compatible(item) for item in value]
    return value


def _private_resume_block(block: Any) -> bool:
    return any(
        str(reference).casefold().startswith(PRIVATE_RESUME_FACT_REFERENCES)
        for reference in block.fact_refs
    )


def _resume_revision_payload(revision: Any) -> dict[str, Any]:
    safe_content = revision.content.to_dict()
    safe_content["blocks"] = [
        block.to_dict()
        for block in revision.content.blocks
        if not _private_resume_block(block)
    ]
    return {
        "revisionId": revision.revision_id,
        "resumeId": revision.resume_id,
        "parentRevisionId": revision.parent_revision_id,
        "version": revision.version,
        "content": safe_content,
        "protectedLocalBlockCount": sum(
            1 for block in revision.content.blocks if _private_resume_block(block)
        ),
        "contentHash": revision.content_hash,
        "candidateFactsFingerprint": revision.candidate_facts_fingerprint,
        "opportunitySourceFingerprint": revision.opportunity_source_fingerprint,
        "analysisContextFingerprint": revision.analysis_context_fingerprint,
        "status": revision.status,
        "createdBy": revision.created_by,
        "approvedAt": revision.approved_at,
        "createdAt": revision.created_at,
        "updatedAt": revision.updated_at,
    }


class CareerAgentGateway:
    """Application boundary shared by CLI-adjacent adapters, HTTP and MCP."""

    def __init__(
        self,
        career_database_path: Path,
        *,
        repository: CareerRepository | None = None,
    ) -> None:
        self.repository = repository or CareerRepository(career_database_path)
        resolved_database_path = self.repository.path
        self.control = CodexControlService(self.repository)

    def status(self) -> dict[str, Any]:
        opportunities = self.repository.list_opportunities()
        work_items = self.repository.list_codex_work_items(limit=500)
        master_switch = read_automation_master_switch_status(
            self.repository.path
        )
        return {
            "service": "career_agent",
            "contractVersion": "1.0",
            "callerCanPerformExternalWrites": False,
            "externalWriteCapabilityScope": "caller",
            # Global automation state; caller capability remains separate.
            "liveExternalWritesEnabled": master_switch["enabled"],
            "automationMasterSwitch": master_switch,
            "capabilities": {
                "readProfile": True,
                "readJobs": True,
                "archiveJobs": True,
                "importSourcedPublicJobs": True,
                "readDecisionDossier": True,
                "readDecisionWorkspace": True,
                "queryJobsStructured": True,
                "savedJobFilterPresets": True,
                "candidateLocationWorkspace": True,
                "recordJobDetails": True,
                "planJobPortfolio": True,
                "readSkillGaps": True,
                "requirementIntelligenceV2": True,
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
                "offerDesk": True,
                "sourceDocumentWorkspace": True,
                "codexDocumentProposals": True,
                "learningCenter": True,
                "compactContextFingerprints": True,
                "manageAutomationMasterSwitch": True,
                "approveDrafts": False,
                "sendMessages": False,
                "submitApplications": False,
            },
            "jobCount": len(opportunities),
            "workItemCount": len(work_items),
            "control": self.control.status(),
        }

    def set_automation_master_switch(
        self,
        enabled: bool,
        *,
        local_authorization: str,
        authorization_note: str,
    ) -> dict[str, Any]:
        """Change the sole local automation switch after an explicit user order.

        This method performs no platform request itself. When enabled, the
        standalone serial controller may subsequently discover jobs, submit
        applications, and send grounded messages under its durable safety and
        deduplication checks.
        """

        if local_authorization.strip() != CODEX_MASTER_SWITCH_AUTHORIZATION:
            raise PermissionError(
                "Codex changing the automation master switch requires the fixed "
                "local user-authorization phrase"
            )
        normalized_note = " ".join(authorization_note.split())[:1000]
        if not normalized_note:
            raise PermissionError(
                "Codex changing the automation master switch requires an audit note"
            )
        automation_store = CandidateAutomationStore(
            self.repository.path.with_name("candidate_automation.sqlite3")
        )
        workspace = BossSafetyCenterService(
            automation_store,
            BossPlatformAccessController(automation_store),
        ).set_master_automation_enabled(
            bool(enabled),
            owner_confirmed=bool(enabled),
            note=normalized_note,
            actor="codex",
            source="mcp",
        )
        master_switch = dict(workspace["automationMasterSwitch"])
        return {
            "changed": True,
            "automationMasterSwitch": master_switch,
            "runtime": dict(workspace["runtime"]),
            "safety": {
                key: workspace["safety"].get(key)
                for key in (
                    "state",
                    "reasonCode",
                    "networkAllowed",
                    "manualActionRequired",
                )
            },
            "audit": dict(workspace["controlMutation"]),
            "networkAccessPerformed": False,
            "externalWritePerformed": False,
        }

    # Local source documents ------------------------------------------

    def source_documents(
        self,
        *,
        owner_type: str,
        owner_id: str = "",
        document_kind: str = "",
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        """List only explicitly authorized documents without local paths."""

        return DocumentContextProjectionService(
            SourceDocumentRepository(self.repository)
        ).list_authorized_documents(
            owner_type=owner_type,
            owner_id=owner_id,
            document_kind=document_kind,
            limit=max(1, min(int(limit), 200)),
        )

    def source_document_context(
        self,
        document_id: str,
        *,
        query: str = "",
        term_codes: list[str] | None = None,
        max_chars: int = 12_000,
        if_none_match: str = "",
    ) -> dict[str, Any]:
        """Return a bounded, redacted context packet for an authorized document."""

        return DocumentContextProjectionService(
            SourceDocumentRepository(self.repository)
        ).get_context(
            document_id,
            query=query,
            term_codes=term_codes or [],
            max_chars=max(1, min(int(max_chars), 40_000)),
            if_none_match=if_none_match,
        )

    # Learning center -------------------------------------------------

    def learning_plans(self, profile_id: str = "primary") -> list[dict[str, Any]]:
        service = LearningPlanService(self.repository)
        return [
            {
                "plan": plan.to_dict(),
                "freshness": service.freshness(plan.plan_id),
                "liveExternalWritesEnabled": False,
            }
            for plan in service.repository.list_plans(profile_id.strip() or "primary")
        ]

    def learning_create_codex_plan(
        self,
        *,
        profile_id: str = "primary",
        opportunity_id: str = "",
        weekly_minutes: int = 300,
        duration_days: int = 14,
    ) -> dict[str, Any]:
        return LearningPlanService(self.repository).create_plan(
            profile_id=profile_id,
            opportunity_id=opportunity_id,
            weekly_minutes=weekly_minutes,
            duration_days=duration_days,
            created_by="codex",
        )

    def learning_brief(
        self,
        plan_id: str,
        *,
        known_fingerprint: str = "",
        known_section_fingerprints: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        return LearningContextPacketBuilder(self.repository).build_brief(
            plan_id,
            known_fingerprint=known_fingerprint,
            known_section_fingerprints=known_section_fingerprints,
        )

    def learning_detail(
        self,
        *,
        plan_id: str,
        kind: str,
        entity_id: str,
    ) -> dict[str, Any]:
        return LearningContextPacketBuilder(self.repository).get_detail(
            plan_id=plan_id,
            kind=kind,
            entity_id=entity_id,
        )

    def learning_submit_codex_task_proposal(
        self,
        *,
        plan_id: str,
        gap_id: str,
        task_type: str,
        title: str,
        objective: str,
        steps: list[str],
        success_criteria: list[str],
        estimated_minutes: int,
        expected_plan_revision: int,
    ) -> dict[str, Any]:
        return LearningPlanService(self.repository).submit_codex_task_proposal(
            plan_id=plan_id,
            gap_id=gap_id,
            task_type=task_type,
            title=title,
            objective=objective,
            steps=steps,
            success_criteria=success_criteria,
            estimated_minutes=estimated_minutes,
            expected_plan_revision=expected_plan_revision,
        )

    def candidate_submit_document_proposal(
        self,
        *,
        document_id: str,
        expected_document_fingerprint: str,
        proposal: dict[str, Any],
        profile_id: str = "primary",
    ) -> dict[str, Any]:
        """Save Codex output as review-required candidate-evidence drafts only."""

        return CandidateDocumentProposalService(self.repository).submit_codex_proposal(
            document_id=document_id,
            expected_document_fingerprint=expected_document_fingerprint,
            proposal=proposal,
            profile_id=profile_id,
        )

    def offer_submit_document_proposal(
        self,
        *,
        offer_version_id: str,
        document_id: str,
        expected_document_fingerprint: str,
        claims: list[dict[str, Any]],
        document_source_type: str = "offer_document",
    ) -> dict[str, Any]:
        """Save grounded document claims as unreviewed Offer facts only."""

        return OfferDocumentProposalService(self.repository).submit(
            offer_version_id=offer_version_id,
            document_id=document_id,
            document_fingerprint=expected_document_fingerprint,
            proposals=claims,
            document_source_type=document_source_type,
            provider="codex",
            model="codex",
            actor="codex",
        )

    def profile(self, *, include_private_details: bool = False) -> dict[str, Any]:
        profile = self.repository.load_profile()
        preferences = self.repository.load_candidate_preferences(profile.profile_id)
        payload = profile.to_dict()
        payload.update(
            {
                "fact_fingerprint": candidate_profile_fingerprint(profile),
                "preference_fingerprint": candidate_preferences_fingerprint(
                    preferences
                ),
                "preference_version": preferences.version,
            }
        )
        if include_private_details:
            return payload
        return {
            key: value
            for key, value in payload.items()
            if key not in PRIVATE_PROFILE_FIELDS
        }

    def candidate_preferences(
        self,
        profile_id: str = "primary",
        *,
        history_limit: int = 20,
    ) -> dict[str, Any]:
        return CandidatePreferenceService(self.repository).snapshot(
            profile_id,
            history_limit=history_limit,
        )

    def candidate_create_preference_draft(
        self,
        *,
        expected_preference_fingerprint: str,
        patch: dict[str, Any] | None = None,
        profile_id: str = "primary",
        source: str = "local_api",
        undo_previous_version: bool = False,
    ) -> dict[str, Any]:
        proposal_actor = "other_ai" if source == "ai_assistant" else "user"
        return CandidatePreferenceService(self.repository).create_draft(
            expected_preference_fingerprint=expected_preference_fingerprint,
            patch=patch,
            profile_id=profile_id,
            actor=proposal_actor,
            source=source,
            undo_previous_version=undo_previous_version,
        )

    def candidate_get_preference_draft(self, draft_id: str) -> dict[str, Any]:
        return CandidatePreferenceService(self.repository).get_draft(draft_id)

    def candidate_apply_user_preference_draft(
        self,
        draft_id: str,
        *,
        expected_preference_fingerprint: str,
        confirmed: bool,
        authorization_note: str = "",
        source: str = "local_api",
        profile_id: str = "primary",
    ) -> dict[str, Any]:
        service = CandidatePreferenceService(self.repository)
        if draft_id.strip() == "undo_previous":
            return service.undo_previous(
                expected_preference_fingerprint=expected_preference_fingerprint,
                profile_id=profile_id,
                actor="user",
                source="history_undo",
                confirmed=confirmed,
                authorization_note=authorization_note,
            )
        return service.apply_draft(
            draft_id,
            expected_preference_fingerprint=expected_preference_fingerprint,
            actor="user",
            source=source,
            confirmed=confirmed,
            authorization_note=authorization_note,
        )

    def candidate_retry_preference_reassessment(
        self,
        *,
        profile_id: str = "primary",
    ) -> dict[str, Any]:
        return CandidatePreferenceService(self.repository).retry_reassessment(
            profile_id=profile_id,
            actor="user",
            source="local_api",
        )

    def candidate_propose_preferences(
        self,
        *,
        expected_preference_fingerprint: str,
        patch: dict[str, Any],
        profile_id: str = "primary",
    ) -> dict[str, Any]:
        """Save a Codex proposal; this method never applies preferences."""

        if "personalConstraints" in patch:
            raise PermissionError(
                "MCP偏好提案默认不能读取或修改personalConstraints"
            )
        draft = CandidatePreferenceService(self.repository).create_draft(
            expected_preference_fingerprint=expected_preference_fingerprint,
            patch=patch,
            profile_id=profile_id,
            actor="codex",
            source="mcp",
        )
        return {
            "draftId": draft["draftId"],
            "profileId": draft["profileId"],
            "status": draft["status"],
            "action": draft["action"],
            "basePreferenceFingerprint": draft["basePreferenceFingerprint"],
            "afterPreferenceFingerprint": draft["afterPreferenceFingerprint"],
            "patch": draft["patch"],
            "diff": draft["diff"],
            "impact": draft["impact"],
            "actor": draft["actor"],
            "source": draft["source"],
            "canApply": draft["canApply"],
            "createdAt": draft["createdAt"],
        }

    def candidate_apply_preference_draft(
        self,
        draft_id: str,
        *,
        expected_preference_fingerprint: str,
        local_authorization: str,
        authorization_note: str,
    ) -> dict[str, Any]:
        """Apply only with the fixed phrase for an explicit local user request."""

        required_phrase = "I_EXPLICITLY_AUTHORIZED_THIS_LOCAL_PREFERENCE_CHANGE"
        if local_authorization.strip() != required_phrase:
            raise PermissionError(
                "Codex应用偏好草稿需要固定的本地用户授权确认短语"
            )
        if not authorization_note.strip():
            raise PermissionError("Codex应用偏好草稿必须记录用户授权说明")
        result = CandidatePreferenceService(self.repository).apply_draft(
            draft_id,
            expected_preference_fingerprint=expected_preference_fingerprint,
            actor="codex",
            source="mcp",
            confirmed=True,
            authorization_note=authorization_note,
        )
        snapshot = result["preferences"]
        draft = result["draft"]
        return {
            "applied": True,
            "profileId": snapshot["profileId"],
            "version": snapshot["version"],
            "preferenceFingerprint": snapshot["preferenceFingerprint"],
            "factFingerprint": snapshot["factFingerprint"],
            "draft": {
                "draftId": draft["draftId"],
                "status": draft["status"],
                "action": draft["action"],
                "diff": draft["diff"],
                "impact": draft["impact"],
                "actor": draft["actor"],
                "source": draft["source"],
                "appliedVersion": draft["appliedVersion"],
            },
            "assessmentRefresh": result["assessmentRefresh"],
            "reassessmentPending": result["reassessmentPending"],
            "errorPresent": result["errorPresent"],
            "audit": result["audit"],
        }

    def strategy(self) -> dict[str, Any]:
        return recommend_strategy(self.repository.load_profile()).to_dict()

    def _candidate_location_service(self) -> Any:
        from .candidate_location_repository import CandidateLocationRepository
        from .candidate_location_service import CandidateLocationService

        return CandidateLocationService(CandidateLocationRepository(self.repository))

    def candidate_location_snapshot(
        self,
        profile_id: str = "primary",
    ) -> dict[str, Any]:
        return self._candidate_location_service().snapshot(profile_id)

    def save_candidate_recruitment_process_preference(
        self,
        *,
        payload: dict[str, Any],
        expected_fingerprint: str,
    ) -> dict[str, Any]:
        from .candidate_location_models import RecruitmentProcessPreference

        preference = RecruitmentProcessPreference(
            profile_id=str(payload.get("profileId", "primary")),
            interview_modes=list(payload.get("interviewModes", [])),
            max_interview_rounds=int(payload.get("maxInterviewRounds", 0)),
            accepts_written_test=payload.get("acceptsWrittenTest"),
            written_test_types=list(payload.get("writtenTestTypes", [])),
            take_home_max_minutes=int(payload.get("takeHomeMaxMinutes", 0)),
            onsite_travel_willingness=str(
                payload.get("onsiteTravelWillingness", "unknown")
            ),
            interview_auto_scheduling_enabled=(
                payload.get("interviewAutoSchedulingEnabled") is True
            ),
            interview_timezone=str(
                payload.get("interviewTimezone", "Asia/Shanghai")
            ),
            interview_availability_windows=list(
                payload.get("interviewAvailabilityWindows", [])
            ),
            interview_preferred_time_periods=list(
                payload.get(
                    "interviewPreferredTimePeriods",
                    ["morning", "afternoon"],
                )
            ),
            interview_default_duration_minutes=int(
                payload.get("interviewDefaultDurationMinutes", 60)
            ),
            interview_minimum_gap_minutes=int(
                payload.get("interviewMinimumGapMinutes", 120)
            ),
            interview_max_per_day=int(payload.get("interviewMaxPerDay", 1)),
            separate_onsite_locations_by_day=(
                payload.get("separateOnsiteLocationsByDay", True) is True
            ),
            actor="user",
            source="local_api",
        )
        return self._candidate_location_service().save_recruitment_process_preference(
            preference,
            expected_fingerprint=expected_fingerprint,
        )

    def save_candidate_commute_preference(
        self,
        *,
        payload: dict[str, Any],
        expected_fingerprint: str,
    ) -> dict[str, Any]:
        from .candidate_location_models import CommutePreference

        preference = CommutePreference(
            profile_id=str(payload.get("profileId", "primary")),
            nearby_search_enabled=bool(payload.get("nearbySearchEnabled", False)),
            max_one_way_minutes=int(payload.get("maxOneWayMinutes", 0)),
            transport_modes=list(payload.get("transportModes", [])),
            max_transfers=int(payload.get("maxTransfers", 0)),
            onsite_days_per_week=payload.get("onsiteDaysPerWeek"),
            commute_weight=int(payload.get("commuteWeight", 10)),
            actor="user",
            source="local_api",
        )
        return self._candidate_location_service().save_commute_preference(
            preference,
            expected_fingerprint=expected_fingerprint,
        )

    @staticmethod
    def _administrative_division(payload: Any) -> Any:
        if payload is None:
            return None
        from .candidate_location_models import AdministrativeDivisionRef

        return AdministrativeDivisionRef.from_dict(payload)

    def save_candidate_location_anchor(
        self,
        *,
        anchor_id: str,
        payload: dict[str, Any],
        expected_version: int | None,
        expected_collection_fingerprint: str,
    ) -> dict[str, Any]:
        from .candidate_location_models import CandidateLocationAnchor

        anchor = CandidateLocationAnchor(
            anchor_id=anchor_id,
            profile_id=str(payload.get("profileId", "primary")),
            label=str(payload.get("label", "")),
            country=self._administrative_division(payload.get("country")),
            province=self._administrative_division(payload.get("province")),
            city=self._administrative_division(payload.get("city")),
            district=self._administrative_division(payload.get("district")),
            county=self._administrative_division(payload.get("county")),
            saved_precision=str(payload.get("savedPrecision", "city")),
            actor="user",
            source="local_api",
        )
        return self._candidate_location_service().save_candidate_location_anchor(
            anchor,
            expected_version=expected_version,
            expected_collection_fingerprint=expected_collection_fingerprint,
        )

    def save_candidate_preferred_region(
        self,
        *,
        region_id: str,
        payload: dict[str, Any],
        expected_version: int | None,
        expected_collection_fingerprint: str,
    ) -> dict[str, Any]:
        from .candidate_location_models import PreferredRegion

        region = PreferredRegion(
            region_id=region_id,
            profile_id=str(payload.get("profileId", "primary")),
            country=self._administrative_division(payload.get("country")),
            province=self._administrative_division(payload.get("province")),
            city=self._administrative_division(payload.get("city")),
            district=self._administrative_division(payload.get("district")),
            county=self._administrative_division(payload.get("county")),
            priority=int(payload.get("priority", 50)),
            accepts_remote=bool(payload.get("acceptsRemote", False)),
            actor="user",
            source="local_api",
        )
        return self._candidate_location_service().save_preferred_region(
            region,
            expected_version=expected_version,
            expected_collection_fingerprint=expected_collection_fingerprint,
        )

    def grant_candidate_location_storage_authorization(
        self,
        *,
        profile_id: str,
        max_precision: str,
        purpose: str,
        confirmed: bool,
    ) -> dict[str, Any]:
        return self._candidate_location_service().grant_location_storage_authorization(
            profile_id=profile_id,
            max_precision=max_precision,
            purpose=purpose,
            confirmed=confirmed,
        )

    def save_candidate_private_location(
        self,
        *,
        anchor_id: str,
        payload: dict[str, Any],
        storage_authorization_id: str,
        expected_anchor_version: int,
    ) -> dict[str, Any]:
        from .candidate_location_models import PrivateCandidateLocation

        private_location = PrivateCandidateLocation(
            precision=str(payload.get("precision", "")),
            address_text=str(payload.get("addressText", "")),
            station_text=str(payload.get("stationText", "")),
            landmark_text=str(payload.get("landmarkText", "")),
            latitude=payload.get("latitude"),
            longitude=payload.get("longitude"),
        )
        return self._candidate_location_service().save_private_location(
            anchor_id,
            private_location=private_location,
            storage_authorization_id=storage_authorization_id,
            expected_anchor_version=expected_anchor_version,
        )

    def purge_candidate_private_location(
        self,
        anchor_id: str,
        *,
        expected_anchor_version: int,
        storage_authorization_id: str,
    ) -> dict[str, Any]:
        return self._candidate_location_service().purge_private_location(
            anchor_id,
            expected_anchor_version=expected_anchor_version,
            storage_authorization_id=storage_authorization_id,
        )

    def revoke_candidate_location_storage_authorization(
        self,
        authorization_id: str,
    ) -> dict[str, Any]:
        return self._candidate_location_service().revoke_location_storage_authorization(
            authorization_id
        )

    def save_opportunity_location(
        self,
        *,
        opportunity_id: str,
        payload: dict[str, Any],
        expected_version: int | None,
    ) -> dict[str, Any]:
        from .candidate_location_models import OpportunityLocation

        location = OpportunityLocation(
            opportunity_id=opportunity_id,
            raw_text=str(payload.get("rawText", "")),
            source_type=str(payload.get("sourceType", "")),
            source_reference=str(payload.get("sourceReference", "")),
            country=self._administrative_division(payload.get("country")),
            province=self._administrative_division(payload.get("province")),
            city=self._administrative_division(payload.get("city")),
            district=self._administrative_division(payload.get("district")),
            county=self._administrative_division(payload.get("county")),
            structured_precision=str(payload.get("structuredPrecision", "unknown")),
            address_sufficient_for_routing=bool(
                payload.get("addressSufficientForRouting", False)
            ),
            latitude=payload.get("latitude"),
            longitude=payload.get("longitude"),
            actor="user",
        )
        return self._candidate_location_service().save_opportunity_location(
            location,
            expected_version=expected_version,
        )

    def grant_candidate_route_authorization(
        self,
        *,
        profile_id: str,
        provider_name: str,
        max_precision: str,
        purpose: str,
        single_use: bool,
        confirmed: bool,
    ) -> dict[str, Any]:
        return self._candidate_location_service().grant_route_authorization(
            profile_id=profile_id,
            provider_name=provider_name,
            max_precision=max_precision,
            purpose=purpose,
            single_use=single_use,
            confirmed=confirmed,
        )

    def revoke_candidate_route_authorization(
        self,
        authorization_id: str,
    ) -> dict[str, Any]:
        return self._candidate_location_service().revoke_route_authorization(
            authorization_id
        )

    def assess_candidate_commute(
        self,
        *,
        profile_id: str,
        opportunity_id: str,
        transport_mode: str,
        use_saved_origin: bool,
        anchor_id: str,
        one_time_origin: dict[str, Any] | None,
        route_authorization_id: str,
    ) -> dict[str, Any]:
        from .candidate_location_models import PrivateCandidateLocation

        if use_saved_origin != bool(anchor_id):
            raise ValueError("useSavedOrigin=true requires exactly one explicit anchorId")
        if one_time_origin is not None and (use_saved_origin or anchor_id):
            raise ValueError("oneTimeOrigin and saved anchor origin are mutually exclusive")
        origin = (
            PrivateCandidateLocation(
                precision=str(one_time_origin.get("precision", "")),
                address_text=str(one_time_origin.get("addressText", "")),
                station_text=str(one_time_origin.get("stationText", "")),
                landmark_text=str(one_time_origin.get("landmarkText", "")),
                latitude=one_time_origin.get("latitude"),
                longitude=one_time_origin.get("longitude"),
            )
            if one_time_origin is not None
            else None
        )
        return self._candidate_location_service().assess_commute(
            profile_id=profile_id,
            opportunity_id=opportunity_id,
            transport_mode=transport_mode,
            anchor_id=anchor_id if use_saved_origin else "",
            one_time_origin=origin,
            route_provider=None,
            route_authorization_id=route_authorization_id,
        )

    def jobs(
        self,
        *,
        status: str = "",
        query: str = "",
        limit: int = 50,
        include_archived: bool = False,
    ) -> list[dict[str, Any]]:
        normalized_status = status.strip()
        normalized_query = query.casefold().strip()
        assessment_scores = self.repository.assessment_scores()
        rows: list[dict[str, Any]] = []
        for opportunity in self.repository.list_opportunities():
            if normalized_status and opportunity.status.value != normalized_status:
                continue
            if (
                not normalized_status
                and not include_archived
                and opportunity.status.value == "archived"
            ):
                continue
            searchable = " ".join(
                (
                    opportunity.company_name,
                    opportunity.job_title,
                    opportunity.city,
                    opportunity.jd_text,
                )
            ).casefold()
            if normalized_query and normalized_query not in searchable:
                continue
            score_freshness = assessment_freshness(
                self.repository,
                opportunity.opportunity_id,
            )
            salary_cash = salary_cash_range(opportunity.salary_text)
            rows.append(
                {
                    "opportunityId": opportunity.opportunity_id,
                    "companyName": opportunity.company_name,
                    "jobTitle": opportunity.job_title,
                    "status": opportunity.status.value,
                    "city": opportunity.city,
                    "salaryText": opportunity.salary_text,
                    "salaryCash": (
                        salary_cash.to_dict()
                        if salary_cash is not None
                        else None
                    ),
                    "employmentType": opportunity.employment_type,
                    "source": opportunity.source,
                    "dataQualityState": opportunity.data_quality_state,
                    "rankEligible": (
                        opportunity.data_quality_state == "qualified"
                        and opportunity.status.value not in {"archived", "rejected"}
                    ),
                    "totalScore": (
                        assessment_scores.get(opportunity.opportunity_id)
                        if opportunity.data_quality_state == "qualified"
                        and score_freshness["current"]
                        else None
                    ),
                    "scoreState": score_freshness["state"],
                    "updatedAt": opportunity.updated_at,
                }
            )
        rows.sort(
            key=lambda item: (
                -(item["totalScore"] if isinstance(item["totalScore"], int) else -1),
                str(item["updatedAt"]),
            )
        )
        return rows[: max(1, min(limit, 200))]

    def jobs_query(
        self,
        *,
        filters: dict[str, Any] | None = None,
        sort: list[dict[str, Any]] | None = None,
        limit: int = 50,
    ) -> dict[str, Any]:
        # The dossier-backed query workspace is intentionally loaded on demand;
        # basic status/profile/API startup should not materialize every job.
        from .opportunity_query_service import OpportunityQueryService

        return OpportunityQueryService(self.repository).query(
            filters=filters,
            sort=sort,
            limit=limit,
        )

    def job_filter_presets(self, profile_id: str = "primary") -> list[dict[str, Any]]:
        from .opportunity_query_service import CandidateJobFilterPresetService

        return CandidateJobFilterPresetService(self.repository).list(profile_id)

    def job_filter_preset(self, preset_id: str) -> dict[str, Any]:
        from .opportunity_query_service import CandidateJobFilterPresetService

        preset = CandidateJobFilterPresetService(self.repository).get(preset_id)
        if preset is None:
            raise ValueError("saved job filter preset does not exist")
        return preset

    def save_job_filter_preset(
        self,
        *,
        preset_id: str,
        name: str,
        filters: dict[str, Any] | None,
        sort: list[dict[str, Any]] | None,
        profile_id: str = "primary",
        expected_version: int | None = None,
    ) -> dict[str, Any]:
        from .opportunity_query_service import CandidateJobFilterPresetService

        return CandidateJobFilterPresetService(self.repository).save(
            preset_id=preset_id,
            name=name,
            filters=filters,
            sort=sort,
            profile_id=profile_id,
            expected_version=expected_version,
        )

    def delete_job_filter_preset(
        self,
        preset_id: str,
        *,
        expected_version: int | None = None,
    ) -> dict[str, Any]:
        from .opportunity_query_service import CandidateJobFilterPresetService

        return {
            "presetId": preset_id.strip(),
            "deleted": CandidateJobFilterPresetService(self.repository).delete(
                preset_id,
                expected_version=expected_version,
            ),
        }

    def archive_jobs(
        self,
        *,
        requests: list[dict[str, str]],
        reason_code: str,
        reason_note: str = "",
    ) -> dict[str, Any]:
        return self.repository.archive_opportunities_batch(
            requests,
            reason_code=reason_code,
            reason_note=reason_note,
            actor="codex",
        )

    def import_public_job(
        self,
        *,
        company_name: str,
        job_title: str,
        city: str,
        salary_text: str,
        employment_type: str,
        source: str,
        source_url: str,
        source_title: str,
        jd_text: str,
        captured_at: str,
        published_at: str = "",
        external_id: str = "",
        industry: str = "",
        recruiter_name: str = "",
        recruiter_activity_text: str = "",
        recruiter_activity_observed_at: str = "",
        recruiter_activity_source: str = "",
        search_direction_id: str = "",
        search_direction: str = "",
        discovery_keyword: str = "",
    ) -> dict[str, Any]:
        if not source_url.strip().startswith(("https://", "http://")):
            raise ValueError("公开岗位必须提供可核验的 HTTP(S) 来源")
        if not company_name.strip() or not job_title.strip():
            raise ValueError("公司名称和岗位名称不能为空")
        if len(jd_text.strip()) < 80:
            raise ValueError("公开岗位 JD 过短，无法形成可核验的要求账本")
        listing_kwargs: dict[str, Any] = {
            "external_id": external_id.strip(),
            "source": source.strip() or "公开招聘",
            "company_name": company_name.strip(),
            "job_title": job_title.strip(),
            "city": city.strip(),
            "salary_text": salary_text.strip(),
            "detail_url": source_url.strip(),
            "jd_text": jd_text.strip(),
            "published_at": published_at.strip(),
            "employment_type": employment_type.strip(),
            "source_page_url": source_url.strip(),
            "source_page_title": source_title.strip() or job_title.strip(),
            "raw_metadata": {"industry": industry.strip()} if industry.strip() else {},
            "recruiter_name": recruiter_name.strip(),
            "recruiter_activity_text": recruiter_activity_text.strip(),
            "recruiter_activity_observed_at": (
                recruiter_activity_observed_at.strip()
            ),
            "recruiter_activity_source": (
                recruiter_activity_source.strip() or source.strip()
            ),
        }
        if captured_at.strip():
            listing_kwargs["captured_at"] = captured_at.strip()
        listing = BrowserJobListing(**listing_kwargs)
        result = JobImportService(self.repository).import_listings(
            [listing],
            search_direction_id=search_direction_id,
            search_direction=search_direction,
            discovery_keyword=discovery_keyword,
        )
        if not result.opportunity_ids:
            raise ValueError("公开岗位未能导入")
        opportunity_id = result.opportunity_ids[0]
        return {
            "created": result.created,
            "updated": result.updated,
            "skipped": result.skipped,
            "opportunityId": opportunity_id,
            "job": self.job(opportunity_id),
        }

    def job(self, opportunity_id: str) -> dict[str, Any]:
        opportunity = self.repository.get_opportunity(opportunity_id.strip())
        if opportunity is None:
            raise ValueError("岗位不存在")
        assessment = self.repository.get_assessment(opportunity.opportunity_id)
        score_freshness = assessment_freshness(
            self.repository,
            opportunity.opportunity_id,
        )
        salary_cash = salary_cash_range(opportunity.salary_text)
        return {
            "opportunity": opportunity.to_dict(),
            "salaryCash": (
                salary_cash.to_dict()
                if salary_cash is not None
                else None
            ),
            "assessment": (
                assessment.to_dict()
                if assessment is not None and score_freshness["current"]
                else None
            ),
            "assessmentFreshness": score_freshness,
            "researchEvidence": [
                asdict(item)
                for item in self.repository.list_research_evidence_context(
                    opportunity.opportunity_id
                )
            ],
            "jobRequirements": [
                asdict(item)
                for item in self.repository.list_job_requirements(
                    opportunity.opportunity_id
                )
            ],
            "applicationDrafts": [
                {
                    "draftId": item.draft_id,
                    "status": item.status,
                    "version": item.version,
                    "updatedAt": item.updated_at,
                    "approvedAt": item.approved_at,
                }
                for item in self.repository.list_application_drafts(
                    opportunity.opportunity_id
                )
            ],
        }

    def job_decision_dossier(self, opportunity_id: str) -> dict[str, Any]:
        return self.control.decision_dossier(opportunity_id)

    def job_decision_workspace(self, opportunity_id: str) -> dict[str, Any]:
        from .opportunity_decision_dossier import OpportunityDecisionDossierService

        return OpportunityDecisionDossierService(self.repository).build(
            opportunity_id,
            include_private_preferences=True,
        )

    def record_job_details(
        self,
        *,
        opportunity_id: str,
        jd_text: str,
        role_responsibilities: str,
        source_url: str,
        source_title: str,
        captured_at: str = "",
        source_type: str = "recruitment_platform",
        location: dict[str, Any] | None = None,
    ) -> dict[str, object]:
        return JobDetailRecordingService(self.repository).record(
            opportunity_id=opportunity_id,
            jd_text=jd_text,
            role_responsibilities=role_responsibilities,
            source_url=source_url,
            source_title=source_title,
            captured_at=captured_at,
            source_type=source_type,
            collector="codex",
            location=location,
        )

    def company_research_plan(self, opportunity_id: str) -> dict[str, Any]:
        return CompanyResearchService(self.repository).build_plan(opportunity_id)

    def company_research_evidence(self, opportunity_id: str) -> list[dict[str, Any]]:
        return CompanyResearchService(self.repository).list_evidence(opportunity_id)

    def company_candidate_brief(self, opportunity_id: str) -> dict[str, Any]:
        return CompanyResearchService(self.repository).build_candidate_brief(
            opportunity_id
        )

    def record_company_research(
        self,
        *,
        opportunity_id: str,
        category: str,
        source_url: str,
        source_title: str,
        summary: str,
        confidence: int = 70,
        stance: str = "neutral",
        claim_type: str = "reported_claim",
        source_type: str = "public_web",
        source_tier: str = "secondary",
        published_at: str = "",
        source_excerpt: str = "",
        scope: str = "",
    ) -> dict[str, Any]:
        return CompanyResearchService(self.repository).record(
            opportunity_id=opportunity_id,
            category=category,
            source_url=source_url,
            source_title=source_title,
            summary=summary,
            confidence=confidence,
            stance=stance,
            claim_type=claim_type,
            source_type=source_type,
            source_tier=source_tier,
            published_at=published_at,
            source_excerpt=source_excerpt,
            scope=scope,
        )

    def database_health(self) -> dict[str, Any]:
        try:
            report = self.repository.integrity_report()
        except Exception:
            return {
                "state": "unavailable",
                "healthy": False,
                "initialized": True,
                "readOnly": False,
                "schemaVersion": None,
                "expectedSchemaVersion": CAREER_SCHEMA_VERSION,
                "upgradeRequired": False,
                "quickCheckPassed": False,
                "foreignKeyViolationCount": 0,
                "journalMode": "",
                "databaseSizeBytes": 0,
                "tableCounts": {},
            }
        quick_check_passed = report.get("quickCheck") == ["ok"]
        schema_version = int(report.get("schemaVersion", 0))
        expected_schema_version = int(report.get("expectedSchemaVersion", 0))
        healthy = bool(report.get("healthy"))
        if schema_version < expected_schema_version:
            state = "upgrade_required"
        elif schema_version > expected_schema_version:
            state = "incompatible_schema"
        elif healthy:
            state = "ready"
        else:
            state = "unhealthy"
        return {
            "state": state,
            "healthy": healthy and state == "ready",
            "initialized": True,
            "readOnly": False,
            "schemaVersion": schema_version,
            "expectedSchemaVersion": expected_schema_version,
            "upgradeRequired": state == "upgrade_required",
            "quickCheckPassed": quick_check_passed,
            "foreignKeyViolationCount": int(
                report.get("foreignKeyViolationCount", 0)
            ),
            "journalMode": str(report.get("journalMode", "")),
            "databaseSizeBytes": int(report.get("databaseSizeBytes", 0)),
            "tableCounts": dict(report.get("tableCounts", {})),
        }

    def create_diagnostic_bundle(self, bundle_name: str = "") -> dict[str, object]:
        """Create a redacted local bundle under project outputs/diagnostics."""

        project_root = Path(__file__).resolve().parents[4]
        return DiagnosticBundleService(
            self.repository,
            project_root=project_root,
            browser_database_path=default_bridge_database_path(),
            config_path=ConfigRepository().path,
        ).create(bundle_name).to_dict()

    def create_database_backup(self, destination: Path | None = None) -> dict[str, Any]:
        return self.repository.create_backup(destination)

    def job_requirements(self, opportunity_id: str) -> dict[str, Any]:
        return JobRequirementLedgerService(self.repository).list(opportunity_id)

    def sync_job_requirements(self, opportunity_id: str) -> dict[str, Any]:
        return JobRequirementLedgerService(self.repository).sync_opportunity(
            opportunity_id
        )

    def record_hr_requirements(
        self,
        opportunity_id: str,
        message_text: str,
    ) -> dict[str, Any]:
        return JobRequirementLedgerService(self.repository).record_hr_message(
            opportunity_id,
            message_text,
        )

    def learning_gaps(
        self,
        *,
        limit: int = 100,
        direction_id: str = "",
    ) -> dict[str, Any]:
        return JobRequirementLedgerService(self.repository).learning_gap_report(
            limit,
            direction_id=direction_id,
        )

    def requirement_intelligence_workspace(
        self,
        opportunity_id: str,
        *,
        market_limit: int = 100,
    ) -> dict[str, Any]:
        from .requirement_intelligence_v2 import (
            RequirementIntelligenceV2Service,
        )

        if self.repository.get_opportunity(opportunity_id) is None:
            raise KeyError("opportunity not found")
        return RequirementIntelligenceV2Service(self.repository).build(
            opportunity_id,
            market_limit=market_limit,
        )

    def requirement_intelligence_market(
        self,
        *,
        limit: int = 100,
    ) -> dict[str, Any]:
        from .requirement_intelligence_v2 import (
            RequirementIntelligenceV2Service,
        )

        return RequirementIntelligenceV2Service(self.repository).market_snapshot(
            limit=limit,
        )

    def application_readiness(self, opportunity_id: str) -> dict[str, Any]:
        return ApplicationReadinessService(self.repository).evaluate(opportunity_id)

    def create_application_draft(self, opportunity_id: str) -> dict[str, Any]:
        # Drafting is local preparation, so preference/score gaps remain
        # advisory here. Current JD, profile, evidence, listing, and freshness
        # checks still bind the resulting draft before any external execution.
        return ApplicationDraftService(self.repository).create(
            opportunity_id,
            advisory_only_constraints=True,
        )

    def application_drafts(self, opportunity_id: str = "") -> list[dict[str, Any]]:
        return ApplicationDraftService(self.repository).list(opportunity_id)

    def application_draft(self, draft_id: str) -> dict[str, Any]:
        return ApplicationDraftService(self.repository).get(draft_id)

    def workflow_plan(self, opportunity_id: str) -> dict[str, Any]:
        return CareerWorkflowService(self.repository).plan(opportunity_id)

    def workflow_seed_next(self, opportunity_id: str) -> dict[str, Any]:
        return CareerWorkflowService(self.repository).seed_next(
            opportunity_id,
            actor="codex",
        )

    def portfolio_plan(self, limit: int = 20) -> dict[str, Any]:
        return CareerWorkflowService(self.repository).portfolio_plan(limit)

    def seed_portfolio_next(self, limit: int = 20) -> dict[str, Any]:
        return CareerWorkflowService(self.repository).seed_portfolio_next(
            limit,
            actor="codex",
        )

    # Resume Studio -----------------------------------------------------

    def resume_documents(self, profile_id: str = "primary") -> list[dict[str, Any]]:
        studio = ResumeStudioService(self.repository)
        rows: list[dict[str, Any]] = []
        for document in studio.repository.list_documents(profile_id):
            head = studio.repository.head_revision(document.resume_id)
            rows.append(
                {
                    "resumeId": document.resume_id,
                    "documentKey": document.document_key,
                    "profileId": document.profile_id,
                    "documentKind": document.document_kind,
                    "opportunityId": document.opportunity_id,
                    "title": document.title,
                    "headRevisionId": document.head_revision_id,
                    "headVersion": head.version if head else 0,
                    "headStatus": head.status if head else "",
                    "updatedAt": document.updated_at,
                }
            )
        return rows

    def resume_revisions(self, resume_id: str) -> list[dict[str, Any]]:
        studio = ResumeStudioService(self.repository)
        document = studio.repository.get_document(resume_id.strip())
        if document is None:
            raise ValueError("简历文档不存在")
        return [
            {
                "revisionId": revision.revision_id,
                "resumeId": revision.resume_id,
                "parentRevisionId": revision.parent_revision_id,
                "version": revision.version,
                "contentHash": revision.content_hash,
                "status": revision.status,
                "createdBy": revision.created_by,
                "createdAt": revision.created_at,
                "updatedAt": revision.updated_at,
            }
            for revision in studio.repository.list_revisions(document.resume_id)
        ]

    def resume_revision(self, revision_id: str) -> dict[str, Any]:
        studio = ResumeStudioService(self.repository)
        revision = studio.repository.get_revision(revision_id.strip())
        if revision is None:
            raise ValueError("简历修订不存在")
        document = studio.repository.get_document(revision.resume_id)
        if document is None:
            raise ValueError("简历修订关联的文档不存在")
        return {
            "document": _json_compatible(document),
            "revision": _resume_revision_payload(revision),
            "factIntegrityAudit": studio.integrity_report(revision).to_dict(),
            "atsAudit": studio.ats_audit(revision.revision_id).to_dict(),
            "isHead": document.head_revision_id == revision.revision_id,
            "approvalAllowedForCodex": False,
            "liveExternalWritesEnabled": False,
        }

    def resume_create_master(self, profile_id: str = "primary") -> dict[str, Any]:
        revision = ResumeStudioService(self.repository).create_master(profile_id)
        return self.resume_revision(revision.revision_id)

    def resume_create_job_variant(
        self,
        opportunity_id: str,
        *,
        base_revision_id: str = "",
    ) -> dict[str, Any]:
        revision = ResumeStudioService(self.repository).create_variant(
            opportunity_id,
            base_revision_id=base_revision_id,
        )
        return self.resume_revision(revision.revision_id)

    def resume_save_codex_revision(
        self,
        *,
        resume_id: str,
        expected_head_revision_id: str,
        content: dict[str, Any],
    ) -> dict[str, Any]:
        studio = ResumeStudioService(self.repository)
        document = studio.repository.get_document(resume_id.strip())
        head = studio.repository.head_revision(resume_id.strip())
        if document is None or head is None:
            raise ValueError("简历文档或当前修订不存在")
        if head.revision_id != expected_head_revision_id.strip():
            raise ValueError("简历已被其他操作更新，请刷新后重试")
        proposed = ResumeContent.from_dict(content)
        if any(_private_resume_block(block) for block in proposed.blocks):
            raise ValueError("Codex 不能读取、添加或改写本地身份与联系方式块")
        protected_blocks = [
            (index, block)
            for index, block in enumerate(head.content.blocks)
            if _private_resume_block(block)
        ]
        protected_ids = {block.block_id for _, block in protected_blocks}
        if any(block.block_id in protected_ids for block in proposed.blocks):
            raise ValueError("Codex 不能覆盖本地身份与联系方式内容块")
        profile = self.repository.load_profile(document.profile_id)
        private_values = {
            str(getattr(profile, field, "")).strip()
            for field in PRIVATE_RESUME_PROFILE_FIELDS
            if str(getattr(profile, field, "")).strip()
        }
        if any(
            private_value in f"{block.title}\n{block.text}"
            for block in proposed.blocks
            for private_value in private_values
        ):
            raise ValueError("Codex 简历修订不得写入本地身份或联系方式值")
        merged_blocks = list(proposed.blocks)
        for index, protected_block in protected_blocks:
            merged_blocks.insert(min(index, len(merged_blocks)), protected_block)
        proposed = replace(proposed, blocks=merged_blocks)
        revision = studio.save_revision(
            resume_id,
            proposed,
            expected_head_revision_id=expected_head_revision_id,
            created_by="codex",
            confirm_fact_preserving=False,
        )
        result = self.resume_revision(revision.revision_id)
        result["diffFromPrevious"] = studio.diff(
            expected_head_revision_id,
            revision.revision_id,
        )
        return result

    def resume_diff(
        self,
        from_revision_id: str,
        to_revision_id: str,
    ) -> dict[str, Any]:
        return ResumeStudioService(self.repository).diff(
            from_revision_id,
            to_revision_id,
        )

    # Interview Lab -----------------------------------------------------

    def interview_sessions(self, opportunity_id: str = "") -> list[dict[str, Any]]:
        return InterviewLabService(self.repository).list_sessions(opportunity_id)

    def interview_session(self, session_id: str) -> dict[str, Any]:
        return InterviewLabService(self.repository).get_session(session_id)

    def interview_context(self, session_id: str) -> dict[str, Any]:
        lab = InterviewLabService(self.repository)
        session = InterviewLabRepository(self.repository).get_session(session_id.strip())
        if session is None:
            raise ValueError("面试会话不存在")
        context = lab.reasoning_context(session.session_id)
        return {
            "sessionId": session.session_id,
            "context": context,
            "freshness": lab.session_freshness(session.session_id),
            "hiddenRubricIncluded": False,
            "candidateFactsRemainReadOnly": True,
            "liveExternalWritesEnabled": False,
        }

    def interview_create_codex_session(
        self,
        *,
        opportunity_id: str,
        mode: str,
        session_purpose: str = "practice",
        round_type: str = "comprehensive",
        difficulty: str = "normal",
        question_count: int = 5,
        model: str = "codex_local",
    ) -> dict[str, Any]:
        selection = {"provider": "codex", "model": model.strip() or "codex_local"}
        return InterviewLabService(self.repository).create_session(
            opportunity_id=opportunity_id,
            mode=mode,
            session_purpose=session_purpose,
            round_type=round_type,
            difficulty=difficulty,
            question_count=question_count,
            interviewer_reasoner=selection,
            candidate_reasoner=selection,
            evaluator_reasoner=selection,
        )

    def interview_submit_codex_question_set(
        self,
        session_id: str,
        question_set: dict[str, Any],
    ) -> dict[str, Any]:
        reasoner = CodexStaticInterviewReasoner(question_set=question_set)
        return InterviewLabService(
            self.repository,
            reasoners={"codex": reasoner},
        ).generate_question_set(session_id)

    def interview_submit_codex_ai_answer(
        self,
        *,
        session_id: str,
        question_id: str,
        ai_answer: dict[str, Any],
    ) -> dict[str, Any]:
        session = InterviewLabRepository(self.repository).get_session(session_id.strip())
        if session is None:
            raise ValueError("面试会话不存在")
        if session.mode != "ai_demonstration":
            raise ValueError("Codex 只能在 AI 示范模式写入 ai_candidate 回答，不能冒充真人用户")
        # ``generate_ai_answer`` performs a pre-write fact audit through the
        # evaluator reasoner, while the MCP contract intentionally submits the
        # six-dimension evaluation in a later, separate step.  Supply only the
        # conservative empty finding set here: reference validation and the
        # deterministic unbound-literal guard still run before persistence, and
        # no InterviewEvaluation is created until
        # ``interview_submit_codex_evaluation`` is called explicitly.
        reasoner = CodexStaticInterviewReasoner(
            candidate_answer=ai_answer,
            evaluation={"evidenceFindings": []},
        )
        return InterviewLabService(
            self.repository,
            reasoners={"codex": reasoner},
        ).generate_ai_answer(session_id, question_id)

    def interview_submit_codex_evaluation(
        self,
        *,
        session_id: str,
        answer_turn_id: str,
        evaluation: dict[str, Any],
    ) -> dict[str, Any]:
        reasoner = CodexStaticInterviewReasoner(evaluation=evaluation)
        return InterviewLabService(
            self.repository,
            reasoners={"codex": reasoner},
        ).evaluate_answer(session_id, answer_turn_id)

    def interview_submit_codex_report(
        self,
        session_id: str,
        report: dict[str, Any],
    ) -> dict[str, Any]:
        reasoner = CodexStaticInterviewReasoner(session_report=report)
        return InterviewLabService(
            self.repository,
            reasoners={"codex": reasoner},
        ).complete_session(session_id)

    # Offer Decision Desk ----------------------------------------------

    def offer_packages(self) -> list[dict[str, Any]]:
        repository = OfferDecisionRepository(self.repository)
        return [
            {
                "package": _json_compatible(package),
                "versions": [
                    _json_compatible(version)
                    for version in repository.list_versions(package.offer_id)
                ],
            }
            for package in repository.list_packages()
        ]

    def offer_package(self, offer_id: str) -> dict[str, Any]:
        repository = OfferDecisionRepository(self.repository)
        package = repository.get_package(offer_id.strip())
        if package is None:
            raise ValueError("Offer 记录不存在")
        return {
            "package": _json_compatible(package),
            "versions": [
                _json_compatible(version)
                for version in repository.list_versions(package.offer_id)
            ],
            "liveExternalWritesEnabled": False,
        }

    def offer_version(self, offer_version_id: str) -> dict[str, Any]:
        repository = OfferDecisionRepository(self.repository)
        version = repository.get_version(offer_version_id.strip())
        if version is None:
            raise ValueError("Offer 版本不存在")
        scenario = repository.active_scenario(version.offer_version_id)
        return {
            "version": _json_compatible(version),
            "claims": _json_compatible(
                repository.list_claims(version.offer_version_id)
            ),
            "resolutions": _json_compatible(
                repository.list_resolutions(version.offer_version_id)
            ),
            "activeScenario": _json_compatible(scenario) if scenario else None,
            "codexMayReviewResolveOrConfirm": False,
            "liveExternalWritesEnabled": False,
        }

    def offer_create_codex_draft(
        self,
        *,
        opportunity_id: str = "",
        offer_id: str = "",
        source_label: str = "",
        source_fingerprint: str = "",
    ) -> dict[str, Any]:
        repository = OfferDecisionRepository(self.repository)
        if offer_id.strip():
            package = repository.get_package(offer_id.strip())
            if package is None:
                raise ValueError("Offer 记录不存在")
            if opportunity_id.strip() and opportunity_id.strip() != package.opportunity_id:
                raise ValueError("岗位标识与 Offer 记录不一致")
            version = repository.create_revision(
                package.offer_id,
                source_label=source_label,
                source_fingerprint=source_fingerprint,
                created_by="codex",
            )
        else:
            normalized_opportunity = opportunity_id.strip()
            if self.repository.get_opportunity(normalized_opportunity) is None:
                raise ValueError("岗位不存在，不能创建 Offer 草稿")
            package, version = repository.create_offer(
                normalized_opportunity,
                source_label=source_label,
                source_fingerprint=source_fingerprint,
                created_by="codex",
            )
        return {
            "package": _json_compatible(package),
            "version": _json_compatible(version),
            "reviewed": False,
            "confirmed": False,
            "liveExternalWritesEnabled": False,
        }

    def offer_add_codex_sourced_claim(
        self,
        *,
        offer_version_id: str,
        term_code: str,
        value: Any,
        claim_type: str,
        source_type: str,
        source_reference: str,
        source_excerpt: str = "",
        confidence: int = 80,
    ) -> dict[str, Any]:
        normalized_reference = source_reference.strip()
        if not normalized_reference:
            raise ValueError("Codex 写入 Offer 条款时必须保留可追溯来源")
        normalized_source = OfferSourceType(source_type)
        if normalized_source is OfferSourceType.MANUAL:
            raise ValueError("Codex 不能把人工录入标记当作自己的来源")
        claim = OfferTermClaim(
            claim_id=f"offer_claim_{uuid4().hex}",
            offer_version_id=offer_version_id.strip(),
            term_code=term_code.strip(),
            value=value,
            claim_type=OfferClaimType(claim_type),
            source_type=normalized_source,
            source_reference=normalized_reference,
            source_excerpt=source_excerpt.strip(),
            confidence=confidence,
            review_status=OfferReviewStatus.UNREVIEWED,
        )
        stored = OfferDecisionRepository(self.repository).add_claim(
            claim,
            actor="codex",
        )
        return {
            "claim": _json_compatible(stored),
            "reviewed": False,
            "confirmed": False,
            "codexMayResolve": False,
            "liveExternalWritesEnabled": False,
        }

    def offer_calculate(self, offer_version_id: str) -> dict[str, Any]:
        repository = OfferDecisionRepository(self.repository)
        version = repository.get_version(offer_version_id.strip())
        if version is None:
            raise ValueError("Offer 版本不存在")
        if version.status is not OfferVersionStatus.USER_CONFIRMED:
            raise ValueError("只有用户已确认的 Offer 版本可以进入测算")
        scenario = repository.active_scenario(version.offer_version_id)
        calculation = OfferDecisionService(repository).calculate(
            version.offer_version_id,
            scenario_id=scenario.scenario_id if scenario else "",
        )
        return calculation.to_dict()

    def offer_compare(
        self,
        offer_version_ids: list[str],
        *,
        profile_id: str = "primary",
    ) -> dict[str, Any]:
        repository = OfferDecisionRepository(self.repository)
        preferences = repository.active_preferences(profile_id.strip() or "primary")
        if preferences is None:
            raise ValueError("尚未保存用户确认的 Offer 比较偏好")
        # SQLite JSON decoding normalizes numeric zero to ``0.0`` for float
        # fields. Rebind the semantic fingerprint to that read projection
        # before the pure comparison; no preference is persisted here.
        preferences = preferences.with_fingerprint()
        scenario_ids: dict[str, str] = {}
        for version_id in offer_version_ids:
            scenario = repository.active_scenario(version_id)
            if scenario is not None:
                scenario_ids[version_id] = scenario.scenario_id
        return OfferDecisionService(repository).compare(
            offer_version_ids,
            preferences,
            scenario_ids=scenario_ids,
        )
