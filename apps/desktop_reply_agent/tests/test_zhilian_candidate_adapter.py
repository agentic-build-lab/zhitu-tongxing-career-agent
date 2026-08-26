from __future__ import annotations

from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path
from typing import Iterator
from urllib.parse import urlparse

import pytest

from desktop_reply_agent.browser_automation import BrowserPermission, BrowserRuntime
from desktop_reply_agent.candidate_platform_connector import (
    CandidatePlatformConnectorRegistry,
    CandidatePlatformWorkflowService,
    PlatformApplicationPrefillRequest,
    PlatformBindingError,
    PlatformEntityRef,
    PlatformJobDetailRequest,
    PlatformJobSearchRequest,
    ResumeSelectionPreview,
)
from desktop_reply_agent.zhilian_candidate_adapter import (
    ZHILIAN_PLATFORM_ID,
    ZhilianCandidateConnector,
    ZhilianLoginRequired,
    ZhilianJobUnavailable,
    ZhilianPageContractError,
    ZhilianRiskPaused,
    ZhilianVerificationRequired,
)


FIXTURE_DIRECTORY = Path(__file__).parent / "fixtures" / "zhilian_candidate"


def _fixture(name: str) -> str:
    return (FIXTURE_DIRECTORY / name).read_text(encoding="utf-8")


class _FakePage:
    def __init__(self, runtime: "_FakeRuntime") -> None:
        self.runtime = runtime
        self.url = "https://www.zhaopin.com/"

    def goto(self, url: str, **_kwargs: object) -> None:
        self.url = self.runtime.redirect_url or url
        self.runtime.goto_urls.append(url)

    def content(self) -> str:
        if self.runtime.forced_fixture:
            return _fixture(self.runtime.forced_fixture)
        parsed = urlparse(self.url)
        if parsed.hostname == "sou.zhaopin.com":
            index = min(self.runtime.search_index, len(self.runtime.search_fixtures) - 1)
            return _fixture(self.runtime.search_fixtures[index])
        if parsed.hostname == "i.zhaopin.com":
            return _fixture("candidate_inbox.html")
        if "/apply/" in parsed.path:
            return _fixture("application_preview.html")
        if "/job/" in parsed.path:
            return _fixture("job_detail.html")
        return _fixture("home_logged_in.html")

    def evaluate(self, _script: str) -> None:
        self.runtime.evaluate_count += 1
        self.runtime.search_index += 1

    def wait_for_timeout(self, _milliseconds: int) -> None:
        self.runtime.wait_count += 1


class _FakeContext:
    def __init__(self, runtime: "_FakeRuntime") -> None:
        self.runtime = runtime

    def new_page(self) -> _FakePage:
        return _FakePage(self.runtime)


class _FakeRuntime:
    def __init__(
        self,
        *,
        forced_fixture: str = "",
        redirect_url: str = "",
    ) -> None:
        self.forced_fixture = forced_fixture
        self.redirect_url = redirect_url
        self.search_fixtures = ["search_page_1.html", "search_page_2.html"]
        self.search_index = 0
        self.evaluate_count = 0
        self.wait_count = 0
        self.open_count = 0
        self.options = []
        self.goto_urls: list[str] = []
        self.evidence: list[tuple[str, str, str]] = []

    @contextmanager
    def open_context(self, options) -> Iterator[_FakeContext]:
        self.open_count += 1
        self.options.append(options)
        yield _FakeContext(self)

    def save_html_evidence(self, prefix: str, page_url: str, html: str) -> Path:
        self.evidence.append((prefix, page_url, sha256(html.encode("utf-8")).hexdigest()))
        return Path("offline_fixture_evidence.html")


def _connector(runtime: _FakeRuntime | None = None) -> tuple[ZhilianCandidateConnector, _FakeRuntime]:
    selected = runtime or _FakeRuntime()
    return ZhilianCandidateConnector(runtime=selected), selected


def _job_ref(platform_id: str = ZHILIAN_PLATFORM_ID) -> PlatformEntityRef:
    return PlatformEntityRef(platform_id, "job", "job_1001")


def test_project_profile_and_direct_route_are_isolated_without_global_proxy_change() -> None:
    connector, runtime = _connector()
    session = connector.inspect_session(headless=True)

    assert session.login_state == "logged_in"
    assert session.profile_scope == "project_browser_profile:zhilian_candidate"
    assert connector.capabilities.network_route_id == "project_direct:zhilian_candidate"
    assert runtime.options[0].adapter_id == "zhilian_candidate"
    assert runtime.options[0].permission is BrowserPermission.READ_ONLY
    assert BrowserRuntime.browser_arguments("zhilian_candidate") == ["--no-proxy-server"]
    assert BrowserRuntime.browser_arguments("zhilian_candidate_part_time") == [
        "--no-proxy-server"
    ]
    assert BrowserRuntime.browser_arguments("boss_jobs") == ["--no-proxy-server"]
    assert BrowserRuntime.browser_arguments("unrelated_adapter") == []


def test_offline_search_scrolls_deduplicates_and_preserves_hr_activity() -> None:
    connector, runtime = _connector()
    result = connector.search_jobs(
        PlatformJobSearchRequest(
            platform_id=ZHILIAN_PLATFORM_ID,
            keyword="AI Agent",
            city="上海",
            maximum_results=20,
            maximum_scroll_rounds=4,
        )
    )

    assert [job.job_ref.external_id for job in result.jobs] == ["job_1001", "job_1002"]
    assert result.jobs[0].recruiter_activity_text == "刚刚活跃"
    assert result.jobs[1].job_title == "大模型应用工程师"
    assert result.scroll_rounds == 1
    assert result.exhausted is True
    assert result.external_write_performed is False
    assert runtime.evaluate_count == 1
    assert len(runtime.evidence) == 2


def test_unknown_logged_in_page_stops_before_scroll_or_evidence_capture() -> None:
    connector, runtime = _connector(
        _FakeRuntime(forced_fixture="home_logged_in.html")
    )

    with pytest.raises(ZhilianPageContractError, match="语义未被识别"):
        connector.search_jobs(
            PlatformJobSearchRequest(
                platform_id=ZHILIAN_PLATFORM_ID,
                keyword="AI Agent",
                maximum_scroll_rounds=5,
            )
        )

    assert runtime.evaluate_count == 0
    assert runtime.evidence == []


def test_offline_detail_collects_complete_jd_and_stable_bindings() -> None:
    connector, _ = _connector()
    detail = connector.get_job_detail(
        PlatformJobDetailRequest(
            job_ref=_job_ref(),
            detail_url="https://www.zhaopin.com/job/job_1001.htm",
        )
    )

    assert detail.job_ref.external_id == "job_1001"
    assert detail.company_ref.external_id == "company_2001"
    assert "检索增强" in detail.full_jd
    assert detail.recruiter_activity_text == "今日活跃"
    assert len(detail.evidence_fingerprint) == 64
    assert detail.external_write_performed is False
    assert detail.listing_status == "active_public"


def test_expired_detail_is_evidenced_and_rejected_before_snapshot_creation() -> None:
    connector, runtime = _connector(
        _FakeRuntime(forced_fixture="job_detail_expired.html")
    )

    with pytest.raises(ZhilianJobUnavailable, match="已失效") as raised:
        connector.get_job_detail(
            PlatformJobDetailRequest(
                job_ref=_job_ref(),
                detail_url="https://www.zhaopin.com/job/job_1001.htm",
            )
        )

    assert raised.value.listing_status == "expired"
    assert len(raised.value.evidence_fingerprint) == 64
    assert runtime.evidence[0][0] == "zhilian_detail_terminal"


def test_offline_inbox_target_and_reply_preview_never_send() -> None:
    connector, runtime = _connector()
    inbox = connector.snapshot_inbox()
    conversation = inbox.conversations[0]
    target = connector.resolve_conversation_target(conversation.conversation_ref)
    preview = connector.preview_reply(
        target,
        reply_text="您好，我做过离线回放、黄金集和回归门禁，愿意进一步介绍。",
        expected_last_message_ref=conversation.messages[-1].message_ref,
    )

    assert len(inbox.conversations) == 2
    assert conversation.recruiter_name == "王女士"
    assert conversation.messages[-1].direction == "inbound"
    assert target.reply_control_count == 1
    assert preview.blocked_final_action == "send_reply"
    assert preview.external_write_performed is False
    assert runtime.open_count == 1


def test_ambiguous_reply_control_is_not_promoted_to_a_target() -> None:
    connector, _ = _connector()
    inbox = connector.snapshot_inbox()
    ambiguous = inbox.conversations[1].conversation_ref

    with pytest.raises(ZhilianPageContractError, match="不存在|唯一"):
        connector.resolve_conversation_target(ambiguous)


def test_application_prefill_and_resume_selection_are_preview_only() -> None:
    connector, runtime = _connector()
    connector.get_job_detail(
        PlatformJobDetailRequest(
            job_ref=_job_ref(),
            detail_url="https://www.zhaopin.com/job/job_1001.htm",
        )
    )
    resume = ResumeSelectionPreview(
        resume_ref=PlatformEntityRef(
            ZHILIAN_PLATFORM_ID,
            "resume",
            "resume_zl_1",
        ),
        display_name="中文产品技术简历",
        content_sha256=sha256(b"offline-resume-content").hexdigest(),
    )
    preview = connector.preview_application(
        PlatformApplicationPrefillRequest(
            job_ref=_job_ref(),
            detail_url="https://www.zhaopin.com/apply/job_1001",
            fields={
                "phone": "13800000000",
                "email": "demo@example.com",
                "linkedin_url": "https://example.test/profile/candidate",
            },
            resume=resume,
        )
    )

    assert preview.accepted_fields == {
        "phone": "13800000000",
        "email": "demo@example.com",
    }
    assert preview.unsupported_fields == ("linkedin_url",)
    assert preview.planned_actions[-1] == "stop_for_review"
    assert preview.blocked_final_action == "submit_application"
    assert preview.external_write_performed is False
    assert runtime.options[-1].permission is BrowserPermission.READ_ONLY


def test_application_preview_requires_same_session_active_detail_verification() -> None:
    connector, runtime = _connector()
    resume = ResumeSelectionPreview(
        resume_ref=PlatformEntityRef(
            ZHILIAN_PLATFORM_ID,
            "resume",
            "resume_zl_1",
        ),
        display_name="中文产品技术简历",
        content_sha256=sha256(b"offline-resume-content").hexdigest(),
    )

    with pytest.raises(ZhilianPageContractError, match="先.*核验"):
        connector.preview_application(
            PlatformApplicationPrefillRequest(
                job_ref=_job_ref(),
                detail_url="https://www.zhaopin.com/apply/job_1001",
                fields={"email": "demo@example.com"},
                resume=resume,
            )
        )

    assert runtime.open_count == 0


@pytest.mark.parametrize(
    ("fixture_name", "error_type"),
    [
        ("verification.html", ZhilianVerificationRequired),
        ("risk_paused.html", ZhilianRiskPaused),
        ("logged_out.html", ZhilianLoginRequired),
    ],
)
def test_verification_risk_and_logged_out_pages_stop_without_retry_or_bypass(
    fixture_name: str,
    error_type: type[Exception],
) -> None:
    runtime = _FakeRuntime(forced_fixture=fixture_name)
    connector, _ = _connector(runtime)

    with pytest.raises(error_type):
        connector.search_jobs(
            PlatformJobSearchRequest(
                platform_id=ZHILIAN_PLATFORM_ID,
                keyword="AI Agent",
                maximum_scroll_rounds=5,
            )
        )

    assert runtime.open_count == 1
    assert runtime.evaluate_count == 0
    assert runtime.wait_count == 0
    assert runtime.evidence == []


def test_session_inspection_truthfully_reports_verification_pause() -> None:
    connector, _ = _connector(_FakeRuntime(forced_fixture="verification.html"))
    snapshot = connector.inspect_session()

    assert snapshot.login_state == "verification_required"
    assert snapshot.risk_paused is True
    assert snapshot.external_write_performed is False


@pytest.mark.parametrize(
    "url",
    [
        "http://www.zhaopin.com/job/job_1001.htm",
        "https://evil.example/job/job_1001.htm",
        "https://user:demo@example.com/job/job_1001.htm",
        "file:///C:/private/job_detail.html",
    ],
)
def test_navigation_rejects_non_https_non_allowlisted_or_credentialed_urls(url: str) -> None:
    connector, runtime = _connector()

    with pytest.raises(ValueError, match="允许域名|HTTPS|凭据"):
        connector.get_job_detail(
            PlatformJobDetailRequest(job_ref=_job_ref(), detail_url=url)
        )
    assert runtime.open_count == 0


def test_cross_platform_job_and_conversation_ids_are_rejected_before_browser_use() -> None:
    connector, runtime = _connector()
    with pytest.raises(PlatformBindingError):
        connector.get_job_detail(
            PlatformJobDetailRequest(
                job_ref=_job_ref("boss_candidate"),
                detail_url="https://www.zhaopin.com/job/job_1001.htm",
            )
        )
    with pytest.raises(PlatformBindingError):
        connector.resolve_conversation_target(
            PlatformEntityRef("boss_candidate", "conversation", "conversation_3001")
        )
    assert runtime.open_count == 0


def test_generic_workflow_runs_the_complete_offline_zhilian_read_preview_chain() -> None:
    connector, _ = _connector()
    registry = CandidatePlatformConnectorRegistry()
    registry.register(connector)
    workflow = CandidatePlatformWorkflowService(registry)

    session = workflow.inspect_session(ZHILIAN_PLATFORM_ID)
    search = workflow.search(
        PlatformJobSearchRequest(
            platform_id=ZHILIAN_PLATFORM_ID,
            keyword="AI Agent",
            maximum_scroll_rounds=4,
        )
    )
    job = search.jobs[0]
    detail = workflow.detail(
        PlatformJobDetailRequest(job_ref=job.job_ref, detail_url=job.detail_url)
    )
    inbox = workflow.inbox(ZHILIAN_PLATFORM_ID)
    conversation = inbox.conversations[0]
    target = workflow.conversation_target(conversation.conversation_ref)
    reply = workflow.reply_preview(
        target,
        reply_text="您好，我可以提供对应项目的可审计评测结果。",
        expected_last_message_ref=conversation.messages[-1].message_ref,
    )
    resume = ResumeSelectionPreview(
        resume_ref=PlatformEntityRef(
            ZHILIAN_PLATFORM_ID,
            "resume",
            "resume_zl_1",
        ),
        display_name="中文产品技术简历",
        content_sha256=sha256(b"offline-resume-content").hexdigest(),
    )
    application = workflow.application_preview(
        PlatformApplicationPrefillRequest(
            job_ref=job.job_ref,
            detail_url="https://www.zhaopin.com/apply/job_1001",
            fields={"email": "demo@example.com"},
            resume=resume,
        )
    )

    assert session.login_state == "logged_in"
    assert "检索增强" in detail.full_jd
    assert reply.blocked_final_action == "send_reply"
    assert application.blocked_final_action == "submit_application"
    assert all(
        result.external_write_performed is False
        for result in (session, search, detail, inbox, target, reply, application)
    )
