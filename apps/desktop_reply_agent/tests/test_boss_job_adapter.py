from __future__ import annotations

from dataclasses import replace

import pytest

from desktop_reply_agent.boss_job_adapter import (
    BossJobAdapter,
    BossLoginRequired,
    BossPageUnstable,
    BossVerificationRequired,
)
from desktop_reply_agent.job_source_adapter import BrowserJobListing


class _BodyLocator:
    def inner_text(self, timeout: int) -> str:
        return "当前 IP 地址可能存在异常访问行为，完成验证后即可正常使用。"


class _VerificationPage:
    url = "https://www.zhipin.com/web/passport/zp/verify.html"

    @staticmethod
    def title() -> str:
        return "安全验证 - BOSS直聘"

    @staticmethod
    def locator(_selector: str) -> _BodyLocator:
        return _BodyLocator()


class _SecurityCheckQueryPage:
    url = (
        "https://www.zhipin.com/web/geek/jobs?query=AI&city=101010100"
        "&_security_check=4_1783858231980"
    )

    @staticmethod
    def title() -> str:
        return "求职|找工作|招聘信息-BOSS直聘"

    @staticmethod
    def locator(_selector: str) -> _BodyLocator:
        return _BodyLocator()


class _CountLocator:
    def __init__(self, count: int, body_text: str = "") -> None:
        self._count = count
        self._body_text = body_text

    def count(self) -> int:
        return self._count

    def inner_text(self, timeout: int) -> str:
        return self._body_text


class _AuthenticatedSecurityCheckPage(_SecurityCheckQueryPage):
    @staticmethod
    def locator(selector: str) -> _CountLocator:
        if selector == "body":
            return _CountLocator(1, "消息 简历 我的 求职")
        if selector == BossJobAdapter.CARD_SELECTORS[0]:
            return _CountLocator(12)
        return _CountLocator(0)


class _AccessRestrictedPage:
    url = "https://www.zhipin.com/web/passport/zp/403.html?code=32"

    @staticmethod
    def title() -> str:
        return "BOSS直聘"

    @staticmethod
    def locator(_selector: str) -> _BodyLocator:
        return _BodyLocator()


class _SecurityPage:
    url = "https://www.zhipin.com/web/passport/zp/security.html"

    @staticmethod
    def title() -> str:
        return "BOSS直聘"

    @staticmethod
    def locator(_selector: str) -> _CountLocator:
        return _CountLocator(0)


class _AuthenticatedSecurityPathPage(_SecurityPage):
    @staticmethod
    def locator(selector: str) -> _CountLocator:
        if selector == "body":
            return _CountLocator(1, "消息 简历 我的 求职")
        if selector == BossJobAdapter.CARD_SELECTORS[0]:
            return _CountLocator(8)
        return _CountLocator(0)


class _NoMatchLocator:
    @property
    def first(self):
        return self

    def wait_for(self, **_kwargs) -> None:
        raise RuntimeError("not found")

    def inner_text(self, timeout: int) -> str:
        return "首页 职位 公司 登录/注册"


class _LoggedOutPage:
    url = "https://www.zhipin.com/"

    @staticmethod
    def title() -> str:
        return "BOSS直聘"

    @staticmethod
    def locator(_selector: str) -> _NoMatchLocator:
        return _NoMatchLocator()


def test_builds_boss_search_url_without_mouse_or_coordinates() -> None:
    url = BossJobAdapter.build_search_url("AI 算法工程师", "101020100")

    assert url.startswith("https://www.zhipin.com/web/geek/jobs?")
    assert "AI+%E7%AE%97%E6%B3%95%E5%B7%A5%E7%A8%8B%E5%B8%88" in url
    assert "city=101020100" in url


def test_builds_boss_entry_url_without_requiring_keyword() -> None:
    assert BossJobAdapter.build_entry_url("北京｜101010100") == (
        "https://www.zhipin.com/web/geek/jobs?city=101010100"
    )


def test_boss_task_page_never_reuses_restored_chrome_tab() -> None:
    restored = object()
    fresh = object()

    class _Context:
        pages = [restored]

        @staticmethod
        def new_page():
            return fresh

    assert BossJobAdapter._new_task_page(_Context()) is fresh


def test_mobile_share_url_is_canonicalized_to_exact_desktop_detail() -> None:
    url = (
        "https://m.zhipin.com/mpa/html/weijd/weijd-job/abc_123-XyZ"
        "?sid=tracking&openWeapp=1"
    )

    assert BossJobAdapter.detail_external_id(url) == "abc_123-XyZ"
    assert BossJobAdapter.canonical_detail_url(
        url,
        expected_external_id="abc_123-XyZ",
    ) == "https://www.zhipin.com/job_detail/abc_123-XyZ.html"


def test_bare_boss_host_is_accepted_after_chrome_canonicalization() -> None:
    assert BossJobAdapter.detail_external_id(
        "https://zhipin.com/job_detail/abc_123-XyZ.html"
    ) == "abc_123-XyZ"


def test_non_boss_host_is_rejected_for_exact_detail_identity() -> None:
    with pytest.raises(ValueError, match="only allows zhipin.com"):
        BossJobAdapter.detail_external_id(
            "https://example.com/job_detail/abc_123-XyZ.html"
        )


def test_exact_detail_destination_rejects_redirect_to_search() -> None:
    with pytest.raises(Exception, match="redirected elsewhere"):
        BossJobAdapter._validate_exact_detail_destination(
            "https://www.zhipin.com/web/geek/jobs?query=AI",
            expected_external_id="abc123",
        )


def _semantic_target_listing() -> BrowserJobListing:
    return BrowserJobListing(
        external_id="old-token",
        source="BOSS",
        company_name="\u5317\u4eac\u6781\u667a\u5609\u79d1\u6280\u80a1\u4efd\u6709\u9650\u516c\u53f8",
        job_title="\u6d4b\u8bd5\u5f00\u53d1\u5de5\u7a0b\u5e08\uff08AI\u843d\u5730\u65b9\u5411\uff09",
        city="\u5317\u4eac",
        salary_text="25-40K\u00b715\u85aa",
        detail_url="https://www.zhipin.com/job_detail/old-token.html",
        jd_text=(
            "\u8d1f\u8d23B\u7aef\u4ea7\u54c1\u8d28\u91cf\u4fdd\u969c\uff0c\u4e13\u6ce8AI\u8d4b\u80fd\u8d28\u91cf\u63d0\u6548\u843d\u5730\u3002\n"
            "\u56f4\u7ed5\u4ea7\u54c1\u8d28\u91cf\u5f00\u53d1\u8d28\u91cf\u667a\u80fd\u4f53\uff0c\u5b9e\u73b0AI\u81ea\u52a8\u5316\u6d4b\u8bd5\u3002\n"
            "\u57fa\u4e8e\u7ebf\u4e0a\u7f3a\u9677\u8fdb\u884c\u6839\u56e0\u5206\u6790\u5e76\u5b9e\u73b0\u811a\u672c\u81ea\u6108\u3002"
        ),
    )


def test_semantic_detail_identity_accepts_changed_detail_token() -> None:
    listing = _semantic_target_listing()
    visible = " ".join(
        (
            "\u6781\u667a\u5609",
            listing.job_title,
            listing.city,
            listing.salary_text,
            listing.jd_text,
        )
    )

    assert BossJobAdapter._detail_identity_matches(
        listing,
        page_title=listing.job_title,
        visible_text=visible,
        jd_text=listing.jd_text,
    )


def test_semantic_detail_identity_rejects_same_heading_with_unrelated_jd() -> None:
    listing = _semantic_target_listing()
    visible = " ".join(
        (
            "\u6781\u667a\u5609",
            listing.job_title,
            listing.city,
            listing.salary_text,
            "\u8fd9\u662f\u53e6\u4e00\u4e2a\u5b8c\u5168\u4e0d\u540c\u7684\u5c97\u4f4d\u63cf\u8ff0\uff0c\u4e0d\u5305\u542b\u6388\u6743\u5c97\u4f4d\u804c\u8d23\u3002",
        )
    )

    assert not BossJobAdapter._detail_identity_matches(
        listing,
        page_title=listing.job_title,
        visible_text=visible,
        jd_text="\u4e0d\u540c\u5c97\u4f4d\u63cf\u8ff0",
    )


def test_redirect_card_identity_requires_title_company_salary_and_city() -> None:
    expected = _semantic_target_listing()
    matching = BrowserJobListing(
        external_id="new-token",
        source="BOSS",
        company_name="\u6781\u667a\u5609",
        job_title=expected.job_title,
        city=expected.city,
        salary_text=expected.salary_text,
        detail_url="https://www.zhipin.com/job_detail/new-token.html",
    )
    wrong_salary = replace(matching, salary_text="15-20K")

    assert BossJobAdapter._card_identity_matches(expected, matching)
    assert not BossJobAdapter._card_identity_matches(expected, wrong_salary)


def test_compatible_replacement_requires_same_company_direction_and_salary() -> None:
    expected = _semantic_target_listing()
    compatible = BrowserJobListing(
        external_id="replacement-token",
        source="BOSS",
        company_name="极智嘉",
        job_title="AI测试开发工程师",
        city="北京",
        salary_text="30-45K·15薪",
        detail_url="https://www.zhipin.com/job_detail/replacement-token.html",
        raw_metadata={
            "card_text": "AI 自动化测试 质量智能体 Python Playwright",
            "tags": ["AI", "自动化测试", "Python"],
        },
    )

    assert BossJobAdapter._replacement_card_score(expected, compatible) >= 70
    assert BossJobAdapter._replacement_card_score(
        expected,
        replace(compatible, company_name="其他公司"),
    ) == 0
    assert BossJobAdapter._replacement_card_score(
        expected,
        replace(compatible, salary_text="10-15K"),
    ) == 0


def test_compatible_replacement_must_be_unique() -> None:
    expected = _semantic_target_listing()
    first = BrowserJobListing(
        external_id="replacement-one",
        source="BOSS",
        company_name="极智嘉",
        job_title="AI测试开发工程师",
        city="北京",
        salary_text="30-45K·15薪",
        detail_url="https://www.zhipin.com/job_detail/replacement-one.html",
        raw_metadata={
            "card_text": "AI 自动化测试 质量智能体 Python",
            "tags": ["AI", "自动化测试", "Python"],
        },
    )
    second = replace(
        first,
        external_id="replacement-two",
        detail_url="https://www.zhipin.com/job_detail/replacement-two.html",
    )

    assert BossJobAdapter._select_unique_replacement_card(
        expected,
        [first, second],
    ) is None


def test_compatible_replacement_detail_requires_shared_jd_direction() -> None:
    expected = _semantic_target_listing()
    replacement = BrowserJobListing(
        external_id="replacement-token",
        source="BOSS",
        company_name="极智嘉",
        job_title="AI测试开发工程师",
        city="北京",
        salary_text="30-45K·15薪",
        detail_url="https://www.zhipin.com/job_detail/replacement-token.html",
    )
    related_jd = "负责AI自动化测试、质量智能体、Python脚本与问题根因分析"

    assert BossJobAdapter._replacement_detail_matches(
        expected,
        replacement,
        page_title="极智嘉 AI测试开发工程师",
        visible_text=f"极智嘉 {replacement.job_title} {replacement.salary_text}",
        jd_text=related_jd,
    )
    assert not BossJobAdapter._replacement_detail_matches(
        expected,
        replacement,
        page_title="极智嘉 AI测试开发工程师",
        visible_text=f"极智嘉 {replacement.job_title} {replacement.salary_text}",
        jd_text="负责财务核算、税务申报与总账结算",
    )


def test_redirected_search_results_must_match_requested_query() -> None:
    matching = BrowserJobListing(
        external_id="ai-test",
        source="BOSS",
        company_name="Example",
        job_title="AI \u6d4b\u8bd5\u5f00\u53d1\u5de5\u7a0b\u5e08",
        detail_url="https://www.zhipin.com/job_detail/ai-test.html",
    )
    unrelated = replace(matching, job_title="\u8d22\u52a1\u6838\u7b97")
    requested = "https://www.zhipin.com/web/geek/jobs?query=AI&city=101010100"

    assert BossJobAdapter._listings_match_requested_query([matching], requested)
    assert not BossJobAdapter._listings_match_requested_query(
        [unrelated],
        requested,
    )


def test_security_verification_is_reported_instead_of_bypassed() -> None:
    with pytest.raises(BossVerificationRequired, match="安全验证"):
        BossJobAdapter._ensure_available(_VerificationPage())


def test_security_check_query_without_results_is_reported() -> None:
    with pytest.raises(BossVerificationRequired, match="安全验证"):
        BossJobAdapter._wait_for_search_state(
            _SecurityCheckQueryPage(),
            "https://www.zhipin.com/web/geek/jobs?query=AI&city=101010100",
        )


def test_security_check_marker_with_authenticated_job_cards_is_allowed() -> None:
    BossJobAdapter._wait_for_search_state(
        _AuthenticatedSecurityCheckPage(),
        "https://www.zhipin.com/web/geek/jobs?query=AI&city=101010100",
    )


def test_access_restriction_is_reported_instead_of_retried() -> None:
    with pytest.raises(BossVerificationRequired, match="安全验证"):
        BossJobAdapter._ensure_available(_AccessRestrictedPage())


def test_security_page_path_is_reported_with_specific_reason() -> None:
    with pytest.raises(BossVerificationRequired, match="安全中转页") as raised:
        BossJobAdapter._ensure_security_path_resolved(_SecurityPage())
    assert raised.value.verification_url == _SecurityPage.url


def test_security_path_with_authenticated_job_content_is_not_a_false_positive() -> None:
    BossJobAdapter._ensure_available(_AuthenticatedSecurityPathPage())
    BossJobAdapter._ensure_security_path_resolved(_AuthenticatedSecurityPathPage())


def test_logged_out_redirect_is_not_reported_as_empty_jobs() -> None:
    with pytest.raises(BossLoginRequired, match="尚未登录"):
        BossJobAdapter._wait_for_search_state(
            _LoggedOutPage(),
            "https://www.zhipin.com/web/geek/jobs?query=AI",
        )


def test_search_redirect_to_recommendation_page_is_rejected() -> None:
    with pytest.raises(Exception, match="重定向"):
        BossJobAdapter._validate_search_destination(
            "https://www.zhipin.com/beijing/?seoRefer=index",
            "https://www.zhipin.com/web/geek/jobs?query=自动化工程师&city=101010100",
        )


def test_only_known_boss_home_redirect_is_eligible_for_single_search_fallback() -> None:
    requested = (
        "https://www.zhipin.com/web/geek/jobs?"
        "query=自动化工程师&city=101010100"
    )

    assert BossJobAdapter._is_search_home_redirect(
        "https://www.zhipin.com/beijing/?seoRefer=index",
        requested,
    )
    assert not BossJobAdapter._is_search_home_redirect(
        "https://www.zhipin.com/web/passport/zp/verify.html",
        requested,
    )


class _SearchControl:
    def __init__(self, page, role: str) -> None:
        self.page = page
        self.role = role

    @staticmethod
    def is_visible() -> bool:
        return True

    def fill(self, value: str, timeout: int) -> None:
        self.page.filled_query = value

    def click(self, timeout: int) -> None:
        self.page.clicks += 1
        self.page.url = (
            "https://www.zhipin.com/web/geek/jobs?"
            f"query={self.page.filled_query}&city=101010100"
        )


class _SearchControlList:
    def __init__(self, controls: list[_SearchControl]) -> None:
        self.controls = controls

    def count(self) -> int:
        return len(self.controls)

    def nth(self, index: int) -> _SearchControl:
        return self.controls[index]


class _HomepageSearchPage:
    def __init__(self) -> None:
        self.url = "https://www.zhipin.com/beijing/?seoRefer=index"
        self.filled_query = ""
        self.clicks = 0
        self.document_state = {
            "href": self.url,
            "readyState": "complete",
            "timeOrigin": 1000.0,
        }

    def locator(self, selector: str):
        if selector == "input[name='query']":
            return _SearchControlList([_SearchControl(self, "input")])
        if selector == ".search-form button":
            return _SearchControlList([_SearchControl(self, "button")])
        return _SearchControlList([])

    def evaluate(self, _script: str) -> dict[str, object]:
        return self.document_state

    @staticmethod
    def wait_for_url(_pattern: str, timeout: int) -> None:
        return None


def test_home_search_fallback_runs_exactly_once() -> None:
    page = _HomepageSearchPage()
    token = BossJobAdapter._document_token(page.document_state)

    BossJobAdapter._search_from_homepage_once(
        page,
        (
            "https://www.zhipin.com/web/geek/jobs?"
            "query=AI%20Agent&city=101010100"
        ),
        token,
    )

    assert page.filled_query == "AI Agent"
    assert page.clicks == 1


def test_changed_search_keyword_is_rejected() -> None:
    with pytest.raises(Exception, match="关键词"):
        BossJobAdapter._validate_search_destination(
            "https://www.zhipin.com/web/geek/jobs?query=机器学习&city=101010100",
            "https://www.zhipin.com/web/geek/jobs?query=自动化工程师&city=101010100",
        )


def test_changed_search_city_is_rejected() -> None:
    with pytest.raises(Exception, match="城市"):
        BossJobAdapter._validate_search_destination(
            "https://www.zhipin.com/web/geek/jobs?query=自动化工程师&city=101020100",
            "https://www.zhipin.com/web/geek/jobs?query=自动化工程师&city=101010100",
        )


def test_external_id_prefers_boss_job_detail_token() -> None:
    assert (
        BossJobAdapter._external_id(
            "https://www.zhipin.com/job_detail/abc123xyz.html"
        )
        == "abc123xyz"
    )


def test_current_boss_recommendation_cards_are_supported() -> None:
    assert ".sub-ul-box > li" in BossJobAdapter.CARD_SELECTORS
    assert ".job-info .sub-li-top .name" in BossJobAdapter.TITLE_SELECTORS
    assert ".user-info .name" in BossJobAdapter.COMPANY_SELECTORS
    assert ".sub-li-bottom-commany-place .name" in BossJobAdapter.CITY_SELECTORS


def test_detail_redirect_is_reported_and_stops_repeated_navigation() -> None:
    reason = BossJobAdapter._detail_redirect_reason(
        "https://www.zhipin.com/job_detail/abc123.html",
        "https://www.zhipin.com/web/geek/jobs?city=101010100",
    )

    assert "被重定向" in reason
    assert (
        BossJobAdapter._detail_redirect_reason(
            "https://www.zhipin.com/job_detail/abc123.html",
            "https://www.zhipin.com/job_detail/abc123.html",
        )
        == ""
    )


def test_job_url_removes_tracking_and_session_parameters() -> None:
    canonical = BossJobAdapter._canonical_job_url(
        "https://www.zhipin.com/job_detail/abc123.html?ka=list&sessionId=secret#top"
    )

    assert canonical == "https://www.zhipin.com/job_detail/abc123.html"


class _ScrollCards:
    def __init__(self, page) -> None:
        self.page = page

    def count(self) -> int:
        return self.page.count


class _ScrollablePage:
    url = "https://www.zhipin.com/web/geek/jobs?query=AI"

    def __init__(self) -> None:
        self.count = 10
        self.scrolls = 0

    @staticmethod
    def title() -> str:
        return "BOSS直聘"

    def locator(self, selector: str):
        if selector == "body":
            return _NoMatchLocator()
        return _ScrollCards(self)

    def evaluate(self, _script: str) -> None:
        self.scrolls += 1
        self.count += 10

    @staticmethod
    def wait_for_timeout(_milliseconds: int) -> None:
        return None


class _DocumentPage:
    url = "https://www.zhipin.com/web/geek/jobs?query=AI"

    def __init__(self, states: list[dict[str, object]]) -> None:
        self.states = states
        self.index = 0

    @staticmethod
    def title() -> str:
        return "BOSS直聘"

    @staticmethod
    def locator(selector: str):
        if selector == "body":
            return _CountLocator(1, "消息 简历 我的 求职")
        return _CountLocator(2)

    def evaluate(self, _script: str) -> dict[str, object]:
        return self.states[min(self.index, len(self.states) - 1)]

    def wait_for_timeout(self, _milliseconds: int) -> None:
        self.index += 1


def test_stable_document_returns_token_without_navigation(monkeypatch) -> None:
    state = {
        "href": _DocumentPage.url,
        "readyState": "complete",
        "timeOrigin": 1234.0,
    }
    page = _DocumentPage([state])
    monkeypatch.setattr(
        BossJobAdapter,
        "DOCUMENT_STABILITY_WINDOW_MILLISECONDS",
        500,
    )

    token = BossJobAdapter._wait_for_stable_document(page)

    assert token == f"1234.0|{_DocumentPage.url}"


def test_continuous_document_replacement_stops_automation(monkeypatch) -> None:
    states = [
        {
            "href": _DocumentPage.url,
            "readyState": "complete",
            "timeOrigin": float(index),
        }
        for index in range(20)
    ]
    page = _DocumentPage(states)
    monkeypatch.setattr(
        BossJobAdapter,
        "DOCUMENT_STABILITY_WINDOW_MILLISECONDS",
        500,
    )
    monkeypatch.setattr(
        BossJobAdapter,
        "DOCUMENT_STABILITY_TIMEOUT_MILLISECONDS",
        1_000,
    )

    with pytest.raises(BossPageUnstable, match="持续刷新"):
        BossJobAdapter._wait_for_stable_document(page)


def test_bounded_security_navigation_can_settle_without_being_called_refresh(
    monkeypatch,
) -> None:
    states = [
        {
            "href": "https://www.zhipin.com/web/passport/zp/security.html",
            "readyState": "complete",
            "timeOrigin": 1.0,
        },
        {
            "href": "https://www.zhipin.com/",
            "readyState": "complete",
            "timeOrigin": 2.0,
        },
        {
            "href": "https://www.zhipin.com/web/geek/jobs?query=AI",
            "readyState": "complete",
            "timeOrigin": 3.0,
        },
    ]
    page = _DocumentPage(states)
    monkeypatch.setattr(
        BossJobAdapter,
        "DOCUMENT_STABILITY_WINDOW_MILLISECONDS",
        500,
    )

    token = BossJobAdapter._wait_for_stable_document(page)

    assert token.endswith("https://www.zhipin.com/web/geek/jobs?query=AI")


def test_document_route_ignores_security_query_token_changes() -> None:
    first = "https://www.zhipin.com/web/geek/jobs?_security_check=one"
    second = "https://www.zhipin.com/web/geek/jobs?_security_check=two"

    assert BossJobAdapter._document_route(first) == BossJobAdapter._document_route(
        second
    )


def test_same_document_security_query_churn_can_settle(monkeypatch) -> None:
    states = [
        {
            "href": (
                "https://www.zhipin.com/web/geek/jobs?query=AI"
                f"&_security_check={index}"
            ),
            "readyState": "complete",
            "timeOrigin": 1234.0,
        }
        for index in range(3)
    ]
    page = _DocumentPage(states)
    monkeypatch.setattr(
        BossJobAdapter,
        "DOCUMENT_STABILITY_WINDOW_MILLISECONDS",
        500,
    )

    token = BossJobAdapter._wait_for_stable_document(page)

    assert token.startswith("1234.0|")
    assert "_security_check=2" in token


def test_same_document_query_update_is_allowed_during_collection() -> None:
    page = _DocumentPage(
        [
            {
                "href": (
                    "https://www.zhipin.com/web/geek/jobs?query=AI"
                    "&_security_check=two"
                ),
                "readyState": "complete",
                "timeOrigin": 1234.0,
            }
        ]
    )

    BossJobAdapter._ensure_same_document(
        page,
        (
            "1234.0|https://www.zhipin.com/web/geek/jobs?query=AI"
            "&_security_check=one"
        ),
    )


def test_unstable_exact_detail_reuses_relevant_current_search_page(monkeypatch) -> None:
    expected = _semantic_target_listing()
    replacement = BrowserJobListing(
        external_id="replacement-token",
        source="BOSS",
        company_name="极智嘉",
        job_title="AI测试开发工程师",
        city="北京",
        salary_text="30-45K·15薪",
        detail_url="https://www.zhipin.com/job_detail/replacement-token.html",
        raw_metadata={"card_text": "AI 自动化测试 质量智能体 Python"},
    )

    class _Page:
        def __init__(self) -> None:
            self.url = "about:blank"
            self.closed = False

        def goto(self, url: str, **_kwargs) -> None:
            self.url = url

        @staticmethod
        def title() -> str:
            return "极智嘉 AI测试开发工程师"

        @staticmethod
        def content() -> str:
            return "<main>极智嘉 AI测试开发工程师 30-45K</main>"

        def close(self) -> None:
            self.closed = True

    class _Context:
        def __init__(self) -> None:
            self.pages: list[_Page] = []

        def new_page(self) -> _Page:
            page = _Page()
            self.pages.append(page)
            return page

    class _ContextManager:
        def __init__(self, context: _Context) -> None:
            self.context = context

        def __enter__(self) -> _Context:
            return self.context

        def __exit__(self, *_args) -> None:
            return None

    class _Runtime:
        def __init__(self) -> None:
            self.context = _Context()

        def open_context(self, _options):
            return _ContextManager(self.context)

        @staticmethod
        def save_html_evidence(*_args) -> str:
            return "replacement-evidence.html"

    runtime = _Runtime()
    adapter = BossJobAdapter(runtime)  # type: ignore[arg-type]
    stability_calls = 0

    def wait_for_stable(page) -> str:
        nonlocal stability_calls
        stability_calls += 1
        if stability_calls == 1:
            raise BossPageUnstable("same-route reload loop")
        return f"2.0|{page.url}"

    related_jd = "负责AI自动化测试、质量智能体、Python脚本与问题根因分析"
    monkeypatch.setattr(adapter, "_wait_for_stable_document", wait_for_stable)
    monkeypatch.setattr(adapter, "_ensure_same_document", lambda *_args: None)
    monkeypatch.setattr(
        adapter,
        "_compatible_replacement_from_current_search_page",
        lambda _page, _listing, _requested_url: replacement,
    )
    monkeypatch.setattr(
        adapter,
        "_find_compatible_replacement_once",
        lambda *_args: pytest.fail("must not open a second search page"),
    )
    monkeypatch.setattr(
        adapter,
        "_body_text",
        lambda _page: (
            "极智嘉 AI测试开发工程师 30-45K AI 自动化测试 "
            "质量智能体 Python 根因分析"
        ),
    )
    monkeypatch.setattr(adapter, "_first_text", lambda *_args: related_jd)

    verified = adapter.verify_job_detail(expected, headless=False)

    assert len(runtime.context.pages) == 1
    assert runtime.context.pages[0].closed is False
    assert verified.external_id == "replacement-token"
    assert verified.raw_metadata[
        "initial_detail_instability_recovered_by_fresh_search"
    ] is True


def test_changed_document_token_stops_collection() -> None:
    page = _DocumentPage(
        [
            {
                "href": _DocumentPage.url,
                "readyState": "complete",
                "timeOrigin": 2000.0,
            }
        ]
    )

    with pytest.raises(BossPageUnstable, match="刷新或跳转"):
        BossJobAdapter._ensure_same_document(
            page,
            f"1000.0|{_DocumentPage.url}",
        )


def test_bounded_scroll_loads_more_cards_without_unbounded_navigation() -> None:
    page = _ScrollablePage()

    BossJobAdapter._load_more_cards(page, maximum_results=35)

    assert page.count >= 30
    assert page.scrolls <= 3


def test_scroll_collection_keeps_jobs_from_virtualized_batches(monkeypatch) -> None:
    page = _ScrollablePage()
    page.count = 2

    def parse_visible_batch(
        cls,
        cards,
        source_page_url,
        source_page_title,
        evidence_path,
        maximum_results,
    ):
        start = cards.page.scrolls * 2
        return [
            BrowserJobListing(
                external_id=f"job-{index}",
                source="BOSS直聘",
                company_name=f"公司{index}",
                job_title=f"岗位{index}",
                detail_url=(
                    "https://www.zhipin.com/job_detail/"
                    f"job-{index}.html"
                ),
                source_page_url=source_page_url,
                source_page_title=source_page_title,
                evidence_path=evidence_path,
            )
            for index in range(start, min(start + 2, maximum_results))
        ]

    monkeypatch.setattr(
        BossJobAdapter,
        "_parse_cards",
        classmethod(parse_visible_batch),
    )

    results = BossJobAdapter._collect_search_results(page, maximum_results=6)

    assert [item.external_id for item in results] == [
        "job-0",
        "job-1",
        "job-2",
        "job-3",
        "job-4",
        "job-5",
    ]
    assert results[-1].raw_metadata["observed_scroll_round"] == 2


def test_scroll_collection_stops_after_repeated_no_progress(monkeypatch) -> None:
    page = _ScrollablePage()
    page.count = 2

    def parse_same_batch(
        cls,
        cards,
        source_page_url,
        source_page_title,
        evidence_path,
        maximum_results,
    ):
        return [
            BrowserJobListing(
                external_id=f"job-{index}",
                source="BOSS直聘",
                company_name=f"公司{index}",
                job_title=f"岗位{index}",
                source_page_url=source_page_url,
                source_page_title=source_page_title,
                evidence_path=evidence_path,
            )
            for index in range(2)
        ]

    monkeypatch.setattr(
        BossJobAdapter,
        "_parse_cards",
        classmethod(parse_same_batch),
    )

    results = BossJobAdapter._collect_search_results(page, maximum_results=100)

    assert len(results) == 2
    assert page.scrolls == BossJobAdapter.NO_PROGRESS_ROUNDS


class _VerificationDetailPage(_VerificationPage):
    closed = False

    @staticmethod
    def goto(*_args, **_kwargs) -> None:
        return None

    @staticmethod
    def wait_for_timeout(_milliseconds: int) -> None:
        return None

    def close(self) -> None:
        self.closed = True


class _VerificationDetailContext:
    def __init__(self) -> None:
        self.page = _VerificationDetailPage()

    def new_page(self):
        return self.page


def test_detail_verification_propagates_and_closes_detail_page() -> None:
    context = _VerificationDetailContext()
    adapter = BossJobAdapter(runtime=object())
    listing = BrowserJobListing(
        external_id="job-1",
        source="BOSS直聘",
        company_name="示例公司",
        job_title="控制工程师",
        detail_url="https://www.zhipin.com/job_detail/job-1.html",
    )

    with pytest.raises(BossVerificationRequired):
        adapter._enrich_details(context, [listing], maximum_details=1)

    assert context.page.closed is True
