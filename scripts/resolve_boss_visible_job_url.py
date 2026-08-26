from __future__ import annotations

import argparse
from hashlib import sha256
import json
import time
from urllib.parse import urlparse

from desktop_reply_agent.boss_desktop_execution import (
    BossDesktopExecutionRunner,
    PywinautoBossDesktopBackend,
    _company_visible,
    _contains_text,
    _normalized_text,
)
from desktop_reply_agent.boss_platform_access import BossPlatformAccessController
from desktop_reply_agent.browser_automation import BrowserRuntime
from desktop_reply_agent.desktop import window_title_matches


def _find_in_page(backend: PywinautoBossDesktopBackend, snapshot, text: str) -> None:
    import pyautogui
    import pyperclip

    backend.activate(snapshot)
    if not window_title_matches(
        pyautogui.getActiveWindowTitle() or "",
        ["BOSS直聘", "zhipin.com"],
    ):
        raise RuntimeError("当前前台窗口不是BOSS，已停止页面查找")
    previous = None
    try:
        previous = pyperclip.paste()
    except pyperclip.PyperclipException:
        pass
    try:
        pyautogui.hotkey("ctrl", "f")
        time.sleep(0.15)
        pyperclip.copy(text)
        pyautogui.hotkey("ctrl", "v")
        pyautogui.press("enter")
        pyautogui.press("esc")
        time.sleep(1.0)
    finally:
        if previous is not None:
            try:
                pyperclip.copy(previous)
            except pyperclip.PyperclipException:
                pass


def _address_bar_value(backend: PywinautoBossDesktopBackend, window_handle: int) -> str:
    window = backend._desktop().window(handle=window_handle).wrapper_object()
    for control in window.descendants():
        try:
            info = control.element_info
            if str(getattr(info, "automation_id", "")) != "view_1012":
                continue
            try:
                value = str(control.iface_value.CurrentValue or "").strip()
            except Exception:
                value = ""
            if value:
                return value
        except Exception:
            continue
    return ""


def _hyperlink_value(
    backend: PywinautoBossDesktopBackend,
    window_handle: int,
    *,
    name: str,
    rect: tuple[int, int, int, int],
) -> str:
    window = backend._desktop().window(handle=window_handle).wrapper_object()
    for control in window.descendants():
        try:
            info = control.element_info
            rectangle = info.rectangle
            current_rect = (
                int(rectangle.left),
                int(rectangle.top),
                int(rectangle.right),
                int(rectangle.bottom),
            )
            current_name = str(getattr(info, "name", "") or control.window_text() or "")
            if current_rect != rect or not _contains_text(current_name, name):
                continue
            candidates = []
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
                legacy = control.legacy_properties()
                candidates.append(str(legacy.get("Value", "")).strip())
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


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Resolve one exact BOSS job-card URL through visible UI navigation."
    )
    parser.add_argument("--source-url", required=True)
    parser.add_argument("--job-title", required=True)
    parser.add_argument("--company-name", required=True)
    parser.add_argument("--salary-anchor", default="")
    parser.add_argument("--card-anchor", required=True)
    parser.add_argument("--confirm-one-visible-navigation", action="store_true")
    args = parser.parse_args()
    parsed = urlparse(args.source_url)
    if (
        not args.confirm_one_visible_navigation
        or parsed.scheme != "https"
        or parsed.hostname not in {"www.zhipin.com", "m.zhipin.com"}
    ):
        raise SystemExit("explicit confirmation and an official BOSS URL are required")

    access = BossPlatformAccessController()
    fingerprint = sha256(
        (
            "visible_exact_job_navigation|"
            + args.source_url
            + "|"
            + args.company_name
            + "|"
            + args.job_title
            + "|"
            + args.salary_anchor
        ).encode("utf-8")
    ).hexdigest()
    grant = access.reserve(
        entry_point="candidate_automation:visible_exact_job_navigation",
        operation_kind="exact_job_verification",
        external_write_intent=False,
        request_fingerprint=fingerprint,
        lease_seconds=5 * 60,
    )
    try:
        backend = PywinautoBossDesktopBackend()
        with BrowserRuntime().open_visible_session("boss_jobs", args.source_url):
            time.sleep(3.0)
            snapshot = backend.wait_for_snapshot()
            BossDesktopExecutionRunner._raise_for_security(snapshot)
            popup_closers = [
                element
                for element in snapshot.elements
                if element.enabled
                and element.control_type.casefold() == "button"
                and _normalized_text(element.name) == _normalized_text("关闭")
                and snapshot.top + 100 <= element.top <= snapshot.top + 260
                and element.left >= snapshot.left + int(snapshot.width * 0.7)
            ]
            if len(popup_closers) == 1:
                backend.click(snapshot, popup_closers[0])
                time.sleep(0.5)
                snapshot = backend.snapshot()
                BossDesktopExecutionRunner._raise_for_security(snapshot)
            if len(snapshot.elements) < 90:
                reloaders = [
                    element
                    for element in snapshot.elements
                    if element.enabled
                    and element.control_type.casefold() == "button"
                    and element.automation_id == "view_1003"
                ]
                if len(reloaders) != 1:
                    raise RuntimeError(
                        "Chrome browser shell is visible but reload is not unique"
                    )
                backend.click(snapshot, reloaders[0])
                time.sleep(8.0)
                snapshot = backend.snapshot()
                BossDesktopExecutionRunner._raise_for_security(snapshot)
            def matching_cards(current_snapshot):
                return [
                    element
                    for element in current_snapshot.elements
                    if element.enabled
                    and element.control_type.casefold() == "listitem"
                    and _contains_text(element.name, args.job_title)
                    and _company_visible(element.name, args.company_name)
                    and (
                        not args.salary_anchor.strip()
                        or _contains_text(element.name, args.salary_anchor)
                    )
                    and _contains_text(element.name, args.card_anchor)
                ]

            cards = matching_cards(snapshot)
            if len(cards) == 0:
                _find_in_page(backend, snapshot, args.salary_anchor)
                snapshot = backend.snapshot()
                BossDesktopExecutionRunner._raise_for_security(snapshot)
                cards = matching_cards(snapshot)
            if len(cards) != 1:
                raise RuntimeError("BOSS列表中没有唯一匹配的目标岗位卡片")
            card = cards[0]
            if (
                card.center.y < snapshot.top + 150
                or card.center.y > snapshot.bottom - 80
            ):
                _find_in_page(backend, snapshot, args.job_title)
                snapshot = backend.snapshot()
                BossDesktopExecutionRunner._raise_for_security(snapshot)
                cards = matching_cards(snapshot)
                if len(cards) != 1:
                    raise RuntimeError("BOSS页面查找后目标岗位卡片不再唯一")
                card = cards[0]
            links = [
                element
                for element in snapshot.elements
                if element.enabled
                and element.control_type.casefold() == "hyperlink"
                and element.left >= card.left
                and element.right <= card.right
                and element.top >= card.top
                and element.bottom <= card.bottom
                and _contains_text(element.name, args.job_title)
                and (
                    not args.salary_anchor.strip()
                    or _contains_text(element.name, args.salary_anchor)
                )
            ]
            if len(links) != 1:
                raise RuntimeError("BOSS目标岗位卡片内没有唯一标题链接")
            link = links[0]
            resolved_url = _hyperlink_value(
                backend,
                snapshot.window_handle,
                name=args.job_title,
                rect=(link.left, link.top, link.right, link.bottom),
            )
            backend.click(snapshot, link)
            time.sleep(2.0)
            after = backend.snapshot()
            BossDesktopExecutionRunner._raise_for_security(after)
            resolved_url = resolved_url or _address_bar_value(
                backend,
                after.window_handle,
            )
            resolved = urlparse(resolved_url)
            if (
                resolved.scheme != "https"
                or resolved.hostname not in {"www.zhipin.com", "m.zhipin.com"}
                or "/job_detail/" not in resolved.path.casefold()
            ):
                raise RuntimeError("岗位卡已点击，但没有解析到唯一BOSS详情URL")
            if not (
                _contains_text(after.visible_text, args.job_title)
                and _company_visible(after.visible_text, args.company_name)
            ):
                raise RuntimeError("详情页URL已变化，但岗位和公司没有同时匹配")
            result = {
                "resolvedUrl": resolved_url,
                "jobTitle": args.job_title,
                "companyName": args.company_name,
                "salaryAnchor": args.salary_anchor,
                "visibleBindingConfirmed": True,
            }
        access.finish_read(
            grant,
            result_category="visible_exact_job_navigation",
            result_detail="one exact BOSS card was opened and its official detail URL resolved",
            evidence_summary=(
                f"company={args.company_name};job={args.job_title};write=false"
            ),
        )
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except BaseException as exc:
        access.fail(grant, exc)
        raise


if __name__ == "__main__":
    raise SystemExit(main())
