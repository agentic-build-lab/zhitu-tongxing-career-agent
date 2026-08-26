from __future__ import annotations

from dataclasses import dataclass

from .models import (
    ChatMessage,
    MessageDirection,
    transcript_fingerprint,
)


@dataclass(frozen=True, slots=True)
class StableIncomingMessage:
    message: ChatMessage
    fingerprint: str
    stable_scans: int

    @property
    def incoming(self) -> ChatMessage:
        """Alias that reads naturally at reply-generation call sites."""

        return self.message


class StableIncomingTracker:
    """Emit a new incoming message after it is stable for consecutive scans.

    System rows (for example timestamps) do not hide the latest conversational
    message.  A stable snapshot is emitted only once until the conversational
    tail changes, keeping a fast polling loop from generating duplicate replies.
    Persistent duplicate prevention remains the responsibility of the store.
    """

    def __init__(self, required_scans: int = 2, fingerprint_tail_size: int = 6) -> None:
        if required_scans < 1:
            raise ValueError("required_scans must be at least one")
        if fingerprint_tail_size < 1:
            raise ValueError("fingerprint_tail_size must be at least one")
        self.required_scans = required_scans
        self.fingerprint_tail_size = fingerprint_tail_size
        self._candidate_fingerprint = ""
        self._consecutive_scans = 0
        self._emitted_fingerprint = ""

    @property
    def consecutive_scans(self) -> int:
        return self._consecutive_scans

    def observe(
        self,
        messages: list[ChatMessage],
    ) -> StableIncomingMessage | None:
        latest = self._latest_conversational_message(messages)
        if latest is None or latest.direction is not MessageDirection.OTHER:
            self.reset()
            return None
        if not latest.normalized_text():
            self.reset()
            return None

        fingerprint = transcript_fingerprint(
            messages,
            tail_size=self.fingerprint_tail_size,
        )
        if fingerprint != self._candidate_fingerprint:
            self._candidate_fingerprint = fingerprint
            self._consecutive_scans = 1
            self._emitted_fingerprint = ""
        else:
            self._consecutive_scans += 1

        if self._consecutive_scans < self.required_scans:
            return None
        if self._emitted_fingerprint == fingerprint:
            return None

        self._emitted_fingerprint = fingerprint
        return StableIncomingMessage(
            message=latest,
            fingerprint=fingerprint,
            stable_scans=self._consecutive_scans,
        )

    def reset(self) -> None:
        self._candidate_fingerprint = ""
        self._consecutive_scans = 0
        self._emitted_fingerprint = ""

    @staticmethod
    def _latest_conversational_message(
        messages: list[ChatMessage],
    ) -> ChatMessage | None:
        return next(
            (
                message
                for message in reversed(messages)
                if message.direction is not MessageDirection.SYSTEM
            ),
            None,
        )


# Shorter compatibility name for controllers that treat this as their only tracker.
IncomingMessageTracker = StableIncomingTracker
