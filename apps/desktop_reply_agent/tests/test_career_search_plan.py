from desktop_reply_agent.career_models import CandidateProfile
from desktop_reply_agent.career_search_plan import (
    SEARCH_PLAN_SCHEMA_VERSION,
    build_broad_search_plan,
)


def test_automation_profile_gets_broad_full_time_search_directions() -> None:
    plan = build_broad_search_plan(
        CandidateProfile(
            education="本科",
            major="自动化",
            preferred_cities=["北京"],
        ),
        limit=200,
    )

    directions = {task["direction"] for task in plan["tasks"]}
    keywords = {task["keyword"] for task in plan["tasks"]}
    cities = {task["city"] for task in plan["tasks"]}
    assert "自动化与控制" in directions
    assert "机器人与具身智能" in directions
    assert "工业智能与智能制造" in directions
    assert "传统与垂直行业 AI 智能体化" in directions
    assert "控制算法工程师" in keywords
    assert "测试开发工程师" in keywords
    assert "远程办公 在线老师" in keywords
    assert "远程办公 口语翻译" in keywords
    assert cities == {"北京", "济南", "全国"}
    assert all(
        task["employmentType"] == "远程兼职或全职"
        for task in plan["tasks"]
        if task["city"] == "全国"
    )
    assert all(
        task["employmentType"] == "全职优先"
        for task in plan["tasks"]
        if task["city"] != "全国"
    )
    assert plan["executionPolicy"]["mode"] == "串行低频"
    assert "薪资底线" in plan["executionPolicy"]["salary"]


def test_search_plan_and_task_identities_are_stable_and_auditable() -> None:
    profile = CandidateProfile(preferred_cities=["北京"])

    first = build_broad_search_plan(profile, limit=100)
    second = build_broad_search_plan(profile, limit=100)

    assert first["planId"] == second["planId"]
    assert first["planSchemaVersion"] == SEARCH_PLAN_SCHEMA_VERSION
    task_ids = [task["taskId"] for task in first["tasks"]]
    assert len(task_ids) == len(set(task_ids))
    assert all(
        str(task_id).startswith(f"boss_task_v{SEARCH_PLAN_SCHEMA_VERSION}_")
        for task_id in task_ids
    )


def test_vertical_transformation_is_first_and_ai_native_search_is_retained() -> None:
    plan = build_broad_search_plan(
        CandidateProfile(
            preferred_cities=["北京"],
            preferred_work_scenarios=["传统行业AI智能体落地"],
            target_roles=["AI应用工程师", "AI Agent工程师"],
        ),
        limit=30,
    )

    assert plan["tasks"][0]["directionId"] == "vertical_ai_transformation"
    assert plan["tasks"][0]["preferenceDriven"] is True
    direction_ids = {str(task["directionId"]) for task in plan["tasks"]}
    assert "ai_software" in direction_ids
    assert plan["executionPolicy"]["workScenario"].startswith("传统行业")


def test_non_target_city_does_not_expand_local_full_time_scope() -> None:
    beijing = build_broad_search_plan(
        CandidateProfile(preferred_cities=["北京"]),
        limit=200,
    )
    expanded = build_broad_search_plan(
        CandidateProfile(preferred_cities=["上海", "北京"]),
        limit=200,
    )

    beijing_ids = {task["taskId"] for task in beijing["tasks"]}
    expanded_ids = {task["taskId"] for task in expanded["tasks"]}
    assert expanded["planId"] == beijing["planId"]
    assert beijing_ids == expanded_ids
    assert {task["city"] for task in expanded["tasks"]} == {"全国", "北京", "济南"}


def test_non_target_city_order_does_not_change_plan_or_task_order() -> None:
    shanghai_first = build_broad_search_plan(
        CandidateProfile(preferred_cities=["上海", "北京"]),
        limit=99,
    )
    beijing_first = build_broad_search_plan(
        CandidateProfile(preferred_cities=["北京", "上海"]),
        limit=99,
    )

    assert [task["taskId"] for task in shanghai_first["tasks"]] == [
        task["taskId"] for task in beijing_first["tasks"]
    ]
    assert {task["taskId"] for task in shanghai_first["tasks"]} == {
        task["taskId"] for task in beijing_first["tasks"]
    }
    assert shanghai_first["planId"] == beijing_first["planId"]
