from __future__ import annotations

from datetime import datetime, timedelta, timezone


FIRST_FOLLOW_UP_DELAY = timedelta(hours=36)
SECOND_FOLLOW_UP_DELAY = timedelta(hours=72)

EXPLICIT_REJECTION_TERMS = (
    "不合适",
    "暂不合适",
    "不太匹配",
    "暂不匹配",
    "不考虑",
    "不再考虑",
    "已招满",
    "岗位已关闭",
    "职位已关闭",
    "停止招聘",
    "暂停招聘",
    "不再招聘",
    "感谢关注，祝您",
)

FOLLOW_UP_TEMPLATE_PHRASES = (
    "再次打扰",
    "请查收",
    "期待您的回复",
    "期待您的答复",
    "冒昧打扰",
)


def is_explicit_rejection(message: object) -> bool:
    normalized = "".join(str(message or "").casefold().split())
    return any(
        "".join(term.casefold().split()) in normalized
        for term in EXPLICIT_REJECTION_TERMS
    )


def validate_follow_up_message(message: object) -> str:
    normalized = " ".join(str(message or "").split())
    if not normalized:
        raise ValueError("follow-up message is empty")
    if len(normalized) > 500:
        raise ValueError("follow-up message must stay within 500 characters")
    if any(term in normalized for term in FOLLOW_UP_TEMPLATE_PHRASES):
        raise ValueError("follow-up message contains a prohibited template phrase")
    if normalized.count("？") + normalized.count("?") > 1:
        raise ValueError("follow-up message may ask at most one question")
    return normalized


def parse_utc_datetime(value: object) -> datetime | None:
    normalized = str(value or "").strip()
    if not normalized:
        return None
    try:
        parsed = datetime.fromisoformat(normalized.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(timezone.utc)


def minimum_follow_up_time(
    anchor_time: object,
    sequence_number: int,
    *,
    now: datetime | None = None,
) -> datetime:
    if sequence_number not in {1, 2}:
        raise ValueError("follow-up sequence must be 1 or 2")
    anchor = parse_utc_datetime(anchor_time) or (now or datetime.now(timezone.utc))
    delay = FIRST_FOLLOW_UP_DELAY if sequence_number == 1 else SECOND_FOLLOW_UP_DELAY
    return anchor + delay
