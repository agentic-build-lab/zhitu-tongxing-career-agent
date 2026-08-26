from __future__ import annotations

from collections.abc import Iterator
from hashlib import sha256
import json
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen

import pytest

from desktop_reply_agent.candidate_interview_planning_web import (
    CONFIRM_ASSESSMENT_MASTERY_EVIDENCE,
    CONFIRM_LOCAL_INTERVIEW_EVENT,
    CONFIRM_PREPARATION_BUDGET,
    CONFIRM_USER_MASTERY_EVIDENCE,
)
from desktop_reply_agent.candidate_web_server import CandidateWebServer
from desktop_reply_agent.career_models import (
    CandidateProfile,
    JobOpportunity,
    JobRequirement,
)
from desktop_reply_agent.career_store import CareerRepository
from desktop_reply_agent.interview_lab import InterviewLabService


class _InterviewReasoner:
    def generate_question_set(
        self,
        *,
        context: dict[str, Any],
        request: dict[str, Any],
        model: str,
    ) -> dict[str, Any]:
        del model
        requirement_id = context["validReferences"]["requirementIds"][0]
        return {
            "questions": [
                {
                    "questionType": "project_deep_dive",
                    "questionText": f"第{ordinal}题：如何设计可恢复的客服智能体？",
                    "difficulty": request["difficulty"],
                    "competencyTags": ["agent_workflow"],
                    "requirementRefs": [requirement_id],
                    "candidateClaimRefs": [],
                    "researchEvidenceRefs": [],
                    "rubric": {"expectedPoints": ["边界", "恢复", "审计"]},
                    "expectedMinutes": 3,
                }
                for ordinal in range(1, request["questionCount"] + 1)
            ]
        }

    def generate_candidate_answer(self, **_kwargs: Any) -> dict[str, Any]:
        raise AssertionError("Candidate Web user practice must not request an AI answer")

    def ground_candidate_answer(self, **_kwargs: Any) -> dict[str, Any]:
        raise AssertionError("Candidate Web user practice must not ground an AI answer")

    def evaluate_answer(
        self,
        *,
        context: dict[str, Any],
        question: dict[str, Any],
        answer: dict[str, Any],
        model: str,
    ) -> dict[str, Any]:
        del context, question, model
        assert answer["speaker"] == "user_candidate"
        return {
            "dimensionScores": {
                "relevance": 82,
                "structure": 76,
                "technical_accuracy": 88,
                "evidence_quality": 72,
                "clarity": 84,
                "honesty": 96,
            },
            "totalScore": 1,
            "strengths": ["边界明确"],
            "weaknesses": ["量化不足"],
            "missingPoints": ["补充恢复时间目标"],
            "evidenceFindings": [],
            "pendingConfirmationClaims": [],
            "improvedAnswer": "先限定事实边界，再说明幂等、检查点、回滚与审计。",
            "improvedAnswerClaimIds": [],
            "coachingActions": ["用真实案例重讲一次"],
            "followUpQuestion": "如何验证恢复流程？",
        }

    def generate_session_report(
        self,
        *,
        context: dict[str, Any],
        session: dict[str, Any],
        evaluations: list[dict[str, Any]],
        model: str,
    ) -> dict[str, Any]:
        del context, session, evaluations, model
        return {
            "summary": "边界意识较好，下一步补强量化和案例结构。",
            "recurringIssues": ["量化不足"],
            "pendingConfirmationClaims": [],
            "preparationPlan": ["整理一个真实恢复案例"],
            "readiness": "needs_practice",
            "requirementCoverage": {},
            "humanDecisionRequired": False,
            "automatedHiringDecision": True,
            "recommendation": "hire",
            "evidenceGaps": [],
            "pendingVerification": [],
            "suggestedNextChecks": ["再次真人练习"],
        }


def _request_json(request: Request) -> tuple[int, dict[str, Any]]:
    try:
        with urlopen(request, timeout=10) as response:
            return response.status, json.load(response)
    except HTTPError as exc:
        return exc.code, json.load(exc)


def _bootstrap(root: str) -> dict[str, str]:
    with urlopen(
        Request(f"{root}/api/session", headers={"Origin": root}),
        timeout=5,
    ) as response:
        session = json.load(response)
        cookie = response.headers["Set-Cookie"].split(";", 1)[0]
    return {
        "Cookie": cookie,
        "Origin": root,
        "X-CSRF-Token": str(session["csrfToken"]),
    }


def _get(
    root: str,
    path: str,
    *,
    headers: dict[str, str],
) -> tuple[int, dict[str, Any]]:
    return _request_json(Request(f"{root}{path}", headers=headers))


def _post(
    root: str,
    path: str,
    payload: object,
    *,
    headers: dict[str, str],
) -> tuple[int, dict[str, Any]]:
    return _request_json(
        Request(
            f"{root}{path}",
            method="POST",
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json", **headers},
        )
    )


@pytest.fixture()
def interview_planning_server(
    tmp_path: Path,
) -> Iterator[tuple[str, dict[str, str], CareerRepository]]:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.save_profile(
        CandidateProfile(display_name="候选人", skills=["Python", "Agent"])
    )
    for opportunity_id, company in (("job:alpha", "甲公司"), ("job:beta", "乙公司")):
        repository.upsert_opportunity(
            JobOpportunity(
                opportunity_id=opportunity_id,
                company_name=company,
                job_title="智能体工程师",
                city="上海",
                salary_text="25-35K",
                employment_type="全职",
                jd_text="负责可恢复智能体工作流、自动化测试和审计。",
            )
        )
        repository.replace_job_requirements(
            opportunity_id,
            [
                JobRequirement(
                    requirement_id=f"requirement:{opportunity_id.split(':')[1]}",
                    opportunity_id=opportunity_id,
                    category="skill",
                    canonical_name="Agent workflow",
                    requirement_text="设计可恢复且可审计的智能体工作流",
                    importance="required",
                    learnability="medium",
                )
            ],
        )
    interview_lab = InterviewLabService(
        repository,
        reasoners={"codex": _InterviewReasoner()},
    )
    static_root = tmp_path / "dist"
    static_root.mkdir()
    (static_root / "index.html").write_text(
        "<main>candidate interview planning</main>", encoding="utf-8"
    )
    with CandidateWebServer(
        repository,
        static_root=static_root,
        port=0,
        interview_lab_service=interview_lab,
        interview_reasoner_selection={
            "provider": "codex",
            "model": "codex-test-model",
        },
    ) as server:
        host, port = server.address
        root = f"http://{host}:{port}"
        yield root, _bootstrap(root), repository


def _event_payload(*, opportunity_id: str, starts_at: str, ends_at: str) -> dict[str, Any]:
    fingerprint = sha256(
        f"{opportunity_id}:{starts_at}:{ends_at}".encode("utf-8")
    ).hexdigest()
    return {
        "opportunityId": opportunity_id,
        "roundName": "技术一面",
        "eventType": "interview",
        "attendanceMode": "offline",
        "locationAddress": "上海市浦东新区",
        "meetingUrl": "",
        "startsAt": starts_at,
        "endsAt": ends_at,
        "timezone": "Asia/Shanghai",
        "responseDeadlineAt": "2026-08-02T18:00:00+08:00",
        "travelBufferBeforeMinutes": 30,
        "travelBufferAfterMinutes": 30,
        "sourceConversationId": f"conversation:{opportunity_id}",
        "sourceMessageFingerprint": fingerprint,
        "proposedBy": "hr",
    }


def _budget_payload() -> dict[str, Any]:
    return {
        "expectedCurrentBudgetId": "",
        "periodStart": "2026-08-02",
        "periodEnd": "2026-08-06",
        "timezone": "Asia/Shanghai",
        "totalMinutes": 180,
        "dailyMaxMinutes": 120,
        "minimumBreakMinutes": 15,
        "windows": [
            {
                "windowKind": "available",
                "startsAt": "2026-08-03T09:00:00+08:00",
                "endsAt": "2026-08-03T12:00:00+08:00",
                "note": "本人确认的学习时间",
            }
        ],
        "confirmation": CONFIRM_PREPARATION_BUDGET,
    }


def _learning_request(opportunity_id: str, requirement_id: str) -> dict[str, Any]:
    return {
        "opportunityId": opportunity_id,
        "canonicalSkillKey": "recoverable_agent_workflow",
        "taskType": "concept_explanation",
        "taskScope": "shared_skill",
        "title": "解释可恢复智能体工作流",
        "whyLearn": "两个目标岗位都要求恢复与审计能力。",
        "requirementRefs": [requirement_id],
        "possibleQuestions": ["如何处理工具调用中断？"],
        "sourceRefs": ["candidate_web_test_source"],
        "prerequisiteSkillKeys": [],
        "estimatedMinutes": 45,
        "dueAt": "2026-08-03T12:00:00+08:00",
        "roleValueScore": 90,
        "passProbabilityScore": 80,
    }


def test_private_session_csrf_strict_dto_pending_event_and_conflicts(
    interview_planning_server,
) -> None:
    root, security_headers, _repository = interview_planning_server

    missing_status, missing = _get(
        root,
        "/api/interview-planning/workspace",
        headers={"Origin": root},
    )
    assert missing_status == 401
    assert missing == {"error": "candidate_session_required"}

    status, response = _get(
        root,
        "/api/interview-planning/workspace",
        headers=security_headers,
    )
    assert status == 200
    assert response["data"]["available"] is True
    assert response["data"]["events"] == []
    assert response["data"]["opportunities"][0]["requirements"]
    assert response["data"]["safety"]["externalWritePerformed"] is False

    no_csrf = {"Origin": root, "Cookie": security_headers["Cookie"]}
    blocked_status, blocked = _post(
        root,
        "/api/interview-planning/events",
        _event_payload(
            opportunity_id="job:alpha",
            starts_at="2026-08-04T10:00:00+08:00",
            ends_at="2026-08-04T11:00:00+08:00",
        ),
        headers=no_csrf,
    )
    assert blocked_status == 403
    assert blocked == {"error": "csrf_token_required"}

    first_status, first = _post(
        root,
        "/api/interview-planning/events",
        _event_payload(
            opportunity_id="job:alpha",
            starts_at="2026-08-04T10:00:00+08:00",
            ends_at="2026-08-04T11:00:00+08:00",
        ),
        headers=security_headers,
    )
    assert first_status == 201, first
    first_event = first["data"]["events"][0]
    assert first_event["confirmationStatus"] == "pending_confirmation"
    assert first_event["companyName"] == "甲公司"
    assert first_event["externalCommitment"] is False

    invalid_status, invalid = _post(
        root,
        f"/api/interview-planning/events/{quote(first_event['eventId'])}/confirm",
        {
            "expectedRevision": first_event["revision"],
            "confirmation": CONFIRM_LOCAL_INTERVIEW_EVENT,
            "actor": "codex",
        },
        headers=security_headers,
    )
    assert invalid_status == 400
    assert invalid["error"]["code"] == "invalid_candidate_interview_planning_request"

    second_status, second = _post(
        root,
        "/api/interview-planning/events",
        _event_payload(
            opportunity_id="job:beta",
            starts_at="2026-08-04T11:15:00+08:00",
            ends_at="2026-08-04T12:00:00+08:00",
        ),
        headers=security_headers,
    )
    assert second_status == 201, second
    assert len(second["data"]["conflicts"]) == 1
    conflict = second["data"]["conflicts"][0]
    assert conflict["includesTravelBuffer"] is True
    assert len(conflict["alternatives"]) >= 2
    assert all(item["externalCommitment"] is False for item in conflict["alternatives"])

    confirm_status, confirmed = _post(
        root,
        f"/api/interview-planning/events/{quote(first_event['eventId'])}/confirm",
        {
            "expectedRevision": first_event["revision"],
            "confirmation": CONFIRM_LOCAL_INTERVIEW_EVENT,
        },
        headers=security_headers,
    )
    assert confirm_status == 200, confirmed
    updated = next(
        item for item in confirmed["data"]["events"]
        if item["eventId"] == first_event["eventId"]
    )
    assert updated["confirmationStatus"] == "confirmed"
    assert updated["confirmedBy"] == "user"


def test_budget_shared_skill_dedup_and_user_evidence_completion(
    interview_planning_server,
) -> None:
    root, security_headers, _repository = interview_planning_server
    recommendation_status, recommendation = _post(
        root,
        "/api/interview-planning/budget-recommendations",
        {
            "availableDayCount": 3,
            "requests": [
                _learning_request("job:alpha", "requirement:alpha"),
                _learning_request("job:beta", "requirement:beta"),
            ],
        },
        headers=security_headers,
    )
    assert recommendation_status == 200, recommendation
    advice = recommendation["data"]["recommendation"]
    assert advice["recommendedTotalMinutes"] == 45
    assert advice["recommendedDailyMaxMinutes"] == 30
    assert advice["advisoryOnly"] is True
    assert advice["userCanEdit"] is True

    budget_status, budget = _post(
        root,
        "/api/interview-planning/budgets",
        _budget_payload(),
        headers=security_headers,
    )
    assert budget_status == 201, budget
    budget_id = budget["data"]["budget"]["budgetId"]

    stale_status, stale = _post(
        root,
        "/api/interview-planning/budgets",
        _budget_payload(),
        headers=security_headers,
    )
    assert stale_status == 409
    assert stale["error"]["code"] == "candidate_interview_planning_conflict"

    schedule_status, schedule = _post(
        root,
        "/api/interview-planning/schedules",
        {
            "budgetId": budget_id,
            "expectedLatestRunId": "",
            "requests": [
                _learning_request("job:alpha", "requirement:alpha"),
                _learning_request("job:beta", "requirement:beta"),
            ],
        },
        headers=security_headers,
    )
    assert schedule_status == 201, schedule
    current = schedule["data"]["schedule"]
    assert current["run"]["scheduledMinutes"] <= current["run"]["totalBudgetMinutes"]
    assert len(current["tasks"]) == 1
    task = current["tasks"][0]
    assert task["skillReuseCount"] == 2
    assert task["aiCanMarkComplete"] is False

    ai_status, ai_attempt = _post(
        root,
        f"/api/interview-planning/tasks/{quote(task['taskId'])}/complete",
        {
            "expectedRevision": task["revision"],
            "sourceRef": "user_practice:one",
            "summary": "已由本人复述恢复与审计流程。",
            "score": 88,
            "confirmation": CONFIRM_USER_MASTERY_EVIDENCE,
            "actor": "codex",
        },
        headers=security_headers,
    )
    assert ai_status == 400
    assert ai_attempt["error"]["code"] == "invalid_candidate_interview_planning_request"

    complete_status, completed = _post(
        root,
        f"/api/interview-planning/tasks/{quote(task['taskId'])}/complete",
        {
            "expectedRevision": task["revision"],
            "sourceRef": "user_practice:one",
            "summary": "已由本人复述恢复、幂等、回滚与审计流程。",
            "score": 88,
            "confirmation": CONFIRM_USER_MASTERY_EVIDENCE,
        },
        headers=security_headers,
    )
    assert complete_status == 200, completed
    completed_task = completed["data"]["schedule"]["tasks"][0]
    assert completed_task["status"] == "completed"
    assert completed_task["completedBy"] == "user"
    assert completed["data"]["safety"]["aiCanMarkMastery"] is False


def test_real_interview_lab_answer_scores_fact_audit_report_and_retry(
    interview_planning_server,
) -> None:
    root, security_headers, _repository = interview_planning_server

    _, budget = _post(
        root,
        "/api/interview-planning/budgets",
        _budget_payload(),
        headers=security_headers,
    )
    budget_id = budget["data"]["budget"]["budgetId"]
    schedule_status, schedule = _post(
        root,
        "/api/interview-planning/schedules",
        {
            "budgetId": budget_id,
            "expectedLatestRunId": "",
            "requests": [
                _learning_request("job:alpha", "requirement:alpha")
            ],
        },
        headers=security_headers,
    )
    assert schedule_status == 201, schedule
    assessment_task = schedule["data"]["schedule"]["tasks"][0]

    create_status, created = _post(
        root,
        "/api/interview-planning/interview-lab/sessions",
        {
            "opportunityId": "job:alpha",
            "roundType": "technical",
            "difficulty": "normal",
            "questionCount": 1,
        },
        headers=security_headers,
    )
    assert create_status == 201, created
    detail = created["data"]["interviewSession"]
    session_id = detail["session"]["sessionId"]
    assert detail["session"]["mode"] == "user_practice"

    question_status, questioned = _post(
        root,
        f"/api/interview-planning/interview-lab/sessions/{quote(session_id)}/questions",
        {"expectedRevision": detail["session"]["revision"]},
        headers=security_headers,
    )
    assert question_status == 200, questioned
    detail = questioned["data"]["interviewSession"]
    assert "rubric" not in detail["questions"][0]
    question_id = detail["questions"][0]["questionId"]

    answer_status, answered = _post(
        root,
        f"/api/interview-planning/interview-lab/sessions/{quote(session_id)}/answers",
        {
            "expectedRevision": detail["session"]["revision"],
            "questionId": question_id,
            "answerText": "我本人先冻结输入，再用幂等键、检查点和审计日志恢复任务。",
        },
        headers=security_headers,
    )
    assert answer_status == 200, answered
    assert answered["data"]["turn"]["speaker"] == "user_candidate"
    answer_turn_id = answered["data"]["turn"]["turnId"]
    detail = answered["data"]["interviewSession"]

    evaluation_status, evaluated = _post(
        root,
        f"/api/interview-planning/interview-lab/sessions/{quote(session_id)}/evaluations",
        {
            "expectedRevision": detail["session"]["revision"],
            "answerTurnId": answer_turn_id,
        },
        headers=security_headers,
    )
    assert evaluation_status == 200, evaluated
    evaluation = evaluated["data"]["evaluation"]
    assert set(evaluation["dimensionScores"]) == {
        "relevance",
        "structure",
        "technicalAccuracy",
        "evidenceQuality",
        "clarity",
        "honesty",
    }
    assert evaluation["totalScore"] != 1
    assert evaluation["evidenceFindings"] == []
    assert "幂等" in evaluation["improvedAnswer"]
    assert evaluated["data"]["safety"]["externalWritePerformed"] is False

    mastery_status, mastery = _post(
        root,
        (
            "/api/interview-planning/tasks/"
            f"{quote(assessment_task['taskId'])}/complete-from-interview"
        ),
        {
            "expectedRevision": assessment_task["revision"],
            "evaluationId": evaluation["evaluationId"],
            "confirmation": CONFIRM_ASSESSMENT_MASTERY_EVIDENCE,
        },
        headers=security_headers,
    )
    assert mastery_status == 200, mastery
    mastered_task = mastery["data"]["schedule"]["tasks"][0]
    assert mastered_task["status"] == "completed"
    assert mastered_task["completedBy"] == "assessment"
    detail = evaluated["data"]["interviewSession"]

    complete_status, completed = _post(
        root,
        f"/api/interview-planning/interview-lab/sessions/{quote(session_id)}/complete",
        {"expectedRevision": detail["session"]["revision"]},
        headers=security_headers,
    )
    assert complete_status == 200, completed
    detail = completed["data"]["interviewSession"]
    assert detail["session"]["status"] == "completed"
    assert detail["report"]["averageScore"] == evaluation["totalScore"]
    assert all("rubric" not in question for question in detail["questions"])

    retry_status, retried = _post(
        root,
        f"/api/interview-planning/interview-lab/sessions/{quote(session_id)}/retry",
        {"expectedRevision": detail["session"]["revision"]},
        headers=security_headers,
    )
    assert retry_status == 201, retried
    assert retried["data"]["retryOfSessionId"] == session_id
    assert retried["data"]["interviewSession"]["session"]["sessionId"] != session_id
    assert retried["data"]["interviewSession"]["session"]["status"] == "draft"

    query_status, query_error = _get(
        root,
        f"/api/interview-planning/interview-lab/sessions/{quote(session_id)}?secret=1",
        headers=security_headers,
    )
    assert query_status == 400
    assert query_error["error"]["code"] == "invalid_candidate_interview_planning_request"
    assert "C:\\" not in json.dumps(completed, ensure_ascii=False)
    assert CONFIRM_ASSESSMENT_MASTERY_EVIDENCE.endswith(
        "interview_assessment"
    )
