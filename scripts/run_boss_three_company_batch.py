from __future__ import annotations

import argparse
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
import sys

from desktop_reply_agent.application_draft import ApplicationDraftService
from desktop_reply_agent.boss_desktop_execution import BossDesktopExecutionRunner
from desktop_reply_agent.boss_platform_access import BossPlatformAccessController
from desktop_reply_agent.boss_safety_center import BossSafetyCenterService
from desktop_reply_agent.boss_three_company_batch import (
    bind_stable_action_fingerprint,
    describe_batch_failure,
    load_boss_batch_plan,
    require_official_exact_job_url,
    resolve_verified_action_mode,
)
from desktop_reply_agent.boss_visible_job_adapter import BossVisibleJobAdapter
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
from desktop_reply_agent.job_source_adapter import BrowserJobListing
from desktop_reply_agent.platform_application_preview import (
    PlatformApplicationPreviewService,
)


class BatchStopped(RuntimeError):
    pass


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _confirmed(result: dict[str, object]) -> bool:
    submission = result.get("submission")
    return bool(
        isinstance(submission, dict)
        and submission.get("outcomeConfirmed") is True
    )


def _prepare_draft(
    repository: CareerRepository,
    *,
    opportunity_id: str,
    message: str,
) -> str:
    draft_service = ApplicationDraftService(repository)
    latest = repository.list_application_drafts(opportunity_id, limit=1)
    if latest:
        draft = latest[0]
    else:
        payload = draft_service.create(
            opportunity_id,
            advisory_only_constraints=True,
        )
        draft_id = str(
            payload.get("draft_id", payload.get("draftId", ""))
        ).strip()
        draft = repository.get_application_draft(draft_id)
        if draft is None:
            raise BatchStopped("岗位专属草稿创建后无法读取")
    opportunity = repository.get_opportunity(opportunity_id)
    if opportunity is None:
        raise BatchStopped("岗位在草稿准备阶段消失")
    source_fingerprint = opportunity_source_fingerprint(opportunity)
    profile_fingerprint = draft_service._candidate_facts_fingerprint(
        opportunity_id
    )
    analysis_fingerprint = repository.analysis_context_fingerprint(opportunity_id)
    content_hash = application_draft_content_hash(draft.resume_markdown, message)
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
            "User explicitly authorized this exact bounded serial company batch"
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
    draft_service.get(updated.draft_id)
    return updated.draft_id


def _verify_exact_job(
    *,
    repository: CareerRepository,
    boss_access: BossPlatformAccessController,
    batch_id: str,
    campaign_id: str,
    opportunity_id: str,
    expected_action_mode: str,
) -> str:
    opportunity = repository.get_opportunity(opportunity_id)
    if opportunity is None:
        raise BatchStopped("批次岗位不存在")
    require_official_exact_job_url(opportunity.source_url)
    template = BrowserJobListing(
        external_id=opportunity.source_external_id,
        source=opportunity.source,
        company_name=opportunity.company_name,
        job_title=opportunity.job_title,
        city=opportunity.city,
        salary_text=opportunity.salary_text,
        detail_url=opportunity.source_url,
        jd_text=opportunity.jd_text,
        employment_type=opportunity.employment_type,
        listing_status=opportunity.listing_status,
        recruiter_name=opportunity.recruiter_name,
        recruiter_activity_text=opportunity.recruiter_activity_text,
        recruiter_activity_observed_at=opportunity.recruiter_activity_observed_at,
        recruiter_activity_source=opportunity.recruiter_activity_source,
        raw_metadata={
            "batch_id": batch_id,
            "campaign_id": campaign_id,
            "opportunity_id": opportunity_id,
        },
    )
    read_fingerprint = sha256(
        f"boss_explicit_batch_verify|{batch_id}|{opportunity_id}".encode("utf-8")
    ).hexdigest()
    grant = boss_access.reserve(
        entry_point="candidate_automation:bounded_company_exact_job_verification",
        operation_kind="exact_job_verification",
        external_write_intent=False,
        request_fingerprint=read_fingerprint,
        lease_seconds=5 * 60,
    )
    try:
        verified = BossVisibleJobAdapter().verify_job_detail(template, headless=False)
        metadata = verified.raw_metadata
        imported = JobImportService(repository).import_listings([verified])
        if opportunity_id not in imported.opportunity_ids:
            raise BatchStopped("精确岗位核验结果没有更新到同一岗位记录")
        actual_mode = resolve_verified_action_mode(
            expected_action_mode,
            already_contacted=metadata.get("already_contacted") is True,
            new_contact_available=metadata.get("new_contact_available") is True,
        )
    except BaseException as exc:
        boss_access.fail(grant, exc)
        raise
    else:
        boss_access.finish_read(
            grant,
            result_category="bounded_company_exact_job_verified",
            result_detail="Exact visible BOSS job identity and current action state verified",
            evidence_summary=(
                f"batch={batch_id};campaign={campaign_id};"
                f"opportunity={opportunity_id};external_write=false"
            ),
        )
        return actual_mode


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run one user-confirmed, strictly serial bounded BOSS batch."
    )
    parser.add_argument("--plan-file", required=True)
    parser.add_argument("--batch-id", required=True)
    parser.add_argument("--receipt-file", required=True)
    parser.add_argument("--resume-from-receipt", default="")
    parser.add_argument("--confirm-three-company-batch", action="store_true")
    parser.add_argument("--confirm-company-count", type=int, default=0)
    args = parser.parse_args()

    try:
        import pywinauto  # noqa: F401
    except ImportError as exc:
        raise SystemExit(
            "Use work/.venv/Scripts/python.exe for visible BOSS execution"
        ) from exc

    workspace_root = Path(__file__).resolve().parents[1]
    plan = load_boss_batch_plan(
        Path(args.plan_file),
        workspace_root=workspace_root,
    )
    if args.confirm_company_count:
        if args.confirm_company_count != len(plan.entries):
            raise SystemExit("--confirm-company-count does not match the immutable plan")
    elif not (args.confirm_three_company_batch and len(plan.entries) == 3):
        raise SystemExit("--confirm-company-count matching the plan is required")
    if args.batch_id.strip() != plan.batch_id:
        raise SystemExit("--batch-id does not match the immutable plan")
    receipt_path = Path(args.receipt_file).resolve()
    try:
        receipt_path.relative_to(workspace_root)
    except ValueError as exc:
        raise SystemExit("receipt file must stay inside the workspace") from exc
    completed_sequences: set[int] = set()
    resumed_application_sequences: set[int] = set()
    if args.resume_from_receipt.strip():
        resume_path = Path(args.resume_from_receipt).resolve(strict=True)
        try:
            resume_path.relative_to(workspace_root)
        except ValueError as exc:
            raise SystemExit("resume receipt must stay inside the workspace") from exc
        previous_receipt = json.loads(resume_path.read_text(encoding="utf-8"))
        if previous_receipt.get("batchId") != plan.batch_id:
            raise SystemExit("resume receipt belongs to another batch")
        inherited = previous_receipt.get("resumedCompletedSequences", [])
        if isinstance(inherited, list):
            completed_sequences.update(
                int(value)
                for value in inherited
                if isinstance(value, int) and 1 <= value <= len(plan.entries)
            )
        for previous in previous_receipt.get("entries", []):
            if not isinstance(previous, dict):
                continue
            sequence = int(previous.get("sequence", 0))
            previous_application = previous.get("application")
            if (
                isinstance(previous_application, dict)
                and previous_application.get("confirmed") is True
            ):
                resumed_application_sequences.add(sequence)
            if previous.get("status") == "completed":
                message_result = previous.get("message")
                if not (
                    isinstance(message_result, dict)
                    and message_result.get("confirmed") is True
                ):
                    raise SystemExit("completed resume entry lacks confirmed message evidence")
                completed_sequences.add(sequence)
                continue
            for action_name in ("application", "message"):
                action_result = previous.get(action_name)
                if (
                    isinstance(action_result, dict)
                    and action_result.get("confirmed") is not True
                ):
                    if action_result.get("submissionStatus") == "not_started":
                        continue
                    raise SystemExit(
                        "resume receipt contains an unknown external action; refusing restart"
                    )

    repository = CareerRepository()
    automation_store = CandidateAutomationStore(
        app_data_directory() / "candidate_automation.sqlite3"
    )
    boss_access = BossPlatformAccessController(automation_store)
    safety = BossSafetyCenterService(automation_store, boss_access)
    platform = PlatformApplicationPreviewService(repository)
    reply_service = CandidateReplyExecutionService(
        repository,
        automation_store,
        platform,
    )
    executor = BossDesktopExecutionRunner(
        approval_store=platform.approval_store,
        boss_access=boss_access,
    )

    receipt: dict[str, object] = {
        "batchId": plan.batch_id,
        "restartPolicy": plan.restart_policy,
        "startedAt": _utc_now(),
        "status": "started",
        "resumedCompletedSequences": sorted(completed_sequences),
        "entries": [],
    }
    enabled = False
    return_code = 4
    try:
        platform.pause_all_automation_campaigns()
        safety.set_manual_external_send_enabled(
            True,
            owner_confirmed=False,
            note=(
                "User explicitly authorized one fresh strictly serial bounded-company "
                f"batch: {plan.batch_id}"
            ),
        )
        enabled = True
        for entry in plan.entries:
            if entry.sequence in completed_sequences:
                cast_entries = receipt["entries"]
                assert isinstance(cast_entries, list)
                cast_entries.append(
                    {
                        "sequence": entry.sequence,
                        "opportunityId": entry.opportunity_id,
                        "companyName": entry.company_name,
                        "status": "already_completed_not_repeated",
                    }
                )
                continue
            opportunity = repository.get_opportunity(entry.opportunity_id)
            if opportunity is None:
                raise BatchStopped(f"sequence {entry.sequence}: opportunity missing")
            if (
                opportunity.company_name != entry.company_name
                or opportunity.job_title != entry.job_title
            ):
                raise BatchStopped(
                    f"sequence {entry.sequence}: saved company/job identity changed"
                )
            if entry.action_mode == "message_only":
                if opportunity.status is not ApplicationStatus.APPLIED:
                    raise BatchStopped(
                        f"sequence {entry.sequence}: message-only job is not exactly applied"
                    )
            elif opportunity.status is ApplicationStatus.HR_CHAT:
                raise BatchStopped(
                    f"sequence {entry.sequence}: job already has a confirmed HR chat"
                )

            campaign = platform.create_automation_campaign(
                opportunity_id=entry.opportunity_id,
                job_title_terms=[entry.job_title],
                expires_at=(datetime.now(timezone.utc) + timedelta(minutes=45)).isoformat(),
                max_applications=(1 if entry.action_mode == "apply_then_message" else 0),
                max_hr_messages=1,
            )
            campaign_id = str(campaign["campaignId"])
            entry_receipt: dict[str, object] = {
                "sequence": entry.sequence,
                "opportunityId": entry.opportunity_id,
                "companyName": entry.company_name,
                "campaignId": campaign_id,
                "verification": "started",
                "application": "not_requested",
                "message": "not_started",
            }
            cast_entries = receipt["entries"]
            assert isinstance(cast_entries, list)
            cast_entries.append(entry_receipt)
            try:
                actual_mode = _verify_exact_job(
                    repository=repository,
                    boss_access=boss_access,
                    batch_id=plan.batch_id,
                    campaign_id=campaign_id,
                    opportunity_id=entry.opportunity_id,
                    expected_action_mode=entry.action_mode,
                )
                entry_receipt["verification"] = "completed"
                entry_receipt["resolvedActionMode"] = actual_mode
                current = repository.get_opportunity(entry.opportunity_id)
                if current is None or not current.recruiter_name.strip():
                    raise BatchStopped(
                        f"sequence {entry.sequence}: exact page did not expose recruiter identity"
                    )
                draft_id = _prepare_draft(
                    repository,
                    opportunity_id=entry.opportunity_id,
                    message=entry.message,
                )

                if actual_mode == "message_only_existing_contact":
                    current.status = ApplicationStatus.APPLIED
                    current.next_action = "精确页面显示已沟通；不会重复投递，准备补发首聊"
                    repository.upsert_opportunity(current)
                    entry_receipt["application"] = "skipped_already_contacted"
                elif actual_mode == "apply_then_message":
                    application_request = platform.create(
                        draft_id,
                        automation_campaign_id=campaign_id,
                    )
                    application_request = bind_stable_action_fingerprint(
                        application_request,
                        opportunity_id=entry.opportunity_id,
                        action_kind="application",
                    )
                    code, result = executor.execute(application_request)
                    application_submission = result.get("submission")
                    entry_receipt["application"] = {
                        "returnCode": code,
                        "confirmed": _confirmed(result),
                        "status": result.get("status", ""),
                        "submissionStatus": (
                            application_submission.get("status", "")
                            if isinstance(application_submission, dict)
                            else ""
                        ),
                        "reason": str(result.get("reason", ""))[:1_000],
                    }
                    if code != 0 or not _confirmed(result):
                        raise BatchStopped(
                            f"sequence {entry.sequence}: application not confirmed; batch stopped"
                        )
                    current = repository.get_opportunity(entry.opportunity_id)
                    if current is None:
                        raise BatchStopped("applied opportunity disappeared")
                    current.status = ApplicationStatus.APPLIED
                    current.next_action = "已确认投递；准备发送一次岗位专属首聊"
                    repository.upsert_opportunity(current)

                message_request = reply_service.create_initial_outreach_request(
                    draft_id,
                    campaign_id=campaign_id,
                    start_from_chat_list=(
                        actual_mode == "message_only_existing_contact"
                        and entry.sequence not in resumed_application_sequences
                    ),
                )
                message_request = bind_stable_action_fingerprint(
                    message_request,
                    opportunity_id=entry.opportunity_id,
                    action_kind="hr_message",
                    message=entry.message,
                )
                code, result = executor.execute(message_request)
                message_submission = result.get("submission")
                entry_receipt["message"] = {
                    "returnCode": code,
                    "confirmed": _confirmed(result),
                    "status": result.get("status", ""),
                    "submissionStatus": (
                        message_submission.get("status", "")
                        if isinstance(message_submission, dict)
                        else ""
                    ),
                    "reason": str(result.get("reason", ""))[:1_000],
                    "messageSha256": sha256(entry.message.encode("utf-8")).hexdigest(),
                }
                if code != 0 or not _confirmed(result):
                    raise BatchStopped(
                        f"sequence {entry.sequence}: message not confirmed; batch stopped"
                    )
                current = repository.get_opportunity(entry.opportunity_id)
                if current is None:
                    raise BatchStopped("messaged opportunity disappeared")
                current.status = ApplicationStatus.HR_CHAT
                current.next_action = "等待招聘者回复；不要自动重复发送首聊"
                repository.upsert_opportunity(current)
                entry_receipt["status"] = "completed"
            finally:
                platform.approval_store.pause_automation_campaign(campaign_id)

        receipt["status"] = "completed"
        return_code = 0
        return 0
    except BaseException as exc:
        receipt["status"] = "stopped"
        receipt["reason"] = describe_batch_failure(exc)[:2_000]
        print(f"BATCH_STOPPED: {receipt['reason']}", file=sys.stderr)
        return 4
    finally:
        platform.pause_all_automation_campaigns()
        if enabled:
            safety.set_manual_external_send_enabled(False)
        receipt["returnCode"] = return_code
        receipt["completedAt"] = _utc_now()
        receipt_path.parent.mkdir(parents=True, exist_ok=True)
        receipt_path.write_text(
            json.dumps(receipt, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        print(json.dumps(receipt, ensure_ascii=True))


if __name__ == "__main__":
    raise SystemExit(main())
