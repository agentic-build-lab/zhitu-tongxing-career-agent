# 候选人申请隔离网页执行器

> 当前发布边界：本轮真实投递和真实 HR 发送冻结。本文描述执行器控制协议和未来受控试用方法，不代表当前发布已启用外部写入，也不代表任一平台当前 DOM 已实测可用。智联仅有离线 fixture/假运行时验证，未完成真实登录。当前发布口径见[发布架构](candidate_release_architecture.md)。

该执行器接收候选人主程序生成的 `preview_only` 请求，使用 LangHire 同路线的
`browser-use 0.12.9` 完成网页导航、普通控件点击、已确认字段预填、已绑定附件上传
和低风险 HR 回复预填。它不与客服系统共享依赖或数据库；岗位采集、HR 收件箱轮询和
最终执行共用同一个项目专用 BOSS 浏览器配置，避免登录态不一致。
三者同时使用共享的跨进程配置租约；登录窗口、采集或发送任务只允许一个持有者，后来的
任务会明确阻断，避免 Chromium 配置锁冲突、会话损坏和重复外部动作。

## 安装

```powershell
powershell -ExecutionPolicy Bypass -File scripts/bootstrap_candidate_application_executor.ps1
```

环境默认创建在 `work/candidate_application_executor/.venv`。当前机器的 Python 3.12
可以运行；无需安装全局 Python 3.13。

在 `.env` 或当前进程环境中配置一个模型：

```text
CANDIDATE_EXECUTOR_MODEL_PROVIDER=auto
CANDIDATE_EXECUTOR_MODEL=<支持视觉和工具调用的模型，可留空使用DeepSeek默认模型>
DEEPSEEK_API_KEY=<可选，仅保存在本机密钥环境中>
```

`auto` 优先使用显式配置的 Ollama，其次选择 DeepSeek、智谱及其他已配置提供方。
也可显式设置 `deepseek`、`zhipu`、`ollama`、`anthropic`、`google` 或兼容的
`openai`，但 OpenAI 不是项目依赖。DeepSeek 与智谱通过各自兼容端点接入，执行器
不会读取客服系统的模型密钥字段。

## 生成并校验请求

推荐直接在桌面端“投递草稿”页完成：

1. 生成并批准当前岗位草稿；
2. 点击“导出安全预填请求”，选择本次绑定的 PDF/DOCX 简历；
3. 用下方 `run-review-session` 打开请求；
4. 在可见浏览器中核对登录状态和所有已填字段；
5. 回到桌面端点击“审查并批准单次投递”，依次选择原请求和执行结果；
6. 核对页面、网址、最终控件与浏览器表单，再点击一次确认。

也可用职业 CLI 生成平台请求：

```powershell
career-agent applications preview <draft_id> --resume C:\path\resume.pdf > work\candidate_application_executor\request.json
```

如果使用了全局 `--json`，需要从返回信封的 `data` 字段提取请求；默认非 JSON 模式
直接输出请求对象。

离线校验：

```powershell
powershell -ExecutionPolicy Bypass -File scripts/run_candidate_application_executor.ps1 `
  -Command validate-request `
  -RequestFile work/candidate_application_executor/request.json
```

## 只运行预填

```powershell
powershell -ExecutionPolicy Bypass -File scripts/run_candidate_application_executor.ps1 `
  -Command run-preview `
  -RequestFile work/candidate_application_executor/request.json
```

首次使用独立浏览器配置时，用户需要在可见浏览器窗口中自行登录目标招聘平台。
执行器的域名白名单只包含插件声明的平台域名，不能跳转 Gmail、邮箱或其他网站。
`run-preview` 生成快照后立即关闭会话，因此永远不会执行最终投递。

## 在同一会话中等待桌面批准

```powershell
powershell -ExecutionPolicy Bypass -File scripts/run_candidate_application_executor.ps1 `
  -Command run-review-session `
  -RequestFile C:\path\to\<preview_id>.json `
  -OutputFile work\candidate_application_executor\latest_preview_result.json
```

执行器完成预填后把结果写入 `OutputFile`，同时保持独立浏览器窗口，默认最多等待
12 小时。此时在桌面端选择原请求和该结果文件进行审查。桌面端只在以下条件全部成立时
发放凭证：

- 草稿、岗位、候选人画像、分析上下文、插件、任务提示词和附件哈希仍未变化；
- 结果文件与可信 SQLite 中由执行器登记的快照一致；
- 当前网址等于批准的岗位网址，且最终外部动作控件唯一；
- 用户在桌面端看到页面详情并点击确认。

手动凭证覆盖当前等待会话且只能消费一次。执行器在点击前重新计算字段、页面和控件指纹，
随后先消费凭证再点击一次。崩溃、页面变化、结果不明确或重复执行都不会自动重试。

## 24 小时限额自动模式

在桌面端选择一个 BOSS 岗位作为平台范围基准，点击“开启24小时限额自动模式”，设置：

- 允许的岗位名称关键词；
- 24 小时内自动投递上限；
- 24 小时内自动发起 HR 沟通上限。

在授权范围内生成自动请求：

```powershell
career-agent applications preview <draft_id> `
  --automation-campaign <campaign_id> `
  --resume C:\path\resume.pdf > work\candidate_application_executor\request.json
```

有效自动授权可以替代逐岗位草稿批准，但草稿内容、岗位 JD、候选人事实、分析上下文和
简历版本仍必须是当前版本。执行一个自动请求：

```powershell
powershell -ExecutionPolicy Bypass -File scripts/run_candidate_application_executor.ps1 `
  -Command run-auto `
  -RequestFile work\candidate_application_executor\request.json
```

`run-auto` 完成预填后会按最终控件区分“投递”和“HR沟通”，原子占用对应额度，然后立即
复核页面并执行一次，不需要逐岗位弹窗或输入确认语。桌面端的“暂停全部自动投递/沟通”
会阻止之后尚未占用额度的新动作。

BOSS 请求还必须带有浏览器伴侣记录的“用户手动打开单页快照”来源证明。后台不会为了补齐
这项证明自动打开、刷新或滚动 BOSS 页面，也不会把普通搜索结果或历史网址冒充当前快照。
桌面端“查看发送台账”可在本地显示公司、岗位、实际绑定的发送文字、状态、结果和时间，
因此查看发送历史不依赖再次打开 BOSS。

常驻控制器已经接通：

`多方向探索 → 去重 → 事实当前性检查 → 评分/硬缺口筛选 → 当前草稿 → 自动请求 →
run-auto → 页面结果确认 → 职业进度写回`。

候选人沟通链路也已接通：

`项目浏览器未读会话轮询/浏览器伴侣快照 → 历史基线 → 新入站去重 → 岗位唯一绑定 →
HR 要求台账 → 风险白名单 → 固定文本请求 → HR 消息额度 → run-auto → 发送结果确认`。

全天控制、试用前自检和故障恢复见
`docs/candidate_automation_runbook.md`。

## 三层提交防护

1. 插件提示词要求到最终外部动作前停止。
2. 执行动作层替换 `click` 和 `input`：
   - 阻止提交申请、投递简历、发送消息、立即沟通；
   - 阻止账号创建、密码重置和发送验证码；
   - 阻止密码、OTP、身份证和护照等敏感输入；
   - 移除任意 JavaScript 执行、键盘 Enter、搜索和文件写入动作。
3. 最终动作层要求：
   - 目标页面和岗位绑定不变；
   - 最终控件唯一；
   - 表单字段指纹、页面网址和最终控件哈希不变；
   - 手动模式由用户在可信界面点击确认，自动模式匹配有效时段和剩余额度；
   - 每个最终动作仍使用内部一次性随机凭证，自动模式无需等待人工输入；
   - 请求绑定的动作类型必须与页面唯一最终控件一致，HR 消息不能退化成投递动作；
   - HR 回复绑定最新入站消息指纹、固定回复文本哈希和指定自动授权；
   - 凭证在点击前消费，结果不明确时进入人工检查，不能自动重试。

本地 CLI 公开 `run-review-session`，但不接受原始“提交”命令，也不能自行生成批准凭证。
批准只存在于桌面可信界面；Codex、MCP、HTTP API 和平台插件均不能批准或绕过单次凭证。

自动化测试已覆盖完整控制协议和真实 `browser-use 0.12.9` 动作注册。因为测试环境
没有用户的平台账号与模型密钥，本次没有对真实 BOSS 账号执行投递；首次实站使用仍应
先用测试岗位逐字段核对，遇到平台 DOM 变化时更新声明式插件或控件识别规则。

## 测试

```powershell
powershell -ExecutionPolicy Bypass -File scripts/run_candidate_application_executor_checks.ps1
```

全天候候选人链路的完整回归：

```powershell
powershell -ExecutionPolicy Bypass -File scripts/run_candidate_automation_checks.ps1
```
