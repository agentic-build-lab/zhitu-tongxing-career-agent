from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sqlite3
from typing import Any
from urllib.parse import urlparse, urlunparse

from .career_store import CareerRepository
from .job_import_service import JobImportService
from .job_source_adapter import BrowserJobListing


SYNC_CURSOR_KEY = "browser_companion_boss_events"


class BrowserCompanionSyncError(RuntimeError):
    """The local bridge could not be read safely; this is not an empty batch."""


def default_bridge_database_path() -> Path:
    if configured_root := os.environ.get("AI_CAREER_AGENT_DATA_ROOT", "").strip():
        return Path(configured_root) / "browser_companion" / "bridge.sqlite3"
    root = Path(os.environ.get("LOCALAPPDATA", Path.home()))
    return root / "ai_career_agent" / "browser_companion" / "bridge.sqlite3"


def _external_id(detail_url: str, company_name: str, job_title: str) -> str:
    match = re.search(r"/job_detail/([^/?#]+)", detail_url)
    if match:
        return match.group(1).removesuffix(".html")
    material = "|".join((detail_url, company_name, job_title))
    return sha256(material.encode("utf-8")).hexdigest()[:20]


def _text(value: Any) -> str:
    return str(value).strip() if value is not None else ""


def _canonical_job_url(value: object) -> str:
    parsed = urlparse(_text(value))
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return ""
    return urlunparse(
        (
            parsed.scheme.casefold(),
            parsed.netloc.casefold(),
            parsed.path.rstrip("/"),
            "",
            "",
            "",
        )
    )


@dataclass(frozen=True, slots=True)
class PassiveBrowserSyncResult:
    scanned_events: int = 0
    imported_snapshots: int = 0
    created: int = 0
    updated: int = 0
    skipped: int = 0
    cursor: int = 0

    @property
    def changed(self) -> bool:
        return self.created > 0 or self.updated > 0


class BrowserCompanionSyncService:
    """Consume passive extension snapshots without controlling the browser."""

    def __init__(
        self,
        repository: CareerRepository,
        bridge_database_path: Path | None = None,
    ) -> None:
        self.repository = repository
        self.bridge_database_path = bridge_database_path or default_bridge_database_path()
        self.import_service = JobImportService(repository)

    def _bridge_identity(self) -> str:
        if not self.bridge_database_path.exists():
            return ""
        uri = self.bridge_database_path.resolve().as_uri() + "?mode=ro"
        try:
            connection = sqlite3.connect(uri, uri=True, timeout=3)
            connection.row_factory = sqlite3.Row
            try:
                row = connection.execute(
                    """
                    SELECT metadata_value FROM bridge_metadata
                    WHERE metadata_key = 'instance_id'
                    """
                ).fetchone()
            except sqlite3.Error:
                row = None
        except sqlite3.Error as exc:
            raise BrowserCompanionSyncError(
                f"无法读取浏览器伴侣数据库身份：{exc}"
            ) from exc
        finally:
            if "connection" in locals():
                connection.close()
        if row is not None and _text(row["metadata_value"]):
            return _text(row["metadata_value"])
        try:
            stat = self.bridge_database_path.stat()
        except OSError as exc:
            raise BrowserCompanionSyncError(
                f"无法读取浏览器伴侣数据库文件信息：{exc}"
            ) from exc
        legacy_material = "|".join(
            (
                str(self.bridge_database_path.resolve()),
                str(getattr(stat, "st_dev", 0)),
                str(getattr(stat, "st_ino", 0)),
                str(getattr(stat, "st_ctime_ns", 0)),
            )
        )
        return "legacy_" + sha256(legacy_material.encode("utf-8")).hexdigest()[:24]

    @staticmethod
    def _instance_cursor_key(bridge_identity: str) -> str:
        digest = sha256(bridge_identity.encode("utf-8")).hexdigest()[:24]
        return f"{SYNC_CURSOR_KEY}:{digest}"

    def _new_events(self, cursor: int, limit: int) -> list[sqlite3.Row]:
        if not self.bridge_database_path.exists():
            return []
        uri = self.bridge_database_path.resolve().as_uri() + "?mode=ro"
        try:
            connection = sqlite3.connect(uri, uri=True, timeout=3)
            connection.row_factory = sqlite3.Row
            rows = connection.execute(
                """
                SELECT id, payload_json, created_at
                FROM browser_events
                WHERE id > ? AND event_type = 'page_snapshot'
                  AND platform_id = 'boss_jobs'
                ORDER BY id ASC
                LIMIT ?
                """,
                (cursor, max(1, min(limit, 500))),
            ).fetchall()
        except sqlite3.Error as exc:
            raise BrowserCompanionSyncError(
                f"读取浏览器伴侣页面快照失败：{exc}"
            ) from exc
        finally:
            if "connection" in locals():
                connection.close()
        return rows

    def reconcile_user_opened_provenance(
        self,
        limit: int = 2000,
    ) -> dict[str, int]:
        """Backfill trusted page provenance without replaying stale job fields."""

        if not self.bridge_database_path.exists():
            return {"scannedEvents": 0, "matchedJobs": 0, "updatedJobs": 0}
        uri = self.bridge_database_path.resolve().as_uri() + "?mode=ro"
        try:
            with sqlite3.connect(uri, uri=True, timeout=3) as connection:
                connection.row_factory = sqlite3.Row
                rows = connection.execute(
                    """
                    SELECT id, payload_json, created_at
                    FROM browser_events
                    WHERE event_type = 'page_snapshot'
                      AND platform_id = 'boss_jobs'
                    ORDER BY id DESC
                    LIMIT ?
                    """,
                    (max(1, min(int(limit), 10_000)),),
                ).fetchall()
        except sqlite3.Error as exc:
            raise BrowserCompanionSyncError(
                f"无法回溯浏览器伴侣页面来源：{exc}"
            ) from exc

        observed_by_url: dict[str, tuple[str, int]] = {}
        for row in rows:
            try:
                payload = json.loads(str(row["payload_json"]))
            except (TypeError, ValueError, json.JSONDecodeError):
                continue
            if not isinstance(payload, dict):
                continue
            observed_at = _text(payload.get("observedAt")) or _text(row["created_at"])
            raw_jobs = payload.get("jobs", [])
            if not isinstance(raw_jobs, list):
                raw_jobs = []
            detail = payload.get("jobDetail")
            if isinstance(detail, dict):
                raw_jobs = [*raw_jobs, detail]
            page_url = _canonical_job_url(payload.get("pageUrl"))
            for raw in raw_jobs:
                if not isinstance(raw, dict):
                    continue
                canonical = _canonical_job_url(raw.get("detailUrl")) or page_url
                if canonical and canonical not in observed_by_url:
                    observed_by_url[canonical] = (observed_at, int(row["id"]))

        matched = 0
        updated = 0
        for opportunity in self.repository.list_opportunities():
            observation = observed_by_url.get(
                _canonical_job_url(opportunity.source_url)
            )
            if observation is None:
                continue
            matched += 1
            existing = opportunity.field_provenance.get("source_url", {})
            if isinstance(existing, dict) and existing.get("userOpenedSnapshot") is True:
                continue
            observed_at, event_id = observation
            opportunity.field_provenance = dict(opportunity.field_provenance)
            opportunity.field_provenance["source_url"] = {
                "source": "boss_browser_companion",
                "observedAt": observed_at,
                "userOpenedSnapshot": True,
                "bridgeEventId": event_id,
            }
            self.repository.upsert_opportunity(opportunity)
            updated += 1
        return {
            "scannedEvents": len(rows),
            "matchedJobs": matched,
            "updatedJobs": updated,
        }

    @staticmethod
    def _listing(raw: dict[str, Any], payload: dict[str, Any], event_id: int) -> BrowserJobListing:
        detail_url = _text(raw.get("detailUrl"))
        company = _text(raw.get("company"))
        title = _text(raw.get("title"))
        observed_at = _text(payload.get("observedAt"))
        recruiter_activity_text = _text(raw.get("recruiterActivityText"))
        recruiter_activity_observed_at = (
            _text(raw.get("recruiterActivityObservedAt"))
            if recruiter_activity_text
            else ""
        )
        return BrowserJobListing(
            external_id=_external_id(detail_url, company, title),
            source="BOSS直聘",
            company_name=company,
            job_title=title,
            company_url=_text(raw.get("companyUrl")),
            city=_text(raw.get("city")),
            salary_text=_text(raw.get("salary")),
            employment_type=_text(raw.get("employmentType")),
            detail_url=detail_url,
            jd_text=_text(raw.get("jdText")),
            source_page_url=_text(payload.get("pageUrl")),
            source_page_title=_text(payload.get("pageType")),
            raw_metadata={
                "bridge_event_id": event_id,
                "observed_at": observed_at,
                "passive_extension_snapshot": True,
                "recruiter_activity_text": recruiter_activity_text,
                "recruiter_activity_observed_at": (
                    recruiter_activity_observed_at
                ),
            },
            captured_at=observed_at,
            recruiter_name=_text(raw.get("recruiterName")),
            recruiter_activity_text=recruiter_activity_text,
            recruiter_activity_observed_at=recruiter_activity_observed_at,
            recruiter_activity_source=(
                "boss_browser_companion"
                if recruiter_activity_text
                else ""
            ),
        )

    def sync(self, limit: int = 200) -> PassiveBrowserSyncResult:
        bridge_identity = self._bridge_identity()
        if not bridge_identity:
            return PassiveBrowserSyncResult(
                cursor=self.repository.load_integration_cursor(SYNC_CURSOR_KEY)
            )
        instance_cursor_key = self._instance_cursor_key(bridge_identity)
        cursor = self.repository.load_integration_cursor(instance_cursor_key)
        rows = self._new_events(cursor, limit)
        if not rows:
            return PassiveBrowserSyncResult(cursor=cursor)

        latest_lists: dict[str, tuple[int, dict[str, Any]]] = {}
        latest_details: dict[str, tuple[int, dict[str, Any], dict[str, Any]]] = {}
        maximum_event_id = cursor
        for row in rows:
            event_id = int(row["id"])
            maximum_event_id = max(maximum_event_id, event_id)
            try:
                payload = json.loads(row["payload_json"])
            except (TypeError, json.JSONDecodeError):
                continue
            if not isinstance(payload, dict):
                continue
            jobs = payload.get("jobs")
            if isinstance(jobs, list) and jobs:
                session_key = _text(payload.get("searchSessionKey")) or "|".join(
                    (
                        _text(payload.get("pageUrl")),
                        json.dumps(payload.get("searchContext"), ensure_ascii=False, sort_keys=True),
                    )
                )
                latest_lists[session_key] = (event_id, payload)
            detail = payload.get("jobDetail")
            if isinstance(detail, dict) and (detail.get("title") or detail.get("jdText")):
                detail_key = _text(detail.get("detailUrl")) or _text(payload.get("pageUrl"))
                latest_details[detail_key] = (event_id, payload, detail)

        listings: list[BrowserJobListing] = []
        for event_id, payload in latest_lists.values():
            for raw in payload.get("jobs", [])[:300]:
                if isinstance(raw, dict):
                    listings.append(self._listing(raw, payload, event_id))
        for event_id, payload, detail in latest_details.values():
            listings.append(self._listing(detail, payload, event_id))

        result = self.import_service.import_listings(listings)
        self.repository.save_integration_cursor(instance_cursor_key, maximum_event_id)
        # Keep the historical aggregate cursor for diagnostics only. Reads are
        # bound to the bridge instance so replacing the database cannot blind sync.
        self.repository.save_integration_cursor(SYNC_CURSOR_KEY, maximum_event_id)
        return PassiveBrowserSyncResult(
            scanned_events=len(rows),
            imported_snapshots=len(latest_lists) + len(latest_details),
            created=result.created,
            updated=result.updated,
            skipped=result.skipped,
            cursor=maximum_event_id,
        )
