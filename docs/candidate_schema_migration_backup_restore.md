# Candidate Career v13→v21 迁移、备份与恢复

版本：2026-08-01  
对象：候选人 Career SQLite；不适用于招聘方数据库、客服数据库、自动化运行库或执行批准库

## 1. 先读结论

- 当前应用目标版本是 `PRAGMA user_version = 21`。
- 打开旧 Career 数据库会触发迁移；只想诊断时必须使用 `status` / `doctor` 的只读读取器，不能实例化 `CareerRepository`。
- 迁移前，`CareerRepository` 会先用 SQLite backup API 创建一致性副本；源库 `quick_check` 不通过、源版本高于应用版本或备份失败时停止迁移。
- 源码快照不是数据库备份。数据库备份也不包含项目浏览器登录态、模型密钥或系统外下载文件。
- 恢复已验证备份优先于对活动数据库逐版本回滚。所有 down migration 都会丢弃该版本引入的数据。
- 永久删除资料后，旧备份可能仍包含用户要求清除的正文。没有用户对“恢复这些已删除数据”的明确决定，不得用旧备份覆盖当前库。

## 2. 版本链

| 版本 | 迁移身份 | 核心数据 | 回滚损失 |
| --- | --- | --- | --- |
| v13 | `candidate_location_and_commute_preferences` | 招聘流程偏好、行政区/私密位置授权、岗位位置、通勤偏好与评估 | v13 位置、授权、招聘流程偏好和通勤数据 |
| v14 | `company_research_v2_and_company_360` | 公司主体、岗位绑定、多源证据、冲突、维度状态和 Company 360 | 全部 v14 企业研究 v2 与快照；旧 v1 兼容表仍在 |
| v15 | `source_document_lifecycle_and_retention` | 资料 active/removed/purge 状态、影响报告、失效记录、有限期保留和审计 | 删除影响报告、生命周期和保留审计 |
| v16 | `source_document_multimodal_ingestion_and_review` | 图片/扫描件/OCR/视觉草稿、核对和外部视觉授权 | OCR/视觉草稿、核对和授权审计 |
| v17 | `candidate_contribution_hypotheses_and_learning_tasks` | 候选贡献假设、用途、复习任务和事件 | 假设、用途、学习任务与审计 |
| v18 | `resume_presentations_artifacts_lineage_and_ai_proposal_ledger` | 简历呈现、不可变产物、lineage 和 AI 提案账本 | v18 呈现、产物、lineage 与提案审计 |
| v19 | `candidate_communication_center_v19` | 沟通草稿、版本、入队意图、事件、风格样本和交接 | v19 沟通历史、批准意图和风格档案 |
| v20 | `candidate_interview_calendar_budget_and_adaptive_learning_schedule` | 面试日程、预算、时间窗、排程、学习任务与掌握证据 | v20 日程、预算、排程和掌握证据 |
| v21 | `candidate_platform_connector_capability_truth_and_zhilian_preview` | 平台能力当前状态和只追加事件 | v21 平台能力真值与审计；另需精确授权短语 |

v18–v21 的正式回滚会核对精确当前版本和迁移身份。v21 还要求授权短语 `ROLLBACK_CANDIDATE_PLATFORM_CAPABILITY_V21_TO_V20`。v13–v17 也必须按严格逆序、在副本上执行；它们的函数接口较早，不能依赖函数替操作者判断顺序。

## 3. 备份类型

### 3.1 自动迁移前备份

当现有数据库非空且版本低于 v21 时，首次由当前应用打开前会创建：

```text
backups/<database_stem>_before_v21_<UTC timestamp>.sqlite3
```

流程先以只读连接执行 `PRAGMA quick_check`，再使用 SQLite backup API，因此会包含已经提交的 WAL 数据。数据库已是 v21、新库为空、源库损坏或源版本更高时不会生成一个伪成功备份。

### 3.2 主动一致性备份

批准的本地 MCP 操作 `career_create_database_backup` 或 `CareerRepository.create_backup()` 会先执行完整健康检查，再创建：

```text
backups/<database_stem>_v21_<UTC timestamp>.sqlite3
```

返回值包含 SHA-256、文件大小、schema 版本和时间。目标文件必须不存在，也不能等于活动数据库。

### 3.3 源码发布快照

`scripts/create_candidate_release_snapshot.py` 只保存源码、测试、迁移、文档和配置示例。它明确排除运行数据库、用户资料、浏览器配置、日志、缓存和密钥。恢复软件和恢复用户数据必须分别处理。

## 4. 正式升级步骤

1. 记录当前版本、应用版本和变更范围；不要在未知数据库路径上操作。
2. 冻结外部写入：

   ```powershell
   powershell -ExecutionPolicy Bypass -File scripts/control_candidate_automation.ps1 -Command freeze-for-optimization
   ```

   `freeze-for-optimization` 只打开独立的执行批准库与自动化运行库，不初始化、备份或迁移 Career 数据库。因此即使 Career 仍是旧 schema 或暂时损坏，也应先建立外写冻结，再进行只读诊断和迁移处理。

3. 要求结果同时满足 `safetyInvariantEstablished=true` 和 `verifiedFrozen=true`。返回码 3 或任何结果未知任务都进入人工对账。
4. 停止所有会写 Career 数据库的本地服务；不要只关闭浏览器页面后假设写入者已经退出。
5. 用只读 `status` / `doctor` 核对旧版本、完整性和 WAL 状态。只读检查不得创建库、迁移、恢复或清理租约。
6. 创建并登记一个主动 v21 前备份的路径、SHA-256、大小、源版本和操作人。自动迁移备份也要另算 SHA-256并登记。
7. 先复制数据库到隔离目录，演练升级和回读；不要用用户活动库做第一次尝试。
8. 在隔离副本上打开当前应用，按 v13→v21 顺序自动迁移。
9. 验证 `quick_check = ok`、外键违规数为 0、`user_version = expectedSchemaVersion = 21`，并核对版本迁移身份。
10. 对岗位、资料、已确认事实、企业证据、简历、沟通草稿、面试日程和平台状态进行计数/抽样对账。
11. 演练恢复副本；确认恢复后的应用仍保持外部写入冻结。
12. 经人工批准后才升级活动库。迁移后仍不解除任何外部写开关。

`CareerRepository` 会自动迁移，因此不要用它“只读查看”一份旧备份。需要查看旧版本时，用 SQLite `mode=ro` 或现有只读诊断器；需要演练迁移时，先复制为一次性恢复副本。

### 4.1 标准隔离演练命令

在正式停机窗口前，先运行项目内的只读源库演练器。它用 SQLite `mode=ro` 打开源库，先执行 `quick_check`，再通过 SQLite backup API 复制到 `work/`；只有该一次性副本会被 `CareerRepository` 迁移。源库版本、表计数和内容均不会被脚本改写。

```powershell
& "work/.venv/Scripts/python.exe" scripts/rehearse_candidate_database_migration.py `
  --source "<已核对的活动库绝对路径>" `
  --work-directory "work/candidate_migration_rehearsal_<UTC timestamp>" `
  --report-directory "outputs"
```

演练报告必须同时满足：源库迁移前后 `user_version` 相同、源库 `quick_check = ok`、副本迁移到 v21、副本外键违规数为 0、自动迁移前备份已生成、源业务表计数没有减少、外部写入为 false。报告只记录脱敏指标，不记录源库路径或用户正文。任一检查失败即停止正式升级，不得把失败报告改写为通过。

2026-08-01 已对当前 v12 活动库执行过一次只读源库演练；成功证据为 `outputs/candidate_database_migration_rehearsal_20260801T140151Z.md`。该证据仅证明“复制并迁移隔离副本”可行，不等于活动库已经迁移，也不授权停止、重启或切换当前 4328 服务。

## 5. 验证清单

数据库技术检查：

- `PRAGMA quick_check` 只有一行 `ok`；
- `PRAGMA foreign_key_check` 无结果；
- `PRAGMA user_version` 为 21；
- `schema_migrations` 的 v13–v21 身份与上表一致；
- `integrity_report().healthy` 为 true；
- 备份 SHA-256 与登记值一致；
- 从备份打开的恢复副本也通过相同检查。

业务不变量检查：

- 岗位、资料和已确认候选人事实数量没有非预期减少；
- 旧城市只迁为 raw/unknown，不推断行政区或通勤分钟；
- 旧企业证据进入 `reported_claim/pending/unbound` 隔离区，不猜公司主体；
- 非 active 资料没有 Codex 读取授权；purged tombstone 没有正文或原路径；
- 未确认贡献假设不进入外部文本；
- 简历呈现不改变语义事实；
- 沟通草稿、面试日程和学习任务仍保持用户批准边界；
- 平台 capability 的 `externalWritesEnabled` 固定为 false。

## 6. 恢复优先级

### 6.1 推荐：恢复到新的隔离副本

1. 冻结外部写入并停掉数据库写入者。
2. 保留当前故障库、`-wal`、`-shm`、日志和错误报告，不先删除诊断证据。
3. 校验候选备份的 SHA-256、大小、`quick_check`、版本和创建时间。
4. 把备份复制到新的隔离恢复路径；绝不直接覆盖活动库。
5. 若备份低于 v21，只在该恢复副本上由当前应用迁移。
6. 运行完整性、外键、计数和业务抽样检查。
7. 核对恢复点之后会丢失的本地变更，并由用户决定是否接受。
8. 核对备份是否会复活已永久删除的资料、撤销的授权或旧敏感值；存在时必须获得用户明确选择，并重新执行删除/授权撤销。
9. 只有应用所有者确认切换方案后，才替换配置指向或安排受控停机切换。

当前没有面向用户的一键覆盖式恢复命令。不要自行用文件复制覆盖正在运行的活动数据库。

### 6.2 仅诊断：在一次性副本上演练逆向迁移

逆向迁移必须按以下顺序：

```text
v21 → v20 → v19 → v18 → v17 → v16 → v15 → v14 → v13 → v12
```

仅在已验证、可丢弃的 rollback probe 上使用对应函数：

```python
rollback_candidate_platform_capability_schema_v21(
    connection,
    allow_data_loss=True,
    authorization_phrase="ROLLBACK_CANDIDATE_PLATFORM_CAPABILITY_V21_TO_V20",
)
rollback_candidate_interview_schedule_schema_v20(connection, allow_data_loss=True)
rollback_candidate_communication_schema_v19(connection, allow_data_loss=True)
rollback_resume_product_schema_v18(connection, allow_data_loss=True)
rollback_candidate_contribution_hypothesis_schema_v17(connection, allow_data_loss=True)
rollback_source_document_multimodal_schema_v16(connection, allow_data_loss=True)
rollback_source_document_lifecycle_schema_v15(connection, allow_data_loss=True)
rollback_company_research_v2_schema_v14(connection, allow_data_loss=True)
rollback_candidate_location_schema_v13(connection, allow_data_loss=True)
```

这不是活动库的常规恢复路径。回滚会删除新版本表，不能保留日程、沟通、平台审计等 v13–v21 数据。

## 7. 备份保留与隐私

默认资料生命周期策略为：

- 移出资料恢复窗口：30 天；
- Career 备份：30 天；
- 最小审计哈希：180 天；
- 删除影响报告：7 天。

策略有有限上下界，不允许无限期。清理器只处理当前数据库自己的 backup 命名范围。需要超过策略期限保存的发布恢复点，必须转移到经过批准的加密离线位置，并记录责任人、到期日和删除方式。

备份是敏感数据副本。不要把它放入 Git、源码 ZIP、公开工单、普通截图或共享诊断包；不要在用户要求永久删除资料后无限期保留旧备份。

## 8. 失败处理

| 情况 | 处理 |
| --- | --- |
| 源库版本高于应用 | 停止；使用匹配或更新的应用，不向下猜迁移 |
| `quick_check` 失败 | 保留原库和 sidecar，停止迁移，选择已验证备份 |
| 自动备份失败 | 停止迁移，不绕过备份门 |
| 迁移身份冲突 | 停止；不要改 migration 行冒充正确版本 |
| 恢复副本不健康 | 放弃该恢复点，保留证据，尝试更早已验证备份 |
| 活动写入者未停止 | 不切换数据库；先完成受控停机 |
| 回滚后结果不符 | 丢弃 probe；恢复原始已验证备份，不在 probe 上继续修补 |
| 备份包含已删除私密资料 | 等待用户决定；不得静默复活或导出 |
