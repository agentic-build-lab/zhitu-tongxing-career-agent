from __future__ import annotations

import math
from typing import Any, Protocol
from uuid import uuid4

from .candidate_location_models import (
    AuthorizationStatus,
    CandidateLocationAnchor,
    CommuteAssessment,
    CommuteAssessmentState,
    CommuteConfidence,
    CommutePreference,
    LOCATION_PRECISION_RANK,
    LocationPrecision,
    LocationStorageAuthorization,
    OpportunityLocation,
    PreferredRegion,
    PrivateCandidateLocation,
    RecruitmentProcessPreference,
    RouteAuthorization,
    RouteRequest,
    RouteResult,
    TransportMode,
    semantic_fingerprint,
)
from .candidate_location_repository import (
    CandidateLocationAuthorizationError,
    CandidateLocationRepository,
)


class RouteProvider(Protocol):
    """Injectable boundary. This module never creates a network-backed provider."""

    name: str
    supported_transport_modes: tuple[str, ...]
    max_precision: str

    def calculate_route(self, request: RouteRequest) -> RouteResult: ...


def _same_division(left: Any, right: Any) -> bool:
    if left is None or right is None:
        return False
    left_code = left.code.strip().casefold()
    right_code = right.code.strip().casefold()
    if left_code and right_code:
        return left_code == right_code
    left_name = left.name.strip().casefold()
    right_name = right.name.strip().casefold()
    return bool(left_name and right_name and left_name == right_name)


def _has_administrative_comparison(
    anchor: CandidateLocationAnchor | None,
    destination: OpportunityLocation,
) -> bool:
    if anchor is None:
        return False
    pairs = (
        (anchor.county, destination.county),
        (anchor.district, destination.district),
        (anchor.city, destination.city),
        (anchor.province, destination.province),
        (anchor.country, destination.country),
    )
    return any(left is not None and right is not None for left, right in pairs)


def _administrative_relation(
    anchor: CandidateLocationAnchor,
    destination: OpportunityLocation,
) -> str:
    for label, left, right in (
        ("county", anchor.county, destination.county),
        ("district", anchor.district, destination.district),
        ("city", anchor.city, destination.city),
        ("province", anchor.province, destination.province),
        ("country", anchor.country, destination.country),
    ):
        if left is not None and right is not None:
            if _same_division(left, right):
                return f"same_{label}"
            return f"different_{label}"
    return ""


def _haversine_km(
    latitude_a: float,
    longitude_a: float,
    latitude_b: float,
    longitude_b: float,
) -> float:
    radius_km = 6371.0088
    lat_a = math.radians(latitude_a)
    lat_b = math.radians(latitude_b)
    delta_latitude = lat_b - lat_a
    delta_longitude = math.radians(longitude_b - longitude_a)
    haversine = (
        math.sin(delta_latitude / 2) ** 2
        + math.cos(lat_a)
        * math.cos(lat_b)
        * math.sin(delta_longitude / 2) ** 2
    )
    return round(
        radius_km * 2 * math.atan2(math.sqrt(haversine), math.sqrt(1 - haversine)),
        2,
    )


class CandidateLocationService:
    """Privacy-gated location preferences and fail-closed commute assessment."""

    def __init__(self, repository: CandidateLocationRepository) -> None:
        self.repository = repository

    def snapshot(
        self,
        profile_id: str = "primary",
        *,
        route_provider: RouteProvider | None = None,
    ) -> dict[str, Any]:
        capabilities: list[dict[str, Any]] = []
        if route_provider is not None:
            capabilities.append(
                {
                    "providerName": route_provider.name,
                    "transportModes": list(route_provider.supported_transport_modes),
                    "maxPrecision": route_provider.max_precision,
                    "available": True,
                }
            )
        return self.repository.public_snapshot(
            profile_id,
            provider_capabilities=capabilities,
        )

    def safe_model_context(self, profile_id: str = "primary") -> dict[str, Any]:
        """A projection intentionally unable to read or reveal private values."""

        snapshot = self.repository.public_snapshot(profile_id)
        return {
            "recruitmentProcessPreference": snapshot[
                "recruitmentProcessPreference"
            ],
            "candidateLocationAnchors": snapshot["candidateLocationAnchors"],
            "preferredRegions": snapshot["preferredRegions"],
            "commutePreference": snapshot["commutePreference"],
            "privacy": snapshot["privacy"],
        }

    def save_recruitment_process_preference(
        self,
        preference: RecruitmentProcessPreference,
        *,
        expected_version: int | None = None,
        expected_fingerprint: str | None = None,
    ) -> dict[str, Any]:
        return self.repository.save_recruitment_process_preference(
            preference,
            expected_version=expected_version,
            expected_fingerprint=expected_fingerprint,
        ).to_public_dict()

    def save_commute_preference(
        self,
        preference: CommutePreference,
        *,
        expected_version: int | None = None,
        expected_fingerprint: str | None = None,
    ) -> dict[str, Any]:
        return self.repository.save_commute_preference(
            preference,
            expected_version=expected_version,
            expected_fingerprint=expected_fingerprint,
        ).to_public_dict()

    def save_preferred_region(
        self,
        region: PreferredRegion,
        *,
        expected_version: int | None = None,
        expected_collection_fingerprint: str | None = None,
    ) -> dict[str, Any]:
        return self.repository.save_preferred_region(
            region,
            expected_version=expected_version,
            expected_collection_fingerprint=expected_collection_fingerprint,
        ).to_public_dict()

    def save_candidate_location_anchor(
        self,
        anchor: CandidateLocationAnchor,
        *,
        expected_version: int | None = None,
        expected_collection_fingerprint: str | None = None,
    ) -> dict[str, Any]:
        """Save administrative-only data; private data uses a separate method."""

        anchor.has_private_location = False
        if LOCATION_PRECISION_RANK[anchor.saved_precision] > LOCATION_PRECISION_RANK[
            LocationPrecision.COUNTY.value
        ]:
            raise ValueError("行政区位置锚点不能声明私有精度")
        stored = self.repository.save_candidate_location_anchor(
            anchor,
            expected_version=expected_version,
            expected_collection_fingerprint=expected_collection_fingerprint,
        )
        return stored.to_public_dict()

    def grant_location_storage_authorization(
        self,
        *,
        profile_id: str = "primary",
        max_precision: str,
        purpose: str = "candidate_location_storage",
        confirmed: bool,
    ) -> dict[str, Any]:
        if not confirmed:
            raise PermissionError("本地保存精确位置需要独立明确授权")
        authorization = LocationStorageAuthorization(
            authorization_id=f"location_storage_auth_{uuid4().hex}",
            profile_id=profile_id.strip() or "primary",
            max_precision=max_precision,
            purpose=purpose,
        )
        return self.repository.grant_location_storage_authorization(
            authorization
        ).to_public_dict()

    def save_private_location(
        self,
        anchor_id: str,
        *,
        private_location: PrivateCandidateLocation,
        storage_authorization_id: str,
        expected_anchor_version: int,
    ) -> dict[str, Any]:
        """Dedicated private write: no private value is ever returned."""

        current = self.repository.get_candidate_location_anchor(anchor_id)
        if current is None:
            raise KeyError("候选人位置锚点不存在")
        public_copy = CandidateLocationAnchor.from_dict(
            {
                **current.semantic_dict(),
                "profile_id": current.profile_id,
                "version": current.version,
                "actor": current.actor,
                "source": current.source,
                "created_at": current.created_at,
            }
        )
        stored = self.repository.save_candidate_location_anchor(
            public_copy,
            private_location=private_location,
            storage_authorization_id=storage_authorization_id,
            expected_version=expected_anchor_version,
        )
        return stored.to_public_dict()

    def purge_private_location(
        self,
        anchor_id: str,
        *,
        expected_anchor_version: int,
        storage_authorization_id: str,
    ) -> dict[str, Any]:
        count = self.repository.purge_private_candidate_location(
            anchor_id,
            expected_anchor_version=expected_anchor_version,
            storage_authorization_id=storage_authorization_id,
        )
        anchor = self.repository.get_candidate_location_anchor(anchor_id)
        return {
            "anchorId": anchor_id,
            "purged": count > 0,
            "purgedValueCount": count,
            "anchor": anchor.to_public_dict() if anchor else None,
        }

    def revoke_location_storage_authorization(
        self,
        authorization_id: str,
    ) -> dict[str, Any]:
        return self.repository.revoke_location_storage_authorization(
            authorization_id,
            purge_private_values=True,
        ).to_public_dict()

    def save_opportunity_location(
        self,
        location: OpportunityLocation,
        *,
        expected_version: int | None = None,
    ) -> dict[str, Any]:
        return self.repository.save_opportunity_location(
            location,
            expected_version=expected_version,
        ).to_public_dict()

    def grant_route_authorization(
        self,
        *,
        profile_id: str = "primary",
        provider_name: str,
        max_precision: str,
        purpose: str = "commute_assessment",
        single_use: bool = False,
        confirmed: bool,
    ) -> dict[str, Any]:
        if not confirmed:
            raise PermissionError("向路线提供方发送位置需要独立明确授权")
        authorization = RouteAuthorization(
            authorization_id=f"route_auth_{uuid4().hex}",
            profile_id=profile_id.strip() or "primary",
            provider_name=provider_name,
            max_precision=max_precision,
            purpose=purpose,
            single_use=single_use,
        )
        return self.repository.grant_route_authorization(
            authorization
        ).to_public_dict()

    def revoke_route_authorization(self, authorization_id: str) -> dict[str, Any]:
        return self.repository.revoke_route_authorization(
            authorization_id
        ).to_public_dict()

    @staticmethod
    def _authorization_reason(
        repository: CandidateLocationRepository,
        authorization_id: str,
        *,
        profile_id: str,
        provider_name: str,
        precision: str,
    ) -> str:
        if not authorization_id:
            return "route_authorization_required"
        authorization = repository.get_route_authorization(authorization_id)
        if authorization is None:
            return "route_authorization_required"
        if authorization.status != AuthorizationStatus.GRANTED.value:
            return "route_authorization_revoked"
        if authorization.profile_id != profile_id:
            return "route_authorization_required"
        if authorization.provider_name != provider_name:
            return "provider_mismatch"
        if LOCATION_PRECISION_RANK[authorization.max_precision] < LOCATION_PRECISION_RANK[precision]:
            return "precision_not_authorized"
        return "route_authorization_required"

    @staticmethod
    def _annual_commute_range(
        minutes_min: int,
        minutes_max: int,
        preference: CommutePreference | None,
    ) -> tuple[float | None, float | None]:
        if preference is None or preference.onsite_days_per_week is None:
            return None, None
        days = preference.onsite_days_per_week
        return (
            round(minutes_min * 2 * days * 52 / 60, 2),
            round(minutes_max * 2 * days * 52 / 60, 2),
        )

    def assess_commute(
        self,
        *,
        profile_id: str,
        opportunity_id: str,
        transport_mode: str,
        anchor_id: str = "",
        one_time_origin: PrivateCandidateLocation | None = None,
        route_provider: RouteProvider | None = None,
        route_authorization_id: str = "",
    ) -> dict[str, Any]:
        """Assess without persisting or echoing an optional one-time origin."""

        normalized_profile_id = profile_id.strip() or "primary"
        if transport_mode not in {item.value for item in TransportMode}:
            raise ValueError("交通方式无效")
        if one_time_origin is not None:
            one_time_origin.validate()
        destination = self.repository.get_opportunity_location(opportunity_id)
        if destination is None:
            if (
                self.repository.career_repository.get_opportunity(opportunity_id)
                is None
            ):
                raise KeyError("岗位不存在")
            missing_assessment = CommuteAssessment(
                assessment_id=f"commute_assessment_{uuid4().hex}",
                profile_id=normalized_profile_id,
                opportunity_id=opportunity_id,
                state=CommuteAssessmentState.UNKNOWN.value,
                transport_mode=transport_mode,
                confidence=CommuteConfidence.UNKNOWN.value,
                reason_codes=["address_insufficient"],
                input_fingerprint=semantic_fingerprint(
                    {
                        "profile_id": normalized_profile_id,
                        "opportunity_id": opportunity_id,
                        "opportunity_location": "missing",
                        "origin_kind": (
                            "one_time_private" if one_time_origin else "not_read"
                        ),
                        "origin_precision": (
                            one_time_origin.precision if one_time_origin else ""
                        ),
                        "transport_mode": transport_mode,
                    }
                ),
            )
            return self.repository.save_commute_assessment(
                missing_assessment
            ).to_public_dict()
        anchor = (
            self.repository.get_candidate_location_anchor(anchor_id)
            if anchor_id
            else None
        )
        if anchor is not None and anchor.profile_id != normalized_profile_id:
            raise PermissionError("位置锚点不属于当前档案")
        if one_time_origin is not None:
            origin = one_time_origin
            origin_kind = "one_time_private"
        elif anchor is not None:
            origin = self.repository.load_private_location_for_route(anchor.anchor_id)
            origin_kind = "saved_private" if origin is not None else "administrative"
        else:
            origin = None
            origin_kind = "missing"
        preference = self.repository.get_commute_preference(normalized_profile_id)
        reason_codes: list[str] = []
        route_result: RouteResult | None = None
        destination_route_ready = bool(
            destination.address_sufficient_for_routing
            or (
                destination.latitude is not None
                and destination.longitude is not None
            )
        )
        if route_provider is None:
            reason_codes.append("provider_unavailable")
        elif (
            not route_provider.name.strip()
            or route_provider.max_precision not in LOCATION_PRECISION_RANK
        ):
            reason_codes.append("provider_error")
        elif origin is None or not destination_route_ready:
            reason_codes.append("address_insufficient")
        elif transport_mode not in set(route_provider.supported_transport_modes):
            reason_codes.append("unsupported_transport_mode")
        elif LOCATION_PRECISION_RANK[origin.precision] > LOCATION_PRECISION_RANK[
            route_provider.max_precision
        ]:
            reason_codes.append("precision_not_authorized")
        else:
            try:
                self.repository.claim_route_authorization_for_use(
                    route_authorization_id,
                    profile_id=normalized_profile_id,
                    provider_name=route_provider.name,
                    precision=origin.precision,
                    purpose="commute_assessment",
                )
            except CandidateLocationAuthorizationError:
                reason_codes.append(
                    self._authorization_reason(
                        self.repository,
                        route_authorization_id,
                        profile_id=normalized_profile_id,
                        provider_name=route_provider.name,
                        precision=origin.precision,
                    )
                )
            else:
                try:
                    observed = route_provider.calculate_route(
                        RouteRequest(
                            origin=origin,
                            destination=destination,
                            transport_mode=transport_mode,
                            max_transfers=(
                                preference.max_transfers if preference else None
                            ),
                        )
                    )
                    observed.validate()
                    if (
                        observed.provider_name != route_provider.name
                        or observed.transport_mode != transport_mode
                    ):
                        raise ValueError("路线结果提供方或交通方式不匹配")
                    route_result = observed
                except Exception:
                    # Provider exception details can contain request data. Never persist them.
                    reason_codes.append("provider_error")

        if route_result is not None:
            annual_min, annual_max = self._annual_commute_range(
                route_result.one_way_minutes_min,
                route_result.one_way_minutes_max,
                preference,
            )
            meets_preference = (
                route_result.one_way_minutes_max <= preference.max_one_way_minutes
                if preference is not None and preference.max_one_way_minutes > 0
                else None
            )
            assessment = CommuteAssessment(
                assessment_id=f"commute_assessment_{uuid4().hex}",
                profile_id=normalized_profile_id,
                opportunity_id=opportunity_id,
                state=CommuteAssessmentState.ROUTE.value,
                transport_mode=transport_mode,
                one_way_minutes_min=route_result.one_way_minutes_min,
                one_way_minutes_max=route_result.one_way_minutes_max,
                provider_name=route_result.provider_name,
                confidence=route_result.confidence,
                meets_preference=meets_preference,
                annual_commute_hours_min=annual_min,
                annual_commute_hours_max=annual_max,
                reason_codes=reason_codes,
            )
        elif (
            origin is not None
            and origin.latitude is not None
            and origin.longitude is not None
            and destination.latitude is not None
            and destination.longitude is not None
        ):
            assessment = CommuteAssessment(
                assessment_id=f"commute_assessment_{uuid4().hex}",
                profile_id=normalized_profile_id,
                opportunity_id=opportunity_id,
                state=CommuteAssessmentState.STRAIGHT_LINE.value,
                transport_mode=transport_mode,
                straight_line_km=_haversine_km(
                    float(origin.latitude),
                    float(origin.longitude),
                    float(destination.latitude),
                    float(destination.longitude),
                ),
                confidence=CommuteConfidence.LOW.value,
                reason_codes=[*reason_codes, "straight_line_only"],
            )
        elif _has_administrative_comparison(anchor, destination):
            administrative_relation = _administrative_relation(anchor, destination)  # type: ignore[arg-type]
            assessment = CommuteAssessment(
                assessment_id=f"commute_assessment_{uuid4().hex}",
                profile_id=normalized_profile_id,
                opportunity_id=opportunity_id,
                state=CommuteAssessmentState.ADMINISTRATIVE.value,
                transport_mode=transport_mode,
                confidence=CommuteConfidence.LOW.value,
                reason_codes=[
                    *reason_codes,
                    "administrative_only",
                    administrative_relation,
                ],
            )
        else:
            if "address_insufficient" not in reason_codes:
                reason_codes.append("address_insufficient")
            assessment = CommuteAssessment(
                assessment_id=f"commute_assessment_{uuid4().hex}",
                profile_id=normalized_profile_id,
                opportunity_id=opportunity_id,
                state=CommuteAssessmentState.UNKNOWN.value,
                transport_mode=transport_mode,
                confidence=CommuteConfidence.UNKNOWN.value,
                reason_codes=reason_codes,
            )
        assessment.input_fingerprint = semantic_fingerprint(
            {
                "profile_id": normalized_profile_id,
                "opportunity_location_fingerprint": destination.fingerprint(),
                "anchor_id": anchor.anchor_id if anchor else "",
                "anchor_version": anchor.version if anchor else 0,
                # Deliberately do not hash one-time address or coordinates.
                "origin_kind": origin_kind,
                "origin_precision": origin.precision if origin else "",
                "commute_preference_fingerprint": (
                    preference.fingerprint() if preference else ""
                ),
                "transport_mode": transport_mode,
            }
        )
        stored = self.repository.save_commute_assessment(assessment)
        return stored.to_public_dict()
