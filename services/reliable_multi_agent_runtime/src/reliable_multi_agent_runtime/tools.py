"""Deterministic local tools; no network, model, browser, or paid API access."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from typing import Any, Mapping

from .contracts import JsonObject, ToolCall, canonical_json, stable_hash
from .errors import InvalidToolArguments, UnknownTool


@dataclass(frozen=True, slots=True)
class ToolSpec:
    name: str
    sensitive: bool
    description: str


class LocalToolRegistry:
    """Owns the executor's tool allow-list and argument validation."""

    def __init__(self) -> None:
        self._specs = {
            "lookup_fixture": ToolSpec(
                name="lookup_fixture",
                sensitive=False,
                description="Return a deterministic digest for a local fixture key.",
            ),
            "write_audit_record": ToolSpec(
                name="write_audit_record",
                sensitive=True,
                description="Write one local demo record inside the SQLite transaction.",
            ),
        }

    def get_spec(self, tool_name: str) -> ToolSpec:
        try:
            return self._specs[tool_name]
        except KeyError as exc:
            raise UnknownTool(tool_name) from exc

    def prepare_call(
        self,
        tool_name: str,
        arguments: Mapping[str, Any],
        idempotency_key: str,
    ) -> ToolCall:
        if not idempotency_key.strip():
            raise InvalidToolArguments("idempotency_key must not be empty")
        spec = self.get_spec(tool_name)
        normalized = dict(arguments)
        if spec.name == "lookup_fixture":
            if set(normalized) != {"fixture_key"} or not isinstance(
                normalized["fixture_key"], str
            ):
                raise InvalidToolArguments(
                    "lookup_fixture requires one string fixture_key"
                )
        elif spec.name == "write_audit_record":
            if set(normalized) != {"record_key", "value"}:
                raise InvalidToolArguments(
                    "write_audit_record requires record_key and value"
                )
            if not isinstance(normalized["record_key"], str) or not normalized[
                "record_key"
            ].strip():
                raise InvalidToolArguments("record_key must be a non-empty string")
            try:
                canonical_json(normalized["value"])
            except (TypeError, ValueError) as exc:
                raise InvalidToolArguments("value must be JSON serializable") from exc
        return ToolCall(
            tool_name=tool_name,
            arguments=normalized,
            idempotency_key=idempotency_key,
        )

    def execute(
        self,
        connection: sqlite3.Connection,
        task_id: str,
        event_revision: int,
        call: ToolCall,
    ) -> JsonObject:
        """Execute only after the event store has opened its local transaction."""

        spec = self.get_spec(call.tool_name)
        if spec.name == "lookup_fixture":
            fixture_key = str(call.arguments["fixture_key"])
            return {
                "fixture_key": fixture_key,
                "fixture_digest": stable_hash(
                    {"fixture_key": fixture_key, "source": "local_fixture_v1"}
                ),
                "source": "local_fixture_v1",
            }

        if spec.name == "write_audit_record":
            record_key = str(call.arguments["record_key"])
            value_json = canonical_json(call.arguments["value"])
            connection.execute(
                """
                INSERT INTO demo_records (
                    task_id, record_key, value_json, created_revision
                ) VALUES (?, ?, ?, ?)
                """,
                (task_id, record_key, value_json, event_revision),
            )
            return {
                "record_key": record_key,
                "value_hash": stable_hash(call.arguments["value"]),
                "stored_revision": event_revision,
            }

        raise UnknownTool(call.tool_name)

