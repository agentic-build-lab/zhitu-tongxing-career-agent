# Project fact sheet

## Evidence state

- `artifact_status`: `implemented_by_codex_assistance_pending_candidate_review`
- `automated_validation_status`: `41_cases_windows_plus_docker_observability_and_kind_runtime_passed_2026_08_03`
- `resume_claim_status`: `not_authorized`
- `candidate_fact_status`: `not_confirmed`
- `runtime_dependency`: `core_python_standard_library_and_sqlite_optional_langgraph_and_api_extras`

市场需求可以决定补证据方向，但不能倒推候选人的历史。本文件记录当前工件实际存在什么；它不确认候选人的个人贡献。

## Bounded problem

为 Agent 应用岗位补一个“不是机械调用 API”的可靠性证据切片：把角色能力边界、状态持久化、并发冲突、幂等、人工审批、超时取消和重启回放放进一个可独立执行的本地内核。

## Implemented artifacts

| Capability | Artifact | Current evidence |
| --- | --- | --- |
| typed contracts | `contracts.py` | dataclass + enum + canonical JSON/hash |
| role boundaries | `capabilities.py` | planner/researcher/executor/reviewer 四类隔离能力 |
| local provider substitute | `DeterministicFakeProvider` | 固定 fixture、延迟注入、协作取消，无网络依赖 |
| event state | `reducer.py`, `event_store.py` | append-only event、hash chain、checkpoint、纯 reducer replay |
| CAS | `append_event` | expected revision、immediate transaction、conditional checkpoint update |
| idempotency | `execute_idempotent_tool` | task-scoped key、payload mismatch rejection、deduplicated result |
| parallel read | `research_parallel` | read-only futures、稳定顺序单次合并 |
| timeout/cancel | `research_parallel`, `CancellationToken` | 终态事件、无部分结果合并 |
| human gate | approval events + sensitive tool guard | 绑定 payload/revision，状态变化后 stale |
| deterministic replay | `replay_and_verify` | 重算事件哈希和 state，与 checkpoint 比较 |
| optional LangGraph orchestration | `langgraph_adapter.py` | StateGraph、SQLite checkpointer、interrupt/Command 恢复；本地 runtime 仍为权限与事件真值 |
| optional REST/async boundary | `api_adapter.py`, `api_server.py` | API-key、problem JSON、持久化 job、有限队列、固定 worker、轮询/取消/deadline、幂等重放、生命周期清理 |
| real local HTTP smoke | `scripts/run_api_smoke.py` | TCP/Uvicorn 上的鉴权、202、轮询、事件回放和同 job 幂等重放 |
| bounded admission | `BoundedWorkflowExecutor` | 固定 `max_in_flight`、有限等待队列、队列满快速拒绝、提交 deadline、协作式 cancel |
| backpressure evidence | `stats_snapshot` | 在途/排队当前值与峰值、接收、拒绝、超时、取消、错误、SQLite lock 计数 |
| local load runner | `load-test`, `load_runner.py` | 固定 1/10/50/100 客户端并发台阶，逐任务原始 JSON 与可复跑命令 |
| provider resilience | `provider_resilience.py` | CLOSED/OPEN/HALF_OPEN、单探针、错误分类、有界重试、deadline/cancel 与 metrics snapshot |
| local observability | `observability.py` | thread-safe metrics、JSONL correlation trace、递归秘密脱敏、health/readiness/metrics HTTP |
| deployment and observability | `deployment/`, `scripts/run_*_smoke.py` | Docker build、强化容器、Prometheus/Grafana/OTel Compose、临时 kind apply/rollout/rollback 均真实运行通过 |

## Reproduced validation in the Codex session

- Python: Windows `3.12.13`; WSL2 Linux `3.14.4`
- Unit tests: current `41/41 PASS` on Windows; prior 40-case Windows/WSL2 matrix retained; focused cancellation race case passed 10 consecutive runs
- Local CLI demo: `7` events, `1` effect, `1` demo record, replayed revision `7`
- External network/model calls during core execution: none

Linux/core evidence: `outputs/reliable_multi_agent_linux_validation_2026_08_03.md`.
LangGraph dual-platform evidence:
`outputs/reliable_multi_agent_langgraph_validation_2026_08_03.md`.
REST/async dual-platform and real HTTP evidence:
`outputs/reliable_multi_agent_rest_async_validation_2026_08_03.md`.
Final local evidence additionally includes a hardened Linux container and a
temporary single-node kind lifecycle. It is not cloud/production Kubernetes,
production Linux operations, monitoring operations, an SLA, or candidate mastery.

## Local capacity and overload evidence

- Immutable raw JSON: `work/local_capacity_benchmark_local_capacity_evidence_20260802_20260802T121731166121Z_p41176.json`
- SHA-256: `c8ec7543a7988923a2950ad0c828d860aa0468952069b55a5b7272102f704015`
- Latest-run alias at validation time: `work/local_capacity_benchmark_2026_08_02.json`
- Configuration: one CPython process, one local SQLite file, `max_in_flight=8`, `max_waiting_queue=16`, `100` submissions per step, fixed client-concurrency steps `1/10/50/100`
- Aggregate observed outcomes: `248` success, `152` overload rejection, `0` timeout, `0` cancel, `0` error, `0` SQLite lock error, `248/248` replay verification pass
- At client concurrency `50`, observed `32` success and `68` rejection; at `100`, observed `16` success and `84` rejection. This demonstrates finite admission and fast overload rejection in this run, not production capacity.
- Raw JSON records environment, task count, all-result and admitted-only p50/p95/p99, throughput, success/rejection/timeout/error counts, SQLite lock errors, and event replay results.
- 命令与 JSON 契约可复跑；高台阶的接收/拒绝精确计数受 OS/Python 线程调度影响，是本次观测值，不是每次固定的期望值。
- `python scripts/verify_load_evidence.py` 已核对不可变快照 SHA-256、run instance、各台阶汇总、manifest、validation report、fact sheet 与 latest-run alias，一致性检查通过。

Clean re-run template from the service directory (new database per run):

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

Scope boundary: this is a short, local, single-process synthetic load on SQLite
and deterministic fixtures. It is not a production SLA, distributed benchmark,
customer workload, soak result, or evidence that the system “supports production
high concurrency.” The `timeout=0` benchmark count means this configuration did
not time out in this run; timeout behavior is separately covered by unittest.

详见 `validation_report.md`。这些数字只描述本地验证样例，不表示吞吐、生产稳定性或企业规模。

## Unsupported statements

在候选人完成复核和事实确认前，不得使用以下说法：

- “候选人独立设计/实现了该项目”；
- “在生产环境落地”或“服务企业客户”；
- “支持高并发”或任何未测 QPS/延迟/可用性数字；
- “实现分布式 exactly-once”；
- “证明真实 LLM 回答质量”；
- “实现生产级 provider 容灾、跨进程熔断或多区域 failover”；
- “已完成生产级 OpenTelemetry/Prometheus/Grafana 运维”或“已完成 Docker/Kubernetes 生产部署”；
- “已实现生产级 LangGraph 共享 checkpoint、多实例恢复或故障转移”；
- “已实现生产 IAM/TLS、分布式 job queue、多实例 lease 恢复或生产 API SLA”；
- “候选人已熟练掌握全部源码与故障处理”。

## Promotion gate

从当前状态进入候选人可确认事实，至少需要候选人本人：

1. 从干净环境独立运行测试和 CLI；
2. 逐模块解释数据流、事务边界、CAS、幂等、审批失效和回放；
3. 在不依赖 Codex 的情况下修改一个角色规则和一个失败测试；
4. 亲自调试至少一个注入故障并记录原因；
5. 确认哪些设计/代码是自己理解并维护的；
6. 对允许进入简历的措辞和使用范围作明确授权。
7. 独立完成一次 LangGraph interrupt/resume，并解释为什么中断前不能产生非幂等副作用。
8. 独立运行一次真实 Uvicorn smoke，解释 API job 状态与 runtime event 真值为什么必须分库，以及 `429`、幂等冲突、取消、deadline 和重启失败关闭的边界。
