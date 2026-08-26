from __future__ import annotations

from desktop_reply_agent.assessment_freshness import assessment_freshness
from desktop_reply_agent.candidate_web_projection import CandidateWebProjection
from desktop_reply_agent.career_analysis import analyze_opportunity
from desktop_reply_agent.career_agent_gateway import CareerAgentGateway
from desktop_reply_agent.career_models import (
    CandidateProfile,
    CareerScoringSettings,
    JobOpportunity,
)
from desktop_reply_agent.career_store import CareerRepository
from desktop_reply_agent.job_requirement_ledger import JobRequirementLedgerService


def _repository_with_assessment(tmp_path) -> tuple[CareerRepository, JobOpportunity]:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    profile = CandidateProfile(
        education="本科",
        major="自动化",
        skills=["Python"],
        target_roles=["AI工程师"],
        projects="智能体项目",
        career_goal="从事AI工程",
    )
    repository.save_profile(profile)
    opportunity = JobOpportunity(
        "job_a",
        company_name="甲公司",
        job_title="AI工程师",
        city="北京",
        salary_text="20-30K",
        jd_text="负责Python智能体研发、评测、部署和自动化测试。" * 8,
    )
    repository.upsert_opportunity(opportunity)
    repository.save_assessment(analyze_opportunity(profile, opportunity))
    return repository, opportunity


def test_operational_contact_fields_do_not_stale_assessment(tmp_path) -> None:
    repository, _ = _repository_with_assessment(tmp_path)
    opportunity = repository.get_opportunity("job_a")
    assert opportunity is not None
    opportunity.recruiter_name = "新HR"
    opportunity.next_action = "下周跟进"
    repository.upsert_opportunity(opportunity)

    freshness = assessment_freshness(repository, "job_a")

    assert freshness["current"] is True
    assert freshness["method"] == "semantic_input_fingerprint"


def test_jd_requirements_and_scoring_policy_stale_saved_assessment(tmp_path) -> None:
    repository, _ = _repository_with_assessment(tmp_path)
    opportunity = repository.get_opportunity("job_a")
    assert opportunity is not None
    opportunity.jd_text += "新增要求：熟悉ROS2和Linux系统调试。"
    repository.upsert_opportunity(opportunity)
    assert assessment_freshness(repository, "job_a")["current"] is False

    profile = repository.load_profile()
    repository.save_assessment(analyze_opportunity(profile, opportunity))
    assert assessment_freshness(repository, "job_a")["current"] is True

    JobRequirementLedgerService(repository).sync_opportunity("job_a")
    assert assessment_freshness(repository, "job_a")["current"] is True

    repository.save_scoring_settings(
        CareerScoringSettings(
            fit_weight=50,
            salary_weight=15,
            company_weight=15,
            competition_weight=10,
            long_term_weight=10,
        )
    )
    assert assessment_freshness(repository, "job_a")["current"] is False

    projected_job = CandidateWebProjection(repository).snapshot()["opportunities"][0]
    detail = CareerAgentGateway(repository.path).job("job_a")

    assert projected_job["score"] is None
    assert projected_job["scoreState"] == "stale"
    assert detail["assessment"] is None
    assert detail["assessmentFreshness"]["state"] == "stale"
