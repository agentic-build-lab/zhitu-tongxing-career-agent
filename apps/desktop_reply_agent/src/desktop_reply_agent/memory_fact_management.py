from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from datetime import datetime, timezone
from typing import Protocol
from uuid import uuid4

from .memory_models import ConversationIdentity, MemoryFact, MemoryFactStatus


DEFAULT_MANUAL_SOURCE = "manual:fact-management"


class FactNotFoundError(LookupError):
    """Raised when a fact mutation targets a record outside the identity scope."""


class FactStore(Protocol):
    """Persistence contract required by :class:`FactManagementService`."""

    def upsert_fact(
        self, identity: ConversationIdentity, fact: MemoryFact
    ) -> None: ...

    def get_fact(
        self, identity: ConversationIdentity, fact_id: str
    ) -> MemoryFact | None: ...

    def delete_fact(
        self, identity: ConversationIdentity, fact_id: str
    ) -> bool: ...

    def list_all_facts(
        self,
        identity: ConversationIdentity,
        *,
        scenario_id: str | None = None,
        subject_id: str | None = None,
        limit: int = 1000,
    ) -> list[MemoryFact]: ...


class _Unset:
    __slots__ = ()


_UNSET = _Unset()


class FactManagementService:
    """Validated user-facing mutations for inspectable long-term facts.

    Every mutation is identity-scoped, keeps the original ``created_at``, and
    marks the record as manually managed so downstream retrieval can
    distinguish a user correction from an inferred model fact.
    """

    def __init__(
        self,
        store: FactStore,
        *,
        now_factory: Callable[[], datetime | str] | None = None,
        id_factory: Callable[[], str] | None = None,
    ) -> None:
        self._store = store
        self._now_factory = now_factory or (lambda: datetime.now(timezone.utc))
        self._id_factory = id_factory or (lambda: f"fact-{uuid4().hex}")

    def create(
        self,
        identity: ConversationIdentity,
        *,
        subject_id: str,
        fact_key: str,
        fact_value: str,
        scenario_id: str = "",
        confidence: float = 1.0,
        status: MemoryFactStatus | str = MemoryFactStatus.USER_CONFIRMED,
        valid_from: datetime | str | None = "",
        valid_until: datetime | str | None = "",
        sensitivity: str = "normal",
        source_reference: str = "fact-management",
        fact_id: str | None = None,
    ) -> MemoryFact:
        normalized_id = _required_text(
            fact_id if fact_id is not None else self._id_factory(), "fact_id"
        )
        if self._store.get_fact(identity, normalized_id) is not None:
            raise ValueError(f"fact_id already exists: {normalized_id}")

        normalized_from = _optional_timestamp(valid_from, "valid_from")
        normalized_until = _optional_timestamp(valid_until, "valid_until")
        _validate_validity(normalized_from, normalized_until)
        now = self._now()
        fact = MemoryFact(
            fact_id=normalized_id,
            subject_id=_required_text(subject_id, "subject_id"),
            fact_key=_required_text(fact_key, "fact_key"),
            fact_value=_required_text(fact_value, "fact_value"),
            scenario_id=_optional_text(scenario_id, "scenario_id"),
            confidence=_confidence(confidence),
            status=_status(status),
            source_message_id=_manual_source(source_reference),
            valid_from=normalized_from,
            valid_until=normalized_until,
            sensitivity=_required_text(sensitivity, "sensitivity"),
            created_at=now,
            updated_at=now,
        )
        self._store.upsert_fact(identity, fact)
        return fact

    def update(
        self,
        identity: ConversationIdentity,
        fact_id: str,
        *,
        subject_id: str | _Unset = _UNSET,
        fact_key: str | _Unset = _UNSET,
        fact_value: str | _Unset = _UNSET,
        scenario_id: str | _Unset = _UNSET,
        confidence: float | _Unset = _UNSET,
        status: MemoryFactStatus | str | _Unset = _UNSET,
        valid_from: datetime | str | None | _Unset = _UNSET,
        valid_until: datetime | str | None | _Unset = _UNSET,
        sensitivity: str | _Unset = _UNSET,
        source_reference: str = "fact-management",
    ) -> MemoryFact:
        existing = self._require_fact(identity, fact_id)
        normalized_from = (
            existing.valid_from
            if isinstance(valid_from, _Unset)
            else _optional_timestamp(valid_from, "valid_from")
        )
        normalized_until = (
            existing.valid_until
            if isinstance(valid_until, _Unset)
            else _optional_timestamp(valid_until, "valid_until")
        )
        _validate_validity(normalized_from, normalized_until)

        updated = replace(
            existing,
            subject_id=(
                existing.subject_id
                if isinstance(subject_id, _Unset)
                else _required_text(subject_id, "subject_id")
            ),
            fact_key=(
                existing.fact_key
                if isinstance(fact_key, _Unset)
                else _required_text(fact_key, "fact_key")
            ),
            fact_value=(
                existing.fact_value
                if isinstance(fact_value, _Unset)
                else _required_text(fact_value, "fact_value")
            ),
            scenario_id=(
                existing.scenario_id
                if isinstance(scenario_id, _Unset)
                else _optional_text(scenario_id, "scenario_id")
            ),
            confidence=(
                existing.confidence
                if isinstance(confidence, _Unset)
                else _confidence(confidence)
            ),
            status=(
                existing.status if isinstance(status, _Unset) else _status(status)
            ),
            source_message_id=_manual_source(source_reference),
            valid_from=normalized_from,
            valid_until=normalized_until,
            sensitivity=(
                existing.sensitivity
                if isinstance(sensitivity, _Unset)
                else _required_text(sensitivity, "sensitivity")
            ),
            created_at=existing.created_at,
            updated_at=self._now(),
        )
        self._store.upsert_fact(identity, updated)
        return updated

    def confirm(
        self,
        identity: ConversationIdentity,
        fact_id: str,
        *,
        source_reference: str = "fact-management",
    ) -> MemoryFact:
        return self.update(
            identity,
            fact_id,
            status=MemoryFactStatus.USER_CONFIRMED,
            confidence=1.0,
            source_reference=source_reference,
        )

    def mark_conflicted(
        self,
        identity: ConversationIdentity,
        fact_id: str,
        *,
        source_reference: str = "fact-management",
    ) -> MemoryFact:
        return self.update(
            identity,
            fact_id,
            status=MemoryFactStatus.CONFLICTED,
            source_reference=source_reference,
        )

    def expire(
        self,
        identity: ConversationIdentity,
        fact_id: str,
        *,
        source_reference: str = "fact-management",
    ) -> MemoryFact:
        existing = self._require_fact(identity, fact_id)
        now = self._now()
        valid_until = existing.valid_until
        if not existing.valid_from or _parse_timestamp(existing.valid_from) < _parse_timestamp(now):
            valid_until = now
        _validate_validity(existing.valid_from, valid_until)
        expired = replace(
            existing,
            status=MemoryFactStatus.EXPIRED,
            valid_until=valid_until,
            source_message_id=_manual_source(source_reference),
            created_at=existing.created_at,
            updated_at=now,
        )
        self._store.upsert_fact(identity, expired)
        return expired

    def delete(self, identity: ConversationIdentity, fact_id: str) -> bool:
        return self._store.delete_fact(
            identity, _required_text(fact_id, "fact_id")
        )

    def list_all(
        self,
        identity: ConversationIdentity,
        *,
        scenario_id: str | None = None,
        subject_id: str | None = None,
        limit: int = 1000,
    ) -> list[MemoryFact]:
        if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
            raise ValueError("limit must be a positive integer")
        normalized_scenario = (
            None
            if scenario_id is None
            else _optional_text(scenario_id, "scenario_id")
        )
        normalized_subject = (
            None
            if subject_id is None
            else _required_text(subject_id, "subject_id")
        )
        return self._store.list_all_facts(
            identity,
            scenario_id=normalized_scenario,
            subject_id=normalized_subject,
            limit=limit,
        )

    def _require_fact(
        self, identity: ConversationIdentity, fact_id: str
    ) -> MemoryFact:
        normalized_id = _required_text(fact_id, "fact_id")
        fact = self._store.get_fact(identity, normalized_id)
        if fact is None:
            raise FactNotFoundError(f"fact not found: {normalized_id}")
        return fact

    def _now(self) -> str:
        return _timestamp(self._now_factory(), "now")


def _manual_source(reference: str) -> str:
    normalized = _optional_text(reference, "source_reference")
    if not normalized:
        return DEFAULT_MANUAL_SOURCE
    if normalized == "manual" or normalized.startswith("manual:"):
        return normalized
    return f"manual:{normalized}"


def _status(value: MemoryFactStatus | str) -> MemoryFactStatus:
    try:
        return MemoryFactStatus(value)
    except (TypeError, ValueError) as error:
        allowed = ", ".join(status.value for status in MemoryFactStatus)
        raise ValueError(f"status must be one of: {allowed}") from error


def _confidence(value: float) -> float:
    if isinstance(value, bool):
        raise ValueError("confidence must be a number between zero and one")
    try:
        normalized = float(value)
    except (TypeError, ValueError) as error:
        raise ValueError("confidence must be a number between zero and one") from error
    if not 0.0 <= normalized <= 1.0:
        raise ValueError("confidence must be a number between zero and one")
    return normalized


def _required_text(value: str, field_name: str) -> str:
    normalized = _optional_text(value, field_name)
    if not normalized:
        raise ValueError(f"{field_name} cannot be empty")
    if "\x00" in normalized:
        raise ValueError(f"{field_name} cannot contain NUL characters")
    return normalized


def _optional_text(value: str, field_name: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be text")
    return value.strip()


def _optional_timestamp(
    value: datetime | str | None, field_name: str
) -> str:
    if value is None or (isinstance(value, str) and not value.strip()):
        return ""
    return _timestamp(value, field_name)


def _timestamp(value: datetime | str, field_name: str) -> str:
    parsed = _parse_timestamp(value, field_name)
    return parsed.astimezone(timezone.utc).isoformat()


def _parse_timestamp(
    value: datetime | str, field_name: str = "timestamp"
) -> datetime:
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError as error:
            raise ValueError(f"{field_name} must be a valid ISO timestamp") from error
    else:
        raise ValueError(f"{field_name} must be a datetime or ISO timestamp")
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _validate_validity(valid_from: str, valid_until: str) -> None:
    if not valid_from or not valid_until:
        return
    if _parse_timestamp(valid_until) <= _parse_timestamp(valid_from):
        raise ValueError("valid_until must be later than valid_from")
