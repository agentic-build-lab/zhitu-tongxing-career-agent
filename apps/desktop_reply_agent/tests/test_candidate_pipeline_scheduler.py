from __future__ import annotations

from desktop_reply_agent.candidate_pipeline_scheduler import CandidatePipelineScheduler


def test_inbound_reply_preempts_platform_navigation_but_not_public_research() -> None:
    snapshot = CandidatePipelineScheduler().snapshot(
        inbound_attention={"preemptOutbound": True},
        reply_queue=[
            {
                "reply_id": "reply_resume",
                "status": "ready_for_automation",
                "trigger_message_text": "方便发一份简历吗？",
                "created_at": "2026-08-15T01:00:00+00:00",
            }
        ],
        application_execution_allowed=True,
        reply_execution_allowed=True,
        public_research_available=True,
        platform_navigation_available=True,
    )

    lanes = snapshot["lanes"]
    assert lanes["replyLane"]["selectedKind"] == "resume"
    assert lanes["serialWriter"]["action"] == "recruiter_reply"
    assert lanes["readLane"]["platformNavigationPaused"] is True
    assert lanes["readLane"]["publicResearchMayContinue"] is True
    assert lanes["readLane"]["localDraftingMayContinue"] is True


def test_interview_reply_has_priority_over_other_inbound_messages() -> None:
    snapshot = CandidatePipelineScheduler().snapshot(
        inbound_attention={"preemptOutbound": True},
        reply_queue=[
            {
                "reply_id": "reply_professional",
                "status": "needs_draft",
                "trigger_message_text": "请详细介绍一下你的项目经验",
                "created_at": "2026-08-15T00:00:00+00:00",
            },
            {
                "reply_id": "reply_interview",
                "status": "needs_user",
                "trigger_message_text": "接受线上面试吗，什么时间方便？",
                "created_at": "2026-08-15T01:00:00+00:00",
            },
        ],
        application_execution_allowed=True,
        reply_execution_allowed=False,
        public_research_available=True,
        platform_navigation_available=True,
    )

    assert snapshot["lanes"]["replyLane"]["selectedReplyId"] == "reply_interview"
    assert snapshot["lanes"]["serialWriter"]["action"] == "hold_for_reply_preparation"
