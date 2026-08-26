from __future__ import annotations

from collections.abc import Iterator
import json
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from desktop_reply_agent.candidate_evidence import CandidateEvidenceService
from desktop_reply_agent.candidate_web_server import CandidateWebServer
from desktop_reply_agent.career_models import (
    CompanyResearchEvidence,
    JobOpportunity,
    JobRequirement,
)
from desktop_reply_agent.career_store import CareerRepository


RAW_INBOUND = "请介绍一个你本人做过的 Python 自动化项目。"


def _request(request: Request) -> tuple[int, dict[str, Any]]:
    try:
        with urlopen(request, timeout=5) as response:
            return response.status, json.load(response)
    except HTTPError as error:
        return error.code, json.load(error)


def _session(root: str) -> dict[str, str]:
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


def _get(root: str, path: str, headers: dict[str, str]) -> tuple[int, dict[str, Any]]:
    return _request(Request(f"{root}{path}", headers=headers))


def _post(
    root: str,
    path: str,
    payload: object,
    headers: dict[str, str],
) -> tuple[int, dict[str, Any]]:
    return _request(
        Request(
            f"{root}{path}",
            method="POST",
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json", **headers},
        )
    )


def _seed(repository: CareerRepository) -> None:
    repository.upsert_opportunity(
        JobOpportunity(
            opportunity_id="communication:web-job",
            company_name="验收科技",
            job_title="AI 自动化工程师",
            city="北京",
            source="manual",
            source_url="https://jobs.example.test/communication",
            source_title="验收科技招聘页",
            jd_text="负责可审计的 Python 自动化工作流。" * 6,
            role_responsibilities="设计工作流并完成可靠性复盘。" * 6,
        )
    )
    repository.replace_job_requirements(
        "communication:web-job",
        [
            JobRequirement(
                requirement_id="communication:requirement-python",
                opportunity_id="communication:web-job",
                category="skill",
                canonical_name="Python",
                requirement_text="岗位要求 Python；不是候选人事实。",
                importance="required",
                learnability="medium",
                source_kind="jd",
                confidence=95,
            )
        ],
    )
    repository.save_research_evidence(
        CompanyResearchEvidence(
            evidence_id="communication:research-public",
            opportunity_id="communication:web-job",
            category="product",
            source_url="https://official.example.test/product",
            source_title="企业公开产品页",
            summary="公开页面强调企业自动化的审计能力。",
            confidence=95,
            claim_type="verified_fact",
            source_type="company_official",
            source_tier="primary",
        )
    )
    evidence = CandidateEvidenceService(repository)
    draft = evidence.create_draft(
        evidence_id="communication:candidate-evidence",
        evidence_type="project",
        title="本人确认的自动化项目",
        objective="提供逐项确认的招聘沟通事实。",
        source_kind="manual",
        claims=[
            {
                "claimId": "communication:claim-python",
                "claimType": "responsibility",
                "statement": "我在已确认项目中使用 Python 设计可审计工作流。",
                "skills": ["Python"],
                "useScopes": ["analysis", "recruiter_chat", "interview"],
            }
        ],
    )
    evidence.confirm(
        "communication:candidate-evidence",
        expected_version=int(draft["record"]["version"]),
        actor="user",
    )


@pytest.fixture()
def communication_server(
    tmp_path: Path,
) -> Iterator[tuple[str, dict[str, str]]]:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    _seed(repository)
    static_root = tmp_path / "dist"
    static_root.mkdir()
    (static_root / "index.html").write_text(
        "<main>candidate communication</main>", encoding="utf-8"
    )
    with CandidateWebServer(repository, static_root=static_root, port=0) as server:
        host, port = server.address
        root = f"http://{host}:{port}"
        yield root, _session(root)


def _save_payload() -> dict[str, Any]:
    return {
        "opportunityId": "communication:web-job",
        "conversationKey": "communication:conversation-one",
        "inboundMessageId": "communication:message-one",
        "inboundMessage": RAW_INBOUND,
        "inboundReceivedAt": "2026-08-01T10:00:00+08:00",
        "tone": "professional_technical",
        "communicationKind": "hr_reply",
        "selectedCandidateClaimIds": ["communication:claim-python"],
        "selectedResearchEvidenceIds": ["communication:research-public"],
        "pendingHypotheses": ["可能做过但尚未本人确认的经历"],
    }


def test_candidate_communication_http_is_strict_private_and_local_only(
    communication_server,
) -> None:
    root, headers = communication_server
    status, empty = _get(
        root,
        "/api/candidate-communication/workspace",
        headers,
    )
    assert status == 200
    assert empty["data"]["emptyState"] is True
    assert empty["data"]["externalWrite"] is False
    assert empty["data"]["safety"]["hrSendEnabled"] is False

    invalid_status, _ = _get(
        root,
        "/api/candidate-communication/workspace?unknown=1",
        headers,
    )
    assert invalid_status == 400

    no_csrf_status, _ = _post(
        root,
        "/api/candidate-communication/drafts",
        _save_payload(),
        {"Origin": root},
    )
    assert no_csrf_status in {401, 403}

    save_status, saved = _post(
        root,
        "/api/candidate-communication/drafts",
        _save_payload(),
        headers,
    )
    assert save_status == 201
    workspace = saved["data"]
    assert workspace["externalWrite"] is False
    assert workspace["workspace"]["draft"]["status"] == "local_draft"
    assert RAW_INBOUND not in json.dumps(workspace, ensure_ascii=False)
    assert workspace["workspace"]["version"]["content"]["hypothesisReview"] == {
        "count": 1,
        "items": [
            {
                "reference": "pending-hypothesis-1",
                "status": "awaiting_user_confirmation",
                "includedInBody": False,
                "textExposed": False,
            }
        ],
    }

    read_status, read_back = _get(
        root,
        "/api/candidate-communication/workspace?conversationKey="
        "communication%3Aconversation-one",
        headers,
    )
    assert read_status == 200
    assert read_back["data"]["workspace"]["draft"]["draftId"] == (
        workspace["workspace"]["draft"]["draftId"]
    )


def test_candidate_communication_http_rejects_unknown_mutation_fields(
    communication_server,
) -> None:
    root, headers = communication_server
    payload = _save_payload()
    payload["sendNow"] = True
    status, response = _post(
        root,
        "/api/candidate-communication/drafts",
        payload,
        headers,
    )
    assert status == 400
    assert "外部" not in str(response.get("error", "")) or "无效" in str(
        response.get("error", "")
    )
