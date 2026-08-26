from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .adapters import IntegrationCoordinator, MockEnterpriseAdapter
from .knowledge import ProcessKnowledgeBase
from .parsers import DxfParser, PdfDrawingParser, merge_documents
from .workflow import ProcessWorkbench


def evaluate(dxf_path: str | Path, pdf_path: str | Path, knowledge_path: str | Path) -> dict[str, Any]:
    dxf = DxfParser().parse(dxf_path)
    pdf = PdfDrawingParser().parse(pdf_path)
    drawing = merge_documents(dxf, pdf)
    result = ProcessWorkbench(ProcessKnowledgeBase.from_json(knowledge_path)).run(drawing)
    adapters = tuple(MockEnterpriseAdapter(name) for name in ("CAD", "PLM", "MES", "ERP"))
    coordinator = IntegrationCoordinator(adapters)
    integration_status = coordinator.publish(
        result.plan_fingerprint,
        {"drawing_id": drawing.drawing_id, "revision": drawing.revision},
        fail_at="MES",
    )
    extracted_dimensions = {item.name: [item.nominal_mm, item.tolerance_mm] for item in drawing.dimensions}
    checks = {
        "drawing_id": drawing.drawing_id == "PUMP-SHAFT-001",
        "revision": drawing.revision == "A",
        "material": drawing.material == "42CrMo",
        "shaft_diameter": extracted_dimensions.get("shaft_diameter") == [25.0, 0.02],
        "overall_length": extracted_dimensions.get("overall_length") == [120.0, 0.1],
        "source_count": len(drawing.source_paths) == 2,
        "citations_present": bool(result.citations),
        "human_review_required": result.human_review_required,
        "production_write_disabled": result.production_write_allowed is False,
        "partial_failure_compensated": integration_status == "partial_failure_compensated",
        "mock_only_statuses": all("mock" in entry.status or entry.status == "retry_pending" for entry in coordinator.outbox),
    }
    return {
        "contract_version": "industrial_drawing_process_workbench_eval_v1",
        "data_boundary": "self_authored_synthetic_dxf_pdf_and_process_cards_only",
        "execution_boundary": "mock_connectors_only_no_enterprise_or_machine_control",
        "passed": all(checks.values()),
        "checks": checks,
        "drawing": drawing.to_dict(),
        "workbench_result": result.to_dict(),
        "integration_status": integration_status,
        "outbox": [
            {
                "adapter": entry.adapter,
                "idempotency_key": entry.idempotency_key,
                "status": entry.status,
            }
            for entry in coordinator.outbox
        ],
    }


def write_report(report: dict[str, Any], path: str | Path) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

