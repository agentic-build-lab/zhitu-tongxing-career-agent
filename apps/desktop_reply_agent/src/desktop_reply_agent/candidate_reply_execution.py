from __future__ import annotations

import json
import re
from hashlib import sha256
from typing import Any, Protocol

from candidate_platform_plugins import PREVIEW_ONLY_CONTRACT

from .application_draft import ApplicationDraftService
from .candidate_automation_store import CandidateAutomationStore
from .candidate_conversation_identity import exact_identity_match
from .career_store import CareerRepository
from .job_listing_status import is_recommendation_eligible_listing_status
from .platform_application_preview import PlatformApplicationPreviewService

BOSS_CANDIDATE_CHAT_URL = "https://www.zhipin.com/web/geek/chat"


def _canonical_hash(value: object) -> str:
    return sha256(
        json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()


def _normalize_message_preserving_paragraphs(value: str) -> str:
    paragraphs = [
        " ".join(paragraph.split())
        for paragraph in re.split(r"\r?\n\s*\r?\n", value)
        if paragraph.strip()
    ]
    return "\n\n".join(paragraphs)


class ReplyAttachmentResolver(Protocol):
    def attachment_for_reply(self, reply_id: str) -> dict[str, object]: ...


class CandidateReplyExecutionService:
    """Create a strongly bound browser request for one low-risk HR reply."""

    def __init__(
        self,
        repository: CareerRepository,
        store: CandidateAutomationStore,
        platform_service: PlatformApplicationPreviewService,
        attachment_resolver: ReplyAttachmentResolver | None = None,
    ) -> None:
        self.repository = repository
        self.store = store
        self.platform_service = platform_service
        self.attachment_resolver = attachment_resolver

    def create_initial_outreach_request(
        self,
        draft_id: str,
        *,
        campaign_id: str,
        start_from_chat_list: bool = False,
    ) -> dict[str, Any]:
        """Bind one approved draft message to the first BOSS conversation.

        Initial outreach is deliberately separate from the application click:
        it consumes the campaign's HR-message quota and gets its own access and
        execution-ledger records.  The visible desktop executor must still
        locate a unique conversation whose recruiter, company and job all
        match this request before it may type or send anything.
        """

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
            raise ValueError("岗位未核验为当前公开在招，不能准备首次沟通")
        current_fields = (
            "contentCurrent",
            "sourceCurrent",
            "profileCurrent",
            "analysisContextCurrent",
            "resumeRevisionCurrent",
        )
        if not all(draft_payload.get(field) is True for field in current_fields):
            raise ValueError("首次沟通不能使用已经过期或事实发生变化的投递草稿")
        source_provenance = opportunity.field_provenance.get("source_url", {})
        if not (
            isinstance(source_provenance, dict)
            and source_provenance.get("campaignBoundExactTargetSnapshot") is True
            and source_provenance.get("campaignId") == campaign_id
        ):
            raise ValueError("首次沟通缺少当前活动绑定的精确岗位页面快照")
        recruiter_name = " ".join(opportunity.recruiter_name.split())
        if not recruiter_name:
            raise ValueError("首次沟通缺少当前岗位页可见的招聘者姓名")
        message_text = _normalize_message_preserving_paragraphs(
            draft.message_draft
        )
        if not message_text or len(message_text) > 1000:
            raise ValueError("首次沟通文字必须为1至1000个字符")
        plugin = self.platform_service.plugin_registry.resolve_url(
            opportunity.source_url
        )
        if plugin is None or "contact_hr" not in plugin.capabilities:
            raise ValueError("岗位平台插件不支持候选人HR沟通")
        selected_campaign = (
            self.platform_service.approval_store.find_matching_automation_campaign(
                plugin_name=plugin.name,
                target_url=opportunity.source_url,
                job_title=opportunity.job_title,
                campaign_id=campaign_id,
                action_kind="hr_message",
            )
        )
        if selected_campaign is None:
            raise ValueError("没有覆盖该首次沟通的有效自动授权")
        if int(selected_campaign["reservedHrMessages"]) >= int(
            selected_campaign["maxHrMessages"]
        ):
            raise ValueError("自动授权的HR消息额度已经用完")

        # Start from the campaign-bound exact job page.  After an application
        # succeeds BOSS exposes a single "继续沟通" control there, which is a
        # substantially stronger conversation binding than guessing a row in
        # the global chat list.  The desktop executor still verifies the
        # recruiter and job in the destination conversation before typing.
        conversation_id = f"initial_outreach:{opportunity.opportunity_id}"
        local_conversation_id = ""
        account_scope = ""
        target_url = opportunity.source_url
        if start_from_chat_list:
            matches = []
            for conversation in self.store.list_conversations(limit=1000):
                if (
                    str(conversation.get("status", "active")) == "active"
                    and exact_identity_match(
                        conversation.get("recruiter_name", ""), recruiter_name
                    )
                    and exact_identity_match(
                        conversation.get("company_name", ""),
                        opportunity.company_name,
                    )
                    and exact_identity_match(
                        conversation.get("job_title", ""), opportunity.job_title
                    )
                ):
                    matches.append(conversation)
            if len(matches) != 1:
                raise ValueError(
                    "已联系岗位缺少唯一的本地历史会话基线；"
                    "必须先只读同步BOSS消息，禁止重复发送首聊"
                )
            local_conversation_id = str(matches[0]["conversation_id"])
            conversation_id = str(
                matches[0].get("platform_conversation_id", "")
                or local_conversation_id
            )
            account_scope = str(matches[0].get("account_scope", ""))
            activity = self.store.conversation_reply_activity(local_conversation_id)
            if int(activity.get("candidateMessageCount", 0)) > 0:
                raise ValueError(
                    "本地历史会话已经存在候选人消息；禁止再次发送首聊，"
                    "后续请创建新的跟进动作，或根据招聘者新消息生成回复"
                )
            target_url = BOSS_CANDIDATE_CHAT_URL
        message_hash = sha256(message_text.encode("utf-8")).hexdigest()
        desktop_binding = {
            "conversationMode": "initial_outreach",
            "recruiterName": recruiter_name,
            "companyName": opportunity.company_name,
            "jobTitle": opportunity.job_title,
            "conversationId": conversation_id,
            "expectedInboundText": "",
        }
        if start_from_chat_list:
            desktop_binding.update(
                {
                    "platformId": "boss_jobs_candidate",
                    "accountScope": account_scope,
                    "localConversationId": local_conversation_id,
                }
            )
        access_request_fingerprint = sha256(
            (
                "initial_outreach|"
                + draft.draft_id
                + "|"
                + str(draft.version)
                + "|"
                + message_hash
            ).encode("utf-8")
        ).hexdigest()
        prompt = (
            f"{PREVIEW_ONLY_CONTRACT}\n\n"
            f"打开候选人沟通页：{target_url}\n"
            f"只处理招聘者：{recruiter_name}\n"
            f"公司：{opportunity.company_name}\n"
            f"岗位：{opportunity.job_title}\n"
            "在会话列表中唯一定位上述招聘者、公司和岗位。若不能唯一定位，立即停止。\n"
            f"仅把下面这段已绑定的首次沟通文字填入该会话：{message_text}\n"
            "不得修改文字，不得处理其他会话；停在唯一发送动作前。"
        ).strip()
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
            "targetUrl": target_url,
            "jobTitle": opportunity.job_title,
            "companyName": opportunity.company_name,
            "resumeSha256": "",
            "taskPromptSha256": sha256(prompt.encode("utf-8")).hexdigest(),
            "expectedActionKind": "hr_message",
            "expectedOutcomeTextSha256": message_hash,
            "desktopBindingSha256": _canonical_hash(desktop_binding),
            "authorizationMode": "automation_campaign",
            "automationCampaignId": str(selected_campaign["campaignId"]),
            "conversationId": conversation_id,
            "accessControlDatabasePath": str(
                self.platform_service.approval_store.database_path
            ),
            "automationControlDatabasePath": str(
                self.repository.path.with_name("candidate_automation.sqlite3")
            ),
            "accessEntryPoint": "candidate_application_executor:hr_message",
            "accessRequestFingerprint": access_request_fingerprint,
        }
        if start_from_chat_list:
            binding.update(
                {
                    "platformId": "boss_jobs_candidate",
                    "accountScope": account_scope,
                    "localConversationId": local_conversation_id,
                }
            )
        return {
            "previewId": _canonical_hash(binding),
            "opportunityId": opportunity.opportunity_id,
            "draftId": draft.draft_id,
            "plugin": plugin.public_payload(),
            "attachment": {
                "available": False,
                "path": "",
                "sha256": "",
                "sizeBytes": 0,
                "blocker": "",
            },
            "approvalBinding": binding,
            "approvalDatabasePath": str(
                self.platform_service.approval_store.database_path
            ),
            "taskPrompt": prompt,
            "expectedOutcomeText": message_text,
            "desktopBinding": desktop_binding,
            "executionMode": "preview_only",
            "allowedEffects": [
                "读取候选人沟通页面",
                "唯一定位已绑定的首次沟通会话",
                "填入已绑定的首次沟通文字",
                "执行一次发送动作",
            ],
            "blockedEffects": [
                "处理其他公司、岗位或招聘者会话",
                "修改已绑定文字",
                "处理登录、验证码或身份核验",
                "在结果不明确时重试",
            ],
            "liveSubmitEnabled": False,
            "nextStep": "由有效自动活动分别占用一次HR消息额度后执行一次发送",
        }

    def create_request(
        self,
        reply_id: str,
        *,
        campaign_id: str = "",
    ) -> dict[str, Any]:
        item = self.store.get_reply(reply_id)
        if item is None:
            raise ValueError("HR回复任务不存在")
        if item["status"] != "executing":
            raise ValueError("HR回复任务必须先取得独占执行租约")
        if item["risk_level"] not in {"low", "user_approved"} or not str(
            item["reply_text"]
        ).strip():
            raise ValueError("只有已审核规则判定的低风险回复可以进入执行器")
        if (
            item["trigger_message_fingerprint"]
            != item["last_message_fingerprint"]
        ):
            raise ValueError("HR已经发来更新消息，旧回复不得发送")
        if str(item.get("conversation_status", "active")) != "active":
            raise ValueError("HR conversation identity conflict requires reconciliation")
        platform_id = str(item.get("platform_id", "")).strip()
        account_scope = str(item.get("account_scope", "")).strip()
        local_conversation_id = str(item["conversation_id"]).strip()
        platform_conversation_id = str(
            item.get("platform_conversation_id", "") or local_conversation_id
        ).strip()
        conversation_identity_fingerprint = str(
            item.get("conversation_identity_fingerprint", "")
        ).strip().casefold()
        trigger_message_key = str(item.get("trigger_message_key", "")).strip().casefold()
        if not platform_id or not account_scope or not platform_conversation_id:
            raise ValueError("HR reply is missing platform, account, or conversation binding")
        if not re.fullmatch(r"[0-9a-f]{64}", conversation_identity_fingerprint):
            raise ValueError("HR reply conversation identity fingerprint is invalid")
        if not re.fullmatch(r"[0-9a-f]{64}", trigger_message_key):
            raise ValueError("HR reply composite message key is invalid")
        opportunity = self.repository.get_opportunity(str(item["opportunity_id"]))
        if opportunity is None:
            raise ValueError("HR回复没有绑定到仍存在的岗位")
        plugin = self.platform_service.plugin_registry.resolve_url(
            opportunity.source_url
        )
        if plugin is None or "contact_hr" not in plugin.capabilities:
            raise ValueError("岗位平台插件不支持候选人HR沟通")
        selected_campaign = self.platform_service.approval_store.find_matching_automation_campaign(
            plugin_name=plugin.name,
            target_url=opportunity.source_url,
            job_title=opportunity.job_title,
            campaign_id=campaign_id,
            action_kind="hr_message",
        )
        if selected_campaign is None:
            raise ValueError("没有覆盖该HR消息的平台自动授权")
        if int(selected_campaign["reservedHrMessages"]) >= int(
            selected_campaign["maxHrMessages"]
        ):
            raise ValueError("自动授权的HR消息额度已经用完")
        reply_text = str(item["reply_text"]).strip()
        inbound_text = " ".join(str(item["trigger_message_text"]).split())
        attachment: dict[str, object] = {
            "available": False,
            "path": "",
            "sha256": "",
            "sizeBytes": 0,
            "displayName": "",
            "artifactId": "",
            "blocker": "",
        }
        if self.attachment_resolver is not None:
            resolved_attachment = self.attachment_resolver.attachment_for_reply(
                str(item["reply_id"])
            )
            if not isinstance(resolved_attachment, dict):
                raise ValueError("简历附件解析器必须返回对象")
            attachment.update(resolved_attachment)
        attachment_available = attachment.get("available") is True
        attachment_name = " ".join(str(attachment.get("displayName", "")).split())
        attachment_hash = str(attachment.get("sha256", "")).strip().casefold()
        if attachment_available and (not attachment_name or not attachment_hash):
            raise ValueError("招聘者简历请求缺少已绑定的中文文件名或附件哈希")
        attachment_binding_fingerprint = str(
            attachment.get("bindingFingerprint", "")
        ).strip().casefold()
        if attachment_available:
            if not re.fullmatch(r"[0-9a-f]{64}", attachment_binding_fingerprint):
                raise ValueError("Recruiter resume attachment is missing immutable binding")
            expected_attachment_binding = {
                "platformId": platform_id,
                "accountScope": account_scope,
                "conversationId": local_conversation_id,
                "triggerMessageFingerprint": str(
                    item["trigger_message_fingerprint"]
                ).strip().casefold(),
                "triggerMessageKey": trigger_message_key,
            }
            if any(
                str(attachment.get(key, "")).strip().casefold()
                != str(value).strip().casefold()
                for key, value in expected_attachment_binding.items()
            ):
                raise ValueError(
                    "Recruiter resume attachment does not match the current account, "
                    "conversation, or message"
                )
        target_url = "https://www.zhipin.com/web/geek/chat"
        attachment_instruction = (
            "\n只使用执行请求提供的唯一附件文件，上传并核对平台显示文件名为："
            f"{attachment_name}。不得选择其他简历；附件哈希已经绑定，"
            "若上传控件、文件名或平台回显不明确，立即停止且不得重试。"
            if attachment_available
            else ""
        )
        prompt = (
            f"{PREVIEW_ONLY_CONTRACT}\n\n"
            f"打开候选人沟通页：{target_url}\n"
            f"只处理招聘者：{item['recruiter_name']}\n"
            f"公司：{item['company_name']}\n"
            f"岗位：{item['job_title'] or opportunity.job_title}\n"
            f"对话标识（仅用于核对，不得发给对方）：{item['conversation_id']}\n\n"
            "在会话列表中唯一定位上述公司、岗位和招聘者的会话。"
            "如果不能唯一定位，立即停止。\n"
            f"必须确认当前最新一条招聘者消息与以下文字一致：{inbound_text}\n"
            "若最新消息不一致、出现新消息、登录、验证码或身份核验，立即停止。\n"
            f"仅把下面这段已批准回复填入该会话输入框：{reply_text}\n"
            f"{attachment_instruction}\n"
            "不得修改文字，不得回答任何其他问题。停在唯一的“发送消息”按钮前，"
            "不得点击发送。"
        ).strip()
        reply_hash = sha256(reply_text.encode("utf-8")).hexdigest()
        desktop_binding = {
            "recruiterName": " ".join(str(item["recruiter_name"]).split()),
            "companyName": " ".join(str(item["company_name"]).split()),
            "jobTitle": " ".join(
                str(item["job_title"] or opportunity.job_title).split()
            ),
            "platformId": platform_id,
            "accountScope": account_scope,
            "conversationId": platform_conversation_id,
            "localConversationId": local_conversation_id,
            "conversationIdentityFingerprint": conversation_identity_fingerprint,
            "triggerMessageFingerprint": str(item["trigger_message_fingerprint"]),
            "triggerMessageKey": trigger_message_key,
            "expectedInboundText": inbound_text,
        }
        access_request_fingerprint = sha256(
            (
                "hr_message|"
                + str(item["reply_id"])
                + "|"
                + trigger_message_key
                + "|"
                + conversation_identity_fingerprint
                + "|"
                + reply_hash
                + "|"
                + attachment_hash
                + "|"
                + attachment_binding_fingerprint
            ).encode("utf-8")
        ).hexdigest()
        binding = {
            "draftId": f"candidate_reply:{item['reply_id']}",
            "draftVersion": 1,
            "draftContentHash": reply_hash,
            "opportunityId": opportunity.opportunity_id,
            "sourceFingerprint": str(item["trigger_message_fingerprint"]),
            "profileFingerprint": self.repository.candidate_facts_fingerprint(),
            "analysisContextFingerprint": sha256(
                (
                    str(item["conversation_id"])
                    + str(item["trigger_message_fingerprint"])
                ).encode("utf-8")
            ).hexdigest(),
            "pluginName": plugin.name,
            "pluginVersion": plugin.version,
            "targetUrl": target_url,
            "jobTitle": opportunity.job_title,
            "companyName": opportunity.company_name,
            "resumeSha256": attachment_hash,
            "taskPromptSha256": sha256(prompt.encode("utf-8")).hexdigest(),
            "expectedActionKind": "hr_message",
            "expectedOutcomeTextSha256": reply_hash,
            "desktopBindingSha256": _canonical_hash(desktop_binding),
            "authorizationMode": "automation_campaign",
            "automationCampaignId": str(selected_campaign["campaignId"]),
            "replyId": str(item["reply_id"]),
            "platformId": platform_id,
            "accountScope": account_scope,
            "conversationId": platform_conversation_id,
            "localConversationId": local_conversation_id,
            "conversationIdentityFingerprint": conversation_identity_fingerprint,
            "triggerMessageFingerprint": str(
                item["trigger_message_fingerprint"]
            ),
            "triggerMessageKey": trigger_message_key,
            "attachmentBindingFingerprint": attachment_binding_fingerprint,
            "accessControlDatabasePath": str(
                self.platform_service.approval_store.database_path
            ),
            "automationControlDatabasePath": str(
                self.repository.path.with_name("candidate_automation.sqlite3")
            ),
            "accessEntryPoint": "candidate_application_executor:hr_message",
            "accessRequestFingerprint": access_request_fingerprint,
        }
        return {
            "previewId": _canonical_hash(binding),
            "opportunityId": opportunity.opportunity_id,
            "draftId": f"candidate_reply:{item['reply_id']}",
            "plugin": plugin.public_payload(),
            "attachment": attachment,
            "approvalBinding": binding,
            "approvalDatabasePath": str(
                self.platform_service.approval_store.database_path
            ),
            "taskPrompt": prompt,
            "expectedOutcomeText": reply_text,
            "desktopBinding": desktop_binding,
            "executionMode": "preview_only",
            "allowedEffects": [
                "读取候选人沟通页面",
                "定位已绑定会话",
                "核对最新招聘者消息",
                "填写已批准的低风险回复",
                *(
                    ["上传并核对唯一绑定的岗位专属简历附件"]
                    if attachment_available
                    else []
                ),
                "生成发送前预览",
            ],
            "blockedEffects": [
                "在没有有效自动授权时发送消息",
                "回复薪资、面试时间、联系方式或敏感信息",
                "处理登录、验证码或身份核验",
                "修改已批准回复",
            ],
            "liveSubmitEnabled": False,
            "nextStep": "由run-auto校验当天HR消息额度后执行一次发送",
        }
