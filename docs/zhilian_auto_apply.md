# 智联独立自动投递运行器

## 目标

该运行器不依赖 Codex 常驻。它使用智联项目专属 Chrome 登录态，依次完成岗位搜索、详情核验、规则筛选、去重、单次投递和平台回显确认。

默认配置为：

- 目标方向：AI Agent、智能体、大模型应用、RAG、Python/FastAPI AI、AI 全栈和大模型评测；
- 月薪下限 10,000 元；
- 更新时间最多 62 天；
- 非远程岗位仅北京；只有详情明确写出远程办公、居家办公、在家办公、线上办公、可远程、支持远程或全远程时，才允许全国投递；
- 相关性最低阈值为 1：核心方向、相邻技术栈，或标题为 AI/人工智能且属于开发、工程、算法、模型、平台、全栈、产品、数据、评测、测试、自动化、研发等技术岗位均可进入投递池；
- 销售岗位一律不投，标题含“销售”时直接跳过；
- 两次投递点击至少间隔 30 秒；
- 每轮最多处理 200 个结果并滚动加载最多 20 轮；持续执行至当前搜索池及刷新池耗尽，或遇到全局安全阻断；
- 只使用 `简历（1）.pdf`，并校验固定 SHA-256；
- 不发送聊天消息，不操作 BOSS，不修改个人资料，不上传其他附件。
- 智联与 BOSS 使用独立控制状态、独立审批账本和独立浏览器档案，可以跨平台同时运行。
- 每个平台内部仍由一个发送器串行执行；不会在同一平台并发点击或自动重试结果不明的动作。

## 安全状态机

1. `configure` 只保存“智联 + application”范围，保持智联独立开关关闭，不修改 BOSS。
2. `login` 打开项目专属浏览器，由账号所有者人工完成登录或验证。
3. `dry-run` 只发现、打开详情和筛选，不点击投递。
4. `arm` 要求账号所有者输入固定确认词，只开启智联申请范围；本命令不打开网页，也不修改 BOSS。
5. `run` 只有在智联独立开关生效、独立活动额度匹配智联仅投递范围时才可执行。
6. 每个岗位必须具备唯一、可用的“立即投递”按钮。
7. 点击前先消费一次性活动额度并记录 `click_started`。
8. 只有“已投递”“投递成功”或求职进展中的“成功投递”算成功。
9. 点击后结果不明确会记录 `unknown` 并永久跳过该岗位，不自动重试；其他岗位继续串行处理。
10. 登录失效、验证码、真人验证、访问受限、风控或页面结构变化仍会立即停止整条运行链。

## 使用

所有命令从项目根目录执行：

```powershell
.\scripts\control_zhilian_auto_apply.ps1 -Command configure
.\scripts\control_zhilian_auto_apply.ps1 -Command doctor
.\scripts\control_zhilian_auto_apply.ps1 -Command login
.\scripts\control_zhilian_auto_apply.ps1 -Command dry-run
.\scripts\control_zhilian_auto_apply.ps1 -Command status
```

如果 Windows 提示“禁止运行脚本”，用当前进程级的绕过方式调用，不修改系统执行策略：

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass `
  -File '.\scripts\control_zhilian_auto_apply.ps1' -Command doctor
```

真实运行前，账号所有者还需要在可信本地界面明确开启智联独立开关。开关关闭时，`run` 会在打开招聘网页之前失败关闭。

```powershell
.\scripts\control_zhilian_auto_apply.ps1 -Command arm `
  -Confirmation I_AUTHORIZE_ZHILIAN_APPLICATION_ONLY
.\scripts\control_zhilian_auto_apply.ps1 -Command run
```

结束、暂停或发现任何异常时关闭智联独立开关：

```powershell
.\scripts\control_zhilian_auto_apply.ps1 -Command disarm
```

`arm`、`disarm` 都只改变智联本地控制状态，不访问智联，也不改变 BOSS 的开关、运行时或审批账本。BOSS 正在运行时可以直接启动智联。

配置文件位于 `config/zhilian_auto_apply.json`。修改薪资、时间、搜索词、投递间隔或目标数量后，先重新运行 `configure` 和 `doctor`。

## BOSS + 智联一键并行启动

项目根目录提供两个可以直接双击的入口：

- `一键启动_BOSS和智联.cmd`：完成本地安全授权，保留已经正常运行的 BOSS 进程，并补启动缺少的 BOSS/智联独立进程；
- `一键停止_BOSS和智联.cmd`：先关闭两边的本地授权，再让两个进程在下一次安全检查处自然退出，不强杀浏览器。

也可以从 PowerShell 使用同一个控制器：

```powershell
.\scripts\control_parallel_job_automation.ps1 -Action status
.\scripts\control_parallel_job_automation.ps1 -Action start
.\scripts\control_parallel_job_automation.ps1 -Action stop
```

启动动作是“一键授权 + 一键拉起两个进程”，但不会绕过登录、验证码、真人验证或风控。单个 unknown 只隔离对应岗位，登录或安全风险才停止对应外写链；一键启动不会换号、自动重试或绕过平台限制。运行日志写入 `output/runtime_logs/`。

## 无需 Codex 常驻

`run` 本身就是独立进程，Codex 退出后不影响它。BOSS 与智联分别拥有进程级单实例租约，因此可以各运行一个，但不能为同一平台重复启动多个发送器。需要登录 Windows 后自动启动智联时，可安装专用计划任务；安装动作不会开启智联开关，也不会访问智联：

```powershell
.\scripts\manage_zhilian_auto_apply_startup.ps1 -Action install
.\scripts\manage_zhilian_auto_apply_startup.ps1 -Action status
```

智联独立开关打开后可随时手动启动、停止该任务：

```powershell
.\scripts\manage_zhilian_auto_apply_startup.ps1 -Action start
.\scripts\manage_zhilian_auto_apply_startup.ps1 -Action stop
```

运行会在成功投满目标数量、合格岗位耗尽或触发安全停止条件后自行结束。计划任务采用 `IgnoreNew`，不会同时启动第二个投递器；本地账本另有单发送器租约作为第二重防并发保护。

## 运行边界

- 30 秒是两次外部点击之间的最小间隔，不使用并发点击。
- 搜索和详情页可以批量读取，投递始终串行。
- BOSS 与智联可以跨平台并行；这不会改变任一平台内部的串行规则。
- 智联正式搜索和投递使用屏幕外后台 Chrome，避免反复弹窗，同时保持网站的正常页面结构；只有人工登录、验证码或真人验证才打开可见专用窗口。
- 项目浏览器固定使用直连参数，不改动系统 VPN 或代理。
- 智联页面变化后需要更新选择器并重新执行 `dry-run`，不能用盲点坐标补点。
