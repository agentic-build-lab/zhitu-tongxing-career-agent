from __future__ import annotations

from hashlib import sha256
import sqlite3

import pytest

from desktop_reply_agent.career_models import JobOpportunity
from desktop_reply_agent.career_store import CareerRepository
from desktop_reply_agent.offer_decision import OfferDecisionRepository
from desktop_reply_agent.offer_document_proposal import OfferDocumentProposalService
from desktop_reply_agent.offer_models import OfferReviewStatus
from desktop_reply_agent.source_document_models import (
    SourceDocument,
    SourceDocumentSegment,
    utc_now_iso,
)
from desktop_reply_agent.source_document_repository import SourceDocumentRepository


def _workspace(tmp_path, *, grant_codex: bool = True):
    career = CareerRepository(tmp_path / "offer_document.sqlite3")
    career.upsert_opportunity(
        JobOpportunity(
            opportunity_id="job_offer_document",
            company_name="示例公司",
            job_title="自动化工程师",
        )
    )
    offers = OfferDecisionRepository(career)
    _, version = offers.create_offer("job_offer_document")
    document_id = "source_offer_document"
    text = "月薪为20000元，按12个月发放。工作地点：北京。"
    segment = SourceDocumentSegment(
        segment_id="source_offer_segment_1",
        document_id=document_id,
        ordinal=1,
        locator={"kind": "pdf_page", "page": 1},
        text=text,
    ).with_hashes()
    now = utc_now_iso()
    document = SourceDocument(
        document_id=document_id,
        document_kind="offer",
        owner_type="offer_version",
        owner_id=version.offer_version_id,
        display_name="录用通知.pdf",
        file_suffix=".pdf",
        source_path=str(tmp_path / "录用通知.pdf"),
        file_sha256=sha256(b"offer-pdf").hexdigest(),
        text_sha256=sha256(text.encode("utf-8")).hexdigest(),
        byte_size=100,
        extracted_characters=len(text),
        segment_count=1,
        extraction_method="pypdf",
        extractor_version="source_document_v1",
        extraction_status="extracted",
        codex_access_granted=grant_codex,
        created_at=now,
        updated_at=now,
    )
    SourceDocumentRepository(career).save_import(document, [segment])
    return career, offers, version, document


def _proposals():
    return [
        {
            "termCode": "base_salary_amount_minor",
            "value": 2_000_000,
            "segmentId": "source_offer_segment_1",
            "sourceExcerpt": "月薪为20000元",
            "confidence": 94,
        },
        {
            "termCode": "work_location",
            "value": "北京",
            "segmentId": "source_offer_segment_1",
            "sourceExcerpt": "工作地点：北京",
            "confidence": 99,
        },
    ]


def test_codex_proposal_creates_only_unreviewed_grounded_claims(tmp_path) -> None:
    career, offers, version, document = _workspace(tmp_path)
    result = OfferDocumentProposalService(career).submit(
        offer_version_id=version.offer_version_id,
        document_id=document.document_id,
        document_fingerprint=document.content_fingerprint,
        proposals=_proposals(),
    )

    assert result["claimCount"] == 2
    assert result["reviewed"] is False
    assert result["confirmed"] is False
    claims = offers.list_claims(version.offer_version_id)
    assert len(claims) == 2
    assert all(claim.review_status is OfferReviewStatus.UNREVIEWED for claim in claims)
    assert all(claim.source_reference.startswith("document:source_offer_document#segment:") for claim in claims)
    with sqlite3.connect(career.path) as connection:
        anchor_count = connection.execute(
            "SELECT COUNT(*) FROM offer_claim_source_anchors"
        ).fetchone()[0]
    assert anchor_count == 2


def test_same_proposal_is_idempotent(tmp_path) -> None:
    career, offers, version, document = _workspace(tmp_path)
    service = OfferDocumentProposalService(career)
    first = service.submit(
        offer_version_id=version.offer_version_id,
        document_id=document.document_id,
        document_fingerprint=document.content_fingerprint,
        proposals=_proposals(),
    )
    second = service.submit(
        offer_version_id=version.offer_version_id,
        document_id=document.document_id,
        document_fingerprint=document.content_fingerprint,
        proposals=_proposals(),
    )

    assert first["claimIds"] == second["claimIds"]
    assert second["idempotentReplay"] is True
    assert second["created"] is False
    assert len(offers.list_claims(version.offer_version_id)) == 2


def test_model_can_abstain_without_inventing_offer_terms(tmp_path) -> None:
    career, offers, version, document = _workspace(tmp_path)
    result = OfferDocumentProposalService(career).submit(
        offer_version_id=version.offer_version_id,
        document_id=document.document_id,
        document_fingerprint=document.content_fingerprint,
        proposals=[],
    )

    assert result["claimCount"] == 0
    assert result["status"] == "no_grounded_facts"
    assert offers.list_claims(version.offer_version_id) == []


def test_revocation_before_atomic_offer_write_blocks_claims(tmp_path) -> None:
    career, offers, version, document = _workspace(tmp_path)
    documents = SourceDocumentRepository(career)

    class RevokingService(OfferDocumentProposalService):
        def _connect(self):  # type: ignore[no-untyped-def]
            documents.set_codex_access(document.document_id, False)
            return super()._connect()

    with pytest.raises(ValueError, match="尚未授权智能分析"):
        RevokingService(career).submit(
            offer_version_id=version.offer_version_id,
            document_id=document.document_id,
            document_fingerprint=document.content_fingerprint,
            proposals=_proposals(),
        )
    assert offers.list_claims(version.offer_version_id) == []


def test_invalid_excerpt_rolls_back_entire_batch(tmp_path) -> None:
    career, offers, version, document = _workspace(tmp_path)
    invalid = _proposals()
    invalid[1]["sourceExcerpt"] = "原文中不存在的福利"
    with pytest.raises(ValueError, match="无法在引用片段"):
        OfferDocumentProposalService(career).submit(
            offer_version_id=version.offer_version_id,
            document_id=document.document_id,
            document_fingerprint=document.content_fingerprint,
            proposals=invalid,
        )
    assert offers.list_claims(version.offer_version_id) == []


def test_offer_database_failure_rolls_back_claims_anchors_and_run(tmp_path) -> None:
    career, offers, version, document = _workspace(tmp_path)
    with sqlite3.connect(career.path) as connection:
        connection.execute(
            """
            CREATE TRIGGER reject_offer_location_claim
            BEFORE INSERT ON offer_term_claims
            WHEN NEW.term_code = 'work_location'
            BEGIN
                SELECT RAISE(ABORT, 'injected offer failure');
            END
            """
        )

    with pytest.raises(sqlite3.IntegrityError, match="injected offer failure"):
        OfferDocumentProposalService(career).submit(
            offer_version_id=version.offer_version_id,
            document_id=document.document_id,
            document_fingerprint=document.content_fingerprint,
            proposals=_proposals(),
        )

    assert offers.list_claims(version.offer_version_id) == []
    with sqlite3.connect(career.path) as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM offer_claim_source_anchors"
        ).fetchone()[0] == 0
        assert connection.execute(
            "SELECT COUNT(*) FROM document_analysis_runs"
        ).fetchone()[0] == 0


@pytest.mark.parametrize("invalid_value", [float("nan"), float("inf"), float("-inf")])
def test_non_finite_offer_number_is_rejected(tmp_path, invalid_value: float) -> None:
    career, offers, version, document = _workspace(tmp_path)
    proposal = _proposals()[0]
    proposal["termCode"] = "weekly_hours_min"
    proposal["value"] = invalid_value
    with pytest.raises(ValueError, match="NaN或Infinity"):
        OfferDocumentProposalService(career).submit(
            offer_version_id=version.offer_version_id,
            document_id=document.document_id,
            document_fingerprint=document.content_fingerprint,
            proposals=[proposal],
        )
    assert offers.list_claims(version.offer_version_id) == []


def test_codex_cannot_read_ungranted_offer_document(tmp_path) -> None:
    career, _, version, document = _workspace(tmp_path, grant_codex=False)
    with pytest.raises(ValueError, match="尚未授权智能分析"):
        OfferDocumentProposalService(career).submit(
            offer_version_id=version.offer_version_id,
            document_id=document.document_id,
            document_fingerprint=document.content_fingerprint,
            proposals=_proposals(),
        )


def test_local_model_cannot_bypass_ungranted_offer_document(tmp_path) -> None:
    career, _, version, document = _workspace(tmp_path, grant_codex=False)
    with pytest.raises(ValueError, match="尚未授权智能分析"):
        OfferDocumentProposalService(career).submit(
            offer_version_id=version.offer_version_id,
            document_id=document.document_id,
            document_fingerprint=document.content_fingerprint,
            proposals=_proposals(),
            provider="deepseek",
            model="deepseek-chat",
            actor="model",
        )


def test_proposal_rejects_privileged_fields(tmp_path) -> None:
    career, _, version, document = _workspace(tmp_path)
    proposal = _proposals()[0] | {"review_status": "user_confirmed"}
    with pytest.raises(ValueError, match="不允许字段"):
        OfferDocumentProposalService(career).submit(
            offer_version_id=version.offer_version_id,
            document_id=document.document_id,
            document_fingerprint=document.content_fingerprint,
            proposals=[proposal],
        )
