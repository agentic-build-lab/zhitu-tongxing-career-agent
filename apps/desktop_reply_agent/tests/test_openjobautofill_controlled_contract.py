from __future__ import annotations

import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]
EXTENSION = ROOT / "apps" / "openjobautofill_controlled"
FALLBACK_EXTENSION = ROOT / "apps" / "job_application_autofill_extension"


def test_controlled_open_source_extension_is_pinned_licensed_and_blocks_platforms() -> None:
    manifest = json.loads((EXTENSION / "manifest.json").read_text(encoding="utf-8"))
    popup = (EXTENSION / "src" / "popup.js").read_text(encoding="utf-8")
    popup_html = (EXTENSION / "src" / "popup.html").read_text(encoding="utf-8")
    options_html = (EXTENSION / "src" / "options.html").read_text(encoding="utf-8")
    options_js = (EXTENSION / "src" / "options.js").read_text(encoding="utf-8")
    content = (EXTENSION / "src" / "content.js").read_text(encoding="utf-8")
    upstream = (EXTENSION / "UPSTREAM.md").read_text(encoding="utf-8")
    license_text = (EXTENSION / "LICENSE").read_text(encoding="utf-8")

    assert manifest["manifest_version"] == 3
    assert manifest["name"] == "求职者系统 · 网申助手"
    assert "alarms" not in manifest["permissions"]
    assert "host_permissions" not in manifest
    assert "homepage_url" not in manifest
    assert "unlimitedStorage" in manifest["permissions"]
    assert "MIT License" in license_text
    assert "005eda98841b3671ead615ebfde5922f0dfd7c36" in upstream
    for hostname in ("zhipin.com", "zhaopin.com"):
        assert hostname in popup
        assert hostname in content
    assert "OJAF_START_AUTOFILL" in popup
    assert "candidateDefaultResume" in popup
    assert "candidateDefaultResume" in content
    assert "DataTransfer" in content
    assert "NON_RESUME_FILE_PATTERN" in content
    assert 'saveLabels: ["保存", "确定", "下一步"' not in content
    assert 'saveLabels: ["保存", "确定", "提交"' not in content
    assert ".requestSubmit(" not in content
    assert ".submit(" not in content
    assert '<details id="profile-section-' in options_js
    assert "profile-expand-label" in options_js
    assert "OpenJobAutofill" not in popup_html
    assert "OpenJobAutofill" not in options_html
    assert "版本更新" not in popup_html
    assert "版本更新" not in options_html
    assert (EXTENSION / "icons" / "net-application-assistant.svg").is_file()
    assert not (EXTENSION / "icons" / "icon.png").exists()
    assert not (EXTENSION / "assets").exists()
    assert "不会点击最终提交" in (EXTENSION / "README.md").read_text(encoding="utf-8")


def test_candidate_workspace_exposes_one_daily_autofill_install_entry() -> None:
    user_help = (ROOT / "docs" / "candidate_user_help.md").read_text(encoding="utf-8")
    fallback_manifest = json.loads(
        (FALLBACK_EXTENSION / "manifest.json").read_text(encoding="utf-8")
    )
    fallback_readme = (FALLBACK_EXTENSION / "README.md").read_text(encoding="utf-8")

    assert r"D:\ChatGPT\求职者系统\apps\openjobautofill_controlled" in user_help
    assert r"D:\ChatGPT\求职者系统\apps\job_application_autofill_extension" not in user_help
    assert "内部基础回退" in fallback_manifest["name"]
    assert "不是普通用户的日常安装入口" in fallback_readme


def test_directly_adapted_upstreams_are_pinned_and_licensed() -> None:
    notices = (ROOT / "THIRD_PARTY_NOTICES.md").read_text(encoding="utf-8")
    langhire_license = (
        ROOT
        / "packages"
        / "candidate_platform_plugins"
        / "src"
        / "candidate_platform_plugins"
        / "third_party"
        / "langhire_mit_license.txt"
    ).read_text(encoding="utf-8")

    assert "005eda98841b3671ead615ebfde5922f0dfd7c36" in notices
    assert "e43d8faeaabe330a42697f02404580488d12088a" in notices
    assert "apps/openjobautofill_controlled/LICENSE" in notices
    assert "langhire_mit_license.txt" in notices
    assert "MIT License" in langhire_license
