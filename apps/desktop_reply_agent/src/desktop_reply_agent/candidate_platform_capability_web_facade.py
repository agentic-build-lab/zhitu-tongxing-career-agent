from __future__ import annotations

from datetime import datetime, timezone
import re
from typing import Any, Mapping

from .candidate_platform_capability_models import (
    CANDIDATE_PLATFORM_CAPABILITY_SCHEMA_VERSION,
    CandidatePlatformCapabilityState,
)
from .candidate_platform_capability_repository import (
    CandidatePlatformCapabilityRepository,
)
from .candidate_platform_connector import PLATFORM_OPERATIONS
from .career_store import CareerRepository


CANDIDATE_PLATFORM_CAPABILITY_WEB_CONTRACT = (
    "candidate_platform_capability_web_v1"
)

_LOCAL_PATH = re.compile(
    r"(?i)(?:(?<![a-z0-9])[a-z]:[\\/]|file:/{1,3}|\\\\|"
    r"/(?:home|users|tmp|private)/)"
)
_KNOWN_PLATFORMS: dict[str, dict[str, Any]] = {
    "zhilian_candidate": {
        "displayName": "智联招聘（候选人端）",
        "connectorCodePresent": True,
        "connectorVersion": "1.0.0-preview",
        "contractReadOnly": True,
        "contractCapabilities": sorted(PLATFORM_OPERATIONS),
        "liveSiteTested": False,
        "verificationLevel": "offline_fixture_only",
        "verificationLabel": "仅离线样本和假运行时通过，尚未进行智联实站验收",
    },
}


def _status_code(state: CandidatePlatformCapabilityState | None) -> str:
    if state is None or not state.declared:
        return "not_declared"
    if state.risk_paused:
        return "risk_paused"
    if not state.installed:
        return "not_installed"
    if not state.logged_in:
        return "not_logged_in"
    if not state.tested:
        return "not_tested"
    if state.available:
        return "read_only_available"
    return "unavailable"


def _assert_public_projection(value: object, *, key: str = "") -> None:
    if key.casefold() in {
        "path",
        "databasepath",
        "sourcepath",
        "localpath",
        "password",
        "token",
        "cookie",
    }:
        raise RuntimeError(
            f"platform capability Web projection contains private key: {key}"
        )
    if isinstance(value, Mapping):
        for nested_key, nested_value in value.items():
            _assert_public_projection(nested_value, key=str(nested_key))
        return
    if isinstance(value, (list, tuple)):
        for item in value:
            _assert_public_projection(item, key=key)
        return
    if isinstance(value, str) and _LOCAL_PATH.search(value):
        raise RuntimeError(
            "platform capability Web projection contains a local filesystem path"
        )


class CandidatePlatformCapabilityWebFacade:
    """Read-only Web projection for persisted platform capability truth."""

    def __init__(self, career_repository: CareerRepository) -> None:
        self.career_repository = career_repository
        self.repository = CandidatePlatformCapabilityRepository(
            career_repository.path
        )
        self.repository.verify_schema()

    @staticmethod
    def _platform_projection(
        platform_id: str,
        state: CandidatePlatformCapabilityState | None,
    ) -> dict[str, Any]:
        metadata = _KNOWN_PLATFORMS.get(platform_id, {})
        missing_reasons = (
            "not_declared",
            "not_installed",
            "not_logged_in",
            "not_tested",
        )
        declared_capabilities = (
            list(state.declared_capabilities) if state is not None else []
        )
        tested_capabilities = (
            list(state.tested_capabilities) if state is not None else []
        )
        live_site_tested = bool(metadata.get("liveSiteTested", False))
        if platform_id == "zhilian_candidate":
            live_site_tested = False
        projection = {
            "platformId": platform_id,
            "displayName": str(metadata.get("displayName", platform_id)),
            "connectorVersion": (
                state.connector_version
                if state is not None
                else str(metadata.get("connectorVersion", "unregistered"))
            ),
            "profileScope": (
                state.profile_scope
                if state is not None
                else f"project_browser_profile:{platform_id}"
            ),
            "connectorCodePresent": bool(
                metadata.get("connectorCodePresent", state is not None)
            ),
            "declared": bool(state.declared) if state is not None else False,
            "yamlEnabledHint": (
                bool(state.declaration_enabled_hint)
                if state is not None
                else False
            ),
            "installed": bool(state.installed) if state is not None else False,
            "loggedIn": bool(state.logged_in) if state is not None else False,
            "tested": bool(state.tested) if state is not None else False,
            "readOnly": bool(state.read_only) if state is not None else False,
            "prefill": bool(state.prefill) if state is not None else False,
            "communication": (
                bool(state.communication) if state is not None else False
            ),
            "riskPaused": (
                bool(state.risk_paused) if state is not None else False
            ),
            "lastSuccessAt": state.last_success_at if state is not None else "",
            "lastErrorCode": state.last_error_code if state is not None else "",
            "lastObservedAt": (
                state.last_observed_at if state is not None else ""
            ),
            "revision": state.revision if state is not None else 0,
            "available": state.available if state is not None else False,
            "availabilityReasonCodes": (
                list(state.availability_reason_codes)
                if state is not None
                else list(missing_reasons)
            ),
            "declaredCapabilities": declared_capabilities,
            "testedCapabilities": tested_capabilities,
            "contractReadOnly": bool(metadata.get("contractReadOnly", True)),
            "contractCapabilities": list(
                metadata.get("contractCapabilities", declared_capabilities)
            ),
            "liveSiteTested": live_site_tested,
            "verificationLevel": str(
                metadata.get(
                    "verificationLevel",
                    (
                        "runtime_evidence_without_live_site_attestation"
                        if state is not None and state.tested
                        else "not_tested"
                    ),
                )
            ),
            "verificationLabel": str(
                metadata.get(
                    "verificationLabel",
                    "尚未记录独立的实站验收证据",
                )
            ),
            "statusCode": _status_code(state),
            "externalWritesEnabled": False,
            "externalWrite": False,
        }
        if projection["available"] != (
            projection["declared"]
            and projection["installed"]
            and projection["loggedIn"]
            and projection["tested"]
            and projection["readOnly"]
            and not projection["riskPaused"]
        ):
            raise RuntimeError("platform availability projection is inconsistent")
        return projection

    def workspace(self) -> dict[str, Any]:
        states = {state.platform_id: state for state in self.repository.list_states()}
        platform_ids = sorted(set(_KNOWN_PLATFORMS) | set(states))
        platforms = [
            self._platform_projection(platform_id, states.get(platform_id))
            for platform_id in platform_ids
        ]
        workspace = {
            "contractVersion": CANDIDATE_PLATFORM_CAPABILITY_WEB_CONTRACT,
            "schemaVersion": CANDIDATE_PLATFORM_CAPABILITY_SCHEMA_VERSION,
            "generatedAt": datetime.now(timezone.utc).isoformat(),
            "summary": {
                "platformCount": len(platforms),
                "declaredCount": sum(bool(item["declared"]) for item in platforms),
                "installedCount": sum(bool(item["installed"]) for item in platforms),
                "loggedInCount": sum(bool(item["loggedIn"]) for item in platforms),
                "testedCount": sum(bool(item["tested"]) for item in platforms),
                "readOnlyAvailableCount": sum(
                    bool(item["available"]) for item in platforms
                ),
                "riskPausedCount": sum(
                    bool(item["riskPaused"]) for item in platforms
                ),
                "liveSiteTestedCount": sum(
                    bool(item["liveSiteTested"]) for item in platforms
                ),
            },
            "platforms": platforms,
            "policy": {
                "candidateOnly": True,
                "yamlEnabledDoesNotMeanAvailable": True,
                "declaredDoesNotMeanInstalled": True,
                "installedDoesNotMeanLoggedIn": True,
                "loggedInDoesNotMeanTested": True,
                "testedDoesNotMeanLiveSiteTested": True,
                "captchaAndRiskRequirePause": True,
                "readAndPreviewOnly": True,
                "externalWritesEnabled": False,
            },
            "externalWrite": False,
        }
        _assert_public_projection(workspace)
        return workspace
