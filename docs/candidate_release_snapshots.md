# 候选人系统源码快照与回滚

当前完整发布流程见[最终发布验收运行手册](candidate_final_acceptance_runbook.md)，数据库 v13→v21 的备份、恢复和有损逆向迁移见[迁移手册](candidate_schema_migration_backup_restore.md)。本文件只说明源码快照。

每个优化批次通过 `scripts/create_candidate_release_snapshot.py` 生成只包含源码、测试、迁移、文档、配置示例、项目操作技能和任务书的 ZIP。快照不会包含运行数据库、浏览器状态、依赖目录、构建产物、缓存、日志、密钥或 `.env` 私密配置。

## 创建批次快照

先完成该批次的测试和前端构建，再在项目根目录运行：

```powershell
& "work/.venv/Scripts/python.exe" scripts/create_candidate_release_snapshot.py `
  --label batch_a
```

标签必须使用小写 `snake_case`。产物写入 `outputs/snapshots/`：

- `.zip`：源码快照，内含 `snapshot_manifest.json`；
- `.json`：外部清单、每个文件的 SHA-256 及 ZIP 的 SHA-256；
- `.md`：供人工核对的摘要。

脚本使用排他创建模式，不覆盖同名快照；单个源码文件超过 50 MiB 时失败关闭。

## 验证与恢复

1. 对照同名 `.json` 校验 ZIP 的 SHA-256。
2. 在新的空目录解压，不要覆盖正在运行的项目目录。
3. 按 ZIP 内 `snapshot_manifest.json` 校验文件清单和逐文件 SHA-256。
4. 重新执行项目 bootstrap、测试和前端构建；依赖、数据库和浏览器状态不从源码快照恢复。
5. 经人工核对后，再将需要回滚的源码变更应用到活动项目。

快照是源码回滚点，不是运行数据备份。职业数据库迁移前备份由数据库迁移机制单独生成和验证，两者不能互相替代。

当前 Career 目标 schema 为 v21。恢复源码到旧版本不会自动把 v21 用户数据库安全降级；应先在隔离副本上验证版本兼容性，活动数据库优先恢复与该源码匹配的已验证备份。

## 自动检查

`scripts/test_create_candidate_release_snapshot.py` 覆盖私密文件、运行数据库、浏览器配置、依赖缓存和密钥文件排除规则。该测试已进入本地质量门和 Windows CI。
