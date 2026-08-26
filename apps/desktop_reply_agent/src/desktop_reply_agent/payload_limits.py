from __future__ import annotations

from collections.abc import Mapping, Sequence
import json
from typing import Any


MAX_PAYLOAD_BYTES = 1_048_576
MAX_NESTING_DEPTH = 10
MAX_MAPPING_KEYS = 200
MAX_SEQUENCE_ITEMS = 500
MAX_STRING_CHARACTERS = 200_000


def validate_structured_payload(payload: Any, *, label: str = "结构化负载") -> None:
    """Apply the same bounded JSON contract to CLI, HTTP, and MCP callers."""

    try:
        encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label}必须可以序列化为JSON") from exc
    if len(encoded) > MAX_PAYLOAD_BYTES:
        raise ValueError(f"{label}不能超过1MB")
    _validate_node(payload, label=label, depth=0)


def _validate_node(value: Any, *, label: str, depth: int) -> None:
    if depth > MAX_NESTING_DEPTH:
        raise ValueError(f"{label}嵌套层级不能超过{MAX_NESTING_DEPTH}层")
    if isinstance(value, str):
        if len(value) > MAX_STRING_CHARACTERS:
            raise ValueError(f"{label}中的单个字符串过长")
        return
    if value is None or isinstance(value, (bool, int, float)):
        return
    if isinstance(value, Mapping):
        if len(value) > MAX_MAPPING_KEYS:
            raise ValueError(f"{label}中的对象键数量不能超过{MAX_MAPPING_KEYS}")
        for key, child in value.items():
            if not isinstance(key, str):
                raise ValueError(f"{label}中的对象键必须为字符串")
            _validate_node(child, label=label, depth=depth + 1)
        return
    if isinstance(value, Sequence) and not isinstance(
        value,
        (str, bytes, bytearray),
    ):
        if len(value) > MAX_SEQUENCE_ITEMS:
            raise ValueError(f"{label}中的数组长度不能超过{MAX_SEQUENCE_ITEMS}")
        for child in value:
            _validate_node(child, label=label, depth=depth + 1)
        return
    raise ValueError(f"{label}只能包含JSON基础类型")
