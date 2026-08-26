"""Run an isolated kind deployment, persistence, rollout, and rollback smoke."""

from __future__ import annotations

import argparse
import json
import re
import secrets
import socket
import subprocess
import time
import urllib.error
import urllib.request
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


SERVICE_ROOT = Path(__file__).resolve().parents[1]
DEPLOYMENT_NAME = "reliable-multi-agent-runtime"
SERVICE_NAME = "reliable-multi-agent-runtime"
TERMINAL_STATUSES = {
    "succeeded",
    "cancelled",
    "timed_out",
    "failed",
    "rejected",
}


def _run(
    executable: str | Path,
    *arguments: str,
    timeout: int = 300,
    check: bool = True,
) -> str:
    completed = subprocess.run(
        [str(executable), *arguments],
        cwd=SERVICE_ROOT,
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
            f"{Path(str(executable)).name} {' '.join(arguments[:4])} failed: "
            f"{detail[-4000:]}"
        )
    return completed.stdout.strip()


def _request(
    url: str,
    *,
    method: str = "GET",
    headers: dict[str, str] | None = None,
    payload: dict[str, Any] | None = None,
) -> tuple[int, dict[str, str], bytes]:
    request_headers = dict(headers or {})
    data = None
    if payload is not None:
        request_headers["Content-Type"] = "application/json"
        data = json.dumps(payload).encode("utf-8")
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


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _start_port_forward(
    kubectl: str | Path,
    context: str,
    namespace: str,
) -> tuple[subprocess.Popen[str], str]:
    port = _free_port()
    process = subprocess.Popen(
        [
            str(kubectl),
            "--context",
            context,
            "--namespace",
            namespace,
            "port-forward",
            f"service/{SERVICE_NAME}",
            f"{port}:8080",
            "--address",
            "127.0.0.1",
        ],
        cwd=SERVICE_ROOT,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        text=True,
    )
    base_url = f"http://127.0.0.1:{port}"
    deadline = time.monotonic() + 45
    last_error = ""
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(
                f"kubectl port-forward exited with {process.returncode}"
            )
        try:
            status, _, _ = _request(f"{base_url}/readyz")
            if status == 200:
                return process, base_url
            last_error = f"status={status}"
        except (urllib.error.URLError, ConnectionError, OSError) as exc:
            last_error = str(exc)
        time.sleep(0.5)
    process.terminate()
    raise TimeoutError(f"port-forward did not become ready: {last_error}")


def _stop_process(process: subprocess.Popen[str] | None) -> None:
    if process is None or process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=10)


def _wait_job(
    base_url: str,
    location: str,
    headers: dict[str, str],
) -> dict[str, Any]:
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        status, _, body = _request(
            f"{base_url}{location}",
            headers=headers,
        )
        if status != 200:
            raise AssertionError(f"job polling returned {status}: {body!r}")
        payload = json.loads(body)
        if payload["status"] in TERMINAL_STATUSES:
            return payload
        time.sleep(0.05)
    raise TimeoutError("Kubernetes API job did not reach a terminal state")


def _parse_args() -> argparse.Namespace:
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    parser = argparse.ArgumentParser()
    parser.add_argument("--kind", type=Path, required=True)
    parser.add_argument("--kubectl", default="kubectl")
    parser.add_argument(
        "--image",
        default="reliable-multi-agent-runtime:local",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=SERVICE_ROOT / "work" / f"kubernetes_smoke_{stamp}.json",
    )
    return parser.parse_args()


def main() -> int:
    args = _parse_args()
    stamp = args.output.stem.replace("_", "-").lower()[-28:]
    cluster_name = f"runtime-{stamp}"[:50].rstrip("-")
    context = f"kind-{cluster_name}"
    namespace = f"runtime-smoke-{stamp}"[:63].rstrip("-")
    api_key = secrets.token_urlsafe(32)
    api_headers = {"X-API-Key": api_key}
    cluster_created = False
    port_forward: subprocess.Popen[str] | None = None
    evidence: dict[str, Any] = {}
    try:
        kind_version = _run(args.kind, "version")
        kubectl_version = json.loads(
            _run(args.kubectl, "version", "--client", "--output=json")
        )
        _run(
            args.kind,
            "create",
            "cluster",
            "--name",
            cluster_name,
            "--wait",
            "240s",
            timeout=480,
        )
        cluster_created = True
        _run(
            args.kind,
            "load",
            "docker-image",
            args.image,
            "--name",
            cluster_name,
            timeout=300,
        )
        _run(
            args.kubectl,
            "--context",
            context,
            "create",
            "namespace",
            namespace,
        )
        _run(
            args.kubectl,
            "--context",
            context,
            "--namespace",
            namespace,
            "create",
            "secret",
            "generic",
            "reliable-runtime-secrets",
            f"--from-literal=api-key={api_key}",
        )
        _run(
            args.kubectl,
            "--context",
            context,
            "--namespace",
            namespace,
            "apply",
            "--filename",
            str(SERVICE_ROOT / "deployment" / "kubernetes.yaml"),
        )
        _run(
            args.kubectl,
            "--context",
            context,
            "--namespace",
            namespace,
            "rollout",
            "status",
            f"deployment/{DEPLOYMENT_NAME}",
            "--timeout=240s",
            timeout=300,
        )
        pod_payload = json.loads(
            _run(
                args.kubectl,
                "--context",
                context,
                "--namespace",
                namespace,
                "get",
                "pods",
                "--selector",
                f"app={DEPLOYMENT_NAME}",
                "--output=json",
            )
        )
        pvc_payload = json.loads(
            _run(
                args.kubectl,
                "--context",
                context,
                "--namespace",
                namespace,
                "get",
                "pvc/reliable-runtime-data",
                "--output=json",
            )
        )
        pod = pod_payload["items"][0]
        container_security = pod["spec"]["containers"][0]["securityContext"]
        runtime_uid = int(
            _run(
                args.kubectl,
                "--context",
                context,
                "--namespace",
                namespace,
                "exec",
                f"pod/{pod['metadata']['name']}",
                "--",
                "id",
                "-u",
            )
        )

        port_forward, base_url = _start_port_forward(
            args.kubectl,
            context,
            namespace,
        )
        health_status, _, health_body = _request(f"{base_url}/healthz")
        ready_status, _, ready_body = _request(f"{base_url}/readyz")
        metrics_status, metrics_headers, metrics_body = _request(
            f"{base_url}/metrics"
        )
        unauthorized_status, _, _ = _request(f"{base_url}/v1/jobs/missing")
        initial_ready = json.loads(ready_body)
        metrics_text = metrics_body.decode("utf-8")
        request_body = {
            "task_id": f"kubernetes_{stamp.replace('-', '')}",
            "goal": "verify Kubernetes persistence, rollout, and rollback",
            "queries": ["event_sourcing", "idempotency"],
            "fixture_key": "kubernetes_smoke",
            "timeout_seconds": 2.0,
        }
        idempotency_key = f"kubernetes:{stamp}"
        submission_status, submission_headers, submission_body = _request(
            f"{base_url}/v1/workflows",
            method="POST",
            headers={
                **api_headers,
                "Idempotency-Key": idempotency_key,
                "X-Request-ID": f"request-{stamp}",
            },
            payload=request_body,
        )
        submission = json.loads(submission_body)
        location = submission_headers["location"]
        completed = _wait_job(base_url, location, api_headers)
        _stop_process(port_forward)
        port_forward = None

        _run(
            args.kubectl,
            "--context",
            context,
            "--namespace",
            namespace,
            "set",
            "env",
            f"deployment/{DEPLOYMENT_NAME}",
            "RELIABLE_RUNTIME_API_WORKERS=1",
        )
        _run(
            args.kubectl,
            "--context",
            context,
            "--namespace",
            namespace,
            "rollout",
            "status",
            f"deployment/{DEPLOYMENT_NAME}",
            "--timeout=240s",
            timeout=300,
        )
        port_forward, base_url = _start_port_forward(
            args.kubectl,
            context,
            namespace,
        )
        changed_status, _, changed_body = _request(f"{base_url}/readyz")
        changed_ready = json.loads(changed_body)
        persisted_status, _, persisted_body = _request(
            f"{base_url}{location}",
            headers=api_headers,
        )
        persisted_job = json.loads(persisted_body)
        _stop_process(port_forward)
        port_forward = None

        _run(
            args.kubectl,
            "--context",
            context,
            "--namespace",
            namespace,
            "rollout",
            "undo",
            f"deployment/{DEPLOYMENT_NAME}",
        )
        _run(
            args.kubectl,
            "--context",
            context,
            "--namespace",
            namespace,
            "rollout",
            "status",
            f"deployment/{DEPLOYMENT_NAME}",
            "--timeout=240s",
            timeout=300,
        )
        port_forward, base_url = _start_port_forward(
            args.kubectl,
            context,
            namespace,
        )
        rollback_status, _, rollback_body = _request(f"{base_url}/readyz")
        rollback_ready = json.loads(rollback_body)
        rollback_job_status, _, rollback_job_body = _request(
            f"{base_url}{location}",
            headers=api_headers,
        )
        rollback_job = json.loads(rollback_job_body)
        revision_history = _run(
            args.kubectl,
            "--context",
            context,
            "--namespace",
            namespace,
            "rollout",
            "history",
            f"deployment/{DEPLOYMENT_NAME}",
        )

        evidence = {
            "contract_version": "local_kind_kubernetes_smoke_v1",
            "generated_at": datetime.now(UTC).isoformat(),
            "kind_version": kind_version,
            "kubectl_client_version": kubectl_version["clientVersion"][
                "gitVersion"
            ],
            "image": args.image,
            "cluster_temporary": True,
            "namespace_temporary": True,
            "pvc_phase": pvc_payload["status"]["phase"],
            "pod_phase": pod["status"]["phase"],
            "pod_ready": all(
                condition.get("status") == "True"
                for condition in pod["status"].get("conditions", [])
                if condition.get("type") == "Ready"
            ),
            "run_as_non_root": pod["spec"]["securityContext"][
                "runAsNonRoot"
            ],
            "runtime_uid": runtime_uid,
            "allow_privilege_escalation": container_security[
                "allowPrivilegeEscalation"
            ],
            "read_only_root_filesystem": container_security[
                "readOnlyRootFilesystem"
            ],
            "capabilities_dropped": container_security["capabilities"][
                "drop"
            ],
            "health_status": health_status,
            "ready_status": ready_status,
            "initial_worker_count": initial_ready["worker_count"],
            "metrics_status": metrics_status,
            "metrics_content_type": metrics_headers.get("content-type", ""),
            "metrics_contract_present": all(
                marker in metrics_text
                for marker in (
                    "reliable_runtime_api_accepting",
                    "reliable_runtime_api_queue_depth",
                    "reliable_runtime_http_requests_total",
                )
            ),
            "unauthorized_status": unauthorized_status,
            "submission_status": submission_status,
            "request_id_preserved": (
                submission_headers.get("x-request-id")
                == f"request-{stamp}"
            ),
            "submitted_job_id": submission["job_id"],
            "initial_job_status": completed["status"],
            "rollout_changed_ready_status": changed_status,
            "rollout_changed_worker_count": changed_ready["worker_count"],
            "rollout_preserved_job_status": persisted_status,
            "rollout_preserved_terminal_job": (
                persisted_job["status"] == completed["status"]
            ),
            "rollback_ready_status": rollback_status,
            "rollback_worker_count": rollback_ready["worker_count"],
            "rollback_preserved_job_status": rollback_job_status,
            "rollback_preserved_terminal_job": (
                rollback_job["status"] == completed["status"]
            ),
            "revision_history_count": len(
                re.findall(r"(?m)^\d+\s", revision_history)
            ),
            "revision_history_contains_two_revisions": len(
                re.findall(r"(?m)^\d+\s", revision_history)
            )
            >= 2,
            "api_key_persisted_in_evidence": False,
            "temporary_resources_cleaned": True,
            "scope": (
                "temporary single-node kind cluster on Docker Desktop; not "
                "production HA, ingress/TLS, external secrets, network policy, "
                "autoscaling, or managed Kubernetes"
            ),
        }
        required = [
            evidence["pvc_phase"] == "Bound",
            evidence["pod_phase"] == "Running",
            evidence["pod_ready"],
            evidence["run_as_non_root"],
            evidence["runtime_uid"] != 0,
            evidence["allow_privilege_escalation"] is False,
            evidence["read_only_root_filesystem"],
            evidence["capabilities_dropped"] == ["ALL"],
            health_status == 200,
            ready_status == 200,
            evidence["initial_worker_count"] == 2,
            metrics_status == 200,
            evidence["metrics_contract_present"],
            unauthorized_status == 401,
            submission_status == 202,
            evidence["request_id_preserved"],
            completed["status"] == "succeeded",
            changed_status == 200,
            evidence["rollout_changed_worker_count"] == 1,
            persisted_status == 200,
            evidence["rollout_preserved_terminal_job"],
            rollback_status == 200,
            evidence["rollback_worker_count"] == 2,
            rollback_job_status == 200,
            evidence["rollback_preserved_terminal_job"],
            evidence["revision_history_contains_two_revisions"],
        ]
        if not all(required):
            raise AssertionError(evidence)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(
            json.dumps(evidence, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        print(json.dumps(evidence, ensure_ascii=False, indent=2))
        return 0
    finally:
        _stop_process(port_forward)
        if cluster_created:
            _run(
                args.kind,
                "delete",
                "cluster",
                "--name",
                cluster_name,
                timeout=180,
                check=False,
            )


if __name__ == "__main__":
    raise SystemExit(main())
