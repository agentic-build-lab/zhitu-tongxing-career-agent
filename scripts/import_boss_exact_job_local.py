from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
from urllib.parse import urlparse

from desktop_reply_agent.boss_job_adapter import BossJobAdapter
from desktop_reply_agent.career_store import CareerRepository
from desktop_reply_agent.job_import_service import JobImportService
from desktop_reply_agent.job_listing_status import ACTIVE_PUBLIC
from desktop_reply_agent.job_source_adapter import BrowserJobListing


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Import an already captured exact BOSS job without opening a browser."
    )
    parser.add_argument("--detail-url", required=True)
    parser.add_argument("--company", required=True)
    parser.add_argument("--title", required=True)
    parser.add_argument("--city", required=True)
    parser.add_argument("--salary", required=True)
    parser.add_argument("--jd-file", required=True)
    parser.add_argument("--evidence-path", required=True)
    parser.add_argument("--recruiter-name", default="")
    parser.add_argument("--recruiter-activity", default="")
    parser.add_argument("--captured-at", default="")
    args = parser.parse_args()

    parsed = urlparse(args.detail_url.strip())
    if (
        parsed.scheme != "https"
        or parsed.hostname not in {"www.zhipin.com", "m.zhipin.com"}
        or "/job_detail/" not in parsed.path.casefold()
    ):
        raise SystemExit("--detail-url must be one exact BOSS job URL")
    jd_path = Path(args.jd_file).resolve(strict=True)
    evidence_path = Path(args.evidence_path).resolve(strict=True)
    jd_text = jd_path.read_text(encoding="utf-8").strip()
    if len(jd_text) < 80:
        raise SystemExit("captured JD is incomplete")
    external_id = BossJobAdapter.detail_external_id(args.detail_url)
    detail_url = BossJobAdapter.canonical_detail_url(
        args.detail_url,
        expected_external_id=external_id,
    )
    captured_at = args.captured_at.strip() or datetime.now(timezone.utc).isoformat()
    listing = BrowserJobListing(
        external_id=external_id,
        source="BOSS直聘",
        company_name=" ".join(args.company.split()),
        job_title=" ".join(args.title.split()),
        city=" ".join(args.city.split()),
        salary_text=" ".join(args.salary.split()),
        detail_url=detail_url,
        jd_text=jd_text,
        employment_type="全职",
        listing_status=ACTIVE_PUBLIC,
        captured_at=captured_at,
        source_page_url=detail_url,
        source_page_title=f"「{args.title}招聘」_{args.company}招聘-BOSS直聘",
        evidence_path=str(evidence_path),
        raw_metadata={
            "campaign_bound_exact_target_snapshot": True,
            "visible_desktop_exact_verification": True,
            "browser_control_surface": "windows_accessibility",
            "headless": False,
            "already_contacted": False,
            "new_contact_available": True,
            "captured_without_reload": True,
            "local_import_only": True,
        },
        recruiter_name=" ".join(args.recruiter_name.split()),
        recruiter_activity_text=" ".join(args.recruiter_activity.split()),
        recruiter_activity_observed_at=captured_at if args.recruiter_activity.strip() else "",
        recruiter_activity_source=(
            "boss_visible_exact_job_page" if args.recruiter_activity.strip() else ""
        ),
        listing_status_reason="Exact visible BOSS job exposed a complete JD and a new-contact action",
        listing_status_observed_at=captured_at,
        listing_status_source="visible_exact_job_page",
    )
    imported = JobImportService(CareerRepository()).import_listings([listing])
    if len(imported.opportunity_ids) != 1:
        raise SystemExit("exact local import did not bind to one opportunity")
    print(
        json.dumps(
            {
                "opportunityId": imported.opportunity_ids[0],
                "externalId": external_id,
                "detailUrl": detail_url,
                "companyName": args.company,
                "jobTitle": args.title,
                "externalWritePerformed": False,
                "browserOpened": False,
            },
            ensure_ascii=True,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
