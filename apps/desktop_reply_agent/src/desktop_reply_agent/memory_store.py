from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
from typing import Iterable, Iterator

from .memory_models import (
    ConversationIdentity,
    ConversationSummary,
    EpisodicMemory,
    MemoryFact,
    MemoryFactStatus,
    ReplyFeedback,
    ReplyFeedbackAction,
    StyleExample,
    StyleExampleOrigin,
)


_IDENTITY_COLUMNS = (
    "channel_type",
    "channel_account_id",
    "conversation_id",
    "participant_id",
)
_IDENTITY_WHERE = " AND ".join(f"{column} = ?" for column in _IDENTITY_COLUMNS)
_FTS_MIN_TERM_LENGTH = 3
_FTS_MAX_QUERY_TRIGRAMS = 256
_FTS_TRIGGER_NAMES = (
    "memory_facts_fts_after_insert",
    "memory_facts_fts_after_update",
    "memory_facts_fts_after_delete",
    "episodic_memories_fts_after_insert",
    "episodic_memories_fts_after_update",
    "episodic_memories_fts_after_delete",
    "style_examples_fts_after_insert",
    "style_examples_fts_after_update",
    "style_examples_fts_after_delete",
)
_FTS_TABLE_STATEMENTS = (
    """
    CREATE VIRTUAL TABLE IF NOT EXISTS memory_facts_fts USING fts5(
        subject_id,
        fact_key,
        fact_value,
        source_message_id,
        tokenize='trigram'
    )
    """,
    """
    CREATE VIRTUAL TABLE IF NOT EXISTS episodic_memories_fts USING fts5(
        title,
        content,
        tags_json,
        source_message_ids_json,
        tokenize='trigram'
    )
    """,
    """
    CREATE VIRTUAL TABLE IF NOT EXISTS style_examples_fts USING fts5(
        incoming_context,
        reply_text,
        intent,
        tokenize='trigram'
    )
    """,
)
_FTS_TRIGGER_STATEMENTS = (
    """
    CREATE TRIGGER IF NOT EXISTS memory_facts_fts_after_insert
    AFTER INSERT ON memory_facts BEGIN
        INSERT INTO memory_facts_fts(
            rowid, subject_id, fact_key, fact_value, source_message_id
        ) VALUES (
            new.rowid, new.subject_id, new.fact_key, new.fact_value,
            new.source_message_id
        );
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS memory_facts_fts_after_update
    AFTER UPDATE ON memory_facts BEGIN
        DELETE FROM memory_facts_fts WHERE rowid = old.rowid;
        INSERT INTO memory_facts_fts(
            rowid, subject_id, fact_key, fact_value, source_message_id
        ) VALUES (
            new.rowid, new.subject_id, new.fact_key, new.fact_value,
            new.source_message_id
        );
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS memory_facts_fts_after_delete
    AFTER DELETE ON memory_facts BEGIN
        DELETE FROM memory_facts_fts WHERE rowid = old.rowid;
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS episodic_memories_fts_after_insert
    AFTER INSERT ON episodic_memories BEGIN
        INSERT INTO episodic_memories_fts(
            rowid, title, content, tags_json, source_message_ids_json
        ) VALUES (
            new.rowid, new.title, new.content, new.tags_json,
            new.source_message_ids_json
        );
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS episodic_memories_fts_after_update
    AFTER UPDATE ON episodic_memories BEGIN
        DELETE FROM episodic_memories_fts WHERE rowid = old.rowid;
        INSERT INTO episodic_memories_fts(
            rowid, title, content, tags_json, source_message_ids_json
        ) VALUES (
            new.rowid, new.title, new.content, new.tags_json,
            new.source_message_ids_json
        );
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS episodic_memories_fts_after_delete
    AFTER DELETE ON episodic_memories BEGIN
        DELETE FROM episodic_memories_fts WHERE rowid = old.rowid;
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS style_examples_fts_after_insert
    AFTER INSERT ON style_examples BEGIN
        INSERT INTO style_examples_fts(
            rowid, incoming_context, reply_text, intent
        ) VALUES (
            new.rowid, new.incoming_context, new.reply_text, new.intent
        );
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS style_examples_fts_after_update
    AFTER UPDATE ON style_examples BEGIN
        DELETE FROM style_examples_fts WHERE rowid = old.rowid;
        INSERT INTO style_examples_fts(
            rowid, incoming_context, reply_text, intent
        ) VALUES (
            new.rowid, new.incoming_context, new.reply_text, new.intent
        );
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS style_examples_fts_after_delete
    AFTER DELETE ON style_examples BEGIN
        DELETE FROM style_examples_fts WHERE rowid = old.rowid;
    END
    """,
)
_FTS_BACKFILL_STATEMENTS = (
    "DELETE FROM memory_facts_fts",
    """
    INSERT INTO memory_facts_fts(
        rowid, subject_id, fact_key, fact_value, source_message_id
    )
    SELECT source.rowid, source.subject_id, source.fact_key,
           source.fact_value, source.source_message_id
    FROM memory_facts AS source
    """,
    "DELETE FROM episodic_memories_fts",
    """
    INSERT INTO episodic_memories_fts(
        rowid, title, content, tags_json, source_message_ids_json
    )
    SELECT source.rowid, source.title, source.content, source.tags_json,
           source.source_message_ids_json
    FROM episodic_memories AS source
    """,
    "DELETE FROM style_examples_fts",
    """
    INSERT INTO style_examples_fts(
        rowid, incoming_context, reply_text, intent
    )
    SELECT source.rowid, source.incoming_context, source.reply_text,
           source.intent
    FROM style_examples AS source
    """,
)


class MemoryStore:
    """SQLite persistence for isolated, inspectable long-term memory.

    Connections are deliberately short-lived so polling, UI, and generation
    threads never share a sqlite3 connection object. WAL mode and a busy
    timeout provide predictable local concurrency without a server process.
    """

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        if str(path) == ":memory:":
            raise ValueError("MemoryStore requires a file-backed database")
        self._fts5_trigram_available = False
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    @property
    def fts5_trigram_available(self) -> bool:
        """Whether this SQLite runtime has a usable FTS5 trigram index."""

        return self._fts5_trigram_available

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=5.0)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 5000")
        return connection

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        connection = self._connect()
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def _initialize(self) -> None:
        with self._connection() as connection:
            connection.execute("PRAGMA journal_mode = WAL")
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS memory_facts (
                    channel_type TEXT NOT NULL,
                    channel_account_id TEXT NOT NULL,
                    conversation_id TEXT NOT NULL,
                    participant_id TEXT NOT NULL,
                    fact_id TEXT NOT NULL,
                    subject_id TEXT NOT NULL,
                    fact_key TEXT NOT NULL,
                    fact_value TEXT NOT NULL,
                    scenario_id TEXT NOT NULL DEFAULT '',
                    confidence REAL NOT NULL CHECK (confidence BETWEEN 0 AND 1),
                    status TEXT NOT NULL CHECK (
                        status IN ('user_confirmed', 'inferred', 'conflicted', 'expired')
                    ),
                    source_message_id TEXT NOT NULL DEFAULT '',
                    valid_from TEXT NOT NULL DEFAULT '',
                    valid_until TEXT NOT NULL DEFAULT '',
                    sensitivity TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (
                        channel_type, channel_account_id, conversation_id,
                        participant_id, fact_id
                    )
                );

                CREATE INDEX IF NOT EXISTS idx_memory_facts_lookup
                ON memory_facts (
                    channel_type, channel_account_id, conversation_id,
                    participant_id, scenario_id, status, subject_id, fact_key
                );

                CREATE INDEX IF NOT EXISTS idx_memory_facts_validity
                ON memory_facts (
                    channel_type, channel_account_id, conversation_id,
                    participant_id, valid_until, updated_at DESC
                );

                CREATE TABLE IF NOT EXISTS episodic_memories (
                    channel_type TEXT NOT NULL,
                    channel_account_id TEXT NOT NULL,
                    conversation_id TEXT NOT NULL,
                    participant_id TEXT NOT NULL,
                    episode_id TEXT NOT NULL,
                    title TEXT NOT NULL,
                    content TEXT NOT NULL,
                    scenario_id TEXT NOT NULL DEFAULT '',
                    occurred_at TEXT NOT NULL DEFAULT '',
                    source_message_ids_json TEXT NOT NULL DEFAULT '[]',
                    tags_json TEXT NOT NULL DEFAULT '[]',
                    importance REAL NOT NULL CHECK (importance BETWEEN 0 AND 1),
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (
                        channel_type, channel_account_id, conversation_id,
                        participant_id, episode_id
                    )
                );

                CREATE INDEX IF NOT EXISTS idx_episodic_memories_lookup
                ON episodic_memories (
                    channel_type, channel_account_id, conversation_id,
                    participant_id, scenario_id, occurred_at DESC, importance DESC
                );

                CREATE TABLE IF NOT EXISTS conversation_summaries (
                    channel_type TEXT NOT NULL,
                    channel_account_id TEXT NOT NULL,
                    conversation_id TEXT NOT NULL,
                    participant_id TEXT NOT NULL,
                    summary_id TEXT NOT NULL,
                    summary_text TEXT NOT NULL,
                    scenario_id TEXT NOT NULL DEFAULT '',
                    through_message_id TEXT NOT NULL DEFAULT '',
                    open_items_json TEXT NOT NULL DEFAULT '[]',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (
                        channel_type, channel_account_id, conversation_id,
                        participant_id, summary_id
                    )
                );

                CREATE INDEX IF NOT EXISTS idx_conversation_summaries_latest
                ON conversation_summaries (
                    channel_type, channel_account_id, conversation_id,
                    participant_id, scenario_id, updated_at DESC
                );

                CREATE TABLE IF NOT EXISTS style_examples (
                    channel_type TEXT NOT NULL,
                    channel_account_id TEXT NOT NULL,
                    conversation_id TEXT NOT NULL,
                    participant_id TEXT NOT NULL,
                    example_id TEXT NOT NULL,
                    persona_id TEXT NOT NULL,
                    incoming_context TEXT NOT NULL,
                    reply_text TEXT NOT NULL,
                    scenario_id TEXT NOT NULL DEFAULT '',
                    relationship_mode TEXT NOT NULL DEFAULT '',
                    intent TEXT NOT NULL DEFAULT '',
                    origin TEXT NOT NULL CHECK (
                        origin IN ('human', 'user_edited_ai', 'ai_generated', 'unknown')
                    ),
                    active INTEGER NOT NULL CHECK (active IN (0, 1)),
                    source_message_id TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (
                        channel_type, channel_account_id, conversation_id,
                        participant_id, example_id
                    )
                );

                CREATE INDEX IF NOT EXISTS idx_style_examples_lookup
                ON style_examples (
                    channel_type, channel_account_id, conversation_id,
                    participant_id, persona_id, scenario_id,
                    relationship_mode, active, origin
                );

                CREATE TABLE IF NOT EXISTS reply_feedback (
                    channel_type TEXT NOT NULL,
                    channel_account_id TEXT NOT NULL,
                    conversation_id TEXT NOT NULL,
                    participant_id TEXT NOT NULL,
                    feedback_id TEXT NOT NULL,
                    incoming_message_id TEXT NOT NULL,
                    proposed_reply TEXT NOT NULL,
                    final_reply TEXT NOT NULL DEFAULT '',
                    scenario_id TEXT NOT NULL DEFAULT '',
                    persona_id TEXT NOT NULL DEFAULT '',
                    relationship_mode TEXT NOT NULL DEFAULT '',
                    action TEXT NOT NULL CHECK (
                        action IN ('accepted', 'edited', 'rejected', 'regenerated', 'unknown')
                    ),
                    selected_candidate_index INTEGER NOT NULL DEFAULT -1,
                    notes TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    PRIMARY KEY (
                        channel_type, channel_account_id, conversation_id,
                        participant_id, feedback_id
                    )
                );

                CREATE INDEX IF NOT EXISTS idx_reply_feedback_recent
                ON reply_feedback (
                    channel_type, channel_account_id, conversation_id,
                    participant_id, scenario_id, created_at DESC
                );
                """
            )
            self._initialize_search_indexes(connection)

    def _initialize_search_indexes(self, connection: sqlite3.Connection) -> None:
        """Create and safely rebuild optional FTS5 trigram indexes.

        The canonical tables remain the source of truth.  FTS setup is kept in
        a savepoint so an SQLite build without FTS5/trigram support can still
        open and use the store through the existing LIKE search path.  A full
        local rebuild also repairs stale rows after fallback-mode writes or a
        rowid-changing database maintenance operation.
        """

        try:
            connection.execute("SAVEPOINT memory_search_index_setup")
            for statement in _FTS_TABLE_STATEMENTS:
                connection.execute(statement)
            for statement in _FTS_TRIGGER_STATEMENTS:
                connection.execute(statement)
            for statement in _FTS_BACKFILL_STATEMENTS:
                connection.execute(statement)
            # Creating a virtual table may succeed even when an existing table
            # has an incompatible tokenizer.  A parsed MATCH is the final
            # capability check used by retrieval.
            connection.execute(
                """
                SELECT rowid FROM memory_facts_fts
                WHERE memory_facts_fts MATCH ?
                LIMIT 0
                """,
                ('"fts"',),
            )
            connection.execute("RELEASE SAVEPOINT memory_search_index_setup")
        except sqlite3.DatabaseError:
            self._rollback_search_index_setup(connection)
            self._disable_search_triggers(connection)
            self._fts5_trigram_available = False
            return
        self._fts5_trigram_available = True

    @staticmethod
    def _rollback_search_index_setup(connection: sqlite3.Connection) -> None:
        try:
            connection.execute("ROLLBACK TO SAVEPOINT memory_search_index_setup")
            connection.execute("RELEASE SAVEPOINT memory_search_index_setup")
        except sqlite3.DatabaseError:
            # Best effort only: fallback retrieval never depends on FTS state.
            pass

    @staticmethod
    def _disable_search_triggers(connection: sqlite3.Connection) -> None:
        """Prevent an unusable optional index from blocking canonical writes."""

        for trigger_name in _FTS_TRIGGER_NAMES:
            try:
                connection.execute(f"DROP TRIGGER IF EXISTS {trigger_name}")
            except sqlite3.DatabaseError:
                pass

    def _execute_search_query(
        self,
        connection: sqlite3.Connection,
        *,
        table_name: str,
        selected_columns: str,
        base_clauses: list[str],
        base_parameters: list[object],
        query: str,
        keyword_columns: tuple[str, ...],
        fts_table_name: str,
        order_by: str,
        fts_order_by: str,
        limit: int,
    ) -> list[sqlite3.Row]:
        """Execute an indexed query, retrying once with canonical LIKE search."""

        clauses = list(base_clauses)
        fts_terms, like_terms = _partition_search_terms(
            query, fts_enabled=self._fts5_trigram_available
        )
        used_fts = bool(fts_terms)
        if used_fts:
            from_clause = f"""
                {table_name}
                JOIN (
                    SELECT rowid AS memory_search_rowid,
                           bm25({fts_table_name}) AS memory_search_rank
                    FROM {fts_table_name}
                    WHERE {fts_table_name} MATCH ?
                ) AS memory_search_matches
                ON memory_search_matches.memory_search_rowid = {table_name}.rowid
            """
            # The MATCH placeholder is in FROM, before canonical WHERE values.
            parameters = [
                _fts_match_expression(fts_terms),
                *base_parameters,
            ]
            _append_keyword_terms(
                clauses, parameters, like_terms, keyword_columns
            )
            selected_order = fts_order_by
        else:
            from_clause = table_name
            parameters = list(base_parameters)
            _append_keyword_filter(
                clauses, parameters, query, keyword_columns
            )
            selected_order = order_by
        parameters.append(limit)
        statement = _build_retrieval_statement(
            from_clause=from_clause,
            selected_columns=selected_columns,
            clauses=clauses,
            order_by=selected_order,
        )
        try:
            return connection.execute(statement, parameters).fetchall()
        except sqlite3.DatabaseError:
            if not used_fts:
                raise

        # An index can become unavailable after startup (for example after a
        # database is moved between SQLite builds).  Disable it for this store
        # instance and preserve retrieval through the canonical tables.
        self._fts5_trigram_available = False
        self._disable_search_triggers(connection)
        fallback_clauses = list(base_clauses)
        fallback_parameters = list(base_parameters)
        _append_keyword_filter(
            fallback_clauses,
            fallback_parameters,
            query,
            keyword_columns,
        )
        fallback_parameters.append(limit)
        fallback_statement = _build_retrieval_statement(
            from_clause=table_name,
            selected_columns=selected_columns,
            clauses=fallback_clauses,
            order_by=order_by,
        )
        return connection.execute(
            fallback_statement, fallback_parameters
        ).fetchall()

    def upsert_fact(
        self, identity: ConversationIdentity, fact: MemoryFact
    ) -> None:
        valid_from = _normalize_optional_timestamp(fact.valid_from)
        valid_until = _normalize_optional_timestamp(fact.valid_until)
        created_at = _normalize_timestamp(fact.created_at)
        updated_at = _normalize_timestamp(fact.updated_at)
        with self._connection() as connection:
            connection.execute(
                """
                INSERT INTO memory_facts (
                    channel_type, channel_account_id, conversation_id,
                    participant_id, fact_id, subject_id, fact_key, fact_value,
                    scenario_id, confidence, status, source_message_id,
                    valid_from, valid_until, sensitivity, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (
                    channel_type, channel_account_id, conversation_id,
                    participant_id, fact_id
                ) DO UPDATE SET
                    subject_id = excluded.subject_id,
                    fact_key = excluded.fact_key,
                    fact_value = excluded.fact_value,
                    scenario_id = excluded.scenario_id,
                    confidence = excluded.confidence,
                    status = excluded.status,
                    source_message_id = excluded.source_message_id,
                    valid_from = excluded.valid_from,
                    valid_until = excluded.valid_until,
                    sensitivity = excluded.sensitivity,
                    updated_at = excluded.updated_at
                """,
                (
                    *identity.as_tuple(),
                    fact.fact_id,
                    fact.subject_id,
                    fact.fact_key,
                    fact.fact_value,
                    fact.scenario_id,
                    fact.confidence,
                    fact.status.value,
                    fact.source_message_id,
                    valid_from,
                    valid_until,
                    fact.sensitivity,
                    created_at,
                    updated_at,
                ),
            )

    def get_fact(
        self,
        identity: ConversationIdentity,
        fact_id: str,
    ) -> MemoryFact | None:
        normalized_id = fact_id.strip()
        if not normalized_id:
            raise ValueError("fact_id cannot be empty")
        with self._connection() as connection:
            row = connection.execute(
                f"""
                SELECT fact_id, subject_id, fact_key, fact_value, scenario_id,
                       confidence, status, source_message_id, valid_from,
                       valid_until, sensitivity, created_at, updated_at
                FROM memory_facts
                WHERE {_IDENTITY_WHERE} AND fact_id = ?
                """,
                (*identity.as_tuple(), normalized_id),
            ).fetchone()
        return _fact_from_row(row) if row is not None else None

    def list_all_facts(
        self,
        identity: ConversationIdentity,
        *,
        scenario_id: str | None = None,
        subject_id: str | None = None,
        limit: int = 1000,
    ) -> list[MemoryFact]:
        """Return active and inactive facts for inspection and correction UIs."""

        _require_limit(limit)
        clauses = [_IDENTITY_WHERE]
        parameters: list[object] = [*identity.as_tuple()]
        _append_scope_filter(clauses, parameters, "scenario_id", scenario_id)
        _append_exact_filter(clauses, parameters, "subject_id", subject_id)
        parameters.append(limit)
        with self._connection() as connection:
            rows = connection.execute(
                f"""
                SELECT fact_id, subject_id, fact_key, fact_value, scenario_id,
                       confidence, status, source_message_id, valid_from,
                       valid_until, sensitivity, created_at, updated_at
                FROM memory_facts
                WHERE {' AND '.join(clauses)}
                ORDER BY updated_at DESC, fact_key ASC, fact_id ASC
                LIMIT ?
                """,
                parameters,
            ).fetchall()
        return [_fact_from_row(row) for row in rows]

    def delete_fact(
        self,
        identity: ConversationIdentity,
        fact_id: str,
    ) -> bool:
        normalized_id = fact_id.strip()
        if not normalized_id:
            raise ValueError("fact_id cannot be empty")
        with self._connection() as connection:
            cursor = connection.execute(
                f"DELETE FROM memory_facts WHERE {_IDENTITY_WHERE} AND fact_id = ?",
                (*identity.as_tuple(), normalized_id),
            )
        return cursor.rowcount > 0

    def list_facts(
        self,
        identity: ConversationIdentity,
        *,
        scenario_id: str | None = None,
        subject_id: str | None = None,
        limit: int = 100,
        as_of: datetime | str | None = None,
    ) -> list[MemoryFact]:
        return self.retrieve_facts(
            identity,
            "",
            scenario_id=scenario_id,
            subject_id=subject_id,
            limit=limit,
            as_of=as_of,
        )

    def retrieve_facts(
        self,
        identity: ConversationIdentity,
        query: str = "",
        *,
        scenario_id: str | None = None,
        subject_id: str | None = None,
        limit: int = 20,
        as_of: datetime | str | None = None,
    ) -> list[MemoryFact]:
        _require_limit(limit)
        effective_at = _normalize_as_of(as_of)
        clauses = [
            _IDENTITY_WHERE,
            "status IN ('user_confirmed', 'inferred')",
            "(valid_from = '' OR valid_from <= ?)",
            "(valid_until = '' OR valid_until > ?)",
        ]
        parameters: list[object] = [*identity.as_tuple(), effective_at, effective_at]
        _append_scope_filter(clauses, parameters, "scenario_id", scenario_id)
        _append_exact_filter(clauses, parameters, "subject_id", subject_id)
        with self._connection() as connection:
            rows = self._execute_search_query(
                connection,
                table_name="memory_facts",
                selected_columns="""
                    fact_id, subject_id, fact_key, fact_value, scenario_id,
                    confidence, status, source_message_id, valid_from,
                    valid_until, sensitivity, created_at, updated_at
                """,
                base_clauses=clauses,
                base_parameters=parameters,
                query=query,
                keyword_columns=(
                    "subject_id",
                    "fact_key",
                    "fact_value",
                    "source_message_id",
                ),
                fts_table_name="memory_facts_fts",
                order_by="""
                    CASE status WHEN 'user_confirmed' THEN 0 ELSE 1 END,
                    confidence DESC,
                    updated_at DESC,
                    fact_id ASC
                """,
                fts_order_by="""
                    CASE status WHEN 'user_confirmed' THEN 0 ELSE 1 END,
                    memory_search_matches.memory_search_rank ASC,
                    confidence DESC,
                    updated_at DESC,
                    fact_id ASC
                """,
                limit=limit,
            )
        return [_fact_from_row(row) for row in rows]

    def upsert_episode(
        self, identity: ConversationIdentity, episode: EpisodicMemory
    ) -> None:
        occurred_at = _normalize_optional_timestamp(episode.occurred_at)
        created_at = _normalize_timestamp(episode.created_at)
        updated_at = _normalize_timestamp(episode.updated_at)
        with self._connection() as connection:
            connection.execute(
                """
                INSERT INTO episodic_memories (
                    channel_type, channel_account_id, conversation_id,
                    participant_id, episode_id, title, content, scenario_id,
                    occurred_at, source_message_ids_json, tags_json, importance,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (
                    channel_type, channel_account_id, conversation_id,
                    participant_id, episode_id
                ) DO UPDATE SET
                    title = excluded.title,
                    content = excluded.content,
                    scenario_id = excluded.scenario_id,
                    occurred_at = excluded.occurred_at,
                    source_message_ids_json = excluded.source_message_ids_json,
                    tags_json = excluded.tags_json,
                    importance = excluded.importance,
                    updated_at = excluded.updated_at
                """,
                (
                    *identity.as_tuple(),
                    episode.episode_id,
                    episode.title,
                    episode.content,
                    episode.scenario_id,
                    occurred_at,
                    _json_array(episode.source_message_ids),
                    _json_array(episode.tags),
                    episode.importance,
                    created_at,
                    updated_at,
                ),
            )

    def list_episodes(
        self,
        identity: ConversationIdentity,
        *,
        scenario_id: str | None = None,
        limit: int = 100,
    ) -> list[EpisodicMemory]:
        return self.retrieve_episodes(
            identity, "", scenario_id=scenario_id, limit=limit
        )

    def retrieve_episodes(
        self,
        identity: ConversationIdentity,
        query: str = "",
        *,
        scenario_id: str | None = None,
        limit: int = 10,
    ) -> list[EpisodicMemory]:
        _require_limit(limit)
        clauses = [_IDENTITY_WHERE]
        parameters: list[object] = [*identity.as_tuple()]
        _append_scope_filter(clauses, parameters, "scenario_id", scenario_id)
        with self._connection() as connection:
            rows = self._execute_search_query(
                connection,
                table_name="episodic_memories",
                selected_columns="""
                    episode_id, title, content, scenario_id, occurred_at,
                    source_message_ids_json, tags_json, importance,
                    created_at, updated_at
                """,
                base_clauses=clauses,
                base_parameters=parameters,
                query=query,
                keyword_columns=(
                    "title",
                    "content",
                    "tags_json",
                    "source_message_ids_json",
                ),
                fts_table_name="episodic_memories_fts",
                order_by="""
                    importance DESC,
                    COALESCE(NULLIF(occurred_at, ''), updated_at) DESC,
                    episode_id ASC
                """,
                fts_order_by="""
                    memory_search_matches.memory_search_rank ASC,
                    importance DESC,
                    COALESCE(NULLIF(occurred_at, ''), updated_at) DESC,
                    episode_id ASC
                """,
                limit=limit,
            )
        return [_episode_from_row(row) for row in rows]

    def upsert_summary(
        self, identity: ConversationIdentity, summary: ConversationSummary
    ) -> None:
        created_at = _normalize_timestamp(summary.created_at)
        updated_at = _normalize_timestamp(summary.updated_at)
        with self._connection() as connection:
            connection.execute(
                """
                INSERT INTO conversation_summaries (
                    channel_type, channel_account_id, conversation_id,
                    participant_id, summary_id, summary_text, scenario_id,
                    through_message_id, open_items_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (
                    channel_type, channel_account_id, conversation_id,
                    participant_id, summary_id
                ) DO UPDATE SET
                    summary_text = excluded.summary_text,
                    scenario_id = excluded.scenario_id,
                    through_message_id = excluded.through_message_id,
                    open_items_json = excluded.open_items_json,
                    updated_at = excluded.updated_at
                """,
                (
                    *identity.as_tuple(),
                    summary.summary_id,
                    summary.summary_text,
                    summary.scenario_id,
                    summary.through_message_id,
                    _json_array(summary.open_items),
                    created_at,
                    updated_at,
                ),
            )

    def list_summaries(
        self,
        identity: ConversationIdentity,
        *,
        scenario_id: str | None = None,
        limit: int = 100,
    ) -> list[ConversationSummary]:
        return self.retrieve_summaries(
            identity, "", scenario_id=scenario_id, limit=limit
        )

    def retrieve_summaries(
        self,
        identity: ConversationIdentity,
        query: str = "",
        *,
        scenario_id: str | None = None,
        limit: int = 10,
    ) -> list[ConversationSummary]:
        _require_limit(limit)
        clauses = [_IDENTITY_WHERE]
        parameters: list[object] = [*identity.as_tuple()]
        _append_scope_filter(clauses, parameters, "scenario_id", scenario_id)
        _append_keyword_filter(
            clauses,
            parameters,
            query,
            ("summary_text", "open_items_json", "through_message_id"),
        )
        parameters.append(limit)
        with self._connection() as connection:
            rows = connection.execute(
                f"""
                SELECT summary_id, summary_text, scenario_id,
                       through_message_id, open_items_json, created_at, updated_at
                FROM conversation_summaries
                WHERE {' AND '.join(clauses)}
                ORDER BY updated_at DESC, summary_id ASC
                LIMIT ?
                """,
                parameters,
            ).fetchall()
        return [_summary_from_row(row) for row in rows]

    def latest_summary(
        self,
        identity: ConversationIdentity,
        *,
        scenario_id: str | None = None,
    ) -> ConversationSummary | None:
        summaries = self.retrieve_summaries(
            identity, "", scenario_id=scenario_id, limit=1
        )
        return summaries[0] if summaries else None

    def upsert_style_example(
        self, identity: ConversationIdentity, example: StyleExample
    ) -> None:
        created_at = _normalize_timestamp(example.created_at)
        updated_at = _normalize_timestamp(example.updated_at)
        with self._connection() as connection:
            connection.execute(
                """
                INSERT INTO style_examples (
                    channel_type, channel_account_id, conversation_id,
                    participant_id, example_id, persona_id, incoming_context,
                    reply_text, scenario_id, relationship_mode, intent, origin,
                    active, source_message_id, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (
                    channel_type, channel_account_id, conversation_id,
                    participant_id, example_id
                ) DO UPDATE SET
                    persona_id = excluded.persona_id,
                    incoming_context = excluded.incoming_context,
                    reply_text = excluded.reply_text,
                    scenario_id = excluded.scenario_id,
                    relationship_mode = excluded.relationship_mode,
                    intent = excluded.intent,
                    origin = excluded.origin,
                    active = excluded.active,
                    source_message_id = excluded.source_message_id,
                    updated_at = excluded.updated_at
                """,
                (
                    *identity.as_tuple(),
                    example.example_id,
                    example.persona_id,
                    example.incoming_context,
                    example.reply_text,
                    example.scenario_id,
                    example.relationship_mode,
                    example.intent,
                    example.origin.value,
                    int(example.active),
                    example.source_message_id,
                    created_at,
                    updated_at,
                ),
            )

    def list_style_examples(
        self,
        identity: ConversationIdentity,
        *,
        persona_id: str | None = None,
        scenario_id: str | None = None,
        relationship_mode: str | None = None,
        origins: Iterable[StyleExampleOrigin | str] | None = None,
        limit: int = 100,
        active_only: bool = True,
    ) -> list[StyleExample]:
        return self.retrieve_style_examples(
            identity,
            "",
            persona_id=persona_id,
            scenario_id=scenario_id,
            relationship_mode=relationship_mode,
            origins=origins,
            limit=limit,
            active_only=active_only,
        )

    def retrieve_style_examples(
        self,
        identity: ConversationIdentity,
        query: str = "",
        *,
        persona_id: str | None = None,
        scenario_id: str | None = None,
        relationship_mode: str | None = None,
        origins: Iterable[StyleExampleOrigin | str] | None = None,
        limit: int = 5,
        active_only: bool = True,
    ) -> list[StyleExample]:
        _require_limit(limit)
        clauses = [_IDENTITY_WHERE]
        parameters: list[object] = [*identity.as_tuple()]
        _append_exact_filter(clauses, parameters, "persona_id", persona_id)
        _append_scope_filter(clauses, parameters, "scenario_id", scenario_id)
        _append_scope_filter(
            clauses, parameters, "relationship_mode", relationship_mode
        )
        if active_only:
            clauses.append("active = 1")
        if origins is not None:
            origin_values = tuple(StyleExampleOrigin(origin).value for origin in origins)
            if not origin_values:
                return []
            placeholders = ", ".join("?" for _ in origin_values)
            clauses.append(f"origin IN ({placeholders})")
            parameters.extend(origin_values)
        with self._connection() as connection:
            rows = self._execute_search_query(
                connection,
                table_name="style_examples",
                selected_columns="""
                    example_id, persona_id, incoming_context, reply_text,
                    scenario_id, relationship_mode, intent, origin, active,
                    source_message_id, created_at, updated_at
                """,
                base_clauses=clauses,
                base_parameters=parameters,
                query=query,
                keyword_columns=("incoming_context", "reply_text", "intent"),
                fts_table_name="style_examples_fts",
                order_by="""
                    CASE origin
                        WHEN 'human' THEN 0
                        WHEN 'user_edited_ai' THEN 1
                        WHEN 'unknown' THEN 2
                        ELSE 3
                    END,
                    updated_at DESC,
                    example_id ASC
                """,
                fts_order_by="""
                    CASE origin
                        WHEN 'human' THEN 0
                        WHEN 'user_edited_ai' THEN 1
                        WHEN 'unknown' THEN 2
                        ELSE 3
                    END,
                    memory_search_matches.memory_search_rank ASC,
                    updated_at DESC,
                    example_id ASC
                """,
                limit=limit,
            )
        return [_style_example_from_row(row) for row in rows]

    def upsert_feedback(
        self, identity: ConversationIdentity, feedback: ReplyFeedback
    ) -> None:
        created_at = _normalize_timestamp(feedback.created_at)
        with self._connection() as connection:
            connection.execute(
                """
                INSERT INTO reply_feedback (
                    channel_type, channel_account_id, conversation_id,
                    participant_id, feedback_id, incoming_message_id,
                    proposed_reply, final_reply, scenario_id, persona_id,
                    relationship_mode, action, selected_candidate_index,
                    notes, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (
                    channel_type, channel_account_id, conversation_id,
                    participant_id, feedback_id
                ) DO UPDATE SET
                    incoming_message_id = excluded.incoming_message_id,
                    proposed_reply = excluded.proposed_reply,
                    final_reply = excluded.final_reply,
                    scenario_id = excluded.scenario_id,
                    persona_id = excluded.persona_id,
                    relationship_mode = excluded.relationship_mode,
                    action = excluded.action,
                    selected_candidate_index = excluded.selected_candidate_index,
                    notes = excluded.notes,
                    created_at = excluded.created_at
                """,
                (
                    *identity.as_tuple(),
                    feedback.feedback_id,
                    feedback.incoming_message_id,
                    feedback.proposed_reply,
                    feedback.final_reply,
                    feedback.scenario_id,
                    feedback.persona_id,
                    feedback.relationship_mode,
                    feedback.action.value,
                    feedback.selected_candidate_index,
                    feedback.notes,
                    created_at,
                ),
            )

    def record_feedback(
        self, identity: ConversationIdentity, feedback: ReplyFeedback
    ) -> None:
        self.upsert_feedback(identity, feedback)

    def list_feedback(
        self,
        identity: ConversationIdentity,
        *,
        scenario_id: str | None = None,
        persona_id: str | None = None,
        limit: int = 100,
    ) -> list[ReplyFeedback]:
        return self.retrieve_feedback(
            identity,
            "",
            scenario_id=scenario_id,
            persona_id=persona_id,
            limit=limit,
        )

    def retrieve_feedback(
        self,
        identity: ConversationIdentity,
        query: str = "",
        *,
        scenario_id: str | None = None,
        persona_id: str | None = None,
        limit: int = 20,
    ) -> list[ReplyFeedback]:
        _require_limit(limit)
        clauses = [_IDENTITY_WHERE]
        parameters: list[object] = [*identity.as_tuple()]
        _append_exact_filter(clauses, parameters, "scenario_id", scenario_id)
        _append_exact_filter(clauses, parameters, "persona_id", persona_id)
        _append_keyword_filter(
            clauses,
            parameters,
            query,
            ("proposed_reply", "final_reply", "notes", "incoming_message_id"),
        )
        parameters.append(limit)
        with self._connection() as connection:
            rows = connection.execute(
                f"""
                SELECT feedback_id, incoming_message_id, proposed_reply,
                       final_reply, scenario_id, persona_id, relationship_mode,
                       action, selected_candidate_index, notes, created_at
                FROM reply_feedback
                WHERE {' AND '.join(clauses)}
                ORDER BY created_at DESC, feedback_id ASC
                LIMIT ?
                """,
                parameters,
            ).fetchall()
        return [_feedback_from_row(row) for row in rows]


def _fact_from_row(row: sqlite3.Row) -> MemoryFact:
    return MemoryFact(
        fact_id=row["fact_id"],
        subject_id=row["subject_id"],
        fact_key=row["fact_key"],
        fact_value=row["fact_value"],
        scenario_id=row["scenario_id"],
        confidence=row["confidence"],
        status=MemoryFactStatus(row["status"]),
        source_message_id=row["source_message_id"],
        valid_from=row["valid_from"],
        valid_until=row["valid_until"],
        sensitivity=row["sensitivity"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def _episode_from_row(row: sqlite3.Row) -> EpisodicMemory:
    return EpisodicMemory(
        episode_id=row["episode_id"],
        title=row["title"],
        content=row["content"],
        scenario_id=row["scenario_id"],
        occurred_at=row["occurred_at"],
        source_message_ids=_json_tuple(row["source_message_ids_json"]),
        tags=_json_tuple(row["tags_json"]),
        importance=row["importance"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def _summary_from_row(row: sqlite3.Row) -> ConversationSummary:
    return ConversationSummary(
        summary_id=row["summary_id"],
        summary_text=row["summary_text"],
        scenario_id=row["scenario_id"],
        through_message_id=row["through_message_id"],
        open_items=_json_tuple(row["open_items_json"]),
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def _style_example_from_row(row: sqlite3.Row) -> StyleExample:
    return StyleExample(
        example_id=row["example_id"],
        persona_id=row["persona_id"],
        incoming_context=row["incoming_context"],
        reply_text=row["reply_text"],
        scenario_id=row["scenario_id"],
        relationship_mode=row["relationship_mode"],
        intent=row["intent"],
        origin=StyleExampleOrigin(row["origin"]),
        active=bool(row["active"]),
        source_message_id=row["source_message_id"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def _feedback_from_row(row: sqlite3.Row) -> ReplyFeedback:
    return ReplyFeedback(
        feedback_id=row["feedback_id"],
        incoming_message_id=row["incoming_message_id"],
        proposed_reply=row["proposed_reply"],
        final_reply=row["final_reply"],
        scenario_id=row["scenario_id"],
        persona_id=row["persona_id"],
        relationship_mode=row["relationship_mode"],
        action=ReplyFeedbackAction(row["action"]),
        selected_candidate_index=row["selected_candidate_index"],
        notes=row["notes"],
        created_at=row["created_at"],
    )


def _append_exact_filter(
    clauses: list[str],
    parameters: list[object],
    column: str,
    value: str | None,
) -> None:
    if value is None:
        return
    clauses.append(f"{column} = ?")
    parameters.append(value.strip())


def _append_scope_filter(
    clauses: list[str],
    parameters: list[object],
    column: str,
    value: str | None,
) -> None:
    """Match a requested scope plus records explicitly stored as global."""

    if value is None:
        return
    normalized = value.strip()
    if normalized:
        clauses.append(f"({column} = ? OR {column} = '')")
        parameters.append(normalized)
        return
    clauses.append(f"{column} = ''")


def _append_keyword_filter(
    clauses: list[str],
    parameters: list[object],
    query: str,
    columns: tuple[str, ...],
) -> None:
    _append_keyword_terms(clauses, parameters, query.split(), columns)


def _append_keyword_terms(
    clauses: list[str],
    parameters: list[object],
    terms: Iterable[str],
    columns: tuple[str, ...],
) -> None:
    for term in terms:
        escaped = term.casefold().replace("\\", "\\\\").replace("%", "\\%")
        escaped = escaped.replace("_", "\\_")
        alternatives = " OR ".join(
            f"LOWER({column}) LIKE ? ESCAPE '\\'" for column in columns
        )
        clauses.append(f"({alternatives})")
        parameters.extend(f"%{escaped}%" for _ in columns)


def _partition_search_terms(
    query: str,
    *,
    fts_enabled: bool,
) -> tuple[list[str], list[str]]:
    """Select trigram search, falling back to LIKE for an all-short query.

    FTS5's trigram tokenizer cannot match terms shorter than three Unicode
    characters.  If at least one searchable term exists, short conversational
    fillers do not become mandatory filters; if every term is short, all terms
    retain the original LIKE/AND behavior.
    """

    terms = query.split()
    if not fts_enabled:
        return [], terms
    fts_terms = [term for term in terms if len(term) >= _FTS_MIN_TERM_LENGTH]
    if fts_terms:
        return fts_terms, []
    return [], terms


def _fts_match_expression(terms: Iterable[str]) -> str:
    """Build a quoted OR query so a full message recalls embedded fragments."""

    trigrams: list[str] = []
    seen: set[str] = set()
    for term in terms:
        for offset in range(len(term) - _FTS_MIN_TERM_LENGTH + 1):
            trigram = term[offset : offset + _FTS_MIN_TERM_LENGTH]
            if trigram in seen:
                continue
            seen.add(trigram)
            trigrams.append(trigram)
            if len(trigrams) >= _FTS_MAX_QUERY_TRIGRAMS:
                break
        if len(trigrams) >= _FTS_MAX_QUERY_TRIGRAMS:
            break
    return " OR ".join(
        f'"{trigram.replace(chr(34), chr(34) * 2)}"' for trigram in trigrams
    )


def _build_retrieval_statement(
    *,
    from_clause: str,
    selected_columns: str,
    clauses: list[str],
    order_by: str,
) -> str:
    return f"""
        SELECT {selected_columns}
        FROM {from_clause}
        WHERE {' AND '.join(clauses)}
        ORDER BY {order_by}
        LIMIT ?
    """


def _normalize_timestamp(value: datetime | str) -> str:
    parsed = _parse_timestamp(value)
    return parsed.astimezone(timezone.utc).isoformat()


def _normalize_optional_timestamp(value: datetime | str | None) -> str:
    if value is None or (isinstance(value, str) and not value.strip()):
        return ""
    return _normalize_timestamp(value)


def _normalize_as_of(value: datetime | str | None) -> str:
    if value is None:
        return datetime.now(timezone.utc).isoformat()
    return _normalize_timestamp(value)


def _parse_timestamp(value: datetime | str) -> datetime:
    if isinstance(value, datetime):
        parsed = value
    else:
        try:
            parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except (TypeError, ValueError) as error:
            raise ValueError(f"invalid ISO timestamp: {value!r}") from error
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _json_array(values: Iterable[str]) -> str:
    return json.dumps(list(values), ensure_ascii=False, separators=(",", ":"))


def _json_tuple(value: str) -> tuple[str, ...]:
    decoded = json.loads(value)
    if not isinstance(decoded, list) or not all(
        isinstance(item, str) for item in decoded
    ):
        raise ValueError("stored JSON value must be an array of strings")
    return tuple(decoded)


def _require_limit(limit: int) -> None:
    if limit < 1:
        raise ValueError("limit must be at least one")
