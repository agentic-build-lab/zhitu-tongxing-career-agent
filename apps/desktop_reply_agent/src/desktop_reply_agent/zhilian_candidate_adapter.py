from __future__ import annotations

from contextlib import contextmanager
from hashlib import sha256
from html.parser import HTMLParser
import re
from typing import Any, Iterator
from urllib.parse import urlencode, urljoin, urlparse

from .browser_automation import (
    BrowserPermission,
    BrowserRuntime,
    BrowserSessionOptions,
    require_permission,
)
from .candidate_platform_connector import (
    CandidatePlatformConnector,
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
    PlatformManualActionRequired,
    PlatformMessageSnapshot,
    PlatformReplyPreview,
    PlatformSessionSnapshot,
    semantic_fingerprint,
    utc_now_iso,
)
from .job_listing_status import (
    ACTIVE_PUBLIC,
    evaluate_job_listing_status,
)


ZHILIAN_PLATFORM_ID = "zhilian_candidate"
ZHILIAN_ALLOWED_DOMAINS = frozenset(
    {
        "www.zhaopin.com",
        "sou.zhaopin.com",
        "i.zhaopin.com",
        "passport.zhaopin.com",
    }
)
_VERIFICATION_MARKERS = (
    "验证码",
    "安全验证",
    "滑动验证",
    "访问异常",
    "操作频繁",
    "风险验证",
    "captcha",
    "geetest",
)
_RISK_MARKERS = (
    "账号风险",
    "访问受限",
    "risk control",
    "temporarily blocked",
)


class ZhilianLoginRequired(PlatformManualActionRequired):
    def __init__(self, message: str = "智联项目专属浏览器尚未登录") -> None:
        super().__init__("login_required", message)


class ZhilianVerificationRequired(PlatformManualActionRequired):
    def __init__(self, message: str = "智联页面要求验证码或安全验证") -> None:
        super().__init__("verification_required", message)


class ZhilianRiskPaused(PlatformManualActionRequired):
    def __init__(self, message: str = "智联页面触发风控，连接器已暂停") -> None:
        super().__init__("risk_paused", message)


class ZhilianPageContractError(RuntimeError):
    pass


class ZhilianJobUnavailable(RuntimeError):
    def __init__(
        self,
        message: str,
        *,
        listing_status: str = "expired",
        evidence_fingerprint: str = "",
    ) -> None:
        super().__init__(message)
        self.listing_status = listing_status
        self.evidence_fingerprint = evidence_fingerprint


class _ZhilianCandidatePageParser(HTMLParser):
    """Parse bounded semantic data attributes from an offline/live snapshot.

    The adapter intentionally treats unrecognized markup as unsupported instead
    of guessing page meaning or clicking controls.
    """

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.stack: list[str] = []
        self.all_text: list[str] = []
        self.page_kind = ""
        self.login_state = ""
        self.has_more: bool | None = None
        self.jobs: list[dict[str, Any]] = []
        self.detail: dict[str, Any] = {}
        self.conversations: list[dict[str, Any]] = []
        self.available_fields: set[str] = set()
        self.resume_options: set[str] = set()
        self.submit_control_count = 0
        self._job: dict[str, Any] | None = None
        self._job_depth = 0
        self._conversation: dict[str, Any] | None = None
        self._conversation_depth = 0
        self._message: dict[str, Any] | None = None
        self._message_depth = 0
        self._field_target: dict[str, Any] | None = None
        self._field_name = ""
        self._field_buffer: list[str] = []
        self._field_depth = 0

    @staticmethod
    def _attrs(attrs: list[tuple[str, str | None]]) -> dict[str, str]:
        return {str(key).casefold(): str(value or "") for key, value in attrs}

    @staticmethod
    def _true(value: str) -> bool:
        return value.strip().casefold() in {"1", "true", "yes"}

    def handle_starttag(
        self,
        tag: str,
        attrs: list[tuple[str, str | None]],
    ) -> None:
        self.stack.append(tag.casefold())
        values = self._attrs(attrs)
        if values.get("data-page-kind"):
            self.page_kind = values["data-page-kind"].strip().casefold()
            if self.page_kind == "job-detail":
                self.detail.update(
                    {
                        "job_id": values.get("data-job-id", ""),
                        "company_id": values.get("data-company-id", ""),
                        "listing_status": values.get("data-listing-status", ""),
                        "position_status": values.get("data-position-status", ""),
                        "job_status": values.get("data-job-status", ""),
                    }
                )
        if values.get("data-login-state"):
            self.login_state = values["data-login-state"].strip().casefold()
        if "data-has-more" in values:
            self.has_more = self._true(values["data-has-more"])

        is_job_card = self._true(values.get("data-job-card", "")) or (
            tag.casefold() in {"article", "li"}
            and bool(values.get("data-job-id"))
            and self.page_kind != "job-detail"
        )
        if is_job_card:
            if self._job is not None:
                raise ZhilianPageContractError("nested job cards are unsupported")
            self._job = {
                "job_id": values.get("data-job-id", ""),
                "company_id": values.get("data-company-id", ""),
                "detail_url": values.get("data-detail-url", ""),
            }
            self._job_depth = len(self.stack)

        if values.get("data-conversation-id"):
            if self._conversation is not None:
                raise ZhilianPageContractError(
                    "nested conversation cards are unsupported"
                )
            self._conversation = {
                "conversation_id": values.get("data-conversation-id", ""),
                "job_id": values.get("data-job-id", ""),
                "company_id": values.get("data-company-id", ""),
                "recruiter_id": values.get("data-recruiter-id", ""),
                "target_url": values.get("data-target-url", ""),
                "reply_control_count": int(
                    values.get("data-reply-control-count", "0") or 0
                ),
                "unread_count": int(values.get("data-unread-count", "0") or 0),
                "messages": [],
            }
            self._conversation_depth = len(self.stack)

        if values.get("data-message-id"):
            if self._conversation is None or self._message is not None:
                raise ZhilianPageContractError("message binding is ambiguous")
            self._message = {
                "message_id": values.get("data-message-id", ""),
                "direction": values.get("data-direction", ""),
                "sent_at": values.get("data-sent-at", ""),
                "text_parts": [],
            }
            self._message_depth = len(self.stack)

        field_name = values.get("data-field", "").strip().casefold()
        if field_name:
            if self._field_name:
                raise ZhilianPageContractError("nested semantic fields are unsupported")
            self._field_name = field_name
            self._field_buffer = []
            self._field_depth = len(self.stack)
            self._field_target = self._job or self._conversation or self.detail

        input_name = values.get("data-input-name", "").strip().casefold()
        if input_name:
            self.available_fields.add(input_name)
        resume_id = values.get("data-resume-id", "").strip()
        if resume_id:
            self.resume_options.add(resume_id)
        if self._true(values.get("data-submit-control", "")):
            self.submit_control_count += 1

    def handle_data(self, data: str) -> None:
        self.all_text.append(data)
        if self._field_name:
            self._field_buffer.append(data)
        if self._message is not None:
            self._message["text_parts"].append(data)

    def handle_endtag(self, tag: str) -> None:
        depth = len(self.stack)
        if self._field_name and depth == self._field_depth:
            text = re.sub(r"\s+", " ", "".join(self._field_buffer)).strip()
            if self._field_target is not None:
                self._field_target[self._field_name] = text
            self._field_target = None
            self._field_name = ""
            self._field_buffer = []
            self._field_depth = 0
        if self._message is not None and depth == self._message_depth:
            text = re.sub(
                r"\s+",
                " ",
                "".join(self._message.pop("text_parts")),
            ).strip()
            self._message["text"] = text
            if self._conversation is not None:
                self._conversation["messages"].append(self._message)
            self._message = None
            self._message_depth = 0
        if self._job is not None and depth == self._job_depth:
            self.jobs.append(self._job)
            self._job = None
            self._job_depth = 0
        if (
            self._conversation is not None
            and depth == self._conversation_depth
        ):
            self.conversations.append(self._conversation)
            self._conversation = None
            self._conversation_depth = 0
        if self.stack:
            self.stack.pop()

    @property
    def normalized_text(self) -> str:
        return re.sub(r"\s+", " ", "".join(self.all_text)).strip()


class ZhilianCandidateConnector(CandidatePlatformConnector):
    """Candidate-side Zhilian read/preview adapter.

    No method submits an application, sends a reply, performs login, reads an
    OTP, solves a CAPTCHA, or retries through a risk page.
    """

    platform_id = ZHILIAN_PLATFORM_ID
    connector_version = "1.0.0-preview"
    home_url = "https://www.zhaopin.com/"
    search_base_url = "https://sou.zhaopin.com/"
    inbox_url = "https://i.zhaopin.com/im"
    capabilities = PlatformConnectorCapabilities(
        platform_id=ZHILIAN_PLATFORM_ID,
        connector_version=connector_version,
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
        project_profile_scope=(
            "project_browser_profile:zhilian_candidate"
        ),
        network_route_id="project_direct:zhilian_candidate",
        external_writes_enabled=False,
    )

    def __init__(self, runtime: BrowserRuntime | Any | None = None) -> None:
        self.runtime = runtime or BrowserRuntime()
        self._conversation_targets: dict[str, PlatformConversationTarget] = {}
        self._active_detail_evidence: dict[str, str] = {}
        self.capabilities.validate()

    @staticmethod
    def _allowed_url(url: str) -> str:
        normalized = str(url).strip()
        parsed = urlparse(normalized)
        hostname = str(parsed.hostname or "").casefold()
        if (
            parsed.scheme != "https"
            or hostname not in ZHILIAN_ALLOWED_DOMAINS
            or parsed.username
            or parsed.password
            or parsed.port not in {None, 443}
        ):
            raise ValueError("智联连接器拒绝非允许域名、非 HTTPS 或带凭据的网址")
        return normalized

    @staticmethod
    def build_search_url(keyword: str, city: str = "") -> str:
        keyword = str(keyword).strip()
        city = str(city).strip()
        if not keyword:
            raise ValueError("智联岗位搜索关键词不能为空")
        query = {"kw": keyword}
        if city:
            query["jl"] = city
        return "https://sou.zhaopin.com/?" + urlencode(query)

    @staticmethod
    def _parse(html: str) -> _ZhilianCandidatePageParser:
        if len(html.encode("utf-8")) > 5_000_000:
            raise ZhilianPageContractError("智联页面快照超过 5MB 安全上限")
        parser = _ZhilianCandidatePageParser()
        parser.feed(html)
        return parser

    @classmethod
    def _session_state(
        cls,
        parser: _ZhilianCandidatePageParser,
        page_url: str,
    ) -> tuple[str, tuple[str, ...]]:
        text = parser.normalized_text.casefold()
        verification = tuple(
            marker for marker in _VERIFICATION_MARKERS if marker.casefold() in text
        )
        if verification:
            return "verification_required", verification
        risk = tuple(marker for marker in _RISK_MARKERS if marker.casefold() in text)
        if risk:
            return "risk_paused", risk
        explicit = parser.login_state
        path = urlparse(page_url).path.casefold()
        if explicit in {"logged_in", "logged_out"}:
            return explicit, ()
        if "login" in path or "passport" in urlparse(page_url).hostname.casefold():
            return "logged_out", ("login_redirect",)
        if any(marker in text for marker in ("我的简历", "退出登录", "消息中心")):
            return "logged_in", ()
        return "unknown", ("login_state_not_proven",)

    @classmethod
    def _require_logged_in(
        cls,
        parser: _ZhilianCandidatePageParser,
        page_url: str,
    ) -> None:
        state, reasons = cls._session_state(parser, page_url)
        if state == "verification_required":
            raise ZhilianVerificationRequired(
                "智联页面要求验证码或安全验证，已立即停止；检测到："
                + "、".join(reasons)
            )
        if state == "risk_paused":
            raise ZhilianRiskPaused(
                "智联页面触发风险限制，已立即停止；检测到："
                + "、".join(reasons)
            )
        if state != "logged_in":
            raise ZhilianLoginRequired(
                "智联项目专属浏览器登录状态未被证明，请只在独立登录窗口人工处理"
            )

    @contextmanager
    def _page(
        self,
        url: str,
        *,
        permission: BrowserPermission,
        headless: bool,
    ) -> Iterator[Any]:
        target = self._allowed_url(url)
        require_permission(permission, BrowserPermission.READ_ONLY)
        options = BrowserSessionOptions(
            adapter_id=self.platform_id,
            headless=headless,
            permission=permission,
        )
        options.validate()
        with self.runtime.open_context(options) as context:
            page = context.new_page()
            page.goto(target, wait_until="domcontentloaded", timeout=45_000)
            self._allowed_url(page.url)
            yield page

    def _save_evidence(self, prefix: str, page_url: str, html: str) -> str:
        self.runtime.save_html_evidence(prefix, page_url, html)
        return sha256((page_url + html).encode("utf-8")).hexdigest()

    def inspect_session(self, *, headless: bool = True) -> PlatformSessionSnapshot:
        with self._page(
            self.home_url,
            permission=BrowserPermission.READ_ONLY,
            headless=headless,
        ) as page:
            html = page.content()
            parser = self._parse(html)
            state, reasons = self._session_state(parser, page.url)
            snapshot = PlatformSessionSnapshot(
                platform_id=self.platform_id,
                profile_scope=self.capabilities.project_profile_scope,
                login_state=state,
                observed_url=self._allowed_url(page.url),
                observed_at=utc_now_iso(),
                reason_codes=reasons,
                risk_paused=state in {"verification_required", "risk_paused"},
                external_write_performed=False,
            )
            snapshot.validate()
            return snapshot

    def search_jobs(
        self,
        request: PlatformJobSearchRequest,
    ) -> PlatformJobSearchResult:
        request.validate()
        if request.platform_id != self.platform_id:
            raise PlatformBindingError("search request belongs to another platform")
        search_url = self.build_search_url(request.keyword, request.city)
        jobs: dict[str, PlatformJobSummary] = {}
        scroll_rounds = 0
        exhausted = False
        previous_fingerprint = ""
        unchanged_rounds = 0
        with self._page(
            search_url,
            permission=BrowserPermission.READ_ONLY,
            headless=request.headless,
        ) as page:
            while True:
                self._allowed_url(page.url)
                html = page.content()
                parser = self._parse(html)
                self._require_logged_in(parser, page.url)
                if parser.page_kind != "job-search":
                    raise ZhilianPageContractError(
                        "智联搜索页面语义未被识别，已停止滚动和采集"
                    )
                evidence_fingerprint = self._save_evidence(
                    "zhilian_search",
                    page.url,
                    html,
                )
                for raw in parser.jobs:
                    job_id = str(raw.get("job_id", "")).strip()
                    company_id = str(raw.get("company_id", "")).strip()
                    detail_url = self._allowed_url(
                        urljoin(page.url, str(raw.get("detail_url", "")))
                    )
                    if not job_id or not company_id:
                        raise ZhilianPageContractError(
                            "智联岗位卡缺少稳定岗位或公司标识"
                        )
                    summary = PlatformJobSummary(
                        job_ref=PlatformEntityRef(
                            self.platform_id,
                            "job",
                            job_id,
                        ),
                        company_ref=PlatformEntityRef(
                            self.platform_id,
                            "company",
                            company_id,
                        ),
                        job_title=str(raw.get("job_title", "")).strip(),
                        company_name=str(raw.get("company_name", "")).strip(),
                        detail_url=detail_url,
                        city=str(raw.get("city", "")).strip(),
                        salary_text=str(raw.get("salary", "")).strip(),
                        recruiter_name=str(raw.get("recruiter_name", "")).strip(),
                        recruiter_activity_text=str(
                            raw.get("hr_active", "")
                        ).strip(),
                        evidence_fingerprint=evidence_fingerprint,
                    )
                    summary.validate()
                    jobs[summary.job_ref.namespaced_id] = summary
                    if len(jobs) >= request.maximum_results:
                        break
                if len(jobs) >= request.maximum_results:
                    break
                current_fingerprint = sha256(html.encode("utf-8")).hexdigest()
                if current_fingerprint == previous_fingerprint:
                    unchanged_rounds += 1
                else:
                    unchanged_rounds = 0
                previous_fingerprint = current_fingerprint
                if parser.has_more is False or unchanged_rounds >= 1:
                    exhausted = True
                    break
                if scroll_rounds >= request.maximum_scroll_rounds:
                    break
                page.evaluate(
                    "window.scrollBy(0, Math.max(window.innerHeight * 0.85, 640))"
                )
                if hasattr(page, "wait_for_timeout"):
                    page.wait_for_timeout(250)
                scroll_rounds += 1
        result = PlatformJobSearchResult(
            platform_id=self.platform_id,
            search_url=search_url,
            jobs=tuple(list(jobs.values())[: request.maximum_results]),
            scroll_rounds=scroll_rounds,
            exhausted=exhausted,
            external_write_performed=False,
        )
        result.validate()
        return result

    def get_job_detail(
        self,
        request: PlatformJobDetailRequest,
    ) -> PlatformJobDetail:
        request.validate()
        request.job_ref.assert_platform(self.platform_id)
        detail_url = self._allowed_url(request.detail_url)
        with self._page(
            detail_url,
            permission=BrowserPermission.READ_ONLY,
            headless=True,
        ) as page:
            html = page.content()
            parser = self._parse(html)
            status_decision = evaluate_job_listing_status(
                source="智联招聘",
                url=page.url,
                visible_status_text=parser.normalized_text,
                page_html=html,
                raw_metadata={
                    "position_status": parser.detail.get("position_status", ""),
                    "job_status": parser.detail.get("job_status", ""),
                },
                explicit_status=parser.detail.get("listing_status", ""),
            )
            if status_decision.terminal:
                self._active_detail_evidence.pop(
                    request.job_ref.namespaced_id,
                    None,
                )
                evidence_fingerprint = self._save_evidence(
                    "zhilian_detail_terminal",
                    page.url,
                    html,
                )
                raise ZhilianJobUnavailable(
                    status_decision.reason,
                    listing_status=status_decision.status,
                    evidence_fingerprint=evidence_fingerprint,
                )
            self._require_logged_in(parser, page.url)
            if parser.page_kind != "job-detail":
                raise ZhilianPageContractError(
                    "智联详情页语义未被识别，已停止解析"
                )
            raw = parser.detail
            if str(raw.get("job_id", "")).strip() != request.job_ref.external_id:
                raise PlatformBindingError("智联详情页岗位标识与请求不一致")
            company_id = str(raw.get("company_id", "")).strip()
            if not company_id:
                raise ZhilianPageContractError("智联详情页缺少稳定公司标识")
            evidence_fingerprint = self._save_evidence(
                "zhilian_detail",
                page.url,
                html,
            )
            detail = PlatformJobDetail(
                job_ref=request.job_ref,
                company_ref=PlatformEntityRef(
                    self.platform_id,
                    "company",
                    company_id,
                ),
                job_title=str(raw.get("job_title", "")).strip(),
                company_name=str(raw.get("company_name", "")).strip(),
                detail_url=self._allowed_url(page.url),
                full_jd=str(raw.get("full_jd", "")).strip(),
                recruiter_name=str(raw.get("recruiter_name", "")).strip(),
                recruiter_activity_text=str(raw.get("hr_active", "")).strip(),
                evidence_fingerprint=evidence_fingerprint,
                external_write_performed=False,
                listing_status=ACTIVE_PUBLIC,
                listing_status_reason="智联当前详情页已通过终止状态检查",
            )
            detail.validate()
            self._active_detail_evidence[
                request.job_ref.namespaced_id
            ] = evidence_fingerprint
            return detail

    def snapshot_inbox(
        self,
        *,
        maximum_conversations: int = 100,
        headless: bool = True,
    ) -> PlatformInboxSnapshot:
        if type(maximum_conversations) is not int or not 1 <= maximum_conversations <= 200:
            raise ValueError("maximum_conversations must be between 1 and 200")
        with self._page(
            self.inbox_url,
            permission=BrowserPermission.READ_ONLY,
            headless=headless,
        ) as page:
            html = page.content()
            parser = self._parse(html)
            self._require_logged_in(parser, page.url)
            if parser.page_kind != "candidate-inbox":
                raise ZhilianPageContractError(
                    "智联收件箱页面语义未被识别，已停止同步"
                )
            self._save_evidence("zhilian_inbox", page.url, html)
            conversations: list[PlatformConversationSnapshot] = []
            self._conversation_targets.clear()
            for raw in parser.conversations[:maximum_conversations]:
                ids = {
                    key: str(raw.get(key, "")).strip()
                    for key in (
                        "conversation_id",
                        "job_id",
                        "company_id",
                        "recruiter_id",
                    )
                }
                if not all(ids.values()):
                    raise ZhilianPageContractError(
                        "智联会话缺少平台、岗位、公司或招聘者稳定标识"
                    )
                conversation_ref = PlatformEntityRef(
                    self.platform_id,
                    "conversation",
                    ids["conversation_id"],
                )
                job_ref = PlatformEntityRef(
                    self.platform_id,
                    "job",
                    ids["job_id"],
                )
                company_ref = PlatformEntityRef(
                    self.platform_id,
                    "company",
                    ids["company_id"],
                )
                recruiter_ref = PlatformEntityRef(
                    self.platform_id,
                    "recruiter",
                    ids["recruiter_id"],
                )
                messages = tuple(
                    PlatformMessageSnapshot(
                        message_ref=PlatformEntityRef(
                            self.platform_id,
                            "message",
                            str(item.get("message_id", "")).strip(),
                        ),
                        direction=str(item.get("direction", "")).strip(),
                        text=str(item.get("text", "")).strip(),
                        sent_at=str(item.get("sent_at", "")).strip(),
                    )
                    for item in raw.get("messages", [])
                )
                conversation = PlatformConversationSnapshot(
                    conversation_ref=conversation_ref,
                    job_ref=job_ref,
                    company_ref=company_ref,
                    recruiter_ref=recruiter_ref,
                    recruiter_name=str(raw.get("recruiter_name", "")).strip(),
                    unread_count=int(raw.get("unread_count", 0)),
                    messages=messages,
                    observed_url=self._allowed_url(page.url),
                )
                conversation.validate()
                target_url = self._allowed_url(
                    urljoin(page.url, str(raw.get("target_url", "")))
                )
                reply_control_count = int(raw.get("reply_control_count", 0))
                target_fingerprint = semantic_fingerprint(
                    {
                        "conversation": conversation_ref.namespaced_id,
                        "job": job_ref.namespaced_id,
                        "company": company_ref.namespaced_id,
                        "recruiter": recruiter_ref.namespaced_id,
                        "targetUrl": target_url,
                        "replyControlCount": reply_control_count,
                        "lastMessage": (
                            messages[-1].message_ref.namespaced_id
                            if messages
                            else ""
                        ),
                    }
                )
                if reply_control_count == 1 and messages:
                    target = PlatformConversationTarget(
                        conversation_ref=conversation_ref,
                        job_ref=job_ref,
                        company_ref=company_ref,
                        recruiter_ref=recruiter_ref,
                        last_message_ref=messages[-1].message_ref,
                        target_url=target_url,
                        target_fingerprint=target_fingerprint,
                        reply_control_count=1,
                        external_write_performed=False,
                    )
                    target.validate()
                    self._conversation_targets[
                        conversation_ref.namespaced_id
                    ] = target
                conversations.append(conversation)
            snapshot = PlatformInboxSnapshot(
                platform_id=self.platform_id,
                conversations=tuple(conversations),
                external_write_performed=False,
            )
            snapshot.validate()
            return snapshot

    def resolve_conversation_target(
        self,
        conversation_ref: PlatformEntityRef,
        *,
        headless: bool = True,
    ) -> PlatformConversationTarget:
        conversation_ref.validate()
        conversation_ref.assert_platform(self.platform_id)
        if conversation_ref.entity_type != "conversation":
            raise ValueError("conversation target requires a conversation reference")
        target = self._conversation_targets.get(conversation_ref.namespaced_id)
        if target is None:
            self.snapshot_inbox(headless=headless)
            target = self._conversation_targets.get(conversation_ref.namespaced_id)
        if target is None:
            raise ZhilianPageContractError(
                "智联会话不存在或回复控件不是唯一，不能生成回复目标"
            )
        target.validate()
        return target

    def preview_reply(
        self,
        target: PlatformConversationTarget,
        *,
        reply_text: str,
        expected_last_message_ref: PlatformEntityRef,
    ) -> PlatformReplyPreview:
        target.validate()
        target.conversation_ref.assert_platform(self.platform_id)
        expected_last_message_ref.assert_platform(self.platform_id)
        material = {
            "target": target.target_fingerprint,
            "replyText": str(reply_text).strip(),
            "lastMessage": expected_last_message_ref.namespaced_id,
            "blockedFinalAction": "send_reply",
        }
        preview = PlatformReplyPreview(
            preview_id=semantic_fingerprint(material),
            target=target,
            reply_text=str(reply_text).strip(),
            expected_last_message_ref=expected_last_message_ref,
            blocked_final_action="send_reply",
            external_write_performed=False,
        )
        preview.validate()
        return preview

    def preview_application(
        self,
        request: PlatformApplicationPrefillRequest,
        *,
        headless: bool = True,
    ) -> PlatformApplicationPrefillPreview:
        request.validate()
        request.job_ref.assert_platform(self.platform_id)
        if request.job_ref.namespaced_id not in self._active_detail_evidence:
            raise ZhilianPageContractError(
                "智联申请预览前必须先在同一连接器会话中核验当前详情页为公开在招"
            )
        detail_url = self._allowed_url(request.detail_url)
        with self._page(
            detail_url,
            permission=BrowserPermission.READ_ONLY,
            headless=headless,
        ) as page:
            html = page.content()
            parser = self._parse(html)
            self._require_logged_in(parser, page.url)
            if parser.page_kind != "application-preview":
                raise ZhilianPageContractError(
                    "智联申请预填页面语义未被识别，已停止预览"
                )
            if parser.submit_control_count != 1:
                raise ZhilianPageContractError(
                    "智联申请页最终提交控件不是唯一，已停止预览"
                )
            if request.resume.resume_ref.external_id not in parser.resume_options:
                raise PlatformBindingError(
                    "所选简历不在当前智联申请页的可选简历列表中"
                )
            accepted = {
                name: value
                for name, value in request.fields.items()
                if name in parser.available_fields
            }
            unsupported = tuple(
                sorted(set(request.fields) - parser.available_fields)
            )
            material = {
                "job": request.job_ref.namespaced_id,
                "detailUrl": self._allowed_url(page.url),
                "fields": accepted,
                "unsupportedFields": list(unsupported),
                "resume": request.resume.to_dict(),
                "plannedActions": [
                    "fill_fields",
                    "select_resume",
                    "stop_for_review",
                ],
                "blockedFinalAction": "submit_application",
            }
            self._save_evidence("zhilian_application_preview", page.url, html)
            preview = PlatformApplicationPrefillPreview(
                preview_id=semantic_fingerprint(material),
                job_ref=request.job_ref,
                detail_url=self._allowed_url(page.url),
                accepted_fields=accepted,
                unsupported_fields=unsupported,
                resume=request.resume,
                planned_actions=(
                    "fill_fields",
                    "select_resume",
                    "stop_for_review",
                ),
                blocked_final_action="submit_application",
                external_write_performed=False,
            )
            preview.validate()
            return preview
