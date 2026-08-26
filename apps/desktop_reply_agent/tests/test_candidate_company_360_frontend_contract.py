from __future__ import annotations

import re
from pathlib import Path


FRONTEND_SOURCE = Path(__file__).resolve().parents[1] / "web_frontend" / "src"
API = (FRONTEND_SOURCE / "api.ts").read_text(encoding="utf-8")
APP = (FRONTEND_SOURCE / "app.tsx").read_text(encoding="utf-8")
DETAIL = (
    FRONTEND_SOURCE / "components" / "candidate_opportunity_detail_drawer.tsx"
).read_text(encoding="utf-8")
OVERLAY = (
    FRONTEND_SOURCE / "components" / "candidate_company_360_overlay.tsx"
).read_text(encoding="utf-8")
DEMO = (FRONTEND_SOURCE / "candidate_company_360_demo.ts").read_text(
    encoding="utf-8"
)
STYLES = (FRONTEND_SOURCE / "styles.css").read_text(encoding="utf-8")


def _interface_block(name: str) -> str:
    match = re.search(rf"export interface {name} \{{(.*?)\n\}}", API, re.DOTALL)
    assert match, name
    return match.group(1)


def test_company_360_contract_and_private_post_are_frozen() -> None:
    workspace = _interface_block("CandidateCompany360Workspace")
    assert 'contractVersion: "company_360_workspace_v1"' in workspace
    for field in (
        "availability",
        "opportunityContext",
        "company",
        "summary",
        "completionPercent",
        "readinessStatus",
        "dimensions",
        "evidence",
        "sourceCoverage",
        "conflicts",
        "gaps",
        "nextActions",
        "researchPlanning",
        "opportunities",
        "candidateDecision",
        "artifacts",
        "requirementsIntelligence",
        "safety",
    ):
        assert field in workspace
    assert '"available"' in API
    assert '"identity_unverified"' in API
    assert '"not_found"' in API
    loader = API[API.index("export async function loadCandidateCompany360Workspace") :]
    assert '`/api/jobs/${encodeURIComponent(opportunityId)}/company-360-workspace`' in loader
    assert 'method: "POST"' in loader
    assert "body: JSON.stringify({})" in loader
    assert "preferenceRequest<CandidateCompany360Workspace>" in loader
    assert 'headers.set("X-CSRF-Token", session.csrfToken)' in API
    assert 'credentials: "same-origin"' in API


def test_live_error_never_falls_back_to_demo() -> None:
    assert "live\n          ? await loadCandidateCompany360Workspace" in OVERLAY
    assert ": candidateCompany360WorkspaceDemo(snapshot, item)" in OVERLAY
    catch_block = OVERLAY[OVERLAY.index("      } catch {") :]
    catch_block = catch_block[: catch_block.index("    };", 1)]
    assert 'setLoadState("error")' in catch_block
    assert "candidateCompany360WorkspaceDemo" not in catch_block
    assert "没有回退到演示数据" in OVERLAY
    assert "localStorage" not in OVERLAY + DEMO
    assert "sessionStorage" not in OVERLAY + DEMO


def test_every_job_row_and_research_detail_have_a_company_360_entry() -> None:
    assert "company360Item" in APP
    assert "openCompany360(item)" in APP
    assert "company-360-row-entry" in APP
    assert "CandidateCompany360Overlay" in APP
    assert 'aria-label={`打开 ${item.companyName} ${item.jobTitle} 的公司全景`}' in APP
    assert "opportunity-company-360-entry" in DETAIL
    assert "onOpenCompany360(item)" in DETAIL
    assert "打开公司全景" in DETAIL


def test_eight_weighted_dimensions_and_fourteen_topics_are_visible() -> None:
    dimension_values = (
        "identity",
        "business_product_customer",
        "operations_development",
        "organization_recruiting",
        "culture_employee_review",
        "compensation_schedule",
        "legal_regulatory_risk",
        "interview_written_test",
    )
    topic_values = (
        "company_identity",
        "company_business",
        "product_customer",
        "industry_competition",
        "company_stage_financing_operations",
        "management_public_direction",
        "organization_stability",
        "recruiting_team",
        "work_culture",
        "employee_review",
        "compensation_schedule",
        "legal_operational_regulatory_risk",
        "role_responsibilities",
        "interview_written_test",
    )
    for value in dimension_values:
        assert f'{{ value: "{value}"' in OVERLAY
        assert f'dimension: "{value}"' in DEMO
    for value in topic_values:
        assert f'{{ value: "{value}"' in OVERLAY
        assert f'topic: "{value}"' in DEMO
    assert [15, 15, 15, 10, 10, 10, 15, 10] == [
        int(value)
        for value in re.findall(
            r'\{ value: "[a-z_]+", label: "[^"]+", weight: (\d+) \}',
            OVERLAY,
        )[:8]
    ]
    assert "RESEARCH_TOPICS.length" in OVERLAY
    assert "主体未核验时总体固定为 0" in OVERLAY


def test_identity_unverified_opens_an_isolated_success_state() -> None:
    assert 'availability: "identity_unverified"' in DEMO
    assert "identitySharingAllowed: false" in DEMO
    assert 'entityId: ""' in DEMO
    assert "return isolatedWorkspace(item)" in DEMO
    assert "主体未核验：已打开岗位隔离页" in OVERLAY
    assert "不会与同名公司或其他岗位共享证据" in OVERLAY
    assert 'workspace.availability === "identity_unverified"' in OVERLAY
    assert 'workspace.availability === "not_found"' in OVERLAY
    assert "identitySafe" in OVERLAY
    assert "const displayCompletion = identitySafe" in OVERLAY


def test_evidence_metadata_expiry_conflict_and_safe_urls_are_rendered() -> None:
    for field in (
        "sourceUrl",
        "publishedAt",
        "capturedAt",
        "sourceCategory",
        "sourceTier",
        "sourceFamily",
        "confidence",
        "claimType",
        "verificationStatus",
        "supersedesEvidenceId",
        "contradictionGroupId",
    ):
        assert field in _interface_block("CandidateCompany360Evidence")
        assert f"evidence.{field}" in OVERLAY
    assert 'url.protocol !== "https:" && url.protocol !== "http:"' in OVERLAY
    assert 'url.search = ""' in OVERLAY
    assert 'url.hash = ""' in OVERLAY
    assert "href={safeUrl.href}" in OVERLAY
    assert "href={evidence.sourceUrl}" not in OVERLAY
    assert 'rel="noopener noreferrer"' in OVERLAY
    assert "查询参数与片段已隐藏" in OVERLAY
    assert "过期、替代、冲突记录保留可见" in OVERLAY


def test_company_jobs_candidate_decision_requirements_and_artifacts_are_complete() -> None:
    for label in (
        "业务 / 产品 / 客户 / 行业",
        "经营与发展",
        "管理公开方向",
        "组织、招聘与用人信号",
        "风险、风评、正反证与来源",
        "公司全部岗位、要求与招聘流程",
        "匹配、通勤与投递建议",
        "简历、首轮话术、HR 会话与面试计划",
    ):
        assert label in OVERLAY
    for field in (
        "opportunities",
        "requirementsIntelligence",
        "candidateDecision",
        "resumeVersions",
        "firstContactDrafts",
        "conversations",
        "interviewPlans",
    ):
        assert field in OVERLAY
        assert field in DEMO
    assert "不会根据企业研究生成候选人经历" in OVERLAY
    assert "不会把没有返回误作没有要求" in OVERLAY


def test_navigation_switches_one_section_and_risk_process_checks_are_explicit() -> None:
    assert 'role="tablist"' in OVERLAY
    assert 'role="tabpanel"' in OVERLAY
    assert "activeSection === \"company-360-research\"" in OVERLAY
    assert "scrollIntoView" not in OVERLAY
    for label in (
        "劳动仲裁 / 劳动争议",
        "法院诉讼 / 被执行信息",
        "行政处罚 / 经营异常",
        "员工风评与工作文化",
        "笔试与面试流程均待核验",
    ):
        assert label in OVERLAY
    assert "尚无对应核验记录，不能据此判断不存在" in OVERLAY


def test_research_plan_and_live_candidate_decision_shapes_are_rendered() -> None:
    planning = _interface_block("CandidateCompany360ResearchPlanning")
    entry = _interface_block("CandidateCompany360ResearchPlanEntry")
    for field in ("entries", "plannedCount", "blockedCount", "executionPolicy"):
        assert field in planning
    for field in (
        "researchTopic", "topicLabel", "currentState", "sourceKind", "status",
        "authorizationRequired", "canSupportVerifiedFact",
    ):
        assert field in entry
    assert "ResearchTaskBoard" in OVERLAY
    assert "待办研究任务" in OVERLAY
    assert "这是尚未执行的查询计划" in OVERLAY
    assert "每个主题只显示一张任务卡" in OVERLAY
    assert "所有后续研究的前置步骤" in OVERLAY
    assert "完成主体核验后自动生成14个主题的来源计划" in OVERLAY
    assert "researchPlanning:" in DEMO
    assert "recordValue(decision.candidateMatch)" in OVERLAY
    assert "recordValue(decision.applicationRecommendation)" in OVERLAY
    assert "candidateMatch.scoreBreakdown" in OVERLAY
    assert "candidateMatch.totalScore" in OVERLAY
    assert "applicationRecommendation.strategy" in OVERLAY
    assert "applicationRecommendation.readiness" in OVERLAY


def test_internal_company_states_are_localized_for_users() -> None:
    for raw, label in (
        ("primary", "一手来源"),
        ("secondary", "二手来源"),
        ("supporting", "支持当前结论"),
        ("contradicting", "与当前结论矛盾"),
        ("major", "重大"),
        ("open", "待处理"),
        ("application_ready", "可以投递"),
        ("draft_ready", "材料可以准备"),
        ("researching", "继续调研"),
    ):
        assert f'{raw}: "{label}"' in OVERLAY
    assert "SOURCE_TIER_LABELS[textValue(evidence.sourceTier" in OVERLAY
    assert "STANCE_LABELS[textValue(evidence.stance" in OVERLAY
    assert "SEVERITY_LABELS[textValue(conflict.severity" in OVERLAY


def test_requirements_intelligence_prefers_the_real_t006_job_panel_shape() -> None:
    intelligence = _interface_block("CandidateCompany360RequirementIntelligence")
    requirement = _interface_block("CandidateCompany360RequirementItem")
    for field in ("jobPanel", "sections", "requirements", "companyPanel", "market", "consumerViews"):
        assert field in intelligence
    assert "candidateComparison" in requirement
    assert "const jobPanel = recordValue(intelligence.jobPanel)" in OVERLAY
    assert "Array.isArray(jobPanel.sections)" in OVERLAY
    assert "Array.isArray(jobPanel.requirements)" in OVERLAY
    for category in (
        "responsibility",
        "required_skill",
        "preferred_skill",
        "hr_supplement",
        "unknown",
    ):
        assert f'sectionRecords("{category}")' in OVERLAY
        assert f'["{category}"' in DEMO
    assert "recordValue(requirement.candidateComparison)" in OVERLAY
    assert "候选人要求状态" in OVERLAY
    assert "jobPanel:" in DEMO
    assert "requirements: requirementItems" in DEMO
    assert "sections: requirementCategories.map" in DEMO


def test_overlay_has_focus_trap_escape_return_and_read_only_safety() -> None:
    assert 'role="dialog"' in OVERLAY
    assert 'aria-modal="true"' in OVERLAY
    assert 'event.key === "Escape"' in OVERLAY
    assert 'event.key !== "Tab"' in OVERLAY
    assert "previouslyFocused?.focus()" in OVERLAY
    assert "closeRef.current?.focus()" in OVERLAY
    assert "返回岗位列表" in OVERLAY
    assert "只读 · 外部搜索关闭 · 外部写入关闭" in OVERLAY
    assert "crossJobSharingRequiresVerifiedIdentity" in API
    assert "externalSearch: false" in DEMO
    assert "externalWrite: false" in DEMO


def test_company_360_is_full_page_and_responsive_at_390_pixels() -> None:
    assert ".company-360-backdrop" in STYLES
    assert ".company-360-overlay" in STYLES
    assert "position: fixed; inset: 0; z-index: 100" in STYLES
    assert ".company-360-layout" in STYLES
    assert "@media (max-width: 420px)" in STYLES
    assert ".company-360-company-card dl { grid-template-columns: minmax(0, 1fr); }" in STYLES
    assert ".company-360-evidence-card dl { grid-template-columns: minmax(0, 1fr); }" in STYLES
    assert "@media (prefers-reduced-motion: reduce)" in STYLES
