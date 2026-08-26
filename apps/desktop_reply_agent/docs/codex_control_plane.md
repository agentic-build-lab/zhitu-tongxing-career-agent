# Codex 优先控制层

## 目标

让 Codex 成为职业代理的可选高级推理与编排者，同时让独立系统在没有 Codex 时继续使用确定性分析、公开检索、DeepSeek、智谱或本地模型。桌面应用负责确定性执行、数据持久化、权限和审计；模型不直接操作 SQLite，也不在已有工具可用时退回 OCR、鼠标或剪贴板。

## 边界

```text
Codex / DeepSeek / 智谱 / 本地前端
        │
        ▼
career-agent 稳定 JSON CLI / career_agent_api
        │
        ├── 工作队列与租约
        ├── 候选人/岗位上下文包
        ├── 研究证据与结构化产物
        └── 操作者审计
                 │
                 ▼
       职业中心 SQLite 与浏览器预检队列
```

当前控制层允许读取、领取任务、记录证据、生成岗位分析、投递草稿、HR 回复草稿、面试准备和 Offer 分析。真实投递和真实发送仍由独立的外部写入权限门控制，不能通过控制层绕过。

## 控制入口

- `career-agent` JSON CLI：Codex 当前首选入口，适合一次性领取任务和写回结构化结果。
- `career_agent_api`：供本地前端、常驻执行器和现有 MCP 适配器复用的类型化 HTTP 入口。
- `career_agent_mcp`：项目级 STDIO MCP Server，让 Codex 原生发现职业代理工具；本地写工具固定操作者为 `codex`。
- `CareerAgentGateway`：应用层边界。HTTP 和 MCP 都调用它，不重复实现业务逻辑或直接读写 SQLite。

HTTP 服务只允许监听本机回环地址，除健康检查外要求 Bearer 访问令牌，不启用 CORS，也不暴露真实投递、真实发送或草稿批准接口。即使调用者获得本地 API 令牌，也只能读取数据、管理研究任务和生成草稿。

## 数据对象

- `codex_work_items`：可租约领取的工作队列。每次领取生成一次性 `claimToken`；续租、产物、完成和失败都必须携带该令牌并执行原子 CAS。旧执行器、过期租约和超过最大尝试次数的任务不能覆盖新结果。
- `codex_artifacts`：岗位分析、投递草稿、HR 回复、面试准备等结构化结果。工作项类型与产物类型必须一致；岗位分析会同步写入权威评分表，引用的证据必须真实存在且处于当前岗位/稳定公司身份作用域。公司显示名不构成共享作用域，缺少稳定身份时按岗位隔离。
- `codex_audit_events`：任务创建、领取、产物提交、完成和失败记录。
- `application_drafts`：Codex 提交的 `application_draft` 会同步到原有投递草稿表，供现有界面继续使用。

任务完成不是任意状态切换：产物型任务必须已有对应产物，岗位详情任务必须达到可分析质量，要求同步任务必须产生非空要求账本。工作流任务绑定领取时的全量状态指纹，并独立绑定画像、岗位/JD来源、要求账本、证据、评分设置和申请阶段。企业研究允许先记录本次证据并在 `discovered/researching` 间推进，再提交总结产物；进入投递或更晚阶段，以及画像、JD、要求或评分设置在执行期间变化时，均失败关闭。其他产物继续执行全量状态比较，旧执行器不能覆盖新状态。

界面中的规则评分只是快速基线。确定性工作流只有在绑定当前事实的 `job_analysis`
结构化产物已经提交并完成后才进入 `analysis_ready`。模型可以提供五项组件判断和叙述，
但 `scorecard`、及格线、极低淘汰线、门状态、扣分、硬冲突、原始加权分和有效综合分均由
服务端重新生成；模型声明 `gate_state=pass` 或把 `scorecard.minimum` 改为 0 都不会生效。
服务端保存原始加权分用于解释，并以扣除门槛惩罚后的有效综合分作为排序和自动化总分。

深度分析完成后还必须通过岗位价值与资格门，才能自动创建 `application_draft`：当前综合分低于 60、存在明确 `blocking_gaps`，或存在可信度不低于 70 的已核实重大负面风险时，工作流进入 `application_eligibility_review` 人工门，不创建草稿，也不把岗位自动淘汰。带有“未知、待确认、待核实”等表述的信息缺口不会直接触发淘汰。同一工作阶段内，组合规划以正式综合评估质量作为最强排序信号，再考虑用工类型、城市软偏好、人工优先级、薪资与来源完整度；1,000 分的阶段间隔仍保证 Offer 和面试准备优先于投前工作。

面试准备和Offer分析同样使用事实绑定，并以产物 `created_at` 对比最近的 `interview*`、`written_test*`、`offer*` 或阶段变更事件；仅编辑旧产物的 `updated_at` 不会伪装成新一轮准备，画像变化、二面/终面新增或Offer条款修订都会要求新产物。

草稿批准同时绑定正文哈希、岗位/JD、候选人事实、要求账本、当前有效研究、当前评估和评分策略。任一分析语义变化都会让旧批准失效；仅重复保存完全相同的事实或改变操作时间戳不会制造虚假的版本变化。

## 模型路由

- 独立基础能力：确定性岗位分析、要求聚合、学习计划、公开企业检索和平台执行不依赖 Codex。
- 可选高级推理者：`codex`，通过 MCP 领取工作并写回结果，可以增强企业研究、投递准备和 HR 回复推理。
- 独立开放式推理：`deepseek`、`zhipu` 或 `ollama`，不需要 OpenAI Key。
- 无人值守运行：独立控制器负责平台轮询与执行；Codex 可通过同一 MCP 契约增强调研和推理，但不需要把 OpenAI Key 接入系统，也不把 ChatGPT/Codex 登录态误当作 API 凭据。

## 关键命令

```powershell
career-agent --json codex status
career-agent --json codex seed-next-company
career-agent --json codex work next --actor codex
career-agent --json codex context --opportunity <id>
career-agent --json codex dossier <id>
career-agent --json codex work renew <work_id> --actor codex --claim-token <token>
career-agent --json codex artifact submit <work_id> --actor codex --claim-token <token> --type hr_reply_draft --content-json <json>
career-agent --json codex work complete <work_id> --actor codex --claim-token <token> --result-json <json>
career-agent --json codex workflow plan <opportunity_id>
career-agent --json codex workflow seed-next <opportunity_id>
career-agent --json codex workflow portfolio-plan --limit 20
career-agent --json codex workflow seed-portfolio-next --limit 20
```

Codex 可自动发现的项目技能位于 `.codex/skills/career-agent-operator`。原有可移植 CLI 技能包仍位于 `packages/codex_skills/ai-career-agent`，其中的运行脚本会自动使用项目虚拟环境和源码路径。

本地 API 位于 `apps/career_agent_api`，默认地址为 `http://127.0.0.1:8765`。未设置 `CAREER_AGENT_API_TOKEN` 时，启动器生成仅本次进程有效的随机令牌并打印到当前终端。

本地 MCP 位于 `apps/career_agent_mcp`，通过项目级 `.codex/config.toml` 启动。当前显式开放 65 个工具：原有岗位决策档案、有来源岗位详情写回、数据库健康/备份、单岗位与组合级确定性工作流和任务续租之外，新增 31 个资料、简历、面试、学习与 Offer 工作区工具。Codex 可以读取用户授权的脱敏资料片段、生成候选人事实草稿、待核对简历修订、AI 对演题库/示范回答/评分/报告、增量学习任务，以及带真实片段来源的 Offer 未复核声明；不能读取任意路径、确认证据、批准简历、冒充用户本人回答、激活/完成学习计划、复核或确认 Offer。只读工具可自动调用，非只读工具使用 `writes` 审批模式。组合规划无需用户先提供岗位 ID，且不会重开已投递岗位、凭空创建 HR 回复或越过批准/真实外发门。MCP 配置变更后需要重启 Codex 或新开任务才能加载。
