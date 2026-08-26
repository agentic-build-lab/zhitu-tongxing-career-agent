from __future__ import annotations

import re
from pathlib import Path


FRONTEND_SOURCE = Path(__file__).resolve().parents[1] / "web_frontend" / "src"
PROJECT_ROOT = Path(__file__).resolve().parents[3]
APP = (FRONTEND_SOURCE / "app.tsx").read_text(encoding="utf-8")
API = (FRONTEND_SOURCE / "api.ts").read_text(encoding="utf-8")
TYPES = (FRONTEND_SOURCE / "types.ts").read_text(encoding="utf-8")
STYLES = (FRONTEND_SOURCE / "styles.css").read_text(encoding="utf-8")
EDITOR = (
    FRONTEND_SOURCE / "components" / "candidate_preference_editor.tsx"
).read_text(encoding="utf-8")
CATALOG = (FRONTEND_SOURCE / "candidate_division_catalog.ts").read_text(encoding="utf-8")
PREFERENCE_SERVICE = (
    Path(__file__).resolve().parents[1]
    / "src"
    / "desktop_reply_agent"
    / "candidate_preference_service.py"
).read_text(encoding="utf-8")
API_MODELS = (
    PROJECT_ROOT
    / "apps"
    / "career_agent_api"
    / "src"
    / "career_agent_api"
    / "api_models.py"
).read_text(encoding="utf-8")
HTTP_APPLICATION = (
    PROJECT_ROOT
    / "apps"
    / "career_agent_api"
    / "src"
    / "career_agent_api"
    / "http_application.py"
).read_text(encoding="utf-8")


WHITELIST = {
    "targetRoles",
    "preferredCities",
    "preferredIndustries",
    "preferredWorkScenarios",
    "excludedIndustries",
    "preferredCompanyStages",
    "preferredEmploymentTypes",
    "preferredWorkModes",
    "acceptableWorkSchedules",
    "salaryFloorK",
    "salaryCeilingK",
    "salaryTargetMinK",
    "salaryTargetMaxK",
    "careerGoal",
    "personalConstraints",
}

FACT_FIELDS = {
    "displayName",
    "email",
    "phone",
    "currentCity",
    "education",
    "major",
    "graduationYear",
    "skills",
    "projects",
    "workExperience",
    "certificates",
    "links",
    "capabilitySummary",
}


def _preference_field_block() -> str:
    match = re.search(
        r"const PREFERENCE_FIELDS = \[(.*?)\] as const",
        EDITOR,
        re.DOTALL,
    )
    assert match
    return match.group(1)


def test_editor_is_shared_by_strategy_and_dashboard_four_card_drawer() -> None:
    assert "function CandidatePreferenceDrawer" in APP
    assert APP.count("<CandidatePreferenceEditor") == 2
    assert 'surface="dashboard"' in APP
    assert 'surface="strategy"' in APP
    assert APP.count('className="intent-edit"') == 4
    assert 'role="dialog"' in APP
    assert 'aria-modal="true"' in APP
    assert 'event.key === "Escape"' in APP


def test_editor_patch_surface_is_exactly_the_preference_whitelist() -> None:
    block = _preference_field_block()
    fields = set(re.findall(r'"([A-Za-z][A-Za-z0-9]+)"', block))
    assert fields == WHITELIST
    assert not FACT_FIELDS.intersection(fields)
    assert "normalizeImportedPatch" in EDITOR
    assert "不在偏好白名单中，已拒绝整份 AI 提案" in EDITOR
    assert "localStorage" not in EDITOR


def test_api_uses_frozen_draft_preview_apply_and_undo_contract() -> None:
    assert '"/api/profile/preferences"' in API
    assert '"/api/profile/preference_drafts"' in API
    assert "/api/profile/preference_drafts/${encodeURIComponent(draftId)}" in API
    assert 'draftId: "undo_previous"' in EDITOR
    assert "expectedPreferenceFingerprint" in API
    assert "confirmed: true" in API
    assert 'source: "ai_assistant"' not in API  # source is supplied, never forged centrally
    assert 'createPreview(patch, "ai_assistant")' in EDITOR
    assert "actor" not in re.search(
        r"JSON\.stringify\(\{(.*?)\}\)",
        API[API.index("createCandidatePreferenceDraft"):],
        re.DOTALL,
    ).group(1)


def test_apply_remains_on_the_secured_candidate_fetch_path() -> None:
    assert "candidateFetch(path" in API
    assert 'headers.set("X-CSRF-Token", session.csrfToken)' in API
    assert 'credentials: "same-origin"' in API
    assert "preferenceRequest<CandidatePreferenceApplyResult>" in API


def test_frontend_dto_matches_canonical_fastapi_contract() -> None:
    backend_fields_match = re.search(
        r"PUBLIC_PREFERENCE_FIELDS: dict\[str, str\] = \{(.*?)\n\}",
        PREFERENCE_SERVICE,
        re.DOTALL,
    )
    assert backend_fields_match
    backend_fields = set(
        re.findall(r'^\s*"([A-Za-z][A-Za-z0-9]+)"\s*:', backend_fields_match.group(1), re.MULTILINE)
    )
    assert backend_fields == WHITELIST
    for route in (
        "/api/profile/preferences",
        "/api/profile/preference_drafts",
        "/api/profile/preference_drafts/{draft_id}",
        "/api/profile/preference_drafts/{draft_id}/apply",
    ):
        assert route in HTTP_APPLICATION
    assert 'alias="expectedPreferenceFingerprint"' in API_MODELS
    assert 'alias="undoPreviousVersion"' in API_MODELS
    assert 'alias="authorizationNote"' in API_MODELS
    assert 'Literal["dashboard", "strategy", "local_api"]' in API_MODELS
    apply_client = API[
        API.index("applyCandidatePreferenceDraft"):
        API.index("importCandidateDocument")
    ]
    assert "source," not in apply_client
    assert 'actor: source === "ai_assistant" ? "other_ai" : "user"' in EDITOR


def test_cas_conflict_refreshes_without_overwriting_and_is_visible() -> None:
    assert "export class CandidateApiError" in API
    assert "this.status = status" in API
    assert 'value.status === 409 || value.code === "preference_conflict"' in EDITOR
    assert "await onRefresh()" in EDITOR
    assert "本次草稿没有覆盖任何内容" in EDITOR
    assert "检测到并发修改" in EDITOR


def test_diff_impact_actor_source_audit_history_and_fact_split_are_rendered() -> None:
    for contract_field in (
        "beforePreferences",
        "afterPreferences",
        "diff",
        "affectedJobCount",
        "reassessmentScope",
        "opportunityIds",
        "actor",
        "source",
        "audit",
        "history",
    ):
        assert contract_field in EDITOR or contract_field in API
    assert "本人确认并应用这份提案" in EDITOR
    assert "一键撤销至第" in EDITOR
    assert "preferenceFingerprint: string" in TYPES
    assert "preferenceVersion: number" in TYPES
    assert "factFingerprint: string" in TYPES
    assert "snapshot.profile.factFingerprint" in EDITOR
    assert "factFingerprint" in API


def test_common_preferences_are_clickable_and_internal_metadata_is_secondary() -> None:
    assert "CandidatePreferenceChoiceField" in EDITOR
    assert "CandidatePreferenceLocationField" in EDITOR
    assert "candidateDivisionChildren" in EDITOR
    assert "candidateDivisionEntry" in EDITOR
    assert "PREFERENCE_LOCATION_TREE" not in EDITOR
    assert "全国 34 个省级行政区" in CATALOG
    assert "当前方案 · 第" in EDITOR
    assert "版本号用于防止其他修改覆盖" in EDITOR
    assert "<summary>记录详情</summary>" in EDITOR
    assert "Codex MCP" not in EDITOR
    assert "智能助手提议" in EDITOR


def test_editor_keeps_loading_error_empty_keyboard_density_and_responsive_states() -> None:
    assert 'role="status"' in EDITOR
    assert 'role="alert"' in EDITOR
    assert "尚无偏好历史" in EDITOR
    assert 'role="tablist"' in EDITOR
    assert 'role="tabpanel"' in EDITOR
    assert ".preference-drawer" in STYLES
    assert ".preference-editor-state" in STYLES
    assert ".preference-diff-list" in STYLES
    assert "@media (max-width: 1180px)" in STYLES
    assert "@media (max-width: 760px)" in STYLES
    assert ':root[data-density="compact"]' in STYLES
    assert ":focus-visible" in STYLES
