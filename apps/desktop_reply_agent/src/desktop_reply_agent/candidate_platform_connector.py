from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from hashlib import sha256
import json
import re
from typing import Protocol
from urllib.parse import quote, urlparse


PLATFORM_OPERATIONS = frozenset(
    {
        "login_status",
        "search",
        "detail",
        "inbox",
        "conversation_target",
        "reply_preview",
        "application_prefill_preview",
    }
)
PLATFORM_ENTITY_TYPES = frozenset(
    {"job", "company", "recruiter", "conversation", "message", "resume"}
)
LOGIN_STATES = frozenset(
    {"logged_in", "logged_out", "verification_required", "risk_paused", "unknown"}
)
_PLATFORM_ID = re.compile(r"[a-z0-9][a-z0-9_-]{1,63}")
_LOCAL_OR_SECRET = re.compile(
    r"(?i)(?:(?<![a-z0-9])[a-z]:[\\/]|file:/{1,3}|\\\\|"
    r"/(?:home|users|tmp|private)/|"
    r"(?:api[_-]?key|access[_-]?token|password|secret)[\"']?\s*[=:])"
)


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def canonical_json(value: object) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def semantic_fingerprint(value: object) -> str:
    return sha256(canonical_json(value).encode("utf-8")).hexdigest()


def _platform_id(value: str) -> str:
    normalized = str(value).strip().casefold()
    if not _PLATFORM_ID.fullmatch(normalized):
        raise ValueError("platform_id must be a bounded lowercase identifier")
    return normalized


def _text(
    value: object,
    label: str,
    maximum: int,
    *,
    allow_empty: bool = False,
) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{label} must be a string")
    normalized = value.strip()
    if (
        (not allow_empty and not normalized)
        or len(normalized) > maximum
        or "\x00" in normalized
        or "\r" in normalized
    ):
        raise ValueError(f"{label} is invalid or too long")
    return normalized


def _https_url(value: str, label: str) -> str:
    normalized = _text(value, label, 2_000)
    parsed = urlparse(normalized)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username:
        raise ValueError(f"{label} must be an HTTPS URL without user info")
    return normalized


def reject_private_locator(value: object, label: str) -> None:
    if _LOCAL_OR_SECRET.search(canonical_json(value)):
        raise ValueError(f"{label} contains a local path or credential-like value")


@dataclass(frozen=True, slots=True)
class PlatformConnectorCapabilities:
    platform_id: str
    connector_version: str
    operations: tuple[str, ...]
    read_only: bool = True
    project_profile_scope: str = ""
    network_route_id: str = ""
    external_writes_enabled: bool = False

    def validate(self) -> None:
        platform_id = _platform_id(self.platform_id)
        if platform_id != self.platform_id:
            raise ValueError("platform_id must be normalized")
        _text(self.connector_version, "connector_version", 100)
        operations = tuple(dict.fromkeys(self.operations))
        if operations != self.operations or not operations:
            raise ValueError("connector operations must be a non-empty unique tuple")
        if not set(operations) <= PLATFORM_OPERATIONS:
            raise ValueError("connector declares an unknown platform operation")
        expected_scope = f"project_browser_profile:{platform_id}"
        if self.project_profile_scope != expected_scope:
            raise ValueError("connector must use its project-specific browser profile")
        expected_route = f"project_direct:{platform_id}"
        if self.network_route_id != expected_route:
            raise ValueError(
                "candidate platform connector must use its exact platform-specific "
                "direct route; VPN, proxy, shared, and fallback routes are forbidden"
            )
        if not self.read_only or self.external_writes_enabled:
            raise ValueError("candidate platform connector must remain read/preview-only")

    def supports(self, operation: str) -> bool:
        self.validate()
        return operation in self.operations

    def to_dict(self) -> dict[str, object]:
        self.validate()
        return {
            "platformId": self.platform_id,
            "connectorVersion": self.connector_version,
            "operations": list(self.operations),
            "readOnly": True,
            "projectProfileScope": self.project_profile_scope,
            "networkRouteId": self.network_route_id,
            "externalWritesEnabled": False,
        }


@dataclass(frozen=True, slots=True)
class PlatformEntityRef:
    platform_id: str
    entity_type: str
    external_id: str

    def validate(self) -> None:
        if _platform_id(self.platform_id) != self.platform_id:
            raise ValueError("entity platform_id must be normalized")
        if self.entity_type not in PLATFORM_ENTITY_TYPES:
            raise ValueError("platform entity_type is invalid")
        _text(self.external_id, "external_id", 300)

    @property
    def namespaced_id(self) -> str:
        self.validate()
        return (
            f"{self.platform_id}:{self.entity_type}:"
            f"{quote(self.external_id, safe='')}"
        )

    def assert_platform(self, expected_platform_id: str) -> None:
        expected = _platform_id(expected_platform_id)
        self.validate()
        if self.platform_id != expected:
            raise PlatformBindingError(
                "platform entity belongs to a different connector"
            )

    def to_dict(self) -> dict[str, str]:
        return {
            "platformId": self.platform_id,
            "entityType": self.entity_type,
            "externalId": self.external_id,
            "namespacedId": self.namespaced_id,
        }


@dataclass(frozen=True, slots=True)
class PlatformSessionSnapshot:
    platform_id: str
    profile_scope: str
    login_state: str
    observed_url: str
    observed_at: str = field(default_factory=utc_now_iso)
    reason_codes: tuple[str, ...] = ()
    risk_paused: bool = False
    external_write_performed: bool = False

    def validate(self) -> None:
        platform_id = _platform_id(self.platform_id)
        if self.platform_id != platform_id:
            raise ValueError("session platform_id must be normalized")
        if self.profile_scope != f"project_browser_profile:{platform_id}":
            raise ValueError("session profile scope does not match the platform")
        if self.login_state not in LOGIN_STATES:
            raise ValueError("platform login state is invalid")
        _https_url(self.observed_url, "observed_url")
        datetime.fromisoformat(self.observed_at.replace("Z", "+00:00"))
        if self.risk_paused != (
            self.login_state in {"verification_required", "risk_paused"}
        ):
            raise ValueError("risk pause must match verification/risk login state")
        if self.external_write_performed:
            raise ValueError("session inspection cannot perform an external write")

    def to_dict(self) -> dict[str, object]:
        self.validate()
        return {
            "platformId": self.platform_id,
            "profileScope": self.profile_scope,
            "loginState": self.login_state,
            "observedUrl": self.observed_url,
            "observedAt": self.observed_at,
            "reasonCodes": list(self.reason_codes),
            "riskPaused": self.risk_paused,
            "externalWritePerformed": False,
        }


@dataclass(frozen=True, slots=True)
class PlatformJobSearchRequest:
    platform_id: str
    keyword: str
    city: str = ""
    maximum_results: int = 50
    maximum_scroll_rounds: int = 12
    headless: bool = True

    def validate(self) -> None:
        if _platform_id(self.platform_id) != self.platform_id:
            raise ValueError("search platform_id must be normalized")
        _text(self.keyword, "keyword", 100)
        _text(self.city, "city", 100, allow_empty=True)
        if type(self.maximum_results) is not int or not 1 <= self.maximum_results <= 200:
            raise ValueError("maximum_results must be between 1 and 200")
        if (
            type(self.maximum_scroll_rounds) is not int
            or not 0 <= self.maximum_scroll_rounds <= 30
        ):
            raise ValueError("maximum_scroll_rounds must be between 0 and 30")


@dataclass(frozen=True, slots=True)
class PlatformJobSummary:
    job_ref: PlatformEntityRef
    company_ref: PlatformEntityRef
    job_title: str
    company_name: str
    detail_url: str
    city: str = ""
    salary_text: str = ""
    recruiter_name: str = ""
    recruiter_activity_text: str = ""
    evidence_fingerprint: str = ""
    listing_status: str = "needs_live_verification"
    listing_status_reason: str = "详情页状态尚未核验"

    def validate(self) -> None:
        from .job_listing_status import LISTING_STATUSES

        self.job_ref.validate()
        self.company_ref.validate()
        self.job_ref.assert_platform(self.company_ref.platform_id)
        if self.job_ref.entity_type != "job" or self.company_ref.entity_type != "company":
            raise ValueError("job summary entity bindings are invalid")
        _text(self.job_title, "job_title", 300)
        _text(self.company_name, "company_name", 300)
        _https_url(self.detail_url, "detail_url")
        for value, label, maximum in (
            (self.city, "city", 200),
            (self.salary_text, "salary_text", 200),
            (self.recruiter_name, "recruiter_name", 200),
            (self.recruiter_activity_text, "recruiter_activity_text", 300),
        ):
            _text(value, label, maximum, allow_empty=True)
        if self.evidence_fingerprint and not re.fullmatch(
            r"[0-9a-f]{64}", self.evidence_fingerprint
        ):
            raise ValueError("evidence_fingerprint must be SHA-256")
        if str(self.listing_status).strip().casefold() not in LISTING_STATUSES:
            raise ValueError("job summary listing status is invalid")
        _text(
            self.listing_status_reason,
            "listing_status_reason",
            500,
            allow_empty=True,
        )

    def to_dict(self) -> dict[str, object]:
        self.validate()
        return {
            "jobRef": self.job_ref.to_dict(),
            "companyRef": self.company_ref.to_dict(),
            "jobTitle": self.job_title,
            "companyName": self.company_name,
            "detailUrl": self.detail_url,
            "city": self.city,
            "salaryText": self.salary_text,
            "recruiterName": self.recruiter_name,
            "recruiterActivityText": self.recruiter_activity_text,
            "evidenceFingerprint": self.evidence_fingerprint,
            "listingStatus": self.listing_status,
            "listingStatusReason": self.listing_status_reason,
        }


@dataclass(frozen=True, slots=True)
class PlatformJobSearchResult:
    platform_id: str
    search_url: str
    jobs: tuple[PlatformJobSummary, ...]
    scroll_rounds: int
    exhausted: bool
    observed_at: str = field(default_factory=utc_now_iso)
    external_write_performed: bool = False

    def validate(self) -> None:
        platform_id = _platform_id(self.platform_id)
        if self.platform_id != platform_id:
            raise ValueError("search result platform_id must be normalized")
        _https_url(self.search_url, "search_url")
        if type(self.scroll_rounds) is not int or self.scroll_rounds < 0:
            raise ValueError("scroll_rounds must be non-negative")
        seen: set[str] = set()
        for job in self.jobs:
            job.validate()
            job.job_ref.assert_platform(platform_id)
            if job.job_ref.namespaced_id in seen:
                raise ValueError("search result contains duplicate platform job IDs")
            seen.add(job.job_ref.namespaced_id)
        if self.external_write_performed:
            raise ValueError("job search cannot perform an external write")

    def to_dict(self) -> dict[str, object]:
        self.validate()
        return {
            "platformId": self.platform_id,
            "searchUrl": self.search_url,
            "jobs": [job.to_dict() for job in self.jobs],
            "scrollRounds": self.scroll_rounds,
            "exhausted": self.exhausted,
            "observedAt": self.observed_at,
            "externalWritePerformed": False,
        }


@dataclass(frozen=True, slots=True)
class PlatformJobDetailRequest:
    job_ref: PlatformEntityRef
    detail_url: str

    def validate(self) -> None:
        self.job_ref.validate()
        if self.job_ref.entity_type != "job":
            raise ValueError("job detail request requires a job reference")
        _https_url(self.detail_url, "detail_url")


@dataclass(frozen=True, slots=True)
class PlatformJobDetail:
    job_ref: PlatformEntityRef
    company_ref: PlatformEntityRef
    job_title: str
    company_name: str
    detail_url: str
    full_jd: str
    recruiter_name: str = ""
    recruiter_activity_text: str = ""
    observed_at: str = field(default_factory=utc_now_iso)
    evidence_fingerprint: str = ""
    external_write_performed: bool = False
    listing_status: str = "active_public"
    listing_status_reason: str = "当前详情页已核验为公开在招"

    def validate(self) -> None:
        from .job_listing_status import (
            LISTING_STATUSES,
            is_recommendation_eligible_listing_status,
        )

        self.job_ref.validate()
        self.company_ref.validate()
        self.job_ref.assert_platform(self.company_ref.platform_id)
        _text(self.job_title, "job_title", 300)
        _text(self.company_name, "company_name", 300)
        _https_url(self.detail_url, "detail_url")
        _text(self.full_jd, "full_jd", 100_000)
        if len(self.full_jd) < 20:
            raise ValueError("full_jd is too short to be treated as complete")
        _text(self.recruiter_name, "recruiter_name", 200, allow_empty=True)
        _text(
            self.recruiter_activity_text,
            "recruiter_activity_text",
            300,
            allow_empty=True,
        )
        if not re.fullmatch(r"[0-9a-f]{64}", self.evidence_fingerprint):
            raise ValueError("detail evidence fingerprint must be SHA-256")
        if self.external_write_performed:
            raise ValueError("job detail cannot perform an external write")
        if str(self.listing_status).strip().casefold() not in LISTING_STATUSES:
            raise ValueError("job detail listing status is invalid")
        if not is_recommendation_eligible_listing_status(self.listing_status):
            raise ValueError("only a verified active listing can become job detail")
        _text(
            self.listing_status_reason,
            "listing_status_reason",
            500,
            allow_empty=True,
        )

    def to_dict(self) -> dict[str, object]:
        self.validate()
        return {
            "jobRef": self.job_ref.to_dict(),
            "companyRef": self.company_ref.to_dict(),
            "jobTitle": self.job_title,
            "companyName": self.company_name,
            "detailUrl": self.detail_url,
            "fullJd": self.full_jd,
            "recruiterName": self.recruiter_name,
            "recruiterActivityText": self.recruiter_activity_text,
            "observedAt": self.observed_at,
            "evidenceFingerprint": self.evidence_fingerprint,
            "externalWritePerformed": False,
            "listingStatus": self.listing_status,
            "listingStatusReason": self.listing_status_reason,
        }


@dataclass(frozen=True, slots=True)
class PlatformMessageSnapshot:
    message_ref: PlatformEntityRef
    direction: str
    text: str
    sent_at: str

    def validate(self) -> None:
        self.message_ref.validate()
        if self.message_ref.entity_type != "message":
            raise ValueError("message snapshot requires a message reference")
        if self.direction not in {"inbound", "outbound", "system"}:
            raise ValueError("message direction is invalid")
        _text(self.text, "message text", 20_000)
        _text(self.sent_at, "sent_at", 100, allow_empty=True)

    def to_dict(self) -> dict[str, object]:
        self.validate()
        return {
            "messageRef": self.message_ref.to_dict(),
            "direction": self.direction,
            "text": self.text,
            "sentAt": self.sent_at,
        }


@dataclass(frozen=True, slots=True)
class PlatformConversationSnapshot:
    conversation_ref: PlatformEntityRef
    job_ref: PlatformEntityRef
    company_ref: PlatformEntityRef
    recruiter_ref: PlatformEntityRef
    recruiter_name: str
    unread_count: int
    messages: tuple[PlatformMessageSnapshot, ...]
    observed_url: str

    def validate(self) -> None:
        refs = (
            self.conversation_ref,
            self.job_ref,
            self.company_ref,
            self.recruiter_ref,
        )
        for ref in refs:
            ref.validate()
            ref.assert_platform(self.conversation_ref.platform_id)
        if tuple(ref.entity_type for ref in refs) != (
            "conversation",
            "job",
            "company",
            "recruiter",
        ):
            raise ValueError("conversation entity bindings are invalid")
        _text(self.recruiter_name, "recruiter_name", 200)
        if type(self.unread_count) is not int or not 0 <= self.unread_count <= 10_000:
            raise ValueError("unread_count is invalid")
        for message in self.messages:
            message.validate()
            message.message_ref.assert_platform(self.conversation_ref.platform_id)
        _https_url(self.observed_url, "observed_url")

    def to_dict(self) -> dict[str, object]:
        self.validate()
        return {
            "conversationRef": self.conversation_ref.to_dict(),
            "jobRef": self.job_ref.to_dict(),
            "companyRef": self.company_ref.to_dict(),
            "recruiterRef": self.recruiter_ref.to_dict(),
            "recruiterName": self.recruiter_name,
            "unreadCount": self.unread_count,
            "messages": [message.to_dict() for message in self.messages],
            "observedUrl": self.observed_url,
        }


@dataclass(frozen=True, slots=True)
class PlatformInboxSnapshot:
    platform_id: str
    conversations: tuple[PlatformConversationSnapshot, ...]
    observed_at: str = field(default_factory=utc_now_iso)
    external_write_performed: bool = False

    def validate(self) -> None:
        platform_id = _platform_id(self.platform_id)
        if self.platform_id != platform_id:
            raise ValueError("inbox platform_id must be normalized")
        seen: set[str] = set()
        for conversation in self.conversations:
            conversation.validate()
            conversation.conversation_ref.assert_platform(platform_id)
            key = conversation.conversation_ref.namespaced_id
            if key in seen:
                raise ValueError("inbox contains duplicate conversation IDs")
            seen.add(key)
        if self.external_write_performed:
            raise ValueError("inbox snapshot cannot perform an external write")

    def to_dict(self) -> dict[str, object]:
        self.validate()
        return {
            "platformId": self.platform_id,
            "conversations": [item.to_dict() for item in self.conversations],
            "observedAt": self.observed_at,
            "externalWritePerformed": False,
        }


@dataclass(frozen=True, slots=True)
class PlatformConversationTarget:
    conversation_ref: PlatformEntityRef
    job_ref: PlatformEntityRef
    company_ref: PlatformEntityRef
    recruiter_ref: PlatformEntityRef
    last_message_ref: PlatformEntityRef
    target_url: str
    target_fingerprint: str
    reply_control_count: int
    external_write_performed: bool = False

    def validate(self) -> None:
        refs = (
            self.conversation_ref,
            self.job_ref,
            self.company_ref,
            self.recruiter_ref,
            self.last_message_ref,
        )
        for ref in refs:
            ref.validate()
            ref.assert_platform(self.conversation_ref.platform_id)
        if tuple(ref.entity_type for ref in refs) != (
            "conversation",
            "job",
            "company",
            "recruiter",
            "message",
        ):
            raise ValueError("conversation target entity bindings are invalid")
        _https_url(self.target_url, "target_url")
        if not re.fullmatch(r"[0-9a-f]{64}", self.target_fingerprint):
            raise ValueError("target_fingerprint must be SHA-256")
        if self.reply_control_count != 1:
            raise ValueError("conversation target must have exactly one reply control")
        expected = semantic_fingerprint(
            {
                "conversation": self.conversation_ref.namespaced_id,
                "job": self.job_ref.namespaced_id,
                "company": self.company_ref.namespaced_id,
                "recruiter": self.recruiter_ref.namespaced_id,
                "targetUrl": self.target_url,
                "replyControlCount": self.reply_control_count,
                "lastMessage": self.last_message_ref.namespaced_id,
            }
        )
        if self.target_fingerprint != expected:
            raise ValueError("conversation target fingerprint is invalid")
        if self.external_write_performed:
            raise ValueError("conversation target resolution cannot write externally")

    def to_dict(self) -> dict[str, object]:
        self.validate()
        return {
            "conversationRef": self.conversation_ref.to_dict(),
            "jobRef": self.job_ref.to_dict(),
            "companyRef": self.company_ref.to_dict(),
            "recruiterRef": self.recruiter_ref.to_dict(),
            "lastMessageRef": self.last_message_ref.to_dict(),
            "targetUrl": self.target_url,
            "targetFingerprint": self.target_fingerprint,
            "replyControlCount": 1,
            "externalWritePerformed": False,
        }


@dataclass(frozen=True, slots=True)
class PlatformReplyPreview:
    preview_id: str
    target: PlatformConversationTarget
    reply_text: str
    expected_last_message_ref: PlatformEntityRef
    blocked_final_action: str = "send_reply"
    external_write_performed: bool = False

    def validate(self) -> None:
        self.target.validate()
        _text(self.reply_text, "reply_text", 10_000)
        self.expected_last_message_ref.validate()
        self.expected_last_message_ref.assert_platform(
            self.target.conversation_ref.platform_id
        )
        if self.expected_last_message_ref.entity_type != "message":
            raise ValueError("reply preview must bind the last message")
        if self.expected_last_message_ref != self.target.last_message_ref:
            raise PlatformBindingError(
                "reply preview last message does not match its conversation target"
            )
        expected = semantic_fingerprint(
            {
                "target": self.target.target_fingerprint,
                "replyText": self.reply_text,
                "lastMessage": self.expected_last_message_ref.namespaced_id,
                "blockedFinalAction": self.blocked_final_action,
            }
        )
        if self.preview_id != expected:
            raise ValueError("reply preview fingerprint is invalid")
        if self.blocked_final_action != "send_reply" or self.external_write_performed:
            raise ValueError("reply preview must block the final send action")

    def to_dict(self) -> dict[str, object]:
        self.validate()
        return {
            "previewId": self.preview_id,
            "target": self.target.to_dict(),
            "replyText": self.reply_text,
            "expectedLastMessageRef": self.expected_last_message_ref.to_dict(),
            "blockedFinalAction": "send_reply",
            "externalWritePerformed": False,
        }


@dataclass(frozen=True, slots=True)
class ResumeSelectionPreview:
    resume_ref: PlatformEntityRef
    display_name: str
    content_sha256: str

    def validate(self) -> None:
        self.resume_ref.validate()
        if self.resume_ref.entity_type != "resume":
            raise ValueError("resume selection requires a resume reference")
        _text(self.display_name, "resume display_name", 300)
        if not re.fullmatch(r"[0-9a-f]{64}", self.content_sha256):
            raise ValueError("resume content_sha256 must be SHA-256")

    def to_dict(self) -> dict[str, object]:
        self.validate()
        return {
            "resumeRef": self.resume_ref.to_dict(),
            "displayName": self.display_name,
            "contentSha256": self.content_sha256,
        }


@dataclass(frozen=True, slots=True)
class PlatformApplicationPrefillRequest:
    job_ref: PlatformEntityRef
    detail_url: str
    fields: dict[str, str]
    resume: ResumeSelectionPreview

    def validate(self) -> None:
        self.job_ref.validate()
        if self.job_ref.entity_type != "job":
            raise ValueError("application preview requires a job reference")
        _https_url(self.detail_url, "detail_url")
        self.resume.validate()
        self.resume.resume_ref.assert_platform(self.job_ref.platform_id)
        if not isinstance(self.fields, dict) or len(self.fields) > 50:
            raise ValueError("prefill fields must be a bounded object")
        normalized: dict[str, str] = {}
        for key, value in self.fields.items():
            field_name = _text(key, "prefill field name", 100)
            if not re.fullmatch(r"[a-z][a-z0-9_]{1,63}", field_name):
                raise ValueError("prefill field name must be snake_case")
            normalized[field_name] = _text(
                value,
                f"prefill field {field_name}",
                2_000,
                allow_empty=True,
            )
        if normalized != self.fields:
            raise ValueError("prefill fields must be normalized")
        reject_private_locator(self.fields, "prefill fields")


@dataclass(frozen=True, slots=True)
class PlatformApplicationPrefillPreview:
    preview_id: str
    job_ref: PlatformEntityRef
    detail_url: str
    accepted_fields: dict[str, str]
    unsupported_fields: tuple[str, ...]
    resume: ResumeSelectionPreview
    planned_actions: tuple[str, ...]
    blocked_final_action: str = "submit_application"
    external_write_performed: bool = False

    def validate(self) -> None:
        self.job_ref.validate()
        _https_url(self.detail_url, "detail_url")
        self.resume.validate()
        self.resume.resume_ref.assert_platform(self.job_ref.platform_id)
        reject_private_locator(self.accepted_fields, "accepted prefill fields")
        if self.planned_actions != ("fill_fields", "select_resume", "stop_for_review"):
            raise ValueError("application preview actions must stop for review")
        if self.blocked_final_action != "submit_application":
            raise ValueError("application preview must block final submission")
        expected = semantic_fingerprint(
            {
                "job": self.job_ref.namespaced_id,
                "detailUrl": self.detail_url,
                "fields": self.accepted_fields,
                "unsupportedFields": list(self.unsupported_fields),
                "resume": self.resume.to_dict(),
                "plannedActions": list(self.planned_actions),
                "blockedFinalAction": self.blocked_final_action,
            }
        )
        if self.preview_id != expected:
            raise ValueError("application preview fingerprint is invalid")
        if self.external_write_performed:
            raise ValueError("application preview cannot submit externally")

    def to_dict(self) -> dict[str, object]:
        self.validate()
        return {
            "previewId": self.preview_id,
            "jobRef": self.job_ref.to_dict(),
            "detailUrl": self.detail_url,
            "acceptedFields": dict(self.accepted_fields),
            "unsupportedFields": list(self.unsupported_fields),
            "resume": self.resume.to_dict(),
            "plannedActions": list(self.planned_actions),
            "blockedFinalAction": "submit_application",
            "externalWritePerformed": False,
        }


class CandidatePlatformConnector(Protocol):
    platform_id: str
    capabilities: PlatformConnectorCapabilities

    def inspect_session(self, *, headless: bool = True) -> PlatformSessionSnapshot: ...

    def search_jobs(self, request: PlatformJobSearchRequest) -> PlatformJobSearchResult: ...

    def get_job_detail(self, request: PlatformJobDetailRequest) -> PlatformJobDetail: ...

    def snapshot_inbox(self, *, maximum_conversations: int = 100, headless: bool = True) -> PlatformInboxSnapshot: ...

    def resolve_conversation_target(self, conversation_ref: PlatformEntityRef, *, headless: bool = True) -> PlatformConversationTarget: ...

    def preview_reply(self, target: PlatformConversationTarget, *, reply_text: str, expected_last_message_ref: PlatformEntityRef) -> PlatformReplyPreview: ...

    def preview_application(self, request: PlatformApplicationPrefillRequest, *, headless: bool = True) -> PlatformApplicationPrefillPreview: ...


class PlatformConnectorError(RuntimeError):
    pass


class PlatformCapabilityUnavailable(PlatformConnectorError):
    pass


class PlatformBindingError(PlatformConnectorError):
    pass


class PlatformManualActionRequired(PlatformConnectorError):
    def __init__(self, code: str, message: str) -> None:
        self.code = _text(code, "manual action code", 100)
        super().__init__(message)


class CandidatePlatformConnectorRegistry:
    """Connector dispatch keyed only by platform ID, never by BOSS class type."""

    def __init__(self) -> None:
        self._connectors: dict[str, CandidatePlatformConnector] = {}

    def register(self, connector: CandidatePlatformConnector) -> None:
        platform_id = _platform_id(connector.platform_id)
        connector.capabilities.validate()
        if connector.capabilities.platform_id != platform_id:
            raise PlatformBindingError("connector capability platform binding differs")
        if platform_id in self._connectors:
            raise ValueError(f"platform connector is already registered: {platform_id}")
        self._connectors[platform_id] = connector

    def get(self, platform_id: str) -> CandidatePlatformConnector:
        normalized = _platform_id(platform_id)
        connector = self._connectors.get(normalized)
        if connector is None:
            raise KeyError(f"platform connector is not installed: {normalized}")
        return connector

    def installed_platform_ids(self) -> tuple[str, ...]:
        return tuple(sorted(self._connectors))


class CandidatePlatformWorkflowService:
    """Platform-neutral read/preview workflow with cross-platform binding checks."""

    def __init__(self, registry: CandidatePlatformConnectorRegistry) -> None:
        self.registry = registry

    def _connector(self, platform_id: str, operation: str) -> CandidatePlatformConnector:
        connector = self.registry.get(platform_id)
        if not connector.capabilities.supports(operation):
            raise PlatformCapabilityUnavailable(
                f"platform {connector.platform_id} does not support {operation}"
            )
        return connector

    @staticmethod
    def _assert_no_external_write(result: object) -> None:
        if getattr(result, "external_write_performed", None) is not False:
            raise PlatformBindingError("connector result did not prove externalWrite=false")

    def inspect_session(self, platform_id: str, *, headless: bool = True) -> PlatformSessionSnapshot:
        connector = self._connector(platform_id, "login_status")
        result = connector.inspect_session(headless=headless)
        result.validate()
        if result.platform_id != connector.platform_id:
            raise PlatformBindingError("session result crossed platform boundary")
        self._assert_no_external_write(result)
        return result

    def search(self, request: PlatformJobSearchRequest) -> PlatformJobSearchResult:
        request.validate()
        connector = self._connector(request.platform_id, "search")
        result = connector.search_jobs(request)
        result.validate()
        if result.platform_id != connector.platform_id:
            raise PlatformBindingError("search result crossed platform boundary")
        self._assert_no_external_write(result)
        return result

    def detail(self, request: PlatformJobDetailRequest) -> PlatformJobDetail:
        request.validate()
        connector = self._connector(request.job_ref.platform_id, "detail")
        result = connector.get_job_detail(request)
        result.validate()
        if result.job_ref != request.job_ref:
            raise PlatformBindingError("job detail does not match requested platform job")
        self._assert_no_external_write(result)
        return result

    def inbox(self, platform_id: str, *, maximum_conversations: int = 100, headless: bool = True) -> PlatformInboxSnapshot:
        connector = self._connector(platform_id, "inbox")
        result = connector.snapshot_inbox(
            maximum_conversations=maximum_conversations,
            headless=headless,
        )
        result.validate()
        if result.platform_id != connector.platform_id:
            raise PlatformBindingError("inbox result crossed platform boundary")
        self._assert_no_external_write(result)
        return result

    def conversation_target(self, conversation_ref: PlatformEntityRef, *, headless: bool = True) -> PlatformConversationTarget:
        conversation_ref.validate()
        connector = self._connector(
            conversation_ref.platform_id,
            "conversation_target",
        )
        result = connector.resolve_conversation_target(
            conversation_ref,
            headless=headless,
        )
        result.validate()
        if result.conversation_ref != conversation_ref:
            raise PlatformBindingError("conversation target does not match request")
        self._assert_no_external_write(result)
        return result

    def reply_preview(self, target: PlatformConversationTarget, *, reply_text: str, expected_last_message_ref: PlatformEntityRef) -> PlatformReplyPreview:
        target.validate()
        expected_last_message_ref.validate()
        if expected_last_message_ref != target.last_message_ref:
            raise PlatformBindingError(
                "reply preview last message does not match its conversation target"
            )
        connector = self._connector(
            target.conversation_ref.platform_id,
            "reply_preview",
        )
        result = connector.preview_reply(
            target,
            reply_text=reply_text,
            expected_last_message_ref=expected_last_message_ref,
        )
        result.validate()
        if result.target.target_fingerprint != target.target_fingerprint:
            raise PlatformBindingError("reply preview changed its conversation target")
        self._assert_no_external_write(result)
        return result

    def application_preview(self, request: PlatformApplicationPrefillRequest, *, headless: bool = True) -> PlatformApplicationPrefillPreview:
        request.validate()
        connector = self._connector(
            request.job_ref.platform_id,
            "application_prefill_preview",
        )
        result = connector.preview_application(request, headless=headless)
        result.validate()
        if result.job_ref != request.job_ref:
            raise PlatformBindingError("application preview changed its platform job")
        self._assert_no_external_write(result)
        return result
