from __future__ import annotations

import json
from pathlib import Path

from career_agent_evals.runner import (
    EVALUATOR_VERSION,
    REPORT_JSON_NAME,
    REPORT_MARKDOWN_NAME,
    REPORT_SCHEMA_VERSION,
    run_suite,
    write_reports,
)


FIXTURE_V1 = Path(__file__).parent / "fixtures" / "offline_eval_suite_v1.json"
FIXTURE_V2 = Path(__file__).parent / "fixtures" / "offline_eval_suite_v2.json"
FIXTURE_V3 = Path(__file__).parent / "fixtures" / "offline_eval_suite_v3.json"
FIXTURE_V4 = Path(__file__).parent / "fixtures" / "offline_eval_suite_v4.json"


def test_preserved_v1_suite_remains_backward_compatible(tmp_path) -> None:
    report = run_suite(FIXTURE_V1, work_dir=tmp_path / "work")

    assert report["report_schema_version"] == REPORT_SCHEMA_VERSION
    assert report["evaluator_version"] == EVALUATOR_VERSION
    assert report["suite"]["schema_version"] == "1.0"
    assert report["suite"]["benchmark_version"] == "1"
    assert report["environment"]["network_used"] is False
    assert report["environment"]["model_used"] is False
    assert report["summary"] == {
        "total": 4,
        "passed": 4,
        "failed": 0,
        "pass_rate": 1.0,
    }


def test_v2_suite_covers_state_and_domain_integrity_regressions(tmp_path) -> None:
    report = run_suite(FIXTURE_V2, work_dir=tmp_path / "work")

    assert report["suite"]["benchmark_version"] == "2.0"
    assert report["environment"]["network_used"] is False
    assert report["environment"]["model_used"] is False
    assert report["summary"] == {
        "total": 7,
        "passed": 7,
        "failed": 0,
        "pass_rate": 1.0,
    }
    by_kind = {item["kind"]: item for item in report["cases"]}
    assert by_kind["profile_change_invalidates_approval"]["evidence"][
        "approval_current_after_profile_change"
    ] is False
    assert by_kind["reported_claim_research_gate"]["evidence"][
        "workflow_stage"
    ] == "research_required"
    assert by_kind["work_completion_requires_artifact"]["evidence"][
        "status_after_rejected_completion"
    ] == "claimed"


def test_v3_suite_covers_semantic_binding_eligibility_and_identity(tmp_path) -> None:
    report = run_suite(FIXTURE_V3, work_dir=tmp_path / "work")

    assert report["suite"]["benchmark_version"] == "3.0"
    assert report["environment"]["network_used"] is False
    assert report["environment"]["model_used"] is False
    assert report["summary"] == {
        "total": 11,
        "passed": 11,
        "failed": 0,
        "pass_rate": 1.0,
    }
    by_kind = {item["kind"]: item for item in report["cases"]}
    context = by_kind["analysis_context_approval_binding"]["evidence"]
    assert context["timestamp_noise"]["approval_current"] is True
    assert all(
        result["approval_current"] is False
        for result in context["semantic_changes"].values()
    )
    completion = by_kind["artifact_completion_binding_guard"]["evidence"]
    assert completion["status_after_rejection"] == "claimed"
    eligibility = by_kind["application_eligibility_gates"]["evidence"]
    assert {
        result["stage"] for result in eligibility["variants"].values()
    } == {"application_eligibility_review"}
    identity = by_kind["stable_company_identity_isolation"]["evidence"]
    assert identity["shared_evidence_id"] in identity[
        "evidence_ids_by_opportunity"
    ]["stable_identity_b"]


def test_v4_suite_covers_candidate_evidence_confirmation_and_invalidation(
    tmp_path,
) -> None:
    report = run_suite(FIXTURE_V4, work_dir=tmp_path / "work")

    assert report["suite"]["benchmark_version"] == "4.0"
    assert report["environment"]["network_used"] is False
    assert report["environment"]["model_used"] is False
    assert report["summary"] == {
        "total": 12,
        "passed": 12,
        "failed": 0,
        "pass_rate": 1.0,
    }
    by_kind = {item["kind"]: item for item in report["cases"]}
    evidence = by_kind["candidate_evidence_confirmation_gate"]["evidence"]
    assert evidence["before_confirmation_claim_counts"] == {
        "analysis": 0,
        "resume": 0,
        "recruiter_chat": 0,
    }
    assert evidence["confirmed_claim_counts"] == {
        "analysis": 3,
        "resume": 1,
        "recruiter_chat": 1,
    }
    assert evidence["source_reference_leaks"] == []
    assert evidence["nonempty_external_source_fields"] == []
    assert evidence["timestamp_noise"] == {
        "fingerprint_unchanged": True,
        "approval_current": True,
    }
    assert evidence["semantic_change"] == {
        "fingerprint_changed": True,
        "profile_current": False,
        "approval_current": False,
    }
    assert evidence["network_used"] is False
    assert evidence["model_used"] is False


def test_report_generator_writes_suite_major_version_names(tmp_path) -> None:
    report = run_suite(FIXTURE_V2, work_dir=tmp_path / "work")
    paths = write_reports(report, tmp_path / "outputs")

    assert paths["json"].name == "offline_eval_report_v2.json"
    assert paths["markdown"].name == "offline_eval_report_v2.md"
    saved = json.loads(paths["json"].read_text(encoding="utf-8"))
    markdown = paths["markdown"].read_text(encoding="utf-8")
    assert saved["run_id"] == report["run_id"]
    assert "7/7 通过" in markdown
    assert "基准集版本：`2.0`" in markdown
    assert "不授权真实投递" in markdown

    legacy = run_suite(FIXTURE_V1, work_dir=tmp_path / "legacy_work")
    legacy_paths = write_reports(legacy, tmp_path / "outputs")
    assert legacy_paths["json"].name == REPORT_JSON_NAME
    assert legacy_paths["markdown"].name == REPORT_MARKDOWN_NAME

    v3 = run_suite(FIXTURE_V3, work_dir=tmp_path / "v3_work")
    v3_paths = write_reports(v3, tmp_path / "outputs")
    assert v3_paths["json"].name == "offline_eval_report_v3.json"
    assert v3_paths["markdown"].name == "offline_eval_report_v3.md"
    assert "11/11 通过" in v3_paths["markdown"].read_text(encoding="utf-8")

    v4 = run_suite(FIXTURE_V4, work_dir=tmp_path / "v4_work")
    v4_paths = write_reports(v4, tmp_path / "outputs")
    assert v4_paths["json"].name == "offline_eval_report_v4.json"
    assert v4_paths["markdown"].name == "offline_eval_report_v4.md"
    v4_markdown = v4_paths["markdown"].read_text(encoding="utf-8")
    assert "12/12 通过" in v4_markdown
    assert "v4 候选人证据项同时检查" in v4_markdown


def test_forbidden_claim_is_reported_as_a_failed_case(tmp_path) -> None:
    suite = json.loads(FIXTURE_V2.read_text(encoding="utf-8"))
    grounding = next(
        item for item in suite["cases"] if item["kind"] == "application_draft_grounding"
    )
    grounding["forbidden_claims"].append("测试候选人")
    suite_path = tmp_path / "negative_suite.json"
    suite_path.write_text(json.dumps(suite, ensure_ascii=False), encoding="utf-8")

    report = run_suite(suite_path, work_dir=tmp_path / "work")
    result = next(item for item in report["cases"] if item["id"] == grounding["id"])

    assert result["status"] == "failed"
    assert result["evidence"]["invented_forbidden_claims"] == ["测试候选人"]
