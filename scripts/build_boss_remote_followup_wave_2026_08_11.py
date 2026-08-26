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
        "slug": "haiban_remote_llm_agent",
        "opportunity_id": "job_64db70ceb90f9c6d",
        "primary": "视觉驱动的商业交互与客户旅程平台",
        "competition": "ProofEdge",
        "publication": "全向立体匹配论文",
        "duties": [
            "研发AI大模型C端产品",
            "覆盖前端、后端与算法架构",
            "在远程协作中完成产品功能交付",
        ],
        "requirements": ["大模型应用研发", "前后端工程", "算法架构"],
        "work_object": _work_object(
            user="C端AI社交或陪伴产品用户",
            inputs=["用户文本与图像", "产品状态", "模型输出", "安全与业务约束"],
            systems=["C端交互产品", "大模型服务", "前端与后端", "质量评测工作台"],
            actions=["设计交互链路", "实现前后端功能", "接入模型", "评测异常输入"],
            outputs=["可运行产品功能", "模型路由与质量记录", "前后端交付"],
            metrics=["任务完成率", "低置信度识别", "交互质量", "异常覆盖"],
            failures=["模型误解输入", "低置信度结果直接进入业务", "前后端状态不一致", "异常缺少复核"],
            checkpoint="由产品和技术负责人确认用户场景、模型边界、安全策略与验收样例。",
        ),
        "primary_ids": ["C端AI交互", "前后端产品研发", "模型质量处理"],
        "primary_intersections": ["Python", "React", "TypeScript", "多模态输入", "Agent工作流", "评测"],
        "primary_proof": [
            "图像和对话先转为带来源、置信度和安全标签的结构化证据，再进入业务规则、生成和质量评测。",
            "Python服务与React/TypeScript工作台支持会话回放、结果复核和人工修改，相关边界测试通过。",
        ],
        "competition_ids": ["本地模型建议", "生成结果验证", "差分测试"],
        "competition_intersections": ["Python", "本地模型", "代码分析", "差分测试"],
        "competition_proof": [
            "本地模型提出测试候选后，系统要求其引用真实文件和行号，再经过确定性编译与差分验证。"
        ],
        "publication_ids": ["多模态视觉", "不确定性估计", "模型评测"],
        "publication_intersections": ["计算机视觉", "循环更新", "不确定性估计"],
        "publication_proof": [
            "论文研究全向立体匹配，并使用Mixture of Laplace Loss表达预测不确定性。"
        ],
        "message": (
            "您好，我做过多款智能体项目。和这个岗位最贴近的是视觉驱动的商业交互与客户旅程平台："
            "图像和对话先整理成带来源、置信度和安全标签的结构化证据，再进入业务规则、生成和质量评测。"
            "Python服务与React/TypeScript工作台支持会话回放、结果复核和人工修改，相关边界测试已经通过。"
            "这套做法可以迁移到C端大模型产品，把用户交互、模型判断、前后端状态和质量检查连成完整功能。\n\n"
            "我参加过多次项目型黑客松。在Arm Create: AI Optimization Challenge中提交了ProofEdge："
            "本地模型提出测试建议后，系统要求它引用真实文件和行号，再经过确定性编译与差分验证。"
            "这套做法可以迁移到C端AI产品迭代，让模型生成或建议的改动经过真实代码和测试检查后再进入产品。\n\n"
            "我还发表过《Recurrent Omnidirectional Stereo Matching Method Based on Mixture of Laplace Loss》，\n收录于2024 IEEE International Symposium on Product Compliance Engineering - Asia（ISPCE-ASIA）。"
            "论文研究全向立体匹配，并用Mixture of Laplace Loss表达预测不确定性。"
            "这段研究可以用于多模态产品的视觉质量评测和低置信度处理，让系统知道哪些输入需要继续确认。\n\n"
            + CANONICAL_CLOSE
        ),
    },
    {
        "slug": "yingyang_remote_fullstack_ai",
        "opportunity_id": "job_9a097e70fdbf3000",
        "primary": "AIQ量化研究与Agent系统",
        "competition": "EvidenceGraph",
        "publication": "Fault Diagnosis System for Distribution Room Simulation Circuit Based on Random Forest Algorithm",
        "duties": [
            "使用Python/FastAPI开发RESTful API",
            "使用React开发和维护前端界面",
            "集成LLM、Agent与RAG知识问答",
            "参与数据库设计并编写单元测试和集成测试",
        ],
        "requirements": ["Python与FastAPI", "React全栈", "AI Agent与RAG", "Prompt调试", "数据库与测试"],
        "work_object": _work_object(
            user="健康设备与应用用户、远程产品研发团队",
            inputs=["设备与用户数据", "产品知识", "模型请求", "前端交互"],
            systems=["Python/FastAPI后端", "React前端", "Agent与知识问答", "数据库与测试"],
            actions=["设计API", "开发前端", "接入模型与工具", "编写测试", "远程协作交付"],
            outputs=["可运行全栈功能", "AI能力集成", "单元与集成测试", "技术文档"],
            metrics=["API正确率", "前端任务完成率", "回答质量", "回归通过率"],
            failures=["知识回答缺少依据", "接口契约偏差", "数据状态不一致", "回归缺陷"],
            checkpoint="由产品、算法与工程负责人确认数据用途、产品边界、接口契约和验收样例。",
        ),
        "primary_ids": ["Python/FastAPI后端", "React全栈", "Agent工具链", "测试"],
        "primary_intersections": ["Python", "FastAPI", "React", "TypeScript", "AI Agent", "工具调用", "测试"],
        "primary_proof": [
            "Python/FastAPI服务和React/TypeScript工作台把多步骤任务、工具接入、结果校验和回看连成可运行链路。",
            "当前实现包含42类工作流、52个工具定义和24类角色；编排、工具调用、因子研究与回测链路的46个聚焦测试通过。",
        ],
        "competition_ids": ["跨系统依赖", "代码生成", "原生验证"],
        "competition_intersections": ["Python", "MCP", "数据血缘", "代码生成", "测试"],
        "competition_proof": [
            "通过DataHub MCP读取元数据和血缘，生成迁移工件后调用原生工具验证。"
        ],
        "publication_ids": ["传感数据建模", "模型比较", "指标评估"],
        "publication_intersections": ["Python", "Random Forest", "参数搜索", "分类指标"],
        "publication_proof": [
            "论文使用随机森林完成故障分类，并通过参数搜索、多模型比较与准确率、召回率、F1等指标评估结果。"
        ],
        "message": (
            "您好，我做过多款智能体项目。和这个岗位最贴近的是我搭建的AIQ量化研究与Agent系统："
            "Python/FastAPI服务和React/TypeScript工作台把多步骤任务、工具接入、结果校验和回看连成完整链路。"
            "当前实现包含42类工作流、52个工具定义和24类已实现角色，46个核心聚焦测试已经通过。"
            "这套经验可以迁移到健康产品的全栈研发，把数据、知识问答、Agent工具、前后端界面和测试放在同一条交付链路里。\n\n"
            "我参加过多次项目型黑客松。在Build with DataHub: The Agent Hackathon中做过并提交了EvidenceGraph："
            "它通过DataHub MCP读取元数据和血缘，分析一次改动会影响哪些数据、任务和模型，再生成迁移工件并调用原生工具验证。"
            "这套做法可以迁移到数据库、API、前端和AI功能的联动开发，修改一个环节时先定位影响范围，再跑对应测试。\n\n"
            "我还发表过《Fault Diagnosis System for Distribution Room Simulation Circuit Based on Random Forest Algorithm》，收录于2024 International Conference on HVDC（HVDC 2024）。"
            "论文使用随机森林完成故障分类，并通过参数搜索、多模型比较和多项指标评估结果。"
            "这段研究可以用于健康设备数据和AI输出的质量评测，先固定数据与指标口径，再比较模型和参数的真实效果。\n\n"
            + CANONICAL_CLOSE
        ),
    },
)


def main() -> None:
    build(
        TARGETS,
        manifest_filename="boss_remote_followup_wave_2026_08_11.json",
        batch_id="boss_remote_followup_wave_2026_08_11_v1",
    )


if __name__ == "__main__":
    main()
