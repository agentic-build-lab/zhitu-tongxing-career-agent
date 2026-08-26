from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
import hashlib
import re


@dataclass(frozen=True, slots=True)
class Point:
    x: int
    y: int


@dataclass(frozen=True, slots=True)
class Rect:
    x: int
    y: int
    width: int
    height: int

    def validate(self) -> None:
        if self.x < 0 or self.y < 0:
            raise ValueError("截图区域坐标不能为负数")
        if self.width <= 0 or self.height <= 0:
            raise ValueError("截图区域宽高必须大于 0")

    def as_pyautogui_region(self) -> tuple[int, int, int, int]:
        self.validate()
        return (self.x, self.y, self.width, self.height)


@dataclass(frozen=True, slots=True)
class OcrToken:
    text: str
    confidence: float
    left: int
    top: int
    right: int
    bottom: int

    @property
    def width(self) -> int:
        return max(0, self.right - self.left)

    @property
    def height(self) -> int:
        return max(0, self.bottom - self.top)

    @property
    def center_x(self) -> float:
        return (self.left + self.right) / 2


class MessageDirection(str, Enum):
    OTHER = "other"
    SELF = "self"
    SYSTEM = "system"


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def normalize_message_text(text: str) -> str:
    normalized = re.sub(r"\s+", " ", text).strip()
    return normalized.replace("\u200b", "")


@dataclass(frozen=True, slots=True)
class ChatMessage:
    direction: MessageDirection
    text: str
    left: int
    top: int
    right: int
    bottom: int
    observed_at: str = ""
    sender_name: str = ""

    def normalized_text(self) -> str:
        return normalize_message_text(self.text)


def transcript_fingerprint(messages: list[ChatMessage], tail_size: int = 6) -> str:
    material = "\n".join(
        f"{message.direction.value}:{normalize_message_text(message.sender_name)}:{message.normalized_text()}"
        for message in messages[-tail_size:]
        if message.direction is not MessageDirection.SYSTEM
    )
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


class ReplyRisk(str, Enum):
    LOW = "low"
    REVIEW = "review"


@dataclass(frozen=True, slots=True)
class ReplyCandidate:
    text: str
    tone: str = "自然"


@dataclass(frozen=True, slots=True)
class ReplyBundle:
    candidates: tuple[ReplyCandidate, ...]
    best_index: int
    risk: ReplyRisk
    risk_reasons: tuple[str, ...] = ()

    @property
    def selected_text(self) -> str:
        return self.candidates[self.best_index].text


@dataclass(frozen=True, slots=True)
class PendingReply:
    conversation_id: str
    incoming: ChatMessage
    incoming_fingerprint: str
    bundle: ReplyBundle
    generation_id: str = ""
    channel_type: str = "desktop_visual"
    channel_account_id: str = "default"
    participant_id: str = "active_contact"
    persona_id: str = "default"
    scenario_id: str = "general_chat"
    relationship_mode: str = "default"
    target_guard_text: str = ""
    target_chat_kind: str = "direct"
