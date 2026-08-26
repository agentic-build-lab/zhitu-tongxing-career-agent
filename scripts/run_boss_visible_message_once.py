from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import re
from urllib.parse import urlparse

from candidate_platform_plugins import PlatformExecutionApprovalStore
from desktop_reply_agent.boss_desktop_execution import (
    BossDesktopExecutionRunner,
    _canonical_hash,
)
from desktop_reply_agent.boss_platform_access import BossPlatformAccessController
from desktop_reply_agent.config import app_data_directory


def _normalize_message_preserving_paragraphs(value: str) -> str:
    paragraphs = [
        " ".join(paragraph.split())
        for paragraph in re.split(r"\r?\n\s*\r?\n", value)
        if paragraph.strip()
    ]
    return "\n\n".join(paragraphs)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Send one campaign-bound BOSS message through visible Windows UI."
    )
    parser.add_argument("--opportunity-id", required=True)
    parser.add_argument("--target-url", required=True)
    parser.add_argument("--job-title", required=True)
    parser.add_argument("--company-name", required=True)
    parser.add_argument("--recruiter-name", required=True)
    parser.add_argument("--conversation-id", required=True)
    parser.add_argument("--conversation-anchor", required=True)
    parser.add_argument("--message", required=True)
    parser.add_argument("--attempt-key", required=True)
    parser.add_argument("--confirm-one-visible-write", action="store_true")
    args = parser.parse_args()

    if not args.confirm_one_visible_write:
        raise SystemExit("--confirm-one-visible-write is required")
    hostname = (urlparse(args.target_url).hostname or "").casefold()
    if hostname not in {"zhipin.com", "www.zhipin.com", "m.zhipin.com"}:
        raise SystemExit("target URL must be an official BOSS domain")

    message = _normalize_message_preserving_paragraphs(args.message)
    anchor = " ".join(args.conversation_anchor.split())
    if not message or not anchor:
        raise SystemExit("message and conversation anchor must be non-empty")

    approval_store = PlatformExecutionApprovalStore(
        app_data_directory() / "candidate_execution_approvals.sqlite3"
    )
    approval_store.pause_all_automation_campaigns()
    campaign = approval_store.create_automation_campaign(
        plugin_name="boss_jobs_candidate",
        allowed_domain="zhipin.com",
        job_title_terms=[args.job_title],
        expires_at=(datetime.now(timezone.utc) + timedelta(hours=1)).isoformat(),
        max_applications=0,
        max_hr_messages=1,
    )
    desktop_binding = {
        "recruiterName": args.recruiter_name,
        "companyName": args.company_name,
        "jobTitle": args.job_title,
        "conversationId": args.conversation_id,
        # The existing visible message is a neutral conversation anchor.  It
        # binds this one-shot write to the exact chat without assuming sender.
        "expectedInboundText": anchor,
    }
    binding = {
        "opportunityId": args.opportunity_id,
        "targetUrl": args.target_url,
        "jobTitle": args.job_title,
        "companyName": args.company_name,
        "expectedActionKind": "hr_message",
        "expectedOutcomeTextSha256": sha256(message.encode("utf-8")).hexdigest(),
        "desktopBindingSha256": _canonical_hash(desktop_binding),
        "authorizationMode": "automation_campaign",
        "automationCampaignId": str(campaign["campaignId"]),
        "accessEntryPoint": "candidate_application_executor:hr_message",
        "accessRequestFingerprint": sha256(
            (
                "hr_message|"
                + args.opportunity_id
                + "|"
                + args.conversation_id
                + "|"
                + args.attempt_key
                + "|"
                + sha256(message.encode("utf-8")).hexdigest()
            ).encode("utf-8")
        ).hexdigest(),
    }
    payload = {
        "previewId": _canonical_hash(binding),
        "opportunityId": args.opportunity_id,
        "plugin": {"name": "boss_jobs_candidate"},
        "approvalBinding": binding,
        "expectedOutcomeText": message,
        "desktopBinding": desktop_binding,
    }
    return_code, result = BossDesktopExecutionRunner(
        approval_store=approval_store,
        boss_access=BossPlatformAccessController(),
    ).execute(payload)
    print(
        json.dumps(
            {
                "returnCode": return_code,
                "campaign": campaign,
                "result": result,
            },
            ensure_ascii=False,
        )
    )
    return return_code


if __name__ == "__main__":
    raise SystemExit(main())
