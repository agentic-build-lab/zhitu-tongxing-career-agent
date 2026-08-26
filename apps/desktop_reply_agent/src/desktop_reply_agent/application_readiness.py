from __future__ import annotations

from dataclasses import dataclass

from .career_models import (
    ApplicationStatus,
    application_draft_content_hash,
    effective_application_lane,
    effective_assessment_gate,
    opportunity_source_fingerprint,
)
from .career_store import CareerRepository
from .career_analysis import infer_employment_type
from .assessment_freshness import assessment_freshness
from .job_listing_status import is_recommendation_eligible_listing_status


DRAFT_READY_BLOCKING_CHECK_IDS = frozenset(
    {
        "profile",
        "job_detail",
        "assessment",
        "score_gate",
        "risk_review",
        "pipeline_status",
        "employment_type",
        "listing_status",
    }
)


@dataclass(frozen=True, slots=True)
class ReadinessCheck:
    check_id: str
    label: str
    status: str
    detail: str

    def to_dict(self) -> dict[str, str]:
        return {
            "id": self.check_id,
            "label": self.label,
            "status": self.status,
            "detail": self.detail,
        }


class ApplicationReadinessService:
    def __init__(self, repository: CareerRepository) -> None:
        self.repository = repository

    def evaluate(
        self,
        opportunity_id: str,
        *,
        advisory_only_constraints: bool = False,
    ) -> dict[str, object]:
        opportunity = self.repository.get_opportunity(opportunity_id)
        if opportunity is None:
            raise ValueError("岗位不存在")
        profile = self.repository.load_profile()
        assessment = self.repository.get_assessment(opportunity_id)
        candidate_evidence = self.repository.confirmed_candidate_evidence_aggregates(
            purpose="analysis"
        )
        candidate_evidence_types = {
            record.evidence_type for record, claims in candidate_evidence if claims
        }
        candidate_evidence_skills = {
            skill
            for record, claims in candidate_evidence
            for claim in claims
            for skill in (
                [*record.technical_stack, *claim.skills]
                + ([claim.canonical_name] if claim.claim_type == "skill" else [])
            )
            if skill.strip()
        }
        evidence = self.repository.list_research_evidence_context(opportunity_id)
        evidence_categories = {
            item.category
            for item in evidence
            if item.claim_type == "verified_fact" and item.confidence >= 60
        }
        checks: list[ReadinessCheck] = []

        listing_is_current = is_recommendation_eligible_listing_status(
            opportunity.listing_status
        ) and opportunity.data_quality_state != "stale"
        checks.append(
            ReadinessCheck(
                "listing_status",
                "岗位在招状态",
                "pass" if listing_is_current else "block",
                (
                    "当前详情页已核验为公开在招"
                    if listing_is_current
                    else (
                        opportunity.listing_status_reason
                        or "岗位未完成当前详情页在招核验，禁止生成可投递版本"
                    )
                ),
            )
        )

        employment_type = infer_employment_type(opportunity)
        employment_mismatch = bool(
            profile.preferred_employment_types
            and employment_type
            and employment_type not in profile.preferred_employment_types
        )
        checks.append(
            ReadinessCheck(
                "employment_type",
                "求职类型",
                (
                    "warning"
                    if employment_mismatch and advisory_only_constraints
                    else "block"
                    if employment_mismatch
                    else "warning"
                    if not employment_type
                    else "pass"
                ),
                (
                    f"岗位为{employment_type}，当前仅接受{'、'.join(profile.preferred_employment_types)}"
                    if employment_mismatch
                    else (
                        f"岗位类型：{employment_type}"
                        if employment_type
                        else "尚未确认岗位属于全职、实习或兼职"
                    )
                ),
            )
        )

        profile_missing = [
            label
            for label, value in (
                ("学历", profile.education),
                ("专业", profile.major),
                ("目标岗位", profile.target_roles),
                ("技能", profile.skills or candidate_evidence_skills),
                (
                    "项目或工作经历",
                    profile.projects
                    or profile.work_experience
                    or bool(
                        candidate_evidence_types
                        & {"project", "publication", "work"}
                    ),
                ),
                ("职业目标", profile.career_goal),
            )
            if not value
        ]
        checks.append(
            ReadinessCheck(
                "profile",
                "职业画像",
                "block" if profile_missing else "pass",
                "缺少：" + "、".join(profile_missing) if profile_missing else "核心职业资料已填写",
            )
        )
        job_detail_text = opportunity.jd_text or opportunity.role_responsibilities
        checks.append(
            ReadinessCheck(
                "job_detail",
                "岗位JD",
                "block" if len(job_detail_text.strip()) < 80 else "pass",
                (
                    "尚未获得足够完整的岗位JD"
                    if len(job_detail_text.strip()) < 80
                    else f"已保存{len(job_detail_text.strip())}字岗位要求文本"
                ),
            )
        )
        freshness = assessment_freshness(self.repository, opportunity_id)
        assessment_stale = bool(assessment and not freshness["current"])
        checks.append(
            ReadinessCheck(
                "assessment",
                "岗位匹配分析",
                "block" if assessment is None or assessment_stale else "pass",
                (
                    "尚未生成岗位分析"
                    if assessment is None
                    else (
                        "候选人、岗位、结构化要求、研究证据或评分策略已更新，必须重新生成匹配分析"
                        if assessment_stale
                        else f"当前综合分{assessment.total_score}"
                    )
                ),
            )
        )
        if assessment is not None and not assessment_stale:
            scoring_settings = self.repository.load_scoring_settings()
            gate_state, gate_details = effective_assessment_gate(
                assessment,
                scoring_settings,
            )
            application_lane, application_lane_reasons = (
                effective_application_lane(
                    assessment,
                    scoring_settings,
                )
            )
        else:
            gate_state, gate_details = "unavailable", []
            application_lane, application_lane_reasons = "hold", []
        stretch_warning = (
            application_lane == "stretch"
            and gate_state == "review"
        )
        gate_blocked = gate_state != "pass" and not stretch_warning
        checks.append(
            ReadinessCheck(
                "score_gate",
                "五项单项及格线",
                "warning"
                if gate_blocked and advisory_only_constraints
                else "block"
                if gate_blocked
                else "warning"
                if stretch_warning
                else "pass",
                (
                    "五项评分均达到各自及格线"
                    if not gate_blocked and not stretch_warning
                    else (
                        "冲刺岗位保留经验门槛复核："
                        + "；".join(
                            application_lane_reasons[:4]
                            or gate_details[:4]
                        )
                        + "。可生成专属草稿，但必须如实说明年限并经用户逐岗位批准。"
                    )
                    if stretch_warning
                    else (
                        "；".join(dict.fromkeys(gate_details))
                        if gate_details
                        else "评分缺失或已过期，暂不能判定单项门槛"
                    )
                ),
            )
        )
        core_research = {"company_stage", "industry_outlook", "risk"}
        missing_research = sorted(core_research - evidence_categories)
        checks.append(
            ReadinessCheck(
                "company_research",
                "企业尽调",
                "block" if missing_research else "pass",
                (
                    "仍缺已核实分类：" + "、".join(missing_research)
                    if missing_research
                    else f"已有{len(evidence)}条证据，核心分类完整"
                ),
            )
        )
        negative_risk = any(
            item.category in {"risk", "employee_review"}
            and item.stance == "negative"
            and item.confidence >= 70
            and item.claim_type == "verified_fact"
            for item in evidence
        )
        reported_negative_risk = any(
            item.category in {"risk", "employee_review"}
            and item.stance == "negative"
            and item.confidence >= 70
            and item.claim_type != "verified_fact"
            for item in evidence
        )
        checks.append(
            ReadinessCheck(
                "risk_review",
                "重大风险复核",
                (
                    "warning"
                    if negative_risk and advisory_only_constraints
                    else "block"
                    if negative_risk
                    else "warning"
                    if reported_negative_risk
                    else "pass"
                ),
                (
                    "存在高可信已核实负面证据，必须人工复核"
                    if negative_risk
                    else (
                        "存在高可信负面说法但尚未核实，建议交叉验证"
                        if reported_negative_risk
                        else "未发现高可信明确负面阻断项"
                    )
                ),
            )
        )
        inactive = opportunity.status in {
            ApplicationStatus.REJECTED,
            ApplicationStatus.ARCHIVED,
            ApplicationStatus.OFFER,
        }
        checks.append(
            ReadinessCheck(
                "pipeline_status",
                "投递阶段",
                "block" if inactive else "pass",
                f"当前阶段：{opportunity.status.value}",
            )
        )
        drafts = self.repository.list_application_drafts(opportunity_id)
        latest_draft = drafts[0] if drafts else None
        current_source_fingerprint = opportunity_source_fingerprint(opportunity)
        current_profile_fingerprint = self.repository.candidate_facts_fingerprint()
        current_analysis_context_fingerprint = (
            self.repository.analysis_context_fingerprint(opportunity_id)
        )
        draft_content_current = bool(
            latest_draft
            and latest_draft.content_hash
            == application_draft_content_hash(
                latest_draft.resume_markdown,
                latest_draft.message_draft,
            )
        )
        draft_source_current = bool(
            latest_draft
            and latest_draft.source_fingerprint == current_source_fingerprint
        )
        draft_profile_current = bool(
            latest_draft
            and latest_draft.profile_fingerprint == current_profile_fingerprint
        )
        draft_analysis_context_current = bool(
            latest_draft
            and latest_draft.analysis_context_fingerprint
            == current_analysis_context_fingerprint
        )
        resume_revision_current = True
        if latest_draft and latest_draft.resume_revision_id:
            try:
                from .resume_studio import ResumeStudioService

                resume_service = ResumeStudioService(self.repository)
                resume_revision = resume_service.repository.get_revision(
                    latest_draft.resume_revision_id
                )
                resume_revision_current = bool(
                    resume_revision
                    and resume_revision.status == "approved"
                    and resume_revision.content_hash
                    == latest_draft.resume_revision_content_hash
                    and resume_revision.approved_content_hash
                    == resume_revision.content_hash
                    and not resume_service.integrity_report(resume_revision).blocking
                )
            except (RuntimeError, ValueError):
                resume_revision_current = False
        draft_current = (
            draft_content_current
            and draft_source_current
            and draft_profile_current
            and draft_analysis_context_current
            and resume_revision_current
        )
        approval_current = bool(
            latest_draft
            and latest_draft.status == "approved"
            and draft_current
            and latest_draft.approved_content_hash == latest_draft.content_hash
            and latest_draft.approved_source_fingerprint
            == current_source_fingerprint
            and latest_draft.approved_profile_fingerprint
            == current_profile_fingerprint
            and latest_draft.approved_analysis_context_fingerprint
            == current_analysis_context_fingerprint
            and (
                not latest_draft.resume_revision_id
                or (
                    latest_draft.approved_resume_revision_id
                    == latest_draft.resume_revision_id
                    and latest_draft.approved_resume_revision_content_hash
                    == latest_draft.resume_revision_content_hash
                )
            )
            and latest_draft.approved_at
        )
        checks.append(
            ReadinessCheck(
                "resume_variant",
                "岗位专属简历",
                "pass" if draft_current else "block",
                (
                    f"已有投递草稿：{latest_draft.draft_id}"
                    if draft_current and latest_draft
                    else (
                        "现有草稿与最新画像、JD、分析上下文或草稿正文不一致，必须重新生成"
                        if latest_draft
                        else "尚未生成并确认该岗位的专属简历内容"
                    )
                ),
            )
        )
        checks.append(
            ReadinessCheck(
                "user_approval",
                "用户最终授权",
                "pass"
                if approval_current
                else "block",
                (
                    "用户已批准当前岗位投递草稿"
                    if approval_current
                    else (
                        "现有批准未绑定最新内容、JD与分析上下文，必须重新批准"
                        if latest_draft and latest_draft.status == "approved"
                        else "尚未批准当前岗位投递草稿"
                    )
                ),
            )
        )
        blockers = [item.detail for item in checks if item.status == "block"]
        warnings = [item.detail for item in checks if item.status == "warning"]
        next_actions = [
            item.detail for item in checks if item.status in {"block", "warning"}
        ]
        return {
            "opportunityId": opportunity_id,
            "companyName": opportunity.company_name,
            "jobTitle": opportunity.job_title,
            "draftReady": not any(
                item.status == "block"
                for item in checks
                if item.check_id in DRAFT_READY_BLOCKING_CHECK_IDS
            ),
            "applicationReady": not blockers,
            "liveExecutionEnabled": False,
            "applicationLane": application_lane,
            "applicationLaneReasons": application_lane_reasons,
            "checks": [item.to_dict() for item in checks],
            "blockers": blockers,
            "warnings": warnings,
            "nextActions": next_actions,
            "assessmentFreshness": freshness,
            "advisoryOnlyConstraints": advisory_only_constraints,
        }
