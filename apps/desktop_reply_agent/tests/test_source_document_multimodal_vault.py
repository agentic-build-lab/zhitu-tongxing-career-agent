from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
import sqlite3
from threading import Barrier
from typing import Sequence

from docx import Document
from PIL import Image
import pytest

from desktop_reply_agent.career_store import CareerRepository
from desktop_reply_agent.source_document_multimodal_ingestion import (
    ImageAnalysisContext,
    OcrRecognition,
    SourceDocumentMultimodalIngestionService,
)
from desktop_reply_agent.source_document_multimodal_models import BoundingBox
from desktop_reply_agent.source_document_multimodal_repository import (
    SourceDocumentMultimodalRepository,
)
from desktop_reply_agent.source_document_multimodal_vault import (
    SourceDocumentMultimodalVaultService,
)
from desktop_reply_agent.source_document_repository import SourceDocumentRepository


@dataclass
class _LocalOcr:
    provider_id: str = "vault_test_local_ocr"
    version: str = "1.0"
    local_only: bool = True

    def __post_init__(self) -> None:
        self.calls = 0

    def recognize(
        self,
        image: Image.Image,
        *,
        context: ImageAnalysisContext,
    ) -> Sequence[OcrRecognition]:
        self.calls += 1
        return [
            OcrRecognition(
                text="OCR draft must not become main-vault text",
                bounding_box=BoundingBox(
                    x=0,
                    y=0,
                    width=image.width,
                    height=image.height,
                    image_width=image.width,
                    image_height=image.height,
                ),
                confidence=0.99,
            )
        ]


def _services(
    tmp_path: Path,
    *,
    ocr_provider=None,
    source_repository_class=SourceDocumentRepository,
):
    career = CareerRepository(tmp_path / "career.sqlite3")
    multimodal_repository = SourceDocumentMultimodalRepository(career)
    multimodal_repository.initialize_draft_schema()
    source_repository = source_repository_class(career)
    ingestion = SourceDocumentMultimodalIngestionService(
        multimodal_repository,
        ocr_provider=ocr_provider,
    )
    return (
        career,
        multimodal_repository,
        source_repository,
        SourceDocumentMultimodalVaultService(source_repository, ingestion),
    )


def _write_docx(path: Path) -> None:
    document = Document()
    document.add_heading("Project evidence", level=1)
    document.add_paragraph("I implemented a grounded retrieval workflow.")
    table = document.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "Field"
    table.cell(0, 1).text = "Value"
    table.cell(1, 0).text = "Validation"
    table.cell(1, 1).text = "Regression suite retained"
    document.save(path)


def test_image_ocr_remains_pending_and_main_vault_has_no_text_segments(
    tmp_path: Path,
) -> None:
    path = tmp_path / "private_candidate_scan.png"
    Image.new("RGB", (32, 20), "white").save(path, format="PNG")
    ocr = _LocalOcr()
    career, multimodal_repository, source_repository, service = _services(
        tmp_path,
        ocr_provider=ocr,
    )

    result = service.import_document(
        path,
        document_kind="candidate",
        owner_type="candidate_profile",
        owner_id="primary",
    )

    assert result.created is True
    assert result.document.extraction_status == "ocr_required"
    assert result.document.segment_count == 0
    assert result.document.text_sha256 == ""
    assert result.segments == ()
    assert source_repository.list_segments(result.document.document_id) == []
    assert result.bundle is not None
    assert result.bundle.structure_segments == ()
    assert len(result.bundle.ocr_spans) == 1
    assert result.bundle.ocr_spans[0].review_state == "pending"
    assert result.bundle.ocr_spans[0].fact_status == "draft_only"
    assert ocr.calls == 1
    assert multimodal_repository.get_bundle(result.bundle.run.run_id) is not None

    public = result.to_dict()
    assert "source_path" not in public["document"]
    assert str(path.resolve()) not in str(public)
    assert "OCR draft must not become main-vault text" not in str(public)
    assert public["pending_review"]["ocr_span_count"] == 1
    with sqlite3.connect(career.path) as connection:
        lifecycle = connection.execute(
            "SELECT status FROM source_document_lifecycle_states WHERE document_id = ?",
            (result.document.document_id,),
        ).fetchone()
    assert lifecycle == ("active",)


@pytest.mark.parametrize("suffix", [".docx", ".csv"])
def test_structured_docx_and_csv_segments_enter_main_vault(
    tmp_path: Path,
    suffix: str,
) -> None:
    path = tmp_path / f"candidate_material{suffix}"
    if suffix == ".docx":
        _write_docx(path)
    else:
        path.write_text(
            "skill,level\nPython,advanced\n=cmd(),inert\n",
            encoding="utf-8",
        )
    _career, _multimodal_repository, source_repository, service = _services(
        tmp_path
    )

    result = service.import_document(
        path,
        document_kind="candidate",
        owner_type="candidate_profile",
        owner_id="primary",
    )

    assert result.document.extraction_status == "extracted"
    assert result.document.segment_count == len(result.segments) > 0
    assert result.document.extracted_characters == sum(
        item.character_count for item in result.segments
    )
    assert result.bundle is not None
    assert len(result.bundle.structure_segments) > 0
    assert result.bundle.ocr_spans == ()
    assert result.bundle.visual_drafts == ()
    assert source_repository.list_segments(result.document.document_id) == list(
        result.segments
    )
    assert all(
        item.locator["multimodal_run_id"] == result.bundle.run.run_id
        and item.locator["multimodal_segment_id"]
        for item in result.segments
    )
    if suffix == ".csv":
        assert result.document.file_suffix == ".csv"
        formula = next(item for item in result.segments if item.text == "=cmd()")
        assert formula.locator["formula_evaluated"] is False
    else:
        assert result.document.file_suffix == ".docx"


def test_same_owner_kind_and_file_is_idempotent_before_multimodal_ingestion(
    tmp_path: Path,
) -> None:
    path = tmp_path / "candidate.csv"
    path.write_text("skill,level\nPython,advanced\n", encoding="utf-8")
    career, _multimodal_repository, _source_repository, service = _services(tmp_path)

    first = service.import_document(
        path,
        document_kind="candidate",
        owner_type="candidate_profile",
        owner_id="primary",
    )
    second = service.import_document(
        path,
        document_kind="candidate",
        owner_type="candidate_profile",
        owner_id="primary",
    )

    assert first.created is True
    assert first.multimodal_created is True
    assert second.created is False
    assert second.multimodal_created is False
    assert second.provider_calls == {
        "ocr": 0,
        "pdf_rasterizer": 0,
        "visual": 0,
        "legacy_doc_converter": 0,
    }
    assert second.document.document_id == first.document.document_id
    assert second.bundle is not None and first.bundle is not None
    assert second.bundle.run.run_id == first.bundle.run.run_id
    with sqlite3.connect(career.path) as connection:
        document_count = connection.execute(
            "SELECT COUNT(*) FROM source_documents"
        ).fetchone()[0]
        run_count = connection.execute(
            "SELECT COUNT(*) FROM source_document_multimodal_ingestion_runs"
        ).fetchone()[0]
        orphan_count = connection.execute(
            """
            SELECT COUNT(*)
            FROM source_document_multimodal_ingestion_runs AS run
            LEFT JOIN source_documents AS document
              ON document.document_id = run.document_id
            WHERE document.document_id IS NULL
            """
        ).fetchone()[0]
    assert (document_count, run_count, orphan_count) == (1, 1, 0)


def test_concurrent_duplicate_imports_share_deterministic_document_and_run(
    tmp_path: Path,
) -> None:
    path = tmp_path / "concurrent_candidate.csv"
    path.write_text("skill,level\nPython,advanced\n", encoding="utf-8")
    career, _multimodal_repository, _source_repository, service = _services(tmp_path)
    original_extract = service.multimodal_ingestion._extract
    barrier = Barrier(2)

    def synchronized_extract(content, *, detected_mime, options):
        result = original_extract(
            content,
            detected_mime=detected_mime,
            options=options,
        )
        barrier.wait(timeout=10)
        return result

    service.multimodal_ingestion._extract = synchronized_extract

    def import_once():
        return service.import_document(
            path,
            document_kind="candidate",
            owner_type="candidate_profile",
            owner_id="primary",
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _index: import_once(), range(2)))
    assert sorted(item.created for item in results) == [False, True]
    assert len({item.document.document_id for item in results}) == 1
    assert all(item.bundle is not None for item in results)
    assert len({item.bundle.run.run_id for item in results if item.bundle}) == 1
    with sqlite3.connect(career.path) as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM source_documents"
        ).fetchone()[0] == 1
        assert connection.execute(
            "SELECT COUNT(*) FROM source_document_multimodal_ingestion_runs"
        ).fetchone()[0] == 1
        assert connection.execute(
            """
            SELECT COUNT(*)
            FROM source_document_multimodal_ingestion_runs AS run
            LEFT JOIN source_documents AS document
              ON document.document_id = run.document_id
            WHERE document.document_id IS NULL
            """
        ).fetchone()[0] == 0


class _FailingSourceRepository(SourceDocumentRepository):
    def save_import(self, document, segments):
        raise RuntimeError("simulated main vault failure")


def test_main_vault_failure_leaves_no_document_or_orphan_and_retry_reingests(
    tmp_path: Path,
) -> None:
    path = tmp_path / "candidate.csv"
    path.write_text("skill,level\nPython,advanced\n", encoding="utf-8")
    career, multimodal_repository, _failing_repository, failing_service = _services(
        tmp_path,
        source_repository_class=_FailingSourceRepository,
    )

    with pytest.raises(RuntimeError, match="simulated main vault failure"):
        failing_service.import_document(
            path,
            document_kind="candidate",
            owner_type="candidate_profile",
            owner_id="primary",
        )
    main_repository = SourceDocumentRepository(career)
    assert main_repository.list_documents(include_inactive=True) == []
    with sqlite3.connect(career.path) as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM source_document_multimodal_ingestion_runs"
        ).fetchone()[0] == 0

    retry_service = SourceDocumentMultimodalVaultService(
        main_repository,
        SourceDocumentMultimodalIngestionService(multimodal_repository),
    )
    recovered = retry_service.import_document(
        path,
        document_kind="candidate",
        owner_type="candidate_profile",
        owner_id="primary",
    )
    assert recovered.created is True
    assert recovered.multimodal_created is True
    with sqlite3.connect(career.path) as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM source_documents"
        ).fetchone()[0] == 1
        assert connection.execute(
            "SELECT COUNT(*) FROM source_document_multimodal_ingestion_runs"
        ).fetchone()[0] == 1
        assert connection.execute(
            """
            SELECT COUNT(*)
            FROM source_document_multimodal_ingestion_runs AS run
            LEFT JOIN source_documents AS document
              ON document.document_id = run.document_id
            WHERE document.document_id IS NULL
            """
        ).fetchone()[0] == 0
