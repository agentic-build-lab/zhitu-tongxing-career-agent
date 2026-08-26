from __future__ import annotations

from datetime import datetime
import json
from pathlib import Path
from typing import Any

from .audit import AuditChain
from .core import IncidentCopilot, KnowledgeBase


def evaluate_fixture(knowledge_path: str | Path, scenarios_path: str | Path) -> dict[str, Any]:
    scenarios = json.loads(Path(scenarios_path).read_text(encoding="utf-8"))["scenarios"]
    case_results: list[dict[str, Any]] = []
    for scenario in scenarios:
        audit = AuditChain()
        copilot = IncidentCopilot(KnowledgeBase.from_json(knowledge_path), audit=audit)
        result = copilot.analyze(
            scenario["events"],
            authorized_sites=set(scenario["authorized_sites"]),
            now=datetime.fromisoformat(scenario["now"].replace("Z", "+00:00")),
        )
        expected = scenario["expected"]
        checks = {
            "risk_level": result.risk_level.value == expected["risk_level"],
            "state": result.state.value == expected["state"],
            "approval_required": result.approval_required is expected["approval_required"],
            "unique_event_count": result.unique_event_count == expected["unique_event_count"],
            "read_only": result.control_write_allowed is False,
            "audit_integrity": audit.verify(),
            "citation_or_fail_closed": bool(result.citations) or result.state.value == "failed_closed",
        }
        case_results.append(
            {
                "case_id": scenario["case_id"],
                "passed": all(checks.values()),
                "checks": checks,
                "result": result.to_dict(),
            }
        )
    passed = sum(item["passed"] for item in case_results)
    return {
        "contract_version": "power_incident_copilot_eval_v1",
        "data_boundary": "fixed_synthetic_fixtures_only",
        "execution_boundary": "advisory_only_no_scada_or_ems_write",
        "case_count": len(case_results),
        "passed_cases": passed,
        "failed_cases": len(case_results) - passed,
        "pass_rate": passed / len(case_results) if case_results else 0.0,
        "cases": case_results,
    }


def write_report(report: dict[str, Any], path: str | Path) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

