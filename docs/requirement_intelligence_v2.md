# 企业要求情报 v2 契约

`RequirementIntelligenceV2Service` 将现有岗位要求台账和已确认候选人证据投影为同一份只读合同，供 Company 360、岗位详情、面试准备和学习建议复用。它不会搜索外部网络、发送消息、创建或激活学习计划。

## 只读入口

- Gateway：`requirement_intelligence_workspace(opportunity_id, market_limit=100)`
- Gateway：`requirement_intelligence_market(limit=100)`
- FastAPI：`GET /api/v1/jobs/{opportunity_id}/requirement-intelligence`
- FastAPI：`GET /api/v1/requirements/intelligence/market`
- MCP：`requirements_get_intelligence_v2`
- MCP：`requirements_get_market_intelligence_v2`

候选人 Web 另提供两条同源私有工作区入口：

- `POST /api/jobs/{opportunity_id}/requirement-intelligence-workspace`：请求体必须严格为 `{}`。
- `POST /api/requirements/intelligence/market-workspace`：请求体只允许可选的 `limit`，范围为 `1` 到 `200`，默认 `100`。

两条入口都要求当前本地候选人 session、完全匹配的同源 `Origin` 和 CSRF token，且固定读取 `primary` profile。它们虽然使用 `POST` 承载私有工作区读取，但不会写数据库、搜索外部网络、发送消息或激活学习计划。响应继续使用 `{ "data": ... }` 包装，并在 Web 边界递归移除 `personalConstraints` 值、`local:`/`file:` 引用和本机绝对路径；请求体不是 JSON 对象、包含未知字段、为空或超过 1024 bytes 时会拒绝。

市场接口的 `limit` 范围为 1–200。响应提供总信号数、返回数和是否截断；每个统计项的来源列表也有固定上限。企业面板最多返回 200 个岗位和 500 条要求，并同时返回总数、返回数及 `truncated`。

## 分类和必要性

固定分类为：入职后职责、必需技能、加分技能、学历、专业、年限、语言、证书、软技能、工作条件、面试方式、笔试、HR 后续补充和未知项。每个 section 始终存在，并显式标为 `known` 或 `unknown`。

每条要求保留：

- `requirementId`
- `originalText`
- `sourceKind`
- `capturedAt`
- 安全的本地审计引用和可选公开 HTTP(S) URL
- `required`、`preferred` 或 `descriptive` 必要性

模型来源可显示，但不进入市场统计。候选人证据只返回本地证据标识，不返回来源文件路径。

## 候选人状态和学习边界

能力状态固定为：

- `confirmed_mastery`：已确认且有较强来源或项目/工作/论文等证据
- `declared_only`：只在候选人画像中声明
- `weak_evidence`：已有本人确认声明，但缺少较强可核验材料
- `not_mastered`：未找到候选人证据
- `not_quickly_learnable`：不适合包装为短期补齐项

学历、专业、年限、工作条件和任何 `constraint` 要求均进入 `hardConstraintExclusions`，绝不生成学习任务。其余学习动作也只是 `draft_proposal`，必须人工审核，不会自动激活。

## 市场与公司统计

统计按岗位 ID 去重。公司统计只在 T-005 返回稳定且已核实的实体时按 `entityId` 合并；没有绑定时，即使公司名称相同，每个岗位也保持独立公司样本，并显示 `identity_unverified`。因此同名字符串永远不会被当作已核实公司主体。

每个信号显示岗位数、公司数、两种覆盖率、required/preferred/descriptive 岗位数、样本时间窗、来源类型和安全来源引用。只有跨至少两个岗位且跨至少两个公司样本的信号才标为市场共性；公司特异性只有在稳定主体已核实时才可计算。

## HR 即时刷新

服务不缓存台账。HR 新消息通过现有要求台账写入后，下一次读取会立即重新计算岗位、公司和市场视图，并更新 `inputFingerprint`。面试与学习视图引用同一合同版本、同一指纹和同一 `requirementId`，避免各模块自行重算。
