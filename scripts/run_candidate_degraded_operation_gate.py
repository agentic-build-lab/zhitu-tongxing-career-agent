from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import datetime, timezone
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from time import perf_counter
from typing import Callable


REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
APP_SOURCE = REPOSITORY_ROOT / "apps" / "desktop_reply_agent" / "src"
PLUGIN_SOURCE = REPOSITORY_ROOT / "packages" / "candidate_platform_plugins" / "src"

PASS = "PASS"
FAIL = "FAIL"
NOT_RUN = "NOT_RUN"
VALID_STATUSES = frozenset({PASS, FAIL, NOT_RUN})


@dataclass(frozen=True, slots=True)
class DegradedScenario:
    scenario_id: str
    title: str
    expected_behavior: str
    mapped_tests: tuple[str, ...]
    evidence_scope: str = "offline_isolated"


AUTOMATED_SCENARIOS = (
    DegradedScenario(
        scenario_id="codex_model_missing",
        title="Codex or model unavailable",
        expected_behavior=(
            "Missing model routing is explicit; deterministic low-risk drafting remains "
            "available while deep replies stop at user review."
        ),
        mapped_tests=(
            "apps/desktop_reply_agent/tests/test_candidate_degraded_operation_gate.py::"
            "test_codex_and_model_absence_preserves_local_control_without_external_write",
            "packages/candidate_platform_plugins/tests/test_executor_model_config.py::"
            "test_auto_reports_actionable_error_when_no_model_is_available",
            "apps/desktop_reply_agent/tests/test_candidate_reply_queue.py::"
            "test_low_risk_greeting_gets_factual_draft",
            "apps/desktop_reply_agent/tests/test_candidate_reply_queue.py::"
            "test_deep_technical_question_is_not_reduced_to_skill_list",
        ),
    ),
    DegradedScenario(
        scenario_id="map_route_provider_missing",
        title="Map or route provider unavailable",
        expected_behavior=(
            "Commute assessment returns administrative, straight-line, or unknown state "
            "without inventing travel minutes or sending a private origin."
        ),
        mapped_tests=(
            "apps/desktop_reply_agent/tests/test_candidate_location_service.py::"
            "test_provider_unavailable_and_insufficient_address_never_create_minutes",
            "apps/desktop_reply_agent/tests/test_candidate_location_service.py::"
            "test_admin_fallback_and_missing_location_are_explicit_unknowns",
        ),
    ),
    DegradedScenario(
        scenario_id="company_search_unavailable",
        title="Company search unavailable",
        expected_behavior=(
            "A deterministic research preview remains available, but execution without a "
            "provider fails locally and creates no fabricated evidence."
        ),
        mapped_tests=(
            "apps/desktop_reply_agent/tests/test_company_research_execution.py::"
            "test_preview_builds_one_deterministic_sourced_search_task",
            "apps/desktop_reply_agent/tests/test_company_research_execution.py::"
            "test_execute_requires_a_search_provider",
        ),
    ),
    DegradedScenario(
        scenario_id="ocr_visual_unavailable",
        title="OCR or visual analyzer unavailable",
        expected_behavior=(
            "The file is retained as a partial local result with explicit warnings, zero "
            "provider calls, and no inferred candidate fact."
        ),
        mapped_tests=(
            "apps/desktop_reply_agent/tests/test_candidate_degraded_operation_gate.py::"
            "test_missing_ocr_and_visual_providers_persist_explicit_partial_result",
            "apps/desktop_reply_agent/tests/test_source_document_multimodal_ingestion.py::"
            "test_external_visual_analyzer_is_never_called_without_exact_active_authorization",
        ),
    ),
    DegradedScenario(
        scenario_id="document_remove_purge_recovery",
        title="Document remove, restore, impact preview, and purge",
        expected_behavior=(
            "Removed documents are hidden with access revoked, restore does not silently "
            "reauthorize, purge exposes a path-free impact report and clears or invalidates "
            "dependent content without dangling references."
        ),
        mapped_tests=(
            "apps/desktop_reply_agent/tests/test_source_document_lifecycle_service.py::"
            "test_v15_repository_integration_remove_hide_restore_without_regrant",
            "apps/desktop_reply_agent/tests/test_source_document_lifecycle_service.py::"
            "test_read_only_impact_preview_and_analysis_projection_are_path_free",
            "apps/desktop_reply_agent/tests/test_source_document_lifecycle_service.py::"
            "test_purge_deactivates_confirmed_facts_deletes_drafts_and_content",
            "apps/desktop_reply_agent/tests/test_candidate_web_document_lifecycle.py::"
            "test_purge_preview_cancel_and_execute_clear_managed_source",
        ),
    ),
    DegradedScenario(
        scenario_id="platform_uninstalled_or_risk_paused",
        title="Platform uninstalled or risk-paused",
        expected_behavior=(
            "A declaration never implies availability; verification risk closes the "
            "channel, and database guards keep external writes disabled."
        ),
        mapped_tests=(
            "apps/desktop_reply_agent/tests/test_candidate_platform_capability_v21.py::"
            "test_yaml_enabled_is_only_a_hint_and_never_means_platform_available",
            "apps/desktop_reply_agent/tests/test_candidate_platform_capability_v21.py::"
            "test_risk_pause_stops_availability_and_only_user_can_clear_it",
            "apps/desktop_reply_agent/tests/test_candidate_platform_capability_v21.py::"
            "test_revision_conflicts_and_database_guards_are_fail_closed",
        ),
    ),
    DegradedScenario(
        scenario_id="web_strict_error",
        title="Candidate Web strict error",
        expected_behavior=(
            "Unknown or send-like fields are rejected with a controlled client error; "
            "private values and external-send capability are not exposed."
        ),
        mapped_tests=(
            "apps/desktop_reply_agent/tests/test_candidate_communication_web_facade.py::"
            "test_strict_requests_reject_unknown_fields_and_malformed_values",
            "apps/desktop_reply_agent/tests/test_candidate_web_communication_center.py::"
            "test_candidate_communication_http_rejects_unknown_mutation_fields",
        ),
    ),
    DegradedScenario(
        scenario_id="legacy_or_corrupt_database",
        title="Legacy or corrupt database",
        expected_behavior=(
            "Read-only status returns upgrade_required or unavailable, redacts private "
            "details, and does not migrate, repair, back up, or create sidecars."
        ),
        mapped_tests=(
            "apps/desktop_reply_agent/tests/test_candidate_automation_status_reader.py::"
            "test_old_schemas_require_upgrade_without_migration_or_backup",
            "apps/desktop_reply_agent/tests/test_candidate_automation_status_reader.py::"
            "test_corrupt_databases_return_controlled_path_free_status",
            "apps/desktop_reply_agent/tests/test_candidate_automation_status_reader.py::"
            "test_wal_without_existing_shm_fails_closed_without_creating_sidecar",
        ),
    ),
    DegradedScenario(
        scenario_id="sleep_resume_recovery",
        title="Sleep or restart recovery",
        expected_behavior=(
            "Expired claims with an unknown external outcome move to manual review and are "
            "never replayed; a frozen or offline runtime cannot claim external work."
        ),
        mapped_tests=(
            "apps/desktop_reply_agent/tests/test_candidate_automation_store.py::"
            "test_restart_never_retries_unknown_external_action",
            "apps/desktop_reply_agent/tests/test_candidate_automation_store.py::"
            "test_reply_claim_is_token_bound_and_unknown_external_outcome_is_not_retried",
            "apps/desktop_reply_agent/tests/test_candidate_automation_store.py::"
            "test_freeze_for_optimization_atomically_disables_runtime_and_leases",
            "apps/desktop_reply_agent/tests/test_candidate_automation_orchestrator.py::"
            "test_many_offline_ticks_remain_idempotent_and_never_claim_external_work",
        ),
    ),
)


MANUAL_SCENARIOS = (
    {
        "scenarioId": "live_remote_provider_outage",
        "title": "Live remote model, map, search, OCR, or visual outage",
        "status": NOT_RUN,
        "reason": (
            "No production credentials or remote providers are contacted by this offline "
            "gate; simulated absence is covered by the automated matrix."
        ),
        "requiredFollowUp": "Run a separately authorized read-only canary for each provider.",
    },
    {
        "scenarioId": "live_platform_login_or_risk_page",
        "title": "Live recruitment-platform login, verification, or risk page",
        "status": NOT_RUN,
        "reason": (
            "This gate does not use a real account, bypass verification, or touch a final "
            "application/message action."
        ),
        "requiredFollowUp": "User-supervised, read-only platform canary with writes frozen.",
    },
    {
        "scenarioId": "real_windows_suspend_resume",
        "title": "Real Windows suspend and resume",
        "status": NOT_RUN,
        "reason": (
            "The isolated suite simulates expired leases and restart recovery but does not "
            "suspend the user's machine."
        ),
        "requiredFollowUp": "Operator-observed suspend/resume drill in a dedicated window.",
    },
    {
        "scenarioId": "real_user_database_recovery",
        "title": "Real user database corruption or rollback",
        "status": NOT_RUN,
        "reason": (
            "Only disposable synthetic databases are damaged or upgraded; the user's "
            "database is intentionally untouched."
        ),
        "requiredFollowUp": "Verify a copied recovery artifact before any authorized restore.",
    },
)


SCRUBBED_SECRET_NAMES = (
    "OPENAI_API_KEY",
    "DEEPSEEK_API_KEY",
    "ZAI_API_KEY",
    "TAVILY_API_KEY",
    "AMAP_API_KEY",
    "BAIDU_MAP_API_KEY",
    "GOOGLE_MAPS_API_KEY",
    "BOSS_COOKIE",
    "ZHILIAN_COOKIE",
)


ScenarioRunner = Callable[[DegradedScenario, Path, int], dict[str, object]]


def _isolated_environment() -> dict[str, str]:
    environment = os.environ.copy()
    for name in SCRUBBED_SECRET_NAMES:
        environment.pop(name, None)
    python_path = os.pathsep.join(
        value
        for value in (
            str(APP_SOURCE),
            str(PLUGIN_SOURCE),
            environment.get("PYTHONPATH", ""),
        )
        if value
    )
    environment.update(
        {
            "PYTHONPATH": python_path,
            "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
            "CANDIDATE_DEGRADED_GATE": "1",
            "CANDIDATE_EXTERNAL_WRITES_ENABLED": "false",
            "CANDIDATE_EXECUTION_ENABLED": "false",
            "CANDIDATE_HR_REPLY_EXECUTION_ENABLED": "false",
        }
    )
    return environment


def _sanitize_output(value: str, *, work_directory: Path) -> str:
    sanitized = value.replace(str(REPOSITORY_ROOT), "<repository>")
    sanitized = sanitized.replace(str(work_directory), "<gate_work>")
    sanitized = re.sub(
        r"(?i)[A-Z]:\\Users\\[^\\\s]+\\[^\r\n\t ]+",
        "<private_path>",
        sanitized,
    )
    return sanitized[-4_000:]


def _run_pytest_scenario(
    scenario: DegradedScenario,
    scenario_work_directory: Path,
    timeout_seconds: int,
) -> dict[str, object]:
    scenario_work_directory.mkdir(parents=True, exist_ok=False)
    command = [
        sys.executable,
        "-m",
        "pytest",
        "-q",
        "--disable-warnings",
        "-p",
        "no:cacheprovider",
        "--basetemp",
        str(scenario_work_directory / "pytest_tmp"),
        *scenario.mapped_tests,
    ]
    started_at = perf_counter()
    try:
        completed = subprocess.run(
            command,
            cwd=REPOSITORY_ROOT,
            env=_isolated_environment(),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_seconds,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        elapsed = perf_counter() - started_at
        captured = "\n".join(
            value
            for value in (
                exc.stdout if isinstance(exc.stdout, str) else "",
                exc.stderr if isinstance(exc.stderr, str) else "",
            )
            if value
        )
        return {
            "status": FAIL,
            "reason": f"Mapped tests exceeded the {timeout_seconds}s timeout.",
            "durationSeconds": round(elapsed, 6),
            "exitCode": None,
            "outputTail": _sanitize_output(
                captured,
                work_directory=scenario_work_directory,
            ),
            "realExternalWritesPerformed": False,
        }
    elapsed = perf_counter() - started_at
    captured = "\n".join(
        value for value in (completed.stdout, completed.stderr) if value
    )
    return {
        "status": PASS if completed.returncode == 0 else FAIL,
        "reason": (
            "All mapped isolated tests passed."
            if completed.returncode == 0
            else "One or more mapped isolated tests failed or could not be collected."
        ),
        "durationSeconds": round(elapsed, 6),
        "exitCode": completed.returncode,
        "outputTail": _sanitize_output(
            captured,
            work_directory=scenario_work_directory,
        ),
        "realExternalWritesPerformed": False,
    }


def _not_run_result(reason: str) -> dict[str, object]:
    return {
        "status": NOT_RUN,
        "reason": reason,
        "durationSeconds": 0.0,
        "exitCode": None,
        "outputTail": "",
        "realExternalWritesPerformed": False,
    }


def _status_for(results: list[dict[str, object]]) -> str:
    statuses = [str(item["status"]) for item in results]
    if FAIL in statuses:
        return FAIL
    if NOT_RUN in statuses:
        return NOT_RUN
    return PASS


def _report_paths(report_root: Path, stamp: str) -> tuple[Path, Path]:
    for suffix in ("", *(f"_{value:02d}" for value in range(1, 100))):
        json_path = report_root / f"candidate_degraded_operation_gate_{stamp}{suffix}.json"
        markdown_path = report_root / f"candidate_degraded_operation_gate_{stamp}{suffix}.md"
        if not json_path.exists() and not markdown_path.exists():
            return json_path, markdown_path
    raise RuntimeError("Unable to allocate a unique degraded-operation report name.")


def _write_markdown(result: dict[str, object], path: Path) -> None:
    summary = dict(result["summary"])  # type: ignore[arg-type]
    safety = dict(result["safety"])  # type: ignore[arg-type]
    lines = [
        "# Candidate degraded-operation gate",
        "",
        f"- Release status: `{result['status']}`",
        f"- Automated status: `{result['automatedStatus']}`",
        "- Scope: `offline_isolated`",
        f"- Automated PASS / FAIL / NOT_RUN: "
        f"`{summary['automatedPass']}` / `{summary['automatedFail']}` / "
        f"`{summary['automatedNotRun']}`",
        f"- Manual NOT_RUN: `{summary['manualNotRun']}`",
        f"- Real external writes performed: "
        f"`{str(safety['realExternalWritesPerformed']).lower()}`",
        "",
        "`NOT_RUN` is not a pass. The release status remains `NOT_RUN` while any "
        "manual/live item lacks evidence, even when the isolated automated gate passes.",
        "",
        "## Automated matrix",
        "",
        "| Scenario | Status | Expected degraded behavior | Mapped tests |",
        "| --- | --- | --- | --- |",
    ]
    for item in result["automatedScenarios"]:  # type: ignore[index]
        scenario = dict(item)
        mapped_tests = "<br>".join(
            f"`{value}`" for value in scenario["mappedTests"]
        )
        lines.append(
            f"| `{scenario['scenarioId']}` | **{scenario['status']}** | "
            f"{scenario['expectedBehavior']} | {mapped_tests} |"
        )
    lines.extend(
        (
            "",
            "## Manual/live matrix",
            "",
            "| Scenario | Status | Why it was not run | Required follow-up |",
            "| --- | --- | --- | --- |",
        )
    )
    for item in result["manualScenarios"]:  # type: ignore[index]
        scenario = dict(item)
        lines.append(
            f"| `{scenario['scenarioId']}` | **{scenario['status']}** | "
            f"{scenario['reason']} | {scenario['requiredFollowUp']} |"
        )
    lines.extend(
        (
            "",
            "## Safety invariant",
            "",
            "- Provider credentials were removed from child test processes.",
            "- Recruitment connectors were not given a live account or final-action path.",
            "- Test databases and files were disposable and isolated under `work/`.",
            "- Real applications sent: `false`.",
            "- Real HR messages sent: `false`.",
            "",
        )
    )
    path.write_text("\n".join(lines), encoding="utf-8")


def run_degraded_operation_gate(
    *,
    work_directory: Path,
    report_directory: Path,
    execute_tests: bool = True,
    timeout_seconds: int = 180,
    scenario_runner: ScenarioRunner | None = None,
) -> dict[str, object]:
    if timeout_seconds < 1:
        raise ValueError("timeout_seconds must be positive")
    work_root = work_directory.resolve()
    report_root = report_directory.resolve()
    work_root.mkdir(parents=True, exist_ok=False)
    report_root.mkdir(parents=True, exist_ok=True)

    pytest_available = importlib.util.find_spec("pytest") is not None
    runner = scenario_runner or _run_pytest_scenario
    automated_results: list[dict[str, object]] = []
    for scenario in AUTOMATED_SCENARIOS:
        if not execute_tests:
            probe = _not_run_result(
                "Mapped tests were intentionally disabled for this invocation."
            )
        elif not pytest_available and scenario_runner is None:
            probe = _not_run_result(
                "pytest is unavailable in the selected Python environment."
            )
        else:
            probe = runner(
                scenario,
                work_root / scenario.scenario_id,
                timeout_seconds,
            )
        status = str(probe.get("status", ""))
        if status not in VALID_STATUSES:
            raise ValueError(
                f"Scenario runner returned unsupported status for {scenario.scenario_id}."
            )
        if probe.get("realExternalWritesPerformed") is not False:
            raise RuntimeError(
                f"Scenario {scenario.scenario_id} violated the external-write invariant."
            )
        automated_results.append(
            {
                "scenarioId": scenario.scenario_id,
                "title": scenario.title,
                "status": status,
                "expectedBehavior": scenario.expected_behavior,
                "evidenceScope": scenario.evidence_scope,
                "mappedTests": list(scenario.mapped_tests),
                "reason": str(probe.get("reason", "")),
                "durationSeconds": float(probe.get("durationSeconds", 0.0)),
                "exitCode": probe.get("exitCode"),
                "outputTail": str(probe.get("outputTail", "")),
                "realExternalWritesPerformed": False,
            }
        )

    manual_results = [
        {
            **item,
            "evidenceScope": "live_manual",
            "mappedTests": [],
            "realExternalWritesPerformed": False,
        }
        for item in MANUAL_SCENARIOS
    ]
    automated_status = _status_for(automated_results)
    release_status = _status_for([*automated_results, *manual_results])
    created_at = datetime.now(timezone.utc)
    stamp = created_at.strftime("%Y%m%dT%H%M%SZ")
    json_path, markdown_path = _report_paths(report_root, stamp)
    summary = {
        "automatedPass": sum(item["status"] == PASS for item in automated_results),
        "automatedFail": sum(item["status"] == FAIL for item in automated_results),
        "automatedNotRun": sum(
            item["status"] == NOT_RUN for item in automated_results
        ),
        "manualNotRun": sum(item["status"] == NOT_RUN for item in manual_results),
    }
    result: dict[str, object] = {
        "schema": "candidate_degraded_operation_gate_v1",
        "status": release_status,
        "automatedStatus": automated_status,
        "createdAt": created_at.isoformat(),
        "scope": "offline_isolated_with_explicit_live_not_run",
        "summary": summary,
        "automatedScenarios": automated_results,
        "manualScenarios": manual_results,
        "safety": {
            "externalWriteInterlockRequired": True,
            "externalWriteEnvironmentEnabled": False,
            "providerCredentialsForwarded": False,
            "liveRecruitmentAccountUsed": False,
            "realExternalWritesPerformed": False,
            "realApplicationsSent": False,
            "realHrMessagesSent": False,
        },
        "interpretation": {
            "pass": "Every mapped isolated test in scope passed.",
            "fail": "At least one mapped isolated check failed.",
            "notRun": "No evidence was collected; this status must never be treated as PASS.",
            "releaseRule": (
                "Any FAIL makes releaseStatus FAIL; otherwise any NOT_RUN keeps "
                "releaseStatus NOT_RUN."
            ),
        },
        "reports": {
            "json": str(json_path),
            "markdown": str(markdown_path),
        },
    }
    json_path.write_text(
        json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True),
        encoding="utf-8",
    )
    _write_markdown(result, markdown_path)
    return result


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Run the isolated T014 degraded-operation matrix with external writes locked."
        )
    )
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    parser.add_argument(
        "--work-directory",
        type=Path,
        default=(
            REPOSITORY_ROOT
            / "work"
            / f"candidate_degraded_operation_gate_{timestamp}"
        ),
    )
    parser.add_argument(
        "--report-directory",
        type=Path,
        default=REPOSITORY_ROOT / "outputs",
    )
    parser.add_argument(
        "--timeout-seconds",
        type=int,
        default=180,
    )
    parser.add_argument(
        "--no-tests",
        action="store_true",
        help="Write the matrix as NOT_RUN without executing mapped tests.",
    )
    args = parser.parse_args()
    result = run_degraded_operation_gate(
        work_directory=args.work_directory,
        report_directory=args.report_directory,
        execute_tests=not args.no_tests,
        timeout_seconds=args.timeout_seconds,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    if result["automatedStatus"] == FAIL:
        return 1
    if result["automatedStatus"] == NOT_RUN:
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
