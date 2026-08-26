from __future__ import annotations

import argparse
import json
from pathlib import Path

from .action_store import BrowserActionStore


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="职业代理浏览器模拟动作队列")
    parser.add_argument("--database", type=Path)
    commands = parser.add_subparsers(dest="command", required=True)

    enqueue = commands.add_parser("enqueue-dry-run", help="加入一条不会发送的模拟消息")
    enqueue.add_argument("--platform", default="boss_jobs")
    enqueue.add_argument("--conversation", required=True)
    enqueue.add_argument("--recipient", required=True)
    enqueue.add_argument("--message", required=True)

    list_command = commands.add_parser("list-actions", help="查看最近模拟动作")
    list_command.add_argument("--limit", type=int, default=20)
    return parser


def main() -> int:
    args = build_parser().parse_args()
    store = BrowserActionStore(args.database)
    if args.command == "enqueue-dry-run":
        action = store.enqueue_send_action(
            platform_id=args.platform,
            conversation_id=args.conversation,
            recipient=args.recipient,
            message_text=args.message,
        )
        print(json.dumps(action.extension_payload(), ensure_ascii=False, indent=2))
        return 0
    if args.command == "list-actions":
        print(json.dumps(store.list_actions(args.limit), ensure_ascii=False, indent=2))
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
