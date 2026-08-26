from __future__ import annotations

import json
from pathlib import Path
import sys

from PIL import Image

from candidate_platform_plugins import select_executor_model
from desktop_reply_agent.codex_control import CodexControlService
from desktop_reply_agent.career_models import JobOpportunity
from desktop_reply_agent.career_store import CareerRepository
from desktop_reply_agent.source_document_multimodal_ingestion import (
    MultimodalIngestionOptions,
    SourceDocumentMultimodalIngestionService,
)
from desktop_reply_agent.source_document_multimodal_repository import (
    SourceDocumentMultimodalRepository,
)


REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
SCRIPTS_ROOT = REPOSITORY_ROOT / "scripts"
if str(SCRIPTS_ROOT) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_ROOT))

from run_candidate_degraded_operation_gate import (  # noqa: E402
    AUTOMATED_SCENARIOS,
    FAIL,
    NOT_RUN,
    PASS,
    run_degraded_operation_gate,
)


REQUIRED_SCENARIOS = {
    "codex_model_missing",
    "map_route_provider_missing",
    "company_search_unavailable",
    "ocr_visual_unavailable",
    "document_remove_purge_recovery",
    "platform_uninstalled_or_risk_paused",
    "web_strict_error",
    "legacy_or_corrupt_database",
    "sleep_resume_recovery",
}


def test_degraded_matrix_covers_required_scenarios_with_real_test_nodes() -> None:
    assert {item.scenario_id for item in AUTOMATED_SCENARIOS} == REQUIRED_SCENARIOS
    all_nodes: list[str] = []
    for scenario in AUTOMATED_SCENARIOS:
        assert scenario.evidence_scope == "offline_isolated"
        assert scenario.expected_behavior
        assert scenario.mapped_tests
        for node in scenario.mapped_tests:
            relative_path = node.split("::", 1)[0]
            assert "::test_" in node
            assert (REPOSITORY_ROOT / relative_path).is_file()
            all_nodes.append(node)
    assert len(all_nodes) == len(set(all_nodes))


def test_codex_and_model_absence_preserves_local_control_without_external_write(
    tmp_path: Path,
) -> None:
    selection = select_executor_model({})
    assert selection.ready is False
    assert selection.provider == ""

    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.upsert_opportunity(
        JobOpportunity(
            "job_without_codex",
            company_name="隔离测试公司",
            job_title="AI 工程师",
        )
    )
    control = CodexControlService(repository)
    status = control.status()
    queued = control.enqueue(
        work_type="job_analysis",
        opportunity_id="job_without_codex",
        actor="user",
    )

    assert queued["created"] is True
    assert status["capabilities"]["executeLiveSend"] is False
    assert status["callerCanPerformExternalWrites"] is False
    assert status["liveExternalWritesEnabled"] is False
    assert status["fallbackReasoners"] == ["deepseek", "zhipu"]


def test_missing_ocr_and_visual_providers_persist_explicit_partial_result(
    tmp_path: Path,
) -> None:
    image_path = tmp_path / "diagram.png"
    Image.new("RGB", (16, 10), "white").save(image_path, format="PNG")
    repository = SourceDocumentMultimodalRepository(
        tmp_path / "multimodal.sqlite3"
    )
    repository.initialize_draft_schema()

    result = SourceDocumentMultimodalIngestionService(repository).ingest(
        image_path,
        document_id="document_missing_local_providers",
        options=MultimodalIngestionOptions(
            enable_ocr=True,
            enable_visual_analysis=True,
        ),
    )

    assert result.created is True
    assert result.provider_calls == {
        "ocr": 0,
        "pdf_rasterizer": 0,
        "visual": 0,
        "legacy_doc_converter": 0,
    }
    assert result.bundle.ocr_spans == ()
    assert result.bundle.visual_drafts == ()
    assert set(result.bundle.run.warnings) >= {
        "OCR was requested but no explicit local OCR provider is configured",
        "visual analysis was requested but no analyzer is configured",
    }
    assert "external_visual_analysis_called" not in {
        event["event_type"]
        for event in repository.list_audit_events(
            "document_missing_local_providers"
        )
    }


def test_manifest_only_run_is_truthful_not_run_and_never_claims_a_pass(
    tmp_path: Path,
) -> None:
    result = run_degraded_operation_gate(
        work_directory=tmp_path / "work",
        report_directory=tmp_path / "outputs",
        execute_tests=False,
    )

    assert result["automatedStatus"] == NOT_RUN
    assert result["status"] == NOT_RUN
    assert all(
        item["status"] == NOT_RUN for item in result["automatedScenarios"]
    )
    assert result["safety"]["realExternalWritesPerformed"] is False
    json_path = Path(result["reports"]["json"])
    markdown_path = Path(result["reports"]["markdown"])
    assert json_path.is_file()
    assert markdown_path.is_file()
    persisted = json.loads(json_path.read_text(encoding="utf-8"))
    assert persisted["status"] == NOT_RUN
    assert persisted["safety"]["realApplicationsSent"] is False
    assert persisted["safety"]["realHrMessagesSent"] is False


def test_any_automated_failure_prevents_gate_pass(tmp_path: Path) -> None:
    failing_id = "company_search_unavailable"

    def fake_runner(scenario, work_directory, timeout_seconds):
        del work_directory, timeout_seconds
        failed = scenario.scenario_id == failing_id
        return {
            "status": FAIL if failed else PASS,
            "reason": "synthetic failure" if failed else "synthetic pass",
            "durationSeconds": 0.0,
            "exitCode": 1 if failed else 0,
            "outputTail": "",
            "realExternalWritesPerformed": False,
        }

    result = run_degraded_operation_gate(
        work_directory=tmp_path / "work",
        report_directory=tmp_path / "outputs",
        scenario_runner=fake_runner,
    )

    assert result["automatedStatus"] == FAIL
    assert result["status"] == FAIL
    failed = next(
        item
        for item in result["automatedScenarios"]
        if item["scenarioId"] == failing_id
    )
    assert failed["status"] == FAIL
    assert result["safety"]["realExternalWritesPerformed"] is False
