from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timezone
import json
import re
from typing import Any, Mapping
from urllib.parse import urlparse


ACTIVE_PUBLIC = "active_public"
NEEDS_LIVE_VERIFICATION = "needs_live_verification"
NEEDS_LOGIN_VERIFICATION = "needs_login_verification"
CONFLICTED_SNAPSHOT = "conflicted_snapshot"
STALE_SNAPSHOT = "stale_snapshot"
EXPIRED = "expired"
CLOSED = "closed"
UNAVAILABLE = "unavailable"
UNKNOWN = "unknown"

LISTING_STATUSES = frozenset(
    {
        ACTIVE_PUBLIC,
        NEEDS_LIVE_VERIFICATION,
        NEEDS_LOGIN_VERIFICATION,
        CONFLICTED_SNAPSHOT,
        STALE_SNAPSHOT,
        EXPIRED,
        CLOSED,
        UNAVAILABLE,
        UNKNOWN,
    }
)
TERMINAL_LISTING_STATUSES = frozenset({EXPIRED, CLOSED, UNAVAILABLE})
RECOMMENDATION_ELIGIBLE_LISTING_STATUSES = frozenset({ACTIVE_PUBLIC})

TERMINAL_VISIBLE_MARKERS = (
    "该职位已失效",
    "职位已失效",
    "岗位已失效",
    "该职位已下线",
    "职位已下线",
    "岗位已下线",
    "招聘已结束",
    "已停止招聘",
    "停止招聘",
    "不再招聘",
    "该职位已关闭",
    "职位已关闭",
    "岗位已关闭",
    "该职位不存在",
    "职位不存在",
    "岗位不存在",
    "职位已删除",
    "岗位已删除",
)

LOGIN_OR_VERIFICATION_MARKERS = (
    "登录后查看",
    "请先登录",
    "完成安全验证",
    "安全验证",
    "异常访问",
    "访问过于频繁",
)


@dataclass(frozen=True, slots=True)
class JobListingStatusDecision:
    status: str
    reason: str
    evidence_kind: str
    platform_status: str = ""

    @property
    def terminal(self) -> bool:
        return self.status in TERMINAL_LISTING_STATUSES

    @property
    def recommendation_eligible(self) -> bool:
        return self.status in RECOMMENDATION_ELIGIBLE_LISTING_STATUSES


def normalize_listing_status(value: object) -> str:
    normalized = str(value or "").strip().casefold()
    aliases = {
        "active": ACTIVE_PUBLIC,
        "open": ACTIVE_PUBLIC,
        "published": ACTIVE_PUBLIC,
        "valid": ACTIVE_PUBLIC,
        "inactive": CLOSED,
        "offline": CLOSED,
        "deleted": UNAVAILABLE,
        "invalid": UNAVAILABLE,
        "ended": EXPIRED,
    }
    normalized = aliases.get(normalized, normalized)
    return normalized if normalized in LISTING_STATUSES else UNKNOWN


def is_terminal_listing_status(value: object) -> bool:
    return normalize_listing_status(value) in TERMINAL_LISTING_STATUSES


def is_recommendation_eligible_listing_status(value: object) -> bool:
    return normalize_listing_status(value) in RECOMMENDATION_ELIGIBLE_LISTING_STATUSES


def _first_marker(text: str, markers: tuple[str, ...]) -> str:
    normalized = str(text or "")
    return next((marker for marker in markers if marker in normalized), "")


def _nested_value(payload: Mapping[str, Any], *path: str) -> Any:
    value: Any = payload
    for name in path:
        if not isinstance(value, Mapping):
            return None
        value = value.get(name)
    return value


def _zhaopin_initial_state(page_html: str) -> Mapping[str, Any]:
    assignment = re.search(r"__INITIAL_STATE__\s*=\s*", page_html)
    if assignment is None:
        return {}
    start = assignment.end()
    try:
        payload, _ = json.JSONDecoder().raw_decode(page_html[start:].lstrip())
    except (json.JSONDecodeError, TypeError, ValueError):
        return {}
    return payload if isinstance(payload, Mapping) else {}


def _zhaopin_status_codes(
    *,
    url: str,
    source: str,
    page_html: str,
    raw_metadata: Mapping[str, Any],
) -> tuple[Any, Any]:
    host = (urlparse(url).hostname or "").casefold()
    if "zhaopin" not in host and "智联" not in source:
        return None, None
    position_status = raw_metadata.get(
        "position_status",
        raw_metadata.get("positionStatus"),
    )
    job_status = raw_metadata.get("job_status", raw_metadata.get("jobStatus"))
    if position_status is not None or job_status is not None:
        return position_status, job_status
    state = _zhaopin_initial_state(page_html)
    position = _nested_value(state, "jobDetail", "detailedPosition")
    if not isinstance(position, Mapping):
        return None, None
    return position.get("positionStatus"), position.get("jobStatus")


def _valid_through_expired(value: object, now: datetime) -> bool:
    text = str(value or "").strip()
    if not text:
        return False
    try:
        if len(text) == 10:
            return date.fromisoformat(text) < now.date()
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return False
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed <= now.astimezone(parsed.tzinfo)


def evaluate_job_listing_status(
    *,
    source: str = "",
    url: str = "",
    visible_status_text: str = "",
    semantic_text: str = "",
    page_html: str = "",
    raw_metadata: Mapping[str, Any] | None = None,
    explicit_status: object = "",
    now: datetime | None = None,
) -> JobListingStatusDecision:
    """Resolve a listing state with terminal signals taking absolute priority.

    A retained JD, salary, recruiter signal or action button is deliberately not
    accepted as evidence that a position is open. Platform-visible terminal
    banners and authoritative platform status fields always win.
    """

    metadata = raw_metadata or {}
    normalized_explicit = normalize_listing_status(explicit_status)
    for evidence_kind, text in (
        ("visible_status_text", visible_status_text),
        ("semantic_text", semantic_text),
    ):
        marker = _first_marker(text, TERMINAL_VISIBLE_MARKERS)
        if marker:
            return JobListingStatusDecision(
                EXPIRED,
                f"页面出现终止提示：{marker}",
                evidence_kind,
                marker,
            )

    position_status, job_status = _zhaopin_status_codes(
        url=url,
        source=source,
        page_html=page_html,
        raw_metadata=metadata,
    )
    # 智联详情页已实测：主岗位 positionStatus=4 且 jobStatus=4 时，
    # 页面显示“该职位已失效”。公司 PASS、HR在线或“立即沟通”均不能覆盖它。
    if any(str(value).strip() == "4" for value in (position_status, job_status)):
        return JobListingStatusDecision(
            EXPIRED,
            "智联主岗位状态码表明职位已失效",
            "platform_internal_state",
            f"positionStatus={position_status};jobStatus={job_status}",
        )

    observed_now = now or datetime.now(timezone.utc)
    valid_through = metadata.get(
        "valid_through",
        metadata.get("validThrough", ""),
    )
    if _valid_through_expired(valid_through, observed_now):
        return JobListingStatusDecision(
            EXPIRED,
            f"结构化有效期已结束：{valid_through}",
            "structured_valid_through",
            str(valid_through),
        )

    if normalized_explicit in TERMINAL_LISTING_STATUSES:
        return JobListingStatusDecision(
            normalized_explicit,
            "来源适配器明确报告岗位已终止",
            "explicit_status",
            str(explicit_status or ""),
        )

    verification_marker = _first_marker(
        "\n".join((visible_status_text, semantic_text)),
        LOGIN_OR_VERIFICATION_MARKERS,
    )
    if verification_marker:
        return JobListingStatusDecision(
            NEEDS_LOGIN_VERIFICATION,
            f"当前页面需要登录或安全核验：{verification_marker}",
            "visible_status_text",
            verification_marker,
        )

    if normalized_explicit == ACTIVE_PUBLIC:
        return JobListingStatusDecision(
            ACTIVE_PUBLIC,
            "来源适配器已在当前详情页核验公开在招",
            "explicit_status",
            str(explicit_status or ""),
        )
    if normalized_explicit in {
        NEEDS_LIVE_VERIFICATION,
        NEEDS_LOGIN_VERIFICATION,
        CONFLICTED_SNAPSHOT,
        STALE_SNAPSHOT,
    }:
        return JobListingStatusDecision(
            normalized_explicit,
            "来源适配器未完成当前详情页在招核验",
            "explicit_status",
            str(explicit_status or ""),
        )
    return JobListingStatusDecision(
        UNKNOWN,
        "没有取得足以确认公开在招或终止的当前状态证据",
        "insufficient_status_evidence",
    )
