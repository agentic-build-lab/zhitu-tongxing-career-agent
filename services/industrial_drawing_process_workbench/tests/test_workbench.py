from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from industrial_drawing_process_workbench import (
    DrawingConflictError,
    DxfParser,
    IntegrationCoordinator,
    MockEnterpriseAdapter,
    PdfDrawingParser,
    ProcessKnowledgeBase,
    ProcessWorkbench,
    merge_documents,
)


ROOT = Path(__file__).resolve().parents[1]
WORKSPACE = ROOT.parents[1]
DXF = ROOT / "fixtures" / "synthetic_pump_shaft_v1.dxf"
PDF = WORKSPACE / "output" / "pdf" / "synthetic_pump_shaft_drawing_v1.pdf"
KNOWLEDGE = ROOT / "fixtures" / "process_knowledge.json"


def test_dxf_parser_extracts_machine_tags_and_handle_references() -> None:
    drawing = DxfParser().parse(DXF)
    assert drawing.drawing_id == "PUMP-SHAFT-001"
    assert drawing.revision == "A"
    assert drawing.material == "42CrMo"
    assert {item.name for item in drawing.dimensions} == {"shaft_diameter", "overall_length"}
    assert all(item.reference.locator.startswith("handle:") for item in drawing.dimensions)


def test_pdf_parser_extracts_same_title_block_with_page_references() -> None:
    drawing = PdfDrawingParser().parse(PDF)
    assert drawing.drawing_id == "PUMP-SHAFT-001"
    assert len(drawing.dimensions) == 2
    assert all(item.reference.locator.startswith("page:1:") for item in drawing.dimensions)


def test_merge_preserves_two_sources_and_exact_dimensions() -> None:
    drawing = merge_documents(DxfParser().parse(DXF), PdfDrawingParser().parse(PDF))
    dimensions = {item.name: (item.nominal_mm, item.tolerance_mm) for item in drawing.dimensions}
    assert len(drawing.source_paths) == 2
    assert dimensions["shaft_diameter"] == (25.0, 0.02)
    assert dimensions["overall_length"] == (120.0, 0.1)


def test_merge_rejects_revision_conflict() -> None:
    dxf = DxfParser().parse(DXF)
    pdf = replace(PdfDrawingParser().parse(PDF), revision="B")
    with pytest.raises(DrawingConflictError, match="revision"):
        merge_documents(dxf, pdf)


def test_merge_rejects_dimension_conflict() -> None:
    dxf = DxfParser().parse(DXF)
    pdf = PdfDrawingParser().parse(PDF)
    changed = replace(pdf.dimensions[0], nominal_mm=99.0)
    pdf = replace(pdf, dimensions=(changed, *pdf.dimensions[1:]))
    with pytest.raises(DrawingConflictError, match="dimension"):
        merge_documents(dxf, pdf)


def test_workflow_requires_human_review_and_disables_production_writes() -> None:
    drawing = merge_documents(DxfParser().parse(DXF), PdfDrawingParser().parse(PDF))
    result = ProcessWorkbench(ProcessKnowledgeBase.from_json(KNOWLEDGE)).run(drawing)
    assert result.state == "human_review_required"
    assert result.human_review_required is True
    assert result.production_write_allowed is False
    assert result.citations
    assert "inspect diameter, length, keyway and surface finish" in result.operations


def test_missing_process_knowledge_fails_closed() -> None:
    drawing = DxfParser().parse(DXF)
    knowledge = ProcessKnowledgeBase.from_json(KNOWLEDGE)
    knowledge.available = False
    result = ProcessWorkbench(knowledge).run(drawing)
    assert result.state == "failed_closed"
    assert result.fail_closed_reason == "process_knowledge_unavailable_or_no_match"
    assert result.production_write_allowed is False


def test_mock_adapter_is_idempotent_and_rejects_changed_payload() -> None:
    adapter = MockEnterpriseAdapter("PLM")
    first = adapter.apply("key-1", {"revision": "A"})
    replay = adapter.apply("key-1", {"revision": "A"})
    assert replay == first
    with pytest.raises(ValueError, match="different payload"):
        adapter.apply("key-1", {"revision": "B"})


def test_partial_failure_compensates_previously_applied_mock_operations() -> None:
    adapters = tuple(MockEnterpriseAdapter(name) for name in ("CAD", "PLM", "MES", "ERP"))
    coordinator = IntegrationCoordinator(adapters)
    status = coordinator.publish("plan-1", {"drawing_id": "PUMP-SHAFT-001"}, fail_at="MES")
    assert status == "partial_failure_compensated"
    assert adapters[0].operations["plan-1:CAD"].status == "compensated_in_mock"
    assert adapters[1].operations["plan-1:PLM"].status == "compensated_in_mock"
    assert adapters[2].operations["plan-1:MES"].status == "retry_pending"
    assert not adapters[3].operations

