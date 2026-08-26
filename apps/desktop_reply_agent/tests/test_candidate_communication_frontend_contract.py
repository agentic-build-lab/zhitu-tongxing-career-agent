from __future__ import annotations

from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[3]
FRONTEND_ROOT = PROJECT_ROOT / "apps" / "desktop_reply_agent" / "web_frontend" / "src"
API = FRONTEND_ROOT / "candidate_communication_api.ts"
COMPONENT = FRONTEND_ROOT / "components" / "candidate_communication_center.tsx"
STYLES = FRONTEND_ROOT / "styles.css"


def test_candidate_communication_api_is_independent_strict_and_csrf_bound() -> None:
    source = API.read_text(encoding="utf-8")
    assert 'from "./api"' not in source
    assert 'from "../api"' not in source
    assert '"candidate_communication_web_v1"' in source
    assert 'credentials: "same-origin"' in source
    assert 'headers.set("X-CSRF-Token", session.csrfToken)' in source
    assert 'headers.set("Content-Type", "application/json")' in source
    assert 'response.status === 401' in source
    assert 'data.externalWrite !== false' in source
    for route in (
        "/api/candidate-communication/workspace",
        "/api/candidate-communication/drafts",
        "/regenerate",
        "/edit",
        "/approval-preview",
        "/approve-queue",
        "/api/candidate-communication/style-samples",
    ):
        assert route in source


def test_component_covers_full_review_flow_without_demo_or_main_api_dependency() -> None:
    source = COMPONENT.read_text(encoding="utf-8")
    assert 'from "../candidate_communication_api"' in source
    assert 'from "../api"' not in source
    assert "localStorage" not in source
    assert "demoData" not in source
    assert "mockCandidate" not in source
    for tone in (
        "concise_direct",
        "professional_technical",
        "traditional_industry_intelligent",
    ):
        assert tone in source
    for review_surface in (
        "workspace.inbound.openCount",
        "item.binding.status",
        "item.companyResearch",
        "item.recommendedCandidateEvidence",
        "item.messageHistory",
        "currentContent.structure",
        "candidateClaimReferences",
        "researchReferences",
        "requirementReferences",
        "missingFacts",
        "hypothesisReview.count",
        "current.handoffs",
        "qualityAudit",
        "current.versions",
        "availableReferences.candidateClaims",
        "availableReferences.researchEvidence",
        "requiredConfirmations",
        "confirmedSensitiveFields",
    ):
        assert review_surface in source
    assert "workspace?.emptyState" in source
    assert "真实 opportunityId" in source
    assert "不会展示演示消息" in source
    assert "编辑并再审计" in source
    assert "批准只进入待处理队列" in source
    assert "外部执行关闭" in source
    assert "不会真实发送" in source
    assert "招聘者姓名只作显示，不参与唯一定位" in source
    assert "基于这条消息创建本地草稿" in source
    assert 'event.key === "Escape"' in source
    assert "editButtonRef.current?.focus()" in source
    assert 'aria-live="polite"' in source


def test_four_part_and_sensitive_contract_are_frozen_in_frontend_types() -> None:
    source = API.read_text(encoding="utf-8")
    for section in (
        "direct_response",
        "related_evidence",
        "company_connection",
        "light_question",
    ):
        assert section in source
    for field in (
        "salary",
        "time_commitment",
        "contact_details",
        "attachment",
        "identity_material",
        "location_commitment",
    ):
        assert field in source
    for closed_boundary in (
        "runtimeEnabled: false",
        "externalExecutionEnabled: false",
        "hrSendEnabled: false",
        "externalWrite: false",
        "unconfirmedHypothesesIncludedInBody: false",
        "privateValuesExposed: false",
        "wouldSendNow: false",
    ):
        assert closed_boundary in source
    assert "recruiterNameUsedAsKey: false" in source
    assert (
        "platform + account_scope + conversation_id + company + job + message_key"
        in source
    )


def test_t011_styles_are_isolated_responsive_and_keyboard_visible() -> None:
    source = STYLES.read_text(encoding="utf-8")
    marker = "/* T-011 Candidate communication center */"
    assert marker in source
    isolated = source.split(marker, maxsplit=1)[1]
    assert ".candidate-communication-center" in isolated
    assert ":focus-visible" in isolated
    assert "overflow-wrap: anywhere" in isolated
    assert "minmax(0, 1fr)" in isolated
    assert "@media (max-width: 420px)" in isolated
    assert "min-height: 44px" in isolated
    assert ".app-shell" not in isolated
    assert ".resume-" not in isolated
