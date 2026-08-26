from __future__ import annotations

import argparse
from dataclasses import replace
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
from urllib.parse import urlparse

from desktop_reply_agent.boss_job_adapter import BossJobAdapter
from desktop_reply_agent.boss_platform_access import BossPlatformAccessController
from desktop_reply_agent.boss_visible_job_adapter import BossVisibleJobAdapter
from desktop_reply_agent.career_store import CareerRepository
from desktop_reply_agent.job_import_service import JobImportService
from desktop_reply_agent.job_listing_status import ACTIVE_PUBLIC
from desktop_reply_agent.job_source_adapter import BrowserJobListing


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Verify and import a bounded list of exact BOSS jobs through visible UI."
    )
    parser.add_argument("--plan-file", required=True)
    parser.add_argument("--confirm-visible-read-batch", action="store_true")
    parser.add_argument("--start-sequence", type=int, default=1)
    parser.add_argument("--maximum-entries", type=int, default=20)
    args = parser.parse_args()
    if not args.confirm_visible_read_batch:
        raise SystemExit("--confirm-visible-read-batch is required")
    plan_path = Path(args.plan_file).resolve(strict=True)
    payload = json.loads(plan_path.read_text(encoding="utf-8"))
    entries = payload.get("entries")
    if payload.get("schemaVersion") != 1 or not isinstance(entries, list):
        raise SystemExit("visible exact-job import plan is invalid")
    if not 1 <= len(entries) <= 20:
        raise SystemExit("visible exact-job import plan must contain 1 to 20 entries")
    if not 1 <= args.start_sequence <= len(entries):
        raise SystemExit("--start-sequence is outside the plan")
    if not 1 <= args.maximum_entries <= 20:
        raise SystemExit("--maximum-entries must be between 1 and 20")
    selected_entries = entries[
        args.start_sequence - 1 : args.start_sequence - 1 + args.maximum_entries
    ]

    repository = CareerRepository()
    importer = JobImportService(repository)
    access = BossPlatformAccessController()
    results: list[dict[str, object]] = []
    for offset, raw in enumerate(selected_entries):
        expected_sequence = args.start_sequence + offset
        sequence = int(raw.get("sequence", 0)) if isinstance(raw, dict) else 0
        if not isinstance(raw, dict) or sequence != expected_sequence:
            raise SystemExit("visible exact-job import sequence is invalid")
        detail_url = str(raw.get("detailUrl", "")).strip()
        parsed = urlparse(detail_url)
        if (
            parsed.scheme != "https"
            or parsed.hostname not in {"www.zhipin.com", "m.zhipin.com"}
            or "/job_detail/" not in parsed.path.casefold()
        ):
            raise SystemExit(f"sequence {sequence}: invalid exact BOSS URL")
        external_id = BossJobAdapter.detail_external_id(detail_url)
        company_name = " ".join(str(raw.get("companyName", "")).split())
        job_title = " ".join(str(raw.get("jobTitle", "")).split())
        if not company_name or not job_title:
            raise SystemExit(f"sequence {sequence}: company/job identity is missing")
        fingerprint = sha256(
            (
                "visible_exact_job_import|"
                + str(payload.get("batchId", ""))
                + "|"
                + external_id
            ).encode("utf-8")
        ).hexdigest()
        grant = access.reserve(
            entry_point="candidate_automation:visible_exact_job_import",
            operation_kind="exact_job_verification",
            external_write_intent=False,
            request_fingerprint=fingerprint,
            lease_seconds=5 * 60,
        )
        search_card_salary = " ".join(str(raw.get("salaryText", "")).split())
        template = BrowserJobListing(
            external_id=external_id,
            source="BOSS直聘",
            company_name=company_name,
            job_title=job_title,
            city=" ".join(str(raw.get("city", "")).split()),
            # The visible adapter decodes BOSS private-use salary digits and
            # binds them to this separately observed live search-card value.
            salary_text=search_card_salary,
            detail_url=detail_url,
            jd_text="",
            employment_type="全职",
            listing_status=ACTIVE_PUBLIC,
            captured_at=datetime.now(timezone.utc).isoformat(),
            raw_metadata={
                "batch_id": str(payload.get("batchId", "")),
                "sequence": sequence,
                "search_card_bound": True,
                "search_card_salary": search_card_salary,
            },
        )
        try:
            verified = BossVisibleJobAdapter().verify_job_detail(
                template,
                headless=False,
            )
            verified = replace(verified, salary_text=search_card_salary)
            if verified.listing_status != ACTIVE_PUBLIC:
                raise RuntimeError(
                    f"sequence {sequence}: exact listing is not active_public"
                )
            imported = importer.import_listings([verified])
            if len(imported.opportunity_ids) != 1:
                raise RuntimeError(
                    f"sequence {sequence}: exact listing did not bind to one opportunity"
                )
            result = {
                "sequence": sequence,
                "opportunityId": imported.opportunity_ids[0],
                "companyName": verified.company_name,
                "jobTitle": verified.job_title,
                "detailUrl": verified.detail_url,
                "listingStatus": verified.listing_status,
                "recruiterName": verified.recruiter_name,
                "recruiterActivityText": verified.recruiter_activity_text,
                "jdLength": len(verified.jd_text),
                "alreadyContacted": (
                    verified.raw_metadata.get("already_contacted") is True
                ),
                "newContactAvailable": (
                    verified.raw_metadata.get("new_contact_available") is True
                ),
                "evidencePath": verified.evidence_path,
            }
        except BaseException as exc:
            access.fail(grant, exc)
            raise
        else:
            access.finish_read(
                grant,
                result_category="visible_exact_job_imported",
                result_detail="Exact active BOSS job verified and imported locally",
                evidence_summary=(
                    f"sequence={sequence};external_write=false;"
                    f"opportunity={result['opportunityId']}"
                ),
            )
            results.append(result)
    print(json.dumps({"results": results}, ensure_ascii=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
