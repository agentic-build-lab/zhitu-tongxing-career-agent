from __future__ import annotations

import argparse
from dataclasses import asdict
from hashlib import sha256
from importlib.metadata import version
import json
from pathlib import Path
import sqlite3
import sys
from typing import Any
from urllib.parse import urlparse

from desktop_reply_agent.career_store import CareerRepository
from desktop_reply_agent.candidate_evidence import CandidateEvidenceService
from desktop_reply_agent.career_analysis import analyze_opportunity
from desktop_reply_agent.application_readiness import ApplicationReadinessService
from desktop_reply_agent.application_draft import ApplicationDraftService
from desktop_reply_agent.browser_application_workflow import (
    BrowserApplicationWorkflowService,
)
from desktop_reply_agent.platform_application_preview import (
    PlatformApplicationPreviewService,
)
from desktop_reply_agent.company_research import (
    RESEARCH_CATEGORIES,
    CompanyResearchService,
)
from desktop_reply_agent.config import ConfigRepository
from desktop_reply_agent.codex_control import (
    ARTIFACT_TYPES,
    WORK_TYPE_RISK,
    CodexControlService,
)
from desktop_reply_agent.diagnostic_bundle import DiagnosticBundleService
from desktop_reply_agent.profile_document_import import build_profile_document_draft
from desktop_reply_agent.career_strategy import recommend_strategy
from desktop_reply_agent.career_search_plan import build_broad_search_plan
from desktop_reply_agent.job_requirement_ledger import JobRequirementLedgerService
from desktop_reply_agent.job_import_service import JobImportService
from desktop_reply_agent.job_detail_recording import (
    SOURCE_TYPES as JOB_DETAIL_SOURCE_TYPES,
    JobDetailRecordingService,
)
from desktop_reply_agent.job_source_adapter import BrowserJobListing

from .action_store import BrowserActionStore, JOB_ACTION_TYPES, default_database_path
from .job_snapshot_import import (
    import_latest_browser_job_detail,
    import_latest_browser_jobs,
)


def _career_database_path() -> Path:
    from desktop_reply_agent.config import app_data_directory

    return app_data_directory() / "career_center.sqlite3"


def _json_value(value: str) -> dict[str, Any]:
    try:
        parsed = json.loads(value or "{}")
    except json.JSONDecodeError:
        return {"parse_error": True}
    return parsed if isinstance(parsed, dict) else {"value": parsed}


def _json_object(value: str, label: str) -> dict[str, Any]:
    try:
        parsed = json.loads(value or "{}")
    except json.JSONDecodeError as exc:
        raise ValueError(f"{label}必须是有效JSON对象") from exc
    if not isinstance(parsed, dict):
        raise ValueError(f"{label}必须是JSON对象")
    return parsed


def _public_job_listings(path: Path) -> list[BrowserJobListing]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"无法读取公开岗位JSON：{exc}") from exc
    rows = payload.get("jobs", []) if isinstance(payload, dict) else payload
    if not isinstance(rows, list):
        raise ValueError("公开岗位JSON必须是数组或包含jobs数组的对象")
    listings: list[BrowserJobListing] = []
    for index, row in enumerate(rows, start=1):
        if not isinstance(row, dict):
            raise ValueError(f"公开岗位第{index}项必须是JSON对象")
        company_name = str(row.get("company_name", "")).strip()
        job_title = str(row.get("job_title", "")).strip()
        detail_url = str(row.get("detail_url", "")).strip()
        parsed_url = urlparse(detail_url)
        if not company_name or not job_title:
            raise ValueError(f"公开岗位第{index}项缺少公司或岗位名称")
        if parsed_url.scheme not in {"http", "https"} or not parsed_url.netloc:
            raise ValueError(f"公开岗位第{index}项来源链接无效")
        listings.append(
            BrowserJobListing(
                external_id=str(row.get("external_id", "")).strip()
                or f"public_{sha256(detail_url.encode('utf-8')).hexdigest()[:20]}",
                source=str(row.get("source", "公开招聘网页")).strip()
                or "公开招聘网页",
                company_name=company_name,
                job_title=job_title,
                company_url=str(row.get("company_url", "")).strip(),
                city=str(row.get("city", "")).strip(),
                salary_text=str(row.get("salary_text", "")).strip(),
                detail_url=detail_url,
                jd_text=str(row.get("jd_text", "")).strip(),
                published_at=str(row.get("published_at", "")).strip(),
                employment_type=str(row.get("employment_type", "全职")).strip(),
                source_page_url=str(row.get("source_page_url", detail_url)).strip()
                or detail_url,
                source_page_title=str(row.get("source_page_title", "")).strip(),
                raw_metadata=(
                    row.get("raw_metadata", {})
                    if isinstance(row.get("raw_metadata", {}), dict)
                    else {}
                ),
            )
        )
    return listings


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="career-agent",
        description="供Codex调用的本地AI求职代理命令行工具",
    )
    parser.add_argument("--json", action="store_true", help="输出稳定JSON封装")
    parser.add_argument("--browser-database", type=Path, default=default_database_path())
    parser.add_argument("--career-database", type=Path, default=_career_database_path())
    commands = parser.add_subparsers(dest="command", required=True)

    diagnostics = commands.add_parser(
        "diagnostics",
        help="生成严格脱敏的纯本地诊断包",
    )
    diagnostic_commands = diagnostics.add_subparsers(
        dest="diagnostics_command",
        required=True,
    )
    diagnostic_create = diagnostic_commands.add_parser(
        "create",
        help="写入项目 outputs/diagnostics，不接受任意输出路径",
    )
    diagnostic_create.add_argument(
        "--name",
        default="",
        help="可选的小写 ZIP 文件名；不能包含目录",
    )

    commands.add_parser("doctor", help="检查本机数据库、浏览器桥接和发送安全锁")

    profile = commands.add_parser("profile", help="读取本地职业能力画像")
    profile_commands = profile.add_subparsers(dest="profile_command", required=True)
    profile_commands.add_parser("status", help="检查职业画像完整度")
    profile_commands.add_parser("get", help="读取完整职业画像")
    profile_commands.add_parser("strategy", help="根据可核验画像推荐求职排序策略")
    profile_draft = profile_commands.add_parser(
        "draft",
        help="从本地简历或资料文件生成不保存的职业画像草稿",
    )
    profile_draft.add_argument("--input", type=Path, required=True)

    browser = commands.add_parser("browser", help="读取浏览器伴侣状态")
    browser_commands = browser.add_subparsers(dest="browser_command", required=True)
    browser_commands.add_parser("status", help="读取最近浏览器页面快照")
    events = browser_commands.add_parser("events", help="列出最近浏览器事件")
    events.add_argument("--limit", type=int, default=20)

    actions = commands.add_parser("actions", help="读取或创建模拟浏览器动作")
    action_commands = actions.add_subparsers(dest="actions_command", required=True)
    action_list = action_commands.add_parser("list", help="列出最近动作")
    action_list.add_argument("--limit", type=int, default=20)
    action_get = action_commands.add_parser("get", help="按稳定ID读取动作")
    action_get.add_argument("action_id")
    enqueue = action_commands.add_parser(
        "enqueue-dry-run",
        help="创建只预检、不填写、不发送的模拟消息",
    )
    enqueue.add_argument("--platform", default="boss_jobs")
    enqueue.add_argument("--conversation", required=True)
    enqueue.add_argument("--recipient", required=True)
    enqueue.add_argument("--message", required=True)
    job_action_list = action_commands.add_parser(
        "job-list",
        help="列出最近的收藏、关注、投递和联系HR模拟动作",
    )
    job_action_list.add_argument("--limit", type=int, default=20)
    job_action_get = action_commands.add_parser(
        "job-get",
        help="按稳定ID读取岗位模拟动作",
    )
    job_action_get.add_argument("action_id")
    enqueue_job_action = action_commands.add_parser(
        "enqueue-job-dry-run",
        help="把单个岗位动作送入浏览器预检队列，不点击页面",
    )
    enqueue_job_action.add_argument("opportunity_id")
    enqueue_job_action.add_argument("--action", choices=sorted(JOB_ACTION_TYPES), required=True)
    enqueue_job_action.add_argument("--platform", default="boss_jobs")

    jobs = commands.add_parser("jobs", help="发现和读取本地岗位")
    job_commands = jobs.add_subparsers(dest="jobs_command", required=True)
    job_list = job_commands.add_parser("list", help="列出岗位")
    job_list.add_argument("--limit", type=int, default=20)
    job_list.add_argument("--status", default="")
    job_get = job_commands.add_parser("get", help="按稳定ID读取岗位")
    job_get.add_argument("opportunity_id")
    job_record_details = job_commands.add_parser(
        "record-details",
        help="只更新指定岗位的JD、职责和可追溯来源，不修改公司或岗位名称",
    )
    job_record_details.add_argument("opportunity_id")
    job_record_details.add_argument("--jd-text", required=True)
    job_record_details.add_argument("--responsibilities", default="")
    job_record_details.add_argument("--source-url", required=True)
    job_record_details.add_argument("--source-title", required=True)
    job_record_details.add_argument("--captured-at", default="")
    job_record_details.add_argument(
        "--source-type",
        choices=sorted(JOB_DETAIL_SOURCE_TYPES),
        default="recruitment_platform",
    )
    job_resolve = job_commands.add_parser("resolve", help="用公司和岗位名解析稳定ID")
    job_resolve.add_argument("--company", required=True)
    job_resolve.add_argument("--title", default="")
    job_resolve.add_argument("--limit", type=int, default=10)
    job_sync = job_commands.add_parser(
        "sync-browser",
        help="把最近浏览器岗位快照去重导入本地职业中心",
    )
    job_sync.add_argument("--platform", default="boss_jobs")
    job_sync.add_argument("--limit", type=int, default=50)
    job_sync_detail = job_commands.add_parser(
        "sync-detail",
        help="把用户已经打开的最近岗位详情快照合并到职业中心",
    )
    job_sync_detail.add_argument("--platform", default="boss_jobs")
    job_rescore = job_commands.add_parser(
        "rescore",
        help="用当前用户画像、策略权重和分析器重新评分全部本地岗位",
    )
    job_rescore.add_argument("--limit", type=int, default=500)
    job_discovery_plan = job_commands.add_parser(
        "discovery-plan",
        help="为自动化专业生成跨控制、机器人、AI、工业软件等方向的广域检索计划",
    )
    job_discovery_plan.add_argument("--limit", type=int, default=40)
    job_import_json = job_commands.add_parser(
        "import-json",
        help="从带来源链接的规范JSON导入公开岗位并自动提取岗位要求",
    )
    job_import_json.add_argument("--input", type=Path, required=True)

    research = commands.add_parser("research", help="规划和记录可追溯企业尽调")
    research_commands = research.add_subparsers(dest="research_command", required=True)
    research_plan = research_commands.add_parser("plan", help="生成岗位企业尽调计划")
    research_plan.add_argument("opportunity_id")
    research_list = research_commands.add_parser(
        "evidence-list",
        help="列出岗位已有研究证据",
    )
    research_list.add_argument("opportunity_id")
    research_batch = research_commands.add_parser(
        "batch-plan",
        help="兼容入口：返回下一家公司的串行尽调计划",
    )
    research_batch.add_argument("--limit", type=int, default=5)
    research_commands.add_parser(
        "next-company",
        help="选择一家公司，先研究公司，再顺序研究该公司岗位",
    )
    research_candidate_brief = research_commands.add_parser(
        "candidate-brief",
        help="生成供首轮沟通、HR回复和面试使用的公司岗位证据包",
    )
    research_candidate_brief.add_argument("opportunity_id")
    research_record = research_commands.add_parser(
        "record",
        help="保存带来源、可信度和倾向的研究证据并重新评分",
    )
    research_record.add_argument("opportunity_id")
    research_record.add_argument("--category", choices=RESEARCH_CATEGORIES, required=True)
    research_record.add_argument("--source-url", required=True)
    research_record.add_argument("--source-title", required=True)
    research_record.add_argument("--summary", required=True)
    research_record.add_argument("--confidence", type=int, default=70)
    research_record.add_argument(
        "--stance",
        choices=("positive", "neutral", "negative", "mixed"),
        default="neutral",
    )
    research_record.add_argument(
        "--claim-type",
        choices=("verified_fact", "reported_claim", "model_inference", "unknown"),
        default="reported_claim",
    )
    research_record.add_argument(
        "--source-type",
        choices=(
            "company_official",
            "government_registry",
            "recruitment_platform",
            "employee_review",
            "news_media",
            "public_web",
            "manual",
        ),
        default="public_web",
    )
    research_record.add_argument(
        "--source-tier",
        choices=("primary", "secondary", "community", "unknown"),
        default="secondary",
    )
    research_record.add_argument("--published-at", default="")
    research_record.add_argument("--source-excerpt", default="")
    research_record.add_argument("--scope", choices=("company", "job"), default="")

    requirements = commands.add_parser(
        "requirements",
        help="记录岗位要求、工作职责并汇总学习缺口",
    )
    requirement_commands = requirements.add_subparsers(
        dest="requirements_command",
        required=True,
    )
    requirement_sync = requirement_commands.add_parser(
        "sync",
        help="从一个岗位的完整JD提取并保存结构化要求",
    )
    requirement_sync.add_argument("opportunity_id")
    requirement_commands.add_parser(
        "sync-all",
        help="回填所有已有完整JD的岗位要求",
    )
    requirement_list = requirement_commands.add_parser(
        "list",
        help="读取一个岗位的结构化要求和工作职责",
    )
    requirement_list.add_argument("opportunity_id")
    requirement_gaps = requirement_commands.add_parser(
        "gaps",
        help="跨全职岗位汇总能力缺口和学习建议",
    )
    requirement_gaps.add_argument("--limit", type=int, default=20)
    requirement_gaps.add_argument(
        "--direction",
        default="",
        help="仅汇总指定求职方向标识，例如 ai_software",
    )

    applications = commands.add_parser("applications", help="检查自动投递前置条件")
    application_commands = applications.add_subparsers(
        dest="applications_command",
        required=True,
    )
    application_readiness = application_commands.add_parser(
        "readiness",
        help="读取岗位投递就绪检查，不创建或发送投递",
    )
    application_readiness.add_argument("opportunity_id")
    application_browser_plan = application_commands.add_parser(
        "browser-plan",
        help="生成关注、收藏、投递和联系HR的只读浏览器动作计划",
    )
    application_browser_plan.add_argument("opportunity_id")
    application_preview = application_commands.add_parser(
        "preview",
        help="为已批准草稿生成国内平台预填任务；停在最终提交前",
    )
    application_preview.add_argument("draft_id")
    application_preview.add_argument("--resume", type=Path)
    application_preview.add_argument(
        "--automation-campaign",
        default="",
        help="使用桌面端已开启的限额自动授权生成请求",
    )
    application_list = application_commands.add_parser("list", help="列出本地投递草稿")
    application_list.add_argument("--job", default="")
    application_get = application_commands.add_parser("get", help="读取投递草稿")
    application_get.add_argument("draft_id")
    application_create = application_commands.add_parser(
        "create-draft",
        help="用已确认事实生成岗位专属简历和沟通草稿",
    )
    application_create.add_argument("opportunity_id")
    application_approve = application_commands.add_parser(
        "approve",
        help="本地批准草稿；不会执行真实投递",
    )
    application_approve.add_argument("draft_id")
    application_approve.add_argument("--confirmation", required=True)
    application_approve.add_argument("--note", default="")

    codex = commands.add_parser("codex", help="Codex优先的任务、上下文和产物控制层")
    codex_commands = codex.add_subparsers(dest="codex_command", required=True)
    codex_commands.add_parser("status", help="读取Codex能力、模型路由和安全边界")
    codex_dossier = codex_commands.add_parser(
        "dossier",
        help="读取统一岗位决策档案，不执行任何外部动作",
    )
    codex_dossier.add_argument("opportunity_id")
    codex_context = codex_commands.add_parser(
        "context",
        help="读取供Codex推理的结构化候选人、岗位和研究上下文",
    )
    codex_context.add_argument("--opportunity", default="")
    codex_context.add_argument("--conversation", default="")
    codex_context.add_argument(
        "--purpose",
        choices=("general", *WORK_TYPE_RISK),
        default="general",
        help="按工作类型裁剪候选人证据与岗位上下文",
    )
    codex_commands.add_parser(
        "seed-next-company",
        help="按单公司串行策略创建下一项Codex研究任务",
    )

    codex_work = codex_commands.add_parser("work", help="管理Codex工作队列")
    codex_work_commands = codex_work.add_subparsers(
        dest="codex_work_command",
        required=True,
    )
    codex_work_list = codex_work_commands.add_parser("list", help="列出Codex工作项")
    codex_work_list.add_argument("--status", default="")
    codex_work_list.add_argument("--opportunity", default="")
    codex_work_list.add_argument("--limit", type=int, default=50)
    codex_work_get = codex_work_commands.add_parser("get", help="读取Codex工作项及审计")
    codex_work_get.add_argument("work_item_id")
    codex_work_enqueue = codex_work_commands.add_parser("enqueue", help="创建Codex工作项")
    codex_work_enqueue.add_argument("--type", choices=sorted(WORK_TYPE_RISK), required=True)
    codex_work_enqueue.add_argument("--opportunity", default="")
    codex_work_enqueue.add_argument("--conversation", default="")
    codex_work_enqueue.add_argument("--priority", type=int, default=50)
    codex_work_enqueue.add_argument("--input-json", default="{}")
    codex_work_enqueue.add_argument("--actor", default="user")
    codex_work_next = codex_work_commands.add_parser(
        "next",
        help="原子领取下一项工作并同时返回完整上下文包",
    )
    codex_work_next.add_argument("--actor", default="codex")
    codex_work_next.add_argument("--lease-minutes", type=int, default=30)
    codex_work_complete = codex_work_commands.add_parser("complete", help="完成Codex工作项")
    codex_work_complete.add_argument("work_item_id")
    codex_work_complete.add_argument("--actor", default="codex")
    codex_work_complete.add_argument("--claim-token", required=True)
    codex_work_complete.add_argument("--result-json", default="{}")
    codex_work_fail = codex_work_commands.add_parser("fail", help="记录Codex工作项失败")
    codex_work_fail.add_argument("work_item_id")
    codex_work_fail.add_argument("--actor", default="codex")
    codex_work_fail.add_argument("--claim-token", required=True)
    codex_work_fail.add_argument("--reason", required=True)
    codex_work_cancel = codex_work_commands.add_parser("cancel", help="取消尚未执行的Codex工作项")
    codex_work_cancel.add_argument("work_item_id")
    codex_work_cancel.add_argument("--actor", default="user")
    codex_work_cancel.add_argument("--reason", default="")
    codex_work_cancel.add_argument("--claim-token", default="")
    codex_work_renew = codex_work_commands.add_parser(
        "renew",
        help="使用领取令牌续租长任务",
    )
    codex_work_renew.add_argument("work_item_id")
    codex_work_renew.add_argument("--actor", default="codex")
    codex_work_renew.add_argument("--claim-token", required=True)
    codex_work_renew.add_argument("--lease-minutes", type=int, default=30)

    codex_artifact = codex_commands.add_parser("artifact", help="保存Codex结构化产物")
    codex_artifact_commands = codex_artifact.add_subparsers(
        dest="codex_artifact_command",
        required=True,
    )
    codex_artifact_list = codex_artifact_commands.add_parser("list", help="列出Codex产物")
    codex_artifact_list.add_argument("--opportunity", default="")
    codex_artifact_list.add_argument("--limit", type=int, default=50)
    codex_artifact_submit = codex_artifact_commands.add_parser(
        "submit",
        help="把Codex结果保存为可审计草稿产物",
    )
    codex_artifact_submit.add_argument("work_item_id")
    codex_artifact_submit.add_argument("--actor", default="codex")
    codex_artifact_submit.add_argument("--claim-token", required=True)
    codex_artifact_submit.add_argument("--type", choices=sorted(ARTIFACT_TYPES), required=True)
    codex_artifact_submit.add_argument("--content-json", required=True)

    codex_workflow = codex_commands.add_parser(
        "workflow",
        help="读取或推进确定性求职工作流",
    )
    codex_workflow_commands = codex_workflow.add_subparsers(
        dest="codex_workflow_command",
        required=True,
    )
    codex_workflow_plan = codex_workflow_commands.add_parser("plan")
    codex_workflow_plan.add_argument("opportunity_id")
    codex_workflow_seed = codex_workflow_commands.add_parser("seed-next")
    codex_workflow_seed.add_argument("opportunity_id")
    codex_portfolio_plan = codex_workflow_commands.add_parser(
        "portfolio-plan",
        help="无需岗位ID，读取本地岗位池下一步安全规划",
    )
    codex_portfolio_plan.add_argument("--limit", type=int, default=20)
    codex_portfolio_seed = codex_workflow_commands.add_parser(
        "seed-portfolio-next",
        help="无需岗位ID，按组合优先级创建一项安全本地工作",
    )
    codex_portfolio_seed.add_argument("--limit", type=int, default=20)

    request = commands.add_parser("request", help="受限的只读底层入口")
    request_commands = request.add_subparsers(dest="request_command", required=True)
    request_read = request_commands.add_parser("read", help="读取预定义本地资源")
    request_read.add_argument("resource", choices=("bridge-summary", "career-summary"))
    return parser


def _doctor(args: argparse.Namespace) -> dict[str, Any]:
    browser_store = BrowserActionStore(args.browser_database)
    career_repository = CareerRepository(args.career_database)
    events = browser_store.list_events(1)
    actions = browser_store.list_actions(1)
    return {
        "offline": True,
        "authRequired": False,
        "browserDatabase": str(browser_store.database_path),
        "careerDatabase": str(career_repository.path),
        "browserEventSeen": bool(events),
        "lastActionStatus": actions[0]["status"] if actions else "none",
        "liveSendEnabled": False,
        "allowedWriteCommands": [
            "jobs sync-browser",
            "jobs sync-detail",
            "research record",
            "applications create-draft",
            "applications approve",
            "actions enqueue-dry-run",
            "actions enqueue-job-dry-run",
            "codex seed-next-company",
            "codex work enqueue/next/complete/fail",
            "codex artifact submit",
        ],
    }


def _browser_status(store: BrowserActionStore) -> dict[str, Any]:
    events = store.list_events(1)
    if not events:
        return {"connected": False, "lastEvent": None}
    event = events[0]
    return {
        "connected": True,
        "lastEvent": {
            "id": event["id"],
            "type": event["event_type"],
            "platformId": event["platform_id"],
            "payload": _json_value(event["payload_json"]),
            "createdAt": event["created_at"],
        },
    }


def _browser_events(store: BrowserActionStore, limit: int) -> list[dict[str, Any]]:
    return [
        {
            "id": event["id"],
            "type": event["event_type"],
            "platformId": event["platform_id"],
            "payload": _json_value(event["payload_json"]),
            "createdAt": event["created_at"],
        }
        for event in store.list_events(limit)
    ]


def _action_payload(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "platformId": row["platform_id"],
        "conversationId": row["conversation_id"],
        "recipient": row["recipient"],
        "messageText": row["message_text"],
        "mode": row["mode"],
        "status": row["status"],
        "createdAt": row["created_at"],
        "updatedAt": row["updated_at"],
        "preflight": _json_value(row["preflight_json"]),
    }


def _job_action_payload(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "platformId": row["platform_id"],
        "opportunityId": row["opportunity_id"],
        "actionType": row["action_type"],
        "targetUrl": row["target_url"],
        "expectedLabel": row["expected_label"],
        "mode": row["mode"],
        "status": row["status"],
        "createdAt": row["created_at"],
        "updatedAt": row["updated_at"],
        "preflight": _json_value(row["preflight_json"]),
    }


def _job_summary(repository: CareerRepository, opportunity: Any) -> dict[str, Any]:
    assessment = repository.get_assessment(opportunity.opportunity_id)
    return {
        "opportunityId": opportunity.opportunity_id,
        "companyName": opportunity.company_name,
        "companyIdentityKey": opportunity.company_identity_key,
        "companyIdentitySource": opportunity.company_identity_source,
        "jobTitle": opportunity.job_title,
        "status": opportunity.status.value,
        "city": opportunity.city,
        "salaryText": opportunity.salary_text,
        "employmentType": opportunity.employment_type,
        "source": opportunity.source,
        "totalScore": assessment.total_score if assessment else None,
        "updatedAt": opportunity.updated_at,
    }


def execute(args: argparse.Namespace) -> Any:
    if args.command == "diagnostics" and args.diagnostics_command == "create":
        project_root = Path(__file__).resolve().parents[4]
        return DiagnosticBundleService(
            args.career_database,
            project_root=project_root,
            browser_database_path=args.browser_database,
            config_path=ConfigRepository().path,
        ).create(args.name).to_dict()

    browser_store = BrowserActionStore(args.browser_database)
    career_repository = CareerRepository(args.career_database)

    if args.command == "doctor":
        return _doctor(args)
    if args.command == "profile" and args.profile_command == "get":
        return career_repository.load_profile().to_dict()
    if args.command == "profile" and args.profile_command == "strategy":
        return recommend_strategy(career_repository.load_profile()).to_dict()
    if args.command == "profile" and args.profile_command == "draft":
        return build_profile_document_draft(
            args.input,
            career_repository.load_profile(),
        ).to_dict()
    if args.command == "profile" and args.profile_command == "status":
        profile = career_repository.load_profile()
        required = {
            "education": profile.education,
            "major": profile.major,
            "targetRoles": profile.target_roles,
            "preferredCities": profile.preferred_cities,
            "skills": profile.skills,
            "projects": profile.projects,
            "careerGoal": profile.career_goal,
        }
        missing = [name for name, value in required.items() if not value]
        return {
            "complete": not missing,
            "completionPercent": round((len(required) - len(missing)) / len(required) * 100),
            "missingFields": missing,
            "profileUpdatedAt": profile.updated_at,
        }
    if args.command == "jobs" and args.jobs_command == "discovery-plan":
        return build_broad_search_plan(
            career_repository.load_profile(),
            limit=args.limit,
        )
    if args.command == "jobs" and args.jobs_command == "import-json":
        result = JobImportService(career_repository).import_listings(
            _public_job_listings(args.input)
        )
        return asdict(result)
    if args.command == "browser" and args.browser_command == "status":
        return _browser_status(browser_store)
    if args.command == "browser" and args.browser_command == "events":
        return _browser_events(browser_store, args.limit)
    if args.command == "actions" and args.actions_command == "list":
        return [_action_payload(row) for row in browser_store.list_actions(args.limit)]
    if args.command == "actions" and args.actions_command == "get":
        row = browser_store.get_action(args.action_id)
        if row is None:
            raise ValueError("模拟动作不存在")
        return _action_payload(row)
    if args.command == "actions" and args.actions_command == "enqueue-dry-run":
        action = browser_store.enqueue_send_action(
            platform_id=args.platform,
            conversation_id=args.conversation,
            recipient=args.recipient,
            message_text=args.message,
        )
        return action.extension_payload()
    if args.command == "actions" and args.actions_command == "job-list":
        return [
            _job_action_payload(row)
            for row in browser_store.list_job_actions(args.limit)
        ]
    if args.command == "actions" and args.actions_command == "job-get":
        row = browser_store.get_job_action(args.action_id)
        if row is None:
            raise ValueError("岗位模拟动作不存在")
        return _job_action_payload(row)
    if args.command == "actions" and args.actions_command == "enqueue-job-dry-run":
        opportunity = career_repository.get_opportunity(args.opportunity_id)
        if opportunity is None:
            raise ValueError("岗位不存在")
        workflow = BrowserApplicationWorkflowService(career_repository).plan(
            opportunity.opportunity_id
        )
        step = next(
            item for item in workflow["steps"] if item["step"] == args.action
        )
        if step["status"] not in {"preflight_ready", "awaiting_dom_preflight"}:
            raise ValueError(f"岗位动作前置条件未满足：{step['reason']}")
        action = browser_store.enqueue_job_action(
            platform_id=args.platform,
            opportunity_id=opportunity.opportunity_id,
            action_type=args.action,
            target_url=opportunity.source_url,
            expected_label=f"{opportunity.company_name}｜{opportunity.job_title}",
        )
        return action.extension_payload()
    if args.command == "jobs" and args.jobs_command == "list":
        opportunities = career_repository.list_opportunities()
        if args.status:
            opportunities = [item for item in opportunities if item.status.value == args.status]
        return [
            _job_summary(career_repository, item)
            for item in opportunities[: max(1, min(args.limit, 100))]
        ]
    if args.command == "jobs" and args.jobs_command == "get":
        opportunity = career_repository.get_opportunity(args.opportunity_id)
        if opportunity is None:
            raise ValueError("岗位不存在")
        assessment = career_repository.get_assessment(opportunity.opportunity_id)
        return {
            "opportunity": opportunity.to_dict(),
            "assessment": assessment.to_dict() if assessment else None,
            "events": [asdict(event) for event in career_repository.list_events(opportunity.opportunity_id)],
            "researchEvidence": [
                asdict(item)
                for item in career_repository.list_research_evidence_context(
                    opportunity.opportunity_id
                )
            ],
            "jobRequirements": [
                asdict(item)
                for item in career_repository.list_job_requirements(
                    opportunity.opportunity_id
                )
            ],
        }
    if args.command == "jobs" and args.jobs_command == "record-details":
        return JobDetailRecordingService(career_repository).record(
            opportunity_id=args.opportunity_id,
            jd_text=args.jd_text,
            role_responsibilities=args.responsibilities,
            source_url=args.source_url,
            source_title=args.source_title,
            captured_at=args.captured_at,
            source_type=args.source_type,
            collector="codex",
        )
    if args.command == "jobs" and args.jobs_command == "resolve":
        company = args.company.casefold().strip()
        title = args.title.casefold().strip()
        candidates = [
            item
            for item in career_repository.list_opportunities()
            if company in item.company_name.casefold()
            and (not title or title in item.job_title.casefold())
        ]
        return [
            _job_summary(career_repository, item)
            for item in candidates[: max(1, min(args.limit, 50))]
        ]
    if args.command == "jobs" and args.jobs_command == "sync-browser":
        return import_latest_browser_jobs(
            browser_store,
            career_repository,
            platform_id=args.platform,
            maximum_results=args.limit,
        )
    if args.command == "jobs" and args.jobs_command == "sync-detail":
        return import_latest_browser_job_detail(
            browser_store,
            career_repository,
            platform_id=args.platform,
        )
    if args.command == "jobs" and args.jobs_command == "rescore":
        profile = career_repository.load_profile()
        settings = career_repository.load_scoring_settings()
        candidate_evidence = CandidateEvidenceService(
            career_repository
        ).confirmed_snapshot(purpose="analysis")
        opportunities = career_repository.list_opportunities()[
            : max(1, min(args.limit, 2000))
        ]
        for opportunity in opportunities:
            career_repository.save_assessment(
                analyze_opportunity(
                    profile,
                    opportunity,
                    settings,
                    candidate_evidence=candidate_evidence,
                )
            )
        return {
            "rescored": len(opportunities),
            "strategy": recommend_strategy(profile).to_dict(),
        }
    if args.command == "research":
        research_service = CompanyResearchService(career_repository)
        if args.research_command == "plan":
            return research_service.build_plan(args.opportunity_id)
        if args.research_command == "evidence-list":
            return research_service.list_evidence(args.opportunity_id)
        if args.research_command == "batch-plan":
            return research_service.build_batch_plan(args.limit)
        if args.research_command == "next-company":
            return research_service.build_next_company_plan()
        if args.research_command == "candidate-brief":
            return research_service.build_candidate_brief(args.opportunity_id)
        if args.research_command == "record":
            return research_service.record(
                opportunity_id=args.opportunity_id,
                category=args.category,
                source_url=args.source_url,
                source_title=args.source_title,
                summary=args.summary,
                confidence=args.confidence,
                stance=args.stance,
                claim_type=args.claim_type,
                source_type=args.source_type,
                source_tier=args.source_tier,
                published_at=args.published_at,
                source_excerpt=args.source_excerpt,
                scope=args.scope,
            )
    if args.command == "requirements":
        requirement_service = JobRequirementLedgerService(career_repository)
        if args.requirements_command == "sync":
            return requirement_service.sync_opportunity(args.opportunity_id)
        if args.requirements_command == "sync-all":
            return requirement_service.sync_all()
        if args.requirements_command == "list":
            return requirement_service.list(args.opportunity_id)
        if args.requirements_command == "gaps":
            return requirement_service.learning_gap_report(
                args.limit,
                direction_id=args.direction,
            )
    if args.command == "applications" and args.applications_command == "readiness":
        return ApplicationReadinessService(career_repository).evaluate(
            args.opportunity_id
        )
    if args.command == "applications" and args.applications_command == "browser-plan":
        return BrowserApplicationWorkflowService(career_repository).plan(
            args.opportunity_id
        )
    if args.command == "applications" and args.applications_command == "preview":
        return PlatformApplicationPreviewService(career_repository).create(
            args.draft_id,
            resume_path=args.resume,
            automation_campaign_id=args.automation_campaign,
        )
    if args.command == "applications":
        draft_service = ApplicationDraftService(career_repository)
        if args.applications_command == "list":
            return draft_service.list(args.job)
        if args.applications_command == "get":
            return draft_service.get(args.draft_id)
        if args.applications_command == "create-draft":
            return draft_service.create(args.opportunity_id)
        if args.applications_command == "approve":
            raise ValueError("草稿批准只能在可信桌面界面由用户本人完成")
    if args.command == "codex":
        control = CodexControlService(career_repository)
        if args.codex_command == "status":
            return control.status()
        if args.codex_command == "dossier":
            return control.decision_dossier(args.opportunity_id)
        if args.codex_command == "context":
            return control.context(
                opportunity_id=args.opportunity,
                conversation_key=args.conversation,
                purpose=args.purpose,
            )
        if args.codex_command == "seed-next-company":
            return control.seed_next_company()
        if args.codex_command == "work":
            if args.codex_work_command == "list":
                return control.list(
                    status=args.status,
                    opportunity_id=args.opportunity,
                    limit=args.limit,
                )
            if args.codex_work_command == "get":
                return control.get(args.work_item_id)
            if args.codex_work_command == "enqueue":
                return control.enqueue(
                    work_type=args.type,
                    opportunity_id=args.opportunity,
                    conversation_key=args.conversation,
                    priority=args.priority,
                    input_payload=_json_object(args.input_json, "input-json"),
                    actor=args.actor,
                )
            if args.codex_work_command == "next":
                return control.claim_next(
                    actor=args.actor,
                    lease_minutes=args.lease_minutes,
                )
            if args.codex_work_command == "complete":
                return control.complete(
                    args.work_item_id,
                    actor=args.actor,
                    claim_token=args.claim_token,
                    result_payload=_json_object(args.result_json, "result-json"),
                )
            if args.codex_work_command == "fail":
                return control.fail(
                    args.work_item_id,
                    actor=args.actor,
                    claim_token=args.claim_token,
                    reason=args.reason,
                )
            if args.codex_work_command == "cancel":
                return control.cancel(
                    args.work_item_id,
                    actor=args.actor,
                    reason=args.reason,
                    claim_token=args.claim_token,
                )
            if args.codex_work_command == "renew":
                return control.renew_claim(
                    args.work_item_id,
                    actor=args.actor,
                    claim_token=args.claim_token,
                    lease_minutes=args.lease_minutes,
                )
        if args.codex_command == "artifact":
            if args.codex_artifact_command == "list":
                return control.list_artifacts(
                    opportunity_id=args.opportunity,
                    limit=args.limit,
                )
            if args.codex_artifact_command == "submit":
                return control.submit_artifact(
                    args.work_item_id,
                    actor=args.actor,
                    claim_token=args.claim_token,
                    artifact_type=args.type,
                    content_payload=_json_object(args.content_json, "content-json"),
                )
        if args.codex_command == "workflow":
            from desktop_reply_agent.career_workflow import CareerWorkflowService

            workflow = CareerWorkflowService(career_repository)
            if args.codex_workflow_command == "plan":
                return workflow.plan(args.opportunity_id)
            if args.codex_workflow_command == "seed-next":
                return workflow.seed_next(args.opportunity_id, actor="codex")
            if args.codex_workflow_command == "portfolio-plan":
                return workflow.portfolio_plan(args.limit)
            if args.codex_workflow_command == "seed-portfolio-next":
                return workflow.seed_portfolio_next(args.limit, actor="codex")
    if args.command == "request" and args.request_command == "read":
        if args.resource == "bridge-summary":
            return {
                "status": _browser_status(browser_store),
                "recentActions": [
                    _action_payload(row) for row in browser_store.list_actions(5)
                ],
                "recentJobActions": [
                    _job_action_payload(row)
                    for row in browser_store.list_job_actions(5)
                ],
            }
        opportunities = career_repository.list_opportunities()
        return {
            "jobCount": len(opportunities),
            "statusCounts": {
                status: sum(1 for item in opportunities if item.status.value == status)
                for status in sorted({item.status.value for item in opportunities})
            },
        }
    raise ValueError("不支持的命令")


def _command_name(args: argparse.Namespace) -> str:
    parts = [args.command]
    for field in (
        "profile_command",
        "browser_command",
        "actions_command",
        "jobs_command",
        "research_command",
        "requirements_command",
        "applications_command",
        "codex_command",
        "codex_work_command",
        "codex_artifact_command",
        "codex_workflow_command",
        "request_command",
        "diagnostics_command",
    ):
        value = getattr(args, field, None)
        if value:
            parts.append(value)
    return " ".join(parts)


def _version() -> str:
    try:
        return version("browser-companion-native-host")
    except Exception:
        return "0.1.0"


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    command_name = _command_name(args)
    try:
        data = execute(args)
        envelope = {
            "ok": True,
            "command": command_name,
            "data": data,
            "meta": {"version": _version(), "liveSendEnabled": False},
        }
        if args.json:
            print(json.dumps(envelope, ensure_ascii=False, separators=(",", ":")))
        else:
            print(json.dumps(data, ensure_ascii=False, indent=2))
        return 0
    except Exception as exc:
        error = {
            "ok": False,
            "command": command_name,
            "error": {"type": type(exc).__name__, "message": str(exc)[:500]},
            "meta": {"version": _version(), "liveSendEnabled": False},
        }
        if args.json:
            print(json.dumps(error, ensure_ascii=False, separators=(",", ":")))
        else:
            print(f"错误：{error['error']['message']}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
