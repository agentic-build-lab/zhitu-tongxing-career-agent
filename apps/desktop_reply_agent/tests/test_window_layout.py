from __future__ import annotations

from dataclasses import dataclass

import pytest

from desktop_reply_agent.config import ChatProfile
from desktop_reply_agent.models import Point, Rect
from desktop_reply_agent.window_layout import WindowLayoutError, WindowLayoutResolver


@dataclass
class FakeWindow:
    left: int
    top: int
    width: int
    height: int
    _hWnd: int = 1
    isMinimized: bool = False
    activated: bool = False

    def activate(self) -> None:
        self.activated = True

    def restore(self) -> None:
        self.isMinimized = False


class FakeDesktop:
    def __init__(self, windows):
        self.windows = windows

    def getWindowsWithTitle(self, _title):
        return self.windows


def test_relative_layout_follows_moved_and_resized_window() -> None:
    profile = ChatProfile(
        window_relative_coordinates=True,
        reference_window_region=Rect(100, 50, 1000, 800),
        chat_region=Rect(400, 150, 600, 500),
        contact_header_region=Rect(400, 70, 500, 60),
        input_point=Point(750, 720),
        contact_search_point=Point(250, 100),
        search_results_region=Rect(150, 120, 350, 500),
    )
    resolver = WindowLayoutResolver(FakeDesktop([FakeWindow(300, 200, 1500, 1200)]))

    layout = resolver.resolve(profile)

    assert layout.chat_region == Rect(750, 350, 900, 750)
    assert layout.contact_header_region == Rect(750, 230, 750, 90)
    assert layout.input_point == Point(1275, 1205)
    assert layout.contact_search_point == Point(525, 275)


def test_absolute_layout_remains_backward_compatible() -> None:
    profile = ChatProfile(window_relative_coordinates=False)
    layout = WindowLayoutResolver(FakeDesktop([])).resolve(profile)
    assert layout.chat_region == profile.chat_region
    assert layout.input_point == profile.input_point


def test_relative_layout_requires_unique_target_window() -> None:
    profile = ChatProfile(window_relative_coordinates=True)
    resolver = WindowLayoutResolver(FakeDesktop([]))
    with pytest.raises(WindowLayoutError, match="唯一"):
        resolver.resolve(profile)


def test_activate_target_restores_window_and_returns_current_size() -> None:
    window = FakeWindow(20, 30, 900, 700, isMinimized=True)
    resolver = WindowLayoutResolver(FakeDesktop([window]))

    region = resolver.activate_target_window(["微信"])

    assert window.activated is True
    assert window.isMinimized is False
    assert region == Rect(20, 30, 900, 700)
