# Publishing Content Governance Agent

这是一个只使用合成数据、默认禁止真实发布的出版内容治理参考项目。它把规则检查、来源检索、离线模型适配器、人工签发和审计链拆成独立阶段，而不是把一次模型调用包装成 Agent。

## 运行

```powershell
Set-Location services/publishing_content_governance_agent
python -m pytest -q
$env:PYTHONPATH='src'
python -m publishing_content_governance_agent --fixture fixtures/eval_cases.json --output work/evaluation.json
```

核心状态：`draft -> rule_scanned -> retrieved -> model_reviewed -> human_review -> publish_ready/rejected`。`publish_ready` 只是本地签发状态；项目没有外部发布适配器。

已覆盖：许可元数据、ACL、版本和删除门禁；引用；规则与 provider 分离；provider 故障不破坏状态；人工签发；幂等与并发；哈希审计链；固定数据集上的误报/漏报评测。

未覆盖：真实出版社内容、方正客户数据、生产部署、Spring Cloud/JVM 调优、真实 LLM、商业结果和候选人本人能力确认。
