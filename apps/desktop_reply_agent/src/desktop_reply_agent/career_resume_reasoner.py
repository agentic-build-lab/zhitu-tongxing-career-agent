from __future__ import annotations

from typing import Any, Protocol


class StructuredCareerModel(Protocol):
    """Minimal provider-neutral surface exposed by ``CareerAiService``."""

    def generate_structured(
        self,
        system_prompt: str,
        payload: dict[str, Any],
    ) -> dict[str, Any]: ...

    def selected_reasoner(self) -> dict[str, str]: ...


class ResumeProposalReasoner(Protocol):
    """Replaceable DeepSeek, Zhipu or Codex resume proposal engine."""

    def selected_reasoner(self) -> dict[str, str]: ...

    def propose_revision(
        self,
        *,
        context: dict[str, Any],
        request: dict[str, Any],
        provider: str,
        model: str,
    ) -> dict[str, Any]: ...


RESUME_PROPOSAL_PROMPT = """你是严谨的简历优化提案器。你只能提出新修订，绝不能批准、发布或声称事实已经由用户确认。

事实边界：
1. 候选人事实只能来自context.candidateFacts和context.validReferences.factRefs。
2. JD、岗位要求和公司研究只能用于排序、隐藏、覆盖分析及措辞侧重点，绝不能冒充候选人的经历、技能、数字或成果。
3. factRefs只能从context.validReferences.factRefs逐字选择；requirementRefs和researchEvidenceRefs分别只能从对应合法列表选择。
4. 必须保留每一个现有blockId。无关内容应设置visible=false，不得删除。可以重排、隐藏、改写，也可以新增绑定合法候选人事实的内容块。
5. targetJobTitle和targetCompany必须逐字原样回传，不能改变求职目标。
6. 不得输出Markdown简历、HTML、审批状态、批准意见或自由文本根节点。

只返回一个合法JSON对象，且根节点只能包含：
{
  "targetJobTitle":"原样回传",
  "targetCompany":"原样回传",
  "blocks":[
    {"blockId":"...","sectionKind":"identity|summary|education|skills|project|research|work|certificate|links|other","title":"...","text":"...","factRefs":["..."],"visible":true}
  ],
  "reasoning":[
    {"blockId":"...","operation":"reorder|hide|rewrite|add","reason":"...","candidateFactRefs":["claim:..."],"requirementRefs":["..."],"researchEvidenceRefs":["..."]}
  ],
  "coverage":[
    {"requirementId":"...","state":"covered|partial|unsupported|not_applicable|unknown","blockIds":["..."],"note":"..."}
  ]
}
reasoning必须且只能覆盖实际发生变化的内容块，每个变化块恰好一条；candidateFactRefs必须与对应输出块的factRefs一致。coverage必须恰好覆盖context.jobRequirements中的每个requirementId；没有岗位要求时返回空数组。不要添加其他字段。"""


class CareerResumeReasoner:
    """Adapt ``CareerAiService`` to the resume proposal protocol.

    The provider/model pair is checked immediately before the model call.  A
    configured-model change therefore cannot silently continue a proposal that
    was bound to another reasoner.
    """

    def __init__(self, model_service: StructuredCareerModel) -> None:
        self.model_service = model_service

    def selected_reasoner(self) -> dict[str, str]:
        selected = self.model_service.selected_reasoner()
        if not isinstance(selected, dict):
            raise ValueError("简历推理器配置必须是JSON对象")
        provider = str(selected.get("provider", "")).strip().casefold()
        model = str(selected.get("model", "")).strip()
        if not provider or not model:
            raise ValueError("简历推理器缺少provider或model")
        return {"provider": provider, "model": model}

    def propose_revision(
        self,
        *,
        context: dict[str, Any],
        request: dict[str, Any],
        provider: str,
        model: str,
    ) -> dict[str, Any]:
        selected = self.selected_reasoner()
        if (
            selected["provider"] != provider.strip().casefold()
            or selected["model"] != model.strip()
        ):
            raise RuntimeError(
                "简历提案绑定的模型与当前配置不一致，请重新发起优化"
            )
        result = self.model_service.generate_structured(
            RESUME_PROPOSAL_PROMPT,
            {"context": context, "request": request},
        )
        if not isinstance(result, dict):
            raise ValueError("简历推理器必须返回JSON对象")
        return result
