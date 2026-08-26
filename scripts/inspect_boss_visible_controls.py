from __future__ import annotations

import argparse
from hashlib import sha256
import json

from desktop_reply_agent.boss_desktop_execution import (
    BossDesktopExecutionRunner,
    PywinautoBossDesktopBackend,
    _company_visible,
    _contains_text,
    _normalized_text,
)
from desktop_reply_agent.boss_platform_access import BossPlatformAccessController
from desktop_reply_agent.browser_automation import BrowserRuntime


def main() -> int:
    parser = argparse.ArgumentParser(description="Inspect visible BOSS UIA controls without clicking.")
    parser.add_argument("--opportunity-id", required=True)
    parser.add_argument("--target-url", required=True)
    parser.add_argument("--job-title", required=True)
    parser.add_argument("--company-name", required=True)
    parser.add_argument("--text-term", action="append", default=[])
    args = parser.parse_args()

    boss_access = BossPlatformAccessController()
    fingerprint = sha256(
        f"visible-control-inspection|{args.opportunity_id}".encode("utf-8")
    ).hexdigest()
    grant = boss_access.reserve(
        entry_point="candidate_automation:visible_control_inspection",
        operation_kind="exact_job_verification",
        external_write_intent=False,
        request_fingerprint=fingerprint,
        lease_seconds=5 * 60,
    )
    try:
        backend = PywinautoBossDesktopBackend()
        with BrowserRuntime().open_visible_session("boss_jobs", args.target_url):
            snapshot = backend.wait_for_snapshot()
            BossDesktopExecutionRunner._raise_for_security(snapshot)
            keywords = ("沟通", "投递", "聊", "申请", "应聘", "联系")
            controls = []
            for element in snapshot.elements:
                name = " ".join(element.name.split())
                normalized = _normalized_text(name)
                if not name or not any(_normalized_text(word) in normalized for word in keywords):
                    continue
                controls.append(
                    {
                        "name": name[:120],
                        "controlType": element.control_type,
                        "automationId": element.automation_id,
                        "enabled": element.enabled,
                        "rect": [element.left, element.top, element.right, element.bottom],
                    }
                )
            result = {
                "windowTitle": snapshot.window_title,
                "elementCount": len(snapshot.elements),
                "jobVisible": _contains_text(snapshot.visible_text, args.job_title),
                "companyVisible": _company_visible(snapshot.visible_text, args.company_name),
                "candidateControls": controls[:80],
                "matchingElements": [
                    {
                        "name": " ".join(element.name.split())[:300],
                        "controlType": element.control_type,
                        "automationId": element.automation_id,
                        "enabled": element.enabled,
                        "rect": [element.left, element.top, element.right, element.bottom],
                    }
                    for element in snapshot.elements
                    if any(
                        _contains_text(element.name, term)
                        for term in args.text_term
                        if term.strip()
                    )
                ][:120],
            }
        boss_access.finish_read(
            grant,
            result_category="visible_uia_inspection",
            result_detail="Visible controls inspected without clicking",
            evidence_summary=(
                f"jobVisible={result['jobVisible']};"
                f"companyVisible={result['companyVisible']};"
                f"candidateControlCount={len(result['candidateControls'])}"
            ),
        )
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except BaseException as exc:
        boss_access.fail(grant, exc)
        raise


if __name__ == "__main__":
    raise SystemExit(main())
