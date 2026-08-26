from __future__ import annotations

from datetime import datetime, timezone

from desktop_reply_agent.conversation_summary import (
    ConversationSummaryDraft,
    DeterministicRollingSummaryProvider,
    RollingSummaryCoordinator,
)
from desktop_reply_agent.memory_models import (
    ConversationIdentity,
    ConversationSummary,
    EpisodicMemory,
)
from desktop_reply_agent.memory_store import MemoryStore


def _identity() -> ConversationIdentity:
    return ConversationIdentity(
        channel_type="wechat",
        channel_account_id="owner",
        conversation_id="recruiter-chat",
        participant_id="recruiter-a",
    )


def _episode(
    number: int,
    *,
    content: str | None = None,
    tags: tuple[str, ...] = (),
) -> EpisodicMemory:
    timestamp = f"2026-07-11T08:{number:02d}:00+00:00"
    return EpisodicMemory(
        episode_id=f"episode-{number}",
        title=f"事件 {number}",
        content=content or f"这是第 {number} 个已发生的事件",
        scenario_id="job_search",
        occurred_at=timestamp,
        source_message_ids=(f"message-{number}",),
        tags=tags,
        created_at=timestamp,
        updated_at=timestamp,
    )


def test_provider_merges_old_summary_and_preserves_open_items() -> None:
    provider = DeterministicRollingSummaryProvider()
    previous = ConversationSummary(
        summary_id="old",
        summary_text="此前正在协调算法工程师岗位的面试安排",
        scenario_id="job_search",
        through_message_id="message-1",
        open_items=("等待确认办公地点",),
    )

    draft = provider.summarize(
        previous_summary=previous,
        new_episodes=(
            _episode(2, content="HR 提供了岗位说明"),
            _episode(3, content="待办：周五前发送作品集"),
        ),
        character_budget=160,
    )

    assert "协调算法工程师岗位" in draft.summary_text
    assert "HR 提供了岗位说明" in draft.summary_text
    assert "周五前发送作品集" in draft.summary_text
    assert draft.open_items == ("等待确认办公地点", "周五前发送作品集")


def test_provider_respects_budget_and_prioritizes_latest_event() -> None:
    provider = DeterministicRollingSummaryProvider()
    previous = ConversationSummary(
        summary_id="old",
        summary_text="很长的历史摘要" * 20,
    )

    draft = provider.summarize(
        previous_summary=previous,
        new_episodes=(
            _episode(2, content="较早事件" * 20),
            _episode(3, content="最新确认"),
        ),
        character_budget=64,
    )

    assert len(draft.summary_text) <= 64
    assert "历史摘要" in draft.summary_text
    assert "最新确认" in draft.summary_text


def test_coordinator_waits_for_threshold_then_writes(tmp_path) -> None:
    store = MemoryStore(tmp_path / "memory.sqlite3")
    identity = _identity()
    coordinator = RollingSummaryCoordinator(
        store,
        min_new_episodes=3,
        clock=lambda: datetime(2026, 7, 11, 9, tzinfo=timezone.utc),
    )
    store.upsert_episode(identity, _episode(1))
    store.upsert_episode(identity, _episode(2))

    assert coordinator.update_if_needed(identity, scenario_id="job_search") is None
    assert store.latest_summary(identity, scenario_id="job_search") is None

    store.upsert_episode(identity, _episode(3))
    summary = coordinator.update_if_needed(identity, scenario_id="job_search")

    assert summary is not None
    assert summary.through_message_id == "message-3"
    assert store.latest_summary(identity, scenario_id="job_search") == summary


def test_coordinator_is_idempotent_and_summary_id_is_stable(tmp_path) -> None:
    store = MemoryStore(tmp_path / "memory.sqlite3")
    identity = _identity()
    coordinator = RollingSummaryCoordinator(store, min_new_episodes=1)
    store.upsert_episode(identity, _episode(1))

    first = coordinator.update_if_needed(identity, scenario_id="job_search")
    second = coordinator.update_if_needed(identity, scenario_id="job_search")

    assert first is not None
    assert second is None
    assert first.summary_id == coordinator.summary_id_for(identity, "job_search")
    assert len(store.list_summaries(identity, scenario_id="job_search")) == 1


class _RecordingProvider:
    def __init__(self) -> None:
        self.calls: list[tuple[str, ...]] = []

    def summarize(
        self,
        *,
        previous_summary: ConversationSummary | None,
        new_episodes: tuple[EpisodicMemory, ...] | list[EpisodicMemory],
        character_budget: int,
    ) -> ConversationSummaryDraft:
        self.calls.append(tuple(episode.episode_id for episode in new_episodes))
        old = previous_summary.summary_text if previous_summary else "首次"
        return ConversationSummaryDraft(f"{old}；新增 {len(new_episodes)} 条")


def test_coordinator_uses_cursor_and_only_passes_unseen_episodes(tmp_path) -> None:
    store = MemoryStore(tmp_path / "memory.sqlite3")
    identity = _identity()
    provider = _RecordingProvider()
    coordinator = RollingSummaryCoordinator(
        store,
        provider,
        min_new_episodes=1,
    )
    store.upsert_episode(identity, _episode(1))
    store.upsert_episode(identity, _episode(2))
    first = coordinator.update_if_needed(identity, scenario_id="job_search")
    assert first is not None
    assert first.through_message_id == "message-2"

    store.upsert_episode(identity, _episode(3))
    second = coordinator.update_if_needed(identity, scenario_id="job_search")

    assert second is not None
    assert provider.calls == [("episode-1", "episode-2"), ("episode-3",)]
    assert second.through_message_id == "message-3"
    assert second.summary_id == first.summary_id
