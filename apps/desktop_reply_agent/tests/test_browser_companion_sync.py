from __future__ import annotations

import json
import sqlite3

import pytest

from desktop_reply_agent.browser_companion_sync import (
    BrowserCompanionSyncError,
    BrowserCompanionSyncService,
    SYNC_CURSOR_KEY,
)
from desktop_reply_agent.career_store import CareerRepository
from desktop_reply_agent.career_models import JobOpportunity


def _bridge_database(path, *, instance_id: str = "bridge_test") -> None:
    with sqlite3.connect(path) as connection:
        connection.executescript(
            """
            CREATE TABLE browser_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                event_type TEXT NOT NULL,
                platform_id TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            CREATE TABLE bridge_metadata (
                metadata_key TEXT PRIMARY KEY,
                metadata_value TEXT NOT NULL
            );
            """
        )
        connection.execute(
            """
            INSERT INTO bridge_metadata(metadata_key, metadata_value)
            VALUES ('instance_id', ?)
            """,
            (instance_id,),
        )


def _insert_event(path, payload) -> None:
    with sqlite3.connect(path) as connection:
        connection.execute(
            """
            INSERT INTO browser_events(event_type, platform_id, payload_json, created_at)
            VALUES ('page_snapshot', 'boss_jobs', ?, '2026-07-12T00:00:00Z')
            """,
            (json.dumps(payload, ensure_ascii=False),),
        )


def test_listing_keeps_per_job_activity_observation_separate_from_snapshot_time() -> None:
    listing = BrowserCompanionSyncService._listing(
        {
            "title": "AI工程师",
            "company": "未来智能",
            "detailUrl": "https://www.zhipin.com/job_detail/example.html",
            "recruiterName": "王女士",
            "recruiterActivityText": "今日活跃",
            "recruiterActivityObservedAt": "2026-07-12T09:00:00Z",
        },
        {
            "pageType": "岗位列表",
            "pageUrl": "https://www.zhipin.com/web/geek/jobs",
            "observedAt": "2026-07-12T12:00:00Z",
        },
        7,
    )

    assert listing.captured_at == "2026-07-12T12:00:00Z"
    assert listing.recruiter_activity_text == "今日活跃"
    assert listing.recruiter_activity_observed_at == "2026-07-12T09:00:00Z"
    assert (
        listing.raw_metadata["recruiter_activity_observed_at"]
        == "2026-07-12T09:00:00Z"
    )


def test_listing_never_uses_snapshot_time_when_activity_observation_is_missing() -> None:
    listing = BrowserCompanionSyncService._listing(
        {
            "title": "AI工程师",
            "company": "未来智能",
            "detailUrl": "https://www.zhipin.com/job_detail/example.html",
            "recruiterActivityText": "今日活跃",
        },
        {
            "pageType": "岗位列表",
            "pageUrl": "https://www.zhipin.com/web/geek/jobs",
            "observedAt": "2026-07-12T12:00:00Z",
        },
        8,
    )

    assert listing.recruiter_activity_text == "今日活跃"
    assert listing.recruiter_activity_observed_at == ""


def test_passive_sync_imports_list_then_detail_and_advances_cursor(tmp_path) -> None:
    bridge_path = tmp_path / "bridge.sqlite3"
    _bridge_database(bridge_path)
    detail_url = "https://www.zhipin.com/job_detail/example.html"
    _insert_event(
        bridge_path,
        {
            "pageType": "岗位列表",
            "pageUrl": "https://www.zhipin.com/web/geek/jobs",
            "searchSessionKey": "boss|自动化|北京",
            "jobs": [
                {
                    "title": "自动化工程师",
                    "company": "未来科技",
                    "companyUrl": "https://www.zhipin.com/gongsi/future.html?from=job",
                    "city": "北京",
                    "salary": "20-30K",
                    "employmentType": "全职",
                    "detailUrl": detail_url,
                }
            ],
        },
    )
    _insert_event(
        bridge_path,
        {
            "pageType": "岗位详情",
            "pageUrl": detail_url,
            "jobDetail": {
                "title": "自动化工程师",
                "company": "未来科技",
                "city": "北京",
                "salary": "20-30K",
                "employmentType": "全职",
                "detailUrl": detail_url,
                "jdText": "负责自动控制系统开发、Python数据分析和设备调试。" * 4,
            },
        },
    )
    repository = CareerRepository(tmp_path / "career.sqlite3")
    service = BrowserCompanionSyncService(repository, bridge_path)

    first = service.sync()
    opportunity = repository.list_opportunities()[0]
    second = service.sync()

    assert first.scanned_events == 2
    assert first.created == 1
    assert first.updated == 1
    assert "自动控制系统开发" in opportunity.jd_text
    assert opportunity.company_identity_key == "zhipin.com/gongsi/future.html"
    assert opportunity.company_identity_source == "platform_company_url"
    assert opportunity.field_provenance["source_url"]["userOpenedSnapshot"] is True
    assert opportunity.field_provenance["source_url"]["source"] == "boss_browser_companion"
    assert repository.load_integration_cursor(SYNC_CURSOR_KEY) == 2
    assert second.scanned_events == 0
    assert second.changed is False


def test_reconcile_backfills_only_user_opened_source_provenance(tmp_path) -> None:
    bridge_path = tmp_path / "bridge.sqlite3"
    _bridge_database(bridge_path)
    detail_url = "https://www.zhipin.com/job_detail/backfill.html"
    _insert_event(
        bridge_path,
        {
            "pageType": "岗位详情",
            "pageUrl": detail_url,
            "observedAt": "2026-08-07T12:00:00+00:00",
            "jobDetail": {
                "title": "AI工程师",
                "company": "甲公司",
                "detailUrl": detail_url,
                "jdText": "旧快照内容不应覆盖当前JD",
            },
        },
    )
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.upsert_opportunity(
        JobOpportunity(
            "job_backfill",
            company_name="甲公司",
            job_title="AI工程师",
            source_url=detail_url,
            jd_text="当前JD",
        )
    )

    result = BrowserCompanionSyncService(
        repository,
        bridge_path,
    ).reconcile_user_opened_provenance()

    opportunity = repository.get_opportunity("job_backfill")
    assert opportunity is not None
    assert result == {"scannedEvents": 1, "matchedJobs": 1, "updatedJobs": 1}
    assert opportunity.jd_text == "当前JD"
    assert opportunity.field_provenance["source_url"]["userOpenedSnapshot"] is True


def test_passive_sync_keeps_latest_cumulative_snapshot_per_search(tmp_path) -> None:
    bridge_path = tmp_path / "bridge.sqlite3"
    _bridge_database(bridge_path)
    for count in (1, 2):
        _insert_event(
            bridge_path,
            {
                "pageType": "岗位列表",
                "pageUrl": "https://www.zhipin.com/web/geek/jobs",
                "searchSessionKey": "boss|控制算法|北京",
                "jobs": [
                    {
                        "title": f"控制算法工程师{index}",
                        "company": f"公司{index}",
                        "detailUrl": f"https://www.zhipin.com/job_detail/{index}.html",
                    }
                    for index in range(count)
                ],
            },
        )
    repository = CareerRepository(tmp_path / "career.sqlite3")

    result = BrowserCompanionSyncService(repository, bridge_path).sync()

    assert result.imported_snapshots == 1
    assert result.created == 2
    assert len(repository.list_opportunities()) == 2


def test_replaced_bridge_database_uses_a_fresh_instance_cursor(tmp_path) -> None:
    bridge_path = tmp_path / "bridge.sqlite3"
    _bridge_database(bridge_path, instance_id="bridge_first")
    _insert_event(
        bridge_path,
        {
            "pageType": "岗位列表",
            "pageUrl": "https://www.zhipin.com/web/geek/jobs?query=控制",
            "jobs": [
                {
                    "title": "控制工程师",
                    "company": "甲公司",
                    "detailUrl": "https://www.zhipin.com/job_detail/first.html",
                }
            ],
        },
    )
    repository = CareerRepository(tmp_path / "career.sqlite3")
    service = BrowserCompanionSyncService(repository, bridge_path)
    assert service.sync().scanned_events == 1

    with sqlite3.connect(bridge_path) as connection:
        connection.execute("DELETE FROM browser_events")
        connection.execute("DELETE FROM sqlite_sequence WHERE name = 'browser_events'")
        connection.execute(
            """
            UPDATE bridge_metadata SET metadata_value = 'bridge_second'
            WHERE metadata_key = 'instance_id'
            """
        )
    _insert_event(
        bridge_path,
        {
            "pageType": "岗位列表",
            "pageUrl": "https://www.zhipin.com/web/geek/jobs?query=机器人",
            "jobs": [
                {
                    "title": "机器人工程师",
                    "company": "乙公司",
                    "detailUrl": "https://www.zhipin.com/job_detail/second.html",
                }
            ],
        },
    )

    second = service.sync()

    assert second.scanned_events == 1
    assert second.created == 1
    assert len(repository.list_opportunities()) == 2


def test_bridge_schema_error_is_not_reported_as_an_empty_batch(tmp_path) -> None:
    bridge_path = tmp_path / "bridge.sqlite3"
    with sqlite3.connect(bridge_path) as connection:
        connection.execute("CREATE TABLE unrelated(value TEXT)")
    service = BrowserCompanionSyncService(
        CareerRepository(tmp_path / "career.sqlite3"),
        bridge_path,
    )

    with pytest.raises(BrowserCompanionSyncError, match="读取浏览器伴侣页面快照失败"):
        service.sync()
