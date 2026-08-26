from __future__ import annotations

import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path

from desktop_reply_agent.boss_desktop_execution import (
    APPLICATION_ACTION_LABELS,
    APPLICATION_SUCCESS_MARKERS,
    _company_visible,
    _contains_text,
)
from desktop_reply_agent.boss_job_adapter import BossJobAdapter
from desktop_reply_agent.boss_visible_job_adapter import (
    BossVisibleJobAdapter,
    extract_visible_jd,
    extract_visible_recruiter,
)
from desktop_reply_agent.career_store import CareerRepository
from desktop_reply_agent.config import app_data_directory
from desktop_reply_agent.job_import_service import JobImportService
from desktop_reply_agent.job_listing_status import ACTIVE_PUBLIC
from desktop_reply_agent.job_source_adapter import BrowserJobListing


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Recover one locally captured, fully bound BOSS exact-job page "
            "without opening the platform again."
        )
    )
    parser.add_argument("--plan-file", required=True)
    parser.add_argument("--sequence", required=True, type=int)
    parser.add_argument("--evidence-file", required=True)
    args = parser.parse_args()

    plan_path = Path(args.plan_file).resolve(strict=True)
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    entries = plan.get("entries")
    if plan.get("schemaVersion") != 1 or not isinstance(entries, list):
        raise SystemExit("exact-job plan is invalid")
    entry = next(
        (
            value
            for value in entries
            if isinstance(value, dict)
            and int(value.get("sequence", 0)) == args.sequence
        ),
        None,
    )
    if entry is None:
        raise SystemExit("sequence is not present in the exact-job plan")

    evidence = Path(args.evidence_file).resolve(strict=True)
    evidence_root = (
        app_data_directory()
        / "browser_runtime"
        / "evidence"
    ).resolve(strict=True)
    if evidence.parent != evidence_root or not evidence.name.startswith(
        "boss_visible_exact_detail_failure_"
    ):
        raise SystemExit("evidence must be a project-owned exact-detail capture")

    text = evidence.read_text(encoding="utf-8")
    values = tuple(text.splitlines())
    company_name = " ".join(str(entry.get("companyName", "")).split())
    job_title = " ".join(str(entry.get("jobTitle", "")).split())
    salary_text = " ".join(str(entry.get("salaryText", "")).split())
    detail_url = str(entry.get("detailUrl", "")).strip()
    external_id = BossJobAdapter.detail_external_id(detail_url)
    if not _contains_text(text, job_title):
        raise SystemExit("evidence does not contain the exact job title")
    if not _company_visible(text, company_name):
        raise SystemExit("evidence does not contain the exact company identity")
    if salary_text and not _contains_text(text, salary_text):
        raise SystemExit("evidence does not contain the bound search-card salary")
    if not any(_contains_text(text, marker) for marker in APPLICATION_ACTION_LABELS):
        raise SystemExit("evidence does not contain an active communication action")
    jd_text = extract_visible_jd(values)
    if not jd_text:
        raise SystemExit("evidence does not contain a complete JD block")

    observed_at = datetime.fromtimestamp(
        evidence.stat().st_mtime,
        tz=timezone.utc,
    ).isoformat()
    recruiter_name, recruiter_activity = extract_visible_recruiter(values)
    already_contacted = any(
        _contains_text(text, marker) for marker in APPLICATION_SUCCESS_MARKERS
    )
    listing = BrowserJobListing(
        external_id=external_id,
        source=BossVisibleJobAdapter.display_name,
        company_name=company_name,
        job_title=job_title,
        city=" ".join(str(entry.get("city", "")).split()),
        salary_text=salary_text,
        detail_url=detail_url,
        jd_text=jd_text,
        employment_type="全职",
        listing_status=ACTIVE_PUBLIC,
        captured_at=observed_at,
        source_page_url=detail_url,
        source_page_title=values[0].strip() if values else "",
        evidence_path=str(evidence),
        recruiter_name=recruiter_name,
        recruiter_activity_text=recruiter_activity,
        recruiter_activity_observed_at=(observed_at if recruiter_activity else ""),
        recruiter_activity_source=(
            "boss_visible_exact_job_page" if recruiter_activity else ""
        ),
        raw_metadata={
            "batch_id": str(plan.get("batchId", "")),
            "sequence": args.sequence,
            "search_card_bound": True,
            "search_card_salary": salary_text,
            "campaign_bound_exact_target_snapshot": True,
            "visible_desktop_exact_verification": True,
            "browser_control_surface": "windows_accessibility",
            "recovered_from_local_failure_evidence": True,
            "recovery_evidence_sha256": sha256(evidence.read_bytes()).hexdigest(),
            "already_contacted": already_contacted,
            "new_contact_available": not already_contacted,
            "external_write": False,
        },
    )
    imported = JobImportService(CareerRepository()).import_listings([listing])
    if len(imported.opportunity_ids) != 1:
        raise SystemExit("recovered evidence did not bind to one opportunity")
    print(
        json.dumps(
            {
                "sequence": args.sequence,
                "opportunityId": imported.opportunity_ids[0],
                "companyName": company_name,
                "jobTitle": job_title,
                "jdLength": len(jd_text),
                "recruiterName": recruiter_name,
                "recruiterActivityText": recruiter_activity,
                "evidencePath": str(evidence),
                "platformOpened": False,
                "externalWrite": False,
            },
            ensure_ascii=True,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
