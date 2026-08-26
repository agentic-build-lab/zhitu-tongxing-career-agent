from __future__ import annotations

import argparse
import json
from pathlib import Path

from .evaluation import evaluate_fixture


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--fixture", default="fixtures/eval_cases.json")
    parser.add_argument("--output", default="work/evaluation.json")
    args = parser.parse_args()
    report = evaluate_fixture(args.fixture)
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False))
    raise SystemExit(0 if report["passed"] else 1)


if __name__ == "__main__":
    main()
