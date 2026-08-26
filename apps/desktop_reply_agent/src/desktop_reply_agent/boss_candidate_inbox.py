from __future__ import annotations

import re
from datetime import datetime, timezone
from hashlib import sha256
from typing import Any

from .boss_job_adapter import (
    BossJobAdapter,
    BossLoginRequired,
)
from .browser_automation import (
    BrowserAutomationError,
    BrowserPermission,
    BrowserRuntime,
    BrowserSessionOptions,
    require_permission,
)
from .candidate_automation_store import CandidateAutomationStore

CHAT_URL = "https://www.zhipin.com/web/geek/chat"
INBOX_BASELINE_CURSOR = "boss_candidate_polling_baseline"
CONVERSATION_SELECTORS = (
    "[data-conversation-id]",
    "[data-chat-id]",
    ".chat-list li",
    ".user-list li",
    "[class*='conversation-item']",
    "[class*='chat-item']",
)
MESSAGE_SELECTORS = (
    "[data-message-id]",
    "[class*='message-item']",
    "[class*='chat-message']",
)
LIST_PREVIEW_SELECTORS = (
    "[class*='last-message']",
    "[class*='last-msg']",
    "[class*='message-preview']",
    "[class*='preview']",
)


def _clean(value: object, maximum: int = 2000) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()[:maximum]


class BossCandidateInboxPollingService:
    """Read every unread candidate conversation from the project BOSS profile."""

    def __init__(
        self,
        store: CandidateAutomationStore,
        runtime: BrowserRuntime | None = None,
    ) -> None:
        self.store = store
        self.runtime = runtime or BrowserRuntime()

    def _baseline_cursor_key(self) -> str:
        return f"{INBOX_BASELINE_CURSOR}:{self._profile_identity_digest()}"

    def _profile_identity_digest(self) -> str:
        profile_path = self.runtime.profile_path("boss_jobs")
        stat = profile_path.stat()
        identity = "|".join(
            (
                str(profile_path.resolve()),
                str(getattr(stat, "st_ctime_ns", 0)),
            )
        )
        return sha256(identity.encode("utf-8")).hexdigest()[:24]

    def _account_scope(self) -> str:
        return (
            "project_browser_profile:boss_jobs_candidate:"
            + self._profile_identity_digest()
        )

    @staticmethod
    def _first_locator(page, selectors: tuple[str, ...]):  # type: ignore[no-untyped-def]
        for selector in selectors:
            locator = page.locator(selector)
            try:
                if locator.count() > 0:
                    return locator
            except Exception:
                continue
        return page.locator(".__candidate_inbox_no_match__")

    @staticmethod
    def _text(root, selectors: tuple[str, ...]) -> str:  # type: ignore[no-untyped-def]
        for selector in selectors:
            try:
                value = _clean(root.locator(selector).first.inner_text(timeout=800), 240)
            except Exception:
                value = ""
            if value:
                return value
        return ""

    @staticmethod
    def _attribute(root, names: tuple[str, ...]) -> str:  # type: ignore[no-untyped-def]
        for name in names:
            try:
                value = _clean(root.get_attribute(name, timeout=500), 500)
            except Exception:
                value = ""
            if value and re.fullmatch(r"[A-Za-z0-9_:/.-]{3,500}", value):
                return value
        return ""

    @classmethod
    def _message(cls, element, observed_at: str) -> dict[str, str] | None:  # type: ignore[no-untyped-def]
        text = cls._text(
            element,
            (
                "[class*='message-text']",
                "[class*='text']",
                "[class*='content']",
            ),
        )
        if not text:
            try:
                text = _clean(element.inner_text(timeout=800))
            except Exception:
                return None
        try:
            classes = _clean(element.get_attribute("class", timeout=500)).casefold()
            explicit = _clean(
                element.get_attribute("data-direction", timeout=500)
            ).casefold()
        except Exception:
            classes = ""
            explicit = ""
        candidate_terms = ("self", "mine", "myself", "geek", "item-my")
        recruiter_terms = (
            "recruiter",
            "boss",
            "other",
            "friend",
            "item-friend",
        )
        if explicit in {"candidate", "self", "mine", "geek"} or any(
            term in classes for term in candidate_terms
        ):
            direction = "candidate"
        elif explicit in {"recruiter", "boss", "other", "friend"} or any(
            term in classes for term in recruiter_terms
        ):
            direction = "recruiter"
        else:
            direction = "unknown"
        return {
            "direction": direction,
            "text": text,
            "timeText": cls._text(element, ("time", "[class*='time']")),
            "externalMessageId": cls._attribute(
                element,
                ("data-message-id", "data-msg-id", "data-id"),
            ),
            "observedAt": observed_at,
            "messageFingerprint": "",
        }

    def _conversation(
        self,
        page,  # type: ignore[no-untyped-def]
        element,  # type: ignore[no-untyped-def]
        index: int,
        *,
        include_messages: bool,
        observed_at: str,
    ) -> dict[str, Any] | None:
        try:
            card_text = _clean(element.inner_text(timeout=1000), 1000)
        except Exception:
            return None
        recruiter = self._text(
            element,
            ("[class*='name']", "[class*='recruiter']", "[class*='boss-name']"),
        )
        company = self._text(
            element,
            ("[class*='company']", "[class*='brand']"),
        )
        job_title = self._text(
            element,
            ("[class*='job']", "[class*='position']"),
        )
        conversation_id = self._attribute(
            element,
            (
                "data-conversation-id",
                "data-chat-id",
                "data-user-id",
                "data-id",
            ),
        )
        if not conversation_id:
            stable_visible_identity = "|".join(
                (recruiter, company, job_title)
            ).strip("|")
            material = stable_visible_identity or card_text[:240]
            conversation_id = "boss_chat_" + sha256(
                material.encode("utf-8")
            ).hexdigest()[:32]
        unread_text = self._text(
            element,
            ("[class*='unread']", "[class*='badge']"),
        )
        unread_digits = re.sub(r"\D", "", unread_text)
        unread_count = int(unread_digits) if unread_digits else int(bool(unread_text))
        preview_text = self._text(element, LIST_PREVIEW_SELECTORS)
        preview_fingerprint = (
            sha256(preview_text.encode("utf-8")).hexdigest()
            if preview_text
            else ""
        )
        result: dict[str, Any] = {
            "conversationId": conversation_id,
            "recruiterName": recruiter,
            "companyName": company,
            "jobTitle": job_title,
            "unreadCount": unread_count,
            "listPreviewText": preview_text,
            "listPreviewFingerprint": preview_fingerprint,
            "detailCaptured": False,
            "messages": [],
        }
        if not include_messages:
            return result
        try:
            element.click(timeout=3000)
            page.wait_for_timeout(400)
        except Exception as exc:
            raise BrowserAutomationError(
                f"无法打开候选人会话列表第{index + 1}项：{exc}"
            ) from exc
        result["recruiterName"] = result["recruiterName"] or self._text(
            page,
            ("[class*='chat'] [class*='name']", "[class*='boss-name']"),
        )
        result["companyName"] = result["companyName"] or self._text(
            page,
            ("[class*='chat'] [class*='company']", "[class*='brand']"),
        )
        result["jobTitle"] = result["jobTitle"] or self._text(
            page,
            ("[class*='chat'] [class*='job']", "[class*='position']"),
        )
        messages = self._first_locator(page, MESSAGE_SELECTORS)
        try:
            count = min(messages.count(), 100)
        except Exception:
            count = 0
        for message_index in range(max(0, count - 100), count):
            message = self._message(messages.nth(message_index), observed_at)
            if message is not None:
                result["messages"].append(message)
        result["detailCaptured"] = True
        return result

    def sync(self, *, headless: bool = True, limit: int = 100) -> dict[str, int]:
        baseline_cursor_key = self._baseline_cursor_key()
        baseline_complete = self.store.load_cursor(baseline_cursor_key) > 0
        rotation_cursor_key = f"{baseline_cursor_key}:rotation"
        rotation_cursor = self.store.load_cursor(rotation_cursor_key)
        preview_reader = getattr(
            self.store,
            "conversation_preview_fingerprints",
            None,
        )
        account_scope = self._account_scope()
        if callable(preview_reader):
            try:
                stored_previews = preview_reader(
                    platform_id="boss_jobs_candidate",
                    account_scope=account_scope,
                )
            except TypeError:
                stored_previews = preview_reader()
        else:
            stored_previews = {}
        options = BrowserSessionOptions(
            adapter_id="boss_jobs",
            headless=headless,
            permission=BrowserPermission.READ_ONLY,
        )
        require_permission(options.permission, BrowserPermission.READ_ONLY)
        observed_at = datetime.now(timezone.utc).isoformat()
        conversations: list[dict[str, Any]] = []
        with self.runtime.open_context(options) as context:
            page = context.pages[0] if context.pages else context.new_page()
            page.goto(CHAT_URL, wait_until="domcontentloaded", timeout=45_000)
            page.wait_for_timeout(1500)
            BossJobAdapter._ensure_available(page)
            body_text = BossJobAdapter._body_text(page)
            if (
                "登录/注册" in body_text
                or "扫码登录" in body_text
                or "/web/user" in page.url.casefold()
            ):
                raise BossLoginRequired(
                    "项目专用BOSS浏览器尚未登录，无法轮询候选人消息"
                )
            items = self._first_locator(page, CONVERSATION_SELECTORS)
            try:
                item_count = min(items.count(), max(1, min(limit, 200)))
            except Exception:
                item_count = 0
            if item_count == 0:
                raise BrowserAutomationError(
                    "BOSS沟通页已打开，但没有识别到候选人会话列表"
                )
            rotation_size = min(10, item_count)
            rotation_start = rotation_cursor % item_count
            rotation_indices = {
                (rotation_start + offset) % item_count
                for offset in range(rotation_size)
            }
            seen_conversation_ids: set[str] = set()
            for index in range(item_count):
                item = items.nth(index)
                summary = self._conversation(
                    page,
                    item,
                    index,
                    include_messages=False,
                    observed_at=observed_at,
                )
                if summary is None:
                    continue
                conversation_id = str(summary["conversationId"])
                if conversation_id in seen_conversation_ids:
                    continue
                seen_conversation_ids.add(conversation_id)
                # Historical detail rotation is useful only while establishing
                # the first baseline.  Afterwards opening already-read rows on
                # every poll creates needless navigation and can look like a
                # refresh loop to the platform and the user.
                should_open = (
                    index in rotation_indices
                    if not baseline_complete
                    else (
                        int(summary["unreadCount"]) > 0
                        or bool(
                            summary.get("listPreviewFingerprint")
                            and stored_previews.get(conversation_id)
                            != summary.get("listPreviewFingerprint")
                        )
                    )
                )
                if should_open:
                    detailed_summary = self._conversation(
                        page,
                        item,
                        index,
                        include_messages=True,
                        observed_at=observed_at,
                    )
                    # BOSS may replace the selected conversation node while the
                    # detail pane is opening.  Keep the already captured list
                    # summary when that transient re-render makes the second
                    # read unavailable instead of inserting None into the
                    # snapshot and failing the whole inbox poll later.
                    if detailed_summary is not None:
                        summary = detailed_summary
                conversations.append(summary)
        result = self.store.record_inbox_snapshot(
            {
                "schemaVersion": 1,
                "platformId": "boss_jobs_candidate",
                "accountScope": account_scope,
                "observedAt": observed_at,
                "isBaseline": not baseline_complete,
                "conversations": conversations,
                "activeConversation": None,
            },
            enqueue_replies=baseline_complete,
        )
        baseline_completed_now = False
        if not baseline_complete:
            next_rotation_cursor = rotation_cursor + rotation_size
            if next_rotation_cursor >= item_count:
                self.store.save_cursor(baseline_cursor_key, 1)
                self.store.save_cursor(rotation_cursor_key, 0)
                baseline_completed_now = True
            else:
                self.store.save_cursor(
                    rotation_cursor_key,
                    next_rotation_cursor,
                )
        else:
            self.store.save_cursor(rotation_cursor_key, 0)
        return {
            **result,
            "openedConversations": sum(
                1 for item in conversations if item.get("messages")
            ),
            "baselineCreated": int(baseline_completed_now),
            "baselineInProgress": int(
                not baseline_complete and not baseline_completed_now
            ),
        }
