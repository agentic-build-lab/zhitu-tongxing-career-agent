# Candidate contribution gate

当前代码与文档由 Codex 协助生成，状态为 `implemented_evidence`，不是候选人已经确认的个人经历。

候选人至少需要完成以下复现后才能申请进入 `candidate_confirmed`：

1. 独立运行测试和固定评测；
2. 增加一条规则并解释其误报/漏报权衡；
3. 解释一次 ACL/版本拦截与一次 provider 故障后的状态；
4. 验证哈希审计链和并发幂等测试；
5. 明确本人修改、理解和负责的模块；
6. 单独确认允许公开的指标与用途。

未经上述确认，`resumeAuthorized=false`。
