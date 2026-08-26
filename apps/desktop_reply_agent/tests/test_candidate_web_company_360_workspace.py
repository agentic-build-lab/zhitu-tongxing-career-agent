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
    request = Request(
        url,
        method="POST",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", **headers},
    )
    try:
        with urlopen(request, timeout=5) as response:
            return response.status, json.load(response)
    except HTTPError as exc:
        return exc.code, json.load(exc)


@pytest.fixture
def candidate_web_company_360(
    tmp_path: Path,
) -> Iterator[tuple[str, dict[str, str], CareerRepository]]:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.save_profile(
        CandidateProfile(
            display_name="Private Candidate",
            target_roles=["AI Engineer"],
            skills=["Python"],
            personal_constraints="PRIVATE CANDIDATE CONSTRAINT",
        )
    )
    repository.upsert_opportunity(
        JobOpportunity(
            opportunity_id="job_company_360_web",
            company_name="Web Workspace Co.",
            job_title="AI Engineer",
            source="fixture",
            source_url=(
                "https://jobs.example/role?id=7&access_token=secret#fragment"
            ),
            source_title=r"C:\private\job_description.txt",
            jd_text="Build safe Python systems.",
        )
    )
    repository.replace_job_requirements(
        "job_company_360_web",
        [
            JobRequirement(
                requirement_id="requirement_company_360_python",
                opportunity_id="job_company_360_web",
                category="skill",
                canonical_name="Python",
                requirement_text="Python required",
                importance="required",
                learnability="quick",
                source_kind="jd",
                confidence=95,
            )
        ],
        source_kind="jd",
    )
    static_root = tmp_path / "dist"
    static_root.mkdir()
    (static_root / "index.html").write_text(
        "<main>company 360</main>", encoding="utf-8"
    )
    with CandidateWebServer(repository, static_root=static_root, port=0) as server:
        host, port = server.address
        root = f"http://{host}:{port}"
        yield root, _bootstrap(root), repository


def test_company_360_route_returns_frozen_safe_contract(
    candidate_web_company_360,
) -> None:
    root, security_headers, _repository = candidate_web_company_360
    url = f"{root}/api/jobs/job_company_360_web/company-360-workspace"

    status, response = _post_json(url, {}, headers=security_headers)

    assert status == 200
    assert set(response) == {"data"}
    data = response["data"]
    assert data["contractVersion"] == "company_360_workspace_v1"
    assert data["availability"] == "identity_unverified"
    assert data["opportunityContext"]["opportunityId"] == (
        "job_company_360_web"
    )
    assert set(data["opportunityContext"]) == {
        "opportunityId",
        "companyName",
        "jobTitle",
        "entityId",
        "identityStatus",
        "identitySharingAllowed",
        "reason",
    }
    assert data["opportunityContext"]["identitySharingAllowed"] is False
    assert data["requirementsIntelligence"]["profileId"] == "primary"
    assert len(data["requirementsIntelligence"]["jobPanel"]["sections"]) == 14
    assert data["researchPolicy"]["contractVersion"] == (
        "candidate_company_research_policy_v1"
    )
    assert data["researchPolicy"]["enabled"] is False
    assert data["researchPolicy"]["guardrails"]["paidProviderAutoUse"] is False
    assert data["researchPhases"]["initial"]["progress"]["total"] == 6
    assert data["researchPhases"]["deep"]["progress"]["total"] == 18
    assert data["safety"]["externalSearch"] is False
    assert data["safety"]["externalWrite"] is False
    assert data["safety"]["candidatePrivateContentIncluded"] is True
    serialized = json.dumps(response, ensure_ascii=False)
    assert "access_token" not in serialized
    assert "secret" not in serialized
    assert "fragment" not in serialized
    assert r"C:\private" not in serialized
    assert "PRIVATE CANDIDATE CONSTRAINT" not in serialized


def test_company_360_route_requires_session_csrf_and_exact_empty_object(
    candidate_web_company_360,
) -> None:
    root, security_headers, _repository = candidate_web_company_360
    url = f"{root}/api/jobs/job_company_360_web/company-360-workspace"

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

    for payload in ([], None, {"profileId": "other"}, {"extra": True}):
        invalid_status, invalid = _post_json(
            url,
            payload,
            headers=security_headers,
        )
        assert invalid_status == 400
        assert invalid["error"] == "operation_failed"

    oversized_status, oversized = _post_json(
        url,
        {"padding": "x" * 1_100},
        headers=security_headers,
    )
    assert oversized_status == 400
    assert oversized["error"] == "operation_failed"
    assert "exceeds 1024 bytes" in oversized["detail"]

    missing_status, missing = _post_json(
        f"{root}/api/jobs/missing/company-360-workspace",
        {},
        headers=security_headers,
    )
    assert missing_status == 404
    assert missing == {"error": "opportunity_not_found"}


def test_company_research_policy_route_is_versioned_and_free_only(
    candidate_web_company_360,
) -> None:
    root, security_headers, _repository = candidate_web_company_360
    url = f"{root}/api/company-research/policy"

    status, response = _post_json(
        url,
        {
            "profileId": "primary",
            "expectedVersion": 0,
            "enabled": True,
            "strategy": "reply_then_deep",
        },
        headers=security_headers,
    )

    assert status == 200
    assert response["data"]["version"] == 1
    assert response["data"]["enabled"] is True
    assert response["data"]["strategy"] == "reply_then_deep"
    assert response["data"]["freeSourcesOnly"] is True
    assert response["data"]["guardrails"]["paidProviderAutoUse"] is False

    conflict_status, conflict = _post_json(
        url,
        {
            "profileId": "primary",
            "expectedVersion": 0,
            "enabled": False,
            "strategy": "manual_only",
        },
        headers=security_headers,
    )
    assert conflict_status == 409
    assert conflict == {"error": "company_research_policy_conflict"}
