from __future__ import annotations

import json
import sqlite3
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from reliable_multi_agent_runtime.observability import (
    JsonlTraceSink,
    MetricRegistry,
    ReadinessProbe,
    build_health_server,
)


class ObservabilityTests(unittest.TestCase):
    def test_counter_updates_are_thread_safe(self) -> None:
        registry = MetricRegistry()

        def increment_many() -> None:
            for _ in range(1_000):
                registry.increment("runtime_operations_total")

        threads = [threading.Thread(target=increment_many) for _ in range(10)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=2)

        self.assertEqual(
            10_000.0,
            registry.snapshot()["counters"]["runtime_operations_total"],
        )

    def test_prometheus_exposition_contains_histogram_and_gauge(self) -> None:
        registry = MetricRegistry()
        registry.set_gauge("runtime_ready", 1)
        registry.observe("runtime_operation_seconds", 0.02, buckets=(0.01, 0.05))
        registry.observe("runtime_operation_seconds", 0.2, buckets=(0.01, 0.05))

        rendered = registry.render_prometheus()
        self.assertIn("# TYPE runtime_ready gauge", rendered)
        self.assertIn('runtime_operation_seconds_bucket{le="0.05"} 1', rendered)
        self.assertIn('runtime_operation_seconds_bucket{le="+Inf"} 2', rendered)
        self.assertIn("runtime_operation_seconds_count 2", rendered)

    def test_trace_sink_preserves_correlation_and_redacts_secrets(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "trace.jsonl"
            sink = JsonlTraceSink(path, clock=lambda: 123.0)
            record = sink.emit(
                "provider_attempt",
                correlation_id="corr-1",
                task_id="task-1",
                run_id="run-1",
                attributes={
                    "attempt": 2,
                    "api_key": "must-not-leak",
                    "nested": {"authorization": "Bearer secret", "safe": "ok"},
                },
            )
            persisted = json.loads(path.read_text(encoding="utf-8"))

        self.assertEqual("corr-1", persisted["correlation_id"])
        self.assertEqual("[REDACTED]", persisted["attributes"]["api_key"])
        self.assertEqual(
            "[REDACTED]", persisted["attributes"]["nested"]["authorization"]
        )
        self.assertEqual("ok", persisted["attributes"]["nested"]["safe"])
        self.assertEqual(record, persisted)

    def test_health_ready_and_metrics_http_surfaces(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "runtime.sqlite"
            connection = sqlite3.connect(database)
            try:
                connection.execute("CREATE TABLE evidence(id INTEGER PRIMARY KEY)")
                connection.commit()
            finally:
                connection.close()
            registry = MetricRegistry()
            registry.increment("runtime_requests_total", 3)
            server = build_health_server(
                "127.0.0.1",
                0,
                readiness_probe=ReadinessProbe(database),
                metrics=registry,
            )
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            base = f"http://127.0.0.1:{server.server_port}"
            try:
                health = json.loads(urllib.request.urlopen(base + "/healthz", timeout=2).read())
                ready = json.loads(urllib.request.urlopen(base + "/readyz", timeout=2).read())
                metrics = urllib.request.urlopen(base + "/metrics", timeout=2).read().decode()
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=2)

        self.assertEqual("ok", health["status"])
        self.assertEqual("ready", ready["status"])
        self.assertIn("runtime_requests_total 3", metrics)

    def test_readiness_returns_503_when_database_is_missing(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            missing = Path(directory) / "missing.sqlite"
            server = build_health_server(
                "127.0.0.1",
                0,
                readiness_probe=ReadinessProbe(missing),
                metrics=MetricRegistry(),
            )
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                with self.assertRaises(urllib.error.HTTPError) as context:
                    urllib.request.urlopen(
                        f"http://127.0.0.1:{server.server_port}/readyz", timeout=2
                    )
                status_code = context.exception.code
                with context.exception as response:
                    payload = json.loads(response.read())
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=2)

        self.assertEqual(503, status_code)
        self.assertEqual("not_ready", payload["status"])
        self.assertFalse(payload["checks"]["database"])


if __name__ == "__main__":
    unittest.main()
