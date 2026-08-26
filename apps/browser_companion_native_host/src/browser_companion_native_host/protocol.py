from __future__ import annotations

from collections.abc import Mapping
import json
import struct
from typing import BinaryIO, Any


MAX_EXTENSION_MESSAGE_BYTES = 2 * 1024 * 1024
MAX_HOST_MESSAGE_BYTES = 1024 * 1024


class NativeMessagingProtocolError(RuntimeError):
    pass


def _read_exact(stream: BinaryIO, size: int) -> bytes:
    chunks: list[bytes] = []
    remaining = size
    while remaining:
        chunk = stream.read(remaining)
        if not chunk:
            raise NativeMessagingProtocolError("Native Messaging消息体提前结束")
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


def read_message(stream: BinaryIO) -> dict[str, Any] | None:
    header = stream.read(4)
    if not header:
        return None
    if len(header) != 4:
        raise NativeMessagingProtocolError("Native Messaging消息头不完整")
    (message_size,) = struct.unpack("=I", header)
    if message_size <= 0 or message_size > MAX_EXTENSION_MESSAGE_BYTES:
        raise NativeMessagingProtocolError("Native Messaging消息长度无效")
    payload = json.loads(_read_exact(stream, message_size).decode("utf-8"))
    if not isinstance(payload, dict):
        raise NativeMessagingProtocolError("Native Messaging消息必须是JSON对象")
    return payload


def write_message(stream: BinaryIO, message: Mapping[str, Any]) -> None:
    payload = json.dumps(
        dict(message),
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    if len(payload) > MAX_HOST_MESSAGE_BYTES:
        raise NativeMessagingProtocolError("Native Messaging宿主响应超过1MB")
    stream.write(struct.pack("=I", len(payload)))
    stream.write(payload)
    stream.flush()
