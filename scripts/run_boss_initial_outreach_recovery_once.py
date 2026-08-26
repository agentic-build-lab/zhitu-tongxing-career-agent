from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from desktop_reply_agent.boss_desktop_execution import (
    INITIAL_OUTREACH_NAVIGATION_LABEL,
    BossDesktopExecutionRequest,
    BossDesktopExecutionRunner,
    PywinautoBossDesktopBackend,
    _company_visible,
    _contains_text,
)
from desktop_reply_agent.boss_job_adapter import BossJobAdapter
from desktop_reply_agent.boss_platform_access import (
    BossPlatformAccessController,
    classify_boss_failure,
)
from desktop_reply_agent.boss_safety_center import BossSafetyCenterService
from desktop_reply_agent.boss_three_company_batch import bind_stable_action_fingerprint
from desktop_reply_agent.boss_visible_job_adapter import (
    _deduplicated_lines,
    extract_visible_jd,
    extract_visible_recruiter,
)
from desktop_reply_agent.browser_automation import BrowserRuntime
from desktop_reply_agent.candidate_automation_store import CandidateAutomationStore
from desktop_reply_agent.candidate_reply_execution import CandidateReplyExecutionService
from desktop_reply_agent.career_models import ApplicationStatus
from desktop_reply_agent.career_store import CareerRepository
from desktop_reply_agent.config import app_data_directory
from desktop_reply_agent.job_import_service import JobImportService
from desktop_reply_agent.job_listing_status import ACTIVE_PUBLIC
from desktop_reply_agent.job_source_adapter import BrowserJobListing
from desktop_reply_agent.platform_application_preview import PlatformApplicationPreviewService

from run_boss_two_open_exact_outreach import (
    _BoundActionFailure,
    _execute_bound_action,
    _normalize_message,
    _prepare_draft,
    _wait_for_exact_job,
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _write_receipt(path: Path, receipt: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(receipt, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Recover exactly one BOSS initial message after the application was "
            "already platform-confirmed. This command never clicks Apply."
        )
    )
    parser.add_argument("--opportunity-id", required=True)
    parser.add_argument("--message-file", required=True)
    parser.add_argument("--receipt-file", required=True)
    parser.add_argument(
        "--confirm-message-only-after-verified",
        action="store_true",
    )
    args = parser.parse_args()
    if not args.confirm_message_only_after_verified:
        raise SystemExit("--confirm-message-only-after-verified is required")

    try:
        import pywinauto  # noqa: F401
    except ImportError as exc:
        raise SystemExit("Use work/.venv/Scripts/python.exe for visible BOSS execution") from exc

    workspace = Path(__file__).resolve().parents[1]
    message_path = Path(args.message_file).resolve(strict=True)
    receipt_path = Path(args.receipt_file).resolve()
    try:
        receipt_path.relative_to(workspace)
    except ValueError as exc:
        raise SystemExit("--receipt-file must stay inside the workspace") from exc
    message = _normalize_message(message_path.read_text(encoding="utf-8"))
    if not 1 <= len(message) <= 1000:
        raise SystemExit("message must contain 1 to 1000 characters")

    repository = CareerRepository()
    opportunity = repository.get_opportunity(args.opportunity_id)
    if opportunity is None:
        raise SystemExit("exact opportunity does not exist")
    if opportunity.status == ApplicationStatus.HR_CHAT:
        raise SystemExit("initial outreach is already platform-confirmed")
    if opportunity.status != ApplicationStatus.APPLIED:
        raise SystemExit("message-only recovery requires a confirmed applied opportunity")
    expected_external_id = BossJobAdapter.detail_external_id(opportunity.source_url)
    known_complete_jd = opportunity.jd_text.strip()
    if (
        opportunity.listing_status != ACTIVE_PUBLIC
        or len(known_complete_jd) < 80
        or not opportunity.last_verified_at
    ):
        raise SystemExit(
            "exact opportunity lacks a current, complete, previously verified JD"
        )
    try:
        last_verified = datetime.fromisoformat(opportunity.last_verified_at)
    except ValueError as exc:
        raise SystemExit("exact opportunity has an invalid last_verified_at") from exc
    if last_verified.tzinfo is None:
        last_verified = last_verified.replace(tzinfo=timezone.utc)
    if datetime.now(timezone.utc) - last_verified > timedelta(hours=2):
        raise SystemExit("exact opportunity JD verification is older than two hours")

    automation_store = CandidateAutomationStore(
        app_data_directory() / "candidate_automation.sqlite3"
    )
    boss_access = BossPlatformAccessController(automation_store)
    safety = BossSafetyCenterService(automation_store, boss_access)
    platform = PlatformApplicationPreviewService(repository)
    reply_service = CandidateReplyExecutionService(repository, automation_store, platform)
    runtime = BrowserRuntime()
    runner = BossDesktopExecutionRunner(
        approval_store=platform.approval_store,
        boss_access=boss_access,
        browser_runtime=runtime,
    )

    receipt: dict[str, Any] = {
        "opportunityId": opportunity.opportunity_id,
        "companyName": opportunity.company_name,
        "jobTitle": opportunity.job_title,
        "startedAt": _utc_now(),
        "visibleSessionCount": 0,
        "reloadAttempted": False,
        "application": {
            "status": "previously_platform_confirmed",
            "clickedInThisRun": False,
        },
        "message": {"status": "not_started", "confirmed": False},
        "status": "started",
    }
    campaign: dict[str, object] | None = None
    grant = None
    message_request: BossDesktopExecutionRequest | None = None
    current_failure: _BoundActionFailure | None = None
    return_code = 4
    enabled = False
    try:
        platform.pause_all_automation_campaigns()
        settings = automation_store.load_settings()
        settings.update(
            {
                "automationPlatformScopes": ["boss_jobs_candidate"],
                "automationActionScopes": ["hr_message"],
            }
        )
        automation_store.save_settings(settings)
        automation_store.record_control_event(
            "automation_scope_selected_for_explicit_action",
            payload={
                "platformScopes": ["boss_jobs_candidate"],
                "actionScopes": ["hr_message"],
                "authorizationNote": (
                    "Owner verified BOSS and requested the pending exact initial outreach"
                ),
                "networkAccessPerformed": False,
                "externalWritePerformed": False,
            },
        )
        safety.set_manual_external_send_enabled(
            True,
            owner_confirmed=True,
            note=(
                "Owner completed BOSS verification and explicitly requested continuing "
                "the one pending initial message after confirmed application"
            ),
        )
        enabled = True
        # The master switch creates a broad campaign for normal operation. This
        # recovery replaces it with a one-job, one-message grant.
        platform.pause_all_automation_campaigns()
        campaign = platform.create_automation_campaign(
            opportunity_id=opportunity.opportunity_id,
            job_title_terms=[opportunity.job_title],
            expires_at=(datetime.now(timezone.utc) + timedelta(minutes=30)).isoformat(),
            max_applications=0,
            max_hr_messages=1,
        )
        campaign_id = str(campaign["campaignId"])
        fingerprint = sha256(
            (
                "boss_initial_outreach_recovery_after_confirmed_application|"
                + opportunity.opportunity_id
                + "|"
                + sha256(message.encode("utf-8")).hexdigest()
                + "|"
                + campaign_id
            ).encode("utf-8")
        ).hexdigest()
        grant = boss_access.reserve(
            entry_point="candidate_automation:initial_outreach_recovery_once",
            operation_kind="initial_outreach_after_confirmed_application",
            external_write_intent=True,
            request_fingerprint=fingerprint,
            lease_seconds=10 * 60,
        )

        backend = PywinautoBossDesktopBackend()
        with runtime.open_visible_session("boss_jobs", opportunity.source_url):
            receipt["visibleSessionCount"] = 1
            identity = SimpleNamespace(
                job_title=opportunity.job_title,
                company_name=opportunity.company_name,
            )
            snapshot = _wait_for_exact_job(
                backend,
                runner,
                identity,  # type: ignore[arg-type]
                expected_external_id=expected_external_id,
                known_complete_jd=known_complete_jd,
                timeout_seconds=25.0,
            )
            values = backend.accessible_text(snapshot)
            combined = " ".join((snapshot.window_title, *values))
            if not _contains_text(combined, opportunity.recruiter_name):
                raise RuntimeError(
                    "The exact job page did not visibly confirm the bound recruiter"
                )
            if not _contains_text(combined, INITIAL_OUTREACH_NAVIGATION_LABEL):
                raise RuntimeError(
                    "The confirmed application page did not expose one Continue Chat control"
                )
            visible_jd_text = extract_visible_jd(values)
            jd_text = (
                visible_jd_text
                if len(visible_jd_text) >= 80
                else known_complete_jd
            )
            recruiter_name, recruiter_activity = extract_visible_recruiter(values)
            if recruiter_name and not _contains_text(recruiter_name, opportunity.recruiter_name):
                raise RuntimeError("The visible recruiter changed before initial outreach")
            evidence = runtime.save_text_evidence(
                "boss_message_recovery_exact_detail",
                opportunity.source_url,
                "\n".join(_deduplicated_lines(values)),
            )
            captured_at = _utc_now()
            listing = BrowserJobListing(
                external_id=expected_external_id,
                source=opportunity.source,
                company_name=opportunity.company_name,
                job_title=opportunity.job_title,
                city=opportunity.city,
                salary_text=opportunity.salary_text,
                detail_url=opportunity.source_url,
                jd_text=jd_text,
                published_at=opportunity.published_at,
                employment_type=opportunity.employment_type,
                source_page_url=opportunity.source_url,
                source_page_title=snapshot.window_title,
                evidence_path=str(evidence),
                raw_metadata={
                    "campaign_bound_exact_target_snapshot": True,
                    "campaign_id": campaign_id,
                    "visible_desktop_exact_verification": True,
                    "browser_control_surface": "windows_accessibility",
                    "headless": False,
                    "already_contacted": True,
                    "new_contact_available": False,
                    "captured_without_reload": True,
                    "message_only_after_confirmed_application": True,
                    "jd_reused_from_fresh_exact_read": bool(
                        len(visible_jd_text) < 80
                    ),
                },
                captured_at=captured_at,
                recruiter_name=recruiter_name or opportunity.recruiter_name,
                recruiter_activity_text=(
                    recruiter_activity or opportunity.recruiter_activity_text
                ),
                recruiter_activity_observed_at=captured_at,
                recruiter_activity_source="boss_visible_exact_job_page",
                listing_status=ACTIVE_PUBLIC,
                listing_status_reason=(
                    "Exact visible BOSS job exposed Continue Chat and matched a "
                    "fresh complete exact-job read"
                    if len(visible_jd_text) < 80
                    else "Exact visible BOSS job exposed a complete JD and Continue Chat"
                ),
                listing_status_observed_at=captured_at,
                listing_status_source="visible_exact_job_page",
            )
            imported = JobImportService(repository).import_listings([listing])
            if imported.opportunity_ids != (opportunity.opportunity_id,):
                raise RuntimeError("The exact snapshot did not bind to the existing opportunity")
            current = repository.get_opportunity(opportunity.opportunity_id)
            if current is None:
                raise RuntimeError("The exact opportunity disappeared after snapshot import")
            current.status = ApplicationStatus.APPLIED
            current.next_action = "Confirmed applied; pending one bound initial outreach"
            repository.upsert_opportunity(current)
            receipt["campaignBoundSnapshot"] = {
                "campaignId": campaign_id,
                "evidencePath": str(evidence),
                "capturedAt": captured_at,
            }

            # Rebuild after the campaign-bound import so every source and
            # analysis fingerprint is current for this exact send.
            draft_id = _prepare_draft(
                repository,
                opportunity_id=opportunity.opportunity_id,
                message=message,
            )
            payload = reply_service.create_initial_outreach_request(
                draft_id,
                campaign_id=campaign_id,
            )
            payload = bind_stable_action_fingerprint(
                payload,
                opportunity_id=opportunity.opportunity_id,
                action_kind="hr_message",
                message=message,
            )
            message_request = BossDesktopExecutionRequest.from_payload(payload)
            outcome = _execute_bound_action(
                runner,
                backend,
                message_request,
                backend.snapshot(),
            )
            receipt["message"] = {
                "status": outcome.recorded_status,
                "confirmed": outcome.confirmed,
                "executionPreviewId": outcome.execution_preview_id,
                "messageSha256": sha256(message.encode("utf-8")).hexdigest(),
            }
            if not outcome.confirmed:
                boss_access.access_store.require_manual_action(
                    reason_code="external_write_not_platform_confirmed",
                    reason_detail=(
                        "The initial message action ran but visible confirmation was ambiguous"
                    ),
                    evidence_summary=(
                        f"message_preview={outcome.execution_preview_id}; no retry"
                    ),
                )
                boss_access.access_store.finish_access(
                    grant,
                    status="unknown_outcome",
                    result_category="initial_outreach_not_platform_confirmed",
                    result_detail=(
                        "Application was previously confirmed; initial message was ambiguous"
                    ),
                )
                grant = None
                raise RuntimeError("initial message outcome was ambiguous; stopped without retry")

        completed = boss_access.access_store.finish_access(
            grant,
            status="completed",
            result_category="platform_confirmed_initial_outreach_only",
            result_detail=(
                "Previously confirmed application was not clicked; one initial message was confirmed"
            ),
            evidence_summary=(
                f"message_preview={receipt['message']['executionPreviewId']};"
                "visible_sessions=1;reload=false;application_click=false"
            ),
            external_write_confirmed=True,
            platform_confirmation_ref=str(receipt["message"]["executionPreviewId"]),
        )
        grant = None
        current = repository.get_opportunity(opportunity.opportunity_id)
        if current is not None:
            current.status = ApplicationStatus.HR_CHAT
            current.next_action = "Wait for recruiter response; do not resend initial outreach"
            repository.upsert_opportunity(current)
        if message_request is not None:
            try:
                receipt["localConversationRecord"] = {
                    "status": "recorded",
                    **automation_store.record_confirmed_outgoing_message(
                        conversation_id=message_request.conversation_id,
                        opportunity_id=message_request.opportunity_id,
                        recruiter_name=message_request.recruiter_name,
                        company_name=message_request.company_name,
                        job_title=message_request.job_title,
                        message_text=message_request.expected_text,
                        platform_confirmation_ref=str(
                            receipt["message"]["executionPreviewId"]
                        ),
                        action_type="first_outreach",
                        observed_at=str(completed.get("completedAt", "")),
                    ),
                }
            except Exception as exc:
                receipt["localConversationRecord"] = {
                    "status": "failed",
                    "reason": " ".join(str(exc).split())[:1000],
                }
        receipt["status"] = "completed"
        return_code = 0
        return 0
    except _BoundActionFailure as exc:
        current_failure = exc
        if grant is not None:
            if exc.consumed:
                boss_access.access_store.require_manual_action(
                    reason_code="desktop_external_write_unknown_outcome",
                    reason_detail=str(exc)[:2000],
                    evidence_summary=(
                        f"message_preview={exc.execution_preview_id};no retry"
                    ),
                )
                boss_access.access_store.finish_access(
                    grant,
                    status="unknown_outcome",
                    result_category="desktop_external_write_unknown_outcome",
                    result_detail=str(exc)[:2000],
                )
            else:
                boss_access.fail(grant, exc.__cause__ or exc)
            grant = None
        receipt["status"] = "stopped"
        receipt["reason"] = str(exc)[:2000]
        receipt["failedAction"] = exc.action_kind
        receipt["actionConsumed"] = exc.consumed
        return 4
    except BaseException as exc:
        if grant is not None:
            boss_access.fail(grant, exc)
            grant = None
        receipt["status"] = "stopped"
        receipt["reason"] = " ".join(str(exc).split())[:2000]
        return 4
    finally:
        platform.pause_all_automation_campaigns()
        receipt["automationMasterSwitchLeftEnabled"] = enabled
        receipt["returnCode"] = return_code
        receipt["completedAt"] = _utc_now()
        if current_failure is not None:
            receipt["failurePreviewId"] = current_failure.execution_preview_id
        _write_receipt(receipt_path, receipt)
        print(json.dumps(receipt, ensure_ascii=True))


if __name__ == "__main__":
    raise SystemExit(main())
