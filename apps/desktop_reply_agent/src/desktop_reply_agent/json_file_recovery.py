from __future__ import annotations

from datetime import datetime, timezone
from hashlib import sha256
import os
from pathlib import Path
import shutil
from typing import Callable, TypeVar
from uuid import uuid4


LoadedValue = TypeVar("LoadedValue")

RECOVERABLE_JSON_FILE_ERRORS = (
    UnicodeError,
    ValueError,
    TypeError,
    AttributeError,
    KeyError,
)


def backup_path(path: Path) -> Path:
    return path.with_suffix(f"{path.suffix}.bak")


def preserve_corrupt_file(path: Path) -> Path:
    """Copy a corrupt primary file to an immutable, content-addressed diagnostic."""

    content = path.read_bytes()
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    digest = sha256(content).hexdigest()[:12]
    diagnostic = path.with_name(
        f"{path.name}.corrupt.{timestamp}.{digest}"
    )
    counter = 1
    while diagnostic.exists():
        diagnostic = path.with_name(
            f"{path.name}.corrupt.{timestamp}.{digest}.{counter}"
        )
        counter += 1
    shutil.copy2(path, diagnostic)
    if diagnostic.read_bytes() != content:
        raise RuntimeError("损坏配置诊断副本校验失败，已中止恢复")
    return diagnostic


def load_with_verified_backup_recovery(
    path: Path,
    loader: Callable[[Path], LoadedValue],
) -> LoadedValue:
    """Load a primary JSON file, atomically restoring a verified `.bak` on corruption."""

    try:
        return loader(path)
    except RECOVERABLE_JSON_FILE_ERRORS as primary_error:
        candidate_backup = backup_path(path)
        try:
            loader(candidate_backup)
        except (OSError, *RECOVERABLE_JSON_FILE_ERRORS) as backup_error:
            primary_error.add_note(
                "主配置损坏，且没有可安全恢复的备份："
                f"{type(backup_error).__name__}: {backup_error}"
            )
            raise primary_error

        preserve_corrupt_file(path)
        temporary_path = path.with_name(
            f".{path.name}.restore.{uuid4().hex}.tmp"
        )
        try:
            shutil.copy2(candidate_backup, temporary_path)
            with temporary_path.open("r+b") as handle:
                handle.flush()
                os.fsync(handle.fileno())
            loader(temporary_path)
            temporary_path.replace(path)
            return loader(path)
        finally:
            temporary_path.unlink(missing_ok=True)


def keep_verified_backup_or_preserve_corrupt_primary(
    path: Path,
    loader: Callable[[Path], LoadedValue],
) -> None:
    """Protect the last good backup before replacing an existing primary file."""

    try:
        loader(path)
    except RECOVERABLE_JSON_FILE_ERRORS:
        preserve_corrupt_file(path)
        return
    shutil.copy2(path, backup_path(path))
