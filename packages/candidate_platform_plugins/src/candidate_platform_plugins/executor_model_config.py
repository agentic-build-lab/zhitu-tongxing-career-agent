from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping


EXECUTOR_MODEL_ENVIRONMENT_NAMES = frozenset(
    {
        "CANDIDATE_EXECUTOR_MODEL_PROVIDER",
        "CANDIDATE_EXECUTOR_MODEL",
        "CANDIDATE_EXECUTOR_BASE_URL",
        "CANDIDATE_EXECUTOR_OPENAI_BASE_URL",
        "DEEPSEEK_API_KEY",
        "ZAI_API_KEY",
        "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY",
        "GOOGLE_API_KEY",
        "OLLAMA_HOST",
    }
)

PROVIDER_API_KEY_NAMES = {
    "deepseek": "DEEPSEEK_API_KEY",
    "zhipu": "ZAI_API_KEY",
    "openai": "OPENAI_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
    "google": "GOOGLE_API_KEY",
    "ollama": "",
}

PROVIDER_DEFAULT_MODELS = {
    "deepseek": "deepseek-chat",
}

PROVIDER_DEFAULT_BASE_URLS = {
    "deepseek": "https://api.deepseek.com/v1",
    "zhipu": "https://open.bigmodel.cn/api/paas/v4/",
}


@dataclass(frozen=True, slots=True)
class ExecutorModelSelection:
    requested_provider: str
    provider: str
    model: str
    api_key_name: str
    api_key: str
    base_url: str
    ready: bool
    reason: str


def _value(values: Mapping[str, str], name: str) -> str:
    return str(values.get(name, "")).strip()


def _auto_provider(values: Mapping[str, str], model: str) -> str:
    # An explicitly configured local host wins. This lets a project stay fully
    # local even when unrelated provider credentials exist in the process.
    if model and _value(values, "OLLAMA_HOST"):
        return "ollama"
    for provider in (
        "deepseek",
        "zhipu",
        "anthropic",
        "google",
        "openai",
    ):
        key_name = PROVIDER_API_KEY_NAMES[provider]
        if _value(values, key_name):
            return provider
    # A model name without any remote credential is treated as a local Ollama
    # model. Connectivity is checked only when the executor actually starts.
    if model:
        return "ollama"
    return ""


def select_executor_model(
    values: Mapping[str, str],
) -> ExecutorModelSelection:
    requested = (
        _value(values, "CANDIDATE_EXECUTOR_MODEL_PROVIDER").casefold()
        or "auto"
    )
    configured_model = _value(values, "CANDIDATE_EXECUTOR_MODEL")
    provider = (
        _auto_provider(values, configured_model)
        if requested == "auto"
        else requested
    )
    if not provider:
        return ExecutorModelSelection(
            requested_provider=requested,
            provider="",
            model=configured_model,
            api_key_name="",
            api_key="",
            base_url="",
            ready=False,
            reason=(
                "未找到可用执行器模型；请配置 DeepSeek、智谱、Ollama "
                "或其他受支持提供方"
            ),
        )
    if provider not in PROVIDER_API_KEY_NAMES:
        supported = "auto、deepseek、zhipu、ollama、anthropic、google、openai"
        return ExecutorModelSelection(
            requested_provider=requested,
            provider=provider,
            model=configured_model,
            api_key_name="",
            api_key="",
            base_url="",
            ready=False,
            reason=f"不支持的执行器模型提供方；可选：{supported}",
        )
    model = configured_model or PROVIDER_DEFAULT_MODELS.get(provider, "")
    api_key_name = PROVIDER_API_KEY_NAMES[provider]
    api_key = _value(values, api_key_name) if api_key_name else ""
    base_url = (
        _value(values, "CANDIDATE_EXECUTOR_BASE_URL")
        or (
            _value(values, "CANDIDATE_EXECUTOR_OPENAI_BASE_URL")
            if provider == "openai"
            else ""
        )
        or PROVIDER_DEFAULT_BASE_URLS.get(provider, "")
    )
    if not model:
        reason = f"{provider} 执行器尚未配置模型名"
    elif api_key_name and not api_key:
        reason = f"{provider} 执行器尚未配置 {api_key_name}"
    else:
        reason = "执行器模型配置已就绪"
    ready = bool(
        provider
        and model
        and (not api_key_name or api_key)
    )
    return ExecutorModelSelection(
        requested_provider=requested,
        provider=provider,
        model=model,
        api_key_name=api_key_name,
        api_key=api_key,
        base_url=base_url,
        ready=ready,
        reason=reason,
    )
