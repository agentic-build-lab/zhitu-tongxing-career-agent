from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import json
import sqlite3
import tkinter as tk
from tkinter import messagebox, simpledialog, ttk
from tkinter.scrolledtext import ScrolledText
from typing import Any, Mapping
from uuid import uuid4

from .career_models import JobOpportunity
from .offer_decision import OfferDecisionRepository, OfferDecisionService
from .offer_models import (
    MONEY_TERM_CODES,
    NUMBER_TERM_CODES,
    OfferCalculation,
    OfferClaimType,
    OfferDecisionPreferences,
    OfferMetric,
    OfferPackage,
    OfferResolutionStatus,
    OfferReviewStatus,
    OfferSourceType,
    OfferTermClaim,
    OfferTermResolution,
    OfferVersion,
    OfferVersionStatus,
)


OFFER_VERSION_CONFIRMATION = "确认当前Offer版本"

TERM_LABELS: dict[str, str] = {
    "currency": "币种",
    "base_salary_amount_minor": "基础薪资（元）",
    "base_salary_period": "基础薪资周期",
    "guaranteed_salary_months": "保障薪资月数",
    "annual_allowance_minor": "年度固定津贴（元）",
    "signing_bonus_minor": "签字费（元）",
    "variable_bonus_min_minor": "浮动奖金下限（元）",
    "variable_bonus_max_minor": "浮动奖金上限（元）",
    "equity_annual_reference_minor": "年度股权参考值（元）",
    "work_location": "工作地点",
    "work_mode": "办公方式",
    "weekly_hours_min": "每周工时下限",
    "weekly_hours_max": "每周工时上限",
    "office_days_per_week": "每周到岗天数",
    "contract_type": "合同类型",
    "reply_deadline": "Offer 回复期限",
    "probation_duration": "试用期时长",
    "probation_salary_ratio_bps": "试用期薪资比例（%）",
    "noncompete_terms": "竞业限制",
    "role_scope": "岗位职责与边界",
    "team_and_manager": "团队与汇报关系",
    "promotion_path": "晋升与成长路径",
}
TERM_CODES_BY_LABEL = {label: code for code, label in TERM_LABELS.items()}

CLAIM_TYPE_LABELS = {
    "Offer/合同书面事实": OfferClaimType.DOCUMENT_FACT,
    "HR 书面或口头说明": OfferClaimType.RECRUITER_REPORTED,
    "当前未知": OfferClaimType.UNKNOWN,
}
SOURCE_TYPE_LABELS = {
    "Offer 文件": OfferSourceType.OFFER_DOCUMENT,
    "劳动合同": OfferSourceType.CONTRACT_DOCUMENT,
    "HR 书面消息": OfferSourceType.RECRUITER_WRITTEN,
    "HR 口头说明": OfferSourceType.RECRUITER_VERBAL,
    "人工核对记录": OfferSourceType.MANUAL,
}
REVIEW_STATUS_LABELS = {
    OfferReviewStatus.UNREVIEWED.value: "待复核",
    OfferReviewStatus.USER_CONFIRMED.value: "用户已复核",
    OfferReviewStatus.REJECTED.value: "已驳回",
}
RESOLUTION_STATUS_LABELS = {
    OfferResolutionStatus.CONFIRMED.value: "已确认",
    OfferResolutionStatus.UNKNOWN.value: "未知",
    OfferResolutionStatus.CONFLICT.value: "冲突",
}
VERSION_STATUS_LABELS = {
    OfferVersionStatus.DRAFT.value: "草稿",
    OfferVersionStatus.USER_CONFIRMED.value: "已确认",
    OfferVersionStatus.SUPERSEDED.value: "已取代",
}

PERIOD_LABELS = {"月薪": "month", "年薪": "year"}
PERIOD_VALUES_TO_LABEL = {value: label for label, value in PERIOD_LABELS.items()}

SCENARIO_FIELD_SPECS = {
    "expected_weekly_hours_min": ("预计每周工时下限", "number"),
    "expected_weekly_hours_max": ("预计每周工时上限", "number"),
    "one_way_commute_minutes_min": ("单程通勤分钟下限", "number"),
    "one_way_commute_minutes_max": ("单程通勤分钟上限", "number"),
    "office_days_per_week": ("每周到岗天数", "number"),
    "working_weeks_per_year": ("每年工作周数", "number"),
    "bonus_realization_percent": ("奖金兑现率（%）", "percent"),
    "equity_haircut_percent": ("股权折价率（%）", "percent"),
    "monthly_commute_cost_yuan": ("每月通勤成本（元）", "money"),
}

PREFERENCE_FIELD_SPECS = {
    "compensation_weight": "薪酬权重",
    "workload_weight": "工时权重",
    "commute_weight": "通勤权重",
    "growth_weight": "成长权重",
    "risk_weight": "风险权重",
    "minimum_annual_cash_yuan": "最低年现金（元）",
    "maximum_weekly_hours": "每周工时上限",
    "maximum_one_way_commute_minutes": "单程通勤上限（分钟）",
}

MISSING_TERM_LABELS = {
    **TERM_LABELS,
    "expected_weekly_hours_min": "预计每周工时下限",
    "expected_weekly_hours_max": "预计每周工时上限",
    "one_way_commute_minutes_min": "单程通勤分钟下限",
    "one_way_commute_minutes_max": "单程通勤分钟上限",
    "working_weeks_per_year": "每年工作周数",
    "monthly_commute_cost_minor": "每月通勤成本",
    "bonus_realization_bps": "奖金兑现率",
    "equity_haircut_bps": "股权折价率",
}


@dataclass(frozen=True, slots=True)
class OpportunityChoice:
    opportunity_id: str
    company_name: str
    job_title: str
    city: str = ""
    salary_text: str = ""


def format_opportunity_label(opportunity: OpportunityChoice | JobOpportunity) -> str:
    city = opportunity.city.strip() or "城市待确认"
    salary = opportunity.salary_text.strip() or "薪资待确认"
    return (
        f"{opportunity.company_name}｜{opportunity.job_title}｜{city}｜{salary}"
        f"（{opportunity.opportunity_id[-8:]}）"
    )


def format_offer_label(package: OfferPackage, opportunity: OpportunityChoice | None) -> str:
    if opportunity is None:
        prefix = f"岗位 {package.opportunity_id[-8:]}"
    else:
        prefix = f"{opportunity.company_name}｜{opportunity.job_title}"
    return f"{prefix}（Offer {package.offer_id[-8:]}）"


def format_version_label(version: OfferVersion) -> str:
    status = VERSION_STATUS_LABELS.get(version.status.value, version.status.value)
    source = version.source_label.strip() or "来源待标注"
    return f"v{version.version}｜{status}｜{source}（{version.offer_version_id[-8:]}）"


def allowed_source_labels(claim_type_label: str) -> tuple[str, ...]:
    claim_type = CLAIM_TYPE_LABELS.get(claim_type_label)
    if claim_type is OfferClaimType.DOCUMENT_FACT:
        return ("Offer 文件", "劳动合同", "人工核对记录")
    if claim_type is OfferClaimType.RECRUITER_REPORTED:
        return ("HR 书面消息", "HR 口头说明", "人工核对记录")
    return ("人工核对记录",)


def _decimal(value: str, *, field_label: str) -> Decimal:
    try:
        parsed = Decimal(value.strip())
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"{field_label}必须是有效数字") from exc
    if not parsed.is_finite() or parsed < 0:
        raise ValueError(f"{field_label}必须是非负有限数字")
    return parsed


def yuan_to_minor(value: str, *, field_label: str = "金额") -> int:
    parsed = _decimal(value, field_label=field_label)
    return int((parsed * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def percent_to_bps(value: str, *, field_label: str = "比例") -> int:
    parsed = _decimal(value, field_label=field_label)
    if parsed > 100:
        raise ValueError(f"{field_label}不能超过100%")
    return int((parsed * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def parse_term_value(term_code: str, raw_value: str, claim_type: OfferClaimType) -> Any:
    if claim_type is OfferClaimType.UNKNOWN:
        return None
    value = raw_value.strip()
    if not value:
        raise ValueError(f"{TERM_LABELS.get(term_code, term_code)}不能为空")
    if term_code in MONEY_TERM_CODES:
        return yuan_to_minor(value, field_label=TERM_LABELS[term_code])
    if term_code == "probation_salary_ratio_bps":
        return percent_to_bps(value, field_label=TERM_LABELS[term_code])
    if term_code in NUMBER_TERM_CODES:
        number = _decimal(value, field_label=TERM_LABELS[term_code])
        return int(number) if number == number.to_integral() else float(number)
    if term_code == "currency":
        return value.upper()
    if term_code == "base_salary_period":
        return PERIOD_LABELS.get(value, value)
    return value


def build_term_claim(
    *,
    offer_version_id: str,
    term_label: str,
    raw_value: str,
    claim_type_label: str,
    source_type_label: str,
    source_reference: str,
    source_excerpt: str,
    user_reviewed: bool,
    confidence: int = 80,
) -> OfferTermClaim:
    term_code = TERM_CODES_BY_LABEL.get(term_label, term_label)
    if term_code not in TERM_LABELS:
        raise ValueError("请选择有效的Offer条款")
    try:
        claim_type = CLAIM_TYPE_LABELS[claim_type_label]
        source_type = SOURCE_TYPE_LABELS[source_type_label]
    except KeyError as exc:
        raise ValueError("条款类型或来源类型无效") from exc
    if source_type_label not in allowed_source_labels(claim_type_label):
        raise ValueError("当前来源类型与条款声明类型不匹配")
    claim = OfferTermClaim(
        claim_id=f"offer_claim_{uuid4().hex}",
        offer_version_id=offer_version_id.strip(),
        term_code=term_code,
        value=parse_term_value(term_code, raw_value, claim_type),
        claim_type=claim_type,
        source_type=source_type,
        source_reference=source_reference.strip(),
        source_excerpt=source_excerpt.strip(),
        confidence=int(confidence),
        review_status=(
            OfferReviewStatus.USER_CONFIRMED
            if user_reviewed
            else OfferReviewStatus.UNREVIEWED
        ),
    ).with_content_hash()
    claim.validate()
    return claim


def build_scenario_payload(values: Mapping[str, str]) -> dict[str, int | float]:
    payload: dict[str, int | float] = {}
    for form_key, (label, kind) in SCENARIO_FIELD_SPECS.items():
        raw = str(values.get(form_key, "")).strip()
        if not raw:
            continue
        if kind == "money":
            payload["monthly_commute_cost_minor"] = yuan_to_minor(raw, field_label=label)
        elif kind == "percent":
            target = (
                "bonus_realization_bps"
                if form_key == "bonus_realization_percent"
                else "equity_haircut_bps"
            )
            payload[target] = percent_to_bps(raw, field_label=label)
        else:
            number = _decimal(raw, field_label=label)
            payload[form_key] = (
                int(number) if number == number.to_integral() else float(number)
            )
    return payload


def build_preferences(
    values: Mapping[str, str],
    *,
    profile_id: str = "primary",
) -> OfferDecisionPreferences:
    def integer(key: str) -> int:
        raw = str(values.get(key, "")).strip() or "0"
        number = _decimal(raw, field_label=PREFERENCE_FIELD_SPECS[key])
        if number != number.to_integral():
            raise ValueError(f"{PREFERENCE_FIELD_SPECS[key]}必须是整数")
        return int(number)

    def number(key: str) -> float:
        raw = str(values.get(key, "")).strip() or "0"
        return float(_decimal(raw, field_label=PREFERENCE_FIELD_SPECS[key]))

    minimum_cash = str(values.get("minimum_annual_cash_yuan", "")).strip()
    preferences = OfferDecisionPreferences(
        preference_id=f"offer_pref_{uuid4().hex}",
        profile_id=profile_id.strip() or "primary",
        compensation_weight=integer("compensation_weight"),
        workload_weight=integer("workload_weight"),
        commute_weight=integer("commute_weight"),
        growth_weight=integer("growth_weight"),
        risk_weight=integer("risk_weight"),
        minimum_annual_cash_minor=(
            yuan_to_minor(minimum_cash, field_label="最低年现金")
            if minimum_cash
            else 0
        ),
        maximum_weekly_hours=number("maximum_weekly_hours"),
        maximum_one_way_commute_minutes=number(
            "maximum_one_way_commute_minutes"
        ),
    ).with_fingerprint()
    preferences.validate()
    return preferences


def offer_version_action_state(
    version: OfferVersion | None,
    *,
    is_current_version: bool,
    has_active_draft: bool,
    has_resolutions: bool,
) -> dict[str, bool | str]:
    if version is None:
        return {
            "edit_terms": False,
            "confirm_version": False,
            "create_revision": False,
            "edit_scenario": False,
            "calculate": False,
            "reason": "请选择 Offer 版本",
        }
    is_draft = version.status is OfferVersionStatus.DRAFT
    is_confirmed = version.status is OfferVersionStatus.USER_CONFIRMED
    return {
        "edit_terms": is_draft,
        "confirm_version": is_draft and has_resolutions,
        "create_revision": is_confirmed and is_current_version and not has_active_draft,
        "edit_scenario": is_confirmed,
        "calculate": is_confirmed,
        "reason": (
            "草稿可录入来源声明与条款决议"
            if is_draft
            else (
                "已确认版本只读且不可原地修改；如需修改请创建修订版"
                if is_confirmed
                else "历史版本只读"
            )
        ),
    }


def _format_number(value: Any, digits: int = 2) -> str:
    number = float(value)
    if number.is_integer():
        return f"{int(number):,}"
    return f"{number:,.{digits}f}".rstrip("0").rstrip(".")


def _format_metric_value(metric: OfferMetric, *, currency: str) -> str:
    value = metric.value
    if not isinstance(value, dict):
        return "—"
    low = value.get("min", value.get("knownMin"))
    high = value.get("max", value.get("knownMax"))
    if low is None or high is None:
        return "—"
    if "minor" in metric.unit:
        low_text = _format_number(Decimal(str(low)) / 100)
        high_text = _format_number(Decimal(str(high)) / 100)
        unit = currency or "币种待确认"
    else:
        low_text = _format_number(low)
        high_text = _format_number(high)
        unit = "小时" if metric.unit == "hours" else metric.unit
    return f"{low_text} {unit}" if low == high else f"{low_text}–{high_text} {unit}"


def format_metric(metric: OfferMetric, *, currency: str = "") -> str:
    missing = "、".join(
        MISSING_TERM_LABELS.get(code, code) for code in metric.missing_inputs
    )
    if metric.state == "unknown":
        return f"未知（缺少：{missing or '必要数据'}）"
    value = _format_metric_value(metric, currency=currency)
    if metric.state == "partial":
        return f"仅已知部分：{value}；仍缺少：{missing or '必要数据'}"
    return value


def format_calculation_summary(calculation: OfferCalculation) -> str:
    metric_labels = (
        ("annual_expected_recurring_cash_range_minor", "预计年度经常性现金"),
        ("first_year_expected_cash_range_minor", "预计首年现金"),
        ("annual_work_hours_range", "预计年度工作工时"),
        ("annual_commute_hours_range", "预计年度通勤工时"),
        ("annual_time_burden_hours_range", "预计年度总时间负担"),
        ("effective_hourly_recurring_cash_range_minor", "经常性现金有效时薪"),
        ("monthly_commute_cost_minor", "每月通勤成本"),
    )
    lines = [
        "Offer 决策计算",
        "=" * 18,
        "口径：来源事实 + 用户情景假设 → 本地确定性计算",
    ]
    for code, label in metric_labels:
        lines.append(
            f"{label}：{format_metric(calculation.metrics[code], currency=calculation.currency)}"
        )
    if calculation.missing_terms:
        missing = "、".join(
            MISSING_TERM_LABELS.get(code, code) for code in calculation.missing_terms
        )
        lines.extend(("", f"缺失项：{missing}"))
    else:
        lines.extend(("", "缺失项：无"))
    lines.extend(
        (
            "",
            "说明：未知值没有按 0 计算；部分结果不代表完整薪酬或完整时间成本。",
        )
    )
    return "\n".join(lines)


def format_comparison_result(
    result: Mapping[str, Any],
    *,
    version_labels: Mapping[str, str] | None = None,
) -> str:
    labels = version_labels or {}
    lines = ["多 Offer 比较", "=" * 16]
    if not result.get("sameCurrency", False):
        lines.append("币种不一致或缺失：薪酬维度不参与相对比较。")
    if result.get("rankingState") == "complete":
        ranking = result.get("ranking", [])
        lines.append("确定排序：" + " > ".join(labels.get(item, item) for item in ranking))
    else:
        lines.append("结论：关键维度存在未知数据，不生成虚假的确定排序。")
    for item in result.get("items", []):
        version_id = str(item.get("offerVersionId", ""))
        score_range = item.get("scoreRange", {})
        overall = item.get("overallScore")
        lines.extend(
            (
                "",
                labels.get(version_id, version_id),
                (
                    f"- 综合分：{overall}"
                    if overall is not None
                    else (
                        f"- 可能区间：{score_range.get('min', '—')}–"
                        f"{score_range.get('max', '—')}（未知权重 "
                        f"{item.get('unknownWeight', 0)}%）"
                    )
                ),
            )
        )
        unknowns = item.get("criticalUnknowns", [])
        lines.append(
            "- 关键缺失："
            + (
                "、".join(MISSING_TERM_LABELS.get(code, code) for code in unknowns)
                if unknowns
                else "无"
            )
        )
    lines.extend(("", "未知值按 0 处理：否"))
    return "\n".join(lines)


def format_term_value(claim: OfferTermClaim) -> str:
    if claim.claim_type is OfferClaimType.UNKNOWN:
        return "未知"
    if claim.term_code in MONEY_TERM_CODES:
        return f"{_format_number(Decimal(int(claim.value)) / 100)} 元"
    if claim.term_code == "probation_salary_ratio_bps":
        return f"{_format_number(Decimal(str(claim.value)) / 100)}%"
    if claim.term_code == "base_salary_period":
        return PERIOD_VALUES_TO_LABEL.get(str(claim.value), str(claim.value))
    return str(claim.value)


def load_opportunity_choices(repository: OfferDecisionRepository) -> list[OpportunityChoice]:
    connection = sqlite3.connect(repository.path, timeout=5.0)
    connection.row_factory = sqlite3.Row
    try:
        rows = connection.execute(
            "SELECT * FROM job_opportunities ORDER BY updated_at DESC, opportunity_id"
        ).fetchall()
    finally:
        connection.close()
    choices: list[OpportunityChoice] = []
    for row in rows:
        try:
            payload = json.loads(str(row["payload_json"]))
            opportunity = JobOpportunity.from_dict(payload)
            choices.append(
                OpportunityChoice(
                    opportunity_id=opportunity.opportunity_id,
                    company_name=opportunity.company_name,
                    job_title=opportunity.job_title,
                    city=opportunity.city,
                    salary_text=opportunity.salary_text,
                )
            )
        except (KeyError, TypeError, ValueError, json.JSONDecodeError):
            choices.append(
                OpportunityChoice(
                    opportunity_id=str(row["opportunity_id"]),
                    company_name=str(row["company_name"]),
                    job_title=str(row["job_title"]),
                )
            )
    return choices


class OfferDecisionTab:
    """Local-only Offer term ledger, calculation and comparison workspace."""

    def __init__(self, parent: tk.Misc, repository: OfferDecisionRepository) -> None:
        self.repository = repository
        self.service = OfferDecisionService(repository)
        self.frame = ttk.Frame(parent, padding=8)

        self._opportunity_by_label: dict[str, OpportunityChoice] = {}
        self._opportunity_by_id: dict[str, OpportunityChoice] = {}
        self._package_by_label: dict[str, OfferPackage] = {}
        self._version_by_label: dict[str, OfferVersion] = {}
        self._claim_by_item: dict[str, OfferTermClaim] = {}
        self._comparison_version_by_item: dict[str, OfferVersion] = {}
        self._comparison_selected: set[str] = set()
        self.current_package: OfferPackage | None = None
        self.current_version: OfferVersion | None = None
        self._active_context_key: tuple[str, str, str] | None = None

        self.status_variable = tk.StringVar(value="Offer 决策台已就绪")
        self.opportunity_variable = tk.StringVar()
        self.offer_variable = tk.StringVar()
        self.version_variable = tk.StringVar()
        self.source_label_variable = tk.StringVar(value="用户录入")
        self.version_state_variable = tk.StringVar(value="请选择岗位或 Offer")

        self.term_variable = tk.StringVar(value=next(iter(TERM_LABELS.values())))
        self.term_value_variable = tk.StringVar()
        self.claim_type_variable = tk.StringVar(value=next(iter(CLAIM_TYPE_LABELS)))
        self.source_type_variable = tk.StringVar(value="Offer 文件")
        self.source_reference_variable = tk.StringVar()
        self.confidence_variable = tk.StringVar(value="80")
        self.user_reviewed_variable = tk.BooleanVar(value=False)
        self.resolution_note_variable = tk.StringVar()

        self.scenario_variables = {
            key: tk.StringVar(value=("52" if key == "working_weeks_per_year" else ""))
            for key in SCENARIO_FIELD_SPECS
        }
        self.preference_variables = {
            "compensation_weight": tk.StringVar(value="30"),
            "workload_weight": tk.StringVar(value="20"),
            "commute_weight": tk.StringVar(value="10"),
            "growth_weight": tk.StringVar(value="25"),
            "risk_weight": tk.StringVar(value="15"),
            "minimum_annual_cash_yuan": tk.StringVar(value="0"),
            "maximum_weekly_hours": tk.StringVar(value="0"),
            "maximum_one_way_commute_minutes": tk.StringVar(value="0"),
        }
        self._term_edit_widgets: list[tk.Widget] = []

        self._build()
        self.refresh_all()

    def _build(self) -> None:
        boundary = ttk.LabelFrame(self.frame, text="边界与口径", padding=(10, 6))
        boundary.pack(fill=tk.X, pady=(0, 8))
        ttk.Label(
            boundary,
            text=(
                "本页只读写本地 Offer 数据，不调用模型、不打开网页、不联系 HR。"
                "来源事实、用户假设和系统计算分层保存；未知值不会按 0 参与排名。"
            ),
            foreground="#245b87",
            wraplength=1000,
        ).pack(side=tk.LEFT, fill=tk.X, expand=True)
        ttk.Label(boundary, textvariable=self.status_variable).pack(side=tk.RIGHT, padx=(12, 0))

        selection = ttk.LabelFrame(self.frame, text="岗位与 Offer 版本", padding=8)
        selection.pack(fill=tk.X, pady=(0, 8))
        ttk.Label(selection, text="岗位").grid(row=0, column=0, sticky="w")
        self.opportunity_combo = ttk.Combobox(
            selection,
            textvariable=self.opportunity_variable,
            state="readonly",
            width=50,
        )
        self.opportunity_combo.grid(row=0, column=1, sticky="ew", padx=(6, 8))
        self.opportunity_combo.bind("<<ComboboxSelected>>", self._on_opportunity_selected)
        ttk.Label(selection, text="来源说明").grid(row=0, column=2, sticky="w")
        ttk.Entry(selection, textvariable=self.source_label_variable, width=20).grid(
            row=0, column=3, sticky="ew", padx=(6, 8)
        )
        ttk.Button(selection, text="为岗位创建 Offer", command=self.create_offer).grid(
            row=0, column=4, padx=(0, 6)
        )
        ttk.Button(selection, text="刷新", command=self.refresh_all).grid(row=0, column=5)

        ttk.Label(selection, text="Offer 记录").grid(row=1, column=0, sticky="w", pady=(7, 0))
        self.offer_combo = ttk.Combobox(
            selection, textvariable=self.offer_variable, state="readonly", width=50
        )
        self.offer_combo.grid(row=1, column=1, sticky="ew", padx=(6, 8), pady=(7, 0))
        self.offer_combo.bind("<<ComboboxSelected>>", self._on_offer_selected)
        ttk.Label(selection, text="版本").grid(row=1, column=2, sticky="w", pady=(7, 0))
        self.version_combo = ttk.Combobox(
            selection, textvariable=self.version_variable, state="readonly", width=26
        )
        self.version_combo.grid(row=1, column=3, sticky="ew", padx=(6, 8), pady=(7, 0))
        self.version_combo.bind("<<ComboboxSelected>>", self._on_version_selected)
        self.revision_button = ttk.Button(
            selection, text="创建修订版", command=self.create_revision
        )
        self.revision_button.grid(row=1, column=4, padx=(0, 6), pady=(7, 0))
        self.confirm_version_button = ttk.Button(
            selection, text="确认当前版本", command=self.confirm_version
        )
        self.confirm_version_button.grid(row=1, column=5, pady=(7, 0))
        ttk.Label(selection, textvariable=self.version_state_variable).grid(
            row=2, column=0, columnspan=6, sticky="w", pady=(7, 0)
        )
        selection.columnconfigure(1, weight=2)
        selection.columnconfigure(3, weight=1)

        notebook = ttk.Notebook(self.frame)
        notebook.pack(fill=tk.BOTH, expand=True)
        terms_page = ttk.Frame(notebook, padding=8)
        scenario_page = ttk.Frame(notebook, padding=8)
        comparison_page = ttk.Frame(notebook, padding=8)
        notebook.add(terms_page, text="条款与复核")
        notebook.add(scenario_page, text="情景与计算")
        notebook.add(comparison_page, text="多 Offer 比较")
        self._build_terms_page(terms_page)
        self._build_scenario_page(scenario_page)
        self._build_comparison_page(comparison_page)

    def _build_terms_page(self, parent: ttk.Frame) -> None:
        pane = ttk.Panedwindow(parent, orient=tk.HORIZONTAL)
        pane.pack(fill=tk.BOTH, expand=True)
        form = ttk.LabelFrame(pane, text="录入可追溯声明", padding=8)
        ledger = ttk.LabelFrame(pane, text="声明与条款决议", padding=8)
        pane.add(form, weight=1)
        pane.add(ledger, weight=2)

        ttk.Label(form, text="条款").grid(row=0, column=0, sticky="w")
        term_combo = ttk.Combobox(
            form,
            textvariable=self.term_variable,
            values=list(TERM_LABELS.values()),
            state="readonly",
            width=28,
        )
        term_combo.grid(row=0, column=1, sticky="ew", pady=3)
        self._term_edit_widgets.append(term_combo)
        ttk.Label(form, text="值").grid(row=1, column=0, sticky="w")
        value_entry = ttk.Entry(form, textvariable=self.term_value_variable)
        value_entry.grid(row=1, column=1, sticky="ew", pady=3)
        self._term_edit_widgets.append(value_entry)

        ttk.Label(form, text="声明类型").grid(row=2, column=0, sticky="w")
        claim_type_combo = ttk.Combobox(
            form,
            textvariable=self.claim_type_variable,
            values=list(CLAIM_TYPE_LABELS),
            state="readonly",
        )
        claim_type_combo.grid(row=2, column=1, sticky="ew", pady=3)
        claim_type_combo.bind("<<ComboboxSelected>>", self._on_claim_type_selected)
        self._term_edit_widgets.append(claim_type_combo)

        ttk.Label(form, text="来源类型").grid(row=3, column=0, sticky="w")
        self.source_type_combo = ttk.Combobox(
            form,
            textvariable=self.source_type_variable,
            values=allowed_source_labels(self.claim_type_variable.get()),
            state="readonly",
        )
        self.source_type_combo.grid(row=3, column=1, sticky="ew", pady=3)
        self._term_edit_widgets.append(self.source_type_combo)
        ttk.Label(form, text="来源引用").grid(row=4, column=0, sticky="w")
        source_entry = ttk.Entry(form, textvariable=self.source_reference_variable)
        source_entry.grid(row=4, column=1, sticky="ew", pady=3)
        self._term_edit_widgets.append(source_entry)
        ttk.Label(form, text="例：Offer.pdf 第2页 / 2026-07-14 HR消息").grid(
            row=5, column=1, sticky="w"
        )
        ttk.Label(form, text="来源摘录").grid(row=6, column=0, sticky="nw", pady=(6, 0))
        self.source_excerpt_text = ScrolledText(form, height=5, wrap=tk.WORD)
        self.source_excerpt_text.grid(row=6, column=1, sticky="nsew", pady=(6, 0))
        self._term_edit_widgets.append(self.source_excerpt_text)
        ttk.Label(form, text="可信度").grid(row=7, column=0, sticky="w", pady=(6, 0))
        confidence_entry = ttk.Entry(form, textvariable=self.confidence_variable, width=8)
        confidence_entry.grid(row=7, column=1, sticky="w", pady=(6, 0))
        self._term_edit_widgets.append(confidence_entry)
        reviewed_check = ttk.Checkbutton(
            form,
            text="我已逐字核对该声明与来源记录一致",
            variable=self.user_reviewed_variable,
        )
        reviewed_check.grid(row=8, column=0, columnspan=2, sticky="w", pady=(7, 0))
        self._term_edit_widgets.append(reviewed_check)
        self.add_claim_button = ttk.Button(form, text="添加来源声明", command=self.add_claim)
        self.add_claim_button.grid(row=9, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        form.columnconfigure(1, weight=1)
        form.rowconfigure(6, weight=1)

        columns = ("term", "value", "type", "source", "review", "resolution")
        self.claim_tree = ttk.Treeview(ledger, columns=columns, show="headings", height=12)
        headings = {
            "term": "条款",
            "value": "值",
            "type": "声明类型",
            "source": "来源",
            "review": "复核",
            "resolution": "决议",
        }
        widths = {"term": 145, "value": 110, "type": 100, "source": 110, "review": 85, "resolution": 75}
        for code in columns:
            self.claim_tree.heading(code, text=headings[code])
            self.claim_tree.column(code, width=widths[code], anchor="w")
        self.claim_tree.pack(fill=tk.BOTH, expand=True)

        controls = ttk.Frame(ledger)
        controls.pack(fill=tk.X, pady=(8, 0))
        self.review_claim_button = ttk.Button(
            controls, text="复核选中声明", command=self.review_selected_claim
        )
        self.review_claim_button.pack(side=tk.LEFT)
        self.reject_claim_button = ttk.Button(
            controls, text="驳回选中声明", command=self.reject_selected_claim
        )
        self.reject_claim_button.pack(side=tk.LEFT, padx=(6, 0))
        self.confirm_term_button = ttk.Button(
            controls, text="确认为当前条款", command=self.confirm_selected_term
        )
        self.confirm_term_button.pack(side=tk.LEFT, padx=(12, 0))
        self.unknown_term_button = ttk.Button(
            controls, text="标记未知", command=lambda: self.resolve_selected_term("unknown")
        )
        self.unknown_term_button.pack(side=tk.LEFT, padx=(6, 0))
        self.conflict_term_button = ttk.Button(
            controls, text="标记冲突", command=lambda: self.resolve_selected_term("conflict")
        )
        self.conflict_term_button.pack(side=tk.LEFT, padx=(6, 0))
        ttk.Entry(controls, textvariable=self.resolution_note_variable).pack(
            side=tk.RIGHT, fill=tk.X, expand=True, padx=(12, 0)
        )
        ttk.Label(controls, text="决议备注").pack(side=tk.RIGHT)

    def _build_scenario_page(self, parent: ttk.Frame) -> None:
        ttk.Label(
            parent,
            text=(
                "以下内容是你的决策假设，不会覆盖 Offer 来源事实。"
                "可以针对实际通勤、工时和奖金兑现率反复建立新情景。"
            ),
            foreground="#7a4c00",
        ).pack(fill=tk.X, pady=(0, 8))
        form = ttk.LabelFrame(parent, text="用户情景假设", padding=8)
        form.pack(fill=tk.X)
        for index, (key, (label, _kind)) in enumerate(SCENARIO_FIELD_SPECS.items()):
            row = index // 3
            column = (index % 3) * 2
            ttk.Label(form, text=label).grid(row=row, column=column, sticky="w", padx=(0, 5), pady=4)
            ttk.Entry(form, textvariable=self.scenario_variables[key], width=14).grid(
                row=row, column=column + 1, sticky="ew", padx=(0, 14), pady=4
            )
            form.columnconfigure(column + 1, weight=1)
        actions = ttk.Frame(parent)
        actions.pack(fill=tk.X, pady=8)
        self.save_scenario_button = ttk.Button(
            actions, text="保存新情景并计算", command=self.save_scenario_and_calculate
        )
        self.save_scenario_button.pack(side=tk.LEFT)
        self.calculate_button = ttk.Button(
            actions, text="按当前已保存情景重算", command=self.calculate_current
        )
        self.calculate_button.pack(side=tk.LEFT, padx=(8, 0))
        self.calculation_text = ScrolledText(parent, wrap=tk.WORD, height=18, state=tk.DISABLED)
        self.calculation_text.pack(fill=tk.BOTH, expand=True)

    def _build_comparison_page(self, parent: ttk.Frame) -> None:
        pane = ttk.Panedwindow(parent, orient=tk.HORIZONTAL)
        pane.pack(fill=tk.BOTH, expand=True)
        selection = ttk.LabelFrame(pane, text="勾选已确认 Offer", padding=8)
        decision = ttk.LabelFrame(pane, text="偏好权重与比较", padding=8)
        pane.add(selection, weight=1)
        pane.add(decision, weight=2)

        columns = ("selected", "offer", "version")
        self.comparison_tree = ttk.Treeview(selection, columns=columns, show="headings", height=14)
        self.comparison_tree.heading("selected", text="选择")
        self.comparison_tree.heading("offer", text="Offer")
        self.comparison_tree.heading("version", text="版本")
        self.comparison_tree.column("selected", width=55, anchor="center")
        self.comparison_tree.column("offer", width=260, anchor="w")
        self.comparison_tree.column("version", width=70, anchor="center")
        self.comparison_tree.pack(fill=tk.BOTH, expand=True)
        self.comparison_tree.bind("<Double-1>", self._toggle_comparison_item)
        ttk.Label(selection, text="双击一行切换勾选状态").pack(anchor="w", pady=(6, 0))

        preference_form = ttk.Frame(decision)
        preference_form.pack(fill=tk.X)
        for index, (key, label) in enumerate(PREFERENCE_FIELD_SPECS.items()):
            row = index // 4
            column = (index % 4) * 2
            ttk.Label(preference_form, text=label).grid(
                row=row, column=column, sticky="w", padx=(0, 4), pady=4
            )
            ttk.Entry(
                preference_form,
                textvariable=self.preference_variables[key],
                width=9,
            ).grid(row=row, column=column + 1, sticky="ew", padx=(0, 12), pady=4)
            preference_form.columnconfigure(column + 1, weight=1)
        ttk.Label(
            decision,
            text=(
                "五项权重总和必须为 100。当前页面不调用模型，因此成长/风险若无已审计证据，"
                "会保留为未知并阻止假排名。"
            ),
            foreground="#7a4c00",
            wraplength=690,
        ).pack(fill=tk.X, pady=(7, 4))
        ttk.Button(
            decision,
            text="保存偏好并比较勾选 Offer",
            command=self.compare_selected_offers,
        ).pack(anchor="w", pady=(4, 8))
        self.comparison_text = ScrolledText(decision, wrap=tk.WORD, height=18, state=tk.DISABLED)
        self.comparison_text.pack(fill=tk.BOTH, expand=True)

    def _show_error(self, title: str, error: Exception) -> None:
        self.status_variable.set(str(error))
        messagebox.showerror(title, str(error), parent=self.frame.winfo_toplevel())

    def load(self, opportunity_id: str) -> None:
        """Select a career-center opportunity and refresh its Offer workspace."""

        self.refresh_all(opportunity_id=opportunity_id)

    def refresh_all(self, opportunity_id: str = "") -> None:
        explicit_opportunity = opportunity_id.strip()
        selected_opportunity = explicit_opportunity or (
            self._opportunity_by_label.get(self.opportunity_variable.get()).opportunity_id
            if self.opportunity_variable.get() in self._opportunity_by_label
            else ""
        )
        keep_current_offer = bool(
            self.current_package
            and (
                not explicit_opportunity
                or self.current_package.opportunity_id == explicit_opportunity
            )
        )
        selected_offer = self.current_package.offer_id if keep_current_offer else ""
        selected_version = (
            self.current_version.offer_version_id
            if keep_current_offer and self.current_version
            else ""
        )
        try:
            choices = load_opportunity_choices(self.repository)
            self._opportunity_by_id = {item.opportunity_id: item for item in choices}
            self._opportunity_by_label = {format_opportunity_label(item): item for item in choices}
            self.opportunity_combo.configure(values=list(self._opportunity_by_label))
            self._select_opportunity(selected_opportunity)
            self._refresh_offers(selected_offer, selected_version)
            self._refresh_comparison_list()
            self._load_preferences()
            self.status_variable.set("本地 Offer 数据已刷新")
        except Exception as exc:
            self._show_error("刷新 Offer 决策台失败", exc)

    def _select_opportunity(self, opportunity_id: str) -> None:
        label = next(
            (
                label
                for label, item in self._opportunity_by_label.items()
                if item.opportunity_id == opportunity_id
            ),
            "",
        )
        if not label and self._opportunity_by_label:
            label = next(iter(self._opportunity_by_label))
        self.opportunity_variable.set(label)

    def _offer_context_key(self, version_id: str = "") -> tuple[str, str, str]:
        opportunity = self._opportunity_by_label.get(self.opportunity_variable.get())
        opportunity_id = (
            self.current_package.opportunity_id
            if self.current_package is not None
            else opportunity.opportunity_id if opportunity is not None else ""
        )
        return (
            opportunity_id,
            self.current_package.offer_id if self.current_package is not None else "",
            version_id,
        )

    def _activate_offer_context(self, key: tuple[str, str, str]) -> bool:
        """Reset unsaved editor state only when the selected workspace changes."""

        if self._active_context_key == key:
            return False
        self._active_context_key = key
        self._reset_context_editor()
        return True

    def _reset_context_editor(self) -> None:
        """Prevent unsubmitted values from one Offer leaking into another."""

        default_claim_type = next(iter(CLAIM_TYPE_LABELS))
        allowed_sources = allowed_source_labels(default_claim_type)
        self.source_label_variable.set("用户录入")
        self.term_variable.set(next(iter(TERM_LABELS.values())))
        self.term_value_variable.set("")
        self.claim_type_variable.set(default_claim_type)
        self.source_type_combo.configure(values=allowed_sources)
        self.source_type_variable.set(allowed_sources[0])
        self.source_reference_variable.set("")
        self.confidence_variable.set("80")
        self.user_reviewed_variable.set(False)
        self.resolution_note_variable.set("")
        self.source_excerpt_text.configure(state=tk.NORMAL)
        self.source_excerpt_text.delete("1.0", tk.END)
        for key, variable in self.scenario_variables.items():
            variable.set("52" if key == "working_weeks_per_year" else "")
        self._set_text(self.calculation_text, "")

    def _refresh_offers(self, preferred_offer_id: str = "", preferred_version_id: str = "") -> None:
        opportunity = self._opportunity_by_label.get(self.opportunity_variable.get())
        packages = [
            package
            for package in self.repository.list_packages()
            if opportunity is not None
            and package.opportunity_id == opportunity.opportunity_id
        ]
        self._package_by_label = {
            format_offer_label(package, self._opportunity_by_id.get(package.opportunity_id)): package
            for package in packages
        }
        self.offer_combo.configure(values=list(self._package_by_label))
        selected_label = next(
            (
                label
                for label, package in self._package_by_label.items()
                if package.offer_id == preferred_offer_id
            ),
            "",
        )
        if not selected_label and self._package_by_label:
            selected_label = next(iter(self._package_by_label))
        self.offer_variable.set(selected_label)
        self.current_package = self._package_by_label.get(selected_label)
        self._refresh_versions(preferred_version_id)

    def _refresh_versions(self, preferred_version_id: str = "") -> None:
        pending_key = self._offer_context_key()
        if (
            self._active_context_key is None
            or self._active_context_key[:2] != pending_key[:2]
        ):
            # Clear the previous Offer immediately, even if loading the newly
            # selected package later fails.  This prevents stale form content
            # from remaining actionable under the new selector labels.
            self.current_version = None
            self.version_variable.set("")
            self.version_combo.configure(values=())
            for item in self.claim_tree.get_children():
                self.claim_tree.delete(item)
            self._claim_by_item.clear()
            self._activate_offer_context(pending_key)
        versions = (
            self.repository.list_versions(self.current_package.offer_id)
            if self.current_package
            else []
        )
        self._version_by_label = {format_version_label(item): item for item in versions}
        self.version_combo.configure(values=list(self._version_by_label))
        selected_label = next(
            (
                label
                for label, version in self._version_by_label.items()
                if version.offer_version_id == preferred_version_id
            ),
            "",
        )
        if not selected_label and versions:
            selected_label = format_version_label(versions[0])
        self.version_variable.set(selected_label)
        self.current_version = self._version_by_label.get(selected_label)
        self._activate_offer_context(
            self._offer_context_key(
                self.current_version.offer_version_id if self.current_version else ""
            )
        )
        self._refresh_claims_and_state()

    def _on_opportunity_selected(self, _event: object | None = None) -> None:
        opportunity = self._opportunity_by_label.get(self.opportunity_variable.get())
        package = (
            self.repository.get_package_for_opportunity(opportunity.opportunity_id)
            if opportunity
            else None
        )
        self._refresh_offers(package.offer_id if package else "")

    def _on_offer_selected(self, _event: object | None = None) -> None:
        self.current_package = self._package_by_label.get(self.offer_variable.get())
        self._refresh_versions()

    def _on_version_selected(self, _event: object | None = None) -> None:
        self.current_version = self._version_by_label.get(self.version_variable.get())
        self._activate_offer_context(
            self._offer_context_key(
                self.current_version.offer_version_id if self.current_version else ""
            )
        )
        self._refresh_claims_and_state()

    def _on_claim_type_selected(self, _event: object | None = None) -> None:
        values = allowed_source_labels(self.claim_type_variable.get())
        self.source_type_combo.configure(values=values)
        if self.source_type_variable.get() not in values:
            self.source_type_variable.set(values[0])

    def create_offer(self) -> None:
        opportunity = self._opportunity_by_label.get(self.opportunity_variable.get())
        if opportunity is None:
            messagebox.showwarning("缺少岗位", "请先选择已有岗位。", parent=self.frame)
            return
        try:
            package, version = self.repository.create_offer(
                opportunity.opportunity_id,
                source_label=self.source_label_variable.get(),
                created_by="user",
            )
            self._refresh_offers(package.offer_id, version.offer_version_id)
            self._refresh_comparison_list()
            self.status_variable.set("已创建 Offer 草稿，可开始录入来源条款")
        except Exception as exc:
            self._show_error("创建 Offer 失败", exc)

    def create_revision(self) -> None:
        if self.current_package is None:
            return
        try:
            revision = self.repository.create_revision(
                self.current_package.offer_id,
                source_label=self.source_label_variable.get(),
                created_by="user",
            )
            self._refresh_offers(self.current_package.offer_id, revision.offer_version_id)
            self.status_variable.set("已从当前已确认版本创建不可覆盖的修订草稿")
        except Exception as exc:
            self._show_error("创建修订版失败", exc)

    def add_claim(self) -> None:
        if self.current_version is None:
            return
        try:
            claim = build_term_claim(
                offer_version_id=self.current_version.offer_version_id,
                term_label=self.term_variable.get(),
                raw_value=self.term_value_variable.get(),
                claim_type_label=self.claim_type_variable.get(),
                source_type_label=self.source_type_variable.get(),
                source_reference=self.source_reference_variable.get(),
                source_excerpt=self.source_excerpt_text.get("1.0", tk.END),
                user_reviewed=self.user_reviewed_variable.get(),
                confidence=int(self.confidence_variable.get().strip()),
            )
            self.repository.add_claim(claim, actor="user")
            self._refresh_claims_and_state()
            self.status_variable.set("来源声明已保存；请明确条款决议")
        except Exception as exc:
            self._show_error("保存来源声明失败", exc)

    def _selected_claim(self) -> OfferTermClaim | None:
        selection = self.claim_tree.selection()
        return self._claim_by_item.get(selection[0]) if selection else None

    def review_selected_claim(self) -> None:
        claim = self._selected_claim()
        if claim is None:
            messagebox.showwarning("未选声明", "请选择一条来源声明。", parent=self.frame)
            return
        try:
            self.repository.review_claim(
                claim.claim_id, OfferReviewStatus.USER_CONFIRMED, actor="user"
            )
            self._refresh_claims_and_state()
        except Exception as exc:
            self._show_error("复核声明失败", exc)

    def reject_selected_claim(self) -> None:
        claim = self._selected_claim()
        if claim is None:
            return
        try:
            self.repository.review_claim(
                claim.claim_id, OfferReviewStatus.REJECTED, actor="user"
            )
            self._refresh_claims_and_state()
        except Exception as exc:
            self._show_error("驳回声明失败", exc)

    def confirm_selected_term(self) -> None:
        claim = self._selected_claim()
        if claim is None:
            messagebox.showwarning("未选声明", "请选择要确认为事实的声明。", parent=self.frame)
            return
        if self.current_version is None:
            return
        try:
            resolution = OfferTermResolution(
                offer_version_id=self.current_version.offer_version_id,
                term_code=claim.term_code,
                selected_claim_id=claim.claim_id,
                resolution_status=OfferResolutionStatus.CONFIRMED,
                user_note=self.resolution_note_variable.get().strip(),
            )
            self.repository.resolve_term(resolution, actor="user")
            self._refresh_claims_and_state()
        except Exception as exc:
            self._show_error("确认条款失败", exc)

    def resolve_selected_term(self, status: str) -> None:
        if self.current_version is None:
            return
        claim = self._selected_claim()
        term_code = (
            claim.term_code
            if claim is not None
            else TERM_CODES_BY_LABEL.get(self.term_variable.get(), "")
        )
        try:
            resolution = OfferTermResolution(
                offer_version_id=self.current_version.offer_version_id,
                term_code=term_code,
                resolution_status=OfferResolutionStatus(status),
                user_note=self.resolution_note_variable.get().strip(),
            )
            self.repository.resolve_term(resolution, actor="user")
            self._refresh_claims_and_state()
        except Exception as exc:
            self._show_error("保存条款决议失败", exc)

    def confirm_version(self) -> None:
        if self.current_version is None:
            return
        confirmation = simpledialog.askstring(
            "确认 Offer 版本",
            (
                "确认后本版本不可原地修改。未知和冲突项会继续保留。\n"
                f"请输入：{OFFER_VERSION_CONFIRMATION}"
            ),
            parent=self.frame.winfo_toplevel(),
        )
        if confirmation != OFFER_VERSION_CONFIRMATION:
            self.status_variable.set("确认短语不匹配，未确认 Offer 版本")
            return
        try:
            confirmed = self.repository.confirm_version(
                self.current_version.offer_version_id, actor="user"
            )
            assert self.current_package is not None
            self._refresh_offers(self.current_package.offer_id, confirmed.offer_version_id)
            self._refresh_comparison_list()
            self.status_variable.set("Offer 版本已确认并锁定")
        except Exception as exc:
            self._show_error("确认 Offer 版本失败", exc)

    def _refresh_claims_and_state(self) -> None:
        for item in self.claim_tree.get_children():
            self.claim_tree.delete(item)
        self._claim_by_item.clear()
        claims = (
            self.repository.list_claims(self.current_version.offer_version_id)
            if self.current_version
            else []
        )
        resolutions = {
            item.term_code: item
            for item in (
                self.repository.list_resolutions(self.current_version.offer_version_id)
                if self.current_version
                else []
            )
        }
        represented_terms: set[str] = set()
        for claim in claims:
            represented_terms.add(claim.term_code)
            resolution = resolutions.get(claim.term_code)
            resolution_text = "未决议"
            if resolution:
                resolution_text = RESOLUTION_STATUS_LABELS[resolution.resolution_status.value]
                if (
                    resolution.resolution_status is OfferResolutionStatus.CONFIRMED
                    and resolution.selected_claim_id != claim.claim_id
                ):
                    resolution_text = "其他声明已确认"
            item = self.claim_tree.insert(
                "",
                tk.END,
                values=(
                    TERM_LABELS.get(claim.term_code, claim.term_code),
                    format_term_value(claim),
                    next(
                        (label for label, value in CLAIM_TYPE_LABELS.items() if value is claim.claim_type),
                        claim.claim_type.value,
                    ),
                    next(
                        (label for label, value in SOURCE_TYPE_LABELS.items() if value is claim.source_type),
                        claim.source_type.value,
                    ),
                    REVIEW_STATUS_LABELS[claim.review_status.value],
                    resolution_text,
                ),
            )
            self._claim_by_item[item] = claim
        for term_code, resolution in resolutions.items():
            if term_code in represented_terms:
                continue
            self.claim_tree.insert(
                "",
                tk.END,
                values=(
                    TERM_LABELS.get(term_code, term_code),
                    "—",
                    "—",
                    "—",
                    "—",
                    RESOLUTION_STATUS_LABELS[resolution.resolution_status.value],
                ),
            )
        self._load_scenario()
        self._apply_action_state(bool(resolutions))

    def _apply_action_state(self, has_resolutions: bool) -> None:
        has_active_draft = bool(
            self.current_package
            and any(
                item.status is OfferVersionStatus.DRAFT
                for item in self.repository.list_versions(self.current_package.offer_id)
            )
        )
        state = offer_version_action_state(
            self.current_version,
            is_current_version=bool(
                self.current_package
                and self.current_version
                and self.current_package.current_version_id
                == self.current_version.offer_version_id
            ),
            has_active_draft=has_active_draft,
            has_resolutions=has_resolutions,
        )
        editable = tk.NORMAL if state["edit_terms"] else tk.DISABLED
        for widget in self._term_edit_widgets:
            try:
                if isinstance(widget, ttk.Combobox):
                    widget.configure(state="readonly" if state["edit_terms"] else tk.DISABLED)
                elif isinstance(widget, ScrolledText):
                    widget.configure(state=editable)
                else:
                    widget.configure(state=editable)
            except tk.TclError:
                pass
        for button in (
            self.add_claim_button,
            self.review_claim_button,
            self.reject_claim_button,
            self.confirm_term_button,
            self.unknown_term_button,
            self.conflict_term_button,
        ):
            button.configure(state=editable)
        self.confirm_version_button.configure(
            state=tk.NORMAL if state["confirm_version"] else tk.DISABLED
        )
        self.revision_button.configure(
            state=tk.NORMAL if state["create_revision"] else tk.DISABLED
        )
        self.save_scenario_button.configure(
            state=tk.NORMAL if state["edit_scenario"] else tk.DISABLED
        )
        self.calculate_button.configure(
            state=tk.NORMAL if state["calculate"] else tk.DISABLED
        )
        self.version_state_variable.set(str(state["reason"]))

    def _load_scenario(self) -> None:
        for key, variable in self.scenario_variables.items():
            variable.set("52" if key == "working_weeks_per_year" else "")
        scenario = (
            self.repository.active_scenario(self.current_version.offer_version_id)
            if self.current_version
            and self.current_version.status is OfferVersionStatus.USER_CONFIRMED
            else None
        )
        if scenario is None:
            return
        assumptions = scenario.assumptions
        for key, variable in self.scenario_variables.items():
            if key == "bonus_realization_percent":
                value = assumptions.get("bonus_realization_bps")
                variable.set("" if value is None else _format_number(Decimal(str(value)) / 100))
            elif key == "equity_haircut_percent":
                value = assumptions.get("equity_haircut_bps")
                variable.set("" if value is None else _format_number(Decimal(str(value)) / 100))
            elif key == "monthly_commute_cost_yuan":
                value = assumptions.get("monthly_commute_cost_minor")
                variable.set("" if value is None else _format_number(Decimal(str(value)) / 100))
            elif key in assumptions:
                variable.set(str(assumptions[key]))

    def save_scenario_and_calculate(self) -> None:
        if self.current_version is None:
            return
        try:
            assumptions = build_scenario_payload(
                {key: variable.get() for key, variable in self.scenario_variables.items()}
            )
            self.repository.save_scenario(
                self.current_version.offer_version_id, assumptions, actor="user"
            )
            self.calculate_current()
            self.status_variable.set("用户情景已保存，计算结果已刷新")
        except Exception as exc:
            self._show_error("保存 Offer 情景失败", exc)

    def calculate_current(self) -> None:
        if self.current_version is None:
            return
        try:
            calculation = self.service.calculate(self.current_version.offer_version_id)
            self._set_text(self.calculation_text, format_calculation_summary(calculation))
        except Exception as exc:
            self._show_error("计算 Offer 失败", exc)

    def _refresh_comparison_list(self) -> None:
        for item in self.comparison_tree.get_children():
            self.comparison_tree.delete(item)
        self._comparison_version_by_item.clear()
        valid_selected: set[str] = set()
        for package in self.repository.list_packages():
            version = (
                self.repository.get_version(package.current_version_id)
                if package.current_version_id
                else None
            )
            if version is None or version.status is not OfferVersionStatus.USER_CONFIRMED:
                continue
            if version.offer_version_id in self._comparison_selected:
                valid_selected.add(version.offer_version_id)
            label = format_offer_label(package, self._opportunity_by_id.get(package.opportunity_id))
            item = self.comparison_tree.insert(
                "",
                tk.END,
                values=(
                    "已选" if version.offer_version_id in self._comparison_selected else "未选",
                    label,
                    f"v{version.version}",
                ),
            )
            self._comparison_version_by_item[item] = version
        self._comparison_selected = valid_selected

    def _toggle_comparison_item(self, event: tk.Event[tk.Misc]) -> None:
        item = self.comparison_tree.identify_row(event.y)
        version = self._comparison_version_by_item.get(item)
        if version is None:
            return
        if version.offer_version_id in self._comparison_selected:
            self._comparison_selected.remove(version.offer_version_id)
        else:
            self._comparison_selected.add(version.offer_version_id)
        values = list(self.comparison_tree.item(item, "values"))
        values[0] = "已选" if version.offer_version_id in self._comparison_selected else "未选"
        self.comparison_tree.item(item, values=values)

    def _load_preferences(self) -> None:
        preferences = self.repository.active_preferences("primary")
        if preferences is None:
            return
        values = {
            "compensation_weight": preferences.compensation_weight,
            "workload_weight": preferences.workload_weight,
            "commute_weight": preferences.commute_weight,
            "growth_weight": preferences.growth_weight,
            "risk_weight": preferences.risk_weight,
            "minimum_annual_cash_yuan": Decimal(preferences.minimum_annual_cash_minor) / 100,
            "maximum_weekly_hours": preferences.maximum_weekly_hours,
            "maximum_one_way_commute_minutes": preferences.maximum_one_way_commute_minutes,
        }
        for key, value in values.items():
            self.preference_variables[key].set(_format_number(value))

    def compare_selected_offers(self) -> None:
        version_ids = sorted(self._comparison_selected)
        if len(version_ids) < 2:
            messagebox.showwarning(
                "Offer 数量不足",
                "请至少勾选两个已确认 Offer。",
                parent=self.frame.winfo_toplevel(),
            )
            return
        try:
            preferences = build_preferences(
                {key: variable.get() for key, variable in self.preference_variables.items()}
            )
            saved = self.repository.save_preferences(preferences, actor="user")
            result = self.service.compare(version_ids, saved)
            version_labels: dict[str, str] = {}
            for package in self.repository.list_packages():
                if package.current_version_id in version_ids:
                    version_labels[package.current_version_id] = format_offer_label(
                        package, self._opportunity_by_id.get(package.opportunity_id)
                    )
            self._set_text(
                self.comparison_text,
                format_comparison_result(result, version_labels=version_labels),
            )
            self.status_variable.set("比较偏好和结果已保存到本地")
        except Exception as exc:
            self._show_error("比较 Offer 失败", exc)

    @staticmethod
    def _set_text(widget: ScrolledText, content: str) -> None:
        widget.configure(state=tk.NORMAL)
        widget.delete("1.0", tk.END)
        widget.insert("1.0", content)
        widget.configure(state=tk.DISABLED)
