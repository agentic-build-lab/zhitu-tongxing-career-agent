"""SQLite event log, checkpoint, CAS, and local idempotent effect boundary."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .contracts import (
    AgentMessage,
    AgentRole,
    ApprovalStatus,
    EffectOutcome,
    JsonObject,
    TERMINAL_STATUSES,
    ToolCall,
    ToolExecution,
    WorkflowState,
    canonical_json,
    stable_hash,
)
from .errors import (
    ApprovalRequired,
    ApprovalStale,
    CheckpointMismatch,
    EventChainCorrupted,
    IdempotencyKeyReuse,
    InvalidTransition,
    RevisionConflict,
    WorkflowAlreadyExists,
    WorkflowNotFound,
)
from .reducer import reduce_event


GENESIS_HASH = "0" * 64


def _event_hash(
    task_id: str,
    revision: int,
    event_type: str,
    payload_json: str,
    previous_hash: str,
) -> str:
    body = "\n".join(
        (task_id, str(revision), event_type, payload_json, previous_hash)
    )
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


class SQLiteEventStore:
    """Uses one short-lived connection per operation for safe threaded tests."""

    def __init__(self, database_path: str | Path) -> None:
        self.database_path = Path(database_path)
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(
            str(self.database_path),
            timeout=10.0,
            isolation_level=None,
        )
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 10000")
        return connection

    def _initialize(self) -> None:
        connection = self._connect()
        try:
            connection.execute("PRAGMA journal_mode = WAL")
            connection.execute("PRAGMA synchronous = FULL")
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS workflow_events (
                    event_sequence INTEGER PRIMARY KEY AUTOINCREMENT,
                    task_id TEXT NOT NULL,
                    revision INTEGER NOT NULL,
                    event_type TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    previous_hash TEXT NOT NULL,
                    event_hash TEXT NOT NULL,
                    created_at TEXT NOT NULL DEFAULT (
                        strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
                    ),
                    UNIQUE (task_id, revision),
                    UNIQUE (event_hash)
                );

                CREATE INDEX IF NOT EXISTS workflow_events_task_revision
                    ON workflow_events (task_id, revision);

                CREATE TABLE IF NOT EXISTS workflow_checkpoints (
                    task_id TEXT PRIMARY KEY,
                    revision INTEGER NOT NULL,
                    state_json TEXT NOT NULL,
                    state_hash TEXT NOT NULL,
                    last_event_hash TEXT NOT NULL,
                    updated_at TEXT NOT NULL DEFAULT (
                        strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
                    )
                );

                CREATE TABLE IF NOT EXISTS tool_effects (
                    task_id TEXT NOT NULL,
                    idempotency_key TEXT NOT NULL,
                    tool_name TEXT NOT NULL,
                    arguments_hash TEXT NOT NULL,
                    execution_id TEXT NOT NULL,
                    execution_revision INTEGER NOT NULL,
                    result_json TEXT NOT NULL,
                    PRIMARY KEY (task_id, idempotency_key),
                    UNIQUE (execution_id)
                );

                CREATE TABLE IF NOT EXISTS demo_records (
                    task_id TEXT NOT NULL,
                    record_key TEXT NOT NULL,
                    value_json TEXT NOT NULL,
                    created_revision INTEGER NOT NULL,
                    PRIMARY KEY (task_id, record_key)
                );
                """
            )
        finally:
            connection.close()

    @staticmethod
    def _checkpoint_state(
        connection: sqlite3.Connection, task_id: str
    ) -> tuple[WorkflowState, str] | None:
        row = connection.execute(
            """
            SELECT state_json, last_event_hash
            FROM workflow_checkpoints
            WHERE task_id = ?
            """,
            (task_id,),
        ).fetchone()
        if row is None:
            return None
        return WorkflowState.from_dict(json.loads(row["state_json"])), str(
            row["last_event_hash"]
        )

    @staticmethod
    def _write_event_and_checkpoint(
        connection: sqlite3.Connection,
        state: WorkflowState,
        event_type: str,
        payload: JsonObject,
        previous_hash: str,
        expected_revision: int,
    ) -> str:
        payload_json = canonical_json(payload)
        current_event_hash = _event_hash(
            state.task_id,
            state.revision,
            event_type,
            payload_json,
            previous_hash,
        )
        connection.execute(
            """
            INSERT INTO workflow_events (
                task_id, revision, event_type, payload_json,
                previous_hash, event_hash
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                state.task_id,
                state.revision,
                event_type,
                payload_json,
                previous_hash,
                current_event_hash,
            ),
        )
        state_json = canonical_json(state.to_dict())
        state_hash = stable_hash(state.to_dict())
        if expected_revision == 0:
            connection.execute(
                """
                INSERT INTO workflow_checkpoints (
                    task_id, revision, state_json, state_hash, last_event_hash
                ) VALUES (?, ?, ?, ?, ?)
                """,
                (
                    state.task_id,
                    state.revision,
                    state_json,
                    state_hash,
                    current_event_hash,
                ),
            )
        else:
            cursor = connection.execute(
                """
                UPDATE workflow_checkpoints
                SET revision = ?, state_json = ?, state_hash = ?,
                    last_event_hash = ?,
                    updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
                WHERE task_id = ? AND revision = ?
                """,
                (
                    state.revision,
                    state_json,
                    state_hash,
                    current_event_hash,
                    state.task_id,
                    expected_revision,
                ),
            )
            if cursor.rowcount != 1:
                raise RevisionConflict(
                    state.task_id, expected_revision, state.revision
                )
        return current_event_hash

    def append_event(
        self,
        task_id: str,
        expected_revision: int,
        event_type: str,
        payload: JsonObject,
    ) -> WorkflowState:
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            checkpoint = self._checkpoint_state(connection, task_id)
            if checkpoint is None:
                if event_type != "workflow_created":
                    raise WorkflowNotFound(task_id)
                if expected_revision != 0:
                    raise RevisionConflict(task_id, expected_revision, 0)
                state = None
                previous_hash = GENESIS_HASH
            else:
                state, previous_hash = checkpoint
                if event_type == "workflow_created":
                    raise WorkflowAlreadyExists(task_id)
                if state.revision != expected_revision:
                    raise RevisionConflict(
                        task_id, expected_revision, state.revision
                    )

            new_state = reduce_event(
                state,
                event_type,
                payload,
                expected_revision + 1,
            )
            if new_state.task_id != task_id:
                raise InvalidTransition("event task_id does not match stream")
            self._write_event_and_checkpoint(
                connection,
                new_state,
                event_type,
                payload,
                previous_hash,
                expected_revision,
            )
            connection.execute("COMMIT")
            return new_state
        except BaseException:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def load_state(self, task_id: str) -> WorkflowState:
        connection = self._connect()
        try:
            checkpoint = self._checkpoint_state(connection, task_id)
            if checkpoint is None:
                raise WorkflowNotFound(task_id)
            return checkpoint[0]
        finally:
            connection.close()

    def replay(self, task_id: str) -> WorkflowState:
        connection = self._connect()
        try:
            rows = connection.execute(
                """
                SELECT revision, event_type, payload_json,
                       previous_hash, event_hash
                FROM workflow_events
                WHERE task_id = ?
                ORDER BY revision ASC
                """,
                (task_id,),
            ).fetchall()
        finally:
            connection.close()
        if not rows:
            raise WorkflowNotFound(task_id)

        state: WorkflowState | None = None
        previous_hash = GENESIS_HASH
        for expected_revision, row in enumerate(rows, start=1):
            revision = int(row["revision"])
            payload_json = str(row["payload_json"])
            event_type = str(row["event_type"])
            if revision != expected_revision or row["previous_hash"] != previous_hash:
                raise EventChainCorrupted(
                    f"broken event ordering or link at revision {revision}"
                )
            calculated_hash = _event_hash(
                task_id,
                revision,
                event_type,
                payload_json,
                previous_hash,
            )
            if calculated_hash != row["event_hash"]:
                raise EventChainCorrupted(
                    f"event hash mismatch at revision {revision}"
                )
            state = reduce_event(
                state,
                event_type,
                json.loads(payload_json),
                revision,
            )
            previous_hash = calculated_hash

        if state is None:
            raise WorkflowNotFound(task_id)
        return state

    def verify_checkpoint(self, task_id: str) -> WorkflowState:
        replayed = self.replay(task_id)
        connection = self._connect()
        try:
            row = connection.execute(
                """
                SELECT state_json, state_hash, last_event_hash
                FROM workflow_checkpoints
                WHERE task_id = ?
                """,
                (task_id,),
            ).fetchone()
            event_row = connection.execute(
                """
                SELECT event_hash
                FROM workflow_events
                WHERE task_id = ?
                ORDER BY revision DESC
                LIMIT 1
                """,
                (task_id,),
            ).fetchone()
        finally:
            connection.close()
        if row is None or event_row is None:
            raise WorkflowNotFound(task_id)
        replayed_json = canonical_json(replayed.to_dict())
        if (
            replayed_json != row["state_json"]
            or stable_hash(replayed.to_dict()) != row["state_hash"]
            or row["last_event_hash"] != event_row["event_hash"]
        ):
            raise CheckpointMismatch(task_id)
        return replayed

    def execute_idempotent_tool(
        self,
        task_id: str,
        expected_revision: int,
        call: ToolCall,
        sensitive: bool,
        approval_id: str | None,
        runner: Callable[[sqlite3.Connection, int], JsonObject],
    ) -> EffectOutcome:
        """Commit one local effect, event, and checkpoint in the same transaction.

        This is an exact-once boundary only for the included SQLite-local tools. It
        intentionally does not claim distributed exactly-once delivery.
        """

        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                """
                SELECT tool_name, arguments_hash, execution_id,
                       execution_revision, result_json
                FROM tool_effects
                WHERE task_id = ? AND idempotency_key = ?
                """,
                (task_id, call.idempotency_key),
            ).fetchone()
            if existing is not None:
                if (
                    existing["tool_name"] != call.tool_name
                    or existing["arguments_hash"] != call.arguments_hash
                ):
                    raise IdempotencyKeyReuse(
                        f"{task_id}/{call.idempotency_key} was reused with a new payload"
                    )
                checkpoint = self._checkpoint_state(connection, task_id)
                if checkpoint is None:
                    raise WorkflowNotFound(task_id)
                connection.execute("COMMIT")
                return EffectOutcome(
                    state=checkpoint[0],
                    result=dict(json.loads(existing["result_json"])),
                    execution_id=str(existing["execution_id"]),
                    execution_revision=int(existing["execution_revision"]),
                    deduplicated=True,
                )

            checkpoint = self._checkpoint_state(connection, task_id)
            if checkpoint is None:
                raise WorkflowNotFound(task_id)
            state, previous_hash = checkpoint
            if state.revision != expected_revision:
                raise RevisionConflict(task_id, expected_revision, state.revision)
            if state.status in TERMINAL_STATUSES:
                raise InvalidTransition(
                    f"terminal workflow {task_id} cannot execute a tool"
                )

            if sensitive:
                if approval_id is None:
                    raise ApprovalRequired(call.tool_name)
                approval = state.approval
                if (
                    approval is None
                    or approval.approval_id != approval_id
                    or approval.status is not ApprovalStatus.APPROVED
                    or approval.approved_revision != state.revision
                    or approval.tool_name != call.tool_name
                    or approval.arguments_hash != call.arguments_hash
                    or approval.idempotency_key != call.idempotency_key
                ):
                    raise ApprovalStale(
                        "approval is absent, stale, consumed, or bound to another payload"
                    )

            new_revision = expected_revision + 1
            result = dict(runner(connection, new_revision))
            result_json = canonical_json(result)
            execution_id = (
                "execution_"
                + stable_hash(
                    {
                        "task_id": task_id,
                        "idempotency_key": call.idempotency_key,
                        "tool_name": call.tool_name,
                        "arguments_hash": call.arguments_hash,
                    }
                )[:20]
            )
            execution = ToolExecution(
                execution_id=execution_id,
                tool_name=call.tool_name,
                arguments_hash=call.arguments_hash,
                idempotency_key=call.idempotency_key,
                result=result,
                event_revision=new_revision,
            )
            message = AgentMessage(
                message_id=(
                    "msg_"
                    + stable_hash(
                        {
                            "execution_id": execution_id,
                            "revision": new_revision,
                            "result": result,
                        }
                    )[:20]
                ),
                role=AgentRole.EXECUTOR,
                capability="allow_listed_local_tool_execution",
                kind="tool_result",
                payload={
                    "execution_id": execution_id,
                    "tool_name": call.tool_name,
                    "result": result,
                },
                read_only=False,
                logical_sequence=new_revision,
            )
            payload: JsonObject = {
                "execution": execution.to_dict(),
                "message": message.to_dict(),
                "approval_id": approval_id if sensitive else None,
            }
            new_state = reduce_event(
                state,
                "tool_executed",
                payload,
                new_revision,
            )
            connection.execute(
                """
                INSERT INTO tool_effects (
                    task_id, idempotency_key, tool_name, arguments_hash,
                    execution_id, execution_revision, result_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    task_id,
                    call.idempotency_key,
                    call.tool_name,
                    call.arguments_hash,
                    execution_id,
                    new_revision,
                    result_json,
                ),
            )
            self._write_event_and_checkpoint(
                connection,
                new_state,
                "tool_executed",
                payload,
                previous_hash,
                expected_revision,
            )
            connection.execute("COMMIT")
            return EffectOutcome(
                state=new_state,
                result=result,
                execution_id=execution_id,
                execution_revision=new_revision,
                deduplicated=False,
            )
        except BaseException:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def list_events(self, task_id: str) -> list[dict[str, Any]]:
        connection = self._connect()
        try:
            rows = connection.execute(
                """
                SELECT revision, event_type, payload_json, event_hash
                FROM workflow_events
                WHERE task_id = ?
                ORDER BY revision
                """,
                (task_id,),
            ).fetchall()
            return [
                {
                    "revision": int(row["revision"]),
                    "event_type": str(row["event_type"]),
                    "payload": json.loads(row["payload_json"]),
                    "event_hash": str(row["event_hash"]),
                }
                for row in rows
            ]
        finally:
            connection.close()

    def count_effects(self, task_id: str) -> int:
        return self._count("tool_effects", task_id)

    def count_demo_records(self, task_id: str) -> int:
        return self._count("demo_records", task_id)

    def _count(self, table_name: str, task_id: str) -> int:
        if table_name not in {"tool_effects", "demo_records"}:
            raise ValueError("unsupported table")
        connection = self._connect()
        try:
            row = connection.execute(
                f"SELECT COUNT(*) AS item_count FROM {table_name} WHERE task_id = ?",
                (task_id,),
            ).fetchone()
            return int(row["item_count"])
        finally:
            connection.close()

