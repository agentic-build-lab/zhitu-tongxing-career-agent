from __future__ import annotations

import json

import pytest

from browser_companion_native_host.codex_cli import build_parser, execute, main
from desktop_reply_agent.career_models import CandidateProfile, JobOpportunity
from desktop_reply_agent.career_analysis import analyze_opportunity
from desktop_reply_agent.career_store import CareerRepository


def _paths(tmp_path) -> list[str]:
    return [
        "--browser-database",
        str(tmp_path / "bridge.sqlite3"),
        "--career-database",
        str(tmp_path / "career.sqlite3"),
    ]


def test_doctor_reports_offline_and_live_send_disabled(tmp_path) -> None:
    args = build_parser().parse_args([*_paths(tmp_path), "doctor"])

    result = execute(args)

    assert result["offline"] is True
    assert result["authRequired"] is False
    assert result["liveSendEnabled"] is False


def test_diagnostics_command_accepts_only_a_bundle_name(tmp_path) -> None:
    args = build_parser().parse_args(
        [*_paths(tmp_path), "diagnostics", "create", "--name", "support.zip"]
    )

    assert args.diagnostics_command == "create"
    assert args.name == "support.zip"
    assert not hasattr(args, "output")


def test_codex_cli_exposes_codex_first_status_and_context(tmp_path) -> None:
    parser = build_parser()
    paths = _paths(tmp_path)
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.save_profile(CandidateProfile(major="自动化", skills=["Python"]))
    repository.upsert_opportunity(
        JobOpportunity("job_codex", company_name="未来工业", job_title="控制工程师")
    )

    status = execute(parser.parse_args([*paths, "codex", "status"]))
    context = execute(
        parser.parse_args(
            [
                *paths,
                "codex",
                "context",
                "--opportunity",
                "job_codex",
                "--purpose",
                "job_analysis",
            ]
        )
    )

    assert status["primaryReasoner"] == "codex"
    assert status["fallbackReasoners"] == ["deepseek", "zhipu"]
    assert status["liveExternalWritesEnabled"] is False
    assert context["candidateProfile"]["major"] == "自动化"
    assert context["opportunity"]["opportunity_id"] == "job_codex"
    assert context["contextPurpose"] == "job_analysis"
    assert set(context["candidateEvidence"]) == {"analysis"}
    assert context["decisionDossier"]["safety"]["readOnly"] is True


def test_codex_cli_reads_unified_decision_dossier(tmp_path) -> None:
    parser = build_parser()
    paths = _paths(tmp_path)
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.upsert_opportunity(
        JobOpportunity("job_dossier", company_name="甲公司", job_title="工程师")
    )

    result = execute(
        parser.parse_args([*paths, "codex", "dossier", "job_dossier"])
    )

    assert result["opportunity"]["opportunityId"] == "job_dossier"
    assert result["dossierFingerprint"]
    assert result["safety"]["liveExternalWritesEnabled"] is False


def test_codex_cli_plans_and_seeds_portfolio_without_job_id(tmp_path) -> None:
    parser = build_parser()
    paths = _paths(tmp_path)
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.save_profile(
        CandidateProfile(
            education="本科",
            major="自动化",
            target_roles=["AI Agent工程师"],
            preferred_cities=["北京"],
            skills=["Python", "FastAPI"],
            projects="实现过带任务队列、审计和浏览器采集的AI职业代理。",
            career_goal="从事AI Agent与自动化工作流研发",
        )
    )
    repository.upsert_opportunity(
        JobOpportunity(
            "job_portfolio",
            company_name="组合规划科技",
            job_title="AI Agent工程师",
            city="北京",
            employment_type="全职",
            source_url="https://example.com/jobs/portfolio",
            jd_text=(
                "负责企业AI Agent与自动化工作流开发，使用Python和FastAPI建设工具接口，"
                "实现RAG检索、任务状态管理、质量评测、自动化测试与Docker部署，"
                "需要与产品和业务团队协作完成需求分析、上线监控及持续优化。"
            ),
        )
    )

    plan = execute(
        parser.parse_args(
            [*paths, "codex", "workflow", "portfolio-plan", "--limit", "5"]
        )
    )
    seeded = execute(
        parser.parse_args(
            [
                *paths,
                "codex",
                "workflow",
                "seed-portfolio-next",
                "--limit",
                "5",
            ]
        )
    )

    assert plan["selected"]["opportunityId"] == "job_portfolio"
    assert plan["selected"]["nextWorkType"] == "requirements_sync"
    assert seeded["created"] is True
    assert seeded["workItem"]["opportunity_id"] == "job_portfolio"
    assert seeded["workItem"]["input_payload"]["selectionSource"] == "portfolio"
    assert seeded["workItem"]["risk_level"] == "read"


def test_cli_records_sourced_job_details_without_identity_mutation(tmp_path) -> None:
    parser = build_parser()
    paths = _paths(tmp_path)
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.upsert_opportunity(
        JobOpportunity(
            "job_detail",
            company_name="甲公司",
            job_title="Agent工程师",
            source_external_id="stable-external-id",
        )
    )

    result = execute(
        parser.parse_args(
            [
                *paths,
                "jobs",
                "record-details",
                "job_detail",
                "--jd-text",
                (
                        "负责AI Agent工作流、MCP工具、RAG检索、质量评测和Docker部署，"
                        "建设任务恢复、安全审计和人工审批能力，要求熟悉Python与FastAPI，"
                        "具备自动化测试、可观测性和跨团队交付经验。"
                ),
                "--responsibilities",
                "负责Agent工作流及工具接口。",
                "--source-url",
                "https://careers.example.com/jobs/detail",
                "--source-title",
                "企业招聘官网岗位详情",
                "--captured-at",
                "2026-07-13T12:00:00+00:00",
                "--source-type",
                "company_official",
            ]
        )
    )

    saved = repository.get_opportunity("job_detail")
    assert result["identityFieldsChanged"] is False
    assert result["dataQualityState"] == "qualified"
    assert saved is not None
    assert saved.company_name == "甲公司"
    assert saved.job_title == "Agent工程师"
    assert saved.source_external_id == "stable-external-id"
    assert saved.source_title == "企业招聘官网岗位详情"


def test_codex_cli_queue_round_trip(tmp_path) -> None:
    parser = build_parser()
    paths = _paths(tmp_path)
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.upsert_opportunity(
        JobOpportunity(
            "job_codex",
            company_name="未来工业",
            job_title="控制工程师",
            jd_text=(
                "负责控制系统设计、Python数据分析、现场设备联调和控制策略优化，"
                "参与需求评审、自动化测试、故障定位、交付复盘与技术文档建设；"
                "要求具备自动控制基础，并能用可复现项目说明解决问题的过程。"
            ),
        )
    )
    enqueue = execute(
        parser.parse_args(
            [
                *paths,
                "codex",
                "work",
                "enqueue",
                "--type",
                "job_analysis",
                "--opportunity",
                "job_codex",
                "--input-json",
                '{"focus":"岗位匹配"}',
            ]
        )
    )

    claimed = execute(
        parser.parse_args([*paths, "codex", "work", "next", "--actor", "codex"])
    )
    artifact = execute(
        parser.parse_args(
            [
                *paths,
                "codex",
                "artifact",
                "submit",
                enqueue["workItem"]["work_item_id"],
                "--actor",
                "codex",
                "--claim-token",
                claimed["claimToken"],
                "--type",
                "job_analysis",
                "--content-json",
                (
                    '{"evidenceIds":["jd:job_codex"],"assessment":{'
                    '"total_score":80,"fit_score":84,"salary_score":70,'
                    '"company_score":72,"competition_score":78,'
                    '"long_term_score":86,"recommendation":"继续研究"}}'
                ),
            ]
        )
    )
    completed = execute(
        parser.parse_args(
            [
                *paths,
                "codex",
                "work",
                "complete",
                enqueue["workItem"]["work_item_id"],
                "--actor",
                "codex",
                "--claim-token",
                claimed["claimToken"],
                "--result-json",
                '{"recommendation":"继续研究"}',
            ]
        )
    )

    assert claimed["context"]["opportunity"]["company_name"] == "未来工业"
    assert artifact["mirroredAssessmentOpportunityId"] == "job_codex"
    assert completed["status"] == "completed"
    assert completed["result_payload"]["recommendation"] == "继续研究"


def test_cli_enqueues_only_dry_run_and_reads_it_by_id(tmp_path) -> None:
    parser = build_parser()
    enqueue = parser.parse_args(
        [
            *_paths(tmp_path),
            "actions",
            "enqueue-dry-run",
            "--conversation",
            "codex-test",
            "--recipient",
            "虚构HR",
            "--message",
            "只做模拟预检。",
        ]
    )
    created = execute(enqueue)
    get_action = parser.parse_args(
        [*_paths(tmp_path), "actions", "get", created["id"]]
    )

    stored = execute(get_action)

    assert stored["mode"] == "dry_run"
    assert stored["status"] == "pending"


def test_json_error_is_machine_readable(tmp_path, capsys) -> None:
    exit_code = main(
        [
            "--json",
            *_paths(tmp_path),
            "actions",
            "get",
            "missing-action",
        ]
    )
    payload = json.loads(capsys.readouterr().out)

    assert exit_code == 1
    assert payload["ok"] is False
    assert payload["meta"]["liveSendEnabled"] is False


def test_sync_browser_imports_jobs_and_is_idempotent(tmp_path) -> None:
    parser = build_parser()
    paths = _paths(tmp_path)
    browser_database = tmp_path / "bridge.sqlite3"
    from browser_companion_native_host.action_store import BrowserActionStore

    store = BrowserActionStore(browser_database)
    store.record_event(
        "page_snapshot",
        "boss_jobs",
        {
            "platformId": "boss_jobs",
            "pageUrl": "https://www.zhipin.com/beijing/",
            "pageType": "BOSS页面",
            "observedAt": "2026-07-12T08:00:00+00:00",
            "jobs": [
                {
                    "title": "AI应用工程师",
                    "company": "未来智能",
                    "companyUrl": "https://www.zhipin.com/gongsi/future-ai.html?ka=job",
                    "city": "北京",
                    "salary": "20-30K",
                    "detailUrl": "https://www.zhipin.com/job_detail/example123.html",
                },
                {
                    "title": "缺公司岗位",
                    "company": "",
                    "detailUrl": "https://www.zhipin.com/job_detail/incomplete.html",
                },
            ],
        },
    )
    store.record_event(
        "page_snapshot",
        "boss_jobs",
        {
            "platformId": "boss_jobs",
            "pageUrl": "https://www.zhipin.com/web/geek/chat",
            "pageType": "沟通列表",
            "jobs": [],
        },
    )
    sync = parser.parse_args([*paths, "jobs", "sync-browser"])

    first = execute(sync)
    second = execute(sync)
    listed = execute(parser.parse_args([*paths, "jobs", "list"]))

    assert first["created"] == 1
    assert first["skipped"] == 1
    assert second["created"] == 0
    assert second["updated"] == 0
    assert len(listed) == 1
    assert listed[0]["companyName"] == "未来智能"
    assert listed[0]["companyIdentityKey"] == "zhipin.com/gongsi/future-ai.html"
    assert listed[0]["companyIdentitySource"] == "platform_company_url"


def test_import_json_adds_sourced_jobs_and_extracts_requirements(tmp_path) -> None:
    parser = build_parser()
    paths = _paths(tmp_path)
    source = tmp_path / "public_jobs.json"
    source.write_text(
        json.dumps(
            {
                "jobs": [
                    {
                        "external_id": "public_agent_1",
                        "source": "公开招聘网页",
                        "company_name": "未来智能",
                        "company_url": "https://jobs.example.com/companies/future-ai",
                        "job_title": "AI Agent工程师",
                        "city": "北京",
                        "salary_text": "15-25K",
                        "detail_url": "https://example.com/jobs/agent-1",
                        "employment_type": "全职",
                        "jd_text": (
                            "负责RAG和Agent工作流开发，要求掌握Python、FastAPI、Docker和Linux。"
                            "负责知识库检索评测、工具调用可靠性、服务监控、自动化测试与部署文档，"
                            "需要和产品及业务团队共同梳理需求并持续优化Agent效果。"
                        ),
                    }
                ]
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    result = execute(
        parser.parse_args([*paths, "jobs", "import-json", "--input", str(source)])
    )
    repository = CareerRepository(tmp_path / "career.sqlite3")
    requirements = repository.list_job_requirements(result["opportunity_ids"][0])
    opportunity = repository.get_opportunity(result["opportunity_ids"][0])

    assert result["created"] == 1
    assert opportunity is not None
    assert opportunity.company_identity_key == "jobs.example.com/companies/future-ai"
    assert opportunity.company_identity_source == "platform_company_url"
    assert {item.canonical_name for item in requirements} >= {
        "Python",
        "FastAPI",
        "Docker",
        "Linux",
    }


def test_profile_status_reports_missing_fields(tmp_path) -> None:
    parser = build_parser()
    status = execute(parser.parse_args([*_paths(tmp_path), "profile", "status"]))

    assert status["complete"] is False
    assert "skills" in status["missingFields"]


def test_profile_strategy_uses_evidence_strength(tmp_path) -> None:
    parser = build_parser()
    result = execute(parser.parse_args([*_paths(tmp_path), "profile", "strategy"]))

    assert result["recommended_mode"] == "conversion_first"
    assert result["weights"]["fit"] == 50


def test_profile_draft_does_not_save_profile(tmp_path) -> None:
    parser = build_parser()
    paths = _paths(tmp_path)
    resume = tmp_path / "resume.txt"
    resume.write_text(
        "学历：硕士\n专业：自动化\n技能：Python、PyTorch",
        encoding="utf-8",
    )

    draft = execute(
        parser.parse_args(
            [*paths, "profile", "draft", "--input", str(resume)]
        )
    )
    stored = CareerRepository(tmp_path / "career.sqlite3").load_profile()

    assert draft["profile"]["education"] == "硕士"
    assert draft["saved"] is False
    assert stored.education == ""


def test_research_record_is_exposed_through_cli(tmp_path) -> None:
    parser = build_parser()
    paths = _paths(tmp_path)
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.upsert_opportunity(
        JobOpportunity("job_a", company_name="未来智能", job_title="AI工程师")
    )
    record = parser.parse_args(
        [
            *paths,
            "research",
            "record",
            "job_a",
            "--category",
            "company_stage",
            "--source-url",
            "https://example.com/company",
            "--source-title",
            "公司公开信息",
            "--summary",
            "公司处于成长期。",
            "--confidence",
            "80",
            "--stance",
            "positive",
        ]
    )

    result = execute(record)
    plan = execute(
        parser.parse_args([*paths, "research", "plan", "job_a"])
    )

    assert result["evidence"]["category"] == "company_stage"
    assert plan["evidenceCount"] == 1


def test_research_next_company_and_candidate_brief_are_exposed_through_cli(tmp_path) -> None:
    parser = build_parser()
    paths = _paths(tmp_path)
    repository = CareerRepository(tmp_path / "career.sqlite3")
    profile = CandidateProfile(
        education="本科",
        preferred_cities=["北京"],
        preferred_employment_types=["全职"],
        skills=["Python"],
    )
    repository.save_profile(profile)
    job = JobOpportunity(
        "job_batch",
        company_name="未来智能",
        job_title="AI工程师",
        city="上海",
        salary_text="20-30K",
        employment_type="全职",
    )
    repository.upsert_opportunity(job)
    repository.save_assessment(analyze_opportunity(profile, job))

    result = execute(
        parser.parse_args([*paths, "research", "next-company"])
    )

    assert result["selected"]["company"]["companyName"] == "未来智能"
    assert result["selected"]["jobResearch"][0]["opportunityId"] == "job_batch"
    assert result["selectionPolicy"]["executionMode"] == "单公司串行"

    brief = execute(
        parser.parse_args(
            [*paths, "research", "candidate-brief", "job_batch"]
        )
    )
    assert brief["opportunityId"] == "job_batch"
    assert brief["modelRules"]


def test_broad_discovery_plan_is_exposed_through_cli(tmp_path) -> None:
    parser = build_parser()
    paths = _paths(tmp_path)
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.save_profile(
        CandidateProfile(
            education="本科",
            major="自动化",
            preferred_cities=["北京"],
        )
    )

    result = execute(
        parser.parse_args([*paths, "jobs", "discovery-plan", "--limit", "12"])
    )

    assert len(result["tasks"]) == 12
    assert any(
        task["direction"] == "传统与垂直行业 AI 智能体化"
        for task in result["tasks"]
    )
    assert result["executionPolicy"]["companyResearch"] == "发现后仍按单公司串行尽调"


def test_sync_detail_updates_existing_job_jd_without_navigation(tmp_path) -> None:
    parser = build_parser()
    paths = _paths(tmp_path)
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.upsert_opportunity(
        JobOpportunity(
            "job_existing",
            company_name="未来智能",
            job_title="AI工程师",
            source="BOSS直聘",
            source_external_id="detail123",
            source_url="https://www.zhipin.com/job_detail/detail123.html",
        )
    )
    from browser_companion_native_host.action_store import BrowserActionStore

    BrowserActionStore(tmp_path / "bridge.sqlite3").record_event(
        "page_snapshot",
        "boss_jobs",
        {
            "pageType": "岗位详情",
            "pageUrl": "https://www.zhipin.com/job_detail/detail123.html",
            "observedAt": "2026-07-12T09:00:00+00:00",
            "jobs": [],
            "jobDetail": {
                "title": "AI工程师",
                "company": "未来智能",
                "city": "北京",
                "salary": "20-30K",
                "detailUrl": "https://www.zhipin.com/job_detail/detail123.html",
                "jdText": "熟悉Python、PyTorch和大模型应用开发。",
            },
        },
    )

    result = execute(
        parser.parse_args([*paths, "jobs", "sync-detail"])
    )
    updated = repository.get_opportunity("job_existing")

    assert result["updated"] == 1
    assert result["jdCharacters"] > 0
    assert updated is not None
    assert "PyTorch" in updated.jd_text


def test_application_readiness_never_enables_live_execution(tmp_path) -> None:
    parser = build_parser()
    paths = _paths(tmp_path)
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.upsert_opportunity(
        JobOpportunity("job_a", company_name="甲公司", job_title="工程师")
    )

    result = execute(
        parser.parse_args([*paths, "applications", "readiness", "job_a"])
    )

    assert result["applicationReady"] is False
    assert result["liveExecutionEnabled"] is False


def test_browser_application_plan_is_dry_run(tmp_path) -> None:
    parser = build_parser()
    paths = _paths(tmp_path)
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.upsert_opportunity(
        JobOpportunity(
            "job_a",
            company_name="甲公司",
            job_title="工程师",
            source_url="https://www.zhipin.com/job_detail/example.html",
        )
    )

    result = execute(
        parser.parse_args([*paths, "applications", "browser-plan", "job_a"])
    )

    assert result["executionMode"] == "dry_run"
    assert result["liveExecutionEnabled"] is False


def test_application_draft_cli_stays_local_and_non_executing(tmp_path) -> None:
    parser = build_parser()
    paths = _paths(tmp_path)
    repository = CareerRepository(tmp_path / "career.sqlite3")
    profile = CandidateProfile(
        education="硕士",
        major="自动化",
        target_roles=["AI工程师"],
        preferred_cities=["北京"],
        skills=["Python"],
        projects="机器人项目",
        career_goal="从事AI研发",
    )
    repository.save_profile(profile)
    job = JobOpportunity(
        "job_a",
        company_name="甲公司",
        job_title="AI工程师",
        salary_text="18-25K",
        jd_text="负责AI模型研发、训练、评测、部署和数据闭环建设。" * 5,
        company_stage="成长型企业",
        industry_outlook="企业 AI 应用稳定发展",
        work_schedule="双休",
        interview_format="线上两轮",
        written_test="无笔试",
        interview_difficulty="中等",
    )
    repository.upsert_opportunity(job)
    repository.save_assessment(analyze_opportunity(profile, job))

    draft = execute(
        parser.parse_args([*paths, "applications", "create-draft", "job_a"])
    )

    assert draft["status"] == "draft"
    assert draft["liveExecutionEnabled"] is False


def test_cli_enqueues_job_action_for_preflight_only(tmp_path) -> None:
    parser = build_parser()
    paths = _paths(tmp_path)
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.upsert_opportunity(
        JobOpportunity(
            "job_a",
            company_name="甲公司",
            job_title="AI工程师",
            source_url="https://www.zhipin.com/job_detail/example.html",
        )
    )

    created = execute(
        parser.parse_args(
            [
                *paths,
                "actions",
                "enqueue-job-dry-run",
                "job_a",
                "--action",
                "favorite_job",
            ]
        )
    )
    stored = execute(
        parser.parse_args([*paths, "actions", "job-get", created["id"]])
    )

    assert created["type"] == "job_action"
    assert stored["actionType"] == "favorite_job"
    assert stored["mode"] == "dry_run"
    assert stored["status"] == "pending"


def test_jobs_rescore_refreshes_existing_assessment(tmp_path) -> None:
    parser = build_parser()
    paths = _paths(tmp_path)
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.upsert_opportunity(
        JobOpportunity(
            "job_a",
            company_name="甲公司",
            job_title="AI工程师",
            jd_text="要求硕士学历，3年以上经验，熟悉Python和PyTorch。",
        )
    )

    result = execute(parser.parse_args([*paths, "jobs", "rescore"]))
    assessment = repository.get_assessment("job_a")

    assert result["rescored"] == 1
    assert assessment is not None
    assert assessment.requirement_summary
    assert assessment.competition_factors


def test_cli_blocks_submit_preflight_without_approved_draft(tmp_path) -> None:
    parser = build_parser()
    paths = _paths(tmp_path)
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.upsert_opportunity(
        JobOpportunity(
            "job_a",
            company_name="甲公司",
            job_title="AI工程师",
            source_url="https://www.zhipin.com/job_detail/example.html",
        )
    )

    with pytest.raises(ValueError, match="前置条件未满足"):
        execute(
            parser.parse_args(
                [
                    *paths,
                    "actions",
                    "enqueue-job-dry-run",
                    "job_a",
                    "--action",
                    "submit_application",
                ]
            )
        )


def test_requirements_cli_syncs_jd_and_reports_learning_gaps(tmp_path) -> None:
    parser = build_parser()
    paths = _paths(tmp_path)
    repository = CareerRepository(tmp_path / "career.sqlite3")
    profile = CandidateProfile(
        education="本科",
        major="自动化",
        skills=["Python"],
        preferred_employment_types=["全职"],
    )
    repository.save_profile(profile)
    opportunity = JobOpportunity(
        "job_a",
        company_name="甲公司",
        job_title="Agent工程师",
        employment_type="全职",
        jd_text=(
            "负责Agent工具开发和RAG知识库建设。"
            "要求本科及以上，熟悉Python、Docker、Linux和Kubernetes。"
        ),
    )
    repository.upsert_opportunity(opportunity)
    repository.save_assessment(analyze_opportunity(profile, opportunity))

    synced = execute(
        parser.parse_args([*paths, "requirements", "sync", "job_a"])
    )
    listed = execute(
        parser.parse_args([*paths, "requirements", "list", "job_a"])
    )
    gaps = execute(
        parser.parse_args([*paths, "requirements", "gaps", "--limit", "10"])
    )

    assert synced["requirementCount"] == len(listed)
    assert any(item["canonical_name"] == "Docker" for item in listed)
    reported = {
        item["skill"]
        for bucket in ("recommendedNow", "mediumTerm", "longTerm")
        for item in gaps[bucket]
    }
    assert "Python" not in reported
    assert {"Docker", "Linux", "Kubernetes"} <= reported
