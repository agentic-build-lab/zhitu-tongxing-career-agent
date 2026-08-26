from __future__ import annotations

import ctypes
from ctypes import wintypes
import threading
from typing import Callable


class AutomationPauseState:
    def __init__(self) -> None:
        self._paused = False
        self._lock = threading.Lock()

    @property
    def paused(self) -> bool:
        with self._lock:
            return self._paused

    def toggle(self) -> bool:
        with self._lock:
            self._paused = not self._paused
            return self._paused

    def resume(self) -> None:
        with self._lock:
            self._paused = False


class GlobalPauseHotkey:
    HOTKEY_ID = 0xCA41
    MOD_ALT = 0x0001
    MOD_CONTROL = 0x0002
    MOD_NOREPEAT = 0x4000
    VK_F12 = 0x7B
    WM_HOTKEY = 0x0312
    WM_QUIT = 0x0012

    def __init__(
        self,
        state: AutomationPauseState,
        on_toggled: Callable[[bool], None],
        on_error: Callable[[str], None] | None = None,
    ) -> None:
        self.state = state
        self.on_toggled = on_toggled
        self.on_error = on_error
        self._thread: threading.Thread | None = None
        self._thread_id = 0
        self._ready = threading.Event()

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._ready.clear()
        self._thread = threading.Thread(
            target=self._run,
            name="desktop_reply_agent_global_hotkey",
            daemon=True,
        )
        self._thread.start()
        self._ready.wait(timeout=1.0)

    def stop(self) -> None:
        thread_id = self._thread_id
        if thread_id:
            ctypes.windll.user32.PostThreadMessageW(
                thread_id, self.WM_QUIT, 0, 0
            )
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=1.0)
        self._thread = None
        self._thread_id = 0
        self.state.resume()

    def _run(self) -> None:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        self._thread_id = int(kernel32.GetCurrentThreadId())
        registered = bool(
            user32.RegisterHotKey(
                None,
                self.HOTKEY_ID,
                self.MOD_CONTROL | self.MOD_ALT | self.MOD_NOREPEAT,
                self.VK_F12,
            )
        )
        self._ready.set()
        if not registered:
            if self.on_error is not None:
                self.on_error("无法注册全局快捷键 Ctrl+Alt+F12")
            return
        message = wintypes.MSG()
        try:
            while user32.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
                if message.message == self.WM_HOTKEY:
                    self.on_toggled(self.state.toggle())
        finally:
            user32.UnregisterHotKey(None, self.HOTKEY_ID)

