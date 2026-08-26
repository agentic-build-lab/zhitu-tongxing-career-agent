from __future__ import annotations

import argparse
from hashlib import sha256
import json
import time
from urllib.parse import urlparse

from desktop_reply_agent.boss_desktop_execution import (
    BossDesktopExecutionRunner,
    PywinautoBossDesktopBackend,
    _normalized_text,
)
from desktop_reply_agent.boss_platform_access import BossPlatformAccessController
from desktop_reply_agent.browser_automation import BrowserRuntime


def _address_bar_value(
    backend: PywinautoBossDesktopBackend,
    window_handle: int,
) -> str:
    window = backend._desktop().window(handle=window_handle).wrapper_object()
    for control in window.descendants():
        try:
            if str(getattr(control.element_info, "automation_id", "")) != "view_1012":
                continue
            return str(control.iface_value.CurrentValue or "").strip()
        except Exception:
            continue
    return ""


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Inspect one visible BOSS search page without opening a job or typing."
    )
    parser.add_argument("--search-url", required=True)
    parser.add_argument("--maximum-elements", type=int, default=250)
    parser.add_argument("--confirm-one-visible-read", action="store_true")
    args = parser.parse_args()
    parsed = urlparse(args.search_url)
    if (
        not args.confirm_one_visible_read
        or parsed.scheme != "https"
        or parsed.hostname != "www.zhipin.com"
        or parsed.path.casefold() != "/web/geek/jobs"
    ):
        raise SystemExit("an explicit confirmation and official BOSS search URL are required")
    if not 50 <= args.maximum_elements <= 500:
        raise SystemExit("--maximum-elements must be between 50 and 500")

    access = BossPlatformAccessController()
    grant = access.reserve(
        entry_point="candidate_automation:visible_search_uia_inspection",
        operation_kind="job_discovery",
        external_write_intent=False,
        request_fingerprint=sha256(
            ("visible_search_uia_inspection|" + args.search_url).encode("utf-8")
        ).hexdigest(),
        lease_seconds=5 * 60,
    )
    try:
        backend = PywinautoBossDesktopBackend()
        with BrowserRuntime().open_visible_session("boss_jobs", args.search_url):
            time.sleep(3)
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
            reloaders = [
                element
                for element in snapshot.elements
                if element.enabled
                and element.control_type.casefold() == "button"
                and element.automation_id == "view_1003"
            ]
            if len(snapshot.elements) < 90:
                if len(reloaders) != 1:
                    raise RuntimeError("Chrome browser shell is visible but reload is not unique")
                backend.click(snapshot, reloaders[0])
                time.sleep(8)
                snapshot = backend.snapshot()
                BossDesktopExecutionRunner._raise_for_security(snapshot)
            address = _address_bar_value(backend, snapshot.window_handle)
            elements = [
                {
                    "name": " ".join(element.name.split())[:1000],
                    "controlType": element.control_type,
                    "automationId": element.automation_id,
                    "enabled": element.enabled,
                    "rect": [element.left, element.top, element.right, element.bottom],
                }
                for element in snapshot.elements
                if element.top >= snapshot.top + 150
                and element.control_type.casefold()
                in {"listitem", "hyperlink", "button", "text"}
                and element.name.strip()
            ][: args.maximum_elements]
            result = {
                "windowTitle": snapshot.window_title,
                "address": address,
                "elementCount": len(snapshot.elements),
                "elements": elements,
            }
        access.finish_read(
            grant,
            result_category="visible_search_uia_inspected",
            result_detail="Visible BOSS search results inspected without opening a job or typing",
            evidence_summary=(
                f"elementCount={result['elementCount']};external_write=false"
            ),
        )
        print(json.dumps(result, ensure_ascii=True))
        return 0
    except BaseException as exc:
        access.fail(grant, exc)
        raise


if __name__ == "__main__":
    raise SystemExit(main())
