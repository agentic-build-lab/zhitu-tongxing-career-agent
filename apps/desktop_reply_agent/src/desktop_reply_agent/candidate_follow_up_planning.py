from __future__ import annotations

from typing import Any

from .candidate_automation_store import CandidateAutomationStore
from .candidate_follow_up_policy import (
    is_explicit_rejection,
    minimum_follow_up_time,
)
from .career_store import CareerRepository


CANDIDATE_FOLLOW_UP_WEB_CONTRACT = "candidate_follow_up_web_v1"


def _bounded_text(value: object, *, maximum: int, label: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{label} must be text")
    normalized = " ".join(value.split())
    if not normalized or len(normalized) > maximum:
        raise ValueError(f"{label} is empty or too long")
    return normalized


class CandidateFollowUpPlanningService:
    """Local-only planner for separately audited no-reply follow-ups.

    This service deliberately has no execution dependency.  A plan cannot send,
    queue or reserve a platform action; it only captures a draft against an
    exact conversation snapshot and the most recent confirmed outgoing action.
    """

    def __init__(
        self,
        repository: CareerRepository,
        store: CandidateAutomationStore,
    ) -> None:
        self.repository = repository
        self.store = store

    @staticmethod
    def _plan_projection(item: dict[str, object]) -> dict[str, object]:
        return {
            "followUpId": item["follow_up_id"],
            "idempotencyKey": item["idempotency_key"],
            "conversationId": item["conversation_id"],
            "opportunityId": item["opportunity_id"],
            "sequenceNumber": item["sequence_number"],
            "actionType": item["action_type"],
            "anchorMessageFingerprint": item["anchor_message_fingerprint"],
            "conversationStateFingerprint": item[
                "conversation_state_fingerprint"
            ],
            "messageText": item["message_text"],
            "messageFingerprint": item["message_fingerprint"],
            "newSignalSummary": item["new_signal_summary"],
            "newSignalFingerprint": item["new_signal_fingerprint"],
            "evidenceRefs": item["evidence_refs"],
            "notBeforeAt": item["not_before_at"],
            "status": item["status"],
            "externalWrite": False,
            "createdAt": item["created_at"],
            "updatedAt": item["updated_at"],
        }

    def _conversation_projection(
        self,
        conversation: dict[str, object],
        plans: list[dict[str, object]],
    ) -> dict[str, object]:
        conversation_id = str(conversation["conversation_id"])
        messages = self.store.list_conversation_messages(conversation_id, 1000)
        confirmed = [
            item
            for item in messages
            if item.get("direction") == "candidate"
            and item.get("message_origin") == "platform_confirmed"
            and item.get("action_type")
            in {
                "first_outreach",
                "follow_up_1",
                "follow_up_2",
                "recruiter_reply",
            }
        ]
        latest = confirmed[-1] if confirmed else None
        latest_index = messages.index(latest) if latest is not None else -1
        later = messages[latest_index + 1 :] if latest_index >= 0 else messages
        earlier_recruiter = [
            item
            for item in messages[:latest_index]
            if item.get("direction") == "recruiter"
        ]
        confirmed_action_types = {
            str(item.get("action_type", "")) for item in confirmed
        }
        scenario = ""
        next_not_before_at = ""
        if any(item.get("direction") == "recruiter" for item in later):
            state = "recruiter_reply_required"
            next_action = "recruiter_reply"
            reason = "招聘者已有新回复，主动跟进序列必须停止。"
        elif any(item.get("direction") == "unknown" for item in later):
            state = "resync_required"
            next_action = ""
            reason = "最新会话含方向不明消息，必须先重新同步。"
        elif latest is None:
            state = "first_outreach_not_confirmed"
            next_action = "first_outreach"
            reason = "尚无平台明确确认的首次沟通。"
        elif latest.get("action_type") == "first_outreach":
            state = "follow_up_available"
            next_action = "follow_up_1"
            reason = "首聊已确认且尚未观察到招聘者回复。"
            scenario = "after_first_outreach_silence"
        elif (
            latest.get("action_type") == "recruiter_reply"
            and earlier_recruiter
            and is_explicit_rejection(earlier_recruiter[-1].get("message_text"))
        ):
            state = "proactive_sequence_stopped"
            next_action = ""
            reason = "招聘者已经明确拒绝或关闭岗位，禁止继续跟进。"
        elif latest.get("action_type") == "recruiter_reply":
            if "follow_up_1" not in confirmed_action_types:
                state = "follow_up_available"
                next_action = "follow_up_1"
                reason = "候选人已回复，之后对方沉默且未明确拒绝。"
                scenario = "after_candidate_reply_silence"
            elif "follow_up_2" not in confirmed_action_types:
                state = "follow_up_available"
                next_action = "follow_up_2"
                reason = "候选人已回复，仍可使用剩余的一次跟进。"
                scenario = "after_candidate_reply_silence"
            else:
                state = "proactive_sequence_stopped"
                next_action = ""
                reason = "该会话的两次主动跟进额度已经用完。"
        elif latest.get("action_type") == "follow_up_1":
            state = "follow_up_available"
            next_action = "follow_up_2"
            reason = "第一次跟进已确认且尚未观察到招聘者回复。"
            scenario = "after_first_follow_up_silence"
        else:
            state = "proactive_sequence_stopped"
            next_action = ""
            reason = "当前最后确认动作不允许继续主动跟进。"
        if latest is not None and next_action:
            sequence_number = 1 if next_action == "follow_up_1" else 2
            next_not_before_at = minimum_follow_up_time(
                latest.get("platform_sent_at") or latest.get("observed_at"),
                sequence_number,
            ).isoformat()
        current_plans = [
            item
            for item in plans
            if item.get("conversation_id") == conversation_id
            and item.get("status") == "local_draft"
        ]
        if next_action and any(
            item.get("action_type") == next_action for item in current_plans
        ):
            state = "local_plan_exists"
            reason = "该序号已有本地草稿；相同输入幂等返回，不同输入会被拒绝。"
        return {
            "conversationId": conversation_id,
            "opportunityId": conversation.get("opportunity_id", ""),
            "recruiterName": conversation.get("recruiter_name", ""),
            "companyName": conversation.get("company_name", ""),
            "jobTitle": conversation.get("job_title", ""),
            "state": state,
            "nextActionType": next_action,
            "followUpScenario": scenario,
            "nextNotBeforeAt": next_not_before_at,
            "reason": reason,
            "latestConfirmedActionType": (
                latest.get("action_type", "") if latest is not None else ""
            ),
            "latestConfirmedMessageFingerprint": (
                latest.get("message_fingerprint", "") if latest is not None else ""
            ),
            "candidateMessageCount": conversation.get("message_count", 0),
            "externalWrite": False,
        }

    def workspace(self) -> dict[str, object]:
        plans = self.store.list_follow_up_plans(limit=1000)
        conversations = self.store.list_conversations(limit=1000)
        return {
            "contractVersion": CANDIDATE_FOLLOW_UP_WEB_CONTRACT,
            "externalWrite": False,
            "safety": {
                "localPlanningOnly": True,
                "queuesExternalAction": False,
                "reservesPlatformQuota": False,
                "sendsMessage": False,
                "requiresNewSignal": True,
                "firstFollowUpMinimumHours": 36,
                "secondFollowUpMinimumHours": 72,
                "stopsOnRecruiterReply": True,
                "stopsOnUnhandledRecruiterReply": True,
                "resumesAfterCandidateReplySilence": True,
                "explicitRejectionIsTerminal": True,
                "readDoesNotResolveInbound": True,
            },
            "actionTypes": [
                "first_outreach",
                "follow_up_1",
                "follow_up_2",
                "recruiter_reply",
            ],
            "plans": [self._plan_projection(item) for item in plans],
            "conversations": [
                self._conversation_projection(item, plans) for item in conversations
            ],
        }

    def create_plan(self, payload: object) -> dict[str, object]:
        if not isinstance(payload, dict):
            raise ValueError("follow-up plan request must be an object")
        allowed = {
            "conversationId",
            "opportunityId",
            "sequenceNumber",
            "messageText",
            "newSignalSummary",
            "evidenceRefs",
            "notBeforeAt",
        }
        if any(key not in allowed for key in payload):
            raise ValueError("follow-up plan request contains unsupported fields")
        try:
            sequence = int(payload.get("sequenceNumber", 0))
        except (TypeError, ValueError) as exc:
            raise ValueError("follow-up sequence is invalid") from exc
        evidence = payload.get("evidenceRefs")
        if not isinstance(evidence, list) or any(
            not isinstance(item, str) for item in evidence
        ):
            raise ValueError("follow-up evidence references must be text values")
        opportunity_id = _bounded_text(
            payload.get("opportunityId"), maximum=160, label="opportunityId"
        )
        if self.repository.get_opportunity(opportunity_id) is None:
            raise ValueError("follow-up job does not exist")
        self.store.create_follow_up_plan(
            conversation_id=_bounded_text(
                payload.get("conversationId"), maximum=240, label="conversationId"
            ),
            opportunity_id=opportunity_id,
            sequence_number=sequence,
            message_text=_bounded_text(
                payload.get("messageText"), maximum=1000, label="messageText"
            ),
            new_signal_summary=_bounded_text(
                payload.get("newSignalSummary"),
                maximum=1000,
                label="newSignalSummary",
            ),
            evidence_refs=evidence,
            not_before_at=str(payload.get("notBeforeAt", "")).strip(),
        )
        return self.workspace()

    def cancel_plan(self, follow_up_id: str) -> dict[str, object]:
        self.store.cancel_follow_up_plan(
            _bounded_text(follow_up_id, maximum=160, label="followUpId")
        )
        return self.workspace()
