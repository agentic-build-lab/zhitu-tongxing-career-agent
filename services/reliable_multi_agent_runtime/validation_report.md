# Validation report

## Status

- `artifact_status`: `implemented_by_codex_assistance_pending_candidate_review`
- `validation_date`: `2026-08-03`
- `environment`: Windows PowerShell/Python `3.12.13`, Docker Desktop Linux containers, temporary kind/Kubernetes `1.36.1`; prior WSL2 Linux/Python `3.14.4` host-process evidence retained
- `external_model_or_api_required`: `false`

## Unit test command

```powershell
python -m pytest -q -W error
```

Observed result: `41 passed` on Windows. The prior 40-case Windows/WSL2 matrix remains recorded; the new public metrics route is additionally covered by the final Linux container and kind runs.

The original 24 core tests also passed in WSL2 Linux. After a Linux-only
`ResourceWarning` exposed an unclosed `HTTPError` test response, the test was
fixed and the full Linux suite passed again with
`-W error::ResourceWarning`. The six LangGraph adapter cases and REST/async API
and environment-factory cases were then added. The current 41-case Windows
suite passed with warnings as errors. A cancellation publication race found
during the final rerun was fixed so the durable runtime terminal event is
committed before the API exposes terminal status; its focused case then passed
10 consecutive runs.
See `outputs/reliable_multi_agent_linux_validation_2026_08_03.md` and
`outputs/reliable_multi_agent_langgraph_validation_2026_08_03.md`, plus
`outputs/reliable_multi_agent_rest_async_validation_2026_08_03.md`.

| Test | Result | Evidence boundary |
| --- | --- | --- |
| concurrent compare-and-swap | PASS | two local threads produce one commit and one `RevisionConflict` |
| duplicate sensitive effect | PASS | one effect/event/demo row; retry returns stored result |
| research timeout | PASS | terminal timeout event, no partial findings |
| restart and replay | PASS | reconstructed state exactly equals persisted checkpoint |
| stale approval | PASS | unrelated state change invalidates old approval; no effect written |
| caller cancellation | PASS | cancellation reason persisted in terminal state |
| complete local role flow | PASS | planner/researcher/executor/reviewer artifacts reach reviewed completion |
| bounded in-flight limit | PASS | observed operation peak and executor peak never exceed `max_in_flight=2` |
| finite queue overload | PASS | one running + one queued; next submission returns immediate structured rejection |
| queued deadline and cancellation | PASS | expired/cancelled queued operations never start |
| cooperative running deadline | PASS | cooperative sleep observes deadline and returns `timed_out` |
| terminal replay completeness | PASS | completed, timed-out, and cancelled workflows retain contiguous replayable event streams |
| bounded retry succeeds | PASS | two injected transient failures, deterministic backoff, third attempt succeeds |
| circuit open/half-open recovery | PASS | threshold opens circuit; cooldown admits one successful recovery probe |
| concurrent half-open exclusion | PASS | only one probe runs; competing caller fails fast |
| permanent error classification | PASS | permanent failure is not retried and does not falsely open a closed circuit |
| retry budget and cancellation | PASS | delay beyond budget and pre-call cancellation stop execution |
| researcher provider integration | PASS | optional guard retries one injected provider failure; default path remains optional |
| concurrent metric consistency | PASS | 10 local threads produce exactly 10,000 counter increments |
| metrics exposition | PASS | gauge and cumulative histogram buckets render in Prometheus text format |
| trace correlation and redaction | PASS | correlation/task/run IDs persist; secret-like fields are redacted recursively |
| ready health surface | PASS | local `/healthz`, `/readyz`, and `/metrics` return expected content |
| not-ready surface | PASS | missing database returns structured HTTP 503 readiness result |
| LangGraph interrupt before effect | PASS | durable interrupt exists while sensitive effect/record counts remain zero |
| LangGraph restart and resume | PASS | new process resumes the same thread and local replay reaches revision 7 |
| operator rejection | PASS | rejection persists cancellation with zero sensitive effects |
| approval identity binding | PASS | wrong approval ID fails closed even when approved=true |
| node retry idempotency | PASS | retried execute node returns the same execution and writes one effect |
| checkpoint separation | PASS | adapter rejects one SQLite path for framework cursor and runtime truth |
| API auth/validation/problem contract | PASS | protected resources fail closed; strict payload and problem JSON are stable |
| async submission and replay | PASS | `202` job completes and authoritative event replay matches |
| API idempotency | PASS | identical replay returns same job; changed payload returns `409` |
| API bounded overload | PASS | finite queue returns persisted `429` and `Retry-After` |
| API cancellation consistency | PASS | API and runtime both cancel with zero sensitive effects |
| API deadline consistency | PASS | API and runtime both time out with zero sensitive effects |
| API restart behavior | PASS | orphaned in-memory dispatch is marked failed, not silently duplicated |
| API/runtime database separation | PASS | one SQLite path for dispatch and event truth is rejected |
| API environment secret | PASS | application factory fails without an explicit secret |
| API environment bounds | PASS | configured worker/queue bounds and separate stores are retained |
| public Prometheus API route | PASS | bounded HTTP/queue metrics are exposed without request, task, job, or secret labels |

## Real local HTTP smoke

```powershell
python scripts/run_api_smoke.py --output work/api_smoke_20260803.json
```

Observed result: local TCP/Uvicorn `PASS`; health/readiness `200`, protected
unauthenticated request `401`, authenticated submission `202`, request ID
preserved, job `succeeded`, runtime `completed`, event replay verified, and
same-key replay returned the same job. Raw evidence SHA-256:
`08ef5e811edc6e74cabee8f7bb92970d797dfd3180b1bc00dc99e42bf222c10a`.

## CLI demonstration

```powershell
$env:PYTHONPATH='src'
python -m reliable_multi_agent_runtime demo `
  --db work/demo_validation.sqlite `
  --task-id validation_demo_001
```

Observed summary:

- mode: `new_task_completed`
- event count: `7`
- effect count: `1`
- demo record count: `1`
- replay revision: `7`
- final status: `completed`
- approval status: `consumed`

## Local bounded load evidence

Observed command (run from this service directory):

```powershell
$env:PYTHONPATH='src'
python -m reliable_multi_agent_runtime load-test `
  --db work/local_capacity_benchmark_evidence_2026_08_02.sqlite `
  --output work/local_capacity_benchmark_2026_08_02.json `
  --run-id local_capacity_evidence_20260802 `
  --tasks-per-step 100 `
  --max-in-flight 8 `
  --max-waiting-queue 16 `
  --deadline-seconds 5 `
  --synthetic-work-ms 10
```

Immutable machine-readable evidence:
`work/local_capacity_benchmark_local_capacity_evidence_20260802_20260802T121731166121Z_p41176.json`.

- SHA-256: `c8ec7543a7988923a2950ad0c828d860aa0468952069b55a5b7272102f704015`
- Latest-run alias at validation time: `work/local_capacity_benchmark_2026_08_02.json`
- Observed run instance: `local_capacity_evidence_20260802_20260802T121731166121Z_p41176`
The JSON includes the environment, configuration, every task result, all-result
and admitted-only latency percentiles, overload counters, SQLite lock errors,
and replay outcomes.

| Client concurrency | Tasks | Success | Rejected | Timeout | Error | SQLite lock errors | Successful workflows/s | Admitted p50/p95/p99 ms | Replay pass |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- | ---: |
| 1 | 100 | 100 | 0 | 0 | 0 | 0 | 9.494 | 94.00 / 109.05 / 454.57 | 100 |
| 10 | 100 | 100 | 0 | 0 | 0 | 0 | 12.117 | 593.50 / 908.35 / 1265.16 | 100 |
| 50 | 100 | 32 | 68 | 0 | 0 | 0 | 14.206 | 836.50 / 1172.00 / 1183.04 | 32 |
| 100 | 100 | 16 | 84 | 0 | 0 | 0 | 13.289 | 773.50 / 1035.00 / 1157.40 | 16 |

Aggregate: `248` successful and replay-verified workflows, `152` fast
overload rejections, `0` timeouts, `0` execution errors, and `0` observed
SQLite lock errors. The 50/100-client rows deliberately show bounded rejection
instead of queue growth. Overall-result percentiles in the raw JSON include
near-zero-latency rejected submissions; admitted-only percentiles are shown
above to avoid hiding queue/run latency behind fast rejection.

The command and result contract are rerunnable. Exact admitted/rejected counts
at burst steps are observations, not deterministic expectations: OS/Python
thread scheduling changes how quickly workers drain the finite queue.

Snapshot integrity verification:

```powershell
python scripts/verify_load_evidence.py
```

Observed result: `verified=true`; immutable SHA-256, `run_instance_id`, fixed
steps, step-to-aggregate counts, manifest counts, latest-run alias, validation
report, and fact sheet all matched.

Evidence boundary: this is a short synthetic run in one CPython process on one
Windows host, using one local SQLite database and deterministic fixtures. It is
not a production SLA, high-concurrency production proof, distributed result,
customer workload, capacity promise, or soak test.

For a clean rerun, use a new SQLite path so historical rows do not change the
storage baseline:

```powershell
$benchmark_stamp = Get-Date -Format 'yyyyMMddTHHmmssfff'
$env:PYTHONPATH='src'
python -m reliable_multi_agent_runtime load-test `
  --db "work/local_capacity_${benchmark_stamp}.sqlite" `
  --output "work/local_capacity_${benchmark_stamp}.json" `
  --run-id "local_capacity_${benchmark_stamp}" `
  --tasks-per-step 100 `
  --max-in-flight 8 `
  --max-waiting-queue 16 `
  --deadline-seconds 5 `
  --synthetic-work-ms 10
```

## Not tested or not claimed

- One short synthetic load run exists; there is still no sustained/soak,
  production QPS/SLA, memory profile, distributed load, or chaos benchmark.
- No multi-process, multi-host, distributed database, queue, or remote tool effect.
- No production shared LangGraph checkpointer, multi-instance recovery, or failover.
- No production IAM/TLS, distributed job broker, multi-instance worker lease/reconciliation, or API SLA.
- No crash injected between a remote side effect and local acknowledgement.
- No real LLM quality, hallucination, retrieval relevance, token cost, or provider failover evaluation.
- Local hardened Docker, observability Compose, and single-node kind evidence now exists; there is still no cloud/managed Kubernetes, enterprise IAM, production monitoring/alerting, customer delivery, or incident response.
- Tests demonstrate the artifact behavior in this local environment; they do not confirm candidate authorship or mastery.

## Deployment asset static gate

Command: `python scripts/verify_deployment_assets.py`.

Observed result: static contract PASS for non-root container user, health checks, read-only root filesystem, no-new-privileges, Kubernetes liveness/readiness, dropped Linux capabilities, resource bounds, persistent data path, and common hard-coded secret markers.

Runtime results are now `docker_build=PASS`, `container_smoke=PASS`,
`local_observability_compose=PASS`, and
`temporary_kind_apply_rollout_rollback=PASS`. Evidence SHA-256 values are
`ad2313af0455cae7e936ef5b0ace8b096cffd05743bf85837e7dc5902b08b530`,
`e7080106a24a316981130b9f32b6544ad9e90e9558e35bfaa3ed1aaa6e91cde1`, and
`98d36031225aff9852f497c42e069735cfc7a501be2a32ff4008788f35df1036`.
These runs prove a reproducible local Linux-container path and a temporary
single-node Kubernetes lifecycle only; they do not prove production security,
cloud operations, high availability, monitoring operations, or an SLA.
