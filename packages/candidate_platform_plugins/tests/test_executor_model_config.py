from candidate_platform_plugins import select_executor_model


def test_auto_prefers_explicit_local_ollama_host() -> None:
    selection = select_executor_model(
        {
            "CANDIDATE_EXECUTOR_MODEL_PROVIDER": "auto",
            "CANDIDATE_EXECUTOR_MODEL": "qwen3-vl:8b",
            "OLLAMA_HOST": "http://127.0.0.1:11434",
            "DEEPSEEK_API_KEY": "remote-secret",
        }
    )

    assert selection.ready is True
    assert selection.provider == "ollama"
    assert selection.api_key_name == ""


def test_auto_uses_deepseek_without_openai_key() -> None:
    selection = select_executor_model(
        {
            "CANDIDATE_EXECUTOR_MODEL_PROVIDER": "auto",
            "DEEPSEEK_API_KEY": "deepseek-secret",
        }
    )

    assert selection.ready is True
    assert selection.provider == "deepseek"
    assert selection.model == "deepseek-chat"
    assert selection.base_url == "https://api.deepseek.com/v1"


def test_explicit_zhipu_uses_openai_compatible_endpoint() -> None:
    selection = select_executor_model(
        {
            "CANDIDATE_EXECUTOR_MODEL_PROVIDER": "zhipu",
            "CANDIDATE_EXECUTOR_MODEL": "glm-4.5",
            "ZAI_API_KEY": "zhipu-secret",
        }
    )

    assert selection.ready is True
    assert selection.provider == "zhipu"
    assert selection.api_key_name == "ZAI_API_KEY"
    assert selection.base_url == "https://open.bigmodel.cn/api/paas/v4/"


def test_auto_reports_actionable_error_when_no_model_is_available() -> None:
    selection = select_executor_model({})

    assert selection.ready is False
    assert selection.provider == ""
    assert "未找到可用执行器模型" in selection.reason
