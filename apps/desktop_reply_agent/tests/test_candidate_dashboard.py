from __future__ import annotations

from desktop_reply_agent.candidate_automation_store import CandidateAutomationStore
from desktop_reply_agent.candidate_dashboard import CandidateDashboardSnapshotService
from desktop_reply_agent.career_analysis import analyze_opportunity
from desktop_reply_agent.career_models import (
    ApplicationStatus,
    CandidateProfile,
    CompanyResearchEvidence,
    JobOpportunity,
)
from desktop_reply_agent.career_store import CareerRepository


def _snapshot(message_text: str) -> dict[str, object]:
    return {
        "observedAt": "2026-07-29T01:00:00+00:00",
        "conversations": [
            {
                "conversationId": "conversation_a",
                "recruiterName": "王女士",
                "companyName": "甲公司",
                "jobTitle": "Agent工程师",
                "unreadCount": 1,
                "lastMessage": {
                    "direction": "recruiter",
                    "text": message_text,
                    "externalMessageId": "message_a",
                    "timeText": "2026-07-29T01:00:00+00:00",
                },
            }
        ],
        "activeConversation": None,
    }


def test_candidate_dashboard_prioritizes_review_and_live_interview(
    tmp_path,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    store = CandidateAutomationStore(tmp_path / "candidate_automation.sqlite3")
    profile = CandidateProfile(
        display_name="林同学",
        target_roles=["AI Agent工程师"],
        preferred_employment_types=["全职"],
        skills=["Python", "RAG"],
    )
    repository.save_profile(profile)
    opportunities = [
        JobOpportunity(
            "job_ready",
            company_name="甲公司",
            job_title="Agent工程师",
            employment_type="全职",
            status=ApplicationStatus.READY,
        ),
        JobOpportunity(
            "job_interview",
            company_name="乙公司",
            job_title="AI应用工程师",
            employment_type="全职",
            status=ApplicationStatus.INTERVIEW,
        ),
        JobOpportunity(
            "job_offer",
            company_name="丙公司",
            job_title="平台工程师",
            employment_type="全职",
            status=ApplicationStatus.OFFER,
        ),
        JobOpportunity(
            "job_rejected",
            company_name="丁公司",
            job_title="算法工程师",
            employment_type="全职",
            status=ApplicationStatus.REJECTED,
        ),
        JobOpportunity(
            "job_archived",
            company_name="戊公司",
            job_title="过期待刷新岗位",
            employment_type="全职",
            status=ApplicationStatus.ARCHIVED,
        ),
    ]
    for opportunity in opportunities:
        repository.upsert_opportunity(opportunity)
        repository.save_assessment(
            analyze_opportunity(profile, opportunity)
        )
    repository.save_research_evidence(
        CompanyResearchEvidence(
            evidence_id="research_a",
            opportunity_id="job_ready",
            category="company_overview",
            source_url="https://example.com/company",
            source_title="企业公开资料",
            summary="企业公开资料介绍其Agent产品。",
            confidence=70,
        )
    )
    repository.save_assessment(
        analyze_opportunity(profile, opportunities[0])
    )
    store.record_inbox_snapshot(_snapshot("请详细说说你的Agent项目"))
    reply_id = str(store.list_reply_queue()[0]["reply_id"])
    store.update_reply(
        reply_id,
        status="needs_user",
        risk_level="medium",
        reason="深度技术回复待确认",
        opportunity_id="job_ready",
    )

    snapshot = CandidateDashboardSnapshotService(
        repository,
        store,
    ).build()
    metric_values = {
        item.key: item.value for item in snapshot.metrics
    }

    assert snapshot.candidate_name == "求职者"
    assert metric_values == {
        "active": 3,
        "ready": 1,
        "interview": 1,
        "review": 1,
    }
    assert snapshot.metrics[0].detail == "当前研究池 3 个；历史归档 1 个"
    assert snapshot.workspace_health == 100
    assert snapshot.research_coverage == 1
    assert snapshot.actions[0].target == "communication"
    assert "HR 回复" in snapshot.actions[0].title
    assert any(item.target == "interview" for item in snapshot.actions)


def test_candidate_dashboard_guides_an_empty_workspace(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    store = CandidateAutomationStore(tmp_path / "candidate_automation.sqlite3")

    snapshot = CandidateDashboardSnapshotService(
        repository,
        store,
    ).build()

    assert snapshot.workspace_health == 0
    assert snapshot.metrics[0].value == 0
    assert snapshot.actions[0].target == "browser"
    assert any(item.target == "profile" for item in snapshot.actions)
    assert snapshot.automation_state == "后台闭环未启用"
