from __future__ import annotations

import asyncio
import json
from pathlib import Path
import tomllib
from uuid import uuid4

import pytest

from career_agent_mcp import create_mcp_server
from desktop_reply_agent.candidate_evidence import CandidateEvidenceService
from desktop_reply_agent.career_analysis import analyze_opportunity
from desktop_reply_agent.career_models import (
    ApplicationStatus,
    CandidateProfile,
    JobOpportunity,
)
from desktop_reply_agent.career_store import CareerRepository
from desktop_reply_agent.company_research import CompanyResearchService
from desktop_reply_agent.job_requirement_ledger import (
    JobRequirementLedgerService,
)
from desktop_reply_agent.offer_decision import OfferDecisionRepository
from desktop_reply_agent.offer_models import (
    OfferClaimType,
    OfferDecisionPreferences,
    OfferResolutionStatus,
    OfferReviewStatus,
    OfferSourceType,
    OfferTermClaim,
    OfferTermResolution,
)
from desktop_reply_agent.source_document_ingestion import (
    SourceDocumentIngestionService,
)
from desktop_reply_agent.source_document_repository import SourceDocumentRepository


EXPECTED_TOOLS = {
    "career_get_status",
    "career_set_automation_master_switch",
    "career_get_database_health",
    "career_create_database_backup",
    "candidate_get_profile",
    "candidate_propose_preferences",
    "candidate_apply_preference_draft",
    "candidate_get_strategy",
    "source_documents_list",
    "source_documents_get_context",
    "candidate_evidence_submit_document_proposal",
    "learning_list_plans",
    "learning_get_brief",
    "learning_get_detail",
    "learning_create_plan_draft",
    "learning_submit_task_proposal",
    "jobs_list",
    "jobs_query",
    "jobs_list_filter_presets",
    "jobs_get_filter_preset",
    "jobs_get",
    "jobs_get_decision_dossier",
    "jobs_record_details",
    "jobs_archive_batch",
    "jobs_import_public_listing",
    "company_get_research_plan",
    "company_list_evidence",
    "company_get_candidate_brief",
    "requirements_list",
    "requirements_get_intelligence_v2",
    "requirements_get_market_intelligence_v2",
    "requirements_get_learning_gaps",
    "applications_get_readiness",
    "applications_list_drafts",
    "applications_get_draft",
    "work_list",
    "work_get",
    "artifacts_list",
    "work_enqueue",
    "work_claim_next",
    "work_renew_claim",
    "work_submit_artifact",
    "work_complete",
    "work_fail",
    "work_cancel",
    "company_record_evidence",
    "requirements_sync",
    "requirements_record_hr_message",
    "applications_create_draft",
    "workflow_get_plan",
    "workflow_seed_next",
    "workflow_get_portfolio_plan",
    "workflow_seed_portfolio_next",
    "resume_studio_list_documents",
    "resume_studio_list_revisions",
    "resume_studio_get_revision",
    "resume_studio_create_master",
    "resume_studio_create_job_variant",
    "resume_studio_save_revision",
    "resume_studio_diff",
    "interview_lab_list_sessions",
    "interview_lab_get_session",
    "interview_lab_get_context",
    "interview_lab_create_session",
    "interview_lab_submit_question_set",
    "interview_lab_submit_ai_answer",
    "interview_lab_submit_evaluation",
    "interview_lab_submit_report",
    "offer_desk_list_packages",
    "offer_desk_get_package",
    "offer_desk_get_version",
    "offer_desk_create_draft",
    "offer_desk_add_sourced_claim",
    "offer_desk_submit_document_proposal",
    "offer_desk_calculate",
    "offer_desk_compare",
}


def _server(tmp_path):
    database_path = tmp_path / "career.sqlite3"
    repository = CareerRepository(database_path)
    profile = CandidateProfile(
        display_name="不应默认披露的姓名",
        education="全日制本科",
        major="自动化",
        target_roles=["AI Agent应用开发工程师"],
        preferred_cities=["北京"],
        skills=["Python", "AI Agent", "FastAPI"],
        projects="AI Career Agent：实现任务队列、工具调用、权限、审计和浏览器岗位采集。",
        career_goal="从事AI Agent应用与自动化工作流工程。",
        personal_constraints="只接受全职岗位。",
    )
    repository.save_profile(profile)
    opportunity = JobOpportunity(
        opportunity_id="job_mcp_agent",
        company_name="示例Agent科技",
        job_title="AI Agent应用工程师",
        city="北京",
        salary_text="15-25K",
        employment_type="全职",
        source_url="https://example.com/jobs/agent",
        jd_text=(
            "负责企业AI Agent与自动化工作流开发，使用Python和FastAPI建设工具接口，"
            "实现RAG知识库、模型工具调用、任务状态管理、质量评测与Docker部署。"
            "要求具备良好的工程意识、测试习惯和跨团队沟通能力，有完整项目经验优先。"
        ),
    )
    repository.upsert_opportunity(opportunity)
    repository.save_assessment(
        analyze_opportunity(
            profile,
            opportunity,
            repository.load_scoring_settings(),
        )
    )
    research = CompanyResearchService(repository)
    for category in ("company_stage", "industry_outlook", "risk"):
        research.record(
            opportunity_id=opportunity.opportunity_id,
            category=category,
            source_url=f"https://example.com/research/{category}",
            source_title=f"verified {category} fixture",
            summary=f"Verified fixture evidence for {category}.",
            confidence=80,
            claim_type="verified_fact",
            source_type="news_media",
            source_tier="secondary",
        )
    return create_mcp_server(database_path), repository


async def _call(server, name: str, arguments: dict | None = None):
    _, structured = await server.call_tool(name, arguments or {})
    if isinstance(structured, dict) and set(structured) == {"result"}:
        return structured["result"]
    return structured


def test_tool_catalog_has_explicit_safe_boundary(tmp_path) -> None:
    server, _ = _server(tmp_path)

    tools = asyncio.run(server.list_tools())
    by_name = {tool.name: tool for tool in tools}

    assert set(by_name) == EXPECTED_TOOLS
    assert by_name["jobs_get"].annotations.readOnlyHint is True
    assert by_name["candidate_propose_preferences"].annotations.readOnlyHint is False
    assert (
        by_name["career_set_automation_master_switch"].annotations.destructiveHint
        is True
    )
    assert (
        by_name["career_set_automation_master_switch"].annotations.openWorldHint
        is True
    )
    assert (
        by_name["candidate_apply_preference_draft"].annotations.readOnlyHint
        is False
    )
    assert "actor" not in by_name["candidate_propose_preferences"].inputSchema[
        "properties"
    ]
    assert "source" not in by_name["candidate_propose_preferences"].inputSchema[
        "properties"
    ]
    assert "actor" not in by_name["candidate_apply_preference_draft"].inputSchema[
        "properties"
    ]
    assert "source" not in by_name[
        "candidate_apply_preference_draft"
    ].inputSchema["properties"]
    assert "confirmed" not in by_name[
        "candidate_apply_preference_draft"
    ].inputSchema["properties"]
    assert by_name["jobs_get_decision_dossier"].annotations.readOnlyHint is True
    assert by_name["jobs_query"].annotations.readOnlyHint is True
    assert by_name["jobs_list_filter_presets"].annotations.readOnlyHint is True
    assert by_name["jobs_get_filter_preset"].annotations.readOnlyHint is True
    assert by_name["jobs_record_details"].annotations.readOnlyHint is False
    assert by_name["jobs_archive_batch"].annotations.readOnlyHint is False
    assert by_name["jobs_import_public_listing"].annotations.readOnlyHint is False
    assert "company_name" not in by_name["jobs_record_details"].inputSchema["properties"]
    assert "job_title" not in by_name["jobs_record_details"].inputSchema["properties"]
    assert by_name["work_enqueue"].annotations.readOnlyHint is False
    assert by_name["workflow_get_portfolio_plan"].annotations.readOnlyHint is True
    assert by_name["workflow_seed_portfolio_next"].annotations.readOnlyHint is False
    assert by_name["resume_studio_get_revision"].annotations.readOnlyHint is True
    assert by_name["resume_studio_save_revision"].annotations.readOnlyHint is False
    assert by_name["interview_lab_get_context"].annotations.readOnlyHint is True
    assert by_name["interview_lab_submit_ai_answer"].annotations.readOnlyHint is False
    assert by_name["offer_desk_calculate"].annotations.readOnlyHint is True
    assert by_name["offer_desk_compare"].annotations.readOnlyHint is True
    assert by_name["offer_desk_add_sourced_claim"].annotations.readOnlyHint is False
    assert by_name["source_documents_get_context"].annotations.readOnlyHint is True
    assert by_name["candidate_evidence_submit_document_proposal"].annotations.readOnlyHint is False
    assert by_name["offer_desk_submit_document_proposal"].annotations.readOnlyHint is False
    assert by_name["learning_get_brief"].annotations.readOnlyHint is True
    assert by_name["learning_create_plan_draft"].annotations.readOnlyHint is False
    assert by_name["learning_submit_task_proposal"].annotations.readOnlyHint is False
    assert "actor" not in by_name["work_enqueue"].inputSchema["properties"]
    assert "actor" not in by_name["work_complete"].inputSchema["properties"]
    assert "confirmation" not in by_name["resume_studio_save_revision"].inputSchema["properties"]
    assert "answer_text" not in by_name["interview_lab_submit_ai_answer"].inputSchema["properties"]
    assert "review_status" not in by_name["offer_desk_add_sourced_claim"].inputSchema["properties"]
    assert "source_path" not in by_name["source_documents_get_context"].inputSchema["properties"]
    assert "status" not in by_name["candidate_evidence_submit_document_proposal"].inputSchema["properties"]
    assert "review_status" not in by_name["offer_desk_submit_document_proposal"].inputSchema["properties"]
    assert "actor" not in by_name["learning_create_plan_draft"].inputSchema["properties"]
    assert "status" not in by_name["learning_submit_task_proposal"].inputSchema["properties"]
    assert not {
        "actor",
        "approval",
        "confirmation",
        "confirmed",
        "review_status",
        "source_kind",
        "status",
    } & set(
        by_name["candidate_evidence_submit_document_proposal"].inputSchema[
            "properties"
        ]
    )
    assert not {
        "actor",
        "approval",
        "confirmation",
        "confirmed",
        "review_status",
        "status",
    } & set(by_name["offer_desk_submit_document_proposal"].inputSchema["properties"])
    assert not any(
        tool_name.startswith("learning_activate")
        or tool_name.startswith("learning_complete")
        for tool_name in by_name
    )
    forbidden_fragments = {
        "send",
        "submit_application",
        "approve",
        "shell",
        "sql",
        "file_read",
        "dom_click",
    }
    assert not any(
        fragment in tool_name
        for tool_name in by_name
        for fragment in forbidden_fragments
    )
    assert "MCP never directly submits an application" in server.instructions
    assert "Generic Codex Browser" in server.instructions
    assert "stop platform navigation" in server.instructions


def test_requirement_intelligence_v2_tools_are_read_only_bounded_and_path_free(
    tmp_path,
) -> None:
    server, repository = _server(tmp_path)
    JobRequirementLedgerService(repository).sync_opportunity("job_mcp_agent")

    async def read_intelligence() -> tuple[dict, dict]:
        workspace = await _call(
            server,
            "requirements_get_intelligence_v2",
            {"opportunity_id": "job_mcp_agent", "market_limit": 5},
        )
        market = await _call(
            server,
            "requirements_get_market_intelligence_v2",
            {"limit": 1},
        )
        return workspace, market

    workspace, market = asyncio.run(read_intelligence())

    assert workspace["contractVersion"] == "2.0"
    assert workspace["safety"]["readOnly"] is True
    assert workspace["safety"]["externalSearch"] is False
    assert workspace["safety"]["externalWrite"] is False
    assert len(market["statistics"]) <= 1
    assert market["coverage"]["returnedSignalCount"] <= 1
    serialized = json.dumps(
        {"workspace": workspace, "market": market},
        ensure_ascii=False,
    )
    assert "只接受全职岗位。" not in serialized
    assert "local:" not in serialized
    assert "C:\\" not in serialized


def test_project_codex_config_allows_only_the_registered_tools() -> None:
    project_root = Path(__file__).resolve().parents[3]
    with (project_root / ".codex" / "config.toml").open("rb") as stream:
        config = tomllib.load(stream)
    mcp_config = config["mcp_servers"]["ai_career_agent"]

    assert mcp_config["default_tools_approval_mode"] == "writes"
    assert set(mcp_config["enabled_tools"]) == EXPECTED_TOOLS
    assert Path(mcp_config["command"]).is_file()


def test_read_tools_preserve_rows_and_minimize_profile_disclosure(tmp_path) -> None:
    server, repository = _server(tmp_path)
    before = {
        "jobs": len(repository.list_opportunities()),
        "work": len(repository.list_codex_work_items(limit=100)),
        "artifacts": len(repository.list_codex_artifacts(limit=100)),
    }

    async def exercise_reads():
        profile = await _call(server, "candidate_get_profile")
        status = await _call(server, "career_get_status")
        jobs = await _call(server, "jobs_list", {"query": "Agent"})
        structured_jobs = await _call(
            server,
            "jobs_query",
            {
                "filters": {"monthlySalaryLowKMin": 15},
                "sort": [
                    {
                        "field": "fixedAnnualCashLowWan",
                        "direction": "desc",
                        "unknowns": "last",
                    }
                ],
            },
        )
        detail = await _call(
            server,
            "jobs_get",
            {"opportunity_id": "job_mcp_agent"},
        )
        requirements = await _call(
            server,
            "requirements_list",
            {"opportunity_id": "job_mcp_agent"},
        )
        dossier = await _call(
            server,
            "jobs_get_decision_dossier",
            {"opportunity_id": "job_mcp_agent"},
        )
        gaps = await _call(server, "requirements_get_learning_gaps")
        return profile, status, jobs, structured_jobs, detail, requirements, dossier, gaps

    profile, status, jobs, structured_jobs, detail, requirements, dossier, gaps = asyncio.run(
        exercise_reads()
    )
    after = {
        "jobs": len(repository.list_opportunities()),
        "work": len(repository.list_codex_work_items(limit=100)),
        "artifacts": len(repository.list_codex_artifacts(limit=100)),
    }

    assert "display_name" not in profile
    assert "personal_constraints" not in profile
    assert "projects" not in profile
    assert status["liveExternalWritesEnabled"] is False
    assert jobs[0]["opportunityId"] == "job_mcp_agent"
    assert structured_jobs["items"][0]["opportunityId"] == "job_mcp_agent"
    assert structured_jobs["unknownSemantics"]["unknownIsPass"] is False
    assert jobs[0]["salaryCash"]["annual_cash_low_wan"] == 18
    assert jobs[0]["salaryCash"]["annual_cash_high_wan"] == 30
    assert jobs[0]["salaryCash"]["annualization_basis"] == "assumed_12_months"
    assert detail["opportunity"]["company_name"] == "示例Agent科技"
    assert detail["salaryCash"]["annual_cash_low_wan"] == 18
    assert detail["salaryCash"]["annual_cash_high_wan"] == 30
    assert detail["assessmentFreshness"]["state"] == "current"
    assert isinstance(requirements, list)
    assert dossier["safety"]["readOnly"] is True
    assert dossier["dossierFingerprint"]
    assert isinstance(gaps, dict)
    assert before == after


def test_candidate_preference_mcp_requires_local_authorization_and_minimizes_data(
    tmp_path,
) -> None:
    server, repository = _server(tmp_path)

    async def exercise():
        profile = await _call(server, "candidate_get_profile")
        with pytest.raises(Exception):
            await _call(
                server,
                "candidate_propose_preferences",
                {
                    "expected_preference_fingerprint": profile[
                        "preference_fingerprint"
                    ],
                    "patch": {"personalConstraints": "must stay private"},
                },
            )
        proposal = await _call(
            server,
            "candidate_propose_preferences",
            {
                "expected_preference_fingerprint": profile[
                    "preference_fingerprint"
                ],
                "patch": {
                    "targetRoles": ["Agent Platform Engineer"],
                    "preferredCities": ["Shanghai"],
                },
            },
        )
        with pytest.raises(Exception):
            await _call(
                server,
                "candidate_apply_preference_draft",
                {
                    "draft_id": proposal["draftId"],
                    "expected_preference_fingerprint": profile[
                        "preference_fingerprint"
                    ],
                    "local_authorization": "yes",
                    "authorization_note": "User asked for the change.",
                },
            )
        applied = await _call(
            server,
            "candidate_apply_preference_draft",
            {
                "draft_id": proposal["draftId"],
                "expected_preference_fingerprint": profile[
                    "preference_fingerprint"
                ],
                "local_authorization": (
                    "I_EXPLICITLY_AUTHORIZED_THIS_LOCAL_PREFERENCE_CHANGE"
                ),
                "authorization_note": (
                    "User explicitly authorized this local preference version."
                ),
            },
        )
        return profile, proposal, applied

    profile, proposal, applied = asyncio.run(exercise())
    serialized_proposal = json.dumps(proposal, ensure_ascii=False)
    serialized_applied = json.dumps(applied, ensure_ascii=False)
    stored_preferences = repository.load_candidate_preferences()

    assert "personal_constraints" not in profile
    assert profile["preference_fingerprint"]
    assert profile["preference_version"] == 1
    assert profile["fact_fingerprint"] == applied["factFingerprint"]
    assert proposal["actor"] == "codex"
    assert proposal["source"] == "mcp"
    assert proposal["status"] == "draft"
    assert "beforePreferences" not in proposal
    assert "afterPreferences" not in proposal
    assert "personalConstraints" not in serialized_proposal
    assert applied["applied"] is True
    assert applied["version"] == 2
    assert applied["draft"]["actor"] == "codex"
    assert applied["draft"]["source"] == "mcp"
    assert applied["audit"]["actor"] == "codex"
    assert applied["audit"]["source"] == "mcp"
    assert "preferences" not in applied
    assert "history" not in applied
    assert "personalConstraints" not in serialized_applied
    assert stored_preferences.target_roles == ["Agent Platform Engineer"]
    assert stored_preferences.actor == "codex"
    assert stored_preferences.source == "mcp"


def test_codex_can_change_only_the_audited_local_automation_master_switch(
    tmp_path,
) -> None:
    server, _ = _server(tmp_path)

    async def exercise():
        with pytest.raises(Exception):
            await _call(
                server,
                "career_set_automation_master_switch",
                {
                    "enabled": True,
                    "local_authorization": "yes",
                    "authorization_note": "User asked Codex to open it.",
                },
            )
        enabled = await _call(
            server,
            "career_set_automation_master_switch",
            {
                "enabled": True,
                "local_authorization": (
                    "I_EXPLICITLY_AUTHORIZED_THIS_AUTOMATION_MASTER_SWITCH_CHANGE"
                ),
                "authorization_note": (
                    "User explicitly asked Codex to open the single master switch."
                ),
            },
        )
        enabled_status = await _call(server, "career_get_status")
        disabled = await _call(
            server,
            "career_set_automation_master_switch",
            {
                "enabled": False,
                "local_authorization": (
                    "I_EXPLICITLY_AUTHORIZED_THIS_AUTOMATION_MASTER_SWITCH_CHANGE"
                ),
                "authorization_note": (
                    "User explicitly asked Codex to close the single master switch."
                ),
            },
        )
        disabled_status = await _call(server, "career_get_status")
        return enabled, enabled_status, disabled, disabled_status

    enabled, enabled_status, disabled, disabled_status = asyncio.run(exercise())

    assert enabled["automationMasterSwitch"]["enabled"] is True
    assert enabled["automationMasterSwitch"]["effective"] is True
    assert enabled["audit"]["actor"] == "codex"
    assert enabled["audit"]["source"] == "mcp"
    assert enabled["audit"]["audited"] is True
    assert enabled["networkAccessPerformed"] is False
    assert enabled["externalWritePerformed"] is False
    assert enabled_status["liveExternalWritesEnabled"] is True
    assert enabled_status["callerCanPerformExternalWrites"] is False
    assert enabled_status["capabilities"]["manageAutomationMasterSwitch"] is True
    assert enabled_status["capabilities"]["submitApplications"] is False
    assert enabled_status["capabilities"]["sendMessages"] is False
    assert disabled["automationMasterSwitch"]["enabled"] is False
    assert disabled_status["liveExternalWritesEnabled"] is False


def test_work_round_trip_fixes_actor_to_codex_and_audits(tmp_path) -> None:
    server, repository = _server(tmp_path)

    async def exercise_workflow():
        created = await _call(
            server,
            "work_enqueue",
            {
                "work_type": "job_analysis",
                "opportunity_id": "job_mcp_agent",
                "priority": 80,
                "input_payload": {"focus": "岗位与技能缺口"},
            },
        )
        work_item_id = created["workItem"]["work_item_id"]
        claimed = await _call(server, "work_claim_next")
        claim_token = claimed["claimToken"]
        artifact = await _call(
            server,
            "work_submit_artifact",
            {
                "work_item_id": work_item_id,
                "claim_token": claim_token,
                "artifact_type": "job_analysis",
                "content_payload": {
                    "summary": "方向匹配，建议补齐RAG评测。",
                    "evidenceIds": ["jd:job_mcp_agent"],
                    "assessment": {
                        "total_score": 79,
                        "fit_score": 84,
                        "salary_score": 70,
                        "company_score": 72,
                        "competition_score": 77,
                        "long_term_score": 85,
                    },
                },
            },
        )
        completed = await _call(
            server,
            "work_complete",
            {
                "work_item_id": work_item_id,
                "claim_token": claim_token,
                "result_payload": {"recommendation": "准备投递草稿"},
            },
        )
        return work_item_id, claimed, artifact, completed

    work_item_id, claimed, artifact, completed = asyncio.run(exercise_workflow())

    assert claimed["workItem"]["assigned_actor"] == "codex"
    assert artifact["artifact"]["created_by"] == "codex"
    assert artifact["liveExternalWritesEnabled"] is False
    assert completed["status"] == "completed"
    events = repository.list_codex_audit_events(work_item_id=work_item_id)
    assert {event.actor for event in events} <= {"codex"}


def test_concurrent_claim_returns_one_item_to_only_one_call(tmp_path) -> None:
    server, _ = _server(tmp_path)

    async def exercise_claims():
        await _call(
            server,
            "work_enqueue",
            {
                "work_type": "skill_gap_analysis",
                "opportunity_id": "job_mcp_agent",
            },
        )
        return await asyncio.gather(
            _call(server, "work_claim_next"),
            _call(server, "work_claim_next"),
        )

    results = asyncio.run(exercise_claims())

    assert sum(result is not None for result in results) == 1


def test_portfolio_tools_select_and_seed_without_job_id(tmp_path) -> None:
    server, repository = _server(tmp_path)

    async def exercise():
        planned = await _call(
            server,
            "workflow_get_portfolio_plan",
            {"limit": 5},
        )
        seeded = await _call(
            server,
            "workflow_seed_portfolio_next",
            {"limit": 5},
        )
        return planned, seeded

    planned, seeded = asyncio.run(exercise())

    assert planned["selected"]["opportunityId"] == "job_mcp_agent"
    assert planned["selected"]["nextWorkType"] == "requirements_sync"
    assert planned["liveExternalWritesEnabled"] is False
    assert seeded["created"] is True
    assert seeded["workItem"]["opportunity_id"] == "job_mcp_agent"
    assert seeded["workItem"]["risk_level"] == "read"
    assert len(repository.list_codex_work_items(status="pending", limit=20)) == 1


def test_application_tool_only_creates_local_draft(tmp_path) -> None:
    server, _ = _server(tmp_path)

    draft = asyncio.run(
        _call(
            server,
            "applications_create_draft",
            {"opportunity_id": "job_mcp_agent"},
        )
    )

    assert draft["status"] == "draft"
    assert draft["liveExecutionEnabled"] is False
    assert draft["message_draft"]


def test_job_detail_tool_updates_only_mutable_sourced_fields(tmp_path) -> None:
    server, repository = _server(tmp_path)
    before = repository.get_opportunity("job_mcp_agent")
    assert before is not None

    result = asyncio.run(
        _call(
            server,
            "jobs_record_details",
            {
                "opportunity_id": "job_mcp_agent",
                "jd_text": (
                    "负责AI Agent、MCP工具、RAG检索、质量评测与Docker部署，"
                    "建设安全审计、任务恢复和人工审批能力，要求熟悉Python与FastAPI。"
                ),
                "role_responsibilities": "负责Agent工作流及工具接口。",
                "source_url": "https://careers.example.com/jobs/mcp-agent",
                "source_title": "企业招聘官网岗位详情",
                "captured_at": "2026-07-13T12:00:00+00:00",
                "source_type": "company_official",
            },
        )
    )

    after = repository.get_opportunity("job_mcp_agent")
    assert after is not None
    assert after.company_name == before.company_name
    assert after.job_title == before.job_title
    assert after.source_title == "企业招聘官网岗位详情"
    assert result["identityFieldsChanged"] is False
    assert result["liveExternalWritesEnabled"] is False


def test_jobs_archive_batch_preserves_history_and_cancels_pending_work(tmp_path) -> None:
    server, repository = _server(tmp_path)
    before = repository.get_opportunity("job_mcp_agent")
    assert before is not None

    async def exercise():
        work = await _call(
            server,
            "work_enqueue",
            {
                "work_type": "company_research",
                "opportunity_id": "job_mcp_agent",
            },
        )
        archived = await _call(
            server,
            "jobs_archive_batch",
            {
                "requests": [
                    {
                        "opportunity_id": "job_mcp_agent",
                        "expected_status": before.status.value,
                        "expected_updated_at": before.updated_at,
                    }
                ],
                "reason_code": "refresh_required",
                "reason_note": "旧岗位快照超过核验窗口，退出活跃池等待重新确认。",
            },
        )
        active_jobs = await _call(server, "jobs_list", {"limit": 20})
        archived_jobs = await _call(
            server,
            "jobs_list",
            {"status": "archived", "limit": 20},
        )
        return work, archived, active_jobs, archived_jobs

    work, archived, active_jobs, archived_jobs = asyncio.run(exercise())

    after = repository.get_opportunity("job_mcp_agent")
    assert after is not None
    assert after.status is ApplicationStatus.ARCHIVED
    assert archived["archivedCount"] == 1
    assert archived["cancelledWorkItemCount"] == 1
    assert active_jobs == []
    assert archived_jobs[0]["opportunityId"] == "job_mcp_agent"
    assert archived_jobs[0]["rankEligible"] is False
    assert repository.list_codex_work_items(status="pending", limit=20) == []
    cancelled = repository.get_codex_work_item(work["workItem"]["work_item_id"])
    assert cancelled is not None
    assert cancelled.status == "cancelled"
    events = repository.list_events("job_mcp_agent")
    assert any(event.event_type == "status_changed" for event in events)


def test_jobs_import_public_listing_records_freshness_and_requirements(tmp_path) -> None:
    server, repository = _server(tmp_path)
    captured_at = "2026-07-30T06:00:00+00:00"
    result = asyncio.run(
        _call(
            server,
            "jobs_import_public_listing",
            {
                "company_name": "示例工业科技",
                "job_title": "AI Agent 应用开发工程师",
                "city": "北京",
                "salary_text": "15-25K",
                "employment_type": "全职",
                "source": "公开招聘平台",
                "source_url": "https://careers.example.com/jobs/current-agent",
                "source_title": "示例工业科技 AI Agent 招聘",
                "jd_text": (
                    "负责工业场景 AI Agent、RAG 企业知识库和多步骤工作流开发，"
                    "使用 Python、FastAPI、SQL 与向量数据库完成工具接口集成，"
                    "建立自动化测试、效果评估、超时降级、审计日志和部署回滚机制，"
                    "要求能够理解业务需求并将方案稳定交付。"
                ),
                "captured_at": captured_at,
                "published_at": "2026-07-29",
                "external_id": "current-agent",
                "industry": "工业自动化",
                "recruiter_name": "Recruiter Li",
                "recruiter_activity_text": "今日活跃",
                "recruiter_activity_observed_at": captured_at,
                "recruiter_activity_source": "public_job_page",
                "discovery_keyword": "AI Agent",
            },
        )
    )

    opportunity = repository.get_opportunity(result["opportunityId"])
    assert opportunity is not None
    assert result["created"] == 1
    assert opportunity.last_verified_at == captured_at
    assert opportunity.captured_at == captured_at
    assert opportunity.published_at == "2026-07-29"
    assert opportunity.source_title == "示例工业科技 AI Agent 招聘"
    assert opportunity.recruiter_name == "Recruiter Li"
    assert opportunity.recruiter_activity_text == "今日活跃"
    assert opportunity.recruiter_activity_observed_at == captured_at
    assert opportunity.recruiter_activity_source == "public_job_page"
    assert repository.list_job_requirements(opportunity.opportunity_id)


def test_research_evidence_requires_http_source(tmp_path) -> None:
    server, _ = _server(tmp_path)

    async def record_invalid_source():
        return await _call(
            server,
            "company_record_evidence",
            {
                "opportunity_id": "job_mcp_agent",
                "category": "industry_outlook",
                "source_url": "file:///private/report.txt",
                "source_title": "本地伪造资料",
                "summary": "不应保存。",
            },
        )

    with pytest.raises(Exception, match="HTTP"):
        asyncio.run(record_invalid_source())


def test_resume_studio_codex_revision_requires_fact_review_and_cannot_approve(
    tmp_path,
) -> None:
    server, _ = _server(tmp_path)

    async def exercise():
        master = await _call(server, "resume_studio_create_master")
        revision = master["revision"]
        content = revision["content"]
        content["blocks"][0]["text"] += "（Codex 改写）"
        saved = await _call(
            server,
            "resume_studio_save_revision",
            {
                "resume_id": revision["resumeId"],
                "expected_head_revision_id": revision["revisionId"],
                "content": content,
            },
        )
        documents = await _call(server, "resume_studio_list_documents")
        revisions = await _call(
            server,
            "resume_studio_list_revisions",
            {"resume_id": revision["resumeId"]},
        )
        readback = await _call(
            server,
            "resume_studio_get_revision",
            {"revision_id": saved["revision"]["revisionId"]},
        )
        diff = await _call(
            server,
            "resume_studio_diff",
            {
                "from_revision_id": revision["revisionId"],
                "to_revision_id": saved["revision"]["revisionId"],
            },
        )
        return saved, documents, revisions, readback, diff

    saved, documents, revisions, readback, diff = asyncio.run(exercise())

    assert saved["revision"]["createdBy"] == "codex"
    assert saved["revision"]["status"] == "fact_review_required"
    assert saved["approvalAllowedForCodex"] is False
    assert documents[0]["headRevisionId"] == saved["revision"]["revisionId"]
    assert len(revisions) == 2
    assert readback["factIntegrityAudit"]["blocking"] is True
    assert diff["changedBlocks"]


def test_interview_lab_codex_payloads_use_domain_validation_without_user_impersonation(
    tmp_path,
) -> None:
    server, _ = _server(tmp_path)

    async def exercise():
        created = await _call(
            server,
            "interview_lab_create_session",
            {
                "opportunity_id": "job_mcp_agent",
                "mode": "ai_demonstration",
                "question_count": 1,
            },
        )
        session_id = created["session"]["session_id"]
        context = await _call(
            server,
            "interview_lab_get_context",
            {"session_id": session_id},
        )
        with pytest.raises(Exception):
            await _call(
                server,
                "interview_lab_submit_question_set",
                {
                    "session_id": session_id,
                    "question_set": {
                        "questions": [
                            {
                                "questionText": "无效引用会被拒绝吗？",
                                "difficulty": "normal",
                                "requirementRefs": ["missing_requirement"],
                                "candidateClaimRefs": [],
                                "researchEvidenceRefs": [],
                                "rubric": {"mustCover": ["引用校验"]},
                            }
                        ]
                    },
                },
            )
        questions = await _call(
            server,
            "interview_lab_submit_question_set",
            {
                "session_id": session_id,
                "question_set": {
                    "questions": [
                        {
                            "questionType": "technical",
                            "questionText": "请说明如何设计可审计的 Agent 工作流。",
                            "difficulty": "normal",
                            "competencyTags": ["agent_engineering"],
                            "requirementRefs": [],
                            "candidateClaimRefs": [],
                            "researchEvidenceRefs": [],
                            "rubric": {"mustCover": ["状态", "权限", "审计"]},
                            "expectedMinutes": 3,
                        }
                    ]
                },
            },
        )
        question_id = questions["questions"][0]["question_id"]
        answer = await _call(
            server,
            "interview_lab_submit_ai_answer",
            {
                "session_id": session_id,
                "question_id": question_id,
                "ai_answer": {
                    "answer": "我会拆分状态机、最小权限工具和不可变审计记录。",
                    "usedClaimIds": [],
                },
            },
        )
        awaiting_evaluation = await _call(
            server,
            "interview_lab_get_session",
            {"session_id": session_id},
        )
        with pytest.raises(Exception):
            await _call(
                server,
                "interview_lab_submit_report",
                {
                    "session_id": session_id,
                    "report": {
                        "summary": "尚未评分时不得生成复盘报告。",
                        "recurringIssues": [],
                        "pendingConfirmationClaims": [],
                        "preparationPlan": [],
                        "readiness": "needs_practice",
                    },
                },
            )
        with pytest.raises(Exception):
            await _call(
                server,
                "interview_lab_submit_evaluation",
                {
                    "session_id": session_id,
                    "answer_turn_id": answer["turn_id"],
                    "evaluation": {"dimensionScores": {"relevance": 80}},
                },
            )
        evaluation = await _call(
            server,
            "interview_lab_submit_evaluation",
            {
                "session_id": session_id,
                "answer_turn_id": answer["turn_id"],
                "evaluation": {
                    "dimensionScores": {
                        "relevance": 85,
                        "structure": 80,
                        "technical_accuracy": 82,
                        "evidence_quality": 75,
                        "clarity": 88,
                        "honesty": 90,
                    },
                    "strengths": ["结构清楚"],
                    "weaknesses": ["示例不足"],
                    "missingPoints": ["故障恢复"],
                    "evidenceFindings": [],
                    "pendingConfirmationClaims": [],
                    "improvedAnswer": "补充幂等、重试和人工接管机制。",
                    "improvedAnswerClaimIds": [],
                    "coachingActions": ["准备一个故障恢复案例"],
                    "followUpQuestion": "如何避免重复执行？",
                },
            },
        )
        completed = await _call(
            server,
            "interview_lab_submit_report",
            {
                "session_id": session_id,
                "report": {
                    "summary": "基础架构意识较好，需要补充真实案例。",
                    "recurringIssues": ["示例不足"],
                    "pendingConfirmationClaims": [],
                    "preparationPlan": ["准备 STAR 项目案例"],
                    "readiness": "needs_practice",
                },
            },
        )
        return context, answer, awaiting_evaluation, evaluation, completed

    context, answer, awaiting_evaluation, evaluation, completed = asyncio.run(
        exercise()
    )

    assert context["candidateFactsRemainReadOnly"] is True
    assert context["hiddenRubricIncluded"] is False
    assert answer["speaker"] == "ai_candidate"
    assert answer["provider"] == "codex"
    assert awaiting_evaluation["evaluations"] == []
    assert set(evaluation["dimension_scores"]) == {
        "relevance",
        "structure",
        "technical_accuracy",
        "evidence_quality",
        "clarity",
        "honesty",
    }
    assert completed["session"]["status"] == "completed"


def test_interview_lab_exposes_hr_assessment_without_codex_human_impersonation(
    tmp_path,
) -> None:
    server, _ = _server(tmp_path)

    async def exercise():
        created = await _call(
            server,
            "interview_lab_create_session",
            {
                "opportunity_id": "job_mcp_agent",
                "mode": "hr_assessment",
                "question_count": 1,
            },
        )
        session_id = created["session"]["session_id"]
        questions = await _call(
            server,
            "interview_lab_submit_question_set",
            {
                "session_id": session_id,
                "question_set": {
                    "questions": [
                        {
                            "questionType": "technical",
                            "questionText": "请说明如何验证智能体工作流的失败恢复。",
                            "difficulty": "normal",
                            "competencyTags": ["可靠性"],
                            "requirementRefs": [],
                            "candidateClaimRefs": [],
                            "researchEvidenceRefs": [],
                            "rubric": {"mustCover": ["幂等", "重试", "审计"]},
                            "expectedMinutes": 3,
                        }
                    ]
                },
            },
        )
        question_id = questions["questions"][0]["question_id"]
        with pytest.raises(Exception):
            await _call(
                server,
                "interview_lab_submit_ai_answer",
                {
                    "session_id": session_id,
                    "question_id": question_id,
                    "ai_answer": {
                        "answer": "Codex不能冒充真人候选人提交这段回答。",
                        "usedClaimIds": [],
                    },
                },
            )
        context = await _call(
            server,
            "interview_lab_get_context",
            {"session_id": session_id},
        )
        snapshot = await _call(
            server,
            "interview_lab_get_session",
            {"session_id": session_id},
        )
        return context, snapshot

    context, snapshot = asyncio.run(exercise())
    assert context["context"]["interviewSessionPolicy"]["reportAudience"] == "hr"
    assert context["context"]["interviewSessionPolicy"]["humanDecisionRequired"] is True
    assert snapshot["session"]["session_purpose"] == "actual_interview"
    assert snapshot["turns"] == []
    assert snapshot["assessmentDecisionBoundary"] == {
        "humanDecisionRequired": True,
        "automatedHiringDecision": False,
        "recommendation": "needs_human_review",
        "protectedAttributeInferenceAllowed": False,
    }


def test_offer_desk_codex_can_only_add_unreviewed_sourced_claims(tmp_path) -> None:
    server, repository = _server(tmp_path)

    async def exercise_draft():
        created = await _call(
            server,
            "offer_desk_create_draft",
            {
                "opportunity_id": "job_mcp_agent",
                "source_label": "Codex 解析草稿",
            },
        )
        version_id = created["version"]["offer_version_id"]
        claim = await _call(
            server,
            "offer_desk_add_sourced_claim",
            {
                "offer_version_id": version_id,
                "term_code": "currency",
                "value": "CNY",
                "claim_type": "document_fact",
                "source_type": "offer_document",
                "source_reference": "offer_document_sha256:codex_demo",
                "source_excerpt": "薪资币种：人民币",
            },
        )
        readback = await _call(
            server,
            "offer_desk_get_version",
            {"offer_version_id": version_id},
        )
        with pytest.raises(Exception):
            await _call(
                server,
                "offer_desk_add_sourced_claim",
                {
                    "offer_version_id": version_id,
                    "term_code": "work_location",
                    "value": "北京",
                    "claim_type": "document_fact",
                    "source_type": "manual",
                    "source_reference": "manual:codex",
                },
            )
        with pytest.raises(Exception):
            await _call(
                server,
                "offer_desk_calculate",
                {"offer_version_id": version_id},
            )
        return version_id, claim, readback

    version_id, claim, readback = asyncio.run(exercise_draft())
    assert claim["claim"]["review_status"] == "unreviewed"
    assert claim["codexMayResolve"] is False
    assert readback["codexMayReviewResolveOrConfirm"] is False

    offers = OfferDecisionRepository(repository)
    user_claim = offers.add_claim(
        OfferTermClaim(
            claim_id=f"offer_claim_{uuid4().hex}",
            offer_version_id=version_id,
            term_code="currency",
            value="CNY",
            claim_type=OfferClaimType.DOCUMENT_FACT,
            source_type=OfferSourceType.MANUAL,
            source_reference="offer_document_sha256:user_verified",
            review_status=OfferReviewStatus.USER_CONFIRMED,
        ),
        actor="user",
    )
    offers.resolve_term(
        OfferTermResolution(
            offer_version_id=version_id,
            term_code="currency",
            selected_claim_id=user_claim.claim_id,
            resolution_status=OfferResolutionStatus.CONFIRMED,
        ),
        actor="user",
    )
    offers.confirm_version(version_id, actor="user")
    offers.save_preferences(
        OfferDecisionPreferences(preference_id="pref_mcp").with_fingerprint(),
        actor="user",
    )

    async def exercise_reads():
        calculation = await _call(
            server,
            "offer_desk_calculate",
            {"offer_version_id": version_id},
        )
        comparison = await _call(
            server,
            "offer_desk_compare",
            {"offer_version_ids": [version_id]},
        )
        return calculation, comparison

    calculation, comparison = asyncio.run(exercise_reads())
    assert calculation["offerVersionId"] == version_id
    assert comparison["items"][0]["offerVersionId"] == version_id


def test_source_document_consent_context_cache_and_candidate_draft_boundary(
    tmp_path,
) -> None:
    server, repository = _server(tmp_path)
    source_repository = SourceDocumentRepository(repository)
    private_path = tmp_path / "candidate_private_experience.md"
    private_path.write_text(
        "# 智能控制项目\n\n"
        "联系人 13812345678，邮箱 candidate@example.com。"
        "本人负责使用Python设计闭环测试，并保留可复现测试报告。",
        encoding="utf-8",
    )
    imported = SourceDocumentIngestionService(source_repository).import_document(
        private_path,
        document_kind="candidate",
        owner_type="candidate_profile",
        owner_id="primary",
        codex_access_granted=False,
    )

    async def exercise_locked_document():
        hidden = await _call(
            server,
            "source_documents_list",
            {
                "owner_type": "candidate_profile",
                "owner_id": "primary",
                "document_kind": "candidate",
            },
        )
        with pytest.raises(Exception, match="授权"):
            await _call(
                server,
                "source_documents_get_context",
                {"document_id": imported.document.document_id},
            )
        return hidden

    assert asyncio.run(exercise_locked_document()) == []

    source_repository.set_codex_access(
        imported.document.document_id,
        True,
        actor="user",
    )

    async def exercise_authorized_document():
        visible = await _call(
            server,
            "source_documents_list",
            {
                "owner_type": "candidate_profile",
                "owner_id": "primary",
                "document_kind": "candidate",
            },
        )
        context = await _call(
            server,
            "source_documents_get_context",
            {
                "document_id": imported.document.document_id,
                "query": "Python 闭环测试",
                "max_chars": 2_000,
            },
        )
        unchanged = await _call(
            server,
            "source_documents_get_context",
            {
                "document_id": imported.document.document_id,
                "query": "Python 闭环测试",
                "max_chars": 2_000,
                "if_none_match": context["fingerprint"],
            },
        )
        segment_id = context["segments"][0]["segmentId"]
        proposal = await _call(
            server,
            "candidate_evidence_submit_document_proposal",
            {
                "document_id": imported.document.document_id,
                "expected_document_fingerprint": visible[0][
                    "contentFingerprint"
                ],
                "proposal": {
                    "records": [
                        {
                            "evidenceType": "project",
                            "title": "智能控制项目",
                            "objective": "完成智能控制项目的闭环验证。",
                            "responsibilities": ["设计闭环测试"],
                            "technicalStack": ["Python", "控制算法"],
                            "challenges": ["保证测试可复现"],
                            "actions": ["设计并运行闭环测试"],
                            "verifiableResults": ["保留可复现测试报告"],
                            "retrospective": "后续补充更多边界工况。",
                            "claims": [
                                {
                                    "claimType": "responsibility",
                                    "statement": "本人负责使用Python设计闭环测试。",
                                    "canonicalName": "闭环测试",
                                    "skills": ["Python", "控制算法"],
                                    "tags": ["项目"],
                                    "metrics": [],
                                    "useScopes": ["resume", "interview"],
                                    "sourceAnchors": [
                                        {
                                            "segmentId": segment_id,
                                            "excerpt": "本人负责使用Python设计闭环测试",
                                        }
                                    ],
                                }
                            ],
                        }
                    ]
                },
            },
        )
        return visible, context, unchanged, proposal

    visible, context, unchanged, proposal = asyncio.run(
        exercise_authorized_document()
    )
    serialized = json.dumps(
        {"visible": visible, "context": context},
        ensure_ascii=False,
    )

    assert len(visible) == 1
    assert visible[0]["documentId"] == imported.document.document_id
    assert "source_path" not in serialized.casefold()
    assert str(private_path.resolve()) not in serialized
    assert "13812345678" not in serialized
    assert "candidate@example.com" not in serialized
    assert context["redactionApplied"] is True
    assert unchanged == {
        "documentId": imported.document.document_id,
        "fingerprint": context["fingerprint"],
        "notModified": True,
    }
    aggregate = proposal["evidenceRecords"][0]
    assert proposal["actor"] == "codex"
    assert proposal["confirmationPerformed"] is False
    assert aggregate["record"]["status"] == "draft"
    assert aggregate["claims"][0]["status"] == "draft"
    assert CandidateEvidenceService(repository).confirmed_snapshot()["claimCount"] == 0


def test_offer_document_proposal_via_mcp_stays_unreviewed(tmp_path) -> None:
    server, repository = _server(tmp_path)

    async def create_offer():
        return await _call(
            server,
            "offer_desk_create_draft",
            {
                "opportunity_id": "job_mcp_agent",
                "source_label": "Offer文档解析测试",
            },
        )

    created = asyncio.run(create_offer())
    version_id = created["version"]["offer_version_id"]
    private_path = tmp_path / "private_offer.txt"
    private_path.write_text(
        "月薪为20000元，按12个月发放。工作地点：北京。",
        encoding="utf-8",
    )
    imported = SourceDocumentIngestionService(
        SourceDocumentRepository(repository)
    ).import_document(
        private_path,
        document_kind="offer",
        owner_type="offer_version",
        owner_id=version_id,
        codex_access_granted=True,
    )

    async def exercise_proposal():
        context = await _call(
            server,
            "source_documents_get_context",
            {
                "document_id": imported.document.document_id,
                "term_codes": ["base_salary_amount_minor", "work_location"],
            },
        )
        segment_id = context["segments"][0]["segmentId"]
        proposal = await _call(
            server,
            "offer_desk_submit_document_proposal",
            {
                "offer_version_id": version_id,
                "document_id": imported.document.document_id,
                "expected_document_fingerprint": context["document"][
                    "contentFingerprint"
                ],
                "claims": [
                    {
                        "termCode": "base_salary_amount_minor",
                        "value": 2_000_000,
                        "segmentId": segment_id,
                        "sourceExcerpt": "月薪为20000元",
                        "confidence": 95,
                    },
                    {
                        "termCode": "work_location",
                        "value": "北京",
                        "segmentId": segment_id,
                        "sourceExcerpt": "工作地点：北京",
                        "confidence": 99,
                    },
                ],
            },
        )
        readback = await _call(
            server,
            "offer_desk_get_version",
            {"offer_version_id": version_id},
        )
        return proposal, readback

    proposal, readback = asyncio.run(exercise_proposal())
    persisted = OfferDecisionRepository(repository).list_claims(version_id)

    assert proposal["claimCount"] == 2
    assert proposal["reviewed"] is False
    assert proposal["confirmed"] is False
    assert readback["version"]["status"] == "draft"
    assert readback["resolutions"] == []
    assert readback["codexMayReviewResolveOrConfirm"] is False
    assert len(persisted) == 2
    assert all(
        claim.review_status is OfferReviewStatus.UNREVIEWED for claim in persisted
    )


def test_learning_mcp_draft_brief_detail_cache_and_task_proposal(tmp_path) -> None:
    server, _ = _server(tmp_path)

    async def exercise_learning_tools():
        synced = await _call(
            server,
            "requirements_sync",
            {"opportunity_id": "job_mcp_agent"},
        )
        created = await _call(
            server,
            "learning_create_plan_draft",
            {
                "profile_id": "primary",
                "opportunity_id": "job_mcp_agent",
                "weekly_minutes": 10_080,
                "duration_days": 14,
            },
        )
        plan_id = created["plan"]["plan_id"]
        plans = await _call(
            server,
            "learning_list_plans",
            {"profile_id": "primary"},
        )
        brief = await _call(
            server,
            "learning_get_brief",
            {"plan_id": plan_id},
        )
        unchanged = await _call(
            server,
            "learning_get_brief",
            {
                "plan_id": plan_id,
                "known_fingerprint": brief["fingerprint"],
            },
        )
        gap_id = brief["topGaps"][0]["gapId"]
        gap_detail = await _call(
            server,
            "learning_get_detail",
            {
                "plan_id": plan_id,
                "kind": "gap",
                "entity_id": gap_id,
            },
        )
        proposed = await _call(
            server,
            "learning_submit_task_proposal",
            {
                "plan_id": plan_id,
                "gap_id": gap_id,
                "task_type": "review",
                "title": "Codex按需复盘",
                "objective": "根据已识别缺口生成一份待用户确认的复盘草稿。",
                "steps": ["读取缺口详情", "整理复盘清单"],
                "success_criteria": ["用户确认复盘清单可执行"],
                "estimated_minutes": 30,
                "expected_plan_revision": created["plan"]["revision"],
            },
        )
        codex_task = next(
            item for item in proposed["tasks"] if item["created_by"] == "codex"
        )
        task_detail = await _call(
            server,
            "learning_get_detail",
            {
                "plan_id": plan_id,
                "kind": "task",
                "entity_id": codex_task["task_id"],
            },
        )
        return (
            synced,
            created,
            plans,
            brief,
            unchanged,
            gap_detail,
            proposed,
            task_detail,
        )

    (
        synced,
        created,
        plans,
        brief,
        unchanged,
        gap_detail,
        proposed,
        task_detail,
    ) = asyncio.run(exercise_learning_tools())
    plan_id = created["plan"]["plan_id"]

    assert synced["requirementCount"] > 0
    assert created["plan"]["status"] == "draft"
    assert created["plan"]["created_by"] == "codex"
    assert any(item["plan"]["plan_id"] == plan_id for item in plans)
    assert brief["notModified"] is False
    assert brief["topGaps"]
    assert brief["safeProjection"]["privateCandidateSourcesIncluded"] is False
    assert unchanged["notModified"] is True
    assert unchanged["changedSections"] == []
    assert "topGaps" not in unchanged
    assert gap_detail["entity"]["gap_id"] == brief["topGaps"][0]["gapId"]
    assert gap_detail["rawSourceTextIncluded"] is False
    assert proposed["plan"]["status"] == "draft"
    assert proposed["plan"]["revision"] == created["plan"]["revision"] + 1
    assert task_detail["entity"]["created_by"] == "codex"
    assert task_detail["entity"]["status"] == "draft"
    assert task_detail["rawSourceTextIncluded"] is False
