from __future__ import annotations

from datetime import datetime, timezone
import json
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

import pytest

from candidate_platform_plugins import PlatformPluginRegistry
from desktop_reply_agent.candidate_automation_store import CandidateAutomationStore
from desktop_reply_agent.candidate_web_projection import CandidateWebProjection
from desktop_reply_agent.candidate_web_server import CandidateWebServer
from desktop_reply_agent.career_analysis import analyze_opportunity
from desktop_reply_agent.career_models import (
    ApplicationStatus,
    CandidateProfile,
    CareerScoringSettings,
    JobOpportunity,
    JobRequirement,
)
from desktop_reply_agent.career_store import CareerRepository
from desktop_reply_agent.company_research import CompanyResearchService
from desktop_reply_agent.learning_plan import LearningPlanService


def _candidate_security_headers(url: str) -> dict[str, str]:
    parsed = urlsplit(url)
    origin = f"{parsed.scheme}://{parsed.netloc}"
    request = Request(
        f"{origin}/api/session",
        headers={"Origin": origin},
    )
    with urlopen(request, timeout=5) as response:
        payload = json.load(response)
        cookie = response.headers["Set-Cookie"].split(";", 1)[0]
    return {
        "Cookie": cookie,
        "Origin": origin,
        "X-CSRF-Token": str(payload["csrfToken"]),
    }


def _post_json(url: str, payload: dict[str, object]) -> dict[str, object]:
    request = Request(
        url,
        method="POST",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            **_candidate_security_headers(url),
        },
    )
    with urlopen(request, timeout=5) as response:
        return json.load(response)


def _application_draft_ready_repository(tmp_path) -> CareerRepository:
    """Mirror the ready conditions covered by test_application_draft."""

    repository = CareerRepository(tmp_path / "career.sqlite3")
    profile = CandidateProfile(
        display_name="测试用户",
        education="硕士",
        major="自动化",
        target_roles=["AI工程师"],
        preferred_cities=["北京"],
        skills=["Python", "PyTorch"],
        projects="机器人智能体项目：负责模型训练与评测。",
        career_goal="从事具身智能研发",
    )
    repository.save_profile(profile)
    opportunity = JobOpportunity(
        "job_application_draft_web",
        company_name="甲公司",
        job_title="AI工程师",
        salary_text="18-25K",
        jd_text=(
            "负责机器人智能体研发、模型训练、数据闭环、评测和部署优化。"
            * 4
        ),
        company_stage="成长型企业",
        industry_outlook="企业AI应用持续增长",
        work_schedule="双休",
        interview_format="线上两轮",
        written_test="无笔试",
        interview_difficulty="中等",
    )
    repository.upsert_opportunity(opportunity)
    repository.save_assessment(analyze_opportunity(profile, opportunity))
    research = CompanyResearchService(repository)
    for category in ("company_stage", "industry_outlook", "risk"):
        research.record(
            opportunity_id=opportunity.opportunity_id,
            category=category,
            source_url=f"https://example.com/{category}",
            source_title=f"{category}核实资料",
            summary=f"已核实的{category}测试资料。",
            confidence=80,
            claim_type="verified_fact",
            source_type="news_media",
            source_tier="secondary",
        )
    return repository


def test_candidate_web_projection_contains_core_workspaces(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.save_profile(
        CandidateProfile(
            display_name="林同学",
            target_roles=["AI Agent 工程师"],
            skills=["Python", "RAG"],
            preferred_industries=["餐饮"],
            preferred_work_scenarios=["传统行业AI智能体落地"],
            preferred_company_stages=["Growth"],
            preferred_employment_types=["Full-time"],
            preferred_work_modes=["On-site"],
            acceptable_work_schedules=["Weekends off"],
            salary_min_k=10,
            salary_max_k=30,
            salary_target_min_k=15,
            salary_target_max_k=25,
            career_goal="Build reliable AI applications",
            personal_constraints="No long-term relocation",
        )
    )
    repository.upsert_opportunity(
        JobOpportunity(
            "job_a",
            company_name="甲公司",
            job_title="AI Agent 工程师",
            salary_text="15-25K·14薪",
            jd_text="要求熟悉 Python、RAG 和 Agent 框架。",
        )
    )
    repository.upsert_opportunity(
        JobOpportunity(
            "job_archived",
            company_name="旧公司",
            job_title="已归档岗位",
            status=ApplicationStatus.ARCHIVED,
            jd_text="这是保留审计历史、但不应继续显示在当前岗位工作台中的旧岗位。",
        )
    )
    store = CandidateAutomationStore(tmp_path / "candidate_automation.sqlite3")
    registry = PlatformPluginRegistry(
        builtin_directory=tmp_path / "builtin_plugins",
        community_directory=tmp_path / "community_plugins",
    )

    snapshot = CandidateWebProjection(
        repository,
        store,
        registry,
    ).snapshot()

    assert snapshot["profile"]["displayName"] == "求职者"
    assert snapshot["dashboard"]["candidate_name"] == "求职者"
    assert snapshot["profile"]["salaryTargetMinK"] == 15
    assert snapshot["profile"]["preferredWorkScenarios"] == [
        "传统行业AI智能体落地"
    ]
    assert snapshot["profile"]["preferredCompanyStages"] == ["Growth"]
    assert snapshot["profile"]["preferredEmploymentTypes"] == ["Full-time"]
    assert snapshot["profile"]["preferredWorkModes"] == ["On-site"]
    assert snapshot["profile"]["acceptableWorkSchedules"] == ["Weekends off"]
    assert snapshot["profile"]["careerGoal"] == "Build reliable AI applications"
    assert snapshot["profile"]["personalConstraints"] == "No long-term relocation"
    assert snapshot["opportunities"][0]["company"] == "甲公司"
    assert [item["id"] for item in snapshot["opportunities"]] == ["job_a"]
    assert snapshot["opportunities"][0]["salaryPreference"]["score"] == 100
    assert snapshot["opportunities"][0]["salaryPreference"][
        "annual_cash_low_wan"
    ] == 21
    assert snapshot["opportunities"][0]["salaryPreference"][
        "annual_cash_high_wan"
    ] == 35
    assert snapshot["opportunities"][0]["salaryPreference"][
        "annualization_basis"
    ] == "listed_salary_months"
    assert "requirements" in snapshot
    assert "resumes" in snapshot
    assert "learningPlans" in snapshot
    assert "interviewEvidencePacks" in snapshot
    assert "applicationDrafts" in snapshot
    assert "conversations" in snapshot
    assert snapshot["platforms"][-1]["name"] == "generic_structured_job_page"
    json.dumps(snapshot, ensure_ascii=False)


def test_candidate_web_projection_exposes_weighted_and_effective_scores(
    tmp_path,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    settings = CareerScoringSettings(
        fit_minimum_score=95,
        salary_minimum_score=40,
        company_minimum_score=40,
        competition_minimum_score=40,
        long_term_minimum_score=40,
        critical_component_score=30,
        component_gate_penalty=13,
    )
    repository.save_scoring_settings(settings)
    profile = CandidateProfile(
        education="本科",
        target_roles=["AI应用工程师"],
        skills=["Python"],
        projects="使用Python完成过可复现的AI应用项目。",
        salary_min_k=10,
    )
    repository.save_profile(profile)
    opportunity = JobOpportunity(
        "job_scored",
        company_name="甲公司",
        job_title="AI应用工程师",
        salary_text="20-30K",
        jd_text=(
            "任职要求：熟悉Python和Docker，能够完成AI应用开发、测试、部署、"
            "故障定位和技术文档建设，并与业务团队协作推进需求落地。"
        ),
        company_stage="成长型企业",
        industry_outlook="AI应用市场持续增长",
        work_schedule="双休",
        interview_format="线上两轮",
        written_test="无笔试",
        interview_difficulty="中等",
    )
    repository.upsert_opportunity(opportunity)
    assessment = analyze_opportunity(profile, opportunity, settings)
    repository.save_assessment(assessment)
    assert assessment.gate_state == "review"
    assert assessment.gate_penalty == settings.component_gate_penalty

    snapshot = CandidateWebProjection(
        repository,
        CandidateAutomationStore(tmp_path / "candidate_automation.sqlite3"),
        PlatformPluginRegistry(
            builtin_directory=tmp_path / "builtin_plugins",
            community_directory=tmp_path / "community_plugins",
        ),
    ).snapshot()

    projected = snapshot["opportunities"][0]
    projected_assessment = projected["assessment"]
    assert projected["score"] == assessment.total_score
    assert projected_assessment["effectiveScore"] == assessment.total_score
    assert projected_assessment["weightedScore"] == assessment.weighted_score
    assert projected_assessment["effectiveScore"] == max(
        0,
        projected_assessment["weightedScore"]
        - projected_assessment["gatePenalty"],
    )


def test_candidate_web_projection_exposes_hr_activity_and_contact_first_state(
    tmp_path,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.upsert_opportunity(
        JobOpportunity(
            "job_hr_signal",
            company_name="甲公司",
            job_title="AI智能体工程师",
            recruiter_name="王女士",
            recruiter_activity_text="今日活跃",
            recruiter_activity_observed_at=datetime.now(
                timezone.utc
            ).isoformat(),
            recruiter_activity_source="boss_browser_companion",
        )
    )
    store = CandidateAutomationStore(tmp_path / "candidate_automation.sqlite3")
    store.record_inbox_snapshot(
        {
            "observedAt": datetime.now(timezone.utc).isoformat(),
            "conversations": [
                {
                    "conversationId": "conversation_hr_first",
                    "recruiterName": "王女士",
                    "companyName": "甲公司",
                    "jobTitle": "AI智能体工程师",
                    "unreadCount": 1,
                    "messages": [
                        {
                            "direction": "recruiter",
                            "text": "您好，方便了解一下我们的岗位吗？",
                            "externalMessageId": "message_hr_first",
                        }
                    ],
                }
            ],
        }
    )
    assert store.bind_conversation_opportunity(
        "conversation_hr_first",
        "job_hr_signal",
    )

    snapshot = CandidateWebProjection(
        repository,
        store,
        PlatformPluginRegistry(
            builtin_directory=tmp_path / "builtin_plugins",
            community_directory=tmp_path / "community_plugins",
        ),
    ).snapshot()

    signal = snapshot["opportunities"][0]["recruiterActivity"]
    assert signal["activityBucket"] == "today"
    assert signal["freshness"] == "fresh"
    assert signal["replyState"] == "hr_contacted_first"
    assert signal["replyObserved"] is False


def test_candidate_web_server_serves_workspace_and_spa(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.save_profile(
        CandidateProfile(
            display_name="林同学",
            target_roles=["AI Agent 工程师"],
            skills=["Python", "RAG"],
        )
    )
    repository.upsert_opportunity(
        JobOpportunity(
            "job_a",
            company_name="甲公司",
            job_title="AI Agent 工程师",
            jd_text="要求熟悉 Python、RAG 和 Agent 框架。",
        )
    )
    static_root = tmp_path / "dist"
    static_root.mkdir()
    (static_root / "index.html").write_text(
        "<main>candidate workspace</main>",
        encoding="utf-8",
    )

    with CandidateWebServer(
        repository,
        static_root=static_root,
        port=0,
    ) as server:
        host, port = server.address
        with urlopen(f"http://{host}:{port}/api/workspace", timeout=5) as response:
            payload = json.load(response)
        with urlopen(f"http://{host}:{port}/requirements", timeout=5) as response:
            html = response.read().decode("utf-8")
        sync_request = Request(
            f"http://{host}:{port}/api/requirements/sync",
            method="POST",
            data=b"{}",
            headers={
                "Content-Type": "application/json",
                **_candidate_security_headers(
                    f"http://{host}:{port}/api/requirements/sync"
                ),
            },
        )
        with urlopen(sync_request, timeout=5) as response:
            sync_payload = json.load(response)
        master_request = Request(
            f"http://{host}:{port}/api/resumes/master",
            method="POST",
            data=b"{}",
            headers={
                "Content-Type": "application/json",
                **_candidate_security_headers(
                    f"http://{host}:{port}/api/resumes/master"
                ),
            },
        )
        with urlopen(master_request, timeout=5) as response:
            master_payload = json.load(response)
        variant_payload = _post_json(
            f"http://{host}:{port}/api/resumes/variant",
            {"opportunityId": "job_a"},
        )
        variant_revision_id = next(
            item["headRevision"]["revision_id"]
            for item in variant_payload["workspace"]["resumes"]
            if item["document"]["opportunity_id"] == "job_a"
        )
        audit_payload = _post_json(
            f"http://{host}:{port}/api/resumes/{variant_revision_id}/audit",
            {},
        )

    assert payload["workspaceName"] == "AI 求职智能体"
    assert "requirements" in payload
    assert "candidate workspace" in html
    assert sync_payload["result"]["syncedJobs"] == 1
    assert master_payload["revision"]["version"] == 1
    assert master_payload["workspace"]["resumes"]
    assert isinstance(audit_payload["report"]["blocking"], bool)
    assert isinstance(audit_payload["report"]["score"], int)
    assert "unsupportedRequirements" in audit_payload["report"]


def test_candidate_web_server_creates_local_application_draft_only(
    tmp_path,
) -> None:
    repository = _application_draft_ready_repository(tmp_path)
    opportunity_id = "job_application_draft_web"
    original_status = repository.get_opportunity(opportunity_id).status
    static_root = tmp_path / "dist"
    static_root.mkdir()
    (static_root / "index.html").write_text("<main/>", encoding="utf-8")

    with CandidateWebServer(
        repository,
        static_root=static_root,
        port=0,
    ) as server:
        host, port = server.address
        payload = _post_json(
            f"http://{host}:{port}/api/applications/{opportunity_id}/draft",
            {},
        )

    draft = payload["draft"]
    projected_draft = next(
        item
        for item in payload["workspace"]["applicationDrafts"]
        if item["draft_id"] == draft["draft_id"]
    )
    stored = repository.list_application_drafts(opportunity_id)

    assert draft["status"] == "draft"
    assert draft["liveExecutionEnabled"] is False
    assert projected_draft["status"] == "draft"
    assert "content_hash" not in draft
    assert "source_fingerprint" not in draft
    assert "profile_fingerprint" not in projected_draft
    assert "analysis_context_fingerprint" not in projected_draft
    assert len(stored) == 1
    assert stored[0].status == "draft"
    assert repository.get_opportunity(opportunity_id).status == original_status
    assert payload["workspace"]["conversations"] == []
    assert payload["workspace"]["replies"] == []


def test_candidate_web_server_rejects_application_draft_for_missing_job(
    tmp_path,
) -> None:
    repository = _application_draft_ready_repository(tmp_path)
    static_root = tmp_path / "dist"
    static_root.mkdir()
    (static_root / "index.html").write_text("<main/>", encoding="utf-8")

    with CandidateWebServer(
        repository,
        static_root=static_root,
        port=0,
    ) as server:
        host, port = server.address
        with pytest.raises(HTTPError) as error:
            _post_json(
                f"http://{host}:{port}/api/applications/missing_job/draft",
                {},
            )

    assert error.value.code == 404
    assert repository.list_application_drafts() == []


def test_candidate_web_learning_plan_http_workflow(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.save_profile(
        CandidateProfile(
            display_name="学习计划候选人",
            education="本科",
            preferred_employment_types=["全职"],
        )
    )
    repository.upsert_opportunity(
        JobOpportunity(
            "job_learning_web",
            company_name="学习科技",
            job_title="AI应用工程师",
            employment_type="全职",
            jd_text="任职要求：熟悉Docker容器化部署。",
        )
    )
    repository.replace_job_requirements(
        "job_learning_web",
        [
            JobRequirement(
                requirement_id="requirement_learning_web_docker",
                opportunity_id="job_learning_web",
                category="skill",
                canonical_name="Docker",
                requirement_text="熟悉Docker容器化部署",
                importance="required",
                learnability="quick",
                confidence=95,
            )
        ],
    )
    created = LearningPlanService(repository).create_plan(
        opportunity_id="job_learning_web",
        weekly_minutes=90,
        duration_days=7,
    )
    plan_id = created["plan"]["plan_id"]
    task_id = created["tasks"][0]["task_id"]
    static_root = tmp_path / "dist"
    static_root.mkdir()
    (static_root / "index.html").write_text(
        "<main>candidate workspace</main>",
        encoding="utf-8",
    )

    with CandidateWebServer(
        repository,
        static_root=static_root,
        port=0,
    ) as server:
        host, port = server.address
        root = f"http://{host}:{port}"
        with urlopen(f"{root}/api/workspace", timeout=5) as response:
            workspace = json.load(response)

        projected = next(
            item
            for item in workspace["learningPlans"]
            if item["plan"]["plan_id"] == plan_id
        )
        activated = _post_json(
            f"{root}/api/learning/plans/{plan_id}/activate",
            {"expectedVersion": projected["plan"]["revision"]},
        )
        active_task = next(
            item
            for item in activated["plan"]["tasks"]
            if item["task_id"] == task_id
        )
        completed_task = _post_json(
            f"{root}/api/learning/tasks/{task_id}/complete",
            {"expectedVersion": active_task["revision"]},
        )
        completed_plan = _post_json(
            f"{root}/api/learning/plans/{plan_id}/complete",
            {"expectedVersion": activated["plan"]["plan"]["revision"]},
        )

    assert projected["plan"]["status"] == "draft"
    assert activated["plan"]["plan"]["status"] == "active"
    assert active_task["status"] == "active"
    assert completed_task["task"]["status"] == "completed"
    assert completed_task["workspace"]["learningPlans"][0]["tasks"][0][
        "status"
    ] == "completed"
    assert completed_plan["plan"]["plan"]["status"] == "completed"
    assert completed_plan["workspace"]["learningPlans"][0]["plan"][
        "status"
    ] == "completed"


def test_candidate_web_rejects_task_completion_when_plan_is_stale(
    tmp_path,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.save_profile(
        CandidateProfile(
            education="本科",
            preferred_employment_types=["全职"],
        )
    )
    opportunity = JobOpportunity(
        "job_stale_task",
        company_name="学习科技",
        job_title="AI应用工程师",
        employment_type="全职",
        jd_text="任职要求：熟悉Docker。",
    )
    repository.upsert_opportunity(opportunity)
    repository.replace_job_requirements(
        opportunity.opportunity_id,
        [
            JobRequirement(
                requirement_id="requirement_stale_task",
                opportunity_id=opportunity.opportunity_id,
                category="skill",
                canonical_name="Docker",
                requirement_text="熟悉Docker",
                importance="required",
                learnability="quick",
                confidence=95,
            )
        ],
    )
    service = LearningPlanService(repository)
    created = service.create_plan(
        opportunity_id=opportunity.opportunity_id,
        weekly_minutes=90,
        duration_days=7,
    )
    activated = service.activate_plan(
        created["plan"]["plan_id"],
        expected_revision=created["plan"]["revision"],
        actor="user",
    )
    active_task = activated["tasks"][0]
    opportunity.jd_text += " 新增生产可靠性要求。"
    repository.upsert_opportunity(opportunity)
    static_root = tmp_path / "dist"
    static_root.mkdir()
    (static_root / "index.html").write_text("<main/>", encoding="utf-8")

    with CandidateWebServer(
        repository,
        static_root=static_root,
        port=0,
    ) as server:
        host, port = server.address
        with pytest.raises(HTTPError) as error:
            _post_json(
                f"http://{host}:{port}/api/learning/tasks/"
                f"{active_task['task_id']}/complete",
                {"expectedVersion": active_task["revision"]},
            )

    assert error.value.code == 400
    assert service.repository.get_task(active_task["task_id"]).status == "active"


def test_candidate_web_rejects_plan_completion_when_plan_is_stale(
    tmp_path,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.save_profile(
        CandidateProfile(
            education="本科",
            preferred_employment_types=["全职"],
        )
    )
    opportunity = JobOpportunity(
        "job_stale_plan",
        company_name="学习科技",
        job_title="AI应用工程师",
        employment_type="全职",
        jd_text="任职要求：熟悉Docker。",
    )
    repository.upsert_opportunity(opportunity)
    repository.replace_job_requirements(
        opportunity.opportunity_id,
        [
            JobRequirement(
                requirement_id="requirement_stale_plan",
                opportunity_id=opportunity.opportunity_id,
                category="skill",
                canonical_name="Docker",
                requirement_text="熟悉Docker",
                importance="required",
                learnability="quick",
                confidence=95,
            )
        ],
    )
    service = LearningPlanService(repository)
    created = service.create_plan(
        opportunity_id=opportunity.opportunity_id,
        weekly_minutes=90,
        duration_days=7,
    )
    activated = service.activate_plan(
        created["plan"]["plan_id"],
        expected_revision=created["plan"]["revision"],
        actor="user",
    )
    active_task = activated["tasks"][0]
    service.complete_task(
        active_task["task_id"],
        expected_revision=active_task["revision"],
        actor="user",
    )
    opportunity.jd_text += " 新增生产可靠性要求。"
    repository.upsert_opportunity(opportunity)
    static_root = tmp_path / "dist"
    static_root.mkdir()
    (static_root / "index.html").write_text("<main/>", encoding="utf-8")

    with CandidateWebServer(
        repository,
        static_root=static_root,
        port=0,
    ) as server:
        host, port = server.address
        with pytest.raises(HTTPError) as error:
            _post_json(
                f"http://{host}:{port}/api/learning/plans/"
                f"{created['plan']['plan_id']}/complete",
                {"expectedVersion": activated["plan"]["revision"]},
            )

    assert error.value.code == 400
    assert service.repository.get_plan(created["plan"]["plan_id"]).status == "active"


def test_candidate_web_learning_endpoints_hide_other_profile_resources(
    tmp_path,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.save_profile(
        CandidateProfile(
            profile_id="primary",
            display_name="当前候选人",
            education="本科",
            preferred_employment_types=["全职"],
        )
    )
    repository.save_profile(
        CandidateProfile(
            profile_id="other_profile",
            display_name="其他候选人",
            education="本科",
            preferred_employment_types=["全职"],
        )
    )
    repository.upsert_opportunity(
        JobOpportunity(
            "job_other_profile_task",
            company_name="学习科技",
            job_title="AI应用工程师",
            employment_type="全职",
            jd_text="任职要求：熟悉Docker。",
        )
    )
    repository.replace_job_requirements(
        "job_other_profile_task",
        [
            JobRequirement(
                requirement_id="requirement_other_profile_docker",
                opportunity_id="job_other_profile_task",
                category="skill",
                canonical_name="Docker",
                requirement_text="熟悉Docker",
                importance="required",
                learnability="quick",
                confidence=95,
            )
        ],
    )
    service = LearningPlanService(repository)
    foreign_draft = service.create_plan(
        profile_id="other_profile",
        opportunity_id="job_other_profile_task",
        weekly_minutes=90,
        duration_days=7,
    )
    foreign_active = service.create_plan(
        profile_id="other_profile",
        opportunity_id="job_other_profile_task",
        weekly_minutes=90,
        duration_days=7,
    )
    foreign_active = service.activate_plan(
        foreign_active["plan"]["plan_id"],
        expected_revision=foreign_active["plan"]["revision"],
        actor="user",
    )
    foreign_complete = service.create_plan(
        profile_id="other_profile",
        opportunity_id="job_other_profile_task",
        weekly_minutes=90,
        duration_days=7,
    )
    foreign_complete = service.activate_plan(
        foreign_complete["plan"]["plan_id"],
        expected_revision=foreign_complete["plan"]["revision"],
        actor="user",
    )
    service.complete_task(
        foreign_complete["tasks"][0]["task_id"],
        expected_revision=foreign_complete["tasks"][0]["revision"],
        actor="user",
    )
    static_root = tmp_path / "dist"
    static_root.mkdir()
    (static_root / "index.html").write_text("<main/>", encoding="utf-8")

    with CandidateWebServer(
        repository,
        static_root=static_root,
        port=0,
    ) as server:
        host, port = server.address
        root = f"http://{host}:{port}"
        requests = (
            (
                f"{root}/api/learning/plans/"
                f"{foreign_draft['plan']['plan_id']}/activate",
                foreign_draft["plan"]["revision"],
            ),
            (
                f"{root}/api/learning/tasks/"
                f"{foreign_active['tasks'][0]['task_id']}/complete",
                foreign_active["tasks"][0]["revision"],
            ),
            (
                f"{root}/api/learning/plans/"
                f"{foreign_complete['plan']['plan_id']}/complete",
                foreign_complete["plan"]["revision"],
            ),
        )
        status_codes = []
        for url, expected_version in requests:
            with pytest.raises(HTTPError) as error:
                _post_json(url, {"expectedVersion": expected_version})
            status_codes.append(error.value.code)

    assert status_codes == [404, 404, 404]
    assert service.repository.get_plan(
        foreign_draft["plan"]["plan_id"]
    ).status == "draft"
    assert service.repository.get_task(
        foreign_active["tasks"][0]["task_id"]
    ).status == "active"
    assert service.repository.get_plan(
        foreign_complete["plan"]["plan_id"]
    ).status == "active"


def test_candidate_web_server_saves_only_preferences_and_rejects_stale_edit(
    tmp_path,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.save_profile(
        CandidateProfile(
            display_name="Alice",
            education="BSc Automation",
            skills=["Python", "RAG"],
            projects="Verified agent project",
            work_experience="Verified work history",
            target_roles=["AI Engineer"],
            preferred_cities=["Beijing"],
            preferred_industries=["Software"],
            preferred_work_scenarios=["AI-native product development"],
            preferred_company_stages=["Growth"],
            preferred_employment_types=["Full-time"],
            preferred_work_modes=["On-site"],
            acceptable_work_schedules=["Weekends off"],
            salary_min_k=10,
            salary_max_k=30,
            salary_target_min_k=15,
            salary_target_max_k=25,
            career_goal="Build AI products",
            personal_constraints="No long-term relocation",
        )
    )
    repository.upsert_opportunity(
        JobOpportunity(
            "job_salary_refresh",
            company_name="Example Enterprise",
            job_title="AI Engineer",
            salary_text="10-14K·14薪",
            jd_text="Requires Python and reliable agent workflows.",
        )
    )
    static_root = tmp_path / "dist"
    static_root.mkdir()
    (static_root / "index.html").write_text(
        "<main>candidate workspace</main>",
        encoding="utf-8",
    )

    with CandidateWebServer(
        repository,
        static_root=static_root,
        port=0,
    ) as server:
        host, port = server.address
        workspace_url = f"http://{host}:{port}/api/workspace"
        preferences_url = f"http://{host}:{port}/api/profile/preferences"
        security_headers = _candidate_security_headers(preferences_url)
        with urlopen(workspace_url, timeout=5) as response:
            initial_workspace = json.load(response)
        initial_fingerprint = initial_workspace["profile"]["profileFingerprint"]

        non_json_request = Request(
            preferences_url,
            method="POST",
            data=b"{}",
            headers=security_headers,
        )
        with pytest.raises(HTTPError) as media_type_error:
            urlopen(non_json_request, timeout=5)

        preference_request = Request(
            preferences_url,
            method="POST",
            data=json.dumps(
                {
                    "expectedProfileFingerprint": initial_fingerprint,
                    "preferences": {
                        "targetRoles": [
                            " AI Solutions Engineer ",
                            "AI Solutions Engineer",
                        ],
                        "preferredCities": ["Beijing", "Shanghai"],
                        "preferredIndustries": [
                            "Restaurant",
                            "Retail",
                            "Software",
                        ],
                        "preferredWorkScenarios": [
                            "Traditional-industry AI transformation"
                        ],
                        "excludedIndustries": ["Gambling"],
                        "preferredCompanyStages": ["Mature", "Public"],
                        "preferredEmploymentTypes": ["Full-time"],
                        "preferredWorkModes": ["Hybrid"],
                        "acceptableWorkSchedules": ["Weekends off"],
                        "salaryFloorK": 10,
                        "salaryCeilingK": 30,
                        "salaryTargetMinK": 15,
                        "salaryTargetMaxK": 25,
                        "careerGoal": " Help traditional companies adopt AI agents ",
                        "personalConstraints": "Travel up to one week per month",
                    },
                }
            ).encode("utf-8"),
            headers={"Content-Type": "application/json", **security_headers},
        )
        with urlopen(preference_request, timeout=5) as response:
            saved_payload = json.load(response)

        saved_fingerprint = saved_payload["workspace"]["profile"][
            "profileFingerprint"
        ]
        too_long_goal_request = Request(
            preferences_url,
            method="POST",
            data=json.dumps(
                {
                    "expectedProfileFingerprint": saved_fingerprint,
                    "preferences": {"careerGoal": "x" * 2001},
                }
            ).encode("utf-8"),
            headers={"Content-Type": "application/json", **security_headers},
        )
        with pytest.raises(HTTPError) as too_long_goal_error:
            urlopen(too_long_goal_request, timeout=5)

        too_long_constraints_request = Request(
            preferences_url,
            method="POST",
            data=json.dumps(
                {
                    "expectedProfileFingerprint": saved_fingerprint,
                    "preferences": {"personalConstraints": "x" * 2001},
                }
            ).encode("utf-8"),
            headers={"Content-Type": "application/json", **security_headers},
        )
        with pytest.raises(HTTPError) as too_long_constraints_error:
            urlopen(too_long_constraints_request, timeout=5)

        stale_request = Request(
            preferences_url,
            method="POST",
            data=json.dumps(
                {
                    "expectedProfileFingerprint": initial_fingerprint,
                    "preferences": {
                        "targetRoles": ["Stale writer role"],
                        "salaryFloorK": 12,
                    },
                }
            ).encode("utf-8"),
            headers={"Content-Type": "application/json", **security_headers},
        )
        with pytest.raises(HTTPError) as error_info:
            urlopen(stale_request, timeout=5)
        stale_error_payload = json.load(error_info.value)

    current = repository.load_profile()
    saved_profile = saved_payload["workspace"]["profile"]
    assert saved_payload["saved"] is True
    assert saved_payload["assessmentRefresh"]["refreshedCount"] == 1
    assert saved_payload["assessmentRefresh"]["failedCount"] == 0
    assert saved_payload["workspace"]["opportunities"][0]["score"] is not None
    assert saved_profile["targetRoles"] == ["AI Solutions Engineer"]
    assert saved_profile["preferredIndustries"] == [
        "Restaurant",
        "Retail",
        "Software",
    ]
    assert saved_profile["preferredWorkScenarios"] == [
        "Traditional-industry AI transformation"
    ]
    assert saved_profile["preferredCompanyStages"] == ["Mature", "Public"]
    assert saved_profile["preferredEmploymentTypes"] == ["Full-time"]
    assert saved_profile["preferredWorkModes"] == ["Hybrid"]
    assert saved_profile["acceptableWorkSchedules"] == ["Weekends off"]
    assert saved_profile["salaryFloorK"] == 10
    assert saved_profile["salaryCeilingK"] == 30
    assert saved_profile["salaryTargetMinK"] == 15
    assert saved_profile["salaryTargetMaxK"] == 25
    assert (
        saved_profile["careerGoal"]
        == "Help traditional companies adopt AI agents"
    )
    assert (
        saved_profile["personalConstraints"]
        == "Travel up to one week per month"
    )
    assert saved_profile["profileFingerprint"] != initial_fingerprint
    assert current.display_name == "Alice"
    assert current.email == ""
    assert current.phone == ""
    assert current.current_city == ""
    assert current.education == "BSc Automation"
    assert current.skills == ["Python", "RAG"]
    assert current.projects == "Verified agent project"
    assert current.work_experience == "Verified work history"
    assert current.target_roles == ["AI Solutions Engineer"]
    assert current.preferred_cities == ["Beijing", "Shanghai"]
    assert current.excluded_industries == ["Gambling"]
    assert current.preferred_company_stages == ["Mature", "Public"]
    assert current.preferred_employment_types == ["Full-time"]
    assert current.preferred_work_modes == ["Hybrid"]
    assert current.acceptable_work_schedules == ["Weekends off"]
    assert current.salary_min_k == 10
    assert current.salary_max_k == 30
    assert current.salary_target_min_k == 15
    assert current.salary_target_max_k == 25
    assert current.career_goal == "Help traditional companies adopt AI agents"
    assert current.personal_constraints == "Travel up to one week per month"
    assert media_type_error.value.code == 415
    assert too_long_goal_error.value.code == 400
    assert too_long_constraints_error.value.code == 400
    assert error_info.value.code == 409
    assert stale_error_payload["error"]["code"] == "preference_conflict"
