from __future__ import annotations

import re
from datetime import datetime, timezone

GOLD_PATH_STAGES = (
    "exact_job_bound",
    "jd_verified",
    "company_research_ready",
    "tailored_resume_ready",
    "tailored_outreach_ready",
    "single_submit_started",
    "platform_confirmation_observed",
    "conversation_rebound",
    "conversation_account_bound",
    "inbound_detected",
    "inbound_message_key_verified",
    "reply_prepared",
    "resume_attachment_bound",
    "resume_attachment_confirmation_observed",
    "reply_platform_confirmation_observed",
)

_ACCOUNT_BOUND_STAGES = frozenset(GOLD_PATH_STAGES[8:])
_MESSAGE_KEY_STAGES = frozenset(GOLD_PATH_STAGES[10:])
_ATTACHMENT_BOUND_STAGES = frozenset(GOLD_PATH_STAGES[12:])


class CandidateGoldPathAcceptanceService:
    """Evaluate capability truth without performing any platform action."""

    @staticmethod
    def evaluate_trace(
        trace: list[dict[str, object]],
        *,
        platform_capabilities: dict[str, object] | None = None,
    ) -> dict[str, object]:
        by_stage = {
            str(item.get("stage", "")): item
            for item in trace
            if str(item.get("stage", ""))
        }
        stage_results: list[dict[str, object]] = []
        previous_binding = ""
        previous_account_scope = ""
        previous_conversation_id = ""
        previous_message_key = ""
        previous_attachment_binding = ""
        trace_valid = True
        for stage in GOLD_PATH_STAGES:
            item = by_stage.get(stage)
            passed = bool(item and item.get("confirmed") is True)
            binding = str(item.get("binding", "")) if item else ""
            account_scope = str(item.get("accountScope", "")) if item else ""
            conversation_id = str(item.get("conversationId", "")) if item else ""
            message_key = str(item.get("messageKey", "")) if item else ""
            attachment_binding = (
                str(item.get("attachmentBinding", "")) if item else ""
            )
            if passed and previous_binding and binding != previous_binding:
                passed = False
            if passed and binding:
                previous_binding = binding
            if stage in _ACCOUNT_BOUND_STAGES:
                if not account_scope or not conversation_id:
                    passed = False
                if previous_account_scope and account_scope != previous_account_scope:
                    passed = False
                if previous_conversation_id and conversation_id != previous_conversation_id:
                    passed = False
                if passed:
                    previous_account_scope = account_scope
                    previous_conversation_id = conversation_id
            if stage in _MESSAGE_KEY_STAGES:
                if not re.fullmatch(r"[0-9a-f]{64}", message_key):
                    passed = False
                if previous_message_key and message_key != previous_message_key:
                    passed = False
                if passed:
                    previous_message_key = message_key
            if stage in _ATTACHMENT_BOUND_STAGES:
                if not re.fullmatch(r"[0-9a-f]{64}", attachment_binding):
                    passed = False
                if (
                    previous_attachment_binding
                    and attachment_binding != previous_attachment_binding
                ):
                    passed = False
                if passed:
                    previous_attachment_binding = attachment_binding
            trace_valid = trace_valid and passed
            stage_results.append(
                {
                    "stage": stage,
                    "passed": passed,
                    "binding": binding,
                    "accountScope": account_scope,
                    "conversationId": conversation_id,
                    "messageKey": message_key,
                    "attachmentBinding": attachment_binding,
                    "evidence": str(item.get("evidence", "")) if item else "",
                }
            )
        capabilities = platform_capabilities or {}
        required = {
            "stableAccountBinding": bool(capabilities.get("stableAccountBinding")),
            "accountScopedConversationIdentity": bool(
                capabilities.get("accountScopedConversationIdentity")
            ),
            "messageKeyBinding": bool(capabilities.get("messageKeyBinding")),
            "candidateApplication": bool(capabilities.get("candidateApplication")),
            "candidateFirstOutreach": bool(capabilities.get("candidateFirstOutreach")),
            "candidateReply": bool(capabilities.get("candidateReply")),
            "resumeAttachment": bool(capabilities.get("resumeAttachment")),
            "resumeAttachmentImmutableBinding": bool(
                capabilities.get("resumeAttachmentImmutableBinding")
            ),
            "platformConfirmation": bool(capabilities.get("platformConfirmation")),
            "unknownResultNoRetry": bool(capabilities.get("unknownResultNoRetry")),
            "singleSerialWriter": bool(capabilities.get("singleSerialWriter")),
        }
        blockers = [name for name, passed in required.items() if not passed]
        return {
            "generatedAt": datetime.now(timezone.utc).isoformat(),
            "tracePassed": trace_valid,
            "liveReady": trace_valid and not blockers,
            "stages": stage_results,
            "capabilities": required,
            "blockers": blockers,
            "truthBoundary": (
                "liveReady仅表示同一真实账号、岗位、会话下取得平台明确回显；"
                "本地测试通过不能替代实时验收。"
            ),
        }

    @classmethod
    def local_fixture(cls) -> dict[str, object]:
        binding = "fixture:boss:account:job:conversation"
        account_scope = "project_browser_profile:boss_jobs_candidate:fixture"
        conversation_id = "fixture-conversation"
        message_key = "a" * 64
        attachment_binding = "b" * 64
        trace = [
            {
                "stage": stage,
                "confirmed": True,
                "binding": binding,
                "accountScope": account_scope,
                "conversationId": conversation_id,
                "messageKey": message_key,
                "attachmentBinding": attachment_binding,
                "evidence": "deterministic_local_fixture",
            }
            for stage in GOLD_PATH_STAGES
        ]
        return cls.evaluate_trace(
            trace,
            platform_capabilities={
                "stableAccountBinding": True,
                "accountScopedConversationIdentity": True,
                "messageKeyBinding": True,
                "candidateApplication": True,
                "candidateFirstOutreach": True,
                "candidateReply": True,
                "resumeAttachment": True,
                "resumeAttachmentImmutableBinding": True,
                "platformConfirmation": True,
                "unknownResultNoRetry": True,
                "singleSerialWriter": True,
            },
        )

    @classmethod
    def current_capability_projection(
        cls,
        *,
        platform_capabilities: dict[str, object] | None = None,
    ) -> dict[str, object]:
        return {
            "localFixture": cls.local_fixture(),
            "live": cls.evaluate_trace(
                [], platform_capabilities=platform_capabilities or {}
            ),
        }
