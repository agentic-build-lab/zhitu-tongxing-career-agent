from __future__ import annotations

from copy import deepcopy
import json

import pytest

from desktop_reply_agent.career_agent_gateway import CareerAgentGateway
from desktop_reply_agent.career_models import CandidateProfile
from desktop_reply_agent.career_store import CareerRepository
from desktop_reply_agent.resume_studio import ResumeStudioService


def test_public_job_import_preserves_recruiter_activity_metadata(tmp_path) -> None:
    database_path = tmp_path / "career.sqlite3"
    gateway = CareerAgentGateway(database_path)
    observed_at = "2026-07-31T02:00:00+00:00"

    result = gateway.import_public_job(
        company_name="Example Energy AI",
        job_title="Agent Application Engineer",
        city="Beijing",
        salary_text="15-25K",
        employment_type="full_time",
        source="public_job_page",
        source_url="https://careers.example.test/jobs/agent-engineer",
        source_title="Example Energy AI Agent Engineer",
        jd_text=(
            "Build production AI agent workflows for energy operations using "
            "Python, retrieval augmented generation, tool calling, evaluation, "
            "audit logs, timeout fallback, human review, and reliable APIs."
        ),
        captured_at=observed_at,
        external_id="agent-engineer",
        recruiter_name="Recruiter Li",
        recruiter_activity_text="今日活跃",
        recruiter_activity_observed_at=observed_at,
        recruiter_activity_source="public_job_page",
    )

    opportunity = gateway.repository.get_opportunity(result["opportunityId"])
    assert opportunity is not None
    assert opportunity.recruiter_name == "Recruiter Li"
    assert opportunity.recruiter_activity_text == "今日活跃"
    assert opportunity.recruiter_activity_observed_at == observed_at
    assert opportunity.recruiter_activity_source == "public_job_page"


def test_codex_resume_projection_hides_private_blocks_and_preserves_them_on_save(
    tmp_path,
) -> None:
    database_path = tmp_path / "career.sqlite3"
    repository = CareerRepository(database_path)
    repository.save_profile(
        CandidateProfile(
            display_name="本地候选人姓名",
            education="本科",
            major="自动化",
            email="demo@example.com",
            phone="13900001111",
            current_city="济南",
            github="https://github.example.test/private",
        )
    )
    gateway = CareerAgentGateway(database_path)

    created = gateway.resume_create_master()
    serialized = json.dumps(created, ensure_ascii=False)

    for value in (
        "本地候选人姓名",
        "demo@example.com",
        "13900001111",
        "https://github.example.test/private",
        "local_contact:",
        "profile:display_name",
    ):
        assert value not in serialized
    assert created["revision"]["protectedLocalBlockCount"] == 2

    safe_content = deepcopy(created["revision"]["content"])
    safe_content["blocks"][0]["text"] += "（由Codex提出措辞调整）"
    saved = gateway.resume_save_codex_revision(
        resume_id=created["revision"]["resumeId"],
        expected_head_revision_id=created["revision"]["revisionId"],
        content=safe_content,
    )

    full_revision = ResumeStudioService(gateway.repository).repository.get_revision(
        saved["revision"]["revisionId"]
    )
    assert full_revision is not None
    full_text = "\n".join(block.text for block in full_revision.content.blocks)
    assert "本地候选人姓名" in full_text
    assert "demo@example.com" in full_text
    assert saved["revision"]["status"] == "fact_review_required"


def test_codex_resume_write_rejects_private_fact_references(tmp_path) -> None:
    database_path = tmp_path / "career.sqlite3"
    repository = CareerRepository(database_path)
    repository.save_profile(CandidateProfile(education="本科", email="private@test"))
    gateway = CareerAgentGateway(database_path)
    created = gateway.resume_create_master()
    content = deepcopy(created["revision"]["content"])
    content["blocks"].append(
        {
            "blockId": "codex_contact",
            "sectionKind": "identity",
            "title": "联系方式",
            "text": "private@test",
            "factRefs": ["local_contact:email"],
            "factState": "canonical",
            "visible": True,
        }
    )

    with pytest.raises(ValueError, match="身份与联系方式"):
        gateway.resume_save_codex_revision(
            resume_id=created["revision"]["resumeId"],
            expected_head_revision_id=created["revision"]["revisionId"],
            content=content,
        )
