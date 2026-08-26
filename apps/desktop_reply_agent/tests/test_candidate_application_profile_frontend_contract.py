from __future__ import annotations

from pathlib import Path


FRONTEND_ROOT = Path(__file__).resolve().parents[1] / "web_frontend" / "src"


def test_application_profile_frontend_masks_values_and_requires_confirmation() -> None:
    source = (
        FRONTEND_ROOT / "components" / "candidate_application_profile_center.tsx"
    ).read_text(encoding="utf-8")

    assert "页面不展示姓名或其他具体值" in source
    assert "待确认导入" in source
    assert "确认并保存到本机" in source
    assert "最终提交关闭" in source
    assert "workspace.pendingImport.detectedLabels" in source
    assert "openjobautofill_controlled" in source
    assert "网申助手明确阻止 BOSS 与智联" in source
    assert "生成网申助手资料" in source
    assert "文件始终保留在 D 盘" in source
    assert "日常使用只需安装这一套助手" in source
    assert "生成基础回退资料" not in source
    assert "writeCandidateApplicationProfileExport" not in source


def test_platform_center_uses_real_subtabs_instead_of_one_long_page() -> None:
    source = (
        FRONTEND_ROOT / "components" / "candidate_platform_capability_center.tsx"
    ).read_text(encoding="utf-8")

    assert 'role="tablist"' in source
    assert "网申资料" in source
    assert "平台能力" in source
    assert "自动化与安全" in source
    assert 'activeArea === "profile"' in source
    assert 'activeArea === "platforms"' in source
    assert 'activeArea === "automation"' in source
