from __future__ import annotations

import argparse
from hashlib import sha256
import json
import re
import time

from desktop_reply_agent.boss_desktop_execution import (
    BOSS_CHAT_URL,
    BossDesktopExecutionRunner,
    PywinautoBossDesktopBackend,
    _company_visible,
    _contains_text,
    _normalized_text,
)
from desktop_reply_agent.boss_platform_access import BossPlatformAccessController
from desktop_reply_agent.browser_automation import BrowserRuntime


_CONVERSATION_TIME_PREFIX = re.compile(r"^\s*(?:\d{1,2}:\d{2}|昨天|星期[一二三四五六日天]|\d{1,2}月\d{1,2}日)")


def _prefer_real_conversation_rows(candidates):  # type: ignore[no-untyped-def]
    """Discard contact-search hints when a real message-preview row is present.

    BOSS may render a contact-search suggestion and the matching conversation
    at the same time.  Both contain recruiter, company and job, but only the
    conversation row starts with a platform time/date and carries a message
    preview.  Treating the suggestion as a second conversation creates a false
    identity ambiguity.
    """

    timed_rows = [
        element
        for element in candidates
        if _CONVERSATION_TIME_PREFIX.search(" ".join(element.name.split()))
    ]
    return timed_rows or candidates


def main() -> int:
    parser = argparse.ArgumentParser(description="Inspect the visible BOSS chat UI without writing.")
    parser.add_argument("--company", required=True)
    parser.add_argument("--job-title", required=True)
    parser.add_argument("--search", default="")
    parser.add_argument("--open-recruiter", default="")
    parser.add_argument("--read-only-monitor", action="store_true")
    args = parser.parse_args()
    company = _normalized_text(args.company)
    job_title = _normalized_text(args.job_title)

    boss_access = BossPlatformAccessController()
    fingerprint = sha256(
        (
            "visible-chat-inspection|"
            f"{args.company}|{args.job_title}|{args.search}|{args.open_recruiter}"
        ).encode("utf-8")
    ).hexdigest()
    grant = boss_access.reserve(
        entry_point=(
            "candidate_automation:exact_conversation_monitor"
            if args.read_only_monitor
            else "candidate_automation:visible_chat_inspection"
        ),
        operation_kind="inbox_read",
        read_only_monitor=args.read_only_monitor,
        external_write_intent=False,
        request_fingerprint=fingerprint,
        lease_seconds=5 * 60,
    )
    try:
        backend = PywinautoBossDesktopBackend()
        with BrowserRuntime().open_visible_session("boss_jobs", BOSS_CHAT_URL):
            time.sleep(4)
            snapshot = backend.wait_for_snapshot()
            BossDesktopExecutionRunner._raise_for_security(snapshot)
            if args.search.strip():
                def search_controls(current_snapshot):  # type: ignore[no-untyped-def]
                    return [
                        element
                        for element in current_snapshot.elements
                        if element.enabled
                        and element.control_type.casefold() == "edit"
                        and "搜索30天内的联系人" in element.name
                    ]

                search_inputs = search_controls(snapshot)
                if len(search_inputs) != 1:
                    popup_closers = [
                        element
                        for element in snapshot.elements
                        if element.enabled
                        and element.control_type.casefold() == "button"
                        and _normalized_text(element.name)
                        == _normalized_text("关闭")
                        and element.top >= snapshot.top + 100
                        and element.top <= snapshot.top + 260
                        and element.left
                        >= snapshot.left + int(snapshot.width * 0.7)
                    ]
                    if len(popup_closers) == 1:
                        backend.click(snapshot, popup_closers[0])
                        time.sleep(1)
                        snapshot = backend.snapshot()
                        BossDesktopExecutionRunner._raise_for_security(snapshot)
                    reloaders = [
                        element
                        for element in snapshot.elements
                        if element.enabled
                        and element.control_type.casefold() == "button"
                        and (
                            element.automation_id == "view_1003"
                            or _normalized_text(element.name)
                            in {
                                _normalized_text("重新加载"),
                                _normalized_text("刷新"),
                            }
                        )
                    ]
                    if len(reloaders) == 1:
                        backend.click(snapshot, reloaders[0])
                        time.sleep(8)
                        snapshot = backend.snapshot()
                        BossDesktopExecutionRunner._raise_for_security(snapshot)
                        search_inputs = search_controls(snapshot)
                if len(search_inputs) != 1:
                    raise RuntimeError("BOSS chat contact search input was not unique")
                import pyautogui
                import pyperclip

                backend.activate(snapshot)
                pyautogui.FAILSAFE = True
                pyautogui.click(
                    search_inputs[0].center.x,
                    search_inputs[0].center.y,
                )
                previous_clipboard = None
                try:
                    previous_clipboard = pyperclip.paste()
                except pyperclip.PyperclipException:
                    pass
                try:
                    pyperclip.copy(args.search.strip())
                    pyautogui.hotkey("ctrl", "a")
                    pyautogui.hotkey("ctrl", "v")
                    time.sleep(3)
                    snapshot = backend.snapshot()
                    BossDesktopExecutionRunner._raise_for_security(snapshot)
                finally:
                    if previous_clipboard is not None:
                        try:
                            pyperclip.copy(previous_clipboard)
                        except pyperclip.PyperclipException:
                            pass
            if args.open_recruiter.strip():
                recruiter = _normalized_text(args.open_recruiter)
                conversation_candidates = [
                    element
                    for element in snapshot.elements
                    if element.enabled
                    and element.control_type.casefold() == "listitem"
                    and recruiter in _normalized_text(element.name)
                    and (
                        _company_visible(element.name, args.company)
                        or _contains_text(element.name, args.job_title)
                    )
                    and element.right <= snapshot.left + int(snapshot.width * 0.5)
                ]
                unique_candidates = {}
                for element in conversation_candidates:
                    unique_candidates.setdefault(
                        (
                            element.left,
                            element.top,
                            element.right,
                            element.bottom,
                        ),
                        element,
                    )
                conversation_candidates = list(unique_candidates.values())
                conversation_candidates = _prefer_real_conversation_rows(
                    conversation_candidates
                )
                if len(conversation_candidates) != 1:
                    raise RuntimeError("BOSS recruiter conversation was not unique")
                backend.click(snapshot, conversation_candidates[0])
                time.sleep(3)
                snapshot = backend.snapshot()
                BossDesktopExecutionRunner._raise_for_security(snapshot)
                if not (
                    _company_visible(snapshot.visible_text, args.company)
                    and _contains_text(snapshot.visible_text, args.job_title)
                    and _contains_text(snapshot.visible_text, args.open_recruiter)
                ):
                    raise RuntimeError(
                        "BOSS active conversation does not match the requested "
                        "recruiter, company and job"
                    )
            relevant = []
            for element in snapshot.elements:
                name = " ".join(element.name.split())
                normalized = _normalized_text(name)
                is_identity = bool(
                    normalized
                    and (
                        normalized in company
                        or company in normalized
                        or normalized in job_title
                        or job_title in normalized
                        or company in normalized
                        or job_title in normalized
                        or args.open_recruiter.strip() in name
                    )
                )
                is_interactive = element.control_type.casefold() in {
                    "edit",
                    "button",
                    "hyperlink",
                    "listitem",
                }
                if not is_identity and not is_interactive:
                    continue
                relevant.append(
                    {
                        "name": name[:240],
                        "controlType": element.control_type,
                        "automationId": element.automation_id,
                        "enabled": element.enabled,
                        "rect": [element.left, element.top, element.right, element.bottom],
                    }
                )
            result = {
                "windowTitle": snapshot.window_title,
                "elementCount": len(snapshot.elements),
                "companyMentioned": _company_visible(
                    snapshot.visible_text,
                    args.company,
                ),
                "jobMentioned": _contains_text(
                    snapshot.visible_text,
                    args.job_title,
                ),
                "searchText": args.search.strip(),
                "openedRecruiter": args.open_recruiter.strip(),
                "relevantElements": relevant[:160],
                "bottomRightElements": [
                    {
                        "name": " ".join(element.name.split())[:240],
                        "controlType": element.control_type,
                        "automationId": element.automation_id,
                        "enabled": element.enabled,
                        "rect": [element.left, element.top, element.right, element.bottom],
                    }
                    for element in snapshot.elements
                    if element.left >= snapshot.left + int(snapshot.width * 0.32)
                    and element.top >= snapshot.top + int(snapshot.height * 0.68)
                    and element.width >= 40
                    and element.height >= 18
                ][:120],
                "activePaneTextElements": [
                    {
                        "name": " ".join(element.name.split())[:500],
                        "controlType": element.control_type,
                        "automationId": element.automation_id,
                        "enabled": element.enabled,
                        "rect": [element.left, element.top, element.right, element.bottom],
                    }
                    for element in snapshot.elements
                    if element.left >= snapshot.left + int(snapshot.width * 0.42)
                    and element.top >= snapshot.top + int(snapshot.height * 0.16)
                    and " ".join(element.name.split())
                ][:240],
            }
        boss_access.finish_read(
            grant,
            result_category="visible_chat_inspection",
            result_detail="BOSS chat inspected without clicking or typing",
            evidence_summary=(
                f"companyMentioned={result['companyMentioned']};"
                f"jobMentioned={result['jobMentioned']};"
                f"relevantElementCount={len(result['relevantElements'])}"
            ),
        )
        print(json.dumps(result, ensure_ascii=True))
        return 0
    except BaseException as exc:
        boss_access.fail(grant, exc)
        raise


if __name__ == "__main__":
    raise SystemExit(main())
