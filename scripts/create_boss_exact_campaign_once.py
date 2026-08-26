from __future__ import annotations

import argparse
from datetime import datetime, timedelta
import json

from desktop_reply_agent.career_store import CareerRepository
from desktop_reply_agent.platform_application_preview import (
    PlatformApplicationPreviewService,
)

def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Create one exact-target BOSS campaign and pause every prior campaign."
    )
    parser.add_argument("--opportunity-id", required=True)
    parser.add_argument(
        "--job-title-term",
        action="append",
        dest="job_title_terms",
        default=[],
        help="Repeat for each exact title term that may appear on the live listing.",
    )
    parser.add_argument("--minutes", type=int, default=30)
    return parser.parse_args()


def main() -> int:
    args = _parse_args()
    repository = CareerRepository()
    service = PlatformApplicationPreviewService(repository)
    opportunity = repository.get_opportunity(args.opportunity_id)
    if opportunity is None:
        raise ValueError("Exact-target opportunity does not exist")
    job_title_terms = args.job_title_terms or [opportunity.job_title]
    paused = service.pause_all_automation_campaigns()
    campaign = service.create_automation_campaign(
        opportunity_id=args.opportunity_id,
        job_title_terms=job_title_terms,
        expires_at=(
            datetime.now().astimezone() + timedelta(minutes=max(1, args.minutes))
        ).isoformat(),
        max_applications=1,
        max_hr_messages=0,
    )
    print(
        json.dumps(
            {
                "pausedPreviousCampaigns": paused,
                "campaign": campaign,
                "scope": {
                    "opportunityId": args.opportunity_id,
                    "maximumApplications": 1,
                    "maximumHrMessages": 0,
                },
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
