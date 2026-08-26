from __future__ import annotations

from typing import Any, Protocol

from .candidate_automation_store import CandidateAutomationStore
from .candidate_communication_service import CandidateCommunicationQualityAuditor
from .candidate_conversation_identity import (
    compatible_bound_identity,
    exact_identity_match,
    normalize_account_scope,
    normalize_platform_id,
)
from .candidate_learning_plan_refresh import CandidateLearningPlanRefreshService
from .career_models import ApplicationStatus
from .career_store import CareerRepository
from .job_requirement_ledger import JobRequirementLedgerService
from .reply_policy import classify_reply_risk, sanitize_reply

BLOCKED_TERMS = (
    "身份证",
    "身份证号",
    "护照",
    "银行卡",
    "验证码",
    "密码",
    "婚育",
    "婚姻",
    "生育",
    "怀孕",
    "民族",
    "宗教",
    "病史",
    "健康证明",
)
SALARY_TERMS = (
    "期望薪资",
    "薪资要求",
    "最低薪资",
)
SCHEDULE_TERMS = (
    "什么时候到岗",
    "入职时间",
    "面试",
    "面试时间",
    "约面",
    "方便电话",
)
CONTACT_TERMS = (
    "电话号码",
    "手机号",
    "加微信",
    "微信号",
    "邮箱",
    "邮件",
    "联系方式",
)
RESUME_TERMS = (
    "简历",
    "发一下简历",
    "附件",
)
WORK_CONDITION_TERMS = (
    "工作地点",
    "接受加班",
    "出差",
)
LOW_RISK_TERMS = (
    "你好",
    "您好",
    "在吗",
    "有兴趣",
    "考虑机会",
    "了解一下",
    "方便聊聊",
    "岗位还在看吗",
)
FACTUAL_PROFILE_TERMS = (
    "学历",
    "专业",
    "毕业",
    "技术栈",
    "技能",
    "会不会",
    "熟悉",
    "项目",
    "工作经验",
    "从业经验",
    "目前在哪",
    "当前城市",
)
DEEP_TECHNICAL_TERMS = (
    "怎么实现",
    "如何实现",
    "怎么设计",
    "如何设计",
    "怎么排查",
    "如何排查",
    "为什么",
    "原理",
    "架构",
    "技术细节",
    "具体说明",
    "详细说明",
    "举个例子",
    "如何优化",
    "怎么优化",
    "方案权衡",
    "性能指标",
    "故障复盘",
)


class ProfessionalReplyDrafter(Protocol):
    def draft(
        self,
        *,
        opportunity_id: str,
        message: str,
        recruiter_name: str = "",
    ) -> dict[str, Any]: ...


class ResumeAttachmentPreparer(Protocol):
    def prepare_reply_attachment(
        self,
        *,
        reply_id: str,
        opportunity_id: str,
        platform_id: str,
        account_scope: str,
        conversation_id: str,
        message_fingerprint: str,
        message_key: str,
    ) -> dict[str, object]: ...


class InterviewReplyDecider(Protocol):
    def prepare_schedule_reply(
        self,
        *,
        reply_id: str,
        opportunity_id: str,
        conversation_id: str,
        message_fingerprint: str,
    ) -> dict[str, object]: ...


class CandidateReplyQueueService:
    """Prepare low-risk replies and review-gated professional drafts."""

    def __init__(
        self,
        repository: CareerRepository,
        store: CandidateAutomationStore,
        professional_reply_drafter: ProfessionalReplyDrafter | None = None,
        resume_attachment_preparer: ResumeAttachmentPreparer | None = None,
        interview_reply_decider: InterviewReplyDecider | None = None,
        *,
        allow_grounded_professional_automation: bool = False,
    ) -> None:
        self.repository = repository
        self.store = store
        self.requirement_ledger = JobRequirementLedgerService(repository)
        self.learning_plans = CandidateLearningPlanRefreshService(repository)
        self.professional_reply_drafter = professional_reply_drafter
        self.resume_attachment_preparer = resume_attachment_preparer
        self.interview_reply_decider = interview_reply_decider
        self.allow_grounded_professional_automation = (
            allow_grounded_professional_automation
        )

    @staticmethod
    def _normalized(value: object) -> str:
        return " ".join(str(value or "").casefold().split())

    def _match_opportunity(self, item: dict[str, object]):  # type: ignore[no-untyped-def]
        bound_id = str(
            item.get("opportunity_id")
            or item.get("conversation_opportunity_id")
            or ""
        ).strip()
        if bound_id:
            bound = self.repository.get_opportunity(bound_id)
            if (
                bound is not None
                and bound.status not in {
                    ApplicationStatus.REJECTED,
                    ApplicationStatus.ARCHIVED,
                }
                and compatible_bound_identity(
                    item.get("company_name"),
                    bound.company_name,
                )
                and compatible_bound_identity(
                    item.get("job_title"),
                    bound.job_title,
                )
            ):
                return bound
        company = item.get("company_name")
        job_title = item.get("job_title")
        candidates = []
        for opportunity in self.repository.list_opportunities():
            if opportunity.status in {
                ApplicationStatus.REJECTED,
                ApplicationStatus.ARCHIVED,
            }:
                continue
            if exact_identity_match(company, opportunity.company_name) and exact_identity_match(
                job_title,
                opportunity.job_title,
            ):
                candidates.append(opportunity)
        return candidates[0] if len(candidates) == 1 else None

    def _classify(self, message: str) -> tuple[str, str]:
        normalized = self._normalized(message)
        if any(term in normalized for term in BLOCKED_TERMS):
            return "blocked", "消息涉及身份、账号、健康或受保护个人信息"
        if any(term in normalized for term in SCHEDULE_TERMS):
            return "schedule", "消息涉及面试、电话或到岗时间承诺"
        if any(term in normalized for term in RESUME_TERMS):
            return "resume", "消息请求发送简历或附件"
        if any(term in normalized for term in SALARY_TERMS):
            return "salary", "消息询问已保存的薪资偏好"
        if any(term in normalized for term in CONTACT_TERMS):
            return "contact", "消息询问已保存的联系方式"
        if any(term in normalized for term in WORK_CONDITION_TERMS):
            return "work_condition", "消息询问已保存的工作条件偏好"
        if any(term in normalized for term in DEEP_TECHNICAL_TERMS):
            return "deep", "消息要求深度技术解释或项目细节"
        if any(term in normalized for term in FACTUAL_PROFILE_TERMS):
            return "fact", "消息询问候选人已经确认的履历事实"
        if any(term in normalized for term in LOW_RISK_TERMS):
            return "low", "普通问候或岗位意向确认"
        return "deep", "开放问题需要结合当前岗位和已核验证据回答"

    def _low_risk_reply(
        self,
        *,
        message: str,
        recruiter_name: str,
        company_name: str,
        job_title: str,
    ) -> str:
        normalized = self._normalized(message)
        # Short greetings and interest checks do not need a model call. Keep
        # them close to an ordinary active chat instead of repeating the JD or
        # asking HR for an abstract company overview.
        if "岗位还在看吗" in normalized:
            return "您好，还在看，我对这个岗位有兴趣，可以继续沟通。"
        if any(
            term in normalized
            for term in ("有兴趣", "考虑机会", "了解一下", "方便聊聊")
        ):
            return "您好，可以的，我对这个岗位有兴趣。您直接说就行。"
        return "您好，在的，您直接说就行。"

    def _profile_fact_reply(
        self,
        *,
        message: str,
        recruiter_name: str,
    ) -> str:
        normalized = self._normalized(message)
        profile = self.repository.load_profile()
        facts: list[str] = []
        if any(term in normalized for term in ("学历", "专业", "毕业")):
            education = "，".join(
                value
                for value in (
                    profile.education,
                    profile.major,
                    (
                        f"{profile.graduation_year}年毕业"
                        if profile.graduation_year
                        else ""
                    ),
                )
                if value
            )
            if education:
                facts.append(f"教育背景是{education}")
        if any(
            term in normalized
            for term in ("技术栈", "技能", "会不会", "熟悉")
        ) and profile.skills:
            matched_skills = [
                skill
                for skill in profile.skills
                if skill.casefold() in normalized
            ]
            if matched_skills:
                facts.append(f"我使用过{'、'.join(matched_skills[:12])}")
            elif any(term in normalized for term in ("技术栈", "技能")):
                facts.append(f"我的技能包括{'、'.join(profile.skills[:12])}")
        if "项目" in normalized and profile.projects:
            facts.append(f"项目经历包括：{_bounded_fact(profile.projects)}")
        if any(term in normalized for term in ("工作经验", "从业经验")):
            experience = profile.work_experience or profile.capability_summary
            if experience:
                facts.append(f"相关经历是：{_bounded_fact(experience)}")
        if any(term in normalized for term in ("目前在哪", "当前城市")):
            if profile.current_city:
                facts.append(f"我目前在{profile.current_city}")
        if not facts:
            return ""
        return (
            f"您好，{'；'.join(facts)}。"
            "如果您想重点了解其中哪一部分，我可以再具体说明。"
        )

    def _confirmed_preference_reply(self, *, classification: str, message: str) -> str:
        profile = self.repository.load_profile()
        normalized = self._normalized(message)
        if classification == "salary":
            minimum = profile.salary_target_min_k or profile.salary_min_k
            maximum = profile.salary_target_max_k or profile.salary_max_k
            if minimum and maximum:
                value = f"{minimum}–{maximum}K"
            elif minimum:
                value = f"{minimum}K 起"
            elif maximum:
                value = f"{maximum}K 以内"
            else:
                return ""
            return (
                f"您好，我目前期望的税前月薪范围是{value}。"
                "具体也可以结合岗位职责和整体薪酬结构沟通。"
            )
        if classification == "contact":
            if any(term in normalized for term in ("邮箱", "邮件")):
                return (
                    f"您好，可以的，我的邮箱是 {profile.email}。"
                    if profile.email
                    else ""
                )
            if any(term in normalized for term in ("电话", "手机号", "电话号码")):
                return (
                    f"您好，可以的，我的联系电话是 {profile.phone}。"
                    if profile.phone
                    else ""
                )
            return ""
        if classification == "work_condition" and "工作地点" in normalized:
            if profile.preferred_cities:
                locations = "、".join(profile.preferred_cities[:5])
                remote = any(
                    "远程" in value or "居家" in value
                    for value in profile.preferred_work_modes
                )
                suffix = "，远程岗位也可以" if remote else ""
                return f"您好，我目前优先考虑{locations}{suffix}。"
        return ""

    @staticmethod
    def _quality_failure(reply: str, inbound_message: str) -> str:
        audit = CandidateCommunicationQualityAuditor.audit(
            body_text=reply,
            inbound_message=inbound_message,
        )
        return "；".join(audit.blockers)

    def prepare_pending(self, limit: int = 100) -> dict[str, int]:
        items = [
            item
            for item in self.store.list_reply_queue(limit)
            if item["status"] == "needs_draft"
        ]
        prepared = 0
        needs_user = 0
        blocked = 0
        for item in items:
            classification, reason = self._classify(
                str(item["trigger_message_text"])
            )
            opportunity = self._match_opportunity(item)
            if opportunity is not None and classification != "blocked":
                message_text = str(item["trigger_message_text"])
                self.requirement_ledger.record_hr_message(
                    opportunity.opportunity_id,
                    message_text,
                )
                self.repository.add_event(
                    opportunity.opportunity_id,
                    "hr_message",
                    message_text,
                    occurred_at=str(item["trigger_observed_at"]),
                )
                try:
                    refreshed = self.learning_plans.refresh_for_opportunity(
                        opportunity.opportunity_id
                    )
                    if refreshed["createdPlanIds"]:
                        self.repository.add_event(
                            opportunity.opportunity_id,
                            "learning_plan_refreshed",
                            "HR新增要求已进入系统学习计划草稿",
                        )
                except Exception as exc:
                    self.repository.add_event(
                        opportunity.opportunity_id,
                        "learning_plan_refresh_failed",
                        f"HR要求已保存，但学习计划刷新失败：{exc}",
                    )
                if opportunity.status not in {
                    ApplicationStatus.WRITTEN_TEST,
                    ApplicationStatus.INTERVIEW,
                    ApplicationStatus.OFFER,
                    ApplicationStatus.REJECTED,
                    ApplicationStatus.ARCHIVED,
                }:
                    opportunity.status = ApplicationStatus.HR_CHAT
                    self.repository.upsert_opportunity(opportunity)
            elif opportunity is not None and classification == "blocked":
                self.repository.add_event(
                    opportunity.opportunity_id,
                    "hr_message_sensitive_blocked",
                    "HR消息涉及敏感或受保护信息，未写入岗位要求台账",
                    occurred_at=str(item["trigger_observed_at"]),
                )
            if classification == "blocked":
                self.store.update_reply(
                    str(item["reply_id"]),
                    status="blocked",
                    risk_level="blocked",
                    reason=reason,
                )
                blocked += 1
                continue
            if classification == "schedule":
                if opportunity is not None and self.interview_reply_decider is not None:
                    decision = self.interview_reply_decider.prepare_schedule_reply(
                        reply_id=str(item["reply_id"]),
                        opportunity_id=opportunity.opportunity_id,
                        conversation_id=str(item["conversation_id"]),
                        message_fingerprint=str(
                            item["trigger_message_fingerprint"]
                        ),
                    )
                    reply_text = sanitize_reply(
                        str(decision.get("replyText", ""))
                    )
                    if decision.get("ready") is True and reply_text:
                        quality_failure = self._quality_failure(
                            reply_text,
                            str(item["trigger_message_text"]),
                        )
                        if not quality_failure:
                            self.store.update_reply(
                                str(item["reply_id"]),
                                status="ready_for_automation",
                                risk_level="low",
                                reason=(
                                    "面试时间已由未变化的用户排期策略、"
                                    "当前日历和精确HR提议共同覆盖"
                                ),
                                reply_text=reply_text,
                                opportunity_id=opportunity.opportunity_id,
                            )
                            prepared += 1
                            continue
                self.store.update_reply(
                    str(item["reply_id"]),
                    status="needs_user",
                    risk_level="medium",
                    reason=(
                        "时间承诺必须由当前用户选择，或由仍有效的用户面试可用时间策略覆盖；"
                        "该队列尚未取得可直接确认的排期决定"
                    ),
                    opportunity_id=(
                        opportunity.opportunity_id if opportunity is not None else ""
                    ),
                )
                needs_user += 1
                continue
            if classification == "resume":
                if opportunity is not None and self.resume_attachment_preparer is not None:
                    observed_platform = str(item.get("platform_id", "")).strip()
                    source = opportunity.source_url.casefold()
                    platform_id = normalize_platform_id(
                        observed_platform
                        or (
                            "boss_jobs_candidate"
                            if "zhipin.com" in source
                            else "zhilian_candidate"
                            if "zhaopin.com" in source
                            else ""
                        )
                    ) if observed_platform or "zhipin.com" in source or "zhaopin.com" in source else ""
                    if platform_id:
                        account_scope = normalize_account_scope(
                            item.get("account_scope", ""),
                            platform_id=platform_id,
                        )
                        prepared_attachment = (
                            self.resume_attachment_preparer.prepare_reply_attachment(
                                reply_id=str(item["reply_id"]),
                                opportunity_id=opportunity.opportunity_id,
                                platform_id=platform_id,
                                account_scope=account_scope,
                                conversation_id=str(item["conversation_id"]),
                                message_fingerprint=str(
                                    item["trigger_message_fingerprint"]
                                ),
                                message_key=str(item.get("trigger_message_key", "")),
                            )
                        )
                        if prepared_attachment.get("ready") is True:
                            reply = "您好，可以的，我把简历发您。"
                            self.store.update_reply(
                                str(item["reply_id"]),
                                status="ready_for_automation",
                                risk_level="low",
                                reason="岗位专属正式简历、附件哈希和平台容量计划均已绑定",
                                reply_text=reply,
                                opportunity_id=opportunity.opportunity_id,
                            )
                            prepared += 1
                            continue
                        attachment_blocker = str(
                            prepared_attachment.get("blocker", "")
                        ).strip()
                    else:
                        attachment_blocker = "unsupported_candidate_platform"
                else:
                    attachment_blocker = (
                        "job_specific_resume_attachment_preparer_unavailable"
                        if opportunity is not None
                        else "conversation_not_uniquely_bound_to_opportunity"
                    )
                self.store.update_reply(
                    str(item["reply_id"]),
                    status="needs_user",
                    risk_level="medium",
                    reason=(
                        "岗位专属简历附件尚未达到可执行状态，不能用纯文字冒充附件已发送："
                        + attachment_blocker
                    ),
                    opportunity_id=(
                        opportunity.opportunity_id if opportunity is not None else ""
                    ),
                )
                needs_user += 1
                continue
            if classification in {"salary", "contact", "work_condition"}:
                if opportunity is None:
                    self.store.update_reply(
                        str(item["reply_id"]),
                        status="needs_user",
                        risk_level="medium",
                        reason="无法唯一绑定到当前候选人的具体岗位",
                    )
                    needs_user += 1
                    continue
                reply = sanitize_reply(
                    self._confirmed_preference_reply(
                        classification=classification,
                        message=str(item["trigger_message_text"]),
                    )
                )
                if not reply:
                    self.store.update_reply(
                        str(item["reply_id"]),
                        status="needs_user",
                        risk_level="medium",
                        reason=(
                            "候选人资料中没有当前问题所需的已确认值；"
                            "需要补充事实，不是再次批准发送"
                        ),
                        opportunity_id=opportunity.opportunity_id,
                    )
                    needs_user += 1
                    continue
                quality_failure = self._quality_failure(
                    reply,
                    str(item["trigger_message_text"]),
                )
                shared_risk, shared_reasons = classify_reply_risk(reply)
                disallowed_shared_reasons = tuple(
                    value
                    for value in shared_reasons
                    if not (
                        classification == "salary"
                        and value == "涉及薪资或报价"
                    )
                )
                if quality_failure or disallowed_shared_reasons:
                    self.store.update_reply(
                        str(item["reply_id"]),
                        status="needs_user",
                        risk_level="medium",
                        reason=(
                            quality_failure
                            or "共享回复风险检查未通过："
                            + "；".join(disallowed_shared_reasons)
                        ),
                        reply_text=reply,
                        opportunity_id=opportunity.opportunity_id,
                    )
                    needs_user += 1
                    continue
                self.store.update_reply(
                    str(item["reply_id"]),
                    status="ready_for_automation",
                    risk_level="low",
                    reason="已使用候选人当前确认值并通过沟通质量检查",
                    reply_text=reply,
                    opportunity_id=opportunity.opportunity_id,
                )
                prepared += 1
                continue
            if classification == "deep" and opportunity is not None:
                if self.professional_reply_drafter is None:
                    self.store.update_reply(
                        str(item["reply_id"]),
                        status="needs_user",
                        risk_level="medium",
                        reason=(
                            "消息要求深度技术解释或项目细节，"
                            "当前未配置专业回复模型"
                        ),
                        opportunity_id=opportunity.opportunity_id,
                    )
                    needs_user += 1
                    continue
                try:
                    professional = self.professional_reply_drafter.draft(
                        opportunity_id=opportunity.opportunity_id,
                        message=str(item["trigger_message_text"]),
                        recruiter_name=str(item["recruiter_name"]),
                    )
                except Exception as exc:
                    self.store.update_reply(
                        str(item["reply_id"]),
                        status="needs_user",
                        risk_level="medium",
                        reason=(
                            "专业回复草稿生成失败，未自动发送："
                            + str(exc)[:500]
                        ),
                        opportunity_id=opportunity.opportunity_id,
                    )
                    needs_user += 1
                    continue
                reply = sanitize_reply(
                    str(professional.get("replyText", ""))
                )
                if professional.get("canAnswer") is not True or not reply:
                    missing = professional.get("missingFacts", [])
                    detail = (
                        "；".join(str(value) for value in missing)
                        if isinstance(missing, list)
                        else ""
                    )
                    self.store.update_reply(
                        str(item["reply_id"]),
                        status="needs_user",
                        risk_level="medium",
                        reason=(
                            "候选人事实或企业研究不足，专业回复模型未生成正文"
                            + (f"：{detail}" if detail else "")
                        ),
                        opportunity_id=opportunity.opportunity_id,
                    )
                    needs_user += 1
                    continue
                shared_risk, shared_reasons = classify_reply_risk(reply)
                quality_failure = self._quality_failure(
                    reply,
                    str(item["trigger_message_text"]),
                )
                grounded_for_automation = bool(
                    professional.get("requiresUserReview") is False
                    and professional.get("usedClaimIds")
                    and professional.get("usedResearchEvidenceIds")
                    and shared_risk.value == "low"
                    and not quality_failure
                )
                if (
                    self.allow_grounded_professional_automation
                    and grounded_for_automation
                ):
                    self.store.update_reply(
                        str(item["reply_id"]),
                        status="ready_for_automation",
                        risk_level="low",
                        reason=(
                            "已通过候选人事实、岗位要求、企业证据引用和"
                            "共享回复风险检查"
                        ),
                        reply_text=reply,
                        opportunity_id=opportunity.opportunity_id,
                    )
                    prepared += 1
                    continue
                review_detail = ""
                if shared_reasons:
                    review_detail = "；" + "；".join(shared_reasons)
                if quality_failure:
                    review_detail += "；" + quality_failure
                self.store.update_reply(
                    str(item["reply_id"]),
                    status="needs_user",
                    risk_level="medium",
                    reason=(
                        "已生成企业研究驱动的专业回复草稿；"
                        "尚未满足无人值守专业回复条件"
                        f"{review_detail}"
                    ),
                    reply_text=reply,
                    opportunity_id=opportunity.opportunity_id,
                )
                needs_user += 1
                continue
            if classification not in {"low", "fact"} or opportunity is None:
                self.store.update_reply(
                    str(item["reply_id"]),
                    status="needs_user",
                    risk_level="medium",
                    reason=(
                        reason
                        if opportunity is not None
                        else "无法唯一绑定到当前候选人的具体岗位"
                    ),
                    opportunity_id=(
                        opportunity.opportunity_id if opportunity is not None else ""
                    ),
                )
                needs_user += 1
                continue
            if classification == "fact":
                reply = self._profile_fact_reply(
                    message=str(item["trigger_message_text"]),
                    recruiter_name=str(item["recruiter_name"]),
                )
                if not reply:
                    self.store.update_reply(
                        str(item["reply_id"]),
                        status="needs_user",
                        risk_level="medium",
                        reason="HR询问了履历事实，但候选人资料中没有已确认答案",
                        opportunity_id=opportunity.opportunity_id,
                    )
                    needs_user += 1
                    continue
            else:
                reply = self._low_risk_reply(
                    message=str(item["trigger_message_text"]),
                    recruiter_name=str(item["recruiter_name"]),
                    company_name=opportunity.company_name,
                    job_title=opportunity.job_title,
                )
            reply = sanitize_reply(reply)
            quality_failure = self._quality_failure(
                reply,
                str(item["trigger_message_text"]),
            )
            shared_risk, shared_reasons = classify_reply_risk(reply)
            if quality_failure or shared_risk.value != "low":
                self.store.update_reply(
                    str(item["reply_id"]),
                    status="needs_user",
                    risk_level="medium",
                    reason=(
                        "招聘沟通质量检查或共享回复策略要求修订："
                        + "；".join(
                            value
                            for value in (quality_failure, *shared_reasons)
                            if value
                        )
                    ),
                    opportunity_id=opportunity.opportunity_id,
                )
                needs_user += 1
                continue
            self.store.update_reply(
                str(item["reply_id"]),
                status="ready_for_automation",
                risk_level="low",
                reason=reason,
                reply_text=reply,
                opportunity_id=opportunity.opportunity_id,
            )
            prepared += 1
        return {
            "scanned": len(items),
            "prepared": prepared,
            "needsUser": needs_user,
            "blocked": blocked,
        }


def _bounded_fact(value: str, maximum: int = 360) -> str:
    normalized = " ".join(value.split())
    return normalized if len(normalized) <= maximum else normalized[:maximum] + "…"
