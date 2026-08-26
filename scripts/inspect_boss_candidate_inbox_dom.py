from __future__ import annotations

from hashlib import sha256
import json

from desktop_reply_agent.boss_job_adapter import BossJobAdapter
from desktop_reply_agent.boss_platform_access import BossPlatformAccessController
from desktop_reply_agent.browser_automation import (
    BrowserPermission,
    BrowserRuntime,
    BrowserSessionOptions,
    require_permission,
)


CHAT_URL = "https://www.zhipin.com/web/geek/chat"


def _clean(value: object, maximum: int = 500) -> str:
    return " ".join(str(value or "").split())[:maximum]


def main() -> int:
    boss_access = BossPlatformAccessController()
    grant = boss_access.reserve(
        entry_point="candidate_automation:visible_inbox_dom_inspection",
        operation_kind="inbox_read",
        external_write_intent=False,
        request_fingerprint=sha256(
            b"visible_inbox_dom_inspection|current_boss_chat_dom|v1"
        ).hexdigest(),
        lease_seconds=5 * 60,
    )
    try:
        options = BrowserSessionOptions(
            adapter_id="boss_jobs",
            headless=False,
            permission=BrowserPermission.READ_ONLY,
        )
        require_permission(options.permission, BrowserPermission.READ_ONLY)
        with BrowserRuntime().open_context(options) as context:
            page = context.pages[0] if context.pages else context.new_page()
            page.goto(CHAT_URL, wait_until="domcontentloaded", timeout=45_000)
            page.wait_for_timeout(3_000)
            BossJobAdapter._ensure_available(page)
            body_text = BossJobAdapter._body_text(page)
            locator = page.locator(
                "input, textarea, [contenteditable='true'], button, a, li, [role]"
            )
            count = min(locator.count(), 300)
            elements: list[dict[str, object]] = []
            for index in range(count):
                element = locator.nth(index)
                try:
                    visible = element.is_visible(timeout=400)
                except Exception:
                    visible = False
                if not visible:
                    continue
                elements.append(
                    {
                        "index": index,
                        "tag": _clean(element.evaluate("node => node.tagName"), 40),
                        "role": _clean(element.get_attribute("role", timeout=400), 80),
                        "class": _clean(element.get_attribute("class", timeout=400), 240),
                        "placeholder": _clean(
                            element.get_attribute("placeholder", timeout=400), 160
                        ),
                        "ariaLabel": _clean(
                            element.get_attribute("aria-label", timeout=400), 160
                        ),
                        "dataId": _clean(
                            element.get_attribute("data-id", timeout=400), 160
                        ),
                        "text": _clean(element.inner_text(timeout=500), 300),
                    }
                )
            result = {
                "url": page.url,
                "title": page.title(),
                "bodyText": _clean(body_text, 12_000),
                "visibleInteractiveCount": len(elements),
                "visibleInteractiveElements": elements,
            }
        boss_access.finish_read(
            grant,
            result_category="visible_inbox_dom_inspected",
            result_detail="Current BOSS candidate inbox DOM inspected read-only",
            evidence_summary=(
                f"visibleInteractiveCount={len(elements)};external_write=false"
            ),
        )
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except BaseException as exc:
        boss_access.fail(grant, exc)
        raise


if __name__ == "__main__":
    raise SystemExit(main())
