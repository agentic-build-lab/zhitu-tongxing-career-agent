from __future__ import annotations

from collections.abc import Iterator
import json
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from desktop_reply_agent.candidate_web_server import CandidateWebServer
from desktop_reply_agent.career_models import (
    CandidateProfile,
    JobOpportunity,
    JobRequirement,
)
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


def _post_json(
    url: str,
    payload: object,
    *,
    headers: dict[str, str],
) -> tuple[int, dict[str, Any]]:
    request_headers = {"Content-Type": "application/json", **headers}
    request = Request(
        url,
        method="POST",
        data=json.dumps(payload).encode("utf-8"),
        headers=request_headers,
    )
    try:
        with urlopen(request, timeout=5) as response:
            return response.status, json.load(response)
    except HTTPError as exc:
        return exc.code, json.load(exc)


def _post_without_body(
    url: str,
    *,
    headers: dict[str, str],
) -> tuple[int, dict[str, Any]]:
    request = Request(
        url,
        method="POST",
        headers={"Content-Type": "application/json", **headers},
    )
    try:
        with urlopen(request, timeout=5) as response:
            return response.status, json.load(response)
    except HTTPError as exc:
        return exc.code, json.load(exc)


@pytest.fixture
def candidate_web_t006(
    tmp_path: Path,
) -> Iterator[
    tuple[
        str,
        dict[str, str],
        CandidateWebServer,
        CareerRepository,
    ]
]:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.save_profile(
        CandidateProfile(
            display_name="T006 Candidate",
            target_roles=["AI Agent Engineer"],
            skills=["Python"],
            personal_constraints="PRIVATE CONSTRAINT VALUE",
        )
    )
    repository.upsert_opportunity(
        JobOpportunity(
            "job_t006_web",
            company_name="Requirement Fixture",
            job_title="AI Agent Engineer",
            jd_text="Build reliable Python agent services.",
            source="fixture",
            source_url=r"local:C:\private\job_description.txt",
            source_title=r"C:\private\job_description.txt",
        )
    )
    repository.replace_job_requirements(
        "job_t006_web",
        [
            JobRequirement(
                requirement_id="requirement_t006_python",
                opportunity_id="job_t006_web",
                category="skill",
                canonical_name="Python",
                requirement_text="Python is required.",
                importance="required",
                learnability="quick",
                source_kind="jd",
                confidence=95,
                captured_at="2026-08-01T00:00:00+00:00",
            )
        ],
        source_kind="jd",
    )
    static_root = tmp_path / "dist"
    static_root.mkdir()
    (static_root / "index.html").write_text(
        "<main>candidate requirement intelligence workspace</main>",
        encoding="utf-8",
    )
    with CandidateWebServer(
        repository,
        static_root=static_root,
        port=0,
    ) as server:
        host, port = server.address
        root = f"http://{host}:{port}"
        yield root, _bootstrap(root), server, repository


def test_private_job_requirement_workspace_uses_primary_profile_and_safe_dto(
    candidate_web_t006: tuple[
        str,
        dict[str, str],
        CandidateWebServer,
        CareerRepository,
    ],
) -> None:
    root, security_headers, _server, _repository = candidate_web_t006
    url = (
        f"{root}/api/jobs/job_t006_web/"
        "requirement-intelligence-workspace"
    )

    status, response = _post_json(url, {}, headers=security_headers)

    assert status == 200
    assert set(response) == {"data"}
    data = response["data"]
    assert data["contractVersion"] == "2.0"
    assert data["profileId"] == "primary"
    assert data["jobPanel"]["opportunityId"] == "job_t006_web"
    assert len(data["jobPanel"]["sections"]) == 14
    assert data["safety"] == {
        "readOnly": True,
        "externalSearch": False,
        "externalWrite": False,
        "learningPlansAutoActivated": False,
        "hardConstraintsNeverBecomeLearningTasks": True,
        "companyNameDeduplicationAllowed": False,
    }
    serialized = json.dumps(response, ensure_ascii=False)
    assert "PRIVATE CONSTRAINT VALUE" not in serialized
    assert "local:" not in serialized
    assert r"C:\private" not in serialized


def test_requirement_workspaces_require_session_csrf_and_strict_json(
    candidate_web_t006: tuple[
        str,
        dict[str, str],
        CandidateWebServer,
        CareerRepository,
    ],
) -> None:
    root, security_headers, _server, _repository = candidate_web_t006
    url = (
        f"{root}/api/jobs/job_t006_web/"
        "requirement-intelligence-workspace"
    )

    missing_session_status, missing_session = _post_json(
        url,
        {},
        headers={"Origin": root},
    )
    assert missing_session_status == 401
    assert missing_session == {"error": "candidate_session_required"}

    missing_csrf_status, missing_csrf = _post_json(
        url,
        {},
        headers={
            "Origin": root,
            "Cookie": security_headers["Cookie"],
        },
    )
    assert missing_csrf_status == 403
    assert missing_csrf == {"error": "csrf_token_required"}

    for payload in (
        [],
        None,
        {"marketLimit": 1},
        {"unsupported": "x" * 1_100},
    ):
        invalid_status, invalid = _post_json(
            url,
            payload,
            headers=security_headers,
        )
        assert invalid_status == 400
        assert invalid["error"] == "operation_failed"

    no_body_status, no_body = _post_without_body(
        url,
        headers=security_headers,
    )
    assert no_body_status == 400
    assert no_body["error"] == "operation_failed"

    missing_status, missing = _post_json(
        (
            f"{root}/api/jobs/missing_job/"
            "requirement-intelligence-workspace"
        ),
        {},
        headers=security_headers,
    )
    assert missing_status == 404
    assert missing == {"error": "opportunity_not_found"}


def test_private_market_requirement_workspace_bounds_limit(
    candidate_web_t006: tuple[
        str,
        dict[str, str],
        CandidateWebServer,
        CareerRepository,
    ],
) -> None:
    root, security_headers, _server, _repository = candidate_web_t006
    url = f"{root}/api/requirements/intelligence/market-workspace"

    status, response = _post_json(
        url,
        {"limit": 1},
        headers=security_headers,
    )
    assert status == 200
    assert set(response) == {"data"}
    coverage = response["data"]["coverage"]
    assert coverage["returnedSignalCount"] <= 1
    assert coverage["returnedSignalCount"] <= coverage["totalSignalCount"]

    default_status, default_response = _post_json(
        url,
        {},
        headers=security_headers,
    )
    assert default_status == 200
    assert default_response["data"]["contractVersion"] == "2.0"

    for invalid_payload in (
        {"limit": 0},
        {"limit": 201},
        {"limit": True},
        {"limit": "1"},
        {"limit": 1, "profileId": "other"},
    ):
        invalid_status, invalid = _post_json(
            url,
            invalid_payload,
            headers=security_headers,
        )
        assert invalid_status == 400
        assert invalid["error"] == "operation_failed"


def test_requirement_workspace_web_boundary_removes_future_private_values(
    candidate_web_t006: tuple[
        str,
        dict[str, str],
        CandidateWebServer,
        CareerRepository,
    ],
) -> None:
    root, security_headers, server, _repository = candidate_web_t006

    class LeakyService:
        @staticmethod
        def build(
            opportunity_id: str,
            *,
            profile_id: str,
        ) -> dict[str, object]:
            assert opportunity_id == "job_t006_web"
            assert profile_id == "primary"
            return {
                "contractVersion": "boundary-probe",
                "personalConstraints": "PRIVATE CONSTRAINT VALUE",
                "nested": {
                    "constraintEcho": "PRIVATE CONSTRAINT VALUE",
                    "sourceRef": r"local:C:\private\resume.pdf",
                    "windowsPath": r"C:\private\resume.pdf",
                    "posixPath": "/home/candidate/resume.pdf",
                    "safeValue": "safe requirement evidence",
                },
            }

    server.requirement_intelligence_service = LeakyService()  # type: ignore[assignment]
    status, response = _post_json(
        (
            f"{root}/api/jobs/job_t006_web/"
            "requirement-intelligence-workspace"
        ),
        {},
        headers=security_headers,
    )

    assert status == 200
    assert response == {
        "data": {
            "contractVersion": "boundary-probe",
            "nested": {"safeValue": "safe requirement evidence"},
        }
    }
