from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Mapping

from .career_models import company_scope_key, stable_company_scope_key, utc_now_iso
from .career_store import CareerRepository
from .career_workflow import CORE_RESEARCH_CATEGORIES, CareerWorkflowService
from .assessment_freshness import assessment_freshness


COMPLETE_JOB_DETAIL_MINIMUM_LENGTH = 80
MAX_BACKFILL_QUEUE_LIMIT = 100

QUALITY_STATE_LABELS = {
    "qualified": "信息合格",
    "detail_pending": "详情待补",
    "lead": "线索",
    "stale": "已过期",
}

RESEARCH_CATEGORY_LABELS = {
    "company_stage": "公司阶段与融资",
    "industry_outlook": "行业与发展前景",
    "risk": "风险与负面信息",
}

UNKNOWN_SALARY_MARKERS = (
    "未知",
    "待定",
    "待议",
    "面议",
    "保密",
    "未披露",
    "暂未",
    "不详",
    "unknown",
    "negotiable",
    "not disclosed",
    "tbd",
)


@dataclass(frozen=True, slots=True)
class CoverageMetric:
    """A ratio that always keeps its auditable numerator and denominator."""

    numerator: int
    denominator: int

    def __post_init__(self) -> None:
        if self.numerator < 0 or self.denominator < 0:
            raise ValueError("覆盖率分子和分母不能为负数")
        if self.numerator > self.denominator:
            raise ValueError("覆盖率分子不能大于分母")

    @property
    def ratio(self) -> float:
        if self.denominator == 0:
            return 0.0
        return self.numerator / self.denominator

    @property
    def percentage(self) -> float:
        return round(self.ratio * 100, 1)


@dataclass(frozen=True, slots=True)
class DataBackfillItem:
    """Sanitized queue item; it intentionally carries no JD or candidate data."""

    opportunity_id: str
    missing_items: tuple[str, ...]
    priority_score: int
    human_review_required: bool = False


@dataclass(frozen=True, slots=True)
class CareerDataQualityDashboard:
    generated_at: str
    job_total: int
    quality_states: Mapping[str, CoverageMetric]
    complete_job_detail: CoverageMetric
    structured_requirements: CoverageMetric
    formal_assessments: CoverageMetric
    company_research_scope_count: int
    verified_company_research_categories: CoverageMetric
    fully_researched_company_scopes: CoverageMetric
    unknown_salary: CoverageMetric
    stable_company_identity: CoverageMetric
    stale_opportunities: CoverageMetric
    pending_eligibility_review_count: int
    core_research_categories: tuple[str, ...]
    priority_backfill_queue: tuple[DataBackfillItem, ...]


def _has_complete_job_detail(opportunity: object) -> bool:
    jd_text = str(getattr(opportunity, "jd_text", "")).strip()
    responsibilities = str(
        getattr(opportunity, "role_responsibilities", "")
    ).strip()
    return max(len(jd_text), len(responsibilities)) >= COMPLETE_JOB_DETAIL_MINIMUM_LENGTH


def _salary_is_unknown(salary_text: str) -> bool:
    normalized = " ".join(salary_text.casefold().split())
    if not normalized:
        return True
    if any(marker in normalized for marker in UNKNOWN_SALARY_MARKERS):
        return True
    # A textual label such as “有竞争力” is not a usable salary observation.
    return re.search(r"\d", normalized) is None


class CareerDataQualityService:
    """Build a conservative, side-effect-free view over the career database."""

    def __init__(self, repository: CareerRepository) -> None:
        self.repository = repository
        self.workflow = CareerWorkflowService(repository)

    def build_dashboard(self, *, backfill_limit: int = 20) -> CareerDataQualityDashboard:
        limit = min(max(int(backfill_limit), 0), MAX_BACKFILL_QUEUE_LIMIT)
        opportunities = self.repository.list_opportunities()
        total = len(opportunities)
        requirements_by_job: dict[str, list[object]] = {}
        assessments_by_job: dict[str, object | None] = {}
        assessment_current_by_job: dict[str, bool] = {}
        evidence_by_job: dict[str, list[object]] = {}
        verified_categories_by_job: dict[str, set[str]] = {}
        complete_detail_ids: set[str] = set()
        stable_identity_ids: set[str] = set()
        unknown_salary_ids: set[str] = set()
        eligibility_review_ids: set[str] = set()

        state_counts = {state: 0 for state in QUALITY_STATE_LABELS}
        for opportunity in opportunities:
            opportunity_id = opportunity.opportunity_id
            state_counts[opportunity.data_quality_state] = (
                state_counts.get(opportunity.data_quality_state, 0) + 1
            )
            if _has_complete_job_detail(opportunity):
                complete_detail_ids.add(opportunity_id)
            if stable_company_scope_key(opportunity):
                stable_identity_ids.add(opportunity_id)
            if _salary_is_unknown(opportunity.salary_text):
                unknown_salary_ids.add(opportunity_id)

            requirements_by_job[opportunity_id] = list(
                self.repository.list_job_requirements(opportunity_id)
            )
            assessment = self.repository.get_assessment(opportunity_id)
            assessments_by_job[opportunity_id] = assessment
            assessment_current_by_job[opportunity_id] = bool(
                assessment_freshness(self.repository, opportunity_id)["current"]
            )
            evidence = list(
                self.repository.list_research_evidence_context(opportunity_id)
            )
            evidence_by_job[opportunity_id] = evidence
            verified_categories_by_job[opportunity_id] = {
                item.category
                for item in evidence
                if item.category in CORE_RESEARCH_CATEGORIES
                and item.claim_type == "verified_fact"
                and item.confidence >= 60
            }
            if assessment is not None:
                plan = self.workflow.plan(opportunity_id)
                if plan["stage"] == "application_eligibility_review":
                    eligibility_review_ids.add(opportunity_id)

        research_categories_by_scope: dict[str, set[str]] = {}
        for opportunity in opportunities:
            stable_scope = stable_company_scope_key(opportunity)
            scope_key = company_scope_key(opportunity)
            scope_categories = {
                item.category
                for item in evidence_by_job[opportunity.opportunity_id]
                if item.category in CORE_RESEARCH_CATEGORIES
                and item.claim_type == "verified_fact"
                and item.confidence >= 60
                and (
                    (
                        bool(stable_scope)
                        and item.scope == "company"
                        and item.company_key == stable_scope
                    )
                    or (
                        not stable_scope
                        and item.scope == "job"
                        and item.opportunity_id == opportunity.opportunity_id
                    )
                )
            }
            research_categories_by_scope.setdefault(scope_key, set()).update(
                scope_categories
            )
        research_scope_count = len(research_categories_by_scope)
        research_slots = research_scope_count * len(CORE_RESEARCH_CATEGORIES)
        verified_research_slots = sum(
            len(categories) for categories in research_categories_by_scope.values()
        )
        fully_researched_scopes = sum(
            categories == CORE_RESEARCH_CATEGORIES
            for categories in research_categories_by_scope.values()
        )
        structured_count = sum(bool(items) for items in requirements_by_job.values())
        assessment_count = sum(
            assessment_current_by_job.values()
        )

        queue: list[DataBackfillItem] = []
        for opportunity in opportunities:
            opportunity_id = opportunity.opportunity_id
            gaps: list[tuple[int, str]] = []
            if opportunity.data_quality_state == "stale":
                gaps.append((120, "岗位有效性待重新核实"))
            if opportunity_id not in complete_detail_ids:
                gaps.append((100, "完整JD或岗位职责"))
            if not requirements_by_job[opportunity_id]:
                gaps.append((85, "结构化岗位要求"))
            missing_categories = sorted(
                CORE_RESEARCH_CATEGORIES
                - verified_categories_by_job[opportunity_id]
            )
            for category in missing_categories:
                gaps.append(
                    (
                        70,
                        "已核实公司研究："
                        + RESEARCH_CATEGORY_LABELS.get(category, category),
                    )
                )
            if assessments_by_job[opportunity_id] is None:
                gaps.append((65, "正式岗位评估"))
            elif not assessment_current_by_job[opportunity_id]:
                gaps.append((65, "重新生成已过期岗位评估"))
            if opportunity_id in unknown_salary_ids:
                gaps.append((45, "可核实薪资范围"))
            if opportunity_id not in stable_identity_ids:
                gaps.append((30, "稳定公司身份"))
            human_review_required = opportunity_id in eligibility_review_ids
            if human_review_required:
                gaps.append((110, "人工资格复核"))
            if not gaps:
                continue
            ordered_gaps = sorted(gaps, key=lambda item: (-item[0], item[1]))
            queue.append(
                DataBackfillItem(
                    opportunity_id=opportunity_id,
                    missing_items=tuple(label for _, label in ordered_gaps),
                    priority_score=sum(weight for weight, _ in ordered_gaps),
                    human_review_required=human_review_required,
                )
            )
        queue.sort(key=lambda item: (-item.priority_score, item.opportunity_id))

        return CareerDataQualityDashboard(
            generated_at=utc_now_iso(),
            job_total=total,
            quality_states={
                state: CoverageMetric(count, total)
                for state, count in state_counts.items()
            },
            complete_job_detail=CoverageMetric(len(complete_detail_ids), total),
            structured_requirements=CoverageMetric(structured_count, total),
            formal_assessments=CoverageMetric(assessment_count, total),
            company_research_scope_count=research_scope_count,
            verified_company_research_categories=CoverageMetric(
                verified_research_slots,
                research_slots,
            ),
            fully_researched_company_scopes=CoverageMetric(
                fully_researched_scopes,
                research_scope_count,
            ),
            unknown_salary=CoverageMetric(len(unknown_salary_ids), total),
            stable_company_identity=CoverageMetric(len(stable_identity_ids), total),
            stale_opportunities=CoverageMetric(state_counts["stale"], total),
            pending_eligibility_review_count=len(eligibility_review_ids),
            core_research_categories=tuple(sorted(CORE_RESEARCH_CATEGORIES)),
            priority_backfill_queue=tuple(queue[:limit]),
        )


def _format_metric(metric: CoverageMetric) -> str:
    if metric.denominator == 0:
        return "0/0（暂无岗位）"
    return f"{metric.numerator}/{metric.denominator}（{metric.percentage:.1f}%）"


def format_data_quality_dashboard(dashboard: CareerDataQualityDashboard) -> str:
    """Render the dashboard without exposing job descriptions or personal facts."""

    lines = [
        "岗位与公司数据质量看板",
        f"生成时间：{dashboard.generated_at}",
        f"岗位总数：{dashboard.job_total}",
        "",
        f"数据质量状态（分母：{dashboard.job_total} 个岗位）",
    ]
    for state in ("qualified", "detail_pending", "lead", "stale"):
        lines.append(
            f"- {QUALITY_STATE_LABELS[state]}（{state}）："
            f"{_format_metric(dashboard.quality_states[state])}"
        )
    lines.extend(
        (
            "",
            "关键覆盖率",
            "- 完整JD覆盖：" + _format_metric(dashboard.complete_job_detail),
            "- 结构化要求覆盖："
            + _format_metric(dashboard.structured_requirements),
            "- 当前有效正式评估覆盖：" + _format_metric(dashboard.formal_assessments),
            "- 已核实公司研究分类覆盖："
            + _format_metric(dashboard.verified_company_research_categories),
            "  分母 = 隔离后的公司研究作用域 × 3 个核心分类（公司阶段、行业前景、风险）；"
            "稳定身份相同的岗位合并，没有稳定身份的同名公司按岗位隔离。",
            "  仅 claim_type=verified_fact 且可信度不低于 60 的证据计入。",
            "- 三类公司研究全部覆盖的公司作用域："
            + _format_metric(dashboard.fully_researched_company_scopes),
            "- 未知薪资：" + _format_metric(dashboard.unknown_salary),
            "- 稳定公司身份覆盖："
            + _format_metric(dashboard.stable_company_identity),
            "- 过期岗位：" + _format_metric(dashboard.stale_opportunities),
            f"- 待人工资格复核：{dashboard.pending_eligibility_review_count} 个岗位",
            "",
            f"优先补数队列（显示 {len(dashboard.priority_backfill_queue)} 条）",
        )
    )
    if not dashboard.priority_backfill_queue:
        lines.append("- 暂无待补数据")
    for index, item in enumerate(dashboard.priority_backfill_queue, start=1):
        lines.append(
            f"{index}. {item.opportunity_id}｜优先分 {item.priority_score}｜"
            + "、".join(item.missing_items)
        )
    lines.extend(
        (
            "",
            "隐私说明：补数队列只显示岗位标识和缺失项，不显示JD正文或候选人资料。",
            "保守原则：未知、面议、外部说法和低可信证据不会被当作已覆盖。",
        )
    )
    return "\n".join(lines)
