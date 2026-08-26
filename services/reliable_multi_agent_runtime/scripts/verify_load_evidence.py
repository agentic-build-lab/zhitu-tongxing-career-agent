"""Verify the immutable load snapshot and its human/machine summaries."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path


SERVICE_ROOT = Path(__file__).resolve().parents[1]
MANIFEST_PATH = SERVICE_ROOT / "evidence_manifest.json"
VALIDATION_REPORT_PATH = SERVICE_ROOT / "validation_report.md"
FACT_SHEET_PATH = SERVICE_ROOT / "project_fact_sheet.md"


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def main() -> int:
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    validation = manifest["local_load_validation"]
    raw_path = SERVICE_ROOT / validation["raw_report"]
    raw_bytes = raw_path.read_bytes()
    actual_sha256 = hashlib.sha256(raw_bytes).hexdigest()
    raw = json.loads(raw_bytes)

    require(
        actual_sha256 == validation["raw_report_sha256"],
        "immutable raw report SHA-256 does not match the manifest",
    )
    require(
        raw["run_instance_id"] == validation["run_instance_id"],
        "run_instance_id differs between raw report and manifest",
    )
    require(
        raw["fixed_client_concurrency_steps"]
        == validation["fixed_client_concurrency_steps"],
        "fixed concurrency steps differ between raw report and manifest",
    )

    count_names = (
        "success",
        "rejected",
        "timed_out",
        "cancelled",
        "error",
        "sqlite_lock_errors",
        "event_replay_passed",
    )
    calculated_counts = {
        name: sum(int(step["counts"][name]) for step in raw["steps"])
        for name in count_names
    }
    for name in count_names:
        require(
            int(raw["aggregate_counts"][name]) == calculated_counts[name],
            f"raw aggregate {name} does not equal the sum of step counts",
        )
        require(
            int(validation["aggregate_counts"][name]) == calculated_counts[name],
            f"manifest aggregate {name} does not equal the raw report",
        )

    latest_alias = SERVICE_ROOT / validation["latest_run_alias_at_validation_time"]
    require(latest_alias.exists(), "latest-run alias is missing")
    require(
        hashlib.sha256(latest_alias.read_bytes()).hexdigest() == actual_sha256,
        "latest-run alias no longer matches the immutable validation snapshot",
    )

    validation_text = VALIDATION_REPORT_PATH.read_text(encoding="utf-8")
    fact_sheet_text = FACT_SHEET_PATH.read_text(encoding="utf-8")
    run_instance_id = raw["run_instance_id"]
    success = calculated_counts["success"]
    rejected = calculated_counts["rejected"]
    for document_name, document_text in (
        ("validation_report.md", validation_text),
        ("project_fact_sheet.md", fact_sheet_text),
    ):
        require(
            run_instance_id in document_text,
            f"{document_name} does not reference the immutable run instance",
        )
        require(
            actual_sha256 in document_text,
            f"{document_name} does not reference the immutable SHA-256",
        )
        require(
            f"`{success}`" in document_text
            and f"`{rejected}`" in document_text,
            f"{document_name} does not contain the observed aggregate counts",
        )

    print(
        json.dumps(
            {
                "verified": True,
                "raw_report": str(raw_path),
                "sha256": actual_sha256,
                "run_instance_id": run_instance_id,
                "aggregate_counts": calculated_counts,
                "documents_checked": [
                    str(MANIFEST_PATH),
                    str(VALIDATION_REPORT_PATH),
                    str(FACT_SHEET_PATH),
                    str(latest_alias),
                ],
            },
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
