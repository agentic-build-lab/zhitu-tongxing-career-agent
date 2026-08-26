# 浏览器伴侣本机宿主

该程序通过Chrome Native Messaging连接浏览器伴侣扩展和本机动作队列。

当前版本强制执行以下限制：

- 数据库只允许保存 `dry_run` 动作；
- 宿主响应始终返回 `liveSendEnabled: false`；
- 扩展构建常量 `LIVE_SEND_BUILD_ENABLED` 为 `false`；
- 模拟预检只检查联系人、输入框和发送按钮，不修改DOM；
- 收藏、关注、投递和联系HR也只进入岗位动作预检，不导航、不点击；
- 只接收 `boss_jobs` 求职者端快照；招聘方平台标识、轮询、ACK 和预检全部拒绝；
- 任何声称已经修改DOM的预检结果都会被标记为安全违规。

当前宿主只承担求职者端白名单化本地传输，不保存 Cookie、密码或验证码，也不接受招聘者助手的数据或动作。

招聘方快照还必须携带由扩展在每个 Chrome 资料目录独立生成的 `captureProfileId`。宿主会校验其 UUID 格式并再次清洗快照；桌面招聘数据库只保存该值的哈希。该标识只隔离捕获来源，不能证明平台招聘账号，也不能开启任何动作。

## 构建

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File `
  apps\browser_companion_native_host\scripts\build_native_host.ps1
```

## 注册

本地扩展已经配置固定公开密钥，开发环境扩展ID为 `japcaioacdpmcmnaigfbgejdlgdhnece`。执行：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File `
  apps\browser_companion_native_host\scripts\register_native_host.ps1
```

注册脚本只写入当前用户的Chrome Native Messaging宿主注册项。执行前必须确认扩展ID属于本项目的本地扩展。

## 创建模拟消息

```powershell
browser-companion-actions enqueue-dry-run `
  --conversation test-conversation `
  --recipient 测试HR `
  --message "您好，我想进一步了解这个岗位。"
```

模拟消息最多进入页面预检，不会填写输入框或点击发送。

## Codex CLI

安装后可从任意目录调用：

```powershell
career-agent --json doctor
career-agent --json diagnostics create
career-agent --json diagnostics create --name local_diagnostic.zip
career-agent --json browser status
career-agent --json profile status
career-agent --json profile strategy
career-agent --json profile draft --input "C:\path\to\resume.pdf"
career-agent --json jobs sync-browser --platform boss_jobs --limit 50
career-agent --json jobs sync-detail --platform boss_jobs
career-agent --json jobs rescore
career-agent --json actions list --limit 10
career-agent --json actions enqueue-job-dry-run JOB_ID --action favorite_job
career-agent --json actions job-list --limit 10
career-agent --json jobs list --limit 20
career-agent --json research plan JOB_ID
career-agent --json research evidence-list JOB_ID
career-agent --json applications readiness JOB_ID
career-agent --json applications browser-plan JOB_ID
career-agent --json applications create-draft JOB_ID
career-agent --json applications list --job JOB_ID
career-agent --json codex status
career-agent --json codex seed-next-company
career-agent --json codex work next --actor codex
career-agent --json codex context --opportunity JOB_ID --purpose job_analysis
```

Codex 控制层使用带租约的工作队列、结构化上下文包、产物表和操作者审计。Codex 是主要推理者，DeepSeek 与智谱仅作为后备；真实投递和真实消息发送仍由独立权限门控制。

`--json`成功响应统一为 `{ok, command, data, meta}`，失败响应统一为 `{ok, command, error, meta}`。`meta.liveSendEnabled` 在当前构建中始终为 `false`。

`diagnostics create` 只会在项目 `outputs/diagnostics/` 生成严格脱敏的本地 ZIP，不接受任意输出路径，也不会上传文件。诊断内容不包含数据库原文件、凭据、Cookie、聊天/JD/草稿正文或候选人资料；任何安全门无法验证或内容扫描失败都会明确报告，不能伪装成安全状态。

本地写命令包括：岗位列表/详情快照同步、全量重评分、带来源的企业研究、岗位专属投递草稿、逐岗位本地批准，以及不会填写、点击或发送的模拟预检。草稿批准不等于真实投递，所有返回仍明确包含 `liveExecutionEnabled: false`。底层 `request read` 不提供任意SQL或真实动作入口。

## 动作派发可靠性

- 每次领取 `dry_run` 动作都会生成一次性 `dispatchToken`，并建立 120 秒租约。
- 扩展的 ACK 与预检结果必须同时绑定 `actionId + platformId + actionType + dispatchToken`；旧令牌、串平台和串动作结果都会被拒绝。
- 宿主崩溃或浏览器断开后，过期的 `dry_run` 最多重新派发 3 次，每次使用新令牌。
- 达到重试上限后进入 `manual_review`，不再自动派发。
- 即使未来引入真实动作，只要其结果无法确认，就会进入 `manual_review`，绝不自动重试。
- Native Messaging 入站消息上限为 2MB；派发令牌不会写入预检历史。
- 旧数据库会在启动宿主时自动补齐租约字段，无需手动删除数据库。
- 宿主为桥接数据库持久化随机 `instance_id`；桌面端同步游标同时绑定该身份。数据库被替换或重建后会从新实例安全读取，不会因沿用旧的递增 ID 而永久漏掉页面快照。
- 桥接表缺失、数据库损坏或读取失败会作为明确错误返回；桌面端显示错误并退避 60 秒，不再伪装成“没有新数据”。

以上机制只增强模拟预检链路的可恢复性；真实发送和真实岗位操作的构建常量仍固定为关闭。
