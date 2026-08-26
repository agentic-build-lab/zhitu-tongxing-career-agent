from datetime import datetime, timezone
import sqlite3

import pytest

import desktop_reply_agent.memory_store as memory_store_module
from desktop_reply_agent.memory_models import (
    ConversationIdentity,
    ConversationSummary,
    EpisodicMemory,
    MemoryFact,
    MemoryFactStatus,
    ReplyFeedback,
    ReplyFeedbackAction,
    StyleExample,
    StyleExampleOrigin,
)
from desktop_reply_agent.memory_store import MemoryStore


NOW = "2026-07-11T08:00:00+00:00"


def identity(
    *,
    channel_type: str = "wechat",
    channel_account_id: str = "account-a",
    conversation_id: str = "conversation-a",
    participant_id: str = "alice",
) -> ConversationIdentity:
    return ConversationIdentity(
        channel_type=channel_type,
        channel_account_id=channel_account_id,
        conversation_id=conversation_id,
        participant_id=participant_id,
    )


def fact(
    fact_id: str,
    fact_key: str,
    fact_value: str,
    *,
    status: MemoryFactStatus = MemoryFactStatus.INFERRED,
    confidence: float = 0.8,
    scenario_id: str = "job_search",
    valid_from: str = "",
    valid_until: str = "",
) -> MemoryFact:
    return MemoryFact(
        fact_id=fact_id,
        subject_id="persona-owner",
        fact_key=fact_key,
        fact_value=fact_value,
        scenario_id=scenario_id,
        confidence=confidence,
        status=status,
        source_message_id=f"message-{fact_id}",
        valid_from=valid_from,
        valid_until=valid_until,
        sensitivity="personal",
        created_at=NOW,
        updated_at=NOW,
    )


def test_conversation_identity_requires_every_dimension_and_has_stable_key() -> None:
    current = identity()
    assert current.namespace_key == "6:wechat|9:account-a|14:conversation-a|5:alice"
    assert current.namespace_key != identity(participant_id="alice|extra").namespace_key

    for field_name in (
        "channel_type",
        "channel_account_id",
        "conversation_id",
        "participant_id",
    ):
        values = {
            "channel_type": "wechat",
            "channel_account_id": "account-a",
            "conversation_id": "conversation-a",
            "participant_id": "alice",
        }
        values[field_name] = "   "
        with pytest.raises(ValueError, match=field_name):
            ConversationIdentity(**values)


def test_memory_store_persists_every_memory_type_after_reopen(tmp_path) -> None:
    path = tmp_path / "memory.sqlite3"
    current = identity()
    store = MemoryStore(path)
    store.upsert_fact(
        current,
        fact(
            "fact-city",
            "preferred_city",
            "上海",
            status=MemoryFactStatus.USER_CONFIRMED,
        ),
    )
    store.upsert_episode(
        current,
        EpisodicMemory(
            episode_id="episode-interview",
            title="面试预约",
            content="与招聘经理约定周三下午面试",
            scenario_id="job_search",
            occurred_at=NOW,
            source_message_ids=("message-1", "message-2"),
            tags=("面试", "待办"),
            importance=0.9,
            created_at=NOW,
            updated_at=NOW,
        ),
    )
    store.upsert_summary(
        current,
        ConversationSummary(
            summary_id="summary-1",
            summary_text="正在协调算法工程师岗位的面试时间。",
            scenario_id="job_search",
            through_message_id="message-2",
            open_items=("确认周三具体时间",),
            created_at=NOW,
            updated_at=NOW,
        ),
    )
    store.upsert_style_example(
        current,
        StyleExample(
            example_id="style-1",
            persona_id="persona-owner",
            incoming_context="周三下午方便面试吗？",
            reply_text="可以呀，三点以后都行",
            scenario_id="job_search",
            relationship_mode="recruiter",
            intent="schedule_interview",
            origin=StyleExampleOrigin.HUMAN,
            source_message_id="message-2",
            created_at=NOW,
            updated_at=NOW,
        ),
    )

    reopened = MemoryStore(path)
    assert reopened.list_facts(current, as_of=NOW)[0].fact_value == "上海"
    assert reopened.list_episodes(current)[0].tags == ("面试", "待办")
    assert reopened.latest_summary(current).open_items == ("确认周三具体时间",)
    assert reopened.list_style_examples(current)[0].reply_text == "可以呀，三点以后都行"


def test_all_identity_dimensions_are_isolated_even_for_same_record_id(tmp_path) -> None:
    store = MemoryStore(tmp_path / "memory.sqlite3")
    identities = (
        identity(),
        identity(channel_type="desktop"),
        identity(channel_account_id="account-b"),
        identity(conversation_id="conversation-b"),
        identity(participant_id="bob"),
    )
    for index, namespace in enumerate(identities):
        store.upsert_fact(
            namespace,
            fact(
                "same-id",
                "preferred_city",
                f"city-{index}",
                status=MemoryFactStatus.USER_CONFIRMED,
            ),
        )

    for index, namespace in enumerate(identities):
        records = store.list_facts(namespace, as_of=NOW)
        assert [record.fact_value for record in records] == [f"city-{index}"]


def test_fact_inspection_and_delete_include_inactive_without_cross_identity(tmp_path) -> None:
    store = MemoryStore(tmp_path / "memory.sqlite3")
    current = identity()
    other = identity(participant_id="bob")
    store.upsert_fact(
        current,
        fact(
            "expired-fact",
            "old_city",
            "北京",
            status=MemoryFactStatus.EXPIRED,
        ),
    )
    store.upsert_fact(
        other,
        fact(
            "expired-fact",
            "old_city",
            "深圳",
            status=MemoryFactStatus.EXPIRED,
        ),
    )

    assert store.get_fact(current, "expired-fact").fact_value == "北京"
    assert [item.fact_id for item in store.list_all_facts(current)] == [
        "expired-fact"
    ]
    assert store.delete_fact(current, "expired-fact") is True
    assert store.delete_fact(current, "expired-fact") is False
    assert store.get_fact(current, "expired-fact") is None
    assert store.get_fact(other, "expired-fact").fact_value == "深圳"


def test_fact_retrieval_excludes_invalid_facts_and_prioritizes_confirmed(tmp_path) -> None:
    store = MemoryStore(tmp_path / "memory.sqlite3")
    current = identity()
    store.upsert_fact(
        current,
        fact(
            "inferred",
            "salary_expectation",
            "40k",
            status=MemoryFactStatus.INFERRED,
            confidence=0.99,
        ),
    )
    store.upsert_fact(
        current,
        fact(
            "confirmed",
            "salary_expectation",
            "35k",
            status=MemoryFactStatus.USER_CONFIRMED,
            confidence=0.5,
        ),
    )
    store.upsert_fact(
        current,
        fact(
            "conflicted",
            "salary_expectation",
            "30k",
            status=MemoryFactStatus.CONFLICTED,
        ),
    )
    store.upsert_fact(
        current,
        fact(
            "expired-status",
            "salary_expectation",
            "25k",
            status=MemoryFactStatus.EXPIRED,
        ),
    )
    store.upsert_fact(
        current,
        fact(
            "expired-date",
            "salary_expectation",
            "20k",
            valid_until="2026-07-10T00:00:00Z",
        ),
    )
    store.upsert_fact(
        current,
        fact(
            "not-started",
            "salary_expectation",
            "50k",
            valid_from="2026-07-12T00:00:00Z",
        ),
    )

    records = store.retrieve_facts(
        current,
        "salary",
        scenario_id="job_search",
        as_of=datetime(2026, 7, 11, 8, tzinfo=timezone.utc),
    )
    assert [record.fact_id for record in records] == ["confirmed", "inferred"]


def test_scenario_retrieval_includes_global_memory_without_mixing_other_scenarios(
    tmp_path,
) -> None:
    store = MemoryStore(tmp_path / "memory.sqlite3")
    current = identity()
    for fact_id, scenario_id, value in (
        ("global", "", "上海"),
        ("job", "job_search", "算法工程师"),
        ("shopping", "shopping", "显示器"),
    ):
        store.upsert_fact(
            current,
            fact(
                fact_id,
                "preference",
                value,
                scenario_id=scenario_id,
                status=MemoryFactStatus.USER_CONFIRMED,
            ),
        )

    records = store.retrieve_facts(
        current,
        scenario_id="job_search",
        as_of=NOW,
    )

    assert {record.fact_id for record in records} == {"global", "job"}


def test_keyword_and_metadata_retrieval_are_deterministic(tmp_path) -> None:
    store = MemoryStore(tmp_path / "memory.sqlite3")
    current = identity()
    store.upsert_episode(
        current,
        EpisodicMemory(
            episode_id="job-episode",
            title="算法面试",
            content="约定准备 Python 和机器学习项目",
            scenario_id="job_search",
            tags=("面试",),
            importance=0.8,
            created_at=NOW,
            updated_at=NOW,
        ),
    )
    store.upsert_episode(
        current,
        EpisodicMemory(
            episode_id="shopping-episode",
            title="购买显示器",
            content="和卖家讨论价格",
            scenario_id="shopping",
            tags=("砍价",),
            importance=1.0,
            created_at=NOW,
            updated_at=NOW,
        ),
    )
    store.upsert_style_example(
        current,
        StyleExample(
            example_id="human-recruiter",
            persona_id="owner",
            incoming_context="什么时候方便面试",
            reply_text="周三下午都可以",
            scenario_id="job_search",
            relationship_mode="recruiter",
            intent="schedule",
            origin=StyleExampleOrigin.HUMAN,
            created_at=NOW,
            updated_at=NOW,
        ),
    )
    store.upsert_style_example(
        current,
        StyleExample(
            example_id="inactive-recruiter",
            persona_id="owner",
            incoming_context="什么时候方便面试",
            reply_text="随时可以",
            scenario_id="job_search",
            relationship_mode="recruiter",
            origin=StyleExampleOrigin.AI_GENERATED,
            active=False,
            created_at=NOW,
            updated_at=NOW,
        ),
    )
    store.upsert_style_example(
        current,
        StyleExample(
            example_id="human-friend",
            persona_id="owner",
            incoming_context="什么时候出来玩",
            reply_text="周三吧",
            scenario_id="social",
            relationship_mode="friend",
            origin=StyleExampleOrigin.HUMAN,
            created_at=NOW,
            updated_at=NOW,
        ),
    )

    episodes = store.retrieve_episodes(
        current, "Python 面试", scenario_id="job_search", limit=5
    )
    assert [episode.episode_id for episode in episodes] == ["job-episode"]

    examples = store.retrieve_style_examples(
        current,
        "面试",
        persona_id="owner",
        scenario_id="job_search",
        relationship_mode="recruiter",
        limit=5,
    )
    assert [example.example_id for example in examples] == ["human-recruiter"]


def test_latest_summary_honors_scenario_filter(tmp_path) -> None:
    store = MemoryStore(tmp_path / "memory.sqlite3")
    current = identity()
    store.upsert_summary(
        current,
        ConversationSummary(
            summary_id="job-old",
            summary_text="旧求职摘要",
            scenario_id="job_search",
            created_at="2026-07-09T00:00:00Z",
            updated_at="2026-07-09T00:00:00Z",
        ),
    )
    store.upsert_summary(
        current,
        ConversationSummary(
            summary_id="job-new",
            summary_text="新求职摘要",
            scenario_id="job_search",
            created_at="2026-07-10T00:00:00Z",
            updated_at="2026-07-10T00:00:00Z",
        ),
    )
    store.upsert_summary(
        current,
        ConversationSummary(
            summary_id="social-newest",
            summary_text="社交摘要",
            scenario_id="social",
            created_at="2026-07-11T00:00:00Z",
            updated_at="2026-07-11T00:00:00Z",
        ),
    )

    assert store.latest_summary(current).summary_id == "social-newest"
    assert store.latest_summary(current, scenario_id="job_search").summary_id == "job-new"


def test_reply_feedback_round_trips_updates_and_remains_isolated(tmp_path) -> None:
    store = MemoryStore(tmp_path / "memory.sqlite3")
    current = identity()
    other = identity(participant_id="bob")
    accepted = ReplyFeedback(
        feedback_id="feedback-1",
        incoming_message_id="message-9",
        proposed_reply="三点可以。",
        final_reply="三点可以呀",
        scenario_id="job_search",
        persona_id="owner",
        relationship_mode="recruiter",
        action=ReplyFeedbackAction.EDITED,
        selected_candidate_index=1,
        notes="去掉正式标点",
        created_at=NOW,
    )
    store.record_feedback(current, accepted)
    store.record_feedback(
        other,
        ReplyFeedback(
            feedback_id="feedback-1",
            incoming_message_id="message-1",
            proposed_reply="另一个会话",
            final_reply="另一个会话",
            action=ReplyFeedbackAction.ACCEPTED,
            created_at=NOW,
        ),
    )

    updated = ReplyFeedback(
        feedback_id="feedback-1",
        incoming_message_id="message-9",
        proposed_reply="三点可以。",
        final_reply="三点之后都行呀",
        scenario_id="job_search",
        persona_id="owner",
        relationship_mode="recruiter",
        action=ReplyFeedbackAction.EDITED,
        selected_candidate_index=1,
        notes="最终发送版本",
        created_at=NOW,
    )
    store.upsert_feedback(current, updated)

    records = store.retrieve_feedback(
        current, "最终", scenario_id="job_search", persona_id="owner"
    )
    assert records == [updated]
    assert store.list_feedback(other)[0].proposed_reply == "另一个会话"


def test_memory_store_rejects_in_memory_database() -> None:
    with pytest.raises(ValueError, match="file-backed"):
        MemoryStore(":memory:")


def test_trigram_fragment_recall_preserves_all_hard_filters(tmp_path) -> None:
    store = MemoryStore(tmp_path / "memory.sqlite3")
    current = identity()
    other = identity(participant_id="bob")
    store.upsert_fact(
        current,
        fact(
            "eligible-fact",
            "career_direction",
            "工业自动化控制",
            status=MemoryFactStatus.USER_CONFIRMED,
        ),
    )
    store.upsert_fact(
        current,
        fact(
            "wrong-status",
            "career_direction",
            "自动化设备维护",
            status=MemoryFactStatus.CONFLICTED,
        ),
    )
    store.upsert_fact(
        current,
        fact(
            "expired-fact",
            "career_direction",
            "自动化测试",
            valid_until="2026-07-10T00:00:00Z",
        ),
    )
    store.upsert_fact(
        current,
        fact(
            "wrong-scenario",
            "career_direction",
            "自动化家居",
            scenario_id="shopping",
            status=MemoryFactStatus.USER_CONFIRMED,
        ),
    )
    store.upsert_fact(
        other,
        fact(
            "other-identity",
            "career_direction",
            "自动化控制",
            status=MemoryFactStatus.USER_CONFIRMED,
        ),
    )

    facts = store.retrieve_facts(
        current,
        "自动化",
        scenario_id="job_search",
        subject_id="persona-owner",
        as_of=NOW,
    )
    assert [item.fact_id for item in facts] == ["eligible-fact"]

    def episode(
        episode_id: str,
        *,
        scenario_id: str = "job_search",
    ) -> EpisodicMemory:
        return EpisodicMemory(
            episode_id=episode_id,
            title="智能驾驶项目",
            content="讨论感知算法岗位",
            scenario_id=scenario_id,
            importance=0.8,
            created_at=NOW,
            updated_at=NOW,
        )

    store.upsert_episode(current, episode("eligible-episode"))
    store.upsert_episode(current, episode("wrong-episode", scenario_id="social"))
    store.upsert_episode(other, episode("other-episode"))
    episodes = store.retrieve_episodes(
        current, "智能驾驶", scenario_id="job_search"
    )
    assert [item.episode_id for item in episodes] == ["eligible-episode"]

    def style(
        example_id: str,
        *,
        persona_id: str = "owner",
        scenario_id: str = "job_search",
        relationship_mode: str = "recruiter",
        origin: StyleExampleOrigin = StyleExampleOrigin.HUMAN,
        active: bool = True,
    ) -> StyleExample:
        return StyleExample(
            example_id=example_id,
            persona_id=persona_id,
            incoming_context="我们沟通面试安排",
            reply_text="好的，我确认一下时间",
            scenario_id=scenario_id,
            relationship_mode=relationship_mode,
            intent="schedule_interview",
            origin=origin,
            active=active,
            created_at=NOW,
            updated_at=NOW,
        )

    store.upsert_style_example(current, style("eligible-style"))
    store.upsert_style_example(current, style("inactive-style", active=False))
    store.upsert_style_example(
        current, style("wrong-persona", persona_id="assistant")
    )
    store.upsert_style_example(
        current, style("wrong-relationship", relationship_mode="friend")
    )
    store.upsert_style_example(
        current,
        style("wrong-origin", origin=StyleExampleOrigin.AI_GENERATED),
    )
    store.upsert_style_example(other, style("other-style"))
    examples = store.retrieve_style_examples(
        current,
        "面试安排",
        persona_id="owner",
        scenario_id="job_search",
        relationship_mode="recruiter",
        origins=(StyleExampleOrigin.HUMAN, StyleExampleOrigin.USER_EDITED_AI),
    )
    assert [item.example_id for item in examples] == ["eligible-style"]


def test_short_and_mixed_terms_retain_like_fallback(tmp_path) -> None:
    store = MemoryStore(tmp_path / "memory.sqlite3")
    current = identity()
    store.upsert_episode(
        current,
        EpisodicMemory(
            episode_id="mixed-search",
            title="AI 自动化面试准备",
            content="复习项目经历",
            scenario_id="job_search",
            importance=0.8,
            created_at=NOW,
            updated_at=NOW,
        ),
    )

    assert [
        item.episode_id
        for item in store.retrieve_episodes(
            current, "面试", scenario_id="job_search"
        )
    ] == ["mixed-search"]
    assert [
        item.episode_id
        for item in store.retrieve_episodes(
            current, "AI 自动化", scenario_id="job_search"
        )
    ] == ["mixed-search"]


def test_full_chinese_message_recalls_an_embedded_memory_fragment(tmp_path) -> None:
    store = MemoryStore(tmp_path / "memory.sqlite3")
    current = identity()
    store.upsert_episode(
        current,
        EpisodicMemory(
            episode_id="algorithm-role",
            title="算法岗位",
            content="目标方向是机器学习工程师",
            scenario_id="job_search",
            importance=0.8,
            created_at=NOW,
            updated_at=NOW,
        ),
    )

    records = store.retrieve_episodes(
        current,
        "我们继续聊算法岗位吧",
        scenario_id="job_search",
    )
    assert [item.episode_id for item in records] == ["algorithm-role"]


def test_nonempty_fts_query_uses_bm25_before_episode_business_order(tmp_path) -> None:
    store = MemoryStore(tmp_path / "memory.sqlite3")
    if not store.fts5_trigram_available:
        pytest.skip("SQLite runtime does not provide FTS5 trigram")
    current = identity()
    for episode_id, content, importance in (
        ("high-importance", "自动化", 1.0),
        ("high-relevance", "自动化 自动化 自动化", 0.1),
    ):
        store.upsert_episode(
            current,
            EpisodicMemory(
                episode_id=episode_id,
                title="职业方向",
                content=content,
                scenario_id="job_search",
                importance=importance,
                created_at=NOW,
                updated_at=NOW,
            ),
        )

    assert [item.episode_id for item in store.list_episodes(current)] == [
        "high-importance",
        "high-relevance",
    ]
    assert [
        item.episode_id for item in store.retrieve_episodes(current, "自动化")
    ] == ["high-relevance", "high-importance"]


def test_policy_tiers_stay_ahead_of_bm25_for_facts_and_styles(tmp_path) -> None:
    store = MemoryStore(tmp_path / "memory.sqlite3")
    if not store.fts5_trigram_available:
        pytest.skip("SQLite runtime does not provide FTS5 trigram")
    current = identity()
    store.upsert_fact(
        current,
        fact(
            "confirmed-once",
            "career_direction",
            "自动化",
            status=MemoryFactStatus.USER_CONFIRMED,
            confidence=0.1,
        ),
    )
    store.upsert_fact(
        current,
        fact(
            "inferred-many",
            "career_direction",
            "自动化 自动化 自动化",
            status=MemoryFactStatus.INFERRED,
            confidence=1.0,
        ),
    )
    assert [item.fact_id for item in store.retrieve_facts(current, "自动化")] == [
        "confirmed-once",
        "inferred-many",
    ]

    for example_id, origin, reply_text in (
        ("human-once", StyleExampleOrigin.HUMAN, "自动化"),
        (
            "edited-many",
            StyleExampleOrigin.USER_EDITED_AI,
            "自动化 自动化 自动化",
        ),
    ):
        store.upsert_style_example(
            current,
            StyleExample(
                example_id=example_id,
                persona_id="owner",
                incoming_context="讨论职业方向",
                reply_text=reply_text,
                scenario_id="job_search",
                relationship_mode="recruiter",
                origin=origin,
                created_at=NOW,
                updated_at=NOW,
            ),
        )
    assert [
        item.example_id
        for item in store.retrieve_style_examples(
            current,
            "自动化",
            persona_id="owner",
            scenario_id="job_search",
            relationship_mode="recruiter",
        )
    ] == ["human-once", "edited-many"]


def test_fts_triggers_refresh_updates_and_deletes(tmp_path) -> None:
    store = MemoryStore(tmp_path / "memory.sqlite3")
    if not store.fts5_trigram_available:
        pytest.skip("SQLite runtime does not provide FTS5 trigram")
    current = identity()
    store.upsert_fact(
        current,
        fact(
            "changing-fact",
            "career_direction",
            "自动化控制",
            status=MemoryFactStatus.USER_CONFIRMED,
        ),
    )
    assert store.retrieve_facts(current, "自动化", as_of=NOW)

    store.upsert_fact(
        current,
        fact(
            "changing-fact",
            "career_direction",
            "量化研究方向",
            status=MemoryFactStatus.USER_CONFIRMED,
        ),
    )
    assert store.retrieve_facts(current, "自动化", as_of=NOW) == []
    assert store.retrieve_facts(current, "量化研究", as_of=NOW)[0].fact_id == (
        "changing-fact"
    )
    assert store.delete_fact(current, "changing-fact")
    assert store.retrieve_facts(current, "量化研究", as_of=NOW) == []


def test_existing_canonical_rows_are_backfilled_when_fts_is_added(tmp_path) -> None:
    path = tmp_path / "memory.sqlite3"
    current = identity()
    store = MemoryStore(path)
    if not store.fts5_trigram_available:
        pytest.skip("SQLite runtime does not provide FTS5 trigram")
    store.upsert_fact(
        current,
        fact(
            "backfill-fact",
            "career_direction",
            "自动化控制方向",
            status=MemoryFactStatus.USER_CONFIRMED,
        ),
    )
    store.upsert_episode(
        current,
        EpisodicMemory(
            episode_id="backfill-episode",
            title="智能驾驶项目",
            content="准备算法面试",
            scenario_id="job_search",
            importance=0.8,
            created_at=NOW,
            updated_at=NOW,
        ),
    )
    store.upsert_style_example(
        current,
        StyleExample(
            example_id="backfill-style",
            persona_id="owner",
            incoming_context="沟通面试安排",
            reply_text="我确认后回复您",
            scenario_id="job_search",
            relationship_mode="recruiter",
            origin=StyleExampleOrigin.HUMAN,
            created_at=NOW,
            updated_at=NOW,
        ),
    )

    with sqlite3.connect(path) as connection:
        for trigger_name in memory_store_module._FTS_TRIGGER_NAMES:
            connection.execute(f"DROP TRIGGER IF EXISTS {trigger_name}")
        for table_name in (
            "memory_facts_fts",
            "episodic_memories_fts",
            "style_examples_fts",
        ):
            connection.execute(f"DROP TABLE {table_name}")

    reopened = MemoryStore(path)
    assert reopened.fts5_trigram_available
    assert reopened.retrieve_facts(current, "自动化", as_of=NOW)[0].fact_id == (
        "backfill-fact"
    )
    assert reopened.retrieve_episodes(current, "智能驾驶")[0].episode_id == (
        "backfill-episode"
    )
    assert reopened.retrieve_style_examples(
        current,
        "面试安排",
        persona_id="owner",
        relationship_mode="recruiter",
    )[0].example_id == "backfill-style"


def test_reopen_rebuilds_stale_episode_and_style_after_fallback_updates(
    tmp_path,
) -> None:
    path = tmp_path / "memory.sqlite3"
    current = identity()
    store = MemoryStore(path)
    if not store.fts5_trigram_available:
        pytest.skip("SQLite runtime does not provide FTS5 trigram")
    old_episode = EpisodicMemory(
        episode_id="changing-episode",
        title="自动化项目",
        content="准备控制算法面试",
        scenario_id="job_search",
        importance=0.8,
        created_at=NOW,
        updated_at=NOW,
    )
    old_style = StyleExample(
        example_id="changing-style",
        persona_id="owner",
        incoming_context="沟通自动化岗位",
        reply_text="我很感兴趣",
        scenario_id="job_search",
        relationship_mode="recruiter",
        origin=StyleExampleOrigin.HUMAN,
        created_at=NOW,
        updated_at=NOW,
    )
    store.upsert_episode(current, old_episode)
    store.upsert_style_example(current, old_style)
    with store._connection() as connection:
        store._disable_search_triggers(connection)
    store._fts5_trigram_available = False

    store.upsert_episode(
        current,
        EpisodicMemory(
            episode_id="changing-episode",
            title="量化研究项目",
            content="准备因子回测面试",
            scenario_id="job_search",
            importance=0.8,
            created_at=NOW,
            updated_at="2026-07-11T09:00:00+00:00",
        ),
    )
    store.upsert_style_example(
        current,
        StyleExample(
            example_id="changing-style",
            persona_id="owner",
            incoming_context="沟通量化研究岗位",
            reply_text="这个方向很适合我",
            scenario_id="job_search",
            relationship_mode="recruiter",
            origin=StyleExampleOrigin.HUMAN,
            created_at=NOW,
            updated_at="2026-07-11T09:00:00+00:00",
        ),
    )

    reopened = MemoryStore(path)
    assert reopened.retrieve_episodes(current, "自动化") == []
    assert reopened.retrieve_episodes(current, "量化研究")[0].episode_id == (
        "changing-episode"
    )
    assert reopened.retrieve_style_examples(
        current,
        "自动化",
        persona_id="owner",
        relationship_mode="recruiter",
    ) == []
    assert reopened.retrieve_style_examples(
        current,
        "量化研究",
        persona_id="owner",
        relationship_mode="recruiter",
    )[0].example_id == "changing-style"


def test_unavailable_trigram_tokenizer_keeps_store_and_like_search_working(
    tmp_path, monkeypatch
) -> None:
    monkeypatch.setattr(
        memory_store_module,
        "_FTS_TABLE_STATEMENTS",
        (
            """
            CREATE VIRTUAL TABLE unavailable_fts USING fts5(
                content, tokenize='missing_trigram_tokenizer'
            )
            """,
        ),
    )
    store = MemoryStore(tmp_path / "memory.sqlite3")
    assert not store.fts5_trigram_available
    current = identity()
    store.upsert_fact(
        current,
        fact(
            "fallback-fact",
            "career_direction",
            "自动化控制方向",
            status=MemoryFactStatus.USER_CONFIRMED,
        ),
    )
    assert store.retrieve_facts(current, "自动化", as_of=NOW)[0].fact_id == (
        "fallback-fact"
    )


def test_runtime_fts_failure_retries_like_and_disables_broken_triggers(tmp_path) -> None:
    path = tmp_path / "memory.sqlite3"
    store = MemoryStore(path)
    if not store.fts5_trigram_available:
        pytest.skip("SQLite runtime does not provide FTS5 trigram")
    current = identity()
    store.upsert_fact(
        current,
        fact(
            "runtime-fallback",
            "career_direction",
            "自动化控制方向",
            status=MemoryFactStatus.USER_CONFIRMED,
        ),
    )
    with sqlite3.connect(path) as connection:
        connection.execute("DROP TABLE memory_facts_fts")

    assert store.retrieve_facts(current, "自动化", as_of=NOW)[0].fact_id == (
        "runtime-fallback"
    )
    assert not store.fts5_trigram_available
    store.upsert_fact(
        current,
        fact(
            "write-after-fallback",
            "career_direction",
            "智能驾驶方向",
            status=MemoryFactStatus.USER_CONFIRMED,
        ),
    )
