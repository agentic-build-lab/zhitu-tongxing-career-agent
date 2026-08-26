from __future__ import annotations

import json
import sqlite3
from threading import Event, Thread

import pytest

from desktop_reply_agent.candidate_platform_capability_schema import (
    rollback_candidate_platform_capability_schema_v21,
)

from desktop_reply_agent.candidate_preference_service import (
    CandidatePreferenceConflictError,
    CandidatePreferenceService,
)
from desktop_reply_agent.career_models import (
    ApplicationStatus,
    CandidateProfile,
    JobOpportunity,
    candidate_preferences_fingerprint,
    candidate_profile_fingerprint,
)
from desktop_reply_agent.career_store import CareerRepository
from desktop_reply_agent.opportunity_assessment_refresh import (
    OpportunityAssessmentRefreshService,
)


def _repository(tmp_path) -> CareerRepository:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.save_profile(
        CandidateProfile(
            display_name="Alice",
            education="本科",
            skills=["Python"],
            projects="Grounded Agent",
            target_roles=["AI Engineer"],
            preferred_cities=["北京"],
            salary_min_k=10,
            salary_max_k=30,
            salary_target_min_k=15,
            salary_target_max_k=25,
            personal_constraints="只接受全职",
        )
    )
    return repository


def test_schema_v12_migrates_embedded_preferences_out_of_fact_payload(
    tmp_path,
) -> None:
    database_path = tmp_path / "career.sqlite3"
    repository = _repository(tmp_path)
    legacy_profile = repository.load_profile()
    legacy_profile.target_roles = ["Legacy AI Role"]
    legacy_profile.preferred_cities = ["上海"]
    with sqlite3.connect(database_path) as connection:
        rollback_candidate_platform_capability_schema_v21(
            connection,
            allow_data_loss=True,
            authorization_phrase=(
                "ROLLBACK_CANDIDATE_PLATFORM_CAPABILITY_V21_TO_V20"
            ),
        )
        connection.execute("DELETE FROM candidate_preference_audit_events")
        connection.execute("DELETE FROM candidate_preference_history")
        connection.execute("DELETE FROM candidate_preferences")
        connection.execute(
            "UPDATE candidate_profiles SET payload_json = ? WHERE profile_id = 'primary'",
            (json.dumps(legacy_profile.to_dict(), ensure_ascii=False),),
        )
        connection.execute("PRAGMA user_version = 11")

    migrated = CareerRepository(database_path)
    projected = migrated.load_profile()
    preferences = migrated.load_candidate_preferences()
    with sqlite3.connect(database_path) as connection:
        stored_payload = json.loads(
            connection.execute(
                "SELECT payload_json FROM candidate_profiles WHERE profile_id = 'primary'"
            ).fetchone()[0]
        )

    assert projected.target_roles == ["Legacy AI Role"]
    assert projected.preferred_cities == ["上海"]
    assert preferences.version == 1
    assert preferences.target_roles == ["Legacy AI Role"]
    assert "target_roles" not in stored_payload
    assert "preferred_cities" not in stored_payload
    assert stored_payload["skills"] == ["Python"]
    assert stored_payload["education"] == "本科"
    assert stored_payload["projects"] == "Grounded Agent"


def test_patch_apply_conflict_history_and_undo_preserve_fact_fingerprint(
    tmp_path,
) -> None:
    repository = _repository(tmp_path)
    repository.upsert_opportunity(
        JobOpportunity(
            opportunity_id="job_active",
            company_name="甲公司",
            job_title="AI Engineer",
            status=ApplicationStatus.DISCOVERED,
            source_url="https://example.com/jobs/active",
            jd_text="需要 Python、Agent 工程和测试能力。" * 8,
        )
    )
    repository.upsert_opportunity(
        JobOpportunity(
            opportunity_id="job_archived",
            company_name="乙公司",
            job_title="ML Engineer",
            status=ApplicationStatus.ARCHIVED,
        )
    )
    service = CandidatePreferenceService(repository)
    initial = service.snapshot()
    initial_fact_fingerprint = initial["factFingerprint"]

    first = service.create_draft(
        expected_preference_fingerprint=initial["preferenceFingerprint"],
        patch={"targetRoles": ["Agent Engineer"], "salaryFloorK": 12},
        actor="user",
        source="dashboard",
    )
    stale = service.create_draft(
        expected_preference_fingerprint=initial["preferenceFingerprint"],
        patch={"preferredCities": ["上海"]},
        actor="other_ai",
        source="ai_assistant",
    )

    assert first["diff"] == [
        {
            "field": "targetRoles",
            "before": ["AI Engineer"],
            "after": ["Agent Engineer"],
        },
        {"field": "salaryFloorK", "before": 10, "after": 12},
    ]
    assert first["impact"] == {
        "affectedJobCount": 1,
        "reassessmentScope": "current_opportunities",
        "opportunityIds": ["job_active"],
    }

    applied = service.apply_draft(
        first["draftId"],
        expected_preference_fingerprint=initial["preferenceFingerprint"],
        actor="user",
        source="dashboard",
        confirmed=True,
        authorization_note="用户点击应用",
    )
    current = applied["preferences"]
    assert applied["applied"] is True
    assert current["version"] == 2
    assert current["preferences"]["targetRoles"] == ["Agent Engineer"]
    assert current["factFingerprint"] == initial_fact_fingerprint
    assert candidate_profile_fingerprint(repository.load_profile()) == (
        initial_fact_fingerprint
    )
    assert current["history"][0]["actor"] == "user"
    assert current["history"][0]["source"] == "dashboard"

    with pytest.raises(CandidatePreferenceConflictError):
        service.apply_draft(
            stale["draftId"],
            expected_preference_fingerprint=initial["preferenceFingerprint"],
            actor="user",
            source="dashboard",
            confirmed=True,
        )

    undone = service.undo_previous(
        expected_preference_fingerprint=current["preferenceFingerprint"],
        actor="user",
        source="history_undo",
        confirmed=True,
        authorization_note="用户一键撤销",
    )
    assert undone["preferences"]["version"] == 3
    assert undone["preferences"]["preferences"]["targetRoles"] == [
        "AI Engineer"
    ]
    assert undone["preferences"]["preferences"]["salaryFloorK"] == 10
    assert undone["preferences"]["factFingerprint"] == initial_fact_fingerprint
    assert undone["preferences"]["history"][0]["action"] == "undo"


def test_patch_whitelist_rejects_fact_fields_and_invalid_sources(tmp_path) -> None:
    repository = _repository(tmp_path)
    service = CandidatePreferenceService(repository)
    fingerprint = candidate_preferences_fingerprint(
        repository.load_candidate_preferences()
    )

    with pytest.raises(ValueError, match="非白名单字段"):
        service.create_draft(
            expected_preference_fingerprint=fingerprint,
            patch={"skills": ["Fabricated"]},
            actor="other_ai",
            source="ai_assistant",
        )
    with pytest.raises(ValueError, match="来源"):
        service.create_draft(
            expected_preference_fingerprint=fingerprint,
            patch={"targetRoles": ["AI"]},
            actor="other_ai",
            source="spoofed_transport",
        )


def test_named_preference_presets_can_be_reused_renamed_updated_and_deleted(
    tmp_path,
) -> None:
    repository = _repository(tmp_path)
    service = CandidatePreferenceService(repository)
    current = service.snapshot()["preferences"]

    created = service.create_preset(
        name="北京通勤优先",
        preferences=current,
    )
    assert created["name"] == "北京通勤优先"
    assert created["version"] == 1
    assert service.snapshot()["presets"][0]["presetId"] == created["presetId"]

    renamed = service.update_preset(
        created["presetId"],
        expected_version=created["version"],
        name="北京稳健方案",
    )
    assert renamed["name"] == "北京稳健方案"
    assert renamed["version"] == 2

    adjusted = {**current, "salaryTargetMinK": 20, "salaryTargetMaxK": 30}
    updated = service.update_preset(
        created["presetId"],
        expected_version=renamed["version"],
        preferences=adjusted,
    )
    assert updated["preferences"]["salaryTargetMinK"] == 20
    assert updated["preferences"]["salaryTargetMaxK"] == 30
    assert updated["version"] == 3

    with pytest.raises(KeyError, match="不存在"):
        service.delete_preset(
            created["presetId"],
            expected_version=updated["version"],
            profile_id="another-profile",
        )

    deleted = service.delete_preset(
        created["presetId"],
        expected_version=updated["version"],
    )
    assert deleted == {"deleted": True, "presetId": created["presetId"]}
    assert service.snapshot()["presets"] == []


def test_apply_commit_is_explicit_when_reassessment_raises(
    tmp_path,
    monkeypatch,
) -> None:
    repository = _repository(tmp_path)
    service = CandidatePreferenceService(repository)
    initial = service.snapshot()
    draft = service.create_draft(
        expected_preference_fingerprint=initial["preferenceFingerprint"],
        patch={"preferredCities": ["上海"]},
        actor="user",
        source="strategy",
    )

    def fail_refresh(_self):
        raise RuntimeError("private path and secret must not escape")

    monkeypatch.setattr(
        OpportunityAssessmentRefreshService,
        "refresh_current",
        fail_refresh,
    )
    result = service.apply_draft(
        draft["draftId"],
        expected_preference_fingerprint=initial["preferenceFingerprint"],
        actor="user",
        source="strategy",
        confirmed=True,
    )

    assert result["applied"] is True
    assert result["preferences"]["preferences"]["preferredCities"] == ["上海"]
    assert result["reassessmentPending"] is True
    assert result["errorPresent"] is True
    assert result["assessmentRefresh"]["errors"] == [
        {"opportunityId": "", "error": "reassessment_failed"}
    ]
    serialized = json.dumps(result, ensure_ascii=False)
    assert "private path" not in serialized
    assert repository.list_candidate_preference_audit_events()[0][
        "eventType"
    ] == "preference_reassessment_pending"


def test_concurrent_fact_update_does_not_make_applied_preference_ambiguous(
    tmp_path,
    monkeypatch,
) -> None:
    repository = _repository(tmp_path)
    service = CandidatePreferenceService(repository)
    initial = service.snapshot()
    draft = service.create_draft(
        expected_preference_fingerprint=initial["preferenceFingerprint"],
        patch={"targetRoles": ["Concurrent Agent Engineer"]},
        actor="user",
        source="dashboard",
    )
    fact_edit = repository.load_profile()
    fact_edit.skills.append("RAG")
    entered_preference_write = Event()
    release_preference_write = Event()
    original_write = CareerRepository._write_preferences_to_connection.__func__

    def paused_write(cls, connection, preferences, **kwargs):
        entered_preference_write.set()
        assert release_preference_write.wait(timeout=5)
        return original_write(cls, connection, preferences, **kwargs)

    monkeypatch.setattr(
        CareerRepository,
        "_write_preferences_to_connection",
        classmethod(paused_write),
    )
    apply_result: list[dict] = []
    errors: list[BaseException] = []

    def apply_preferences() -> None:
        try:
            apply_result.append(
                service.apply_draft(
                    draft["draftId"],
                    expected_preference_fingerprint=(
                        initial["preferenceFingerprint"]
                    ),
                    actor="user",
                    source="dashboard",
                    confirmed=True,
                )
            )
        except BaseException as exc:  # test captures thread failures
            errors.append(exc)

    def save_facts() -> None:
        try:
            repository.save_profile_facts(fact_edit)
        except BaseException as exc:  # test captures thread failures
            errors.append(exc)

    apply_thread = Thread(target=apply_preferences)
    fact_thread = Thread(target=save_facts)
    apply_thread.start()
    assert entered_preference_write.wait(timeout=5)
    fact_thread.start()
    release_preference_write.set()
    apply_thread.join(timeout=10)
    fact_thread.join(timeout=10)

    assert not errors
    assert apply_result[0]["applied"] is True
    current = repository.load_profile()
    assert current.target_roles == ["Concurrent Agent Engineer"]
    assert current.skills == ["Python", "RAG"]
