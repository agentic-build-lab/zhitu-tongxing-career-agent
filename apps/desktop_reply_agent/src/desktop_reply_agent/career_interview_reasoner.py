from __future__ import annotations

from typing import Any, Protocol


class StructuredCareerModel(Protocol):
    def generate_structured(
        self,
        system_prompt: str,
        payload: dict[str, Any],
    ) -> dict[str, Any]: ...

    def selected_reasoner(self) -> dict[str, str]: ...


QUESTION_SET_PROMPT = """你是严谨、中立且可审计的岗位面试官。根据输入的岗位、结构化岗位要求、公开研究证据和已确认候选人事实，生成指定数量的面试题。
只返回合法JSON对象，根字段必须是questions。每道题必须包含：questionType、questionText、difficulty、competencyTags、requirementRefs、candidateClaimRefs、researchEvidenceRefs、rubric、expectedMinutes。
引用ID只能从validReferences中选择；没有相应证据时使用空数组。rubric是仅供面试官和评估器使用的隐藏评分标准，至少包含expectedPoints和redFlags。问题应优先覆盖岗位必需项、项目深挖、故障/边界处理和真实工作场景，避免重复。
当request.mode为hr_assessment时，问题只能围绕岗位相关能力和可核验证据，保持一致、公平的考察标准；禁止询问或推断年龄、婚育、健康、民族、宗教等受保护或敏感属性，也不得输出录用或淘汰建议。不得把研究推断写成事实，不得要求候选人披露敏感个人信息。"""


CANDIDATE_ANSWER_PROMPT = """你在模拟该候选人回答面试问题。你看不到也不得猜测隐藏评分标准。
候选人的经历、技能、数字和成果只能使用context.candidateFacts中已确认且允许用于面试的声明；禁止使用旧画像、招聘JD或公司宣传来虚构候选人事实。
context.jobRequirements和context.researchEvidence可以用于理解岗位和企业、解释求职动机、分析企业问题并提出针对性方案，但不能用于证明“我做过”或“我会”。研究证据中的verified_fact和reported_claim必须保持原有事实强度；model_inference必须明确说成“从公开信息推测”“我的判断是”等推断，不能写成企业正式需求。企业事实、岗位要求和候选人事实必须在语义上清楚分开。
严格逐句约束：回答中的每个具体工具、框架、算法、接口、参数、阈值、次数、规模、指标、任职时长、时间范围、职责、流程和结果，都必须能被某条候选人声明直接支持。声明只说“参与”或概括性完成某项工作时，不得自行补出实现方法和技术细节；问题中出现的技术名词也不能被当作候选人亲历。不得为了让回答更专业而自造示例并用“我通常”“我们当时”“我会”“过去几年”等措辞伪装成经历。
资料只支持结论但不支持细节时，先明确“已确认资料只到什么程度”，再把通用解题思路明确标成“如果遇到这类问题，我会如何分析”，不能说成做过。完全没有经历时直接承认，并说明已有经验中可迁移的部分。资料不足时要自然地说明边界，并指出需要用户补充确认的内容。
使用清晰、口语化、可在真实面试中复述的表达；不要使用Markdown标题或加粗符号。只有事实足够时才采用背景-任务-行动-结果-反思结构。针对企业的专业回答优先包含：直接结论、候选人证据、对企业场景的判断、可落地方案与取舍、验证方式；不要机械套模板，不要堆砌所有资料，只选择最能回答本题的证据。安全问题不得声称仅靠提示词或内容过滤就能“确保”消除提示注入，必须把授权控制放在模型之外。
只返回合法JSON对象：{"answer":"...","usedClaimIds":["..."],"usedRequirementIds":["..."],"usedResearchEvidenceIds":["..."],"placeholders":["..."]}。三类引用ID分别只能来自validReferences.candidateClaimIds、requirementIds和researchEvidenceIds。答案中未实际使用的证据不要引用。"""


EVALUATION_PROMPT = """你是严格、中立且可审计的面试评估器。使用题目的隐藏rubric、岗位上下文、企业研究证据和已确认候选人事实评估回答；不要因为措辞流畅而放宽事实和技术要求。
评分前必须逐句做事实审计。仅仅列出了合法claimId不代表内容得到支持；回答中的每个具体工具、框架、算法、接口、参数、阈值、次数、规模、指标、任职时长、时间范围、职责、流程和结果，都必须能由被引用声明直接推出。合理的行业做法也不能被包装成候选人的亲历；“过去几年”“长期以来”等时间表述没有候选人声明支持时也必须标为pending_confirmation。
岗位要求和企业研究只能支持岗位/企业判断，不能支持候选人的个人经历。企业事实必须有researchEvidenceId；model_inference只能支持明确标注的推断。若把企业宣传、岗位要求或研究推断写成候选人经历，按conflicts处理。“合理推断”本身不能证明候选人做过某个具体动作；新的数字阈值即使作为示例也必须标为pending_confirmation，改进回答应删去该数字或改成“阈值需按业务基线确定”。
发现未获声明支持的具体细节时，evidenceFindings必须标为pending_confirmation或conflicts并逐项摘出；evidence_quality不得高于50，honesty不得高于50。若回答明确把通用方案标成假设或未来做法，而没有声称亲历，则不按虚构经历处罚，但仍要指出没有实证。improvedAnswer必须删除越界细节或改写为明确的假设性方案。
技术准确性也必须独立检查：例如仅靠系统提示词或过滤知识文本不能保证消除提示注入；若回答包含绝对化安全承诺，technical_accuracy必须扣分并在改进回答中改成模型外授权、最小权限和纵深防御。
只返回合法JSON对象，必须包含：dimensionScores（relevance、structure、technical_accuracy、evidence_quality、clarity、honesty六项0到100整数）、strengths、weaknesses、missingPoints、evidenceFindings、pendingConfirmationClaims、improvedAnswer、improvedAnswerClaimIds、coachingActions、followUpQuestion。
evidenceFindings每项含excerpt、state、claimIds、requirementIds、researchEvidenceIds、note，state只能是supported、pending_confirmation或conflicts。改进回答中的候选人事实也只能使用已确认声明；企业/岗位判断可以使用合法研究与要求引用。任何新数字、新经历或无法核验的陈述都进入pendingConfirmationClaims，不得偷偷补写。不要输出总分，本地服务会按固定权重计算。
当context.interviewSessionPolicy.mode为hr_assessment时，只评价本题中与岗位直接相关的回答证据；不得根据受保护属性、表达口音、姓名或无关个人信息评分，也不得输出录用、淘汰或候选人排名。"""


GROUNDING_REWRITE_PROMPT = """你是候选人面试回答的事实纠偏编辑器。输入包含已确认候选人事实、问题、初稿和逐句事实审计。
你的任务不是扩写，而是保留初稿中有帮助且获事实支持的内容，删除或改写所有pending_confirmation和conflicts内容。不得新增任何工具、框架、数字、参数、流程、职责、故障、指标或结果。removedUnsupportedDetails列出的每一项都必须真的从answer中删除或改成不含该细节的明确假设；不得一边声称删除，一边在正文保留。未获声明支持的示例阈值必须删除数字，改成“按业务基线确定”。
可以保留由合法岗位要求或企业研究证据直接支持的企业场景分析，但必须保持“候选人事实、企业事实、研究推断”三者边界；不得把研究推断写成企业正式需求，也不得把企业资料写成候选人亲历。
问题如果询问未来设计、假设场景或通用思路，可以保留技术分析，但必须明确使用“如果遇到这类场景，我会……”“一种可考虑的方案是……”等假设表达，不得说成候选人已经做过。问题如果追问候选人亲历但资料不足，应明确说明资料边界，再给出需要核对的内容。
回答应自然、直接、有面试口语感，避免只复述事实清单。只返回合法JSON对象：{"answer":"...","usedClaimIds":["..."],"usedRequirementIds":["..."],"usedResearchEvidenceIds":["..."],"removedUnsupportedDetails":["..."]}。三类引用ID分别只能来自validReferences.candidateClaimIds、requirementIds和researchEvidenceIds。"""


SESSION_REPORT_PROMPT = """你是可审计的面试报告分析器。基于本次会话的逐题本地评分、事实核对结果和localRequirementCoverage给出简洁报告；不得修改分数、覆盖率或引用，不得把推断写成候选人事实。
当session.mode为user_practice或ai_demonstration时，只返回：{"summary":"...","recurringIssues":["..."],"pendingConfirmationClaims":["..."],"preparationPlan":["..."],"readiness":"ready|nearly_ready|needs_practice"}。准备计划按影响优先级排列，并区分表达训练、知识补齐和待用户确认事实。
当session.mode为hr_assessment时，只返回：{"summary":"...","recurringIssues":["..."],"pendingConfirmationClaims":["..."],"evidenceGaps":["..."],"contradictions":["..."],"pendingVerification":["..."],"suggestedNextChecks":["..."],"complianceWarnings":["..."]}。不得输出录用、淘汰、候选人排名或受保护属性推断；最终决定必须保留给人工HR。"""


class CareerInterviewReasoner:
    """Adapt the configured DeepSeek/Zhipu transport to InterviewReasoner."""

    def __init__(
        self,
        model_service: StructuredCareerModel,
        *,
        bound_selection: dict[str, str] | None = None,
    ) -> None:
        self.model_service = model_service
        selected = bound_selection or self.model_service.selected_reasoner()
        self.bound_provider = str(selected.get("provider", "")).strip().casefold()
        self.bound_model = str(selected.get("model", "")).strip()
        if not self.bound_provider:
            raise ValueError("面试推理器缺少provider")
        if not self.bound_model:
            raise ValueError("面试推理器缺少model")

    def _call(
        self,
        prompt: str,
        payload: dict[str, Any],
        *,
        requested_model: str,
    ) -> dict[str, Any]:
        selected = self.model_service.selected_reasoner()
        configured_provider = str(selected.get("provider", "")).strip().casefold()
        configured_model = str(selected.get("model", "")).strip()
        normalized_requested_model = requested_model.strip()
        if (
            configured_provider != self.bound_provider
            or configured_model != self.bound_model
            or (
                normalized_requested_model
                and normalized_requested_model != self.bound_model
            )
        ):
            raise RuntimeError(
                "面试会话绑定的模型与当前配置不一致（供应商或模型已变化），"
                "请新建会话或恢复原模型配置"
            )
        result = self.model_service.generate_structured(prompt, payload)
        if not isinstance(result, dict):
            raise ValueError("面试推理器必须返回JSON对象")
        return result

    def generate_question_set(
        self,
        *,
        context: dict[str, Any],
        request: dict[str, Any],
        model: str,
    ) -> dict[str, Any]:
        return self._call(
            QUESTION_SET_PROMPT,
            {"context": context, "request": request},
            requested_model=model,
        )

    def generate_candidate_answer(
        self,
        *,
        context: dict[str, Any],
        question: dict[str, Any],
        model: str,
    ) -> dict[str, Any]:
        if "rubric" in question:
            raise ValueError("AI候选人不得接收隐藏评分标准")
        return self._call(
            CANDIDATE_ANSWER_PROMPT,
            {"context": context, "question": question},
            requested_model=model,
        )

    def evaluate_answer(
        self,
        *,
        context: dict[str, Any],
        question: dict[str, Any],
        answer: dict[str, Any],
        model: str,
    ) -> dict[str, Any]:
        return self._call(
            EVALUATION_PROMPT,
            {"context": context, "question": question, "answer": answer},
            requested_model=model,
        )

    def ground_candidate_answer(
        self,
        *,
        context: dict[str, Any],
        question: dict[str, Any],
        draft: dict[str, Any],
        audit: dict[str, Any],
        model: str,
    ) -> dict[str, Any]:
        return self._call(
            GROUNDING_REWRITE_PROMPT,
            {
                "context": context,
                "question": question,
                "draft": draft,
                "audit": audit,
            },
            requested_model=model,
        )

    def generate_session_report(
        self,
        *,
        context: dict[str, Any],
        session: dict[str, Any],
        evaluations: list[dict[str, Any]],
        model: str,
    ) -> dict[str, Any]:
        return self._call(
            SESSION_REPORT_PROMPT,
            {
                "context": context,
                "session": session,
                "evaluations": evaluations,
            },
            requested_model=model,
        )
