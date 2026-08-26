from datetime import datetime, timezone

import pytest

from desktop_reply_agent.memory_fact_management import (
    FactManagementService,
    FactNotFoundError,
)
from desktop_reply_agent.memory_models import ConversationIdentity, MemoryFactStatus
from desktop_reply_agent.memory_store import MemoryStore


CREATED_AT = datetime(2026, 7, 11, 8, tzinfo=timezone.utc)
UPDATED_AT = datetime(2026, 7, 11, 9, tzinfo=timezone.utc)
CONFLICTED_AT = datetime(2026, 7, 11, 9, 30, tzinfo=timezone.utc)
EXPIRED_AT = datetime(2026, 7, 11, 10, tzinfo=timezone.utc)


def identity(participant_id: str = "alice") -> ConversationIdentity:
    return ConversationIdentity(
        channel_type="wechat",
        channel_account_id="account-a",
        conversation_id="conversation-a",
        participant_id=participant_id,
    )


def service(tmp_path, *timestamps: datetime) -> FactManagementService:
    values = iter(timestamps or (CREATED_AT,))
    return FactManagementService(
        MemoryStore(tmp_path / "memory.sqlite3"),
        now_factory=lambda: next(values),
        id_factory=lambda: "fact-generated",
    )


def test_create_marks_manual_source_and_normalizes_values(tmp_path) -> None:
    facts = service(tmp_path, CREATED_AT)

    created = facts.create(
        identity(),
        subject_id=" owner ",
        fact_key=" preferred_city ",
        fact_value=" 上海 ",
        scenario_id=" job_search ",
        valid_from="2026-07-01T08:00:00+08:00",
        valid_until="2026-08-01T08:00:00+08:00",
        source_reference="settings-ui",
    )

    assert created.fact_id == "fact-generated"
    assert created.subject_id == "owner"
    assert created.fact_key == "preferred_city"
    assert created.fact_value == "上海"
    assert created.status is MemoryFactStatus.USER_CONFIRMED
    assert created.confidence == 1.0
    assert created.source_message_id == "manual:settings-ui"
    assert created.valid_from == "2026-07-01T00:00:00+00:00"
    assert created.valid_until == "2026-08-01T00:00:00+00:00"
    assert created.created_at == CREATED_AT.isoformat()
    assert created.updated_at == CREATED_AT.isoformat()
    assert facts.list_all(identity()) == [created]


def test_update_preserves_created_at_and_accepts_status_and_valid_until(
    tmp_path,
) -> None:
    facts = service(tmp_path, CREATED_AT, UPDATED_AT)
    created = facts.create(
        identity(),
        subject_id="owner",
        fact_key="salary_expectation",
        fact_value="30k",
        status=MemoryFactStatus.INFERRED,
        confidence=0.6,
        fact_id="salary",
    )

    updated = facts.update(
        identity(),
        "salary",
        fact_value="35k",
        status="conflicted",
        valid_until="2026-12-31T23:00:00Z",
        source_reference="memory-editor",
    )

    assert updated.created_at == created.created_at
    assert updated.updated_at == UPDATED_AT.isoformat()
    assert updated.fact_value == "35k"
    assert updated.status is MemoryFactStatus.CONFLICTED
    assert updated.confidence == 0.6
    assert updated.valid_until == "2026-12-31T23:00:00+00:00"
    assert updated.source_message_id == "manual:memory-editor"


def test_confirm_conflict_and_expire_are_explicit_transitions(tmp_path) -> None:
    facts = service(tmp_path, CREATED_AT, UPDATED_AT, CONFLICTED_AT, EXPIRED_AT)
    facts.create(
        identity(),
        subject_id="owner",
        fact_key="availability",
        fact_value="两周内到岗",
        status=MemoryFactStatus.INFERRED,
        confidence=0.4,
        fact_id="availability",
    )

    confirmed = facts.confirm(identity(), "availability", source_reference="review-ui")
    assert confirmed.status is MemoryFactStatus.USER_CONFIRMED
    assert confirmed.confidence == 1.0
    assert confirmed.source_message_id == "manual:review-ui"

    conflicted = facts.mark_conflicted(identity(), "availability")
    assert conflicted.status is MemoryFactStatus.CONFLICTED

    expired = facts.expire(identity(), "availability")
    assert expired.status is MemoryFactStatus.EXPIRED
    assert expired.valid_until == EXPIRED_AT.isoformat()
    assert expired.created_at == CREATED_AT.isoformat()


def test_delete_and_list_all_remain_identity_scoped(tmp_path) -> None:
    timestamps = iter((CREATED_AT, CREATED_AT))
    facts = FactManagementService(
        MemoryStore(tmp_path / "memory.sqlite3"),
        now_factory=lambda: next(timestamps),
    )
    facts.create(
        identity(),
        subject_id="owner",
        fact_key="city",
        fact_value="上海",
        status=MemoryFactStatus.EXPIRED,
        fact_id="same-id",
    )
    facts.create(
        identity("bob"),
        subject_id="bob",
        fact_key="city",
        fact_value="北京",
        status=MemoryFactStatus.EXPIRED,
        fact_id="same-id",
    )

    assert [fact.fact_value for fact in facts.list_all(identity())] == ["上海"]
    assert facts.delete(identity(), "same-id") is True
    assert facts.delete(identity(), "same-id") is False
    assert [fact.fact_value for fact in facts.list_all(identity("bob"))] == ["北京"]


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"fact_key": "   "}, "fact_key"),
        ({"fact_value": "   "}, "fact_value"),
        ({"status": "untrusted"}, "status"),
        ({"confidence": 2}, "confidence"),
        ({"valid_from": "not-a-date"}, "valid_from"),
        (
            {
                "valid_from": "2026-08-01T00:00:00Z",
                "valid_until": "2026-07-01T00:00:00Z",
            },
            "valid_until",
        ),
    ],
)
def test_create_rejects_invalid_fact_values(tmp_path, overrides, message) -> None:
    facts = service(tmp_path, CREATED_AT)
    values = {
        "subject_id": "owner",
        "fact_key": "city",
        "fact_value": "上海",
        **overrides,
    }

    with pytest.raises(ValueError, match=message):
        facts.create(identity(), **values)


def test_update_validates_combined_validity_without_mutating_record(tmp_path) -> None:
    facts = service(tmp_path, CREATED_AT)
    original = facts.create(
        identity(),
        subject_id="owner",
        fact_key="contract_period",
        fact_value="一年",
        valid_from="2026-07-01T00:00:00Z",
        valid_until="2026-12-01T00:00:00Z",
        fact_id="contract",
    )

    with pytest.raises(ValueError, match="valid_until"):
        facts.update(
            identity(),
            "contract",
            valid_from="2027-01-01T00:00:00Z",
        )

    assert facts.list_all(identity()) == [original]


def test_missing_fact_and_invalid_list_limit_are_reported(tmp_path) -> None:
    facts = service(tmp_path, CREATED_AT)

    with pytest.raises(FactNotFoundError, match="missing"):
        facts.update(identity(), "missing", fact_value="value")
    with pytest.raises(ValueError, match="positive integer"):
        facts.list_all(identity(), limit=0)
