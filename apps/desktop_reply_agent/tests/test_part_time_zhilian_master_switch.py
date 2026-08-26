from __future__ import annotations

from pathlib import Path

from desktop_reply_agent.boss_platform_access import BossPlatformAccessController
from desktop_reply_agent.boss_safety_center import (
    BossSafetyCenterService,
    automation_scope,
)
from desktop_reply_agent.candidate_automation_status_reader import (
    read_automation_master_switch_status,
)
from desktop_reply_agent.candidate_automation_store import CandidateAutomationStore


def _service(tmp_path: Path) -> tuple[BossSafetyCenterService, CandidateAutomationStore]:
    store = CandidateAutomationStore(tmp_path / "candidate_automation.sqlite3")
    controller = BossPlatformAccessController.for_database_directory(tmp_path)
    return BossSafetyCenterService(store, controller), store


def test_part_time_zhilian_is_a_supported_apply_only_scope() -> None:
    platforms, actions = automation_scope(
        {
            "automationPlatformScopes": ["zhilian_candidate_part_time"],
            "automationActionScopes": ["application"],
        }
    )

    assert platforms == ("zhilian_candidate_part_time",)
    assert actions == ("application",)


def test_part_time_zhilian_master_switch_never_enables_boss_or_messages(
    tmp_path: Path,
) -> None:
    service, store = _service(tmp_path)
    settings = store.load_settings()
    settings.update(
        {
            "automationPlatformScopes": ["zhilian_candidate_part_time"],
            "automationActionScopes": ["application"],
            "zhilianMaximumApplications": 60,
            "zhilianApplicationIntervalSeconds": 30,
        }
    )
    store.save_settings(settings)

    workspace = service.set_master_automation_enabled(
        True,
        note="User authorized the part-time Zhaopin apply-only switch.",
        actor="codex",
        source="test",
    )

    updated = store.load_settings()
    master = workspace["automationMasterSwitch"]
    assert master["enabled"] is True
    assert master["effective"] is True
    assert master["platformScopes"] == ["zhilian_candidate_part_time"]
    assert master["actionScopes"] == ["application"]
    assert master["automaticApplicationsEnabled"] is True
    assert master["automaticMessagesEnabled"] is False
    assert updated["bossActiveBrowserAutomationEnabled"] is False
    assert updated["zhilianActiveBrowserAutomationEnabled"] is True
    assert updated["hrReplyExecutionEnabled"] is False
    assert updated["groundedProfessionalRepliesEnabled"] is False
    campaigns = service.execution_approval_store.list_automation_campaigns(
        include_inactive=False
    )
    assert [item["pluginName"] for item in campaigns] == ["zhilian_candidate"]
    assert campaigns[0]["maxHrMessages"] == 0

    projected = read_automation_master_switch_status(
        tmp_path / "career_center.sqlite3"
    )
    assert projected["enabled"] is True
    assert projected["effective"] is True
    assert projected["platformScopes"] == ["zhilian_candidate_part_time"]
    assert projected["actionScopes"] == ["application"]
    assert projected["automaticMessagesEnabled"] is False
