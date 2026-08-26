from __future__ import annotations

from build_boss_next_wave_2026_08_11 import CANONICAL_CLOSE, build


def _work_object(
    *,
    user: str,
    inputs: list[str],
    systems: list[str],
    actions: list[str],
    outputs: list[str],
    metrics: list[str],
    failures: list[str],
    checkpoint: str,
) -> dict[str, object]:
    return {
        "user": user,
        "inputs": inputs,
        "systems": systems,
        "candidateActions": actions,
        "outputs": outputs,
        "successMetrics": metrics,
        "failureModes": failures,
        "humanCheckpoint": checkpoint,
    }


TARGETS = (
    {
        "slug": "fifty_steps_remote_quant",
        "opportunity_id": "job_c62582112666b52a",
        "primary": "AIQ量化研究与Agent系统",
        "publication": "Fault Diagnosis System for Distribution Room Simulation Circuit Based on Random Forest Algorithm",
        "duties": [
            "使用Python脚本和平台API批量挖掘Alpha因子",
            "评估因子质量并形成可重复运行的研究结果",
            "在远程协作方式下持续交付研究产物",
        ],
        "requirements": ["Python基础", "量化因子研究", "数据与计算平台API使用"],
        "work_object": _work_object(
            user="量化研究团队及平台使用者",
            inputs=["行情与因子数据", "平台计算结果", "研究假设", "API返回"],
            systems=["Python研究脚本", "量化数据与计算平台", "回测与评测链路"],
            actions=["构造因子", "批量调用平台", "检查数据边界", "回测并比较结果"],
            outputs=["可复现因子定义", "研究结果", "回测与质量记录"],
            metrics=["因子有效性", "稳定性", "可复现性", "异常覆盖"],
            failures=["未来数据泄漏", "样本划分偏差", "平台调用异常", "不可复现"],
            checkpoint="由研究负责人确认数据口径、因子定义、评价指标和可交易性边界。",
        ),
        "primary_ids": ["Alpha因子研究", "平台API批处理", "回测与评测"],
        "primary_intersections": ["Python", "因子研究", "数据泄漏检查", "回测", "API", "测试"],
        "primary_proof": [
            "系统将因子发现、数据切分、泄漏检查、回测评估和结果复核组织成可重复运行的研究链路。",
            "当前实现包含42类工作流、52个工具定义和24类角色；编排、工具调用、因子研究与回测链路的46个聚焦测试通过。",
        ],
        "competition_ids": ["数据依赖", "变更影响", "原生验证"],
        "competition_intersections": ["Python", "MCP", "DataHub", "依赖分析", "测试"],
        "competition_proof": ["通过DataHub MCP读取元数据和血缘，生成变更材料后调用原生工具验证。"],
        "publication_ids": ["分类模型", "实验设计", "指标评估"],
        "publication_intersections": ["Random Forest", "准确率", "召回率", "F1", "方法比较"],
        "publication_proof": ["论文以随机森林完成故障诊断，并使用准确率、召回率和F1等指标评价结果。"],
        "message": (
            "您好，我做过多款智能体项目。和这个岗位最贴近的是我搭建的AIQ量化研究与Agent系统："
            "我把因子发现、数据切分、泄漏检查、回测评估和结果复核做成可重复运行的研究链路，当前包含42类工作流、52个工具定义和24类已实现角色。"
            "最近针对编排、工具调用、因子研究和回测链路跑过46个聚焦测试，全部通过。"
            "这些经验可以直接迁移到岗位里的Python脚本、平台数据与API批处理、Alpha因子筛选和质量复核，同时保留因子定义、输入和评测依据。\n\n"
            "我参加过多次项目型黑客松。在Build with DataHub: The Agent Hackathon中做过并提交了EvidenceGraph："
            "它会读取跨系统元数据和血缘，判断一次变更影响哪些数据、任务和模型，再生成变更材料并调用原生工具验证。"
            "这套做法可以迁移到因子研究：数据源、API或计算口径发生变化时，先定位受影响的因子和回测，再做针对性重跑，减少结果悄悄失真的风险。\n\n"
            "我还发表过《Fault Diagnosis System for Distribution Room Simulation Circuit Based on Random Forest Algorithm》，收录于2024 International Conference on HVDC（HVDC 2024）。"
            "论文用随机森林完成故障分类，并用准确率、召回率和F1等指标比较结果。"
            "这段研究训练可以迁移到因子评价：先固定样本和指标口径，再比较不同因子或参数的真实效果，避免只看单次收益就下结论。\n\n"
            + CANONICAL_CLOSE
        ),
    },
    {
        "slug": "mopide_remote_python_backend",
        "opportunity_id": "job_30da4a27bf71a067",
        "primary": "AIQ量化研究与Agent系统",
        "publication": "Fault Diagnosis System for Distribution Room Simulation Circuit Based on Random Forest Algorithm",
        "duties": [
            "通过AI自然语言协作完成Python后端开发",
            "使用云函数、数据库、缓存、对象存储和API网关支撑产品功能",
            "沉淀可复用提示与方法并处理不同缺陷",
        ],
        "requirements": ["Python后端", "AI辅助开发", "云端服务与接口", "持续在线协作"],
        "work_object": _work_object(
            user="产品用户与小型创业团队",
            inputs=["产品需求", "缺陷描述", "接口约束", "AI生成的代码变更"],
            systems=["Python后端", "云函数与API", "数据库和缓存", "自动化测试"],
            actions=["拆解需求", "实现接口", "验证生成代码", "定位缺陷", "沉淀复用方法"],
            outputs=["可运行后端功能", "接口与测试", "可复用任务说明"],
            metrics=["功能正确率", "接口稳定性", "缺陷修复效率", "回归通过率"],
            failures=["生成代码不可运行", "接口契约偏差", "状态不一致", "回归缺陷"],
            checkpoint="由产品和技术负责人确认需求、接口契约、数据边界与验收样例。",
        ),
        "primary_ids": ["Python后端实现", "多步骤任务编排", "工具接入与回归测试"],
        "primary_intersections": ["Python", "FastAPI", "API", "Agent工作流", "工具调用", "测试"],
        "primary_proof": [
            "Python/FastAPI服务把多角色任务、工具调用、结果校验和回看组织为可运行链路。",
            "编排、工具调用、因子研究与回测链路的46个聚焦测试通过。",
        ],
        "competition_ids": ["生成式开发", "依赖影响", "原生工具验证"],
        "competition_intersections": ["Python", "MCP", "DataHub", "代码生成", "验证"],
        "competition_proof": ["读取依赖和血缘后生成迁移材料，并用项目原生工具检查生成结果。"],
        "publication_ids": ["分类方法", "实验比较", "评价指标"],
        "publication_intersections": ["Random Forest", "准确率", "召回率", "F1", "回归评测"],
        "publication_proof": ["论文以随机森林完成故障诊断，并使用多项指标评价输出。"],
        "message": (
            "您好，我做过多款智能体项目。和这个岗位最贴近的是我搭建的AIQ量化研究与Agent系统："
            "Python/FastAPI服务把多角色任务、工具调用、结果校验和回看串成完整链路。"
            "我最近对编排、工具调用和核心研究链路跑过46个聚焦测试，全部通过。"
            "这段经历和岗位里的AI辅助Python后端开发很接近：AI可以生成实现，但我会把需求拆成明确接口和可复用步骤，再用可运行测试检查代码、异常路径和结果，避免只凭生成结果判断完成。\n\n"
            "我参加过多次项目型黑客松。在Build with DataHub: The Agent Hackathon中做过并提交了EvidenceGraph："
            "它读取系统依赖和数据血缘，生成迁移材料后会继续调用项目原生工具验证，生成结果必须通过真实环境检查。"
            "这套做法可以迁移到云函数、数据库、缓存和API的联动开发，修改接口时先找到受影响环节，再跑对应检查，并沉淀可复用的任务说明。\n\n"
            "我还发表过《Fault Diagnosis System for Distribution Room Simulation Circuit Based on Random Forest Algorithm》，收录于2024 International Conference on HVDC（HVDC 2024）。"
            "论文不仅实现模型，也用准确率、召回率和F1等指标检查输出。"
            "这种习惯可以用于后端和AI生成代码的回归评测：先准备正常与异常样例，再比较修改前后的结果，确认修复没有引入新的问题。\n\n"
            + CANONICAL_CLOSE
        ),
    },
    {
        "slug": "digital_china_medical_ai_intern",
        "opportunity_id": "job_94595bef83fd5937",
        "primary": "视觉驱动的商业交互与客户旅程平台",
        "publication": "A Survey on Deep Learning-Based Medical Image Registration",
        "duties": [
            "调研医院和药企业务并梳理需求",
            "使用AI开发工具制作产品演示",
            "开展模型批量评测、质量验证和问题归因",
            "沉淀医疗场景RAG、Agent和Prompt模板",
        ],
        "requirements": ["医疗AI场景理解", "产品演示", "模型评测", "RAG与Agent", "客户沟通"],
        "work_object": _work_object(
            user="医院、药企客户及医疗AI产品团队",
            inputs=["客户需求", "医疗知识", "模型输出", "演示样例"],
            systems=["医疗AI演示", "RAG与Agent应用", "批量评测工作台"],
            actions=["需求分析", "搭建演示", "批量评测", "问题归因", "沉淀模板"],
            outputs=["产品演示", "质量评测与归因记录", "可复用方案和Prompt"],
            metrics=["需求覆盖", "回答质量", "问题归因准确度", "模板复用率"],
            failures=["医学事实错误", "知识来源缺失", "评测口径漂移", "演示与业务脱节"],
            checkpoint="由医疗业务、产品和技术人员确认知识来源、合规边界与验收口径。",
        ),
        "primary_ids": ["需求证据化", "产品演示", "批量评测与回放"],
        "primary_intersections": ["Python", "React", "TypeScript", "Agent工作流", "评测", "结果回放"],
        "primary_proof": [
            "图像与对话先整理为带来源、置信度和安全标签的结构化证据，再进入规则、生成和评测链路。",
            "工作台支持会话回放、质量复核和人工修改，便于定位输出问题。",
        ],
        "competition_ids": ["跨系统证据", "变更影响", "可复用模板"],
        "competition_intersections": ["Python", "MCP", "DataHub", "影响分析", "测试"],
        "competition_proof": ["通过DataHub MCP读取元数据和血缘，生成变更材料后调用原生工具验证。"],
        "publication_ids": ["医疗AI方法", "路线比较", "适用边界"],
        "publication_intersections": ["医学图像", "深度学习", "Transformer", "方法综述"],
        "publication_proof": ["论文系统比较不同监督范式、网络结构与训练目标，并梳理各类方法的适用边界。"],
        "message": (
            "您好，我做过多款智能体项目。和这个岗位最贴近的是视觉驱动的商业交互与客户旅程平台："
            "我把图像和对话先整理成带来源、置信度和安全标签的结构化证据，再经过业务规则、生成和质量评测；"
            "Python服务与React/TypeScript工作台支持会话回放、问题复核和人工修改。"
            "这套做法可以迁移到医疗AI场景，把客户需求、知识依据、模型输出和评测结果放在同一条链路里，支持产品演示、批量检查和问题归因。\n\n"
            "我参加过多次项目型黑客松。在Build with DataHub: The Agent Hackathon中做过并提交了EvidenceGraph："
            "它通过DataHub MCP读取跨系统元数据和血缘，判断一次变更会影响哪些数据、任务和模型，再生成迁移材料并调用原生工具验证。"
            "这套做法可以迁移到医疗RAG和Agent方案：知识库、接口或评测口径变化时，先找到受影响的回答链路和测试样例，再更新可复用方案。\n\n"
            "我还发表过《A Survey on Deep Learning-Based Medical Image Registration》，收录于Springer Communications in Computer and Information Science的NCAA 2024会议论文集。"
            "论文系统比较监督、弱监督、无监督、对抗学习、对比学习和Transformer等路线。"
            "这段研究可以用于医疗AI方案和评测工作：先明确数据条件、评价口径和方法边界，再选择模型路线，并用统一样例验证实际效果。\n\n"
            + CANONICAL_CLOSE
        ),
    },
    {
        "slug": "sangfor_ai_solution_fde",
        "opportunity_id": "job_bde47b57f1731482",
        "primary": "AIQ量化研究与Agent系统",
        "publication": "Fault Diagnosis System for Distribution Room Simulation Circuit Based on Random Forest Algorithm",
        "duties": [
            "在客户现场识别大模型、知识库和Agent应用场景",
            "把模糊需求转成方案、技术路径和POC",
            "支持销售、项目验证与上线交付",
            "沉淀可复用案例与模板",
        ],
        "requirements": ["LLM与Agent工作流", "RAG和Prompt", "POC交付", "客户沟通", "跨团队推进"],
        "work_object": _work_object(
            user="企业客户、销售、产品研发与交付团队",
            inputs=["客户业务问题", "知识与数据", "系统接口", "POC验收目标"],
            systems=["大模型应用", "知识库与Agent", "企业接口", "验证与交付环境"],
            actions=["梳理需求", "设计技术路径", "搭建POC", "组织评测", "沉淀模板"],
            outputs=["可运行POC", "技术方案", "评测结果", "可复用案例"],
            metrics=["需求覆盖", "POC任务成功率", "结果质量", "交付可复用性"],
            failures=["需求边界不清", "知识依据缺失", "工具调用失败", "POC无法迁移"],
            checkpoint="由客户、销售、产品、研发和交付团队确认业务边界、接口与验收标准。",
        ),
        "primary_ids": ["Agent工作流", "客户需求到POC", "工具接入与评测"],
        "primary_intersections": ["Python", "FastAPI", "React", "TypeScript", "Agent", "工具调用", "评测"],
        "primary_proof": [
            "系统将多角色任务、工具调用、异常处理、结果校验和工作台回看组织成可运行链路。",
            "当前实现包含42类工作流、52个工具定义、24类角色，46个核心聚焦测试通过。",
        ],
        "competition_ids": ["企业系统依赖", "变更影响", "POC验证"],
        "competition_intersections": ["Python", "MCP", "DataHub", "影响分析", "原生验证"],
        "competition_proof": ["读取元数据和血缘、生成变更材料并调用原生工具验证，形成端到端POC。"],
        "publication_ids": ["模型验证", "实验比较", "质量指标"],
        "publication_intersections": ["Random Forest", "准确率", "召回率", "F1", "评测"],
        "publication_proof": ["论文完成模型实现，并以多项指标比较结果质量。"],
        "message": (
            "您好，我做过多款智能体项目。和这个岗位最贴近的是我搭建的AIQ量化研究与Agent系统："
            "我用Python/FastAPI把多角色任务、工具调用、异常处理、结果校验和工作台回看做成完整链路，当前有42类工作流、52个工具定义和24类已实现角色。"
            "最近针对核心编排和工具链路跑过46个聚焦测试，全部通过。"
            "这套经验可以迁移到FDE工作：把模糊问题拆成业务目标、知识边界、工具接口和验收样例，再搭出可运行、可复核的Agent POC，并沉淀成可复用方案。\n\n"
            "我参加过多次项目型黑客松。在Build with DataHub: The Agent Hackathon中做过并提交了EvidenceGraph："
            "它通过DataHub MCP读取元数据和血缘，分析变更影响的数据、任务和模型，生成迁移材料后调用原生工具验证。"
            "这套做法可以迁移到客户现场验证：把系统依赖、接口变化和结果讲清楚，便于产品、研发、销售和交付判断能否上线。\n\n"
            "我还发表过《Fault Diagnosis System for Distribution Room Simulation Circuit Based on Random Forest Algorithm》，收录于2024 International Conference on HVDC（HVDC 2024）。"
            "论文完成了模型实现，并用准确率、召回率和F1等指标比较结果。"
            "这种方法可以迁移到企业AI POC：把任务拆成测试集和指标，分别检查知识检索、模型回答和工具执行，形成可复现结论。\n\n"
            + CANONICAL_CLOSE
        ),
    },
)


def main() -> None:
    build(
        TARGETS,
        manifest_filename="boss_dual_lane_wave_2026_08_11.json",
        batch_id="boss_dual_lane_wave_2026_08_11_v1",
    )


if __name__ == "__main__":
    main()
