from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import pytest

from desktop_reply_agent.config import ModelSettings
from desktop_reply_agent.memory_models import ConversationIdentity
from desktop_reply_agent.models import ChatMessage, MessageDirection, ReplyRisk
from desktop_reply_agent.reply_context import ReplyGenerationRequest
from desktop_reply_agent.zhipu_provider import ReplyProviderError, ZhipuReplyProvider


def _message(direction: MessageDirection, text: str) -> ChatMessage:
    return ChatMessage(
        direction=direction,
        text=text,
        left=0,
        top=0,
        right=100,
        bottom=20,
    )


class FakeCompletions:
    def __init__(self, response: Any = None, error: Exception | None = None) -> None:
        self.response = response
        self.error = error
        self.calls: list[dict[str, Any]] = []

    def create(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        if self.error is not None:
            raise self.error
        return self.response


def _client(completions: FakeCompletions) -> Any:
    return SimpleNamespace(chat=SimpleNamespace(completions=completions))


def _response(payload: dict[str, object]) -> Any:
    return SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(payload)))]
    )


def _valid_payload() -> dict[str, object]:
    return {
        "candidates": [
            {"text": "可以，明天见", "tone": "自然"},
            {"text": "好呀，明天见", "tone": "轻松"},
            {"text": "没问题，明天见", "tone": "简短"},
        ],
        "best_index": 1,
    }


def _rich_request(
    conversation: list[ChatMessage],
    **overrides: object,
) -> ReplyGenerationRequest:
    values: dict[str, object] = {
        "conversation": tuple(conversation),
        "maximum_characters": 40,
        "identity": ConversationIdentity("desktop_visual", "account", "chat", "person"),
        "persona_id": "my_persona",
        "persona_summary": "简短直接",
        "relationship_mode": "recruiter",
        "scenario_id": "job_seeker",
        "scenario_rules": ("只使用确认事实",),
        "facts": (),
        "episodic_memories": (),
        "conversation_summary": "",
        "style_examples": (),
        "token_budget": 2000,
        "used_tokens": 100,
    }
    values.update(overrides)
    return ReplyGenerationRequest(**values)  # type: ignore[arg-type]


def test_generate_calls_glm_with_json_mode_and_recent_context_only() -> None:
    completions = FakeCompletions(response=_response(_valid_payload()))
    settings = ModelSettings(
        model="glm-4.7-flash",
        temperature=0.42,
        max_tokens=333,
        context_turns=1,
        thinking_enabled=False,
        style_prompt="",
    )
    provider = ZhipuReplyProvider(settings, api_key="not-used", client=_client(completions))
    conversation = [
        _message(MessageDirection.OTHER, "old question"),
        _message(MessageDirection.SELF, "old answer"),
        _message(MessageDirection.SYSTEM, "12:30"),
        _message(MessageDirection.SELF, "current answer"),
        _message(MessageDirection.OTHER, "current question"),
    ]

    bundle = provider.generate(conversation, maximum_characters=40)

    assert bundle.selected_text == "好呀，明天见"
    assert bundle.risk is ReplyRisk.LOW
    assert len(completions.calls) == 1
    call = completions.calls[0]
    assert call["model"] == "glm-4.7-flash"
    assert call["thinking"] == {"type": "disabled"}
    assert call["response_format"] == {"type": "json_object"}
    assert call["temperature"] == 0.42
    assert call["max_tokens"] == 333
    assert "先准确回应对方最新消息" in call["messages"][0]["content"]
    assert [(item["role"], item["content"]) for item in call["messages"][1:]] == [
        ("assistant", "current answer"),
        ("user", "current question"),
    ]


def test_generate_redacts_sensitive_context_before_api_call() -> None:
    completions = FakeCompletions(response=_response(_valid_payload()))
    provider = ZhipuReplyProvider(
        ModelSettings(style_prompt=""),
        api_key="not-used",
        client=_client(completions),
    )

    provider.generate(
        [_message(MessageDirection.OTHER, "验证码：839201，电话 13812345678")],
        maximum_characters=40,
    )

    sent_context = completions.calls[0]["messages"][-1]["content"]
    assert "839201" not in sent_context
    assert "13812345678" not in sent_context
    assert "已隐藏" in sent_context


def test_group_sender_name_is_included_in_model_context() -> None:
    completions = FakeCompletions(response=_response(_valid_payload()))
    provider = ZhipuReplyProvider(
        ModelSettings(style_prompt=""),
        api_key="not-used",
        client=_client(completions),
    )
    incoming = ChatMessage(
        MessageDirection.OTHER,
        "明天记得确认一下",
        0,
        0,
        100,
        20,
        sender_name="磊",
    )

    provider.generate([incoming], maximum_characters=40)

    assert completions.calls[0]["messages"][-1]["content"].startswith(
        "[群成员：磊]"
    )


def test_rich_request_is_not_truncated_again_by_legacy_context_turns() -> None:
    completions = FakeCompletions(response=_response(_valid_payload()))
    provider = ZhipuReplyProvider(
        ModelSettings(context_turns=1, style_prompt=""),
        api_key="not-used",
        client=_client(completions),
    )
    conversation = [
        _message(MessageDirection.OTHER, "第一问"),
        _message(MessageDirection.SELF, "第一答"),
        _message(MessageDirection.OTHER, "第二问"),
        _message(MessageDirection.SELF, "第二答"),
        _message(MessageDirection.OTHER, "第三问"),
    ]

    provider.generate(_rich_request(conversation))

    dialogue = [
        item["content"]
        for item in completions.calls[0]["messages"]
        if item["role"] in {"user", "assistant"}
    ]
    assert dialogue == ["第一问", "第一答", "第二问", "第二答", "第三问"]


def test_rich_request_redacts_every_memory_layer_before_api_call() -> None:
    completions = FakeCompletions(response=_response(_valid_payload()))
    provider = ZhipuReplyProvider(
        ModelSettings(style_prompt=""),
        api_key="not-used",
        client=_client(completions),
    )
    secret = "13812345678"
    request = _rich_request(
        [_message(MessageDirection.OTHER, "请确认一下")],
        persona_summary=f"常用电话 {secret}",
        facts=(f"联系电话：{secret}",),
        episodic_memories=(f"上次留了 {secret}",),
        conversation_summary=f"历史号码 {secret}",
        style_examples=(f"对方问号码，我回复 {secret}",),
    )

    provider.generate(request)

    outbound = json.dumps(completions.calls[0]["messages"], ensure_ascii=False)
    assert secret not in outbound
    assert "已隐藏" in outbound


def test_generate_requires_latest_usable_message_to_be_from_other_party() -> None:
    completions = FakeCompletions(response=_response(_valid_payload()))
    provider = ZhipuReplyProvider(
        ModelSettings(style_prompt=""),
        api_key="not-used",
        client=_client(completions),
    )

    with pytest.raises(ValueError):
        provider.generate(
            [_message(MessageDirection.OTHER, "hello"), _message(MessageDirection.SELF, "hi")],
            maximum_characters=40,
        )

    assert completions.calls == []


@pytest.mark.parametrize(
    ("exception_name", "expected_fragment"),
    [
        ("APIAuthenticationError", "API Key"),
        ("APIReachLimitError", "API"),
        ("APITimeoutError", "API"),
        ("APIConnectionError", "API"),
    ],
)
def test_generate_wraps_sdk_errors(
    exception_name: str,
    expected_fragment: str,
) -> None:
    exception_type = type(exception_name, (Exception,), {})
    completions = FakeCompletions(error=exception_type("sdk detail"))
    provider = ZhipuReplyProvider(
        ModelSettings(style_prompt=""),
        api_key="not-used",
        client=_client(completions),
    )

    with pytest.raises(ReplyProviderError, match=expected_fragment):
        provider.generate(
            [_message(MessageDirection.OTHER, "hello")],
            maximum_characters=40,
        )


def test_generate_wraps_api_status_error_with_status_code() -> None:
    api_status_error = type("APIStatusError", (Exception,), {"status_code": 503})(
        "unavailable"
    )
    provider = ZhipuReplyProvider(
        ModelSettings(style_prompt=""),
        api_key="not-used",
        client=_client(FakeCompletions(error=api_status_error)),
    )

    with pytest.raises(ReplyProviderError, match="503"):
        provider.generate(
            [_message(MessageDirection.OTHER, "hello")],
            maximum_characters=40,
        )


def test_generate_wraps_invalid_model_json() -> None:
    response = SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content="not json"))]
    )
    provider = ZhipuReplyProvider(
        ModelSettings(style_prompt=""),
        api_key="not-used",
        client=_client(FakeCompletions(response=response)),
    )

    with pytest.raises(ReplyProviderError):
        provider.generate(
            [_message(MessageDirection.OTHER, "hello")],
            maximum_characters=40,
        )
