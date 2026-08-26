"""Static verification for deployment artifacts when Docker is unavailable."""

from __future__ import annotations

import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def main() -> int:
    dockerfile = (ROOT / "deployment/Dockerfile").read_text(encoding="utf-8")
    compose = (ROOT / "deployment/compose.yaml").read_text(encoding="utf-8")
    kubernetes = (ROOT / "deployment/kubernetes.yaml").read_text(encoding="utf-8")
    observability_compose = (
        ROOT / "deployment/observability.compose.yaml"
    ).read_text(encoding="utf-8")
    prometheus = (
        ROOT / "deployment/observability/prometheus.yml"
    ).read_text(encoding="utf-8")
    grafana = (
        ROOT / "deployment/observability/grafana-datasources.yml"
    ).read_text(encoding="utf-8")
    otel = (
        ROOT / "deployment/observability/otel-collector.yml"
    ).read_text(encoding="utf-8")
    combined = "\n".join(
        (
            dockerfile,
            compose,
            kubernetes,
            observability_compose,
            prometheus,
            grafana,
            otel,
        )
    ).lower()

    require("user 10001:10001" in dockerfile.lower(), "Dockerfile must use a numeric non-root user")
    require("healthcheck" in dockerfile.lower(), "Dockerfile healthcheck missing")
    require(".[api]" in dockerfile, "Dockerfile must install the REST API extra")
    require("api_server:create_application" in dockerfile, "Dockerfile must start the REST API factory")
    require("--factory" in dockerfile, "Uvicorn application factory flag missing")
    require("read_only: true" in compose, "compose read-only root filesystem missing")
    require("no-new-privileges:true" in compose, "compose privilege restriction missing")
    require("RELIABLE_RUNTIME_API_KEY" in compose, "compose API key injection missing")
    require("set RELIABLE_RUNTIME_API_KEY" in compose, "compose must fail closed without an API key")
    require("runAsNonRoot: true" in kubernetes, "Kubernetes runAsNonRoot missing")
    require("runAsUser: 10001" in kubernetes, "Kubernetes numeric runAsUser missing")
    require("runAsGroup: 10001" in kubernetes, "Kubernetes numeric runAsGroup missing")
    require("fsGroup: 10001" in kubernetes, "Kubernetes persistent-volume group missing")
    require("readOnlyRootFilesystem: true" in kubernetes, "Kubernetes read-only root missing")
    require("path: /readyz" in kubernetes, "Kubernetes readiness probe missing")
    require("path: /healthz" in kubernetes, "Kubernetes liveness probe missing")
    require("drop: [\"ALL\"]" in kubernetes, "Kubernetes capability drop missing")
    require("secretKeyRef:" in kubernetes, "Kubernetes Secret reference missing")
    require("name: reliable-runtime-secrets" in kubernetes, "Kubernetes Secret name missing")
    require("prom/prometheus:v3.13.0" in observability_compose, "Prometheus image must be pinned")
    require("grafana/grafana:13.1.0" in observability_compose, "Grafana image must be pinned")
    require("opentelemetry-collector-contrib:0.153.0" in observability_compose, "OTel image must be pinned")
    require("reliable_runtime:8080" in prometheus, "Prometheus runtime scrape target missing")
    require("http://prometheus:9090" in grafana, "Grafana Prometheus datasource missing")
    require("health_check:" in otel, "OTel health extension missing")
    require("reliable_runtime:8080" in otel, "OTel runtime scrape target missing")
    for forbidden in ("sk-", "password:", "authorization:", "bearer "):
        require(forbidden not in combined, f"possible hard-coded secret marker: {forbidden}")

    result = {
        "verified": True,
        "verification_kind": "static_api_and_observability_contract_only",
        "docker_build": "NOT_EVALUATED_BY_STATIC_GATE",
        "container_smoke": "NOT_EVALUATED_BY_STATIC_GATE",
        "linux_smoke": "NOT_EVALUATED_BY_STATIC_GATE",
        "kubernetes_apply": "NOT_EVALUATED_BY_STATIC_GATE",
        "files": [
            "deployment/Dockerfile",
            "deployment/compose.yaml",
            "deployment/kubernetes.yaml",
            "deployment/observability.compose.yaml",
            "deployment/observability/prometheus.yml",
            "deployment/observability/grafana-datasources.yml",
            "deployment/observability/otel-collector.yml",
        ],
        "boundary": "This command verifies source contracts only; runtime outcomes are recorded by the dedicated container, observability, and kind smoke reports.",
    }
    print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
