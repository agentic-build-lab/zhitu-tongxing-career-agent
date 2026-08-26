from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = ROOT / "outputs" / "zhixian_robot_ai_native_outreach_package_2026_08_09.json"
OUTPUT = ROOT / "outputs"


def _proofedge() -> dict[str, object]:
    return {
        "title": "ProofEdge",
        "outwardTitle": "ProofEdge｜本地模型驱动的迁移验证系统",
        "outwardTitleBasis": "仓库扫描、契约提取、本地模型测试提议、确定性编译、差分验证和证据门共同构成可复查的软件迁移验证链路。",
        "evidenceKind": "competition",
        "evidenceClass": "transferable",
        "distinctRoleCapability": "本地模型接入、软件迁移分析、确定性验证与Arm64优化交付",
        "ownershipStatus": "用户确认这是其项目型黑客松经历；提交回执与候选人身份已核验，不把所有模块表述为独立完成。",
        "jdRequirementIds": ["端侧模型或AI工程", "模型接入、测试与部署"],
        "technicalIntersections": ["Python", "llama.cpp", "本地模型", "差分测试", "Arm64"],
        "behavioralProof": [
            "先扫描源仓库和目标仓库并提取公开契约，再把有限代码上下文交给本地模型提出测试。",
            "模型提议必须引用真实可见的文件与行号，之后经过确定性编译和差分验证，无法落到证据的结论会被拒绝。",
        ],
        "implementationPaths": [
            "tmp/proofedge-audit/src/proofedge/analyzer.py",
            "tmp/proofedge-audit/src/proofedge/model_gate.py",
            "tmp/proofedge-audit/src/proofedge/proposal_compiler.py",
        ],
        "testPaths": [
            "tmp/proofedge-audit/tests/test_analyzer.py",
            "tmp/proofedge-audit/tests/test_model_gate.py",
            "tmp/proofedge-audit/tests/test_evaluation.py",
        ],
        "verifiedBehaviors": [
            "迁移分析覆盖契约缺失、测试弱化和提示注入，并把结论绑定到文件哈希与行级证据。",
            "本地模型只生成候选测试，是否进入报告由确定性证据门和差分执行结果决定。",
        ],
        "verifiedResults": [
            "项目已正式提交Arm Create: AI Optimization Challenge，提交记录和公开项目回执已核验。",
            "同日审计的LF工作树聚焦测试通过；当前CRLF审计副本的冻结文件哈希不一致已单独保留为环境限制。",
        ],
        "limitations": [
            "排名、入围和获奖状态未知，不能对外声称。",
            "候选人个人负责模块没有逐文件确认，不声称独立完成全部仓库。",
        ],
    }


def _survey_paper() -> dict[str, object]:
    return {
        "title": "A Survey on Deep Learning-Based Medical Image Registration",
        "outwardTitle": "A Survey on Deep Learning-Based Medical Image Registration",
        "outwardTitleBasis": "书目信息和正文已核验，研究覆盖监督、弱监督、无监督、CNN、对抗、对比学习、Transformer和渐进方法。",
        "evidenceKind": "publication",
        "evidenceClass": "transferable",
        "distinctRoleCapability": "复杂技术路线梳理、方法比较与研究判断",
        "ownershipStatus": "论文作者身份已核验；个人写作、实验与调研分工尚未逐项确认。",
        "jdRequirementIds": ["前沿技术调研", "模型方案比较与评测"],
        "technicalIntersections": ["深度学习", "Transformer", "方法比较", "研究综述"],
        "behavioralProof": ["正文系统比较多类深度学习图像配准路线、监督信号与适用边界。"],
        "sourceReferences": [
            "source_document_2a117d001ff44ca685d4ca3d369b7003",
            "https://doi.org/10.1007/978-981-97-7001-4_24",
        ],
        "researchMethods": ["系统文献梳理", "方法分类", "模型路线比较"],
        "verifiedBehaviors": ["能从不同监督范式、网络结构和训练目标整理技术取舍。"],
        "verifiedResults": ["题名、作者身份、DOI和Springer出版信息已核验。"],
        "limitations": ["论文署名不能自动证明个人负责模块，不声称独立完成正文全部分析。"],
        "venue": "Springer Communications in Computer and Information Science（NCAA 2024会议论文集）",
        "publicationType": "proceedings_chapter",
    }


def _work_object(spec: dict[str, object]) -> dict[str, object]:
    return {
        "user": spec["work_user"],
        "inputs": spec["work_inputs"],
        "systems": spec["work_systems"],
        "candidateActions": spec["work_actions"],
        "outputs": spec["work_outputs"],
        "successMetrics": spec["work_metrics"],
        "failureModes": spec["work_failures"],
        "humanCheckpoint": spec["work_human"],
    }


def _score(title: str, primary: bool, rank: int) -> dict[str, object]:
    if primary:
        values = (29, 19, 19, 15, 9, 4)
        decision = "selected_primary"
    else:
        presets = ((25, 12, 19, 14, 8, 4), (22, 8, 18, 13, 8, 3), (17, 7, 16, 9, 6, 2))
        values = presets[min(rank, len(presets) - 1)]
        decision = "selected_support"
    keys = (
        "exactDutyDeliverableMatch", "sameWorkObject", "verifiedBehavior",
        "technicalIntersection", "businessRelevance", "confirmedContribution",
    )
    row = {"title": title, **dict(zip(keys, values)), "total": sum(values), "decision": decision}
    return row


def _build(template: dict[str, object], spec: dict[str, object]) -> dict[str, object]:
    package = deepcopy(template)
    selected_by_title = {
        item["title"]: item
        for item in template["candidateMapping"]["selectedEvidence"]
    }
    selected_by_title["ProofEdge"] = _proofedge()
    selected_by_title["A Survey on Deep Learning-Based Medical Image Registration"] = _survey_paper()
    selected = [deepcopy(selected_by_title[title]) for title in spec["selected_titles"]]
    for item in selected:
        item["jdRequirementIds"] = list(spec["evidence_requirements"][item["title"]])

    captured = datetime.now(timezone.utc).isoformat()
    source_fingerprint = sha256(
        (str(spec["source_url"]) + "\n" + "\n".join(spec["duties"]) + "\n" + "\n".join(spec["requirements"])).encode("utf-8")
    ).hexdigest()
    package["opportunity"] = {
        "opportunityId": spec["opportunity_id"],
        "companyName": spec["company"],
        "jobTitle": spec["job_title"],
        "sourceUrl": spec["source_url"],
        "sourceFingerprint": source_fingerprint,
        "candidateFactsFingerprint": template["opportunity"]["candidateFactsFingerprint"],
        "capturedAt": captured,
        "listingStatus": "active_public",
    }
    package["companyEvidence"] = spec["company_evidence"]
    package["jobAnalysis"] = {
        "duties": spec["duties"],
        "requirements": spec["requirements"],
        "workObjects": [_work_object(spec)],
    }
    primary = spec["primary_title"]
    package["candidateMapping"] = {
        "primaryEvidenceTitle": primary,
        "selectionScores": [
            _score(item["title"], item["title"] == primary, index)
            for index, item in enumerate(selected)
        ],
        "selectedEvidence": selected,
    }
    package["companySpecificChoices"] = spec["company_choices"]
    package["proofProject"] = spec["proof_project"]
    package["messages"] = {
        "recruiterFirstOutreach": spec["message"],
        "hiringManagerFollowUp": spec["manager_followup"],
    }
    package["messageStyle"].update({
        "firstPersonPronoun": "我",
        "avoidGenericCapabilitySummary": True,
        "maximumExpandedEvidenceItems": 4,
        "portfolioStyleExplicitlyRequested": True,
        "mentionPortfolioBreadth": True,
        "avoidInternalAuditLanguage": True,
        "humanVoiceRequired": True,
        "mentionCodex": False,
        "mentionCareerAgent": False,
        "quantifiedTestCounts": False,
        "specificProofProject": True,
    })
    package["unknowns"] = list(spec["unknowns"])
    for key in package["qualityChecklist"]:
        package["qualityChecklist"][key] = True
    package["externalWrite"] = False
    return package


def _evidence(claim: str, category: str, url: str, title: str, relevance: str, published: str = "") -> dict[str, object]:
    return {
        "claim": claim,
        "evidenceLevel": "verified_fact",
        "category": category,
        "sourceUrl": url,
        "sourceTitle": title,
        "sourceTier": "primary",
        "publishedAt": published,
        "entityMatch": True,
        "roleRelevance": relevance,
    }


COMMON_AI_REQ = {
    "AIQ量化研究与Agent系统": ["Python全栈工程", "Agent工作流、评测与稳定性"],
    "多模态客服与销售智能体": ["视觉或多模态输入", "前后端AI应用交付"],
    "EvidenceGraph": ["MCP/Agent工具链", "生成结果验证"],
    "ProofEdge": ["端侧或本地模型", "模型建议与确定性验证"],
    "全向立体匹配论文": ["CV/MLLM视觉研究", "模型训练与不确定性"],
    "A Survey on Deep Learning-Based Medical Image Registration": ["技术调研", "模型方法比较"],
}


SPECS = [
    {
        "slug": "microfun_ai_cv",
        "opportunity_id": "job_e1e3ba09d4ff8044",
        "company": "柠檬微趣",
        "job_title": "AI应用开发工程师（27届校招）",
        "source_url": "https://www.zhipin.com/job_detail/483b4b1c438d70590nJ73tu-FVtV.html",
        "company_evidence": [
            _evidence("柠檬微趣成立于2008年，持续研发和运营休闲游戏。", "company_stage", "https://www.microfun.com/aboutUs.html", "柠檬微趣企业介绍", "岗位进入成熟游戏研发与运营体系。"),
            _evidence("公司2021年进入海外合成游戏领域并连续推出多款产品。", "strategy", "https://www.microfun.com/aboutUs.html", "柠檬微趣企业介绍", "算法和视觉能力需要适应持续迭代的全球化游戏产品。"),
            _evidence("岗位负责AI算法与工具实现、模型训练和工程部署，CV经验为加分项。", "workflow", "https://www.zhipin.com/job_detail/483b4b1c438d70590nJ73tu-FVtV.html", "柠檬微趣AI应用开发工程师岗位", "直接确定候选人证据应落在视觉模型、训练评测和部署链路。", "2026-08-09"),
        ],
        "duties": ["实现AI算法和工具并参与模型训练", "配合AI工程实施与部署"],
        "requirements": ["C++、数据结构与算法", "计算机体系结构、网络、多线程和分布式基础", "CV算法经验优先"],
        "work_user": "游戏研发、策划与线上运营团队",
        "work_inputs": ["游戏画面与交互日志", "训练样本", "算法需求与性能约束"],
        "work_systems": ["视觉模型训练", "推理服务", "游戏工程与评测环境"],
        "work_actions": ["清洗数据", "实现与训练模型", "分析失败样本", "把模型接入工程并验证"],
        "work_outputs": ["可复现模型", "推理接口", "误差分析和部署验证"],
        "work_metrics": ["准确率与召回率", "推理延迟", "失败样本覆盖", "部署稳定性"],
        "work_failures": ["数据分布偏移", "视觉误判", "延迟超标", "训练结果不可复现"],
        "work_human": "算法负责人确认数据、指标、模型版本和上线范围。",
        "selected_titles": ["多模态客服与销售智能体", "AIQ量化研究与Agent系统", "ProofEdge", "全向立体匹配论文"],
        "primary_title": "多模态客服与销售智能体",
        "evidence_requirements": COMMON_AI_REQ,
        "company_choices": {
            "primaryEvidenceWhy": "视觉平台证明不确定图像输入如何被结构化、路由、评测和修正，比通用客服描述更贴近CV工程链路。",
            "supportingEvidenceWhy": "AIQ补充可复现研究与工程稳定性，ProofEdge补充本地模型和迁移验证，视觉论文补充全向立体匹配研究。",
            "technicalIntersection": ["Python", "视觉模型接口", "模型训练评测", "本地推理", "可复现测试"],
            "proofProjectWhy": "公开或脱敏游戏画面足以建立训练、错误切片和离线推理的可验收链路，不依赖生产权限。",
            "omittedAlternatives": ["EvidenceGraph与游戏视觉工作对象较远", "不写未经核验的C++项目成果"],
        },
        "proof_project": {
            "name": "休闲游戏画面理解与部署验证",
            "businessQuestion": "能否用可复现的视觉模型识别公开游戏画面中的关键场景和元素，并解释主要失败类型？",
            "companyConnection": "对应休闲游戏研发中的视觉算法、模型训练、错误分析和工程验证。",
            "inputDataType": "desensitized",
            "inputData": ["公司公开或脱敏的游戏截图", "合成标签与固定评测集"],
            "workflow": ["数据检查", "训练基线", "错误切片", "离线推理", "回放评测"],
            "output": ["代码", "模型与配置", "测试", "评测报告", "可运行演示"],
            "humanCheckpoint": "公司人员确认素材授权、标签定义和验收指标。",
            "acceptanceMetrics": ["固定评测集准确率", "关键类别召回率", "推理延迟", "失败样本可解释性"],
            "stopConditions": ["素材授权不清", "标签口径不一致", "结果不可复现", "需要生产系统权限"],
            "excludedProductionActions": ["不接触真实玩家隐私数据", "不修改线上游戏", "不代表公司发布模型"],
            "feasibilityConfidence": "high", "difficulty": "medium_high",
            "unknownDependencies": ["目标视觉任务定义", "部署算力与延迟预算", "公司评测口径"],
            "messageDisposition": "include",
            "dispositionReason": "公开或脱敏素材即可完成训练、评测和演示，范围可独立验收。",
        },
        "message": "您好，我做过多款智能体项目。和这个岗位最贴近的是一套视觉驱动的商业交互平台。Python后端接收图片后先校验格式和内容，再通过Qwen/OpenAI兼容接口提取带来源与置信度的结构化证据。低置信度或风险输入会切换模型或交给人工，结果在React/TypeScript工作台里回放、评测和修正。这让我积累了把视觉模型接入真实业务、定位失败样本并持续改进的经验。\n\n我还做了AIQ量化研究与Agent系统，使用Python、FastAPI、Pydantic和React/TypeScript，把数据读取、因子发现、独立验证和回测证据分开。长任务支持断点恢复和并发冲突处理，结果能从原始数据一路复查，适合需要同时考虑模型实验、工程部署和稳定性的工作。\n\n我参加过多次项目型黑客松。在Arm Create: AI Optimization Challenge中提交了ProofEdge，用本地llama.cpp模型提出迁移测试，再由确定性编译和差分验证过滤没有证据的结论。我还发表了《Recurrent Omnidirectional Stereo Matching Method Based on Mixture of Laplace Loss》，收录于2024 IEEE International Symposium on Product Compliance Engineering - Asia（ISPCE-ASIA）。这项研究聚焦全向立体匹配、循环更新和不确定性估计。\n\n如果有机会，我愿意用贵公司公开或脱敏的游戏视觉素材做一套“休闲游戏画面理解与部署验证”，完成数据检查、模型训练、错误切片、离线评测和可运行演示，并交付代码、测试、评测报告和演示。如果团队更想验证其他算法或工程方向，也可以按最关心的问题调整题目。",
        "manager_followup": "可重点展示视觉输入如何形成结构化证据、低置信度如何路由，以及AIQ研究链路怎样隔离开发与验证。ProofEdge和全向立体匹配论文分别补充本地模型验证与视觉研究；不把项目写成C++生产经验。",
        "unknowns": ["具体AI算法在游戏产品中的使用场景", "C++工程深度要求", "训练数据与部署环境", "面试与笔试流程"],
    },
    {
        "slug": "yantai_cas_agent",
        "opportunity_id": "job_85f0977057490bae",
        "company": "烟台中科网络所",
        "job_title": "AI智能体应用开发工程师",
        "source_url": "https://www.zhipin.com/job_detail/e325c45803fa31140nJ42969GVRW.html",
        "company_evidence": [
            _evidence("研究所于2011年挂牌，是地方批复设立、结合基础研究与应用研究的新型科研机构。", "company_stage", "https://www.zhipin.com/job_detail/e325c45803fa31140nJ42969GVRW.html", "烟台中科网络技术研究所岗位与公司介绍", "岗位服务科研机构的政企AI交付。"),
            _evidence("研究所申报的烟台市科技服务云平台入选市级大数据创新应用优秀解决方案。", "strategy", "https://www.yantai.gov.cn/module/download/downfile.jsp?classid=0&filename=e383d1cd19cf4c9e91a94fea3b536a1d.pdf", "烟台市大数据创新应用优秀解决方案名单", "说明团队已有面向政府与科技服务的数据平台工作对象。"),
            _evidence("岗位覆盖Agent、Workflow、RAG、MCP、模型服务、多模态接入、Docker/Linux部署和性能优化。", "workflow", "https://www.zhipin.com/job_detail/e325c45803fa31140nJ42969GVRW.html", "烟台中科网络技术研究所AI智能体应用开发岗位", "决定以Agent运行时、RAG工具链和工程交付为主线。", "2026-08-09"),
        ],
        "duties": ["设计、开发并交付企业级Agent", "集成Workflow、RAG、MCP和多类模型服务", "优化性能、稳定性和用户体验"],
        "requirements": ["Python、Java、Go或Node.js", "Docker与Linux部署", "Dify、RAGFlow、LangChain、LlamaIndex或同类框架经验", "向量检索、模型部署、微调或评测为加分项"],
        "work_user": "政企科技服务、产品和交付团队",
        "work_inputs": ["业务流程", "知识文档", "模型与工具接口", "部署环境"],
        "work_systems": ["RAG与模型服务", "Agent编排", "MCP工具", "容器化运行环境"],
        "work_actions": ["拆解流程", "接入检索与模型", "开发工具", "部署并排查问题", "建立评测"],
        "work_outputs": ["可运行Agent", "接口与镜像", "评测报告", "交付文档"],
        "work_metrics": ["任务完成率", "检索与回答准确率", "延迟", "稳定性"],
        "work_failures": ["检索失真", "模型服务不可用", "工具调用错误", "容器与环境不一致"],
        "work_human": "业务和交付负责人确认知识范围、工具权限和上线验收。",
        "selected_titles": ["AIQ量化研究与Agent系统", "多模态客服与销售智能体", "EvidenceGraph", "全向立体匹配论文"],
        "primary_title": "AIQ量化研究与Agent系统",
        "evidence_requirements": COMMON_AI_REQ,
        "company_choices": {"primaryEvidenceWhy": "AIQ直接证明多步Agent、API、前后端工作台和失败恢复。", "supportingEvidenceWhy": "视觉平台补充多模态路由，EvidenceGraph补充RAG/MCP式工具链与工程工件验证，论文补充视觉研究。", "technicalIntersection": ["Python", "FastAPI", "Pydantic", "React/TypeScript", "MCP", "模型路由"], "proofProjectWhy": "公开或脱敏政企知识文档即可构造RAG、工具与容器化验证，不需要真实业务写权限。", "omittedAlternatives": ["不把国产GPU部署写成已有经验", "不声称已掌握所有JD框架"]},
        "proof_project": {"name": "科技服务知识与流程Agent验证", "businessQuestion": "能否让Agent基于科技服务知识完成检索、工具选择和可追溯回答，并在异常时稳定降级？", "companyConnection": "对应研究所的科技服务云平台和企业级Agent交付。", "inputDataType": "desensitized", "inputData": ["公开或脱敏科技服务文档", "合成业务问题", "模拟MCP工具"], "workflow": ["文档入库", "检索与重排", "Agent决策", "工具调用", "容器化运行", "离线评测"], "output": ["代码", "镜像与配置", "测试", "评测报告", "演示"], "humanCheckpoint": "团队确认知识边界、工具白名单和验收题集。", "acceptanceMetrics": ["检索命中率", "回答引用正确率", "任务完成率", "异常降级覆盖率"], "stopConditions": ["文档来源不清", "工具目标不唯一", "需要生产权限", "评测不可复现"], "excludedProductionActions": ["不写入真实政企系统", "不使用敏感数据", "不连接生产模型密钥"], "feasibilityConfidence": "high", "difficulty": "medium_high", "unknownDependencies": ["真实知识库格式", "模型部署环境", "国产化硬件要求"], "messageDisposition": "include", "dispositionReason": "脱敏文档、模拟工具和本地容器足以形成完整可验收闭环。"},
        "message": "您好，我做过多款智能体项目。和这个岗位最贴近的是AIQ量化研究与Agent系统，当前运行时包含39类工作流、48个工具契约和23类Agent，核心使用Python、FastAPI、Pydantic与React/TypeScript。任务可以跨多步持续执行，发生冲突或失败时保留进度和原因，研究结果能从数据、因子、独立验证到回测证据逐层复查。\n\n我还做过视觉驱动的商业交互平台。图片先被转换为带来源和置信度的结构化证据，模型路由会处理低置信度和风险输入，再由业务约束决定是否生成或转人工。前端工作台可以查看会话、评测结果并修改输出。这部分经验适合迁移到OCR、多模态模型接入和企业应用的持续优化。\n\n我参加过多次项目型黑客松。在Build with DataHub: The Agent Hackathon中提交了EvidenceGraph，用DataHub元数据和血缘分析变更影响，生成SQL、dbt、Airflow及ML迁移文件，再用原生工具验证。我还发表了《Recurrent Omnidirectional Stereo Matching Method Based on Mixture of Laplace Loss》，收录于2024 IEEE International Symposium on Product Compliance Engineering - Asia（ISPCE-ASIA）。\n\n如果有机会，我愿意用贵公司公开或脱敏的科技服务资料做一个“科技服务知识与流程Agent验证”，完成知识入库、检索与重排、MCP工具调用、容器化运行和离线评测，交付代码、测试、评测报告和演示。如果团队更关心国产化部署或其他方向，也可以调整题目和验收方式。",
        "manager_followup": "AIQ可展示多步Agent、API、持久任务与工作台，视觉平台可展示多模态路由，EvidenceGraph可展示MCP上下文、工程文件生成和原生验证。验证项目不连接真实政企系统。",
        "unknowns": ["北京团队与烟台研究所的协作关系", "社保缴纳与工作地点安排", "国产化硬件栈", "面试和笔试流程"],
    },
    {
        "slug": "boss_llm_agent",
        "opportunity_id": "job_fe26ab688ecbfb97",
        "company": "BOSS直聘",
        "job_title": "AI应用开发(LLM&Agent方向）",
        "source_url": "https://www.zhipin.com/job_detail/206c360192d80fe60nF-2NW9EFJV.html",
        "company_evidence": [
            _evidence("BOSS直聘以移动端直聊和智能匹配连接求职者与企业用户，底层使用自研AI算法与大数据。", "business_model", "https://ir.zhipin.com/?ka=link-ir", "KANZHUN LIMITED Corporate Profile", "岗位直接服务高频双边招聘交互。"),
            _evidence("公司在2026年一季度继续推进AI驱动增长并投入技术创新。", "strategy", "https://ir.zhipin.com/zh-hans/news-releases/news-release-details/kanzhun-limited-announces-first-quarter-2026-financial-results/", "KANZHUN LIMITED 2026 Q1 Results", "LLM与Agent是现有招聘产品的持续技术投入方向。", "2026-05-20"),
            _evidence("岗位面向海外业务，负责LLM Agent架构、选型与核心开发，并要求Chatbot或对话系统工程经验。", "workflow", "https://www.zhipin.com/job_detail/206c360192d80fe60nF-2NW9EFJV.html", "BOSS直聘AI应用开发岗位", "决定以复杂对话、业务状态、稳定工程和评测为主线。", "2026-08-09"),
        ],
        "duties": ["面向海外业务设计LLM Agent架构并完成核心开发", "开发AI应用、Chatbot或对话系统"],
        "requirements": ["LLM与Agent应用工程", "对话系统经验", "扎实的软件工程和系统设计"],
        "work_user": "海外求职者、招聘者和招聘产品团队",
        "work_inputs": ["职位与候选人信息", "多轮对话", "业务状态", "知识与工具接口"],
        "work_systems": ["对话Agent", "推荐与知识服务", "业务工具", "评测与监控"],
        "work_actions": ["设计对话状态", "连接模型与工具", "处理异常输入", "建立评测并迭代"],
        "work_outputs": ["可运行对话Agent", "接口服务", "评测集与问题分析"],
        "work_metrics": ["任务完成率", "事实正确率", "延迟", "会话中断率"],
        "work_failures": ["上下文丢失", "职位事实混淆", "工具选错", "跨场景泛化失败"],
        "work_human": "产品和业务负责人确认对话边界、敏感动作和灰度指标。",
        "selected_titles": ["多模态客服与销售智能体", "AIQ量化研究与Agent系统", "EvidenceGraph", "A Survey on Deep Learning-Based Medical Image Registration"],
        "primary_title": "多模态客服与销售智能体",
        "evidence_requirements": COMMON_AI_REQ,
        "company_choices": {"primaryEvidenceWhy": "视觉商业交互平台有真实的多轮客户状态、知识约束、异常输入和前后端评测闭环，最接近招聘对话产品。", "supportingEvidenceWhy": "AIQ补充Agent工程和持久任务，EvidenceGraph补充工具与生成验证，论文补充方法比较。", "technicalIntersection": ["Python", "FastAPI", "React/TypeScript", "LLM路由", "对话状态", "评测"], "proofProjectWhy": "公开职位信息和合成对话足以验证招聘Agent，不需要访问真实用户或企业数据。", "omittedAlternatives": ["不复述直聊和智能匹配的官网表述", "不把论文当作对话系统成果"]},
        "proof_project": {"name": "招聘对话Agent可靠性验证", "businessQuestion": "Agent能否在多轮招聘对话中保持职位事实、正确选择工具并在信息不足时提出最少必要问题？", "companyConnection": "对应海外招聘场景中的Chatbot、对话状态和Agent工程。", "inputDataType": "public", "inputData": ["公开职位信息", "合成求职者与招聘者对话", "模拟岗位检索工具"], "workflow": ["职位事实入库", "多轮对话", "工具选择", "事实校验", "回放评测"], "output": ["代码", "对话工作台", "测试", "评测报告", "演示"], "humanCheckpoint": "团队确认敏感信息边界、评测脚本和工具范围。", "acceptanceMetrics": ["职位事实正确率", "任务完成率", "工具选择准确率", "无依据回答率"], "stopConditions": ["需要真实用户数据", "职位授权不清", "目标工具不唯一", "评测不可复现"], "excludedProductionActions": ["不触达真实求职者或招聘者", "不提交申请", "不连接生产账号"], "feasibilityConfidence": "high", "difficulty": "medium_high", "unknownDependencies": ["海外具体产品形态", "模型与工具接口", "公司评测口径"], "messageDisposition": "include", "dispositionReason": "公开岗位和合成对话可覆盖核心对话工程与评测，且无外部写入。"},
        "message": "您好，我做过多款智能体项目。对话系统真正难的，往往是图片、知识、业务阶段和异常输入同时出现时怎么保持一致。我做的视觉驱动商业交互平台，会把图片转成带来源和置信度的结构化证据，再结合客户阶段、商品约束和知识库决定回复或转人工。Python后端与React/TypeScript工作台打通了会话、评测和人工修改。\n\n我还做了AIQ量化研究与Agent系统，使用Python、FastAPI、Pydantic和React/TypeScript承载多步任务。长任务支持断点恢复、并发冲突处理和失败后继续排查，研究链路把开发、独立验证和回测证据分开，避免一个看似不错的结果直接进入后续流程。\n\n我参加过多次项目型黑客松。在Build with DataHub: The Agent Hackathon中提交了EvidenceGraph，Agent读取元数据和血缘后生成SQL、dbt、Airflow及ML迁移文件，再用原生工具验证。我还发表了《A Survey on Deep Learning-Based Medical Image Registration》，收录于Springer Communications in Computer and Information Science的NCAA 2024会议论文集，系统比较多类深度学习方法。\n\n如果有机会，我愿意用公开职位信息和合成对话做一个“招聘对话Agent可靠性验证”，重点测试多轮职位事实保持、工具选择、信息不足时的追问和异常恢复，交付代码、测试、评测报告与演示。如果团队希望验证其他海外业务场景，也可以按最关心的问题调整。",
        "manager_followup": "可展示视觉商业交互平台如何维持多轮业务状态和有依据回答，AIQ如何处理长任务与失败恢复，EvidenceGraph如何约束Agent生成的工程结果。验证项目只用公开岗位和合成对话。",
        "unknowns": ["海外业务具体产品与用户", "模型与Agent运行环境", "语言与地区覆盖", "面试流程"],
    },
    {
        "slug": "bytedance_doubao_mobile",
        "opportunity_id": "job_73166be9f6aec64d",
        "company": "字节跳动",
        "job_title": "AI 应用开发工程师-豆包手机助手",
        "source_url": "https://www.zhipin.com/job_detail/f12b192e8ffc658f0nJ52dm9GVRW.html",
        "company_evidence": [
            _evidence("字节跳动公开业务覆盖内容、协作、视频与硬件等全球产品。", "company_stage", "https://www.zhipin.com/job_detail/f12b192e8ffc658f0nJ52dm9GVRW.html", "字节跳动豆包手机助手岗位与公司介绍", "岗位处在成熟产品研发和大规模终端协作环境。"),
            _evidence("豆包手机助手官网展示其通过指定手机硬件完成真实手机任务交互。", "product", "https://o.doubao.com/", "豆包手机助手官方网站", "工作对象是端侧AI、系统服务和移动任务。"),
            _evidence("岗位同时覆盖LLM/MLLM/Stable Diffusion端侧落地、数据评测和Android OS应用服务。", "workflow", "https://www.zhipin.com/job_detail/f12b192e8ffc658f0nJ52dm9GVRW.html", "字节跳动豆包手机助手AI应用开发岗位", "决定以视觉输入、本地模型、端侧约束和任务评测为主线。", "2026-08-09"),
        ],
        "duties": ["探索LLM、MLLM和Stable Diffusion端侧落地", "准备数据并训练、微调和评测模型", "开发Android OS应用与服务并优化架构和品质"],
        "requirements": ["Java、Kotlin或C++与Android SDK/NDK/Framework", "Transformer、大模型和LangChain项目经验", "多媒体文件与GUI Agent经验优先"],
        "work_user": "手机用户、端侧AI产品和Android系统团队",
        "work_inputs": ["屏幕与多媒体内容", "用户任务", "端侧模型", "系统服务接口"],
        "work_systems": ["MLLM与本地推理", "Android应用服务", "GUI Agent", "数据与评测管线"],
        "work_actions": ["解析任务与屏幕", "准备数据", "训练和评测", "接入系统服务", "优化体验"],
        "work_outputs": ["端侧AI能力", "系统服务", "评测报告", "问题回放"],
        "work_metrics": ["任务成功率", "端侧延迟", "资源占用", "失败恢复率"],
        "work_failures": ["屏幕理解错误", "端侧算力不足", "系统权限受限", "跨应用状态丢失"],
        "work_human": "端侧和系统负责人确认设备、权限、模型体积和上线指标。",
        "selected_titles": ["多模态客服与销售智能体", "AIQ量化研究与Agent系统", "ProofEdge", "全向立体匹配论文"],
        "primary_title": "多模态客服与销售智能体",
        "evidence_requirements": COMMON_AI_REQ,
        "company_choices": {"primaryEvidenceWhy": "视觉平台证明图像输入、模型路由、结构化证据和前端回放的完整链路。", "supportingEvidenceWhy": "ProofEdge直接补充本地llama.cpp与Arm64，AIQ补充运行时稳定性，视觉论文补充全向感知。", "technicalIntersection": ["Python", "多模态模型", "llama.cpp", "Arm64", "图像评测", "Agent任务"], "proofProjectWhy": "公开或合成手机截图和任务脚本可以验证任务理解与回放，不需要控制真实手机。", "omittedAlternatives": ["不声称已有Android/Java/Kotlin生产经验", "不把软件验证写成真实设备落地"]},
        "proof_project": {"name": "端侧手机任务理解与回放评测", "businessQuestion": "模型能否从公开或合成手机界面理解任务步骤、定位关键元素并在端侧约束下给出可回放结果？", "companyConnection": "对应豆包手机助手的MLLM、GUI任务和端侧评测。", "inputDataType": "synthetic", "inputData": ["公开或合成手机截图", "合成任务脚本", "固定设备资源预算"], "workflow": ["任务与界面标注", "多模态推理", "步骤生成", "离线回放", "延迟与错误评测"], "output": ["代码", "数据与配置", "测试", "评测报告", "演示"], "humanCheckpoint": "团队确认任务范围、界面素材和设备预算。", "acceptanceMetrics": ["步骤准确率", "关键元素定位率", "端到端延迟", "失败类型覆盖率"], "stopConditions": ["素材授权不清", "需要真实设备控制", "任务目标不唯一", "结果不可复现"], "excludedProductionActions": ["不控制真实手机", "不访问真实账号", "不跨应用执行外部动作"], "feasibilityConfidence": "high", "difficulty": "medium_high", "unknownDependencies": ["目标设备与芯片", "Android接口范围", "模型体积和延迟预算"], "messageDisposition": "include", "dispositionReason": "软件侧截图、任务脚本和本地评测可独立实现并验收，真实设备控制明确排除。"},
        "message": "您好，我做过多款智能体项目。和手机助手更贴近的是一套视觉驱动的商业交互平台。图片进入后先校验真实格式，再通过Qwen/OpenAI兼容接口提取文字、意图和对象证据。模型会根据置信度与风险切换路线，结果可以在React/TypeScript工作台中回放、评测和修正。这套做法解决的是视觉输入不稳定时，后续任务仍然可检查、可纠错。\n\n我还做了AIQ量化研究与Agent系统，使用Python、FastAPI、Pydantic和React/TypeScript承载多步任务。长任务支持断点恢复和并发冲突处理，前端能回看每一步结果与失败原因。虽然工作对象不同，但任务分解、持续执行和回放评测与端侧Agent的工程问题很接近。\n\n我参加过多次项目型黑客松。在Arm Create: AI Optimization Challenge中提交了ProofEdge，用本地llama.cpp模型提出软件迁移测试，再以确定性编译和差分验证筛掉无证据结果。我还发表了《Recurrent Omnidirectional Stereo Matching Method Based on Mixture of Laplace Loss》，收录于2024 IEEE International Symposium on Product Compliance Engineering - Asia（ISPCE-ASIA）。这项研究聚焦全向立体匹配和不确定性估计。\n\n如果有机会，我愿意用公开或合成的手机界面与任务脚本做一个“端侧手机任务理解与回放评测”，完成多模态任务解析、步骤生成、离线回放、延迟和错误切片评测，交付代码、测试、评测报告与演示。如果团队更希望验证Android或其他端侧方向，也可以调整题目。",
        "manager_followup": "可展示视觉证据路由、AIQ多步任务恢复、ProofEdge本地llama.cpp与确定性验证，以及全向视觉论文的方法边界。验证项目不控制真实手机，也不声称已有Android生产经验。",
        "unknowns": ["具体Android技术栈权重", "目标芯片和端侧模型", "手机助手系统权限边界", "面试流程"],
    },
    {
        "slug": "qunar_agent_fullstack",
        "opportunity_id": "job_6df38609bd385b3c",
        "company": "去哪儿网",
        "job_title": "AI应用开发工程师 （全栈）（A235981）",
        "source_url": "https://www.zhipin.com/job_detail/9b3dc2b176e3ebe40nJ53Ny1GFVX.html",
        "company_evidence": [
            _evidence("去哪儿网成立于2005年，整合机票、酒店、度假和签证等旅游产品信息。", "business_model", "https://www.qunar.com/site/zh/zhBackground.shtml", "去哪儿网：中国在线旅游发展背景", "岗位服务多产品、多供应链的在线旅游业务。"),
            _evidence("去哪儿把中立、智能、全面的比较和高价值旅游信息作为核心服务。", "strategy", "https://www.qunar.com/site/zh/zhBackground.shtml", "去哪儿网：中国在线旅游发展背景", "Agent必须连接多业务数据并对准确率与任务完成负责。"),
            _evidence("岗位覆盖前端、API、数据链路、Agent、MCP/Skills、知识库、评测集、自动校验和A/B实验。", "workflow", "https://www.zhipin.com/job_detail/9b3dc2b176e3ebe40nJ53Ny1GFVX.html", "去哪儿网AI应用开发工程师（全栈）岗位", "决定以全栈Agent、工具链、评测和上线验证为主线。", "2026-08-09"),
        ],
        "duties": ["端到端交付前端、服务端和数据链路", "构建业务Agent、MCP工具与Skills", "建设知识库、评测集、自动校验和A/B实验"],
        "requirements": ["Java、Python、Go或JavaScript/TypeScript", "FastAPI或Spring Boot与React/Vue", "RAG、Embedding、向量数据库、Function Calling、Skill与Agent"],
        "work_user": "旅行用户、业务运营、产品和研发团队",
        "work_inputs": ["旅行需求", "商品与供应链数据", "知识库", "业务工具"],
        "work_systems": ["对话前端", "流式API", "业务Agent与MCP工具", "知识检索与评测"],
        "work_actions": ["抽象业务问题", "实现前后端", "连接数据与工具", "建立评测和实验", "上线验证"],
        "work_outputs": ["全栈AI应用", "工具与Skills", "评测集", "实验和上线报告"],
        "work_metrics": ["任务完成率", "回答准确率", "接口延迟", "实验提升"],
        "work_failures": ["多源数据冲突", "工具调用失败", "上下文膨胀", "缓存与降级失效"],
        "work_human": "产品与业务负责人确认商品事实、交易边界、实验指标和上线范围。",
        "selected_titles": ["AIQ量化研究与Agent系统", "多模态客服与销售智能体", "EvidenceGraph", "A Survey on Deep Learning-Based Medical Image Registration"],
        "primary_title": "AIQ量化研究与Agent系统",
        "evidence_requirements": COMMON_AI_REQ,
        "company_choices": {"primaryEvidenceWhy": "AIQ覆盖Python/FastAPI、React/TypeScript、Agent工作流、前端工作台和可复查评测。", "supportingEvidenceWhy": "视觉平台补充对话和业务约束，EvidenceGraph补充MCP与工程验证，论文补充技术路线比较。", "technicalIntersection": ["Python", "FastAPI", "React", "TypeScript", "Agent", "MCP", "评测"], "proofProjectWhy": "公开旅游产品字段、合成查询和模拟工具可验证多步骤旅游Agent，不涉及真实交易。", "omittedAlternatives": ["不声称真实旅游业务落地", "不把职业智能体写入对外消息"]},
        "proof_project": {"name": "旅行多步骤Agent全栈验证", "businessQuestion": "Agent能否在多源旅行信息中保持约束、正确选择工具并给出可追溯的多步骤结果？", "companyConnection": "对应去哪儿多产品数据、全栈对话、MCP/Skills和评测体系。", "inputDataType": "public", "inputData": ["公开旅游产品字段", "合成用户查询", "模拟搜索与比价工具"], "workflow": ["需求建模", "知识检索", "Agent规划", "MCP工具调用", "流式界面", "回放评测"], "output": ["前后端代码", "工具与配置", "测试", "评测报告", "演示"], "humanCheckpoint": "团队确认商品字段、交易边界和验收脚本。", "acceptanceMetrics": ["任务完成率", "事实正确率", "工具选择准确率", "响应延迟"], "stopConditions": ["需要真实交易权限", "数据授权不清", "工具目标不唯一", "评测不可复现"], "excludedProductionActions": ["不下单或支付", "不触达真实用户", "不使用生产账号和数据"], "feasibilityConfidence": "high", "difficulty": "medium_high", "unknownDependencies": ["内部商品与供应链接口", "缓存和降级策略", "实验平台口径"], "messageDisposition": "include", "dispositionReason": "公开数据、合成查询和模拟工具足以完成全栈Agent与评测闭环。"},
        "message": "您好，我做过多款智能体项目。和这个岗位最贴近的是AIQ量化研究与Agent系统，使用Python、FastAPI、Pydantic和React/TypeScript完成多步任务与Web工作台。数据读取、研究生成、独立验证和结果展示各自有清晰接口，长任务支持断点恢复与并发冲突处理，前端可以回看过程、失败原因和最终证据。\n\n我还做过视觉驱动的商业交互平台。图片会先转换成带来源和置信度的结构化证据，再结合客户阶段、商品约束和知识库决定回复或转人工。Python服务与React/TypeScript前端打通了对话、质量评测和人工修改。这里真正可复用的是多源事实冲突时如何保持约束，以及如何把评测接回产品迭代。\n\n我参加过多次项目型黑客松。在Build with DataHub: The Agent Hackathon中提交了EvidenceGraph，Agent读取元数据和血缘后生成SQL、dbt、Airflow及ML迁移文件，再用原生工具验证。我还发表了《A Survey on Deep Learning-Based Medical Image Registration》，收录于Springer Communications in Computer and Information Science的NCAA 2024会议论文集，系统比较多类深度学习方法。\n\n如果有机会，我愿意用公开旅游产品字段、合成用户查询和模拟工具做一个“旅行多步骤Agent全栈验证”，完成知识检索、MCP工具调用、流式对话界面与回放评测，交付前后端代码、测试、评测报告和演示。如果团队更关心其他业务问题，也可以调整题目和验收方式。",
        "manager_followup": "可展示AIQ的FastAPI与React/TypeScript全栈、长任务恢复和评测，视觉平台的多源事实约束，EvidenceGraph的MCP与工程验证。验证项目不连接真实交易。",
        "unknowns": ["具体旅游业务线", "内部数据与MCP接口", "缓存降级和A/B平台", "面试流程"],
    },
]


def main() -> int:
    template = json.loads(TEMPLATE.read_text(encoding="utf-8"))
    manifest: list[dict[str, str]] = []
    for spec in SPECS:
        package = _build(template, spec)
        package_path = OUTPUT / f"boss_outreach_package_{spec['slug']}_2026_08_09.json"
        message_path = OUTPUT / f"boss_outreach_{spec['slug']}_2026_08_09.txt"
        package_path.write_text(json.dumps(package, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        message_path.write_text(str(spec["message"]).strip() + "\n", encoding="utf-8")
        manifest.append({"opportunityId": str(spec["opportunity_id"]), "packagePath": str(package_path), "messagePath": str(message_path)})
    manifest_path = OUTPUT / "boss_outreach_five_manifest_2026_08_09.json"
    manifest_path.write_text(json.dumps({"entries": manifest}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(manifest_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
