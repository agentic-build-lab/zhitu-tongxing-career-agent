# 候选人端招聘平台插件契约

> 发布状态提示：插件清单只描述能力意图，不是平台运行真值。当前状态字段和实站证据规则见[平台能力状态说明](candidate_platform_capability_status.md)。智联目前仅通过离线 HTML 样本和假浏览器运行时验证，尚未完成真实账号登录或当前实站 DOM 验证，不能宣称真实可用。

候选人端现已支持声明式第三方平台插件。插件格式沿用并改造自
[LangHire](https://github.com/jaimaann/LangHire) 的 YAML 注册器与站点记忆设计，
固定参考提交为 `e43d8faeaabe330a42697f02404580488d12088a`，许可证见包内
`third_party/langhire_mit_license.txt`。

## 当前边界

- 只接受 `countries: [CN]`，不启用国际岗位平台。
- 插件只能声明平台信息、HTTPS 域名、筛选项、能力和提示词，不能加载 Python、
  JavaScript、远程脚本或浏览器扩展代码。
- 平台网址、登录网址、搜索网址和岗位网址都必须落在 `allowed_domains` 中。
- 默认工作方式是预览：允许读取页面、预填字段和选择附件，但必须停在最终提交、
  发送消息、发送简历、确认报名等外部写入动作之前。
- 登录、验证码、账号创建、密码重置、身份核验和未知问题始终交给用户。
- 插件批准不等于单次投递批准。岗位、简历、候选人事实或页面内容变化后，都需要
  重新预览和批准。
- YAML 的 `enabled` 只映射为 `yamlEnabledHint`；不能把平台推进为 installed、logged-in、tested、prefill 或 communication。
- v21 平台连接器只提供读取/预览操作，`externalWritesEnabled` 固定为 false；“可预填”和“可沟通”都不包含最终提交或发送。

## 插件示例

```yaml
name: example_cn
display_name: 国内示例平台
version: "1.0.0"
author: your_name
countries: [CN]
website: https://jobs.example.cn
allowed_domains: [example.cn]
capabilities: [collect_jobs, fill_application, upload_resume, contact_hr]
requires_login: true
login_url: https://jobs.example.cn/login
search_url: "https://jobs.example.cn/search?q={title}"
collection_prompt: |
  打开 {search_url}，最多采集 {max_jobs} 个岗位，不投递、不发送消息。
apply_prompt: |
  打开 {job_url}，使用已确认资料 {profile} 预填表单，在最终提交前停止。
```

允许的采集模板字段为 `search_url`、`title`、`titles`、`location`、`locations`、
`max_jobs`。允许的申请预览字段为 `job_url`、`job_title`、`company`、`profile`、
`resume_path`、`qa_bank`、`cover_letter`、`memories`。

## 使用

```powershell
candidate-platform-plugins list
candidate-platform-plugins validate C:\path\to\plugin.yaml
candidate-platform-plugins import C:\path\to\plugin.yaml
candidate-platform-plugins set-enabled example_cn false
```

内置的 `boss_jobs_candidate` 是首个国内插件。导入的插件保存在项目级应用数据目录，
不会覆盖内置插件；格式错误、未知模板变量、国际国家代码、越权域名或超大文件都会被拒绝。

## 与 LangHire 执行器的关系

LangHire 的原始执行器要求 Python 3.13，并允许代理直接提交、访问 Gmail 验证码、
自动创建或重置账号。当前主工程支持 Python 3.11/3.12，因此不把原始执行循环直接嵌入
主进程。我们直接复用了其中成熟且零侵入的注册器和 SQLite 经验记忆设计，并新增独立的
`candidate_application_executor` 进程，固定使用支持 Python 3.12 的
`browser-use 0.12.9`。它只能消费这里渲染出的 `preview_only` 任务。手动模式由桌面端
审查当前页面后确认一次；24 小时自动模式则由桌面端预先限定平台、岗位关键词、自动投递
额度和 HR 沟通额度。插件、MCP 或 HTTP API 不能自行扩大授权范围。
