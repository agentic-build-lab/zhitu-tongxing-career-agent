from __future__ import annotations

from typing import Any

from desktop_reply_agent.candidate_platform_capability_repository import (
    CandidatePlatformCapabilityRepository,
)
from desktop_reply_agent.candidate_platform_capability_service import (
    CandidatePlatformCapabilityService,
)
from desktop_reply_agent.candidate_platform_capability_web_facade import (
    CANDIDATE_PLATFORM_CAPABILITY_WEB_CONTRACT,
    CandidatePlatformCapabilityWebFacade,
)
from desktop_reply_agent.candidate_platform_connector import (
    PLATFORM_OPERATIONS,
    PlatformConnectorCapabilities,
    PlatformSessionSnapshot,
)
from desktop_reply_agent.career_store import CareerRepository


NOW = "2026-08-01T08:00:00+08:00"


def _workspace(tmp_path):
    career = CareerRepository(tmp_path / "career.sqlite3")
    repository = CandidatePlatformCapabilityRepository(career.path)
    service = CandidatePlatformCapabilityService(repository)
    facade = CandidatePlatformCapabilityWebFacade(career)
    return repository, service, facade


def _capabilities() -> PlatformConnectorCapabilities:
    return PlatformConnectorCapabilities(
        platform_id="zhilian_candidate",
        connector_version="1.0.0-preview",
        operations=tuple(sorted(PLATFORM_OPERATIONS)),
        read_only=True,
        project_profile_scope="project_browser_profile:zhilian_candidate",
        network_route_id="project_direct:zhilian_candidate",
        external_writes_enabled=False,
    )


def _assert_external_writes_false(value: Any) -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            if key in {"externalWrite", "externalWritesEnabled"}:
                assert item is False
            _assert_external_writes_false(item)
    elif isinstance(value, list):
        for item in value:
            _assert_external_writes_false(item)


def test_fresh_workspace_lists_zhilian_without_inventing_runtime_truth(
    tmp_path,
) -> None:
    _, _, facade = _workspace(tmp_path)
    workspace = facade.workspace()
    zhilian = workspace["platforms"][0]

    assert workspace["contractVersion"] == CANDIDATE_PLATFORM_CAPABILITY_WEB_CONTRACT
    assert workspace["schemaVersion"] == 21
    assert zhilian["platformId"] == "zhilian_candidate"
    assert zhilian["connectorCodePresent"] is True
    assert zhilian["declared"] is False
    assert zhilian["installed"] is False
    assert zhilian["loggedIn"] is False
    assert zhilian["tested"] is False
    assert zhilian["readOnly"] is False
    assert zhilian["prefill"] is False
    assert zhilian["communication"] is False
    assert zhilian["riskPaused"] is False
    assert zhilian["available"] is False
    assert zhilian["liveSiteTested"] is False
    assert zhilian["verificationLevel"] == "offline_fixture_only"
    assert "尚未进行智联实站验收" in zhilian["verificationLabel"]
    assert workspace["summary"]["liveSiteTestedCount"] == 0
    _assert_external_writes_false(workspace)


def test_yaml_enabled_remains_a_hint_in_the_web_projection(tmp_path) -> None:
    _, service, facade = _workspace(tmp_path)
    service.declare_from_manifest(
        platform_id="zhilian_candidate",
        connector_version="1.0.0-preview",
        declared_capabilities=tuple(PLATFORM_OPERATIONS),
        yaml_enabled_hint=True,
        observed_at=NOW,
    )

    zhilian = facade.workspace()["platforms"][0]
    assert zhilian["yamlEnabledHint"] is True
    assert zhilian["declared"] is True
    assert zhilian["installed"] is False
    assert zhilian["available"] is False
    assert zhilian["statusCode"] == "not_installed"


def test_runtime_evidence_can_make_read_only_available_but_not_live_site_tested(
    tmp_path,
) -> None:
    _, service, facade = _workspace(tmp_path)
    state = service.declare_from_manifest(
        platform_id="zhilian_candidate",
        connector_version="1.0.0-preview",
        declared_capabilities=tuple(PLATFORM_OPERATIONS),
        yaml_enabled_hint=True,
        observed_at=NOW,
    )
    state = service.record_installed_connector(
        _capabilities(),
        expected_revision=state.revision,
        observed_at=NOW,
    )
    state = service.record_session_observation(
        PlatformSessionSnapshot(
            platform_id="zhilian_candidate",
            profile_scope="project_browser_profile:zhilian_candidate",
            login_state="logged_in",
            observed_url="https://www.zhaopin.com/",
            observed_at=NOW,
            external_write_performed=False,
        ),
        expected_revision=state.revision,
    )
    for operation in ("search", "detail"):
        state = service.record_operation_success(
            "zhilian_candidate",
            operation,
            expected_revision=state.revision,
            succeeded_at=NOW,
        )

    zhilian = facade.workspace()["platforms"][0]
    assert zhilian["declared"] is True
    assert zhilian["installed"] is True
    assert zhilian["loggedIn"] is True
    assert zhilian["tested"] is True
    assert zhilian["readOnly"] is True
    assert zhilian["available"] is True
    assert zhilian["statusCode"] == "read_only_available"
    assert zhilian["prefill"] is False
    assert zhilian["communication"] is False
    assert zhilian["liveSiteTested"] is False
    assert zhilian["externalWritesEnabled"] is False


def test_risk_pause_overrides_other_capability_truth_in_web_projection(
    tmp_path,
) -> None:
    _, service, facade = _workspace(tmp_path)
    state = service.declare_from_manifest(
        platform_id="zhilian_candidate",
        connector_version="1.0.0-preview",
        declared_capabilities=tuple(PLATFORM_OPERATIONS),
        yaml_enabled_hint=False,
        observed_at=NOW,
    )
    state = service.record_installed_connector(
        _capabilities(),
        expected_revision=state.revision,
        observed_at=NOW,
    )
    paused = service.record_session_observation(
        PlatformSessionSnapshot(
            platform_id="zhilian_candidate",
            profile_scope="project_browser_profile:zhilian_candidate",
            login_state="verification_required",
            observed_url="https://passport.zhaopin.com/verification",
            observed_at=NOW,
            reason_codes=("captcha",),
            risk_paused=True,
            external_write_performed=False,
        ),
        expected_revision=state.revision,
    )

    assert paused.risk_paused is True
    zhilian = facade.workspace()["platforms"][0]
    assert zhilian["riskPaused"] is True
    assert zhilian["loggedIn"] is False
    assert zhilian["available"] is False
    assert zhilian["statusCode"] == "risk_paused"
    assert "risk_paused" in zhilian["availabilityReasonCodes"]
