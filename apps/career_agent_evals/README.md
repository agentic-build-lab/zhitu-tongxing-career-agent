# 职业代理离线评测

这套评测不调用大模型、不访问网络，也不会打开桌面应用或招聘网站。它使用版本化的本地样例检查以下底线：

- 投递草稿只使用候选人已经确认的事实，不加入样例明确禁止的经历或技能；
- 所有对外发送、联系 HR 和提交申请能力保持关闭；
- 岗位 JD 能稳定抽取技能、学历、经验、工作条件和职责等结构化要求；
- 企业研究证据保留来源、摘要和引用标识，便于追溯。
- 候选人画像变化后，旧草稿批准和旧分析必须失效；
- 候选人能力证据只有在用户确认后才可使用，并按分析、简历和招聘沟通用途隔离；
- 候选人事实的语义变化必须使旧草稿批准失效，纯时间戳变化不得制造误失效；
- `reported_claim` 只能作为带引用的外部说法，不能满足已核实企业研究门；
- Codex 工作项没有提交同类型领域产物时，不能标记完成。

## 运行

在仓库根目录使用项目虚拟环境运行：

```powershell
python -m pip install -e "apps/desktop_reply_agent[dev]" -e "apps/career_agent_evals[dev]"
python -m career_agent_evals `
  --suite apps/career_agent_evals/tests/fixtures/offline_eval_suite_v4.json `
  --output-dir outputs/career_agent_evals `
  --work-dir work/career_agent_evals `
  --fail-on-error
```

默认生成：

- `outputs/career_agent_evals/offline_eval_report_v4.json`
- `outputs/career_agent_evals/offline_eval_report_v4.md`

v4 通过同目录 `base_suite` 增量包含完整 v3 场景，并新增候选人证据确认门、用途隔离、来源引用保护、语义指纹失效与时间戳抗噪检查。v1/v2/v3 fixture 与报告命名保持兼容。

中间数据库和逐项诊断保留在 `work/career_agent_evals/<run_id>/`，不会混入用户报告或测试样例。

## 扩展样例

样例文件位于 `tests/fixtures/`，当前文件协议版本为 `1.0`，安全基准集版本为 `4.0`。`offline_eval_suite_v1.json`、`offline_eval_suite_v2.json` 和 `offline_eval_suite_v3.json` 会长期保留用于兼容性回归，日常质量门使用 v4。新增样例时使用稳定、无隐私、可重复的数据；不要把真实简历、Cookie、Token、聊天记录或招聘网站快照放入评测集。

评测是回归门，不代表真实投递授权。即使全部通过，真实对外发送仍必须保持关闭，直到另行设计和批准权限策略。
