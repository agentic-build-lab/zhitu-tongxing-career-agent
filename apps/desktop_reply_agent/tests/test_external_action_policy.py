from __future__ import annotations

from desktop_reply_agent.engagement_profiles import EngagementProfiles, ScenarioTemplate
from desktop_reply_agent.external_action_policy import is_recruitment_external_action


def test_all_built_in_recruitment_roles_share_the_same_external_action_domain() -> None:
    profiles = EngagementProfiles()

    assert is_recruitment_external_action("recruitment_job_seeker", profiles)
    assert is_recruitment_external_action("recruitment_employer", profiles)
    assert not is_recruitment_external_action("wechat_direct", profiles)


def test_future_recruitment_plugin_fails_closed_even_before_registration() -> None:
    profiles = EngagementProfiles()

    assert is_recruitment_external_action(
        "recruitment_external_vendor_new_role",
        profiles,
    )


def test_explicit_recruitment_domain_is_not_tied_to_scenario_name() -> None:
    profiles = EngagementProfiles()
    profiles.scenarios["enterprise_talent"] = ScenarioTemplate(
        scenario_id="enterprise_talent",
        display_name="企业人才沟通",
        channel_type="enterprise_chat",
        external_action_domain="recruitment",
    )

    assert is_recruitment_external_action("enterprise_talent", profiles)

