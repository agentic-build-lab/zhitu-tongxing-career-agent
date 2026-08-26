from __future__ import annotations

from dataclasses import asdict
from hashlib import sha256
import json
import math
import mimetypes
import os
import re
import secrets
import tempfile
import threading
import time
from typing import Callable
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlparse

from candidate_platform_plugins import PlatformPluginRegistry

from .application_draft import ApplicationDraftService
from .application_profile import CandidateApplicationProfileService
from .browser_automation import BrowserRuntime, validate_navigation_url
from .boss_desktop_execution import PywinautoBossDesktopBackend
from .candidate_automation_store import CandidateAutomationStore
from .candidate_conversion_attribution import CandidateConversionAttributionService
from .candidate_gold_path_acceptance import CandidateGoldPathAcceptanceService
from .candidate_pipeline_scheduler import CandidatePipelineScheduler
from .candidate_contribution_hypotheses import (
    CandidateContributionHypothesisService,
)
from .candidate_communication_web_facade import CandidateCommunicationWebFacade
from .candidate_follow_up_planning import (
    CANDIDATE_FOLLOW_UP_WEB_CONTRACT,
    CandidateFollowUpPlanningService,
)
from .candidate_platform_capability_web_facade import (
    CandidatePlatformCapabilityWebFacade,
)
from .boss_platform_access import BossPlatformAccessController, is_boss_url
from .boss_safety_center import (
    BOSS_SAFETY_CENTER_CONTRACT,
    BossSafetyCenterService,
)
from candidate_platform_plugins import PlatformAccessBlocked
from .candidate_interview_planning_web import (
    CandidateInterviewPlanningUnavailableError,
    CandidateInterviewPlanningWebFacade,
)
from .candidate_interview_schedule_models import (
    CandidateScheduleConflictError,
    CandidateScheduleStateError,
)
from .candidate_evidence import CandidateEvidenceService
from .candidate_location_models import (
    AdministrativeDivisionRef,
    CandidateLocationAnchor,
    CommutePreference,
    LOCATION_PRECISION_RANK,
    PreferredRegion,
    PrivateCandidateLocation,
    RecruitmentProcessPreference,
)
from .candidate_location_repository import (
    CandidateLocationConflictError,
    CandidateLocationRepository,
    CandidateLocationVersionConflictError,
)
from .candidate_location_service import CandidateLocationService, RouteProvider
from .candidate_preference_service import (
    CandidatePreferenceConflictError,
    CandidatePreferenceDraftNotFoundError,
    CandidatePreferenceService,
)
from .candidate_resume_presentation_web import (
    CandidateResumePresentationWebService,
)
from .candidate_resume_delivery import resume_delivery_filename
from .candidate_web_projection import CandidateWebProjection
from .candidate_web_security import CandidateWebSessionSecurity
from .career_store import CareerRepository
from .career_interview_reasoner import CareerInterviewReasoner
from .company_360_workspace import Company360WorkspaceService
from .company_research_execution import (
    CompanyResearchExecutionService,
    create_company_search_provider,
)
from .document_analysis_orchestrator import DocumentAnalysisOrchestrator
from .job_requirement_ledger import JobRequirementLedgerService
from .learning_models import LearningPlan, LearningTask
from .learning_plan import LearningPlanService
from .interview_lab import InterviewLabService
from .opportunity_assessment_refresh import (
    OpportunityAssessmentRefreshService,
)
from .opportunity_decision_dossier import OpportunityDecisionDossierService
from .opportunity_query_service import (
    CandidateJobFilterPresetService,
    JobFilterPresetConflictError,
    OpportunityQueryService,
)
from .passive_job_intake import PassiveJobIntakeService
from .requirement_intelligence_v2 import RequirementIntelligenceV2Service
from .career_resume_reasoner import CareerResumeReasoner, ResumeProposalReasoner
from .resume_ai_proposal_review import ResumeAiProposalReviewService
from .resume_document_export import ResumeDocumentExportService
from .resume_models import (
    RESUME_SECTION_KINDS,
    ResumeContent,
    ResumeDocument,
    ResumeRevision,
)
from .resume_studio import RESUME_APPROVAL_CONFIRMATION, ResumeStudioService
from .resume_product_models import (
    ResumeProductConflictError,
    ResumeProductStateError,
)
from .resume_product_repository import ResumeProductRepository
from .resume_presentation_workflow import ResumePresentationWorkflowService
from .resume_template_registry import (
    ResumeAppearanceSettings,
    ResumeTemplateRegistry,
)
from .source_document_ingestion import (
    MAX_DOCUMENT_BYTES,
    SUPPORTED_DOCUMENT_SUFFIXES,
    SourceDocumentImportResult,
    SourceDocumentIngestionService,
)
from .source_document_models import SourceDocument
from .source_document_lifecycle_models import DocumentRetentionPolicy
from .source_document_lifecycle_service import SourceDocumentLifecycleService
from .source_document_multimodal_ingestion import (
    LocalLegacyDocConverter,
    LocalOcrProvider,
    LocalPdfRasterizer,
    MultimodalIngestionOptions,
    SourceDocumentMultimodalIngestionService,
    SUPPORTED_SUFFIX_TO_MIME as MULTIMODAL_SUPPORTED_SUFFIX_TO_MIME,
    VisualAnalyzer,
)
from .source_document_multimodal_repository import (
    SourceDocumentMultimodalRepository,
)
from .source_document_multimodal_review import (
    CandidateDocumentMultimodalReviewService,
)
from .source_document_multimodal_vault import (
    MULTIMODAL_VAULT_MAX_BYTES,
    SourceDocumentMultimodalVaultService,
)
from .source_document_repository import SourceDocumentRepository
from .profile_document_import import (
    MAX_DOCUMENT_BYTES as MAX_PROFILE_DOCUMENT_BYTES,
    SUPPORTED_SUFFIXES as PROFILE_DOCUMENT_SUFFIXES,
)


class _UnsupportedCandidateDocumentSuffix(ValueError):
    """Internal control-flow marker; never exposed directly to the browser."""


class _CandidateThreadingHTTPServer(ThreadingHTTPServer):
    """Threaded loopback server whose close is a full request barrier."""

    daemon_threads = False
    block_on_close = True


RESUME_AI_APPLY_CONFIRMATION = "确认应用已接受的 AI 简历提案"


class CandidateWebServer:
    """Loopback-only server for the candidate React workspace."""

    def __init__(
        self,
        repository: CareerRepository,
        *,
        static_root: Path,
        host: str = "127.0.0.1",
        port: int = 4328,
        route_provider: RouteProvider | None = None,
        model_service: object | None = None,
        resume_proposal_reasoner: ResumeProposalReasoner | None = None,
        resume_export_project_root: Path | None = None,
        multimodal_ocr_provider: LocalOcrProvider | None = None,
        multimodal_pdf_rasterizer: LocalPdfRasterizer | None = None,
        external_visual_analyzer: VisualAnalyzer | None = None,
        legacy_doc_converter: LocalLegacyDocConverter | None = None,
        interview_lab_service: InterviewLabService | None = None,
        interview_reasoner_selection: dict[str, str] | None = None,
        browser_runtime: BrowserRuntime | None = None,
        owner_login_completion_probe_factory: (
            Callable[[], Callable[[], bool] | None] | None
        ) = None,
    ) -> None:
        if host not in {"127.0.0.1", "localhost", "::1"}:
            raise ValueError("candidate web workspace must bind to loopback")
        self.repository = repository
        self.automation_store = CandidateAutomationStore(
            repository.path.with_name("candidate_automation.sqlite3")
        )
        self.candidate_conversion_attribution = (
            CandidateConversionAttributionService(
                repository,
                self.automation_store,
            )
        )
        self.candidate_gold_path_acceptance = CandidateGoldPathAcceptanceService()
        self.candidate_application_profile = CandidateApplicationProfileService(
            repository
        )
        self.candidate_pipeline_scheduler = CandidatePipelineScheduler()
        self.boss_access = BossPlatformAccessController(self.automation_store)
        self.boss_safety_center = BossSafetyCenterService(
            self.automation_store,
            self.boss_access,
            owner_session_status_provider=self._boss_owner_session_status,
        )
        use_default_browser_runtime = browser_runtime is None
        self.browser_runtime = browser_runtime or BrowserRuntime()
        self._platform_login_lock = threading.Lock()
        self._platform_login_sessions: set[str] = set()
        self._platform_login_cancel_events: dict[str, threading.Event] = {}
        self._platform_login_cancel_reasons: dict[str, str] = {}
        self._platform_login_threads: dict[str, threading.Thread] = {}
        self._platform_login_lease_seconds = 2 * 60
        self._platform_login_heartbeat_seconds = 30.0
        self._platform_login_close_timeout_seconds = 20.0
        self._platform_login_completion_poll_seconds = 2.0
        self._platform_login_completion_stability_checks = 3
        self._platform_login_completion_probe_factory = (
            owner_login_completion_probe_factory
            if owner_login_completion_probe_factory is not None
            else (
                self._build_boss_owner_login_completion_probe
                if use_default_browser_runtime
                else lambda: None
            )
        )
        self._platform_login_last_started_at: dict[str, float] = {}
        self._platform_login_cooldown_seconds = 600
        self.projection = CandidateWebProjection(
            repository,
            self.automation_store,
        )
        self.requirement_service = JobRequirementLedgerService(repository)
        self.passive_job_intake = PassiveJobIntakeService(repository)
        self.assessment_refresh_service = OpportunityAssessmentRefreshService(
            repository
        )
        self.opportunity_query_service = OpportunityQueryService(repository)
        self.job_filter_preset_service = CandidateJobFilterPresetService(repository)
        self.opportunity_decision_dossier_service = (
            OpportunityDecisionDossierService(repository)
        )
        self.requirement_intelligence_service = RequirementIntelligenceV2Service(
            repository
        )
        self.company_360_workspace_service = Company360WorkspaceService(
            repository,
            conversation_store=self.automation_store,
        )
        self.source_document_repository: SourceDocumentRepository = (
            self.projection.source_document_repository
        )
        self.source_document_ingestion = SourceDocumentIngestionService(
            self.source_document_repository
        )
        self.source_document_multimodal_repository = (
            SourceDocumentMultimodalRepository(repository)
        )
        self.source_document_multimodal_ingestion = (
            SourceDocumentMultimodalIngestionService(
                self.source_document_multimodal_repository,
                ocr_provider=multimodal_ocr_provider,
                pdf_rasterizer=multimodal_pdf_rasterizer,
                visual_analyzer=external_visual_analyzer,
                legacy_doc_converter=legacy_doc_converter,
            )
        )
        self.source_document_multimodal_vault = (
            SourceDocumentMultimodalVaultService(
                self.source_document_repository,
                self.source_document_multimodal_ingestion,
            )
        )
        self.source_document_multimodal_review = (
            CandidateDocumentMultimodalReviewService(
                repository,
                multimodal_ingestion=(
                    self.source_document_multimodal_ingestion
                ),
            )
        )
        self.resume_service = ResumeStudioService(repository)
        self.resume_template_registry = ResumeTemplateRegistry()
        configured_resume_reasoner = resume_proposal_reasoner
        if (
            configured_resume_reasoner is None
            and model_service is not None
            and callable(getattr(model_service, "selected_reasoner", None))
            and callable(getattr(model_service, "generate_structured", None))
        ):
            configured_resume_reasoner = CareerResumeReasoner(model_service)
        self.resume_ai_proposal_review = (
            ResumeAiProposalReviewService(
                repository,
                configured_resume_reasoner,
                studio_service=self.resume_service,
            )
            if configured_resume_reasoner is not None
            else None
        )
        self.resume_export_service = ResumeDocumentExportService(
            project_root=resume_export_project_root,
            formal_export_validator=self.resume_service.validate_formal_export_revision,
        )
        self.resume_product_repository = ResumeProductRepository(repository.path)
        self.resume_presentation_workflow = ResumePresentationWorkflowService(
            repository,
            product_repository=self.resume_product_repository,
            studio_service=self.resume_service,
            export_service=self.resume_export_service,
        )
        self.resume_delivery_service = (
            self.resume_presentation_workflow.delivery_service
        )
        self.resume_presentation_web = CandidateResumePresentationWebService(
            self.resume_presentation_workflow
        )
        self.source_document_lifecycle = SourceDocumentLifecycleService(
            repository,
            managed_vault_root=(
                repository.path.parent.resolve() / "candidate_source_files"
            ),
            managed_export_root=self.resume_export_service.output_root,
        )
        self.document_analysis_orchestrator = (
            DocumentAnalysisOrchestrator(repository, model_service)
            if model_service is not None
            else None
        )
        self.candidate_evidence_service: CandidateEvidenceService = (
            self.projection.candidate_evidence_service
        )
        self.candidate_contribution_hypothesis_service = (
            CandidateContributionHypothesisService(repository)
        )
        self.candidate_communication_web = CandidateCommunicationWebFacade(
            repository,
            automation_store=self.automation_store,
        )
        self.candidate_follow_up_planning = CandidateFollowUpPlanningService(
            repository,
            self.automation_store,
        )
        self.candidate_platform_capability_web = (
            CandidatePlatformCapabilityWebFacade(repository)
        )
        configured_interview_lab = interview_lab_service
        configured_interview_selection = dict(
            interview_reasoner_selection or {}
        )
        if configured_interview_lab is None:
            interview_reasoners = {}
            if (
                model_service is not None
                and callable(getattr(model_service, "selected_reasoner", None))
                and callable(getattr(model_service, "generate_structured", None))
            ):
                selected = model_service.selected_reasoner()
                if isinstance(selected, dict):
                    configured_interview_selection = {
                        "provider": str(selected.get("provider", "")).strip(),
                        "model": str(selected.get("model", "")).strip(),
                    }
                    if (
                        configured_interview_selection["provider"]
                        and configured_interview_selection["model"]
                    ):
                        adapter = CareerInterviewReasoner(
                            model_service,
                            bound_selection=configured_interview_selection,
                        )
                        interview_reasoners[
                            configured_interview_selection["provider"]
                        ] = adapter
            configured_interview_lab = InterviewLabService(
                repository,
                reasoners=interview_reasoners,
            )
        self.candidate_interview_planning_web = (
            CandidateInterviewPlanningWebFacade(
                repository,
                interview_lab=configured_interview_lab,
                reasoner_selection=configured_interview_selection,
            )
        )
        self.candidate_preference_service = CandidatePreferenceService(repository)
        self.candidate_location_repository = CandidateLocationRepository(repository)
        self.candidate_location_service = CandidateLocationService(
            self.candidate_location_repository
        )
        self.route_provider = route_provider
        self.learning_plan_service: LearningPlanService = (
            self.projection.learning_plan_service
        )
        self.application_draft_service: ApplicationDraftService = (
            self.projection.application_draft_service
        )
        self.platform_registry: PlatformPluginRegistry = (
            self.projection.platform_registry
        )
        self._document_import_lock = threading.Lock()
        self.static_root = static_root.resolve()
        self._server = _CandidateThreadingHTTPServer(
            (host, port),
            self._handler_type(),
        )
        self._security = CandidateWebSessionSecurity(port=self.address[1])
        self._thread: threading.Thread | None = None
        self._company_research_stop = threading.Event()
        self._company_research_thread: threading.Thread | None = None
        self._company_research_worker_status: dict[str, object] = {
            "status": "not_started"
        }

    @property
    def address(self) -> tuple[str, int]:
        host, port = self._server.server_address[:2]
        return str(host), int(port)

    def _boss_owner_session_status(self) -> dict[str, object]:
        """Read the in-memory owner-window lifecycle without touching BOSS."""

        lock = getattr(self, "_platform_login_lock", None)
        sessions = getattr(self, "_platform_login_sessions", None)
        if lock is None or sessions is None:
            return {"inspectionAvailable": False, "active": False}
        with lock:
            return {
                "inspectionAvailable": True,
                "active": "boss_jobs" in sessions,
            }

    @staticmethod
    def _boss_owner_verification_url(platform_safety: dict[str, object]) -> str:
        homepage = "https://www.zhipin.com/"
        detail = str(platform_safety.get("reasonDetail", ""))
        match = re.search(
            r"\[verification_url=(https://(?:www\.|m\.)?zhipin\.com/[^\]]+)\]",
            detail,
            flags=re.IGNORECASE,
        )
        if match is None:
            return homepage
        try:
            candidate = validate_navigation_url(match.group(1).strip())
        except ValueError:
            return homepage
        return candidate if is_boss_url(candidate) else homepage

    @staticmethod
    def _boss_owner_login_completed(
        current_url: str,
        accessible_text: tuple[str, ...],
    ) -> bool:
        """Recognize a stable signed-in candidate page through visible UI only."""

        try:
            parsed = urlparse(current_url)
        except ValueError:
            return False
        hostname = (parsed.hostname or "").casefold()
        if hostname not in {"zhipin.com", "www.zhipin.com", "m.zhipin.com"}:
            return False
        route = f"{parsed.path}?{parsed.query}".casefold()
        if any(
            marker in route
            for marker in ("login", "verify", "captcha", "antispam", "security")
        ):
            return False
        text = "\n".join(" ".join(value.split()) for value in accessible_text)
        if any(
            marker in text
            for marker in (
                "登录/注册",
                "手机号登录",
                "微信扫码登录",
                "请完成验证",
                "安全验证",
                "拖动滑块",
                "验证码",
            )
        ):
            return False
        candidate_route = parsed.path.casefold().startswith("/web/geek/")
        signed_in_navigation = "消息" in text and any(
            marker in text for marker in ("简历", "求职期望", "个人中心", "我的")
        )
        return candidate_route and signed_in_navigation

    def _build_boss_owner_login_completion_probe(
        self,
    ) -> Callable[[], bool] | None:
        """Bind only the new project-owned Chrome window; never read cookies/CDP."""

        backend = PywinautoBossDesktopBackend()

        def probe() -> bool:
            snapshot = backend.snapshot()
            return self._boss_owner_login_completed(
                backend.current_url(snapshot),
                backend.accessible_text(snapshot),
            )

        return probe

    def _resume_autonomous_read_only_after_owner_window(self) -> bool:
        settings = self.automation_store.load_settings()
        external_write = (
            self.boss_safety_center.execution_approval_store.external_write_status()
        )
        read_only_resume_allowed = bool(
            settings.get("masterExternalAutomationEnabled") is not True
            and settings.get("bossActiveBrowserAutomationEnabled") is True
            and settings.get("discoveryEnabled") is True
            and settings.get("executionEnabled") is not True
            and settings.get("hrReplyExecutionEnabled") is not True
            and settings.get("groundedProfessionalRepliesEnabled") is not True
            and external_write.get("globalExternalWritesEnabled") is not True
        )
        if read_only_resume_allowed:
            self.automation_store.set_runtime_state(enabled=True, paused=False)
        return read_only_resume_allowed

    def start_platform_login_session(self, platform_id: str) -> dict[str, object]:
        """Open one owner-controlled login/verification window without sending."""

        normalized = platform_id.strip().casefold()
        if normalized not in {"boss_jobs", "boss_jobs_candidate"}:
            raise ValueError("platform_login_session_not_supported")
        runtime = self.automation_store.runtime_status()
        if runtime.get("paused") is not True:
            settings = self.automation_store.load_settings()
            external_write = (
                self.boss_safety_center.execution_approval_store.external_write_status()
            )
            autonomous_read_only = bool(
                settings.get("masterExternalAutomationEnabled") is not True
                and settings.get("executionEnabled") is not True
                and settings.get("hrReplyExecutionEnabled") is not True
                and external_write.get("globalExternalWritesEnabled") is not True
            )
            if not autonomous_read_only:
                raise RuntimeError("candidate_automation_must_be_paused")
            # Opening the owner-controlled window temporarily pauses discovery;
            # the completion endpoint resumes it after the login window closes.
            self.automation_store.set_runtime_state(paused=True)
        session_key = "boss_jobs"
        platform_health = self.automation_store.list_subsystem_health().get(
            "boss_platform_active_browser",
            {},
        )
        platform_safety = self.boss_access.access_store.safety_status()
        owner_verification_recovery = bool(
            platform_safety.get("state") == "manual_action_required"
            and platform_safety.get("reasonCode")
            in {
                "captcha",
                "security_verification",
                "login_required",
                "user_observed_reload_loop",
                "existing_unknown_outcome_requires_reconciliation",
            }
        )
        if (
            platform_health.get("status") == "manual_action_required"
            and not owner_verification_recovery
        ):
            return {
                "status": "security_hold",
                "platformId": session_key,
                "nextAttemptAt": str(platform_health.get("nextAttemptAt", "")),
                "reason": str(platform_health.get("lastError", "")),
                "externalWritePerformed": False,
            }
        with self._platform_login_lock:
            if session_key in self._platform_login_sessions:
                return {
                    "status": "already_running",
                    "platformId": session_key,
                    "externalWritePerformed": False,
                }
            now = time.monotonic()
            last_started_at = self._platform_login_last_started_at.get(session_key)
            if last_started_at is not None:
                retry_after_seconds = math.ceil(
                    self._platform_login_cooldown_seconds - (now - last_started_at)
                )
                if retry_after_seconds > 0:
                    return {
                        "status": "cooldown",
                        "platformId": session_key,
                        "retryAfterSeconds": retry_after_seconds,
                        "externalWritePerformed": False,
                    }
            try:
                access_grant = self.boss_access.reserve(
                    entry_point="candidate_web:owner_login_window",
                    operation_kind="owner_verification_window",
                    owner_controlled_window=True,
                    lease_seconds=self._platform_login_lease_seconds,
                )
            except PlatformAccessBlocked as exc:
                return {
                    "status": "security_hold",
                    "platformId": session_key,
                    "nextAttemptAt": str(platform_health.get("nextAttemptAt", "")),
                    "reason": str(exc),
                    "externalWritePerformed": False,
                }
            cancel_event = threading.Event()
            self._platform_login_sessions.add(session_key)
            self._platform_login_cancel_events[session_key] = cancel_event
            self._platform_login_cancel_reasons[session_key] = "server_shutdown"
            self._platform_login_last_started_at[session_key] = now

        def worker() -> None:
            heartbeat_stop = threading.Event()
            heartbeat_lost = threading.Event()
            heartbeat_failure_detail: list[str] = []
            completion_stop = threading.Event()
            completion_probe: Callable[[], bool] | None = None
            try:
                completion_probe = self._platform_login_completion_probe_factory()
            except BaseException:
                completion_probe = None

            def heartbeat_worker() -> None:
                interval = max(0.01, self._platform_login_heartbeat_seconds)
                while not heartbeat_stop.wait(interval):
                    try:
                        renewed = self.boss_access.heartbeat(
                            access_grant,
                            lease_seconds=self._platform_login_lease_seconds,
                        )
                    except BaseException as exc:
                        renewed = False
                        heartbeat_failure_detail.append(
                            f"{type(exc).__name__}: {exc}"
                        )
                    if not renewed:
                        if not heartbeat_failure_detail:
                            heartbeat_failure_detail.append(
                                "platform network lease renewal was rejected"
                            )
                        heartbeat_lost.set()
                        cancel_event.set()
                        return

            heartbeat_thread = threading.Thread(
                target=heartbeat_worker,
                name="candidate-web-boss-login-heartbeat",
                daemon=True,
            )
            heartbeat_thread.start()
            completion_thread: threading.Thread | None = None
            if completion_probe is not None:
                def completion_worker() -> None:
                    stable_checks = 0
                    interval = max(
                        0.05,
                        self._platform_login_completion_poll_seconds,
                    )
                    required_checks = max(
                        2,
                        self._platform_login_completion_stability_checks,
                    )
                    while not completion_stop.wait(interval):
                        if cancel_event.is_set():
                            return
                        try:
                            matched = bool(completion_probe())
                        except BaseException:
                            matched = False
                        stable_checks = stable_checks + 1 if matched else 0
                        if stable_checks < required_checks:
                            continue
                        with self._platform_login_lock:
                            if session_key not in self._platform_login_sessions:
                                return
                            self._platform_login_cancel_reasons[session_key] = (
                                "owner_login_auto_confirmed"
                            )
                        cancel_event.set()
                        return

                completion_thread = threading.Thread(
                    target=completion_worker,
                    name="candidate-web-boss-login-completion",
                    daemon=True,
                )
                completion_thread.start()
            browser_error: BaseException | None = None
            browser_closed_normally = False
            try:
                if not cancel_event.is_set():
                    self.browser_runtime.run_login_session(
                        session_key,
                        self._boss_owner_verification_url(platform_safety),
                        stop_event=cancel_event,
                    )
                    browser_closed_normally = not cancel_event.is_set()
            except BaseException as exc:
                browser_error = exc
            finally:
                completion_stop.set()
                if completion_thread is not None:
                    completion_thread.join(timeout=5)
                heartbeat_stop.set()
                heartbeat_thread.join(timeout=15)
                if heartbeat_thread.is_alive():
                    heartbeat_failure_detail.append(
                        "platform network lease heartbeat did not stop cleanly"
                    )
                    heartbeat_lost.set()
                    cancel_event.set()
                try:
                    try:
                        if heartbeat_lost.is_set():
                            self.boss_access.mark_lease_lost(
                                access_grant,
                                result_detail="; ".join(heartbeat_failure_detail),
                            )
                        elif browser_closed_normally:
                            self.boss_access.finish_read(
                                access_grant,
                                result_category="owner_window_closed",
                                result_detail=(
                                    "项目浏览器窗口已关闭；关闭窗口不视为账号恢复或系统重新开放"
                                ),
                            )
                        elif cancel_event.is_set():
                            with self._platform_login_lock:
                                cancel_reason = self._platform_login_cancel_reasons.get(
                                    session_key,
                                    "server_shutdown",
                                )
                            if cancel_reason in {
                                "owner_login_confirmed",
                                "owner_login_auto_confirmed",
                            }:
                                result_category = (
                                    "owner_login_auto_confirmed"
                                    if cancel_reason == "owner_login_auto_confirmed"
                                    else "owner_login_confirmed"
                                )
                                self.boss_access.finish_read(
                                    access_grant,
                                    result_category=result_category,
                                    result_detail=(
                                        "signed-in candidate page confirmed through stable "
                                        "visible UI; project browser closed without an "
                                        "external write"
                                        if cancel_reason == "owner_login_auto_confirmed"
                                        else "account owner confirmed login; project browser "
                                        "window closed without an external write"
                                    ),
                                )
                                if cancel_reason == "owner_login_auto_confirmed":
                                    self._resume_autonomous_read_only_after_owner_window()
                            else:
                                self.boss_access.cancel(
                                    access_grant,
                                    result_category="owner_window_server_shutdown",
                                    result_detail=(
                                        "candidate web service stopped the owner login window"
                                    ),
                                )
                        elif browser_error is not None:
                            self.boss_access.fail(access_grant, browser_error)
                        else:
                            self.boss_access.cancel(
                                access_grant,
                                result_category="owner_window_not_started",
                                result_detail="owner login worker ended before browser startup",
                            )
                    except PlatformAccessBlocked:
                        self.boss_access.mark_lease_lost(
                            access_grant,
                            result_detail=(
                                "platform network lease disappeared during owner-window cleanup"
                            ),
                        )
                finally:
                    with self._platform_login_lock:
                        self._platform_login_sessions.discard(session_key)
                        self._platform_login_cancel_events.pop(session_key, None)
                        self._platform_login_cancel_reasons.pop(session_key, None)
                        self._platform_login_threads.pop(session_key, None)

        login_thread = threading.Thread(
            target=worker,
            name="candidate-web-boss-login",
            daemon=True,
        )
        with self._platform_login_lock:
            self._platform_login_threads[session_key] = login_thread
        try:
            login_thread.start()
        except BaseException:
            with self._platform_login_lock:
                self._platform_login_sessions.discard(session_key)
                self._platform_login_cancel_events.pop(session_key, None)
                self._platform_login_cancel_reasons.pop(session_key, None)
                self._platform_login_threads.pop(session_key, None)
            self.boss_access.cancel(
                access_grant,
                result_category="owner_window_worker_start_failed",
                result_detail="candidate web could not start the owner-login worker",
            )
            raise
        return {
            "status": "started",
            "platformId": session_key,
            "externalWritePerformed": False,
        }

    def complete_platform_login_session(self, platform_id: str) -> dict[str, object]:
        """Close the project login window and resume autonomous read-only work."""

        normalized = platform_id.strip().casefold()
        if normalized not in {"boss_jobs", "boss_jobs_candidate"}:
            raise ValueError("platform_login_session_not_supported")
        session_key = "boss_jobs"
        with self._platform_login_lock:
            cancel_event = self._platform_login_cancel_events.get(session_key)
            login_thread = self._platform_login_threads.get(session_key)
            if cancel_event is not None:
                self._platform_login_cancel_reasons[session_key] = (
                    "owner_login_confirmed"
                )
                cancel_event.set()
        if login_thread is not None:
            login_thread.join(timeout=self._platform_login_close_timeout_seconds)
            if login_thread.is_alive():
                raise RuntimeError("candidate web owner-login worker did not stop")

        read_only_resume_allowed = (
            self._resume_autonomous_read_only_after_owner_window()
        )
        return {
            "status": "completed" if cancel_event is not None else "not_running",
            "platformId": session_key,
            "readOnlyRuntimeResumed": read_only_resume_allowed,
            "networkAccessPerformed": False,
            "externalWritePerformed": False,
        }

    @staticmethod
    def _safe_upload_name(
        encoded_name: str,
        *,
        supported_suffixes: frozenset[str] | set[str] | None = None,
    ) -> str:
        if not encoded_name or not encoded_name.isascii():
            raise ValueError("X-File-Name must contain an ASCII URL-encoded filename")
        if re.search(r"%(?![0-9A-Fa-f]{2})", encoded_name):
            raise ValueError("X-File-Name is not valid URL encoding")
        try:
            decoded_name = unquote(
                encoded_name,
                encoding="utf-8",
                errors="strict",
            )
        except UnicodeDecodeError as exc:
            raise ValueError("X-File-Name is not valid UTF-8 URL encoding") from exc
        leaf_name = Path(decoded_name.replace("\\", "/")).name.strip()
        leaf_name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", leaf_name)
        leaf_name = leaf_name.rstrip(" .")
        if not leaf_name or leaf_name in {".", ".."}:
            raise ValueError("X-File-Name must identify a file")
        suffix = Path(leaf_name).suffix.casefold()
        allowed_suffixes = (
            SUPPORTED_DOCUMENT_SUFFIXES
            if supported_suffixes is None
            else supported_suffixes
        )
        if suffix not in allowed_suffixes:
            raise _UnsupportedCandidateDocumentSuffix(
                "unsupported candidate document suffix"
            )
        stem = Path(leaf_name).stem.strip(" .") or "candidate_document"
        if stem.casefold() in {
            "con",
            "prn",
            "aux",
            "nul",
            *(f"com{number}" for number in range(1, 10)),
            *(f"lpt{number}" for number in range(1, 10)),
        }:
            stem = f"_{stem}"
        maximum_stem_length = 240 - len(suffix)
        return f"{stem[:maximum_stem_length]}{suffix}"

    def _persist_candidate_source(
        self,
        *,
        encoded_name: str,
        content: bytes,
        supported_suffixes: frozenset[str] | set[str] | None = None,
    ) -> Path:
        display_name = self._safe_upload_name(
            encoded_name,
            supported_suffixes=supported_suffixes,
        )
        digest = sha256(content).hexdigest()
        source_root = (
            self.repository.path.parent.resolve() / "candidate_source_files"
        )
        digest_directory = (source_root / digest).resolve()
        if not digest_directory.is_relative_to(source_root):
            raise RuntimeError("candidate document storage path escaped its root")
        with self._document_import_lock:
            digest_directory.mkdir(parents=True, exist_ok=True)
            for existing in sorted(digest_directory.iterdir()):
                if (
                    not existing.is_file()
                    or existing.name.startswith(".candidate_upload_")
                ):
                    continue
                if sha256(existing.read_bytes()).hexdigest() == digest:
                    return existing
            destination = (digest_directory / display_name).resolve()
            if not destination.is_relative_to(digest_directory):
                raise RuntimeError("candidate document filename escaped its root")
            temporary_path: Path | None = None
            try:
                with tempfile.NamedTemporaryFile(
                    mode="w+b",
                    dir=digest_directory,
                    prefix=".candidate_upload_",
                    suffix=".tmp",
                    delete=False,
                ) as handle:
                    temporary_path = Path(handle.name)
                    handle.write(content)
                    handle.flush()
                    os.fsync(handle.fileno())
                os.link(temporary_path, destination)
            except FileExistsError:
                if sha256(destination.read_bytes()).hexdigest() != digest:
                    raise RuntimeError(
                        "candidate document destination already contains different content"
                    )
            finally:
                if temporary_path is not None:
                    temporary_path.unlink(missing_ok=True)
            return destination

    def _import_candidate_document(
        self,
        *,
        encoded_name: str,
        content: bytes,
    ) -> SourceDocumentImportResult:
        source = self._persist_candidate_source(
            encoded_name=encoded_name,
            content=content,
        )
        return self.source_document_ingestion.import_document(
            source,
            document_kind="candidate",
            owner_type="candidate_profile",
            owner_id=self.repository.load_profile().profile_id,
            codex_access_granted=False,
        )

    def _import_candidate_multimodal_document(
        self,
        *,
        encoded_name: str,
        content: bytes,
        options: MultimodalIngestionOptions,
    ) -> object:
        """Persist and ingest one candidate document without visual egress."""

        options.validate()
        if options.enable_visual_analysis:
            raise ValueError("multimodal import cannot enable visual analysis")
        source = self._persist_candidate_source(
            encoded_name=encoded_name,
            content=content,
            supported_suffixes=set(MULTIMODAL_SUPPORTED_SUFFIX_TO_MIME),
        )
        return self.source_document_multimodal_vault.import_document(
            source,
            document_kind="candidate",
            owner_type="candidate_profile",
            owner_id=self.repository.load_profile().profile_id,
            codex_access_granted=False,
            options=options,
            actor="user",
        )

    def _candidate_document(
        self,
        document_id: str,
        *,
        include_inactive: bool = False,
    ) -> SourceDocument | None:
        document = self.source_document_repository.get_document(
            document_id,
            include_inactive=include_inactive,
        )
        if document is None:
            return None
        profile_id = self.repository.load_profile().profile_id
        if (
            document.document_kind != "candidate"
            or document.owner_type != "candidate_profile"
            or document.owner_id != profile_id
        ):
            return None
        return document

    def _candidate_document_lifecycle_workspace(self) -> dict[str, object]:
        """Return path-free lifecycle and stored-analysis state for Candidate Web."""

        profile_id = self.repository.load_profile().profile_id
        documents = self.source_document_repository.list_documents(
            document_kind="candidate",
            owner_type="candidate_profile",
            owner_id=profile_id,
            include_inactive=True,
            limit=500,
        )
        items: list[dict[str, object]] = []
        status_counts = {
            "active": 0,
            "removed": 0,
            "purge_pending": 0,
        }
        pending_ocr = 0
        pending_analysis = 0
        pending_confirmation = 0
        for document in documents:
            state = self.source_document_lifecycle.repository.get_state(
                document.document_id
            )
            if state is None or state.status == "purged":
                continue
            analysis = self.source_document_lifecycle.analysis_projection(
                document.document_id
            )
            if state.status in status_counts:
                status_counts[state.status] += 1
            if state.status == "active":
                extraction = analysis.get("extraction", {})
                analysis_state = analysis.get("analysis", {})
                review = analysis.get("review", {})
                if (
                    isinstance(extraction, dict)
                    and extraction.get("status") == "ocr_required"
                ):
                    pending_ocr += 1
                if (
                    isinstance(analysis_state, dict)
                    and (
                        not isinstance(extraction, dict)
                        or extraction.get("status") != "ocr_required"
                    )
                    and analysis_state.get("status")
                    not in {"completed", "succeeded"}
                ):
                    pending_analysis += 1
                if (
                    isinstance(review, dict)
                    and review.get("confirmationRequired") is True
                ):
                    pending_confirmation += 1
            items.append(
                {
                    "document": self.projection.document_payload(document),
                    "lifecycle": state.to_public_dict(),
                    "analysisProjection": analysis,
                }
            )
        return {
            "contractVersion": "candidate_document_vault_v1",
            "summary": {
                "documentCount": len(items),
                "activeCount": status_counts["active"],
                "removedCount": status_counts["removed"],
                "pendingPurgeCount": status_counts["purge_pending"],
                "pendingOcrCount": pending_ocr,
                "pendingAnalysisCount": pending_analysis,
                "pendingConfirmationCount": pending_confirmation,
            },
            "retentionPolicy": (
                self.source_document_lifecycle.repository.get_current_policy()
                .to_public_dict()
            ),
            "analysisAvailable": self.document_analysis_orchestrator is not None,
            "documents": items,
            "externalCallsPerformed": False,
        }

    def _candidate_purge_report_is_available(
        self,
        report_id: str,
        *,
        allow_executed_tombstone: bool = False,
    ) -> bool:
        report = self.source_document_lifecycle.repository.get_report(report_id)
        if report is None:
            return False
        document = self._candidate_document(
            report.document_id,
            include_inactive=True,
        )
        if document is not None:
            return True
        if not allow_executed_tombstone or report.status != "executed":
            return False
        state = self.source_document_lifecycle.repository.get_state(
            report.document_id
        )
        return state is not None and state.status == "purged"

    def _candidate_evidence(self, evidence_id: str) -> dict[str, object] | None:
        try:
            evidence = self.candidate_evidence_service.get(evidence_id)
        except ValueError:
            return None
        record = evidence.get("record")
        if not isinstance(record, dict):
            return None
        profile_id = self.repository.load_profile().profile_id
        if str(record.get("profile_id", "")).strip() != profile_id:
            return None
        return evidence

    def _candidate_resume_revision(
        self,
        revision_id: str,
    ) -> tuple[ResumeDocument, ResumeRevision] | None:
        revision = self.resume_service.repository.get_revision(revision_id)
        if revision is None:
            return None
        document = self.resume_service.repository.get_document(revision.resume_id)
        if (
            document is None
            or document.profile_id
            != self.repository.load_profile("primary").profile_id
        ):
            return None
        return document, revision

    @staticmethod
    def _resume_revision_payload(revision: ResumeRevision) -> dict[str, object]:
        return {
            "revisionId": revision.revision_id,
            "resumeId": revision.resume_id,
            "parentRevisionId": revision.parent_revision_id,
            "version": revision.version,
            "content": revision.content.to_dict(),
            "contentHash": revision.content_hash,
            "candidateFactsFingerprint": (
                revision.candidate_facts_fingerprint
            ),
            "opportunitySourceFingerprint": (
                revision.opportunity_source_fingerprint
            ),
            "analysisContextFingerprint": (
                revision.analysis_context_fingerprint
            ),
            "status": revision.status,
            "createdBy": revision.created_by,
            "approvedBindings": {
                "contentHash": revision.approved_content_hash,
                "candidateFactsFingerprint": (
                    revision.approved_candidate_facts_fingerprint
                ),
                "opportunitySourceFingerprint": (
                    revision.approved_opportunity_source_fingerprint
                ),
                "analysisContextFingerprint": (
                    revision.approved_analysis_context_fingerprint
                ),
                "approvedAt": revision.approved_at,
            },
            "createdAt": revision.created_at,
            "updatedAt": revision.updated_at,
        }

    def _candidate_resume_revision_workspace(
        self,
        document: ResumeDocument,
        revision: ResumeRevision,
    ) -> dict[str, object]:
        history = self.resume_service.repository.list_revisions(
            document.resume_id
        )
        formal_export_allowed = False
        formal_export_blocked_reason = "revision_not_approved"
        if revision.status == "approved":
            try:
                self.resume_service.validate_formal_export_revision(revision)
                formal_export_allowed = True
                formal_export_blocked_reason = ""
            except ValueError:
                formal_export_blocked_reason = "approved_bindings_stale"
        return {
            "contractVersion": "candidate_resume_revision_workspace_v1",
            "document": {
                "resumeId": document.resume_id,
                "documentKey": document.document_key,
                "profileId": document.profile_id,
                "documentKind": document.document_kind,
                "opportunityId": document.opportunity_id,
                "title": document.title,
                "headRevisionId": document.head_revision_id,
                "createdAt": document.created_at,
                "updatedAt": document.updated_at,
            },
            "revision": self._resume_revision_payload(revision),
            "isHeadRevision": document.head_revision_id == revision.revision_id,
            "revisionCount": len(history),
            "history": [
                {
                    "revisionId": item.revision_id,
                    "parentRevisionId": item.parent_revision_id,
                    "version": item.version,
                    "status": item.status,
                    "createdBy": item.created_by,
                    "contentHash": item.content_hash,
                    "candidateFactsFingerprint": (
                        item.candidate_facts_fingerprint
                    ),
                    "opportunitySourceFingerprint": (
                        item.opportunity_source_fingerprint
                    ),
                    "analysisContextFingerprint": (
                        item.analysis_context_fingerprint
                    ),
                    "approvedAt": item.approved_at,
                    "createdAt": item.created_at,
                    "updatedAt": item.updated_at,
                }
                for item in history
            ],
            "previewOnly": not formal_export_allowed,
            "formalExportAllowed": formal_export_allowed,
            "formalExportBlockedReason": formal_export_blocked_reason,
            "externalWritePerformed": False,
        }

    def _candidate_resume_ai_proposal_workspace(
        self,
        proposal_id: str,
    ) -> dict[str, object] | None:
        """Project one candidate-owned AI proposal without inventing evidence."""

        service = self.resume_ai_proposal_review
        if service is None:
            return None
        try:
            proposal = service.get_proposal(proposal_id)
        except (KeyError, ValueError):
            return None
        resolved = self._candidate_resume_revision(proposal.base_revision_id)
        if resolved is None:
            return None
        document, _base_revision = resolved
        blocks = service.list_blocks(proposal.proposal_id)
        events = service.list_events(proposal.proposal_id)

        stale = (
            proposal.status != "applied"
            and document.head_revision_id != proposal.base_revision_id
        )
        live_context: dict[str, object] = {}
        if proposal.status != "applied":
            try:
                current = service._live_context(  # noqa: SLF001
                    proposal.base_revision_id,
                    require_current_head=True,
                )
                stale = stale or any(
                    (
                        proposal.base_candidate_facts_fingerprint,
                        proposal.base_opportunity_source_fingerprint,
                        proposal.base_analysis_context_fingerprint,
                        proposal.context_fingerprint,
                    )[index]
                    != value
                    for index, value in enumerate(
                        (
                            current.candidate_facts_fingerprint,
                            current.opportunity_source_fingerprint,
                            current.analysis_context_fingerprint,
                            current.context_fingerprint,
                        )
                    )
                )
                context = service.proposal_service.build_context(
                    proposal.base_revision_id,
                    require_current_head=True,
                )
                if isinstance(context, dict):
                    live_context = context
            except (RuntimeError, ValueError):
                stale = True

        candidate_fact_catalog: list[dict[str, object]] = []
        candidate_facts = live_context.get("candidateFacts")
        if isinstance(candidate_facts, dict):
            for item in candidate_facts.get("claims", []):
                if not isinstance(item, dict):
                    continue
                claim_id = str(item.get("claimId", "")).strip()
                if not claim_id:
                    continue
                candidate_fact_catalog.append(
                    {
                        "referenceId": f"claim:{claim_id}",
                        "title": str(item.get("title", "")).strip(),
                        "statement": str(item.get("statement", "")).strip(),
                        "evidenceType": str(
                            item.get("evidenceType", "")
                        ).strip(),
                    }
                )
        requirement_catalog = [
            dict(item)
            for item in live_context.get("jobRequirements", [])
            if isinstance(item, dict)
        ]
        evidence_catalog = [
            dict(item)
            for item in live_context.get("researchEvidence", [])
            if isinstance(item, dict)
        ]
        counts = {
            decision: sum(1 for item in blocks if item.decision == decision)
            for decision in ("pending", "accepted", "rejected")
        }
        can_decide = proposal.status == "pending" and not stale
        can_apply = (
            proposal.status == "ready_to_apply"
            and not stale
            and counts["accepted"] > 0
        )
        return {
            "contractVersion": "candidate_resume_ai_proposal_web_v1",
            "availability": "available",
            "proposal": proposal.to_dict(),
            "proposalId": proposal.proposal_id,
            "baseRevisionId": proposal.base_revision_id,
            "baseContentHash": proposal.base_content_hash,
            "contextFingerprint": proposal.context_fingerprint,
            "status": proposal.status,
            "stale": stale,
            "blocks": [item.to_dict() for item in blocks],
            "events": [item.to_dict() for item in events],
            "decisionCounts": counts,
            "referenceCatalog": {
                "candidateFacts": candidate_fact_catalog,
                "jobRequirements": requirement_catalog,
                "companyEvidence": evidence_catalog,
            },
            "actions": {
                "canDecide": can_decide,
                "canPrepare": can_apply,
                "canApply": can_apply,
                "requiresExplicitUserConfirmation": True,
            },
            "applyConsequence": {
                "createsLocalRevision": True,
                "createdBy": "user",
                "revisionRemainsUnapproved": True,
                "approvalRequiredAfterApply": True,
                "externalApplicationOrMessage": False,
            },
            "formalExportAllowed": False,
            "externalWritePerformed": False,
        }

    def _candidate_learning_plan(self, plan_id: str) -> LearningPlan | None:
        plan = self.learning_plan_service.repository.get_plan(plan_id)
        if (
            plan is None
            or plan.profile_id != self.repository.load_profile().profile_id
        ):
            return None
        return plan

    def _candidate_learning_task(self, task_id: str) -> LearningTask | None:
        task = self.learning_plan_service.repository.get_task(task_id)
        if task is None:
            return None
        plan = self._candidate_learning_plan(task.plan_id)
        if plan is None:
            return None
        return task

    def _requirement_intelligence_web_payload(
        self,
        payload: dict[str, object],
    ) -> dict[str, object]:
        """Remove candidate-private values and local paths at the web boundary."""

        omitted = object()
        personal_constraints = (
            self.repository.load_profile("primary").personal_constraints.strip()
        )

        def sanitize(value: object) -> object:
            if isinstance(value, dict):
                result: dict[str, object] = {}
                for key, child in value.items():
                    public_key = str(key)
                    normalized_key = re.sub(
                        r"[^a-z0-9]",
                        "",
                        public_key.casefold(),
                    )
                    if normalized_key == "personalconstraints":
                        continue
                    sanitized_child = sanitize(child)
                    if sanitized_child is not omitted:
                        result[public_key] = sanitized_child
                return result
            if isinstance(value, (list, tuple)):
                result_items: list[object] = []
                for child in value:
                    sanitized_child = sanitize(child)
                    if sanitized_child is not omitted:
                        result_items.append(sanitized_child)
                return result_items
            if isinstance(value, str):
                normalized = value.strip()
                if personal_constraints and personal_constraints in value:
                    return omitted
                if re.search(
                    r"(?i)(?:^|[\s\"'(])(?:local:|file:|[a-z]:[\\/]|\\\\)",
                    normalized,
                ):
                    return omitted
                if re.match(
                    r"(?i)^/(?:home|users|tmp|var/tmp|private|mnt|workspace|root)(?:/|$)",
                    normalized,
                ):
                    return omitted
            return value

        sanitized = sanitize(payload)
        return sanitized if isinstance(sanitized, dict) else {}

    def _candidate_contribution_hypothesis_web_payload(
        self,
        payload: object,
    ) -> object:
        """Redact private locators while preserving the frozen T-009 DTO shape."""

        personal_constraints = (
            self.repository.load_profile("primary").personal_constraints.strip()
        )

        def sanitize(value: object) -> object:
            if isinstance(value, dict):
                return {str(key): sanitize(child) for key, child in value.items()}
            if isinstance(value, (list, tuple)):
                return [sanitize(child) for child in value]
            if not isinstance(value, str):
                return value
            result = value
            if personal_constraints:
                result = result.replace(
                    personal_constraints,
                    "[redacted_private_value]",
                )
            result = re.sub(
                r"(?i)(?:[a-z]:[\\/][^\s\"']*|"
                r"\\\\[^\\\s]+[\\/][^\s\"']*|"
                r"(?<![A-Za-z0-9_])(?:file|local):/{0,2}[^\s\"']+|"
                r"/(?:home|users|private|tmp|var|etc)(?:/[^\s\"']*)?)",
                "[redacted_local_reference]",
                result,
            )
            result = re.sub(
                r"(?i)(?:access[_-]?token|token|api[_-]?key|secret|password)"
                r"\s*=\s*[^&#\s\"']+",
                "[redacted_credential]",
                result,
            )
            return result

        return sanitize(payload)

    def _candidate_resume_web_payload(self, payload: object) -> object:
        """Apply the local-path and credential boundary to resume DTOs."""

        return self._candidate_contribution_hypothesis_web_payload(payload)

    def _candidate_multimodal_web_payload(self, payload: object) -> object:
        """Remove local locators and credential-like strings from T008 DTOs."""

        return self._candidate_contribution_hypothesis_web_payload(payload)

    def _candidate_interview_planning_web_payload(
        self, payload: object
    ) -> object:
        """Apply the same no-path/no-credential boundary to T012 DTOs."""

        return self._candidate_contribution_hypothesis_web_payload(payload)

    def _handler_type(self) -> type[BaseHTTPRequestHandler]:
        owner = self

        class Handler(BaseHTTPRequestHandler):
            server_version = "CandidateWorkspace/1.0"
            sys_version = ""

            def setup(self) -> None:
                super().setup()
                self.connection.settimeout(30.0)

            def handle_one_request(self) -> None:
                self._request_id = secrets.token_hex(16)
                super().handle_one_request()

            def version_string(self) -> str:
                return self.server_version

            def end_headers(self) -> None:
                self.send_header("X-Request-ID", self._request_id)
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("X-Frame-Options", "DENY")
                self.send_header("Referrer-Policy", "no-referrer")
                self.send_header(
                    "Permissions-Policy",
                    "camera=(), microphone=(), geolocation=(), payment=(), usb=()",
                )
                self.send_header("Cross-Origin-Opener-Policy", "same-origin")
                self.send_header("Cross-Origin-Resource-Policy", "same-origin")
                self.send_header(
                    "Content-Security-Policy",
                    "default-src 'self'; base-uri 'none'; object-src 'none'; "
                    "frame-ancestors 'none'; form-action 'self'; "
                    "script-src 'self'; style-src 'self' 'unsafe-inline'; "
                    "img-src 'self' data:; font-src 'self' data:; "
                    "connect-src 'self'",
                )
                super().end_headers()

            def log_message(self, _format: str, *_args: object) -> None:
                return

            def _json(
                self,
                payload: object,
                status: HTTPStatus = HTTPStatus.OK,
                *,
                headers: dict[str, str] | None = None,
            ) -> None:
                body = json.dumps(
                    payload,
                    ensure_ascii=False,
                    separators=(",", ":"),
                ).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                for name, value in (headers or {}).items():
                    self.send_header(name, value)
                self.end_headers()
                self.wfile.write(body)

            def _is_candidate_multimodal_request(self) -> bool:
                path = urlparse(self.path).path
                if path in {
                    "/api/documents/multimodal-import",
                    "/api/documents/multimodal-workspace",
                }:
                    return True
                return bool(
                    re.fullmatch(
                        r"/api/documents/[^/]+/(?:"
                        r"multimodal-review(?:/items/[^/]+)?|"
                        r"external-visual-authorizations(?:/[^/]+/revoke)?|"
                        r"external-visual-analysis)",
                        path,
                    )
                )

            def _multimodal_error(
                self,
                code: str,
                message: str,
                status: HTTPStatus,
                *,
                details: dict[str, object] | None = None,
            ) -> None:
                safe_details = owner._candidate_multimodal_web_payload(
                    details or {}
                )
                self._json(
                    {
                        "error": {
                            "code": code,
                            "message": message,
                            "details": (
                                safe_details
                                if isinstance(safe_details, dict)
                                else {}
                            ),
                        },
                        "meta": {"requestId": self._request_id},
                    },
                    status,
                )

            def _interview_planning_response(
                self,
                operation,
                *,
                status: HTTPStatus = HTTPStatus.OK,
            ) -> None:
                """Return a sanitized T012 DTO with stable, non-leaking errors."""

                try:
                    result = operation()
                    self._json(
                        {
                            "data": owner._candidate_interview_planning_web_payload(
                                result
                            )
                        },
                        status,
                    )
                except CandidateInterviewPlanningUnavailableError:
                    self._json(
                        {
                            "error": {
                                "code": "candidate_interview_planning_unavailable",
                                "message": (
                                    "面试排程数据迁移或真实推理器尚未就绪；"
                                    "不会使用演示数据替代。"
                                ),
                                "details": {
                                    "demoFallback": False,
                                    "externalWritePerformed": False,
                                },
                            }
                        },
                        HTTPStatus.SERVICE_UNAVAILABLE,
                    )
                except CandidateScheduleConflictError:
                    self._json(
                        {
                            "error": {
                                "code": "candidate_interview_planning_conflict",
                                "message": "日程、预算或任务版本已变化，请刷新后重试。",
                                "details": {"externalWritePerformed": False},
                            }
                        },
                        HTTPStatus.CONFLICT,
                    )

                except CandidateScheduleStateError:
                    self._json(
                        {
                            "error": {
                                "code": "candidate_interview_planning_state_conflict",
                                "message": "面试排程状态不满足当前操作，请刷新后重试。",
                                "details": {"externalWritePerformed": False},
                            }
                        },
                        HTTPStatus.CONFLICT,
                    )
                except KeyError:
                    self._json(
                        {
                            "error": {
                                "code": "candidate_interview_planning_record_not_found",
                                "message": "未找到当前候选人可访问的日程或练习记录。",
                            }
                        },
                        HTTPStatus.NOT_FOUND,
                    )
                except PermissionError:
                    self._json(
                        {
                            "error": {
                                "code": "candidate_interview_planning_forbidden",
                                "message": "该记录不属于当前主候选人，或操作需要本人确认。",
                            }
                        },
                        HTTPStatus.FORBIDDEN,
                    )
                except ValueError:
                    self._json(
                        {
                            "error": {
                                "code": "invalid_candidate_interview_planning_request",
                                "message": "面试排程请求字段、状态或确认语无效。",
                                "details": {"externalWritePerformed": False},
                            }
                        },
                        HTTPStatus.BAD_REQUEST,
                    )
                except (RuntimeError, ValueError):
                    self._json(
                        {
                            "error": {
                                "code": "candidate_interview_planning_operation_failed",
                                "message": "面试练习暂时无法继续；没有执行任何外部写入。",
                                "details": {"externalWritePerformed": False},
                            }
                        },
                        HTTPStatus.CONFLICT,
                    )

            def _interview_planning_json(self) -> dict[str, object]:
                """Read one bounded JSON object for a query-free T012 mutation."""

                if urlparse(self.path).query:
                    raise ValueError(
                        "interview planning mutations accept no query fields"
                    )
                return self._bounded_json_object(maximum_bytes=256_000)

            def _candidate_communication_response(
                self,
                operation,
                *,
                status: HTTPStatus = HTTPStatus.OK,
            ) -> None:
                """Return the strict T011 DTO without exposing local exception text."""

                try:
                    result = operation()
                    if (
                        not isinstance(result, dict)
                        or result.get("contractVersion")
                        != "candidate_communication_web_v1"
                        or result.get("externalWrite") is not False
                    ):
                        raise RuntimeError(
                            "candidate communication facade returned an invalid boundary"
                        )
                    self._json({"data": result}, status)
                except KeyError:
                    self._json(
                        {"error": "未找到当前候选人可访问的沟通草稿。"},
                        HTTPStatus.NOT_FOUND,
                    )
                except PermissionError:
                    self._json(
                        {"error": "该沟通记录不属于当前候选人或缺少本人授权。"},
                        HTTPStatus.FORBIDDEN,
                    )
                except RuntimeError:
                    self._json(
                        {"error": "沟通上下文已变化；没有执行任何外部写入。"},
                        HTTPStatus.CONFLICT,
                    )
                except ValueError:
                    self._json(
                        {"error": "沟通请求字段、引用、版本或本人确认无效。"},
                        HTTPStatus.BAD_REQUEST,
                    )

            def _candidate_communication_json(self) -> dict[str, object]:
                if urlparse(self.path).query:
                    raise ValueError(
                        "candidate communication mutations accept no query fields"
                    )
                return self._bounded_json_object(maximum_bytes=128_000)

            def _candidate_follow_up_response(
                self,
                operation,
                *,
                status: HTTPStatus = HTTPStatus.OK,
            ) -> None:
                try:
                    result = operation()
                    if (
                        not isinstance(result, dict)
                        or result.get("contractVersion")
                        != CANDIDATE_FOLLOW_UP_WEB_CONTRACT
                        or result.get("externalWrite") is not False
                    ):
                        raise RuntimeError("candidate follow-up boundary is invalid")
                    self._json({"data": result}, status)
                except ValueError:
                    self._json(
                        {
                            "error": (
                                "跟进计划字段、会话状态、序号或新增证据无效；"
                                "没有排队或发送任何消息。"
                            )
                        },
                        HTTPStatus.BAD_REQUEST,
                    )
                except RuntimeError:
                    self._json(
                        {"error": "跟进计划上下文已变化；没有执行任何外部写入。"},
                        HTTPStatus.CONFLICT,
                    )

            def _candidate_platform_capability_response(self) -> None:
                """Return persisted v21 truth without exposing local details."""

                try:
                    result = owner.candidate_platform_capability_web.workspace()
                    if (
                        not isinstance(result, dict)
                        or result.get("contractVersion")
                        != "candidate_platform_capability_web_v1"
                        or result.get("externalWrite") is not False
                    ):
                        raise RuntimeError(
                            "candidate platform facade returned an invalid boundary"
                        )
                    self._json({"data": result})
                except RuntimeError:
                    self._json(
                        {
                            "error": (
                                "平台能力真值暂时不可读取；"
                                "没有执行任何登录、投递或消息发送。"
                            )
                        },
                        HTTPStatus.SERVICE_UNAVAILABLE,
                    )

            def _validate_request_source(self, *, write: bool) -> bool:
                host_headers = self.headers.get_all("Host", [])
                host_header = host_headers[0] if len(host_headers) == 1 else None
                if not owner._security.host_is_allowed(host_header):
                    if write:
                        self._drain_available_request_bytes(350_001)
                    if self._is_candidate_multimodal_request():
                        self._multimodal_error(
                            "invalid_local_host",
                            "请求必须来自当前本地工作区。",
                            HTTPStatus.BAD_REQUEST,
                        )
                    else:
                        self._json(
                            {"error": "invalid_local_host"},
                            HTTPStatus.BAD_REQUEST,
                        )
                    return False
                origin_headers = self.headers.get_all("Origin", [])
                if len(origin_headers) > 1 or not owner._security.origin_is_allowed(
                    origin_headers[0] if origin_headers else None,
                    host_header=host_header,
                    required=write,
                ):
                    if write:
                        self._drain_available_request_bytes(350_001)
                    if self._is_candidate_multimodal_request():
                        self._multimodal_error(
                            "invalid_request_origin",
                            "请求来源未通过同源校验。",
                            HTTPStatus.FORBIDDEN,
                        )
                    else:
                        self._json(
                            {"error": "invalid_request_origin"},
                            HTTPStatus.FORBIDDEN,
                        )
                    return False
                return True

            def _authorize_write(self) -> bool:
                if not self._validate_request_source(write=True):
                    return False
                cookie_headers = self.headers.get_all("Cookie", [])
                if len(cookie_headers) != 1 or not (
                    owner._security.session_is_authenticated(cookie_headers[0])
                ):
                    self._drain_available_request_bytes(350_001)
                    if self._is_candidate_multimodal_request():
                        self._multimodal_error(
                            "candidate_session_required",
                            "候选人会话已失效，请刷新页面后重试。",
                            HTTPStatus.UNAUTHORIZED,
                        )
                    else:
                        self._json(
                            {"error": "candidate_session_required"},
                            HTTPStatus.UNAUTHORIZED,
                        )
                    return False
                csrf_headers = self.headers.get_all(
                    CandidateWebSessionSecurity.CSRF_HEADER_NAME,
                    [],
                )
                if len(csrf_headers) != 1 or not owner._security.csrf_is_valid(
                    csrf_headers[0]
                ):
                    self._drain_available_request_bytes(350_001)
                    if self._is_candidate_multimodal_request():
                        self._multimodal_error(
                            "csrf_token_required",
                            "安全校验失败，请刷新页面后重试。",
                            HTTPStatus.FORBIDDEN,
                        )
                    else:
                        self._json(
                            {"error": "csrf_token_required"},
                            HTTPStatus.FORBIDDEN,
                        )
                    return False
                return True

            def _authorize_candidate_read(self) -> bool:
                """Require the private Candidate Web session for lazy data APIs."""

                cookie_headers = self.headers.get_all("Cookie", [])
                if len(cookie_headers) != 1 or not (
                    owner._security.session_is_authenticated(cookie_headers[0])
                ):
                    if self._is_candidate_multimodal_request():
                        self._multimodal_error(
                            "candidate_session_required",
                            "候选人会话已失效，请刷新页面后重试。",
                            HTTPStatus.UNAUTHORIZED,
                        )
                    else:
                        self._json(
                            {"error": "candidate_session_required"},
                            HTTPStatus.UNAUTHORIZED,
                        )
                    return False
                return True

            def _request_json(self) -> dict[str, object]:
                length = int(self.headers.get("Content-Length", "0"))
                if length <= 0 or length > 350_000:
                    return {}
                value = json.loads(self.rfile.read(length).decode("utf-8"))
                return value if isinstance(value, dict) else {}

            def _bounded_json_object(
                self,
                *,
                maximum_bytes: int = 1_024,
            ) -> dict[str, object]:
                content_lengths = self.headers.get_all("Content-Length", [])
                transfer_encodings = self.headers.get_all(
                    "Transfer-Encoding",
                    [],
                )
                if len(content_lengths) != 1 or transfer_encodings:
                    self._drain_available_request_bytes(maximum_bytes + 1)
                    raise ValueError(
                        "request must have one bounded Content-Length"
                    )
                try:
                    length = int(content_lengths[0])
                except ValueError as exc:
                    raise ValueError(
                        "Content-Length must be an integer"
                    ) from exc
                if length <= 0:
                    raise ValueError("request body must be a JSON object")
                if length > maximum_bytes:
                    # This boundary is reached only after local session and
                    # CSRF authentication.  Drain an honestly declared body
                    # within the server-wide JSON cap so Windows does not
                    # reset the connection before the structured 400 reaches
                    # the client.  Very large/dishonest bodies remain a
                    # non-blocking drain and force connection close.
                    if length <= 350_000:
                        discarded = self.rfile.read(length)
                        if len(discarded) != length:
                            raise ValueError(
                                "request body ended before Content-Length"
                            )
                    else:
                        self._drain_available_request_bytes(350_001)
                        self.close_connection = True
                    raise ValueError(
                        f"request body exceeds {maximum_bytes} bytes"
                    )
                raw = self.rfile.read(length)
                if len(raw) != length:
                    raise ValueError("request body ended before Content-Length")
                try:
                    value = json.loads(raw.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                    raise ValueError("request body must be valid UTF-8 JSON") from exc
                if not isinstance(value, dict):
                    raise ValueError("request body must be a JSON object")
                return value

            def _has_content_type(self, expected: str) -> bool:
                values = self.headers.get_all("Content-Type", [])
                if len(values) != 1:
                    return False
                actual = values[0]
                return actual.split(";", 1)[0].strip().casefold() == expected

            def _require_json(self) -> dict[str, object] | None:
                if not self._has_content_type("application/json"):
                    self._json(
                        {"error": "application_json_required"},
                        HTTPStatus.UNSUPPORTED_MEDIA_TYPE,
                    )
                    return None
                return self._request_json()

            @staticmethod
            def _expected_version(payload: dict[str, object]) -> int:
                value = payload.get("expectedVersion")
                if type(value) is not int or value < 1:
                    raise ValueError("expectedVersion must be a positive integer")
                return value

            @staticmethod
            def _reject_unknown_fields(
                payload: dict[str, object],
                allowed_fields: set[str],
            ) -> None:
                unknown_fields = sorted(set(payload) - allowed_fields)
                if unknown_fields:
                    raise ValueError(
                        "request contains unsupported fields: "
                        + ", ".join(unknown_fields)
                    )

            @staticmethod
            def _reject_contribution_unknown_fields(
                payload: dict[str, object],
                allowed_fields: set[str],
            ) -> None:
                """Reject extra T-009 fields without reflecting attacker input."""

                if set(payload) - allowed_fields:
                    raise ValueError("request contains unsupported fields")

            @staticmethod
            def _reject_multimodal_unknown_fields(
                payload: dict[str, object],
                allowed_fields: set[str],
            ) -> None:
                """Reject T008 extensions without reflecting attacker input."""

                if set(payload) - allowed_fields:
                    raise ValueError("multimodal request contains unsupported fields")

            @staticmethod
            def _multimodal_identifier(value: str) -> str:
                normalized = unquote(value).strip()
                if not re.fullmatch(
                    r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,159}",
                    normalized,
                ):
                    raise ValueError("multimodal identifier is invalid")
                return normalized

            def _multimodal_import_headers(
                self,
            ) -> tuple[str, bool, bool, bool]:
                allowed_x_headers = {
                    CandidateWebSessionSecurity.CSRF_HEADER_NAME.casefold(),
                    "x-file-name",
                    "x-enable-ocr",
                    "x-docx-embedded-image-ocr",
                    "x-enable-legacy-doc-conversion",
                    "x-enable-visual-analysis",
                }
                if any(
                    name.casefold().startswith("x-")
                    and name.casefold() not in allowed_x_headers
                    for name in self.headers.keys()
                ):
                    raise ValueError("multimodal import contains unsupported headers")

                required = {
                    "X-File-Name": self.headers.get_all("X-File-Name", []),
                    "X-Enable-OCR": self.headers.get_all("X-Enable-OCR", []),
                    "X-DOCX-Embedded-Image-OCR": self.headers.get_all(
                        "X-DOCX-Embedded-Image-OCR", []
                    ),
                    "X-Enable-Legacy-DOC-Conversion": self.headers.get_all(
                        "X-Enable-Legacy-DOC-Conversion", []
                    ),
                    "X-Enable-Visual-Analysis": self.headers.get_all(
                        "X-Enable-Visual-Analysis", []
                    ),
                }
                if any(len(values) != 1 for values in required.values()):
                    raise ValueError(
                        "multimodal import requires exactly one value for every feature header"
                    )
                encoded_name = required["X-File-Name"][0].strip()
                if not encoded_name:
                    raise ValueError("X-File-Name is required")

                def literal_bool(name: str) -> bool:
                    value = required[name][0]
                    if value not in {"true", "false"}:
                        raise ValueError(f"{name} must be literal true or false")
                    return value == "true"

                enable_ocr = literal_bool("X-Enable-OCR")
                embedded_ocr = literal_bool("X-DOCX-Embedded-Image-OCR")
                legacy_conversion = literal_bool(
                    "X-Enable-Legacy-DOC-Conversion"
                )
                if required["X-Enable-Visual-Analysis"][0] != "false":
                    raise PermissionError(
                        "multimodal import cannot enable external visual analysis"
                    )
                return (
                    encoded_name,
                    enable_ocr,
                    embedded_ocr,
                    legacy_conversion,
                )

            @staticmethod
            def _multimodal_required_string(
                payload: dict[str, object],
                field_name: str,
                *,
                maximum_length: int = 500,
            ) -> str:
                value = payload.get(field_name)
                if (
                    not isinstance(value, str)
                    or not value.strip()
                    or len(value) > maximum_length
                    or "\x00" in value
                ):
                    raise ValueError(
                        f"{field_name} must be a bounded non-empty string"
                    )
                return value.strip()

            @classmethod
            def _multimodal_selections(
                cls,
                payload: dict[str, object],
            ) -> list[dict[str, object]]:
                selections = payload.get("selections")
                if (
                    not isinstance(selections, list)
                    or not selections
                    or len(selections) > 100
                ):
                    raise ValueError(
                        "selections must contain between 1 and 100 exact regions"
                    )
                normalized: list[dict[str, object]] = []
                fingerprints: set[tuple[object, ...]] = set()
                for selection in selections:
                    if not isinstance(selection, dict):
                        raise ValueError("each visual selection must be an object")
                    cls._reject_multimodal_unknown_fields(
                        selection,
                        {"pageIndex", "imageIndex", "boundingBox"},
                    )
                    page_index = selection.get("pageIndex")
                    image_index = selection.get("imageIndex")
                    box = selection.get("boundingBox")
                    if type(page_index) is not int or page_index < 0:
                        raise ValueError("pageIndex must be a non-negative integer")
                    if type(image_index) is not int or image_index < 1:
                        raise ValueError("imageIndex must be a positive integer")
                    if not isinstance(box, dict):
                        raise ValueError("boundingBox must be an object")
                    cls._reject_multimodal_unknown_fields(
                        box,
                        {
                            "x",
                            "y",
                            "width",
                            "height",
                            "imageWidth",
                            "imageHeight",
                        },
                    )
                    values = [
                        box.get("x"),
                        box.get("y"),
                        box.get("width"),
                        box.get("height"),
                        box.get("imageWidth"),
                        box.get("imageHeight"),
                    ]
                    if any(
                        isinstance(value, bool)
                        or not isinstance(value, (int, float))
                        or not math.isfinite(float(value))
                        or not float(value).is_integer()
                        for value in values
                    ):
                        raise ValueError(
                            "boundingBox coordinates must be finite integers"
                        )
                    x, y, width, height, image_width, image_height = (
                        int(value) for value in values
                    )
                    if (
                        x < 0
                        or y < 0
                        or width < 1
                        or height < 1
                        or image_width < 1
                        or image_height < 1
                        or x + width > image_width
                        or y + height > image_height
                    ):
                        raise ValueError(
                            "boundingBox must stay within the selected image"
                        )
                    fingerprint = (
                        page_index,
                        image_index,
                        x,
                        y,
                        width,
                        height,
                        image_width,
                        image_height,
                    )
                    if fingerprint in fingerprints:
                        raise ValueError("visual selections cannot contain duplicates")
                    fingerprints.add(fingerprint)
                    normalized.append(
                        {
                            "pageIndex": page_index,
                            "imageIndex": image_index,
                            "boundingBox": {
                                "x": x,
                                "y": y,
                                "width": width,
                                "height": height,
                                "imageWidth": image_width,
                                "imageHeight": image_height,
                            },
                        }
                    )
                return normalized

            @staticmethod
            def _contribution_identifier(
                value: str,
                *,
                field_name: str,
            ) -> str:
                normalized = unquote(value).strip()
                if not re.fullmatch(
                    r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,159}",
                    normalized,
                ):
                    raise ValueError(
                        f"{field_name} must be a bounded opaque identifier"
                    )
                return normalized

            @staticmethod
            def _contribution_expected_revision(
                payload: dict[str, object],
            ) -> int:
                value = payload.get("expectedRevision")
                if type(value) is not int or value < 1:
                    raise ValueError(
                        "expectedRevision must be a positive integer"
                    )
                return value

            @staticmethod
            def _contribution_text(
                payload: dict[str, object],
                field_name: str,
                *,
                maximum_length: int,
                allow_empty: bool = False,
            ) -> str:
                value = payload.get(field_name, "")
                if not isinstance(value, str):
                    raise ValueError(f"{field_name} must be a string")
                normalized = value.strip()
                if (
                    (not allow_empty and not normalized)
                    or len(normalized) > maximum_length
                    or "\x00" in normalized
                    or "\r" in normalized
                ):
                    raise ValueError(f"{field_name} is invalid or too long")
                return normalized

            @classmethod
            def _contribution_string_list(
                cls,
                payload: dict[str, object],
                field_name: str,
                *,
                maximum_items: int,
                maximum_item_length: int,
            ) -> list[str]:
                value = payload.get(field_name)
                if not isinstance(value, list) or len(value) > maximum_items:
                    raise ValueError(
                        f"{field_name} must be a bounded string array"
                    )
                result: list[str] = []
                for item in value:
                    if not isinstance(item, str):
                        raise ValueError(
                            f"{field_name} must be a bounded string array"
                        )
                    normalized = item.strip()
                    if (
                        len(normalized) > maximum_item_length
                        or "\x00" in normalized
                        or "\r" in normalized
                    ):
                        raise ValueError(
                            f"{field_name} must be a bounded string array"
                        )
                    if normalized and normalized not in result:
                        result.append(normalized)
                return result

            @classmethod
            def _resume_identifier(
                cls,
                value: str,
                *,
                field_name: str,
            ) -> str:
                return cls._contribution_identifier(
                    value,
                    field_name=field_name,
                )

            @staticmethod
            def _resume_required_sha256(
                payload: dict[str, object],
                field_name: str,
            ) -> str:
                value = payload.get(field_name)
                if not isinstance(value, str) or not re.fullmatch(
                    r"[0-9a-f]{64}", value
                ):
                    raise ValueError(
                        f"{field_name} must be a lowercase SHA-256 digest"
                    )
                return value

            @classmethod
            def _resume_optional_string_list(
                cls,
                payload: dict[str, object],
                field_name: str,
                *,
                maximum_items: int,
                maximum_item_length: int,
            ) -> list[str]:
                if field_name not in payload:
                    return []
                values = cls._contribution_string_list(
                    payload,
                    field_name,
                    maximum_items=maximum_items,
                    maximum_item_length=maximum_item_length,
                )
                raw = payload[field_name]
                if isinstance(raw, list) and len(values) != len(raw):
                    raise ValueError(
                        f"{field_name} must contain unique non-empty values"
                    )
                return values

            @classmethod
            def _strict_resume_content(
                cls,
                payload: dict[str, object],
            ) -> ResumeContent:
                raw_content = payload.get("content")
                if not isinstance(raw_content, dict):
                    raise ValueError("content must be a resume content object")
                content_fields = {
                    "schemaVersion",
                    "templateId",
                    "targetJobTitle",
                    "targetCompany",
                    "blocks",
                }
                if set(raw_content) != content_fields:
                    raise ValueError(
                        "content must use the exact resume content fields"
                    )
                if type(raw_content.get("schemaVersion")) is not int:
                    raise ValueError("schemaVersion must be an integer")
                for field_name in (
                    "templateId",
                    "targetJobTitle",
                    "targetCompany",
                ):
                    if not isinstance(raw_content.get(field_name), str):
                        raise ValueError(f"{field_name} must be a string")
                blocks = raw_content.get("blocks")
                if not isinstance(blocks, list) or not 1 <= len(blocks) <= 200:
                    raise ValueError("blocks must be a bounded non-empty array")
                block_fields = {
                    "blockId",
                    "sectionKind",
                    "title",
                    "text",
                    "factRefs",
                    "factState",
                    "visible",
                }
                for block in blocks:
                    if not isinstance(block, dict) or set(block) != block_fields:
                        raise ValueError(
                            "each block must use the exact resume block fields"
                        )
                    for field_name in (
                        "blockId",
                        "sectionKind",
                        "title",
                        "text",
                        "factState",
                    ):
                        if not isinstance(block.get(field_name), str):
                            raise ValueError(
                                f"resume block {field_name} must be a string"
                            )
                    if type(block.get("visible")) is not bool:
                        raise ValueError(
                            "resume block visible must be a boolean"
                        )
                    references = block.get("factRefs")
                    if not isinstance(references, list) or any(
                        not isinstance(reference, str)
                        for reference in references
                    ):
                        raise ValueError(
                            "resume block factRefs must be a string array"
                        )
                return ResumeContent.from_dict(raw_content)

            @staticmethod
            def _single_query_values(
                raw_query: str,
                *,
                allowed_fields: set[str],
            ) -> dict[str, str]:
                values = parse_qs(raw_query, keep_blank_values=True)
                unknown_fields = sorted(set(values) - allowed_fields)
                if unknown_fields:
                    raise ValueError(
                        "request contains unsupported query fields: "
                        + ", ".join(unknown_fields)
                    )
                if any(len(items) != 1 for items in values.values()):
                    raise ValueError("query fields must occur exactly once")
                return {name: items[0] for name, items in values.items()}

            def _job_filter_conflict(
                self,
                exc: JobFilterPresetConflictError,
            ) -> None:
                self._json(
                    {
                        "error": {
                            "code": "job_filter_preset_conflict",
                            "message": str(exc),
                            "details": {
                                "expectedVersion": exc.expected_version,
                                "currentVersion": exc.current_version,
                            },
                        }
                    },
                    HTTPStatus.CONFLICT,
                )

            @staticmethod
            def _location_expected_version(
                payload: dict[str, object],
            ) -> int:
                value = payload.get("expectedVersion")
                if type(value) is not int or value < 0:
                    raise ValueError(
                        "expectedVersion must be a non-negative integer"
                    )
                return value

            @staticmethod
            def _location_expected_fingerprint(
                payload: dict[str, object],
            ) -> str:
                value = payload.get("expectedFingerprint")
                if not isinstance(value, str) or not (
                    value == "" or re.fullmatch(r"[0-9a-f]{64}", value)
                ):
                    raise ValueError(
                        "expectedFingerprint must be empty or lowercase SHA-256"
                    )
                return value

            @staticmethod
            def _location_source(payload: dict[str, object]) -> None:
                if payload.get("source") != "strategy":
                    raise ValueError("location preference source must be strategy")

            @classmethod
            def _division_ref(
                cls,
                value: object,
                *,
                field_name: str,
            ) -> AdministrativeDivisionRef | None:
                if value is None:
                    return None
                if not isinstance(value, dict):
                    raise ValueError(f"{field_name} must be an object or null")
                cls._reject_unknown_fields(
                    value,
                    {"code", "name", "catalogSource", "catalogAsOf"},
                )
                if any(
                    not isinstance(value.get(field, ""), str)
                    for field in (
                        "code",
                        "name",
                        "catalogSource",
                        "catalogAsOf",
                    )
                ):
                    raise ValueError(
                        f"{field_name} administrative fields must be strings"
                    )
                return AdministrativeDivisionRef.from_dict(value)

            @classmethod
            def _private_location(
                cls,
                payload: dict[str, object],
            ) -> PrivateCandidateLocation:
                cls._reject_unknown_fields(
                    payload,
                    {
                        "precision",
                        "addressText",
                        "stationText",
                        "landmarkText",
                        "coordinates",
                    },
                )
                coordinates = payload.get("coordinates")
                latitude: object | None = None
                longitude: object | None = None
                if coordinates is not None:
                    if not isinstance(coordinates, dict):
                        raise ValueError("coordinates must be an object")
                    cls._reject_unknown_fields(
                        coordinates,
                        {"latitude", "longitude"},
                    )
                    latitude = coordinates.get("latitude")
                    longitude = coordinates.get("longitude")
                for field in (
                    "precision",
                    "addressText",
                    "stationText",
                    "landmarkText",
                ):
                    if not isinstance(payload.get(field, ""), str):
                        raise ValueError(f"{field} must be a string")
                value = PrivateCandidateLocation(
                    precision=payload.get("precision", ""),  # type: ignore[arg-type]
                    address_text=payload.get("addressText", ""),  # type: ignore[arg-type]
                    station_text=payload.get("stationText", ""),  # type: ignore[arg-type]
                    landmark_text=payload.get("landmarkText", ""),  # type: ignore[arg-type]
                    latitude=latitude,  # type: ignore[arg-type]
                    longitude=longitude,  # type: ignore[arg-type]
                )
                value.validate()
                return value

            def _location_snapshot(self) -> dict[str, object]:
                return owner.candidate_location_service.snapshot(
                    "primary",
                    route_provider=owner.route_provider,
                )

            def _location_conflict(
                self,
                error: CandidateLocationConflictError,
            ) -> None:
                self._json(
                    {
                        "error": {
                            "code": "location_fingerprint_conflict",
                            "message": "位置偏好已在另一处更新，请刷新后重试",
                            "details": {
                                "domain": error.domain,
                                "expectedFingerprint": (
                                    error.expected_fingerprint
                                ),
                                "currentFingerprint": error.current_fingerprint,
                            },
                        }
                    },
                    HTTPStatus.CONFLICT,
                )

            def _location_version_conflict(
                self,
                error: CandidateLocationVersionConflictError,
            ) -> None:
                self._json(
                    {
                        "error": {
                            "code": "location_version_conflict",
                            "message": "位置记录版本已变化，请刷新后重试",
                            "details": {
                                "expectedVersion": error.expected_version,
                                "currentVersion": error.current_version,
                            },
                        }
                    },
                    HTTPStatus.CONFLICT,
                )

            def _save_location_anchor(
                self,
                payload: dict[str, object],
                *,
                anchor_id: str,
                expected_version: int | None,
            ) -> None:
                allowed = {"expectedFingerprint", "source", "anchor"}
                if expected_version is not None:
                    allowed.add("expectedVersion")
                self._reject_unknown_fields(payload, allowed)
                self._location_source(payload)
                anchor_payload = payload.get("anchor")
                if not isinstance(anchor_payload, dict):
                    raise ValueError("anchor must be an object")
                self._reject_unknown_fields(
                    anchor_payload,
                    {
                        "label",
                        "country",
                        "province",
                        "city",
                        "district",
                        "county",
                        "savedPrecision",
                    },
                )
                if not anchor_id.strip() or len(anchor_id) > 128:
                    raise ValueError("anchorId is invalid")
                if not isinstance(anchor_payload.get("label", ""), str):
                    raise ValueError("label must be a string")
                if not isinstance(
                    anchor_payload.get("savedPrecision", "city"), str
                ):
                    raise ValueError("savedPrecision must be a string")
                anchor = CandidateLocationAnchor(
                    anchor_id=anchor_id.strip(),
                    profile_id="primary",
                    label=anchor_payload.get("label", ""),  # type: ignore[arg-type]
                    country=self._division_ref(
                        anchor_payload.get("country"), field_name="country"
                    ),
                    province=self._division_ref(
                        anchor_payload.get("province"), field_name="province"
                    ),
                    city=self._division_ref(
                        anchor_payload.get("city"), field_name="city"
                    ),
                    district=self._division_ref(
                        anchor_payload.get("district"), field_name="district"
                    ),
                    county=self._division_ref(
                        anchor_payload.get("county"), field_name="county"
                    ),
                    saved_precision=anchor_payload.get(
                        "savedPrecision", "city"
                    ),  # type: ignore[arg-type]
                    actor="user",
                    source="strategy",
                )
                owner.candidate_location_service.save_candidate_location_anchor(
                    anchor,
                    expected_version=expected_version,
                    expected_collection_fingerprint=(
                        self._location_expected_fingerprint(payload)
                    ),
                )
                self._json({"data": self._location_snapshot()})

            def _save_preferred_region(
                self,
                payload: dict[str, object],
                *,
                region_id: str,
                expected_version: int | None,
            ) -> None:
                allowed = {"expectedFingerprint", "source", "region"}
                if expected_version is not None:
                    allowed.add("expectedVersion")
                self._reject_unknown_fields(payload, allowed)
                self._location_source(payload)
                region_payload = payload.get("region")
                if not isinstance(region_payload, dict):
                    raise ValueError("region must be an object")
                self._reject_unknown_fields(
                    region_payload,
                    {
                        "country",
                        "province",
                        "city",
                        "district",
                        "county",
                        "priority",
                        "acceptsRemote",
                    },
                )
                if not region_id.strip() or len(region_id) > 128:
                    raise ValueError("regionId is invalid")
                if type(region_payload.get("priority", 50)) is not int:
                    raise ValueError("priority must be an integer")
                if type(region_payload.get("acceptsRemote", False)) is not bool:
                    raise ValueError("acceptsRemote must be a boolean")
                region = PreferredRegion(
                    region_id=region_id.strip(),
                    profile_id="primary",
                    country=self._division_ref(
                        region_payload.get("country"), field_name="country"
                    ),
                    province=self._division_ref(
                        region_payload.get("province"), field_name="province"
                    ),
                    city=self._division_ref(
                        region_payload.get("city"), field_name="city"
                    ),
                    district=self._division_ref(
                        region_payload.get("district"), field_name="district"
                    ),
                    county=self._division_ref(
                        region_payload.get("county"), field_name="county"
                    ),
                    priority=region_payload.get("priority", 50),  # type: ignore[arg-type]
                    accepts_remote=region_payload.get(
                        "acceptsRemote", False
                    ),  # type: ignore[arg-type]
                    actor="user",
                    source="strategy",
                )
                owner.candidate_location_service.save_preferred_region(
                    region,
                    expected_version=expected_version,
                    expected_collection_fingerprint=(
                        self._location_expected_fingerprint(payload)
                    ),
                )
                self._json({"data": self._location_snapshot()})

            def _drain_available_request_bytes(self, maximum: int) -> None:
                """Drain an honest bounded body before returning an auth error.

                On Windows, closing a socket while a small request body is still
                arriving can reset the connection before the client receives the
                structured 401/403 response.  A single valid Content-Length is
                therefore drained with a one-second local bound.  Ambiguous,
                chunked, oversized, or dishonest requests retain the non-blocking
                fail-closed path so an unauthenticated caller cannot hold a worker.
                """

                previous_timeout = self.connection.gettimeout()
                content_lengths = self.headers.get_all("Content-Length", [])
                transfer_encodings = self.headers.get_all(
                    "Transfer-Encoding",
                    [],
                )
                declared_length: int | None = None
                if len(content_lengths) == 1 and not transfer_encodings:
                    try:
                        declared_length = int(content_lengths[0])
                    except ValueError:
                        declared_length = None
                if (
                    declared_length is not None
                    and 0 <= declared_length <= maximum
                ):
                    remaining = declared_length
                    self.connection.settimeout(1.0)
                    try:
                        while remaining:
                            chunk = self.rfile.read1(min(64 * 1024, remaining))
                            if not chunk:
                                self.close_connection = True
                                break
                            remaining -= len(chunk)
                    except OSError:
                        self.close_connection = True
                    finally:
                        self.connection.settimeout(previous_timeout)
                    return

                self.connection.setblocking(False)
                remaining = max(0, maximum)
                try:
                    while remaining:
                        try:
                            chunk = self.rfile.read1(min(64 * 1024, remaining))
                        except (BlockingIOError, TimeoutError):
                            break
                        if not chunk:
                            break
                        remaining -= len(chunk)
                finally:
                    self.connection.settimeout(previous_timeout)

            def do_GET(self) -> None:  # noqa: N802
                if not self._validate_request_source(write=False):
                    return
                parsed_path = urlparse(self.path)
                path = parsed_path.path
                if path == "/api/session":
                    self._json(
                        {
                            "csrfToken": owner._security.csrf_token,
                            "lifetime": "server_process",
                        },
                        headers={
                            "Set-Cookie": owner._security.session_cookie_header,
                        },
                    )
                    return
                if path == "/api/candidate-communication/workspace":
                    if not self._authorize_candidate_read():
                        return
                    try:
                        query = self._single_query_values(
                            parsed_path.query,
                            allowed_fields={"draftId", "conversationKey"},
                        )
                        if query.get("draftId") and query.get("conversationKey"):
                            raise ValueError(
                                "select a communication draft or conversation, not both"
                            )
                    except ValueError:
                        self._json(
                            {"error": "沟通工作区查询字段无效。"},
                            HTTPStatus.BAD_REQUEST,
                        )
                        return
                    self._candidate_communication_response(
                        lambda: owner.candidate_communication_web.workspace(
                            draft_id=query.get("draftId", ""),
                            conversation_key=query.get("conversationKey", ""),
                        )
                    )
                    return
                if path == "/api/candidate-platform-capabilities/workspace":
                    if not self._authorize_candidate_read():
                        return
                    if parsed_path.query:
                        self._json(
                            {"error": "平台能力真值工作区不接受查询字段。"},
                            HTTPStatus.BAD_REQUEST,
                        )
                        return
                    self._candidate_platform_capability_response()
                    return
                if path == "/api/application-profile/workspace":
                    if not self._authorize_candidate_read():
                        return
                    if parsed_path.query:
                        self._json(
                            {"error": "网申资料工作区不接受查询字段。"},
                            HTTPStatus.BAD_REQUEST,
                        )
                        return
                    self._json(
                        {"data": owner.candidate_application_profile.workspace()}
                    )
                    return
                if path == "/api/application-profile/extension-export":
                    if not self._authorize_candidate_read():
                        return
                    if parsed_path.query:
                        self._json(
                            {"error": "网申助手导出不接受查询字段。"},
                            HTTPStatus.BAD_REQUEST,
                        )
                        return
                    self._json(
                        {
                            "data": owner.candidate_application_profile.extension_export()
                        },
                        headers={
                            "Content-Disposition": (
                                'attachment; filename="candidate-application-profile.json"'
                            )
                        },
                    )
                    return
                if path == "/api/candidate-conversion/workspace":
                    if not self._authorize_candidate_read():
                        return
                    if parsed_path.query:
                        self._json(
                            {"error": "转化归因工作区不接受查询字段。"},
                            HTTPStatus.BAD_REQUEST,
                        )
                        return
                    self._json(
                        {
                            "data": owner.candidate_conversion_attribution.snapshot(),
                            "externalWrite": False,
                        }
                    )
                    return
                if path == "/api/candidate-automation/gold-path":
                    if not self._authorize_candidate_read():
                        return
                    if parsed_path.query:
                        self._json(
                            {"error": "黄金路径验收不接受查询字段。"},
                            HTTPStatus.BAD_REQUEST,
                        )
                        return
                    # Current project capability records are read/preview-only;
                    # do not promote offline fixtures to live-site truth.
                    current = owner.candidate_gold_path_acceptance.current_capability_projection(
                        platform_capabilities={
                            "stableAccountBinding": False,
                            "candidateApplication": False,
                            "candidateFirstOutreach": False,
                            "candidateReply": False,
                            "resumeAttachment": False,
                            "platformConfirmation": False,
                            "unknownResultNoRetry": True,
                            "singleSerialWriter": True,
                        }
                    )
                    self._json({"data": current, "externalWrite": False})
                    return
                if path == "/api/candidate-automation/pipelines":
                    if not self._authorize_candidate_read():
                        return
                    if parsed_path.query:
                        self._json(
                            {"error": "候选人流水线状态不接受查询字段。"},
                            HTTPStatus.BAD_REQUEST,
                        )
                        return
                    settings = owner.automation_store.load_settings()
                    external = owner.boss_safety_center.execution_approval_store.external_write_status()
                    runtime = owner.automation_store.runtime_status()
                    result = owner.candidate_pipeline_scheduler.snapshot(
                        inbound_attention=owner.automation_store.inbound_attention_summary(),
                        reply_queue=owner.automation_store.list_reply_queue(limit=1000),
                        application_execution_allowed=bool(
                            runtime.get("enabled") is True
                            and runtime.get("paused") is False
                            and settings.get("executionEnabled") is True
                            and external.get("globalExternalWritesEnabled") is True
                        ),
                        reply_execution_allowed=bool(
                            runtime.get("enabled") is True
                            and runtime.get("paused") is False
                            and settings.get("hrReplyExecutionEnabled") is True
                            and external.get("globalExternalWritesEnabled") is True
                        ),
                        public_research_available=True,
                        platform_navigation_available=owner.automation_store.subsystem_ready(
                            "boss_platform_active_browser"
                        ),
                    )
                    self._json({"data": result, "externalWrite": False})
                    return
                if path == "/api/candidate-follow-ups/workspace":
                    if not self._authorize_candidate_read():
                        return
                    if parsed_path.query:
                        self._json(
                            {"error": "主动跟进工作区不接受查询字段。"},
                            HTTPStatus.BAD_REQUEST,
                        )
                        return
                    self._candidate_follow_up_response(
                        owner.candidate_follow_up_planning.workspace
                    )
                    return
                if path == "/api/boss-safety-center/workspace":
                    if not self._authorize_candidate_read():
                        return
                    if parsed_path.query:
                        self._json(
                            {"error": "BOSS安全中心只刷新本地状态，不接受查询字段。"},
                            HTTPStatus.BAD_REQUEST,
                        )
                        return
                    result = owner.boss_safety_center.workspace()
                    if result.get("contractVersion") != BOSS_SAFETY_CENTER_CONTRACT:
                        self._json(
                            {"error": "BOSS安全中心本地投影无效。"},
                            HTTPStatus.CONFLICT,
                        )
                        return
                    self._json({"data": result})
                    return
                passive_segments = [value for value in path.split("/") if value]
                if (
                    len(passive_segments) == 4
                    and passive_segments[:3]
                    == ["api", "passive-job-intake", "pipeline"]
                ):
                    if not self._authorize_candidate_read():
                        return
                    if parsed_path.query:
                        self._json(
                            {"error": "被动岗位链路状态不接受查询字段。"},
                            HTTPStatus.BAD_REQUEST,
                        )
                        return
                    try:
                        result = owner.passive_job_intake.pipeline(
                            unquote(passive_segments[3])
                        )
                    except KeyError:
                        self._json(
                            {"error": "opportunity_not_found"},
                            HTTPStatus.NOT_FOUND,
                        )
                        return
                    self._json({"data": result})
                    return
                if path == "/api/interview-planning/workspace":
                    if not self._authorize_candidate_read():
                        return
                    if parsed_path.query:
                        self._interview_planning_response(
                            lambda: (_ for _ in ()).throw(
                                ValueError(
                                    "interview planning workspace accepts no query fields"
                                )
                            )
                        )
                        return
                    self._interview_planning_response(
                        owner.candidate_interview_planning_web.workspace
                    )
                    return
                interview_segments = [
                    value for value in path.split("/") if value
                ]
                if (
                    len(interview_segments) == 5
                    and interview_segments[:4]
                    == [
                        "api",
                        "interview-planning",
                        "interview-lab",
                        "sessions",
                    ]
                ):
                    if not self._authorize_candidate_read():
                        return
                    if parsed_path.query:
                        self._interview_planning_response(
                            lambda: (_ for _ in ()).throw(
                                ValueError(
                                    "InterviewLab session accepts no query fields"
                                )
                            )
                        )
                        return
                    session_id = unquote(interview_segments[4])
                    self._interview_planning_response(
                        lambda: owner.candidate_interview_planning_web.interview_session(
                            session_id
                        )
                    )
                    return
                if path == "/api/resume-templates":
                    if not self._authorize_candidate_read():
                        return
                    if parsed_path.query:
                        self._json(
                            {
                                "error": "operation_failed",
                                "detail": "resume template registry accepts no query fields",
                            },
                            HTTPStatus.BAD_REQUEST,
                        )
                        return
                    self._json(
                        {
                            "data": owner._candidate_resume_web_payload(
                                owner.resume_template_registry.workspace_contract()
                            )
                        }
                    )
                    return
                if path == "/api/documents/multimodal-workspace":
                    if not self._authorize_candidate_read():
                        return
                    try:
                        if parsed_path.query:
                            raise ValueError(
                                "multimodal workspace accepts no query fields"
                            )
                        workspace = owner.source_document_multimodal_review.workspace()
                        self._json(
                            {
                                "data": owner._candidate_multimodal_web_payload(
                                    workspace
                                )
                            }
                        )
                    except ValueError:
                        self._multimodal_error(
                            "invalid_multimodal_request",
                            "多模态文档请求参数无效。",
                            HTTPStatus.BAD_REQUEST,
                        )
                    except RuntimeError:
                        self._multimodal_error(
                            "multimodal_workspace_conflict",
                            "多模态文档状态已变化，请刷新后重试。",
                            HTTPStatus.CONFLICT,
                        )
                    return
                if path == "/api/workspace":
                    self._json(owner.projection.snapshot())
                    return
                if path == "/api/documents/lifecycle-workspace":
                    self._json(
                        {
                            "data": (
                                owner._candidate_document_lifecycle_workspace()
                            )
                        }
                    )
                    return
                if path == "/api/profile/preferences":
                    self._json(
                        {"data": owner.candidate_preference_service.snapshot()}
                    )
                    return
                if path == "/api/resume-delivery/inventory":
                    if not self._authorize_candidate_read():
                        return
                    query = parse_qs(parsed_path.query, keep_blank_values=True)
                    if set(query) != {"platformId", "accountScope"} or any(
                        len(values) != 1 for values in query.values()
                    ):
                        raise ValueError(
                            "resume delivery inventory requires platformId and accountScope"
                        )
                    platform_id = query["platformId"][0].strip().casefold()
                    account_scope = query["accountScope"][0].strip()
                    service = owner.resume_delivery_service
                    if service is None:
                        raise RuntimeError("resume delivery service is unavailable")
                    inventory = service.store.get_inventory(
                        platform_id,
                        account_scope,
                    )
                    slots = service.store.list_slots(
                        platform_id,
                        account_scope,
                    )
                    self._json(
                        {
                            "data": {
                                "contractVersion": "candidate_resume_delivery_inventory_web_v2",
                                "platformId": platform_id,
                                "accountScope": account_scope,
                                "capacityKnown": inventory is not None,
                                "capacity": inventory.capacity if inventory else None,
                                "reserveSlots": (
                                    inventory.reserve_slots if inventory else 1
                                ),
                                "targetActiveCount": (
                                    inventory.target_active_count
                                    if inventory
                                    else None
                                ),
                                "observedActiveCount": (
                                    inventory.active_count if inventory else None
                                ),
                                "deleteRetainsSentCopy": (
                                    inventory.sent_copy_retained_after_delete
                                    if inventory
                                    else None
                                ),
                                "observedAt": (
                                    inventory.observed_at if inventory else ""
                                ),
                                "slots": [
                                    {
                                        "remoteResumeId": item.remote_resume_id,
                                        "displayName": item.display_filename,
                                        "sha256": item.sha256,
                                        "state": item.state,
                                        "sentConfirmed": item.sent_confirmed,
                                        "pendingRecruiterRequest": (
                                            item.pending_recruiter_request
                                        ),
                                        "uploadedAt": item.uploaded_at,
                                        "lastSentAt": item.last_sent_at,
                                    }
                                    for item in slots
                                ],
                                "automaticDeleteAllowed": bool(
                                    inventory
                                    and inventory.sent_copy_retained_after_delete
                                    is True
                                ),
                                "automaticEvictionExecutionAvailable": False,
                                "replyBindings": [
                                    {
                                        "replyId": item["reply_id"],
                                        "opportunityId": item["opportunity_id"],
                                        "conversationId": item["conversation_id"],
                                        "triggerMessageKey": item[
                                            "trigger_message_key"
                                        ],
                                        "resumeRevisionId": item[
                                            "resume_revision_id"
                                        ],
                                        "artifactSha256": item["artifact_sha256"],
                                        "displayName": item["display_filename"],
                                        "bindingFingerprint": item[
                                            "binding_fingerprint"
                                        ],
                                        "state": item["state"],
                                        "platformConfirmationRef": item[
                                            "platform_confirmation_ref"
                                        ],
                                        "createdAt": item["created_at"],
                                    }
                                    for item in service.store.list_reply_bindings(
                                        platform_id=platform_id,
                                        account_scope=account_scope,
                                    )
                                ],
                                "externalWritePerformed": False,
                            }
                        }
                    )
                    return
                if path == "/api/profile/location_preferences":
                    self._json({"data": self._location_snapshot()})
                    return
                segments = [value for value in path.split("/") if value]
                if (
                    len(segments) == 4
                    and segments[:2]
                    == ["api", "resume-render-artifacts"]
                    and segments[3] == "download"
                ):
                    if not self._authorize_candidate_read():
                        return
                    try:
                        if parsed_path.query:
                            raise ValueError(
                                "resume artifact download accepts no query fields"
                            )
                        artifact_id = self._resume_identifier(
                            segments[2],
                            field_name="artifactId",
                        )
                        artifact = (
                            owner.resume_product_repository.get_render_artifact(
                                artifact_id
                            )
                        )
                        presentation = (
                            owner.resume_product_repository.get_presentation(
                                artifact.presentation_id
                            )
                        )
                        candidate_resume = owner._candidate_resume_revision(
                            artifact.resume_revision_id
                        )
                        if (
                            artifact.artifact_state != "formal"
                            or presentation.status != "approved"
                            or candidate_resume is None
                        ):
                            raise PermissionError(
                                "resume artifact is not available to this candidate"
                            )
                        suffix = artifact.artifact_kind.casefold()
                        if suffix not in {"docx", "pdf"}:
                            raise ValueError("resume artifact format is invalid")
                        artifact_root = (
                            owner.resume_export_service.artifact_root.resolve()
                        )
                        artifact_path = (
                            artifact_root
                            / f"{artifact.artifact_sha256}.{suffix}"
                        ).resolve()
                        if (
                            not artifact_path.is_relative_to(artifact_root)
                            or not artifact_path.is_file()
                            or sha256(artifact_path.read_bytes()).hexdigest()
                            != artifact.artifact_sha256
                        ):
                            raise FileNotFoundError(
                                "resume artifact bytes are unavailable"
                            )
                        body = artifact_path.read_bytes()
                        media_type = (
                            "application/pdf"
                            if suffix == "pdf"
                            else (
                                "application/vnd.openxmlformats-officedocument."
                                "wordprocessingml.document"
                            )
                        )
                        self.send_response(HTTPStatus.OK)
                        self.send_header("Content-Type", media_type)
                        self.send_header("Content-Length", str(len(body)))
                        self.send_header("Cache-Control", "no-store")
                        self.send_header(
                            "Content-Disposition",
                            (
                                f'attachment; filename="resume.{suffix}"; '
                                "filename*=UTF-8''"
                                + quote(
                                    resume_delivery_filename(
                                        candidate_resume[1].content.target_company,
                                        candidate_resume[1].content.target_job_title,
                                        "." + suffix,
                                    ),
                                    safe="",
                                )
                            ),
                        )
                        self.end_headers()
                        self.wfile.write(body)
                    except KeyError:
                        self._json(
                            {
                                "error": {
                                    "code": "resume_artifact_not_found",
                                    "message": "未找到可下载的正式简历产物。",
                                }
                            },
                            HTTPStatus.NOT_FOUND,
                        )
                    except FileNotFoundError:
                        self._json(
                            {
                                "error": {
                                    "code": "resume_artifact_bytes_unavailable",
                                    "message": "正式简历产物文件缺失或校验失败，请重新导出。",
                                }
                            },
                            HTTPStatus.GONE,
                        )
                    except PermissionError:
                        self._json(
                            {
                                "error": {
                                    "code": "resume_artifact_forbidden",
                                    "message": "当前会话不能下载该简历产物。",
                                }
                            },
                            HTTPStatus.FORBIDDEN,
                        )
                    except ValueError:
                        self._json(
                            {
                                "error": {
                                    "code": "invalid_resume_artifact_request",
                                    "message": "正式简历产物请求无效。",
                                }
                            },
                            HTTPStatus.BAD_REQUEST,
                        )
                    return
                if (
                    len(segments) == 4
                    and segments[:2] == ["api", "resumes"]
                    and segments[3] == "presentation"
                ):
                    if not self._authorize_candidate_read():
                        return
                    try:
                        query = self._single_query_values(
                            parsed_path.query,
                            allowed_fields={"mode"},
                        )
                        revision_id = self._resume_identifier(
                            segments[2],
                            field_name="revisionId",
                        )
                        if owner._candidate_resume_revision(revision_id) is None:
                            self._json(
                                {
                                    "error": {
                                        "code": "resume_revision_not_found",
                                        "message": "未找到可访问的简历修订。",
                                    }
                                },
                                HTTPStatus.NOT_FOUND,
                            )
                            return
                        workspace = owner.resume_presentation_web.workspace(
                            revision_id,
                            query.get("mode", "ats"),
                        )
                        self._json(
                            {
                                "data": owner._candidate_resume_web_payload(
                                    workspace
                                )
                            }
                        )
                    except ResumeProductConflictError:
                        self._json(
                            {
                                "error": {
                                    "code": "resume_presentation_conflict",
                                    "message": "简历版式已变化，请刷新后重试。",
                                }
                            },
                            HTTPStatus.CONFLICT,
                        )
                    except (ResumeProductStateError, ValueError):
                        self._json(
                            {
                                "error": {
                                    "code": "invalid_resume_presentation_request",
                                    "message": "简历版式请求参数或状态无效。",
                                }
                            },
                            HTTPStatus.BAD_REQUEST,
                        )
                    return
                if (
                    len(segments) == 3
                    and segments[:2] == ["api", "resume-ai-proposals"]
                ):
                    if not self._authorize_candidate_read():
                        return
                    if parsed_path.query:
                        self._json(
                            {
                                "error": {
                                    "code": "invalid_resume_ai_request",
                                    "message": "AI 简历提案详情不接受查询参数。",
                                }
                            },
                            HTTPStatus.BAD_REQUEST,
                        )
                        return
                    if owner.resume_ai_proposal_review is None:
                        self._json(
                            {
                                "error": {
                                    "code": "resume_ai_unavailable",
                                    "message": "尚未配置 AI 简历提案模型；不会使用演示数据代替。",
                                    "details": {
                                        "demoFallback": False,
                                        "externalWritePerformed": False,
                                    },
                                }
                            },
                            HTTPStatus.SERVICE_UNAVAILABLE,
                        )
                        return
                    try:
                        proposal_id = self._resume_identifier(
                            segments[2],
                            field_name="proposalId",
                        )
                        workspace = (
                            owner._candidate_resume_ai_proposal_workspace(
                                proposal_id
                            )
                        )
                        if workspace is None:
                            self._json(
                                {
                                    "error": {
                                        "code": "resume_ai_proposal_not_found",
                                        "message": "未找到可访问的 AI 简历提案。",
                                    }
                                },
                                HTTPStatus.NOT_FOUND,
                            )
                            return
                        self._json(
                            {
                                "data": owner._candidate_resume_web_payload(
                                    workspace
                                )
                            }
                        )
                    except ValueError:
                        self._json(
                            {
                                "error": {
                                    "code": "invalid_resume_ai_request",
                                    "message": "AI 简历提案标识无效。",
                                }
                            },
                            HTTPStatus.BAD_REQUEST,
                        )
                    return
                if (
                    len(segments) == 4
                    and segments[:2] == ["api", "documents"]
                    and segments[3] == "multimodal-review"
                ):
                    if not self._authorize_candidate_read():
                        return
                    try:
                        if parsed_path.query:
                            raise ValueError(
                                "multimodal review lookup accepts no query fields"
                            )
                        document_id = self._multimodal_identifier(segments[2])
                        if owner._candidate_document(document_id) is None:
                            self._multimodal_error(
                                "candidate_document_not_found",
                                "未找到可访问的候选人文档。",
                                HTTPStatus.NOT_FOUND,
                            )
                            return
                        workspace = (
                            owner.source_document_multimodal_review.review_workspace(
                                document_id
                            )
                        )
                        self._json(
                            {
                                "data": owner._candidate_multimodal_web_payload(
                                    workspace
                                )
                            }
                        )
                    except ValueError:
                        self._multimodal_error(
                            "invalid_multimodal_request",
                            "多模态文档请求参数无效。",
                            HTTPStatus.BAD_REQUEST,
                        )
                    except RuntimeError:
                        self._multimodal_error(
                            "multimodal_review_conflict",
                            "待核对内容已变化，请刷新后重试。",
                            HTTPStatus.CONFLICT,
                        )
                    return
                if (
                    len(segments) == 3
                    and segments[:2] == ["api", "resumes"]
                ):
                    if not self._authorize_candidate_read():
                        return
                    try:
                        if parsed_path.query:
                            raise ValueError(
                                "resume revision lookup accepts no query fields"
                            )
                        revision_id = self._resume_identifier(
                            segments[2],
                            field_name="revisionId",
                        )
                        resolved = owner._candidate_resume_revision(revision_id)
                        if resolved is None:
                            self._json(
                                {"error": "resume_revision_not_found"},
                                HTTPStatus.NOT_FOUND,
                            )
                            return
                        document, revision = resolved
                        self._json(
                            {
                                "data": owner._candidate_resume_web_payload(
                                    owner._candidate_resume_revision_workspace(
                                        document,
                                        revision,
                                    )
                                )
                            }
                        )
                    except ValueError as exc:
                        self._json(
                            {"error": "operation_failed", "detail": str(exc)},
                            HTTPStatus.BAD_REQUEST,
                        )
                    return
                if segments == ["api", "job-filter-presets"]:
                    try:
                        query = self._single_query_values(
                            parsed_path.query,
                            allowed_fields={"profileId"},
                        )
                        profile_id = query.get("profileId", "primary")
                        if profile_id != "primary":
                            raise PermissionError(
                                "only the primary candidate profile is available"
                            )
                        self._json(
                            {
                                "data": owner.job_filter_preset_service.list(
                                    "primary"
                                )
                            }
                        )
                    except PermissionError as exc:
                        self._json(
                            {"error": "operation_forbidden", "detail": str(exc)},
                            HTTPStatus.FORBIDDEN,
                        )
                    except ValueError as exc:
                        self._json(
                            {
                                "error": "invalid_job_filter_preset_request",
                                "detail": str(exc),
                            },
                            HTTPStatus.BAD_REQUEST,
                        )
                    return
                if (
                    len(segments) == 3
                    and segments[:2] == ["api", "job-filter-presets"]
                ):
                    try:
                        if parsed_path.query:
                            raise ValueError(
                                "job filter preset lookup accepts no query fields"
                            )
                        preset = owner.job_filter_preset_service.get(
                            unquote(segments[2])
                        )
                        if preset is None:
                            self._json(
                                {"error": "job_filter_preset_not_found"},
                                HTTPStatus.NOT_FOUND,
                            )
                        elif preset.get("profileId") != "primary":
                            self._json(
                                {"error": "job_filter_preset_not_found"},
                                HTTPStatus.NOT_FOUND,
                            )
                        else:
                            self._json({"data": preset})
                    except ValueError as exc:
                        self._json(
                            {
                                "error": "invalid_job_filter_preset_request",
                                "detail": str(exc),
                            },
                            HTTPStatus.BAD_REQUEST,
                        )
                    return
                if (
                    len(segments) == 4
                    and segments[:3] == ["api", "profile", "preference_drafts"]
                ):
                    try:
                        draft = owner.candidate_preference_service.get_draft(
                            unquote(segments[3])
                        )
                    except CandidatePreferenceDraftNotFoundError as exc:
                        self._json(
                            {
                                "error": {
                                    "code": "preference_draft_not_found",
                                    "message": str(exc),
                                }
                            },
                            HTTPStatus.NOT_FOUND,
                        )
                        return
                    self._json({"data": draft})
                    return
                if (
                    len(segments) == 4
                    and segments[:3]
                    == ["api", "documents", "purge-reports"]
                ):
                    report_id = unquote(segments[3]).strip()
                    if not owner._candidate_purge_report_is_available(
                        report_id,
                        allow_executed_tombstone=True,
                    ):
                        self._json(
                            {"error": "candidate_purge_report_not_found"},
                            HTTPStatus.NOT_FOUND,
                        )
                        return
                    report = (
                        owner.source_document_lifecycle.repository.get_report(
                            report_id
                        )
                    )
                    assert report is not None
                    self._json({"data": report.to_public_dict()})
                    return
                owner._serve_static(self, path)

            def do_PUT(self) -> None:  # noqa: N802
                if not self._authorize_write():
                    return
                if not self._has_content_type("application/json"):
                    self._json(
                        {"error": "application_json_required"},
                        HTTPStatus.UNSUPPORTED_MEDIA_TYPE,
                    )
                    return
                segments = [
                    value
                    for value in urlparse(self.path).path.split("/")
                    if value
                ]
                try:
                    payload = self._require_json()
                    if payload is None:
                        return
                    if (
                        len(segments) == 3
                        and segments[:2] == ["api", "job-filter-presets"]
                    ):
                        try:
                            self._reject_unknown_fields(
                                payload,
                                {
                                    "name",
                                    "filters",
                                    "sort",
                                    "profileId",
                                    "expectedVersion",
                                },
                            )
                            profile_id = payload.get("profileId", "primary")
                            expected_version = payload.get("expectedVersion")
                            filters = payload.get("filters")
                            sort = payload.get("sort")
                            if profile_id != "primary":
                                raise PermissionError(
                                    "only the primary candidate profile is available"
                                )
                            if (
                                type(expected_version) is not int
                                or expected_version < 0
                            ):
                                raise ValueError(
                                    "expectedVersion must be a non-negative integer"
                                )
                            if not isinstance(filters, dict):
                                raise ValueError("filters must be an object")
                            if not isinstance(sort, list):
                                raise ValueError("sort must be a list")
                            preset = owner.job_filter_preset_service.save(
                                preset_id=unquote(segments[2]),
                                name=payload.get("name"),  # type: ignore[arg-type]
                                filters=filters,
                                sort=sort,  # type: ignore[arg-type]
                                profile_id="primary",
                                expected_version=expected_version,
                            )
                            self._json({"data": preset})
                        except JobFilterPresetConflictError as exc:
                            self._job_filter_conflict(exc)
                        except PermissionError as exc:
                            self._json(
                                {
                                    "error": "operation_forbidden",
                                    "detail": str(exc),
                                },
                                HTTPStatus.FORBIDDEN,
                            )
                        except ValueError as exc:
                            self._json(
                                {
                                    "error": "invalid_job_filter_preset_request",
                                    "detail": str(exc),
                                },
                                HTTPStatus.BAD_REQUEST,
                            )
                        return
                    if segments == [
                        "api",
                        "profile",
                        "recruitment_process_preference",
                    ]:
                        self._reject_unknown_fields(
                            payload,
                            {
                                "expectedVersion",
                                "expectedFingerprint",
                                "source",
                                "preference",
                            },
                        )
                        self._location_source(payload)
                        preference_payload = payload.get("preference")
                        if not isinstance(preference_payload, dict):
                            raise ValueError("preference must be an object")
                        self._reject_unknown_fields(
                            preference_payload,
                            {
                                "interviewModes",
                                "maxInterviewRounds",
                                "acceptsWrittenTest",
                                "writtenTestTypes",
                                "takeHomeMaxMinutes",
                                "onsiteTravelWillingness",
                                "interviewAutoSchedulingEnabled",
                                "interviewTimezone",
                                "interviewAvailabilityWindows",
                                "interviewPreferredTimePeriods",
                                "interviewDefaultDurationMinutes",
                                "interviewMinimumGapMinutes",
                                "interviewMaxPerDay",
                                "separateOnsiteLocationsByDay",
                            },
                        )
                        interview_modes = preference_payload.get(
                            "interviewModes", []
                        )
                        written_test_types = preference_payload.get(
                            "writtenTestTypes", []
                        )
                        accepts_written_test = preference_payload.get(
                            "acceptsWrittenTest"
                        )
                        availability_windows = preference_payload.get(
                            "interviewAvailabilityWindows", []
                        )
                        preferred_periods = preference_payload.get(
                            "interviewPreferredTimePeriods",
                            ["morning", "afternoon"],
                        )
                        if not isinstance(interview_modes, list) or not all(
                            isinstance(value, str) for value in interview_modes
                        ):
                            raise ValueError("interviewModes must be a string list")
                        if not isinstance(written_test_types, list) or not all(
                            isinstance(value, str) for value in written_test_types
                        ):
                            raise ValueError("writtenTestTypes must be a string list")
                        if accepts_written_test is not None and type(
                            accepts_written_test
                        ) is not bool:
                            raise ValueError(
                                "acceptsWrittenTest must be boolean or null"
                            )
                        if not isinstance(availability_windows, list) or not all(
                            isinstance(value, dict) for value in availability_windows
                        ):
                            raise ValueError(
                                "interviewAvailabilityWindows must be an object list"
                            )
                        if not isinstance(preferred_periods, list) or not all(
                            isinstance(value, str) for value in preferred_periods
                        ):
                            raise ValueError(
                                "interviewPreferredTimePeriods must be a string list"
                            )
                        for boolean_field, default in (
                            ("interviewAutoSchedulingEnabled", False),
                            ("separateOnsiteLocationsByDay", True),
                        ):
                            if type(
                                preference_payload.get(boolean_field, default)
                            ) is not bool:
                                raise ValueError(f"{boolean_field} must be boolean")
                        if not isinstance(
                            preference_payload.get(
                                "onsiteTravelWillingness", "unknown"
                            ),
                            str,
                        ):
                            raise ValueError(
                                "onsiteTravelWillingness must be a string"
                            )
                        preference = RecruitmentProcessPreference(
                            profile_id="primary",
                            interview_modes=interview_modes,
                            max_interview_rounds=preference_payload.get(
                                "maxInterviewRounds", 0
                            ),  # type: ignore[arg-type]
                            accepts_written_test=accepts_written_test,
                            written_test_types=written_test_types,
                            take_home_max_minutes=preference_payload.get(
                                "takeHomeMaxMinutes", 0
                            ),  # type: ignore[arg-type]
                            onsite_travel_willingness=preference_payload.get(
                                "onsiteTravelWillingness", "unknown"
                            ),  # type: ignore[arg-type]
                            interview_auto_scheduling_enabled=preference_payload.get(
                                "interviewAutoSchedulingEnabled", False
                            ),  # type: ignore[arg-type]
                            interview_timezone=str(
                                preference_payload.get(
                                    "interviewTimezone", "Asia/Shanghai"
                                )
                            ),
                            interview_availability_windows=availability_windows,
                            interview_preferred_time_periods=preferred_periods,
                            interview_default_duration_minutes=preference_payload.get(
                                "interviewDefaultDurationMinutes", 60
                            ),  # type: ignore[arg-type]
                            interview_minimum_gap_minutes=preference_payload.get(
                                "interviewMinimumGapMinutes", 120
                            ),  # type: ignore[arg-type]
                            interview_max_per_day=preference_payload.get(
                                "interviewMaxPerDay", 1
                            ),  # type: ignore[arg-type]
                            separate_onsite_locations_by_day=preference_payload.get(
                                "separateOnsiteLocationsByDay", True
                            ),  # type: ignore[arg-type]
                            actor="user",
                            source="strategy",
                        )
                        owner.candidate_location_service.save_recruitment_process_preference(
                            preference,
                            expected_version=self._location_expected_version(
                                payload
                            ),
                            expected_fingerprint=self._location_expected_fingerprint(
                                payload
                            ),
                        )
                        self._json({"data": self._location_snapshot()})
                        return
                    if segments == [
                        "api",
                        "profile",
                        "commute_preference",
                    ]:
                        self._reject_unknown_fields(
                            payload,
                            {
                                "expectedVersion",
                                "expectedFingerprint",
                                "source",
                                "preference",
                            },
                        )
                        self._location_source(payload)
                        preference_payload = payload.get("preference")
                        if not isinstance(preference_payload, dict):
                            raise ValueError("preference must be an object")
                        self._reject_unknown_fields(
                            preference_payload,
                            {
                                "nearbySearchEnabled",
                                "maxOneWayMinutes",
                                "transportModes",
                                "maxTransfers",
                                "onsiteDaysPerWeek",
                                "commuteWeight",
                            },
                        )
                        transport_modes = preference_payload.get(
                            "transportModes", []
                        )
                        if not isinstance(transport_modes, list) or not all(
                            isinstance(value, str) for value in transport_modes
                        ):
                            raise ValueError("transportModes must be a string list")
                        if type(
                            preference_payload.get("nearbySearchEnabled", False)
                        ) is not bool:
                            raise ValueError(
                                "nearbySearchEnabled must be a boolean"
                            )
                        preference = CommutePreference(
                            profile_id="primary",
                            nearby_search_enabled=preference_payload.get(
                                "nearbySearchEnabled", False
                            ),  # type: ignore[arg-type]
                            max_one_way_minutes=preference_payload.get(
                                "maxOneWayMinutes", 0
                            ),  # type: ignore[arg-type]
                            transport_modes=transport_modes,
                            max_transfers=preference_payload.get(
                                "maxTransfers", 0
                            ),  # type: ignore[arg-type]
                            onsite_days_per_week=preference_payload.get(
                                "onsiteDaysPerWeek"
                            ),  # type: ignore[arg-type]
                            commute_weight=preference_payload.get(
                                "commuteWeight", 10
                            ),  # type: ignore[arg-type]
                            actor="user",
                            source="strategy",
                        )
                        owner.candidate_location_service.save_commute_preference(
                            preference,
                            expected_version=self._location_expected_version(
                                payload
                            ),
                            expected_fingerprint=self._location_expected_fingerprint(
                                payload
                            ),
                        )
                        self._json({"data": self._location_snapshot()})
                        return
                    if (
                        len(segments) == 4
                        and segments[:3]
                        == ["api", "profile", "location_anchors"]
                    ):
                        self._save_location_anchor(
                            payload,
                            anchor_id=unquote(segments[3]),
                            expected_version=self._location_expected_version(
                                payload
                            ),
                        )
                        return
                    if (
                        len(segments) == 4
                        and segments[:3]
                        == ["api", "profile", "preferred_regions"]
                    ):
                        self._save_preferred_region(
                            payload,
                            region_id=unquote(segments[3]),
                            expected_version=self._location_expected_version(
                                payload
                            ),
                        )
                        return
                    self._json({"error": "not_found"}, HTTPStatus.NOT_FOUND)
                except CandidateLocationConflictError as exc:
                    self._location_conflict(exc)
                except CandidateLocationVersionConflictError as exc:
                    self._location_version_conflict(exc)
                except KeyError:
                    self._json(
                        {"error": "record_not_found"},
                        HTTPStatus.NOT_FOUND,
                    )
                except PermissionError:
                    self._json(
                        {"error": "location_operation_forbidden"},
                        HTTPStatus.FORBIDDEN,
                    )
                except ValueError as exc:
                    self._json(
                        {"error": "invalid_location_request", "detail": str(exc)},
                        HTTPStatus.BAD_REQUEST,
                    )

            def do_POST(self) -> None:  # noqa: N802
                if not self._authorize_write():
                    return
                path = urlparse(self.path).path
                segments = [value for value in path.split("/") if value]
                expected_content_type = (
                    "application/octet-stream"
                    if segments
                    in (
                        ["api", "documents", "import"],
                        ["api", "documents", "multimodal-import"],
                        ["api", "application-profile", "import"],
                    )
                    else "application/json"
                )
                if not self._has_content_type(expected_content_type):
                    error = (
                        "application_octet_stream_required"
                        if expected_content_type == "application/octet-stream"
                        else "application_json_required"
                    )
                    if self._is_candidate_multimodal_request():
                        self._multimodal_error(
                            "unsupported_multimodal_media_type",
                            (
                                "多模态文档导入必须使用 application/octet-stream。"
                                if expected_content_type == "application/octet-stream"
                                else "多模态文档操作必须使用 application/json。"
                            ),
                            HTTPStatus.UNSUPPORTED_MEDIA_TYPE,
                        )
                    else:
                        self._json(
                            {"error": error},
                            HTTPStatus.UNSUPPORTED_MEDIA_TYPE,
                        )
                    return
                try:
                    if segments == ["api", "candidate-follow-ups", "plans"]:
                        self._candidate_follow_up_response(
                            lambda: owner.candidate_follow_up_planning.create_plan(
                                self._bounded_json_object(maximum_bytes=64_000)
                            ),
                            status=HTTPStatus.CREATED,
                        )
                        return
                    if (
                        len(segments) == 5
                        and segments[:3] == ["api", "candidate-follow-ups", "plans"]
                        and segments[4] == "cancel"
                    ):
                        if self._bounded_json_object(maximum_bytes=1_000):
                            raise ValueError("cancel follow-up accepts an empty object")
                        self._candidate_follow_up_response(
                            lambda: owner.candidate_follow_up_planning.cancel_plan(
                                unquote(segments[3])
                            )
                        )
                        return
                    if segments == ["api", "passive-job-intake", "jobs"]:
                        result = owner.passive_job_intake.import_job(
                            self._request_json()
                        )
                        self._json({"data": result}, HTTPStatus.CREATED)
                        return
                    if segments == [
                        "api",
                        "candidate-communication",
                        "drafts",
                    ]:
                        self._candidate_communication_response(
                            lambda: owner.candidate_communication_web.save_draft(
                                self._candidate_communication_json()
                            ),
                            status=HTTPStatus.CREATED,
                        )
                        return
                    if segments == [
                        "api",
                        "candidate-communication",
                        "style-samples",
                    ]:
                        self._candidate_communication_response(
                            lambda: owner.candidate_communication_web.save_style_sample(
                                self._candidate_communication_json()
                            ),
                            status=HTTPStatus.CREATED,
                        )
                        return
                    if (
                        len(segments) == 5
                        and segments[:3]
                        == ["api", "candidate-communication", "drafts"]
                        and segments[4]
                        in {
                            "regenerate",
                            "edit",
                            "approval-preview",
                            "approve-queue",
                        }
                    ):
                        draft_id = unquote(segments[3])
                        action = segments[4]
                        operations = {
                            "regenerate": (
                                owner.candidate_communication_web.regenerate_draft
                            ),
                            "edit": owner.candidate_communication_web.edit_draft,
                            "approval-preview": (
                                owner.candidate_communication_web.approve_queue_preview
                            ),
                            "approve-queue": (
                                owner.candidate_communication_web.approve_for_queue
                            ),
                        }
                        self._candidate_communication_response(
                            lambda: operations[action](
                                draft_id,
                                self._candidate_communication_json(),
                            )
                        )
                        return
                    if segments == [
                        "api",
                        "interview-planning",
                        "events",
                    ]:
                        self._interview_planning_response(
                            lambda: owner.candidate_interview_planning_web.create_event(
                                self._interview_planning_json()
                            ),
                            status=HTTPStatus.CREATED,
                        )
                        return
                    if (
                        len(segments) == 5
                        and segments[:3]
                        == ["api", "interview-planning", "events"]
                        and segments[4] == "confirm"
                    ):
                        event_id = unquote(segments[3])
                        self._interview_planning_response(
                            lambda: owner.candidate_interview_planning_web.confirm_event(
                                event_id,
                                self._interview_planning_json(),
                            )
                        )
                        return
                    if segments == [
                        "api",
                        "interview-planning",
                        "budget-recommendations",
                    ]:
                        self._interview_planning_response(
                            lambda: owner.candidate_interview_planning_web.recommend_budget(
                                self._interview_planning_json()
                            )
                        )
                        return
                    if segments == [
                        "api",
                        "interview-planning",
                        "budgets",
                    ]:
                        self._interview_planning_response(
                            lambda: owner.candidate_interview_planning_web.save_budget(
                                self._interview_planning_json()
                            ),
                            status=HTTPStatus.CREATED,
                        )
                        return
                    if segments == [
                        "api",
                        "interview-planning",
                        "schedules",
                    ]:
                        self._interview_planning_response(
                            lambda: owner.candidate_interview_planning_web.generate_schedule(
                                self._interview_planning_json()
                            ),
                            status=HTTPStatus.CREATED,
                        )
                        return
                    if (
                        len(segments) == 5
                        and segments[:3]
                        == ["api", "interview-planning", "tasks"]
                        and segments[4] in {
                            "complete",
                            "complete-from-interview",
                        }
                    ):
                        task_id = unquote(segments[3])
                        task_action = segments[4]
                        if task_action == "complete":
                            operation = lambda: owner.candidate_interview_planning_web.complete_task_with_user_evidence(
                                task_id,
                                self._interview_planning_json(),
                            )
                        else:
                            operation = lambda: owner.candidate_interview_planning_web.complete_task_from_interview_assessment(
                                task_id,
                                self._interview_planning_json(),
                            )
                        self._interview_planning_response(operation)
                        return
                    if segments == [
                        "api",
                        "interview-planning",
                        "interview-lab",
                        "sessions",
                    ]:
                        self._interview_planning_response(
                            lambda: owner.candidate_interview_planning_web.create_interview_session(
                                self._interview_planning_json()
                            ),
                            status=HTTPStatus.CREATED,
                        )
                        return
                    if (
                        len(segments) == 6
                        and segments[:4]
                        == [
                            "api",
                            "interview-planning",
                            "interview-lab",
                            "sessions",
                        ]
                        and segments[5]
                        in {
                            "questions",
                            "answers",
                            "evaluations",
                            "complete",
                            "retry",
                        }
                    ):
                        session_id = unquote(segments[4])
                        interview_action = segments[5]
                        actions = {
                            "questions": owner.candidate_interview_planning_web.generate_interview_questions,
                            "answers": owner.candidate_interview_planning_web.submit_interview_answer,
                            "evaluations": owner.candidate_interview_planning_web.evaluate_interview_answer,
                            "complete": owner.candidate_interview_planning_web.complete_interview_session,
                            "retry": owner.candidate_interview_planning_web.retry_interview_session,
                        }
                        self._interview_planning_response(
                            lambda: actions[interview_action](
                                session_id,
                                self._interview_planning_json(),
                            ),
                            status=(
                                HTTPStatus.CREATED
                                if interview_action == "retry"
                                else HTTPStatus.OK
                            ),
                        )
                        return
                    if (
                        len(segments) == 4
                        and segments[:2] == ["api", "resumes"]
                        and segments[3] == "presentation"
                    ):
                        if urlparse(self.path).query:
                            raise ValueError(
                                "resume presentation create accepts no query fields"
                            )
                        revision_id = self._resume_identifier(
                            segments[2],
                            field_name="revisionId",
                        )
                        if owner._candidate_resume_revision(revision_id) is None:
                            self._json(
                                {
                                    "error": {
                                        "code": "resume_revision_not_found",
                                        "message": "未找到可访问的简历修订。",
                                    }
                                },
                                HTTPStatus.NOT_FOUND,
                            )
                            return
                        payload = self._bounded_json_object(
                            maximum_bytes=12_000
                        )
                        workspace = owner.resume_presentation_web.create(
                            revision_id,
                            payload,
                        )
                        self._json(
                            {
                                "data": owner._candidate_resume_web_payload(
                                    workspace
                                )
                            },
                            HTTPStatus.CREATED,
                        )
                        return
                    if (
                        len(segments) == 4
                        and segments[:2]
                        == ["api", "resume-presentations"]
                        and segments[3] in {"save", "approve", "export"}
                    ):
                        if urlparse(self.path).query:
                            raise ValueError(
                                "resume presentation action accepts no query fields"
                            )
                        presentation_id = self._resume_identifier(
                            segments[2],
                            field_name="presentationId",
                        )
                        presentation = (
                            owner.resume_product_repository.get_presentation(
                                presentation_id
                            )
                        )
                        if (
                            owner._candidate_resume_revision(
                                presentation.resume_revision_id
                            )
                            is None
                        ):
                            self._json(
                                {
                                    "error": {
                                        "code": "resume_presentation_not_found",
                                        "message": "未找到可访问的简历版式。",
                                    }
                                },
                                HTTPStatus.NOT_FOUND,
                            )
                            return
                        payload = self._bounded_json_object(
                            maximum_bytes=12_000
                        )
                        action = segments[3]
                        if action == "save":
                            result = owner.resume_presentation_web.save(
                                presentation_id,
                                payload,
                            )
                        elif action == "approve":
                            result = owner.resume_presentation_web.approve(
                                presentation_id,
                                payload,
                            )
                        else:
                            result = owner.resume_presentation_web.export(
                                presentation_id,
                                payload,
                            )
                        self._json(
                            {
                                "data": owner._candidate_resume_web_payload(
                                    result
                                )
                            }
                        )
                        return
                    if segments == [
                        "api",
                        "documents",
                        "multimodal-import",
                    ]:
                        content_lengths = self.headers.get_all(
                            "Content-Length", []
                        )
                        transfer_encodings = self.headers.get_all(
                            "Transfer-Encoding", []
                        )
                        if len(content_lengths) != 1 or transfer_encodings:
                            self._drain_available_request_bytes(
                                MULTIMODAL_VAULT_MAX_BYTES + 1
                            )
                            raise ValueError(
                                "multimodal import requires one bounded Content-Length"
                            )
                        try:
                            content_length = int(content_lengths[0])
                        except ValueError as exc:
                            raise ValueError(
                                "Content-Length must be an integer"
                            ) from exc
                        if content_length < 1:
                            raise ValueError(
                                "multimodal candidate document cannot be empty"
                            )
                        if content_length > MULTIMODAL_VAULT_MAX_BYTES:
                            self._drain_available_request_bytes(
                                min(
                                    content_length,
                                    MULTIMODAL_VAULT_MAX_BYTES + 1,
                                )
                            )
                            self.close_connection = True
                            self._multimodal_error(
                                "multimodal_document_too_large",
                                "文档超过 40MB 上限。",
                                HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                                details={
                                    "maxBytes": MULTIMODAL_VAULT_MAX_BYTES
                                },
                            )
                            return
                        (
                            encoded_name,
                            enable_ocr,
                            embedded_image_ocr,
                            legacy_conversion,
                        ) = self._multimodal_import_headers()
                        try:
                            safe_name = owner._safe_upload_name(
                                encoded_name,
                                supported_suffixes=set(
                                    MULTIMODAL_SUPPORTED_SUFFIX_TO_MIME
                                ),
                            )
                        except _UnsupportedCandidateDocumentSuffix:
                            self._drain_available_request_bytes(content_length)
                            self._multimodal_error(
                                "unsupported_multimodal_document_format",
                                "暂不支持该文档格式。",
                                HTTPStatus.UNSUPPORTED_MEDIA_TYPE,
                            )
                            return
                        suffix = Path(safe_name).suffix.casefold()
                        if suffix == ".doc" and not legacy_conversion:
                            self._drain_available_request_bytes(content_length)
                            self._multimodal_error(
                                "legacy_doc_conversion_required",
                                "旧版 DOC 需要明确启用安全本地转换。",
                                HTTPStatus.UNPROCESSABLE_ENTITY,
                            )
                            return
                        if (
                            suffix == ".doc"
                            and owner.source_document_multimodal_ingestion.legacy_doc_converter
                            is None
                        ):
                            self._drain_available_request_bytes(content_length)
                            self._multimodal_error(
                                "legacy_doc_converter_unavailable",
                                "尚未配置安全本地 DOC 转换器。",
                                HTTPStatus.SERVICE_UNAVAILABLE,
                            )
                            return
                        content = self.rfile.read(content_length)
                        if len(content) != content_length:
                            raise ValueError(
                                "multimodal candidate document upload was incomplete"
                            )
                        imported = owner._import_candidate_multimodal_document(
                            encoded_name=encoded_name,
                            content=content,
                            options=MultimodalIngestionOptions(
                                enable_ocr=enable_ocr,
                                docx_embedded_image_ocr=embedded_image_ocr,
                                enable_visual_analysis=False,
                                enable_legacy_doc_conversion=legacy_conversion,
                            ),
                        )
                        provider_calls = {
                            "ocr": int(imported.provider_calls.get("ocr", 0)),
                            "pdfRasterizer": int(
                                imported.provider_calls.get("pdf_rasterizer", 0)
                            ),
                            "visual": int(
                                imported.provider_calls.get("visual", 0)
                            ),
                            "legacyDocConverter": int(
                                imported.provider_calls.get(
                                    "legacy_doc_converter", 0
                                )
                            ),
                        }
                        if provider_calls["visual"] != 0:
                            raise RuntimeError(
                                "visual analysis ran during multimodal import"
                            )
                        review_workspace = (
                            owner.source_document_multimodal_review.review_workspace(
                                imported.document.document_id
                            )
                        )
                        response = {
                            "data": {
                                "contractVersion": (
                                    "candidate_document_multimodal_web_v1"
                                ),
                                "created": bool(imported.created),
                                "document": owner.projection.document_payload(
                                    imported.document
                                ),
                                "pendingReview": dict(
                                    review_workspace["pendingReview"]
                                ),
                                "providerCalls": provider_calls,
                                "externalVisualAnalysisEnabled": False,
                                "externalCallsPerformed": False,
                            },
                            "workspace": owner.projection.snapshot(),
                            "documentWorkspace": (
                                owner._candidate_document_lifecycle_workspace()
                            ),
                            "multimodalWorkspace": (
                                owner.source_document_multimodal_review.workspace()
                            ),
                        }
                        self._json(
                            owner._candidate_multimodal_web_payload(response)
                        )
                        return
                    if (
                        len(segments) == 6
                        and segments[:2] == ["api", "documents"]
                        and segments[3:5]
                        == ["multimodal-review", "items"]
                    ):
                        payload = self._bounded_json_object(
                            maximum_bytes=12_000
                        )
                        self._reject_multimodal_unknown_fields(
                            payload,
                            {
                                "itemType",
                                "expectedFingerprint",
                                "expectedReviewFingerprint",
                                "decision",
                                "correctedText",
                            },
                        )
                        document_id = self._multimodal_identifier(segments[2])
                        item_id = self._multimodal_identifier(segments[5])
                        if owner._candidate_document(document_id) is None:
                            self._multimodal_error(
                                "candidate_document_not_found",
                                "未找到可访问的候选人文档。",
                                HTTPStatus.NOT_FOUND,
                            )
                            return
                        item_type = self._multimodal_required_string(
                            payload,
                            "itemType",
                            maximum_length=32,
                        )
                        if item_type not in {"ocr_span", "visual_inference"}:
                            raise ValueError("itemType is invalid")
                        expected_fingerprint = (
                            self._multimodal_required_string(
                                payload,
                                "expectedFingerprint",
                                maximum_length=256,
                            )
                        )
                        expected_review_fingerprint = (
                            self._multimodal_required_string(
                                payload,
                                "expectedReviewFingerprint",
                                maximum_length=256,
                            )
                        )
                        decision = self._multimodal_required_string(
                            payload,
                            "decision",
                            maximum_length=40,
                        )
                        if decision not in {
                            "accept_as_evidence_draft",
                            "reject",
                        }:
                            raise ValueError("decision is invalid")
                        corrected_text: str | None = None
                        if decision == "accept_as_evidence_draft":
                            corrected_text = self._multimodal_required_string(
                                payload,
                                "correctedText",
                                maximum_length=8_000,
                            )
                        elif "correctedText" in payload:
                            raise ValueError(
                                "rejected review cannot include correctedText"
                            )
                        result = owner.source_document_multimodal_review.decide(
                            document_id,
                            item_id,
                            item_type=item_type,
                            expected_item_fingerprint=expected_fingerprint,
                            expected_review_fingerprint=(
                                expected_review_fingerprint
                            ),
                            action=decision,
                            corrected_text=corrected_text,
                            actor="user",
                        )
                        response = {
                            "data": result,
                            "workspace": owner.projection.snapshot(),
                            "multimodalWorkspace": (
                                owner.source_document_multimodal_review.workspace()
                            ),
                            "reviewWorkspace": (
                                owner.source_document_multimodal_review.review_workspace(
                                    document_id
                                )
                            ),
                        }
                        self._json(
                            owner._candidate_multimodal_web_payload(response)
                        )
                        return
                    if (
                        len(segments) == 4
                        and segments[:2] == ["api", "documents"]
                        and segments[3]
                        == "external-visual-authorizations"
                    ):
                        payload = self._bounded_json_object(
                            maximum_bytes=2_048
                        )
                        self._reject_multimodal_unknown_fields(
                            payload,
                            {
                                "expectedDocumentFingerprint",
                                "analyzer",
                                "purpose",
                                "expiresAt",
                                "confirmed",
                            },
                        )
                        document_id = self._multimodal_identifier(segments[2])
                        if owner._candidate_document(document_id) is None:
                            self._multimodal_error(
                                "candidate_document_not_found",
                                "未找到可访问的候选人文档。",
                                HTTPStatus.NOT_FOUND,
                            )
                            return
                        if payload.get("confirmed") is not True:
                            raise PermissionError(
                                "external visual authorization is not confirmed"
                            )
                        expected_document_fingerprint = (
                            self._multimodal_required_string(
                                payload,
                                "expectedDocumentFingerprint",
                                maximum_length=256,
                            )
                        )
                        analyzer = self._multimodal_required_string(
                            payload,
                            "analyzer",
                            maximum_length=160,
                        )
                        purpose = self._multimodal_required_string(
                            payload,
                            "purpose",
                            maximum_length=500,
                        )
                        expires_at = self._multimodal_required_string(
                            payload,
                            "expiresAt",
                            maximum_length=80,
                        )
                        available_analyzers = (
                            owner.source_document_multimodal_review.available_external_visual_analyzers
                        )
                        if not available_analyzers:
                            self._multimodal_error(
                                "external_visual_provider_unavailable",
                                "尚未配置外部视觉分析器。",
                                HTTPStatus.SERVICE_UNAVAILABLE,
                            )
                            return
                        if analyzer not in available_analyzers:
                            raise ValueError(
                                "requested external visual analyzer is unavailable"
                            )
                        result = owner.source_document_multimodal_review.grant_external_visual_authorization(
                            document_id,
                            expected_document_fingerprint=(
                                expected_document_fingerprint
                            ),
                            analyzer=analyzer,
                            purpose=purpose,
                            expires_at=expires_at,
                            confirmed=True,
                            actor="user",
                        )
                        response = {
                            "data": result,
                            "multimodalWorkspace": (
                                owner.source_document_multimodal_review.workspace()
                            ),
                            "reviewWorkspace": (
                                owner.source_document_multimodal_review.review_workspace(
                                    document_id
                                )
                            ),
                        }
                        self._json(
                            owner._candidate_multimodal_web_payload(response)
                        )
                        return
                    if (
                        len(segments) == 6
                        and segments[:2] == ["api", "documents"]
                        and segments[3] == "external-visual-authorizations"
                        and segments[5] == "revoke"
                    ):
                        payload = self._bounded_json_object(
                            maximum_bytes=128
                        )
                        self._reject_multimodal_unknown_fields(
                            payload,
                            {"confirmed"},
                        )
                        if payload.get("confirmed") is not True:
                            raise PermissionError(
                                "external visual revocation is not confirmed"
                            )
                        document_id = self._multimodal_identifier(segments[2])
                        authorization_id = self._multimodal_identifier(
                            segments[4]
                        )
                        if owner._candidate_document(document_id) is None:
                            self._multimodal_error(
                                "candidate_document_not_found",
                                "未找到可访问的候选人文档。",
                                HTTPStatus.NOT_FOUND,
                            )
                            return
                        authorization = (
                            owner.source_document_multimodal_repository.get_authorization(
                                authorization_id
                            )
                        )
                        if (
                            authorization is None
                            or authorization.document_id != document_id
                        ):
                            self._multimodal_error(
                                "external_visual_authorization_not_found",
                                "未找到该文档的视觉分析授权。",
                                HTTPStatus.NOT_FOUND,
                            )
                            return
                        result = owner.source_document_multimodal_review.revoke_external_visual_authorization(
                            document_id,
                            authorization_id,
                            confirmed=True,
                            actor="user",
                        )
                        response = {
                            "data": result,
                            "multimodalWorkspace": (
                                owner.source_document_multimodal_review.workspace()
                            ),
                            "reviewWorkspace": (
                                owner.source_document_multimodal_review.review_workspace(
                                    document_id
                                )
                            ),
                        }
                        self._json(
                            owner._candidate_multimodal_web_payload(response)
                        )
                        return
                    if (
                        len(segments) == 4
                        and segments[:2] == ["api", "documents"]
                        and segments[3] == "external-visual-analysis"
                    ):
                        payload = self._bounded_json_object(
                            maximum_bytes=32_768
                        )
                        self._reject_multimodal_unknown_fields(
                            payload,
                            {
                                "expectedDocumentFingerprint",
                                "authorizationId",
                                "selections",
                            },
                        )
                        document_id = self._multimodal_identifier(segments[2])
                        if owner._candidate_document(document_id) is None:
                            self._multimodal_error(
                                "candidate_document_not_found",
                                "未找到可访问的候选人文档。",
                                HTTPStatus.NOT_FOUND,
                            )
                            return
                        if not (
                            owner.source_document_multimodal_review.available_external_visual_analyzers
                        ):
                            self._multimodal_error(
                                "external_visual_provider_unavailable",
                                "尚未配置外部视觉分析器。",
                                HTTPStatus.SERVICE_UNAVAILABLE,
                            )
                            return
                        expected_document_fingerprint = (
                            self._multimodal_required_string(
                                payload,
                                "expectedDocumentFingerprint",
                                maximum_length=256,
                            )
                        )
                        authorization_id = self._multimodal_required_string(
                            payload,
                            "authorizationId",
                            maximum_length=160,
                        )
                        self._multimodal_identifier(authorization_id)
                        selections = self._multimodal_selections(payload)
                        result = owner.source_document_multimodal_review.run_external_visual_analysis(
                            document_id,
                            expected_document_fingerprint=(
                                expected_document_fingerprint
                            ),
                            authorization_id=authorization_id,
                            selections=selections,
                            actor="user",
                        )
                        if result.get("externalCallPerformed") is not True:
                            raise RuntimeError(
                                "external visual request did not perform the selected analysis"
                            )
                        response = {
                            "data": result,
                            "multimodalWorkspace": (
                                owner.source_document_multimodal_review.workspace()
                            ),
                            "reviewWorkspace": (
                                owner.source_document_multimodal_review.review_workspace(
                                    document_id
                                )
                            ),
                        }
                        self._json(
                            owner._candidate_multimodal_web_payload(response)
                        )
                        return
                    if segments == ["api", "jobs", "query"]:
                        payload = self._require_json()
                        if payload is None:
                            return
                        self._reject_unknown_fields(
                            payload,
                            {"filters", "sort", "limit"},
                        )
                        result = owner.opportunity_query_service.query(
                            filters=payload.get("filters"),  # type: ignore[arg-type]
                            sort=payload.get("sort"),  # type: ignore[arg-type]
                            limit=payload.get("limit", 100),  # type: ignore[arg-type]
                        )
                        self._json({"data": result})
                        return
                    if (
                        len(segments) == 4
                        and segments[:2] == ["api", "jobs"]
                        and segments[3]
                        == "contribution-hypotheses-workspace"
                    ):
                        payload = self._bounded_json_object()
                        self._reject_contribution_unknown_fields(payload, set())
                        opportunity_id = self._contribution_identifier(
                            segments[2],
                            field_name="opportunityId",
                        )
                        if owner.repository.get_opportunity(opportunity_id) is None:
                            self._json(
                                {"error": "opportunity_not_found"},
                                HTTPStatus.NOT_FOUND,
                            )
                            return
                        workspace = (
                            owner.candidate_contribution_hypothesis_service.learning_workspace(
                                opportunity_id,
                                profile_id="primary",
                            )
                        )
                        self._json(
                            {
                                "data": owner._candidate_contribution_hypothesis_web_payload(
                                    workspace
                                )
                            }
                        )
                        return
                    if (
                        len(segments) == 5
                        and segments[:2] == ["api", "jobs"]
                        and segments[3:] == [
                            "contribution-hypotheses",
                            "generate",
                        ]
                    ):
                        payload = self._bounded_json_object()
                        self._reject_contribution_unknown_fields(
                            payload,
                            {
                                "sourceEvidenceIds",
                                "triggerKind",
                                "triggerReference",
                                "triggerText",
                            },
                        )
                        opportunity_id = self._contribution_identifier(
                            segments[2],
                            field_name="opportunityId",
                        )
                        source_evidence_ids = self._contribution_string_list(
                            payload,
                            "sourceEvidenceIds",
                            maximum_items=20,
                            maximum_item_length=160,
                        )
                        for source_evidence_id in source_evidence_ids:
                            self._contribution_identifier(
                                source_evidence_id,
                                field_name="sourceEvidenceId",
                            )
                        trigger_kind = self._contribution_text(
                            payload,
                            "triggerKind",
                            maximum_length=40,
                        )
                        if trigger_kind not in {
                            "jd",
                            "hr_question",
                            "interview_direction",
                        }:
                            raise ValueError("triggerKind is invalid")
                        trigger_reference = self._contribution_text(
                            payload,
                            "triggerReference",
                            maximum_length=120,
                            allow_empty=True,
                        )
                        if trigger_reference:
                            self._contribution_identifier(
                                trigger_reference,
                                field_name="triggerReference",
                            )
                        trigger_text = self._contribution_text(
                            payload,
                            "triggerText",
                            maximum_length=700,
                            allow_empty=True,
                        )
                        if (
                            owner._candidate_contribution_hypothesis_web_payload(
                                trigger_text
                            )
                            != trigger_text
                        ):
                            raise ValueError("triggerText contains private data")
                        generated = (
                            owner.candidate_contribution_hypothesis_service.generate_for_opportunity(
                                opportunity_id,
                                source_evidence_ids=source_evidence_ids,
                                trigger_kind=trigger_kind,
                                trigger_reference=trigger_reference,
                                # A JD request is always rebound to the canonical
                                # stored JD.  Client display excerpts are never
                                # accepted as a competing source of truth.
                                trigger_text=(
                                    "" if trigger_kind == "jd" else trigger_text
                                ),
                                created_by="user",
                            )
                        )
                        self._json(
                            {
                                "data": owner._candidate_contribution_hypothesis_web_payload(
                                    generated
                                )
                            }
                        )
                        return
                    if (
                        len(segments) == 4
                        and segments[:2]
                        == ["api", "contribution-hypotheses"]
                        and segments[3]
                        in {"edit", "needs-review", "confirm", "reject"}
                    ):
                        hypothesis_id = self._contribution_identifier(
                            segments[2],
                            field_name="hypothesisId",
                        )
                        action = segments[3]
                        payload = self._bounded_json_object()
                        allowed_fields = {
                            "edit": {
                                "expectedRevision",
                                "hypothesisText",
                                "confidence",
                                "followUpPoints",
                                "reviewTopics",
                                "minimalVerificationTasks",
                            },
                            "needs-review": {"expectedRevision"},
                            "confirm": {"expectedRevision", "useScopes"},
                            "reject": {"expectedRevision", "reason"},
                        }[action]
                        self._reject_contribution_unknown_fields(
                            payload,
                            allowed_fields,
                        )
                        expected_revision = (
                            self._contribution_expected_revision(payload)
                        )
                        service = (
                            owner.candidate_contribution_hypothesis_service
                        )
                        if action == "edit":
                            hypothesis_text = self._contribution_text(
                                payload,
                                "hypothesisText",
                                maximum_length=4_000,
                            )
                            confidence = payload.get("confidence")
                            if (
                                type(confidence) is not int
                                or not 0 <= confidence <= 100
                            ):
                                raise ValueError(
                                    "confidence must be an integer from 0 to 100"
                                )
                            follow_up_points = (
                                self._contribution_string_list(
                                    payload,
                                    "followUpPoints",
                                    maximum_items=30,
                                    maximum_item_length=1_000,
                                )
                            )
                            review_topics = self._contribution_string_list(
                                payload,
                                "reviewTopics",
                                maximum_items=30,
                                maximum_item_length=1_000,
                            )
                            minimal_verification_tasks = (
                                self._contribution_string_list(
                                    payload,
                                    "minimalVerificationTasks",
                                    maximum_items=30,
                                    maximum_item_length=1_000,
                                )
                            )
                            editable_content = [
                                hypothesis_text,
                                *follow_up_points,
                                *review_topics,
                                *minimal_verification_tasks,
                            ]
                            if (
                                owner._candidate_contribution_hypothesis_web_payload(
                                    editable_content
                                )
                                != editable_content
                            ):
                                raise ValueError(
                                    "contribution hypothesis text contains private data"
                                )
                            result = service.edit(
                                hypothesis_id,
                                expected_revision=expected_revision,
                                hypothesis_text=hypothesis_text,
                                confidence=confidence,
                                follow_up_points=follow_up_points,
                                review_topics=review_topics,
                                minimal_verification_tasks=(
                                    minimal_verification_tasks
                                ),
                                actor="user",
                            )
                        elif action == "needs-review":
                            result = service.mark_needs_review(
                                hypothesis_id,
                                expected_revision=expected_revision,
                                actor="user",
                            )
                        elif action == "confirm":
                            use_scopes = self._contribution_string_list(
                                payload,
                                "useScopes",
                                maximum_items=4,
                                maximum_item_length=50,
                            )
                            result = service.confirm(
                                hypothesis_id,
                                expected_revision=expected_revision,
                                use_scopes=use_scopes,
                                actor="user",
                            )
                        else:
                            reason = self._contribution_text(
                                payload,
                                "reason",
                                maximum_length=1_000,
                            )
                            if (
                                owner._candidate_contribution_hypothesis_web_payload(
                                    reason
                                )
                                != reason
                            ):
                                raise ValueError(
                                    "rejection reason contains private data"
                                )
                            result = service.reject(
                                hypothesis_id,
                                expected_revision=expected_revision,
                                reason=reason,
                                actor="user",
                            )
                        self._json(
                            {
                                "data": owner._candidate_contribution_hypothesis_web_payload(
                                    result
                                )
                            }
                        )
                        return
                    if (
                        len(segments) == 4
                        and segments[:2]
                        == ["api", "hypothesis-learning-tasks"]
                        and segments[3] == "complete"
                    ):
                        task_id = self._contribution_identifier(
                            segments[2],
                            field_name="taskId",
                        )
                        payload = self._bounded_json_object()
                        self._reject_contribution_unknown_fields(
                            payload,
                            {"expectedRevision", "completionEvidence"},
                        )
                        completion_evidence = self._contribution_text(
                            payload,
                            "completionEvidence",
                            maximum_length=2_000,
                        )
                        if (
                            owner._candidate_contribution_hypothesis_web_payload(
                                completion_evidence
                            )
                            != completion_evidence
                        ):
                            raise ValueError(
                                "completionEvidence contains private data"
                            )
                        result = (
                            owner.candidate_contribution_hypothesis_service.complete_learning_task(
                                task_id,
                                expected_revision=(
                                    self._contribution_expected_revision(payload)
                                ),
                                completion_evidence=completion_evidence,
                                actor="user",
                            )
                        )
                        self._json(
                            {
                                "data": owner._candidate_contribution_hypothesis_web_payload(
                                    result
                                )
                            }
                        )
                        return
                    if (
                        len(segments) == 4
                        and segments[:2] == ["api", "jobs"]
                        and segments[3]
                        == "requirement-intelligence-workspace"
                    ):
                        payload = self._bounded_json_object()
                        self._reject_unknown_fields(payload, set())
                        opportunity_id = unquote(segments[2]).strip()
                        if (
                            not opportunity_id
                            or len(opportunity_id) > 128
                            or any(
                                character in opportunity_id
                                for character in "\r\n"
                            )
                        ):
                            raise ValueError(
                                "opportunityId must be a bounded string"
                            )
                        if owner.repository.get_opportunity(opportunity_id) is None:
                            self._json(
                                {"error": "opportunity_not_found"},
                                HTTPStatus.NOT_FOUND,
                            )
                            return
                        workspace = owner.requirement_intelligence_service.build(
                            opportunity_id,
                            profile_id="primary",
                        )
                        self._json(
                            {
                                "data": owner._requirement_intelligence_web_payload(
                                    workspace
                                )
                            }
                        )
                        return
                    if (
                        len(segments) == 4
                        and segments[:2] == ["api", "jobs"]
                        and segments[3] == "company-360-workspace"
                    ):
                        payload = self._bounded_json_object()
                        self._reject_unknown_fields(payload, set())
                        opportunity_id = unquote(segments[2]).strip()
                        if (
                            not opportunity_id
                            or len(opportunity_id) > 128
                            or any(
                                character in opportunity_id
                                for character in "\r\n"
                            )
                        ):
                            raise ValueError(
                                "opportunityId must be a bounded string"
                            )
                        if owner.repository.get_opportunity(opportunity_id) is None:
                            self._json(
                                {"error": "opportunity_not_found"},
                                HTTPStatus.NOT_FOUND,
                            )
                            return
                        workspace = (
                            owner.company_360_workspace_service.build_candidate_web_workspace(
                                opportunity_id,
                                profile_id="primary",
                                include_candidate_private_content=True,
                            )
                        )
                        self._json({"data": workspace})
                        return
                    if segments == ["api", "company-research", "policy"]:
                        payload = self._bounded_json_object(maximum_bytes=8_000)
                        self._reject_unknown_fields(
                            payload,
                            {"profileId", "expectedVersion", "enabled", "strategy"},
                        )
                        profile_id = str(payload.get("profileId", "primary")).strip()
                        expected_version = payload.get("expectedVersion")
                        enabled = payload.get("enabled")
                        strategy = str(payload.get("strategy", "")).strip()
                        if (
                            not profile_id
                            or len(profile_id) > 128
                            or type(expected_version) is not int
                            or expected_version < 0
                            or type(enabled) is not bool
                        ):
                            raise ValueError("企业调研策略参数无效")
                        stored = owner.repository.save_company_research_policy(
                            profile_id=profile_id,
                            expected_version=expected_version,
                            enabled=enabled,
                            strategy=strategy,
                        )
                        if stored is None:
                            self._json(
                                {"error": "company_research_policy_conflict"},
                                HTTPStatus.CONFLICT,
                            )
                            return
                        self._json({"data": stored.to_public_dict()})
                        return
                    if (
                        len(segments) == 4
                        and segments[:2] == ["api", "jobs"]
                        and segments[3] == "company-research-execute"
                    ):
                        payload = self._bounded_json_object(maximum_bytes=8_000)
                        self._reject_unknown_fields(
                            payload,
                            {"phase", "maximumResults"},
                        )
                        opportunity_id = unquote(segments[2]).strip()
                        phase = str(payload.get("phase", "")).strip()
                        maximum_results = payload.get("maximumResults", 5)
                        if (
                            not opportunity_id
                            or len(opportunity_id) > 128
                            or owner.repository.get_opportunity(opportunity_id) is None
                        ):
                            self._json(
                                {"error": "opportunity_not_found"},
                                HTTPStatus.NOT_FOUND,
                            )
                            return
                        if (
                            phase not in {"initial", "deep"}
                            or type(maximum_results) is not int
                            or not 1 <= maximum_results <= 10
                        ):
                            raise ValueError("企业调研执行参数无效")
                        provider = create_company_search_provider()
                        try:
                            result = CompanyResearchExecutionService(
                                owner.repository,
                                provider,
                            ).execute_for(
                                opportunity_id,
                                phase=phase,
                                maximum_results=maximum_results,
                            )
                        finally:
                            provider.close()
                        self._json({"data": result})
                        return
                    if segments == [
                        "api",
                        "requirements",
                        "intelligence",
                        "market-workspace",
                    ]:
                        payload = self._bounded_json_object()
                        self._reject_unknown_fields(payload, {"limit"})
                        limit = payload.get("limit", 100)
                        if type(limit) is not int or not 1 <= limit <= 200:
                            raise ValueError(
                                "limit must be an integer between 1 and 200"
                            )
                        workspace = (
                            owner.requirement_intelligence_service.market_snapshot(
                                profile_id="primary",
                                limit=limit,
                            )
                        )
                        self._json(
                            {
                                "data": owner._requirement_intelligence_web_payload(
                                    workspace
                                )
                            }
                        )
                        return
                    if (
                        len(segments) == 4
                        and segments[:2] == ["api", "jobs"]
                        and segments[3] == "decision-workspace"
                    ):
                        payload = self._require_json()
                        if payload is None:
                            return
                        self._reject_unknown_fields(payload, set())
                        opportunity_id = unquote(segments[2]).strip()
                        if (
                            not opportunity_id
                            or len(opportunity_id) > 128
                            or any(
                                character in opportunity_id
                                for character in "\r\n"
                            )
                        ):
                            raise ValueError(
                                "opportunityId must be a bounded string"
                            )
                        if owner.repository.get_opportunity(opportunity_id) is None:
                            self._json(
                                {"error": "opportunity_not_found"},
                                HTTPStatus.NOT_FOUND,
                            )
                            return
                        workspace = (
                            owner.opportunity_decision_dossier_service.build(
                                opportunity_id,
                                include_private_preferences=True,
                            )
                        )
                        self._json({"data": workspace})
                        return
                    if segments == [
                        "api",
                        "profile",
                        "location_anchors",
                    ]:
                        payload = self._require_json()
                        if payload is None:
                            return
                        self._save_location_anchor(
                            payload,
                            anchor_id=(
                                "location_anchor_" + secrets.token_hex(16)
                            ),
                            expected_version=None,
                        )
                        return
                    if segments == [
                        "api",
                        "profile",
                        "preferred_regions",
                    ]:
                        payload = self._require_json()
                        if payload is None:
                            return
                        self._save_preferred_region(
                            payload,
                            region_id=(
                                "preferred_region_" + secrets.token_hex(16)
                            ),
                            expected_version=None,
                        )
                        return
                    if segments == [
                        "api",
                        "profile",
                        "location_storage_authorizations",
                    ]:
                        payload = self._require_json()
                        if payload is None:
                            return
                        self._reject_unknown_fields(
                            payload,
                            {"maxPrecision", "purpose"},
                        )
                        purpose = payload.get("purpose", "")
                        max_precision = payload.get("maxPrecision")
                        if (
                            not isinstance(purpose, str)
                            or len(purpose) > 500
                            or any(value in purpose for value in "\r\n")
                        ):
                            raise ValueError("purpose must be a bounded string")
                        if not isinstance(max_precision, str):
                            raise ValueError("maxPrecision must be a string")
                        owner.candidate_location_service.grant_location_storage_authorization(
                            profile_id="primary",
                            max_precision=max_precision,
                            purpose="candidate_location_storage",
                            confirmed=True,
                        )
                        self._json({"data": self._location_snapshot()})
                        return
                    if (
                        len(segments) == 5
                        and segments[:3]
                        == [
                            "api",
                            "profile",
                            "location_storage_authorizations",
                        ]
                        and segments[4] == "revoke"
                    ):
                        payload = self._require_json()
                        if payload is None:
                            return
                        self._reject_unknown_fields(
                            payload,
                            {"purgePrivateValues"},
                        )
                        if payload.get("purgePrivateValues") is not True:
                            raise PermissionError(
                                "revocation requires private-value purge confirmation"
                            )
                        owner.candidate_location_service.revoke_location_storage_authorization(
                            unquote(segments[3])
                        )
                        self._json({"data": self._location_snapshot()})
                        return
                    if segments == [
                        "api",
                        "profile",
                        "route_authorizations",
                    ]:
                        payload = self._require_json()
                        if payload is None:
                            return
                        self._reject_unknown_fields(
                            payload,
                            {
                                "providerName",
                                "maxPrecision",
                                "purpose",
                                "singleUse",
                            },
                        )
                        provider = owner.route_provider
                        if provider is None:
                            raise RuntimeError("route provider is unavailable")
                        if payload.get("providerName") != provider.name:
                            raise PermissionError(
                                "route authorization provider is unavailable"
                            )
                        if payload.get("singleUse") is not True:
                            raise PermissionError(
                                "browser route authorization must be single-use"
                            )
                        if not isinstance(payload.get("maxPrecision"), str):
                            raise ValueError("maxPrecision must be a string")
                        max_precision = payload["maxPrecision"]
                        if (
                            max_precision not in LOCATION_PRECISION_RANK
                            or provider.max_precision not in LOCATION_PRECISION_RANK
                            or LOCATION_PRECISION_RANK[max_precision]
                            > LOCATION_PRECISION_RANK[provider.max_precision]
                        ):
                            raise PermissionError(
                                "route precision exceeds provider capability"
                            )
                        purpose = payload.get("purpose", "")
                        if (
                            not isinstance(purpose, str)
                            or len(purpose) > 500
                            or any(value in purpose for value in "\r\n")
                        ):
                            raise ValueError("purpose must be a bounded string")
                        owner.candidate_location_service.grant_route_authorization(
                            profile_id="primary",
                            provider_name=provider.name,
                            max_precision=max_precision,
                            purpose="commute_assessment",
                            single_use=True,
                            confirmed=True,
                        )
                        self._json({"data": self._location_snapshot()})
                        return
                    if (
                        len(segments) == 5
                        and segments[:3]
                        == ["api", "profile", "route_authorizations"]
                        and segments[4] == "revoke"
                    ):
                        payload = self._require_json()
                        if payload is None:
                            return
                        self._reject_unknown_fields(payload, set())
                        owner.candidate_location_service.revoke_route_authorization(
                            unquote(segments[3])
                        )
                        self._json({"data": self._location_snapshot()})
                        return
                    if (
                        len(segments) == 5
                        and segments[:3]
                        == ["api", "profile", "location_anchors"]
                        and segments[4] == "private"
                    ):
                        payload = self._require_json()
                        if payload is None:
                            return
                        self._reject_unknown_fields(
                            payload,
                            {
                                "expectedAnchorVersion",
                                "storageAuthorizationId",
                                "precision",
                                "addressText",
                                "stationText",
                                "landmarkText",
                                "coordinates",
                            },
                        )
                        expected_version = payload.get("expectedAnchorVersion")
                        authorization_id = payload.get(
                            "storageAuthorizationId"
                        )
                        if type(expected_version) is not int or expected_version < 1:
                            raise ValueError(
                                "expectedAnchorVersion must be a positive integer"
                            )
                        if (
                            not isinstance(authorization_id, str)
                            or not authorization_id.strip()
                            or len(authorization_id) > 160
                        ):
                            raise ValueError(
                                "storageAuthorizationId must be a bounded string"
                            )
                        private_payload = {
                            key: value
                            for key, value in payload.items()
                            if key
                            in {
                                "precision",
                                "addressText",
                                "stationText",
                                "landmarkText",
                                "coordinates",
                            }
                        }
                        owner.candidate_location_service.save_private_location(
                            unquote(segments[3]),
                            private_location=self._private_location(
                                private_payload
                            ),
                            storage_authorization_id=authorization_id,
                            expected_anchor_version=expected_version,
                        )
                        self._json({"data": self._location_snapshot()})
                        return
                    if (
                        len(segments) == 6
                        and segments[:3]
                        == ["api", "profile", "location_anchors"]
                        and segments[4:] == ["private", "purge"]
                    ):
                        payload = self._require_json()
                        if payload is None:
                            return
                        self._reject_unknown_fields(
                            payload,
                            {
                                "expectedAnchorVersion",
                                "storageAuthorizationId",
                            },
                        )
                        expected_version = payload.get("expectedAnchorVersion")
                        authorization_id = payload.get(
                            "storageAuthorizationId"
                        )
                        if type(expected_version) is not int or expected_version < 1:
                            raise ValueError(
                                "expectedAnchorVersion must be a positive integer"
                            )
                        if (
                            not isinstance(authorization_id, str)
                            or not authorization_id.strip()
                            or len(authorization_id) > 160
                        ):
                            raise ValueError(
                                "storageAuthorizationId must be a bounded string"
                            )
                        owner.candidate_location_service.purge_private_location(
                            unquote(segments[3]),
                            expected_anchor_version=expected_version,
                            storage_authorization_id=authorization_id,
                        )
                        self._json({"data": self._location_snapshot()})
                        return
                    if (
                        len(segments) == 4
                        and segments[:2] == ["api", "opportunities"]
                        and segments[3] == "commute_assessments"
                    ):
                        payload = self._require_json()
                        if payload is None:
                            return
                        self._reject_unknown_fields(
                            payload,
                            {
                                "transportMode",
                                "routeAuthorizationId",
                                "useSavedOrigin",
                                "anchorId",
                                "oneTimeOrigin",
                            },
                        )
                        use_saved_origin = payload.get(
                            "useSavedOrigin", False
                        )
                        anchor_id = payload.get("anchorId", "")
                        one_time_payload = payload.get("oneTimeOrigin")
                        if type(use_saved_origin) is not bool:
                            raise ValueError(
                                "useSavedOrigin must be a boolean"
                            )
                        if not isinstance(anchor_id, str) or len(anchor_id) > 128:
                            raise ValueError("anchorId must be a bounded string")
                        if use_saved_origin:
                            if not anchor_id.strip() or one_time_payload is not None:
                                raise ValueError(
                                    "saved origin requires anchorId and excludes oneTimeOrigin"
                                )
                        elif anchor_id.strip():
                            raise ValueError(
                                "anchorId requires useSavedOrigin=true"
                            )
                        one_time_origin = None
                        if one_time_payload is not None:
                            if not isinstance(one_time_payload, dict):
                                raise ValueError(
                                    "oneTimeOrigin must be an object"
                                )
                            one_time_origin = self._private_location(
                                one_time_payload
                            )
                        authorization_id = payload.get(
                            "routeAuthorizationId", ""
                        )
                        transport_mode = payload.get("transportMode")
                        if (
                            not isinstance(authorization_id, str)
                            or len(authorization_id) > 160
                        ):
                            raise ValueError(
                                "routeAuthorizationId must be a bounded string"
                            )
                        if not isinstance(transport_mode, str):
                            raise ValueError("transportMode must be a string")
                        assessment = owner.candidate_location_service.assess_commute(
                            profile_id="primary",
                            opportunity_id=unquote(segments[2]),
                            transport_mode=transport_mode,
                            anchor_id=(
                                anchor_id.strip() if use_saved_origin else ""
                            ),
                            one_time_origin=one_time_origin,
                            route_provider=owner.route_provider,
                            route_authorization_id=authorization_id,
                        )
                        self._json({"data": assessment})
                        return
                    if segments == ["api", "profile", "preference_presets"]:
                        payload = self._require_json()
                        if payload is None:
                            return
                        self._reject_unknown_fields(
                            payload,
                            {
                                "action",
                                "profileId",
                                "presetId",
                                "expectedVersion",
                                "name",
                                "preferences",
                            },
                        )
                        action = payload.get("action")
                        profile_id = payload.get("profileId", "primary")
                        if action not in {"create", "rename", "update", "delete"}:
                            raise ValueError("unsupported preference preset action")
                        if (
                            not isinstance(profile_id, str)
                            or not profile_id.strip()
                            or len(profile_id) > 128
                        ):
                            raise ValueError("profileId must be a non-empty string")
                        if action == "create":
                            name = payload.get("name")
                            preferences = payload.get("preferences")
                            if not isinstance(name, str) or not isinstance(preferences, dict):
                                raise ValueError("creating a preset requires name and preferences")
                            result = owner.candidate_preference_service.create_preset(
                                name=name,
                                preferences=preferences,
                                profile_id=profile_id,
                            )
                        else:
                            preset_id = payload.get("presetId")
                            expected_version = payload.get("expectedVersion")
                            if (
                                not isinstance(preset_id, str)
                                or not preset_id.strip()
                                or type(expected_version) is not int
                                or expected_version < 1
                            ):
                                raise ValueError("presetId and expectedVersion are required")
                            if action == "delete":
                                result = owner.candidate_preference_service.delete_preset(
                                    preset_id,
                                    expected_version=expected_version,
                                    profile_id=profile_id,
                                )
                            else:
                                name = payload.get("name") if action == "rename" else None
                                preferences = payload.get("preferences") if action == "update" else None
                                if action == "rename" and not isinstance(name, str):
                                    raise ValueError("renaming a preset requires name")
                                if action == "update" and not isinstance(preferences, dict):
                                    raise ValueError("updating a preset requires preferences")
                                result = owner.candidate_preference_service.update_preset(
                                    preset_id,
                                    expected_version=expected_version,
                                    name=name,
                                    preferences=preferences,
                                    profile_id=profile_id,
                                )
                        self._json({"data": result})
                        return
                    if segments == ["api", "profile", "preference_drafts"]:
                        payload = self._require_json()
                        if payload is None:
                            return
                        self._reject_unknown_fields(
                            payload,
                            {
                                "profileId",
                                "expectedPreferenceFingerprint",
                                "patch",
                                "source",
                                "undoPreviousVersion",
                            },
                        )
                        profile_id = payload.get("profileId", "primary")
                        expected_fingerprint = payload.get(
                            "expectedPreferenceFingerprint"
                        )
                        source = payload.get("source", "dashboard")
                        undo_previous = payload.get(
                            "undoPreviousVersion",
                            False,
                        )
                        patch = payload.get("patch")
                        if (
                            not isinstance(profile_id, str)
                            or not profile_id.strip()
                            or len(profile_id) > 128
                        ):
                            raise ValueError("profileId must be a non-empty string")
                        if not isinstance(expected_fingerprint, str):
                            raise ValueError(
                                "expectedPreferenceFingerprint must be a string"
                            )
                        if source not in {
                            "dashboard",
                            "strategy",
                            "ai_assistant",
                        }:
                            raise ValueError("unsupported browser preference source")
                        if type(undo_previous) is not bool:
                            raise ValueError(
                                "undoPreviousVersion must be a boolean"
                            )
                        if undo_previous == isinstance(patch, dict):
                            raise ValueError(
                                "provide exactly one of patch or undoPreviousVersion=true"
                            )
                        if patch is not None and not isinstance(patch, dict):
                            raise ValueError("patch must be a JSON object")
                        draft = owner.candidate_preference_service.create_draft(
                            expected_preference_fingerprint=expected_fingerprint,
                            patch=patch,
                            profile_id=profile_id,
                            actor=(
                                "other_ai"
                                if source == "ai_assistant"
                                else "user"
                            ),
                            source=source,
                            undo_previous_version=undo_previous,
                        )
                        self._json({"data": draft})
                        return
                    if (
                        len(segments) == 5
                        and segments[:3]
                        == ["api", "profile", "preference_drafts"]
                        and segments[4] == "apply"
                    ):
                        payload = self._require_json()
                        if payload is None:
                            return
                        self._reject_unknown_fields(
                            payload,
                            {
                                "profileId",
                                "expectedPreferenceFingerprint",
                                "confirmed",
                                "authorizationNote",
                            },
                        )
                        profile_id = payload.get("profileId", "primary")
                        expected_fingerprint = payload.get(
                            "expectedPreferenceFingerprint"
                        )
                        confirmed = payload.get("confirmed")
                        authorization_note = payload.get(
                            "authorizationNote",
                            "",
                        )
                        if (
                            not isinstance(profile_id, str)
                            or not profile_id.strip()
                            or len(profile_id) > 128
                        ):
                            raise ValueError("profileId must be a non-empty string")
                        if not isinstance(expected_fingerprint, str):
                            raise ValueError(
                                "expectedPreferenceFingerprint must be a string"
                            )
                        if confirmed is not True:
                            raise PermissionError(
                                "applying preference drafts requires explicit confirmation"
                            )
                        if (
                            not isinstance(authorization_note, str)
                            or len(authorization_note) > 1_000
                        ):
                            raise ValueError(
                                "authorizationNote must be a string up to 1000 characters"
                            )
                        draft_id = unquote(segments[3]).strip()
                        if draft_id == "undo_previous":
                            result = owner.candidate_preference_service.undo_previous(
                                expected_preference_fingerprint=expected_fingerprint,
                                profile_id=profile_id,
                                actor="user",
                                source="history_undo",
                                confirmed=True,
                                authorization_note=authorization_note,
                            )
                        else:
                            draft = owner.candidate_preference_service.get_draft(
                                draft_id
                            )
                            if draft["profileId"] != profile_id.strip():
                                raise CandidatePreferenceDraftNotFoundError(
                                    "preference draft does not belong to this profile"
                                )
                            proposal_source = str(draft["source"])
                            application_source = (
                                proposal_source
                                if proposal_source
                                in {"dashboard", "strategy", "ai_assistant"}
                                else "local_api"
                            )
                            result = owner.candidate_preference_service.apply_draft(
                                draft_id,
                                expected_preference_fingerprint=(
                                    expected_fingerprint
                                ),
                                actor="user",
                                source=application_source,
                                confirmed=True,
                                authorization_note=authorization_note,
                            )
                        self._json({"data": result})
                        return
                    if segments == [
                        "api",
                        "profile",
                        "preferences",
                        "reassess",
                    ]:
                        payload = self._require_json()
                        if payload is None:
                            return
                        self._reject_unknown_fields(payload, {"profileId"})
                        profile_id = payload.get("profileId", "primary")
                        if (
                            not isinstance(profile_id, str)
                            or not profile_id.strip()
                            or len(profile_id) > 128
                        ):
                            raise ValueError("profileId must be a non-empty string")
                        result = (
                            owner.candidate_preference_service.retry_reassessment(
                                profile_id=profile_id,
                                actor="user",
                                source="local_api",
                            )
                        )
                        self._json({"data": result})
                        return
                    if segments == ["api", "documents", "import"]:
                        raw_length = self.headers.get("Content-Length", "")
                        try:
                            content_length = int(raw_length)
                        except ValueError as exc:
                            raise ValueError("Content-Length must be an integer") from exc
                        if content_length < 1:
                            raise ValueError("candidate document cannot be empty")
                        if content_length > MAX_DOCUMENT_BYTES:
                            self._drain_available_request_bytes(
                                min(content_length, MAX_DOCUMENT_BYTES + 1)
                            )
                            self._json(
                                {"error": "candidate_document_too_large"},
                                HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                            )
                            return
                        encoded_name = (
                            self.headers.get("X-File-Name", "").strip()
                            or self.headers.get("X-Filename", "").strip()
                        )
                        content = self.rfile.read(content_length)
                        if len(content) != content_length:
                            raise ValueError("candidate document upload was incomplete")
                        result = owner._import_candidate_document(
                            encoded_name=encoded_name,
                            content=content,
                        )
                        self._json(
                            {
                                "created": result.created,
                                "document": owner.projection.document_payload(
                                    result.document
                                ),
                                "workspace": owner.projection.snapshot(),
                            }
                        )
                        return
                    if segments == ["api", "application-profile", "import"]:
                        raw_length = self.headers.get("Content-Length", "")
                        try:
                            content_length = int(raw_length)
                        except ValueError as exc:
                            raise ValueError("Content-Length must be an integer") from exc
                        if content_length < 1:
                            raise ValueError("网申资料文件不能为空")
                        if content_length > MAX_PROFILE_DOCUMENT_BYTES:
                            self._drain_available_request_bytes(
                                min(content_length, MAX_PROFILE_DOCUMENT_BYTES + 1)
                            )
                            self._json(
                                {"error": "application_profile_document_too_large"},
                                HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                            )
                            return
                        encoded_name = (
                            self.headers.get("X-File-Name", "").strip()
                            or self.headers.get("X-Filename", "").strip()
                        )
                        content = self.rfile.read(content_length)
                        if len(content) != content_length:
                            raise ValueError("网申资料上传不完整")
                        source = owner._persist_candidate_source(
                            encoded_name=encoded_name,
                            content=content,
                            supported_suffixes=PROFILE_DOCUMENT_SUFFIXES,
                        )
                        workspace = (
                            owner.candidate_application_profile.create_import_draft(
                                source
                            )
                        )
                        self._json({"data": workspace}, HTTPStatus.CREATED)
                        return
                    if (
                        len(segments) == 5
                        and segments[:3] == ["api", "application-profile", "imports"]
                        and segments[4] == "apply"
                    ):
                        payload = self._bounded_json_object(maximum_bytes=2_048)
                        self._reject_unknown_fields(payload, {"confirmed"})
                        workspace = owner.candidate_application_profile.apply_import(
                            unquote(segments[3]),
                            confirmed=payload.get("confirmed") is True,
                        )
                        self._json({"data": workspace})
                        return
                    if segments == ["api", "application-profile", "mapping-preview"]:
                        payload = self._bounded_json_object(maximum_bytes=120_000)
                        self._reject_unknown_fields(payload, {"formFields"})
                        form_fields = payload.get("formFields")
                        if not isinstance(form_fields, list):
                            raise ValueError("formFields must be an array")
                        result = owner.candidate_application_profile.mapping_preview(
                            form_fields
                        )
                        self._json({"data": result})
                        return
                    if segments == [
                        "api",
                        "application-profile",
                        "extension-export-local",
                    ]:
                        payload = self._bounded_json_object(maximum_bytes=2_048)
                        self._reject_unknown_fields(payload, {"confirmed"})
                        if payload.get("confirmed") is not True:
                            raise PermissionError(
                                "生成本机网申助手资料前必须由本人确认"
                            )
                        result = (
                            owner.candidate_application_profile.write_extension_export()
                        )
                        self._json({"data": result}, HTTPStatus.CREATED)
                        return
                    if segments == [
                        "api",
                        "application-profile",
                        "openjobautofill-export-local",
                    ]:
                        payload = self._bounded_json_object(maximum_bytes=2_048)
                        self._reject_unknown_fields(payload, {"confirmed"})
                        if payload.get("confirmed") is not True:
                            raise PermissionError(
                                "生成开源网申助手资料前必须由本人确认"
                            )
                        result = (
                            owner.candidate_application_profile.write_openjobautofill_export()
                        )
                        self._json({"data": result}, HTTPStatus.CREATED)
                        return
                    if segments == [
                        "api",
                        "documents",
                        "retention-policy",
                    ]:
                        payload = self._bounded_json_object(
                            maximum_bytes=2_048
                        )
                        self._reject_unknown_fields(
                            payload,
                            {
                                "expectedVersion",
                                "removedDocumentRetentionDays",
                                "backupRetentionDays",
                                "minimalAuditRetentionDays",
                                "impactReportTtlDays",
                            },
                        )
                        expected_version = self._expected_version(payload)
                        required_days = {
                            "removedDocumentRetentionDays": (
                                "removed_document_retention_days"
                            ),
                            "backupRetentionDays": "backup_retention_days",
                            "minimalAuditRetentionDays": (
                                "minimal_audit_retention_days"
                            ),
                            "impactReportTtlDays": "impact_report_ttl_days",
                        }
                        values: dict[str, int] = {}
                        for public_name, model_name in required_days.items():
                            raw_value = payload.get(public_name)
                            if type(raw_value) is not int:
                                raise ValueError(
                                    f"{public_name} must be an integer"
                                )
                            values[model_name] = raw_value
                        policy = DocumentRetentionPolicy(
                            version=expected_version + 1,
                            actor="user",
                            **values,
                        )
                        saved_policy = (
                            owner.source_document_lifecycle.repository.save_policy(
                                policy,
                                expected_version=expected_version,
                            )
                        )
                        self._json(
                            {
                                "data": saved_policy.to_public_dict(),
                                "workspace": owner.projection.snapshot(),
                                "documentWorkspace": (
                                    owner._candidate_document_lifecycle_workspace()
                                ),
                            }
                        )
                        return
                    if (
                        len(segments) == 4
                        and segments[:2] == ["api", "documents"]
                        and segments[3]
                        in {"remove", "restore", "purge-preview", "analyze"}
                    ):
                        payload = self._bounded_json_object(
                            maximum_bytes=4_096
                        )
                        action = segments[3]
                        allowed_fields = (
                            {"expectedVersion", "forceRefresh"}
                            if action == "analyze"
                            else {"expectedVersion"}
                        )
                        self._reject_unknown_fields(payload, allowed_fields)
                        expected_version = self._expected_version(payload)
                        document_id = unquote(segments[2]).strip()
                        document = owner._candidate_document(
                            document_id,
                            include_inactive=True,
                        )
                        if document is None:
                            self._json(
                                {"error": "candidate_document_not_found"},
                                HTTPStatus.NOT_FOUND,
                            )
                            return
                        state = (
                            owner.source_document_lifecycle.repository.get_state(
                                document_id
                            )
                        )
                        if state is None:
                            self._json(
                                {"error": "candidate_document_not_found"},
                                HTTPStatus.NOT_FOUND,
                            )
                            return
                        if action == "remove":
                            lifecycle_result = (
                                owner.source_document_lifecycle.remove(
                                    document_id,
                                    expected_version=expected_version,
                                    actor="user",
                                )
                            )
                            self._json(
                                {
                                    "data": lifecycle_result,
                                    "workspace": owner.projection.snapshot(),
                                    "documentWorkspace": (
                                        owner._candidate_document_lifecycle_workspace()
                                    ),
                                }
                            )
                            return
                        if action == "restore":
                            lifecycle_result = (
                                owner.source_document_lifecycle.restore(
                                    document_id,
                                    expected_version=expected_version,
                                    actor="user",
                                )
                            )
                            self._json(
                                {
                                    "data": lifecycle_result,
                                    "workspace": owner.projection.snapshot(),
                                    "documentWorkspace": (
                                        owner._candidate_document_lifecycle_workspace()
                                    ),
                                }
                            )
                            return
                        if action == "purge-preview":
                            report = (
                                owner.source_document_lifecycle.preview_purge(
                                    document_id,
                                    expected_version=expected_version,
                                    actor="user",
                                    persist=True,
                                )
                            )
                            self._json(
                                {
                                    "data": report,
                                    "workspace": owner.projection.snapshot(),
                                    "documentWorkspace": (
                                        owner._candidate_document_lifecycle_workspace()
                                    ),
                                }
                            )
                            return

                        force_refresh = payload.get("forceRefresh", False)
                        if type(force_refresh) is not bool:
                            raise ValueError("forceRefresh must be a boolean")
                        if state.version != expected_version:
                            raise RuntimeError(
                                "document lifecycle changed; reload and retry"
                            )
                        if state.status != "active":
                            raise RuntimeError(
                                "only an active document can be analyzed"
                            )
                        if not document.codex_access_granted:
                            raise PermissionError(
                                "grant Codex access before analyzing the document"
                            )
                        orchestrator = owner.document_analysis_orchestrator
                        if orchestrator is None:
                            raise RuntimeError(
                                "candidate document analysis is not configured"
                            )
                        analysis_result = orchestrator.analyze(
                            document_id,
                            "candidate",
                            force_refresh=force_refresh,
                        )
                        cache_hit = bool(analysis_result.get("cacheHit", False))
                        self._json(
                            {
                                "data": {
                                    "analysisProjection": (
                                        owner.source_document_lifecycle.analysis_projection(
                                            document_id,
                                            cache_hit=cache_hit,
                                        )
                                    ),
                                    "cacheHit": cache_hit,
                                    "modelCallPerformed": bool(
                                        analysis_result.get(
                                            "modelCallPerformed",
                                            not cache_hit,
                                        )
                                    ),
                                    "externalCallsPerformed": bool(
                                        analysis_result.get(
                                            "modelCallPerformed",
                                            not cache_hit,
                                        )
                                    ),
                                },
                                "workspace": owner.projection.snapshot(),
                                "documentWorkspace": (
                                    owner._candidate_document_lifecycle_workspace()
                                ),
                            }
                        )
                        return
                    if (
                        len(segments) == 5
                        and segments[:3]
                        == ["api", "documents", "purge-reports"]
                        and segments[4] in {"cancel", "execute"}
                    ):
                        payload = self._bounded_json_object(
                            maximum_bytes=32_768
                        )
                        action = segments[4]
                        allowed_fields = (
                            {"expectedLifecycleVersion"}
                            if action == "cancel"
                            else {
                                "expectedLifecycleVersion",
                                "confirmedFactAction",
                                "artifactActions",
                            }
                        )
                        self._reject_unknown_fields(payload, allowed_fields)
                        expected_lifecycle_version = payload.get(
                            "expectedLifecycleVersion"
                        )
                        if (
                            type(expected_lifecycle_version) is not int
                            or expected_lifecycle_version < 1
                        ):
                            raise ValueError(
                                "expectedLifecycleVersion must be a positive integer"
                            )
                        report_id = unquote(segments[3]).strip()
                        if not owner._candidate_purge_report_is_available(
                            report_id,
                            allow_executed_tombstone=action == "execute",
                        ):
                            self._json(
                                {"error": "candidate_purge_report_not_found"},
                                HTTPStatus.NOT_FOUND,
                            )
                            return
                        if action == "cancel":
                            lifecycle_result = (
                                owner.source_document_lifecycle.cancel_purge(
                                    report_id,
                                    expected_lifecycle_version=(
                                        expected_lifecycle_version
                                    ),
                                    actor="user",
                                )
                            )
                        else:
                            confirmed_fact_action = payload.get(
                                "confirmedFactAction"
                            )
                            artifact_actions = payload.get("artifactActions")
                            if not isinstance(confirmed_fact_action, str):
                                raise ValueError(
                                    "confirmedFactAction must be a string"
                                )
                            if not isinstance(artifact_actions, dict) or not all(
                                isinstance(key, str)
                                and isinstance(value, str)
                                for key, value in artifact_actions.items()
                            ):
                                raise ValueError(
                                    "artifactActions must map strings to strings"
                                )
                            lifecycle_result = (
                                owner.source_document_lifecycle.purge(
                                    report_id,
                                    expected_lifecycle_version=(
                                        expected_lifecycle_version
                                    ),
                                    confirmed_fact_action=(
                                        confirmed_fact_action
                                    ),
                                    artifact_actions=artifact_actions,
                                    actor="user",
                                )
                            )
                        self._json(
                            {
                                "data": lifecycle_result,
                                "workspace": owner.projection.snapshot(),
                                "documentWorkspace": (
                                    owner._candidate_document_lifecycle_workspace()
                                ),
                            }
                        )
                        return
                    if (
                        len(segments) == 4
                        and segments[:2] == ["api", "documents"]
                        and segments[3] == "access"
                    ):
                        payload = self._require_json()
                        if payload is None:
                            return
                        self._reject_unknown_fields(payload, {"granted"})
                        granted = payload.get("granted")
                        if type(granted) is not bool:
                            raise ValueError("granted must be a boolean")
                        document_id = unquote(segments[2])
                        if owner._candidate_document(document_id) is None:
                            self._json(
                                {"error": "candidate_document_not_found"},
                                HTTPStatus.NOT_FOUND,
                            )
                            return
                        document = owner.source_document_repository.set_codex_access(
                            document_id,
                            granted,
                            actor="user",
                        )
                        self._json(
                            {
                                "document": owner.projection.document_payload(document),
                                "workspace": owner.projection.snapshot(),
                            }
                        )
                        return
                    if (
                        len(segments) == 4
                        and segments[:2] == ["api", "evidence"]
                        and segments[3] in {"draft", "confirm", "reject"}
                    ):
                        payload = self._require_json()
                        if payload is None:
                            return
                        evidence_id = unquote(segments[2])
                        current_evidence = owner._candidate_evidence(evidence_id)
                        if current_evidence is None:
                            self._json(
                                {"error": "candidate_evidence_not_found"},
                                HTTPStatus.NOT_FOUND,
                            )
                            return
                        expected_version = self._expected_version(payload)
                        action = segments[3]
                        if action == "confirm":
                            evidence = owner.candidate_evidence_service.confirm(
                                evidence_id,
                                expected_version=expected_version,
                                actor="user",
                            )
                        elif action == "reject":
                            reason = payload.get("reason")
                            if not isinstance(reason, str):
                                raise ValueError("reason must be a string")
                            evidence = owner.candidate_evidence_service.reject(
                                evidence_id,
                                expected_version=expected_version,
                                reason=reason,
                                actor="user",
                            )
                        else:
                            raw_record = payload.get("record", payload)
                            if not isinstance(raw_record, dict):
                                raise ValueError("record must be a JSON object")

                            def optional_value(
                                snake_name: str,
                                camel_name: str,
                            ) -> object | None:
                                if snake_name in raw_record:
                                    return raw_record[snake_name]
                                if camel_name in raw_record:
                                    return raw_record[camel_name]
                                return None

                            string_fields = {
                                "evidence_type": "evidenceType",
                                "title": "title",
                                "objective": "objective",
                                "retrospective": "retrospective",
                                "supersedes_evidence_id": "supersedesEvidenceId",
                            }
                            list_fields = {
                                "responsibilities": "responsibilities",
                                "technical_stack": "technicalStack",
                                "challenges": "challenges",
                                "actions": "actions",
                                "verifiable_results": "verifiableResults",
                                "source_references": "sourceReferences",
                            }
                            current_record = current_evidence.get("record")
                            current_record = (
                                current_record
                                if isinstance(current_record, dict)
                                else {}
                            )
                            update_arguments: dict[str, object] = {}
                            for service_name, public_name in string_fields.items():
                                value = optional_value(service_name, public_name)
                                if value is None:
                                    continue
                                if not isinstance(value, str):
                                    raise ValueError(
                                        f"{public_name} must be a string"
                                    )
                                update_arguments[service_name] = value
                            for service_name, public_name in list_fields.items():
                                value = optional_value(service_name, public_name)
                                if value is None:
                                    continue
                                if not isinstance(value, list) or any(
                                    not isinstance(item, str) for item in value
                                ):
                                    raise ValueError(
                                        f"{public_name} must be a string list"
                                    )
                                if service_name == "source_references":
                                    existing_references = current_record.get(
                                        "source_references",
                                        [],
                                    )
                                    if not isinstance(existing_references, list):
                                        existing_references = []
                                    restored_references: list[str] = []
                                    for index, item in enumerate(value):
                                        if (
                                            item
                                            == owner.projection.HIDDEN_LOCAL_REFERENCE
                                        ):
                                            if (
                                                index >= len(existing_references)
                                                or not isinstance(
                                                    existing_references[index],
                                                    str,
                                                )
                                                or owner.projection
                                                ._browser_safe_source_reference(
                                                    existing_references[index]
                                                )
                                                != owner.projection
                                                .HIDDEN_LOCAL_REFERENCE
                                            ):
                                                raise ValueError(
                                                    "hidden source reference "
                                                    "cannot be restored"
                                                )
                                            restored_references.append(
                                                existing_references[index]
                                            )
                                        else:
                                            restored_references.append(item)
                                    value = restored_references
                                update_arguments[service_name] = value
                            if "claims" in payload:
                                claims = payload["claims"]
                                if not isinstance(claims, list) or any(
                                    not isinstance(item, dict) for item in claims
                                ):
                                    raise ValueError(
                                        "claims must be a list of JSON objects"
                                    )
                                current_claims = current_evidence.get("claims")
                                current_claims_by_id = {
                                    str(item.get("claim_id", "")).strip(): item
                                    for item in (
                                        current_claims
                                        if isinstance(current_claims, list)
                                        else []
                                    )
                                    if isinstance(item, dict)
                                    and str(item.get("claim_id", "")).strip()
                                }
                                restored_claims: list[dict[str, object]] = []
                                for incoming_claim in claims:
                                    restored_claim = dict(incoming_claim)
                                    source_key = (
                                        "source_reference"
                                        if "source_reference" in restored_claim
                                        else "sourceRef"
                                    )
                                    if (
                                        restored_claim.get(source_key)
                                        == owner.projection.HIDDEN_LOCAL_REFERENCE
                                    ):
                                        claim_id = str(
                                            restored_claim.get(
                                                "claim_id",
                                                restored_claim.get("claimId", ""),
                                            )
                                        ).strip()
                                        existing_claim = current_claims_by_id.get(
                                            claim_id
                                        )
                                        existing_reference = (
                                            existing_claim.get(
                                                "source_reference",
                                                "",
                                            )
                                            if existing_claim is not None
                                            else ""
                                        )
                                        if not isinstance(
                                            existing_reference,
                                            str,
                                        ) or (
                                            owner.projection
                                            ._browser_safe_source_reference(
                                                existing_reference
                                            )
                                            != owner.projection
                                            .HIDDEN_LOCAL_REFERENCE
                                        ):
                                            raise ValueError(
                                                "hidden claim source reference "
                                                "cannot be restored"
                                            )
                                        restored_claim[source_key] = (
                                            existing_reference
                                        )
                                    restored_claims.append(restored_claim)
                                update_arguments["claims"] = restored_claims
                            evidence = owner.candidate_evidence_service.update(
                                evidence_id,
                                expected_version=expected_version,
                                **update_arguments,
                            )
                        self._json(
                            {
                                "evidence": owner.projection.evidence_payload(
                                    evidence
                                ),
                                "workspace": owner.projection.snapshot(),
                            }
                        )
                        return
                    if (
                        len(segments) == 5
                        and segments[:3] == ["api", "learning", "plans"]
                        and segments[4] in {"activate", "complete"}
                    ):
                        payload = self._require_json()
                        if payload is None:
                            return
                        plan_id = unquote(segments[3])
                        if owner._candidate_learning_plan(plan_id) is None:
                            self._json(
                                {"error": "learning_plan_not_found"},
                                HTTPStatus.NOT_FOUND,
                            )
                            return
                        expected_version = self._expected_version(payload)
                        if segments[4] == "activate":
                            plan = owner.learning_plan_service.activate_plan(
                                plan_id,
                                expected_revision=expected_version,
                                actor="user",
                            )
                        else:
                            plan = owner.learning_plan_service.complete_plan(
                                plan_id,
                                expected_revision=expected_version,
                                actor="user",
                            )
                        self._json(
                            {
                                "plan": plan,
                                "workspace": owner.projection.snapshot(),
                            }
                        )
                        return
                    if (
                        len(segments) == 5
                        and segments[:3] == ["api", "learning", "tasks"]
                        and segments[4] == "complete"
                    ):
                        payload = self._require_json()
                        if payload is None:
                            return
                        task_id = unquote(segments[3])
                        if owner._candidate_learning_task(task_id) is None:
                            self._json(
                                {"error": "learning_task_not_found"},
                                HTTPStatus.NOT_FOUND,
                            )
                            return
                        task = owner.learning_plan_service.complete_task(
                            task_id,
                            expected_revision=self._expected_version(payload),
                            actor="user",
                        )
                        self._json(
                            {
                                "task": task,
                                "workspace": owner.projection.snapshot(),
                            }
                        )
                        return
                    if segments == ["api", "profile", "preferences"]:
                        payload = self._request_json()
                        self._reject_unknown_fields(
                            payload,
                            {
                                "expectedPreferenceFingerprint",
                                "expectedProfileFingerprint",
                                "preferences",
                            },
                        )
                        expected_fingerprint = str(
                            payload.get("expectedPreferenceFingerprint")
                            or payload.get("expectedProfileFingerprint", "")
                        ).strip()
                        preference_patch = payload.get("preferences")
                        if not isinstance(preference_patch, dict):
                            self._json(
                                {"error": "preferences_required"},
                                HTTPStatus.BAD_REQUEST,
                            )
                            return
                        draft = owner.candidate_preference_service.create_draft(
                            expected_preference_fingerprint=expected_fingerprint,
                            patch=preference_patch,
                            profile_id="primary",
                            actor="user",
                            source="legacy_profile_cas",
                        )
                        applied = owner.candidate_preference_service.apply_draft(
                            str(draft["draftId"]),
                            expected_preference_fingerprint=expected_fingerprint,
                            actor="user",
                            source="legacy_profile_cas",
                            confirmed=True,
                            authorization_note=(
                                "Legacy local preference editor confirmation."
                            ),
                        )
                        self._json(
                            {
                                "saved": True,
                                "assessmentRefresh": applied[
                                    "assessmentRefresh"
                                ],
                                "reassessmentPending": applied[
                                    "reassessmentPending"
                                ],
                                "audit": applied["audit"],
                                "workspace": owner.projection.snapshot(),
                            }
                        )
                        return
                    if segments == ["api", "requirements", "sync"]:
                        self._json(
                            {
                                "result": owner.requirement_service.sync_all(),
                                "workspace": owner.projection.snapshot(),
                            }
                        )
                        return
                    resume_ai_generate = (
                        len(segments) == 5
                        and segments[0] == "api"
                        and segments[1] == "resumes"
                        and segments[3:] == ["ai-proposals", "generate"]
                    )
                    resume_ai_decision = (
                        len(segments) == 6
                        and segments[:2]
                        == ["api", "resume-ai-proposals"]
                        and segments[3] == "blocks"
                        and segments[5] == "decision"
                    )
                    resume_ai_action = (
                        len(segments) == 4
                        and segments[:2]
                        == ["api", "resume-ai-proposals"]
                        and segments[3] in {"prepare", "apply"}
                    )
                    if (
                        resume_ai_generate
                        or resume_ai_decision
                        or resume_ai_action
                    ):
                        service = owner.resume_ai_proposal_review
                        if service is None:
                            try:
                                self._bounded_json_object(
                                    maximum_bytes=4_096
                                )
                            except ValueError:
                                self._json(
                                    {
                                        "error": {
                                            "code": "invalid_resume_ai_request",
                                            "message": "AI 简历提案请求参数无效。",
                                            "details": {
                                                "externalWritePerformed": False
                                            },
                                        }
                                    },
                                    HTTPStatus.BAD_REQUEST,
                                )
                                return
                            self._json(
                                {
                                    "error": {
                                        "code": "resume_ai_unavailable",
                                        "message": (
                                            "尚未配置 AI 简历提案模型；"
                                            "不会使用演示数据代替。"
                                        ),
                                        "details": {
                                            "demoFallback": False,
                                            "externalWritePerformed": False,
                                        },
                                    }
                                },
                                HTTPStatus.SERVICE_UNAVAILABLE,
                            )
                            return
                        service_called = False
                        try:
                            if urlparse(self.path).query:
                                raise ValueError(
                                    "AI resume proposal routes accept no query fields"
                                )
                            if resume_ai_generate:
                                revision_id = self._resume_identifier(
                                    segments[2],
                                    field_name="revisionId",
                                )
                                resolved = owner._candidate_resume_revision(
                                    revision_id
                                )
                                if resolved is None:
                                    self._json(
                                        {
                                            "error": {
                                                "code": "resume_revision_not_found",
                                                "message": "未找到可访问的简历修订。",
                                            }
                                        },
                                        HTTPStatus.NOT_FOUND,
                                    )
                                    return
                                document, revision = resolved
                                payload = self._bounded_json_object(
                                    maximum_bytes=4_096
                                )
                                self._reject_contribution_unknown_fields(
                                    payload,
                                    {
                                        "expectedHeadRevisionId",
                                        "expectedContentHash",
                                        "expectedCandidateFactsFingerprint",
                                        "focus",
                                    },
                                )
                                expected_head_value = payload.get(
                                    "expectedHeadRevisionId"
                                )
                                if not isinstance(expected_head_value, str):
                                    raise ValueError(
                                        "expectedHeadRevisionId must be a string"
                                    )
                                expected_head = self._resume_identifier(
                                    expected_head_value,
                                    field_name="expectedHeadRevisionId",
                                )
                                expected_content_hash = (
                                    self._resume_required_sha256(
                                        payload,
                                        "expectedContentHash",
                                    )
                                )
                                expected_facts_fingerprint = (
                                    self._resume_required_sha256(
                                        payload,
                                        "expectedCandidateFactsFingerprint",
                                    )
                                )
                                focus = self._contribution_text(
                                    payload,
                                    "focus",
                                    maximum_length=1_000,
                                    allow_empty=True,
                                )
                                if (
                                    revision.revision_id != expected_head
                                    or document.head_revision_id
                                    != expected_head
                                    or revision.content_hash
                                    != expected_content_hash
                                    or revision.candidate_facts_fingerprint
                                    != expected_facts_fingerprint
                                ):
                                    raise ResumeProductConflictError(
                                        "AI resume proposal base revision",
                                        expected_head,
                                        document.head_revision_id,
                                    )
                                try:
                                    selected_reasoner = (
                                        service.proposal_service.reasoner.selected_reasoner()
                                    )
                                except (AttributeError, ValueError) as exc:
                                    raise RuntimeError(
                                        "AI resume proposal reasoner is not configured"
                                    ) from exc
                                if (
                                    not isinstance(selected_reasoner, dict)
                                    or str(
                                        selected_reasoner.get("provider", "")
                                    ).strip().casefold()
                                    not in {"deepseek", "zhipu", "codex"}
                                    or not str(
                                        selected_reasoner.get("model", "")
                                    ).strip()
                                ):
                                    raise RuntimeError(
                                        "AI resume proposal reasoner is not configured"
                                    )
                                service_called = True
                                proposal = service.create_proposal(
                                    revision.revision_id,
                                    focus=focus,
                                )
                                workspace = (
                                    owner._candidate_resume_ai_proposal_workspace(
                                        proposal.proposal_id
                                    )
                                )
                                if workspace is None:
                                    raise ResumeProductStateError(
                                        "created AI resume proposal is unavailable"
                                    )
                                self._json(
                                    {
                                        "data": owner._candidate_resume_web_payload(
                                            workspace
                                        )
                                    },
                                    HTTPStatus.CREATED,
                                )
                                return

                            proposal_id = self._resume_identifier(
                                segments[2],
                                field_name="proposalId",
                            )
                            before_workspace = (
                                owner._candidate_resume_ai_proposal_workspace(
                                    proposal_id
                                )
                            )
                            if before_workspace is None:
                                self._json(
                                    {
                                        "error": {
                                            "code": "resume_ai_proposal_not_found",
                                            "message": "未找到可访问的 AI 简历提案。",
                                        }
                                    },
                                    HTTPStatus.NOT_FOUND,
                                )
                                return
                            payload = self._bounded_json_object(
                                maximum_bytes=4_096
                            )
                            if resume_ai_decision:
                                self._reject_contribution_unknown_fields(
                                    payload,
                                    {
                                        "decision",
                                        "expectedProposalRevision",
                                        "expectedBlockRevision",
                                        "note",
                                    },
                                )
                                block_id = self._resume_identifier(
                                    segments[4],
                                    field_name="blockId",
                                )
                                decision = payload.get("decision")
                                if decision not in {"accepted", "rejected"}:
                                    raise ValueError(
                                        "decision must be accepted or rejected"
                                    )
                                expected_proposal_revision = payload.get(
                                    "expectedProposalRevision"
                                )
                                expected_block_revision = payload.get(
                                    "expectedBlockRevision"
                                )
                                if (
                                    type(expected_proposal_revision) is not int
                                    or expected_proposal_revision < 1
                                    or type(expected_block_revision) is not int
                                    or expected_block_revision < 1
                                ):
                                    raise ValueError(
                                        "expected revisions must be positive integers"
                                    )
                                note = self._contribution_text(
                                    payload,
                                    "note",
                                    maximum_length=2_000,
                                    allow_empty=True,
                                )
                                service_called = True
                                service.decide_block(
                                    proposal_id,
                                    block_id,
                                    decision=decision,
                                    expected_proposal_revision=(
                                        expected_proposal_revision
                                    ),
                                    expected_block_revision=(
                                        expected_block_revision
                                    ),
                                    note=note,
                                )
                                workspace = (
                                    owner._candidate_resume_ai_proposal_workspace(
                                        proposal_id
                                    )
                                )
                                if workspace is None:
                                    raise ResumeProductStateError(
                                        "updated AI resume proposal is unavailable"
                                    )
                                self._json(
                                    {
                                        "data": owner._candidate_resume_web_payload(
                                            workspace
                                        )
                                    }
                                )
                                return

                            self._reject_contribution_unknown_fields(
                                payload,
                                (
                                    {
                                        "expectedProposalRevision",
                                        "confirmation",
                                    }
                                    if segments[3] == "apply"
                                    else {"expectedProposalRevision"}
                                ),
                            )
                            before_actions = before_workspace.get("actions")
                            required_action = (
                                "canApply"
                                if segments[3] == "apply"
                                else "canPrepare"
                            )
                            if (
                                not isinstance(before_actions, dict)
                                or before_actions.get(required_action) is not True
                            ):
                                raise ResumeProductStateError(
                                    "AI resume proposal is not ready for this action"
                                )
                            expected_proposal_revision = payload.get(
                                "expectedProposalRevision"
                            )
                            if (
                                type(expected_proposal_revision) is not int
                                or expected_proposal_revision < 1
                            ):
                                raise ValueError(
                                    "expectedProposalRevision must be a positive integer"
                                )
                            proposal = service.get_proposal(proposal_id)
                            if proposal.revision != expected_proposal_revision:
                                raise ResumeProductConflictError(
                                    "AI resume proposal",
                                    expected_proposal_revision,
                                    proposal.revision,
                                )
                            if segments[3] == "prepare":
                                service_called = True
                                prepared = service.prepare_application(
                                    proposal_id
                                )
                                workspace = (
                                    owner._candidate_resume_ai_proposal_workspace(
                                        proposal_id
                                    )
                                )
                                self._json(
                                    {
                                        "data": owner._candidate_resume_web_payload(
                                            {
                                                "workspace": workspace,
                                                "preparedApplication": (
                                                    prepared.to_dict()
                                                ),
                                                "formalExportAllowed": False,
                                                "externalWritePerformed": False,
                                            }
                                        )
                                    }
                                )
                                return

                            confirmation = self._contribution_text(
                                payload,
                                "confirmation",
                                maximum_length=100,
                            )
                            if confirmation != RESUME_AI_APPLY_CONFIRMATION:
                                raise PermissionError(
                                    "explicit AI proposal apply confirmation is required"
                                )
                            service_called = True
                            applied = service.apply_proposal(
                                proposal_id,
                                expected_proposal_revision=(
                                    expected_proposal_revision
                                ),
                            )
                            applied_resolved = owner._candidate_resume_revision(
                                applied.revision.revision_id
                            )
                            if applied_resolved is None:
                                raise ResumeProductStateError(
                                    "applied resume revision is unavailable"
                                )
                            applied_document, applied_revision = applied_resolved
                            workspace = (
                                owner._candidate_resume_ai_proposal_workspace(
                                    proposal_id
                                )
                            )
                            self._json(
                                {
                                    "data": owner._candidate_resume_web_payload(
                                        {
                                            "workspace": workspace,
                                            "applied": applied.to_dict(),
                                            "revisionWorkspace": (
                                                owner._candidate_resume_revision_workspace(
                                                    applied_document,
                                                    applied_revision,
                                                )
                                            ),
                                            "formalExportAllowed": False,
                                            "externalWritePerformed": False,
                                        }
                                    )
                                }
                            )
                            return
                        except ResumeProductConflictError as exc:
                            self._json(
                                {
                                    "error": {
                                        "code": "resume_ai_cas_conflict",
                                        "message": (
                                            "AI 简历提案绑定或版本已变化，"
                                            "请刷新后重新核对。"
                                        ),
                                        "details": {
                                            "domain": exc.domain,
                                            "expected": exc.expected,
                                            "current": exc.current,
                                            "externalWritePerformed": False,
                                        },
                                    }
                                },
                                HTTPStatus.CONFLICT,
                            )
                        except ResumeProductStateError:
                            self._json(
                                {
                                    "error": {
                                        "code": "resume_ai_state_conflict",
                                        "message": (
                                            "提案尚未完成逐块决定，或绑定状态已变化。"
                                        ),
                                        "details": {
                                            "externalWritePerformed": False
                                        },
                                    }
                                },
                                HTTPStatus.CONFLICT,
                            )
                        except KeyError:
                            self._json(
                                {
                                    "error": {
                                        "code": "resume_ai_proposal_not_found",
                                        "message": "未找到可访问的 AI 简历提案。",
                                    }
                                },
                                HTTPStatus.NOT_FOUND,
                            )
                        except PermissionError:
                            self._json(
                                {
                                    "error": {
                                        "code": "resume_ai_confirmation_required",
                                        "message": (
                                            "应用提案需要本人输入完整确认短语。"
                                        ),
                                        "details": {
                                            "requiredConfirmation": (
                                                RESUME_AI_APPLY_CONFIRMATION
                                            ),
                                            "externalWritePerformed": False,
                                        },
                                    }
                                },
                                HTTPStatus.FORBIDDEN,
                            )
                        except RuntimeError:
                            self._json(
                                {
                                    "error": {
                                        "code": "resume_ai_generation_unavailable",
                                        "message": (
                                            "当前 AI 简历提案模型不可用或配置已变化；"
                                            "没有创建演示提案。"
                                        ),
                                        "details": {
                                            "demoFallback": False,
                                            "externalWritePerformed": False,
                                        },
                                    }
                                },
                                HTTPStatus.SERVICE_UNAVAILABLE,
                            )
                        except ValueError:
                            self._json(
                                {
                                    "error": {
                                        "code": (
                                            "invalid_resume_ai_output"
                                            if service_called
                                            else "invalid_resume_ai_request"
                                        ),
                                        "message": (
                                            "AI 提案输出未通过事实与结构校验；"
                                            "没有创建或应用修订。"
                                            if service_called
                                            else "AI 简历提案请求参数无效。"
                                        ),
                                        "details": {
                                            "externalWritePerformed": False
                                        },
                                    }
                                },
                                (
                                    HTTPStatus.UNPROCESSABLE_ENTITY
                                    if service_called
                                    else HTTPStatus.BAD_REQUEST
                                ),
                            )
                        return
                    if (
                        len(segments) == 4
                        and segments[:2] == ["api", "resumes"]
                        and segments[3]
                        in {"render-plan", "diff", "approve", "save"}
                    ):
                        revision_id = self._resume_identifier(
                            segments[2],
                            field_name="revisionId",
                        )
                        resolved = owner._candidate_resume_revision(revision_id)
                        if resolved is None:
                            self._json(
                                {"error": "resume_revision_not_found"},
                                HTTPStatus.NOT_FOUND,
                            )
                            return
                        document, revision = resolved
                        action = segments[3]
                        maximum_bytes = {
                            "render-plan": 4_096,
                            "diff": 1_024,
                            "approve": 1_024,
                            "save": 300_000,
                        }[action]
                        payload = self._bounded_json_object(
                            maximum_bytes=maximum_bytes
                        )
                        if action == "render-plan":
                            self._reject_contribution_unknown_fields(
                                payload,
                                {
                                    "templateId",
                                    "fontSizePt",
                                    "density",
                                    "themeColor",
                                    "photoEnabled",
                                    "hiddenSections",
                                    "sectionOrder",
                                },
                            )
                            template_id_value = payload.get(
                                "templateId",
                                revision.content.template_id,
                            )
                            if not isinstance(template_id_value, str):
                                raise ValueError("templateId must be a string")
                            template_id = template_id_value.strip()
                            if not re.fullmatch(
                                r"[a-z][a-z0-9_]{2,63}",
                                template_id,
                            ):
                                raise ValueError(
                                    "templateId must be a bounded snake_case identifier"
                                )
                            font_size_value = payload.get("fontSizePt")
                            if font_size_value is not None and (
                                isinstance(font_size_value, bool)
                                or not isinstance(font_size_value, (int, float))
                            ):
                                raise ValueError(
                                    "fontSizePt must be a number between 9 and 12"
                                )
                            font_size = (
                                None
                                if font_size_value is None
                                else float(font_size_value)
                            )
                            density_value = payload.get("density", "")
                            theme_color_value = payload.get("themeColor", "")
                            if not isinstance(density_value, str):
                                raise ValueError("density must be a string")
                            if not isinstance(theme_color_value, str):
                                raise ValueError("themeColor must be a string")
                            photo_enabled = payload.get("photoEnabled", False)
                            if type(photo_enabled) is not bool:
                                raise ValueError(
                                    "photoEnabled must be a boolean"
                                )
                            hidden_sections = (
                                self._resume_optional_string_list(
                                    payload,
                                    "hiddenSections",
                                    maximum_items=len(RESUME_SECTION_KINDS),
                                    maximum_item_length=30,
                                )
                            )
                            section_order = self._resume_optional_string_list(
                                payload,
                                "sectionOrder",
                                maximum_items=len(RESUME_SECTION_KINDS),
                                maximum_item_length=30,
                            )
                            if not set(hidden_sections) <= set(
                                RESUME_SECTION_KINDS
                            ) or not set(section_order) <= set(
                                RESUME_SECTION_KINDS
                            ):
                                raise ValueError(
                                    "resume sections contain an unknown section kind"
                                )
                            requested_plan = (
                                owner.resume_template_registry.build_render_plan(
                                    revision.content,
                                    ResumeAppearanceSettings(
                                        template_id=template_id,
                                        font_size_pt=font_size,
                                        density=density_value.strip(),
                                        theme_color=theme_color_value.strip(),
                                        hidden_sections=tuple(hidden_sections),
                                        section_order=tuple(section_order),
                                        photo_enabled=photo_enabled,
                                    ),
                                )
                            )
                            persisted_plan = (
                                owner.resume_template_registry.build_render_plan(
                                    revision.content,
                                    ResumeAppearanceSettings(
                                        template_id=(
                                            revision.content.template_id
                                        )
                                    ),
                                )
                            )
                            presentation = (
                                owner.resume_product_repository.get_presentation_for_revision(
                                    resume_revision_id=revision.revision_id,
                                    mode=requested_plan.presentation_mode,
                                )
                            )
                            presentation_fingerprint = (
                                presentation.render_fingerprint
                                if presentation is not None
                                else persisted_plan.render_fingerprint
                            )
                            appearance_changed = (
                                requested_plan.render_fingerprint
                                != presentation_fingerprint
                                or bool(hidden_sections)
                            )
                            blocked_reasons: list[str] = []
                            if presentation is None:
                                blocked_reasons.append(
                                    "presentation_not_saved"
                                )
                            elif appearance_changed:
                                blocked_reasons.append(
                                    "appearance_not_persisted"
                                )
                            elif presentation.status != "approved":
                                blocked_reasons.append(
                                    "presentation_not_approved"
                                )
                            if revision.status != "approved":
                                blocked_reasons.append(
                                    "revision_not_approved"
                                )
                            elif presentation is not None and not appearance_changed:
                                try:
                                    owner.resume_service.validate_formal_export_revision(
                                        revision
                                    )
                                except ValueError:
                                    blocked_reasons.append(
                                        "approved_bindings_stale"
                                    )
                            formal_export_allowed = not blocked_reasons
                            result = {
                                **requested_plan.to_dict(),
                                "revisionId": revision.revision_id,
                                "resumeId": revision.resume_id,
                                "revisionStatus": revision.status,
                                "persistedRenderFingerprint": (
                                    presentation_fingerprint
                                ),
                                "appearanceChangedFromPersistedRevision": (
                                    appearance_changed
                                ),
                                "previewOnly": not formal_export_allowed,
                                "formalExportAllowed": (
                                    formal_export_allowed
                                ),
                                "formalExportBlockedReasons": blocked_reasons,
                                "externalWritePerformed": False,
                            }
                            self._json(
                                {
                                    "data": owner._candidate_resume_web_payload(
                                        result
                                    )
                                }
                            )
                            return
                        if action == "diff":
                            self._reject_contribution_unknown_fields(
                                payload,
                                {"fromRevisionId"},
                            )
                            from_revision_value = payload.get("fromRevisionId")
                            if not isinstance(from_revision_value, str):
                                raise ValueError(
                                    "fromRevisionId must be a string"
                                )
                            from_revision_id = self._resume_identifier(
                                from_revision_value,
                                field_name="fromRevisionId",
                            )
                            from_revision = (
                                owner.resume_service.repository.get_revision(
                                    from_revision_id
                                )
                            )
                            result = owner.resume_service.diff(
                                from_revision_id,
                                revision.revision_id,
                            )
                            if from_revision is None:
                                raise ValueError(
                                    "from resume revision does not exist"
                                )
                            result["templateChanged"] = (
                                from_revision.content.template_id
                                != revision.content.template_id
                            )
                            result["fromTemplateId"] = (
                                from_revision.content.template_id
                            )
                            result["toTemplateId"] = (
                                revision.content.template_id
                            )
                            result["externalWritePerformed"] = False
                            self._json(
                                {
                                    "data": owner._candidate_resume_web_payload(
                                        result
                                    )
                                }
                            )
                            return
                        if action == "approve":
                            self._reject_contribution_unknown_fields(
                                payload,
                                {
                                    "expectedHeadRevisionId",
                                    "expectedContentHash",
                                    "expectedCandidateFactsFingerprint",
                                    "confirmation",
                                },
                            )
                            expected_head_value = payload.get(
                                "expectedHeadRevisionId"
                            )
                            if not isinstance(expected_head_value, str):
                                raise ValueError(
                                    "expectedHeadRevisionId must be a string"
                                )
                            expected_head = self._resume_identifier(
                                expected_head_value,
                                field_name="expectedHeadRevisionId",
                            )
                            expected_content_hash = (
                                self._resume_required_sha256(
                                    payload,
                                    "expectedContentHash",
                                )
                            )
                            expected_facts_fingerprint = (
                                self._resume_required_sha256(
                                    payload,
                                    "expectedCandidateFactsFingerprint",
                                )
                            )
                            confirmation = self._contribution_text(
                                payload,
                                "confirmation",
                                maximum_length=100,
                            )
                            if (
                                expected_head != revision.revision_id
                                or document.head_revision_id
                                != revision.revision_id
                                or expected_content_hash
                                != revision.content_hash
                                or expected_facts_fingerprint
                                != revision.candidate_facts_fingerprint
                            ):
                                raise RuntimeError(
                                    "resume approval compare-and-swap conflict"
                                )
                            approved = owner.resume_service.approve(
                                revision.revision_id,
                                confirmation=confirmation,
                            )
                            approved_resolved = (
                                owner._candidate_resume_revision(
                                    approved.revision_id
                                )
                            )
                            if approved_resolved is None:
                                raise RuntimeError(
                                    "approved resume revision is unavailable"
                                )
                            approved_document, approved_revision = (
                                approved_resolved
                            )
                            self._json(
                                {
                                    "data": owner._candidate_resume_web_payload(
                                        owner._candidate_resume_revision_workspace(
                                            approved_document,
                                            approved_revision,
                                        )
                                    )
                                }
                            )
                            return
                        self._reject_contribution_unknown_fields(
                            payload,
                            {
                                "expectedHeadRevisionId",
                                "expectedContentHash",
                                "expectedCandidateFactsFingerprint",
                                "content",
                                "confirmFactPreserving",
                            },
                        )
                        expected_head_value = payload.get(
                            "expectedHeadRevisionId"
                        )
                        if not isinstance(expected_head_value, str):
                            raise ValueError(
                                "expectedHeadRevisionId must be a string"
                            )
                        expected_head = self._resume_identifier(
                            expected_head_value,
                            field_name="expectedHeadRevisionId",
                        )
                        expected_content_hash = (
                            self._resume_required_sha256(
                                payload,
                                "expectedContentHash",
                            )
                        )
                        expected_facts_fingerprint = (
                            self._resume_required_sha256(
                                payload,
                                "expectedCandidateFactsFingerprint",
                            )
                        )
                        confirm_fact_preserving = payload.get(
                            "confirmFactPreserving"
                        )
                        if type(confirm_fact_preserving) is not bool:
                            raise ValueError(
                                "confirmFactPreserving must be a boolean"
                            )
                        if (
                            expected_head != revision.revision_id
                            or document.head_revision_id
                            != revision.revision_id
                            or expected_content_hash != revision.content_hash
                            or expected_facts_fingerprint
                            != revision.candidate_facts_fingerprint
                        ):
                            raise RuntimeError(
                                "resume save compare-and-swap conflict"
                            )
                        content = self._strict_resume_content(payload)
                        owner.resume_template_registry.build_render_plan(
                            content,
                            ResumeAppearanceSettings(
                                template_id=content.template_id
                            ),
                        )
                        content_payload = content.to_dict()
                        if (
                            owner._candidate_resume_web_payload(
                                content_payload
                            )
                            != content_payload
                        ):
                            raise ValueError(
                                "resume content contains a private path or credential"
                            )
                        saved = owner.resume_service.save_revision(
                            document.resume_id,
                            content,
                            expected_head_revision_id=revision.revision_id,
                            created_by="user",
                            confirm_fact_preserving=confirm_fact_preserving,
                        )
                        saved_resolved = owner._candidate_resume_revision(
                            saved.revision_id
                        )
                        if saved_resolved is None:
                            raise RuntimeError(
                                "saved resume revision is unavailable"
                            )
                        saved_document, saved_revision = saved_resolved
                        self._json(
                            {
                                "data": owner._candidate_resume_web_payload(
                                    owner._candidate_resume_revision_workspace(
                                        saved_document,
                                        saved_revision,
                                    )
                                )
                            }
                        )
                        return
                    if segments == ["api", "resumes", "master"]:
                        revision = owner.resume_service.create_master()
                        self._json(
                            {
                                "revision": asdict(revision),
                                "workspace": owner.projection.snapshot(),
                            }
                        )
                        return
                    if segments == ["api", "resumes", "variant"]:
                        payload = self._request_json()
                        opportunity_id = str(
                            payload.get("opportunityId", "")
                        ).strip()
                        if not opportunity_id:
                            self._json(
                                {"error": "opportunity_id_required"},
                                HTTPStatus.BAD_REQUEST,
                            )
                            return
                        revision = owner.resume_service.create_variant(
                            opportunity_id
                        )
                        self._json(
                            {
                                "revision": asdict(revision),
                                "workspace": owner.projection.snapshot(),
                            }
                        )
                        return
                    if (
                        len(segments) == 4
                        and segments[:2] == ["api", "applications"]
                        and segments[3] == "draft"
                    ):
                        opportunity_id = unquote(segments[2])
                        opportunity = owner.repository.get_opportunity(
                            opportunity_id
                        )
                        if opportunity is None:
                            self._json(
                                {"error": "opportunity_not_found"},
                                HTTPStatus.NOT_FOUND,
                            )
                            return
                        payload = self._require_json()
                        if payload is None:
                            return
                        resume_revision_id = str(
                            payload.get("resumeRevisionId", "")
                        ).strip()
                        draft = owner.application_draft_service.create(
                            opportunity_id,
                            resume_revision_id=resume_revision_id,
                        )
                        self._json(
                            {
                                "draft": owner.projection.application_draft_payload(
                                    draft
                                ),
                                "workspace": owner.projection.snapshot(),
                            }
                        )
                        return
                    if (
                        len(segments) == 4
                        and segments[:2] == ["api", "resumes"]
                        and segments[3] in {"audit", "export"}
                    ):
                        revision_id = unquote(segments[2])
                        revision = owner.resume_service.repository.get_revision(
                            revision_id
                        )
                        if revision is None:
                            self._json(
                                {"error": "resume_revision_not_found"},
                                HTTPStatus.NOT_FOUND,
                            )
                            return
                        if segments[3] == "audit":
                            report = owner.resume_service.ats_audit(
                                revision.revision_id
                            )
                            self._json({"report": report.to_dict()})
                            return
                        self._json(
                            {
                                "error": {
                                    "code": "resume_presentation_required",
                                    "message": (
                                        "正式导出必须先保存并批准当前简历版式；"
                                        "旧导出入口已关闭。"
                                    ),
                                    "details": {
                                        "externalWritePerformed": False
                                    },
                                }
                            },
                            HTTPStatus.CONFLICT,
                        )
                        return
                    if segments == ["api", "boss-safety-center", "owner-verified"]:
                        payload = self._request_json()
                        try:
                            result = owner.boss_access.mark_owner_verified(
                                confirmation=str(payload.get("confirmation", "")),
                                note=str(payload.get("note", "")),
                            )
                        except ValueError as exc:
                            self._json(
                                {"error": str(exc), "networkAccessPerformed": False},
                                HTTPStatus.CONFLICT,
                            )
                            return
                        self._json(
                            {
                                "result": result,
                                "workspace": owner.boss_safety_center.workspace(),
                                "networkAccessPerformed": False,
                            }
                        )
                        return
                    if segments == ["api", "boss-safety-center", "reopen"]:
                        payload = self._request_json()
                        try:
                            result = owner.boss_access.reopen_system_gate(
                                confirmation=str(payload.get("confirmation", "")),
                                note=str(payload.get("note", "")),
                            )
                        except ValueError as exc:
                            self._json(
                                {"error": str(exc), "networkAccessPerformed": False},
                                HTTPStatus.CONFLICT,
                            )
                            return
                        self._json(
                            {
                                "result": result,
                                "workspace": owner.boss_safety_center.workspace(),
                                "networkAccessPerformed": False,
                            }
                        )
                        return
                    if tuple(segments) in {
                        ("api", "boss-safety-center", "master-switch"),
                        ("api", "boss-safety-center", "manual-send"),
                    }:
                        payload = self._request_json()
                        enabled = payload.get("enabled")
                        if not isinstance(enabled, bool):
                            self._json(
                                {
                                    "error": "人工发送总开关必须是布尔值",
                                    "networkAccessPerformed": False,
                                },
                                HTTPStatus.BAD_REQUEST,
                            )
                            return
                        try:
                            workspace = owner.boss_safety_center.set_master_automation_enabled(
                                enabled,
                                owner_confirmed=(
                                    payload.get("ownerConfirmed") is True
                                ),
                                note=str(payload.get("note", "")),
                            )
                        except (OSError, RuntimeError, ValueError) as exc:
                            self._json(
                                {
                                    "error": str(exc),
                                    "networkAccessPerformed": False,
                                },
                                HTTPStatus.CONFLICT,
                            )
                            return
                        self._json(
                            {
                                "workspace": workspace,
                                "networkAccessPerformed": False,
                            }
                        )
                        return
                    if segments == ["api", "boss-safety-center", "application-mode"]:
                        payload = self._request_json()
                        mode = payload.get("mode")
                        if mode not in {
                            "automatic_with_review",
                            "full_automatic",
                        }:
                            self._json(
                                {
                                    "error": "投递模式必须是发送前人工核验或全自动投递",
                                    "networkAccessPerformed": False,
                                },
                                HTTPStatus.BAD_REQUEST,
                            )
                            return
                        try:
                            workspace = owner.boss_safety_center.set_application_automation_mode(
                                str(mode),
                                owner_confirmed=(
                                    payload.get("ownerConfirmed") is True
                                ),
                                note=str(payload.get("note", "")),
                            )
                        except (OSError, RuntimeError, ValueError) as exc:
                            self._json(
                                {
                                    "error": str(exc),
                                    "networkAccessPerformed": False,
                                },
                                HTTPStatus.CONFLICT,
                            )
                            return
                        self._json(
                            {
                                "workspace": workspace,
                                "networkAccessPerformed": False,
                            }
                        )
                        return
                    if (
                        len(segments) == 5
                        and segments[:3]
                        == ["api", "candidate-automation", "work-items"]
                        and segments[4] == "approve"
                    ):
                        self._request_json()
                        try:
                            work_item = owner.automation_store.approve_work_item(
                                unquote(segments[3])
                            )
                        except ValueError as exc:
                            self._json(
                                {
                                    "error": str(exc),
                                    "networkAccessPerformed": False,
                                },
                                HTTPStatus.CONFLICT,
                            )
                            return
                        self._json(
                            {
                                "workItem": work_item.to_dict(),
                                "workspace": owner.projection.snapshot(),
                                "networkAccessPerformed": False,
                            }
                        )
                        return
                    if (
                        len(segments) == 5
                        and segments[:2] == ["api", "platforms"]
                        and segments[3:] == ["login-session", "complete"]
                    ):
                        self._request_json()
                        try:
                            result = owner.complete_platform_login_session(
                                unquote(segments[2])
                            )
                        except ValueError as exc:
                            self._json(
                                {"error": str(exc)},
                                HTTPStatus.BAD_REQUEST,
                            )
                            return
                        except RuntimeError as exc:
                            self._json(
                                {"error": str(exc)},
                                HTTPStatus.CONFLICT,
                            )
                            return
                        self._json({"result": result})
                        return
                    if (
                        len(segments) == 4
                        and segments[:2] == ["api", "platforms"]
                        and segments[3] == "login-session"
                    ):
                        try:
                            result = owner.start_platform_login_session(
                                unquote(segments[2])
                            )
                        except ValueError as exc:
                            self._json(
                                {"error": str(exc)},
                                HTTPStatus.BAD_REQUEST,
                            )
                            return
                        except RuntimeError as exc:
                            self._json(
                                {"error": str(exc)},
                                HTTPStatus.CONFLICT,
                            )
                            return
                        self._json(
                            {"result": result},
                            HTTPStatus.ACCEPTED,
                        )
                        return
                    if (
                        len(segments) == 4
                        and segments[:2] == ["api", "platforms"]
                        and segments[3] == "enabled"
                    ):
                        payload = self._request_json()
                        plugin = owner.platform_registry.set_enabled(
                            unquote(segments[2]),
                            bool(payload.get("enabled", False)),
                        )
                        self._json(
                            {
                                "platform": plugin.public_payload(),
                                "workspace": owner.projection.snapshot(),
                            }
                        )
                        return
                    if segments == ["api", "platforms", "import"]:
                        payload = self._request_json()
                        content = str(payload.get("content", ""))
                        filename = Path(
                            str(payload.get("filename", "plugin.yaml"))
                        ).name
                        if (
                            not content.strip()
                            or len(content.encode("utf-8")) > 256 * 1024
                            or Path(filename).suffix.casefold()
                            not in {".yaml", ".yml"}
                        ):
                            self._json(
                                {"error": "invalid_plugin_file"},
                                HTTPStatus.BAD_REQUEST,
                            )
                            return
                        with tempfile.TemporaryDirectory(
                            prefix="candidate_plugin_import_"
                        ) as temporary_directory:
                            source = Path(temporary_directory) / filename
                            source.write_text(content, encoding="utf-8")
                            plugin = owner.platform_registry.import_plugin(source)
                        self._json(
                            {
                                "platform": plugin.public_payload(),
                                "workspace": owner.projection.snapshot(),
                            }
                        )
                        return
                except CandidateLocationConflictError as exc:
                    self._location_conflict(exc)
                    return
                except CandidateLocationVersionConflictError as exc:
                    self._location_version_conflict(exc)
                    return
                except ResumeProductConflictError:
                    self._json(
                        {
                            "error": {
                                "code": "resume_presentation_conflict",
                                "message": "简历版式已变化，请刷新后重试。",
                            }
                        },
                        HTTPStatus.CONFLICT,
                    )
                    return
                except ResumeProductStateError:
                    self._json(
                        {
                            "error": {
                                "code": "resume_presentation_state_conflict",
                                "message": "简历内容或版式状态不满足当前操作。",
                            }
                        },
                        HTTPStatus.CONFLICT,
                    )
                    return
                except KeyError:
                    self._json(
                        {"error": "record_not_found"},
                        HTTPStatus.NOT_FOUND,
                    )
                    return
                except CandidatePreferenceConflictError as exc:
                    self._json(
                        {
                            "error": {
                                "code": "preference_conflict",
                                "message": str(exc),
                                "details": {
                                    "expectedPreferenceFingerprint": (
                                        exc.expected_fingerprint
                                    ),
                                    "currentPreferenceFingerprint": (
                                        exc.current_fingerprint
                                    ),
                                },
                            }
                        },
                        HTTPStatus.CONFLICT,
                    )
                    return
                except CandidatePreferenceDraftNotFoundError as exc:
                    self._json(
                        {
                            "error": {
                                "code": "preference_draft_not_found",
                                "message": str(exc),
                            }
                        },
                        HTTPStatus.NOT_FOUND,
                    )
                    return
                except PermissionError as exc:
                    if self._is_candidate_multimodal_request():
                        self._multimodal_error(
                            "multimodal_operation_forbidden",
                            "当前操作未获得本人明确授权。",
                            HTTPStatus.FORBIDDEN,
                        )
                    else:
                        self._json(
                            {"error": "operation_forbidden", "detail": str(exc)},
                            HTTPStatus.FORBIDDEN,
                        )
                    return
                except RuntimeError as exc:
                    if self._is_candidate_multimodal_request():
                        if "provider is not configured" in str(exc).casefold():
                            self._multimodal_error(
                                "external_visual_provider_unavailable",
                                "尚未配置外部视觉分析器。",
                                HTTPStatus.SERVICE_UNAVAILABLE,
                            )
                        else:
                            self._multimodal_error(
                                "multimodal_state_conflict",
                                "文档或核对状态已变化，请刷新后重试。",
                                HTTPStatus.CONFLICT,
                            )
                    else:
                        self._json(
                            {"error": "operation_conflict", "detail": str(exc)},
                            HTTPStatus.CONFLICT,
                        )
                    return
                except (FileExistsError, ValueError) as exc:
                    if self._is_candidate_multimodal_request():
                        reason = str(exc).casefold()
                        if isinstance(
                            exc, _UnsupportedCandidateDocumentSuffix
                        ):
                            code = "unsupported_multimodal_document_format"
                            message = "暂不支持该文档格式。"
                            status = HTTPStatus.UNSUPPORTED_MEDIA_TYPE
                        elif (
                            "does not exist" in reason
                            or "does not belong" in reason
                        ):
                            code = "multimodal_resource_not_found"
                            message = "未找到对应的多模态文档资源。"
                            status = HTTPStatus.NOT_FOUND
                        elif any(
                            marker in reason
                            for marker in (
                                "40mb limit",
                                "exceeds the 40mb",
                                "pixel limit",
                                "pixels per",
                                "page limit",
                                "too many pages",
                                "resource limit",
                                "decompression bomb",
                            )
                        ):
                            code = "multimodal_resource_limit_exceeded"
                            message = "文档超过安全解析资源上限。"
                            status = HTTPStatus.REQUEST_ENTITY_TOO_LARGE
                        elif any(
                            marker in reason
                            for marker in (
                                "legacy doc",
                                "converter",
                                "conversion",
                                "ocr provider",
                                "safe archive",
                                "cannot parse",
                                "failed to parse",
                            )
                        ):
                            code = "multimodal_processing_failed"
                            message = "文档无法通过安全本地解析流程。"
                            status = HTTPStatus.UNPROCESSABLE_ENTITY
                        else:
                            code = "invalid_multimodal_request"
                            message = "多模态文档请求参数或文件内容无效。"
                            status = HTTPStatus.BAD_REQUEST
                        self._multimodal_error(code, message, status)
                    else:
                        self._json(
                            {"error": "operation_failed", "detail": str(exc)},
                            HTTPStatus.BAD_REQUEST,
                        )
                    return
                if (
                    len(segments) == 4
                    and segments[:2] == ["api", "replies"]
                ):
                    reply_id = unquote(segments[2])
                    action = segments[3]
                    current = owner.automation_store.get_reply(reply_id)
                    if current is None:
                        self._json(
                            {"error": "reply_not_found"},
                            HTTPStatus.NOT_FOUND,
                        )
                        return
                    payload = self._request_json()
                    reply_text = str(payload.get("replyText", "")).strip()
                    if action == "draft":
                        status = "manual_review"
                        reason = "候选人在 Web 沟通中心保存草稿"
                    elif action == "approve":
                        if not reply_text:
                            self._json(
                                {"error": "reply_text_required"},
                                HTTPStatus.BAD_REQUEST,
                            )
                            return
                        if str(current.get("status", "")) == (
                            "awaiting_external_authorization"
                        ):
                            if reply_text != str(current.get("reply_text", "")).strip():
                                self._json(
                                    {"error": "approved_reply_text_changed"},
                                    HTTPStatus.CONFLICT,
                                )
                                return
                            try:
                                updated = owner.automation_store.authorize_bridged_reply(
                                    reply_id=reply_id,
                                    queue_intent_id=str(
                                        payload.get("queueIntentId", "")
                                    ),
                                    expected_content_fingerprint=str(
                                        payload.get(
                                            "expectedContentFingerprint",
                                            "",
                                        )
                                    ),
                                )
                            except ValueError as exc:
                                self._json(
                                    {"error": str(exc)},
                                    HTTPStatus.CONFLICT,
                                )
                                return
                            self._json({"reply": updated})
                            return
                        status = "ready_for_automation"
                        reason = "候选人在 Web 沟通中心批准回复"
                    elif action == "supersede":
                        status = "superseded"
                        reason = "候选人在 Web 沟通中心标记无需回复"
                    else:
                        self._json(
                            {"error": "unsupported_action"},
                            HTTPStatus.NOT_FOUND,
                        )
                        return
                    updated = owner.automation_store.update_reply(
                        reply_id,
                        status=status,
                        risk_level=(
                            "low"
                            if status in {"ready_for_automation", "superseded"}
                            else str(current.get("risk_level", "medium"))
                        ),
                        reason=reason,
                        reply_text=reply_text,
                        opportunity_id=str(current.get("opportunity_id", "")),
                    )
                    self._json({"reply": updated})
                    return
                self._json({"error": "not_found"}, HTTPStatus.NOT_FOUND)

            def do_DELETE(self) -> None:  # noqa: N802
                if not self._authorize_write():
                    return
                content_length_headers = self.headers.get_all(
                    "Content-Length", []
                )
                transfer_encoding_headers = self.headers.get_all(
                    "Transfer-Encoding", []
                )
                try:
                    content_length = (
                        int(content_length_headers[0])
                        if len(content_length_headers) == 1
                        else 0
                    )
                except ValueError:
                    content_length = -1
                if (
                    len(content_length_headers) > 1
                    or transfer_encoding_headers
                    or content_length != 0
                ):
                    if content_length > 0:
                        self._drain_available_request_bytes(
                            min(content_length, 350_001)
                        )
                    self._json(
                        {"error": "delete_request_body_not_allowed"},
                        HTTPStatus.BAD_REQUEST,
                    )
                    return
                parsed_path = urlparse(self.path)
                segments = [
                    value for value in parsed_path.path.split("/") if value
                ]
                if not (
                    len(segments) == 3
                    and segments[:2] == ["api", "job-filter-presets"]
                ):
                    self._json({"error": "not_found"}, HTTPStatus.NOT_FOUND)
                    return
                try:
                    query = self._single_query_values(
                        parsed_path.query,
                        allowed_fields={"expectedVersion"},
                    )
                    raw_version = query.get("expectedVersion")
                    if raw_version is None or not re.fullmatch(
                        r"[1-9]\d*", raw_version
                    ):
                        raise ValueError(
                            "expectedVersion must be a positive integer"
                        )
                    expected_version = int(raw_version)
                    preset_id = unquote(segments[2])
                    preset = owner.job_filter_preset_service.get(preset_id)
                    if preset is None or preset.get("profileId") != "primary":
                        self._json(
                            {"error": "job_filter_preset_not_found"},
                            HTTPStatus.NOT_FOUND,
                        )
                        return
                    deleted = owner.job_filter_preset_service.delete(
                        preset_id,
                        expected_version=expected_version,
                    )
                    if not deleted:
                        self._json(
                            {"error": "job_filter_preset_not_found"},
                            HTTPStatus.NOT_FOUND,
                        )
                        return
                    self._json(
                        {
                            "data": {
                                "presetId": preset_id,
                                "deleted": True,
                            }
                        }
                    )
                except JobFilterPresetConflictError as exc:
                    self._job_filter_conflict(exc)
                except ValueError as exc:
                    self._json(
                        {
                            "error": "invalid_job_filter_preset_request",
                            "detail": str(exc),
                        },
                        HTTPStatus.BAD_REQUEST,
                    )

        return Handler

    def _serve_static(
        self,
        handler: BaseHTTPRequestHandler,
        request_path: str,
    ) -> None:
        relative = request_path.lstrip("/") or "index.html"
        candidate = (self.static_root / relative).resolve()
        if not candidate.is_relative_to(self.static_root):
            handler.send_error(HTTPStatus.NOT_FOUND)
            return
        if not candidate.is_file():
            candidate = self.static_root / "index.html"
        if not candidate.is_file():
            handler.send_error(
                HTTPStatus.SERVICE_UNAVAILABLE,
                "candidate web frontend is not built",
            )
            return
        body = candidate.read_bytes()
        media_type = mimetypes.guess_type(candidate.name)[0] or "application/octet-stream"
        handler.send_response(HTTPStatus.OK)
        handler.send_header("Content-Type", media_type)
        handler.send_header("Content-Length", str(len(body)))
        handler.end_headers()
        handler.wfile.write(body)

    def _stop_platform_login_sessions(self) -> None:
        """Stop and join project-owned login windows before server shutdown."""

        with self._platform_login_lock:
            cancel_events = tuple(self._platform_login_cancel_events.items())
            login_threads = tuple(self._platform_login_threads.values())
            for session_key, _cancel_event in cancel_events:
                self._platform_login_cancel_reasons[session_key] = "server_shutdown"
        for _session_key, cancel_event in cancel_events:
            cancel_event.set()
        deadline = time.monotonic() + self._platform_login_close_timeout_seconds
        for login_thread in login_threads:
            remaining = max(0.0, deadline - time.monotonic())
            login_thread.join(timeout=remaining)
        if any(login_thread.is_alive() for login_thread in login_threads):
            raise RuntimeError("candidate web owner-login worker did not stop")

    def _company_research_loop(self) -> None:
        """Run bounded free-source research without blocking the local UI."""

        if self._company_research_stop.wait(8.0):
            return
        while not self._company_research_stop.is_set():
            delay_seconds = 90.0
            try:
                policy = self.repository.load_company_research_policy("primary")
                if not policy.enabled or policy.strategy == "manual_only":
                    self._company_research_worker_status = {
                        "status": "disabled",
                        "updatedAt": time.time(),
                    }
                else:
                    # The persisted policy is free-sources-only.  Do not infer
                    # permission for Tavily or another metered provider from an
                    # environment variable.
                    provider = create_company_search_provider()
                    try:
                        result = CompanyResearchExecutionService(
                            self.repository,
                            provider,
                        ).execute_policy_next(maximum_results=5)
                    finally:
                        provider.close()
                    self._company_research_worker_status = {
                        "status": str(result.get("status", "unknown")),
                        "updatedAt": time.time(),
                    }
                    delay_seconds = (
                        20.0
                        if result.get("status") == "completed"
                        else 180.0
                        if result.get("status")
                        in {"complete", "manual_verification_required"}
                        else 90.0
                    )
            except Exception as exc:
                self._company_research_worker_status = {
                    "status": "failed",
                    "error": str(exc)[:300],
                    "updatedAt": time.time(),
                }
                delay_seconds = 300.0
            self._company_research_stop.wait(delay_seconds)

    def _start_company_research_worker(self) -> None:
        if (
            self._company_research_thread is not None
            and self._company_research_thread.is_alive()
        ):
            return
        self._company_research_stop.clear()
        self._company_research_thread = threading.Thread(
            target=self._company_research_loop,
            name="candidate-company-research",
            daemon=True,
        )
        self._company_research_thread.start()

    def _stop_company_research_worker(self) -> None:
        self._company_research_stop.set()
        worker = self._company_research_thread
        if worker is None:
            return
        worker.join(timeout=35.0)
        if worker.is_alive():
            raise RuntimeError("company research worker did not stop")
        self._company_research_thread = None

    def start(self) -> None:
        if self._thread is not None:
            raise RuntimeError("candidate web server is already running")
        self._thread = threading.Thread(
            target=self._server.serve_forever,
            name="candidate-web-workspace",
            daemon=True,
        )
        self._thread.start()
        self._start_company_research_worker()

    def serve_forever(self) -> None:
        self._start_company_research_worker()
        self._server.serve_forever()

    def close(self) -> None:
        self._stop_company_research_worker()
        self._stop_platform_login_sessions()
        if self._thread is None:
            self._server.server_close()
            return
        self._server.shutdown()
        self._thread.join()
        if self._thread.is_alive():
            raise RuntimeError("candidate web accept loop did not stop")
        self._server.server_close()
        self._thread = None

    def __enter__(self) -> CandidateWebServer:
        self.start()
        return self

    def __exit__(self, *_args: object) -> None:
        self.close()
