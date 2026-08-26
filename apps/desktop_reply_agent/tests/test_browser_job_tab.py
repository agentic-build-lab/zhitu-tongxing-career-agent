from __future__ import annotations

from desktop_reply_agent.browser_job_tab import BrowserJobTab


class _FakeFrame:
    def __init__(self) -> None:
        self.callback = None
        self.cancelled: list[object] = []

    def after(self, _milliseconds: int, callback):
        self.callback = callback
        return "timer-1"

    def after_cancel(self, timer_id: object) -> None:
        self.cancelled.append(timer_id)


class _FakeWidget:
    def __init__(self) -> None:
        self.options = {}

    def configure(self, **kwargs) -> None:
        self.options.update(kwargs)


class _FakeTextVariable:
    def __init__(self, value: str = "") -> None:
        self.value = value

    def set(self, value: str) -> None:
        self.value = value

    def get(self) -> str:
        return self.value


def test_stale_discovery_timer_cannot_run_after_generation_changes() -> None:
    tab = BrowserJobTab.__new__(BrowserJobTab)
    tab.frame = _FakeFrame()
    tab.broad_discovery_active = True
    tab.collection_session_running = False
    tab._broad_discovery_generation = 4
    tab._broad_discovery_timer_id = None
    calls: list[int] = []
    tab._run_next_broad_discovery_task = lambda generation=None: calls.append(
        int(generation)
    )

    tab._schedule_next_broad_discovery_task(4)
    stale_callback = tab.frame.callback
    tab._invalidate_broad_discovery_run()
    assert stale_callback is not None
    stale_callback()

    assert tab.frame.cancelled == ["timer-1"]
    assert calls == []


def test_closing_login_window_requires_successful_probe_before_clearing_pause() -> None:
    tab = BrowserJobTab.__new__(BrowserJobTab)
    tab.login_session_running = True
    tab.verification_required = True
    tab.manual_probe_allowed = False
    tab.login_button = _FakeWidget()
    tab.collect_button = _FakeWidget()
    tab.status_variable = _FakeTextVariable()

    tab._finish_login_session()

    assert tab.login_session_running is False
    assert tab.verification_required is True
    assert tab.manual_probe_allowed is True
    assert tab.collect_button.options["state"] == "normal"
    assert "手动点击一次" in tab.status_variable.value


def test_legacy_desktop_owner_login_entry_is_retired_and_never_starts(
    monkeypatch,
) -> None:
    calls: list[str] = []

    class _Runtime:
        def run_login_session(self, *_args, **_kwargs) -> None:
            calls.append("browser")

    class _BossAccess:
        def reserve(self, **_kwargs):
            calls.append("lease")
            raise AssertionError("legacy desktop must not reserve a BOSS lease")

    tab = BrowserJobTab.__new__(BrowserJobTab)
    tab.runtime = _Runtime()
    tab.boss_access = _BossAccess()
    tab.status_variable = _FakeTextVariable()
    dialogs: list[tuple[str, str]] = []
    monkeypatch.setattr(
        "desktop_reply_agent.browser_job_tab.messagebox.showinfo",
        lambda title, detail: dialogs.append((title, detail)),
    )

    tab._open_login_window()

    assert calls == []
    assert dialogs
    assert "已退役" in dialogs[0][0]
    assert "网页安全中心" in tab.status_variable.value


def test_boss_request_restores_platform_url_when_field_is_empty() -> None:
    from desktop_reply_agent.boss_job_adapter import BossJobAdapter

    tab = BrowserJobTab.__new__(BrowserJobTab)
    adapter = BossJobAdapter()
    tab.url_variable = _FakeTextVariable("")
    tab.city_variable = _FakeTextVariable("北京｜101010100")

    assert tab._resolved_url(adapter) == (
        "https://www.zhipin.com/web/geek/jobs?city=101010100"
    )
    assert tab.url_variable.value.endswith("city=101010100")


def test_switching_city_updates_boss_url_without_manual_input() -> None:
    from desktop_reply_agent.boss_job_adapter import BossJobAdapter

    tab = BrowserJobTab.__new__(BrowserJobTab)
    adapter = BossJobAdapter()
    tab.adapters = {"BOSS直聘（真实平台）": adapter}
    tab.adapter_variable = _FakeTextVariable("BOSS直聘（真实平台）")
    tab.url_variable = _FakeTextVariable("")
    tab.keyword_variable = _FakeTextVariable("AI Agent")
    tab.city_variable = _FakeTextVariable("上海｜101020100")
    tab.status_variable = _FakeTextVariable()

    tab._city_changed()

    assert "query=AI+Agent" in tab.url_variable.value
    assert "city=101020100" in tab.url_variable.value
