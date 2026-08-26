from __future__ import annotations

from dataclasses import asdict, dataclass, replace

from .career_models import CandidateProfile, CareerScoringSettings


STRATEGY_LABELS = {
    "manual": "手动权重",
    "auto": "根据画像自动选择",
    "brand_growth": "大厂与成长优先",
    "balanced": "均衡策略",
    "conversion_first": "Offer转化优先",
}
STRATEGY_MODE_BY_LABEL = {label: mode for mode, label in STRATEGY_LABELS.items()}

STRATEGY_WEIGHTS = {
    "brand_growth": (30, 15, 25, 10, 20),
    "balanced": (40, 20, 20, 10, 10),
    "conversion_first": (50, 10, 10, 20, 10),
}


@dataclass(frozen=True, slots=True)
class CareerStrategyRecommendation:
    evidence_strength: int
    evidence_level: str
    recommended_mode: str
    explanation: str
    strengths: tuple[str, ...]
    missing_evidence: tuple[str, ...]
    weights: dict[str, int]

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


def profile_evidence_strength(profile: CandidateProfile) -> tuple[int, list[str], list[str]]:
    score = 0
    strengths: list[str] = []
    missing: list[str] = []
    education = profile.education.casefold()
    if "博士" in education:
        score += 22
        strengths.append("博士学历证据")
    elif "硕士" in education:
        score += 18
        strengths.append("硕士学历证据")
    elif "本科" in education:
        score += 12
        strengths.append("本科学历证据")
    else:
        missing.append("学历")
    skill_points = min(18, len(profile.skills) * 3)
    score += skill_points
    if skill_points:
        strengths.append(f"{len(profile.skills)}项已确认技能")
    else:
        missing.append("技能")
    if len(profile.projects.strip()) >= 120:
        score += 20
        strengths.append("较完整项目证据")
    elif profile.projects.strip():
        score += 10
        strengths.append("已有项目记录")
    else:
        missing.append("项目经历")
    if len(profile.work_experience.strip()) >= 80:
        score += 18
        strengths.append("较完整工作/实习证据")
    elif profile.work_experience.strip():
        score += 9
        strengths.append("已有工作/实习记录")
    else:
        missing.append("工作/实习经历")
    if profile.certificates.strip() or profile.links.strip():
        score += 10
        strengths.append("证书或作品链接")
    else:
        missing.append("证书或作品链接")
    if profile.capability_summary.strip():
        score += 7
        strengths.append("已确认能力摘要")
    else:
        missing.append("能力摘要")
    if profile.target_roles:
        score += 5
    else:
        missing.append("目标岗位")
    return min(100, score), strengths, missing


def recommend_strategy(profile: CandidateProfile) -> CareerStrategyRecommendation:
    strength, strengths, missing = profile_evidence_strength(profile)
    if strength >= 72:
        mode = "brand_growth"
        level = "强"
        explanation = "可核验能力证据较完整，可以提高大厂、头部团队和长期成长权重，同时保留竞争难度约束。"
    elif strength >= 42:
        mode = "balanced"
        level = "中"
        explanation = "已有一定能力证据，适合同时兼顾匹配、薪资、公司质量和成长空间。"
    else:
        mode = "conversion_first"
        level = "待补充"
        explanation = "当前可核验能力证据偏少，应优先选择硬性门槛可达、技能匹配高的岗位，并继续补充项目和经历。"
    fit, salary, company, competition, long_term = STRATEGY_WEIGHTS[mode]
    return CareerStrategyRecommendation(
        evidence_strength=strength,
        evidence_level=level,
        recommended_mode=mode,
        explanation=explanation,
        strengths=tuple(strengths),
        missing_evidence=tuple(missing),
        weights={
            "fit": fit,
            "salary": salary,
            "company": company,
            "competition": competition,
            "longTerm": long_term,
        },
    )


def effective_scoring_settings(
    profile: CandidateProfile,
    settings: CareerScoringSettings,
) -> CareerScoringSettings:
    settings.validate()
    mode = settings.strategy_mode
    if mode == "manual":
        return settings
    if mode == "auto":
        mode = recommend_strategy(profile).recommended_mode
    fit, salary, company, competition, long_term = STRATEGY_WEIGHTS[mode]
    return replace(
        settings,
        strategy_mode=mode,
        fit_weight=fit,
        salary_weight=salary,
        company_weight=company,
        competition_weight=competition,
        long_term_weight=long_term,
    )
