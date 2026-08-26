# AI职业代理 MCP Server

这是职业代理的本地 STDIO MCP 适配器，让 Codex 可以原生发现和调用岗位、企业研究、技能缺口、任务队列和草稿工具。

## 权限边界

- MCP进程只访问职业中心SQLite，不监听网络端口。
- 所有MCP内部写入固定记录为 `codex`，模型不能伪装成 `user`。
- 不提供真实投递、真实消息发送、草稿批准、任意Shell、任意文件读取、原始SQL或通用DOM点击。
- 研究证据必须提供HTTP/HTTPS来源链接。
- 研究证据区分已核实事实、外部说法、模型推断和未知，并保存来源等级、摘录、哈希与引用号。
- 工作项领取返回一次性 `claimToken`；续租、产物、完成和失败必须绑定同一令牌。
- 工作项不能“空完成”：必须先存在同类型结构化产物或已经完成对应岗位详情/要求账本更新；岗位分析会写回权威评分，且只接受真实、同作用域的证据ID。
- 投递能力仅生成本地草稿，`liveExternalWritesEnabled` 始终为 `false`。

## 安装

```powershell
work\.venv\Scripts\python.exe -m pip install -e apps\desktop_reply_agent
work\.venv\Scripts\python.exe -m pip install -e "apps\career_agent_mcp[dev]"
```

MCP/API只依赖轻量职业核心；Tkinter、OCR、Playwright和模型SDK位于可选 `desktop` extra，不会被无界面安装连带拉取。

## 直接运行

STDIO MCP进程由Codex启动，通常不需要手工运行：

```powershell
work\.venv\Scripts\career-agent-mcp.exe
```

如需使用另一份职业数据库，可以通过Codex项目配置传入：

```toml
[mcp_servers.ai_career_agent.env]
CAREER_AGENT_DATABASE = "C:/absolute/path/career_center.sqlite3"
```

## Codex项目级配置

本项目使用 `.codex/config.toml`，只影响受信任的当前项目，不修改用户全局配置。配置后重启Codex或新开任务，再通过MCP工具列表确认 `ai_career_agent` 已连接。

当前 65 个显式工具分为：

- 只读：状态、职业画像、求职策略、岗位、统一岗位决策档案、企业研究计划与证据、要求账本、技能缺口、投递准备度、草稿、任务和产物。
- 本地审计写入：任务入队/领取/续租/完成/失败/取消、有来源岗位详情、研究证据、要求同步、结构化产物、投递草稿、确定性工作流推进和一致性数据库备份。

其中31个覆盖资料、简历、面试、学习与Offer工作区：Codex可按用户授权读取脱敏文档片段、创建候选人证据草稿、创建待核对简历修订、生成AI对演题库/示范答案/评分/报告、读取增量学习简报、提交学习任务草稿，并为Offer草稿批量添加有真实片段来源的未复核声明。常见带标签姓名、联系方式、密钥和本地路径不会进入相关MCP投影；Codex不能确认证据、批准简历、冒充真人用户回答、激活/完成学习计划，也不能复核、决议或确认Offer。

文档与学习工具优先使用指纹协议：`source_documents_get_context` 接受 `if_none_match`，`learning_get_brief` 接受整体及分区已知指纹；内容未变化时返回 `notModified`，避免Codex反复加载整份Office/PDF、完整JD或面试记录。

候选人和Offer文档允许模型在无可靠事实时提交空数组并记录为 `no_grounded_facts`。提案的授权检查、来源校验、整批草稿与分析记录在同一事务中，任何一条失败都会全部回滚。

`workflow_get_portfolio_plan` 和 `workflow_seed_portfolio_next` 允许Codex在没有岗位ID时从本地岗位池选取一项最接近投递、且仍能安全推进的工作。已有同岗位同类型活跃任务会跳过；已投递岗位不会重开，HR沟通只由真实新消息触发，组合规划不越过批准或真实外发权限门。能识别且不符合画像用工类型偏好的岗位进入人工门（例如仅接受全职时不会自动推进实习）；城市仍只是软偏好。

规则评分只作为界面基线，不会跳过Codex深度岗位分析。`job_analysis` 必须提交绑定当前画像、JD、要求、证据、评分设置和申请阶段的结构化产物；服务端按用户五项权重及人工优先级权重重算总分。企业研究按公司跨兄弟岗位去重，任务期间只允许 `discovered` 与 `researching` 的内部阶段变化。

`jobs_get_decision_dossier` 是首选的单岗位只读决策入口：它分开返回投递价值、结论可信度和执行阶段，并附带候选人证据、要求映射、公司研究分级、风险、缺失项、准备度和稳定语义指纹。它不会创建任务、草稿、浏览器动作或外部消息。

`jobs_record_details` 只接受已有岗位ID以及JD、职责、来源URL/标题、采集时间和来源类型，不接受公司名、岗位名或其他身份字段。保存后旧要求、旧分析和旧批准会按版本边界失效。

投递草稿与批准同时绑定草稿正文、岗位/JD和候选人画像；任一变化都会自动使旧批准失效。

真实平台写入仍由未来独立的审批令牌、幂等键、页面身份预检、限频和停止开关控制，不属于本MCP的权限。

`career_get_status` 还会返回企业招聘管道与快照隔离箱的脱敏汇总计数。MCP 不读取隔离快照正文，不暴露候选人姓名、消息、账号或浏览器资料目录身份，也不提供绕过桌面显式绑定流程的任意数据库写入口。
