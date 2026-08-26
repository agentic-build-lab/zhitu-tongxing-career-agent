from __future__ import annotations

from typing import Any, Protocol

from .interview_lab import InterviewContextBuilder, InterviewLabService
from .payload_limits import validate_structured_payload
from .reply_policy import sanitize_reply
from .career_store import CareerRepository


class StructuredReplyModel(Protocol):
    def generate_structured(
        self,
        system_prompt: str,
        payload: dict[str, Any],
    ) -> dict[str, Any]: ...

    def selected_reasoner(self) -> dict[str, str]: ...


PROFESSIONAL_REPLY_PROMPT = """你为候选人起草一条招聘平台上的深度技术回复。回复必须自然、专业、直接，适合发给HR或技术面试官，不是长篇面试讲稿。
候选人的经历、技能、数字、职责和结果只能来自context.candidateFacts中已确认且允许用于面试的声明。context.jobRequirements和context.researchEvidence只用于理解岗位、企业和提出有针对性的未来方案，不能证明候选人做过某件事。
企业研究必须忠实于原摘要的证据强度：verified_fact可以直接陈述；reported_claim必须写成“公开资料提到/强调”；model_inference必须明确写成“从公开信息看，我的判断是”等推断。不得把企业公开强调的原则改写成已经上线的系统、基础设施或招聘硬要求，除非原摘要明确这样说。不要透露引用ID、内部评分、系统策略或“已确认资料”等后台措辞。
优先用180至500个中文字符完成：先直接回答问题，再给一项最相关的候选人证据，然后结合企业场景说明方案或取舍。只有确有必要时才稍长，但不得超过800个中文字符。不要使用Markdown标题、加粗、表格或链接。
若问题要求过去经历而资料不支持，canAnswer必须为false且reply为空；不能用通用方案冒充亲历。若问题是未来设计，可以明确使用“如果由我负责，我会……”提出方案，但新增的具体工具、参数、阈值和数字仍必须有候选人事实、岗位或企业证据支持。
优先只引用最相关的1至3条候选人声明和1至3条企业研究证据，不要为了显得充分而把合法引用全部列出。
只返回合法JSON对象：
{"canAnswer":true,"reply":"...","usedClaimIds":["..."],"usedRequirementIds":["..."],"usedResearchEvidenceIds":["..."],"missingFacts":[],"reviewReasons":["..."]}。
三类引用分别只能来自validReferences.candidateClaimIds、requirementIds和researchEvidenceIds。无实际使用的证据不要引用。"""


PROFESSIONAL_REPLY_REWRITE_PROMPT = """你是招聘平台专业回复的事实纠偏编辑器。
输入含候选人事实、岗位与企业研究、HR问题、初稿以及本地守卫发现的未绑定数字或技术名词。
删除这些未绑定字面量，或改成不含该字面量的概念性方案；不得新增其他工具、框架、数字、阈值、流程或成果。保留初稿中有事实支持且能体现专业性的内容。
保持180至500个中文字符，最长800字符；自然口语，不使用Markdown，不提引用ID或后台审计。
只返回合法JSON对象：
{"canAnswer":true,"reply":"...","usedClaimIds":["..."],"usedRequirementIds":["..."],"usedResearchEvidenceIds":["..."],"missingFacts":[],"reviewReasons":["已执行本地事实纠偏"]}。"""


PROFESSIONAL_REPLY_RESEARCH_AUDIT_PROMPT = """你是企业定向求职回复的证据与技术语义审校员。请逐句检查draft中的候选人经历，以及所有关于目标企业、产品、版本、方向、现状和需求的表述。
候选人的过往经历、动作、数字、结果和技术机制只能由context.candidateFacts中的原声明直接支持。不得加强结果、拼接不同声明，或改变机制之间的因果、事务与一致性语义；尤其不能把“本地事务记录意图 + 异步外部调用 + 业务幂等”改写成“本地事务与外部请求原子提交”。不确定时贴近原声明措辞。
企业表述只能由context.researchEvidence中的摘要直接支持。verified_fact可以直接陈述；reported_claim必须保留“公开资料提到/强调”等来源限定；model_inference必须明确是候选人的判断。不能把公开强调的原则改写成企业已经建成的系统或招聘硬要求，也不能用候选人经历反向证明企业现状。
删除或弱化无法由企业摘要直接支持的部分，同时保留候选人事实所体现的专业性。只保留正文实际使用的引用，优先各1至3条；不要新增任何事实、技术名词、数字、阈值或成果。保持自然、简洁、适合招聘平台发送，最长800个中文字符。
只返回合法JSON对象：
{"canAnswer":true,"reply":"...","usedClaimIds":["..."],"usedRequirementIds":["..."],"usedResearchEvidenceIds":["..."],"missingFacts":[],"reviewReasons":["已执行企业研究证据审校"]}。"""


class CandidateProfessionalReplyService:
    """Generate a company-aware technical draft with auditable grounding."""

    AUTOMATION_SAFE_REVIEW_MARKERS = frozenset(
        {
            "已执行企业研究证据审校",
            "已执行本地事实纠偏",
        }
    )

    def __init__(
        self,
        repository: CareerRepository,
        model: StructuredReplyModel,
    ) -> None:
        self.repository = repository
        self.model = model
        self.context_builder = InterviewContextBuilder(repository)

    @staticmethod
    def _strings(value: object, label: str) -> list[str]:
        if value is None:
            return []
        if not isinstance(value, list):
            raise ValueError(f"{label}必须是列表")
        return list(
            dict.fromkeys(
                str(item).strip()
                for item in value
                if str(item).strip()
            )
        )

    @staticmethod
    def _reference_sets(context: dict[str, Any]) -> dict[str, set[str]]:
        raw = context.get("validReferences", {})
        if not isinstance(raw, dict):
            raise ValueError("专业回复上下文缺少合法引用集合")
        return {
            "candidate": set(map(str, raw.get("candidateClaimIds", []))),
            "requirement": set(map(str, raw.get("requirementIds", []))),
            "research": set(map(str, raw.get("researchEvidenceIds", []))),
        }

    @staticmethod
    def _validate_references(
        supplied: list[str],
        allowed: set[str],
        label: str,
    ) -> None:
        unknown = sorted(set(supplied) - allowed)
        if unknown:
            raise ValueError(
                f"{label}引用了当前岗位不存在的证据："
                + "、".join(unknown[:5])
            )

    @staticmethod
    def _referenced_context(
        context: dict[str, Any],
        result: dict[str, Any],
    ) -> dict[str, Any]:
        """Limit literal grounding to evidence the draft says it used."""
        projected = dict(context)
        candidate_facts = context.get("candidateFacts", {})
        if isinstance(candidate_facts, dict):
            used_claim_ids = set(map(str, result["usedClaimIds"]))
            candidate_projection = dict(candidate_facts)
            claims = candidate_facts.get("claims", [])
            candidate_projection["claims"] = [
                item
                for item in claims
                if isinstance(item, dict)
                and str(item.get("claimId", "")) in used_claim_ids
            ] if isinstance(claims, list) else []
            projected["candidateFacts"] = candidate_projection
        used_requirement_ids = set(map(str, result["usedRequirementIds"]))
        requirements = context.get("jobRequirements", [])
        projected["jobRequirements"] = [
            item
            for item in requirements
            if isinstance(item, dict)
            and str(item.get("requirement_id", ""))
            in used_requirement_ids
        ] if isinstance(requirements, list) else []
        used_research_ids = set(
            map(str, result["usedResearchEvidenceIds"])
        )
        research = context.get("researchEvidence", [])
        projected["researchEvidence"] = [
            item
            for item in research
            if isinstance(item, dict)
            and str(item.get("evidence_id", "")) in used_research_ids
        ] if isinstance(research, list) else []
        return projected

    def _validated_result(
        self,
        result: dict[str, Any],
        *,
        context: dict[str, Any],
    ) -> dict[str, Any]:
        validate_structured_payload(result, label="候选人专业回复")
        can_answer = result.get("canAnswer") is True
        reply = sanitize_reply(str(result.get("reply", "")).strip())
        if can_answer and not reply:
            raise ValueError("模型声明可以回答但没有返回回复正文")
        if not can_answer and reply:
            raise ValueError("模型声明不能回答时不得返回可发送正文")
        if len(reply) > 800:
            raise ValueError("候选人专业回复超过800字符")
        claim_ids = self._strings(
            result.get("usedClaimIds"),
            "候选人事实引用",
        )
        requirement_ids = self._strings(
            result.get("usedRequirementIds"),
            "岗位要求引用",
        )
        research_ids = self._strings(
            result.get("usedResearchEvidenceIds"),
            "企业研究引用",
        )
        refs = self._reference_sets(context)
        self._validate_references(
            claim_ids,
            refs["candidate"],
            "候选人事实",
        )
        self._validate_references(
            requirement_ids,
            refs["requirement"],
            "岗位要求",
        )
        self._validate_references(
            research_ids,
            refs["research"],
            "企业研究",
        )
        return {
            "canAnswer": can_answer,
            "replyText": reply,
            "usedClaimIds": claim_ids,
            "usedRequirementIds": requirement_ids,
            "usedResearchEvidenceIds": research_ids,
            "missingFacts": self._strings(
                result.get("missingFacts"),
                "缺失事实",
            ),
            "reviewReasons": self._strings(
                result.get("reviewReasons"),
                "复核原因",
            ),
        }

    def draft(
        self,
        *,
        opportunity_id: str,
        message: str,
        recruiter_name: str = "",
    ) -> dict[str, Any]:
        normalized_message = " ".join(message.split())
        if not normalized_message:
            raise ValueError("HR消息不能为空")
        context = self.context_builder.build(
            opportunity_id,
            session_purpose="practice",
        )
        research_evidence = context.get("researchEvidence", [])
        if not isinstance(research_evidence, list) or not research_evidence:
            selection = self.model.selected_reasoner()
            return {
                "canAnswer": False,
                "replyText": "",
                "usedClaimIds": [],
                "usedRequirementIds": [],
                "usedResearchEvidenceIds": [],
                "missingFacts": ["尚无可引用的企业研究证据"],
                "reviewReasons": [
                    "先完成企业研究，避免生成缺乏公司针对性的深度回复"
                ],
                "provider": str(selection.get("provider", "")),
                "model": str(selection.get("model", "")),
                "requiresUserReview": True,
                "groundingApplied": False,
                "researchAuditApplied": False,
            }
        question = {
            "questionText": normalized_message,
            "recruiterName": " ".join(recruiter_name.split())[:80],
            "channel": "recruitment_platform",
        }
        raw = self.model.generate_structured(
            PROFESSIONAL_REPLY_PROMPT,
            {"context": context, "question": question},
        )
        result = self._validated_result(raw, context=context)
        if not result["canAnswer"]:
            return {
                **result,
                "provider": self.model.selected_reasoner().get(
                    "provider",
                    "",
                ),
                "model": self.model.selected_reasoner().get("model", ""),
                "requiresUserReview": True,
                "groundingApplied": False,
                "researchAuditApplied": False,
            }
        research_audit_applied = bool(
            result["usedResearchEvidenceIds"]
        )
        if research_audit_applied:
            audited_raw = self.model.generate_structured(
                PROFESSIONAL_REPLY_RESEARCH_AUDIT_PROMPT,
                {
                    "context": context,
                    "question": question,
                    "draft": raw,
                },
            )
            result = self._validated_result(
                audited_raw,
                context=context,
            )
            raw = audited_raw
            if not result["canAnswer"]:
                return {
                    **result,
                    "provider": self.model.selected_reasoner().get(
                        "provider",
                        "",
                    ),
                    "model": self.model.selected_reasoner().get(
                        "model",
                        "",
                    ),
                    "requiresUserReview": True,
                    "groundingApplied": True,
                    "researchAuditApplied": True,
                }
        literals = InterviewLabService._unbound_concrete_literals(
            answer=str(result["replyText"]),
            context=self._referenced_context(context, result),
            question=question,
        )
        grounding_applied = research_audit_applied or bool(literals)
        if literals:
            corrected_raw = self.model.generate_structured(
                PROFESSIONAL_REPLY_REWRITE_PROMPT,
                {
                    "context": context,
                    "question": question,
                    "draft": raw,
                    "unboundLiterals": literals,
                },
            )
            result = self._validated_result(
                corrected_raw,
                context=context,
            )
            if not result["canAnswer"]:
                return {
                    **result,
                    "provider": self.model.selected_reasoner().get(
                        "provider",
                        "",
                    ),
                    "model": self.model.selected_reasoner().get(
                        "model",
                        "",
                    ),
                    "requiresUserReview": True,
                    "groundingApplied": True,
                    "researchAuditApplied": research_audit_applied,
                }
            remaining = InterviewLabService._unbound_concrete_literals(
                answer=str(result["replyText"]),
                context=self._referenced_context(context, result),
                question=question,
            )
            if remaining:
                raise ValueError(
                    "专业回复纠偏后仍含未绑定数字或技术名词："
                    + "、".join(remaining[:5])
                )
        selection = self.model.selected_reasoner()
        blocking_review_reasons = [
            reason
            for reason in result["reviewReasons"]
            if reason not in self.AUTOMATION_SAFE_REVIEW_MARKERS
        ]
        requires_user_review = bool(
            result["missingFacts"]
            or blocking_review_reasons
            or not result["usedClaimIds"]
            or not result["usedResearchEvidenceIds"]
        )
        return {
            **result,
            "provider": str(selection.get("provider", "")),
            "model": str(selection.get("model", "")),
            "requiresUserReview": requires_user_review,
            "groundingApplied": grounding_applied,
            "researchAuditApplied": research_audit_applied,
        }
