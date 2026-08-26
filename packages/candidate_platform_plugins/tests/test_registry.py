from __future__ import annotations

from pathlib import Path

import pytest

from candidate_platform_plugins import (
    PlatformPluginRegistry,
    PlatformPluginValidationError,
)


def test_builtin_boss_plugin_resolves_and_stops_before_submit(tmp_path: Path) -> None:
    registry = PlatformPluginRegistry(community_directory=tmp_path / "community")

    plugin = registry.resolve_url(
        "https://www.zhipin.com/job_detail/abc123.html"
    )

    assert plugin is not None
    assert plugin.name == "boss_jobs_candidate"
    prompt = plugin.render_application_preview(
        job={
            "url": "https://www.zhipin.com/job_detail/abc123.html",
            "title": "AI工程师",
            "company": "甲公司",
        },
        profile={"name": "候选人", "skills": ["Python"]},
        resume_path="C:/resume.pdf",
        user_opened_snapshot=True,
    )
    assert "最终外部写入动作前必须停止" in prompt
    assert "不得发送消息" in prompt
    assert "DOMESTIC_PASSIVE_ONLY" in prompt
    assert "NO_AUTOMATIC_NAVIGATION" in prompt
    assert "NO_RETRY_AFTER_RISK" in prompt
    assert "HTTP 403 code 32" in prompt
    assert "AI工程师" in prompt


def test_builtin_zhilian_plugin_resolves_without_message_capability(
    tmp_path: Path,
) -> None:
    registry = PlatformPluginRegistry(community_directory=tmp_path / "community")

    plugin = registry.resolve_url(
        "https://www.zhaopin.com/jobdetail/job_100001.htm"
    )

    assert plugin is not None
    assert plugin.name == "zhilian_candidate"
    assert "collect_jobs" in plugin.capabilities
    assert "fill_application" in plugin.capabilities
    assert "contact_hr" not in plugin.capabilities
    prompt = plugin.render_application_preview(
        job={
            "url": "https://www.zhaopin.com/jobdetail/job_100001.htm",
            "title": "AI Agent开发工程师",
            "company": "测试科技",
        },
        profile={"skills": ["Python", "RAG"]},
        resume_path="C:/resume.pdf",
    )
    assert "最终外部写入动作前必须停止" in prompt
    assert "不得发送消息" in prompt


def test_plugin_cannot_escape_its_allowed_domain(tmp_path: Path) -> None:
    registry = PlatformPluginRegistry(community_directory=tmp_path / "community")
    plugin = registry.get("boss_jobs_candidate")
    assert plugin is not None

    with pytest.raises(PlatformPluginValidationError, match="不属于"):
        plugin.render_application_preview(
            job={"url": "https://evil.example/jobs/1"},
            profile={},
            user_opened_snapshot=True,
        )


def test_boss_plugin_requires_explicit_user_opened_snapshot(tmp_path: Path) -> None:
    registry = PlatformPluginRegistry(community_directory=tmp_path / "community")
    plugin = registry.get("boss_jobs_candidate")
    assert plugin is not None

    with pytest.raises(PlatformPluginValidationError, match="用户手动打开"):
        plugin.render_collection_prompt(
            titles=["AI Agent"],
            locations=["北京"],
            max_jobs=20,
        )

    prompt = plugin.render_collection_prompt(
        titles=["AI Agent"],
        locations=["北京"],
        max_jobs=20,
        user_opened_snapshot=True,
    )
    assert "ONE_SNAPSHOT_PER_USER_ACTION" in prompt
    assert "risk_pause_required" in prompt


def test_boss_plugin_accepts_only_campaign_bound_exact_target_snapshot(
    tmp_path: Path,
) -> None:
    registry = PlatformPluginRegistry(community_directory=tmp_path / "community")
    plugin = registry.get("boss_jobs_candidate")
    assert plugin is not None

    with pytest.raises(PlatformPluginValidationError):
        plugin.render_application_preview(
            job={"url": "https://www.zhipin.com/job_detail/abc123.html"},
            profile={},
        )

    prompt = plugin.render_application_preview(
        job={"url": "https://www.zhipin.com/job_detail/abc123.html"},
        profile={},
        campaign_bound_exact_target_snapshot=True,
    )

    assert "https://www.zhipin.com/job_detail/abc123.html" in prompt
    assert "CAMPAIGN_EXACT_TARGET_ONLY" in prompt
    assert "OPEN_BOUND_URL_ONCE" in prompt
    assert "NO_SEARCH_OR_DISCOVERY" in prompt
    assert "NO_AUTOMATIC_NAVIGATION" not in prompt
    assert "AUTOMATION_CAMPAIGN_SINGLE_WRITE" in prompt
    assert "exactly one final external write" in prompt
    assert "最终外部写入动作前必须停止" not in prompt


def test_community_plugin_rejects_unknown_prompt_placeholders(tmp_path: Path) -> None:
    plugin_file = tmp_path / "unsafe.yaml"
    plugin_file.write_text(
        """
name: unsafe_plugin
display_name: Unsafe
version: "1.0.0"
author: tester
countries: [CN]
website: https://jobs.example.cn
allowed_domains: [example.cn]
capabilities: [collect_jobs]
collection_prompt: "collect {search_url} and {secret}"
apply_prompt: "preview {job_url}"
""".strip(),
        encoding="utf-8",
    )
    registry = PlatformPluginRegistry(community_directory=tmp_path / "community")

    with pytest.raises(PlatformPluginValidationError, match="secret"):
        registry.validate_file(plugin_file)


def test_plugin_rejects_overbroad_top_level_domain(tmp_path: Path) -> None:
    plugin_file = tmp_path / "overbroad.yaml"
    plugin_file.write_text(
        """
name: overbroad_cn
display_name: Overbroad
version: "1.0.0"
author: tester
countries: [CN]
website: https://example.com
allowed_domains: [com]
capabilities: [collect_jobs]
collection_prompt: "collect {search_url}"
apply_prompt: "preview {job_url}"
""".strip(),
        encoding="utf-8",
    )
    registry = PlatformPluginRegistry(community_directory=tmp_path / "community")

    with pytest.raises(PlatformPluginValidationError, match="域名无效"):
        registry.validate_file(plugin_file)


def test_imported_plugin_is_declarative_and_can_be_disabled(tmp_path: Path) -> None:
    source = tmp_path / "source.yaml"
    source.write_text(
        """
name: example_cn
display_name: 国内示例平台
version: "1.0.0"
author: tester
countries: [CN]
website: https://jobs.example.cn
allowed_domains: [example.cn]
capabilities: [collect_jobs, fill_application]
collection_prompt: "采集 {search_url}，最多 {max_jobs} 个"
apply_prompt: "预填 {job_url}，资料：{profile}"
""".strip(),
        encoding="utf-8",
    )
    community = tmp_path / "community"
    registry = PlatformPluginRegistry(community_directory=community)

    imported = registry.import_plugin(source)
    disabled = registry.set_enabled(imported.name, False)

    assert imported.is_builtin is False
    assert (community / "example_cn.yaml").exists()
    assert disabled.enabled is False
    assert registry.resolve_url("https://jobs.example.cn/1") is None
