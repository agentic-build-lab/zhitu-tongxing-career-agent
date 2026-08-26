from __future__ import annotations

from contextlib import AbstractContextManager
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
import re
import time
from typing import Any, Callable, Protocol
from urllib.parse import urlparse

from candidate_platform_plugins import (
    PlatformAccessBlocked,
    PlatformExecutionApprovalStore,
)

from .boss_platform_access import BossPlatformAccessController
from .browser_automation import BrowserRuntime
from .desktop import ClipboardDesktopSender
from .models import Point


BOSS_PLUGIN_NAME = "boss_jobs_candidate"
BOSS_CHAT_URL = "https://www.zhipin.com/web/geek/chat"
APPLICATION_ACTION_LABELS = (
    "立即沟通",
    "投递简历",
    "立即投递",
)
APPLICATION_SUCCESS_MARKERS = (
    "已沟通",
    "继续沟通",
    "投递成功",
    "已投递",
    "沟通中",
)
BOSS_ATTACHMENT_ACTION_LABELS = (
    "发简历",
    "发送简历",
    "上传简历",
    "发送附件",
    "上传附件",
    "附件",
    "文件",
)
ALLOWED_RESUME_SUFFIXES = frozenset({".pdf", ".docx"})
MAX_RESUME_BYTES = 10 * 1024 * 1024
INITIAL_OUTREACH_NAVIGATION_LABEL = "继续沟通"
SECURITY_MARKERS = (
    "验证码",
    "滑块验证",
    "真人验证",
    "身份验证",
    "设备验证",
    "异常访问",
    "访问受限",
    "安全验证",
)
LOGIN_MARKERS = ("登录/注册", "手机号登录", "扫码登录", "请先登录")


def _canonical_hash(value: object) -> str:
    return sha256(
        json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()


def _normalized_text(value: object) -> str:
    return re.sub(r"[^0-9a-z\u3400-\u9fff]+", "", str(value).casefold())


def _contains_text(haystack: str, needle: str) -> bool:
    normalized = _normalized_text(needle)
    return bool(normalized and normalized in _normalized_text(haystack))


def _exception_detail(error: BaseException) -> str:
    detail = " ".join(str(error).split())
    if detail and detail.casefold() != "none":
        return detail
    return f"{type(error).__name__}: {error!r}"


_COMPANY_LEGAL_SUFFIXES = (
    "科技股份有限公司",
    "股份有限公司",
    "科技有限公司",
    "集团有限公司",
    "有限责任公司",
    "有限公司",
    "集团",
)
_COMPANY_CITY_PREFIXES = (
    "北京",
    "上海",
    "天津",
    "重庆",
    "深圳",
    "广州",
    "杭州",
    "南京",
    "苏州",
    "成都",
    "武汉",
    "西安",
)


def _company_visible(haystack: str, company_name: str) -> bool:
    """Match a legal company name to its visible BOSS brand conservatively."""

    visible = _normalized_text(haystack)
    if not visible:
        return False
    # Some saved opportunities deliberately retain both the legal entity and
    # a public-facing business/brand, for example
    # ``深圳市洲明科技股份有限公司（智显机器人）``.  BOSS may display either
    # component.  Treat only the explicit components and their legal/city
    # shortened forms as aliases; never use edit-distance or substring fuzzing
    # across unrelated company names.
    components = [
        part
        for part in re.split(r"[（()）【】\[\]｜|/]+", str(company_name))
        if _normalized_text(part)
    ]
    aliases: set[str] = set()
    for component in components:
        normalized = _normalized_text(component)
        aliases.add(normalized)
        shortened_candidates = {normalized}
        for suffix in _COMPANY_LEGAL_SUFFIXES:
            normalized_suffix = _normalized_text(suffix)
            if normalized.endswith(normalized_suffix):
                shortened_candidates.add(normalized[: -len(normalized_suffix)])
        aliases.update(shortened_candidates)
        for shortened in shortened_candidates:
            for prefix in _COMPANY_CITY_PREFIXES:
                normalized_prefix = _normalized_text(prefix)
                if shortened.startswith(normalized_prefix):
                    brand = shortened[len(normalized_prefix) :]
                    if brand.startswith("市"):
                        brand = brand[1:]
                    if len(brand) >= 3:
                        aliases.add(brand)
                    break
    return any(len(alias) >= 3 and alias in visible for alias in aliases)


class BossDesktopExecutionError(RuntimeError):
    pass


class BossDesktopSecurityRequired(BossDesktopExecutionError):
    pass


class BossDesktopLoginRequired(BossDesktopExecutionError):
    pass


class BossDesktopBindingMismatch(BossDesktopExecutionError):
    pass


@dataclass(frozen=True, slots=True)
class DesktopElement:
    name: str
    control_type: str
    left: int
    top: int
    right: int
    bottom: int
    automation_id: str = ""
    enabled: bool = True

    @property
    def width(self) -> int:
        return max(0, self.right - self.left)

    @property
    def height(self) -> int:
        return max(0, self.bottom - self.top)

    @property
    def center(self) -> Point:
        return Point(
            self.left + self.width // 2,
            self.top + self.height // 2,
        )

    def stable_payload(self) -> dict[str, object]:
        return {
            "name": " ".join(self.name.split()),
            "controlType": self.control_type,
            "automationId": self.automation_id,
            "rect": [self.left, self.top, self.right, self.bottom],
        }


@dataclass(frozen=True, slots=True)
class DesktopSnapshot:
    window_title: str
    window_handle: int
    left: int
    top: int
    right: int
    bottom: int
    elements: tuple[DesktopElement, ...]

    @property
    def width(self) -> int:
        return max(0, self.right - self.left)

    @property
    def height(self) -> int:
        return max(0, self.bottom - self.top)

    @property
    def visible_text(self) -> str:
        return " ".join(element.name for element in self.elements if element.name)

    @property
    def visible_state_hash(self) -> str:
        payload = [
            element.stable_payload()
            for element in self.elements
            if element.name or element.control_type in {"Edit", "Button", "Hyperlink"}
        ]
        return _canonical_hash(payload)


class BossDesktopBackend(Protocol):
    def wait_for_snapshot(self, timeout_seconds: float = 30.0) -> DesktopSnapshot: ...

    def snapshot(self) -> DesktopSnapshot: ...

    def activate(self, snapshot: DesktopSnapshot) -> None: ...

    def click(self, snapshot: DesktopSnapshot, element: DesktopElement) -> None: ...

    def send_text(
        self,
        snapshot: DesktopSnapshot,
        input_element: DesktopElement,
        text: str,
        *,
        before_click: Callable[[], None],
    ) -> None: ...

    def upload_attachment(
        self,
        snapshot: DesktopSnapshot,
        upload_element: DesktopElement,
        attachment_path: Path,
        *,
        before_click: Callable[[], None],
    ) -> None: ...


class PywinautoBossDesktopBackend:
    """Visible Windows UI backend; it never attaches through CDP or reads cookies."""

    def __init__(
        self,
        *,
        sender: ClipboardDesktopSender | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.sender = sender or ClipboardDesktopSender(
            sleep=sleep,
            random_uniform=lambda minimum, _maximum: minimum,
        )
        self.sleep = sleep
        self._baseline_handles = self._boss_window_handles()
        self._window_handle = 0
        self._project_profile_path = str(
            BrowserRuntime().profile_path("boss_jobs").resolve()
        ).replace("\\", "/").casefold()

    @staticmethod
    def _desktop() -> Any:
        try:
            from pywinauto import Desktop
        except ImportError as exc:
            raise BossDesktopExecutionError(
                "缺少 pywinauto，无法使用 BOSS 可见桌面执行器"
            ) from exc
        return Desktop(backend="uia")

    @classmethod
    def _is_boss_title(cls, value: str) -> bool:
        title = value.casefold()
        return "boss直聘" in title or "zhipin.com" in title

    def _boss_window_handles(self) -> set[int]:
        handles: set[int] = set()
        try:
            windows = self._desktop().windows()
        except Exception:
            return handles
        for window in windows:
            try:
                title = window.window_text() or ""
                if self._is_boss_title(title) and window.is_visible():
                    handles.add(int(window.handle))
            except Exception:
                continue
        return handles

    @staticmethod
    def _foreground_window_handle() -> int:
        """Return the native foreground handle without inspecting page data."""

        try:
            import ctypes

            return int(ctypes.windll.user32.GetForegroundWindow())
        except Exception:
            return 0

    def _is_project_profile_window(self, window: Any) -> bool:
        """Return whether a Chrome window belongs to the dedicated BOSS profile."""

        expected = getattr(self, "_project_profile_path", "")
        if not expected:
            return False
        try:
            import psutil

            process_id = int(window.element_info.process_id)
            arguments = psutil.Process(process_id).cmdline()
        except Exception:
            return False
        for argument in arguments:
            prefix = "--user-data-dir="
            if not argument.casefold().startswith(prefix):
                continue
            raw_path = argument[len(prefix) :].strip().strip('"')
            try:
                actual = str(Path(raw_path).resolve()).replace("\\", "/").casefold()
            except (OSError, ValueError):
                return False
            return actual == expected
        return False

    def _window(self) -> Any:
        desktop = self._desktop()
        current = None
        if self._window_handle:
            try:
                current = desktop.window(handle=self._window_handle).wrapper_object()
            except Exception:
                self._window_handle = 0
        candidates = []
        project_candidates = []
        for window in desktop.windows():
            try:
                title = window.window_text() or ""
                handle = int(window.handle)
                if self._is_boss_title(title) and window.is_visible():
                    if self._is_project_profile_window(window):
                        project_candidates.append(window)
                    if handle not in self._baseline_handles:
                        candidates.append(window)
            except Exception:
                continue
        if current is not None:
            # BOSS may open the conversation in a second Chrome window after
            # the single exact-job navigation click.  Existing user windows
            # are in ``_baseline_handles``.  Switch only when exactly one new
            # project BOSS window exists and it is the native foreground
            # window; otherwise keep the original bound window and fail closed.
            alternatives = [
                window
                for window in candidates
                if int(window.handle) != self._window_handle
            ]
            if (
                len(alternatives) == 1
                and int(alternatives[0].handle) == self._foreground_window_handle()
            ):
                self._window_handle = int(alternatives[0].handle)
                return alternatives[0]
            return current
        # Chrome can briefly keep the previous dedicated-profile process alive
        # and reuse its native window handle for the next --new-window launch.
        # In that case the handle is part of the pre-launch baseline, so the
        # old new-handle rule sees zero candidates. Process ownership is the
        # stronger boundary: accept exactly one window whose command line binds
        # it to the project-owned BOSS profile, while never accepting a user's
        # ordinary Chrome profile as this fallback.
        if len(project_candidates) == 1:
            self._window_handle = int(project_candidates[0].handle)
            return project_candidates[0]
        if len(project_candidates) > 1 or len(candidates) != 1:
            raise BossDesktopExecutionError(
                "没有找到唯一的项目专用 BOSS 可见窗口"
            )
        self._window_handle = int(candidates[0].handle)
        return candidates[0]

    @staticmethod
    def _rect_values(rectangle: Any) -> tuple[int, int, int, int]:
        return (
            int(rectangle.left),
            int(rectangle.top),
            int(rectangle.right),
            int(rectangle.bottom),
        )

    def snapshot(self) -> DesktopSnapshot:
        window = self._window()
        rectangle = window.rectangle()
        elements: list[DesktopElement] = []
        for control in window.descendants():
            try:
                info = control.element_info
                left, top, right, bottom = self._rect_values(info.rectangle)
                if right <= left or bottom <= top:
                    continue
                name = str(getattr(info, "name", "") or control.window_text() or "")
                control_type = str(getattr(info, "control_type", "") or "")
                automation_id = str(getattr(info, "automation_id", "") or "")
                enabled = bool(control.is_enabled())
                elements.append(
                    DesktopElement(
                        name=name,
                        control_type=control_type,
                        left=left,
                        top=top,
                        right=right,
                        bottom=bottom,
                        automation_id=automation_id,
                        enabled=enabled,
                    )
                )
            except Exception:
                continue
        left, top, right, bottom = self._rect_values(rectangle)
        return DesktopSnapshot(
            window_title=window.window_text() or "",
            window_handle=int(window.handle),
            left=left,
            top=top,
            right=right,
            bottom=bottom,
            elements=tuple(elements),
        )

    def accessible_text(self, snapshot: DesktopSnapshot) -> tuple[str, ...]:
        """Read the complete Chrome accessibility tree, including off-screen text."""

        window = self._desktop().window(handle=snapshot.window_handle).wrapper_object()
        values: list[str] = []
        for control in window.descendants():
            try:
                info = control.element_info
                name = str(getattr(info, "name", "") or control.window_text() or "")
                normalized = " ".join(name.split())
                if normalized:
                    values.append(normalized)
            except Exception:
                continue
        return tuple(values)

    def current_url(self, snapshot: DesktopSnapshot) -> str:
        """Read Chrome's address-bar value through UIA; never use CDP or cookies."""

        window = self._desktop().window(handle=snapshot.window_handle).wrapper_object()
        for control in window.descendants():
            try:
                info = control.element_info
                automation_id = str(getattr(info, "automation_id", "") or "")
                if automation_id.casefold() not in {
                    "address-and-search-bar",
                    "view_1012",
                }:
                    continue
                candidates: list[str] = []
                try:
                    candidates.append(str(control.get_value() or "").strip())
                except Exception:
                    pass
                try:
                    candidates.append(str(control.iface_value.CurrentValue or "").strip())
                except Exception:
                    pass
                try:
                    candidates.append(str(control.legacy_properties().get("Value", "")).strip())
                except Exception:
                    pass
                for value in candidates:
                    if value and "://" not in value:
                        if "." not in value:
                            continue
                        value = f"https://{value}"
                    parsed = urlparse(value)
                    if parsed.scheme in {"http", "https"} and parsed.hostname:
                        return value
            except Exception:
                continue
        return ""

    def hyperlink_value(
        self,
        snapshot: DesktopSnapshot,
        element: DesktopElement,
    ) -> str:
        """Resolve one visible hyperlink's official URL through UIA values."""

        window = self._desktop().window(handle=snapshot.window_handle).wrapper_object()
        expected_rect = (
            element.left,
            element.top,
            element.right,
            element.bottom,
        )
        for control in window.descendants():
            try:
                info = control.element_info
                if str(getattr(info, "control_type", "")).casefold() != "hyperlink":
                    continue
                rectangle = info.rectangle
                current_rect = (
                    int(rectangle.left),
                    int(rectangle.top),
                    int(rectangle.right),
                    int(rectangle.bottom),
                )
                current_name = str(
                    getattr(info, "name", "") or control.window_text() or ""
                )
                if current_rect != expected_rect or not _contains_text(
                    current_name,
                    element.name,
                ):
                    continue
                candidates: list[str] = []
                try:
                    candidates.append(str(control.iface_value.CurrentValue or "").strip())
                except Exception:
                    pass
                try:
                    candidates.append(
                        str(control.iface_legacy_iaccessible.CurrentValue or "").strip()
                    )
                except Exception:
                    pass
                try:
                    candidates.append(str(control.legacy_properties().get("Value", "")).strip())
                except Exception:
                    pass
                for candidate in candidates:
                    parsed = urlparse(candidate)
                    if (
                        parsed.scheme == "https"
                        and parsed.hostname in {"www.zhipin.com", "m.zhipin.com"}
                        and "/job_detail/" in parsed.path.casefold()
                    ):
                        return candidate
            except Exception:
                continue
        return ""

    def wait_for_snapshot(self, timeout_seconds: float = 30.0) -> DesktopSnapshot:
        deadline = time.monotonic() + max(1.0, timeout_seconds)
        last_error = ""
        while time.monotonic() < deadline:
            try:
                snapshot = self.snapshot()
                if snapshot.elements:
                    return snapshot
            except Exception as exc:
                detail = " ".join(str(exc).split())
                last_error = detail or f"{type(exc).__name__}: {exc!r}"
            self.sleep(0.25)
        raise BossDesktopExecutionError(
            last_error or "项目专用 BOSS 窗口在限定时间内没有就绪"
        )

    def activate(self, snapshot: DesktopSnapshot) -> None:
        window = self._desktop().window(handle=snapshot.window_handle).wrapper_object()
        window.set_focus()
        self.sleep(0.2)

    def click(self, snapshot: DesktopSnapshot, element: DesktopElement) -> None:
        if element.automation_id.casefold() == "view_1003":
            raise BossDesktopExecutionError(
                "automatic Chrome reload is prohibited for candidate-platform sessions"
            )
        import pyautogui

        self.activate(snapshot)
        pyautogui.FAILSAFE = True
        pyautogui.click(element.center.x, element.center.y)

    def send_text(
        self,
        snapshot: DesktopSnapshot,
        input_element: DesktopElement,
        text: str,
        *,
        before_click: Callable[[], None],
    ) -> None:
        self.activate(snapshot)
        self.sender.send(
            text=text,
            input_point=input_element.center,
            window_title_keywords=["BOSS直聘", "zhipin.com"],
            send_hotkey="enter",
            delay_min_seconds=0.25,
            delay_max_seconds=0.25,
            before_click=before_click,
            before_send=before_click,
        )

    def upload_attachment(
        self,
        snapshot: DesktopSnapshot,
        upload_element: DesktopElement,
        attachment_path: Path,
        *,
        before_click: Callable[[], None],
    ) -> None:
        """Select one immutable local resume through Chrome's native dialog.

        The project page is never inspected through CDP.  The upload trigger
        must already have been uniquely bound in the visible BOSS window, and
        the native dialog must belong to the same Chrome process.  Choosing a
        file can cause an immediate platform write on some page versions, so
        callers must consume the one-time execution grant before invoking this
        method and treat every later failure as an unknown terminal outcome.
        """

        resolved = attachment_path.resolve(strict=True)
        before_click()
        page_window = self._desktop().window(
            handle=snapshot.window_handle
        ).wrapper_object()
        page_process_id = int(page_window.element_info.process_id)
        self.click(snapshot, upload_element)
        deadline = time.monotonic() + 10.0
        dialog = None
        while time.monotonic() < deadline:
            candidates = []
            for window in self._desktop().windows():
                try:
                    title = " ".join((window.window_text() or "").split())
                    process_id = int(window.element_info.process_id)
                    if (
                        window.is_visible()
                        and process_id == page_process_id
                        and (
                            title.casefold() in {"打开", "open"}
                            or "选择要上传的文件" in title
                        )
                    ):
                        candidates.append(window)
                except Exception:
                    continue
            if len(candidates) == 1:
                dialog = candidates[0].wrapper_object()
                break
            if len(candidates) > 1:
                raise BossDesktopBindingMismatch(
                    "BOSS 简历上传出现多个同进程文件选择窗口"
                )
            self.sleep(0.2)
        if dialog is None:
            raise BossDesktopExecutionError(
                "BOSS 简历上传没有出现唯一的系统文件选择窗口"
            )

        filename_edits = []
        open_buttons = []
        for control in dialog.descendants():
            try:
                info = control.element_info
                name = " ".join(
                    str(getattr(info, "name", "") or control.window_text() or "").split()
                )
                control_type = str(getattr(info, "control_type", "") or "")
                automation_id = str(getattr(info, "automation_id", "") or "")
                if not control.is_enabled():
                    continue
                if control_type.casefold() == "edit" and (
                    automation_id.casefold() in {"1148", "filenamecontrolhost"}
                    or name.casefold() in {"文件名:", "文件名", "file name:", "file name"}
                ):
                    filename_edits.append(control)
                if (
                    control_type.casefold() == "button"
                    and name.casefold() in {"打开", "open"}
                ):
                    open_buttons.append(control)
            except Exception:
                continue
        if len(filename_edits) != 1 or len(open_buttons) != 1:
            raise BossDesktopBindingMismatch(
                "BOSS 简历上传文件窗口中的文件名或打开控件不唯一"
            )
        filename_edits[0].set_edit_text(str(resolved))
        open_buttons[0].click_input()
        close_deadline = time.monotonic() + 10.0
        while time.monotonic() < close_deadline:
            try:
                if not dialog.is_visible():
                    return
            except Exception:
                return
            self.sleep(0.2)
        raise BossDesktopExecutionError(
            "BOSS 简历上传文件窗口未关闭，上传结果不明确"
        )


@dataclass(frozen=True, slots=True)
class BossDesktopExecutionRequest:
    preview_id: str
    binding_hash: str
    opportunity_id: str
    action_kind: str
    target_url: str
    job_title: str
    company_name: str
    expected_text: str
    conversation_mode: str
    recruiter_name: str
    conversation_id: str
    expected_inbound_text: str
    campaign_id: str
    access_entry_point: str
    access_request_fingerprint: str
    attachment_path: str = ""
    attachment_sha256: str = ""
    attachment_display_name: str = ""
    attachment_binding_fingerprint: str = ""

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> "BossDesktopExecutionRequest":
        binding = payload.get("approvalBinding")
        plugin = payload.get("plugin")
        if not isinstance(binding, dict) or not isinstance(plugin, dict):
            raise ValueError("BOSS 桌面执行请求结构无效")
        if str(plugin.get("name", "")) != BOSS_PLUGIN_NAME:
            raise ValueError("BOSS 桌面执行器只接受内置候选人端插件")
        preview_id = str(payload.get("previewId", "")).strip()
        binding_hash = _canonical_hash(binding)
        if preview_id != binding_hash:
            raise ValueError("BOSS 桌面执行请求与批准绑定不一致")
        target_url = str(binding.get("targetUrl", "")).strip()
        host = (urlparse(target_url).hostname or "").casefold()
        if host not in {"zhipin.com", "www.zhipin.com", "m.zhipin.com"}:
            raise ValueError("BOSS 桌面执行请求目标域名无效")
        action_kind = str(binding.get("expectedActionKind", "")).strip()
        if action_kind not in {"application", "hr_message"}:
            raise ValueError("BOSS 桌面执行动作类型无效")
        expected_text = "\n\n".join(
            " ".join(paragraph.split())
            for paragraph in re.split(
                r"\r?\n\s*\r?\n",
                str(payload.get("expectedOutcomeText", "")),
            )
            if paragraph.strip()
        )
        expected_hash = str(binding.get("expectedOutcomeTextSha256", "")).strip()
        if action_kind == "hr_message":
            if not expected_text or sha256(expected_text.encode("utf-8")).hexdigest() != expected_hash:
                raise ValueError("BOSS HR 消息没有绑定唯一待发送文本")
        attachment = payload.get("attachment", {})
        if not isinstance(attachment, dict):
            raise ValueError("BOSS 桌面执行请求的附件绑定无效")
        attachment_path = str(attachment.get("path", "")).strip()
        attachment_sha256 = str(attachment.get("sha256", "")).strip().casefold()
        attachment_display_name = " ".join(
            str(attachment.get("displayName", "")).split()
        )
        attachment_binding_fingerprint = str(
            attachment.get("bindingFingerprint", "")
        ).strip().casefold()
        binding_resume_sha256 = str(
            binding.get("resumeSha256", "")
        ).strip().casefold()
        binding_attachment_fingerprint = str(
            binding.get("attachmentBindingFingerprint", "")
        ).strip().casefold()
        if attachment.get("available") is True:
            if action_kind != "hr_message":
                raise ValueError(
                    "BOSS 岗位申请页不支持直接上传附件；请在绑定会话中发送简历"
                )
            resolved_attachment = Path(attachment_path).resolve(strict=True)
            if resolved_attachment.suffix.casefold() not in ALLOWED_RESUME_SUFFIXES:
                raise ValueError("BOSS 简历附件只允许PDF或DOCX")
            size = resolved_attachment.stat().st_size
            if not 0 < size <= MAX_RESUME_BYTES:
                raise ValueError("BOSS 简历附件必须大于0字节且不能超过10MB")
            actual_hash = sha256(resolved_attachment.read_bytes()).hexdigest()
            if not re.fullmatch(r"[0-9a-f]{64}", attachment_sha256):
                raise ValueError("BOSS 简历附件哈希无效")
            if actual_hash != attachment_sha256 or binding_resume_sha256 != actual_hash:
                raise ValueError("BOSS 简历附件与执行批准哈希不一致")
            if (
                not attachment_display_name
                or resolved_attachment.name != attachment_display_name
                or not attachment_display_name.startswith("简历（")
            ):
                raise ValueError("BOSS 简历附件必须使用绑定的公司岗位中文文件名")
            if (
                not re.fullmatch(r"[0-9a-f]{64}", attachment_binding_fingerprint)
                or attachment_binding_fingerprint != binding_attachment_fingerprint
            ):
                raise ValueError("BOSS 简历附件不可变会话绑定无效")
            attachment_path = str(resolved_attachment)
        elif any(
            (
                attachment_path,
                attachment_sha256,
                attachment_display_name,
                attachment_binding_fingerprint,
                binding_resume_sha256,
                binding_attachment_fingerprint,
            )
        ):
            raise ValueError("不可用的BOSS简历附件不能携带文件或绑定信息")
        desktop_binding = payload.get("desktopBinding", {})
        if not isinstance(desktop_binding, dict):
            raise ValueError("BOSS 桌面会话绑定无效")
        if action_kind == "hr_message":
            desktop_hash = str(binding.get("desktopBindingSha256", "")).strip()
            if _canonical_hash(desktop_binding) != desktop_hash:
                raise ValueError("BOSS 桌面会话绑定已变化")
        request = cls(
            preview_id=preview_id,
            binding_hash=binding_hash,
            opportunity_id=str(binding.get("opportunityId", "")).strip(),
            action_kind=action_kind,
            target_url=target_url,
            job_title=" ".join(str(binding.get("jobTitle", "")).split()),
            company_name=" ".join(str(binding.get("companyName", "")).split()),
            expected_text=expected_text,
            conversation_mode=" ".join(
                str(desktop_binding.get("conversationMode", "hr_reply")).split()
            ),
            recruiter_name=" ".join(str(desktop_binding.get("recruiterName", "")).split()),
            conversation_id=str(desktop_binding.get("conversationId", "")).strip(),
            expected_inbound_text=" ".join(
                str(desktop_binding.get("expectedInboundText", "")).split()
            ),
            campaign_id=str(binding.get("automationCampaignId", "")).strip(),
            access_entry_point=str(binding.get("accessEntryPoint", "")).strip(),
            access_request_fingerprint=str(
                binding.get("accessRequestFingerprint", "")
            ).strip(),
            attachment_path=attachment_path,
            attachment_sha256=attachment_sha256,
            attachment_display_name=attachment_display_name,
            attachment_binding_fingerprint=attachment_binding_fingerprint,
        )
        if action_kind == "hr_message" and request.conversation_mode not in {
            "hr_reply",
            "initial_outreach",
        }:
            raise ValueError("BOSS HR message conversation mode is invalid")
        if (
            action_kind == "hr_message"
            and request.conversation_mode == "hr_reply"
            and not request.expected_inbound_text
        ):
            raise ValueError("BOSS HR reply is missing the latest recruiter message binding")
        if not (
            request.opportunity_id
            and request.job_title
            and request.company_name
            and request.campaign_id
        ):
            raise ValueError("BOSS 桌面执行请求缺少岗位、公司或自动化活动绑定")
        if action_kind == "hr_message" and not all(
            (request.recruiter_name, request.conversation_id)
        ):
            raise ValueError("BOSS HR 消息缺少招聘者、会话或最新消息绑定")
        return request


@dataclass(frozen=True, slots=True)
class _PreparedDesktopAction:
    snapshot: DesktopSnapshot
    control: DesktopElement
    page_snapshot_hash: str
    control_hash: str
    attachment_control: DesktopElement | None = None


class BossDesktopExecutionRunner:
    def __init__(
        self,
        *,
        approval_store: PlatformExecutionApprovalStore,
        boss_access: BossPlatformAccessController,
        browser_runtime: BrowserRuntime | None = None,
        backend_factory: Callable[[], BossDesktopBackend] = PywinautoBossDesktopBackend,
        session_factory: Callable[[str], AbstractContextManager[object]] | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.approval_store = approval_store
        self.boss_access = boss_access
        self.browser_runtime = browser_runtime or BrowserRuntime()
        self.backend_factory = backend_factory
        self.session_factory = session_factory or (
            lambda url: self.browser_runtime.open_visible_session("boss_jobs", url)
        )
        self.sleep = sleep
        self._initial_outreach_prebound_preview_id = ""

    @staticmethod
    def _raise_for_security(snapshot: DesktopSnapshot) -> None:
        text = snapshot.visible_text
        for marker in SECURITY_MARKERS:
            if _contains_text(text, marker):
                raise BossDesktopSecurityRequired(
                    f"BOSS 可见窗口出现{marker}，已停止且不会重试"
                )
        for marker in LOGIN_MARKERS:
            if _contains_text(text, marker):
                raise BossDesktopLoginRequired(
                    "BOSS 项目窗口需要人工登录，已停止且不会重试"
                )

    def _recover_browser_shell_once(
        self,
        backend: BossDesktopBackend,
        request: BossDesktopExecutionRequest,
        snapshot: DesktopSnapshot,
    ) -> DesktopSnapshot:
        """Wait for bound page content without reloading, before any write."""

        self._raise_for_security(snapshot)
        def target_visible(current: DesktopSnapshot) -> bool:
            # Chrome's root Pane and TabItem echo the document title even while
            # the renderer is still the tiny reload shell. Those labels do not
            # prove that any page control is ready.
            body_text = " ".join(
                element.name
                for element in current.elements
                if element.control_type.casefold()
                not in {"pane", "tabitem", "titlebar", "toolbar", "window"}
                and element.automation_id.casefold() != "address-and-search-bar"
            )
            return bool(
                _contains_text(body_text, request.job_title)
                or _company_visible(body_text, request.company_name)
                or _contains_text(body_text, request.recruiter_name)
                or _contains_text(body_text, "搜索30天内的联系人")
            )

        if target_visible(snapshot):
            return snapshot
        current = snapshot
        # A new Chrome window can briefly expose a complete accessibility tree
        # for its previous/default document before the requested URL commits.
        # Wait for bound body content instead of treating element count alone
        # as destination readiness.
        for _ in range(60):
            self.sleep(0.5)
            current = backend.snapshot()
            self._raise_for_security(current)
            if target_visible(current):
                return current
        return current

    @staticmethod
    def _right_region(snapshot: DesktopSnapshot, element: DesktopElement) -> bool:
        return element.left >= snapshot.left + int(snapshot.width * 0.28)

    @staticmethod
    def _chat_input(snapshot: DesktopSnapshot) -> DesktopElement:
        candidates = [
            element
            for element in snapshot.elements
            if element.enabled
            and (
                element.control_type.casefold() == "edit"
                or (
                    element.control_type.casefold() == "group"
                    and element.automation_id.casefold() == "chat-input"
                )
            )
            and BossDesktopExecutionRunner._right_region(snapshot, element)
            and element.top >= snapshot.top + int(snapshot.height * 0.55)
            and element.width >= 120
            and element.height >= 28
        ]
        if not candidates:
            raise BossDesktopBindingMismatch("没有识别到唯一可用的 BOSS 消息输入框")
        candidates.sort(key=lambda value: (value.bottom, value.width * value.height), reverse=True)
        selected = candidates[0]
        if len(candidates) > 1 and candidates[1].bottom == selected.bottom:
            raise BossDesktopBindingMismatch("BOSS 页面存在多个同等输入控件，已停止发送")
        return selected

    @staticmethod
    def _bound_chat_visible(
        snapshot: DesktopSnapshot,
        request: BossDesktopExecutionRequest,
        *,
        company_prebound: bool = False,
    ) -> bool:
        # Only the active conversation pane is authoritative.  The left-hand
        # list may contain the bound recruiter, job and anchor even while a
        # different conversation is selected.
        text = " ".join(
            element.name
            for element in snapshot.elements
            if BossDesktopExecutionRunner._right_region(snapshot, element)
        )
        recruiter_visible = _contains_text(text, request.recruiter_name)
        job_visible = _contains_text(text, request.job_title)
        chat_input_visible = any(
            element.enabled
            and (
                element.control_type.casefold() == "edit"
                or (
                    element.control_type.casefold() == "group"
                    and element.automation_id.casefold() == "chat-input"
                )
            )
            and BossDesktopExecutionRunner._right_region(snapshot, element)
            and element.top >= snapshot.top + int(snapshot.height * 0.55)
            and element.width >= 120
            and element.height >= 28
            for element in snapshot.elements
        )
        identity_visible = (
            recruiter_visible or job_visible
            if company_prebound
            else (
                recruiter_visible
                and job_visible
                and _company_visible(text, request.company_name)
            )
        )
        return bool(
            chat_input_visible
            and identity_visible
            and (
                request.conversation_mode == "initial_outreach"
                or _contains_text(text, request.expected_inbound_text)
            )
        )

    @staticmethod
    def _conversation_candidate(
        snapshot: DesktopSnapshot,
        request: BossDesktopExecutionRequest,
    ) -> DesktopElement:
        boundary = snapshot.left + int(snapshot.width * 0.48)
        list_candidates = [
            element
            for element in snapshot.elements
            if element.enabled
            and element.right <= boundary
            and element.control_type.casefold() == "listitem"
            and _contains_text(element.name, request.recruiter_name)
            and (
                _company_visible(element.name, request.company_name)
                or _contains_text(element.name, request.job_title)
                or (
                    bool(request.expected_inbound_text)
                    and _contains_text(element.name, request.expected_inbound_text)
                )
            )
        ]
        candidates = list_candidates
        if not candidates:
            expected = _normalized_text(request.recruiter_name)
            candidates = [
                element
                for element in snapshot.elements
                if element.enabled
                and element.right <= boundary
                and _normalized_text(element.name) == expected
            ]
        unique_by_rectangle: dict[tuple[int, int, int, int], DesktopElement] = {}
        for element in candidates:
            unique_by_rectangle.setdefault(
                (element.left, element.top, element.right, element.bottom),
                element,
            )
        candidates = list(unique_by_rectangle.values())
        if len(candidates) != 1:
            raise BossDesktopBindingMismatch(
                "无法在 BOSS 会话列表中唯一定位已绑定招聘者"
            )
        return candidates[0]

    @staticmethod
    def _attachment_control(snapshot: DesktopSnapshot) -> DesktopElement:
        allowed = {_normalized_text(value) for value in BOSS_ATTACHMENT_ACTION_LABELS}
        candidates = [
            element
            for element in snapshot.elements
            if element.enabled
            and _normalized_text(element.name) in allowed
            and element.control_type.casefold()
            in {"button", "hyperlink", "listitem", "text"}
            and element.left >= snapshot.left + int(snapshot.width * 0.30)
            and element.top >= snapshot.top + int(snapshot.height * 0.55)
        ]
        unique_by_rectangle: dict[tuple[int, int, int, int], DesktopElement] = {}
        role_priority = {"button": 0, "hyperlink": 1, "listitem": 2, "text": 3}
        for candidate in candidates:
            rectangle = (
                candidate.left,
                candidate.top,
                candidate.right,
                candidate.bottom,
            )
            current = unique_by_rectangle.get(rectangle)
            if current is None or role_priority.get(
                candidate.control_type.casefold(), 99
            ) < role_priority.get(current.control_type.casefold(), 99):
                unique_by_rectangle[rectangle] = candidate
        controls = list(unique_by_rectangle.values())
        if len(controls) != 1:
            raise BossDesktopBindingMismatch(
                f"BOSS 简历附件控件数量为{len(controls)}，必须唯一"
            )
        return controls[0]

    @staticmethod
    def _attachment_staged(
        snapshot: DesktopSnapshot,
        request: BossDesktopExecutionRequest,
    ) -> bool:
        """Return true only for an exact filename still bound to the composer.

        A filename in an older chat bubble must never be mistaken for a newly
        staged attachment.  The conservative geometry check intentionally
        rejects uncertain page variants and lets the no-retry path handle any
        upload that may already have been transmitted.
        """

        if not request.attachment_display_name:
            return False
        try:
            input_element = BossDesktopExecutionRunner._chat_input(snapshot)
        except BossDesktopBindingMismatch:
            return False
        for element in snapshot.elements:
            if not _contains_text(element.name, request.attachment_display_name):
                continue
            horizontal_overlap = min(
                element.right, input_element.right
            ) - max(element.left, input_element.left)
            near_composer = bool(
                horizontal_overlap > 0
                and element.bottom >= input_element.top - 30
                and element.top <= input_element.bottom + 30
            )
            if near_composer:
                return True
        return False

    @staticmethod
    def _attachment_delivery_confirmed(
        snapshot: DesktopSnapshot,
        request: BossDesktopExecutionRequest,
        *,
        before_state_hash: str,
    ) -> bool:
        if not request.attachment_display_name:
            return True
        filename_visible = any(
            _contains_text(element.name, request.attachment_display_name)
            for element in snapshot.elements
        )
        return bool(
            snapshot.visible_state_hash != before_state_hash
            and filename_visible
            and not BossDesktopExecutionRunner._attachment_staged(snapshot, request)
        )

    @staticmethod
    def _initial_outreach_navigation_control(
        snapshot: DesktopSnapshot,
        request: BossDesktopExecutionRequest,
    ) -> DesktopElement | None:
        """Return the unique exact-job "continue chat" control, if present.

        This navigation is intentionally unavailable to ordinary HR replies.
        It never accepts "立即沟通" or another application label, and it is
        only usable while the visible page already proves the bound company
        and job.  Accessibility wrappers sharing one rectangle are collapsed
        to the highest-priority actionable role.
        """

        if request.conversation_mode != "initial_outreach":
            return None
        if not (
            _contains_text(snapshot.visible_text, request.job_title)
            and _company_visible(snapshot.visible_text, request.company_name)
            and _contains_text(snapshot.visible_text, request.recruiter_name)
        ):
            return None
        expected = _normalized_text(INITIAL_OUTREACH_NAVIGATION_LABEL)
        candidates = [
            element
            for element in snapshot.elements
            if element.enabled
            and _normalized_text(element.name) == expected
            and element.control_type.casefold()
            in {"button", "hyperlink", "listitem", "text"}
        ]
        by_rectangle: dict[tuple[int, int, int, int], list[DesktopElement]] = {}
        for element in candidates:
            by_rectangle.setdefault(
                (element.left, element.top, element.right, element.bottom),
                [],
            ).append(element)
        if not by_rectangle:
            return None
        if len(by_rectangle) != 1:
            raise BossDesktopBindingMismatch(
                "BOSS 精确岗位页存在多个“继续沟通”控件，已停止且不会发送"
            )
        wrappers = next(iter(by_rectangle.values()))
        role_priority = {"button": 0, "hyperlink": 1, "listitem": 2, "text": 3}
        wrappers.sort(
            key=lambda element: role_priority.get(
                element.control_type.casefold(),
                99,
            )
        )
        return wrappers[0]

    def _prepare_hr_message(
        self,
        backend: BossDesktopBackend,
        request: BossDesktopExecutionRequest,
        snapshot: DesktopSnapshot,
    ) -> _PreparedDesktopAction:
        self._raise_for_security(snapshot)
        company_prebound = bool(
            request.conversation_mode == "initial_outreach"
            and self._initial_outreach_prebound_preview_id == request.preview_id
        )
        if not self._bound_chat_visible(
            snapshot,
            request,
            company_prebound=company_prebound,
        ):
            navigation = self._initial_outreach_navigation_control(
                snapshot,
                request,
            )
            target_path = urlparse(request.target_url).path
            exact_initial_outreach_target = bool(
                request.conversation_mode == "initial_outreach"
                and (
                    "/job_detail/" in target_path
                    or "/weijd-job/" in target_path
                )
            )
            # Immediately after a confirmed application, BOSS can render the
            # exact job page before changing its action from application to
            # "继续沟通".  Wait read-only for that single bound navigation
            # control instead of falling through to the unrelated global chat
            # list.  This is still before text entry or approval consumption.
            exact_initial_outreach_page = bool(
                exact_initial_outreach_target
                and _contains_text(snapshot.visible_text, request.job_title)
                and _company_visible(snapshot.visible_text, request.company_name)
            )
            if navigation is None and exact_initial_outreach_page:
                deadline = time.monotonic() + 8.0
                while time.monotonic() < deadline:
                    self.sleep(0.25)
                    snapshot = backend.snapshot()
                    self._raise_for_security(snapshot)
                    if self._bound_chat_visible(snapshot, request):
                        break
                    navigation = self._initial_outreach_navigation_control(
                        snapshot,
                        request,
                    )
                    if navigation is not None:
                        break
            if navigation is not None:
                backend.click(snapshot, navigation)
                # The exact job page already proved company + job before the
                # unique "继续沟通" navigation.  The page also proves the
                # recruiter before the click.  BOSS may omit either company or
                # job from the destination header, so accept one echoed
                # recruiter/job identity after a bounded wait.  No control is
                # clicked again while waiting.
                deadline = time.monotonic() + 10.0
                while True:
                    self.sleep(0.25)
                    snapshot = backend.snapshot()
                    self._raise_for_security(snapshot)
                    if self._bound_chat_visible(
                        snapshot,
                        request,
                        company_prebound=True,
                    ):
                        break
                    if time.monotonic() >= deadline:
                        evidence = self.browser_runtime.save_text_evidence(
                            "boss_initial_outreach_destination_failure",
                            request.target_url,
                            snapshot.visible_text,
                        )
                        raise BossDesktopBindingMismatch(
                            "BOSS“继续沟通”后的会话未显示已绑定招聘者或岗位，"
                            f"已停止且不会发送；evidence={evidence.name}"
                        )
                if not self._bound_chat_visible(
                    snapshot,
                    request,
                    company_prebound=True,
                ):
                    raise BossDesktopBindingMismatch(
                        "BOSS“继续沟通”后的会话身份不可确认，已停止且不会发送"
                    )
                self._initial_outreach_prebound_preview_id = request.preview_id
                company_prebound = True
            elif exact_initial_outreach_page and not self._bound_chat_visible(
                snapshot,
                request,
            ):
                # An exact-job session must never degrade into guessing a row
                # in the global conversation list. If the recruiter-bound
                # continuation control did not become available in the bounded
                # settle window, fail before typing or consuming approval.
                raise BossDesktopBindingMismatch(
                    "BOSS 精确岗位页未显示唯一的已绑定招聘者和继续沟通入口；"
                    "已停止且不会发送"
                )
            if not self._bound_chat_visible(
                snapshot,
                request,
                company_prebound=company_prebound,
            ):
                candidate = self._conversation_candidate(snapshot, request)
                backend.click(snapshot, candidate)
                self.sleep(0.75)
                snapshot = backend.snapshot()
                self._raise_for_security(snapshot)
        if not self._bound_chat_visible(
            snapshot,
            request,
            company_prebound=company_prebound,
        ):
            raise BossDesktopBindingMismatch(
                "BOSS 当前会话未同时匹配招聘者、公司/岗位和最新消息"
            )
        control = self._chat_input(snapshot)
        control_identity = control.stable_payload()
        # A content-editable control may expose the pasted value as its UIA
        # name.  Text changes are expected between paste and Enter; the stable
        # control identity is its role, automation id and rectangle.
        control_identity["name"] = ""
        attachment_control = (
            self._attachment_control(snapshot)
            if request.attachment_path
            else None
        )
        attachment_identity = (
            attachment_control.stable_payload()
            if attachment_control is not None
            else {}
        )
        stable = {
            "kind": "hr_message",
            "conversation_mode": request.conversation_mode,
            "conversation_id": request.conversation_id,
            "initial_outreach_company_prebound": company_prebound,
            "window": _normalized_text(snapshot.window_title),
            "recruiter": _normalized_text(request.recruiter_name),
            "company": _normalized_text(request.company_name),
            "job": _normalized_text(request.job_title),
            "inbound": _normalized_text(request.expected_inbound_text),
            "control": control_identity,
            "attachment": {
                "sha256": request.attachment_sha256,
                "display_name": request.attachment_display_name,
                "control": attachment_identity,
            },
        }
        return _PreparedDesktopAction(
            snapshot=snapshot,
            control=control,
            page_snapshot_hash=_canonical_hash(stable),
            control_hash=_canonical_hash(
                {
                    "messageInput": control_identity,
                    "attachmentControl": attachment_identity,
                }
            ),
            attachment_control=attachment_control,
        )

    def _revalidate_staged_attachment(
        self,
        backend: BossDesktopBackend,
        request: BossDesktopExecutionRequest,
        prepared: _PreparedDesktopAction,
    ) -> _PreparedDesktopAction:
        current = backend.snapshot()
        self._raise_for_security(current)
        if not self._bound_chat_visible(current, request):
            raise BossDesktopBindingMismatch(
                "BOSS 简历暂存后会话、招聘者、公司或岗位绑定发生变化"
            )
        if not self._attachment_staged(current, request):
            raise BossDesktopBindingMismatch(
                "BOSS 未在当前会话输入区显示绑定的简历文件名"
            )
        input_control = self._chat_input(current)
        original_identity = prepared.control.stable_payload()
        current_identity = input_control.stable_payload()
        original_identity["name"] = ""
        current_identity["name"] = ""
        if current_identity != original_identity:
            raise BossDesktopBindingMismatch(
                "BOSS 简历暂存后消息输入控件发生变化"
            )
        return _PreparedDesktopAction(
            snapshot=current,
            control=input_control,
            page_snapshot_hash=_canonical_hash(
                {
                    "conversation": request.conversation_id,
                    "attachmentSha256": request.attachment_sha256,
                    "attachmentDisplayName": request.attachment_display_name,
                    "input": current_identity,
                }
            ),
            control_hash=_canonical_hash(current_identity),
        )

    @staticmethod
    def _application_control(snapshot: DesktopSnapshot) -> DesktopElement:
        allowed = {_normalized_text(value) for value in APPLICATION_ACTION_LABELS}
        candidates = [
            element
            for element in snapshot.elements
            if element.enabled
            and _normalized_text(element.name) in allowed
            and element.control_type.casefold()
            in {"button", "hyperlink", "listitem", "text"}
        ]
        by_rectangle: dict[tuple[int, int, int, int], list[DesktopElement]] = {}
        for element in candidates:
            by_rectangle.setdefault(
                (element.left, element.top, element.right, element.bottom),
                [],
            ).append(element)
        if len(by_rectangle) != 1:
            rectangles = list(by_rectangle)

            def overlaps(
                left: tuple[int, int, int, int],
                right: tuple[int, int, int, int],
            ) -> bool:
                return bool(
                    min(left[2], right[2]) > max(left[0], right[0])
                    and min(left[3], right[3]) > max(left[1], right[1])
                )

            same_label = len(
                {_normalized_text(element.name) for element in candidates}
            ) == 1
            nested_single_control = bool(
                same_label
                and rectangles
                and all(
                    overlaps(rectangles[0], rectangle)
                    for rectangle in rectangles[1:]
                )
            )
            if nested_single_control:
                by_rectangle = {rectangles[0]: candidates}
        if len(by_rectangle) != 1:
            raise BossDesktopBindingMismatch(
                "没有识别到唯一的 BOSS 投递/沟通按钮"
            )
        wrappers = next(iter(by_rectangle.values()))
        role_priority = {"button": 0, "hyperlink": 1, "listitem": 2, "text": 3}
        wrappers.sort(
            key=lambda element: role_priority.get(
                element.control_type.casefold(),
                99,
            )
        )
        return wrappers[0]

    def _prepare_application(
        self,
        request: BossDesktopExecutionRequest,
        snapshot: DesktopSnapshot,
    ) -> _PreparedDesktopAction:
        self._raise_for_security(snapshot)
        if not _contains_text(snapshot.visible_text, request.job_title) or not _company_visible(
            snapshot.visible_text,
            request.company_name,
        ):
            raise BossDesktopBindingMismatch("BOSS 当前岗位与活动绑定的公司或岗位不一致")
        control = self._application_control(snapshot)
        stable = {
            "kind": "application",
            "window": _normalized_text(snapshot.window_title),
            "company": _normalized_text(request.company_name),
            "job": _normalized_text(request.job_title),
            "control": control.stable_payload(),
        }
        return _PreparedDesktopAction(
            snapshot=snapshot,
            control=control,
            page_snapshot_hash=_canonical_hash(stable),
            control_hash=_canonical_hash(control.stable_payload()),
        )

    def _prepare(
        self,
        backend: BossDesktopBackend,
        request: BossDesktopExecutionRequest,
        snapshot: DesktopSnapshot,
    ) -> _PreparedDesktopAction:
        if request.action_kind == "hr_message":
            return self._prepare_hr_message(backend, request, snapshot)
        return self._prepare_application(request, snapshot)

    def _prepare_initial_action(
        self,
        backend: BossDesktopBackend,
        request: BossDesktopExecutionRequest,
        snapshot: DesktopSnapshot,
        *,
        settle_seconds: float = 6.0,
    ) -> _PreparedDesktopAction:
        """Bind the first action after a short, read-only UI settle window.

        Chrome can expose the exact BOSS job identity before the SPA renders its
        application hyperlink.  Treating that ordinary render race as a failed
        application makes serial batches slow and noisy.  We only wait when the
        exact company and job are already visible and *no* application control
        exists; an ambiguous control set or any identity mismatch still fails
        closed immediately.  No control is clicked in this settle window.
        """

        if request.action_kind != "application":
            return self._prepare(backend, request, snapshot)
        deadline = time.monotonic() + max(0.0, settle_seconds)
        current = snapshot
        allowed = {_normalized_text(value) for value in APPLICATION_ACTION_LABELS}
        while True:
            try:
                return self._prepare_application(request, current)
            except BossDesktopBindingMismatch:
                exact_identity_visible = bool(
                    _contains_text(current.visible_text, request.job_title)
                    and _company_visible(current.visible_text, request.company_name)
                )
                visible_action_candidates = [
                    element
                    for element in current.elements
                    if element.enabled
                    and _normalized_text(element.name) in allowed
                    and element.control_type.casefold()
                    in {"button", "hyperlink", "listitem", "text"}
                ]
                if (
                    not exact_identity_visible
                    or visible_action_candidates
                    or time.monotonic() >= deadline
                ):
                    raise
                self.sleep(0.25)
                current = backend.snapshot()
                self._raise_for_security(current)

    def _confirm_hr_message(
        self,
        snapshot: DesktopSnapshot,
        request: BossDesktopExecutionRequest,
        input_element: DesktopElement,
        before_state_hash: str,
        before_snapshot: DesktopSnapshot | None = None,
    ) -> bool:
        def visible_message_text(value: DesktopSnapshot) -> str:
            return " ".join(
                element.name
                for element in value.elements
                if element.bottom <= input_element.top
                and element.top >= value.top + int(value.height * 0.18)
            )

        visible_outgoing = visible_message_text(snapshot)
        visible_before = (
            visible_message_text(before_snapshot)
            if before_snapshot is not None
            else ""
        )
        input_values = " ".join(
            element.name
            for element in snapshot.elements
            if (
                element.control_type.casefold() == "edit"
                or element.automation_id.casefold() == "chat-input"
            )
            and element.top >= snapshot.top + int(snapshot.height * 0.55)
        )
        exact_after = _contains_text(visible_outgoing, request.expected_text)
        exact_before = _contains_text(visible_before, request.expected_text)
        normalized_expected = _normalized_text(request.expected_text)
        leading_anchor = normalized_expected[:64]
        trailing_anchor = normalized_expected[-64:]
        anchored_after = bool(
            len(normalized_expected) >= 128
            and leading_anchor
            and trailing_anchor
            and leading_anchor in _normalized_text(visible_outgoing)
            and trailing_anchor in _normalized_text(visible_outgoing)
        )
        anchored_before = bool(
            len(normalized_expected) >= 128
            and leading_anchor in _normalized_text(visible_before)
            and trailing_anchor in _normalized_text(visible_before)
        )
        return bool(
            snapshot.visible_state_hash != before_state_hash
            and ((exact_after and not exact_before) or (anchored_after and not anchored_before))
            and not _contains_text(input_values, request.expected_text)
        )

    def _confirm_application(
        self,
        snapshot: DesktopSnapshot,
        before_state_hash: str,
    ) -> bool:
        if snapshot.visible_state_hash == before_state_hash:
            return False
        return any(
            _contains_text(snapshot.visible_text, marker)
            for marker in APPLICATION_SUCCESS_MARKERS
        )

    def execute(self, payload: dict[str, Any]) -> tuple[int, dict[str, object]]:
        self._initial_outreach_prebound_preview_id = ""
        try:
            request = BossDesktopExecutionRequest.from_payload(payload)
        except ValueError as exc:
            return 6, {
                "status": "blocked",
                "reason": str(exc),
                "externalWritePerformed": False,
            }
        access_grant = None
        action_consumed = False
        execution_preview_id = ""
        try:
            access_grant = self.boss_access.reserve(
                entry_point=request.access_entry_point,
                operation_kind=request.action_kind,
                external_write_intent=True,
                request_fingerprint=request.access_request_fingerprint,
                lease_seconds=10 * 60,
            )
            backend = self.backend_factory()
            with self.session_factory(request.target_url):
                snapshot = backend.wait_for_snapshot()
                snapshot = self._recover_browser_shell_once(
                    backend,
                    request,
                    snapshot,
                )
                prepared = self._prepare_initial_action(backend, request, snapshot)
                stored = self.approval_store.register_preview(
                    request_preview_id=request.preview_id,
                    binding_hash=request.binding_hash,
                    page_snapshot_hash=prepared.page_snapshot_hash,
                    final_control_hash=prepared.control_hash,
                    target_url=request.target_url,
                    final_control={
                        "kind": "windows_visible_ui",
                        "actionKind": request.action_kind,
                        **prepared.control.stable_payload(),
                        **(
                            {
                                "attachmentControl": (
                                    prepared.attachment_control.stable_payload()
                                ),
                                "attachmentSha256": request.attachment_sha256,
                                "attachmentDisplayName": (
                                    request.attachment_display_name
                                ),
                            }
                            if prepared.attachment_control is not None
                            else {}
                        ),
                    },
                    ready=True,
                )
                execution_preview_id = str(stored["executionPreviewId"])
                grant = self.approval_store.approve_from_automation_campaign(
                    execution_preview_id,
                    plugin_name=BOSS_PLUGIN_NAME,
                    job_title=request.job_title,
                    action_kind=request.action_kind,
                    campaign_id=request.campaign_id,
                )

                def revalidate() -> _PreparedDesktopAction:
                    current = self._prepare(backend, request, backend.snapshot())
                    if (
                        current.page_snapshot_hash != prepared.page_snapshot_hash
                        or current.control_hash != prepared.control_hash
                    ):
                        raise BossDesktopBindingMismatch(
                            "BOSS 会话、岗位或输入控件在最终动作前发生变化"
                        )
                    return current

                fresh = revalidate()
                self.approval_store.consume(
                    grant,
                    observed_binding_hash=request.binding_hash,
                    observed_page_snapshot_hash=fresh.page_snapshot_hash,
                    observed_final_control_hash=fresh.control_hash,
                )
                action_consumed = True
                before_state_hash = fresh.snapshot.visible_state_hash
                confirmation_before = fresh.snapshot
                if request.action_kind == "hr_message":
                    if request.attachment_path:
                        if fresh.attachment_control is None:
                            raise BossDesktopBindingMismatch(
                                "BOSS 简历附件请求缺少已绑定上传控件"
                            )
                        backend.upload_attachment(
                            fresh.snapshot,
                            fresh.attachment_control,
                            Path(request.attachment_path),
                            before_click=lambda: revalidate(),
                        )
                        self.sleep(0.8)
                        staged = self._revalidate_staged_attachment(
                            backend,
                            request,
                            fresh,
                        )
                        confirmation_before = staged.snapshot
                        before_state_hash = staged.snapshot.visible_state_hash

                        def revalidate_staged() -> _PreparedDesktopAction:
                            return self._revalidate_staged_attachment(
                                backend,
                                request,
                                fresh,
                            )

                        backend.send_text(
                            staged.snapshot,
                            staged.control,
                            request.expected_text,
                            before_click=revalidate_staged,
                        )
                    else:
                        backend.send_text(
                            fresh.snapshot,
                            fresh.control,
                            request.expected_text,
                            before_click=lambda: revalidate(),
                        )
                else:
                    backend.click(fresh.snapshot, fresh.control)
                self.sleep(1.2)
                after = backend.snapshot()
                self._raise_for_security(after)
                attachment_confirmed = not bool(request.attachment_path)
                if request.action_kind == "hr_message":
                    message_confirmed = self._confirm_hr_message(
                        after,
                        request,
                        self._chat_input(confirmation_before),
                        before_state_hash,
                        before_snapshot=confirmation_before,
                    )
                    attachment_confirmed = self._attachment_delivery_confirmed(
                        after,
                        request,
                        before_state_hash=before_state_hash,
                    )
                    confirmed = message_confirmed and attachment_confirmed
                else:
                    confirmed = self._confirm_application(after, before_state_hash)
                recorded = self.approval_store.record_outcome(
                    execution_preview_id,
                    outcome=(
                        "BOSS 可见界面出现绑定动作的明确回显"
                        if confirmed
                        else "桌面动作已经执行，但 BOSS 可见界面没有明确回显"
                    ),
                    confirmed=confirmed,
                )
            if confirmed:
                completed_access = self.boss_access.access_store.finish_access(
                    access_grant,
                    status="completed",
                    result_category="platform_confirmed_external_write",
                    result_detail="BOSS visible desktop UI confirmed the bound action",
                    evidence_summary=(
                        f"execution_preview={execution_preview_id}; "
                        "confirmation=visible_ui; "
                        f"attachment_sha256={request.attachment_sha256}"
                    ),
                    external_write_confirmed=True,
                    platform_confirmation_ref=execution_preview_id,
                )
                local_record: dict[str, object] = {"status": "not_applicable"}
                if request.action_kind == "hr_message":
                    try:
                        local_record = {
                            "status": "recorded",
                            **self.boss_access.automation_store.record_confirmed_outgoing_message(
                                conversation_id=request.conversation_id,
                                opportunity_id=request.opportunity_id,
                                recruiter_name=request.recruiter_name,
                                company_name=request.company_name,
                                job_title=request.job_title,
                                message_text=request.expected_text,
                                platform_confirmation_ref=execution_preview_id,
                                action_type=(
                                    "first_outreach"
                                    if request.conversation_mode == "initial_outreach"
                                    else "recruiter_reply"
                                ),
                                observed_at=str(completed_access.get("completedAt", "")),
                            ),
                        }
                    except Exception as exc:
                        # Platform confirmation remains authoritative.  A local
                        # mirror failure is observable but must never turn a
                        # confirmed send into an unknown outcome or cause retry.
                        local_record = {
                            "status": "failed",
                            "reason": " ".join(str(exc).split())[:1000],
                        }
                return 0, {
                    "status": "completed",
                    "executionBackend": "windows_visible_ui",
                    "submission": {
                        "executionPreviewId": execution_preview_id,
                        "status": str(recorded["status"]),
                        "outcomeConfirmed": True,
                    },
                    "attachmentDelivery": {
                        "available": bool(request.attachment_path),
                        "displayName": request.attachment_display_name,
                        "sha256": request.attachment_sha256,
                        "outcomeConfirmed": bool(
                            attachment_confirmed
                        ),
                    },
                    "localConversationRecord": local_record,
                }
            self.boss_access.access_store.require_manual_action(
                reason_code="external_write_not_platform_confirmed",
                reason_detail="BOSS 桌面动作已执行，但没有识别到明确发送/投递回显",
                evidence_summary=(
                    f"execution_preview={execution_preview_id}; no retry scheduled"
                ),
            )
            self.boss_access.access_store.finish_access(
                access_grant,
                status="unknown_outcome",
                result_category="external_write_not_platform_confirmed",
                result_detail="visible desktop confirmation was absent",
            )
            return 4, {
                "status": "manual_review",
                "executionBackend": "windows_visible_ui",
                "submission": {
                    "executionPreviewId": execution_preview_id,
                    "status": str(recorded["status"]),
                    "outcomeConfirmed": False,
                },
                "reason": "桌面动作结果不明确；系统不会自动重试",
                "attachmentDelivery": {
                    "available": bool(request.attachment_path),
                    "displayName": request.attachment_display_name,
                    "sha256": request.attachment_sha256,
                    "outcomeConfirmed": False,
                },
            }
        except PlatformAccessBlocked as exc:
            return 9, {
                "status": "blocked",
                "reason": str(exc),
                "accessId": exc.access_id,
                "externalWritePerformed": False,
            }
        except BaseException as exc:
            detail = _exception_detail(exc)
            if access_grant is not None:
                if action_consumed:
                    self.boss_access.access_store.require_manual_action(
                        reason_code="desktop_external_write_unknown_outcome",
                        reason_detail=detail[:2000],
                        evidence_summary=(
                            f"execution_preview={execution_preview_id}; no retry scheduled"
                        ),
                    )
                    self.boss_access.access_store.finish_access(
                        access_grant,
                        status="unknown_outcome",
                        result_category="desktop_external_write_unknown_outcome",
                        result_detail=detail[:2000],
                    )
                else:
                    self.boss_access.fail(access_grant, exc)
            return 4, {
                "status": "manual_review",
                "executionBackend": "windows_visible_ui",
                "submission": {
                    "executionPreviewId": execution_preview_id,
                    "status": "unknown_outcome" if action_consumed else "not_started",
                    "outcomeConfirmed": False,
                },
                "reason": f"{detail}；系统不会自动重试",
                "errorType": type(exc).__name__,
            }
