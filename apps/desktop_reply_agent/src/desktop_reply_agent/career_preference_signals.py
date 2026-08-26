from __future__ import annotations

from dataclasses import asdict, dataclass
import re

from .career_models import CandidateProfile, JobOpportunity


VERTICAL_AI_TRANSFORMATION = "传统行业AI智能体落地"
ENTERPRISE_DIGITAL_TRANSFORMATION = "企业数字化转型"
AI_SOLUTION_DELIVERY = "AI解决方案与交付"


AI_TERMS = (
    "ai",
    "人工智能",
    "智能体",
    "agent",
    "大模型",
    "llm",
    "rag",
    "知识库",
    "机器学习",
)
TRANSFORMATION_TERMS = (
    "数字化转型",
    "智能化转型",
    "业务智能化",
    "流程智能化",
    "智能化升级",
    "ai转型",
    "ai落地",
    "场景落地",
)
DELIVERY_TERMS = (
    "解决方案",
    "项目交付",
    "客户交付",
    "实施交付",
    "售前",
    "业务调研",
    "需求分析",
    "流程改造",
    "系统集成",
    "应用开发",
)
VERTICAL_INDUSTRY_TERMS = (
    "餐饮",
    "连锁",
    "零售",
    "电商",
    "制造",
    "工业",
    "工厂",
    "物流",
    "供应链",
    "仓储",
    "医疗",
    "医药",
    "健康",
    "酒店",
    "文旅",
    "旅游",
    "物业",
    "地产",
    "教育",
    "能源",
    "电力",
    "农业",
    "汽车",
    "金融",
    "保险",
)

SCENARIO_ALIASES = {
    VERTICAL_AI_TRANSFORMATION: (
        "传统行业ai",
        "传统行业智能体",
        "垂直行业ai",
        "垂直行业智能体",
        "行业智能体",
    ),
    ENTERPRISE_DIGITAL_TRANSFORMATION: (
        "企业数字化",
        "企业智能化",
        "数字化转型",
        "智能化转型",
    ),
    AI_SOLUTION_DELIVERY: (
        "ai解决方案",
        "智能体解决方案",
        "ai交付",
        "智能体交付",
    ),
}

INDUSTRY_CONNECTOR_PATTERN = re.compile(r"(?:以及|及|与|和)|[、,，/|;；]+")


@dataclass(frozen=True, slots=True)
class SalaryPreferenceMatch:
    score: int
    state: str
    label: str
    salary_low_k: float | None = None
    salary_high_k: float | None = None
    salary_months_low: float | None = None
    salary_months_high: float | None = None
    annual_cash_low_wan: float | None = None
    annual_cash_high_wan: float | None = None
    annualization_basis: str = ""

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class SalaryCashRange:
    """Normalized public salary range without inventing undisclosed benefits."""

    monthly_low_k: float
    monthly_high_k: float
    salary_months_low: float
    salary_months_high: float
    annual_cash_low_wan: float
    annual_cash_high_wan: float
    annualization_basis: str

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class WorkScenarioMatch:
    score: int
    state: str
    label: str
    matched_scenarios: tuple[str, ...] = ()
    highlights: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


def matched_industry_preferences(
    configured_industries: list[str],
    *opportunity_texts: str,
) -> tuple[str, ...]:
    """Match both human-friendly compound labels and their meaningful parts."""

    haystack = re.sub(
        r"\s+",
        "",
        " ".join(opportunity_texts).casefold(),
    )
    matched: list[str] = []
    for raw_value in configured_industries:
        value = raw_value.strip()
        normalized = re.sub(r"\s+", "", value.casefold())
        if not normalized:
            continue
        parts = [
            part
            for part in INDUSTRY_CONNECTOR_PATTERN.split(normalized)
            if len(part) >= 2
        ]
        if normalized in haystack or any(part in haystack for part in parts):
            matched.append(value)
    return tuple(dict.fromkeys(matched))


def _salary_number(value: float) -> str:
    return f"{value:.2f}".rstrip("0").rstrip(".")


def _salary_months(text: str) -> tuple[float, float] | None:
    match = re.search(
        r"(?:[·x×*])?(\d+(?:\.\d+)?)"
        r"(?:[-~—–至](\d+(?:\.\d+)?))?薪",
        text,
    )
    if match is None:
        return None
    low = float(match.group(1))
    high = float(match.group(2) or match.group(1))
    if not 1 <= low <= high <= 36:
        return None
    return low, high


def _annual_salary_wan(text: str) -> tuple[float, float] | None:
    number = r"(\d+(?:\.\d+)?)"
    separator = r"[-~—–至]"
    unit = r"万(?:元)?"
    annual_patterns = (
        rf"(?:年薪|年收入|年度薪资|年包)[:：]?{number}(?:{unit})?"
        rf"{separator}{number}{unit}",
        rf"(?:年薪|年收入|年度薪资|年包)[:：]?{number}{unit}",
        rf"{number}(?:{unit})?{separator}{number}{unit}(?:/年|每年)",
        rf"{number}{unit}(?:/年|每年)",
    )
    for pattern in annual_patterns:
        match = re.search(pattern, text)
        if match is None:
            continue
        low = float(match.group(1))
        high_value = (
            match.group(2)
            if match.lastindex is not None and match.lastindex >= 2
            else ""
        )
        high = float(high_value or match.group(1))
        if 0 < low <= high:
            return low, high
    return None


def _monthly_salary_k(
    text: str,
) -> tuple[re.Match[str], float] | None:
    number = r"(\d+(?:\.\d+)?)"
    separator = r"[-~—–至]"
    range_k = re.search(
        rf"{number}k?{separator}{number}k",
        text,
    )
    if range_k is not None:
        return range_k, 1.0
    single_k = re.search(rf"{number}k(?![a-z])", text)
    if single_k is not None:
        return single_k, 1.0

    # Annual wording that failed the strict annual parser must never fall
    # through into the monthly "万" parser.
    if re.search(r"(?:年薪|年收入|年度薪资|年包|/年|每年)", text):
        return None

    unit = r"万(?:元)?"
    range_wan = re.search(
        rf"{number}(?:{unit})?{separator}{number}{unit}"
        r"(?!/(?:年|天|日|周))",
        text,
    )
    if range_wan is not None:
        return range_wan, 10.0
    single_wan = re.search(
        rf"{number}{unit}(?!/(?:年|天|日|周))",
        text,
    )
    if single_wan is not None:
        return single_wan, 10.0
    return None


def salary_cash_range(salary_text: str) -> SalaryCashRange | None:
    """Parse monthly pay, stated salary months and calculable annual base cash.

    ``annual_cash_*`` only covers amounts derivable from the public salary
    string.  It deliberately excludes undisclosed bonus, allowance and equity.
    """

    text = re.sub(r"\s+", "", salary_text.casefold())
    annual = _annual_salary_wan(text)
    if annual is not None:
        annual_low, annual_high = annual
        return SalaryCashRange(
            monthly_low_k=annual_low * 10 / 12,
            monthly_high_k=annual_high * 10 / 12,
            salary_months_low=12,
            salary_months_high=12,
            annual_cash_low_wan=annual_low,
            annual_cash_high_wan=annual_high,
            annualization_basis="listed_annual",
        )

    monthly = _monthly_salary_k(text)
    if monthly is None:
        return None
    monthly_match, multiplier = monthly

    monthly_low = float(monthly_match.group(1)) * multiplier
    monthly_high_value = (
        monthly_match.group(2)
        if monthly_match.lastindex is not None and monthly_match.lastindex >= 2
        else ""
    )
    monthly_high = float(monthly_high_value or monthly_match.group(1)) * multiplier
    months = _salary_months(text[monthly_match.end() :])
    months_low, months_high = months or (12.0, 12.0)
    return SalaryCashRange(
        monthly_low_k=monthly_low,
        monthly_high_k=monthly_high,
        salary_months_low=months_low,
        salary_months_high=months_high,
        annual_cash_low_wan=monthly_low * months_low / 10,
        annual_cash_high_wan=monthly_high * months_high / 10,
        annualization_basis=(
            "listed_salary_months" if months is not None else "assumed_12_months"
        ),
    )


def salary_monthly_k(salary_text: str) -> tuple[float, float] | None:
    parsed = salary_cash_range(salary_text)
    if parsed is None:
        return None
    return parsed.monthly_low_k, parsed.monthly_high_k


def salary_annual_cash_label(parsed: SalaryCashRange) -> str:
    low = _salary_number(parsed.annual_cash_low_wan)
    high = _salary_number(parsed.annual_cash_high_wan)
    if parsed.annualization_basis == "listed_annual":
        return f"招聘页标示年薪{low}-{high}万"
    if parsed.annualization_basis == "listed_salary_months":
        months_low = _salary_number(parsed.salary_months_low)
        months_high = _salary_number(parsed.salary_months_high)
        months = (
            months_low
            if months_low == months_high
            else f"{months_low}-{months_high}"
        )
        return f"按{months}薪折算年基础现金{low}-{high}万"
    return f"按12薪估算年基础现金{low}-{high}万（奖金未知）"


def salary_preference_match(
    profile: CandidateProfile,
    salary_text: str,
    *,
    unknown_score: int = 50,
) -> SalaryPreferenceMatch:
    parsed = salary_cash_range(salary_text)
    if parsed is None:
        return SalaryPreferenceMatch(
            score=max(0, min(100, unknown_score)),
            state="unknown",
            label="薪资未知，等待核实",
        )

    low, high = parsed.monthly_low_k, parsed.monthly_high_k
    floor = profile.salary_min_k
    target_min = profile.salary_target_min_k or profile.salary_min_k
    target_max = profile.salary_target_max_k or profile.salary_max_k
    annual_target_min = target_min * 12 / 10 if target_min else 0
    annual_target_max = target_max * 12 / 10 if target_max else 0
    annual_label = salary_annual_cash_label(parsed)
    fields = {
        "salary_low_k": low,
        "salary_high_k": high,
        "salary_months_low": parsed.salary_months_low,
        "salary_months_high": parsed.salary_months_high,
        "annual_cash_low_wan": parsed.annual_cash_low_wan,
        "annual_cash_high_wan": parsed.annual_cash_high_wan,
        "annualization_basis": parsed.annualization_basis,
    }

    if not any((floor, target_min, target_max)):
        return SalaryPreferenceMatch(
            score=min(100, 55 + int(high)),
            state="not_configured",
            label=f"{annual_label}；尚未配置薪资目标",
            **fields,
        )
    if floor and high < floor:
        return SalaryPreferenceMatch(
            score=15,
            state="below_floor",
            label=f"最高月薪低于{floor}K可接受下限；{annual_label}",
            **fields,
        )
    consideration = f"月薪区间达到{floor}K可接受门槛" if floor else "薪资可考虑"
    if annual_target_min and parsed.annual_cash_high_wan < annual_target_min:
        return SalaryPreferenceMatch(
            score=55,
            state="below_target",
            label=(
                f"{consideration}；{annual_label}，未覆盖"
                f"{_salary_number(annual_target_min)}万核心年收入下限"
            ),
            **fields,
        )
    if annual_target_max and parsed.annual_cash_low_wan > annual_target_max:
        target_label = (
            f"{_salary_number(annual_target_min)}-"
            f"{_salary_number(annual_target_max)}万"
            if annual_target_min
            else f"{_salary_number(annual_target_max)}万参考上限"
        )
        return SalaryPreferenceMatch(
            score=100,
            state="above_target",
            label=(
                f"{consideration}；{annual_label}，整体高于"
                f"{target_label}"
                + ("核心年收入" if annual_target_min else "")
            ),
            **fields,
        )
    if annual_target_min and parsed.annual_cash_low_wan >= annual_target_min:
        target_label = (
            f"{_salary_number(annual_target_min)}-"
            f"{_salary_number(annual_target_max)}万"
            if annual_target_max
            else f"{_salary_number(annual_target_min)}万以上"
        )
        return SalaryPreferenceMatch(
            score=100,
            state="core_target",
            label=(
                f"{consideration}；{annual_label}，达到"
                f"{target_label}核心年收入"
            ),
            **fields,
        )
    if annual_target_max and not annual_target_min:
        return SalaryPreferenceMatch(
            score=100,
            state="core_target",
            label=(
                f"{consideration}；{annual_label}，处于"
                f"{_salary_number(annual_target_max)}万参考上限以内"
            ),
            **fields,
        )
    return SalaryPreferenceMatch(
        score=88,
        state="overlaps_target",
        label=(
            f"{consideration}；{annual_label}，覆盖"
            f"{_salary_number(annual_target_min)}万核心年收入下限"
        ),
        **fields,
    )


def work_scenario_match(
    profile: CandidateProfile,
    opportunity: JobOpportunity,
) -> WorkScenarioMatch:
    configured = tuple(profile.preferred_work_scenarios)
    if not configured:
        return WorkScenarioMatch(
            score=0,
            state="not_configured",
            label="尚未配置优先工作场景",
        )

    text = " ".join(
        (
            opportunity.company_name,
            opportunity.job_title,
            opportunity.jd_text,
            opportunity.role_responsibilities,
            opportunity.industry_outlook,
            opportunity.company_notes,
        )
    ).casefold()
    has_ai = _contains_any(text, AI_TERMS)
    has_transformation = _contains_any(text, TRANSFORMATION_TERMS)
    has_delivery = _contains_any(text, DELIVERY_TERMS)
    has_vertical = _contains_any(text, VERTICAL_INDUSTRY_TERMS)
    scores: list[tuple[int, str]] = []

    for configured_value in configured:
        scenario = _canonical_scenario(configured_value)
        if scenario == VERTICAL_AI_TRANSFORMATION:
            score = (
                100
                if has_ai and has_vertical and (has_transformation or has_delivery)
                else 88
                if has_ai and has_vertical
                else 72
                if has_vertical and has_transformation
                else 58
                if has_ai and has_transformation
                else 0
            )
        elif scenario == ENTERPRISE_DIGITAL_TRANSFORMATION:
            score = (
                92
                if has_transformation and (has_vertical or has_delivery)
                else 72
                if has_transformation
                else 0
            )
        elif scenario == AI_SOLUTION_DELIVERY:
            score = 92 if has_ai and has_delivery else 70 if has_delivery else 0
        else:
            score = 80 if configured_value.casefold() in text else 0
        if score:
            scores.append((score, configured_value))

    if not scores:
        if not opportunity.jd_text.strip() and not opportunity.industry_outlook.strip():
            return WorkScenarioMatch(
                score=0,
                state="unknown",
                label="岗位或行业资料不足，暂无法判断场景",
            )
        return WorkScenarioMatch(
            score=0,
            state="no_match",
            label="未命中优先场景，但不自动排除",
        )

    scores.sort(reverse=True)
    best_score = scores[0][0]
    matched = tuple(value for score, value in scores if score == best_score)
    highlights = tuple(
        label
        for matched_flag, label in (
            (has_vertical, "垂直行业"),
            (has_ai, "AI/智能体"),
            (has_transformation, "数字化转型"),
            (has_delivery, "解决方案/交付"),
        )
        if matched_flag
    )
    return WorkScenarioMatch(
        score=best_score,
        state="preferred",
        label=f"命中优先场景：{'、'.join(matched)}",
        matched_scenarios=matched,
        highlights=highlights,
    )


def _canonical_scenario(value: str) -> str:
    normalized = value.casefold().replace(" ", "")
    for canonical, aliases in SCENARIO_ALIASES.items():
        if normalized == canonical.casefold().replace(" ", ""):
            return canonical
        if any(alias in normalized for alias in aliases):
            return canonical
    return value.strip()


def _contains_any(text: str, terms: tuple[str, ...]) -> bool:
    return any(term.casefold() in text for term in terms)
