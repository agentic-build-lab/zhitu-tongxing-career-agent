from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from desktop_reply_agent.candidate_automation_store import CandidateAutomationStore
from desktop_reply_agent.career_models import JobOpportunity
from desktop_reply_agent.career_store import CareerRepository
from desktop_reply_agent.recruiter_activity import (
    REPLY_STATES,
    RecruiterActivityWorkflowService,
    recruiter_activity_signal,
)


@pytest.mark.parametrize(
    ("activity_text", "expected_bucket"),
    [
        ("当前在线", "today"),
        ("今日活跃", "today"),
        ("近3日活跃", "within_3_days"),
        ("本周活跃", "within_7_days"),
        ("30日内活跃", "within_30_days"),
        ("超过30日活跃", "older"),
        ("", "unknown"),
    ],
)
def test_activity_labels_are_normalized_into_stable_buckets(
    activity_text,
    expected_bucket,
) -> None:
    now = datetime(2026, 7, 31, 12, tzinfo=timezone.utc)
    opportunity = JobOpportunity(
        opportunity_id="job_bucket",
        company_name="甲公司",
        job_title="AI智能体工程师",
        recruiter_activity_text=activity_text,
        recruiter_activity_observed_at=(
            now.isoformat() if activity_text else ""
        ),
    )

    signal = recruiter_activity_signal(opportunity, now=now)

    assert signal.bucket == expected_bucket


def test_activity_bucket_stays_stable_until_refresh_ttl_then_loses_priority(
) -> None:
    now = datetime(2026, 7, 31, 12, tzinfo=timezone.utc)
    opportunity = JobOpportunity(
        opportunity_id="job_activity_ttl",
        company_name="甲公司",
        job_title="AI智能体工程师",
        recruiter_activity_text="近3日活跃",
        recruiter_activity_observed_at=(
            now - timedelta(hours=35)
        ).isoformat(),
    )

    fresh = recruiter_activity_signal(opportunity, now=now)
    stale = recruiter_activity_signal(
        opportunity,
        now=now + timedelta(hours=2),
    )

    assert fresh.bucket == "within_3_days"
    assert fresh.fresh is True
    assert fresh.portfolio_contribution == 60
    assert stale.bucket == "within_3_days"
    assert stale.fresh is False
    assert stale.portfolio_contribution == 0
    assert stale.label.startswith("待刷新")


def _services(tmp_path):
    repository = CareerRepository(tmp_path / "career.sqlite3")
    automation_store = CandidateAutomationStore(
        tmp_path / "candidate_automation.sqlite3"
    )
    opportunity = JobOpportunity(
        opportunity_id="job_a",
        company_name="甲公司",
        job_title="AI智能体工程师",
    )
    repository.upsert_opportunity(opportunity)
    return (
        repository,
        automation_store,
        RecruiterActivityWorkflowService(repository, automation_store),
    )


def _record_conversation(
    store: CandidateAutomationStore,
    directions: list[str],
    *,
    enqueue_replies: bool = False,
) -> None:
    observed_at = "2026-07-31T08:00:00+00:00"
    store.record_inbox_snapshot(
        {
            "observedAt": observed_at,
            "conversations": [
                {
                    "conversationId": "conversation_a",
                    "recruiterName": "王女士",
                    "companyName": "甲公司",
                    "jobTitle": "AI智能体工程师",
                    "unreadCount": 1,
                    "messages": [
                        {
                            "direction": direction,
                            "text": f"{direction}_{index}",
                            "externalMessageId": f"{direction}_{index}",
                            "observedAt": observed_at,
                            "timeText": f"10:{index:02d}",
                        }
                        for index, direction in enumerate(directions)
                    ],
                }
            ],
        },
        enqueue_replies=enqueue_replies,
    )


@pytest.mark.parametrize(
    ("directions", "expected_state"),
    [
        (None, "not_contacted"),
        (["recruiter"], "hr_contacted_first"),
        (["candidate"], "awaiting_reply"),
        (["candidate", "recruiter"], "replied"),
        (["unknown"], "unknown"),
    ],
)
def test_refresh_projects_distinct_conversation_reply_states(
    tmp_path,
    directions,
    expected_state,
) -> None:
    _, store, service = _services(tmp_path)
    if directions is not None:
        _record_conversation(store, directions)

    result = service.refresh_current()
    signal = result["opportunitySignals"]["job_a"]

    assert set(result["replyStateCounts"]) == set(REPLY_STATES)
    assert result["replyStateCounts"][expected_state] == 1
    assert signal["replyState"] == expected_state
    assert signal["replyObserved"] is (expected_state == "replied")


def test_historical_baseline_reply_does_not_become_a_today_reply(
    tmp_path,
) -> None:
    repository, store, service = _services(tmp_path)
    _record_conversation(
        store,
        ["candidate", "recruiter"],
        enqueue_replies=False,
    )

    result = service.refresh_current()
    signal = result["opportunitySignals"]["job_a"]
    stored = repository.get_opportunity("job_a")

    assert stored is not None
    assert stored.recruiter_reply_count == 1
    assert stored.recruiter_last_reply_at == ""
    assert signal["replyState"] == "replied"
    assert signal["replyObserved"] is True
    assert signal["lastReplyAt"] == ""
    assert signal["replyContribution"] == 0
    assert signal["portfolioContribution"] == 0


def test_live_same_timestamp_reply_uses_observation_time(
    tmp_path,
) -> None:
    repository, store, service = _services(tmp_path)
    _record_conversation(
        store,
        ["candidate", "recruiter"],
        enqueue_replies=True,
    )

    result = service.refresh_current()
    stored = repository.get_opportunity("job_a")

    assert stored is not None
    assert stored.recruiter_last_reply_at == "2026-07-31T08:00:00+00:00"
    assert result["opportunitySignals"]["job_a"]["lastReplyAt"] == (
        "2026-07-31T08:00:00+00:00"
    )


@pytest.mark.parametrize(
    ("reply_age_days", "expected_contribution"),
    [
        (0.5, 100),
        (2, 80),
        (5, 60),
        (20, 25),
        (31, 0),
    ],
)
def test_reply_contribution_decays_at_bounded_age_thresholds(
    reply_age_days,
    expected_contribution,
) -> None:
    now = datetime(2026, 7, 31, 12, tzinfo=timezone.utc)
    opportunity = JobOpportunity(
        opportunity_id="job_decay",
        company_name="甲公司",
        job_title="AI智能体工程师",
        recruiter_reply_count=1,
        recruiter_last_reply_at=(
            now - timedelta(days=reply_age_days)
        ).isoformat(),
    )

    signal = recruiter_activity_signal(opportunity, now=now)

    assert signal.reply_contribution == expected_contribution
    assert signal.to_dict()["replyContribution"] == expected_contribution
