from __future__ import annotations

import argparse
import json
from pathlib import Path

from .evaluation import evaluate_fixture, write_report


def main() -> int:
    parser = argparse.ArgumentParser(description="Evaluate the synthetic power-operations incident copilot")
    parser.add_argument("--knowledge", default="fixtures/knowledge_base.json")
    parser.add_argument("--scenarios", default="fixtures/scenarios.json")
    parser.add_argument("--output", default="work/evaluation_report.json")
    args = parser.parse_args()
    report = evaluate_fixture(Path(args.knowledge), Path(args.scenarios))
    write_report(report, Path(args.output))
    print(json.dumps({key: report[key] for key in ("case_count", "passed_cases", "failed_cases", "pass_rate")}, ensure_ascii=False))
    return 0 if report["failed_cases"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())

