from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Iterable


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _required_text(value: str, field_name: str) -> str:
    normalized = value.strip()
    if not normalized:
        raise ValueError(f"{field_name} cannot be empty")
    return normalized


def _optional_text(value: str) -> str:
    return value.strip()


def _text_tuple(values: Iterable[str], field_name: str) -> tuple[str, ...]:
    result = tuple(value.strip() for value in values if value.strip())
    if len(result) != len(set(result)):
        raise ValueError(f"{field_name} cannot contain duplicates")
    return result


class MemoryFactStatus(str, Enum):
    USER_CONFIRMED = "user_confirmed"
    INFERRED = "inferred"
    CONFLICTED = "conflicted"
    EXPIRED = "expired"


FactStatus = MemoryFactStatus


class StyleExampleOrigin(str, Enum):
    HUMAN = "human"
    USER_EDITED_AI = "user_edited_ai"
    AI_GENERATED = "ai_generated"
    UNKNOWN = "unknown"


StyleOrigin = StyleExampleOrigin


class ReplyFeedbackAction(str, Enum):
    ACCEPTED = "accepted"
    EDITED = "edited"
    REJECTED = "rejected"
    REGENERATED = "regenerated"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class ConversationIdentity:
    """Stable isolation boundary for every piece of conversational memory."""

    channel_type: str
    channel_account_id: str
    conversation_id: str
    participant_id: str

    def __post_init__(self) -> None:
        for field_name in (
            "channel_type",
            "channel_account_id",
            "conversation_id",
            "participant_id",
        ):
            object.__setattr__(
                self,
                field_name,
                _required_text(getattr(self, field_name), field_name),
            )

    @property
    def namespace_key(self) -> str:
        """Return an unambiguous, deterministic key for logs and caches."""

        parts = (
            self.channel_type,
            self.channel_account_id,
            self.conversation_id,
            self.participant_id,
        )
        return "|".join(f"{len(part)}:{part}" for part in parts)

    def as_tuple(self) -> tuple[str, str, str, str]:
        return (
            self.channel_type,
            self.channel_account_id,
            self.conversation_id,
            self.participant_id,
        )


@dataclass(frozen=True, slots=True)
class MemoryFact:
    fact_id: str
    subject_id: str
    fact_key: str
    fact_value: str
    scenario_id: str = ""
    confidence: float = 1.0
    status: MemoryFactStatus = MemoryFactStatus.INFERRED
    source_message_id: str = ""
    valid_from: str = ""
    valid_until: str = ""
    sensitivity: str = "normal"
    created_at: str = field(default_factory=_utc_now_iso)
    updated_at: str = field(default_factory=_utc_now_iso)

    def __post_init__(self) -> None:
        for field_name in ("fact_id", "subject_id", "fact_key", "fact_value"):
            object.__setattr__(
                self,
                field_name,
                _required_text(getattr(self, field_name), field_name),
            )
        for field_name in (
            "scenario_id",
            "source_message_id",
            "valid_from",
            "valid_until",
        ):
            object.__setattr__(
                self, field_name, _optional_text(getattr(self, field_name))
            )
        object.__setattr__(self, "sensitivity", _required_text(self.sensitivity, "sensitivity"))
        if not 0.0 <= float(self.confidence) <= 1.0:
            raise ValueError("confidence must be between zero and one")
        object.__setattr__(self, "confidence", float(self.confidence))
        object.__setattr__(self, "status", MemoryFactStatus(self.status))
        object.__setattr__(self, "created_at", _required_text(self.created_at, "created_at"))
        object.__setattr__(self, "updated_at", _required_text(self.updated_at, "updated_at"))


@dataclass(frozen=True, slots=True)
class EpisodicMemory:
    episode_id: str
    title: str
    content: str
    scenario_id: str = ""
    occurred_at: str = ""
    source_message_ids: tuple[str, ...] = ()
    tags: tuple[str, ...] = ()
    importance: float = 0.5
    created_at: str = field(default_factory=_utc_now_iso)
    updated_at: str = field(default_factory=_utc_now_iso)

    def __post_init__(self) -> None:
        for field_name in ("episode_id", "title", "content"):
            object.__setattr__(
                self,
                field_name,
                _required_text(getattr(self, field_name), field_name),
            )
        object.__setattr__(self, "scenario_id", _optional_text(self.scenario_id))
        object.__setattr__(self, "occurred_at", _optional_text(self.occurred_at))
        object.__setattr__(
            self,
            "source_message_ids",
            _text_tuple(self.source_message_ids, "source_message_ids"),
        )
        object.__setattr__(self, "tags", _text_tuple(self.tags, "tags"))
        if not 0.0 <= float(self.importance) <= 1.0:
            raise ValueError("importance must be between zero and one")
        object.__setattr__(self, "importance", float(self.importance))
        object.__setattr__(self, "created_at", _required_text(self.created_at, "created_at"))
        object.__setattr__(self, "updated_at", _required_text(self.updated_at, "updated_at"))


@dataclass(frozen=True, slots=True)
class ConversationSummary:
    summary_id: str
    summary_text: str
    scenario_id: str = ""
    through_message_id: str = ""
    open_items: tuple[str, ...] = ()
    created_at: str = field(default_factory=_utc_now_iso)
    updated_at: str = field(default_factory=_utc_now_iso)

    def __post_init__(self) -> None:
        object.__setattr__(self, "summary_id", _required_text(self.summary_id, "summary_id"))
        object.__setattr__(
            self, "summary_text", _required_text(self.summary_text, "summary_text")
        )
        object.__setattr__(self, "scenario_id", _optional_text(self.scenario_id))
        object.__setattr__(
            self, "through_message_id", _optional_text(self.through_message_id)
        )
        object.__setattr__(
            self, "open_items", _text_tuple(self.open_items, "open_items")
        )
        object.__setattr__(self, "created_at", _required_text(self.created_at, "created_at"))
        object.__setattr__(self, "updated_at", _required_text(self.updated_at, "updated_at"))


@dataclass(frozen=True, slots=True)
class StyleExample:
    example_id: str
    persona_id: str
    incoming_context: str
    reply_text: str
    scenario_id: str = ""
    relationship_mode: str = ""
    intent: str = ""
    origin: StyleExampleOrigin = StyleExampleOrigin.UNKNOWN
    active: bool = True
    source_message_id: str = ""
    created_at: str = field(default_factory=_utc_now_iso)
    updated_at: str = field(default_factory=_utc_now_iso)

    def __post_init__(self) -> None:
        for field_name in (
            "example_id",
            "persona_id",
            "incoming_context",
            "reply_text",
        ):
            object.__setattr__(
                self,
                field_name,
                _required_text(getattr(self, field_name), field_name),
            )
        for field_name in (
            "scenario_id",
            "relationship_mode",
            "intent",
            "source_message_id",
        ):
            object.__setattr__(
                self, field_name, _optional_text(getattr(self, field_name))
            )
        object.__setattr__(self, "origin", StyleExampleOrigin(self.origin))
        object.__setattr__(self, "active", bool(self.active))
        object.__setattr__(self, "created_at", _required_text(self.created_at, "created_at"))
        object.__setattr__(self, "updated_at", _required_text(self.updated_at, "updated_at"))


@dataclass(frozen=True, slots=True)
class ReplyFeedback:
    feedback_id: str
    incoming_message_id: str
    proposed_reply: str
    final_reply: str
    scenario_id: str = ""
    persona_id: str = ""
    relationship_mode: str = ""
    action: ReplyFeedbackAction = ReplyFeedbackAction.UNKNOWN
    selected_candidate_index: int = -1
    notes: str = ""
    created_at: str = field(default_factory=_utc_now_iso)

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "feedback_id", _required_text(self.feedback_id, "feedback_id")
        )
        object.__setattr__(
            self,
            "incoming_message_id",
            _required_text(self.incoming_message_id, "incoming_message_id"),
        )
        object.__setattr__(
            self, "proposed_reply", _required_text(self.proposed_reply, "proposed_reply")
        )
        for field_name in (
            "final_reply",
            "scenario_id",
            "persona_id",
            "relationship_mode",
            "notes",
        ):
            object.__setattr__(
                self, field_name, _optional_text(getattr(self, field_name))
            )
        object.__setattr__(self, "action", ReplyFeedbackAction(self.action))
        if self.selected_candidate_index < -1:
            raise ValueError("selected_candidate_index cannot be less than -1")
        object.__setattr__(self, "created_at", _required_text(self.created_at, "created_at"))
