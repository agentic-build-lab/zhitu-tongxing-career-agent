from __future__ import annotations

import json

from desktop_reply_agent.boss_platform_access import BossPlatformAccessController


def main() -> int:
    controller = BossPlatformAccessController()
    result = controller.access_store.require_manual_action(
        reason_code="access_restricted",
        reason_detail=(
            "用户在项目专用 BOSS 登录窗口明确观察到‘访问受限’；"
            "当前账号停止一切平台访问，不自动重试或切换账号。"
        ),
        evidence_summary=(
            "User-reported visible platform restriction; no PDF upload or other "
            "new external write was performed; candidate automation runtime "
            "remains paused."
        ),
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
