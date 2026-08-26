from __future__ import annotations

import re
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "web_frontend" / "src"
API = (WEB / "api.ts").read_text(encoding="utf-8")
APP = (WEB / "app.tsx").read_text(encoding="utf-8")
OVERLAY = (
    WEB / "components" / "candidate_contribution_hypotheses_overlay.tsx"
).read_text(encoding="utf-8")
DEMO = (WEB / "candidate_contribution_hypotheses_demo.ts").read_text(
    encoding="utf-8"
)
STYLES = (WEB / "styles.css").read_text(encoding="utf-8")


def _interface_block(name: str) -> str:
    match = re.search(rf"export interface {name} \{{(.*?)\n\}}", API, re.DOTALL)
    assert match, name
    return match.group(1)


def test_private_api_contracts_use_session_csrf_and_frozen_paths() -> None:
    expected_paths = (
        "/contribution-hypotheses-workspace`",
        "/contribution-hypotheses/generate`",
        "/edit`",
        "/needs-review`",
        "/confirm`",
        "/reject`",
        "/complete`",
    )
    for path in expected_paths:
        assert path in API
    assert "body: JSON.stringify({})" in API
    assert 'headers.set("X-CSRF-Token", session.csrfToken)' in API
    assert 'credentials: "same-origin"' in API
    assert "expectedRevision" in API
    assert "completionEvidence" in API
    assert "useScopes" in API


def test_workspace_and_hypothesis_dtos_preserve_the_backend_truth_contract() -> None:
    hypothesis = _interface_block("CandidateContributionHypothesis")
    workspace = _interface_block("CandidateContributionHypothesisWorkspace")
    task = _interface_block("CandidateHypothesisLearningTask")
    for field in (
        "source_evidence_id",
        "source_claim_ids",
        "source_fingerprint",
        "trigger_kind",
        "hypothesis_text",
        "inference_basis",
        "confidence",
        "follow_up_points",
        "review_topics",
        "minimal_verification_tasks",
        "status",
        "use_scopes",
        "revision",
        "copyPolicy",
        "hypothesisIsCandidateFact",
        "allowedWhileUnconfirmed",
    ):
        assert field in hypothesis
    assert 'contractVersion: "candidate_contribution_hypothesis_learning_v1"' in workspace
    assert "hypotheses:" in workspace
    assert "learningTasks:" in workspace
    assert "completionPolicy:" in workspace
    assert "externalWritePerformed: false" in workspace
    for field in ("task_kind", "completion_evidence", "status", "revision"):
        assert field in task


def test_interview_page_has_an_obvious_job_specific_entry() -> None:
    assert "按岗位核对项目 / 论文贡献假设" in APP
    assert "打开贡献假设工作台" in APP
    assert "CandidateContributionHypothesesOverlay" in APP
    assert "opportunities={snapshot.opportunities.map" in APP
    assert "initialOpportunityId={contributionOpportunityId}" in APP
    assert "未确认内容仅用于学习 / 回忆" in APP


def test_hypothesis_cards_show_all_required_reasoning_and_source_fields() -> None:
    for label in (
        "岗位化贡献假设",
        "推断依据",
        "推断置信度",
        "可能被追问",
        "需要复习",
        "最小验证任务",
        "来源声明",
        "按岗位查看",
    ):
        assert label in OVERLAY
    for field in (
        "hypothesis.inference_basis",
        "hypothesis.confidence",
        "hypothesis.follow_up_points",
        "hypothesis.review_topics",
        "hypothesis.minimal_verification_tasks",
        "hypothesis.source_evidence_id",
        "hypothesis.source_claim_ids",
        "hypothesis.source_fingerprint",
    ):
        assert field in OVERLAY
    assert "同一项目或论文可因岗位不同形成不同重点" in OVERLAY
    assert "事实底稿不会被岗位化推断改写" in OVERLAY


def test_each_hypothesis_supports_edit_review_confirm_and_reject() -> None:
    for label in (
        "逐条编辑",
        "做过但细节需复习",
        "本人确认并选用途",
        "拒绝",
    ):
        assert label in OVERLAY
    assert "editCandidateContributionHypothesis" in OVERLAY
    assert "markCandidateContributionHypothesisNeedsReview" in OVERLAY
    assert "confirmCandidateContributionHypothesis" in OVERLAY
    assert "rejectCandidateContributionHypothesis" in OVERLAY
    assert 'status: "draft"' in OVERLAY
    assert 'status: "needs_review"' in OVERLAY
    assert 'status: "confirmed"' in OVERLAY
    assert 'status: "rejected"' in OVERLAY


def test_four_scopes_are_independent_and_recruiter_copy_is_exact() -> None:
    for scope in ("analysis", "resume", "recruiter_chat", "interview"):
        assert f'value: "{scope}"' in OVERLAY
    assert "四个 scope 互不联动" in OVERLAY
    assert 'type="checkbox"' in OVERLAY
    assert "允许回复草稿引用；不会因此直接发送" in OVERLAY
    assert "current.filter((item) => item !== option.value)" in OVERLAY
    assert "!useScopes.length" in OVERLAY


def test_unconfirmed_copy_only_exposes_learning_and_memory() -> None:
    banner = re.search(
        r'unconfirmed \? <section className="contribution-unconfirmed">(?P<body>.*?)</section>',
        OVERLAY,
        re.DOTALL,
    )
    assert banner
    body = banner.group("body")
    assert "仅限学习 / 回忆" in body
    assert "不作为本人事实" in body
    for forbidden in ("可发送", "可投递", "可外发", "可进入简历", "可回复 HR"):
        assert forbidden not in body
    assert "只能复用绑定的、仍有效且已由本人确认的原子声明" in OVERLAY


def test_review_tasks_require_user_supplied_completion_evidence() -> None:
    for label in ("复习清单", "深挖题", "最小验证", "本人提供完成证据", "凭本人证据完成"):
        assert label in OVERLAY
    assert "completeCandidateHypothesisLearningTask" in OVERLAY
    assert "completion_evidence: evidence" in OVERLAY
    assert '.trim().length < 2' in OVERLAY
    assert "workspace.completionPolicy" in OVERLAY


def test_live_errors_never_fall_back_to_memory_demo() -> None:
    live_branch = re.search(
        r"if \(live\) \{\s*next = await loadCandidateContributionHypothesisWorkspace"
        r"(?P<live>.*?)\} else \{(?P<demo>.*?)\}",
        OVERLAY,
        re.DOTALL,
    )
    assert live_branch
    assert "candidateContributionHypothesisWorkspaceDemo" not in live_branch.group("live")
    assert "candidateContributionHypothesisWorkspaceDemo" in live_branch.group("demo")
    assert "真实模式不会回退到演示数据" in OVERLAY
    assert "localStorage" not in OVERLAY + DEMO
    assert "sessionStorage" not in OVERLAY + DEMO
    assert "demoWorkspaces.current" in OVERLAY


def test_demo_keeps_one_source_fact_base_but_changes_job_emphasis() -> None:
    assert 'source_evidence_id: "candidate_evidence_shared_paper_001"' in DEMO
    assert "source_fingerprint: SOURCE_FINGERPRINT" in DEMO
    assert "algorithmRole" in DEMO
    assert "围绕特征构造、离线验证和模型误差分析" in DEMO
    assert "围绕数据链路、异常降级和现场验证" in DEMO
    assert "opportunity.id" in DEMO


def test_loading_empty_error_conflict_and_keyboard_states_are_accessible() -> None:
    assert 'role="dialog"' in OVERLAY
    assert 'aria-modal="true"' in OVERLAY
    assert 'event.key === "Escape"' in OVERLAY
    assert 'event.key !== "Tab"' in OVERLAY
    assert "previousFocus.current?.focus()" in OVERLAY
    assert 'aria-busy={loadState === "loading"}' in OVERLAY
    assert 'role="status"' in OVERLAY
    assert 'role="alert"' in OVERLAY
    assert "当前岗位还没有贡献假设" in OVERLAY
    assert "检测到并发更新或来源变化" in OVERLAY
    assert "刷新最新版本" in OVERLAY


def test_overlay_and_mobile_surfaces_are_safe_at_390px_and_125_percent() -> None:
    assert ".contribution-overlay-backdrop" in STYLES
    assert "position: fixed; inset: 0; z-index: 110" in STYLES
    assert "@media (max-width: 420px)" in STYLES
    assert ".contribution-confirm-editor fieldset { grid-template-columns: minmax(0, 1fr); }" in STYLES
    assert ".contribution-actions button { flex: 1 1 145px" in STYLES
    assert ".contribution-overlay :focus-visible" in STYLES
    assert "Mobile overflow hardening for T-005/T-006" in STYLES
    mobile = STYLES[STYLES.index("/* Mobile overflow hardening for T-005/T-006") :]
    assert ".company-360-header h1,.company-360-header p" in mobile
    assert ".opportunity-detail-header h2,.opportunity-detail-header p" in mobile
    assert "white-space: normal" in mobile
    assert "overflow-wrap: anywhere" in mobile
    assert ".company-360-main,.opportunity-detail-body { overflow-x: hidden; }" in mobile
