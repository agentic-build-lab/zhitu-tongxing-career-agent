from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from desktop_reply_agent.candidate_platform_capability_models import (
    CandidatePlatformCapabilityState,
)
from desktop_reply_agent.candidate_platform_center_tab import (
    CandidatePlatformCenterTab,
)


NOW = "2026-08-01T08:00:00+08:00"
ROOT = Path(__file__).resolve().parents[1]
CENTER = ROOT / "src" / "desktop_reply_agent" / "candidate_platform_center_tab.py"
CAREER_TAB = ROOT / "src" / "desktop_reply_agent" / "career_tab.py"


def _state(
    *,
    installed: bool,
    logged_in: bool,
    tested: bool,
    risk_paused: bool = False,
) -> CandidatePlatformCapabilityState:
    tested_capabilities = (
        ("detail", "login_status", "search")
        if tested
        else ()
    )
    return CandidatePlatformCapabilityState(
        platform_id="zhilian_candidate",
        connector_version="1.0.0-preview",
        profile_scope="project_browser_profile:zhilian_candidate",
        declared=True,
        declaration_enabled_hint=True,
        installed=installed,
        logged_in=logged_in,
        tested=tested,
        read_only=True,
        prefill=False,
        communication=False,
        risk_paused=risk_paused,
        declared_capabilities=(
            "application_prefill_preview",
            "conversation_target",
            "detail",
            "inbox",
            "login_status",
            "reply_preview",
            "search",
        ),
        tested_capabilities=tested_capabilities,
        last_success_at=(NOW if tested else ""),
        last_error_code=("verification_required" if risk_paused else ""),
        last_observed_at=NOW,
        revision=4,
        external_writes_enabled=False,
    )


def test_desktop_truth_status_never_promotes_a_yaml_declaration() -> None:
    assert CandidatePlatformCenterTab._truth_status(None) == "仅声明 · 未安装"
    assert (
        CandidatePlatformCenterTab._truth_status(
            _state(installed=False, logged_in=False, tested=False)
        )
        == "仅声明 · 未安装"
    )
    assert (
        CandidatePlatformCenterTab._truth_status(
            _state(installed=True, logged_in=False, tested=False)
        )
        == "已安装 · 未登录"
    )
    assert (
        CandidatePlatformCenterTab._truth_status(
            _state(installed=True, logged_in=True, tested=False)
        )
        == "已登录 · 未实测"
    )


def test_desktop_truth_requires_runtime_evidence_and_risk_pause_wins() -> None:
    tested = _state(installed=True, logged_in=True, tested=True)
    assert tested.available is True
    assert CandidatePlatformCenterTab._truth_status(tested) == "只读实测通过"

    paused = _state(
        installed=True,
        logged_in=False,
        tested=True,
        risk_paused=True,
    )
    assert paused.available is False
    assert CandidatePlatformCenterTab._truth_status(paused) == "风控暂停"


def test_plugin_manifest_maps_to_preview_only_generic_operations() -> None:
    boss_plugin = SimpleNamespace(
        name="boss_jobs_candidate",
        requires_login=True,
        capabilities=("collect_jobs", "contact_hr"),
    )

    assert CandidatePlatformCenterTab._platform_id(boss_plugin) == "boss_jobs"
    assert CandidatePlatformCenterTab._declared_operations(boss_plugin) == (
        "conversation_target",
        "detail",
        "inbox",
        "login_status",
        "reply_preview",
        "search",
    )


def test_desktop_source_displays_every_v21_dimension_and_no_generic_available() -> None:
    source = CENTER.read_text(encoding="utf-8")
    career_source = CAREER_TAB.read_text(encoding="utf-8")

    assert "只读可用" not in source
    assert "执行插件启用" not in source
    assert "通用入口 · 未实测" in source
    assert "不显示为可用" in source
    assert "YAML enabled 提示" in source
    assert "不代表已安装、已登录或可用" in source
    for field in (
        "declared / 已声明",
        "installed / 已安装",
        "logged_in / 已登录",
        "tested / 已实测",
        "read_only / 只读",
        "prefill / 预填预览",
        "communication / 沟通预览",
        "risk_paused / 风控暂停",
        "last_success / 最近成功",
        "external_writes / 外部写入：关闭",
    ):
        assert field in source
    assert "capability_service:" in source
    assert "capability_repository:" in source
    assert "capability_repository=CandidatePlatformCapabilityRepository(" in career_source
    assert "self.repository.path" in career_source
