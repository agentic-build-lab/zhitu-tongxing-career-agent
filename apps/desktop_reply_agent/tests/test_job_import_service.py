from __future__ import annotations

from desktop_reply_agent.career_store import CareerRepository
from desktop_reply_agent.job_import_service import JobImportService
from desktop_reply_agent.job_source_adapter import BrowserJobListing


def test_import_is_idempotent_and_updates_existing_job(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    service = JobImportService(repository)
    original = BrowserJobListing(
        external_id="job-1",
        source="招聘官网",
        company_name="未来智能",
        job_title="算法工程师",
        city="上海",
        detail_url="https://example.com/jobs/1",
        jd_text="熟悉Python",
        evidence_path=str(tmp_path / "evidence.html"),
    )

    first = service.import_listings([original])
    updated_listing = BrowserJobListing(
        external_id="job-1",
        source="招聘官网",
        company_name="未来智能",
        job_title="高级算法工程师",
        city="上海",
        salary_text="20-30K",
        detail_url="https://example.com/jobs/1",
        jd_text="熟悉Python和PyTorch",
    )
    second = service.import_listings([updated_listing])

    assert first.created == 1
    assert second.updated == 1
    jobs = repository.list_opportunities()
    assert len(jobs) == 1
    assert jobs[0].job_title == "高级算法工程师"
    assert jobs[0].salary_text == "20-30K"
    assert jobs[0].source_external_id == "job-1"


def test_import_merges_multiple_search_directions_without_duplicating_job(
    tmp_path,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    service = JobImportService(repository)
    listing = BrowserJobListing(
        external_id="shared-job",
        source="BOSS直聘",
        company_name="交叉科技",
        job_title="机器人AI工程师",
        detail_url="https://www.zhipin.com/job_detail/shared-job.html",
    )

    service.import_listings(
        [listing],
        search_direction_id="robotics",
        search_direction="机器人与具身智能",
        discovery_keyword="机器人算法工程师",
        discovery_task_id="task_robotics",
    )
    result = service.import_listings(
        [listing],
        search_direction_id="ai_software",
        search_direction="AI应用与软件工程",
        discovery_keyword="AI应用工程师",
        discovery_task_id="task_ai",
    )

    assert result.created == 0
    assert result.updated == 1
    opportunity = repository.list_opportunities()[0]
    assert opportunity.search_direction_ids == ["robotics", "ai_software"]
    assert opportunity.search_directions == [
        "机器人与具身智能",
        "AI应用与软件工程",
    ]
    assert opportunity.discovery_keywords == [
        "机器人算法工程师",
        "AI应用工程师",
    ]


def test_incomplete_link_lead_is_not_imported(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    service = JobImportService(repository)
    lead = BrowserJobListing(
        external_id="lead-1",
        source="招聘列表",
        company_name="",
        job_title="算法岗位",
        detail_url="https://example.com/jobs/lead-1",
    )

    result = service.import_listings([lead])

    assert result.skipped == 1
    assert repository.list_opportunities() == []


def test_import_uses_platform_company_url_as_stable_identity_only(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    service = JobImportService(repository)

    service.import_listings(
        [
            BrowserJobListing(
                external_id="stable-company",
                source="BOSS直聘",
                company_name="同名科技",
                job_title="自动化工程师",
                company_url=(
                    "https://www.zhipin.com/gongsi/ABC123.html?source=job#overview"
                ),
                detail_url="https://www.zhipin.com/job_detail/stable.html",
            ),
            BrowserJobListing(
                external_id="display-name-only",
                source="BOSS直聘",
                company_name="同名科技",
                job_title="控制工程师",
                detail_url="https://www.zhipin.com/job_detail/name-only.html",
            ),
        ]
    )

    jobs = {item.job_title: item for item in repository.list_opportunities()}
    stable = jobs["自动化工程师"]
    name_only = jobs["控制工程师"]
    assert stable.company_identity_key == "zhipin.com/gongsi/ABC123.html"
    assert stable.company_identity_source == "platform_company_url"
    assert name_only.company_identity_key == ""
    assert name_only.company_identity_source == ""


def test_import_without_company_url_preserves_existing_stable_identity(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    service = JobImportService(repository)
    base = dict(
        external_id="same-job",
        source="BOSS直聘",
        company_name="未来科技",
        job_title="控制工程师",
        detail_url="https://www.zhipin.com/job_detail/same-job.html",
    )
    service.import_listings(
        [
            BrowserJobListing(
                **base,
                company_url="https://www.zhipin.com/gongsi/company-1.html",
            )
        ]
    )

    service.import_listings([BrowserJobListing(**base, jd_text="负责控制系统开发。" * 8)])

    opportunity = repository.list_opportunities()[0]
    assert opportunity.company_identity_key == "zhipin.com/gongsi/company-1.html"
    assert opportunity.company_identity_source == "platform_company_url"


def test_import_infers_full_time_and_internship_types(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    service = JobImportService(repository)
    service.import_listings(
        [
            BrowserJobListing(
                external_id="full-time",
                source="测试平台",
                company_name="甲公司",
                job_title="AI算法工程师",
                salary_text="20-30K",
                detail_url="https://example.com/full-time",
            ),
            BrowserJobListing(
                external_id="internship",
                source="测试平台",
                company_name="乙公司",
                job_title="AI算法实习生",
                salary_text="300-400元/天",
                detail_url="https://example.com/internship",
            ),
        ]
    )

    types = {item.job_title: item.employment_type for item in repository.list_opportunities()}

    assert types["AI算法工程师"] == "全职"
    assert types["AI算法实习生"] == "实习"


def test_empty_external_ids_do_not_merge_different_detail_urls(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    service = JobImportService(repository)

    result = service.import_listings(
        [
            BrowserJobListing(
                external_id="",
                source="公开招聘页",
                company_name="甲公司",
                job_title="控制工程师",
                detail_url="https://example.com/jobs/control-a",
            ),
            BrowserJobListing(
                external_id="",
                source="公开招聘页",
                company_name="乙公司",
                job_title="控制工程师",
                detail_url="https://example.com/jobs/control-b",
            ),
        ]
    )

    assert result.created == 2
    assert result.updated == 0
    assert len(repository.list_opportunities()) == 2


def test_older_or_empty_recruiter_activity_snapshot_cannot_replace_newer_signal(
    tmp_path,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    service = JobImportService(repository)
    base = dict(
        external_id="activity-job",
        source="BOSS直聘",
        company_name="甲公司",
        job_title="AI智能体工程师",
        detail_url="https://www.zhipin.com/job_detail/activity-job.html",
    )
    service.import_listings(
        [
            BrowserJobListing(
                **base,
                recruiter_name="王女士",
                recruiter_activity_text="今日活跃",
                recruiter_activity_observed_at=(
                    "2026-07-31T08:00:00+00:00"
                ),
                recruiter_activity_source="boss_browser_companion",
            )
        ]
    )

    service.import_listings(
        [
            BrowserJobListing(
                **base,
                recruiter_activity_text="30日内活跃",
                recruiter_activity_observed_at=(
                    "2026-07-30T08:00:00+00:00"
                ),
            ),
            BrowserJobListing(
                **base,
                recruiter_name="",
                recruiter_activity_text="",
                recruiter_activity_observed_at="",
            ),
        ]
    )

    opportunity = repository.list_opportunities()[0]
    assert opportunity.recruiter_name == "王女士"
    assert opportunity.recruiter_activity_text == "今日活跃"
    assert opportunity.recruiter_activity_observed_at == (
        "2026-07-31T08:00:00+00:00"
    )


def test_identical_snapshot_is_not_reported_or_reprocessed_as_update(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    service = JobImportService(repository)
    listing = BrowserJobListing(
        external_id="stable-job",
        source="招聘官网",
        company_name="未来智能",
        job_title="自动化工程师",
        city="北京",
        salary_text="18-25K",
        detail_url="https://example.com/jobs/stable-job",
        jd_text="负责自动化系统、Python工具和控制算法开发。" * 8,
    )

    first = service.import_listings([listing])
    first_assessment = repository.get_assessment(first.opportunity_ids[0])
    second = service.import_listings([listing])
    second_assessment = repository.get_assessment(first.opportunity_ids[0])

    assert first.created == 1
    assert first_assessment is not None
    assert second.created == 0
    assert second.updated == 0
    assert second.skipped == 0
    assert second.opportunity_ids == first.opportunity_ids
    assert second_assessment is not None
    assert second_assessment.generated_at == first_assessment.generated_at


def test_new_expired_listing_is_rejected_without_creating_opportunity(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    result = JobImportService(repository).import_listings(
        [
            BrowserJobListing(
                external_id="expired-new",
                source="智联招聘",
                company_name="甲公司",
                job_title="AI智能体运营师",
                detail_url="https://www.zhaopin.com/jobdetail/expired-new.htm",
                jd_text="完整JD仍然存在。" * 20,
                listing_status="expired",
                listing_status_reason="页面显示该职位已失效",
                listing_status_source="visible_status_text",
            )
        ]
    )

    assert result.created == 0
    assert result.skipped == 1
    assert result.rejected_terminal == 1
    assert repository.list_opportunities() == []


def test_expired_refresh_stales_existing_job_and_removes_derived_analysis(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    service = JobImportService(repository)
    base = dict(
        external_id="status-change",
        source="智联招聘",
        company_name="甲公司",
        job_title="AI智能体运营师",
        detail_url="https://www.zhaopin.com/jobdetail/status-change.htm",
        jd_text="负责AI智能体流程分析、开发、评测、部署和持续运营。" * 10,
    )
    active = service.import_listings(
        [BrowserJobListing(**base, listing_status="active_public")]
    )
    opportunity_id = active.opportunity_ids[0]
    assert repository.get_assessment(opportunity_id) is not None

    expired = service.import_listings(
        [
            BrowserJobListing(
                **base,
                listing_status="expired",
                listing_status_reason="该职位已失效",
                listing_status_source="platform_internal_state",
                listing_status_observed_at="2026-08-05T00:00:00+00:00",
            )
        ]
    )

    opportunity = repository.get_opportunity(opportunity_id)
    assert opportunity is not None
    assert expired.rejected_terminal == 1
    assert opportunity.listing_status == "expired"
    assert opportunity.data_quality_state == "stale"
    assert repository.get_assessment(opportunity_id) is None
    assert repository.list_job_requirements(opportunity_id) == []
