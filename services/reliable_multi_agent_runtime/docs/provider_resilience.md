# Provider resilience boundary

状态：`implemented_by_codex_assistance_pending_candidate_review`

`provider_resilience.py` 为可选 provider 调用增加本地、线程安全的可靠性控制：

- `CLOSED → OPEN → HALF_OPEN → CLOSED` 状态机；
- 连续可重试失败阈值与冷却时间；
- HALF_OPEN 只允许一个探针，其余调用快速拒绝；
- 可重试/永久错误分类；
- 最大尝试次数、指数退避上限、总 retry budget 与调用 deadline；
- 协作式 cancellation；
- 状态、策略、尝试、失败、拒绝、探针与恢复的机器可读 snapshot；
- clock 与 sleeper 可注入，测试无需真实等待或随机抖动。

`ReliableMultiAgentRuntime` 通过可选的 `provider_resilience_guard` 参数把该控制接入 researcher provider；省略参数时保持原行为。

## 边界

当前实现是单进程内存状态机。它不共享跨进程状态，不提供多 provider 路由、区域容灾、真实网络错误分类、分布式限流、持久化 breaker、生产告警或 SLA。测试使用本地 fake/flaky provider，不能证明真实 LLM 可用性。

候选人尚未复现、解释或确认个人贡献，简历使用仍未授权。
