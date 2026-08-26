from __future__ import annotations

import json
import sqlite3

import pytest

from desktop_reply_agent.candidate_evidence import CandidateEvidenceService
from desktop_reply_agent.career_models import (
    CandidateClaim,
    CandidateEvidenceRecord,
    CandidateEvidenceStatus,
    CandidateProfile,
)
from desktop_reply_agent.career_store import CAREER_SCHEMA_VERSION, CareerRepository
from desktop_reply_agent.candidate_platform_capability_schema import (
    rollback_candidate_platform_capability_schema_v21,
)


def _create_project_draft(
    service: CandidateEvidenceService,
    *,
    title: str = "智能控制项目",
    statement: str = "负责控制算法设计与测试",
    use_scopes: list[str] | None = None,
    source_reference: str = "local:project/readme.md",
    supersedes_evidence_id: str = "",
) -> dict[str, object]:
    return service.create_draft(
        evidence_type="project",
        title=title,
        objective="验证控制算法在真实噪声下的稳定性",
        responsibilities=["负责算法设计"],
        technical_stack=["Python", "MATLAB"],
        challenges=["传感器噪声较大"],
        actions=["设计滤波和闭环评测"],
        verifiable_results=["留存可重复运行的测试报告"],
        retrospective="需要补充更多边界工况",
        source_references=[source_reference],
        supersedes_evidence_id=supersedes_evidence_id,
        claims=[
            {
                "claim_type": "responsibility",
                "statement": statement,
                "skills": ["Python", "控制算法"],
                "tags": ["项目"],
                "metrics": ["测试报告可复现"],
                "source_reference": source_reference,
                "use_scopes": use_scopes or ["analysis"],
            }
        ],
    )


def test_schema_v15_migration_preserves_v7_and_creates_backup(tmp_path) -> None:
    database_path = tmp_path / "career.sqlite3"
    CareerRepository(database_path)
    with sqlite3.connect(database_path) as connection:
        rollback_candidate_platform_capability_schema_v21(
            connection,
            allow_data_loss=True,
            authorization_phrase=(
                "ROLLBACK_CANDIDATE_PLATFORM_CAPABILITY_V21_TO_V20"
            ),
        )
        connection.executescript(
            """
            DROP TABLE candidate_claims;
            DROP TABLE candidate_evidence_records;
            DELETE FROM schema_migrations WHERE version = 8;
            INSERT OR REPLACE INTO schema_migrations(version, migration_name, applied_at)
            VALUES (7, 'stable_company_identity_isolation', '2026-07-13T00:00:00+00:00');
            PRAGMA user_version = 7;
            """
        )

    migrated = CareerRepository(database_path)

    assert CAREER_SCHEMA_VERSION >= 18
    assert migrated.integrity_report()["schemaVersion"] == CAREER_SCHEMA_VERSION
    assert migrated.integrity_report()["tableCounts"]["candidate_evidence_records"] == 0
    with sqlite3.connect(database_path) as connection:
        migrations = dict(
            connection.execute(
                "SELECT version, migration_name FROM schema_migrations ORDER BY version"
            ).fetchall()
        )
    assert migrations[7] == "stable_company_identity_isolation"
    assert migrations[8] == "candidate_evidence_center"
    assert migrations[9] == "immutable_discovery_cycle_plan_and_leases"
    assert migrations[10] == "resume_interview_and_offer_workspaces"
    assert migrations[11] == "source_documents_and_learning_plans"
    assert migrations[12] == "versioned_candidate_preferences"
    assert migrations[13] == "candidate_location_and_commute_preferences"
    assert migrations[14] == "company_research_v2_and_company_360"
    assert migrations[15] == "source_document_lifecycle_and_retention"
    assert migrations[16] == "source_document_multimodal_ingestion_and_review"
    assert migrations[17] == "candidate_contribution_hypotheses_and_learning_tasks"
    assert migrations[18] == (
        "resume_presentations_artifacts_lineage_and_ai_proposal_ledger"
    )
    assert migrations[19] == "candidate_communication_center_v19"
    assert migrations[20] == (
        "candidate_interview_calendar_budget_and_adaptive_learning_schedule"
    )
    assert migrations[21] == (
        "candidate_platform_connector_capability_truth_and_zhilian_preview"
    )
    assert list(
        (tmp_path / "backups").glob(
            f"career_before_v{CAREER_SCHEMA_VERSION}_*.sqlite3"
        )
    )


def test_non_user_cannot_confirm_candidate_evidence(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    service = CandidateEvidenceService(repository)
    draft = service.create_draft(
        evidence_type="project",
        title="待核验项目",
        objective="验证候选人证据确认权限",
        claims=[
            {
                "claim_type": "experience",
                "statement": "完成了一个可运行原型",
                "use_scopes": ["analysis"],
            }
        ],
    )

    with pytest.raises(PermissionError, match="只有用户"):
        service.confirm(
            draft["record"]["evidence_id"],
            expected_version=1,
            actor="codex",
        )


def test_draft_and_imported_content_never_enter_confirmed_snapshot_automatically(
    tmp_path,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    service = CandidateEvidenceService(repository)
    draft = _create_project_draft(service)

    before = service.confirmed_snapshot()
    confirmed = service.confirm(
        draft["record"]["evidence_id"],
        expected_version=draft["record"]["version"],
    )
    after = service.confirmed_snapshot()

    assert before["evidenceCount"] == 0
    assert before["claimCount"] == 0
    assert len(before["fingerprint"]) == 64
    assert confirmed["record"]["status"] == "user_confirmed"
    assert confirmed["claims"][0]["status"] == "user_confirmed"
    assert after["evidenceCount"] == 1
    assert after["claimCount"] == 1
    assert "负责控制算法设计与测试" in after["summaryMarkdown"]


def test_external_use_scope_is_explicit_and_source_reference_stays_internal(
    tmp_path,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    service = CandidateEvidenceService(repository)
    draft = _create_project_draft(service, use_scopes=["resume"])
    service.confirm(
        draft["record"]["evidence_id"],
        expected_version=1,
    )

    analysis = service.confirmed_snapshot(purpose="analysis")
    resume = service.confirmed_snapshot(purpose="resume")
    recruiter = service.confirmed_snapshot(purpose="recruiter_chat")

    assert analysis["claimCount"] == 1
    assert analysis["claims"][0]["sourceRef"] == "local:project/readme.md"
    assert resume["claimCount"] == 1
    assert resume["claims"][0]["sourceRef"] == ""
    assert "local:project/readme.md" not in resume["summaryMarkdown"]
    assert recruiter["claimCount"] == 0
    assert recruiter["summaryMarkdown"] == ""


def test_claims_cannot_cross_evidence_records_and_rejection_is_isolated(
    tmp_path,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    service = CandidateEvidenceService(repository)
    first = _create_project_draft(service, title="项目A", statement="完成项目A")
    second = _create_project_draft(service, title="项目B", statement="完成项目B")
    first_confirmed = service.confirm(first["record"]["evidence_id"], expected_version=1)
    service.confirm(second["record"]["evidence_id"], expected_version=1)

    mismatched = CandidateClaim(
        claim_id="wrong_claim",
        evidence_id=first["record"]["evidence_id"],
        claim_type="experience",
        statement="错误跨记录声明",
    )
    record = CandidateEvidenceRecord(
        evidence_id="third_evidence",
        evidence_type="project",
        title="项目C",
        objective="测试跨记录隔离",
    )
    with pytest.raises(ValueError, match="不一致"):
        repository.create_candidate_evidence_draft(record, [mismatched])

    service.reject(
        first["record"]["evidence_id"],
        expected_version=first_confirmed["record"]["version"],
        reason="用户确认该项目描述不准确",
    )
    snapshot = service.confirmed_snapshot()

    assert snapshot["evidenceCount"] == 1
    assert snapshot["claims"][0]["statement"] == "完成项目B"


def test_semantic_revision_changes_fingerprint_but_timestamp_noise_does_not(
    tmp_path,
) -> None:
    database_path = tmp_path / "career.sqlite3"
    repository = CareerRepository(database_path)
    service = CandidateEvidenceService(repository)
    draft = _create_project_draft(service)
    confirmed = service.confirm(draft["record"]["evidence_id"], expected_version=1)
    first_fingerprint = repository.confirmed_candidate_evidence_fingerprint()

    with sqlite3.connect(database_path) as connection:
        record_payload = json.loads(
            connection.execute(
                "SELECT payload_json FROM candidate_evidence_records WHERE evidence_id = ?",
                (draft["record"]["evidence_id"],),
            ).fetchone()[0]
        )
        record_payload["updated_at"] = "2099-01-01T00:00:00+00:00"
        connection.execute(
            """
            UPDATE candidate_evidence_records
            SET payload_json = ?, updated_at = ? WHERE evidence_id = ?
            """,
            (
                json.dumps(record_payload, ensure_ascii=False),
                record_payload["updated_at"],
                draft["record"]["evidence_id"],
            ),
        )
    assert repository.confirmed_candidate_evidence_fingerprint() == first_fingerprint

    revised = service.update(
        draft["record"]["evidence_id"],
        expected_version=confirmed["record"]["version"],
        claims=[
            {
                "claim_id": confirmed["claims"][0]["claim_id"],
                "claim_type": "responsibility",
                "statement": "独立完成控制算法设计、测试和复盘",
                "skills": ["Python", "控制算法"],
            }
        ],
    )
    assert repository.confirmed_candidate_evidence_fingerprint() != first_fingerprint
    service.confirm(
        revised["record"]["evidence_id"],
        expected_version=revised["record"]["version"],
    )
    assert repository.confirmed_candidate_evidence_fingerprint() != first_fingerprint


def test_reject_delete_and_confirmed_supersession_invalidate_active_references(
    tmp_path,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    service = CandidateEvidenceService(repository)
    old = _create_project_draft(service, title="旧项目描述", statement="旧声明")
    old_confirmed = service.confirm(old["record"]["evidence_id"], expected_version=1)
    old_fingerprint = repository.confirmed_candidate_evidence_fingerprint()
    replacement = _create_project_draft(
        service,
        title="新项目描述",
        statement="新声明",
        supersedes_evidence_id=old["record"]["evidence_id"],
    )
    replacement_confirmed = service.confirm(
        replacement["record"]["evidence_id"],
        expected_version=1,
    )

    active = service.confirmed_snapshot()
    assert active["evidenceCount"] == 1
    assert active["claims"][0]["statement"] == "新声明"
    assert active["fingerprint"] != old_fingerprint

    assert service.delete(
        replacement["record"]["evidence_id"],
        expected_version=replacement_confirmed["record"]["version"],
    ) is True
    restored = service.confirmed_snapshot()
    assert restored["claims"][0]["statement"] == "旧声明"
    assert restored["fingerprint"] == old_fingerprint

    service.reject(
        old["record"]["evidence_id"],
        expected_version=old_confirmed["record"]["version"],
        reason="用户撤回旧声明",
    )
    assert service.confirmed_snapshot()["evidenceCount"] == 0


def test_profile_migration_is_unsaved_until_explicit_import_and_remains_draft(
    tmp_path,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.save_profile(
        CandidateProfile(
            education="本科",
            major="自动化",
            skills=["Python", "MATLAB"],
            projects="完成机器人控制与视觉项目",
            certificates="英语四级",
            links="https://example.com/project",
        )
    )
    service = CandidateEvidenceService(repository)

    suggestions = service.suggest_from_profile()
    assert suggestions
    assert service.list() == []
    assert all(item["record"]["status"] == "draft" for item in suggestions)
    assert all(
        claim["use_scopes"] == ["analysis"]
        for item in suggestions
        for claim in item["claims"]
    )

    imported = service.import_profile_drafts()
    assert len(service.list()) == len(imported)
    assert service.confirmed_snapshot()["claimCount"] == 0


def test_empty_confirmed_evidence_is_backward_compatible_and_deterministic(
    tmp_path,
) -> None:
    first = CareerRepository(tmp_path / "first.sqlite3")
    second = CareerRepository(tmp_path / "second.sqlite3")

    first_snapshot = CandidateEvidenceService(first).confirmed_snapshot()
    second_snapshot = CandidateEvidenceService(second).confirmed_snapshot()

    assert first_snapshot["summaryMarkdown"] == ""
    assert first_snapshot["claims"] == []
    assert first_snapshot["fingerprint"] == second_snapshot["fingerprint"]
    assert len(first_snapshot["fingerprint"]) == 64
