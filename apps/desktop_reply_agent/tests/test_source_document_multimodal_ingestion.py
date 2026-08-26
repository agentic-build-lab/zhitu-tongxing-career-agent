from __future__ import annotations

from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
import sqlite3
from typing import Sequence
from zipfile import ZIP_DEFLATED, ZipFile

from PIL import Image
from pypdf import PdfWriter
import pytest

from desktop_reply_agent.source_document_multimodal_ingestion import (
    ImageAnalysisContext,
    MultimodalIngestionOptions,
    OcrRecognition,
    RasterizedPage,
    SourceDocumentMultimodalIngestionService,
    VisualAnalysisSelection,
    VisualRecognition,
)
from desktop_reply_agent.source_document_multimodal_models import (
    BoundingBox,
    ExternalImageAnalysisAuthorization,
)
from desktop_reply_agent.source_document_multimodal_repository import (
    SourceDocumentMultimodalRepository,
)


@dataclass
class FakeLocalOcr:
    confidence: float = 0.96
    provider_id: str = "fake_local_ocr"
    version: str = "1.2.3"
    local_only: bool = True

    def __post_init__(self) -> None:
        self.calls: list[ImageAnalysisContext] = []

    def recognize(
        self,
        image: Image.Image,
        *,
        context: ImageAnalysisContext,
    ) -> Sequence[OcrRecognition]:
        self.calls.append(context)
        return [
            OcrRecognition(
                text=f"recognized page {context.page_index} image {context.image_index}",
                bounding_box=BoundingBox(
                    x=0,
                    y=0,
                    width=image.width,
                    height=image.height,
                    image_width=image.width,
                    image_height=image.height,
                ),
                confidence=self.confidence,
            )
        ]


@dataclass
class FakePdfRasterizer:
    provider_id: str = "fake_pdf_rasterizer"
    version: str = "2.0"
    local_only: bool = True

    def __post_init__(self) -> None:
        self.calls: list[tuple[int, ...]] = []

    def rasterize(
        self,
        pdf_bytes: bytes,
        *,
        page_indices: Sequence[int],
        max_pixels_per_page: int,
    ) -> Sequence[RasterizedPage]:
        assert pdf_bytes.startswith(b"%PDF-")
        assert max_pixels_per_page > 0
        self.calls.append(tuple(page_indices))
        return [
            RasterizedPage(
                page_index=page,
                image=Image.new("RGB", (80, 40), "white"),
                rotation_degrees=0,
            )
            for page in page_indices
        ]


@dataclass
class FakeExternalVisualAnalyzer:
    provider_id: str = "fake_external_visual"
    version: str = "3.1"
    external: bool = True

    def __post_init__(self) -> None:
        self.calls: list[ImageAnalysisContext] = []

    def analyze(
        self,
        image: Image.Image,
        *,
        context: ImageAnalysisContext,
    ) -> Sequence[VisualRecognition]:
        self.calls.append(context)
        return [VisualRecognition(summary="architecture diagram inference", confidence=0.72)]


@dataclass
class FakeLocalVisualAnalyzer(FakeExternalVisualAnalyzer):
    provider_id: str = "fake_local_visual"
    external: bool = False
    local_only: bool = True


@dataclass
class UnsafeOcr(FakeLocalOcr):
    provider_id: str = "unsafe_ocr"
    local_only: bool = False


@dataclass
class FailingLocalOcr(FakeLocalOcr):
    provider_id: str = "failing_local_ocr"

    def recognize(
        self,
        image: Image.Image,
        *,
        context: ImageAnalysisContext,
    ) -> Sequence[OcrRecognition]:
        self.calls.append(context)
        raise RuntimeError(r"provider failed near C:\private\candidate.png?token=secret")


def _repository(tmp_path: Path) -> SourceDocumentMultimodalRepository:
    repository = SourceDocumentMultimodalRepository(tmp_path / "multimodal.sqlite3")
    repository.initialize_draft_schema()
    return repository


def _write_image(
    path: Path,
    image_format: str,
    *,
    size: tuple[int, int] = (32, 20),
) -> None:
    Image.new("RGB", size, "white").save(path, format=image_format)


@pytest.mark.parametrize(
    ("suffix", "image_format", "mime"),
    [
        (".png", "PNG", "image/png"),
        (".jpg", "JPEG", "image/jpeg"),
        (".jpeg", "JPEG", "image/jpeg"),
        (".webp", "WEBP", "image/webp"),
        (".bmp", "BMP", "image/bmp"),
        (".tiff", "TIFF", "image/tiff"),
    ],
)
def test_supported_images_use_real_mime_and_persist_positioned_ocr(
    tmp_path: Path,
    suffix: str,
    image_format: str,
    mime: str,
) -> None:
    path = tmp_path / f"evidence{suffix}"
    _write_image(path, image_format)
    ocr = FakeLocalOcr(confidence=0.81)
    repository = _repository(tmp_path)
    result = SourceDocumentMultimodalIngestionService(
        repository,
        ocr_provider=ocr,
    ).ingest(path, document_id=f"document_{image_format.casefold()}")

    assert result.created is True
    assert result.bundle.run.detected_mime == mime
    assert result.bundle.run.status == "completed"
    assert result.bundle.run.file_suffix == suffix
    assert result.provider_calls["ocr"] == 1
    span = result.bundle.ocr_spans[0]
    assert span.page_index == 0
    assert span.image_index == 1
    assert span.bounding_box.image_width == 32
    assert span.bounding_box.image_height == 20
    assert span.engine == "fake_local_ocr"
    assert span.engine_version == "1.2.3"
    assert span.confidence == pytest.approx(0.81)
    assert span.review_state == "pending"
    assert span.low_confidence is True
    assert span.fact_status == "draft_only"


def test_tiff_multiframe_and_jpeg_exif_rotation_are_bounded_and_recorded(
    tmp_path: Path,
) -> None:
    repository = _repository(tmp_path)
    ocr = FakeLocalOcr()
    service = SourceDocumentMultimodalIngestionService(repository, ocr_provider=ocr)

    tiff_path = tmp_path / "multi.tiff"
    Image.new("RGB", (12, 8), "white").save(
        tiff_path,
        format="TIFF",
        save_all=True,
        append_images=[Image.new("RGB", (10, 6), "white")],
    )
    tiff = service.ingest(tiff_path, document_id="document_tiff_multi")
    assert [(item.page_index, item.image_index) for item in tiff.bundle.ocr_spans] == [
        (0, 1),
        (0, 2),
    ]

    jpeg_path = tmp_path / "rotated.jpg"
    exif = Image.Exif()
    exif[274] = 6
    Image.new("RGB", (30, 10), "white").save(jpeg_path, format="JPEG", exif=exif)
    rotated = service.ingest(jpeg_path, document_id="document_jpeg_rotated")
    span = rotated.bundle.ocr_spans[0]
    assert span.rotation_degrees == 90
    assert (span.bounding_box.image_width, span.bounding_box.image_height) == (10, 30)


def test_scanned_pdf_uses_only_injected_local_rasterizer_and_ocr(tmp_path: Path) -> None:
    pdf_path = tmp_path / "scanned.pdf"
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=100)
    with pdf_path.open("wb") as handle:
        writer.write(handle)

    repository = _repository(tmp_path)
    no_provider = SourceDocumentMultimodalIngestionService(repository).ingest(
        pdf_path,
        document_id="document_pdf_no_provider",
    )
    assert no_provider.bundle.run.status == "ocr_required"
    assert no_provider.bundle.ocr_spans == ()
    assert no_provider.provider_calls["ocr"] == 0
    assert no_provider.provider_calls["pdf_rasterizer"] == 0

    rasterizer = FakePdfRasterizer()
    ocr = FakeLocalOcr()
    processed = SourceDocumentMultimodalIngestionService(
        repository,
        ocr_provider=ocr,
        pdf_rasterizer=rasterizer,
    ).ingest(pdf_path, document_id="document_pdf_with_provider")
    assert rasterizer.calls == [(1,)]
    assert processed.provider_calls["pdf_rasterizer"] == 1
    assert processed.provider_calls["ocr"] == 1
    assert processed.bundle.run.status == "completed"
    assert processed.bundle.ocr_spans[0].page_index == 1
    assert processed.bundle.ocr_spans[0].image_index == 1


def _minimal_docx(*, image_bytes: bytes | None = None, extra: dict[str, bytes] | None = None) -> bytes:
    output = BytesIO()
    with ZipFile(output, "w", ZIP_DEFLATED) as archive:
        archive.writestr(
            "[Content_Types].xml",
            """<?xml version="1.0" encoding="UTF-8"?>
            <Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
              <Override PartName="/word/document.xml"
                ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
            </Types>""",
        )
        archive.writestr(
            "word/document.xml",
            """<?xml version="1.0" encoding="UTF-8"?>
            <w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
              <w:body><w:p><w:r><w:t>Candidate project</w:t></w:r></w:p></w:body>
            </w:document>""",
        )
        if image_bytes is not None:
            archive.writestr("word/media/image1.png", image_bytes)
        for name, value in (extra or {}).items():
            archive.writestr(name, value)
    return output.getvalue()


def test_docx_embedded_image_ocr_requires_explicit_option(tmp_path: Path) -> None:
    image_buffer = BytesIO()
    Image.new("RGB", (16, 10), "white").save(image_buffer, format="PNG")
    path = tmp_path / "project.docx"
    path.write_bytes(_minimal_docx(image_bytes=image_buffer.getvalue()))
    repository = _repository(tmp_path)
    ocr = FakeLocalOcr()
    service = SourceDocumentMultimodalIngestionService(repository, ocr_provider=ocr)

    default_result = service.ingest(path, document_id="document_docx_default")
    assert default_result.bundle.run.structure_segment_count == 1
    assert default_result.bundle.run.ocr_span_count == 0
    assert len(ocr.calls) == 0

    opted_in = service.ingest(
        path,
        document_id="document_docx_opted_in",
        options=MultimodalIngestionOptions(docx_embedded_image_ocr=True),
    )
    assert opted_in.provider_calls["ocr"] == 1
    assert opted_in.bundle.ocr_spans[0].page_index == 0
    assert opted_in.bundle.ocr_spans[0].image_index == 1


def test_external_visual_analyzer_is_never_called_without_exact_active_authorization(
    tmp_path: Path,
) -> None:
    path = tmp_path / "diagram.png"
    _write_image(path, "PNG")
    repository = _repository(tmp_path)
    ocr = FakeLocalOcr()
    analyzer = FakeExternalVisualAnalyzer()
    service = SourceDocumentMultimodalIngestionService(
        repository,
        ocr_provider=ocr,
        visual_analyzer=analyzer,
    )
    options = MultimodalIngestionOptions(enable_visual_analysis=True)

    blocked = service.ingest(path, document_id="document_visual_blocked", options=options)
    assert blocked.provider_calls["visual"] == 0
    assert analyzer.calls == []
    assert blocked.bundle.visual_drafts == ()
    assert any("authorization" in warning for warning in blocked.bundle.run.warnings)
    assert "external_visual_analysis_blocked" in {
        event["event_type"]
        for event in repository.list_audit_events("document_visual_blocked")
    }

    authorization = ExternalImageAnalysisAuthorization(
        authorization_id="visual_auth_1",
        document_id="document_visual_authorized",
        analyzer="fake_external_visual",
        purpose="Interpret this selected architecture diagram for interview review",
        granted_by="user",
    )
    repository.save_authorization(authorization)
    authorized = service.ingest(
        path,
        document_id="document_visual_authorized",
        options=MultimodalIngestionOptions(
            enable_visual_analysis=True,
            external_visual_authorization_id="visual_auth_1",
            visual_selections=(
                VisualAnalysisSelection(
                    page_index=0,
                    image_index=1,
                    bounding_box=BoundingBox(
                        x=0,
                        y=0,
                        width=32,
                        height=20,
                        image_width=32,
                        image_height=20,
                    ),
                ),
            ),
        ),
    )
    assert authorized.provider_calls["visual"] == 1
    assert len(analyzer.calls) == 1
    draft = authorized.bundle.visual_drafts[0]
    assert draft.review_state == "pending"
    assert draft.claim_type == "model_inference_draft"
    assert draft.fact_status == "draft_only"
    assert draft.authorization_id == "visual_auth_1"

    repository.revoke_authorization("visual_auth_1")
    after_revoke = service.ingest(
        path,
        document_id="document_visual_authorized",
        options=MultimodalIngestionOptions(
            enable_visual_analysis=True,
            external_visual_authorization_id="visual_auth_1",
            visual_selections=(
                VisualAnalysisSelection(
                    page_index=0,
                    image_index=1,
                    bounding_box=BoundingBox(
                        x=0,
                        y=0,
                        width=32,
                        height=20,
                        image_width=32,
                        image_height=20,
                    ),
                ),
            ),
        ),
    )
    assert after_revoke.provider_calls["visual"] == 0
    assert len(analyzer.calls) == 1


def test_local_visual_analyzer_still_produces_pending_drafts(tmp_path: Path) -> None:
    path = tmp_path / "local_diagram.png"
    _write_image(path, "PNG")
    repository = _repository(tmp_path)
    analyzer = FakeLocalVisualAnalyzer()
    result = SourceDocumentMultimodalIngestionService(
        repository,
        visual_analyzer=analyzer,
    ).ingest(
        path,
        document_id="document_local_visual",
        options=MultimodalIngestionOptions(
            enable_ocr=False,
            enable_visual_analysis=True,
        ),
    )
    assert result.provider_calls["visual"] == 1
    assert result.bundle.visual_drafts[0].review_state == "pending"
    assert result.bundle.visual_drafts[0].external_analyzer is False
    assert result.bundle.visual_drafts[0].authorization_id == ""


def test_external_visual_analysis_sends_only_explicit_bounded_regions(
    tmp_path: Path,
) -> None:
    path = tmp_path / "selected_frames.tiff"
    Image.new("RGB", (12, 8), "white").save(
        path,
        format="TIFF",
        save_all=True,
        append_images=[Image.new("RGB", (10, 6), "white")],
    )
    repository = _repository(tmp_path)
    analyzer = FakeExternalVisualAnalyzer()
    repository.save_authorization(
        ExternalImageAnalysisAuthorization(
            authorization_id="visual_auth_selected",
            document_id="document_visual_selected",
            analyzer=analyzer.provider_id,
            purpose="Analyze only page 2 image 2 selected by the user",
            granted_by="user",
        )
    )
    result = SourceDocumentMultimodalIngestionService(
        repository,
        visual_analyzer=analyzer,
    ).ingest(
        path,
        document_id="document_visual_selected",
        options=MultimodalIngestionOptions(
            enable_ocr=False,
            enable_visual_analysis=True,
            external_visual_authorization_id="visual_auth_selected",
            visual_selections=(
                VisualAnalysisSelection(
                    page_index=0,
                    image_index=2,
                    bounding_box=BoundingBox(
                        x=2,
                        y=1,
                        width=5,
                        height=3,
                        image_width=10,
                        image_height=6,
                    ),
                ),
            ),
        ),
    )

    assert result.provider_calls["visual"] == 1
    assert [
        (item.page_index, item.image_index, item.width, item.height)
        for item in analyzer.calls
    ] == [(0, 2, 5, 3)]
    assert [
        (item.page_index, item.image_index)
        for item in result.bundle.visual_drafts
    ] == [(0, 2)]
    assert result.bundle.visual_drafts[0].bounding_box == BoundingBox(
        x=2,
        y=1,
        width=5,
        height=3,
        image_width=10,
        image_height=6,
    )

    with pytest.raises(ValueError, match="do not exist"):
        SourceDocumentMultimodalIngestionService(
            repository,
            visual_analyzer=analyzer,
        ).ingest(
            path,
            document_id="document_visual_selected",
            options=MultimodalIngestionOptions(
                enable_ocr=False,
                enable_visual_analysis=True,
                external_visual_authorization_id="visual_auth_selected",
                visual_selections=(
                    VisualAnalysisSelection(
                        page_index=3,
                        image_index=3,
                        bounding_box=BoundingBox(
                            x=0,
                            y=0,
                            width=1,
                            height=1,
                            image_width=1,
                            image_height=1,
                        ),
                    ),
                ),
            ),
        )


def test_input_fingerprint_is_idempotent_and_second_call_skips_all_providers(
    tmp_path: Path,
) -> None:
    path = tmp_path / "repeat.png"
    _write_image(path, "PNG")
    repository = _repository(tmp_path)
    ocr = FakeLocalOcr()
    service = SourceDocumentMultimodalIngestionService(repository, ocr_provider=ocr)

    first = service.ingest(path, document_id="document_repeat")
    second = service.ingest(path, document_id="document_repeat")

    assert first.created is True
    assert second.created is False
    assert second.bundle.fingerprint() == first.bundle.fingerprint()
    assert second.provider_calls == {
        "ocr": 0,
        "pdf_rasterizer": 0,
        "visual": 0,
        "legacy_doc_converter": 0,
    }
    assert len(ocr.calls) == 1
    assert [event["event_type"] for event in repository.list_audit_events("document_repeat")] == [
        "multimodal_ingestion_persisted",
        "multimodal_ingestion_cache_hit",
    ]


def test_repository_detects_persisted_payload_tampering(tmp_path: Path) -> None:
    path = tmp_path / "tamper.png"
    _write_image(path, "PNG")
    repository = _repository(tmp_path)
    result = SourceDocumentMultimodalIngestionService(
        repository,
        ocr_provider=FakeLocalOcr(),
    ).ingest(path, document_id="document_tamper")
    with sqlite3.connect(repository.path) as connection:
        connection.execute(
            """
            UPDATE source_document_multimodal_ingestion_runs
            SET payload_json = replace(payload_json, 'image/png', 'image/bmp')
            WHERE run_id = ?
            """,
            (result.bundle.run.run_id,),
        )
    with pytest.raises(RuntimeError, match="fingerprint mismatch"):
        repository.get_bundle(result.bundle.run.run_id)


def test_nonlocal_ocr_provider_is_rejected_before_any_file_is_read(tmp_path: Path) -> None:
    repository = _repository(tmp_path)
    with pytest.raises(ValueError, match="local_only=True"):
        SourceDocumentMultimodalIngestionService(repository, ocr_provider=UnsafeOcr())


def test_provider_failure_has_no_partial_run_and_audit_never_stores_private_error_text(
    tmp_path: Path,
) -> None:
    path = tmp_path / "private_candidate.png"
    _write_image(path, "PNG")
    repository = _repository(tmp_path)
    with pytest.raises(RuntimeError, match="provider failed"):
        SourceDocumentMultimodalIngestionService(
            repository,
            ocr_provider=FailingLocalOcr(),
        ).ingest(path, document_id="document_provider_failure")

    with sqlite3.connect(repository.path) as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM source_document_multimodal_ingestion_runs"
        ).fetchone()[0] == 0
    events = repository.list_audit_events("document_provider_failure")
    assert [event["event_type"] for event in events] == [
        "multimodal_ingestion_failed"
    ]
    serialized = str(events[0]["payload"])
    assert "private_candidate" not in serialized
    assert "token" not in serialized
    assert events[0]["payload"]["error_type"] == "RuntimeError"
