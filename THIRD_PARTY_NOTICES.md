# 第三方代码与许可证清单

本清单只记录求职者系统中直接纳入或改造过代码的上游项目。普通 Python、JavaScript 依赖的版本和许可证元数据由各自的 `pyproject.toml`、`package.json` 与锁文件维护；只用于调研、没有复制源码的项目不列为代码来源。

## OpenJobAutofill

- 用途：企业官网与 ATS 长表网申的字段扫描、控件识别和兼容填写内核。
- 上游：https://github.com/Br1an67/OpenJobAutofill
- 固定提交：`005eda98841b3671ead615ebfde5922f0dfd7c36`
- 许可证：MIT。
- 本地许可证：`apps/openjobautofill_controlled/LICENSE`
- 来源与改动记录：`apps/openjobautofill_controlled/UPSTREAM.md`
- 产品边界：主界面、资料导入、简历附件、安全门、BOSS/智联隔离以及禁止自动下一步和最终提交均由本项目维护。

## LangHire

- 用途：候选人平台插件的声明式 YAML 注册器与 SQLite 站点操作经验记忆设计。
- 上游：https://github.com/jaimaann/LangHire
- 固定提交：`e43d8faeaabe330a42697f02404580488d12088a`
- 许可证：MIT。
- 本地许可证：`packages/candidate_platform_plugins/src/candidate_platform_plugins/third_party/langhire_mit_license.txt`
- 使用边界：没有直接嵌入上游完整投递主循环；本项目只生成受限的预览任务，并保留自己的授权、审计和最终提交边界。

## 保留规则

- 分发包含上述代码或其实质性部分的版本时，必须同时保留对应版权声明和 MIT 许可证全文。
- 许可证文件不作为普通用户界面入口，但必须进入源码包、备份和发布包。
- 删除来源说明不会改变代码来源；只有完成独立替换并通过来源审计后，才能从当前发布包撤下相应第三方条目。
