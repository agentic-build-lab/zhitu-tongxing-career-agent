from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone
from difflib import SequenceMatcher
from hashlib import sha256
import re
from urllib.parse import parse_qs, quote_plus, urljoin, urlparse

from .browser_automation import (
    BrowserAutomationError,
    BrowserPermission,
    BrowserRuntime,
    BrowserSessionOptions,
    require_permission,
    validate_navigation_url,
)
from .job_source_adapter import (
    BrowserJobListing,
    JobDiscoveryRequest,
    extract_job_listings_from_html,
)
from .job_listing_status import (
    ACTIVE_PUBLIC,
    NEEDS_LIVE_VERIFICATION,
    evaluate_job_listing_status,
)
from .recruiter_activity import extract_recruiter_activity_text


class BossVerificationRequired(BrowserAutomationError):
    def __init__(self, message: str, *, verification_url: str = "") -> None:
        super().__init__(message)
        self.verification_url = verification_url.strip()


class BossPageUnstable(BossVerificationRequired):
    """The page is reloading or replaced and must not be automated further."""


class BossLoginRequired(BrowserAutomationError):
    pass


class BossJobAdapter:
    adapter_id = "boss_jobs"
    display_name = "BOSS直聘"
    MAX_SCROLL_ROUNDS = 12
    NO_PROGRESS_ROUNDS = 2
    SCROLL_WAIT_MILLISECONDS = 1_000
    DOCUMENT_STABILITY_WINDOW_MILLISECONDS = 9_000
    DOCUMENT_STABILITY_TIMEOUT_MILLISECONDS = 18_000
    DOCUMENT_STABILITY_POLL_MILLISECONDS = 250
    MAX_DOCUMENT_REPLACEMENTS_DURING_STABILITY = 2
    MAX_DOCUMENT_NAVIGATION_TRANSITIONS_DURING_STABILITY = 5
    REPLACEMENT_MINIMUM_SCORE = 70
    REPLACEMENT_UNIQUENESS_MARGIN = 8
    REPLACEMENT_DIRECTION_TERMS = (
        "ai",
        "llm",
        "大模型",
        "智能体",
        "agent",
        "测试",
        "测开",
        "质量",
        "自动化",
        "python",
        "playwright",
        "pytest",
        "mcp",
        "prompt",
        "研发效能",
        "根因分析",
        "脚本自愈",
    )

    CARD_SELECTORS = (
        ".job-card-wrapper",
        ".job-list-box .job-card-box",
        ".job-list-box > li",
        ".sub-ul-box > li",
        ".company-job-item",
        "[class*='job-card']",
    )
    TITLE_SELECTORS = (
        ".job-name",
        "[class*='job-name']",
        ".job-info .sub-li-top .name",
        ".job-info-top .name",
        "h3",
        "h4",
    )
    COMPANY_SELECTORS = (
        ".company-name",
        "[class*='company-name']",
        ".user-info .name",
    )
    RECRUITER_SELECTORS = (
        ".boss-info-attr .name",
        ".job-boss-info .name",
        ".boss-name",
        "[class*='recruiter-name']",
        "[class*='boss-info'] [class*='name']",
    )
    RECRUITER_ACTIVITY_SELECTORS = (
        ".boss-info-attr [class*='active']",
        ".job-boss-info [class*='active']",
        "[class*='recruiter'] [class*='active']",
        "[class*='boss-info'] [class*='active']",
        "[class*='active-time']",
    )
    SALARY_SELECTORS = (".salary", "[class*='salary']")
    CITY_SELECTORS = (
        ".job-area",
        "[class*='job-area']",
        ".sub-li-bottom-commany-place .name",
        ".sub-li-bottom-company-place .name",
    )
    LINK_SELECTORS = (
        "a[href*='/job_detail/']",
        "a.job-info[href*='/job_detail/']",
        "a.job-card-left",
        "a[href*='/job/']",
    )
    TAG_SELECTORS = (
        ".tag-list li",
        ".job-info .tag-list li",
        "[class*='tag-list'] li",
        ".job-info .job-text span",
    )
    DETAIL_TEXT_SELECTORS = (
        ".job-detail-box .job-sec-text",
        ".job-detail-section .job-sec-text",
        ".job-sec-text",
        "[class*='job-detail'] [class*='text']",
    )

    def __init__(self, runtime: BrowserRuntime | None = None) -> None:
        self.runtime = runtime or BrowserRuntime()

    @staticmethod
    def _new_task_page(context):  # type: ignore[no-untyped-def]
        """Never reuse a restored tab whose lifecycle is controlled by Chrome."""

        return context.new_page()

    @staticmethod
    def build_entry_url(city_code: str = "100010000") -> str:
        """Return a usable BOSS job-list entry page without requiring a keyword."""

        normalized_city = re.sub(r"\D", "", city_code) or "100010000"
        return (
            "https://www.zhipin.com/web/geek/jobs?"
            f"city={normalized_city}"
        )

    @staticmethod
    def build_search_url(keyword: str, city_code: str = "100010000") -> str:
        normalized_keyword = keyword.strip()
        if not normalized_keyword:
            raise ValueError("BOSS岗位搜索关键词不能为空")
        normalized_city = re.sub(r"\D", "", city_code) or "100010000"
        return (
            "https://www.zhipin.com/web/geek/jobs?"
            f"query={quote_plus(normalized_keyword)}&city={normalized_city}"
        )

    @staticmethod
    def detail_external_id(url: str) -> str:
        parsed = urlparse(validate_navigation_url(url))
        # Chrome may canonicalize the official desktop host to the bare
        # zhipin.com origin after navigation. Treat all three official forms
        # as the same BOSS detail destination while still rejecting every
        # unrelated host.
        if parsed.hostname not in {"zhipin.com", "www.zhipin.com", "m.zhipin.com"}:
            raise ValueError("BOSS detail verification only allows zhipin.com")
        for pattern in (
            r"/job_detail/([^/?#]+?)(?:\.html)?$",
            r"/weijd-job/([^/?#]+)$",
        ):
            match = re.search(pattern, parsed.path, flags=re.IGNORECASE)
            if match:
                external_id = match.group(1).removesuffix(".html")
                if re.fullmatch(r"[A-Za-z0-9_-]+", external_id):
                    return external_id
        raise ValueError("BOSS URL is not a supported exact job-detail URL")

    @classmethod
    def canonical_detail_url(cls, url: str, *, expected_external_id: str = "") -> str:
        external_id = cls.detail_external_id(url)
        expected = expected_external_id.strip()
        if expected and external_id != expected:
            raise ValueError("BOSS detail URL does not match the expected job identity")
        return f"https://www.zhipin.com/job_detail/{external_id}.html"

    @classmethod
    def _validate_exact_detail_destination(
        cls,
        final_url: str,
        *,
        expected_external_id: str,
    ) -> None:
        try:
            final_external_id = cls.detail_external_id(final_url)
        except ValueError as exc:
            raise BrowserAutomationError(
                "BOSS exact job-detail page redirected elsewhere; stopped without retry"
            ) from exc
        if final_external_id != expected_external_id:
            raise BrowserAutomationError(
                "BOSS exact job-detail identity changed; stopped without retry"
            )

    @staticmethod
    def _identity_text(value: str) -> str:
        return re.sub(r"[^0-9a-z\u4e00-\u9fff]+", "", value.casefold())

    @classmethod
    def _company_identity_aliases(cls, company_name: str) -> tuple[str, ...]:
        """Return conservative aliases used only as one part of job identity."""

        normalized = cls._identity_text(company_name)
        aliases = {normalized} if normalized else set()
        shortened = normalized
        for suffix in (
            "股份有限公司",
            "有限责任公司",
            "有限公司",
            "股份公司",
            "公司",
        ):
            if shortened.endswith(suffix):
                shortened = shortened[: -len(suffix)]
                aliases.add(shortened)
                break
        for prefix in ("北京市", "北京", "上海市", "上海", "深圳市", "深圳"):
            if shortened.startswith(prefix) and len(shortened) - len(prefix) >= 3:
                aliases.add(shortened[len(prefix) :])
        for value in tuple(aliases):
            if value.endswith("科技") and len(value) > len("科技") + 2:
                aliases.add(value[: -len("科技")])
        return tuple(sorted((value for value in aliases if len(value) >= 3), key=len, reverse=True))

    @classmethod
    def _jd_identity_anchors(cls, jd_text: str) -> tuple[str, ...]:
        normalized = cls._identity_text(jd_text)
        if not normalized:
            return ()
        if len(normalized) <= 24:
            return (normalized,)
        anchors: list[str] = []
        for part in re.split(r"[\r\n。；;]+", jd_text):
            value = cls._identity_text(part)
            if len(value) >= 12 and value not in anchors:
                anchors.append(value[:36])
        if len(anchors) < 3:
            anchors.extend(
                normalized[index : index + 24]
                for index in range(0, max(1, len(normalized) - 23), 32)
                if len(normalized[index : index + 24]) >= 16
            )
        return tuple(dict.fromkeys(anchors[:12]))

    @classmethod
    def _card_identity_matches(
        cls,
        expected: BrowserJobListing,
        candidate: BrowserJobListing,
    ) -> bool:
        expected_title = cls._identity_text(expected.job_title)
        candidate_title = cls._identity_text(candidate.job_title)
        if not expected_title or expected_title != candidate_title:
            return False
        candidate_company = cls._identity_text(candidate.company_name)
        company_matches = any(
            alias in candidate_company or candidate_company in alias
            for alias in cls._company_identity_aliases(expected.company_name)
            if candidate_company
        )
        if not company_matches:
            return False
        expected_salary = cls._identity_text(expected.salary_text)
        candidate_salary = cls._identity_text(candidate.salary_text)
        if expected_salary and expected_salary != candidate_salary:
            return False
        expected_city = cls._identity_text(expected.city)
        candidate_city = cls._identity_text(candidate.city)
        if expected_city and candidate_city and expected_city not in candidate_city:
            return False
        return bool(candidate.detail_url)

    @classmethod
    def _direction_terms(cls, *values: str) -> frozenset[str]:
        normalized = cls._identity_text("\n".join(values))
        return frozenset(
            term
            for term in cls.REPLACEMENT_DIRECTION_TERMS
            if cls._identity_text(term) in normalized
        )

    @classmethod
    def _title_similarity(cls, first: str, second: str) -> float:
        left = cls._identity_text(first)
        right = cls._identity_text(second)
        if not left or not right:
            return 0.0
        if left in right or right in left:
            return 1.0
        return SequenceMatcher(None, left, right).ratio()

    @staticmethod
    def _salary_range_k(value: str) -> tuple[float, float] | None:
        normalized = value.replace(",", "").casefold()
        match = re.search(
            r"(?P<low>\d+(?:\.\d+)?)\s*[-~到至]\s*"
            r"(?P<high>\d+(?:\.\d+)?)\s*(?P<unit>k|千|万)",
            normalized,
        )
        if match is None:
            return None
        low = float(match.group("low"))
        high = float(match.group("high"))
        if match.group("unit") == "万":
            low *= 10
            high *= 10
        if low <= 0 or high < low:
            return None
        return low, high

    @classmethod
    def _salary_is_compatible(cls, first: str, second: str) -> bool:
        left = cls._salary_range_k(first)
        right = cls._salary_range_k(second)
        if left is None or right is None:
            return False
        overlap = max(0.0, min(left[1], right[1]) - max(left[0], right[0]))
        narrower_width = max(1.0, min(left[1] - left[0], right[1] - right[0]))
        return overlap > 0 and overlap / narrower_width >= 0.35

    @classmethod
    def _replacement_card_score(
        cls,
        expected: BrowserJobListing,
        candidate: BrowserJobListing,
    ) -> int:
        if not candidate.detail_url:
            return 0
        candidate_company = cls._identity_text(candidate.company_name)
        if not candidate_company or not any(
            alias in candidate_company or candidate_company in alias
            for alias in cls._company_identity_aliases(expected.company_name)
        ):
            return 0
        title_similarity = cls._title_similarity(
            expected.job_title,
            candidate.job_title,
        )
        expected_terms = cls._direction_terms(expected.job_title, expected.jd_text)
        candidate_terms = cls._direction_terms(
            candidate.job_title,
            str(candidate.raw_metadata.get("card_text", "")),
            " ".join(str(value) for value in candidate.raw_metadata.get("tags", [])),
        )
        shared_terms = expected_terms & candidate_terms
        if title_similarity < 0.55 or len(shared_terms) < 2:
            return 0
        if not cls._salary_is_compatible(
            expected.salary_text,
            candidate.salary_text,
        ):
            return 0
        expected_city = cls._identity_text(expected.city)
        candidate_city = cls._identity_text(candidate.city)
        if expected_city and candidate_city and expected_city not in candidate_city:
            return 0
        return min(
            100,
            round(title_similarity * 60) + 20 + min(20, len(shared_terms) * 5),
        )

    @classmethod
    def _select_unique_replacement_card(
        cls,
        expected: BrowserJobListing,
        candidates: list[BrowserJobListing],
    ) -> BrowserJobListing | None:
        ranked = sorted(
            (
                (cls._replacement_card_score(expected, candidate), candidate)
                for candidate in candidates
            ),
            key=lambda item: item[0],
            reverse=True,
        )
        ranked = [item for item in ranked if item[0] >= cls.REPLACEMENT_MINIMUM_SCORE]
        if not ranked:
            return None
        if (
            len(ranked) > 1
            and ranked[0][0] - ranked[1][0] < cls.REPLACEMENT_UNIQUENESS_MARGIN
        ):
            return None
        return ranked[0][1]

    @classmethod
    def _replacement_detail_matches(
        cls,
        expected: BrowserJobListing,
        candidate: BrowserJobListing,
        *,
        page_title: str,
        visible_text: str,
        jd_text: str,
    ) -> bool:
        visible_identity = cls._identity_text("\n".join((page_title, visible_text)))
        if not any(
            alias in visible_identity
            for alias in cls._company_identity_aliases(expected.company_name)
        ):
            return False
        if cls._title_similarity(expected.job_title, candidate.job_title) < 0.55:
            return False
        candidate_title = cls._identity_text(candidate.job_title)
        if (
            candidate_title not in visible_identity
            and cls._title_similarity(candidate.job_title, page_title) < 0.55
        ):
            return False
        if not cls._salary_is_compatible(
            expected.salary_text,
            candidate.salary_text,
        ):
            return False
        expected_terms = cls._direction_terms(expected.job_title, expected.jd_text)
        actual_terms = cls._direction_terms(candidate.job_title, jd_text, visible_text)
        return len(expected_terms & actual_terms) >= 3

    @classmethod
    def _detail_identity_matches(
        cls,
        listing: BrowserJobListing,
        *,
        page_title: str,
        visible_text: str,
        jd_text: str,
    ) -> bool:
        visible_identity = cls._identity_text(
            "\n".join((page_title, visible_text, jd_text))
        )
        expected_title = cls._identity_text(listing.job_title)
        if not expected_title or expected_title not in visible_identity:
            return False
        if not any(
            alias in visible_identity
            for alias in cls._company_identity_aliases(listing.company_name)
        ):
            return False
        expected_salary = cls._identity_text(listing.salary_text)
        if expected_salary and expected_salary not in visible_identity:
            return False
        anchors = cls._jd_identity_anchors(listing.jd_text)
        if not anchors:
            return False
        matched_anchors = sum(anchor in visible_identity for anchor in anchors)
        required_anchors = 1 if len(anchors) == 1 else min(3, len(anchors))
        return matched_anchors >= required_anchors

    @classmethod
    def _matching_redirect_job_url(
        cls,
        page,
        listing: BrowserJobListing,
    ) -> str:
        """Find one uniquely matching visible card without searching or retrying."""

        cards = cls._first_nonempty_locator(page, cls.CARD_SELECTORS)
        candidates = cls._parse_cards(
            cards,
            page.url,
            page.title(),
            "",
            50,
        )
        matches = [
            candidate
            for candidate in candidates
            if cls._card_identity_matches(listing, candidate)
        ]
        urls = tuple(dict.fromkeys(candidate.detail_url for candidate in matches))
        return urls[0] if len(urls) == 1 else ""

    @classmethod
    def _compatible_replacement_from_current_search_page(
        cls,
        page,
        listing: BrowserJobListing,
        requested_url: str,
    ) -> BrowserJobListing | None:
        """Select once from an already-rendered relevant search page.

        BOSS may replace a stale detail URL with its search route and then only
        rotate an internal query marker.  Reusing the visible card snapshot
        avoids a second navigation while preserving the same strict replacement
        contract.
        """

        if not cls._redirected_search_page_is_relevant(page, requested_url):
            return None
        cls._ensure_available(page)
        cls._ensure_security_marker_resolved(page)
        cards = cls._first_nonempty_locator(page, cls.CARD_SELECTORS)
        candidates = cls._parse_cards(
            cards,
            page.url,
            page.title(),
            "",
            50,
        )
        return cls._select_unique_replacement_card(listing, candidates)

    def _find_compatible_replacement_once(
        self,
        page,
        listing: BrowserJobListing,
    ) -> BrowserJobListing | None:
        """Run one bounded title search and select one auditable close replacement."""

        search_url = self.build_search_url(listing.job_title)
        page.goto(search_url, wait_until="domcontentloaded", timeout=45_000)
        try:
            document_token = self._wait_for_stable_document(page)
        except BossPageUnstable:
            replacement = self._compatible_replacement_from_current_search_page(
                page,
                listing,
                search_url,
            )
            if replacement is None:
                raise
            return replacement
        if self._is_search_home_redirect(page.url, search_url):
            self._search_from_homepage_once(page, search_url, document_token)
            document_token = self._wait_for_stable_document(page)
        self._wait_for_search_state(page, search_url)
        self._ensure_same_document(page, document_token)
        cards = self._first_nonempty_locator(page, self.CARD_SELECTORS)
        candidates = self._parse_cards(
            cards,
            page.url,
            page.title(),
            "",
            50,
        )
        return self._select_unique_replacement_card(listing, candidates)

    @classmethod
    def _listings_match_requested_query(
        cls,
        listings: list[BrowserJobListing],
        requested_url: str,
    ) -> bool:
        query = parse_qs(urlparse(requested_url).query).get("query", [""])[0]
        normalized_query = cls._identity_text(query)
        if not normalized_query:
            return bool(listings)
        query_terms = tuple(
            dict.fromkeys(
                value
                for value in (
                    normalized_query,
                    *(cls._identity_text(part) for part in re.split(r"\s+", query)),
                )
                if len(value) >= 2
            )
        )
        return any(
            any(term in cls._identity_text(listing.job_title) for term in query_terms)
            for listing in listings
        )

    @classmethod
    def _redirected_search_page_is_relevant(
        cls,
        page,
        requested_url: str,
    ) -> bool:
        final = urlparse(page.url)
        if final.hostname not in {"www.zhipin.com", "m.zhipin.com"}:
            return False
        cards = cls._first_nonempty_locator(page, cls.CARD_SELECTORS)
        listings = cls._parse_cards(
            cards,
            page.url,
            page.title(),
            "",
            50,
        )
        return cls._listings_match_requested_query(listings, requested_url)

    def verify_job_detail(
        self,
        listing: BrowserJobListing,
        *,
        headless: bool = True,
    ) -> BrowserJobListing:
        """Verify one campaign-bound BOSS detail URL without running a search."""
        expected_external_id = listing.external_id.strip()
        target = self.canonical_detail_url(
            listing.detail_url,
            expected_external_id=expected_external_id,
        )
        options = BrowserSessionOptions(
            adapter_id=self.adapter_id,
            headless=headless,
            permission=BrowserPermission.READ_ONLY,
        )
        require_permission(options.permission, BrowserPermission.READ_ONLY)
        with self.runtime.open_context(options) as context:
            page = self._new_task_page(context)
            resolved_listing = listing
            initial_detail_instability_recovered = False
            try:
                page.goto(target, wait_until="domcontentloaded", timeout=45_000)
                document_token = self._wait_for_stable_document(page)
            except BossPageUnstable as initial_error:
                search_url = self.build_search_url(listing.job_title)
                replacement_candidate = (
                    self._compatible_replacement_from_current_search_page(
                        page,
                        listing,
                        search_url,
                    )
                )
                if replacement_candidate is None:
                    try:
                        page.close()
                    except Exception:
                        pass
                    page = self._new_task_page(context)
                    replacement_candidate = self._find_compatible_replacement_once(
                        page,
                        listing,
                    )
                    if replacement_candidate is None:
                        raise initial_error
                resolved_listing = replacement_candidate
                page.goto(
                    replacement_candidate.detail_url,
                    wait_until="domcontentloaded",
                    timeout=45_000,
                )
                document_token = self._wait_for_stable_document(page)
                initial_detail_instability_recovered = True
            self._ensure_same_document(page, document_token)
            html = page.content()
            visible_text = self._body_text(page)
            status = evaluate_job_listing_status(
                source=self.display_name,
                url=page.url,
                visible_status_text=visible_text,
                page_html=html,
                raw_metadata=listing.raw_metadata,
                explicit_status=listing.listing_status,
            )
            if status.status == "needs_login_verification":
                raise BossLoginRequired(
                    "BOSS exact job-detail page requires owner login or verification"
                )
            jd_text = self._first_text(page, self.DETAIL_TEXT_SELECTORS)
            redirect_recovered = False
            replacement_recovered = False
            try:
                self._validate_exact_detail_destination(
                    page.url,
                    expected_external_id=expected_external_id,
                )
            except BrowserAutomationError as redirect_error:
                final_is_detail = True
                try:
                    self.detail_external_id(page.url)
                except ValueError:
                    final_is_detail = False
                if status.terminal and final_is_detail:
                    raise
                if not final_is_detail:
                    recovered_url = self._matching_redirect_job_url(page, listing)
                    replacement_candidate = None
                    if not recovered_url:
                        replacement_candidate = self._find_compatible_replacement_once(
                            page,
                            listing,
                        )
                        if replacement_candidate is None:
                            raise BrowserAutomationError(
                                "BOSS redirect did not expose one unique, same-company "
                                "role with compatible title, salary, and direction; "
                                "stopped without retry"
                            ) from redirect_error
                        recovered_url = replacement_candidate.detail_url
                    page.goto(
                        recovered_url,
                        wait_until="domcontentloaded",
                        timeout=45_000,
                    )
                    document_token = self._wait_for_stable_document(page)
                    self._ensure_same_document(page, document_token)
                    html = page.content()
                    visible_text = self._body_text(page)
                    status = evaluate_job_listing_status(
                        source=self.display_name,
                        url=page.url,
                        visible_status_text=visible_text,
                        page_html=html,
                        raw_metadata=listing.raw_metadata,
                        explicit_status=listing.listing_status,
                    )
                    if status.status == "needs_login_verification":
                        raise BossLoginRequired(
                            "BOSS exact job-detail page requires owner login or verification"
                        )
                    try:
                        self.detail_external_id(page.url)
                    except ValueError:
                        raise redirect_error
                    jd_text = self._first_text(page, self.DETAIL_TEXT_SELECTORS)
                    if replacement_candidate is not None:
                        resolved_listing = replacement_candidate
                strict_identity_match = self._detail_identity_matches(
                    listing,
                    page_title=page.title(),
                    visible_text=visible_text,
                    jd_text=jd_text,
                )
                replacement_identity_match = bool(
                    resolved_listing is not listing
                    and self._replacement_detail_matches(
                        listing,
                        resolved_listing,
                        page_title=page.title(),
                        visible_text=visible_text,
                        jd_text=jd_text,
                    )
                )
                if not strict_identity_match and not replacement_identity_match:
                    raise BrowserAutomationError(
                        "BOSS redirected role did not satisfy either the exact identity "
                        "contract or the authorized compatible-replacement contract; "
                        "stopped without retry"
                    ) from redirect_error
                redirect_recovered = strict_identity_match
                replacement_recovered = replacement_identity_match
            if (
                not status.terminal
                and not replacement_recovered
                and not self._detail_identity_matches(
                    listing,
                    page_title=page.title(),
                    visible_text=visible_text,
                    jd_text=jd_text,
                )
            ):
                raise BrowserAutomationError(
                    "BOSS exact job-detail content did not satisfy the authorized "
                    "title/company/salary/JD identity contract; "
                    "stopped without retry"
                )
            if not status.terminal:
                status = evaluate_job_listing_status(
                    source=self.display_name,
                    url=page.url,
                    visible_status_text=visible_text,
                    page_html=html,
                    raw_metadata=listing.raw_metadata,
                    explicit_status=ACTIVE_PUBLIC,
                )
            evidence = self.runtime.save_html_evidence(
                "boss_exact_detail",
                page.url,
                html,
            )
            resolved_external_id = self.detail_external_id(page.url)
            metadata = dict(listing.raw_metadata)
            metadata.update(resolved_listing.raw_metadata)
            metadata.update(
                {
                    "campaign_bound_exact_target_snapshot": True,
                    "campaign_bound_compatible_replacement": replacement_recovered,
                    "initial_detail_instability_recovered_by_fresh_search": (
                        initial_detail_instability_recovered
                    ),
                    "visible_status_text": visible_text[:4_000],
                    "redirect_semantic_identity_verified": redirect_recovered,
                    "original_external_id": expected_external_id,
                    "original_job_title": listing.job_title,
                    "original_company_name": listing.company_name,
                    "resolved_external_id": resolved_external_id,
                }
            )
            return replace(
                resolved_listing,
                external_id=resolved_external_id,
                source=self.display_name,
                detail_url=page.url,
                jd_text=jd_text or resolved_listing.jd_text or listing.jd_text,
                source_page_url=page.url,
                source_page_title=page.title(),
                evidence_path=str(evidence),
                raw_metadata=metadata,
                captured_at=datetime.now(timezone.utc).isoformat(),
                listing_status=status.status,
                listing_status_reason=status.reason,
                listing_status_observed_at=datetime.now(timezone.utc).isoformat(),
                listing_status_source=status.evidence_kind,
            )

    def discover(self, request: JobDiscoveryRequest) -> list[BrowserJobListing]:
        request.validate()
        options = BrowserSessionOptions(
            adapter_id=self.adapter_id,
            headless=request.headless,
            permission=BrowserPermission.READ_ONLY,
        )
        require_permission(options.permission, BrowserPermission.READ_ONLY)
        target = validate_navigation_url(request.url)
        if urlparse(target).hostname not in {"www.zhipin.com", "m.zhipin.com"}:
            raise ValueError("BOSS适配器只允许访问 zhipin.com")

        with self.runtime.open_context(options) as context:
            page = self._new_task_page(context)
            page.goto(target, wait_until="domcontentloaded", timeout=45_000)
            self._wait_for_search_state(page, target)
            document_token = self._wait_for_stable_document(page)
            try:
                self._validate_search_destination(page.url, target)
            except BrowserAutomationError:
                if self._is_search_home_redirect(page.url, target):
                    self._search_from_homepage_once(page, target, document_token)
                    self._wait_for_search_state(page, target)
                    document_token = self._wait_for_stable_document(page)
                    try:
                        self._validate_search_destination(page.url, target)
                    except BrowserAutomationError:
                        if not self._redirected_search_page_is_relevant(
                            page,
                            target,
                        ):
                            raise
                elif not self._redirected_search_page_is_relevant(page, target):
                    raise
            results = self._collect_search_results(
                page,
                request.maximum_results,
                document_token=document_token,
            )
            html = page.content()
            evidence_path = self.runtime.save_html_evidence("boss_list", page.url, html)
            results = [
                replace(item, evidence_path=str(evidence_path))
                for item in results
            ]
            if not results:
                generic = extract_job_listings_from_html(
                    html,
                    page.url,
                    source=self.display_name,
                    maximum_results=request.maximum_results,
                )
                results = [replace(item, evidence_path=str(evidence_path)) for item in generic]
            if not results:
                body_text = self._body_text(page)
                if any(
                    marker in body_text
                    for marker in ("暂无职位", "没有找到相关职位", "暂无搜索结果")
                ):
                    return []
                raise BrowserAutomationError(
                    "BOSS页面已打开，但没有识别到岗位；页面结构可能已更新或当前没有搜索结果"
                )
            return self._enrich_details(
                context,
                results,
                maximum_details=min(3, request.maximum_results),
            )

    @classmethod
    def _maximum_scrolls(cls, maximum_results: int) -> int:
        if maximum_results <= 1:
            return 0
        estimated_rounds = max(2, (maximum_results + 9) // 10)
        return min(cls.MAX_SCROLL_ROUNDS, estimated_rounds)

    @staticmethod
    def _scroll_page(page) -> object:
        return page.evaluate(
            """
            () => {
              const candidates = [
                document.scrollingElement,
                ...document.querySelectorAll(
                  ".job-list-box,.job-list-container,.search-job-result,"
                  + "[class*='job-list'],[class*='search-result']"
                ),
              ].filter(Boolean);
              const scrollable = candidates
                .filter((element) => element.scrollHeight > element.clientHeight + 40)
                .sort(
                  (left, right) =>
                    (right.scrollHeight - right.clientHeight)
                    - (left.scrollHeight - left.clientHeight)
                )[0] || document.scrollingElement;
              if (!scrollable) {
                return { moved: false, atEnd: true };
              }
              const before = scrollable.scrollTop;
              const distance = Math.max(
                Math.floor(scrollable.clientHeight * 0.85),
                700
              );
              const target = Math.min(
                scrollable.scrollHeight,
                before + distance
              );
              scrollable.scrollTo({ top: target, behavior: "auto" });
              return {
                moved: target > before,
                atEnd:
                  target + scrollable.clientHeight
                  >= scrollable.scrollHeight - 12,
              };
            }
            """
        )

    @classmethod
    def _collect_search_results(
        cls,
        page,
        maximum_results: int,
        document_token: str | None = None,
    ) -> list[BrowserJobListing]:
        """Accumulate cards while scrolling so virtualized lists do not lose rows."""

        collected: dict[str, BrowserJobListing] = {}
        stable_rounds = 0
        maximum_scrolls = cls._maximum_scrolls(maximum_results)
        for round_index in range(maximum_scrolls + 1):
            cls._ensure_available(page)
            if document_token is not None:
                cls._ensure_same_document(page, document_token)
            cards = cls._first_nonempty_locator(page, cls.CARD_SELECTORS)
            batch = cls._parse_cards(
                cards,
                page.url,
                page.title(),
                "",
                maximum_results,
            )
            added = 0
            for listing in batch:
                if listing.external_id in collected:
                    continue
                metadata = dict(listing.raw_metadata)
                metadata["observed_scroll_round"] = round_index
                collected[listing.external_id] = replace(
                    listing,
                    raw_metadata=metadata,
                )
                added += 1
                if len(collected) >= maximum_results:
                    return list(collected.values())

            if round_index > 0:
                stable_rounds = stable_rounds + 1 if added == 0 else 0
                if stable_rounds >= cls.NO_PROGRESS_ROUNDS:
                    break
            if round_index >= maximum_scrolls:
                break
            try:
                cls._scroll_page(page)
                page.wait_for_timeout(cls.SCROLL_WAIT_MILLISECONDS)
                if document_token is not None:
                    cls._ensure_same_document(page, document_token)
            except Exception:
                if document_token is not None:
                    raise
                break
        return list(collected.values())

    @classmethod
    def _load_more_cards(cls, page, maximum_results: int) -> None:
        """Bounded read-only scrolling for lazy-loaded result cards."""
        selector = ",".join(cls.CARD_SELECTORS)
        maximum_scrolls = cls._maximum_scrolls(maximum_results)
        stable_rounds = 0
        previous_count = -1
        for _ in range(maximum_scrolls):
            cls._ensure_available(page)
            try:
                count = page.locator(selector).count()
            except Exception:
                return
            if count >= maximum_results:
                return
            stable_rounds = stable_rounds + 1 if count == previous_count else 0
            if stable_rounds >= 2:
                return
            previous_count = count
            try:
                cls._scroll_page(page)
                page.wait_for_timeout(cls.SCROLL_WAIT_MILLISECONDS)
            except Exception:
                return

    @staticmethod
    def _body_text(page) -> str:
        try:
            return page.locator("body").inner_text(timeout=3_000).strip()
        except Exception:
            return ""

    @classmethod
    def _job_card_count(cls, page) -> int:
        for selector in cls.CARD_SELECTORS:
            try:
                count = page.locator(selector).count()
            except Exception:
                continue
            if count > 0:
                return count
        return 0

    @classmethod
    def _authenticated_job_content_present(cls, page) -> bool:
        if cls._job_card_count(page) > 0:
            return True
        for selector in cls.DETAIL_TEXT_SELECTORS:
            try:
                if page.locator(selector).count() > 0:
                    return True
            except Exception:
                continue
        return False

    @classmethod
    def _ensure_available(cls, page) -> None:
        url = page.url.casefold()
        title = page.title().casefold()
        body_text = cls._body_text(page).casefold()
        reasons: list[str] = []
        if "/403.html" in url or "code=32" in url:
            reasons.append("访问限制页面")
        if "安全验证" in title:
            reasons.append("安全验证标题")
        if "异常访问行为" in body_text:
            reasons.append("异常访问提示")
        if "完成验证后" in body_text:
            reasons.append("完成验证提示")
        if reasons:
            raise BossVerificationRequired(
                f"BOSS要求完成安全验证（检测到：{'、'.join(reasons)}）。"
                "请在浏览器岗位采集页点击“打开独立登录窗口”，"
                "按页面要求验证后关闭窗口，再重新采集。",
                verification_url=page.url,
            )

    @classmethod
    def _ensure_security_path_resolved(cls, page) -> None:
        url = page.url.casefold()
        if (
            ("/verify" in url or "/security" in url)
            and not cls._authenticated_job_content_present(page)
        ):
            raise BossVerificationRequired(
                "BOSS安全中转页在稳定等待后仍未恢复岗位内容，需要账号所有者检查。",
                verification_url=page.url,
            )

    @classmethod
    def _ensure_security_marker_resolved(cls, page) -> None:
        if (
            "_security_check=" in page.url.casefold()
            and cls._job_card_count(page) == 0
        ):
            raise BossVerificationRequired(
                "BOSS搜索页带有安全验证检查标记，等待后仍没有出现岗位结果。"
                "请在项目专用浏览器中完成验证后再试。",
                verification_url=page.url,
            )

    @staticmethod
    def _document_state(page) -> dict[str, object]:
        state = page.evaluate(
            """
            () => ({
              href: window.location.href,
              readyState: document.readyState,
              timeOrigin: performance.timeOrigin,
            })
            """
        )
        if not isinstance(state, dict):
            raise RuntimeError("无法读取BOSS页面文档状态")
        return state

    @staticmethod
    def _document_token(state: dict[str, object]) -> str:
        href = str(state.get("href", "")).strip()
        time_origin = str(state.get("timeOrigin", "")).strip()
        if not href or not time_origin:
            raise RuntimeError("BOSS页面文档状态不完整")
        return f"{time_origin}|{href}"

    @staticmethod
    def _document_route(href: str) -> str:
        parsed = urlparse(href.strip())
        return f"{(parsed.hostname or '').casefold()}{parsed.path.casefold()}"

    @classmethod
    def _wait_for_stable_document(cls, page) -> str:
        stable_milliseconds = 0
        elapsed_milliseconds = 0
        last_token = ""
        last_time_origin = ""
        last_route = ""
        replacement_count = 0
        navigation_transition_count = 0
        navigation_routes: list[str] = []
        while elapsed_milliseconds <= cls.DOCUMENT_STABILITY_TIMEOUT_MILLISECONDS:
            cls._ensure_available(page)
            try:
                state = cls._document_state(page)
                ready_state = str(state.get("readyState", "")).casefold()
                token = cls._document_token(state)
            except Exception:
                ready_state = ""
                token = ""

            if ready_state in {"interactive", "complete"} and token:
                if token == last_token:
                    stable_milliseconds += cls.DOCUMENT_STABILITY_POLL_MILLISECONDS
                else:
                    href = str(state.get("href", "")).strip()
                    route = cls._document_route(href)
                    time_origin = str(state.get("timeOrigin", "")).strip()
                    if last_token:
                        if time_origin == last_time_origin and route == last_route:
                            # History/query-marker updates do not replace the
                            # document and must not be classified as refreshes.
                            stable_milliseconds += (
                                cls.DOCUMENT_STABILITY_POLL_MILLISECONDS
                            )
                        elif route == last_route:
                            replacement_count += 1
                            if (
                                replacement_count
                                >= cls.MAX_DOCUMENT_REPLACEMENTS_DURING_STABILITY
                            ):
                                raise BossPageUnstable(
                                    "BOSS 页面持续刷新或替换文档，已提前关闭浏览器且不重试。",
                                    verification_url=page.url,
                                )
                            stable_milliseconds = 0
                        else:
                            navigation_transition_count += 1
                            if route and route not in navigation_routes:
                                navigation_routes.append(route)
                            if (
                                navigation_transition_count
                                > cls.MAX_DOCUMENT_NAVIGATION_TRANSITIONS_DURING_STABILITY
                            ):
                                raise BossPageUnstable(
                                    "BOSS 页面发生过多连续跳转，已提前关闭浏览器且不重试。"
                                    f" 路径序列：{' -> '.join(navigation_routes[-6:])}",
                                    verification_url=page.url,
                                )
                            stable_milliseconds = 0
                    last_token = token
                    last_time_origin = time_origin
                    last_route = route
                    if last_route and last_route not in navigation_routes:
                        navigation_routes.append(last_route)
                if stable_milliseconds >= cls.DOCUMENT_STABILITY_WINDOW_MILLISECONDS:
                    cls._ensure_security_path_resolved(page)
                    return token
            else:
                last_token = ""
                last_time_origin = ""
                last_route = ""
                stable_milliseconds = 0

            try:
                page.wait_for_timeout(cls.DOCUMENT_STABILITY_POLL_MILLISECONDS)
            except Exception:
                last_token = ""
                last_time_origin = ""
                stable_milliseconds = 0
            elapsed_milliseconds += cls.DOCUMENT_STABILITY_POLL_MILLISECONDS

        raise BossPageUnstable(
            "BOSS页面在持续刷新或被替换，已停止搜索和滚动。"
            "请先在项目专用浏览器中完成页面验证，确认页面稳定后再试。"
        )

    @classmethod
    def _ensure_same_document(cls, page, expected_token: str) -> None:
        try:
            current_token = cls._document_token(cls._document_state(page))
        except Exception as exc:
            raise BossPageUnstable(
                "BOSS页面在采集期间发生刷新，已停止继续滚动。"
            ) from exc
        expected_origin, separator, expected_href = expected_token.partition("|")
        current_origin, current_separator, current_href = current_token.partition("|")
        same_document_and_route = bool(
            separator
            and current_separator
            and expected_origin == current_origin
            and cls._document_route(expected_href) == cls._document_route(current_href)
        )
        if current_token != expected_token and not same_document_and_route:
            raise BossPageUnstable(
                "BOSS页面在采集期间发生刷新或跳转，已停止继续滚动。"
            )

    @classmethod
    def _wait_for_search_state(cls, page, requested_url: str) -> None:
        cls._ensure_available(page)
        combined_selector = ",".join(cls.CARD_SELECTORS)
        try:
            page.locator(combined_selector).first.wait_for(
                state="attached", timeout=12_000
            )
            return
        except Exception:
            pass
        cls._ensure_available(page)
        cls._ensure_security_marker_resolved(page)
        final_url = page.url.casefold()
        body_text = cls._body_text(page)
        requested_path = urlparse(requested_url).path.casefold()
        final_path = urlparse(final_url).path.casefold()
        if (
            "登录/注册" in body_text
            or "扫码登录" in body_text
            or ("/web/geek/jobs" in requested_path and final_path in {"", "/"})
        ):
            raise BossLoginRequired(
                "项目专用BOSS浏览器尚未登录。请点击“打开独立登录窗口”，"
                "完成登录并进入岗位页面后再关闭窗口。"
            )

    @staticmethod
    def _validate_search_destination(final_url: str, requested_url: str) -> None:
        requested = urlparse(requested_url)
        if "/web/geek/jobs" not in requested.path.casefold():
            return
        final = urlparse(final_url)
        if final.path.casefold() != requested.path.casefold():
            raise BrowserAutomationError(
                "BOSS搜索页被重定向到其他页面，已停止解析推荐岗位；"
                f"requestedPath={requested.path};finalPath={final.path};"
                f"finalHost={final.hostname or ''}"
            )
        requested_query = parse_qs(requested.query).get("query", [""])[0].strip()
        final_query = parse_qs(final.query).get("query", [""])[0].strip()
        if requested_query and final_query != requested_query:
            raise BrowserAutomationError(
                "BOSS最终搜索关键词与请求不一致，已停止导入"
            )
        requested_city = parse_qs(requested.query).get("city", [""])[0].strip()
        final_city = parse_qs(final.query).get("city", [""])[0].strip()
        if requested_city and final_city != requested_city:
            raise BrowserAutomationError(
                "BOSS最终搜索城市与请求不一致，已停止导入"
            )

    @staticmethod
    def _is_search_home_redirect(final_url: str, requested_url: str) -> bool:
        requested = urlparse(requested_url)
        final = urlparse(final_url)
        if "/web/geek/jobs" not in requested.path.casefold():
            return False
        if final.hostname not in {"www.zhipin.com", "m.zhipin.com"}:
            return False
        final_query = parse_qs(final.query)
        return final.path in {"", "/"} or final_query.get("seoRefer") == ["index"]

    @staticmethod
    def _single_visible_locator(page, selectors: tuple[str, ...]):
        for selector in selectors:
            locator = page.locator(selector)
            try:
                visible = [
                    locator.nth(index)
                    for index in range(locator.count())
                    if locator.nth(index).is_visible()
                ]
            except Exception:
                continue
            if len(visible) == 1:
                return visible[0]
        return None

    @classmethod
    def _search_from_homepage_once(
        cls,
        page,
        requested_url: str,
        document_token: str,
    ) -> None:
        cls._ensure_same_document(page, document_token)
        requested_query = parse_qs(urlparse(requested_url).query).get("query", [""])[
            0
        ].strip()
        if not requested_query:
            raise BrowserAutomationError("BOSS搜索请求缺少关键词，已停止")

        search_input = cls._single_visible_locator(
            page,
            (
                "input[name='query']",
                ".search-form input",
                "input[placeholder*='搜索职位']",
            ),
        )
        search_button = cls._single_visible_locator(
            page,
            (
                ".search-form button",
                "button[type='submit']",
                "button:has-text('搜索')",
            ),
        )
        if search_input is None or search_button is None:
            raise BrowserAutomationError(
                "BOSS搜索页被重定向，且首页没有唯一可确认的搜索控件，已停止"
            )

        try:
            search_input.fill(requested_query, timeout=3_000)
            cls._ensure_same_document(page, document_token)
            search_button.click(timeout=3_000)
            page.wait_for_url("**/web/geek/jobs**", timeout=15_000)
        except BossPageUnstable:
            raise
        except Exception as exc:
            if "/web/geek/jobs" not in urlparse(page.url).path.casefold():
                raise BossPageUnstable(
                    "BOSS首页在单次搜索操作期间刷新或替换了控件，已停止重试。"
                ) from exc

    @staticmethod
    def _first_nonempty_locator(root, selectors: tuple[str, ...]):
        for selector in selectors:
            locator = root.locator(selector)
            try:
                if locator.count() > 0:
                    return locator
            except Exception:
                continue
        return root.locator(".__desktop_reply_agent_no_match__")

    @classmethod
    def _first_text(cls, root, selectors: tuple[str, ...]) -> str:
        locator = cls._first_nonempty_locator(root, selectors)
        try:
            return re.sub(r"\s+", " ", locator.first.inner_text(timeout=2_000)).strip()
        except Exception:
            return ""

    @classmethod
    def _first_href(cls, root, base_url: str) -> str:
        locator = cls._first_nonempty_locator(root, cls.LINK_SELECTORS)
        try:
            href = locator.first.get_attribute("href", timeout=2_000) or ""
        except Exception:
            href = ""
        return cls._canonical_job_url(urljoin(base_url, href))

    @staticmethod
    def _canonical_job_url(url: str) -> str:
        parsed = urlparse(url)
        if "/job_detail/" not in parsed.path.casefold():
            return url
        return parsed._replace(query="", fragment="").geturl()

    @classmethod
    def _tag_texts(cls, root) -> list[str]:
        locator = cls._first_nonempty_locator(root, cls.TAG_SELECTORS)
        values: list[str] = []
        try:
            for index in range(min(locator.count(), 12)):
                value = re.sub(
                    r"\s+", " ", locator.nth(index).inner_text(timeout=1_000)
                ).strip()
                if value and value not in values:
                    values.append(value)
        except Exception:
            return values
        return values

    @classmethod
    def _recruiter_activity_text(cls, root) -> str:
        explicit = cls._first_text(root, cls.RECRUITER_ACTIVITY_SELECTORS)
        if explicit:
            activity = extract_recruiter_activity_text(explicit)
            if activity:
                return activity
        try:
            visible_text = root.inner_text(timeout=2_000)
        except Exception:
            visible_text = ""
        return extract_recruiter_activity_text(visible_text)

    @classmethod
    def _parse_cards(
        cls,
        cards,
        source_page_url: str,
        source_page_title: str,
        evidence_path: str,
        maximum_results: int,
    ) -> list[BrowserJobListing]:
        results: list[BrowserJobListing] = []
        seen: set[str] = set()
        count = min(cards.count(), maximum_results)
        for index in range(count):
            card = cards.nth(index)
            title = cls._first_text(card, cls.TITLE_SELECTORS)
            company = cls._first_text(card, cls.COMPANY_SELECTORS)
            detail_url = cls._first_href(card, source_page_url)
            if not title:
                continue
            material = detail_url or f"{company}|{title}|{index}"
            external_id = cls._external_id(material)
            if external_id in seen:
                continue
            seen.add(external_id)
            try:
                card_text = re.sub(r"\s+", " ", card.inner_text(timeout=2_000)).strip()
            except Exception:
                card_text = ""
            results.append(
                BrowserJobListing(
                    external_id=external_id,
                    source="BOSS直聘",
                    company_name=company,
                    job_title=title,
                    city=cls._first_text(card, cls.CITY_SELECTORS),
                    salary_text=cls._first_text(card, cls.SALARY_SELECTORS),
                    detail_url=detail_url,
                    source_page_url=source_page_url,
                    source_page_title=source_page_title,
                    evidence_path=evidence_path,
                    raw_metadata={
                        "tags": cls._tag_texts(card),
                        "card_text": card_text,
                        "recruiter_activity_text": cls._recruiter_activity_text(
                            card
                        ),
                    },
                    recruiter_name=cls._first_text(
                        card,
                        cls.RECRUITER_SELECTORS,
                    ),
                    recruiter_activity_text=cls._recruiter_activity_text(card),
                    recruiter_activity_source="boss_job_card",
                    listing_status=NEEDS_LIVE_VERIFICATION,
                    listing_status_reason="实时搜索卡片可见，但尚未完成详情页状态核验",
                    listing_status_observed_at=datetime.now(timezone.utc).isoformat(),
                    listing_status_source="boss_live_search_card",
                )
            )
        return results

    @staticmethod
    def _external_id(material: str) -> str:
        match = re.search(r"/job_detail/([^/?#]+)", material)
        if match:
            return match.group(1).removesuffix(".html")
        return sha256(material.encode("utf-8")).hexdigest()[:20]

    @staticmethod
    def _detail_redirect_reason(requested_url: str, final_url: str) -> str:
        requested_path = urlparse(requested_url).path.casefold()
        final_path = urlparse(final_url).path.casefold()
        if "/job_detail/" in requested_path and "/job_detail/" not in final_path:
            return f"详情页被重定向到 {final_url}，已停止连续访问详情页"
        return ""

    def _enrich_details(
        self,
        context,
        listings: list[BrowserJobListing],
        maximum_details: int,
    ) -> list[BrowserJobListing]:
        enriched: list[BrowserJobListing] = []
        detail_page = context.new_page()
        try:
            for index, listing in enumerate(listings):
                if index >= maximum_details or not listing.detail_url:
                    enriched.append(listing)
                    continue
                if urlparse(listing.detail_url).hostname not in {
                    "www.zhipin.com",
                    "m.zhipin.com",
                }:
                    enriched.append(listing)
                    continue
                try:
                    detail_page.goto(
                        listing.detail_url,
                        wait_until="domcontentloaded",
                        timeout=15_000,
                    )
                    document_token = self._wait_for_stable_document(detail_page)
                    redirect_reason = self._detail_redirect_reason(
                        listing.detail_url,
                        detail_page.url,
                    )
                    if redirect_reason:
                        metadata = dict(listing.raw_metadata)
                        metadata["detail_error"] = redirect_reason
                        enriched.append(replace(listing, raw_metadata=metadata))
                        enriched.extend(listings[index + 1 :])
                        break
                    self._ensure_same_document(detail_page, document_token)
                    jd_text = self._first_text(detail_page, self.DETAIL_TEXT_SELECTORS)
                    html = detail_page.content()
                    visible_text = self._body_text(detail_page)
                    status_decision = evaluate_job_listing_status(
                        source="BOSS直聘",
                        url=detail_page.url,
                        visible_status_text=visible_text,
                        page_html=html,
                        raw_metadata=listing.raw_metadata,
                        explicit_status=listing.listing_status,
                    )
                    if status_decision.status == NEEDS_LIVE_VERIFICATION:
                        status_decision = evaluate_job_listing_status(
                            source="BOSS直聘",
                            url=detail_page.url,
                            visible_status_text=visible_text,
                            page_html=html,
                            raw_metadata=listing.raw_metadata,
                            explicit_status=ACTIVE_PUBLIC,
                        )
                    evidence = self.runtime.save_html_evidence(
                        "boss_detail", detail_page.url, html
                    )
                    enriched.append(
                        replace(
                            listing,
                            jd_text=jd_text or listing.jd_text,
                            detail_url=detail_page.url,
                            evidence_path=f"{listing.evidence_path}\n{evidence}",
                            recruiter_name=(
                                self._first_text(
                                    detail_page,
                                    self.RECRUITER_SELECTORS,
                                )
                                or listing.recruiter_name
                            ),
                            recruiter_activity_text=(
                                self._recruiter_activity_text(detail_page)
                                or listing.recruiter_activity_text
                            ),
                            recruiter_activity_source=(
                                "boss_job_detail"
                                if self._recruiter_activity_text(detail_page)
                                else listing.recruiter_activity_source
                            ),
                            listing_status=status_decision.status,
                            listing_status_reason=status_decision.reason,
                            listing_status_observed_at=(
                                datetime.now(timezone.utc).isoformat()
                            ),
                            listing_status_source=status_decision.evidence_kind,
                        )
                    )
                    detail_page.wait_for_timeout(200)
                except BossVerificationRequired:
                    # A verification page is not a partial success. Propagate the
                    # pause signal so discovery never imports or completes this task.
                    raise
                except Exception as exc:
                    metadata = dict(listing.raw_metadata)
                    metadata["detail_error"] = str(exc)[:300]
                    enriched.append(replace(listing, raw_metadata=metadata))
        finally:
            detail_page.close()
        return enriched
