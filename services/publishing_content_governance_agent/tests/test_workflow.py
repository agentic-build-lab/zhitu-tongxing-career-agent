from concurrent.futures import ThreadPoolExecutor

import pytest

from publishing_content_governance_agent import (
    ContentSubmission,
    FailingProvider,
    GovernanceAgent,
    IdempotencyConflict,
    OfflineProvider,
    ProviderUnavailable,
    SourceRecord,
    Stage,
    StaleSourceVersion,
    Unauthorized,
)
from publishing_content_governance_agent.workflow import InvalidTransition


def source(**overrides):
    values = {
        "source_id": "style-guide",
        "title": "Synthetic style guide",
        "text": "All releases require a human editor.",
        "license_scope": "synthetic-demo-only",
        "allowed_roles": frozenset({"editor"}),
        "version": 2,
        "deleted": False,
    }
    values.update(overrides)
    return SourceRecord(**values)


def submission(**overrides):
    values = {
        "content_id": "article-1",
        "version": 1,
        "text": "内容需要人工编辑复核。",
        "actor_role": "editor",
        "source_versions": {"style-guide": 2},
    }
    values.update(overrides)
    return ContentSubmission(**values)


def agent_with_source(**source_overrides):
    agent = GovernanceAgent()
    agent.register_source(source(**source_overrides))
    return agent


def test_safe_content_reaches_human_review_then_publish_ready():
    agent = agent_with_source()
    item = agent.review(submission(), idempotency_key="safe-1", provider=OfflineProvider())
    assert item.stage == Stage.HUMAN_REVIEW
    assert item.citations == ["style-guide@v2"]
    decided = agent.decide("article-1", expected_version=1, approver_role="senior_editor", approve=True)
    assert decided.stage == Stage.PUBLISH_READY
    assert agent.verify_audit_chain()


def test_high_severity_content_cannot_be_approved():
    agent = agent_with_source()
    item = agent.review(submission(text="该产品保证收益。"), idempotency_key="risk-1")
    assert any(f.code == "guaranteed_return" for f in item.findings)
    with pytest.raises(InvalidTransition):
        agent.decide("article-1", expected_version=1, approver_role="senior_editor", approve=True)
    assert agent.decide("article-1", expected_version=1, approver_role="senior_editor", approve=False).stage == Stage.REJECTED


def test_non_senior_editor_cannot_sign_release():
    agent = agent_with_source()
    agent.review(submission(), idempotency_key="safe-2")
    with pytest.raises(Unauthorized):
        agent.decide("article-1", expected_version=1, approver_role="editor", approve=True)


def test_stale_source_version_fails_closed():
    agent = agent_with_source()
    with pytest.raises(StaleSourceVersion):
        agent.review(submission(source_versions={"style-guide": 1}), idempotency_key="stale")


@pytest.mark.parametrize("source_overrides", [{"deleted": True}, {"allowed_roles": frozenset({"legal"})}])
def test_deleted_or_unauthorized_source_is_denied(source_overrides):
    agent = agent_with_source(**source_overrides)
    with pytest.raises(Unauthorized):
        agent.review(submission(), idempotency_key="denied")


def test_provider_failure_preserves_retrieved_state_and_audit():
    agent = agent_with_source()
    with pytest.raises(ProviderUnavailable):
        agent.review(submission(), idempotency_key="provider-down", provider=FailingProvider("timeout"))
    assert agent.get_item("article-1").stage == Stage.RETRIEVED
    assert any(event.event_type == "provider_failed" for event in agent.audit_events)
    assert agent.verify_audit_chain()


def test_idempotent_replay_and_payload_conflict():
    agent = agent_with_source()
    first = agent.review(submission(), idempotency_key="idem")
    second = agent.review(submission(), idempotency_key="idem")
    assert first == second
    with pytest.raises(IdempotencyConflict):
        agent.review(submission(text="different"), idempotency_key="idem")


def test_concurrent_same_key_returns_one_logical_result():
    agent = agent_with_source()
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda _: agent.review(submission(), idempotency_key="concurrent"), range(16)))
    assert {result.stage for result in results} == {Stage.HUMAN_REVIEW}
    assert len({tuple(result.citations) for result in results}) == 1
    assert sum(event.event_type == "human_review_required" for event in agent.audit_events) == 1


def test_missing_license_is_rejected_at_ingestion():
    agent = GovernanceAgent()
    with pytest.raises(ValueError):
        agent.register_source(source(license_scope=""))
