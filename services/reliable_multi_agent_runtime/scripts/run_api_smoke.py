"""Run a real TCP/Uvicorn smoke and retain machine-readable evidence."""

from __future__ import annotations

import argparse
import json
import secrets
import socket
import sys
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import uvicorn


SERVICE_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SERVICE_ROOT / "src"))

from reliable_multi_agent_runtime import (  # noqa: E402
    ReliableMultiAgentRuntime,
    WorkflowStatus,
)
from reliable_multi_agent_runtime.api_adapter import (  # noqa: E402
    ApiAdapterConfig,
    create_app,
)


def _wait_for_terminal(
    client: httpx.Client, location: str, headers: dict[str, str]
) -> dict[str, Any]:
    deadline = time.monotonic() + 10.0
    while time.monotonic() < deadline:
        response = client.get(location, headers=headers)
        response.raise_for_status()
        body = response.json()
        if body["status"] in {
            "succeeded",
            "cancelled",
            "timed_out",
            "failed",
            "rejected",
        }:
            return body
        time.sleep(0.02)
    raise TimeoutError("API smoke job did not reach a terminal state")


def _parse_args() -> argparse.Namespace:
    timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--output",
        type=Path,
        default=SERVICE_ROOT / "work" / f"api_smoke_{timestamp}.json",
    )
    return parser.parse_args()


def main() -> int:
    args = _parse_args()
    run_id = args.output.stem
    run_directory = SERVICE_ROOT / "work" / run_id
    run_directory.mkdir(parents=True, exist_ok=False)
    api_key = secrets.token_urlsafe(32)
    runtime = ReliableMultiAgentRuntime(run_directory / "runtime.sqlite")
    app = create_app(
        runtime,
        ApiAdapterConfig(
            api_key=api_key,
            job_database_path=run_directory / "api_jobs.sqlite",
            worker_count=2,
            queue_capacity=4,
            shutdown_timeout_seconds=3.0,
        ),
    )

    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    probe.bind(("127.0.0.1", 0))
    port = int(probe.getsockname()[1])
    probe.close()

    config = uvicorn.Config(
        app,
        host="127.0.0.1",
        port=port,
        log_level="warning",
        access_log=False,
    )
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, name="api_smoke_uvicorn")
    thread.start()
    try:
        startup_deadline = time.monotonic() + 10.0
        while not server.started and thread.is_alive():
            if time.monotonic() >= startup_deadline:
                raise TimeoutError("Uvicorn did not start")
            time.sleep(0.02)
        if not server.started:
            raise RuntimeError("Uvicorn stopped before becoming ready")

        base_url = f"http://127.0.0.1:{port}"
        auth_headers = {"X-API-Key": api_key}
        idempotency_key = f"{run_id}_key"
        task_id = f"{run_id}_task"
        request_body = {
            "task_id": task_id,
            "goal": "prove the real authenticated asynchronous HTTP boundary",
            "queries": ["event_sourcing", "idempotency"],
            "fixture_key": run_id,
            "timeout_seconds": 2.0,
        }
        with httpx.Client(base_url=base_url, timeout=5.0) as client:
            health = client.get("/healthz")
            ready = client.get("/readyz")
            unauthorized = client.get("/v1/jobs/missing")
            accepted = client.post(
                "/v1/workflows",
                headers={
                    **auth_headers,
                    "Idempotency-Key": idempotency_key,
                    "X-Request-ID": f"{run_id}_request",
                },
                json=request_body,
            )
            accepted.raise_for_status()
            location = accepted.headers["Location"]
            completed = _wait_for_terminal(client, location, auth_headers)
            replayed = client.post(
                "/v1/workflows",
                headers={
                    **auth_headers,
                    "Idempotency-Key": idempotency_key,
                },
                json=request_body,
            )
            replayed.raise_for_status()

        state = runtime.replay_and_verify(task_id)
        evidence = {
            "contract_version": "rest_async_api_smoke_v1",
            "run_id": run_id,
            "transport": "tcp_http_uvicorn",
            "bind_host": "127.0.0.1",
            "port": port,
            "health_status": health.status_code,
            "ready_status": ready.status_code,
            "unauthorized_status": unauthorized.status_code,
            "unauthorized_code": unauthorized.json()["code"],
            "submission_status": accepted.status_code,
            "request_id_preserved": (
                accepted.headers["X-Request-ID"] == f"{run_id}_request"
            ),
            "job_status": completed["status"],
            "runtime_status": state.status.value,
            "runtime_revision": state.revision,
            "event_replay_verified": state.status is WorkflowStatus.COMPLETED,
            "idempotency_replay_status": replayed.status_code,
            "idempotency_replayed": replayed.json()["idempotency_replayed"],
            "same_job_returned": (
                replayed.json()["job_id"] == accepted.json()["job_id"]
            ),
            "api_key_persisted": False,
            "scope": "local_single_process_smoke_not_production_sla",
        }
        if not all(
            [
                evidence["health_status"] == 200,
                evidence["ready_status"] == 200,
                evidence["unauthorized_status"] == 401,
                evidence["submission_status"] == 202,
                evidence["request_id_preserved"],
                evidence["job_status"] == "succeeded",
                evidence["runtime_status"] == "completed",
                evidence["event_replay_verified"],
                evidence["idempotency_replayed"],
                evidence["same_job_returned"],
            ]
        ):
            raise AssertionError(evidence)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(
            json.dumps(evidence, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        print(json.dumps(evidence, ensure_ascii=False, sort_keys=True))
        return 0
    finally:
        server.should_exit = True
        thread.join(timeout=10.0)
        if thread.is_alive():
            raise RuntimeError("Uvicorn smoke thread did not stop cleanly")


if __name__ == "__main__":
    raise SystemExit(main())
