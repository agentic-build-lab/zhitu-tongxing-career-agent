from __future__ import annotations

import inspect

import pytest

from desktop_reply_agent.offer_decision_tab import (
    CLAIM_TYPE_LABELS,
    OFFER_VERSION_CONFIRMATION,
    SOURCE_TYPE_LABELS,
    TERM_LABELS,
    OfferDecisionTab,
    allowed_source_labels,
    build_preferences,
    build_scenario_payload,
    build_term_claim,
    format_comparison_result,
    format_metric,
    offer_version_action_state,
    parse_term_value,
    percent_to_bps,
    yuan_to_minor,
)
from desktop_reply_agent.offer_models import (
    OFFER_TERM_CODES,
    OfferClaimType,
    OfferMetric,
    OfferPackage,
    OfferVersion,
    OfferVersionStatus,
)


class _FakeVariable:
    def __init__(self, value: object = "") -> None:
        self.value = value

    def get(self) -> object:
        return self.value

    def set(self, value: object) -> None:
        self.value = value


class _FakeText:
    def __init__(self, content: str, state: str = "normal") -> None:
        self.content = content
        self.state = state

    def configure(self, **kwargs: object) -> None:
        if "state" in kwargs:
            self.state = str(kwargs["state"])

    def delete(self, _start: str, _end: object) -> None:
        self.content = ""

    def insert(self, _start: str, content: str) -> None:
        self.content = content


class _FakeCombo:
    def __init__(self) -> None:
        self.values: object = ()

    def configure(self, **kwargs: object) -> None:
        if "values" in kwargs:
            self.values = kwargs["values"]


class _FakeTree:
    def __init__(self, items: list[str]) -> None:
        self.items = list(items)

    def get_children(self) -> tuple[str, ...]:
        return tuple(self.items)

    def delete(self, item: str) -> None:
        self.items.remove(item)


def _context_editor_stub() -> OfferDecisionTab:
    tab = OfferDecisionTab.__new__(OfferDecisionTab)
    tab._active_context_key = ("job_a", "offer_a", "version_a")
    tab.source_label_variable = _FakeVariable("Offer A 来源")
    tab.term_variable = _FakeVariable("基础薪资（元）")
    tab.term_value_variable = _FakeVariable("25000")
    tab.claim_type_variable = _FakeVariable("HR 书面或口头说明")
    tab.source_type_variable = _FakeVariable("HR 书面消息")
    tab.source_reference_variable = _FakeVariable("Offer A HR消息")
    tab.confidence_variable = _FakeVariable("95")
    tab.user_reviewed_variable = _FakeVariable(True)
    tab.resolution_note_variable = _FakeVariable("Offer A 决议备注")
    tab.source_type_combo = _FakeCombo()
    tab.source_excerpt_text = _FakeText("Offer A 未提交摘录")
    tab.calculation_text = _FakeText("Offer A 计算结果", state="disabled")
    tab.scenario_variables = {
        key: _FakeVariable("48" if key == "working_weeks_per_year" else "Offer A 假设")
        for key in (
            "expected_weekly_hours_min",
            "working_weeks_per_year",
            "bonus_realization_percent",
        )
    }
    return tab


def test_constructor_contract_accepts_only_parent_and_repository() -> None:
    assert list(inspect.signature(OfferDecisionTab).parameters) == [
        "parent",
        "repository",
    ]


def test_all_domain_terms_have_chinese_form_labels() -> None:
    assert set(TERM_LABELS) == set(OFFER_TERM_CODES)
    assert all(label.strip() for label in TERM_LABELS.values())
    assert OFFER_VERSION_CONFIRMATION == "确认当前Offer版本"


def test_claim_and_source_mappings_prevent_provenance_mismatch() -> None:
    assert CLAIM_TYPE_LABELS["Offer/合同书面事实"] is OfferClaimType.DOCUMENT_FACT
    assert "Offer 文件" in allowed_source_labels("Offer/合同书面事实")
    assert "HR 口头说明" not in allowed_source_labels("Offer/合同书面事实")
    assert SOURCE_TYPE_LABELS["HR 书面消息"].value == "recruiter_written"


def test_money_percent_and_term_parsing_are_explicit() -> None:
    assert yuan_to_minor("12345.67") == 1_234_567
    assert yuan_to_minor("0.005") == 1
    assert percent_to_bps("80") == 8_000
    assert parse_term_value(
        "base_salary_period", "月薪", OfferClaimType.DOCUMENT_FACT
    ) == "month"
    assert parse_term_value(
        "currency", "cny", OfferClaimType.DOCUMENT_FACT
    ) == "CNY"
    assert parse_term_value(
        "base_salary_amount_minor", "25,000", OfferClaimType.UNKNOWN
    ) is None
    with pytest.raises(ValueError, match="不能超过100"):
        percent_to_bps("101")


def test_build_claim_keeps_source_and_user_review_declaration() -> None:
    claim = build_term_claim(
        offer_version_id="offer_version_1",
        term_label="基础薪资（元）",
        raw_value="25000",
        claim_type_label="Offer/合同书面事实",
        source_type_label="Offer 文件",
        source_reference="offer.pdf 第2页",
        source_excerpt="月薪 25,000 元",
        user_reviewed=True,
        confidence=95,
    )
    assert claim.value == 2_500_000
    assert claim.review_status.value == "user_confirmed"
    assert claim.source_reference == "offer.pdf 第2页"
    assert len(claim.content_hash) == 64

    with pytest.raises(ValueError, match="不匹配"):
        build_term_claim(
            offer_version_id="offer_version_1",
            term_label="基础薪资（元）",
            raw_value="25000",
            claim_type_label="Offer/合同书面事实",
            source_type_label="HR 口头说明",
            source_reference="电话记录",
            source_excerpt="",
            user_reviewed=False,
        )


def test_scenario_mapping_omits_blank_fields_and_converts_units() -> None:
    payload = build_scenario_payload(
        {
            "expected_weekly_hours_min": "45",
            "expected_weekly_hours_max": "55.5",
            "one_way_commute_minutes_min": "",
            "one_way_commute_minutes_max": "50",
            "office_days_per_week": "5",
            "working_weeks_per_year": "50",
            "bonus_realization_percent": "70",
            "equity_haircut_percent": "40",
            "monthly_commute_cost_yuan": "680.50",
        }
    )
    assert payload == {
        "expected_weekly_hours_min": 45,
        "expected_weekly_hours_max": 55.5,
        "one_way_commute_minutes_max": 50,
        "office_days_per_week": 5,
        "working_weeks_per_year": 50,
        "bonus_realization_bps": 7000,
        "equity_haircut_bps": 4000,
        "monthly_commute_cost_minor": 68_050,
    }
    assert "one_way_commute_minutes_min" not in payload


def test_preferences_require_weights_to_total_one_hundred() -> None:
    preferences = build_preferences(
        {
            "compensation_weight": "35",
            "workload_weight": "20",
            "commute_weight": "10",
            "growth_weight": "20",
            "risk_weight": "15",
            "minimum_annual_cash_yuan": "240000",
            "maximum_weekly_hours": "50",
            "maximum_one_way_commute_minutes": "60",
        }
    )
    assert preferences.minimum_annual_cash_minor == 24_000_000
    assert preferences.weights()["compensation"] == 35
    assert len(preferences.fingerprint) == 64

    with pytest.raises(ValueError, match="总和等于100"):
        build_preferences(
            {
                "compensation_weight": "50",
                "workload_weight": "20",
                "commute_weight": "10",
                "growth_weight": "20",
                "risk_weight": "10",
            }
        )


def test_confirmed_version_is_read_only_and_revision_is_explicit() -> None:
    draft = OfferVersion(
        offer_version_id="version_draft",
        offer_id="offer_1",
        version=1,
        status=OfferVersionStatus.DRAFT,
    )
    draft_state = offer_version_action_state(
        draft,
        is_current_version=False,
        has_active_draft=True,
        has_resolutions=True,
    )
    assert draft_state["edit_terms"] is True
    assert draft_state["confirm_version"] is True
    assert draft_state["create_revision"] is False

    confirmed = OfferVersion(
        offer_version_id="version_confirmed",
        offer_id="offer_1",
        version=1,
        status=OfferVersionStatus.USER_CONFIRMED,
        terms_fingerprint="a" * 64,
        confirmed_at="2026-07-14T00:00:00+00:00",
    )
    confirmed_state = offer_version_action_state(
        confirmed,
        is_current_version=True,
        has_active_draft=False,
        has_resolutions=True,
    )
    assert confirmed_state["edit_terms"] is False
    assert confirmed_state["create_revision"] is True
    assert confirmed_state["edit_scenario"] is True
    assert "不可原地修改" in str(confirmed_state["reason"])


def test_unknown_metric_never_formats_as_zero() -> None:
    metric = OfferMetric(
        code="annual_work_hours_range",
        state="unknown",
        unit="hours",
        missing_inputs=("expected_weekly_hours_max",),
    )
    rendered = format_metric(metric)
    assert rendered == "未知（缺少：预计每周工时上限）"
    assert "0" not in rendered


def test_partial_comparison_refuses_fake_ranking() -> None:
    rendered = format_comparison_result(
        {
            "rankingState": "partial",
            "ranking": [],
            "sameCurrency": True,
            "items": [
                {
                    "offerVersionId": "version_a",
                    "scoreRange": {"min": 18.0, "max": 83.0},
                    "overallScore": None,
                    "unknownWeight": 65,
                    "criticalUnknowns": ["variable_bonus_max_minor"],
                }
            ],
        },
        version_labels={"version_a": "示例公司｜自动化工程师"},
    )
    assert "不生成虚假的确定排序" in rendered
    assert "可能区间：18.0–83.0" in rendered
    assert "浮动奖金上限（元）" in rendered
    assert "未知值按 0 处理：否" in rendered


def test_context_change_clears_offer_a_unsaved_editor_state() -> None:
    tab = _context_editor_stub()

    changed = tab._activate_offer_context(("job_b", "offer_b", "version_b"))

    assert changed is True
    assert tab.source_label_variable.get() == "用户录入"
    assert tab.term_variable.get() == next(iter(TERM_LABELS.values()))
    assert tab.term_value_variable.get() == ""
    assert tab.claim_type_variable.get() == next(iter(CLAIM_TYPE_LABELS))
    assert tab.source_type_variable.get() == "Offer 文件"
    assert tab.source_reference_variable.get() == ""
    assert tab.confidence_variable.get() == "80"
    assert tab.user_reviewed_variable.get() is False
    assert tab.resolution_note_variable.get() == ""
    assert tab.source_excerpt_text.content == ""
    assert tab.calculation_text.content == ""
    assert tab.calculation_text.state == "disabled"
    assert tab.scenario_variables["expected_weekly_hours_min"].get() == ""
    assert tab.scenario_variables["bonus_realization_percent"].get() == ""
    assert tab.scenario_variables["working_weeks_per_year"].get() == "52"

    # A normal refresh of the same Offer/version must not erase work that the
    # user has started for the current context.
    tab.term_value_variable.set("Offer B 尚未提交")
    tab.source_excerpt_text.content = "Offer B 摘录"
    unchanged = tab._activate_offer_context(("job_b", "offer_b", "version_b"))
    assert unchanged is False
    assert tab.term_value_variable.get() == "Offer B 尚未提交"
    assert tab.source_excerpt_text.content == "Offer B 摘录"


def test_refresh_versions_activates_new_offer_before_reloading_ledger() -> None:
    tab = _context_editor_stub()
    version_b = OfferVersion(
        offer_version_id="version_b",
        offer_id="offer_b",
        version=1,
        status=OfferVersionStatus.DRAFT,
    )
    tab.current_package = OfferPackage(
        offer_id="offer_b",
        opportunity_id="job_b",
    )
    tab.current_version = OfferVersion(
        offer_version_id="version_a",
        offer_id="offer_a",
        version=1,
        status=OfferVersionStatus.DRAFT,
    )

    class _Repository:
        @staticmethod
        def list_versions(offer_id: str) -> list[OfferVersion]:
            assert offer_id == "offer_b"
            return [version_b]

    tab.repository = _Repository()
    tab.opportunity_variable = _FakeVariable("")
    tab._opportunity_by_label = {}
    tab.version_variable = _FakeVariable("Offer A version")
    tab.version_combo = _FakeCombo()
    tab.claim_tree = _FakeTree(["offer_a_claim"])
    tab._claim_by_item = {"offer_a_claim": object()}
    refresh_calls: list[str] = []
    tab._refresh_claims_and_state = lambda: refresh_calls.append("reloaded")

    tab._refresh_versions(preferred_version_id="version_b")

    assert tab.current_version == version_b
    assert tab._active_context_key == ("job_b", "offer_b", "version_b")
    assert tab.claim_tree.get_children() == ()
    assert tab._claim_by_item == {}
    assert tab.term_value_variable.get() == ""
    assert tab.source_reference_variable.get() == ""
    assert tab.source_excerpt_text.content == ""
    assert tab.resolution_note_variable.get() == ""
    assert tab.calculation_text.content == ""
    assert refresh_calls == ["reloaded"]


def test_version_combobox_event_clears_old_draft_before_loading_new_version() -> None:
    tab = _context_editor_stub()
    version_a = OfferVersion(
        offer_version_id="version_a",
        offer_id="offer_shared",
        version=1,
        status=OfferVersionStatus.DRAFT,
    )
    version_b = OfferVersion(
        offer_version_id="version_b",
        offer_id="offer_shared",
        version=2,
        status=OfferVersionStatus.DRAFT,
    )
    tab.current_package = OfferPackage(
        offer_id="offer_shared",
        opportunity_id="job_shared",
    )
    tab.current_version = version_a
    tab._active_context_key = ("job_shared", "offer_shared", "version_a")
    tab._opportunity_by_label = {}
    tab.opportunity_variable = _FakeVariable("")
    tab.version_variable = _FakeVariable("选择版本 B")
    tab._version_by_label = {"选择版本 B": version_b}
    reload_snapshots: list[tuple[str, str, str, str, str]] = []

    def record_reload() -> None:
        assert tab.current_version is not None
        reload_snapshots.append(
            (
                tab.current_version.offer_version_id,
                str(tab.term_value_variable.get()),
                str(tab.resolution_note_variable.get()),
                str(tab.scenario_variables["expected_weekly_hours_min"].get()),
                tab.calculation_text.content,
            )
        )

    tab._refresh_claims_and_state = record_reload

    tab._on_version_selected(object())

    assert tab.current_version == version_b
    assert tab._active_context_key == ("job_shared", "offer_shared", "version_b")
    assert reload_snapshots == [("version_b", "", "", "", "")]
    assert tab.source_reference_variable.get() == ""
    assert tab.source_excerpt_text.content == ""
    assert tab.user_reviewed_variable.get() is False
