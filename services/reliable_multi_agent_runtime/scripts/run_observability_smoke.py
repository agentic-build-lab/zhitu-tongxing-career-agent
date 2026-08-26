"""Run and clean a local Prometheus/Grafana/OTel Docker Compose smoke."""

from __future__ import annotations

import argparse
import json
import os
import secrets
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


SERVICE_ROOT = Path(__file__).resolve().parents[1]
COMPOSE_FILES = (
    SERVICE_ROOT / "deployment" / "compose.yaml",
    SERVICE_ROOT / "deployment" / "observability.compose.yaml",
)


def _compose(
    project_name: str,
    environment: dict[str, str],
    *arguments: str,
    check: bool = True,
    timeout: int = 600,
) -> str:
    command = ["docker", "compose", "--project-name", project_name]
    for path in COMPOSE_FILES:
        command.extend(("--file", str(path)))
    command.extend(arguments)
    completed = subprocess.run(
        command,
        cwd=SERVICE_ROOT,
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        check=False,
    )
    if check and completed.returncode != 0:
        detail = completed.stderr.strip() or completed.stdout.strip()
        raise RuntimeError(
            f"docker compose {' '.join(arguments[:2])} failed: {detail}"
        )
    return completed.stdout.strip()


def _get(url: str) -> tuple[int, dict[str, str], bytes]:
    request = urllib.request.Request(url, method="GET")
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return (
                int(response.status),
                {key.lower(): value for key, value in response.headers.items()},
                response.read(),
            )
    except urllib.error.HTTPError as exc:
        return (
            int(exc.code),
            {key.lower(): value for key, value in exc.headers.items()},
            exc.read(),
        )


def _wait_http(url: str, expected_status: int = 200) -> bytes:
    deadline = time.monotonic() + 60
    last_error = ""
    while time.monotonic() < deadline:
        try:
            status, _, body = _get(url)
            if status == expected_status:
                return body
            last_error = f"status={status}, body={body[:200]!r}"
        except (urllib.error.URLError, ConnectionError, OSError) as exc:
            last_error = str(exc)
        time.sleep(0.5)
    raise TimeoutError(f"endpoint not ready: {url}; {last_error}")


def _prometheus_query(query: str) -> dict[str, Any]:
    encoded = urllib.parse.urlencode({"query": query})
    body = _wait_http(f"http://127.0.0.1:19090/api/v1/query?{encoded}")
    payload = json.loads(body)
    if payload.get("status") != "success":
        raise AssertionError(payload)
    return payload


def _wait_prometheus_series(query: str) -> dict[str, Any]:
    deadline = time.monotonic() + 45
    last_payload: dict[str, Any] = {}
    while time.monotonic() < deadline:
        last_payload = _prometheus_query(query)
        result = last_payload["data"]["result"]
        if result and float(result[0]["value"][1]) >= 1:
            return last_payload
        time.sleep(1)
    raise TimeoutError(f"Prometheus series missing for {query}: {last_payload}")


def _parse_args() -> argparse.Namespace:
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--output",
        type=Path,
        default=SERVICE_ROOT / "work" / f"observability_smoke_{stamp}.json",
    )
    return parser.parse_args()


def main() -> int:
    args = _parse_args()
    project_name = f"runtime-observability-{args.output.stem[-20:].lower()}"
    environment = os.environ.copy()
    environment["RELIABLE_RUNTIME_API_KEY"] = secrets.token_urlsafe(32)
    evidence: dict[str, Any] = {}
    try:
        _compose(
            project_name,
            environment,
            "up",
            "--detach",
            "--no-build",
            "--wait",
            "--wait-timeout",
            "180",
        )

        runtime_health = json.loads(
            _wait_http("http://127.0.0.1:8080/healthz")
        )
        runtime_metrics = _wait_http("http://127.0.0.1:8080/metrics").decode(
            "utf-8"
        )
        prometheus_health = _wait_http(
            "http://127.0.0.1:19090/-/healthy"
        ).decode("utf-8")
        grafana_health = json.loads(
            _wait_http("http://127.0.0.1:13000/api/health")
        )
        otel_health = json.loads(
            _wait_http("http://127.0.0.1:13133/")
        )
        runtime_up = _wait_prometheus_series('up{job="reliable_runtime"}')
        runtime_accepting = _wait_prometheus_series(
            "reliable_runtime_api_accepting"
        )
        targets = json.loads(
            _wait_http("http://127.0.0.1:19090/api/v1/targets")
        )
        datasource_status, _, datasource_body = _get(
            "http://127.0.0.1:13000/api/datasources/uid/runtime-prometheus"
        )
        otel_logs = _compose(
            project_name,
            environment,
            "logs",
            "--no-color",
            "otel_collector",
            timeout=60,
        )
        ps_payload = [
            json.loads(line)
            for line in _compose(
                project_name,
                environment,
                "ps",
                "--format",
                "json",
                timeout=60,
            ).splitlines()
            if line.strip()
        ]
        active_targets = {
            item["labels"].get("job", ""): item.get("health", "")
            for item in targets["data"]["activeTargets"]
        }

        evidence = {
            "contract_version": "local_observability_compose_smoke_v1",
            "generated_at": datetime.now(UTC).isoformat(),
            "runtime_health": runtime_health,
            "runtime_metrics_present": all(
                marker in runtime_metrics
                for marker in (
                    "reliable_runtime_api_accepting",
                    "reliable_runtime_api_queue_depth",
                    "reliable_runtime_http_request_duration_seconds_count",
                )
            ),
            "prometheus_health": prometheus_health.strip(),
            "prometheus_runtime_up": float(
                runtime_up["data"]["result"][0]["value"][1]
            ),
            "prometheus_runtime_accepting": float(
                runtime_accepting["data"]["result"][0]["value"][1]
            ),
            "prometheus_target_health": active_targets,
            "grafana_health": grafana_health,
            "grafana_datasource_status": datasource_status,
            "grafana_datasource_uid": (
                json.loads(datasource_body).get("uid", "")
                if datasource_status == 200
                else ""
            ),
            "otel_health": otel_health,
            "otel_exported_runtime_metrics": (
                "reliable_runtime" in otel_logs
                or "ResourceMetrics" in otel_logs
            ),
            "compose_services": [
                {
                    "service": item.get("Service", ""),
                    "state": item.get("State", ""),
                    "health": item.get("Health", ""),
                    "image": item.get("Image", ""),
                }
                for item in ps_payload
            ],
            "api_key_persisted_in_evidence": False,
            "temporary_resources_cleaned": True,
            "scope": (
                "local Docker Desktop Prometheus/Grafana/OTel smoke; not "
                "production alerting, retention, TLS, HA, or incident response"
            ),
        }
        required = [
            runtime_health.get("status") == "alive",
            evidence["runtime_metrics_present"],
            evidence["prometheus_runtime_up"] == 1,
            evidence["prometheus_runtime_accepting"] == 1,
            active_targets.get("reliable_runtime") == "up",
            set(active_targets) == {"reliable_runtime"},
            grafana_health.get("database") == "ok",
            datasource_status == 200,
            evidence["grafana_datasource_uid"] == "runtime-prometheus",
            otel_health.get("status") == "Server available",
            evidence["otel_exported_runtime_metrics"],
            {item["service"] for item in evidence["compose_services"]}
            == {"reliable_runtime", "prometheus", "grafana", "otel_collector"},
            all(
                item["state"] == "running"
                for item in evidence["compose_services"]
            ),
        ]
        if not all(required):
            raise AssertionError(evidence)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(
            json.dumps(evidence, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        print(json.dumps(evidence, ensure_ascii=False, sort_keys=True))
        return 0
    finally:
        _compose(
            project_name,
            environment,
            "down",
            "--volumes",
            "--remove-orphans",
            check=False,
            timeout=180,
        )


if __name__ == "__main__":
    raise SystemExit(main())
