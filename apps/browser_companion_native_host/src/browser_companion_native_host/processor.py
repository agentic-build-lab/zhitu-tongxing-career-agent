from __future__ import annotations

from typing import Any

from .action_store import BrowserActionStore


class NativeMessageProcessor:
    _ACTION_PLATFORM_ID = "boss_jobs"

    def __init__(self, store: BrowserActionStore) -> None:
        self.store = store

    @classmethod
    def _snapshot_platform_id(cls, payload: dict[str, Any]) -> str:
        platform_id = str(payload.get("platformId", "")).strip()
        if platform_id != cls._ACTION_PLATFORM_ID:
            raise ValueError("当前本机桥接不允许该平台快照")
        return platform_id

    @classmethod
    def _action_platform_id(cls, payload: dict[str, Any]) -> str:
        platform_id = str(payload.get("platformId", "")).strip()
        if platform_id != cls._ACTION_PLATFORM_ID:
            raise ValueError("当前本机桥接只允许 BOSS 求职方动作事件")
        return platform_id

    def handle(self, message: dict[str, Any]) -> dict[str, Any]:
        message_type = str(message.get("type", "")).strip()
        payload = message.get("payload")
        if not isinstance(payload, dict):
            payload = {}

        if message_type == "page_snapshot":
            platform_id = self._snapshot_platform_id(payload)
            self.store.record_event(message_type, platform_id, payload)
            actions = self._dispatch_actions(platform_id)
            return {
                "ok": True,
                "liveSendEnabled": False,
                "actions": actions,
            }

        if message_type == "preflight_result":
            self._action_platform_id(payload)
            if payload.get("domMutationPerformed") is True:
                payload = {**payload, "ready": False}
            self.store.record_preflight(payload)
            return {"ok": True, "liveSendEnabled": False, "actions": []}

        if message_type == "action_ack":
            self._action_platform_id(payload)
            self.store.record_ack(payload)
            return {"ok": True, "liveSendEnabled": False, "actions": []}

        if message_type == "poll_actions":
            platform_id = self._action_platform_id(payload)
            actions = self._dispatch_actions(platform_id)
            return {
                "ok": True,
                "liveSendEnabled": False,
                "actions": actions,
            }

        if message_type == "health_check":
            return {"ok": True, "liveSendEnabled": False, "actions": []}

        raise ValueError("不支持的本机桥接消息类型")

    def _dispatch_actions(self, platform_id: str) -> list[dict[str, Any]]:
        # 跨产品平台标识不得从本地求职者队列派发任何动作。
        if platform_id != self._ACTION_PLATFORM_ID:
            return []
        send_actions = self.store.dispatch_pending(platform_id, limit=2)
        remaining = max(1, 3 - len(send_actions))
        job_actions = self.store.dispatch_pending_job_actions(
            platform_id,
            limit=remaining,
        )
        return [
            action.extension_payload()
            for action in (*send_actions, *job_actions)
        ]
