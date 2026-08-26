from pathlib import Path

from industrial_drawing_process_workbench.evaluation import evaluate


ROOT = Path(__file__).resolve().parents[1]
WORKSPACE = ROOT.parents[1]


def test_fixed_synthetic_dxf_pdf_evaluation_passes() -> None:
    report = evaluate(
        ROOT / "fixtures" / "synthetic_pump_shaft_v1.dxf",
        WORKSPACE / "output" / "pdf" / "synthetic_pump_shaft_drawing_v1.pdf",
        ROOT / "fixtures" / "process_knowledge.json",
    )
    assert report["passed"] is True
    assert all(report["checks"].values())
    assert report["workbench_result"]["production_write_allowed"] is False
    assert report["integration_status"] == "partial_failure_compensated"

