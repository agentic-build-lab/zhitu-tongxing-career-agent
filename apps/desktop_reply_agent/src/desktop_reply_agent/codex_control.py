from __future__ import annotations

from dataclasses import asdict
from hashlib import sha256
from typing import Any
from uuid import uuid4

from .candidate_automation_status_reader import (
    read_automation_master_switch_status,
)

from .candidate_evidence import CandidateEvidenceService
from .assessment_freshness import assessment_freshness
from .career_analysis import revalidate_external_assessment
from .career_models import (
    ApplicationDraft,
    CodexArtifact,
    CodexAuditEvent,
    CodexWorkItem,
    OpportunityAssessment,
    application_draft_content_hash,
    company_scope_key,
    opportunity_source_fingerprint,
    utc_now_iso,
)
from .career_store import CareerRepository
from .company_research import CompanyResearchService
from .opportunity_assessment_refresh import (
    OpportunityAssessmentRefreshService,
)
from .payload_limits import validate_structured_payload


WORK_TYPE_RISK = {
    "company_research": "read",
    "job_detail_collection": "read",
    "requirements_sync": "read",
    "job_analysis": "read",
    "skill_gap_analysis": "read",
    "application_draft": "draft",
    "hr_reply_draft": "draft",
    "interview_preparation": "draft",
    "offer_analysis": "read",
}

ARTIFACT_TYPES = {
    "company_research",
    "job_analysis",
    "skill_gap_analysis",
    "application_draft",
    "hr_reply_draft",
    "interview_preparation",
    "offer_analysis",
}

WORKFLOW_BINDING_KEYS = (
    "profileFingerprint",
    "opportunitySourceFingerprint",
    "requirementsFingerprint",
    "evidenceFingerprint",
    "scoringSettingsFingerprint",
    "applicationStatus",
)
ARTIFACT_BINDINGS_KEY = "_bindingFingerprints"

CONTROL_ACTORS = {"codex", "deepseek", "zhipu", "user", "system"}


def _clean_actor(actor: str) -> str:
    normalized = actor.strip().casefold()
    if normalized not in CONTROL_ACTORS:
        raise ValueError("操作者必须为codex、deepseek、zhipu、user或system")
    return normalized


def _work_dedupe_key(
    work_type: str,
    opportunity_id: str,
    conversation_key: str,
    requested_key: str,
    scope_key: str = "",
) -> str:
    normalized_scope = scope_key.casefold().strip()
    material = "|".join(
        (
            work_type.casefold().strip(),
            (
                f"scope:{normalized_scope}"
                if normalized_scope
                else f"job:{opportunity_id.casefold().strip()}"
            ),
            "" if normalized_scope else conversation_key.casefold().strip(),
            requested_key.casefold().strip(),
        )
    )
    return sha256(material.encode("utf-8")).hexdigest()


class CodexControlService:
    """Stable local control contract for Codex and replaceable model workers."""

    def __init__(self, repository: CareerRepository) -> None:
        self.repository = repository

    def status(self) -> dict[str, Any]:
        work_items = self.repository.list_codex_work_items(limit=500)
        master_switch = read_automation_master_switch_status(
            self.repository.path
        )
        return {
            "orchestrationMode": "codex_first",
            "primaryReasoner": "codex",
            "fallbackReasoners": ["deepseek", "zhipu"],
            "controlSurface": "career-agent CLI + local HTTP API + MCP stdio",
            "callerCanPerformExternalWrites": False,
            "externalWriteCapabilityScope": "caller",
            "liveExternalWritesEnabled": master_switch["enabled"],
            "automationMasterSwitch": master_switch,
            "externalWritePolicy": (
                "Codex可以研究、分析、生成和保存草稿；真实投递与真实发送由独立权限门控制。"
            ),
            "capabilities": {
                "readContext": True,
                "readConfirmedCandidateEvidence": True,
                "readDecisionDossier": True,
                "claimWork": True,
                "recordEvidence": True,
                "writeDraftArtifacts": True,
                "prepareBrowserActions": True,
                "manageAutomationMasterSwitch": True,
                "executeLiveSend": False,
            },
            "supportedWorkTypes": WORK_TYPE_RISK,
            "queue": {
                status: sum(1 for item in work_items if item.status == status)
                for status in (
                    "pending",
                    "claimed",
                    "completed",
                    "failed",
                    "cancelled",
                    "dead_letter",
                )
            },
            "providerBoundary": {
                "interactiveCodex": "通过CLI或MCP领取任务并写回结构化结果，可完全替代DeepSeek推理",
                "unattendedRuntime": (
                    "沿用同一工具契约；后续可接Codex SDK/OpenAI API或常驻Codex任务执行器"
                ),
                "fallback": "Codex不可用或成本策略触发时才交给DeepSeek或智谱",
            },
        }

    def decision_dossier(self, opportunity_id: str) -> dict[str, Any]:
        from .opportunity_decision_dossier import OpportunityDecisionDossierService

        return OpportunityDecisionDossierService(self.repository).build(opportunity_id)

    def enqueue(
        self,
        *,
        work_type: str,
        opportunity_id: str = "",
        conversation_key: str = "",
        priority: int = 50,
        input_payload: dict[str, Any] | None = None,
        actor: str = "user",
        dedupe_scope_key: str = "",
    ) -> dict[str, Any]:
        normalized_type = work_type.strip()
        if normalized_type not in WORK_TYPE_RISK:
            raise ValueError("不支持的Codex工作项类型")
        normalized_actor = _clean_actor(actor)
        normalized_opportunity = opportunity_id.strip()
        normalized_conversation = conversation_key.strip()
        payload = input_payload or {}
        validate_structured_payload(payload, label="Codex工作项输入")
        requested_dedupe_key = str(payload.get("dedupeKey", "")).strip()
        normalized_dedupe_scope = dedupe_scope_key.strip()
        if len(normalized_dedupe_scope) > 500:
            raise ValueError("Codex工作项去重作用域过长")
        item = CodexWorkItem(
            work_item_id=f"codex_work_{uuid4().hex}",
            work_type=normalized_type,
            opportunity_id=normalized_opportunity,
            conversation_key=normalized_conversation,
            dedupe_key=_work_dedupe_key(
                normalized_type,
                normalized_opportunity,
                normalized_conversation,
                requested_dedupe_key,
                normalized_dedupe_scope,
            ),
            priority=max(0, min(int(priority), 100)),
            risk_level=WORK_TYPE_RISK[normalized_type],
            input_payload=payload,
            max_attempts=max(1, min(int(payload.get("maxAttempts", 3)), 20)),
        )
        created, stored_item = self.repository.create_codex_work_item(item)
        if not created:
            return {"created": False, "workItem": self._work_payload(stored_item)}
        self._audit(
            actor=normalized_actor,
            event_type="work_enqueued",
            work_item_id=item.work_item_id,
            payload={
                "workType": item.work_type,
                "opportunityId": item.opportunity_id,
                "riskLevel": item.risk_level,
            },
        )
        return {"created": True, "workItem": self._work_payload(stored_item)}

    def seed_next_company(self, *, actor: str = "user") -> dict[str, Any]:
        plan = CompanyResearchService(self.repository).build_next_company_plan()
        selected = plan.get("selected")
        if not isinstance(selected, dict):
            return {"created": False, "reason": "当前没有待研究公司", "plan": plan}
        company = selected.get("company", {})
        company_name = str(company.get("companyName", "")).strip()
        research_scope_key = str(company.get("companyScopeKey", "")).strip()
        if not research_scope_key:
            raise ValueError("研究计划缺少稳定的公司或岗位研究范围")
        jobs = [
            item
            for item in self.repository.list_opportunities()
            if company_scope_key(item) == research_scope_key
        ]
        if not jobs:
            raise ValueError("研究计划缺少可关联岗位")
        scores = self.repository.assessment_scores()
        anchor = max(jobs, key=lambda item: scores.get(item.opportunity_id, 0))
        return {
            **self.enqueue(
                work_type="company_research",
                opportunity_id=anchor.opportunity_id,
                priority=int(company.get("researchPriority", 70)),
                input_payload={
                    "dedupeKey": f"company_research:{research_scope_key}",
                    "companyName": company_name,
                    "companyScopeKey": research_scope_key,
                    "researchPlan": selected,
                    "executionPolicy": plan.get("selectionPolicy", {}),
                },
                actor=actor,
                dedupe_scope_key=research_scope_key,
            ),
            "plan": plan,
        }

    def claim_next(
        self,
        *,
        actor: str = "codex",
        lease_minutes: int = 30,
    ) -> dict[str, Any] | None:
        normalized_actor = _clean_actor(actor)
        claimed = self.repository.claim_next_codex_work_item(
            actor=normalized_actor,
            lease_minutes=lease_minutes,
        )
        if claimed is None:
            return None
        item, claim_token = claimed
        return {
            "workItem": self._work_payload(item),
            "claimToken": claim_token,
            "resumeState": {
                "artifacts": [
                    asdict(artifact)
                    for artifact in self.repository.list_codex_artifacts(
                        work_item_id=item.work_item_id
                    )
                ],
                "recentAudit": [
                    asdict(event)
                    for event in self.repository.list_codex_audit_events(
                        work_item_id=item.work_item_id
                    )[:20]
                ],
            },
            "context": self.context(
                opportunity_id=item.opportunity_id,
                conversation_key=item.conversation_key,
                purpose=item.work_type,
            ),
        }

    def renew_claim(
        self,
        work_item_id: str,
        *,
        actor: str,
        claim_token: str,
        lease_minutes: int = 30,
    ) -> dict[str, Any]:
        normalized_actor = _clean_actor(actor)
        renewed = self.repository.renew_codex_work_item_claim(
            work_item_id,
            actor=normalized_actor,
            claim_token=claim_token,
            lease_minutes=lease_minutes,
        )
        if renewed is None:
            raise ValueError("Codex工作项领取已过期、已结束或令牌无效")
        return self._work_payload(renewed)

    def get(self, work_item_id: str) -> dict[str, Any]:
        item = self.repository.get_codex_work_item(work_item_id)
        if item is None:
            raise ValueError("Codex工作项不存在")
        return {
            "workItem": self._work_payload(item),
            "artifacts": [
                asdict(artifact)
                for artifact in self.repository.list_codex_artifacts(
                    work_item_id=item.work_item_id
                )
            ],
            "audit": [
                asdict(event)
                for event in self.repository.list_codex_audit_events(
                    work_item_id=item.work_item_id
                )
            ],
        }

    def list(
        self,
        *,
        status: str = "",
        opportunity_id: str = "",
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        return [
            self._work_payload(item)
            for item in self.repository.list_codex_work_items(
                status=status.strip(),
                opportunity_id=opportunity_id.strip(),
                limit=limit,
            )
        ]

    def complete(
        self,
        work_item_id: str,
        *,
        actor: str,
        claim_token: str,
        result_payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        normalized_actor = _clean_actor(actor)
        validate_structured_payload(
            result_payload or {},
            label="Codex工作项结果",
        )
        item = self._claimed_by(work_item_id, normalized_actor, claim_token)
        if item.work_type in ARTIFACT_TYPES:
            matching_artifacts = [
                artifact
                for artifact in self.repository.list_codex_artifacts(
                    work_item_id=item.work_item_id,
                    limit=100,
                )
                if artifact.artifact_type == item.work_type
                and artifact.status != "cancelled"
            ]
            if not matching_artifacts:
                raise ValueError("工作项尚未提交对应的结构化产物，不能标记完成")
            binding_errors: list[ValueError] = []
            for artifact in matching_artifacts:
                try:
                    self._validate_artifact_completion_bindings(item, artifact)
                except ValueError as exc:
                    binding_errors.append(exc)
                else:
                    break
            else:
                raise binding_errors[0]
        elif item.work_type == "job_detail_collection":
            opportunity = self.repository.get_opportunity(item.opportunity_id)
            if opportunity is None or opportunity.data_quality_state != "qualified":
                raise ValueError("岗位详情尚未达到可分析质量，不能标记完成")
        elif item.work_type == "requirements_sync":
            if not self.repository.list_job_requirements(item.opportunity_id):
                raise ValueError("岗位要求账本仍为空，不能标记完成")
        completed = self.repository.transition_codex_work_item_claim(
            work_item_id,
            actor=normalized_actor,
            claim_token=claim_token,
            status="completed",
            result_payload=result_payload or {},
            event_type="work_completed",
        )
        if completed is None:
            raise ValueError("Codex工作项领取已过期、已结束或令牌无效")
        return self._work_payload(completed)

    def fail(
        self,
        work_item_id: str,
        *,
        actor: str,
        claim_token: str,
        reason: str,
    ) -> dict[str, Any]:
        normalized_actor = _clean_actor(actor)
        failed = self.repository.transition_codex_work_item_claim(
            work_item_id,
            actor=normalized_actor,
            claim_token=claim_token,
            status="failed",
            result_payload={"reason": reason.strip()[:1000]},
            event_type="work_failed",
        )
        if failed is None:
            raise ValueError("Codex工作项领取已过期、已结束或令牌无效")
        return self._work_payload(failed)

    def cancel(
        self,
        work_item_id: str,
        *,
        actor: str = "user",
        reason: str = "",
        claim_token: str = "",
    ) -> dict[str, Any]:
        normalized_actor = _clean_actor(actor)
        cancelled = self.repository.cancel_codex_work_item(
            work_item_id,
            actor=normalized_actor,
            reason=reason,
            claim_token=claim_token,
        )
        if cancelled is None:
            raise ValueError("工作项不存在、已结束，或领取令牌无效")
        return self._work_payload(cancelled)

    def submit_artifact(
        self,
        work_item_id: str,
        *,
        actor: str,
        claim_token: str,
        artifact_type: str,
        content_payload: dict[str, Any],
    ) -> dict[str, Any]:
        normalized_actor = _clean_actor(actor)
        validate_structured_payload(content_payload, label="Codex产物内容")
        item = self._claimed_by(work_item_id, normalized_actor, claim_token)
        artifact_bindings = self._validate_work_item_bindings(
            item,
            compare_full_state=True,
        )
        normalized_type = artifact_type.strip()
        if normalized_type not in ARTIFACT_TYPES:
            raise ValueError("不支持的Codex产物类型")
        if normalized_type != item.work_type:
            raise ValueError("产物类型必须与已领取工作项类型一致")
        resume_markdown = ""
        message_draft = ""
        if normalized_type == "application_draft":
            if not item.opportunity_id:
                raise ValueError("投递草稿必须关联岗位")
            resume_markdown = str(content_payload.get("resumeMarkdown", "")).strip()
            message_draft = str(content_payload.get("messageDraft", "")).strip()
            if not resume_markdown or not message_draft:
                raise ValueError("投递草稿必须包含resumeMarkdown和messageDraft")
        if normalized_type in {"company_research", "job_analysis"}:
            evidence_ids = content_payload.get("evidenceIds")
            if not isinstance(evidence_ids, list) or not all(
                isinstance(value, str) and value.strip() for value in evidence_ids
            ):
                raise ValueError("研究或岗位分析产物必须包含非空evidenceIds引用链")
            valid_evidence_ids = {
                evidence.evidence_id
                for evidence in self.repository.list_research_evidence_context(
                    item.opportunity_id
                )
            }
            opportunity = self.repository.get_opportunity(item.opportunity_id)
            if opportunity and opportunity.data_quality_state == "qualified":
                valid_evidence_ids.add(f"jd:{item.opportunity_id}")
            unknown_evidence = sorted(
                value.strip()
                for value in evidence_ids
                if value.strip() not in valid_evidence_ids
            )
            if unknown_evidence:
                raise ValueError(
                    "产物引用了不存在、跨岗位或已失效的证据："
                    + "、".join(unknown_evidence[:5])
                )
        artifact_payload = {**content_payload}
        if artifact_bindings:
            # This server-owned snapshot closes the submit/complete gap.  In
            # particular, company research may add evidence before submission,
            # but any further context change makes that submitted summary stale.
            artifact_payload[ARTIFACT_BINDINGS_KEY] = artifact_bindings
        artifact = CodexArtifact(
            artifact_id=f"codex_artifact_{uuid4().hex}",
            artifact_type=normalized_type,
            created_by=normalized_actor,
            content_payload=artifact_payload,
            opportunity_id=item.opportunity_id,
            conversation_key=item.conversation_key,
            work_item_id=item.work_item_id,
        )
        mirrored_draft_id = ""
        mirrored: ApplicationDraft | None = None
        mirrored_assessment: OpportunityAssessment | None = None
        if normalized_type == "application_draft":
            opportunity = self.repository.get_opportunity(item.opportunity_id)
            if opportunity is None:
                raise ValueError("投递草稿关联岗位不存在")
            mirrored = ApplicationDraft(
                draft_id=f"application_codex_{uuid4().hex}",
                opportunity_id=item.opportunity_id,
                resume_markdown=resume_markdown,
                message_draft=message_draft,
                approval_note=f"由{normalized_actor}生成；来源产物{artifact.artifact_id}",
                content_hash=application_draft_content_hash(
                    resume_markdown,
                    message_draft,
                ),
                source_fingerprint=opportunity_source_fingerprint(opportunity),
                profile_fingerprint=self.repository.candidate_facts_fingerprint(),
                analysis_context_fingerprint=(
                    self.repository.analysis_context_fingerprint(item.opportunity_id)
                ),
            )
            mirrored_draft_id = mirrored.draft_id
        if normalized_type == "job_analysis":
            raw_assessment = content_payload.get("assessment")
            if not isinstance(raw_assessment, dict):
                raise ValueError("岗位分析产物必须包含结构化assessment")
            unknown_fields = sorted(
                set(raw_assessment) - set(OpportunityAssessment.__dataclass_fields__)
            )
            if unknown_fields:
                raise ValueError(
                    "岗位分析包含未知字段：" + "、".join(unknown_fields[:10])
                )
            supplied_opportunity_id = str(
                raw_assessment.get("opportunity_id", "")
            ).strip()
            if supplied_opportunity_id and supplied_opportunity_id != item.opportunity_id:
                raise ValueError("岗位分析不能写入其他岗位")
            mirrored_assessment = OpportunityAssessment.from_dict(
                {
                    **raw_assessment,
                    "opportunity_id": item.opportunity_id,
                    # The caller supplies component judgments and narrative
                    # only. Every derived score and gate field is server-owned.
                    "total_score": 0,
                    "weighted_score": None,
                    "scorecard": {},
                    "gate_state": "legacy",
                    "gate_penalty": 0,
                    "gate_failures": [],
                    "exclusion_reasons": [],
                    "application_lane": "legacy",
                    "application_lane_reasons": [],
                    "evidence_compensation_actions": [],
                    "candidate_evidence_fingerprint": "",
                    "input_fingerprint": "",
                    "generated_at": utc_now_iso(),
                }
            )
            settings = self.repository.load_scoring_settings()
            opportunity = self.repository.get_opportunity(item.opportunity_id)
            if opportunity is None:
                raise ValueError("岗位分析关联岗位不存在")
            server_reference = OpportunityAssessmentRefreshService(
                self.repository
            ).build(item.opportunity_id)
            mirrored_assessment = revalidate_external_assessment(
                mirrored_assessment,
                server_reference=server_reference,
                opportunity=opportunity,
                settings=settings,
            )
            analysis_candidate_evidence = CandidateEvidenceService(
                self.repository
            ).confirmed_snapshot(purpose="analysis")
            mirrored_assessment.candidate_evidence_fingerprint = (
                str(analysis_candidate_evidence.get("fingerprint", "")).strip()
                if analysis_candidate_evidence.get("claimCount", 0)
                else ""
            )
            mirrored_assessment.input_fingerprint = (
                self.repository.assessment_input_fingerprint(item.opportunity_id)
            )
            artifact.content_payload["assessment"] = mirrored_assessment.to_dict()
        saved = self.repository.save_codex_artifact_for_claim(
            artifact,
            actor=normalized_actor,
            claim_token=claim_token,
            mirrored_draft=mirrored,
            mirrored_assessment=mirrored_assessment,
        )
        if not saved:
            raise ValueError("Codex工作项领取已过期、已结束或令牌无效")
        return {
            "artifact": asdict(artifact),
            "mirroredApplicationDraftId": mirrored_draft_id,
            "mirroredAssessmentOpportunityId": (
                mirrored_assessment.opportunity_id
                if mirrored_assessment
                else ""
            ),
            "liveExternalWritesEnabled": False,
        }

    def list_artifacts(
        self,
        *,
        opportunity_id: str = "",
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        return [
            asdict(item)
            for item in self.repository.list_codex_artifacts(
                opportunity_id=opportunity_id.strip(),
                limit=limit,
            )
        ]

    def context(
        self,
        *,
        opportunity_id: str = "",
        conversation_key: str = "",
        purpose: str = "general",
    ) -> dict[str, Any]:
        profile = self.repository.load_profile()
        settings = self.repository.load_scoring_settings()
        evidence_service = CandidateEvidenceService(self.repository)
        candidate_evidence: dict[str, Any] = {}
        for evidence_purpose in self._candidate_evidence_purposes(purpose):
            snapshot = evidence_service.confirmed_snapshot(purpose=evidence_purpose)
            safe_claims = []
            for raw_claim in snapshot.get("claims", []):
                if not isinstance(raw_claim, dict):
                    continue
                safe_claims.append(
                    {
                        key: value
                        for key, value in raw_claim.items()
                        if key != "sourceRef"
                    }
                )
            candidate_evidence[evidence_purpose] = {
                "purpose": evidence_purpose,
                "fingerprint": snapshot.get("fingerprint", ""),
                "evidenceCount": snapshot.get("evidenceCount", 0),
                "claimCount": snapshot.get("claimCount", 0),
                "summaryMarkdown": snapshot.get("summaryMarkdown", ""),
                "claims": safe_claims,
            }
        packet: dict[str, Any] = {
            "contractVersion": "1.0",
            "reasoner": {
                "primary": "codex",
                "fallback": ["deepseek", "zhipu"],
            },
            "candidateProfile": self._profile_for_purpose(profile.to_dict(), purpose),
            "candidateEvidence": candidate_evidence,
            "candidateFactsFingerprint": (
                self.repository.candidate_facts_fingerprint()
                if candidate_evidence
                else ""
            ),
            "scoringSettings": settings.to_dict(),
            "conversationKey": conversation_key.strip(),
            "contextPurpose": purpose,
            "evidenceRules": [
                "只把候选人资料、JD和有来源的研究记录当作事实",
                "缺失信息明确标记未知，不得把准备学习写成已经掌握",
                "所有对外文本先保存为草稿产物",
                "不得通过本控制层执行真实投递或真实发送",
            ],
            "liveExternalWritesEnabled": False,
        }
        if purpose.strip() == "interview_preparation":
            packet["candidateEvidenceReviewQueue"] = (
                self._candidate_evidence_review_queue(evidence_service)
            )
        normalized_opportunity = opportunity_id.strip()
        if not normalized_opportunity:
            top_opportunities = []
            for item in self.repository.list_opportunities():
                if item.data_quality_state != "qualified":
                    continue
                freshness = assessment_freshness(
                    self.repository,
                    item.opportunity_id,
                )
                assessment = self.repository.get_assessment(item.opportunity_id)
                top_opportunities.append(
                    {
                        "opportunityId": item.opportunity_id,
                        "companyName": item.company_name,
                        "jobTitle": item.job_title,
                        "city": item.city,
                        "salaryText": item.salary_text,
                        "dataQualityState": item.data_quality_state,
                        "score": (
                            assessment.total_score
                            if assessment and freshness["current"]
                            else None
                        ),
                        "scoreState": freshness["state"],
                    }
                )
            packet["topOpportunities"] = top_opportunities[:20]
            return packet
        opportunity = self.repository.get_opportunity(normalized_opportunity)
        if opportunity is None:
            raise ValueError("岗位不存在")
        assessment = self.repository.get_assessment(normalized_opportunity)
        drafts = self.repository.list_application_drafts(normalized_opportunity)
        full_draft_purposes = {"application_draft", "hr_reply_draft"}
        event_purposes = {
            "hr_reply_draft",
            "interview_preparation",
            "offer_analysis",
        }
        packet.update(
            {
                "opportunity": opportunity.to_dict(),
                "assessment": (
                    assessment.to_dict()
                    if assessment
                    and purpose not in {"company_research", "job_detail_collection"}
                    else None
                ),
                "researchEvidence": [
                    asdict(item)
                    for item in self.repository.list_research_evidence_context(
                        normalized_opportunity
                    )
                ],
                "jobRequirements": [
                    asdict(item)
                    for item in self.repository.list_job_requirements(
                        normalized_opportunity
                    )
                ],
                "applicationDrafts": (
                    [asdict(item) for item in drafts]
                    if purpose in full_draft_purposes
                    else [
                        {
                            "draftId": item.draft_id,
                            "status": item.status,
                            "version": item.version,
                            "updatedAt": item.updated_at,
                            "approvedAt": item.approved_at,
                        }
                        for item in drafts
                    ]
                ),
                "applicationEvents": (
                    [
                        asdict(item)
                        for item in self.repository.list_events(normalized_opportunity)
                    ]
                    if purpose in event_purposes
                    else []
                ),
            }
        )
        if purpose not in {"company_research", "job_detail_collection"}:
            packet["decisionDossier"] = self.decision_dossier(
                normalized_opportunity
            )
        return packet

    def _claimed_by(
        self,
        work_item_id: str,
        actor: str,
        claim_token: str,
    ) -> CodexWorkItem:
        item = self.repository.validate_codex_work_item_claim(
            work_item_id,
            actor=actor,
            claim_token=claim_token,
        )
        if item is None:
            raise ValueError("Codex工作项领取已过期、已结束或令牌无效")
        return item

    def _validate_work_item_bindings(
        self,
        item: CodexWorkItem,
        *,
        compare_full_state: bool,
    ) -> dict[str, str]:
        if not item.opportunity_id:
            return {}

        from .career_workflow import CareerWorkflowService

        workflow = CareerWorkflowService(self.repository)
        current_bindings = workflow.binding_fingerprints(item.opportunity_id)
        expected_state = str(item.input_payload.get("stateFingerprint", "")).strip()
        core_keys = WORKFLOW_BINDING_KEYS[:3]
        expected_core = {
            key: str(item.input_payload.get(key, "")).strip() for key in core_keys
        }
        has_complete_core = all(expected_core.values())
        if any(expected_core.values()) and not has_complete_core:
            raise ValueError(
                "工作流任务缺少完整事实指纹；当前工作结果已过期，请重新领取"
            )
        if has_complete_core:
            expected_bindings = {**expected_core}
            validation_keys = [*core_keys]
            for contextual_key in (
                "scoringSettingsFingerprint",
                "evidenceFingerprint",
            ):
                expected_value = str(
                    item.input_payload.get(contextual_key, "")
                ).strip()
                if expected_value and not (
                    item.work_type == "company_research"
                    and contextual_key == "evidenceFingerprint"
                ):
                    expected_bindings[contextual_key] = expected_value
                    validation_keys.append(contextual_key)
            if any(
                expected_bindings[key] != current_bindings[key]
                for key in validation_keys
            ):
                raise ValueError(
                    "岗位、画像、要求、证据或评分设置已变化；当前工作结果已过期，请重新领取工作流任务"
                )
            expected_status = str(
                item.input_payload.get("applicationStatus", "")
            ).strip()
            if expected_status:
                current_status = current_bindings["applicationStatus"]
                research_statuses = {"discovered", "researching"}
                allowed_research_transition = (
                    item.work_type == "company_research"
                    and expected_status in research_statuses
                    and current_status in research_statuses
                )
                if not allowed_research_transition and expected_status != current_status:
                    raise ValueError(
                        "岗位流程阶段已变化；当前工作结果已过期，请重新领取工作流任务"
                    )
        if expected_state and compare_full_state:
            # Company research intentionally changes evidence and may move from
            # discovered to researching before its artifact is submitted.
            compare_state = item.work_type != "company_research" or not has_complete_core
            if compare_state:
                current_state = str(
                    workflow.plan(item.opportunity_id).get("stateFingerprint", "")
                )
                if current_state != expected_state:
                    raise ValueError(
                        "岗位、画像或证据已变化；当前工作结果已过期，请重新领取工作流任务"
                    )
        return current_bindings

    def _validate_artifact_completion_bindings(
        self,
        item: CodexWorkItem,
        artifact: CodexArtifact,
    ) -> None:
        current_bindings = self._validate_work_item_bindings(
            item,
            compare_full_state=False,
        )
        if not current_bindings:
            return
        raw_snapshot = artifact.content_payload.get(ARTIFACT_BINDINGS_KEY)
        if not isinstance(raw_snapshot, dict):
            raise ValueError("结构化产物缺少完成绑定快照，不能标记完成")
        snapshot = {
            key: str(raw_snapshot.get(key, "")).strip()
            for key in WORKFLOW_BINDING_KEYS
        }
        if not all(snapshot.values()):
            raise ValueError("结构化产物绑定快照不完整，不能标记完成")
        if any(snapshot[key] != current_bindings[key] for key in WORKFLOW_BINDING_KEYS):
            raise ValueError(
                "结构化产物绑定的画像、JD、要求、证据、评分设置或流程阶段已变化；不能标记完成"
            )

    @staticmethod
    def _work_payload(item: CodexWorkItem) -> dict[str, Any]:
        payload = asdict(item)
        payload.pop("claim_token_hash", None)
        return payload

    @staticmethod
    def _candidate_evidence_purposes(purpose: str) -> tuple[str, ...]:
        normalized = purpose.strip()
        return {
            "general": ("analysis",),
            "job_analysis": ("analysis",),
            "skill_gap_analysis": ("analysis",),
            "application_draft": ("analysis", "resume", "recruiter_chat"),
            "hr_reply_draft": ("recruiter_chat",),
            "interview_preparation": ("interview",),
            "offer_analysis": ("analysis",),
        }.get(normalized, ())

    @staticmethod
    def _candidate_evidence_review_queue(
        evidence_service: CandidateEvidenceService,
    ) -> list[dict[str, Any]]:
        """Expose bounded draft semantics for rehearsal, never as candidate facts."""

        queue: list[dict[str, Any]] = []
        for aggregate in evidence_service.list():
            record = aggregate.get("record")
            if not isinstance(record, dict):
                continue
            if str(record.get("status", "")).strip() == "rejected":
                continue
            claims = []
            for raw_claim in aggregate.get("claims", []):
                if not isinstance(raw_claim, dict):
                    continue
                claims.append(
                    {
                        "claimId": str(raw_claim.get("claim_id", "")).strip(),
                        "claimType": str(
                            raw_claim.get("claim_type", "")
                        ).strip(),
                        "statement": str(
                            raw_claim.get("statement", "")
                        ).strip(),
                        "skills": list(raw_claim.get("skills", [])),
                        "tags": list(raw_claim.get("tags", [])),
                        "useScopes": list(raw_claim.get("use_scopes", [])),
                        "status": str(raw_claim.get("status", "")).strip(),
                    }
                )
            queue.append(
                {
                    "evidenceId": str(record.get("evidence_id", "")).strip(),
                    "evidenceType": str(
                        record.get("evidence_type", "")
                    ).strip(),
                    "title": str(record.get("title", "")).strip(),
                    "status": str(record.get("status", "")).strip(),
                    "objective": str(record.get("objective", "")).strip(),
                    "responsibilities": list(
                        record.get("responsibilities", [])
                    ),
                    "technicalStack": list(
                        record.get("technical_stack", [])
                    ),
                    "challenges": list(record.get("challenges", [])),
                    "actions": list(record.get("actions", [])),
                    "verifiableResults": list(
                        record.get("verifiable_results", [])
                    ),
                    "claims": claims,
                    "policy": (
                        "仅供生成待核对叙事、复习清单和面试官问题；"
                        "不得作为候选人已确认事实或AI候选人回答依据。"
                    ),
                }
            )
        return queue[:100]

    @staticmethod
    def _profile_for_purpose(
        profile: dict[str, Any],
        purpose: str,
    ) -> dict[str, Any]:
        normalized = purpose.strip()
        if normalized in {"company_research", "job_detail_collection"}:
            return {}
        allowed_by_purpose = {
            "requirements_sync": {"education", "major", "skills"},
            "skill_gap_analysis": {
                "education",
                "major",
                "skills",
                "capability_summary",
            },
            "job_analysis": {
                "education",
                "major",
                "skills",
                "target_roles",
                "preferred_cities",
                "preferred_industries",
                "salary_min_k",
                "salary_max_k",
                "capability_summary",
            },
        }
        allowed = allowed_by_purpose.get(normalized)
        if allowed is None:
            # Full drafting contexts still exclude direct identity and private constraints.
            allowed = set(profile) - {"display_name", "personal_constraints"}
        return {key: value for key, value in profile.items() if key in allowed}

    def _audit(
        self,
        *,
        actor: str,
        event_type: str,
        work_item_id: str,
        payload: dict[str, Any],
    ) -> None:
        self.repository.save_codex_audit_event(
            CodexAuditEvent(
                audit_id=f"codex_audit_{uuid4().hex}",
                actor=actor,
                event_type=event_type,
                payload=payload,
                work_item_id=work_item_id,
            )
        )
