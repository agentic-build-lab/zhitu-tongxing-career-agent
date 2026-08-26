from __future__ import annotations

import json

from build_boss_continuous_wave2_outreach_packages import (
    AIQ,
    COMMERCIAL,
    EVIDENCE_GRAPH,
    HVDC,
    MEDICAL,
    OUTPUTS,
    atomic_company_evidence,
    build,
    work_object,
)


SPECS = [
    {
        "slug": "woodpecker_medical_agent",
        "id": "job_a897aa3c3ff4070b",
        "company": "啄木鸟云健康",
        "title": "AI Agent开发工程师",
        "source_url": "https://www.zhipin.com/job_detail/945cb514e5b088900nB-3Nm7F1dT.html",
        "jd": "医疗健康AI Agent；临床辅助决策、医学问答、患者服务；LangChain/LlamaIndex；医学知识库、临床指南、药品说明书和病历RAG；模型微调；与医学专家评估安全性、可靠性并减少幻觉。",
        "company_evidence": [
            atomic_company_evidence(
                "公司官网将业务定位为赋能基层医疗数字化建设。",
                "business_model",
                "https://yizhandaojia.com/",
                "北京啄木鸟云健康科技有限公司官网",
                "确认岗位中的医学知识、患者服务和临床协作属于公司的医疗数字化工作对象。",
            ),
            atomic_company_evidence(
                "当前岗位负责医疗Agent、医学知识RAG、领域模型适配，以及与医学专家共同评估安全性和可靠性。",
                "workflow",
                "https://www.zhipin.com/job_detail/945cb514e5b088900nB-3Nm7F1dT.html",
                "啄木鸟云健康 AI Agent开发工程师-BOSS直聘",
                "首聊重点应落在有来源的知识、低置信度处理、多轮回放和离线评测。",
                published_at="2026-08-10",
            ),
        ],
        "duties": ["开发医疗健康Agent", "建设医学知识RAG", "适配开源基座模型", "与医学专家评估输出安全性"],
        "requirements": ["Python", "LangChain或同类Agent框架", "RAG与模型微调", "医疗知识准确性、可靠性和幻觉控制"],
        "work_object": work_object(
            "医生、患者服务人员与医疗产品团队",
            ["医学知识库", "临床指南", "药品说明书", "病历与用户问题"],
            ["医疗RAG", "问答与辅助决策Agent", "评测与人工复核工作台"],
            ["检索有来源的知识", "生成并标注证据与置信度", "处理低置信度结果", "回放并评估多轮行为"],
            ["可复核的医疗问答", "安全性与可靠性评测报告", "知识版本与纠正记录"],
            ["检索准确率", "幻觉率", "低置信度召回", "人工纠正后的改进幅度"],
            ["知识版本错配", "高风险回答缺少证据", "低置信度结果未升级人工", "评测集覆盖不足"],
        ),
        "selected": [COMMERCIAL, EVIDENCE_GRAPH, MEDICAL],
        "evidence_requirements": [
            ["多轮交互与知识版本", "置信度与人工纠正", "回放评测"],
            ["MCP与外部知识工具", "变更影响分析", "验证闭环"],
            ["医疗AI方法比较", "数据条件与评测边界"],
        ],
        "gaps": ["未核验临床生产系统经验", "未核验医学基座模型微调结果", "医学数据权限和验收口径未知"],
        "primary_why": "商业交互平台对知识版本、置信度、人工纠正和多轮回放有真实实现，可迁移到医疗问答的证据、安全与可靠性问题。",
        "support_why": "EvidenceGraph补充外部知识变更与工具验证；医学影像配准综述补充医疗AI方法选择和评测边界。",
        "technical_intersection": ["Python", "RAG", "多轮Agent", "知识版本", "置信度", "离线评测"],
        "proof_name": "医疗知识RAG与安全性能力验证",
        "proof_question": "Agent能否基于公开或脱敏医学材料给出有来源、可回放、可人工复核的回答？",
        "proof_connection": "对应医学知识RAG、幻觉控制、可靠性评估和医学专家协作。",
        "omitted": ["AIQ的平台规模更大，但商业交互平台的知识证据、低置信度处理和人工纠正更贴近医疗问答安全。"],
        "unknowns": ["医学知识库规模", "临床安全分级", "微调模型与部署环境", "线上验收指标"],
        "paragraphs": [
            "您好，我做过多款智能体项目。和医学知识问答、患者服务及输出安全性最贴近的是视觉驱动的商业交互与客户旅程平台：我用Python、SQLite和React/TypeScript把知识版本、证据、置信度、多轮状态、工具动作和回放评测串成链路；低置信度结果会进入人工纠正，相关9项聚焦测试已经通过。这套做法可以迁移到医学RAG，让指南、药品说明书和病历来源随回答一起被检查，并把高风险或证据不足的结果交给医学专家复核。",
            "我参加过多次项目型黑客松。在Build with DataHub: The Agent Hackathon中做过并提交了EvidenceGraph：它通过DataHub MCP读取元数据和血缘，分析变更会影响哪些数据、任务和模型，再生成迁移文件并调用原生工具验证。这套做法可以迁移到医学知识库，检查指南、药品说明书或数据接口更新后会影响哪些检索链路、评测集和Agent回答。",
            "我还发表过《A Survey on Deep Learning-Based Medical Image Registration》，收录于Springer Communications in Computer and Information Science的NCAA 2024会议论文集。论文比较了监督、弱监督、无监督、对抗学习、对比学习和Transformer等路线，并梳理各自的数据条件与评测边界。这种研究方法可以用于医疗模型、Embedding、重排和微调方案的离线比较，先明确数据适用范围与安全指标，再决定是否进入流程。",
        ],
    },
    {
        "slug": "crazy_maple_short_drama_agent",
        "id": "job_b0300e61df67329c",
        "company": "枫悦互动",
        "title": "AI Agent开发工程师",
        "source_url": "https://www.zhipin.com/job_detail/bafde20bfccd2edf0nB_2dS5EVVS.html",
        "jd": "面向短剧的多轮、任务自动化和决策Agent；Prompt、Memory、Tool API；多模型和多模态；并发异步、日志、可观测；微服务、Kafka、任务调度、Docker、Kubernetes、CI/CD。",
        "company_evidence": [
            atomic_company_evidence(
                "官方公司介绍显示其产品矩阵覆盖影视短剧、互动游戏和小说阅读。",
                "business_model",
                "https://cn.crazymaplestudios.com/about",
                "Crazy Maple Studio 官方公司介绍",
                "确认岗位服务的是全球内容生产与互动娱乐业务。",
            ),
            atomic_company_evidence(
                "当前岗位负责短剧AI Agent的多轮交互、记忆、工具API、任务自动化、异步并发、可观测与部署。",
                "workflow",
                "https://www.zhipin.com/job_detail/bafde20bfccd2edf0nB_2dS5EVVS.html",
                "枫悦互动 AI Agent开发工程师-BOSS直聘",
                "首聊需要证明可持续的内容工作流、工具接入、状态管理和工程质量。",
                published_at="2026-08-10",
            ),
        ],
        "duties": ["开发短剧业务Agent", "实现记忆、工具与任务自动化", "优化并发性能与可靠性", "建设可观测和容器化部署"],
        "requirements": ["Python或Go", "Agent框架与多模型API", "异步并发和任务调度", "Docker/Kubernetes/CI/CD与可观测"],
        "work_object": work_object(
            "短剧内容、运营和产品团队",
            ["剧本与内容素材", "用户交互", "模型输出", "业务工具与任务队列"],
            ["短剧Agent", "内容工作流", "多模型与工具层", "可观测和部署系统"],
            ["维护多轮状态", "编排模型与工具", "异步执行内容任务", "回放并定位失败"],
            ["内容任务结果", "可复现运行记录", "稳定部署的Agent服务"],
            ["任务成功率", "端到端延迟", "并发稳定性", "回放定位效率"],
            ["上下文污染", "工具接口变更", "异步任务丢失", "模型结果不可复现"],
        ),
        "selected": [COMMERCIAL, EVIDENCE_GRAPH, HVDC],
        "evidence_requirements": [
            ["多轮与多模态交互", "业务状态与工具动作", "回放评测"],
            ["MCP与外部工具集成", "依赖变更", "原生验证"],
            ["模型比较", "参数搜索", "量化评测"],
        ],
        "gaps": ["未核验短剧生产系统经验", "未核验Kafka与Kubernetes直接项目证据", "公司内部首批Agent任务未知"],
        "primary_why": "商业交互平台的多轮状态、结构化输入、业务约束、工具动作和回放工作台，与短剧Agent的内容流程和稳定运行直接相交。",
        "support_why": "EvidenceGraph补充工具与依赖变更验证；HVDC论文补充模型和策略的统一量化比较。",
        "technical_intersection": ["Python", "React/TypeScript", "多轮Agent", "工具API", "状态管理", "回放评测"],
        "proof_name": "短剧内容工作流Agent能力验证",
        "proof_question": "Agent能否在多轮状态和工具约束下完成一项可回放、可评测的短剧内容任务？",
        "proof_connection": "对应短剧Agent、多模型工具编排、任务自动化、可靠性和可观测。",
        "omitted": ["AIQ更偏量化研究工作台；商业交互平台与内容、多轮状态、交互编排和回放更直接。"],
        "unknowns": ["首批短剧Agent场景", "模型供应商与成本约束", "并发规模", "部署与可观测栈"],
        "paragraphs": [
            "您好，我做过多款智能体项目。和短剧内容中的多轮交互、任务推进与工具编排最贴近的是视觉驱动的商业交互与客户旅程平台：我用Python、SQLite和React/TypeScript把视觉输入、知识版本、多轮状态、业务约束、工具动作和回放评测接成链路，相关9项聚焦测试已经通过。这里可复用的重点是让Agent知道任务处于哪一步、下一步允许调用什么工具、失败后如何回看上下文，可以迁移到短剧策划、素材处理或运营流程中的长任务Agent。",
            "我参加过多次项目型黑客松。在Build with DataHub: The Agent Hackathon中做过并提交了EvidenceGraph：它通过DataHub MCP读取元数据和血缘，分析变更会影响哪些数据、任务和模型，再生成迁移文件并调用原生工具验证。这套做法可以迁移到短剧Agent的模型API、内容资产和任务接口变更检查，避免工具或数据结构升级后才发现局部任务失败。",
            "我还发表过《Fault Diagnosis System for Distribution Room Simulation Circuit Based on Random Forest Algorithm》，收录于2024 International Conference on HVDC。论文使用Python完成随机森林多分类、参数搜索和多模型对比，并用准确率、召回率和F1评估结果。这套方法可以用于短剧Agent不同Prompt、记忆策略和模型路由的对照实验，把任务成功率、延迟和错误类型分开比较。",
        ],
    },
    {
        "slug": "deca_capsule_agent_os",
        "id": "job_b2e46de5436e384a",
        "company": "哆咔互娱(DECA)",
        "title": "AI Agent开发工程师",
        "source_url": "https://www.zhipin.com/job_detail/ff5df19ad7a375280nZy2t-9FVdY.html",
        "jd": "Capsule-OS垂直Agent操作系统，面向长青游戏收购与运营；渐进式记忆、资产管理、A2UI动态表单、Skills/插件、工具版本与分发、上云、稳定性与用户体验。",
        "company_evidence": [
            atomic_company_evidence(
                "DECA Games官网将公司定位为专注长线游戏运营与GaaS，并通过运营经验和数据分析延长游戏生命周期。",
                "business_model",
                "https://www.decagames.com/",
                "DECA Games 官方网站",
                "确认Capsule-OS服务的是长线游戏运营团队和持续迭代的运营资产。",
            ),
            atomic_company_evidence(
                "当前岗位负责垂直Agent OS、渐进式记忆、资产与版本分发、A2UI、Skills/插件和上云工程。",
                "workflow",
                "https://www.zhipin.com/job_detail/ff5df19ad7a375280nZy2t-9FVdY.html",
                "哆咔互娱(DECA) AI Agent开发工程师-BOSS直聘",
                "首聊应证明Agent平台、工作流和工具契约可以落到业务人员可用的产品。",
                published_at="2026-08-10",
            ),
        ],
        "duties": ["开发维护Capsule-OS", "建设资产管理与统一分发", "集成多入口、Skills和插件", "提升平台稳定性与用户体验"],
        "requirements": ["Agent架构和工具链编排", "上下文与记忆管理", "从需求到可用产品", "Docker及云端部署为加分项"],
        "work_object": work_object(
            "长线游戏运营、买量和策划人员",
            ["运营任务", "游戏资产", "工具与Skill", "历史上下文和业务数据"],
            ["垂直Agent OS", "资产与版本分发", "动态交互界面", "云端服务"],
            ["把需求编排成工作流", "调用并验证工具", "组织可复用资产", "回看结果并持续迭代"],
            ["运营数字员工", "可复用Skill与资产", "可追踪的任务结果"],
            ["任务成功率", "工具复用率", "版本兼容性", "平台稳定性和用户完成率"],
            ["上下文丢失", "工具版本冲突", "资产分发不一致", "业务人员无法理解或修正结果"],
        ),
        "selected": [AIQ, EVIDENCE_GRAPH, HVDC],
        "evidence_requirements": [
            ["Agent平台与多角色工作流", "工具契约", "Web工作台"],
            ["资产和依赖变更", "MCP工具", "原生验证"],
            ["策略比较", "参数搜索", "量化评测"],
        ],
        "gaps": ["未核验游戏买量生产经验", "未核验Docker生产部署", "Capsule-OS内部资产协议和记忆口径未知"],
        "primary_why": "AIQ具有完整Agent平台、角色与工作流编排、工具契约和Web工作台，最能回应从垂直OS到业务可用功能的要求。",
        "support_why": "EvidenceGraph补充资产与依赖变更验证；HVDC论文补充对不同Agent策略做统一评测。",
        "technical_intersection": ["Python", "FastAPI", "React/TypeScript", "Agent工作流", "工具契约", "Web工作台"],
        "proof_name": "游戏运营垂直Agent OS能力验证",
        "proof_question": "Agent平台能否把一项运营任务拆成可复用工作流和Skill，并保留可回看、可验证的结果？",
        "proof_connection": "对应Capsule-OS、业务数字员工、工具与资产复用、动态交互和平台稳定性。",
        "omitted": ["商业交互平台也覆盖多轮交互，但AIQ的平台规模、角色编排和工具契约更贴近垂直Agent OS。"],
        "unknowns": ["首批游戏运营任务", "渐进式记忆的数据结构", "资产分发协议", "上云和安全合规要求"],
        "paragraphs": [
            "您好，我做过多款智能体项目。和垂直Agent OS、工具资产复用及业务工作台最贴近的是AIQ量化研究与Agent系统：我用Python/FastAPI和React/TypeScript把数据、研究、验证、任务编排与结果回看连成平台，包含39类工作流、48个工具契约和23类Agent角色，聚焦测试已经通过。这里可复用的是把业务动作定义成工作流和工具边界，再给不同角色提供界面，可以迁移到Capsule-OS中的运营数字员工、Skill接入和资产复用。",
            "我参加过多次项目型黑客松。在Build with DataHub: The Agent Hackathon中做过并提交了EvidenceGraph：它通过DataHub MCP读取元数据和血缘，分析变更对数据库、任务、报表和模型的影响，生成迁移文件后再调用原生工具验证。这套做法可以迁移到游戏运营资产、Skill和工具版本管理，在统一分发前先定位依赖、生成变更材料并验证兼容性。",
            "我还发表过《Fault Diagnosis System for Distribution Room Simulation Circuit Based on Random Forest Algorithm》，收录于2024 International Conference on HVDC。论文使用Python完成随机森林多分类、参数搜索和多模型对比，并用准确率、召回率和F1评估结果。这种方法可以用于比较不同记忆、工具路由和任务策略，把业务完成率、失败类型和运行成本纳入同一评测口径。",
        ],
    },
]


def main() -> None:
    manifest = []
    for spec in SPECS:
        package = build(spec)
        package_path = OUTPUTS / f"boss_outreach_package_{spec['slug']}_2026_08_10.json"
        message_path = OUTPUTS / f"boss_outreach_{spec['slug']}_2026_08_10.txt"
        package_path.write_text(json.dumps(package, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        message_path.write_text(package["messages"]["recruiterFirstOutreach"] + "\n", encoding="utf-8")
        manifest.append(
            {
                "opportunityId": spec["id"],
                "company": spec["company"],
                "package": str(package_path),
                "message": str(message_path),
                "messageCharacters": len(package["messages"]["recruiterFirstOutreach"]),
            }
        )
    manifest_path = OUTPUTS / "boss_continuous_wave4_outreach_manifest_2026_08_10.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(manifest, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
