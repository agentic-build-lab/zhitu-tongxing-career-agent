from __future__ import annotations

import json
from pathlib import Path

import pytest

from desktop_reply_agent.career_store import CareerRepository
from desktop_reply_agent.source_document_ingestion import (
    SourceDocumentIngestionService,
)
from desktop_reply_agent.source_document_repository import SourceDocumentRepository


def _contains_unicode_surrogate(value: str) -> bool:
    return any(0xD800 <= ord(character) <= 0xDFFF for character in value)


def test_pdf_isolated_surrogate_is_sanitized_before_save(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source_path = tmp_path / "candidate_paper.pdf"
    source_path.write_bytes(b"%PDF-1.4\nsurrogate-extraction-regression\n%%EOF")

    class FakePdfPage:
        def extract_text(self) -> str:
            return "AI Agent 研究\ud835成果可用于企业智能化落地"

    class FakePdfReader:
        is_encrypted = False

        def __init__(self, _path: str) -> None:
            self.pages = [FakePdfPage()]

    monkeypatch.setattr("pypdf.PdfReader", FakePdfReader)

    career_repository = CareerRepository(tmp_path / "career.sqlite3")
    source_repository = SourceDocumentRepository(career_repository)
    service = SourceDocumentIngestionService(source_repository)

    imported = service.import_document(
        source_path,
        document_kind="candidate",
        owner_type="candidate_profile",
        owner_id="candidate_current",
    )

    assert imported.created is True
    assert imported.document.extraction_status == "extracted"
    assert imported.document.segment_count == 1
    assert "AI Agent 研究" in imported.segments[0].text
    assert "成果可用于企业智能化落地" in imported.segments[0].text
    assert not _contains_unicode_surrogate(imported.segments[0].text)

    stored_document = source_repository.get_document(imported.document.document_id)
    stored_segments = source_repository.list_segments(imported.document.document_id)

    assert stored_document is not None
    assert len(stored_segments) == 1
    assert stored_segments[0].text == imported.segments[0].text
    assert not _contains_unicode_surrogate(stored_segments[0].text)

    serialized = json.dumps(
        {
            "document": stored_document.to_dict(include_private_path=False),
            "segments": [segment.to_dict() for segment in stored_segments],
        },
        ensure_ascii=False,
        sort_keys=True,
    )
    encoded = serialized.encode("utf-8", errors="strict")

    assert encoded.decode("utf-8", errors="strict") == serialized
