from __future__ import annotations

import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import time
from urllib.parse import urlparse

from desktop_reply_agent.boss_desktop_execution import (
    APPLICATION_ACTION_LABELS,
    BossDesktopExecutionRunner,
    PywinautoBossDesktopBackend,
    _company_visible,
    _contains_text,
)
from desktop_reply_agent.boss_job_adapter import BossJobAdapter
from desktop_reply_agent.boss_platform_access import BossPlatformAccessController
from desktop_reply_agent.boss_visible_job_adapter import (
    _ALREADY_CONTACTED_MARKERS,
    _deduplicated_lines,
    extract_visible_jd,
    extract_visible_recruiter,
)
from desktop_reply_agent.browser_automation import BrowserRuntime
from desktop_reply_agent.candidate_automation_store import CandidateAutomationStore
from desktop_reply_agent.career_store import CareerRepository
from desktop_reply_agent.config import app_data_directory
from desktop_reply_agent.job_import_service import JobImportService
from desktop_reply_agent.job_listing_status import ACTIVE_PUBLIC, evaluate_job_listing_status
from desktop_reply_agent.job_source_adapter import BrowserJobListing


def _normalized(value: object) -> str:
    return " ".join(str(value).split())


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Read and import an explicit list of exact BOSS jobs. Each job is "
            "opened once; the command never reloads, clicks a job action, or types."
        )
    )
    parser.add_argument("--plan-file", required=True)
    parser.add_argument("--receipt-file", required=True)
    parser.add_argument("--confirm-visible-read-batch", action="store_true")
    args = parser.parse_args()
    if not args.confirm_visible_read_batch:
        raise SystemExit("--confirm-visible-read-batch is required")

    workspace = Path(__file__).resolve().parents[1]
    plan_path = Path(args.plan_file).resolve(strict=True)
    receipt_path = Path(args.receipt_file).resolve()
    try:
        receipt_path.relative_to(workspace)
    except ValueError as exc:
        raise SystemExit("--receipt-file must stay inside the workspace") from exc
    payload = json.loads(plan_path.read_text(encoding="utf-8"))
    entries = payload.get("entries")
    if payload.get("schemaVersion") != 1 or not isinstance(entries, list):
        raise SystemExit("exact-job read plan is invalid")
    if not 1 <= len(entries) <= 12:
        raise SystemExit("exact-job read plan must contain 1 to 12 entries")

    repository = CareerRepository()
    importer = JobImportService(repository)
    runtime = BrowserRuntime()
    automation_store = CandidateAutomationStore(
        app_data_directory() / "candidate_automation.sqlite3"
    )
    access = BossPlatformAccessController(automation_store)
    backend = PywinautoBossDesktopBackend()
    results: list[dict[str, object]] = []
    for sequence, raw in enumerate(entries, start=1):
        if not isinstance(raw, dict) or int(raw.get("sequence", 0)) != sequence:
            raise SystemExit(f"sequence {sequence}: invalid plan entry")
        raw_url = _normalized(raw.get("detailUrl", ""))
        parsed = urlparse(raw_url)
        if (
            parsed.scheme != "https"
            or parsed.hostname not in {"www.zhipin.com", "m.zhipin.com"}
            or "/job_detail/" not in parsed.path.casefold()
        ):
            raise SystemExit(f"sequence {sequence}: invalid exact BOSS URL")
        external_id = BossJobAdapter.detail_external_id(raw_url)
        detail_url = BossJobAdapter.canonical_detail_url(
            raw_url,
            expected_external_id=external_id,
        )
        company_name = _normalized(raw.get("companyName", ""))
        job_title = _normalized(raw.get("jobTitle", ""))
        if not company_name or not job_title:
            raise SystemExit(f"sequence {sequence}: company and title are required")
        fingerprint = sha256(
            (
                "boss_no_reload_exact_read|"
                + _normalized(payload.get("batchId", ""))
                + "|"
                + external_id
            ).encode("utf-8")
        ).hexdigest()
        grant = access.reserve(
            entry_point="candidate_automation:no_reload_exact_job_read_batch",
            operation_kind="exact_job_verification",
            external_write_intent=False,
            request_fingerprint=fingerprint,
            lease_seconds=5 * 60,
        )
        try:
            deadline = time.monotonic() + 30.0
            with runtime.open_visible_session("boss_jobs", detail_url):
                snapshot = backend.wait_for_snapshot(timeout_seconds=30.0)
                while True:
                    BossDesktopExecutionRunner._raise_for_security(snapshot)
                    values = backend.accessible_text(snapshot)
                    combined = " ".join((snapshot.window_title, *values))
                    current_url = backend.current_url(snapshot)
                    status = evaluate_job_listing_status(
                        source="BOSS直聘",
                        url=current_url or detail_url,
                        visible_status_text=combined,
                        raw_metadata={},
                        explicit_status=ACTIVE_PUBLIC,
                    )
                    identity_matches = bool(
                        _contains_text(combined, job_title)
                        and _company_visible(combined, company_name)
                    )
                    jd_text = extract_visible_jd(values)
                    has_action = any(
                        _contains_text(combined, marker)
                        for marker in (
                            *APPLICATION_ACTION_LABELS,
                            *_ALREADY_CONTACTED_MARKERS,
                        )
                    )
                    if identity_matches and ((jd_text and has_action) or status.terminal):
                        break
                    if time.monotonic() >= deadline:
                        raise RuntimeError(
                            "Exact company, job, complete JD, and action state were not "
                            "visible within 30 seconds; no reload was attempted"
                        )
                    time.sleep(0.25)
                    snapshot = backend.snapshot()

                observed_external_id = ""
                try:
                    observed_external_id = BossJobAdapter.detail_external_id(current_url)
                except ValueError:
                    pass
                if observed_external_id and observed_external_id != external_id:
                    raise RuntimeError("The visible page resolved to a different job id")
                evidence = runtime.save_text_evidence(
                    "boss_no_reload_exact_detail",
                    current_url or detail_url,
                    "\n".join(_deduplicated_lines(values)),
                )
                recruiter_name, recruiter_activity = extract_visible_recruiter(values)
                already_contacted = any(
                    _contains_text(combined, marker)
                    for marker in _ALREADY_CONTACTED_MARKERS
                )
                new_contact = any(
                    _contains_text(combined, marker)
                    for marker in APPLICATION_ACTION_LABELS
                ) and not already_contacted
                captured_at = datetime.now(timezone.utc).isoformat()

            if status.terminal:
                results.append(
                    {
                        "sequence": sequence,
                        "companyName": company_name,
                        "jobTitle": job_title,
                        "detailUrl": detail_url,
                        "listingStatus": status.status,
                        "skipped": True,
                        "evidencePath": str(evidence),
                    }
                )
                access.finish_read(
                    grant,
                    result_category="exact_job_terminal_no_reload",
                    result_detail="Exact BOSS job was terminal and was not imported for action",
                    evidence_summary=f"external_id={external_id};reload=false",
                )
                continue

            listing = BrowserJobListing(
                external_id=external_id,
                source="BOSS直聘",
                company_name=company_name,
                job_title=job_title,
                city=_normalized(raw.get("city", "")),
                salary_text=_normalized(raw.get("salaryText", "")),
                detail_url=detail_url,
                jd_text=jd_text,
                employment_type=_normalized(raw.get("employmentType", "全职")),
                source_page_url=detail_url,
                source_page_title=snapshot.window_title,
                evidence_path=str(evidence),
                raw_metadata={
                    "visible_desktop_exact_verification": True,
                    "browser_control_surface": "windows_accessibility",
                    "headless": False,
                    "already_contacted": already_contacted,
                    "new_contact_available": new_contact,
                    "captured_without_reload": True,
                    "discovery_read_only": True,
                },
                captured_at=captured_at,
                recruiter_name=recruiter_name,
                recruiter_activity_text=recruiter_activity,
                recruiter_activity_observed_at=(captured_at if recruiter_activity else ""),
                recruiter_activity_source=(
                    "boss_visible_exact_job_page" if recruiter_activity else ""
                ),
                listing_status=ACTIVE_PUBLIC,
                listing_status_reason=(
                    "Exact visible BOSS job exposed a complete JD and action state"
                ),
                listing_status_observed_at=captured_at,
                listing_status_source="visible_exact_job_page",
            )
            imported = importer.import_listings([listing])
            if len(imported.opportunity_ids) != 1:
                raise RuntimeError("Exact active job did not bind to one opportunity")
            result = {
                "sequence": sequence,
                "opportunityId": imported.opportunity_ids[0],
                "companyName": company_name,
                "jobTitle": job_title,
                "detailUrl": detail_url,
                "listingStatus": ACTIVE_PUBLIC,
                "recruiterName": recruiter_name,
                "recruiterActivityText": recruiter_activity,
                "alreadyContacted": already_contacted,
                "newContactAvailable": new_contact,
                "jdLength": len(jd_text),
                "evidencePath": str(evidence),
                "reloadAttempted": False,
                "externalWritePerformed": False,
            }
            results.append(result)
            access.finish_read(
                grant,
                result_category="exact_job_imported_no_reload",
                result_detail="Exact active BOSS job was read once and imported locally",
                evidence_summary=(
                    f"opportunity={result['opportunityId']};reload=false;external_write=false"
                ),
            )
        except BaseException as exc:
            access.fail(grant, exc)
            raise

    receipt = {
        "batchId": _normalized(payload.get("batchId", "")),
        "visibleSessionCount": len(entries),
        "reloadAttempted": False,
        "externalWritePerformed": False,
        "results": results,
    }
    receipt_path.parent.mkdir(parents=True, exist_ok=True)
    receipt_path.write_text(
        json.dumps(receipt, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(json.dumps(receipt, ensure_ascii=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
