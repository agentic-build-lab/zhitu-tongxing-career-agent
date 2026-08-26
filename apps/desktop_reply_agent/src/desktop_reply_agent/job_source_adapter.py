from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from hashlib import sha256
from html import unescape
from html.parser import HTMLParser
import json
import re
from typing import Any, Protocol
from urllib.parse import urljoin, urlparse, urlunparse

from .browser_automation import (
    BrowserAutomationError,
    BrowserPermission,
    BrowserRuntime,
    BrowserSessionOptions,
    require_permission,
    validate_navigation_url,
)
from .job_listing_status import NEEDS_LIVE_VERIFICATION, evaluate_job_listing_status


@dataclass(frozen=True, slots=True)
class JobDiscoveryRequest:
    url: str
    adapter_id: str = "generic_job_page"
    headless: bool = True
    maximum_results: int = 50

    def validate(self) -> None:
        validate_navigation_url(self.url)
        BrowserSessionOptions(adapter_id=self.adapter_id).validate()
        if not 1 <= self.maximum_results <= 500:
            raise ValueError("单次采集岗位数量必须在1到500之间")


@dataclass(frozen=True, slots=True)
class BrowserJobListing:
    external_id: str
    source: str
    company_name: str
    job_title: str
    city: str = ""
    salary_text: str = ""
    detail_url: str = ""
    jd_text: str = ""
    published_at: str = ""
    employment_type: str = ""
    source_page_url: str = ""
    source_page_title: str = ""
    evidence_path: str = ""
    raw_metadata: dict[str, Any] = field(default_factory=dict)
    captured_at: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )
    company_url: str = ""
    recruiter_name: str = ""
    recruiter_activity_text: str = ""
    recruiter_activity_observed_at: str = ""
    recruiter_activity_source: str = ""
    listing_status: str = "unknown"
    listing_status_reason: str = ""
    listing_status_observed_at: str = ""
    listing_status_source: str = ""

    @property
    def completeness(self) -> int:
        values = (
            self.company_name,
            self.job_title,
            self.city,
            self.salary_text,
            self.detail_url,
            self.jd_text,
        )
        return round(sum(bool(value.strip()) for value in values) / len(values) * 100)


class JobSourceAdapter(Protocol):
    adapter_id: str
    display_name: str

    def discover(self, request: JobDiscoveryRequest) -> list[BrowserJobListing]: ...


class _StructuredDataParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._inside_json_ld = False
        self._script_depth = 0
        self._buffer: list[str] = []
        self.visible_text_parts: list[str] = []
        self.json_ld_blocks: list[str] = []
        self.links: list[tuple[str, str]] = []
        self._current_link = ""
        self._link_text: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = {name.casefold(): value or "" for name, value in attrs}
        if tag.casefold() == "script" and "ld+json" in values.get("type", "").casefold():
            self._inside_json_ld = True
            self._buffer = []
        if tag.casefold() == "script":
            self._script_depth += 1
        elif tag.casefold() == "a" and values.get("href"):
            self._current_link = values["href"]
            self._link_text = []

    def handle_data(self, data: str) -> None:
        if self._inside_json_ld:
            self._buffer.append(data)
        if self._script_depth == 0:
            self.visible_text_parts.append(data)
        if self._current_link:
            self._link_text.append(data)

    def handle_endtag(self, tag: str) -> None:
        normalized = tag.casefold()
        if normalized == "script" and self._inside_json_ld:
            self.json_ld_blocks.append("".join(self._buffer).strip())
            self._inside_json_ld = False
            self._buffer = []
        if normalized == "script" and self._script_depth:
            self._script_depth -= 1
        elif normalized == "a" and self._current_link:
            text = re.sub(r"\s+", " ", "".join(self._link_text)).strip()
            self.links.append((self._current_link, text))
            self._current_link = ""
            self._link_text = []

    @property
    def visible_text(self) -> str:
        return re.sub(r"\s+", " ", " ".join(self.visible_text_parts)).strip()


def _plain_text(value: Any) -> str:
    text = str(value or "")
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", unescape(text)).strip()


def _canonical_url(value: str, base_url: str) -> str:
    absolute = urljoin(base_url, value.strip()) if value else base_url
    parsed = urlparse(absolute)
    return urlunparse((parsed.scheme, parsed.netloc, parsed.path, "", parsed.query, ""))


def _organization_name(value: Any) -> str:
    if isinstance(value, dict):
        return _plain_text(value.get("name"))
    return _plain_text(value)


def _job_location(value: Any) -> str:
    values = value if isinstance(value, list) else [value]
    locations: list[str] = []
    for item in values:
        if not isinstance(item, dict):
            continue
        address = item.get("address", item)
        if not isinstance(address, dict):
            continue
        parts = [
            _plain_text(address.get(name))
            for name in ("addressRegion", "addressLocality", "streetAddress")
        ]
        location = " ".join(part for part in parts if part)
        if location and location not in locations:
            locations.append(location)
    return "；".join(locations)


def _salary_text(value: Any) -> str:
    if not isinstance(value, dict):
        return _plain_text(value)
    currency = _plain_text(value.get("currency"))
    unit = ""
    amount: Any = value.get("value", value)
    if isinstance(amount, dict):
        minimum = amount.get("minValue")
        maximum = amount.get("maxValue")
        exact = amount.get("value")
        unit = _plain_text(amount.get("unitText"))
        if minimum is not None or maximum is not None:
            amount_text = f"{minimum or '?'}-{maximum or '?'}"
        else:
            amount_text = _plain_text(exact)
    else:
        amount_text = _plain_text(amount)
    suffix = f" {currency}" if currency else ""
    if unit:
        suffix += f"/{unit}"
    return f"{amount_text}{suffix}".strip()


def _walk_json_nodes(value: Any) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    if isinstance(value, list):
        for item in value:
            result.extend(_walk_json_nodes(item))
        return result
    if not isinstance(value, dict):
        return result
    node_type = value.get("@type")
    types = node_type if isinstance(node_type, list) else [node_type]
    if any(str(item).casefold() == "jobposting" for item in types):
        result.append(value)
    for name in ("@graph", "itemListElement", "item", "mainEntity"):
        if name in value:
            result.extend(_walk_json_nodes(value[name]))
    return result


def extract_job_listings_from_html(
    html: str,
    base_url: str,
    source: str = "通用招聘网页",
    maximum_results: int = 50,
) -> list[BrowserJobListing]:
    parser = _StructuredDataParser()
    parser.feed(html)
    page_status = evaluate_job_listing_status(
        source=source,
        url=base_url,
        semantic_text=parser.visible_text,
        page_html=html,
    )
    listings: list[BrowserJobListing] = []
    seen: set[str] = set()
    for block in parser.json_ld_blocks:
        if not block:
            continue
        try:
            payload = json.loads(block)
        except json.JSONDecodeError:
            continue
        for node in _walk_json_nodes(payload):
            url = _canonical_url(_plain_text(node.get("url")), base_url)
            identifier = node.get("identifier")
            if isinstance(identifier, dict):
                identifier = identifier.get("value") or identifier.get("name")
            material = _plain_text(identifier) or url or (
                _plain_text(node.get("title")) + _organization_name(node.get("hiringOrganization"))
            )
            external_id = sha256(material.encode("utf-8")).hexdigest()[:20]
            dedupe_key = f"{source}:{external_id}"
            if dedupe_key in seen:
                continue
            seen.add(dedupe_key)
            node_metadata = {
                "valid_through": _plain_text(node.get("validThrough")),
                "industry": _plain_text(node.get("industry")),
            }
            node_status = (
                page_status
                if page_status.status != "unknown"
                else evaluate_job_listing_status(
                    source=source,
                    url=url,
                    page_html=html,
                    raw_metadata=node_metadata,
                )
            )
            listings.append(
                BrowserJobListing(
                    external_id=external_id,
                    source=source,
                    company_name=_organization_name(node.get("hiringOrganization")),
                    job_title=_plain_text(node.get("title")),
                    city=_job_location(node.get("jobLocation")),
                    salary_text=_salary_text(node.get("baseSalary")),
                    detail_url=url,
                    jd_text=_plain_text(node.get("description")),
                    published_at=_plain_text(node.get("datePosted")),
                    employment_type=_plain_text(node.get("employmentType")),
                    source_page_url=base_url,
                    raw_metadata=node_metadata,
                    listing_status=(
                        node_status.status
                        if node_status.status != "unknown"
                        else (
                            NEEDS_LIVE_VERIFICATION
                        )
                    ),
                    listing_status_reason=(
                        node_status.reason
                        if node_status.status != "unknown"
                        else "已取得结构化岗位正文，但仍需核验当前详情页状态"
                    ),
                    listing_status_observed_at=datetime.now(timezone.utc).isoformat(),
                    listing_status_source=(
                        node_status.evidence_kind
                        if node_status.status != "unknown"
                        else "schema_org_job_posting"
                    ),
                )
            )
            if len(listings) >= maximum_results:
                return listings

    if listings:
        return listings

    if page_status.terminal:
        # Expired detail pages often retain recommendation links. Never turn those
        # unrelated links into replacements for the expired main position.
        return []

    # Conservative fallback: collect job-like links as incomplete leads. The detail page
    # must be opened and analyzed before an application can be prepared.
    for href, text in parser.links:
        absolute = _canonical_url(href, base_url)
        marker = (urlparse(absolute).path + " " + text).casefold()
        if not text or not any(term in marker for term in ("job", "jobs", "position", "职位", "岗位")):
            continue
        external_id = sha256(absolute.encode("utf-8")).hexdigest()[:20]
        if external_id in seen:
            continue
        seen.add(external_id)
        listings.append(
            BrowserJobListing(
                external_id=external_id,
                source=source,
                company_name="",
                job_title=text,
                detail_url=absolute,
                source_page_url=base_url,
                listing_status=NEEDS_LIVE_VERIFICATION,
                listing_status_reason="列表链接尚未打开详情页核验",
                listing_status_observed_at=datetime.now(timezone.utc).isoformat(),
                listing_status_source="job_like_link",
            )
        )
        if len(listings) >= maximum_results:
            break
    return listings


class GenericStructuredJobAdapter:
    adapter_id = "generic_job_page"
    display_name = "通用结构化招聘网页"

    def __init__(self, runtime: BrowserRuntime | None = None) -> None:
        self.runtime = runtime or BrowserRuntime()

    def discover(self, request: JobDiscoveryRequest) -> list[BrowserJobListing]:
        request.validate()
        options = BrowserSessionOptions(
            adapter_id=request.adapter_id,
            headless=request.headless,
            permission=BrowserPermission.READ_ONLY,
        )
        require_permission(options.permission, BrowserPermission.READ_ONLY)
        target = validate_navigation_url(request.url)
        target_host = (urlparse(target).hostname or "").casefold()
        if target_host in {"zhipin.com", "www.zhipin.com", "m.zhipin.com"}:
            raise BrowserAutomationError(
                "通用结构化岗位适配器禁止访问BOSS；必须经过统一平台安全门"
            )
        with self.runtime.open_context(options) as context:
            page = context.new_page()
            page.goto(target, wait_until="domcontentloaded", timeout=45_000)
            html = page.content()
            page_url = page.url
            title = page.title()
            evidence_path = self.runtime.save_html_evidence("job_page", page_url, html)
            results = extract_job_listings_from_html(
                html,
                page_url,
                source=self.display_name,
                maximum_results=request.maximum_results,
            )
            return [
                BrowserJobListing(
                    external_id=item.external_id,
                    source=item.source,
                    company_name=item.company_name,
                    job_title=item.job_title,
                    company_url=item.company_url,
                    city=item.city,
                    salary_text=item.salary_text,
                    detail_url=item.detail_url,
                    jd_text=item.jd_text,
                    published_at=item.published_at,
                    employment_type=item.employment_type,
                    source_page_url=page_url,
                    source_page_title=title,
                    evidence_path=str(evidence_path),
                    raw_metadata=item.raw_metadata,
                    captured_at=item.captured_at,
                )
                for item in results
            ]
