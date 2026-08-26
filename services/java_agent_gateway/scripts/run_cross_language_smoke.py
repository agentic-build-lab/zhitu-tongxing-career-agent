"""Run a real Spring Boot -> FastAPI cross-language smoke test."""

from __future__ import annotations

import argparse
import json
import os
import secrets
import socket
import subprocess
import sys
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import uvicorn


GATEWAY_ROOT = Path(__file__).resolve().parents[1]
WORKSPACE_ROOT = GATEWAY_ROOT.parents[1]
PYTHON_SERVICE_ROOT = WORKSPACE_ROOT / "services" / "reliable_multi_agent_runtime"
sys.path.insert(0, str(PYTHON_SERVICE_ROOT / "src"))

from reliable_multi_agent_runtime import (  # noqa: E402
    ReliableMultiAgentRuntime,
    WorkflowStatus,
)
from reliable_multi_agent_runtime.api_adapter import (  # noqa: E402
    ApiAdapterConfig,
    create_app,
)


def _available_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def _wait_for_gateway(client: httpx.Client, process: subprocess.Popen[str]) -> None:
    deadline = time.monotonic() + 30.0
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"Spring Boot exited during startup: {process.returncode}")
        try:
            response = client.get("/actuator/health")
            if response.status_code == 200 and response.json().get("status") == "UP":
                return
        except httpx.HTTPError:
            pass
        time.sleep(0.1)
    raise TimeoutError("Spring Boot gateway did not become healthy")


def _wait_for_terminal(
    client: httpx.Client, location: str, headers: dict[str, str]
) -> dict[str, Any]:
    deadline = time.monotonic() + 15.0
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
        time.sleep(0.03)
    raise TimeoutError("cross-language job did not reach a terminal state")


def _parse_args() -> argparse.Namespace:
    timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--output",
        type=Path,
        default=GATEWAY_ROOT / "work" / f"cross_language_smoke_{timestamp}.json",
    )
    return parser.parse_args()


def main() -> int:
    args = _parse_args()
    run_id = args.output.stem
    run_directory = GATEWAY_ROOT / "work" / f"{run_id}_run"
    run_directory.mkdir(parents=True, exist_ok=False)

    upstream_key = secrets.token_urlsafe(32)
    inbound_key = secrets.token_urlsafe(32)
    runtime = ReliableMultiAgentRuntime(run_directory / "runtime.sqlite")
    app = create_app(
        runtime,
        ApiAdapterConfig(
            api_key=upstream_key,
            job_database_path=run_directory / "api_jobs.sqlite",
            worker_count=2,
            queue_capacity=4,
            shutdown_timeout_seconds=3.0,
        ),
    )

    runtime_port = _available_port()
    gateway_port = _available_port()
    uvicorn_server = uvicorn.Server(
        uvicorn.Config(
            app,
            host="127.0.0.1",
            port=runtime_port,
            log_level="warning",
            access_log=False,
        )
    )
    uvicorn_thread = threading.Thread(
        target=uvicorn_server.run,
        name="cross_language_uvicorn",
    )
    uvicorn_thread.start()

    java_executable = (
        WORKSPACE_ROOT
        / "work"
        / "java_toolchain"
        / "jdk"
        / "jdk-21.0.12+8"
        / "bin"
        / "java.exe"
    )
    gateway_jar = GATEWAY_ROOT / "target" / "java-agent-gateway-0.1.0.jar"
    if not java_executable.is_file() or not gateway_jar.is_file():
        raise FileNotFoundError("Java executable or packaged gateway JAR is missing")

    java_environment = os.environ.copy()
    java_environment.update(
        {
            "JAVA_AGENT_GATEWAY_API_KEY": inbound_key,
            "RELIABLE_RUNTIME_API_KEY": upstream_key,
            "AGENT_RUNTIME_BASE_URL": f"http://127.0.0.1:{runtime_port}",
            "AGENT_GATEWAY_CONNECT_TIMEOUT": "1s",
            "AGENT_GATEWAY_REQUEST_TIMEOUT": "3s",
            "AGENT_GATEWAY_RETRY_BACKOFF": "20ms",
            "AGENT_GATEWAY_MAX_ATTEMPTS": "3",
            "AGENT_GATEWAY_MAX_CONCURRENT": "4",
            "SERVER_PORT": str(gateway_port),
        }
    )
    creation_flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    log_path = run_directory / "spring_boot.log"
    java_process: subprocess.Popen[str] | None = None
    try:
        startup_deadline = time.monotonic() + 10.0
        while not uvicorn_server.started and uvicorn_thread.is_alive():
            if time.monotonic() >= startup_deadline:
                raise TimeoutError("Uvicorn runtime did not start")
            time.sleep(0.02)
        if not uvicorn_server.started:
            raise RuntimeError("Uvicorn runtime stopped before becoming ready")

        with log_path.open("w", encoding="utf-8") as java_log:
            java_process = subprocess.Popen(
                [str(java_executable), "-jar", str(gateway_jar)],
                cwd=GATEWAY_ROOT,
                env=java_environment,
                stdout=java_log,
                stderr=subprocess.STDOUT,
                text=True,
                creationflags=creation_flags,
            )
            gateway_base_url = f"http://127.0.0.1:{gateway_port}"
            with httpx.Client(base_url=gateway_base_url, timeout=5.0) as client:
                _wait_for_gateway(client, java_process)
                authenticated = {"X-API-Key": inbound_key}
                idempotency_key = f"{run_id}_key"
                request_id = f"{run_id}_request"
                task_id = f"{run_id}_task"
                payload = {
                    "task_id": task_id,
                    "goal": "prove the Java to Python asynchronous agent boundary",
                    "queries": ["event_sourcing", "idempotency"],
                    "fixture_key": run_id,
                    "timeout_seconds": 2.0,
                }

                health = client.get("/actuator/health")
                unauthorized = client.post(
                    "/v1/agent-jobs",
                    headers={
                        "X-API-Key": "wrong_key_123456789",
                        "Idempotency-Key": idempotency_key,
                    },
                    json=payload,
                )
                accepted = client.post(
                    "/v1/agent-jobs",
                    headers={
                        **authenticated,
                        "Idempotency-Key": idempotency_key,
                        "X-Request-ID": request_id,
                    },
                    json=payload,
                )
                accepted.raise_for_status()
                location = accepted.headers["Location"]
                completed = _wait_for_terminal(client, location, authenticated)
                replayed = client.post(
                    "/v1/agent-jobs",
                    headers={
                        **authenticated,
                        "Idempotency-Key": idempotency_key,
                    },
                    json=payload,
                )
                replayed.raise_for_status()
                conflict_payload = {**payload, "goal": "changed payload"}
                conflict = client.post(
                    "/v1/agent-jobs",
                    headers={
                        **authenticated,
                        "Idempotency-Key": idempotency_key,
                    },
                    json=conflict_payload,
                )
                cancel = client.post(
                    f"/v1/agent-jobs/{accepted.json()['job_id']}/cancel",
                    headers=authenticated,
                )

        replayed_state = runtime.replay_and_verify(task_id)
        evidence = {
            "contract_version": "java_python_gateway_smoke_v1",
            "run_id": run_id,
            "transport": "tcp_http_spring_boot_to_fastapi",
            "runtime_port": runtime_port,
            "gateway_port": gateway_port,
            "gateway_health_status": health.status_code,
            "gateway_health": health.json().get("status"),
            "unauthorized_status": unauthorized.status_code,
            "unauthorized_code": unauthorized.json().get("code"),
            "submission_status": accepted.status_code,
            "public_location_rewritten": location.startswith("/v1/agent-jobs/"),
            "request_id_preserved": accepted.headers.get("X-Request-ID") == request_id,
            "job_status": completed["status"],
            "runtime_status": replayed_state.status.value,
            "event_replay_verified": replayed_state.status is WorkflowStatus.COMPLETED,
            "idempotency_replay_status": replayed.status_code,
            "idempotency_replayed": replayed.json()["idempotency_replayed"],
            "same_job_returned": replayed.json()["job_id"] == accepted.json()["job_id"],
            "conflict_status": conflict.status_code,
            "conflict_code": conflict.json().get("code"),
            "cancel_status": cancel.status_code,
            "cancel_job_id_preserved": cancel.json().get("job_id") == accepted.json()["job_id"],
            "java_process_exit_before_cleanup": java_process.poll(),
            "api_keys_persisted": False,
            "scope": "local_two_process_smoke_not_production_sla",
        }
        expected = [
            evidence["gateway_health_status"] == 200,
            evidence["gateway_health"] == "UP",
            evidence["unauthorized_status"] == 401,
            evidence["unauthorized_code"] == "authentication_required",
            evidence["submission_status"] == 202,
            evidence["public_location_rewritten"],
            evidence["request_id_preserved"],
            evidence["job_status"] == "succeeded",
            evidence["runtime_status"] == "completed",
            evidence["event_replay_verified"],
            evidence["idempotency_replay_status"] == 202,
            evidence["idempotency_replayed"],
            evidence["same_job_returned"],
            evidence["conflict_status"] == 409,
            evidence["conflict_code"] == "idempotency_conflict",
            evidence["cancel_status"] == 200,
            evidence["cancel_job_id_preserved"],
            evidence["java_process_exit_before_cleanup"] is None,
        ]
        if not all(expected):
            raise AssertionError(evidence)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(
            json.dumps(evidence, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        print(json.dumps(evidence, ensure_ascii=False, sort_keys=True))
        return 0
    finally:
        if java_process is not None and java_process.poll() is None:
            java_process.terminate()
            try:
                java_process.wait(timeout=10.0)
            except subprocess.TimeoutExpired:
                java_process.kill()
                java_process.wait(timeout=5.0)
        uvicorn_server.should_exit = True
        uvicorn_thread.join(timeout=10.0)
        if uvicorn_thread.is_alive():
            raise RuntimeError("Uvicorn runtime did not stop cleanly")


if __name__ == "__main__":
    raise SystemExit(main())
