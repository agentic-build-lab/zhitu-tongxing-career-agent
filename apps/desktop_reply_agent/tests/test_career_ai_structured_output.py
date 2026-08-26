from __future__ import annotations

from typing import Any

import httpx

from desktop_reply_agent.career_ai import CareerAiService
from desktop_reply_agent.config import AppConfig


class FakeConfigRepository:
    def load(self) -> AppConfig:
        config = AppConfig()
        config.model.provider = "deepseek"
        config.model.model = "deepseek-v4-flash"
        config.model.max_tokens = 1024
        config.model.thinking_enabled = True
        return config


class FakeApiKeyStore:
    def get(self, provider: str) -> str:
        return "fake-key"


class FakeResponse:
    status_code = 200

    def __init__(self, content: str) -> None:
        self.content = content

    def json(self) -> dict[str, Any]:
        return {
            "choices": [
                {
                    "message": {
                        "content": self.content,
                    }
                }
            ]
        }


class TruncatedThenValidClient:
    def __init__(self) -> None:
        self.payloads: list[dict[str, Any]] = []

    def post(self, _url: str, *, json: dict[str, Any]) -> FakeResponse:
        self.payloads.append(json.copy())
        if len(self.payloads) == 1:
            return FakeResponse('{"answer":"unfinished')
        return FakeResponse('{"answer":"complete"}')


class TimeoutThenValidClient(TruncatedThenValidClient):
    def post(self, _url: str, *, json: dict[str, Any]) -> FakeResponse:
        self.payloads.append(json.copy())
        if len(self.payloads) == 1:
            raise httpx.ReadTimeout("synthetic timeout")
        return FakeResponse('{"answer":"complete after retry"}')


def test_structured_reasoning_retries_truncated_json_with_larger_text_budget() -> None:
    client = TruncatedThenValidClient()
    service = CareerAiService(
        FakeConfigRepository(),
        FakeApiKeyStore(),
        deepseek_client=client,
    )

    result = service.generate_structured("return json", {"question": "deep"})

    assert result == {"answer": "complete"}
    assert len(client.payloads) == 2
    assert client.payloads[0]["max_tokens"] == 4096
    assert client.payloads[0]["thinking"] == {"type": "enabled"}
    assert client.payloads[1]["max_tokens"] == 8192
    assert client.payloads[1]["thinking"] == {"type": "disabled"}


def test_structured_reasoning_retries_one_transient_read_timeout() -> None:
    client = TimeoutThenValidClient()
    service = CareerAiService(
        FakeConfigRepository(),
        FakeApiKeyStore(),
        deepseek_client=client,
    )

    result = service.generate_structured("return json", {"question": "deep"})

    assert result == {"answer": "complete after retry"}
    assert len(client.payloads) == 2
    assert client.payloads[1]["max_tokens"] == 8192
    assert client.payloads[1]["thinking"] == {"type": "disabled"}
