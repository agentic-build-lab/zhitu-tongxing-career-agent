from __future__ import annotations

from desktop_reply_agent.candidate_automation_analytics import (
    CandidateAutomationAnalyticsService,
)
from desktop_reply_agent.candidate_automation_store import CandidateAutomationStore
from desktop_reply_agent.career_models import ApplicationStatus, JobOpportunity
from desktop_reply_agent.career_store import CareerRepository


def test_metrics_are_local_deterministic_and_record_daily_snapshot(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    store = CandidateAutomationStore(tmp_path / "automation.sqlite3")
    repository.upsert_opportunity(
        JobOpportunity(
            "job_ai",
            company_name="示例公司",
            job_title="AI应用工程师",
            city="北京",
            employment_type="全职",
            source_url="https://www.zhipin.com/job_detail/job_ai.html",
            jd_text="负责AI Agent和Python应用研发",
            status=ApplicationStatus.HR_CHAT,
            search_direction_ids=["ai_software"],
            search_directions=["AI应用与软件工程"],
        )
    )
    repository.add_event("job_ai", "application_submitted", "页面确认成功")
    repository.add_event("job_ai", "hr_message", "HR发来岗位要求")

    payload = CandidateAutomationAnalyticsService(
        repository,
        store,
    ).snapshot(record=True)

    metric = payload["directionMetrics"][0]
    assert metric["directionId"] == "ai_software"
    assert metric["applications"] == 1
    assert metric["hrResponses"] == 1
    assert metric["hrResponseRate"] == 100
    assert len(payload["history"]) == 1
    assert payload["history"][0]["payload"]["opportunityCount"] == 1
