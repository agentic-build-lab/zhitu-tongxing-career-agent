from __future__ import annotations

from .config import ApiKeyStore, ModelSettings
from .deepseek_provider import DeepSeekReplyProvider
from .zhipu_provider import ReplyProvider, ZhipuReplyProvider


DEFAULT_PROVIDER_MODELS = {
    "deepseek": "deepseek-v4-flash",
    "zhipu": "glm-4.7-flash",
}


def create_reply_provider(
    settings: ModelSettings,
    api_key_store: ApiKeyStore,
) -> ReplyProvider:
    settings.validate()
    api_key = api_key_store.get(settings.provider)
    if settings.provider == "deepseek":
        return DeepSeekReplyProvider(settings=settings, api_key=api_key)
    return ZhipuReplyProvider(settings=settings, api_key=api_key)
