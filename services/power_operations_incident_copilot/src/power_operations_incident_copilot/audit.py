from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from hashlib import sha256
import json
from threading import Lock
from typing import Any


@dataclass(frozen=True, slots=True)
class AuditEntry:
    sequence: int
    event_type: str
    payload: dict[str, Any]
    recorded_at: str
    previous_hash: str
    entry_hash: str


class AuditChain:
    """In-memory append-only chain suitable for deterministic local replay tests."""

    def __init__(self) -> None:
        self._entries: list[AuditEntry] = []
        self._lock = Lock()

    @staticmethod
    def _hash_body(body: dict[str, Any]) -> str:
        encoded = json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return sha256(encoded.encode("utf-8")).hexdigest()

    def append(self, event_type: str, payload: dict[str, Any]) -> AuditEntry:
        with self._lock:
            previous_hash = self._entries[-1].entry_hash if self._entries else "GENESIS"
            body = {
                "sequence": len(self._entries) + 1,
                "event_type": event_type,
                "payload": payload,
                "recorded_at": datetime.now(timezone.utc).isoformat(),
                "previous_hash": previous_hash,
            }
            entry = AuditEntry(**body, entry_hash=self._hash_body(body))
            self._entries.append(entry)
            return entry

    def entries(self) -> tuple[AuditEntry, ...]:
        with self._lock:
            return tuple(self._entries)

    def verify(self) -> bool:
        previous_hash = "GENESIS"
        for entry in self.entries():
            body = asdict(entry)
            claimed_hash = body.pop("entry_hash")
            if body["previous_hash"] != previous_hash:
                return False
            if self._hash_body(body) != claimed_hash:
                return False
            previous_hash = claimed_hash
        return True

    def replay(self) -> tuple[dict[str, Any], ...]:
        if not self.verify():
            raise ValueError("audit chain integrity check failed")
        return tuple(asdict(entry) for entry in self.entries())

