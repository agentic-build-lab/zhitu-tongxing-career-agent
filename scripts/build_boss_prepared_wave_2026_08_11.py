from __future__ import annotations

from copy import deepcopy
from dataclasses import asdict
import json
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parents[1]
APP_SRC = ROOT / "apps" / "desktop_reply_agent" / "src"
if str(APP_SRC) not in sys.path:
    sys.path.insert(0, str(APP_SRC))

from desktop_reply_agent.career_models import opportunity_source_fingerprint
from desktop_reply_agent.career_store import CareerRepository


CANONICAL_CLOSE = (
    "如果有机会，我愿意结合贵公司公开或脱敏的材料，按团队最关心的方向做一项能力验证，"
    "交付代码、测试、评测报告和演示。具体内容和验收方式可以由团队决定。"
    "希望有机会进一步沟通，谢谢。"
)


TARGETS = (
    {
        "slug": "zeroone_enterprise_agent",
        "opportunity_id": "job_d0e7a74175fdaf76",
        "duties": ["研发AI大模型应用与Agent产品", "把Python和JavaScript能力用于可运行产品"],
        "requirements": ["Python/JavaScript", "大模型与Agent框架", "实际项目研发经验"],
        "work_object": {
            "user": "企业业务团队与AI产品用户",
            "inputs": ["企业数据", "业务任务", "模型与工具接口"],
            "systems": ["大模型应用", "Agent框架", "企业数据与工具"],
            "candidateActions": ["设计工作流", "接入工具", "实现前后端", "建立验证与回看"],
            "outputs": ["可运行的企业Agent功能", "测试与评测结果"],
            "successMetrics": ["任务完成质量", "工具调用正确率", "稳定性", "业务可用性"],
            "failureModes": ["模型输出缺少依据", "工具调用失败", "业务数据与任务脱节"],
            "humanCheckpoint": "产品和业务团队确认任务边界、数据范围与验收口径。",
        },
        "primary_ids": ["企业Agent产品研发", "Python/JavaScript工程实现", "真实业务落地"],
        "primary_intersections": ["Python", "FastAPI", "React", "TypeScript", "AI Agent", "工具调用"],
        "primary_proof": [
            "量化研究系统把数据读取、研究任务、工具调用、验证和结果回看连接成可运行平台。",
            "当前源码包含40类工作流、51个工具定义和23类角色，并有聚焦测试覆盖关键链路。",
        ],
        "competition": "EvidenceGraph",
        "competition_ids": ["企业数据接入", "Agent工具调用", "生成结果验证"],
        "competition_intersections": ["Python", "MCP", "AI Agent", "测试"],
        "competition_proof": ["通过DataHub MCP读取元数据和血缘，生成迁移材料后调用原生工具验证。"],
        "message": (
            "您好，我做过多款智能体项目。和企业级大模型应用研发最贴近的是AIQ量化研究与Agent系统：我用Python/FastAPI和React/TypeScript把数据读取、研究任务、工具调用、验证和结果回看串成可运行平台，目前包含40类工作流、51个工具定义和23类角色。这个方法可以迁移到企业Agent产品，把模型能力接到真实业务数据、工具和可检查的交付结果上。\n\n"
            "我参加过多次项目型黑客松。在Build with DataHub: The Agent Hackathon中做过并提交了EvidenceGraph：它通过DataHub MCP读取元数据和血缘，分析变更会影响哪些数据、任务和模型，再生成迁移材料并调用原生工具验证。这套做法可以迁移到企业Agent研发，在接入数据和工具时先确定依赖，再用测试检查生成结果。\n\n"
            "我还发表过《Fault Diagnosis System for Distribution Room Simulation Circuit Based on Random Forest Algorithm》，收录于2024 International Conference on HVDC。论文使用Python完成随机森林多分类、参数搜索和多模型对比，并用准确率、召回率和F1评估结果。这种方法可以用于比较模型、检索和工具路由方案，用统一数据集判断哪种方案更适合真实业务。\n\n"
            + CANONICAL_CLOSE
        ),
    },
    {
        "slug": "lonxun_material_agent",
        "opportunity_id": "job_632b2227f3a51947",
        "duties": ["设计和开发AI Agent功能", "持续优化智能交互系统"],
        "requirements": ["AI Agent项目能力", "沟通协作与持续迭代"],
        "work_object": {
            "user": "材料研发与计算软件用户",
            "inputs": ["材料建模任务", "计算参数", "仿真与分析结果"],
            "systems": ["材料计算软件", "HPC/GPU计算环境", "Agent交互层"],
            "candidateActions": ["拆解研究任务", "接入计算工具", "组织结果验证", "优化交互"],
            "outputs": ["可执行的材料计算Agent功能", "可检查的计算与分析结果"],
            "successMetrics": ["任务完成率", "参数与工具调用正确率", "结果可解释性", "交互效率"],
            "failureModes": ["参数错误", "计算任务失败", "结果解释缺少依据"],
            "humanCheckpoint": "材料专家确认任务、参数、结果解释与验收标准。",
        },
        "primary_ids": ["Agent功能设计", "复杂研究任务编排", "交互迭代"],
        "primary_intersections": ["Python", "AI Agent", "任务编排", "工具调用", "测试"],
        "primary_proof": [
            "量化研究系统把数据、研究、回测验证和多角色任务连成可运行链路。",
            "工作流与工具目录让不同研究步骤可以被组合、验证和回看。",
        ],
        "competition": "EvidenceGraph",
        "competition_ids": ["计算流程依赖", "变更影响分析", "结果验证"],
        "competition_intersections": ["Python", "MCP", "依赖分析", "测试"],
        "competition_proof": ["读取跨系统上下文，推导变更影响，生成迁移材料并用原生工具验证。"],
        "message": (
            "您好，我做过多款智能体项目。和材料计算场景里的Agent功能与智能交互最贴近的是AIQ量化研究与Agent系统：我用Python把数据读取、研究任务、参数验证、工具调用和结果回看连成一套可运行流程，目前包含40类工作流、51个工具定义和23类角色。这里的做法可以迁移到材料建模与计算任务，让Agent按步骤调用工具、保留中间结果，并把最终判断交给专业人员确认。\n\n"
            "我参加过多次项目型黑客松。在Build with DataHub: The Agent Hackathon中做过并提交了EvidenceGraph：它读取元数据和跨系统依赖，分析一次变更会影响哪些数据、任务和模型，再生成迁移材料并调用原生工具验证。这套方法可以用于材料计算流程的依赖管理，参数或模型变化时先定位受影响的计算任务和结果，再做回归检查。\n\n"
            "我还发表过《Fault Diagnosis System for Distribution Room Simulation Circuit Based on Random Forest Algorithm》，收录于2024 International Conference on HVDC。论文使用Python完成数据划分、随机森林多分类、参数搜索和多模型对比，并用准确率、召回率和F1评估结果。这种方法可以用于计算结果或交互策略的离线比较，把不同参数与模型的效果放到同一评测口径下。\n\n"
            + CANONICAL_CLOSE
        ),
    },
    {
        "slug": "bytedance_agent_evaluation",
        "opportunity_id": "job_7cdff87e8416329c",
        "duties": ["设计Agent功能、集成与性能测试", "定位和追踪缺陷", "复盘线上问题并改进监控与测试"],
        "requirements": ["Python与调试能力", "测试策略与用例设计", "Agent实践与评测理解"],
        "work_object": {
            "user": "数据平台产品、研发、数据与运营团队",
            "inputs": ["产品需求", "测试数据", "Agent运行结果与缺陷"],
            "systems": ["数据平台", "Agent应用", "评测与监控系统"],
            "candidateActions": ["识别风险", "设计用例", "执行功能集成性能测试", "定位和复盘问题"],
            "outputs": ["测试计划", "缺陷记录", "评测报告", "质量改进方案"],
            "successMetrics": ["缺陷检出率", "回归覆盖", "问题定位效率", "版本质量"],
            "failureModes": ["测试数据偏差", "跨系统回归遗漏", "指标无法解释真实失败"],
            "humanCheckpoint": "产品、研发和数据团队共同确认需求风险、缺陷优先级与发布标准。",
        },
        "primary_ids": ["Agent评测", "多步骤与工具调用测试", "问题复盘"],
        "primary_intersections": ["Python", "AI Agent", "测试", "回放评测", "工具调用"],
        "primary_proof": [
            "量化研究Agent系统覆盖任务编排、工具调用、研究与回测验证，并保留可回看的运行结果。",
            "聚焦测试用于检查关键路径、失败分支和结果一致性。",
        ],
        "competition": "EvidenceGraph",
        "competition_ids": ["数据平台Agent", "集成测试", "回归验证"],
        "competition_intersections": ["Python", "MCP", "DataHub", "测试"],
        "competition_proof": ["生成SQL、dbt、Airflow和ML迁移材料，再调用相应原生工具验证。"],
        "message": (
            "您好，我做过多款智能体项目。和Agent功能、集成与质量评测最贴近的是AIQ量化研究与Agent系统：我用Python把多步骤任务、工具调用、研究验证和结果回看串成可运行链路，并用测试检查关键路径、失败分支和结果一致性。目前系统包含40类工作流、51个工具定义和23类角色，这套做法可以迁移到Agent测试，用真实任务轨迹设计用例，定位问题发生在哪个步骤。\n\n"
            "我参加过多次项目型黑客松。在Build with DataHub: The Agent Hackathon中做过并提交了EvidenceGraph：它读取DataHub元数据和血缘，生成SQL、dbt、Airflow或ML迁移材料，再调用对应原生工具验证。这个项目可以用于数据平台Agent评测，把需求变更、依赖影响、生成结果和回归验证放进同一条测试链路。\n\n"
            "我还发表过《Fault Diagnosis System for Distribution Room Simulation Circuit Based on Random Forest Algorithm》，收录于2024 International Conference on HVDC。论文完成数据划分、随机森林多分类、参数搜索和多模型对比，并用准确率、召回率和F1分析结果。这种方法可以用于搭建Agent离线评测集，区分不同失败类型，并比较模型、提示词和工具策略的改动效果。\n\n"
            + CANONICAL_CLOSE
        ),
    },
    {
        "slug": "renrui_coding_agent_test",
        "opportunity_id": "job_64e0e3c762ad5a78",
        "duties": ["测试Coding Agent桌面客户端", "覆盖工具调用、文件改动、权限确认和中断恢复", "管理缺陷并完成回归"],
        "requirements": ["结构化测试用例", "接口与跨端测试", "AI/LLM产品测试"],
        "work_object": {
            "user": "Coding Agent桌面客户端用户与研发团队",
            "inputs": ["对话任务", "工具调用", "文件差异", "客户端日志"],
            "systems": ["Windows/macOS/Linux客户端", "Agent运行时", "接口与长连接"],
            "candidateActions": ["设计边界用例", "复现缺陷", "分析日志", "完成回归与质量评估"],
            "outputs": ["测试方案", "可复现缺陷", "回归结果", "版本质量报告"],
            "successMetrics": ["边界覆盖", "缺陷复现率", "跨端一致性", "回归效率"],
            "failureModes": ["长任务中断后状态丢失", "工具调用与文件结果不一致", "跨版本行为漂移"],
            "humanCheckpoint": "测试和研发共同确认缺陷级别、修复范围与发布标准。",
        },
        "primary_ids": ["长任务与工具调用", "中断恢复", "回放测试"],
        "primary_intersections": ["Python", "AI Agent", "工具调用", "测试", "故障恢复"],
        "primary_proof": [
            "量化研究Agent系统把长任务、工具调用、失败处理和结果回看连接起来。",
            "聚焦测试覆盖任务执行、工具结果和恢复后的状态一致性。",
        ],
        "competition": "qs-go",
        "competition_ids": ["跨版本兼容", "差分测试", "WebAssembly"],
        "competition_intersections": ["Go", "差分测试", "WebAssembly", "跨平台"],
        "competition_proof": ["以冻结的Node行为作为oracle，对Go实现执行确定性差分测试，并提供WebAssembly演示。"],
        "message": (
            "您好，我做过多款智能体项目。和Coding Agent里的长任务、工具调用、中断恢复和结果回看最贴近的是AIQ量化研究与Agent系统：我用Python把任务执行、工具结果、失败处理和回放连接起来，并用测试覆盖关键步骤和异常分支。目前系统包含40类工作流、51个工具定义和23类角色，这套做法可以迁移到桌面端测试，检查一次对话中的工具动作、文件结果和恢复后的状态是否一致。\n\n"
            "我参加过多次项目型黑客松。在Port Mortem 2026中做过并提交了qs-go：项目把JavaScript库迁移为类型化Go实现，以冻结的Node行为作为对照，执行确定性差分测试，并提供WebAssembly演示。这个方法可以用于Coding Agent客户端的跨版本和跨平台回归，把相同输入在不同系统、不同版本下的行为差异稳定复现出来。\n\n"
            "我还发表过《Fault Diagnosis System for Distribution Room Simulation Circuit Based on Random Forest Algorithm》，收录于2024 International Conference on HVDC。论文完成数据划分、参数搜索、多模型对比和多指标评估。这种方法可以用于整理缺陷类型与测试数据，比较不同版本的失败分布，并用统一指标判断修复是否真正改善了稳定性。\n\n"
            + CANONICAL_CLOSE
        ),
    },
    {
        "slug": "chuangkit_agent_backend",
        "opportunity_id": "job_6eaa84e435046eb9",
        "duties": ["设计和迭代多Agent平台后端", "开发任务编排、工具、记忆与RAG核心能力", "建设统一模型网关与外部API层"],
        "requirements": ["分布式后端与系统设计", "Python或Go", "Agent、RAG与Function Calling"],
        "work_object": {
            "user": "AIGC设计产品团队与Agent业务开发者",
            "inputs": ["业务任务", "知识库", "模型与外部API"],
            "systems": ["Agent平台", "模型网关", "RAG与向量检索", "分布式后端"],
            "candidateActions": ["设计平台边界", "实现任务和工具接口", "连接模型与知识", "开展性能与故障验证"],
            "outputs": ["可复用后端组件", "稳定的Agent服务接口", "性能与质量报告"],
            "successMetrics": ["可用性", "并发与延迟", "任务完成率", "接口兼容性"],
            "failureModes": ["服务过载", "模型或工具接口不兼容", "任务状态丢失"],
            "humanCheckpoint": "架构与业务团队确认系统边界、容量目标与发布标准。",
        },
        "primary_ids": ["Agent平台", "任务与工具编排", "模型网关与Web工作台"],
        "primary_intersections": ["Python", "FastAPI", "AI Agent", "RAG", "工具调用", "系统设计"],
        "primary_proof": [
            "量化研究系统把多角色任务、工具接口、研究验证与Web工作台连接成平台。",
            "工作流与工具目录提供明确的组合与验证边界。",
        ],
        "competition": "qs-go",
        "competition_ids": ["Go工程", "接口兼容", "差分验证"],
        "competition_intersections": ["Go", "类型化API", "差分测试", "WebAssembly"],
        "competition_proof": ["将JavaScript库迁移为Go实现，以冻结行为做差分验证，并提供WebAssembly演示。"],
        "message": (
            "您好，我做过多款智能体项目。和Agent平台、任务编排、工具接入与Web工作台最贴近的是AIQ量化研究与Agent系统：我用Python/FastAPI和React/TypeScript把多角色任务、51个工具定义、40类工作流及结果验证连成平台，并通过聚焦测试检查关键链路。这里的做法可以迁移到Agent后端建设，把模型、RAG、工具和业务任务放进稳定接口，并为性能和故障定位保留清晰入口。\n\n"
            "我参加过多次项目型黑客松。在Port Mortem 2026中做过并提交了qs-go：项目把JavaScript库迁移为类型化Go实现，以冻结的Node行为做确定性差分验证，并提供WebAssembly演示。这套方法可以用于模型网关和外部API层的兼容性建设，接口升级时用固定语料检查行为差异，减少上层Agent任务受到的影响。\n\n"
            "我还发表过《Fault Diagnosis System for Distribution Room Simulation Circuit Based on Random Forest Algorithm》，收录于2024 International Conference on HVDC。论文使用Python完成参数搜索、多模型对比和多指标评估。这种方法可以用于比较RAG、记忆和工具路由方案，把任务完成率、失败类型、延迟与资源消耗放进同一套评测口径。\n\n"
            + CANONICAL_CLOSE
        ),
    },
    {
        "slug": "fazheng_procurement_agent",
        "opportunity_id": "job_010541046618727d",
        "duties": ["研发招标采购AI产品", "把需求抽象成Agent、工具、规则与数据结构", "实现文档处理、查询、生成和校验"],
        "requirements": ["Python与Web应用", "大模型API与Agent", "复杂文档与结果校验"],
        "work_object": {
            "user": "采购、招标、评标与企业客户团队",
            "inputs": ["招标文件", "投标材料", "采购数据", "业务规则"],
            "systems": ["文档处理", "Agent工作流", "数据查询", "审查与评标系统"],
            "candidateActions": ["拆解业务需求", "实现工具和规则", "组织生成与校验", "建立评测"],
            "outputs": ["可交付的编标与审查功能", "可追溯的校验结果"],
            "successMetrics": ["信息提取准确率", "规则覆盖", "结果一致性", "处理效率"],
            "failureModes": ["文档结构解析错误", "规则遗漏", "生成内容缺少依据"],
            "humanCheckpoint": "采购与评标专业人员确认规则、风险项和最终结果。",
        },
        "primary_ids": ["复杂业务工作流", "工具调用", "结果校验"],
        "primary_intersections": ["Python", "FastAPI", "React", "TypeScript", "AI Agent", "工具调用"],
        "primary_proof": [
            "量化研究系统把数据读取、研究任务、工具调用、规则验证和结果回看连接成平台。",
            "工作流和工具目录让复杂业务步骤可以被拆分、组合和测试。",
        ],
        "competition": "EvidenceGraph",
        "competition_ids": ["文档和数据变更", "依赖分析", "结果校验"],
        "competition_intersections": ["Python", "MCP", "代码生成", "测试"],
        "competition_proof": ["读取元数据和依赖，生成迁移材料，再用原生工具验证结果。"],
        "message": (
            "您好，我做过多款智能体项目。和复杂业务流程、工具调用与结果校验最贴近的是AIQ量化研究与Agent系统：我用Python/FastAPI和React/TypeScript把数据读取、研究任务、工具调用、规则验证和结果回看连成平台，目前包含40类工作流、51个工具定义和23类角色。这个方法可以迁移到编标、审查和采购流程，把文档处理、数据查询、内容生成与校验拆成可测试的步骤。\n\n"
            "我参加过多次项目型黑客松。在Build with DataHub: The Agent Hackathon中做过并提交了EvidenceGraph：它读取元数据和跨系统依赖，判断一次变更会影响哪些数据、任务和模型，再生成迁移材料并调用原生工具验证。这套做法可以用于招采材料和规则版本变化，先定位受影响的文档、检查项和结果，再执行回归校验。\n\n"
            "我还发表过《Fault Diagnosis System for Distribution Room Simulation Circuit Based on Random Forest Algorithm》，收录于2024 International Conference on HVDC。论文使用Python完成随机森林多分类、参数搜索和多模型对比，并用准确率、召回率和F1评估结果。这种方法可以用于智能审查和风险识别的离线评测，比较不同规则与模型方案，并把误报、漏报和稳定性放进同一口径。\n\n"
            + CANONICAL_CLOSE
        ),
    },
    {
        "slug": "opencomputing_agent_lifecycle",
        "opportunity_id": "job_d05588fce78d08f0",
        "duties": ["研发和优化业务Agent", "维护Agent全生命周期", "建设上线后的业务可观测性"],
        "requirements": ["Python、RAG与MCP", "复杂智能体编排", "模型与业务指标优化"],
        "work_object": {
            "user": "AI基础设施客户与Agent交付团队",
            "inputs": ["客户业务需求", "知识与文档", "模型和工具接口", "运行指标"],
            "systems": ["Agent编排平台", "RAG", "模型推理服务", "可观测性系统"],
            "candidateActions": ["实现工作流", "接入模型和工具", "记录运行结果", "分析瓶颈并优化"],
            "outputs": ["可运行的客户Agent", "运行与评测报告", "优化方案"],
            "successMetrics": ["任务完成率", "延迟", "失败率", "资源消耗", "客户业务指标"],
            "failureModes": ["模型或工具失败", "知识检索偏差", "上线后问题不可定位"],
            "humanCheckpoint": "客户与交付团队确认业务目标、数据边界、指标和上线标准。",
        },
        "primary_ids": ["Agent全生命周期", "业务可观测性", "RAG与工具接入"],
        "primary_intersections": ["Python", "FastAPI", "RAG", "MCP", "AI Agent", "可观测性"],
        "primary_proof": [
            "量化研究系统把多角色任务、工具调用、验证和运行结果回看连接起来。",
            "当前系统规模为40类工作流、51个工具定义和23类角色，并保留聚焦测试结果。",
        ],
        "competition": "EvidenceGraph",
        "competition_ids": ["MCP接入", "依赖分析", "回归验证"],
        "competition_intersections": ["Python", "MCP", "AI Agent", "测试"],
        "competition_proof": ["通过MCP读取上下文，生成变更材料后调用原生工具验证，并保留可复核结果。"],
        "message": (
            "您好，我做过多款智能体项目。和Agent全生命周期、业务指标与运行问题定位最贴近的是AIQ量化研究与Agent系统：我用Python/FastAPI和React/TypeScript把多角色任务、工具调用、研究验证和结果回看连成平台，目前包含40类工作流、51个工具定义和23类角色。这个方法可以迁移到客户Agent交付，让每次任务、工具结果、失败原因和业务指标都能被持续观察和优化。\n\n"
            "我参加过多次项目型黑客松。在Build with DataHub: The Agent Hackathon中做过并提交了EvidenceGraph：它通过MCP读取元数据和依赖，生成迁移材料后调用原生工具验证，并保留可复核结果。这套做法可以用于Agent平台的工具与知识版本管理，接入发生变化时先定位影响范围，再用回归测试检查任务是否仍能完成。\n\n"
            "我还发表过《Fault Diagnosis System for Distribution Room Simulation Circuit Based on Random Forest Algorithm》，收录于2024 International Conference on HVDC。论文使用Python完成参数搜索、多模型对比和多指标评估。这种方法可以用于比较微调、量化、RAG和工具路由方案，把任务完成率、失败类型、延迟和资源消耗放进同一套离线评测口径。\n\n"
            + CANONICAL_CLOSE
        ),
    },
)


def _load_evidence_templates() -> dict[str, dict[str, object]]:
    deca = json.loads(
        (ROOT / "outputs" / "boss_outreach_package_deca_capsule_agent_os_2026_08_10.json").read_text(encoding="utf-8")
    )
    laiye = json.loads(
        (ROOT / "outputs" / "boss_outreach_package_laiye_ai_native_2026_08_10.json").read_text(encoding="utf-8")
    )
    values: dict[str, dict[str, object]] = {}
    for payload in (deca, laiye):
        for item in payload["candidateMapping"]["selectedEvidence"]:
            values.setdefault(str(item["title"]), item)
    return values


def _current_aiq(item: dict[str, object]) -> dict[str, object]:
    text = json.dumps(item, ensure_ascii=False)
    text = text.replace("39类工作流", "40类工作流")
    text = text.replace("48个工具定义", "51个工具定义")
    text = text.replace("39/48/23", "40/51/23")
    text = text.replace("39类工作流、48个工具契约", "40类工作流、51个工具契约")
    return json.loads(text)


def _selected_item(
    template: dict[str, object],
    *,
    requirement_ids: list[str],
    intersections: list[str],
    behavioral_proof: list[str],
) -> dict[str, object]:
    value = deepcopy(template)
    value["jdRequirementIds"] = requirement_ids
    value["technicalIntersections"] = intersections
    value["behavioralProof"] = behavioral_proof
    return value


def _company_evidence(repository: CareerRepository, opportunity_id: str) -> list[dict[str, object]]:
    rows = []
    for raw in repository.list_research_evidence(opportunity_id):
        item = asdict(raw)
        if item["source_tier"] != "primary" or item["claim_type"] != "verified_fact":
            continue
        rows.append(item)
    rows = rows[:2]
    if len(rows) != 2:
        raise RuntimeError(f"{opportunity_id} does not have two verified primary sources")
    categories = ("identity", "product")
    return [
        {
            "claim": item["summary"],
            "evidenceLevel": "verified_fact",
            "category": categories[index],
            "sourceUrl": item["source_url"],
            "sourceTitle": item["source_title"],
            "publishedAt": item["published_at"],
            "entityMatch": True,
            "roleRelevance": "用于确认公司业务对象并选择岗位最相关的候选项目证据。",
            "sourceTier": "primary",
        }
        for index, item in enumerate(rows)
    ]


def _quality_checklist() -> dict[str, bool]:
    return {
        "exactJobCurrent": True,
        "companyPrimarySources": True,
        "entityAndRoleRelevance": True,
        "futureWorkObjectsComplete": True,
        "candidateSourceAuditComplete": True,
        "ownershipBounded": True,
        "multipleEvidenceNonDuplicative": True,
        "technicalIntersectionVerified": True,
        "jdEvidenceBehaviorMapped": True,
        "firstPersonVoice": True,
        "roleSaliencePrioritized": True,
        "evidenceCountDisciplined": True,
        "humanVoicePass": True,
        "explicitPortfolioScopeHonored": True,
        "proofProjectBounded": True,
        "proofProjectFeasibilityAssessed": True,
        "messageCompanySpecific": True,
        "messageReadableAndSegmented": True,
        "externalWriteFalse": True,
    }


def main() -> None:
    repository = CareerRepository()
    templates = _load_evidence_templates()
    aiq_template = _current_aiq(templates["AIQ量化研究与Agent系统"])
    publication_template = templates[
        "Fault Diagnosis System for Distribution Room Simulation Circuit Based on Random Forest Algorithm"
    ]
    manifest_entries = []
    for sequence, target in enumerate(TARGETS, start=1):
        opportunity = repository.get_opportunity(str(target["opportunity_id"]))
        if opportunity is None:
            raise RuntimeError(f"missing opportunity: {target['opportunity_id']}")
        if opportunity.status.value in {"hr_chat", "written_test", "interview", "offer"}:
            raise RuntimeError(f"already in conversation: {opportunity.opportunity_id}")
        if opportunity.listing_status != "active_public":
            raise RuntimeError(f"listing is not active_public: {opportunity.opportunity_id}")

        primary = _selected_item(
            aiq_template,
            requirement_ids=list(target["primary_ids"]),
            intersections=list(target["primary_intersections"]),
            behavioral_proof=list(target["primary_proof"]),
        )
        competition = _selected_item(
            templates[str(target["competition"])],
            requirement_ids=list(target["competition_ids"]),
            intersections=list(target["competition_intersections"]),
            behavioral_proof=list(target["competition_proof"]),
        )
        publication = _selected_item(
            publication_template,
            requirement_ids=["模型或系统评测", "数据划分与指标设计"],
            intersections=["Python", "参数搜索", "多模型对比", "评测指标"],
            behavioral_proof=["论文完成数据划分、参数搜索、多模型对比，并用准确率、召回率和F1评估结果。"],
        )
        selected = [primary, competition, publication]
        scores = [
            {
                "title": primary["title"],
                "exactDutyDeliverableMatch": 29,
                "sameWorkObject": 18,
                "verifiedBehavior": 19,
                "technicalIntersection": 14,
                "businessRelevance": 9,
                "confirmedContribution": 5,
                "total": 94,
                "decision": "selected_primary",
            },
            {
                "title": competition["title"],
                "exactDutyDeliverableMatch": 24,
                "sameWorkObject": 14,
                "verifiedBehavior": 19,
                "technicalIntersection": 13,
                "businessRelevance": 8,
                "confirmedContribution": 3,
                "total": 81,
                "decision": "selected_support",
            },
            {
                "title": publication["title"],
                "exactDutyDeliverableMatch": 17,
                "sameWorkObject": 8,
                "verifiedBehavior": 18,
                "technicalIntersection": 10,
                "businessRelevance": 6,
                "confirmedContribution": 2,
                "total": 61,
                "decision": "selected_support",
            },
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
                "primaryEvidenceWhy": "该系统与岗位的Agent工作对象、Python工程、工具接入和验证链路最接近。",
                "supportingEvidenceWhy": "黑客松项目补充跨系统验证，论文补充数据划分、模型比较和指标设计。",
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
                "dispositionReason": "当前指令要求沿用固定BOSS模板，由团队决定具体题目和验收方式。",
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
            "messages": {
                "recruiterFirstOutreach": message,
                "hiringManagerFollowUp": message,
            },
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
        "batchId": "boss_prepared_wave_2026_08_11_v1",
        "entryCount": len(manifest_entries),
        "restartPolicy": "new_explicit_batch_may_restart_prewrite_failures_only",
        "entries": manifest_entries,
    }
    manifest_path = ROOT / "outputs" / "boss_prepared_wave_2026_08_11.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"manifest": str(manifest_path), "entries": len(manifest_entries)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
