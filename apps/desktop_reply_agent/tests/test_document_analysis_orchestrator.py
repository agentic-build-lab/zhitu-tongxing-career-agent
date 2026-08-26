from __future__ import annotations

from hashlib import sha256

from desktop_reply_agent.candidate_evidence import CandidateEvidenceService
from desktop_reply_agent.career_models import JobOpportunity
from desktop_reply_agent.career_store import CareerRepository
from desktop_reply_agent.document_analysis_orchestrator import DocumentAnalysisOrchestrator
from desktop_reply_agent.offer_decision import OfferDecisionRepository
from desktop_reply_agent.source_document_models import SourceDocument, SourceDocumentSegment
from desktop_reply_agent.source_document_repository import SourceDocumentRepository


class _Model:
    def __init__(self, *, provider="deepseek", model="deepseek-chat"):
        self.provider = provider
        self.model = model
        self.generate_call_count = 0

    def selected_reasoner(self):
        return {"provider": self.provider, "model": self.model}

    def generate_structured(self, system_prompt, payload):
        self.generate_call_count += 1
        segment = payload["context"]["segments"][0]
        if "候选人资料拆解器" in system_prompt:
            return {
                "records": [
                    {
                        "evidenceType": "project",
                        "title": "职业代理项目",
                        "objective": "搭建可审计的职业代理",
                        "responsibilities": ["实现本地资料链路"],
                        "technicalStack": ["Python"],
                        "challenges": ["事实边界"],
                        "actions": ["增加草稿复核门"],
                        "verifiableResults": [],
                        "retrospective": "保持来源可追溯",
                        "claims": [
                            {
                                "claimType": "experience",
                                "statement": "实现了本地资料抽取与事实草稿链路",
                                "canonicalName": "文档事实链路",
                                "skills": ["Python"],
                                "tags": ["AI Agent"],
                                "metrics": [],
                                "useScopes": ["analysis", "resume"],
                                "sourceAnchors": [
                                    {
                                        "segmentId": segment["segmentId"],
                                        "excerpt": "实现了本地资料抽取与事实草稿链路",
                                    }
                                ],
                            }
                        ],
                    }
                ]
            }
        return {
            "claims": [
                {
                    "termCode": "work_location",
                    "value": "北京",
                    "segmentId": segment["segmentId"],
                    "sourceExcerpt": "工作地点：北京",
                    "confidence": 98,
                    "normalizationNote": "按原文记录",
                }
            ]
        }


def _save_document(repository, *, kind, owner_type, owner_id, text, name):
    document_id = f"source_{kind}"
    segment = SourceDocumentSegment(
        segment_id=f"segment_{kind}",
        document_id=document_id,
        ordinal=1,
        locator={"kind": "text_lines", "line_start": 1, "line_end": 1},
        text=text,
    ).with_hashes()
    document = SourceDocument(
        document_id=document_id,
        document_kind=kind,
        owner_type=owner_type,
        owner_id=owner_id,
        display_name=name,
        file_suffix=".txt",
        source_path=f"C:/private/{name}",
        file_sha256=sha256(name.encode("utf-8")).hexdigest(),
        text_sha256=sha256(text.encode("utf-8")).hexdigest(),
        byte_size=len(text.encode("utf-8")),
        extracted_characters=len(text),
        segment_count=1,
        extraction_method="utf8_text",
        extractor_version="source_document_extractor_v1",
        extraction_status="extracted",
        codex_access_granted=True,
    )
    SourceDocumentRepository(repository).save_import(document, [segment])
    return document


def test_standalone_api_creates_candidate_draft_with_provider_audit(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    document = _save_document(
        repository,
        kind="candidate",
        owner_type="candidate_profile",
        owner_id="primary",
        text="项目经历：实现了本地资料抽取与事实草稿链路。",
        name="项目经历.txt",
    )
    result = DocumentAnalysisOrchestrator(repository, _Model()).analyze(
        document.document_id,
        "candidate",
    )

    assert result["mode"] == "standalone_api"
    assert result["provider"] == "deepseek"
    assert result["confirmationPerformed"] is False
    assert result["evidenceRecords"][0]["record"]["status"] == "draft"
    assert result["analysisRun"]["provider"] == "deepseek"


def test_standalone_api_creates_only_unreviewed_offer_claim(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.upsert_opportunity(
        JobOpportunity(
            opportunity_id="job_offer",
            company_name="示例公司",
            job_title="自动化工程师",
        )
    )
    _, version = OfferDecisionRepository(repository).create_offer("job_offer")
    document = _save_document(
        repository,
        kind="offer",
        owner_type="offer_version",
        owner_id=version.offer_version_id,
        text="工作地点：北京。",
        name="Offer.txt",
    )
    result = DocumentAnalysisOrchestrator(repository, _Model()).analyze(
        document.document_id,
        "offer",
    )

    assert result["mode"] == "standalone_api"
    assert result["reviewed"] is False
    claims = OfferDecisionRepository(repository).list_claims(version.offer_version_id)
    assert len(claims) == 1
    assert claims[0].review_status.value == "unreviewed"


def test_candidate_input_cache_skips_duplicate_model_call_and_force_refreshes(
    tmp_path,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    document = _save_document(
        repository,
        kind="candidate",
        owner_type="candidate_profile",
        owner_id="primary",
        text="项目经历：实现了本地资料抽取与事实草稿链路。",
        name="项目经历.txt",
    )
    model = _Model()
    orchestrator = DocumentAnalysisOrchestrator(repository, model)

    first = orchestrator.analyze(document.document_id, "candidate")
    second = orchestrator.analyze(document.document_id, "candidate")

    assert model.generate_call_count == 1
    assert first["cacheHit"] is False
    assert first["modelCallPerformed"] is True
    assert first["analysisUsage"]["usedSegments"][0]["segmentId"]
    assert first["analysisUsage"]["returnedCharacters"] > 0
    assert first["analysisUsage"]["estimatedTokens"] > 0
    assert first["analysisUsage"]["tokenCountIsEstimated"] is True
    assert first["analysisUsage"]["estimatedTokensSaved"] == 0
    assert second["cacheHit"] is True
    assert second["cacheValid"] is True
    assert second["modelCallPerformed"] is False
    assert second["analysisUsage"]["cacheHit"] is True
    assert second["analysisUsage"]["estimatedTokensSaved"] == second[
        "analysisUsage"
    ]["estimatedTokens"]
    assert second["evidenceRecords"][0]["record"]["evidence_id"] == first[
        "evidenceRecords"
    ][0]["record"]["evidence_id"]

    refreshed = orchestrator.analyze(
        document.document_id,
        "candidate",
        force_refresh=True,
    )
    assert model.generate_call_count == 2
    assert refreshed["cacheHit"] is False
    assert refreshed["modelCallPerformed"] is True


def test_offer_input_cache_is_scoped_by_provider_and_model(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.upsert_opportunity(
        JobOpportunity(
            opportunity_id="job_cache_offer",
            company_name="示例公司",
            job_title="自动化工程师",
        )
    )
    _, version = OfferDecisionRepository(repository).create_offer("job_cache_offer")
    document = _save_document(
        repository,
        kind="offer",
        owner_type="offer_version",
        owner_id=version.offer_version_id,
        text="工作地点：北京。",
        name="缓存Offer.txt",
    )
    model = _Model()
    orchestrator = DocumentAnalysisOrchestrator(repository, model)

    first = orchestrator.analyze(document.document_id, "offer")
    replay = orchestrator.analyze(document.document_id, "offer")

    assert model.generate_call_count == 1
    assert first["cacheHit"] is False
    assert replay["cacheHit"] is True
    assert replay["modelCallPerformed"] is False

    model.model = "deepseek-reasoner"
    changed_model = orchestrator.analyze(document.document_id, "offer")
    assert model.generate_call_count == 2
    assert changed_model["cacheHit"] is False
    assert changed_model["model"] == "deepseek-reasoner"


def test_deleted_candidate_draft_returns_explicit_invalid_cache_without_crash(
    tmp_path,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    document = _save_document(
        repository,
        kind="candidate",
        owner_type="candidate_profile",
        owner_id="primary",
        text="项目经历：实现了本地资料抽取与事实草稿链路。",
        name="待删除草稿.txt",
    )
    model = _Model()
    orchestrator = DocumentAnalysisOrchestrator(repository, model)
    first = orchestrator.analyze(document.document_id, "candidate")
    record = first["evidenceRecords"][0]["record"]
    assert CandidateEvidenceService(repository).delete(
        record["evidence_id"],
        expected_version=record["version"],
    ) is True

    replay = orchestrator.analyze(document.document_id, "candidate")

    assert model.generate_call_count == 1
    assert replay["cacheHit"] is True
    assert replay["cacheValid"] is False
    assert replay["cacheInvalidated"] is True
    assert replay["cacheInvalidReason"] == "cached_candidate_draft_missing"
    assert replay["requiresFreshDraft"] is True
    assert replay["evidenceRecords"] == []
