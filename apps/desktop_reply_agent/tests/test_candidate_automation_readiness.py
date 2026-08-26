from __future__ import annotations

from desktop_reply_agent.candidate_automation_readiness import (
    CandidateAutomationReadinessService,
)


def test_privacy_minimized_profile_is_ready_without_display_name() -> None:
    profile = {
        "fact_fingerprint": "f" * 64,
        "target_roles": ["AI Agent工程师"],
        "preferred_cities": ["北京"],
    }

    assert CandidateAutomationReadinessService._profile_is_configured(profile)


def test_profile_without_target_roles_remains_blocked() -> None:
    profile = {
        "fact_fingerprint": "f" * 64,
        "target_roles": [],
    }

    assert not CandidateAutomationReadinessService._profile_is_configured(profile)


def test_empty_profile_remains_blocked() -> None:
    assert not CandidateAutomationReadinessService._profile_is_configured({})
