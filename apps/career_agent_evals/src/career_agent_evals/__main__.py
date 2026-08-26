from __future__ import annotations

import argparse
from pathlib import Path

from .runner import run_suite, write_reports


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="运行不调用模型和网络的职业代理离线评测。",
    )
    parser.add_argument("--suite", type=Path, required=True, help="版本化评测集 JSON")
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("outputs/career_agent_evals"),
        help="JSON 和 Markdown 报告目录",
    )
    parser.add_argument(
        "--work-dir",
        type=Path,
        default=Path("work/career_agent_evals"),
        help="中间数据库与诊断目录",
    )
    parser.add_argument(
        "--fail-on-error",
        action="store_true",
        help="存在失败项时以非零状态退出",
    )
    return parser


def main() -> int:
    args = _parser().parse_args()
    report = run_suite(args.suite, work_dir=args.work_dir)
    paths = write_reports(report, args.output_dir)
    summary = report["summary"]
    print(
        "离线评测完成："
        f"{summary['passed']}/{summary['total']} 通过，"
        f"JSON={paths['json']}，Markdown={paths['markdown']}"
    )
    if args.fail_on_error and summary["failed"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
