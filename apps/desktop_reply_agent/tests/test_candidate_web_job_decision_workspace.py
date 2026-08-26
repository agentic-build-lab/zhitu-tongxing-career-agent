from __future__ import annotations

from collections.abc import Iterator
import json
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from desktop_reply_agent.candidate_web_server import CandidateWebServer
from desktop_reply_agent.career_models import CandidateProfile, JobOpportunity
from desktop_reply_agent.career_store import CareerRepository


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
    }


def _request_json(
    url: str,
    *,
    method: str = "GET",
    body: dict[str, object] | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, Any]]:
    request_headers = dict(headers or {})
    encoded_body: bytes | None = None
    if body is not None:
        encoded_body = json.dumps(body).encode("utf-8")
        request_headers.setdefault("Content-Type", "application/json")
    request = Request(
        url,
        method=method,
        data=encoded_body,
        headers=request_headers,
    )
    try:
        with urlopen(request, timeout=5) as response:
            return response.status, json.load(response)
    except HTTPError as exc:
        return exc.code, json.load(exc)


@pytest.fixture
def candidate_web_t004(
    tmp_path: Path,
) -> Iterator[tuple[str, dict[str, str]]]:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.save_profile(
        CandidateProfile(
            display_name="T004 Candidate",
            target_roles=["AI Agent Engineer"],
            skills=["Python"],
            salary_min_k=20,
            career_goal="Build reliable agent products",
            personal_constraints="Only consider roles with no long-term relocation",
        )
    )
    repository.upsert_opportunity(
        JobOpportunity(
            "job_t004_web",
            company_name="Fixture AI",
            job_title="AI Agent Engineer",
            city="北京",
            salary_text="20-30K·14薪",
            jd_text="负责 AI Agent 产品研发、评估与交付。" * 4,
            source="fixture",
        )
    )
    static_root = tmp_path / "dist"
    static_root.mkdir()
    (static_root / "index.html").write_text(
        "<main>candidate job decision workspace</main>",
        encoding="utf-8",
    )
    with CandidateWebServer(
        repository,
        static_root=static_root,
        port=0,
    ) as server:
        host, port = server.address
        root = f"http://{host}:{port}"
        yield root, _bootstrap(root)


def test_jobs_query_requires_session_and_wraps_structured_data(
    candidate_web_t004: tuple[str, dict[str, str]],
) -> None:
    root, security_headers = candidate_web_t004
    query = {
        "filters": {"query": "Agent", "unknownPolicy": "include"},
        "sort": [
            {
                "field": "monthlySalaryLowK",
                "direction": "desc",
                "unknowns": "last",
            }
        ],
        "limit": 10,
    }

    unauthorized_status, unauthorized = _request_json(
        f"{root}/api/jobs/query",
        method="POST",
        body=query,
        headers={"Origin": root},
    )
    assert unauthorized_status == 401
    assert unauthorized == {"error": "candidate_session_required"}

    status, response = _request_json(
        f"{root}/api/jobs/query",
        method="POST",
        body=query,
        headers=security_headers,
    )

    assert status == 200
    assert set(response) == {"data"}
    data = response["data"]
    assert data["count"] == 1
    assert data["items"][0]["opportunityId"] == "job_t004_web"
    assert data["unknownSemantics"] == {
        "unknownIsZero": False,
        "unknownIsPass": False,
        "policy": "include",
    }


def test_private_decision_workspace_requires_session_and_csrf(
    candidate_web_t004: tuple[str, dict[str, str]],
) -> None:
    root, security_headers = candidate_web_t004
    url = f"{root}/api/jobs/job_t004_web/decision-workspace"

    missing_session_status, missing_session = _request_json(
        url,
        method="POST",
        body={},
        headers={"Origin": root},
    )
    assert missing_session_status == 401
    assert missing_session == {"error": "candidate_session_required"}

    missing_csrf_status, missing_csrf = _request_json(
        url,
        method="POST",
        body={},
        headers={
            "Origin": root,
            "Cookie": security_headers["Cookie"],
        },
    )
    assert missing_csrf_status == 403
    assert missing_csrf == {"error": "csrf_token_required"}

    status, response = _request_json(
        url,
        method="POST",
        body={},
        headers=security_headers,
    )

    assert status == 200
    assert set(response) == {"data"}
    hard_constraints = response["data"]["candidatePreferences"][
        "hardConstraints"
    ]
    assert hard_constraints == {
        "configured": True,
        "personalConstraints": (
            "Only consider roles with no long-term relocation"
        ),
        "redacted": False,
    }


def test_filter_preset_get_put_delete_lifecycle_and_cas(
    candidate_web_t004: tuple[str, dict[str, str]],
) -> None:
    root, security_headers = candidate_web_t004
    preset_url = f"{root}/api/job-filter-presets/agent_roles"
    create_payload = {
        "name": "Agent roles",
        "filters": {"query": "Agent", "unknownPolicy": "include"},
        "sort": [
            {
                "field": "totalScore",
                "direction": "desc",
                "unknowns": "last",
            }
        ],
        "profileId": "primary",
        "expectedVersion": 0,
    }

    unauthorized_status, unauthorized = _request_json(
        preset_url,
        method="PUT",
        body=create_payload,
        headers={"Origin": root},
    )
    assert unauthorized_status == 401
    assert unauthorized == {"error": "candidate_session_required"}

    create_status, created_response = _request_json(
        preset_url,
        method="PUT",
        body=create_payload,
        headers=security_headers,
    )
    assert create_status == 200
    assert set(created_response) == {"data"}
    created = created_response["data"]
    assert created["presetId"] == "agent_roles"
    assert created["profileId"] == "primary"
    assert created["version"] == 1

    get_status, get_response = _request_json(
        preset_url,
        headers={"Origin": root},
    )
    assert get_status == 200
    assert set(get_response) == {"data"}
    assert get_response["data"] == created

    list_status, list_response = _request_json(
        f"{root}/api/job-filter-presets?profileId=primary",
        headers={"Origin": root},
    )
    assert list_status == 200
    assert set(list_response) == {"data"}
    assert list_response["data"] == [created]

    unauthorized_delete_status, unauthorized_delete = _request_json(
        f"{preset_url}?expectedVersion=1",
        method="DELETE",
        headers={"Origin": root},
    )
    assert unauthorized_delete_status == 401
    assert unauthorized_delete == {"error": "candidate_session_required"}

    stale_status, stale_response = _request_json(
        preset_url,
        method="PUT",
        body={**create_payload, "name": "Stale page"},
        headers=security_headers,
    )
    assert stale_status == 409
    assert stale_response["error"]["code"] == "job_filter_preset_conflict"
    assert stale_response["error"]["details"] == {
        "expectedVersion": 0,
        "currentVersion": 1,
    }

    update_status, update_response = _request_json(
        preset_url,
        method="PUT",
        body={
            **create_payload,
            "name": "Agent roles updated",
            "expectedVersion": 1,
        },
        headers=security_headers,
    )
    assert update_status == 200
    assert set(update_response) == {"data"}
    assert update_response["data"]["version"] == 2

    delete_status, delete_response = _request_json(
        f"{preset_url}?expectedVersion=2",
        method="DELETE",
        headers=security_headers,
    )
    assert delete_status == 200
    assert delete_response == {
        "data": {"presetId": "agent_roles", "deleted": True}
    }

    missing_status, missing_response = _request_json(
        preset_url,
        headers={"Origin": root},
    )
    assert missing_status == 404
    assert missing_response == {"error": "job_filter_preset_not_found"}


def test_t004_requests_reject_unknown_fields_and_non_primary_profiles(
    candidate_web_t004: tuple[str, dict[str, str]],
) -> None:
    root, security_headers = candidate_web_t004

    query_status, query_response = _request_json(
        f"{root}/api/jobs/query",
        method="POST",
        body={"filters": {}, "sort": [], "profileId": "primary"},
        headers=security_headers,
    )
    assert query_status == 400
    assert query_response["error"] == "operation_failed"
    assert "profileId" in query_response["detail"]

    unknown_status, unknown_response = _request_json(
        f"{root}/api/job-filter-presets/strict_fields",
        method="PUT",
        body={
            "name": "Strict fields",
            "filters": {},
            "sort": [],
            "profileId": "primary",
            "expectedVersion": 0,
            "actor": "spoofed-client",
        },
        headers=security_headers,
    )
    assert unknown_status == 400
    assert unknown_response["error"] == "invalid_job_filter_preset_request"
    assert "actor" in unknown_response["detail"]

    secondary_status, secondary_response = _request_json(
        f"{root}/api/job-filter-presets/secondary_profile",
        method="PUT",
        body={
            "name": "Secondary profile",
            "filters": {},
            "sort": [],
            "profileId": "secondary",
            "expectedVersion": 0,
        },
        headers=security_headers,
    )
    assert secondary_status == 403
    assert secondary_response["error"] == "operation_forbidden"

    list_status, list_response = _request_json(
        f"{root}/api/job-filter-presets?profileId=secondary",
        headers={"Origin": root},
    )
    assert list_status == 403
    assert list_response["error"] == "operation_forbidden"

    primary_status, primary_response = _request_json(
        f"{root}/api/job-filter-presets?profileId=primary",
        headers={"Origin": root},
    )
    assert primary_status == 200
    assert primary_response == {"data": []}
