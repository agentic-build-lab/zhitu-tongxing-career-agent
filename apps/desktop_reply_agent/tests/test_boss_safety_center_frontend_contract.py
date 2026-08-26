from __future__ import annotations

from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
FRONTEND = ROOT / "web_frontend" / "src"
API = FRONTEND / "boss_safety_center_api.ts"
COMPONENT = FRONTEND / "components" / "boss_safety_center.tsx"
STYLES = FRONTEND / "components" / "boss_safety_center.css"
CAPABILITY_CENTER = (
    FRONTEND / "components" / "candidate_platform_capability_center.tsx"
)


def _source(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_boss_safety_api_exposes_one_master_switch_without_network_trigger() -> None:
    source = _source(API)

    assert '"boss_safety_center_v1"' in source
    assert '"/api/boss-safety-center/workspace"' in source
    assert '"/api/boss-safety-center/master-switch"' in source
    assert "setBossAutomationMasterSwitch" in source
    assert "automationMasterSwitch" in source
    assert "ownerConfirmed" in source
    assert 'cache: "no-store"' in source
    assert 'credentials: "same-origin"' in source
    assert "count: number | null" in source
    assert "present: boolean | null" in source
    assert '"inspection_unavailable"' in source
    assert '"persistent_lease"' in source
    assert "blockingUnknownExternalWrites" in source
    assert "blockedByUnknownExternalWriteCount" in source
    assert "startBossLoginSession" not in source


def test_boss_safety_component_is_observable_and_has_no_network_trigger() -> None:
    source = _source(COMPONENT)

    for label in (
        "刷新本地状态",
        "最近一次实际平台访问",
        "24h 实际访问",
        "网络租约",
        "最近访问审计账本",
        "自动投递总开关",
        "只读模式：可以研究和写稿，不会投递或交流",
        "岗位门槛和履历缺口只作提示",
        "不会打开或刷新 BOSS",
        "检查不可用",
        "租约占用（进程未确认）",
        "不能据此判断窗口已关闭",
        "证据：服务端内存会话",
        "结果不明的外写，安全门不会自动收敛",
        "系统不会重试、换号或并发执行",
    ):
        assert label in source
    assert "workspace.dedicatedBrowserProcess.count}</dd>" not in source
    assert "startBossLoginSession" not in source
    assert "window.location" not in source
    assert "zhipin.com" not in source
    assert 'role="switch"' in source


def test_capability_center_mounts_safety_center_and_removes_login_buttons() -> None:
    source = _source(CAPABILITY_CENTER)

    assert 'import { BossSafetyCenter } from "./boss_safety_center";' in source
    assert "<BossSafetyCenter live={live} notify={notify} />" in source
    assert "startBossLoginSession" not in source
    assert "打开 BOSS 本人登录 / 验证窗口" not in source
    assert "打开本人登录 / 验证窗口" not in source


def test_boss_safety_styles_are_scoped_responsive_and_keyboard_visible() -> None:
    source = _source(STYLES)

    assert ".boss-safety-center" in source
    assert ".boss-browser-process-status small" in source
    assert ".boss-manual-send-control" in source
    assert ":focus-visible" in source
    assert "overflow-wrap: anywhere" in source
    assert "minmax(0, 1fr)" in source
    assert "@media (max-width: 620px)" in source
    assert ".app-shell" not in source
