from __future__ import annotations

from typing import Any
from uuid import uuid4

from .candidate_evidence import CandidateEvidenceService
from .candidate_document_proposal import CandidateDocumentProposalService
from .candidate_document_reasoner import CareerCandidateDocumentReasoner
from .document_context_projection import DocumentContextProjectionService
from .offer_decision import OfferDecisionRepository
from .offer_document_proposal import OfferDocumentProposalService
from .offer_document_reasoner import CareerOfferDocumentReasoner
from .offer_models import OFFER_TERM_CODES
from .source_document_models import DocumentAnalysisRun, semantic_fingerprint
from .source_document_repository import SourceDocumentRepository


INPUT_CACHE_VERSION = "document_analysis_request_cache_v1"
INPUT_CACHE_KIND = "orchestrator_input_cache"


class DocumentAnalysisOrchestrator:
    """Run the configured API model while preserving local review boundaries."""

    def __init__(self, career_repository: object, model_service: object) -> None:
        self.career_repository = career_repository
        self.model_service = model_service
        self.source_repository = SourceDocumentRepository(career_repository)
        self.context_service = DocumentContextProjectionService(self.source_repository)

    @staticmethod
    def _request_fingerprint(
        *,
        analysis_kind: str,
        context: dict[str, Any],
        provider: str,
        model: str,
        request: dict[str, Any],
    ) -> str:
        return semantic_fingerprint(
            {
                "cacheVersion": INPUT_CACHE_VERSION,
                "analysisKind": analysis_kind,
                "documentContentFingerprint": context["document"][
                    "contentFingerprint"
                ],
                "contextFingerprint": context["fingerprint"],
                "provider": provider.strip().casefold(),
                "model": model.strip(),
                "request": request,
            }
        )

    @staticmethod
    def _with_analysis_usage(
        response: dict[str, Any],
        context: dict[str, Any],
        *,
        cache_hit: bool,
    ) -> dict[str, Any]:
        source = context.get("analysisUsage", {})
        usage = dict(source) if isinstance(source, dict) else {}
        estimated_tokens = int(usage.get("estimatedTokens", 0) or 0)
        usage.update(
            {
                "cacheHit": cache_hit,
                "estimatedTokensSaved": estimated_tokens if cache_hit else 0,
                "tokenCountIsEstimated": True,
            }
        )
        return {**response, "analysisUsage": usage}

    def _cached_response(
        self,
        *,
        document_id: str,
        analysis_kind: str,
        provider: str,
        model: str,
        request_fingerprint: str,
    ) -> tuple[DocumentAnalysisRun, dict[str, Any]] | None:
        runs = self.source_repository.list_completed_analysis_runs_by_input(
            document_id=document_id,
            analysis_kind=analysis_kind,
            provider=provider,
            model=model,
            input_fingerprint=request_fingerprint,
        )
        for run in runs:
            envelope = run.result
            if (
                envelope.get("cacheVersion") != INPUT_CACHE_VERSION
                or envelope.get("cacheKind") != INPUT_CACHE_KIND
                or envelope.get("requestFingerprint") != request_fingerprint
                or not isinstance(envelope.get("response"), dict)
            ):
                continue
            return run, dict(envelope["response"])
        return None

    def _store_cached_response(
        self,
        *,
        document_id: str,
        analysis_kind: str,
        provider: str,
        model: str,
        request_fingerprint: str,
        context: dict[str, Any],
        response: dict[str, Any],
    ) -> None:
        generation_id = uuid4().hex
        envelope = {
            "cacheVersion": INPUT_CACHE_VERSION,
            "cacheKind": INPUT_CACHE_KIND,
            "requestFingerprint": request_fingerprint,
            "contextFingerprint": context["fingerprint"],
            "response": response,
            "generationId": generation_id,
        }
        output_fingerprint = semantic_fingerprint(envelope)
        run = DocumentAnalysisRun(
            analysis_run_id=f"document_input_cache_{generation_id}",
            document_id=document_id,
            analysis_kind=analysis_kind,
            provider=provider.strip().casefold(),
            model=model.strip(),
            input_fingerprint=request_fingerprint,
            output_fingerprint=output_fingerprint,
            used_segment_ids=[
                str(item["segmentId"])
                for item in context.get("segments", [])
                if str(item.get("segmentId", "")).strip()
            ],
            result={},
            status="processing",
        )
        claimed_run, claimed = self.source_repository.claim_analysis_run(run)
        if claimed:
            self.source_repository.complete_analysis_run(
                claimed_run.analysis_run_id,
                envelope,
            )

    @staticmethod
    def _candidate_evidence_ids(response: dict[str, Any]) -> list[str]:
        analysis_run = response.get("analysisRun")
        if isinstance(analysis_run, dict):
            result = analysis_run.get("result")
            if isinstance(result, dict) and isinstance(
                result.get("evidenceDraftIds"), list
            ):
                return [
                    str(value).strip()
                    for value in result["evidenceDraftIds"]
                    if str(value).strip()
                ]
        records = response.get("evidenceRecords")
        if not isinstance(records, list):
            return []
        evidence_ids: list[str] = []
        for aggregate in records:
            record = aggregate.get("record") if isinstance(aggregate, dict) else None
            if isinstance(record, dict) and str(record.get("evidence_id", "")).strip():
                evidence_ids.append(str(record["evidence_id"]).strip())
        return evidence_ids

    def _candidate_cache_replay(
        self,
        *,
        cache_run: DocumentAnalysisRun,
        response: dict[str, Any],
        provider: str,
        model: str,
    ) -> dict[str, Any]:
        evidence_ids = self._candidate_evidence_ids(response)
        current_records: list[dict[str, Any]] = []
        analysis_run = response.get("analysisRun")
        analysis_result = (
            analysis_run.get("result") if isinstance(analysis_run, dict) else None
        )
        no_grounded_facts = (
            isinstance(analysis_result, dict)
            and analysis_result.get("status") == "no_grounded_facts"
        )
        try:
            if not evidence_ids and not no_grounded_facts:
                raise ValueError("缓存中没有候选人证据草稿标识")
            evidence_service = CandidateEvidenceService(
                self.career_repository  # type: ignore[arg-type]
            )
            current_records = [
                evidence_service.get(evidence_id) for evidence_id in evidence_ids
            ]
        except ValueError:
            return {
                "mode": "standalone_api",
                "provider": provider,
                "model": model,
                "analysisRun": response.get("analysisRun", cache_run.to_dict()),
                "evidenceRecords": [],
                "confirmationPerformed": False,
                "idempotentReplay": True,
                "cacheHit": True,
                "cacheValid": False,
                "cacheInvalidated": True,
                "cacheInvalidReason": "cached_candidate_draft_missing",
                "requiresFreshDraft": True,
                "modelCallPerformed": False,
            }
        return {
            **response,
            "evidenceRecords": current_records,
            "idempotentReplay": True,
            "cacheHit": True,
            "cacheValid": True,
            "modelCallPerformed": False,
        }

    def _offer_cache_replay(
        self,
        *,
        cache_run: DocumentAnalysisRun,
        response: dict[str, Any],
        provider: str,
        model: str,
        offer_version_id: str,
    ) -> dict[str, Any]:
        expected_claim_ids = {
            str(value).strip()
            for value in response.get("claimIds", [])
            if str(value).strip()
        }
        offer_repository = OfferDecisionRepository(self.career_repository)  # type: ignore[arg-type]
        version = offer_repository.get_version(offer_version_id)
        current_claim_ids = (
            {
                claim.claim_id
                for claim in offer_repository.list_claims(offer_version_id)
            }
            if version is not None
            else set()
        )
        no_grounded_facts = response.get("status") == "no_grounded_facts"
        if (
            (not expected_claim_ids and not no_grounded_facts)
            or not expected_claim_ids.issubset(current_claim_ids)
        ):
            return {
                "mode": "standalone_api",
                "provider": provider,
                "model": model,
                "analysisRun": response.get("analysisRunId", cache_run.analysis_run_id),
                "claimIds": [],
                "claimCount": 0,
                "reviewed": False,
                "confirmed": False,
                "idempotentReplay": True,
                "cacheHit": True,
                "cacheValid": False,
                "cacheInvalidated": True,
                "cacheInvalidReason": "cached_offer_claim_missing",
                "requiresFreshDraft": True,
                "modelCallPerformed": False,
                "liveExternalWritesEnabled": False,
            }
        return {
            **response,
            "idempotentReplay": True,
            "created": False,
            "cacheHit": True,
            "cacheValid": True,
            "modelCallPerformed": False,
        }

    def analyze_candidate(
        self,
        document_id: str,
        *,
        profile_id: str = "primary",
        force_refresh: bool = False,
    ) -> dict[str, Any]:
        if not isinstance(force_refresh, bool):
            raise ValueError("force_refresh 必须是布尔值")
        context = self.context_service.get_context(
            document_id,
            query="项目 工作 实习 教育 技能 证书 成果 职责 难点",
            term_codes=(
                "project",
                "work_experience",
                "education",
                "skills",
                "certificates",
            ),
            max_chars=24_000,
        )
        if not context.get("segments"):
            raise ValueError("候选人资料没有可供分析的文字片段")
        reasoner = CareerCandidateDocumentReasoner(self.model_service)  # type: ignore[arg-type]
        selected = reasoner.selected_reasoner()
        request = {
            "purpose": "candidate_evidence_drafts",
            "profileId": profile_id,
            "confirmationRequired": True,
        }
        request_fingerprint = self._request_fingerprint(
            analysis_kind="candidate_evidence",
            context=context,
            provider=selected["provider"],
            model=selected["model"],
            request=request,
        )
        if not force_refresh:
            cached = self._cached_response(
                document_id=document_id,
                analysis_kind="candidate_evidence",
                provider=selected["provider"],
                model=selected["model"],
                request_fingerprint=request_fingerprint,
            )
            if cached is not None:
                cache_run, response = cached
                return self._with_analysis_usage(
                    self._candidate_cache_replay(
                        cache_run=cache_run,
                        response=response,
                        provider=selected["provider"],
                        model=selected["model"],
                    ),
                    context,
                    cache_hit=True,
                )
        proposal = reasoner.propose_candidate_evidence(
            context=context,
            request=request,
            provider=selected["provider"],
            model=selected["model"],
        )
        if reasoner.selected_reasoner() != selected:
            raise RuntimeError("候选人资料分析期间模型配置已变化，请重新分析")
        try:
            result = CandidateDocumentProposalService(
                self.career_repository,  # type: ignore[arg-type]
                self.source_repository,
            ).submit_model_proposal(
                document_id=document_id,
                expected_document_fingerprint=str(
                    context["document"]["contentFingerprint"]
                ),
                proposal=proposal,
                profile_id=profile_id,
                provider=selected["provider"],
                model=selected["model"],
            )
        except (ValueError, RuntimeError) as error:
            if "候选人证据不存在" not in str(error):
                raise
            return self._with_analysis_usage({
                "mode": "standalone_api",
                "provider": selected["provider"],
                "model": selected["model"],
                "evidenceRecords": [],
                "confirmationPerformed": False,
                "idempotentReplay": True,
                "cacheHit": False,
                "cacheValid": False,
                "cacheInvalidated": True,
                "cacheInvalidReason": "cached_candidate_draft_missing",
                "requiresFreshDraft": True,
                "modelCallPerformed": True,
            }, context, cache_hit=False)
        response = {
            **result,
            "mode": "standalone_api",
            "provider": selected["provider"],
            "model": selected["model"],
            "cacheHit": False,
            "cacheValid": True,
            "modelCallPerformed": True,
        }
        response = self._with_analysis_usage(response, context, cache_hit=False)
        self._store_cached_response(
            document_id=document_id,
            analysis_kind="candidate_evidence",
            provider=selected["provider"],
            model=selected["model"],
            request_fingerprint=request_fingerprint,
            context=context,
            response=response,
        )
        return response

    def analyze_offer(
        self,
        document_id: str,
        *,
        offer_version_id: str,
        document_source_type: str = "offer_document",
        force_refresh: bool = False,
    ) -> dict[str, Any]:
        if not isinstance(force_refresh, bool):
            raise ValueError("force_refresh 必须是布尔值")
        context = self.context_service.get_context(
            document_id,
            query="薪资 奖金 试用期 工时 地点 合同 竞业 职责 团队 晋升",
            term_codes=sorted(OFFER_TERM_CODES),
            max_chars=24_000,
        )
        if not context.get("segments"):
            raise ValueError("Offer资料没有可供分析的文字片段")
        reasoner = CareerOfferDocumentReasoner(self.model_service)  # type: ignore[arg-type]
        selected_before = reasoner.selected_reasoner()
        request = {
            "purpose": "offer_unreviewed_claims",
            "offerVersionId": offer_version_id,
            "confirmationRequired": True,
        }
        request_fingerprint = self._request_fingerprint(
            analysis_kind="offer_terms",
            context=context,
            provider=selected_before["provider"],
            model=selected_before["model"],
            request={**request, "documentSourceType": document_source_type},
        )
        if not force_refresh:
            cached = self._cached_response(
                document_id=document_id,
                analysis_kind="offer_terms",
                provider=selected_before["provider"],
                model=selected_before["model"],
                request_fingerprint=request_fingerprint,
            )
            if cached is not None:
                cache_run, response = cached
                return self._with_analysis_usage(
                    self._offer_cache_replay(
                        cache_run=cache_run,
                        response=response,
                        provider=selected_before["provider"],
                        model=selected_before["model"],
                        offer_version_id=offer_version_id,
                    ),
                    context,
                    cache_hit=True,
                )
        proposal = reasoner.propose(
            context=context,
            request=request,
        )
        selected_after = reasoner.selected_reasoner()
        if selected_after != selected_before:
            raise RuntimeError("Offer资料分析期间模型配置已变化，请重新分析")
        result = OfferDocumentProposalService(self.career_repository).submit(
            offer_version_id=offer_version_id,
            document_id=document_id,
            document_fingerprint=str(context["document"]["contentFingerprint"]),
            proposals=proposal["claims"],
            document_source_type=document_source_type,
            provider=selected_before["provider"],
            model=selected_before["model"],
            actor="model",
        )
        response = {
            **result,
            "mode": "standalone_api",
            "provider": selected_before["provider"],
            "model": selected_before["model"],
            "cacheHit": False,
            "cacheValid": True,
            "modelCallPerformed": True,
        }
        response = self._with_analysis_usage(response, context, cache_hit=False)
        self._store_cached_response(
            document_id=document_id,
            analysis_kind="offer_terms",
            provider=selected_before["provider"],
            model=selected_before["model"],
            request_fingerprint=request_fingerprint,
            context=context,
            response=response,
        )
        return response

    def analyze(
        self,
        document_id: str,
        document_kind: str,
        *,
        force_refresh: bool = False,
    ) -> dict[str, Any]:
        document = self.source_repository.get_document(document_id)
        if document is None:
            raise ValueError("资料文档不存在")
        if document.document_kind != document_kind.strip():
            raise ValueError("资料文档类型与分析请求不一致")
        if document.document_kind == "candidate":
            return self.analyze_candidate(
                document.document_id,
                profile_id=document.owner_id or "primary",
                force_refresh=force_refresh,
            )
        if document.document_kind == "offer":
            return self.analyze_offer(
                document.document_id,
                offer_version_id=document.owner_id,
                force_refresh=force_refresh,
            )
        raise ValueError("通用资料请授权后交由Codex按需读取，不会自动写入事实库")
