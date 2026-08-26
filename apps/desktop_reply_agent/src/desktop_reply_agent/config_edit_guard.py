from __future__ import annotations

from collections.abc import Callable, Mapping
from copy import deepcopy
from dataclasses import dataclass, field
from enum import Enum


class UnsavedChangesDecision(str, Enum):
    SAVE = "save"
    DISCARD = "discard"
    CANCEL = "cancel"


@dataclass
class ConfigEditGuard:
    """Track a configuration form without depending on a UI toolkit."""

    _baseline: dict[str, object] | None = field(default=None, init=False, repr=False)
    _forced_dirty: bool = field(default=False, init=False, repr=False)

    def mark_saved(self, values: Mapping[str, object]) -> None:
        self._baseline = deepcopy(dict(values))
        self._forced_dirty = False

    def mark_dirty(self) -> None:
        self._forced_dirty = True

    def is_dirty(self, values: Mapping[str, object]) -> bool:
        if self._forced_dirty:
            return True
        if self._baseline is None:
            return False
        return dict(values) != self._baseline

    def allow_transition(
        self,
        values: Mapping[str, object],
        decision: UnsavedChangesDecision,
        save_changes: Callable[[], bool],
    ) -> bool:
        if not self.is_dirty(values):
            return True
        if decision is UnsavedChangesDecision.CANCEL:
            return False
        if decision is UnsavedChangesDecision.DISCARD:
            return True
        return save_changes()
