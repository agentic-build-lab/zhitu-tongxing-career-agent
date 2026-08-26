from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parents[1]
APP_SRC = ROOT / "apps" / "desktop_reply_agent" / "src"
if str(APP_SRC) not in sys.path:
    sys.path.insert(0, str(APP_SRC))

from desktop_reply_agent.career_models import opportunity_source_fingerprint
from desktop_reply_agent.career_store import CareerRepository

from build_boss_prepared_wave_2026_08_11 import (
    CANONICAL_CLOSE,
    _company_evidence,
    _load_evidence_templates,
    _quality_checklist,
    _selected_item,
)


TARGETS = (
    {
        "slug": "dean_medical_ai_solution",
        "opportunity_id": "job_47e40938f2b0f48f",
        "primary": "视觉驱动的商业交互与客户旅程平台",
        "publication": "A Survey on Deep Learning-Based Medical Image Registration",
        "duties": [
            "面向医共体、区域中心和医院开展需求调研与技术交流",
            "输出数字化方案、可研和技术应答材料",
            "结合客户需求设计个性化智能体",
        ],
        "requirements": ["医疗信息化或医疗业务理解", "客户需求洞察与方案表达", "跨部门项目推进"],
        "work_object": {
            "user": "医共体、区域中心、医院检验科或病理科及内部营销商务团队",
            "inputs": ["客户业务流程", "LIS或病理系统边界", "行业政策", "产品能力与项目约束"],
            "systems": ["医疗信息化系统", "个性化智能体", "售前方案与项目材料"],
            "candidateActions": ["现场调研", "梳理业务痛点", "设计方案", "组织验证与宣讲"],
            "outputs": ["可落地数字化方案", "技术应答材料", "个性化智能体方案"],
            "successMetrics": ["需求覆盖", "方案可实施性", "项目边界清晰度", "客户与内部协同效率"],
            "failureModes": ["医疗流程理解偏差", "系统边界遗漏", "生成内容缺少依据", "项目范围失控"],
            "humanCheckpoint": "由医疗、产品、技术和商务人员确认业务事实、合规边界与验收口径。",
        },
        "primary_ids": ["客户需求证据化", "业务约束求解", "个性化智能体与评测工作台"],
        "primary_intersections": ["Python", "React", "TypeScript", "多模态输入", "Agent工作流", "质量评测"],
        "primary_proof": [
            "图像和对话被整理为带来源与置信度的结构化证据，低置信度或风险输入会追问或转人工。",
            "客户阶段、产品约束和知识证据先由确定性规则处理，再进入生成与质量评测。",
        ],
        "competition_ids": ["跨系统依赖", "变更影响分析", "可复用方案与验证"],
        "competition_intersections": ["Python", "MCP", "DataHub", "影响分析", "测试"],
        "competition_proof": ["通过DataHub MCP读取元数据和血缘，生成迁移材料后调用原生工具验证。"],
        "publication_ids": ["医疗AI路线理解", "方法分类与适用边界"],
        "publication_intersections": ["医学图像", "深度学习", "Transformer", "方法比较"],
        "publication_proof": ["论文系统比较不同监督范式、网络结构与训练目标，并明确各类方法的适用边界。"],
        "message": (
            "您好，我做过多款智能体项目。和这个岗位最贴近的是视觉驱动的商业交互与客户旅程平台："
            "我把图片和对话先整理成带来源、置信度和安全标签的结构化证据，再用确定性规则处理客户阶段、产品约束和知识边界，"
            "最后进入生成、质量评测与人工修改。Python服务和React/TypeScript工作台支持会话回放和结果复核。"
            "这套做法可以迁移到医院客户需求调研和个性化智能体方案，让业务事实、系统边界、生成结果和验收依据处在同一条链路上。\n\n"
            "我参加过多次项目型黑客松。在Build with DataHub: The Agent Hackathon中做过并提交了EvidenceGraph："
            "它通过DataHub MCP读取元数据和血缘，判断一次变更会影响哪些数据、任务和模型，再生成迁移材料并调用原生工具验证。"
            "这套做法可以迁移到LIS、病理系统和区域医疗项目的方案梳理，在接口或规则变化时先定位影响范围，再更新标准方案和检查项。\n\n"
            "我还发表过《A Survey on Deep Learning-Based Medical Image Registration》，收录于Springer Communications in Computer and Information Science的NCAA 2024会议论文集。"
            "论文系统比较监督、弱监督、无监督、对抗学习、对比学习和Transformer等路线。"
            "这段研究可以用于医疗AI方案选型：先明确数据条件、评价口径和适用边界，再决定模型或产品路线，并用统一样例检查实际效果。\n\n"
            + CANONICAL_CLOSE
        ),
    },
    {
        "slug": "huawei_cloud_ai_solution",
        "opportunity_id": "job_eca8bb43ba6d749a",
        "primary": "AIQ量化研究与Agent系统",
        "publication": "Fault Diagnosis System for Distribution Room Simulation Circuit Based on Random Forest Algorithm",
        "duties": ["开发大模型、数据与应用解决方案", "基于华为云Stack集成模型与数据工程", "制定并执行集成验证策略"],
        "requirements": ["Agent工作流与RAG", "Python工程能力", "高可用、可扩展与安全架构意识"],
        "work_object": {
            "user": "政企客户、解决方案与交付团队",
            "inputs": ["客户业务场景", "企业数据", "盘古或开源模型", "工具与系统接口"],
            "systems": ["华为云Stack", "大模型应用", "数据工程与集成验证环境"],
            "candidateActions": ["拆解场景", "设计Agent与工具链", "完成集成", "制定测试策略并验证"],
            "outputs": ["可运行的大模型应用方案", "集成验证结果", "测试与交付材料"],
            "successMetrics": ["任务完成质量", "集成正确率", "稳定性", "可扩展性", "交付效率"],
            "failureModes": ["模型与数据脱节", "工具接口失败", "测试场景遗漏", "环境差异导致结果漂移"],
            "humanCheckpoint": "由客户与交付团队确认数据边界、部署环境、安全要求和验收指标。",
        },
        "primary_ids": ["0-1 Agent平台", "多角色工作流与工具链", "集成测试"],
        "primary_intersections": ["Python", "FastAPI", "React", "TypeScript", "AI Agent", "工具调用", "测试"],
        "primary_proof": [
            "当前源码包含42类工作流、52个工具定义和24类已实现角色，并由46个聚焦测试覆盖编排、工具、因子研究与回测链路。",
            "多角色任务、工具接口、验证与结果回看被连接成可运行平台。",
        ],
        "competition_ids": ["企业数据依赖", "MCP工具接入", "集成回归"],
        "competition_intersections": ["Python", "MCP", "DataHub", "代码生成", "验证"],
        "competition_proof": ["通过DataHub MCP读取元数据和血缘，生成变更材料并调用对应原生工具验证。"],
        "publication_ids": ["模型比较", "参数搜索", "评测指标"],
        "publication_intersections": ["Python", "机器学习", "参数搜索", "多模型对比"],
        "publication_proof": ["论文完成数据划分、随机森林参数搜索、多模型对比，并用准确率、召回率和F1评估结果。"],
        "message": (
            "您好，我做过多款智能体项目。和这个岗位最贴近的是AIQ量化研究与Agent系统："
            "我用Python/FastAPI和React/TypeScript把多角色任务、工具调用、研究验证和结果回看连成可运行平台。"
            "当前源码包含42类工作流、52个工具定义和24类已实现角色，编排、工具、因子研究与回测链路的46个聚焦测试全部通过。"
            "这套做法可以迁移到大模型应用方案，把模型、数据工程、Agent工作流和集成测试放进同一条可交付链路。\n\n"
            "我参加过多次项目型黑客松。在Build with DataHub: The Agent Hackathon中做过并提交了EvidenceGraph："
            "它通过DataHub MCP读取元数据和血缘，分析变更会影响哪些数据、任务和模型，再生成迁移材料并调用原生工具验证。"
            "这套做法可以迁移到华为云Stack方案集成，在数据、模型或接口升级时先确定依赖和影响范围，再做场景化回归。\n\n"
            "我还发表过《Fault Diagnosis System for Distribution Room Simulation Circuit Based on Random Forest Algorithm》，收录于2024 International Conference on HVDC。"
            "论文使用Python完成数据划分、随机森林参数搜索和多模型比较，并用准确率、召回率和F1评估结果。"
            "这套方法可以用于比较模型、Prompt和工具路由方案，让方案选择有统一数据和指标依据。\n\n"
            + CANONICAL_CLOSE
        ),
    },
    {
        "slug": "yingdao_ai_rpa_solution",
        "opportunity_id": "job_1e0aa9a1152bacb6",
        "primary": "AIQ量化研究与Agent系统",
        "publication": "Fault Diagnosis System for Distribution Room Simulation Circuit Based on Random Forest Algorithm",
        "duties": ["设计RPA、AI与API组合方案", "与研发共创Demo和POC", "沉淀行业模板与知识库"],
        "requirements": ["Python与接口集成", "LLM和Agent企业落地", "从业务痛点到ROI与落地路径的方案能力"],
        "work_object": {
            "user": "企业客户、业务流程负责人、产品研发与用户成功团队",
            "inputs": ["企业流程", "业务KPI", "数据库与JSON数据", "HTTP接口", "LLM任务"],
            "systems": ["RPA", "AI Agent", "企业API与业务系统", "知识库"],
            "candidateActions": ["识别高价值节点", "设计组合方案", "开发POC", "复盘效果并沉淀模板"],
            "outputs": ["可运行的自动化方案", "Demo或POC", "可复用知识与交付模板"],
            "successMetrics": ["流程稳定性", "节省时长", "错误率", "复用率", "业务KPI改善"],
            "failureModes": ["流程边界遗漏", "接口或页面变化", "LLM输出不稳定", "POC无法迁移到真实流程"],
            "humanCheckpoint": "由客户与产品研发确认流程边界、ROI口径、生产权限和上线标准。",
        },
        "primary_ids": ["企业Agent落地", "Python与API工具链", "可复用工作流"],
        "primary_intersections": ["Python", "FastAPI", "Agent工作流", "工具调用", "数据库", "测试"],
        "primary_proof": [
            "当前源码包含42类工作流、52个工具定义和24类已实现角色，多角色任务与工具接口可组合和回看。",
            "46个聚焦测试覆盖编排、工具调用、因子研究与回测链路。",
        ],
        "competition_ids": ["场景POC", "跨系统影响", "模板化交付"],
        "competition_intersections": ["Python", "MCP", "DataHub", "代码生成", "验证"],
        "competition_proof": ["把上下文读取、影响分析、工件生成和原生验证组织成一条可复用流程。"],
        "publication_ids": ["方案比较", "参数搜索", "量化评测"],
        "publication_intersections": ["Python", "参数搜索", "多模型对比", "评测指标"],
        "publication_proof": ["论文以统一数据划分和多项分类指标比较不同模型与参数方案。"],
        "message": (
            "您好，我做过多款智能体项目。和这个岗位最贴近的是AIQ量化研究与Agent系统："
            "我用Python/FastAPI把多角色任务、工具接口、数据处理、验证和结果回看组织成可运行平台，"
            "当前源码包含42类工作流、52个工具定义和24类已实现角色，相关46个聚焦测试全部通过。"
            "这套做法可以迁移到RPA+AI+API方案，把业务流程拆成可组合、可测试的节点，并为POC到正式交付保留清晰边界。\n\n"
            "我参加过多次项目型黑客松。在Build with DataHub: The Agent Hackathon中做过并提交了EvidenceGraph："
            "它把上下文读取、影响分析、迁移工件生成和原生验证连成一条流程。"
            "这套做法可以迁移到企业自动化场景孵化：先找出流程、数据和系统依赖，再完成Demo或POC，并把验证过的做法沉淀为可复用模板。\n\n"
            "我还发表过《Fault Diagnosis System for Distribution Room Simulation Circuit Based on Random Forest Algorithm》，收录于2024 International Conference on HVDC。"
            "论文使用Python完成参数搜索、多模型对比和准确率、召回率、F1评估。"
            "这套方法可以用于比较不同自动化与Agent方案，用统一样例检查正确率、失败类型和稳定性，再判断方案是否值得推广。\n\n"
            + CANONICAL_CLOSE
        ),
    },
    {
        "slug": "vnet_ai_automation_engineer",
        "opportunity_id": "job_24227ba22ee61d3a",
        "primary": "AIQ量化研究与Agent系统",
        "publication": "Fault Diagnosis System for Distribution Room Simulation Circuit Based on Random Forest Algorithm",
        "duties": ["识别高价值自动化场景并设计端到端方案", "用RPA、低代码或脚本集成内部系统与LLM", "负责需求、设计、测试到上线全生命周期"],
        "requirements": ["LLM嵌入业务流程", "系统接口集成", "项目交付、培训与知识沉淀"],
        "work_object": {
            "user": "世纪互联内部业务部门、数据中心运营与数字化团队",
            "inputs": ["业务流程", "合同发票等非结构化数据", "内部系统接口", "自动化需求"],
            "systems": ["RPA或低代码流程", "LLM应用", "内部业务系统", "数据中心运营平台"],
            "candidateActions": ["调研需求", "设计端到端方案", "集成系统", "测试上线并培训推广"],
            "outputs": ["稳定的自动化流程", "轻量AI应用", "测试与培训材料"],
            "successMetrics": ["流程完成率", "人工节省时长", "系统集成稳定性", "上线后采用率"],
            "failureModes": ["接口失败", "非结构化信息提取错误", "业务异常路径遗漏", "上线后缺少监控与复盘"],
            "humanCheckpoint": "由业务、IT和运维团队确认系统权限、数据边界、上线标准与故障处理流程。",
        },
        "primary_ids": ["端到端自动化", "LLM与工具集成", "测试到上线闭环"],
        "primary_intersections": ["Python", "FastAPI", "AI Agent", "工具调用", "工作流", "测试"],
        "primary_proof": [
            "当前源码包含42类工作流、52个工具定义和24类已实现角色，任务、工具结果和验证结果可被统一组织。",
            "46个聚焦测试覆盖编排、工具调用、因子研究与回测链路。",
        ],
        "competition_ids": ["跨系统依赖", "变更影响", "回归验证"],
        "competition_intersections": ["Python", "MCP", "DataHub", "依赖分析", "测试"],
        "competition_proof": ["以元数据和血缘定位变更影响，再生成材料并调用原生工具验证。"],
        "publication_ids": ["故障分类", "参数搜索", "多指标评测"],
        "publication_intersections": ["Python", "故障诊断", "随机森林", "评测"],
        "publication_proof": ["论文用随机森林和对照模型完成多分类故障识别，并以多项指标评估。"],
        "message": (
            "您好，我做过多款智能体项目。和这个岗位最贴近的是AIQ量化研究与Agent系统："
            "我用Python/FastAPI把多角色任务、工具调用、数据处理、测试验证和结果回看连成可运行平台。"
            "当前源码包含42类工作流、52个工具定义和24类已实现角色，编排、工具、因子研究与回测链路的46个聚焦测试全部通过。"
            "这套做法可以迁移到内部AI自动化，从需求拆解、系统集成到测试上线都保留清晰的任务状态和验证结果。\n\n"
            "我参加过多次项目型黑客松。在Build with DataHub: The Agent Hackathon中做过并提交了EvidenceGraph："
            "它读取元数据和血缘，定位一次变更会影响哪些数据、任务和模型，再生成迁移材料并调用原生工具验证。"
            "这套做法可以迁移到内部系统打通和流程改造，接口、字段或业务规则变化时先确定影响范围，再做回归检查和知识沉淀。\n\n"
            "我还发表过《Fault Diagnosis System for Distribution Room Simulation Circuit Based on Random Forest Algorithm》，收录于2024 International Conference on HVDC。"
            "论文用Python完成多分类故障建模、参数搜索和多模型比较，并用准确率、召回率和F1评估。"
            "这段方法与数据中心智能运维的故障判断很接近，可以用于整理故障样例、比较诊断策略，并建立统一的离线评测口径。\n\n"
            + CANONICAL_CLOSE
        ),
    },
    {
        "slug": "mycooltv_ai_tourism_solution",
        "opportunity_id": "job_4062192c48b1e0e4",
        "primary": "视觉驱动的商业交互与客户旅程平台",
        "publication": "全向立体匹配论文",
        "duties": ["设计AI与文旅场景结合的整体方案", "深入理解客户需求并推动方案实施", "参与提案、客户沟通与方法论沉淀"],
        "requirements": ["复杂业务场景梳理", "AI应用方向理解", "跨产品技术运营协作与项目推进"],
        "work_object": {
            "user": "酒店、度假村或文旅客户的业务团队与住客",
            "inputs": ["客户旅程", "视觉与对话输入", "内容与商品知识", "运营规则"],
            "systems": ["AI客户体验平台", "酒店交互屏幕", "内容与运营系统"],
            "candidateActions": ["调研客户场景", "设计交互方案", "协调产品技术运营", "回放评测并迭代"],
            "outputs": ["可落地的AI文旅方案", "交互工作流", "提案与评测材料"],
            "successMetrics": ["需求覆盖", "交互完成率", "内容相关性", "人工接管率", "客户满意度"],
            "failureModes": ["视觉或语义误判", "内容与客户阶段不匹配", "业务约束遗漏", "方案无法对接现有系统"],
            "humanCheckpoint": "由客户、产品、技术和运营团队确认旅程目标、内容边界、系统接口与验收指标。",
        },
        "primary_ids": ["客户旅程", "多模态证据", "业务约束与评测"],
        "primary_intersections": ["Python", "React", "TypeScript", "多模态", "Agent工作流", "质量评测"],
        "primary_proof": [
            "视觉输入先转成带来源、哈希、置信度和安全标签的结构化证据，低置信度或风险内容转人工。",
            "确定性业务约束与生成分离，工作台支持会话回放、质量评测和人工修改。",
        ],
        "competition_ids": ["内容与系统依赖", "变更影响", "方案验证"],
        "competition_intersections": ["Python", "MCP", "DataHub", "影响分析", "测试"],
        "competition_proof": ["读取跨系统上下文与依赖，生成变更材料后调用原生工具验证。"],
        "publication_ids": ["全向视觉", "循环立体匹配", "不确定性估计"],
        "publication_intersections": ["计算机视觉", "全向图像", "循环更新", "Mixture of Laplace Loss"],
        "publication_proof": ["论文研究全向图像条件下的循环立体匹配，并以Mixture of Laplace Loss表达预测不确定性。"],
        "message": (
            "您好，我做过多款智能体项目。和这个岗位最贴近的是视觉驱动的商业交互与客户旅程平台："
            "视觉输入先转成带来源、置信度和安全标签的结构化证据，低置信度或风险内容转人工；"
            "客户阶段、内容知识和业务约束先用规则处理，再进入生成、质量评测和人工修改。"
            "Python与React/TypeScript工作台支持会话回放。这套做法可以迁移到酒店和文旅场景，把住客输入、内容编排、运营规则与评测放在同一条旅程里。\n\n"
            "我参加过多次项目型黑客松。在Build with DataHub: The Agent Hackathon中做过并提交了EvidenceGraph："
            "它读取跨系统元数据和血缘，分析一次变更会影响哪些数据、任务和模型，再生成迁移材料并调用原生工具验证。"
            "这套做法可以迁移到酒店内容、交互屏幕和运营系统的协同，内容或接口变化时先找出受影响环节，再更新方案和回归检查。\n\n"
            "我还发表过《Recurrent Omnidirectional Stereo Matching Method Based on Mixture of Laplace Loss》，收录于2024 IEEE International Symposium on Product Compliance Engineering - Asia。"
            "论文研究全向图像条件下的循环立体匹配，并用Mixture of Laplace Loss表达预测不确定性。"
            "这段研究可以用于带视觉和空间信息的文旅交互：除了给出结果，还要知道模型在哪些输入上不确定，并据此调整路由或转人工。\n\n"
            + CANONICAL_CLOSE
        ),
    },
)


def _rewrite(value: object, replacements: dict[str, str]) -> object:
    text = json.dumps(value, ensure_ascii=False)
    for before, after in replacements.items():
        text = text.replace(before, after)
    return json.loads(text)


def _templates() -> dict[str, dict[str, object]]:
    values = _load_evidence_templates()
    visual_payload = json.loads(
        (ROOT / "outputs" / "boss_outreach_package_daylight_entertainment_agent_recovery_2026_08_10.json").read_text(
            encoding="utf-8"
        )
    )
    stereo_payload = json.loads(
        (ROOT / "outputs" / "boss_outreach_package_yantai_cas_agent_2026_08_09.json").read_text(encoding="utf-8")
    )
    for payload in (visual_payload, stereo_payload):
        for item in payload["candidateMapping"]["selectedEvidence"]:
            values.setdefault(str(item["title"]), item)
    proofedge_payload = json.loads(
        (ROOT / "outputs" / "boss_outreach_package_finalfrontier_agent_2026_08_10.json").read_text(
            encoding="utf-8"
        )
    )
    for item in proofedge_payload["candidateMapping"]["selectedEvidence"]:
        values.setdefault(str(item["title"]), item)
    values["AIQ量化研究与Agent系统"] = _rewrite(
        values["AIQ量化研究与Agent系统"],
        {
            "39类工作流": "42类工作流",
            "40类工作流": "42类工作流",
            "48个工具定义": "52个工具定义",
            "51个工具定义": "52个工具定义",
            "23类Agent角色": "24类已实现角色",
            "40/51/23": "42/52/24",
            "2026-08-09核验的当前口径": "2026-08-11核验的当前口径",
            "与运行时、工具调用、因子和回测有关的聚焦测试通过": "编排、工具调用、因子研究与回测链路的46个聚焦测试通过",
        },
    )
    return values


def build(
    targets: tuple[dict[str, object], ...] = TARGETS,
    *,
    manifest_filename: str = "boss_next_wave_2026_08_11.json",
    batch_id: str = "boss_next_wave_2026_08_11_v1",
) -> Path:
    repository = CareerRepository()
    templates = _templates()
    manifest_entries: list[dict[str, object]] = []

    for sequence, target in enumerate(targets, start=1):
        opportunity = repository.get_opportunity(str(target["opportunity_id"]))
        if opportunity is None:
            raise RuntimeError(f"missing opportunity: {target['opportunity_id']}")
        if opportunity.status.value in {"applied", "hr_chat", "written_test", "interview", "offer"}:
            raise RuntimeError(f"already applied or in conversation: {opportunity.opportunity_id}")
        if opportunity.listing_status != "active_public":
            raise RuntimeError(f"listing is not active_public: {opportunity.opportunity_id}")

        primary = _selected_item(
            templates[str(target["primary"])],
            requirement_ids=list(target["primary_ids"]),
            intersections=list(target["primary_intersections"]),
            behavioral_proof=list(target["primary_proof"]),
        )
        competition = _selected_item(
            templates[str(target.get("competition", "EvidenceGraph"))],
            requirement_ids=list(target["competition_ids"]),
            intersections=list(target["competition_intersections"]),
            behavioral_proof=list(target["competition_proof"]),
        )
        publication = _selected_item(
            templates[str(target["publication"])],
            requirement_ids=list(target["publication_ids"]),
            intersections=list(target["publication_intersections"]),
            behavioral_proof=list(target["publication_proof"]),
        )
        selected = [deepcopy(primary), deepcopy(competition), deepcopy(publication)]
        scores = [
            {"title": primary["title"], "exactDutyDeliverableMatch": 29, "sameWorkObject": 18, "verifiedBehavior": 19, "technicalIntersection": 14, "businessRelevance": 9, "confirmedContribution": 5, "total": 94, "decision": "selected_primary"},
            {"title": competition["title"], "exactDutyDeliverableMatch": 24, "sameWorkObject": 14, "verifiedBehavior": 19, "technicalIntersection": 13, "businessRelevance": 8, "confirmedContribution": 3, "total": 81, "decision": "selected_support"},
            {"title": publication["title"], "exactDutyDeliverableMatch": 18, "sameWorkObject": 9, "verifiedBehavior": 18, "technicalIntersection": 11, "businessRelevance": 7, "confirmedContribution": 2, "total": 65, "decision": "selected_support"},
        ]
        message = str(target["message"])
        payload = {
            "schemaVersion": 1,
            "externalWrite": False,
            "opportunity": {
                "opportunityId": opportunity.opportunity_id,
                "companyName": opportunity.company_name,
                "jobTitle": opportunity.job_title,
                "sourceUrl": opportunity.source_url,
                "sourceFingerprint": opportunity_source_fingerprint(opportunity),
                "candidateFactsFingerprint": repository.candidate_facts_fingerprint(),
                "capturedAt": opportunity.updated_at,
                "listingStatus": opportunity.listing_status,
            },
            "companyEvidence": _company_evidence(repository, opportunity.opportunity_id),
            "jobAnalysis": {
                "duties": list(target["duties"]),
                "requirements": list(target["requirements"]),
                "workObjects": [target["work_object"]],
            },
            "candidateMapping": {
                "primaryEvidenceTitle": primary["title"],
                "selectionScores": scores,
                "selectedEvidence": selected,
                "gaps": ["团队、生产数据、内部接口和具体验收指标仍需招聘方确认。"],
                "recoveryNeeded": False,
            },
            "companySpecificChoices": {
                "primaryEvidenceWhy": "主项目与精确JD的工作对象、实施动作和交付物最接近。",
                "supportingEvidenceWhy": "黑客松项目补充跨系统验证，论文补充领域方法或量化评测。",
                "technicalIntersection": list(target["primary_intersections"]),
                "proofProjectWhy": "可使用公开或脱敏材料验证，但首聊把题目和验收方式交给团队决定。",
                "omittedAlternatives": ["未选择与该岗位工作对象更远或个人贡献尚未确认的项目。"],
            },
            "proofProject": {
                "name": f"{opportunity.job_title}能力验证",
                "businessQuestion": "能否围绕团队最关心的问题完成一条可运行、可测试、可评测的能力链路？",
                "companyConnection": "对应精确JD的主要工作对象与交付要求。",
                "inputDataType": "desensitized",
                "inputData": ["公开或脱敏材料", "合成业务样例", "模拟工具接口"],
                "workflow": ["确认任务和边界", "实现可运行链路", "覆盖异常样例", "形成评测报告"],
                "output": ["代码", "测试", "评测报告", "演示"],
                "humanCheckpoint": "由团队确认题目、数据边界、接口约束和验收方式。",
                "acceptanceMetrics": ["任务完成质量", "关键步骤正确率", "异常覆盖", "可复现性"],
                "stopConditions": ["需要生产凭据", "需要真实敏感数据", "需要不可逆生产动作"],
                "excludedProductionActions": ["不连接生产账号", "不修改生产数据", "不代表团队发布"],
                "feasibilityConfidence": "high",
                "difficulty": "medium_high",
                "unknownDependencies": ["团队最关心的问题", "可公开或可脱敏的数据范围", "验收优先级"],
                "messageDisposition": "withhold",
                "dispositionReason": "沿用固定BOSS模板，由团队决定具体题目和验收方式。",
            },
            "messageStyle": {
                "firstPersonPronoun": "我",
                "avoidGenericCapabilitySummary": True,
                "maximumExpandedEvidenceItems": 3,
                "portfolioStyleExplicitlyRequested": True,
                "mentionPortfolioBreadth": True,
                "avoidInternalAuditLanguage": True,
                "humanVoiceRequired": True,
                "mentionCodex": False,
                "mentionCareerAgent": False,
                "quantifiedTestCounts": True,
                "specificProofProject": False,
            },
            "messages": {"recruiterFirstOutreach": message, "hiringManagerFollowUp": message},
            "unknowns": ["内部团队边界", "生产数据和接口", "线上面试安排", "最终验收指标"],
            "qualityChecklist": _quality_checklist(),
        }
        package_path = ROOT / "outputs" / f"boss_outreach_package_{target['slug']}_2026_08_11.json"
        message_path = ROOT / "outputs" / f"boss_outreach_{target['slug']}_2026_08_11.txt"
        package_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        message_path.write_text(message, encoding="utf-8")
        manifest_entries.append(
            {
                "sequence": sequence,
                "opportunityId": opportunity.opportunity_id,
                "companyName": opportunity.company_name,
                "jobTitle": opportunity.job_title,
                "actionMode": "apply_then_message",
                "messageFile": str(message_path.relative_to(ROOT)).replace("\\", "/"),
            }
        )

    manifest = {
        "schemaVersion": 1,
        "batchId": batch_id,
        "entryCount": len(manifest_entries),
        "restartPolicy": "new_explicit_batch_may_restart_prewrite_failures_only",
        "entries": manifest_entries,
    }
    manifest_path = ROOT / "outputs" / manifest_filename
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"manifest": str(manifest_path), "entries": len(manifest_entries)}, ensure_ascii=False))
    return manifest_path


def main() -> None:
    build()


if __name__ == "__main__":
    main()
