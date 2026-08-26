# 企业多源尽调 v2 数据契约

本文描述自职业数据库 v14 引入并由后续版本继续承载的企业主体、证据、冲突、研究状态和 Company 360 快照。该数据层只负责本地持久化、校验与派生，不执行真实搜索、不调用外部网站，也不进行任何外部写入。

## 1. 接入入口

```python
repository = CareerRepository(database_path)
research = repository.company_research_v2()
```

主要方法：

- 主体：`save_entity`、`get_entity`、`list_entities`
- 岗位绑定：`bind_opportunity`、`get_opportunity_binding`、`shared_entity_for_opportunity`
- 研究运行：`create_research_run`、`save_research_run`、`update_research_run_status`
- 证据：`save_evidence`、`get_evidence`、`list_evidence`、`verify_evidence_set`
- 冲突：`save_conflict`、`resolve_conflict`、`list_conflicts`
- 维度：`save_dimension_state`、`get_dimension_state`、`list_dimension_states`
- 档案：`build_company_360_snapshot`、`get_company_360_snapshot`
- 诊断：`health_report`、`list_audit_events`

所有版本化写入都必须传 `expected_version`。可再传 `expected_fingerprint` 做语义指纹 CAS。检查、版本分配和写入均位于同一个 `BEGIN IMMEDIATE` 事务内。

## 2. 主体与跨岗位共享

`CompanyEntity` 保存：

- 法定全称与别名
- 官网域名
- 统一社会信用代码
- 结构化注册地址
- 主体置信度
- 核验状态与核验证据引用

主体只有在以下条件全部满足时才产生 `stable_identity_key`：

1. `verification_status == "verified"`
2. `identity_confidence >= 80`
3. 存在统一社会信用代码或官网域名
4. 存在核验证据引用

`verification_evidence_ids` 不是说明文字：仓储会确认每个 ID 都真实存在、属于同一主体、仍处于 `verified`、属于 `identity` 维度且不是匿名/未分类来源。未知、被拒绝、过期或已被替代的证据不能维持稳定主体。岗位绑定同样必须引用当前已核实的 identity 证据，并至少有一条证据明确绑定到该岗位；调用方伪造 ID 不会通过。

当前稳定标识通过部分唯一索引防止两个当前主体占用同一信用代码或官网域名。

岗位证据跨岗位共享的唯一入口是：

```python
entity = research.shared_entity_for_opportunity(opportunity_id)
```

返回类型为 `CompanyEntity | None`。只有当前岗位绑定为 `verified`，且它引用的正是当前、稳定、已核实主体版本时才返回主体。调用方不得按显示名称、别名或旧版 `company_key` 自行合并。

## 3. 来源矩阵与来源族

可计为独立来源类别的固定集合：

- `official_regulatory`
- `company_first_party`
- `recruitment_platform`
- `authoritative_news_industry`
- `employee_review_interview`

非迁移证据的 `source_family` 由仓储根据已脱敏的 HTTP(S) URL 主机名强制派生，调用方传入的同名字段不会被信任。来源采集/分类层仍应把镜像、转载关系记录在内容哈希和证据关系中：

- 同一稿件的转载
- 同一数据库的镜像页面
- 互相引用、没有新增独立采证的页面

仓储层在核验时同时按派生的 `source_family` 和完全相同的 `content_hash` 聚类；任一相同都会视为同源。关键风险或任何负面结论只有在同一 `conclusion_id` 下同时具备至少两个独立来源类别、至少两个独立来源聚类时才能核验，而且关键负面证据必须有 SHA-256 内容哈希。调用方不能用伪造 family 名称绕过相同内容哈希。

证据 URL 只允许绝对 HTTP(S) URL。URL 用户名/密码会被拒绝，fragment 永久移除，`token`、`access_token`、`api_key`、`credential`、`signature` 等敏感 query 参数在持久化前删除。非敏感定位参数可以保留以便回到公开出处。

`commercial_registry_aggregator` 仅在明确授权后可进入采集计划，并由 `source_kind` 强制派生 `supplementary_only = true`；调用方传 `false` 也不会改变该策略。此类证据必须和同结论、同维度、不同来源族的非补充证据一起核验，不能单独成为事实来源。旧预发布数据库中的错误布尔值会在兼容修复时改正并重算指纹。

## 4. 证据生命周期

核心字段包括来源 URL、标题、发布日期、抓取时间、来源类别、来源等级、来源族、置信度、claim type、立场、正反证关系、关键程度、替代关系、冲突组和结论组。

证据还保留比计分维度更细的 `research_topic`：主体、公司业务、产品与客户、行业与竞争、公司阶段/融资/经营、管理层公开方向、组织稳定性、招聘团队、工作文化、员工评价、薪酬作息、法律/经营/监管风险、岗位职责、面试/笔试。每个 topic 显式映射到下面的八个计分维度，因此细节不会因聚合计分而丢失。

规则：

- 新证据先用 `save_evidence` 追加保存；不可直接以 `verified` 写入。
- 搜索摘要的 `origin_kind` 为 `search_summary`，必须保持 `reported_claim + pending`。要核实结论，应另存实际来源文档证据。
- 核验统一通过 `verify_evidence_set`，成功后原子更新为 `verified_fact + verified`。
- `employee_review_interview` 永远不能升级为 verified；匿名评价自然也不能形成已核实负面结论。
- `model_inference` 不能升级成 verified fact；管理层方向只能记录公开战略、公开采访、公开招聘或可验证经营决策，员工评价不能作为管理方向来源。
- `unclassified` 只允许旧版迁移记录使用。
- `supersedes_evidence_id` 会在同一事务中把旧证据标记为 `superseded`；Company 360 只读取未被替代的当前证据。
- 快照不会继续沿用引用了已替代证据的旧 verified 状态：非主体维度会即时降为 stale；主体核验证据被替代后，总完成度即时归零，跨岗位共享入口即时关闭。
- `conflict`、`stale`、`rejected` 和 `superseded` 记录不能直接重新核验，必须形成新的审阅记录或替代证据。

## 5. 八个研究维度和刷新

固定维度与权重：

| 维度 | key | 权重 |
| --- | --- | ---: |
| 主体 | `identity` | 15 |
| 业务/产品/客户 | `business_product_customer` | 15 |
| 经营/发展 | `operations_development` | 15 |
| 组织/招聘 | `organization_recruiting` | 10 |
| 文化/员工评价 | `culture_employee_review` | 10 |
| 薪酬/作息 | `compensation_schedule` | 10 |
| 法律/监管风险 | `legal_regulatory_risk` | 15 |
| 面试/笔试 | `interview_written_test` | 10 |

状态只有 `verified`、`reported`、`conflict`、`unknown`、`stale`。每个当前状态保存刷新周期、上次刷新时间、下次刷新时间、证据引用和未解决冲突引用。

- `verified` 得到该维度 100% 权重。
- `reported` 得到该维度 50% 权重。
- 其余状态不计完成度。
- 已到 `next_refresh_at` 的 verified/reported 状态在快照中按 stale 处理。
- 快照输入指纹包含运行时生效状态，因此即使数据库行没有改变，一旦跨过 `next_refresh_at`，旧缓存也不会被错误复用。
- 主体不稳定或未核实时，总完成度固定为 0。
- 法律/监管风险标为 verified 时，仓储再次检查至少两个独立类别和独立来源聚类。

## 6. Company 360 readiness

`build_company_360_snapshot(entity_id)` 在单一事务、单一连接中读取当前主体、维度、未替代证据、冲突、岗位绑定和研究运行，计算输入指纹并保存版本化快照。输入没有变化时复用当前快照。`persist=False` 使用 deferred 只读事务，不写快照或审计记录，并兼容 verified read-only 数据库连接。

`readiness_status == "ready"` 必须同时满足：

1. 完成度至少 80
2. 主体维度 verified
3. 法律/监管风险维度 verified
4. 不存在 open 的 major/critical 冲突

不满足时为 `researching`，快照的 `gaps`、`nextActions` 和 `whyStillResearching` 明确说明缺口。快照还包含来源覆盖、正反证元数据、冲突、岗位绑定和研究运行摘要，但不会把企业信息写入候选人经历。

## 7. 来源矩阵与显式采集边界

`CompanyResearchPlanningService` 为 14 个研究主题生成来源计划，覆盖政府登记/监管公告、公司官网/招聘官网、招聘岗位页、原创新闻、行业报告、员工评价、面经和授权商业登记聚合。计划阶段固定为 `plan_only_no_network`，商业聚合默认 `blocked_authorization`，不会从本机登录态推断授权。

`CompanyResearchCollectionService` 默认没有 provider，因此不会访问网络。只有构造时显式注入的 provider 才可执行，而且每个 provider instance、`provider_id` 和 `source_kind` 都是一对一隔离关系。`provider_id` 是最长 64 字符的公开小写标识，路径、URL、用户名/密码以及 token/secret 等凭据标记均被拒绝。

运行结果分别报告：

- `providerCallCount`：实际进入 `provider.collect` 边界的次数；
- `networkCallsPerformed`：且仅当上述次数大于零时为 true；
- `externalWritesPerformed`：固定为 false；
- `authorization_required`、`verification_challenge`、`blocked`、`failed`：保留 provider 的失败类别，不伪装为完成。

采集记录只会先保存为 `reported_claim + pending`；是否核实必须由独立的 `verify_evidence_set` 审核门完成。

## 8. Candidate Web Company 360 私有合同

Candidate Web 通过以下只读语义的私有 POST 读取聚合工作区：

```text
POST /api/jobs/{opportunity_id}/company-360-workspace
Content-Type: application/json
Body: {}
```

请求必须有同源本地 session 与 CSRF，body 必须是 1,024 字节以内、没有未知字段的 JSON object，服务端固定使用 `profile_id = "primary"`。存在岗位但主体未核验时返回 HTTP 200 和 `availability = "identity_unverified"` 的当前岗位隔离页，不按同名公司合并；不存在岗位时返回 404。

响应合同固定为 `company_360_workspace_v1`，包括 `opportunityContext`、研究摘要/维度/14 主题/证据/冲突、同主体岗位、候选人决策、简历与首轮沟通草稿/会话/面试计划，以及完整 T006 `requirementsIntelligence`。安全边界使用准确字段 `externalSearch = false` 和 `externalWrite = false`。

本地 session 可以读取明确绑定到岗位的候选人私有沟通内容，但 Web 适配器仍递归移除 `personalConstraints`、候选人精确地址字段、local/file/source path、Windows/UNC/POSIX 路径和带凭据 URL；公开企业注册地址不受候选人地址规则误删。

## 9. v13 → v14 迁移与回滚

v14 首次引入时，迁移前由 `CareerRepository` 生成目标版本命名的一致性备份（当时为 `backups/career_before_v14_*.sqlite3`；后续总版本升级使用新的目标版本号）。旧 `company_research_evidence` 的每一行会复制到 v2 隔离区，但强制设置为：

- `entity_id = ""`
- `dimension = "unknown"`
- `source_category = "unclassified"`
- `claim_type = "reported_claim"`
- `verification_status = "pending"`
- `source_family = "legacy_unclassified:<旧证据ID>"`

迁移保留岗位 ID、URL、日期、抓取时间、摘要和旧分类，不根据公司名称、旧 `company_key` 或岗位字段猜主体。迁移幂等，原 v1 表继续保留给旧服务兼容使用。

回滚必须显式确认数据丢失：

```python
rollback_company_research_v2_schema_v14(
    connection,
    allow_data_loss=True,
)
```

该操作删除全部 v14 表并把 `user_version` 设回 13。执行前必须另行保留数据库备份；默认调用会抛出 `PermissionError`。

## 10. 运行检查

```python
health = repository.integrity_report()["companyResearchV2"]
```

重点不变量：

- `legacyUnsafe == 0`
- `verifiedEmployeeEvidence == 0`
- `invalidVerifiedBindings == 0`
- `invalidResearchTopics == 0`

`openMajorConflicts` 与 `staleDimensions` 是需要继续研究的业务信号，不会被伪装成数据库损坏。所有关键写入写入本地审计表；审计载荷不包含候选人的私有位置、凭据或网页登录信息。
