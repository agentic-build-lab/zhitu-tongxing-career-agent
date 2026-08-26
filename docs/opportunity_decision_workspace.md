# 岗位决策工作区契约

本地岗位列表、详情抽屉、FastAPI 与 MCP 共用服务端决策语义。前端不得自行重算薪酬、门控、未知值或投递档位。

## 接口

- `POST /api/v1/jobs/query`：结构化筛选与稳定排序，只读。
- `GET /api/v1/jobs/{opportunity_id}/decision-dossier`：默认脱敏决策档案，只读，可供 MCP 使用。
- `GET /api/v1/jobs/{opportunity_id}/decision-workspace`：已认证本地工作区，可显示完整求职偏好；仍不执行外部写入。
- `GET /api/v1/job-filter-presets`：读取筛选预设。
- `GET|PUT|DELETE /api/v1/job-filter-presets/{preset_id}`：读取、CAS 保存或删除本地预设。

React 本地工作台使用同一服务层，但采用同源会话接口：

- `POST /api/jobs/query`：只读查询；使用 POST 是为了避免把复杂筛选写入 URL 和访问日志。
- `POST /api/jobs/{opportunity_id}/decision-workspace`：仅在本机同源会话与 CSRF 校验通过后返回私密偏好；请求体必须为空对象。
- `GET /api/job-filter-presets?profileId=primary` 与 `GET /api/job-filter-presets/{preset_id}`：读取本机预设。
- `PUT /api/job-filter-presets/{preset_id}` 与 `DELETE /api/job-filter-presets/{preset_id}?expectedVersion=n`：通过会话、CSRF 和版本锁后变更预设。

本地接口响应统一放在 `data` 字段。筛选预设写入只允许 `primary` 候选人档案；创建使用 `expectedVersion=0`，更新与删除必须携带当前正版本。私密决策工作区不提供匿名 GET 变体，脱敏档案仍走默认决策档案接口。

查询请求为：

```json
{
  "filters": {"unknownPolicy": "exclude"},
  "sort": [
    {"field": "totalScore", "direction": "desc", "unknowns": "last"}
  ],
  "limit": 50
}
```

`unknownPolicy` 只能是 `exclude`、`include` 或 `only`。未知值既不是 `0`，也不等于通过。排序中的未知位置必须由 `unknowns=first|last` 明确指定。

## 三类阶段

- `applicationStage`：招聘进度，例如 `discovered`、`applied`、`interview`、`offer`。
- `researchState`：公司研究充分度，仅为 `missing`、`partial`、`decision_ready`。
- `workflowStage`：本地自动化工作流当前节点，例如补 JD、同步要求、研究、分析、生成草稿或人工门控。

三者不得互相替代或折叠成一个状态。

## 一致性与规模查询

一次岗位查询在一个 `query_only` 的 SQLite 一致性快照内完成，并只在该请求内缓存重复读取。工作流、评分、薪酬和研究服务继续复用同一领域实现，但不会为每个岗位反复打开数据库连接；请求结束即清空缓存并关闭快照。该路径同时兼容经过文件状态复核的只读仓库，不放宽 MCP 的只读边界。

## 薪酬语义

`compensation.fixedAnnualCash` 与 `compensation.estimatedTotalAnnualIncome` 必须同时保留：

- 固定年现金只包含可保守认定的固定现金；普通 `14薪` 不自动视为固定 14 个月。
- 预计总年收入可纳入有 JD、HR 或用户来源且可量化的签约金、固定奖金、绩效范围和现金补贴。
- 绩效、股权和非现金福利只有披露但无法量化时继续展示，且不得进入总收入估算。
- 每个组件均带 `sourceId`、`origin`、`reference` 与 `excerpt`。同一 JD 被结构化要求重复抽取时按同一经济事实去重。

## 策略和门控

`applicationStrategy` 同时给出五项分数阈值、极低淘汰线、门控扣分、证据补偿动作、未知项和最终档位。仅经验差距 1–3 年且没有其他硬门槛时可保留 `stretch`；学历、用工类型、薪资底线、已核实风险等硬门槛不会被冲刺策略覆盖。

### 技能证据成熟度门

岗位技能匹配必须区分文本命中和证据覆盖：

- `matchedSkills` 是为了兼容旧客户端保留的 JD/画像文本命中，不代表技能已经验证。
- `verifiedMatchedSkills` 只包含成熟度至少 70 的用户确认事实或可核验证据。
- `evidenceGapSkills` 是仅在画像出现、尚无用户确认事实的要求；它会让岗位匹配门保持 `review`，不能进入 `primary` 或以画像项目解锁 `stretch`。
- `skillEvidenceMaturity` 使用统一等级：缺失 `0`、仅画像声明 `35`、用户确认事实 `70`、带来源的项目/工作/研究证据 `85`、带来源和指标的可核验结果 `100`。

岗位匹配分按成熟度加权。只要存在仅画像声明项，匹配分不得达到 100；全部命中都仅来自画像时上限为 79。外部分析器不能把分数提高到服务端证据上限之上。评估策略版本 `evidence_maturity_gated_skill_fit_v7` 会让旧评分进入待刷新状态，但旧 JSON 缺少新增字段时仍可按空值读取，不需要数据库迁移。

`preferenceJudgment.viewBasis` 和 `applicationStrategy.viewBasis` 是列表两个“查看依据”入口。详情中的 `nextAction` 必须包含是否可执行、缺失数据、生成原因和执行类型；所有生成动作仅限审计后的本地任务，`externalSideEffect` 恒为 `false`。

## 位置和隐私

结构化位置由 `CandidateLocationRepository` 读取。旧岗位的城市字符串只回填 `rawText`，不猜行政区代码、经纬度或通勤分钟。分钟范围只来自已授权的路线提供方结果；行政区比较和直线距离有独立状态，不能伪装成路线分钟。

默认决策档案与 MCP 不返回候选人的地址、站点、地标或坐标。只有已认证的本地决策工作区可读取完整文本偏好；一次性通勤 origin 在测算后既不保存也不回显。
