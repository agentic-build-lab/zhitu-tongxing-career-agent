from __future__ import annotations

import json

from desktop_reply_agent.candidate_automation_cli import _orchestrator, _paths


def main() -> int:
    repository, store = _paths()
    settings = store.load_settings()
    settings.update(
        {
            "discoveryEnabled": True,
            "inboxSyncEnabled": False,
            "projectBrowserInboxPollingEnabled": False,
            "hrReplyExecutionEnabled": False,
            "maximumEnqueuePerTick": 1,
            "executionEnabled": True,
            "executionMode": "full_automatic",
            "bossBrowserVisible": True,
        }
    )
    store.save_settings(settings)
    store.set_runtime_state(paused=False)
    try:
        payload = _orchestrator(
            repository,
            store,
            execute_override=True,
        ).run_tick()
        summary = {
            "status": payload.get("status"),
            "discovery": payload.get("discovery"),
            "enqueue": payload.get("enqueue"),
            "work": payload.get("work"),
            "replyWork": payload.get("replyWork"),
            "reconciliation": payload.get("reconciliation"),
        }
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return 0
    finally:
        settings = store.load_settings()
        settings.update(
            {
                "discoveryEnabled": False,
                "inboxSyncEnabled": True,
                "projectBrowserInboxPollingEnabled": False,
                "hrReplyExecutionEnabled": True,
            }
        )
        store.save_settings(settings)
        store.set_runtime_state(paused=True)


if __name__ == "__main__":
    raise SystemExit(main())
