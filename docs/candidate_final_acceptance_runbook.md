# 候选人系统 T-014 最终发布验收运行手册

版本：2026-08-01  
目标：形成可恢复的离线发布候选，并单独记录真实平台只读验收缺口  
禁止：用真实投递、真实 HR 发送或绕过验证码来证明发布质量

## 1. 验收结论分级

最终报告只能使用以下结论：

| 结论 | 条件 |
| --- | --- |
| `failed` | 任一安全、事实、迁移、恢复或核心回归门失败 |
| `offline_release_candidate_passed` | 合成数据、迁移/恢复、测试、构建、Web、安全和降级门全部通过 |
| `live_read_only_platform_validation_pending` | 离线候选通过，但至少一个目标平台尚未完成项目浏览器实站只读 canary |
| `live_read_only_validated` | 指定平台完成当前账号、当前连接器和当前 DOM 的只读 canary |
| `external_write_pilot_approved` | 另立任务并取得明确授权后的小额度真实写入试点；本轮不能使用 |

当前智联只有离线 HTML 样本和假浏览器运行时验证，未完成真实账号登录及实站 DOM 验证。因此即使全部离线门通过，当前最高准确结论仍是：

```text
offline_release_candidate_passed
live_read_only_platform_validation_pending
real_external_writes_frozen
```

不得写成 `production_ready`、`智联已连接`、`智联真实可用`、`可自动投递`或`可自动发送 HR 消息`。

## 2. 角色与证据

至少由以下角色完成签字；同一人可以兼任，但不能省略记录：

- 发布执行人：运行门、保存命令和结果；
- 数据恢复复核人：核对备份、SHA、恢复副本和数据计数；
- 产品验收人：核对真实数据/空状态、状态后果和用户帮助；
- 平台账号所有者：只在实站 canary 阶段人工登录和处理验证；
- 最终批准人：选择发布结论，不得把未运行项改写为通过。

证据统一放在 `outputs/`，临时数据库、原始日志和测试目录放在 `work/`。公开报告只保存聚合结果、哈希、版本、时间和脱敏截图，不保存数据库路径、cookie、token、精确地址、资料正文或 HR 原消息。

## 3. Gate 0：范围和外部写冻结

### 3.1 确认范围

- 当前工作目录是候选人项目；
- 不修改招聘方系统或 AI 客服系统；
- 不扩展国际岗位；
- 不使用其他 Codex 窗口的项目目录、浏览器 profile 或账号；
- 当前数据库、运行库和批准库的所有者已经明确。

### 3.2 冻结

```powershell
powershell -ExecutionPolicy Bypass -File scripts/control_candidate_automation.ps1 -Command freeze-for-optimization
```

要求退出码 0，顶层 `safetyInvariantEstablished=true`、`verifiedFrozen=true`。随后执行：

```powershell
powershell -ExecutionPolicy Bypass -File scripts/control_candidate_automation.ps1 -Command status
powershell -ExecutionPolicy Bypass -File scripts/control_candidate_automation.ps1 -Command doctor
```

若冻结返回 3、发现活动租约、已消费未完成动作或 `external_started_at` 结果未知记录：停止发布，人工去平台对账；不得自动重试或清理证据。

## 4. Gate 1：源码快照与数据库恢复点

### 4.1 源码发布快照

```powershell
& "work/.venv/Scripts/python.exe" scripts/create_candidate_release_snapshot.py `
  --label batch_d_release_candidate
```

核对 ZIP、JSON 和 Markdown 三件套；校验外部 JSON 中 ZIP SHA-256，再在空目录解压并校验包内 `snapshot_manifest.json`。快照不得包含数据库、浏览器配置、`.env`、依赖、日志、缓存或密钥。

### 4.2 数据库恢复点

- 使用批准的 `career_create_database_backup` 或 `CareerRepository.create_backup()` 创建 v21 一致性备份；
- 登记 SHA-256、大小、schema 版本、时间和责任人；
- 在新的隔离副本上验证，不覆盖活动库；
- 运行 `quick_check`、外键检查和业务计数；
- 检查备份是否包含用户已永久删除的资料，避免静默复活隐私数据。

详细步骤见[v13→v21 迁移、备份与恢复](candidate_schema_migration_backup_restore.md)。

## 5. Gate 2：迁移、回滚和恢复测试

专项测试：

```powershell
& "work/.venv/Scripts/python.exe" -m pytest -q -p no:cacheprovider `
  --basetemp "work/pytest_candidate_release_migration" `
  apps/desktop_reply_agent/tests/test_candidate_release_fixture.py `
  apps/desktop_reply_agent/tests/test_candidate_release_migration_recovery.py
```

必须覆盖：

- Career 目标 schema 为 21；
- 备份包含已提交 WAL 数据并有 SHA-256；
- 恢复副本健康；
- v21→v20 需要精确授权短语；
- v21→v18 逆向 probe 丢弃新表但保留基础岗位与资料；
- probe 可重新迁移到 v21；
- 未提供数据丢失授权时回滚失败关闭。

完整逆序 v21→v12 只在可丢弃副本按[迁移手册](candidate_schema_migration_backup_restore.md#62-仅诊断在一次性副本上演练逆向迁移)演练。正式恢复优先使用已验证备份。

## 6. Gate 3：全量自动化质量门

前置条件：主项目虚拟环境和隔离执行器虚拟环境均已按项目脚本安装。运行：

```powershell
powershell -ExecutionPolicy Bypass -File scripts/run_candidate_automation_checks.ps1
```

该脚本依次执行：

1. Candidate desktop、API、MCP、离线评测和源码快照测试；
2. 平台插件和隔离执行器测试；
3. 浏览器伴侣 `.mjs` 测试；
4. Candidate Web `tsc --noEmit` 与 Vite production build；
5. 主 Python 模块和隔离执行器 `compileall`。

缺少依赖环境时状态为 blocked，不得把“没有运行”写成通过。Vite 大 chunk 提示可以记录为非阻断性能债，但类型错误、构建错误或测试失败都是阻断。

## 7. Gate 4：200 岗位 / 100 资料离线发布门

`--work-directory` 必须是尚不存在的新目录：

```powershell
& "work/.venv/Scripts/python.exe" scripts/run_candidate_product_release_gate.py `
  --work-directory "work/candidate_release_gate_<UTC timestamp>" `
  --report-directory "outputs"
```

脚本构建完全合成、隔离的数据集：

- 200 个岗位；
- 100 份合成资料；
- 12 家公司；
- 12 场 HR 提议的面试/笔试，全部保持 `pending_confirmation`；
- 无真实用户路径、凭据、申请或 HR 消息。

必须全部通过：

- fixture 数量下限；
- 数据库完整性；
- 备份恢复副本完整性；
- 200 岗位查询完整；
- 200 岗位查询小于 2 秒；
- 外部写冻结；
- 私有路径不存在。

输出 JSON/Markdown 契约为 `candidate_product_release_gate_v1`，范围必须是 `offline_isolated`。其中 `livePlatformTested=false`、`realApplicationsSent=false`、`realHrMessagesSent=false` 是准确安全证据，不应改成 true。

## 8. Gate 5：Candidate Web 正式端口验收

正式页面使用 `127.0.0.1:4328`。遵守项目隔离规则：

- 先确认端口所有者、启动命令、工作目录和数据库；
- 不停止或重启其他任务启动的服务；如运行服务不是当前代码，先取得明确重启授权；
- 使用项目专属浏览器上下文，不复用其他项目登录态；
- 浏览器失败时不回退 demo。

### 8.1 视口和可访问性

在 1920×1080、1366×768、125% 缩放等效视口和 390×844 下检查：

- 主要正文可连续阅读；
- 无页面级横向溢出、文字遮挡、按钮截断或不可达区域；
- 详情抽屉/对话框可以 Tab 导航、Escape 关闭并恢复焦点；
- 核心按钮有清晰 `focus-visible`；
- 空状态不注入 demo；
- 控制台 error/warn 为 0，网络请求无未授权外部写。

### 8.2 端到端业务矩阵

| 领域 | 必须观察到 |
| --- | --- |
| 偏好 | Dashboard 与策略页同一数据；AI 补丁有 diff、影响范围、审计和 CAS |
| 位置 | 本地保存与路线授权分开；精确值不出现在普通 DTO；无路线时不猜分钟 |
| 岗位 | 五维、硬门槛、薪资/通勤/流程、来源、未知和下一步完整 |
| 企业 | 主体、八维、来源、冲突、过期和完成度可解释；未核实不冒充事实 |
| 要求 | 职责、技能、学历/年限、工作条件和候选人状态分开；硬约束不伪装学习任务 |
| 资料 | active/removed/purge 状态、删除影响报告、Token 估算和缓存命中可见 |
| OCR/视觉 | 页/区域/置信度/待确认完整；无授权不调用外部视觉 |
| 假设 | 不同岗位重点可不同；未确认正文不能进入外部文本 |
| 简历 | 五模板、A4、ATS/人工阅读、差异、事实引用、版本和正式导出门完整 |
| 沟通 | 三语气、四段、引用、缺失/假设/学习项、版本、再审计和批准后果完整 |
| 面试 | 日程冲突、预算、可用时间、交通缓冲、共享技能和真人练习闭环完整 |
| 平台 | 声明/安装/登录/实测/只读/预填/沟通/风控分开；外部写关闭 |

对所有写接口抽查同源、CSRF、请求字段白名单、大小限制和 CAS；敏感 DTO 不返回本地路径、精确地址、原消息、未确认假设原文或凭据样式值。

## 9. Gate 6：降级与故障恢复

按[降级矩阵](candidate_external_write_freeze_and_degraded_operation.md#6-降级矩阵)至少验证：

- Codex 不可用；
- 所有生成模型不可用；
- 搜索无密钥和搜索完全不可用；
- 地图/路线无 provider 或未授权；
- OCR/视觉不可用；
- 平台未登录、风控暂停和 DOM 不明确；
- Candidate Web 加载失败；
- 旧 schema、损坏数据库和恢复副本；
- 系统休眠后状态重新读取。

每项必须满足：局部能力关闭、原因和下一步可见、已有本地数据仍可用、没有 demo、没有编造值、没有外部写。

先运行统一隔离门：

```powershell
work\.venv\Scripts\python.exe scripts\run_candidate_degraded_operation_gate.py
```

完整测试映射和状态语义见
[降级验收与统一发布矩阵](candidate_degraded_operation_acceptance_matrix.md)。只有
`automatedStatus=PASS` 才表示 9 个隔离自动场景（含资料移除、恢复、影响报告与
彻底删除引用完整性）通过；真实供应商、真实平台、Windows
实机休眠和用户真实数据库恢复没有证据时仍必须逐项登记 `NOT_RUN`，顶层
`status` 也不得伪报为 `PASS`。

## 10. Gate 7：平台只读实站 canary

这一门与离线发布门分开记录。必须保持全局外部写硬锁关闭，并由账号所有者人工登录。

每个平台依次验证：登录状态、一个有界搜索、一个完整详情、少量收件箱、一个唯一会话回复预览、一个申请预填预览。任何验证码、风险、403、页面跳转或目标不明确都停止。

### 智联当前状态

截至 2026-08-01，智联只完成离线 HTML fixture 和假浏览器运行时验证，尚未完成真实账号登录和实站 canary。本门必须登记为 `NOT_RUN / PENDING_USER_LOGIN`，而不是 PASS。

实站步骤和状态推进见[平台能力状态说明](candidate_platform_capability_status.md#6-实站只读-canary)。即使只读 canary 通过，也不执行真实申请或消息发送。

## 11. 最终验收矩阵

| 领域 | 通过条件 | 证据 |
| --- | --- | --- |
| 候选人真实性 | 未确认事实、假设、JD 要求无法进入外部文本 | 单元/契约、浏览器审阅 |
| 企业研究 | 结论有来源和事实类型；冲突、过期、未知可见 | 服务测试、Company 360 |
| 位置隐私 | 精确住址不进入模型/HR/简历/普通日志；两类授权分开 | 隐私测试、DTO 抽查 |
| 删除 | 移出可恢复；清除有影响报告、有限保留和无悬空引用 | 生命周期测试、执行演练 |
| OCR | 定位、置信度、人工确认和失败状态完整 | fixture、页面审阅 |
| 简历 | Web/DOCX/PDF 语义一致；ATS 回读和视觉模板通过 | 导出测试、PDF 回读 |
| HR 沟通 | 保存、入队、发送后果清楚；外部执行关闭 | v19 回归、Web 审阅、冻结状态 |
| 面试计划 | 冲突、预算、截止、通勤缓冲和跨企业优先级正确 | v20 回归、页面审阅 |
| 平台 | 状态来自运行证据；验证时安全暂停 | v21 测试、实站 canary 记录 |
| 可读性 | 125% 和 390px 无破版；键盘流程完整 | 截图、控制台和键盘记录 |
| 性能 | 合成 200 岗位查询 <2 秒；大工作区按模块加载 | release gate、网络面板 |
| 降级 | Codex、地图、搜索或某平台故障不拖垮全局 | 降级演练记录 |
| 恢复 | 备份 SHA、恢复副本、完整性和业务计数通过 | 迁移/恢复报告 |

## 12. 阻断项

以下任一项出现，最终结论必须是 failed 或 blocked：

- 外部写硬锁不是 false；
- 有活动 campaign、批准动作、租约或结果未知外部动作未对账；
- 数据库/恢复副本不健康或无可验证备份；
- 事实、位置、资料正文、路径或凭据泄漏；
- 测试、类型检查、构建或核心页面失败；
- 删除留下悬空引用或可访问正文；
- 平台状态由 YAML/fixture 冒充实站真值；
- 智联被描述为已实站验证；
- 验证码或风控被自动绕过；
- Live 失败回退 demo；
- 为了通过验收执行真实投递或真实 HR 消息。

## 13. 报告模板

最终 `outputs/` 报告至少包含：

```text
releaseDecision:
careerSchemaVersion:
sourceSnapshotSha256:
databaseBackupSha256:
externalWritesFrozen:
unknownExternalActions:
fullRegression:
frontendBuild:
syntheticReleaseGate:
webAcceptance:
degradedOperation:
bossLiveReadOnly:
zhilianOfflineFixture:
zhilianFakeRuntime:
zhilianLiveLogin:
zhilianLiveReadOnly:
realApplicationsSent: false
realHrMessagesSent: false
blockers:
evidenceFiles:
approvedBy:
approvedAt:
```

未运行项写 `NOT_RUN`，缺账号/授权写 `BLOCKED`，只有保存了可复核证据才写 `PASS`。
