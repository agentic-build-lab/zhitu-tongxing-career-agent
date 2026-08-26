from __future__ import annotations

import json
import os
import subprocess
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from candidate_platform_plugins import PlatformPluginValidationError

from .application_draft import ApplicationDraftService
from .application_readiness import ApplicationReadinessService
from .assessment_freshness import assessment_freshness
from .boss_job_adapter import BossLoginRequired, BossVerificationRequired
from .boss_platform_access import BossPlatformAccessController
from .boss_targeted_job_verification import BossTargetedJobVerificationService
from .broad_job_discovery import (
    BroadDiscoveryManualActionRequired,
    BroadJobDiscoveryService,
)
from .browser_automation import BrowserRuntime
from .candidate_application_policy import (
    evaluate_candidate_application_policy,
    part_time_outreach_blocker,
)
from .candidate_automation_analytics import CandidateAutomationAnalyticsService
from .candidate_automation_store import (
    CandidateAutomationStore,
    CandidateAutomationWorkItem,
)
from .candidate_communication_execution_bridge import (
    CandidateCommunicationExecutionBridge,
)
from .candidate_communication_repository import CandidateCommunicationRepository
from .candidate_conversion_attribution import CandidateConversionAttributionService
from .candidate_pipeline_scheduler import CandidatePipelineScheduler
from .candidate_reply_execution import CandidateReplyExecutionService
from .candidate_reply_queue import CandidateReplyQueueService
from .career_models import (
    ApplicationStatus,
    effective_application_lane,
    effective_assessment_gate,
)
from .career_store import CareerRepository
from .company_specific_outreach import load_current_company_specific_outreach
from .job_listing_status import is_recommendation_eligible_listing_status
from .opportunity_assessment_refresh import OpportunityAssessmentRefreshService
from .platform_application_preview import PlatformApplicationPreviewService
from .recruiter_activity import (
    RecruiterActivityWorkflowService,
    recruiter_activity_signal,
)

ExecutorCallable = Callable[[Path, Path], tuple[int, dict[str, Any]]]
InboxSyncCallable = Callable[[], dict[str, object]]
PassiveJobSyncCallable = Callable[[], dict[str, object]]
ResearchExecutionCallable = Callable[[], dict[str, object]]
ConfigLoader = Callable[[], "CandidateAutomationConfig"]


@dataclass(frozen=True, slots=True)
class CandidateAutomationConfig:
    minimum_total_score: int = 65
    minimum_fit_score: int = 60
    maximum_blocking_gaps: int = 0
    poll_seconds: int = 60
    project_browser_inbox_minimum_interval_seconds: int = 15 * 60
    discovery_minimum_interval_seconds: int = 30 * 60
    discovery_cycle_cooldown_seconds: int = 12 * 60 * 60
    schedule_jitter_seconds: int = 5 * 60
    platform_security_cooldown_seconds: int = 60 * 60
    application_minimum_interval_seconds: int = 30 * 60
    discovery_enabled: bool = True
    inbox_sync_enabled: bool = True
    hr_reply_execution_enabled: bool = False
    grounded_professional_replies_enabled: bool = False
    execution_enabled: bool = False
    execution_mode: str = "semi_automatic"
    master_external_automation_enabled: bool = False
    resume_path: str = ""
    maximum_enqueue_per_tick: int = 1
    boss_browser_visible: bool = True

    def validate(self) -> None:
        if not 0 <= self.minimum_total_score <= 100:
            raise ValueError("自动投递最低综合分必须在0至100之间")
        if not 0 <= self.minimum_fit_score <= 100:
            raise ValueError("自动投递最低匹配分必须在0至100之间")
        if not 0 <= self.maximum_blocking_gaps <= 20:
            raise ValueError("自动投递允许阻断缺口数必须在0至20之间")
        if not 15 <= self.poll_seconds <= 3600:
            raise ValueError("自动化轮询间隔必须在15至3600秒之间")
        if not 5 * 60 <= self.project_browser_inbox_minimum_interval_seconds <= 6 * 60 * 60:
            raise ValueError("项目浏览器收件箱间隔必须在5分钟至6小时之间")
        if not 15 * 60 <= self.discovery_minimum_interval_seconds <= 24 * 60 * 60:
            raise ValueError("岗位探索间隔必须在15分钟至24小时之间")
        if not 6 * 60 * 60 <= self.discovery_cycle_cooldown_seconds <= 7 * 24 * 60 * 60:
            raise ValueError("完整岗位探索周期冷却必须在6小时至7天之间")
        if not 0 <= self.schedule_jitter_seconds <= 30 * 60:
            raise ValueError("平台任务调度抖动必须在0至30分钟之间")
        if not 60 * 60 <= self.platform_security_cooldown_seconds <= 24 * 60 * 60:
            raise ValueError("平台安全熔断必须在1至24小时之间")
        if not 1 <= self.maximum_enqueue_per_tick <= 1000:
            raise ValueError("单轮入队上限必须在1至1000之间")
        if not 15 * 60 <= self.application_minimum_interval_seconds <= 24 * 60 * 60:
            raise ValueError("自动投递间隔必须在15分钟至24小时之间")
        if self.execution_mode not in {
            "semi_automatic",
            "automatic_with_review",
            "full_automatic",
        }:
            raise ValueError("自动化运行模式必须为人工逐条、发送前核验或全自动")
        if self.resume_path:
            resume = Path(self.resume_path).resolve(strict=True)
            if resume.suffix.casefold() not in {".pdf", ".docx"}:
                raise ValueError("全天自动化简历只允许PDF或DOCX")


class CandidateAutomationOrchestrator:
    """One durable tick across discovery, inbox sync, queue and auto execution."""

    def __init__(
        self,
        *,
        repository: CareerRepository,
        store: CandidateAutomationStore,
        platform_service: PlatformApplicationPreviewService,
        config: CandidateAutomationConfig,
        discovery_service: BroadJobDiscoveryService | None = None,
        targeted_verification_service: BossTargetedJobVerificationService | None = None,
        inbox_sync: InboxSyncCallable | None = None,
        passive_job_sync: PassiveJobSyncCallable | None = None,
        executor: ExecutorCallable | None = None,
        reply_queue_service: CandidateReplyQueueService | None = None,
        research_execution: ResearchExecutionCallable | None = None,
        runtime_directory: Path | None = None,
        repository_root: Path | None = None,
        config_loader: ConfigLoader | None = None,
        boss_access_controller: BossPlatformAccessController | None = None,
    ) -> None:
        config.validate()
        self.repository = repository
        self.store = store
        self.platform_service = platform_service
        self.config = config
        self.discovery_service = discovery_service
        self.targeted_verification_service = targeted_verification_service
        self.inbox_sync = inbox_sync
        self.passive_job_sync = passive_job_sync
        self.runtime_directory = (
            runtime_directory
            or repository.path.parent / "candidate_automation_runtime"
        )
        self.runtime_directory.mkdir(parents=True, exist_ok=True)
        self.repository_root = (
            repository_root.resolve()
            if repository_root is not None
            else Path(__file__).resolve().parents[4]
        )
        self.executor = executor or self._run_executor
        self.reply_queue_service = reply_queue_service
        self.research_execution = research_execution
        self.reply_execution_service = CandidateReplyExecutionService(
            repository,
            store,
            platform_service,
            attachment_resolver=(
                getattr(reply_queue_service, "resume_attachment_preparer", None)
                if reply_queue_service is not None
                else None
            ),
        )
        self.communication_execution_bridge = (
            CandidateCommunicationExecutionBridge(
                CandidateCommunicationRepository(repository),
                store,
            )
        )
        self.config_loader = config_loader
        self.boss_access_controller = (
            boss_access_controller or BossPlatformAccessController(store)
        )

    def _run_executor(
        self,
        request_path: Path,
        result_path: Path,
    ) -> tuple[int, dict[str, Any]]:
        request_payload = json.loads(request_path.read_text(encoding="utf-8"))
        plugin = request_payload.get("plugin")
        if (
            isinstance(plugin, dict)
            and str(plugin.get("name", "")) == "boss_jobs_candidate"
        ):
            # Every BOSS action, including an immutable HR resume attachment,
            # uses the same visible project-Chrome controller.  This avoids a
            # second AI browser process, keeps one serial writer, and lets the
            # upload trigger, native file dialog, exact Chinese filename and
            # final platform confirmation share one approval/access record.
            from .boss_desktop_execution import BossDesktopExecutionRunner

            return_code, payload = BossDesktopExecutionRunner(
                approval_store=self.platform_service.approval_store,
                boss_access=self.boss_access_controller,
            ).execute(request_payload)
            self._atomic_write_json(result_path, payload)
            return return_code, payload
        # Non-BOSS plugins continue to use their dedicated isolated executor.
        executor_python = (
            self.repository_root
            / "work"
            / "candidate_application_executor"
            / ".venv"
            / "Scripts"
            / "python.exe"
        )
        if not executor_python.is_file():
            raise RuntimeError(
                "候选人执行器隔离环境不存在，请先运行安装脚本"
            )
        command = [
            str(executor_python),
            "-m",
            "candidate_application_executor.cli",
            "run-auto",
            str(request_path),
            "--output",
            str(result_path),
            "--profile-directory",
            str(BrowserRuntime().profile_path("boss_jobs")),
        ]
        completed = subprocess.run(
            command,
            cwd=self.repository_root,
            env=os.environ.copy(),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=20 * 60,
            check=False,
        )
        payload: dict[str, Any] = {}
        if result_path.is_file():
            loaded = json.loads(result_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                payload = loaded
        if completed.stderr.strip():
            payload.setdefault("stderr", completed.stderr.strip()[-4000:])
        return completed.returncode, payload

    def _application_resume_path(self, source_url: str) -> Path | None:
        """Return a local resume only for application surfaces that bind one.

        A BOSS job application consumes the resume already associated with the
        candidate profile. Its visible job-page control does not bind an
        arbitrary local file, so passing a path would make the request claim a
        delivery the controller cannot prove. The immutable, job-specific
        artifact is sent later only from the uniquely bound recruiter chat.
        """

        plugin = self.platform_service.plugin_registry.resolve_url(source_url)
        if plugin.name == "boss_jobs_candidate":
            return None
        return Path(self.config.resume_path) if self.config.resume_path else None

    def _current_assessment(self, opportunity_id: str):  # type: ignore[no-untyped-def]
        freshness = assessment_freshness(self.repository, opportunity_id)
        assessment = self.repository.get_assessment(opportunity_id)
        if assessment is not None and freshness["current"]:
            return assessment
        OpportunityAssessmentRefreshService(self.repository).refresh(
            opportunity_id
        )
        assessment = self.repository.get_assessment(opportunity_id)
        if assessment is None:
            raise RuntimeError("岗位评分刷新后仍不可用")
        return assessment

    def _assessment_blocker(self, assessment) -> str:  # type: ignore[no-untyped-def]
        # The user-facing master switch enables broad outreach. In that mode,
        # score, experience-depth, age/year and company-risk findings remain in
        # the analysis as advisory evidence, but they do not veto an otherwise
        # current, sourced job. Listing validity, truthful candidate content,
        # platform confirmation and deduplication are still enforced downstream.
        if self.config.master_external_automation_enabled:
            return ""
        settings = self.repository.load_scoring_settings()
        application_lane, application_lane_reasons = effective_application_lane(
            assessment,
            settings,
        )
        if application_lane != "primary":
            lane_label = {
                "stretch": "冲刺",
                "hold": "暂缓",
                "excluded": "排除",
                "legacy": "待刷新",
            }.get(application_lane, application_lane)
            return (
                f"投递策略为{lane_label}，默认不进入无人值守自动投递："
                + "；".join(
                    application_lane_reasons[:6]
                    or ["需人工逐岗位复核"]
                )
            )
        gate_state, reasons = effective_assessment_gate(
            assessment,
            settings,
        )
        if gate_state != "pass":
            return (
                "五项单项及格线未全部通过："
                + (
                    "；".join(dict.fromkeys(reasons[:8]))
                    if reasons
                    else gate_state
                )
            )
        if assessment.total_score < self.config.minimum_total_score:
            return (
                f"综合分{assessment.total_score}低于自动阈值"
                f"{self.config.minimum_total_score}"
            )
        if assessment.fit_score < self.config.minimum_fit_score:
            return (
                f"匹配分{assessment.fit_score}低于自动阈值"
                f"{self.config.minimum_fit_score}"
            )
        if len(assessment.blocking_gaps) > self.config.maximum_blocking_gaps:
            return (
                f"存在{len(assessment.blocking_gaps)}个阻断缺口，"
                f"自动阈值为{self.config.maximum_blocking_gaps}"
            )
        return ""

    @staticmethod
    def _application_cooldown_after_claim(
        work_result: dict[str, object],
        *,
        configured_seconds: int,
    ) -> int:
        """Throttle only claims that actually crossed the platform-write boundary.

        Evaluation-only skips and local readiness failures never touch BOSS, so
        applying the external-write cooldown to them needlessly stalls the
        serial queue.  Once the executor starts, the durable stage is advanced
        to ``external_execution``; an application followed by outreach advances
        it again to ``initial_outreach_request_ready``.  Both cases retain the
        configured safety interval.
        """

        stage = str(work_result.get("stage", "")).strip()
        if stage in {"external_execution", "initial_outreach_request_ready"}:
            return max(0, int(configured_seconds))
        return 0

    def enqueue_eligible_opportunities(
        self,
        *,
        review_required: bool = False,
    ) -> dict[str, int]:
        if not self._global_external_writes_enabled():
            return {"scanned": 0, "eligible": 0, "created": 0}
        campaigns = self.platform_service.list_automation_campaigns(
            include_inactive=False
        )
        if not campaigns:
            return {"scanned": 0, "eligible": 0, "created": 0}
        scanned = 0
        eligible = 0
        created = 0
        terminal_statuses = {
            ApplicationStatus.APPLIED,
            ApplicationStatus.HR_CHAT,
            ApplicationStatus.WRITTEN_TEST,
            ApplicationStatus.INTERVIEW,
            ApplicationStatus.REJECTED,
            ApplicationStatus.ARCHIVED,
            ApplicationStatus.OFFER,
        }
        opportunities = sorted(
            self.repository.list_opportunities(),
            key=lambda value: (
                recruiter_activity_signal(value).score,
                recruiter_activity_signal(value).fresh,
                bool(value.recruiter_activity_text),
                value.recruiter_activity_observed_at,
            ),
            reverse=True,
        )
        for opportunity in opportunities:
            if created >= self.config.maximum_enqueue_per_tick:
                break
            scanned += 1
            if (
                opportunity.status in terminal_statuses
                or not opportunity.source_url
                or opportunity.data_quality_state == "stale"
                or not is_recommendation_eligible_listing_status(
                    opportunity.listing_status
                )
            ):
                continue
            plugin = self.platform_service.plugin_registry.resolve_url(
                opportunity.source_url
            )
            if plugin is None:
                continue
            campaign = next(
                (
                    value
                    for value in campaigns
                    if value["pluginName"] == plugin.name
                    and self.platform_service.approval_store.find_matching_automation_campaign(
                        plugin_name=plugin.name,
                        target_url=opportunity.source_url,
                        job_title=opportunity.job_title,
                        campaign_id=str(value["campaignId"]),
                        action_kind="application",
                    )
                    is not None
                ),
                None,
            )
            if campaign is None:
                continue
            if self.targeted_verification_service is not None:
                exact_attempt = self.targeted_verification_service.attempt_state(
                    opportunity.opportunity_id
                )
                if exact_attempt is not None and (
                    str(exact_attempt.get("status", "")) != "completed"
                    or str(exact_attempt.get("campaignId", ""))
                    != str(campaign["campaignId"])
                ):
                    continue
            assessment = self._current_assessment(opportunity.opportunity_id)
            if self._assessment_blocker(assessment):
                continue
            eligible += 1
            stable_target = (
                opportunity.source_external_id.strip()
                or opportunity.source_url.split("#", 1)[0]
                .split("?", 1)[0]
                .rstrip("/")
                or opportunity.opportunity_id
            )
            dedupe_key = self.store.work_dedupe_key(
                platform=plugin.name,
                account_scope="project_browser_profile:boss_jobs",
                stable_target=stable_target,
                action_kind="application",
                opportunity_id=opportunity.opportunity_id,
            )
            _, was_created = self.store.enqueue(
                opportunity_id=opportunity.opportunity_id,
                campaign_id=str(campaign["campaignId"]),
                dedupe_key=dedupe_key,
                business_key=dedupe_key,
                priority=assessment.total_score,
                initial_status=(
                    "awaiting_human_approval"
                    if review_required
                    else "pending"
                ),
            )
            created += int(was_created)
        return {"scanned": scanned, "eligible": eligible, "created": created}

    @staticmethod
    def _atomic_write_json(path: Path, payload: dict[str, object]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(path.suffix + ".tmp")
        temporary.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        temporary.replace(path)

    def _latest_or_create_draft(self, opportunity_id: str) -> str:
        draft_service = ApplicationDraftService(self.repository)
        drafts = draft_service.list(opportunity_id)
        if drafts:
            latest = drafts[0]
            current_fields = (
                "contentCurrent",
                "sourceCurrent",
                "profileCurrent",
                "analysisContextCurrent",
                "resumeRevisionCurrent",
            )
            if all(latest.get(field) is True for field in current_fields):
                return str(latest["draft_id"])
        created = draft_service.create(
            opportunity_id,
            advisory_only_constraints=(
                self.config.master_external_automation_enabled
            ),
        )
        return str(created["draft_id"])

    def _ensure_master_automation_campaign(self) -> dict[str, object]:
        """Keep one internal wildcard campaign behind the single master switch.

        Campaign rows remain useful for quotas, deduplication and audit binding,
        but are no longer an independent user-facing control. A short-lived row
        is renewed while the master switch remains on and the global interlock is
        open; turning the switch off pauses every row immediately.
        """

        if (
            not self.config.master_external_automation_enabled
            or not self._global_external_writes_enabled()
        ):
            return {"status": "disabled"}
        active = self.platform_service.list_automation_campaigns(
            include_inactive=False
        )
        now = datetime.now(timezone.utc)
        bounded_campaigns = [
            campaign
            for campaign in active
            if campaign.get("pluginName") == "boss_jobs_candidate"
            and "*" not in list(campaign.get("jobTitleTerms", []))
        ]
        if bounded_campaigns:
            # An operator-created exact campaign is intentionally narrower than
            # the master wildcard.  Do not add a wildcard beside it: the exact
            # verifier and enqueue scan must remain bound to that campaign.
            return {
                "status": "bounded_active",
                "campaignIds": [
                    str(campaign.get("campaignId", ""))
                    for campaign in bounded_campaigns
                ],
            }
        for campaign in active:
            terms = list(campaign.get("jobTitleTerms", []))
            try:
                expiry = datetime.fromisoformat(
                    str(campaign.get("expiresAt", "")).replace("Z", "+00:00")
                )
            except ValueError:
                continue
            if (
                campaign.get("pluginName") == "boss_jobs_candidate"
                and "*" in terms
                and expiry > now + timedelta(hours=1)
                and int(campaign.get("reservedApplications", 0))
                < int(campaign.get("maxApplications", 0))
                and int(campaign.get("reservedHrMessages", 0))
                < int(campaign.get("maxHrMessages", 0))
            ):
                return {
                    "status": "active",
                    "campaignId": str(campaign.get("campaignId", "")),
                }
        campaign = self.platform_service.approval_store.create_automation_campaign(
            plugin_name="boss_jobs_candidate",
            allowed_domain="zhipin.com",
            job_title_terms=["*"],
            expires_at=(now + timedelta(hours=48)).isoformat(),
            max_applications=200,
            max_hr_messages=500,
        )
        return {
            "status": "created",
            "campaignId": str(campaign.get("campaignId", "")),
        }

    def _external_write_status(self) -> dict[str, object]:
        try:
            return self.platform_service.approval_store.external_write_status()
        except Exception as exc:
            return {
                "globalExternalWritesEnabled": False,
                "globalInterlockState": "unavailable_fail_closed",
                "reason": type(exc).__name__,
            }

    def _global_external_writes_enabled(self) -> bool:
        return self._external_write_status().get(
            "globalExternalWritesEnabled"
        ) is True

    def _record_application_success(
        self,
        item: CandidateAutomationWorkItem,
    ) -> None:
        marker = f"[candidate_automation_outcome:{item.work_item_id}]"
        opportunity = self.repository.get_opportunity(item.opportunity_id)
        if opportunity is None:
            raise ValueError("已确认投递关联岗位不存在")
        if opportunity.status not in {
            ApplicationStatus.HR_CHAT,
            ApplicationStatus.WRITTEN_TEST,
            ApplicationStatus.INTERVIEW,
            ApplicationStatus.OFFER,
            ApplicationStatus.REJECTED,
            ApplicationStatus.ARCHIVED,
        }:
            opportunity.status = ApplicationStatus.APPLIED
            self.repository.upsert_opportunity(opportunity)
        existing_events = self.repository.list_events(item.opportunity_id)
        if not any(
            event.event_type == "application_submitted" and marker in event.note
            for event in existing_events
        ):
            self.repository.add_event(
                item.opportunity_id,
                "application_submitted",
                "候选人全天自动化：招聘平台页面明确确认投递成功"
                f" {marker}",
            )

    def _record_initial_outreach_success(
        self,
        item: CandidateAutomationWorkItem,
        *,
        request: dict[str, Any],
        result: dict[str, Any],
    ) -> None:
        opportunity = self.repository.get_opportunity(item.opportunity_id)
        if opportunity is None:
            raise ValueError("已确认首次沟通关联岗位不存在")
        desktop_binding = request.get("desktopBinding")
        binding = desktop_binding if isinstance(desktop_binding, dict) else {}
        submission = result.get("submission")
        submission_payload = submission if isinstance(submission, dict) else {}
        local_record = result.get("localConversationRecord")
        local_payload = local_record if isinstance(local_record, dict) else {}
        if local_payload.get("status") != "recorded":
            self.store.record_confirmed_outgoing_message(
                conversation_id=str(
                    binding.get(
                        "conversationId",
                        f"initial_outreach:{item.opportunity_id}",
                    )
                ),
                opportunity_id=item.opportunity_id,
                recruiter_name=str(binding.get("recruiterName", "")),
                company_name=str(binding.get("companyName", opportunity.company_name)),
                job_title=str(binding.get("jobTitle", opportunity.job_title)),
                message_text=str(request.get("expectedOutcomeText", "")),
                platform_confirmation_ref=str(
                    submission_payload.get("executionPreviewId", "")
                    or f"executor_confirmed:{item.work_item_id}:initial_outreach"
                ),
                action_type="first_outreach",
                platform_id=str(binding.get("platformId", "boss_jobs_candidate")),
                account_scope=str(binding.get("accountScope", "")),
            )
        if opportunity.status not in {
            ApplicationStatus.WRITTEN_TEST,
            ApplicationStatus.INTERVIEW,
            ApplicationStatus.OFFER,
            ApplicationStatus.REJECTED,
            ApplicationStatus.ARCHIVED,
        }:
            opportunity.status = ApplicationStatus.HR_CHAT
            self.repository.upsert_opportunity(opportunity)
        marker = f"[candidate_initial_outreach_outcome:{item.work_item_id}]"
        existing_events = self.repository.list_events(item.opportunity_id)
        if not any(
            event.event_type == "candidate_initial_outreach_sent"
            and marker in event.note
            for event in existing_events
        ):
            self.repository.add_event(
                item.opportunity_id,
                "candidate_initial_outreach_sent",
                "招聘平台页面明确确认首次沟通发送成功 " + marker,
            )

    def _attempt_application_reconciliation(
        self,
        item: CandidateAutomationWorkItem,
    ) -> dict[str, object]:
        try:
            self._record_application_success(item)
            return self.store.resolve_work_reconciliation(
                item.work_item_id,
                outcome="招聘平台页面明确确认执行成功，本地职业进度已完成对账",
            ).to_dict()
        except Exception as exc:
            return self.store.record_work_reconciliation_failure(
                item.work_item_id,
                f"career_writeback_failed:{type(exc).__name__}:{exc}",
            ).to_dict()

    def _attempt_reply_reconciliation(
        self,
        item: dict[str, object],
    ) -> dict[str, object]:
        reply_id = str(item["reply_id"])
        opportunity_id = str(item["opportunity_id"])
        marker = f"[candidate_reply_outcome:{reply_id}]"
        try:
            if self.repository.get_opportunity(opportunity_id) is None:
                raise ValueError("待对账HR回复关联岗位不存在")
            existing_events = self.repository.list_events(opportunity_id)
            if not any(
                event.event_type == "candidate_hr_reply_sent"
                and marker in event.note
                for event in existing_events
            ):
                self.repository.add_event(
                    opportunity_id,
                    "candidate_hr_reply_sent",
                    f"{str(item['reply_text'])} {marker}",
                )
            interview_decider = (
                getattr(
                    self.reply_queue_service,
                    "interview_reply_decider",
                    None,
                )
                if self.reply_queue_service is not None
                else None
            )
            reconcile_interview = getattr(
                interview_decider,
                "reconcile_after_platform_confirmation",
                None,
            )
            if callable(reconcile_interview):
                interview_result = reconcile_interview(
                    reply_id,
                    platform_confirmation_ref=f"candidate_reply:{reply_id}",
                )
                if interview_result.get("requiresUser") is True:
                    self.repository.add_event(
                        opportunity_id,
                        "interview_calendar_reconciliation_required",
                        "面试回复已由平台确认发送，但日历状态变化，需要人工对账 "
                        + marker,
                    )
            attachment_resolver = self.reply_execution_service.attachment_resolver
            mark_sent = getattr(
                attachment_resolver,
                "mark_reply_sent_confirmed",
                None,
            )
            if callable(mark_sent):
                mark_sent(
                    reply_id,
                    platform_confirmation_ref=f"candidate_reply:{reply_id}",
                )
            return self.store.resolve_reply_reconciliation(
                reply_id,
                reason="招聘平台页面明确确认消息发送成功，本地职业事件已完成对账",
            )
        except Exception as exc:
            return self.store.record_reply_reconciliation_failure(
                reply_id,
                f"career_writeback_failed:{type(exc).__name__}:{exc}",
            )

    def reconcile_pending_outcomes(self, *, limit: int = 100) -> dict[str, int]:
        application_items = self.store.list_work_reconciliation_pending(limit)
        reply_items = self.store.list_reply_reconciliation_pending(limit)
        application_resolved = 0
        reply_resolved = 0
        for item in application_items:
            result = self._attempt_application_reconciliation(item)
            application_resolved += int(result["status"] == "completed")
        for item in reply_items:
            result = self._attempt_reply_reconciliation(item)
            reply_resolved += int(result["status"] == "sent")
        return {
            "applicationPending": len(application_items) - application_resolved,
            "applicationResolved": application_resolved,
            "replyPending": len(reply_items) - reply_resolved,
            "replyResolved": reply_resolved,
        }

    def execute_claim(
        self,
        item: CandidateAutomationWorkItem,
        claim_token: str,
    ) -> dict[str, object]:
        if not self._global_external_writes_enabled():
            return self.store.finish_claim(
                item.work_item_id,
                claim_token,
                status="cooldown",
                outcome="真实外部写入总锁已关闭，未启动执行器",
                retry_delay_seconds=60,
            ).to_dict()
        opportunity = self.repository.get_opportunity(item.opportunity_id)
        if opportunity is None:
            finished = self.store.finish_claim(
                item.work_item_id,
                claim_token,
                status="skipped",
                outcome="岗位已经不存在",
            )
            return finished.to_dict()
        if opportunity.status in {
            ApplicationStatus.APPLIED,
            ApplicationStatus.HR_CHAT,
            ApplicationStatus.WRITTEN_TEST,
            ApplicationStatus.INTERVIEW,
            ApplicationStatus.OFFER,
            ApplicationStatus.REJECTED,
            ApplicationStatus.ARCHIVED,
        }:
            finished = self.store.finish_claim(
                item.work_item_id,
                claim_token,
                status="skipped",
                outcome=f"岗位已经进入{opportunity.status.value}阶段，不再自动投递",
            )
            return finished.to_dict()
        application_policy = evaluate_candidate_application_policy(
            opportunity,
            self.repository.load_profile(),
        )
        if not application_policy.allowed:
            return self.store.finish_claim(
                item.work_item_id,
                claim_token,
                status="skipped",
                outcome=application_policy.reason,
            ).to_dict()
        campaign = self.platform_service.approval_store.find_matching_automation_campaign(
            plugin_name=(
                self.platform_service.plugin_registry.resolve_url(
                    opportunity.source_url
                ).name
                if self.platform_service.plugin_registry.resolve_url(
                    opportunity.source_url
                )
                is not None
                else ""
            ),
            target_url=opportunity.source_url,
            job_title=opportunity.job_title,
            campaign_id=item.campaign_id,
            action_kind="application",
        )
        if campaign is None:
            finished = self.store.finish_claim(
                item.work_item_id,
                claim_token,
                status="skipped",
                outcome="自动授权已暂停、过期、额度耗尽或不再匹配",
            )
            return finished.to_dict()
        outreach_package = (
            load_current_company_specific_outreach(
                self.repository,
                item.opportunity_id,
            )
            if self.config.master_external_automation_enabled
            else None
        )
        if self.config.master_external_automation_enabled and outreach_package is None:
            return self.store.finish_claim(
                item.work_item_id,
                claim_token,
                status="manual_review",
                outcome=(
                    "逐公司研究包尚未通过质量门：需要当前精确JD、公司主来源、"
                    "未来工作对象、源码证据映射和分段首聊；未启动外部写入"
                ),
            ).to_dict()
        outreach_blocker = part_time_outreach_blocker(
            opportunity,
            outreach_package,
        )
        if outreach_blocker:
            return self.store.finish_claim(
                item.work_item_id,
                claim_token,
                status="manual_review",
                outcome=outreach_blocker,
            ).to_dict()
        assessment = self._current_assessment(item.opportunity_id)
        blocker = self._assessment_blocker(assessment)
        if blocker:
            finished = self.store.finish_claim(
                item.work_item_id,
                claim_token,
                status="skipped",
                outcome=blocker,
            )
            return finished.to_dict()
        readiness = ApplicationReadinessService(self.repository).evaluate(
            item.opportunity_id,
            advisory_only_constraints=(
                self.config.master_external_automation_enabled
            ),
        )
        if not readiness["draftReady"]:
            finished = self.store.finish_claim(
                item.work_item_id,
                claim_token,
                status="manual_review",
                outcome="自动草稿前置条件不足",
                error="；".join(str(value) for value in readiness["blockers"]),
            )
            return finished.to_dict()
        try:
            draft_id = self._latest_or_create_draft(item.opportunity_id)
            opportunity = self.repository.get_opportunity(item.opportunity_id)
            if opportunity is None:
                raise ValueError("投递岗位不存在")
            # BOSS's exact-job application control uses the candidate profile
            # and does not expose a bound local-file upload at that surface.
            # Supplying a PDF here previously routed the action to a second AI
            # browser without a proven attachment receipt.  Keep application
            # submission on the stable visible controller and deliver the
            # immutable job-specific PDF only in a uniquely bound HR chat.
            resume_path = self._application_resume_path(opportunity.source_url)
            request = self.platform_service.create(
                draft_id,
                resume_path=resume_path,
                automation_campaign_id=item.campaign_id,
            )
        except (PermissionError, PlatformPluginValidationError, ValueError) as exc:
            return self.store.finish_claim(
                item.work_item_id,
                claim_token,
                status="manual_review",
                outcome="投递执行请求未通过本地绑定校验，未启动外部写入",
                error=str(exc),
            ).to_dict()
        request_path = self.runtime_directory / "requests" / (
            f"{item.work_item_id}.json"
        )
        result_path = self.runtime_directory / "results" / (
            f"{item.work_item_id}.json"
        )
        self._atomic_write_json(request_path, request)
        self.store.update_claim(
            item.work_item_id,
            claim_token,
            stage="request_ready",
            request_path=str(request_path),
            result_path=str(result_path),
        )
        if not self.config.execution_enabled:
            finished = self.store.finish_claim(
                item.work_item_id,
                claim_token,
                status="manual_review",
                outcome="自动请求已生成，真实执行总开关保持关闭",
            )
            return finished.to_dict()
        if not self._global_external_writes_enabled():
            return self.store.finish_claim(
                item.work_item_id,
                claim_token,
                status="cooldown",
                outcome="真实外部写入总锁已关闭，执行器未启动",
                retry_delay_seconds=60,
            ).to_dict()
        self.store.update_claim(
            item.work_item_id,
            claim_token,
            stage="external_execution",
            external_started=True,
        )
        try:
            return_code, result = self.executor(request_path, result_path)
        except Exception as exc:
            finished = self.store.finish_claim(
                item.work_item_id,
                claim_token,
                status="manual_review",
                outcome="外部执行启动后发生异常，禁止自动重试",
                error=str(exc),
            )
            return finished.to_dict()
        submission = result.get("submission")
        submission_status = (
            str(submission.get("status", ""))
            if isinstance(submission, dict)
            else ""
        )
        if return_code == 0 and submission_status == "succeeded":
            try:
                self._record_application_success(item)
            except Exception:
                pending = self.store.finish_claim(
                    item.work_item_id,
                    claim_token,
                    status="reconciliation_pending",
                    outcome="招聘平台页面明确确认投递成功，等待本地职业进度对账",
                )
                return self._attempt_application_reconciliation(pending)

            try:
                outreach_request = (
                    self.reply_execution_service.create_initial_outreach_request(
                        draft_id,
                        campaign_id=item.campaign_id,
                    )
                )
            except Exception as exc:
                return self.store.finish_claim(
                    item.work_item_id,
                    claim_token,
                    status="manual_review",
                    outcome=(
                        "投递已由招聘平台明确确认；首次沟通请求未通过本地绑定校验，"
                        "未发送且禁止自动重试"
                    ),
                    error=str(exc),
                ).to_dict()

            outreach_request_path = (
                self.runtime_directory
                / "initial_outreach_requests"
                / f"{item.work_item_id}.json"
            )
            outreach_result_path = (
                self.runtime_directory
                / "initial_outreach_results"
                / f"{item.work_item_id}.json"
            )
            self._atomic_write_json(outreach_request_path, outreach_request)
            self.store.update_claim(
                item.work_item_id,
                claim_token,
                stage="initial_outreach_request_ready",
                request_path=str(outreach_request_path),
                result_path=str(outreach_result_path),
            )
            if not self._global_external_writes_enabled():
                return self.store.finish_claim(
                    item.work_item_id,
                    claim_token,
                    status="manual_review",
                    outcome=(
                        "投递已由招聘平台明确确认；总开关在首次沟通前关闭，"
                        "消息未发送且禁止自动重试"
                    ),
                ).to_dict()
            try:
                outreach_return_code, outreach_result = self.executor(
                    outreach_request_path,
                    outreach_result_path,
                )
            except Exception as exc:
                return self.store.finish_claim(
                    item.work_item_id,
                    claim_token,
                    status="manual_review",
                    outcome=(
                        "投递已由招聘平台明确确认；首次沟通执行异常，"
                        "结果未确认且禁止自动重试"
                    ),
                    error=str(exc),
                ).to_dict()
            outreach_submission = outreach_result.get("submission")
            outreach_status = (
                str(outreach_submission.get("status", ""))
                if isinstance(outreach_submission, dict)
                else ""
            )
            if outreach_return_code == 0 and outreach_status == "succeeded":
                try:
                    self._record_initial_outreach_success(
                        item,
                        request=outreach_request,
                        result=outreach_result,
                    )
                except Exception as exc:
                    return self.store.finish_claim(
                        item.work_item_id,
                        claim_token,
                        status="manual_review",
                        outcome=(
                            "投递和首次沟通均由招聘平台明确确认；"
                            "本地首次沟通对账失败，禁止自动重试"
                        ),
                        error=str(exc),
                    ).to_dict()
                return self.store.finish_claim(
                    item.work_item_id,
                    claim_token,
                    status="completed",
                    outcome="招聘平台明确确认投递和首次沟通均已成功",
                ).to_dict()
            return self.store.finish_claim(
                item.work_item_id,
                claim_token,
                status="manual_review",
                outcome=(
                    "投递已由招聘平台明确确认；首次沟通未得到页面明确确认，"
                    "禁止自动重试"
                ),
                error=str(outreach_result.get("submission", outreach_result))[:2000],
            ).to_dict()
        if return_code == 6:
            finished = self.store.finish_claim(
                item.work_item_id,
                claim_token,
                status="skipped",
                outcome="自动授权未覆盖当前最终动作",
                error=str(result.get("automation", "")),
            )
            return finished.to_dict()
        finished = self.store.finish_claim(
            item.work_item_id,
            claim_token,
            status="manual_review",
            outcome="执行结果未得到页面明确确认，禁止自动重试",
            error=str(result.get("submission", result))[:2000],
        )
        return finished.to_dict()

    def execute_reply_claim(
        self,
        item: dict[str, object],
        claim_token: str,
    ) -> dict[str, object]:
        reply_id = str(item["reply_id"])
        if not self._global_external_writes_enabled():
            return self.store.finish_reply_claim(
                reply_id,
                claim_token,
                status="ready_for_automation",
                reason="真实外部写入总锁已关闭，HR回复未启动执行器",
            )
        if (
            item["trigger_message_fingerprint"]
            != item["last_message_fingerprint"]
        ):
            return self.store.finish_reply_claim(
                reply_id,
                claim_token,
                status="superseded",
                reason="招聘者已经发来更新消息，旧回复未发送",
            )
        try:
            request = self.reply_execution_service.create_request(reply_id)
        except Exception as exc:
            return self.store.finish_reply_claim(
                reply_id,
                claim_token,
                status="manual_review",
                reason=f"HR回复执行请求无法安全生成：{exc}",
            )
        interview_decider = (
            getattr(
                self.reply_queue_service,
                "interview_reply_decider",
                None,
            )
            if self.reply_queue_service is not None
            else None
        )
        revalidate_interview = getattr(
            interview_decider,
            "revalidate_before_send",
            None,
        )
        if callable(revalidate_interview):
            decision = revalidate_interview(reply_id)
            if (
                decision.get("applicable") is True
                and decision.get("allowed") is not True
            ):
                return self.store.finish_reply_claim(
                    reply_id,
                    claim_token,
                    status="manual_review",
                    reason=(
                        "面试回复进入外部发送前，用户排期策略、日历或"
                        "HR提议已经变化，未发送"
                    ),
                )
        request_path = self.runtime_directory / "reply_requests" / (
            f"{reply_id}.json"
        )
        result_path = self.runtime_directory / "reply_results" / (
            f"{reply_id}.json"
        )
        self._atomic_write_json(request_path, request)
        self.store.update_reply_claim(
            reply_id,
            claim_token,
            request_path=str(request_path),
            result_path=str(result_path),
        )
        if not self._global_external_writes_enabled():
            return self.store.finish_reply_claim(
                reply_id,
                claim_token,
                status="ready_for_automation",
                reason="真实外部写入总锁已关闭，HR回复未启动执行器",
            )
        self.store.update_reply_claim(
            reply_id,
            claim_token,
            external_started=True,
        )
        try:
            return_code, result = self.executor(request_path, result_path)
        except Exception as exc:
            mark_unknown = getattr(
                self.reply_execution_service.attachment_resolver,
                "mark_reply_unknown",
                None,
            )
            if callable(mark_unknown):
                mark_unknown(reply_id)
            mark_interview_unknown = getattr(
                interview_decider,
                "mark_unknown",
                None,
            )
            if callable(mark_interview_unknown):
                mark_interview_unknown(reply_id)
            return self.store.finish_reply_claim(
                reply_id,
                claim_token,
                status="manual_review",
                reason=f"HR消息外部执行启动后异常，禁止自动重试：{exc}",
            )
        submission = result.get("submission")
        submission_status = (
            str(submission.get("status", ""))
            if isinstance(submission, dict)
            else ""
        )
        if return_code == 0 and submission_status == "succeeded":
            pending = self.store.finish_reply_claim(
                reply_id,
                claim_token,
                status="reconciliation_pending",
                reason="招聘平台页面明确确认消息发送成功，等待本地职业事件对账",
            )
            return self._attempt_reply_reconciliation(pending)
        if return_code == 6:
            return self.store.finish_reply_claim(
                reply_id,
                claim_token,
                status="manual_review",
                reason=(
                    "HR消息自动授权或页面最终动作不再匹配，"
                    "未自动重试"
                ),
            )
        mark_unknown = getattr(
            self.reply_execution_service.attachment_resolver,
            "mark_reply_unknown",
            None,
        )
        if callable(mark_unknown):
            mark_unknown(reply_id)
        mark_interview_unknown = getattr(
            interview_decider,
            "mark_unknown",
            None,
        )
        if callable(mark_interview_unknown):
            mark_interview_unknown(reply_id)
        return self.store.finish_reply_claim(
            reply_id,
            claim_token,
            status="manual_review",
            reason=(
                "HR消息执行结果没有得到页面明确确认，"
                "禁止自动重试"
            ),
        )

    def run_tick(self) -> dict[str, object]:
        reconciliation = self.reconcile_pending_outcomes()
        external_write_status = self._external_write_status()
        inbound_attention = self.store.inbound_attention_summary()
        runtime = self.store.runtime_status()
        if not runtime["enabled"] or runtime["paused"]:
            return {
                "status": "paused",
                "runtime": runtime,
                "externalWriteInterlock": external_write_status,
                "reconciliation": reconciliation,
                "discovery": {},
                "inbox": {},
                "communicationBridge": {},
                "passiveJobs": {},
                "research": {},
                "recruiterActivity": {},
                "replies": {},
                "enqueue": {},
                "work": None,
                "replyWork": None,
                "inboundAttention": inbound_attention,
                "masterCampaign": {"status": "disabled"},
            }
        try:
            master_campaign = self._ensure_master_automation_campaign()
        except Exception as exc:
            master_campaign = {
                "status": "failed",
                "reason": f"{type(exc).__name__}: {exc}",
            }
        discovery_result: dict[str, object] = {}
        inbox_result: dict[str, object] = {}
        communication_bridge_result: dict[str, object] = {}
        passive_job_result: dict[str, object] = {}
        research_result: dict[str, object] = {}
        recruiter_activity_result: dict[str, object] = {}
        reply_result: dict[str, int] = {}
        claimed_reply = None
        reply_work_result = None
        exact_campaign_target_present = False
        if self.config.inbox_sync_enabled and self.inbox_sync is not None:
            try:
                inbox_result = self.inbox_sync()
            except (BossLoginRequired, BossVerificationRequired) as exc:
                inbox_result = {
                    "status": "manual_action_required",
                    "reason": str(exc),
                }
            except Exception as exc:
                inbox_result = {"status": "failed", "reason": str(exc)}
        try:
            communication_bridge_result = (
                self.communication_execution_bridge.sync_pending(limit=100)
            )
        except Exception as exc:
            communication_bridge_result = {
                "status": "failed",
                "reason": str(exc),
                "externalWrite": False,
            }
        inbound_attention = self.store.inbound_attention_summary()
        preempt_outbound = bool(inbound_attention.get("preemptOutbound"))
        # Recruiter messages are prepared and, when safely eligible, executed
        # before any ordinary discovery or application work.  Public research
        # remains an independent read lane and can continue later in the tick.
        if self.reply_queue_service is not None:
            self.reply_queue_service.allow_grounded_professional_automation = (
                self.config.grounded_professional_replies_enabled
            )
            reply_result = self.reply_queue_service.prepare_pending()
        reply_execution_allowed = bool(
            self.config.execution_enabled
            and external_write_status.get("globalExternalWritesEnabled") is True
            and self.config.execution_mode
            in {"semi_automatic", "automatic_with_review", "full_automatic"}
            and self.config.hr_reply_execution_enabled
        )
        claimed_reply = (
            self.store.claim_next_reply() if reply_execution_allowed else None
        )
        if claimed_reply is not None:
            reply_work_result = self.execute_reply_claim(*claimed_reply)
        if self.passive_job_sync is not None and not preempt_outbound:
            try:
                passive_job_result = self.passive_job_sync()
            except Exception as exc:
                passive_job_result = {"status": "failed", "reason": str(exc)}
        elif self.passive_job_sync is not None:
            passive_job_result = {
                "status": "preempted_by_inbound_reply",
                "reason": str(inbound_attention.get("reason", "")),
            }
        if (
            self.config.discovery_enabled
            and self.discovery_service is not None
            and not preempt_outbound
        ):
            subsystem_name = "boss_job_discovery"
            platform_gate_name = "boss_platform_active_browser"
            subsystem_health = self.store.list_subsystem_health()
            exact_campaign_target_present = bool(
                self.targeted_verification_service is not None
                and self.targeted_verification_service.has_matching_target()
            )
            if not self.store.subsystem_ready(platform_gate_name):
                health = subsystem_health[platform_gate_name]
                discovery_result = {
                    "status": "cooldown",
                    "reason": (
                        health["lastError"]
                        or "BOSS主动浏览器通道处于统一安全熔断期"
                    ),
                    "nextAttemptAt": health["nextAttemptAt"],
                }
            else:
                has_exact_campaign_target = exact_campaign_target_present
                schedule = self.store.subsystem_schedule(
                    subsystem_name,
                    minimum_interval_seconds=(
                        self.config.discovery_minimum_interval_seconds
                    ),
                    jitter_seconds=self.config.schedule_jitter_seconds,
                )
                if not schedule["due"] and not has_exact_campaign_target:
                    health = subsystem_health.get(subsystem_name, {})
                    cooling_down = health.get("status") in {
                        "cooldown",
                        "manual_action_required",
                    }
                    discovery_result = {
                        "status": "cooldown" if cooling_down else "scheduled",
                        "reason": (
                            health.get("lastError")
                            if cooling_down
                            else "等待下一次低频只读岗位探索窗口"
                        ),
                        "nextAttemptAt": schedule["nextAttemptAt"],
                    }
                else:
                    try:
                        with self.boss_access_controller.read_session(
                            entry_point=(
                                "candidate_automation:exact_job_verification"
                                if has_exact_campaign_target
                                else "candidate_automation:job_discovery"
                            ),
                            operation_kind=(
                                "exact_job_verification"
                                if has_exact_campaign_target
                                else "job_discovery"
                            ),
                        ):
                            if has_exact_campaign_target:
                                assert self.targeted_verification_service is not None
                                exact_result = (
                                    self.targeted_verification_service.execute_next(
                                        headless=not self.config.boss_browser_visible,
                                    )
                                )
                                discovery_result = {
                                    "mode": "campaign_exact_target",
                                    **exact_result.to_dict(),
                                }
                                discovery_completed = False
                            else:
                                result = self.discovery_service.execute_next(
                                    maximum_results=100,
                                    # The visible project browser is an ordinary
                                    # session, not a stealth or verification bypass.
                                    headless=not self.config.boss_browser_visible,
                                )
                                discovery_result = {
                                    "completed": result.completed,
                                    "detected": result.detected,
                                    "created": result.created,
                                    "updated": result.updated,
                                    "direction": result.direction,
                                }
                                discovery_completed = result.completed
                        self.store.record_subsystem_success(platform_gate_name)
                        if discovery_completed:
                            new_cycle = self.discovery_service.start_new_cycle()
                            discovery_result["nextCycle"] = new_cycle.cycle
                            self.store.record_subsystem_success(
                                subsystem_name,
                                next_attempt_after_seconds=(
                                    self.config.discovery_cycle_cooldown_seconds
                                ),
                            )
                        else:
                            self.store.record_subsystem_success(subsystem_name)
                    except (
                        BroadDiscoveryManualActionRequired,
                        BossLoginRequired,
                        BossVerificationRequired,
                    ) as exc:
                        health = self.store.record_subsystem_failure(
                            subsystem_name,
                            str(exc),
                            manual_action_required=True,
                            retry_after_seconds=(
                                self.config.platform_security_cooldown_seconds
                            ),
                        )
                        self.store.record_subsystem_failure(
                            platform_gate_name,
                            str(exc),
                            manual_action_required=True,
                            retry_after_seconds=(
                                self.config.platform_security_cooldown_seconds
                            ),
                        )
                        discovery_result = {
                            "status": "manual_action_required",
                            "reason": str(exc),
                            "nextAttemptAt": health["nextAttemptAt"],
                        }
                    except Exception as exc:
                        health = self.store.record_subsystem_failure(
                            subsystem_name,
                            str(exc),
                        )
                        discovery_result = {
                            "status": "failed",
                            "reason": str(exc),
                            "nextAttemptAt": health["nextAttemptAt"],
                        }
        elif self.config.discovery_enabled and self.discovery_service is not None:
            discovery_result = {
                "status": "preempted_by_inbound_reply",
                "reason": str(inbound_attention.get("reason", "")),
            }
        try:
            recruiter_activity_result = RecruiterActivityWorkflowService(
                self.repository,
                self.store,
            ).refresh_current()
        except Exception as exc:
            recruiter_activity_result = {
                "status": "failed",
                "reason": str(exc),
            }
        target_verification_failed = bool(
            exact_campaign_target_present
            and discovery_result.get("status")
            in {"failed", "manual_action_required", "cooldown"}
        )
        if self.research_execution is not None and exact_campaign_target_present:
            research_result = {
                "status": "deferred",
                "reason": "精确岗位周期只处理当前目标公司，不执行无关企业研究",
            }
        elif self.research_execution is not None:
            subsystem_name = "company_research_search"
            if not self.store.subsystem_ready(subsystem_name):
                health = self.store.list_subsystem_health()[subsystem_name]
                research_result = {
                    "status": "cooldown",
                    "reason": health["lastError"],
                    "nextAttemptAt": health["nextAttemptAt"],
                }
            else:
                try:
                    research_result = self.research_execution()
                    self.store.record_subsystem_success(subsystem_name)
                except Exception as exc:
                    health = self.store.record_subsystem_failure(
                        subsystem_name,
                        str(exc),
                    )
                    research_result = {
                        "status": "failed",
                        "reason": str(exc),
                        "nextAttemptAt": health["nextAttemptAt"],
                    }
        external_execution_allowed = bool(
            self.config.execution_enabled
            and external_write_status.get("globalExternalWritesEnabled") is True
            and not target_verification_failed
        )
        application_execution_allowed = bool(
            external_execution_allowed
            and not preempt_outbound
            and self.config.execution_mode
            in {"automatic_with_review", "full_automatic"}
        )
        enqueue_result = (
            self.enqueue_eligible_opportunities(
                review_required=(
                    self.config.execution_mode == "automatic_with_review"
                )
            )
            if application_execution_allowed
            else {"scanned": 0, "eligible": 0, "created": 0}
        )
        application_schedule = self.store.subsystem_schedule(
            "boss_application_execution",
            # The per-claim result below decides whether a platform write was
            # actually attempted.  Its explicit ``next_attempt_at`` is the
            # authoritative cooldown.  Reapplying the configured interval to
            # every successful local queue claim would make skipped/duplicate
            # work consume the same cooldown as a real BOSS write.
            minimum_interval_seconds=0,
            jitter_seconds=self.config.schedule_jitter_seconds,
        )
        claimed = (
            self.store.claim_next()
            if (
                application_execution_allowed
                and claimed_reply is None
                and application_schedule["due"] is True
            )
            else None
        )
        work_result = None
        if claimed is not None:
            work_result = self.execute_claim(*claimed)
            self.store.record_subsystem_success(
                "boss_application_execution",
                next_attempt_after_seconds=(
                    self._application_cooldown_after_claim(
                        work_result,
                        configured_seconds=(
                            self.config.application_minimum_interval_seconds
                        ),
                    )
                ),
            )
        health_errors: list[str] = []
        for label, value in (
            ("岗位探索", discovery_result),
            ("HR收件箱", inbox_result),
            ("沟通执行桥接", communication_bridge_result),
            ("浏览器岗位快照", passive_job_result),
            ("HR活跃度", recruiter_activity_result),
            ("企业研究", research_result),
        ):
            if value.get("status") in {
                "failed",
                "manual_action_required",
                "degraded",
                "cooldown",
            }:
                health_errors.append(
                    f"{label}：{value.get('reason', value.get('status', ''))}"
                )
        self.store.record_tick(error="；".join(health_errors))
        metrics: dict[str, object]
        try:
            CandidateConversionAttributionService(
                self.repository,
                self.store,
            ).sync_from_local_truth()
            metrics = CandidateAutomationAnalyticsService(
                self.repository,
                self.store,
            ).snapshot(record=True)
        except Exception as exc:
            metrics = {
                "status": "failed",
                "reason": str(exc),
            }
        pipeline = CandidatePipelineScheduler().snapshot(
            inbound_attention=self.store.inbound_attention_summary(),
            reply_queue=self.store.list_reply_queue(limit=1000),
            application_execution_allowed=application_execution_allowed,
            reply_execution_allowed=reply_execution_allowed,
            public_research_available=self.research_execution is not None,
            platform_navigation_available=(
                self.store.subsystem_ready("boss_platform_active_browser")
            ),
        )
        return {
            "status": "completed",
            "discovery": discovery_result,
            "inbox": inbox_result,
            "communicationBridge": communication_bridge_result,
            "passiveJobs": passive_job_result,
            "research": research_result,
            "recruiterActivity": recruiter_activity_result,
            "replies": reply_result,
            "enqueue": enqueue_result,
            "work": work_result,
            "replyWork": reply_work_result,
            "inboundAttention": self.store.inbound_attention_summary(),
            "metrics": metrics,
            "pipelines": pipeline,
            "externalWriteInterlock": external_write_status,
            "reconciliation": reconciliation,
            "runtime": self.store.runtime_status(),
            "masterCampaign": master_campaign,
        }

    def run_forever(self, *, maximum_ticks: int | None = None) -> dict[str, object]:
        owner_id = f"candidate_orchestrator_{uuid4().hex}"
        if not self.store.acquire_owner(owner_id, lease_seconds=120):
            raise RuntimeError("已有另一个候选人自动化进程正在运行")
        heartbeat_stop = threading.Event()
        heartbeat_lost = threading.Event()

        def keep_owner_lease() -> None:
            while not heartbeat_stop.wait(30):
                try:
                    renewed = self.store.heartbeat_owner(
                        owner_id,
                        lease_seconds=120,
                    )
                except Exception:
                    renewed = False
                if not renewed:
                    heartbeat_lost.set()
                    return

        heartbeat_thread = threading.Thread(
            target=keep_owner_lease,
            name="candidate_automation_owner_heartbeat",
            daemon=True,
        )
        heartbeat_thread.start()
        ticks = 0
        last_result: dict[str, object] = {}
        try:
            while maximum_ticks is None or ticks < maximum_ticks:
                if heartbeat_lost.is_set() or not self.store.heartbeat_owner(
                    owner_id,
                    lease_seconds=120,
                ):
                    raise RuntimeError("候选人自动化进程失去运行租约")
                if self.config_loader is not None:
                    refreshed = self.config_loader()
                    refreshed.validate()
                    self.config = refreshed
                try:
                    last_result = self.run_tick()
                except Exception as exc:
                    message = f"自动化周期异常，已暂停：{exc}"
                    self.store.record_tick(error=message)
                    self.store.set_runtime_state(
                        paused=True,
                        last_error=message,
                    )
                    last_result = {
                        "status": "failed",
                        "reason": str(exc),
                    }
                    ticks += 1
                    break
                ticks += 1
                runtime = self.store.runtime_status()
                if (
                    not runtime["enabled"]
                    or (
                        maximum_ticks is not None
                        and ticks >= maximum_ticks
                    )
                ):
                    break
                time.sleep(self.config.poll_seconds)
        finally:
            heartbeat_stop.set()
            heartbeat_thread.join(timeout=5)
            self.store.release_owner(owner_id)
        return {"ticks": ticks, "lastResult": last_result}
