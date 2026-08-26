from __future__ import annotations

import asyncio
import sys
import tempfile
from pathlib import Path
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient


SERVICE_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SERVICE_ROOT / "src"))

from reliable_multi_agent_runtime import (  # noqa: E402
    DeterministicFakeProvider,
    ReliableMultiAgentRuntime,
    WorkflowStatus,
)
from reliable_multi_agent_runtime.api_adapter import (  # noqa: E402
    ApiAdapterConfig,
    SQLiteApiJobStore,
    create_app,
)


API_KEY = "local_test_api_key_1234567890"


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def build_app(
    root: Path,
    *,
    provider: DeterministicFakeProvider | None = None,
    worker_count: int = 2,
    queue_capacity: int = 4,
):
    runtime = ReliableMultiAgentRuntime(
        root / "runtime.sqlite", provider=provider
    )
    app = create_app(
        runtime,
        ApiAdapterConfig(
            api_key=API_KEY,
            job_database_path=root / "api_jobs.sqlite",
            worker_count=worker_count,
            queue_capacity=queue_capacity,
            shutdown_timeout_seconds=2.0,
        ),
    )
    return app, runtime


def submission(task_id: str, query: str = "event_sourcing") -> dict[str, Any]:
    return {
        "task_id": task_id,
        "goal": "prove an authenticated bounded async API",
        "queries": [query],
        "fixture_key": task_id,
        "timeout_seconds": 1.5,
    }


def headers(idempotency_key: str | None = None) -> dict[str, str]:
    result = {"X-API-Key": API_KEY}
    if idempotency_key is not None:
        result["Idempotency-Key"] = idempotency_key
    return result


async def wait_for_status(
    client: AsyncClient,
    job_id: str,
    expected: set[str],
    timeout_seconds: float = 3.0,
) -> dict[str, Any]:
    deadline = asyncio.get_running_loop().time() + timeout_seconds
    while True:
        response = await client.get(
            f"/v1/jobs/{job_id}", headers=headers()
        )
        assert response.status_code == 200
        body = response.json()
        if body["status"] in expected:
            return body
        if asyncio.get_running_loop().time() >= deadline:
            raise AssertionError(f"job did not reach {expected}: {body}")
        await asyncio.sleep(0.01)


@pytest.mark.anyio
async def test_auth_validation_and_problem_contract() -> None:
    with tempfile.TemporaryDirectory() as temporary_directory:
        app, _ = build_app(Path(temporary_directory))
        async with app.router.lifespan_context(app):
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                unauthorized = await client.get("/v1/jobs/missing")
                assert unauthorized.status_code == 401
                assert unauthorized.headers["content-type"].startswith(
                    "application/problem+json"
                )
                assert unauthorized.json()["code"] == "authentication_required"
                assert unauthorized.headers["x-request-id"]

                invalid = await client.post(
                    "/v1/workflows",
                    headers=headers("validation_key_001"),
                    json={"task_id": "bad id", "goal": "", "queries": []},
                )
                assert invalid.status_code == 422
                assert invalid.json()["code"] == "request_validation_failed"
                assert len(invalid.json()["errors"]) >= 3

                openapi = await client.get(
                    "/v1/openapi.json", headers=headers()
                )
                assert openapi.status_code == 200
                assert "/v1/workflows" in openapi.json()["paths"]
                assert "APIKeyHeader" in openapi.json()["components"][
                    "securitySchemes"
                ]


@pytest.mark.anyio
async def test_prometheus_metrics_cover_http_and_queue_state() -> None:
    with tempfile.TemporaryDirectory() as temporary_directory:
        app, _ = build_app(Path(temporary_directory))
        async with app.router.lifespan_context(app):
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                assert (await client.get("/healthz")).status_code == 200
                metrics = await client.get("/metrics")

        assert metrics.status_code == 200
        assert metrics.headers["content-type"].startswith(
            "text/plain; version=0.0.4"
        )
        body = metrics.text
        assert "reliable_runtime_http_requests_total 1" in body
        assert "reliable_runtime_api_accepting 1" in body
        assert "reliable_runtime_api_queue_depth 0" in body
        assert "reliable_runtime_api_workers 2" in body
        assert "reliable_runtime_http_request_duration_seconds_count 1" in body


@pytest.mark.anyio
async def test_async_submission_polling_and_authoritative_replay() -> None:
    with tempfile.TemporaryDirectory() as temporary_directory:
        app, runtime = build_app(Path(temporary_directory))
        async with app.router.lifespan_context(app):
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                accepted = await client.post(
                    "/v1/workflows",
                    headers={
                        **headers("success_key_001"),
                        "X-Request-ID": "request-success-001",
                    },
                    json=submission("api_success_task"),
                )
                assert accepted.status_code == 202
                assert accepted.headers["location"].startswith("/v1/jobs/")
                assert accepted.headers["x-request-id"] == "request-success-001"
                job_id = accepted.json()["job_id"]

                completed = await wait_for_status(
                    client, job_id, {"succeeded"}
                )
                assert completed["result"]["runtime_status"] == "completed"
                assert completed["result"]["event_replay_verified"] is True
                verified = runtime.replay_and_verify("api_success_task")
                assert verified.status is WorkflowStatus.COMPLETED
                assert verified.revision == completed["result"]["runtime_revision"]

        assert app.state.async_workflow_queue.worker_tasks == []


@pytest.mark.anyio
async def test_idempotency_replay_and_payload_conflict() -> None:
    with tempfile.TemporaryDirectory() as temporary_directory:
        app, _ = build_app(Path(temporary_directory))
        async with app.router.lifespan_context(app):
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                request = submission("api_idempotent_task")
                first = await client.post(
                    "/v1/workflows",
                    headers=headers("idempotency_key_001"),
                    json=request,
                )
                replay = await client.post(
                    "/v1/workflows",
                    headers=headers("idempotency_key_001"),
                    json=request,
                )
                assert first.status_code == replay.status_code == 202
                assert first.json()["job_id"] == replay.json()["job_id"]
                assert replay.json()["idempotency_replayed"] is True

                changed = {**request, "goal": "different payload"}
                conflict = await client.post(
                    "/v1/workflows",
                    headers=headers("idempotency_key_001"),
                    json=changed,
                )
                assert conflict.status_code == 409
                assert conflict.json()["code"] == "idempotency_conflict"


@pytest.mark.anyio
async def test_bounded_queue_rejects_overload_with_retry_contract() -> None:
    provider = DeterministicFakeProvider(
        delays_seconds={"slow_one": 0.4, "slow_two": 0.4}
    )
    with tempfile.TemporaryDirectory() as temporary_directory:
        app, _ = build_app(
            Path(temporary_directory),
            provider=provider,
            worker_count=1,
            queue_capacity=1,
        )
        async with app.router.lifespan_context(app):
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                first = await client.post(
                    "/v1/workflows",
                    headers=headers("overload_key_001"),
                    json=submission("overload_task_one", "slow_one"),
                )
                first_job_id = first.json()["job_id"]
                await wait_for_status(client, first_job_id, {"running"})

                second = await client.post(
                    "/v1/workflows",
                    headers=headers("overload_key_002"),
                    json=submission("overload_task_two", "slow_two"),
                )
                assert second.status_code == 202

                third = await client.post(
                    "/v1/workflows",
                    headers=headers("overload_key_003"),
                    json=submission("overload_task_three"),
                )
                assert third.status_code == 429
                assert third.headers["retry-after"] == "1"
                assert third.json()["code"] == "queue_overloaded"

                await client.post(
                    f"/v1/jobs/{first_job_id}/cancel", headers=headers()
                )
                await client.post(
                    f"/v1/jobs/{second.json()['job_id']}/cancel", headers=headers()
                )


@pytest.mark.anyio
async def test_running_cancellation_is_cooperative_and_auditable() -> None:
    provider = DeterministicFakeProvider(delays_seconds={"slow": 0.4})
    with tempfile.TemporaryDirectory() as temporary_directory:
        app, runtime = build_app(Path(temporary_directory), provider=provider)
        async with app.router.lifespan_context(app):
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                accepted = await client.post(
                    "/v1/workflows",
                    headers=headers("cancel_key_001"),
                    json=submission("api_cancel_task", "slow"),
                )
                job_id = accepted.json()["job_id"]
                await wait_for_status(client, job_id, {"running"})
                cancellation = await client.post(
                    f"/v1/jobs/{job_id}/cancel", headers=headers()
                )
                assert cancellation.status_code == 200
                assert cancellation.json()["cancellation_requested"] is True
                cancelled = await wait_for_status(
                    client, job_id, {"cancelled"}
                )
                assert cancelled["error"]["code"] == "operator_cancelled"
                verified = runtime.replay_and_verify("api_cancel_task")
                assert verified.status is WorkflowStatus.CANCELLED
                assert runtime.store.count_effects("api_cancel_task") == 0


@pytest.mark.anyio
async def test_deadline_is_consistent_in_api_and_runtime_state() -> None:
    provider = DeterministicFakeProvider(delays_seconds={"slow": 0.4})
    with tempfile.TemporaryDirectory() as temporary_directory:
        app, runtime = build_app(Path(temporary_directory), provider=provider)
        async with app.router.lifespan_context(app):
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                request = submission("api_timeout_task", "slow")
                request["timeout_seconds"] = 0.05
                accepted = await client.post(
                    "/v1/workflows",
                    headers=headers("timeout_key_001"),
                    json=request,
                )
                timed_out = await wait_for_status(
                    client, accepted.json()["job_id"], {"timed_out"}
                )
                assert timed_out["error"]["code"] == "job_deadline_exceeded"
                verified = runtime.replay_and_verify("api_timeout_task")
                assert verified.status is WorkflowStatus.TIMED_OUT
                assert runtime.store.count_effects("api_timeout_task") == 0


@pytest.mark.anyio
async def test_restart_marks_orphaned_dispatch_fail_closed() -> None:
    with tempfile.TemporaryDirectory() as temporary_directory:
        root = Path(temporary_directory)
        persisted_store = SQLiteApiJobStore(root / "api_jobs.sqlite")
        orphaned, replayed = persisted_store.create_or_get(
            "orphaned_key_001", submission("orphaned_api_task")
        )
        assert replayed is False
        assert orphaned.status.value == "accepted"

        restarted_app, _ = build_app(root)
        async with restarted_app.router.lifespan_context(restarted_app):
            async with AsyncClient(
                transport=ASGITransport(app=restarted_app),
                base_url="http://test",
            ) as client:
                response = await client.get(
                    f"/v1/jobs/{orphaned.job_id}", headers=headers()
                )
                assert response.status_code == 200
                assert response.json()["status"] == "failed"
                assert response.json()["error"]["code"] == "process_restarted"


@pytest.mark.anyio
async def test_api_job_database_must_be_separate_from_runtime_truth() -> None:
    with tempfile.TemporaryDirectory() as temporary_directory:
        root = Path(temporary_directory)
        runtime = ReliableMultiAgentRuntime(root / "shared.sqlite")
        with pytest.raises(ValueError, match="must be separate"):
            create_app(
                runtime,
                ApiAdapterConfig(
                    api_key=API_KEY,
                    job_database_path=root / "shared.sqlite",
                ),
            )
