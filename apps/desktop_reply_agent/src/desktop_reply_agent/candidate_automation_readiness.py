from __future__ import annotations

import os
from pathlib import Path
import subprocess

from candidate_platform_plugins import (
    EXECUTOR_MODEL_ENVIRONMENT_NAMES,
    PlatformPluginRegistry,
    select_executor_model,
)

from .browser_automation import BrowserRuntime
from .candidate_automation_orchestrator import CandidateAutomationConfig
from .candidate_automation_status_reader import CandidateAutomationStatusReader
from .career_read_only_reader import CareerDatabaseReadOnlyReader


EXECUTOR_ENVIRONMENT_NAMES = EXECUTOR_MODEL_ENVIRONMENT_NAMES


def _executor_environment_value(name: str, repository_root: Path) -> str:
    if name not in EXECUTOR_ENVIRONMENT_NAMES:
        return ""
    process_value = os.environ.get(name, "").strip()
    if process_value:
        return process_value
    path = repository_root / ".env"
    if not path.is_file():
        return ""
    try:
        lines = path.read_text(encoding="utf-8-sig").splitlines()
    except OSError:
        return ""
    for raw_line in lines:
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        if key.strip() != name:
            continue
        normalized = value.strip()
        if (
            len(normalized) >= 2
            and normalized[0] == normalized[-1]
            and normalized[0] in {"'", '"'}
        ):
            normalized = normalized[1:-1]
        return normalized.strip()
    return ""


class CandidateAutomationReadinessService:
    """Offline, side-effect-free candidate automation preflight."""

    def __init__(
        self,
        career_reader: CareerDatabaseReadOnlyReader,
        automation_reader: CandidateAutomationStatusReader,
        *,
        repository_root: Path | None = None,
    ) -> None:
        self.career_reader = career_reader
        self.automation_reader = automation_reader
        self.repository_root = (
            repository_root.resolve()
            if repository_root is not None
            else Path(__file__).resolve().parents[4]
        )

    @staticmethod
    def _check(
        checks: list[dict[str, object]],
        name: str,
        ok: bool,
        detail: str,
        *,
        required: bool = True,
    ) -> None:
        checks.append(
            {
                "name": name,
                "status": "passed" if ok else "blocked" if required else "warning",
                "detail": detail,
            }
        )

    @staticmethod
    def _profile_has_value(
        profile: dict[str, object],
        *keys: str,
    ) -> bool:
        return any(bool(profile.get(key)) for key in keys)

    @staticmethod
    def _profile_is_configured(profile: dict[str, object]) -> bool:
        """Check readiness without depending on privacy-redacted identity fields."""

        return bool(
            profile.get("fact_fingerprint")
            and profile.get("target_roles")
        )

    def _read_profile(
        self,
        career_database: dict[str, object],
    ) -> dict[str, object]:
        if career_database.get("state") != "ready":
            return {}
        try:
            payload = self.career_reader.profile()
        except Exception:
            return {}
        return payload if isinstance(payload, dict) else {}

    def inspect(self) -> dict[str, object]:
        checks: list[dict[str, object]] = []
        automation_status = self.automation_reader.status()
        settings = dict(automation_status["settings"])
        runtime = dict(automation_status["runtime"])
        automation_database = dict(automation_status["database"])
        approval_database = dict(
            automation_status["executionApprovalDatabase"]
        )
        career_database = self.career_reader.database_health()

        self._check(
            checks,
            "career_database",
            career_database.get("state") == "ready",
            f"career database state: {career_database.get('state', 'unavailable')}",
        )
        self._check(
            checks,
            "automation_database",
            automation_database.get("state") == "ready",
            (
                "candidate automation database state: "
                f"{automation_database.get('state', 'unavailable')}"
            ),
        )

        profile = self._read_profile(career_database)
        profile_configured = self._profile_is_configured(profile)
        self._check(
            checks,
            "candidate_profile",
            profile_configured,
            (
                "candidate profile and target roles are configured"
                if profile_configured
                else "candidate profile or target roles are missing"
            ),
        )
        self._check(
            checks,
            "search_locations",
            self._profile_has_value(
                profile,
                "preferred_cities",
                "current_city",
            ),
            (
                "candidate search location is configured"
                if self._profile_has_value(
                    profile,
                    "preferred_cities",
                    "current_city",
                )
                else "candidate search location is missing"
            ),
        )
        self._check(
            checks,
            "candidate_evidence",
            self._profile_has_value(
                profile,
                "skills",
                "projects",
                "work_experience",
            ),
            (
                "candidate evidence is configured"
                if self._profile_has_value(
                    profile,
                    "skills",
                    "projects",
                    "work_experience",
                )
                else "candidate skills, projects, or work experience are missing"
            ),
        )

        plugin = PlatformPluginRegistry().get("boss_jobs_candidate")
        self._check(
            checks,
            "boss_candidate_plugin",
            bool(
                plugin
                and plugin.enabled
                and {"collect_jobs", "fill_application", "contact_hr"}
                <= set(plugin.capabilities)
            ),
            "BOSS candidate plugin supports discovery, application preview, and HR contact",
        )

        try:
            executable = BrowserRuntime.browser_executable("chrome")
            browser_ok = executable.is_file()
        except Exception:
            browser_ok = False
        self._check(
            checks,
            "project_browser",
            browser_ok,
            (
                "project browser executable is available"
                if browser_ok
                else "project browser executable is unavailable"
            ),
        )

        executor_python = (
            self.repository_root
            / "work"
            / "candidate_application_executor"
            / ".venv"
            / "Scripts"
            / "python.exe"
        )
        executor_ok = executor_python.is_file()
        executor_detail = (
            "isolated executor environment is available"
            if executor_ok
            else "isolated executor environment is unavailable"
        )
        if executor_ok:
            completed = subprocess.run(
                [
                    str(executor_python),
                    "-c",
                    (
                        "import browser_use, candidate_application_executor, "
                        "candidate_platform_plugins; print('ok')"
                    ),
                ],
                cwd=self.repository_root,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=30,
                check=False,
            )
            executor_ok = completed.returncode == 0
            if not executor_ok:
                executor_detail = "isolated executor dependency check failed"
        self._check(
            checks,
            "isolated_executor",
            executor_ok,
            executor_detail,
        )

        try:
            config = CandidateAutomationConfig(
                minimum_total_score=int(settings.get("minimumTotalScore", 65)),
                minimum_fit_score=int(settings.get("minimumFitScore", 60)),
                maximum_blocking_gaps=int(
                    settings.get("maximumBlockingGaps", 0)
                ),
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
                    settings.get(
                        "discoveryCycleCooldownSeconds",
                        12 * 60 * 60,
                    )
                ),
                schedule_jitter_seconds=int(
                    settings.get("scheduleJitterSeconds", 5 * 60)
                ),
                platform_security_cooldown_seconds=int(
                    settings.get("platformSecurityCooldownSeconds", 60 * 60)
                ),
                discovery_enabled=settings.get("discoveryEnabled") is not False,
                inbox_sync_enabled=settings.get("inboxSyncEnabled") is not False,
                hr_reply_execution_enabled=(
                    settings.get("hrReplyExecutionEnabled") is True
                ),
                grounded_professional_replies_enabled=(
                    settings.get("groundedProfessionalRepliesEnabled") is True
                ),
                execution_enabled=settings.get("executionEnabled") is True,
                execution_mode=str(
                    settings.get("executionMode", "semi_automatic")
                ),
                resume_path="",
                maximum_enqueue_per_tick=int(
                    settings.get("maximumEnqueuePerTick", 1)
                ),
            )
            config.validate()
            config_ok = True
        except Exception:
            config_ok = False
        self._check(
            checks,
            "automation_configuration",
            config_ok,
            (
                "candidate automation configuration is valid"
                if config_ok
                else "candidate automation configuration is invalid"
            ),
        )

        model_selection = select_executor_model(
            {
                name: _executor_environment_value(
                    name,
                    self.repository_root,
                )
                for name in EXECUTOR_ENVIRONMENT_NAMES
            }
        )
        self._check(
            checks,
            "executor_model",
            model_selection.ready,
            (
                "executor model routing is ready"
                if model_selection.ready
                else "executor model routing is unavailable"
            ),
            required=settings.get("executionEnabled") is True,
        )

        self._check(
            checks,
            "execution_approval_database",
            approval_database.get("state") == "ready",
            (
                "execution approval database state: "
                f"{approval_database.get('state', 'unavailable')}"
            ),
            required=settings.get("executionEnabled") is True,
        )
        campaigns = [
            campaign
            for campaign in automation_status["automationCampaigns"]
            if isinstance(campaign, dict)
            and campaign.get("status") == "active"
        ]
        self._check(
            checks,
            "active_automation_campaign",
            bool(campaigns),
            (
                f"active automation campaigns: {len(campaigns)}"
                if campaigns
                else "no active automation campaign"
            ),
            required=settings.get("executionEnabled") is True,
        )
        self._check(
            checks,
            "external_action_switch",
            settings.get("executionEnabled") is True,
            (
                "external action switch is enabled"
                if settings.get("executionEnabled") is True
                else "external action switch remains disabled"
            ),
            required=False,
        )
        self._check(
            checks,
            "external_write_interlock",
            automation_status["externalWriteInterlock"].get(
                "globalExternalWritesEnabled"
            )
            is True,
            (
                "global external-write interlock is enabled"
                if automation_status["externalWriteInterlock"].get(
                    "globalExternalWritesEnabled"
                )
                is True
                else "global external-write interlock remains locked"
            ),
            required=settings.get("executionEnabled") is True,
        )
        self._check(
            checks,
            "boss_login_state",
            False,
            "offline diagnostics do not access the recruitment platform login state",
            required=False,
        )

        blockers = [item for item in checks if item["status"] == "blocked"]
        warnings = [item for item in checks if item["status"] == "warning"]
        return {
            "status": "ready" if not blockers else "blocked",
            "readyForCandidateTrial": not blockers,
            "externalActionsEnabled": settings.get("executionEnabled") is True,
            "runtime": runtime,
            "careerDatabase": career_database,
            "automationDatabase": automation_database,
            "executionApprovalDatabase": approval_database,
            "checks": checks,
            "blockerCount": len(blockers),
            "warningCount": len(warnings),
        }
