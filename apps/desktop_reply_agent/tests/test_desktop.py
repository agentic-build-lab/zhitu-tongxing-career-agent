from __future__ import annotations

import sys
from types import SimpleNamespace

import pytest

from desktop_reply_agent.desktop import (
    ActiveWindowMismatchError,
    ClipboardDesktopSender,
    window_title_matches,
)
from desktop_reply_agent.models import Point


@pytest.mark.parametrize(
    ("title", "keywords", "expected"),
    [
        ("微信", ["微信", "WeChat"], True),
        ("WeChat - Alice", ["wechat"], True),
        ("招聘平台 | 候选人沟通", ["招聘平台"], True),
        ("Notepad", ["微信", "WeChat"], False),
        ("微信", ["", "  "], False),
        ("微信", [], False),
    ],
)
def test_window_title_matches(title: str, keywords: list[str], expected: bool) -> None:
    assert window_title_matches(title, keywords) is expected


def _install_fake_desktop_modules(monkeypatch, active_title: str):
    actions: list[tuple[object, ...]] = []
    clipboard = {"text": "previous clipboard"}

    def copy(text: str) -> None:
        actions.append(("copy", text))
        clipboard["text"] = text

    pyautogui = SimpleNamespace(
        FAILSAFE=False,
        click=lambda x, y: actions.append(("click", x, y)),
        hotkey=lambda *keys: actions.append(("hotkey", *keys)),
        press=lambda key: actions.append(("press", key)),
        getActiveWindowTitle=lambda: active_title,
    )
    pyperclip = SimpleNamespace(
        paste=lambda: clipboard["text"],
        copy=copy,
        PyperclipException=RuntimeError,
    )
    monkeypatch.setitem(sys.modules, "pyautogui", pyautogui)
    monkeypatch.setitem(sys.modules, "pyperclip", pyperclip)
    return actions, clipboard, pyautogui


def test_send_uses_clipboard_and_restores_it_without_real_desktop(monkeypatch) -> None:
    actions, clipboard, pyautogui = _install_fake_desktop_modules(
        monkeypatch,
        active_title="WeChat - Alice",
    )
    sleeps: list[float] = []
    reported_delays: list[float] = []
    sender = ClipboardDesktopSender(
        sleep=sleeps.append,
        random_uniform=lambda minimum, maximum: (minimum + maximum) / 2,
    )

    sender.send(
        text="  好的，明天见  ",
        input_point=Point(320, 720),
        window_title_keywords=["wechat"],
        send_hotkey="ctrl+enter",
        delay_min_seconds=2,
        delay_max_seconds=6,
        on_delay=reported_delays.append,
        before_click=lambda: actions.append(("guard",)),
    )

    assert reported_delays == [4]
    assert sleeps == [4, 0.15, 0.10]
    assert actions == [
        ("guard",),
        ("click", 320, 720),
        ("copy", "好的，明天见"),
        ("hotkey", "ctrl", "v"),
        ("hotkey", "ctrl", "enter"),
        ("copy", "previous clipboard"),
    ]
    assert clipboard["text"] == "previous clipboard"
    assert pyautogui.FAILSAFE is True


def test_send_stops_before_clipboard_when_active_window_does_not_match(
    monkeypatch,
) -> None:
    actions, clipboard, _ = _install_fake_desktop_modules(
        monkeypatch,
        active_title="Notepad",
    )
    sender = ClipboardDesktopSender(
        sleep=lambda _seconds: None,
        random_uniform=lambda _minimum, _maximum: 0,
    )

    with pytest.raises(ActiveWindowMismatchError):
        sender.send(
            text="do not send",
            input_point=Point(10, 20),
            window_title_keywords=["WeChat"],
            send_hotkey="enter",
            delay_min_seconds=0,
            delay_max_seconds=0,
        )

    assert actions == []
    assert clipboard["text"] == "previous clipboard"


def test_send_rechecks_window_after_paste_before_pressing_send(monkeypatch) -> None:
    actions, clipboard, pyautogui = _install_fake_desktop_modules(
        monkeypatch,
        active_title="WeChat - Alice",
    )
    titles = iter(["WeChat - Alice", "WeChat - Alice", "Notepad"])
    pyautogui.getActiveWindowTitle = lambda: next(titles)
    sender = ClipboardDesktopSender(
        sleep=lambda _seconds: None,
        random_uniform=lambda _minimum, _maximum: 0,
    )

    with pytest.raises(ActiveWindowMismatchError):
        sender.send(
            text="这条消息不能发送到错误窗口",
            input_point=Point(320, 720),
            window_title_keywords=["WeChat"],
            send_hotkey="enter",
            delay_min_seconds=0,
            delay_max_seconds=0,
        )

    assert ("press", "enter") not in actions
    assert clipboard["text"] == "previous clipboard"
