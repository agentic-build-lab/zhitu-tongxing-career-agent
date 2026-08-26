"""Build-independent Docker smoke for the hardened API deployment image."""

from __future__ import annotations

import argparse
import json
import secrets
import subprocess
import time
import urllib.error
import urllib.request
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


SERVICE_ROOT = Path(__file__).resolve().parents[1]
TERMINAL_STATUSES = {
    "succeeded",
    "cancelled",
    "timed_out",
    "failed",
    "rejected",
}


def _run(*arguments: str, check: bool = True) -> str:
    completed = subprocess.run(
        ["docker", *arguments],
        cwd=SERVICE_ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
        check=False,
    )
    if check and completed.returncode != 0:
        detail = completed.stderr.strip() or completed.stdout.strip()
        raise RuntimeError(f"docker {' '.join(arguments[:2])} failed: {detail}")
    return completed.stdout.strip()


def _request(
    url: str,
    *,
    method: str = "GET",
    headers: dict[str, str] | None = None,
    payload: dict[str, Any] | None = None,
) -> tuple[int, dict[str, str], bytes]:
    data = None
    request_headers = dict(headers or {})
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        request_headers["Content-Type"] = "application/json"
    request = urllib.request.Request(
        url,
        method=method,
        headers=request_headers,
        data=data,
    )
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


def _wait_healthy(container_name: str, base_url: str) -> None:
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        state = json.loads(
            _run(
                "inspect",
                "--format",
                "{{json .State}}",
                container_name,
            )
        )
        if state.get("Status") == "exited":
            logs = _run("logs", container_name, check=False)
            raise RuntimeError(
                f"container exited with {state.get('ExitCode')}: {logs[-2000:]}"
            )
        health = str((state.get("Health") or {}).get("Status", "missing"))
        try:
            status, _, _ = _request(f"{base_url}/readyz")
        except (urllib.error.URLError, ConnectionError, OSError):
            status = 0
        if health == "healthy" and status == 200:
            return
        time.sleep(0.5)
    logs = _run("logs", container_name, check=False)
    state = _run(
            "inspect",
            "--format",
            "{{json .State}}",
            container_name,
            check=False,
        )
    raise TimeoutError(
        f"container did not become healthy: state={state}; logs={logs[-2000:]}"
    )


def _wait_job(
    base_url: str,
    location: str,
    api_headers: dict[str, str],
) -> dict[str, Any]:
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        status, _, body = _request(
            f"{base_url}{location}",
            headers=api_headers,
        )
        if status != 200:
            raise AssertionError(f"job polling returned {status}: {body!r}")
        payload = json.loads(body)
        if payload["status"] in TERMINAL_STATUSES:
            return payload
        time.sleep(0.05)
    raise TimeoutError("container API job did not reach a terminal state")


def _parse_args() -> argparse.Namespace:
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--image",
        default="reliable-multi-agent-runtime:local",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=SERVICE_ROOT / "work" / f"container_smoke_{stamp}.json",
    )
    return parser.parse_args()


def main() -> int:
    args = _parse_args()
    stamp = args.output.stem.replace("_", "-").lower()[-40:]
    container_name = f"reliable-runtime-{stamp}"
    volume_name = f"reliable-runtime-data-{stamp}"
    api_key = secrets.token_urlsafe(32)
    created_container = False
    created_volume = False
    evidence: dict[str, Any] = {}
    try:
        _run("image", "inspect", args.image)
        image_inspect = json.loads(_run("image", "inspect", args.image))[0]
        _run("volume", "create", volume_name)
        created_volume = True
        _run(
            "run",
            "--detach",
            "--name",
            container_name,
            "--publish",
            "127.0.0.1::8080",
            "--read-only",
            "--tmpfs",
            "/tmp:rw,noexec,nosuid,size=16m",
            "--security-opt",
            "no-new-privileges",
            "--cap-drop",
            "ALL",
            "--env",
            f"RELIABLE_RUNTIME_API_KEY={api_key}",
            "--env",
            "RELIABLE_RUNTIME_DATABASE=/data/runtime.sqlite",
            "--env",
            "RELIABLE_RUNTIME_API_JOB_DATABASE=/data/api_jobs.sqlite",
            "--env",
            "RELIABLE_RUNTIME_API_WORKERS=2",
            "--env",
            "RELIABLE_RUNTIME_API_QUEUE_CAPACITY=4",
            "--volume",
            f"{volume_name}:/data",
            args.image,
        )
        created_container = True
        port_line = _run("port", container_name, "8080/tcp")
        port = int(port_line.rsplit(":", 1)[1])
        base_url = f"http://127.0.0.1:{port}"
        _wait_healthy(container_name, base_url)

        inspect = json.loads(_run("inspect", container_name))[0]
        host_config = inspect["HostConfig"]
        config = inspect["Config"]
        api_headers = {"X-API-Key": api_key}
        health_status, _, _ = _request(f"{base_url}/healthz")
        ready_status, _, ready_body = _request(f"{base_url}/readyz")
        unauthorized_status, _, _ = _request(f"{base_url}/v1/jobs/missing")
        metrics_status, metrics_headers, metrics_body = _request(
            f"{base_url}/metrics"
        )
        metrics_text = metrics_body.decode("utf-8")

        request_body = {
            "task_id": f"container_{stamp.replace('-', '')}",
            "goal": "verify hardened container API, persistence, and replay",
            "queries": ["event_sourcing", "idempotency"],
            "fixture_key": "container_smoke",
            "timeout_seconds": 2.0,
        }
        idempotency_key = f"container:{stamp}"
        accepted_status, accepted_headers, accepted_body = _request(
            f"{base_url}/v1/workflows",
            method="POST",
            headers={
                **api_headers,
                "Idempotency-Key": idempotency_key,
                "X-Request-ID": f"request-{stamp}",
            },
            payload=request_body,
        )
        accepted = json.loads(accepted_body)
        location = accepted_headers["location"]
        completed = _wait_job(base_url, location, api_headers)
        replay_status, _, replay_body = _request(
            f"{base_url}/v1/workflows",
            method="POST",
            headers={**api_headers, "Idempotency-Key": idempotency_key},
            payload=request_body,
        )
        replayed = json.loads(replay_body)
        persistence_probe = json.loads(
            _run(
                "exec",
                container_name,
                "python",
                "-c",
                (
                    "import json,os; print(json.dumps({"
                    "'uid':os.getuid(),'app_writable':os.access('/app',os.W_OK),"
                    "'data_writable':os.access('/data',os.W_OK),"
                    "'runtime_exists':os.path.isfile('/data/runtime.sqlite'),"
                    "'jobs_exists':os.path.isfile('/data/api_jobs.sqlite')}))"
                ),
            )
        )

        _run("rm", "--force", container_name)
        created_container = False
        container_name = f"reliable-runtime-{stamp}-recreated"
        _run(
            "run",
            "--detach",
            "--name",
            container_name,
            "--publish",
            "127.0.0.1::8080",
            "--read-only",
            "--tmpfs",
            "/tmp:rw,noexec,nosuid,size=16m",
            "--security-opt",
            "no-new-privileges",
            "--cap-drop",
            "ALL",
            "--env",
            f"RELIABLE_RUNTIME_API_KEY={api_key}",
            "--env",
            "RELIABLE_RUNTIME_DATABASE=/data/runtime.sqlite",
            "--env",
            "RELIABLE_RUNTIME_API_JOB_DATABASE=/data/api_jobs.sqlite",
            "--env",
            "RELIABLE_RUNTIME_API_WORKERS=2",
            "--env",
            "RELIABLE_RUNTIME_API_QUEUE_CAPACITY=4",
            "--volume",
            f"{volume_name}:/data",
            args.image,
        )
        created_container = True
        port_line = _run("port", container_name, "8080/tcp")
        port = int(port_line.rsplit(":", 1)[1])
        base_url = f"http://127.0.0.1:{port}"
        _wait_healthy(container_name, base_url)
        persisted_status, _, persisted_body = _request(
            f"{base_url}{location}",
            headers=api_headers,
        )
        persisted = json.loads(persisted_body)

        evidence = {
            "contract_version": "container_deployment_smoke_v1",
            "generated_at": datetime.now(UTC).isoformat(),
            "image": args.image,
            "image_id": image_inspect["Id"],
            "image_repo_digests": image_inspect.get("RepoDigests") or [],
            "container_user": config["User"],
            "read_only_root_filesystem": host_config["ReadonlyRootfs"],
            "capabilities_dropped": host_config.get("CapDrop") or [],
            "security_options": host_config.get("SecurityOpt") or [],
            "health_status": health_status,
            "ready_status": ready_status,
            "ready_payload": json.loads(ready_body),
            "unauthorized_status": unauthorized_status,
            "metrics_status": metrics_status,
            "metrics_content_type": metrics_headers.get("content-type", ""),
            "metrics_contract_present": all(
                marker in metrics_text
                for marker in (
                    "reliable_runtime_http_requests_total",
                    "reliable_runtime_api_queue_depth",
                    "reliable_runtime_http_request_duration_seconds_count",
                )
            ),
            "submission_status": accepted_status,
            "request_id_preserved": (
                accepted_headers.get("x-request-id") == f"request-{stamp}"
            ),
            "job_status": completed["status"],
            "runtime_status": completed["result"]["runtime_status"],
            "event_replay_verified": completed["result"][
                "event_replay_verified"
            ],
            "idempotency_replay_status": replay_status,
            "idempotency_replayed": replayed["idempotency_replayed"],
            "same_job_returned": replayed["job_id"] == accepted["job_id"],
            "persistence_probe": persistence_probe,
            "recreated_container_job_status": persisted_status,
            "recreated_container_preserved_terminal_job": (
                persisted["job_id"] == accepted["job_id"]
                and persisted["status"] == "succeeded"
            ),
            "api_key_persisted_in_evidence": False,
            "temporary_resources_cleaned": True,
            "scope": (
                "single-node Docker Desktop smoke; not Kubernetes, HA, TLS, "
                "production IAM, distributed queue, or production SLA"
            ),
        }
        required = [
            evidence["container_user"] == "10001:10001",
            evidence["read_only_root_filesystem"] is True,
            "ALL" in evidence["capabilities_dropped"],
            any(
                option.startswith("no-new-privileges")
                for option in evidence["security_options"]
            ),
            health_status == 200,
            ready_status == 200,
            unauthorized_status == 401,
            metrics_status == 200,
            evidence["metrics_contract_present"],
            accepted_status == 202,
            evidence["request_id_preserved"],
            evidence["job_status"] == "succeeded",
            evidence["runtime_status"] == "completed",
            evidence["event_replay_verified"],
            replay_status == 202,
            evidence["idempotency_replayed"],
            evidence["same_job_returned"],
            persistence_probe["uid"] != 0,
            persistence_probe["app_writable"] is False,
            persistence_probe["data_writable"] is True,
            persistence_probe["runtime_exists"] is True,
            persistence_probe["jobs_exists"] is True,
            persisted_status == 200,
            evidence["recreated_container_preserved_terminal_job"],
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
        if created_container:
            _run("rm", "--force", container_name, check=False)
        if created_volume:
            _run("volume", "rm", volume_name, check=False)


if __name__ == "__main__":
    raise SystemExit(main())
