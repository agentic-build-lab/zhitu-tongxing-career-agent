from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Any


RELATIONSHIP_LABELS = {
    "direct_hire": "企业直聘",
    "headhunter": "猎头代招",
    "staffing_outsourcing": "人力资源外包",
    "labor_dispatch": "劳务派遣",
    "project_outsourcing": "项目驻场外包",
    "unknown": "用工主体待确认",
}

RELATIONSHIP_TYPES = frozenset(RELATIONSHIP_LABELS)

RELATIONSHIP_EXCLUSION_MARKERS = {
    "direct_hire": ("企业直聘",),
    "headhunter": ("猎头代招", "猎头招聘", "招聘代理"),
    "staffing_outsourcing": (
        "人力资源外包",
        "岗位外包",
        "人事外包",
        "人才外包",
        "用工外包",
    ),
    "labor_dispatch": ("劳务派遣", "派遣制"),
    "project_outsourcing": ("项目驻场外包", "项目外包", "驻场外包"),
    "unknown": ("用工主体待确认",),
}


@dataclass(frozen=True, slots=True)
class EmploymentRelationshipAssessment:
    relationship_type: str
    label: str
    confidence: int
    risk_state: str
    signals: tuple[str, ...]
    contract_entity: str = ""
    worksite_entity: str = ""

    @property
    def requires_manual_review(self) -> bool:
        return self.relationship_type in {
            "headhunter",
            "staffing_outsourcing",
            "labor_dispatch",
            "project_outsourcing",
        } or (self.relationship_type == "unknown" and bool(self.signals))

    @property
    def verification_questions(self) -> tuple[str, ...]:
        questions: list[str] = []
        if self.relationship_type != "direct_hire":
            questions.extend(
                (
                    "劳动合同具体与哪家公司签订？",
                    "社保和公积金由哪家公司缴纳？",
                    "实际工作单位、汇报对象和招聘方是否为同一家公司？",
                )
            )
        if self.relationship_type in {
            "staffing_outsourcing",
            "labor_dispatch",
            "project_outsourcing",
        }:
            questions.append("项目结束、客户更换或退场后，岗位将如何安排？")
        return tuple(questions)

    def to_dict(self) -> dict[str, object]:
        return {
            "type": self.relationship_type,
            "label": self.label,
            "confidence": self.confidence,
            "riskState": self.risk_state,
            "signals": list(self.signals),
            "contractEntity": self.contract_entity or None,
            "worksiteEntity": self.worksite_entity or None,
            "requiresManualReview": self.requires_manual_review,
            "verificationQuestions": list(self.verification_questions),
        }


def _normalized(value: object) -> str:
    return re.sub(r"\s+", "", str(value or "")).casefold()


def _unique(values: list[str]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(value for value in values if value))


def _extract_entity(text: str, patterns: tuple[str, ...]) -> str:
    for pattern in patterns:
        match = re.search(pattern, text, flags=re.IGNORECASE)
        if match is None:
            continue
        entity = re.sub(r"\s+", "", match.group("entity")).strip("：:，,。；;（）()")
        if 2 <= len(entity) <= 48:
            return entity
    return ""


def _opportunity_text(opportunity: Any) -> tuple[str, str]:
    company_name = str(getattr(opportunity, "company_name", "") or "").strip()
    parts = (
        getattr(opportunity, "job_title", ""),
        getattr(opportunity, "employment_type", ""),
        getattr(opportunity, "jd_text", ""),
        getattr(opportunity, "role_responsibilities", ""),
        getattr(opportunity, "source_title", ""),
    )
    return company_name, "\n".join(str(value or "") for value in parts)


def assess_employment_relationship(opportunity: Any) -> EmploymentRelationshipAssessment:
    """Classify the employment relationship without treating an HR role as an agency.

    Company-name markers are intentionally weak. Explicit contract, social-insurance,
    dispatch, outsourcing and worksite wording are needed for a high-confidence result.
    """

    company_name, readable_text = _opportunity_text(opportunity)
    normalized_company = _normalized(company_name)
    normalized_text = _normalized(readable_text)
    signals: list[str] = []
    scores = {
        "direct_hire": 0,
        "headhunter": 0,
        "staffing_outsourcing": 0,
        "labor_dispatch": 0,
        "project_outsourcing": 0,
    }

    dispatch_negations = (
        "非劳务派遣",
        "不是劳务派遣",
        "不属于劳务派遣",
        "不采用劳务派遣",
    )
    outsourcing_negations = (
        "非外包岗位",
        "不是外包岗位",
        "不属于外包",
        "不涉及驻场",
        "无需驻场",
        "不外派",
    )
    has_dispatch_negation = any(value in normalized_text for value in dispatch_negations)
    has_outsourcing_negation = any(value in normalized_text for value in outsourcing_negations)
    scan_text = normalized_text
    for value in (*dispatch_negations, *outsourcing_negations):
        scan_text = scan_text.replace(value, "")

    def add(category: str, weight: int, signal: str, markers: tuple[str, ...]) -> None:
        if any(marker in scan_text for marker in markers):
            scores[category] += weight
            signals.append(signal)

    add(
        "direct_hire",
        12,
        "岗位明确写明由招聘企业直接签约",
        (
            "公司直聘",
            "本公司直招",
            "本企业直招",
            "与本公司签订劳动合同",
            "与我司签订劳动合同",
            "劳动合同与本公司签订",
        ),
    )
    if has_dispatch_negation:
        scores["direct_hire"] += 4
        signals.append("岗位明确否认劳务派遣")
    if has_outsourcing_negation:
        scores["direct_hire"] += 4
        signals.append("岗位明确否认外包或驻场")

    add(
        "labor_dispatch",
        14,
        "岗位明确出现劳务派遣或派遣制",
        ("劳务派遣", "派遣制", "派遣员工", "劳务派遣工"),
    )
    add(
        "labor_dispatch",
        11,
        "劳动合同或社保由第三方承担",
        (
            "与第三方签订劳动合同",
            "第三方签订劳动合同",
            "第三方缴纳社保",
            "第三方缴纳五险一金",
            "社保由第三方缴纳",
            "合同签署方为第三方",
        ),
    )
    add(
        "labor_dispatch",
        9,
        "岗位区分派遣公司与实际用工单位",
        ("用工单位", "派遣单位", "派遣至", "派遣到"),
    )

    add(
        "staffing_outsourcing",
        12,
        "岗位明确属于人力资源或岗位外包",
        (
            "人力资源外包",
            "岗位外包",
            "人事外包",
            "人才外包",
            "用工外包",
            "招聘外包",
        ),
    )
    add(
        "staffing_outsourcing",
        9,
        "岗位明确采用第三方或外包员工用工",
        ("外包员工", "第三方用工", "第三方员工", "外包编制"),
    )

    add(
        "project_outsourcing",
        12,
        "岗位明确属于项目外包或驻场外包",
        ("项目外包", "驻场外包", "外包项目", "驻场开发", "驻场服务"),
    )
    add(
        "project_outsourcing",
        8,
        "岗位要求外派或长期在客户现场工作",
        ("外派到客户", "派驻客户", "长期驻场", "客户现场办公"),
    )
    add(
        "project_outsourcing",
        5,
        "工作地点或后续安排随客户项目变化",
        ("工作地点以客户项目为准", "项目结束后调配", "根据客户项目调配"),
    )

    add(
        "headhunter",
        12,
        "职位明确由猎头或招聘代理代招",
        ("猎头代招", "猎头顾问代招", "职位发布方为猎头", "招聘代理"),
    )
    add(
        "headhunter",
        9,
        "招聘方说明受客户委托推荐候选人",
        ("受客户委托招聘", "代客户招聘", "推荐至客户", "为客户寻访"),
    )

    agency_company_markers = (
        "人力资源",
        "劳务服务",
        "人才服务",
        "人力资源服务",
        "外包服务",
    )
    if any(marker in normalized_company for marker in agency_company_markers):
        scores["staffing_outsourcing"] += 4
        signals.append("招聘方名称具有第三方人力资源服务特征，仅作弱提示")

    contract_entity = _extract_entity(
        readable_text,
        (
            r"与(?P<entity>[^，。；;\n]{2,48}?)(?:签订|签署)(?:正式)?劳动合同",
            r"劳动合同(?:将)?与(?P<entity>[^，。；;\n]{2,48}?)(?:签订|签署)",
            r"社保(?:和公积金|及公积金)?由(?P<entity>[^，。；;\n]{2,48}?)(?:缴纳|承担)",
        ),
    )
    worksite_entity = _extract_entity(
        readable_text,
        (
            r"(?:派遣|派驻|外派)(?:至|到)?(?P<entity>[^，。；;\n]{2,48}?)(?:工作|办公|项目|任职)",
            r"在(?P<entity>[^，。；;\n]{2,48}?)(?:客户现场|项目现场)(?:工作|办公)",
        ),
    )

    if contract_entity and _normalized(contract_entity) not in {
        normalized_company,
        "本公司",
        "我司",
    }:
        scores["labor_dispatch"] += 7
        signals.append("文本中识别到可能不同于招聘方的合同签署主体")
    if worksite_entity and _normalized(worksite_entity) != normalized_company:
        scores["project_outsourcing"] += 5
        signals.append("文本中识别到可能不同于招聘方的实际工作单位")

    priority = {
        "labor_dispatch": 5,
        "staffing_outsourcing": 4,
        "project_outsourcing": 3,
        "headhunter": 2,
        "direct_hire": 1,
    }
    winner = max(scores, key=lambda key: (scores[key], priority[key]))
    winning_score = scores[winner]
    explicit_direct = scores["direct_hire"] >= 12
    strongest_third_party = max(
        scores["labor_dispatch"],
        scores["staffing_outsourcing"],
        scores["project_outsourcing"],
        scores["headhunter"],
    )
    if explicit_direct and strongest_third_party < 8:
        winner = "direct_hire"
        winning_score = scores[winner]
    elif winning_score < 8:
        winner = "unknown"

    if winner == "unknown":
        confidence = 35 if signals else 0
        risk_state = "review" if signals else "unknown"
    else:
        confidence = min(98, 62 + winning_score * 2)
        risk_state = (
            "clear"
            if winner == "direct_hire"
            else "high"
            if winner in {"labor_dispatch", "staffing_outsourcing"}
            else "review"
        )

    return EmploymentRelationshipAssessment(
        relationship_type=winner,
        label=RELATIONSHIP_LABELS[winner],
        confidence=confidence,
        risk_state=risk_state,
        signals=_unique(signals)[:8],
        contract_entity=contract_entity[:80],
        worksite_entity=worksite_entity[:80],
    )


def refresh_employment_relationship(opportunity: Any) -> EmploymentRelationshipAssessment:
    assessment = assess_employment_relationship(opportunity)
    opportunity.hiring_relationship_type = assessment.relationship_type
    opportunity.hiring_relationship_confidence = assessment.confidence
    opportunity.hiring_relationship_signals = list(assessment.signals)
    opportunity.contract_entity_text = assessment.contract_entity
    opportunity.worksite_entity_text = assessment.worksite_entity
    return assessment


def relationship_is_excluded(
    assessment: EmploymentRelationshipAssessment,
    exclusions: list[str] | tuple[str, ...],
) -> bool:
    normalized_exclusions = {_normalized(value) for value in exclusions if str(value).strip()}
    return any(
        _normalized(marker) in normalized_exclusions
        for marker in RELATIONSHIP_EXCLUSION_MARKERS[assessment.relationship_type]
    )
