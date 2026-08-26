from __future__ import annotations

import re
from pathlib import Path


FRONTEND_SOURCE = Path(__file__).resolve().parents[1] / "web_frontend" / "src"
APP = (FRONTEND_SOURCE / "app.tsx").read_text(encoding="utf-8")
API = (FRONTEND_SOURCE / "api.ts").read_text(encoding="utf-8")
FILTER_PANEL = (
    FRONTEND_SOURCE / "components" / "candidate_opportunity_filter_panel.tsx"
).read_text(encoding="utf-8")
DETAIL_DRAWER = (
    FRONTEND_SOURCE / "components" / "candidate_opportunity_detail_drawer.tsx"
).read_text(encoding="utf-8")
DEMO = (FRONTEND_SOURCE / "candidate_opportunity_demo.ts").read_text(
    encoding="utf-8"
)
STYLES = (FRONTEND_SOURCE / "styles.css").read_text(encoding="utf-8")


def _interface_block(name: str) -> str:
    match = re.search(rf"export interface {name} \{{(.*?)\n\}}", API, re.DOTALL)
    assert match, name
    return match.group(1)


def test_live_queries_use_same_origin_session_and_private_workspace_post() -> None:
    assert '"/api/jobs/query"' in API
    assert '`/api/jobs/${encodeURIComponent(opportunityId)}/decision-workspace`' in API
    workspace_call = API[API.index("export async function loadCandidateOpportunityDecisionWorkspace") :]
    workspace_call = workspace_call[: workspace_call.index("export async function listCandidateJobFilterPresets")]
    assert 'method: "POST"' in workspace_call
    assert "body: JSON.stringify({})" in workspace_call
    assert "/api/v1/jobs/query" not in API
    assert "/api/v1/job-filter-presets" not in API
    assert "candidateFetch(path" in API
    assert 'headers.set("X-CSRF-Token", session.csrfToken)' in API
    assert 'credentials: "same-origin"' in API


def test_demo_is_explicit_and_never_substitutes_failed_live_data() -> None:
    assert "live\n          ? await loadCandidateOpportunityDecisionWorkspace" in DETAIL_DRAWER
    assert ": candidateOpportunityDecisionWorkspaceDemo(snapshot, item)" in DETAIL_DRAWER
    assert "catch {" in DETAIL_DRAWER
    assert 'setLoadState("error")' in DETAIL_DRAWER
    assert "candidateOpportunityQueryDemo" in APP
    assert "const next = live" in APP
    assert "? await queryCandidateJobs" in APP
    assert ": candidateOpportunityQueryDemo" in APP
    assert "localStorage" not in DEMO + FILTER_PANEL + DETAIL_DRAWER
    assert "sessionStorage" not in DEMO + FILTER_PANEL + DETAIL_DRAWER


def test_two_basis_links_open_one_lazy_detail_drawer() -> None:
    assert APP.count(">查看依据</button>") == 2
    assert APP.count('openBasis(item, "preference")') == 2
    assert "CandidateOpportunityDetailDrawer" in APP
    assert "loadCandidateOpportunityDecisionWorkspace" in DETAIL_DRAWER
    assert 'setLoadState("loading")' in DETAIL_DRAWER
    assert "列表只保留摘要；详情在打开抽屉后才读取" in DETAIL_DRAWER
    assert "opportunity-row-details" not in APP


def test_detail_drawer_has_all_required_decision_sections() -> None:
    for label in (
        "决策摘要",
        "偏好与策略",
        "薪酬",
        "通勤",
        "岗位说明与要求",
        "企业研究",
        "面试 / 笔试",
        "来源、冲突与未知",
        "下一步",
    ):
        assert label in DETAIL_DRAWER
    for field in (
        "candidatePreferences",
        "compensationAndConditions",
        "jobDescriptionAndRequirements",
        "recruitmentProcess",
        "conflictsAndUnknowns",
        "missingInformation",
        "nextAction",
        "dossierFingerprint",
    ):
        assert field in _interface_block("CandidateOpportunityDecisionWorkspace")


def test_application_research_and_workflow_stages_are_never_collapsed() -> None:
    for field in ("applicationStage", "researchState", "workflowStage"):
        assert field in API
        assert field in APP
        assert field in DETAIL_DRAWER
        assert field in DEMO
    assert "投递、研究和工作流三类阶段分别呈现" in APP
    assert "岗位三阶段" in DETAIL_DRAWER


def test_preference_and_strategy_details_cover_task_book_decision_factors() -> None:
    for field in (
        "preferredIndustries",
        "preferredWorkScenarios",
        "preferredCompanyStages",
        "preferredEmploymentTypes",
        "preferredWorkModes",
        "acceptableWorkSchedules",
        "hardConstraints",
        "commutePreference",
        "recruitmentProcessPreference",
        "travelState",
        "interviewFormat",
        "writtenTestState",
    ):
        assert field in DETAIL_DRAWER
    assert "核心薪资目标" in DETAIL_DRAWER
    assert "岗位条件交叉检查" in DETAIL_DRAWER
    assert "不把未知当作符合" in DETAIL_DRAWER
    assert "applicationStrategy.thresholds" in DETAIL_DRAWER
    assert "applicationStrategy.criticalFloor" in DETAIL_DRAWER
    assert "applicationStrategy.gatePenalty" in DETAIL_DRAWER
    assert "evidenceCompensationActions" in DETAIL_DRAWER
    assert "candidateFit.matchedSkills" in DETAIL_DRAWER
    assert "candidateFit.quickLearnGaps" in DETAIL_DRAWER
    assert "candidateFit.blockingGaps" in DETAIL_DRAWER
    assert "candidateFit.interviewFocus" in DETAIL_DRAWER
    assert "服务端解释" in DETAIL_DRAWER
    assert "允许 1–3 年经验差距的逐岗位人工复核" in DETAIL_DRAWER
    assert "hardConstraintsOverridden" in DETAIL_DRAWER


def test_unknown_policy_is_tristate_and_unknown_is_not_zero_or_pass() -> None:
    assert 'export type CandidateUnknownPolicy = "exclude" | "include" | "only"' in API
    for value in ("exclude", "include", "only"):
        assert f'<option value="{value}">' in FILTER_PANEL
    assert "unknownIsZero: false" in API
    assert "unknownIsPass: false" in API
    assert "未知不是 0 分，也不是自动通过" in APP
    assert 'item.scores.total ?? "—"' in APP
    assert "查看全部维度" in APP
    assert "观察时间未知" in APP
    assert "历史信号已保留，需要刷新" in APP
    assert "?? 0" not in DETAIL_DRAWER
    assert "scoreBreakdown: Record<string, number | null> | null" in API


def test_fixed_cash_and_estimated_total_are_separate_and_sourced() -> None:
    compensation = _interface_block("CandidateOpportunityCompensation")
    assert "fixedAnnualCash:" in compensation
    assert "estimatedTotalAnnualIncome:" in compensation
    assert "components: CandidateCompensationComponent[]" in compensation
    assert "excludedUnknownComponentCodes: string[]" in compensation
    assert "fixedAndEstimatedSeparated: true" in compensation
    assert "unknownPerformanceEquityAndBenefitsExcluded: true" in compensation
    assert "固定年现金" in DETAIL_DRAWER
    assert "估算总年收入区间" in DETAIL_DRAWER
    assert "组成项与溯源" in DETAIL_DRAWER
    assert "未知绩效、股权和非现金福利不会被当作确定收入" in DETAIL_DRAWER
    assert "parseDisplayedSalaryCash" not in APP
    assert "displayedSalaryPreference" not in APP
    assert 'includedInEstimatedTotal: false' in DEMO


def test_filter_surface_exposes_every_frozen_query_field_and_sort_field() -> None:
    query_fields = (
        "applicationStages", "researchStates", "workflowStages",
        "provinceCodes", "cityCodes", "districtCodes", "countyCodes",
        "nearbyRadiusKmMax", "commuteMinutesMax", "commuteStates",
        "monthlySalaryLowKMin", "monthlySalaryLowKMax",
        "salaryMonthsMin", "salaryMonthsMax",
        "fixedAnnualCashLowWanMin", "fixedAnnualCashLowWanMax",
        "estimatedTotalAnnualIncomeLowWanMin",
        "estimatedTotalAnnualIncomeLowWanMax",
        "industries", "companyStages", "employmentTypes", "hiringRelationshipTypes", "workModes",
        "workSchedules", "travelStates", "interviewFormats",
        "writtenTestStates", "scoreMinimums", "applicationLanes",
        "researchConfidenceStates", "riskStates", "educationLevels",
        "majors", "requiredExperienceYearsMin", "requiredExperienceYearsMax",
        "keySkillGaps", "hrActivityStates", "replyStates",
        "jdFreshnessStates", "platforms", "applicationChannels",
        "compensationComponentCodes", "compensationComponentStates",
        "unknownPolicy",
    )
    filters = _interface_block("CandidateJobQueryFilters")
    for field in query_fields:
        assert field in filters
        assert field in FILTER_PANEL
    sort_fields = re.search(
        r"export type CandidateJobSortField =(.+?);", API, re.DOTALL
    )
    assert sort_fields
    for field in re.findall(r'\| "([A-Za-z]+)"', sort_fields.group(1)):
        assert field in FILTER_PANEL


def test_versioned_presets_use_server_in_live_and_memory_only_in_demo() -> None:
    preset = _interface_block("CandidateJobFilterPreset")
    for field in (
        "presetId", "profileId", "name", "query", "sort", "version",
        "createdAt", "updatedAt",
    ):
        assert field in preset
    assert "/api/job-filter-presets?profileId=" in API
    assert 'method: "PUT"' in API
    assert 'method: "DELETE"' in API
    assert "expectedVersion" in API
    assert "job_filter_preset_conflict" in APP
    assert "本次页面内存" in APP
    assert "服务端保存；演示模式只保存在本次页面内存" in FILTER_PANEL


def test_hiring_relationship_is_clickable_visible_and_explained() -> None:
    item = _interface_block("CandidateOpportunityQueryItem")
    assert "hiringRelationship:" in item
    assert "requiresManualReview: boolean" in item
    assert "verificationQuestions: string[]" in item
    assert "招聘与用工关系" in FILTER_PANEL
    for label in (
        "企业直聘",
        "猎头代招",
        "人力资源外包",
        "劳务派遣",
        "项目驻场外包",
        "主体待确认",
    ):
        assert label in FILTER_PANEL
    assert "opportunity-choice-filter" in FILTER_PANEL
    assert "用工主体核验" in DETAIL_DRAWER
    assert "自动投递已暂停，需人工确认" in DETAIL_DRAWER
    assert "hiring-relationship-pill" in APP


def test_drawer_keyboard_error_responsive_and_read_only_states_exist() -> None:
    assert 'role="dialog"' in DETAIL_DRAWER
    assert 'aria-modal="true"' in DETAIL_DRAWER
    assert 'event.key === "Escape"' in DETAIL_DRAWER
    assert 'event.key !== "Tab"' in DETAIL_DRAWER
    assert "previouslyFocused?.focus()" in DETAIL_DRAWER
    assert 'role="status"' in DETAIL_DRAWER
    assert 'role="alert"' in DETAIL_DRAWER
    assert "外部副作用" in DETAIL_DRAWER
    assert "只读决策工作区" in DETAIL_DRAWER
    assert ".opportunity-detail-drawer" in STYLES
    assert ".opportunity-filter-panel" in STYLES
    assert "@media (max-width: 760px)" in STYLES
    assert "@media (prefers-reduced-motion: reduce)" in STYLES
