# REST/async API boundary

## Purpose and ownership

This optional FastAPI layer turns the synchronous reliability kernel into an
authenticated asynchronous job API. It owns HTTP transport, admission,
request validation, job polling, cancellation, and process lifecycle. It does
not replace the authoritative runtime: workflow revisions, events, approval
binding, tool policy, idempotent effects, and deterministic replay remain in
`ReliableMultiAgentRuntime`.

The API job database and runtime event database must be different SQLite
files. The former records dispatch state; the latter is the workflow truth.
An accidental shared path fails during application construction.

## Install and run

Install the optional boundary without changing core dependencies:

```powershell
python -m pip install -e ".[api]"
```

Set an explicit secret and separate storage paths. No API key is embedded in
source or written to the smoke evidence.

```powershell
$env:RELIABLE_RUNTIME_API_KEY='<at-least-16-random-characters>'
$env:RELIABLE_RUNTIME_DATABASE='work/runtime.sqlite'
$env:RELIABLE_RUNTIME_API_JOB_DATABASE='work/api_jobs.sqlite'
$env:RELIABLE_RUNTIME_API_WORKERS='2'
$env:RELIABLE_RUNTIME_API_QUEUE_CAPACITY='16'
uvicorn reliable_multi_agent_runtime.api_server:create_application `
  --factory --host 127.0.0.1 --port 8000
```

`RELIABLE_RUNTIME_API_SHUTDOWN_TIMEOUT_SECONDS` defaults to `5`. Numeric
configuration rejects non-positive values. The API key is required and must
contain at least 16 characters.

## Contract

| Method and path | Authentication | Result |
| --- | --- | --- |
| `GET /healthz` | public | process liveness |
| `GET /readyz` | public | admission state, queue depth/capacity, workers, active/peak jobs |
| `GET /metrics` | public | Prometheus text for bounded HTTP and queue telemetry; no request body, API key, task ID, or job ID labels |
| `GET /v1/openapi.json` | `X-API-Key` | protected OpenAPI schema with API-key security scheme |
| `POST /v1/workflows` | `X-API-Key`, `Idempotency-Key` | `202`, durable job record, `Location` header |
| `GET /v1/jobs/{job_id}` | `X-API-Key` | current job state/result/error |
| `POST /v1/jobs/{job_id}/cancel` | `X-API-Key` | cooperative cancellation request |

Submission is strict: unknown JSON fields are rejected; task IDs, query
counts/lengths, deadlines, and idempotency-key syntax are bounded. All errors
use `application/problem+json` with a stable machine code and request ID.
Invalid or missing credentials return `401` without revealing protected job
existence.

## Async and overload behavior

- A finite `asyncio.Queue` and fixed worker count bound accepted work.
- Blocking SQLite/provider operations run through `asyncio.to_thread`, keeping
  the ASGI event loop available.
- Queue saturation returns `429`, `Retry-After: 1`, and a persisted rejected
  job instead of unbounded waiting.
- Reusing an idempotency key with identical payload returns the same job;
  changing the payload returns `409`.
- API timeout or operator cancellation is also written to the runtime event
  truth, so API state and replayed workflow state agree.
- On restart, accepted/running dispatch records are marked failed with
  `process_restarted`. The service does not silently duplicate work whose
  in-memory dispatch state was lost.
- Lifespan shutdown stops admission, waits for queued work, signals cooperative
  cancellation on timeout, and joins workers.

## Reproduction

Run application-level async tests:

```powershell
python -m pytest -q -W error
```

Run a real local TCP/Uvicorn smoke:

```powershell
python scripts/run_api_smoke.py --output work/api_smoke_20260803.json
```

The retained smoke checks liveness/readiness, failed authentication, `202`
submission, request-ID propagation, polling to completion, authoritative event
replay, and same-job idempotency replay.

## Evidence boundary

This proves a local single-process REST/async boundary on Windows and test
compatibility in WSL2 Linux. It is not evidence of production IAM, TLS, a
distributed broker, multi-instance lease recovery, remote exactly-once side
effects, sustained capacity, Kubernetes operation, or an SLA. SQLite remains
a deliberate local evidence choice; production scale-out requires a shared
job store/broker, worker leases, reconciliation, observability deployment, and
failure injection across process and network boundaries.
