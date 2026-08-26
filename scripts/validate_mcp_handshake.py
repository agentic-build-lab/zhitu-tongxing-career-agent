from __future__ import annotations

import argparse
import asyncio
from hashlib import sha256
import os
from pathlib import Path
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


REQUIRED_TOOLS = {
    "career_get_status",
    "career_get_database_health",
    "career_create_database_backup",
    "career_set_automation_master_switch",
    "candidate_get_profile",
    "candidate_propose_preferences",
    "candidate_apply_preference_draft",
    "candidate_get_strategy",
    "source_documents_list",
    "source_documents_get_context",
    "candidate_evidence_submit_document_proposal",
    "learning_list_plans",
    "learning_get_brief",
    "learning_get_detail",
    "learning_create_plan_draft",
    "learning_submit_task_proposal",
    "jobs_list",
    "jobs_query",
    "jobs_list_filter_presets",
    "jobs_get_filter_preset",
    "jobs_get",
    "jobs_get_decision_dossier",
    "jobs_archive_batch",
    "jobs_import_public_listing",
    "jobs_record_details",
    "company_get_research_plan",
    "company_list_evidence",
    "company_get_candidate_brief",
    "requirements_list",
    "requirements_get_intelligence_v2",
    "requirements_get_market_intelligence_v2",
    "requirements_get_learning_gaps",
    "requirements_record_hr_message",
    "applications_get_readiness",
    "applications_list_drafts",
    "applications_get_draft",
    "work_list",
    "work_get",
    "artifacts_list",
    "work_enqueue",
    "work_claim_next",
    "work_renew_claim",
    "work_submit_artifact",
    "work_complete",
    "work_fail",
    "work_cancel",
    "company_record_evidence",
    "requirements_sync",
    "applications_create_draft",
    "workflow_get_plan",
    "workflow_seed_next",
    "workflow_get_portfolio_plan",
    "workflow_seed_portfolio_next",
    "resume_studio_list_documents",
    "resume_studio_list_revisions",
    "resume_studio_get_revision",
    "resume_studio_create_master",
    "resume_studio_create_job_variant",
    "resume_studio_save_revision",
    "resume_studio_diff",
    "interview_lab_list_sessions",
    "interview_lab_get_session",
    "interview_lab_get_context",
    "interview_lab_create_session",
    "interview_lab_submit_question_set",
    "interview_lab_submit_ai_answer",
    "interview_lab_submit_evaluation",
    "interview_lab_submit_report",
    "offer_desk_list_packages",
    "offer_desk_get_package",
    "offer_desk_get_version",
    "offer_desk_create_draft",
    "offer_desk_add_sourced_claim",
    "offer_desk_submit_document_proposal",
    "offer_desk_calculate",
    "offer_desk_compare",
}


def _directory_fingerprint(directory: Path) -> dict[str, tuple[int, int, str]]:
    """Capture file content and timestamps so a handshake cannot hide writes."""

    if not directory.is_dir():
        return {}
    return {
        path.relative_to(directory).as_posix(): (
            path.stat().st_size,
            path.stat().st_mtime_ns,
            sha256(path.read_bytes()).hexdigest(),
        )
        for path in sorted(directory.rglob("*"))
        if path.is_file()
    }


async def _validate(work_directory: Path) -> None:
    work_directory.mkdir(parents=True, exist_ok=True)
    files_before = _directory_fingerprint(work_directory)
    environment = dict(os.environ)
    environment["CAREER_AGENT_DATABASE"] = str(
        (work_directory / "mcp_handshake.sqlite3").resolve()
    )
    parameters = StdioServerParameters(
        command=sys.executable,
        args=["-m", "career_agent_mcp"],
        env=environment,
    )
    async with stdio_client(parameters) as (reader, writer):
        async with ClientSession(reader, writer) as session:
            await session.initialize()
            catalog = await session.list_tools()
            names = {tool.name for tool in catalog.tools}
            missing = REQUIRED_TOOLS - names
            if missing:
                raise RuntimeError("MCP缺少工具：" + "、".join(sorted(missing)))
            unexpected = names - REQUIRED_TOOLS
            if unexpected:
                raise RuntimeError(
                    "MCP出现未审核工具：" + "、".join(sorted(unexpected))
                )
            forbidden = {
                name
                for name in names
                if any(
                    fragment in name
                    for fragment in (
                        "send_message",
                        "submit_application",
                        "approve_draft",
                        "shell",
                        "raw_sql",
                    )
                )
            }
            if forbidden:
                raise RuntimeError("MCP暴露了禁用工具：" + "、".join(sorted(forbidden)))
    files_after = _directory_fingerprint(work_directory)
    if files_after != files_before:
        raise RuntimeError("MCP只读握手修改了本地文件")


def main() -> int:
    parser = argparse.ArgumentParser(description="验证职业代理MCP真实STDIO握手")
    parser.add_argument(
        "--work-dir",
        type=Path,
        default=Path("work") / "mcp_handshake",
    )
    args = parser.parse_args()
    asyncio.run(_validate(args.work_dir))
    print("MCP STDIO handshake passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
