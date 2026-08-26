from __future__ import annotations

import time
from typing import Any, Callable


class UserActivityGuard:
    """Pauses pointer automation while the physical cursor is being used."""

    def __init__(
        self,
        *,
        idle_seconds: float = 8.0,
        desktop: Any | None = None,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        if idle_seconds < 0:
            raise ValueError("用户操作静默时间不能为负数")
        if desktop is None:
            import pyautogui as desktop
        self.desktop = desktop
        self.idle_seconds = idle_seconds
        self.monotonic = monotonic
        self._last_position = self._position()
        self._last_user_movement = self.monotonic()

    def is_idle(self) -> bool:
        now = self.monotonic()
        current = self._position()
        if current != self._last_position:
            self._last_position = current
            self._last_user_movement = now
        return now - self._last_user_movement >= self.idle_seconds

    def record_automation_pointer_position(self) -> None:
        self._last_position = self._position()

    def reset_wait(self) -> None:
        self._last_position = self._position()
        self._last_user_movement = self.monotonic()

    def _position(self) -> tuple[int, int]:
        point = self.desktop.position()
        return int(point.x), int(point.y)
