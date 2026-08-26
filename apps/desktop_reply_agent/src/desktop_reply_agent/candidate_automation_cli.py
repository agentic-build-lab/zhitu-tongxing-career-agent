from __future__ import annotations

from dataclasses import asdict
from pathlib import Path
import argparse
import json
import os
import sys

from candidate_platform_plugins import PlatformExecutionApprovalStore
from candidate_platform_plugins import (
    BOSS_OWNER_VERIFIED_CONFIRMATION,
    BOSS_REOPEN_CONFIRMATION,
)

from .boss_job_adapter import (
    BossJobAdapter,
    BossLoginRequired,
    BossVerificationRequired,
)
from .boss_candidate_inbox import BossCandidateInboxPollingService
from .boss_platform_access import BossPlatformAccessController
from .boss_safety_center import (
    CODEX_MASTER_SWITCH_AUTHORIZATION,
    automation_scope,
)
from .boss_targeted_job_verification import BossTargetedJobVerificationService
from .boss_visible_job_adapter import BossVisibleJobAdapter
from .boss_visible_search_adapter import BossVisibleSearchAdapter
from .broad_job_discovery import BroadJobDiscoveryService
from .browser_automation import BrowserRuntime
from .browser_companion_sync import BrowserCompanionSyncService
from .candidate_automation_orchestrator import (
    CandidateAutomationConfig,
    CandidateAutomationOrchestrator,
)
from .candidate_automation_store import CandidateAutomationStore
from .candidate_automation_status_reader import CandidateAutomationStatusReader
from .candidate_automation_readiness import CandidateAutomationReadinessService
from .candidate_automation_analytics import CandidateAutomationAnalyticsService
from .candidate_inbox_sync import CandidateInboxSyncService
from .candidate_interview_reply_commitment import (
    CandidateInterviewReplyCommitmentService,
)
from .candidate_interview_schedule_repository import (
    CandidateInterviewScheduleRepository,
)
from .candidate_location_repository import CandidateLocationRepository
from .candidate_reply_queue import CandidateReplyQueueService
from .candidate_resume_delivery import (
    CandidateResumeDeliveryService,
    CandidateResumeDeliveryStore,
)
from .candidate_professional_reply import CandidateProfessionalReplyService
from .career_ai import CareerAiService
from .config import ApiKeyStore, ConfigRepository, app_data_directory
from .career_read_only_reader import CareerDatabaseReadOnlyReader
from .career_agent_gateway import CareerAgentGateway
from .career_store import CareerRepository
from .company_research_execution import (
    CompanyResearchExecutionService,
    create_company_search_provider,
)
from .company_research_source_matrix import (
    CompanyResearchCollectionService,
    CompanyResearchPlanningService,
    DEFAULT_RESEARCH_SOURCES,
)
from .company_research_v2_models import ResearchTopic
from .qichacha_labor_arbitration import QichachaLaborArbitrationProvider
from .platform_application_preview import PlatformApplicationPreviewService


DOCTOR_BLOCKED_EXIT_CODE = 2


def _serialize_json_for_stdout(
    payload: object,
    *,
    encoding: str | None = None,
) -> str:
    """Render valid JSON even when the Windows console uses a legacy code page."""
    rendered = json.dumps(payload, ensure_ascii=False, indent=2)
    stdout_encoding = encoding or getattr(sys.stdout, "encoding", None) or "utf-8"
    try:
        rendered.encode(stdout_encoding)
    except (LookupError, UnicodeEncodeError):
        # ASCII escapes keep the payload lossless and JSON-decodable on GBK/CP936.
        rendered = json.dumps(payload, ensure_ascii=True, indent=2)
    return rendered


def _print_json(payload: object) -> None:
    print(_serialize_json_for_stdout(payload))


def _doctor_exit_code(payload: dict[str, object]) -> int:
    status = str(payload.get("status", "")).strip().casefold()
    if status == "ready":
        return 0
    if status == "blocked":
        return DOCTOR_BLOCKED_EXIT_CODE
    raise RuntimeError(f"unexpected candidate automation doctor status: {status!r}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="候选人全天自动化控制器")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("status", help="查看运行状态、授权、队列和回复队列")
    commands.add_parser("doctor", help="离线检查全天自动化试用前置条件")
    commands.add_parser(
        "freeze-for-optimization",
        help="关闭全局外部写入、暂停运行并撤销所有活动租约与批准",
    )
    maintenance = commands.add_parser(
        "maintenance",
        help="预览或显式执行候选人自动化历史数据维护",
    )
    maintenance.add_argument("--retention-days", type=int, default=180)
    maintenance.add_argument("--apply", action="store_true")
    metrics = commands.add_parser("metrics", help="查看本地转化指标和优化建议")
    metrics.add_argument(
        "--record",
        action="store_true",
        help="记录或更新今天的指标快照",
    )
    reset_health = commands.add_parser(
        "reset-health",
        help="问题修复后清除指定通道的退避状态",
    )
    reset_health.add_argument("--subsystem")
    owner_verified = commands.add_parser(
        "boss-owner-verified",
        help="仅记录账号所有者已在官方客户端完成人工检查，不开放网络",
    )
    owner_verified.add_argument("--confirmation", required=True)
    owner_verified.add_argument("--note", required=True)
    reopen_boss = commands.add_parser(
        "boss-reopen-safety-gate",
        help="在所有者确认后单独重新开放系统安全门，不启用主动浏览器",
    )
    reopen_boss.add_argument("--confirmation", required=True)
    reopen_boss.add_argument("--note", required=True)
    commands.add_parser("enable", help="启用控制器但保持暂停")
    commands.add_parser("resume", help="恢复已经启用的控制器")
    commands.add_parser("pause", help="暂停新任务和新外部动作")
    commands.add_parser("disable", help="禁用并暂停控制器")
    recover_read_access = commands.add_parser(
        "recover-orphaned-boss-read-access",
        help="在确认原只读进程已不存在后，终结其精确账本记录和租约",
    )
    recover_read_access.add_argument("--access-id", required=True)
    recover_read_access.add_argument("--confirmation", required=True)
    recover_read_access.add_argument("--note", required=True)
    master_switch = commands.add_parser(
        "master-switch",
        help="Turn the sole audited external-automation switch on or off",
    )
    master_switch.add_argument("state", choices=("on", "off"))
    master_switch.add_argument("--authorization", required=True)
    master_switch.add_argument("--note", required=True)
    part_time_scope = commands.add_parser(
        "scope-part-time-zhilian",
        help=(
            "While the master switch is off, bind it to part-time Zhaopin "
            "applications only; this performs no platform request"
        ),
    )
    part_time_scope.add_argument("--authorization", required=True)
    part_time_scope.add_argument("--note", required=True)
    boss_scope = commands.add_parser(
        "scope-boss",
        help=(
            "While the master switch is off, bind it to serial BOSS "
            "applications and grounded messages; this performs no platform request"
        ),
    )
    boss_scope.add_argument("--authorization", required=True)
    boss_scope.add_argument("--note", required=True)
    configure = commands.add_parser("configure", help="更新自动化阈值和总开关")
    configure.add_argument("--minimum-total-score", type=int)
    configure.add_argument("--minimum-fit-score", type=int)
    configure.add_argument("--maximum-blocking-gaps", type=int)
    configure.add_argument("--maximum-enqueue-per-tick", type=int)
    configure.add_argument(
        "--execution-mode",
        choices=("semi_automatic", "full_automatic"),
    )
    configure.add_argument("--poll-seconds", type=int)
    configure.add_argument("--project-browser-inbox-minutes", type=int)
    configure.add_argument("--discovery-minutes", type=int)
    configure.add_argument("--discovery-cycle-hours", type=int)
    configure.add_argument("--schedule-jitter-seconds", type=int)
    configure.add_argument("--platform-security-cooldown-minutes", type=int)
    boss_browser_mode = configure.add_mutually_exclusive_group()
    boss_browser_mode.add_argument(
        "--visible-boss-browser",
        action="store_true",
        help="使用项目专用的普通可见Chrome处理BOSS发现、收件箱和外部执行",
    )
    boss_browser_mode.add_argument(
        "--headless-boss-browser",
        action="store_true",
        help="使用无界面浏览器处理BOSS发现和收件箱（可能被平台限制）",
    )
    configure.add_argument("--resume", type=Path)
    configure.add_argument(
        "--allow-external-actions",
        action="store_true",
        help="显式打开真实投递/沟通执行总开关",
    )
    configure.add_argument(
        "--disable-external-actions",
        action="store_true",
        help="关闭真实投递/沟通执行总开关",
    )
    configure.add_argument(
        "--allow-grounded-professional-replies",
        action="store_true",
        help="允许有候选人事实和企业证据引用的低风险专业回复进入自动发送队列",
    )
    configure.add_argument(
        "--disable-grounded-professional-replies",
        action="store_true",
        help="关闭深度专业回复的无人值守发送能力",
    )
    configure.add_argument(
        "--allow-hr-replies",
        action="store_true",
        help="允许通过风险白名单的HR回复使用活动额度自动发送",
    )
    configure.add_argument(
        "--disable-hr-replies",
        action="store_true",
        help="HR回复只生成草稿，不自动发送",
    )
    tick = commands.add_parser("tick", help="运行一个可恢复的自动化周期")
    tick.add_argument("--execute", action="store_true", help="仅本次允许外部动作")
    run = commands.add_parser("run", help="在前台持续运行自动化循环")
    run.add_argument("--max-ticks", type=int)
    run.add_argument("--execute", action="store_true", help="本次进程允许外部动作")
    queue = commands.add_parser("queue", help="查看投递编排队列")
    queue.add_argument("--limit", type=int, default=100)
    retry_research = commands.add_parser(
        "retry-research-repair",
        help="仅重试已明确未外写且研究包已修复的单个投递任务",
    )
    retry_research.add_argument("--work-item-id", required=True)
    retry_research.add_argument("--evidence-ref", required=True)
    replies = commands.add_parser("replies", help="查看HR入站回复队列")
    replies.add_argument("--limit", type=int, default=100)
    commands.add_parser(
        "research-plan",
        help="预览下一项企业联网研究任务和待人工核实项",
    )
    commands.add_parser(
        "reconcile-browser-provenance",
        help="只读回溯浏览器伴侣快照并补齐用户手动打开来源证明",
    )
    research_next = commands.add_parser(
        "research-next",
        help="显式执行一项带来源的企业联网搜索",
    )
    research_next.add_argument(
        "--execute",
        action="store_true",
        help="允许本次调用消耗搜索API额度并保存reported_claim证据",
    )
    research_next.add_argument("--maximum-results", type=int, default=5)
    labor_risk = commands.add_parser(
        "labor-risk-query",
        help="预览或显式执行企查查1133/1134劳动仲裁专用查询",
    )
    labor_risk.add_argument("--entity-id", required=True)
    labor_risk.add_argument("--opportunity-id", default="")
    labor_risk.add_argument(
        "--execute",
        action="store_true",
        help="允许本次调用消耗企查查API额度并保存待核验补充证据",
    )
    return parser


def _paths() -> tuple[CareerRepository, CandidateAutomationStore]:
    repository = CareerRepository()
    store = CandidateAutomationStore(
        repository.path.with_name("candidate_automation.sqlite3")
    )
    return repository, store


def _scope_part_time_zhilian(
    store: CandidateAutomationStore,
    approval_store: PlatformExecutionApprovalStore,
    *,
    authorization: str,
    note: str,
) -> dict[str, object]:
    if authorization.strip() != CODEX_MASTER_SWITCH_AUTHORIZATION:
        raise PermissionError(
            "Changing the automation scope requires the fixed local "
            "user-authorization phrase"
        )
    normalized_note = " ".join(note.split())[:1000]
    if not normalized_note:
        raise PermissionError("Changing the automation scope requires an audit note")
    settings = store.load_settings()
    if settings.get("masterExternalAutomationEnabled") is True:
        raise ValueError("请先关闭候选人自动化总开关，再更改账号作用域")
    if approval_store.external_write_status().get("globalExternalWritesEnabled") is True:
        raise ValueError("候选人真实外写锁仍开启，不能更改账号作用域")
    settings.update(
        {
            "automationPlatformScopes": ["zhilian_candidate_part_time"],
            "automationActionScopes": ["application"],
            "masterExternalAutomationEnabled": False,
            "bossActiveBrowserAutomationEnabled": False,
            "zhilianActiveBrowserAutomationEnabled": False,
            "executionEnabled": False,
            "hrReplyExecutionEnabled": False,
            "groundedProfessionalRepliesEnabled": False,
            "zhilianAutoApplyConfigured": True,
            "zhilianMaximumApplications": 60,
        }
    )
    platforms, actions = automation_scope(settings)
    store.save_settings(settings)
    store.set_runtime_state(enabled=True, paused=True)
    store.record_control_event(
        "automation_scope_changed",
        payload={
            "platformScopes": list(platforms),
            "actionScopes": list(actions),
            "actor": "codex",
            "source": "candidate_automation_cli",
            "authorizationNote": normalized_note,
            "networkAccessPerformed": False,
            "externalWritePerformed": False,
        },
    )
    return {
        "status": "configured_read_only",
        "platformScopes": list(platforms),
        "actionScopes": list(actions),
        "masterSwitchEnabled": False,
        "bossEnabled": False,
        "messagesEnabled": False,
        "networkAccessPerformed": False,
        "externalWritePerformed": False,
    }


def _scope_boss(
    store: CandidateAutomationStore,
    approval_store: PlatformExecutionApprovalStore,
    *,
    authorization: str,
    note: str,
) -> dict[str, object]:
    if authorization.strip() != CODEX_MASTER_SWITCH_AUTHORIZATION:
        raise PermissionError(
            "Changing the automation scope requires the fixed local "
            "user-authorization phrase"
        )
    normalized_note = " ".join(note.split())[:1000]
    if not normalized_note:
        raise PermissionError("Changing the automation scope requires an audit note")
    settings = store.load_settings()
    if settings.get("masterExternalAutomationEnabled") is True:
        raise ValueError("请先关闭候选人自动化总开关，再更改账号作用域")
    if approval_store.external_write_status().get("globalExternalWritesEnabled") is True:
        raise ValueError("候选人真实外写锁仍开启，不能更改账号作用域")
    settings.update(
        {
            "automationPlatformScopes": ["boss_jobs_candidate"],
            "automationActionScopes": ["application", "hr_message"],
            "masterExternalAutomationEnabled": False,
            "bossActiveBrowserAutomationEnabled": False,
            "zhilianActiveBrowserAutomationEnabled": False,
            "discoveryEnabled": False,
            "inboxSyncEnabled": False,
            "executionEnabled": False,
            "hrReplyExecutionEnabled": False,
            "groundedProfessionalRepliesEnabled": False,
        }
    )
    platforms, actions = automation_scope(settings)
    store.save_settings(settings)
    store.set_runtime_state(enabled=True, paused=True)
    store.record_control_event(
        "automation_scope_changed",
        payload={
            "platformScopes": list(platforms),
            "actionScopes": list(actions),
            "actor": "codex",
            "source": "candidate_automation_cli",
            "authorizationNote": normalized_note,
            "networkAccessPerformed": False,
            "externalWritePerformed": False,
        },
    )
    return {
        "status": "configured_read_only",
        "platformScopes": list(platforms),
        "actionScopes": list(actions),
        "masterSwitchEnabled": False,
        "bossEnabled": False,
        "messagesEnabled": False,
        "networkAccessPerformed": False,
        "externalWritePerformed": False,
    }


def _freeze_paths() -> tuple[
    PlatformExecutionApprovalStore,
    CandidateAutomationStore,
]:
    """Resolve only the two execution stores needed to establish the hard lock.

    Freezing must remain possible while the Career database is old or damaged;
    constructing ``CareerRepository`` here would migrate an old database before
    the external-write safety boundary has been verified.
    """

    application_directory = app_data_directory()
    return (
        PlatformExecutionApprovalStore(
            application_directory / "candidate_execution_approvals.sqlite3"
        ),
        CandidateAutomationStore(
            application_directory / "candidate_automation.sqlite3"
        ),
    )


def _diagnostic_paths() -> tuple[
    CareerDatabaseReadOnlyReader,
    CandidateAutomationStatusReader,
]:
    """Resolve diagnostic readers without creating a directory or database."""

    career_database_path = app_data_directory() / "career_center.sqlite3"
    return (
        CareerDatabaseReadOnlyReader(career_database_path),
        CandidateAutomationStatusReader(
            career_database_path.with_name("candidate_automation.sqlite3"),
            execution_approval_database_path=career_database_path.with_name(
                "candidate_execution_approvals.sqlite3"
            ),
        ),
    )


def _config(
    settings: dict[str, object],
    *,
    execute_override: bool = False,
) -> CandidateAutomationConfig:
    # BOSS explicitly treats automated login/crawling as prohibited activity.
    # Keep the active browser channel fail-closed; passive, user-opened browser
    # snapshots and local drafting remain available.
    boss_active_browser_enabled = (
        settings.get("bossActiveBrowserAutomationEnabled") is True
    )
    return CandidateAutomationConfig(
        minimum_total_score=int(settings.get("minimumTotalScore", 65)),
        minimum_fit_score=int(settings.get("minimumFitScore", 60)),
        maximum_blocking_gaps=int(settings.get("maximumBlockingGaps", 0)),
        poll_seconds=int(settings.get("pollSeconds", 60)),
        project_browser_inbox_minimum_interval_seconds=int(
            settings.get(
                "projectBrowserInboxMinimumIntervalSeconds",
                15 * 60,
            )
        ),
        discovery_minimum_interval_seconds=int(
            settings.get("discoveryMinimumIntervalSeconds", 30 * 60)
        ),
        discovery_cycle_cooldown_seconds=int(
            settings.get("discoveryCycleCooldownSeconds", 12 * 60 * 60)
        ),
        schedule_jitter_seconds=int(
            settings.get("scheduleJitterSeconds", 5 * 60)
        ),
        platform_security_cooldown_seconds=int(
            settings.get("platformSecurityCooldownSeconds", 60 * 60)
        ),
        application_minimum_interval_seconds=int(
            settings.get("applicationMinimumIntervalSeconds", 30 * 60)
        ),
        discovery_enabled=(
            settings.get("discoveryEnabled") is not False
            and boss_active_browser_enabled
        ),
        inbox_sync_enabled=settings.get("inboxSyncEnabled") is not False,
        hr_reply_execution_enabled=(
            settings.get("hrReplyExecutionEnabled") is True
            and boss_active_browser_enabled
        ),
        grounded_professional_replies_enabled=(
            settings.get("groundedProfessionalRepliesEnabled") is True
        ),
        execution_enabled=(
            boss_active_browser_enabled
            and (execute_override or settings.get("executionEnabled") is True)
        ),
        execution_mode=str(settings.get("executionMode", "semi_automatic")),
        master_external_automation_enabled=(
            settings.get("masterExternalAutomationEnabled") is True
        ),
        resume_path=str(settings.get("resumePath", "")),
        maximum_enqueue_per_tick=int(
            settings.get("maximumEnqueuePerTick", 1)
        ),
        boss_browser_visible=settings.get("bossBrowserVisible") is not False,
    )


def _orchestrator(
    repository: CareerRepository,
    store: CandidateAutomationStore,
    *,
    execute_override: bool,
) -> CandidateAutomationOrchestrator:
    settings = store.load_settings()
    platform_service = PlatformApplicationPreviewService(repository)
    browser_runtime = BrowserRuntime()
    discovery = BroadJobDiscoveryService(
        repository,
        BossVisibleSearchAdapter(browser_runtime),
    )
    targeted_verification = BossTargetedJobVerificationService(
        repository,
        BossVisibleJobAdapter(browser_runtime),
        platform_service.approval_store,
    )
    passive_jobs = BrowserCompanionSyncService(repository)
    inbox = CandidateInboxSyncService(store)
    polling_inbox = BossCandidateInboxPollingService(store, browser_runtime)
    boss_access = BossPlatformAccessController(store)
    resume_delivery = CandidateResumeDeliveryService(
        CandidateResumeDeliveryStore(
            repository.path.with_name("candidate_resume_delivery.sqlite3")
        ),
        staging_root=(
            Path(__file__).resolve().parents[4]
            / "outputs"
            / "resumes"
            / "_delivery"
        ),
    )
    interview_commitments = CandidateInterviewReplyCommitmentService(
        repository.path.with_name("candidate_interview_reply_commitments.sqlite3"),
        schedule_repository=CandidateInterviewScheduleRepository(
            repository.path
        ),
        location_repository=CandidateLocationRepository(repository),
    )
    replies = CandidateReplyQueueService(
        repository,
        store,
        professional_reply_drafter=CandidateProfessionalReplyService(
            repository,
            CareerAiService(ConfigRepository(), ApiKeyStore()),
        ),
        resume_attachment_preparer=resume_delivery,
        interview_reply_decider=interview_commitments,
        allow_grounded_professional_automation=(
            settings.get("groundedProfessionalRepliesEnabled") is True
        ),
    )
    research_api_key = os.getenv("TAVILY_API_KEY", "").strip()

    def execute_company_research() -> dict[str, object]:
        provider = create_company_search_provider(research_api_key)
        try:
            return CompanyResearchExecutionService(
                repository,
                provider,
            ).execute_policy_next(maximum_results=5)
        finally:
            provider.close()

    def sync_inbox() -> dict[str, object]:
        current_settings = store.load_settings()
        results: dict[str, object] = {}
        failures: list[Exception] = []
        companion_subsystem = "boss_inbox_companion"
        try:
            results["browserCompanion"] = inbox.sync()
            store.record_subsystem_success(companion_subsystem)
        except Exception as exc:
            failures.append(exc)
            health = store.record_subsystem_failure(
                companion_subsystem,
                str(exc),
            )
            results["browserCompanion"] = {
                "status": "failed",
                "reason": str(exc),
                "nextAttemptAt": health["nextAttemptAt"],
            }

        browser_subsystem = "boss_inbox_project_browser"
        platform_gate = "boss_platform_active_browser"
        subsystem_health = store.list_subsystem_health()
        active_browser_enabled = (
            current_settings.get("bossActiveBrowserAutomationEnabled") is True
            and current_settings.get("projectBrowserInboxPollingEnabled") is True
        )
        if not active_browser_enabled:
            results["projectBrowser"] = {
                "status": "disabled",
                "reason": (
                    "BOSS主动收件箱轮询已关闭；仅消费用户主动打开页面产生的本地快照"
                ),
                "nextAttemptAt": "",
            }
        elif not store.subsystem_ready(platform_gate):
            health = subsystem_health[platform_gate]
            results["projectBrowser"] = {
                "status": "cooldown",
                "reason": (
                    health["lastError"]
                    or "BOSS主动浏览器通道处于统一安全熔断期"
                ),
                "nextAttemptAt": health["nextAttemptAt"],
            }
        else:
            schedule = store.subsystem_schedule(
                browser_subsystem,
                minimum_interval_seconds=int(
                    current_settings.get(
                        "projectBrowserInboxMinimumIntervalSeconds",
                        15 * 60,
                    )
                ),
                jitter_seconds=int(
                    current_settings.get("scheduleJitterSeconds", 5 * 60)
                ),
            )
            if not schedule["due"]:
                health = subsystem_health.get(browser_subsystem, {})
                cooling_down = health.get("status") in {
                    "cooldown",
                    "manual_action_required",
                }
                results["projectBrowser"] = {
                    "status": "cooldown" if cooling_down else "scheduled",
                    "reason": (
                        health.get("lastError")
                        if cooling_down
                        else "等待下一次低频只读收件箱轮询窗口"
                    ),
                    "nextAttemptAt": schedule["nextAttemptAt"],
                }
            else:
                try:
                    with boss_access.read_session(
                        entry_point="candidate_automation:project_browser_inbox",
                        operation_kind="inbox_read",
                    ):
                        results["projectBrowser"] = polling_inbox.sync(
                            headless=(
                                current_settings.get("bossBrowserVisible") is False
                            ),
                            limit=100,
                        )
                    store.record_subsystem_success(browser_subsystem)
                    store.record_subsystem_success(platform_gate)
                except Exception as exc:
                    failures.append(exc)
                    # Any unexpected result after a BOSS page was opened is
                    # ambiguous platform state.  It must remain stopped until
                    # the owner verifies the official client; never schedule a
                    # DOM-mismatch/login/verification failure for auto-retry.
                    retry_after_seconds = int(
                        current_settings.get(
                            "platformSecurityCooldownSeconds",
                            60 * 60,
                        )
                    )
                    health = store.record_subsystem_failure(
                        browser_subsystem,
                        str(exc),
                        manual_action_required=True,
                        retry_after_seconds=retry_after_seconds,
                    )
                    store.record_subsystem_failure(
                        platform_gate,
                        str(exc),
                        manual_action_required=True,
                        retry_after_seconds=retry_after_seconds,
                    )
                    # The read-session classifier may treat a generic local DOM
                    # exception as recoverable.  At this boundary the platform
                    # page was already opened and the inbox result is
                    # ambiguous, so the shared persistent BOSS gate must match
                    # the subsystem's manual-action state.
                    if boss_access.access_store.safety_status().get(
                        "networkAllowed"
                    ) is True:
                        boss_access.access_store.require_manual_action(
                            reason_code="inbox_state_unconfirmed",
                            reason_detail=(
                                "BOSS 收件箱页面已打开，但读取结果无法确认："
                                f"{exc}"
                            ),
                            evidence_summary=(
                                "candidate_automation:project_browser_inbox; "
                                "no automatic retry scheduled"
                            ),
                        )
                    results["projectBrowser"] = {
                        "status": "manual_action_required",
                        "reason": str(exc),
                        "nextAttemptAt": health["nextAttemptAt"],
                    }
        active_channel_unavailable = (
            isinstance(results.get("projectBrowser"), dict)
            and results["projectBrowser"].get("status")
            in {"cooldown", "failed", "manual_action_required"}
        )
        if failures or active_channel_unavailable:
            results["status"] = "degraded"
            results["reason"] = (
                "；".join(str(value) for value in failures)
                or "项目浏览器HR收件箱通道正处于退避期"
            )
        else:
            results["status"] = "ok"
        return results

    def sync_passive_jobs() -> dict[str, object]:
        return {
            "status": "ok",
            **asdict(passive_jobs.sync()),
        }

    return CandidateAutomationOrchestrator(
        repository=repository,
        store=store,
        platform_service=platform_service,
        config=_config(
            settings,
            execute_override=execute_override,
        ),
        discovery_service=discovery,
        targeted_verification_service=targeted_verification,
        inbox_sync=sync_inbox,
        passive_job_sync=sync_passive_jobs,
        reply_queue_service=replies,
        research_execution=execute_company_research,
        config_loader=lambda: _config(
            store.load_settings(),
            execute_override=execute_override,
        ),
        boss_access_controller=boss_access,
    )


def _status(
    reader: CandidateAutomationStatusReader,
) -> dict[str, object]:
    return reader.status(work_limit=30, reply_limit=30)


def _freeze_for_optimization(
    approval_store: PlatformExecutionApprovalStore,
    store: CandidateAutomationStore,
) -> dict[str, object]:
    # Establish the final-executor hard lock first. If the second local
    # transaction fails, external actions remain fail-closed.
    approval = approval_store.freeze_for_optimization()
    runtime = store.freeze_for_optimization()
    verified = bool(
        approval["verifiedFrozen"] is True
        and runtime["verifiedFrozen"] is True
    )
    return {
        "status": "frozen" if verified else "attention",
        "safetyInvariantEstablished": (
            approval["globalExternalWritesEnabled"] is False
        ),
        "verifiedFrozen": verified,
        "approval": approval,
        "runtime": runtime,
    }


def main() -> int:
    args = build_parser().parse_args()
    if args.command in {"status", "doctor"}:
        career_reader, automation_reader = _diagnostic_paths()
        if args.command == "status":
            payload = _status(automation_reader)
            exit_code = 0
        else:
            payload = CandidateAutomationReadinessService(
                career_reader,
                automation_reader,
            ).inspect()
            exit_code = _doctor_exit_code(payload)
        _print_json(payload)
        return exit_code

    if args.command == "freeze-for-optimization":
        approval_store, store = _freeze_paths()
        payload = _freeze_for_optimization(approval_store, store)
        exit_code = 0 if payload["verifiedFrozen"] is True else 3
        _print_json(payload)
        return exit_code

    repository, store = _paths()
    if args.command == "scope-part-time-zhilian":
        payload = _scope_part_time_zhilian(
            store,
            PlatformExecutionApprovalStore(
                app_data_directory() / "candidate_execution_approvals.sqlite3"
            ),
            authorization=args.authorization,
            note=args.note,
        )
    elif args.command == "scope-boss":
        payload = _scope_boss(
            store,
            PlatformExecutionApprovalStore(
                app_data_directory() / "candidate_execution_approvals.sqlite3"
            ),
            authorization=args.authorization,
            note=args.note,
        )
    elif args.command == "recover-orphaned-boss-read-access":
        payload = BossPlatformAccessController(
            store
        ).access_store.recover_confirmed_orphaned_read_access(
            args.access_id,
            confirmation=args.confirmation,
            note=args.note,
        )
    elif args.command == "maintenance":
        payload = store.maintenance(
            retention_days=args.retention_days,
            apply=args.apply,
        )
    elif args.command == "metrics":
        payload = CandidateAutomationAnalyticsService(
            repository,
            store,
        ).snapshot(record=args.record)
    elif args.command == "reset-health":
        if args.subsystem in {
            None,
            "",
            "boss_job_discovery",
            "boss_inbox_project_browser",
            "boss_platform_active_browser",
        }:
            safety = BossPlatformAccessController(store).access_store.safety_status()
            if safety["state"] != "ready":
                raise ValueError(
                    "BOSS硬熔断不能由reset-health直接解除；"
                    "必须先记录官方客户端所有者确认，再单独重新开放系统安全门"
                )
        clear_discovery_pause = args.subsystem in {
            None,
            "",
            "boss_job_discovery",
            "boss_platform_active_browser",
        }
        payload = {
            "subsystemHealth": store.reset_subsystem_health(args.subsystem),
            "discoveryManualPauseCleared": (
                BroadJobDiscoveryService(
                    repository,
                    BossVisibleSearchAdapter(BrowserRuntime()),
                ).clear_manual_pause()
                if clear_discovery_pause
                else False
            ),
        }
    elif args.command == "boss-owner-verified":
        payload = BossPlatformAccessController(store).mark_owner_verified(
            confirmation=args.confirmation,
            note=args.note,
        )
    elif args.command == "boss-reopen-safety-gate":
        payload = BossPlatformAccessController(store).reopen_system_gate(
            confirmation=args.confirmation,
            note=args.note,
        )
    elif args.command == "enable":
        payload = store.set_runtime_state(enabled=True, paused=True)
    elif args.command == "resume":
        current = store.runtime_status()
        if not current["enabled"]:
            raise ValueError("请先启用候选人自动化控制器")
        payload = store.set_runtime_state(paused=False)
    elif args.command == "pause":
        payload = store.set_runtime_state(paused=True)
    elif args.command == "disable":
        payload = store.set_runtime_state(enabled=False, paused=True)
    elif args.command == "master-switch":
        payload = CareerAgentGateway(
            repository.path,
            repository=repository,
        ).set_automation_master_switch(
            args.state == "on",
            local_authorization=args.authorization,
            authorization_note=args.note,
        )
    elif args.command == "configure":
        if args.allow_external_actions and args.disable_external_actions:
            raise ValueError("外部动作总开关参数冲突")
        if (
            args.allow_grounded_professional_replies
            and args.disable_grounded_professional_replies
        ):
            raise ValueError("专业回复自动发送参数冲突")
        if args.allow_hr_replies and args.disable_hr_replies:
            raise ValueError("HR回复执行参数冲突")
        settings = store.load_settings()
        updates = {
            "minimumTotalScore": args.minimum_total_score,
            "minimumFitScore": args.minimum_fit_score,
            "maximumBlockingGaps": args.maximum_blocking_gaps,
            "maximumEnqueuePerTick": args.maximum_enqueue_per_tick,
            "executionMode": args.execution_mode,
            "pollSeconds": args.poll_seconds,
            "projectBrowserInboxMinimumIntervalSeconds": (
                args.project_browser_inbox_minutes * 60
                if args.project_browser_inbox_minutes is not None
                else None
            ),
            "discoveryMinimumIntervalSeconds": (
                args.discovery_minutes * 60
                if args.discovery_minutes is not None
                else None
            ),
            "discoveryCycleCooldownSeconds": (
                args.discovery_cycle_hours * 60 * 60
                if args.discovery_cycle_hours is not None
                else None
            ),
            "scheduleJitterSeconds": args.schedule_jitter_seconds,
            "platformSecurityCooldownSeconds": (
                args.platform_security_cooldown_minutes * 60
                if args.platform_security_cooldown_minutes is not None
                else None
            ),
        }
        for key, value in updates.items():
            if value is not None:
                settings[key] = value
        if args.resume is not None:
            settings["resumePath"] = str(args.resume.resolve(strict=True))
        if args.allow_external_actions:
            settings["executionEnabled"] = True
        elif args.disable_external_actions:
            settings["executionEnabled"] = False
        if args.allow_grounded_professional_replies:
            settings["groundedProfessionalRepliesEnabled"] = True
        elif args.disable_grounded_professional_replies:
            settings["groundedProfessionalRepliesEnabled"] = False
        if args.allow_hr_replies:
            settings["hrReplyExecutionEnabled"] = True
        elif args.disable_hr_replies:
            settings["hrReplyExecutionEnabled"] = False
        if args.visible_boss_browser:
            settings["bossBrowserVisible"] = True
        elif args.headless_boss_browser:
            settings["bossBrowserVisible"] = False
        _config(settings).validate()
        payload = store.save_settings(settings)
    elif args.command == "queue":
        payload = {"workItems": store.list_work_items(args.limit)}
    elif args.command == "retry-research-repair":
        evidence_path = Path(args.evidence_ref).resolve(strict=True)
        payload = store.retry_after_research_package_repair(
            args.work_item_id,
            evidence_ref=str(evidence_path),
        ).to_dict()
    elif args.command == "replies":
        payload = {"replyQueue": store.list_reply_queue(args.limit)}
    elif args.command == "research-plan":
        payload = CompanyResearchExecutionService(
            repository
        ).preview_next()
    elif args.command == "reconcile-browser-provenance":
        payload = BrowserCompanionSyncService(
            repository
        ).reconcile_user_opened_provenance()
    elif args.command == "research-next":
        execution = CompanyResearchExecutionService(repository)
        if not args.execute:
            payload = {
                **execution.preview_next(),
                "executed": False,
                "reason": (
                    "仅预览；添加--execute后才会联网搜索并保存带来源证据"
                ),
            }
        else:
            api_key = os.getenv("TAVILY_API_KEY", "").strip()
            provider = create_company_search_provider(api_key)
            try:
                payload = CompanyResearchExecutionService(
                    repository,
                    provider,
                ).execute_next(
                    maximum_results=args.maximum_results,
                )
            finally:
                provider.close()
    elif args.command == "labor-risk-query":
        topics = [ResearchTopic.LEGAL_OPERATIONAL_REGULATORY_RISK.value]
        source_kind = "qichacha_labor_arbitration_api"
        planner = CompanyResearchPlanningService(
            repository,
            sources=[
                source
                for source in DEFAULT_RESEARCH_SOURCES
                if source.source_kind == source_kind
            ],
        )
        if not args.execute:
            payload = {
                "status": "preview_only",
                "configured": bool(
                    os.getenv("QICHACHA_APP_KEY", "").strip()
                    and os.getenv("QICHACHA_SECRET_KEY", "").strip()
                ),
                "plan": planner.plan(
                    args.entity_id,
                    opportunity_id=args.opportunity_id,
                    requested_topics=topics,
                ),
                "networkCallsPerformed": False,
                "externalWritesPerformed": False,
            }
        else:
            provider = QichachaLaborArbitrationProvider.from_environment(
                repository
            )
            try:
                run = planner.create_planned_run(
                    args.entity_id,
                    opportunity_id=args.opportunity_id,
                    requested_topics=topics,
                    authorized_source_kinds=[source_kind],
                )
                payload = CompanyResearchCollectionService(
                    repository,
                    providers=[provider],
                ).collect_run(
                    run.run_id,
                    authorized_source_kinds=[source_kind],
                )
            finally:
                provider.close()
    elif args.command == "tick":
        payload = _orchestrator(
            repository,
            store,
            execute_override=args.execute,
        ).run_tick()
    elif args.command == "run":
        payload = _orchestrator(
            repository,
            store,
            execute_override=args.execute,
        ).run_forever(maximum_ticks=args.max_ticks)
    else:
        raise ValueError("未知候选人自动化命令")
    _print_json(payload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
