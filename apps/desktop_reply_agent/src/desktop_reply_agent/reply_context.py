from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Protocol, overload

from .models import ChatMessage


class ConversationIdentityLike(Protocol):
    """Structural identity used to keep account and participant memory isolated."""

    channel_type: str
    channel_account_id: str
    conversation_id: str
    participant_id: str


class MemoryReader(Protocol):
    """Read-only memory boundary consumed by the reply context assembler.

    The protocol deliberately uses structural types.  The memory package can
    evolve its concrete dataclasses without coupling reply generation to its
    persistence implementation.
    """

    def retrieve_facts(
        self,
        identity: ConversationIdentityLike,
        query: str = "",
        *,
        scenario_id: str | None = None,
        limit: int = 20,
    ) -> Sequence[Any]: ...

    def retrieve_episodes(
        self,
        identity: ConversationIdentityLike,
        query: str = "",
        *,
        scenario_id: str | None = None,
        limit: int = 10,
    ) -> Sequence[Any]: ...

    def latest_summary(
        self,
        identity: ConversationIdentityLike,
        *,
        scenario_id: str | None = None,
    ) -> Any | None: ...

    def retrieve_style_examples(
        self,
        identity: ConversationIdentityLike,
        query: str = "",
        *,
        persona_id: str | None = None,
        scenario_id: str | None = None,
        relationship_mode: str | None = None,
        limit: int = 5,
        active_only: bool = True,
    ) -> Sequence[Any]: ...


@dataclass(frozen=True, slots=True)
class ReplyGenerationRequest(Sequence[ChatMessage]):
    """Budgeted, prompt-ready context for one reply generation request.

    Memory fields contain formatted text rather than persistence objects so the
    model boundary can redact every dynamic field in one place.  Routing
    metadata (identity, relationship and scenario identifiers) is retained even
    when the prompt budget excludes all optional context for that scenario.

    ``Sequence[ChatMessage]`` compatibility is intentional: legacy reply
    providers can continue to iterate or slice this object as recent dialogue
    while new providers consume the richer fields.
    """

    conversation: tuple[ChatMessage, ...]
    maximum_characters: int
    identity: ConversationIdentityLike
    persona_id: str
    persona_summary: str
    relationship_mode: str
    scenario_id: str
    scenario_rules: tuple[str, ...]
    facts: tuple[str, ...]
    episodic_memories: tuple[str, ...]
    conversation_summary: str
    style_examples: tuple[str, ...]
    token_budget: int
    used_tokens: int

    @overload
    def __getitem__(self, index: int) -> ChatMessage: ...

    @overload
    def __getitem__(self, index: slice) -> tuple[ChatMessage, ...]: ...

    def __getitem__(
        self,
        index: int | slice,
    ) -> ChatMessage | tuple[ChatMessage, ...]:
        return self.conversation[index]

    def __iter__(self) -> Iterator[ChatMessage]:
        return iter(self.conversation)

    def __len__(self) -> int:
        return len(self.conversation)


def read_field(value: object, name: str, default: Any = None) -> Any:
    """Read a field from either a dataclass-like object or a mapping."""

    if isinstance(value, Mapping):
        return value.get(name, default)
    return getattr(value, name, default)
