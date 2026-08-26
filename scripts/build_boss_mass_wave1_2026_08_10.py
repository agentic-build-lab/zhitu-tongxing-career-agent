from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path

from build_boss_five_outreach_packages import (
    COMMON_AI_REQ,
    ROOT,
    TEMPLATE,
    _build,
    _evidence,
)


OUTPUT = ROOT / "outputs"
DATE = "2026_08_10"


def _proof_project(
    *,
    name: str,
    question: str,
    connection: str,
    inputs: list[str],
    workflow: list[str],
    metrics: list[str],
    unknowns: list[str],
    exclusions: list[str],
) -> dict[str, object]:
    return {
        "name": name,
        "businessQuestion": question,
        "companyConnection": connection,
        "inputDataType": "desensitized",
        "inputData": inputs,
        "workflow": workflow,
        "output": ["代码", "配置", "测试", "评测报告", "可运行演示"],
        "humanCheckpoint": "团队确认公开或脱敏素材、问题边界与验收口径。",
        "acceptanceMetrics": metrics,
        "stopConditions": ["素材授权不清", "任务边界无法固定", "验收不可复现", "需要生产写权限"],
        "excludedProductionActions": exclusions,
        "feasibilityConfidence": "high",
        "difficulty": "medium_high",
        "unknownDependencies": unknowns,
        "messageDisposition": "include",
        "dispositionReason": "公开、脱敏或合成材料足以形成独立可验收的软件验证，不依赖生产系统写权限。",
    }


def _fault_paper() -> dict[str, object]:
    return {
        "title": "电力系统故障诊断论文",
        "outwardTitle": "Fault Diagnosis System for Controlling Electric Power Systems Based on Artificial Intelligence",
        "outwardTitleBasis": "题名、作者、会议和正文方法已经核验；正文包含随机森林多分类、故障数据处理与Unity3D数字孪生展示。",
        "evidenceKind": "publication",
        "evidenceClass": "transferable",
        "distinctRoleCapability": "故障数据建模、机器学习诊断与数字孪生结果呈现",
        "ownershipStatus": "论文作者身份已核验；个人写作、实验和系统实现分工尚未逐项确认。",
        "jdRequirementIds": ["工程测试与诊断", "数字孪生或工业流程理解"],
        "technicalIntersections": ["随机森林", "多分类诊断", "数据处理", "Unity3D", "数字孪生"],
        "behavioralProof": ["论文把多类故障数据处理、分类模型和可视化状态展示组织为一条诊断链路。"],
        "sourceReferences": [
            "source_document_fault_diagnosis_hvdc_2024",
            "2024 International Conference on HVDC",
        ],
        "researchMethods": ["故障数据预处理", "随机森林多分类", "数字孪生可视化"],
        "verifiedBehaviors": ["能围绕工程故障对象组织数据、模型输出和状态展示。"],
        "verifiedResults": ["题名、作者身份、会议名称及正文所述随机森林与Unity3D方法已核验。"],
        "limitations": ["论文署名不能自动证明个人独立完成全部实验或系统模块。"],
        "venue": "2024 International Conference on HVDC",
        "publicationType": "conference",
    }


def _replace_survey_with_fault_paper(package: dict[str, object]) -> None:
    mapping = package["candidateMapping"]
    for index, item in enumerate(mapping["selectedEvidence"]):
        if item["title"] == "A Survey on Deep Learning-Based Medical Image Registration":
            mapping["selectedEvidence"][index] = _fault_paper()
    for row in mapping["selectionScores"]:
        if row["title"] == "A Survey on Deep Learning-Based Medical Image Registration":
            row["title"] = "电力系统故障诊断论文"


SPECS: list[dict[str, object]] = [
    {
        "slug": "yicheng_agent_workflow",
        "opportunity_id": "job_41c57a6bdb303f72",
        "company": "医承有道",
        "job_title": "AI智能体/工作流开发落地工程师",
        "source_url": "https://www.zhipin.com/job_detail/c8d01d5b7afcaa130nJ-29W7EFVU.html",
        "company_evidence": [
            _evidence("北京培黎职业学院记录医承有道同时运营中医诊所与中医教育培训基地。", "business_model", "https://www.bjpldx.edu.cn/Index/show/catid/3/id/3711.html", "北京培黎职业学院与医承有道教育签约仪式", "岗位需要理解中医学习、实训与服务流程中的知识和任务对象。", "2025-04-17"),
            _evidence("36氪项目库将医承有道学堂描述为2016年成立的线上线下中医学习平台。", "company_stage", "https://pitchhub.36kr.com/project/2174095959277060", "36氪项目库：医承有道学堂", "说明智能体可能面向课程、师承、考试和学习服务等多类流程。"),
            _evidence("岗位负责Agent全流程开发、大模型API任务规划和工具调用，并要求Python、RAG与工作流编排。", "workflow", "https://www.zhipin.com/job_detail/c8d01d5b7afcaa130nJ-29W7EFVU.html", "医承有道 AI智能体/工作流开发落地工程师", "直接决定首聊应证明可运行Agent、知识检索和工具工作流。", "2026-08-10"),
        ],
        "duties": ["开发AI智能体并完成技术落地", "通过大模型API进行任务规划与工具调用", "构建RAG和可编排工作流"],
        "requirements": ["Python与PyTorch", "Prompt Engineering与RAG", "LangChain、Dify或Coze等Agent框架"],
        "work_user": "中医教育、诊所服务与课程运营团队",
        "work_inputs": ["课程和知识资料", "学习或服务咨询", "业务流程与工具接口"],
        "work_systems": ["知识库与检索", "Agent编排", "课程或服务工具", "运营工作台"],
        "work_actions": ["整理知识", "拆解任务", "选择工具", "生成有依据的结果", "评测和迭代"],
        "work_outputs": ["可运行Agent", "知识与工具接口", "评测结果", "业务工作台"],
        "work_metrics": ["任务完成率", "检索命中率", "事实准确率", "失败可恢复率"],
        "work_failures": ["知识过期", "工具选择错误", "多轮状态丢失", "医疗边界越界"],
        "work_human": "业务和专业人员确认知识来源、服务边界与上线范围。",
        "selected_titles": ["AIQ量化研究与Agent系统", "多模态客服与销售智能体", "EvidenceGraph", "A Survey on Deep Learning-Based Medical Image Registration"],
        "primary_title": "AIQ量化研究与Agent系统",
        "evidence_requirements": COMMON_AI_REQ,
        "company_choices": {
            "primaryEvidenceWhy": "AIQ直接证明多步Agent、Python服务、工具契约和Web工作台能够组成可运行系统。",
            "supportingEvidenceWhy": "商业交互平台补充多轮知识和客户阶段约束，EvidenceGraph补充工具结果验证，医学图像配准综述补充医疗研究语境。",
            "technicalIntersection": ["Python", "FastAPI", "Pydantic", "RAG", "Agent工作流", "React/TypeScript"],
            "proofProjectWhy": "公开或脱敏课程、知识和合成咨询即可验证中医学习与服务流程Agent。",
            "omittedAlternatives": ["不声称已有中医诊断系统", "不把未核验的LangChain或Dify经验写成既有成果"],
        },
        "proof_project": _proof_project(
            name="中医学习与服务流程Agent验证",
            question="Agent能否在课程知识、学习阶段和服务边界之间保持一致，并正确调用模拟工具？",
            connection="对应医承有道的中医教育、诊所服务与Agent工作流落地。",
            inputs=["公开或脱敏课程目录", "知识与FAQ", "合成学习咨询", "模拟预约或课程工具"],
            workflow=["知识入库", "检索与任务拆解", "模拟工具调用", "多轮对话", "回放评测"],
            metrics=["知识命中率", "任务完成率", "工具选择准确率", "越界回答率"],
            unknowns=["首个落地业务", "现有知识载体", "可接入工具", "专业审核口径"],
            exclusions=["不提供自动诊断", "不访问真实患者数据", "不执行真实预约或交易"],
        ),
        "message": "您好，我做过多款智能体项目。和这个岗位最贴近的是AIQ量化研究与Agent系统：Python、FastAPI、Pydantic后端与React/TypeScript工作台承载39类工作流、48个工具契约和23类Agent。数据读取、研究生成、独立验证与结果回看被拆成可恢复步骤，失败后能从保留的进度继续排查。这部分最能说明我能把任务规划和工具调用做成可运行系统。\n\n我还做过视觉驱动的商业交互与客户旅程平台。它不会只凭一轮模型回答推进业务，而是同时核对知识版本、客户阶段、已确认事实和输入置信度；低置信度内容会追问或转人工，结果可在工作台回放、评测和修改。这里可复用的是多轮服务里如何保持事实与流程一致，也能迁移到课程知识、学习阶段和服务流程。\n\n我参加过多次项目型黑客松。在Build with DataHub: The Agent Hackathon中做了EvidenceGraph并已提交，Agent根据元数据和血缘生成SQL、dbt、Airflow及ML迁移文件，再逐项验证。我还发表过《A Survey on Deep Learning-Based Medical Image Registration》，收录于Springer Communications in Computer and Information Science的NCAA 2024会议论文集。\n\n如果有机会，我愿意用公开或脱敏的课程目录、知识资料和合成咨询，做一个“中医学习与服务流程Agent验证”，完成知识检索、任务拆解、模拟工具调用、多轮对话和回放评测，交付代码、测试、评测报告与演示。如果团队更想验证其他业务，也可以按最关心的问题调整题目。",
        "manager_followup": "可重点展示AIQ如何组织多步Agent和Web工作台，商业交互平台如何约束多轮知识与客户阶段，EvidenceGraph如何验证工具生成结果。验证项目不涉及真实患者数据或自动诊断。",
        "unknowns": ["首个落地业务", "知识库现状", "工具接口", "医疗专业审核方式", "面试流程"],
    },
    {
        "slug": "finalfrontier_agent",
        "opportunity_id": "job_bb4c09180653fa8f",
        "company": "最终前沿深空科技",
        "job_title": "智能体应用与开发工程师",
        "source_url": "https://www.zhipin.com/job_detail/b688fd8801c06fcf0nZ92N6_E1dS.html",
        "company_evidence": [
            _evidence("最终前沿官网将公司定位为商业航天技术企业，产品覆盖射频芯片、天线与系统软件。", "business_model", "https://www.finalfrontier.cn/", "最终前沿官网", "岗位处在软硬件与航天工程对象共同参与的研发环境。"),
            _evidence("官网展示数字孪生产品贯穿设计、测试和运行阶段。", "product", "https://www.finalfrontier.cn/", "最终前沿数字孪生产品", "说明智能体需要连接设计信息、测试证据和数字孪生工作对象。"),
            _evidence("岗位涉及航天结构设计、设备布局、线缆、卫星数字孪生和软硬件测试闭环。", "workflow", "https://www.zhipin.com/job_detail/b688fd8801c06fcf0nZ92N6_E1dS.html", "最终前沿 智能体应用与开发工程师", "直接决定首聊应突出复杂工程任务、测试和数字孪生证据。", "2026-08-10"),
        ],
        "duties": ["开发企业内部智能体应用", "支持航天结构、布局和线缆设计", "参与卫星数字孪生开发测试与软硬件测试闭环"],
        "requirements": ["智能体应用二次开发", "工程软件与数字孪生理解", "软件测试、硬件测试和项目协同"],
        "work_user": "航天结构、电子、软件、测试和项目管理团队",
        "work_inputs": ["设计要求", "设备与线缆信息", "测试记录", "数字孪生状态"],
        "work_systems": ["工程设计工具", "智能体应用", "数字孪生平台", "测试与项目系统"],
        "work_actions": ["拆解工程任务", "汇总设计约束", "调用分析工具", "组织测试证据", "跟踪问题闭环"],
        "work_outputs": ["设计检查结果", "测试计划与记录", "数字孪生状态", "项目协同信息"],
        "work_metrics": ["约束覆盖率", "测试可复现性", "问题闭环率", "任务交付时间"],
        "work_failures": ["工程约束遗漏", "软硬件版本不一致", "测试证据断裂", "模型建议不可验证"],
        "work_human": "航天工程与测试负责人确认设计约束、测试结论和真实设备操作。",
        "selected_titles": ["AIQ量化研究与Agent系统", "ProofEdge", "A Survey on Deep Learning-Based Medical Image Registration"],
        "primary_title": "AIQ量化研究与Agent系统",
        "evidence_requirements": COMMON_AI_REQ,
        "fault_paper": True,
        "company_choices": {
            "primaryEvidenceWhy": "AIQ证明复杂任务拆解、跨步骤恢复、工具编排和过程回看。",
            "supportingEvidenceWhy": "ProofEdge补充本地模型与确定性测试，故障诊断论文补充工程诊断和数字孪生。",
            "technicalIntersection": ["Python", "Agent工作流", "本地模型", "差分测试", "数字孪生"],
            "proofProjectWhy": "公开航天规范、合成设计对象和模拟测试记录可形成软硬件协同验证。",
            "omittedAlternatives": ["不声称真实卫星硬件经验", "不执行任何真实设备控制"],
        },
        "proof_project": _proof_project(
            name="航天器设计与测试协同Agent验证",
            question="Agent能否从公开规范和合成设计对象中提取约束、调用模拟分析工具并组织可回放测试证据？",
            connection="对应公司的航天结构、设备布局、线缆、数字孪生与软硬件测试工作。",
            inputs=["公开航天设计规范", "合成结构和设备数据", "模拟线缆清单", "合成测试记录"],
            workflow=["约束抽取", "任务拆解", "模拟工具调用", "测试证据组织", "回放评测"],
            metrics=["约束覆盖率", "工具选择准确率", "测试记录完整率", "异常检出率"],
            unknowns=["团队最关心的设计环节", "现有工程工具", "数字孪生数据结构", "测试验收口径"],
            exclusions=["不控制真实硬件", "不使用涉密设计数据", "不输出可直接投产的航天设计结论"],
        ),
        "message": "您好，我做过多款智能体项目。和复杂工程任务最贴近的是AIQ量化研究与Agent系统：39类工作流、48个工具契约和23类Agent由Python/FastAPI服务与React/TypeScript工作台连接。任务会拆成可恢复步骤，数据、分析、验证和展示各有清晰接口，长任务中断后可以续跑，过程和失败原因也能回看。这种做法适合需要跨专业协作、反复验证的工程场景。\n\n我参加过多次项目型黑客松。在Arm Create: AI Optimization Challenge中做了ProofEdge并已提交。它扫描源仓库与目标仓库的公开契约，用本地llama.cpp模型提出迁移测试，再通过确定性编译和差分执行筛掉没有证据支撑的建议；本次复核的定向测试通过。它让我更熟悉本地模型、软件迁移和软硬件环境差异下的验证。\n\n我还发表过《Fault Diagnosis System for Controlling Electric Power Systems Based on Artificial Intelligence》，收录于2024 International Conference on HVDC。论文研究随机森林多类故障诊断，并用Unity3D数字孪生界面呈现系统状态。它和航天对象不同，但故障数据、诊断结果与数字孪生状态如何对齐，是相通的工程问题。\n\n如果有机会，我愿意用公开航天规范、合成结构与设备数据和模拟测试记录，做一个“航天器设计与测试协同Agent验证”，完成约束抽取、任务拆解、模拟工具调用、测试证据组织和回放评测，交付代码、测试、评测报告与演示。如果团队更关心其他方向，也可以调整题目和验收方式。",
        "manager_followup": "可展示AIQ复杂任务的恢复与工作台、ProofEdge的本地模型和差分验证、故障诊断论文的数据到数字孪生呈现。验证不接触涉密数据或真实硬件。",
        "unknowns": ["首个智能体应用", "工程工具接口", "数字孪生数据结构", "涉密边界", "面试流程"],
    },
    {
        "slug": "unitop_industrial_agent_backend",
        "opportunity_id": "job_d7f7a4c7ff61385c",
        "company": "北京宇拓智源科技",
        "job_title": "智能体后端开发工程师",
        "source_url": "https://www.zhipin.com/job_detail/d414f4fc7296988d0nF929m6ElNW.html",
        "company_evidence": [
            _evidence("宇拓智源官网强调把工业研发工具、数据、流程和专家知识组织为可执行、可追溯、可复用的研发主线。", "business_model", "https://unitopai.com/", "宇拓智源官网", "岗位的核心对象是工业研发流程和工程知识，而非通用聊天。"),
            _evidence("官网展示AI原生几何、多智能体、仿真优化和知识工程能力。", "product", "https://unitopai.com/", "宇拓智源产品与能力", "说明后端需要连接CAD/CAE、仿真、知识与多智能体协作。"),
            _evidence("岗位负责工业研发智能体后端、任务状态、工具和记忆，并集成CAD/CAE、仿真、RAG、知识图谱与私有化交付。", "workflow", "https://www.zhipin.com/job_detail/d414f4fc7296988d0nF929m6ElNW.html", "宇拓智源 智能体后端开发工程师", "决定首聊应突出多智能体运行、工程工具协同和验证。", "2026-08-10"),
        ],
        "duties": ["开发工业研发智能体后端", "管理任务、工具、会话、记忆、日志和错误", "集成CAD/CAE、仿真、知识与企业服务"],
        "requirements": ["Python后端与多智能体", "Skill、工具和知识服务协同", "RAG、知识图谱、评测与私有化交付"],
        "work_user": "工业研发工程师、仿真工程师和客户交付团队",
        "work_inputs": ["工程任务", "CAD/CAE元数据", "仿真结果", "企业知识与工具"],
        "work_systems": ["Agent后端", "工业工具适配层", "知识与检索", "评测和交付环境"],
        "work_actions": ["编排任务", "维护上下文", "调用工程工具", "处理异常", "评测与部署"],
        "work_outputs": ["可恢复任务", "工具结果", "工程知识回答", "评测与交付包"],
        "work_metrics": ["任务成功率", "工具调用准确率", "结果可追溯性", "部署稳定性"],
        "work_failures": ["工具接口漂移", "仿真上下文丢失", "知识版本冲突", "私有环境依赖缺失"],
        "work_human": "工业专家和交付负责人确认工程语义、工具权限与客户验收。",
        "selected_titles": ["AIQ量化研究与Agent系统", "EvidenceGraph", "A Survey on Deep Learning-Based Medical Image Registration"],
        "primary_title": "AIQ量化研究与Agent系统",
        "evidence_requirements": COMMON_AI_REQ,
        "fault_paper": True,
        "company_choices": {
            "primaryEvidenceWhy": "AIQ直接覆盖Agent后端、工具契约、任务恢复和Web工作台。",
            "supportingEvidenceWhy": "EvidenceGraph补充跨工具工程变更分析，故障诊断论文补充工业数据与数字孪生。",
            "technicalIntersection": ["Python", "FastAPI", "Pydantic", "Multi-Agent", "工具调用", "RAG", "评测"],
            "proofProjectWhy": "公开或合成CAD/CAE元数据和模拟工具足以验证工业研发工作流。",
            "omittedAlternatives": ["不声称真实CAD/CAE生产实施", "不把合成工具写成客户交付"],
        },
        "proof_project": _proof_project(
            name="工业研发任务与工程工具协同验证",
            question="Agent能否围绕工程任务维护上下文、选择模拟CAD/CAE工具并把结果组织成可追溯流程？",
            connection="对应宇拓智源的工业研发Agent后端、多智能体和工程工具集成。",
            inputs=["公开或合成CAD/CAE元数据", "工程任务单", "模拟仿真结果", "脱敏知识资料"],
            workflow=["任务建模", "知识检索", "工具选择", "模拟执行", "异常恢复", "回放评测"],
            metrics=["任务完成率", "工具选择准确率", "上下文保持率", "异常恢复率"],
            unknowns=["首个工业场景", "工具协议", "私有部署环境", "客户验收标准"],
            exclusions=["不控制真实工业设备", "不修改客户生产模型", "不使用未授权工程数据"],
        ),
        "message": "您好，我做过多款智能体项目。和这个岗位最贴近的是AIQ量化研究与Agent系统：Python/FastAPI/Pydantic后端与React/TypeScript工作台承载39类工作流、48个工具契约和23类Agent。任务被拆成可恢复步骤，工具输入输出、上下文和失败原因都能回看；数据研究、独立验证和结果展示通过清晰接口衔接。它更接近一套持续运行的Agent后端，而不是一次性的模型调用。\n\n我参加过多次项目型黑客松。在Build with DataHub: The Agent Hackathon中做了EvidenceGraph并已提交。它从DataHub元数据和血缘判断一次字段变更会影响哪些数据库、dbt、Airflow、BI与ML对象，再生成迁移文件并调用原生工具验证。当前复核也明确保留了Airflow环境依赖失败，没有把“生成出来”当成“已经正确”。这套思路适合迁移到工业研发工具和流程协同。\n\n我还发表过《Fault Diagnosis System for Controlling Electric Power Systems Based on Artificial Intelligence》，收录于2024 International Conference on HVDC。论文研究随机森林多类故障诊断，并用Unity3D数字孪生界面呈现状态，为理解工程数据、诊断输出和可视化对象之间的关系提供了基础。\n\n如果有机会，我愿意用公开或合成的CAD/CAE元数据、工程任务单和模拟仿真结果，做一个“工业研发任务与工程工具协同验证”，完成任务建模、知识检索、模拟工具调用、异常恢复和回放评测，交付代码、测试、评测报告与演示。如果团队希望验证别的工业场景，也可以调整题目。",
        "manager_followup": "可展示AIQ的Agent后端和任务恢复、EvidenceGraph的跨工具影响分析与原生验证、论文中的工程故障诊断和数字孪生。验证只使用公开或合成工程数据。",
        "unknowns": ["首个工业场景", "CAD/CAE接口", "私有部署环境", "客户交付边界", "面试流程"],
    },
    {
        "slug": "beagledata_ai_application",
        "opportunity_id": "job_02b2a89d925fc518",
        "company": "天云融创数据科技",
        "job_title": "ai应用开发工程师（智能体开发/应用平台）",
        "source_url": "https://www.zhipin.com/job_detail/fd018e461f47cdad0nZ839W0FFFQ.html",
        "company_evidence": [
            _evidence("天云融创官网展示AI原生数据库、数据智能和行业解决方案，页脚主体与招聘公司一致。", "business_model", "https://www.beagledata.com/", "天云融创官网", "岗位需要把Agent接入企业数据和既有应用系统。"),
            _evidence("官网介绍公司成立于2013年，长期从事分布式计算和AI基础设施并服务企业客户。", "company_stage", "https://www.beagledata.com/?page_id=862", "天云融创关于我们", "说明应用平台需要考虑企业集成、部署、监控和交付。"),
            _evidence("岗位开发问答、数据分析助手和自动化Agent，覆盖RAG、多轮、CRM/OA/数据系统集成、部署监控与评测。", "workflow", "https://www.zhipin.com/job_detail/fd018e461f47cdad0nZ839W0FFFQ.html", "天云融创 AI应用开发工程师", "决定首聊突出全栈Agent、数据平台集成与评测。", "2026-08-10"),
        ],
        "duties": ["开发企业问答、数据分析助手和自动化Agent", "建设Prompt、知识库和工具平台", "集成CRM、OA和数据系统并完成部署监控评测"],
        "requirements": ["Python FastAPI或Flask", "Java Spring与React或Vue", "数据库、缓存、向量库和系统设计"],
        "work_user": "企业业务人员、数据团队和平台运维团队",
        "work_inputs": ["企业知识", "CRM/OA数据", "分析问题", "系统工具与权限"],
        "work_systems": ["Agent应用平台", "知识与向量检索", "企业接口", "监控和评测"],
        "work_actions": ["抽象业务问题", "实现前后端", "接入数据和工具", "部署监控", "评测迭代"],
        "work_outputs": ["企业AI应用", "工具接口", "知识库", "监控和评测报告"],
        "work_metrics": ["任务完成率", "事实准确率", "接口稳定性", "响应时间"],
        "work_failures": ["数据口径冲突", "权限越界", "工具调用失败", "检索和缓存失效"],
        "work_human": "企业业务和数据负责人确认数据口径、权限、验收指标与上线范围。",
        "selected_titles": ["AIQ量化研究与Agent系统", "EvidenceGraph", "A Survey on Deep Learning-Based Medical Image Registration"],
        "primary_title": "AIQ量化研究与Agent系统",
        "evidence_requirements": COMMON_AI_REQ,
        "company_choices": {
            "primaryEvidenceWhy": "AIQ直接覆盖Python/FastAPI、React/TypeScript、数据分析Agent、长任务和Web工作台。",
            "supportingEvidenceWhy": "EvidenceGraph补充数据平台上下文、MCP和跨工具验证，综述论文补充方法比较。",
            "technicalIntersection": ["Python", "FastAPI", "Pydantic", "React/TypeScript", "数据系统", "Agent", "RAG"],
            "proofProjectWhy": "合成CRM/OA数据和模拟接口足以验证企业数据助手与Agent平台。",
            "omittedAlternatives": ["不声称Java/Spring生产经验", "不接入真实企业账号"],
        },
        "proof_project": _proof_project(
            name="企业数据助手与自动化Agent验证",
            question="Agent能否在合成CRM/OA数据、知识和工具之间保持口径一致并给出可回放的分析结果？",
            connection="对应天云融创的企业问答、数据分析助手、自动化Agent和应用平台。",
            inputs=["合成CRM/OA数据", "公开或脱敏企业知识", "合成业务问题", "模拟数据工具"],
            workflow=["数据建模", "知识检索", "Agent规划", "模拟工具调用", "前端展示", "监控与评测"],
            metrics=["任务完成率", "事实准确率", "工具选择准确率", "接口响应时间"],
            unknowns=["首个客户场景", "内部平台接口", "部署环境", "数据口径和权限"],
            exclusions=["不访问真实CRM/OA", "不写入企业生产数据", "不代替业务审批"],
        ),
        "message": "您好，我做过多款智能体项目。和企业AI应用平台最贴近的是AIQ量化研究与Agent系统：Python、FastAPI、Pydantic后端与React/TypeScript工作台承载39类工作流、48个工具契约和23类Agent。数据读取、分析生成、独立验证和结果展示各有接口，长任务支持中断恢复，前端能回看过程、失败原因和最终证据。我也做过数据分析、缓存、数据库迁移和接口降级相关的工程工作。\n\n我参加过多次项目型黑客松。在Build with DataHub: The Agent Hackathon中做了EvidenceGraph并已提交。它读取DataHub元数据与血缘，判断一次数据变更对数据库、dbt、Airflow、BI和ML的影响，再生成迁移文件并调用原生工具验证。这里真正有用的是让Agent理解数据平台上下文，并把生成结果放回真实工具链里检查。\n\n我还发表过《A Survey on Deep Learning-Based Medical Image Registration》，收录于Springer Communications in Computer and Information Science的NCAA 2024会议论文集。正文系统比较监督、弱监督、无监督、对比学习和Transformer等路线，这段研究经历让我在选择模型方案时更重视评测口径和适用边界。\n\n如果有机会，我愿意用合成CRM/OA数据、公开或脱敏知识和模拟接口，做一个“企业数据助手与自动化Agent验证”，完成知识检索、数据分析、工具调用、前端展示、监控和回放评测，交付代码、测试、评测报告与演示。如果团队更想验证其他客户场景，也可以按最关心的问题调整。",
        "manager_followup": "可展示AIQ的FastAPI与React/TypeScript全栈、数据和长任务工程，EvidenceGraph的数据平台上下文与验证。验证项目使用合成数据和模拟企业接口。",
        "unknowns": ["首个客户场景", "Java/Spring占比", "内部平台接口", "部署环境", "面试流程"],
    },
    {
        "slug": "daylight_entertainment_agent",
        "opportunity_id": "job_6715ce4df69ec8ad",
        "company": "正午阳光",
        "job_title": "智能体开发工程师",
        "source_url": "https://www.zhipin.com/job_detail/8dac1e876606c3fd0nB629i7EFBU.html",
        "company_evidence": [
            _evidence("行业协会会员名录记录正午阳光成立于2011年，业务覆盖影视策划、制作发行、特效后期与娱乐营销。", "business_model", "https://www.cbbpa.org.cn/Substance/927_19", "制片人协会会员名录：正午阳光", "智能体将面对内容创作、媒资和制片管理等真实影视流程。"),
            _evidence("国家广播电视总局2026年动态显示正午阳光仍在持续参与电视剧制作与交付。", "company_stage", "https://www.nrta.gov.cn/art/2026/1/27/art_114_72363.html", "国家广播电视总局：电视剧《生命树》看片会", "说明岗位需要服务持续运行的影视生产协作。", "2026-01-27"),
            _evidence("岗位把影视创作和制片管理流程转为智能体方案，覆盖任务规划、对话、RAG、Prompt、AB测试和Multi-Agent。", "workflow", "https://www.zhipin.com/job_detail/8dac1e876606c3fd0nB629i7EFBU.html", "正午阳光 智能体开发工程师", "决定首聊突出多轮状态、知识版本、流程抽象与评测。", "2026-08-10"),
        ],
        "duties": ["开发任务规划、对话和意图识别智能体", "维护企业知识库与RAG", "把影视创作和制片管理转为技术流程并用AB测试迭代"],
        "requirements": ["Python、PyTorch与Agent框架", "RAG、MCP、向量数据库与Prompt", "Multi-Agent和影视业务抽象"],
        "work_user": "编剧、制片、导演、媒资和技术团队",
        "work_inputs": ["剧本与角色资料", "媒资元数据", "制片计划与变更", "企业知识"],
        "work_systems": ["对话与任务Agent", "影视知识库", "媒资和制片工具", "评测平台"],
        "work_actions": ["理解创作问题", "维护版本和上下文", "拆解制片任务", "调用工具", "AB测试与迭代"],
        "work_outputs": ["剧本或媒资知识回答", "制片协同任务", "工具结果", "评测报告"],
        "work_metrics": ["事实准确率", "上下文保持率", "任务完成率", "实验提升"],
        "work_failures": ["剧本版本混淆", "角色和场景事实冲突", "制片变更遗漏", "工具结果不可复查"],
        "work_human": "创作与制片负责人确认内容解释、流程边界、实验指标和发布范围。",
        "selected_titles": ["多模态客服与销售智能体", "AIQ量化研究与Agent系统", "EvidenceGraph", "A Survey on Deep Learning-Based Medical Image Registration"],
        "primary_title": "多模态客服与销售智能体",
        "evidence_requirements": COMMON_AI_REQ,
        "company_choices": {
            "primaryEvidenceWhy": "商业交互与客户旅程平台直接证明多轮对话、阶段状态、知识版本和评测闭环。",
            "supportingEvidenceWhy": "AIQ补充多智能体和工作台，EvidenceGraph补充跨对象变更影响，综述论文补充方法评测。",
            "technicalIntersection": ["Python", "React/TypeScript", "对话状态", "RAG", "Multi-Agent", "评测"],
            "proofProjectWhy": "公开或脱敏剧本片段、媒资元数据和合成制片变更可形成影视协同验证。",
            "omittedAlternatives": ["不声称已有影视生产落地", "不把通用图片理解当作核心优势"],
        },
        "proof_project": _proof_project(
            name="影视创作与制片协同Agent验证",
            question="Agent能否在剧本版本、角色场景事实、媒资和制片变更之间保持一致并完成可回放协同任务？",
            connection="对应正午阳光的影视创作、制片管理、RAG、Multi-Agent与AB评测。",
            inputs=["公开或脱敏剧本片段", "角色和场景资料", "媒资元数据", "合成制片变更"],
            workflow=["知识与版本建模", "对话和任务拆解", "模拟工具调用", "变更影响检查", "AB回放评测"],
            metrics=["事实准确率", "版本混淆率", "任务完成率", "实验可复现性"],
            unknowns=["首个影视流程", "媒资和制片系统", "内容保密边界", "AB验收指标"],
            exclusions=["不使用未授权剧本或媒资", "不修改真实制片计划", "不代表团队发布内容"],
        ),
        "message": "您好，我做过多款智能体项目。和影视创作、制片协同更贴近的是我做的视觉驱动商业交互与客户旅程平台。它的重点不是识别一张图片，而是让对话在知识版本、用户阶段、已确认事实和业务约束之间保持一致；低置信度输入会追问或转人工，Python服务与React/TypeScript工作台支持会话回放、质量评测和人工修改。这套方法适合处理剧本版本、角色场景事实和制片流程不断变化的情况。\n\n我还做了AIQ量化研究与Agent系统，39类工作流、48个工具契约和23类Agent把数据、研究、独立验证与结果展示串成可恢复流程。前端可以回看每一步，异常后能够继续执行。它能补充Multi-Agent、复杂任务拆解和评测工作台方面的工程经验。\n\n我参加过多次项目型黑客松。在Build with DataHub: The Agent Hackathon中做了EvidenceGraph并已提交，它会分析元数据与血缘中的变更影响，再生成并验证跨工具迁移文件。我还发表过《A Survey on Deep Learning-Based Medical Image Registration》，收录于Springer Communications in Computer and Information Science的NCAA 2024会议论文集，正文系统比较多类深度学习方法及其评测边界。\n\n如果有机会，我愿意用公开或脱敏剧本片段、角色场景资料、媒资元数据和合成制片变更，做一个“影视创作与制片协同Agent验证”，完成知识与版本建模、任务拆解、模拟工具调用、变更影响检查和AB回放评测，交付代码、测试、评测报告与演示。如果团队更想验证其他影视流程，也可以调整题目。",
        "manager_followup": "可展示商业交互平台的多轮事实与版本约束、AIQ的多智能体工作台、EvidenceGraph的变更影响分析。验证项目只用公开、脱敏或合成影视素材。",
        "unknowns": ["首个影视流程", "媒资和制片系统接口", "内容保密边界", "AB指标", "面试流程"],
    },
]


def main() -> int:
    template = json.loads(TEMPLATE.read_text(encoding="utf-8"))
    manifest: list[dict[str, str]] = []
    plan_entries: list[dict[str, object]] = []
    for sequence, spec in enumerate(SPECS, start=1):
        package = _build(template, spec)
        if spec.get("fault_paper"):
            _replace_survey_with_fault_paper(package)
        package_path = OUTPUT / f"boss_outreach_package_{spec['slug']}_{DATE}.json"
        message_path = OUTPUT / f"boss_outreach_{spec['slug']}_{DATE}.txt"
        package_path.write_text(json.dumps(package, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        message_path.write_text(str(spec["message"]).strip() + "\n", encoding="utf-8")
        manifest.append({
            "opportunityId": str(spec["opportunity_id"]),
            "packagePath": str(package_path),
            "messagePath": str(message_path),
        })
        plan_entries.append({
            "sequence": sequence,
            "opportunityId": str(spec["opportunity_id"]),
            "companyName": str(spec["company"]),
            "jobTitle": str(spec["job_title"]),
            "actionMode": "apply_then_message",
            "messageFile": str(message_path.relative_to(ROOT)).replace("\\", "/"),
        })
    manifest_path = OUTPUT / f"boss_outreach_mass_wave1_manifest_{DATE}.json"
    manifest_path.write_text(json.dumps({"entries": manifest}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    plan_path = OUTPUT / f"boss_five_company_batch_{DATE}_wave1.json"
    plan_path.write_text(json.dumps({
        "schemaVersion": 1,
        "batchId": "boss_mass_wave1_2026_08_10_v1",
        "entryCount": len(plan_entries),
        "restartPolicy": "new_explicit_batch_may_restart_prewrite_failures_only",
        "entries": plan_entries,
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(manifest_path)
    print(plan_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
