"""Local structured telemetry and health surfaces.

The implementation uses only the Python standard library.  It provides a
small, auditable observability contract; it does not claim OpenTelemetry,
Prometheus server deployment, dashboards, alerting, or production monitoring.
"""

from __future__ import annotations

import json
import re
import sqlite3
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any


_METRIC_NAME = re.compile(r"^[a-zA-Z_:][a-zA-Z0-9_:]*$")
_SENSITIVE_KEY = re.compile(r"token|secret|password|cookie|authorization|api[_-]?key", re.I)


class MetricRegistry:
    """Thread-safe counters, gauges, histograms, and text exposition."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._counters: dict[str, float] = {}
        self._gauges: dict[str, float] = {}
        self._histograms: dict[str, dict[str, Any]] = {}

    @staticmethod
    def _validate_name(name: str) -> str:
        if not _METRIC_NAME.fullmatch(name):
            raise ValueError(f"invalid metric name: {name!r}")
        return name

    def increment(self, name: str, amount: float = 1.0) -> None:
        name = self._validate_name(name)
        if amount < 0:
            raise ValueError("counter increment must not be negative")
        with self._lock:
            self._counters[name] = self._counters.get(name, 0.0) + amount

    def set_gauge(self, name: str, value: float) -> None:
        name = self._validate_name(name)
        with self._lock:
            self._gauges[name] = float(value)

    def observe(
        self,
        name: str,
        value: float,
        *,
        buckets: Sequence[float] = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0),
    ) -> None:
        name = self._validate_name(name)
        ordered = tuple(sorted({float(bucket) for bucket in buckets}))
        if not ordered or any(bucket <= 0 for bucket in ordered):
            raise ValueError("histogram buckets must contain positive values")
        with self._lock:
            histogram = self._histograms.setdefault(
                name,
                {"buckets": ordered, "bucket_counts": [0] * len(ordered), "count": 0, "sum": 0.0},
            )
            if histogram["buckets"] != ordered:
                raise ValueError("histogram buckets cannot change for an existing metric")
            histogram["count"] += 1
            histogram["sum"] += float(value)
            for index, upper_bound in enumerate(ordered):
                if value <= upper_bound:
                    histogram["bucket_counts"][index] += 1

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "counters": dict(self._counters),
                "gauges": dict(self._gauges),
                "histograms": {
                    name: {
                        "buckets": list(value["buckets"]),
                        "bucket_counts": list(value["bucket_counts"]),
                        "count": value["count"],
                        "sum": value["sum"],
                    }
                    for name, value in self._histograms.items()
                },
            }

    def render_prometheus(self) -> str:
        snapshot = self.snapshot()
        lines: list[str] = []
        for name, value in sorted(snapshot["counters"].items()):
            lines.extend((f"# TYPE {name} counter", f"{name} {value:g}"))
        for name, value in sorted(snapshot["gauges"].items()):
            lines.extend((f"# TYPE {name} gauge", f"{name} {value:g}"))
        for name, value in sorted(snapshot["histograms"].items()):
            lines.append(f"# TYPE {name} histogram")
            for upper_bound, count in zip(value["buckets"], value["bucket_counts"]):
                lines.append(f'{name}_bucket{{le="{upper_bound:g}"}} {count}')
            lines.append(f'{name}_bucket{{le="+Inf"}} {value["count"]}')
            lines.append(f'{name}_sum {value["sum"]:g}')
            lines.append(f'{name}_count {value["count"]}')
        return "\n".join(lines) + ("\n" if lines else "")


def _redact(value: Any, key: str = "") -> Any:
    if key and _SENSITIVE_KEY.search(key):
        return "[REDACTED]"
    if isinstance(value, Mapping):
        return {str(item_key): _redact(item_value, str(item_key)) for item_key, item_value in value.items()}
    if isinstance(value, (list, tuple)):
        return [_redact(item) for item in value]
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


class JsonlTraceSink:
    """Append correlation-safe local events while redacting secret-like keys."""

    def __init__(self, path: str | Path, *, clock: Callable[[], float] = time.time) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._clock = clock
        self._lock = threading.Lock()

    def emit(
        self,
        event: str,
        *,
        correlation_id: str,
        task_id: str,
        run_id: str,
        attributes: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        for name, value in (("event", event), ("correlation_id", correlation_id), ("task_id", task_id), ("run_id", run_id)):
            if not value.strip():
                raise ValueError(f"{name} must not be empty")
        record = {
            "timestamp_unix": self._clock(),
            "event": event,
            "correlation_id": correlation_id,
            "task_id": task_id,
            "run_id": run_id,
            "attributes": _redact(dict(attributes or {})),
        }
        rendered = json.dumps(record, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        with self._lock:
            with self.path.open("a", encoding="utf-8", newline="\n") as handle:
                handle.write(rendered + "\n")
        return record


class ReadinessProbe:
    """Check local database accessibility and explicitly supplied components."""

    def __init__(
        self,
        database_path: str | Path,
        component_checks: Mapping[str, Callable[[], bool]] | None = None,
    ) -> None:
        self.database_path = str(database_path)
        self.component_checks = dict(component_checks or {})

    def health(self) -> dict[str, Any]:
        return {"status": "ok", "process_alive": True}

    def readiness(self) -> tuple[bool, dict[str, Any]]:
        checks: dict[str, bool] = {"database": self._database_ready()}
        for name, check in sorted(self.component_checks.items()):
            try:
                checks[name] = bool(check())
            except Exception:
                checks[name] = False
        ready = all(checks.values())
        return ready, {"status": "ready" if ready else "not_ready", "checks": checks}

    def _database_ready(self) -> bool:
        if self.database_path == ":memory:":
            return True
        path = Path(self.database_path)
        if not path.is_file():
            return False
        try:
            uri = f"file:{path.resolve().as_posix()}?mode=ro"
            connection = sqlite3.connect(uri, uri=True, timeout=0.25)
            try:
                connection.execute("SELECT 1").fetchone()
            finally:
                connection.close()
            return True
        except sqlite3.Error:
            return False


def build_health_server(
    host: str,
    port: int,
    *,
    readiness_probe: ReadinessProbe,
    metrics: MetricRegistry,
) -> ThreadingHTTPServer:
    """Build, but do not start, a local health server."""

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler contract
            if self.path == "/healthz":
                self._write_json(200, readiness_probe.health())
                return
            if self.path == "/readyz":
                ready, payload = readiness_probe.readiness()
                self._write_json(200 if ready else 503, payload)
                return
            if self.path == "/metrics":
                body = metrics.render_prometheus().encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/plain; version=0.0.4; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            self._write_json(404, {"status": "not_found"})

        def _write_json(self, status: int, payload: Mapping[str, Any]) -> None:
            body = json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, _format: str, *_args: Any) -> None:
            return

    return ThreadingHTTPServer((host, port), Handler)


__all__ = [
    "JsonlTraceSink",
    "MetricRegistry",
    "ReadinessProbe",
    "build_health_server",
]
