from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import pytest

from desktop_reply_agent.hybrid_memory_reader import (
    DisabledEmbeddingProvider,
    HybridMemoryReader,
)


@dataclass(frozen=True)
class FakeIdentity:
    channel_type: str
    channel_account_id: str
    conversation_id: str
    participant_id: str


class FakeStructuredReader:
    def __init__(self) -> None:
        self.facts = [
            {"fact_id": "fact-a", "fact_key": "城市", "fact_value": "上海"},
            {"fact_id": "fact-b", "fact_key": "方向", "fact_value": "算法"},
            {"fact_id": "fact-c", "fact_key": "技能", "fact_value": "Python"},
            {"fact_id": "fact-d", "fact_key": "薪资", "fact_value": "30k"},
        ]
        self.episodes = [
            {"episode_id": "episode-a", "title": "初聊", "content": "介绍背景"},
            {"episode_id": "episode-b", "title": "约面", "content": "下周面试"},
        ]
        self.styles = [
            {"example_id": "style-a", "incoming_context": "在吗", "reply_text": "在呀"},
            {"example_id": "style-b", "incoming_context": "方便聊吗", "reply_text": "可以的"},
        ]
        self.calls: list[tuple[str, FakeIdentity, str, dict[str, Any]]] = []

    def retrieve_facts(self, identity, query="", **kwargs):
        self.calls.append(("facts", identity, query, kwargs))
        return self.facts[: kwargs["limit"]]

    def retrieve_episodes(self, identity, query="", **kwargs):
        self.calls.append(("episodes", identity, query, kwargs))
        return self.episodes[: kwargs["limit"]]

    def latest_summary(self, identity, **kwargs):
        self.calls.append(("summary", identity, "", kwargs))
        return {"summary_id": "summary-a", "summary_text": "正在沟通面试"}

    def retrieve_style_examples(self, identity, query="", **kwargs):
        self.calls.append(("styles", identity, query, kwargs))
        return self.styles[: kwargs["limit"]]


class ScoreProvider:
    def __init__(self, scores: list[float], *, healthy: bool = True) -> None:
        self.scores = scores
        self.healthy = healthy
        self.documents: tuple[str, ...] = ()

    def healthcheck(self) -> bool:
        return self.healthy

    def relevance_scores(self, query, documents):
        self.documents = tuple(documents)
        return self.scores


IDENTITY = FakeIdentity("desktop", "account-a", "chat-a", "person-a")


def test_disabled_provider_preserves_store_order_and_requested_limit() -> None:
    store = FakeStructuredReader()
    reader = HybridMemoryReader(store, DisabledEmbeddingProvider())

    result = reader.retrieve_facts(
        IDENTITY,
        "算法岗位",
        scenario_id="job_seeking",
        limit=2,
    )

    assert [item["fact_id"] for item in result] == ["fact-a", "fact-b"]
    assert store.calls == [
        (
            "facts",
            IDENTITY,
            "算法岗位",
            {"scenario_id": "job_seeking", "limit": 2},
        )
    ]


@pytest.mark.parametrize("failure", ["unhealthy", "healthcheck", "scoring"])
def test_provider_failures_transparently_fall_back_to_store_ranking(
    failure: str,
) -> None:
    class FailingProvider(ScoreProvider):
        def healthcheck(self) -> bool:
            if failure == "healthcheck":
                raise RuntimeError("model assets unavailable")
            return failure != "unhealthy"

        def relevance_scores(self, query, documents):
            if failure == "scoring":
                raise RuntimeError("embedding process stopped")
            return super().relevance_scores(query, documents)

    store = FakeStructuredReader()
    reader = HybridMemoryReader(store, FailingProvider([0.1, 0.9, 0.5, 0.2]))

    result = reader.retrieve_facts(IDENTITY, "岗位", limit=2)

    assert [item["fact_id"] for item in result] == ["fact-a", "fact-b"]
    expected_pool_limit = 8 if failure == "scoring" else 2
    assert store.calls[0][3]["limit"] == expected_pool_limit


@pytest.mark.parametrize("scores", [[1.0], [1.0, float("nan"), 0.2, 0.1]])
def test_malformed_scores_preserve_store_ranking(scores: list[float]) -> None:
    store = FakeStructuredReader()
    reader = HybridMemoryReader(store, ScoreProvider(scores))

    result = reader.retrieve_facts(IDENTITY, "岗位", limit=3)

    assert [item["fact_id"] for item in result] == [
        "fact-a",
        "fact-b",
        "fact-c",
    ]


def test_semantic_scores_only_rerank_store_candidates_and_ties_are_stable() -> None:
    store = FakeStructuredReader()
    provider = ScoreProvider([0.4, 0.9, 0.9, 0.1])
    reader = HybridMemoryReader(
        store,
        provider,
        candidate_pool_multiplier=3,
        maximum_candidate_pool=20,
    )

    result = reader.retrieve_facts(IDENTITY, "算法发展", limit=2)

    assert [item["fact_id"] for item in result] == ["fact-b", "fact-c"]
    assert store.calls[0][3]["limit"] == 6
    assert "算法" in provider.documents[1]
    assert "Python" in provider.documents[2]


def test_semantic_score_cannot_promote_unconfirmed_fact_above_confirmed_fact() -> None:
    store = FakeStructuredReader()
    store.facts = [
        {
            "fact_id": "confirmed",
            "fact_key": "城市",
            "fact_value": "上海",
            "status": "user_confirmed",
        },
        {
            "fact_id": "inferred",
            "fact_key": "城市",
            "fact_value": "北京",
            "status": "inferred",
        },
        {
            "fact_id": "conflicted",
            "fact_key": "城市",
            "fact_value": "深圳",
            "status": "conflicted",
        },
        {
            "fact_id": "expired",
            "fact_key": "城市",
            "fact_value": "广州",
            "status": "expired",
        },
    ]
    provider = ScoreProvider([0.0, 10_000.0, 9_000.0, 8_000.0])
    reader = HybridMemoryReader(store, provider)

    result = reader.retrieve_facts(IDENTITY, "工作城市", limit=4)

    assert [item["fact_id"] for item in result] == [
        "confirmed",
        "inferred",
        "conflicted",
        "expired",
    ]


def test_semantic_score_cannot_promote_untrusted_style_above_human_evidence() -> None:
    store = FakeStructuredReader()
    store.styles = [
        {
            "example_id": "human",
            "incoming_context": "在吗",
            "reply_text": "在呀",
            "origin": "human",
        },
        {
            "example_id": "edited",
            "incoming_context": "方便吗",
            "reply_text": "可以呀",
            "origin": "user_edited_ai",
        },
        {
            "example_id": "unknown",
            "incoming_context": "你好",
            "reply_text": "您好",
            "origin": "unknown",
        },
        {
            "example_id": "generated",
            "incoming_context": "你好",
            "reply_text": "您好，请问有什么可以帮您",
            "origin": "ai_generated",
        },
    ]
    provider = ScoreProvider([0.1, 0.2, 10_000.0, 9_000.0])
    reader = HybridMemoryReader(store, provider)

    result = reader.retrieve_style_examples(IDENTITY, "自然聊天", limit=4)

    assert [item["example_id"] for item in result] == [
        "edited",
        "human",
        "unknown",
        "generated",
    ]


def test_identity_and_style_scopes_are_enforced_before_reranking() -> None:
    class ScopedReader(FakeStructuredReader):
        def retrieve_style_examples(self, identity, query="", **kwargs):
            self.calls.append(("styles", identity, query, kwargs))
            assert identity is IDENTITY
            assert kwargs == {
                "persona_id": "persona-a",
                "scenario_id": "job_seeking",
                "relationship_mode": "recruiter",
                "limit": 10,
                "active_only": True,
            }
            # A record belonging to another identity exists outside this list,
            # but the provider never receives or returns it.
            return self.styles

    store = ScopedReader()
    provider = ScoreProvider([0.1, 1.0])
    reader = HybridMemoryReader(store, provider, candidate_pool_multiplier=5)

    result = reader.retrieve_style_examples(
        IDENTITY,
        "自然回复",
        persona_id="persona-a",
        scenario_id="job_seeking",
        relationship_mode="recruiter",
        limit=2,
        active_only=True,
    )

    assert [item["example_id"] for item in result] == ["style-b", "style-a"]
    assert all(item in store.styles for item in result)
    assert len(provider.documents) == len(store.styles)


def test_latest_summary_is_delegated_without_semantic_processing() -> None:
    store = FakeStructuredReader()
    provider = ScoreProvider([1.0])
    reader = HybridMemoryReader(store, provider)

    summary = reader.latest_summary(IDENTITY, scenario_id="job_seeking")

    assert summary == {"summary_id": "summary-a", "summary_text": "正在沟通面试"}
    assert provider.documents == ()
    assert store.calls == [
        ("summary", IDENTITY, "", {"scenario_id": "job_seeking"})
    ]


def test_blank_query_skips_semantic_provider_and_keeps_store_order() -> None:
    store = FakeStructuredReader()
    provider = ScoreProvider([0.0, 1.0])
    reader = HybridMemoryReader(store, provider)

    result = reader.retrieve_episodes(IDENTITY, "  ", limit=2)

    assert [item["episode_id"] for item in result] == ["episode-a", "episode-b"]
    assert provider.documents == ()
    assert store.calls[0][3]["limit"] == 2
