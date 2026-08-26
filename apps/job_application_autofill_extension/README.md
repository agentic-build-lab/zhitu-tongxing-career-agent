# 网申助手内部基础回退

这是求职系统独立实现的 Chrome / Edge Manifest V3 基础回退版本，不是普通用户的日常安装入口。日常使用统一安装 `D:\ChatGPT\求职者系统\apps\openjobautofill_controlled`；本目录只用于兼容回归、独立实现演进和主助手故障诊断。

## 维护人员临时安装

1. 打开 `chrome://extensions/` 或 `edge://extensions/`。
2. 开启“开发者模式”。
3. 点击“加载已解压的扩展程序”。
4. 仅在回归或诊断时选择 `D:\ChatGPT\求职者系统\apps\job_application_autofill_extension`。

## 使用

1. 在求职系统进入“平台连接中心 → 网申资料”。
2. 导入 PDF、DOCX、文本、Markdown，或兼容的本机资料 JSON。
3. 确认提取草稿后，点击“生成 D 盘助手资料”。
4. 在扩展中导入界面显示的 D 盘 `candidate-application-profile.json`。
5. 可选：在扩展中保存一份不超过 10MB 的默认 PDF / DOCX 简历。
6. 打开网申页面，点击“扫描并预填当前页面”。
7. 逐项检查绿色和橙色字段，再由本人提交。

## 安全边界

- 只有本人点击扩展后才获得当前标签页权限；没有 `<all_urls>` 常驻权限。
- 不使用 `fetch`、`XMLHttpRequest` 或 `WebSocket`。
- 不点击提交、下一步、登录或验证码按钮。
- 证件、出生、性别、民族、政治面貌、婚姻、健康、家庭、背景调查和声明类字段只标记待确认。
- BOSS 与智联域名被明确阻止，继续使用求职系统已有的受控连接器。
- 弹窗和结果不显示候选人的姓名或实际字段值。

## 开源调研来源

本扩展为本项目独立实现。设计调研参考了 OpenJobAutofill（MIT）和 Resume Bridge（MIT）的本地资料目录、规则优先、低置信度待确认与人工提交模式；没有复制其源码。详见 `THIRD_PARTY_RESEARCH.md`。
