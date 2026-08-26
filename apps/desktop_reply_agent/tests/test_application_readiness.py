from __future__ import annotations

from desktop_reply_agent.application_readiness import ApplicationReadinessService
from desktop_reply_agent.candidate_evidence import CandidateEvidenceService
from desktop_reply_agent.career_analysis import analyze_opportunity
from desktop_reply_agent.career_models import CandidateProfile, JobOpportunity
from desktop_reply_agent.career_store import CareerRepository


def _confirmed_analysis_skill_snapshot(
    repository: CareerRepository,
    skills: list[str],
) -> dict[str, object]:
    service = CandidateEvidenceService(repository)
    draft = service.create_draft(
        evidence_type="project",
        title="岗位匹配能力证据",
        objective="测试只有用户确认的结构化技能证据才能通过岗位匹配门。",
        technical_stack=skills,
        claims=[
            {
                "claim_type": "skill",
                "statement": f"已确认在项目中使用{skill}。",
                "canonical_name": skill,
                "skills": [skill],
                "use_scopes": ["analysis"],
            }
            for skill in skills
        ],
    )
    service.confirm(
        str(draft["record"]["evidence_id"]),
        expected_version=int(draft["record"]["version"]),
    )
    return service.confirmed_snapshot(purpose="analysis")


def test_empty_profile_and_missing_jd_block_application(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    job = JobOpportunity("job_a", company_name="甲公司", job_title="AI工程师")
    repository.upsert_opportunity(job)
    repository.save_assessment(analyze_opportunity(repository.load_profile(), job))

    result = ApplicationReadinessService(repository).evaluate("job_a")

    assert result["draftReady"] is False
    assert result["applicationReady"] is False
    assert result["liveExecutionEnabled"] is False
    assert any(item["id"] == "profile" and item["status"] == "block" for item in result["checks"])


def test_complete_core_data_is_draft_ready_but_requires_resume_and_approval(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    profile = CandidateProfile(
        education="硕士",
        major="自动化",
        target_roles=["AI工程师"],
        preferred_cities=["北京"],
        skills=["Python", "PyTorch", "Agent"],
        projects="机器人项目",
        career_goal="从事具身智能研发",
    )
    repository.save_profile(profile)
    job = JobOpportunity(
        "job_a",
        company_name="甲公司",
        job_title="AI工程师",
        salary_text="18-25K",
        jd_text=(
            "负责使用Python和PyTorch开发Agent智能体，建设模型训练、评测、部署、"
            "监控和数据闭环，并与业务团队完成需求分析和持续优化。" * 2
        ),
        company_stage="成长型企业",
        industry_outlook="AI应用持续增长",
        work_schedule="双休",
        interview_format="线上两轮",
        written_test="无笔试",
        interview_difficulty="中等",
    )
    repository.upsert_opportunity(job)
    candidate_evidence = _confirmed_analysis_skill_snapshot(
        repository,
        ["Python", "PyTorch", "Agent"],
    )
    repository.save_assessment(
        analyze_opportunity(
            profile,
            job,
            candidate_evidence=candidate_evidence,
        )
    )

    result = ApplicationReadinessService(repository).evaluate("job_a")

    assert result["draftReady"] is True
    assert result["applicationReady"] is False
    assert any(
        item["id"] == "score_gate" and item["status"] == "pass"
        for item in result["checks"]
    )
    assert any(item["id"] == "resume_variant" for item in result["checks"])


def test_fresh_graduate_stretch_is_draft_ready_with_score_warning(
    tmp_path,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    profile = CandidateProfile(
        education="本科",
        graduation_year="2026",
        major="自动化",
        target_roles=["AI Agent工程师"],
        preferred_cities=["北京"],
        skills=["Python", "FastAPI", "Agent", "RAG"],
        projects="完成过AI Agent、RAG知识库与自动化工作流项目。",
        work_experience="应届毕业生，0年全职相关工作经验",
        salary_min_k=10,
        career_goal="从事企业AI智能体落地",
    )
    repository.save_profile(profile)
    job = JobOpportunity(
        "fresh_graduate_stretch",
        company_name="成长型企业",
        job_title="AI Agent工程师",
        city="北京",
        salary_text="15-25K",
        jd_text=(
            "本科及以上，全职，1-3年相关工作经验；"
            "负责使用Python和FastAPI开发AI Agent、RAG知识库与自动化工作流，"
            "完成工具调用、任务状态管理、质量评测、自动化测试、Docker部署、"
            "上线监控与持续优化，并与产品和业务团队协作完成需求分析。"
        ),
        company_stage="成长型企业",
        industry_outlook="企业AI应用持续增长",
        work_schedule="双休",
        interview_format="线上两轮",
        written_test="无笔试",
        interview_difficulty="中等",
    )
    repository.upsert_opportunity(job)
    candidate_evidence = _confirmed_analysis_skill_snapshot(
        repository,
        ["Python", "FastAPI", "Agent", "RAG"],
    )
    assessment = analyze_opportunity(
        profile,
        job,
        candidate_evidence=candidate_evidence,
    )
    repository.save_assessment(assessment)

    result = ApplicationReadinessService(repository).evaluate(
        job.opportunity_id
    )
    score_gate = next(
        item for item in result["checks"] if item["id"] == "score_gate"
    )

    assert assessment.application_lane == "stretch"
    assert assessment.application_lane_reasons
    assert assessment.blocking_gaps == []
    assert score_gate["status"] == "warning"
    assert result["draftReady"] is True
    assert result["applicationReady"] is False


def test_internship_is_blocked_when_profile_requires_full_time(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.save_profile(
        CandidateProfile(preferred_employment_types=["全职"])
    )
    repository.upsert_opportunity(
        JobOpportunity(
            "job_a",
            company_name="甲公司",
            job_title="算法实习生",
            jd_text="参与算法模型训练和部署验证。" * 10,
        )
    )

    result = ApplicationReadinessService(repository).evaluate("job_a")

    check = next(item for item in result["checks"] if item["id"] == "employment_type")
    assert check["status"] == "block"
    assert result["draftReady"] is False


def test_broad_outreach_turns_preference_mismatch_into_advisory_warning(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.save_profile(
        CandidateProfile(preferred_employment_types=["全职"])
    )
    repository.upsert_opportunity(
        JobOpportunity(
            "job_a",
            company_name="甲公司",
            job_title="算法实习生",
            jd_text="参与算法模型训练和部署验证。" * 10,
        )
    )

    result = ApplicationReadinessService(repository).evaluate(
        "job_a",
        advisory_only_constraints=True,
    )

    check = next(item for item in result["checks"] if item["id"] == "employment_type")
    assert check["status"] == "warning"
    assert result["advisoryOnlyConstraints"] is True


def test_expired_listing_is_a_draft_and_application_blocker(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.upsert_opportunity(
        JobOpportunity(
            "expired_job",
            company_name="甲公司",
            job_title="AI智能体运营师",
            listing_status="expired",
            listing_status_reason="页面显示该职位已失效",
        )
    )

    result = ApplicationReadinessService(repository).evaluate("expired_job")
    check = next(item for item in result["checks"] if item["id"] == "listing_status")

    assert check["status"] == "block"
    assert "已失效" in check["detail"]
    assert result["draftReady"] is False
    assert result["applicationReady"] is False
