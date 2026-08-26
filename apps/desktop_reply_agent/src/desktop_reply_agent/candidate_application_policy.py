from __future__ import annotations

from dataclasses import dataclass
import re

from .career_analysis import infer_work_mode
from .career_models import CandidateProfile, JobOpportunity
from .employment_relationship import assess_employment_relationship
from .job_listing_status import is_recommendation_eligible_listing_status


PART_TIME_MARKERS = (
    "兼职",
    "项目制",
    "自由职业",
    "小时工",
    "按件",
    "派单",
    "日结",
    "完工结",
    "一单一结",
)

LONG_TERM_MARKERS = (
    "长期兼职",
    "长期合作",
    "长期稳定",
    "长期派单",
    "持续合作",
)

SHORT_SETTLEMENT_MARKERS = (
    "日结",
    "完工结",
    "一单一结",
    "一次性任务",
    "单次任务",
)

ONSITE_REQUIRED_MARKERS = (
    "必须到岗",
    "需要到岗",
    "要求到岗",
    "到公司坐班",
    "必须坐班",
    "现场办公",
    "线下办公",
)

@dataclass(frozen=True, slots=True)
class CandidateApplicationPolicyDecision:
    lane: str
    allowed: bool
    reason: str
    remote_required: bool = False
    salary_floor_required: bool = False


def _normalized_opportunity_text(opportunity: JobOpportunity) -> str:
    return re.sub(
        r"\s+",
        "",
        " ".join(
            (
                opportunity.employment_type,
                opportunity.job_title,
                opportunity.jd_text,
                opportunity.role_responsibilities,
                opportunity.work_schedule,
                opportunity.salary_text,
            )
        ).casefold(),
    )


def is_part_time_opportunity(opportunity: JobOpportunity) -> bool:
    text = _normalized_opportunity_text(opportunity)
    return any(marker in text for marker in PART_TIME_MARKERS)


def part_time_lane(opportunity: JobOpportunity) -> str:
    """Classify conservatively: long-term wording overrides settlement wording."""

    if not is_part_time_opportunity(opportunity):
        return "standard"
    text = _normalized_opportunity_text(opportunity)
    if any(marker in text for marker in LONG_TERM_MARKERS):
        return "long_term_part_time"
    if any(marker in text for marker in SHORT_SETTLEMENT_MARKERS):
        return "short_settlement_part_time"
    # An unspecified part-time engagement may recur, so it receives the
    # stricter long-term compensation policy until the exact contract is known.
    return "long_term_part_time"


def evaluate_candidate_application_policy(
    opportunity: JobOpportunity,
    _profile: CandidateProfile,
) -> CandidateApplicationPolicyDecision:
    """Apply the user's non-negotiable lane rules before any external write."""

    if not is_recommendation_eligible_listing_status(opportunity.listing_status):
        return CandidateApplicationPolicyDecision(
            lane=part_time_lane(opportunity),
            allowed=False,
            reason="岗位未在当前详情页确认仍为公开在招，禁止投递",
        )
    if opportunity.data_quality_state == "stale":
        return CandidateApplicationPolicyDecision(
            lane=part_time_lane(opportunity),
            allowed=False,
            reason="岗位详情已经过期或失效，禁止投递",
        )

    relationship = assess_employment_relationship(opportunity)
    if relationship.relationship_type in {
        "labor_dispatch",
        "staffing_outsourcing",
        "project_outsourcing",
        "headhunter",
    }:
        signal = relationship.signals[0] if relationship.signals else "招聘或用工主体并非明确直聘"
        return CandidateApplicationPolicyDecision(
            lane="employment_relationship_review",
            allowed=False,
            reason=(
                f"识别为{relationship.label}（置信度{relationship.confidence}%）："
                f"{signal}。需人工确认合同、社保和实际工作单位后才能投递"
            ),
        )
    if relationship.relationship_type == "unknown" and relationship.signals:
        return CandidateApplicationPolicyDecision(
            lane="employment_relationship_review",
            allowed=False,
            reason=(
                "招聘方具有第三方人力资源服务特征，但合同和实际用工主体尚未确认；"
                "禁止自动投递，需先人工核实"
            ),
        )

    lane = part_time_lane(opportunity)
    if lane == "standard":
        return CandidateApplicationPolicyDecision(
            lane=lane,
            allowed=True,
            reason="正常全职或非兼职通道",
        )

    opportunity_text = _normalized_opportunity_text(opportunity)
    if (
        any(marker in opportunity_text for marker in ONSITE_REQUIRED_MARKERS)
        or infer_work_mode(opportunity) != "remote"
    ):
        return CandidateApplicationPolicyDecision(
            lane=lane,
            allowed=False,
            reason="兼职岗位没有在当前详情中明确标注远程、居家或线上办公",
            remote_required=True,
        )

    if lane == "short_settlement_part_time":
        return CandidateApplicationPolicyDecision(
            lane=lane,
            allowed=True,
            reason="明确远程的日结、完工结或一次性短单，不设薪资底线",
            remote_required=True,
        )

    return CandidateApplicationPolicyDecision(
        lane=lane,
        allowed=True,
        reason="岗位当前开放并明确远程；薪资和人工履约形式均不设限制",
        remote_required=True,
    )


def part_time_outreach_blocker(
    opportunity: JobOpportunity,
    outreach_package: dict[str, object] | None,
) -> str:
    """Require the established full BOSS cadence for every part-time lane."""

    if not is_part_time_opportunity(opportunity):
        return ""
    if not isinstance(outreach_package, dict):
        return "兼职岗位缺少已通过质量门的逐公司完整首聊"
    message_style = outreach_package.get("messageStyle")
    messages = outreach_package.get("messages")
    if not isinstance(message_style, dict) or not isinstance(messages, dict):
        return "兼职岗位首聊包结构不完整"
    message = str(messages.get("recruiterFirstOutreach", "")).strip()
    paragraphs = [
        value.strip()
        for value in re.split(r"\n\s*\n", message)
        if value.strip()
    ]
    if (
        message_style.get("portfolioStyleExplicitlyRequested") is not True
        or len(paragraphs) != 4
        or len(message) < 260
    ):
        return "兼职岗位必须使用完整四段式岗位定制首聊，禁止一句话或简历占位消息"
    return ""
