from __future__ import annotations

from collections.abc import Callable, Sequence
from math import isfinite
from typing import Any, Protocol

from .reply_context import ConversationIdentityLike, MemoryReader, read_field


class EmbeddingProvider(Protocol):
    """Optional semantic scorer used only to reorder store candidates.

    Returning scores instead of records is an intentional trust boundary: an
    embedding implementation cannot add a record from another account or
    conversation to a result set that the structured reader already filtered.
    """

    def healthcheck(self) -> bool:
        """Return whether semantic scoring is ready for use."""

        ...

    def relevance_scores(
        self,
        query: str,
        documents: Sequence[str],
    ) -> Sequence[float]:
        """Return one relevance score for every document, in input order."""

        ...


class DisabledEmbeddingProvider:
    """Explicit no-op provider for local installs without embedding assets."""

    def healthcheck(self) -> bool:
        return False

    def relevance_scores(
        self,
        query: str,
        documents: Sequence[str],
    ) -> Sequence[float]:
        raise RuntimeError("semantic memory retrieval is disabled")


class HybridMemoryReader:
    """Rerank candidates returned by a structurally scoped memory reader.

    The wrapped reader remains responsible for identity, scenario, persona,
    relationship, validity, status, and lexical/FTS filtering.  The optional
    provider receives only plain-text projections of those candidates and can
    return only numeric scores.  Therefore it can change order but cannot
    broaden the candidate or identity boundary.  Hard policy tiers are sorted
    before model scores, so semantic relevance also cannot promote unconfirmed
    facts or machine-authored style above trusted evidence.

    Provider absence, failed health checks, scoring errors, and malformed
    scores all transparently retain the wrapped reader's deterministic order.
    This also keeps the wrapper compatible with a future reader whose base
    ordering comes from SQLite FTS rather than the current keyword lookup.
    """

    def __init__(
        self,
        structured_reader: MemoryReader,
        embedding_provider: EmbeddingProvider | None = None,
        *,
        candidate_pool_multiplier: int = 4,
        maximum_candidate_pool: int = 100,
    ) -> None:
        if candidate_pool_multiplier < 1:
            raise ValueError("candidate_pool_multiplier must be at least one")
        if maximum_candidate_pool < 1:
            raise ValueError("maximum_candidate_pool must be at least one")
        self.structured_reader = structured_reader
        self.embedding_provider = (
            embedding_provider
            if embedding_provider is not None
            else DisabledEmbeddingProvider()
        )
        self.candidate_pool_multiplier = candidate_pool_multiplier
        self.maximum_candidate_pool = maximum_candidate_pool

    def retrieve_facts(
        self,
        identity: ConversationIdentityLike,
        query: str = "",
        *,
        scenario_id: str | None = None,
        limit: int = 20,
    ) -> Sequence[Any]:
        return self._retrieve_and_rerank(
            query,
            limit,
            lambda candidate_limit: self.structured_reader.retrieve_facts(
                identity,
                query,
                scenario_id=scenario_id,
                limit=candidate_limit,
            ),
            _fact_document,
            _fact_policy_tier,
        )

    def retrieve_episodes(
        self,
        identity: ConversationIdentityLike,
        query: str = "",
        *,
        scenario_id: str | None = None,
        limit: int = 10,
    ) -> Sequence[Any]:
        return self._retrieve_and_rerank(
            query,
            limit,
            lambda candidate_limit: self.structured_reader.retrieve_episodes(
                identity,
                query,
                scenario_id=scenario_id,
                limit=candidate_limit,
            ),
            _episode_document,
            _single_policy_tier,
        )

    def latest_summary(
        self,
        identity: ConversationIdentityLike,
        *,
        scenario_id: str | None = None,
    ) -> Any | None:
        return self.structured_reader.latest_summary(
            identity,
            scenario_id=scenario_id,
        )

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
    ) -> Sequence[Any]:
        return self._retrieve_and_rerank(
            query,
            limit,
            lambda candidate_limit: self.structured_reader.retrieve_style_examples(
                identity,
                query,
                persona_id=persona_id,
                scenario_id=scenario_id,
                relationship_mode=relationship_mode,
                limit=candidate_limit,
                active_only=active_only,
            ),
            _style_document,
            _style_policy_tier,
        )

    def _retrieve_and_rerank(
        self,
        query: str,
        limit: int,
        retrieve: Callable[[int], Sequence[Any]],
        to_document: Callable[[Any], str],
        policy_tier: Callable[[Any], int],
    ) -> Sequence[Any]:
        if limit < 1:
            raise ValueError("limit must be at least one")

        normalized_query = query.strip()
        use_semantic_ranking = bool(normalized_query) and self._provider_is_healthy()
        candidate_limit = (
            self._candidate_limit(limit) if use_semantic_ranking else limit
        )
        candidates = list(retrieve(candidate_limit))
        if not use_semantic_ranking or len(candidates) < 2:
            return candidates[:limit]

        try:
            raw_scores = self.embedding_provider.relevance_scores(
                normalized_query,
                tuple(to_document(candidate) for candidate in candidates),
            )
            scores = tuple(float(score) for score in raw_scores)
            if len(scores) != len(candidates) or not all(
                isfinite(score) for score in scores
            ):
                return candidates[:limit]
        except Exception:
            return candidates[:limit]

        ranked = sorted(
            enumerate(candidates),
            key=lambda indexed: (
                policy_tier(indexed[1]),
                -scores[indexed[0]],
                indexed[0],
            ),
        )
        return [candidate for _, candidate in ranked[:limit]]

    def _provider_is_healthy(self) -> bool:
        try:
            return bool(self.embedding_provider.healthcheck())
        except Exception:
            return False

    def _candidate_limit(self, requested_limit: int) -> int:
        expanded = requested_limit * self.candidate_pool_multiplier
        effective_maximum = max(requested_limit, self.maximum_candidate_pool)
        return min(expanded, effective_maximum)


def _fact_document(value: Any) -> str:
    return _join_fields(
        value,
        "subject_id",
        "fact_key",
        "fact_value",
        "scenario_id",
        "sensitivity",
    )


def _episode_document(value: Any) -> str:
    return _join_fields(
        value,
        "title",
        "content",
        "tags",
        "scenario_id",
    )


def _style_document(value: Any) -> str:
    return _join_fields(
        value,
        "incoming_context",
        "reply_text",
        "intent",
        "scenario_id",
        "relationship_mode",
    )


def _fact_policy_tier(value: Any) -> int:
    """Keep non-confirmed facts below the user-confirmed trust boundary."""

    status = _enum_value(read_field(value, "status", "inferred"))
    return 0 if status == "user_confirmed" else 1


def _style_policy_tier(value: Any) -> int:
    """Keep machine/unknown examples below human-approved style evidence."""

    origin = _enum_value(read_field(value, "origin", "unknown"))
    return 0 if origin in {"human", "user_edited_ai"} else 1


def _single_policy_tier(value: Any) -> int:
    return 0


def _enum_value(value: Any) -> str:
    raw_value = getattr(value, "value", value)
    return str(raw_value).strip().lower()


def _join_fields(value: Any, *field_names: str) -> str:
    parts: list[str] = []
    for field_name in field_names:
        field_value = read_field(value, field_name, "")
        if isinstance(field_value, (tuple, list, set, frozenset)):
            text = " ".join(str(item).strip() for item in field_value if str(item).strip())
        else:
            text = str(field_value).strip() if field_value is not None else ""
        if text:
            parts.append(text)
    return "\n".join(parts)
