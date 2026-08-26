from __future__ import annotations

import argparse
from datetime import date, datetime, timezone
import json
from pathlib import Path
import sys
from typing import Any
from urllib.parse import urlsplit, urlunsplit


PROJECT_ROOT = Path(__file__).resolve().parents[1]
for source_root in (
    PROJECT_ROOT / "apps" / "desktop_reply_agent" / "src",
    PROJECT_ROOT / "packages" / "candidate_platform_plugins" / "src",
):
    source_root_text = str(source_root)
    if source_root_text not in sys.path:
        sys.path.insert(0, source_root_text)

from desktop_reply_agent.career_agent_gateway import CareerAgentGateway  # noqa: E402
from desktop_reply_agent.config import app_data_directory  # noqa: E402


OBSERVATION_DATE = date(2026, 7, 30)
ARCHIVE_CUTOFF = datetime(2026, 7, 15, tzinfo=timezone.utc)
PROTECTED_STATUSES = {
    "applied",
    "hr_chat",
    "written_test",
    "interview",
    "offer",
}
SEARCH_DIRECTION_ID = "vertical_agent_engineering"
SEARCH_DIRECTION = "AI Agent应用与传统行业智能化"


CURRENT_PUBLIC_JOBS: tuple[dict[str, str], ...] = (
    {
        "external_id": "CC000127620J40949474415",
        "company_name": "翰林汇信息产业股份有限公司",
        "job_title": "AI应用工程师(J11375)",
        "city": "北京·海淀区",
        "salary_text": "1.5-2.5万",
        "employment_type": "全职",
        "source": "智联招聘",
        "source_url": "https://www.zhaopin.com/jobdetail/CC000127620J40949474415.htm",
        "source_title": "AI应用工程师(J11375)招聘_翰林汇信息产业股份有限公司招聘",
        "industry": "ICT产品分销与企业服务",
        "discovery_keyword": "AI应用工程师 Agent RAG 经验不限 北京",
        "jd_text": (
            "岗位职责：跟进RAG、Agent和多模态技术，完成技术调研；依据业务需求设计Prompt、"
            "RAG以及单/多Agent工作流；对接API和自研工具；搭建评测数据集与评价体系，定位并"
            "迭代应用效果；负责工程化部署和业务落地。任职要求：2026/2027届本科及以上，"
            "计算机、人工智能、软件工程、自动化、数学等理工科优先；熟练Python和异步编程，"
            "熟悉LangChain或LlamaIndex；掌握向量数据库、Redis、PostgreSQL、Agent记忆、"
            "Transformer和向量检索基础；有LLM/RAG/Agent项目经验优先。"
        ),
    },
    {
        "external_id": "CC139446180J40736779006",
        "company_name": "天舟上元",
        "job_title": "智能体开发工程师",
        "city": "北京·石景山区",
        "salary_text": "1.6-3万",
        "employment_type": "全职",
        "source": "智联招聘",
        "source_url": "https://www.zhaopin.com/jobdetail/CC139446180J40736779006.htm",
        "source_title": "智能体开发工程师招聘_天舟上元招聘",
        "industry": "软件与IT服务",
        "discovery_keyword": "智能体开发工程师 经验不限 自动化 北京",
        "jd_text": (
            "岗位职责：使用AI编程工具完成模块开发和单元测试；参与智能化模块需求分析、技术方案"
            "设计、模型部署和接口方案；解决大模型适配问题；协同集成测试与效果评估；维护智能体"
            "产品质量并持续迭代。任职要求：计算机、人工智能、自动化、数学等相关专业本科及以上；"
            "熟练Python，掌握PyTorch或TensorFlow，熟悉LangChain、LangGraph、RAG和"
            "Agentic Workflow；参与过两个以上智能体项目核心工作并有产品应用案例；了解LoRA、"
            "QLoRA、知识库、意图识别、多智能体协作、提示词优化、测试用例与评测体系；另掌握"
            "C++、Java或C#之一。"
        ),
    },
    {
        "external_id": "CC000547070J40901676803",
        "company_name": "北京许继电气有限公司",
        "job_title": "AI应用开发工程师",
        "city": "北京·海淀区",
        "salary_text": "1.2-1.8万·13薪",
        "employment_type": "全职",
        "source": "智联招聘",
        "source_url": "https://www.zhaopin.com/jobdetail/CC000547070J40901676803.htm",
        "source_title": "AI应用开发工程师招聘_北京许继电气有限公司招聘",
        "industry": "电力信息化与能源装备",
        "discovery_keyword": "电力行业 AI智能体 应用开发 经验不限 北京",
        "jd_text": (
            "任职要求：本科及以上，大数据、人工智能、软件工程等相关专业优先；具备人工智能应用或"
            "大模型项目开发经验、熟练使用代码辅助工具者优先；逻辑清晰，具备沟通协作和快速适应"
            "业务的能力。岗位职责：负责智能体产品全流程开发，从电力业务需求分析、技术方案设计到"
            "实现落地，并满足电力行业对安全性和稳定性的要求；跟进迭代优化、开发测试和上线部署，"
            "协调资源并保障项目按期交付。考核包含编码质量、工作效率、沟通与协作。"
        ),
    },
    {
        "external_id": "CC873962440J40867929610",
        "company_name": "北京博数智源人工智能科技有限公司",
        "job_title": "大模型应用开发工程师",
        "city": "北京·东城区",
        "salary_text": "1.5-2.5万",
        "employment_type": "全职",
        "source": "智联招聘",
        "source_url": "https://www.zhaopin.com/jobdetail/CC873962440J40867929610.htm",
        "source_title": "大模型应用开发工程师招聘_北京博数智源人工智能科技有限公司招聘",
        "industry": "能源行业人工智能",
        "discovery_keyword": "能源 Agent LangGraph RAG 北京",
        "jd_text": (
            "岗位职责：参与能源领域大模型应用落地，使用LangGraph设计Agent工作流；构建RAG、"
            "知识图谱和能源数据注入方案；参与需求分析、方案设计、效果验证和上线迭代，完成条件"
            "路由、多Agent协作、分层审核与决策；融合视频、时序和振动等多模态数据；设计RESTful"
            "接口、异步任务、超时降级、熔断及人工兜底。任职要求：相关专业本科及以上，至少一年"
            "大模型应用开发经验；熟练Python和Java；熟悉Transformer、微调或RAG、LangGraph、"
            "LangChain、状态流转和非线性工作流，有审核或决策类Agent经验优先。"
        ),
    },
    {
        "external_id": "CC846299020J40853314411",
        "company_name": "湃方科技(北京)有限责任公司",
        "job_title": "AI应用开发工程师（Agent方向）",
        "city": "北京·海淀区",
        "salary_text": "1.8-2.5万",
        "employment_type": "全职",
        "source": "智联招聘",
        "source_url": "https://www.zhaopin.com/jobdetail/CC846299020J40853314411.htm",
        "source_title": "AI应用开发工程师（Agent方向）招聘_湃方科技(北京)有限责任公司招聘",
        "industry": "工业软件与智能制造",
        "discovery_keyword": "工业智能体 自动化 Agent RAG 北京",
        "jd_text": (
            "岗位职责：研发工业智能体，完成机械图纸理解、工艺规划和知识库问答；解析DWG、DXF、"
            "PDF并提取结构、尺寸、材料等信息；构建RAG工艺知识检索与推理；设计Agent系统以实现"
            "图纸分析、工艺路线和工艺卡片等流程自动化；建设工业知识库，并与CAD/CAM、MES、PLM、"
            "ERP集成；参与模型微调、提示工程、Agent编排和项目交付。任职要求：自动化等相关专业"
            "本科及以上，两年以上软件或AI应用经验；熟练Python、Linux和数据库；熟悉LangGraph、"
            "LangChain、AutoGen或Dify之一，掌握向量数据库、Tool Calling和工作流编排。"
        ),
    },
    {
        "external_id": "CC333236430J40985310904",
        "company_name": "北京华龙宏达科技有限公司",
        "job_title": "AI应用开发工程师",
        "city": "北京·房山区",
        "salary_text": "1.5-3万",
        "employment_type": "全职",
        "source": "智联招聘",
        "source_url": "https://www.zhaopin.com/jobdetail/CC333236430J40985310904.htm",
        "source_title": "AI应用开发工程师招聘_北京华龙宏达科技有限公司招聘",
        "industry": "企业研发数字化",
        "discovery_keyword": "AI研发工具 Agent RAG 北京",
        "jd_text": (
            "岗位职责：集成大模型API或开源模型，开发代码生成、自动化测试和智能文档工具；使用"
            "LangChain、LangGraph构建Agent、RAG和企业知识库；搭建AI研发工具链，负责工程化"
            "部署、运维、LoRA微调、性能优化和并发控制；把AI能力接入传统研发流程并输出技术文档。"
            "任职要求：统招本科及以上，相关专业，两年以上研发或AI应用经验；精通Python，熟悉"
            "PyTorch、TensorFlow或Scikit-learn之一；具备LLM API、Prompt、微调、RAG或Agent"
            "经验；熟悉向量库、关系数据库、Docker/K8s、云部署、代码评审、自动测试和自动部署。"
        ),
    },
    {
        "external_id": "CC000038090J40764137106",
        "company_name": "爱普生(中国)有限公司",
        "job_title": "应用开发工程师（AI方向）",
        "city": "北京·朝阳区",
        "salary_text": "1-1.5万·15薪",
        "employment_type": "全职",
        "source": "智联招聘",
        "source_url": "https://www.zhaopin.com/jobdetail/CC000038090J40764137106.htm",
        "source_title": "应用开发工程师（AI方向）招聘_爱普生(中国)有限公司招聘",
        "industry": "制造业与企业数字化",
        "discovery_keyword": "传统企业 AI转型 RAG Agent 北京",
        "jd_text": (
            "岗位职责：参与业务系统和应用平台的AI开发，覆盖智能问答、识别与分析；从需求梳理、"
            "架构设计、代码开发、系统集成、功能测试到上线部署全流程交付；引入RAG以利用业务知识"
            "和核心数据；负责运维、故障排查、性能优化、高可用与安全，并维护设计、开发和测试文档。"
            "任职要求：计算机相关专业本科及以上；熟练Python或Java之一，具备Web或后台系统开发、"
            "接口设计和服务部署经验；熟悉关系型及NoSQL数据库；理解大模型和Agent开发流程，实际"
            "使用过RAG、向量数据库和向量检索；要求两年以上应用开发和完整项目落地经历。"
        ),
    },
    {
        "external_id": "CC201122010J40827279102",
        "company_name": "北京北大方正电子有限公司",
        "job_title": "大模型应用开发工程师(J13932)",
        "city": "北京·海淀区",
        "salary_text": "1.5-3万·13薪",
        "employment_type": "全职",
        "source": "智联招聘",
        "source_url": "https://www.zhaopin.com/jobdetail/CC201122010J40827279102.htm",
        "source_title": "大模型应用开发工程师(J13932)招聘_方正电子招聘",
        "industry": "出版传媒与政企数字化",
        "discovery_keyword": "大模型应用 Agent RAG 出版传媒 北京",
        "jd_text": (
            "岗位职责：与大模型算法工程师协作开发、部署和维护智能体应用；推动大模型在多个业务场景"
            "落地并转化为商业价值；参与系统架构设计，优化性能、稳定性和用户体验。任职要求：相关"
            "专业本科，具备Linux软件开发经验；熟练Java和Python，精通Spring Boot、Spring Cloud、"
            "IO、多线程、集合与JVM调优；熟悉Prompt、RAG、Agent及插件原理，熟悉LangChain或"
            "LangGraph；了解TensorFlow、PyTorch和模型微调；具备文档、沟通与跨部门协作能力。"
        ),
    },
)


def _canonical_url(value: str) -> str:
    parsed = urlsplit(value.strip())
    return urlunsplit(
        (
            parsed.scheme.casefold(),
            parsed.netloc.casefold(),
            parsed.path.rstrip("/").casefold(),
            "",
            "",
        )
    )


def _parse_timestamp(value: str) -> datetime | None:
    normalized = value.strip()
    if not normalized:
        return None
    if normalized.endswith("Z"):
        normalized = f"{normalized[:-1]}+00:00"
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _build_refresh_plan(gateway: CareerAgentGateway) -> dict[str, Any]:
    verified_urls = {
        _canonical_url(job["source_url"]) for job in CURRENT_PUBLIC_JOBS
    }
    verified_external_ids = {
        job["external_id"].casefold() for job in CURRENT_PUBLIC_JOBS
    }
    archive_requests: list[dict[str, str]] = []
    retained_verified: list[dict[str, str]] = []
    retained_recent_or_protected: list[dict[str, str]] = []
    already_archived = 0

    for opportunity in gateway.repository.list_opportunities():
        status = opportunity.status.value
        if status == "archived":
            already_archived += 1
            continue
        source_url = _canonical_url(opportunity.source_url)
        external_id = opportunity.source_external_id.casefold().strip()
        if source_url in verified_urls or (
            external_id and external_id in verified_external_ids
        ):
            retained_verified.append(
                {
                    "opportunityId": opportunity.opportunity_id,
                    "companyName": opportunity.company_name,
                    "jobTitle": opportunity.job_title,
                    "status": status,
                }
            )
            continue
        updated_at = _parse_timestamp(opportunity.updated_at)
        if status in PROTECTED_STATUSES or (
            updated_at is not None and updated_at >= ARCHIVE_CUTOFF
        ):
            retained_recent_or_protected.append(
                {
                    "opportunityId": opportunity.opportunity_id,
                    "companyName": opportunity.company_name,
                    "jobTitle": opportunity.job_title,
                    "status": status,
                    "updatedAt": opportunity.updated_at,
                }
            )
            continue
        archive_requests.append(
            {
                "opportunity_id": opportunity.opportunity_id,
                "expected_status": status,
                "expected_updated_at": opportunity.updated_at,
            }
        )

    return {
        "archiveRequests": archive_requests,
        "retainedVerified": retained_verified,
        "retainedRecentOrProtected": retained_recent_or_protected,
        "alreadyArchivedCount": already_archived,
    }


def _execute_refresh(
    gateway: CareerAgentGateway,
    plan: dict[str, Any],
) -> dict[str, Any]:
    if date.today() != OBSERVATION_DATE:
        raise RuntimeError(
            "该脚本保存的是2026-07-30公开页面核验快照；日期变化后必须先重新核验来源页"
        )

    backup = gateway.create_database_backup()
    archive_result: dict[str, Any] = {
        "requestedCount": 0,
        "archivedCount": 0,
        "cancelledWorkItemCount": 0,
    }
    archive_requests = list(plan["archiveRequests"])
    if archive_requests:
        archive_result = gateway.archive_jobs(
            requests=archive_requests,
            reason_code="refresh_required",
            reason_note=(
                "旧候选池来自2026-07-12至2026-07-14快照，缺少有效期和近期复核证据；"
                "按用户要求移出活跃池，保留历史，待重新核验后再启用。"
            ),
        )

    captured_at = datetime.now(timezone.utc).isoformat()
    imports: list[dict[str, Any]] = []
    import_errors: list[dict[str, str]] = []
    for job in CURRENT_PUBLIC_JOBS:
        try:
            result = gateway.import_public_job(
                **job,
                captured_at=captured_at,
                published_at="",
                search_direction_id=SEARCH_DIRECTION_ID,
                search_direction=SEARCH_DIRECTION,
            )
        except Exception as exc:  # noqa: BLE001 - report every source-specific failure
            import_errors.append(
                {
                    "externalId": job["external_id"],
                    "companyName": job["company_name"],
                    "jobTitle": job["job_title"],
                    "error": f"{type(exc).__name__}: {exc}",
                }
            )
            continue
        imports.append(
            {
                "externalId": job["external_id"],
                "companyName": job["company_name"],
                "jobTitle": job["job_title"],
                "opportunityId": result["opportunityId"],
                "created": result["created"],
                "updated": result["updated"],
                "skipped": result["skipped"],
            }
        )

    active_jobs = gateway.jobs(limit=200, include_archived=False)
    archived_jobs = gateway.jobs(
        status="archived",
        limit=200,
        include_archived=True,
    )
    pending_work_items = gateway.repository.list_codex_work_items(
        status="pending",
        limit=500,
    )
    health = gateway.repository.integrity_report()
    return {
        "mode": "execute",
        "database": str(gateway.repository.path),
        "observationDate": OBSERVATION_DATE.isoformat(),
        "backup": backup,
        "archive": archive_result,
        "imports": imports,
        "importErrors": import_errors,
        "postconditions": {
            "activeJobCount": len(active_jobs),
            "archivedJobCount": len(archived_jobs),
            "pendingWorkItemCount": len(pending_work_items),
            "databaseHealthy": bool(health["healthy"]),
            "foreignKeyViolationCount": int(health["foreignKeyViolationCount"]),
            "activeJobs": active_jobs,
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Archive the stale candidate job pool and import the public jobs "
            "verified on 2026-07-30."
        )
    )
    parser.add_argument(
        "--database",
        type=Path,
        default=app_data_directory() / "career_center.sqlite3",
        help="Career database path.",
    )
    parser.add_argument(
        "--execute",
        action="store_true",
        help="Apply the audited archive/import operation. Default is dry-run.",
    )
    args = parser.parse_args()

    gateway = CareerAgentGateway(args.database.resolve())
    plan = _build_refresh_plan(gateway)
    if not args.execute:
        payload: dict[str, Any] = {
            "mode": "dry_run",
            "database": str(gateway.repository.path),
            "observationDate": OBSERVATION_DATE.isoformat(),
            "archiveCutoff": ARCHIVE_CUTOFF.isoformat(),
            "archiveCandidateCount": len(plan["archiveRequests"]),
            "retainedVerifiedCount": len(plan["retainedVerified"]),
            "retainedRecentOrProtectedCount": len(
                plan["retainedRecentOrProtected"]
            ),
            "alreadyArchivedCount": plan["alreadyArchivedCount"],
            "newPublicJobCount": len(CURRENT_PUBLIC_JOBS),
            "retainedVerified": plan["retainedVerified"],
            "retainedRecentOrProtected": plan["retainedRecentOrProtected"],
        }
    else:
        payload = _execute_refresh(gateway, plan)
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 1 if payload.get("importErrors") else 0


if __name__ == "__main__":
    raise SystemExit(main())
