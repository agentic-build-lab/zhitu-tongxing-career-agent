from pathlib import Path

from power_operations_incident_copilot.evaluation import evaluate_fixture


ROOT = Path(__file__).resolve().parents[1]


def test_fixed_synthetic_evaluation_passes_all_scenarios() -> None:
    report = evaluate_fixture(
        ROOT / "fixtures" / "knowledge_base.json",
        ROOT / "fixtures" / "scenarios.json",
    )
    assert report["case_count"] == 4
    assert report["passed_cases"] == 4
    assert report["failed_cases"] == 0
    assert report["pass_rate"] == 1.0
    assert all(case["result"]["control_write_allowed"] is False for case in report["cases"])

