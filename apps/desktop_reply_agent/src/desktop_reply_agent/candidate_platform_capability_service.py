from __future__ import annotations

from typing import Any

from .candidate_platform_capability_models import (
    BASELINE_TESTED_OPERATIONS,
    COMMUNICATION_TESTED_OPERATIONS,
    CandidatePlatformCapabilityAuthorizationError,
    CandidatePlatformCapabilityState,
    CandidatePlatformCapabilityStateError,
    utc_now_iso,
)
from .candidate_platform_capability_repository import (
    CandidatePlatformCapabilityRepository,
)
from .candidate_platform_connector import (
    PLATFORM_OPERATIONS,
    PlatformConnectorCapabilities,
    PlatformSessionSnapshot,
)


RISK_CLEAR_CONFIRMATION = "I_RESOLVED_PLATFORM_VERIFICATION_IN_PROJECT_PROFILE"
RISK_PAUSE_ERROR_CODES = frozenset(
    {
        "verification_required",
        "captcha_required",
        "risk_paused",
        "http_403",
        "frequent_access",
        "abnormal_access",
        "account_restricted",
        "login_security_challenge",
    }
)


def _derived_flags(
    tested_capabilities: tuple[str, ...],
) -> tuple[bool, bool, bool]:
    values = set(tested_capabilities)
    return (
        BASELINE_TESTED_OPERATIONS <= values,
        "application_prefill_preview" in values,
        COMMUNICATION_TESTED_OPERATIONS <= values,
    )


class CandidatePlatformCapabilityService:
    """Advance platform truth only from explicit declaration/runtime evidence."""

    def __init__(self, repository: CandidatePlatformCapabilityRepository) -> None:
        self.repository = repository

    def declare_from_manifest(
        self,
        *,
        platform_id: str,
        connector_version: str,
        declared_capabilities: tuple[str, ...],
        yaml_enabled_hint: bool,
        observed_at: str | None = None,
    ) -> CandidatePlatformCapabilityState:
        """Record a declaration; YAML enabled never marks installation/usability."""

        timestamp = observed_at or utc_now_iso()
        normalized_id = platform_id.strip().casefold()
        normalized_capabilities = tuple(sorted(set(declared_capabilities)))
        if not normalized_capabilities or not set(normalized_capabilities) <= (
            PLATFORM_OPERATIONS
        ):
            raise ValueError("manifest declares unknown or empty capabilities")
        current = self.repository.get(normalized_id)
        if current is None:
            state = CandidatePlatformCapabilityState(
                platform_id=normalized_id,
                connector_version=connector_version.strip(),
                profile_scope=f"project_browser_profile:{normalized_id}",
                declared=True,
                declaration_enabled_hint=bool(yaml_enabled_hint),
                installed=False,
                logged_in=False,
                tested=False,
                read_only=True,
                prefill=False,
                communication=False,
                risk_paused=False,
                declared_capabilities=normalized_capabilities,
                tested_capabilities=(),
                last_success_at="",
                last_error_code="not_installed",
                last_observed_at=timestamp,
                revision=1,
                external_writes_enabled=False,
            )
            return self.repository.create(
                state,
                action="declaration_recorded",
                actor="system",
                payload={
                    "yamlEnabledHint": bool(yaml_enabled_hint),
                    "declaredCapabilities": list(normalized_capabilities),
                    "available": False,
                    "externalWritesEnabled": False,
                },
            )

        version_changed = current.connector_version != connector_version.strip()
        tested_capabilities = (
            ()
            if version_changed
            else tuple(
                operation
                for operation in current.tested_capabilities
                if operation in normalized_capabilities
            )
        )
        tested, prefill, communication = _derived_flags(tested_capabilities)
        updated = current.evolve(
            observed_at=timestamp,
            connector_version=connector_version.strip(),
            declared=True,
            declaration_enabled_hint=bool(yaml_enabled_hint),
            installed=(False if version_changed else current.installed),
            logged_in=(False if version_changed else current.logged_in),
            tested=tested,
            prefill=prefill,
            communication=communication,
            # A connector update is never evidence that the platform/account
            # risk has cleared.  Only clear_risk_pause(actor="user", ...) may
            # release this circuit breaker.
            risk_paused=current.risk_paused,
            declared_capabilities=normalized_capabilities,
            tested_capabilities=tested_capabilities,
            last_success_at=("" if version_changed else current.last_success_at),
            last_error_code=(
                "connector_version_changed"
                if version_changed
                else current.last_error_code
            ),
        )
        return self.repository.update(
            updated,
            expected_revision=current.revision,
            action="declaration_updated",
            actor="system",
            payload={
                "yamlEnabledHint": bool(yaml_enabled_hint),
                "connectorVersionChanged": version_changed,
                "available": updated.available,
                "externalWritesEnabled": False,
            },
        )

    def record_installed_connector(
        self,
        capabilities: PlatformConnectorCapabilities,
        *,
        expected_revision: int,
        observed_at: str | None = None,
    ) -> CandidatePlatformCapabilityState:
        capabilities.validate()
        current = self.repository.get(capabilities.platform_id)
        if current is None:
            raise CandidatePlatformCapabilityStateError(
                "connector must be declared before installation"
            )
        if current.revision != expected_revision:
            from .candidate_platform_capability_models import (
                CandidatePlatformCapabilityConflictError,
            )

            raise CandidatePlatformCapabilityConflictError(
                expected_revision,
                current.revision,
            )
        if current.connector_version != capabilities.connector_version:
            raise CandidatePlatformCapabilityStateError(
                "installed connector version differs from its declaration"
            )
        version_changed = False
        declared = tuple(sorted(capabilities.operations))
        if set(declared) != set(current.declared_capabilities):
            raise CandidatePlatformCapabilityStateError(
                "installed connector capabilities differ from the declaration"
            )
        tested_capabilities = () if version_changed else current.tested_capabilities
        tested, prefill, communication = _derived_flags(tested_capabilities)
        updated = current.evolve(
            observed_at=observed_at,
            connector_version=capabilities.connector_version,
            installed=True,
            logged_in=(False if version_changed else current.logged_in),
            tested=tested,
            read_only=capabilities.read_only,
            prefill=prefill,
            communication=communication,
            risk_paused=(False if version_changed else current.risk_paused),
            declared_capabilities=declared,
            tested_capabilities=tested_capabilities,
            last_success_at=("" if version_changed else current.last_success_at),
            last_error_code="login_not_observed",
            external_writes_enabled=False,
        )
        return self.repository.update(
            updated,
            expected_revision=expected_revision,
            action="connector_installed",
            actor="system",
            payload={
                "connectorVersion": capabilities.connector_version,
                "profileScope": capabilities.project_profile_scope,
                "networkRouteId": capabilities.network_route_id,
                "readOnly": True,
                "externalWritesEnabled": False,
            },
        )

    def record_session_observation(
        self,
        snapshot: PlatformSessionSnapshot,
        *,
        expected_revision: int,
    ) -> CandidatePlatformCapabilityState:
        snapshot.validate()
        current = self.repository.get(snapshot.platform_id)
        if current is None or not current.installed:
            raise CandidatePlatformCapabilityStateError(
                "session observation requires an installed connector"
            )
        if current.revision != expected_revision:
            from .candidate_platform_capability_models import (
                CandidatePlatformCapabilityConflictError,
            )

            raise CandidatePlatformCapabilityConflictError(
                expected_revision,
                current.revision,
            )
        if snapshot.profile_scope != current.profile_scope:
            raise CandidatePlatformCapabilityStateError(
                "session observation belongs to another browser profile"
            )
        tested_capabilities = list(current.tested_capabilities)
        logged_in = snapshot.login_state == "logged_in"
        if logged_in and "login_status" not in tested_capabilities:
            tested_capabilities.append("login_status")
        tested_tuple = tuple(sorted(tested_capabilities))
        tested, prefill, communication = _derived_flags(tested_tuple)
        error_code = {
            "logged_in": "",
            "logged_out": "login_required",
            "verification_required": "verification_required",
            "risk_paused": "risk_paused",
            "unknown": "login_state_unknown",
        }[snapshot.login_state]
        updated = current.evolve(
            observed_at=snapshot.observed_at,
            logged_in=logged_in,
            tested=tested,
            prefill=prefill,
            communication=communication,
            risk_paused=snapshot.risk_paused,
            tested_capabilities=tested_tuple,
            last_success_at=(
                snapshot.observed_at if logged_in else current.last_success_at
            ),
            last_error_code=error_code,
        )
        return self.repository.update(
            updated,
            expected_revision=expected_revision,
            action="session_observed",
            actor="connector",
            payload={
                "loginState": snapshot.login_state,
                "reasonCodes": list(snapshot.reason_codes),
                "riskPaused": snapshot.risk_paused,
                "externalWritePerformed": False,
            },
        )

    def record_operation_success(
        self,
        platform_id: str,
        operation: str,
        *,
        expected_revision: int,
        succeeded_at: str | None = None,
    ) -> CandidatePlatformCapabilityState:
        if operation not in PLATFORM_OPERATIONS or operation == "login_status":
            raise ValueError("operation success must name a non-login capability")
        current = self.repository.get(platform_id)
        if current is None:
            raise CandidatePlatformCapabilityStateError(
                "platform capability state does not exist"
            )
        if current.revision != expected_revision:
            from .candidate_platform_capability_models import (
                CandidatePlatformCapabilityConflictError,
            )

            raise CandidatePlatformCapabilityConflictError(
                expected_revision,
                current.revision,
            )
        if not current.installed or not current.logged_in or current.risk_paused:
            raise CandidatePlatformCapabilityStateError(
                "operation success requires installed, logged-in, non-paused state"
            )
        if operation not in current.declared_capabilities:
            raise CandidatePlatformCapabilityStateError(
                "operation was not declared by this connector"
            )
        tested_tuple = tuple(
            sorted(set(current.tested_capabilities) | {operation})
        )
        tested, prefill, communication = _derived_flags(tested_tuple)
        timestamp = succeeded_at or utc_now_iso()
        updated = current.evolve(
            observed_at=timestamp,
            tested=tested,
            prefill=prefill,
            communication=communication,
            tested_capabilities=tested_tuple,
            last_success_at=timestamp,
            last_error_code="",
        )
        return self.repository.update(
            updated,
            expected_revision=expected_revision,
            action="operation_test_succeeded",
            actor="connector",
            payload={
                "operation": operation,
                "tested": tested,
                "prefill": prefill,
                "communication": communication,
                "externalWritePerformed": False,
            },
        )

    def record_operation_failure(
        self,
        platform_id: str,
        operation: str,
        error_code: str,
        *,
        expected_revision: int,
        risk_paused: bool,
        observed_at: str | None = None,
    ) -> CandidatePlatformCapabilityState:
        if operation not in PLATFORM_OPERATIONS:
            raise ValueError("failed operation is invalid")
        current = self.repository.get(platform_id)
        if current is None:
            raise CandidatePlatformCapabilityStateError(
                "platform capability state does not exist"
            )
        if current.revision != expected_revision:
            from .candidate_platform_capability_models import (
                CandidatePlatformCapabilityConflictError,
            )

            raise CandidatePlatformCapabilityConflictError(
                expected_revision,
                current.revision,
            )
        normalized_error_code = error_code.strip().casefold()
        forced_risk_pause = bool(
            risk_paused or normalized_error_code in RISK_PAUSE_ERROR_CODES
        )
        updated = current.evolve(
            observed_at=observed_at,
            logged_in=(False if forced_risk_pause else current.logged_in),
            risk_paused=forced_risk_pause,
            last_error_code=normalized_error_code,
        )
        return self.repository.update(
            updated,
            expected_revision=expected_revision,
            action="operation_test_failed",
            actor="connector",
            payload={
                "operation": operation,
                "errorCode": updated.last_error_code,
                "riskPaused": updated.risk_paused,
                "externalWritePerformed": False,
            },
        )

    def clear_risk_pause(
        self,
        platform_id: str,
        *,
        expected_revision: int,
        actor: str,
        confirmation: str,
        observed_at: str | None = None,
    ) -> CandidatePlatformCapabilityState:
        if actor != "user" or confirmation != RISK_CLEAR_CONFIRMATION:
            raise CandidatePlatformCapabilityAuthorizationError(
                "only the user may clear risk pause after resolving verification"
            )
        current = self.repository.get(platform_id)
        if current is None:
            raise CandidatePlatformCapabilityStateError(
                "platform capability state does not exist"
            )
        if current.revision != expected_revision:
            from .candidate_platform_capability_models import (
                CandidatePlatformCapabilityConflictError,
            )

            raise CandidatePlatformCapabilityConflictError(
                expected_revision,
                current.revision,
            )
        if not current.risk_paused:
            raise CandidatePlatformCapabilityStateError(
                "platform is not currently risk-paused"
            )
        updated = current.evolve(
            observed_at=observed_at,
            logged_in=False,
            risk_paused=False,
            last_error_code="login_recheck_required",
        )
        return self.repository.update(
            updated,
            expected_revision=expected_revision,
            action="risk_pause_cleared",
            actor="user",
            payload={
                "loginRecheckRequired": True,
                "externalWritesEnabled": False,
            },
        )

    def workspace(self) -> dict[str, Any]:
        states = self.repository.list_states()
        return {
            "contractVersion": "candidate_platform_capability_workspace_v1",
            "platforms": [state.to_dict() for state in states],
            "policy": {
                "yamlEnabledDoesNotMeanAvailable": True,
                "installedDoesNotMeanLoggedIn": True,
                "loggedInDoesNotMeanTested": True,
                "captchaAndRiskRequirePause": True,
                "riskSignalsForcePause": True,
                "connectorUpdateCannotClearRiskPause": True,
                "automaticRetryAfterRisk": False,
                "externalWritesEnabled": False,
            },
        }
