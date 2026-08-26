from __future__ import annotations

import re
import unicodedata
from hashlib import sha256

_PLATFORM_ID = re.compile(r"[a-z0-9][a-z0-9_-]{1,63}")
_ACCOUNT_SCOPE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{1,239}")


def normalized_identity(value: object) -> str:
    normalized = unicodedata.normalize("NFKC", str(value or "")).casefold()
    return "".join(character for character in normalized if character.isalnum())


def exact_identity_match(left: object, right: object) -> bool:
    left_key = normalized_identity(left)
    right_key = normalized_identity(right)
    return bool(left_key and right_key and left_key == right_key)


def compatible_bound_identity(left: object, right: object) -> bool:
    """Allow a missing platform label, but never a fuzzy conflicting label."""

    left_key = normalized_identity(left)
    right_key = normalized_identity(right)
    return not left_key or not right_key or left_key == right_key


def normalize_platform_id(value: object, *, default: str = "boss_jobs") -> str:
    normalized = str(value or default).strip().casefold()
    if normalized == "boss_jobs":
        normalized = "boss_jobs_candidate"
    if not _PLATFORM_ID.fullmatch(normalized):
        raise ValueError("候选人会话平台标识无效")
    return normalized


def normalize_account_scope(value: object, *, platform_id: str) -> str:
    normalized = str(value or "").strip()
    if normalized == "project_browser_profile:boss_jobs":
        normalized = "project_browser_profile:boss_jobs_candidate"
    elif normalized.startswith("project_browser_profile:boss_jobs:"):
        normalized = normalized.replace(
            "project_browser_profile:boss_jobs:",
            "project_browser_profile:boss_jobs_candidate:",
            1,
        )
    if not normalized:
        normalized = f"project_browser_profile:{platform_id}"
    if not normalized.startswith("project_browser_profile:"):
        raise ValueError("候选人会话账号必须绑定项目专用浏览器范围")
    if not _ACCOUNT_SCOPE.fullmatch(normalized):
        raise ValueError("候选人会话账号范围格式无效")
    return normalized


def conversation_identity_fingerprint(
    *,
    platform_id: str,
    account_scope: str,
    platform_conversation_id: str,
    company_name: object,
    job_title: object,
) -> str:
    raw_id = str(platform_conversation_id or "").strip()
    if not raw_id:
        raise ValueError("候选人平台会话标识不能为空")
    normalized_platform = normalize_platform_id(platform_id)
    material = "|".join(
        (
            normalized_platform,
            normalize_account_scope(account_scope, platform_id=normalized_platform),
            raw_id,
            normalized_identity(company_name),
            normalized_identity(job_title),
        )
    )
    return sha256(material.encode("utf-8")).hexdigest()


def scoped_conversation_id(
    *,
    platform_id: str,
    account_scope: str,
    platform_conversation_id: str,
) -> str:
    normalized_platform = normalize_platform_id(platform_id)
    material = "|".join(
        (
            normalized_platform,
            normalize_account_scope(account_scope, platform_id=normalized_platform),
            str(platform_conversation_id).strip(),
        )
    )
    return "candidate_conversation_" + sha256(material.encode("utf-8")).hexdigest()


def conversation_message_key(
    *,
    platform_id: str,
    account_scope: str,
    conversation_id: str,
    message_fingerprint: str,
) -> str:
    normalized_platform = normalize_platform_id(platform_id)
    material = "|".join(
        (
            normalized_platform,
            normalize_account_scope(account_scope, platform_id=normalized_platform),
            str(conversation_id).strip(),
            str(message_fingerprint).strip().casefold(),
        )
    )
    return sha256(material.encode("utf-8")).hexdigest()
