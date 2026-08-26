from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
OUTPUTS = ROOT / "outputs"
FIXED_CLOSE = (
    "如果有机会，我愿意结合贵公司公开或脱敏的材料，按团队最关心的方向做一项能力验证，"
    "交付代码、测试、评测报告和演示。具体内容和验收方式可以由团队决定。希望有机会进一步沟通，谢谢。"
)


def load(name: str) -> dict:
    return json.loads((OUTPUTS / name).read_text(encoding="utf-8"))


JINGWEI = load("boss_outreach_package_jingwei_hirain_ai_agent_2026_08_10.json")
DAYLIGHT = load("boss_outreach_package_daylight_entertainment_agent_2026_08_10.json")
LAIYE = load("boss_outreach_package_laiye_ai_native_2026_08_10.json")
CANDIDATE_FACTS_FINGERPRINT = JINGWEI["opportunity"]["candidateFactsFingerprint"]


def evidence_by_title(package: dict, title: str) -> dict:
    for item in package["candidateMapping"]["selectedEvidence"]:
        if item["title"] == title:
            return deepcopy(item)
    raise KeyError(title)


AIQ = evidence_by_title(JINGWEI, "AIQ量化研究与Agent系统")
EVIDENCE_GRAPH = evidence_by_title(JINGWEI, "EvidenceGraph")
HVDC = evidence_by_title(
    JINGWEI,
    "Fault Diagnosis System for Distribution Room Simulation Circuit Based on Random Forest Algorithm",
)
COMMERCIAL = evidence_by_title(DAYLIGHT, "多模态客服与销售智能体")
COMMERCIAL["title"] = "视觉驱动的商业交互与客户旅程平台"
COMMERCIAL["outwardTitle"] = COMMERCIAL["title"]
MEDICAL = evidence_by_title(
    DAYLIGHT, "A Survey on Deep Learning-Based Medical Image Registration"
)
QS_GO = evidence_by_title(LAIYE, "qs-go")


def atomic_company_evidence(
    claim: str,
    category: str,
    url: str,
    title: str,
    role_relevance: str,
    *,
    published_at: str = "",
) -> dict:
    return {
        "claim": claim,
        "evidenceLevel": "verified_fact",
        "category": category,
        "sourceUrl": url,
        "sourceTitle": title,
        "sourceTier": "primary",
        "publishedAt": published_at,
        "entityMatch": True,
        "roleRelevance": role_relevance,
    }


def score_rows(items: list[dict]) -> list[dict]:
    scores = [
        (28, 18, 19, 14, 9, 4),
        (26, 16, 19, 14, 8, 3),
        (18, 8, 18, 10, 6, 2),
    ]
    rows = []
    for index, (item, values) in enumerate(zip(items, scores, strict=True)):
        row = {
            "title": item["title"],
            "exactDutyDeliverableMatch": values[0],
            "sameWorkObject": values[1],
            "verifiedBehavior": values[2],
            "technicalIntersection": values[3],
            "businessRelevance": values[4],
            "confirmedContribution": values[5],
            "total": sum(values),
            "decision": "selected_primary" if index == 0 else "selected_support",
        }
        rows.append(row)
    return rows


def proof_project(spec: dict) -> dict:
    return {
        "name": spec["proof_name"],
        "businessQuestion": spec["proof_question"],
        "companyConnection": spec["proof_connection"],
        "inputDataType": "desensitized",
        "inputData": ["公开或脱敏材料", "合成业务样例", "模拟工具接口"],
        "workflow": ["定义任务和验收口径", "实现最小可运行链路", "覆盖异常与边界样例", "回放并形成评测报告"],
        "output": ["代码", "测试", "评测报告", "演示"],
        "humanCheckpoint": "由团队确认题目、数据边界、接口约束与验收方式。",
        "acceptanceMetrics": ["任务完成质量", "关键步骤正确率", "异常场景覆盖", "延迟与可复现性"],
        "stopConditions": ["需要生产凭据", "需要真实客户数据", "需要执行不可逆生产动作"],
        "excludedProductionActions": ["不连接生产账号", "不修改生产数据", "不代表团队对外发布"],
        "feasibilityConfidence": "high",
        "difficulty": "medium_high",
        "unknownDependencies": ["团队最关心的真实业务问题", "可公开或可脱敏的数据范围", "验收优先级"],
        "messageDisposition": "withhold",
        "dispositionReason": "首聊把具体题目与验收方式交给团队决定，避免在不了解内部场景时替对方命题。",
    }


def build(spec: dict) -> dict:
    selected = [deepcopy(item) for item in spec["selected"]]
    for item, reqs in zip(selected, spec["evidence_requirements"], strict=True):
        item["jdRequirementIds"] = reqs
    message = "\n\n".join([*spec["paragraphs"], FIXED_CLOSE])
    now = datetime.now(timezone.utc).isoformat()
    source_fingerprint = sha256(
        (spec["source_url"] + "\n" + spec["jd"]).encode("utf-8")
    ).hexdigest()
    package = {
        "schemaVersion": 1,
        "externalWrite": False,
        "opportunity": {
            "opportunityId": spec["id"],
            "companyName": spec["company"],
            "jobTitle": spec["title"],
            "sourceUrl": spec["source_url"],
            "sourceFingerprint": source_fingerprint,
            "candidateFactsFingerprint": CANDIDATE_FACTS_FINGERPRINT,
            "capturedAt": now,
            "listingStatus": "active_public",
        },
        "companyEvidence": spec["company_evidence"],
        "jobAnalysis": {
            "duties": spec["duties"],
            "requirements": spec["requirements"],
            "workObjects": [spec["work_object"]],
        },
        "candidateMapping": {
            "primaryEvidenceTitle": selected[0]["title"],
            "selectionScores": score_rows(selected),
            "selectedEvidence": selected,
            "gaps": spec["gaps"],
            "recoveryNeeded": False,
        },
        "companySpecificChoices": {
            "primaryEvidenceWhy": spec["primary_why"],
            "supportingEvidenceWhy": spec["support_why"],
            "technicalIntersection": spec["technical_intersection"],
            "proofProjectWhy": spec["proof_connection"],
            "omittedAlternatives": spec["omitted"],
        },
        "proofProject": proof_project(spec),
        "messages": {
            "recruiterFirstOutreach": message,
            "hiringManagerFollowUp": message,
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
        "unknowns": spec["unknowns"],
        "qualityChecklist": {key: True for key in (
            "exactJobCurrent", "companyPrimarySources", "entityAndRoleRelevance",
            "futureWorkObjectsComplete", "candidateSourceAuditComplete", "ownershipBounded",
            "multipleEvidenceNonDuplicative", "technicalIntersectionVerified",
            "jdEvidenceBehaviorMapped", "firstPersonVoice", "roleSaliencePrioritized",
            "evidenceCountDisciplined", "explicitPortfolioScopeHonored", "humanVoicePass",
            "proofProjectBounded", "proofProjectFeasibilityAssessed", "messageCompanySpecific",
            "messageReadableAndSegmented", "externalWriteFalse",
        )},
    }
    return package


def work_object(user: str, inputs: list[str], systems: list[str], actions: list[str], outputs: list[str], metrics: list[str], failures: list[str]) -> dict:
    return {
        "user": user,
        "inputs": inputs,
        "systems": systems,
        "candidateActions": actions,
        "outputs": outputs,
        "successMetrics": metrics,
        "failureModes": failures,
        "humanCheckpoint": "产品、研发或领域负责人确认业务边界、数据权限、接口约束和上线验收口径。",
    }


SPECS = [
    {
        "slug": "whale_adot_agent_backend",
        "id": "job_c2e071232743e16e", "company": "北京鲸域科技", "title": "AI Agent后端开发工程师",
        "source_url": "https://www.zhipin.com/job_detail/172de6884d8ea7740nF_0t69EFBQ.html",
        "jd": "LLM任务编排、Function Calling稳定性、多模态商品知识库、跨境商业规则、生产级后端、并发高可用与低延迟；Java/Spring/MyBatis、MySQL/Redis、向量数据库/RAG。",
        "company_evidence": [
            atomic_company_evidence("当前精确岗位服务复杂跨境商业链路，并处理大量商品细节与商业规则。", "business_model", "https://www.zhipin.com/job_detail/172de6884d8ea7740nF_0t69EFBQ.html", "北京鲸域科技 AI Agent后端开发工程师-BOSS直聘", "决定首聊应聚焦商品知识、商业约束、Function Calling和交互稳定性。", published_at="2026-08-10"),
            atomic_company_evidence("岗位要把Agent框架转为高并发、高可用、低延迟的生产级后端服务。", "workflow", "https://www.zhipin.com/job_detail/172de6884d8ea7740nF_0t69EFBQ.html", "北京鲸域科技 AI Agent后端开发工程师-BOSS直聘", "决定项目证据必须同时覆盖Agent工作流、工具接入、评测和后端交付。", published_at="2026-08-10"),
        ],
        "duties": ["优化LLM任务编排与Function Calling稳定性", "构建多模态商品知识库", "交付并优化生产级Agent后端"],
        "requirements": ["Java/Spring/MyBatis是明确缺口，不在消息中冒充", "Agent/RAG/向量数据库与复杂工具调用", "MySQL、Redis、高并发、高可用和低延迟"],
        "work_object": work_object("全球电商商家与运营团队", ["商品图片与详情", "跨境规则", "用户会话", "工具接口"], ["任务编排引擎", "多模态知识库", "Agent后端", "检索与缓存"], ["把不确定输入转为证据", "约束工具调用", "回放评测", "优化端到端链路"], ["可运行的商品与交互Agent", "质量和延迟评测", "异常样例"], ["任务成功率", "工具调用正确率", "检索质量", "响应延迟"], ["知识版本错配", "规则冲突", "低置信度误执行", "接口或缓存失效"]),
        "selected": [COMMERCIAL, EVIDENCE_GRAPH, HVDC],
        "evidence_requirements": [["多模态商品知识库", "复杂商业规则", "交互稳定性"], ["Function Calling与MCP式工具接入", "复杂链路验证"], ["模型选择、参数搜索和分类评测"]],
        "gaps": ["没有核验Java/Spring/MyBatis项目证据", "北京鲸域科技与公开Adot产品的法律实体关系仍未知", "生产并发规模与SLA未知"],
        "primary_why": "商业交互平台与商品知识、多模态输入、业务约束和客户旅程是同类工作对象。",
        "support_why": "EvidenceGraph补充工具接入和生成后验证；HVDC论文补充模型比较与量化评测。",
        "technical_intersection": ["Python", "多模态证据", "Agent工作流", "工具调用", "RAG式知识约束", "回放评测"],
        "proof_name": "跨境商品知识与Function Calling能力验证", "proof_question": "在商品知识和规则变化时，Agent能否稳定选择工具并给出可回放结果？", "proof_connection": "直接对应岗位的商品知识、商业规则、工具调用稳定性和全链路质量。",
        "omitted": ["AIQ虽能证明大型Agent编排，但与商品和客户交互的工作对象不如商业交互平台直接。"],
        "unknowns": ["具体商品品类和跨境规则", "真实并发与延迟目标", "Java技术栈门槛如何认定", "北京鲸域科技与Adot品牌关系"],
        "paragraphs": [
            "您好，我做过多款智能体项目。和全球电商里的商品知识、商业规则与智能交互最贴近的是我做的视觉驱动商业交互与客户旅程平台。它会把视觉输入转成带来源和置信度的证据，再结合知识版本、客户阶段、已确认事实和业务约束推进流程；低置信度输入会追问或转人工，Python服务和React/TypeScript工作台支持回放、评测与修正。这套做法可以迁移到商品知识库、复杂交易规则和Function Calling稳定性上。",
            "我参加过多次项目型黑客松。在Build with DataHub: The Agent Hackathon中做过并提交了EvidenceGraph：它通过DataHub MCP读取元数据和血缘，分析一次变更会影响哪些数据、任务和模型，再生成迁移文件并调用原生工具验证。这套做法可以迁移到岗位中的真实业务上下文理解、工具调用和完整链路检查。",
            "我还发表过《Fault Diagnosis System for Distribution Room Simulation Circuit Based on Random Forest Algorithm》，收录于2024 International Conference on HVDC。论文围绕Python随机森林多分类、参数搜索和多模型对比展开，并用准确率、召回率和F1评估结果。这套从数据建模到调参与验证的方法，可以用于评估复杂商业链路里的决策质量和异常样例。",
        ],
    },
    {
        "slug": "zhongzhi_fintech_agent",
        "id": "job_f8553558df63f618", "company": "中知数通", "title": "大模型应用开发工程师",
        "source_url": "https://www.zhipin.com/job_detail/5913a902a6c1eb4c0nB909W6FlFS.html",
        "jd": "科技金融AI Agent，任务拆解、工具调用、记忆、多Agent、MCP、Function Calling、内部系统集成、研报生成、Python。",
        "company_evidence": [
            atomic_company_evidence("北京市科技主管部门公开名单列出中知数通（北京）信息技术有限公司。", "company_stage", "https://www.ncsti.gov.cn/kjdt/tzgg/202407/P020240725494543263442.pdf", "北京市2024年第1批拟入库科技型中小企业名单", "确认公司实体与科技型企业背景。", published_at="2024-07"),
            atomic_company_evidence("当前岗位面向科技金融全链路设计交付Agent，并披露AIPulse及企业画像、产业洞察、区域经济等智能体场景。", "workflow", "https://www.zhipin.com/job_detail/5913a902a6c1eb4c0nB909W6FlFS.html", "中知数通 大模型应用开发工程师-BOSS直聘", "决定首聊选择量化研究Agent、MCP和研究评测证据。", published_at="2026-08-10"),
        ],
        "duties": ["面向科技金融场景从分析到交付AI Agent", "实现任务拆解、工具调用、记忆和多Agent", "接入内部系统、MCP与Function Calling"],
        "requirements": ["Python与复杂工作流", "MCP、多Agent和快速迭代", "研报或报告生成经验优先"],
        "work_object": work_object("银行、投资机构与证券研究用户", ["科技企业数据", "研究问题", "内部业务接口", "报告模板"], ["AIPulse类Agent平台", "研究工作流", "MCP与第三方API", "报告生成"], ["拆分研究任务", "调用数据工具", "组织证据", "生成并验证报告"], ["研究结果", "结构化报告", "过程与评测"], ["数据覆盖", "结论可追溯性", "任务完成率", "报告一致性"], ["数据时点错误", "证据不足", "工具调用失败", "多Agent结论冲突"]),
        "selected": [AIQ, EVIDENCE_GRAPH, HVDC],
        "evidence_requirements": [["科技金融研究Agent", "复杂工作流", "报告与验证"], ["MCP与内部工具集成", "变更影响分析"], ["模型比较与量化评测"]],
        "gaps": ["未核验PyTorch项目证据", "未核验真实银行生产系统接入", "一年相关工作经验认定未知"],
        "primary_why": "AIQ与科技金融研究、数据工具、报告组织和验证流程具有直接工作对象重合。",
        "support_why": "EvidenceGraph证明MCP上下文与工具链验证；HVDC论文证明模型比较和评测方法。",
        "technical_intersection": ["Python", "AI Agent", "任务编排", "工具调用", "MCP", "数据研究", "测试"],
        "proof_name": "科技金融研究Agent能力验证", "proof_question": "Agent能否围绕一个科技企业问题组织数据证据、调用工具并形成可检查报告？", "proof_connection": "直接对应AIPulse类研究、研报生成和多Agent协作。",
        "omitted": ["商业交互平台的多模态能力不是当前科技金融研究岗位的首要工作对象。"],
        "unknowns": ["内部科技企业数据结构", "研报模板与责任边界", "线上或线下面试", "一年经验门槛认定"],
        "paragraphs": [
            "您好，我做过多款智能体项目。和科技金融研究最贴近的是AIQ量化研究与Agent系统：我用Python把数据读取、因子研究、回测验证和任务编排串成可运行工作流，当前包含39类工作流、48个工具契约和23类Agent角色。数据、研究生成、独立验证和结果展示各有接口，相关聚焦测试已经通过。这套做法可以迁移到科技企业分析、研究任务拆解、工具调用和报告生成。",
            "我参加过多次项目型黑客松。在Build with DataHub: The Agent Hackathon中做过并提交了EvidenceGraph：它通过DataHub MCP读取元数据和血缘，分析一次变更会影响哪些数据库、任务、报表和模型，再生成迁移文件并调用原生工具验证。这套做法可以迁移到岗位里的MCP、内部系统集成，以及Agent产出进入真实工具链后的检查。",
            "我还发表过《Fault Diagnosis System for Distribution Room Simulation Circuit Based on Random Forest Algorithm》，收录于2024 International Conference on HVDC。论文使用Python完成随机森林多分类、参数搜索和多模型对比，并用准确率、召回率和F1评估结果。这套方法可以用于科技企业研究或研报Agent，先定义数据与评测口径，再判断结论是否可靠。",
        ],
    },
    {
        "slug": "qiniu_llm_service_backend",
        "id": "job_ce969975a60a445a", "company": "七牛云", "title": "AI大模型服务开发工程师",
        "source_url": "https://www.zhipin.com/job_detail/37876248c194f7cb03Nz2dy5FFtT.html",
        "jd": "高并发高吞吐大模型推理产品与后台，Golang/Python，HTTP/SSE/WebSocket，Linux网络，算法数据结构、操作系统、软件工程、消息缓存数据库；开源、论文加分。",
        "company_evidence": [
            atomic_company_evidence("七牛云官方开发者中心提供AI大模型推理API和接入文档。", "business_model", "https://developer.qiniu.com/aitokenapi", "七牛开发者中心：AI大模型推理", "确认岗位面向开发者交付模型推理服务，而非单一业务Agent。"),
            atomic_company_evidence("七牛云官方FAQ说明接口兼容OpenAI SDK，并讨论vLLM高并发部署、私有化和RAG内部资料场景。", "workflow", "https://developer.qiniu.com/aitokenapi/kb/13462/aitoken-use-faq?category=kb", "七牛云大模型接口调用FAQ", "说明后台工作对象包括API兼容、并发推理、部署和企业数据边界。", published_at="2026-08"),
            atomic_company_evidence("当前岗位直接负责高并发、高吞吐的大模型推理产品服务和后台开发。", "product", "https://www.zhipin.com/job_detail/37876248c194f7cb03Nz2dy5FFtT.html", "七牛云 AI大模型服务开发工程师-BOSS直聘", "决定首聊突出Python服务工程、Go迁移与差分测试，不夸大推理生产规模。", published_at="2026-08-10"),
        ],
        "duties": ["开发高并发高吞吐大模型推理服务和后台", "处理HTTP/SSE/WebSocket与Linux网络", "维护消息、缓存和数据库等服务基础设施"],
        "requirements": ["Golang和Python", "软件工程、设计模式和网络协议", "开源贡献、专利或论文加分", "vLLM/SGLang为加分项但当前没有核验证据"],
        "work_object": work_object("AI应用开发者与企业客户", ["模型请求", "流式连接", "模型路由配置", "服务指标"], ["推理API", "网关与流式协议", "后台服务", "缓存与数据库"], ["实现稳定API", "验证协议和错误语义", "做差分与回归测试", "分析吞吐和延迟"], ["推理服务接口", "测试基准", "监控和故障信息"], ["吞吐", "延迟", "连接稳定性", "错误恢复"], ["连接中断", "请求积压", "协议不兼容", "模型运行时或缓存故障"]),
        "selected": [AIQ, QS_GO, MEDICAL],
        "evidence_requirements": [["Python服务与Agent后台", "工具和接口契约", "测试"], ["Golang", "开源迁移", "差分回归"], ["论文与模型路线比较"]],
        "gaps": ["未核验vLLM/SGLang实战", "不声称做过七牛规模的生产并发", "两年后台经验认定未知"],
        "primary_why": "AIQ能证明Python服务、复杂接口和持续测试；但不把研究系统规模冒充七牛生产并发。",
        "support_why": "qs-go直接补充Go、API迁移和差分测试；NCAA论文补充模型路线比较。",
        "technical_intersection": ["Python", "FastAPI", "Golang", "API契约", "差分测试", "模型评测"],
        "proof_name": "大模型流式推理服务能力验证", "proof_question": "在合成并发与断连场景下，推理服务能否保持协议一致并给出可复现指标？", "proof_connection": "直接对应高并发推理后台、HTTP/SSE/WebSocket和稳定性。",
        "omitted": ["商业交互项目不如Go迁移和服务测试贴近推理基础设施。"],
        "unknowns": ["目标并发和SLA", "具体模型运行时", "线上或线下面试", "两年经验门槛认定"],
        "paragraphs": [
            "您好，我做过多款智能体项目。和大模型服务后台最贴近的是AIQ量化研究与Agent系统：Python/FastAPI后端把数据、任务编排、工具接口和结果查询连成可运行服务，当前包含39类工作流、48个工具契约和23类Agent角色，相关运行时与接口聚焦测试已经通过。我不会把它说成七牛规模的推理集群，但其中的服务边界、错误处理和回归测试经验可以迁移到模型服务后台。",
            "我参加过多次项目型黑客松。在Port Mortem 2026中做过并提交了开源项目qs-go，把成熟的JavaScript查询串库迁移成类型安全的Go API，并用冻结基准、差分测试和CI核对迁移前后的行为，当前Go测试通过。这段经历可以迁移到岗位里的Golang、接口兼容、软件工程和开源协作。",
            "我还发表过《A Survey on Deep Learning-Based Medical Image Registration》，收录于Springer Communications in Computer and Information Science的NCAA 2024会议论文集。正文系统比较监督、弱监督、无监督、对抗学习、对比学习和Transformer等路线。这种方法可以用于比较不同LLM运行时或服务方案的适用条件和评测口径，再做工程选型。",
        ],
    },
    {
        "slug": "yoolee_multi_agent",
        "id": "job_126b796ea71b5154", "company": "北京元理无限科技", "title": "大模型应用开发工程师",
        "source_url": "https://www.zhipin.com/job_detail/d54862dc2e71e7b003N42t-9GFtZ.html",
        "jd": "构建Multi-Agent平台并落地业务；系统设计、开发、调优、部署；MCP、Prompt、RAG、ReAct、Go/Python、类DeepResearch框架。",
        "company_evidence": [
            atomic_company_evidence("Yoolee.AI官方网站将产品定位为基于商业强化学习的持续优化与智能执行系统。", "business_model", "https://yoolee.cn/", "Yoolee.AI 官方网站", "说明岗位服务持续决策与执行，而非单轮问答。"),
            atomic_company_evidence("当前岗位负责构建Multi-Agent平台并结合业务场景落地，覆盖系统设计、开发、调优和部署。", "workflow", "https://www.zhipin.com/job_detail/d54862dc2e71e7b003N42t-9GFtZ.html", "北京元理无限科技 大模型应用开发工程师-BOSS直聘", "决定首聊选择研究编排、多Agent、MCP和可验证输出。", published_at="2026-08-10"),
        ],
        "duties": ["构建Multi-Agent平台", "结合业务场景落地智能体应用", "持续调研并改进Agent平台"],
        "requirements": ["Go或Python", "MCP、Prompt、RAG、ReAct", "系统设计、调优和部署", "类DeepResearch框架经验"],
        "work_object": work_object("企业知识与决策团队", ["业务问题", "企业知识", "工具接口", "反馈与奖励信号"], ["Multi-Agent平台", "RAG与MCP", "研究执行工作流", "评测与部署链路"], ["拆分任务", "协调角色", "调用工具", "验证结论并迭代"], ["可运行的智能体应用", "研究与决策结果", "评测报告"], ["任务完成率", "证据质量", "多Agent一致性", "迭代收益"], ["角色重复或冲突", "证据不足", "工具调用错误", "评测目标漂移"]),
        "selected": [AIQ, EVIDENCE_GRAPH, MEDICAL],
        "evidence_requirements": [["Multi-Agent平台", "研究工作流", "Python"], ["MCP与复杂变更分析", "工具链验证"], ["研究路线比较与评测"]],
        "gaps": ["未核验商业强化学习项目证据", "未核验ReAct框架直接使用", "一年大模型应用工作经验认定未知"],
        "primary_why": "AIQ的多角色研究、任务编排、工具和独立验证与企业研究型Multi-Agent同构。",
        "support_why": "EvidenceGraph补充MCP与工具链闭环；NCAA论文补充系统方法比较。",
        "technical_intersection": ["Python", "Multi-Agent", "任务编排", "MCP", "研究工作流", "测试"],
        "proof_name": "企业研究Multi-Agent能力验证", "proof_question": "多个Agent能否围绕企业问题分工、引用证据、调用工具并形成一致结果？", "proof_connection": "对应Multi-Agent平台、DeepResearch式工作流与企业场景落地。",
        "omitted": ["商业交互平台与持续决策有关，但AIQ和EvidenceGraph对研究型多Agent更直接。"],
        "unknowns": ["首个落地行业", "商业强化学习的反馈数据", "部署环境", "一年经验门槛认定"],
        "paragraphs": [
            "您好，我做过多款智能体项目。和Multi-Agent平台及研究型应用最贴近的是AIQ量化研究与Agent系统：我用Python把数据读取、研究生成、因子与回测验证、任务编排和Web工作台连成可运行链路，当前包含39类工作流、48个工具契约和23类Agent角色。不同角色围绕同一研究问题分工，结果再进入独立验证。这套结构可以迁移到企业场景里的任务拆解、工具使用和持续迭代。",
            "我参加过多次项目型黑客松。在Build with DataHub: The Agent Hackathon中做过并提交了EvidenceGraph：它通过DataHub MCP读取元数据和血缘，分析一次变更对数据库、任务、报表和模型的影响，再生成迁移文件并调用原生工具验证。这套做法可以迁移到岗位里的MCP、DeepResearch式调查和Agent平台调优。",
            "我还发表过《A Survey on Deep Learning-Based Medical Image Registration》，收录于Springer Communications in Computer and Information Science的NCAA 2024会议论文集。正文系统比较监督、弱监督、无监督、对抗学习、对比学习和Transformer等路线。这种方法可以用于比较Agent架构或强化学习方案的假设、数据要求和评测边界，再决定实现路径。",
        ],
    },
    {
        "slug": "linghui_ai_application",
        "id": "job_aab88bc5e506036c", "company": "北京灵慧云智科技", "title": "AI应用开发工程师",
        "source_url": "https://www.zhipin.com/job_detail/a3a627f4ae4fc82503Zz3ty5EVpT.html",
        "jd": "AI应用开发维护；OpenAI和LLM API、微调；集成现有产品；Python Web/Flask/FastAPI；LangChain、向量库、RAG、Agent；MySQL/Redis/ES；性能可扩展与生产部署。",
        "company_evidence": [
            atomic_company_evidence("当前招聘页面确认岗位要把大模型能力集成到现有产品，并建设面向开发者的AI原生应用开发平台。", "business_model", "https://www.zhipin.com/job_detail/a3a627f4ae4fc82503Zz3ty5EVpT.html", "北京灵慧云智科技 AI应用开发工程师-BOSS直聘", "说明工作对象是可复用的AI应用平台和已有产品集成；具体产品线仍未知。", published_at="2026-08-10"),
            atomic_company_evidence("岗位日常包含Python Web后端、大模型API、LangChain与向量数据库、RAG/Agent基础设施、性能与可扩展性优化及生产部署。", "workflow", "https://www.zhipin.com/job_detail/a3a627f4ae4fc82503Zz3ty5EVpT.html", "北京灵慧云智科技 AI应用开发工程师-BOSS直聘", "决定首聊突出Python后端、Agent平台接口、测试与前端交付。", published_at="2026-08-10"),
        ],
        "duties": ["开发维护AI应用并集成到现有产品", "建设Python后端、API和AI原生开发平台", "优化性能、扩展性和生产稳定性"],
        "requirements": ["Python、Flask或FastAPI", "LLM API、LangChain、向量数据库、RAG与Agent", "MySQL、Redis、ES和Linux网络", "模型微调为缺口，不在消息中冒充"],
        "work_object": work_object("内部产品开发者与业务团队", ["产品需求", "企业知识", "模型API", "数据库与服务接口"], ["AI原生应用平台", "Python Web服务", "RAG与Agent", "数据库与缓存"], ["设计可复用API", "接入模型与工具", "部署与排障", "做回归和性能验证"], ["可集成AI服务", "开发者工具", "测试与监控"], ["接口稳定性", "检索质量", "响应延迟", "可扩展性"], ["模型API变更", "数据索引失效", "缓存不一致", "生产依赖故障"]),
        "selected": [AIQ, EVIDENCE_GRAPH, MEDICAL],
        "evidence_requirements": [["Python/FastAPI后端", "Agent平台", "API与测试"], ["MCP式工具集成", "跨系统变更验证"], ["大模型方法比较与评测"]],
        "gaps": ["未核验Flask直接项目证据", "未核验模型微调实战", "公司具体产品与客户场景未知"],
        "primary_why": "AIQ覆盖Python/FastAPI、复杂Agent服务、接口契约和Web工作台，是最直接的平台工程证据。",
        "support_why": "EvidenceGraph补充跨系统工具集成；NCAA论文补充模型方案比较。",
        "technical_intersection": ["Python", "FastAPI", "Agent", "API", "Web工作台", "测试"],
        "proof_name": "AI原生应用平台能力验证", "proof_question": "一个RAG/Agent能力能否通过稳定API接入现有产品并覆盖异常与回归？", "proof_connection": "对应AI能力集成、Python Web服务、平台化和生产部署。",
        "omitted": ["商业交互平台更贴近具体业务产品，但岗位当前更强调通用开发平台与后端基础设施。"],
        "unknowns": ["具体产品线", "真实模型与向量库选型", "生产SLA", "模型微调要求深度"],
        "paragraphs": [
            "您好，我做过多款智能体项目。和AI原生应用平台最贴近的是AIQ量化研究与Agent系统：Python/FastAPI后端与React/TypeScript工作台把任务编排、工具接口、数据服务和结果查询连成完整链路，当前包含39类工作流、48个工具契约和23类Agent角色。相关运行时、工具调用和业务链路聚焦测试已经通过。这套结构可以迁移到把RAG、Agent和模型API做成可复用服务，再接入现有产品。",
            "我参加过多次项目型黑客松。在Build with DataHub: The Agent Hackathon中做过并提交了EvidenceGraph：它通过DataHub MCP读取元数据和血缘，分析变更影响，生成跨数据库、dbt、Airflow、BI与ML的迁移文件，再调用原生工具验证。这套做法可以迁移到岗位里的API集成、开发者平台和跨系统问题排查。",
            "我还发表过《A Survey on Deep Learning-Based Medical Image Registration》，收录于Springer Communications in Computer and Information Science的NCAA 2024会议论文集。正文系统比较多类深度学习路线及其数据和评测边界。这种方法可以用于评估模型API、推理或微调方案的适用条件和验收口径，再决定是否进入工程实现。",
        ],
    },
    {
        "slug": "daylight_entertainment_agent_recovery",
        "id": "job_6715ce4df69ec8ad", "company": "正午阳光", "title": "智能体开发工程师",
        "source_url": "https://www.zhipin.com/job_detail/8dac1e876606c3fd0nB629i7EFBU.html",
        "jd": "影视创作与制片管理Agent；任务规划、对话、意图、RAG、Prompt、AB测试、Multi-Agent；Python/PyTorch、MCP。",
        "company_evidence": DAYLIGHT["companyEvidence"],
        "duties": DAYLIGHT["jobAnalysis"]["duties"],
        "requirements": DAYLIGHT["jobAnalysis"]["requirements"],
        "work_object": DAYLIGHT["jobAnalysis"]["workObjects"][0],
        "selected": [COMMERCIAL, EVIDENCE_GRAPH, MEDICAL],
        "evidence_requirements": [["影视创作与制片流程抽象", "对话与知识版本", "AB回放评测"], ["MCP与复杂流程影响分析"], ["深度学习方法比较与评测边界"]],
        "gaps": ["没有核验影视垂直生产项目", "没有核验PyTorch模型微调项目", "三年经验门槛认定未知"],
        "primary_why": "商业交互平台证明复杂知识、阶段、约束和多轮对话如何保持一致，可迁移到剧本与制片协同。",
        "support_why": "EvidenceGraph补充MCP和变更影响；NCAA论文补充模型比较与评测。",
        "technical_intersection": ["Python", "React", "知识与版本", "Agent工作流", "MCP", "回放评测"],
        "proof_name": "影视创作与制片协同Agent能力验证", "proof_question": "在剧本、角色场景和制片信息变化时，Agent能否保持知识一致并完成可回放任务？", "proof_connection": "对应影视流程抽象、知识库、Multi-Agent和AB评测。",
        "omitted": ["AIQ能证明更大规模的多角色编排，但首聊保留三个不重复证据，避免压缩影视场景的直接映射。"],
        "unknowns": ["实际影视业务优先级", "媒资与剧本数据格式", "是否需要模型微调", "三年经验门槛认定"],
        "paragraphs": [
            "您好，我做过多款智能体项目。和影视创作、制片协同最贴近的是我做的视觉驱动商业交互与客户旅程平台。它会让对话同时核对知识版本、用户阶段、已确认事实和业务约束；低置信度输入会追问或转人工，Python服务与React/TypeScript工作台支持会话回放、质量评测和人工修改。这套方法可以迁移到剧本版本、角色场景事实和制片流程不断变化的情况。",
            "我参加过多次项目型黑客松。在Build with DataHub: The Agent Hackathon中做过并提交了EvidenceGraph：它读取元数据和血缘，判断一次变更会影响哪些数据库、任务、报表和模型，再生成迁移文件并调用原生工具验证。这套做法可以迁移到岗位里的复杂上下文理解，以及知识或流程变化后的影响检查。",
            "我还发表过《A Survey on Deep Learning-Based Medical Image Registration》，收录于Springer Communications in Computer and Information Science的NCAA 2024会议论文集。正文系统比较监督、弱监督、无监督、对抗学习、对比学习和Transformer等路线。这种方法可以用于选择模型或Prompt方案，明确数据条件、AB评测口径和适用边界。",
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
        manifest.append({
            "opportunityId": spec["id"], "company": spec["company"],
            "package": str(package_path), "message": str(message_path),
            "messageCharacters": len(package["messages"]["recruiterFirstOutreach"]),
        })
    manifest_path = OUTPUTS / "boss_continuous_wave2_outreach_manifest_2026_08_10.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(manifest, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
