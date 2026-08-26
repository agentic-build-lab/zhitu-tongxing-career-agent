# Reliable multi-agent runtime

这是一个可独立运行、核心仅使用 Python 标准库和 SQLite 的“多智能体可靠性内核”最小切片。它用确定性本地 fake provider 证明状态、并发与安全控制，不依赖 Codex、OpenAI API、其他付费模型或网络服务。可选的 LangGraph 适配层用于证明真实主流框架编排、持久化中断与恢复能力；未安装该 extra 时，核心路径仍可独立运行。

当前证据状态：`implemented_by_codex_assistance_pending_candidate_review`

这表示代码和自动化验证已经存在，但尚未成为候选人可用于简历的个人事实。候选人仍需逐模块理解、亲自复现、修改并确认自己的贡献边界。

## 已实现边界

- `planner`：只做目标分解，生成带负责人和完成信号的计划；不能研究、执行或批准工具。
- `researcher`：只读查询本地固定知识库；多个分支可并行，合并顺序由 `branch_id` 决定，不取决于线程完成顺序。
- `executor`：只能执行显式白名单中的本地工具；敏感工具不能自行批准。
- `reviewer`：只读检查计划、研究和执行工件，输出明确的通过/拒绝原因；不能修改工件。
- typed `AgentMessage`、`PlanStep`、`ResearchFinding`、`ToolCall`、`ApprovalState` 和 `WorkflowState` 契约。
- SQLite 追加事件日志、哈希链和最新 checkpoint；同一个纯 reducer 同时服务在线写入和离线 replay。
- `expected_revision` + SQLite `BEGIN IMMEDIATE` + checkpoint 条件更新组成乐观 CAS。
- 任务级 `idempotency_key`；相同键和相同载荷返回原结果，不再次执行；相同键换载荷会被拒绝。
- 并行只读研究分支、协作式取消、整体超时，超时不写入部分研究结果。
- 敏感工具人工审批绑定到工具名、参数哈希、幂等键和精确 revision；状态发生其他变化后旧审批自动变为 `stale`。
- 敏感示例副作用与 effect 记录、事件、checkpoint 在同一个本地 SQLite 事务中提交。
- 可选 LangGraph `StateGraph` 适配层使用官方 SQLite checkpointer 和稳定 `thread_id`；`interrupt()` 前不做写入，恢复后仍由本地 revision、approval、allow-list 和幂等边界决定是否执行。
- LangGraph checkpoint 与本地事件真值使用两个 SQLite 文件；框架只负责编排游标，不能授权工具或覆盖本地状态。
- 可选 FastAPI 边界提供 API-key 鉴权、严格请求契约、请求 ID、problem JSON、持久化 job、有限异步队列、固定 worker、`429` 过载、轮询、取消、deadline 和幂等重放。
- API dispatch SQLite 与 runtime event SQLite 强制分离；API 超时/取消同步写入 runtime 真值，进程重启后遗失的内存派发状态默认失败关闭。

## 快速运行

在本目录执行：

```powershell
$env:PYTHONPATH='src'
python -m unittest discover -s tests -v
```

运行完整本地演示：

```powershell
$env:PYTHONPATH='src'
python -m reliable_multi_agent_runtime demo --db work/demo.sqlite --task-id demo_001
```

重启进程后验证事件回放与 checkpoint 一致：

```powershell
$env:PYTHONPATH='src'
python -m reliable_multi_agent_runtime verify --db work/demo.sqlite --task-id demo_001
```

也可以采用可编辑安装：

```powershell
python -m pip install -e .
reliable-multi-agent-runtime demo --db work/demo.sqlite --task-id demo_001
```

安装可选 LangGraph 适配层：

```powershell
python -m pip install -e ".[langgraph]"
```

安装并运行可选 REST/async API：

```powershell
python -m pip install -e ".[api]"
$env:RELIABLE_RUNTIME_API_KEY='<at-least-16-random-characters>'
$env:RELIABLE_RUNTIME_DATABASE='work/runtime.sqlite'
$env:RELIABLE_RUNTIME_API_JOB_DATABASE='work/api_jobs.sqlite'
uvicorn reliable_multi_agent_runtime.api_server:create_application `
  --factory --host 127.0.0.1 --port 8000
```

完整接口、环境变量、错误和过载契约见
[REST/async API boundary](docs/rest_async_api.md)。

真实 HITL 演示分为两个独立命令。第一步只运行到持久化中断，并输出绑定到确切工具载荷的 `approval_id`，不会产生敏感副作用：

```powershell
reliable-multi-agent-runtime langgraph-start `
  --db work/langgraph_runtime.sqlite `
  --checkpoint-db work/langgraph_checkpoint.sqlite `
  --task-id langgraph_demo_001
```

操作者检查输出后，再用原 `task-id` 和 `approval-id` 显式恢复；也可把 `approve` 改为 `reject`：

```powershell
reliable-multi-agent-runtime langgraph-resume `
  --db work/langgraph_runtime.sqlite `
  --checkpoint-db work/langgraph_checkpoint.sqlite `
  --task-id langgraph_demo_001 `
  --approval-id approval_from_start_output `
  --decision approve
```

## 代码结构

```text
src/reliable_multi_agent_runtime/
  contracts.py      typed role/message/state contracts
  capabilities.py   planner/researcher/executor/reviewer boundaries
  tools.py          local allow-listed tools
  reducer.py        pure deterministic event reducer
  event_store.py    SQLite event log, checkpoint, CAS, idempotency
  runtime.py        orchestration, parallel branches, timeout/cancel
  langgraph_adapter.py optional StateGraph, SQLite checkpoint, interrupt/resume
  api_adapter.py    optional authenticated bounded async job API
  api_server.py     environment-driven Uvicorn application factory
  provider_resilience.py optional circuit breaker and retry budget
  observability.py local metrics, trace redaction, readiness and health HTTP
  bounded_executor.py fixed workers, finite queue, deadline/backpressure
  load_runner.py    fixed-step local synthetic load and raw JSON
  cli.py            local demo/show/verify/load-test commands
tests/
  test_runtime.py   concurrency, failure and replay evidence
  test_provider_resilience.py breaker, retry, deadline and recovery evidence
  test_observability.py metrics, trace and health/readiness evidence
  test_bounded_executor.py admission, overload, deadline/cancel evidence
  test_langgraph_adapter.py durable HITL, restart, binding, fail-closed evidence
  test_api_adapter.py auth, async queue, overload, cancel, timeout, replay evidence
  test_api_server.py environment secret and separate-store factory evidence
scripts/
  run_api_smoke.py real local TCP/Uvicorn end-to-end evidence
  verify_load_evidence.py immutable snapshot and summary consistency
  verify_deployment_assets.py deployment specification static gate
docs/
  architecture.md   invariants, transitions and trade-offs
  provider_resilience.md local provider reliability boundary
  observability_and_deployment.md local/static evidence and NOT_RUN gates
  rest_async_api.md authenticated API contract and production boundary
```

## 明确不声称

- 未生产部署，未接入企业客户，也未连接真实业务系统。
- 未完成高并发、分布式数据库或跨服务压测；当前 CAS 测试仅验证两个并发写者发生一次提交、一次冲突。
- 本地事务只能证明所附 SQLite 工具的 exactly-once 边界，不代表任意外部 API、消息队列或分布式副作用 exactly-once。
- fake provider 证明的是编排和可靠性控制，不证明真实大模型的回答质量。
- LangGraph SQLite checkpointer 适合本地工作流证据，不等于生产级分布式持久化；生产候选方案仍需 PostgreSQL/Redis 等共享后端与独立故障演练。
- 本地 FastAPI/SQLite 异步 job 边界不等于生产 IAM、TLS、分布式消息队列、多实例 lease 恢复、远程副作用 exactly-once 或生产 SLA。
- 自动化测试通过不等于候选人已经掌握、亲自完成或获准写入简历。

详见 [project_fact_sheet.md](project_fact_sheet.md)、[candidate_contribution_manifest.md](candidate_contribution_manifest.md) 和 [validation_report.md](validation_report.md)。

## 本机容量与过载保护

`BoundedWorkflowExecutor` 使用固定工作线程和有限等待队列；队列满时
立即返回结构化 `rejected`，deadline 从提交时开始计算并包含排队时间，
取消与运行中 deadline 采用协作式检查。它不会强制中断任意 Python 代码。

固定并发台阶 `1/10/50/100` 的可复跑本机合成负载：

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

该命令保存逐任务原始 JSON。它只说明本机单进程、单 SQLite 文件、确定性
fixture 下的短时合成结果，不是生产 SLA、分布式容量或“支持生产高并发”的
证明。命令与结果契约可复跑，但高台阶的接收/拒绝精确计数会随线程调度变化。

## Provider 熔断与重试边界

可选的 `ProviderResilienceGuard` 为 researcher provider 增加 CLOSED/OPEN/HALF_OPEN、单个恢复探针、错误分类、最大尝试次数、总重试预算、deadline/cancel 和结构化 metrics。默认不启用，因此不会改变既有本地流程。详见 [provider resilience](docs/provider_resilience.md)。这是单进程本地控制，不是生产 provider failover、分布式 breaker 或可用性 SLA。

## 可观测性与部署边界

本地实现提供线程安全 metrics、Prometheus text、带 correlation/task/run ID 的 JSONL trace、秘密字段递归脱敏，以及 `/healthz`、`/readyz`、`/metrics`。Windows 全套 41 项测试通过，运行时取消发布竞态已修复并连续 10 次定向复验。Docker 镜像已真实构建；强化容器验证覆盖数值非 root 用户、只读根文件系统、持久化和幂等回放；本地 Compose 已联通 Prometheus 3.13.0、Grafana 13.1.0 和 OpenTelemetry Collector 0.153.0；临时 kind 0.32.0 集群完成 PVC、Secret、上线、任务持久化、滚动变更和回滚验证。以上仍只是单机本地证据，不是生产监控、云部署、HA、TLS、生产 IAM 或 SLA。详见 [observability and deployment](docs/observability_and_deployment.md)。
