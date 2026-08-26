from __future__ import annotations

from dataclasses import dataclass, field

import pytest

from desktop_reply_agent.config import ChatProfile
from desktop_reply_agent.desktop_navigation import (
    DesktopConversationNavigator,
    NavigationError,
)
from desktop_reply_agent.models import OcrToken


@dataclass
class FakeWindow:
    _hWnd: int = 1
    isMinimized: bool = False
    activated: bool = False

    def activate(self) -> None:
        self.activated = True

    def restore(self) -> None:
        self.isMinimized = False


@dataclass
class FakeDesktop:
    window: FakeWindow = field(default_factory=FakeWindow)
    actions: list[tuple] = field(default_factory=list)

    def getWindowsWithTitle(self, _title: str):
        return [self.window]

    def click(self, x: int, y: int) -> None:
        self.actions.append(("click", x, y))

    def hotkey(self, *keys: str) -> None:
        self.actions.append(("hotkey", *keys))


@dataclass
class FakeClipboard:
    value: str = "old"

    def paste(self) -> str:
        return self.value

    def copy(self, value: str) -> None:
        self.value = value


class FakeCapture:
    def capture(self, _region):
        return "search-results"


class FakeOcr:
    def __init__(self, tokens):
        self.tokens = tokens

    def recognize(self, _image):
        return self.tokens


def test_navigator_searches_and_clicks_exact_ocr_result() -> None:
    desktop = FakeDesktop()
    clipboard = FakeClipboard()
    profile = ChatProfile()
    navigator = DesktopConversationNavigator(
        FakeCapture(),
        FakeOcr(
            [
                OcrToken("搜索网络结果", 0.99, 20, 20, 150, 40),
                OcrToken("磊", 0.99, 45, 65, 75, 90),
            ]
        ),
        sleep=lambda _seconds: None,
        pyautogui_module=desktop,
        clipboard_module=clipboard,
    )

    navigator.open_contact(profile, "磊")

    assert desktop.window.activated is True
    assert desktop.actions[-1] == (
        "click",
        profile.search_results_region.x + 60,
        profile.search_results_region.y + 77,
    )
    assert clipboard.value == "old"


def test_navigator_stops_when_contact_is_not_found() -> None:
    navigator = DesktopConversationNavigator(
        FakeCapture(),
        FakeOcr([]),
        sleep=lambda _seconds: None,
        pyautogui_module=FakeDesktop(),
        clipboard_module=FakeClipboard(),
    )

    with pytest.raises(NavigationError, match="没有识别到"):
        navigator.open_contact(ChatProfile(), "妈妈")


def test_group_navigation_prefers_exact_result_below_group_heading() -> None:
    matches = DesktopConversationNavigator._filter_by_result_section(
        [
            OcrToken("爱满家庭", 0.99, 20, 40, 120, 60),
            OcrToken("爱满家庭", 0.99, 20, 180, 120, 205),
        ],
        [
            OcrToken("群聊", 0.99, 10, 140, 60, 160),
            OcrToken("爱满家庭", 0.99, 20, 40, 120, 60),
            OcrToken("爱满家庭", 0.99, 20, 180, 120, 205),
        ],
        "group",
    )
    assert [item.top for item in matches] == [180]


def test_direct_navigation_excludes_exact_name_inside_group_section() -> None:
    direct_candidate = OcrToken("包含:磊", 0.90, 20, 100, 100, 125)
    group_candidate = OcrToken("磊", 0.99, 20, 350, 60, 375)
    matches = DesktopConversationNavigator._filter_by_result_section(
        [group_candidate, direct_candidate],
        [
            direct_candidate,
            OcrToken("群聊", 0.99, 10, 300, 60, 325),
            group_candidate,
        ],
        "direct",
    )
    assert matches == [direct_candidate]


def test_direct_navigation_uses_contact_section_row_when_green_name_is_missed() -> None:
    most_used = OcrToken("包含:磊", 0.90, 20, 100, 100, 125)
    group_candidate = OcrToken("磊", 0.99, 20, 350, 60, 375)
    matches = DesktopConversationNavigator._filter_by_result_section(
        [group_candidate, most_used],
        [
            most_used,
            OcrToken("联系", 0.99, 0, 158, 40, 182),
            OcrToken("群聊", 0.99, 0, 305, 40, 325),
            group_candidate,
        ],
        "direct",
    )
    assert len(matches) == 1
    assert 182 < (matches[0].top + matches[0].bottom) // 2 < 305


def test_direct_navigation_does_not_trust_single_match_inside_group_section() -> None:
    group_candidate = OcrToken("磊", 0.99, 20, 350, 60, 375)
    matches = DesktopConversationNavigator._filter_by_result_section(
        [group_candidate],
        [
            OcrToken("联系", 0.99, 0, 158, 40, 182),
            OcrToken("群聊", 0.99, 0, 305, 40, 325),
            group_candidate,
        ],
        "direct",
    )
    assert len(matches) == 1
    assert 182 < (matches[0].top + matches[0].bottom) // 2 < 305
