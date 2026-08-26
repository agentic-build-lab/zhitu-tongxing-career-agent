from __future__ import annotations

from dataclasses import asdict
from hashlib import sha256
from pathlib import Path
from urllib.parse import urlparse
import json

from candidate_platform_plugins import (
    ExecutionApprovalGrant,
    GLOBAL_EXTERNAL_WRITE_ENABLE_CONFIRMATION,
    PlatformExecutionApprovalStore,
    PlatformPluginRegistry,
    PlatformProceduralMemoryStore,
)

from .application_draft import ApplicationDraftService
from .career_store import CareerRepository
from .job_listing_status import is_recommendation_eligible_listing_status


MAX_RESUME_BYTES = 10 * 1024 * 1024
ALLOWED_RESUME_SUFFIXES = frozenset({".pdf", ".docx"})


def _file_sha256(path: Path) -> str:
    digest = sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


class PlatformApplicationPreviewService:
    """Bind one approved local draft to one declarative platform preview."""

    def __init__(
        self,
        repository: CareerRepository,
        *,
        plugin_registry: PlatformPluginRegistry | None = None,
        memory_store: PlatformProceduralMemoryStore | None = None,
        approval_store: PlatformExecutionApprovalStore | None = None,
    ) -> None:
        self.repository = repository
        self.plugin_registry = plugin_registry or PlatformPluginRegistry()
        self.memory_store = memory_store or PlatformProceduralMemoryStore(
            repository.path.with_name("candidate_platform_memory.sqlite3")
        )
        self.approval_store = approval_store or PlatformExecutionApprovalStore(
            repository.path.with_name("candidate_execution_approvals.sqlite3")
        )

    @staticmethod
    def _resume_attachment(resume_path: Path | None) -> dict[str, object]:
        if resume_path is None:
            return {
                "available": False,
                "path": "",
                "sha256": "",
                "sizeBytes": 0,
                "blocker": "没有提供待上传的 PDF 或 Word 简历；仍可生成页面预览",
            }
        resolved = resume_path.resolve(strict=True)
        if resolved.suffix.casefold() not in ALLOWED_RESUME_SUFFIXES:
            raise ValueError("投递附件只允许 PDF 或 DOCX")
        size = resolved.stat().st_size
        if size <= 0 or size > MAX_RESUME_BYTES:
            raise ValueError("投递附件必须大于0字节且不能超过10MB")
        return {
            "available": True,
            "path": str(resolved),
            "sha256": _file_sha256(resolved),
            "sizeBytes": size,
            "blocker": "",
        }

    def create(
        self,
        draft_id: str,
        *,
        resume_path: Path | None = None,
        qa_bank: dict[str, str] | None = None,
        automation_campaign_id: str = "",
    ) -> dict[str, object]:
        draft_payload = ApplicationDraftService(self.repository).get(draft_id)
        draft = self.repository.get_application_draft(draft_id)
        if draft is None:
            raise ValueError("投递草稿不存在")
        opportunity = self.repository.get_opportunity(draft.opportunity_id)
        if opportunity is None:
            raise ValueError("投递草稿关联岗位不存在")
        if (
            not is_recommendation_eligible_listing_status(
                opportunity.listing_status
            )
            or opportunity.data_quality_state == "stale"
        ):
            raise ValueError(
                opportunity.listing_status_reason
                or "岗位未核验为当前公开在招，禁止生成平台投递预览"
            )
        plugin = self.plugin_registry.resolve_url(opportunity.source_url)
        if plugin is None:
            raise ValueError("岗位网址没有匹配的已启用国内平台插件")
        campaign_id = automation_campaign_id.strip()
        authorization_mode = "interactive"
        if campaign_id:
            current_fields = (
                "contentCurrent",
                "sourceCurrent",
                "profileCurrent",
                "analysisContextCurrent",
                "resumeRevisionCurrent",
            )
            if not all(draft_payload.get(field) is True for field in current_fields):
                raise ValueError("自动模式不能使用已经过期或事实发生变化的岗位草稿")
            campaign = self.approval_store.find_matching_automation_campaign(
                plugin_name=plugin.name,
                target_url=opportunity.source_url,
                job_title=opportunity.job_title,
                campaign_id=campaign_id,
                action_kind="application",
            )
            if campaign is None:
                raise ValueError("自动授权不再覆盖该平台、岗位关键词或剩余额度")
            authorization_mode = "automation_campaign"
        elif not draft_payload["approvalCurrent"]:
            raise ValueError(
                "只有当前有效的逐岗位批准草稿，或有效自动授权覆盖的草稿，"
                "才能生成平台预填请求"
            )
        campaign_execution = authorization_mode == "automation_campaign"
        attachment = self._resume_attachment(resume_path)
        profile = asdict(self.repository.load_profile())
        memories = self.memory_store.render_context(opportunity.source_url)
        source_url_provenance = opportunity.field_provenance.get("source_url", {})
        user_opened_snapshot = (
            isinstance(source_url_provenance, dict)
            and source_url_provenance.get("userOpenedSnapshot") is True
        )
        campaign_bound_exact_target_snapshot = (
            isinstance(source_url_provenance, dict)
            and source_url_provenance.get("campaignBoundExactTargetSnapshot") is True
            and bool(campaign_id)
            and source_url_provenance.get("campaignId") == campaign_id
        )
        prompt = plugin.render_application_preview(
            job={
                "url": opportunity.source_url,
                "title": opportunity.job_title,
                "company": opportunity.company_name,
            },
            profile=profile,
            qa_bank=qa_bank or {},
            resume_path=str(attachment["path"]),
            cover_letter=draft.message_draft,
            memories=memories,
            user_opened_snapshot=user_opened_snapshot,
            campaign_bound_exact_target_snapshot=(
                campaign_bound_exact_target_snapshot or campaign_execution
            ),
        )
        access_request_fingerprint = sha256(
            (
                "application|"
                + draft.draft_id
                + "|"
                + str(draft.version)
                + "|"
                + draft.content_hash
                + "|"
                + draft.source_fingerprint
            ).encode("utf-8")
        ).hexdigest()
        binding = {
            "draftId": draft.draft_id,
            "draftVersion": draft.version,
            "draftContentHash": draft.content_hash,
            "opportunityId": opportunity.opportunity_id,
            "sourceFingerprint": draft.source_fingerprint,
            "profileFingerprint": draft.profile_fingerprint,
            "analysisContextFingerprint": draft.analysis_context_fingerprint,
            "pluginName": plugin.name,
            "pluginVersion": plugin.version,
            "targetUrl": opportunity.source_url,
            "jobTitle": opportunity.job_title,
            "companyName": opportunity.company_name,
            "resumeSha256": str(attachment["sha256"]),
            "taskPromptSha256": sha256(prompt.encode("utf-8")).hexdigest(),
            "expectedActionKind": "application",
            "expectedOutcomeTextSha256": "",
            "authorizationMode": authorization_mode,
            "automationCampaignId": campaign_id,
            "accessControlDatabasePath": str(self.approval_store.database_path),
            "automationControlDatabasePath": str(
                self.repository.path.with_name("candidate_automation.sqlite3")
            ),
            "accessEntryPoint": "candidate_application_executor:application",
            "accessRequestFingerprint": access_request_fingerprint,
        }
        preview_id = sha256(
            json.dumps(
                binding,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
        ).hexdigest()
        return {
            "previewId": preview_id,
            "opportunityId": opportunity.opportunity_id,
            "draftId": draft.draft_id,
            "plugin": plugin.public_payload(),
            "attachment": attachment,
            "approvalBinding": binding,
            "approvalDatabasePath": str(self.approval_store.database_path),
            "taskPrompt": prompt,
            "executionMode": (
                "campaign_authorized_single_write"
                if campaign_execution
                else "preview_only"
            ),
            "allowedEffects": (
                [
                    "读取并重新核对精确目标页面",
                    "填写已确认字段并选择绑定附件",
                    "消费自动授权后执行一次绑定申请动作",
                ]
                if campaign_execution
                else [
                    "读取目标页面",
                    "填写未提交字段",
                    "选择已绑定附件",
                    "生成最终动作前预览",
                ]
            ),
            "blockedEffects": (
                [
                    "执行第二次或非绑定外写",
                    "读取或代填验证码",
                    "绕过真人验证或风控",
                    "创建、切换或重置平台账号",
                ]
                if campaign_execution
                else [
                    "提交申请",
                    "发送简历",
                    "发送HR消息",
                    "读取邮箱验证码",
                    "创建或重置平台账号",
                ]
            ),
            "liveSubmitEnabled": campaign_execution,
            "nextStep": (
                "使用 run-auto；匹配当天自动授权时无需逐岗位确认"
                if authorization_mode == "automation_campaign"
                else "在隔离网页执行器中运行预览；到最终动作前停止并由用户核对"
            ),
        }

    def register_execution_result(
        self,
        *,
        request_payload: dict[str, object],
        result_payload: dict[str, object],
    ) -> dict[str, object]:
        draft_id = str(request_payload.get("draftId", "")).strip()
        attachment = request_payload.get("attachment")
        if not isinstance(attachment, dict):
            raise ValueError("执行请求缺少附件绑定")
        resume_path = (
            Path(str(attachment.get("path", "")).strip())
            if attachment.get("available") is True
            else None
        )
        request_binding = request_payload.get("approvalBinding")
        automation_campaign_id = (
            str(request_binding.get("automationCampaignId", "")).strip()
            if isinstance(request_binding, dict)
            else ""
        )
        current_request = self.create(
            draft_id,
            resume_path=resume_path,
            automation_campaign_id=automation_campaign_id,
        )
        request_preview_id = str(request_payload.get("previewId", "")).strip()
        if request_preview_id != current_request["previewId"]:
            raise ValueError("执行请求已经过期，岗位、草稿、画像、插件或附件已变化")
        if result_payload.get("request_preview_id") != request_preview_id:
            raise ValueError("执行结果不属于当前平台预填请求")
        if result_payload.get("binding_hash") != request_preview_id:
            raise ValueError("执行结果批准绑定与当前预览不一致")
        if result_payload.get("target_url") != current_request["approvalBinding"]["targetUrl"]:
            raise ValueError("执行结果目标岗位与当前批准草稿不一致")
        if result_payload.get("current_url") != result_payload.get("target_url"):
            raise ValueError("执行器停留页面不是当前批准岗位网址")
        if result_payload.get("ready_for_review") is not True:
            raise ValueError("执行结果没有达到可审查状态")
        if int(result_payload.get("final_control_count", 0)) != 1:
            raise ValueError("最终外部动作控件必须唯一")
        final_control = result_payload.get("final_control")
        if not isinstance(final_control, dict):
            raise ValueError("执行结果缺少最终控件快照")
        page_snapshot_hash = str(
            result_payload.get("page_snapshot_hash", "")
        ).strip()
        final_control_hash = str(
            result_payload.get("final_control_hash", "")
        ).strip()
        if final_control.get("controlHash") != final_control_hash:
            raise ValueError("最终控件快照哈希不一致")
        execution_preview_id = self.approval_store.execution_preview_id(
            request_preview_id=request_preview_id,
            binding_hash=request_preview_id,
            page_snapshot_hash=page_snapshot_hash,
            final_control_hash=final_control_hash,
        )
        if result_payload.get("execution_preview_id") != execution_preview_id:
            raise ValueError("执行结果标识与页面快照不一致")
        stored = self.approval_store.get(execution_preview_id)
        if stored is None:
            raise ValueError("可信审批数据库中没有该执行器登记的网页预览")
        if stored["status"] != "awaiting_review" or stored["ready"] is not True:
            raise ValueError("可信网页预览当前不可批准")
        expected_values = (
            (stored["requestPreviewId"], request_preview_id),
            (stored["bindingHash"], request_preview_id),
            (stored["pageSnapshotHash"], page_snapshot_hash),
            (stored["finalControlHash"], final_control_hash),
            (stored["targetUrl"], result_payload["current_url"]),
            (stored["finalControl"], final_control),
        )
        if any(left != right for left, right in expected_values):
            raise ValueError("结果文件与可信审批数据库中的网页快照不一致")
        return stored

    def approve_execution(
        self,
        *,
        request_payload: dict[str, object],
        result_payload: dict[str, object],
        confirmation: str = "",
        trusted_desktop_confirmation: bool = False,
    ) -> ExecutionApprovalGrant:
        registered = self.register_execution_result(
            request_payload=request_payload,
            result_payload=result_payload,
        )
        return self.approval_store.approve(
            str(registered["executionPreviewId"]),
            confirmation=confirmation,
            expected_binding_hash=str(request_payload["previewId"]),
            trusted_desktop_confirmation=trusted_desktop_confirmation,
        )

    def write_execution_grant(
        self,
        *,
        request_payload: dict[str, object],
        result_payload: dict[str, object],
        confirmation: str = "",
        trusted_desktop_confirmation: bool = False,
    ) -> Path:
        expected_database = self.approval_store.database_path.resolve()
        result_database = Path(
            str(result_payload.get("approvalDatabasePath", "")).strip()
        ).resolve()
        if result_database != expected_database:
            raise ValueError("执行结果没有使用当前桌面端的可信审批数据库")
        execution_preview_id = str(
            result_payload.get("execution_preview_id", "")
        ).strip()
        expected_grant_file = expected_database.parent / (
            f"execution_{execution_preview_id}.grant.json"
        )
        result_grant_file = Path(
            str(result_payload.get("grantFile", "")).strip()
        ).resolve()
        if result_grant_file != expected_grant_file.resolve():
            raise ValueError("执行结果要求写入的审批凭证位置不可信")
        grant = self.approve_execution(
            request_payload=request_payload,
            result_payload=result_payload,
            confirmation=confirmation,
            trusted_desktop_confirmation=trusted_desktop_confirmation,
        )
        grant_payload = {
            "executionPreviewId": grant.execution_preview_id,
            "token": grant.token,
            "expiresAt": grant.expires_at,
            "bindingHash": grant.binding_hash,
            "pageSnapshotHash": grant.page_snapshot_hash,
            "finalControlHash": grant.final_control_hash,
        }
        expected_grant_file.parent.mkdir(parents=True, exist_ok=True)
        temporary_path = expected_grant_file.with_suffix(".grant.json.tmp")
        temporary_path.write_text(
            json.dumps(grant_payload, ensure_ascii=False, separators=(",", ":")),
            encoding="utf-8",
        )
        temporary_path.replace(expected_grant_file)
        return expected_grant_file

    def create_automation_campaign(
        self,
        *,
        opportunity_id: str,
        job_title_terms: list[str],
        expires_at: str,
        max_applications: int,
        max_hr_messages: int,
    ) -> dict[str, object]:
        opportunity = self.repository.get_opportunity(opportunity_id)
        if opportunity is None:
            raise ValueError("自动授权需要一个已保存的平台岗位作为范围基准")
        plugin = self.plugin_registry.resolve_url(opportunity.source_url)
        if plugin is None:
            raise ValueError("当前岗位没有匹配的已启用国内平台插件")
        host = (urlparse(opportunity.source_url).hostname or "").casefold()
        allowed_domain = next(
            (
                domain
                for domain in plugin.allowed_domains
                if host == domain or host.endswith(f".{domain}")
            ),
            plugin.allowed_domains[0],
        )
        return self.approval_store.create_automation_campaign(
            plugin_name=plugin.name,
            allowed_domain=allowed_domain,
            job_title_terms=job_title_terms,
            expires_at=expires_at,
            max_applications=max_applications,
            max_hr_messages=max_hr_messages,
        )

    def list_automation_campaigns(
        self,
        *,
        include_inactive: bool = True,
    ) -> list[dict[str, object]]:
        return self.approval_store.list_automation_campaigns(
            include_inactive=include_inactive
        )

    def pause_all_automation_campaigns(self) -> int:
        return self.approval_store.pause_all_automation_campaigns()

    def external_write_status(self) -> dict[str, object]:
        """Return the fail-closed global external-write interlock state."""

        return self.approval_store.external_write_status()

    def set_global_external_writes_enabled(
        self,
        enabled: bool,
        *,
        confirmation: str = "",
        trusted_desktop_confirmation: bool = False,
    ) -> dict[str, object]:
        """Change the hard interlock only from the trusted local desktop UI."""

        if enabled and not trusted_desktop_confirmation:
            raise PermissionError("真实外部写入总锁只能由可信桌面界面开启")
        expected_confirmation = (
            GLOBAL_EXTERNAL_WRITE_ENABLE_CONFIRMATION if enabled else ""
        )
        if enabled and confirmation.strip() != expected_confirmation:
            raise ValueError(f"请输入完整确认语：{expected_confirmation}")
        return self.approval_store.set_global_external_writes_enabled(
            enabled,
            confirmation=confirmation,
        )
