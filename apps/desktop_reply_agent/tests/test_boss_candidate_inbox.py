from __future__ import annotations

from contextlib import contextmanager
from html.parser import HTMLParser
from pathlib import Path

from desktop_reply_agent.boss_candidate_inbox import (
    BossCandidateInboxPollingService,
)


class _FakeLocator:
    def __init__(
        self,
        *,
        text: str = "",
        attributes: dict[str, str] | None = None,
        children: dict[str, "_FakeLocator"] | None = None,
    ) -> None:
        self.text = text
        self.attributes = attributes or {}
        self.children = children or {}

    @property
    def first(self):
        return self

    def locator(self, selector: str):
        return self.children.get(selector, _FakeLocator())

    def inner_text(self, timeout: int = 0) -> str:
        return self.text

    def get_attribute(self, name: str, timeout: int = 0) -> str:
        return self.attributes.get(name, "")


class _InboxFixtureParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.messages: list[_FakeLocator] = []
        self.current: _FakeLocator | None = None
        self.capture = ""

    def handle_starttag(self, tag: str, attrs) -> None:
        attributes = {str(key): str(value or "") for key, value in attrs}
        classes = attributes.get("class", "")
        if tag == "div" and "chat-message" in classes:
            self.current = _FakeLocator(attributes=attributes, children={})
            self.messages.append(self.current)
        elif self.current is not None and "message-text" in classes:
            self.capture = "message"
        elif self.current is not None and tag == "time":
            self.capture = "time"

    def handle_endtag(self, tag: str) -> None:
        if tag == "div" and self.current is not None:
            self.current = None
        if tag in {"span", "time"}:
            self.capture = ""

    def handle_data(self, data: str) -> None:
        value = " ".join(data.split())
        if not value or self.current is None:
            return
        if self.capture == "message":
            self.current.children["[class*='message-text']"] = _FakeLocator(
                text=value
            )
        elif self.capture == "time":
            self.current.children["time"] = _FakeLocator(text=value)


def test_candidate_inbox_direction_parser_is_conservative_and_bounded() -> None:
    recruiter = _FakeLocator(
        text="fallback",
        attributes={
            "class": "chat-message item-friend",
            "data-message-id": "message_a",
        },
        children={
            "[class*='message-text']": _FakeLocator(text="您好，方便聊聊吗"),
            "time": _FakeLocator(text="10:30"),
        },
    )
    candidate = _FakeLocator(
        attributes={"class": "chat-message item-myself"},
        children={
            "[class*='message-text']": _FakeLocator(text="您好，可以的"),
        },
    )
    unknown = _FakeLocator(
        attributes={"class": "chat-message"},
        children={
            "[class*='message-text']": _FakeLocator(text="方向不明确"),
        },
    )

    recruiter_message = BossCandidateInboxPollingService._message(
        recruiter,
        "2026-07-26T00:00:00+00:00",
    )
    candidate_message = BossCandidateInboxPollingService._message(
        candidate,
        "2026-07-26T00:00:00+00:00",
    )
    unknown_message = BossCandidateInboxPollingService._message(
        unknown,
        "2026-07-26T00:00:00+00:00",
    )

    assert recruiter_message["direction"] == "recruiter"
    assert recruiter_message["externalMessageId"] == "message_a"
    assert candidate_message["direction"] == "candidate"
    assert unknown_message["direction"] == "unknown"


def test_desensitized_chat_dom_fixture_replays_hr_requirements() -> None:
    fixture = Path(__file__).with_name("fixtures") / "boss_candidate_chat.html"
    parser = _InboxFixtureParser()
    parser.feed(fixture.read_text(encoding="utf-8"))

    messages = [
        BossCandidateInboxPollingService._message(
            element,
            "2026-07-26T00:00:00+00:00",
        )
        for element in parser.messages
    ]

    assert [message["direction"] for message in messages] == [
        "recruiter",
        "candidate",
    ]
    assert messages[0]["externalMessageId"] == "message_hr_001"
    assert "PyTorch" in messages[0]["text"]


def test_sync_keeps_list_summary_when_detail_node_is_replaced(
    tmp_path: Path,
    monkeypatch,
) -> None:
    class _Store:
        def __init__(self) -> None:
            self.snapshot = None

        def load_cursor(self, key: str) -> int:
            return 1

        def save_cursor(self, key: str, value: int) -> None:
            return None

        def record_inbox_snapshot(self, snapshot, *, enqueue_replies: bool):
            self.snapshot = snapshot
            return {"recordedConversations": len(snapshot["conversations"])}

    class _Items:
        def count(self) -> int:
            return 1

        def nth(self, index: int):
            return object()

    class _Page:
        url = "https://www.zhipin.com/web/geek/chat"

        def goto(self, *args, **kwargs) -> None:
            return None

        def wait_for_timeout(self, timeout: int) -> None:
            return None

    class _Context:
        pages = [_Page()]

        def new_page(self):
            return self.pages[0]

    class _Runtime:
        def profile_path(self, adapter_id: str) -> Path:
            return tmp_path

        @contextmanager
        def open_context(self, options):
            yield _Context()

    store = _Store()
    service = BossCandidateInboxPollingService(store, runtime=_Runtime())
    calls = 0

    def _conversation(
        self,
        page,
        element,
        index: int,
        *,
        include_messages: bool,
        observed_at: str,
    ):
        nonlocal calls
        calls += 1
        if include_messages:
            return None
        return {
            "conversationId": "boss_chat_1",
            "recruiterName": "HR",
            "companyName": "Example",
            "jobTitle": "AI 应用开发",
            "unreadCount": 1,
            "messages": [],
        }

    monkeypatch.setattr(service, "_conversation", _conversation.__get__(service))
    monkeypatch.setattr(service, "_first_locator", lambda page, selectors: _Items())
    monkeypatch.setattr(
        "desktop_reply_agent.boss_candidate_inbox.BossJobAdapter._ensure_available",
        lambda page: None,
    )
    monkeypatch.setattr(
        "desktop_reply_agent.boss_candidate_inbox.BossJobAdapter._body_text",
        lambda page: "BOSS 沟通",
    )

    result = service.sync(headless=True)

    assert calls == 2
    assert result["openedConversations"] == 0
    assert store.snapshot["conversations"][0]["conversationId"] == "boss_chat_1"


def test_sync_does_not_reopen_read_conversations_after_baseline(
    tmp_path: Path,
    monkeypatch,
) -> None:
    class _Store:
        def conversation_preview_fingerprints(self):
            return {
                "boss_read_0": "a" * 64,
                "boss_read_1": "b" * 64,
            }

        def load_cursor(self, key: str) -> int:
            return 1

        def save_cursor(self, key: str, value: int) -> None:
            return None

        def record_inbox_snapshot(self, snapshot, *, enqueue_replies: bool):
            return {"recordedConversations": len(snapshot["conversations"])}

    class _Items:
        def count(self) -> int:
            return 2

        def nth(self, index: int):
            return index

    class _Page:
        url = "https://www.zhipin.com/web/geek/chat"

        def goto(self, *args, **kwargs) -> None:
            return None

        def wait_for_timeout(self, timeout: int) -> None:
            return None

    class _Context:
        pages = [_Page()]

        def new_page(self):
            return self.pages[0]

    class _Runtime:
        def profile_path(self, adapter_id: str) -> Path:
            return tmp_path

        @contextmanager
        def open_context(self, options):
            yield _Context()

    service = BossCandidateInboxPollingService(_Store(), runtime=_Runtime())
    opened = 0

    def _conversation(
        self,
        page,
        element,
        index: int,
        *,
        include_messages: bool,
        observed_at: str,
    ):
        nonlocal opened
        if include_messages:
            opened += 1
        return {
            "conversationId": f"boss_read_{index}",
            "recruiterName": "HR",
            "companyName": f"公司{index}",
            "jobTitle": "AI 应用开发",
            "unreadCount": 0,
            "listPreviewFingerprint": (
                "a" * 64 if index == 0 else "b" * 64
            ),
            "messages": [],
        }

    monkeypatch.setattr(service, "_conversation", _conversation.__get__(service))
    monkeypatch.setattr(service, "_first_locator", lambda page, selectors: _Items())
    monkeypatch.setattr(
        "desktop_reply_agent.boss_candidate_inbox.BossJobAdapter._ensure_available",
        lambda page: None,
    )
    monkeypatch.setattr(
        "desktop_reply_agent.boss_candidate_inbox.BossJobAdapter._body_text",
        lambda page: "BOSS 沟通",
    )

    result = service.sync(headless=True)

    assert opened == 0
    assert result["openedConversations"] == 0


def test_sync_opens_changed_preview_even_when_user_already_read_message(
    tmp_path: Path,
    monkeypatch,
) -> None:
    class _Store:
        def __init__(self) -> None:
            self.snapshot = None

        def load_cursor(self, key: str) -> int:
            return 1

        def save_cursor(self, key: str, value: int) -> None:
            return None

        def conversation_preview_fingerprints(self):
            return {"boss_read_0": "a" * 64}

        def record_inbox_snapshot(self, snapshot, *, enqueue_replies: bool):
            self.snapshot = snapshot
            return {"recordedConversations": 1}

    class _Items:
        def count(self) -> int:
            return 1

        def nth(self, index: int):
            return index

    class _Page:
        url = "https://www.zhipin.com/web/geek/chat"

        def goto(self, *args, **kwargs) -> None:
            return None

        def wait_for_timeout(self, timeout: int) -> None:
            return None

    class _Context:
        pages = [_Page()]

        def new_page(self):
            return self.pages[0]

    class _Runtime:
        def profile_path(self, adapter_id: str) -> Path:
            return tmp_path

        @contextmanager
        def open_context(self, options):
            yield _Context()

    store = _Store()
    service = BossCandidateInboxPollingService(store, runtime=_Runtime())
    opened = 0

    def _conversation(
        self,
        page,
        element,
        index: int,
        *,
        include_messages: bool,
        observed_at: str,
    ):
        nonlocal opened
        if include_messages:
            opened += 1
        return {
            "conversationId": "boss_read_0",
            "recruiterName": "HR",
            "companyName": "边界科技",
            "jobTitle": "AI 应用开发",
            "unreadCount": 0,
            "listPreviewText": "方便发份简历吗",
            "listPreviewFingerprint": "b" * 64,
            "detailCaptured": include_messages,
            "messages": (
                [{"direction": "recruiter", "text": "方便发份简历吗"}]
                if include_messages
                else []
            ),
        }

    monkeypatch.setattr(service, "_conversation", _conversation.__get__(service))
    monkeypatch.setattr(service, "_first_locator", lambda page, selectors: _Items())
    monkeypatch.setattr(
        "desktop_reply_agent.boss_candidate_inbox.BossJobAdapter._ensure_available",
        lambda page: None,
    )
    monkeypatch.setattr(
        "desktop_reply_agent.boss_candidate_inbox.BossJobAdapter._body_text",
        lambda page: "BOSS 沟通",
    )

    result = service.sync(headless=True)

    assert opened == 1
    assert result["openedConversations"] == 1
    assert store.snapshot["conversations"][0]["detailCaptured"] is True
