from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime, timezone

from .candidate_reply_intent import (
    classify_inbound_reply_intent,
    inbound_reply_priority,
)


def _reply_kind(item: dict[str, object]) -> str:
    intent = str(item.get("intent", "")).strip() or classify_inbound_reply_intent(
        item.get("trigger_message_text", "")
    )
    if intent == "interview_scheduling":
        return "interview"
    if intent == "resume_request":
        return "resume"
    if intent in {"project_question", "technical_question", "experience_question"}:
        return "professional"
    if intent == "other":
        return "clarification"
    if intent:
        return intent
    return "unknown"


def _priority(item: dict[str, object]) -> int:
    try:
        stored = int(item.get("priority", 0) or 0)
    except (TypeError, ValueError):
        stored = 0
    if stored:
        return stored
    return inbound_reply_priority(
        item.get("intent")
        or classify_inbound_reply_intent(item.get("trigger_message_text", ""))
    )


class CandidatePipelineScheduler:
    """Pure scheduler projection for two parallel read lanes and one writer."""

    def snapshot(
        self,
        *,
        inbound_attention: dict[str, object],
        reply_queue: Iterable[dict[str, object]],
        application_execution_allowed: bool,
        reply_execution_allowed: bool,
        public_research_available: bool,
        platform_navigation_available: bool,
    ) -> dict[str, object]:
        open_replies = [
            item
            for item in reply_queue
            if str(item.get("status", ""))
            in {
                "needs_draft",
                "ready_for_automation",
                "needs_user",
                "awaiting_external_authorization",
                "blocked",
                "manual_review",
                "reconciliation_pending",
            }
        ]
        ranked = sorted(
            open_replies,
            key=lambda item: (
                -_priority(item),
                str(item.get("created_at", "")),
                str(item.get("reply_id", "")),
            ),
        )
        selected = ranked[0] if ranked else None
        inbound_open = bool(inbound_attention.get("preemptOutbound"))
        writer_action = "idle"
        writer_reason = "没有可执行的外写任务"
        if selected is not None:
            if reply_execution_allowed and selected.get("status") == "ready_for_automation":
                writer_action = "recruiter_reply"
                writer_reason = "招聘者回复优先于普通投递"
            else:
                writer_action = "hold_for_reply_preparation"
                writer_reason = "先完成招聘者回复草稿、绑定或用户决策"
        elif application_execution_allowed:
            writer_action = "application"
            writer_reason = "回复队列为空，可串行处理普通投递"
        return {
            "generatedAt": datetime.now(timezone.utc).isoformat(),
            "serviceLevelsSeconds": {
                "detectInbound": 30,
                "prepareDraft": 90,
                "readyToRespond": 300,
            },
            "lanes": {
                "replyLane": {
                    "priority": "highest",
                    "openCount": len(open_replies),
                    "selectedReplyId": (
                        str(selected.get("reply_id", "")) if selected else ""
                    ),
                    "selectedKind": _reply_kind(selected) if selected else "",
                },
                "readLane": {
                    "publicResearchMayContinue": public_research_available,
                    "localDraftingMayContinue": True,
                    "platformNavigationPaused": (
                        inbound_open or not platform_navigation_available
                    ),
                    "reason": (
                        "存在未处理招聘者消息，暂停平台岗位浏览"
                        if inbound_open
                        else ""
                    ),
                },
                "serialWriter": {
                    "singleWriter": True,
                    "action": writer_action,
                    "reason": writer_reason,
                    "applicationAllowed": application_execution_allowed,
                    "replyAllowed": reply_execution_allowed,
                },
            },
        }
