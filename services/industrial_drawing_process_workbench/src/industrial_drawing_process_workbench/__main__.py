from __future__ import annotations

import argparse
import json

from .evaluation import evaluate, write_report


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dxf", default="fixtures/synthetic_pump_shaft_v1.dxf")
    parser.add_argument("--pdf", default="../../output/pdf/synthetic_pump_shaft_drawing_v1.pdf")
    parser.add_argument("--knowledge", default="fixtures/process_knowledge.json")
    parser.add_argument("--output", default="work/evaluation_report.json")
    args = parser.parse_args()
    report = evaluate(args.dxf, args.pdf, args.knowledge)
    write_report(report, args.output)
    print(json.dumps({"passed": report["passed"], "checks": report["checks"]}, ensure_ascii=False))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

