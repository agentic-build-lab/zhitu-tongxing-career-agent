from __future__ import annotations

import json
from typing import Any

import httpx

from .config import ModelSettings
from .models import ChatMessage, ReplyBundle
from .reply_context import ReplyGenerationRequest
from .reply_policy import reply_bundle_from_payload
from .zhipu_provider import ReplyProviderError, ZhipuReplyProvider


DEEPSEEK_CHAT_COMPLETIONS_URL = "https://api.deepseek.com/chat/completions"


class DeepSeekReplyProvider(ZhipuReplyProvider):
    """DeepSeek transport using the reply prompt/context shared with the GLM provider."""

    def __init__(
        self,
        settings: ModelSettings,
        api_key: str,
        client: httpx.Client | Any | None = None,
    ) -> None:
        normalized_key = api_key.strip()
        if not normalized_key and client is None:
            raise ReplyProviderError("尚未配置 DeepSeek API Key")
        self.settings = settings
        self._owns_client = client is None
        self._headers = {
            "Authorization": f"Bearer {normalized_key}",
            "Content-Type": "application/json",
        }
        self.client = client or httpx.Client(
            timeout=httpx.Timeout(timeout=30.0, connect=5.0),
            headers=self._headers,
        )

    @staticmethod
    def _api_error(response: httpx.Response) -> ReplyProviderError:
        status_code = response.status_code
        if status_code in {401, 403}:
            message = "DeepSeek API Key 无效、已过期或无权限"
        elif status_code == 402:
            message = "DeepSeek API 余额不足"
        elif status_code == 429:
            message = "DeepSeek API 请求过于频繁，请稍后重试"
        else:
            message = f"DeepSeek API 请求失败，HTTP 状态码：{status_code}"
        return ReplyProviderError(message)

    def generate(
        self,
        request: ReplyGenerationRequest | list[ChatMessage],
        maximum_characters: int | None = None,
    ) -> ReplyBundle:
        if isinstance(request, ReplyGenerationRequest):
            maximum_characters = request.maximum_characters
        elif maximum_characters is None:
            raise ValueError("旧版回复请求必须提供 maximum_characters")

        payload = {
            "model": self.settings.model,
            "messages": self._messages(request),
            "thinking": {
                "type": "enabled" if self.settings.thinking_enabled else "disabled"
            },
            "response_format": {"type": "json_object"},
            "temperature": self.settings.temperature,
            "max_tokens": self.settings.max_tokens,
            "stream": False,
        }
        response_payload: dict[str, Any] = {}
        for attempt in range(2):
            try:
                response = self.client.post(
                    DEEPSEEK_CHAT_COMPLETIONS_URL,
                    json=payload,
                    headers=self._headers,
                )
                if response.status_code >= 400:
                    raise self._api_error(response)
                response_payload = response.json()
            except ValueError:
                raise
            except ReplyProviderError:
                raise
            except (httpx.TimeoutException, httpx.NetworkError) as exc:
                raise ReplyProviderError("DeepSeek API 网络连接失败或请求超时") from exc
            except (httpx.HTTPError, OSError) as exc:
                raise ReplyProviderError(f"DeepSeek 回复生成失败：{exc}") from exc

            choices = response_payload.get("choices", [])
            first_choice = choices[0] if isinstance(choices, list) and choices else {}
            message_payload = (
                first_choice.get("message", {})
                if isinstance(first_choice, dict)
                else {}
            )
            content = message_payload.get("content")
            if isinstance(content, str) and content.strip():
                break
            if attempt == 0:
                # Complex interview answers can exhaust an internal reasoning budget
                # even when the public content is empty. This bounded retry generates
                # text only and never repeats a browser action.
                payload["max_tokens"] = min(
                    8192,
                    max(2048, int(payload["max_tokens"]) * 2),
                )

        try:
            content = response_payload["choices"][0]["message"]["content"]
            if not isinstance(content, str) or not content.strip():
                choice = response_payload["choices"][0]
                reasoning = choice.get("message", {}).get("reasoning_content", "")
                raise ValueError(
                    "模型返回内容为空"
                    f"（finish_reason={choice.get('finish_reason', 'unknown')}，"
                    f"reasoning_characters={len(reasoning) if isinstance(reasoning, str) else 0}）"
                )
            reply_payload = json.loads(content)
            if not isinstance(reply_payload, dict):
                raise ValueError("模型返回的 JSON 根对象格式错误")
            assert maximum_characters is not None
            return reply_bundle_from_payload(reply_payload, maximum_characters)
        except (KeyError, IndexError, TypeError, json.JSONDecodeError, ValueError) as exc:
            raise ReplyProviderError(f"DeepSeek 返回格式无效：{exc}") from exc

    def close(self) -> None:
        if self._owns_client:
            self.client.close()
