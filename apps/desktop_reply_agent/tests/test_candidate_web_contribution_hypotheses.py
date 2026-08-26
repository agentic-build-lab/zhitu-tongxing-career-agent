from __future__ import annotations

from collections.abc import Iterator
import json
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen

import pytest

from desktop_reply_agent.candidate_contribution_hypotheses import (
    CandidateContributionHypothesisService,
)
from desktop_reply_agent.candidate_evidence import CandidateEvidenceService
from desktop_reply_agent.candidate_web_server import CandidateWebServer
from desktop_reply_agent.career_models import CandidateProfile, JobOpportunity, JobRequirement
from desktop_reply_agent.career_store import CareerRepository


OPPORTUNITY_ID = "job_contribution_web"
CONFIRMED_EVIDENCE_ID = "candidate_evidence_web_confirmed_paper"
UNCONFIRMED_EVIDENCE_ID = "candidate_evidence_web_unconfirmed_project"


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
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json", **headers},
    )
    try:
        with urlopen(request, timeout=10) as response:
            return response.status, json.load(response)
    except HTTPError as exc:
        return exc.code, json.load(exc)


def _create_evidence(
    evidence: CandidateEvidenceService,
    *,
    evidence_id: str,
    evidence_type: str,
    title: str,
    claim_id: str,
) -> dict[str, Any]:
    return evidence.create_draft(
        evidence_id=evidence_id,
        evidence_type=evidence_type,
        title=title,
        objective="让项目或论文贡献可追溯、可复核",
        responsibilities=["本人负责需求拆解、核心实现和验证"],
        technical_stack=["Python", "RAG", "时序分析"],
        challenges=["来源冲突与数据漂移"],
        actions=["实现证据引用、回归测试与失败恢复"],
        verifiable_results=["保留可复查的测试报告和实验表"],
        retrospective="仍需复习部分算法细节",
        source_references=[rf"local:C:\private\{evidence_id}.md"],
        source_kind="manual",
        claims=[
            {
                "claim_id": claim_id,
                "claim_type": "responsibility",
                "statement": "本人负责需求拆解、核心实现和回归测试",
                "skills": ["Python", "RAG"],
                "metrics": ["测试报告可复查"],
                "source_reference": rf"local:C:\private\{evidence_id}.md",
                "use_scopes": [
                    "analysis",
                    "resume",
                    "recruiter_chat",
                    "interview",
                ],
            }
        ],
    )


@pytest.fixture
def candidate_web_contribution_hypotheses(
    tmp_path: Path,
) -> Iterator[tuple[str, dict[str, str], CareerRepository]]:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.save_profile(
        CandidateProfile(
            display_name="Private Candidate",
            target_roles=["AI Engineer"],
            skills=["Python", "RAG"],
            personal_constraints="PRIVATE CONTRIBUTION CONSTRAINT",
        )
    )
    repository.upsert_opportunity(
        JobOpportunity(
            opportunity_id=OPPORTUNITY_ID,
            company_name="Contribution Contract Co.",
            job_title="AI Engineer",
            jd_text=("负责 RAG、多智能体、时序分析、模型评估与事实审计。" * 6),
            role_responsibilities=("负责核心流程实现和安全验证。" * 3),
            source="fixture",
            source_url="https://jobs.example/ai?id=9&access_token=secret#fragment",
        )
    )
    repository.replace_job_requirements(
        OPPORTUNITY_ID,
        [
            JobRequirement(
                requirement_id="requirement_contribution_web",
                opportunity_id=OPPORTUNITY_ID,
                category="skill",
                canonical_name="RAG 与时序分析",
                requirement_text="需要 RAG 与时序分析能力",
                importance="required",
                learnability="medium",
                source_kind="jd",
                confidence=95,
            )
        ],
    )
    evidence = CandidateEvidenceService(repository)
    confirmed_draft = _create_evidence(
        evidence,
        evidence_id=CONFIRMED_EVIDENCE_ID,
        evidence_type="publication",
        title="可追溯时序分析论文",
        claim_id="candidate_claim_web_confirmed",
    )
    evidence.confirm(
        CONFIRMED_EVIDENCE_ID,
        expected_version=int(confirmed_draft["record"]["version"]),
    )
    _create_evidence(
        evidence,
        evidence_id=UNCONFIRMED_EVIDENCE_ID,
        evidence_type="project",
        title="待本人核对的分析项目",
        claim_id="candidate_claim_web_unconfirmed",
    )
    static_root = tmp_path / "dist"
    static_root.mkdir()
    (static_root / "index.html").write_text(
        "<main>candidate contribution hypotheses</main>",
        encoding="utf-8",
    )
    with CandidateWebServer(repository, static_root=static_root, port=0) as server:
        host, port = server.address
        root = f"http://{host}:{port}"
        yield root, _bootstrap(root), repository


def test_workspace_requires_session_csrf_exact_empty_body_and_1024_byte_cap(
    candidate_web_contribution_hypotheses,
) -> None:
    root, security_headers, _repository = candidate_web_contribution_hypotheses
    url = f"{root}/api/jobs/{OPPORTUNITY_ID}/contribution-hypotheses-workspace"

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
        headers={"Origin": root, "Cookie": security_headers["Cookie"]},
    )
    assert missing_csrf_status == 403
    assert missing_csrf == {"error": "csrf_token_required"}

    status, response = _post_json(url, {}, headers=security_headers)
    assert status == 200
    assert set(response) == {"data"}
    assert response["data"]["contractVersion"] == (
        "candidate_contribution_hypothesis_learning_v1"
    )
    assert response["data"]["opportunityId"] == OPPORTUNITY_ID
    assert response["data"]["hypotheses"] == []
    assert response["data"]["learningTasks"] == []
    assert response["data"]["externalWritePerformed"] is False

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


def test_generate_uses_exact_camel_case_body_and_stays_learning_only(
    candidate_web_contribution_hypotheses,
) -> None:
    root, security_headers, repository = candidate_web_contribution_hypotheses
    generate_url = (
        f"{root}/api/jobs/{OPPORTUNITY_ID}/contribution-hypotheses/generate"
    )

    snake_status, snake_response = _post_json(
        generate_url,
        {"source_evidence_ids": [CONFIRMED_EVIDENCE_ID], "trigger_kind": "jd"},
        headers=security_headers,
    )
    assert snake_status == 400
    assert snake_response["error"] == "operation_failed"

    status, response = _post_json(
        generate_url,
        {
            "sourceEvidenceIds": [CONFIRMED_EVIDENCE_ID],
            "triggerKind": "jd",
            "triggerReference": f"job:{OPPORTUNITY_ID}",
            "triggerText": "负责 RAG、时序分析、模型评估与事实审计",
        },
        headers=security_headers,
    )
    assert status == 200
    assert set(response) == {"data"}
    assert isinstance(response["data"], list)
    assert len(response["data"]) == 1
    generated = response["data"][0]
    assert set(generated) == {"created", "hypothesis"}
    assert generated["created"] is True
    hypothesis = generated["hypothesis"]
    assert hypothesis["opportunity_id"] == OPPORTUNITY_ID
    assert hypothesis["source_evidence_id"] == CONFIRMED_EVIDENCE_ID
    assert hypothesis["status"] == "draft"
    assert hypothesis["use_scopes"] == []
    assert hypothesis["copyPolicy"] == {
        "hypothesisIsCandidateFact": False,
        "copyOnlyBoundConfirmedClaims": True,
    }

    workspace_status, workspace_response = _post_json(
        f"{root}/api/jobs/{OPPORTUNITY_ID}/contribution-hypotheses-workspace",
        {},
        headers=security_headers,
    )
    assert workspace_status == 200
    workspace_hypothesis = workspace_response["data"]["hypotheses"][0]
    assert workspace_hypothesis["allowedWhileUnconfirmed"] == [
        "learning",
        "memory_prompt",
    ]
    assert workspace_hypothesis["hypothesisIsCandidateFact"] is False
    assert workspace_hypothesis["use_scopes"] == []

    service = CandidateContributionHypothesisService(repository)
    for purpose in ("analysis", "resume", "recruiter_chat", "interview"):
        snapshot = service.authorized_snapshot(OPPORTUNITY_ID, purpose=purpose)
        assert snapshot["authorizedHypotheses"] == []
        assert snapshot["externalWritePerformed"] is False
    serialized = json.dumps(workspace_response, ensure_ascii=False)
    assert r"C:\private" not in serialized
    assert "access_token" not in serialized
    assert "secret" not in serialized
    assert "PRIVATE CONTRIBUTION CONSTRAINT" not in serialized


def test_edit_review_complete_and_confirm_round_trip_uses_exact_bodies(
    candidate_web_contribution_hypotheses,
) -> None:
    root, security_headers, repository = candidate_web_contribution_hypotheses
    generate_status, generated_response = _post_json(
        f"{root}/api/jobs/{OPPORTUNITY_ID}/contribution-hypotheses/generate",
        {"sourceEvidenceIds": [CONFIRMED_EVIDENCE_ID], "triggerKind": "jd"},
        headers=security_headers,
    )
    assert generate_status == 200
    hypothesis = generated_response["data"][0]["hypothesis"]
    hypothesis_id = quote(str(hypothesis["hypothesis_id"]))
    edit_url = f"{root}/api/contribution-hypotheses/{hypothesis_id}/edit"

    oversized_status, oversized = _post_json(
        edit_url,
        {"padding": "x" * 1_100},
        headers=security_headers,
    )
    assert oversized_status == 400
    assert oversized["error"] == "operation_failed"
    assert "exceeds 1024 bytes" in oversized["detail"]

    snake_status, snake_response = _post_json(
        edit_url,
        {
            "expected_revision": hypothesis["revision"],
            "hypothesis_text": "snake case must be rejected",
            "confidence": 70,
            "follow_up_points": [],
            "review_topics": [],
            "minimal_verification_tasks": [],
        },
        headers=security_headers,
    )
    assert snake_status == 400
    assert snake_response["error"] == "operation_failed"

    edit_status, edit_response = _post_json(
        edit_url,
        {
            "expectedRevision": hypothesis["revision"],
            "hypothesisText": "本人需要核对论文中时序窗口选择、实验边界和真实分工。",
            "confidence": 72,
            "followUpPoints": ["为什么选择该时序窗口？"],
            "reviewTopics": ["复查实验表与评价口径"],
            "minimalVerificationTasks": ["找到论文方法段和实验表锚点"],
        },
        headers=security_headers,
    )
    assert edit_status == 200
    assert set(edit_response) == {"data"}
    edited = edit_response["data"]
    assert edited["status"] == "draft"
    assert edited["confidence"] == 72
    assert edited["revision"] == hypothesis["revision"] + 1

    stale_status, stale_response = _post_json(
        edit_url,
        {
            "expectedRevision": hypothesis["revision"],
            "hypothesisText": "过期编辑必须冲突",
            "confidence": 50,
            "followUpPoints": [],
            "reviewTopics": [],
            "minimalVerificationTasks": [],
        },
        headers=security_headers,
    )
    assert stale_status == 409
    assert stale_response["error"] == "operation_conflict"

    review_status, review_response = _post_json(
        f"{root}/api/contribution-hypotheses/{hypothesis_id}/needs-review",
        {"expectedRevision": edited["revision"]},
        headers=security_headers,
    )
    assert review_status == 200
    assert set(review_response) == {"data"}
    review = review_response["data"]
    assert review["hypothesis"]["status"] == "needs_review"
    assert review["hypothesis"]["use_scopes"] == []
    assert {task["task_kind"] for task in review["learningTasks"]} == {
        "review_checklist",
        "deep_dive_question",
        "minimal_verification",
    }

    task = review["learningTasks"][0]
    task_url = (
        f"{root}/api/hypothesis-learning-tasks/{quote(str(task['task_id']))}/complete"
    )
    invalid_task_status, invalid_task = _post_json(
        task_url,
        {
            "expected_revision": task["revision"],
            "completion_evidence": "snake case is not accepted",
        },
        headers=security_headers,
    )
    assert invalid_task_status == 400
    assert invalid_task["error"] == "operation_failed"

    complete_status, complete_response = _post_json(
        task_url,
        {
            "expectedRevision": task["revision"],
            "completionEvidence": "本人已复查论文第 4 页表 2，并写下方案边界。",
        },
        headers=security_headers,
    )
    assert complete_status == 200
    assert set(complete_response) == {"data"}
    assert complete_response["data"]["status"] == "completed"
    assert complete_response["data"]["completion_evidence"]

    confirm_status, confirm_response = _post_json(
        f"{root}/api/contribution-hypotheses/{hypothesis_id}/confirm",
        {
            "expectedRevision": review["hypothesis"]["revision"],
            "useScopes": ["analysis", "resume", "recruiter_chat", "interview"],
        },
        headers=security_headers,
    )
    assert confirm_status == 200
    assert set(confirm_response) == {"data"}
    confirmed = confirm_response["data"]
    assert confirmed["hypothesis"]["status"] == "confirmed"
    assert confirmed["hypothesis"]["use_scopes"] == [
        "analysis",
        "interview",
        "recruiter_chat",
        "resume",
    ]
    assert confirmed["recruiterChatExplanation"] == (
        "允许回复草稿引用；不会因此直接发送"
    )
    assert confirmed["externalWritePerformed"] is False

    service = CandidateContributionHypothesisService(repository)
    chat = service.authorized_snapshot(OPPORTUNITY_ID, purpose="recruiter_chat")
    assert len(chat["authorizedHypotheses"]) == 1
    assert chat["authorizedHypotheses"][0]["positioningGuidanceIsCandidateFact"] is False
    assert chat["externalWritePerformed"] is False


def test_unconfirmed_source_cannot_be_confirmed_and_can_be_rejected(
    candidate_web_contribution_hypotheses,
) -> None:
    root, security_headers, repository = candidate_web_contribution_hypotheses
    generated_status, generated_response = _post_json(
        f"{root}/api/jobs/{OPPORTUNITY_ID}/contribution-hypotheses/generate",
        {"sourceEvidenceIds": [UNCONFIRMED_EVIDENCE_ID], "triggerKind": "jd"},
        headers=security_headers,
    )
    assert generated_status == 200
    hypothesis = generated_response["data"][0]["hypothesis"]
    hypothesis_id = quote(str(hypothesis["hypothesis_id"]))

    confirm_status, confirm_response = _post_json(
        f"{root}/api/contribution-hypotheses/{hypothesis_id}/confirm",
        {
            "expectedRevision": hypothesis["revision"],
            "useScopes": ["resume", "recruiter_chat"],
        },
        headers=security_headers,
    )
    assert confirm_status == 400
    assert confirm_response["error"] == "operation_failed"
    assert "本人确认来源" in confirm_response["detail"]

    service = CandidateContributionHypothesisService(repository)
    assert service.authorized_snapshot(
        OPPORTUNITY_ID,
        purpose="resume",
    )["authorizedHypotheses"] == []
    assert service.authorized_snapshot(
        OPPORTUNITY_ID,
        purpose="recruiter_chat",
    )["authorizedHypotheses"] == []

    reject_status, reject_response = _post_json(
        f"{root}/api/contribution-hypotheses/{hypothesis_id}/reject",
        {
            "expectedRevision": hypothesis["revision"],
            "reason": "本人无法确认该项目中的具体贡献边界。",
        },
        headers=security_headers,
    )
    assert reject_status == 200
    assert set(reject_response) == {"data"}
    rejected = reject_response["data"]
    assert rejected["status"] == "rejected"
    assert rejected["use_scopes"] == []
    assert rejected["rejection_reason"] == "本人无法确认该项目中的具体贡献边界。"


def test_every_mutation_rejects_unknown_fields(
    candidate_web_contribution_hypotheses,
) -> None:
    root, security_headers, _repository = candidate_web_contribution_hypotheses
    generated_status, generated_response = _post_json(
        f"{root}/api/jobs/{OPPORTUNITY_ID}/contribution-hypotheses/generate",
        {"sourceEvidenceIds": [CONFIRMED_EVIDENCE_ID], "triggerKind": "jd"},
        headers=security_headers,
    )
    assert generated_status == 200
    hypothesis = generated_response["data"][0]["hypothesis"]
    hypothesis_id = quote(str(hypothesis["hypothesis_id"]))
    revision = hypothesis["revision"]

    exact_paths_and_bodies = (
        (
            f"/api/contribution-hypotheses/{hypothesis_id}/edit",
            {
                "expectedRevision": revision,
                "hypothesisText": "仍需本人核对的岗位化推断",
                "confidence": 60,
                "followUpPoints": [],
                "reviewTopics": [],
                "minimalVerificationTasks": [],
            },
        ),
        (
            f"/api/contribution-hypotheses/{hypothesis_id}/needs-review",
            {"expectedRevision": revision},
        ),
        (
            f"/api/contribution-hypotheses/{hypothesis_id}/confirm",
            {"expectedRevision": revision, "useScopes": ["analysis"]},
        ),
        (
            f"/api/contribution-hypotheses/{hypothesis_id}/reject",
            {"expectedRevision": revision, "reason": "测试拒绝原因"},
        ),
    )
    for path, body in exact_paths_and_bodies:
        status, response = _post_json(
            f"{root}{path}",
            {**body, "unexpectedField": True},
            headers=security_headers,
        )
        assert status == 400
        assert response["error"] == "operation_failed"
