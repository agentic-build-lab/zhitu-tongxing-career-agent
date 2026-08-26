from __future__ import annotations

from collections import defaultdict
from dataclasses import asdict
from hashlib import sha256
import re

from .career_analysis import infer_employment_type
from .career_models import CandidateProfile, JobOpportunity, JobRequirement
from .career_search_plan import (
    AUTOMATION_SEARCH_DIRECTIONS,
    opportunity_matches_direction,
    search_direction_by_id,
)
from .career_store import CareerRepository
from .candidate_evidence import CandidateEvidenceService
from .candidate_evidence_maturity import (
    CONFIRMED_CLAIM_EVIDENCE_MATURITY,
    DEMONSTRATED_PROJECT_EVIDENCE_MATURITY,
    PROFILE_DECLARATION_EVIDENCE_MATURITY,
    VERIFIABLE_RESULT_EVIDENCE_MATURITY,
)
from .requirement_skill_groups import (
    alternative_group_label,
    find_alternative_skill_groups,
)
from .opportunity_assessment_refresh import (
    CURRENT_OPPORTUNITY_STATUSES,
    OpportunityAssessmentRefreshService,
)


SKILL_CATALOG: dict[str, dict[str, object]] = {
    "Python": {"aliases": ("python",), "learnability": "quick", "focus": "语法、数据处理、接口调用和一个可运行项目"},
    "C++": {"aliases": ("c++", "cpp"), "learnability": "medium", "focus": "现代C++、STL、内存与并发、工程构建"},
    "C#": {"aliases": ("c#", "csharp", ".net"), "learnability": "medium", "focus": "C#语法、.NET、异步编程和接口开发"},
    "Go": {"aliases": ("golang", "go语言", "go"), "learnability": "medium", "focus": "语法、并发、网络服务和一个可部署后端项目"},
    "Java": {"aliases": ("java",), "learnability": "medium", "focus": "核心语法、集合并发、Spring Boot和接口开发"},
    "SQL": {"aliases": ("sql", "mysql", "postgresql"), "learnability": "quick", "focus": "查询、连接、索引、事务和真实数据分析"},
    "Linux": {"aliases": ("linux",), "learnability": "quick", "focus": "命令行、进程网络、日志定位和部署"},
    "Git": {"aliases": ("git",), "learnability": "quick", "focus": "分支、合并、回滚和协作工作流"},
    "Docker": {"aliases": ("docker", "容器化"), "learnability": "quick", "focus": "镜像、容器、Compose和项目容器化部署"},
    "Kubernetes": {"aliases": ("kubernetes", "k8s"), "learnability": "medium", "focus": "Pod、Deployment、Service、配置与基础排障"},
    "PyTorch": {"aliases": ("pytorch",), "learnability": "medium", "focus": "张量、训练循环、数据集、调参与模型部署"},
    "TensorFlow": {"aliases": ("tensorflow",), "learnability": "medium", "focus": "模型构建、训练、评估与部署基础"},
    "Scikit-learn": {"aliases": ("scikit-learn", "sklearn"), "learnability": "medium", "focus": "数据预处理、传统机器学习建模、评估与可复现实验"},
    "机器学习": {"aliases": ("机器学习", "machine learning"), "learnability": "medium", "focus": "监督学习、特征工程、评估指标和完整项目"},
    "深度学习": {"aliases": ("深度学习", "deep learning"), "learnability": "medium", "focus": "神经网络基础、训练调优和典型模型"},
    "大语言模型": {"aliases": ("大模型", "llm", "语言模型"), "learnability": "medium", "focus": "Prompt、RAG、微调、评测、推理成本与安全"},
    "RAG": {"aliases": ("rag", "检索增强"), "learnability": "quick", "focus": "切分、向量检索、重排、引用和评测"},
    "Agent": {"aliases": ("agent", "智能体"), "learnability": "quick", "focus": "任务规划、工具调用、状态机、记忆与评测"},
    "Agent框架": {"aliases": ("langchain", "langgraph", "llamaindex", "autogen", "dify", "semantic kernel", "spring ai", "agentscope"), "learnability": "quick", "focus": "用一个主流框架实现状态、工具调用、持久化与人工审批"},
    "FastAPI": {"aliases": ("fastapi", "flask", "django"), "learnability": "quick", "focus": "类型化REST接口、异步请求、鉴权、测试和自动OpenAPI文档"},
    "MCP": {"aliases": ("mcp", "model context protocol", "模型上下文协议"), "learnability": "quick", "focus": "工具Schema、资源、stdio/HTTP传输、权限与审计"},
    "API集成": {"aliases": ("restful", "rest api", "api集成", "grpc", "http2", "function calling", "工具调用"), "learnability": "quick", "focus": "接口Schema、鉴权、错误处理、幂等、重试和可观测性"},
    "向量数据库": {"aliases": ("向量数据库", "milvus", "qdrant", "faiss", "chroma", "pgvector"), "learnability": "quick", "focus": "索引、检索、元数据过滤、持久化和召回评测"},
    "Redis": {"aliases": ("redis",), "learnability": "quick", "focus": "缓存、过期、队列、分布式锁和会话状态"},
    "Python异步": {"aliases": ("asyncio", "异步编程", "io多路复用"), "learnability": "quick", "focus": "async/await、并发限制、超时取消和任务队列"},
    "CI/CD": {"aliases": ("ci/cd", "持续集成", "持续部署"), "learnability": "quick", "focus": "自动测试、构建、质量门、制品与部署流水线"},
    "LLM评测": {"aliases": ("agent evaluation", "llm评测", "agent评测", "评估体系", "evaluation pipeline"), "learnability": "medium", "focus": "基准集、任务成功率、事实性、延迟、成本和回归门"},
    "模型微调": {"aliases": ("lora", "sft", "rlhf", "后训练", "模型微调"), "learnability": "medium", "focus": "数据构造、LoRA/SFT流程、训练评估与部署边界"},
    "LLM推理部署": {"aliases": ("vllm", "tgi", "tensorrt-llm", "triton inference server", "ollama"), "learnability": "medium", "focus": "模型服务、批处理、显存、吞吐、TTFT与监控"},
    "计算机视觉": {"aliases": ("计算机视觉", "机器视觉", "computer vision", "opencv"), "learnability": "medium", "focus": "OpenCV、检测分类、数据标注和部署"},
    "ROS": {"aliases": ("ros", "ros2"), "learnability": "medium", "focus": "节点、话题、服务、TF、Gazebo和机器人小项目"},
    "PLC": {"aliases": ("plc", "西门子", "博图"), "learnability": "medium", "focus": "梯形图、I/O、通信、HMI和现场调试"},
    "MATLAB/Simulink": {"aliases": ("matlab", "simulink"), "learnability": "quick", "focus": "建模、控制仿真、参数分析和结果可视化"},
    "自动控制": {"aliases": ("自动控制", "控制理论", "控制算法"), "learnability": "medium", "focus": "经典控制、状态空间、PID及仿真验证"},
    "运动控制": {"aliases": ("运动控制", "伺服控制"), "learnability": "medium", "focus": "伺服系统、轨迹规划、实时控制和调参"},
    "嵌入式": {"aliases": ("嵌入式", "单片机", "stm32"), "learnability": "medium", "focus": "C/C++、外设、RTOS、通信和板级项目"},
    "CAN": {"aliases": ("can总线", "can bus", "can协议"), "learnability": "quick", "focus": "帧结构、DBC、抓包分析和设备通信"},
    "数字孪生": {"aliases": ("数字孪生",), "learnability": "medium", "focus": "系统建模、数据映射、仿真联动和可视化"},
    "电力行业基础": {
        "aliases": (
            "电力行业",
            "电力业务",
            "电力系统",
            "电网业务",
            "电气装备",
            "抽水蓄能",
        ),
        "learnability": "medium",
        "focus": (
            "电力生产与运维流程、设备与业务数据、调度和安全边界，"
            "以及智能体可辅助和必须人工决策的场景划分"
        ),
        "context_markers": (
            "岗位职责",
            "任职要求",
            "负责",
            "要求",
            "熟悉",
            "掌握",
            "具备",
            "业务需求",
            "行业经验",
            "相关专业",
        ),
    },
    "自动化测试": {"aliases": ("自动化测试", "测试开发"), "learnability": "quick", "focus": "pytest、接口测试、UI自动化、稳定性和报告"},
    "数据分析": {"aliases": ("数据分析", "pandas", "numpy"), "learnability": "quick", "focus": "清洗、分析、可视化、指标体系和业务结论"},
    "量化研究": {"aliases": ("量化研究", "量化策略", "回测"), "learnability": "medium", "focus": "数据处理、因子、回测、风险控制和样本外验证"},
}

RESPONSIBILITY_MARKERS = (
    "负责", "参与", "主导", "推动", "承担", "完成", "设计", "开发",
    "搭建", "建设", "维护", "优化", "研究", "支持", "推进", "协同",
    "落地", "实现", "解决",
)
PREFERRED_MARKERS = ("优先", "加分", "最好", "者优", "bonus")
REQUIRED_MARKERS = ("必须", "要求", "熟悉", "掌握", "具备", "能够", "至少", "以上")

RESPONSIBILITY_THEME_CATALOG: dict[str, tuple[str, ...]] = {
    "Agent系统设计与工作流编排": (
        "agent",
        "智能体",
        "多智能体",
        "工作流",
        "workflow",
        "工具调用",
        "tool calling",
        "任务编排",
    ),
    "RAG与企业知识库建设": (
        "rag",
        "检索增强",
        "知识库",
        "向量检索",
        "知识工程",
        "embedding",
        "召回",
        "重排",
    ),
    "大模型接入、微调与推理": (
        "大模型",
        "llm",
        "语言模型",
        "prompt",
        "提示词",
        "微调",
        "lora",
        "sft",
        "模型推理",
        "vllm",
    ),
    "模型与Agent评测优化": (
        "评测",
        "评估体系",
        "基准集",
        "benchmark",
        "回归集",
        "效果优化",
        "质量评估",
    ),
    "后端服务与API集成": (
        "后端",
        "api",
        "接口",
        "fastapi",
        "微服务",
        "服务开发",
        "系统集成",
        "第三方系统",
    ),
    "生产部署、运维与可观测性": (
        "部署",
        "docker",
        "kubernetes",
        "k8s",
        "容器化",
        "运维",
        "日志",
        "监控",
        "可观测",
        "排障",
        "故障",
        "稳定性",
        "安全性",
        "可靠性",
        "高可用",
        "容错",
        "降级",
        "安全审计",
        "权限控制",
        "幂等",
        "性能优化",
        "容灾",
    ),
    "数据处理与质量治理": (
        "数据处理",
        "数据清洗",
        "数据分析",
        "数据标注",
        "数据闭环",
        "数据质量",
        "数据治理",
        "etl",
        "语料",
    ),
    "业务需求分析与解决方案设计": (
        "需求分析",
        "业务调研",
        "业务场景",
        "场景落地",
        "方案设计",
        "解决方案",
        "流程改造",
        "数字化",
        "智能化转型",
    ),
    "项目交付与客户协作": (
        "项目交付",
        "客户交付",
        "客户需求",
        "售前",
        "实施",
        "客户培训",
        "项目管理",
        "项目按期交付",
        "按期交付",
        "协调资源",
        "项目节点",
        "驻场",
        "现场支持",
    ),
    "跨团队协作与技术支持": (
        "跨团队",
        "跨部门",
        "协同",
        "团队协作",
        "技术支持",
        "技术文档",
        "沟通协调",
    ),
    "自动化控制与机器人系统": (
        "机器人",
        "ros",
        "自动控制",
        "控制算法",
        "运动控制",
        "plc",
        "工业自动化",
        "机器视觉",
    ),
    "技术研究与原型验证": (
        "技术研究",
        "技术调研",
        "技术预研",
        "原型验证",
        "概念验证",
        "poc",
        "论文",
        "前沿技术",
    ),
}
RESPONSIBILITY_THEME_CODES: dict[str, str] = {
    "Agent系统设计与工作流编排": "agent_workflow_engineering",
    "RAG与企业知识库建设": "rag_knowledge_engineering",
    "大模型接入、微调与推理": "model_adaptation_inference",
    "模型与Agent评测优化": "evaluation_quality_iteration",
    "后端服务与API集成": "api_system_integration",
    "生产部署、运维与可观测性": "engineering_reliability_delivery",
    "数据处理与质量治理": "data_quality_engineering",
    "业务需求分析与解决方案设计": "business_solution_design",
    "项目交付与客户协作": "customer_project_delivery",
    "跨团队协作与技术支持": "cross_team_technical_support",
    "自动化控制与机器人系统": "robotics_automation",
    "技术研究与原型验证": "technology_research_validation",
}
RESPONSIBILITY_TAXONOMY_VERSION = "candidate_responsibility_themes_v2"
QUALIFICATION_SECTION_PREFIXES = (
    "任职要求",
    "任职资格",
    "职位要求",
    "岗位要求",
    "资格要求",
    "加分项",
    "优先条件",
)
QUALIFICATION_LEADING_MARKERS = (
    "熟悉",
    "掌握",
    "具备",
    "精通",
    "了解",
    "本科",
    "硕士",
    "博士",
    "大专",
    "至少",
    "要求",
    "有",
)
QUALIFICATION_SIGNAL_MARKERS = (
    "熟悉",
    "掌握",
    "具备",
    "精通",
    "了解",
    "学历",
    "本科",
    "硕士",
    "博士",
    "大专",
    "专业",
    "经验",
    "经历",
    "优先",
    "加分",
)
RESPONSIBILITY_STRONG_ACTION_MARKERS = (
    "负责",
    "参与",
    "主导",
    "推动",
    "承担",
    "完成",
    "搭建",
    "建设",
    "维护",
    "优化",
    "推进",
    "落地",
    "实现",
    "解决",
)

# Explicit qualifications that are common in operator/AI-transformation roles but
# are not reliably represented by a named technology or a numeric experience range.
# Keep these patterns narrow: company introductions must not become candidate gates.
GENERAL_QUALIFICATION_CATALOG: tuple[
    tuple[str, str, str, str, tuple[str, ...]], ...
] = (
    (
        "other",
        "出生年份要求",
        "constraint",
        "required",
        (r"(?:19|20)\d{2}\s*年?(?:以后|之后|后)出生", r"出生.{0,12}(?:19|20)\d{2}"),
    ),
    (
        "skill",
        "AI工具实操",
        "quick",
        "required",
        (r"(?:真实|实际|深度)?使用过.{0,12}(?:ai|人工智能).{0,8}工具",),
    ),
    (
        "skill",
        "编码能力",
        "medium",
        "required",
        (r"(?:编码|编程|写代码).{0,10}(?:能力|基础)", r"具备.{0,10}(?:编码|编程)能力"),
    ),
    (
        "other",
        "问题拆解与逻辑表达",
        "medium",
        "required",
        (r"(?:拆解|分解).{0,10}(?:复杂)?问题", r"(?:逻辑|结构化).{0,10}(?:能力|思维|表达)"),
    ),
    (
        "experience",
        "项目经历",
        "constraint",
        "required",
        (r"项目(?:经验|经历)",),
    ),
    (
        "other",
        "理工科背景",
        "constraint",
        "preferred",
        (r"理工科.{0,8}(?:优先|背景)",),
    ),
)


def _normalize_text(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip()


def _sentences(text: str) -> list[str]:
    normalized = text.replace("\r", "\n")
    parts = re.split(r"[\n。；;]+|(?=\d+[、.])", normalized)
    return list(dict.fromkeys(_normalize_text(item).strip("-•· ") for item in parts if _normalize_text(item)))


def _importance(text: str) -> str:
    lowered = text.casefold()
    if any(marker in lowered for marker in PREFERRED_MARKERS):
        return "preferred"
    if any(marker in lowered for marker in REQUIRED_MARKERS):
        return "required"
    return "unknown"


def _alias_matches(alias: str, text: str) -> bool:
    normalized = alias.casefold()
    target = text.casefold()
    if normalized.isascii() and normalized.isalnum() and len(normalized) <= 3:
        return re.search(
            rf"(?<![a-z0-9]){re.escape(normalized)}(?![a-z0-9])",
            target,
        ) is not None
    return normalized in target


def responsibility_theme_names(text: str) -> list[str]:
    return [
        theme
        for theme, aliases in RESPONSIBILITY_THEME_CATALOG.items()
        if any(_alias_matches(alias, text) for alias in aliases)
    ]


def _responsibility_theme_names(text: str) -> list[str]:
    """Compatibility wrapper for existing internal callers."""

    return responsibility_theme_names(text)


def _strip_list_prefix(text: str) -> str:
    return re.sub(
        r"^\s*(?:[-•·]|(?:\d+|[一二三四五六七八九十]+)[、.)）])\s*",
        "",
        text,
    ).strip()


def _is_qualification_like(text: str) -> bool:
    normalized = _strip_list_prefix(_normalize_text(text))
    section_text = re.sub(r"^[【\[]?[^】\]]+[】\]]\s*", "", normalized)
    if section_text.startswith(QUALIFICATION_SECTION_PREFIXES):
        return True
    has_strong_action = any(
        marker in section_text
        for marker in RESPONSIBILITY_STRONG_ACTION_MARKERS
    )
    if has_strong_action:
        return False
    if section_text.startswith(QUALIFICATION_LEADING_MARKERS):
        return True
    return any(
        marker in section_text
        for marker in QUALIFICATION_SIGNAL_MARKERS
    )


def _requirement_id(
    opportunity_id: str,
    category: str,
    canonical: str,
    text: str,
    *,
    source_kind: str = "jd",
) -> str:
    parts = [opportunity_id, category, canonical, text]
    if source_kind != "jd":
        parts.append(source_kind)
    material = "|".join(parts)
    return f"requirement_{sha256(material.encode('utf-8')).hexdigest()[:20]}"


def extract_job_requirements(
    opportunity: JobOpportunity,
    *,
    source_text: str = "",
    source_kind: str = "jd",
) -> list[JobRequirement]:
    if source_kind not in {"jd", "hr_chat"}:
        raise ValueError("岗位要求提取来源无效")
    jd_text = source_text.strip() if source_text.strip() else opportunity.jd_text.strip()
    if not jd_text:
        return []
    sentences = _sentences(jd_text)
    results: list[JobRequirement] = []

    def add(
        category: str,
        canonical: str,
        text: str,
        *,
        importance: str = "unknown",
        learnability: str = "unknown",
        confidence: int = 85,
    ) -> None:
        normalized = _normalize_text(text)[:600]
        if not normalized:
            return
        item = JobRequirement(
            requirement_id=_requirement_id(
                opportunity.opportunity_id,
                category,
                canonical,
                normalized,
                source_kind=source_kind,
            ),
            opportunity_id=opportunity.opportunity_id,
            category=category,
            canonical_name=canonical[:120],
            requirement_text=normalized,
            importance=importance,
            learnability=learnability,
            source_kind=source_kind,
            confidence=min(100, confidence + (3 if source_kind == "hr_chat" else 0)),
        )
        if item.requirement_id not in {existing.requirement_id for existing in results}:
            results.append(item)

    lowered_jd = jd_text.casefold()
    for canonical, metadata in SKILL_CATALOG.items():
        aliases = tuple(str(item).casefold() for item in metadata["aliases"])
        if not any(_alias_matches(alias, lowered_jd) for alias in aliases):
            continue
        candidates = [
            sentence for sentence in sentences
            if any(_alias_matches(alias, sentence) for alias in aliases)
        ]
        context_markers = tuple(
            str(item).casefold()
            for item in metadata.get("context_markers", ())
        )
        if context_markers:
            candidates = [
                sentence
                for sentence in candidates
                if any(
                    marker in sentence.casefold()
                    for marker in context_markers
                )
            ]
            if not candidates:
                continue
        evidence = next(
            (sentence for sentence in candidates if _importance(sentence) == "required"),
            next(
                (sentence for sentence in candidates if _importance(sentence) == "preferred"),
                candidates[0] if candidates else canonical,
            ),
        )
        add(
            "skill",
            canonical,
            evidence,
            importance=_importance(evidence),
            learnability=str(metadata["learnability"]),
            confidence=92,
        )

    for sentence in sentences:
        lowered = sentence.casefold()
        if (
            any(marker in sentence for marker in RESPONSIBILITY_MARKERS)
            and not _is_qualification_like(sentence)
        ):
            add(
                "responsibility",
                sentence[:80],
                sentence,
                importance="required" if "负责" in sentence else "unknown",
                learnability="unknown",
                confidence=88,
            )
        education_match = re.search(r"(大专|本科|硕士|博士)(?:及以上|以上)?", sentence)
        if education_match:
            add(
                "education",
                education_match.group(0),
                sentence,
                importance=_importance(sentence),
                learnability="constraint",
                confidence=95,
            )
        experience_match = re.search(r"(\d+)\s*(?:年|年以上).{0,20}(?:经验|经历)", sentence)
        if experience_match:
            add(
                "experience",
                f"{experience_match.group(1)}年经验",
                sentence,
                importance=_importance(sentence),
                learnability="constraint",
                confidence=95,
            )
        if re.search(r"英语|cet[- ]?[46]|雅思|托福|英文", lowered):
            add("language", "英语", sentence, importance=_importance(sentence), learnability="medium", confidence=90)
        if re.search(r"证书|认证|资格证", sentence):
            add("certificate", sentence[:80], sentence, importance=_importance(sentence), learnability="medium", confidence=85)
        if re.search(r"出差|驻场|倒班|夜班|加班", sentence):
            add("work_condition", sentence[:80], sentence, importance="required", learnability="constraint", confidence=90)

        for category, canonical, learnability, default_importance, patterns in (
            GENERAL_QUALIFICATION_CATALOG
        ):
            if not any(re.search(pattern, lowered) for pattern in patterns):
                continue
            add(
                category,
                canonical,
                sentence,
                importance=(
                    _importance(sentence)
                    if _importance(sentence) != "unknown"
                    else default_importance
                ),
                learnability=learnability,
                confidence=92,
            )

    return results[:80]


class JobRequirementLedgerService:
    def __init__(self, repository: CareerRepository) -> None:
        self.repository = repository

    def sync_opportunity(self, opportunity_id: str) -> dict[str, object]:
        opportunity = self.repository.get_opportunity(opportunity_id)
        if opportunity is None:
            raise ValueError("岗位不存在")
        requirements = extract_job_requirements(opportunity)
        self.repository.replace_job_requirements(
            opportunity_id,
            requirements,
            source_kind="jd",
        )
        responsibilities = [
            item.requirement_text
            for item in requirements
            if item.category == "responsibility"
        ]
        if responsibilities:
            opportunity.role_responsibilities = "\n".join(responsibilities[:20])
            self.repository.upsert_opportunity(opportunity)
        assessment = OpportunityAssessmentRefreshService(
            self.repository
        ).refresh(opportunity_id)
        return {
            "opportunityId": opportunity_id,
            "companyName": opportunity.company_name,
            "jobTitle": opportunity.job_title,
            "jdCharacters": len(opportunity.jd_text),
            "requirementCount": len(requirements),
            "categoryCounts": _category_counts(requirements),
            "requirements": [asdict(item) for item in requirements],
            "assessment": assessment,
        }

    def record_hr_message(
        self,
        opportunity_id: str,
        message_text: str,
    ) -> dict[str, object]:
        opportunity = self.repository.get_opportunity(opportunity_id)
        if opportunity is None:
            raise ValueError("岗位不存在")
        raw_message = message_text.strip()
        normalized = _normalize_text(raw_message)
        if not normalized:
            raise ValueError("HR消息不能为空")
        if len(raw_message) > 20_000:
            raise ValueError("单次HR消息不能超过20000个字符")
        extracted = extract_job_requirements(
            opportunity,
            source_text=normalized,
            source_kind="hr_chat",
        )
        source_record = JobRequirement(
            requirement_id=_requirement_id(
                opportunity_id,
                "other",
                "HR补充原话",
                normalized,
                source_kind="hr_chat",
            ),
            opportunity_id=opportunity_id,
            category="other",
            canonical_name="HR补充原话",
            requirement_text=raw_message,
            importance=_importance(normalized),
            learnability="unknown",
            source_kind="hr_chat",
            confidence=100,
        )
        extracted.append(source_record)
        existing = [
            item
            for item in self.repository.list_job_requirements(opportunity_id)
            if item.source_kind == "hr_chat"
        ]
        merged = {
            item.requirement_id: item
            for item in [*existing, *extracted]
        }
        self.repository.replace_job_requirements(
            opportunity_id,
            list(merged.values()),
            source_kind="hr_chat",
        )
        assessment = OpportunityAssessmentRefreshService(
            self.repository
        ).refresh(opportunity_id)
        return {
            "opportunityId": opportunity_id,
            "companyName": opportunity.company_name,
            "jobTitle": opportunity.job_title,
            "messageFingerprint": sha256(normalized.encode("utf-8")).hexdigest(),
            "newRequirementCount": len(extracted),
            "totalHrRequirementCount": len(merged),
            "requirements": [asdict(item) for item in extracted],
            "assessment": assessment,
        }

    def sync_all(self) -> dict[str, object]:
        results = []
        for opportunity in self.repository.list_opportunities():
            if (
                opportunity.jd_text.strip()
                and opportunity.status in CURRENT_OPPORTUNITY_STATUSES
                and opportunity.data_quality_state != "stale"
            ):
                results.append(self.sync_opportunity(opportunity.opportunity_id))
        return {
            "syncedJobs": len(results),
            "requirementCount": sum(int(item["requirementCount"]) for item in results),
            "jobs": results,
        }

    def list(self, opportunity_id: str) -> list[dict[str, object]]:
        if self.repository.get_opportunity(opportunity_id) is None:
            raise ValueError("岗位不存在")
        return [asdict(item) for item in self.repository.list_job_requirements(opportunity_id)]

    def learning_gap_report(
        self,
        limit: int = 20,
        *,
        direction_id: str = "",
    ) -> dict[str, object]:
        profile = self.repository.load_profile()
        confirmed_evidence = CandidateEvidenceService(
            self.repository
        ).confirmed_snapshot(purpose="analysis")
        claim_text = " ".join(
            " ".join(
                (
                    str(item.get("statement", "")),
                    str(item.get("canonicalName", "")),
                    " ".join(map(str, item.get("skills", []))),
                    " ".join(map(str, item.get("technicalStack", []))),
                )
            )
            for item in confirmed_evidence.get("claims", [])
            if isinstance(item, dict)
        )
        profile_only_text = _profile_evidence_text(profile)
        profile_text = (profile_only_text + " " + claim_text).casefold()
        confirmed_claims = [
            item
            for item in confirmed_evidence.get("claims", [])
            if isinstance(item, dict)
        ]
        current_full_time_opportunities = {
            item.opportunity_id: item
            for item in self.repository.list_opportunities()
            if infer_employment_type(item) == "全职"
            and item.data_quality_state != "stale"
            and item.status.value not in {"rejected", "archived"}
        }
        requested_direction = direction_id.strip()
        if requested_direction and search_direction_by_id(requested_direction) is None:
            raise ValueError("求职方向不存在")
        opportunities = {
            identifier: item
            for identifier, item in current_full_time_opportunities.items()
            if not requested_direction
            or opportunity_matches_direction(item, requested_direction)
        }
        scores = self.repository.assessment_scores()
        requirements = self.repository.list_job_requirements()
        report = _market_gap_report(
            profile=profile,
            profile_text=profile_text,
            profile_only_text=profile_only_text,
            confirmed_claims=confirmed_claims,
            opportunities=opportunities,
            requirements=requirements,
            scores=scores,
            limit=limit,
        )
        report.update(
            {
            "profileId": profile.profile_id,
            "directionId": requested_direction,
            "direction": (
                search_direction_by_id(requested_direction).label
                if requested_direction
                else "全部求职方向"
            ),
            "excludedStaleOrClosedJobs": (
                len(self.repository.list_opportunities())
                - len(current_full_time_opportunities)
            ),
            }
        )
        if not requested_direction:
            direction_summaries = []
            for direction in AUTOMATION_SEARCH_DIRECTIONS:
                direction_opportunities = {
                    identifier: item
                    for identifier, item in current_full_time_opportunities.items()
                    if opportunity_matches_direction(item, direction.direction_id)
                }
                if not direction_opportunities:
                    continue
                direction_report = _market_gap_report(
                    profile=profile,
                    profile_text=profile_text,
                    profile_only_text=profile_only_text,
                    confirmed_claims=confirmed_claims,
                    opportunities=direction_opportunities,
                    requirements=requirements,
                    scores=scores,
                    limit=8,
                )
                top_gaps = [
                    *direction_report["recommendedNow"],
                    *direction_report["mediumTerm"],
                    *direction_report["longTerm"],
                ]
                top_gaps.sort(
                    key=lambda item: (
                        int(item["priorityScore"]),
                        int(item["jobCount"]),
                    ),
                    reverse=True,
                )
                direction_summaries.append(
                    {
                        "directionId": direction.direction_id,
                        "direction": direction.label,
                        "jobCount": direction_report["analyzedFullTimeJobs"],
                        "structuredJobCount": direction_report[
                            "jobsWithStructuredRequirements"
                        ],
                        "hrMessageCount": direction_report["hrMessageCount"],
                        "topSkills": top_gaps[:8],
                        "interviewFocus": [
                            {
                                "skill": item["skill"],
                                "jobCount": item["jobCount"],
                                "companyCount": item["companyCount"],
                                "questions": item["likelyInterviewQuestions"],
                            }
                            for item in top_gaps[:5]
                        ],
                        "hardConstraints": direction_report["hardConstraints"][:5],
                    }
                )
            report["directionSummaries"] = direction_summaries
        else:
            report["directionSummaries"] = []
        return report


def _market_gap_report(
    *,
    profile: CandidateProfile,
    profile_text: str,
    profile_only_text: str,
    confirmed_claims: list[dict[str, object]],
    opportunities: dict[str, JobOpportunity],
    requirements: list[JobRequirement],
    scores: dict[str, int],
    limit: int,
) -> dict[str, object]:
    buckets: dict[str, list[tuple[JobRequirement, JobOpportunity]]] = defaultdict(list)
    market_buckets: dict[
        str,
        list[tuple[JobRequirement, JobOpportunity]],
    ] = defaultdict(list)
    alternative_bucket_options: dict[str, tuple[str, ...]] = {}
    responsibility_buckets: dict[
        str,
        list[tuple[JobRequirement, JobOpportunity]],
    ] = defaultdict(list)
    responsibility_opportunity_ids: set[str] = set()
    responsibility_company_names: set[str] = set()
    responsibility_requirement_ids: set[str] = set()
    classified_responsibility_ids: set[str] = set()
    unclassified_responsibility_ids: set[str] = set()
    hard_constraints: list[dict[str, object]] = []
    structured_opportunity_ids: set[str] = set()
    hr_message_ids: set[str] = set()
    for requirement in requirements:
        opportunity = opportunities.get(requirement.opportunity_id)
        if opportunity is None:
            continue
        structured_opportunity_ids.add(opportunity.opportunity_id)
        if (
            requirement.source_kind == "hr_chat"
            and requirement.category == "other"
            and requirement.canonical_name == "HR补充原话"
        ):
            hr_message_ids.add(requirement.requirement_id)
        if requirement.category == "responsibility":
            if _is_qualification_like(requirement.requirement_text):
                continue
            responsibility_requirement_ids.add(requirement.requirement_id)
            responsibility_opportunity_ids.add(opportunity.opportunity_id)
            responsibility_company_names.add(opportunity.company_name)
            themes = _responsibility_theme_names(requirement.requirement_text)
            if not themes:
                unclassified_responsibility_ids.add(requirement.requirement_id)
            else:
                classified_responsibility_ids.add(requirement.requirement_id)
            for theme in themes:
                responsibility_buckets[theme].append(
                    (requirement, opportunity)
                )
        elif requirement.category == "skill":
            alternative_group = _alternative_skill_group(requirement)
            if alternative_group:
                bucket_name = alternative_group_label(alternative_group)
                alternative_bucket_options[bucket_name] = alternative_group
                market_buckets[bucket_name].append((requirement, opportunity))
                if any(
                    _profile_covers(option, profile_text)
                    for option in alternative_group
                ):
                    continue
                buckets[bucket_name].append((requirement, opportunity))
            else:
                market_buckets[requirement.canonical_name].append(
                    (requirement, opportunity)
                )
                if not _profile_covers(requirement.canonical_name, profile_text):
                    buckets[requirement.canonical_name].append(
                        (requirement, opportunity)
                    )
        elif requirement.category in {"education", "experience", "work_condition"}:
            if requirement.category == "education" and _education_satisfied(
                profile.education,
                requirement.canonical_name,
            ):
                continue
            hard_constraints.append(
                {
                    "category": requirement.category,
                    "requirement": requirement.requirement_text,
                    "company": opportunity.company_name,
                    "jobTitle": opportunity.job_title,
                    "opportunityId": opportunity.opportunity_id,
                }
            )

    structured_job_count = len(structured_opportunity_ids)
    structured_company_count = len(
        {
            opportunity.company_name
            for identifier, opportunity in opportunities.items()
            if identifier in structured_opportunity_ids
        }
    )
    skill_statistics = _build_skill_statistics(
        market_buckets=market_buckets,
        alternative_bucket_options=alternative_bucket_options,
        structured_job_count=structured_job_count,
        structured_company_count=structured_company_count,
        profile_only_text=profile_only_text,
        confirmed_claims=confirmed_claims,
    )
    responsibility_statistics = _build_responsibility_statistics(
        responsibility_buckets=responsibility_buckets,
        responsibility_job_count=len(responsibility_opportunity_ids),
        responsibility_company_count=len(responsibility_company_names),
    )
    skill_statistics_by_name = {
        str(item["skill"]): item for item in skill_statistics
    }
    gaps = []
    importance_scores = {"required": 100, "preferred": 65, "unknown": 45}
    for canonical, values in buckets.items():
        companies = sorted({opportunity.company_name for _, opportunity in values})
        opportunity_ids = sorted(
            {opportunity.opportunity_id for _, opportunity in values}
        )
        average_score = round(
            sum(scores.get(identifier, 50) for identifier in opportunity_ids)
            / max(1, len(opportunity_ids))
        )
        job_frequency_score = round(
            len(opportunity_ids) / max(1, structured_job_count) * 100
        )
        company_frequency_score = round(
            len(companies) / max(1, structured_company_count) * 100
        )
        importance_score = max(
            importance_scores.get(item.importance, 45) for item, _ in values
        )
        market_stat = skill_statistics_by_name.get(canonical, {})
        priority_score = int(
            market_stat.get(
                "personalLearningPriorityScore",
                round(
                    job_frequency_score * 0.4
                    + company_frequency_score * 0.2
                    + importance_score * 0.4
                ),
            )
        )
        alternative_options = alternative_bucket_options.get(canonical, ())
        metadata = SKILL_CATALOG.get(canonical, {})
        if alternative_options:
            learnability = _easiest_learnability(alternative_options)
            focus = (
                "从岗位允许的备选技能中选择一种完成可运行项目："
                + " / ".join(alternative_options)
            )
        else:
            learnability = str(values[0][0].learnability)
            focus = str(
                metadata.get("focus", "结合目标岗位JD完成一个可展示项目")
            )
        gaps.append(
            {
                "skill": canonical,
                "learnability": learnability,
                "priorityScore": min(100, priority_score),
                "jobCount": len(opportunity_ids),
                "companyCount": len(companies),
                "jobFrequencyScore": job_frequency_score,
                "companyFrequencyScore": company_frequency_score,
                "importanceScore": importance_score,
                "averageJobScore": average_score,
                "companies": companies[:8],
                "opportunityIds": opportunity_ids[:12],
                "learningFocus": focus,
                "evidence": list(
                    dict.fromkeys(item.requirement_text for item, _ in values)
                )[:5],
                "likelyInterviewQuestions": _likely_interview_questions(
                    canonical,
                    focus,
                ),
            }
        )
    gaps.sort(
        key=lambda item: (int(item["priorityScore"]), int(item["jobCount"])),
        reverse=True,
    )
    bounded = gaps[: max(1, min(limit, 100))]
    statistics_material = "|".join(
        (
            str(structured_job_count),
            str(structured_company_count),
            RESPONSIBILITY_TAXONOMY_VERSION,
            str(len(responsibility_requirement_ids)),
            str(len(classified_responsibility_ids)),
            *[
                ":".join(
                    (
                        str(item["skill"]),
                        str(item["jobCount"]),
                        str(item["companyCount"]),
                        str(item["marketImportanceScore"]),
                        str(item["personalLearningPriorityScore"]),
                        str(item["evidenceMaturityScore"]),
                    )
                )
                for item in skill_statistics
            ],
            *[
                ":".join(
                    (
                        str(item["themeCode"]),
                        str(item["theme"]),
                        str(item["jobCount"]),
                        str(item["companyCount"]),
                        str(item["marketImportanceScore"]),
                    )
                )
                for item in responsibility_statistics
            ],
        )
    )
    return {
        "analyzedFullTimeJobs": len(opportunities),
        "jobsWithStructuredRequirements": structured_job_count,
        "hrMessageCount": len(hr_message_ids),
        "statisticsMeta": {
            "schemaVersion": "1.0",
            "formulaVersion": "market_requirements_statistics_v2",
            "eligibleJobCount": len(opportunities),
            "structuredJobCount": structured_job_count,
            "companyCount": structured_company_count,
            "coveragePercent": round(
                structured_job_count / max(1, len(opportunities)) * 100
            ),
            "marketImportanceFormula": (
                "岗位频次55% + 公司频次15% + 要求强度30%"
            ),
            "learningPriorityFormula": (
                "市场重要度45% + 个人缺口25% + 证据不足15% + 学习效率15%"
            ),
            "evidenceScale": (
                "缺失0 / 画像声明35 / 已确认事实70 / 项目证据85 / 可核验结果100"
            ),
            "responsibilityTaxonomyVersion": RESPONSIBILITY_TAXONOMY_VERSION,
            "responsibilityJobCount": len(responsibility_opportunity_ids),
            "responsibilityCompanyCount": len(
                responsibility_company_names
            ),
            "totalResponsibilityCount": len(
                responsibility_requirement_ids
            ),
            "classifiedResponsibilityCount": len(
                classified_responsibility_ids
            ),
            "responsibilityCoveragePercent": round(
                len(classified_responsibility_ids)
                / max(1, len(responsibility_requirement_ids))
                * 100
            ),
            "unclassifiedResponsibilityCount": len(
                unclassified_responsibility_ids
            ),
            "fingerprint": sha256(
                statistics_material.encode("utf-8")
            ).hexdigest(),
        },
        "skillStatistics": skill_statistics,
        "responsibilityStatistics": responsibility_statistics,
        "recommendedNow": [
            item for item in bounded if item["learnability"] == "quick"
        ],
        "mediumTerm": [
            item for item in bounded if item["learnability"] == "medium"
        ],
        "longTerm": [
            item
            for item in bounded
            if item["learnability"] in {"long", "unknown"}
        ],
        "hardConstraints": hard_constraints[:20],
        "commonResponsibilities": responsibility_statistics,
        "dataWarning": (
            "结构化JD覆盖仍不足，建议优先补全岗位详情后再据此安排学习投入。"
            if len(opportunities) > 0
            and structured_job_count / len(opportunities) < 0.6
            else "结构化JD覆盖可用于阶段性学习排序。"
        ),
    }


def _build_responsibility_statistics(
    *,
    responsibility_buckets: dict[
        str,
        list[tuple[JobRequirement, JobOpportunity]],
    ],
    responsibility_job_count: int,
    responsibility_company_count: int,
) -> list[dict[str, object]]:
    importance_values = {"required": 100, "preferred": 65, "unknown": 45}
    taxonomy_order = {
        theme: index
        for index, theme in enumerate(RESPONSIBILITY_THEME_CATALOG)
    }
    statistics: list[dict[str, object]] = []
    for theme, values in responsibility_buckets.items():
        per_job: dict[str, list[JobRequirement]] = defaultdict(list)
        opportunity_by_id: dict[str, JobOpportunity] = {}
        for requirement, opportunity in values:
            per_job[opportunity.opportunity_id].append(requirement)
            opportunity_by_id[opportunity.opportunity_id] = opportunity
        opportunity_ids = sorted(per_job)
        companies = sorted(
            {
                opportunity_by_id[identifier].company_name
                for identifier in opportunity_ids
            }
        )
        job_frequency_score = round(
            len(opportunity_ids) / max(1, responsibility_job_count) * 100
        )
        company_frequency_score = round(
            len(companies)
            / max(1, responsibility_company_count)
            * 100
        )
        per_job_importance: list[int] = []
        jd_job_ids: set[str] = set()
        hr_job_ids: set[str] = set()
        for opportunity_id, job_requirements in per_job.items():
            per_job_importance.append(
                max(
                    (
                        importance_values.get(item.importance, 45)
                        for item in job_requirements
                    ),
                    default=45,
                )
            )
            if any(item.source_kind == "jd" for item in job_requirements):
                jd_job_ids.add(opportunity_id)
            if any(
                item.source_kind == "hr_chat"
                for item in job_requirements
            ):
                hr_job_ids.add(opportunity_id)
        average_importance_score = round(
            sum(per_job_importance) / max(1, len(per_job_importance))
        )
        market_importance_score = round(
            job_frequency_score * 0.55
            + company_frequency_score * 0.15
            + average_importance_score * 0.30
        )
        statistics.append(
            {
                "themeCode": RESPONSIBILITY_THEME_CODES[theme],
                "theme": theme,
                "jobCount": len(opportunity_ids),
                "companyCount": len(companies),
                "jdJobCount": len(jd_job_ids),
                "hrJobCount": len(hr_job_ids),
                "jobFrequencyScore": job_frequency_score,
                "companyFrequencyScore": company_frequency_score,
                "averageImportanceScore": average_importance_score,
                "marketImportanceScore": min(
                    100,
                    market_importance_score,
                ),
                "companies": companies[:8],
                "opportunityIds": opportunity_ids[:12],
                "evidence": list(
                    dict.fromkeys(
                        item.requirement_text
                        for item, _ in values
                    )
                )[:5],
            }
        )
    statistics.sort(
        key=lambda item: (
            -int(item["jobCount"]),
            -int(item["companyCount"]),
            taxonomy_order.get(str(item["theme"]), len(taxonomy_order)),
        )
    )
    return statistics


def _build_skill_statistics(
    *,
    market_buckets: dict[
        str,
        list[tuple[JobRequirement, JobOpportunity]],
    ],
    alternative_bucket_options: dict[str, tuple[str, ...]],
    structured_job_count: int,
    structured_company_count: int,
    profile_only_text: str,
    confirmed_claims: list[dict[str, object]],
) -> list[dict[str, object]]:
    importance_values = {"required": 100, "preferred": 65, "unknown": 45}
    learnability_values = {
        "quick": 100,
        "medium": 65,
        "long": 35,
        "constraint": 0,
        "unknown": 50,
    }
    statistics: list[dict[str, object]] = []
    for skill, values in market_buckets.items():
        options = alternative_bucket_options.get(skill, ())
        per_job: dict[str, list[JobRequirement]] = defaultdict(list)
        opportunity_by_id: dict[str, JobOpportunity] = {}
        for requirement, opportunity in values:
            per_job[opportunity.opportunity_id].append(requirement)
            opportunity_by_id[opportunity.opportunity_id] = opportunity
        opportunity_ids = sorted(per_job)
        companies = sorted(
            {
                opportunity_by_id[identifier].company_name
                for identifier in opportunity_ids
            }
        )
        job_frequency_score = round(
            len(opportunity_ids) / max(1, structured_job_count) * 100
        )
        company_frequency_score = round(
            len(companies) / max(1, structured_company_count) * 100
        )
        job_importance = []
        required_job_count = 0
        preferred_job_count = 0
        jd_job_ids: set[str] = set()
        hr_job_ids: set[str] = set()
        for opportunity_id, job_requirements in per_job.items():
            importance = max(
                (
                    importance_values.get(item.importance, 45)
                    for item in job_requirements
                ),
                default=45,
            )
            job_importance.append(importance)
            if importance >= 100:
                required_job_count += 1
            elif importance >= 65:
                preferred_job_count += 1
            if any(item.source_kind == "jd" for item in job_requirements):
                jd_job_ids.add(opportunity_id)
            if any(item.source_kind == "hr_chat" for item in job_requirements):
                hr_job_ids.add(opportunity_id)
        average_importance_score = round(
            sum(job_importance) / max(1, len(job_importance))
        )
        interview_likelihood_score = round(
            job_frequency_score * 0.55
            + average_importance_score * 0.45
        )
        market_importance_score = round(
            job_frequency_score * 0.55
            + company_frequency_score * 0.15
            + average_importance_score * 0.30
        )
        coverage_options = options or (skill,)
        profile_mentioned = any(
            _profile_covers(option, profile_only_text)
            for option in coverage_options
        )
        matching_claims = [
            claim
            for claim in confirmed_claims
            if any(
                _confirmed_claim_covers(option, claim)
                for option in coverage_options
            )
        ]
        if any(
            claim.get("metrics")
            and str(claim.get("sourceRef", "")).strip()
            for claim in matching_claims
        ):
            evidence_state = "verifiable_result"
            evidence_label = "已有可核验结果"
            evidence_maturity_score = VERIFIABLE_RESULT_EVIDENCE_MATURITY
        elif any(
            str(claim.get("evidenceType", "")) in {
                "project",
                "work",
                "publication",
            }
            and str(claim.get("sourceRef", "")).strip()
            for claim in matching_claims
        ):
            evidence_state = "demonstrated_project"
            evidence_label = "已有项目或研究证据"
            evidence_maturity_score = DEMONSTRATED_PROJECT_EVIDENCE_MATURITY
        elif matching_claims:
            evidence_state = "confirmed_claim"
            evidence_label = "已有确认事实"
            evidence_maturity_score = CONFIRMED_CLAIM_EVIDENCE_MATURITY
        elif profile_mentioned:
            evidence_state = "profile_mentioned"
            evidence_label = "仅画像声明，待补作品证据"
            evidence_maturity_score = PROFILE_DECLARATION_EVIDENCE_MATURITY
        else:
            evidence_state = "missing"
            evidence_label = "尚无候选人证据"
            evidence_maturity_score = 0
        gap_severity = {
            "missing": 100,
            "profile_mentioned": 55,
            "confirmed_claim": 25,
            "demonstrated_project": 15,
            "verifiable_result": 5,
        }[evidence_state]
        learnability = _easiest_learnability(options) if options else str(
            values[0][0].learnability
        )
        learnability_score = learnability_values.get(learnability, 50)
        personal_learning_priority = round(
            market_importance_score * 0.45
            + gap_severity * 0.25
            + (100 - evidence_maturity_score) * 0.15
            + learnability_score * 0.15
        )
        metadata = SKILL_CATALOG.get(skill, {})
        if options:
            learning_focus = (
                "从岗位允许的备选能力中选择一项形成可运行证据："
                + " / ".join(options)
            )
        else:
            learning_focus = str(
                metadata.get(
                    "focus",
                    "结合目标岗位完成一个可运行、可解释、可核验的项目",
                )
            )
        statistics.append(
            {
                "skillId": sha256(skill.casefold().encode("utf-8")).hexdigest()[:16],
                "skill": skill,
                "options": list(options),
                "jobCount": len(opportunity_ids),
                "companyCount": len(companies),
                "jdJobCount": len(jd_job_ids),
                "hrJobCount": len(hr_job_ids),
                "jobFrequencyScore": job_frequency_score,
                "companyFrequencyScore": company_frequency_score,
                "requiredJobCount": required_job_count,
                "preferredJobCount": preferred_job_count,
                "averageImportanceScore": average_importance_score,
                "interviewLikelihoodScore": interview_likelihood_score,
                "marketImportanceScore": min(100, market_importance_score),
                "personalLearningPriorityScore": min(
                    100,
                    personal_learning_priority,
                ),
                "candidateCoverageState": (
                    "covered"
                    if evidence_maturity_score
                    >= CONFIRMED_CLAIM_EVIDENCE_MATURITY
                    else (
                        "declared"
                        if evidence_state == "profile_mentioned"
                        else "gap"
                    )
                ),
                "evidenceState": evidence_state,
                "evidenceMaturityScore": evidence_maturity_score,
                "evidenceLabel": evidence_label,
                "confirmedClaimCount": len(matching_claims),
                "learnability": learnability,
                "learningFocus": learning_focus,
                "companies": companies[:8],
                "opportunityIds": opportunity_ids[:12],
                "requirementEvidence": list(
                    dict.fromkeys(
                        item.requirement_text
                        for item, _ in values
                    )
                )[:5],
            }
        )
    statistics.sort(
        key=lambda item: (
            int(item["marketImportanceScore"]),
            int(item["jobCount"]),
            int(item["personalLearningPriorityScore"]),
            str(item["skill"]),
        ),
        reverse=True,
    )
    return statistics


def _confirmed_claim_covers(
    canonical: str,
    claim: dict[str, object],
) -> bool:
    metadata = SKILL_CATALOG.get(canonical)
    aliases = (
        tuple(str(item).casefold() for item in metadata["aliases"])
        if metadata
        else (canonical.casefold(),)
    )
    values = [
        str(claim.get("statement", "")),
        str(claim.get("canonicalName", "")),
        *[
            str(item)
            for item in claim.get("skills", [])
            if isinstance(claim.get("skills", []), list)
        ],
        *[
            str(item)
            for item in claim.get("technicalStack", [])
            if isinstance(claim.get("technicalStack", []), list)
        ],
    ]
    text = " ".join(values).casefold()
    return any(_alias_matches(alias, text) for alias in aliases)


def _likely_interview_questions(canonical: str, learning_focus: str) -> list[str]:
    return [
        f"请用一个真实项目说明你如何使用{canonical}解决问题，并给出可核验结果。",
        f"{canonical}在“{learning_focus}”中有哪些关键原理和工程取舍？",
        f"如果{canonical}方案在生产或现场失败，你会如何定位、验证和回滚？",
    ]


def _category_counts(requirements: list[JobRequirement]) -> dict[str, int]:
    counts: dict[str, int] = defaultdict(int)
    for requirement in requirements:
        counts[requirement.category] += 1
    return dict(sorted(counts.items()))


def _profile_evidence_text(profile: CandidateProfile) -> str:
    return " ".join(
        (
            " ".join(profile.skills),
            profile.projects,
            profile.work_experience,
            profile.certificates,
            profile.capability_summary,
        )
    ).casefold()


def _profile_covers(canonical: str, profile_text: str) -> bool:
    metadata = SKILL_CATALOG.get(canonical)
    aliases = tuple(str(item).casefold() for item in metadata["aliases"]) if metadata else (canonical.casefold(),)
    return any(_alias_matches(alias, profile_text) for alias in aliases)


def candidate_text_covers_skill(canonical: str, candidate_text: str) -> bool:
    """Public coverage helper shared by learning and resume audits."""

    return _profile_covers(canonical, candidate_text.casefold())


def candidate_text_covers_responsibility_theme(
    theme: str,
    candidate_text: str,
) -> bool:
    aliases = RESPONSIBILITY_THEME_CATALOG.get(theme, (theme,))
    return any(_alias_matches(alias, candidate_text) for alias in aliases)


def _alternative_skill_group(
    requirement: JobRequirement,
) -> tuple[str, ...]:
    groups = find_alternative_skill_groups(
        requirement.requirement_text,
        {
            canonical: tuple(str(alias) for alias in metadata["aliases"])
            for canonical, metadata in SKILL_CATALOG.items()
        },
    )
    return next(
        (
            group
            for group in groups
            if requirement.canonical_name in group
        ),
        (),
    )


def _easiest_learnability(options: tuple[str, ...]) -> str:
    order = {"quick": 0, "medium": 1, "long": 2, "unknown": 3}
    values = [
        str(SKILL_CATALOG.get(option, {}).get("learnability", "unknown"))
        for option in options
    ]
    return min(values, key=lambda value: order.get(value, 3), default="unknown")


def _education_satisfied(profile_education: str, requirement_name: str) -> bool:
    levels = {"大专": 1, "本科": 2, "硕士": 3, "博士": 4}
    profile_level = max(
        (value for label, value in levels.items() if label in profile_education),
        default=0,
    )
    required_level = max(
        (value for label, value in levels.items() if label in requirement_name),
        default=0,
    )
    return bool(profile_level and required_level and profile_level >= required_level)


def education_requirement_satisfied(
    candidate_text: str,
    requirement_name: str,
) -> bool:
    return _education_satisfied(candidate_text, requirement_name)
