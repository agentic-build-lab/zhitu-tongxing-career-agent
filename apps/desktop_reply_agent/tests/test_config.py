from __future__ import annotations

import json

import pytest

from desktop_reply_agent.config import ApiKeyStore, ConfigRepository, ModelSettings


def test_load_ignores_unknown_fields_from_newer_or_older_config(tmp_path) -> None:
    config_path = tmp_path / "config.json"
    config_path.write_text(
        json.dumps(
            {
                "active_profile": "removed_profile",
                "future_top_level_option": {"ignored": True},
                "ocr": {
                    "engine": "tesseract",
                    "minimum_confidence": 0.73,
                    "retired_dango_endpoint": "http://127.0.0.1:6666/ocr/api",
                },
                "model": {
                    "model": "glm-4.7-flash",
                    "context_turns": 3,
                    "context_token_budget": 7000,
                    "memory_fact_limit": 15,
                    "future_reasoning_budget": 2048,
                },
                "profiles": {
                    "custom_chat": {
                        "name": "custom_chat",
                        "conversation_id": "custom_conversation",
                        "window_title_keywords": ["Chat", "  ", 123],
                        "chat_region": {
                            "x": 10,
                            "y": 20,
                            "width": 640,
                            "height": 480,
                            "future_coordinate_space": "physical_pixels",
                        },
                        "input_point": {"x": 500, "y": 700, "monitor": 1},
                        "scan_interval_seconds": 4,
                        "future_profile_option": "ignored",
                    }
                },
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    loaded = ConfigRepository(config_path).load()

    # The deleted active profile is repaired deterministically to the first profile.
    assert loaded.active_profile == "custom_chat"
    assert loaded.ocr.engine == "tesseract"
    assert loaded.ocr.minimum_confidence == 0.73
    assert loaded.model.context_turns == 3
    assert loaded.memory.context_token_budget == 7000
    assert loaded.memory.fact_limit == 15
    profile = loaded.current_profile()
    assert profile.name == "custom_chat"
    assert profile.channel_type == "desktop_visual"
    assert profile.channel_account_id == "default"
    assert profile.conversation_id == "custom_conversation"
    assert profile.participant_id == "custom_conversation"
    assert profile.window_title_keywords == ["Chat", "123"]
    assert (profile.chat_region.x, profile.chat_region.y) == (10, 20)
    assert (profile.chat_region.width, profile.chat_region.height) == (640, 480)
    assert (profile.input_point.x, profile.input_point.y) == (500, 700)
    assert profile.scan_interval_seconds == 4


def test_load_empty_profiles_falls_back_to_safe_default(tmp_path) -> None:
    config_path = tmp_path / "config.json"
    config_path.write_text(
        json.dumps({"active_profile": "missing", "profiles": {}}),
        encoding="utf-8",
    )

    loaded = ConfigRepository(config_path).load()

    assert loaded.active_profile == "wechat"
    assert loaded.current_profile().name == "wechat"
    assert loaded.current_profile().auto_send_low_risk is False
    assert loaded.model.provider == "deepseek"
    assert loaded.model.model == "deepseek-v4-flash"


def test_load_legacy_glm_model_infers_zhipu_provider(tmp_path) -> None:
    config_path = tmp_path / "config.json"
    config_path.write_text(
        json.dumps({"model": {"model": "glm-4.7-flash"}}), encoding="utf-8"
    )

    loaded = ConfigRepository(config_path).load()

    assert loaded.model.provider == "zhipu"


def test_api_key_store_reads_provider_specific_local_env(tmp_path, monkeypatch) -> None:
    env_path = tmp_path / ".env"
    env_path.write_text(
        "DEEPSEEK_API_KEY='deepseek-token'\nZAI_API_KEY=zhipu-token\n",
        encoding="utf-8",
    )
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.delenv("ZAI_API_KEY", raising=False)
    monkeypatch.setattr("keyring.get_password", lambda *_args: None)
    store = ApiKeyStore(env_path=env_path)

    assert store.get("deepseek") == "deepseek-token"
    assert store.get("zhipu") == "zhipu-token"


def test_model_settings_reject_provider_model_mismatch() -> None:
    with pytest.raises(ValueError, match="DeepSeek"):
        ModelSettings(provider="deepseek", model="glm-4.7-flash").validate()


def test_save_and_load_round_trip_nested_coordinates(tmp_path) -> None:
    repository = ConfigRepository(tmp_path / "nested" / "config.json")
    original = repository.load()
    profile = original.current_profile()
    profile.scan_interval_seconds = 7.5
    profile.window_title_keywords = ["WeChat", "微信"]
    profile.channel_account_id = "personal_account_a"
    profile.participant_id = "recruiter_a"
    profile.persona_id = "my_persona"
    profile.scenario_id = "job_seeker"
    profile.relationship_mode = "recruiter"
    profile.contact_navigation_mode = "unread_list"
    profile.user_mouse_idle_seconds = 2.5
    original.memory.context_token_budget = 8192
    original.memory.automatic_summary_enabled = False
    original.memory.summary_min_new_episodes = 12
    original.memory.summary_max_characters = 1800
    original.memory.summary_source_episode_limit = 60

    repository.save(original)
    loaded = repository.load()

    assert loaded.current_profile().scan_interval_seconds == 7.5
    assert loaded.current_profile().window_title_keywords == ["WeChat", "微信"]
    assert loaded.current_profile().channel_account_id == "personal_account_a"
    assert loaded.current_profile().participant_id == "recruiter_a"
    assert loaded.current_profile().persona_id == "my_persona"
    assert loaded.current_profile().scenario_id == "job_seeker"
    assert loaded.current_profile().relationship_mode == "recruiter"
    assert loaded.current_profile().contact_navigation_mode == "unread_list"
    assert loaded.current_profile().user_mouse_idle_seconds == 2.5
    assert loaded.memory.context_token_budget == 8192
    assert loaded.memory.automatic_summary_enabled is False
    assert loaded.memory.summary_min_new_episodes == 12
    assert loaded.memory.summary_max_characters == 1800
    assert loaded.memory.summary_source_episode_limit == 60
    assert loaded.current_profile().chat_region == profile.chat_region
    assert loaded.current_profile().input_point == profile.input_point


def test_second_config_save_keeps_previous_verified_backup(tmp_path) -> None:
    repository = ConfigRepository(tmp_path / "config.json")
    config = repository.load()
    config.current_profile().scan_interval_seconds = 4
    repository.save(config)

    config.current_profile().scan_interval_seconds = 9
    repository.save(config)

    backup = ConfigRepository(tmp_path / "config.json.bak").load()
    current = repository.load()
    assert backup.current_profile().scan_interval_seconds == 4
    assert current.current_profile().scan_interval_seconds == 9


def test_load_recovers_corrupt_config_from_verified_backup_and_keeps_evidence(
    tmp_path,
) -> None:
    path = tmp_path / "config.json"
    repository = ConfigRepository(path)
    config = repository.load()
    config.current_profile().scan_interval_seconds = 4
    repository.save(config)
    config.current_profile().scan_interval_seconds = 9
    repository.save(config)
    backup_content = (tmp_path / "config.json.bak").read_bytes()
    corrupt_content = b'{"active_profile": "wechat", broken json'
    path.write_bytes(corrupt_content)

    recovered = repository.load()

    assert recovered.current_profile().scan_interval_seconds == 4
    assert path.read_bytes() == backup_content
    assert (tmp_path / "config.json.bak").read_bytes() == backup_content
    diagnostics = list(tmp_path.glob("config.json.corrupt.*"))
    assert len(diagnostics) == 1
    assert diagnostics[0].read_bytes() == corrupt_content
    repository.load()
    assert list(tmp_path.glob("config.json.corrupt.*")) == diagnostics


def test_load_does_not_replace_corrupt_config_when_backup_is_invalid(tmp_path) -> None:
    path = tmp_path / "config.json"
    corrupt_content = b"{broken primary"
    path.write_bytes(corrupt_content)
    (tmp_path / "config.json.bak").write_bytes(b"{broken backup")

    with pytest.raises(json.JSONDecodeError):
        ConfigRepository(path).load()

    assert path.read_bytes() == corrupt_content
    assert list(tmp_path.glob("config.json.corrupt.*")) == []


def test_save_does_not_overwrite_good_backup_with_corrupt_primary(tmp_path) -> None:
    path = tmp_path / "config.json"
    repository = ConfigRepository(path)
    config = repository.load()
    config.current_profile().scan_interval_seconds = 4
    repository.save(config)
    config.current_profile().scan_interval_seconds = 9
    repository.save(config)
    backup_content = (tmp_path / "config.json.bak").read_bytes()
    corrupt_content = b"{corrupt before save"
    path.write_bytes(corrupt_content)
    config.current_profile().scan_interval_seconds = 12

    repository.save(config)

    assert repository.load().current_profile().scan_interval_seconds == 12
    assert (tmp_path / "config.json.bak").read_bytes() == backup_content
    diagnostics = list(tmp_path.glob("config.json.corrupt.*"))
    assert len(diagnostics) == 1
    assert diagnostics[0].read_bytes() == corrupt_content


def test_auto_send_requires_conversation_guard(tmp_path) -> None:
    repository = ConfigRepository(tmp_path / "config.json")
    config = repository.load()
    config.current_profile().auto_send_low_risk = True

    with pytest.raises(ValueError, match="会话守卫"):
        repository.save(config)
