from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Any, Iterable

from .career_models import JobOpportunity, JobRequirement
from .career_preference_signals import salary_cash_range


_MONEY_NUMBER = r"(\d+(?:\.\d+)?)"
_MONEY_RANGE_SEPARATOR = r"[-~—–至到]"
_GUARANTEED_TERMS = ("固定", "保底", "保证", "guaranteed", "fixed")


@dataclass(frozen=True, slots=True)
class CompensationSource:
    source_id: str
    origin: str
    reference: str
    excerpt: str

    def to_dict(self) -> dict[str, str]:
        return {
            "sourceId": self.source_id,
            "origin": self.origin,
            "reference": self.reference,
            "excerpt": self.excerpt,
        }


def _source_for_requirement(requirement: JobRequirement) -> CompensationSource:
    origin = {
        "jd": "jd",
        "hr_chat": "hr",
        "manual": "user",
    }.get(requirement.source_kind, "research")
    is_jd = requirement.source_kind == "jd"
    return CompensationSource(
        source_id=(
            f"opportunity:{requirement.opportunity_id}:jd"
            if is_jd
            else f"requirement:{requirement.requirement_id}"
        ),
        origin=origin,
        reference=(
            "opportunity.jdText"
            if is_jd
            else f"jobRequirement:{requirement.requirement_id}"
        ),
        excerpt=requirement.requirement_text.strip()[:500],
    )


def _money_wan_range(text: str, *, keyword_pattern: str) -> tuple[float, float] | None:
    """Return an explicitly stated cash range in ten-thousand CNY units."""

    unit = r"(?:万|萬元|万元|w)"
    range_pattern = re.compile(
        rf"(?:{keyword_pattern})[^\d]{{0,18}}{_MONEY_NUMBER}(?:{unit})?"
        rf"(?:{_MONEY_RANGE_SEPARATOR}{_MONEY_NUMBER})?{unit}",
        re.IGNORECASE,
    )
    match = range_pattern.search(text)
    if match is None:
        return None
    low = float(match.group(1))
    high = float(match.group(2) or match.group(1))
    if not 0 < low <= high <= 1_000:
        return None
    return low, high


def _monthly_allowance_wan_range(text: str) -> tuple[float, float] | None:
    keywords = r"(?:补贴|补助|津贴|allowance|subsidy)"
    number = _MONEY_NUMBER
    separator = _MONEY_RANGE_SEPARATOR
    pattern = re.compile(
        rf"{keywords}[^\d]{{0,18}}{number}(?:{separator}{number})?"
        r"\s*(元|k|千|万)(?:\s*/?\s*(月|每月|年|每年))",
        re.IGNORECASE,
    )
    match = pattern.search(text)
    if match is None:
        return None
    low = float(match.group(1))
    high = float(match.group(2) or match.group(1))
    unit = match.group(3).casefold()
    period = match.group(4)
    multiplier = {"元": 0.0001, "k": 0.1, "千": 0.1, "万": 1.0}[unit]
    annual_multiplier = 12.0 if period in {"月", "每月"} else 1.0
    low_wan = low * multiplier * annual_multiplier
    high_wan = high * multiplier * annual_multiplier
    if not 0 < low_wan <= high_wan <= 1_000:
        return None
    return low_wan, high_wan


def _performance_months(text: str) -> tuple[float, float] | None:
    pattern = re.compile(
        rf"(?:绩效(?:奖金|奖)?|年终奖|bonus)[^\d]{{0,18}}{_MONEY_NUMBER}"
        rf"(?:{_MONEY_RANGE_SEPARATOR}{_MONEY_NUMBER})?\s*(?:个?月|months?)",
        re.IGNORECASE,
    )
    match = pattern.search(text)
    if match is None:
        return None
    low = float(match.group(1))
    high = float(match.group(2) or match.group(1))
    if not 0 <= low <= high <= 24:
        return None
    return low, high


def _component(
    *,
    code: str,
    label: str,
    state: str,
    source: CompensationSource,
    low_wan: float | None = None,
    high_wan: float | None = None,
    included_in_total: bool,
    calculation: str,
) -> dict[str, Any]:
    return {
        "code": code,
        "label": label,
        "state": state,
        "annualCashRangeWan": (
            {"low": round(low_wan, 4), "high": round(high_wan, 4)}
            if low_wan is not None and high_wan is not None
            else None
        ),
        "includedInEstimatedTotal": included_in_total,
        "calculation": calculation,
        "source": source.to_dict(),
    }


def _deduplicate_components(values: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    # Requirement extraction can repeat a fact already present in the saved JD.
    # De-duplicate on the conservative economic fact, not a generated row id;
    # the same sourced 2-wan signing bonus must never be added twice.
    unique: dict[tuple[str, str, str, str], dict[str, Any]] = {}
    for item in values:
        cash_range = item.get("annualCashRangeWan")
        range_key = (
            f"{cash_range.get('low')}:{cash_range.get('high')}"
            if isinstance(cash_range, dict)
            else "unquantified"
        )
        key = (
            str(item["code"]),
            range_key,
            str(item.get("calculation", "")),
            str(item.get("state", "")),
        )
        unique.setdefault(key, item)
    return list(unique.values())


def build_opportunity_compensation(
    opportunity: JobOpportunity,
    requirements: Iterable[JobRequirement] = (),
) -> dict[str, Any]:
    """Build a conservative, sourced compensation projection.

    Fixed annual cash is deliberately separated from estimated total annual
    income.  Performance pay, equity and benefits are never silently converted
    into guaranteed cash.  Only explicit JD/HR/user amounts enter the estimate.
    """

    salary_source = CompensationSource(
        source_id=f"opportunity:{opportunity.opportunity_id}:salary_text",
        origin="jd",
        reference="opportunity.salaryText",
        excerpt=opportunity.salary_text.strip()[:500],
    )
    parsed = salary_cash_range(opportunity.salary_text)
    monthly_low = parsed.monthly_low_k if parsed is not None else None
    monthly_high = parsed.monthly_high_k if parsed is not None else None
    months_low = parsed.salary_months_low if parsed is not None else None
    months_high = parsed.salary_months_high if parsed is not None else None

    listed_annual = bool(parsed and parsed.annualization_basis == "listed_annual")
    explicit_months = bool(
        parsed and parsed.annualization_basis == "listed_salary_months"
    )
    salary_text_folded = opportunity.salary_text.casefold()
    guaranteed_months = explicit_months and any(
        term in salary_text_folded for term in _GUARANTEED_TERMS
    )

    if parsed is None:
        fixed_low = fixed_high = None
        fixed_state = "unknown"
        fixed_basis = "salary_not_quantified"
        total_low = total_high = None
        total_state = "unknown"
    elif listed_annual:
        total_low = parsed.annual_cash_low_wan
        total_high = parsed.annual_cash_high_wan
        total_state = "sourced_range"
        if any(term in salary_text_folded for term in _GUARANTEED_TERMS):
            fixed_low, fixed_high = total_low, total_high
            fixed_state = "sourced_range"
            fixed_basis = "listed_guaranteed_annual"
        else:
            fixed_low = fixed_high = None
            fixed_state = "unknown"
            fixed_basis = "listed_annual_not_confirmed_fixed"
    else:
        assert monthly_low is not None and monthly_high is not None
        fixed_months_low = months_low if guaranteed_months else 12.0
        fixed_months_high = months_high if guaranteed_months else 12.0
        fixed_low = monthly_low * float(fixed_months_low) / 10
        fixed_high = monthly_high * float(fixed_months_high) / 10
        fixed_state = "sourced_range" if guaranteed_months else "estimated_from_monthly"
        fixed_basis = (
            "listed_guaranteed_salary_months"
            if guaranteed_months
            else "monthly_salary_times_12"
        )
        total_low = monthly_low * float(months_low or 12) / 10
        total_high = monthly_high * float(months_high or 12) / 10
        total_state = "sourced_range" if explicit_months else "estimated_from_monthly"

    source_texts: list[tuple[str, CompensationSource]] = []
    if opportunity.jd_text.strip():
        source_texts.append(
            (
                opportunity.jd_text,
                CompensationSource(
                    source_id=f"opportunity:{opportunity.opportunity_id}:jd",
                    origin="jd",
                    reference="opportunity.jdText",
                    excerpt=opportunity.jd_text.strip()[:500],
                ),
            )
        )
    for requirement in requirements:
        if requirement.source_kind == "model":
            continue
        source = _source_for_requirement(requirement)
        if source.origin not in {"jd", "hr", "user"}:
            continue
        source_texts.append((requirement.requirement_text, source))

    components: list[dict[str, Any]] = []
    for text, source in source_texts:
        signing = _money_wan_range(
            text,
            keyword_pattern=r"(?:签字费|签约奖|入职奖金|sign[- ]?on bonus)",
        )
        if signing is not None:
            components.append(
                _component(
                    code="signing_bonus",
                    label="签约/入职现金",
                    state="sourced_range",
                    source=source,
                    low_wan=signing[0],
                    high_wan=signing[1],
                    included_in_total=True,
                    calculation="explicit_cash_amount",
                )
            )

        deterministic_bonus = _money_wan_range(
            text,
            keyword_pattern=r"(?:(?:固定|保底|保证)(?:年终)?奖(?:金)?|guaranteed bonus)",
        )
        if deterministic_bonus is not None:
            components.append(
                _component(
                    code="deterministic_bonus",
                    label="固定现金奖金",
                    state="sourced_range",
                    source=source,
                    low_wan=deterministic_bonus[0],
                    high_wan=deterministic_bonus[1],
                    included_in_total=True,
                    calculation="explicit_guaranteed_cash_amount",
                )
            )

        allowance = _monthly_allowance_wan_range(text)
        if allowance is not None:
            components.append(
                _component(
                    code="cash_allowance",
                    label="现金补贴",
                    state="sourced_range",
                    source=source,
                    low_wan=allowance[0],
                    high_wan=allowance[1],
                    included_in_total=True,
                    calculation="explicit_amount_annualized_by_stated_period",
                )
            )

        performance = _performance_months(text)
        performance_cash = (
            None
            if deterministic_bonus is not None
            else _money_wan_range(
                text,
                keyword_pattern=r"(?:绩效(?:奖金|奖)?|年终奖|performance bonus)",
            )
        )
        if performance_cash is not None:
            components.append(
                _component(
                    code="performance_bonus_range",
                    label="绩效奖金范围",
                    state="variable_sourced_range",
                    source=source,
                    low_wan=performance_cash[0],
                    high_wan=performance_cash[1],
                    included_in_total=True,
                    calculation="explicit_variable_cash_range",
                )
            )
        elif performance is not None and monthly_low is not None and monthly_high is not None:
            components.append(
                _component(
                    code="performance_bonus_range",
                    label="绩效奖金范围",
                    state="variable_sourced_range",
                    source=source,
                    low_wan=monthly_low * performance[0] / 10,
                    high_wan=monthly_high * performance[1] / 10,
                    included_in_total=True,
                    calculation=(
                        f"monthly_salary_times_{performance[0]:g}_to_{performance[1]:g}_months"
                    ),
                )
            )
        elif deterministic_bonus is None and re.search(
            r"绩效(?:奖金|奖)?|年终奖|bonus",
            text,
            re.IGNORECASE,
        ):
            components.append(
                _component(
                    code="performance_bonus",
                    label="绩效/年终奖金",
                    state="disclosed_unquantified",
                    source=source,
                    included_in_total=False,
                    calculation="amount_or_period_not_quantified",
                )
            )

        if re.search(r"股权|期权|股票|equity|stock options?", text, re.IGNORECASE):
            components.append(
                _component(
                    code="equity",
                    label="股权/期权",
                    state="disclosed_unvalued",
                    source=source,
                    included_in_total=False,
                    calculation="no_confirmed_cash_valuation",
                )
            )
        if re.search(
            r"五险一金|商业保险|餐补|免费餐|体检|团建|带薪年假|福利|benefits?",
            text,
            re.IGNORECASE,
        ):
            components.append(
                _component(
                    code="non_cash_benefits",
                    label="非现金福利",
                    state="disclosed_unvalued",
                    source=source,
                    included_in_total=False,
                    calculation="non_cash_not_monetized",
                )
            )

    components = _deduplicate_components(components)
    included = [item for item in components if item["includedInEstimatedTotal"]]
    if total_low is not None and total_high is not None:
        total_low += sum(
            float(item["annualCashRangeWan"]["low"]) for item in included
        )
        total_high += sum(
            float(item["annualCashRangeWan"]["high"]) for item in included
        )
        if included:
            total_state = "partial_estimate"

    sources = [salary_source.to_dict()] if salary_source.excerpt else []
    seen_sources = {item["sourceId"] for item in sources}
    for component in components:
        source = component["source"]
        if source["sourceId"] not in seen_sources:
            seen_sources.add(source["sourceId"])
            sources.append(source)

    return {
        "contractVersion": "1.0",
        "currency": "CNY",
        "displayUnit": "wan_per_year",
        "monthlySalary": {
            "state": "sourced_range" if parsed is not None else "unknown",
            "lowK": monthly_low,
            "highK": monthly_high,
            "source": salary_source.to_dict() if salary_source.excerpt else None,
        },
        "salaryMonths": {
            "state": (
                "listed"
                if explicit_months
                else "not_applicable"
                if listed_annual
                else "assumed_12"
                if parsed is not None
                else "unknown"
            ),
            "low": months_low,
            "high": months_high,
            "guaranteed": bool(guaranteed_months),
            "source": salary_source.to_dict() if salary_source.excerpt else None,
        },
        "fixedAnnualCash": {
            "state": fixed_state,
            "lowWan": round(fixed_low, 4) if fixed_low is not None else None,
            "highWan": round(fixed_high, 4) if fixed_high is not None else None,
            "basis": fixed_basis,
        },
        "estimatedTotalAnnualIncome": {
            "state": total_state,
            "lowWan": round(total_low, 4) if total_low is not None else None,
            "highWan": round(total_high, 4) if total_high is not None else None,
            "includedComponentCodes": [item["code"] for item in included],
            "notGuaranteed": True,
        },
        "components": components,
        "excludedUnknownComponentCodes": [
            item["code"]
            for item in components
            if not item["includedInEstimatedTotal"]
        ],
        "sources": sources,
        "policy": {
            "fixedAndEstimatedSeparated": True,
            "onlySourcedJdHrUserCashEntersEstimate": True,
            "unknownPerformanceEquityAndBenefitsExcluded": True,
        },
    }
