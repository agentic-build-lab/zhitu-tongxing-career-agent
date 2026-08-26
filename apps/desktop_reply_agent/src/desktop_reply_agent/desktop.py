from __future__ import annotations

import random
import time
from typing import Callable

from PIL import Image

from .models import Point, Rect


class ActiveWindowMismatchError(RuntimeError):
    pass


def window_title_matches(title: str, keywords: list[str]) -> bool:
    if not keywords:
        return False
    normalized_title = title.casefold()
    return any(
        keyword.strip().casefold() in normalized_title
        for keyword in keywords
        if keyword.strip()
    )


class DesktopCapture:
    def capture(self, region: Rect) -> Image.Image:
        import pyautogui

        pyautogui.FAILSAFE = True
        return pyautogui.screenshot(region=region.as_pyautogui_region())

    def capture_target(
        self,
        region: Rect,
        *,
        window_region: Rect,
        window_title_keywords: list[str],
    ) -> Image.Image:
        import pyautogui

        title = pyautogui.getActiveWindowTitle() or ""
        if not window_title_matches(title, window_title_keywords):
            expected = " / ".join(window_title_keywords) or "（未配置）"
            raise ActiveWindowMismatchError(
                f"当前前台窗口“{title or '未知'}”不是目标窗口；已暂停 OCR。"
                f"期望标题包含：{expected}"
            )
        if (
            region.x < window_region.x
            or region.y < window_region.y
            or region.x + region.width > window_region.x + window_region.width
            or region.y + region.height > window_region.y + window_region.height
        ):
            raise ValueError("OCR 截图区域超出目标窗口边界")
        return self.capture(region)


class ClipboardDesktopSender:
    def __init__(
        self,
        sleep: Callable[[float], None] = time.sleep,
        random_uniform: Callable[[float, float], float] = random.uniform,
    ) -> None:
        self._sleep = sleep
        self._random_uniform = random_uniform

    def active_window_title(self) -> str:
        import pyautogui

        return pyautogui.getActiveWindowTitle() or ""

    def _verify_window(self, keywords: list[str]) -> str:
        title = self.active_window_title()
        if not window_title_matches(title, keywords):
            expected = " / ".join(keywords) or "（未配置）"
            raise ActiveWindowMismatchError(
                f"当前窗口“{title or '未知'}”不是目标窗口；期望标题包含：{expected}"
            )
        return title

    def send(
        self,
        text: str,
        input_point: Point,
        window_title_keywords: list[str],
        send_hotkey: str,
        delay_min_seconds: float,
        delay_max_seconds: float,
        on_delay: Callable[[float], None] | None = None,
        before_click: Callable[[], None] | None = None,
        before_send: Callable[[], None] | None = None,
        before_interaction: Callable[[], None] | None = None,
        after_pointer_action: Callable[[], None] | None = None,
    ) -> None:
        import pyautogui
        import pyperclip

        normalized = text.strip()
        if not normalized:
            raise ValueError("不能发送空回复")
        if input_point.x < 0 or input_point.y < 0:
            raise ValueError("输入框坐标不能为负数")

        pyautogui.FAILSAFE = True
        delay = self._random_uniform(delay_min_seconds, delay_max_seconds)
        if on_delay is not None:
            on_delay(delay)
        self._sleep(delay)
        if before_interaction is not None:
            before_interaction()
        # Never click first and verify later: that can touch an unrelated foreground app.
        self._verify_window(window_title_keywords)
        if before_click is not None:
            before_click()
        pyautogui.click(input_point.x, input_point.y)
        if after_pointer_action is not None:
            after_pointer_action()
        self._sleep(0.15)
        self._verify_window(window_title_keywords)
        if before_interaction is not None:
            before_interaction()

        previous_clipboard: str | None
        try:
            previous_clipboard = pyperclip.paste()
        except pyperclip.PyperclipException:
            previous_clipboard = None
        try:
            pyperclip.copy(normalized)
            pyautogui.hotkey("ctrl", "v")
            self._sleep(0.10)
            if before_interaction is not None:
                before_interaction()
            self._verify_window(window_title_keywords)
            if before_send is not None:
                before_send()
            keys = [part.strip() for part in send_hotkey.split("+") if part.strip()]
            if not keys:
                raise ValueError("发送快捷键不能为空")
            if len(keys) == 1:
                pyautogui.press(keys[0])
            else:
                pyautogui.hotkey(*keys)
        finally:
            if previous_clipboard is not None:
                try:
                    pyperclip.copy(previous_clipboard)
                except pyperclip.PyperclipException:
                    pass
