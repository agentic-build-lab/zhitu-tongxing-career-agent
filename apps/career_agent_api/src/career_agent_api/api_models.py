from __future__ import annotations

import math
from typing import Annotated, Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from desktop_reply_agent.codex_control import ARTIFACT_TYPES, WORK_TYPE_RISK


# Trusted server-side view contexts.  This is intentionally not accepted as a
# draft/apply request field; those routes fix source="local_api" themselves.
CandidatePreferenceViewSource = Literal["dashboard", "strategy", "local_api"]


class StrictRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")


def _bounded_json_payload(
    value: dict[str, Any],
    *,
    label: str,
    max_depth: int = 8,
    max_nodes: int = 5_000,
    max_string_length: int = 20_000,
) -> dict[str, Any]:
    """Reject unexpectedly deep or oversized structured model output.

    The API already has a one-megabyte body limit.  This second boundary keeps
    a small body from using pathological nesting or a huge number of tiny
    values, while leaving domain-specific validation to the career workspace.
    """

    nodes = 0

    def walk(item: Any, depth: int) -> None:
        nonlocal nodes
        nodes += 1
        if nodes > max_nodes:
            raise ValueError(f"{label}节点数量不能超过{max_nodes}")
        if depth > max_depth:
            raise ValueError(f"{label}嵌套层级不能超过{max_depth}")
        if isinstance(item, str):
            if len(item) > max_string_length:
                raise ValueError(
                    f"{label}中的单个文本不能超过{max_string_length}个字符"
                )
            return
        if isinstance(item, dict):
            if len(item) > 500:
                raise ValueError(f"{label}中的单个对象字段不能超过500个")
            for key, nested in item.items():
                if not isinstance(key, str) or not key.strip() or len(key) > 128:
                    raise ValueError(f"{label}中的字段名不能为空且不能超过128个字符")
                walk(nested, depth + 1)
            return
        if isinstance(item, list):
            if len(item) > 1_000:
                raise ValueError(f"{label}中的单个列表不能超过1000项")
            for nested in item:
                walk(nested, depth + 1)
            return
        if item is not None and not isinstance(item, (bool, int, float)):
            raise ValueError(f"{label}只能包含JSON兼容值")
        if isinstance(item, float) and not math.isfinite(item):
            raise ValueError(f"{label}不能包含NaN或Infinity")

    walk(value, 0)
    return value


class JobDetailRecordRequest(StrictRequest):
    jd_text: str = Field(min_length=1, max_length=100_000)
    role_responsibilities: str = Field(default="", max_length=40_000)
    source_url: str = Field(min_length=1, max_length=2048)
    source_title: str = Field(min_length=1, max_length=300)
    captured_at: str = Field(default="", max_length=64)
    source_type: str = Field(default="recruitment_platform", max_length=64)


class JobQueryRequest(StrictRequest):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    filters: dict[str, Any] = Field(default_factory=dict)
    sort: list[dict[str, Any]] = Field(default_factory=list, max_length=5)
    limit: int = Field(default=50, ge=1, le=200)

    @model_validator(mode="after")
    def validate_bounded_query(self) -> "JobQueryRequest":
        self.filters = _bounded_json_payload(
            self.filters,
            label="job filters",
            max_depth=4,
            max_nodes=2_000,
            max_string_length=2_000,
        )
        _bounded_json_payload(
            {"sort": self.sort},
            label="job sort",
            max_depth=4,
            max_nodes=200,
            max_string_length=200,
        )
        return self


class JobFilterPresetUpsertRequest(StrictRequest):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    name: str = Field(min_length=1, max_length=120)
    filters: dict[str, Any] = Field(default_factory=dict)
    sort: list[dict[str, Any]] = Field(default_factory=list, max_length=5)
    profile_id: str = Field(
        default="primary",
        alias="profileId",
        min_length=1,
        max_length=128,
    )
    expected_version: int | None = Field(
        default=None,
        ge=0,
        alias="expectedVersion",
    )

    @model_validator(mode="after")
    def validate_bounded_preset(self) -> "JobFilterPresetUpsertRequest":
        self.name = self.name.strip()
        if not self.name or any(character in self.name for character in "\r\n"):
            raise ValueError("preset name cannot be blank or contain a line break")
        self.filters = _bounded_json_payload(
            self.filters,
            label="saved job filters",
            max_depth=4,
            max_nodes=2_000,
            max_string_length=2_000,
        )
        _bounded_json_payload(
            {"sort": self.sort},
            label="saved job sort",
            max_depth=4,
            max_nodes=200,
            max_string_length=200,
        )
        return self


class HrRequirementRecordRequest(StrictRequest):
    message_text: str = Field(min_length=1, max_length=20_000)


class WorkItemCreateRequest(StrictRequest):
    work_type: str
    opportunity_id: str = ""
    conversation_key: str = ""
    priority: int = Field(default=50, ge=0, le=100)
    input_payload: dict[str, Any] = Field(default_factory=dict)

    def validated_work_type(self) -> str:
        normalized = self.work_type.strip()
        if normalized not in WORK_TYPE_RISK:
            allowed = "、".join(sorted(WORK_TYPE_RISK))
            raise ValueError(f"工作类型不受支持，可选值：{allowed}")
        return normalized


class WorkItemClaimRequest(StrictRequest):
    lease_minutes: int = Field(default=30, ge=1, le=240)


class WorkItemCompleteRequest(StrictRequest):
    claim_token: str = Field(min_length=32, max_length=256)
    result_payload: dict[str, Any] = Field(default_factory=dict)


class WorkItemFailureRequest(StrictRequest):
    claim_token: str = Field(min_length=32, max_length=256)
    reason: str = Field(min_length=1, max_length=1000)


class WorkItemCancelRequest(StrictRequest):
    claim_token: str = Field(default="", max_length=256)
    reason: str = Field(default="", max_length=1000)


class ArtifactCreateRequest(StrictRequest):
    claim_token: str = Field(min_length=32, max_length=256)
    artifact_type: str
    content_payload: dict[str, Any]

    def validated_artifact_type(self) -> str:
        normalized = self.artifact_type.strip()
        if normalized not in ARTIFACT_TYPES:
            allowed = "、".join(sorted(ARTIFACT_TYPES))
            raise ValueError(f"产物类型不受支持，可选值：{allowed}")
        if not self.content_payload:
            raise ValueError("产物内容不能为空")
        return normalized


class WorkItemRenewRequest(StrictRequest):
    claim_token: str = Field(min_length=32, max_length=256)
    lease_minutes: int = Field(default=30, ge=1, le=240)


# Local source documents ------------------------------------------------


BoundedIdentifier = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=160),
]
BoundedProfileIdentifier = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=128),
]
Sha256Fingerprint = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        to_lower=True,
        pattern=r"^[0-9a-fA-F]{64}$",
    ),
]
EmptyOrSha256Fingerprint = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        to_lower=True,
        pattern=r"^(?:|[0-9a-fA-F]{64})$",
    ),
]


class AdministrativeDivisionRequest(StrictRequest):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    code: str = Field(default="", max_length=32)
    name: str = Field(default="", max_length=100)
    catalog_source: str = Field(default="", alias="catalogSource", max_length=500)
    catalog_as_of: str = Field(default="", alias="catalogAsOf", max_length=40)

    @model_validator(mode="after")
    def require_code_or_name(self) -> "AdministrativeDivisionRequest":
        self.code = self.code.strip()
        self.name = self.name.strip()
        self.catalog_source = self.catalog_source.strip()
        self.catalog_as_of = self.catalog_as_of.strip()
        if not self.code and not self.name:
            raise ValueError("administrative division needs code or name")
        return self


class RecruitmentProcessPreferenceUpsertRequest(StrictRequest):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    profile_id: BoundedProfileIdentifier = Field(default="primary", alias="profileId")
    expected_fingerprint: EmptyOrSha256Fingerprint = Field(alias="expectedFingerprint")
    interview_modes: list[Literal["online", "onsite", "hybrid"]] = Field(
        default_factory=list,
        alias="interviewModes",
        max_length=3,
    )
    max_interview_rounds: int = Field(default=0, alias="maxInterviewRounds", ge=0, le=20)
    accepts_written_test: bool | None = Field(default=None, alias="acceptsWrittenTest")
    written_test_types: list[
        Literal["coding", "take_home", "aptitude", "case_study", "domain_knowledge", "other"]
    ] = Field(default_factory=list, alias="writtenTestTypes", max_length=6)
    take_home_max_minutes: int = Field(default=0, alias="takeHomeMaxMinutes", ge=0, le=10_080)
    onsite_travel_willingness: Literal[
        "unknown", "none", "local_only", "regional", "domestic"
    ] = Field(default="unknown", alias="onsiteTravelWillingness")


class CommutePreferenceUpsertRequest(StrictRequest):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    profile_id: BoundedProfileIdentifier = Field(default="primary", alias="profileId")
    expected_fingerprint: EmptyOrSha256Fingerprint = Field(alias="expectedFingerprint")
    nearby_search_enabled: bool = Field(default=False, alias="nearbySearchEnabled")
    max_one_way_minutes: int = Field(default=0, alias="maxOneWayMinutes", ge=0, le=1_440)
    transport_modes: list[
        Literal["walking", "bicycle", "public_transit", "driving", "ride_hailing"]
    ] = Field(default_factory=list, alias="transportModes", max_length=5)
    max_transfers: int = Field(default=0, alias="maxTransfers", ge=0, le=20)
    onsite_days_per_week: int | None = Field(default=None, alias="onsiteDaysPerWeek", ge=0, le=7)
    commute_weight: int = Field(default=10, alias="commuteWeight", ge=0, le=100)


class CandidateLocationAnchorUpsertRequest(StrictRequest):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    profile_id: BoundedProfileIdentifier = Field(default="primary", alias="profileId")
    expected_version: int | None = Field(default=None, alias="expectedVersion", ge=0)
    expected_collection_fingerprint: EmptyOrSha256Fingerprint = Field(
        alias="expectedCollectionFingerprint"
    )
    label: str = Field(default="", max_length=100)
    country: AdministrativeDivisionRequest | None = None
    province: AdministrativeDivisionRequest | None = None
    city: AdministrativeDivisionRequest | None = None
    district: AdministrativeDivisionRequest | None = None
    county: AdministrativeDivisionRequest | None = None
    saved_precision: Literal["country", "province", "city", "district", "county"] = Field(
        default="city",
        alias="savedPrecision",
    )


class PreferredRegionUpsertRequest(StrictRequest):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    profile_id: BoundedProfileIdentifier = Field(default="primary", alias="profileId")
    expected_version: int | None = Field(default=None, alias="expectedVersion", ge=0)
    expected_collection_fingerprint: EmptyOrSha256Fingerprint = Field(
        alias="expectedCollectionFingerprint"
    )
    country: AdministrativeDivisionRequest | None = None
    province: AdministrativeDivisionRequest | None = None
    city: AdministrativeDivisionRequest | None = None
    district: AdministrativeDivisionRequest | None = None
    county: AdministrativeDivisionRequest | None = None
    priority: int = Field(default=50, ge=0, le=100)
    accepts_remote: bool = Field(default=False, alias="acceptsRemote")


class LocationStorageAuthorizationCreateRequest(StrictRequest):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    profile_id: BoundedProfileIdentifier = Field(default="primary", alias="profileId")
    max_precision: Literal["station", "landmark", "exact"] = Field(alias="maxPrecision")
    purpose: str = Field(default="candidate_location_storage", min_length=1, max_length=300)
    confirmed: Literal[True]


class PrivateLocationRequest(StrictRequest):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    precision: Literal["station", "landmark", "exact"]
    address_text: str = Field(default="", alias="addressText", max_length=1_000)
    station_text: str = Field(default="", alias="stationText", max_length=300)
    landmark_text: str = Field(default="", alias="landmarkText", max_length=300)
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)

    @model_validator(mode="after")
    def validate_private_location(self) -> "PrivateLocationRequest":
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError("latitude and longitude must be supplied together")
        for value in (self.latitude, self.longitude):
            if value is not None and not math.isfinite(value):
                raise ValueError("coordinates must be finite")
        if not any(
            (
                self.address_text.strip(),
                self.station_text.strip(),
                self.landmark_text.strip(),
                self.latitude is not None,
            )
        ):
            raise ValueError("private location cannot be empty")
        return self


class CandidatePrivateLocationSaveRequest(StrictRequest):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    storage_authorization_id: BoundedIdentifier = Field(alias="storageAuthorizationId")
    expected_anchor_version: int = Field(alias="expectedAnchorVersion", ge=1)
    private_location: PrivateLocationRequest = Field(alias="privateLocation")


class CandidatePrivateLocationPurgeRequest(StrictRequest):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    storage_authorization_id: BoundedIdentifier = Field(alias="storageAuthorizationId")
    expected_anchor_version: int = Field(alias="expectedAnchorVersion", ge=1)


class OpportunityLocationUpsertRequest(StrictRequest):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    expected_version: int = Field(alias="expectedVersion", ge=0)
    raw_text: str = Field(default="", alias="rawText", max_length=2_000)
    source_type: str = Field(default="", alias="sourceType", max_length=100)
    source_reference: str = Field(default="", alias="sourceReference", max_length=2_000)
    country: AdministrativeDivisionRequest | None = None
    province: AdministrativeDivisionRequest | None = None
    city: AdministrativeDivisionRequest | None = None
    district: AdministrativeDivisionRequest | None = None
    county: AdministrativeDivisionRequest | None = None
    structured_precision: Literal[
        "unknown", "country", "province", "city", "district", "county", "station", "landmark", "exact"
    ] = Field(default="unknown", alias="structuredPrecision")
    address_sufficient_for_routing: bool = Field(
        default=False,
        alias="addressSufficientForRouting",
    )
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)

    @model_validator(mode="after")
    def validate_location(self) -> "OpportunityLocationUpsertRequest":
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError("latitude and longitude must be supplied together")
        for value in (self.latitude, self.longitude):
            if value is not None and not math.isfinite(value):
                raise ValueError("coordinates must be finite")
        return self


class RouteAuthorizationCreateRequest(StrictRequest):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    profile_id: BoundedProfileIdentifier = Field(default="primary", alias="profileId")
    provider_name: str = Field(alias="providerName", min_length=1, max_length=100)
    max_precision: Literal["country", "province", "city", "district", "county", "station", "landmark", "exact"] = Field(
        alias="maxPrecision"
    )
    purpose: Literal["commute_assessment"] = "commute_assessment"
    single_use: bool = Field(default=True, alias="singleUse")
    confirmed: Literal[True]


class CommuteAssessmentCreateRequest(StrictRequest):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    profile_id: BoundedProfileIdentifier = Field(default="primary", alias="profileId")
    transport_mode: Literal[
        "walking", "bicycle", "public_transit", "driving", "ride_hailing"
    ] = Field(alias="transportMode")
    use_saved_origin: bool = Field(default=False, alias="useSavedOrigin")
    anchor_id: str = Field(default="", alias="anchorId", max_length=128)
    one_time_origin: PrivateLocationRequest | None = Field(default=None, alias="oneTimeOrigin")
    route_authorization_id: str = Field(default="", alias="routeAuthorizationId", max_length=128)

    @model_validator(mode="after")
    def validate_origin_choice(self) -> "CommuteAssessmentCreateRequest":
        self.anchor_id = self.anchor_id.strip()
        if self.use_saved_origin != bool(self.anchor_id):
            raise ValueError("useSavedOrigin=true requires an explicit anchorId")
        if self.one_time_origin is not None and (
            self.use_saved_origin or self.anchor_id
        ):
            raise ValueError("oneTimeOrigin and saved origin are mutually exclusive")
        return self


class CandidatePreferenceDraftCreateRequest(StrictRequest):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    profile_id: BoundedProfileIdentifier = Field(
        default="primary",
        alias="profileId",
    )
    expected_preference_fingerprint: Sha256Fingerprint = Field(
        alias="expectedPreferenceFingerprint"
    )
    patch: dict[str, Any] | None = None
    undo_previous_version: bool = Field(
        default=False,
        alias="undoPreviousVersion",
    )

    @model_validator(mode="after")
    def validate_operation(self) -> "CandidatePreferenceDraftCreateRequest":
        if self.undo_previous_version == (self.patch is not None):
            raise ValueError("patch与undoPreviousVersion=true必须且只能提供一个")
        if self.patch is not None:
            self.patch = _bounded_json_payload(
                self.patch,
                label="偏好补丁",
                max_depth=3,
                max_nodes=1_000,
                max_string_length=2_000,
            )
        return self


class CandidatePreferenceDraftApplyRequest(StrictRequest):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    expected_preference_fingerprint: Sha256Fingerprint = Field(
        alias="expectedPreferenceFingerprint"
    )
    confirmed: Literal[True]
    authorization_note: str = Field(
        default="",
        max_length=1_000,
        alias="authorizationNote",
    )
    profile_id: BoundedProfileIdentifier = Field(
        default="primary",
        alias="profileId",
    )


class CandidatePreferenceReassessmentRequest(StrictRequest):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    profile_id: BoundedProfileIdentifier = Field(
        default="primary",
        alias="profileId",
    )
BoundedTermCode = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=64),
]


class SourceDocumentListQuery(StrictRequest):
    owner_type: Literal["candidate_profile", "offer_version", "none"]
    owner_id: str = Field(default="", max_length=160)
    document_kind: Literal["", "candidate", "offer", "generic"] = ""
    limit: int = Field(default=100, ge=1, le=200)

    @model_validator(mode="after")
    def validate_owner_scope(self) -> "SourceDocumentListQuery":
        self.owner_id = self.owner_id.strip()
        if self.owner_type == "none" and self.owner_id:
            raise ValueError("无业务归属资料的owner_id必须为空")
        if self.owner_type != "none" and not self.owner_id:
            raise ValueError("候选人或Offer资料必须提供owner_id")
        return self


class SourceDocumentContextQuery(StrictRequest):
    query: str = Field(default="", max_length=2_000)
    term_codes: list[BoundedTermCode] = Field(default_factory=list, max_length=40)
    max_chars: int = Field(default=12_000, ge=1, le=40_000)
    if_none_match: str = Field(
        default="",
        max_length=64,
        pattern=r"^(?:|[0-9a-fA-F]{64})$",
    )


class CandidateDocumentSourceAnchorRequest(StrictRequest):
    segment_id: BoundedIdentifier
    excerpt: str = Field(min_length=1, max_length=500)


class CandidateDocumentClaimProposalRequest(StrictRequest):
    claim_type: Literal[
        "skill",
        "responsibility",
        "quantified_result",
        "experience",
        "education",
        "certificate",
        "achievement",
        "other",
    ]
    statement: str = Field(min_length=1, max_length=2_000)
    canonical_name: str = Field(default="", max_length=200)
    skills: list[Annotated[str, StringConstraints(max_length=200)]] = Field(
        default_factory=list,
        max_length=100,
    )
    tags: list[Annotated[str, StringConstraints(max_length=200)]] = Field(
        default_factory=list,
        max_length=100,
    )
    metrics: list[Annotated[str, StringConstraints(max_length=500)]] = Field(
        default_factory=list,
        max_length=50,
    )
    use_scopes: list[
        Literal["analysis", "resume", "recruiter_chat", "interview"]
    ] = Field(min_length=1, max_length=4)
    source_anchors: list[CandidateDocumentSourceAnchorRequest] = Field(
        min_length=1,
        max_length=5,
    )


class CandidateDocumentEvidenceRecordRequest(StrictRequest):
    evidence_type: Literal[
        "project",
        "work",
        "education",
        "certificate",
        "skill",
        "other",
    ]
    title: str = Field(min_length=1, max_length=200)
    objective: str = Field(default="", max_length=2_000)
    responsibilities: list[Annotated[str, StringConstraints(max_length=1_000)]] = (
        Field(default_factory=list, max_length=50)
    )
    technical_stack: list[Annotated[str, StringConstraints(max_length=200)]] = Field(
        default_factory=list,
        max_length=100,
    )
    challenges: list[Annotated[str, StringConstraints(max_length=1_000)]] = Field(
        default_factory=list,
        max_length=50,
    )
    actions: list[Annotated[str, StringConstraints(max_length=1_000)]] = Field(
        default_factory=list,
        max_length=50,
    )
    verifiable_results: list[
        Annotated[str, StringConstraints(max_length=1_000)]
    ] = Field(default_factory=list, max_length=50)
    retrospective: str = Field(default="", max_length=4_000)
    claims: list[CandidateDocumentClaimProposalRequest] = Field(
        min_length=1,
        max_length=100,
    )

    def gateway_payload(self) -> dict[str, Any]:
        return {
            "evidenceType": self.evidence_type,
            "title": self.title,
            "objective": self.objective,
            "responsibilities": self.responsibilities,
            "technicalStack": self.technical_stack,
            "challenges": self.challenges,
            "actions": self.actions,
            "verifiableResults": self.verifiable_results,
            "retrospective": self.retrospective,
            "claims": [
                {
                    "claimType": claim.claim_type,
                    "statement": claim.statement,
                    "canonicalName": claim.canonical_name,
                    "skills": claim.skills,
                    "tags": claim.tags,
                    "metrics": claim.metrics,
                    "useScopes": claim.use_scopes,
                    "sourceAnchors": [
                        {
                            "segmentId": anchor.segment_id,
                            "excerpt": anchor.excerpt,
                        }
                        for anchor in claim.source_anchors
                    ],
                }
                for claim in self.claims
            ],
        }


class CandidateDocumentProposalRequest(StrictRequest):
    expected_document_fingerprint: Sha256Fingerprint
    profile_id: BoundedProfileIdentifier = "primary"
    records: list[CandidateDocumentEvidenceRecordRequest] = Field(
        min_length=0,
        max_length=20,
    )

    def gateway_proposal(self) -> dict[str, Any]:
        return {"records": [record.gateway_payload() for record in self.records]}


class OfferDocumentClaimProposalRequest(StrictRequest):
    term_code: BoundedTermCode
    value: Any = None
    segment_id: BoundedIdentifier
    source_excerpt: str = Field(min_length=1, max_length=1_000)
    confidence: int = Field(default=80, ge=0, le=100)
    normalization_note: str = Field(default="", max_length=1_000)

    @field_validator("value")
    @classmethod
    def validate_value(cls, value: Any) -> Any:
        if isinstance(value, bool) or value is not None and not isinstance(
            value,
            (str, int, float),
        ):
            raise ValueError("Offer文档条款值只能是文本、数字或null")
        if isinstance(value, str) and len(value) > 2_000:
            raise ValueError("Offer文档条款文本值不能超过2000个字符")
        if isinstance(value, float) and not math.isfinite(value):
            raise ValueError("Offer文档条款值不能是NaN或Infinity")
        return value


class OfferDocumentProposalRequest(StrictRequest):
    expected_document_fingerprint: Sha256Fingerprint
    document_source_type: Literal["offer_document", "contract_document"] = (
        "offer_document"
    )
    claims: list[OfferDocumentClaimProposalRequest] = Field(
        min_length=0,
        max_length=50,
    )


# Learning Center ------------------------------------------------------


class LearningPlanListQuery(StrictRequest):
    profile_id: BoundedProfileIdentifier = "primary"


class LearningPlanCreateRequest(StrictRequest):
    profile_id: BoundedProfileIdentifier = "primary"
    opportunity_id: str = Field(default="", max_length=160)
    weekly_minutes: int = Field(default=300, ge=30, le=10_080)
    duration_days: int = Field(default=14, ge=1, le=365)


class LearningBriefQuery(StrictRequest):
    known_fingerprint: str = Field(
        default="",
        max_length=64,
        pattern=r"^(?:|[0-9a-fA-F]{64})$",
    )
    known_plan_fingerprint: str = Field(
        default="",
        max_length=64,
        pattern=r"^(?:|[0-9a-fA-F]{64})$",
    )
    known_gaps_fingerprint: str = Field(
        default="",
        max_length=64,
        pattern=r"^(?:|[0-9a-fA-F]{64})$",
    )
    known_tasks_fingerprint: str = Field(
        default="",
        max_length=64,
        pattern=r"^(?:|[0-9a-fA-F]{64})$",
    )
    known_attempts_fingerprint: str = Field(
        default="",
        max_length=64,
        pattern=r"^(?:|[0-9a-fA-F]{64})$",
    )

    def section_fingerprints(self) -> dict[str, str]:
        values = {
            "plan": self.known_plan_fingerprint,
            "gaps": self.known_gaps_fingerprint,
            "tasks": self.known_tasks_fingerprint,
            "attempts": self.known_attempts_fingerprint,
        }
        return {key: value for key, value in values.items() if value}


class LearningTaskProposalRequest(StrictRequest):
    gap_id: BoundedIdentifier
    task_type: Literal["study", "implementation", "mock_interview", "review"]
    title: str = Field(min_length=1, max_length=300)
    objective: str = Field(min_length=1, max_length=3_000)
    steps: list[
        Annotated[
            str,
            StringConstraints(strip_whitespace=True, min_length=1, max_length=1_000),
        ]
    ] = Field(min_length=1, max_length=50)
    success_criteria: list[
        Annotated[
            str,
            StringConstraints(strip_whitespace=True, min_length=1, max_length=1_000),
        ]
    ] = Field(min_length=1, max_length=50)
    estimated_minutes: int = Field(ge=15, le=10_080)
    expected_plan_revision: int = Field(ge=1, le=2_147_483_647)


# Resume Studio ---------------------------------------------------------


class ResumeMasterCreateRequest(StrictRequest):
    profile_id: str = Field(default="primary", min_length=1, max_length=128)


class ResumeVariantCreateRequest(StrictRequest):
    base_revision_id: str = Field(default="", max_length=160)


class ResumeRevisionCreateRequest(StrictRequest):
    expected_head_revision_id: str = Field(min_length=1, max_length=160)
    content: dict[str, Any] = Field(min_length=1, max_length=500)

    @field_validator("content")
    @classmethod
    def validate_content(cls, value: dict[str, Any]) -> dict[str, Any]:
        return _bounded_json_payload(value, label="简历结构化内容")


# Interview Lab ---------------------------------------------------------


class InterviewSessionCreateRequest(StrictRequest):
    mode: Literal["user_practice", "hr_assessment", "ai_demonstration"] = (
        "ai_demonstration"
    )
    session_purpose: Literal["practice", "actual_interview"] = "practice"
    round_type: Literal[
        "hr_screen",
        "technical",
        "project_deep_dive",
        "manager",
        "pressure",
        "final",
        "written_test",
        "comprehensive",
    ] = "comprehensive"
    difficulty: Literal["introductory", "normal", "hard", "pressure"] = "normal"
    question_count: int = Field(default=5, ge=1, le=20)
    model: str = Field(default="codex_local", min_length=1, max_length=160)


class InterviewQuestionSetCreateRequest(StrictRequest):
    question_set: dict[str, Any] = Field(min_length=1, max_length=100)

    @field_validator("question_set")
    @classmethod
    def validate_question_set(cls, value: dict[str, Any]) -> dict[str, Any]:
        return _bounded_json_payload(value, label="面试题库")


class InterviewAiAnswerCreateRequest(StrictRequest):
    ai_answer: dict[str, Any] = Field(min_length=1, max_length=100)

    @field_validator("ai_answer")
    @classmethod
    def validate_ai_answer(cls, value: dict[str, Any]) -> dict[str, Any]:
        return _bounded_json_payload(value, label="AI示范回答")


class InterviewEvaluationCreateRequest(StrictRequest):
    evaluation: dict[str, Any] = Field(min_length=1, max_length=100)

    @field_validator("evaluation")
    @classmethod
    def validate_evaluation(cls, value: dict[str, Any]) -> dict[str, Any]:
        return _bounded_json_payload(value, label="面试评分")


class InterviewReportCreateRequest(StrictRequest):
    report: dict[str, Any] = Field(min_length=1, max_length=100)

    @field_validator("report")
    @classmethod
    def validate_report(cls, value: dict[str, Any]) -> dict[str, Any]:
        return _bounded_json_payload(value, label="面试复盘报告")


# Offer Decision Desk ---------------------------------------------------


class OfferDraftCreateRequest(StrictRequest):
    source_label: str = Field(default="", max_length=300)
    source_fingerprint: str = Field(
        default="",
        max_length=64,
        pattern=r"^(?:|[0-9a-fA-F]{64})$",
    )


class OfferClaimCreateRequest(StrictRequest):
    term_code: str = Field(min_length=1, max_length=64)
    value: Any = None
    claim_type: Literal["document_fact", "recruiter_reported", "unknown"]
    source_type: Literal[
        "offer_document",
        "contract_document",
        "recruiter_written",
        "recruiter_verbal",
    ]
    source_reference: str = Field(min_length=1, max_length=2048)
    source_excerpt: str = Field(default="", max_length=1000)
    confidence: int = Field(default=80, ge=0, le=100)

    @field_validator("value")
    @classmethod
    def validate_value(cls, value: Any) -> Any:
        if isinstance(value, bool) or value is not None and not isinstance(
            value,
            (str, int, float),
        ):
            raise ValueError("Offer条款值只能是文本、数字或null")
        if isinstance(value, str) and len(value) > 2_000:
            raise ValueError("Offer条款文本值不能超过2000个字符")
        return value


class OfferComparisonRequest(StrictRequest):
    offer_version_ids: list[str] = Field(min_length=2, max_length=20)
    profile_id: str = Field(default="primary", min_length=1, max_length=128)

    @field_validator("offer_version_ids")
    @classmethod
    def validate_offer_version_ids(cls, value: list[str]) -> list[str]:
        normalized = [item.strip() for item in value]
        if any(not item or len(item) > 160 for item in normalized):
            raise ValueError("Offer版本标识不能为空且不能超过160个字符")
        if len(set(normalized)) != len(normalized):
            raise ValueError("Offer比较列表不能包含重复版本")
        return normalized
