from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Sequence

from PIL import Image
import pytest

from desktop_reply_agent.career_store import CareerRepository
from desktop_reply_agent.source_document_multimodal_ingestion import (
    ImageAnalysisContext,
    OcrRecognition,
    SourceDocumentMultimodalIngestionService,
    VisualRecognition,
)
from desktop_reply_agent.source_document_multimodal_models import BoundingBox
from desktop_reply_agent.source_document_multimodal_repository import (
    SourceDocumentMultimodalRepository,
)
from desktop_reply_agent.source_document_multimodal_review import (
    CandidateDocumentMultimodalReviewService,
)
from desktop_reply_agent.source_document_multimodal_vault import (
    SourceDocumentMultimodalVaultService,
)
from desktop_reply_agent.source_document_repository import SourceDocumentRepository


@dataclass
class _LocalOcr:
    confidence: float = 0.42
    provider_id: str = "review_local_ocr"
    version: str = "1.0"
    local_only: bool = True

    def recognize(
        self,
        image: Image.Image,
        *,
        context: ImageAnalysisContext,
    ) -> Sequence[OcrRecognition]:
        return [
            OcrRecognition(
                text="待本人核对的低置信 OCR 草稿",
                bounding_box=BoundingBox(
                    x=1,
                    y=2,
                    width=image.width - 2,
                    height=image.height - 3,
                    image_width=image.width,
                    image_height=image.height,
                ),
                confidence=self.confidence,
            )
        ]


@dataclass
class _ExternalVisualAnalyzer:
    provider_id: str = "review_external_visual"
    version: str = "2.1"
    external: bool = True
    calls: list[tuple[tuple[int, int], ImageAnalysisContext]] = field(
        default_factory=list
    )

    def analyze(
        self,
        image: Image.Image,
        *,
        context: ImageAnalysisContext,
    ) -> Sequence[VisualRecognition]:
        self.calls.append((image.size, context))
        return [
            VisualRecognition(
                summary="只针对用户所选区域形成的架构图推断草稿",
                confidence=0.72,
            )
        ]


def _import_image(
    tmp_path: Path,
    *,
    analyzer: _ExternalVisualAnalyzer | None = None,
    document_kind: str = "candidate",
    owner_type: str = "candidate_profile",
    owner_id: str = "primary",
):
    career = CareerRepository(tmp_path / "career.sqlite3")
    multimodal = SourceDocumentMultimodalRepository(career)
    ingestion = SourceDocumentMultimodalIngestionService(
        multimodal,
        ocr_provider=_LocalOcr(),
        visual_analyzer=analyzer,
    )
    vault = SourceDocumentMultimodalVaultService(
        SourceDocumentRepository(career),
        ingestion,
    )
    source = tmp_path / f"{document_kind}_private_scan.png"
    Image.new("RGB", (40, 20), "white").save(source, format="PNG")
    imported = vault.import_document(
        source,
        document_kind=document_kind,
        owner_type=owner_type,
        owner_id=owner_id,
    )
    return career, ingestion, vault, imported


def test_review_workspace_matches_frozen_dto_and_hides_private_path(
    tmp_path: Path,
) -> None:
    career, _ingestion, _vault, imported = _import_image(tmp_path)
    service = CandidateDocumentMultimodalReviewService(career)

    workspace = service.review_workspace(imported.document.document_id)

    assert workspace["contractVersion"] == "candidate_document_multimodal_web_v1"
    assert workspace["documentId"] == imported.document.document_id
    assert workspace["run"]["runId"] == imported.bundle.run.run_id
    assert workspace["pendingReview"] == {
        "ocrSpanCount": 1,
        "visualDraftCount": 0,
        "lowConfidenceCount": 1,
    }
    item = workspace["ocrSpans"][0]
    assert item["itemType"] == "ocr_span"
    assert item["pageIndex"] == 0
    assert item["imageIndex"] == 1
    assert item["boundingBox"] == {
        "x": 1,
        "y": 2,
        "width": 38,
        "height": 17,
        "imageWidth": 40,
        "imageHeight": 20,
    }
    assert item["engine"] == "review_local_ocr"
    assert item["confidence"] == pytest.approx(0.42)
    assert item["lowConfidenceThreshold"] == pytest.approx(0.85)
    assert item["lowConfidence"] is True
    assert item["reviewState"] == "pending"
    assert item["factStatus"] == "draft_only"
    assert item["resumeEligible"] is False
    assert item["recruiterChatEligible"] is False
    assert str(tmp_path.resolve()) not in str(workspace)
    assert workspace["externalCallsPerformed"] is False


def test_accept_creates_only_empty_claim_evidence_draft_and_is_idempotent(
    tmp_path: Path,
) -> None:
    career, _ingestion, _vault, imported = _import_image(tmp_path)
    service = CandidateDocumentMultimodalReviewService(career)
    review = service.review_workspace(imported.document.document_id)
    item = review["ocrSpans"][0]

    accepted = service.decide(
        imported.document.document_id,
        item["spanId"],
        item_type=item["itemType"],
        action="accept_as_evidence_draft",
        expected_item_fingerprint=item["fingerprint"],
        expected_review_fingerprint=review["reviewFingerprint"],
        corrected_text="本人核对：这是项目架构图中的数据处理模块。",
    )

    assert accepted["candidateFactCreated"] is False
    assert accepted["resumeEligible"] is False
    assert accepted["recruiterChatEligible"] is False
    assert accepted["evidenceDraftId"]
    evidence = career.get_candidate_evidence_record(accepted["evidenceDraftId"])
    assert evidence is not None
    assert evidence.status.value == "draft"
    assert career.list_candidate_claims(evidence.evidence_id) == []
    refreshed = service.review_workspace(imported.document.document_id)
    assert refreshed["pendingReview"]["ocrSpanCount"] == 0
    replay = service.decide(
        imported.document.document_id,
        item["spanId"],
        item_type=item["itemType"],
        action="accept_as_evidence_draft",
        expected_item_fingerprint=item["fingerprint"],
        expected_review_fingerprint=review["reviewFingerprint"],
        corrected_text="本人核对：这是项目架构图中的数据处理模块。",
    )
    assert replay == accepted
    with pytest.raises(RuntimeError, match="terminal"):
        service.decide(
            imported.document.document_id,
            item["spanId"],
            item_type=item["itemType"],
            action="reject",
            expected_item_fingerprint=item["fingerprint"],
            expected_review_fingerprint=review["reviewFingerprint"],
        )


def test_reject_is_audited_without_candidate_evidence(tmp_path: Path) -> None:
    career, _ingestion, _vault, imported = _import_image(tmp_path)
    service = CandidateDocumentMultimodalReviewService(career)
    review = service.review_workspace(imported.document.document_id)
    item = review["ocrSpans"][0]

    rejected = service.decide(
        imported.document.document_id,
        item["spanId"],
        item_type="ocr_span",
        action="reject",
        expected_item_fingerprint=item["fingerprint"],
        expected_review_fingerprint=review["reviewFingerprint"],
    )

    assert rejected["evidenceDraftId"] == ""
    assert career.list_candidate_evidence_records(profile_id="primary") == []
    assert service.review_workspace(imported.document.document_id)["pendingReview"][
        "ocrSpanCount"
    ] == 0
    with pytest.raises(ValueError, match="must not include"):
        service.decide(
            imported.document.document_id,
            item["spanId"],
            item_type="ocr_span",
            action="reject",
            expected_item_fingerprint=item["fingerprint"],
            expected_review_fingerprint=review["reviewFingerprint"],
            corrected_text="unrelated",
        )


def test_authorization_is_finite_scoped_and_revocation_is_idempotent(
    tmp_path: Path,
) -> None:
    analyzer = _ExternalVisualAnalyzer()
    career, ingestion, _vault, imported = _import_image(tmp_path, analyzer=analyzer)
    service = CandidateDocumentMultimodalReviewService(
        career,
        multimodal_ingestion=ingestion,
    )
    expires_at = (datetime.now(timezone.utc) + timedelta(minutes=15)).isoformat()

    granted = service.grant_external_visual_authorization(
        imported.document.document_id,
        expected_document_fingerprint=imported.document.content_fingerprint,
        analyzer=analyzer.provider_id,
        purpose="仅分析本人显式框选的架构图区域",
        expires_at=expires_at,
        confirmed=True,
    )

    assert granted["status"] == "granted"
    assert granted["externalCallPerformed"] is False
    assert analyzer.calls == []
    review = service.review_workspace(imported.document.document_id)
    assert review["externalVisualAnalysis"]["activeAuthorization"] == granted
    revoked = service.revoke_external_visual_authorization(
        imported.document.document_id,
        granted["authorizationId"],
        confirmed=True,
    )
    replay = service.revoke_external_visual_authorization(
        imported.document.document_id,
        granted["authorizationId"],
        confirmed=True,
    )
    assert revoked["status"] == "revoked"
    assert replay == revoked
    assert analyzer.calls == []


def test_external_visual_analysis_crops_exact_region_and_stays_draft_only(
    tmp_path: Path,
) -> None:
    analyzer = _ExternalVisualAnalyzer()
    career, ingestion, _vault, imported = _import_image(tmp_path, analyzer=analyzer)
    service = CandidateDocumentMultimodalReviewService(
        career,
        multimodal_ingestion=ingestion,
    )
    authorization = service.grant_external_visual_authorization(
        imported.document.document_id,
        expected_document_fingerprint=imported.document.content_fingerprint,
        analyzer=analyzer.provider_id,
        purpose="只分析本人所选的项目架构图局部",
        expires_at=(datetime.now(timezone.utc) + timedelta(minutes=15)).isoformat(),
        confirmed=True,
    )

    result = service.run_external_visual_analysis(
        imported.document.document_id,
        expected_document_fingerprint=imported.document.content_fingerprint,
        authorization_id=authorization["authorizationId"],
        selections=[
            {
                "pageIndex": 0,
                "imageIndex": 1,
                "boundingBox": {
                    "x": 10,
                    "y": 5,
                    "width": 20,
                    "height": 10,
                    "imageWidth": 40,
                    "imageHeight": 20,
                },
            }
        ],
    )

    assert result == {
        "selectedRegionCount": 1,
        "externalCallPerformed": True,
        "candidateFactCreated": False,
        "resumeEligible": False,
        "recruiterChatEligible": False,
    }
    assert len(analyzer.calls) == 1
    image_size, context = analyzer.calls[0]
    assert image_size == (20, 10)
    assert (context.page_index, context.image_index) == (0, 1)
    review = service.review_workspace(imported.document.document_id)
    assert review["pendingReview"]["visualDraftCount"] == 1
    draft = review["visualDrafts"][0]
    assert draft["boundingBox"] == {
        "x": 10,
        "y": 5,
        "width": 20,
        "height": 10,
        "imageWidth": 40,
        "imageHeight": 20,
    }
    assert draft["reviewState"] == "pending"
    assert draft["factStatus"] == "draft_only"
    assert draft["resumeEligible"] is False
    assert draft["recruiterChatEligible"] is False


def test_workspace_is_candidate_primary_only_and_matches_frozen_capabilities(
    tmp_path: Path,
) -> None:
    career, _ingestion, vault, imported = _import_image(tmp_path)
    generic_path = tmp_path / "generic_private_scan.png"
    Image.new("RGB", (20, 10), "white").save(generic_path, format="PNG")
    vault.import_document(
        generic_path,
        document_kind="generic",
        owner_type="none",
        owner_id="",
    )

    workspace = CandidateDocumentMultimodalReviewService(career).workspace()

    assert workspace["contractVersion"] == "candidate_document_multimodal_web_v1"
    assert workspace["summary"] == {
        "documentCount": 1,
        "pendingOcrCount": 1,
        "pendingVisualCount": 0,
        "lowConfidenceCount": 1,
        "externalVisualAuthorizationCount": 0,
    }
    assert [item["documentId"] for item in workspace["documents"]] == [
        imported.document.document_id
    ]
    supported = workspace["capabilities"]["supportedExtensions"]
    assert {".png", ".jpeg", ".tiff", ".pdf", ".docx"} <= set(
        supported["p0"]
    )
    assert {".csv", ".xlsx", ".pptx", ".html", ".rtf", ".odt"} <= set(
        supported["p1"]
    )
    assert supported["conditional"] == [".doc"]
    assert workspace["capabilities"]["maxBytes"] == 40 * 1024 * 1024
    assert workspace["safety"]["macrosExecuted"] is False
    assert workspace["safety"]["unconfirmedResumeUseAllowed"] is False
    assert workspace["externalCallsPerformed"] is False
