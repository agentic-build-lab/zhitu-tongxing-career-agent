from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path

from build_boss_continuous_wave2_outreach_packages import (
    AIQ,
    EVIDENCE_GRAPH,
    HVDC,
    MEDICAL,
    OUTPUTS,
    atomic_company_evidence,
    build,
    work_object,
)


def _load(name: str) -> dict:
    return json.loads((OUTPUTS / name).read_text(encoding="utf-8"))


def _evidence(package: dict, title: str) -> dict:
    for item in package["candidateMapping"]["selectedEvidence"]:
        if item["title"] == title:
            return deepcopy(item)
    raise KeyError(title)


PROOFEDGE = _evidence(
    _load("boss_outreach_package_finalfrontier_agent_2026_08_10.json"),
    "ProofEdge",
)


SPECS = [
    {
        "slug": "examstar_agent",
        "id": "job_de175a9924c6b0bc", "company": "考试星", "title": "AI Agent 开发工程师",
        "source_url": "https://www.zhipin.com/job_detail/5cbec5330ac0dd460nB83du8ElVQ.html",
        "jd": "在线考试培训Agent；LangChain/Dify/Coze，RAG文档解析、向量检索，Function Calling、外部API和多工具编排，国产模型，Docker与运维。",
        "company_evidence": [
            atomic_company_evidence("考试星官方介绍显示其成立于2014年，专注严肃考评场景，为政府机构和中大型企业提供在线考试与培训解决方案。", "business_model", "https://www.kaoshixing.com/about/", "考试星简介", "说明Agent未来服务考试、培训、题库和组织流程。"),
            atomic_company_evidence("当前岗位负责智能对话、任务自动化、RAG知识库、Function Calling、多工具工作流和国产模型接入。", "workflow", "https://www.zhipin.com/job_detail/5cbec5330ac0dd460nB83du8ElVQ.html", "考试星 AI Agent 开发工程师-BOSS直聘", "决定首聊突出工作流、知识证据、API与评测。", published_at="2026-08-10"),
        ],
        "duties": ["搭建智能对话和任务自动化Agent", "建设RAG文档解析与检索链路", "实现Function Calling和多工具编排", "容器化部署与运维"],
        "requirements": ["Python与HTTP/JSON后端基础", "LangChain/LlamaIndex/Dify/Coze", "向量数据库与国产模型API", "商用落地经验门槛如何认定未知"],
        "work_object": work_object("企业培训管理员、考试组织者与学习者", ["培训文档", "题库与规则", "用户问题", "考试和培训API"], ["在线考培平台", "RAG知识库", "Agent与工具工作流", "部署与运维"], ["解析知识", "调优检索", "编排工具", "处理异常并回放评测"], ["可用的考培Agent", "检索与任务结果", "部署和测试材料"], ["检索准确率", "任务成功率", "工具调用正确率", "服务稳定性"], ["知识版本错配", "题库权限越界", "工具失败", "模型或容器异常"]),
        "selected": [AIQ, EVIDENCE_GRAPH, MEDICAL],
        "evidence_requirements": [["Agent工作流", "Function Calling", "Python后端和测试"], ["MCP与真实工具链集成", "文档与依赖变更"], ["模型路线比较和离线评测"]],
        "gaps": ["未核验Dify/Coze项目证据", "未核验国产模型商用生产接入", "1-3年经验认定未知"],
        "primary_why": "AIQ能证明复杂工作流、工具接口、Python服务与回归测试，比单轮客服项目更贴近任务自动化。",
        "support_why": "EvidenceGraph补充知识上下文与工具验证；NCAA论文补充模型比较和评测边界。",
        "technical_intersection": ["Python", "Agent", "工具调用", "API", "工作流", "测试"],
        "proof_name": "考培知识与任务Agent能力验证", "proof_question": "Agent能否在知识版本和考试规则约束下完成检索、工具调用与异常恢复？", "proof_connection": "对应在线考培、RAG准确率、Function Calling和稳定运维。",
        "omitted": ["商业交互平台能证明多轮对话，但AIQ对多工具任务自动化更直接。"],
        "unknowns": ["首批Agent场景", "题库与培训资料权限", "国产模型选型", "商用项目口径"],
        "paragraphs": [
            "您好，我做过多款智能体项目。和考试培训中的知识问答与任务自动化最贴近的是AIQ量化研究与Agent系统：我用Python把数据读取、研究生成、独立验证和任务编排串成可运行工作流，当前包含39类工作流、48个工具契约和23类Agent角色。工具接口、异常结果和回归测试都有明确边界。这套结构可以迁移到考培知识库、Function Calling、多工具协同和稳定服务。",
            "我参加过多次项目型黑客松。在Build with DataHub: The Agent Hackathon中做过并提交了EvidenceGraph：它通过DataHub MCP读取文档化的元数据和血缘，分析一次变更会影响哪些数据、任务和模型，再生成迁移文件并调用原生工具验证。这套做法可以迁移到培训资料、题库规则和外部API变化后的影响检查。",
            "我还发表过《A Survey on Deep Learning-Based Medical Image Registration》，收录于Springer Communications in Computer and Information Science的NCAA 2024会议论文集。正文系统比较多类深度学习方法及其数据和评测边界。这种方法可以用于国产模型选型、RAG离线评估和Prompt调优，先明确适用条件再决定方案。",
        ],
    },
    {
        "slug": "sinosoft_securities_ai",
        "id": "job_c31f480d978a90d3", "company": "中科软", "title": "AI 开发工程师",
        "source_url": "https://www.zhipin.com/job_detail/a53d5153abd0a5b30nJ-2t-9F1BZ.html",
        "jd": "证券券商项目；大模型撰写生成、量化与因子挖掘、智能研究和商机挖掘；Python/FastAPI/Flask、Prompt、RAG、skill、Harness、Docker、CI/CD；量化与回测加分。",
        "company_evidence": [
            atomic_company_evidence("中科软官网介绍公司长期从事行业信息化软件研发、应用和服务，并设有金融领域业务。", "business_model", "https://www.sinosoft.com.cn/", "中科软科技官网", "确认岗位处于大型行业软件与金融信息化语境。"),
            atomic_company_evidence("当前岗位明确服务证券券商项目，负责大模型撰写生成、量化与因子挖掘、智能研究和商机挖掘。", "workflow", "https://www.zhipin.com/job_detail/a53d5153abd0a5b30nJ-2t-9F1BZ.html", "中科软 AI 开发工程师-BOSS直聘", "与AIQ的量化研究、因子、回测和报告工作对象直接重合。", published_at="2026-08-10"),
        ],
        "duties": ["证券场景大模型撰写与生成", "量化与因子挖掘", "智能研究与商机挖掘", "工程部署"],
        "requirements": ["Python、FastAPI或Flask", "Prompt、RAG、Skill和Harness", "Git、Docker与CI/CD", "金融时序、量化框架和回测为加分项"],
        "work_object": work_object("券商研究、投顾或业务团队", ["行情与财务数据", "研究问题", "文档与报告模板", "业务接口"], ["量化研究系统", "大模型研究Agent", "报告生成", "部署与CI"], ["挖掘因子", "回测验证", "组织证据", "生成与检查报告"], ["因子与回测结果", "研究报告", "可部署服务"], ["因子稳健性", "回测口径", "报告可追溯性", "服务稳定性"], ["未来数据泄漏", "样本外失效", "证据与结论错配", "部署依赖故障"]),
        "selected": [AIQ, EVIDENCE_GRAPH, HVDC],
        "evidence_requirements": [["量化与因子挖掘", "回测", "Python/FastAPI"], ["研究工具链与MCP", "生成后验证"], ["机器学习模型比较与评测"]],
        "gaps": ["未核验真实券商生产项目", "未核验Flask直接使用", "三年工作经验认定未知"],
        "primary_why": "AIQ与岗位的量化、因子、回测、研究生成和FastAPI几乎逐项对应。",
        "support_why": "EvidenceGraph补充Agent工具链验证；HVDC论文补充机器学习调参与评测。",
        "technical_intersection": ["Python", "FastAPI", "因子研究", "回测", "Agent", "测试"],
        "proof_name": "证券研究与因子Agent能力验证", "proof_question": "Agent能否在正确数据时点下完成因子研究、回测和可追溯报告？", "proof_connection": "直接对应证券券商、因子挖掘、智能研究和文档生成。",
        "omitted": ["商业交互平台与证券研究的工作对象不如AIQ直接。"],
        "unknowns": ["具体券商客户与业务线", "数据源与回测口径", "部署环境", "三年经验门槛认定"],
        "paragraphs": [
            "您好，我做过多款智能体项目。和证券研究、量化与因子挖掘最贴近的是AIQ量化研究与Agent系统：我用Python/FastAPI把数据读取、因子研究、回测验证、任务编排和结果展示连成可运行链路，当前包含39类工作流、48个工具契约和23类Agent角色。因子与回测相关聚焦测试已经通过。这套系统可以迁移到券商研究、智能报告和商机分析。",
            "我参加过多次项目型黑客松。在Build with DataHub: The Agent Hackathon中做过并提交了EvidenceGraph：它通过DataHub MCP读取元数据和血缘，分析变更对数据库、任务、报表和模型的影响，再生成迁移文件并调用原生工具验证。这套做法可以用于证券研究Agent的数据依赖、报告引用和生成结果检查。",
            "我还发表过《Fault Diagnosis System for Distribution Room Simulation Circuit Based on Random Forest Algorithm》，收录于2024 International Conference on HVDC。论文使用Python完成随机森林多分类、参数搜索和多模型对比，并用准确率、召回率和F1评估结果。这套方法可以用于因子或模型方案的比较，先统一数据和评测口径，再判断是否值得进入业务流程。",
        ],
    },
    {
        "slug": "shengzhi_rag_agent_platform",
        "id": "job_ddb492e872354839", "company": "北京生智数据科技", "title": "AI 应用开发工程师",
        "source_url": "https://www.zhipin.com/job_detail/6aa813840f7454030nZz29m9FVZY.html",
        "jd": "大模型应用架构、智能问答与文档解析；RAG分块、Embedding、混合检索、重排、记忆和离线评估；Prompt、微调、多模态；代码生成Agent、Harness和多Agent；Node.js/TypeScript。",
        "company_evidence": [
            atomic_company_evidence("当前招聘页面确认岗位负责大模型应用架构与工程化、智能问答和文档解析；公司具体产品线尚未公开核实。", "business_model", "https://www.zhipin.com/job_detail/6aa813840f7454030nZz29m9FVZY.html", "北京生智数据科技 AI 应用开发工程师-BOSS直聘", "公司公开信息有限，因此首聊只使用岗位确认的工作对象。", published_at="2026-08-10"),
            atomic_company_evidence("岗位包含RAG全链路与离线评估、Prompt和多模态能力、代码生成Agent、Harness、多Agent协同和Node.js/TypeScript工程。", "workflow", "https://www.zhipin.com/job_detail/6aa813840f7454030nZz29m9FVZY.html", "北京生智数据科技 AI 应用开发工程师-BOSS直聘", "决定首聊选择Agent平台、MCP工具验证和论文方法比较。", published_at="2026-08-10"),
        ],
        "duties": ["设计大模型应用架构", "建设并调优RAG与离线评估", "落地Prompt、多模态和微调能力", "推进代码生成Harness与多Agent"],
        "requirements": ["Agent平台化与Planning/Memory/Tool/Context", "Node.js/TypeScript", "RAG从0到1与离线评估", "开源、论文或竞赛经历"],
        "work_object": work_object("专业内容用户与内部产品团队", ["专业文档", "用户问题", "代码与工具接口", "评测集"], ["RAG检索链路", "Agent平台", "代码生成Harness", "Node.js/TypeScript应用"], ["设计分块与检索", "编排工具和记忆", "做离线评测", "集成产品功能"], ["专业问答与代码Agent", "评测集与报告", "平台接口"], ["检索准确率", "幻觉率", "任务成功率", "离线评测稳定性"], ["文档分块失真", "检索召回不足", "上下文污染", "工具输出未验证"]),
        "selected": [AIQ, EVIDENCE_GRAPH, MEDICAL],
        "evidence_requirements": [["Agent平台化", "任务编排和Web工作台", "TypeScript前端"], ["MCP与跨系统代码生成验证"], ["深度学习方法比较与离线评测"]],
        "gaps": ["未核验Node.js后端项目", "未核验Embedding模型微调", "公司产品与客户场景未知"],
        "primary_why": "AIQ能证明多角色Agent平台、任务编排、Python服务和TypeScript工作台。",
        "support_why": "EvidenceGraph补充代码与工具链验证；NCAA论文补充模型选择和评测边界。",
        "technical_intersection": ["Python", "TypeScript", "Agent平台", "任务编排", "评测", "工具调用"],
        "proof_name": "专业文档RAG与代码Agent能力验证", "proof_question": "系统能否在离线评测约束下稳定检索专业内容并完成可验证工具任务？", "proof_connection": "对应RAG全链路、离线评估、代码生成Harness和多Agent。",
        "omitted": ["商业交互平台能证明多模态和多轮对话，但AIQ与Agent平台化的对应更强。"],
        "unknowns": ["具体专业内容领域", "RAG数据规模", "Node.js在后端中的占比", "微调验收口径"],
        "paragraphs": [
            "您好，我做过多款智能体项目。和Agent平台化、任务编排与离线评估最贴近的是AIQ量化研究与Agent系统：Python/FastAPI后端与React/TypeScript工作台连接39类工作流、48个工具契约和23类Agent角色，数据、研究生成、独立验证和结果回看都有明确接口，相关聚焦测试已经通过。这套结构可以迁移到Planning、Memory、Tool Orchestration和Context Management。",
            "我参加过多次项目型黑客松。在Build with DataHub: The Agent Hackathon中做过并提交了EvidenceGraph：它通过DataHub MCP读取元数据和血缘，生成数据库、dbt、Airflow、BI与ML迁移文件，再调用原生工具验证。这套做法可以迁移到代码生成Harness、外部系统接入和Agent结果检查。",
            "我还发表过《A Survey on Deep Learning-Based Medical Image Registration》，收录于Springer Communications in Computer and Information Science的NCAA 2024会议论文集。正文系统比较监督、弱监督、无监督、对抗学习、对比学习和Transformer等路线。这种方法可以用于RAG分块、Embedding、重排和微调方案的离线比较，明确数据条件与评测边界。",
        ],
    },
    {
        "slug": "smartlogic_operator_agent",
        "id": "job_54731312a31327b0", "company": "思朗科技", "title": "AI Agent开发工程师",
        "source_url": "https://www.zhipin.com/job_detail/6962f2e5eca72c500nF739u7FFNY.html",
        "jd": "从0到1建设代码生成与辅助研发Agent；C++/CUDA算子，nvcc/cmake自动编译验证，报错Auto-Debug，硬件文档和算子源码知识库，多Agent审查调优，本地模型与格式约束；深度使用Coding Agent。",
        "company_evidence": [
            atomic_company_evidence("思朗科技官网展示科学计算芯片及通信与科学计算应用。", "business_model", "https://www.smartlogictech.com/", "思朗科技官网", "说明Agent服务底层芯片、算子和研发工具链，而非通用客服。"),
            atomic_company_evidence("当前岗位从0到1建设代码生成与辅助研发Agent，围绕C++/CUDA算子做模板生成、nvcc/cmake编译验证、报错Auto-Debug和多Agent审查调优。", "workflow", "https://www.zhipin.com/job_detail/6962f2e5eca72c500nF739u7FFNY.html", "思朗科技 AI Agent开发工程师-BOSS直聘", "与ProofEdge的软件迁移、编译和差分验证高度对应。", published_at="2026-08-10"),
        ],
        "duties": ["建设代码生成与辅助研发Agent基础设施", "开发算子代码生成、自动编译验证和Auto-Debug技能", "构建硬件与算子知识库", "实现架构师-编码-审查-调优多Agent链路"],
        "requirements": ["Python与Agent后端架构", "深度使用Coding Agent", "C/C++、CUDA、CMake和编译链接为加分项", "本地模型、vLLM或LMDeploy为加分项"],
        "work_object": work_object("芯片、编译器和算子研发工程师", ["硬件手册", "指令集文档", "算子源码", "编译报错与性能数据"], ["代码生成Agent", "编译与测试工具链", "专业知识库", "多Agent审查调优"], ["生成迁移或算子代码", "调用编译器", "分析差异和报错", "回归并组织证据"], ["可编译代码", "测试和差分报告", "调优建议"], ["编译通过率", "行为一致性", "错误定位质量", "性能变化"], ["生成代码不兼容", "编译环境漂移", "行为差异遗漏", "性能回退"]),
        "selected": [AIQ, PROOFEDGE, HVDC],
        "evidence_requirements": [["Agent基础设施", "多角色编排", "Coding Agent深度使用"], ["代码迁移", "本地模型", "编译和差分验证"], ["模型比较与量化评测"]],
        "gaps": ["未核验CUDA算子开发经验", "未核验vLLM/LMDeploy部署", "不声称生产算子性能收益"],
        "primary_why": "AIQ证明大型Agent基础设施和多角色编排；Coding Agent使用统计直接回应岗位偏好。",
        "support_why": "ProofEdge直接覆盖代码迁移、llama.cpp、编译与差分验证；HVDC论文补充量化评测。",
        "technical_intersection": ["Python", "Agent", "本地模型", "编译验证", "差分测试", "多角色工作流"],
        "proof_name": "算子代码生成与编译验证能力验证", "proof_question": "Agent能否基于公开算子样例生成受约束修改，并通过编译和差分测试筛除错误建议？", "proof_connection": "对应C++/CUDA算子、nvcc/cmake验证、Auto-Debug和多Agent审查。",
        "omitted": ["EvidenceGraph也能证明工具链验证，但ProofEdge与编译、迁移和差分执行更直接。"],
        "unknowns": ["目标芯片与算子栈", "编译器和CI环境", "性能验收指标", "CUDA要求深度"],
        "paragraphs": [
            "您好，我做过多款智能体项目。和代码生成、辅助研发工作流最贴近的是AIQ量化研究与Agent系统：Python后端把39类工作流、48个工具契约和23类Agent角色连成可运行链路，生成结果会继续进入独立验证和回归测试。我也长期高频使用Coding Agent推进需求拆解、代码生成、调试和重构，当前统计页显示累计305.4亿、峰值29亿Token。这些经验可以迁移到算子研发Agent的架构、工具和质量闭环。",
            "我参加过多次项目型黑客松。在Arm Create: AI Optimization Challenge中做过并提交了ProofEdge：它扫描源仓库和目标仓库的公开契约，用本地llama.cpp模型提出迁移测试，再通过确定性编译和差分执行筛掉缺少证据的建议，相关定向测试已经通过。这套做法可以迁移到C++/CUDA算子生成、cmake编译验证和Auto-Debug。",
            "我还发表过《Fault Diagnosis System for Distribution Room Simulation Circuit Based on Random Forest Algorithm》，收录于2024 International Conference on HVDC。论文使用Python完成随机森林多分类、参数搜索和多模型对比，并用准确率、召回率和F1评估结果。这套方法可以用于比较代码生成或调优策略，把编译通过、行为一致和性能变化分开评估。",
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
        manifest.append({"opportunityId": spec["id"], "company": spec["company"], "package": str(package_path), "message": str(message_path), "messageCharacters": len(package["messages"]["recruiterFirstOutreach"])})
    path = OUTPUTS / "boss_continuous_wave3_outreach_manifest_2026_08_10.json"
    path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(manifest, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
