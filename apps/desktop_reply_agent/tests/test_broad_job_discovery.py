from __future__ import annotations

import pytest

from desktop_reply_agent.boss_job_adapter import BossVerificationRequired
from desktop_reply_agent.broad_job_discovery import (
    BroadDiscoveryManualActionRequired,
    BroadJobDiscoveryService,
    discovery_task_result_key,
    discovery_cycle_plan_key,
)
from desktop_reply_agent.career_search_plan import build_broad_search_plan
from desktop_reply_agent.career_models import CandidateProfile
from desktop_reply_agent.career_store import CareerRepository
from desktop_reply_agent.job_source_adapter import BrowserJobListing


class _SuccessfulAdapter:
    adapter_id = "boss_jobs"

    def __init__(self) -> None:
        self.requests = []

    def discover(self, request):
        self.requests.append(request)
        return [
            BrowserJobListing(
                external_id="job-1",
                source="BOSS直聘",
                company_name="未来科技",
                job_title="自动化工程师",
                city="北京",
                salary_text="15-25K",
                detail_url="https://www.zhipin.com/job_detail/job-1.html",
            )
        ]


class _VerificationAdapter:
    adapter_id = "boss_jobs"

    @staticmethod
    def discover(_request):
        raise BossVerificationRequired("需要安全验证")


class _EmptyAdapter:
    adapter_id = "boss_jobs"

    @staticmethod
    def discover(_request):
        return []


def test_broad_discovery_executes_one_task_and_persists_progress(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.save_profile(CandidateProfile(preferred_cities=["北京"]))
    adapter = _SuccessfulAdapter()
    service = BroadJobDiscoveryService(repository, adapter)

    result = service.execute_next()

    assert result.keyword == "远程办公 大模型评测"
    assert result.city == "全国"
    assert result.created == 1
    assert adapter.requests[0].maximum_results == 100
    status = BroadJobDiscoveryService(repository, adapter).inspect_plan()
    assert status.completed_task_count == 1
    assert status.remaining_task_count == status.task_count - 1
    assert status.detected_result_count == 1
    assert status.next_task_index == 1
    assert repository.load_integration_cursor(
        discovery_task_result_key(result.cycle, result.task_id)
    ) == 2
    opportunity = repository.list_opportunities()[0]
    assert opportunity.search_direction_ids == ["remote_digital_execution"]
    assert opportunity.search_directions == ["可由电脑完整交付的远程数字任务"]
    assert opportunity.discovery_keywords == ["远程办公 大模型评测"]
    assert opportunity.discovery_task_ids == [result.task_id]


def test_verification_pauses_without_advancing_progress(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.save_profile(CandidateProfile(preferred_cities=["北京"]))
    adapter = _VerificationAdapter()
    service = BroadJobDiscoveryService(repository, adapter)

    with pytest.raises(BossVerificationRequired):
        service.execute_next()

    assert service.inspect_plan().completed_task_count == 0
    pause = service.manual_pause_status()
    assert pause is not None
    assert pause["reasonType"] == "verification_required"

    with pytest.raises(BroadDiscoveryManualActionRequired):
        BroadJobDiscoveryService(repository, adapter).execute_next()

    assert service.clear_manual_pause() is True
    assert service.manual_pause_status() is None
    with pytest.raises(BossVerificationRequired):
        service.execute_next()


def test_second_instance_cannot_visit_a_task_with_an_active_lease(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.save_profile(CandidateProfile(preferred_cities=["北京"]))
    adapter = _SuccessfulAdapter()
    service = BroadJobDiscoveryService(repository, adapter)
    status = service.inspect_plan()
    plan = build_broad_search_plan(repository.load_profile(), limit=100)
    first_task = plan["tasks"][status.next_task_index]
    repository.claim_discovery_task(status.cycle, str(first_task["taskId"]))

    with pytest.raises(RuntimeError, match="另一个窗口"):
        service.execute_next()

    assert adapter.requests == []
    assert service.inspect_plan().completed_task_count == 0


def test_expired_task_lease_can_be_recovered_after_restart(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.save_profile(CandidateProfile(preferred_cities=["北京"]))
    service = BroadJobDiscoveryService(repository, _EmptyAdapter())
    status = service.inspect_plan()
    plan = build_broad_search_plan(repository.load_profile(), limit=100)
    first_task_id = str(plan["tasks"][status.next_task_index]["taskId"])
    repository.claim_discovery_task(status.cycle, first_task_id)
    with repository._connection() as connection:
        connection.execute(
            """
            UPDATE discovery_task_runs SET lease_expires_at = ?
            WHERE cycle = ? AND task_id = ?
            """,
            ("2000-01-01T00:00:00+00:00", status.cycle, first_task_id),
        )

    result = BroadJobDiscoveryService(repository, _EmptyAdapter()).execute_next()

    assert result.task_id == first_task_id
    assert result.detected == 0
    assert service.inspect_plan().completed_task_count == 1


def test_progress_recovers_after_restart_and_freezes_current_cycle_plan(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.save_profile(CandidateProfile(preferred_cities=["北京"]))
    first_service = BroadJobDiscoveryService(repository, _SuccessfulAdapter())
    first = first_service.execute_next()

    restarted = BroadJobDiscoveryService(repository, _SuccessfulAdapter())
    assert restarted.inspect_plan().next_task_index == 1

    repository.save_profile(CandidateProfile(preferred_cities=["上海", "北京"]))
    expanded_status = restarted.inspect_plan()
    assert expanded_status.plan_id == first.plan_id
    assert expanded_status.completed_task_count == 1
    assert expanded_status.next_task_index == 1

    next_result = restarted.execute_next()
    assert next_result.city == "全国"
    assert restarted.inspect_plan().next_task_index == 2


def test_shrinking_profile_cannot_skip_unfinished_cycle_tasks(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.save_profile(CandidateProfile(preferred_cities=["北京", "济南"]))
    service = BroadJobDiscoveryService(repository, _EmptyAdapter())
    frozen = service.inspect_plan()
    frozen_plan = build_broad_search_plan(repository.load_profile(), limit=100)
    unfinished = next(task for task in frozen_plan["tasks"] if task["city"] == "北京")
    for task in frozen_plan["tasks"]:
        if task["taskId"] == unfinished["taskId"]:
            continue
        repository.save_integration_cursor(
            discovery_task_result_key(0, str(task["taskId"])),
            1,
        )

    repository.save_profile(CandidateProfile(preferred_cities=["北京"]))
    after_shrink = service.inspect_plan()

    assert after_shrink.plan_id == frozen.plan_id
    assert after_shrink.remaining_task_count == 1
    assert after_shrink.completed is False
    with pytest.raises(ValueError, match="当前搜索周期尚未完成"):
        service.start_new_cycle()


def test_search_plan_is_remote_first_and_local_work_is_beijing_or_jinan() -> None:
    profile = CandidateProfile(preferred_cities=["北京", "济南"])

    plan = build_broad_search_plan(profile, limit=100)
    tasks = plan["tasks"]
    first_local = next(
        index
        for index, task in enumerate(tasks)
        if task["employmentType"] == "全职优先"
    )

    assert first_local > 0
    assert all(
        task["city"] == "全国"
        and task["employmentType"] == "远程兼职或全职"
        and str(task["keyword"]).startswith("远程办公 ")
        for task in tasks[:first_local]
    )
    assert {task["city"] for task in tasks[first_local:]} <= {"北京", "济南"}
    assert plan["planSchemaVersion"] == 5


def test_zero_result_search_is_completed_and_visible_in_coverage(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.save_profile(CandidateProfile(preferred_cities=["北京"]))
    service = BroadJobDiscoveryService(repository, _EmptyAdapter())

    result = service.execute_next()
    status = service.inspect_plan()

    assert result.detected == 0
    assert status.completed_task_count == 1
    assert status.zero_result_task_count == 1
    assert status.detected_result_count == 0
    assert status.direction_coverage[0].zero_result_task_count == 1


def test_new_cycle_requires_completion_and_resets_current_coverage(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.save_profile(CandidateProfile(preferred_cities=["北京"]))
    service = BroadJobDiscoveryService(repository, _EmptyAdapter())

    with pytest.raises(ValueError, match="当前搜索周期尚未完成"):
        service.start_new_cycle()

    plan = build_broad_search_plan(repository.load_profile(), limit=100)
    for task in plan["tasks"]:
        repository.save_integration_cursor(
            discovery_task_result_key(0, str(task["taskId"])),
            1,
        )
    assert service.inspect_plan().completed is True

    next_cycle = service.start_new_cycle()

    assert next_cycle.cycle == 1
    assert next_cycle.completed_task_count == 0
    assert next_cycle.remaining_task_count == next_cycle.task_count


def test_policy_refresh_supersedes_legacy_plan_and_preserves_old_results(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.save_profile(CandidateProfile(preferred_cities=["北京", "济南"]))
    legacy_plan = {
        "planId": "boss_broad_v3_legacy",
        "planSchemaVersion": 3,
        "tasks": [
            {
                "taskId": "boss_task_v3_legacy",
                "directionId": "ai_software",
                "direction": "AI应用与软件工程",
                "priority": 100,
                "keyword": "AI应用工程师",
                "city": "北京",
                "searchUrl": (
                    "https://www.zhipin.com/web/geek/jobs"
                    "?query=AI%E5%BA%94%E7%94%A8%E5%B7%A5%E7%A8%8B%E5%B8%88"
                    "&city=101010100"
                ),
            }
        ],
    }
    repository.save_integration_state(
        discovery_cycle_plan_key(0),
        {"cycle": 0, "plan": legacy_plan},
    )
    repository.save_integration_cursor(
        discovery_task_result_key(0, "boss_task_v3_legacy"),
        2,
    )
    service = BroadJobDiscoveryService(repository, _EmptyAdapter())

    refreshed = service.refresh_plan_after_policy_change(
        reason="兼职远程与长期薪资规则调整",
    )

    assert refreshed.cycle == 1
    assert refreshed.plan_schema_version == 5
    assert refreshed.completed_task_count == 0
    assert repository.load_integration_cursor(
        discovery_task_result_key(0, "boss_task_v3_legacy")
    ) == 2
    audit = repository.load_integration_state(
        "boss_broad_discovery_cycle_supersession:0"
    )
    assert audit is not None
    assert audit["fromPlanSchemaVersion"] == 3
    assert audit["toPlanSchemaVersion"] == 5
