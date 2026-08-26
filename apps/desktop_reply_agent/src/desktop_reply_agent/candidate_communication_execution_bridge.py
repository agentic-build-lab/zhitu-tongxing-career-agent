from __future__ import annotations

from typing import Any

from .candidate_automation_store import CandidateAutomationStore
from .candidate_communication_models import message_fingerprint
from .candidate_communication_repository import CandidateCommunicationRepository


class CandidateCommunicationExecutionBridge:
    """Join the audited communication ledger to the executable reply ledger.

    The bridge only writes local state. It never authorizes or performs an
    external action, and the resulting queue row is deliberately not claimable.
    """

    def __init__(
        self,
        repository: CandidateCommunicationRepository,
        store: CandidateAutomationStore,
    ) -> None:
        self.repository = repository
        self.store = store

    def preview(self, draft_id: str) -> dict[str, Any]:
        draft = self.repository.get_draft(draft_id.strip())
        version = self.repository.get_current_version(draft_id.strip())
        blockers: list[str] = []
        if draft is None or version is None:
            return {
                "canBridge": False,
                "blockers": ["沟通草稿或当前版本不存在"],
                "externalWrite": False,
            }
        if draft.communication_kind != "hr_reply":
            return {
                "canBridge": False,
                "notApplicable": True,
                "blockers": [],
                "externalWrite": False,
            }
        if version.bindings.inbound_message_fingerprint != draft.inbound_message_fingerprint:
            blockers.append("沟通版本与草稿绑定的招聘者消息不一致")
        matches = [
            item
            for item in self.store.list_reply_queue(limit=1000)
            if str(item.get("conversation_id", "")) == draft.conversation_key
            and str(item.get("trigger_message_fingerprint", ""))
            == draft.inbound_message_id
        ]
        if len(matches) != 1:
            blockers.append("无法用会话标识和消息指纹唯一定位真实回复队列")
        else:
            item = matches[0]
            if str(item.get("conversation_opportunity_id", "")) != draft.opportunity_id:
                blockers.append("真实会话绑定岗位与沟通草稿不一致")
            if str(item.get("last_message_fingerprint", "")) != draft.inbound_message_id:
                blockers.append("招聘者已经发来更新消息，旧草稿不得进入执行队列")
            if str(item.get("trigger_message_fingerprint", "")) != str(
                item.get("last_message_fingerprint", "")
            ):
                blockers.append("草稿绑定的消息已不是当前最新消息")
            trigger_text = str(item.get("trigger_message_text", ""))
            if message_fingerprint(trigger_text) != draft.inbound_message_fingerprint:
                blockers.append("真实招聘者消息正文与沟通草稿指纹不一致")
            if str(item.get("status", "")) in {
                "sent",
                "superseded",
                "executing",
                "reconciliation_pending",
            }:
                blockers.append("真实回复任务已经执行、被替代或正在对账")
        return {
            "canBridge": not blockers,
            "notApplicable": False,
            "blockers": list(dict.fromkeys(blockers)),
            "conversationId": draft.conversation_key,
            "triggerMessageFingerprint": draft.inbound_message_id,
            "externalWrite": False,
        }

    def bridge_draft(self, draft_id: str) -> dict[str, object]:
        normalized_id = draft_id.strip()
        preview = self.preview(normalized_id)
        if preview.get("notApplicable") is True:
            raise ValueError("首轮沟通不属于招聘者回复执行桥接")
        if preview.get("canBridge") is not True:
            raise ValueError("；".join(map(str, preview.get("blockers", []))))
        draft = self.repository.get_draft(normalized_id)
        version = self.repository.get_current_version(normalized_id)
        queue = self.repository.get_queue_intent(normalized_id)
        if draft is None or version is None or queue is None:
            raise ValueError("沟通草稿尚未由本人批准入队")
        if draft.status != "approved_for_queue":
            raise ValueError("沟通草稿尚未处于已批准入队状态")
        if queue.version_id != version.version_id:
            raise ValueError("批准意图没有绑定当前冻结版本")
        if queue.content_fingerprint != version.content_fingerprint:
            raise ValueError("批准意图正文指纹与冻结版本不一致")
        if queue.inbound_message_fingerprint != draft.inbound_message_fingerprint:
            raise ValueError("批准意图与真实招聘者消息指纹不一致")
        return self.store.bridge_approved_communication_reply(
            queue_intent_id=queue.queue_intent_id,
            communication_draft_id=draft.draft_id,
            communication_version_id=version.version_id,
            approved_content_fingerprint=version.content_fingerprint,
            conversation_id=draft.conversation_key,
            trigger_message_fingerprint=draft.inbound_message_id,
            opportunity_id=draft.opportunity_id,
            reply_text=version.content.body_text,
        )

    def sync_pending(self, *, limit: int = 100) -> dict[str, Any]:
        bridged: list[str] = []
        blocked: list[dict[str, str]] = []
        for intent in self.repository.list_queue_intents(limit=limit):
            if self.store.get_reply_by_communication_intent(intent.queue_intent_id):
                continue
            draft = self.repository.get_draft(intent.draft_id)
            if draft is None or draft.communication_kind != "hr_reply":
                continue
            try:
                item = self.bridge_draft(intent.draft_id)
                bridged.append(str(item["reply_id"]))
            except (RuntimeError, ValueError) as exc:
                blocked.append(
                    {
                        "draftId": intent.draft_id,
                        "queueIntentId": intent.queue_intent_id,
                        "reason": " ".join(str(exc).split())[:500],
                    }
                )
        return {
            "bridgedCount": len(bridged),
            "bridgedReplyIds": bridged,
            "blocked": blocked,
            "externalWrite": False,
        }

    def projection(self, draft_id: str) -> dict[str, Any]:
        draft = self.repository.get_draft(draft_id.strip())
        queue = self.repository.get_queue_intent(draft_id.strip())
        if draft is None:
            return {
                "applicable": False,
                "linked": False,
                "status": "missing_draft",
                "requiresCurrentExternalAuthorization": True,
                "externalWrite": False,
            }
        if draft.communication_kind != "hr_reply":
            return {
                "applicable": False,
                "linked": False,
                "status": "not_applicable",
                "requiresCurrentExternalAuthorization": True,
                "externalWrite": False,
            }
        item = (
            self.store.get_reply_by_communication_intent(queue.queue_intent_id)
            if queue is not None
            else None
        )
        status = str(item.get("status", "")) if item is not None else (
            "awaiting_bridge" if queue is not None else "not_approved"
        )
        preview = self.preview(draft_id) if item is None and queue is not None else None
        return {
            "applicable": True,
            "linked": item is not None,
            "status": status,
            "canAuthorizeExternal": status == "awaiting_external_authorization",
            "requiresCurrentExternalAuthorization": True,
            "claimableNow": status == "ready_for_automation",
            "blockers": list(preview.get("blockers", [])) if preview else [],
            "externalWrite": False,
        }
