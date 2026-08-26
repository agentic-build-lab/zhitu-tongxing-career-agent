from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import json
from typing import Any

from .candidate_evidence import CandidateEvidenceService
from .candidate_contribution_hypotheses import (
    CandidateContributionHypothesisService,
)
from .career_resume_reasoner import ResumeProposalReasoner
from .resume_models import ResumeBlock, ResumeContent, ResumeRevision
from .resume_studio import ResumeStudioService


ALLOWED_REASONER_PROVIDERS = frozenset({"deepseek", "zhipu", "codex"})
ALLOWED_ROOT_FIELDS = frozenset(
    {"targetJobTitle", "targetCompany", "blocks", "reasoning", "coverage"}
)
ALLOWED_BLOCK_FIELDS = frozenset(
    {"blockId", "sectionKind", "title", "text", "factRefs", "visible"}
)
ALLOWED_OPERATIONS = frozenset({"reorder", "hide", "rewrite", "add"})
ALLOWED_COVERAGE_STATES = frozenset(
    {"covered", "partial", "unsupported", "not_applicable", "unknown"}
)
FORBIDDEN_CANDIDATE_FACT_PREFIXES = (
    "jd:",
    "job_requirement:",
    "requirement:",
    "research:",
)
PROTECTED_CONTACT_FIELDS = (
    "display_name",
    "email",
    "phone",
    "current_city",
    "github",
    "portfolio_url",
)


def _canonical_json(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def _context_fingerprint(value: dict[str, Any]) -> str:
    return sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def _strings(value: object, label: str, *, maximum: int = 200) -> list[str]:
    if not isinstance(value, list):
        raise ValueError(f"{label}必须是列表")
    result: list[str] = []
    for item in value:
        if not isinstance(item, str):
            raise ValueError(f"{label}只能包含字符串")
        normalized = item.strip()
        if not normalized:
            raise ValueError(f"{label}不能包含空值")
        if normalized in result:
            raise ValueError(f"{label}不能包含重复值")
        result.append(normalized)
    if len(result) > maximum:
        raise ValueError(f"{label}数量过多")
    return result


@dataclass(frozen=True, slots=True)
class ResumeAiProposal:
    """One server-validated, append-only AI proposal.

    ``revision`` is deliberately never approved by this service.  Any factual
    wording change is normalized by ``ResumeStudioService`` to
    ``fact_review_required``.
    """

    revision: ResumeRevision
    provider: str
    model: str
    context_fingerprint: str
    reasoning: list[dict[str, Any]]
    coverage: list[dict[str, Any]]

    def to_dict(self) -> dict[str, Any]:
        return {
            "revisionId": self.revision.revision_id,
            "resumeId": self.revision.resume_id,
            "parentRevisionId": self.revision.parent_revision_id,
            "version": self.revision.version,
            "status": self.revision.status,
            "createdBy": self.revision.created_by,
            "contentHash": self.revision.content_hash,
            "content": self.revision.content.to_dict(),
            "provider": self.provider,
            "model": self.model,
            "contextFingerprint": self.context_fingerprint,
            "reasoning": self.reasoning,
            "coverage": self.coverage,
        }


@dataclass(frozen=True, slots=True)
class ValidatedResumeAiProposalDraft:
    """A validated AI suggestion that has not created a resume revision.

    This is the hand-off boundary between model inference and the human review
    ledger. Keeping the proposed content in memory prevents an AI call from
    mutating the resume head before every changed block has a user decision.
    """

    base_revision: ResumeRevision
    proposed_content: ResumeContent
    provider: str
    model: str
    context_fingerprint: str
    reasoning: list[dict[str, Any]]
    coverage: list[dict[str, Any]]
    valid_candidate_fact_refs: list[str]
    valid_job_requirement_refs: list[str]
    valid_company_evidence_refs: list[str]

    def to_dict(self) -> dict[str, Any]:
        return {
            "baseRevisionId": self.base_revision.revision_id,
            "resumeId": self.base_revision.resume_id,
            "baseContentHash": self.base_revision.content_hash,
            "proposedContent": self.proposed_content.to_dict(),
            "provider": self.provider,
            "model": self.model,
            "contextFingerprint": self.context_fingerprint,
            "reasoning": self.reasoning,
            "coverage": self.coverage,
            "validCandidateFactRefs": list(self.valid_candidate_fact_refs),
            "validJobRequirementRefs": list(
                self.valid_job_requirement_refs
            ),
            "validCompanyEvidenceRefs": list(
                self.valid_company_evidence_refs
            ),
            "externalWritePerformed": False,
        }


class ResumeAiProposalService:
    """Create fact-bounded resume proposals without an AI approval path."""

    def __init__(
        self,
        career_repository: object,
        reasoner: ResumeProposalReasoner,
        *,
        studio_service: ResumeStudioService | None = None,
    ) -> None:
        self.career_repository = career_repository
        self.reasoner = reasoner
        self.studio_service = studio_service or ResumeStudioService(career_repository)

    @staticmethod
    def _safe_candidate_facts(
        snapshot: dict[str, Any],
        *,
        protected_values: tuple[str, ...] = (),
    ) -> dict[str, Any]:
        claims: list[dict[str, Any]] = []
        allowed_fields = (
            "claimId",
            "evidenceId",
            "evidenceType",
            "claimType",
            "title",
            "statement",
            "canonicalName",
            "skills",
            "technicalStack",
            "tags",
            "metrics",
            "useScopes",
        )
        for raw_claim in snapshot.get("claims", []):
            if not isinstance(raw_claim, dict):
                continue
            serialized = _canonical_json(raw_claim)
            if any(value in serialized for value in protected_values):
                continue
            claims.append(
                {
                    field: raw_claim[field]
                    for field in allowed_fields
                    if field in raw_claim
                }
            )
        return {
            "purpose": "resume",
            "fingerprint": str(snapshot.get("fingerprint", "")),
            "evidenceCount": int(snapshot.get("evidenceCount", 0)),
            "claimCount": len(claims),
            "claims": claims,
        }

    def _protected_contact_values(self, profile_id: str) -> tuple[str, ...]:
        profile = self.career_repository.load_profile(profile_id)
        values: list[str] = []
        for field_name in PROTECTED_CONTACT_FIELDS:
            raw_value = getattr(profile, field_name, "")
            raw_items = raw_value if isinstance(raw_value, list) else [raw_value]
            for raw_item in raw_items:
                value = str(raw_item or "").strip()
                if value and value not in values:
                    values.append(value)
        return tuple(sorted(values, key=len, reverse=True))

    @staticmethod
    def _is_protected_block(
        block: ResumeBlock,
        protected_values: tuple[str, ...],
    ) -> bool:
        if any(
            reference.casefold().startswith("local_contact:")
            or reference.casefold() == "profile:display_name"
            for reference in block.fact_refs
        ):
            return True
        material = f"{block.title}\n{block.text}"
        return any(value in material for value in protected_values)

    @classmethod
    def _merge_protected_blocks(
        cls,
        current: ResumeContent,
        proposed_blocks: list[ResumeBlock],
        protected_values: tuple[str, ...],
    ) -> list[ResumeBlock]:
        protected = [
            (index, block)
            for index, block in enumerate(current.blocks)
            if cls._is_protected_block(block, protected_values)
        ]
        merged = list(proposed_blocks)
        for original_index, block in protected:
            merged.insert(min(original_index, len(merged)), block)
        return merged

    @staticmethod
    def _safe_opportunity(opportunity: object) -> dict[str, Any]:
        return {
            "opportunityId": str(getattr(opportunity, "opportunity_id", "")),
            "companyName": str(getattr(opportunity, "company_name", "")),
            "jobTitle": str(getattr(opportunity, "job_title", "")),
            "city": str(getattr(opportunity, "city", "")),
            "salaryText": str(getattr(opportunity, "salary_text", "")),
            "employmentType": str(getattr(opportunity, "employment_type", "")),
            "jdText": str(getattr(opportunity, "jd_text", "")),
            "roleResponsibilities": str(
                getattr(opportunity, "role_responsibilities", "")
            ),
            "dataQualityState": str(
                getattr(opportunity, "data_quality_state", "")
            ),
        }

    @staticmethod
    def _safe_requirements(requirements: list[object]) -> list[dict[str, Any]]:
        return [
            {
                "requirementId": str(getattr(item, "requirement_id", "")),
                "category": str(getattr(item, "category", "")),
                "canonicalName": str(getattr(item, "canonical_name", "")),
                "requirementText": str(getattr(item, "requirement_text", "")),
                "importance": str(getattr(item, "importance", "")),
                "learnability": str(getattr(item, "learnability", "")),
                "sourceKind": str(getattr(item, "source_kind", "")),
                "confidence": int(getattr(item, "confidence", 0)),
            }
            for item in requirements
        ]

    @staticmethod
    def _safe_research(evidence: list[object]) -> list[dict[str, Any]]:
        return [
            {
                "evidenceId": str(getattr(item, "evidence_id", "")),
                "category": str(getattr(item, "category", "")),
                "sourceTitle": str(getattr(item, "source_title", "")),
                "summary": str(getattr(item, "summary", "")),
                "confidence": int(getattr(item, "confidence", 0)),
                "stance": str(getattr(item, "stance", "")),
                "claimType": str(getattr(item, "claim_type", "")),
                "sourceType": str(getattr(item, "source_type", "")),
                "sourceTier": str(getattr(item, "source_tier", "")),
                "scope": str(getattr(item, "scope", "")),
                "publishedAt": str(getattr(item, "published_at", "")),
                "capturedAt": str(getattr(item, "captured_at", "")),
            }
            for item in evidence
        ]

    def build_context(
        self,
        revision_id: str,
        *,
        require_current_head: bool = True,
    ) -> dict[str, Any]:
        revision = self.studio_service.repository.get_revision(revision_id.strip())
        if revision is None:
            raise ValueError("简历修订不存在")
        document = self.studio_service.repository.get_document(revision.resume_id)
        if document is None:
            raise ValueError("简历修订关联文档不存在")
        head = self.studio_service.repository.head_revision(revision.resume_id)
        if head is None or (
            require_current_head and head.revision_id != revision.revision_id
        ):
            raise ValueError("AI只能基于当前最新简历版本提出优化")

        integrity = self.studio_service.integrity_report(revision)
        invalid_base_codes = {
            "missing_fact_binding",
            "jd_as_candidate_fact",
            "unknown_fact_reference",
            "candidate_facts_stale",
            "job_source_stale",
            "analysis_context_stale",
        }
        invalid_base = [
            issue for issue in integrity.issues if issue.code in invalid_base_codes
        ]
        if invalid_base:
            raise ValueError(
                "当前简历事实或岗位绑定无效，不能交给AI改写："
                + "；".join(item.message for item in invalid_base)
            )

        snapshot = CandidateEvidenceService(
            self.career_repository
        ).confirmed_snapshot(document.profile_id, purpose="resume")
        protected_values = self._protected_contact_values(document.profile_id)
        safe_candidate_facts = self._safe_candidate_facts(
            snapshot,
            protected_values=protected_values,
        )
        claim_fact_refs = {
            f"claim:{str(item.get('claimId', '')).strip()}"
            for item in safe_candidate_facts["claims"]
            if str(item.get("claimId", "")).strip()
        }
        ai_blocks = [
            block
            for block in revision.content.blocks
            if not self._is_protected_block(block, protected_values)
        ]
        existing_fact_refs = {
            reference
            for block in ai_blocks
            for reference in block.fact_refs
        }
        legal_fact_refs = sorted(claim_fact_refs | existing_fact_refs)

        opportunity_payload: dict[str, Any] | None = None
        requirements: list[object] = []
        research: list[object] = []
        if document.opportunity_id:
            opportunity = self.career_repository.get_opportunity(
                document.opportunity_id
            )
            if opportunity is None:
                raise ValueError("岗位定制简历关联的岗位不存在")
            opportunity_payload = self._safe_opportunity(opportunity)
            requirements = list(
                self.career_repository.list_job_requirements(document.opportunity_id)
            )
            research = list(
                self.career_repository.list_research_evidence_context(
                    document.opportunity_id
                )
            )
        safe_requirements = self._safe_requirements(requirements)
        safe_research = self._safe_research(research)
        contribution_guidance: list[dict[str, Any]] = []
        contribution_guidance_fingerprint = ""
        if document.opportunity_id:
            contribution_snapshot = CandidateContributionHypothesisService(
                self.career_repository
            ).authorized_snapshot(
                document.opportunity_id,
                purpose="resume",
                profile_id=document.profile_id,
            )
            contribution_guidance_fingerprint = str(
                contribution_snapshot["fingerprint"]
            )
            contribution_guidance = [
                {
                    "hypothesisId": str(item["hypothesisId"]),
                    "positioningGuidance": str(item["positioningGuidance"]),
                    "positioningGuidanceIsCandidateFact": False,
                    "confidence": int(item["confidence"]),
                    "copySafeClaimIds": [
                        str(claim["claimId"])
                        for claim in item["copySafeClaims"]
                    ],
                    "policy": str(item["policy"]),
                }
                for item in contribution_snapshot["authorizedHypotheses"]
            ]

        return {
            "contractVersion": "1.0",
            "candidateFactsPolicy": (
                "候选人事实仅来自candidateFacts和合法factRefs；岗位JD、要求、"
                "公司研究只能影响排序、显隐、覆盖分析和表达重点。"
            ),
            "candidateFacts": safe_candidate_facts,
            "currentRevision": {
                "revisionId": revision.revision_id,
                "resumeId": revision.resume_id,
                "contentHash": revision.content_hash,
                "templateId": revision.content.template_id,
                "targetJobTitle": revision.content.target_job_title,
                "targetCompany": revision.content.target_company,
                "blocks": [
                    {
                        "blockId": block.block_id,
                        "sectionKind": block.section_kind,
                        "title": block.title,
                        "text": block.text,
                        "factRefs": list(block.fact_refs),
                        "visible": block.visible,
                    }
                    for block in ai_blocks
                ],
            },
            "opportunity": opportunity_payload,
            "jobRequirements": safe_requirements,
            "researchEvidence": safe_research,
            "confirmedContributionGuidance": contribution_guidance,
            "confirmedContributionGuidanceFingerprint": (
                contribution_guidance_fingerprint
            ),
            "validReferences": {
                "factRefs": legal_fact_refs,
                "requirementIds": sorted(
                    item["requirementId"]
                    for item in safe_requirements
                    if item["requirementId"]
                ),
                "researchEvidenceIds": sorted(
                    item["evidenceId"]
                    for item in safe_research
                    if item["evidenceId"]
                ),
            },
            "bindings": {
                "candidateFactsFingerprint": revision.candidate_facts_fingerprint,
                "opportunitySourceFingerprint": (
                    revision.opportunity_source_fingerprint
                ),
                "analysisContextFingerprint": (
                    revision.analysis_context_fingerprint
                ),
            },
        }

    @staticmethod
    def _validate_target(
        result: dict[str, Any],
        current: ResumeContent,
    ) -> None:
        if "targetJobTitle" not in result or "targetCompany" not in result:
            raise ValueError("AI简历提案必须原样回传目标岗位和公司")
        if (
            not isinstance(result["targetJobTitle"], str)
            or not isinstance(result["targetCompany"], str)
            or result["targetJobTitle"] != current.target_job_title
            or result["targetCompany"] != current.target_company
        ):
            raise ValueError("AI简历提案不得改变目标岗位或公司")

    @staticmethod
    def _validated_blocks(
        result: dict[str, Any],
        current: ResumeContent,
        *,
        legal_fact_refs: set[str],
        forbidden_block_ids: set[str] | None = None,
        protected_values: tuple[str, ...] = (),
    ) -> list[ResumeBlock]:
        raw_blocks = result.get("blocks")
        if not isinstance(raw_blocks, list):
            raise ValueError("AI简历提案必须返回结构化blocks列表，不能返回Markdown")
        old_by_id = {block.block_id: block for block in current.blocks}
        blocks: list[ResumeBlock] = []
        seen: set[str] = set()
        for index, raw in enumerate(raw_blocks):
            if not isinstance(raw, dict):
                raise ValueError(f"AI简历第{index + 1}个内容块必须是JSON对象")
            unknown_fields = set(raw) - ALLOWED_BLOCK_FIELDS
            if unknown_fields:
                raise ValueError(
                    "AI简历内容块包含不允许字段："
                    + "、".join(sorted(unknown_fields))
                )
            missing = ALLOWED_BLOCK_FIELDS - set(raw)
            if missing:
                raise ValueError(
                    "AI简历内容块缺少字段：" + "、".join(sorted(missing))
                )
            if not all(
                isinstance(raw[name], str)
                for name in ("blockId", "sectionKind", "title", "text")
            ):
                raise ValueError("AI简历内容块标识、章节、标题和正文必须是字符串")
            if not isinstance(raw["visible"], bool):
                raise ValueError("AI简历内容块visible必须是布尔值")
            block_id = raw["blockId"].strip()
            if block_id in (forbidden_block_ids or set()):
                raise ValueError("AI不得新增或改写本地受保护的联系方式内容块")
            if block_id in seen:
                raise ValueError("AI简历内容块标识不能重复")
            seen.add(block_id)
            fact_refs = _strings(raw["factRefs"], "AI简历事实引用", maximum=100)
            forbidden = [
                value
                for value in fact_refs
                if value.casefold().startswith(FORBIDDEN_CANDIDATE_FACT_PREFIXES)
            ]
            if forbidden:
                raise ValueError("JD或岗位要求不能作为候选人事实引用")
            invented = sorted(set(fact_refs) - legal_fact_refs)
            if invented:
                raise ValueError(
                    "AI简历提案引用了不存在或未经确认的候选人事实："
                    + "、".join(invented)
                )
            previous = old_by_id.get(block_id)
            if previous is not None and raw["sectionKind"] != previous.section_kind:
                raise ValueError("AI不能改变现有内容块的章节类型")
            if previous is None and not fact_refs:
                raise ValueError("AI新增简历内容块必须绑定合法候选人事实")
            if bool(raw["visible"]) and not fact_refs:
                raise ValueError("AI生成的可见简历内容必须绑定合法候选人事实")
            if any(
                value in f"{raw['title']}\n{raw['text']}"
                for value in protected_values
            ):
                raise ValueError("AI简历提案不得读取或写入本地受保护联系方式")
            block = ResumeBlock(
                block_id=block_id,
                section_kind=raw["sectionKind"],
                title=raw["title"],
                text=raw["text"],
                fact_refs=fact_refs,
                fact_state=(previous.fact_state if previous else "canonical"),
                visible=raw["visible"],
            )
            block.validate()
            blocks.append(block)
        missing_existing = sorted(set(old_by_id) - seen)
        if missing_existing:
            raise ValueError(
                "AI简历提案不能删除现有内容块；请改为隐藏："
                + "、".join(missing_existing)
            )
        return blocks

    @staticmethod
    def _validated_reasoning(
        value: object,
        *,
        old_blocks: list[ResumeBlock],
        new_blocks: list[ResumeBlock],
        legal_fact_refs: set[str],
        requirement_ids: set[str],
        research_ids: set[str],
    ) -> list[dict[str, Any]]:
        if not isinstance(value, list):
            raise ValueError("AI简历提案reasoning必须是列表")
        reasoning: list[dict[str, Any]] = []
        allowed_fields = {
            "blockId",
            "operation",
            "reason",
            "candidateFactRefs",
            "requirementRefs",
            "researchEvidenceRefs",
        }
        old_by_id = {block.block_id: block for block in old_blocks}
        new_by_id = {block.block_id: block for block in new_blocks}
        old_positions = {
            block.block_id: index for index, block in enumerate(old_blocks)
        }
        new_positions = {
            block.block_id: index for index, block in enumerate(new_blocks)
        }
        expected_operations: dict[str, str] = {}
        for block in new_blocks:
            previous = old_by_id.get(block.block_id)
            if previous is None:
                expected_operations[block.block_id] = "add"
                continue
            if previous.visible and not block.visible:
                expected_operations[block.block_id] = "hide"
                continue
            if (
                previous.title != block.title
                or previous.text != block.text
                or previous.fact_refs != block.fact_refs
                or previous.visible != block.visible
            ):
                expected_operations[block.block_id] = "rewrite"
                continue
            if old_positions[block.block_id] != new_positions[block.block_id]:
                expected_operations[block.block_id] = "reorder"
        seen: set[str] = set()
        for raw in value:
            if not isinstance(raw, dict) or set(raw) != allowed_fields:
                raise ValueError("AI简历reasoning字段结构无效")
            block_id = str(raw["blockId"]).strip()
            operation = str(raw["operation"]).strip()
            reason = str(raw["reason"]).strip()
            if block_id not in new_by_id:
                raise ValueError("AI简历reasoning引用了未知内容块")
            if block_id in seen:
                raise ValueError("每个变化内容块只能有一条AI简历reasoning")
            if operation not in ALLOWED_OPERATIONS:
                raise ValueError("AI简历reasoning操作类型无效")
            if not reason:
                raise ValueError("AI简历reasoning必须说明理由")
            expected_operation = expected_operations.get(block_id)
            if expected_operation is None:
                raise ValueError("AI简历reasoning不得为未变化内容块编造修改理由")
            if operation != expected_operation:
                raise ValueError("AI简历reasoning操作与服务端内容差异不一致")
            candidate_fact_refs = _strings(
                raw["candidateFactRefs"],
                "reasoning候选人事实引用",
            )
            if set(candidate_fact_refs) - legal_fact_refs:
                raise ValueError("AI简历reasoning引用了未知候选人事实")
            if set(candidate_fact_refs) != set(new_by_id[block_id].fact_refs):
                raise ValueError("AI简历reasoning候选人事实引用与内容块不一致")
            requirement_refs = _strings(
                raw["requirementRefs"], "reasoning岗位要求引用"
            )
            research_refs = _strings(
                raw["researchEvidenceRefs"], "reasoning研究证据引用"
            )
            if set(requirement_refs) - requirement_ids:
                raise ValueError("AI简历reasoning引用了未知岗位要求")
            if set(research_refs) - research_ids:
                raise ValueError("AI简历reasoning引用了未知研究证据")
            reasoning.append(
                {
                    "blockId": block_id,
                    "operation": operation,
                    "reason": reason,
                    "candidateFactRefs": candidate_fact_refs,
                    "requirementRefs": requirement_refs,
                    "researchEvidenceRefs": research_refs,
                }
            )
            seen.add(block_id)
        if seen != set(expected_operations):
            missing = sorted(set(expected_operations) - seen)
            raise ValueError(
                "每个实际变化内容块必须恰好有一条AI简历reasoning"
                + ("：" + "、".join(missing) if missing else "")
            )
        return reasoning

    @staticmethod
    def _validated_coverage(
        value: object,
        *,
        block_ids: set[str],
        requirement_ids: set[str],
    ) -> list[dict[str, Any]]:
        if not isinstance(value, list):
            raise ValueError("AI简历提案coverage必须是列表")
        coverage: list[dict[str, Any]] = []
        seen: set[str] = set()
        allowed_fields = {"requirementId", "state", "blockIds", "note"}
        for raw in value:
            if not isinstance(raw, dict) or set(raw) != allowed_fields:
                raise ValueError("AI简历coverage字段结构无效")
            requirement_id = str(raw["requirementId"]).strip()
            state = str(raw["state"]).strip()
            note = str(raw["note"]).strip()
            if requirement_id not in requirement_ids:
                raise ValueError("AI简历coverage引用了未知岗位要求")
            if requirement_id in seen:
                raise ValueError("AI简历coverage不能重复同一岗位要求")
            if state not in ALLOWED_COVERAGE_STATES:
                raise ValueError("AI简历coverage状态无效")
            covered_blocks = _strings(raw["blockIds"], "coverage内容块引用")
            if set(covered_blocks) - block_ids:
                raise ValueError("AI简历coverage引用了未知内容块")
            seen.add(requirement_id)
            coverage.append(
                {
                    "requirementId": requirement_id,
                    "state": state,
                    "blockIds": covered_blocks,
                    "note": note,
                }
            )
        if seen != requirement_ids:
            missing = sorted(requirement_ids - seen)
            raise ValueError(
                "AI简历coverage必须覆盖全部岗位要求"
                + ("：" + "、".join(missing) if missing else "")
            )
        return coverage

    def prepare_review_draft(
        self,
        revision_id: str,
        *,
        focus: str = "",
    ) -> ValidatedResumeAiProposalDraft:
        if len(focus.strip()) > 1000:
            raise ValueError("简历优化重点不能超过1000字")
        context = self.build_context(revision_id)
        current = self.studio_service.repository.get_revision(revision_id.strip())
        if current is None:
            raise ValueError("简历修订不存在")

        selected = self.reasoner.selected_reasoner()
        if not isinstance(selected, dict):
            raise ValueError("简历推理器配置必须是JSON对象")
        provider = str(selected.get("provider", "")).strip().casefold()
        model = str(selected.get("model", "")).strip()
        if provider not in ALLOWED_REASONER_PROVIDERS:
            raise ValueError("简历推理器provider必须是deepseek、zhipu或codex")
        if not model:
            raise ValueError("简历推理器model不能为空")

        result = self.reasoner.propose_revision(
            context=context,
            request={
                "focus": focus.strip(),
                "allowedOperations": ["reorder", "hide", "rewrite", "add"],
                "approvalAllowed": False,
            },
            provider=provider,
            model=model,
        )
        selected_after_call = self.reasoner.selected_reasoner()
        if (
            not isinstance(selected_after_call, dict)
            or str(selected_after_call.get("provider", "")).strip().casefold()
            != provider
            or str(selected_after_call.get("model", "")).strip() != model
        ):
            raise RuntimeError(
                "简历提案生成期间模型配置发生变化，请重新发起优化"
            )
        if not isinstance(result, dict):
            raise ValueError("AI简历提案必须返回JSON对象")
        unknown_root = set(result) - ALLOWED_ROOT_FIELDS
        if unknown_root:
            raise ValueError(
                "AI简历提案包含自由文本或越权字段："
                + "、".join(sorted(unknown_root))
            )
        missing_root = ALLOWED_ROOT_FIELDS - set(result)
        if missing_root:
            raise ValueError(
                "AI简历提案缺少结构化字段：" + "、".join(sorted(missing_root))
            )
        self._validate_target(result, current.content)
        valid_refs = context["validReferences"]
        document = self.studio_service.repository.get_document(current.resume_id)
        if document is None:
            raise ValueError("简历修订关联文档不存在")
        protected_values = self._protected_contact_values(document.profile_id)
        protected_blocks = [
            block
            for block in current.content.blocks
            if self._is_protected_block(block, protected_values)
        ]
        ai_current_content = ResumeContent(
            blocks=[
                block
                for block in current.content.blocks
                if block not in protected_blocks
            ],
            template_id=current.content.template_id,
            target_job_title=current.content.target_job_title,
            target_company=current.content.target_company,
            schema_version=current.content.schema_version,
        )
        blocks = self._validated_blocks(
            result,
            ai_current_content,
            legal_fact_refs=set(valid_refs["factRefs"]),
            forbidden_block_ids={block.block_id for block in protected_blocks},
            protected_values=protected_values,
        )
        block_ids = {block.block_id for block in blocks}
        requirement_ids = set(valid_refs["requirementIds"])
        research_ids = set(valid_refs["researchEvidenceIds"])
        reasoning = self._validated_reasoning(
            result["reasoning"],
            old_blocks=ai_current_content.blocks,
            new_blocks=blocks,
            legal_fact_refs=set(valid_refs["factRefs"]),
            requirement_ids=requirement_ids,
            research_ids=research_ids,
        )
        coverage = self._validated_coverage(
            result["coverage"],
            block_ids=block_ids,
            requirement_ids=requirement_ids,
        )
        proposed_content = ResumeContent(
            blocks=self._merge_protected_blocks(
                current.content,
                blocks,
                protected_values,
            ),
            template_id=current.content.template_id,
            target_job_title=current.content.target_job_title,
            target_company=current.content.target_company,
            schema_version=current.content.schema_version,
        )
        if _context_fingerprint(self.build_context(current.revision_id)) != _context_fingerprint(
            context
        ):
            raise RuntimeError("简历提案生成期间事实或岗位上下文发生变化，请重试")
        return ValidatedResumeAiProposalDraft(
            base_revision=current,
            proposed_content=proposed_content,
            provider=provider,
            model=model,
            context_fingerprint=_context_fingerprint(context),
            reasoning=reasoning,
            coverage=coverage,
            valid_candidate_fact_refs=sorted(
                str(reference) for reference in valid_refs["factRefs"]
            ),
            valid_job_requirement_refs=sorted(requirement_ids),
            valid_company_evidence_refs=sorted(research_ids),
        )

    def propose(
        self,
        revision_id: str,
        *,
        focus: str = "",
    ) -> ResumeAiProposal:
        """Compatibility path that keeps the legacy AI-revision behavior.

        Product surfaces should use ``prepare_review_draft`` and a per-block
        human review ledger. This path never approves the generated revision.
        """

        draft = self.prepare_review_draft(revision_id, focus=focus)
        saved = self.studio_service.save_revision(
            draft.base_revision.resume_id,
            draft.proposed_content,
            expected_head_revision_id=draft.base_revision.revision_id,
            created_by=draft.provider,
            confirm_fact_preserving=False,
        )
        if saved.status == "approved" or saved.approved_at:
            raise RuntimeError("AI简历提案不得获得批准状态")
        return ResumeAiProposal(
            revision=saved,
            provider=draft.provider,
            model=draft.model,
            context_fingerprint=draft.context_fingerprint,
            reasoning=draft.reasoning,
            coverage=draft.coverage,
        )
