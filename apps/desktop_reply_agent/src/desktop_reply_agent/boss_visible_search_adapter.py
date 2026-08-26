"""BOSS search discovery through one ordinary visible project Chrome window."""

from __future__ import annotations

from contextlib import AbstractContextManager
from datetime import datetime, timezone
import re
import time
from typing import Callable, Protocol
from urllib.parse import parse_qs, urlparse

from .boss_desktop_execution import (
    BossDesktopBindingMismatch,
    BossDesktopExecutionRunner,
    DesktopElement,
    DesktopSnapshot,
    PywinautoBossDesktopBackend,
    _normalized_text,
)
from .boss_job_adapter import BossJobAdapter
from .browser_automation import BrowserRuntime, validate_navigation_url
from .job_listing_status import NEEDS_LIVE_VERIFICATION
from .job_source_adapter import BrowserJobListing, JobDiscoveryRequest


_PRIVATE_DIGITS = str.maketrans(
    {chr(0xE031 + index): str(index) for index in range(10)}
)
_SALARY_PATTERN = re.compile(
    r"(?:\d+(?:\.\d+)?-\d+(?:\.\d+)?K(?:·\d+薪)?|"
    r"\d+(?:\.\d+)?-\d+(?:\.\d+)?元/天)"
)


class _VisibleSearchBackend(Protocol):
    def wait_for_snapshot(self, timeout_seconds: float = 30.0) -> DesktopSnapshot: ...

    def snapshot(self) -> DesktopSnapshot: ...

    def click(self, snapshot: DesktopSnapshot, element: DesktopElement) -> None: ...

    def accessible_text(self, snapshot: DesktopSnapshot) -> tuple[str, ...]: ...

    def current_url(self, snapshot: DesktopSnapshot) -> str: ...

    def hyperlink_value(
        self,
        snapshot: DesktopSnapshot,
        element: DesktopElement,
    ) -> str: ...


def decode_boss_private_digits(value: str) -> str:
    """Decode only BOSS salary digits exposed as private-use UIA glyphs."""

    return value.translate(_PRIVATE_DIGITS)


def _inside(container: DesktopElement, element: DesktopElement) -> bool:
    return bool(
        element.left >= container.left
        and element.right <= container.right
        and element.top >= container.top
        and element.bottom <= container.bottom
    )


def _salary_text(card_name: str) -> str:
    match = _SALARY_PATTERN.search(decode_boss_private_digits(card_name))
    return match.group(0) if match is not None else ""


def _city_text(card_name: str, company_name: str) -> str:
    decoded = decode_boss_private_digits(card_name)
    marker = decoded.rfind(company_name)
    if marker < 0:
        return ""
    tail = decoded[marker + len(company_name) :].strip()
    match = re.match(r"(?P<city>[\u3400-\u9fff]{2,12})(?:·|$)", tail)
    return match.group("city") if match is not None else ""


def _title_matches_query(job_title: str, search_url: str) -> bool:
    query = parse_qs(urlparse(search_url).query).get("query", [""])[0].strip()
    if not query:
        return True
    normalized_title = job_title.casefold().replace(" ", "")
    normalized_query = query.casefold().replace(" ", "")
    ignored_prefixes = (
        "远程办公",
        "居家办公",
        "线上办公",
        "线上兼职",
        "在线办公",
        "在线兼职",
        "在家办公",
        "远程",
        "居家",
        "线上",
        "在线",
    )
    for prefix in ignored_prefixes:
        if normalized_query.startswith(prefix):
            normalized_query = normalized_query[len(prefix) :]
    if normalized_query and normalized_query in normalized_title:
        return True
    ascii_terms = [
        term.casefold()
        for term in re.findall(r"[a-zA-Z][a-zA-Z0-9+#.]{1,30}", query)
    ]
    return any(term in job_title.casefold() for term in ascii_terms)


def _remote_requirement_matches(card_text: str, search_url: str) -> bool:
    query = parse_qs(urlparse(search_url).query).get("query", [""])[0].strip()
    remote_markers = (
        "远程",
        "居家",
        "线上办公",
        "线上兼职",
        "在线办公",
        "在线兼职",
        "在家办公",
    )
    if not any(marker in query for marker in remote_markers):
        return True
    decoded = decode_boss_private_digits(card_text)
    return any(marker in decoded for marker in remote_markers)


def _search_shell_visible(values: tuple[str, ...]) -> bool:
    combined = _normalized_text(" ".join(values))
    markers = (
        "搜索职位、公司",
        "职位类型",
        "求职类型",
        "薪资待遇",
        "工作经验",
        "学历要求",
        "公司行业",
        "公司规模",
    )
    return sum(_normalized_text(marker) in combined for marker in markers) >= 4


class BossVisibleSearchAdapter:
    """Read a bounded search result without Playwright, CDP, typing, or sends."""

    adapter_id = BossJobAdapter.adapter_id
    display_name = BossJobAdapter.display_name

    def __init__(
        self,
        runtime: BrowserRuntime | None = None,
        *,
        backend_factory: Callable[[], _VisibleSearchBackend] = (
            PywinautoBossDesktopBackend
        ),
        session_factory: Callable[[str], AbstractContextManager[object]] | None = None,
        sleep: Callable[[float], None] = time.sleep,
        semantic_wait_seconds: float = 45.0,
    ) -> None:
        self.runtime = runtime or BrowserRuntime()
        self.backend_factory = backend_factory
        self.session_factory = session_factory or (
            lambda url: self.runtime.open_visible_session(self.adapter_id, url)
        )
        self.sleep = sleep
        self.semantic_wait_seconds = max(1.0, semantic_wait_seconds)

    @staticmethod
    def _validate_destination(current_url: str, target: str) -> None:
        current = urlparse(current_url)
        requested = urlparse(target)
        if (
            current.scheme != "https"
            or current.hostname not in {
                "zhipin.com",
                "www.zhipin.com",
                "m.zhipin.com",
            }
            or current.path.casefold() != "/web/geek/jobs"
        ):
            raise BossDesktopBindingMismatch(
                "BOSS visible search opened a different destination; stopped without retry"
            )
        current_query = parse_qs(current.query)
        requested_query = parse_qs(requested.query)
        for key in ("query", "city"):
            expected = requested_query.get(key, [""])[0].strip()
            observed = current_query.get(key, [""])[0].strip()
            if expected and observed != expected:
                raise BossDesktopBindingMismatch(
                    f"BOSS visible search {key} did not match the requested value"
                )

    @staticmethod
    def _destination_matches(current_url: str, target: str) -> bool:
        try:
            BossVisibleSearchAdapter._validate_destination(current_url, target)
        except BossDesktopBindingMismatch:
            return False
        return True

    @staticmethod
    def _job_cards(snapshot: DesktopSnapshot) -> list[DesktopElement]:
        cards: list[DesktopElement] = []
        for element in snapshot.elements:
            if (
                not element.enabled
                or element.control_type.casefold() != "listitem"
                or element.width < 320
                or not 120 <= element.height <= 340
                or element.left > snapshot.left + int(snapshot.width * 0.45)
            ):
                continue
            links = [
                child
                for child in snapshot.elements
                if child.enabled
                and child.control_type.casefold() == "hyperlink"
                and _inside(element, child)
            ]
            if len(links) < 2:
                continue
            upper = [
                child
                for child in links
                if child.center.y <= element.top + int(element.height * 0.45)
            ]
            lower = [
                child
                for child in links
                if child.center.y >= element.top + int(element.height * 0.58)
            ]
            if upper and lower:
                cards.append(element)
        return sorted(cards, key=lambda item: (item.top, item.left))

    def _listing_from_card(
        self,
        backend: _VisibleSearchBackend,
        snapshot: DesktopSnapshot,
        card: DesktopElement,
        *,
        target: str,
        evidence_path: str,
    ) -> BrowserJobListing | None:
        links = [
            child
            for child in snapshot.elements
            if child.enabled
            and child.control_type.casefold() == "hyperlink"
            and child.name.strip()
            and _inside(card, child)
        ]
        title_links = [
            child
            for child in links
            if child.center.y <= card.top + int(card.height * 0.45)
        ]
        company_links = [
            child
            for child in links
            if child.center.y >= card.top + int(card.height * 0.58)
        ]
        if not title_links or not company_links:
            return None
        title_link = min(title_links, key=lambda item: (item.top, item.left))
        company_link = max(company_links, key=lambda item: (item.top, item.left))
        job_title = " ".join(title_link.name.split())
        company_name = " ".join(company_link.name.split())
        detail_url = backend.hyperlink_value(snapshot, title_link)
        try:
            external_id = BossJobAdapter.detail_external_id(detail_url)
        except ValueError:
            return None
        salary = _salary_text(card.name)
        city = _city_text(card.name, company_name)
        card_text = decode_boss_private_digits(card.name)
        employment_type = ""
        if "实习" in job_title or "实习" in card_text:
            employment_type = "实习"
        elif any(
            marker in f"{job_title} {card_text}"
            for marker in ("兼职", "项目制", "日结", "完工结", "一单一结")
        ):
            employment_type = "兼职"
        elif "全职" in card_text:
            employment_type = "全职"
        return BrowserJobListing(
            external_id=external_id,
            source=self.display_name,
            company_name=company_name,
            job_title=job_title,
            city=city,
            salary_text=salary,
            detail_url=detail_url,
            employment_type=employment_type,
            source_page_url=target,
            source_page_title=snapshot.window_title,
            evidence_path=evidence_path,
            captured_at=datetime.now(timezone.utc).isoformat(),
            listing_status=NEEDS_LIVE_VERIFICATION,
            listing_status_reason="visible search card captured; exact JD not opened yet",
            listing_status_observed_at=datetime.now(timezone.utc).isoformat(),
            listing_status_source="boss_visible_search_card",
            raw_metadata={
                "visible_search_card": True,
                "decoded_salary_glyphs": bool(salary),
                "card_text": card_text[:2000],
            },
        )

    def discover(self, request: JobDiscoveryRequest) -> list[BrowserJobListing]:
        request.validate()
        if request.headless:
            raise BossDesktopBindingMismatch(
                "BOSS visible search requires the ordinary project Chrome window"
            )
        target = validate_navigation_url(request.url)
        parsed = urlparse(target)
        if (
            parsed.scheme != "https"
            or parsed.hostname != "www.zhipin.com"
            or parsed.path.casefold() != "/web/geek/jobs"
        ):
            raise ValueError("BOSS visible search requires an official search URL")

        backend = self.backend_factory()
        with self.session_factory(target):
            self.sleep(3.0)
            snapshot = backend.wait_for_snapshot()
            BossDesktopExecutionRunner._raise_for_security(snapshot)
            popup_closers = [
                element
                for element in snapshot.elements
                if element.enabled
                and element.control_type.casefold() == "button"
                and _normalized_text(element.name) == _normalized_text("关闭")
                and snapshot.top + 100 <= element.top <= snapshot.top + 260
                and element.left >= snapshot.left + int(snapshot.width * 0.7)
            ]
            if len(popup_closers) == 1:
                backend.click(snapshot, popup_closers[0])
                self.sleep(0.5)
                snapshot = backend.snapshot()
                BossDesktopExecutionRunner._raise_for_security(snapshot)
            deadline = time.monotonic() + self.semantic_wait_seconds
            observed_counts: list[int] = []
            current_url = ""
            while True:
                BossDesktopExecutionRunner._raise_for_security(snapshot)
                observed_counts.append(len(snapshot.elements))
                try:
                    current_url = backend.current_url(snapshot)
                except Exception:
                    current_url = ""
                # A valid result page with only a few cards may expose far
                # fewer than 90 UIA elements. Conversely, a stale document can
                # expose hundreds. Bind readiness to the requested address and
                # a real job-card structure instead of a global node count.
                if (
                    self._destination_matches(current_url, target)
                    and self._job_cards(snapshot)
                ):
                    break
                if time.monotonic() >= deadline:
                    if self._destination_matches(current_url, target):
                        visible_text = backend.accessible_text(snapshot)
                        combined_visible = " ".join(visible_text)
                        if (
                            _search_shell_visible(visible_text)
                            and not _remote_requirement_matches(
                                combined_visible,
                                target,
                            )
                        ):
                            # BOSS can ignore the remote phrase and return a
                            # stable ordinary-results shell.  That is a valid
                            # empty result for the remote-only lane, not a page
                            # failure.  Keep the evidence and advance to the
                            # next query without reload or card guessing.
                            self.runtime.save_text_evidence(
                                "boss_visible_search_no_eligible_remote",
                                current_url,
                                "\n".join(visible_text),
                            )
                            return []
                    raise BossDesktopBindingMismatch(
                        "BOSS search did not expose a bound job card within the "
                        "semantic wait; no reload was attempted; "
                        f"current_url={current_url[:500]}; "
                        f"element_counts={observed_counts[-8:]}"
                    )
                self.sleep(1.0)
                snapshot = backend.snapshot()

            self._validate_destination(current_url, target)
            visible_text = backend.accessible_text(snapshot)
            evidence = self.runtime.save_text_evidence(
                "boss_visible_search",
                current_url,
                "\n".join(visible_text),
            )
            listings: list[BrowserJobListing] = []
            seen: set[str] = set()
            cards = self._job_cards(snapshot)
            resolved_count = 0
            title_match_count = 0
            remote_match_count = 0
            for card in cards:
                listing = self._listing_from_card(
                    backend,
                    snapshot,
                    card,
                    target=current_url,
                    evidence_path=str(evidence),
                )
                if listing is None:
                    continue
                resolved_count += 1
                if listing.external_id in seen:
                    continue
                title_matches = _title_matches_query(listing.job_title, target)
                remote_matches = _remote_requirement_matches(
                    str(listing.raw_metadata.get("card_text", "")),
                    target,
                )
                if title_matches:
                    title_match_count += 1
                if remote_matches:
                    remote_match_count += 1
                if not title_matches or not remote_matches:
                    continue
                seen.add(listing.external_id)
                listings.append(listing)
                if len(listings) >= request.maximum_results:
                    break
            if not listings:
                if resolved_count and (
                    title_match_count == 0 or remote_match_count == 0
                ):
                    return []
                raise BossDesktopBindingMismatch(
                    "BOSS visible search page was bound but no eligible exact "
                    "card remained after URL, title and remote checks; "
                    f"cards={len(cards)};resolved={resolved_count};"
                    f"title_matches={title_match_count};"
                    f"remote_matches={remote_match_count}"
                )
            return listings
