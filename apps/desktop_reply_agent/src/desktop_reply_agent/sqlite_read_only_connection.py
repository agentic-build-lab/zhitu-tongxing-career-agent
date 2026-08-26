from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
import sqlite3
from typing import Any, Iterator


@dataclass(frozen=True, slots=True)
class SQLiteReadOnlySnapshot:
    used_immutable: bool
    main_size: int = 0
    main_mtime_ns: int = 0


def sqlite_database_header_uses_wal(database_path: Path) -> bool:
    """Inspect only SQLite header bytes; never ask SQLite to change journal state."""

    try:
        with Path(database_path).open("rb") as source:
            header = source.read(20)
    except OSError:
        return False
    return len(header) >= 20 and header[18:20] == b"\x02\x02"


def open_sqlite_read_only(
    database_path: Path,
    *,
    timeout: float = 5.0,
    foreign_keys: bool = False,
) -> tuple[sqlite3.Connection, SQLiteReadOnlySnapshot]:
    """Open a current SQLite view without creating or migrating source files.

    Live WAL state is opened normally so committed frames remain visible.  A
    clean WAL-mode main database with no WAL file is self-contained and may be
    opened immutable to prevent SQLite from creating empty sidecars.  A WAL
    without its SHM fails closed.
    """

    path = Path(database_path)
    wal_path = path.with_name(f"{path.name}-wal")
    shm_path = path.with_name(f"{path.name}-shm")
    wal_exists = wal_path.is_file()
    if wal_exists and not shm_path.is_file():
        raise sqlite3.OperationalError(
            "read-only WAL shared memory is unavailable"
        )
    use_immutable = (
        not wal_exists and sqlite_database_header_uses_wal(path)
    )
    if use_immutable:
        try:
            main_stat = path.stat()
        except OSError as exc:
            raise sqlite3.OperationalError(
                "read-only database metadata is unavailable"
            ) from exc
        snapshot = SQLiteReadOnlySnapshot(
            used_immutable=True,
            main_size=int(main_stat.st_size),
            main_mtime_ns=int(main_stat.st_mtime_ns),
        )
    else:
        snapshot = SQLiteReadOnlySnapshot(used_immutable=False)
    query = "mode=ro&immutable=1" if use_immutable else "mode=ro"
    connection = sqlite3.connect(
        f"{path.resolve().as_uri()}?{query}",
        uri=True,
        timeout=timeout,
    )
    if use_immutable and wal_path.is_file():
        connection.close()
        if not shm_path.is_file():
            raise sqlite3.OperationalError(
                "read-only WAL shared memory is unavailable"
            )
        connection = sqlite3.connect(
            f"{path.resolve().as_uri()}?mode=ro",
            uri=True,
            timeout=timeout,
        )
        snapshot = SQLiteReadOnlySnapshot(used_immutable=False)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA query_only = ON")
    if foreign_keys:
        connection.execute("PRAGMA foreign_keys = ON")
    connection.execute(
        f"PRAGMA busy_timeout = {max(0, int(timeout * 1000))}"
    )
    return connection, snapshot


def verify_sqlite_read_only_snapshot(
    database_path: Path,
    *,
    snapshot: SQLiteReadOnlySnapshot,
) -> None:
    """Reject an immutable result if main or WAL changed during the query."""

    if not snapshot.used_immutable:
        return
    path = Path(database_path)
    try:
        main_stat = path.stat()
    except OSError as exc:
        raise sqlite3.OperationalError(
            "database changed during immutable read"
        ) from exc
    if (
        path.with_name(f"{path.name}-wal").is_file()
        or int(main_stat.st_size) != snapshot.main_size
        or int(main_stat.st_mtime_ns) != snapshot.main_mtime_ns
    ):
        raise sqlite3.OperationalError(
            "database changed during immutable read"
        )


@contextmanager
def sqlite_read_only_connection(
    database_path: Path,
    *,
    timeout: float = 5.0,
    foreign_keys: bool = False,
) -> Iterator[sqlite3.Connection]:
    """Yield one verified read transaction and always close its connection."""

    connection, snapshot = open_sqlite_read_only(
        database_path,
        timeout=timeout,
        foreign_keys=foreign_keys,
    )
    try:
        yield connection
        verify_sqlite_read_only_snapshot(
            database_path,
            snapshot=snapshot,
        )
    finally:
        connection.close()


class VerifiedSQLiteReadOnlyConnection:
    """Connection proxy for repositories that own their `with _connect()` call."""

    def __init__(
        self,
        database_path: Path,
        *,
        timeout: float = 5.0,
        foreign_keys: bool = False,
    ) -> None:
        self.database_path = Path(database_path)
        self.connection, self.snapshot = open_sqlite_read_only(
            self.database_path,
            timeout=timeout,
            foreign_keys=foreign_keys,
        )

    def __enter__(self) -> sqlite3.Connection:
        return self.connection

    def __exit__(
        self,
        exception_type: type[BaseException] | None,
        exception: BaseException | None,
        traceback: object,
    ) -> None:
        try:
            if exception_type is None:
                verify_sqlite_read_only_snapshot(
                    self.database_path,
                    snapshot=self.snapshot,
                )
        finally:
            self.connection.close()

    def __getattr__(self, name: str) -> Any:
        return getattr(self.connection, name)
