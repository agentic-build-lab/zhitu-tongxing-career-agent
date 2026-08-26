from __future__ import annotations

from desktop_reply_agent.career_models import JobOpportunity, JobRequirement
from desktop_reply_agent.opportunity_compensation import (
    build_opportunity_compensation,
)


def test_fixed_cash_is_separate_from_sourced_total_and_unknown_value_is_excluded() -> None:
    opportunity = JobOpportunity(
        "job_compensation",
        company_name="Example",
        job_title="Agent Engineer",
        salary_text="20-30K·14薪",
        jd_text="签约奖2万，绩效奖金2-4个月，另有股权、五险一金。",
    )

    result = build_opportunity_compensation(opportunity)

    assert result["fixedAnnualCash"] == {
        "state": "estimated_from_monthly",
        "lowWan": 24.0,
        "highWan": 36.0,
        "basis": "monthly_salary_times_12",
    }
    assert result["estimatedTotalAnnualIncome"]["lowWan"] == 34.0
    assert result["estimatedTotalAnnualIncome"]["highWan"] == 56.0
    assert {"equity", "non_cash_benefits"} <= set(
        result["excludedUnknownComponentCodes"]
    )
    assert all(
        item["source"]["origin"] in {"jd", "hr", "user"}
        for item in result["components"]
    )
    assert all(
        item["code"]
        not in result["estimatedTotalAnnualIncome"]["includedComponentCodes"]
        for item in result["components"]
        if item["code"] in {"equity", "non_cash_benefits"}
    )


def test_requirement_extracted_from_same_jd_does_not_double_count_cash() -> None:
    opportunity = JobOpportunity(
        "job_duplicate",
        company_name="Example",
        job_title="Engineer",
        salary_text="20K",
        jd_text="签约奖2万，股权价值另议。",
    )
    duplicated_requirement = JobRequirement(
        requirement_id="requirement_duplicate",
        opportunity_id=opportunity.opportunity_id,
        category="work_condition",
        canonical_name="签约奖",
        requirement_text="签约奖2万，股权价值另议。",
        source_kind="jd",
    )

    result = build_opportunity_compensation(opportunity, [duplicated_requirement])

    signing = [
        item for item in result["components"] if item["code"] == "signing_bonus"
    ]
    assert len(signing) == 1
    assert result["fixedAnnualCash"]["lowWan"] == 24.0
    assert result["estimatedTotalAnnualIncome"]["lowWan"] == 26.0
    assert result["excludedUnknownComponentCodes"] == ["equity"]


def test_unsourced_or_model_derived_requirement_never_enters_total() -> None:
    opportunity = JobOpportunity(
        "job_model_claim",
        company_name="Example",
        job_title="Engineer",
        salary_text="20K",
    )
    model_requirement = JobRequirement(
        requirement_id="requirement_model",
        opportunity_id=opportunity.opportunity_id,
        category="work_condition",
        canonical_name="bonus",
        requirement_text="模型猜测签约奖10万。",
        source_kind="model",
    )

    result = build_opportunity_compensation(opportunity, [model_requirement])

    assert result["components"] == []
    assert result["estimatedTotalAnnualIncome"]["lowWan"] == 24.0
    assert result["estimatedTotalAnnualIncome"]["includedComponentCodes"] == []


def test_sourced_variable_performance_cash_range_enters_estimate_as_non_guaranteed() -> None:
    opportunity = JobOpportunity(
        "job_performance_cash",
        company_name="Example",
        job_title="Engineer",
        salary_text="20K",
        jd_text="绩效奖金2-4万，最终金额按年度考核结果确定。",
    )

    result = build_opportunity_compensation(opportunity)

    component = next(
        item
        for item in result["components"]
        if item["code"] == "performance_bonus_range"
    )
    assert component["state"] == "variable_sourced_range"
    assert component["includedInEstimatedTotal"] is True
    assert result["estimatedTotalAnnualIncome"]["lowWan"] == 26.0
    assert result["estimatedTotalAnnualIncome"]["highWan"] == 28.0
    assert result["estimatedTotalAnnualIncome"]["notGuaranteed"] is True
