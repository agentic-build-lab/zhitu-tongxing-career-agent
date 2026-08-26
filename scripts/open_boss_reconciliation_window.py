"""Open one owner-controlled BOSS chat window for unknown-outcome review."""

from __future__ import annotations

import argparse
from pathlib import Path
import time

from desktop_reply_agent.career_store import CareerRepository
from desktop_reply_agent.candidate_web_server import CandidateWebServer


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--confirm-owner-review-only", action="store_true")
    args = parser.parse_args()
    if not args.confirm_owner_review_only:
        raise SystemExit("--confirm-owner-review-only is required")

    workspace_root = Path(__file__).resolve().parents[1]
    static_root = (
        workspace_root
        / "apps"
        / "desktop_reply_agent"
        / "web_frontend"
        / "dist"
    )
    if not static_root.is_dir():
        raise SystemExit("candidate web dist is missing")
    with CandidateWebServer(
        CareerRepository(),
        static_root=static_root,
        host="127.0.0.1",
        port=0,
    ) as server:
        status = server.boss_access.access_store.safety_status()
        if not (
            status.get("state") == "manual_action_required"
            and status.get("reasonCode")
            == "existing_unknown_outcome_requires_reconciliation"
        ):
            raise SystemExit("BOSS safety state is not awaiting outcome reconciliation")
        result = server.start_platform_login_session("boss_jobs")
        print(result, flush=True)
        if result.get("status") not in {"started", "already_running"}:
            return 4
        while server._boss_owner_session_status().get("active") is True:
            time.sleep(0.5)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
