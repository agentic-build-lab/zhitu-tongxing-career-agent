from __future__ import annotations

from desktop_reply_agent.candidate_application_policy import (
    evaluate_candidate_application_policy,
    part_time_lane,
    part_time_outreach_blocker,
)
from desktop_reply_agent.career_models import CandidateProfile, JobOpportunity


def _opportunity(**overrides) -> JobOpportunity:
    values = {
        "opportunity_id": "job_policy",
        "company_name": "示例公司",
        "job_title": "远程内容兼职",
        "employment_type": "兼职",
        "salary_text": "12-15K",
        "jd_text": "长期兼职，支持远程办公，使用电脑完成全部交付。",
        "listing_status": "active_public",
        "data_quality_state": "qualified",
    }
    values.update(overrides)
    return JobOpportunity(**values)


def test_closed_listing_is_blocked_before_lane_rules() -> None:
    decision = evaluate_candidate_application_policy(
        _opportunity(listing_status="closed"),
        CandidateProfile(salary_min_k=10),
    )

    assert decision.allowed is False
    assert "公开在招" in decision.reason


def test_every_part_time_lane_requires_explicit_remote_work() -> None:
    decision = evaluate_candidate_application_policy(
        _opportunity(
            job_title="内容兼职",
            jd_text="长期兼职，需要到公司坐班。",
        ),
        CandidateProfile(salary_min_k=10),
    )

    assert decision.allowed is False
    assert decision.remote_required is True
    assert "明确标注远程" in decision.reason


def test_remote_in_part_time_title_is_explicit_but_negative_wording_wins() -> None:
    accepted = evaluate_candidate_application_policy(
        _opportunity(
            job_title="远程兼职后端开发工程师",
            jd_text="长期合作，线上交付。",
        ),
        CandidateProfile(salary_min_k=10),
    )
    rejected = evaluate_candidate_application_policy(
        _opportunity(
            job_title="远程兼职后端开发工程师",
            jd_text="长期合作，当前不支持远程，必须到岗。",
        ),
        CandidateProfile(salary_min_k=10),
    )
    onsite_conflict = evaluate_candidate_application_policy(
        _opportunity(
            job_title="远程兼职后端开发工程师",
            jd_text="长期合作，每周需要到岗一天。",
        ),
        CandidateProfile(salary_min_k=10),
    )

    assert accepted.allowed is True
    assert rejected.allowed is False
    assert "明确标注远程" in rejected.reason
    assert onsite_conflict.allowed is False


def test_long_term_part_time_has_no_salary_floor() -> None:
    decision = evaluate_candidate_application_policy(
        _opportunity(salary_text="面议"),
        CandidateProfile(salary_min_k=0),
    )

    assert decision.lane == "long_term_part_time"
    assert decision.allowed is True
    assert decision.salary_floor_required is False
    assert "薪资和人工履约形式均不设限制" in decision.reason


def test_long_term_part_time_ignores_any_general_salary_floor() -> None:
    decision = evaluate_candidate_application_policy(
        _opportunity(salary_text="8-9K"),
        CandidateProfile(salary_min_k=30),
    )

    assert decision.allowed is True


def test_short_settlement_remote_task_has_no_salary_floor() -> None:
    opportunity = _opportunity(
        job_title="远程数据处理日结兼职",
        salary_text="面议",
        jd_text="远程办公，任务日结。",
    )
    decision = evaluate_candidate_application_policy(
        opportunity,
        CandidateProfile(salary_min_k=0),
    )

    assert decision.lane == "short_settlement_part_time"
    assert decision.allowed is True
    assert decision.salary_floor_required is False


def test_remote_human_service_is_allowed() -> None:
    teacher = evaluate_candidate_application_policy(
        _opportunity(
            job_title="远程保研规划老师兼职",
            jd_text="长期兼职，远程办公，负责与学生实时沟通。",
        ),
        CandidateProfile(),
    )
    oral_translation = evaluate_candidate_application_policy(
        _opportunity(
            job_title="远程日语口语翻译兼职",
            jd_text="远程办公，负责线上会议口语翻译。",
        ),
        CandidateProfile(),
    )

    assert teacher.allowed is True
    assert oral_translation.allowed is True


def test_unclassified_remote_part_time_is_allowed() -> None:
    decision = evaluate_candidate_application_policy(
        _opportunity(
            job_title="远程兼职人员",
            jd_text="长期兼职，支持远程，具体工作面议。",
        ),
        CandidateProfile(),
    )

    assert decision.allowed is True


def test_home_marker_in_title_counts_as_explicit_remote_work() -> None:
    decision = evaluate_candidate_application_policy(
        _opportunity(
            job_title="居家日语笔译兼职",
            jd_text="长期兼职，负责文档笔译与术语表整理。",
        ),
        CandidateProfile(),
    )

    assert decision.allowed is True


def test_long_term_wording_wins_over_daily_settlement_wording() -> None:
    opportunity = _opportunity(jd_text="长期兼职，远程办公，每日结算。")

    assert part_time_lane(opportunity) == "long_term_part_time"


def test_part_time_requires_full_four_paragraph_company_specific_outreach() -> None:
    opportunity = _opportunity()
    short_package = {
        "messageStyle": {"portfolioStyleExplicitlyRequested": False},
        "messages": {"recruiterFirstOutreach": "您好，请看一下我的简历。"},
    }
    full_message = "\n\n".join(("您好，我" + "做过相关项目。" * 15,) * 4)
    full_package = {
        "messageStyle": {"portfolioStyleExplicitlyRequested": True},
        "messages": {"recruiterFirstOutreach": full_message},
    }

    assert "完整四段式" in part_time_outreach_blocker(
        opportunity,
        short_package,
    )
    assert part_time_outreach_blocker(opportunity, full_package) == ""
