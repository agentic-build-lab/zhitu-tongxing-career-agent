from __future__ import annotations

from hashlib import sha256
import json
import time

from desktop_reply_agent.boss_desktop_execution import (
    BOSS_CHAT_URL,
    BossDesktopExecutionRunner,
    PywinautoBossDesktopBackend,
    _normalized_text,
)
from desktop_reply_agent.boss_platform_access import BossPlatformAccessController
from desktop_reply_agent.browser_automation import BrowserRuntime


def main() -> int:
    boss_access = BossPlatformAccessController()
    grant = boss_access.reserve(
        entry_point="candidate_automation:visible_chat_readonly_recovery",
        operation_kind="inbox_read",
        external_write_intent=False,
        request_fingerprint=sha256(
            b"visible_chat_readonly_recovery|close_crash_prompt_and_reload|v1"
        ).hexdigest(),
        lease_seconds=5 * 60,
    )
    try:
        backend = PywinautoBossDesktopBackend()
        with BrowserRuntime().open_visible_session("boss_jobs", BOSS_CHAT_URL):
            time.sleep(3)
            snapshot = backend.wait_for_snapshot()
            BossDesktopExecutionRunner._raise_for_security(snapshot)
            popup_closers = [
                element
                for element in snapshot.elements
                if element.enabled
                and element.control_type.casefold() == "button"
                and _normalized_text(element.name) == _normalized_text("关闭")
                and element.top >= snapshot.top + 100
                and element.top <= snapshot.top + 260
                and element.left >= snapshot.left + int(snapshot.width * 0.7)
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
            if len(reloaders) != 1:
                raise RuntimeError("Chrome reload control is not unique")
            backend.click(snapshot, reloaders[0])
            time.sleep(8)
            snapshot = backend.snapshot()
            BossDesktopExecutionRunner._raise_for_security(snapshot)
            page_elements = [
                {
                    "name": " ".join(element.name.split())[:240],
                    "controlType": element.control_type,
                    "automationId": element.automation_id,
                    "enabled": element.enabled,
                    "rect": [
                        element.left,
                        element.top,
                        element.right,
                        element.bottom,
                    ],
                }
                for element in snapshot.elements
                if element.top >= snapshot.top + 170
                and (
                    element.control_type.casefold()
                    in {"edit", "button", "listitem", "hyperlink"}
                    or any(
                        term in _normalized_text(element.name)
                        for term in (
                            _normalized_text("王女士"),
                            _normalized_text("洲明"),
                            _normalized_text("智显"),
                            _normalized_text("AI Native"),
                            _normalized_text("联系人"),
                        )
                    )
                )
            ][:200]
            result = {
                "windowTitle": snapshot.window_title,
                "elementCount": len(snapshot.elements),
                "pageElements": page_elements,
            }
        boss_access.finish_read(
            grant,
            result_category="visible_chat_readonly_recovered",
            result_detail="Closed Chrome crash prompt and reloaded BOSS chat once",
            evidence_summary=(
                f"elementCount={result['elementCount']};external_write=false"
            ),
        )
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except BaseException as exc:
        boss_access.fail(grant, exc)
        raise


if __name__ == "__main__":
    raise SystemExit(main())
