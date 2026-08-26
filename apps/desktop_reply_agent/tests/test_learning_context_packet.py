from __future__ import annotations

import json

from desktop_reply_agent.career_models import CandidateProfile, JobOpportunity, JobRequirement
from desktop_reply_agent.career_store import CareerRepository
from desktop_reply_agent.learning_context_packet import LearningContextPacketBuilder
from desktop_reply_agent.learning_plan import LearningPlanService


def _plan(tmp_path):  # type: ignore[no-untyped-def]
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.save_profile(
        CandidateProfile(
            profile_id="primary",
            education="本科",
            skills=["Python"],
            projects="PRIVATE_PROJECT_SOURCE",
            preferred_employment_types=["全职"],
        )
    )
    repository.upsert_opportunity(
        JobOpportunity(
            opportunity_id="job_packet",
            company_name="上下文科技",
            job_title="Agent工程师",
            employment_type="全职",
            jd_text="RAW_JD_SECRET 要求Docker和RAG。",
            role_responsibilities="构建Agent。",
        )
    )
    repository.replace_job_requirements(
        "job_packet",
        [
            JobRequirement(
                requirement_id="requirement_docker",
                opportunity_id="job_packet",
                category="skill",
                canonical_name="Docker",
                requirement_text="RAW_REQUIREMENT_SECRET 要求Docker",
                importance="required",
                learnability="quick",
            ),
            JobRequirement(
                requirement_id="requirement_rag",
                opportunity_id="job_packet",
                category="skill",
                canonical_name="RAG",
                requirement_text="要求RAG",
                importance="preferred",
                learnability="quick",
            ),
        ],
    )
    snapshot = LearningPlanService(repository).create_plan(
        opportunity_id="job_packet",
        weekly_minutes=1000,
        duration_days=14,
    )
    return repository, snapshot


def test_compact_brief_omits_raw_sources_and_supports_not_modified(tmp_path) -> None:
    repository, snapshot = _plan(tmp_path)
    builder = LearningContextPacketBuilder(repository)

    brief = builder.build_brief(snapshot["plan"]["plan_id"])
    encoded = json.dumps(brief, ensure_ascii=False)

    assert brief["notModified"] is False
    assert len(brief["topGaps"]) <= 8
    assert len(brief["activeTasks"]) <= 12
    assert "RAW_JD_SECRET" not in encoded
    assert "RAW_REQUIREMENT_SECRET" not in encoded
    assert "PRIVATE_PROJECT_SOURCE" not in encoded
    assert brief["safeProjection"] == {
        "rawJobDescriptionIncluded": False,
        "fullInterviewAnswersIncluded": False,
        "hiddenRubricIncluded": False,
        "privateCandidateSourcesIncluded": False,
        "liveExternalWritesEnabled": False,
    }

    unchanged = builder.build_brief(
        snapshot["plan"]["plan_id"],
        known_fingerprint=brief["fingerprint"],
    )
    assert unchanged["notModified"] is True
    assert unchanged["changedSections"] == []
    assert "topGaps" not in unchanged
    assert set(unchanged) == {
        "contractVersion",
        "planId",
        "fingerprint",
        "sectionFingerprints",
        "notModified",
        "changedSections",
    }


def test_section_fingerprints_change_incrementally_and_detail_is_scoped(
    tmp_path,
) -> None:  # type: ignore[no-untyped-def]
    repository, snapshot = _plan(tmp_path)
    service = LearningPlanService(repository)
    builder = LearningContextPacketBuilder(repository)
    first = builder.build_brief(snapshot["plan"]["plan_id"])
    gap = snapshot["gaps"][0]

    updated = service.submit_codex_task_proposal(
        plan_id=snapshot["plan"]["plan_id"],
        gap_id=gap["gap_id"],
        task_type="review",
        title="Codex按需复盘",
        objective="只读取当前缺口后生成草稿。",
        steps=["查看缺口详情", "整理复盘清单"],
        success_criteria=["用户确认清单"],
        estimated_minutes=30,
        expected_plan_revision=snapshot["plan"]["revision"],
    )
    second = builder.build_brief(
        snapshot["plan"]["plan_id"],
        known_fingerprint=first["fingerprint"],
        known_section_fingerprints=first["sectionFingerprints"],
    )

    assert second["notModified"] is False
    assert set(second["changedSections"]) == {"plan", "tasks"}
    assert second["sectionFingerprints"]["gaps"] == first["sectionFingerprints"]["gaps"]
    codex_task = next(item for item in updated["tasks"] if item["created_by"] == "codex")
    detail = builder.get_detail(
        plan_id=snapshot["plan"]["plan_id"],
        kind="task",
        entity_id=codex_task["task_id"],
    )
    assert detail["entity"]["created_by"] == "codex"
    assert detail["rawSourceTextIncluded"] is False

    other_repository, other_snapshot = _plan(tmp_path / "other")
    other_gap = other_snapshot["gaps"][0]
    del other_repository
    try:
        builder.get_detail(
            plan_id=snapshot["plan"]["plan_id"],
            kind="gap",
            entity_id=other_gap["gap_id"],
        )
    except ValueError as exc:
        assert "不属于当前计划" in str(exc)
    else:
        raise AssertionError("跨计划详情读取必须被拒绝")
