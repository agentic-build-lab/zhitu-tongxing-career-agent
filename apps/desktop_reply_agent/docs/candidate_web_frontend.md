# 候选人 Web 工作台

## 定位

候选人端的主界面采用 React + TypeScript + Vite，视觉和信息架构参考同项目的 AI 客服 Web 工作台，但业务模块全部按求职流程重组。原 Tk 界面已软退役，仅保留为维护兼容入口，默认不启动。

Web 工作台是唯一日常主入口，不是只读展示版；Tk 工作台只在旧配置、坐标校准和兼容诊断时由维护人员临时启动。两者读取同一套本地职业数据库与自动化控制库，不应当被当成两个互相独立的产品或两份岗位数据。桌面快捷方式统一指向 `scripts/open_candidate_web_workspace.ps1`，不得再直接启动 Tk 求职界面。

浏览器只连接 `127.0.0.1` 上的本地投影服务。SQLite、候选人事实、企业研究、简历版本、平台连接器、回复队列和自动化审计仍由 Python 服务持有。

## 页面

- 资料与证据：用户可在资料保险箱内点击“添加资料”，也可直接拖入 PDF、Word、Markdown、文本或 JSON；支持多选，一次最多 20 个文件、单文件不超过 20 MB。页面逐个显示导入进度和失败原因；超过批次数量时整批不上传并逐项提示。新资料默认不授权 Codex 读取，重复资料复用现有记录并保留原授权状态。用户可授权或撤销受限读取、核对证据记录及原子声明、删除不成立的声明，并分别决定是否允许用于简历、HR 沟通或面试。保存仍是草稿，必须再次勾选确认后才会生效
- 今日工作台：关键指标、优先任务、资产健康度和自动化状态
- 岗位与企业：跨平台岗位、匹配分、薪资、HR 和下一步
- 投递进度：统一阶段看板
- 求职策略：完整显示目标岗位、城市、行业、优先工作场景、公司阶段、就业类型、工作方式、可接受作息、“内部搜索范围 / 核心目标”双层薪资、职业目标和个人限制；可先导入带 `candidate_preference_update=true` 的 JSON 草稿填充表单，导入会与当前档案合并并显式显示完整结果，保存前仍必须由本人点击确认
- 企业要求情报：JD/HR 要求频率、学习顺序、企业证据和高概率面试题
- 简历工作室：事实母版、岗位版本、ATS/事实检查、版本历史和 Word/PDF/Markdown 导出；已确认且允许 `resume` 用途的 `publication` 证据显示为“论文与研究”，具体论文标题保持不变
- HR 沟通中心：三栏会话台、证据约束回复、草稿、批准入队和无需回复；论文事实只有在用户确认且声明允许 `recruiter_chat` 用途时才可进入沟通草稿
- 自动投递总开关：Web 与 Codex 共用一个受审计开关。开启后，独立执行器可串行完成搜岗、逐公司研究、投递和有事实依据的招聘者沟通，不再要求逐稿或逐公司重复授权；关闭后只读、不投递、不交流。验证码、真人/OTP、风控、目标不明确和未知结果仍立即停止，同一未知外写不自动重试、换号或并发
- 面试与学习：高频能力冲刺、深度问题和专业回答结构
- 平台连接中心：国内招聘连接器、启停、能力边界和第三方 YAML 插件导入

## 可读性与本机显示偏好

- 正文、关键信息、辅助信息和图注统一使用 `14 / 13 / 12 / 11px` 四级字号变量；核心页面不再使用 7–10px 文本。
- 页面顶部可切换“舒适 / 紧凑”密度。偏好只写入当前设备浏览器的 `candidate_web_density`，同时更新根节点 `data-density`，不进入候选人画像或服务端同步。
- 键盘焦点统一使用清晰的 `:focus-visible` 外框；岗位完整判断、评分方法、资料列表和学习步骤使用原生 `details / summary`，可用 Tab 与 Enter 操作。
- 1920px 宽度展示完整岗位表；1600px 及以下收敛为公司、地点、阶段、下一步四个摘要列，完整判断可逐行展开。1180px 及以下收窄侧栏和多栏工作区，760px 及以下改为顶部换行导航与单列内容。
- 前端不得给 `html` 或 `body` 设置固定业务宽度。新增布局需要在 1366×768、1920×1080 及其 125% 缩放等效视口下确认没有页面级横向溢出或固定区块遮挡。

## 统一求职偏好编辑

- 求职策略页和今日工作台四个意向卡复用同一个 `CandidatePreferenceEditor`。两处都读取 `GET /api/profile/preferences`，并走“创建草稿 → 核对精确差异与岗位影响 → 本人确认应用”的同一保存流程。
- 偏好使用独立且权威的 `preferenceFingerprint` 和版本号；`profileFingerprint` 仅保留为旧编辑器的偏好 CAS 兼容别名，`factFingerprint` 才代表身份、教育、技能、论文、项目、工作经历等事实。偏好补丁只允许 15 个公开白名单字段，未知字段会整份拒绝。
- AI 结构化提案使用 `source=ai_assistant`，客户端不提交或伪造 actor。AI 和 Codex 默认只能形成草稿；页面显示 before/after、影响岗位数、重评估范围、提案者和来源，只有本人点击 `confirmed` 应用后才生成新版本和审计。
- 历史区展示版本、操作者、来源、时间和偏好指纹，并支持服务端原子撤销上一版。撤销也会产生新历史与审计，不删除旧记录。
- HTTP 409 `preference_conflict` 会明确提示并刷新偏好与工作区；过期草稿不会覆盖新版本。重评估失败项显示为待刷新，不会伪装为最新结论。
- `?demo=1` 中编辑、AI 提案、差异预览和应用只更新当前页面内存，用于只读 UI 验收，不向 4328 或数据库发送写请求。

## 运行

先构建前端：

```powershell
cd apps\desktop_reply_agent\web_frontend
& "C:\Program Files\nodejs\npm.cmd" install
& "C:\Program Files\nodejs\npm.cmd" run build
```

从项目根目录启动本地工作台：

```powershell
.\work\.venv\Scripts\python.exe -m desktop_reply_agent.candidate_web_cli --open-browser
```

默认地址为 `http://127.0.0.1:4328`。可用 `--port` 修改端口，用 `--static-root` 指向其他构建目录。

最小可读性契约测试：

```powershell
.\work\.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider apps\desktop_reply_agent\tests\test_candidate_web_readability_contract.py
.\work\.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider apps\desktop_reply_agent\tests\test_candidate_preference_editor_contract.py
```

## 本地会话安全

- 服务每次启动都会生成新的高熵内存会话和 CSRF 令牌，不写入 URL、数据库或日志；服务重启后旧令牌立即失效。
- 前端通过同源 `GET /api/session` 自动取得 HttpOnly、`SameSite=Strict` 会话 Cookie 和仅保存在页面内存中的 CSRF 令牌。
- 所有 `POST` 必须同时通过本地 Host、同源 Origin、会话 Cookie 和 `X-CSRF-Token` 校验；脚本调用方需要先完成同一 bootstrap 合同。
- 除资料导入继续使用 `application/octet-stream` 外，所有 `POST` 只接受 `application/json`。
- 所有响应附带独立 `X-Request-ID`、CSP、`frame-ancestors 'none'`、禁止 MIME 猜测及其他本地页面安全响应头。

## 写操作边界

- 浏览器投影不会返回本地原始路径；本地资料来源统一显示为“本地资料（路径已隐藏）”
- 批量添加资料不会自动授予读取或对外使用权限；重复上传只复用现有资料，不改变其授权状态
- 授权 Codex 读取资料不等于确认资料里的陈述，也不等于授权写入简历或对 HR 使用
- 证据草稿可以由 Codex 提议，但只有用户本人可以确认或拒绝；确认前必须保存最新版本，并逐项选择用途
- 证据更新使用乐观版本校验；页面过期时返回冲突，不会覆盖另一处已经保存的修改
- 同步 JD、生成简历、检查、导出和插件配置都写入本地工作区。
- `publication` 是与项目、工作、教育、证书和技能并列的一等候选人证据。论文文档解析或模型整理只能创建 `draft`，不能自动确认作者贡献、个人职责或研究成果；草稿不会进入简历或 HR 沟通。
- 用户确认后仍按用途隔离：`resume` 只控制简历和投递草稿中的“论文与研究”章节，`recruiter_chat` 只控制 HR 沟通引用，任一用途都不会自动获得另一用途的权限。
- 求职策略保存只允许修改白名单偏好字段，并要求提交当前独立偏好指纹；并发修改后会返回冲突，不会覆盖教育、技能、论文或项目事实。
- 偏好 JSON 只替换其中明确出现的白名单字段。未写入的公司阶段、工作方式或作息偏好会保留当前档案值；空列表只有在草稿明确携带该字段时才表示用户准备清空，不能把“未填写”误判为“接受全部”。
- “全职”通过就业类型字段显式显示；“仅考虑国内岗位”等当前没有独立结构化字段的边界保留在个人限制中，并在导入预览和保存前确认界面显示。
- `salaryFloorK / salaryCeilingK` 是内部搜索参考范围，`salaryTargetMinK / salaryTargetMaxK` 是核心目标；`0` 或留空表示该项未设置。高于目标或搜索参考上限的岗位不会因此被降权，内部底线不会直接进入 HR 对话。
- 薪资判断先核验月薪是否达到内部下限，再比较税前年基础现金；明确标注 13/14/15 薪时按实际薪资月数折算，未标薪资月数时按 12 薪估算并标记，页面直接给出年薪时不重复乘月份。未披露的绩效奖金、补贴和股权不计入可计算金额。
- 评分刷新会同时读取 JD 与独立要求账本，因此 HR 后续补充的技能和硬门槛会进入缺口、面试重点与排序。画像、JD、要求或评分策略变化后，旧评分在重新计算前按 `stale` 处理，列表与详情都不会把旧分数显示为当前结论。
- 岗位评分卡同时展示原始加权分、服务端门槛扣分和有效综合分；列表中的 `score` 与自动化
  判断统一采用有效综合分。Codex 产物不能覆盖服务端及格线、极低淘汰线或门状态。
- “企业要求情报”包含技能共性横向条形图、固定主题归一后的岗位职责图和独立硬约束面板。
  频率以去重岗位为分母，职责保留原始证据；任职资格句不会混入职责统计。
- “批准进入队列”只更新本地回复队列，不在 HTTP 请求中直接向 HR 发送消息。
- 第三方插件仅接受 `.yaml/.yml`，并经过大小、CN 国家、HTTPS 域名、模板字段和权限范围校验。
- 最终外部执行仍由统一自动化执行器负责幂等、回执和审计；登录、验证码和页面含义不明确时停止。
- `?demo=1` 只用于视觉与交互验收，不写入本地数据库，也不发送外部消息。

## 本地接口

- `GET /api/session`
- `GET /api/workspace`
- `GET /api/profile/preferences`
- `POST /api/profile/preference_drafts`
- `GET /api/profile/preference_drafts/{draft_id}`
- `POST /api/profile/preference_drafts/{draft_id}/apply`
- `POST /api/profile/preferences/reassess`
- `POST /api/documents/import`
- `POST /api/documents/{document_id}/access`
- `POST /api/evidence/{evidence_id}/draft`
- `POST /api/evidence/{evidence_id}/confirm`
- `POST /api/evidence/{evidence_id}/reject`
- `POST /api/profile/preferences`（旧客户端兼容入口；统一编辑器不使用）
- `POST /api/requirements/sync`
- `POST /api/resumes/master`
- `POST /api/resumes/variant`
- `POST /api/resumes/{revision_id}/audit`
- `POST /api/resumes/{revision_id}/export`
- `POST /api/replies/{reply_id}/draft|approve|supersede`
- `POST /api/platforms/import`
- `POST /api/platforms/{plugin_name}/enabled`
