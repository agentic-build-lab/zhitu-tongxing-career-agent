# Architecture and invariants

## 1. Scope

该内核只解决一个有限问题：在没有在线模型和外部系统的情况下，提供可复现的多角色编排、事件状态、并发冲突、幂等副作用、审批失效、超时取消和确定性回放证据。

非目标包括真实 LLM 推理、分布式调度、消息队列、Kubernetes、跨区域容灾、企业身份系统和生产 SLO。

## 2. Capability boundaries

| Role | Allowed | Forbidden |
| --- | --- | --- |
| planner | 将目标分解为 typed steps | 查询 provider、调用工具、自批审批、作最终审核 |
| researcher | 读取本地 fixture，形成带 citation 的 finding | 修改 state、运行工具、写外部副作用 |
| executor | 校验白名单工具参数，提交工具调用 | 给自己的敏感调用授权、越过 event store 写 workflow state |
| reviewer | 读取持久化工件，输出 typed decision | 执行工具、改写 plan/finding/result |

角色消息通过 `AgentMessage` 进入状态；每条消息有 role、capability、kind、read-only 标志和逻辑序号。角色类之间不互相调用，只有 runtime 负责调度。

## 3. State transition and persistence

每次有效状态变化生成一个 revision：

```text
command(expected_revision)
  -> BEGIN IMMEDIATE
  -> read checkpoint
  -> compare expected_revision
  -> pure reduce(previous_state, event)
  -> append hash-linked event
  -> CAS update checkpoint
  -> COMMIT
```

事件哈希覆盖 `task_id + revision + event_type + canonical payload + previous_hash`。回放按 revision 重新计算链、调用同一个 reducer，并与 checkpoint JSON/hash 比较。时间戳不进入 reducer，因此不会改变回放结果。

## 4. Optimistic revision / CAS

调用方必须携带它读取时看到的 `expected_revision`。SQLite 的 `BEGIN IMMEDIATE` 序列化本地写事务；后到的写者读到新 revision 后得到 `RevisionConflict`。checkpoint 更新还包含 `WHERE task_id = ? AND revision = ?` 作为第二层 CAS 检查。

当前证据仅覆盖单机 SQLite 和两个竞争写者，不外推为高并发或分布式一致性结论。

## 5. Read-only parallel branches

研究分支只获得 query、本地 provider 和 cooperative cancellation token，不持有 SQLite 写连接。所有 future 完成后，runtime 按稳定的 `branch_id` 排序，最后只追加一个 `research_merged` 事件。

若整体 timeout：

1. cancellation token 被设置；
2. 未完成 future 被取消并等待退出；
3. 不合并任何部分 finding；
4. 只写入 `workflow_timed_out` 终态事件。

调用方 cancellation 同样写入 `workflow_cancelled`，原因进入审计状态。

## 6. Idempotent effect boundary

`tool_effects` 的主键是 `(task_id, idempotency_key)`：

- 已存在且 tool/arguments hash 相同：返回原 execution/result，不新增 event 或副作用。
- 已存在但载荷不同：抛出 `IdempotencyKeyReuse`。
- 不存在：在一个 SQLite 事务内执行本地工具，写 effect、event 和 checkpoint。

这能证明附带本地 SQLite 工具不会因相同键重试而重复写入。对外部 HTTP API 或分布式队列，需要 inbox/outbox、provider-side idempotency 和 crash recovery；本切片没有实现，也不作此声明。

## 7. Human approval invalidation

审批分为 `requested -> approved -> consumed`，也可能变为 `stale`。

请求绑定：

- `approval_id`
- tool name
- canonical arguments hash
- idempotency key
- request revision

授权事件把 approval 绑定到授权后的精确 revision。只有紧接着、载荷完全相同的敏感工具调用可以消费它。任何其他状态事件都会使 requested/approved approval 变为 `stale`。因此旧授权不能漂移到新状态或新参数。

## 8. Failure evidence

自动化测试注入并断言：

- 两个并发 CAS 写者；
- 相同 idempotency key 的重复敏感副作用；
- 慢 provider 导致 timeout；
- 进程对象重建后的 event replay；
- 授权后 state change 导致旧审批失效；
- 调用方主动 cancellation；
- planner -> researcher -> executor -> reviewer 完整本地流。

## 9. Bounded local admission

The capacity slice is intentionally outside the workflow reducer. A
`BoundedWorkflowExecutor` owns a fixed set of worker threads and a finite
`queue.Queue`:

```text
non-blocking submit
  -> queue has room: admitted with submission deadline
  -> queue full: immediate rejected result
  -> worker starts: current/peak in-flight counters
  -> cooperative checkpoint: deadline or caller cancellation
  -> structured terminal result and backpressure counters
```

The deadline includes queue wait. Expired or cancelled queued work never starts.
Running Python code is not forcibly pre-empted; the operation must call context
checkpoints and pass the shared cancellation token to cooperative capabilities.

The load runner sends fixed client-arrival waves of 1, 10, 50, and 100 against
this boundary and records every result. It uses one CPython process, one local
SQLite database, deterministic fixtures, and no network. This architecture does
not establish a production SLA, multi-process safety, distributed backpressure,
or customer-workload capacity.
