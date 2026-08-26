from __future__ import annotations

import json

import httpx
import pytest

from desktop_reply_agent.config import ModelSettings
from desktop_reply_agent.deepseek_provider import DeepSeekReplyProvider
from desktop_reply_agent.models import ChatMessage, MessageDirection, ReplyRisk
from desktop_reply_agent.zhipu_provider import ReplyProviderError


def _message(direction: MessageDirection, text: str) -> ChatMessage:
    return ChatMessage(direction, text, 0, 0, 100, 20)


def _valid_payload() -> dict[str, object]:
    return {
        "candidates": [
            {"text": "可以，明天下午三点见", "tone": "自然"},
            {"text": "好呀，三点没问题", "tone": "轻松"},
            {"text": "没问题，到时见", "tone": "简短"},
        ],
        "best_index": 1,
    }


def test_generate_uses_deepseek_json_api_and_shared_privacy_rules() -> None:
    captured: dict[str, object] = {}

    def handle(request: httpx.Request) -> httpx.Response:
        captured["authorization"] = request.headers["Authorization"]
        captured["payload"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "choices": [
                    {"message": {"content": json.dumps(_valid_payload(), ensure_ascii=False)}}
                ]
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handle))
    settings = ModelSettings(
        provider="deepseek",
        model="deepseek-v4-flash",
        temperature=0.35,
        max_tokens=500,
        thinking_enabled=False,
        style_prompt="",
    )
    provider = DeepSeekReplyProvider(settings, "secret-token", client=client)

    bundle = provider.generate(
        [_message(MessageDirection.OTHER, "验证码 839201，明天下午三点方便吗？")],
        maximum_characters=50,
    )

    assert bundle.selected_text == "好呀，三点没问题"
    assert bundle.risk is ReplyRisk.LOW
    assert captured["authorization"] == "Bearer secret-token"
    payload = captured["payload"]
    assert isinstance(payload, dict)
    assert payload["model"] == "deepseek-v4-flash"
    assert payload["thinking"] == {"type": "disabled"}
    assert payload["response_format"] == {"type": "json_object"}
    assert "839201" not in json.dumps(payload, ensure_ascii=False)


@pytest.mark.parametrize(
    ("status_code", "expected"),
    [(401, "API Key"), (402, "余额"), (429, "频繁"), (503, "503")],
)
def test_generate_maps_http_errors(status_code: int, expected: str) -> None:
    client = httpx.Client(
        transport=httpx.MockTransport(
            lambda _request: httpx.Response(status_code, json={"error": "hidden"})
        )
    )
    provider = DeepSeekReplyProvider(ModelSettings(), "token", client=client)

    with pytest.raises(ReplyProviderError, match=expected):
        provider.generate(
            [_message(MessageDirection.OTHER, "你好")], maximum_characters=20
        )


def test_generate_rejects_invalid_model_json() -> None:
    client = httpx.Client(
        transport=httpx.MockTransport(
            lambda _request: httpx.Response(
                200, json={"choices": [{"message": {"content": "not json"}}]}
            )
        )
    )
    provider = DeepSeekReplyProvider(ModelSettings(), "token", client=client)

    with pytest.raises(ReplyProviderError, match="返回格式无效"):
        provider.generate(
            [_message(MessageDirection.OTHER, "你好")], maximum_characters=20
        )


def test_generate_retries_once_when_model_returns_empty_content() -> None:
    requests: list[dict[str, object]] = []

    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(json.loads(request.content))
        if len(requests) == 1:
            return httpx.Response(
                200,
                json={"choices": [{"message": {"content": ""}}]},
            )
        return httpx.Response(
            200,
            json={
                "choices": [
                    {"message": {"content": json.dumps(_valid_payload(), ensure_ascii=False)}}
                ]
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handle))
    provider = DeepSeekReplyProvider(
        ModelSettings(max_tokens=500),
        "token",
        client=client,
    )

    bundle = provider.generate(
        [_message(MessageDirection.OTHER, "你好")],
        maximum_characters=50,
    )

    assert bundle.best_index == 1
    assert len(requests) == 2
    assert requests[0]["max_tokens"] == 500
    assert requests[1]["max_tokens"] == 2048
