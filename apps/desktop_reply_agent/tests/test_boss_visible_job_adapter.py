from __future__ import annotations

from contextlib import contextmanager
from dataclasses import replace

import pytest

import desktop_reply_agent.boss_visible_job_adapter as visible_job_adapter_module
from desktop_reply_agent.boss_desktop_execution import (
    BossDesktopBindingMismatch,
    BossDesktopLoginRequired,
    DesktopElement,
    DesktopSnapshot,
)
from desktop_reply_agent.boss_visible_job_adapter import (
    BossVisibleJobAdapter,
    _company_visible_on_exact_page,
    extract_visible_jd,
    extract_visible_recruiter,
)
from desktop_reply_agent.browser_automation import BrowserRuntime
from desktop_reply_agent.job_source_adapter import BrowserJobListing


def _snapshot(*names: str) -> DesktopSnapshot:
    return DesktopSnapshot(
        window_title="「AI初级应用开发工程师招聘」_北京嗨你好中文科技招聘-BOSS直聘",
        window_handle=101,
        left=0,
        top=0,
        right=1200,
        bottom=900,
        elements=tuple(
            DesktopElement(
                name=name,
                control_type="Text",
                left=400,
                top=100 + index * 40,
                right=1100,
                bottom=130 + index * 40,
            )
            for index, name in enumerate(names)
        ),
    )


class _Backend:
    def __init__(self, snapshot: DesktopSnapshot, values: tuple[str, ...], url: str) -> None:
        self.value = snapshot
        self.values = values
        self.url = url

    def wait_for_snapshot(self, timeout_seconds: float = 30.0) -> DesktopSnapshot:
        return self.value

    def snapshot(self) -> DesktopSnapshot:
        return self.value

    def accessible_text(self, snapshot: DesktopSnapshot) -> tuple[str, ...]:
        return self.values

    def current_url(self, snapshot: DesktopSnapshot) -> str:
        return self.url


@contextmanager
def _session(_url: str):
    yield object()


def _listing() -> BrowserJobListing:
    return BrowserJobListing(
        external_id="a4f93e6f809d50f60nZ42Ni6F1dV",
        source="BOSS直聘",
        company_name="北京嗨你好中文科技有限公司",
        job_title="AI初级应用开发工程师",
        city="北京",
        salary_text="15-25K",
        detail_url=(
            "https://www.zhipin.com/job_detail/"
            "a4f93e6f809d50f60nZ42Ni6F1dV.html"
        ),
        listing_status="needs_live_verification",
    )


def _values(action: str = "立即沟通") -> tuple[str, ...]:
    return (
        "AI初级应用开发工程师",
        "北京嗨你好中文科技",
        "15-25K",
        "职位描述",
        "根据项目需求进行大模型应用开发，优化模型性能，构建本地知识库并开发智能体。",
        "负责应用测试、效果评估、问题定位和持续迭代，能够使用Python完成工程实现与交付。",
        "工作地址",
        "北京海淀区苏州桥",
        action,
    )


def test_extract_visible_jd_is_bounded_by_job_address() -> None:
    text = extract_visible_jd(_values())

    assert text.startswith("职位描述")
    assert "构建本地知识库" in text
    assert "工作地址" not in text
    assert "立即沟通" not in text


def test_extract_visible_recruiter_requires_explicit_activity_pair() -> None:
    assert extract_visible_recruiter(("关先生 3月内活跃", "hr")) == (
        "关先生",
        "3月内活跃",
    )
    assert extract_visible_recruiter(("王女士 2周内活跃", "HRBP高级经理")) == (
        "王女士",
        "2周内活跃",
    )
    assert extract_visible_recruiter(("李晓兵", "刚刚活跃", "创始人")) == (
        "李晓兵",
        "刚刚活跃",
    )
    assert extract_visible_recruiter(("李先生 在线", "高级架构师")) == (
        "李先生",
        "在线",
    )
    assert extract_visible_recruiter(("张女士 3日内活跃", "HR.招聘专员")) == (
        "张女士",
        "3日内活跃",
    )
    assert extract_visible_recruiter(("马女士", "HR")) == ("马女士", "")
    assert extract_visible_recruiter(("王女士", "HRBP高级经理")) == ("王女士", "")


def test_visible_adapter_verifies_exact_job_without_cdp(tmp_path) -> None:
    backend = _Backend(
        _snapshot(*_values()),
        _values(),
        _listing().detail_url,
    )
    adapter = BossVisibleJobAdapter(
        BrowserRuntime(tmp_path / "browser"),
        backend_factory=lambda: backend,
        session_factory=_session,
        sleep=lambda _seconds: None,
    )

    verified = adapter.verify_job_detail(_listing(), headless=False)

    assert "构建本地知识库" in verified.jd_text
    assert verified.raw_metadata["visible_desktop_exact_verification"] is True
    assert verified.raw_metadata["cdp_attached"] is False
    assert verified.raw_metadata["new_contact_available"] is True
    assert verified.raw_metadata["already_contacted"] is False
    assert verified.evidence_path.endswith(".txt")


def test_visible_adapter_accepts_two_character_company_from_semantic_row(
    tmp_path,
) -> None:
    listing = replace(_listing(), company_name="百度")
    values = (*_values(), "百度", "公司名称百度在线网络技术（北京）有限公司")
    backend = _Backend(
        replace(
            _snapshot(*values),
            window_title="「AI初级应用开发工程师招聘」_百度招聘-BOSS直聘",
        ),
        values,
        listing.detail_url,
    )
    adapter = BossVisibleJobAdapter(
        BrowserRuntime(tmp_path / "browser"),
        backend_factory=lambda: backend,
        session_factory=_session,
        sleep=lambda _seconds: None,
    )

    verified = adapter.verify_job_detail(listing, headless=False)

    assert verified.raw_metadata["visible_desktop_exact_verification"] is True
    assert _company_visible_on_exact_page(("百度",), "百度") is True
    assert (
        _company_visible_on_exact_page(
            ("负责百度相关模型的评测与优化",),
            "百度",
        )
        is False
    )


def test_visible_adapter_recovers_one_transient_accessibility_read(tmp_path) -> None:
    class TransientBackend(_Backend):
        def __init__(self) -> None:
            super().__init__(
                _snapshot(*_values()),
                _values(),
                _listing().detail_url,
            )
            self.read_count = 0

        def accessible_text(self, snapshot: DesktopSnapshot) -> tuple[str, ...]:
            self.read_count += 1
            if self.read_count == 1:
                raise RuntimeError("transient UIA window transition")
            return super().accessible_text(snapshot)

    backend = TransientBackend()
    adapter = BossVisibleJobAdapter(
        BrowserRuntime(tmp_path / "browser"),
        backend_factory=lambda: backend,
        session_factory=_session,
        sleep=lambda _seconds: None,
    )

    verified = adapter.verify_job_detail(_listing(), headless=False)

    assert verified.raw_metadata["visible_desktop_exact_verification"] is True
    assert backend.read_count == 2


def test_visible_adapter_saves_recruiter_from_exact_job_page(tmp_path) -> None:
    values = (*_values(), "李晓兵 刚刚活跃", "创始人")
    backend = _Backend(_snapshot(*values), values, _listing().detail_url)
    adapter = BossVisibleJobAdapter(
        BrowserRuntime(tmp_path / "browser"),
        backend_factory=lambda: backend,
        session_factory=_session,
        sleep=lambda _seconds: None,
    )

    verified = adapter.verify_job_detail(_listing())

    assert verified.recruiter_name == "李晓兵"
    assert verified.recruiter_activity_text == "刚刚活跃"
    assert verified.recruiter_activity_source == "boss_visible_exact_job_page"


def test_visible_adapter_records_existing_contact_for_duplicate_gate(tmp_path) -> None:
    backend = _Backend(
        _snapshot(*_values("继续沟通")),
        _values("继续沟通"),
        _listing().detail_url,
    )
    adapter = BossVisibleJobAdapter(
        BrowserRuntime(tmp_path / "browser"),
        backend_factory=lambda: backend,
        session_factory=_session,
        sleep=lambda _seconds: None,
    )

    verified = adapter.verify_job_detail(_listing())

    assert verified.raw_metadata["already_contacted"] is True
    assert verified.raw_metadata["new_contact_available"] is False


def test_visible_adapter_records_closed_job_without_contact_button(tmp_path) -> None:
    values = _values("职位已关闭")
    backend = _Backend(
        _snapshot(*values),
        values,
        "https://www.zhipin.com/web/geek/job?ka=header-job",
    )
    adapter = BossVisibleJobAdapter(
        BrowserRuntime(tmp_path / "browser"),
        backend_factory=lambda: backend,
        session_factory=_session,
        sleep=lambda _seconds: None,
    )

    verified = adapter.verify_job_detail(_listing())

    assert verified.listing_status != "active_public"
    assert verified.raw_metadata["new_contact_available"] is False
    assert verified.raw_metadata["already_contacted"] is False


def test_visible_adapter_uses_canonical_launch_target_when_uia_hides_url(tmp_path) -> None:
    backend = _Backend(
        _snapshot(*_values()),
        _values(),
        "",
    )
    adapter = BossVisibleJobAdapter(
        BrowserRuntime(tmp_path / "browser"),
        backend_factory=lambda: backend,
        session_factory=_session,
        sleep=lambda _seconds: None,
    )

    verified = adapter.verify_job_detail(_listing())

    assert verified.detail_url == _listing().detail_url
    assert verified.raw_metadata["exact_url_readback"] is False
    assert verified.raw_metadata["launch_target_fallback"] is True
    assert (
        verified.raw_metadata["binding_evidence"]
        == "canonical_launch_target+window_title+company+salary+jd+action"
    )


def test_visible_adapter_accepts_same_origin_spa_container_without_other_job_id(
    tmp_path,
) -> None:
    container_url = "https://www.zhipin.com/web/geek/job?ka=header-job"
    backend = _Backend(
        _snapshot(*_values()),
        _values(),
        container_url,
    )
    adapter = BossVisibleJobAdapter(
        BrowserRuntime(tmp_path / "browser"),
        backend_factory=lambda: backend,
        session_factory=_session,
        sleep=lambda _seconds: None,
    )

    verified = adapter.verify_job_detail(_listing())

    assert verified.detail_url == _listing().detail_url
    assert verified.raw_metadata["exact_url_readback"] is False
    assert verified.raw_metadata["observed_container_url"] == container_url
    assert (
        verified.raw_metadata["binding_evidence"]
        == "canonical_launch_target+boss_container+window_title+company+salary+jd+action"
    )


def test_visible_adapter_rejects_off_origin_container_fallback(tmp_path) -> None:
    ticks = iter((100.0, 102.0))
    backend = _Backend(
        _snapshot(*_values()),
        _values(),
        "https://example.com/web/geek/job",
    )
    adapter = BossVisibleJobAdapter(
        BrowserRuntime(tmp_path / "browser"),
        backend_factory=lambda: backend,
        session_factory=_session,
        sleep=lambda _seconds: None,
        timeout_seconds=1,
    )

    original_monotonic = visible_job_adapter_module.time.monotonic
    visible_job_adapter_module.time.monotonic = lambda: next(ticks)
    try:
        with pytest.raises(BossDesktopBindingMismatch, match="url=False"):
            adapter.verify_job_detail(_listing())
    finally:
        visible_job_adapter_module.time.monotonic = original_monotonic


def test_visible_adapter_rejects_headless_before_opening_window(tmp_path) -> None:
    opened = False

    @contextmanager
    def session(_url: str):
        nonlocal opened
        opened = True
        yield object()

    adapter = BossVisibleJobAdapter(
        BrowserRuntime(tmp_path / "browser"),
        backend_factory=lambda: _Backend(_snapshot(), (), ""),
        session_factory=session,
    )

    with pytest.raises(BossDesktopBindingMismatch, match="禁止无头模式"):
        adapter.verify_job_detail(_listing(), headless=True)

    assert opened is False


def test_visible_adapter_rejects_redirect_to_other_job(tmp_path) -> None:
    backend = _Backend(
        _snapshot(*_values()),
        _values(),
        "https://www.zhipin.com/job_detail/other.html",
    )
    adapter = BossVisibleJobAdapter(
        BrowserRuntime(tmp_path / "browser"),
        backend_factory=lambda: backend,
        session_factory=_session,
        sleep=lambda _seconds: None,
    )

    with pytest.raises(BossDesktopBindingMismatch, match="其他岗位"):
        adapter.verify_job_detail(_listing())


def test_visible_adapter_stops_on_login_before_reading_jd(tmp_path) -> None:
    backend = _Backend(
        _snapshot("请先登录", "手机号登录"),
        ("请先登录", "手机号登录"),
        "https://www.zhipin.com/web/user/?ka=header-login",
    )
    adapter = BossVisibleJobAdapter(
        BrowserRuntime(tmp_path / "browser"),
        backend_factory=lambda: backend,
        session_factory=_session,
        sleep=lambda _seconds: None,
    )

    with pytest.raises(BossDesktopLoginRequired):
        adapter.verify_job_detail(_listing())


def test_visible_adapter_timeout_records_exact_missing_bindings(
    tmp_path,
    monkeypatch,
) -> None:
    ticks = iter((100.0, 102.0))
    monkeypatch.setattr(visible_job_adapter_module.time, "monotonic", lambda: next(ticks))
    runtime = BrowserRuntime(tmp_path / "browser")
    values = (_listing().job_title,)
    backend = _Backend(
        replace(_snapshot(*values), window_title=_listing().job_title),
        values,
        _listing().detail_url,
    )
    adapter = BossVisibleJobAdapter(
        runtime,
        backend_factory=lambda: backend,
        session_factory=_session,
        sleep=lambda _seconds: None,
        timeout_seconds=1,
    )

    with pytest.raises(BossDesktopBindingMismatch) as error:
        adapter.verify_job_detail(_listing())

    message = str(error.value)
    assert "job_title=True" in message
    assert "company=False" in message
    assert "jd=False" in message
    assert "action=False" in message
    assert "url=True" in message
    evidence = list(runtime.evidence_directory.glob("boss_visible_exact_detail_failure_*.txt"))
    assert len(evidence) == 1
    assert _listing().job_title in evidence[0].read_text(encoding="utf-8")


def test_visible_adapter_timeout_treats_non_url_address_text_as_mismatch(
    tmp_path,
    monkeypatch,
) -> None:
    ticks = iter((100.0, 102.0))
    monkeypatch.setattr(visible_job_adapter_module.time, "monotonic", lambda: next(ticks))
    runtime = BrowserRuntime(tmp_path / "browser")
    values = _values()
    backend = _Backend(
        _snapshot(*values),
        values,
        "Search Google or type a URL",
    )
    adapter = BossVisibleJobAdapter(
        runtime,
        backend_factory=lambda: backend,
        session_factory=_session,
        sleep=lambda _seconds: None,
        timeout_seconds=1,
    )

    with pytest.raises(BossDesktopBindingMismatch) as error:
        adapter.verify_job_detail(_listing())

    assert "url=False" in str(error.value)
    evidence = list(runtime.evidence_directory.glob("boss_visible_exact_detail_failure_*.txt"))
    assert len(evidence) == 1
