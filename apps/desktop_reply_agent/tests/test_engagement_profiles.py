from __future__ import annotations

from datetime import datetime
import json

from desktop_reply_agent.engagement_profiles import (
    ContactProfile,
    ConversationRouter,
    EngagementProfiles,
    EngagementProfilesRepository,
    ProactiveTask,
    ProactiveTaskScheduler,
)


def test_wechat_allowlist_blocks_unknown_and_groups_by_default() -> None:
    profiles = EngagementProfiles()
    profiles.contacts["friend_a"] = ContactProfile(
        "friend_a", "小明", ["明明"], persona_id="warm"
    )
    router = ConversationRouter(profiles)

    assert router.resolve("小明").allowed is True
    assert router.resolve("陌生人").allowed is False
    group = router.resolve("小明", is_group=True)
    assert group.allowed is False
    assert "群聊" in group.reason


def test_open_inbox_accepts_unknown_with_stable_transient_identity() -> None:
    profiles = EngagementProfiles(active_scenario_id="recruitment_job_seeker")
    router = ConversationRouter(profiles)

    first = router.resolve("某公司招聘经理")
    second = router.resolve("某公司招聘经理")

    assert first.allowed is True
    assert first.contact_id.startswith("stranger_")
    assert first.contact_id == second.contact_id
    assert first.persona_id == "professional"


def test_contact_can_override_persona_and_relationship() -> None:
    profiles = EngagementProfiles()
    profiles.contacts["leader"] = ContactProfile(
        "leader",
        "王总",
        persona_id="professional",
        relationship_mode="直属领导",
        counterpart_summary="负责研发团队，关注交付进度",
        proactive_allowed=True,
    )

    route = ConversationRouter(profiles).resolve("王总")

    assert route.allowed is True
    assert route.persona_id == "professional"
    assert route.relationship_mode == "直属领导"
    assert "专业" in route.persona_prompt
    assert any("负责研发团队" in rule for rule in route.scenario_rules)


def test_explicit_allowlisted_group_is_allowed_with_member_names() -> None:
    profiles = EngagementProfiles()
    profiles.contacts["family_group"] = ContactProfile(
        "family_group",
        "爱满家庭",
        aliases=["爱满家庭(3)"],
        chat_kind="group",
        group_member_names=["磊", "妈妈"],
        relationship_mode="家庭群",
    )

    route = ConversationRouter(profiles).resolve("爱满家庭(3)")

    assert route.allowed is True
    assert route.chat_kind == "group"
    assert route.group_member_names == ("磊", "妈妈")


def test_direct_contacts_do_not_match_a_group_title_containing_both_names() -> None:
    profiles = EngagementProfiles()
    profiles.contacts["mother"] = ContactProfile("mother", "妈妈")
    profiles.contacts["lei"] = ContactProfile("lei", "磊")

    route = ConversationRouter(profiles).resolve("妈妈、磊(3)")

    assert route.allowed is False
    assert "允许列表" in route.reason


def test_daily_task_is_due_only_once_per_day() -> None:
    task = ProactiveTask(
        "daily_report",
        "每日工作汇报",
        "wechat_direct",
        "leader",
        "根据今天的工作记录生成简短汇报",
        schedule_type="daily",
        daily_time="18:00",
        enabled=True,
    )
    now = datetime(2026, 7, 11, 18, 30)

    assert ProactiveTaskScheduler.due_tasks([task], now) == [task]
    task.last_run_date = "2026-07-11"
    assert ProactiveTaskScheduler.due_tasks([task], now) == []


def test_repository_round_trip(tmp_path) -> None:
    repository = EngagementProfilesRepository(tmp_path / "profiles.json")
    profiles = repository.load()
    profiles.contacts["friend"] = ContactProfile("friend", "朋友", ["朋友备注"])
    repository.save(profiles)

    loaded = repository.load()

    assert loaded.active_scenario().display_name == "微信私聊"
    assert loaded.contacts["friend"].aliases == ["朋友备注"]
    assert loaded.scenarios["douyin_comment"].adapter_available is False


def test_old_recruitment_scenario_migrates_to_central_external_action_domain(
    tmp_path,
) -> None:
    path = tmp_path / "profiles.json"
    path.write_text(
        json.dumps(
            {
                "active_scenario_id": "recruitment_job_seeker",
                "scenarios": {
                    "recruitment_job_seeker": {
                        "scenario_id": "recruitment_job_seeker",
                        "display_name": "旧版招聘沟通",
                        "channel_type": "recruitment",
                        "access_mode": "open_inbox",
                        "default_persona_id": "professional",
                        "allow_group_chat": False,
                        "instructions": "旧版配置没有动作域字段",
                        "adapter_available": True,
                    }
                },
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    loaded = EngagementProfilesRepository(path).load()

    assert (
        loaded.scenarios["recruitment_job_seeker"].external_action_domain
        == "recruitment"
    )


def test_recruitment_contact_persists_opaque_opportunity_binding(tmp_path) -> None:
    repository = EngagementProfilesRepository(tmp_path / "profiles.json")
    profiles = repository.load()
    profiles.contacts["career_job_a"] = ContactProfile(
        "career_job_a",
        "招聘经理",
        scenario_id="recruitment_job_seeker",
        career_opportunity_id="job_a",
    )
    repository.save(profiles)

    loaded = repository.load()
    assert loaded.contacts["career_job_a"].career_opportunity_id == "job_a"

    # The generic contact editor does not know this internal field. Saving its
    # other edits must not silently detach the career context.
    loaded.contacts["career_job_a"] = ContactProfile(
        "career_job_a",
        "招聘经理（新备注）",
        scenario_id="recruitment_job_seeker",
    )
    repository.save(loaded)

    reloaded = repository.load()
    assert reloaded.contacts["career_job_a"].career_opportunity_id == "job_a"


def test_career_binding_is_rejected_outside_recruitment_scenario() -> None:
    contact = ContactProfile(
        "wrong_scene",
        "普通联系人",
        career_opportunity_id="job_a",
    )

    try:
        contact.validate()
    except ValueError as exc:
        assert "只能用于求职者招聘沟通场景" in str(exc)
    else:
        raise AssertionError("career binding outside recruitment must be rejected")


def test_profile_repository_keeps_previous_backup_on_second_save(tmp_path) -> None:
    path = tmp_path / "engagement_profiles.json"
    repository = EngagementProfilesRepository(path)
    profiles = repository.load()
    profiles.personas["warm"].style_prompt = "第一版表达风格"
    repository.save(profiles)

    profiles.personas["warm"].style_prompt = "第二版表达风格"
    repository.save(profiles)

    backup = EngagementProfilesRepository(
        tmp_path / "engagement_profiles.json.bak"
    ).load()
    current = repository.load()
    assert backup.personas["warm"].style_prompt == "第一版表达风格"
    assert current.personas["warm"].style_prompt == "第二版表达风格"


def test_profile_repository_recovers_corrupt_primary_and_preserves_evidence(
    tmp_path,
) -> None:
    path = tmp_path / "engagement_profiles.json"
    repository = EngagementProfilesRepository(path)
    profiles = repository.load()
    profiles.personas["warm"].style_prompt = "可恢复的第一版表达风格"
    repository.save(profiles)
    profiles.personas["warm"].style_prompt = "损坏前的第二版表达风格"
    repository.save(profiles)
    backup_content = (tmp_path / "engagement_profiles.json.bak").read_bytes()
    corrupt_content = b'{"personas": {"warm": broken json'
    path.write_bytes(corrupt_content)

    recovered = repository.load()

    assert recovered.personas["warm"].style_prompt == "可恢复的第一版表达风格"
    assert path.read_bytes() == backup_content
    assert (tmp_path / "engagement_profiles.json.bak").read_bytes() == backup_content
    diagnostics = list(tmp_path.glob("engagement_profiles.json.corrupt.*"))
    assert len(diagnostics) == 1
    assert diagnostics[0].read_bytes() == corrupt_content
