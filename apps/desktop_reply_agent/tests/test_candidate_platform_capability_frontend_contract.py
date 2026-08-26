from __future__ import annotations

from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
FRONTEND = ROOT / "web_frontend" / "src"
API = FRONTEND / "candidate_platform_capability_api.ts"
COMPONENT = FRONTEND / "components" / "candidate_platform_capability_center.tsx"
STYLES = FRONTEND / "components" / "candidate_platform_capability_center.css"
APP = FRONTEND / "app.tsx"


def _source(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_platform_capability_api_is_independent_bounded_and_fail_closed() -> None:
    source = _source(API)

    assert 'from "./api"' not in source
    assert 'from "../api"' not in source
    assert '"candidate_platform_capability_web_v1"' in source
    assert '"/api/candidate-platform-capabilities/workspace"' in source
    assert 'method: "GET"' in source
    assert '"/api/platforms/boss_jobs/login-session"' in source
    assert 'method: "POST"' in source
    assert 'credentials: "same-origin"' in source
    assert 'cache: "no-store"' in source
    assert "response.status === 401" in source
    assert "externalWritesEnabled !== false" in source
    assert "externalWrite !== false" in source
    assert "available !== expectedAvailable" in source
    assert "智联当前不得标记为已通过实站测试" in source
    for mutation in ('method: "PUT"', 'method: "PATCH"', 'method: "DELETE"'):
        assert mutation not in source


def test_types_keep_all_truth_dimensions_separate_from_yaml_and_live_site() -> None:
    source = _source(API)

    for field in (
        "declared: boolean",
        "yamlEnabledHint: boolean",
        "installed: boolean",
        "loggedIn: boolean",
        "tested: boolean",
        "readOnly: boolean",
        "prefill: boolean",
        "communication: boolean",
        "riskPaused: boolean",
        "lastSuccessAt: string",
        "available: boolean",
        "liveSiteTested: boolean",
    ):
        assert field in source
    for boundary in (
        "yamlEnabledDoesNotMeanAvailable: true",
        "declaredDoesNotMeanInstalled: true",
        "installedDoesNotMeanLoggedIn: true",
        "loggedInDoesNotMeanTested: true",
        "testedDoesNotMeanLiveSiteTested: true",
        "externalWritesEnabled: false",
        "externalWrite: false",
    ):
        assert boundary in source


def test_component_displays_truth_without_legacy_enable_or_demo_fallback() -> None:
    source = _source(COMPONENT)

    assert 'from "../candidate_platform_capability_api"' in source
    assert 'from "../api"' not in source
    assert "setPlatformEnabled" not in source
    assert "importPlatformPlugin" not in source
    assert "platform.enabled" not in source
    assert "localStorage" not in source
    assert "demo_data" not in source
    for label in (
        "已声明",
        "已安装",
        "已登录",
        "已实测",
        "只读",
        "可预填",
        "可沟通预览",
        "风控暂停",
        "最近成功",
        "未实站测试",
    ):
        assert label in source
    assert "YAML 中的 enabled 只是声明提示" in source
    assert "验证码与风控立即暂停" in source
    assert "打开本人登录 / 验证窗口" not in source
    assert "startBossLoginSession" not in source
    assert "刷新本地状态" in source
    assert "本真值面板不直接外发" in source
    assert "演示模式不构造平台登录、测试或可用状态" in source
    assert 'aria-live="polite"' in source


def test_component_styles_are_isolated_responsive_and_keyboard_visible() -> None:
    source = _source(STYLES)

    assert "/* T-013 Candidate platform capability truth center */" in source
    assert ".candidate-platform-capability-center" in source
    assert ":focus-visible" in source
    assert "overflow-wrap: anywhere" in source
    assert "minmax(0, 1fr)" in source
    assert "min-height: 44px" in source
    assert "@media (max-width: 420px)" in source
    assert ".app-shell" not in source
    assert ".platform-grid" not in source


def test_live_platform_navigation_mounts_truth_center_not_legacy_controls() -> None:
    source = _source(APP)

    assert (
        'import { CandidatePlatformCapabilityCenter } from '
        '"./components/candidate_platform_capability_center";'
    ) in source
    assert ': <CandidatePlatformCapabilityCenter live notify={notify} />' in source
    assert '? <Platforms snapshot={snapshot} live={false}' in source
