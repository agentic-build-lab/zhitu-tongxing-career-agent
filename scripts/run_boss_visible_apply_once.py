from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from urllib.parse import urlparse

from candidate_platform_plugins import PlatformExecutionApprovalStore
from desktop_reply_agent.boss_desktop_execution import (
    BossDesktopExecutionRunner,
    _canonical_hash,
)
from desktop_reply_agent.boss_platform_access import BossPlatformAccessController
from desktop_reply_agent.config import app_data_directory


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Execute one campaign-bound BOSS application through visible Windows UI."
    )
    parser.add_argument("--opportunity-id", required=True)
    parser.add_argument("--target-url", required=True)
    parser.add_argument("--job-title", required=True)
    parser.add_argument("--company-name", required=True)
    parser.add_argument("--attempt-key", required=True)
    parser.add_argument("--confirm-one-visible-write", action="store_true")
    args = parser.parse_args()

    if not args.confirm_one_visible_write:
        raise SystemExit("--confirm-one-visible-write is required")
    hostname = (urlparse(args.target_url).hostname or "").casefold()
    if hostname not in {"zhipin.com", "www.zhipin.com", "m.zhipin.com"}:
        raise SystemExit("target URL must be an official BOSS domain")

    approval_store = PlatformExecutionApprovalStore(
        app_data_directory() / "candidate_execution_approvals.sqlite3"
    )
    approval_store.pause_all_automation_campaigns()
    campaign = approval_store.create_automation_campaign(
        plugin_name="boss_jobs_candidate",
        allowed_domain="zhipin.com",
        job_title_terms=[args.job_title],
        expires_at=(datetime.now(timezone.utc) + timedelta(hours=1)).isoformat(),
        max_applications=1,
        max_hr_messages=0,
    )
    binding = {
        "opportunityId": args.opportunity_id,
        "targetUrl": args.target_url,
        "jobTitle": args.job_title,
        "companyName": args.company_name,
        "expectedActionKind": "application",
        "expectedOutcomeTextSha256": "",
        "authorizationMode": "automation_campaign",
        "automationCampaignId": str(campaign["campaignId"]),
        "accessEntryPoint": "candidate_application_executor:application",
        "accessRequestFingerprint": sha256(
            (
                "application|"
                + args.opportunity_id
                + "|"
                + args.attempt_key
            ).encode("utf-8")
        ).hexdigest(),
    }
    payload = {
        "previewId": _canonical_hash(binding),
        "opportunityId": args.opportunity_id,
        "plugin": {"name": "boss_jobs_candidate"},
        "approvalBinding": binding,
        "expectedOutcomeText": "",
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
