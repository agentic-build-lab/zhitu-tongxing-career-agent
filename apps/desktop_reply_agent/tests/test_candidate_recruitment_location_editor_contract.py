from __future__ import annotations

import json
import re
from pathlib import Path


FRONTEND_SOURCE = Path(__file__).resolve().parents[1] / "web_frontend" / "src"
APP = (FRONTEND_SOURCE / "app.tsx").read_text(encoding="utf-8")
API = (FRONTEND_SOURCE / "api.ts").read_text(encoding="utf-8")
WORKSPACE_TYPES = (FRONTEND_SOURCE / "types.ts").read_text(encoding="utf-8")
EDITOR = (
    FRONTEND_SOURCE / "components" / "candidate_recruitment_location_editor.tsx"
).read_text(encoding="utf-8")
PRIVATE_DRAWER = (
    FRONTEND_SOURCE / "components" / "candidate_private_location_drawer.tsx"
).read_text(encoding="utf-8")
CATALOG = (FRONTEND_SOURCE / "candidate_division_catalog.ts").read_text(encoding="utf-8")
PCA_DATA = json.loads(
    (FRONTEND_SOURCE / "data" / "china_pca_2023.json").read_text(encoding="utf-8")
)
DEMO = (FRONTEND_SOURCE / "candidate_location_demo.ts").read_text(encoding="utf-8")
STYLES = (FRONTEND_SOURCE / "styles.css").read_text(encoding="utf-8")


def _interface_block(name: str) -> str:
    match = re.search(rf"export interface {name} \{{(.*?)\n\}}", API, re.DOTALL)
    assert match, name
    return match.group(1)


def test_strategy_page_mounts_adjacent_recruitment_location_editor() -> None:
    assert "CandidateRecruitmentLocationEditor" in APP
    assert "opportunities={snapshot.opportunities}" in APP
    assert "live={live}" in APP
    assert APP.index("<CandidatePreferenceEditor") < APP.index(
        "<CandidateRecruitmentLocationEditor"
    )


def test_recruitment_process_contract_preserves_unknown_states() -> None:
    dto = _interface_block("CandidateRecruitmentProcessPreference")
    assert "acceptsWrittenTest: boolean | null" in dto
    assert '| "unknown"' in API
    assert 'useState<boolean | null>(null)' in EDITOR
    assert 'useState<CandidateOnsiteTravelWillingness>("unknown")' in EDITOR
    assert '<option value="unknown">尚未设置</option>' in EDITOR
    assert "acceptsWrittenTest === true" in EDITOR
    for field in (
        "interviewModes",
        "maxInterviewRounds",
        "writtenTestTypes",
        "takeHomeMaxMinutes",
        "onsiteTravelWillingness",
    ):
        assert field in dto
        assert field in EDITOR


def test_interview_auto_scheduling_policy_is_user_editable_and_bounded() -> None:
    dto = _interface_block("CandidateRecruitmentProcessPreference")
    input_dto = _interface_block("CandidateRecruitmentProcessPreferenceInput")
    for field in (
        "interviewAutoSchedulingEnabled",
        "interviewTimezone",
        "interviewAvailabilityWindows",
        "interviewPreferredTimePeriods",
        "interviewDefaultDurationMinutes",
        "interviewMinimumGapMinutes",
        "interviewMaxPerDay",
        "separateOnsiteLocationsByDay",
    ):
        assert field in dto
        assert field in input_dto
        assert field in EDITOR
    assert 'useState("08:00")' in EDITOR
    assert 'useState("22:00")' in EDITOR
    assert 'interviewTimezone: "Asia/Shanghai"' in EDITOR
    assert "开启，按本策略错峰" in EDITOR
    assert "不同现场地点尽量分天" in EDITOR
    assert "系统不会自动扩大这个范围" in EDITOR


def test_commute_contract_keeps_nullable_onsite_days_and_integer_weight() -> None:
    dto = _interface_block("CandidateCommutePreference")
    input_dto = _interface_block("CandidateCommutePreferenceInput")
    assert "onsiteDaysPerWeek: number | null" in dto
    assert "onsiteDaysPerWeek: number | null" in input_dto
    assert 'useState<number | null>(null)' in EDITOR
    assert 'value={onsiteDaysPerWeek ?? ""}' in EDITOR
    assert 'event.target.value === "" ? null' in EDITOR
    assert '<option value="0">全远程</option>' in EDITOR
    assert "commuteWeight: 25" in DEMO
    assert "commuteWeight: Math.round" in API
    assert "commuteWeight: Math.round" in EDITOR
    assert "commuteWeight: 0.25" not in DEMO + EDITOR


def test_beijing_catalog_has_all_16_official_districts_and_versioned_sources() -> None:
    beijing = next(item for item in PCA_DATA if item["code"] == "11")
    district_codes = {
        area["code"]
        for city in beijing["children"]
        for area in city["children"]
    }
    assert district_codes == {
        "110101",
        "110102",
        "110105",
        "110106",
        "110107",
        "110108",
        "110109",
        "110111",
        "110112",
        "110113",
        "110114",
        "110115",
        "110116",
        "110117",
        "110118",
        "110119",
    }
    division_ref = _interface_block("AdministrativeDivisionRef")
    assert "catalogSource?: string" in division_ref
    assert "catalogAsOf?: string" in division_ref
    assert "CANDIDATE_DIVISION_CATALOG_METADATA.sourceUrl" in CATALOG
    assert "CANDIDATE_DIVISION_CATALOG_METADATA.asOf" in CATALOG
    assert 'asOf: "2023-06-30"' in CATALOG
    assert "regionSearchMatches" in EDITOR
    assert "搜索省、市或区县" in EDITOR
    assert "manual_unknown" not in EDITOR
    assert "...refs" in EDITOR  # complete refs, including source metadata, cross the public API
    assert "省级" in EDITOR and "市级" in EDITOR and "区县" in EDITOR
    assert "candidateDivisionChildren" in EDITOR


def test_shared_catalog_has_all_province_level_choices_and_national_city_area_coverage() -> None:
    assert len(PCA_DATA) == 31
    assert '["71", "710000", "台湾省"]' in CATALOG
    assert '["81", "810000", "香港特别行政区"]' in CATALOG
    assert '["82", "820000", "澳门特别行政区"]' in CATALOG
    shandong = next(item for item in PCA_DATA if item["code"] == "37")
    jinan = next(item for item in shandong["children"] if item["code"] == "3701")
    jinan_area_codes = {item["code"] for item in jinan["children"]}
    assert jinan_area_codes == {
        "370102", "370103", "370104", "370105", "370112", "370113",
        "370114", "370115", "370116", "370117", "370124", "370126",
        "370176",
    }
    assert sum(len(item["children"]) for item in PCA_DATA) == 342
    assert sum(
        len(city["children"])
        for province in PCA_DATA
        for city in province["children"]
    ) == 3056
    assert "全国 34 个省级行政区" in CATALOG
    assert "内地 342 个市级目录、3056 个区县级目录" in CATALOG


def test_live_rest_surface_is_real_and_uses_cas_fields() -> None:
    for route in (
        '"/api/profile/location_preferences"',
        '"/api/profile/recruitment_process_preference"',
        '"/api/profile/commute_preference"',
        '"/api/profile/location_anchors"',
        '"/api/profile/preferred_regions"',
        '"/api/profile/location_storage_authorizations"',
        '"/api/profile/route_authorizations"',
        "/private`",
        "/private/purge`",
        "/commute_assessments`",
    ):
        assert route in API
    assert "expectedVersion" in API
    assert "expectedFingerprint" in API
    assert "loadCandidateLocationPreferences" in EDITOR
    assert "saveCandidateRecruitmentProcessPreference" in EDITOR
    assert "saveCandidateCommutePreference" in EDITOR
    assert "saveCandidateLocationAnchor" in EDITOR
    assert "saveCandidatePreferredRegion" in EDITOR
    assert "assessCandidateCommute" in EDITOR
    assert "candidateFetch(path" in API
    assert 'headers.set("X-CSRF-Token", session.csrfToken)' in API
    assert 'credentials: "same-origin"' in API


def test_exact_location_is_excluded_from_public_workspace_and_mock_contracts() -> None:
    public_anchor_input = _interface_block("CandidateLocationAnchorPublicInput")
    public_anchor = _interface_block("CandidateLocationAnchorPublic")
    forbidden = {
        "addressText",
        "stationText",
        "landmarkText",
        "coordinates",
        "latitude",
        "longitude",
    }
    for field in forbidden:
        assert field not in public_anchor_input
        assert field not in public_anchor
        assert field not in WORKSPACE_TYPES
        assert field not in DEMO
    private_request = _interface_block("CandidatePrivateLocationValueRequest")
    one_time_origin = _interface_block("CandidateOneTimeOrigin")
    assert "addressText?: string" in private_request
    assert "addressText?: string" in one_time_origin
    assert "saveCandidatePrivateLocationValue" in EDITOR
    assert "oneTimeOrigin" in EDITOR
    assert "data-sensitive-location-input" in PRIVATE_DRAWER
    assert "localStorage" not in EDITOR + PRIVATE_DRAWER + DEMO
    assert "sessionStorage" not in EDITOR + PRIVATE_DRAWER + DEMO
    assert "console." not in EDITOR + PRIVATE_DRAWER


def test_live_public_anchor_request_never_sends_private_precision() -> None:
    public_builder = re.search(
        r"const publicAnchorInput = .*?\n  };",
        EDITOR,
        re.DOTALL,
    )
    assert public_builder
    block = public_builder.group(0)
    assert 'const administrativePrecision = refs.county ? "county" : "district"' in block
    assert 'locationPrecision === "district" || locationPrecision === "county"' in block
    assert ": administrativePrecision" in block
    assert "saveCandidateLocationAnchor" in EDITOR
    assert "saveCandidatePrivateLocationValue" in EDITOR
    assert EDITOR.index("saveCandidateLocationAnchor({", EDITOR.index("confirmPrivateLocation")) < EDITOR.index(
        "saveCandidatePrivateLocationValue({", EDITOR.index("confirmPrivateLocation")
    )


def test_private_drawer_has_explicit_consent_keyboard_and_sanitized_failure() -> None:
    assert 'role="dialog"' in PRIVATE_DRAWER
    assert 'aria-modal="true"' in PRIVATE_DRAWER
    assert 'event.key === "Escape"' in PRIVATE_DRAWER
    assert 'event.key !== "Tab"' in PRIVATE_DRAWER
    assert "previouslyFocused?.focus()" in PRIVATE_DRAWER
    assert "请先确认本次私密位置的用途和保存边界" in PRIVATE_DRAWER
    assert "try {" in PRIVATE_DRAWER and "} catch {" in PRIVATE_DRAWER
    assert "本次私密位置操作未完成" in PRIVATE_DRAWER
    assert "await onConfirm" in PRIVATE_DRAWER
    assert PRIVATE_DRAWER.index("await onConfirm") < PRIVATE_DRAWER.index(
        'setPrivateText("")'
    )
    assert "upstream error" in PRIVATE_DRAWER
    assert "${privateText}" not in PRIVATE_DRAWER  # private value is never interpolated


def test_two_authorizations_show_provider_precision_purpose_time_and_revoke() -> None:
    for copy in (
        "本地保存授权",
        "路线提供方授权",
        "提供方",
        "精度",
        "用途",
        "时间",
        "撤销并清除私密值",
        "撤销路线授权",
        "一次性起点不长期保存",
    ):
        assert copy in EDITOR
    assert "grantCandidateLocationStorageAuthorization" in EDITOR
    assert "revokeCandidateLocationStorageAuthorization" in EDITOR
    assert "grantCandidateRouteAuthorization" in EDITOR
    assert "revokeCandidateRouteAuthorization" in EDITOR


def test_non_route_degradation_never_renders_fake_minutes() -> None:
    assert 'assessment.state === "route" && assessment.oneWayMinutesRange' in EDITOR
    assert 'assessment.state === "straight_line" && assessment.straightLineKm !== null' in EDITOR
    assert "直线距离不是道路距离" in EDITOR
    assert "仅行政区级匹配，通勤时长未知" in EDITOR
    assert "通勤未知" in EDITOR
    assert "不会展示或承诺通勤分钟数" in EDITOR
    assert "oneWayMinutesRange: null" in DEMO
    assert "providerCapabilities: []" in DEMO


def test_saved_route_origin_is_explicit_and_one_time_origin_stays_separate() -> None:
    assessment_request = _interface_block("CandidateCommuteAssessmentRequest")
    assert "useSavedOrigin?: boolean" in assessment_request
    assert "anchorId?: string" in assessment_request
    assert "oneTimeOrigin?: CandidateOneTimeOrigin" in assessment_request
    assert "selectedSavedAnchor.anchorId" in EDITOR
    assert "anchorId: selectedSavedAnchor.anchorId" in EDITOR
    assert "一次性起点（不长期保存）" in EDITOR
    assert "已有私密值" in EDITOR and "仅行政区" in EDITOR
    assert "item.label" in EDITOR


def test_loading_error_empty_keyboard_responsive_and_privacy_states_exist() -> None:
    assert 'role="status"' in EDITOR
    assert 'role="alert"' in EDITOR
    assert "空：尚未保存位置" in EDITOR
    assert "暂无岗位" in EDITOR
    assert 'role="tablist"' in EDITOR
    assert 'role="tabpanel"' in EDITOR
    assert "ArrowLeft" in EDITOR and "ArrowRight" in EDITOR
    assert ".candidate-recruitment-location" in STYLES
    assert ".private-location-drawer" in STYLES
    assert "@media (max-width: 1120px)" in STYLES
    assert "@media (max-width: 760px)" in STYLES
    assert "@media (prefers-reduced-motion: reduce)" in STYLES
    assert ":focus-visible" in STYLES
