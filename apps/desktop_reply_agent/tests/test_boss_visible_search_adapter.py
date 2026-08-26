from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path

from desktop_reply_agent.boss_desktop_execution import DesktopElement, DesktopSnapshot
from desktop_reply_agent.boss_visible_search_adapter import (
    BossVisibleSearchAdapter,
    _remote_requirement_matches,
    _search_shell_visible,
    decode_boss_private_digits,
)
from desktop_reply_agent.browser_automation import BrowserRuntime
from desktop_reply_agent.job_listing_status import NEEDS_LIVE_VERIFICATION
from desktop_reply_agent.job_source_adapter import JobDiscoveryRequest


def test_private_salary_digits_are_decoded_without_touching_other_text() -> None:
    assert decode_boss_private_digits("\ue033\ue031-\ue034\ue031K·\ue032\ue036薪") == (
        "20-30K·15薪"
    )


def test_online_part_time_query_requires_an_explicit_remote_card_marker() -> None:
    url = "https://www.zhipin.com/web/geek/jobs?query=线上兼职%20AI开发"

    assert _remote_requirement_matches("AI开发工程师 兼职 北京", url) is False
    assert _remote_requirement_matches("AI开发工程师 线上兼职 全国", url) is True


def test_stable_search_shell_without_remote_marker_is_an_empty_remote_result(
    tmp_path: Path,
    monkeypatch,
) -> None:
    target = (
        "https://www.zhipin.com/web/geek/jobs?"
        "query=远程办公%20AI解决方案工程师&city=100010000"
    )
    labels = (
        "搜索职位、公司",
        "职位类型",
        "求职类型",
        "薪资待遇",
        "工作经验",
        "学历要求",
        "AI应用工程师",
        "北京",
    )
    snapshot = DesktopSnapshot(
        window_title="全国招聘 - BOSS直聘 - Google Chrome",
        window_handle=1,
        left=0,
        top=0,
        right=1920,
        bottom=1080,
        elements=tuple(
            DesktopElement(
                name=label,
                control_type="Text",
                left=100,
                top=100 + index * 30,
                right=700,
                bottom=125 + index * 30,
            )
            for index, label in enumerate(labels)
        ),
    )

    class _Backend:
        def wait_for_snapshot(self, timeout_seconds: float = 30.0) -> DesktopSnapshot:
            return snapshot

        def snapshot(self) -> DesktopSnapshot:
            return snapshot

        def click(self, _snapshot: DesktopSnapshot, _element: DesktopElement) -> None:
            raise AssertionError("stable remote-empty shell must not be clicked")

        def accessible_text(self, _snapshot: DesktopSnapshot) -> tuple[str, ...]:
            return labels

        def current_url(self, _snapshot: DesktopSnapshot) -> str:
            return target

        def hyperlink_value(
            self,
            _snapshot: DesktopSnapshot,
            _element: DesktopElement,
        ) -> str:
            return ""

    @contextmanager
    def _session(_url: str):
        yield object()

    ticks = iter((100.0, 102.0))
    monkeypatch.setattr(
        "desktop_reply_agent.boss_visible_search_adapter.time.monotonic",
        lambda: next(ticks),
    )
    adapter = BossVisibleSearchAdapter(
        BrowserRuntime(tmp_path / "browser"),
        backend_factory=_Backend,
        session_factory=_session,
        sleep=lambda _seconds: None,
        semantic_wait_seconds=1,
    )

    listings = adapter.discover(
        JobDiscoveryRequest(
            url=target,
            adapter_id="boss_jobs",
            headless=False,
            maximum_results=10,
        )
    )

    assert listings == []
    assert _search_shell_visible(labels) is True
    evidence = list(
        (tmp_path / "browser" / "evidence").glob(
            "boss_visible_search_no_eligible_remote_*.txt"
        )
    )
    assert len(evidence) == 1


def test_visible_search_extracts_bound_cards_without_clicking_or_typing(
    tmp_path: Path,
) -> None:
    target = (
        "https://www.zhipin.com/web/geek/jobs?"
        "query=AI%20Agent&city=101010100"
    )
    card = DesktopElement(
        name=(
            "AI Agent工程师\ue033\ue031-\ue034\ue031K·\ue032\ue036薪"
            "1-3年本科示例科技北京·海淀区·中关村"
        ),
        control_type="ListItem",
        left=100,
        top=500,
        right=650,
        bottom=700,
    )
    title_link = DesktopElement(
        name="AI Agent工程师",
        control_type="Hyperlink",
        left=130,
        top=520,
        right=400,
        bottom=555,
    )
    company_link = DesktopElement(
        name="示例科技",
        control_type="Hyperlink",
        left=130,
        top=650,
        right=260,
        bottom=685,
    )
    fillers = tuple(
        DesktopElement(
            name=f"filler-{index}",
            control_type="Text",
            left=800,
            top=300 + index,
            right=900,
            bottom=301 + index,
        )
        for index in range(5)
    )
    snapshot = DesktopSnapshot(
        window_title="北京招聘 - BOSS直聘 - Google Chrome",
        window_handle=1,
        left=0,
        top=0,
        right=1920,
        bottom=1080,
        elements=(card, title_link, company_link, *fillers),
    )

    class _Backend:
        def wait_for_snapshot(self, timeout_seconds: float = 30.0) -> DesktopSnapshot:
            return snapshot

        def snapshot(self) -> DesktopSnapshot:
            return snapshot

        def click(self, _snapshot: DesktopSnapshot, _element: DesktopElement) -> None:
            raise AssertionError("a populated search page must not be clicked")

        def accessible_text(self, _snapshot: DesktopSnapshot) -> tuple[str, ...]:
            return tuple(element.name for element in snapshot.elements)

        def current_url(self, _snapshot: DesktopSnapshot) -> str:
            return target

        def hyperlink_value(
            self,
            _snapshot: DesktopSnapshot,
            element: DesktopElement,
        ) -> str:
            if element is title_link:
                return "https://www.zhipin.com/job_detail/abc123.html"
            return ""

    @contextmanager
    def _session(_url: str):
        yield object()

    adapter = BossVisibleSearchAdapter(
        BrowserRuntime(tmp_path / "browser"),
        backend_factory=_Backend,
        session_factory=_session,
        sleep=lambda _seconds: None,
    )
    listings = adapter.discover(
        JobDiscoveryRequest(
            url=target,
            adapter_id="boss_jobs",
            headless=False,
            maximum_results=10,
        )
    )

    assert len(listings) == 1
    listing = listings[0]
    assert listing.external_id == "abc123"
    assert listing.company_name == "示例科技"
    assert listing.job_title == "AI Agent工程师"
    assert listing.salary_text == "20-30K·15薪"
    assert listing.city == "北京"
    assert listing.listing_status == NEEDS_LIVE_VERIFICATION
    assert listing.raw_metadata["visible_search_card"] is True


def test_sparse_shell_waits_for_same_page_without_reloading(tmp_path: Path) -> None:
    target = "https://www.zhipin.com/web/geek/jobs?query=AI%20Agent"
    sparse = DesktopSnapshot(
        window_title="Google Chrome",
        window_handle=1,
        left=0,
        top=0,
        right=1920,
        bottom=1080,
        elements=(
            DesktopElement(
                name="loading",
                control_type="Text",
                left=0,
                top=0,
                right=10,
                bottom=10,
            ),
        ),
    )
    card = DesktopElement(
        name="远程 AI Agent工程师20-30K示例科技北京",
        control_type="ListItem",
        left=100,
        top=500,
        right=650,
        bottom=700,
    )
    title_link = DesktopElement(
        name="远程 AI Agent工程师",
        control_type="Hyperlink",
        left=130,
        top=520,
        right=400,
        bottom=555,
    )
    company_link = DesktopElement(
        name="示例科技",
        control_type="Hyperlink",
        left=130,
        top=650,
        right=260,
        bottom=685,
    )
    fillers = tuple(
        DesktopElement(
            name=f"filler-{index}",
            control_type="Text",
            left=800,
            top=300 + index,
            right=900,
            bottom=301 + index,
        )
        for index in range(5)
    )
    populated = DesktopSnapshot(
        window_title="北京招聘 - BOSS直聘 - Google Chrome",
        window_handle=1,
        left=0,
        top=0,
        right=1920,
        bottom=1080,
        elements=(card, title_link, company_link, *fillers),
    )

    class _Backend:
        snapshot_count = 0

        def wait_for_snapshot(self, timeout_seconds: float = 30.0) -> DesktopSnapshot:
            return sparse

        def snapshot(self) -> DesktopSnapshot:
            self.snapshot_count += 1
            return populated

        def click(self, _snapshot: DesktopSnapshot, _element: DesktopElement) -> None:
            raise AssertionError("sparse shell recovery must not click reload")

        def accessible_text(self, _snapshot: DesktopSnapshot) -> tuple[str, ...]:
            return tuple(element.name for element in populated.elements)

        def current_url(self, _snapshot: DesktopSnapshot) -> str:
            return target

        def hyperlink_value(
            self,
            _snapshot: DesktopSnapshot,
            element: DesktopElement,
        ) -> str:
            if element is title_link:
                return "https://www.zhipin.com/job_detail/remote-agent.html"
            return ""

    @contextmanager
    def _session(_url: str):
        yield object()

    backend = _Backend()
    adapter = BossVisibleSearchAdapter(
        BrowserRuntime(tmp_path / "browser"),
        backend_factory=lambda: backend,
        session_factory=_session,
        sleep=lambda _seconds: None,
    )

    listings = adapter.discover(
        JobDiscoveryRequest(
            url=target,
            adapter_id="boss_jobs",
            headless=False,
            maximum_results=10,
        )
    )

    assert backend.snapshot_count == 1
    assert [item.external_id for item in listings] == ["remote-agent"]
