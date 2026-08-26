from __future__ import annotations

from desktop_reply_agent.candidate_gold_path_acceptance import (
    GOLD_PATH_STAGES,
    CandidateGoldPathAcceptanceService,
)


def test_local_fixture_passes_but_does_not_make_current_live_path_ready() -> None:
    current = CandidateGoldPathAcceptanceService.current_capability_projection()

    assert current["localFixture"]["tracePassed"] is True
    assert current["localFixture"]["liveReady"] is True
    assert current["live"]["liveReady"] is False
    assert "stableAccountBinding" in current["live"]["blockers"]


def test_gold_path_rejects_cross_conversation_binding() -> None:
    trace = [
        {
            "stage": stage,
            "confirmed": True,
            "binding": "account_a:job_a:conversation_a",
            "accountScope": "project_browser_profile:boss_jobs_candidate:account-a",
            "conversationId": "conversation-a",
            "messageKey": "a" * 64,
            "attachmentBinding": "b" * 64,
            "evidence": "fixture",
        }
        for stage in GOLD_PATH_STAGES
    ]
    trace[-1]["binding"] = "account_a:job_a:conversation_b"
    result = CandidateGoldPathAcceptanceService.evaluate_trace(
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

    assert result["tracePassed"] is False
    assert result["liveReady"] is False
    assert result["stages"][-1]["passed"] is False


def test_gold_path_rejects_cross_account_reply_even_with_same_conversation() -> None:
    trace = [
        {
            "stage": stage,
            "confirmed": True,
            "binding": "job-a",
            "accountScope": "project_browser_profile:boss_jobs_candidate:account-a",
            "conversationId": "conversation-a",
            "messageKey": "a" * 64,
            "attachmentBinding": "b" * 64,
            "evidence": "fixture",
        }
        for stage in GOLD_PATH_STAGES
    ]
    trace[-1]["accountScope"] = (
        "project_browser_profile:boss_jobs_candidate:account-b"
    )
    result = CandidateGoldPathAcceptanceService.evaluate_trace(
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

    assert result["tracePassed"] is False
    assert result["stages"][-1]["passed"] is False
