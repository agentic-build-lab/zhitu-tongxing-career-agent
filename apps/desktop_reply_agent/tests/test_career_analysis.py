from __future__ import annotations

import pytest

from desktop_reply_agent.career_analysis import (
    analyze_opportunity,
    build_recruiter_context,
    revalidate_external_assessment,
)
from desktop_reply_agent.career_models import (
    CandidateProfile,
    CareerScoringSettings,
    JobOpportunity,
    OpportunityAssessment,
    effective_assessment_gate,
)
from desktop_reply_agent.career_preference_signals import (
    salary_cash_range,
    salary_monthly_k,
)


def test_matching_job_scores_higher_than_unrelated_job() -> None:
    profile = CandidateProfile(
        education="本科",
        major="自动化",
        target_roles=["AI算法工程师"],
        salary_min_k=15,
        skills=["Python", "PyTorch", "机器学习", "自动控制"],
        projects="使用PyTorch完成控制系统异常检测项目",
    )
    matching = JobOpportunity(
        "job_matching",
        company_name="智能科技公司",
        job_title="AI算法工程师",
        salary_text="18-28K",
        jd_text="本科及以上，熟悉Python、PyTorch、机器学习和自动控制",
        industry_outlook="人工智能与机器人核心研发",
    )
    unrelated = JobOpportunity(
        "job_unrelated",
        company_name="传统贸易公司",
        job_title="高级Java后端",
        salary_text="8-10K",
        jd_text="要求Java、Kubernetes、Redis、MySQL，5年以上开发经验",
    )

    matching_result = analyze_opportunity(profile, matching)
    unrelated_result = analyze_opportunity(profile, unrelated)

    assert matching_result.total_score > unrelated_result.total_score
    assert "Python" in matching_result.matched_skills
    assert unrelated_result.salary_score < matching_result.salary_score


def test_analysis_separates_quick_gaps_and_hard_constraints() -> None:
    profile = CandidateProfile(
        education="本科",
        skills=["Python"],
    )
    job = JobOpportunity(
        "job_gap",
        company_name="研究院",
        job_title="算法研究员",
        jd_text="博士学历，熟悉Python、Docker、深度学习",
    )

    result = analyze_opportunity(profile, job)

    assert "Docker" in result.quick_learn_gaps
    assert any("博士" in gap for gap in result.blocking_gaps)
    assert result.gate_state == "excluded"
    assert result.recommendation.startswith("暂不投递")


def test_recruiter_context_keeps_confirmed_facts_and_review_boundaries() -> None:
    profile = CandidateProfile(
        education="本科",
        major="自动化",
        skills=["Python"],
        projects="控制算法课程项目",
        capability_summary="具备Python与控制算法项目经验",
    )
    job = JobOpportunity(
        "job_context",
        company_name="甲公司",
        job_title="控制算法工程师",
        jd_text="熟悉Python和控制算法",
    )
    assessment = analyze_opportunity(profile, job)

    context = build_recruiter_context(profile, job, assessment)

    assert "具备Python与控制算法项目经验" in context
    assert "甲公司" in context
    assert "不要虚构" in context
    assert "等待用户确认" in context


def test_user_defined_weights_change_ranking_behavior() -> None:
    profile = CandidateProfile(
        salary_min_k=15,
        skills=["Python"],
    )
    low_salary = JobOpportunity(
        "low_salary",
        company_name="甲公司",
        job_title="Python工程师",
        salary_text="8-10K",
        jd_text="熟悉Python",
    )
    high_salary = JobOpportunity(
        "high_salary",
        company_name="乙公司",
        job_title="Python工程师",
        salary_text="20-30K",
        jd_text="熟悉Python",
    )
    salary_only = CareerScoringSettings(
        fit_weight=0,
        salary_weight=100,
        company_weight=0,
        competition_weight=0,
        long_term_weight=0,
        manual_priority_weight=0,
    )

    low_result = analyze_opportunity(profile, low_salary, salary_only)
    high_result = analyze_opportunity(profile, high_salary, salary_only)

    assert low_result.gate_state == "excluded"
    assert low_result.total_score < low_result.salary_score
    assert high_result.salary_score == 100
    assert high_result.total_score < high_result.salary_score
    assert high_result.total_score > low_result.total_score


def test_component_scorecard_enforces_five_minimums_and_penalizes_review() -> None:
    settings = CareerScoringSettings(
        fit_minimum_score=95,
        salary_minimum_score=40,
        company_minimum_score=40,
        competition_minimum_score=40,
        long_term_minimum_score=40,
        critical_component_score=30,
        component_gate_penalty=13,
    )
    profile = CandidateProfile(
        education="本科",
        salary_min_k=10,
        skills=["Python"],
        projects="Python自动化项目",
    )
    opportunity = JobOpportunity(
        "review_gate",
        company_name="甲公司",
        job_title="AI应用工程师",
        salary_text="20-30K",
        jd_text="任职要求：熟悉Python和Docker。",
        company_stage="成长型企业",
        industry_outlook="AI应用持续增长",
        work_schedule="双休",
        interview_format="线上两轮",
        written_test="无笔试",
        interview_difficulty="中等",
    )

    result = analyze_opportunity(profile, opportunity, settings)

    assert set(result.scorecard) == {
        "fit",
        "salary",
        "company",
        "competition",
        "longTerm",
    }
    assert {
        name: item["minimum"] for name, item in result.scorecard.items()
    } == {
        "fit": 95,
        "salary": 40,
        "company": 40,
        "competition": 40,
        "longTerm": 40,
    }
    assert result.scorecard["fit"]["status"] == "review"
    assert all(
        result.scorecard[name]["status"] == "pass"
        for name in ("salary", "company", "competition", "longTerm")
    )
    assert result.gate_state == "review"
    assert result.gate_penalty == settings.component_gate_penalty
    assert result.weighted_score is not None
    assert result.weighted_score > result.total_score
    assert result.total_score == max(
        0,
        result.weighted_score - result.gate_penalty,
    )
    assert any("岗位匹配" in reason for reason in result.gate_failures)


def test_unknown_company_information_requires_research_before_passing_gate() -> None:
    result = analyze_opportunity(
        CandidateProfile(
            salary_min_k=10,
            skills=["Python"],
            projects="Python项目",
        ),
        JobOpportunity(
            "unknown_company",
            company_name="待核实公司",
            job_title="Python工程师",
            salary_text="20-30K",
            jd_text="任职要求：熟悉Python。",
        ),
    )

    assert result.gate_state == "needs_research"
    assert result.scorecard["company"]["status"] == "unknown"
    assert any("公司情况资料不足" in reason for reason in result.gate_failures)
    assert result.recommendation.startswith("完成缺失信息核实")


def test_critical_component_score_excludes_even_when_weighted_total_is_usable() -> None:
    result = analyze_opportunity(
        CandidateProfile(
            salary_min_k=15,
            skills=["Python"],
            projects="Python项目",
        ),
        JobOpportunity(
            "critical_salary",
            company_name="甲公司",
            job_title="Python工程师",
            salary_text="8-10K",
            jd_text="任职要求：熟悉Python。",
            company_stage="成长型企业",
            industry_outlook="软件服务稳定增长",
            work_schedule="双休",
            interview_format="线上面试",
            written_test="无笔试",
            interview_difficulty="中等",
        ),
    )

    assert result.salary_score < CareerScoringSettings().critical_component_score
    assert result.scorecard["salary"]["status"] == "excluded"
    assert result.gate_state == "excluded"
    assert result.gate_penalty >= CareerScoringSettings().hard_constraint_penalty
    assert result.weighted_score is not None
    assert result.total_score == max(
        0,
        result.weighted_score - result.gate_penalty,
    )
    assert any("薪资" in reason for reason in result.exclusion_reasons)
    assert result.recommendation.startswith("暂不投递")


def test_legacy_assessment_is_rechecked_against_current_component_thresholds() -> None:
    settings = CareerScoringSettings()
    passing = OpportunityAssessment(
        opportunity_id="legacy_pass",
        total_score=70,
        fit_score=settings.fit_minimum_score,
        salary_score=settings.salary_minimum_score,
        company_score=settings.company_minimum_score,
        competition_score=settings.competition_minimum_score,
        long_term_score=settings.long_term_minimum_score,
    )
    review = OpportunityAssessment(
        opportunity_id="legacy_review",
        total_score=70,
        fit_score=80,
        salary_score=80,
        company_score=settings.company_minimum_score - 1,
        competition_score=80,
        long_term_score=80,
    )
    excluded = OpportunityAssessment(
        opportunity_id="legacy_excluded",
        total_score=70,
        fit_score=80,
        salary_score=settings.critical_component_score - 1,
        company_score=80,
        competition_score=80,
        long_term_score=80,
    )
    unknown = OpportunityAssessment(
        opportunity_id="legacy_unknown",
        total_score=70,
        fit_score=80,
        salary_score=80,
        company_score=80,
        competition_score=80,
        long_term_score=80,
        scorecard={"company": {"status": "unknown"}},
    )

    assert effective_assessment_gate(passing, settings) == ("pass", [])
    review_state, review_reasons = effective_assessment_gate(review, settings)
    excluded_state, excluded_reasons = effective_assessment_gate(excluded, settings)
    unknown_state, unknown_reasons = effective_assessment_gate(unknown, settings)

    assert review_state == "review"
    assert any("公司情况" in reason for reason in review_reasons)
    assert excluded_state == "excluded"
    assert any("薪资" in reason for reason in excluded_reasons)
    assert unknown_state == "needs_research"
    assert any("公司情况资料不足" in reason for reason in unknown_reasons)


def test_salary_floor_core_target_and_upside_are_distinct() -> None:
    profile = CandidateProfile(
        salary_min_k=10,
        salary_max_k=30,
        salary_target_min_k=15,
        salary_target_max_k=25,
        skills=["Python"],
    )

    below_floor = analyze_opportunity(
        profile,
        JobOpportunity(
            "below_floor",
            company_name="甲公司",
            job_title="Python工程师",
            salary_text="8-9K",
            jd_text="熟悉Python",
        ),
    )
    below_target = analyze_opportunity(
        profile,
        JobOpportunity(
            "below_target",
            company_name="乙公司",
            job_title="Python工程师",
            salary_text="11-14K",
            jd_text="熟悉Python",
        ),
    )
    core_target = analyze_opportunity(
        profile,
        JobOpportunity(
            "core_target",
            company_name="丙公司",
            job_title="Python工程师",
            salary_text="15-25K",
            jd_text="熟悉Python",
        ),
    )
    upside = analyze_opportunity(
        profile,
        JobOpportunity(
            "upside",
            company_name="丁公司",
            job_title="Python工程师",
            salary_text="30-40K",
            jd_text="熟悉Python",
        ),
    )

    assert below_floor.salary_score == 15
    assert any("可接受下限" in gap for gap in below_floor.blocking_gaps)
    assert below_target.salary_score == 55
    assert not any("可接受下限" in gap for gap in below_target.blocking_gaps)
    assert core_target.salary_score == 100
    assert upside.salary_score == 100


def test_salary_parser_accepts_common_chinese_platform_monthly_formats() -> None:
    assert salary_monthly_k("1.5-2.5万") == (15.0, 25.0)
    assert salary_monthly_k("1.2-1.8万·13薪") == (12.0, 18.0)
    assert salary_monthly_k("15-30万/年") == (12.5, 25.0)
    assert salary_monthly_k("15K·13薪") == (15.0, 15.0)
    assert salary_monthly_k("15k–25k") == (15.0, 25.0)


def test_salary_parser_prioritizes_annual_wording_over_monthly_fallback() -> None:
    annual_values = (
        "年薪20-30万元",
        "20-30万元/年",
        "20万-30万元/年",
    )

    for value in annual_values:
        parsed = salary_cash_range(value)
        assert parsed is not None
        assert parsed.annual_cash_low_wan == 20
        assert parsed.annual_cash_high_wan == 30
        assert parsed.annualization_basis == "listed_annual"

    assert salary_cash_range("年薪30-20万元") is None

    single_monthly = salary_cash_range("15K·13薪")
    assert single_monthly is not None
    assert single_monthly.annual_cash_low_wan == 19.5
    assert single_monthly.annual_cash_high_wan == 19.5
    assert single_monthly.annualization_basis == "listed_salary_months"


def test_salary_parser_annualizes_stated_salary_months_without_inventing_bonus() -> None:
    thirteen_months = salary_cash_range("1.2-1.8万·13薪")
    fourteen_to_fifteen = salary_cash_range("15K-25K·14-15薪")
    assumed_twelve = salary_cash_range("1.5-2.5万")

    assert thirteen_months is not None
    assert thirteen_months.annual_cash_low_wan == 15.6
    assert thirteen_months.annual_cash_high_wan == 23.4
    assert thirteen_months.annualization_basis == "listed_salary_months"
    assert fourteen_to_fifteen is not None
    assert fourteen_to_fifteen.salary_months_low == 14
    assert fourteen_to_fifteen.salary_months_high == 15
    assert fourteen_to_fifteen.annual_cash_low_wan == 21
    assert fourteen_to_fifteen.annual_cash_high_wan == 37.5
    assert assumed_twelve is not None
    assert assumed_twelve.annual_cash_low_wan == 18
    assert assumed_twelve.annual_cash_high_wan == 30
    assert assumed_twelve.annualization_basis == "assumed_12_months"


def test_salary_monthly_floor_remains_primary_while_extra_months_affect_target() -> None:
    profile = CandidateProfile(
        salary_min_k=10,
        salary_max_k=30,
        salary_target_min_k=15,
        salary_target_max_k=25,
        skills=["Python"],
    )
    twelve_months = analyze_opportunity(
        profile,
        JobOpportunity(
            "twelve_months",
            company_name="甲公司",
            job_title="Python工程师",
            salary_text="10-14K",
            jd_text="熟悉Python",
        ),
    )
    fourteen_months = analyze_opportunity(
        profile,
        JobOpportunity(
            "fourteen_months",
            company_name="乙公司",
            job_title="Python工程师",
            salary_text="10-14K·14薪",
            jd_text="熟悉Python",
        ),
    )
    below_monthly_floor = analyze_opportunity(
        profile,
        JobOpportunity(
            "below_monthly_floor",
            company_name="丙公司",
            job_title="Python工程师",
            salary_text="8-9K·20薪",
            jd_text="熟悉Python",
        ),
    )

    assert twelve_months.salary_score == 55
    assert fourteen_months.salary_score == 88
    assert not fourteen_months.blocking_gaps
    assert below_monthly_floor.salary_score == 15
    assert any("可接受下限" in gap for gap in below_monthly_floor.blocking_gaps)


def test_salary_labels_support_one_sided_targets_without_zero_ranges() -> None:
    floor_only = analyze_opportunity(
        CandidateProfile(salary_min_k=10, skills=["Python"]),
        JobOpportunity(
            "floor_only",
            company_name="甲公司",
            job_title="Python工程师",
            salary_text="20-30K",
            jd_text="熟悉Python",
        ),
    )
    ceiling_only = analyze_opportunity(
        CandidateProfile(salary_max_k=25, skills=["Python"]),
        JobOpportunity(
            "ceiling_only",
            company_name="乙公司",
            job_title="Python工程师",
            salary_text="15-20K",
            jd_text="熟悉Python",
        ),
    )

    assert "-0万" not in floor_only.explanation
    assert "0-" not in floor_only.explanation
    assert "-0万" not in ceiling_only.explanation
    assert "0万核心" not in ceiling_only.explanation


def test_vertical_industry_agent_scenario_is_a_bonus_not_an_exclusion() -> None:
    profile = CandidateProfile(
        skills=["Python"],
        preferred_work_scenarios=["传统行业AI智能体落地"],
    )
    vertical = JobOpportunity(
        "vertical",
        company_name="连锁餐饮集团",
        job_title="AI应用工程师",
        jd_text="为连锁门店搭建AI智能体、知识库和业务流程改造解决方案。",
    )
    ai_native = JobOpportunity(
        "ai_native",
        company_name="人工智能平台公司",
        job_title="AI Agent工程师",
        jd_text="研发通用AI Agent平台与工具调用框架，熟悉Python。",
    )

    vertical_result = analyze_opportunity(profile, vertical)
    ai_native_result = analyze_opportunity(profile, ai_native)

    assert vertical_result.long_term_score > ai_native_result.long_term_score
    assert "命中优先场景" in vertical_result.explanation
    assert not ai_native_result.blocking_gaps


def test_industry_preferences_affect_long_term_value() -> None:
    profile = CandidateProfile(
        skills=["Python"],
        preferred_industries=["机器人"],
        excluded_industries=["博彩"],
    )
    preferred = JobOpportunity(
        "preferred",
        company_name="机器人公司",
        job_title="工程师",
        jd_text="Python开发",
        industry_outlook="机器人行业",
    )
    excluded = JobOpportunity(
        "excluded",
        company_name="游戏公司",
        job_title="工程师",
        jd_text="Python开发",
        industry_outlook="博彩业务",
    )

    preferred_result = analyze_opportunity(profile, preferred)
    excluded_result = analyze_opportunity(profile, excluded)

    assert preferred_result.long_term_score > excluded_result.long_term_score


def test_competition_attainability_depends_on_candidate_evidence() -> None:
    job = JobOpportunity(
        "competitive",
        company_name="头部机器人公司",
        job_title="算法工程师",
        jd_text="硕士学历，熟悉Python、PyTorch、C++、ROS和深度学习，3年以上相关经验",
        company_stage="头部企业",
    )
    strong = CandidateProfile(
        education="博士",
        target_roles=["算法工程师"],
        skills=["Python", "PyTorch", "C++", "ROS", "深度学习"],
        projects="机器人算法项目" * 50,
        work_experience="三年机器人算法研发和真机部署经验" * 10,
        links="https://github.com/example",
        capability_summary="完整能力摘要",
    )
    weak = CandidateProfile(education="本科", skills=["Python"])

    strong_result = analyze_opportunity(strong, job)
    weak_result = analyze_opportunity(weak, job)

    assert strong_result.competition_score > weak_result.competition_score
    assert any("技能覆盖" in item for item in weak_result.competition_factors)
    assert any("学历" in item for item in weak_result.blocking_gaps)


def test_missing_jd_uses_conservative_competition_score() -> None:
    result = analyze_opportunity(
        CandidateProfile(skills=["Python"]),
        JobOpportunity("empty_jd", company_name="甲公司", job_title="工程师"),
    )

    assert result.competition_score == 45
    assert "当前JD未识别" in result.requirement_summary[0]


def test_full_time_preference_blocks_internship() -> None:
    profile = CandidateProfile(
        preferred_employment_types=["全职"],
        education="本科",
        skills=["Python"],
    )
    internship = JobOpportunity(
        "internship",
        company_name="机器人公司",
        job_title="具身智能算法实习生",
        salary_text="300-350元/天",
        jd_text="本科及以上，熟悉Python，参与VLA模型训练。",
    )

    result = analyze_opportunity(profile, internship)

    assert any("当前仅接受全职" in gap for gap in result.blocking_gaps)
    assert result.gate_state == "excluded"
    assert result.recommendation.startswith("暂不投递")
    assert "用工类型：实习" in result.requirement_summary


def test_sourced_role_requirements_are_analyzed_when_jd_is_missing() -> None:
    profile = CandidateProfile(skills=["Python", "PyTorch"])
    job = JobOpportunity(
        "sourced_role",
        company_name="机器人公司",
        job_title="具身大模型算法工程师",
        salary_text="25-35K",
        role_responsibilities=(
            "全职，3年以上经验，要求Python、PyTorch、ROS、VLA模型训练和部署经验。"
        ),
    )

    result = analyze_opportunity(profile, job)

    assert "Python" in result.matched_skills
    assert "PyTorch" in result.matched_skills
    assert any("经验" in item for item in result.requirement_summary)


def _fully_described_experience_opportunity(
    opportunity_id: str,
    experience_requirement: str,
    *,
    salary_text: str = "15-25K",
    cohort_requirement: str = "",
    education_requirement: str = "本科及以上",
) -> JobOpportunity:
    return JobOpportunity(
        opportunity_id,
        company_name="成长型企业",
        job_title="AI Agent工程师",
        salary_text=salary_text,
        jd_text=(
            f"{cohort_requirement}{education_requirement}，全职，"
            f"{experience_requirement}相关工作经验；"
            "负责使用Python开发AI Agent、RAG知识库和自动化工作流。"
        ),
        company_stage="成长型企业",
        industry_outlook="企业AI应用持续增长",
        work_schedule="双休",
        interview_format="线上两轮",
        written_test="无笔试",
        interview_difficulty="中等",
    )


def test_profile_only_project_cannot_unlock_experience_stretch_lane(
) -> None:
    profile = CandidateProfile(
        education="本科",
        graduation_year="2026",
        target_roles=["AI Agent工程师"],
        skills=["Python", "Agent", "RAG"],
        projects="完成过AI Agent、RAG知识库与自动化工作流项目。",
        work_experience="应届毕业生，0年全职相关工作经验",
        salary_min_k=10,
    )

    result = analyze_opportunity(
        profile,
        _fully_described_experience_opportunity(
            "fresh_graduate_one_to_three_years",
            "1-3年",
        ),
    )

    assert result.application_lane == "hold"
    assert result.gate_state == "review"
    assert result.evidence_compensation_actions == []
    assert set(result.evidence_gap_skills) >= {"Python", "Agent", "RAG"}
    assert result.exclusion_reasons == []


@pytest.mark.parametrize("experience_requirement", ("2年以上", "3年以上"))
def test_fresh_graduate_larger_experience_shortfall_stays_on_hold(
    experience_requirement: str,
) -> None:
    profile = CandidateProfile(
        education="本科",
        graduation_year="2026",
        target_roles=["AI Agent工程师"],
        skills=["Python", "Agent", "RAG"],
        projects="完成过AI Agent、RAG知识库与自动化工作流项目。",
        work_experience="应届毕业生，0年全职相关工作经验",
        salary_min_k=10,
    )

    result = analyze_opportunity(
        profile,
        _fully_described_experience_opportunity(
            f"fresh_graduate_hold_{experience_requirement}",
            experience_requirement,
        ),
    )

    assert result.application_lane == "hold"
    assert result.gate_state == "review"
    assert any(
        "当前只能核实约0年" in reason
        for reason in result.application_lane_reasons
    )
    assert any(
        "当前只能核实约0年" in gap
        for gap in result.blocking_gaps
    )
    assert result.exclusion_reasons == []


def test_experience_stretch_does_not_downgrade_salary_floor_exclusion() -> None:
    profile = CandidateProfile(
        education="本科",
        graduation_year="2026",
        target_roles=["AI Agent工程师"],
        skills=["Python", "Agent", "RAG"],
        projects="完成过AI Agent与RAG项目。",
        work_experience="应届毕业生，0年全职相关工作经验",
        salary_min_k=10,
    )

    result = analyze_opportunity(
        profile,
        _fully_described_experience_opportunity(
            "fresh_graduate_below_salary_floor",
            "1-3年",
            salary_text="8-9K",
        ),
    )

    assert result.scorecard["salary"]["status"] == "excluded"
    assert result.gate_state == "excluded"
    assert any("薪资" in reason for reason in result.exclusion_reasons)


@pytest.mark.parametrize(
    ("profile_overrides", "job_overrides", "expected_reason"),
    (
        (
            {"education": "本科"},
            {"education_requirement": "硕士及以上"},
            "硕士",
        ),
        (
            {"education": "本科", "graduation_year": "2024"},
            {"cohort_requirement": "仅限2025届，"},
            "当前毕业年份为2024",
        ),
    ),
)
def test_experience_stretch_does_not_downgrade_confirmed_qualification_conflicts(
    profile_overrides: dict[str, str],
    job_overrides: dict[str, str],
    expected_reason: str,
) -> None:
    profile = CandidateProfile(
        education=profile_overrides.get("education", "本科"),
        graduation_year=profile_overrides.get("graduation_year", "2026"),
        target_roles=["AI Agent工程师"],
        skills=["Python", "Agent", "RAG"],
        projects="完成过AI Agent与RAG项目。",
        work_experience="应届毕业生，0年全职相关工作经验",
        salary_min_k=10,
    )
    opportunity = _fully_described_experience_opportunity(
        "fresh_graduate_confirmed_conflict",
        "1-3年",
        **job_overrides,
    )

    result = analyze_opportunity(profile, opportunity)

    assert result.gate_state == "excluded"
    assert any(
        expected_reason in reason for reason in result.exclusion_reasons
    )


def test_structured_experience_range_is_treated_as_minimum_requirement() -> None:
    profile = CandidateProfile(
        education="全日制本科",
        major="自动化",
        target_roles=["AI工程师"],
        preferred_cities=["北京"],
        skills=["Python"],
        projects="AI Agent项目",
        career_goal="从事AI应用工程",
    )
    opportunity = JobOpportunity(
        "job_range",
        company_name="甲公司",
        job_title="AI工程师",
        city="北京",
        role_responsibilities="北京朝阳，3-5年、本科，要求Python和大模型项目经验。",
    )

    result = analyze_opportunity(profile, opportunity)

    assert "岗位要求至少3年相关经验，当前档案未填写工作经历" in result.blocking_gaps
    assert "经验门槛：3年以上" in result.competition_factors


def test_verified_experience_shortfall_requires_review_instead_of_hard_exclusion() -> None:
    profile = CandidateProfile(
        education="本科",
        target_roles=["AI工程师"],
        skills=["Python"],
        work_experience="2年AI应用研发经验",
        salary_min_k=10,
    )
    opportunity = JobOpportunity(
        "job_experience_shortfall",
        company_name="甲公司",
        job_title="AI工程师",
        salary_text="20-30K",
        jd_text="全职，3年以上相关经验，要求Python。",
        company_stage="成长期",
        industry_outlook="稳定发展",
        work_schedule="双休",
        interview_format="线上",
        written_test="无",
        interview_difficulty="中等",
    )

    result = analyze_opportunity(profile, opportunity)

    assert result.gate_state == "review"
    assert not result.exclusion_reasons
    assert any("只能核实约2年" in gap for gap in result.blocking_gaps)
    assert any("只能核实约2年" in reason for reason in result.gate_failures)


def test_unquantified_experience_and_missing_graduation_year_hold_for_research() -> None:
    profile = CandidateProfile(
        education="本科",
        target_roles=["AI工程师"],
        skills=["Python"],
        work_experience="参与AI应用研发与交付",
        salary_min_k=10,
    )
    opportunity = JobOpportunity(
        "job_qualification_unknown",
        company_name="甲公司",
        job_title="AI工程师",
        salary_text="20-30K",
        jd_text="2025届，全职，3年以上相关经验，要求Python。",
        company_stage="成长期",
        industry_outlook="稳定发展",
        work_schedule="双休",
        interview_format="线上",
        written_test="无",
        interview_difficulty="中等",
    )

    result = analyze_opportunity(profile, opportunity)

    assert result.gate_state == "needs_research"
    assert not result.exclusion_reasons
    assert result.scorecard["fit"]["status"] == "unknown"
    assert any("无法核实累计年限" in gap for gap in result.blocking_gaps)
    assert any("未填写毕业年份" in gap for gap in result.blocking_gaps)


def test_confirmed_graduation_year_mismatch_remains_a_hard_exclusion() -> None:
    profile = CandidateProfile(
        education="本科",
        graduation_year="2024",
        target_roles=["AI工程师"],
        skills=["Python"],
        salary_min_k=10,
    )
    opportunity = JobOpportunity(
        "job_graduation_mismatch",
        company_name="甲公司",
        job_title="AI工程师",
        salary_text="20-30K",
        jd_text="仅限2025届，全职，要求Python。",
        company_stage="成长期",
        industry_outlook="稳定发展",
        work_schedule="双休",
        interview_format="线上",
        written_test="无",
        interview_difficulty="中等",
    )

    result = analyze_opportunity(profile, opportunity)

    assert result.gate_state == "excluded"
    assert any("当前毕业年份为2024" in reason for reason in result.exclusion_reasons)


def test_decorated_graduation_year_matches_multi_year_cohort() -> None:
    profile = CandidateProfile(
        education="本科",
        major="自动化",
        graduation_year="2026届",
        target_roles=["AI应用工程师"],
        skills=["Python", "LLM"],
        salary_min_k=10,
    )
    opportunity = JobOpportunity(
        "job_multi_year_cohort",
        company_name="甲公司",
        job_title="AI应用工程师",
        salary_text="15-25K",
        jd_text="面向2026/2027届本科生，自动化专业优先，要求Python和LLM。",
        company_stage="成熟企业",
        industry_outlook="稳定发展",
        work_schedule="双休",
        interview_format="线上",
        written_test="无",
        interview_difficulty="中等",
    )

    result = analyze_opportunity(profile, opportunity)

    assert not any("岗位限定2026/2027届" in gap for gap in result.blocking_gaps)
    assert not any("当前毕业年份" in reason for reason in result.exclusion_reasons)
    assert result.gate_state != "excluded"


def test_unparseable_graduation_label_requires_research_instead_of_exclusion() -> None:
    profile = CandidateProfile(
        education="本科",
        graduation_year="应届",
        target_roles=["AI应用工程师"],
        skills=["Python"],
        salary_min_k=10,
    )
    opportunity = JobOpportunity(
        "job_unparseable_cohort",
        company_name="甲公司",
        job_title="AI应用工程师",
        salary_text="15-25K",
        jd_text="仅限2026届本科生，要求Python。",
        company_stage="成熟企业",
        industry_outlook="稳定发展",
        work_schedule="双休",
        interview_format="线上",
        written_test="无",
        interview_difficulty="中等",
    )

    result = analyze_opportunity(profile, opportunity)

    assert result.gate_state == "needs_research"
    assert any("无法规范化核验" in gap for gap in result.blocking_gaps)
    assert not result.exclusion_reasons


def test_explicit_or_skill_requirement_is_satisfied_by_either_option() -> None:
    profile = CandidateProfile(skills=["Python"])
    opportunity = JobOpportunity(
        "job_language_choice",
        company_name="甲公司",
        job_title="后端工程师",
        jd_text="要求掌握Go或Python，并熟悉Docker。",
    )

    result = analyze_opportunity(profile, opportunity)

    assert "Python" in result.matched_skills
    assert "Go" not in result.quick_learn_gaps
    assert all("Go" not in gap for gap in result.blocking_gaps)
    assert "技能：Go / Python（任选其一）、Docker" in result.requirement_summary


def test_python_or_java_is_not_two_requirements() -> None:
    result = analyze_opportunity(
        CandidateProfile(skills=["Python"]),
        JobOpportunity(
            "job_python_or_java",
            company_name="甲公司",
            job_title="应用工程师",
            jd_text="熟悉Python或Java。",
        ),
    )

    assert result.matched_skills == ["Python"]
    assert result.quick_learn_gaps == []
    assert result.blocking_gaps == []
    assert result.requirement_summary == ["技能：Python / Java（任选其一）"]


def test_one_of_framework_list_becomes_one_deep_gap() -> None:
    profile = CandidateProfile()
    opportunity = JobOpportunity(
        "job_framework_choice",
        company_name="乙公司",
        job_title="机器学习工程师",
        jd_text="熟悉PyTorch/TensorFlow/Scikit-learn之一。",
    )

    result = analyze_opportunity(profile, opportunity)

    assert result.blocking_gaps == []
    assert result.quick_learn_gaps == []
    assert "PyTorch / TensorFlow / Scikit-learn（任选其一）" in result.interview_focus
    assert any(
        "重点准备原理与项目迁移回答：PyTorch / TensorFlow / Scikit-learn（任选其一）"
        in item
        for item in result.short_preparation_plan
    )
    assert "识别到1项技能要求" in result.explanation


def test_normal_skill_list_is_not_treated_as_alternative_group() -> None:
    profile = CandidateProfile()
    opportunity = JobOpportunity(
        "job_mandatory_list",
        company_name="丙公司",
        job_title="平台工程师",
        jd_text="要求掌握Python、Java和Docker。",
    )

    result = analyze_opportunity(profile, opportunity)

    assert result.blocking_gaps == []
    assert result.quick_learn_gaps == ["Docker"]
    assert {"Python", "Java"} <= set(result.interview_focus)


def _evidence_gate_opportunity(opportunity_id: str) -> JobOpportunity:
    return JobOpportunity(
        opportunity_id,
        company_name="证据门测试公司",
        job_title="Python工程师",
        city="北京",
        salary_text="20-30K",
        jd_text="本科及以上，要求熟悉Python。",
        company_stage="成长型企业",
        industry_outlook="软件服务稳定增长",
        work_schedule="双休",
        interview_format="线上两轮",
        written_test="无笔试",
        interview_difficulty="中等",
    )


def test_profile_keyword_is_declared_evidence_not_verified_match() -> None:
    profile = CandidateProfile(
        education="本科",
        target_roles=["Python工程师"],
        preferred_cities=["北京"],
        salary_min_k=10,
        skills=["Python"],
    )

    result = analyze_opportunity(
        profile,
        _evidence_gate_opportunity("profile_only_skill"),
    )

    assert result.matched_skills == ["Python"]
    assert result.verified_matched_skills == []
    assert result.evidence_gap_skills == ["Python"]
    assert result.skill_evidence_maturity == {"Python": 35}
    assert result.fit_score < 100
    assert result.scorecard["fit"]["status"] == "pass"
    assert result.application_lane == "hold"
    assert not any("仅在画像声明" in reason for reason in result.gate_failures)
    assert any("竞争可达性" in reason for reason in result.gate_failures)
    assert result.blocking_gaps == []


def test_profile_only_skill_gap_does_not_block_otherwise_qualified_application() -> None:
    profile = CandidateProfile(
        education="本科",
        target_roles=["AI应用工程师"],
        preferred_cities=["北京"],
        salary_min_k=10,
        skills=["Python", "大模型"],
        projects="已确认的Python项目",
    )
    opportunity = JobOpportunity(
        "learn_after_application",
        company_name="学习优先测试公司",
        job_title="AI应用工程师",
        city="北京",
        salary_text="20-30K",
        jd_text="本科及以上，要求熟悉Python和大模型应用开发。",
        company_stage="成长型企业",
        industry_outlook="人工智能应用持续增长",
        work_schedule="双休",
        interview_format="线上两轮",
        written_test="无笔试",
        interview_difficulty="中等",
    )
    snapshot = {
        "fingerprint": "b" * 64,
        "claimCount": 1,
        "claims": [
            {
                "evidenceType": "skill",
                "claimType": "skill",
                "canonicalName": "Python",
                "skills": ["Python"],
                "technicalStack": [],
                "metrics": [],
                "sourceRef": "",
            }
        ],
    }

    result = analyze_opportunity(
        profile,
        opportunity,
        candidate_evidence=snapshot,
    )

    assert result.verified_matched_skills == ["Python"]
    assert result.evidence_gap_skills == ["大模型"]
    assert result.scorecard["fit"]["status"] == "pass"
    assert result.application_lane == "primary"
    assert result.blocking_gaps == []
    assert any("优先补齐能力证据：大模型" in item for item in result.short_preparation_plan)


def test_confirmed_skill_claim_crosses_evidence_coverage_threshold() -> None:
    profile = CandidateProfile(
        education="本科",
        target_roles=["Python工程师"],
        preferred_cities=["北京"],
        salary_min_k=10,
        skills=["Python"],
    )
    opportunity = _evidence_gate_opportunity("confirmed_skill")
    profile_only = analyze_opportunity(profile, opportunity)
    snapshot = {
        "fingerprint": "a" * 64,
        "claimCount": 1,
        "claims": [
            {
                "evidenceType": "skill",
                "claimType": "skill",
                "canonicalName": "Python",
                "skills": ["Python"],
                "technicalStack": [],
                "metrics": [],
                "sourceRef": "",
            }
        ],
    }

    confirmed = analyze_opportunity(
        profile,
        opportunity,
        candidate_evidence=snapshot,
    )

    assert confirmed.verified_matched_skills == ["Python"]
    assert confirmed.evidence_gap_skills == []
    assert confirmed.skill_evidence_maturity == {"Python": 70}
    assert confirmed.fit_score > profile_only.fit_score
    assert confirmed.candidate_evidence_fingerprint == "a" * 64


def test_external_reasoner_cannot_score_past_server_evidence_cap() -> None:
    settings = CareerScoringSettings()
    opportunity = _evidence_gate_opportunity("external_evidence_cap")
    server_reference = analyze_opportunity(
        CandidateProfile(
            education="本科",
            salary_min_k=10,
            skills=["Python"],
        ),
        opportunity,
        settings,
    )
    proposed = OpportunityAssessment(
        opportunity_id=opportunity.opportunity_id,
        total_score=100,
        fit_score=100,
        salary_score=100,
        company_score=100,
        competition_score=100,
        long_term_score=100,
        verified_matched_skills=["Python"],
    )

    revalidated = revalidate_external_assessment(
        proposed,
        server_reference=server_reference,
        opportunity=opportunity,
        settings=settings,
    )

    assert revalidated.fit_score == server_reference.fit_score
    assert revalidated.verified_matched_skills == []
    assert revalidated.evidence_gap_skills == ["Python"]
    assert revalidated.gate_state == "review"


def test_legacy_assessment_payload_defaults_new_evidence_fields() -> None:
    legacy = OpportunityAssessment.from_dict(
        {
            "opportunity_id": "legacy_evidence_contract",
            "total_score": 70,
            "fit_score": 70,
            "salary_score": 70,
            "company_score": 70,
            "competition_score": 70,
            "long_term_score": 70,
            "matched_skills": ["Python"],
        }
    )

    assert legacy.matched_skills == ["Python"]
    assert legacy.verified_matched_skills == []
    assert legacy.evidence_gap_skills == []
    assert legacy.skill_evidence_maturity == {}
