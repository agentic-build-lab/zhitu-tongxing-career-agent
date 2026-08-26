from __future__ import annotations

import json
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from desktop_reply_agent.candidate_location_models import (
    AdministrativeDivisionRef,
    OpportunityLocation,
    RouteRequest,
    RouteResult,
)
from desktop_reply_agent.candidate_location_repository import (
    CandidateLocationRepository,
)
from desktop_reply_agent.candidate_web_server import CandidateWebServer
from desktop_reply_agent.career_models import CandidateProfile, JobOpportunity
from desktop_reply_agent.career_store import CareerRepository


class _FixtureRouteProvider:
    name = "fixture_route_provider"
    supported_transport_modes = ("public_transit",)
    max_precision = "exact"

    def __init__(self) -> None:
        self.call_count = 0

    def calculate_route(self, request: RouteRequest) -> RouteResult:
        self.call_count += 1
        assert request.origin.precision == "exact"
        return RouteResult(
            provider_name=self.name,
            transport_mode=request.transport_mode,
            one_way_minutes_min=35,
            one_way_minutes_max=42,
            confidence="high",
        )


def _static_root(tmp_path: Path) -> Path:
    static_root = tmp_path / "dist"
    static_root.mkdir()
    (static_root / "index.html").write_text(
        "<main>candidate location privacy</main>",
        encoding="utf-8",
    )
    return static_root


def _repository(tmp_path: Path) -> CareerRepository:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.save_profile(CandidateProfile(display_name="Location Candidate"))
    repository.upsert_opportunity(
        JobOpportunity(
            "job_route_fixture",
            company_name="Route Fixture",
            job_title="AI Engineer",
            city="北京",
            source="fixture",
        )
    )
    CandidateLocationRepository(repository).save_opportunity_location(
        OpportunityLocation(
            opportunity_id="job_route_fixture",
            raw_text="北京市朝阳区公开办公地址",
            source_type="jd",
            source_reference="https://jobs.example.test/job_route_fixture",
            country=AdministrativeDivisionRef(code="CN", name="中国"),
            province=AdministrativeDivisionRef(code="110000", name="北京市"),
            city=AdministrativeDivisionRef(code="110000", name="北京市"),
            district=AdministrativeDivisionRef(code="110105", name="朝阳区"),
            structured_precision="exact",
            address_sufficient_for_routing=True,
            latitude=39.9219,
            longitude=116.4436,
            actor="fixture",
        )
    )
    return repository


def _bootstrap(root: str) -> dict[str, str]:
    with urlopen(
        Request(f"{root}/api/session", headers={"Origin": root}),
        timeout=5,
    ) as response:
        payload = json.load(response)
        cookie = response.headers["Set-Cookie"].split(";", 1)[0]
    return {
        "Cookie": cookie,
        "Origin": root,
        "X-CSRF-Token": str(payload["csrfToken"]),
        "Content-Type": "application/json",
    }


def _request_json(
    url: str,
    *,
    method: str = "GET",
    body: dict[str, object] | None = None,
    headers: dict[str, str] | None = None,
) -> dict[str, object]:
    request = Request(
        url,
        method=method,
        data=(json.dumps(body).encode("utf-8") if body is not None else None),
        headers=headers or {},
    )
    with urlopen(request, timeout=5) as response:
        return json.load(response)


def _beijing_divisions() -> dict[str, dict[str, str] | None]:
    source = "https://mzj.beijing.gov.cn/art/2026/7/16/art_9984_692516.html"
    return {
        "country": {
            "code": "CN",
            "name": "中国",
            "catalogSource": "catalog:country_cn",
            "catalogAsOf": "2026-08-01",
        },
        "province": {
            "code": "110000",
            "name": "北京市",
            "catalogSource": source,
            "catalogAsOf": "2026-06-30",
        },
        "city": {
            "code": "110000",
            "name": "北京市",
            "catalogSource": source,
            "catalogAsOf": "2026-06-30",
        },
        "district": {
            "code": "110108",
            "name": "海淀区",
            "catalogSource": source,
            "catalogAsOf": "2026-06-30",
        },
        "county": None,
    }


def test_location_web_contract_is_cas_gated_and_never_echoes_private_values(
    tmp_path: Path,
) -> None:
    repository = _repository(tmp_path)
    provider = _FixtureRouteProvider()
    with CandidateWebServer(
        repository,
        static_root=_static_root(tmp_path),
        port=0,
        route_provider=provider,
    ) as server:
        host, port = server.address
        root = f"http://{host}:{port}"
        security_headers = _bootstrap(root)
        initial = _request_json(
            f"{root}/api/profile/location_preferences",
            headers={"Origin": root},
        )["data"]
        assert isinstance(initial, dict)

        recruitment = _request_json(
            f"{root}/api/profile/recruitment_process_preference",
            method="PUT",
            headers=security_headers,
            body={
                "expectedVersion": 0,
                "expectedFingerprint": "",
                "source": "strategy",
                "preference": {
                    "interviewModes": ["online", "hybrid"],
                    "maxInterviewRounds": 4,
                    "acceptsWrittenTest": None,
                    "writtenTestTypes": [],
                    "takeHomeMaxMinutes": 0,
                    "onsiteTravelWillingness": "unknown",
                    "interviewAutoSchedulingEnabled": True,
                    "interviewTimezone": "Asia/Shanghai",
                    "interviewAvailabilityWindows": [
                        {
                            "weekday": day,
                            "startTime": "08:00",
                            "endTime": "22:00",
                        }
                        for day in range(1, 6)
                    ],
                    "interviewPreferredTimePeriods": ["morning", "afternoon"],
                    "interviewDefaultDurationMinutes": 60,
                    "interviewMinimumGapMinutes": 120,
                    "interviewMaxPerDay": 1,
                    "separateOnsiteLocationsByDay": True,
                },
            },
        )["data"]
        assert isinstance(recruitment, dict)
        assert recruitment["recruitmentProcessPreference"]["version"] == 1
        assert recruitment["recruitmentProcessPreference"][
            "interviewAutoSchedulingEnabled"
        ] is True

        initial_anchor_fingerprint = initial["fingerprints"]["locationAnchors"]
        anchor_snapshot = _request_json(
            f"{root}/api/profile/location_anchors",
            method="POST",
            headers=security_headers,
            body={
                "expectedFingerprint": initial_anchor_fingerprint,
                "source": "strategy",
                "anchor": {
                    "label": "常用出发位置",
                    **_beijing_divisions(),
                    "savedPrecision": "district",
                },
            },
        )["data"]
        assert isinstance(anchor_snapshot, dict)
        anchor = anchor_snapshot["candidateLocationAnchors"][0]
        anchor_id = anchor["anchorId"]

        with pytest.raises(HTTPError) as stale:
            _request_json(
                f"{root}/api/profile/location_anchors",
                method="POST",
                headers=security_headers,
                body={
                    "expectedFingerprint": initial_anchor_fingerprint,
                    "source": "strategy",
                    "anchor": {
                        "label": "并发旧页面",
                        **_beijing_divisions(),
                        "savedPrecision": "district",
                    },
                },
            )
        assert stale.value.code == 409

        storage_snapshot = _request_json(
            f"{root}/api/profile/location_storage_authorizations",
            method="POST",
            headers=security_headers,
            body={
                "maxPrecision": "exact",
                "purpose": "仅在本机保存求职出发位置",
            },
        )["data"]
        storage_authorization_id = storage_snapshot["authorizations"][
            "locationStorage"
        ][0]["authorizationId"]
        saved_secret = "海淀候选人私密住址-不得回显-7a35"
        private_snapshot = _request_json(
            f"{root}/api/profile/location_anchors/{anchor_id}/private",
            method="POST",
            headers=security_headers,
            body={
                "expectedAnchorVersion": 1,
                "storageAuthorizationId": storage_authorization_id,
                "precision": "exact",
                "addressText": saved_secret,
            },
        )["data"]
        serialized_private_response = json.dumps(
            private_snapshot, ensure_ascii=False
        )
        assert saved_secret not in serialized_private_response
        assert "addressText" not in serialized_private_response
        assert private_snapshot["candidateLocationAnchors"][0][
            "hasPrivateLocation"
        ] is True

        route_snapshot = _request_json(
            f"{root}/api/profile/route_authorizations",
            method="POST",
            headers=security_headers,
            body={
                "providerName": provider.name,
                "maxPrecision": "exact",
                "purpose": "一次性通勤计算",
                "singleUse": True,
            },
        )["data"]
        route_authorization_id = route_snapshot["authorizations"]["route"][0][
            "authorizationId"
        ]
        one_time_secret = "一次性路线起点-绝不落库-c52e"
        assessment = _request_json(
            f"{root}/api/opportunities/job_route_fixture/commute_assessments",
            method="POST",
            headers=security_headers,
            body={
                "transportMode": "public_transit",
                "routeAuthorizationId": route_authorization_id,
                "oneTimeOrigin": {
                    "precision": "exact",
                    "addressText": one_time_secret,
                    "coordinates": {
                        "latitude": 39.9831,
                        "longitude": 116.3159,
                    },
                },
            },
        )["data"]
        assert provider.call_count == 1
        assert assessment["state"] == "route"
        assert assessment["oneWayMinutesRange"] == {"min": 35, "max": 42}
        assert one_time_secret not in json.dumps(assessment, ensure_ascii=False)

        final_snapshot = _request_json(
            f"{root}/api/profile/location_preferences",
            headers={"Origin": root},
        )["data"]
        assert final_snapshot["authorizations"]["route"][0]["status"] == "consumed"

        revoked = _request_json(
            f"{root}/api/profile/location_storage_authorizations/"
            f"{storage_authorization_id}/revoke",
            method="POST",
            headers=security_headers,
            body={"purgePrivateValues": True},
        )["data"]
        assert revoked["candidateLocationAnchors"][0]["hasPrivateLocation"] is False

    with repository._connection() as connection:
        private_count = connection.execute(
            "SELECT COUNT(*) FROM candidate_location_private_values"
        ).fetchone()[0]
        audit_payloads = " ".join(
            str(row[0])
            for row in connection.execute(
                "SELECT payload_json FROM location_privacy_audit_events"
            ).fetchall()
        )
    assert private_count == 0
    assert one_time_secret not in audit_payloads
    assert one_time_secret.encode("utf-8") not in repository.path.read_bytes()
