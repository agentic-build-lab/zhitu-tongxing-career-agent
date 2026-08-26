from __future__ import annotations

import tempfile
import threading
import unittest
from pathlib import Path

from reliable_multi_agent_runtime import (
    CancellationToken,
    CircuitOpenError,
    DeterministicFakeProvider,
    ProviderCallCancelled,
    ProviderResilienceGuard,
    ReliableMultiAgentRuntime,
    ResiliencePolicy,
    RetryBudgetExhausted,
)


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds

    def advance(self, seconds: float) -> None:
        self.now += seconds


class ProviderResilienceTests(unittest.TestCase):
    def test_bounded_retry_succeeds_and_records_metrics(self) -> None:
        clock = FakeClock()
        guard = ProviderResilienceGuard(
            ResiliencePolicy(
                max_attempts=3,
                failure_threshold=10,
                cooldown_seconds=5,
                base_backoff_seconds=0.1,
                max_backoff_seconds=0.2,
                retry_budget_seconds=1,
            ),
            clock=clock,
            sleeper=clock.sleep,
        )
        attempts = 0

        def operation() -> str:
            nonlocal attempts
            attempts += 1
            if attempts < 3:
                raise ConnectionError("transient")
            return "ok"

        self.assertEqual("ok", guard.call(operation))
        snapshot = guard.snapshot()
        self.assertEqual("closed", snapshot["state"])
        self.assertEqual(3, snapshot["metrics"]["attempts"])
        self.assertEqual(2, snapshot["metrics"]["retries"])
        self.assertEqual(1, snapshot["metrics"]["successes"])

    def test_open_rejects_then_half_open_success_closes(self) -> None:
        clock = FakeClock()
        guard = ProviderResilienceGuard(
            ResiliencePolicy(
                max_attempts=1,
                failure_threshold=2,
                cooldown_seconds=3,
                base_backoff_seconds=0,
                max_backoff_seconds=0,
                retry_budget_seconds=5,
            ),
            clock=clock,
            sleeper=clock.sleep,
        )

        for _ in range(2):
            with self.assertRaises(ConnectionError):
                guard.call(lambda: (_ for _ in ()).throw(ConnectionError("down")))
        self.assertEqual("open", guard.snapshot()["state"])
        with self.assertRaises(CircuitOpenError):
            guard.call(lambda: "must not run")

        clock.advance(3)
        self.assertEqual("recovered", guard.call(lambda: "recovered"))
        snapshot = guard.snapshot()
        self.assertEqual("closed", snapshot["state"])
        self.assertEqual(1, snapshot["metrics"]["half_open_probes"])
        self.assertEqual(1, snapshot["metrics"]["closed_after_probe"])

    def test_only_one_concurrent_half_open_probe_is_allowed(self) -> None:
        clock = FakeClock()
        guard = ProviderResilienceGuard(
            ResiliencePolicy(
                max_attempts=1,
                failure_threshold=1,
                cooldown_seconds=1,
                base_backoff_seconds=0,
                max_backoff_seconds=0,
                retry_budget_seconds=5,
            ),
            clock=clock,
            sleeper=clock.sleep,
        )
        with self.assertRaises(ConnectionError):
            guard.call(lambda: (_ for _ in ()).throw(ConnectionError("down")))
        clock.advance(1)

        started = threading.Event()
        release = threading.Event()
        results: list[str] = []

        def probe() -> str:
            started.set()
            release.wait(timeout=2)
            return "ok"

        worker = threading.Thread(target=lambda: results.append(guard.call(probe)))
        worker.start()
        self.assertTrue(started.wait(timeout=1))
        with self.assertRaises(CircuitOpenError):
            guard.call(lambda: "second probe")
        release.set()
        worker.join(timeout=2)

        self.assertEqual(["ok"], results)
        self.assertEqual("closed", guard.snapshot()["state"])

    def test_permanent_failure_is_not_retried_or_counted_for_opening(self) -> None:
        clock = FakeClock()
        guard = ProviderResilienceGuard(
            ResiliencePolicy(failure_threshold=1),
            clock=clock,
            sleeper=clock.sleep,
        )
        with self.assertRaises(ValueError):
            guard.call(
                lambda: (_ for _ in ()).throw(ValueError("bad request")),
                is_retryable=lambda error: isinstance(error, ConnectionError),
            )
        snapshot = guard.snapshot()
        self.assertEqual("closed", snapshot["state"])
        self.assertEqual(1, snapshot["metrics"]["permanent_failures"])
        self.assertEqual(0, snapshot["metrics"]["retries"])

    def test_retry_budget_blocks_delay_beyond_deadline(self) -> None:
        clock = FakeClock()
        guard = ProviderResilienceGuard(
            ResiliencePolicy(
                max_attempts=3,
                failure_threshold=10,
                base_backoff_seconds=0.6,
                max_backoff_seconds=0.6,
                retry_budget_seconds=0.5,
            ),
            clock=clock,
            sleeper=clock.sleep,
        )
        with self.assertRaises(RetryBudgetExhausted):
            guard.call(lambda: (_ for _ in ()).throw(ConnectionError("down")))
        snapshot = guard.snapshot()
        self.assertEqual(1, snapshot["metrics"]["attempts"])
        self.assertEqual(1, snapshot["metrics"]["deadline_exhausted"])

    def test_cancellation_prevents_provider_execution(self) -> None:
        clock = FakeClock()
        guard = ProviderResilienceGuard(clock=clock, sleeper=clock.sleep)
        token = CancellationToken()
        token.cancel("caller_cancelled")
        executed = False

        def operation() -> str:
            nonlocal executed
            executed = True
            return "unexpected"

        with self.assertRaises(ProviderCallCancelled):
            guard.call(operation, cancellation_token=token)
        self.assertFalse(executed)
        self.assertEqual(1, guard.snapshot()["metrics"]["cancellations"])

    def test_optional_guard_integrates_with_research_provider(self) -> None:
        class FlakyProvider(DeterministicFakeProvider):
            def __init__(self) -> None:
                super().__init__()
                self.calls = 0

            def lookup(self, query, token):
                self.calls += 1
                if self.calls == 1:
                    raise ConnectionError("temporary provider error")
                return super().lookup(query, token)

        clock = FakeClock()
        guard = ProviderResilienceGuard(
            ResiliencePolicy(
                max_attempts=2,
                failure_threshold=3,
                base_backoff_seconds=0,
                max_backoff_seconds=0,
                retry_budget_seconds=1,
            ),
            clock=clock,
            sleeper=clock.sleep,
        )
        with tempfile.TemporaryDirectory() as directory:
            runtime = ReliableMultiAgentRuntime(
                Path(directory) / "runtime.sqlite",
                provider=FlakyProvider(),
                provider_resilience_guard=guard,
            )
            state = runtime.create_workflow("resilient_research", "research idempotency")
            state = runtime.build_plan(state.task_id, state.revision)
            state = runtime.research_parallel(
                state.task_id,
                state.revision,
                ["idempotency"],
                timeout_seconds=1,
            )

        self.assertEqual(1, len(state.findings))
        self.assertEqual(2, guard.snapshot()["metrics"]["attempts"])


if __name__ == "__main__":
    unittest.main()
