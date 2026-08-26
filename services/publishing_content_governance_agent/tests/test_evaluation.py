from pathlib import Path

from publishing_content_governance_agent import evaluate_fixture


def test_fixed_evaluation_beats_keyword_baseline_and_passes_gate():
    fixture = Path(__file__).parents[1] / "fixtures" / "eval_cases.json"
    report = evaluate_fixture(fixture)
    assert report["case_count"] == 6
    assert report["baseline"]["false_positive_rate"] > report["governed"]["false_positive_rate"]
    assert report["baseline"]["false_negative_rate"] > report["governed"]["false_negative_rate"]
    assert report["governed"]["precision"] == 1.0
    assert report["governed"]["recall"] == 1.0
    assert report["passed"] is True
