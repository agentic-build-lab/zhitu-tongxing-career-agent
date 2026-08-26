from __future__ import annotations

from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from typing import Any
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

from PIL import Image
from pypdf import PdfWriter
import pytest

import desktop_reply_agent.source_document_multimodal_ingestion as multimodal
from desktop_reply_agent.source_document_multimodal_ingestion import (
    MultimodalIngestionOptions,
    SourceDocumentMultimodalIngestionService,
)
from desktop_reply_agent.source_document_multimodal_repository import (
    SourceDocumentMultimodalRepository,
)


def _repository(tmp_path: Path) -> SourceDocumentMultimodalRepository:
    repository = SourceDocumentMultimodalRepository(tmp_path / "formats.sqlite3")
    repository.initialize_draft_schema()
    return repository


def _zip_bytes(entries: dict[str, str | bytes], *, compression: int = ZIP_DEFLATED) -> bytes:
    output = BytesIO()
    with ZipFile(output, "w", compression) as archive:
        for name, value in entries.items():
            archive.writestr(name, value)
    return output.getvalue()


def _minimal_docx_entries() -> dict[str, str | bytes]:
    return {
        "[Content_Types].xml": """<?xml version="1.0" encoding="UTF-8"?>
        <Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
          <Override PartName="/word/document.xml"
            ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
        </Types>""",
        "word/document.xml": """<?xml version="1.0" encoding="UTF-8"?>
        <w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
          <w:body>
            <w:p><w:r><w:t>Paragraph text</w:t></w:r></w:p>
            <w:tbl><w:tr><w:tc><w:p><w:r><w:t>Cell A1</w:t></w:r></w:p></w:tc></w:tr></w:tbl>
          </w:body>
        </w:document>""",
    }


def test_mime_suffix_mismatch_and_damaged_images_are_rejected(tmp_path: Path) -> None:
    repository = _repository(tmp_path)
    service = SourceDocumentMultimodalIngestionService(repository)
    png = tmp_path / "wrong.jpg"
    Image.new("RGB", (8, 8), "white").save(png, format="PNG")
    with pytest.raises(ValueError, match="does not match suffix"):
        service.ingest(png, document_id="document_mismatch")

    damaged = tmp_path / "damaged.png"
    damaged.write_bytes(b"\x89PNG\r\n\x1a\nnot-a-real-image")
    with pytest.raises(ValueError, match="damaged"):
        service.ingest(damaged, document_id="document_damaged")

    arbitrary = tmp_path / "program.png"
    arbitrary.write_bytes(b"MZ" + b"\x00" * 100)
    with pytest.raises(ValueError, match="binary null bytes|does not match suffix"):
        service.ingest(arbitrary, document_id="document_binary")

    renamed_html = tmp_path / "renamed.csv"
    renamed_html.write_text("<!doctype html><p>not a CSV</p>", encoding="utf-8")
    with pytest.raises(ValueError, match="does not match suffix"):
        service.ingest(renamed_html, document_id="document_renamed_html")


def test_image_pixel_and_frame_limits_are_enforced_before_provider_call(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repository = _repository(tmp_path)
    service = SourceDocumentMultimodalIngestionService(repository)
    path = tmp_path / "large.png"
    Image.new("RGB", (4, 4), "white").save(path, format="PNG")
    monkeypatch.setattr(multimodal, "MAX_IMAGE_PIXELS_PER_FRAME", 10)
    with pytest.raises(ValueError, match="pixel limit"):
        service.ingest(path, document_id="document_pixels")

    tiff = tmp_path / "frames.tiff"
    Image.new("RGB", (2, 2), "white").save(
        tiff,
        format="TIFF",
        save_all=True,
        append_images=[Image.new("RGB", (2, 2), "white")],
    )
    monkeypatch.setattr(multimodal, "MAX_IMAGE_PIXELS_PER_FRAME", 40_000_000)
    monkeypatch.setattr(multimodal, "MAX_IMAGE_FRAMES", 1)
    with pytest.raises(ValueError, match="frame count"):
        service.ingest(tiff, document_id="document_frames")


def test_pdf_encryption_and_page_limits_are_rejected_before_rasterization(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repository = _repository(tmp_path)
    service = SourceDocumentMultimodalIngestionService(repository)

    encrypted_path = tmp_path / "encrypted.pdf"
    encrypted_writer = PdfWriter()
    encrypted_writer.add_blank_page(width=100, height=100)
    encrypted_writer.encrypt("secret")
    with encrypted_path.open("wb") as handle:
        encrypted_writer.write(handle)
    with pytest.raises(ValueError, match="encrypted PDF"):
        service.ingest(encrypted_path, document_id="document_pdf_encrypted")

    pages_path = tmp_path / "too_many_pages.pdf"
    pages_writer = PdfWriter()
    pages_writer.add_blank_page(width=100, height=100)
    pages_writer.add_blank_page(width=100, height=100)
    with pages_path.open("wb") as handle:
        pages_writer.write(handle)
    monkeypatch.setattr(multimodal, "MAX_PDF_PAGES", 1)
    with pytest.raises(ValueError, match="page count"):
        service.ingest(pages_path, document_id="document_pdf_pages")


@pytest.mark.parametrize(
    ("unsafe_name", "unsafe_value", "message"),
    [
        ("../escape.txt", b"escape", "path traversal"),
        ("word/vbaProject.bin", b"macro", "macro"),
        ("word/embeddings/oleObject1.bin", b"ole", "embedded OLE"),
    ],
)
def test_ooxml_rejects_path_traversal_macros_and_ole(
    tmp_path: Path,
    unsafe_name: str,
    unsafe_value: bytes,
    message: str,
) -> None:
    entries = _minimal_docx_entries()
    entries[unsafe_name] = unsafe_value
    path = tmp_path / f"unsafe_{len(unsafe_name)}.docx"
    path.write_bytes(_zip_bytes(entries))
    with pytest.raises(ValueError, match=message):
        SourceDocumentMultimodalIngestionService(_repository(tmp_path)).ingest(
            path,
            document_id=f"document_unsafe_{len(unsafe_name)}",
        )


def test_zip_bomb_ratio_and_raw_archives_are_rejected(tmp_path: Path) -> None:
    bomb = tmp_path / "bomb.docx"
    entries = _minimal_docx_entries()
    entries["word/media/huge.bin"] = b"0" * 2_000_000
    bomb.write_bytes(_zip_bytes(entries))
    with pytest.raises(ValueError, match="compression ratio"):
        SourceDocumentMultimodalIngestionService(_repository(tmp_path)).ingest(
            bomb,
            document_id="document_bomb",
        )

    archive = tmp_path / "source.zip"
    archive.write_bytes(_zip_bytes({"resume.txt": "candidate"}, compression=ZIP_STORED))
    with pytest.raises(ValueError, match="archives are not accepted"):
        SourceDocumentMultimodalIngestionService(_repository(tmp_path)).ingest(
            archive,
            document_id="document_archive",
        )


def test_csv_preserves_cell_locators_and_never_executes_formula_like_text(
    tmp_path: Path,
) -> None:
    path = tmp_path / "skills.csv"
    path.write_text("skill,level\nPython,advanced\n=cmd(),inert\n", encoding="utf-8")
    result = SourceDocumentMultimodalIngestionService(_repository(tmp_path)).ingest(
        path,
        document_id="document_csv",
    )
    locators = [segment.locator for segment in result.bundle.structure_segments]
    assert {locator["kind"] for locator in locators} == {"csv_cell"}
    formula = next(
        segment for segment in result.bundle.structure_segments if segment.text == "=cmd()"
    )
    assert formula.locator == {
        "kind": "csv_cell",
        "sheet": "CSV",
        "row": 3,
        "cell": 1,
        "formula_like_text": True,
        "formula_evaluated": False,
    }
    assert any("never executed" in warning for warning in result.bundle.run.warnings)


def _minimal_xlsx() -> bytes:
    return _zip_bytes(
        {
            "[Content_Types].xml": """<?xml version="1.0" encoding="UTF-8"?>
            <Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
              <Override PartName="/xl/workbook.xml"
                ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>
            </Types>""",
            "xl/workbook.xml": """<?xml version="1.0" encoding="UTF-8"?>
            <workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"
              xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">
              <sheets><sheet name="Projects" sheetId="1" r:id="rId1"/></sheets>
            </workbook>""",
            "xl/_rels/workbook.xml.rels": """<?xml version="1.0" encoding="UTF-8"?>
            <Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
              <Relationship Id="rId1" Type="worksheet" Target="worksheets/sheet1.xml"/>
              <Relationship Id="rExternal" Type="hyperlink" Target="https://example.invalid/private" TargetMode="External"/>
            </Relationships>""",
            "xl/worksheets/sheet1.xml": """<?xml version="1.0" encoding="UTF-8"?>
            <worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">
              <sheetData><row r="1">
                <c r="A1" t="inlineStr"><is><t>Project A</t></is></c>
                <c r="B1"><f>WEBSERVICE(&quot;https://example.invalid&quot;)</f><v>7</v></c>
              </row></sheetData>
            </worksheet>""",
        }
    )


def test_xlsx_reads_cached_values_without_evaluating_formulas_and_keeps_sheet_cells(
    tmp_path: Path,
) -> None:
    path = tmp_path / "projects.xlsx"
    path.write_bytes(_minimal_xlsx())
    result = SourceDocumentMultimodalIngestionService(_repository(tmp_path)).ingest(
        path,
        document_id="document_xlsx",
    )
    assert [segment.text for segment in result.bundle.structure_segments] == [
        "Projects!A1: Project A",
        "Projects!B1: 7",
    ]
    formula = result.bundle.structure_segments[1]
    assert formula.locator["sheet"] == "Projects"
    assert formula.locator["cell"] == "B1"
    assert formula.locator["formula_present"] is True
    assert formula.locator["formula_evaluated"] is False
    assert "WEBSERVICE" not in formula.text
    assert any("external relationship" in warning for warning in result.bundle.run.warnings)
    assert any("never evaluated" in warning for warning in result.bundle.run.warnings)


def _minimal_pptx() -> bytes:
    return _zip_bytes(
        {
            "[Content_Types].xml": """<?xml version="1.0" encoding="UTF-8"?>
            <Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
              <Override PartName="/ppt/presentation.xml"
                ContentType="application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"/>
            </Types>""",
            "ppt/presentation.xml": """<?xml version="1.0" encoding="UTF-8"?>
            <p:presentation xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"
              xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">
              <p:sldIdLst><p:sldId id="256" r:id="rId1"/></p:sldIdLst>
            </p:presentation>""",
            "ppt/_rels/presentation.xml.rels": """<?xml version="1.0" encoding="UTF-8"?>
            <Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
              <Relationship Id="rId1" Type="slide" Target="slides/slide1.xml"/>
            </Relationships>""",
            "ppt/slides/slide1.xml": """<?xml version="1.0" encoding="UTF-8"?>
            <p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"
              xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">
              <p:cSld><p:spTree>
                <p:sp><p:txBody><a:p><a:r><a:t>Architecture</a:t></a:r></a:p></p:txBody></p:sp>
                <p:graphicFrame><a:graphic><a:graphicData><a:tbl><a:tr>
                  <a:tc><a:txBody><a:p><a:r><a:t>API</a:t></a:r></a:p></a:txBody></a:tc>
                </a:tr></a:tbl></a:graphicData></a:graphic></p:graphicFrame>
              </p:spTree></p:cSld>
            </p:sld>""",
        }
    )


def test_pptx_preserves_slide_shape_and_table_cell_locations(tmp_path: Path) -> None:
    path = tmp_path / "deck.pptx"
    path.write_bytes(_minimal_pptx())
    result = SourceDocumentMultimodalIngestionService(_repository(tmp_path)).ingest(
        path,
        document_id="document_pptx",
    )
    by_kind = {segment.locator["kind"]: segment for segment in result.bundle.structure_segments}
    assert by_kind["pptx_text_region"].locator["slide"] == 1
    assert by_kind["pptx_text_region"].text == "Architecture"
    assert by_kind["pptx_table_cell"].locator == {
        "kind": "pptx_table_cell",
        "slide": 1,
        "table": 1,
        "row": 1,
        "cell": 1,
    }


def test_html_rtf_and_odt_are_structured_without_executing_active_content(
    tmp_path: Path,
) -> None:
    repository = _repository(tmp_path)
    service = SourceDocumentMultimodalIngestionService(repository)

    html = tmp_path / "profile.html"
    html.write_text(
        "<!doctype html><html><body><h1>Candidate</h1>"
        "<script>throw new Error('must not execute')</script>"
        "<table><tr><td>Python</td></tr></table></body></html>",
        encoding="utf-8",
    )
    html_result = service.ingest(html, document_id="document_html")
    assert [item.text for item in html_result.bundle.structure_segments] == [
        "Candidate",
        "Python",
    ]
    assert "throw" not in " ".join(
        item.text for item in html_result.bundle.structure_segments
    )
    assert html_result.bundle.structure_segments[1].locator["row"] == 1

    rtf = tmp_path / "profile.rtf"
    rtf.write_bytes(b"{\\rtf1\\ansi Candidate\\par Python}")
    rtf_result = service.ingest(rtf, document_id="document_rtf")
    assert "Candidate" in rtf_result.bundle.structure_segments[0].text
    rtf_object = tmp_path / "object.rtf"
    rtf_object.write_bytes(b"{\\rtf1 before {\\object\\objdata 00} after}")
    with pytest.raises(ValueError, match="OLE"):
        service.ingest(rtf_object, document_id="document_rtf_object")

    odt = tmp_path / "profile.odt"
    odt.write_bytes(
        _zip_bytes(
            {
                "mimetype": "application/vnd.oasis.opendocument.text",
                "content.xml": """<?xml version="1.0" encoding="UTF-8"?>
                <office:document-content
                  xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0"
                  xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0"
                  xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0">
                  <office:body><office:text><text:p>Experience</text:p>
                    <table:table><table:table-row><table:table-cell>
                      <text:p>Automation</text:p>
                    </table:table-cell></table:table-row></table:table>
                  </office:text></office:body>
                </office:document-content>""",
            }
        )
    )
    odt_result = service.ingest(odt, document_id="document_odt")
    assert [item.locator["kind"] for item in odt_result.bundle.structure_segments] == [
        "odt_block",
        "odt_table_cell",
    ]
    assert odt_result.bundle.structure_segments[1].locator["cell"] == 1


@dataclass
class FakeLegacyDocConverter:
    converted: bytes
    provider_id: str = "safe_local_doc_converter"
    version: str = "1.0"
    local_only: bool = True

    def __post_init__(self) -> None:
        self.calls = 0

    def convert_to_docx(self, legacy_doc_bytes: bytes) -> bytes:
        assert legacy_doc_bytes.startswith(b"\xd0\xcf\x11\xe0")
        self.calls += 1
        return self.converted


def test_legacy_doc_requires_explicit_safe_local_converter(tmp_path: Path) -> None:
    path = tmp_path / "legacy.doc"
    path.write_bytes(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"legacy")
    repository = _repository(tmp_path)
    with pytest.raises(ValueError, match="explicit safe local converter"):
        SourceDocumentMultimodalIngestionService(repository).ingest(
            path,
            document_id="document_doc_default",
        )

    converter = FakeLegacyDocConverter(_zip_bytes(_minimal_docx_entries()))
    service = SourceDocumentMultimodalIngestionService(
        repository,
        legacy_doc_converter=converter,
    )
    converted = service.ingest(
        path,
        document_id="document_doc_converted",
        options=MultimodalIngestionOptions(enable_legacy_doc_conversion=True),
    )
    assert converter.calls == 1
    assert converted.provider_calls["legacy_doc_converter"] == 1
    assert converted.bundle.run.detected_mime == "application/msword"
    assert converted.bundle.structure_segments[0].text == "Paragraph text"
    assert any("explicitly configured local converter" in warning for warning in converted.bundle.run.warnings)
