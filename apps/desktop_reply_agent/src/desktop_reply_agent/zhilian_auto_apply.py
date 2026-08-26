from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path
from typing import Any, Iterable
from urllib.parse import urlparse
from uuid import uuid4
import json
import random
import re
import sqlite3
import time

from candidate_platform_plugins import PlatformExecutionApprovalStore

from .browser_automation import (
    BrowserPermission,
    BrowserRuntime,
    BrowserSessionOptions,
)


ZHILIAN_PLATFORM_ID = "zhilian_candidate"
ZHILIAN_PART_TIME_PLATFORM_ID = "zhilian_candidate_part_time"
ZHILIAN_ALLOWED_PROFILE_IDS = frozenset(
    {ZHILIAN_PLATFORM_ID, ZHILIAN_PART_TIME_PLATFORM_ID}
)
ZHILIAN_PLUGIN_NAME = "zhilian_candidate"
ZHILIAN_HOME_URL = "https://www.zhaopin.com/"
ZHILIAN_SCHEDULE_URL = "https://i.zhaopin.com/schedule"
ZHILIAN_ALLOWED_HOSTS = frozenset(
    {
        "www.zhaopin.com",
        "sou.zhaopin.com",
        "i.zhaopin.com",
        "passport.zhaopin.com",
    }
)


def zhilian_account_scope(profile_id: str) -> str:
    normalized = str(profile_id).strip()
    if normalized not in ZHILIAN_ALLOWED_PROFILE_IDS:
        raise ValueError("智联账号浏览器档案不在项目白名单中")
    return f"project_browser_profile:{normalized}"

_STRONG_SECURITY_TEXT_MARKERS = (
    "请输入验证码",
    "请完成验证",
    "请进行验证",
    "安全验证",
    "滑动验证",
    "拖动滑块",
    "真人验证",
    "身份验证",
    "访问异常",
    "操作频繁",
    "异常访问",
    "访问受限",
    "账号风险",
)
_WEAK_SECURITY_TEXT_MARKERS = (
    "验证码",
    "captcha",
    "geetest",
)
_SECURITY_URL_MARKERS = ("captcha", "geetest", "verify", "verification")
_VISIBLE_SECURITY_CONTROL_SELECTORS = (
    "input[placeholder*='验证码']",
    "input[aria-label*='验证码']",
    "[class*='geetest_']",
    "[id*='captcha']",
    "[class*='captcha']",
    "iframe[src*='captcha']",
    "iframe[src*='geetest']",
)
_TERMINAL_LISTING_MARKERS = (
    "该职位已失效",
    "职位已失效",
    "职位已下线",
    "停止招聘",
    "招聘已结束",
    "职位不存在",
)
_REMOTE_MARKERS = (
    "远程办公",
    "居家办公",
    "在家办公",
    "可远程",
    "支持远程",
    "全远程",
    "远程兼职",
)
_NON_REMOTE_MARKERS = (
    "不支持远程",
    "不接受远程",
    "不可远程",
    "必须到岗",
    "需要到岗",
    "需到岗",
    "线下办公",
    "现场办公",
    "驻场办公",
    "固定店面",
    "固定门店",
    "到店工作",
    "需要到店",
    "需到店",
    "门店坐班",
    "线下坐班",
    "现场坐班",
    "需要坐班",
    "需坐班",
    "必须坐班",
    "需要驻场",
    "需驻场",
    "必须驻场",
    "线下执行",
    "上门工作",
    "需要上门",
    "需上门",
)
_NEGATED_NON_REMOTE_MARKERS = (
    "无需到店",
    "不需要到店",
    "无需到岗",
    "不需要到岗",
    "无需坐班",
    "不需要坐班",
    "不坐班",
    "无需驻场",
    "不需要驻场",
    "无需上门",
    "不需要上门",
)
_NON_MONTHLY_COMPENSATION_UNITS = (
    "元/天",
    "元/时",
    "元/小时",
    "元/次",
    "元/单",
    "元/篇",
    "元/条",
    "元/分钟",
    "元/字",
    "元/项目",
)
_NEGOTIABLE_MARKERS = ("面议", "薪资面议")

_PRIMARY_RELEVANCE_TERMS = (
    "ai agent",
    "agent开发",
    "智能体",
    "多agent",
    "multi-agent",
    "大模型应用",
    "llm应用",
    "rag",
    "知识库",
    "tool calling",
    "function calling",
    "mcp",
    "ai全栈",
    "ai平台",
    "agent评测",
    "大模型评测",
)
_ADJACENT_RELEVANCE_TERMS = (
    "python",
    "fastapi",
    "langchain",
    "langgraph",
    "dify",
    "react",
    "typescript",
    "工作流",
    "流程自动化",
    "企业ai",
    "模型应用",
    "检索增强",
    "向量数据库",
    "评测工具",
    "数据平台",
    "企业系统集成",
)
_GENERIC_AI_TECHNICAL_TITLE_TERMS = (
    "开发",
    "工程师",
    "算法",
    "模型",
    "平台",
    "全栈",
    "产品",
    "数据",
    "评测",
    "测试",
    "自动化",
    "研发",
)
_EXCLUDED_TITLE_TERMS = (
    "销售",
    "推广",
    "数据采集",
    "电话客服",
    "主播",
    "语音岗位",
    "语音转写",
    "音频转写",
    "配音",
    "新媒体运营",
    "内容运营",
    "社群运营",
    "用户运营",
    "产品运营",
    "电商运营",
    "直播运营",
    "短视频运营",
    "编导",
    "账号运营",
    "社区运营",
    "市场运营",
    "活动运营",
    "运营专员",
    "运营助理",
    "运营经理",
    "运营",
    "内容发布",
    "发视频",
    "视频发布",
    "账号管理",
    "在线客服",
    "客服专员",
    "客服兼职",
    "老师",
    "教师",
    "无需教资",
    "家教",
    "讲师",
    "助教",
    "授课",
    "陪练",
    "行业专家",
    "结构工程师",
    "对日开发",
    "平面设计",
    "视觉设计",
    "配送员",
    "骑手",
    "安检员",
    "店员",
    "营业员",
    "服务员",
    "理货员",
    "分拣员",
    "搬运工",
    "地推",
    "硬件工程师",
    "电路设计",
    "嵌入式硬件",
    "机械设计",
    "行政",
    "财务",
)
_CODE_EXEMPTABLE_TITLE_TERMS = ("运营", "数据采集")
_TITLE_CODE_EXEMPTION_MARKERS = (
    "开发",
    "编程",
    "代码",
    "自动化",
    "脚本",
    "爬虫",
)


def _utc_now_text() -> str:
    return datetime.now(timezone.utc).isoformat()


def _canonical_hash(value: object) -> str:
    return sha256(
        json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()


def _normalized_text(value: object) -> str:
    return " ".join(str(value or "").split())


def _allowed_zhilian_url(value: str) -> str:
    normalized = str(value).strip()
    parsed = urlparse(normalized)
    host = str(parsed.hostname or "").casefold()
    if (
        parsed.scheme != "https"
        or host not in ZHILIAN_ALLOWED_HOSTS
        or parsed.username
        or parsed.password
        or parsed.port not in {None, 443}
    ):
        raise ValueError("智联自动投递器拒绝非HTTPS、非白名单或带凭据的网址")
    return normalized


def validate_zhilian_url(value: str) -> str:
    """Validate one exact HTTPS URL inside the Zhilian allowlist."""

    return _allowed_zhilian_url(value)


def file_sha256(path: Path) -> str:
    digest = sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def salary_monthly_bounds(text: str) -> tuple[int, int] | None:
    """Return a conservative monthly salary range in RMB.

    Daily/hourly/intern allowances are deliberately not converted into a
    monthly promise. Negotiable salaries remain ``None`` and are handled by a
    separate high-relevance gate.
    """

    normalized = (
        _normalized_text(text)
        .replace("～", "-")
        .replace("~", "-")
        .replace("—", "-")
        .replace("–", "-")
        .replace("至", "-")
    )
    if not normalized or any(marker in normalized for marker in _NEGOTIABLE_MARKERS):
        return None
    if any(unit in normalized.casefold() for unit in ("元/天", "元/时", "元/小时")):
        return None
    patterns = (
        (r"(\d+(?:\.\d+)?)\s*-\s*(\d+(?:\.\d+)?)\s*万", 10_000),
        (r"(\d+(?:\.\d+)?)\s*-\s*(\d+(?:\.\d+)?)\s*[千kK]", 1_000),
        (r"(?<!\d)(\d{1,6})\s*-\s*(\d{1,6})\s*元(?:/月|每月)", 1),
        (r"(?<!\d)(\d{4,6})\s*-\s*(\d{4,6})\s*元?(?:/月|每月)?", 1),
        (r"(\d+(?:\.\d+)?)\s*万\s*以上", 10_000),
        (r"(\d+(?:\.\d+)?)\s*[千kK]\s*以上", 1_000),
    )
    for pattern, multiplier in patterns:
        match = re.search(pattern, normalized)
        if match is None:
            continue
        low = int(float(match.group(1)) * multiplier)
        high = (
            int(float(match.group(2)) * multiplier)
            if match.lastindex and match.lastindex >= 2
            else low
        )
        return (min(low, high), max(low, high))
    exact = re.search(r"(?<!\d)(\d{1,6})\s*元(?:/月|每月)", normalized)
    if exact:
        value = int(exact.group(1))
        return value, value
    exact = re.search(r"(?<!\d)(\d{4,6})\s*元", normalized)
    if exact:
        value = int(exact.group(1))
        return value, value
    return None


def extract_detail_header_facts(
    top_text: str,
    bottom_text: str,
) -> tuple[str, str, str]:
    """Extract salary, location and update time from the detail-page header.

    Zhilian renders these facts in two stable header containers.  Keeping the
    location tied to the salary row avoids mistaking a company address or a
    city mentioned in the description for the actual job location.
    """

    top = "\n".join(line.strip() for line in str(top_text).splitlines() if line.strip())
    bottom_lines = [
        line.strip() for line in str(bottom_text).splitlines() if line.strip()
    ]
    updated_match = re.search(
        r"(?:更新时间|更新于|发布于)\s*[:：]?\s*([^\n]{1,40})",
        top,
    )
    updated = _normalized_text(updated_match.group(1) if updated_match else "")
    salary_index = next(
        (
            index
            for index, line in enumerate(bottom_lines)
            if salary_monthly_bounds(line) is not None
            or any(marker in line for marker in _NEGOTIABLE_MARKERS)
        ),
        -1,
    )
    if salary_index < 0:
        return "", "", updated
    salary = _normalized_text(bottom_lines[salary_index])
    location = (
        _normalized_text(bottom_lines[salary_index + 1])
        if salary_index + 1 < len(bottom_lines)
        else ""
    )
    return salary, location, updated


def search_url_for_city(value: str, city_code: str) -> str:
    """Bind an exact Zhilian search URL to the configured job city."""

    normalized = _allowed_zhilian_url(value)
    parsed = urlparse(normalized)
    path, replacements = re.subn(
        r"/sou/jl\d+(?=/|$)",
        f"/sou/jl{city_code}",
        parsed.path,
        count=1,
    )
    if replacements != 1:
        raise ValueError("智联搜索入口没有可核验的城市编码")
    return _allowed_zhilian_url(parsed._replace(path=path).geturl())


def plan_attachment_resume_selection(
    payload: object,
    expected_file_name: str,
) -> dict[str, object]:
    """Resolve one exact audited resume from Zhilian's account-scoped list.

    This is a read-only selection plan.  It distinguishes an already selected
    default from a different available resume without silently changing the
    account.  A later platform adapter may consume ``set_default_required``
    only through the serial controller and its own write receipt.
    """

    if not isinstance(payload, dict):
        raise ValueError("智联附件简历清单响应不是对象")
    if str(payload.get("statusCode", "")) != "200":
        raise ValueError("智联附件简历清单没有返回成功状态")
    data = payload.get("data")
    if not isinstance(data, dict):
        raise ValueError("智联附件简历清单缺少 data")
    if str(data.get("defaultAttachmentType", "")).casefold() != "attachment":
        raise ValueError("智联当前默认投递类型不是附件简历")
    default_file_id = str(data.get("defaultAttachmentPath", "")).strip()
    if not default_file_id:
        raise ValueError("智联附件简历清单缺少默认文件标识")
    files = data.get("fileList")
    if not isinstance(files, list):
        raise ValueError("智联附件简历清单缺少 fileList")
    expected = _normalized_text(expected_file_name)
    matching = [
        item
        for item in files
        if isinstance(item, dict)
        and _normalized_text(item.get("fileName", "")) == expected
    ]
    if not matching:
        raise ValueError("智联附件简历清单中没有预期 PDF 文件")
    if len(matching) != 1:
        raise ValueError("智联存在多个同名附件简历，无法唯一选择")
    selected = matching[0]
    file_id = str(selected.get("fileId", "")).strip()
    if not file_id:
        raise ValueError("智联预期附件简历缺少文件标识")
    if str(selected.get("status", "")) != "1":
        raise ValueError("智联预期附件简历当前不可用")
    if str(selected.get("auditStatus", "")) != "1":
        raise ValueError("智联预期附件简历尚未通过平台状态核验")
    is_default = file_id == default_file_id
    return {
        "fileName": expected,
        "fileId": file_id,
        "defaultFileId": default_file_id,
        "availableCount": len(files),
        "isDefault": is_default,
        "selectionAction": (
            "use_current_default" if is_default else "set_default_required"
        ),
        "defaultAttachmentType": "attachment",
        "status": (
            "verified_default_attachment"
            if is_default
            else "verified_available_attachment"
        ),
    }


def validate_default_attachment_resume(
    payload: object,
    expected_file_name: str,
) -> dict[str, object]:
    """Require the exact resume to already be Zhilian's audited default."""

    selection = plan_attachment_resume_selection(payload, expected_file_name)
    if selection["selectionAction"] != "use_current_default":
        raise ValueError("智联预期 PDF 存在，但不是当前默认投递附件")
    return selection


def parse_update_time(text: str, *, now: datetime | None = None) -> datetime | None:
    current = (now or datetime.now().astimezone()).astimezone()
    normalized = _normalized_text(text)
    if not normalized:
        return None
    if any(marker in normalized for marker in ("刚刚", "今天", "今日")):
        return current
    if "昨天" in normalized or "昨日" in normalized:
        return current - timedelta(days=1)
    days = re.search(r"(\d{1,3})\s*天前", normalized)
    if days:
        return current - timedelta(days=int(days.group(1)))
    absolute = re.search(r"(20\d{2})[-/.年](\d{1,2})[-/.月](\d{1,2})", normalized)
    if absolute:
        try:
            return current.replace(
                year=int(absolute.group(1)),
                month=int(absolute.group(2)),
                day=int(absolute.group(3)),
                hour=0,
                minute=0,
                second=0,
                microsecond=0,
            )
        except ValueError:
            return None
    month_day = re.search(r"(?<!\d)(\d{1,2})\s*月\s*(\d{1,2})\s*日", normalized)
    if month_day:
        try:
            candidate = current.replace(
                month=int(month_day.group(1)),
                day=int(month_day.group(2)),
                hour=0,
                minute=0,
                second=0,
                microsecond=0,
            )
        except ValueError:
            return None
        if candidate > current + timedelta(days=7):
            candidate = candidate.replace(year=candidate.year - 1)
        return candidate
    return None


@dataclass(frozen=True, slots=True)
class ZhilianAutoApplyConfig:
    keywords: tuple[str, ...]
    resume_path: str
    resume_sha256: str
    profile_id: str = ZHILIAN_PLATFORM_ID
    default_resume_name: str = "简历（1）.pdf"
    resume_page_url: str = "https://i.zhaopin.com/resume"
    minimum_monthly_salary: int = 10_000
    maximum_age_days: int = 62
    ignore_update_time: bool = False
    minimum_interval_seconds: int = 30
    interval_jitter_seconds: int = 0
    maximum_applications: int = 30
    maximum_results_per_keyword: int = 60
    maximum_scroll_rounds: int = 5
    search_city_code: str = "530"
    non_remote_cities: tuple[str, ...] = ("北京",)
    allow_nationwide_remote: bool = True
    allow_unknown_location: bool = False
    require_remote: bool = False
    required_engagement_terms: tuple[str, ...] = ()
    allow_non_monthly_compensation: bool = False
    allow_negotiable_high_relevance: bool = True
    negotiable_minimum_relevance: int = 8
    minimum_relevance: int = 4
    browser_visible: bool = True
    primary_terms: tuple[str, ...] = _PRIMARY_RELEVANCE_TERMS
    adjacent_terms: tuple[str, ...] = _ADJACENT_RELEVANCE_TERMS
    excluded_title_terms: tuple[str, ...] = _EXCLUDED_TITLE_TERMS

    @classmethod
    def from_json(cls, path: Path) -> "ZhilianAutoApplyConfig":
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
        if not isinstance(payload, dict):
            raise ValueError("智联自动投递配置根节点必须是对象")

        def values(name: str, default: Iterable[str]) -> tuple[str, ...]:
            raw = payload.get(name, list(default))
            if not isinstance(raw, list):
                raise ValueError(f"{name}必须是字符串数组")
            return tuple(
                dict.fromkeys(
                    _normalized_text(item)
                    for item in raw
                    if _normalized_text(item)
                )
            )

        config = cls(
            keywords=values("keywords", ()),
            resume_path=str(payload.get("resumePath", "")).strip(),
            resume_sha256=str(payload.get("resumeSha256", "")).strip().casefold(),
            profile_id=str(
                payload.get("profileId", ZHILIAN_PLATFORM_ID)
            ).strip(),
            default_resume_name=str(
                payload.get("defaultResumeName", "简历（1）.pdf")
            ).strip(),
            resume_page_url=str(
                payload.get("resumePageUrl", "https://i.zhaopin.com/resume")
            ).strip(),
            minimum_monthly_salary=int(payload.get("minimumMonthlySalary", 10_000)),
            maximum_age_days=int(payload.get("maximumAgeDays", 62)),
            ignore_update_time=payload.get("ignoreUpdateTime", False) is True,
            minimum_interval_seconds=int(payload.get("minimumIntervalSeconds", 30)),
            interval_jitter_seconds=int(payload.get("intervalJitterSeconds", 0)),
            maximum_applications=int(payload.get("maximumApplications", 30)),
            maximum_results_per_keyword=int(
                payload.get("maximumResultsPerKeyword", 60)
            ),
            maximum_scroll_rounds=int(payload.get("maximumScrollRounds", 5)),
            search_city_code=str(payload.get("searchCityCode", "530")).strip(),
            non_remote_cities=values("nonRemoteCities", ("北京",)),
            allow_nationwide_remote=(
                payload.get("allowNationwideRemote", True) is True
            ),
            allow_unknown_location=payload.get("allowUnknownLocation", False) is True,
            require_remote=payload.get("requireRemote", False) is True,
            required_engagement_terms=values("requiredEngagementTerms", ()),
            allow_non_monthly_compensation=(
                payload.get("allowNonMonthlyCompensation", False) is True
            ),
            allow_negotiable_high_relevance=(
                payload.get("allowNegotiableHighRelevance", True) is True
            ),
            negotiable_minimum_relevance=int(
                payload.get("negotiableMinimumRelevance", 8)
            ),
            minimum_relevance=int(payload.get("minimumRelevance", 4)),
            browser_visible=payload.get("browserVisible", True) is True,
            primary_terms=values("primaryTerms", _PRIMARY_RELEVANCE_TERMS),
            adjacent_terms=values("adjacentTerms", _ADJACENT_RELEVANCE_TERMS),
            excluded_title_terms=values(
                "excludedTitleTerms", _EXCLUDED_TITLE_TERMS
            ),
        )
        config.validate()
        return config

    def validate(self) -> None:
        if not self.keywords or len(self.keywords) > 20:
            raise ValueError("智联自动投递需要1至20个搜索关键词")
        if any(len(value) > 100 for value in self.keywords):
            raise ValueError("智联搜索关键词不能超过100个字符")
        resume = Path(self.resume_path).expanduser().resolve(strict=True)
        if resume.suffix.casefold() != ".pdf":
            raise ValueError("智联自动投递只允许当前默认PDF简历")
        expected_hash = self.resume_sha256.casefold()
        if not re.fullmatch(r"[0-9a-f]{64}", expected_hash):
            raise ValueError("智联默认简历哈希必须是SHA-256")
        if file_sha256(resume) != expected_hash:
            raise ValueError("智联默认简历文件哈希与配置不一致")
        zhilian_account_scope(self.profile_id)
        _allowed_zhilian_url(self.resume_page_url)
        if not 0 <= self.minimum_monthly_salary <= 1_000_000:
            raise ValueError("最低月薪超出安全范围")
        if not 1 <= self.maximum_age_days <= 366:
            raise ValueError("岗位更新时间窗口必须在1至366天")
        if not 30 <= self.minimum_interval_seconds <= 3_600:
            raise ValueError("智联投递间隔必须在30秒至1小时")
        if not 0 <= self.interval_jitter_seconds <= 300:
            raise ValueError("投递间隔抖动必须在0至300秒")
        if not 1 <= self.maximum_applications <= 200:
            raise ValueError("单次智联投递目标必须在1至200个")
        if not 1 <= self.maximum_results_per_keyword <= 200:
            raise ValueError("每个关键词结果数必须在1至200个")
        if not 0 <= self.maximum_scroll_rounds <= 20:
            raise ValueError("智联搜索滚动轮数必须在0至20")
        if not re.fullmatch(r"\d{1,8}", self.search_city_code):
            raise ValueError("智联搜索城市编码格式无效")
        if not self.non_remote_cities:
            raise ValueError("非远程岗位至少需要一个允许城市")
        if any(len(value) > 100 for value in self.required_engagement_terms):
            raise ValueError("兼职或项目制用工标记不能超过100个字符")

    def public_payload(self) -> dict[str, object]:
        payload = asdict(self)
        payload["resume_path"] = str(Path(self.resume_path).name)
        return payload

    def fingerprint(self) -> str:
        return _canonical_hash(self.public_payload())


@dataclass(frozen=True, slots=True)
class ZhilianJob:
    job_id: str
    url: str
    title: str
    company: str
    salary_text: str
    location_text: str
    updated_text: str
    body_text: str = field(repr=False)
    discovered_keyword: str = ""

    def validate(self) -> None:
        if not re.fullmatch(r"[A-Za-z0-9_-]{6,160}", self.job_id):
            raise ValueError("智联岗位缺少稳定岗位编号")
        _allowed_zhilian_url(self.url)
        if not self.title or not self.company:
            raise ValueError("智联岗位缺少职位或公司名称")


@dataclass(frozen=True, slots=True)
class ZhilianFilterDecision:
    eligible: bool
    reason: str
    relevance: int
    salary_low: int | None
    salary_high: int | None
    updated_at: str
    negotiable: bool
    remote: bool

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


def evaluate_job(
    job: ZhilianJob,
    config: ZhilianAutoApplyConfig,
    *,
    now: datetime | None = None,
) -> ZhilianFilterDecision:
    title = job.title.casefold()
    body = job.body_text.casefold()
    discovered_keyword = job.discovered_keyword.casefold().strip()
    if discovered_keyword:
        body = body.replace(discovered_keyword, "")
    combined = f"{title}\n{job.location_text.casefold()}\n{body}"
    primary_hits = [term for term in config.primary_terms if term.casefold() in combined]
    adjacent_hits = [term for term in config.adjacent_terms if term.casefold() in combined]
    title_primary_hits = [term for term in config.primary_terms if term.casefold() in title]
    generic_ai_technical = (
        ("ai" in title or "人工智能" in title)
        and any(term.casefold() in title for term in _GENERIC_AI_TECHNICAL_TITLE_TERMS)
    )
    relevance = min(
        20,
        len(primary_hits) * 2 + len(adjacent_hits) + len(title_primary_hits) * 2,
    )
    if generic_ai_technical:
        relevance = max(1, relevance)
    excluded = next(
        (
            term
            for term in config.excluded_title_terms
            if term.casefold() in title
            and not (
                term in _CODE_EXEMPTABLE_TITLE_TERMS
                and any(marker in title for marker in _TITLE_CODE_EXEMPTION_MARKERS)
            )
        ),
        "",
    )
    if excluded:
        return ZhilianFilterDecision(
            False,
            f"职位名称命中排除方向：{excluded}",
            relevance,
            None,
            None,
            "",
            False,
            False,
        )
    if relevance < config.minimum_relevance or not (
        primary_hits or adjacent_hits or generic_ai_technical
    ):
        return ZhilianFilterDecision(
            False,
            "与目标AI Agent/大模型应用方向相关性不足",
            relevance,
            None,
            None,
            "",
            False,
            False,
        )
    engagement_hit = next(
        (
            term
            for term in config.required_engagement_terms
            if term.casefold() in combined
        ),
        "",
    )
    if config.required_engagement_terms and not engagement_hit:
        return ZhilianFilterDecision(
            False,
            "岗位未明确标注为兼职、项目制、合同制或远程实习",
            relevance,
            None,
            None,
            "",
            False,
            False,
        )
    onsite_text = combined
    for negated_marker in _NEGATED_NON_REMOTE_MARKERS:
        onsite_text = onsite_text.replace(negated_marker.casefold(), " ")
    remote_negative = next(
        (marker for marker in _NON_REMOTE_MARKERS if marker.casefold() in onsite_text),
        "",
    )
    remote = not remote_negative and any(
        marker.casefold() in combined for marker in _REMOTE_MARKERS
    )
    if config.require_remote and not remote:
        reason = (
            f"岗位明确要求线下或到岗：{remote_negative}"
            if remote_negative
            else "岗位没有明确远程办公或居家办公标记"
        )
        return ZhilianFilterDecision(
            False,
            reason,
            relevance,
            None,
            None,
            "",
            False,
            False,
        )
    location_unknown = not job.location_text.strip()
    if (
        location_unknown
        and not config.allow_unknown_location
        and not (remote and config.allow_nationwide_remote)
    ):
        return ZhilianFilterDecision(
            False,
            "工作地点无法确认",
            relevance,
            None,
            None,
            "",
            False,
            remote,
        )
    location_allowed = (
        location_unknown and config.allow_unknown_location
    ) or any(
        city.casefold() in job.location_text.casefold() for city in config.non_remote_cities
    )
    if not location_allowed and not (remote and config.allow_nationwide_remote):
        return ZhilianFilterDecision(
            False,
            "非远程岗位不在允许城市",
            relevance,
            None,
            None,
            "",
            False,
            remote,
        )

    updated_at = parse_update_time(job.updated_text, now=now)
    updated_at_text = updated_at.isoformat() if updated_at is not None else ""
    if not config.ignore_update_time:
        if updated_at is None:
            return ZhilianFilterDecision(
                False,
                "岗位更新时间无法确认",
                relevance,
                None,
                None,
                "",
                False,
                remote,
            )
        current = (now or datetime.now().astimezone()).astimezone()
        if current - updated_at > timedelta(days=config.maximum_age_days):
            return ZhilianFilterDecision(
                False,
                f"岗位更新时间超过{config.maximum_age_days}天",
                relevance,
                None,
                None,
                updated_at_text,
                False,
                remote,
            )

    negotiable = any(marker in job.salary_text for marker in _NEGOTIABLE_MARKERS)
    salary = salary_monthly_bounds(job.salary_text)
    if negotiable:
        if not (
            config.allow_negotiable_high_relevance
            and relevance >= config.negotiable_minimum_relevance
        ):
            return ZhilianFilterDecision(
                False,
                "面议岗位未达到高相关性门槛",
                relevance,
                None,
                None,
                updated_at_text,
                True,
                remote,
            )
        low = high = None
    elif salary is None:
        non_monthly_compensation = any(
            unit.casefold() in job.salary_text.casefold()
            for unit in _NON_MONTHLY_COMPENSATION_UNITS
        )
        if not (
            config.allow_non_monthly_compensation
            and non_monthly_compensation
        ):
            return ZhilianFilterDecision(
                False,
                "月薪区间或兼职计价方式无法确认",
                relevance,
                None,
                None,
                updated_at_text,
                False,
                remote,
            )
        low = high = None
    else:
        low, high = salary
        if low < config.minimum_monthly_salary:
            return ZhilianFilterDecision(
                False,
                f"月薪下限低于{config.minimum_monthly_salary}元",
                relevance,
                low,
                high,
                updated_at_text,
                False,
                remote,
            )
    extended_scope = config.require_remote or bool(
        config.required_engagement_terms
    )
    if config.ignore_update_time:
        accepted_reason = (
            "相关性、用工形式、远程要求、薪资和地点均通过（已按配置忽略更新时间）"
            if extended_scope
            else "相关性、薪资和地点均通过（已按配置忽略更新时间）"
        )
    else:
        accepted_reason = (
            "相关性、用工形式、远程要求、薪资、时间和地点均通过"
            if extended_scope
            else "相关性、薪资、时间和地点均通过"
        )
    return ZhilianFilterDecision(
        True,
        accepted_reason,
        relevance,
        low,
        high,
        updated_at_text,
        negotiable,
        remote,
    )


class ZhilianSafetyStop(RuntimeError):
    def __init__(
        self,
        reason_code: str,
        message: str,
        *,
        unknown_outcome: bool = False,
    ) -> None:
        super().__init__(message)
        self.reason_code = reason_code
        self.unknown_outcome = unknown_outcome


class ZhilianControlStore:
    """Zhilian-only authorization state, isolated from the BOSS controller."""

    def __init__(
        self,
        path: Path,
        *,
        profile_id: str = ZHILIAN_PLATFORM_ID,
    ) -> None:
        self.path = path
        self.profile_id = str(profile_id).strip()
        self.account_scope = zhilian_account_scope(self.profile_id)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as connection:
            connection.executescript(
                """
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS zhilian_control (
                    control_id TEXT PRIMARY KEY
                        CHECK(control_id = 'zhilian_application_only'),
                    armed INTEGER NOT NULL DEFAULT 0,
                    config_hash TEXT NOT NULL DEFAULT '',
                    authorization_id TEXT NOT NULL DEFAULT '',
                    actor TEXT NOT NULL DEFAULT '',
                    note TEXT NOT NULL DEFAULT '',
                    configured_at TEXT NOT NULL DEFAULT '',
                    armed_at TEXT NOT NULL DEFAULT '',
                    disarmed_at TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL
                );
                """
            )
            columns = {
                str(row[1])
                for row in connection.execute(
                    "PRAGMA table_info(zhilian_control)"
                ).fetchall()
            }
            if "authorization_id" not in columns:
                connection.execute(
                    "ALTER TABLE zhilian_control ADD COLUMN "
                    "authorization_id TEXT NOT NULL DEFAULT ''"
                )
            connection.execute(
                """
                INSERT OR IGNORE INTO zhilian_control(
                    control_id, updated_at
                ) VALUES('zhilian_application_only', ?)
                """,
                (_utc_now_text(),),
            )

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=10)
        connection.row_factory = sqlite3.Row
        return connection

    def configure(
        self,
        config_hash: str,
        *,
        actor: str,
        note: str,
    ) -> dict[str, object]:
        normalized_hash = str(config_hash).strip().casefold()
        if not re.fullmatch(r"[0-9a-f]{64}", normalized_hash):
            raise ValueError("智联配置指纹必须是SHA-256")
        now = _utc_now_text()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT armed FROM zhilian_control "
                "WHERE control_id = 'zhilian_application_only'"
            ).fetchone()
            if row is not None and int(row["armed"]) == 1:
                raise ValueError("请先关闭智联自动投递开关，再更改配置")
            connection.execute(
                """
                UPDATE zhilian_control SET config_hash = ?, actor = ?, note = ?,
                    configured_at = ?, updated_at = ?
                WHERE control_id = 'zhilian_application_only'
                """,
                (
                    normalized_hash,
                    _normalized_text(actor)[:100],
                    _normalized_text(note)[:1000],
                    now,
                    now,
                ),
            )
        return self.status()

    def arm(
        self,
        config_hash: str,
        *,
        actor: str,
        note: str,
    ) -> dict[str, object]:
        normalized_hash = str(config_hash).strip().casefold()
        now = _utc_now_text()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM zhilian_control "
                "WHERE control_id = 'zhilian_application_only'"
            ).fetchone()
            if row is None or str(row["config_hash"]) != normalized_hash:
                raise ValueError("智联配置尚未核验或已变化，不能开启")
            connection.execute(
                """
                UPDATE zhilian_control SET armed = 1, authorization_id = ?,
                    actor = ?, note = ?, armed_at = ?, disarmed_at = '',
                    updated_at = ?
                WHERE control_id = 'zhilian_application_only'
                """,
                (
                    uuid4().hex,
                    _normalized_text(actor)[:100],
                    _normalized_text(note)[:1000],
                    now,
                    now,
                ),
            )
        return self.status()

    def disarm(self, *, actor: str, note: str) -> dict[str, object]:
        now = _utc_now_text()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                """
                UPDATE zhilian_control SET armed = 0, authorization_id = '',
                    actor = ?, note = ?, disarmed_at = ?, updated_at = ?
                WHERE control_id = 'zhilian_application_only'
                """,
                (
                    _normalized_text(actor)[:100],
                    _normalized_text(note)[:1000],
                    now,
                    now,
                ),
            )
        return self.status()

    def status(self) -> dict[str, object]:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM zhilian_control "
                "WHERE control_id = 'zhilian_application_only'"
            ).fetchone()
        if row is None:
            raise RuntimeError("智联独立控制记录不存在")
        return {
            "armed": int(row["armed"]) == 1,
            "configHash": str(row["config_hash"]),
            "authorizationId": str(row["authorization_id"]),
            "actor": str(row["actor"]),
            "note": str(row["note"]),
            "configuredAt": str(row["configured_at"]),
            "armedAt": str(row["armed_at"]),
            "disarmedAt": str(row["disarmed_at"]),
            "updatedAt": str(row["updated_at"]),
            "platformScope": ZHILIAN_PLUGIN_NAME,
            "browserProfileId": self.profile_id,
            "accountScope": self.account_scope,
            "actionScope": "application",
            "messagesEnabled": False,
            "independentFromBoss": True,
        }


class ZhilianApplyLedger:
    """Durable Zhilian-only audit ledger and unknown-outcome circuit breaker."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as connection:
            connection.executescript(
                """
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS zhilian_runs (
                    run_id TEXT PRIMARY KEY,
                    mode TEXT NOT NULL,
                    status TEXT NOT NULL,
                    config_hash TEXT NOT NULL,
                    started_at TEXT NOT NULL,
                    completed_at TEXT NOT NULL DEFAULT '',
                    reason TEXT NOT NULL DEFAULT '',
                    successful_applications INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS zhilian_jobs (
                    job_id TEXT PRIMARY KEY,
                    url TEXT NOT NULL,
                    title TEXT NOT NULL,
                    company TEXT NOT NULL,
                    salary_text TEXT NOT NULL DEFAULT '',
                    location_text TEXT NOT NULL DEFAULT '',
                    updated_text TEXT NOT NULL DEFAULT '',
                    relevance INTEGER NOT NULL DEFAULT 0,
                    decision TEXT NOT NULL,
                    reason TEXT NOT NULL DEFAULT '',
                    run_id TEXT NOT NULL,
                    execution_preview_id TEXT NOT NULL DEFAULT '',
                    evidence_hash TEXT NOT NULL DEFAULT '',
                    click_started_at TEXT NOT NULL DEFAULT '',
                    confirmed_at TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS zhilian_jobs_decision_idx
                    ON zhilian_jobs(decision, updated_at);
                CREATE TABLE IF NOT EXISTS zhilian_lease (
                    lease_id TEXT PRIMARY KEY CHECK(lease_id = 'single_sender'),
                    owner_id TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                """
            )

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=10)
        connection.row_factory = sqlite3.Row
        return connection

    def acquire(self, owner_id: str, *, lease_seconds: int = 300) -> bool:
        now = datetime.now(timezone.utc)
        expiry = (now + timedelta(seconds=lease_seconds)).isoformat()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM zhilian_lease WHERE lease_id = 'single_sender'"
            ).fetchone()
            if row is not None:
                existing_expiry = datetime.fromisoformat(str(row["expires_at"]))
                if existing_expiry > now and str(row["owner_id"]) != owner_id:
                    return False
            connection.execute(
                """
                INSERT INTO zhilian_lease(lease_id, owner_id, expires_at, updated_at)
                VALUES('single_sender', ?, ?, ?)
                ON CONFLICT(lease_id) DO UPDATE SET
                    owner_id = excluded.owner_id,
                    expires_at = excluded.expires_at,
                    updated_at = excluded.updated_at
                """,
                (owner_id, expiry, now.isoformat()),
            )
        return True

    def heartbeat(self, owner_id: str, *, lease_seconds: int = 300) -> None:
        now = datetime.now(timezone.utc)
        with self._connect() as connection:
            cursor = connection.execute(
                """
                UPDATE zhilian_lease SET expires_at = ?, updated_at = ?
                WHERE lease_id = 'single_sender' AND owner_id = ?
                """,
                (
                    (now + timedelta(seconds=lease_seconds)).isoformat(),
                    now.isoformat(),
                    owner_id,
                ),
            )
            if cursor.rowcount != 1:
                raise ZhilianSafetyStop("sender_lease_lost", "智联单发送器租约已丢失")

    def release(self, owner_id: str) -> None:
        with self._connect() as connection:
            connection.execute(
                "DELETE FROM zhilian_lease WHERE lease_id = 'single_sender' AND owner_id = ?",
                (owner_id,),
            )

    def unresolved_unknowns(self) -> list[dict[str, object]]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT job_id, url, title, company, reason, click_started_at
                FROM zhilian_jobs WHERE decision IN ('click_started', 'unknown')
                ORDER BY updated_at
                """
            ).fetchall()
        return [dict(row) for row in rows]

    def reconcile_unknown_as_success(
        self,
        job_id: str,
        *,
        reason: str,
    ) -> dict[str, object]:
        """Resolve one no-retry unknown after the account owner confirms success."""

        now = _utc_now_text()
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM zhilian_jobs WHERE job_id = ?",
                (job_id.strip(),),
            ).fetchone()
            if row is None:
                raise ValueError("待对账的智联岗位不存在")
            if str(row["decision"]) not in {"click_started", "unknown"}:
                raise ValueError("只有投递结果不明的岗位才能人工确认为成功")
            connection.execute(
                """
                UPDATE zhilian_jobs
                SET decision = 'success', reason = ?, confirmed_at = ?, updated_at = ?
                WHERE job_id = ? AND decision IN ('click_started', 'unknown')
                """,
                (_normalized_text(reason)[:1000], now, now, job_id.strip()),
            )
            updated = connection.execute(
                "SELECT * FROM zhilian_jobs WHERE job_id = ?",
                (job_id.strip(),),
            ).fetchone()
        return dict(updated)

    def has_terminal_job(self, job_id: str) -> bool:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT decision FROM zhilian_jobs WHERE job_id = ?",
                (job_id,),
            ).fetchone()
        return bool(
            row is not None
            and str(row["decision"]) in {"success", "unknown", "click_started", "already_applied"}
        )

    def has_terminal_match(self, job: ZhilianJob) -> bool:
        """Deduplicate by ID, exact URL, or normalized company-title pair."""

        terminal = ("success", "unknown", "click_started", "already_applied")
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT decision FROM zhilian_jobs
                WHERE decision IN (?, ?, ?, ?)
                  AND (
                    job_id = ? OR url = ? OR (
                      company = ? COLLATE NOCASE
                      AND title = ? COLLATE NOCASE
                    )
                  )
                LIMIT 1
                """,
                (
                    *terminal,
                    job.job_id,
                    job.url,
                    _normalized_text(job.company),
                    _normalized_text(job.title),
                ),
            ).fetchone()
        return row is not None

    def start_run(self, *, mode: str, config_hash: str) -> str:
        run_id = uuid4().hex
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO zhilian_runs(
                    run_id, mode, status, config_hash, started_at
                ) VALUES (?, ?, 'running', ?, ?)
                """,
                (run_id, mode, config_hash, _utc_now_text()),
            )
        return run_id

    def finish_run(
        self,
        run_id: str,
        *,
        status: str,
        reason: str,
        successful_applications: int,
    ) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                UPDATE zhilian_runs SET status = ?, completed_at = ?, reason = ?,
                    successful_applications = ? WHERE run_id = ?
                """,
                (
                    status,
                    _utc_now_text(),
                    _normalized_text(reason)[:1000],
                    int(successful_applications),
                    run_id,
                ),
            )

    def record(
        self,
        job: ZhilianJob,
        *,
        run_id: str,
        decision: str,
        reason: str,
        relevance: int,
        evidence_hash: str = "",
        execution_preview_id: str = "",
    ) -> None:
        now = _utc_now_text()
        click_started_at = now if decision == "click_started" else ""
        confirmed_at = now if decision in {"success", "already_applied"} else ""
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO zhilian_jobs(
                    job_id, url, title, company, salary_text, location_text,
                    updated_text, relevance, decision, reason, run_id,
                    execution_preview_id, evidence_hash, click_started_at,
                    confirmed_at, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(job_id) DO UPDATE SET
                    url = excluded.url,
                    title = excluded.title,
                    company = excluded.company,
                    salary_text = excluded.salary_text,
                    location_text = excluded.location_text,
                    updated_text = excluded.updated_text,
                    relevance = excluded.relevance,
                    decision = excluded.decision,
                    reason = excluded.reason,
                    run_id = excluded.run_id,
                    execution_preview_id = CASE
                        WHEN excluded.execution_preview_id <> ''
                        THEN excluded.execution_preview_id
                        ELSE zhilian_jobs.execution_preview_id END,
                    evidence_hash = CASE
                        WHEN excluded.evidence_hash <> '' THEN excluded.evidence_hash
                        ELSE zhilian_jobs.evidence_hash END,
                    click_started_at = CASE
                        WHEN excluded.click_started_at <> '' THEN excluded.click_started_at
                        ELSE zhilian_jobs.click_started_at END,
                    confirmed_at = CASE
                        WHEN excluded.confirmed_at <> '' THEN excluded.confirmed_at
                        ELSE zhilian_jobs.confirmed_at END,
                    updated_at = excluded.updated_at
                """,
                (
                    job.job_id,
                    job.url,
                    job.title,
                    job.company,
                    job.salary_text,
                    job.location_text,
                    job.updated_text,
                    int(relevance),
                    decision,
                    _normalized_text(reason)[:1000],
                    run_id,
                    execution_preview_id,
                    evidence_hash,
                    click_started_at,
                    confirmed_at,
                    now,
                    now,
                ),
            )

    def status(self, *, limit: int = 100) -> dict[str, object]:
        with self._connect() as connection:
            counts = {
                str(row["decision"]): int(row["count"])
                for row in connection.execute(
                    "SELECT decision, COUNT(*) AS count FROM zhilian_jobs GROUP BY decision"
                ).fetchall()
            }
            jobs = [
                dict(row)
                for row in connection.execute(
                    """
                    SELECT job_id, url, title, company, salary_text, location_text,
                        updated_text, relevance, decision, reason,
                        click_started_at, confirmed_at, updated_at
                    FROM zhilian_jobs ORDER BY updated_at DESC LIMIT ?
                    """,
                    (max(1, min(int(limit), 500)),),
                ).fetchall()
            ]
            run = connection.execute(
                "SELECT * FROM zhilian_runs ORDER BY started_at DESC LIMIT 1"
            ).fetchone()
        latest_run = dict(run) if run is not None else None
        if latest_run is not None:
            try:
                started = datetime.fromisoformat(str(latest_run["started_at"]))
                completed_text = str(latest_run.get("completed_at", ""))
                completed = (
                    datetime.fromisoformat(completed_text)
                    if completed_text
                    else datetime.now(timezone.utc)
                )
                duration = max(0.0, (completed - started).total_seconds())
            except (TypeError, ValueError):
                duration = 0.0
            successes = int(latest_run.get("successful_applications", 0))
            latest_run["durationSeconds"] = round(duration, 3)
            latest_run["averageSecondsPerSuccessfulApplication"] = (
                round(duration / successes, 3) if successes else None
            )
        return {
            "counts": counts,
            "latestRun": latest_run,
            "jobs": jobs,
            "unknownOutcomeBlockers": self.unresolved_unknowns(),
        }


class ZhilianAutoApplyRunner:
    """Deterministic, single-sender Zhilian discovery and application loop."""

    def __init__(
        self,
        *,
        config: ZhilianAutoApplyConfig,
        browser_runtime: BrowserRuntime,
        ledger: ZhilianApplyLedger,
        control_store: ZhilianControlStore,
        approval_store: PlatformExecutionApprovalStore,
        sleep: Any = time.sleep,
        monotonic: Any = time.monotonic,
        random_source: random.Random | None = None,
    ) -> None:
        config.validate()
        self.config = config
        self.profile_id = config.profile_id
        self.account_scope = zhilian_account_scope(config.profile_id)
        self.browser_runtime = browser_runtime
        self.ledger = ledger
        self.control_store = control_store
        self.approval_store = approval_store
        self.sleep = sleep
        self.monotonic = monotonic
        self.random = random_source or random.Random()

    def _assert_live_gate(
        self,
        *,
        expected_authorization_id: str = "",
    ) -> dict[str, object]:
        control = self.control_store.status()
        if control.get("browserProfileId") != self.profile_id:
            raise ZhilianSafetyStop(
                "account_binding_changed",
                "智联控制器账号档案与当前配置不一致",
            )
        if control.get("accountScope") != self.account_scope:
            raise ZhilianSafetyStop(
                "account_binding_changed",
                "智联控制器账号作用域与当前配置不一致",
            )
        expected_config_hash = self.config.fingerprint()
        if control.get("armed") is not True:
            raise ZhilianSafetyStop("zhilian_switch_off", "智联独立投递开关未开启")
        if control.get("configHash") != expected_config_hash:
            raise ZhilianSafetyStop(
                "config_binding_changed",
                "智联独立投递配置与已授权版本不一致",
            )
        authorization_id = str(control.get("authorizationId", ""))
        if not authorization_id:
            raise ZhilianSafetyStop(
                "authorization_missing",
                "智联独立投递授权标识缺失",
            )
        if (
            expected_authorization_id
            and authorization_id != expected_authorization_id
        ):
            raise ZhilianSafetyStop(
                "authorization_replaced",
                "智联独立投递授权已被关闭或替换，旧运行器停止",
            )
        interlock = self.approval_store.external_write_status()
        if interlock.get("globalExternalWritesEnabled") is not True:
            raise ZhilianSafetyStop(
                "zhilian_interlock_off",
                "智联独立真实外写锁已关闭",
            )
        campaigns = self.approval_store.list_automation_campaigns(
            include_inactive=False
        )
        campaign = next(
            (
                item
                for item in campaigns
                if item.get("pluginName") == ZHILIAN_PLUGIN_NAME
                and int(item.get("maxApplications", 0)) > 0
                and int(item.get("maxHrMessages", 0)) == 0
            ),
            None,
        )
        if campaign is None:
            raise ZhilianSafetyStop(
                "campaign_missing",
                "没有覆盖智联仅投递范围的有效自动化活动",
            )
        return {
            **campaign,
            "zhilianAuthorizationId": authorization_id,
        }

    @staticmethod
    def _page_text(page: Any) -> str:
        return str(page.locator("body").inner_text(timeout=15_000))

    @staticmethod
    def _visible_security_control(page: Any) -> str:
        for selector in _VISIBLE_SECURITY_CONTROL_SELECTORS:
            try:
                matches = page.locator(selector)
                for index in range(min(matches.count(), 5)):
                    if matches.nth(index).is_visible():
                        return selector
            except Exception:
                continue
        return ""

    @staticmethod
    def _assert_safe_page(page: Any, text: str) -> None:
        normalized = text.casefold()
        parsed = urlparse(str(page.url))
        if parsed.hostname == "passport.zhaopin.com" or "login" in parsed.path.casefold():
            raise ZhilianSafetyStop("login_required", "智联项目专属浏览器需要人工登录")
        strong_marker = next(
            (
                value
                for value in _STRONG_SECURITY_TEXT_MARKERS
                if value.casefold() in normalized
            ),
            "",
        )
        url_marker = next(
            (
                value
                for value in _SECURITY_URL_MARKERS
                if value in str(page.url).casefold()
            ),
            "",
        )
        visible_control = ZhilianAutoApplyRunner._visible_security_control(page)
        weak_marker = next(
            (
                value
                for value in _WEAK_SECURITY_TEXT_MARKERS
                if value.casefold() in normalized
            ),
            "",
        )
        marker = strong_marker or url_marker or visible_control
        if marker:
            raise ZhilianSafetyStop(
                "verification_or_risk",
                f"智联出现登录验证或风险提示：{strong_marker or weak_marker or marker}",
            )

    def _assert_resume_preflight(self, page: Any) -> dict[str, object]:
        attachment_payload: dict[str, object] | None = None

        def capture_attachment_list(response: Any) -> None:
            nonlocal attachment_payload
            try:
                parsed = urlparse(str(response.url))
                if (
                    parsed.hostname == "cgate.zhaopin.com"
                    and parsed.path.casefold()
                    == "/resumeapi/parsemultiple/getfilelist"
                    and int(response.status) == 200
                ):
                    candidate = response.json()
                    if isinstance(candidate, dict):
                        attachment_payload = candidate
            except Exception:
                return

        page.on("response", capture_attachment_list)
        page.goto(
            _allowed_zhilian_url(self.config.resume_page_url),
            wait_until="domcontentloaded",
            timeout=45_000,
        )
        wait_deadline = time.monotonic() + 15
        while attachment_payload is None and time.monotonic() < wait_deadline:
            page.wait_for_timeout(250)
        text = self._page_text(page)
        self._assert_safe_page(page, text)
        if attachment_payload is None:
            raise ZhilianSafetyStop(
                "default_resume_mismatch",
                "智联没有返回可核验的附件简历清单，未继续投递",
            )
        try:
            selection = plan_attachment_resume_selection(
                attachment_payload,
                self.config.default_resume_name,
            )
        except ValueError as exc:
            raise ZhilianSafetyStop(
                "default_resume_mismatch",
                str(exc),
            ) from exc
        if selection["selectionAction"] != "use_current_default":
            raise ZhilianSafetyStop(
                "default_resume_switch_required",
                "智联已找到并核验目标附件简历，但它不是当前默认附件；"
                "现有控制器未获得独立的默认简历切换回显，未继续投递。"
                f" fileId={selection['fileId']}",
            )
        resume_evidence = validate_default_attachment_resume(
            attachment_payload,
            self.config.default_resume_name,
        )
        resume = Path(self.config.resume_path).expanduser().resolve(strict=True)
        if file_sha256(resume) != self.config.resume_sha256:
            raise ZhilianSafetyStop(
                "resume_hash_changed",
                "本地默认PDF简历哈希发生变化",
            )
        return {
            **resume_evidence,
            "resumeSha256": self.config.resume_sha256,
        }

    def audit_session(self) -> dict[str, object]:
        """Verify login and the default attachment without job discovery or writes."""

        control = self.control_store.status()
        interlock = self.approval_store.external_write_status()
        if (
            control.get("armed") is True
            or interlock.get("globalExternalWritesEnabled") is True
        ):
            raise ZhilianSafetyStop(
                "read_only_audit_requires_writes_off",
                "智联只读会话核验要求控制开关和真实外写锁均关闭",
            )
        if control.get("browserProfileId") != self.profile_id:
            raise ZhilianSafetyStop(
                "account_binding_changed",
                "智联控制器账号档案与只读核验配置不一致",
            )
        if BrowserRuntime.browser_arguments(self.profile_id) != ["--no-proxy-server"]:
            raise ZhilianSafetyStop(
                "direct_route_not_configured",
                "智联项目浏览器没有固定为直连模式",
            )
        options = BrowserSessionOptions(
            adapter_id=self.profile_id,
            headless=True,
            permission=BrowserPermission.READ_ONLY,
        )
        with self.browser_runtime.open_context(options) as context:
            page = context.new_page()
            resume_evidence = self._assert_resume_preflight(page)
            page_url = str(page.url)
        return {
            "status": "verified_read_only",
            "loginState": "logged_in",
            "browserProfileId": self.profile_id,
            "accountScope": self.account_scope,
            "pageUrl": page_url,
            "resume": resume_evidence,
            "jobDiscoveryPerformed": False,
            "applicationsSubmitted": 0,
            "messagesSent": 0,
            "networkAccessPerformed": True,
            "externalWritePerformed": False,
        }

    @staticmethod
    def _job_id(url: str) -> str:
        match = re.search(r"/jobdetail/([^/?#]+?)(?:\.htm)?(?:[?#]|$)", url)
        return str(match.group(1) if match else "").strip()

    def _discover_keyword(self, page: Any, keyword: str) -> list[dict[str, str]]:
        page.goto(ZHILIAN_HOME_URL, wait_until="domcontentloaded", timeout=45_000)
        home_text = self._page_text(page)
        self._assert_safe_page(page, home_text)
        search_input = None
        for selector in (
            "input[placeholder*='职位']",
            "input[placeholder*='搜索']",
            "input[type='search']",
        ):
            matches = page.locator(selector)
            for index in range(min(matches.count(), 5)):
                candidate = matches.nth(index)
                if candidate.is_visible():
                    search_input = candidate
                    break
            if search_input is not None:
                break
        if search_input is None:
            raise ZhilianSafetyStop(
                "search_contract_changed",
                "智联首页没有找到可见的岗位搜索输入框",
            )
        search_input.fill(keyword, timeout=10_000)
        search_button = None
        for selector in (
            "a.search-wrapper__button[href*='/sou/']",
            "a[href*='/sou/']",
        ):
            matches = page.locator(selector)
            for index in range(min(matches.count(), 5)):
                candidate = matches.nth(index)
                if candidate.is_visible():
                    search_button = candidate
                    break
            if search_button is not None:
                break
        if search_button is None:
            raise ZhilianSafetyStop(
                "search_contract_changed",
                "智联首页没有找到与搜索输入框绑定的搜索入口",
            )
        search_url = search_url_for_city(
            str(search_button.get_attribute("href") or ""),
            self.config.search_city_code,
        )
        page.goto(search_url, wait_until="domcontentloaded", timeout=45_000)
        page.wait_for_timeout(3_000)
        text = self._page_text(page)
        self._assert_safe_page(page, text)
        if "/sou/" not in str(page.url):
            raise ZhilianSafetyStop(
                "search_navigation_unconfirmed",
                "智联搜索提交后没有进入可确认的搜索结果页",
            )
        collected: dict[str, dict[str, str]] = {}
        unchanged_rounds = 0
        for _ in range(self.config.maximum_scroll_rounds + 1):
            rows = page.locator("a[href*='/jobdetail/']").evaluate_all(
                """
                elements => elements.map(element => {
                  const card = element.closest('article,li,[class*="job-card"],[class*="jobCard"],[class*="position"],[class*="joblist"]') || element.parentElement;
                  return {
                    url: element.href || '',
                    title: (element.innerText || element.textContent || '').trim(),
                    cardText: ((card && card.innerText) || '').trim()
                  };
                })
                """
            )
            before = len(collected)
            for raw in rows:
                if not isinstance(raw, dict):
                    continue
                url = str(raw.get("url", "")).strip()
                parsed_url = urlparse(url)
                if (
                    parsed_url.scheme.casefold() == "http"
                    and (parsed_url.hostname or "").casefold()
                    in ZHILIAN_ALLOWED_HOSTS
                ):
                    url = parsed_url._replace(scheme="https").geturl()
                job_id = self._job_id(url)
                if not job_id:
                    continue
                try:
                    _allowed_zhilian_url(url)
                except ValueError:
                    continue
                collected[job_id] = {
                    "jobId": job_id,
                    "url": url,
                    "title": _normalized_text(raw.get("title", "")),
                    "cardText": _normalized_text(raw.get("cardText", "")),
                    "keyword": keyword,
                }
                if len(collected) >= self.config.maximum_results_per_keyword:
                    break
            if len(collected) >= self.config.maximum_results_per_keyword:
                break
            unchanged_rounds = unchanged_rounds + 1 if len(collected) == before else 0
            if unchanged_rounds >= 2:
                break
            page.evaluate("window.scrollBy(0, Math.max(window.innerHeight * 0.9, 720))")
            page.wait_for_timeout(800)
            self._assert_safe_page(page, self._page_text(page))
        return list(collected.values())

    @staticmethod
    def _extract_detail(page: Any, seed: dict[str, str]) -> ZhilianJob:
        body = ZhilianAutoApplyRunner._page_text(page)
        ZhilianAutoApplyRunner._assert_safe_page(page, body)
        if any(marker in body for marker in _TERMINAL_LISTING_MARKERS):
            raise ZhilianSafetyStop("job_expired", "智联详情页显示岗位已经失效")
        lines = [line.strip() for line in body.splitlines() if line.strip()]
        title = ""
        headings = page.locator("h1")
        if headings.count() == 1:
            title = _normalized_text(headings.first.inner_text(timeout=5_000))
        title = title or seed.get("title", "") or (lines[0] if lines else "")
        page_title = str(page.title())
        company_match = re.search(r"招聘_(.+?)招聘\s*-\s*智联招聘", page_title)
        company = _normalized_text(company_match.group(1) if company_match else "")
        if not company:
            try:
                company_index = lines.index("公司信息")
                company = lines[company_index + 1]
            except (ValueError, IndexError):
                company = ""
        header_top = page.locator(".summary-planes__top")
        header_bottom = page.locator(".summary-planes__bottom")
        top_text = (
            header_top.first.inner_text(timeout=5_000)
            if header_top.count() >= 1
            else ""
        )
        bottom_text = (
            header_bottom.first.inner_text(timeout=5_000)
            if header_bottom.count() >= 1
            else ""
        )
        salary, location, updated = extract_detail_header_facts(top_text, bottom_text)
        salary = salary or next(
            (
                line
                for line in lines[:30]
                if salary_monthly_bounds(line) is not None
                or any(marker in line for marker in _NEGOTIABLE_MARKERS)
            ),
            "",
        )
        if not updated:
            updated = next(
                (
                    line
                    for line in lines[:60]
                    if parse_update_time(line) is not None
                    and (
                        any(
                            marker in line
                            for marker in ("刚刚", "今天", "今日", "昨天", "昨日", "天前")
                        )
                        or re.search(r"20\d{2}[-/.年]\d{1,2}", line)
                        or re.search(r"\d{1,2}\s*月\s*\d{1,2}\s*日", line)
                    )
                ),
                "",
            )
        job = ZhilianJob(
            job_id=str(seed["jobId"]),
            url=_allowed_zhilian_url(str(page.url)),
            title=title,
            company=company,
            salary_text=salary,
            location_text=location,
            updated_text=updated,
            body_text=body,
            discovered_keyword=str(seed.get("keyword", "")),
        )
        job.validate()
        return job

    @staticmethod
    def _apply_control(page: Any) -> tuple[Any | None, dict[str, object]]:
        already = page.get_by_role("button", name="已投递", exact=True)
        if already.count() == 1:
            return None, {
                "state": "already_applied",
                "text": "已投递",
                "count": 1,
                "enabled": already.is_enabled(),
            }
        candidates = page.get_by_role("button", name="立即投递", exact=True)
        count = candidates.count()
        if count != 1:
            return None, {
                "state": "ambiguous",
                "text": "立即投递",
                "count": count,
                "enabled": False,
            }
        control = candidates.first
        enabled = bool(control.is_enabled()) and bool(control.is_visible())
        return (
            control if enabled else None,
            {
                "state": "ready" if enabled else "disabled",
                "text": "立即投递",
                "count": count,
                "enabled": enabled,
            },
        )

    @staticmethod
    def _page_evidence(job: ZhilianJob, control: dict[str, object]) -> dict[str, object]:
        return {
            "jobId": job.job_id,
            "url": job.url,
            "title": job.title,
            "company": job.company,
            "salaryText": job.salary_text,
            "locationText": job.location_text,
            "updatedText": job.updated_text,
            "control": control,
        }

    def _register_and_consume(
        self,
        *,
        job: ZhilianJob,
        control: dict[str, object],
        campaign_id: str,
    ) -> tuple[str, Any]:
        page_evidence = self._page_evidence(job, control)
        binding = {
            "platform": ZHILIAN_PLUGIN_NAME,
            "accountScope": self.account_scope,
            "jobId": job.job_id,
            "targetUrl": job.url,
            "resumeSha256": self.config.resume_sha256,
            "actionKind": "application",
        }
        request_preview_id = _canonical_hash(
            {**binding, "defaultResumeName": self.config.default_resume_name}
        )
        binding_hash = _canonical_hash(binding)
        page_snapshot_hash = _canonical_hash(page_evidence)
        control_hash = _canonical_hash(control)
        preview = self.approval_store.register_preview(
            request_preview_id=request_preview_id,
            binding_hash=binding_hash,
            page_snapshot_hash=page_snapshot_hash,
            final_control_hash=control_hash,
            target_url=job.url,
            final_control=control,
            ready=True,
        )
        execution_preview_id = str(preview["executionPreviewId"])
        grant = self.approval_store.approve_from_automation_campaign(
            execution_preview_id,
            plugin_name=ZHILIAN_PLUGIN_NAME,
            job_title=job.title,
            action_kind="application",
            campaign_id=campaign_id,
        )
        self.approval_store.consume(
            grant,
            observed_binding_hash=binding_hash,
            observed_page_snapshot_hash=page_snapshot_hash,
            observed_final_control_hash=control_hash,
        )
        return execution_preview_id, grant

    @staticmethod
    def _page_confirms_success(page: Any) -> bool:
        confirmed = page.get_by_role("button", name="已投递", exact=True)
        if confirmed.count() == 1 and confirmed.is_visible():
            return True
        text = ZhilianAutoApplyRunner._page_text(page)
        return "投递成功" in text

    def _schedule_confirms_success(self, context: Any, job: ZhilianJob) -> bool:
        schedule = context.new_page()
        try:
            schedule.goto(
                ZHILIAN_SCHEDULE_URL,
                wait_until="domcontentloaded",
                timeout=45_000,
            )
            text = self._page_text(schedule)
            self._assert_safe_page(schedule, text)
            normalized = _normalized_text(text)
            return (
                job.title in normalized
                and job.company in normalized
                and "成功投递" in normalized
            )
        finally:
            schedule.close()

    def _confirm_success(self, context: Any, page: Any, job: ZhilianJob) -> bool:
        deadline = self.monotonic() + 15
        while self.monotonic() < deadline:
            if self._page_confirms_success(page):
                return True
            self.sleep(1)
        return self._schedule_confirms_success(context, job)

    def _wait_for_rate_limit(self, last_click_at: float | None) -> None:
        if last_click_at is None:
            return
        jitter = self.random.uniform(0, self.config.interval_jitter_seconds)
        due = last_click_at + self.config.minimum_interval_seconds + jitter
        remaining = due - self.monotonic()
        if remaining > 0:
            self.sleep(remaining)

    def _live_apply_one(
        self,
        *,
        context: Any,
        page: Any,
        job: ZhilianJob,
        run_id: str,
        decision: ZhilianFilterDecision,
        campaign_id: str,
        last_click_at: float | None,
    ) -> float | None:
        control, control_snapshot = self._apply_control(page)
        if control_snapshot["state"] == "already_applied":
            self.ledger.record(
                job,
                run_id=run_id,
                decision="already_applied",
                reason="详情页显示已投递",
                relevance=decision.relevance,
                evidence_hash=_canonical_hash(
                    self._page_evidence(job, control_snapshot)
                ),
            )
            return last_click_at
        if control is None:
            self.ledger.record(
                job,
                run_id=run_id,
                decision="skipped",
                reason="详情页没有唯一且可用的立即投递按钮",
                relevance=decision.relevance,
                evidence_hash=_canonical_hash(
                    self._page_evidence(job, control_snapshot)
                ),
            )
            return last_click_at

        self._wait_for_rate_limit(last_click_at)
        execution_preview_id, _grant = self._register_and_consume(
            job=job,
            control=control_snapshot,
            campaign_id=campaign_id,
        )
        self.ledger.record(
            job,
            run_id=run_id,
            decision="click_started",
            reason="一次性自动授权已消费，即将执行唯一一次投递点击",
            relevance=decision.relevance,
            evidence_hash=_canonical_hash(
                self._page_evidence(job, control_snapshot)
            ),
            execution_preview_id=execution_preview_id,
        )
        clicked_at = self.monotonic()
        try:
            control.click(timeout=10_000)
            confirmed = self._confirm_success(context, page, job)
        except BaseException as exc:
            approval_error = ""
            try:
                self.approval_store.record_outcome(
                    execution_preview_id,
                    outcome=f"智联单次投递点击后的结果无法确认：{exc}",
                    confirmed=False,
                )
            except Exception as approval_exc:
                approval_error = f"；批准账本记录异常：{approval_exc}"
            self.ledger.record(
                job,
                run_id=run_id,
                decision="unknown",
                reason=f"单次点击后结果无法确认：{exc}{approval_error}",
                relevance=decision.relevance,
                execution_preview_id=execution_preview_id,
            )
            return clicked_at
        if not confirmed:
            approval_error = ""
            try:
                self.approval_store.record_outcome(
                    execution_preview_id,
                    outcome="智联详情页与求职进展均未给出明确成功回显",
                    confirmed=False,
                )
            except Exception as approval_exc:
                approval_error = f"；批准账本记录异常：{approval_exc}"
            self.ledger.record(
                job,
                run_id=run_id,
                decision="unknown",
                reason=(
                    "点击后详情页和求职进展均没有明确成功回显"
                    f"{approval_error}"
                ),
                relevance=decision.relevance,
                execution_preview_id=execution_preview_id,
            )
            return clicked_at
        self.ledger.record(
            job,
            run_id=run_id,
            decision="success",
            reason="平台明确回显已投递/成功投递",
            relevance=decision.relevance,
            execution_preview_id=execution_preview_id,
        )
        try:
            self.approval_store.record_outcome(
                execution_preview_id,
                outcome="智联页面显示已投递或求职进展显示成功投递",
                confirmed=True,
            )
        except Exception:
            # The platform confirmation is authoritative for the application
            # ledger. Approval-accounting repair is local and must not turn an
            # explicit platform success into an unknown submission.
            pass
        return clicked_at

    def run(self, *, dry_run: bool) -> dict[str, object]:
        campaign: dict[str, object] | None = None
        authorization_id = ""
        if not dry_run:
            campaign = self._assert_live_gate()
            authorization_id = str(campaign["zhilianAuthorizationId"])
        if BrowserRuntime.browser_arguments(self.profile_id) != ["--no-proxy-server"]:
            raise ZhilianSafetyStop(
                "direct_route_not_configured",
                "智联项目浏览器没有固定为直连模式",
            )
        owner_id = f"zhilian_auto_apply:{uuid4().hex}"
        if not self.ledger.acquire(owner_id):
            raise ZhilianSafetyStop("single_sender_busy", "已有智联投递发送器正在运行")
        run_id = self.ledger.start_run(
            mode="dry_run" if dry_run else "live",
            config_hash=self.config.fingerprint(),
        )
        success_count = 0
        examined = 0
        discovered: dict[str, dict[str, str]] = {}
        last_click_at: float | None = None
        status = "completed"
        reason = "搜索池已耗尽"
        try:
            options = BrowserSessionOptions(
                adapter_id=self.profile_id,
                headless=not self.config.browser_visible,
                permission=(
                    BrowserPermission.READ_ONLY
                    if dry_run
                    else BrowserPermission.SUBMIT_APPLICATION
                ),
            )
            with self.browser_runtime.open_context(options) as context:
                page = context.new_page()
                self._assert_resume_preflight(page)
                for keyword in self.config.keywords:
                    if not dry_run:
                        self._assert_live_gate(
                            expected_authorization_id=authorization_id
                        )
                    self.ledger.heartbeat(owner_id)
                    for seed in self._discover_keyword(page, keyword):
                        discovered.setdefault(str(seed["jobId"]), seed)
                for seed in discovered.values():
                    if success_count >= self.config.maximum_applications:
                        reason = "已达到本次成功投递目标"
                        break
                    job_id = str(seed["jobId"])
                    if self.ledger.has_terminal_job(job_id):
                        continue
                    if not dry_run:
                        self._assert_live_gate(
                            expected_authorization_id=authorization_id
                        )
                    self.ledger.heartbeat(owner_id)
                    page.goto(
                        _allowed_zhilian_url(str(seed["url"])),
                        wait_until="domcontentloaded",
                        timeout=45_000,
                    )
                    try:
                        job = self._extract_detail(page, seed)
                    except ZhilianSafetyStop as exc:
                        if exc.reason_code != "job_expired":
                            raise
                        expired = ZhilianJob(
                            job_id=job_id,
                            url=_allowed_zhilian_url(str(seed["url"])),
                            title=_normalized_text(seed.get("title", "")),
                            company="",
                            salary_text="",
                            location_text="",
                            updated_text="",
                            body_text="",
                            discovered_keyword=str(seed.get("keyword", "")),
                        )
                        self.ledger.record(
                            expired,
                            run_id=run_id,
                            decision="skipped",
                            reason=str(exc),
                            relevance=0,
                        )
                        continue
                    examined += 1
                    if self.ledger.has_terminal_match(job):
                        continue
                    decision = evaluate_job(job, self.config)
                    evidence_hash = _canonical_hash(
                        {
                            "jobId": job.job_id,
                            "url": job.url,
                            "title": job.title,
                            "company": job.company,
                            "salary": job.salary_text,
                            "location": job.location_text,
                            "updated": job.updated_text,
                            "bodyHash": sha256(job.body_text.encode("utf-8")).hexdigest(),
                            "decision": decision.to_dict(),
                        }
                    )
                    if not decision.eligible:
                        self.ledger.record(
                            job,
                            run_id=run_id,
                            decision="skipped",
                            reason=decision.reason,
                            relevance=decision.relevance,
                            evidence_hash=evidence_hash,
                        )
                        continue
                    if dry_run:
                        self.ledger.record(
                            job,
                            run_id=run_id,
                            decision="eligible_dry_run",
                            reason=decision.reason,
                            relevance=decision.relevance,
                            evidence_hash=evidence_hash,
                        )
                        continue
                    assert campaign is not None
                    self._assert_live_gate(
                        expected_authorization_id=authorization_id
                    )
                    previous_success = success_count
                    last_click_at = self._live_apply_one(
                        context=context,
                        page=page,
                        job=job,
                        run_id=run_id,
                        decision=decision,
                        campaign_id=str(campaign["campaignId"]),
                        last_click_at=last_click_at,
                    )
                    latest = self.ledger.status(limit=1)
                    if latest["jobs"] and latest["jobs"][0]["decision"] == "success":
                        success_count = previous_success + 1
        except ZhilianSafetyStop as exc:
            status = "manual_action_required" if exc.unknown_outcome else "blocked"
            reason = str(exc)
            raise
        except Exception as exc:
            status = "blocked"
            reason = f"智联运行期错误，已安全停止：{exc}"
            raise ZhilianSafetyStop("runtime_failure", reason) from exc
        finally:
            self.ledger.finish_run(
                run_id,
                status=status,
                reason=reason,
                successful_applications=success_count,
            )
            self.ledger.release(owner_id)
        return {
            "status": status,
            "runId": run_id,
            "dryRun": dry_run,
            "discovered": len(discovered),
            "examined": examined,
            "successfulApplications": success_count,
            "reason": reason,
            "ledger": self.ledger.status(limit=200),
        }
