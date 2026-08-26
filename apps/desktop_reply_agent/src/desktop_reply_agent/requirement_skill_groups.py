from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Mapping, Sequence


_CLAUSE_PATTERN = re.compile(r"[^。\n；;]+")
_ALTERNATIVE_MARKERS = (
    "任选其一",
    "其中之一",
    "其中一种",
    "任意一种",
    "至少一种",
    "任一种",
    "任一即可",
    "二选一",
    "之一",
    "任一",
)
_LIST_SEPARATOR_PATTERN = re.compile(
    r"^(?:\s|、|，|,|/|或|或者|和|及)*$"
)
_DIRECT_OR_PATTERN = re.compile(r"^\s*(?:或|或者)\s*$")
_MARKER_PREFIX_PATTERN = re.compile(
    r"^(?:\s|等|框架|工具|语言|技术|库)*$"
)


@dataclass(frozen=True)
class _SkillMention:
    canonical_name: str
    start: int
    end: int


def alternative_group_label(options: Sequence[str]) -> str:
    return " / ".join(options) + "（任选其一）"


def find_alternative_skill_groups(
    text: str,
    skill_aliases: Mapping[str, Sequence[str]],
) -> list[tuple[str, ...]]:
    """Return explicit alternative skill groups without treating normal lists as OR.

    Direct ``A或B`` pairs are alternatives. Slash/comma/enumeration lists are only
    alternatives when followed by an explicit marker such as ``之一`` or ``任一``.
    """

    groups: list[tuple[str, ...]] = []
    for clause_match in _CLAUSE_PATTERN.finditer(text.casefold()):
        clause = clause_match.group(0)
        mentions = _skill_mentions(clause, skill_aliases)
        if len(mentions) < 2:
            continue
        clause_groups: list[list[_SkillMention]] = []

        for marker in _ALTERNATIVE_MARKERS:
            for marker_match in re.finditer(re.escape(marker), clause):
                before = [
                    mention
                    for mention in mentions
                    if mention.end <= marker_match.start()
                ]
                if not before:
                    continue
                current = before[-1]
                if not _MARKER_PREFIX_PATTERN.fullmatch(
                    clause[current.end : marker_match.start()]
                ):
                    continue
                grouped = [current]
                for previous in reversed(before[:-1]):
                    gap = clause[previous.end : grouped[0].start]
                    if not _LIST_SEPARATOR_PATTERN.fullmatch(gap):
                        break
                    grouped.insert(0, previous)
                if len(grouped) >= 2:
                    clause_groups.append(grouped)

        for previous, current in zip(mentions, mentions[1:]):
            if _DIRECT_OR_PATTERN.fullmatch(clause[previous.end : current.start]):
                clause_groups.append([previous, current])

        for grouped in _merge_overlapping_groups(clause_groups):
            options = tuple(
                dict.fromkeys(mention.canonical_name for mention in grouped)
            )
            if len(options) >= 2 and options not in groups:
                groups.append(options)
    return groups


def _skill_mentions(
    clause: str,
    skill_aliases: Mapping[str, Sequence[str]],
) -> list[_SkillMention]:
    candidates: list[tuple[int, int, int, str]] = []
    for canonical_name, aliases in skill_aliases.items():
        for alias in dict.fromkeys(
            value.casefold().strip()
            for value in (canonical_name, *aliases)
            if value.strip()
        ):
            pattern = _alias_pattern(alias)
            for match in pattern.finditer(clause):
                candidates.append(
                    (
                        match.start(),
                        match.end(),
                        len(alias),
                        canonical_name,
                    )
                )

    # Prefer the longest alias when catalog entries overlap at the same position.
    candidates.sort(key=lambda item: (item[0], -item[2], item[1], item[3]))
    mentions: list[_SkillMention] = []
    for start, end, _, canonical_name in candidates:
        if any(
            start < existing.end and end > existing.start
            for existing in mentions
        ):
            continue
        mentions.append(_SkillMention(canonical_name, start, end))
    mentions.sort(key=lambda item: (item.start, item.end, item.canonical_name))
    return mentions


def _alias_pattern(alias: str) -> re.Pattern[str]:
    escaped = re.escape(alias)
    if alias.isascii() and alias.isalnum() and len(alias) <= 3:
        return re.compile(rf"(?<![a-z0-9]){escaped}(?![a-z0-9])")
    return re.compile(escaped)


def _merge_overlapping_groups(
    groups: list[list[_SkillMention]],
) -> list[list[_SkillMention]]:
    merged: list[list[_SkillMention]] = []
    for group in sorted(
        groups,
        key=lambda values: (values[0].start, values[-1].end),
    ):
        overlapping = next(
            (
                existing
                for existing in merged
                if {
                    (item.canonical_name, item.start, item.end)
                    for item in existing
                }
                & {
                    (item.canonical_name, item.start, item.end)
                    for item in group
                }
            ),
            None,
        )
        if overlapping is None:
            merged.append(list(group))
            continue
        combined = {
            (item.canonical_name, item.start, item.end): item
            for item in (*overlapping, *group)
        }
        overlapping[:] = sorted(
            combined.values(),
            key=lambda item: (item.start, item.end, item.canonical_name),
        )
    return merged
