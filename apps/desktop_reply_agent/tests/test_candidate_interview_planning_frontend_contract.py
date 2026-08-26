from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
FRONTEND = ROOT / "web_frontend" / "src"
COMPONENT = FRONTEND / "components" / "candidate_interview_planning_workspace.tsx"
API = FRONTEND / "api.ts"
APP = FRONTEND / "app.tsx"
STYLES = FRONTEND / "styles.css"
SERVER = ROOT / "src" / "desktop_reply_agent" / "candidate_web_server.py"


def _source(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_interview_planning_workspace_is_mounted_with_real_empty_states() -> None:
    component = _source(COMPONENT)
    app = _source(APP)

    assert "CandidateInterviewPlanningWorkspace" in app
    assert "<CandidateInterviewPlanningWorkspace" in app
    assert "live={live}" in app
    assert "loadCandidateInterviewPlanningWorkspace" in component
    assert "演示模式不会构造日程、冲突、预算、评分或掌握证据" in component
    assert "演示模式不会构造日程、冲突、预算、评分或掌握证据" in component
    assert "demo_data" not in component
    assert "localStorage" not in component


def test_all_t012_task_types_safety_boundaries_and_lab_loop_are_visible() -> None:
    component = _source(COMPONENT)
    api = _source(API)

    for task_type in (
        "knowledge_card",
        "concept_explanation",
        "quick_notes",
        "project_recall",
        "company_scenario",
        "coding_practice",
        "mock_qa",
        "error_review",
        "spaced_review",
    ):
        assert task_type in api
        assert task_type in component

    for phrase in (
        "零 HR 消息",
        "AI 不判定掌握",
        "同一技能选择“跨岗位复用”时自动去重",
        "生成可编辑预算建议",
        "本人回答 → 六维评分 → 事实核对 → 改进回答 → 报告 → 重练",
        "本人确认采用此评估",
    ):
        assert phrase in component

    assert "aiDemonstrationCountsAsCandidatePerformance: false" in api
    assert "hrCommitmentPerformed: false" in api
    assert "externalWritePerformed: false" in api


def test_api_and_server_expose_the_same_query_free_private_contract() -> None:
    api = _source(API)
    server = _source(SERVER)
    routes = (
        "/api/interview-planning/workspace",
        "/api/interview-planning/events",
        "/api/interview-planning/budget-recommendations",
        "/api/interview-planning/budgets",
        "/api/interview-planning/schedules",
        "/api/interview-planning/tasks/",
        "/api/interview-planning/interview-lab/sessions",
    )
    for route in routes:
        assert route in api

    assert 'path == "/api/interview-planning/workspace"' in server
    for segment in (
        '"events"',
        '"budgets"',
        '"budget-recommendations"',
        '"schedules"',
        '"tasks"',
        '"interview-lab"',
        '"sessions"',
        '"complete-from-interview"',
    ):
        assert segment in server

    assert "self._authorize_candidate_read()" in server
    assert "if not self._authorize_write():" in server
    assert "self._interview_planning_json()" in server
    assert "interview planning mutations accept no query fields" in server
    assert "maximum_bytes=256_000" in server
    assert "_candidate_interview_planning_web_payload" in server


def test_mobile_density_and_keyboard_focus_contract() -> None:
    component = _source(COMPONENT)
    styles = _source(STYLES)

    assert 'role="tablist"' in component
    assert 'role="tab"' in component
    assert "ArrowLeft" in component and "ArrowRight" in component
    assert "tabIndex={tab === item.id ? 0 : -1}" in component
    assert "@media (max-width: 420px)" in styles
    assert ".interview-planning-shell :is(button,input,select,textarea,summary):focus-visible" in styles
    assert "min-height: 44px" in styles
