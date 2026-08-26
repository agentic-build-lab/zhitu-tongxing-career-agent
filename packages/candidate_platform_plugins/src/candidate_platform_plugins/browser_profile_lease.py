from __future__ import annotations

from contextlib import contextmanager
import os
from pathlib import Path
from typing import BinaryIO, Iterator


PROFILE_LEASE_FILE_NAME = ".career_agent_profile.lock"


class BrowserProfileInUse(RuntimeError):
    """Raised when another process already owns a persistent browser profile."""


def _ensure_lock_byte(handle: BinaryIO) -> None:
    handle.seek(0, os.SEEK_END)
    if handle.tell() == 0:
        handle.write(b"\0")
        handle.flush()
    handle.seek(0)


def _lock(handle: BinaryIO) -> None:
    _ensure_lock_byte(handle)
    if os.name == "nt":
        import msvcrt

        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        return

    import fcntl

    fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)


def _unlock(handle: BinaryIO) -> None:
    handle.seek(0)
    if os.name == "nt":
        import msvcrt

        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        return

    import fcntl

    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


@contextmanager
def reserve_browser_profile(
    profile_directory: Path,
    *,
    owner: str,
) -> Iterator[Path]:
    """Hold a non-blocking OS lock for one persistent browser profile."""

    normalized_owner = " ".join(owner.split())
    if not normalized_owner:
        raise ValueError("浏览器配置租约所有者不能为空")
    directory = profile_directory.resolve()
    directory.mkdir(parents=True, exist_ok=True)
    lease_path = directory / PROFILE_LEASE_FILE_NAME
    handle = lease_path.open("a+b")
    try:
        try:
            _lock(handle)
        except OSError as exc:
            raise BrowserProfileInUse(
                f"浏览器配置目录正在被其他登录、采集或执行进程使用：{directory}"
            ) from exc
        try:
            yield lease_path
        finally:
            _unlock(handle)
    finally:
        handle.close()
