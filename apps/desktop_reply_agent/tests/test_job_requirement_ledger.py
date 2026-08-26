from __future__ import annotations

from desktop_reply_agent.assessment_freshness import assessment_freshness
from desktop_reply_agent.career_analysis import analyze_opportunity
from desktop_reply_agent.career_models import (
    CandidateProfile,
    JobOpportunity,
    JobRequirement,
)
from desktop_reply_agent.career_store import CareerRepository
from desktop_reply_agent.job_requirement_ledger import (
    JobRequirementLedgerService,
    extract_job_requirements,
)


JD_TEXT = """
岗位职责：
1. 负责基于Python开发Agent智能体，搭建RAG知识库和评测流程。
2. 参与Docker容器化部署和Linux环境问题定位。
任职要求：
1. 本科及以上学历，自动化、计算机相关专业。
2. 熟悉Python、SQL和Git，有ROS机器人项目经验者优先。
3. 具备2年以上软件开发经验，可接受少量出差。
"""


def test_extracts_structured_requirements_and_responsibilities() -> None:
    opportunity = JobOpportunity(
        "job_a",
        company_name="未来科技",
        job_title="机器人Agent工程师",
        jd_text=JD_TEXT,
        employment_type="全职",
    )

    requirements = extract_job_requirements(opportunity)
    skills = {item.canonical_name: item for item in requirements if item.category == "skill"}
    categories = {item.category for item in requirements}

    assert {"Python", "Agent", "RAG", "Docker", "Linux", "SQL", "Git", "ROS"} <= set(skills)
    assert skills["ROS"].importance == "preferred"
    assert skills["Docker"].learnability == "quick"
    assert {"responsibility", "education", "experience", "work_condition"} <= categories


def test_extracts_power_domain_knowledge_from_industry_responsibility() -> None:
    opportunity = JobOpportunity(
        "job_power_agent",
        company_name="电力数字化公司",
        job_title="AI应用开发工程师",
        jd_text=(
            "岗位职责：负责智能体产品全流程开发，从电力业务需求分析、"
            "技术方案设计到实现落地，并满足电力行业安全性和稳定性要求。"
        ),
        employment_type="全职",
    )

    skills = {
        item.canonical_name: item
        for item in extract_job_requirements(opportunity)
        if item.category == "skill"
    }

    assert "电力行业基础" in skills
    assert skills["电力行业基础"].learnability == "medium"
    assert "电力业务需求分析" in skills["电力行业基础"].requirement_text


def test_company_industry_description_alone_is_not_a_power_skill_requirement() -> None:
    opportunity = JobOpportunity(
        "job_power_company_intro",
        company_name="能源软件公司",
        job_title="行政专员",
        jd_text=(
            "公司简介：长期服务电力行业和电气装备企业。"
            "岗位职责：负责会议安排和行政资料整理。"
        ),
        employment_type="全职",
    )

    skill_names = {
        item.canonical_name
        for item in extract_job_requirements(opportunity)
        if item.category == "skill"
    }

    assert "电力行业基础" not in skill_names


def test_qualification_sentence_is_not_misclassified_as_responsibility() -> None:
    opportunity = JobOpportunity(
        "job_qualification_filter",
        company_name="甲公司",
        job_title="Linux开发工程师",
        jd_text=(
            "任职要求：相关专业本科，具备Linux软件开发经验。"
            "岗位职责：负责搭建Agent工作流并维护生产服务。"
        ),
        employment_type="全职",
    )

    responsibilities = [
        item.requirement_text
        for item in extract_job_requirements(opportunity)
        if item.category == "responsibility"
    ]

    assert responsibilities == [
        "岗位职责：负责搭建Agent工作流并维护生产服务"
    ]


def test_extracts_non_technical_ai_transformation_qualification_gates() -> None:
    opportunity = JobOpportunity(
        "job_ai_transformation_lead",
        company_name="餐饮连锁企业",
        job_title="AI负责人（企业智能化改革）",
        jd_text=(
            "任职要求：1. 1998年以后出生，理工科背景优先。"
            "2. 有编码能力，真实使用过AI工具。"
            "3. 能拆解复杂问题并清晰表达。"
            "4. 项目经历远大于学校学历。"
        ),
        employment_type="全职",
    )

    requirements = extract_job_requirements(opportunity)
    by_name = {item.canonical_name: item for item in requirements}

    assert {
        "出生年份要求",
        "理工科背景",
        "编码能力",
        "AI工具实操",
        "问题拆解与逻辑表达",
        "项目经历",
    } <= set(by_name)
    assert by_name["出生年份要求"].learnability == "constraint"
    assert by_name["理工科背景"].importance == "preferred"
    assert by_name["项目经历"].category == "experience"


def test_responsibility_statistics_normalize_synonyms_and_deduplicate_jobs(
    tmp_path,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    service = JobRequirementLedgerService(repository)
    jobs = (
        (
            "job_a",
            "甲公司",
            "岗位职责：负责搭建多智能体工作流和RAG企业知识库，"
            "建设Agent评测流程。",
        ),
        (
            "job_b",
            "乙公司",
            "岗位职责：主导Agent工具调用编排与知识库检索优化；"
            "负责模型评测与回归集建设。",
        ),
    )
    for job_id, company, jd_text in jobs:
        repository.upsert_opportunity(
            JobOpportunity(
                job_id,
                company_name=company,
                job_title="AI应用工程师",
                jd_text=jd_text,
                employment_type="全职",
            )
        )
        service.sync_opportunity(job_id)

    report = service.learning_gap_report()
    themes = {
        item["themeCode"]: item
        for item in report["responsibilityStatistics"]
    }

    assert themes["agent_workflow_engineering"]["jobCount"] == 2
    assert themes["rag_knowledge_engineering"]["jobCount"] == 2
    assert themes["evaluation_quality_iteration"]["jobCount"] == 2
    assert themes["agent_workflow_engineering"]["companyCount"] == 2
    assert themes["agent_workflow_engineering"]["jobFrequencyScore"] == 100
    assert report["commonResponsibilities"] == report[
        "responsibilityStatistics"
    ]
    assert report["statisticsMeta"]["responsibilityJobCount"] == 2
    assert (
        report["statisticsMeta"]["responsibilityCoveragePercent"]
        == 100
    )


def test_responsibility_report_filters_historical_qualification_pollution(
    tmp_path,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.upsert_opportunity(
        JobOpportunity(
            "job_legacy_pollution",
            company_name="旧数据公司",
            job_title="Linux工程师",
            jd_text="任职要求：具备Linux软件开发经验。",
            employment_type="全职",
        )
    )
    repository.replace_job_requirements(
        "job_legacy_pollution",
        [
            JobRequirement(
                requirement_id="legacy_polluted_responsibility",
                opportunity_id="job_legacy_pollution",
                category="responsibility",
                canonical_name="任职要求",
                requirement_text="任职要求：相关专业本科，具备Linux软件开发经验",
                importance="required",
                learnability="unknown",
                source_kind="jd",
                confidence=80,
            )
        ],
        source_kind="jd",
    )

    report = JobRequirementLedgerService(repository).learning_gap_report()

    assert report["responsibilityStatistics"] == []
    assert report["statisticsMeta"]["responsibilityJobCount"] == 0
    assert report["statisticsMeta"]["totalResponsibilityCount"] == 0


def test_sync_persists_requirements_and_materializes_work_content(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    opportunity = JobOpportunity(
        "job_a",
        company_name="未来科技",
        job_title="机器人Agent工程师",
        jd_text=JD_TEXT,
        employment_type="全职",
    )
    repository.upsert_opportunity(opportunity)
    repository.save_assessment(analyze_opportunity(repository.load_profile(), opportunity))

    result = JobRequirementLedgerService(repository).sync_opportunity("job_a")
    stored = repository.get_opportunity("job_a")
    requirements = repository.list_job_requirements("job_a")

    assert result["requirementCount"] == len(requirements)
    assert stored is not None
    assert "负责基于Python开发Agent智能体" in stored.role_responsibilities
    assert any(item.category == "education" for item in requirements)


def test_learning_gap_report_prioritizes_quick_missing_skills(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.save_profile(
        CandidateProfile(
            education="本科",
            major="自动化",
            skills=["Python"],
            projects="使用Python完成控制系统数据分析。",
            preferred_employment_types=["全职"],
        )
    )
    for job_id, company in (("job_a", "甲公司"), ("job_b", "乙公司")):
        opportunity = JobOpportunity(
            job_id,
            company_name=company,
            job_title="Agent工程师",
            jd_text=JD_TEXT,
            employment_type="全职",
        )
        repository.upsert_opportunity(opportunity)
        repository.save_assessment(analyze_opportunity(repository.load_profile(), opportunity))
        JobRequirementLedgerService(repository).sync_opportunity(job_id)

    report = JobRequirementLedgerService(repository).learning_gap_report()
    quick_skills = {item["skill"]: item for item in report["recommendedNow"]}

    assert "Python" not in quick_skills
    assert {"Docker", "RAG", "Agent", "SQL", "Git"} <= set(quick_skills)
    assert quick_skills["Docker"]["jobCount"] == 2
    assert report["jobsWithStructuredRequirements"] == 2
    assert all(item["skill"] != "C++" for item in report["mediumTerm"])
    assert all("本科及以上" not in item["requirement"] for item in report["hardConstraints"])


def test_skill_statistics_keep_covered_skills_and_deduplicate_each_job(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.save_profile(
        CandidateProfile(
            education="本科",
            skills=["Python"],
            preferred_employment_types=["全职"],
        )
    )
    service = JobRequirementLedgerService(repository)
    for job_id, company in (("job_a", "甲公司"), ("job_b", "乙公司")):
        opportunity = JobOpportunity(
            job_id,
            company_name=company,
            job_title="AI应用工程师",
            employment_type="全职",
            jd_text=(
                "任职要求：熟悉Python、Python和Docker；"
                "岗位职责：使用Python完成Docker容器化交付。"
            ),
        )
        repository.upsert_opportunity(opportunity)
        repository.save_assessment(
            analyze_opportunity(repository.load_profile(), opportunity)
        )
        service.sync_opportunity(job_id)

    report = service.learning_gap_report()
    statistics = {item["skill"]: item for item in report["skillStatistics"]}
    reported_gaps = {
        item["skill"]
        for bucket in ("recommendedNow", "mediumTerm", "longTerm")
        for item in report[bucket]
    }
    python = statistics["Python"]
    docker = statistics["Docker"]

    assert python["jobCount"] == 2
    assert python["companyCount"] == 2
    assert python["opportunityIds"] == ["job_a", "job_b"]
    assert python["candidateCoverageState"] == "declared"
    assert python["evidenceState"] == "profile_mentioned"
    assert docker["candidateCoverageState"] == "gap"
    assert docker["evidenceState"] == "missing"
    assert python["marketImportanceScore"] == docker["marketImportanceScore"]
    assert (
        docker["personalLearningPriorityScore"]
        > python["personalLearningPriorityScore"]
    )
    assert "Python" not in reported_gaps
    assert "Docker" in reported_gaps
    assert (
        report["statisticsMeta"]["marketImportanceFormula"]
        == "岗位频次55% + 公司频次15% + 要求强度30%"
    )


def test_go_or_python_is_satisfied_when_profile_has_python(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.save_profile(
        CandidateProfile(
            education="本科",
            skills=["Python"],
            preferred_employment_types=["全职"],
        )
    )
    opportunity = JobOpportunity(
        "job_go",
        company_name="甲公司",
        job_title="后端工程师",
        employment_type="全职",
        jd_text="任职要求：掌握Go或Python，熟悉Docker和Linux。",
    )
    repository.upsert_opportunity(opportunity)
    repository.save_assessment(analyze_opportunity(repository.load_profile(), opportunity))
    JobRequirementLedgerService(repository).sync_opportunity("job_go")

    report = JobRequirementLedgerService(repository).learning_gap_report()
    reported = {
        item["skill"]
        for bucket in ("recommendedNow", "mediumTerm", "longTerm")
        for item in report[bucket]
    }

    assert "Go" not in reported
    assert {"Docker", "Linux"} <= reported


def test_unsatisfied_one_of_frameworks_is_one_learning_gap(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.save_profile(
        CandidateProfile(
            education="本科",
            preferred_employment_types=["全职"],
        )
    )
    opportunity = JobOpportunity(
        "job_framework_choice",
        company_name="乙公司",
        job_title="机器学习工程师",
        employment_type="全职",
        jd_text="任职要求：熟悉PyTorch/TensorFlow/Scikit-learn之一。",
    )
    repository.upsert_opportunity(opportunity)
    repository.save_assessment(
        analyze_opportunity(repository.load_profile(), opportunity)
    )
    synced = JobRequirementLedgerService(repository).sync_opportunity(
        "job_framework_choice"
    )

    report = JobRequirementLedgerService(repository).learning_gap_report()
    reported = {
        item["skill"]: item
        for bucket in ("recommendedNow", "mediumTerm", "longTerm")
        for item in report[bucket]
    }

    assert {
        "PyTorch",
        "TensorFlow",
        "Scikit-learn",
    } <= {
        item["canonical_name"]
        for item in synced["requirements"]
        if item["category"] == "skill"
    }
    assert "PyTorch / TensorFlow / Scikit-learn（任选其一）" in reported
    assert not {"PyTorch", "TensorFlow", "Scikit-learn"} & set(reported)
    assert (
        reported["PyTorch / TensorFlow / Scikit-learn（任选其一）"][
            "jobCount"
        ]
        == 1
    )


def test_unsatisfied_language_choice_includes_csharp_as_one_gap(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.save_profile(
        CandidateProfile(
            education="本科",
            preferred_employment_types=["全职"],
        )
    )
    opportunity = JobOpportunity(
        "job_language_choice",
        company_name="丙公司",
        job_title="智能体工程师",
        employment_type="全职",
        jd_text="任职要求：另掌握C++、Java或C#之一。",
    )
    repository.upsert_opportunity(opportunity)
    repository.save_assessment(
        analyze_opportunity(repository.load_profile(), opportunity)
    )
    JobRequirementLedgerService(repository).sync_opportunity(
        "job_language_choice"
    )

    report = JobRequirementLedgerService(repository).learning_gap_report()
    reported = {
        item["skill"]
        for bucket in ("recommendedNow", "mediumTerm", "longTerm")
        for item in report[bucket]
    }

    assert "C++ / Java / C#（任选其一）" in reported
    assert not {"C++", "Java", "C#"} & reported


def test_direction_report_is_traceable_and_excludes_stale_jobs(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.save_profile(
        CandidateProfile(
            education="本科",
            preferred_employment_types=["全职"],
        )
    )
    for job_id, company, stale in (
        ("job_current", "当前公司", False),
        ("job_stale", "过期公司", True),
    ):
        opportunity = JobOpportunity(
            job_id,
            company_name=company,
            job_title="AI应用工程师",
            employment_type="全职",
            jd_text=JD_TEXT,
            expires_at="2000-01-01T00:00:00+00:00" if stale else "",
            search_direction_ids=["ai_software"],
            search_directions=["AI应用与软件工程"],
        )
        repository.upsert_opportunity(opportunity)
        repository.save_assessment(
            analyze_opportunity(repository.load_profile(), opportunity)
        )
        JobRequirementLedgerService(repository).sync_opportunity(job_id)

    report = JobRequirementLedgerService(repository).learning_gap_report(
        direction_id="ai_software"
    )
    gaps = {
        item["skill"]: item
        for bucket in ("recommendedNow", "mediumTerm", "longTerm")
        for item in report[bucket]
    }

    assert report["direction"] == "AI应用与软件工程"
    assert report["analyzedFullTimeJobs"] == 1
    assert gaps["Docker"]["jobCount"] == 1
    assert gaps["Docker"]["companies"] == ["当前公司"]
    assert gaps["Docker"]["jobFrequencyScore"] == 100
    assert len(gaps["Docker"]["likelyInterviewQuestions"]) == 3


def test_hr_messages_merge_with_jd_requirements_and_keep_source(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.save_profile(
        CandidateProfile(
            education="本科",
            major="自动化",
            work_experience="2年软件开发经验",
            skills=[
                "Python",
                "Agent",
                "RAG",
                "Docker",
                "Linux",
                "SQL",
                "Git",
                "ROS",
                "英语",
            ],
        )
    )
    opportunity = JobOpportunity(
        "job_hr",
        company_name="沟通科技",
        job_title="AI应用工程师",
        employment_type="全职",
        jd_text=JD_TEXT,
    )
    repository.upsert_opportunity(opportunity)
    service = JobRequirementLedgerService(repository)
    service.sync_opportunity("job_hr")
    before = repository.get_assessment("job_hr")
    assert before is not None

    first = service.record_hr_message(
        "job_hr",
        "HR补充：需要熟悉Kubernetes和英语，并能接受少量出差。",
    )
    second = service.record_hr_message(
        "job_hr",
        "面试前请再准备Git协作和故障回滚案例。",
    )
    requirements = repository.list_job_requirements("job_hr")
    hr_requirements = [
        item for item in requirements if item.source_kind == "hr_chat"
    ]
    after = repository.get_assessment("job_hr")

    assert first["newRequirementCount"] >= 3
    assert second["totalHrRequirementCount"] > first["totalHrRequirementCount"]
    assert {"Kubernetes", "英语", "Git"} <= {
        item.canonical_name for item in hr_requirements
    }
    assert sum(
        item.canonical_name == "HR补充原话" for item in hr_requirements
    ) == 2
    assert any(item.source_kind == "jd" for item in requirements)
    assert after is not None
    assert "Kubernetes" not in before.blocking_gaps
    # A missing technical skill is preserved for interview preparation and
    # evidence compensation; it is not promoted to a hard application blocker.
    assert "Kubernetes" not in after.blocking_gaps
    assert "Kubernetes" in after.interview_focus
    assert after.fit_score < before.fit_score
    assert after.input_fingerprint != before.input_fingerprint
    assert assessment_freshness(repository, "job_hr")["current"] is True
