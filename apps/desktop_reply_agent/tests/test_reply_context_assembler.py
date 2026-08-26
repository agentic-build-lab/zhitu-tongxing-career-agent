from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from desktop_reply_agent.models import ChatMessage, MessageDirection
from desktop_reply_agent.reply_context import ReplyGenerationRequest
from desktop_reply_agent.reply_context_assembler import ReplyContextAssembler


@dataclass(frozen=True)
class FakeIdentity:
    channel_type: str = "desktop_visual"
    channel_account_id: str = "account-a"
    conversation_id: str = "conversation-1"
    participant_id: str = "participant-1"


def _message(direction: MessageDirection, text: str) -> ChatMessage:
    return ChatMessage(
        direction=direction,
        text=text,
        left=0,
        top=0,
        right=100,
        bottom=20,
    )


class FakeMemoryReader:
    def __init__(self) -> None:
        self.calls: list[tuple[str, FakeIdentity, str, dict[str, Any]]] = []

    def retrieve_facts(
        self,
        identity: FakeIdentity,
        query: str = "",
        **kwargs: Any,
    ) -> list[dict[str, Any]]:
        self.calls.append(("facts", identity, query, kwargs))
        return [
            {
                "fact_key": "期望城市",
                "fact_value": "上海",
                "status": "user_confirmed",
            },
            {
                "fact_key": "猜测薪资",
                "fact_value": "50k",
                "status": "inferred",
            },
        ]

    def retrieve_episodes(
        self,
        identity: FakeIdentity,
        query: str = "",
        **kwargs: Any,
    ) -> list[dict[str, Any]]:
        self.calls.append(("episodes", identity, query, kwargs))
        return [
            {
                "title": "面试邀约",
                "content": "对方提出周五下午面试",
                "occurred_at": "2026-07-10",
            }
        ]

    def latest_summary(
        self,
        identity: FakeIdentity,
        **kwargs: Any,
    ) -> dict[str, Any]:
        self.calls.append(("summary", identity, "", kwargs))
        return {
            "summary_text": "双方正在确定面试时间",
            "open_items": ["确认具体时段"],
        }

    def retrieve_style_examples(
        self,
        identity: FakeIdentity,
        query: str = "",
        **kwargs: Any,
    ) -> list[dict[str, Any]]:
        self.calls.append(("style", identity, query, kwargs))
        return [
            {
                "incoming_context": "周五下午方便吗",
                "reply_text": "可以呀，具体几点呢",
                "origin": "human",
            }
        ]


def test_build_passes_identity_and_current_incoming_to_every_retrieval() -> None:
    reader = FakeMemoryReader()
    identity = FakeIdentity()
    assembler = ReplyContextAssembler(reader)

    request = assembler.build(
        [
            _message(MessageDirection.OTHER, "之前的问题"),
            _message(MessageDirection.SELF, "之前的回复"),
            _message(MessageDirection.OTHER, "周五下午方便吗"),
        ],
        60,
        identity,
        persona_id="my_persona",
        scenario_id="job_seeking",
        relationship_mode="recruiter",
    )

    assert request.identity is identity
    assert request.maximum_characters == 60
    assert request.persona_id == "my_persona"
    assert isinstance(request, ReplyGenerationRequest)
    for name, called_identity, query, kwargs in reader.calls:
        assert called_identity is identity
        if name != "summary":
            assert query == "周五下午方便吗"
        assert kwargs["scenario_id"] == "job_seeking"
    style_call = next(call for call in reader.calls if call[0] == "style")
    assert style_call[3]["persona_id"] == "my_persona"
    assert style_call[3]["relationship_mode"] == "recruiter"


def test_ai_generated_style_examples_are_not_used_as_persona_evidence() -> None:
    class MixedStyleReader(FakeMemoryReader):
        def retrieve_style_examples(self, identity, query="", **kwargs):
            return [
                {
                    "incoming_context": "人工上下文",
                    "reply_text": "人工修改后的回复",
                    "origin": "user_edited_ai",
                },
                {
                    "incoming_context": "模型上下文",
                    "reply_text": "未经确认的模型回复",
                    "origin": "ai_generated",
                },
            ]

    request = ReplyContextAssembler(MixedStyleReader()).build(
        [_message(MessageDirection.OTHER, "帮我回复")],
        50,
        FakeIdentity(),
        persona_id="my_persona",
        token_budget=500,
    )

    assert len(request.style_examples) == 1
    assert "人工修改后的回复" in request.style_examples[0]
    assert all("未经确认" not in item for item in request.style_examples)


def test_unknown_or_missing_style_origin_is_not_persona_evidence() -> None:
    class UnverifiedStyleReader(FakeMemoryReader):
        def retrieve_style_examples(self, identity, query="", **kwargs):
            return [
                {
                    "incoming_context": "来源不明",
                    "reply_text": "这条不能用于人物复刻",
                    "origin": "unknown",
                },
                {
                    "incoming_context": "缺少来源",
                    "reply_text": "这条也不能使用",
                },
            ]

    request = ReplyContextAssembler(UnverifiedStyleReader()).build(
        [_message(MessageDirection.OTHER, "帮我回复")],
        50,
        FakeIdentity(),
        persona_id="my_persona",
        token_budget=500,
    )

    assert request.style_examples == ()


def test_untrusted_query_hits_do_not_suppress_trusted_fallback_memory() -> None:
    class TrustAwareFallbackReader(FakeMemoryReader):
        def retrieve_facts(self, identity, query="", **kwargs):
            if query:
                return [
                    {
                        "fact_key": "模型猜测",
                        "fact_value": "不能使用",
                        "status": "inferred",
                    }
                ]
            return [
                {
                    "fact_key": "用户确认城市",
                    "fact_value": "上海",
                    "status": "user_confirmed",
                }
            ]

        def retrieve_style_examples(self, identity, query="", **kwargs):
            if query:
                return [
                    {
                        "incoming_context": "模型样本",
                        "reply_text": "不能模仿",
                        "origin": "ai_generated",
                    }
                ]
            return [
                {
                    "incoming_context": "本人样本",
                    "reply_text": "可以呀",
                    "origin": "human",
                }
            ]

    request = ReplyContextAssembler(TrustAwareFallbackReader()).build(
        [_message(MessageDirection.OTHER, "一个只命中低信任记录的问题")],
        50,
        FakeIdentity(),
        persona_id="my_persona",
        token_budget=500,
    )

    assert request.facts == ("用户确认城市：上海",)
    assert len(request.style_examples) == 1
    assert "可以呀" in request.style_examples[0]
    assert "不能使用" not in "".join(request.facts)
    assert "不能模仿" not in "".join(request.style_examples)


def test_only_confirmed_facts_are_included() -> None:
    request = ReplyContextAssembler(FakeMemoryReader()).build(
        [_message(MessageDirection.OTHER, "在哪工作比较合适")],
        50,
        FakeIdentity(),
        token_budget=500,
    )

    assert request.facts == ("期望城市：上海",)
    assert all("50k" not in fact for fact in request.facts)


def test_budget_is_bounded_and_drops_lower_priority_memory_first() -> None:
    assembler = ReplyContextAssembler(FakeMemoryReader())
    request = assembler.build(
        [
            _message(MessageDirection.SELF, "好的"),
            _message(
                MessageDirection.OTHER,
                "这是一条很长的当前消息，应该优先保留下来以便正确回答问题。",
            ),
        ],
        50,
        FakeIdentity(),
        persona_summary="回复非常自然，不使用客套话",
        scenario_id="job_seeking",
        scenario_rules=("不要替用户承诺薪资",),
        token_budget=45,
    )

    assert 0 < request.used_tokens <= request.token_budget == 45
    assert request.conversation
    assert request.conversation[-1].direction is MessageDirection.OTHER
    assert request.facts == ()
    assert request.conversation_summary == ""
    assert request.episodic_memories == ()
    assert request.style_examples == ()


def test_recruitment_safety_rules_survive_before_long_chat_context() -> None:
    long_history = [
        _message(MessageDirection.OTHER, "很长的历史消息" * 30),
        _message(MessageDirection.SELF, "很长的历史回复" * 30),
        _message(MessageDirection.OTHER, "请确认薪资和入职时间"),
    ]
    request = ReplyContextAssembler(FakeMemoryReader()).build(
        long_history,
        80,
        FakeIdentity(),
        scenario_id="recruitment_job_seeker",
        scenario_rules=(
            "招聘场景只生成草稿：禁止真实外发，也禁止代用户作出承诺。",
            "不得承诺薪资和入职时间。",
            "低优先级的很长研究背景" * 80,
        ),
        token_budget=180,
    )

    assert request.used_tokens <= request.token_budget
    assert request.scenario_rules[:2] == (
        "招聘场景只生成草稿：禁止真实外发，也禁止代用户作出承诺。",
        "不得承诺薪资和入职时间。",
    )
    assert request.facts == ("期望城市：上海",)
    assert request.conversation
    assert request.conversation[-1].text.endswith("请确认薪资和入职时间")
    assert all("低优先级" not in rule for rule in request.scenario_rules)


def test_recent_dialogue_is_capped_and_remains_chronological() -> None:
    conversation = [
        _message(
            MessageDirection.OTHER if index % 2 == 0 else MessageDirection.SELF,
            f"message-{index}",
        )
        for index in range(10)
    ]
    request = ReplyContextAssembler(
        None,
        max_recent_messages=3,
        default_token_budget=500,
    ).build(conversation, 40, FakeIdentity())

    assert [message.text for message in request.conversation] == [
        "message-7",
        "message-8",
        "message-9",
    ]
    assert list(request) == list(request.conversation)


def test_no_memory_reader_falls_back_to_conversation_and_scenario_inputs() -> None:
    identity = FakeIdentity()
    request = ReplyContextAssembler(None, default_token_budget=500).build(
        [_message(MessageDirection.OTHER, "你好")],
        35,
        identity,
        persona_summary="简短直接",
        relationship_mode="friend",
        scenario_id="casual_chat",
        scenario_rules="不用敬语",
    )

    assert request.identity is identity
    assert request.persona_summary == "简短直接"
    assert request.relationship_mode == "friend"
    assert request.scenario_id == "casual_chat"
    assert request.scenario_rules == ("不用敬语",)
    assert request.facts == ()
    assert request.episodic_memories == ()
    assert request.conversation_summary == ""
    assert request.style_examples == ()
