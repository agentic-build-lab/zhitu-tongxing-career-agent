from __future__ import annotations

from collections.abc import Iterator
import json
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from desktop_reply_agent.candidate_automation_store import CandidateAutomationStore
from desktop_reply_agent.candidate_follow_up_planning import (
    CANDIDATE_FOLLOW_UP_WEB_CONTRACT,
    CandidateFollowUpPlanningService,
)
from desktop_reply_agent.candidate_web_server import CandidateWebServer
from desktop_reply_agent.career_models import JobOpportunity
from desktop_reply_agent.career_store import CareerRepository


def _repository(tmp_path: Path) -> CareerRepository:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.upsert_opportunity(
        JobOpportunity(
            opportunity_id="follow-up:web-job",
            company_name="边界科技",
            job_title="Agent 工程师",
            city="北京",
            source="manual",
            source_url="https://jobs.example.test/follow-up",
            source_title="边界科技岗位页",
            jd_text="负责有状态、可审计的企业智能体工作流。" * 5,
            role_responsibilities="设计状态机并建设回归测试。" * 5,
        )
    )
    return repository


def _seed_conversation(store: CandidateAutomationStore) -> None:
    store.record_confirmed_outgoing_message(
        conversation_id="follow-up:conversation",
        opportunity_id="follow-up:web-job",
        recruiter_name="陈女士",
        company_name="边界科技",
        job_title="Agent 工程师",
        message_text="真实首聊原文",
        platform_confirmation_ref="follow-up:first-preview",
        action_type="first_outreach",
        observed_at="2026-08-09T01:00:00+00:00",
    )


def _request(request: Request) -> tuple[int, dict[str, Any]]:
    try:
        with urlopen(request, timeout=5) as response:
            return response.status, json.load(response)
    except HTTPError as error:
        return error.code, json.load(error)


@pytest.fixture()
def follow_up_server(
    tmp_path: Path,
) -> Iterator[tuple[str, dict[str, str]]]:
    repository = _repository(tmp_path)
    static_root = tmp_path / "dist"
    static_root.mkdir()
    (static_root / "index.html").write_text("<main>follow up</main>", encoding="utf-8")
    with CandidateWebServer(repository, static_root=static_root, port=0) as server:
        _seed_conversation(server.automation_store)
        host, port = server.address
        root = f"http://{host}:{port}"
        with urlopen(
            Request(f"{root}/api/session", headers={"Origin": root}), timeout=5
        ) as response:
            session = json.load(response)
            cookie = response.headers["Set-Cookie"].split(";", 1)[0]
        yield root, {
            "Origin": root,
            "Cookie": cookie,
            "X-CSRF-Token": str(session["csrfToken"]),
        }


def test_follow_up_service_projects_independent_local_action(tmp_path) -> None:
    repository = _repository(tmp_path)
    store = CandidateAutomationStore(tmp_path / "candidate_automation.sqlite3")
    _seed_conversation(store)
    service = CandidateFollowUpPlanningService(repository, store)

    initial = service.workspace()
    created = service.create_plan(
        {
            "conversationId": "follow-up:conversation",
            "opportunityId": "follow-up:web-job",
            "sequenceNumber": 1,
            "messageText": "我补充了状态恢复演示和对应回归测试，便于核对。",
            "newSignalSummary": "新增状态恢复演示与回归测试",
            "evidenceRefs": ["tests/test_state_recovery.py"],
        }
    )

    assert initial["contractVersion"] == CANDIDATE_FOLLOW_UP_WEB_CONTRACT
    assert initial["conversations"][0]["nextActionType"] == "follow_up_1"
    assert created["externalWrite"] is False
    assert created["safety"]["queuesExternalAction"] is False
    assert created["plans"][0]["actionType"] == "follow_up_1"
    assert created["plans"][0]["notBeforeAt"] == "2026-08-10T13:00:00+00:00"
    assert created["conversations"][0]["state"] == "local_plan_exists"


def test_follow_up_can_resume_after_candidate_answer_then_recruiter_silence(
    tmp_path: Path,
) -> None:
    repository = _repository(tmp_path)
    store = CandidateAutomationStore(tmp_path / "candidate_automation.sqlite3")
    _seed_conversation(store)
    store.record_inbox_snapshot(
        {
            "observedAt": "2026-08-09T02:00:00+00:00",
            "conversations": [
                {
                    "conversationId": "follow-up:conversation",
                    "recruiterName": "陈女士",
                    "companyName": "边界科技",
                    "jobTitle": "Agent 工程师",
                    "messages": [
                        {
                            "direction": "recruiter",
                            "text": "可以发份简历吗",
                            "observedAt": "2026-08-09T02:00:00+00:00",
                        }
                    ],
                }
            ],
        },
        enqueue_replies=True,
    )
    store.record_confirmed_outgoing_message(
        conversation_id="follow-up:conversation",
        opportunity_id="follow-up:web-job",
        recruiter_name="陈女士",
        company_name="边界科技",
        job_title="Agent 工程师",
        message_text="您好，附件简历已发送。",
        platform_confirmation_ref="follow-up:reply-preview",
        action_type="recruiter_reply",
        observed_at="2026-08-09T02:05:00+00:00",
    )
    service = CandidateFollowUpPlanningService(repository, store)

    workspace = service.workspace()
    conversation = workspace["conversations"][0]

    assert conversation["state"] == "follow_up_available"
    assert conversation["nextActionType"] == "follow_up_1"
    assert conversation["followUpScenario"] == "after_candidate_reply_silence"
    assert conversation["nextNotBeforeAt"] == "2026-08-10T14:05:00+00:00"


def test_follow_up_http_create_and_cancel_never_cross_external_boundary(
    follow_up_server,
) -> None:
    root, headers = follow_up_server
    status, initial = _request(Request(
        f"{root}/api/candidate-follow-ups/workspace", headers=headers
    ))
    assert status == 200
    assert initial["data"]["externalWrite"] is False

    payload = {
        "conversationId": "follow-up:conversation",
        "opportunityId": "follow-up:web-job",
        "sequenceNumber": 1,
        "messageText": "补充一份有界演示与测试结果，供您快速核对。",
        "newSignalSummary": "新增有界演示和结果",
        "evidenceRefs": ["outputs/bounded_demo.md"],
    }
    status, created = _request(Request(
        f"{root}/api/candidate-follow-ups/plans",
        method="POST",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json", **headers},
    ))
    assert status == 201
    plan = created["data"]["plans"][0]
    assert plan["externalWrite"] is False

    status, cancelled = _request(Request(
        f"{root}/api/candidate-follow-ups/plans/{plan['followUpId']}/cancel",
        method="POST",
        data=b"{}",
        headers={"Content-Type": "application/json", **headers},
    ))
    assert status == 200
    assert cancelled["data"]["plans"][0]["status"] == "cancelled"
