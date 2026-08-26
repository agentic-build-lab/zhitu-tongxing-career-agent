from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
import json
import math
import re
from typing import Any

from .models import ChatMessage, MessageDirection
from .reply_context import (
    ConversationIdentityLike,
    MemoryReader,
    ReplyGenerationRequest,
    read_field,
)


_CJK_PATTERN = re.compile(
    r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff"
    r"\u3040-\u30ff\uac00-\ud7af]"
)


def estimate_text_tokens(text: str) -> int:
    """Estimate prompt tokens without a model-specific tokenizer.

    CJK characters and punctuation are conservatively treated as one token.
    Contiguous ASCII letters/digits are estimated at four characters per token.
    The estimate is deterministic and intentionally slightly conservative for
    the predominantly Chinese chat context used by this application.
    """

    tokens = 0
    ascii_run = 0

    def flush_ascii() -> None:
        nonlocal ascii_run, tokens
        if ascii_run:
            tokens += math.ceil(ascii_run / 4)
            ascii_run = 0

    for character in text:
        if character.isascii() and (character.isalnum() or character in "_-"):
            ascii_run += 1
            continue
        flush_ascii()
        if character.isspace():
            continue
        if _CJK_PATTERN.fullmatch(character) or not character.isascii():
            tokens += 1
        else:
            tokens += 1
    flush_ascii()
    return tokens


def _truncate_to_tokens(text: str, budget: int, *, keep_tail: bool = False) -> str:
    cleaned = text.strip()
    if budget <= 0 or not cleaned:
        return ""
    if estimate_text_tokens(cleaned) <= budget:
        return cleaned

    ellipsis = "…"
    ellipsis_cost = estimate_text_tokens(ellipsis)
    if budget <= ellipsis_cost:
        return ellipsis if budget == ellipsis_cost else ""

    characters = list(reversed(cleaned)) if keep_tail else list(cleaned)
    selected: list[str] = []
    available = budget - ellipsis_cost
    for character in characters:
        candidate = "".join(reversed(selected + [character])) if keep_tail else "".join(selected + [character])
        if estimate_text_tokens(candidate) > available:
            break
        selected.append(character)
    if not selected:
        return ellipsis
    body = "".join(reversed(selected)) if keep_tail else "".join(selected)
    return f"{ellipsis}{body}" if keep_tail else f"{body}{ellipsis}"


class _TokenAllocator:
    def __init__(self, limit: int) -> None:
        self.limit = limit
        self.used = 0

    @property
    def remaining(self) -> int:
        return max(0, self.limit - self.used)

    def take(self, text: str) -> bool:
        cost = estimate_text_tokens(text)
        if cost > self.remaining:
            return False
        self.used += cost
        return True

    def take_truncated(self, text: str, *, keep_tail: bool = False) -> str:
        selected = _truncate_to_tokens(text, self.remaining, keep_tail=keep_tail)
        self.used += estimate_text_tokens(selected)
        return selected


class ReplyContextAssembler:
    """Build bounded reply context using a strict, deterministic priority order."""

    def __init__(
        self,
        memory_reader: MemoryReader | None = None,
        *,
        default_token_budget: int = 2_048,
        max_recent_messages: int = 40,
        fact_limit: int = 20,
        episode_limit: int = 10,
        style_example_limit: int = 5,
    ) -> None:
        if default_token_budget < 1:
            raise ValueError("default_token_budget must be at least one")
        for name, value in (
            ("max_recent_messages", max_recent_messages),
            ("fact_limit", fact_limit),
            ("episode_limit", episode_limit),
            ("style_example_limit", style_example_limit),
        ):
            if value < 1:
                raise ValueError(f"{name} must be at least one")
        self.memory_reader = memory_reader
        self.default_token_budget = default_token_budget
        self.max_recent_messages = max_recent_messages
        self.fact_limit = fact_limit
        self.episode_limit = episode_limit
        self.style_example_limit = style_example_limit

    def build(
        self,
        conversation: Sequence[ChatMessage],
        maximum_characters: int,
        identity: ConversationIdentityLike,
        *,
        persona_id: str = "",
        persona_summary: str = "",
        relationship_mode: str = "",
        scenario_id: str = "",
        scenario_rules: Sequence[str] | str = (),
        token_budget: int | None = None,
    ) -> ReplyGenerationRequest:
        if maximum_characters < 1:
            raise ValueError("maximum_characters must be at least one")
        effective_budget = (
            self.default_token_budget if token_budget is None else token_budget
        )
        if effective_budget < 1:
            raise ValueError("token_budget must be at least one")

        usable_conversation = [
            message
            for message in conversation
            if message.direction in (MessageDirection.OTHER, MessageDirection.SELF)
            and message.normalized_text()
        ][-self.max_recent_messages :]
        query = self._current_incoming_text(usable_conversation)
        facts, episodes, summary, style_examples = self._read_memories(
            identity=identity,
            query=query,
            persona_id=persona_id,
            scenario_id=scenario_id,
            relationship_mode=relationship_mode,
        )

        allocator = _TokenAllocator(effective_budget)
        recruitment_context = scenario_id.strip() == "recruitment_job_seeker"
        if recruitment_context:
            conversation_reserve = min(256, max(12, effective_budget // 4))
            priority_allocator = _TokenAllocator(
                max(1, effective_budget - conversation_reserve)
            )
            selected_persona, selected_rules = self._allocate_scenario(
                persona_summary=persona_summary,
                relationship_mode=relationship_mode,
                scenario_id=scenario_id,
                scenario_rules=self._normalize_rules(scenario_rules),
                allocator=priority_allocator,
                rules_first=True,
            )
            selected_facts = self._allocate_items(
                facts,
                priority_allocator,
                header="[已确认事实]",
            )
            allocator.used = priority_allocator.used
            selected_conversation = self._allocate_conversation(
                usable_conversation,
                allocator,
            )
        else:
            selected_conversation = self._allocate_conversation(
                usable_conversation,
                allocator,
            )
            selected_facts = self._allocate_items(
                facts,
                allocator,
                header="[已确认事实]",
            )
            selected_persona, selected_rules = self._allocate_scenario(
                persona_summary=persona_summary,
                relationship_mode=relationship_mode,
                scenario_id=scenario_id,
                scenario_rules=self._normalize_rules(scenario_rules),
                allocator=allocator,
            )
        selected_summary = self._allocate_single_text(
            summary,
            allocator,
            header="[历史摘要]",
            allow_truncation=True,
        )
        selected_episodes = self._allocate_items(
            episodes,
            allocator,
            header="[相关事件]",
        )
        selected_style_examples = self._allocate_items(
            style_examples,
            allocator,
            header="[本人历史表达示例]",
        )

        return ReplyGenerationRequest(
            conversation=selected_conversation,
            maximum_characters=maximum_characters,
            identity=identity,
            persona_id=persona_id.strip(),
            persona_summary=selected_persona,
            relationship_mode=relationship_mode.strip(),
            scenario_id=scenario_id.strip(),
            scenario_rules=selected_rules,
            facts=selected_facts,
            episodic_memories=selected_episodes,
            conversation_summary=selected_summary,
            style_examples=selected_style_examples,
            token_budget=effective_budget,
            used_tokens=allocator.used,
        )

    def assemble(
        self,
        conversation: Sequence[ChatMessage],
        maximum_characters: int,
        identity: ConversationIdentityLike,
        **kwargs: Any,
    ) -> ReplyGenerationRequest:
        """Compatibility alias for callers that use assembler terminology."""

        return self.build(conversation, maximum_characters, identity, **kwargs)

    def _read_memories(
        self,
        *,
        identity: ConversationIdentityLike,
        query: str,
        persona_id: str,
        scenario_id: str,
        relationship_mode: str,
    ) -> tuple[list[str], list[str], str, list[str]]:
        if self.memory_reader is None:
            return [], [], "", []

        scenario_filter = scenario_id.strip() or None
        relationship_filter = relationship_mode.strip() or None
        raw_facts = self.memory_reader.retrieve_facts(
            identity,
            query,
            scenario_id=scenario_filter,
            limit=self.fact_limit,
        )
        facts = [
            self._format_fact(item)
            for item in raw_facts
            if self._is_confirmed_fact(item)
        ]
        facts = [item for item in facts if item]
        if not facts and query:
            raw_facts = self.memory_reader.retrieve_facts(
                identity,
                "",
                scenario_id=scenario_filter,
                limit=self.fact_limit,
            )
            facts = [
                self._format_fact(item)
                for item in raw_facts
                if self._is_confirmed_fact(item)
            ]
            facts = [item for item in facts if item]
        raw_episodes = self.memory_reader.retrieve_episodes(
            identity,
            query,
            scenario_id=scenario_filter,
            limit=self.episode_limit,
        )
        if not raw_episodes and query:
            raw_episodes = self.memory_reader.retrieve_episodes(
                identity,
                "",
                scenario_id=scenario_filter,
                limit=self.episode_limit,
            )
        raw_summary = self.memory_reader.latest_summary(
            identity,
            scenario_id=scenario_filter,
        )
        raw_style_examples = self.memory_reader.retrieve_style_examples(
            identity,
            query,
            persona_id=persona_id.strip() or None,
            scenario_id=scenario_filter,
            relationship_mode=relationship_filter,
            limit=self.style_example_limit,
            active_only=True,
        )
        style_examples = [
            self._format_style_example(item)
            for item in raw_style_examples
            if self._is_style_evidence(item)
        ]
        style_examples = [item for item in style_examples if item]
        if not style_examples and query:
            raw_style_examples = self.memory_reader.retrieve_style_examples(
                identity,
                "",
                persona_id=persona_id.strip() or None,
                scenario_id=scenario_filter,
                relationship_mode=relationship_filter,
                limit=self.style_example_limit,
                active_only=True,
            )
            style_examples = [
                self._format_style_example(item)
                for item in raw_style_examples
                if self._is_style_evidence(item)
            ]
            style_examples = [item for item in style_examples if item]

        episodes = [self._format_episode(item) for item in raw_episodes]
        summary = self._format_summary(raw_summary) if raw_summary is not None else ""
        return (
            facts,
            [item for item in episodes if item],
            summary,
            style_examples,
        )

    @staticmethod
    def _current_incoming_text(conversation: Sequence[ChatMessage]) -> str:
        for message in reversed(conversation):
            if message.direction is MessageDirection.OTHER:
                return message.normalized_text()
        return ""

    @staticmethod
    def _normalize_rules(rules: Sequence[str] | str) -> tuple[str, ...]:
        values = (rules,) if isinstance(rules, str) else tuple(rules)
        return tuple(value.strip() for value in values if value.strip())

    @staticmethod
    def _allocate_conversation(
        conversation: Sequence[ChatMessage],
        allocator: _TokenAllocator,
    ) -> tuple[ChatMessage, ...]:
        if not conversation:
            return ()
        header = "[最近对话]"
        header_cost = estimate_text_tokens(header)
        if header_cost >= allocator.remaining:
            return ()

        allocator.used += header_cost
        selected_reversed: list[ChatMessage] = []
        for message in reversed(conversation):
            role = "对方" if message.direction is MessageDirection.OTHER else "我"
            prefix = f"{role}："
            prefix_cost = estimate_text_tokens(prefix)
            if prefix_cost >= allocator.remaining:
                break
            text = message.normalized_text()
            full = f"{prefix}{text}"
            if allocator.take(full):
                selected_reversed.append(replace(message, text=text))
                continue
            allocator.used += prefix_cost
            truncated = allocator.take_truncated(text, keep_tail=True)
            if truncated:
                selected_reversed.append(replace(message, text=truncated))
            break

        if not selected_reversed:
            allocator.used -= header_cost
            return ()
        return tuple(reversed(selected_reversed))

    @staticmethod
    def _allocate_items(
        items: Sequence[str],
        allocator: _TokenAllocator,
        *,
        header: str,
    ) -> tuple[str, ...]:
        selected: list[str] = []
        header_cost = estimate_text_tokens(header)
        for item in items:
            normalized = item.strip()
            if not normalized:
                continue
            extra_header = header_cost if not selected else 0
            item_cost = estimate_text_tokens(f"- {normalized}")
            if extra_header + item_cost > allocator.remaining:
                continue
            allocator.used += extra_header + item_cost
            selected.append(normalized)
        return tuple(selected)

    @staticmethod
    def _allocate_scenario(
        *,
        persona_summary: str,
        relationship_mode: str,
        scenario_id: str,
        scenario_rules: tuple[str, ...],
        allocator: _TokenAllocator,
        rules_first: bool = False,
    ) -> tuple[str, tuple[str, ...]]:
        persona = persona_summary.strip()
        scenario_lines = [
            value
            for value in (
                f"场景：{scenario_id.strip()}" if scenario_id.strip() else "",
                (
                    f"关系模式：{relationship_mode.strip()}"
                    if relationship_mode.strip()
                    else ""
                ),
            )
            if value
        ]
        header = "[场景与人物]"
        header_cost = estimate_text_tokens(header)
        selected_any = False
        selected_persona = ""
        selected_rules: list[str] = []

        for line in scenario_lines:
            extra_header = header_cost if not selected_any else 0
            cost = estimate_text_tokens(line)
            if extra_header + cost <= allocator.remaining:
                allocator.used += extra_header + cost
                selected_any = True

        def allocate_persona() -> None:
            nonlocal selected_any, selected_persona
            if not persona:
                return
            label = "人物风格："
            extra_header = header_cost if not selected_any else 0
            required = extra_header + estimate_text_tokens(label)
            if required < allocator.remaining:
                allocator.used += required
                selected_persona = allocator.take_truncated(persona)
                selected_any = bool(selected_persona) or selected_any

        def allocate_rules() -> None:
            nonlocal selected_any
            for rule in scenario_rules:
                label = "规则："
                extra_header = header_cost if not selected_any else 0
                cost = extra_header + estimate_text_tokens(f"{label}{rule}")
                if cost > allocator.remaining:
                    continue
                allocator.used += cost
                selected_any = True
                selected_rules.append(rule)

        if rules_first:
            allocate_rules()
            allocate_persona()
        else:
            allocate_persona()
            allocate_rules()
        return selected_persona, tuple(selected_rules)

    @staticmethod
    def _allocate_single_text(
        text: str,
        allocator: _TokenAllocator,
        *,
        header: str,
        allow_truncation: bool,
    ) -> str:
        normalized = text.strip()
        if not normalized:
            return ""
        header_cost = estimate_text_tokens(header)
        if header_cost >= allocator.remaining:
            return ""
        allocator.used += header_cost
        if allocator.take(normalized):
            return normalized
        if allow_truncation:
            selected = allocator.take_truncated(normalized)
            if selected:
                return selected
        allocator.used -= header_cost
        return ""

    @staticmethod
    def _is_confirmed_fact(value: object) -> bool:
        status = read_field(value, "status")
        status_value = getattr(status, "value", status)
        return str(status_value).strip().lower() == "user_confirmed"

    @staticmethod
    def _is_style_evidence(value: object) -> bool:
        origin = read_field(value, "origin")
        origin_value = getattr(origin, "value", origin)
        return str(origin_value).strip().lower() in {
            "human",
            "user_edited_ai",
        }

    @classmethod
    def _format_fact(cls, value: object) -> str:
        key = cls._stringify(read_field(value, "fact_key"))
        fact_value = cls._stringify(read_field(value, "fact_value"))
        if not key or not fact_value:
            return ""
        return f"{key}：{fact_value}"

    @classmethod
    def _format_episode(cls, value: object) -> str:
        title = cls._stringify(read_field(value, "title"))
        content = cls._stringify(read_field(value, "content"))
        occurred_at = cls._stringify(read_field(value, "occurred_at"))
        body = f"{title}：{content}" if title and content else title or content
        if occurred_at and body:
            return f"{occurred_at}｜{body}"
        return body

    @classmethod
    def _format_summary(cls, value: object) -> str:
        summary = cls._stringify(read_field(value, "summary_text"))
        open_items = read_field(value, "open_items", ())
        if isinstance(open_items, str):
            open_item_text = open_items.strip()
        else:
            open_item_text = "；".join(
                cls._stringify(item) for item in (open_items or ()) if cls._stringify(item)
            )
        if summary and open_item_text:
            return f"{summary}\n未完成事项：{open_item_text}"
        return summary or open_item_text

    @classmethod
    def _format_style_example(cls, value: object) -> str:
        incoming = read_field(value, "incoming_context", "")
        if isinstance(incoming, str):
            incoming_text = incoming.strip()
        else:
            incoming_text = " / ".join(
                cls._stringify(item) for item in (incoming or ()) if cls._stringify(item)
            )
        reply = cls._stringify(read_field(value, "reply_text"))
        if not reply:
            return ""
        return f"对方：{incoming_text}\n本人：{reply}" if incoming_text else f"本人：{reply}"

    @staticmethod
    def _stringify(value: object) -> str:
        if value is None:
            return ""
        if isinstance(value, str):
            return value.strip()
        if isinstance(value, (dict, list, tuple)):
            return json.dumps(value, ensure_ascii=False, sort_keys=True)
        return str(value).strip()
