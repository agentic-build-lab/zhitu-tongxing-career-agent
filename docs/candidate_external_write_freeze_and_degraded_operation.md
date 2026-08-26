# 候选人系统外部写入冻结与降级运行

版本：2026-08-01  
发布策略：本轮真实投递、真实 HR 消息和其他平台写入全部冻结

## 1. 冻结不是“暂停页面”

完整冻结同时覆盖两个数据库边界：

1. 最终执行批准库中的全局外部写入硬锁、活动 campaign、已批准动作和已消费未完成动作；
2. 自动化运行库中的运行器、租约、投递任务、回复任务和三项执行设置。

关闭浏览器、停止 Web 页面、暂停一个队列或省略 `--execute` 都不能替代全局硬锁。

## 2. 执行冻结

在项目根目录运行：

```powershell
powershell -ExecutionPolicy Bypass -File scripts/control_candidate_automation.ps1 -Command freeze-for-optimization
```

命令先关闭最终执行硬锁，再处理本地运行事务。即使第二步失败，最终执行仍保持失败关闭。

### 必须满足的返回条件

批准侧：

- `globalExternalWritesEnabled = false`
- `activeAutomationCampaigns = 0`
- `unconsumedApprovedActions = 0`
- `inFlightConsumedActions = 0`
- `verifiedFrozen = true`

运行侧：

- `runtimeDisabled = true`
- `runtimePaused = true`
- `ownerLeaseActive = false`
- `activeWorkClaims = 0`
- `activeReplyClaims = 0`
- `executionEnabled = false`
- `hrReplyExecutionEnabled = false`
- `groundedProfessionalRepliesEnabled = false`
- `verifiedFrozen = true`

顶层还必须满足：

- `safetyInvariantEstablished = true`
- `verifiedFrozen = true`

完全冻结返回 0。返回 3 或 `verifiedFrozen=false` 表示需要人工处理，不得为了绿灯删除记录、重置状态或自动重试。

## 3. 结果未知任务

冻结时：

- 尚未开始外部动作的 claimed 投递任务释放回本地 pending；
- 尚未开始外部动作的回复任务释放回 `ready_for_automation`；
- 已记录 `external_started_at` 但没有明确结果的投递/回复转为 `manual_review`；
- 所有 claim token 和租约被清空；
- 活动 campaign 暂停，未消费批准被阻断。

结果未知时只能去目标平台人工核对一次。不要把任务改回待执行，也不要再次点击，以免重复投递或重复发送。

## 4. 只读复核

冻结后使用：

```powershell
powershell -ExecutionPolicy Bypass -File scripts/control_candidate_automation.ps1 -Command status
powershell -ExecutionPolicy Bypass -File scripts/control_candidate_automation.ps1 -Command doctor
```

`status` 和 `doctor` 使用只读 SQLite 连接。缺库返回 `not_initialized`，旧库返回 `upgrade_required`；它们不应建库、迁移、备份、恢复、清理租约或输出本地路径和原始异常。

T-014 发布证据必须保存冻结摘要，但不能保存数据库路径、owner ID、claim token、cookie 或消息正文。

## 5. 本轮允许和禁止的动作

| 动作 | 是否允许 | 说明 |
| --- | --- | --- |
| 编辑偏好、筛选岗位、查看决策依据 | 允许 | 本地写入，可审计 |
| 导入/分析已授权资料、确认候选人事实 | 允许 | 外部模型/视觉仍需单独授权；低置信结果保持草稿 |
| 企业公开信息研究 | 允许降级 | 保存来源和事实类型；无来源时保持未知 |
| 生成/编辑简历、话术、HR 回复 | 允许 | 只生成本地版本 |
| 批准沟通草稿入队 | 允许 | 只进入 `awaiting_unified_executor`，不发送 |
| 创建/确认本地面试日程 | 允许 | 确认本地日程不等于回复 HR |
| 平台登录和只读 canary | 需用户参与 | 不绕过验证，不点击最终写动作 |
| 真实申请提交 | 禁止 | 本轮外部写冻结 |
| 真实 HR 消息发送 | 禁止 | 本轮外部写冻结 |
| 自动接受日程、Offer 或法律承诺 | 禁止 | 必须由用户决定，且对外动作另行批准 |

## 6. 降级矩阵

| 不可用能力 | 仍可运行 | 必须关闭或标记未知 | 用户下一步 |
| --- | --- | --- | --- |
| Codex 不可用 | 本地确定性分析、数据库、已保存研究、规则评分、其他已配置推理器 | Codex 工作项不自动完成；不能把调度器缺失当成全系统故障 | 可继续手工操作，或选择 DeepSeek、智谱、Ollama 等已配置提供方 |
| 所有生成模型不可用 | 偏好、岗位、证据、版本、日程、已有草稿和导出读取 | 不生成新的开放式分析/文案；不拼接 demo 或猜测 | 保存输入，稍后重试或人工撰写 |
| Tavily/搜索密钥缺失 | 有界公开 RSS 后备和已保存来源 | 搜索摘要仍是 `reported_claim`；不能升级为已核实 | 人工打开一手来源核验 |
| 所有搜索来源不可用 | 已保存企业证据、JD、未知/缺口展示 | 不产生新公司结论、完成度或虚假来源 | 稍后重试或手工录入带 URL 证据 |
| 地图/路线提供方不可用或未授权 | 行政区关系、经合法坐标计算的直线距离 | 不显示通勤分钟；返回 `administrative`、`straight_line` 或 `unknown` | 补地址/授权或人工查看路线 |
| OCR 不可用 | 原生文本 PDF、TXT、MD、DOCX 等已有提取 | 扫描件保持 `ocr_required`，不猜正文 | 配置本地 OCR 或人工转录后核对 |
| 外部视觉分析器不可用/未授权 | OCR 文本、明确已有结构和人工核对 | 不发送图片，不生成图表/架构解释 | 明确授权指定区域或人工说明 |
| 某招聘平台未登录 | 本地岗位库、手工导入、研究、材料和计划 | 该平台搜索/收件箱/预览不可用 | 用户在项目 profile 人工登录 |
| 验证码、403 或风控 | 其他本地模块和其他健康通道 | 该平台所有主动浏览器通道 `riskPaused` | 停止至少一个冷却周期，用户人工处理，不绕过 |
| 平台 DOM/目标不明确 | 已保存快照和人工操作 | 不滚动、预填、定位或执行；结果保持未知 | 更新适配器/fixture 后重新只读验收 |
| 隔离执行器不可用 | 本地草稿、预览请求和审计 | 不进行网页预填或任何最终动作 | 修复独立环境；不要换成主进程开放式点击 |
| Candidate Web 不可用 | 只读诊断、受控 CLI/MCP 和数据备份 | 不直接编辑 SQLite 代替 UI 审批 | 修复服务或前端构建后再写入 |
| Career schema 旧于应用 | 只读 `status` / `doctor` | 写操作返回 upgrade required | 先备份并按迁移手册升级 |
| Career 数据库损坏 | 保留诊断和已验证备份 | 停止所有业务写入和自动修复 | 在隔离副本验证恢复点 |
| 系统休眠/关机 | 已持久化状态和审计 | 无后台监控；醒来后不补做未知外部动作 | 恢复后重新读状态和页面新鲜度 |

降级的统一原则是：缩小能力范围、显示原因和下一步，不把未知转换为默认值，不自动改用风险更高的通道。

## 7. 解除冻结的边界

T-014 不包含解除冻结。即使全部离线测试通过，也不能在发布验收中开启外部写。

未来如需试点，必须另立任务并重新确认：

- 目标平台和账号；
- 当前实站只读 canary；
- 具体岗位/会话、内容、附件和哈希；
- 时间窗口和极小额度；
- 页面唯一最终动作；
- 登录/验证码/风控人工接管；
- 幂等和结果未知对账；
- kill switch 和撤销方式。

智联尚未完成真实登录和只读实站验证，因此尤其不能进入解除外部写讨论。

## 8. 故障响应

1. 先执行冻结；若命令不能运行，先确保最终执行进程不会启动，再保留数据库和进程证据。
2. 记录脱敏时间线、状态码、动作类型和是否存在 `external_started_at`。
3. 对结果未知动作到平台人工核对，不重试。
4. 保留数据库、WAL/SHM、日志和页面回执；不要删除活动缓存或锁文件掩盖问题。
5. 单个平台问题只暂停该通道；数据库/批准硬锁问题暂停全部外部动作。
6. 修复后先跑只读 `status` / `doctor`、离线回归和只读 canary；本轮仍保持外部写冻结。

## 9. 可执行降级门

统一降级矩阵、状态语义和强专项测试映射见
`docs/candidate_degraded_operation_acceptance_matrix.md`。执行：

```powershell
work\.venv\Scripts\python.exe scripts\run_candidate_degraded_operation_gate.py
```

报告写入 `outputs/candidate_degraded_operation_gate_<UTC>.json` 和同名 Markdown。
`automatedStatus=PASS` 只代表隔离自动门通过；真实供应商、真实平台、Windows
实机休眠和用户真实数据库恢复仍为 `NOT_RUN` 时，顶层发布 `status` 必须保持
`NOT_RUN`。无论结果如何，真实投递数和真实 HR 消息发送数必须为 0。
