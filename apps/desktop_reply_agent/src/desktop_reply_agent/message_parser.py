from __future__ import annotations

from dataclasses import dataclass
from statistics import median
from typing import Iterable

from .models import (
    ChatMessage,
    MessageDirection,
    OcrToken,
    normalize_message_text,
    utc_now_iso,
)


@dataclass(frozen=True, slots=True)
class _VisualLine:
    text: str
    left: int
    top: int
    right: int
    bottom: int
    direction: MessageDirection
    sender_name: str = ""

    @property
    def height(self) -> int:
        return max(1, self.bottom - self.top)


class MessageParser:
    """Turn positioned OCR tokens into direction-aware chat messages.

    OCR coordinates are expected to be relative to the captured chat region.  A
    line closer to the left edge is treated as the other participant, a line
    closer to the right edge as the current user, and near-centred text as a
    system message.  Vertically adjacent lines with the same direction are
    merged, which reconstructs common multi-line chat bubbles.
    """

    def __init__(
        self,
        chat_width: int,
        alignment_dead_zone_ratio: float = 0.06,
        line_merge_gap_ratio: float = 0.8,
        minimum_confidence: float = 0.0,
        other_message_side: str = "left",
    ) -> None:
        if chat_width <= 0:
            raise ValueError("chat_width must be greater than zero")
        if not 0 <= alignment_dead_zone_ratio < 1:
            raise ValueError("alignment_dead_zone_ratio must be in [0, 1)")
        if line_merge_gap_ratio < 0:
            raise ValueError("line_merge_gap_ratio cannot be negative")
        if not 0 <= minimum_confidence <= 1:
            raise ValueError("minimum_confidence must be in [0, 1]")
        if other_message_side not in {"left", "right"}:
            raise ValueError("other_message_side must be 'left' or 'right'")
        self.chat_width = chat_width
        self.alignment_dead_zone_ratio = alignment_dead_zone_ratio
        self.line_merge_gap_ratio = line_merge_gap_ratio
        self.minimum_confidence = minimum_confidence
        self.other_message_side = other_message_side

    def parse(
        self,
        tokens: Iterable[OcrToken],
        observed_at: str = "",
        group_member_names: Iterable[str] = (),
    ) -> list[ChatMessage]:
        usable_tokens = [
            token
            for token in tokens
            if normalize_message_text(token.text)
            and token.confidence >= self.minimum_confidence
            and token.right > token.left
            and token.bottom > token.top
        ]
        if not usable_tokens:
            return []

        visual_rows = self._group_tokens_into_rows(usable_tokens)
        lines = [self._row_to_line(row) for row in visual_rows]
        lines = self._bind_group_senders(lines, group_member_names)
        timestamp = observed_at or utc_now_iso()
        return self._merge_adjacent_lines(lines, timestamp)

    def _group_tokens_into_rows(
        self,
        tokens: list[OcrToken],
    ) -> list[list[OcrToken]]:
        rows: list[list[OcrToken]] = []
        for token in sorted(tokens, key=lambda item: (item.top, item.left)):
            matching_row: list[OcrToken] | None = None
            best_distance = float("inf")
            token_center_y = (token.top + token.bottom) / 2
            for row in rows:
                row_top = min(item.top for item in row)
                row_bottom = max(item.bottom for item in row)
                row_center_y = (row_top + row_bottom) / 2
                overlap = min(row_bottom, token.bottom) - max(row_top, token.top)
                minimum_height = max(1, min(row_bottom - row_top, token.height))
                same_line = (
                    overlap / minimum_height >= 0.4
                    or abs(row_center_y - token_center_y) <= minimum_height * 0.35
                )
                distance = abs(row_center_y - token_center_y)
                if same_line and distance < best_distance:
                    matching_row = row
                    best_distance = distance
            if matching_row is None:
                rows.append([token])
            else:
                matching_row.append(token)
        return sorted(rows, key=lambda row: min(item.top for item in row))

    def _row_to_line(self, row: list[OcrToken]) -> _VisualLine:
        ordered = sorted(row, key=lambda token: token.left)
        text_parts: list[str] = []
        previous: OcrToken | None = None
        for token in ordered:
            text = normalize_message_text(token.text)
            if previous is not None and self._needs_space(previous, token):
                text_parts.append(" ")
            text_parts.append(text)
            previous = token
        left = min(token.left for token in ordered)
        top = min(token.top for token in ordered)
        right = max(token.right for token in ordered)
        bottom = max(token.bottom for token in ordered)
        return _VisualLine(
            text="".join(text_parts),
            left=left,
            top=top,
            right=right,
            bottom=bottom,
            direction=self._classify_direction(left, right),
        )

    @staticmethod
    def _bind_group_senders(
        lines: list[_VisualLine],
        group_member_names: Iterable[str],
    ) -> list[_VisualLine]:
        known_names = {
            normalize_message_text(name).casefold()
            for name in group_member_names
            if normalize_message_text(name)
        }
        if not known_names or len(lines) < 2:
            return lines
        typical_height = float(median(line.height for line in lines))
        maximum_gap = max(8.0, typical_height * 1.4)
        result: list[_VisualLine] = []
        index = 0
        while index < len(lines):
            current = lines[index]
            if index + 1 < len(lines):
                following = lines[index + 1]
                vertical_gap = following.top - current.bottom
                is_sender_label = (
                    current.direction is MessageDirection.OTHER
                    and following.direction is MessageDirection.OTHER
                    and normalize_message_text(current.text).casefold() in known_names
                    and -typical_height * 0.1 <= vertical_gap <= maximum_gap
                    and abs(current.left - following.left) <= typical_height * 2
                )
                if is_sender_label:
                    result.append(
                        _VisualLine(
                            text=following.text,
                            left=following.left,
                            top=following.top,
                            right=following.right,
                            bottom=following.bottom,
                            direction=following.direction,
                            sender_name=normalize_message_text(current.text),
                        )
                    )
                    index += 2
                    continue
            result.append(current)
            index += 1
        return result

    @staticmethod
    def _needs_space(previous: OcrToken, current: OcrToken) -> bool:
        horizontal_gap = current.left - previous.right
        reference_height = max(1, min(previous.height, current.height))
        if horizontal_gap <= reference_height * 0.25:
            return False
        previous_text = normalize_message_text(previous.text)
        current_text = normalize_message_text(current.text)
        if not previous_text or not current_text:
            return False
        return previous_text[-1].isascii() and current_text[0].isascii()

    def _classify_direction(self, left: int, right: int) -> MessageDirection:
        left_margin = max(0, left)
        right_margin = max(0, self.chat_width - right)
        dead_zone_pixels = self.chat_width * self.alignment_dead_zone_ratio
        if abs(left_margin - right_margin) <= dead_zone_pixels:
            return MessageDirection.SYSTEM
        line_side = "left" if left_margin < right_margin else "right"
        return (
            MessageDirection.OTHER
            if line_side == self.other_message_side
            else MessageDirection.SELF
        )

    def _merge_adjacent_lines(
        self,
        lines: list[_VisualLine],
        observed_at: str,
    ) -> list[ChatMessage]:
        if not lines:
            return []
        typical_height = float(median(line.height for line in lines))
        maximum_gap = max(3.0, typical_height * self.line_merge_gap_ratio)
        messages: list[ChatMessage] = []
        current = lines[0]
        for following in lines[1:]:
            vertical_gap = following.top - current.bottom
            can_merge = (
                following.direction is current.direction
                and not following.sender_name
                and -typical_height * 0.25 <= vertical_gap <= maximum_gap
            )
            if can_merge:
                current = _VisualLine(
                    text=f"{current.text}\n{following.text}",
                    left=min(current.left, following.left),
                    top=min(current.top, following.top),
                    right=max(current.right, following.right),
                    bottom=max(current.bottom, following.bottom),
                    direction=current.direction,
                    sender_name=current.sender_name,
                )
                continue
            messages.append(self._to_message(current, observed_at))
            current = following
        messages.append(self._to_message(current, observed_at))
        return messages

    @staticmethod
    def _to_message(line: _VisualLine, observed_at: str) -> ChatMessage:
        return ChatMessage(
            direction=line.direction,
            text=line.text,
            left=line.left,
            top=line.top,
            right=line.right,
            bottom=line.bottom,
            observed_at=observed_at,
            sender_name=line.sender_name,
        )


def parse_chat_messages(
    tokens: Iterable[OcrToken],
    chat_width: int,
    alignment_dead_zone_ratio: float = 0.06,
    line_merge_gap_ratio: float = 0.8,
    minimum_confidence: float = 0.0,
    other_message_side: str = "left",
    observed_at: str = "",
    group_member_names: Iterable[str] = (),
) -> list[ChatMessage]:
    """Functional facade for callers that do not need a persistent parser."""

    return MessageParser(
        chat_width=chat_width,
        alignment_dead_zone_ratio=alignment_dead_zone_ratio,
        line_merge_gap_ratio=line_merge_gap_ratio,
        minimum_confidence=minimum_confidence,
        other_message_side=other_message_side,
    ).parse(
        tokens,
        observed_at=observed_at,
        group_member_names=group_member_names,
    )
