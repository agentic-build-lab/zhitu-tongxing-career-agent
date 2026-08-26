from __future__ import annotations

import re
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "web_frontend" / "src"
API = (WEB / "api.ts").read_text(encoding="utf-8")
PANEL = (
    WEB / "components" / "candidate_requirement_intelligence_panel.tsx"
).read_text(encoding="utf-8")
DEMO = (WEB / "candidate_requirement_intelligence_demo.ts").read_text(
    encoding="utf-8"
)
DRAWER = (
    WEB / "components" / "candidate_opportunity_detail_drawer.tsx"
).read_text(encoding="utf-8")
STYLES = (WEB / "styles.css").read_text(encoding="utf-8")


def test_live_job_and_market_endpoints_use_private_post_contracts() -> None:
    assert "/requirement-intelligence-workspace`" in API
    assert 'body: JSON.stringify({})' in API
    assert '"/api/requirements/intelligence/market-workspace"' in API
    assert "body: JSON.stringify({ limit })" in API
    assert 'credentials: "same-origin"' in API
    assert 'headers.set("X-CSRF-Token", session.csrfToken)' in API
    assert 'result.contractVersion !== "2.0"' in API


def test_panel_consumes_real_v2_job_panel_and_market_shapes() -> None:
    assert "workspace.jobPanel.sections.map" in PANEL
    assert "workspace.jobPanel.questionsAnswered" in PANEL
    assert "item.candidateComparison" in PANEL
    assert "item.marketContext?.[0]" in PANEL
    assert "workspace.companyPanel.specificity" in PANEL
    assert "market.statistics.filter" in PANEL
    assert "market.coverage.deduplicatedCompanySampleCount" in PANEL
    assert "market.sampleWindow.from" in PANEL


def test_four_user_questions_and_five_candidate_states_are_visible() -> None:
    for label in (
        "入职后做什么",
        "企业要求会什么",
        "面试可能问什么",
        "我缺什么",
        "已确认掌握",
        "只有声明",
        "证据较弱",
        "尚未掌握",
        "不可快速补齐",
    ):
        assert label in PANEL or label in DEMO


def test_all_fourteen_categories_have_explicit_empty_state() -> None:
    labels = (
        "入职后职责",
        "必需技能",
        "加分技能",
        "学历",
        "专业",
        "年限",
        "语言",
        "证书",
        "软技能",
        "工作条件",
        "面试方式",
        "笔试",
        "HR 后续补充",
        "未知项",
    )
    assert all(label in DEMO for label in labels)
    assert 'informationState: categoryItems.length ? "known" : "unknown"' in DEMO
    assert "尚无可靠信息" in PANEL


def test_skills_and_hard_constraints_use_separate_market_denominators() -> None:
    assert "CAPABILITY_CATEGORIES" in PANEL
    assert "CONSTRAINT_CATEGORIES" in PANEL
    assert "技能与能力统计" in PANEL
    assert "学历 / 专业 / 年限 / 工作条件" in PANEL
    assert "硬条件单独统计，绝不与技能频率混算" in PANEL
    assert "去重岗位" in PANEL
    assert "去重公司样本" in PANEL


def test_hard_constraints_never_become_short_term_learning_tasks() -> None:
    assert "item.hardConstraint" in PANEL
    assert "硬约束：不会伪装成短期学习任务" in PANEL
    assert "learningTaskEligible: !hardConstraint" in DEMO
    assert "learningPlansAutoActivated: false" in DEMO


def test_company_specificity_requires_stable_identity() -> None:
    assert "市场共性 vs 公司特异性" in PANEL
    assert "主体未核实，禁止按同名公司归并" in PANEL
    assert "companyNameDeduplicationAllowed: false" in DEMO
    assert "仅按稳定主体 ID 比较" in DEMO


def test_live_never_falls_back_to_demo_and_demo_is_memory_only() -> None:
    live_branch = re.search(
        r"if \(live\) \{(?P<body>.*?)\} else \{(?P<demo>.*?)\}",
        PANEL,
        re.DOTALL,
    )
    assert live_branch
    assert "candidateRequirementIntelligenceDemo" not in live_branch.group("body")
    assert "candidateRequirementIntelligenceDemo" in live_branch.group("demo")
    assert "localStorage" not in PANEL + DEMO
    assert "sessionStorage" not in PANEL + DEMO
    assert "真实模式不会回退到演示数据" in PANEL


def test_requirement_panel_is_lazy_inside_requirement_detail_tab() -> None:
    assert "CandidateRequirementIntelligencePanel" in DRAWER
    assert '<CandidateRequirementIntelligencePanel item={item} live={live} />' in DRAWER
    assert 'activeSection === "requirements"' in DRAWER


def test_responsive_and_accessible_states_are_present() -> None:
    assert 'aria-busy={state === "loading"}' in PANEL
    assert 'role="status"' in PANEL
    assert 'role="alert"' in PANEL
    assert "@media (max-width: 760px)" in STYLES
    assert "@media (max-width: 420px)" in STYLES
    assert ".requirement-question-grid" in STYLES
    assert "grid-template-columns: minmax(0, 1fr)" in STYLES
    assert "min-width: 0" in STYLES
