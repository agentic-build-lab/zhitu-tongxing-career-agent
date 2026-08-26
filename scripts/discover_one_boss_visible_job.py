from __future__ import annotations

import argparse
from dataclasses import asdict
from hashlib import sha256
import json
from urllib.parse import urlparse

from desktop_reply_agent.boss_platform_access import BossPlatformAccessController
from desktop_reply_agent.boss_visible_search_adapter import BossVisibleSearchAdapter
from desktop_reply_agent.browser_automation import BrowserRuntime
from desktop_reply_agent.career_store import CareerRepository
from desktop_reply_agent.job_import_service import JobImportService
from desktop_reply_agent.job_source_adapter import JobDiscoveryRequest


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Read a bounded BOSS search-result page through the ordinary visible project Chrome."
    )
    parser.add_argument("--search-url", required=True)
    parser.add_argument("--maximum-results", type=int, default=1)
    parser.add_argument("--confirm-one-visible-read", action="store_true")
    parser.add_argument("--import-local", action="store_true")
    parser.add_argument("--summary-only", action="store_true")
    args = parser.parse_args()
    parsed = urlparse(args.search_url)
    if (
        not args.confirm_one_visible_read
        or parsed.scheme != "https"
        or parsed.hostname != "www.zhipin.com"
        or not (
            parsed.path.casefold() == "/web/geek/jobs"
            or parsed.path.casefold().startswith("/zhaopin/")
        )
    ):
        raise SystemExit("an explicit confirmation and official BOSS search URL are required")
    if not 1 <= args.maximum_results <= 20:
        raise SystemExit("--maximum-results must be between 1 and 20")

    fingerprint = sha256(
        (
            "visible_bounded_job_search|"
            + args.search_url
            + "|"
            + str(args.maximum_results)
        ).encode("utf-8")
    ).hexdigest()
    access = BossPlatformAccessController()
    grant = access.reserve(
        entry_point="candidate_automation:visible_single_job_search",
        operation_kind="job_discovery",
        external_write_intent=False,
        request_fingerprint=fingerprint,
        lease_seconds=5 * 60,
    )
    try:
        listings = BossVisibleSearchAdapter(BrowserRuntime()).discover(
            JobDiscoveryRequest(
                url=args.search_url,
                adapter_id="boss_jobs",
                headless=False,
                maximum_results=args.maximum_results,
            )
        )
        imported = None
        if args.import_local:
            imported = JobImportService(CareerRepository()).import_listings(listings)
        access.finish_read(
            grant,
            result_category="visible_single_job_search",
            result_detail="a bounded BOSS search page was inspected through ordinary visible Chrome",
            evidence_summary=(
                f"detected={len(listings)}; maximum_results={args.maximum_results}"
            ),
        )
        print(
            json.dumps(
                {
                    "listings": [
                        (
                            {
                                "jobTitle": item.job_title,
                                "companyName": item.company_name,
                                "city": item.city,
                                "salaryText": item.salary_text,
                                "detailUrl": item.detail_url,
                            }
                            if args.summary_only
                            else asdict(item)
                        )
                        for item in listings
                    ],
                    "import": (
                        {
                            "opportunityIds": list(imported.opportunity_ids),
                            "created": imported.created,
                            "updated": imported.updated,
                            "skipped": imported.skipped,
                        }
                        if imported is not None
                        else None
                    ),
                },
                ensure_ascii=False,
            )
        )
        return 0
    except BaseException as exc:
        access.fail(grant, exc)
        raise


if __name__ == "__main__":
    raise SystemExit(main())
