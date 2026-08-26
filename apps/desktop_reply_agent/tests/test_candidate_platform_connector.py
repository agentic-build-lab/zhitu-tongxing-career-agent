from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256

import pytest

from desktop_reply_agent.candidate_platform_connector import (
    CandidatePlatformConnectorRegistry,
    CandidatePlatformWorkflowService,
    PlatformApplicationPrefillPreview,
    PlatformApplicationPrefillRequest,
    PlatformBindingError,
    PlatformConnectorCapabilities,
    PlatformConversationSnapshot,
    PlatformConversationTarget,
    PlatformEntityRef,
    PlatformInboxSnapshot,
    PlatformJobDetail,
    PlatformJobDetailRequest,
    PlatformJobSearchRequest,
    PlatformJobSearchResult,
    PlatformJobSummary,
    PlatformMessageSnapshot,
    PlatformReplyPreview,
    PlatformSessionSnapshot,
    ResumeSelectionPreview,
    semantic_fingerprint,
)


OBSERVED_AT = "2026-08-01T02:00:00+00:00"


@dataclass
class _FixtureConnector:
    platform_id: str
    returned_platform_id: str | None = None

    def __post_init__(self) -> None:
        self.capabilities = PlatformConnectorCapabilities(
            platform_id=self.platform_id,
            connector_version="1.0.0",
            operations=(
                "login_status",
                "search",
                "detail",
                "inbox",
                "conversation_target",
                "reply_preview",
                "application_prefill_preview",
            ),
            read_only=True,
            project_profile_scope=f"project_browser_profile:{self.platform_id}",
            network_route_id=f"project_direct:{self.platform_id}",
            external_writes_enabled=False,
        )

    @property
    def result_platform_id(self) -> str:
        return self.returned_platform_id or self.platform_id

    def _refs(self) -> dict[str, PlatformEntityRef]:
        platform_id = self.result_platform_id
        return {
            entity_type: PlatformEntityRef(platform_id, entity_type, "same_external_id")
            for entity_type in (
                "job",
                "company",
                "recruiter",
                "conversation",
                "message",
                "resume",
            )
        }

    def inspect_session(self, *, headless: bool = True) -> PlatformSessionSnapshot:
        del headless
        return PlatformSessionSnapshot(
            platform_id=self.result_platform_id,
            profile_scope=f"project_browser_profile:{self.result_platform_id}",
            login_state="logged_in",
            observed_url="https://example.test/home",
            observed_at=OBSERVED_AT,
            external_write_performed=False,
        )

    def search_jobs(self, request: PlatformJobSearchRequest) -> PlatformJobSearchResult:
        del request
        refs = self._refs()
        summary = PlatformJobSummary(
            job_ref=refs["job"],
            company_ref=refs["company"],
            job_title="Agent Engineer",
            company_name="Example Company",
            detail_url="https://example.test/job/same_external_id",
            evidence_fingerprint="a" * 64,
        )
        return PlatformJobSearchResult(
            platform_id=self.result_platform_id,
            search_url="https://example.test/search",
            jobs=(summary,),
            scroll_rounds=1,
            exhausted=True,
            observed_at=OBSERVED_AT,
            external_write_performed=False,
        )

    def get_job_detail(self, request: PlatformJobDetailRequest) -> PlatformJobDetail:
        refs = self._refs()
        return PlatformJobDetail(
            job_ref=refs["job"],
            company_ref=refs["company"],
            job_title="Agent Engineer",
            company_name="Example Company",
            detail_url=request.detail_url,
            full_jd="This complete job description has enough semantic content.",
            observed_at=OBSERVED_AT,
            evidence_fingerprint="b" * 64,
            external_write_performed=False,
        )

    def snapshot_inbox(
        self,
        *,
        maximum_conversations: int = 100,
        headless: bool = True,
    ) -> PlatformInboxSnapshot:
        del maximum_conversations, headless
        refs = self._refs()
        conversation = PlatformConversationSnapshot(
            conversation_ref=refs["conversation"],
            job_ref=refs["job"],
            company_ref=refs["company"],
            recruiter_ref=refs["recruiter"],
            recruiter_name="Recruiter",
            unread_count=1,
            messages=(
                PlatformMessageSnapshot(
                    message_ref=refs["message"],
                    direction="inbound",
                    text="Could you share your experience?",
                    sent_at=OBSERVED_AT,
                ),
            ),
            observed_url="https://example.test/inbox",
        )
        return PlatformInboxSnapshot(
            platform_id=self.result_platform_id,
            conversations=(conversation,),
            observed_at=OBSERVED_AT,
            external_write_performed=False,
        )

    def resolve_conversation_target(
        self,
        conversation_ref: PlatformEntityRef,
        *,
        headless: bool = True,
    ) -> PlatformConversationTarget:
        del conversation_ref, headless
        refs = self._refs()
        material = {
            "conversation": refs["conversation"].namespaced_id,
            "job": refs["job"].namespaced_id,
            "company": refs["company"].namespaced_id,
            "recruiter": refs["recruiter"].namespaced_id,
            "targetUrl": "https://example.test/conversation/same_external_id",
            "replyControlCount": 1,
            "lastMessage": refs["message"].namespaced_id,
        }
        return PlatformConversationTarget(
            conversation_ref=refs["conversation"],
            job_ref=refs["job"],
            company_ref=refs["company"],
            recruiter_ref=refs["recruiter"],
            last_message_ref=refs["message"],
            target_url="https://example.test/conversation/same_external_id",
            target_fingerprint=semantic_fingerprint(material),
            reply_control_count=1,
            external_write_performed=False,
        )

    def preview_reply(
        self,
        target: PlatformConversationTarget,
        *,
        reply_text: str,
        expected_last_message_ref: PlatformEntityRef,
    ) -> PlatformReplyPreview:
        material = {
            "target": target.target_fingerprint,
            "replyText": reply_text,
            "lastMessage": expected_last_message_ref.namespaced_id,
            "blockedFinalAction": "send_reply",
        }
        return PlatformReplyPreview(
            preview_id=semantic_fingerprint(material),
            target=target,
            reply_text=reply_text,
            expected_last_message_ref=expected_last_message_ref,
            blocked_final_action="send_reply",
            external_write_performed=False,
        )

    def preview_application(
        self,
        request: PlatformApplicationPrefillRequest,
        *,
        headless: bool = True,
    ) -> PlatformApplicationPrefillPreview:
        del headless
        material = {
            "job": request.job_ref.namespaced_id,
            "detailUrl": request.detail_url,
            "fields": request.fields,
            "unsupportedFields": [],
            "resume": request.resume.to_dict(),
            "plannedActions": ["fill_fields", "select_resume", "stop_for_review"],
            "blockedFinalAction": "submit_application",
        }
        return PlatformApplicationPrefillPreview(
            preview_id=semantic_fingerprint(material),
            job_ref=request.job_ref,
            detail_url=request.detail_url,
            accepted_fields=request.fields,
            unsupported_fields=(),
            resume=request.resume,
            planned_actions=("fill_fields", "select_resume", "stop_for_review"),
            blocked_final_action="submit_application",
            external_write_performed=False,
        )


def _workflow(*connectors: _FixtureConnector) -> CandidatePlatformWorkflowService:
    registry = CandidatePlatformConnectorRegistry()
    for connector in connectors:
        registry.register(connector)
    return CandidatePlatformWorkflowService(registry)


def test_platform_ids_namespace_equal_external_ids_without_collision() -> None:
    first = PlatformEntityRef("alpha_candidate", "job", "same_external_id")
    second = PlatformEntityRef("beta_candidate", "job", "same_external_id")

    assert first.namespaced_id != second.namespaced_id
    assert len({first.namespaced_id, second.namespaced_id}) == 2


def test_generic_workflow_routes_every_read_and_preview_operation_by_platform() -> None:
    workflow = _workflow(
        _FixtureConnector("alpha_candidate"),
        _FixtureConnector("beta_candidate"),
    )
    search = workflow.search(
        PlatformJobSearchRequest(platform_id="beta_candidate", keyword="agent")
    )
    job = search.jobs[0]
    detail = workflow.detail(
        PlatformJobDetailRequest(job_ref=job.job_ref, detail_url=job.detail_url)
    )
    inbox = workflow.inbox("beta_candidate")
    conversation = inbox.conversations[0]
    target = workflow.conversation_target(conversation.conversation_ref)
    reply = workflow.reply_preview(
        target,
        reply_text="Thank you. I can share a concise example.",
        expected_last_message_ref=conversation.messages[-1].message_ref,
    )
    resume = ResumeSelectionPreview(
        resume_ref=PlatformEntityRef("beta_candidate", "resume", "same_external_id"),
        display_name="Product resume",
        content_sha256=sha256(b"resume").hexdigest(),
    )
    application = workflow.application_preview(
        PlatformApplicationPrefillRequest(
            job_ref=job.job_ref,
            detail_url="https://example.test/apply/same_external_id",
            fields={"email": "demo@example.com"},
            resume=resume,
        )
    )

    assert detail.job_ref.platform_id == "beta_candidate"
    assert reply.blocked_final_action == "send_reply"
    assert application.blocked_final_action == "submit_application"
    assert reply.external_write_performed is False
    assert application.external_write_performed is False


def test_workflow_rejects_connector_result_that_crosses_platform_boundary() -> None:
    workflow = _workflow(
        _FixtureConnector(
            "alpha_candidate",
            returned_platform_id="beta_candidate",
        )
    )

    with pytest.raises(PlatformBindingError, match="crossed platform"):
        workflow.search(
            PlatformJobSearchRequest(platform_id="alpha_candidate", keyword="agent")
        )


def test_reply_preview_rejects_same_platform_message_from_another_conversation() -> None:
    workflow = _workflow(_FixtureConnector("alpha_candidate"))
    inbox = workflow.inbox("alpha_candidate")
    target = workflow.conversation_target(inbox.conversations[0].conversation_ref)

    with pytest.raises(PlatformBindingError, match="last message"):
        workflow.reply_preview(
            target,
            reply_text="This must not bind to the wrong message.",
            expected_last_message_ref=PlatformEntityRef(
                "alpha_candidate",
                "message",
                "another_message",
            ),
        )


def test_prefill_request_rejects_local_paths_and_credential_like_values() -> None:
    resume = ResumeSelectionPreview(
        resume_ref=PlatformEntityRef("alpha_candidate", "resume", "resume_1"),
        display_name="Resume",
        content_sha256="c" * 64,
    )
    request = PlatformApplicationPrefillRequest(
        job_ref=PlatformEntityRef("alpha_candidate", "job", "job_1"),
        detail_url="https://example.test/apply/job_1",
        fields={"cover_note": r"C:\\Users\\candidate\\private_resume.pdf"},
        resume=resume,
    )

    with pytest.raises(ValueError, match="local path"):
        request.validate()
