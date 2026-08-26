from __future__ import annotations

import argparse
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
import time
from typing import Any

from desktop_reply_agent.application_draft import ApplicationDraftService
from desktop_reply_agent.boss_desktop_execution import (
    BOSS_PLUGIN_NAME,
    BossDesktopBindingMismatch,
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
from desktop_reply_agent.career_models import (
    ApplicationStatus,
    application_draft_content_hash,
    opportunity_source_fingerprint,
)
from desktop_reply_agent.career_store import CareerRepository
from desktop_reply_agent.config import app_data_directory
from desktop_reply_agent.job_import_service import JobImportService
from desktop_reply_agent.job_listing_status import ACTIVE_PUBLIC
from desktop_reply_agent.job_source_adapter import BrowserJobListing
from desktop_reply_agent.platform_application_preview import PlatformApplicationPreviewService


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _normalize_message(value: str) -> str:
    paragraphs = [
        " ".join(part.split())
        for part in value.replace("\r\n", "\n").split("\n\n")
        if part.strip()
    ]
    return "\n\n".join(paragraphs)


@dataclass(frozen=True, slots=True)
class _ActionOutcome:
    action_kind: str
    execution_preview_id: str
    consumed: bool
    confirmed: bool
    recorded_status: str


class _BoundActionFailure(RuntimeError):
    def __init__(
        self,
        message: str,
        *,
        action_kind: str,
        execution_preview_id: str,
        consumed: bool,
    ) -> None:
        super().__init__(message)
        self.action_kind = action_kind
        self.execution_preview_id = execution_preview_id
        self.consumed = consumed


def _prepare_draft(
    repository: CareerRepository,
    *,
    opportunity_id: str,
    message: str,
) -> str:
    service = ApplicationDraftService(repository)
    latest = repository.list_application_drafts(opportunity_id, limit=1)
    if latest:
        draft = latest[0]
    else:
        created = service.create(opportunity_id, advisory_only_constraints=True)
        draft_id = str(created.get("draft_id", created.get("draftId", ""))).strip()
        draft = repository.get_application_draft(draft_id)
        if draft is None:
            raise RuntimeError("The local application draft could not be created")
    opportunity = repository.get_opportunity(opportunity_id)
    if opportunity is None:
        raise RuntimeError("The exact opportunity disappeared while preparing its draft")
    content_hash = application_draft_content_hash(draft.resume_markdown, message)
    source_fingerprint = opportunity_source_fingerprint(opportunity)
    profile_fingerprint = service._candidate_facts_fingerprint(opportunity_id)
    analysis_fingerprint = repository.analysis_context_fingerprint(opportunity_id)
    if (
        draft.message_draft == message
        and draft.status == "draft"
        and draft.content_hash == content_hash
        and draft.source_fingerprint == source_fingerprint
        and draft.profile_fingerprint == profile_fingerprint
        and draft.analysis_context_fingerprint == analysis_fingerprint
    ):
        return draft.draft_id
    updated = replace(
        draft,
        message_draft=message,
        status="draft",
        approval_note=(
            "User explicitly authorized this exact post-verification BOSS application "
            "and company-specific initial outreach"
        ),
        content_hash=content_hash,
        source_fingerprint=source_fingerprint,
        profile_fingerprint=profile_fingerprint,
        analysis_context_fingerprint=analysis_fingerprint,
        approved_content_hash="",
        approved_source_fingerprint="",
        approved_profile_fingerprint="",
        approved_analysis_context_fingerprint="",
        approved_resume_revision_id="",
        approved_resume_revision_content_hash="",
        approved_at="",
        version=draft.version + 1,
        updated_at=_utc_now(),
    )
    repository.save_application_draft(updated, expected_version=draft.version)
    service.get(updated.draft_id)
    return updated.draft_id


def _wait_for_exact_job(
    backend: PywinautoBossDesktopBackend,
    runner: BossDesktopExecutionRunner,
    request: BossDesktopExecutionRequest,
    *,
    expected_external_id: str,
    known_complete_jd: str = "",
    timeout_seconds: float = 20.0,
) -> object:
    deadline = time.monotonic() + timeout_seconds
    snapshot = backend.wait_for_snapshot(timeout_seconds=timeout_seconds)
    while True:
        runner._raise_for_security(snapshot)
        values = backend.accessible_text(snapshot)
        visible_body = " ".join(values)
        current_url = backend.current_url(snapshot)
        observed_external_id = ""
        try:
            observed_external_id = BossJobAdapter.detail_external_id(current_url)
        except ValueError:
            pass
        if observed_external_id and observed_external_id != expected_external_id:
            raise BossDesktopBindingMismatch(
                "The post-verification BOSS window resolved to a different job id"
            )
        identity_matches = bool(
            _contains_text(visible_body, request.job_title)
            and _company_visible(visible_body, request.company_name)
        )
        jd_text = extract_visible_jd(values)
        if identity_matches and (jd_text or len(known_complete_jd.strip()) >= 80):
            return snapshot
        if time.monotonic() >= deadline:
            raise BossDesktopBindingMismatch(
                "The exact company and job were not both visible in the loaded page body; "
                "no reload was attempted"
            )
        time.sleep(0.25)
        snapshot = backend.snapshot()


def _execute_bound_action(
    runner: BossDesktopExecutionRunner,
    backend: PywinautoBossDesktopBackend,
    request: BossDesktopExecutionRequest,
    initial_snapshot: object,
) -> _ActionOutcome:
    execution_preview_id = ""
    consumed = False
    try:
        snapshot = initial_snapshot
        backend.activate(snapshot)
        prepared = runner._prepare_initial_action(backend, request, snapshot)
        stored = runner.approval_store.register_preview(
            request_preview_id=request.preview_id,
            binding_hash=request.binding_hash,
            page_snapshot_hash=prepared.page_snapshot_hash,
            final_control_hash=prepared.control_hash,
            target_url=request.target_url,
            final_control={
                "kind": "windows_visible_ui",
                "actionKind": request.action_kind,
                **prepared.control.stable_payload(),
            },
            ready=True,
        )
        execution_preview_id = str(stored["executionPreviewId"])
        approval = runner.approval_store.approve_from_automation_campaign(
            execution_preview_id,
            plugin_name=BOSS_PLUGIN_NAME,
            job_title=request.job_title,
            action_kind=request.action_kind,
            campaign_id=request.campaign_id,
        )

        def revalidate():
            current = runner._prepare(backend, request, backend.snapshot())
            if (
                current.page_snapshot_hash != prepared.page_snapshot_hash
                or current.control_hash != prepared.control_hash
            ):
                raise BossDesktopBindingMismatch(
                    "The exact BOSS page or final control changed before the bound action"
                )
            return current

        fresh = revalidate()
        runner.approval_store.consume(
            approval,
            observed_binding_hash=request.binding_hash,
            observed_page_snapshot_hash=fresh.page_snapshot_hash,
            observed_final_control_hash=fresh.control_hash,
        )
        consumed = True
        before_state_hash = fresh.snapshot.visible_state_hash
        if request.action_kind == "hr_message":
            backend.send_text(
                fresh.snapshot,
                fresh.control,
                request.expected_text,
                before_click=lambda: revalidate(),
            )
        else:
            backend.click(fresh.snapshot, fresh.control)
        runner.sleep(1.2)
        after = backend.snapshot()
        runner._raise_for_security(after)
        if request.action_kind == "hr_message":
            confirmed = runner._confirm_hr_message(
                after,
                request,
                fresh.control,
                before_state_hash,
                before_snapshot=fresh.snapshot,
            )
        else:
            confirmed = runner._confirm_application(after, before_state_hash)
        recorded = runner.approval_store.record_outcome(
            execution_preview_id,
            outcome=(
                "BOSS visible UI confirmed the bound action"
                if confirmed
                else "The bound desktop action ran without an unambiguous visible confirmation"
            ),
            confirmed=confirmed,
        )
        return _ActionOutcome(
            action_kind=request.action_kind,
            execution_preview_id=execution_preview_id,
            consumed=consumed,
            confirmed=confirmed,
            recorded_status=str(recorded["status"]),
        )
    except BaseException as exc:
        raise _BoundActionFailure(
            str(exc),
            action_kind=request.action_kind,
            execution_preview_id=execution_preview_id,
            consumed=consumed,
        ) from exc


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Use one visible BOSS session to revalidate an exact job, apply once, "
            "and send one bound initial-outreach message."
        )
    )
    parser.add_argument("--opportunity-id", required=True)
    parser.add_argument("--message-file", required=True)
    parser.add_argument("--receipt-file", required=True)
    parser.add_argument("--confirm-one-visible-apply-and-message", action="store_true")
    args = parser.parse_args()
    if not args.confirm_one_visible_apply_and_message:
        raise SystemExit("--confirm-one-visible-apply-and-message is required")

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
    if opportunity.status in {ApplicationStatus.APPLIED, ApplicationStatus.HR_CHAT}:
        raise SystemExit("exact opportunity is already applied or already in HR chat")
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
    draft_id = _prepare_draft(
        repository,
        opportunity_id=opportunity.opportunity_id,
        message=message,
    )

    receipt: dict[str, Any] = {
        "opportunityId": opportunity.opportunity_id,
        "companyName": opportunity.company_name,
        "jobTitle": opportunity.job_title,
        "startedAt": _utc_now(),
        "visibleSessionCount": 0,
        "reloadAttempted": False,
        "application": {"status": "not_started", "confirmed": False},
        "message": {"status": "not_started", "confirmed": False},
        "status": "started",
    }
    enabled = False
    campaign: dict[str, object] | None = None
    compound_grant = None
    application_confirmed = False
    current_failure: _BoundActionFailure | None = None
    return_code = 4
    try:
        platform.pause_all_automation_campaigns()
        settings = automation_store.load_settings()
        settings.update(
            {
                "automationPlatformScopes": ["boss_jobs_candidate"],
                "automationActionScopes": ["application", "hr_message"],
            }
        )
        automation_store.save_settings(settings)
        automation_store.record_control_event(
            "automation_scope_selected_for_explicit_action",
            payload={
                "platformScopes": ["boss_jobs_candidate"],
                "actionScopes": ["application", "hr_message"],
                "authorizationNote": (
                    "User explicitly requested the exact BOSS application and initial outreach"
                ),
                "networkAccessPerformed": False,
                "externalWritePerformed": False,
            },
        )
        safety.set_manual_external_send_enabled(
            True,
            owner_confirmed=True,
            note=(
                "User completed the BOSS verification and explicitly authorized this "
                "exact post-verification application and initial outreach"
            ),
        )
        enabled = True
        campaign = platform.create_automation_campaign(
            opportunity_id=opportunity.opportunity_id,
            job_title_terms=[opportunity.job_title],
            expires_at=(datetime.now(timezone.utc) + timedelta(minutes=45)).isoformat(),
            max_applications=1,
            max_hr_messages=1,
        )
        campaign_id = str(campaign["campaignId"])
        application_payload = platform.create(
            draft_id,
            automation_campaign_id=campaign_id,
        )
        application_payload = bind_stable_action_fingerprint(
            application_payload,
            opportunity_id=opportunity.opportunity_id,
            action_kind="application",
        )
        application_request = BossDesktopExecutionRequest.from_payload(application_payload)
        fingerprint = sha256(
            (
                "boss_two_open_exact_apply_and_initial_outreach|"
                + opportunity.opportunity_id
                + "|"
                + opportunity_source_fingerprint(opportunity)
                + "|"
                + sha256(message.encode("utf-8")).hexdigest()
                + "|scope_repaired_after_local_preflight_v1"
            ).encode("utf-8")
        ).hexdigest()
        compound_grant = boss_access.reserve(
            entry_point="candidate_automation:two_open_exact_apply_and_initial_outreach",
            operation_kind="application_then_initial_outreach",
            external_write_intent=True,
            request_fingerprint=fingerprint,
            lease_seconds=10 * 60,
        )

        backend = PywinautoBossDesktopBackend()
        with runtime.open_visible_session("boss_jobs", opportunity.source_url):
            receipt["visibleSessionCount"] = 1
            initial_snapshot = _wait_for_exact_job(
                backend,
                runner,
                application_request,
                expected_external_id=expected_external_id,
                known_complete_jd=known_complete_jd,
            )
            application_outcome = _execute_bound_action(
                runner,
                backend,
                application_request,
                initial_snapshot,
            )
            receipt["application"] = {
                "status": application_outcome.recorded_status,
                "confirmed": application_outcome.confirmed,
                "executionPreviewId": application_outcome.execution_preview_id,
            }
            if not application_outcome.confirmed:
                boss_access.access_store.require_manual_action(
                    reason_code="external_write_not_platform_confirmed",
                    reason_detail=(
                        "The BOSS application control was used but the visible result was ambiguous"
                    ),
                    evidence_summary=(
                        f"application_preview={application_outcome.execution_preview_id}; no retry"
                    ),
                )
                boss_access.access_store.finish_access(
                    compound_grant,
                    status="unknown_outcome",
                    result_category="application_not_platform_confirmed",
                    result_detail="Application outcome was ambiguous; no message was attempted",
                )
                compound_grant = None
                raise RuntimeError("application outcome was ambiguous; stopped without retry")
            application_confirmed = True
            current = repository.get_opportunity(opportunity.opportunity_id)
            if current is None:
                raise RuntimeError("confirmed application opportunity disappeared")
            current.status = ApplicationStatus.APPLIED
            current.next_action = "已确认投递；准备发送一次岗位专属首聊"
            repository.upsert_opportunity(current)

            # Application and initial outreach are separate bound writes.  Bind
            # an exact-job snapshot to this campaign inside the same visible
            # session before creating the message request.  A snapshot from an
            # earlier campaign must never authorize the current message.
            message_page_snapshot = backend.snapshot()
            runner._raise_for_security(message_page_snapshot)
            message_page_values = backend.accessible_text(message_page_snapshot)
            message_page_combined = " ".join(
                (message_page_snapshot.window_title, *message_page_values)
            )
            if not (
                _contains_text(message_page_combined, current.job_title)
                and _company_visible(message_page_combined, current.company_name)
                and _contains_text(message_page_combined, current.recruiter_name)
            ):
                raise RuntimeError(
                    "The confirmed application page no longer exposed the exact "
                    "job, company, and recruiter; initial outreach was not started"
                )
            visible_message_page_jd = extract_visible_jd(message_page_values)
            message_page_jd = (
                visible_message_page_jd
                if len(visible_message_page_jd) >= 80
                else known_complete_jd
            )
            visible_recruiter, visible_activity = extract_visible_recruiter(
                message_page_values
            )
            evidence = runtime.save_text_evidence(
                "boss_application_confirmed_exact_detail",
                current.source_url,
                "\n".join(_deduplicated_lines(message_page_values)),
            )
            captured_at = _utc_now()
            imported = JobImportService(repository).import_listings(
                [
                    BrowserJobListing(
                        external_id=expected_external_id,
                        source=current.source,
                        company_name=current.company_name,
                        job_title=current.job_title,
                        city=current.city,
                        salary_text=current.salary_text,
                        detail_url=current.source_url,
                        jd_text=message_page_jd,
                        published_at=current.published_at,
                        employment_type=current.employment_type,
                        source_page_url=current.source_url,
                        source_page_title=message_page_snapshot.window_title,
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
                            "application_confirmed_in_same_session": True,
                            "jd_reused_from_fresh_exact_read": bool(
                                len(visible_message_page_jd) < 80
                            ),
                        },
                        captured_at=captured_at,
                        recruiter_name=visible_recruiter or current.recruiter_name,
                        recruiter_activity_text=(
                            visible_activity or current.recruiter_activity_text
                        ),
                        recruiter_activity_observed_at=captured_at,
                        recruiter_activity_source="boss_visible_exact_job_page",
                        listing_status=ACTIVE_PUBLIC,
                        listing_status_reason=(
                            "Exact visible BOSS job remained active after confirmed application"
                        ),
                        listing_status_observed_at=captured_at,
                        listing_status_source="visible_exact_job_page",
                    )
                ]
            )
            if imported.opportunity_ids != (current.opportunity_id,):
                raise RuntimeError(
                    "The post-application snapshot did not bind to the exact opportunity"
                )
            refreshed = repository.get_opportunity(current.opportunity_id)
            if refreshed is None:
                raise RuntimeError(
                    "The exact opportunity disappeared after post-application verification"
                )
            refreshed.status = ApplicationStatus.APPLIED
            refreshed.next_action = (
                "Confirmed applied; preparing one campaign-bound initial outreach"
            )
            repository.upsert_opportunity(refreshed)
            draft_id = _prepare_draft(
                repository,
                opportunity_id=refreshed.opportunity_id,
                message=message,
            )

            message_payload = reply_service.create_initial_outreach_request(
                draft_id,
                campaign_id=campaign_id,
            )
            message_payload = bind_stable_action_fingerprint(
                message_payload,
                opportunity_id=opportunity.opportunity_id,
                action_kind="hr_message",
                message=message,
            )
            message_request = BossDesktopExecutionRequest.from_payload(message_payload)
            message_snapshot = backend.snapshot()
            message_outcome = _execute_bound_action(
                runner,
                backend,
                message_request,
                message_snapshot,
            )
            receipt["message"] = {
                "status": message_outcome.recorded_status,
                "confirmed": message_outcome.confirmed,
                "executionPreviewId": message_outcome.execution_preview_id,
                "messageSha256": sha256(message.encode("utf-8")).hexdigest(),
            }
            if not message_outcome.confirmed:
                boss_access.access_store.require_manual_action(
                    reason_code="external_write_not_platform_confirmed",
                    reason_detail=(
                        "The BOSS initial message action ran but the visible result was ambiguous"
                    ),
                    evidence_summary=(
                        f"application_preview={application_outcome.execution_preview_id};"
                        f"message_preview={message_outcome.execution_preview_id}; no retry"
                    ),
                )
                boss_access.access_store.finish_access(
                    compound_grant,
                    status="unknown_outcome",
                    result_category="initial_outreach_not_platform_confirmed",
                    result_detail="Application confirmed; initial message outcome was ambiguous",
                )
                compound_grant = None
                raise RuntimeError("initial message outcome was ambiguous; stopped without retry")

        completed = boss_access.access_store.finish_access(
            compound_grant,
            status="completed",
            result_category="platform_confirmed_application_and_initial_outreach",
            result_detail=(
                "One visible BOSS session confirmed the exact application and bound initial message"
            ),
            evidence_summary=(
                f"application_preview={receipt['application']['executionPreviewId']};"
                f"message_preview={receipt['message']['executionPreviewId']};"
                "visible_sessions=1;reload=false"
            ),
            external_write_confirmed=True,
            platform_confirmation_ref=str(receipt["message"]["executionPreviewId"]),
        )
        compound_grant = None
        current = repository.get_opportunity(opportunity.opportunity_id)
        if current is not None:
            current.status = ApplicationStatus.HR_CHAT
            current.next_action = "等待招聘者回复；不要自动重复发送首聊"
            repository.upsert_opportunity(current)
        try:
            request = message_request
            receipt["localConversationRecord"] = {
                "status": "recorded",
                **automation_store.record_confirmed_outgoing_message(
                    conversation_id=request.conversation_id,
                    opportunity_id=request.opportunity_id,
                    recruiter_name=request.recruiter_name,
                    company_name=request.company_name,
                    job_title=request.job_title,
                    message_text=request.expected_text,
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
        if compound_grant is not None:
            if application_confirmed and not exc.consumed:
                classification = classify_boss_failure(exc.__cause__ or exc)
                if classification.manual_action_required:
                    boss_access.access_store.require_manual_action(
                        reason_code=classification.category,
                        reason_detail=str(exc)[:2000],
                        evidence_summary=(
                            "Application was confirmed; the message was not consumed and no retry was scheduled"
                        ),
                    )
                boss_access.access_store.finish_access(
                    compound_grant,
                    status="completed",
                    result_category="application_confirmed_message_not_started",
                    result_detail=str(exc)[:2000],
                    evidence_summary="Application confirmed; initial message not started",
                    external_write_confirmed=True,
                    platform_confirmation_ref=str(
                        receipt.get("application", {}).get("executionPreviewId", "")
                    ),
                )
            elif exc.consumed:
                boss_access.access_store.require_manual_action(
                    reason_code="desktop_external_write_unknown_outcome",
                    reason_detail=str(exc)[:2000],
                    evidence_summary=(
                        f"action={exc.action_kind};preview={exc.execution_preview_id};no retry"
                    ),
                )
                boss_access.access_store.finish_access(
                    compound_grant,
                    status="unknown_outcome",
                    result_category="desktop_external_write_unknown_outcome",
                    result_detail=str(exc)[:2000],
                )
            else:
                boss_access.fail(compound_grant, exc.__cause__ or exc)
            compound_grant = None
        receipt["status"] = "stopped"
        receipt["reason"] = str(exc)[:2000]
        receipt["failedAction"] = exc.action_kind
        receipt["actionConsumed"] = exc.consumed
        return 4
    except BaseException as exc:
        if compound_grant is not None:
            if application_confirmed:
                boss_access.access_store.finish_access(
                    compound_grant,
                    status="completed",
                    result_category="application_confirmed_message_not_started",
                    result_detail=str(exc)[:2000],
                    evidence_summary="Application confirmed; message creation or preparation stopped before send",
                    external_write_confirmed=True,
                    platform_confirmation_ref=str(
                        receipt.get("application", {}).get("executionPreviewId", "")
                    ),
                )
            else:
                boss_access.fail(compound_grant, exc)
            compound_grant = None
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
        receipt_path.parent.mkdir(parents=True, exist_ok=True)
        receipt_path.write_text(
            json.dumps(receipt, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        print(json.dumps(receipt, ensure_ascii=True))


if __name__ == "__main__":
    raise SystemExit(main())
