# 职途同行 · 求职智能体工作台

职途同行是一套本地优先的求职工作台，覆盖岗位与公司研究、候选人证据管理、简历版本、面试训练、沟通草稿、受控网申和多智能体运行边界。系统把“模型建议”“用户确认事实”和“外部动作”分开保存，默认只读，任何投递或沟通都必须经过明确授权与人工复核。

## 公开版包含

- `apps/desktop_reply_agent`：候选人工作台、Web 前端和本地核心服务；
- `apps/career_agent_api` 与 `apps/career_agent_mcp`：受控 API / MCP 边界；
- `services/candidate_application_executor`：带审批和幂等约束的执行器；
- `services/reliable_multi_agent_runtime`：可靠任务运行时；
- `packages/codex_skills`：可复用的求职工作流技能；
- 合成数据测试、架构文档和安全验收脚本。

## 隐私与安全边界

这个公开版不包含真实简历、姓名、邮箱、手机号、求职偏好、聊天记录、岗位收藏、浏览器资料、Cookie、数据库、API 密钥、录屏或本机运行目录。示例中的联系方式均为合成测试夹具。

真实招聘平台控制默认关闭。登录、验证码、身份验证、投递和沟通必须由项目自己的受控执行器处理；不要把通用浏览器自动化当作生产授权。使用者应遵守目标平台条款和所在地法律。

## 快速开始

```powershell
python -m venv .venv
& .\.venv\Scripts\python.exe -m pip install -e ".\apps\desktop_reply_agent[desktop,dev]"
Copy-Item .env.example .env
```

启动与模块说明见 [桌面工作台文档](apps/desktop_reply_agent/README.md)。默认配置不启用真实外发。

## 许可

自有代码按 MIT License 发布；第三方组件仍受各自许可证约束，详见 `THIRD_PARTY_NOTICES.md` 及各模块说明。
