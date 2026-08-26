"""One auditable safety gate for every project-initiated BOSS network session."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
import os
import re
from typing import Iterator

from candidate_platform_plugins import (
    BOSS_OWNER_VERIFIED_CONFIRMATION,
    BOSS_PLATFORM_ID,
    BOSS_REOPEN_CONFIRMATION,
    PlatformAccessBlocked,
    PlatformAccessControlStore,
    PlatformAccessGrant,
)

from .candidate_automation_store import CandidateAutomationStore
from .config import app_data_directory


@dataclass(frozen=True, slots=True)
class BossFailureClassification:
    category: str
    security_related: bool
    manual_action_required: bool
    retry_allowed: bool


_SECURITY_MARKERS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("forbidden_403", ("/403.html", "forbidden")),
    ("platform_code_32", ("code=32", "code 32", "code：32")),
    ("captcha", ("captcha", "验证码", "滑块验证")),
    ("identity_verification", ("真人验证", "身份验证", "设备验证", "短信验证")),
    ("access_restricted", ("访问限制", "异常访问行为", "访问受限")),
    ("security_verification", ("安全验证", "完成验证后", "/verify", "/security")),
    ("redirect_loop", ("redirect loop", "重定向循环", "too many redirects")),
    ("dom_instability", ("pageunstable", "页面在持续刷新", "页面在采集期间发生刷新")),
)


def classify_boss_failure(value: object) -> BossFailureClassification:
    combined = f"{type(value).__name__} {value}".casefold()
    if (
        "bossverificationrequired" in combined
        or "broaddiscoverymanualactionrequired" in combined
    ):
        return BossFailureClassification(
            category="security_verification",
            security_related=True,
            manual_action_required=True,
            retry_allowed=False,
        )
    if "bossloginrequired" in combined:
        return BossFailureClassification(
            category="login_required",
            security_related=True,
            manual_action_required=True,
            retry_allowed=False,
        )
    if re.search(
        r"(?:\bhttp(?: status)?\s*403\b|\bstatus(?: code)?[=: ]+403\b|"
        r"\b403\s+forbidden\b)",
        combined,
    ):
        return BossFailureClassification(
            category="forbidden_403",
            security_related=True,
            manual_action_required=True,
            retry_allowed=False,
        )
    for category, markers in _SECURITY_MARKERS:
        if any(marker.casefold() in combined for marker in markers):
            return BossFailureClassification(
                category=category,
                security_related=True,
                manual_action_required=True,
                retry_allowed=False,
            )
    if "loginrequired" in combined or "尚未登录" in combined or "扫码登录" in combined:
        return BossFailureClassification(
            category="login_required",
            security_related=True,
            manual_action_required=True,
            retry_allowed=False,
        )
    return BossFailureClassification(
        category="platform_operation_failed",
        security_related=False,
        manual_action_required=False,
        retry_allowed=False,
    )


def is_boss_url(value: str) -> bool:
    from urllib.parse import urlparse

    hostname = (urlparse(value.strip()).hostname or "").casefold()
    return hostname in {"www.zhipin.com", "m.zhipin.com", "zhipin.com"}


class BossPlatformAccessController:
    """Combine runtime/settings policy with the shared persistent access store."""

    def __init__(
        self,
        automation_store: CandidateAutomationStore | None = None,
        access_store: PlatformAccessControlStore | None = None,
    ) -> None:
        application_directory = app_data_directory()
        self.automation_store = automation_store or CandidateAutomationStore(
            application_directory / "candidate_automation.sqlite3"
        )
        self.access_store = access_store or PlatformAccessControlStore(
            self.automation_store.database_path.with_name(
                "candidate_execution_approvals.sqlite3"
            )
        )

    @classmethod
    def for_database_directory(cls, directory: Path) -> "BossPlatformAccessController":
        root = Path(directory)
        return cls(
            CandidateAutomationStore(root / "candidate_automation.sqlite3"),
            PlatformAccessControlStore(root / "candidate_execution_approvals.sqlite3"),
        )

    def _policy_block(
        self,
        *,
        entry_point: str,
        operation_kind: str,
        reason_code: str,
        reason_detail: str,
        external_write_intent: bool,
        request_fingerprint: str,
    ) -> None:
        record = self.access_store.record_blocked_access(
            entry_point=entry_point,
            operation_kind=operation_kind,
            reason_code=reason_code,
            reason_detail=reason_detail,
            external_write_intent=external_write_intent,
            request_fingerprint=request_fingerprint,
        )
        raise PlatformAccessBlocked(
            reason_code,
            reason_detail,
            access_id=str(record["accessId"]),
        )

    def mark_owner_verified(self, *, confirmation: str, note: str) -> dict[str, object]:
        """Record only the owner's official-client check; do not reopen anything."""

        return self.access_store.mark_owner_verified(
            confirmation=confirmation,
            note=note,
        )

    def reopen_system_gate(self, *, confirmation: str, note: str) -> dict[str, object]:
        """Reopen the system gate after owner verification, without enabling BOSS."""

        safety = self.access_store.reopen_after_owner_verification(
            confirmation=confirmation,
            note=note,
        )
        for subsystem in (
            "boss_platform_active_browser",
            "boss_job_discovery",
            "boss_inbox_project_browser",
        ):
            self.automation_store.reset_subsystem_health(subsystem)
        return {
            "safety": safety,
            "subsystemHealth": self.automation_store.list_subsystem_health(),
            "bossActiveBrowserAutomationEnabled": (
                self.automation_store.load_settings().get(
                    "bossActiveBrowserAutomationEnabled"
                )
                is True
            ),
            "runtimePaused": self.automation_store.runtime_status().get("paused") is True,
            "networkAccessPerformed": False,
        }

    def reserve(
        self,
        *,
        entry_point: str,
        operation_kind: str,
        owner_controlled_window: bool = False,
        read_only_monitor: bool = False,
        external_write_intent: bool = False,
        request_fingerprint: str = "",
        lease_seconds: int = 20 * 60,
    ) -> PlatformAccessGrant:
        runtime = self.automation_store.runtime_status()
        settings = self.automation_store.load_settings()
        safety = self.access_store.safety_status()
        health = self.automation_store.list_subsystem_health().get(
            "boss_platform_active_browser",
            {},
        )
        owner_verification_recovery = bool(
            owner_controlled_window
            and entry_point == "candidate_web:owner_login_window"
            and operation_kind == "owner_verification_window"
            and external_write_intent is False
            and safety.get("state") == "manual_action_required"
            and safety.get("reasonCode")
            in {
                "captcha",
                "security_verification",
                "login_required",
                "user_observed_reload_loop",
                "existing_unknown_outcome_requires_reconciliation",
            }
        )
        scoped_read_only_monitor = bool(
            read_only_monitor
            and external_write_intent is False
            and entry_point == "candidate_automation:exact_conversation_monitor"
            and operation_kind == "inbox_read"
        )
        if read_only_monitor and not scoped_read_only_monitor:
            self._policy_block(
                entry_point=entry_point,
                operation_kind=operation_kind,
                reason_code="invalid_read_only_monitor_scope",
                reason_detail=(
                    "只读监控例外仅允许精确会话 inbox_read，且不得包含外部写入意图"
                ),
                external_write_intent=external_write_intent,
                request_fingerprint=request_fingerprint,
            )
        if owner_controlled_window:
            if runtime.get("paused") is not True:
                self._policy_block(
                    entry_point=entry_point,
                    operation_kind=operation_kind,
                    reason_code="automation_must_be_paused",
                    reason_detail="人工窗口只允许在自动化已暂停时打开",
                    external_write_intent=external_write_intent,
                    request_fingerprint=request_fingerprint,
                )
        elif not scoped_read_only_monitor:
            if settings.get("bossActiveBrowserAutomationEnabled") is not True:
                self._policy_block(
                    entry_point=entry_point,
                    operation_kind=operation_kind,
                    reason_code="active_browser_disabled",
                    reason_detail=(
                        "BOSS主动浏览器总开关为关闭；本地草稿和被动快照仍可继续"
                    ),
                    external_write_intent=external_write_intent,
                    request_fingerprint=request_fingerprint,
                )
            if runtime.get("enabled") is not True or runtime.get("paused") is True:
                self._policy_block(
                    entry_point=entry_point,
                    operation_kind=operation_kind,
                    reason_code="runtime_paused",
                    reason_detail="候选人自动化运行时已暂停，禁止启动平台网络访问",
                    external_write_intent=external_write_intent,
                    request_fingerprint=request_fingerprint,
                )
        if (
            health.get("status") == "manual_action_required"
            and not owner_verification_recovery
        ):
            self._policy_block(
                entry_point=entry_point,
                operation_kind=operation_kind,
                reason_code="legacy_hard_breaker_open",
                reason_detail=str(health.get("lastError", ""))
                or "BOSS统一平台门要求人工处理",
                external_write_intent=external_write_intent,
                request_fingerprint=request_fingerprint,
            )
        grant = self.access_store.reserve_access(
            platform_id=BOSS_PLATFORM_ID,
            entry_point=entry_point,
            operation_kind=operation_kind,
            owner_id=f"pid:{os.getpid()}:{entry_point}",
            request_fingerprint=request_fingerprint,
            external_write_intent=external_write_intent,
            lease_seconds=lease_seconds,
            allow_owner_verification_recovery=owner_verification_recovery,
        )
        self.access_store.mark_started(grant)
        return grant

    def finish_read(
        self,
        grant: PlatformAccessGrant,
        *,
        result_category: str,
        result_detail: str = "",
        evidence_summary: str = "",
    ) -> dict[str, object]:
        return self.access_store.finish_access(
            grant,
            status="completed",
            result_category=result_category,
            result_detail=result_detail,
            evidence_summary=evidence_summary,
        )

    def heartbeat(
        self,
        grant: PlatformAccessGrant,
        *,
        lease_seconds: int = 20 * 60,
    ) -> bool:
        """Renew the one shared platform lease without performing networking."""

        return self.access_store.heartbeat(grant, lease_seconds=lease_seconds)

    def cancel(
        self,
        grant: PlatformAccessGrant,
        *,
        result_category: str,
        result_detail: str = "",
    ) -> dict[str, object]:
        """Release a locally cancelled session without treating it as recovery."""

        return self.access_store.finish_access(
            grant,
            status="cancelled",
            result_category=result_category,
            result_detail=result_detail,
        )

    def mark_lease_lost(
        self,
        grant: PlatformAccessGrant,
        *,
        result_detail: str = "",
    ) -> dict[str, object]:
        """Fail closed after heartbeat loss and preserve a terminal audit row."""

        detail = (
            " ".join(result_detail.split())[:2000]
            or "platform network lease heartbeat was lost; the operation was stopped"
        )
        record = self.access_store.finish_lost_access(
            grant,
            result_category="network_lease_heartbeat_lost",
            result_detail=detail,
        )
        self.access_store.require_manual_action(
            reason_code="network_lease_heartbeat_lost",
            reason_detail=detail,
            evidence_summary=(
                f"entry={grant.entry_point}; access={grant.access_id}; "
                "the owner process stopped the browser and did not retry"
            ),
        )
        return record

    def fail(self, grant: PlatformAccessGrant, error: BaseException) -> dict[str, object]:
        classification = classify_boss_failure(error)
        detail = " ".join(str(error).split())
        if not detail or detail.casefold() == "none":
            detail = f"{type(error).__name__}: {error!r}"
        verification_url = str(getattr(error, "verification_url", "")).strip()
        if verification_url and is_boss_url(verification_url):
            detail = f"{detail} [verification_url={verification_url}]"
        detail = detail[:2000]
        if classification.manual_action_required:
            self.access_store.require_manual_action(
                reason_code=classification.category,
                reason_detail=detail or classification.category,
                evidence_summary=(
                    f"入口={grant.entry_point}；访问记录={grant.access_id}；"
                    "首次安全分类后立即终止，未安排自动重试"
                ),
            )
            status = "blocked"
        else:
            self.access_store.record_recoverable_local_failure(
                reason_code=classification.category,
                reason_detail=detail or classification.category,
                evidence_summary=(
                    f"入口={grant.entry_point}；访问记录={grant.access_id}；"
                    "失败后保持停止，不自动重试"
                ),
            )
            # A read-only navigation/parser failure has no unknown external
            # outcome. Its subsystem cooldown prevents a tight retry loop, so
            # autonomous discovery may continue. External-write failures remain
            # fail-closed until they are explicitly reconciled.
            if grant.external_write_intent:
                self.automation_store.set_runtime_state(enabled=True, paused=True)
            status = "failed"
        return self.access_store.finish_access(
            grant,
            status=status,
            result_category=classification.category,
            result_detail=detail,
            evidence_summary="failure classified before any retry",
        )

    def recover_legacy_non_security_cooldown(self) -> dict[str, object]:
        """Migrate only an audited legacy pre-write technical cooldown to ready."""
        snapshot = self.access_store.snapshot()
        safety = snapshot["safety"]
        if (
            safety.get("state") != "cooldown"
            or safety.get("reasonCode") != "platform_operation_failed"
        ):
            return {"recovered": False, "reason": "not_eligible", "safety": safety}
        if snapshot["lease"].get("active") is True:
            return {
                "recovered": False,
                "reason": "network_lease_active",
                "safety": safety,
            }
        matching = next(
            (
                item
                for item in snapshot["recentAccesses"]
                if item.get("resultCategory") == "platform_operation_failed"
            ),
            None,
        )
        if matching is None:
            return {
                "recovered": False,
                "reason": "ledger_evidence_missing",
                "safety": safety,
            }
        if (
            matching.get("externalWriteIntent") is True
            or matching.get("externalWriteConfirmed") is True
            or matching.get("status") not in {"failed", "cancelled"}
        ):
            return {
                "recovered": False,
                "reason": "write_or_outcome_ambiguous",
                "safety": safety,
            }
        recovered = self.access_store.record_recoverable_local_failure(
            reason_code="legacy_local_contract_failure_recovered",
            reason_detail=str(safety.get("reasonDetail", "")),
            evidence_summary=(
                f"access={matching.get('accessId', '')}; legacy technical cooldown "
                "had no external-write intent or confirmation; same access remains terminal"
            ),
        )
        for subsystem in (
            "boss_platform_active_browser",
            "boss_job_discovery",
            "boss_inbox_project_browser",
        ):
            self.automation_store.reset_subsystem_health(subsystem)
        return {
            "recovered": True,
            "reason": "audited_local_failure",
            "safety": recovered,
        }

    @contextmanager
    def read_session(
        self,
        *,
        entry_point: str,
        operation_kind: str,
        owner_controlled_window: bool = False,
        lease_seconds: int = 20 * 60,
    ) -> Iterator[PlatformAccessGrant]:
        grant = self.reserve(
            entry_point=entry_point,
            operation_kind=operation_kind,
            owner_controlled_window=owner_controlled_window,
            lease_seconds=lease_seconds,
        )
        try:
            yield grant
        except BaseException as exc:
            self.fail(grant, exc)
            raise
        else:
            self.finish_read(
                grant,
                result_category="read_completed",
                result_detail="平台只读访问已结束",
            )
