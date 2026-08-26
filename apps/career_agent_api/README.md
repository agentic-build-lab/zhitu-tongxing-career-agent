# AI职业代理本地API

该应用把现有职业画像、岗位库、技能缺口、Codex工作队列和投递草稿能力暴露为稳定HTTP接口，供本地前端、Codex和现有MCP适配器复用。

## 安全边界

- 只允许监听 `127.0.0.1`、`::1` 或 `localhost`。
- 除 `/healthz` 外，所有接口都需要Bearer访问令牌。
- 默认不启用CORS。
- 当前没有真实消息发送、真实投递、申请提交或草稿批准接口。
- 所有Codex工作项和产物继续写入现有审计记录。
- API任务与产物写入固定记录为 `codex`，请求体不能伪装成 `user` 或 `system`。
- 请求体由ASGI层流式累计并在1MB处中止；嵌套JSON还受统一深度、键数、数组和字符串长度限制。Uvicorn访问日志关闭，响应禁止缓存。
- 完成、失败、取消已领取任务或写入产物必须携带本次领取返回的一次性 `claim_token`；长任务可续租，旧令牌失败关闭。
- 完成任务前必须已有匹配的结构化产物或权威领域状态；岗位分析产物会验证评分结构与证据作用域并同步写入正式评分表。

## 安装

在项目虚拟环境中执行：

```powershell
work\.venv\Scripts\python.exe -m pip install -e apps\desktop_reply_agent
work\.venv\Scripts\python.exe -m pip install -e "apps\career_agent_api[dev]"
```

该安装只拉取轻量职业核心依赖；只有运行Tkinter/OCR/Playwright桌面端时才安装 `desktop-reply-agent[desktop]`。

## 启动

```powershell
work\.venv\Scripts\career-agent-api.exe
```

未配置固定令牌时，启动器会生成一次性随机令牌并打印在当前终端。服务重启后令牌会变化。

如需固定令牌，只在当前PowerShell会话中设置：

```powershell
$env:CAREER_AGENT_API_TOKEN = "请替换为至少24位的随机令牌"
work\.venv\Scripts\career-agent-api.exe
```

默认地址：

- API：`http://127.0.0.1:8765`
- 交互文档：`http://127.0.0.1:8765/docs`
- OpenAPI：`http://127.0.0.1:8765/openapi.json`

请求示例：

```powershell
$headers = @{ Authorization = "Bearer $env:CAREER_AGENT_API_TOKEN" }
Invoke-RestMethod -Headers $headers -Uri "http://127.0.0.1:8765/api/v1/jobs?query=Agent"
```

## 当前接口

- 系统状态与能力边界
- 职业画像读取
- 岗位列表、搜索和详情
- 单岗位统一决策档案：`GET /api/v1/jobs/{opportunity_id}/decision-dossier`
- 有来源的岗位详情结构化写回（不允许修改公司名或岗位名）
- 岗位投递准备度
- 技能学习缺口
- 仅本地投递草稿生成
- Codex任务入队、领取、续租、查询、完成、失败与取消
- Codex结构化产物写回
- 确定性单岗位工作流，以及无需岗位ID的组合级规划与安全推进
- 规则评分与Codex深度分析分层；深度分析总分由服务端按当前用户权重统一重算
- SQLite健康检查与一致性备份
- 简历文档、修订、岗位版本、Codex待核对新修订和版本差异
- 面试会话、事实上下文、结构化题库、AI候选人示范、评分与复盘报告
- Offer记录、草稿版本、带来源的未复核声明、已确认版本测算和多Offer比较

决策档案严格只读，统一返回岗位、候选人已确认事实、结构化要求映射、研究证据分级、薪资与面试条件、风险、准备度、确定性工作流和语义指纹；它不会触发浏览器、模型、消息或投递动作。

简历、面试和Offer写接口同样固定为Codex权限：不能批准简历，不能写入真人用户答案，不能复核/决议/确认Offer。简历HTTP投影不返回姓名或联系方式，本地受保护内容块会在服务端原样保留。

MCP适配器应直接调用 `CareerAgentGateway`，不应反向解析HTTP响应或直接访问SQLite。
