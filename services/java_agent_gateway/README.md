# Java agent gateway

This is a bounded Spring Boot control gateway for the Python
`reliable_multi_agent_runtime` REST/async service. It is intentionally not a
second workflow truth store.

## Responsibilities

- Authenticate callers with a gateway-specific API key.
- Forward a separate upstream API key without logging either secret.
- Preserve request IDs and idempotency keys across the Java/Python boundary.
- Coalesce identical concurrent submissions that use the same idempotency key.
- Reject a concurrent key/payload conflict locally.
- Bound all upstream calls with a fair semaphore and fail fast with `429`.
- Apply per-call timeout and bounded retries only while preserving the same
  idempotency key.
- Pass through upstream job, conflict, overload, cancellation, and problem
  contracts; expose Spring Actuator health/metrics.
- Rewrite the Python job `Location` to the public Java polling route so callers
  do not bypass the gateway boundary.

Python remains authoritative for durable jobs, workflow events, approvals,
effects, cancellation, timeout, and replay. The Java in-flight map only
coalesces concurrent requests; it is not durable and cannot replace upstream
idempotency.

## Run

Requires Java 21 and Maven 3.6.3+.

```powershell
$env:JAVA_AGENT_GATEWAY_API_KEY='<random-inbound-key-at-least-16-chars>'
$env:RELIABLE_RUNTIME_API_KEY='<python-runtime-key>'
$env:AGENT_RUNTIME_BASE_URL='http://127.0.0.1:8000'
mvn test
mvn package
mvn spring-boot:run
```

Submit through Java:

```text
POST /v1/agent-jobs
X-API-Key: <java-gateway-key>
Idempotency-Key: <stable-business-key>
X-Request-ID: <correlation-id>
```

Polling and cancellation use `/v1/agent-jobs/{jobId}` and
`/v1/agent-jobs/{jobId}/cancel`.

Run the real Spring Boot to FastAPI smoke after packaging:

```powershell
python scripts/run_cross_language_smoke.py --output work/cross_language_smoke.json
```

The runner chooses unused local ports, generates ephemeral independent API
keys, retains machine-readable evidence under `work/`, and stops only the two
processes it started.

## Evidence boundary

This service can prove a local Java 21/Spring Boot HTTP integration, JDK
`HttpClient` IO, bounded concurrency, collections, timeout, retry, and
idempotency propagation after its tests and a real two-process smoke pass. It
does not prove Spring Cloud, JVM tuning, production traffic, distributed
leases, a durable Java queue, or candidate mastery. Those claims remain
unsupported unless separately implemented and reproduced by the candidate.
