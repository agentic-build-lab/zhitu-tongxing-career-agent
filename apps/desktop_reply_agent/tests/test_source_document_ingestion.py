from __future__ import annotations

import json
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

import pytest

from desktop_reply_agent.career_store import CareerRepository
from desktop_reply_agent.source_document_ingestion import (
    MAX_DOCUMENT_BYTES,
    MAX_DOCUMENT_SEGMENTS,
    MAX_EXTRACTED_CHARACTERS,
    SourceDocumentIngestionService,
)
from desktop_reply_agent.source_document_repository import SourceDocumentRepository


def _service(tmp_path: Path) -> SourceDocumentIngestionService:
    career = CareerRepository(tmp_path / "career.sqlite3")
    return SourceDocumentIngestionService(SourceDocumentRepository(career))


@pytest.mark.parametrize(
    ("suffix", "content", "locator_kind"),
    [
        (".txt", "第一段\n内容\n\n第二段", "text_lines"),
        (".md", "# 项目经历\n\n完成了自动化项目", "markdown_lines"),
    ],
)
def test_text_and_markdown_keep_line_locators(
    tmp_path: Path,
    suffix: str,
    content: str,
    locator_kind: str,
) -> None:
    path = tmp_path / f"profile{suffix}"
    path.write_text(content, encoding="utf-8-sig")

    result = _service(tmp_path).import_document(path)

    assert result.created is True
    assert result.document.extraction_status == "extracted"
    assert result.document.codex_access_granted is False
    assert result.segments[0].locator["kind"] == locator_kind
    assert result.segments[0].locator["line_start"] == 1
    assert result.document.extracted_characters == sum(
        segment.character_count for segment in result.segments
    )


def test_json_is_validated_and_keeps_json_pointer_locators(tmp_path: Path) -> None:
    path = tmp_path / "experience.json"
    path.write_text(
        json.dumps({"project": {"name": "Agent", "result": "完成"}}, ensure_ascii=False),
        encoding="utf-8",
    )

    result = _service(tmp_path).import_document(path, document_kind="candidate")

    assert result.segments[0].locator == {
        "kind": "json_pointer",
        "pointer": "/project",
    }
    assert "Agent" in result.segments[0].text

    invalid = tmp_path / "invalid.json"
    invalid.write_text("{bad", encoding="utf-8")
    with pytest.raises(ValueError, match="JSON"):
        _service(tmp_path).import_document(invalid)


def test_docx_keeps_paragraph_and_table_row_locators(tmp_path: Path) -> None:
    from docx import Document

    path = tmp_path / "offer.docx"
    document = Document()
    document.add_heading("录用条件", level=1)
    document.add_paragraph("基础月薪 25000 元")
    table = document.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "条款"
    table.cell(0, 1).text = "内容"
    table.cell(1, 0).text = "试用期"
    table.cell(1, 1).text = "3个月，工资100%"
    document.save(path)

    result = _service(tmp_path).import_document(
        path,
        document_kind="offer",
        owner_type="offer_version",
        owner_id="offer_version_1",
    )

    locators = [segment.locator for segment in result.segments]
    assert any(
        locator["kind"] == "docx_paragraph" and locator["paragraph"] == 2
        for locator in locators
    )
    assert any(
        locator["kind"] == "docx_table_row"
        and locator["table"] == 1
        and locator["row"] == 2
        for locator in locators
    )
    table_segment = next(
        segment
        for segment in result.segments
        if segment.locator["kind"] == "docx_table_row"
        and segment.locator["row"] == 2
    )
    assert "试用期 | 3个月" in table_segment.text
    assert table_segment.heading == "录用条件"


def test_docx_rejects_unsafe_zip_paths(tmp_path: Path) -> None:
    path = tmp_path / "unsafe.docx"
    with ZipFile(path, "w", ZIP_DEFLATED) as archive:
        archive.writestr("../outside.txt", "bad")
        archive.writestr(
            "word/document.xml",
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body/></w:document>',
        )

    with pytest.raises(ValueError, match="不安全"):
        _service(tmp_path).import_document(path)


def test_pdf_keeps_page_locators(tmp_path: Path) -> None:
    from reportlab.pdfgen.canvas import Canvas

    path = tmp_path / "offer.pdf"
    canvas = Canvas(str(path))
    canvas.drawString(72, 720, "Monthly salary 25000 CNY")
    canvas.showPage()
    canvas.drawString(72, 720, "Probation 3 months")
    canvas.save()

    result = _service(tmp_path).import_document(path, document_kind="offer")

    assert result.document.extraction_status == "extracted"
    assert [segment.locator["page"] for segment in result.segments] == [1, 2]
    assert all(segment.locator["kind"] == "pdf_page" for segment in result.segments)


def test_scanned_or_image_only_pdf_is_marked_ocr_required_without_ocr(
    tmp_path: Path,
) -> None:
    from pypdf import PdfWriter

    path = tmp_path / "scan.pdf"
    writer = PdfWriter()
    writer.add_blank_page(width=612, height=792)
    with path.open("wb") as handle:
        writer.write(handle)

    result = _service(tmp_path).import_document(
        path,
        codex_access_granted=True,
    )

    assert result.document.extraction_status == "ocr_required"
    assert result.document.text_sha256 == ""
    assert result.document.extracted_characters == 0
    assert result.segments == ()
    assert "不会下载模型" in result.document.warnings[0]


def test_same_file_for_same_owner_is_content_deduplicated(tmp_path: Path) -> None:
    path = tmp_path / "offer.txt"
    path.write_text("月薪 25000 元", encoding="utf-8")
    service = _service(tmp_path)

    first = service.import_document(
        path,
        document_kind="offer",
        owner_type="offer_version",
        owner_id="version_1",
    )
    second = service.import_document(
        path,
        document_kind="offer",
        owner_type="offer_version",
        owner_id="version_1",
    )

    assert first.created is True
    assert second.created is False
    assert second.document.document_id == first.document.document_id
    assert [item.segment_id for item in second.segments] == [
        item.segment_id for item in first.segments
    ]


def test_document_size_character_and_segment_limits_are_hard_failures(
    tmp_path: Path,
) -> None:
    oversized = tmp_path / "oversized.txt"
    with oversized.open("wb") as handle:
        handle.truncate(MAX_DOCUMENT_BYTES + 1)
    with pytest.raises(ValueError, match="20MB"):
        _service(tmp_path).import_document(oversized)

    too_many_characters = tmp_path / "characters.txt"
    too_many_characters.write_text(
        "字" * (MAX_EXTRACTED_CHARACTERS + 1),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="12 万字符"):
        _service(tmp_path).import_document(too_many_characters)

    too_many_segments = tmp_path / "segments.txt"
    too_many_segments.write_text(
        "\n\n".join(f"段落 {index}" for index in range(MAX_DOCUMENT_SEGMENTS + 1)),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="2000 段"):
        _service(tmp_path).import_document(too_many_segments)


def test_public_result_hides_private_source_path_by_default(tmp_path: Path) -> None:
    path = tmp_path / "private_offer.txt"
    path.write_text("薪资 25000 元", encoding="utf-8")

    result = _service(tmp_path).import_document(path)

    assert "source_path" not in result.to_dict()["document"]
    assert result.to_dict(include_private_path=True)["document"]["source_path"] == str(
        path.resolve()
    )
