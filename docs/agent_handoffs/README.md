# 三套产品长期优化任务入口

本目录保存三份可直接粘贴到新 Codex 任务中的自包含提示词。当前主任务可以继续处理跨产品架构；需要并行或长时间深挖某一产品时，再为该产品单独开任务。

- [AI 求职者系统长期优化提示词](candidate_workspace_optimization_prompt.md)
- [AI 招聘者系统长期优化提示词](recruiter_workspace_optimization_prompt.md)
- [AI 自动化客服系统长期优化提示词](customer_service_workspace_optimization_prompt.md)

三份提示词共同遵守：

1. 先读取 `AGENTS.md`、`config/product_boundaries.json` 和 `docs/three_product_modularization.md`。
2. 先做只读状态审计，再报告当前事实、历史事实、未知项和第一批修改，然后直接继续实现。
3. 不从零重写，不用 README 或旧输出代替真实源码、状态模型、测试和配置。
4. 三个产品可以共享中立基础设施，但数据库、账号、浏览器资料、外写账本、业务策略和租户权限必须隔离。
5. 保持 `scripts/products/` 下稳定启动入口不变，避免桌面快捷方式失效。

最后核验：2026-08-18。
