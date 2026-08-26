from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import json

from .boss_job_adapter import BossJobAdapter
from .career_models import CandidateProfile


SEARCH_PLAN_SCHEMA_VERSION = 5
DIRECTION_SCOPE_PREFIX = "direction:"


CITY_CODES = {
    "济南": "101120100",
    "全国": "100010000",
    "北京": "101010100",
    "上海": "101020100",
    "广州": "101280100",
    "深圳": "101280600",
    "杭州": "101210100",
    "南京": "101190100",
    "成都": "101270100",
    "武汉": "101200100",
    "西安": "101110100",
}


@dataclass(frozen=True, slots=True)
class SearchDirection:
    direction_id: str
    label: str
    priority: int
    keywords: tuple[str, ...]
    rationale: str


AUTOMATION_SEARCH_DIRECTIONS = (
    SearchDirection(
        "vertical_ai_transformation",
        "传统与垂直行业 AI 智能体化",
        110,
        (
            "AI解决方案工程师",
            "AI应用落地工程师",
            "智能体应用开发工程师",
            "大模型应用开发工程师",
            "企业智能化工程师",
            "数字化转型工程师",
            "RPA开发工程师",
        ),
        "优先寻找能把AI智能体、知识库和自动化流程落到真实行业业务的岗位。",
    ),
    SearchDirection(
        "ai_software",
        "AI应用与软件工程",
        105,
        ("AI应用工程师", "AI Agent工程师", "Python开发工程师"),
        "保留AI原生与互联网公司的应用工程岗位，不因行业偏好而排除。",
    ),
    SearchDirection(
        "industrial_intelligence",
        "工业智能与智能制造",
        98,
        ("工业AI工程师", "智能制造工程师", "工业互联网工程师", "机器视觉工程师"),
        "自动化专业与AI、视觉、工业软件的典型结合方向。",
    ),
    SearchDirection(
        "automation_control",
        "自动化与控制",
        94,
        ("自动化工程师", "控制算法工程师", "运动控制工程师", "过程控制工程师"),
        "与自动化专业基础直接相关，优先寻找全职和应届岗位。",
    ),
    SearchDirection(
        "robotics",
        "机器人与具身智能",
        96,
        ("机器人控制工程师", "机器人算法工程师", "具身智能工程师"),
        "控制、感知、规划与现有AI项目可以形成交叉优势。",
    ),
    SearchDirection(
        "simulation_digital_twin",
        "仿真与数字孪生",
        88,
        ("仿真工程师", "数字孪生工程师", "系统建模工程师"),
        "适合控制系统、模型分析和工程软件方向。",
    ),
    SearchDirection(
        "embedded_control",
        "嵌入式与控制软件",
        86,
        ("嵌入式软件工程师", "控制软件工程师", "上位机开发工程师"),
        "扩大到设备侧软件和控制系统实现，但需要核验C/C++基础。",
    ),
    SearchDirection(
        "test_engineering",
        "测试开发与自动化测试",
        82,
        ("测试开发工程师", "自动化测试工程师"),
        "浏览器和桌面自动化项目可以作为工程能力证据。",
    ),
    SearchDirection(
        "autonomous_energy",
        "智能驾驶与新能源控制",
        80,
        ("智能驾驶控制算法", "新能源控制算法", "BMS算法工程师"),
        "属于自动化相邻高成长方向，作为扩展搜索而非默认强匹配。",
    ),
    SearchDirection(
        "data_quant",
        "数据与量化探索",
        70,
        ("数据分析工程师", "量化研究工程师"),
        "结合数据分析和回测兴趣，作为探索方向保留。",
    ),
)

REMOTE_ONLY_SEARCH_DIRECTIONS = (
    SearchDirection(
        "remote_digital_execution",
        "可由电脑完整交付的远程数字任务",
        112,
        (
            "大模型评测",
            "数据处理",
            "数据标注",
            "文档处理",
            "技术写作",
            "视频剪辑",
            "字幕制作",
            "内容审核",
            "日语笔译",
        ),
        "只保留明确远程、居家或线上办公，且产出可以通过电脑完成的岗位。",
    ),
    SearchDirection(
        "remote_human_services",
        "允许人工履约的远程服务工作",
        100,
        (
            "在线老师",
            "线上家教",
            "在线客服",
            "远程客服",
            "口语翻译",
            "课程顾问",
            "电话销售",
            "线上主播",
        ),
        "保留明确远程且需要授课、沟通、口译、咨询或出镜等人工履约的岗位。",
    ),
)

ALL_SEARCH_DIRECTIONS = (
    *REMOTE_ONLY_SEARCH_DIRECTIONS,
    *AUTOMATION_SEARCH_DIRECTIONS,
)

DIRECTION_SIGNAL_TERMS = {
    "vertical_ai_transformation": (
        "ai解决方案",
        "ai应用落地",
        "智能体应用",
        "大模型应用",
        "企业智能化",
        "数字化转型",
        "rpa",
        "业务流程智能化",
    ),
    "automation_control": ("自动化", "控制", "dcs", "scada"),
    "robotics": ("机器人", "具身", "ros"),
    "ai_software": ("ai", "人工智能", "agent", "智能体", "大模型", "llm", "python开发"),
    "industrial_intelligence": ("智能制造", "工业ai", "工业互联网", "机器视觉", "mes"),
    "simulation_digital_twin": ("仿真", "数字孪生", "系统建模"),
    "embedded_control": ("嵌入式", "控制软件", "上位机", "单片机"),
    "test_engineering": ("测试开发", "自动化测试", "测试工程"),
    "autonomous_energy": ("智能驾驶", "自动驾驶", "新能源", "bms"),
    "data_quant": ("数据分析", "量化"),
}


def search_direction_by_id(direction_id: str) -> SearchDirection | None:
    normalized = direction_id.strip()
    return next(
        (
            direction
            for direction in ALL_SEARCH_DIRECTIONS
            if direction.direction_id == normalized
        ),
        None,
    )


def direction_scope_id(direction_id: str) -> str:
    direction = search_direction_by_id(direction_id)
    if direction is None:
        raise ValueError("求职方向不存在")
    return f"{DIRECTION_SCOPE_PREFIX}{direction.direction_id}"


def parse_direction_scope(value: str) -> SearchDirection | None:
    normalized = value.strip()
    if not normalized.startswith(DIRECTION_SCOPE_PREFIX):
        return None
    return search_direction_by_id(normalized[len(DIRECTION_SCOPE_PREFIX) :])


def opportunity_direction_ids(opportunity: object) -> tuple[str, ...]:
    """Return persisted discovery directions, with deterministic legacy inference."""

    persisted = tuple(
        dict.fromkeys(
            str(item).strip()
            for item in getattr(opportunity, "search_direction_ids", ())
            if str(item).strip()
        )
    )
    if persisted:
        return persisted
    text = " ".join(
        (
            str(getattr(opportunity, "job_title", "")),
            str(getattr(opportunity, "jd_text", "")),
        )
    ).casefold()
    inferred = []
    for direction in ALL_SEARCH_DIRECTIONS:
        signals = (
            *direction.keywords,
            *DIRECTION_SIGNAL_TERMS.get(direction.direction_id, ()),
        )
        if any(signal.casefold() in text for signal in signals):
            inferred.append(direction.direction_id)
    return tuple(inferred)


def opportunity_matches_direction(opportunity: object, direction_id: str) -> bool:
    return direction_id.strip() in opportunity_direction_ids(opportunity)


def build_broad_search_plan(
    profile: CandidateProfile,
    *,
    limit: int = 40,
) -> dict[str, object]:
    """Create a remote-first queue, then local full-time Beijing/Jinan tasks."""
    maximum = max(1, min(limit, 200))
    tasks: list[dict[str, object]] = []
    seen: set[tuple[str, str, str]] = set()
    prioritized_directions = sorted(
        ALL_SEARCH_DIRECTIONS,
        key=lambda direction: (
            -_effective_direction_priority(profile, direction),
            direction.direction_id,
        ),
    )
    # Remote work is a separate nationwide lane. The visible-card adapter also
    # requires an explicit remote marker in each result, so the query wording
    # cannot silently broaden into ordinary on-site part-time jobs.
    for direction in prioritized_directions:
        effective_priority = _effective_direction_priority(profile, direction)
        for keyword in direction.keywords:
            remote_keyword = f"远程办公 {keyword}"
            key = (remote_keyword.casefold(), "全国", "remote")
            if key in seen:
                continue
            seen.add(key)
            tasks.append(
                _task_payload(
                    profile=profile,
                    direction=direction,
                    priority=effective_priority + 20,
                    keyword=remote_keyword,
                    city="全国",
                    city_mode="远程不限城市",
                    employment_type="远程兼职或全职",
                    rationale=(
                        f"{direction.rationale} 只接收搜索卡片明确标注远程、居家或线上办公的结果。"
                    ),
                )
            )
            if len(tasks) >= maximum:
                return _payload(tasks)

    local_city_order = list(
        dict.fromkeys(
            [
                city
                for city in [*profile.preferred_cities, "北京", "济南"]
                if city in {"北京", "济南"}
            ]
        )
    )
    for direction in sorted(
        AUTOMATION_SEARCH_DIRECTIONS,
        key=lambda value: (-_effective_direction_priority(profile, value), value.direction_id),
    ):
        effective_priority = _effective_direction_priority(profile, direction)
        for keyword in direction.keywords:
            for city in local_city_order:
                key = (keyword.casefold(), city, "local")
                if key in seen:
                    continue
                seen.add(key)
                tasks.append(
                    _task_payload(
                        profile=profile,
                        direction=direction,
                        priority=effective_priority,
                        keyword=keyword,
                        city=city,
                        city_mode="本地全职",
                        employment_type="全职优先",
                        rationale=direction.rationale,
                    )
                )
                if len(tasks) >= maximum:
                    return _payload(tasks)
    return _payload(tasks)


def _task_payload(
    *,
    profile: CandidateProfile,
    direction: SearchDirection,
    priority: int,
    keyword: str,
    city: str,
    city_mode: str,
    employment_type: str,
    rationale: str,
) -> dict[str, object]:
    return {
        "taskId": _task_id(
            direction_id=direction.direction_id,
            keyword=keyword,
            city=city,
            employment_type=employment_type,
        ),
        "directionId": direction.direction_id,
        "direction": direction.label,
        "priority": priority,
        "keyword": keyword,
        "city": city,
        "cityMode": city_mode,
        "employmentType": employment_type,
        "searchUrl": BossJobAdapter.build_search_url(keyword, CITY_CODES[city]),
        "rationale": rationale,
        "preferenceDriven": (
            direction.direction_id == "vertical_ai_transformation"
            and bool(profile.preferred_work_scenarios)
        ),
    }


def _task_id(
    *,
    direction_id: str,
    keyword: str,
    city: str,
    employment_type: str,
) -> str:
    """Return a stable identity that survives harmless plan reordering."""
    material = {
        "adapterId": BossJobAdapter.adapter_id,
        "city": city.strip(),
        "cityCode": CITY_CODES[city],
        "directionId": direction_id.strip(),
        "employmentType": employment_type.strip(),
        "keyword": keyword.strip().casefold(),
        "schemaVersion": SEARCH_PLAN_SCHEMA_VERSION,
    }
    encoded = json.dumps(
        material,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return f"boss_task_v{SEARCH_PLAN_SCHEMA_VERSION}_{sha256(encoded).hexdigest()[:16]}"


def _effective_direction_priority(
    profile: CandidateProfile,
    direction: SearchDirection,
) -> int:
    priority = direction.priority
    if (
        direction.direction_id == "vertical_ai_transformation"
        and profile.preferred_work_scenarios
    ):
        priority += 20
    target_text = " ".join(profile.target_roles).casefold()
    if any(keyword.casefold() in target_text for keyword in direction.keywords):
        priority += 10
    return priority


def _payload(tasks: list[dict[str, object]]) -> dict[str, object]:
    plan_material = {
        "schemaVersion": SEARCH_PLAN_SCHEMA_VERSION,
        # Plan identity describes membership. Execution order remains in tasks,
        # but harmless reordering of the same members must not invent a new plan.
        "taskIds": sorted(str(task["taskId"]) for task in tasks),
    }
    encoded = json.dumps(
        plan_material,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    plan_id = (
        f"boss_broad_v{SEARCH_PLAN_SCHEMA_VERSION}_"
        f"{sha256(encoded).hexdigest()[:16]}"
    )
    return {
        "planId": plan_id,
        "planSchemaVersion": SEARCH_PLAN_SCHEMA_VERSION,
        "tasks": tasks,
        "directionCount": len({str(task["directionId"]) for task in tasks}),
        "keywordCount": len({str(task["keyword"]) for task in tasks}),
        "cityCount": len({str(task["city"]) for task in tasks}),
        "executionPolicy": {
            "mode": "串行低频",
            "companyResearch": "发现后仍按单公司串行尽调",
            "cityPreference": "远程岗位不限城市；非远程岗位只搜索北京和济南",
            "employmentType": "所有兼职必须明确远程，薪资不设下限",
            "workScenario": "传统行业智能体化优先，AI原生岗位继续保留",
            "salary": "远程兼职统一不设薪资底线，按岗位相关性与实际履约可行性筛选",
            "outreach": "兼职必须使用逐公司研究后的完整四段式首聊",
            "verification": "遇到平台验证立即暂停，不绕过验证",
        },
    }
