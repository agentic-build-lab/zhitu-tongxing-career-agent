from __future__ import annotations

import time
from typing import Callable, Protocol

from .config import ChatProfile
from .models import OcrToken, normalize_message_text
from .window_layout import ResolvedDesktopLayout


class NavigationError(RuntimeError):
    pass


class CaptureLike(Protocol):
    def capture(self, region): ...


class OcrLike(Protocol):
    def recognize(self, image) -> list[OcrToken]: ...


class DesktopConversationNavigator:
    def __init__(
        self,
        capture: CaptureLike,
        ocr: OcrLike,
        *,
        sleep: Callable[[float], None] = time.sleep,
        pyautogui_module=None,
        clipboard_module=None,
    ) -> None:
        if pyautogui_module is None:
            import pyautogui as pyautogui_module
        if clipboard_module is None:
            import pyperclip as clipboard_module
        self.capture = capture
        self.ocr = ocr
        self.sleep = sleep
        self.desktop = pyautogui_module
        self.clipboard = clipboard_module

    def open_contact(
        self,
        profile: ChatProfile,
        display_name: str,
        *,
        layout: ResolvedDesktopLayout | None = None,
        chat_kind: str = "direct",
    ) -> None:
        target = normalize_message_text(display_name)
        if not target:
            raise NavigationError("目标联系人名称不能为空")
        search_point = (
            layout.contact_search_point if layout else profile.contact_search_point
        )
        results_region = (
            layout.search_results_region if layout else profile.search_results_region
        )
        self._activate_target_window(profile.window_title_keywords)
        self.desktop.click(
            search_point.x,
            search_point.y,
        )
        self.desktop.hotkey("ctrl", "a")
        previous_clipboard = None
        try:
            previous_clipboard = self.clipboard.paste()
        except Exception:
            pass
        try:
            self.clipboard.copy(target)
            self.desktop.hotkey("ctrl", "v")
            self.sleep(0.8)
            image = self.capture.capture(results_region)
            tokens = self.ocr.recognize(image)
            matches = self._matching_tokens(tokens, target)
            matches = self._filter_by_result_section(matches, tokens, chat_kind)
            if not matches:
                raise NavigationError(f"搜索结果中没有识别到“{target}”")
            if len(matches) > 1 and self._best_match_key(matches[0], target) == self._best_match_key(matches[1], target):
                raise NavigationError(f"“{target}”的搜索结果不唯一")
            selected = matches[0]
            self.desktop.click(
                results_region.x + (selected.left + selected.right) // 2,
                results_region.y + (selected.top + selected.bottom) // 2,
            )
            self.sleep(0.8)
        finally:
            if previous_clipboard is not None:
                try:
                    self.clipboard.copy(previous_clipboard)
                except Exception:
                    pass

    def _activate_target_window(self, keywords: list[str]) -> None:
        windows = []
        for keyword in keywords:
            if keyword.strip():
                windows.extend(self.desktop.getWindowsWithTitle(keyword.strip()))
        unique = {getattr(window, "_hWnd", id(window)): window for window in windows}
        if len(unique) != 1:
            raise NavigationError("无法唯一确定目标聊天窗口")
        window = next(iter(unique.values()))
        try:
            if getattr(window, "isMinimized", False):
                window.restore()
            window.activate()
        except Exception as exc:
            raise NavigationError(f"无法激活目标聊天窗口：{exc}") from exc
        self.sleep(0.3)

    @classmethod
    def _matching_tokens(cls, tokens: list[OcrToken], target: str) -> list[OcrToken]:
        normalized_target = normalize_message_text(target).casefold()
        matches = [
            token
            for token in tokens
            if normalize_message_text(token.text)
            and (
                normalize_message_text(token.text).casefold() == normalized_target
                or normalized_target in normalize_message_text(token.text).casefold()
            )
        ]
        return sorted(matches, key=lambda token: cls._best_match_key(token, target))

    @staticmethod
    def _filter_by_result_section(
        matches: list[OcrToken],
        tokens: list[OcrToken],
        chat_kind: str,
    ) -> list[OcrToken]:
        if chat_kind == "group":
            headings = [
                token
                for token in tokens
                if normalize_message_text(token.text).casefold() in {"群聊", "群组"}
            ]
            if headings:
                below_heading = [
                    match for match in matches if match.top > max(item.bottom for item in headings)
                ]
                if below_heading:
                    return below_heading
            return sorted(matches, key=lambda token: token.top, reverse=True)
        headings = [
            token
            for token in tokens
            if normalize_message_text(token.text).casefold() in {"联系人", "联系", "好友"}
            or normalize_message_text(token.text).casefold().startswith("联系人")
        ]
        if headings:
            section_start = max(item.bottom for item in headings)
            group_headings = [
                token
                for token in tokens
                if normalize_message_text(token.text).casefold() in {"群聊", "群组"}
            ]
            section_end = (
                min(item.top for item in group_headings)
                if group_headings
                else max((item.bottom for item in tokens), default=section_start + 120)
            )
            below_heading = [
                match
                for match in matches
                if section_start < match.top < section_end
            ]
            if below_heading:
                return below_heading
            if section_end - section_start >= 30:
                row_center = (section_start + section_end) // 2
                exemplar = matches[0]
                return [
                    OcrToken(
                        text=exemplar.text,
                        confidence=exemplar.confidence,
                        left=45,
                        top=row_center - 18,
                        right=220,
                        bottom=row_center + 18,
                    )
                ]
        group_headings = [
            token
            for token in tokens
            if normalize_message_text(token.text).casefold() in {"群聊", "群组"}
        ]
        if group_headings:
            upper_boundary = min(item.top for item in group_headings)
            direct_section = [match for match in matches if match.top < upper_boundary]
            if direct_section:
                return sorted(
                    direct_section,
                    key=lambda token: (token.top, len(normalize_message_text(token.text))),
                )
        return matches

    @staticmethod
    def _best_match_key(token: OcrToken, target: str) -> tuple[int, int, int]:
        normalized = normalize_message_text(token.text).casefold()
        exact_penalty = 0 if normalized == normalize_message_text(target).casefold() else 1
        return exact_penalty, len(normalized), token.top
