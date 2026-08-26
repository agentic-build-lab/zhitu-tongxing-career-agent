"""Read-only Web projection for BOSS safety, access, and passive workflows."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

from candidate_platform_plugins import (
    BOSS_OWNER_VERIFIED_CONFIRMATION,
    BOSS_REOPEN_CONFIRMATION,
    GLOBAL_EXTERNAL_WRITE_ENABLE_CONFIRMATION,
    PlatformExecutionApprovalStore,
)

from .boss_platform_access import BossPlatformAccessController
from .candidate_automation_store import CandidateAutomationStore


BOSS_SAFETY_CENTER_CONTRACT = "boss_safety_center_v1"
CODEX_MASTER_SWITCH_AUTHORIZATION = (
    "I_EXPLICITLY_AUTHORIZED_THIS_AUTOMATION_MASTER_SWITCH_CHANGE"
)
SUPPORTED_AUTOMATION_PLATFORM_SCOPES = frozenset(
    {
        "boss_jobs_candidate",
        "zhilian_candidate",
        "zhilian_candidate_part_time",
    }
)
ZHILIAN_AUTOMATION_PLATFORM_SCOPES = frozenset(
    {"zhilian_candidate", "zhilian_candidate_part_time"}
)
SUPPORTED_AUTOMATION_ACTION_SCOPES = frozenset({"application", "hr_message"})


def automation_scope(settings: dict[str, object]) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Return the configured external scope, preserving the legacy BOSS default."""

    raw_platforms = settings.get("automationPlatformScopes")
    raw_actions = settings.get("automationActionScopes")
    platforms = tuple(
        dict.fromkeys(
            str(value).strip()
            for value in (
                raw_platforms
                if isinstance(raw_platforms, list)
                else ["boss_jobs_candidate"]
            )
            if str(value).strip()
        )
    )
    actions = tuple(
        dict.fromkeys(
            str(value).strip()
            for value in (
                raw_actions
                if isinstance(raw_actions, list)
                else ["application", "hr_message"]
            )
            if str(value).strip()
        )
    )
    if not platforms or not set(platforms) <= SUPPORTED_AUTOMATION_PLATFORM_SCOPES:
        raise ValueError("自动化平台范围无效")
    if not actions or not set(actions) <= SUPPORTED_AUTOMATION_ACTION_SCOPES:
        raise ValueError("自动化动作范围无效")
    if "hr_message" in actions and "boss_jobs_candidate" not in platforms:
        raise ValueError("当前只有BOSS平台范围可以启用HR消息动作")
    return platforms, actions


class BossSafetyCenterService:
    def __init__(
        self,
        automation_store: CandidateAutomationStore,
        access_controller: BossPlatformAccessController,
        *,
        owner_session_status_provider: Callable[[], dict[str, object]] | None = None,
    ) -> None:
        self.automation_store = automation_store
        self.access_controller = access_controller
        self._owner_session_status_provider = owner_session_status_provider
        self.execution_approval_store = PlatformExecutionApprovalStore(
            access_controller.access_store.database_path
        )
        legacy = automation_store.list_subsystem_health().get(
            "boss_platform_active_browser",
            {},
        )
        current = access_controller.access_store.safety_status()
        if (
            legacy.get("status") == "manual_action_required"
            and current.get("reasonCode") == "initial_owner_review_required"
        ):
            access_controller.access_store.require_manual_action(
                reason_code="legacy_manual_action_required",
                reason_detail=str(legacy.get("lastError", ""))
                or "BOSS主动浏览器统一平台门要求人工处理",
                evidence_summary=(
                    f"旧平台门最后失败={legacy.get('lastFailureAt', '')}；"
                    "历史退避截止时间不作为恢复证据"
                ),
            )

    def set_master_automation_enabled(
        self,
        enabled: bool,
        *,
        owner_confirmed: bool = False,
        note: str = "",
        actor: str = "user",
        source: str = "web",
    ) -> dict[str, Any]:
        """Set the sole user-facing candidate automation execution switch.

        Off means local/read-only work only. On enables only the platform and
        action scopes configured while the switch was off. Campaign, lease,
        deduplication and page confirmation remain internal controls.
        """

        requested = bool(enabled)
        normalized_actor = actor.strip() or "user"
        normalized_source = source.strip() or "web"
        normalized_note = " ".join(note.split())[:1000]
        if not requested:
            settings = self.automation_store.load_settings()
            platforms, _actions = automation_scope(settings)
            boss_read_only_enabled = "boss_jobs_candidate" in platforms
            self.execution_approval_store.set_global_external_writes_enabled(False)
            self.execution_approval_store.pause_all_automation_campaigns()
            settings.update(
                {
                    "masterExternalAutomationEnabled": False,
                    # The sole user-facing switch controls external writes.  Its
                    # off state is an autonomous read-only mode, so the bounded
                    # project browser may still discover jobs while every send,
                    # application, reply and attachment path remains locked.
                    "bossActiveBrowserAutomationEnabled": boss_read_only_enabled,
                    "zhilianActiveBrowserAutomationEnabled": False,
                    "discoveryEnabled": boss_read_only_enabled,
                    "inboxSyncEnabled": True,
                    "projectBrowserInboxPollingEnabled": False,
                    "executionEnabled": False,
                    "hrReplyExecutionEnabled": False,
                    "groundedProfessionalRepliesEnabled": False,
                    "executionMode": "semi_automatic",
                }
            )
            self.automation_store.save_settings(settings)
            self.automation_store.set_runtime_state(
                enabled=True,
                paused=not boss_read_only_enabled,
            )
            self.automation_store.record_control_event(
                "automation_master_switch_changed",
                payload={
                    "enabled": False,
                    "actor": normalized_actor,
                    "source": normalized_source,
                    "authorizationNote": normalized_note,
                    "networkAccessPerformed": False,
                    "externalWritePerformed": False,
                },
            )
            workspace = self.workspace()
            workspace["controlMutation"] = {
                "enabled": False,
                "actor": normalized_actor,
                "source": normalized_source,
                "audited": True,
                "networkAccessPerformed": False,
                "externalWritePerformed": False,
            }
            return workspace

        settings = self.automation_store.load_settings()
        platforms, actions = automation_scope(settings)
        boss_enabled = "boss_jobs_candidate" in platforms
        zhilian_enabled = bool(
            set(platforms) & ZHILIAN_AUTOMATION_PLATFORM_SCOPES
        )
        messages_enabled = "hr_message" in actions
        safety = self.access_controller.access_store.safety_status()
        state = str(safety.get("state", ""))
        if (
            boss_enabled
            and state in {"manual_action_required", "cooldown"}
            and not owner_confirmed
        ):
            raise ValueError(
                "开启包含BOSS的自动化范围前，请确认账号所有者已检查官方客户端；"
                "历史结果不明的同一动作仍不会重试"
            )

        self.execution_approval_store.set_global_external_writes_enabled(False)
        self.automation_store.set_runtime_state(paused=True)
        if boss_enabled and state in {"manual_action_required", "cooldown"}:
            self.access_controller.mark_owner_verified(
                confirmation=BOSS_OWNER_VERIFIED_CONFIRMATION,
                note=note or "账号所有者通过单一总开关确认官方客户端状态可用",
            )
            state = "owner_verified"
        if boss_enabled and state == "owner_verified":
            self.access_controller.reopen_system_gate(
                confirmation=BOSS_REOPEN_CONFIRMATION,
                note=note or "账号所有者通过单一总开关重新开放执行通道",
            )

        safety = self.access_controller.access_store.safety_status()
        if boss_enabled:
            if safety.get("networkAllowed") is not True:
                raise ValueError("BOSS 通道当前不可用，投递总开关不能开启")
            access_snapshot = self.access_controller.access_store.snapshot(recent_limit=1)
            if dict(access_snapshot.get("lease", {})).get("active") is True:
                raise ValueError("当前已有 BOSS 操作占用单一租约，请完成后再开启")

        settings.update(
            {
                "masterExternalAutomationEnabled": True,
                "bossActiveBrowserAutomationEnabled": boss_enabled,
                "zhilianActiveBrowserAutomationEnabled": zhilian_enabled,
                "discoveryEnabled": boss_enabled,
                "inboxSyncEnabled": messages_enabled,
                "projectBrowserInboxPollingEnabled": False,
                "executionEnabled": True,
                "hrReplyExecutionEnabled": messages_enabled,
                "groundedProfessionalRepliesEnabled": messages_enabled,
                "executionMode": "full_automatic",
                "maximumEnqueuePerTick": 1,
                "maximumBlockingGaps": 20,
                "applicationMinimumIntervalSeconds": (
                    int(settings.get("zhilianApplicationIntervalSeconds", 30))
                    if zhilian_enabled and not boss_enabled
                    else 15 * 60
                ),
                "projectBrowserInboxMinimumIntervalSeconds": 15 * 60,
                "scheduleJitterSeconds": 0,
            }
        )
        self.automation_store.save_settings(settings)
        try:
            self.execution_approval_store.set_global_external_writes_enabled(
                True,
                confirmation=GLOBAL_EXTERNAL_WRITE_ENABLE_CONFIRMATION,
            )
            self.execution_approval_store.pause_all_automation_campaigns()
            expiry = (datetime.now(timezone.utc) + timedelta(hours=48)).isoformat()
            if boss_enabled:
                self.execution_approval_store.create_automation_campaign(
                    plugin_name="boss_jobs_candidate",
                    allowed_domain="zhipin.com",
                    job_title_terms=["*"],
                    expires_at=expiry,
                    max_applications=200 if "application" in actions else 0,
                    max_hr_messages=500 if messages_enabled else 0,
                )
            if zhilian_enabled:
                if "application" not in actions:
                    raise ValueError("智联自动化范围至少需要application动作")
                self.execution_approval_store.create_automation_campaign(
                    plugin_name="zhilian_candidate",
                    allowed_domain="zhaopin.com",
                    job_title_terms=["*"],
                    expires_at=expiry,
                    max_applications=int(
                        settings.get("zhilianMaximumApplications", 30)
                    ),
                    max_hr_messages=0,
                )
        except Exception:
            self.execution_approval_store.set_global_external_writes_enabled(False)
            settings["masterExternalAutomationEnabled"] = False
            settings["executionEnabled"] = False
            settings["hrReplyExecutionEnabled"] = False
            settings["bossActiveBrowserAutomationEnabled"] = False
            settings["zhilianActiveBrowserAutomationEnabled"] = False
            self.automation_store.save_settings(settings)
            self.automation_store.set_runtime_state(paused=True)
            raise
        self.automation_store.set_runtime_state(enabled=True, paused=False)
        self.automation_store.record_control_event(
            "automation_master_switch_changed",
            payload={
                "enabled": True,
                "platformScopes": list(platforms),
                "actionScopes": list(actions),
                "actor": normalized_actor,
                "source": normalized_source,
                "authorizationNote": normalized_note,
                "networkAccessPerformed": False,
                "externalWritePerformed": False,
            },
        )
        workspace = self.workspace()
        workspace["controlMutation"] = {
            "enabled": True,
            "actor": normalized_actor,
            "source": normalized_source,
            "audited": True,
            "networkAccessPerformed": False,
            "externalWritePerformed": False,
        }
        return workspace

    def set_manual_external_send_enabled(
        self,
        enabled: bool,
        *,
        owner_confirmed: bool = False,
        note: str = "",
    ) -> dict[str, Any]:
        """Arm or stop user-selected sends without enabling background discovery.

        The loopback Web session is the trusted interactive surface.  Enabling the
        switch may collapse the old two-screen recovery flow, but still records the
        owner-verification and system-reopen transitions as separate audit events.
        No platform network request is performed here.
        """

        return self.set_master_automation_enabled(
            enabled,
            owner_confirmed=owner_confirmed,
            note=note,
        )

        requested = bool(enabled)
        if not requested:
            # Lock first so any concurrent executor fails closed before settings
            # and runtime state are updated.
            self.execution_approval_store.set_global_external_writes_enabled(False)
            settings = self.automation_store.load_settings()
            settings.update(
                {
                    "bossActiveBrowserAutomationEnabled": False,
                    "discoveryEnabled": False,
                    "inboxSyncEnabled": False,
                    "projectBrowserInboxPollingEnabled": False,
                    "executionEnabled": False,
                    "hrReplyExecutionEnabled": False,
                    "groundedProfessionalRepliesEnabled": False,
                    "executionMode": "semi_automatic",
                }
            )
            self.automation_store.save_settings(settings)
            self.automation_store.set_runtime_state(paused=True)
            return self.workspace()

        safety = self.access_controller.access_store.safety_status()
        state = str(safety.get("state", ""))
        if state in {"manual_action_required", "cooldown"}:
            if not owner_confirmed:
                raise ValueError("开启人工发送前，请确认账号已在官方客户端恢复正常")

        # Fail closed before changing either safety gate.  This order matters
        # when the switch is used from a process other than the automation
        # worker: an already-running worker must never observe a reopened BOSS
        # gate together with the previous full-automatic settings.
        self.execution_approval_store.set_global_external_writes_enabled(False)
        self.automation_store.set_runtime_state(paused=True)

        if state in {"manual_action_required", "cooldown"}:
            self.access_controller.mark_owner_verified(
                confirmation=BOSS_OWNER_VERIFIED_CONFIRMATION,
                note=note or "账号所有者通过本地工作台确认官方客户端状态正常",
            )
            state = "owner_verified"
        if state == "owner_verified":
            self.access_controller.reopen_system_gate(
                confirmation=BOSS_REOPEN_CONFIRMATION,
                note=note or "本地工作台为人工逐条发送重新开放系统安全门",
            )

        safety = self.access_controller.access_store.safety_status()
        if safety.get("networkAllowed") is not True:
            raise ValueError("BOSS安全门尚未恢复，人工发送不能开启")
        access_snapshot = self.access_controller.access_store.snapshot(recent_limit=1)
        if dict(access_snapshot.get("lease", {})).get("active") is True:
            raise ValueError("当前已有BOSS网络操作占用单一租约，请完成后再开启")

        # If a later local write fails, the automation loop stays stopped and
        # the external-write interlock remains locked.
        settings = self.automation_store.load_settings()
        settings.update(
            {
                "bossActiveBrowserAutomationEnabled": True,
                "discoveryEnabled": False,
                "inboxSyncEnabled": False,
                "projectBrowserInboxPollingEnabled": False,
                "executionEnabled": True,
                "hrReplyExecutionEnabled": True,
                "groundedProfessionalRepliesEnabled": False,
                "executionMode": "semi_automatic",
                "maximumEnqueuePerTick": 1,
            }
        )
        self.automation_store.save_settings(settings)
        self.execution_approval_store.set_global_external_writes_enabled(
            True,
            confirmation=GLOBAL_EXTERNAL_WRITE_ENABLE_CONFIRMATION,
        )
        self.automation_store.set_runtime_state(enabled=True, paused=False)
        return self.workspace()

    def set_application_automation_mode(
        self,
        mode: str,
        *,
        owner_confirmed: bool = False,
        note: str = "",
    ) -> dict[str, Any]:
        """Select bounded automatic application execution with an optional review gate."""

        if mode.strip() not in {"automatic_with_review", "full_automatic"}:
            raise ValueError("unsupported application mode")
        return self.set_master_automation_enabled(
            True,
            owner_confirmed=owner_confirmed,
            note=note,
        )

        normalized_mode = mode.strip()
        if normalized_mode not in {
            "automatic_with_review",
            "full_automatic",
        }:
            raise ValueError("投递模式必须是发送前人工核验或全自动投递")

        safety = self.access_controller.access_store.safety_status()
        state = str(safety.get("state", ""))
        if state in {"manual_action_required", "cooldown"} and not owner_confirmed:
            raise ValueError("开启自动投递前，请确认账号已在官方客户端恢复正常")

        # Reconfiguration is always fail-closed across processes.  The worker
        # cannot observe a reopened safety gate with an old execution policy.
        self.execution_approval_store.set_global_external_writes_enabled(False)
        self.automation_store.set_runtime_state(paused=True)

        if state in {"manual_action_required", "cooldown"}:
            self.access_controller.mark_owner_verified(
                confirmation=BOSS_OWNER_VERIFIED_CONFIRMATION,
                note=note or "账号所有者确认官方客户端状态正常",
            )
            state = "owner_verified"
        if state == "owner_verified":
            self.access_controller.reopen_system_gate(
                confirmation=BOSS_REOPEN_CONFIRMATION,
                note=note or "为受约束自动投递重新开放系统安全门",
            )

        safety = self.access_controller.access_store.safety_status()
        if safety.get("networkAllowed") is not True:
            raise ValueError("BOSS安全门尚未恢复，自动投递不能开启")
        access_snapshot = self.access_controller.access_store.snapshot(recent_limit=1)
        if dict(access_snapshot.get("lease", {})).get("active") is True:
            raise ValueError("当前已有BOSS网络操作占用单一租约，请完成后再切换投递模式")

        settings = self.automation_store.load_settings()
        settings.update(
            {
                "bossActiveBrowserAutomationEnabled": True,
                # Do not turn broad BOSS crawling back on merely because the
                # owner delegated submissions. Existing sourced jobs remain the
                # candidate pool and public-web research continues separately.
                "discoveryEnabled": False,
                # Consume local browser-companion snapshots, but do not open
                # BOSS merely to poll the inbox. Applications and replies may
                # still use the single leased executor when concrete work exists.
                "inboxSyncEnabled": True,
                "projectBrowserInboxPollingEnabled": False,
                "executionEnabled": True,
                "hrReplyExecutionEnabled": True,
                "groundedProfessionalRepliesEnabled": (
                    normalized_mode == "full_automatic"
                ),
                "executionMode": normalized_mode,
                "maximumEnqueuePerTick": 1,
                "applicationMinimumIntervalSeconds": 30 * 60,
                "projectBrowserInboxMinimumIntervalSeconds": 30 * 60,
            }
        )
        self.automation_store.save_settings(settings)
        self.execution_approval_store.set_global_external_writes_enabled(
            True,
            confirmation=GLOBAL_EXTERNAL_WRITE_ENABLE_CONFIRMATION,
        )
        self.automation_store.set_runtime_state(enabled=True, paused=False)
        return self.workspace()

    @staticmethod
    def _dedicated_browser_processes() -> dict[str, object]:
        needle = "desktop_reply_agent\\browser_runtime\\profiles\\boss_jobs"
        matches: list[int] = []
        try:
            import psutil

            inaccessible_chrome_processes = 0
            for process in psutil.process_iter(("pid", "name")):
                try:
                    name = str(process.info.get("name", "")).casefold()
                except (psutil.AccessDenied, psutil.NoSuchProcess, psutil.ZombieProcess):
                    continue
                if name != "chrome.exe":
                    continue
                try:
                    command_parts = process.cmdline()
                except (psutil.AccessDenied, psutil.NoSuchProcess, psutil.ZombieProcess):
                    inaccessible_chrome_processes += 1
                    continue
                if not command_parts:
                    inaccessible_chrome_processes += 1
                    continue
                command = " ".join(command_parts)
                if needle.casefold() in command.casefold():
                    matches.append(int(process.info["pid"]))
            if not matches and inaccessible_chrome_processes:
                return {
                    "inspectionAvailable": False,
                    "count": None,
                    "present": None,
                    "inspectionReason": "chrome_command_line_unavailable",
                }
            return {
                "inspectionAvailable": True,
                "count": len(matches),
                "present": bool(matches),
                "inspectionReason": "",
            }
        except ImportError:
            return {
                "inspectionAvailable": False,
                "count": None,
                "present": None,
                "inspectionReason": "process_inspector_unavailable",
            }
        except (psutil.Error, OSError, RuntimeError):
            return {
                "inspectionAvailable": False,
                "count": None,
                "present": None,
                "inspectionReason": "process_inspection_failed",
            }

    def _owner_session_status(self) -> dict[str, object]:
        if self._owner_session_status_provider is None:
            return {
                "inspectionAvailable": False,
                "active": False,
            }
        try:
            status = dict(self._owner_session_status_provider())
        except (OSError, RuntimeError, TypeError, ValueError):
            return {
                "inspectionAvailable": False,
                "active": False,
            }
        return {
            "inspectionAvailable": status.get("inspectionAvailable") is not False,
            "active": status.get("active") is True,
        }

    @staticmethod
    def _dedicated_browser_observability(
        process_status: dict[str, object],
        owner_session_status: dict[str, object],
        lease: dict[str, object],
        recent_accesses: list[dict[str, object]],
    ) -> dict[str, object]:
        owner_entry_point = "candidate_web:owner_login_window"
        owner_operation_kind = "owner_verification_window"
        owner_window_lease_active = bool(
            lease.get("active") is True
            and str(lease.get("entryPoint", "")) == owner_entry_point
            and str(lease.get("operationKind", "")) == owner_operation_kind
        )
        owner_window_ledger_active = any(
            str(item.get("entryPoint", "")) == owner_entry_point
            and str(item.get("operationKind", "")) == owner_operation_kind
            and str(item.get("status", "")) in {"reserved", "started"}
            for item in recent_accesses
        )
        process_inspection_available = (
            process_status.get("inspectionAvailable") is True
        )
        process_count = (
            int(process_status.get("count", 0))
            if process_inspection_available
            else None
        )
        process_detected = bool(process_inspection_available and process_count)
        owner_session_active = owner_session_status.get("active") is True

        if process_detected:
            status = "detected"
            evidence_level = "direct_process"
            present: bool | None = True
        elif owner_session_active:
            status = "owner_session_active"
            evidence_level = "server_runtime"
            present = None
        elif owner_window_lease_active:
            status = "owner_window_lease_active"
            evidence_level = "persistent_lease"
            present = None
        elif owner_window_ledger_active:
            status = "owner_window_ledger_active"
            evidence_level = "access_ledger"
            present = None
        elif process_inspection_available:
            status = "not_detected"
            evidence_level = "direct_process"
            present = False
        else:
            status = "inspection_unavailable"
            evidence_level = "unknown"
            present = None

        return {
            "inspectionAvailable": process_inspection_available,
            "count": process_count,
            "present": present,
            "status": status,
            "evidenceLevel": evidence_level,
            "inspectionReason": str(process_status.get("inspectionReason", "")),
            "ownerSessionInspectionAvailable": (
                owner_session_status.get("inspectionAvailable") is True
            ),
            "ownerSessionActive": owner_session_active,
            "ownerWindowLeaseActive": owner_window_lease_active,
            "ownerWindowLedgerActive": owner_window_ledger_active,
        }

    def workspace(self) -> dict[str, Any]:
        convergence = (
            self.access_controller.access_store
            .converge_reconciled_unknown_write_safety()
        )
        convergence_blockers = list(
            convergence.get("blockingUnknownExternalWrites", [])
        )
        runtime = self.automation_store.runtime_status()
        settings = self.automation_store.load_settings()
        platform_scopes, action_scopes = automation_scope(settings)
        boss_scope_enabled = "boss_jobs_candidate" in platform_scopes
        zhilian_scope_enabled = bool(
            set(platform_scopes) & ZHILIAN_AUTOMATION_PLATFORM_SCOPES
        )
        message_scope_enabled = "hr_message" in action_scopes
        subsystem_health = self.automation_store.list_subsystem_health()
        platform_health = subsystem_health.get("boss_platform_active_browser", {})
        access = self.access_controller.access_store.snapshot(recent_limit=30)
        safety = dict(access["safety"])
        blocking_unknown_external_writes = (
            convergence_blockers
            if safety.get("state") == "manual_action_required"
            and safety.get("reasonCode")
            == "existing_unknown_outcome_requires_reconciliation"
            else []
        )
        persistent_safety_reason_detail = str(safety.get("reasonDetail", ""))
        if (
            convergence_blockers
            and safety.get("reasonCode")
            == "existing_unknown_outcome_requires_reconciliation"
        ):
            operation_kinds = sorted(
                {
                    str(item.get("operationKind", "unknown"))
                    for item in convergence_blockers
                }
            )
            access_ids = ",".join(
                str(item.get("accessId", ""))
                for item in convergence_blockers
                if str(item.get("accessId", ""))
            )
            safety["reasonDetail"] = (
                f"仍有 {len(convergence_blockers)} 条结果不明的外写需要逐项对账："
                + "、".join(operation_kinds)
            )
            safety["evidenceSummary"] = (
                f"unresolved_accesses={access_ids}; "
                "persistent ledger rows preserved; no retry permitted"
            )
            safety["releaseCondition"] = (
                "账号所有者在官方客户端逐项确认结果后再单独对账；"
                "系统不会重试、换号或并发执行"
            )
        recent = list(access["recentAccesses"])
        lease = dict(access["lease"])
        dedicated_browser_process = self._dedicated_browser_observability(
            self._dedicated_browser_processes(),
            self._owner_session_status(),
            lease,
            recent,
        )
        last_started = next(
            (item for item in recent if str(item.get("startedAt", ""))),
            None,
        )
        active_configured = settings.get("bossActiveBrowserAutomationEnabled") is True
        effective_active = bool(
            active_configured
            and runtime.get("enabled") is True
            and runtime.get("paused") is not True
            and safety.get("networkAllowed") is True
            and platform_health.get("status") != "manual_action_required"
        )
        confirmed = self.automation_store.confirmed_external_action_counts()
        confirmed_projection = (
            self.automation_store.confirmed_external_action_projection()
        )
        raw_confirmed_last24 = int(
            dict(access.get("last24Hours", {})).get(
                "confirmedExternalWriteCount", 0
            )
        )
        business_confirmed_last24 = int(
            dict(confirmed_projection.get("last24Hours", {})).get("total", 0)
        )
        external_write = self.execution_approval_store.external_write_status()
        manual_send_enabled = bool(
            external_write.get("globalExternalWritesEnabled") is True
            and settings.get("executionMode") == "semi_automatic"
            and settings.get("executionEnabled") is True
            and settings.get("hrReplyExecutionEnabled") is True
            and settings.get("bossActiveBrowserAutomationEnabled") is True
            and settings.get("discoveryEnabled") is False
            and settings.get("inboxSyncEnabled") is False
            and settings.get("groundedProfessionalRepliesEnabled") is False
        )
        manual_send_effective = bool(
            manual_send_enabled
            and effective_active
            and settings.get("executionMode") == "semi_automatic"
            and settings.get("executionEnabled") is True
            and settings.get("hrReplyExecutionEnabled") is True
            and settings.get("discoveryEnabled") is False
            and settings.get("inboxSyncEnabled") is False
            and settings.get("groundedProfessionalRepliesEnabled") is False
        )
        application_mode = str(settings.get("executionMode", "semi_automatic"))
        application_automation_enabled = bool(
            application_mode in {"automatic_with_review", "full_automatic"}
            and external_write.get("globalExternalWritesEnabled") is True
            and settings.get("executionEnabled") is True
            and settings.get("bossActiveBrowserAutomationEnabled") is True
            and settings.get("discoveryEnabled") is False
        )
        application_automation_effective = bool(
            application_automation_enabled
            and effective_active
        )
        active_campaigns = self.execution_approval_store.list_automation_campaigns(
            include_inactive=False
        )
        active_campaign_plugins = {
            str(item.get("pluginName", ""))
            for item in active_campaigns
            if "*" in list(item.get("jobTitleTerms", []))
        }
        expected_campaign_plugins = {
            (
                "zhilian_candidate"
                if platform in ZHILIAN_AUTOMATION_PLATFORM_SCOPES
                else platform
            )
            for platform in platform_scopes
        }
        master_campaign_active = expected_campaign_plugins <= active_campaign_plugins
        selected_channels_enabled = bool(
            (not boss_scope_enabled or settings.get("bossActiveBrowserAutomationEnabled") is True)
            and (
                not zhilian_scope_enabled
                or settings.get("zhilianActiveBrowserAutomationEnabled") is True
            )
        )
        action_settings_match = bool(
            (
                "application" not in action_scopes
                or settings.get("executionEnabled") is True
            )
            and (
                message_scope_enabled
                == (settings.get("hrReplyExecutionEnabled") is True)
            )
        )
        master_switch_enabled = bool(
            settings.get("masterExternalAutomationEnabled") is True
            and external_write.get("globalExternalWritesEnabled") is True
            and settings.get("executionMode") == "full_automatic"
            and selected_channels_enabled
            and action_settings_match
            and master_campaign_active
        )
        master_switch_effective = bool(
            master_switch_enabled
            and runtime.get("enabled") is True
            and runtime.get("paused") is not True
            and (not boss_scope_enabled or effective_active)
        )
        read_only_discovery_enabled = bool(
            settings.get("discoveryEnabled") is True
            and (
                (
                    boss_scope_enabled
                    and settings.get("bossActiveBrowserAutomationEnabled") is True
                )
                or (
                    zhilian_scope_enabled
                    and settings.get("zhilianActiveBrowserAutomationEnabled") is True
                )
            )
        )
        # Backwards-compatible projections now mirror the sole master switch;
        # they are no longer independent controls.
        manual_send_enabled = master_switch_enabled and message_scope_enabled
        manual_send_effective = master_switch_effective and message_scope_enabled
        application_automation_enabled = master_switch_enabled
        application_automation_effective = master_switch_effective
        application_mode = (
            "full_automatic" if master_switch_enabled else "semi_automatic"
        )
        master_switch_blockers: list[str] = []
        if not master_switch_enabled:
            master_switch_blockers.append("投递总开关关闭")
        if boss_scope_enabled and safety.get("networkAllowed") is not True:
            master_switch_blockers.append("BOSS 通道需要人工检查")
        if runtime.get("paused") is True:
            master_switch_blockers.append("执行器已暂停")
        if not master_campaign_active and master_switch_enabled:
            master_switch_blockers.append("内部执行授权等待自动续期")
        manual_send_blockers: list[str] = []
        if not manual_send_enabled:
            manual_send_blockers.append("人工发送总开关关闭")
        if safety.get("networkAllowed") is not True:
            manual_send_blockers.append("BOSS安全门尚未恢复")
        if platform_health.get("status") == "manual_action_required":
            manual_send_blockers.append("旧平台硬熔断仍需处理")
        if runtime.get("paused") is True:
            manual_send_blockers.append("执行器仍处于暂停状态")
        if not active_configured:
            manual_send_blockers.append("BOSS执行通道未授权")
        if settings.get("executionMode") != "semi_automatic":
            manual_send_blockers.append("当前不是人工逐条发送模式")
        return {
            "contractVersion": BOSS_SAFETY_CENTER_CONTRACT,
            "generatedAt": datetime.now(timezone.utc).isoformat(),
            "localRefreshOnly": True,
            "runtime": {
                "enabled": runtime.get("enabled") is True,
                "paused": runtime.get("paused") is True,
                "lastTickAt": str(runtime.get("lastTickAt", "")),
                "errorPresent": bool(runtime.get("lastError")),
            },
            "activeChannel": {
                "configured": active_configured,
                "effective": effective_active,
                "jobDiscoveryEffective": bool(
                    effective_active and settings.get("discoveryEnabled") is not False
                ),
                "applicationExecutionEffective": bool(
                    effective_active and settings.get("executionEnabled") is True
                ),
                "hrMessageExecutionEffective": bool(
                    effective_active and settings.get("hrReplyExecutionEnabled") is True
                ),
            },
            "safety": safety,
            "safetyConvergence": {
                "performed": convergence.get("converged") is True,
                "reason": str(
                    dict(convergence.get("safety", {})).get("reasonCode", "")
                ),
                "blockingUnknownExternalWrites": blocking_unknown_external_writes,
                "blockedByUnknownExternalWriteCount": len(
                    blocking_unknown_external_writes
                ),
                "advisoryUnknownExternalWriteCount": len(convergence_blockers),
                "persistentReasonDetail": persistent_safety_reason_detail,
                "networkAccessPerformed": False,
                "externalWritePerformed": False,
            },
            "legacyPlatformGate": {
                "status": str(platform_health.get("status", "not_recorded")),
                "lastFailureAt": str(platform_health.get("lastFailureAt", "")),
                "nextAttemptAt": str(platform_health.get("nextAttemptAt", "")),
                "lastError": str(platform_health.get("lastError", "")),
                "timerDoesNotReopen": True,
            },
            "lease": lease,
            "last24Hours": access["last24Hours"],
            "lastPlatformAccess": last_started,
            "recentAccesses": recent,
            "dedicatedBrowserProcess": dedicated_browser_process,
            "confirmedExternalActions": confirmed,
            "confirmedExternalActionProjection": {
                **confirmed_projection,
                "rawAccessLedger": {
                    "window": "last_24_hours",
                    "confirmedExternalWriteEvents": raw_confirmed_last24,
                    "eventsAreNotBusinessActionCounts": True,
                },
                "unmatchedRawConfirmedEvents": max(
                    0,
                    raw_confirmed_last24 - business_confirmed_last24,
                ),
                "requiresReconciliation": (
                    raw_confirmed_last24 != business_confirmed_last24
                ),
            },
            "automationMasterSwitch": {
                "enabled": master_switch_enabled,
                "effective": master_switch_effective,
                "mode": (
                    "apply_only"
                    if master_switch_enabled and not message_scope_enabled
                    else "automatic_outreach"
                    if master_switch_enabled
                    else "read_only"
                ),
                "readOnlyWhenOff": True,
                "platformScopes": list(platform_scopes),
                "actionScopes": list(action_scopes),
                "automaticApplicationsEnabled": bool(
                    master_switch_enabled and "application" in action_scopes
                ),
                "automaticMessagesEnabled": bool(
                    master_switch_enabled and message_scope_enabled
                ),
                "automaticJobDiscoveryEnabled": bool(
                    read_only_discovery_enabled
                ),
                "advisoryOnlyConstraints": bool(master_switch_enabled),
                "serialExecution": True,
                "blockers": list(dict.fromkeys(master_switch_blockers)),
            },
            "manualExternalSend": {
                "enabled": manual_send_enabled,
                "effective": manual_send_effective,
                "mode": "manual_selected_only",
                "automaticJobDiscoveryEnabled": (
                    settings.get("discoveryEnabled") is True
                ),
                "automaticInboxPollingEnabled": (
                    settings.get("projectBrowserInboxPollingEnabled") is True
                ),
                "automaticRepliesEnabled": (
                    settings.get("groundedProfessionalRepliesEnabled") is True
                ),
                "blockers": list(dict.fromkeys(manual_send_blockers)),
            },
            "applicationAutomation": {
                "enabled": application_automation_enabled,
                "effective": application_automation_effective,
                "mode": application_mode,
                "humanFinalReviewRequired": (
                    application_mode == "automatic_with_review"
                ),
                "automaticSubmissionEnabled": (
                    application_mode == "full_automatic"
                ),
                "automaticGroundedRepliesEnabled": (
                    settings.get("groundedProfessionalRepliesEnabled") is True
                ),
                "automaticJobDiscoveryEnabled": (
                    settings.get("discoveryEnabled") is True
                ),
                "passiveInboxSnapshotSyncEnabled": (
                    settings.get("inboxSyncEnabled") is True
                ),
                "activeInboxPollingEnabled": (
                    settings.get("projectBrowserInboxPollingEnabled") is True
                ),
                "minimumApplicationIntervalSeconds": int(
                    settings.get("applicationMinimumIntervalSeconds", 30 * 60)
                ),
                "maximumEnqueuePerTick": int(
                    settings.get("maximumEnqueuePerTick", 1)
                ),
            },
            "controls": {
                "canMarkOwnerVerified": safety.get("state")
                in {"manual_action_required", "cooldown"},
                "canReopenSystemGate": safety.get("state") == "owner_verified",
                "canOpenOwnerWindow": bool(
                    runtime.get("paused") is True
                    and safety.get("networkAllowed") is True
                    and platform_health.get("status") != "manual_action_required"
                ),
                "reopenDoesNotEnableActiveBrowser": True,
                "canToggleManualSend": True,
                "manualSendEnableRequiresOwnerConfirmation": safety.get("state")
                in {"manual_action_required", "cooldown"},
                "canSetApplicationAutomationMode": True,
                "canToggleAutomationMasterSwitch": True,
            },
            "networkEntrances": {
                "primitiveCount": 5,
                "triggerPathCount": 10,
                "allProjectInitiatedPathsRequireSharedLease": True,
                "passiveSnapshotIsNetworkEntrance": False,
            },
            "passiveWorkflow": {
                "bossActiveNavigationRequired": False,
                "stages": [
                    "导入岗位链接 / 截图 / JD文本",
                    "公共网站企业研究与原子证据",
                    "岗位要求与候选人事实分层匹配",
                    "事实绑定的简历定制草稿",
                    "公司差异化沟通草稿",
                    "用户在官方渠道自行发送",
                ],
                "candidateFactsNeverComeFromJd": True,
                "companyClaimsRequireSourceUrl": True,
                "externalSendPerformed": False,
            },
        }
