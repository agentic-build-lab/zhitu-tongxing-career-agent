from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import json
from typing import Any, Iterable

from .candidate_evidence import CandidateEvidenceService
from .career_models import ApplicationStatus, CandidateEvidenceStatus
from .career_store import CareerRepository


ROLE_FOCUS_LABELS = {
    "agent_platform": "Agent编排与生产工程",
    "industrial_agent": "垂直行业与工业智能化",
    "conversation_agent": "对话、客服与销售智能体",
    "multimodal_cv": "多模态、视觉与时序感知",
    "research_solution": "研究、需求分析与方案设计",
    "frontend_product": "前端产品化与可审计交互",
}

ROLE_FOCUS_TERMS = {
    "agent_platform": (
        "agent",
        "智能体",
        "langgraph",
        "langchain",
        "rag",
        "mcp",
        "工作流",
        "状态流转",
        "多agent",
        "多智能体",
        "异步",
        "接口",
        "api",
        "熔断",
        "降级",
        "人工兜底",
        "可观测",
    ),
    "industrial_agent": (
        "能源",
        "电力",
        "工业",
        "制造",
        "设备",
        "运维",
        "故障",
        "场站",
        "风电",
        "火电",
        "振动",
        "时序",
        "生产",
        "业务落地",
        "客户交付",
    ),
    "conversation_agent": (
        "客服",
        "销售",
        "对话",
        "回复",
        "客户",
        "知识库",
        "意图",
        "会话",
        "sop",
        "话术",
        "沟通",
    ),
    "multimodal_cv": (
        "多模态",
        "视觉",
        "图像",
        "视频",
        "计算机视觉",
        "深度估计",
        "检测",
        "时序",
        "振动",
        "传感",
        "ocr",
        "asr",
    ),
    "research_solution": (
        "需求分析",
        "方案设计",
        "技术选型",
        "研究",
        "调研",
        "评测",
        "验证",
        "知识图谱",
        "行业",
        "解决方案",
        "迭代",
    ),
    "frontend_product": (
        "前端",
        "react",
        "typescript",
        "可视化",
        "交互",
        "ui",
        "用户体验",
        "产品",
        "three.js",
    ),
}


@dataclass(frozen=True, slots=True)
class EvidencePositioningTemplate:
    maturity_code: str
    maturity_label: str
    category_weights: dict[str, int]
    angles: dict[str, str]
    relearn_checklist: tuple[str, ...]
    deep_dive_questions: tuple[str, ...]
    answer_outline: tuple[str, ...]
    boundaries: tuple[str, ...]


POSITIONING_TEMPLATES: dict[str, EvidencePositioningTemplate] = {
    "candidate_evidence_publication_hvdc_random_forest": EvidencePositioningTemplate(
        maturity_code="source_grounded_contribution_pending",
        maturity_label="论文内容有原稿；个人贡献待核对",
        category_weights={
            "industrial_agent": 50,
            "research_solution": 34,
            "multimodal_cv": 25,
            "agent_platform": 15,
        },
        angles={
            "industrial_agent": (
                "把论文定位成工业现场“电气数据—故障分类—三维展示—人工处置”"
                "闭环。针对能源或制造业Agent岗位，重点讲数据口径、模型评测、"
                "Python与Unity系统衔接，以及误判时的安全边界。"
            ),
            "agent_platform": (
                "这不是大模型Agent论文，但它能证明对生产闭环的理解：模型输出"
                "必须进入可观测界面、历史数据和人工处置流程，不能只停留在算法准确率。"
            ),
            "multimodal_cv": (
                "突出三相电流与电压等多通道信号、故障类别和混淆矩阵，迁移到"
                "视频/时序/振动融合岗位时，说明时间对齐、证据追踪与误报漏报权衡。"
            ),
            "research_solution": (
                "突出从业务故障定义、数据划分、模型比较到系统展示的完整研究链路，"
                "用于回答需求分析、技术选型和效果验证问题。"
            ),
        },
        relearn_checklist=(
            "记清6类状态：正常以及LG、LL、LLG、LLL、LLLG故障。",
            "复习输入字段Ia/Ib/Ic、Va/Vb/Vc，以及5895条训练样本、1966条验证样本和4:1划分。",
            "复习RandomizedSearchCV、n_estimators=500、max_features=3及随机森林投票机制。",
            "重新解释准确率、精确率、召回率、F1、混淆矩阵和类别不均衡下的评测风险。",
            "复习逻辑回归、SVC、梯度提升与随机森林的比较，以及为何不能只看单一指标。",
            "能画出外部数据—Python诊断—数据库—Unity3D展示—人工告警的系统链路。",
        ),
        deep_dive_questions=(
            "为什么这个场景选择随机森林，而不是神经网络、XGBoost或时序模型？",
            "训练集和验证集如何划分，怎样避免同一工况泄漏到两侧？",
            "某类故障样本很少时，准确率为什么可能误导，应该补哪些指标？",
            "模型上线后出现数据漂移、误报或传感器缺失时怎样降级和人工接管？",
            "如果改造成能源运维Agent，模型、知识库、规则和人工审核分别负责什么？",
        ),
        answer_outline=(
            "先用一句话说明配电室故障诊断的业务风险和输入输出。",
            "说明数据、故障标签、模型比较和选择随机森林的理由。",
            "只陈述已经核对的本人分工；尚未恢复的职责明确说正在依据原稿复核。",
            "用混淆矩阵和多指标说明效果验证，不把论文整体结果冒充个人成果。",
            "补充Python、数据库、Unity3D和人工告警的工程闭环。",
            "最后说明数据规模、细粒度故障和真实现场泛化的局限。"
        ),
        boundaries=(
            "作者顺序可由论文首页核对；具体个人职责尚未确认。",
            "不能在确认前声称独立完成模型、数据处理或Unity3D系统。",
            "论文系统与生产级能源Agent不是同一系统，迁移价值应明确表述为方法论。"
        ),
    ),
    "candidate_evidence_publication_omnidirectional_stereo": EvidencePositioningTemplate(
        maturity_code="source_grounded_contribution_pending",
        maturity_label="论文内容有原稿；个人贡献待核对",
        category_weights={
            "multimodal_cv": 50,
            "research_solution": 34,
            "industrial_agent": 24,
            "agent_platform": 12,
        },
        angles={
            "multimodal_cv": (
                "把论文定位为鱼眼畸变下的深度估计与不确定性建模：递归更新结构"
                "结合Mixture of Laplace Loss，对全向感知、多摄像头和现场视觉任务最相关。"
            ),
            "industrial_agent": (
                "面向巡检、机器人或场站视觉岗位，重点讲畸变、跨视角匹配、"
                "不确定性和实时性取舍，不把论文包装成已经完成工业部署。"
            ),
            "research_solution": (
                "突出把新的概率损失迁移到既有递归框架、设计对比实验并分析"
                "速度—精度权衡的研究能力。"
            ),
            "agent_platform": (
                "作为Agent岗位的辅助证据，重点不是框架本身，而是模型输出的不确定性"
                "怎样进入路由、复核、停止条件和人工兜底。"
            ),
        },
        relearn_checklist=(
            "复习全向立体匹配、鱼眼畸变、逆深度和多摄像头重叠视野的基本概念。",
            "复习RAFT式相关体、GRU递归更新和视差/深度迭代细化。",
            "解释Mixture of Laplace Loss的三个预测参数及其不确定性含义。",
            "记清训练流程：OmniThings预训练，OmniHouse与Sunny微调，并在五类数据上测试。",
            "复习表格中的误差阈值、MAE、相对误差和运行时间，不只背最终排名。",
            "准备为什么未来工作强调在不牺牲精度的前提下接近实时。"
        ),
        deep_dive_questions=(
            "混合拉普拉斯分布相比L1/L2损失解决了什么问题？",
            "递归更新为什么有效，GRU状态里应该保留哪些信息？",
            "概率分支给出的不确定性怎样校准，如何证明它可靠？",
            "跨数据集微调时如何判断模型学到的是场景纹理还是几何规律？",
            "如果部署到巡检机器人，怎样处理延迟、畸变、遮挡和低置信度结果？",
        ),
        answer_outline=(
            "先解释全向深度估计场景和鱼眼畸变带来的误差。",
            "说明递归匹配框架、概率损失及其与不确定性的关系。",
            "只使用已经恢复的本人贡献锚点；第四作者身份不能替代具体职责说明。",
            "说明训练、微调、跨天气测试和速度—精度评测。",
            "把不确定性迁移到Agent的审核路由与人工接管。",
            "主动说明实时性仍是论文明确留下的局限。"
        ),
        boundaries=(
            "论文首页显示第四作者；个人承担的模型、实验或写作部分仍需复核。",
            "不能把论文整体模型设计或全部实验写成个人独立工作。",
            "论文是算法研究证据，不等于已完成真实机器人或工业相机部署。"
        ),
    ),
    "candidate_evidence_publication_medical_registration_survey": EvidencePositioningTemplate(
        maturity_code="source_grounded_contribution_pending",
        maturity_label="综述内容有原稿；个人贡献待核对",
        category_weights={
            "research_solution": 50,
            "multimodal_cv": 32,
            "industrial_agent": 18,
            "agent_platform": 15,
        },
        angles={
            "research_solution": (
                "把综述定位为复杂技术版图梳理与选型能力：从刚性/仿射/非刚性"
                "空间变换，到监督、无监督、弱监督，再到GAN、对比学习、Transformer"
                "和渐进式策略。适合回答如何快速进入陌生行业并形成方案。"
            ),
            "multimodal_cv": (
                "突出多模态图像对齐、相似性度量、形变场正则化和长程依赖，"
                "用于视觉、多模态或医疗AI岗位的技术选型讨论。"
            ),
            "industrial_agent": (
                "迁移价值在于快速形成领域方法地图、评价维度和风险清单，"
                "不能把医学图像配准直接说成能源或制造业项目经验。"
            ),
            "agent_platform": (
                "用于说明Agent做行业研究时如何建立分类框架、比较证据和形成"
                "可追溯技术选型，而不是声称综述本身实现了Agent。"
            ),
        },
        relearn_checklist=(
            "复习配准中的moving image、fixed image、形变场、相似性项和正则项。",
            "区分刚性、仿射、非刚性/可变形配准及各自适用边界。",
            "比较全监督、无监督和弱监督的标注成本、训练信号与风险。",
            "复习GAN、对比学习、Transformer及卷积—Transformer混合结构的作用。",
            "复习渐进式、级联式和多尺度策略为什么有助于平滑形变场。",
            "准备综述选文范围、分类依据、比较维度和遗漏风险的说明。"
        ),
        deep_dive_questions=(
            "医学图像配准的目标函数通常包含哪两部分，为什么需要正则化？",
            "无监督配准没有真实形变标签时，训练信号从哪里来？",
            "弱监督方法在标签不完整或噪声标签下有什么风险？",
            "Transformer为什么适合长程依赖，又带来哪些计算与数据成本？",
            "做技术综述时怎样避免只罗列论文，真正形成可执行的选型结论？",
        ),
        answer_outline=(
            "先说明医学图像配准问题和临床/多模态分析价值。",
            "给出空间变换与学习范式两层分类框架。",
            "只说明已核对的本人综述分工；第二作者身份不能自动证明具体章节。",
            "用代表性方法比较监督信号、精度、标注成本和计算复杂度。",
            "把能力迁移到陌生行业调研、RAG知识组织和技术方案设计。",
            "主动说明这是一篇综述，不把文中各模型结果当作本人实验结果。"
        ),
        boundaries=(
            "论文首页显示第二作者；检索、筛选、章节写作等个人分工仍需复核。",
            "综述引用的模型和指标属于被调研研究，不能写成本人实现或实验结果。",
            "跨行业迁移只能描述研究方法与选型能力，不能冒充对应行业项目经验。"
        ),
    ),
    "candidate_evidence_project_ai_career_agent": EvidencePositioningTemplate(
        maturity_code="engineering_a_live_platform_b",
        maturity_label="工程证据A；真实平台执行待实站验证",
        category_weights={
            "agent_platform": 50,
            "research_solution": 40,
            "industrial_agent": 32,
            "frontend_product": 28,
            "conversation_agent": 25,
        },
        angles={
            "agent_platform": (
                "主讲可审计Agent控制面：岗位工作流、事实证据、MCP工具、租约与"
                "一次性令牌、幂等、浏览器隔离执行和外部写入权限门。"
            ),
            "research_solution": (
                "主讲怎样把岗位发现、企业尽调、要求统计、学习计划、简历和面试"
                "拆成可追溯工作流，并用硬门槛避免高总分掩盖单项风险。"
            ),
            "industrial_agent": (
                "迁移重点是把通用Agent能力接入真实业务：事实层、领域研究、"
                "人工审核、失败恢复和可观察运行，而不是只展示聊天界面。"
            ),
            "frontend_product": (
                "主讲本地Web工作台如何把岗位、证据、统计图、简历、对话和自动化"
                "状态统一展示，并隐藏本地路径与内部指纹。"
            ),
        },
        relearn_checklist=(
            "能画出桌面核心、MCP、loopback API、Web前端、Chrome扩展、Native Host和隔离执行器。",
            "复习65个MCP工具的权限分层、工作项领取、续租、产物提交和完成绑定。",
            "解释候选人证据草稿、本人确认、用途授权和简历/HR/面试消费边界。",
            "解释岗位去重、JD版本、评估新鲜度、硬门槛、薪资年化和HR活跃信号。",
            "复习浏览器页身份预检、幂等、限频、租约、人工验证和停止开关。",
            "准备至少两个由测试发现的业务语义问题及修复过程，并能现场演示只读流程。"
        ),
        deep_dive_questions=(
            "为什么让Codex做调度，却不把用户登录当成API Key或直接开放任意工具？",
            "LLM推理与确定性规则冲突时，哪些判断必须由服务端重新计算？",
            "如何保证重复任务、重复刷新或浏览器重试不会重复投递和发送？",
            "岗位、证据或JD变化后，怎样让旧分析、旧简历和旧批准自动失效？",
            "为什么913项测试仍不能证明BOSS长期全天外部执行已经稳定？",
        ),
        answer_outline=(
            "从候选人的端到端问题和安全边界切入。",
            "说明领域拆分、状态模型和Codex/MCP控制面。",
            "只陈述本人已经核对的需求、决策、调试和验收职责。",
            "用测试、评测、日志和幂等机制说明可验证结果。",
            "结合目标企业场景解释哪些模块可迁移。",
            "明确真实外部执行尚未充分实站验证。"
        ),
        boundaries=(
            "代码与测试能证明工程存在，不能自动证明本人独立编码全部模块。",
            "真实BOSS最终投递与长期全天稳定性仍缺充分实站证据。",
            "任何外部发送能力都必须继续遵守平台、登录、验证码和人工门。"
        ),
    ),
    "candidate_evidence_project_customer_sales_lab": EvidencePositioningTemplate(
        maturity_code="simulation_a_production_channel_b",
        maturity_label="仿真与平台工程A；生产渠道待验证",
        category_weights={
            "conversation_agent": 50,
            "agent_platform": 38,
            "industrial_agent": 35,
            "research_solution": 32,
            "frontend_product": 22,
        },
        angles={
            "conversation_agent": (
                "主讲AI客户与AI客服双智能体对演、事实约束、SOP状态、跨轮记忆、"
                "反重复、矛盾检查、人工审核和回复质量评测。"
            ),
            "agent_platform": (
                "主讲模型适配器、领域规则外壳、任务状态、审计和多工作区隔离，"
                "说明生成式能力怎样被确定性流程约束。"
            ),
            "industrial_agent": (
                "突出通过商家配置和行业包把通用对话Agent迁移到具体业务，"
                "先编译企业事实、商品和SOP，再允许模型生成。"
            ),
            "research_solution": (
                "突出20轮压力测试、影子策略比较、事实审计和行为代理指标，"
                "说明如何定义质量而不是凭主观觉得回复不错。"
            ),
        },
        relearn_checklist=(
            "能画出消息进入、事实检索、回复规划、SOP状态、模型生成、事实审计和人工门。",
            "复习AI客户与AI客服对演为何不能直接等同真实成交率。",
            "解释企业事实、商品配置、跨轮记忆和用户输入之间的优先级。",
            "准备复读、漏答、错误报价、矛盾回复和人工接管的失败案例。",
            "复习行为代理分97、销售旅程分98、20/20回合和真实外发0的准确含义。",
            "明确哪些模块属于通用核心，哪些属于韩国粉丝业务行业包。"
        ),
        deep_dive_questions=(
            "双智能体自测怎样避免两个模型互相迎合，导致分数虚高？",
            "RAG检索到的企业事实与用户最新输入冲突时怎样处理？",
            "如何防止跨客户记忆串线、重复回复和错误价格承诺？",
            "行为代理分与真实成交率有什么本质差异，还缺哪类线上验证？",
            "把系统迁移到餐饮、零售或制造售后时，哪些层应该配置化？",
        ),
        answer_outline=(
            "从企业对话中事实、状态和一致性难题切入。",
            "说明双智能体、规则外壳、记忆和人工审核架构。",
            "只说明已确认的本人需求定义、质量标准和迭代职责。",
            "用多轮压力测试、行为代理和E2E结果说明验证。",
            "结合目标行业讲配置化迁移路径。",
            "明确仿真指标不是生产成交率，真实外发仍为0。"
        ),
        boundaries=(
            "在线模型对演和浏览器验收不等于真实客户生产流量。",
            "不能写成达到真实销冠水平或提升真实成交率。",
            "本人对架构、规则与代码的具体贡献仍需逐项核对。"
        ),
    ),
    "candidate_evidence_project_intelligence_field": EvidencePositioningTemplate(
        maturity_code="frontend_a_backend_catalog_only",
        maturity_label="前端工程A；Agent后台仅为产品目录",
        category_weights={
            "frontend_product": 50,
            "agent_platform": 28,
            "research_solution": 24,
            "industrial_agent": 12,
        },
        angles={
            "frontend_product": (
                "主讲把Agent的input—plan—tools—verify—deliver、守卫条件、"
                "人工审核和版本状态做成语义化、可访问且可降级的交互界面。"
            ),
            "agent_platform": (
                "作为Agent平台岗的辅助证据，强调可审计状态表达和人机协作界面；"
                "明确页面中的七个Agent是产品护照，不代表七套后台均已接通。"
            ),
            "research_solution": (
                "突出复杂系统信息架构、性能预算、多端QA和诚实标注演示/实时状态。"
            ),
        },
        relearn_checklist=(
            "复习React 19、Next/vinext、TypeScript、Three.js/R3F和SSR页面结构。",
            "解释Agent状态语义如何落到可访问HTML，而不是只存在于动画画面。",
            "准备降低动态效果、多端布局、性能和视觉质量门的QA证据。",
            "区分真实可执行模块、研究预览、产品目录和未公开安装包。",
            "能说明为何界面明确标注ILLUSTRATIVE / NOT A LIVE RUN。"
        ),
        deep_dive_questions=(
            "如何让复杂动画页面同时保留SSR语义、可访问性和搜索可读性？",
            "Three.js场景对首屏、显存和低性能设备有什么影响，怎样降级？",
            "Agent运行状态怎样可视化才不会误导用户以为已经真实执行？",
            "怎样验证多端布局、降低动态效果和关键交互路径？",
        ),
        answer_outline=(
            "先说明复杂Agent系统为什么需要可解释的运行界面。",
            "说明语义页面、三维视觉和状态组件的设计。",
            "只陈述已确认的本人产品与验收贡献。",
            "用SSR测试、多端QA和性能治理说明结果。",
            "结合目标岗位说明它如何作为后台Agent的操作与审计界面。",
            "明确七个Agent卡片不等于七套后台已经运行。"
        ),
        boundaries=(
            "只能主张前端、交互、性能与系统表达范围。",
            "产品卡、护照和研究版页面不能证明对应Agent后台已经实现。",
            "子项目目前未全部纳入稳定Git历史，个人贡献仍需核对。"
        ),
    ),
}

# Job words below are evidence-specific, not general role classifiers. They let a
# paper about distribution-room faults outrank a generic research paper for an
# energy job, while still letting the same paper use a multimodal angle when the
# JD is explicitly about signals, sensors or time series.
EVIDENCE_JOB_FOCUS_MATCH_WEIGHTS: dict[
    str,
    dict[str, dict[str, int]],
] = {
    "candidate_evidence_publication_hvdc_random_forest": {
        "industrial_agent": {
            "配电": 30,
            "电力": 24,
            "能源": 22,
            "故障": 16,
            "运维": 14,
            "设备": 10,
        },
        "multimodal_cv": {
            "时序": 10,
            "振动": 10,
            "传感": 8,
            "多通道": 8,
        },
    },
    "candidate_evidence_publication_omnidirectional_stereo": {
        "multimodal_cv": {
            "立体匹配": 30,
            "深度估计": 26,
            "鱼眼": 26,
            "全向": 22,
            "视觉": 14,
            "视频": 10,
            "多模态": 10,
            "相机": 9,
        },
        "industrial_agent": {
            "巡检": 12,
            "机器人": 10,
        },
    },
    "candidate_evidence_publication_medical_registration_survey": {
        "research_solution": {
            "医学": 30,
            "医疗": 26,
            "图像配准": 30,
            "技术选型": 8,
        },
        "multimodal_cv": {
            "影像": 18,
            "多模态": 7,
            "图像": 6,
        },
    },
    "candidate_evidence_project_ai_career_agent": {
        "agent_platform": {
            "agent": 16,
            "智能体": 16,
            "langgraph": 14,
            "rag": 12,
            "mcp": 14,
            "多agent": 12,
            "多智能体": 12,
            "工作流": 10,
            "浏览器": 8,
            "自动化": 8,
            "熔断": 7,
            "人工兜底": 7,
        },
        "research_solution": {
            "岗位": 8,
            "招聘": 12,
            "企业研究": 8,
        },
    },
    "candidate_evidence_project_customer_sales_lab": {
        "conversation_agent": {
            "客服": 24,
            "销售": 22,
            "对话": 16,
            "客户": 12,
            "sop": 12,
            "回复": 10,
            "知识库": 8,
        },
        "agent_platform": {
            "多智能体": 12,
            "rag": 10,
            "人工审核": 8,
        },
    },
    "candidate_evidence_project_intelligence_field": {
        "frontend_product": {
            "前端": 24,
            "react": 16,
            "typescript": 16,
            "three.js": 16,
            "可视化": 14,
            "交互": 10,
            "ui": 10,
        },
        "agent_platform": {
            "agent": 8,
            "智能体": 8,
            "可审计": 8,
        },
    },
}


def _normalized_text(values: Iterable[object]) -> str:
    return " ".join(str(value).strip().casefold() for value in values if str(value).strip())


def _unique_strings(values: Iterable[object], *, limit: int = 50) -> list[str]:
    result: list[str] = []
    for raw in values:
        value = str(raw).strip()
        if value and value not in result:
            result.append(value)
        if len(result) >= limit:
            break
    return result


class InterviewEvidencePositioningService:
    """Build a job-specific rehearsal view without promoting draft facts.

    This projection intentionally sits between the candidate evidence center and
    InterviewLab. It may show draft records for review and learning, but only a
    user-confirmed claim with the ``interview`` scope is labelled usable.
    """

    def __init__(self, repository: CareerRepository) -> None:
        self.repository = repository
        self.evidence_service = CandidateEvidenceService(repository)

    def build_portfolio(self, *, limit: int = 50) -> list[dict[str, Any]]:
        opportunities = [
            item
            for item in self.repository.list_opportunities()
            if item.status is not ApplicationStatus.ARCHIVED
            and item.data_quality_state == "qualified"
        ]
        return [
            self.build(item.opportunity_id)
            for item in opportunities[: max(1, min(int(limit), 100))]
        ]

    def build(self, opportunity_id: str) -> dict[str, Any]:
        normalized_id = opportunity_id.strip()
        opportunity = self.repository.get_opportunity(normalized_id)
        if opportunity is None:
            raise ValueError("岗位不存在，无法生成证据定位包")
        requirements = self.repository.list_job_requirements(normalized_id)
        evidence_bundles = [
            item
            for item in self.evidence_service.list()
            if str(item.get("record", {}).get("status", ""))
            != CandidateEvidenceStatus.REJECTED.value
        ]
        job_text = _normalized_text(
            (
                opportunity.job_title,
                opportunity.jd_text,
                opportunity.role_responsibilities,
                *(item.canonical_name for item in requirements),
                *(item.requirement_text for item in requirements),
            )
        )
        focus_scores = self._focus_scores(job_text)
        focus_areas = [
            {
                "code": code,
                "label": ROLE_FOCUS_LABELS[code],
                "score": score,
            }
            for code, score in focus_scores
            if score > 0
        ][:4]
        if not focus_areas:
            focus_areas = [
                {
                    "code": "research_solution",
                    "label": ROLE_FOCUS_LABELS["research_solution"],
                    "score": 0,
                }
            ]

        items = [
            self._position_evidence(
                bundle,
                job_text=job_text,
                focus_areas=focus_areas,
                requirements=requirements,
            )
            for bundle in evidence_bundles
        ]
        items.sort(
            key=lambda item: (
                -int(item["_rankingScore"]),
                {"interview_ready": 0, "review_required": 1, "scope_not_authorized": 2}.get(
                    str(item["readinessState"]),
                    3,
                ),
                str(item["title"]),
            )
        )
        selected_items = [
            {
                key: value
                for key, value in item.items()
                if key != "_rankingScore"
            }
            for item in items[:8]
        ]
        ready_count = sum(
            item["readinessState"] == "interview_ready"
            for item in selected_items
        )
        review_count = sum(
            item["readinessState"] == "review_required"
            for item in selected_items
        )
        unauthorized_count = sum(
            item["readinessState"] == "scope_not_authorized"
            for item in selected_items
        )
        semantic_payload = {
            "opportunityId": opportunity.opportunity_id,
            "jobTitle": opportunity.job_title,
            "companyName": opportunity.company_name,
            "requirements": [
                (
                    item.requirement_id,
                    item.category,
                    item.canonical_name,
                    item.requirement_text,
                )
                for item in requirements
            ],
            "evidence": [
                (
                    item["evidenceId"],
                    item["recordVersion"],
                    item["candidateEvidenceStatus"],
                    item["relevanceScore"],
                    item["readinessState"],
                )
                for item in selected_items
            ],
        }
        fingerprint = sha256(
            json.dumps(
                semantic_payload,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
        ).hexdigest()
        return {
            "schemaVersion": "1.0",
            "packId": f"interview_evidence_pack_{fingerprint[:24]}",
            "fingerprint": fingerprint,
            "opportunityId": opportunity.opportunity_id,
            "companyName": opportunity.company_name,
            "jobTitle": opportunity.job_title,
            "focusAreas": focus_areas,
            "requirementSummary": _unique_strings(
                (
                    item.canonical_name or item.requirement_text
                    for item in requirements
                ),
                limit=12,
            ),
            "readiness": {
                "interviewReady": ready_count,
                "reviewRequired": review_count,
                "scopeNotAuthorized": unauthorized_count,
                "totalPositioned": len(selected_items),
                "summary": (
                    f"{ready_count}项可用于面试，{review_count}项待本人核对，"
                    f"{unauthorized_count}项尚未授权面试用途"
                ),
            },
            "evidenceItems": selected_items,
            "truthPolicy": (
                "岗位化叙事只是派生准备材料。只有本人已确认且允许interview用途的"
                "原子声明可以在真实面试回答中作为个人事实；待核对内容只能用于复习。"
            ),
            "nextActions": self._next_actions(selected_items),
            "liveExternalWritesEnabled": False,
        }

    @staticmethod
    def _focus_scores(job_text: str) -> list[tuple[str, int]]:
        scores = []
        for code, terms in ROLE_FOCUS_TERMS.items():
            matched = sum(1 for term in terms if term.casefold() in job_text)
            scores.append((code, min(100, matched * 14)))
        return sorted(scores, key=lambda item: (-item[1], item[0]))

    def _position_evidence(
        self,
        bundle: dict[str, Any],
        *,
        job_text: str,
        focus_areas: list[dict[str, Any]],
        requirements: list[Any],
    ) -> dict[str, Any]:
        record = bundle.get("record", {})
        claims = [
            item for item in bundle.get("claims", []) if isinstance(item, dict)
        ]
        evidence_id = str(record.get("evidence_id", "")).strip()
        template = POSITIONING_TEMPLATES.get(evidence_id)
        evidence_focus_match_weights = EVIDENCE_JOB_FOCUS_MATCH_WEIGHTS.get(
            evidence_id,
            {},
        )
        confirmed_interview_claims = [
            item
            for item in claims
            if str(item.get("status", ""))
            == CandidateEvidenceStatus.USER_CONFIRMED.value
            and "interview" in item.get("use_scopes", [])
        ]
        interview_scoped_claims = [
            item for item in claims if "interview" in item.get("use_scopes", [])
        ]
        record_status = str(record.get("status", "")).strip()
        if confirmed_interview_claims:
            readiness_state = "interview_ready"
            readiness_label = "已确认，可用于面试"
        elif record_status == CandidateEvidenceStatus.USER_CONFIRMED.value:
            readiness_state = "scope_not_authorized"
            readiness_label = "已确认，但未授权面试用途"
        else:
            readiness_state = "review_required"
            readiness_label = "待本人核对，只能用于复习"

        specific_focus_scores: dict[str, int] = {}
        specific_matched_terms: list[str] = []
        specific_term_weights: dict[str, int] = {}
        for focus_code, term_weights in evidence_focus_match_weights.items():
            matched_score = 0
            for term, weight in term_weights.items():
                if term.casefold() not in job_text:
                    continue
                matched_score += int(weight)
                if term not in specific_matched_terms:
                    specific_matched_terms.append(term)
                normalized_term = term.casefold()
                specific_term_weights[normalized_term] = max(
                    specific_term_weights.get(normalized_term, 0),
                    int(weight),
                )
            if matched_score:
                specific_focus_scores[focus_code] = matched_score

        evidence_terms = _unique_strings(
            (
                *record.get("technical_stack", []),
                *(skill for claim in claims for skill in claim.get("skills", [])),
                *(tag for claim in claims for tag in claim.get("tags", [])),
            ),
            limit=150,
        )
        generic_overlap_terms = [
            term
            for term in evidence_terms
            if term.casefold() in job_text
            and term.casefold() not in specific_term_weights
        ][:12]
        overlap_terms = _unique_strings(
            (*specific_matched_terms, *generic_overlap_terms),
            limit=12,
        )
        category_weights = template.category_weights if template else {}
        weighted_focuses = [
            (
                str(item["code"]),
                int(category_weights.get(str(item["code"]), 0)),
                int(item["score"]),
            )
            for item in focus_areas
        ]
        weighted_focuses.sort(key=lambda item: (-(item[1] * max(1, item[2])), item[0]))
        default_primary_focus = (
            weighted_focuses[0][0]
            if weighted_focuses and weighted_focuses[0][1] > 0
            else str(focus_areas[0]["code"])
        )
        direct_primary_focus = (
            max(
                specific_focus_scores.items(),
                key=lambda item: (item[1], item[0]),
            )[0]
            if specific_focus_scores
            else ""
        )
        primary_focus = direct_primary_focus or default_primary_focus
        primary_weight = int(category_weights.get(primary_focus, 0))
        secondary_weight = max(
            (
                weight
                for code, weight, _score in weighted_focuses
                if code != primary_focus
            ),
            default=0,
        )
        specific_match_raw = sum(specific_term_weights.values())
        specific_match_bonus = (
            round(35 * specific_match_raw / (specific_match_raw + 20))
            if specific_match_raw
            else 0
        )
        ranking_score = (
            15
            + primary_weight
            + round(secondary_weight * 0.35)
            + min(18, len(generic_overlap_terms) * 6)
            + specific_match_bonus
        )
        if template is None:
            ranking_score = 20 + min(42, len(generic_overlap_terms) * 7)
        relevance_score = min(100, ranking_score)
        recommended_use = (
            "main"
            if relevance_score >= 70
            else "support"
            if relevance_score >= 50
            else "optional"
        )
        matched_requirement_refs = []
        normalized_overlap = [item.casefold() for item in overlap_terms]
        for requirement in requirements:
            requirement_text = _normalized_text(
                (requirement.canonical_name, requirement.requirement_text)
            )
            if any(term in requirement_text for term in normalized_overlap):
                matched_requirement_refs.append(requirement.requirement_id)
        if not matched_requirement_refs and requirements and template is not None:
            matched_requirement_refs = [
                item.requirement_id for item in requirements[:3]
            ]

        role_angle = (
            (
                template.angles.get(primary_focus)
                or next(iter(template.angles.values()))
            )
            if template
            else self._generic_angle(record, primary_focus)
        )
        pending_contributions = _unique_strings(
            (
                *(
                    record.get("responsibilities", [])
                    if record_status == CandidateEvidenceStatus.DRAFT.value
                    else []
                ),
                *(
                    item.get("statement", "")
                    for item in claims
                    if item.get("claim_type") == "responsibility"
                    and str(item.get("status", ""))
                    == CandidateEvidenceStatus.DRAFT.value
                ),
            ),
            limit=8,
        )
        supported_claims = [
            {
                "claimId": str(item.get("claim_id", "")).strip(),
                "statement": str(item.get("statement", "")).strip(),
            }
            for item in confirmed_interview_claims
        ]
        source_grounded_points = _unique_strings(
            (
                *record.get("objective", "").splitlines(),
                *record.get("actions", []),
                *record.get("verifiable_results", []),
            ),
            limit=8,
        )
        return {
            "evidenceId": evidence_id,
            "title": str(record.get("title", "")).strip(),
            "evidenceType": str(record.get("evidence_type", "")).strip(),
            "recordVersion": int(record.get("version", 1) or 1),
            "candidateEvidenceStatus": record_status,
            "readinessState": readiness_state,
            "readinessLabel": readiness_label,
            "maturityCode": (
                template.maturity_code
                if template
                else (
                    "user_confirmed"
                    if record_status == CandidateEvidenceStatus.USER_CONFIRMED.value
                    else "candidate_review_required"
                )
            ),
            "maturityLabel": (
                template.maturity_label
                if template
                else (
                    "本人已确认"
                    if record_status == CandidateEvidenceStatus.USER_CONFIRMED.value
                    else "待本人核对"
                )
            ),
            "_rankingScore": ranking_score,
            "relevanceScore": relevance_score,
            "recommendedUse": recommended_use,
            "primaryFocus": primary_focus,
            "primaryFocusLabel": ROLE_FOCUS_LABELS.get(primary_focus, primary_focus),
            "roleAngle": role_angle,
            "matchedTerms": overlap_terms,
            "requirementRefs": matched_requirement_refs,
            "sourceGroundedPoints": source_grounded_points,
            "supportedInterviewClaims": supported_claims,
            "pendingContributions": pending_contributions,
            "relearnChecklist": (
                list(template.relearn_checklist)
                if template
                else self._generic_relearn_checklist(record)
            ),
            "deepDiveQuestions": (
                list(template.deep_dive_questions)
                if template
                else self._generic_questions(record)
            ),
            "answerOutline": (
                list(template.answer_outline)
                if template
                else self._generic_answer_outline(record)
            ),
            "boundaries": (
                list(template.boundaries)
                if template
                else [
                    "只使用本人已确认且允许interview用途的原子声明。",
                    "项目整体存在不等于本人独立完成全部模块。",
                ]
            ),
            "interviewScopedDraftClaimCount": sum(
                str(item.get("status", ""))
                == CandidateEvidenceStatus.DRAFT.value
                for item in interview_scoped_claims
            ),
            "confirmedInterviewClaimCount": len(confirmed_interview_claims),
        }

    @staticmethod
    def _generic_angle(record: dict[str, Any], primary_focus: str) -> str:
        objective = str(record.get("objective", "")).strip()
        focus = ROLE_FOCUS_LABELS.get(primary_focus, "目标岗位")
        return (
            f"围绕{focus}选择与JD最相关的技术、难点和可验证结果。"
            + (f" 项目背景：{objective}" if objective else "")
        )

    @staticmethod
    def _generic_relearn_checklist(record: dict[str, Any]) -> list[str]:
        values = _unique_strings(
            (
                *record.get("technical_stack", []),
                *record.get("challenges", []),
                *record.get("actions", []),
                *record.get("verifiable_results", []),
            ),
            limit=6,
        )
        return values or ["重新核对目标、本人分工、技术选择、结果和局限。"]

    @staticmethod
    def _generic_questions(record: dict[str, Any]) -> list[str]:
        title = str(record.get("title", "这个项目")).strip()
        return [
            f"{title}解决的核心业务问题是什么？",
            "你本人负责了哪些决策和实现，哪些属于团队或Codex协作成果？",
            "为什么选择当前技术方案，替代方案和权衡是什么？",
            "怎样验证结果，失败路径和局限是什么？",
        ]

    @staticmethod
    def _generic_answer_outline(record: dict[str, Any]) -> list[str]:
        return [
            "问题与目标。",
            "技术方案与关键取舍。",
            "已确认的本人贡献。",
            "可验证结果与测试。",
            "与目标岗位的迁移关系。",
            "局限和下一步。"
        ]

    @staticmethod
    def _next_actions(items: list[dict[str, Any]]) -> list[str]:
        actions: list[str] = []
        if any(item["readinessState"] == "review_required" for item in items):
            actions.append("去“资料与能力证据”逐条核对作者顺序、本人分工和用途。")
        if any(item["relearnChecklist"] for item in items):
            actions.append("按主证据优先完成复习清单，再进行深挖追问压力测试。")
        if any(item["readinessState"] == "scope_not_authorized" for item in items):
            actions.append("如确需用于面试，由本人明确开启对应声明的interview用途。")
        if not any(item["readinessState"] == "interview_ready" for item in items):
            actions.append("当前没有可直接作为个人事实的面试证据；准备包只能用于学习。")
        return actions
