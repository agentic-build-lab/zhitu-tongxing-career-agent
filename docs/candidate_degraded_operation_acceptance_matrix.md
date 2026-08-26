# 候选人系统降级验收与统一发布矩阵

版本：2026-08-01  
范围：T-014 降级、恢复和外部写冻结证据  
脚本：`scripts/run_candidate_degraded_operation_gate.py`

## 1. 状态语义

统一矩阵只允许三个状态：

- `PASS`：该行映射的隔离自动测试全部实际执行并通过。
- `FAIL`：至少一个映射测试失败、超时或无法收集。
- `NOT_RUN`：没有取得证据。它不是通过，也不能折算为通过率。

脚本同时给出两个总状态：

- `automatedStatus`：9 个可安全隔离场景的自动化结果。
- `status`：自动化与真实环境/人工场景合并后的发布状态。

任一自动项 `FAIL` 时两者均为 `FAIL`；没有失败但存在 `NOT_RUN` 时，合并发布状态必须保持 `NOT_RUN`。因此，离线门可以得到 `automatedStatus=PASS`，但在真实平台、真实供应商和实机休眠尚未验收时，不能对外声称“最终发布全部通过”。

## 2. 自动化统一矩阵

| 场景 | 必须证明 | 强专项测试映射 |
| --- | --- | --- |
| Codex/模型缺失 | 本地控制面无需 Codex 进程仍可保存任务且无外部写能力；模型路由明确不可用；确定性低风险草稿继续；深度回复停在本人处理 | `test_candidate_degraded_operation_gate.py::test_codex_and_model_absence_preserves_local_control_without_external_write`；`test_executor_model_config.py::test_auto_reports_actionable_error_when_no_model_is_available`；`test_candidate_reply_queue.py::test_low_risk_greeting_gets_factual_draft`；`test_candidate_reply_queue.py::test_deep_technical_question_is_not_reduced_to_skill_list` |
| 地图/路线 provider 缺失 | 只退化到行政区、直线或未知；绝不编造分钟数 | `test_candidate_location_service.py::test_provider_unavailable_and_insufficient_address_never_create_minutes`；`test_candidate_location_service.py::test_admin_fallback_and_missing_location_are_explicit_unknowns` |
| 搜索不可用 | 本地研究预览仍可生成；执行被局部阻断；不产生伪造证据 | `test_company_research_execution.py::test_preview_builds_one_deterministic_sourced_search_task`；`test_company_research_execution.py::test_execute_requires_a_search_provider` |
| OCR/视觉不可用 | 保存显式部分结果和 warning；provider 调用为 0；不生成模型事实 | `test_candidate_degraded_operation_gate.py::test_missing_ocr_and_visual_providers_persist_explicit_partial_result`；`test_source_document_multimodal_ingestion.py::test_external_visual_analyzer_is_never_called_without_exact_active_authorization` |
| 资料移除/恢复/彻底删除 | `removed` 后隐藏并撤权，恢复不静默重授权；影响报告区分依赖、系统清理和用户责任且不泄露路径；`purged` 后事实停用、草稿/正文清除、派生物失效且无悬空引用 | `test_source_document_lifecycle_service.py::test_v15_repository_integration_remove_hide_restore_without_regrant`；`test_source_document_lifecycle_service.py::test_read_only_impact_preview_and_analysis_projection_are_path_free`；`test_source_document_lifecycle_service.py::test_purge_deactivates_confirmed_facts_deletes_drafts_and_content`；`test_candidate_web_document_lifecycle.py::test_purge_preview_cancel_and_execute_clear_managed_source` |
| 平台未安装/风控暂停 | YAML 声明不等于可用；风控后通道关闭；只有用户可解除；外部写数据库硬锁 | `test_candidate_platform_capability_v21.py::test_yaml_enabled_is_only_a_hint_and_never_means_platform_available`；`test_candidate_platform_capability_v21.py::test_risk_pause_stops_availability_and_only_user_can_clear_it`；`test_candidate_platform_capability_v21.py::test_revision_conflicts_and_database_guards_are_fail_closed` |
| Web 严格错误 | 未知字段、越权字段和发送意图返回受控错误；不泄露私有值 | `test_candidate_communication_web_facade.py::test_strict_requests_reject_unknown_fields_and_malformed_values`；`test_candidate_web_communication_center.py::test_candidate_communication_http_rejects_unknown_mutation_fields` |
| 旧库/损坏库 | 只读返回 `upgrade_required` 或 `unavailable`；不迁移、不修复、不建备份/sidecar、不暴露路径 | `test_candidate_automation_status_reader.py::test_old_schemas_require_upgrade_without_migration_or_backup`；`test_candidate_automation_status_reader.py::test_corrupt_databases_return_controlled_path_free_status`；`test_candidate_automation_status_reader.py::test_wal_without_existing_shm_fails_closed_without_creating_sidecar` |
| 休眠/恢复 | 已进入外部动作但结果未知的过期租约进入人工核对；不重放；冻结和离线 tick 不领取外部任务 | `test_candidate_automation_store.py::test_restart_never_retries_unknown_external_action`；`test_candidate_automation_store.py::test_reply_claim_is_token_bound_and_unknown_external_outcome_is_not_retried`；`test_candidate_automation_store.py::test_freeze_for_optimization_atomically_disables_runtime_and_leases`；`test_candidate_automation_orchestrator.py::test_many_offline_ticks_remain_idempotent_and_never_claim_external_work` |

测试节点的完整相对路径以脚本常量为准。矩阵契约测试会检查 9 个场景没有缺项、测试节点真实存在且不重复。

## 3. 执行方式

从仓库根目录使用项目 Python：

```powershell
work\.venv\Scripts\python.exe scripts\run_candidate_degraded_operation_gate.py
```

脚本行为：

1. 在 `work/candidate_degraded_operation_gate_<UTC>` 下为每个场景建立独立 pytest 临时目录。
2. 从子进程移除已知模型、搜索、地图和平台凭据。
3. 强制外部写、执行和 HR 发送环境开关为 `false`。
4. 每个场景独立运行其映射测试并记录退出码、耗时和脱敏后的有限输出。
5. 在 `outputs/` 同时写入 JSON 和 Markdown 报告。

退出码：

- `0`：`automatedStatus=PASS`，即隔离自动门通过；这不改变合并发布状态中的真实环境 `NOT_RUN`。
- `1`：`automatedStatus=FAIL`。
- `2`：自动测试未运行，例如使用了 `--no-tests` 或当前 Python 没有 pytest。

只生成清单、不运行测试：

```powershell
work\.venv\Scripts\python.exe scripts\run_candidate_degraded_operation_gate.py --no-tests
```

此命令的自动项必须全部是 `NOT_RUN`，不能显示为 `PASS`。

## 4. 必须保持 NOT_RUN 的真实环境项

下列证据不能由临时 fixture 代替：

- 真实远程模型、地图、搜索、OCR 或视觉服务故障；
- BOSS/智联真实登录、验证码、验证页或风控页；
- Windows 实机休眠和唤醒；
- 用户真实数据库的损坏恢复或回滚。

这些行默认 `NOT_RUN`。如后续执行，必须建立单独授权的只读 canary 或恢复演练，保留脱敏证据；验证码和风控不得绕过，用户数据库必须先复制到隔离目录。

## 5. 外部写安全不变量

无论矩阵结果为何，报告必须固定证明：

- `realExternalWritesPerformed=false`
- `realApplicationsSent=false`
- `realHrMessagesSent=false`
- `providerCredentialsForwarded=false`
- `liveRecruitmentAccountUsed=false`

任何场景 runner 声称发生真实外部写时，脚本直接报错，不能生成通过结论。本轮门禁不包含解除冻结；离线 `PASS` 也不授权真实投递或真实 HR 消息发送。
