from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
import sqlite3
from threading import Barrier, Lock

import pytest

from desktop_reply_agent.candidate_location_models import (
    AdministrativeDivisionRef,
    CandidateLocationAnchor,
    CommutePreference,
    LocationPrecision,
    OpportunityLocation,
    PreferredRegion,
    PrivateCandidateLocation,
    RecruitmentProcessPreference,
    RouteAuthorization,
    RouteResult,
)
from desktop_reply_agent.candidate_location_repository import (
    CandidateLocationAuthorizationError,
    CandidateLocationConflictError,
    CandidateLocationRepository,
    CandidateLocationVersionConflictError,
)
from desktop_reply_agent.candidate_location_schema import (
    apply_candidate_location_schema_v13,
    rollback_candidate_location_schema_v13,
)
from desktop_reply_agent.candidate_location_service import CandidateLocationService
from desktop_reply_agent.career_models import JobOpportunity
from desktop_reply_agent.career_store import CareerRepository
from desktop_reply_agent.job_detail_recording import JobDetailRecordingService


COUNTRY = AdministrativeDivisionRef(code="CN", name="中国")
BEIJING_PROVINCE = AdministrativeDivisionRef(code="110000", name="北京市")
BEIJING_CITY = AdministrativeDivisionRef(code="110000", name="北京市")
CHAOYANG = AdministrativeDivisionRef(code="110105", name="朝阳区")
HAIDIAN = AdministrativeDivisionRef(code="110108", name="海淀区")


class RecordingRouteProvider:
    name = "offline_test_provider"
    supported_transport_modes = ("public_transit", "driving")
    max_precision = "exact"

    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.calls = 0
        self.observed_addresses: list[str] = []
        self._lock = Lock()

    def calculate_route(self, request):
        with self._lock:
            self.calls += 1
            self.observed_addresses.append(request.origin.address_text)
        if self.fail:
            raise RuntimeError(f"provider failure for {request.origin.address_text}")
        return RouteResult(
            provider_name=self.name,
            transport_mode=request.transport_mode,
            one_way_minutes_min=35,
            one_way_minutes_max=48,
            confidence="high",
        )


def _workspace(tmp_path):
    career = CareerRepository(tmp_path / "career.sqlite3")
    location_repository = CandidateLocationRepository(career)
    return career, location_repository, CandidateLocationService(location_repository)


def _save_job_location(
    career: CareerRepository,
    service: CandidateLocationService,
    *,
    opportunity_id: str = "job_a",
    sufficient: bool = True,
    coordinates: bool = True,
    source_reference: str = "https://jobs.example.test/job_a",
):
    career.upsert_opportunity(
        JobOpportunity(
            opportunity_id,
            company_name="测试公司",
            job_title="AI工程师",
        )
    )
    return service.save_opportunity_location(
        OpportunityLocation(
            opportunity_id=opportunity_id,
            raw_text="北京市朝阳区测试路100号",
            source_type="recruitment_platform",
            source_reference=source_reference,
            country=COUNTRY,
            province=BEIJING_PROVINCE,
            city=BEIJING_CITY,
            district=CHAOYANG,
            structured_precision="exact" if sufficient else "district",
            address_sufficient_for_routing=sufficient,
            latitude=39.92 if coordinates else None,
            longitude=116.45 if coordinates else None,
            actor="user",
        ),
        expected_version=0,
    )


def _save_admin_anchor(service: CandidateLocationService, *, anchor_id: str = "home"):
    snapshot = service.snapshot()
    return service.save_candidate_location_anchor(
        CandidateLocationAnchor(
            anchor_id=anchor_id,
            label="常用起点",
            country=COUNTRY,
            province=BEIJING_PROVINCE,
            city=BEIJING_CITY,
            district=HAIDIAN,
            saved_precision="district",
            actor="user",
            source="local_api",
        ),
        expected_version=0,
        expected_collection_fingerprint=snapshot["fingerprints"][
            "locationAnchors"
        ],
    )


def test_v13_schema_is_atomic_and_has_explicit_down_migration(tmp_path) -> None:
    raw = sqlite3.connect(":memory:")
    raw.row_factory = sqlite3.Row
    raw.execute(
        "CREATE TABLE job_opportunities("
        "opportunity_id TEXT PRIMARY KEY, payload_json TEXT NOT NULL, "
        "created_at TEXT NOT NULL)"
    )
    raw.execute(
        "CREATE TABLE schema_migrations("
        "version INTEGER PRIMARY KEY, migration_name TEXT, applied_at TEXT)"
    )

    def deny_first_index(action, _arg1, _arg2, _db, _trigger):
        return (
            sqlite3.SQLITE_DENY
            if action == sqlite3.SQLITE_CREATE_INDEX
            else sqlite3.SQLITE_OK
        )

    raw.set_authorizer(deny_first_index)
    with pytest.raises(sqlite3.DatabaseError):
        apply_candidate_location_schema_v13(raw)
    raw.set_authorizer(None)
    assert raw.execute(
        "SELECT name FROM sqlite_master WHERE name='recruitment_process_preferences'"
    ).fetchone() is None
    raw.close()

    career = CareerRepository(tmp_path / "career.sqlite3")
    with pytest.raises(PermissionError):
        with career._connection() as connection:
            rollback_candidate_location_schema_v13(connection)
    with career._connection() as connection:
        rollback_candidate_location_schema_v13(
            connection,
            allow_data_loss=True,
        )
    with sqlite3.connect(career.path) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 12
        assert connection.execute(
            "SELECT name FROM sqlite_master WHERE name='candidate_location_anchors'"
        ).fetchone() is None


def test_versioned_preferences_and_atomic_fingerprint_cas(tmp_path) -> None:
    _career, repository, service = _workspace(tmp_path)
    snapshot = service.snapshot()
    first = service.save_recruitment_process_preference(
        RecruitmentProcessPreference(
            interview_modes=["online", "hybrid"],
            max_interview_rounds=4,
            accepts_written_test=True,
            written_test_types=["coding", "take_home"],
            take_home_max_minutes=240,
            onsite_travel_willingness="regional",
            interview_auto_scheduling_enabled=True,
            interview_availability_windows=[
                {"weekday": day, "startTime": "08:00", "endTime": "22:00"}
                for day in range(1, 6)
            ],
            interview_max_per_day=1,
            actor="user",
            source="local_api",
        ),
        expected_version=0,
        expected_fingerprint=snapshot["fingerprints"]["recruitmentProcess"],
    )
    assert first["version"] == 1
    assert first["interviewAutoSchedulingEnabled"] is True
    assert len(first["interviewAvailabilityWindows"]) == 5
    current_fingerprint = service.snapshot()["fingerprints"]["recruitmentProcess"]
    second = service.save_recruitment_process_preference(
        RecruitmentProcessPreference(
            interview_modes=["online"],
            max_interview_rounds=3,
            accepts_written_test=False,
            onsite_travel_willingness="local_only",
            actor="user",
            source="local_api",
        ),
        expected_version=1,
        expected_fingerprint=current_fingerprint,
    )
    assert second["version"] == 2
    with pytest.raises(CandidateLocationConflictError) as observed:
        service.save_recruitment_process_preference(
            RecruitmentProcessPreference(
                interview_modes=["onsite"],
                actor="user",
                source="local_api",
            ),
            expected_version=2,
            expected_fingerprint=current_fingerprint,
        )
    assert observed.value.domain == "recruitment_process_preference"
    assert observed.value.current_fingerprint != observed.value.expected_fingerprint

    commute = service.save_commute_preference(
        CommutePreference(
            nearby_search_enabled=True,
            max_one_way_minutes=60,
            transport_modes=["public_transit"],
            max_transfers=2,
            onsite_days_per_week=3,
            commute_weight=10,
            actor="user",
            source="local_api",
        ),
        expected_version=0,
        expected_fingerprint="",
    )
    assert commute["onsiteDaysPerWeek"] == 3

    region_fingerprint = service.snapshot()["fingerprints"]["preferredRegions"]
    region = service.save_preferred_region(
        PreferredRegion(
            region_id="beijing_chaoyang",
            country=COUNTRY,
            province=BEIJING_PROVINCE,
            city=BEIJING_CITY,
            district=CHAOYANG,
            priority=90,
            actor="user",
            source="local_api",
        ),
        expected_version=0,
        expected_collection_fingerprint=region_fingerprint,
    )
    assert region["version"] == 1
    assert repository.get_recruitment_process_preference().version == 2


def test_concurrent_collection_cas_has_one_success_and_one_conflict(tmp_path) -> None:
    _career, _repository, service = _workspace(tmp_path)
    expected = service.snapshot()["fingerprints"]["locationAnchors"]
    barrier = Barrier(2)

    def save(anchor_id: str):
        barrier.wait()
        try:
            return service.save_candidate_location_anchor(
                CandidateLocationAnchor(
                    anchor_id=anchor_id,
                    country=COUNTRY,
                    province=BEIJING_PROVINCE,
                    city=BEIJING_CITY,
                    district=HAIDIAN,
                    saved_precision="district",
                    actor="user",
                    source="local_api",
                ),
                expected_version=0,
                expected_collection_fingerprint=expected,
            )
        except CandidateLocationConflictError as error:
            return error

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(save, ("home_a", "home_b")))
    assert sum(isinstance(item, dict) for item in results) == 1
    conflicts = [item for item in results if isinstance(item, CandidateLocationConflictError)]
    assert len(conflicts) == 1
    assert conflicts[0].domain == "candidate_location_anchor_collection"


def test_concurrent_single_preference_cas_has_one_success_and_one_conflict(
    tmp_path,
) -> None:
    _career, _repository, service = _workspace(tmp_path)
    expected = service.snapshot()["fingerprints"]["recruitmentProcess"]
    barrier = Barrier(2)

    def save(mode: str):
        barrier.wait()
        try:
            return service.save_recruitment_process_preference(
                RecruitmentProcessPreference(
                    interview_modes=[mode],
                    actor="user",
                    source="local_api",
                ),
                expected_version=0,
                expected_fingerprint=expected,
            )
        except CandidateLocationConflictError as error:
            return error

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(save, ("online", "onsite")))
    assert sum(isinstance(item, dict) for item in results) == 1
    assert sum(isinstance(item, CandidateLocationConflictError) for item in results) == 1


def test_collection_fingerprint_includes_stable_entity_identity(tmp_path) -> None:
    career, repository, service = _workspace(tmp_path)
    _save_admin_anchor(service, anchor_id="anchor_a")
    fingerprint_a = repository.candidate_location_anchor_collection_fingerprint()
    with career._connection() as connection:
        connection.execute(
            "UPDATE candidate_location_anchors SET is_current=0 WHERE anchor_id='anchor_a'"
        )
    empty_fingerprint = repository.candidate_location_anchor_collection_fingerprint()
    service.save_candidate_location_anchor(
        CandidateLocationAnchor(
            anchor_id="anchor_b",
            country=COUNTRY,
            province=BEIJING_PROVINCE,
            city=BEIJING_CITY,
            district=HAIDIAN,
            saved_precision="district",
            actor="user",
            source="local_api",
        ),
        expected_version=0,
        expected_collection_fingerprint=empty_fingerprint,
    )
    fingerprint_b = repository.candidate_location_anchor_collection_fingerprint()
    assert fingerprint_a != fingerprint_b


def test_division_chain_rejects_missing_parents_and_dual_county_fields() -> None:
    with pytest.raises(ValueError, match="province"):
        CandidateLocationAnchor(
            anchor_id="bad",
            country=COUNTRY,
            city=BEIJING_CITY,
        ).validate()

    sourced = AdministrativeDivisionRef(
        code="110105",
        name="朝阳区",
        catalog_source="https://mzj.beijing.gov.cn/division_catalog",
        catalog_as_of="2026-06-30",
    )
    assert sourced.to_public_dict() == {
        "code": "110105",
        "name": "朝阳区",
        "catalogSource": "https://mzj.beijing.gov.cn/division_catalog",
        "catalogAsOf": "2026-06-30",
    }
    with pytest.raises(ValueError, match="不能同时提供"):
        CandidateLocationAnchor(
            anchor_id="bad",
            country=COUNTRY,
            province=BEIJING_PROVINCE,
            city=BEIJING_CITY,
            district=CHAOYANG,
            county=HAIDIAN,
        ).validate()


def test_private_location_requires_storage_grant_and_revoke_purges_atomically(
    tmp_path,
    caplog,
) -> None:
    career, repository, service = _workspace(tmp_path)
    anchor = _save_admin_anchor(service)
    secret = "北京市海淀区绝不公开的住址1号"
    private = PrivateCandidateLocation(
        precision="exact",
        address_text=secret,
        latitude=39.99,
        longitude=116.31,
    )
    assert secret not in repr(private)
    with pytest.raises(CandidateLocationAuthorizationError):
        service.save_private_location(
            "home",
            private_location=private,
            storage_authorization_id="missing",
            expected_anchor_version=anchor["version"],
        )

    authorization = service.grant_location_storage_authorization(
        max_precision="exact",
        confirmed=True,
    )
    saved = service.save_private_location(
        "home",
        private_location=private,
        storage_authorization_id=authorization["authorizationId"],
        expected_anchor_version=anchor["version"],
    )
    assert saved["hasPrivateLocation"] is True
    public_text = json.dumps(
        {
            "snapshot": service.snapshot(),
            "modelContext": service.safe_model_context(),
        },
        ensure_ascii=False,
    )
    assert secret not in public_text
    assert '"latitude"' not in public_text
    assert '"longitude"' not in public_text
    assert '"addressText"' not in public_text

    revoked = service.revoke_location_storage_authorization(
        authorization["authorizationId"]
    )
    assert revoked["status"] == "revoked"
    assert revoked["purgedAt"]
    assert repository.load_private_location_for_route("home") is None
    assert service.snapshot()["candidateLocationAnchors"][0][
        "hasPrivateLocation"
    ] is False
    with career._connection() as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM candidate_location_private_values"
        ).fetchone()[0] == 0
        audit_rows = connection.execute(
            "SELECT payload_json FROM location_privacy_audit_events"
        ).fetchall()
    assert all(secret not in row["payload_json"] for row in audit_rows)
    assert secret not in caplog.text


def test_explicit_private_purge_requires_current_version_and_matching_grant(
    tmp_path,
) -> None:
    _career, _repository, service = _workspace(tmp_path)
    anchor = _save_admin_anchor(service)
    authorization = service.grant_location_storage_authorization(
        max_precision="exact",
        confirmed=True,
    )
    saved = service.save_private_location(
        "home",
        private_location=PrivateCandidateLocation(
            precision="exact",
            address_text="一次性保存后清除",
        ),
        storage_authorization_id=authorization["authorizationId"],
        expected_anchor_version=anchor["version"],
    )
    with pytest.raises(CandidateLocationVersionConflictError):
        service.purge_private_location(
            "home",
            expected_anchor_version=saved["version"] - 1,
            storage_authorization_id=authorization["authorizationId"],
        )
    with pytest.raises(CandidateLocationAuthorizationError):
        service.purge_private_location(
            "home",
            expected_anchor_version=saved["version"],
            storage_authorization_id="wrong",
        )
    result = service.purge_private_location(
        "home",
        expected_anchor_version=saved["version"],
        storage_authorization_id=authorization["authorizationId"],
    )
    assert result["purged"] is True
    assert result["anchor"]["hasPrivateLocation"] is False


def test_one_time_origin_is_sent_once_but_never_persisted_or_fingerprinted(
    tmp_path,
) -> None:
    career, repository, service = _workspace(tmp_path)
    _save_job_location(career, service)
    provider = RecordingRouteProvider()
    authorization = service.grant_route_authorization(
        provider_name=provider.name,
        max_precision="exact",
        confirmed=True,
    )
    results = []
    for secret in ("SECRET_ORIGIN_ALPHA", "SECRET_ORIGIN_BETA"):
        results.append(
            service.assess_commute(
                profile_id="primary",
                opportunity_id="job_a",
                transport_mode="public_transit",
                one_time_origin=PrivateCandidateLocation(
                    precision="exact",
                    address_text=secret,
                    latitude=39.98,
                    longitude=116.31,
                ),
                route_provider=provider,
                route_authorization_id=authorization["authorizationId"],
            )
        )
    assert provider.observed_addresses == [
        "SECRET_ORIGIN_ALPHA",
        "SECRET_ORIGIN_BETA",
    ]
    assert all(result["state"] == "route" for result in results)
    with career._connection() as connection:
        dump = "\n".join(connection.iterdump())
        fingerprints = [
            row[0]
            for row in connection.execute(
                """
                SELECT input_fingerprint FROM commute_assessments
                ORDER BY created_at, assessment_id
                """
            ).fetchall()
        ]
    assert "SECRET_ORIGIN_ALPHA" not in dump
    assert "SECRET_ORIGIN_BETA" not in dump
    assert len(set(fingerprints)) == 1
    assert all(
        secret not in json.dumps(results, ensure_ascii=False)
        for secret in provider.observed_addresses
    )
    assert all(
        secret
        not in json.dumps(repository.list_privacy_audit_events(), ensure_ascii=False)
        for secret in provider.observed_addresses
    )


def test_provider_exception_consumes_single_use_without_leaking_exception(
    tmp_path,
) -> None:
    career, repository, service = _workspace(tmp_path)
    _save_job_location(career, service)
    provider = RecordingRouteProvider(fail=True)
    authorization = service.grant_route_authorization(
        provider_name=provider.name,
        max_precision="exact",
        single_use=True,
        confirmed=True,
    )
    secret = "FAILURE_SECRET_HOME"
    result = service.assess_commute(
        profile_id="primary",
        opportunity_id="job_a",
        transport_mode="public_transit",
        one_time_origin=PrivateCandidateLocation(
            precision="exact",
            address_text=secret,
            latitude=39.98,
            longitude=116.31,
        ),
        route_provider=provider,
        route_authorization_id=authorization["authorizationId"],
    )
    assert result["state"] == "straight_line"
    assert result["oneWayMinutesRange"] is None
    assert "provider_error" in result["reasonCodes"]
    assert repository.get_route_authorization(
        authorization["authorizationId"]
    ).status == "consumed"
    with career._connection() as connection:
        dump = "\n".join(connection.iterdump())
    assert secret not in dump
    assert secret not in json.dumps(result, ensure_ascii=False)


def test_route_revoke_does_not_revoke_or_purge_local_storage_grant(tmp_path) -> None:
    career, repository, service = _workspace(tmp_path)
    _save_job_location(career, service)
    anchor = _save_admin_anchor(service)
    storage = service.grant_location_storage_authorization(
        max_precision="exact",
        confirmed=True,
    )
    service.save_private_location(
        "home",
        private_location=PrivateCandidateLocation(
            precision="exact",
            address_text="仅本地保留",
            latitude=39.98,
            longitude=116.31,
        ),
        storage_authorization_id=storage["authorizationId"],
        expected_anchor_version=anchor["version"],
    )
    route = service.grant_route_authorization(
        provider_name="offline_test_provider",
        max_precision="exact",
        confirmed=True,
    )
    service.revoke_route_authorization(route["authorizationId"])
    assert repository.load_private_location_for_route("home") is not None
    assert repository.get_location_storage_authorization(
        storage["authorizationId"]
    ).status == "granted"
    provider = RecordingRouteProvider()
    result = service.assess_commute(
        profile_id="primary",
        opportunity_id="job_a",
        anchor_id="home",
        transport_mode="public_transit",
        route_provider=provider,
        route_authorization_id=route["authorizationId"],
    )
    assert provider.calls == 0
    assert "route_authorization_revoked" in result["reasonCodes"]


def test_single_use_route_authorization_is_claimed_once_under_concurrency(
    tmp_path,
) -> None:
    _career, repository, service = _workspace(tmp_path)
    authorization = service.grant_route_authorization(
        provider_name="offline_test_provider",
        max_precision="exact",
        single_use=True,
        confirmed=True,
    )
    barrier = Barrier(2)

    def claim():
        barrier.wait()
        try:
            repository.claim_route_authorization_for_use(
                authorization["authorizationId"],
                profile_id="primary",
                provider_name="offline_test_provider",
                precision="exact",
            )
            return "success"
        except CandidateLocationAuthorizationError:
            return "denied"

    with ThreadPoolExecutor(max_workers=2) as executor:
        outcomes = list(executor.map(lambda _value: claim(), range(2)))
    assert sorted(outcomes) == ["denied", "success"]


@pytest.mark.parametrize(
    ("profile_id", "provider_name", "purpose", "max_precision", "reason"),
    [
        ("other", "offline_test_provider", "commute_assessment", "exact", "route_authorization_required"),
        ("primary", "other_provider", "commute_assessment", "exact", "provider_mismatch"),
        ("primary", "offline_test_provider", "other_purpose", "exact", "route_authorization_required"),
        ("primary", "offline_test_provider", "commute_assessment", "district", "precision_not_authorized"),
    ],
)
def test_wrong_route_authorization_dimensions_fail_closed(
    tmp_path,
    profile_id,
    provider_name,
    purpose,
    max_precision,
    reason,
) -> None:
    career, repository, service = _workspace(tmp_path)
    _save_job_location(career, service)
    provider = RecordingRouteProvider()
    authorization = repository.grant_route_authorization(
        RouteAuthorization(
            authorization_id="route_auth_wrong",
            profile_id=profile_id,
            provider_name=provider_name,
            purpose=purpose,
            max_precision=max_precision,
        )
    )
    result = service.assess_commute(
        profile_id="primary",
        opportunity_id="job_a",
        transport_mode="public_transit",
        one_time_origin=PrivateCandidateLocation(
            precision="exact",
            address_text="never_sent",
            latitude=39.98,
            longitude=116.31,
        ),
        route_provider=provider,
        route_authorization_id=authorization.authorization_id,
    )
    assert provider.calls == 0
    assert result["oneWayMinutesRange"] is None
    assert reason in result["reasonCodes"]


def test_provider_unavailable_and_insufficient_address_never_create_minutes(
    tmp_path,
) -> None:
    career, _repository, service = _workspace(tmp_path)
    _save_job_location(career, service, opportunity_id="with_coordinates")
    unavailable = service.assess_commute(
        profile_id="primary",
        opportunity_id="with_coordinates",
        transport_mode="public_transit",
        one_time_origin=PrivateCandidateLocation(
            precision="exact",
            address_text="ephemeral",
            latitude=39.98,
            longitude=116.31,
        ),
    )
    assert unavailable["state"] == "straight_line"
    assert unavailable["oneWayMinutesRange"] is None
    assert "provider_unavailable" in unavailable["reasonCodes"]

    _save_job_location(
        career,
        service,
        opportunity_id="insufficient",
        sufficient=False,
        coordinates=False,
    )
    provider = RecordingRouteProvider()
    authorization = service.grant_route_authorization(
        provider_name=provider.name,
        max_precision="exact",
        confirmed=True,
    )
    insufficient = service.assess_commute(
        profile_id="primary",
        opportunity_id="insufficient",
        transport_mode="public_transit",
        one_time_origin=PrivateCandidateLocation(
            precision="exact",
            address_text="ephemeral",
            latitude=39.98,
            longitude=116.31,
        ),
        route_provider=provider,
        route_authorization_id=authorization["authorizationId"],
    )
    assert insufficient["state"] == "unknown"
    assert insufficient["oneWayMinutesRange"] is None
    assert "address_insufficient" in insufficient["reasonCodes"]
    assert provider.calls == 0


def test_admin_fallback_and_missing_location_are_explicit_unknowns(tmp_path) -> None:
    career, repository, service = _workspace(tmp_path)
    _save_admin_anchor(service)
    _save_job_location(
        career,
        service,
        sufficient=False,
        coordinates=False,
    )
    administrative = service.assess_commute(
        profile_id="primary",
        opportunity_id="job_a",
        anchor_id="home",
        transport_mode="public_transit",
    )
    assert administrative["state"] == "administrative"
    assert administrative["oneWayMinutesRange"] is None
    assert "administrative_only" in administrative["reasonCodes"]

    career.upsert_opportunity(
        JobOpportunity("missing", company_name="测试公司", job_title="工程师")
    )
    assert repository.get_opportunity_location("missing") is None
    missing = service.assess_commute(
        profile_id="primary",
        opportunity_id="missing",
        transport_mode="public_transit",
    )
    assert missing["state"] == "unknown"
    assert missing["reasonCodes"] == ["address_insufficient"]


def test_legacy_city_sync_is_raw_only_and_local_source_reference_is_redacted(
    tmp_path,
) -> None:
    career, repository, service = _workspace(tmp_path)
    career.upsert_opportunity(
        JobOpportunity(
            "legacy",
            company_name="测试公司",
            job_title="工程师",
            city="北京市",
        )
    )
    legacy = repository.get_opportunity_location("legacy")
    assert legacy is not None
    assert legacy.raw_text == "北京市"
    assert legacy.structured_precision == "unknown"
    assert legacy.city is None
    assert legacy.address_sufficient_for_routing is False

    career.upsert_opportunity(
        JobOpportunity("local_path", company_name="测试公司", job_title="工程师")
    )
    public = service.save_opportunity_location(
        OpportunityLocation(
            opportunity_id="local_path",
            raw_text="北京市朝阳区",
            source_type="manual",
            source_reference=r"C:\private\job_source.txt",
            country=COUNTRY,
            province=BEIJING_PROVINCE,
            city=BEIJING_CITY,
            district=CHAOYANG,
            structured_precision="district",
            actor="user",
        ),
        expected_version=0,
    )
    assert public["sourceReference"] == ""
    assert public["sourceReferenceRedacted"] is True


def test_job_detail_recording_preserves_explicit_location_text_and_source(
    tmp_path,
) -> None:
    career, repository, _service = _workspace(tmp_path)
    career.upsert_opportunity(
        JobOpportunity("job_detail", company_name="测试公司", job_title="工程师")
    )
    result = JobDetailRecordingService(career).record(
        opportunity_id="job_detail",
        jd_text="负责智能客服系统后端开发、质量评测和安全审计。" * 4,
        role_responsibilities="负责服务接口与数据模型。",
        source_url="https://jobs.example.test/job_detail",
        source_title="测试公司招聘页",
        location={
            "rawText": "北京市朝阳区测试路100号A座",
            "country": COUNTRY.to_storage_dict(),
            "province": BEIJING_PROVINCE.to_storage_dict(),
            "city": BEIJING_CITY.to_storage_dict(),
            "district": CHAOYANG.to_storage_dict(),
            "structuredPrecision": "exact",
            "addressSufficientForRouting": True,
        },
    )
    stored = repository.get_opportunity_location("job_detail")
    assert stored is not None
    assert stored.raw_text == "北京市朝阳区测试路100号A座"
    assert stored.source_reference == "https://jobs.example.test/job_detail"
    assert result["opportunityLocation"]["rawText"] == stored.raw_text


def test_route_minutes_feed_hybrid_annual_range_only_for_provider_result(
    tmp_path,
) -> None:
    career, _repository, service = _workspace(tmp_path)
    _save_job_location(career, service)
    service.save_commute_preference(
        CommutePreference(
            max_one_way_minutes=50,
            transport_modes=["public_transit"],
            onsite_days_per_week=3,
            actor="user",
            source="local_api",
        ),
        expected_version=0,
        expected_fingerprint="",
    )
    provider = RecordingRouteProvider()
    authorization = service.grant_route_authorization(
        provider_name=provider.name,
        max_precision="exact",
        confirmed=True,
    )
    result = service.assess_commute(
        profile_id="primary",
        opportunity_id="job_a",
        transport_mode="public_transit",
        one_time_origin=PrivateCandidateLocation(
            precision="exact",
            address_text="ephemeral",
            latitude=39.98,
            longitude=116.31,
        ),
        route_provider=provider,
        route_authorization_id=authorization["authorizationId"],
    )
    assert result["oneWayMinutesRange"] == {"min": 35, "max": 48}
    assert result["annualCommuteHoursRange"] == {
        "min": 182.0,
        "max": 249.6,
    }
    assert result["meetsPreference"] is True


def test_saved_job_filter_preset_crud_uses_versioned_stable_sort_list(tmp_path) -> None:
    career = CareerRepository(tmp_path / "career.sqlite3")
    created = career.save_candidate_job_filter_preset(
        "high_fit_beijing",
        "北京高匹配",
        {"cities": ["北京市"], "minimumFitScore": 80},
        [{"field": "totalScore", "direction": "desc"}],
        expected_version=0,
    )
    assert created["version"] == 1
    assert created["sort"] == [{"field": "totalScore", "direction": "desc"}]
    updated = career.save_candidate_job_filter_preset(
        "high_fit_beijing",
        "北京高匹配",
        {"cities": ["北京市"], "minimumFitScore": 85},
        [
            {"field": "totalScore", "direction": "desc"},
            {"field": "updatedAt", "direction": "desc"},
        ],
        expected_version=1,
    )
    assert updated["version"] == 2
    with pytest.raises(ValueError, match="版本冲突"):
        career.delete_candidate_job_filter_preset(
            "high_fit_beijing",
            expected_version=1,
        )
    assert career.list_candidate_job_filter_presets() == [updated]
    assert career.delete_candidate_job_filter_preset(
        "high_fit_beijing",
        expected_version=2,
    ) is True
