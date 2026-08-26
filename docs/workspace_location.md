# 工作区与存储位置

三个产品已经拆分为互不依赖的独立工作区：

- 求职者系统：`D:\ChatGPT\求职者系统`
- 招聘者助手：`D:\ChatGPT\招聘者助手`
- 自动化客服系统：`D:\ChatGPT\自动化客服系统`

各产品的规范运行数据目录：

- 求职者系统：`D:\ChatGPT\candidate_system_data`
- 招聘者助手：`D:\ChatGPT\招聘者助手运行数据`
- 自动化客服系统：`D:\ChatGPT\自动化客服系统\work\customer_service_workspaces`

## 约束

- 各产品只从自己的源码根目录、虚拟环境、前端依赖和数据目录启动，不使用跨产品目录联接。
- 后续源码、文档、测试产物、构建产物、缓存和临时文件统一保存在对应的 D 盘产品工作区。
- 候选人姓名不得在招聘者界面、日志、摘要或证据投影中暴露；只使用脱敏后的稳定候选人标识。
- 旧 C 盘工作区和跨产品兼容联接不再作为入口，也不保留第二份项目数据。
- 桌面 `.lnk` 文件位于 Windows 桌面属于必要的系统入口；其启动器、工作目录和项目图标资源不得依赖其他产品目录。
- Windows、Codex、Python 等系统运行时的固定安装目录不属于项目文件，不在迁移范围内。

## 稳定入口

- 求职者系统：`D:\ChatGPT\求职者系统\scripts\products\open_candidate_workspace.ps1`
- 招聘者助手：`D:\ChatGPT\招聘者助手\scripts\open_recruiter_workspace.ps1`
- 自动化客服系统：`D:\ChatGPT\自动化客服系统\scripts\open_customer_service_workspace.ps1`
