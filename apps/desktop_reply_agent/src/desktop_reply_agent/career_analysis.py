from __future__ import annotations

from datetime import date
import re

from .career_models import (
    CandidateProfile,
    CareerScoringSettings,
    JobOpportunity,
    OpportunityAssessment,
)
from .career_preference_signals import (
    matched_industry_preferences,
    salary_preference_match,
    work_scenario_match,
)
from .career_strategy import effective_scoring_settings, profile_evidence_strength
from .candidate_evidence_maturity import (
    CONFIRMED_CLAIM_EVIDENCE_MATURITY,
    PROFILE_DECLARATION_EVIDENCE_MATURITY,
    confirmed_claim_evidence_maturity,
)
from .employment_relationship import (
    assess_employment_relationship,
    relationship_is_excluded,
)
from .requirement_skill_groups import (
    alternative_group_label,
    find_alternative_skill_groups,
)


COMMON_SKILLS = (
    "Python", "Java", "C++", "C#", "JavaScript", "TypeScript", "Go", "Rust",
    "SQL", "Linux", "Git", "Docker", "Kubernetes", "Redis", "MySQL", "PostgreSQL",
    "PyTorch", "TensorFlow", "Scikit-learn", "机器学习", "深度学习", "大模型", "LLM", "RAG",
    "Agent", "Agent框架", "LangChain", "LangGraph", "LlamaIndex", "AutoGen", "Dify",
    "向量数据库", "Tool Calling", "MCP", "模型微调", "LLM评测", "API集成",
    "Python异步", "FastAPI", "Flask", "Django", "数据分析", "数据结构", "算法",
    "自动控制", "控制算法", "MATLAB", "Simulink", "ROS", "强化学习", "计算机视觉",
    "OpenCV", "NLP", "自然语言处理", "量化", "回测", "Excel", "Power BI",
)

QUICK_LEARN_SKILLS = {
    "git", "docker", "linux", "sql", "mysql", "postgresql", "redis", "fastapi",
    "flask", "excel", "power bi", "langchain", "langgraph", "llamaindex",
    "autogen", "dify", "agent", "agent框架", "rag", "向量数据库",
    "toolcalling", "mcp", "api集成", "python异步", "opencv",
}

GROWTH_TERMS = (
    "人工智能", "ai", "大模型", "llm", "机器人", "自动驾驶", "智能驾驶", "量化",
    "新能源", "工业软件", "芯片", "云计算", "安全", "出海", "核心研发",
)

HIGH_COMPETITION_TERMS = (
    "博士", "985", "211", "顶会", "acm", "算法竞赛", "3年以上", "5年以上",
    "一线大厂", "英语流利",
)

PRESTIGE_TERMS = (
    "世界500强", "头部企业", "头部公司", "大厂", "上市公司", "央企", "独角兽",
)

PRIMARY_APPLICATION_SCORE = 65
STRETCH_MINIMUM_FIT_SCORE = 65
STRETCH_MINIMUM_WEIGHTED_SCORE = 65
STRETCH_MAXIMUM_REQUIRED_EXPERIENCE_YEARS = 3
STRETCH_MAXIMUM_EXPERIENCE_SHORTFALL_YEARS = 1

def normalize_employment_type(value: str) -> str:
    normalized = _normalized(value)
    if normalized in {"全职", "fulltime", "full_time", "permanent"}:
        return "全职"
    if normalized in {"实习", "intern", "internship"}:
        return "实习"
    if normalized in {"兼职", "parttime", "part_time"}:
        return "兼职"
    return value.strip()


def infer_employment_type(opportunity: JobOpportunity) -> str:
    if opportunity.employment_type.strip():
        return normalize_employment_type(opportunity.employment_type)
    text = _normalized(
        opportunity.job_title + " " + opportunity.jd_text + " " + opportunity.salary_text
    )
    if "实习" in text or "intern" in text:
        return "实习"
    if "兼职" in text or "小时工" in text or "元/时" in text:
        return "兼职"
    if any(term in text for term in ("全职", "社会招聘", "社招", "正式岗")):
        return "全职"
    if re.search(r"\d+(?:\.\d+)?[-~—至]\d+(?:\.\d+)?k", text):
        return "全职"
    return ""


def infer_work_mode(opportunity: JobOpportunity) -> str:
    """Infer only explicitly stated work modes; a city never implies on-site work."""

    text = _normalized(
        " ".join(
            (
                opportunity.job_title,
                opportunity.jd_text,
                opportunity.role_responsibilities,
                opportunity.work_schedule,
            )
        )
    )
    if any(term in text for term in ("混合办公", "混合工作", "hybrid")):
        return "hybrid"
    if any(
        term in text
        for term in (
            "不支持远程",
            "不接受远程",
            "不能远程",
            "不可远程",
            "不提供远程",
            "非远程",
            "不支持居家",
            "不接受居家",
            "不可居家",
        )
    ):
        return "onsite"
    if any(
        term in text
        for term in (
            "远程办公",
            "居家办公",
            "居家",
            "在家办公",
            "线上办公",
            "线上兼职",
            "在线办公",
            "在线兼职",
            "支持远程",
            "可远程",
            "全远程",
            "纯远程",
            "远程工作",
            "远程兼职",
            "远程",
            "remotework",
            "workfromhome",
        )
    ):
        return "remote"
    if any(term in text for term in ("现场办公", "线下办公", "坐班", "onsite")):
        return "onsite"
    return ""


def _normalized(text: str) -> str:
    return re.sub(r"\s+", "", text).casefold()


def _unique(values: list[str]) -> list[str]:
    return list(dict.fromkeys(value for value in values if value))


def _external_salary_target(profile: CandidateProfile) -> tuple[int, int]:
    return (
        profile.salary_target_min_k or profile.salary_min_k,
        profile.salary_target_max_k or profile.salary_max_k,
    )


def _profile_with_confirmed_candidate_evidence(
    profile: CandidateProfile,
    candidate_evidence: dict[str, object] | None,
) -> CandidateProfile:
    """Build an analysis-only view from confirmed atomic candidate claims."""

    if not isinstance(candidate_evidence, dict):
        return profile
    raw_claims = candidate_evidence.get("claims", [])
    if not isinstance(raw_claims, list):
        return profile
    skills = list(profile.skills)
    project_claims: list[str] = []
    publication_claims: list[str] = []
    work_claims: list[str] = []
    for raw_claim in raw_claims:
        if not isinstance(raw_claim, dict):
            continue
        statement = str(raw_claim.get("statement", "")).strip()
        evidence_type = str(raw_claim.get("evidenceType", "")).strip()
        claim_type = str(raw_claim.get("claimType", "")).strip()
        raw_skills = raw_claim.get("skills", [])
        if isinstance(raw_skills, list):
            skills.extend(str(value).strip() for value in raw_skills if str(value).strip())
        raw_technical_stack = raw_claim.get("technicalStack", [])
        if isinstance(raw_technical_stack, list):
            skills.extend(
                str(value).strip()
                for value in raw_technical_stack
                if str(value).strip()
            )
        canonical_name = str(raw_claim.get("canonicalName", "")).strip()
        if canonical_name and claim_type == "skill":
            skills.append(canonical_name)
        if statement and evidence_type == "project":
            project_claims.append(statement)
        elif statement and evidence_type == "publication":
            publication_claims.append(statement)
        elif statement and evidence_type == "work":
            work_claims.append(statement)
    if not skills and not project_claims and not publication_claims and not work_claims:
        return profile
    payload = profile.to_dict()
    payload["skills"] = _unique(skills)
    if project_claims or publication_claims:
        structured_project_parts: list[str] = []
        if project_claims:
            structured_project_parts.append(
                "已确认结构化项目证据：\n" + "\n".join(_unique(project_claims))
            )
        if publication_claims:
            structured_project_parts.append(
                "已确认论文与研究证据：\n"
                + "\n".join(_unique(publication_claims))
            )
        payload["projects"] = "\n".join(
            value
            for value in (
                profile.projects.strip(),
                *structured_project_parts,
            )
            if value
        )
    if work_claims:
        payload["work_experience"] = "\n".join(
            value
            for value in (
                profile.work_experience.strip(),
                "已确认结构化工作证据：\n" + "\n".join(_unique(work_claims)),
            )
            if value
        )
    return CandidateProfile.from_dict(payload)


def _confirmed_skill_evidence_maturity(
    candidate_evidence: dict[str, object] | None,
) -> dict[str, int]:
    """Return maturity for explicitly structured, user-confirmed skill claims.

    ``CandidateEvidenceService.confirmed_snapshot`` contains only evidence in
    the ``user_confirmed`` lifecycle state.  We intentionally do not mine
    arbitrary prose here: a statement that happens to mention a technology is
    not enough to turn a profile keyword into a verified skill match.
    """

    if not isinstance(candidate_evidence, dict):
        return {}
    raw_claims = candidate_evidence.get("claims", [])
    if not isinstance(raw_claims, list):
        return {}
    maturities: dict[str, int] = {}
    for raw_claim in raw_claims:
        if not isinstance(raw_claim, dict):
            continue
        maturity = confirmed_claim_evidence_maturity(raw_claim)
        values: list[str] = []
        canonical_name = str(raw_claim.get("canonicalName", "")).strip()
        if canonical_name:
            values.append(canonical_name)
        for field_name in ("skills", "technicalStack"):
            raw_values = raw_claim.get(field_name, [])
            if isinstance(raw_values, list):
                values.extend(
                    str(value).strip()
                    for value in raw_values
                    if str(value).strip()
                )
        for value in values:
            normalized = _normalized(value)
            if normalized:
                maturities[normalized] = max(
                    maturity,
                    maturities.get(normalized, 0),
                )
    return maturities


def _skills_from_jd(profile: CandidateProfile, jd_text: str) -> list[str]:
    candidates = list(COMMON_SKILLS) + profile.skills
    normalized_jd = _normalized(jd_text)
    found = [skill for skill in candidates if _normalized(skill) in normalized_jd]
    return _unique(found)


def _matched_skill_requirements(
    profile: CandidateProfile,
    jd_text: str,
    *,
    confirmed_skill_maturity: dict[str, int] | None = None,
) -> tuple[
    list[str],
    list[str],
    list[str],
    list[str],
    list[str],
    dict[str, int],
    list[str],
    list[str],
]:
    raw_requested = _skills_from_jd(profile, jd_text)
    profile_skills = {_normalized(skill): skill for skill in profile.skills}
    confirmed_skill_maturity = confirmed_skill_maturity or {}
    matched_skills = [
        skill for skill in raw_requested if _normalized(skill) in profile_skills
    ]
    verified_matched_skills = [
        skill
        for skill in raw_requested
        if confirmed_skill_maturity.get(_normalized(skill), 0)
        >= CONFIRMED_CLAIM_EVIDENCE_MATURITY
    ]
    alternative_groups = find_alternative_skill_groups(
        jd_text,
        {skill: (skill,) for skill in raw_requested},
    )
    alternative_options: dict[str, tuple[str, ...]] = {}
    for group in alternative_groups:
        label = alternative_group_label(group)
        alternative_options[label] = group
    skill_group_labels = {
        skill: label
        for label, group in alternative_options.items()
        for skill in group
    }
    requested_units: list[str] = []
    verified_units: list[str] = []
    declared_units: list[str] = []
    missing_units: list[str] = []
    maturity_by_unit: dict[str, int] = {}
    for skill in raw_requested:
        group_label = skill_group_labels.get(skill, "")
        if group_label:
            if group_label in requested_units:
                continue
            requested_units.append(group_label)
            group = alternative_options[group_label]
            group_maturity = max(
                (
                    confirmed_skill_maturity.get(_normalized(option), 0)
                    for option in group
                ),
                default=0,
            )
            if group_maturity >= CONFIRMED_CLAIM_EVIDENCE_MATURITY:
                maturity_by_unit[group_label] = group_maturity
                verified_units.append(group_label)
            elif any(_normalized(option) in profile_skills for option in group):
                maturity_by_unit[group_label] = (
                    PROFILE_DECLARATION_EVIDENCE_MATURITY
                )
                declared_units.append(group_label)
            else:
                maturity_by_unit[group_label] = 0
                missing_units.append(group_label)
        else:
            requested_units.append(skill)
            maturity = confirmed_skill_maturity.get(_normalized(skill), 0)
            if maturity >= CONFIRMED_CLAIM_EVIDENCE_MATURITY:
                maturity_by_unit[skill] = maturity
                verified_units.append(skill)
            elif _normalized(skill) in profile_skills:
                maturity_by_unit[skill] = PROFILE_DECLARATION_EVIDENCE_MATURITY
                declared_units.append(skill)
            else:
                maturity_by_unit[skill] = 0
                missing_units.append(skill)

    quick_gaps = [
        skill
        for skill in missing_units
        if (
            all(
                _normalized(option) in QUICK_LEARN_SKILLS
                for option in alternative_options[skill]
            )
            if skill in alternative_options
            else _normalized(skill) in QUICK_LEARN_SKILLS
        )
    ]
    deep_gaps = [skill for skill in missing_units if skill not in quick_gaps]
    return (
        requested_units,
        matched_skills,
        verified_matched_skills,
        verified_units,
        declared_units,
        maturity_by_unit,
        quick_gaps,
        deep_gaps,
    )


def _qualification_gaps(
    profile: CandidateProfile,
    jd: str,
) -> tuple[list[str], list[str], list[str]]:
    normalized_jd = _normalized(jd)
    normalized_education = _normalized(profile.education)
    hard_gaps: list[str] = []
    review_gaps: list[str] = []
    unknown_gaps: list[str] = []
    if "博士" in normalized_jd and "博士" not in normalized_education:
        hard_gaps.append("岗位明确要求博士学历")
    elif "硕士" in normalized_jd and not any(
        value in normalized_education for value in ("硕士", "博士")
    ):
        hard_gaps.append("岗位明确要求硕士及以上学历")
    experience_years = _required_experience_years(jd)
    if experience_years >= 1:
        verified_experience_years = _candidate_experience_years(
            profile.work_experience
        )
        if not profile.work_experience.strip():
            review_gaps.append(
                f"岗位要求至少{experience_years}年相关经验，当前档案未填写工作经历"
            )
        elif verified_experience_years is None:
            unknown_gaps.append(
                f"岗位要求至少{experience_years}年相关经验，当前工作经历无法核实累计年限"
            )
        elif verified_experience_years < experience_years:
            review_gaps.append(
                f"岗位要求至少{experience_years}年相关经验，"
                f"当前只能核实约{_experience_year_label(verified_experience_years)}年"
            )
    graduation_years = _required_graduation_years(jd)
    if graduation_years:
        profile_graduation_year = _normalized_graduation_year(
            profile.graduation_year
        )
        if not profile.graduation_year.strip():
            unknown_gaps.append(
                "岗位限定"
                + "/".join(graduation_years)
                + "届，当前档案未填写毕业年份"
            )
        elif not profile_graduation_year:
            unknown_gaps.append(
                "岗位限定"
                + "/".join(graduation_years)
                + "届，当前毕业年份无法规范化核验："
                + profile.graduation_year.strip()
            )
        elif profile_graduation_year not in graduation_years:
            hard_gaps.append(
                "岗位限定"
                + "/".join(graduation_years)
                + f"届，当前毕业年份为{profile_graduation_year}"
            )
    return hard_gaps, review_gaps, unknown_gaps


def _required_education(jd: str) -> str:
    normalized = _normalized(jd)
    for level in ("博士", "硕士", "本科", "大专"):
        if level in normalized:
            return level
    return ""


def _required_experience_years(jd: str) -> int:
    # 招聘平台常把经验写成结构化标签“3-5年、本科”，不会附带“工作经验”。
    # 区间岗位按最低要求计入可达性，避免把上限误当作硬门槛。
    number_pattern = r"\d+|[一二两三四五六七八九十]+"
    ranges = re.findall(
        rf"({number_pattern})\s*[-~—至]\s*({number_pattern})\s*年",
        jd,
    )
    range_minimums = [
        min(_experience_number(low), _experience_number(high))
        for low, high in ranges
    ]
    explicit = [
        _experience_number(value)
        for value in re.findall(
            rf"(?<![-~—至\d])({number_pattern})\s*年"
            r"(?:以上|及以上)?[^，。；;\n]{0,16}(?:经验|经历)",
            jd,
        )
    ]
    return max((*range_minimums, *explicit), default=0)


def _experience_number(value: str) -> int:
    if value.isdigit():
        return int(value)
    direct = {
        "一": 1,
        "二": 2,
        "两": 2,
        "三": 3,
        "四": 4,
        "五": 5,
        "六": 6,
        "七": 7,
        "八": 8,
        "九": 9,
        "十": 10,
    }
    if value in direct:
        return direct[value]
    if value.startswith("十"):
        return 10 + direct.get(value[1:], 0)
    if value.endswith("十"):
        return direct.get(value[:-1], 0) * 10
    if "十" in value:
        high, low = value.split("十", 1)
        return direct.get(high, 0) * 10 + direct.get(low, 0)
    return 0


def _candidate_experience_years(work_experience: str) -> float | None:
    text = work_experience.strip()
    if not text:
        return None
    explicit_years = [
        float(_experience_number(value))
        for value in re.findall(
            r"(?<!\d)(\d{1,2}|[一二两三四五六七八九十]+)\s*年"
            r"(?:以上|及以上|左右|相关)?",
            text,
        )
        if _experience_number(value) > 0
    ]
    explicit_months = [
        int(value)
        for value in re.findall(r"(?<!\d)(\d{1,2})\s*个月", text)
        if 0 < int(value) <= 120
    ]
    if explicit_years:
        years = max(explicit_years)
        if explicit_months:
            years += max(explicit_months) / 12
        return round(years, 2)

    current = date.today()
    intervals: list[tuple[int, int]] = []
    for match in re.finditer(
        r"(20\d{2})(?:[./年-](\d{1,2})月?)?\s*"
        r"(?:[-~—–至])\s*"
        r"(?:(20\d{2})(?:[./年-](\d{1,2})月?)?|至今|现在|当前)",
        text,
    ):
        start_year = int(match.group(1))
        start_month = int(match.group(2) or 1)
        end_year = int(match.group(3) or current.year)
        end_month = int(match.group(4) or (current.month if match.group(3) is None else 12))
        if not (
            1 <= start_month <= 12
            and 1 <= end_month <= 12
            and start_year <= end_year <= current.year + 1
        ):
            continue
        start_index = start_year * 12 + start_month - 1
        end_index = end_year * 12 + end_month
        if end_index > start_index:
            intervals.append((start_index, end_index))
    if not intervals:
        zero_experience_markers = (
            "0年",
            "零年",
            "无全职工作经验",
            "无正式工作经验",
            "暂无工作经验",
            "应届毕业生",
            "应届生",
        )
        if any(marker in _normalized(text) for marker in zero_experience_markers):
            return 0.0
        return None
    intervals.sort()
    merged: list[list[int]] = []
    for start_index, end_index in intervals:
        if not merged or start_index > merged[-1][1]:
            merged.append([start_index, end_index])
        else:
            merged[-1][1] = max(merged[-1][1], end_index)
    months = sum(end_index - start_index for start_index, end_index in merged)
    return round(months / 12, 2)


def _experience_year_label(value: float) -> str:
    return f"{value:.1f}".rstrip("0").rstrip(".")


def _application_lane(
    *,
    profile: CandidateProfile,
    required_experience_years: int,
    verified_experience_years: float | None,
    qualification_review_gaps: list[str],
    qualification_unknown_gaps: list[str],
    hard_blockers: list[str],
    deep_gaps: list[str],
    evidence_review_gaps: list[str],
    scorecard: dict[str, dict[str, object]],
    gate_state: str,
    weighted_score: int,
    total_score: int,
    fit_score: int,
    gate_failures: list[str],
    exclusion_reasons: list[str],
) -> tuple[str, list[str], list[str]]:
    """Separate application strategy from the factual qualification gate."""

    if gate_state == "excluded":
        return (
            "excluded",
            _unique(exclusion_reasons or hard_blockers),
            [],
        )
    if gate_state == "needs_research":
        return (
            "hold",
            _unique(
                qualification_unknown_gaps
                or gate_failures
                or ["资料不足，完成岗位要求与候选人证据核实后再决定"]
            ),
            [],
        )

    shortfall_years = (
        required_experience_years - verified_experience_years
        if required_experience_years
        and verified_experience_years is not None
        else None
    )
    review_components = {
        component
        for component, item in scorecard.items()
        if str(item.get("status", "")).strip() == "review"
    }
    has_compensation_evidence = bool(
        profile.projects.strip()
        or profile.links.strip()
        or profile.github.strip()
        or profile.portfolio_url.strip()
    )
    experience_only_stretch = bool(
        qualification_review_gaps
        and not qualification_unknown_gaps
        and not hard_blockers
        and not deep_gaps
        and not evidence_review_gaps
        and verified_experience_years is not None
        and shortfall_years is not None
        and 0 < shortfall_years
        <= STRETCH_MAXIMUM_EXPERIENCE_SHORTFALL_YEARS
        and required_experience_years
        <= STRETCH_MAXIMUM_REQUIRED_EXPERIENCE_YEARS
        and review_components <= {"fit"}
        and fit_score >= STRETCH_MINIMUM_FIT_SCORE
        and weighted_score >= STRETCH_MINIMUM_WEIGHTED_SCORE
        and has_compensation_evidence
    )
    if experience_only_stretch:
        evidence_actions = [
            "如实说明应届或实际相关年限，不把项目周期包装成全职工作年限。",
            "从项目、论文或作品中选择2至3项最贴近JD的证据，按问题、方案、个人贡献和结果量化呈现。",
            "首轮沟通主动说明经验年限差距，同时给出已掌握技能和可立即承担任务的具体证据。",
        ]
        return (
            "stretch",
            _unique(
                [
                    *qualification_review_gaps,
                    (
                        f"与岗位最低经验要求相差约"
                        f"{_experience_year_label(shortfall_years)}年，"
                        "其余单项达到冲刺准入条件"
                    ),
                ]
            ),
            evidence_actions,
        )

    if gate_state == "pass" and total_score >= PRIMARY_APPLICATION_SCORE:
        return (
            "primary",
            ["五项门槛均通过且有效综合分达到主投基准65分"],
            [],
        )
    hold_reasons = _unique(
        [
            *qualification_review_gaps,
            *evidence_review_gaps,
            *gate_failures,
            *deep_gaps,
        ]
    )
    if gate_state == "pass" and total_score < PRIMARY_APPLICATION_SCORE:
        hold_reasons.append(
            f"有效综合分{total_score}分，低于主投基准65分"
        )
    if not has_compensation_evidence and qualification_review_gaps:
        hold_reasons.append("尚缺项目、论文或作品证据，不能支撑经验不足的冲刺申请")
    return (
        "hold",
        _unique(hold_reasons or ["当前不满足主投或冲刺准入条件"]),
        [],
    )


def _required_graduation_years(jd: str) -> list[str]:
    years: list[str] = []
    for group in re.findall(
        r"((?:20\d{2}\s*[/、或和~—至-]\s*)+20\d{2})\s*届",
        jd,
    ):
        years.extend(re.findall(r"20\d{2}", group))
    years.extend(re.findall(r"(20\d{2})\s*届", jd))
    return _unique(years)


def _normalized_graduation_year(value: str) -> str:
    match = re.search(r"(?<!\d)(20\d{2})(?!\d)", value.strip())
    return match.group(1) if match else ""


def _competition_attainability(
    profile: CandidateProfile,
    opportunity: JobOpportunity,
    requested_skills: list[str],
    verified_matched_skills: list[str],
) -> tuple[int, list[str]]:
    jd = opportunity.jd_text or opportunity.role_responsibilities
    if not jd.strip():
        return 45, ["岗位JD缺失，竞争可达性采用保守值"]
    score = 72
    factors: list[str] = []
    normalized_jd = _normalized(jd)
    competition_hits = [term for term in HIGH_COMPETITION_TERMS if term in normalized_jd]
    if competition_hits:
        penalty = min(32, len(competition_hits) * 8)
        score -= penalty
        factors.append("高竞争信号：" + "、".join(competition_hits))
    required_education = _required_education(jd)
    education_rank = {"": 0, "大专": 1, "本科": 2, "硕士": 3, "博士": 4}
    profile_education = next(
        (level for level in ("博士", "硕士", "本科", "大专") if level in profile.education),
        "",
    )
    if required_education:
        factors.append(f"学历门槛：{required_education}")
        if education_rank[profile_education] < education_rank[required_education]:
            score -= 25
            factors.append("当前学历证据低于明确门槛")
        elif education_rank[profile_education] > education_rank[required_education]:
            score += 6
            factors.append("学历证据高于最低门槛")
    experience_years = _required_experience_years(jd)
    if experience_years:
        factors.append(f"经验门槛：{experience_years}年以上")
        if not profile.work_experience.strip():
            score -= min(25, 8 + experience_years * 4)
            factors.append("档案没有已确认的工作/实习证据")
    if requested_skills:
        ratio = len(verified_matched_skills) / len(requested_skills)
        score += round((ratio - 0.5) * 36)
        factors.append(
            "可核验证据技能覆盖："
            f"{len(verified_matched_skills)}/{len(requested_skills)}"
        )
    evidence_strength, _, _ = profile_evidence_strength(profile)
    if evidence_strength >= 72:
        score += 8
        factors.append("候选人可核验能力证据较完整")
    elif evidence_strength < 35:
        score -= 10
        factors.append("候选人可核验能力证据偏少")
    prestige_text = _normalized(opportunity.company_stage + opportunity.company_notes)
    prestige_hits = [term for term in PRESTIGE_TERMS if _normalized(term) in prestige_text]
    if prestige_hits:
        score -= min(15, len(prestige_hits) * 5)
        factors.append("高关注公司信号：" + "、".join(prestige_hits))
    return max(10, min(95, score)), factors


COMPONENT_LABELS = {
    "fit": "岗位匹配",
    "salary": "薪资",
    "company": "公司情况",
    "competition": "竞争可达性",
    "longTerm": "长期发展价值",
}


def _build_component_scorecard(
    *,
    component_scores: dict[str, int],
    component_thresholds: dict[str, int],
    component_weights: dict[str, int],
    component_factors: dict[str, list[str]],
    unknown_components: set[str],
    hard_blockers: list[str],
    forced_component_reviews: dict[str, list[str]],
    settings: CareerScoringSettings,
) -> tuple[
    dict[str, dict[str, object]],
    str,
    int,
    list[str],
    list[str],
]:
    scorecard: dict[str, dict[str, object]] = {}
    failures: list[str] = []
    exclusions = _unique(hard_blockers)
    review_count = 0
    for component, score in component_scores.items():
        label = COMPONENT_LABELS[component]
        minimum = component_thresholds[component]
        if component in unknown_components:
            status = "unknown"
            failures.append(f"{label}资料不足，不能视为通过")
        elif score < settings.critical_component_score:
            status = "excluded"
            exclusions.append(
                f"{label}{score}分，低于极低淘汰线"
                f"{settings.critical_component_score}分"
            )
        elif forced_component_reviews.get(component):
            status = "review"
            review_count += 1
            failures.append(f"{label}存在待人工复核条件")
            failures.extend(forced_component_reviews[component])
        elif score < minimum:
            status = "review"
            review_count += 1
            failures.append(f"{label}{score}分，未达到及格线{minimum}分")
        else:
            status = "pass"
        scorecard[component] = {
            "label": label,
            "score": score,
            "weight": component_weights[component],
            "minimum": minimum,
            "critical": settings.critical_component_score,
            "status": status,
            "factors": component_factors.get(component, []),
        }
    exclusions = _unique(exclusions)
    gate_penalty = min(48, review_count * settings.component_gate_penalty)
    if exclusions:
        gate_penalty = max(
            gate_penalty,
            settings.hard_constraint_penalty,
            settings.component_gate_penalty * 2,
        )
        gate_state = "excluded"
    elif unknown_components:
        gate_state = "needs_research"
    elif failures:
        gate_state = "review"
    else:
        gate_state = "pass"
    return scorecard, gate_state, gate_penalty, _unique(failures), exclusions


def _weighted_assessment_score(
    *,
    component_scores: dict[str, int],
    settings: CareerScoringSettings,
    manual_priority: int = 0,
) -> int:
    weighted_total = round(
        component_scores["fit"] * settings.fit_weight / 100
        + component_scores["salary"] * settings.salary_weight / 100
        + component_scores["company"] * settings.company_weight / 100
        + component_scores["competition"]
        * settings.competition_weight
        / 100
        + component_scores["longTerm"]
        * settings.long_term_weight
        / 100
    )
    if manual_priority and settings.manual_priority_weight:
        automated_weight = 100 - settings.manual_priority_weight
        weighted_total = round(
            weighted_total * automated_weight / 100
            + manual_priority * settings.manual_priority_weight / 100
        )
    return max(0, min(100, weighted_total))


def revalidate_external_assessment(
    proposed: OpportunityAssessment,
    *,
    server_reference: OpportunityAssessment,
    opportunity: JobOpportunity,
    settings: CareerScoringSettings,
) -> OpportunityAssessment:
    """Rebuild all derived score and gate fields for an external reasoner.

    The reasoner may propose the five component judgments and narrative fields.
    Thresholds, evidence states, hard blockers, penalties and totals remain
    server-owned so a submitted artifact cannot promote itself through a gate.
    """

    # Text overlap and evidence maturity are server-derived facts.  Keep the
    # legacy overlap field for compatibility, but never let an external
    # reasoner invent verified skills or score past the server's evidence cap.
    proposed.matched_skills = list(server_reference.matched_skills)
    proposed.verified_matched_skills = list(
        server_reference.verified_matched_skills
    )
    proposed.evidence_gap_skills = list(server_reference.evidence_gap_skills)
    proposed.skill_evidence_maturity = dict(
        server_reference.skill_evidence_maturity
    )
    evidence_below_coverage_threshold = (
        not server_reference.skill_evidence_maturity
        or any(
            maturity < CONFIRMED_CLAIM_EVIDENCE_MATURITY
            for maturity in server_reference.skill_evidence_maturity.values()
        )
    )
    if evidence_below_coverage_threshold:
        proposed.fit_score = min(
            proposed.fit_score,
            server_reference.fit_score,
        )

    component_scores = {
        "fit": proposed.fit_score,
        "salary": proposed.salary_score,
        "company": proposed.company_score,
        "competition": proposed.competition_score,
        "longTerm": proposed.long_term_score,
    }
    component_thresholds = {
        "fit": settings.fit_minimum_score,
        "salary": settings.salary_minimum_score,
        "company": settings.company_minimum_score,
        "competition": settings.competition_minimum_score,
        "longTerm": settings.long_term_minimum_score,
    }
    component_weights = {
        "fit": settings.fit_weight,
        "salary": settings.salary_weight,
        "company": settings.company_weight,
        "competition": settings.competition_weight,
        "longTerm": settings.long_term_weight,
    }
    unknown_components = {
        component
        for component, item in server_reference.scorecard.items()
        if str(item.get("status", "")).strip() == "unknown"
    }
    forced_component_reviews: dict[str, list[str]] = {}
    for component, item in server_reference.scorecard.items():
        if str(item.get("status", "")).strip() != "review":
            continue
        label = str(
            item.get("label", COMPONENT_LABELS.get(component, component))
        )
        forced_component_reviews[component] = [
            f"{label}仍存在服务端规则要求的人工复核条件"
        ]
    hard_blockers = list(server_reference.exclusion_reasons)
    if server_reference.gate_state == "excluded" and not hard_blockers:
        hard_blockers.append("服务端规则分析确认存在不可绕过的淘汰条件")
    component_factors = {
        component: [
            str(value)
            for value in (
                server_reference.scorecard.get(component, {}).get(
                    "factors",
                    [],
                )
            )
            if str(value).strip()
        ]
        for component in component_scores
    }
    (
        scorecard,
        gate_state,
        gate_penalty,
        gate_failures,
        exclusion_reasons,
    ) = _build_component_scorecard(
        component_scores=component_scores,
        component_thresholds=component_thresholds,
        component_weights=component_weights,
        component_factors=component_factors,
        unknown_components=unknown_components,
        hard_blockers=hard_blockers,
        forced_component_reviews=forced_component_reviews,
        settings=settings,
    )
    weighted_score = _weighted_assessment_score(
        component_scores=component_scores,
        settings=settings,
        manual_priority=opportunity.priority_manual,
    )
    proposed.weighted_score = weighted_score
    proposed.total_score = max(0, weighted_score - gate_penalty)
    proposed.scorecard = scorecard
    proposed.gate_state = gate_state
    proposed.gate_penalty = gate_penalty
    proposed.gate_failures = gate_failures
    proposed.exclusion_reasons = exclusion_reasons
    # Qualification blockers are server-derived. An external reasoner may
    # explain them, but cannot erase a confirmed larger experience shortfall
    # or invent a path around a hard constraint.
    proposed.blocking_gaps = (
        list(server_reference.blocking_gaps)
        if server_reference.application_lane == "stretch"
        else _unique(
            [
                *server_reference.blocking_gaps,
                *proposed.blocking_gaps,
            ]
        )
    )
    non_fit_reviews = {
        component
        for component, item in scorecard.items()
        if component != "fit"
        and str(item.get("status", "")).strip() == "review"
    }
    if gate_state == "excluded":
        proposed.application_lane = "excluded"
        proposed.application_lane_reasons = _unique(
            exclusion_reasons or server_reference.application_lane_reasons
        )
        proposed.evidence_compensation_actions = []
        proposed.recommendation = "暂不投递：未通过硬性门槛"
    elif gate_state == "needs_research":
        proposed.application_lane = "hold"
        proposed.application_lane_reasons = _unique(
            server_reference.application_lane_reasons or gate_failures
        )
        proposed.evidence_compensation_actions = []
        proposed.recommendation = "完成缺失信息核实后再决定"
    elif (
        server_reference.application_lane == "stretch"
        and gate_state == "review"
        and not non_fit_reviews
        and proposed.fit_score >= STRETCH_MINIMUM_FIT_SCORE
        and weighted_score >= STRETCH_MINIMUM_WEIGHTED_SCORE
    ):
        proposed.application_lane = "stretch"
        proposed.application_lane_reasons = list(
            server_reference.application_lane_reasons
        )
        proposed.evidence_compensation_actions = list(
            server_reference.evidence_compensation_actions
        )
        proposed.recommendation = (
            "可冲刺申请：仅软性经验差距，需用项目与论文证据补位"
        )
    elif gate_state == "pass" and proposed.total_score >= PRIMARY_APPLICATION_SCORE:
        proposed.application_lane = "primary"
        proposed.application_lane_reasons = [
            "五项门槛均通过且有效综合分达到主投基准65分"
        ]
        proposed.evidence_compensation_actions = []
        if proposed.total_score >= 80:
            proposed.recommendation = "强烈建议优先申请"
        else:
            proposed.recommendation = "建议申请并针对性准备"
    else:
        proposed.application_lane = "hold"
        proposed.application_lane_reasons = _unique(
            server_reference.application_lane_reasons
            or gate_failures
            or [
                f"有效综合分{proposed.total_score}分，"
                "当前不满足主投或冲刺准入条件"
            ]
        )
        proposed.evidence_compensation_actions = []
        proposed.recommendation = "暂缓投递：补齐证据或人工复核后再决定"
    return proposed


def analyze_opportunity(
    profile: CandidateProfile,
    opportunity: JobOpportunity,
    settings: CareerScoringSettings | None = None,
    *,
    candidate_evidence: dict[str, object] | None = None,
) -> OpportunityAssessment:
    settings = settings or CareerScoringSettings()
    profile.validate()
    opportunity.validate()
    confirmed_skill_maturity = _confirmed_skill_evidence_maturity(
        candidate_evidence
    )
    profile = _profile_with_confirmed_candidate_evidence(profile, candidate_evidence)
    settings = effective_scoring_settings(profile, settings)
    requirements_text = opportunity.jd_text or opportunity.role_responsibilities
    (
        requested_skills,
        matched,
        verified_matched_skills,
        verified_requirement_units,
        declared_requirement_units,
        skill_evidence_maturity,
        quick,
        deep_gaps,
    ) = _matched_skill_requirements(
        profile,
        requirements_text,
        confirmed_skill_maturity=confirmed_skill_maturity,
    )
    evidence_review_gaps = [
        f"技能仅在画像声明，缺少用户确认或可核验证据：{skill}"
        for skill in declared_requirement_units
    ]
    (
        hard_blockers,
        qualification_review_gaps,
        qualification_unknown_gaps,
    ) = _qualification_gaps(profile, requirements_text)
    blockers = [
        *hard_blockers,
        *qualification_review_gaps,
        *qualification_unknown_gaps,
    ]
    relationship = assess_employment_relationship(opportunity)
    relationship_excluded = relationship_is_excluded(
        relationship,
        profile.excluded_industries,
    )
    relationship_review_gaps: list[str] = []
    if relationship_excluded:
        relationship_gap = (
            f"用工关系识别为{relationship.label}，命中候选人已排除类型"
        )
        hard_blockers.append(relationship_gap)
        blockers.append(relationship_gap)
    elif relationship.requires_manual_review:
        relationship_review_gaps.append(
            f"用工关系为{relationship.label}，需确认合同、社保和实际工作单位"
        )
        blockers.extend(relationship_review_gaps)
    fit_factors: list[str] = []
    employment_type = infer_employment_type(opportunity)
    if (
        profile.preferred_employment_types
        and employment_type
        and employment_type not in profile.preferred_employment_types
    ):
        employment_gap = (
            f"岗位类型为{employment_type}，当前仅接受"
            + "、".join(profile.preferred_employment_types)
        )
        hard_blockers.append(employment_gap)
        blockers.append(employment_gap)
    salary_match = salary_preference_match(
        profile,
        opportunity.salary_text,
        unknown_score=settings.unknown_salary_score,
    )
    if salary_match.state == "below_floor":
        hard_blockers.append(salary_match.label)
        blockers.append(salary_match.label)

    if requested_skills:
        skill_ratio = (
            sum(skill_evidence_maturity.values())
            / (len(requested_skills) * 100)
        )
        fit_score = round(30 + 70 * skill_ratio)
        fit_factors.append(
            "证据成熟度加权技能覆盖："
            f"{sum(skill_evidence_maturity.values())}/"
            f"{len(requested_skills) * 100}；"
            f"可核验证据{len(verified_requirement_units)}项；"
            f"仅画像声明{len(declared_requirement_units)}项"
        )
        if declared_requirement_units:
            fit_factors.append(
                "仅画像声明的技能按35%成熟度计分，不视为可核验证据"
            )
    else:
        fit_score = 55
        fit_factors.append("未识别到足够明确的技能要求，采用保守匹配分")
    fit_penalty_blockers = _unique(
        [*hard_blockers, *qualification_unknown_gaps]
    )
    if fit_penalty_blockers:
        fit_score = max(10, fit_score - settings.hard_constraint_penalty)
        fit_factors.append(
            f"存在{len(fit_penalty_blockers)}项硬性资格冲突或待核实项，匹配分扣"
            f"{settings.hard_constraint_penalty}分"
        )
    if qualification_review_gaps:
        fit_factors.append(
            "经验年限差距保留为人工复核项，仅应用单项门槛扣分，"
            "不再重复按硬约束扣分"
        )
    if profile.major and _normalized(profile.major) in _normalized(requirements_text):
        fit_score = min(100, fit_score + 8)
        fit_factors.append("候选人专业与JD明确要求匹配，增加8分")
    if any(
        _normalized(role) in _normalized(opportunity.job_title)
        or _normalized(opportunity.job_title) in _normalized(role)
        for role in profile.target_roles
    ):
        fit_score = min(100, fit_score + 8)
        fit_factors.append("目标职位与岗位名称匹配，增加8分")
    if profile.preferred_cities and any(
        _normalized(city) in _normalized(opportunity.city)
        for city in profile.preferred_cities
    ):
        fit_score = min(100, fit_score + 5)
        fit_factors.append("岗位城市命中候选人偏好，增加5分")
    # Role, major and city bonuses must not turn a known skill gap into a
    # misleading perfect fit score.
    if deep_gaps:
        fit_score = min(fit_score, 90)
        fit_factors.append(
            "存在深层技能缺口，岗位匹配分最高限制为90分"
        )
    elif quick:
        fit_score = min(fit_score, 95)
        fit_factors.append(
            "存在可快速补齐缺口，岗位匹配分最高限制为95分"
        )
    if declared_requirement_units:
        declared_fit_ceiling = 95 if verified_requirement_units else 79
        fit_score = min(fit_score, declared_fit_ceiling)
        fit_factors.append(
            "存在仅画像声明的技能，岗位匹配分最高限制为"
            f"{declared_fit_ceiling}分"
        )

    research_fields = (
        opportunity.company_stage,
        opportunity.industry_outlook,
        opportunity.work_schedule,
        opportunity.interview_format,
        opportunity.written_test,
        opportunity.interview_difficulty,
    )
    known_research = sum(bool(value.strip()) for value in research_fields)
    company_score = min(85, settings.unknown_company_score + known_research * 8)
    company_factors = [
        (
            f"六类企业信息已核实{known_research}类，"
            f"以未知公司保守分{settings.unknown_company_score}为基线"
        )
    ]
    if any(term in _normalized(opportunity.industry_outlook) for term in GROWTH_TERMS):
        company_score = min(100, company_score + 10)
        company_factors.append("行业前景命中成长信号，增加10分")
    if profile.preferred_company_stages and any(
        _normalized(stage) in _normalized(opportunity.company_stage)
        for stage in profile.preferred_company_stages
    ):
        company_score = min(100, company_score + 10)
        company_factors.append("公司阶段命中候选人偏好，增加10分")
    if profile.acceptable_work_schedules and opportunity.work_schedule.strip():
        if any(
            _normalized(schedule) in _normalized(opportunity.work_schedule)
            for schedule in profile.acceptable_work_schedules
        ):
            company_score = min(100, company_score + 8)
            company_factors.append("工作时间命中可接受范围，增加8分")
        else:
            company_score = max(0, company_score - 12)
            company_factors.append("工作时间不在可接受范围，扣12分")
    normalized_company_notes = _normalized(opportunity.company_notes)
    negative_risk_markers = (
        "[风险与负面信息｜negative",
        "[员工评价｜negative",
    )
    mixed_risk_markers = (
        "[风险与负面信息｜mixed",
        "[员工评价｜mixed",
    )
    if any(marker in normalized_company_notes for marker in negative_risk_markers):
        company_score = max(0, company_score - 20)
        company_factors.append("存在已记录的明确负面风险，扣20分")
    elif any(marker in normalized_company_notes for marker in mixed_risk_markers):
        company_score = max(0, company_score - 8)
        company_factors.append("存在混合或待复核风险，扣8分")
    relationship_company_penalties = {
        "labor_dispatch": 30,
        "staffing_outsourcing": 22,
        "project_outsourcing": 15,
    }
    relationship_company_penalty = relationship_company_penalties.get(
        relationship.relationship_type,
        0,
    )
    if relationship_company_penalty:
        company_score = max(0, company_score - relationship_company_penalty)
        company_factors.append(
            f"识别为{relationship.label}，用工稳定性需复核，扣"
            f"{relationship_company_penalty}分"
        )
    elif relationship.relationship_type == "unknown" and relationship.signals:
        company_score = max(0, company_score - 5)
        company_factors.append("招聘方具有第三方服务特征但主体未确认，扣5分")
    elif relationship.relationship_type == "direct_hire":
        company_factors.append(
            f"岗位明确为企业直聘（识别置信度{relationship.confidence}%）"
        )

    competition_score, competition_factors = _competition_attainability(
        profile,
        opportunity,
        requested_skills,
        verified_requirement_units,
    )
    growth_hits = sum(
        term in _normalized(requirements_text + opportunity.industry_outlook)
        for term in GROWTH_TERMS
    )
    long_term_score = min(100, 55 + growth_hits * 8)
    long_term_factors = [
        f"成长行业或技术信号命中{growth_hits}项，以55分为基础累计"
    ]
    if any(marker in normalized_company_notes for marker in negative_risk_markers):
        long_term_score = max(0, long_term_score - 15)
        long_term_factors.append("明确负面风险影响长期价值，扣15分")
    elif any(marker in normalized_company_notes for marker in mixed_risk_markers):
        long_term_score = max(0, long_term_score - 5)
        long_term_factors.append("混合风险影响长期价值，扣5分")
    relationship_long_term_penalties = {
        "labor_dispatch": 25,
        "staffing_outsourcing": 18,
        "project_outsourcing": 12,
    }
    relationship_long_term_penalty = relationship_long_term_penalties.get(
        relationship.relationship_type,
        0,
    )
    if relationship_long_term_penalty:
        long_term_score = max(0, long_term_score - relationship_long_term_penalty)
        long_term_factors.append(
            f"{relationship.label}对合同稳定性与长期发展存在不确定性，扣"
            f"{relationship_long_term_penalty}分"
        )
    opportunity_industry_text = _normalized(
        opportunity.industry_outlook + opportunity.company_notes + requirements_text
    )
    if matched_industry_preferences(
        profile.preferred_industries,
        opportunity_industry_text,
    ):
        long_term_score = min(100, long_term_score + 15)
        long_term_factors.append("命中候选人偏好行业，增加15分")
    if matched_industry_preferences(
        profile.excluded_industries,
        opportunity_industry_text,
    ):
        long_term_score = max(0, long_term_score - 35)
        long_term_factors.append("命中候选人明确排除行业，扣35分")
    work_mode_text = _normalized(
        requirements_text + opportunity.company_notes + opportunity.work_schedule
    )
    if profile.preferred_work_modes and any(
        _normalized(mode) in work_mode_text for mode in profile.preferred_work_modes
    ):
        company_score = min(100, company_score + 7)
        company_factors.append("工作方式命中候选人偏好，增加7分")
    scenario_match = work_scenario_match(profile, opportunity)
    if scenario_match.state == "preferred":
        long_term_score = min(
            100,
            long_term_score + round(scenario_match.score * 0.2),
        )
        long_term_factors.append(
            f"{scenario_match.label}，增加{round(scenario_match.score * 0.2)}分"
        )
    salary_score = salary_match.score
    component_scores = {
        "fit": fit_score,
        "salary": salary_score,
        "company": company_score,
        "competition": competition_score,
        "longTerm": long_term_score,
    }
    weighted_total = _weighted_assessment_score(
        component_scores=component_scores,
        settings=settings,
        manual_priority=opportunity.priority_manual,
    )
    component_thresholds = {
        "fit": settings.fit_minimum_score,
        "salary": settings.salary_minimum_score,
        "company": settings.company_minimum_score,
        "competition": settings.competition_minimum_score,
        "longTerm": settings.long_term_minimum_score,
    }
    component_weights = {
        "fit": settings.fit_weight,
        "salary": settings.salary_weight,
        "company": settings.company_weight,
        "competition": settings.competition_weight,
        "longTerm": settings.long_term_weight,
    }
    unknown_components: set[str] = set()
    if not requirements_text.strip():
        unknown_components.update({"fit", "competition"})
    if qualification_unknown_gaps:
        unknown_components.add("fit")
    if salary_match.state == "unknown":
        unknown_components.add("salary")
    if known_research == 0:
        unknown_components.add("company")
    (
        scorecard,
        gate_state,
        gate_penalty,
        gate_failures,
        exclusion_reasons,
    ) = _build_component_scorecard(
        component_scores=component_scores,
        component_thresholds=component_thresholds,
        component_weights=component_weights,
        component_factors={
            "fit": fit_factors,
            "salary": [salary_match.label],
            "company": company_factors,
            "competition": competition_factors,
            "longTerm": long_term_factors,
        },
        unknown_components=unknown_components,
        hard_blockers=hard_blockers,
        forced_component_reviews={
            # A skill that is present only in the candidate's self-authored
            # profile is not verified evidence, but it is also not a hard
            # qualification conflict.  Keep it visible in evidence-gap and
            # learning outputs without forcing an otherwise qualified job
            # into manual review.  Resume/project claims remain restricted to
            # confirmed evidence elsewhere in the pipeline.
            "fit": [*qualification_review_gaps],
            "company": [*relationship_review_gaps],
        },
        settings=settings,
    )
    total = max(0, weighted_total - gate_penalty)
    required_experience = _required_experience_years(requirements_text)
    verified_experience = _candidate_experience_years(
        profile.work_experience
    )
    (
        application_lane,
        application_lane_reasons,
        evidence_compensation_actions,
    ) = _application_lane(
        profile=profile,
        required_experience_years=required_experience,
        verified_experience_years=verified_experience,
        qualification_review_gaps=qualification_review_gaps,
        qualification_unknown_gaps=qualification_unknown_gaps,
        hard_blockers=hard_blockers,
        deep_gaps=deep_gaps,
        evidence_review_gaps=evidence_review_gaps,
        scorecard=scorecard,
        gate_state=gate_state,
        weighted_score=weighted_total,
        total_score=total,
        fit_score=fit_score,
        gate_failures=gate_failures,
        exclusion_reasons=exclusion_reasons,
    )

    if application_lane == "stretch":
        recommendation = "可冲刺申请：仅软性经验差距，需用项目与论文证据补位"
    elif application_lane == "excluded":
        recommendation = "暂不投递：未通过硬性门槛"
    elif gate_state == "needs_research":
        recommendation = "完成缺失信息核实后再决定"
    elif application_lane == "hold":
        recommendation = "暂缓投递：补齐证据或人工复核后再决定"
    elif total >= 80:
        recommendation = "强烈建议优先申请"
    elif total >= 65:
        recommendation = "建议申请并针对性准备"
    elif total >= 50:
        recommendation = "可作为拓展机会尝试"
    else:
        recommendation = "优先级较低"

    research_labels = (
        ("公司阶段与融资背景", opportunity.company_stage),
        ("行业与业务发展前景", opportunity.industry_outlook),
        ("实际工作时长和加班情况", opportunity.work_schedule),
        ("线上或线下面试形式", opportunity.interview_format),
        ("是否有笔试及笔试形式", opportunity.written_test),
        ("面试难度与轮次", opportunity.interview_difficulty),
    )
    research_gaps = [label for label, value in research_labels if not value.strip()]
    if relationship.requires_manual_review:
        if not relationship.contract_entity:
            research_gaps.append("劳动合同与社保缴纳主体")
        if not relationship.worksite_entity:
            research_gaps.append("实际工作单位与汇报对象")
    requirement_summary: list[str] = []
    if employment_type:
        requirement_summary.append(f"用工类型：{employment_type}")
    if relationship.relationship_type != "unknown" or relationship.signals:
        requirement_summary.append(
            f"用工关系：{relationship.label}（置信度{relationship.confidence}%）"
        )
    required_education = _required_education(requirements_text)
    if required_education:
        requirement_summary.append(f"学历：{required_education}及以上或JD明确提及{required_education}")
    if required_experience:
        requirement_summary.append(f"经验：{required_experience}年以上")
    if requested_skills:
        requirement_summary.append("技能：" + "、".join(requested_skills))
    if not requirement_summary:
        requirement_summary.append("当前JD未识别到明确结构化要求，需要补充详情或人工核对")
    focus = _unique(deep_gaps + quick + requested_skills[:5])
    explanation_parts = [
        f"岗位要求中识别到{len(requested_skills)}项技能要求，"
        f"其中{len(verified_requirement_units)}项有用户确认或可核验证据，"
        f"{len(declared_requirement_units)}项仅为画像文本命中。"
    ]
    if evidence_review_gaps:
        explanation_parts.append(
            "画像关键词不等同于可核验项目证据；相关缺口保留为学习与"
            "面试准备提示，不单独阻断投递，简历仍不得写成已验证成果。"
        )
    if quick:
        explanation_parts.append(f"{len(quick)}项缺口适合短期补齐或面试前突击。")
    if blockers:
        explanation_parts.append("存在需要核实或人工判断的资格门槛。")
    if relationship.requires_manual_review:
        explanation_parts.append(
            f"用工关系识别为{relationship.label}；自动投递已暂停，"
            "需要先核实招聘方、合同方和实际工作单位。"
        )
    if gate_state == "excluded":
        explanation_parts.append(
            "至少一个硬约束或单项极低分触发淘汰门，当前不进入自动投递。"
        )
    elif gate_state == "review":
        if application_lane == "stretch":
            explanation_parts.append(
                f"经验门槛仍标记为待复核，但已进入冲刺通道；"
                f"综合分额外扣{gate_penalty}分且必须如实说明年限。"
            )
        else:
            explanation_parts.append(
                f"单项及格线未全部通过，综合分额外扣{gate_penalty}分。"
            )
    elif gate_state == "needs_research":
        explanation_parts.append(
            "至少一个单项资料不足，不能以保守默认分冒充通过。"
        )
    if research_gaps:
        explanation_parts.append("公司与面试情报尚不完整，当前公司分采用保守值。")
    if scenario_match.state == "preferred":
        explanation_parts.append(
            f"{scenario_match.label}，已计入长期价值优先分。"
        )
    elif profile.preferred_work_scenarios:
        explanation_parts.append(f"{scenario_match.label}。")
    explanation_parts.append(f"薪资判断：{salary_match.label}。")

    queries = [
        f"{opportunity.company_name} 公司评价 发展前景 融资",
        f"{opportunity.company_name} {opportunity.job_title} 薪资 加班 工作强度",
        f"{opportunity.company_name} {opportunity.job_title} 面经 笔试 面试流程",
        f"{opportunity.company_name} 裁员 风险 劳动纠纷",
    ]
    if relationship.requires_manual_review:
        queries.append(
            f"{opportunity.company_name} 劳务派遣 人力资源外包 招聘主体 劳动合同"
        )
    hr_questions = [
        *relationship.verification_questions,
        "这个岗位目前最希望候选人优先解决的业务问题是什么？",
        "方便介绍一下团队规模、汇报关系和主要协作对象吗？",
        "面试一共有几轮，是否包含笔试或现场编程？",
        "岗位的薪资结构、试用期和日常工作时间大致怎样？",
    ]
    preparation = [
        f"用1分钟讲清与“{opportunity.job_title}”最相关的项目：背景、难点、行动、量化结果。",
        "逐条准备JD要求的证据；没有直接经验时，说明可迁移能力和最近的学习成果。",
    ]
    if quick:
        preparation.append("短期补齐：" + "、".join(quick[:5]))
    if deep_gaps:
        preparation.append("重点准备原理与项目迁移回答：" + "、".join(deep_gaps[:5]))
    if declared_requirement_units:
        preparation.append(
            "优先补齐能力证据：" + "、".join(declared_requirement_units[:5])
        )

    blocking_gaps = _unique(
        [
            *hard_blockers,
            *qualification_unknown_gaps,
            *([] if application_lane == "stretch" else qualification_review_gaps),
        ]
    )

    return OpportunityAssessment(
        opportunity_id=opportunity.opportunity_id,
        total_score=max(0, min(100, total)),
        fit_score=max(0, min(100, fit_score)),
        salary_score=salary_score,
        company_score=company_score,
        competition_score=competition_score,
        long_term_score=long_term_score,
        weighted_score=weighted_total,
        matched_skills=matched,
        quick_learn_gaps=quick,
        blocking_gaps=blocking_gaps,
        interview_focus=focus,
        research_gaps=research_gaps,
        recommendation=recommendation,
        explanation="".join(explanation_parts),
        role_summary=opportunity.role_responsibilities.strip(),
        hr_questions=hr_questions,
        likely_interview_questions=[
            f"请介绍一个最能证明你胜任{opportunity.job_title}的项目。",
            *[f"你在{skill}方面做过什么实际工作？" for skill in focus[:5]],
        ],
        short_preparation_plan=preparation,
        research_queries=queries,
        requirement_summary=requirement_summary,
        competition_factors=competition_factors,
        scorecard=scorecard,
        gate_state=gate_state,
        gate_penalty=gate_penalty,
        gate_failures=gate_failures,
        exclusion_reasons=exclusion_reasons,
        application_lane=application_lane,
        application_lane_reasons=application_lane_reasons,
        evidence_compensation_actions=evidence_compensation_actions,
        verified_matched_skills=verified_matched_skills,
        evidence_gap_skills=declared_requirement_units,
        skill_evidence_maturity=skill_evidence_maturity,
        candidate_evidence_fingerprint=(
            str(candidate_evidence.get("fingerprint", "")).strip()
            if isinstance(candidate_evidence, dict)
            and int(candidate_evidence.get("claimCount", 0) or 0) > 0
            else ""
        ),
    )


def format_assessment(assessment: OpportunityAssessment) -> str:
    def joined(values: list[str]) -> str:
        return "、".join(values) if values else "暂无"

    sections = [
        (
            f"有效综合分：{assessment.total_score}/100"
            f"（原始加权分"
            f"{assessment.weighted_score if assessment.weighted_score is not None else '待刷新'}，"
            f"门槛扣分{assessment.gate_penalty}）　"
            f"{assessment.recommendation}"
        ),
        (
            f"匹配 {assessment.fit_score}｜薪资 {assessment.salary_score}｜"
            f"公司 {assessment.company_score}｜竞争可达性 {assessment.competition_score}｜"
            f"长期价值 {assessment.long_term_score}"
        ),
        (
            f"单项门槛：{assessment.gate_state}｜额外扣分 "
            f"{assessment.gate_penalty}｜未通过："
            f"{joined(assessment.gate_failures)}｜淘汰原因："
            f"{joined(assessment.exclusion_reasons)}"
        ),
        (
            f"投递策略：{assessment.application_lane}｜理由："
            f"{joined(assessment.application_lane_reasons)}｜补位动作："
            f"{joined(assessment.evidence_compensation_actions)}"
        ),
        f"\n分析：{assessment.explanation}",
        f"\nJD与画像文本命中：{joined(assessment.matched_skills)}",
        (
            "有用户确认或可核验证据的技能："
            f"{joined(assessment.verified_matched_skills)}"
        ),
        f"仅画像声明、待补证据：{joined(assessment.evidence_gap_skills)}",
        f"短期可补技能：{joined(assessment.quick_learn_gaps)}",
        f"硬性或深层缺口：{joined(assessment.blocking_gaps)}",
        f"待调查信息：{joined(assessment.research_gaps)}",
        "\n招聘要求摘要：\n- " + "\n- ".join(assessment.requirement_summary),
        "\n竞争可达性依据：\n- " + "\n- ".join(assessment.competition_factors),
        "\n面试重点：\n- " + "\n- ".join(assessment.likely_interview_questions),
        "\n准备计划：\n- " + "\n- ".join(assessment.short_preparation_plan),
        "\n建议向HR确认：\n- " + "\n- ".join(assessment.hr_questions),
        "\n公司情报检索词：\n- " + "\n- ".join(assessment.research_queries),
    ]
    return "\n".join(sections)


def build_recruiter_context(
    profile: CandidateProfile,
    opportunity: JobOpportunity,
    assessment: OpportunityAssessment,
) -> str:
    external_salary_min, external_salary_max = _external_salary_target(profile)
    return "\n".join(
        (
            "【当前求职者档案】",
            f"教育与专业：{profile.education}，{profile.major}",
            f"目标方向：{'、'.join(profile.target_roles) or '尚未填写'}",
            f"核心技能：{'、'.join(profile.skills) or '尚未填写'}",
            f"能力摘要：{profile.capability_summary or '尚未由用户确认'}",
            f"项目经历：{profile.projects or '尚未填写'}",
            f"工作经历：{profile.work_experience or '尚未填写'}",
            f"地点：{'、'.join(profile.preferred_cities) or '未限定'}",
            (
                "对外核心薪资目标："
                f"{external_salary_min or '?'}-"
                f"{external_salary_max or '?'}K/月"
            ),
            (
                "优先工作场景："
                f"{'、'.join(profile.preferred_work_scenarios) or '未限定'}"
            ),
            "",
            "【当前岗位】",
            f"{opportunity.company_name}｜{opportunity.job_title}｜{opportunity.city}｜{opportunity.salary_text}",
            f"匹配结论：{assessment.total_score}/100，{assessment.recommendation}",
            (
                "可直接举证："
                f"{'、'.join(assessment.verified_matched_skills) or '暂无已确认的技能证据'}"
            ),
            f"短期可补：{'、'.join(assessment.quick_learn_gaps) or '暂无'}",
            (
                "不可擅自承诺："
                f"{'、'.join(_unique([*assessment.blocking_gaps, *assessment.evidence_gap_skills])) or '暂无已识别项'}"
            ),
            "",
            "【沟通规则】",
            "只使用档案中已经确认的事实；不要虚构项目、工作年限、学历或熟练程度。",
            "遇到薪资、入职时间、工作地点、合同和Offer决定时生成草稿并等待用户确认。",
            "优先说明与岗位最相关的证据，并主动确认团队、职责、流程、工作时长和下一步安排。",
        )
    )
