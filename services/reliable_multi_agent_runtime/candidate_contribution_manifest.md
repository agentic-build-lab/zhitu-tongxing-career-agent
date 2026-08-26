# Candidate contribution manifest

## Current declaration

- `artifact_status`: `implemented_by_codex_assistance_pending_candidate_review`
- `candidate_contribution_confirmed`: `false`
- `candidate_authorship_claimed`: `false`
- `resume_use_authorized`: `false`
- `production_or_customer_use_claimed`: `false`

截至 2026-08-03，本切片由 Codex 在用户授权的本地项目范围内辅助生成并运行自动化验证。当前没有证据可以确认候选人本人已经设计、编写、调试、维护或解释这些模块，因此不得把本项目直接写成候选人的既有成果。

## Assistance boundary

| Area | Current contributor record | Candidate confirmation |
| --- | --- | --- |
| architecture and invariants | Codex-assisted implementation | pending |
| Python source | Codex-assisted implementation | pending |
| SQLite schema and transaction rules | Codex-assisted implementation | pending |
| tests and fault scenarios | Codex-assisted implementation | pending |
| README/fact sheet/validation docs | Codex-assisted implementation | pending |
| production deployment | not performed | not applicable |
| enterprise integration | not performed | not applicable |
| local bounded synthetic load test | Codex-assisted 1/10/50/100-client run; not production high-concurrency evidence | pending |
| provider circuit breaker and retry budget | Codex-assisted local state machine and fault tests; not production failover | pending |
| local metrics, trace redaction, health endpoints, and deployment | Codex-assisted Windows tests plus Docker container, Prometheus/Grafana/OTel Compose, and temporary kind apply/rollout/rollback evidence; not production operations | pending |
| optional LangGraph StateGraph, SQLite checkpoint and HITL resume | Codex-assisted Windows/WSL2 local evidence; not production shared persistence | pending |
| optional authenticated REST/async job API | Codex-assisted Windows/WSL2 tests and local TCP/Uvicorn smoke; not production IAM, distributed queue, or SLA | pending |

## Candidate self-review checkpoint

- `candidate_reported_manual_run`: `true`
- `run_timestamp`: `2026-08-03T13:50:53.3852042+00:00`
- `result_sha256`: `f70aec5c996d5c6804e5fd42066bff174799ce0122dcbdeca4c68649d709e847`
- `result`: `completed / 1 record / 1 effect / 7 events / revision 7 / replay verified`
- `technical_explanation`: `pending`
- `candidate_contribution_confirmed`: `false`
- `resume_use_authorized`: `false`

该检查点证明候选人报告已在本人 PowerShell 中运行本地演示，并且落盘结果可重放；它尚不证明候选人能够解释架构、独立修改代码、承担原始设计责任或将该项目用于简历。

## Candidate review checklist

候选人需要在没有活动 Codex 会话的情况下完成并保留证据：

- [ ] 能从状态为空开始画出七类事件及 revision 变化。
- [ ] 能解释为什么 research branch 只读、为什么最后只合并一次。
- [ ] 能说明 SQLite 本地事务边界与分布式 exactly-once 的差别。
- [ ] 能复现一个 CAS 冲突并解释失败写者如何安全重试。
- [ ] 能说明 idempotency key 更换载荷为何必须拒绝。
- [ ] 能复现 timeout/cancel 且证明没有部分 finding 落库。
- [ ] 能说明 approval 绑定哪些字段，以及状态变化为什么使其失效。
- [ ] 能删除 checkpoint 后根据 event stream 编写或修复恢复逻辑练习。
- [ ] 能独立新增一个只读能力或一个 fault-injection case。
- [ ] 能解释 `max_in_flight`、有限等待队列、快速拒绝、deadline 与协作式取消的边界，并独立复跑原始 JSON 基准。
- [ ] 能说明为什么本机单进程 SQLite 合成负载不能外推为生产 SLA、高并发或分布式容量。
- [ ] 能解释 CLOSED/OPEN/HALF_OPEN、单探针、retry budget、永久错误与可重试错误，并独立增加一个恢复失败测试。
- [ ] 能解释 metrics bucket、trace 关联与秘密脱敏，独立复跑容器和临时 kind 验证，并说明单机验证为什么不等于生产部署。
- [ ] 能独立运行 LangGraph 两阶段 CLI，解释 `thread_id`、`interrupt()` 节点重跑、`Command(resume=...)` 和本地权限真值的边界。
- [ ] 能证明错误 approval_id 默认拒绝，并说明 SQLite checkpointer 为什么不等于生产级多实例恢复。
- [ ] 能独立运行 API smoke，解释鉴权、幂等键、有限队列、`429`、协作取消、deadline、lifespan 清理，以及 API job 库与 runtime event 库分离的原因。
- [ ] 已确认个人贡献、协作边界、可复现结果和简历使用范围。

## Future confirmation record

以下区域必须由候选人本人填写；Codex 不得代填：

- `candidate_review_date`:
- `candidate_owned_decisions`:
- `candidate_authored_changes`:
- `candidate_debugging_evidence`:
- `candidate_reproduced_command_and_result`:
- `allowed_resume_wording`:
- `allowed_usage_scopes`:
- `candidate_confirmation`:
