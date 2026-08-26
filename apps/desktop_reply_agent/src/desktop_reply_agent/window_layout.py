from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .config import ChatProfile
from .models import Point, Rect


class WindowLayoutError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class ResolvedDesktopLayout:
    window_region: Rect
    chat_region: Rect
    contact_header_region: Rect
    input_point: Point
    contact_search_point: Point
    search_results_region: Rect
    conversation_list_region: Rect
    conversation_list_click_x: int


class WindowLayoutResolver:
    def __init__(self, pyautogui_module: Any | None = None) -> None:
        if pyautogui_module is None:
            import pyautogui as pyautogui_module
        self.desktop = pyautogui_module

    def target_window(self, keywords: list[str]):
        windows: dict[object, object] = {}
        for keyword in keywords:
            if not keyword.strip():
                continue
            for window in self.desktop.getWindowsWithTitle(keyword.strip()):
                identifier = getattr(window, "_hWnd", id(window))
                windows[identifier] = window
        if len(windows) != 1:
            raise WindowLayoutError("无法唯一确定目标平台窗口")
        return next(iter(windows.values()))

    def activate_target_window(self, keywords: list[str]) -> Rect:
        window = self.target_window(keywords)
        try:
            if getattr(window, "isMinimized", False):
                window.restore()
            window.activate()
        except Exception as exc:
            raise WindowLayoutError(f"无法激活目标平台窗口：{exc}") from exc
        return self.current_window_region(keywords)

    def current_window_region(self, keywords: list[str]) -> Rect:
        window = self.target_window(keywords)
        raw_left = int(window.left)
        raw_top = int(window.top)
        left = max(0, raw_left)
        top = max(0, raw_top)
        region = Rect(
            left,
            top,
            max(1, int(window.width) - (left - raw_left)),
            max(1, int(window.height) - (top - raw_top)),
        )
        region.validate()
        return region

    def resolve(self, profile: ChatProfile) -> ResolvedDesktopLayout:
        if not profile.window_relative_coordinates:
            return ResolvedDesktopLayout(
                window_region=profile.reference_window_region,
                chat_region=profile.chat_region,
                contact_header_region=profile.contact_header_region,
                input_point=profile.input_point,
                contact_search_point=profile.contact_search_point,
                search_results_region=profile.search_results_region,
                conversation_list_region=profile.conversation_list_region,
                conversation_list_click_x=profile.conversation_list_click_x,
            )
        current = self.current_window_region(profile.window_title_keywords)
        reference = profile.reference_window_region
        return ResolvedDesktopLayout(
            window_region=current,
            chat_region=self._resolve_rect(profile.chat_region, reference, current),
            contact_header_region=self._resolve_rect(
                profile.contact_header_region, reference, current
            ),
            input_point=self._resolve_point(profile.input_point, reference, current),
            contact_search_point=self._resolve_point(
                profile.contact_search_point, reference, current
            ),
            search_results_region=self._resolve_rect(
                profile.search_results_region, reference, current
            ),
            conversation_list_region=self._resolve_rect(
                profile.conversation_list_region, reference, current
            ),
            conversation_list_click_x=self._resolve_point(
                Point(profile.conversation_list_click_x, reference.y), reference, current
            ).x,
        )

    @staticmethod
    def _resolve_point(point: Point, reference: Rect, current: Rect) -> Point:
        relative_x = (point.x - reference.x) / reference.width
        relative_y = (point.y - reference.y) / reference.height
        return Point(
            round(current.x + relative_x * current.width),
            round(current.y + relative_y * current.height),
        )

    @classmethod
    def _resolve_rect(cls, region: Rect, reference: Rect, current: Rect) -> Rect:
        start = cls._resolve_point(Point(region.x, region.y), reference, current)
        return Rect(
            start.x,
            start.y,
            max(1, round(region.width / reference.width * current.width)),
            max(1, round(region.height / reference.height * current.height)),
        )
