from __future__ import annotations

from desktop_reply_agent.candidate_application_policy import (
    evaluate_candidate_application_policy,
)
from desktop_reply_agent.career_analysis import analyze_opportunity
from desktop_reply_agent.career_models import CandidateProfile, JobOpportunity
from desktop_reply_agent.employment_relationship import (
    assess_employment_relationship,
)


def _job(*, company: str = "示例科技有限公司", title: str = "软件工程师", jd: str = "") -> JobOpportunity:
    return JobOpportunity(
        "job_relationship",
        company_name=company,
        job_title=title,
        jd_text=jd,
        listing_status="active_public",
    )


def test_explicit_dispatch_contract_and_worksite_are_classified() -> None:
    opportunity = _job(
        company="某人力资源服务有限公司",
        jd=(
            "本岗位为劳务派遣，与第三方签订劳动合同，社保由第三方缴纳，"
            "派遣至甲银行工作。"
        ),
    )

    assessment = assess_employment_relationship(opportunity)

    assert assessment.relationship_type == "labor_dispatch"
    assert assessment.confidence >= 90
    assert assessment.risk_state == "high"
    assert assessment.contract_entity == "第三方"
    assert assessment.worksite_entity == "甲银行"
    assert any("劳动合同" in question for question in assessment.verification_questions)


def test_internal_hr_role_is_not_mistaken_for_staffing_agency() -> None:
    assessment = assess_employment_relationship(
        _job(
            company="某科技有限公司",
            title="人力资源专员",
            jd="负责公司内部招聘、绩效、培训与员工关系。",
        )
    )

    assert assessment.relationship_type == "unknown"
    assert assessment.signals == ()


def test_hr_service_company_name_is_only_a_weak_review_signal() -> None:
    assessment = assess_employment_relationship(
        _job(
            company="某人力资源有限公司",
            jd="负责企业软件研发与自动化测试。",
        )
    )

    assert assessment.relationship_type == "unknown"
    assert assessment.risk_state == "review"
    assert assessment.confidence < 50
    assert any("弱提示" in signal for signal in assessment.signals)


def test_direct_hire_and_negated_dispatch_override_weak_company_markers() -> None:
    assessment = assess_employment_relationship(
        _job(
            company="某人力资源科技有限公司",
            jd="公司直聘，与本公司签订劳动合同，非劳务派遣，非外包岗位。",
        )
    )

    assert assessment.relationship_type == "direct_hire"
    assert assessment.risk_state == "clear"


def test_project_outsourcing_is_distinct_from_labor_dispatch() -> None:
    assessment = assess_employment_relationship(
        _job(jd="这是项目外包岗位，需要长期驻场并在客户现场办公。")
    )

    assert assessment.relationship_type == "project_outsourcing"
    assert assessment.label == "项目驻场外包"


def test_automatic_application_is_blocked_until_third_party_relationship_is_verified() -> None:
    decision = evaluate_candidate_application_policy(
        _job(jd="劳务派遣岗位，与第三方签订劳动合同。"),
        CandidateProfile(),
    )

    assert decision.allowed is False
    assert decision.lane == "employment_relationship_review"
    assert "合同、社保和实际工作单位" in decision.reason


def test_candidate_can_explicitly_exclude_dispatch_from_scoring() -> None:
    result = analyze_opportunity(
        CandidateProfile(excluded_industries=["劳务派遣"]),
        _job(jd="岗位采用劳务派遣制，与第三方签订劳动合同。"),
    )

    assert result.application_lane == "excluded"
    assert any("已排除类型" in reason for reason in result.exclusion_reasons)
    assert any("用工关系" in item for item in result.requirement_summary)


def test_relationship_fields_are_refreshed_on_model_validation() -> None:
    opportunity = _job(jd="猎头代招，受客户委托招聘，录用后进入客户公司工作。")

    opportunity.validate()

    assert opportunity.hiring_relationship_type == "headhunter"
    assert opportunity.hiring_relationship_confidence >= 80
    assert opportunity.hiring_relationship_signals
