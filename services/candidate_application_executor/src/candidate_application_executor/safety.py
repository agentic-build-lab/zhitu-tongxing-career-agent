from __future__ import annotations

from hashlib import sha256
from typing import Any, Iterable
import json
import re


FINAL_ACTION_TERMS = (
    "提交申请",
    "确认提交",
    "立即投递",
    "投递简历",
    "发送简历",
    "立即沟通",
    "开始沟通",
    "发送消息",
    "确认报名",
    "submit application",
    "submit resume",
    "send application",
    "send resume",
    "apply now",
    "confirm application",
)
ACCOUNT_ACTION_TERMS = (
    "注册账号",
    "创建账号",
    "忘记密码",
    "重置密码",
    "发送验证码",
    "获取验证码",
    "sign up",
    "create account",
    "forgot password",
    "reset password",
    "send code",
)
SENSITIVE_INPUT_TERMS = (
    "密码",
    "验证码",
    "校验码",
    "动态码",
    "身份证",
    "护照",
    "password",
    "verification code",
    "one-time code",
    "one time code",
    "otp",
    "captcha",
    "passport",
)
SNAPSHOT_ATTRIBUTES = (
    "aria-label",
    "title",
    "name",
    "type",
    "role",
    "id",
    "class",
    "href",
    "placeholder",
    "autocomplete",
    "disabled",
)


def normalized_text(value: object) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def combined_element_text(
    *,
    label: str,
    attributes: dict[str, object] | None = None,
) -> str:
    values = [label]
    for key, value in (attributes or {}).items():
        if key in SNAPSHOT_ATTRIBUTES:
            values.append(str(value))
    return normalized_text(" ".join(values)).casefold()


def is_final_external_action(
    *,
    label: str,
    attributes: dict[str, object] | None = None,
) -> bool:
    combined = combined_element_text(label=label, attributes=attributes)
    return any(term.casefold() in combined for term in (*FINAL_ACTION_TERMS, *ACCOUNT_ACTION_TERMS))


def is_sensitive_input(
    *,
    label: str,
    attributes: dict[str, object] | None = None,
) -> bool:
    attrs = {str(key).casefold(): str(value).casefold() for key, value in (attributes or {}).items()}
    if attrs.get("type") == "password":
        return True
    if attrs.get("autocomplete") in {
        "current-password",
        "new-password",
        "one-time-code",
    }:
        return True
    combined = combined_element_text(label=label, attributes=attributes)
    return any(term.casefold() in combined for term in SENSITIVE_INPUT_TERMS)


def classify_external_action(
    *,
    label: str,
    attributes: dict[str, object] | None = None,
) -> str:
    combined = combined_element_text(label=label, attributes=attributes)
    message_terms = (
        "沟通",
        "消息",
        "招呼",
        "chat",
        "message",
        "contact recruiter",
    )
    if any(term in combined for term in message_terms):
        return "hr_message"
    return "application"


def _node_label(node: Any) -> str:
    method = getattr(node, "get_meaningful_text_for_llm", None)
    if callable(method):
        return normalized_text(method())
    return normalized_text(getattr(node, "node_value", ""))


def element_snapshot(node: Any, *, index: int) -> dict[str, Any]:
    raw_attributes = getattr(node, "attributes", {}) or {}
    attributes = {
        key: normalized_text(raw_attributes.get(key))
        for key in SNAPSHOT_ATTRIBUTES
        if raw_attributes.get(key) not in (None, "")
        and key != "value"
    }
    snapshot = {
        "index": int(index),
        "backendNodeId": int(getattr(node, "backend_node_id", 0) or 0),
        "tag": normalized_text(getattr(node, "tag_name", getattr(node, "node_name", ""))).lower(),
        "label": _node_label(node)[:500],
        "attributes": attributes,
        "xpath": normalized_text(getattr(node, "xpath", ""))[:1000],
    }
    snapshot["controlHash"] = canonical_hash(snapshot)
    return snapshot


def _field_fingerprint(selector_map: dict[int, Any]) -> str:
    fields: list[dict[str, Any]] = []
    for index, node in selector_map.items():
        tag = normalized_text(getattr(node, "tag_name", getattr(node, "node_name", ""))).lower()
        if tag not in {"input", "textarea", "select"}:
            continue
        attributes = getattr(node, "attributes", {}) or {}
        raw_value = normalized_text(attributes.get("value"))
        fields.append(
            {
                "index": int(index),
                "tag": tag,
                "name": normalized_text(attributes.get("name"))[:200],
                "type": normalized_text(attributes.get("type"))[:80],
                "valueHash": sha256(raw_value.encode("utf-8")).hexdigest() if raw_value else "",
            }
        )
    return canonical_hash(sorted(fields, key=lambda item: item["index"]))


def final_control_candidates(selector_map: dict[int, Any]) -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []
    for index, node in selector_map.items():
        snapshot = element_snapshot(node, index=index)
        if is_final_external_action(
            label=str(snapshot["label"]),
            attributes=dict(snapshot["attributes"]),
        ):
            candidates.append(snapshot)
    return candidates


def page_snapshot(
    *,
    current_url: str,
    page_title: str,
    selector_map: dict[int, Any],
    final_controls: Iterable[dict[str, Any]],
) -> dict[str, Any]:
    controls = list(final_controls)
    public = {
        "currentUrl": normalized_text(current_url),
        "pageTitle": normalized_text(page_title)[:500],
        "fieldFingerprint": _field_fingerprint(selector_map),
        "finalControlHashes": sorted(str(item.get("controlHash", "")) for item in controls),
    }
    public["pageSnapshotHash"] = canonical_hash(public)
    return public


def canonical_hash(value: object) -> str:
    return sha256(
        json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()
