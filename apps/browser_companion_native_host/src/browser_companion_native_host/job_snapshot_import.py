from __future__ import annotations

from hashlib import sha256
import json
import re
from typing import Any

from desktop_reply_agent.career_store import CareerRepository
from desktop_reply_agent.job_import_service import JobImportService
from desktop_reply_agent.job_source_adapter import BrowserJobListing

from .action_store import BrowserActionStore


def _external_id(detail_url: str, company_name: str, job_title: str) -> str:
    match = re.search(r"/job_detail/([^/?#]+)", detail_url)
    if match:
        return match.group(1).removesuffix(".html")
    material = "|".join((detail_url, company_name, job_title))
    return sha256(material.encode("utf-8")).hexdigest()[:20]


def _latest_job_snapshot(
    store: BrowserActionStore,
    platform_id: str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    for event in store.list_events(100):
        if event["event_type"] != "page_snapshot":
            continue
        if event["platform_id"] != platform_id:
            continue
        try:
            payload = json.loads(event["payload_json"])
        except json.JSONDecodeError:
            continue
        if (
            isinstance(payload, dict)
            and isinstance(payload.get("jobs"), list)
            and payload["jobs"]
        ):
            return event, payload
    raise ValueError("没有找到包含岗位的浏览器页面快照，请刷新目标招聘页面")


def import_latest_browser_jobs(
    browser_store: BrowserActionStore,
    career_repository: CareerRepository,
    *,
    platform_id: str = "boss_jobs",
    maximum_results: int = 50,
) -> dict[str, Any]:
    event, payload = _latest_job_snapshot(browser_store, platform_id)
    page_url = str(payload.get("pageUrl", "")).strip()
    observed_at = str(payload.get("observedAt", event["created_at"])).strip()
    raw_jobs = payload.get("jobs", [])[: max(1, min(maximum_results, 300))]
    listings: list[BrowserJobListing] = []
    for raw_job in raw_jobs:
        if not isinstance(raw_job, dict):
            continue
        title = str(raw_job.get("title", "")).strip()
        company = str(raw_job.get("company", "")).strip()
        detail_url = str(raw_job.get("detailUrl", "")).strip()
        listings.append(
            BrowserJobListing(
                external_id=_external_id(detail_url, company, title),
                source="BOSS直聘" if platform_id == "boss_jobs" else platform_id,
                company_name=company,
                job_title=title,
                company_url=str(raw_job.get("companyUrl", "")).strip(),
                city=str(raw_job.get("city", "")).strip(),
                salary_text=str(raw_job.get("salary", "")).strip(),
                employment_type=str(raw_job.get("employmentType", "")).strip(),
                detail_url=detail_url,
                source_page_url=page_url,
                source_page_title=str(payload.get("pageType", "")).strip(),
                raw_metadata={
                    "bridge_event_id": event["id"],
                    "observed_at": observed_at,
                },
                captured_at=observed_at,
            )
        )
    result = JobImportService(career_repository).import_listings(listings)
    return {
        "platformId": platform_id,
        "sourceEventId": event["id"],
        "sourcePageUrl": page_url,
        "observedAt": observed_at,
        "detected": len(raw_jobs),
        "created": result.created,
        "updated": result.updated,
        "skipped": result.skipped,
        "opportunityIds": list(result.opportunity_ids),
    }


def import_latest_browser_job_detail(
    browser_store: BrowserActionStore,
    career_repository: CareerRepository,
    *,
    platform_id: str = "boss_jobs",
) -> dict[str, Any]:
    event: dict[str, Any] | None = None
    payload: dict[str, Any] | None = None
    detail: dict[str, Any] | None = None
    for candidate in browser_store.list_events(100):
        if candidate["event_type"] != "page_snapshot":
            continue
        if candidate["platform_id"] != platform_id:
            continue
        try:
            candidate_payload = json.loads(candidate["payload_json"])
        except json.JSONDecodeError:
            continue
        candidate_detail = (
            candidate_payload.get("jobDetail")
            if isinstance(candidate_payload, dict)
            else None
        )
        if isinstance(candidate_detail, dict) and (
            candidate_detail.get("title") or candidate_detail.get("jdText")
        ):
            event = candidate
            payload = candidate_payload
            detail = candidate_detail
            break
    if event is None or payload is None or detail is None:
        raise ValueError("没有找到岗位详情快照，请在浏览器中打开一个岗位详情页")
    detail_url = str(detail.get("detailUrl", payload.get("pageUrl", ""))).strip()
    company = str(detail.get("company", "")).strip()
    title = str(detail.get("title", "")).strip()
    observed_at = str(payload.get("observedAt", event["created_at"])).strip()
    listing = BrowserJobListing(
        external_id=_external_id(detail_url, company, title),
        source="BOSS直聘" if platform_id == "boss_jobs" else platform_id,
        company_name=company,
        job_title=title,
        company_url=str(detail.get("companyUrl", "")).strip(),
        city=str(detail.get("city", "")).strip(),
        salary_text=str(detail.get("salary", "")).strip(),
        employment_type=str(detail.get("employmentType", "")).strip(),
        detail_url=detail_url,
        jd_text=str(detail.get("jdText", "")).strip(),
        source_page_url=str(payload.get("pageUrl", "")).strip(),
        source_page_title=str(payload.get("pageType", "岗位详情")).strip(),
        raw_metadata={
            "bridge_event_id": event["id"],
            "observed_at": observed_at,
            "passive_detail_snapshot": True,
        },
        captured_at=observed_at,
    )
    result = JobImportService(career_repository).import_listings([listing])
    return {
        "platformId": platform_id,
        "sourceEventId": event["id"],
        "sourcePageUrl": str(payload.get("pageUrl", "")).strip(),
        "observedAt": observed_at,
        "title": title,
        "company": company,
        "jdCharacters": len(listing.jd_text),
        "created": result.created,
        "updated": result.updated,
        "skipped": result.skipped,
        "opportunityIds": list(result.opportunity_ids),
    }
