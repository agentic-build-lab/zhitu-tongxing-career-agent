from __future__ import annotations

from desktop_reply_agent.career_models import CandidateProfile, CareerScoringSettings
from desktop_reply_agent.career_strategy import (
    effective_scoring_settings,
    recommend_strategy,
)


def test_sparse_profile_recommends_conversion_first() -> None:
    recommendation = recommend_strategy(CandidateProfile(skills=["Python"]))

    assert recommendation.recommended_mode == "conversion_first"
    assert recommendation.weights["fit"] == 50
    assert recommendation.weights["competition"] == 20


def test_strong_evidence_profile_recommends_brand_growth() -> None:
    profile = CandidateProfile(
        education="硕士",
        target_roles=["AI工程师"],
        skills=["Python", "PyTorch", "C++", "ROS", "机器学习", "深度学习"],
        projects="具身智能项目：负责数据、训练、评测和部署闭环。" * 8,
        work_experience="机器人公司算法实习：负责模型优化、实验设计和真机验证。" * 5,
        certificates="竞赛获奖",
        links="https://github.com/example",
        capability_summary="具备机器人、AI模型与工程部署的完整项目证据。",
    )

    recommendation = recommend_strategy(profile)

    assert recommendation.evidence_strength >= 72
    assert recommendation.recommended_mode == "brand_growth"
    settings = effective_scoring_settings(
        profile,
        CareerScoringSettings(strategy_mode="auto"),
    )
    assert settings.company_weight == 25
    assert settings.long_term_weight == 20
