from __future__ import annotations

import argparse
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
import re

from desktop_reply_agent.application_draft import ApplicationDraftService
from desktop_reply_agent.boss_desktop_execution import BossDesktopExecutionRunner
from desktop_reply_agent.boss_platform_access import BossPlatformAccessController
from desktop_reply_agent.boss_safety_center import BossSafetyCenterService
from desktop_reply_agent.boss_visible_job_adapter import BossVisibleJobAdapter
from desktop_reply_agent.candidate_automation_store import CandidateAutomationStore
from desktop_reply_agent.candidate_reply_execution import (
    CandidateReplyExecutionService,
)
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


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _normalize_message_preserving_paragraphs(value: str) -> str:
    paragraphs = [
        " ".join(paragraph.split())
        for paragraph in re.split(r"\r?\n\s*\r?\n", value)
        if paragraph.strip()
    ]
    return "\n\n".join(paragraphs)


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Verify one already-applied exact BOSS job and send one bound "
            "initial-outreach message through the visible project Chrome."
        )
    )
    parser.add_argument("--draft-id", required=True)
    parser.add_argument("--message-file", required=True)
    parser.add_argument("--confirm-one-visible-write", action="store_true")
    args = parser.parse_args()
    if not args.confirm_one_visible_write:
        raise SystemExit("--confirm-one-visible-write is required")

    # Fail before changing any safety switch or opening a browser when the
    # caller selected a Python runtime without the Windows UI dependency.
    try:
        import pywinauto  # noqa: F401
    except ImportError as exc:
        raise SystemExit(
            "Use work/.venv/Scripts/python.exe for visible BOSS execution"
        ) from exc

    message_path = Path(args.message_file).resolve(strict=True)
    if message_path.stat().st_size > 8_192:
        raise SystemExit("message file is unexpectedly large")
    message = _normalize_message_preserving_paragraphs(
        message_path.read_text(encoding="utf-8")
    )
    if not 1 <= len(message) <= 1_000:
        raise SystemExit("message must contain 1 to 1000 characters")

    repository = CareerRepository()
    automation_store = CandidateAutomationStore(
        app_data_directory() / "candidate_automation.sqlite3"
    )
    boss_access = BossPlatformAccessController(automation_store)
    safety = BossSafetyCenterService(automation_store, boss_access)
    platform = PlatformApplicationPreviewService(repository)
    draft = repository.get_application_draft(args.draft_id)
    if draft is None:
        raise SystemExit("draft does not exist")
    opportunity = repository.get_opportunity(draft.opportunity_id)
    if opportunity is None:
        raise SystemExit("draft opportunity does not exist")
    if opportunity.status not in {
        ApplicationStatus.APPLIED,
        ApplicationStatus.HR_CHAT,
    }:
        raise SystemExit("initial outreach requires an already-applied opportunity")

    enabled = False
    campaign: dict[str, object] | None = None
    result: dict[str, object] = {}
    return_code = 4
    try:
        safety.set_manual_external_send_enabled(
            True,
            owner_confirmed=True,
            note="User explicitly authorized one low-frequency initial outreach",
        )
        enabled = True
        platform.pause_all_automation_campaigns()
        campaign = platform.create_automation_campaign(
            opportunity_id=opportunity.opportunity_id,
            job_title_terms=[opportunity.job_title],
            expires_at=(
                datetime.now(timezone.utc) + timedelta(minutes=45)
            ).isoformat(),
            max_applications=0,
            max_hr_messages=1,
        )
        campaign_id = str(campaign["campaignId"])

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
            raw_metadata={
                "campaign_id": campaign_id,
                "opportunity_id": opportunity.opportunity_id,
            },
        )
        verification_fingerprint = sha256(
            (
                "initial_outreach_exact_job_verification|"
                + campaign_id
                + "|"
                + opportunity.opportunity_id
            ).encode("utf-8")
        ).hexdigest()
        read_grant = boss_access.reserve(
            entry_point="candidate_automation:initial_outreach_exact_job_verification",
            operation_kind="exact_job_verification",
            external_write_intent=False,
            request_fingerprint=verification_fingerprint,
            lease_seconds=5 * 60,
        )
        try:
            verified = BossVisibleJobAdapter().verify_job_detail(
                template,
                headless=False,
            )
            if verified.raw_metadata.get("already_contacted") is not True:
                raise RuntimeError(
                    "exact job is not in an already-contacted state; "
                    "the system will not click immediate contact again"
                )
            imported = JobImportService(repository).import_listings([verified])
            if not imported.opportunity_ids:
                raise RuntimeError("verified exact job was not imported")
        except BaseException as exc:
            boss_access.fail(read_grant, exc)
            raise
        else:
            boss_access.finish_read(
                read_grant,
                result_category="initial_outreach_exact_job_verified",
                result_detail="Exact already-applied BOSS job shows continue-chat state",
                evidence_summary=(
                    f"campaign={campaign_id};opportunity={opportunity.opportunity_id};"
                    "external_write=false"
                ),
            )

        current_opportunity = repository.get_opportunity(opportunity.opportunity_id)
        if current_opportunity is None:
            raise RuntimeError("verified opportunity is unavailable")
        current_draft = repository.get_application_draft(draft.draft_id)
        if current_draft is None:
            raise RuntimeError("application draft is unavailable")
        draft_service = ApplicationDraftService(repository)
        updated_draft = replace(
            current_draft,
            message_draft=message,
            status="draft",
            approval_note=(
                "User explicitly confirmed this company-specific initial outreach"
            ),
            content_hash=application_draft_content_hash(
                current_draft.resume_markdown,
                message,
            ),
            source_fingerprint=opportunity_source_fingerprint(current_opportunity),
            profile_fingerprint=draft_service._candidate_facts_fingerprint(
                current_opportunity.opportunity_id
            ),
            analysis_context_fingerprint=repository.analysis_context_fingerprint(
                current_opportunity.opportunity_id
            ),
            approved_content_hash="",
            approved_source_fingerprint="",
            approved_profile_fingerprint="",
            approved_analysis_context_fingerprint="",
            approved_resume_revision_id="",
            approved_resume_revision_content_hash="",
            approved_at="",
            version=current_draft.version + 1,
            updated_at=_utc_now(),
        )
        repository.save_application_draft(
            updated_draft,
            expected_version=current_draft.version,
        )
        # Readiness recomputation is deliberate: the message may only use the
        # exact source/profile/analysis fingerprints current after verification.
        draft_service.get(updated_draft.draft_id)
        request = CandidateReplyExecutionService(
            repository,
            automation_store,
            platform,
        ).create_initial_outreach_request(
            updated_draft.draft_id,
            campaign_id=campaign_id,
        )
        return_code, result = BossDesktopExecutionRunner(
            approval_store=platform.approval_store,
            boss_access=boss_access,
        ).execute(request)
        if (
            return_code == 0
            and dict(result.get("submission", {})).get("outcomeConfirmed") is True
        ):
            refreshed = repository.get_opportunity(opportunity.opportunity_id)
            if refreshed is not None:
                refreshed.status = ApplicationStatus.HR_CHAT
                refreshed.next_action = "等待招聘者回复；不要自动重复发送首聊"
                repository.upsert_opportunity(refreshed)
        return return_code
    finally:
        if campaign is not None:
            platform.pause_all_automation_campaigns()
            campaign = next(
                (
                    item
                    for item in platform.list_automation_campaigns()
                    if item["campaignId"] == campaign["campaignId"]
                ),
                campaign,
            )
        if enabled:
            safety.set_manual_external_send_enabled(False)
        print(
            json.dumps(
                {
                    "returnCode": return_code,
                    "campaign": campaign,
                    "result": result,
                },
                ensure_ascii=True,
            )
        )


if __name__ == "__main__":
    raise SystemExit(main())
