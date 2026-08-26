from __future__ import annotations

from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "web_frontend" / "src"
APP = (WEB / "app.tsx").read_text(encoding="utf-8")
API = (WEB / "api.ts").read_text(encoding="utf-8")
COMPONENT = (
    WEB / "components" / "candidate_document_vault.tsx"
).read_text(encoding="utf-8")
STYLES = (WEB / "styles.css").read_text(encoding="utf-8")
SERVER = (
    ROOT / "src" / "desktop_reply_agent" / "candidate_web_server.py"
).read_text(encoding="utf-8")


def test_app_uses_one_real_document_lifecycle_component() -> None:
    assert 'from "./components/candidate_document_vault"' in APP
    assert "<CandidateDocumentVault" in APP
    assert "live={live}" in APP
    assert "snapshot={snapshot}" in APP
    assert "if (!live)" in COMPONENT
    assert "loadCandidateDocumentLifecycleWorkspace" in COMPONENT


def test_vault_remembers_collapse_and_has_required_summary_states() -> None:
    assert "candidate_document_vault_expanded_v1" in COMPONENT
    assert "window.localStorage.getItem" in COMPONENT
    assert "window.localStorage.setItem" in COMPONENT
    for label in ("份文档", "待 OCR", "待分析", "待确认"):
        assert label in COMPONENT
    assert 'aria-expanded={expanded}' in COMPONENT
    assert 'aria-controls="candidate-document-vault-content"' in COMPONENT


def test_lifecycle_and_purge_impact_choices_are_explicit() -> None:
    for label in (
        "移出保险箱",
        "恢复",
        "彻底删除",
        "系统立即清除",
        "有限期保留",
        "需要你处理",
        "保留事实并取消删除",
        "停用关联事实并继续删除",
        "系统无法删除你已经下载",
    ):
        assert label in COMPONENT
    assert "dependentArtifacts.map" in COMPONENT
    assert "artifactActions" in COMPONENT
    assert "retentionPolicy" in COMPONENT
    assert "不能设置为无限期" in COMPONENT
    assert 'role="dialog"' in COMPONENT
    assert 'aria-modal="true"' in COMPONENT
    assert 'event.key === "Escape"' in COMPONENT


def test_analysis_visualization_marks_estimates_cache_and_actual_segments() -> None:
    for text in (
        "提取完成",
        "已授权",
        "分析完成",
        "条草稿",
        "等待本人确认",
        "返回字符",
        "估算 Token",
        "指纹缓存",
        "节省 Token",
        "usedSegments.map",
        "只发送检索到的相关片段",
    ):
        assert text in COMPONENT
    assert "tokenCountIsEstimated" in API
    assert "estimatedTokensSaved" in API


def test_candidate_web_routes_are_csrf_protected_writes_and_path_free_reads() -> None:
    for route in (
        "lifecycle-workspace",
        "retention-policy",
        "purge-preview",
        "purge-reports",
        '"analyze"',
    ):
        assert route in SERVER
    assert "_authorize_write" in SERVER
    assert "include_private_path=False" in (
        ROOT / "src" / "desktop_reply_agent" / "candidate_web_projection.py"
    ).read_text(encoding="utf-8")
    assert "source_path" not in COMPONENT


def test_vault_has_responsive_layout_and_clear_empty_loading_error_states() -> None:
    assert "T-007 Candidate document vault lifecycle" in STYLES
    assert "@media (max-width: 620px)" in STYLES
    assert ".vault-purge-dialog" in STYLES
    assert ".analysis-segment-list" in STYLES
    assert "保险箱当前没有可见文档" in COMPONENT
    assert "正在读取文档生命周期与分析状态" in COMPONENT
    assert "生命周期状态暂时不可用" in COMPONENT
