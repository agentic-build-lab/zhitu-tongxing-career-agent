from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import re
from typing import Any, Iterable
from uuid import uuid4

from .candidate_communication_models import (
    COMMUNICATION_KINDS,
    COMMUNICATION_TONES,
    CandidateCommunicationDraft,
    CandidateCommunicationHandoff,
    CandidateCommunicationQueueIntent,
    CandidateCommunicationVersion,
    CandidateLanguageStyleProfile,
    CommunicationContent,
    CommunicationContextBindings,
    CommunicationQualityAudit,
    QUEUE_CONSEQUENCE,
    SENSITIVE_CONFIRMATION_FIELDS,
    message_fingerprint,
    stable_fingerprint,
)
from .candidate_communication_repository import CandidateCommunicationRepository
from .candidate_evidence import CandidateEvidenceService
from .career_models import (
    job_requirements_fingerprint,
    opportunity_source_fingerprint,
    research_evidence_fingerprint,
)
from .career_store import CareerRepository


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _normalized(value: object) -> str:
    return " ".join(str(value or "").split())


def _unique(values: Iterable[str]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(_normalized(item) for item in values if _normalized(item)))


@dataclass(frozen=True, slots=True)
class HrQuestionClassification:
    category: str
    label: str
    fact_required: bool
    required_confirmations: tuple[str, ...] = ()
    substantive: bool = True


@dataclass(frozen=True, slots=True)
class _QuestionRule:
    category: str
    label: str
    patterns: tuple[str, ...]
    fact_required: bool = True
    required_confirmations: tuple[str, ...] = ()
    substantive: bool = True


_QUESTION_RULES = (
    _QuestionRule("salary_expectation", "薪资期望", ("薪资", "薪酬", "期望工资", "salary"), True, ("salary",)),
    _QuestionRule("start_date", "到岗时间", ("到岗", "入职时间", "什么时候入职", "start date"), True, ("time_commitment",)),
    _QuestionRule("interview_schedule", "面试时间", ("面试时间", "几点方便", "约面", "schedule"), True, ("time_commitment",)),
    _QuestionRule("contact_details", "联系方式", ("手机号", "电话", "微信", "邮箱", "联系方式", "contact"), True, ("contact_details",)),
    _QuestionRule("resume_attachment", "简历附件", ("发简历", "简历附件", "附件", "resume file"), True, ("attachment",)),
    _QuestionRule("portfolio_attachment", "作品附件", ("作品集", "代码仓库", "github", "portfolio"), True, ("attachment",)),
    _QuestionRule("identity_material", "身份资料", ("身份证", "护照", "证件", "身份资料", "identity"), True, ("identity_material",)),
    _QuestionRule("current_location", "当前地点", ("目前在哪", "当前城市", "现居", "location"), True, ("location_commitment",)),
    _QuestionRule("relocation", "地点承诺", ("接受异地", "搬到", "迁居", "relocation"), True, ("location_commitment",)),
    _QuestionRule("commute", "通勤承诺", ("通勤", "距离公司", "每天到公司", "commute"), True, ("location_commitment",)),
    _QuestionRule("overtime", "加班安排", ("加班", "996", "大小周", "overtime"), True, ("time_commitment",)),
    _QuestionRule("business_travel", "出差安排", ("出差", "驻场", "travel"), True, ("time_commitment", "location_commitment")),
    _QuestionRule("work_authorization", "工作身份", ("工作许可", "签证", "户籍", "work authorization"), True, ("identity_material",)),
    _QuestionRule("experience_years", "经验年限", ("几年经验", "工作年限", "从业多久", "years of experience")),
    _QuestionRule("project_experience", "项目经历", ("项目经历", "做过什么项目", "项目案例", "project experience")),
    _QuestionRule("skill_depth", "技能深度", ("熟悉", "掌握", "会不会", "技能", "proficient")),
    _QuestionRule("technical_stack", "技术栈", ("技术栈", "框架", "工具", "tech stack")),
    _QuestionRule("architecture_design", "架构设计", ("架构", "系统设计", "如何设计", "architecture")),
    _QuestionRule("debugging", "故障排查", ("排查", "故障", "线上问题", "debug")),
    _QuestionRule("performance_optimization", "性能优化", ("性能", "优化", "延迟", "吞吐", "performance")),
    _QuestionRule("quantified_results", "量化成果", ("指标", "提升多少", "结果", "数据成果", "metric")),
    _QuestionRule("education", "教育背景", ("学历", "学校", "教育背景", "education")),
    _QuestionRule("major", "所学专业", ("专业是什么", "什么专业", "所学专业", "major")),
    _QuestionRule("graduation", "毕业情况", ("毕业时间", "哪年毕业", "应届", "graduation")),
    _QuestionRule("certificate", "证书资质", ("证书", "资质", "认证", "certificate")),
    _QuestionRule("industry_experience", "行业经验", ("行业经验", "做过这个行业", "领域经验", "industry experience")),
    _QuestionRule("leadership", "带队经历", ("带团队", "带过团队", "管理经验", "领导力", "leadership")),
    _QuestionRule("teamwork", "团队协作", ("团队协作", "跨部门", "合作方式", "teamwork")),
    _QuestionRule("conflict_resolution", "冲突处理", ("冲突", "分歧", "意见不一致", "conflict")),
    _QuestionRule("reason_for_leaving", "离职原因", ("离职原因", "为什么离职", "换工作原因", "leaving")),
    _QuestionRule("career_motivation", "求职动机", ("为什么找工作", "为什么现在找工作", "职业规划", "求职动机", "motivation")),
    _QuestionRule("company_interest", "企业兴趣", ("为什么选我们", "为什么选择我们", "了解我们公司", "对我们公司", "our company"), False),
    _QuestionRule("role_interest", "岗位兴趣", ("为什么投", "为什么感兴趣", "岗位感兴趣", "岗位兴趣", "this role"), False),
    _QuestionRule("strengths", "个人优势", ("优势", "为什么适合", "核心竞争力", "strength")),
    _QuestionRule("weaknesses", "待提升项", ("缺点", "短板", "需要提升", "weakness")),
    _QuestionRule("availability_status", "在职状态", ("在职吗", "目前状态", "是否离职", "availability"), True, ("time_commitment",)),
    _QuestionRule("opportunity_interest", "机会意向", ("有兴趣", "考虑机会", "方便聊聊", "interested"), False, (), False),
    _QuestionRule("greeting", "问候", ("你好", "您好", "在吗", "hello", "hi"), False, (), False),
)


_FACT_CATEGORY_CLAIM_TYPES: dict[str, frozenset[str]] = {
    "experience_years": frozenset({"experience"}),
    "education": frozenset({"education"}),
    "major": frozenset({"education"}),
    "graduation": frozenset({"education"}),
    "certificate": frozenset({"certificate", "achievement"}),
    "quantified_results": frozenset({"quantified_result", "achievement"}),
    "project_experience": frozenset({"experience", "responsibility", "achievement"}),
    "skill_depth": frozenset({"skill", "experience", "responsibility"}),
    "technical_stack": frozenset({"skill", "experience", "responsibility"}),
    "architecture_design": frozenset({"skill", "experience", "responsibility", "achievement"}),
    "debugging": frozenset({"skill", "experience", "responsibility", "achievement"}),
    "performance_optimization": frozenset({"skill", "experience", "responsibility", "achievement", "quantified_result"}),
    "industry_experience": frozenset({"experience", "responsibility"}),
    "leadership": frozenset({"experience", "responsibility", "achievement"}),
    "teamwork": frozenset({"experience", "responsibility"}),
    "conflict_resolution": frozenset({"experience", "responsibility"}),
    "reason_for_leaving": frozenset({"experience", "other"}),
    "career_motivation": frozenset({"experience", "other"}),
    "current_location": frozenset({"other"}),
    "relocation": frozenset({"other"}),
    "commute": frozenset({"other"}),
    "salary_expectation": frozenset({"other"}),
    "start_date": frozenset({"other"}),
    "interview_schedule": frozenset({"other"}),
    "contact_details": frozenset({"other"}),
    "resume_attachment": frozenset({"other"}),
    "portfolio_attachment": frozenset({"other"}),
    "identity_material": frozenset({"other"}),
    "work_authorization": frozenset({"other"}),
    "overtime": frozenset({"other"}),
    "business_travel": frozenset({"other"}),
    "availability_status": frozenset({"other"}),
    "strengths": frozenset({"skill", "experience", "responsibility", "achievement", "quantified_result"}),
    "weaknesses": frozenset({"other", "experience"}),
}

_CATEGORY_TYPE_IS_SUFFICIENT = frozenset(
    {
        "experience_years",
        "project_experience",
        "education",
        "major",
        "graduation",
        "certificate",
        "quantified_results",
        "salary_expectation",
        "start_date",
        "interview_schedule",
        "contact_details",
        "resume_attachment",
        "portfolio_attachment",
        "identity_material",
        "work_authorization",
        "current_location",
        "relocation",
        "commute",
        "overtime",
        "business_travel",
        "availability_status",
    }
)


class CandidateCommunicationQualityAuditor:
    """Deterministic checks for canned, redundant and unnatural HR replies."""

    BUILT_IN_TEMPLATES = (
        "您好，感谢您的联系。我对这个岗位很感兴趣，希望进一步沟通。",
        "感谢您给我这次机会，我非常期待加入贵公司并贡献自己的力量。",
        "我已收到您的消息，期待您的回复，谢谢。",
    )
    COURTESY_MARKERS = (
        "感谢您的百忙之中",
        "万分感谢",
        "十分荣幸",
        "非常荣幸",
        "不胜感激",
        "冒昧打扰",
        "敬请",
    )
    ARTIFICIAL_DISCOURSE_MARKERS = (
        "综上所述",
        "这些经历分别体现",
        "不仅体现了",
        "由此可见",
        "赋能贵公司",
        "为贵公司创造价值",
        "与贵公司的岗位需求高度契合",
    )
    PRESSURE_MARKERS = (
        "请尽快回复",
        "务必回复",
        "一直没有收到您的回复",
        "不知道您为什么没有回复",
        "希望您不要错过",
    )

    @staticmethod
    def _characters(value: str) -> str:
        return "".join(ch for ch in value.casefold() if ch.isalnum())

    @classmethod
    def _shingles(cls, value: str, width: int = 3) -> set[str]:
        text = cls._characters(value)
        if not text:
            return set()
        if len(text) <= width:
            return {text}
        return {text[index : index + width] for index in range(len(text) - width + 1)}

    @classmethod
    def _similarity(cls, left: str, right: str) -> float:
        first = cls._shingles(left)
        second = cls._shingles(right)
        if not first or not second:
            return 0.0
        return len(first & second) / len(first | second)

    @classmethod
    def audit(
        cls,
        *,
        body_text: str,
        inbound_message: str,
        approved_templates: Iterable[str] = (),
    ) -> CommunicationQualityAudit:
        candidates = [*cls.BUILT_IN_TEMPLATES, *approved_templates]
        similarities = [cls._similarity(body_text, template) for template in candidates]
        template_similarity = max(similarities, default=0.0)
        matched_index = similarities.index(template_similarity) if similarities else -1
        matched_fingerprint = (
            stable_fingerprint({"template": candidates[matched_index]})
            if matched_index >= 0 and template_similarity > 0
            else ""
        )
        sentences = [
            cls._characters(item)
            for item in re.split(r"[。！？!?；;\n]+", body_text)
            if cls._characters(item)
        ]
        duplicate_count = len(sentences) - len(set(sentences))
        redundancy_score = duplicate_count / max(1, len(sentences))
        if len(sentences) >= 2:
            pair_similarity = max(
                (
                    cls._similarity(sentences[left], sentences[right])
                    for left in range(len(sentences))
                    for right in range(left + 1, len(sentences))
                ),
                default=0.0,
            )
            redundancy_score = max(redundancy_score, pair_similarity)
        excessive_courtesy = sum(
            body_text.count(marker) for marker in cls.COURTESY_MARKERS
        ) >= 2
        mechanical_bullets = len(
            re.findall(r"(?m)^\s*(?:[-*•]|\d+[.)、])\s*", body_text)
        ) >= 2
        question_similarity = cls._similarity(body_text, inbound_message)
        irrelevant_restatement = (
            len(cls._characters(inbound_message)) >= 12
            and question_similarity >= 0.82
        )
        named_salutation = re.search(
            r"^\s*[\u4e00-\u9fff]{1,4}(?:先生|女士|老师)[，,:：]",
            body_text,
        ) is not None
        artificial_discourse_count = sum(
            body_text.count(marker) for marker in cls.ARTIFICIAL_DISCOURSE_MARKERS
        )
        pressure_count = sum(body_text.count(marker) for marker in cls.PRESSURE_MARKERS)
        question_count = len(re.findall(r"[？?]", body_text))
        visible_sentences = [
            item.strip()
            for item in re.split(r"[。！？!?\n]+", body_text)
            if item.strip()
        ]
        longest_sentence = max((len(item) for item in visible_sentences), default=0)
        blockers: list[str] = []
        warnings: list[str] = []
        if template_similarity >= 0.97:
            blockers.append("正文与既有套话或已批准历史过度相似")
        elif template_similarity >= 0.78:
            warnings.append("正文与既有模板相似度偏高")
        if redundancy_score >= 0.75:
            blockers.append("正文存在明显冗余或重复句")
        elif redundancy_score >= 0.45:
            warnings.append("正文有可压缩的重复表达")
        if excessive_courtesy:
            blockers.append("正文存在过度客套")
        if mechanical_bullets:
            blockers.append("正文存在机械分点")
        if irrelevant_restatement:
            blockers.append("正文大段复述 HR 问题而没有新增信息")
        if named_salutation:
            blockers.append("正文使用了未经会话绑定核验的姓名称呼，应统一使用“您好”")
        if artificial_discourse_count >= 2:
            blockers.append("正文存在明显的 AI 式总结或价值拔高话术")
        elif artificial_discourse_count == 1:
            warnings.append("正文含有 AI 式总结话术，建议改成具体项目行为")
        if pressure_count:
            blockers.append("正文含有催促、施压或归责式表达")
        if question_count >= 3:
            blockers.append("正文一次提出过多问题，容易给招聘者造成回复压力")
        elif question_count == 2:
            warnings.append("正文同时提出两个问题，可考虑只保留当前最必要的问题")
        if longest_sentence > 120:
            blockers.append("正文存在过长句，阅读负担和 AI 感较强")
        elif longest_sentence > 80:
            warnings.append("正文存在偏长句，建议拆成两句")
        naturalness = 100
        naturalness -= 20 if template_similarity >= 0.78 else 0
        naturalness -= round(redundancy_score * 30)
        naturalness -= 20 if excessive_courtesy else 0
        naturalness -= 20 if mechanical_bullets else 0
        naturalness -= 20 if irrelevant_restatement else 0
        naturalness -= 20 if named_salutation else 0
        naturalness -= min(20, artificial_discourse_count * 10)
        naturalness -= 20 if pressure_count else 0
        naturalness -= 15 if question_count >= 3 else 0
        naturalness -= 15 if longest_sentence > 120 else 0
        if len(body_text) > 900:
            naturalness -= 10
            warnings.append("正文偏长，招聘沟通中可能不易阅读")
        naturalness = max(0, min(100, naturalness))
        if naturalness < 45:
            blockers.append("正文自然度过低")
        audit = CommunicationQualityAudit(
            template_similarity=template_similarity,
            redundancy_score=redundancy_score,
            excessive_courtesy=excessive_courtesy,
            mechanical_bullets=mechanical_bullets,
            irrelevant_restatement=irrelevant_restatement,
            naturalness_score=naturalness,
            matched_template_fingerprint=matched_fingerprint,
            blockers=_unique(blockers),
            warnings=_unique(warnings),
        )
        audit.validate()
        return audit


class CandidateCommunicationContextBuilder:
    """Build a bounded context whose candidate facts are confirmed atoms only."""

    def __init__(
        self,
        career_repository: CareerRepository,
        communication_repository: CandidateCommunicationRepository,
    ) -> None:
        self.career_repository = career_repository
        self.communication_repository = communication_repository

    def build(
        self,
        *,
        opportunity_id: str,
        inbound_message: str,
        profile_id: str = "primary",
    ) -> dict[str, Any]:
        opportunity = self.career_repository.get_opportunity(opportunity_id.strip())
        if opportunity is None:
            raise ValueError("岗位不存在，无法建立候选人沟通上下文")
        snapshot = CandidateEvidenceService(
            self.career_repository
        ).confirmed_snapshot(profile_id, purpose="recruiter_chat")
        claims: list[dict[str, Any]] = []
        for raw in snapshot.get("claims", []):
            if not isinstance(raw, dict):
                continue
            claims.append(
                {
                    key: value
                    for key, value in raw.items()
                    if key not in {"sourceRef", "technicalStack"}
                }
            )
        claims.sort(key=lambda item: str(item.get("claimId", "")))
        requirements = sorted(
            self.career_repository.list_job_requirements(opportunity.opportunity_id),
            key=lambda item: item.requirement_id,
        )
        research = sorted(
            self.career_repository.list_research_evidence_context(
                opportunity.opportunity_id
            ),
            key=lambda item: item.evidence_id,
        )
        style = self.communication_repository.build_style_profile(profile_id)
        facts_fingerprint = str(snapshot.get("fingerprint", ""))
        opportunity_fingerprint = opportunity_source_fingerprint(opportunity)
        requirements_fingerprint_value = job_requirements_fingerprint(requirements)
        research_fingerprint_value = research_evidence_fingerprint(research)
        inbound_fingerprint = message_fingerprint(inbound_message)
        analysis_payload = {
            "contractVersion": "candidate_communication_v19",
            "profileId": profile_id,
            "candidateFactsFingerprint": facts_fingerprint,
            "opportunitySourceFingerprint": opportunity_fingerprint,
            "requirementsFingerprint": requirements_fingerprint_value,
            "researchEvidenceFingerprint": research_fingerprint_value,
            "styleProfileFingerprint": style.fingerprint,
            "inboundMessageFingerprint": inbound_fingerprint,
        }
        bindings = CommunicationContextBindings(
            candidate_facts_fingerprint=facts_fingerprint,
            opportunity_source_fingerprint=opportunity_fingerprint,
            requirements_fingerprint=requirements_fingerprint_value,
            research_evidence_fingerprint=research_fingerprint_value,
            style_profile_fingerprint=style.fingerprint,
            inbound_message_fingerprint=inbound_fingerprint,
            analysis_context_fingerprint=stable_fingerprint(analysis_payload),
        )
        bindings.validate()
        return {
            "contractVersion": "candidate_communication_v19",
            "candidateFactsPolicy": (
                "候选人经历只来自 recruiter_chat 用途下已确认的原子声明；"
                "JD、企业证据、HR 问题和假设均不能证明候选人经历。"
            ),
            "candidateFacts": {
                "profileId": profile_id,
                "fingerprint": facts_fingerprint,
                "claims": claims,
            },
            "opportunity": {
                "opportunityId": opportunity.opportunity_id,
                "companyName": opportunity.company_name,
                "jobTitle": opportunity.job_title,
                "city": opportunity.city,
                "jdText": opportunity.jd_text,
                "roleResponsibilities": opportunity.role_responsibilities,
            },
            "jobRequirements": [asdict(item) for item in requirements],
            "researchEvidence": [asdict(item) for item in research],
            "styleProfile": style.to_dict(),
            "bindings": bindings,
            "externalWrite": False,
        }


class CandidateCommunicationCenterService:
    """Prepare and approve candidate HR replies without performing a send."""

    def __init__(self, career_repository: CareerRepository) -> None:
        self.career_repository = career_repository
        self.repository = CandidateCommunicationRepository(career_repository)
        self.context_builder = CandidateCommunicationContextBuilder(
            career_repository,
            self.repository,
        )

    @staticmethod
    def classify_question(message: str) -> HrQuestionClassification:
        normalized = _normalized(message).casefold()
        if not normalized:
            raise ValueError("HR 消息不能为空")
        for rule in _QUESTION_RULES:
            if any(pattern.casefold() in normalized for pattern in rule.patterns):
                return HrQuestionClassification(
                    category=rule.category,
                    label=rule.label,
                    fact_required=rule.fact_required,
                    required_confirmations=rule.required_confirmations,
                    substantive=rule.substantive,
                )
        return HrQuestionClassification(
            category="other_question",
            label="其他问题",
            fact_required=True,
            substantive=True,
        )

    @staticmethod
    def _claims(context: dict[str, Any]) -> dict[str, dict[str, Any]]:
        raw = context.get("candidateFacts", {})
        values = raw.get("claims", []) if isinstance(raw, dict) else []
        return {
            str(item.get("claimId", "")): item
            for item in values
            if isinstance(item, dict) and str(item.get("claimId", "")).strip()
        }

    @staticmethod
    def _research(context: dict[str, Any]) -> dict[str, dict[str, Any]]:
        values = context.get("researchEvidence", [])
        return {
            str(item.get("evidence_id", "")): item
            for item in values
            if isinstance(item, dict) and str(item.get("evidence_id", "")).strip()
        } if isinstance(values, list) else {}

    @staticmethod
    def _requirements(context: dict[str, Any]) -> dict[str, dict[str, Any]]:
        values = context.get("jobRequirements", [])
        return {
            str(item.get("requirement_id", "")): item
            for item in values
            if isinstance(item, dict) and str(item.get("requirement_id", "")).strip()
        } if isinstance(values, list) else {}

    @staticmethod
    def _claim_score(
        claim: dict[str, Any],
        *,
        question: str,
        category: str,
    ) -> int:
        claim_type = str(claim.get("claimType", ""))
        allowed_types = _FACT_CATEGORY_CLAIM_TYPES.get(category)
        if allowed_types is not None and claim_type not in allowed_types:
            return -100
        haystack = " ".join(
            [
                str(claim.get("statement", "")),
                str(claim.get("canonicalName", "")),
                *map(str, claim.get("skills", [])),
                *map(str, claim.get("tags", [])),
            ]
        ).casefold()
        score = 2 if category in _CATEGORY_TYPE_IS_SUFFICIENT else 0
        normalized_question = question.casefold()
        tokens = [
            token
            for token in re.findall(r"[a-z0-9+#.]{2,}", normalized_question)
        ]
        chinese_runs = re.findall(r"[\u4e00-\u9fff]{2,}", normalized_question)
        for run in chinese_runs:
            tokens.extend(
                run[index : index + width]
                for width in (2, 3, 4)
                for index in range(max(0, len(run) - width + 1))
            )
        score += sum(3 for token in tokens if token in haystack)
        return score

    def _select_claims(
        self,
        *,
        context: dict[str, Any],
        classification: HrQuestionClassification,
        question: str,
        selected_ids: Iterable[str] | None,
        allow_sensitive_content: bool,
    ) -> list[dict[str, Any]]:
        claims = self._claims(context)
        if selected_ids is not None:
            ids = _unique(selected_ids)
            unknown = sorted(set(ids) - set(claims))
            if unknown:
                raise ValueError(
                    "候选人声明不是当前 recruiter_chat 用途下已确认的原子事实："
                    + "、".join(unknown[:5])
                )
            selected = [claims[item] for item in ids]
            allowed_types = _FACT_CATEGORY_CLAIM_TYPES.get(
                classification.category
            )
            if allowed_types is not None:
                invalid = [
                    str(item.get("claimId", ""))
                    for item in selected
                    if str(item.get("claimType", "")) not in allowed_types
                ]
                if invalid:
                    raise ValueError(
                        "所选原子声明类型不能回答当前 HR 问题："
                        + "、".join(invalid[:5])
                    )
        else:
            ranked = sorted(
                claims.values(),
                key=lambda item: (
                    -self._claim_score(
                        item,
                        question=question,
                        category=classification.category,
                    ),
                    str(item.get("claimId", "")),
                ),
            )
            selected = [
                item
                for item in ranked
                if self._claim_score(
                    item,
                    question=question,
                    category=classification.category,
                ) > 0
            ][:2]
        if classification.required_confirmations and not allow_sensitive_content:
            return []
        if classification.required_confirmations and selected:
            provenance_markers = {
                _normalized(marker).casefold()
                for item in selected
                for marker in (
                    str(item.get("canonicalName", "")),
                    *map(str, item.get("tags", [])),
                )
                if _normalized(marker)
            }
            missing_markers = sorted(
                set(classification.required_confirmations) - provenance_markers
            )
            if missing_markers:
                raise ValueError(
                    "敏感原子声明缺少与本人确认项一致的用途标签："
                    + "、".join(missing_markers)
                )
        if not classification.fact_required and selected_ids is None:
            return []
        style = context.get("styleProfile", {})
        maximum = 1 if int(style.get("averageLength", 180)) < 160 else 2
        return selected[:maximum]

    def _select_research(
        self,
        *,
        context: dict[str, Any],
        selected_ids: Iterable[str] | None,
    ) -> list[dict[str, Any]]:
        evidence = self._research(context)
        if selected_ids is not None:
            ids = _unique(selected_ids)
            unknown = sorted(set(ids) - set(evidence))
            if unknown:
                raise ValueError(
                    "企业证据不属于当前岗位上下文：" + "、".join(unknown[:5])
                )
            selected = [evidence[item] for item in ids]
        else:
            selected = sorted(
                evidence.values(),
                key=lambda item: (
                    0 if item.get("claim_type") == "verified_fact" else 1,
                    -int(item.get("confidence", 0)),
                    str(item.get("evidence_id", "")),
                ),
            )
        safe = [
            item
            for item in selected
            if item.get("claim_type") in {"verified_fact", "reported_claim"}
            and str(item.get("source_url", "")).startswith(("http://", "https://"))
            and str(item.get("summary", "")).strip()
        ]
        if selected_ids is not None and len(safe) != len(selected):
            raise ValueError("待发送正文只能引用有来源的已核实事实或公开资料说法")
        return safe[:1]

    @staticmethod
    def _select_requirements(
        context: dict[str, Any],
        question: str,
    ) -> tuple[str, ...]:
        requirements = CandidateCommunicationCenterService._requirements(context)
        normalized = question.casefold()
        scored: list[tuple[int, str]] = []
        for requirement_id, item in requirements.items():
            text = " ".join(
                (
                    str(item.get("canonical_name", "")),
                    str(item.get("requirement_text", "")),
                )
            ).casefold()
            tokens = [
                token
                for token in re.split(r"[^0-9a-zA-Z\u4e00-\u9fff+#.]+", normalized)
                if len(token) >= 2
            ]
            score = sum(1 for token in tokens if token in text)
            if score:
                scored.append((score, requirement_id))
        return tuple(
            item[1]
            for item in sorted(scored, key=lambda item: (-item[0], item[1]))[:5]
        )

    @staticmethod
    def _safe_user_phrase(value: str, *, label: str, maximum: int) -> str:
        text = _normalized(value)
        if not text:
            raise ValueError(f"{label}不能为空")
        if len(text) > maximum:
            raise ValueError(f"{label}不能超过{maximum}个字符")
        if re.search(r"(?m)^\s*(?:[-*•]|\d+[.)、])\s*", text):
            raise ValueError(f"{label}不能使用机械分点")
        if re.search(r"\d", text) or re.search(
            r"(?:年经验|学历|毕业|证书|薪资|电话|手机|邮箱|微信|住在|现居|到岗|入职|负责|主导|做过|熟悉|掌握|拥有)",
            text,
        ):
            raise ValueError(
                f"{label}不能自由新增候选人事实；请改为选择已确认原子声明"
            )
        without_safe_intentions = re.sub(
            r"我(?:(?:先|会|想|希望|需要|可以|愿意)(?:直接)?(?:说明|补充|了解|确认|核对|回应|展开|请教|进一步说明)|(?:补充|说明|展开|确认|核对|回应))",
            "",
            text,
        )
        if "我" in without_safe_intentions:
            raise ValueError(
                f"{label}含有未绑定的第一人称陈述；候选人事实必须通过原子声明选择"
            )
        return text

    @staticmethod
    def _direct_response(
        *,
        tone: str,
        classification: HrQuestionClassification,
        has_claims: bool,
        has_greeting: bool,
    ) -> str:
        greeting = "您好，" if has_greeting else ""
        if classification.required_confirmations and not has_claims:
            return greeting + "这项信息需要我本人核对并确认后再准确回复。"
        if classification.fact_required and not has_claims:
            return greeting + "这个问题涉及我的具体经历，我需要先核对后再准确回复。"
        if tone == "professional_technical":
            return greeting + "可以。我先直接回应，再说明与岗位最相关的技术证据。"
        if tone == "traditional_industry_intelligent":
            return greeting + "可以。我先回应关键信息，再结合实际业务场景说明。"
        return greeting + "可以，我直接说明与这个问题最相关的信息。"

    @staticmethod
    def _company_connection(
        research: list[dict[str, Any]],
        *,
        communication_kind: str,
    ) -> str:
        if communication_kind == "initial_outreach":
            return (
                "我会用一项已确认的项目行为和可复核结果说明我能承担的工作，"
                "并把进一步交流落到一个使用公开或脱敏材料的小型验证上。"
            )
        if not research:
            return "我希望先了解岗位当前最关键的业务场景，再给出更贴近实际的回应。"
        item = research[0]
        summary = _normalized(item.get("summary", ""))[:240]
        if item.get("claim_type") == "verified_fact":
            return f"结合贵司公开来源中的“{summary}”，我会围绕岗位实际场景进一步说明。"
        return f"公开资料提到“{summary}”，我想进一步了解这一方向与岗位日常工作的连接。"

    @staticmethod
    def _light_question(kind: str) -> str:
        if kind == "initial_outreach":
            return "如果方向合适，我可以先提交这个小型验证吗？"
        return "如果方便，您更希望我进一步展开哪一部分？"

    @staticmethod
    def _handoff_labels(
        classification: HrQuestionClassification,
    ) -> tuple[tuple[str, ...], tuple[str, ...]]:
        if not classification.substantive:
            return (), ()
        return (
            (f"HR 新问题候选要求：{classification.label}",),
            (f"面试学习候选项：准备{classification.label}的事实化回答",),
        )

    def _build_content(
        self,
        *,
        context: dict[str, Any],
        inbound_message: str,
        classification: HrQuestionClassification,
        tone: str,
        communication_kind: str,
        selected_candidate_claim_ids: Iterable[str] | None,
        selected_research_evidence_ids: Iterable[str] | None,
        pending_hypotheses: Iterable[str],
        confirmed_sensitive_fields: Iterable[str],
        user_direct_response: str = "",
        user_light_question: str = "",
        allow_sensitive_content: bool = False,
    ) -> CommunicationContent:
        if tone not in COMMUNICATION_TONES:
            raise ValueError("沟通语气无效")
        if communication_kind not in COMMUNICATION_KINDS:
            raise ValueError("沟通类型无效")
        confirmed = _unique(confirmed_sensitive_fields)
        if any(value not in SENSITIVE_CONFIRMATION_FIELDS for value in confirmed):
            raise ValueError("本人确认项类型无效")
        required = classification.required_confirmations
        if allow_sensitive_content and not set(required).issubset(confirmed):
            raise ValueError("敏感信息进入正文前必须先由本人逐项确认")
        claims = self._select_claims(
            context=context,
            classification=classification,
            question=inbound_message,
            selected_ids=selected_candidate_claim_ids,
            allow_sensitive_content=allow_sensitive_content,
        )
        research = self._select_research(
            context=context,
            selected_ids=selected_research_evidence_ids,
        )
        style = context.get("styleProfile", {})
        has_greeting = float(style.get("greetingRate", 1.0)) >= 0.25
        direct = (
            self._safe_user_phrase(
                user_direct_response,
                label="用户编辑的直接回应",
                maximum=500,
            )
            if user_direct_response
            else self._direct_response(
                tone=tone,
                classification=classification,
                has_claims=bool(claims),
                has_greeting=has_greeting,
            )
        )
        question = (
            self._safe_user_phrase(
                user_light_question,
                label="用户编辑的轻量提问",
                maximum=300,
            )
            if user_light_question
            else self._light_question(communication_kind)
        )
        if not question.endswith(("?", "？")):
            raise ValueError("用户编辑的轻量提问必须保留问号")
        related_evidence = tuple(
            _normalized(item.get("statement", "")) for item in claims
        )
        claim_ids = tuple(str(item.get("claimId", "")) for item in claims)
        requirement_handoffs, learning_handoffs = self._handoff_labels(classification)
        missing: list[str] = []
        if classification.fact_required and not claims:
            if classification.required_confirmations:
                missing.append(f"{classification.label}待本人核对并确认")
            else:
                missing.append(
                    f"缺少可用于招聘沟通的已确认原子声明：{classification.label}"
                )
        if not research:
            missing.append("缺少可引用的企业研究证据")
        content = CommunicationContent(
            direct_response=direct,
            related_evidence=related_evidence,
            company_connection=self._company_connection(
                research,
                communication_kind=communication_kind,
            ),
            light_question=question,
            candidate_claim_ids=claim_ids,
            research_evidence_ids=tuple(
                str(item.get("evidence_id", "")) for item in research
            ),
            requirement_ids=self._select_requirements(context, inbound_message),
            missing_facts=_unique(missing),
            pending_hypotheses=_unique(pending_hypotheses),
            requirement_handoffs=requirement_handoffs,
            learning_handoffs=learning_handoffs,
            required_confirmations=required,
            confirmed_sensitive_fields=confirmed,
        )
        content.validate()
        return content

    @staticmethod
    def _bindings(context: dict[str, Any]) -> CommunicationContextBindings:
        value = context.get("bindings")
        if not isinstance(value, CommunicationContextBindings):
            raise RuntimeError("候选人沟通上下文缺少正式绑定")
        value.validate()
        return value

    def _version(
        self,
        *,
        draft_id: str,
        version_number: int,
        parent_version_id: str,
        change_kind: str,
        created_by: str,
        tone: str,
        content: CommunicationContent,
        context: dict[str, Any],
        inbound_message: str,
        now: str,
    ) -> CandidateCommunicationVersion:
        audit = CandidateCommunicationQualityAuditor.audit(
            body_text=content.body_text,
            inbound_message=inbound_message,
            approved_templates=self.repository.approved_body_templates(),
        )
        version = CandidateCommunicationVersion(
            version_id=f"communication_version_{uuid4().hex}",
            draft_id=draft_id,
            version_number=version_number,
            parent_version_id=parent_version_id,
            change_kind=change_kind,
            tone=tone,
            content=content,
            bindings=self._bindings(context),
            quality_audit=audit,
            content_fingerprint=content.content_fingerprint,
            created_by=created_by,
            created_at=now,
        )
        version.validate()
        return version

    def _handoffs(
        self,
        *,
        draft_id: str,
        classification: HrQuestionClassification,
        source_message_fingerprint: str,
        now: str,
    ) -> tuple[CandidateCommunicationHandoff, ...]:
        if not classification.substantive:
            return ()
        common = {
            "draft_id": draft_id,
            "source_message_fingerprint": source_message_fingerprint,
            "status": "proposed",
            "candidate_fact": False,
            "external_write": False,
            "created_at": now,
        }
        return (
            CandidateCommunicationHandoff(
                handoff_id=f"communication_handoff_{uuid4().hex}",
                handoff_kind="requirement",
                topic=classification.label,
                detail=(
                    "将本条 HR 新问题作为岗位要求候选项复核；它不是候选人事实。"
                ),
                **common,
            ),
            CandidateCommunicationHandoff(
                handoff_id=f"communication_handoff_{uuid4().hex}",
                handoff_kind="learning",
                topic=classification.label,
                detail=(
                    "将本条 HR 新问题作为面试学习候选项复核；不得据此声称候选人已经掌握。"
                ),
                **common,
            ),
        )

    def create_draft(
        self,
        *,
        opportunity_id: str,
        conversation_key: str,
        inbound_message_id: str,
        inbound_message: str,
        inbound_received_at: str,
        tone: str = "concise_direct",
        communication_kind: str = "hr_reply",
        profile_id: str = "primary",
        selected_candidate_claim_ids: Iterable[str] | None = None,
        selected_research_evidence_ids: Iterable[str] | None = None,
        pending_hypotheses: Iterable[str] = (),
    ) -> dict[str, Any]:
        message = _normalized(inbound_message)
        if not message:
            raise ValueError("HR 消息不能为空")
        if not _normalized(conversation_key) or not _normalized(inbound_message_id):
            raise ValueError("会话和 HR 消息必须精确绑定")
        now = _utc_now()
        received_at = _normalized(inbound_received_at) or now
        classification = self.classify_question(message)
        context = self.context_builder.build(
            opportunity_id=opportunity_id,
            inbound_message=message,
            profile_id=profile_id,
        )
        content = self._build_content(
            context=context,
            inbound_message=message,
            classification=classification,
            tone=tone,
            communication_kind=communication_kind,
            selected_candidate_claim_ids=selected_candidate_claim_ids,
            selected_research_evidence_ids=selected_research_evidence_ids,
            pending_hypotheses=pending_hypotheses,
            confirmed_sensitive_fields=(),
        )
        draft_id = f"communication_draft_{uuid4().hex}"
        version = self._version(
            draft_id=draft_id,
            version_number=1,
            parent_version_id="",
            change_kind="generated",
            created_by="system",
            tone=tone,
            content=content,
            context=context,
            inbound_message=message,
            now=now,
        )
        draft = CandidateCommunicationDraft(
            draft_id=draft_id,
            profile_id=profile_id,
            opportunity_id=opportunity_id,
            conversation_key=_normalized(conversation_key),
            inbound_message_id=_normalized(inbound_message_id),
            inbound_message_fingerprint=version.bindings.inbound_message_fingerprint,
            inbound_received_at=received_at,
            question_category=classification.category,
            communication_kind=communication_kind,
            status="local_draft",
            current_version_id=version.version_id,
            revision=1,
            created_at=now,
            updated_at=now,
        )
        handoffs = self._handoffs(
            draft_id=draft_id,
            classification=classification,
            source_message_fingerprint=version.bindings.inbound_message_fingerprint,
            now=now,
        )
        self.repository.create_draft(draft, version, handoffs=handoffs)
        return self.repository.audit_projection(draft_id)

    def regenerate_draft(
        self,
        *,
        draft_id: str,
        expected_revision: int,
        inbound_message: str,
        tone: str,
        selected_candidate_claim_ids: Iterable[str] | None = None,
        selected_research_evidence_ids: Iterable[str] | None = None,
        pending_hypotheses: Iterable[str] = (),
    ) -> dict[str, Any]:
        draft = self.repository.get_draft(draft_id)
        current = self.repository.get_current_version(draft_id)
        if draft is None or current is None:
            raise ValueError("沟通草稿不存在")
        message = _normalized(inbound_message)
        if message_fingerprint(message) != draft.inbound_message_fingerprint:
            raise ValueError("HR 消息已变化，不能把旧草稿挂到新消息上")
        classification = self.classify_question(message)
        if classification.category != draft.question_category:
            raise ValueError("HR 问题类别与草稿绑定不一致")
        context = self.context_builder.build(
            opportunity_id=draft.opportunity_id,
            inbound_message=message,
            profile_id=draft.profile_id,
        )
        content = self._build_content(
            context=context,
            inbound_message=message,
            classification=classification,
            tone=tone,
            communication_kind=draft.communication_kind,
            selected_candidate_claim_ids=selected_candidate_claim_ids,
            selected_research_evidence_ids=selected_research_evidence_ids,
            pending_hypotheses=pending_hypotheses,
            confirmed_sensitive_fields=(),
        )
        now = _utc_now()
        version = self._version(
            draft_id=draft.draft_id,
            version_number=current.version_number + 1,
            parent_version_id=current.version_id,
            change_kind="regenerated",
            created_by="system",
            tone=tone,
            content=content,
            context=context,
            inbound_message=message,
            now=now,
        )
        self.repository.append_version(version, expected_revision=expected_revision)
        return self.repository.audit_projection(draft_id)

    def user_edit_draft(
        self,
        *,
        draft_id: str,
        expected_revision: int,
        inbound_message: str,
        tone: str,
        direct_response: str,
        light_question: str,
        selected_candidate_claim_ids: Iterable[str],
        selected_research_evidence_ids: Iterable[str],
        confirmed_sensitive_fields: Iterable[str] = (),
        pending_hypotheses: Iterable[str] = (),
    ) -> dict[str, Any]:
        draft = self.repository.get_draft(draft_id)
        current = self.repository.get_current_version(draft_id)
        if draft is None or current is None:
            raise ValueError("沟通草稿不存在")
        message = _normalized(inbound_message)
        if message_fingerprint(message) != draft.inbound_message_fingerprint:
            raise ValueError("HR 消息已变化，请基于新消息创建草稿")
        classification = self.classify_question(message)
        context = self.context_builder.build(
            opportunity_id=draft.opportunity_id,
            inbound_message=message,
            profile_id=draft.profile_id,
        )
        content = self._build_content(
            context=context,
            inbound_message=message,
            classification=classification,
            tone=tone,
            communication_kind=draft.communication_kind,
            selected_candidate_claim_ids=selected_candidate_claim_ids,
            selected_research_evidence_ids=selected_research_evidence_ids,
            pending_hypotheses=pending_hypotheses,
            confirmed_sensitive_fields=confirmed_sensitive_fields,
            user_direct_response=direct_response,
            user_light_question=light_question,
            allow_sensitive_content=True,
        )
        now = _utc_now()
        version = self._version(
            draft_id=draft.draft_id,
            version_number=current.version_number + 1,
            parent_version_id=current.version_id,
            change_kind="user_edit",
            created_by="user",
            tone=tone,
            content=content,
            context=context,
            inbound_message=message,
            now=now,
        )
        self.repository.append_version(version, expected_revision=expected_revision)
        return self.repository.audit_projection(draft_id)

    def approve_for_queue(
        self,
        *,
        draft_id: str,
        expected_revision: int,
        inbound_message: str,
        expected_content_fingerprint: str,
        expected_candidate_facts_fingerprint: str,
        expected_opportunity_source_fingerprint: str,
        expected_analysis_context_fingerprint: str,
        expected_inbound_message_fingerprint: str,
        confirmed_sensitive_fields: Iterable[str],
        actor: str = "user",
    ) -> dict[str, Any]:
        if actor != "user":
            raise ValueError("批准入队必须由本人执行")
        draft = self.repository.get_draft(draft_id)
        version = self.repository.get_current_version(draft_id)
        if draft is None or version is None:
            raise ValueError("沟通草稿不存在")
        if draft.revision != expected_revision:
            raise ValueError("沟通草稿已更新，请刷新后重试")
        expected_pairs = (
            (expected_content_fingerprint, version.content_fingerprint, "正文"),
            (
                expected_candidate_facts_fingerprint,
                version.bindings.candidate_facts_fingerprint,
                "候选人事实",
            ),
            (
                expected_opportunity_source_fingerprint,
                version.bindings.opportunity_source_fingerprint,
                "岗位",
            ),
            (
                expected_analysis_context_fingerprint,
                version.bindings.analysis_context_fingerprint,
                "分析上下文",
            ),
            (
                expected_inbound_message_fingerprint,
                version.bindings.inbound_message_fingerprint,
                "HR 消息",
            ),
        )
        for expected, current, label in expected_pairs:
            if expected != current:
                raise ValueError(f"批准入队的{label}指纹不一致")
        message = _normalized(inbound_message)
        if message_fingerprint(message) != expected_inbound_message_fingerprint:
            raise ValueError("HR 消息内容与批准指纹不一致")
        current_context = self.context_builder.build(
            opportunity_id=draft.opportunity_id,
            inbound_message=message,
            profile_id=draft.profile_id,
        )
        current_bindings = self._bindings(current_context)
        for expected, current, label in (
            (
                version.bindings.candidate_facts_fingerprint,
                current_bindings.candidate_facts_fingerprint,
                "候选人事实",
            ),
            (
                version.bindings.opportunity_source_fingerprint,
                current_bindings.opportunity_source_fingerprint,
                "岗位",
            ),
            (
                version.bindings.analysis_context_fingerprint,
                current_bindings.analysis_context_fingerprint,
                "分析上下文",
            ),
            (
                version.bindings.inbound_message_fingerprint,
                current_bindings.inbound_message_fingerprint,
                "HR 消息",
            ),
        ):
            if expected != current:
                raise ValueError(f"{label}已变化，请重生成并重新审阅")
        current_claims = self._claims(current_context)
        for claim_id, statement in zip(
            version.content.candidate_claim_ids,
            version.content.related_evidence,
            strict=True,
        ):
            claim = current_claims.get(claim_id)
            if claim is None or _normalized(claim.get("statement", "")) != statement:
                raise ValueError("候选人原子声明已变化，请重生成并重新审阅")
        current_research = self._research(current_context)
        if any(
            evidence_id not in current_research
            or current_research[evidence_id].get("claim_type")
            not in {"verified_fact", "reported_claim"}
            for evidence_id in version.content.research_evidence_ids
        ):
            raise ValueError("企业证据已变化，请重生成并重新审阅")
        confirmed = _unique(confirmed_sensitive_fields)
        if confirmed != version.content.confirmed_sensitive_fields:
            raise ValueError("本人确认项必须与当前已审阅版本精确一致")
        if not set(version.content.required_confirmations).issubset(confirmed):
            raise ValueError("敏感承诺尚未全部由本人确认")
        intent = CandidateCommunicationQueueIntent(
            queue_intent_id=f"communication_queue_{uuid4().hex}",
            draft_id=draft.draft_id,
            version_id=version.version_id,
            approved_by="user",
            status="awaiting_unified_executor",
            content_fingerprint=version.content_fingerprint,
            candidate_facts_fingerprint=version.bindings.candidate_facts_fingerprint,
            opportunity_source_fingerprint=version.bindings.opportunity_source_fingerprint,
            analysis_context_fingerprint=version.bindings.analysis_context_fingerprint,
            inbound_message_fingerprint=version.bindings.inbound_message_fingerprint,
            confirmed_sensitive_fields=confirmed,
            consequence=QUEUE_CONSEQUENCE,
            external_write=False,
            created_at=_utc_now(),
        )
        self.repository.approve_for_queue(intent, expected_revision=expected_revision)
        return self.repository.audit_projection(draft_id)

    def add_user_style_sample(
        self,
        sample_text: str,
        *,
        profile_id: str = "primary",
        actor: str = "user",
    ) -> dict[str, Any]:
        sample = self.repository.add_user_style_sample(
            profile_id=profile_id,
            sample_text=sample_text,
            actor=actor,
        )
        profile = self.repository.build_style_profile(profile_id)
        return {
            "sampleId": sample.sample_id,
            "sourceKind": sample.source_kind,
            "profile": profile.to_dict(),
            "externalWrite": False,
        }

    @staticmethod
    def state_chain() -> dict[str, Any]:
        return {
            "localDraft": {
                "label": "保存草稿",
                "consequence": "只在本地保存，不进入执行队列，不发送消息。",
            },
            "approvedForQueue": {
                "label": "批准入队",
                "consequence": QUEUE_CONSEQUENCE,
            },
            "realSend": {
                "label": "真实发送",
                "consequence": (
                    "不属于本服务能力；必须由统一运行器在外部执行、HR 专用开关和发送前校验全部通过后执行。"
                ),
            },
            "runtimeEnabled": False,
            "externalExecutionEnabled": False,
            "hrSendEnabled": False,
            "externalWrite": False,
        }
