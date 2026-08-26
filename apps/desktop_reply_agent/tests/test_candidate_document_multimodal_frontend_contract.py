from __future__ import annotations

from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "web_frontend" / "src"
APP = (WEB / "app.tsx").read_text(encoding="utf-8")
API = (WEB / "api.ts").read_text(encoding="utf-8")
VAULT = (
    WEB / "components" / "candidate_document_vault.tsx"
).read_text(encoding="utf-8")
DRAWER = (
    WEB / "components" / "candidate_multimodal_review_drawer.tsx"
).read_text(encoding="utf-8")
STYLES = (WEB / "styles.css").read_text(encoding="utf-8")
CONTRACT = (
    ROOT / "docs" / "candidate_document_multimodal_web_contract_v1.md"
).read_text(encoding="utf-8")


def test_import_supports_p0_p1_and_conditional_legacy_doc_without_visual_calls() -> None:
    for extension in (
        "png", "jpg", "jpeg", "webp", "bmp", "tif", "tiff", "pdf",
        "docx", "csv", "xlsx", "pptx", "html", "htm", "rtf", "odt",
        "doc",
    ):
        assert f'"{extension}"' in APP
    assert '"X-Enable-OCR"' in API
    assert '"X-DOCX-Embedded-Image-OCR"' in API
    assert '"X-Enable-Legacy-DOC-Conversion"' in API
    assert '"X-Enable-Visual-Analysis": "false"' in API
    assert 'enableVisualAnalysis: false' in APP
    assert 'enableLegacyDocConversion: extension === "doc"' in APP
    assert "legacyDocRequiresSafeLocalConverter: true" in API
    assert "旧版 DOC 仅使用已配置的安全本地转换器" in APP


def test_workspace_freezes_resource_and_execution_safety() -> None:
    for field in (
        "maxBytes", "maxPixels", "maxPages", "detectedMime",
        "macrosExecuted: false", "formulaScriptsExecuted: false",
        "archiveExtractionAllowed: false", "externalVisualDefaultEnabled: false",
        "unconfirmedResumeUseAllowed: false",
        "unconfirmedRecruiterChatUseAllowed: false",
    ):
        assert field in API
    for copy in (
        "真实 MIME 校验", "旋转校正", "路径穿越", "解压炸弹",
        "不执行宏、公式脚本或嵌入程序，不解压归档包",
    ):
        assert copy in VAULT
    assert "candidate_document_multimodal_web_v1" in API
    assert "candidate_document_multimodal_web_v1" in CONTRACT


def test_review_items_expose_position_engine_version_confidence_and_rotation() -> None:
    for field in (
        "pageIndex", "imageIndex", "boundingBox", "imageWidth", "imageHeight",
        "engineVersion", "analyzerVersion", "confidence",
        "lowConfidenceThreshold", "rotationDegrees", "fingerprint",
    ):
        assert field in API
    for copy in (
        "第 ${pageIndex} 页", "图片序号", "原图", "旋转校正",
        "引擎", "置信度",
    ):
        assert copy in DRAWER
    assert "boundingBoxLabel" in DRAWER
    assert "locationLabel" in DRAWER


def test_low_confidence_is_visually_prominent_and_never_auto_accepted() -> None:
    assert "低置信结果，必须重点核对" in DRAWER
    assert "系统不会自动接受，也不会写入候选人事实" in DRAWER
    assert 'role="alert"' in DRAWER
    assert 'lowConfidence ? "low-confidence"' in DRAWER
    assert ".multimodal-review-item.low-confidence" in STYLES
    assert ".multimodal-low-confidence-warning" in STYLES
    assert ".document-low-confidence-alert" in STYLES


def test_external_visual_authorization_is_off_by_default_and_document_scoped() -> None:
    for route in (
        "/multimodal-workspace", "/multimodal-review",
        "/external-visual-authorizations", "/external-visual-analysis",
    ):
        assert route in API
    for copy in (
        "外部视觉分析默认关闭", "未授权 · 不会发送图片",
        "只授权当前文档", "选择具体页、图片和坐标区域",
        "授权本身没有发送图片",
    ):
        assert copy in DRAWER
    assert "expectedDocumentFingerprint" in API
    assert "authorizationId" in API
    assert "selections: Array" in API
    assert "expiresAt" in API
    assert "confirmed: true" in API
    assert "externalCallPerformed: false" in API


def test_review_decision_only_creates_an_unconfirmed_evidence_draft() -> None:
    assert '"accept_as_evidence_draft" | "reject"' in API
    assert "expectedFingerprint" in API
    assert "expectedReviewFingerprint" in API
    assert "candidateFactCreated: false" in API
    assert "resumeEligible: false" in API
    assert "recruiterChatEligible: false" in API
    for copy in (
        "未经本人确认，不得进入简历或 HR 回复草稿",
        "核对通过只会生成证据草稿",
        "还需在证据中心另行本人确认",
        "不会直接发送",
    ):
        assert copy in DRAWER


def test_drawer_has_real_loading_error_empty_keyboard_and_390px_states() -> None:
    assert 'role="dialog"' in DRAWER
    assert 'aria-modal="true"' in DRAWER
    assert 'event.key === "Escape"' in DRAWER
    assert 'event.key === "Tab"' in DRAWER
    assert "previouslyFocused.current?.focus()" in DRAWER
    assert "titleRef.current?.focus()" in DRAWER
    assert "正在读取页码、坐标、引擎与置信度" in DRAWER
    assert "待核对资料暂时不可用" in DRAWER
    assert "当前筛选下没有待核对结果" in DRAWER
    assert "不会用演示数据冒充真实 OCR 或视觉结果" in VAULT
    assert "@media (max-width: 420px)" in STYLES
    assert ".multimodal-review-drawer { width: 100%;" in STYLES
    assert ".multimodal-review-item > footer" in STYLES


def test_contract_is_path_free_and_freezes_all_response_envelopes() -> None:
    for response_field in (
        "documentWorkspace: CandidateDocumentLifecycleWorkspace",
        "multimodalWorkspace: MultimodalWorkspace",
        "reviewWorkspace: MultimodalReviewWorkspace",
        "selectedRegionCount: number",
        "externalCallPerformed: true",
    ):
        assert response_field in CONTRACT
    assert "本地绝对路径" in CONTRACT
    assert "sourcePath" not in API
    assert "source_path" not in API
    assert "sourcePath" not in VAULT
    assert "source_path" not in DRAWER
