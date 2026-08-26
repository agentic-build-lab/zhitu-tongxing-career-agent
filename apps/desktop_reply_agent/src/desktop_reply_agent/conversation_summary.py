from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import re
from typing import Protocol

from .memory_models import (
    ConversationIdentity,
    ConversationSummary,
    EpisodicMemory,
)


@dataclass(frozen=True, slots=True)
class ConversationSummaryDraft:
    """Provider output before persistence metadata is attached."""

    summary_text: str
    open_items: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        summary_text = self.summary_text.strip()
        if not summary_text:
            raise ValueError("summary_text cannot be empty")
        object.__setattr__(self, "summary_text", summary_text)
        object.__setattr__(
            self,
            "open_items",
            _unique_text(self.open_items),
        )


class ConversationSummaryProvider(Protocol):
    """Compress grounded conversation episodes into a rolling summary."""

    def summarize(
        self,
        *,
        previous_summary: ConversationSummary | None,
        new_episodes: Sequence[EpisodicMemory],
        character_budget: int,
    ) -> ConversationSummaryDraft: ...


class RollingSummaryMemoryStore(Protocol):
    """The narrow MemoryStore surface required by the coordinator."""

    def latest_summary(
        self,
        identity: ConversationIdentity,
        *,
        scenario_id: str | None = None,
    ) -> ConversationSummary | None: ...

    def list_episodes(
        self,
        identity: ConversationIdentity,
        *,
        scenario_id: str | None = None,
        limit: int = 100,
    ) -> list[EpisodicMemory]: ...

    def upsert_summary(
        self,
        identity: ConversationIdentity,
        summary: ConversationSummary,
    ) -> None: ...


class DeterministicRollingSummaryProvider:
    """A local, dependency-free and extractive rolling summarizer.

    The implementation never invents conversation facts: its body is made only
    from the previous summary and verbatim title/content fragments from stored
    episodes.  Under a tight budget it reserves space for both history and the
    newest events, while open items remain separately structured.
    """

    _OPEN_ITEM_PATTERN = re.compile(
        r"(?:^|[\n；;])\s*(?:待办|未完成事项?|下一步|todo|open\s+items?)\s*[:：]\s*([^\n；;]+)",
        flags=re.IGNORECASE,
    )
    _PENDING_TAGS = frozenset(
        {
            "待办",
            "未完成",
            "待确认",
            "待回复",
            "pending",
            "todo",
            "open_item",
            "follow_up",
        }
    )

    def summarize(
        self,
        *,
        previous_summary: ConversationSummary | None,
        new_episodes: Sequence[EpisodicMemory],
        character_budget: int,
    ) -> ConversationSummaryDraft:
        _require_character_budget(character_budget)
        if not new_episodes:
            raise ValueError("new_episodes cannot be empty")

        old_text = previous_summary.summary_text if previous_summary else ""
        event_text = self._recent_event_text(new_episodes)
        summary_text = _merge_with_budget(
            previous_text=old_text,
            recent_text=event_text,
            character_budget=character_budget,
        )

        previous_items = previous_summary.open_items if previous_summary else ()
        open_items = _unique_text(
            (*previous_items, *self._extract_open_items(new_episodes))
        )
        return ConversationSummaryDraft(summary_text, open_items)

    @staticmethod
    def _recent_event_text(episodes: Sequence[EpisodicMemory]) -> str:
        # Newest first ensures the most recent grounded event survives when a
        # strict budget truncates the tail.
        fragments: list[str] = []
        for episode in reversed(episodes):
            title = _collapse_whitespace(episode.title)
            content = _collapse_whitespace(episode.content)
            if title and content and title != content:
                fragments.append(f"{title}：{content}")
            else:
                fragments.append(title or content)
        return "；".join(fragment for fragment in fragments if fragment)

    def _extract_open_items(
        self,
        episodes: Sequence[EpisodicMemory],
    ) -> tuple[str, ...]:
        extracted: list[str] = []
        for episode in episodes:
            source = f"{episode.title}\n{episode.content}"
            extracted.extend(
                _collapse_whitespace(match.group(1))
                for match in self._OPEN_ITEM_PATTERN.finditer(source)
            )
            normalized_tags = {
                tag.strip().casefold().replace("-", "_").replace(" ", "_")
                for tag in episode.tags
            }
            if normalized_tags & self._PENDING_TAGS:
                extracted.append(_collapse_whitespace(episode.content))
        return _unique_text(extracted)


class RollingSummaryCoordinator:
    """Advance one stable rolling summary using only unseen episodes."""

    def __init__(
        self,
        store: RollingSummaryMemoryStore,
        provider: ConversationSummaryProvider | None = None,
        *,
        character_budget: int = 2_000,
        min_new_episodes: int = 3,
        episode_scan_limit: int = 1_000,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        _require_character_budget(character_budget)
        if min_new_episodes < 1:
            raise ValueError("min_new_episodes must be at least one")
        if episode_scan_limit < min_new_episodes:
            raise ValueError(
                "episode_scan_limit cannot be smaller than min_new_episodes"
            )
        self._store = store
        self._provider = provider or DeterministicRollingSummaryProvider()
        self.character_budget = character_budget
        self.min_new_episodes = min_new_episodes
        self.episode_scan_limit = episode_scan_limit
        self._clock = clock or (lambda: datetime.now(timezone.utc))

    def update_if_needed(
        self,
        identity: ConversationIdentity,
        *,
        scenario_id: str = "",
    ) -> ConversationSummary | None:
        """Persist an updated summary, or return ``None`` when no write occurs."""

        normalized_scenario_id = scenario_id.strip()
        previous = self._store.latest_summary(
            identity,
            scenario_id=normalized_scenario_id,
        )
        episodes = self._store.list_episodes(
            identity,
            scenario_id=normalized_scenario_id,
            limit=self.episode_scan_limit,
        )
        ordered = sorted(episodes, key=_episode_order_key)
        new_episodes = _episodes_after_summary(ordered, previous)
        if len(new_episodes) < self.min_new_episodes:
            return None

        draft = self._provider.summarize(
            previous_summary=previous,
            new_episodes=new_episodes,
            character_budget=self.character_budget,
        )
        now = _utc_iso(self._clock())
        summary_id = self.summary_id_for(identity, normalized_scenario_id)
        created_at = (
            previous.created_at
            if previous is not None and previous.summary_id == summary_id
            else now
        )
        summary = ConversationSummary(
            summary_id=summary_id,
            summary_text=draft.summary_text,
            scenario_id=normalized_scenario_id,
            through_message_id=_episode_cursor(new_episodes[-1]),
            open_items=draft.open_items,
            created_at=created_at,
            updated_at=now,
        )
        self._store.upsert_summary(identity, summary)
        return summary

    def refresh(
        self,
        identity: ConversationIdentity,
        *,
        scenario_id: str = "",
    ) -> ConversationSummary | None:
        """Alias retained for callers that model summary updates as refreshes."""

        return self.update_if_needed(identity, scenario_id=scenario_id)

    @staticmethod
    def summary_id_for(
        identity: ConversationIdentity,
        scenario_id: str = "",
    ) -> str:
        source = f"{identity.namespace_key}\x1f{scenario_id.strip()}".encode("utf-8")
        digest = hashlib.sha256(source).hexdigest()[:24]
        return f"rolling-summary-{digest}"


def _episodes_after_summary(
    episodes: Sequence[EpisodicMemory],
    previous: ConversationSummary | None,
) -> list[EpisodicMemory]:
    if previous is None or not previous.through_message_id:
        return list(episodes)

    cursor = previous.through_message_id
    cursor_index = -1
    for index, episode in enumerate(episodes):
        if cursor == _episode_cursor(episode) or cursor in episode.source_message_ids:
            cursor_index = index
    if cursor_index >= 0:
        return list(episodes[cursor_index + 1 :])

    # A scan window may no longer contain the cursor.  In that case, timestamp
    # filtering avoids replaying old episodes while still admitting records
    # inserted or updated after the prior summary.
    previous_time = _timestamp_value(previous.updated_at)
    return [
        episode
        for episode in episodes
        if _episode_updated_value(episode) > previous_time
    ]


def _episode_cursor(episode: EpisodicMemory) -> str:
    if episode.source_message_ids:
        return episode.source_message_ids[-1]
    return f"episode:{episode.episode_id}"


def _episode_order_key(episode: EpisodicMemory) -> tuple[float, float, str]:
    occurred = _timestamp_value(episode.occurred_at)
    updated = _episode_updated_value(episode)
    return (occurred or updated, updated, episode.episode_id)


def _episode_updated_value(episode: EpisodicMemory) -> float:
    return max(
        _timestamp_value(episode.updated_at),
        _timestamp_value(episode.created_at),
    )


def _timestamp_value(value: str) -> float:
    if not value.strip():
        return 0.0
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return 0.0
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.timestamp()


def _utc_iso(value: datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat()


def _merge_with_budget(
    *,
    previous_text: str,
    recent_text: str,
    character_budget: int,
) -> str:
    previous_text = _collapse_whitespace(previous_text)
    recent_text = _collapse_whitespace(recent_text)
    if not previous_text:
        return _clip(recent_text, character_budget)
    if not recent_text:
        return _clip(previous_text, character_budget)

    separator = "\n最近："
    prefix = "之前："
    available = character_budget - len(prefix) - len(separator)
    if available < 2:
        return _clip(recent_text, character_budget)

    # Retain a grounded fragment of history, but allocate most capacity to the
    # newest episodes.  The split is deterministic and exact-budget safe.
    previous_budget = min(len(previous_text), max(1, available // 3))
    recent_budget = available - previous_budget
    if recent_budget < 1:
        recent_budget = 1
        previous_budget = available - 1
    merged = (
        f"{prefix}{_clip(previous_text, previous_budget)}"
        f"{separator}{_clip(recent_text, recent_budget)}"
    )
    return merged[:character_budget]


def _clip(value: str, limit: int) -> str:
    if len(value) <= limit:
        return value
    if limit <= 1:
        return value[:limit]
    return f"{value[: limit - 1]}…"


def _collapse_whitespace(value: str) -> str:
    return " ".join(value.split())


def _unique_text(values: Sequence[str]) -> tuple[str, ...]:
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        normalized = _collapse_whitespace(value)
        if not normalized or normalized in seen:
            continue
        seen.add(normalized)
        result.append(normalized)
    return tuple(result)


def _require_character_budget(character_budget: int) -> None:
    if character_budget < 1:
        raise ValueError("character_budget must be at least one")
