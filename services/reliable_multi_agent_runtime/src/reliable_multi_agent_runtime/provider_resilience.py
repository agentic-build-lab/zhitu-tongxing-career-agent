"""Bounded retry and circuit-breaker controls for provider calls.

This module is intentionally local and dependency-free.  It demonstrates the
control contract around an unreliable provider; it is not a production
failover service, distributed breaker, or SLA claim.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum
from typing import Any, Protocol, TypeVar


T = TypeVar("T")


class CancellationLike(Protocol):
    @property
    def is_cancelled(self) -> bool: ...

    @property
    def reason(self) -> str: ...


class CircuitState(str, Enum):
    CLOSED = "closed"
    OPEN = "open"
    HALF_OPEN = "half_open"


class CircuitOpenError(RuntimeError):
    """The provider call was rejected before execution."""


class RetryBudgetExhausted(RuntimeError):
    """The retry delay or call deadline would exceed the configured budget."""


class ProviderCallCancelled(RuntimeError):
    """Cooperative caller cancellation stopped the provider call."""


@dataclass(frozen=True, slots=True)
class ResiliencePolicy:
    max_attempts: int = 3
    failure_threshold: int = 3
    cooldown_seconds: float = 5.0
    base_backoff_seconds: float = 0.05
    max_backoff_seconds: float = 0.5
    retry_budget_seconds: float = 2.0

    def __post_init__(self) -> None:
        if self.max_attempts < 1:
            raise ValueError("max_attempts must be at least one")
        if self.failure_threshold < 1:
            raise ValueError("failure_threshold must be at least one")
        for name in (
            "cooldown_seconds",
            "base_backoff_seconds",
            "max_backoff_seconds",
            "retry_budget_seconds",
        ):
            if float(getattr(self, name)) < 0:
                raise ValueError(f"{name} must not be negative")
        if self.max_backoff_seconds < self.base_backoff_seconds:
            raise ValueError("max_backoff_seconds must be >= base_backoff_seconds")


class ProviderResilienceGuard:
    """Thread-safe local circuit breaker with a bounded retry budget.

    Only one call may probe a HALF_OPEN circuit.  Other callers fail fast.
    The clock and sleeper are injectable so tests never depend on wall-clock
    delays or random jitter.
    """

    def __init__(
        self,
        policy: ResiliencePolicy | None = None,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleeper: Callable[[float], None] = time.sleep,
    ) -> None:
        self.policy = policy or ResiliencePolicy()
        self._clock = clock
        self._sleeper = sleeper
        self._lock = threading.Lock()
        self._state = CircuitState.CLOSED
        self._consecutive_failures = 0
        self._open_until = 0.0
        self._half_open_probe_in_flight = False
        self._metrics: dict[str, int] = {
            "calls": 0,
            "attempts": 0,
            "successes": 0,
            "retryable_failures": 0,
            "permanent_failures": 0,
            "retries": 0,
            "open_rejections": 0,
            "half_open_probes": 0,
            "deadline_exhausted": 0,
            "cancellations": 0,
            "opened": 0,
            "closed_after_probe": 0,
        }

    def call(
        self,
        operation: Callable[[], T],
        *,
        is_retryable: Callable[[BaseException], bool] | None = None,
        deadline_seconds: float | None = None,
        cancellation_token: CancellationLike | None = None,
    ) -> T:
        if deadline_seconds is not None and deadline_seconds <= 0:
            raise ValueError("deadline_seconds must be positive when provided")
        retryable = is_retryable or (lambda _error: True)
        started_at = self._clock()
        budget = self.policy.retry_budget_seconds
        if deadline_seconds is not None:
            budget = min(budget, deadline_seconds)
        deadline_at = started_at + budget
        with self._lock:
            self._metrics["calls"] += 1

        attempt = 0
        while True:
            self._raise_if_cancelled(cancellation_token)
            if self._clock() > deadline_at:
                self._record_deadline_exhausted()
                raise RetryBudgetExhausted("provider retry budget exhausted before attempt")

            half_open_probe = self._acquire_permission()
            attempt += 1
            with self._lock:
                self._metrics["attempts"] += 1
            try:
                result = operation()
            except BaseException as exc:
                if not retryable(exc):
                    self._record_permanent_failure(half_open_probe)
                    raise
                self._record_retryable_failure(half_open_probe)
                if attempt >= self.policy.max_attempts:
                    raise

                delay = min(
                    self.policy.base_backoff_seconds * (2 ** (attempt - 1)),
                    self.policy.max_backoff_seconds,
                )
                if self._clock() + delay > deadline_at:
                    self._record_deadline_exhausted()
                    raise RetryBudgetExhausted(
                        "provider retry delay exceeds remaining budget"
                    ) from exc
                self._raise_if_cancelled(cancellation_token)
                with self._lock:
                    self._metrics["retries"] += 1
                self._sleeper(delay)
                continue

            self._record_success(half_open_probe)
            return result

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "state": self._state.value,
                "consecutive_failures": self._consecutive_failures,
                "open_until_monotonic": self._open_until,
                "half_open_probe_in_flight": self._half_open_probe_in_flight,
                "policy": {
                    "max_attempts": self.policy.max_attempts,
                    "failure_threshold": self.policy.failure_threshold,
                    "cooldown_seconds": self.policy.cooldown_seconds,
                    "base_backoff_seconds": self.policy.base_backoff_seconds,
                    "max_backoff_seconds": self.policy.max_backoff_seconds,
                    "retry_budget_seconds": self.policy.retry_budget_seconds,
                },
                "metrics": dict(self._metrics),
            }

    def _acquire_permission(self) -> bool:
        now = self._clock()
        with self._lock:
            if self._state is CircuitState.OPEN:
                if now < self._open_until:
                    self._metrics["open_rejections"] += 1
                    raise CircuitOpenError("provider circuit is open")
                self._state = CircuitState.HALF_OPEN

            if self._state is CircuitState.HALF_OPEN:
                if self._half_open_probe_in_flight:
                    self._metrics["open_rejections"] += 1
                    raise CircuitOpenError("provider half-open probe already in flight")
                self._half_open_probe_in_flight = True
                self._metrics["half_open_probes"] += 1
                return True
            return False

    def _record_success(self, half_open_probe: bool) -> None:
        with self._lock:
            self._metrics["successes"] += 1
            self._consecutive_failures = 0
            self._half_open_probe_in_flight = False
            if half_open_probe:
                self._metrics["closed_after_probe"] += 1
            self._state = CircuitState.CLOSED
            self._open_until = 0.0

    def _record_retryable_failure(self, half_open_probe: bool) -> None:
        with self._lock:
            self._metrics["retryable_failures"] += 1
            self._consecutive_failures += 1
            self._half_open_probe_in_flight = False
            if half_open_probe or self._consecutive_failures >= self.policy.failure_threshold:
                self._state = CircuitState.OPEN
                self._open_until = self._clock() + self.policy.cooldown_seconds
                self._metrics["opened"] += 1

    def _record_permanent_failure(self, half_open_probe: bool) -> None:
        with self._lock:
            self._metrics["permanent_failures"] += 1
            self._half_open_probe_in_flight = False
            if half_open_probe:
                self._state = CircuitState.OPEN
                self._open_until = self._clock() + self.policy.cooldown_seconds
                self._metrics["opened"] += 1

    def _raise_if_cancelled(
        self, cancellation_token: CancellationLike | None
    ) -> None:
        if cancellation_token is not None and cancellation_token.is_cancelled:
            with self._lock:
                self._metrics["cancellations"] += 1
            raise ProviderCallCancelled(cancellation_token.reason)

    def _record_deadline_exhausted(self) -> None:
        with self._lock:
            self._metrics["deadline_exhausted"] += 1


__all__ = [
    "CircuitOpenError",
    "CircuitState",
    "ProviderCallCancelled",
    "ProviderResilienceGuard",
    "ResiliencePolicy",
    "RetryBudgetExhausted",
]
