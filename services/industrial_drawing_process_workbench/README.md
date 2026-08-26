# 工业图纸与工艺知识工作台（合成数据）

该项目由湃方科技“AI 应用开发工程师（Agent 方向）”的岗位要求驱动，验证 DXF/PDF 图纸解析、结构化实体、工艺知识引用、Agent 状态流和企业系统集成中的幂等/部分失败问题。它不是湃方或任何企业的客户项目，全部图纸、材料、工艺卡和接口均为自制合成数据或内存模拟。

## 工程能力

- 有界 ASCII DXF `TEXT/MTEXT` 子集解析，证据定位到实体 handle；
- 实际合成 PDF 图纸生成、文本解析和页码/行号证据定位；
- DXF/PDF 双来源的图号、版本、材料、尺寸、公差和特征一致性检查；
- 冲突直接拒绝，不自动选择“看起来更像正确”的值；
- 版本化合成工艺卡检索，工艺路线带知识引用和计划指纹；
- 状态流：`ingested → parsed → validated → knowledge_retrieved → process_planned → human_review_required`；
- 无知识匹配时 fail closed；所有工艺计划必须人工复核；
- CAD/PLM/MES/ERP 仅为内存 `MockEnterpriseAdapter`，展示幂等、异载荷冲突、事务外盒式记录、部分失败与逆序补偿；
- `production_write_allowed` 永远为 `false`，不存在真实企业连接或机床控制。

## 验证

在本目录使用包含 `reportlab`、`pypdf` 的 Python 环境执行：

```powershell
python scripts/build_synthetic_pdf.py --output ../../output/pdf/synthetic_pump_shaft_drawing_v1.pdf
python -m pytest -q -W error
$env:PYTHONPATH='src'
python -m industrial_drawing_process_workbench --output work/evaluation_report.json
```

最终合成 PDF 位于 `output/pdf/synthetic_pump_shaft_drawing_v1.pdf`，并需按 PDF 工作流渲染为 PNG 后人工检查。固定评测不代表真实 CAD 兼容性、OCR 能力、企业工艺正确性、生产集成或业务指标。

## 候选人确认门

候选人需要亲自运行全部验证，修改一个 DXF/PDF 解析标签，制造并修复一次版本或尺寸冲突，解释知识版本、幂等键、部分失败补偿和模拟接口边界，之后才能申请把实际完成的部分升级为个人作品事实。

