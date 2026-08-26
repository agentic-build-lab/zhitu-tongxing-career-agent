from __future__ import annotations

import json

from desktop_reply_agent.candidate_automation_store import CandidateAutomationStore
from desktop_reply_agent.candidate_external_action_ledger import (
    CandidateExternalActionLedgerService,
)
from desktop_reply_agent.career_models import (
    ApplicationDraft,
    JobOpportunity,
    application_draft_content_hash,
)
from desktop_reply_agent.career_store import CareerRepository


def test_ledger_shows_company_job_and_bound_message(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.upsert_opportunity(
        JobOpportunity(
            "job_a",
            company_name="甲公司",
            job_title="AI工程师",
            source_url="https://www.zhipin.com/job_detail/a.html",
        )
    )
    message = "您好，我看过贵公司的岗位要求，项目经历与该方向比较契合。"
    resume = "岗位专属简历"
    repository.save_application_draft(
        ApplicationDraft(
            draft_id="draft_a",
            opportunity_id="job_a",
            resume_markdown=resume,
            message_draft=message,
            content_hash=application_draft_content_hash(resume, message),
        )
    )
    request_path = tmp_path / "request.json"
    request_path.write_text(
        json.dumps({"draftId": "draft_a"}, ensure_ascii=False),
        encoding="utf-8",
    )
    store = CandidateAutomationStore(tmp_path / "automation.sqlite3")
    item, created = store.enqueue(
        opportunity_id="job_a",
        campaign_id="campaign_a",
        dedupe_key="a" * 64,
        business_key="b" * 64,
        priority=90,
    )
    assert created is True
    claim = store.claim_next()
    assert claim is not None
    claimed, token = claim
    store.update_claim(
        claimed.work_item_id,
        token,
        stage="request_ready",
        request_path=str(request_path),
    )

    payload = CandidateExternalActionLedgerService(
        repository,
        store,
    ).snapshot()

    assert payload["summary"]["total"] == 1
    entry = payload["entries"][0]
    assert entry["companyName"] == "甲公司"
    assert entry["jobTitle"] == "AI工程师"
    assert entry["messageText"] == message
    assert entry["messageSource"] == "bound_request_draft"
