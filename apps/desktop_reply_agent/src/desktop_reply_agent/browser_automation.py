from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from enum import Enum
from hashlib import sha256
import os
from pathlib import Path
import re
import subprocess
import threading
from typing import Iterator
from urllib.parse import urlparse

from candidate_platform_plugins import BrowserProfileInUse, reserve_browser_profile

from .config import app_data_directory


class BrowserPermission(str, Enum):
    READ_ONLY = "read_only"
    PREPARE_APPLICATION = "prepare_application"
    SUBMIT_APPLICATION = "submit_application"


@dataclass(frozen=True, slots=True)
class BrowserSessionOptions:
    adapter_id: str
    headless: bool = True
    permission: BrowserPermission = BrowserPermission.READ_ONLY
    browser_channel: str = "chrome"
    locale: str = "zh-CN"
    timezone_id: str = "Asia/Shanghai"

    def validate(self) -> None:
        if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{1,63}", self.adapter_id):
            raise ValueError("浏览器适配器标识只能使用小写字母、数字、下划线和短横线")
        if self.browser_channel not in {"chrome", "msedge", "chromium"}:
            raise ValueError("仅支持 Chrome、Edge 或 Chromium")


class BrowserAutomationError(RuntimeError):
    pass


class BrowserPermissionError(BrowserAutomationError):
    pass


def require_permission(
    actual: BrowserPermission,
    required: BrowserPermission,
) -> None:
    levels = {
        BrowserPermission.READ_ONLY: 0,
        BrowserPermission.PREPARE_APPLICATION: 1,
        BrowserPermission.SUBMIT_APPLICATION: 2,
    }
    if levels[actual] < levels[required]:
        raise BrowserPermissionError(
            f"当前浏览器会话权限为 {actual.value}，操作要求 {required.value}"
        )


def validate_navigation_url(url: str) -> str:
    normalized = url.strip()
    parsed = urlparse(normalized)
    if parsed.scheme not in {"http", "https", "file"}:
        raise ValueError("浏览器只允许打开 http、https 或本地 file 页面")
    if parsed.scheme in {"http", "https"} and not parsed.hostname:
        raise ValueError("网页地址缺少有效域名")
    return normalized


class BrowserRuntime:
    """Isolated browser runtime that never reuses the user's daily browser profile."""

    def __init__(self, data_directory: Path | None = None) -> None:
        self.data_directory = data_directory or app_data_directory() / "browser_runtime"
        self.profile_directory = self.data_directory / "profiles"
        self.evidence_directory = self.data_directory / "evidence"
        self.profile_directory.mkdir(parents=True, exist_ok=True)
        self.evidence_directory.mkdir(parents=True, exist_ok=True)
        self._profile_mutex = threading.Lock()
        self._active_profiles: set[str] = set()

    @contextmanager
    def _reserve_profile(self, adapter_id: str) -> Iterator[None]:
        with self._profile_mutex:
            if adapter_id in self._active_profiles:
                raise BrowserAutomationError(
                    "该岗位源的登录窗口或采集任务仍在运行，请先关闭登录窗口或等待采集完成"
                )
            self._active_profiles.add(adapter_id)
        try:
            try:
                with reserve_browser_profile(
                    self.profile_path(adapter_id),
                    owner=f"desktop_reply_agent:{adapter_id}",
                ):
                    yield
            except BrowserProfileInUse as exc:
                raise BrowserAutomationError(
                    "该岗位源的登录窗口、采集任务或外部执行器仍在运行，"
                    "请等待当前操作完成后再试"
                ) from exc
        finally:
            with self._profile_mutex:
                self._active_profiles.discard(adapter_id)

    def profile_path(self, adapter_id: str) -> Path:
        options = BrowserSessionOptions(adapter_id=adapter_id)
        options.validate()
        path = self.profile_directory / adapter_id
        path.mkdir(parents=True, exist_ok=True)
        return path

    @staticmethod
    def browser_arguments(adapter_id: str) -> list[str]:
        # Recruitment traffic uses a project-scoped direct connection while the
        # user's global proxy remains untouched. This is an ordinary Chrome
        # network setting, not a verification bypass.
        direct_connection_adapters = {
            "boss_jobs",
            "zhilian_candidate",
            "zhilian_candidate_part_time",
        }
        return ["--no-proxy-server"] if adapter_id in direct_connection_adapters else []

    @classmethod
    def bounded_session_arguments(
        cls,
        adapter_id: str,
        *,
        headless: bool,
    ) -> list[str]:
        """Return arguments for a bounded automation session, not owner login."""

        arguments = cls.browser_arguments(adapter_id)
        if (
            adapter_id in {"zhilian_candidate", "zhilian_candidate_part_time"}
            and not headless
        ):
            # Zhilian's homepage currently omits the search application in
            # Chromium headless mode. Keep ordinary Chrome rendering while
            # placing bounded automation windows off-screen. The separate
            # owner login/verification command explicitly restores the window
            # to the primary display.
            arguments = [
                *arguments,
                "--window-position=-10000,-10000",
                "--window-size=1280,900",
            ]
        return arguments

    def save_html_evidence(self, prefix: str, page_url: str, html: str) -> Path:
        safe_prefix = re.sub(r"[^a-z0-9_-]+", "_", prefix.casefold()).strip("_")
        if not safe_prefix:
            safe_prefix = "page"
        digest = sha256((page_url + html).encode("utf-8")).hexdigest()[:20]
        path = self.evidence_directory / f"{safe_prefix}_{digest}.html"
        if not path.exists():
            path.write_text(html, encoding="utf-8")
        return path

    def save_text_evidence(self, prefix: str, page_url: str, text: str) -> Path:
        """Persist visible text evidence without pretending it is page HTML."""

        safe_prefix = re.sub(r"[^a-z0-9_-]+", "_", prefix.casefold()).strip("_")
        if not safe_prefix:
            safe_prefix = "page"
        digest = sha256((page_url + text).encode("utf-8")).hexdigest()[:20]
        path = self.evidence_directory / f"{safe_prefix}_{digest}.txt"
        if not path.exists():
            path.write_text(text, encoding="utf-8")
        return path

    @staticmethod
    def browser_executable(browser_channel: str = "chrome") -> Path:
        if browser_channel not in {"chrome", "msedge"}:
            raise BrowserAutomationError("人工登录窗口仅支持 Chrome 或 Edge")

        environment = {
            "program_files": os.environ.get("ProgramFiles", ""),
            "program_files_x86": os.environ.get("ProgramFiles(x86)", ""),
            "local_app_data": os.environ.get("LOCALAPPDATA", ""),
        }
        relative_paths = {
            "chrome": (
                ("program_files", "Google/Chrome/Application/chrome.exe"),
                ("program_files_x86", "Google/Chrome/Application/chrome.exe"),
                ("local_app_data", "Google/Chrome/Application/chrome.exe"),
            ),
            "msedge": (
                ("program_files", "Microsoft/Edge/Application/msedge.exe"),
                ("program_files_x86", "Microsoft/Edge/Application/msedge.exe"),
                ("local_app_data", "Microsoft/Edge/Application/msedge.exe"),
            ),
        }
        for environment_name, relative_path in relative_paths[browser_channel]:
            root = environment[environment_name]
            if not root:
                continue
            candidate = Path(root) / relative_path
            if candidate.is_file():
                return candidate
        browser_name = "Chrome" if browser_channel == "chrome" else "Edge"
        raise BrowserAutomationError(f"未找到 {browser_name}，请先安装浏览器")

    def build_login_command(
        self,
        adapter_id: str,
        url: str,
        browser_channel: str = "chrome",
    ) -> list[str]:
        target = validate_navigation_url(url)
        executable = self.browser_executable(browser_channel)
        visible_window_arguments: list[str] = []
        if adapter_id in {"zhilian_candidate", "zhilian_candidate_part_time"}:
            # The bounded automation session deliberately places its Chrome
            # window off-screen. Chrome persists that placement in the shared
            # dedicated profile, so explicitly restore owner login and
            # verification sessions to the primary display.
            visible_window_arguments = [
                "--window-position=60,60",
                "--window-size=1280,900",
            ]
        return [
            str(executable),
            f"--user-data-dir={self.profile_path(adapter_id)}",
            "--new-window",
            # The manual login window must release the dedicated profile when
            # the user closes it. Chrome background mode can otherwise leave
            # extension/utility processes alive and make the next Playwright
            # session fail as if the profile were still in use.
            "--disable-background-mode",
            "--disable-extensions",
            # The project owns and forcibly closes this isolated browser at
            # the end of every bounded session.  Suppress Chrome's restore
            # bubble on the next launch so it cannot cover the BOSS page and
            # make the accessibility tree appear empty.
            "--hide-crash-restore-bubble",
            "--disable-session-crashed-bubble",
            # Chrome does not reliably expose web-document descendants to the
            # Windows UI Automation tree unless renderer accessibility is on.
            # This is an accessibility surface only: it does not attach CDP,
            # alter browser identity, or hide automation signals.
            # Keep the complete accessibility tree pinned for the lifetime of
            # the visible session.  Recent Chrome versions may downgrade the
            # mode later when the switch has no explicit bundle, which leaves
            # Windows UI Automation able to see only the browser chrome and
            # makes a normal page look empty to the visible desktop reader.
            "--force-renderer-accessibility=complete",
            *self.browser_arguments(adapter_id),
            *visible_window_arguments,
            target,
        ]

    @contextmanager
    def open_context(self, options: BrowserSessionOptions) -> Iterator[object]:
        options.validate()
        try:
            from playwright.sync_api import Error as PlaywrightError
            from playwright.sync_api import sync_playwright
        except ImportError as exc:
            raise BrowserAutomationError(
                "尚未安装 Playwright，请重新运行项目安装脚本"
            ) from exc

        with self._reserve_profile(options.adapter_id):
            playwright = sync_playwright().start()
            context = None
            try:
                launcher = playwright.chromium
                launch_kwargs = {
                    "user_data_dir": str(self.profile_path(options.adapter_id)),
                    "headless": options.headless,
                    "locale": options.locale,
                    "timezone_id": options.timezone_id,
                    "accept_downloads": False,
                    "chromium_sandbox": True,
                }
                if options.browser_channel in {"chrome", "msedge"}:
                    launch_kwargs["channel"] = options.browser_channel
                browser_arguments = self.bounded_session_arguments(
                    options.adapter_id,
                    headless=options.headless,
                )
                if browser_arguments:
                    launch_kwargs["args"] = browser_arguments
                context = launcher.launch_persistent_context(**launch_kwargs)
                yield context
            except PlaywrightError as exc:
                message = str(exc)
                if "Executable doesn't exist" in message:
                    message = "未找到可用浏览器；请安装 Chrome/Edge 或 Playwright Chromium"
                raise BrowserAutomationError(f"浏览器启动或操作失败：{message}") from exc
            finally:
                if context is not None:
                    try:
                        context.close()
                    except Exception:
                        pass
                try:
                    playwright.stop()
                except Exception:
                    pass

    @staticmethod
    def _stop_login_process(process: subprocess.Popen[object]) -> None:
        """Best-effort bounded shutdown for a project-owned browser process."""

        if process.poll() is not None:
            return
        try:
            process.terminate()
            process.wait(timeout=5)
            return
        except (OSError, subprocess.TimeoutExpired):
            pass
        try:
            process.kill()
            process.wait(timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            pass

    @staticmethod
    def _stop_profile_processes(profile_path: Path) -> None:
        """Close only Chrome processes bound to one project-owned profile.

        Chrome may detach from the launcher or reuse an existing profile
        process, so terminating only the ``Popen`` handle can leave an orphaned
        BOSS window behind.  Matching the exact ``--user-data-dir`` keeps this
        cleanup isolated from the user's normal browser profile.
        """

        try:
            import psutil
        except ImportError:
            return
        expected = str(Path(profile_path).resolve()).replace("\\", "/").casefold()
        matches = []
        for candidate in psutil.process_iter(("name", "cmdline")):
            try:
                name = str(candidate.info.get("name") or "").casefold()
                if name not in {"chrome.exe", "chrome"}:
                    continue
                arguments = candidate.info.get("cmdline") or ()
                owns_profile = False
                for argument in arguments:
                    raw = str(argument).strip()
                    prefix = "--user-data-dir="
                    if not raw.casefold().startswith(prefix):
                        continue
                    value = raw[len(prefix) :].strip().strip('"')
                    actual = str(Path(value).resolve()).replace("\\", "/").casefold()
                    owns_profile = actual == expected
                    break
                if owns_profile:
                    matches.append(candidate)
            except (OSError, ValueError, psutil.Error):
                continue
        for candidate in matches:
            try:
                candidate.terminate()
            except (OSError, psutil.Error):
                pass
        _, alive = psutil.wait_procs(matches, timeout=5)
        for candidate in alive:
            try:
                candidate.kill()
            except (OSError, psutil.Error):
                pass
        if alive:
            psutil.wait_procs(alive, timeout=5)

    def run_login_session(
        self,
        adapter_id: str,
        url: str,
        *,
        stop_event: threading.Event | None = None,
    ) -> None:
        command = self.build_login_command(adapter_id, url)
        with self._reserve_profile(adapter_id):
            if stop_event is not None and stop_event.is_set():
                raise BrowserAutomationError(
                    "owner login session was cancelled before browser startup"
                )
            try:
                process = subprocess.Popen(command)
            except OSError as exc:
                raise BrowserAutomationError(f"登录浏览器启动失败：{exc}") from exc
            while True:
                if stop_event is not None and stop_event.is_set():
                    self._stop_login_process(process)
                    raise BrowserAutomationError(
                        "owner login session stopped because its local safety lease ended"
                    )
                try:
                    return_code = process.wait(timeout=0.25)
                    break
                except subprocess.TimeoutExpired:
                    continue
            if return_code != 0:
                raise BrowserAutomationError(
                    f"登录浏览器异常退出，返回码：{return_code}"
                )

    @contextmanager
    def open_visible_session(
        self,
        adapter_id: str,
        url: str,
        *,
        browser_channel: str = "chrome",
    ) -> Iterator[subprocess.Popen[object]]:
        """Open one ordinary visible project browser without a CDP connection.

        The caller may drive the foreground window through normal Windows UI
        input while this context owns the canonical profile lease.  Exiting the
        context always closes the project-owned launcher/process before the
        profile can be reused.
        """

        command = self.build_login_command(
            adapter_id,
            url,
            browser_channel=browser_channel,
        )
        with self._reserve_profile(adapter_id):
            profile_path = self.profile_path(adapter_id)
            # A previous controller crash can release the local lease while a
            # detached Chrome process still owns the project profile. Clear
            # only that exact profile before launching the next bounded window.
            self._stop_profile_processes(profile_path)
            try:
                process = subprocess.Popen(command)
            except OSError as exc:
                raise BrowserAutomationError(f"可见浏览器启动失败：{exc}") from exc
            try:
                yield process
            finally:
                self._stop_login_process(process)
                self._stop_profile_processes(profile_path)
