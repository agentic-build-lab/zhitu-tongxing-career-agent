from __future__ import annotations

from pathlib import Path
from threading import Lock
from typing import Any

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

from desktop_reply_agent.career_agent_gateway import CareerAgentGateway
from desktop_reply_agent.career_read_only_reader import (
    READ_ONLY_CONTROL_METHODS,
    READ_ONLY_GATEWAY_METHODS,
    CareerDatabaseReadOnlyReader,
)

from .runtime_config import career_database_path


READ_ONLY = ToolAnnotations(
    readOnlyHint=True,
    destructiveHint=False,
    idempotentHint=True,
    openWorldHint=False,
)
LOCAL_WRITE = ToolAnnotations(
    readOnlyHint=False,
    destructiveHint=False,
    idempotentHint=False,
    openWorldHint=False,
)
AUTOMATION_CONTROL_WRITE = ToolAnnotations(
    readOnlyHint=False,
    destructiveHint=True,
    idempotentHint=True,
    openWorldHint=True,
)

SERVER_INSTRUCTIONS = (
    "This server only reads local career data and creates audited local work items, evidence, "
    "analysis artifacts, and drafts. It may also change the sole local external-automation master "
    "switch after an explicit current user instruction and fixed authorization phrase. The switch "
    "tool itself performs no platform request; while it is on, the standalone serial controller "
    "may submit applications and send grounded HR messages. MCP never directly submits an "
    "application, sends an HR message, or approves a draft. Never approve resumes, "
    "approve resumes, submit a human interview answer, review or confirm Offer terms, run shell "
    "commands, read arbitrary files, activate or complete learning plans, or treat unverified "
    "JD/research text as facts. Raw documents are available only as explicitly authorized, "
    "redacted, bounded context packets. "
    "All mutation tools act as codex; they cannot impersonate the user. "
    "Candidate-side BOSS and Zhaopin discovery, login, job reading, application, messaging, "
    "reply, and upload must use the project's dedicated candidate career agent and standalone "
    "serial controller. Generic Codex Browser, Chrome-extension browser control, computer-use, "
    "and ad-hoc Playwright/CDP are prohibited for those platform operations, including when the "
    "user says to open Chrome or log in. If the project controller is unavailable, stop platform "
    "navigation instead of falling back to generic browser control. "
    "Check career_get_status before work and preserve source URLs for research evidence."
)

MCP_READ_ONLY_GATEWAY_METHODS = READ_ONLY_GATEWAY_METHODS | {
    "database_health",
    "status",
}
MCP_LOCAL_WRITE_GATEWAY_METHODS = frozenset(
    {
        "archive_jobs",
        "candidate_apply_preference_draft",
        "candidate_propose_preferences",
        "candidate_submit_document_proposal",
        "create_application_draft",
        "create_database_backup",
        "import_public_job",
        "interview_create_codex_session",
        "interview_submit_codex_ai_answer",
        "interview_submit_codex_evaluation",
        "interview_submit_codex_question_set",
        "interview_submit_codex_report",
        "learning_create_codex_plan",
        "learning_submit_codex_task_proposal",
        "offer_add_codex_sourced_claim",
        "offer_create_codex_draft",
        "offer_submit_document_proposal",
        "record_company_research",
        "record_hr_requirements",
        "record_job_details",
        "resume_create_job_variant",
        "resume_create_master",
        "resume_save_codex_revision",
        "seed_portfolio_next",
        "set_automation_master_switch",
        "sync_job_requirements",
        "workflow_seed_next",
    }
)
MCP_LOCAL_WRITE_CONTROL_METHODS = frozenset(
    {
        "cancel",
        "claim_next",
        "complete",
        "enqueue",
        "fail",
        "renew_claim",
        "submit_artifact",
    }
)


class _DeferredMcpControlGateway:
    def __init__(self, owner: _DeferredMcpGateway) -> None:
        self._owner = owner

    def __getattr__(self, name: str) -> Any:
        if name in READ_ONLY_CONTROL_METHODS:
            return getattr(self._owner.read_gateway.control, name)
        if name in MCP_LOCAL_WRITE_CONTROL_METHODS:
            return getattr(self._owner.write_gateway.control, name)
        raise AttributeError(f"MCP control method is not registered: {name}")


class _DeferredMcpGateway:
    """Route MCP reads without opening a writable repository until a write is called."""

    def __init__(
        self,
        database_path: Path | None,
        injected_gateway: CareerAgentGateway | None,
    ) -> None:
        self._injected_gateway = injected_gateway
        self._database_path = (
            Path(database_path) if database_path is not None else None
        )
        self._read_gateway = (
            CareerDatabaseReadOnlyReader(self._database_path)
            if injected_gateway is None and self._database_path is not None
            else None
        )
        self._write_gateway: CareerAgentGateway | None = None
        self._write_lock = Lock()
        self._control = _DeferredMcpControlGateway(self)

    @property
    def read_gateway(self) -> Any:
        if self._injected_gateway is not None:
            return self._injected_gateway
        if self._read_gateway is None:
            raise RuntimeError("MCP read gateway is unavailable")
        return self._read_gateway

    @property
    def write_gateway(self) -> CareerAgentGateway:
        if self._injected_gateway is not None:
            return self._injected_gateway
        if self._database_path is None:
            raise RuntimeError("MCP write gateway is unavailable")
        if self._write_gateway is None:
            with self._write_lock:
                if self._write_gateway is None:
                    self._write_gateway = CareerAgentGateway(self._database_path)
        return self._write_gateway

    @property
    def control(self) -> Any:
        if self._injected_gateway is not None:
            return self._injected_gateway.control
        return self._control

    def __getattr__(self, name: str) -> Any:
        if self._injected_gateway is not None:
            return getattr(self._injected_gateway, name)
        if name in MCP_READ_ONLY_GATEWAY_METHODS:
            return getattr(self.read_gateway, name)
        if name in MCP_LOCAL_WRITE_GATEWAY_METHODS:
            return getattr(self.write_gateway, name)
        raise AttributeError(f"MCP gateway method is not registered: {name}")


def create_mcp_server(
    database_path: Path | None = None,
    gateway: CareerAgentGateway | None = None,
) -> FastMCP:
    resolved_gateway = _DeferredMcpGateway(
        (
            None if gateway is not None else database_path or career_database_path()
        ),
        gateway,
    )
    server = FastMCP(
        name="AI Career Agent",
        instructions=SERVER_INSTRUCTIONS,
        log_level="WARNING",
    )

    @server.tool(
        name="career_get_status",
        title="读取职业代理状态",
        annotations=READ_ONLY,
    )
    def career_get_status() -> dict[str, Any]:
        """Read capabilities, queues, and the current automation master switch."""
        return resolved_gateway.status()

    @server.tool(
        name="career_set_automation_master_switch",
        title="Set the candidate automation master switch",
        annotations=AUTOMATION_CONTROL_WRITE,
    )
    def career_set_automation_master_switch(
        enabled: bool,
        local_authorization: str,
        authorization_note: str,
    ) -> dict[str, Any]:
        """Turn all candidate-side external automation on or off locally.

        Use only after the user explicitly says to open or close the switch in
        the current conversation. ``local_authorization`` must equal
        ``I_EXPLICITLY_AUTHORIZED_THIS_AUTOMATION_MASTER_SWITCH_CHANGE`` and the
        note must preserve that instruction for the audit trail. The call makes
        no BOSS request, but enabling it authorizes the standalone serial
        controller to apply and communicate until the switch is closed.
        """

        return resolved_gateway.set_automation_master_switch(
            enabled,
            local_authorization=local_authorization,
            authorization_note=authorization_note,
        )

    @server.tool(
        name="candidate_get_profile",
        title="读取候选人职业画像",
        annotations=READ_ONLY,
    )
    def candidate_get_profile() -> dict[str, Any]:
        """Read a minimized candidate profile; direct identity and raw documents are excluded."""
        return resolved_gateway.profile(include_private_details=False)

    @server.tool(
        name="candidate_propose_preferences",
        title="Propose candidate preference changes",
        annotations=LOCAL_WRITE,
    )
    def candidate_propose_preferences(
        expected_preference_fingerprint: str,
        patch: dict[str, Any],
        profile_id: str = "primary",
    ) -> dict[str, Any]:
        """Create an audited local draft only; personalConstraints is excluded."""
        return resolved_gateway.candidate_propose_preferences(
            expected_preference_fingerprint=expected_preference_fingerprint,
            patch=patch,
            profile_id=profile_id,
        )

    @server.tool(
        name="candidate_apply_preference_draft",
        title="Apply an explicitly authorized preference draft",
        annotations=LOCAL_WRITE,
    )
    def candidate_apply_preference_draft(
        draft_id: str,
        expected_preference_fingerprint: str,
        local_authorization: str,
        authorization_note: str,
    ) -> dict[str, Any]:
        """Apply only for an explicit local user request with the fixed phrase.

        ``local_authorization`` must equal
        ``I_EXPLICITLY_AUTHORIZED_THIS_LOCAL_PREFERENCE_CHANGE`` and the note
        must describe the user's local instruction for the audit trail.
        """
        return resolved_gateway.candidate_apply_preference_draft(
            draft_id,
            expected_preference_fingerprint=expected_preference_fingerprint,
            local_authorization=local_authorization,
            authorization_note=authorization_note,
        )

    @server.tool(
        name="career_get_database_health",
        title="检查职业数据库健康",
        annotations=READ_ONLY,
    )
    def career_get_database_health() -> dict[str, Any]:
        """Run a read-only SQLite quick check and return schema/count diagnostics."""
        return resolved_gateway.database_health()

    @server.tool(
        name="candidate_get_strategy",
        title="读取求职策略",
        annotations=READ_ONLY,
    )
    def candidate_get_strategy() -> dict[str, Any]:
        """Build the current evidence-based career search and ranking strategy."""
        return resolved_gateway.strategy()

    @server.tool(
        name="source_documents_list",
        title="列出已授权资料文档",
        annotations=READ_ONLY,
    )
    def source_documents_list(
        owner_type: str,
        owner_id: str = "",
        document_kind: str = "",
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        """List explicitly authorized local documents; never return filesystem paths."""
        return resolved_gateway.source_documents(
            owner_type=owner_type,
            owner_id=owner_id,
            document_kind=document_kind,
            limit=max(1, min(limit, 200)),
        )

    @server.tool(
        name="source_documents_get_context",
        title="读取脱敏资料片段",
        annotations=READ_ONLY,
    )
    def source_documents_get_context(
        document_id: str,
        query: str = "",
        term_codes: list[str] | None = None,
        max_chars: int = 12_000,
        if_none_match: str = "",
    ) -> dict[str, Any]:
        """Read a bounded redacted packet with fingerprints for token-efficient reuse."""
        return resolved_gateway.source_document_context(
            document_id,
            query=query,
            term_codes=term_codes or [],
            max_chars=max(1, min(max_chars, 40_000)),
            if_none_match=if_none_match,
        )

    @server.tool(
        name="candidate_evidence_submit_document_proposal",
        title="保存候选人资料拆解草稿",
        annotations=LOCAL_WRITE,
    )
    def candidate_evidence_submit_document_proposal(
        document_id: str,
        expected_document_fingerprint: str,
        proposal: dict[str, Any],
        profile_id: str = "primary",
    ) -> dict[str, Any]:
        """Save grounded candidate evidence drafts only; Codex cannot confirm them."""
        return resolved_gateway.candidate_submit_document_proposal(
            document_id=document_id,
            expected_document_fingerprint=expected_document_fingerprint,
            proposal=proposal,
            profile_id=profile_id,
        )

    @server.tool(
        name="learning_list_plans",
        title="列出学习训练计划",
        annotations=READ_ONLY,
    )
    def learning_list_plans(profile_id: str = "primary") -> list[dict[str, Any]]:
        """List local learning plans and freshness without raw interview answers."""
        return resolved_gateway.learning_plans(profile_id)

    @server.tool(
        name="learning_get_brief",
        title="读取增量学习简报",
        annotations=READ_ONLY,
    )
    def learning_get_brief(
        plan_id: str,
        known_fingerprint: str = "",
        known_section_fingerprints: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        """Read a compact fingerprinted brief; unchanged context returns notModified."""
        return resolved_gateway.learning_brief(
            plan_id,
            known_fingerprint=known_fingerprint,
            known_section_fingerprints=known_section_fingerprints,
        )

    @server.tool(
        name="learning_get_detail",
        title="按需读取学习详情",
        annotations=READ_ONLY,
    )
    def learning_get_detail(
        plan_id: str,
        kind: str,
        entity_id: str,
    ) -> dict[str, Any]:
        """Read one gap, task, or attempt; raw source text remains excluded."""
        return resolved_gateway.learning_detail(
            plan_id=plan_id,
            kind=kind,
            entity_id=entity_id,
        )

    @server.tool(
        name="learning_create_plan_draft",
        title="创建学习计划草稿",
        annotations=LOCAL_WRITE,
    )
    def learning_create_plan_draft(
        profile_id: str = "primary",
        opportunity_id: str = "",
        weekly_minutes: int = 300,
        duration_days: int = 14,
    ) -> dict[str, Any]:
        """Create a deterministic local draft; Codex cannot activate it."""
        return resolved_gateway.learning_create_codex_plan(
            profile_id=profile_id,
            opportunity_id=opportunity_id,
            weekly_minutes=max(30, min(weekly_minutes, 10_080)),
            duration_days=max(1, min(duration_days, 365)),
        )

    @server.tool(
        name="learning_submit_task_proposal",
        title="保存Codex学习任务草稿",
        annotations=LOCAL_WRITE,
    )
    def learning_submit_task_proposal(
        plan_id: str,
        gap_id: str,
        task_type: str,
        title: str,
        objective: str,
        steps: list[str],
        success_criteria: list[str],
        estimated_minutes: int,
        expected_plan_revision: int,
    ) -> dict[str, Any]:
        """Add one bounded draft task tied to a real learnable gap."""
        return resolved_gateway.learning_submit_codex_task_proposal(
            plan_id=plan_id,
            gap_id=gap_id,
            task_type=task_type,
            title=title,
            objective=objective,
            steps=steps,
            success_criteria=success_criteria,
            estimated_minutes=estimated_minutes,
            expected_plan_revision=expected_plan_revision,
        )

    @server.tool(name="jobs_list", title="检索本地岗位", annotations=READ_ONLY)
    def jobs_list(
        query: str = "",
        status: str = "",
        limit: int = 50,
        include_archived: bool = False,
    ) -> list[dict[str, Any]]:
        """List active local jobs by default; archived history requires an explicit opt-in."""
        return resolved_gateway.jobs(
            query=query,
            status=status,
            limit=max(1, min(limit, 200)),
            include_archived=include_archived,
        )

    @server.tool(
        name="jobs_query",
        title="Query local jobs with structured filters",
        annotations=READ_ONLY,
    )
    def jobs_query(
        filters: dict[str, Any] | None = None,
        sort: list[dict[str, Any]] | None = None,
        limit: int = 50,
    ) -> dict[str, Any]:
        """Filter and sort local jobs; unknown is never zero or an implicit pass."""
        return resolved_gateway.jobs_query(
            filters=filters or {},
            sort=sort or [],
            limit=max(1, min(limit, 200)),
        )

    @server.tool(
        name="jobs_list_filter_presets",
        title="List saved local job filters",
        annotations=READ_ONLY,
    )
    def jobs_list_filter_presets(
        profile_id: str = "primary",
    ) -> list[dict[str, Any]]:
        """Read local saved filter presets without changing their versions."""
        return resolved_gateway.job_filter_presets(profile_id)

    @server.tool(
        name="jobs_get_filter_preset",
        title="Read one saved local job filter",
        annotations=READ_ONLY,
    )
    def jobs_get_filter_preset(preset_id: str) -> dict[str, Any]:
        """Read one preset; saving remains a trusted local UI/API action."""
        return resolved_gateway.job_filter_preset(preset_id)

    @server.tool(name="jobs_get", title="读取岗位完整上下文", annotations=READ_ONLY)
    def jobs_get(opportunity_id: str) -> dict[str, Any]:
        """Read one job, its assessment, sourced evidence, requirements, and local drafts."""
        return resolved_gateway.job(opportunity_id)

    @server.tool(
        name="jobs_get_decision_dossier",
        title="读取统一岗位决策档案",
        annotations=READ_ONLY,
    )
    def jobs_get_decision_dossier(opportunity_id: str) -> dict[str, Any]:
        """Read one attributable dossier; this never browses, submits, or sends."""
        return resolved_gateway.job_decision_dossier(opportunity_id)

    @server.tool(
        name="jobs_record_details",
        title="记录有来源的岗位详情",
        annotations=LOCAL_WRITE,
    )
    def jobs_record_details(
        opportunity_id: str,
        jd_text: str,
        role_responsibilities: str,
        source_url: str,
        source_title: str,
        captured_at: str = "",
        source_type: str = "recruitment_platform",
    ) -> dict[str, object]:
        """Replace mutable JD fields only; preserve job identity and invalidate stale derivations."""
        return resolved_gateway.record_job_details(
            opportunity_id=opportunity_id,
            jd_text=jd_text,
            role_responsibilities=role_responsibilities,
            source_url=source_url,
            source_title=source_title,
            captured_at=captured_at,
            source_type=source_type,
        )

    @server.tool(
        name="jobs_archive_batch",
        title="Archive jobs in batch",
        annotations=LOCAL_WRITE,
    )
    def jobs_archive_batch(
        requests: list[dict[str, str]],
        reason_code: str,
        reason_note: str = "",
    ) -> dict[str, Any]:
        """Archive stale or out-of-scope jobs with CAS checks and cancel pending local work."""
        return resolved_gateway.archive_jobs(
            requests=requests,
            reason_code=reason_code,
            reason_note=reason_note,
        )

    @server.tool(
        name="jobs_import_public_listing",
        title="Import sourced public job",
        annotations=LOCAL_WRITE,
    )
    def jobs_import_public_listing(
        company_name: str,
        job_title: str,
        city: str,
        salary_text: str,
        employment_type: str,
        source: str,
        source_url: str,
        source_title: str,
        jd_text: str,
        captured_at: str,
        published_at: str = "",
        external_id: str = "",
        industry: str = "",
        recruiter_name: str = "",
        recruiter_activity_text: str = "",
        recruiter_activity_observed_at: str = "",
        recruiter_activity_source: str = "",
        search_direction_id: str = "",
        search_direction: str = "",
        discovery_keyword: str = "",
    ) -> dict[str, Any]:
        """Import one current public listing with its source URL and structured JD."""
        return resolved_gateway.import_public_job(
            company_name=company_name,
            job_title=job_title,
            city=city,
            salary_text=salary_text,
            employment_type=employment_type,
            source=source,
            source_url=source_url,
            source_title=source_title,
            jd_text=jd_text,
            captured_at=captured_at,
            published_at=published_at,
            external_id=external_id,
            industry=industry,
            recruiter_name=recruiter_name,
            recruiter_activity_text=recruiter_activity_text,
            recruiter_activity_observed_at=recruiter_activity_observed_at,
            recruiter_activity_source=recruiter_activity_source,
            search_direction_id=search_direction_id,
            search_direction=search_direction,
            discovery_keyword=discovery_keyword,
        )

    @server.tool(
        name="company_get_research_plan",
        title="读取企业调研计划",
        annotations=READ_ONLY,
    )
    def company_get_research_plan(opportunity_id: str) -> dict[str, Any]:
        """Build a source-oriented research plan for the company and selected job."""
        return resolved_gateway.company_research_plan(opportunity_id)

    @server.tool(
        name="company_list_evidence",
        title="读取企业研究证据",
        annotations=READ_ONLY,
    )
    def company_list_evidence(opportunity_id: str) -> list[dict[str, Any]]:
        """List saved sourced research evidence for one opportunity."""
        return resolved_gateway.company_research_evidence(opportunity_id)

    @server.tool(
        name="company_get_candidate_brief",
        title="读取岗位沟通简报",
        annotations=READ_ONLY,
    )
    def company_get_candidate_brief(opportunity_id: str) -> dict[str, Any]:
        """Build the candidate-facing brief used before drafting HR communication."""
        return resolved_gateway.company_candidate_brief(opportunity_id)

    @server.tool(
        name="requirements_list",
        title="读取岗位要求账本",
        annotations=READ_ONLY,
    )
    def requirements_list(opportunity_id: str) -> list[dict[str, Any]]:
        """Read structured requirements and candidate coverage for one job."""
        return resolved_gateway.job_requirements(opportunity_id)

    @server.tool(
        name="requirements_get_intelligence_v2",
        title="Read requirement intelligence v2",
        annotations=READ_ONLY,
    )
    def requirements_get_intelligence_v2(
        opportunity_id: str,
        market_limit: int = 100,
    ) -> dict[str, Any]:
        """Read one job/company/market contract without private profile fields or local paths."""
        return resolved_gateway.requirement_intelligence_workspace(
            opportunity_id,
            market_limit=max(1, min(market_limit, 200)),
        )

    @server.tool(
        name="requirements_get_market_intelligence_v2",
        title="Read bounded market requirement intelligence v2",
        annotations=READ_ONLY,
    )
    def requirements_get_market_intelligence_v2(
        limit: int = 100,
    ) -> dict[str, Any]:
        """Read bounded deduplicated requirement statistics; never search or mutate."""
        return resolved_gateway.requirement_intelligence_market(
            limit=max(1, min(limit, 200)),
        )

    @server.tool(
        name="requirements_get_learning_gaps",
        title="读取跨岗位学习缺口",
        annotations=READ_ONLY,
    )
    def requirements_get_learning_gaps(
        limit: int = 100,
        direction_id: str = "",
    ) -> dict[str, Any]:
        """Aggregate market-frequency gaps, optionally for one career direction."""
        return resolved_gateway.learning_gaps(
            limit=max(1, min(limit, 1000)),
            direction_id=direction_id,
        )

    @server.tool(
        name="applications_get_readiness",
        title="检查投递准备度",
        annotations=READ_ONLY,
    )
    def applications_get_readiness(opportunity_id: str) -> dict[str, Any]:
        """Check verified profile, JD, research, assessment, draft, and approval gates."""
        return resolved_gateway.application_readiness(opportunity_id)

    @server.tool(
        name="applications_list_drafts",
        title="读取投递草稿列表",
        annotations=READ_ONLY,
    )
    def applications_list_drafts(
        opportunity_id: str = "",
    ) -> list[dict[str, Any]]:
        """List local application drafts, optionally limited to one job."""
        return resolved_gateway.application_drafts(opportunity_id)

    @server.tool(
        name="applications_get_draft",
        title="读取投递草稿",
        annotations=READ_ONLY,
    )
    def applications_get_draft(draft_id: str) -> dict[str, Any]:
        """Read one local application draft. This never submits it."""
        return resolved_gateway.application_draft(draft_id)

    @server.tool(name="work_list", title="读取Codex任务队列", annotations=READ_ONLY)
    def work_list(
        status: str = "",
        opportunity_id: str = "",
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        """List auditable work items by status and opportunity."""
        return resolved_gateway.control.list(
            status=status,
            opportunity_id=opportunity_id,
            limit=max(1, min(limit, 200)),
        )

    @server.tool(name="work_get", title="读取Codex任务", annotations=READ_ONLY)
    def work_get(work_item_id: str) -> dict[str, Any]:
        """Read one work item together with its artifacts and audit events."""
        return resolved_gateway.control.get(work_item_id)

    @server.tool(
        name="artifacts_list",
        title="读取Codex产物",
        annotations=READ_ONLY,
    )
    def artifacts_list(
        opportunity_id: str = "",
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        """List structured local artifacts without changing their review status."""
        return resolved_gateway.control.list_artifacts(
            opportunity_id=opportunity_id,
            limit=max(1, min(limit, 200)),
        )

    @server.tool(
        name="work_enqueue",
        title="创建Codex研究或草稿任务",
        annotations=LOCAL_WRITE,
    )
    def work_enqueue(
        work_type: str,
        opportunity_id: str = "",
        conversation_key: str = "",
        priority: int = 50,
        input_payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Create a local read/draft work item. Actor is always codex."""
        return resolved_gateway.control.enqueue(
            work_type=work_type,
            opportunity_id=opportunity_id,
            conversation_key=conversation_key,
            priority=max(0, min(priority, 100)),
            input_payload=input_payload or {},
            actor="codex",
        )

    @server.tool(
        name="work_claim_next",
        title="领取下一项Codex任务",
        annotations=LOCAL_WRITE,
    )
    def work_claim_next(lease_minutes: int = 30) -> dict[str, Any] | None:
        """Atomically claim one task for codex and return its authoritative context."""
        return resolved_gateway.control.claim_next(
            actor="codex",
            lease_minutes=max(1, min(lease_minutes, 240)),
        )

    @server.tool(
        name="work_renew_claim",
        title="续租Codex任务",
        annotations=LOCAL_WRITE,
    )
    def work_renew_claim(
        work_item_id: str,
        claim_token: str,
        lease_minutes: int = 30,
    ) -> dict[str, Any]:
        """Renew the exact claim token before a long-running task expires."""
        return resolved_gateway.control.renew_claim(
            work_item_id,
            actor="codex",
            claim_token=claim_token,
            lease_minutes=max(1, min(lease_minutes, 240)),
        )

    @server.tool(
        name="work_submit_artifact",
        title="写回Codex结构化产物",
        annotations=LOCAL_WRITE,
    )
    def work_submit_artifact(
        work_item_id: str,
        claim_token: str,
        artifact_type: str,
        content_payload: dict[str, Any],
    ) -> dict[str, Any]:
        """Save an audited local artifact for a task claimed by codex."""
        return resolved_gateway.control.submit_artifact(
            work_item_id,
            actor="codex",
            claim_token=claim_token,
            artifact_type=artifact_type,
            content_payload=content_payload,
        )

    @server.tool(
        name="work_complete",
        title="完成Codex任务",
        annotations=LOCAL_WRITE,
    )
    def work_complete(
        work_item_id: str,
        claim_token: str,
        result_payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Complete a task claimed by codex and persist its result summary."""
        return resolved_gateway.control.complete(
            work_item_id,
            actor="codex",
            claim_token=claim_token,
            result_payload=result_payload or {},
        )

    @server.tool(
        name="work_fail",
        title="标记Codex任务失败",
        annotations=LOCAL_WRITE,
    )
    def work_fail(
        work_item_id: str,
        claim_token: str,
        reason: str,
    ) -> dict[str, Any]:
        """Fail a task claimed by codex with an auditable concrete reason."""
        return resolved_gateway.control.fail(
            work_item_id,
            actor="codex",
            claim_token=claim_token,
            reason=reason,
        )

    @server.tool(
        name="work_cancel",
        title="取消Codex任务",
        annotations=LOCAL_WRITE,
    )
    def work_cancel(
        work_item_id: str,
        reason: str = "",
        claim_token: str = "",
    ) -> dict[str, Any]:
        """Cancel a pending or codex-owned claimed task; cannot impersonate the user."""
        return resolved_gateway.control.cancel(
            work_item_id,
            actor="codex",
            reason=reason,
            claim_token=claim_token,
        )

    @server.tool(
        name="company_record_evidence",
        title="保存有来源的企业研究证据",
        annotations=LOCAL_WRITE,
    )
    def company_record_evidence(
        opportunity_id: str,
        category: str,
        source_url: str,
        source_title: str,
        summary: str,
        confidence: int = 70,
        stance: str = "neutral",
        claim_type: str = "reported_claim",
        source_type: str = "public_web",
        source_tier: str = "secondary",
        published_at: str = "",
        source_excerpt: str = "",
        scope: str = "",
    ) -> dict[str, Any]:
        """Save one sourced research fact and rescore related jobs; URL is required."""
        return resolved_gateway.record_company_research(
            opportunity_id=opportunity_id,
            category=category,
            source_url=source_url,
            source_title=source_title,
            summary=summary,
            confidence=max(0, min(confidence, 100)),
            stance=stance,
            claim_type=claim_type,
            source_type=source_type,
            source_tier=source_tier,
            published_at=published_at,
            source_excerpt=source_excerpt,
            scope=scope,
        )

    @server.tool(
        name="requirements_sync",
        title="同步岗位要求账本",
        annotations=LOCAL_WRITE,
    )
    def requirements_sync(opportunity_id: str) -> dict[str, Any]:
        """Parse the saved JD into a local structured requirement ledger."""
        return resolved_gateway.sync_job_requirements(opportunity_id)

    @server.tool(
        name="requirements_record_hr_message",
        title="记录HR聊天补充要求",
        annotations=LOCAL_WRITE,
    )
    def requirements_record_hr_message(
        opportunity_id: str,
        message_text: str,
    ) -> dict[str, Any]:
        """Extract local requirements from pasted HR text; never send a message."""
        return resolved_gateway.record_hr_requirements(
            opportunity_id,
            message_text,
        )

    @server.tool(
        name="applications_create_draft",
        title="生成岗位投递草稿",
        annotations=LOCAL_WRITE,
    )
    def applications_create_draft(opportunity_id: str) -> dict[str, Any]:
        """Create a local tailored resume/message draft after readiness checks; never submit."""
        return resolved_gateway.create_application_draft(opportunity_id)

    @server.tool(
        name="workflow_get_plan",
        title="读取岗位确定性工作流",
        annotations=READ_ONLY,
    )
    def workflow_get_plan(opportunity_id: str) -> dict[str, Any]:
        """Compute the next safe step from authoritative local state."""
        return resolved_gateway.workflow_plan(opportunity_id)

    @server.tool(
        name="workflow_seed_next",
        title="创建下一项安全工作",
        annotations=LOCAL_WRITE,
    )
    def workflow_seed_next(opportunity_id: str) -> dict[str, Any]:
        """Idempotently seed only a read/draft task; never cross the human gate."""
        return resolved_gateway.workflow_seed_next(opportunity_id)

    @server.tool(
        name="workflow_get_portfolio_plan",
        title="读取岗位池下一步规划",
        annotations=READ_ONLY,
    )
    def workflow_get_portfolio_plan(limit: int = 20) -> dict[str, Any]:
        """Rank the next safe local tasks without requiring an opportunity id."""
        return resolved_gateway.portfolio_plan(limit)

    @server.tool(
        name="workflow_seed_portfolio_next",
        title="创建岗位池下一项安全工作",
        annotations=LOCAL_WRITE,
    )
    def workflow_seed_portfolio_next(limit: int = 20) -> dict[str, Any]:
        """Seed one ranked read/draft task; never approve, submit, or send."""
        return resolved_gateway.seed_portfolio_next(limit)

    @server.tool(
        name="career_create_database_backup",
        title="创建职业数据库备份",
        annotations=LOCAL_WRITE,
    )
    def career_create_database_backup() -> dict[str, Any]:
        """Create a consistent local SQLite backup in the application backup folder."""
        return resolved_gateway.create_database_backup()

    @server.tool(
        name="resume_studio_list_documents",
        title="读取简历工作台文档",
        annotations=READ_ONLY,
    )
    def resume_studio_list_documents(
        profile_id: str = "primary",
    ) -> list[dict[str, Any]]:
        """List local resume masters and job variants; never approve or export externally."""
        return resolved_gateway.resume_documents(profile_id)

    @server.tool(
        name="resume_studio_list_revisions",
        title="读取简历修订历史",
        annotations=READ_ONLY,
    )
    def resume_studio_list_revisions(resume_id: str) -> list[dict[str, Any]]:
        """List immutable revisions for one local resume document."""
        return resolved_gateway.resume_revisions(resume_id)

    @server.tool(
        name="resume_studio_get_revision",
        title="读取简历修订与审计",
        annotations=READ_ONLY,
    )
    def resume_studio_get_revision(revision_id: str) -> dict[str, Any]:
        """Read one revision plus fact-integrity and ATS audits; Codex cannot approve it."""
        return resolved_gateway.resume_revision(revision_id)

    @server.tool(
        name="resume_studio_create_master",
        title="创建或刷新简历事实母版",
        annotations=LOCAL_WRITE,
    )
    def resume_studio_create_master(profile_id: str = "primary") -> dict[str, Any]:
        """Create or refresh a local fact-bound resume master; never approve or submit it."""
        return resolved_gateway.resume_create_master(profile_id)

    @server.tool(
        name="resume_studio_create_job_variant",
        title="创建岗位定制简历",
        annotations=LOCAL_WRITE,
    )
    def resume_studio_create_job_variant(
        opportunity_id: str,
        base_revision_id: str = "",
    ) -> dict[str, Any]:
        """Create a local job variant from a current fact master; never approve or submit it."""
        return resolved_gateway.resume_create_job_variant(
            opportunity_id,
            base_revision_id=base_revision_id,
        )

    @server.tool(
        name="resume_studio_save_revision",
        title="保存 Codex 简历修订",
        annotations=LOCAL_WRITE,
    )
    def resume_studio_save_revision(
        resume_id: str,
        expected_head_revision_id: str,
        content: dict[str, Any],
    ) -> dict[str, Any]:
        """Save Codex blocks as a new audited revision with fact review required; never approve."""
        return resolved_gateway.resume_save_codex_revision(
            resume_id=resume_id,
            expected_head_revision_id=expected_head_revision_id,
            content=content,
        )

    @server.tool(
        name="resume_studio_diff",
        title="比较两版简历",
        annotations=READ_ONLY,
    )
    def resume_studio_diff(
        from_revision_id: str,
        to_revision_id: str,
    ) -> dict[str, Any]:
        """Read a structured block-level diff between revisions of the same resume."""
        return resolved_gateway.resume_diff(from_revision_id, to_revision_id)

    @server.tool(
        name="interview_lab_list_sessions",
        title="读取模拟面试会话",
        annotations=READ_ONLY,
    )
    def interview_lab_list_sessions(
        opportunity_id: str = "",
    ) -> list[dict[str, Any]]:
        """List local interview sessions and freshness state."""
        return resolved_gateway.interview_sessions(opportunity_id)

    @server.tool(
        name="interview_lab_get_session",
        title="读取模拟面试会话详情",
        annotations=READ_ONLY,
    )
    def interview_lab_get_session(session_id: str) -> dict[str, Any]:
        """Read one interview session without exposing an unfinished hidden rubric."""
        return resolved_gateway.interview_session(session_id)

    @server.tool(
        name="interview_lab_get_context",
        title="读取模拟面试安全上下文",
        annotations=READ_ONLY,
    )
    def interview_lab_get_context(session_id: str) -> dict[str, Any]:
        """Read minimized confirmed facts and valid references; raw private sources are excluded."""
        return resolved_gateway.interview_context(session_id)

    @server.tool(
        name="interview_lab_create_session",
        title="创建 Codex 模拟面试或人才评估会话",
        annotations=LOCAL_WRITE,
    )
    def interview_lab_create_session(
        opportunity_id: str,
        mode: str,
        session_purpose: str = "practice",
        round_type: str = "comprehensive",
        difficulty: str = "normal",
        question_count: int = 5,
        model: str = "codex_local",
    ) -> dict[str, Any]:
        """Create a local session, including HR assessment, without human impersonation."""
        return resolved_gateway.interview_create_codex_session(
            opportunity_id=opportunity_id,
            mode=mode,
            session_purpose=session_purpose,
            round_type=round_type,
            difficulty=difficulty,
            question_count=question_count,
            model=model,
        )

    @server.tool(
        name="interview_lab_submit_question_set",
        title="保存 Codex 面试题库",
        annotations=LOCAL_WRITE,
    )
    def interview_lab_submit_question_set(
        session_id: str,
        question_set: dict[str, Any],
    ) -> dict[str, Any]:
        """Validate references and save a structured question set through InterviewLabService."""
        return resolved_gateway.interview_submit_codex_question_set(
            session_id,
            question_set,
        )

    @server.tool(
        name="interview_lab_submit_ai_answer",
        title="保存 Codex 候选人示范回答",
        annotations=LOCAL_WRITE,
    )
    def interview_lab_submit_ai_answer(
        session_id: str,
        question_id: str,
        ai_answer: dict[str, Any],
    ) -> dict[str, Any]:
        """Save only an ai_candidate answer in AI-demo mode; never impersonate the user."""
        return resolved_gateway.interview_submit_codex_ai_answer(
            session_id=session_id,
            question_id=question_id,
            ai_answer=ai_answer,
        )

    @server.tool(
        name="interview_lab_submit_evaluation",
        title="保存 Codex 六维面试评分",
        annotations=LOCAL_WRITE,
    )
    def interview_lab_submit_evaluation(
        session_id: str,
        answer_turn_id: str,
        evaluation: dict[str, Any],
    ) -> dict[str, Any]:
        """Validate evidence and recompute the six-dimension total locally before saving."""
        return resolved_gateway.interview_submit_codex_evaluation(
            session_id=session_id,
            answer_turn_id=answer_turn_id,
            evaluation=evaluation,
        )

    @server.tool(
        name="interview_lab_submit_report",
        title="保存 Codex 面试复盘报告",
        annotations=LOCAL_WRITE,
    )
    def interview_lab_submit_report(
        session_id: str,
        report: dict[str, Any],
    ) -> dict[str, Any]:
        """Complete a fully evaluated local session with a validated report; never send externally."""
        return resolved_gateway.interview_submit_codex_report(session_id, report)

    @server.tool(
        name="offer_desk_list_packages",
        title="读取 Offer 决策包",
        annotations=READ_ONLY,
    )
    def offer_desk_list_packages() -> list[dict[str, Any]]:
        """List local Offer packages and immutable version summaries."""
        return resolved_gateway.offer_packages()

    @server.tool(
        name="offer_desk_get_package",
        title="读取 Offer 包及版本",
        annotations=READ_ONLY,
    )
    def offer_desk_get_package(offer_id: str) -> dict[str, Any]:
        """Read one Offer package and all versions without changing review state."""
        return resolved_gateway.offer_package(offer_id)

    @server.tool(
        name="offer_desk_get_version",
        title="读取 Offer 条款与决议",
        annotations=READ_ONLY,
    )
    def offer_desk_get_version(offer_version_id: str) -> dict[str, Any]:
        """Read version claims, user resolutions, and an existing scenario; never review or confirm."""
        return resolved_gateway.offer_version(offer_version_id)

    @server.tool(
        name="offer_desk_create_draft",
        title="创建 Codex Offer 草稿",
        annotations=LOCAL_WRITE,
    )
    def offer_desk_create_draft(
        opportunity_id: str = "",
        offer_id: str = "",
        source_label: str = "",
        source_fingerprint: str = "",
    ) -> dict[str, Any]:
        """Create a new local Offer package or revision draft; never review, resolve, or confirm it."""
        return resolved_gateway.offer_create_codex_draft(
            opportunity_id=opportunity_id,
            offer_id=offer_id,
            source_label=source_label,
            source_fingerprint=source_fingerprint,
        )

    @server.tool(
        name="offer_desk_add_sourced_claim",
        title="保存 Codex Offer 来源条款",
        annotations=LOCAL_WRITE,
    )
    def offer_desk_add_sourced_claim(
        offer_version_id: str,
        term_code: str,
        value: Any,
        claim_type: str,
        source_type: str,
        source_reference: str,
        source_excerpt: str = "",
        confidence: int = 80,
    ) -> dict[str, Any]:
        """Add an unreviewed sourced claim only; Codex cannot review, resolve, or confirm it."""
        return resolved_gateway.offer_add_codex_sourced_claim(
            offer_version_id=offer_version_id,
            term_code=term_code,
            value=value,
            claim_type=claim_type,
            source_type=source_type,
            source_reference=source_reference,
            source_excerpt=source_excerpt,
            confidence=max(0, min(confidence, 100)),
        )

    @server.tool(
        name="offer_desk_submit_document_proposal",
        title="保存Offer文档条款草稿",
        annotations=LOCAL_WRITE,
    )
    def offer_desk_submit_document_proposal(
        offer_version_id: str,
        document_id: str,
        expected_document_fingerprint: str,
        claims: list[dict[str, Any]],
        document_source_type: str = "offer_document",
    ) -> dict[str, Any]:
        """Atomically save grounded unreviewed claims; never review, resolve, or confirm."""
        return resolved_gateway.offer_submit_document_proposal(
            offer_version_id=offer_version_id,
            document_id=document_id,
            expected_document_fingerprint=expected_document_fingerprint,
            claims=claims,
            document_source_type=document_source_type,
        )

    @server.tool(
        name="offer_desk_calculate",
        title="测算已确认 Offer",
        annotations=READ_ONLY,
    )
    def offer_desk_calculate(offer_version_id: str) -> dict[str, Any]:
        """Calculate deterministic metrics for a user-confirmed Offer without changing local data."""
        return resolved_gateway.offer_calculate(offer_version_id)

    @server.tool(
        name="offer_desk_compare",
        title="只读比较已确认 Offer",
        annotations=READ_ONLY,
    )
    def offer_desk_compare(
        offer_version_ids: list[str],
        profile_id: str = "primary",
    ) -> dict[str, Any]:
        """Compare confirmed versions using already-saved user preferences and scenarios only."""
        return resolved_gateway.offer_compare(
            offer_version_ids,
            profile_id=profile_id,
        )

    return server
