from __future__ import annotations

from candidate_platform_plugins import PlatformPluginRegistry

from .application_readiness import ApplicationReadinessService
from .career_store import CareerRepository


class BrowserApplicationWorkflowService:
    def __init__(
        self,
        repository: CareerRepository,
        plugin_registry: PlatformPluginRegistry | None = None,
    ) -> None:
        self.repository = repository
        self.plugin_registry = plugin_registry or PlatformPluginRegistry()

    def plan(self, opportunity_id: str) -> dict[str, object]:
        opportunity = self.repository.get_opportunity(opportunity_id)
        if opportunity is None:
            raise ValueError("岗位不存在")
        readiness = ApplicationReadinessService(self.repository).evaluate(opportunity_id)
        has_url = bool(opportunity.source_url.strip())
        platform_plugin = self.plugin_registry.resolve_url(opportunity.source_url)
        plugin_ready = platform_plugin is not None
        approved = any(
            item.get("id") == "user_approval" and item.get("status") == "pass"
            for item in readiness["checks"]
        )
        steps = [
            {
                "step": "open_job",
                "label": "打开目标岗位",
                "status": "preflight_ready" if has_url else "blocked",
                "reason": "已有岗位链接" if has_url else "缺少岗位链接",
            },
            {
                "step": "favorite_job",
                "label": "收藏岗位",
                "status": "awaiting_dom_preflight" if has_url else "blocked",
                "reason": "需在目标岗位页唯一识别收藏按钮" if has_url else "缺少岗位链接",
            },
            {
                "step": "follow_company",
                "label": "关注公司",
                "status": "awaiting_dom_preflight" if has_url else "blocked",
                "reason": "需在目标公司页唯一识别关注按钮" if has_url else "缺少岗位链接",
            },
            {
                "step": "prepare_application",
                "label": "准备专属简历与首轮沟通",
                "status": "ready" if readiness["draftReady"] else "blocked",
                "reason": (
                    "核心资料已具备"
                    if readiness["draftReady"]
                    else "；".join(str(item) for item in readiness["blockers"][:3])
                ),
            },
            {
                "step": "resolve_platform_plugin",
                "label": "匹配招聘平台插件",
                "status": "ready" if plugin_ready else "blocked",
                "reason": (
                    f"已匹配 {platform_plugin.display_name} {platform_plugin.version}"
                    if platform_plugin
                    else "没有匹配该岗位网址的已启用国内平台插件"
                ),
            },
            {
                "step": "submit_application",
                "label": "提交简历/投递",
                "status": (
                    "awaiting_dom_preflight"
                    if approved and plugin_ready
                    else "blocked"
                ),
                "reason": (
                    "草稿已批准且平台插件已匹配，仍需生成提交前预览"
                    if approved and plugin_ready
                    else (
                        "岗位网址没有可用平台插件"
                        if approved and not plugin_ready
                        else "缺少逐岗位批准草稿"
                    )
                ),
            },
            {
                "step": "contact_hr",
                "label": "联系HR",
                "status": "awaiting_dom_preflight" if approved else "blocked",
                "reason": "草稿已批准，仍需收件人预检" if approved else "缺少逐岗位批准草稿",
            },
        ]
        return {
            "opportunityId": opportunity_id,
            "companyName": opportunity.company_name,
            "jobTitle": opportunity.job_title,
            "targetUrl": opportunity.source_url,
            "executionMode": "dry_run",
            "liveExecutionEnabled": False,
            "platformPlugin": (
                platform_plugin.public_payload()
                if platform_plugin is not None
                else None
            ),
            "platformPluginWarnings": list(self.plugin_registry.warnings),
            "applicationPreviewEnabled": plugin_ready,
            "executor": {
                "upstreamBase": "LangHire",
                "upstreamCommit": "e43d8faeaabe330a42697f02404580488d12088a",
                "browserUseVersion": "0.12.9",
                "mode": "preview_only",
                "supportedExecutionCommands": [
                    "run-preview",
                    "run-review-session",
                    "run-auto",
                ],
                "requiresIsolatedRuntime": True,
                "guardedClickEnabled": True,
                "guardedSensitiveInputEnabled": True,
                "oneTimeApprovalGrantEnabled": True,
                "boundedAutomationCampaignEnabled": True,
                "liveSubmitEnabled": False,
            },
            "steps": steps,
        }
