from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
from time import perf_counter


REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
APP_SOURCE = REPOSITORY_ROOT / "apps" / "desktop_reply_agent" / "src"
PLUGIN_SOURCE = REPOSITORY_ROOT / "packages" / "candidate_platform_plugins" / "src"
for source_root in (APP_SOURCE, PLUGIN_SOURCE):
    value = str(source_root)
    if value not in sys.path:
        sys.path.insert(0, value)

from desktop_reply_agent.candidate_release_fixture import (  # noqa: E402
    CandidateReleaseFixtureBuilder,
    candidate_release_business_summary,
    candidate_release_dto_snapshot,
    scan_candidate_release_safety,
)
from desktop_reply_agent.candidate_web_projection import (  # noqa: E402
    CandidateWebProjection,
)
from desktop_reply_agent.career_store import CareerRepository  # noqa: E402
from desktop_reply_agent.opportunity_query_service import (  # noqa: E402
    OpportunityQueryService,
)


def run_release_gate(
    *,
    work_directory: Path,
    report_directory: Path,
) -> dict[str, object]:
    work_root = work_directory.resolve()
    report_root = report_directory.resolve()
    work_root.mkdir(parents=True, exist_ok=False)
    report_root.mkdir(parents=True, exist_ok=True)
    database_path = work_root / "candidate_release_gate.sqlite3"

    build_started_at = perf_counter()
    manifest = CandidateReleaseFixtureBuilder(database_path).build()
    fixture_build_seconds = perf_counter() - build_started_at
    repository = CareerRepository(database_path)

    workspace_started_at = perf_counter()
    workspace_projection = CandidateWebProjection(repository).snapshot()
    workspace_projection_seconds = perf_counter() - workspace_started_at
    workspace_projection_bytes = len(
        json.dumps(
            workspace_projection,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    )
    release_dto = candidate_release_dto_snapshot(database_path)
    safety_scan = scan_candidate_release_safety(
        database_path,
        dto_snapshot=release_dto,
    )
    workspace_safety_scan = scan_candidate_release_safety(
        database_path,
        dto_snapshot={"workspaceProjection": workspace_projection},
    )

    query_started_at = perf_counter()
    query = OpportunityQueryService(repository).query(
        sort=[{"field": "updatedAt", "direction": "desc"}],
        limit=200,
    )
    opportunity_query_seconds = perf_counter() - query_started_at
    integrity = repository.integrity_report()
    source_business_summary = candidate_release_business_summary(database_path)
    backup_path = work_root / "candidate_release_gate_recovery.sqlite3"
    backup = repository.create_backup(backup_path)
    recovery_integrity = CareerRepository(backup_path).integrity_report()
    recovery_business_summary = candidate_release_business_summary(backup_path)
    recovery_business_equivalent = (
        source_business_summary.to_dict() == recovery_business_summary.to_dict()
    )

    representative_fixture_ready = all(
        (
            manifest.confirmed_candidate_evidence_count >= 1,
            manifest.rejected_candidate_evidence_count >= 1,
            manifest.company_conflict_count >= 1,
            manifest.stale_company_evidence_count >= 1,
            manifest.communication_draft_count >= 1,
            manifest.interview_conflict_count >= 1,
            manifest.preparation_budget_count >= 1,
            manifest.platform_capability_state_count >= 2,
            manifest.available_platform_count >= 1,
        )
    )
    external_writes_enabled = (
        safety_scan.external_writes_enabled
        or workspace_safety_scan.external_writes_enabled
    )
    contains_private_paths = (
        safety_scan.contains_private_paths
        or workspace_safety_scan.contains_private_paths
    )

    checks = {
        "fixtureMinimums": (
            manifest.opportunity_count >= 200
            and manifest.document_count >= 100
            and manifest.company_count >= 2
            and manifest.interview_count >= 2
        ),
        "databaseIntegrity": bool(integrity["healthy"]),
        "recoveryIntegrity": bool(recovery_integrity["healthy"]),
        "recoveryBusinessEquivalent": recovery_business_equivalent,
        "representativeCrossModuleFixture": representative_fixture_ready,
        "queryCompleteness": (
            query["totalCount"] == manifest.opportunity_count
            and query["count"] == manifest.opportunity_count
        ),
        "queryPerformance": opportunity_query_seconds < 2,
        "workspaceProjectionContract": (
            workspace_projection.get("snapshotContract", {}).get(
                "contractVersion"
            )
            == "candidate_workspace_summary_v2"
        ),
        "workspaceProjectionPerformance": workspace_projection_seconds < 2,
        "workspaceProjectionPayloadBudget": workspace_projection_bytes < 192 * 1024,
        "externalWritesFrozen": not external_writes_enabled,
        "privatePathsAbsent": not contains_private_paths,
        "safetyScanMatchesFixture": (
            manifest.safety_scan_fingerprint
            == safety_scan.deterministic_fingerprint
        ),
        "businessSummaryMatchesFixture": (
            manifest.business_summary_fingerprint
            == source_business_summary.deterministic_fingerprint
        ),
    }
    status = "passed" if all(checks.values()) else "failed"
    created_at = datetime.now(timezone.utc).isoformat()
    result: dict[str, object] = {
        "schema": "candidate_product_release_gate_v2",
        "status": status,
        "createdAt": created_at,
        "scope": "offline_isolated",
        "manifest": manifest.to_dict(),
        "checks": checks,
        "performance": {
            "fixtureBuildSeconds": round(fixture_build_seconds, 6),
            "opportunityQuerySeconds": round(opportunity_query_seconds, 6),
            "queryBudgetSeconds": 2,
            "workspaceProjectionSeconds": round(workspace_projection_seconds, 6),
            "workspaceProjectionBudgetSeconds": 2,
            "workspaceProjectionBytes": workspace_projection_bytes,
            "workspaceProjectionBudgetBytes": 192 * 1024,
        },
        "database": {
            "schemaVersion": integrity["schemaVersion"],
            "expectedSchemaVersion": integrity["expectedSchemaVersion"],
            "healthy": integrity["healthy"],
            "foreignKeyViolationCount": integrity["foreignKeyViolationCount"],
        },
        "recovery": {
            "healthy": recovery_integrity["healthy"],
            "sha256": backup["sha256"],
            "sizeBytes": backup["sizeBytes"],
            "businessEquivalent": recovery_business_equivalent,
            "sourceBusinessSummary": source_business_summary.to_dict(),
            "recoveryBusinessSummary": recovery_business_summary.to_dict(),
        },
        "safety": {
            "externalWritesEnabled": external_writes_enabled,
            "containsPrivatePaths": contains_private_paths,
            "realApplicationsSent": safety_scan.application_commitment_count > 0,
            "realHrMessagesSent": any(
                "candidate_communication" in location
                for location in safety_scan.external_write_true_locations
            ),
            "livePlatformTested": False,
            "databaseAndDtoScan": safety_scan.to_dict(),
            "workspaceProjectionScan": workspace_safety_scan.to_dict(),
        },
    }

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    json_path = report_root / f"candidate_product_release_gate_{stamp}.json"
    markdown_path = report_root / f"candidate_product_release_gate_{stamp}.md"
    json_path.write_text(
        json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True),
        encoding="utf-8",
    )
    lines = [
        "# Candidate product release gate",
        "",
        f"- Status: `{status}`",
        f"- Scope: `offline_isolated`",
        f"- Career schema: `{integrity['schemaVersion']}`",
        f"- Opportunities: `{manifest.opportunity_count}`",
        f"- Documents: `{manifest.document_count}`",
        f"- Companies: `{manifest.company_count}`",
        f"- Interviews: `{manifest.interview_count}`",
        f"- Cross-module representative fixture: `{representative_fixture_ready}`",
        f"- Fixture build: `{fixture_build_seconds:.3f}s`",
        f"- 200-job query: `{opportunity_query_seconds:.3f}s`",
        f"- Workspace projection: `{workspace_projection_seconds:.3f}s` / "
        f"`{workspace_projection_bytes}` bytes",
        f"- Recovery business equivalence: `{recovery_business_equivalent}`",
        f"- External writes: `{'enabled' if external_writes_enabled else 'disabled'}`",
        f"- Private locators: `{'found' if contains_private_paths else 'absent'}`",
        "- Real Zhilian/BOSS write validation: `not run`",
        "",
        "## Checks",
        "",
    ]
    lines.extend(
        f"- {'PASS' if passed else 'FAIL'} `{name}`"
        for name, passed in checks.items()
    )
    lines.extend(
        (
            "",
            "The database and recovery copy are synthetic and contain no user file "
            "paths, credentials, applications, or outbound HR messages.",
            "",
        )
    )
    markdown_path.write_text("\n".join(lines), encoding="utf-8")
    result["reports"] = {
        "json": str(json_path),
        "markdown": str(markdown_path),
    }
    if status != "passed":
        raise RuntimeError(json.dumps(result, ensure_ascii=False, indent=2))
    return result


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run the isolated candidate product T014 release gate."
    )
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    parser.add_argument(
        "--work-directory",
        type=Path,
        default=REPOSITORY_ROOT / "work" / f"candidate_release_gate_{timestamp}",
    )
    parser.add_argument(
        "--report-directory",
        type=Path,
        default=REPOSITORY_ROOT / "outputs",
    )
    args = parser.parse_args()
    result = run_release_gate(
        work_directory=args.work_directory,
        report_directory=args.report_directory,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
