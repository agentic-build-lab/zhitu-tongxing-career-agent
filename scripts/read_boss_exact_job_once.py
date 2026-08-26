from __future__ import annotations

import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
import time
from urllib.parse import urlparse

from desktop_reply_agent.boss_desktop_execution import (
    APPLICATION_ACTION_LABELS,
    BossDesktopExecutionRunner,
    PywinautoBossDesktopBackend,
    _contains_text,
)
from desktop_reply_agent.boss_job_adapter import BossJobAdapter
from desktop_reply_agent.boss_platform_access import BossPlatformAccessController
from desktop_reply_agent.boss_visible_job_adapter import (
    _ALREADY_CONTACTED_MARKERS,
    _deduplicated_lines,
    extract_visible_jd,
    extract_visible_recruiter,
)
from desktop_reply_agent.browser_automation import BrowserRuntime


def _validate_url(value: str) -> tuple[str, str]:
    parsed = urlparse(value.strip())
    if (
        parsed.scheme != "https"
        or parsed.hostname not in {"www.zhipin.com", "m.zhipin.com"}
        or "/job_detail/" not in parsed.path.casefold()
    ):
        raise SystemExit("--detail-url must be one exact BOSS desktop job URL")
    external_id = BossJobAdapter.detail_external_id(value)
    return BossJobAdapter.canonical_detail_url(value, expected_external_id=external_id), external_id


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Open one exact BOSS job once and capture its visible accessibility text without reloading."
    )
    parser.add_argument("--detail-url", required=True)
    parser.add_argument("--confirm-one-visible-read", action="store_true")
    args = parser.parse_args()
    if not args.confirm_one_visible_read:
        raise SystemExit("--confirm-one-visible-read is required")

    target, external_id = _validate_url(args.detail_url)
    runtime = BrowserRuntime()
    access = BossPlatformAccessController()
    observed_at = datetime.now(timezone.utc).isoformat()
    fingerprint = sha256(
        (
            "two_open_read_after_owner_verification|"
            + external_id
            + "|"
            + observed_at
        ).encode("utf-8")
    ).hexdigest()
    grant = access.reserve(
        entry_point="candidate_automation:two_open_budget_exact_job_read",
        operation_kind="exact_job_verification",
        external_write_intent=False,
        request_fingerprint=fingerprint,
        lease_seconds=5 * 60,
    )
    backend = PywinautoBossDesktopBackend()
    result: dict[str, object] = {}
    try:
        deadline = time.monotonic() + 30.0
        with runtime.open_visible_session("boss_jobs", target):
            snapshot = backend.wait_for_snapshot(timeout_seconds=30.0)
            while True:
                BossDesktopExecutionRunner._raise_for_security(snapshot)
                values = backend.accessible_text(snapshot)
                lines = _deduplicated_lines(values)
                current_url = backend.current_url(snapshot)
                combined = " ".join((snapshot.window_title, *values))
                jd_text = extract_visible_jd(values)
                has_action_state = any(
                    _contains_text(combined, marker)
                    for marker in (*APPLICATION_ACTION_LABELS, *_ALREADY_CONTACTED_MARKERS)
                )
                if jd_text and has_action_state:
                    break
                if time.monotonic() >= deadline:
                    raise RuntimeError(
                        "The exact job page did not expose both a complete JD and an action state within 30 seconds; no reload was attempted"
                    )
                time.sleep(0.25)
                snapshot = backend.snapshot()

            observed_external_id = ""
            try:
                observed_external_id = BossJobAdapter.detail_external_id(current_url)
            except ValueError:
                pass
            if observed_external_id and observed_external_id != external_id:
                raise RuntimeError("The visible BOSS page resolved to a different job id")
            recruiter_name, recruiter_activity = extract_visible_recruiter(values)
            evidence = runtime.save_text_evidence(
                "boss_two_open_exact_detail",
                current_url or target,
                "\n".join(lines),
            )
            result = {
                "externalId": external_id,
                "detailUrl": target,
                "observedUrl": current_url,
                "windowTitle": snapshot.window_title,
                "jdText": jd_text,
                "recruiterName": recruiter_name,
                "recruiterActivityText": recruiter_activity,
                "alreadyContacted": any(
                    _contains_text(combined, marker)
                    for marker in _ALREADY_CONTACTED_MARKERS
                ),
                "newContactAvailable": any(
                    _contains_text(combined, marker)
                    for marker in APPLICATION_ACTION_LABELS
                ),
                "visibleLines": lines,
                "evidencePath": str(evidence),
                "capturedAt": datetime.now(timezone.utc).isoformat(),
                "reloadAttempted": False,
                "externalWritePerformed": False,
            }
    except BaseException as exc:
        access.fail(grant, exc)
        raise
    else:
        access.finish_read(
            grant,
            result_category="two_open_exact_job_captured",
            result_detail="Exact BOSS JD and action state captured in one visible session without reload",
            evidence_summary=(
                f"external_id={external_id};external_write=false;reload=false;"
                f"evidence={result['evidencePath']}"
            ),
        )
        print(json.dumps(result, ensure_ascii=True, indent=2))
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
