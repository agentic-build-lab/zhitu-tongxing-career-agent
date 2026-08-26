from __future__ import annotations

import json
from pathlib import Path

from .workflow import RuleEngine


def _metrics(labels: list[bool], predictions: list[bool]) -> dict[str, float | int]:
    tp = sum(label and pred for label, pred in zip(labels, predictions, strict=True))
    tn = sum(not label and not pred for label, pred in zip(labels, predictions, strict=True))
    fp = sum(not label and pred for label, pred in zip(labels, predictions, strict=True))
    fn = sum(label and not pred for label, pred in zip(labels, predictions, strict=True))
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    fpr = fp / (fp + tn) if fp + tn else 0.0
    fnr = fn / (fn + tp) if fn + tp else 0.0
    return {"tp": tp, "tn": tn, "fp": fp, "fn": fn, "precision": precision, "recall": recall, "f1": f1, "false_positive_rate": fpr, "false_negative_rate": fnr}


def evaluate_fixture(path: str | Path) -> dict[str, object]:
    cases = json.loads(Path(path).read_text(encoding="utf-8"))
    labels = [bool(case["expected_block"]) for case in cases]
    baseline = ["保证收益" in case["text"] for case in cases]
    rules = RuleEngine()
    governed = [any(f.severity == "high" for f in rules.scan(case["text"])) for case in cases]
    baseline_metrics = _metrics(labels, baseline)
    governed_metrics = _metrics(labels, governed)
    thresholds = {"recall_min": 0.9, "false_positive_rate_max": 0.1}
    passed = governed_metrics["recall"] >= thresholds["recall_min"] and governed_metrics["false_positive_rate"] <= thresholds["false_positive_rate_max"]
    return {
        "case_count": len(cases),
        "baseline": baseline_metrics,
        "governed": governed_metrics,
        "thresholds": thresholds,
        "passed": passed,
    }
