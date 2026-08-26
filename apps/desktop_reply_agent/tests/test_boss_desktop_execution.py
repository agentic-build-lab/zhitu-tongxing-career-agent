from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from types import SimpleNamespace

import pytest

from candidate_platform_plugins import (
    BOSS_OWNER_VERIFIED_CONFIRMATION,
    BOSS_REOPEN_CONFIRMATION,
    GLOBAL_EXTERNAL_WRITE_ENABLE_CONFIRMATION,
    PlatformAccessControlStore,
    PlatformExecutionApprovalStore,
)

from desktop_reply_agent.boss_desktop_execution import (
    BossDesktopExecutionError,
    BossDesktopExecutionRequest,
    BossDesktopExecutionRunner,
    DesktopElement,
    DesktopSnapshot,
    PywinautoBossDesktopBackend,
    _canonical_hash,
    _company_visible,
)


def test_project_backend_rejects_automatic_chrome_reload() -> None:
    backend = object.__new__(PywinautoBossDesktopBackend)
    snapshot = DesktopSnapshot(
        window_title="BOSS",
        window_handle=1,
        left=0,
        top=0,
        right=1200,
        bottom=900,
        elements=(),
    )
    reload_control = DesktopElement(
        name="reload",
        control_type="Button",
        left=0,
        top=0,
        right=20,
        bottom=20,
        automation_id="view_1003",
    )

    with pytest.raises(BossDesktopExecutionError, match="reload is prohibited"):
        backend.click(snapshot, reload_control)


def test_project_backend_uploads_only_through_same_chrome_process_dialog(
    tmp_path,
    monkeypatch,
) -> None:
    resume = tmp_path / "简历（甲公司-AI工程师）.pdf"
    resume.write_bytes(b"%PDF-dialog-test\n")

    class Control:
        def __init__(self, *, name, control_type, automation_id=""):
            self.element_info = SimpleNamespace(
                name=name,
                control_type=control_type,
                automation_id=automation_id,
            )
            self.value = ""
            self.clicked = False

        def window_text(self):
            return self.element_info.name

        def is_enabled(self):
            return True

        def set_edit_text(self, value):
            self.value = value

        def click_input(self):
            self.clicked = True
            dialog.visible = False

    filename = Control(name="文件名:", control_type="Edit", automation_id="1148")
    open_button = Control(name="打开", control_type="Button")

    class Window:
        def __init__(self, *, title, process_id, handle=0, controls=()):
            self.title = title
            self.handle = handle
            self.element_info = SimpleNamespace(process_id=process_id)
            self.controls = controls
            self.visible = True

        def window_text(self):
            return self.title

        def is_visible(self):
            return self.visible

        def wrapper_object(self):
            return self

        def descendants(self):
            return list(self.controls)

    page_window = Window(title="BOSS直聘", process_id=4321, handle=100)
    dialog = Window(
        title="打开",
        process_id=4321,
        handle=200,
        controls=(filename, open_button),
    )

    class Desktop:
        def window(self, *, handle):
            assert handle == 100
            return page_window

        def windows(self):
            return [page_window, dialog]

    backend = object.__new__(PywinautoBossDesktopBackend)
    backend.sleep = lambda _seconds: None
    monkeypatch.setattr(backend, "_desktop", lambda: Desktop())
    clicked = []
    monkeypatch.setattr(
        backend,
        "click",
        lambda _snapshot, element: clicked.append(element.name),
    )
    before = []
    trigger = _element("发送附件", "Button", 1000, 700, 1100, 740)

    backend.upload_attachment(
        _snapshot(trigger),
        trigger,
        resume,
        before_click=lambda: before.append("checked"),
    )

    assert before == ["checked"]
    assert clicked == ["发送附件"]
    assert filename.value == str(resume.resolve())
    assert open_button.clicked is True


def test_company_visible_accepts_only_explicit_legal_or_parenthetical_brand_aliases() -> None:
    saved = "深圳市洲明科技股份有限公司（智显机器人）"

    assert _company_visible("洲明科技 招聘中", saved) is True
    assert _company_visible("智显机器人 AI Native 工程师", saved) is True
    assert _company_visible("另一家机器人公司", saved) is False


def test_backend_switches_only_to_unique_new_foreground_boss_window(monkeypatch) -> None:
    class Window:
        def __init__(self, handle, title):
            self.handle = handle
            self.title = title

        def window_text(self):
            return self.title

        def is_visible(self):
            return True

        def wrapper_object(self):
            return self

    class Desktop:
        def __init__(self, windows):
            self.values = windows

        def windows(self):
            return self.values

        def window(self, *, handle):
            return next(value for value in self.values if value.handle == handle)

    current = Window(101, "岗位招聘-BOSS直聘")
    destination = Window(202, "沟通-BOSS直聘")
    backend = object.__new__(PywinautoBossDesktopBackend)
    backend._baseline_handles = set()
    backend._window_handle = 101
    monkeypatch.setattr(backend, "_desktop", lambda: Desktop([current, destination]))
    monkeypatch.setattr(backend, "_foreground_window_handle", lambda: 202)

    selected = backend._window()

    assert selected.handle == 202
    assert backend._window_handle == 202


def test_backend_accepts_one_reused_baseline_handle_only_for_project_profile(
    monkeypatch,
) -> None:
    class Window:
        handle = 101
        element_info = SimpleNamespace(process_id=9001)

        def window_text(self):
            return "岗位招聘-BOSS直聘"

        def is_visible(self):
            return True

    class Desktop:
        def windows(self):
            return [Window()]

    backend = object.__new__(PywinautoBossDesktopBackend)
    backend._baseline_handles = {101}
    backend._window_handle = 0
    backend._project_profile_path = "c:/project/boss_jobs"
    monkeypatch.setattr(backend, "_desktop", lambda: Desktop())
    monkeypatch.setattr(backend, "_is_project_profile_window", lambda _window: True)

    selected = backend._window()

    assert selected.handle == 101
    assert backend._window_handle == 101
from desktop_reply_agent.boss_platform_access import BossPlatformAccessController
from desktop_reply_agent.candidate_automation_store import CandidateAutomationStore
from desktop_reply_agent.candidate_automation_orchestrator import (
    CandidateAutomationOrchestrator,
)


def _element(
    name: str,
    control_type: str,
    left: int,
    top: int,
    right: int,
    bottom: int,
    *,
    automation_id: str = "",
) -> DesktopElement:
    return DesktopElement(
        name=name,
        control_type=control_type,
        left=left,
        top=top,
        right=right,
        bottom=bottom,
        automation_id=automation_id,
    )


def _snapshot(*elements: DesktopElement) -> DesktopSnapshot:
    return DesktopSnapshot(
        window_title="AI工程师招聘 - BOSS直聘",
        window_handle=100,
        left=0,
        top=0,
        right=1200,
        bottom=900,
        elements=tuple(elements),
    )


def _hr_snapshot(
    *,
    outgoing: str = "",
    input_text: str = "",
    verification: bool = False,
    outgoing_left: int = 720,
) -> DesktopSnapshot:
    elements = [
        _element("王女士", "Text", 500, 80, 600, 110),
        _element("甲公司", "Text", 650, 80, 760, 110),
        _element("AI工程师", "Text", 780, 80, 900, 110),
        _element("岗位需要熟悉Java，想了解你的技术栈", "Text", 450, 500, 800, 540),
        _element(input_text, "Edit", 420, 700, 1120, 840),
    ]
    if outgoing:
        elements.append(_element(outgoing, "Text", outgoing_left, 610, 1110, 660))
    if verification:
        elements.append(_element("请完成滑块验证码", "Text", 500, 300, 800, 350))
    return _snapshot(*elements)


def _hr_snapshot_without_company(
    *,
    outgoing: str = "",
    input_text: str = "",
) -> DesktopSnapshot:
    snapshot = _hr_snapshot(outgoing=outgoing, input_text=input_text)
    return _snapshot(
        *(
            element
            for element in snapshot.elements
            if not (
                element.control_type == "Text"
                and element.left == 650
                and element.top == 80
            )
        )
    )


def _hr_snapshot_recruiter_only(
    *,
    outgoing: str = "",
    input_text: str = "",
) -> DesktopSnapshot:
    elements = [
        _element("王女士", "Text", 500, 80, 600, 110),
        _element(input_text, "Edit", 420, 700, 1120, 840),
    ]
    if outgoing:
        elements.append(_element(outgoing, "Text", 720, 610, 1110, 660))
    return _snapshot(*elements)


class _FakeBackend:
    def __init__(self, snapshots: list[DesktopSnapshot]) -> None:
        self.snapshots = list(snapshots)
        self.sent: list[str] = []
        self.clicked: list[str] = []
        self.uploaded: list[str] = []
        self.activated = 0

    def wait_for_snapshot(self, timeout_seconds: float = 30.0) -> DesktopSnapshot:
        return self.snapshots.pop(0)

    def snapshot(self) -> DesktopSnapshot:
        return self.snapshots.pop(0)

    def activate(self, snapshot: DesktopSnapshot) -> None:
        self.activated += 1

    def click(self, snapshot: DesktopSnapshot, element: DesktopElement) -> None:
        self.clicked.append(element.name)

    def send_text(
        self,
        snapshot: DesktopSnapshot,
        input_element: DesktopElement,
        text: str,
        *,
        before_click,
    ) -> None:
        before_click()
        self.sent.append(text)

    def upload_attachment(
        self,
        snapshot: DesktopSnapshot,
        upload_element: DesktopElement,
        attachment_path,
        *,
        before_click,
    ) -> None:
        before_click()
        self.uploaded.append(str(attachment_path))


def _stores(tmp_path):
    approvals_path = tmp_path / "candidate_execution_approvals.sqlite3"
    automation = CandidateAutomationStore(tmp_path / "candidate_automation.sqlite3")
    automation.set_runtime_state(enabled=True, paused=False)
    settings = automation.load_settings()
    settings["bossActiveBrowserAutomationEnabled"] = True
    automation.save_settings(settings)
    approval_store = PlatformExecutionApprovalStore(approvals_path)
    approval_store.set_global_external_writes_enabled(
        True,
        confirmation=GLOBAL_EXTERNAL_WRITE_ENABLE_CONFIRMATION,
    )
    boss_access = BossPlatformAccessController(
        automation,
        PlatformAccessControlStore(approvals_path),
    )
    boss_access.mark_owner_verified(
        confirmation=BOSS_OWNER_VERIFIED_CONFIRMATION,
        note="synthetic desktop executor test",
    )
    boss_access.reopen_system_gate(
        confirmation=BOSS_REOPEN_CONFIRMATION,
        note="synthetic desktop executor test",
    )
    campaign = approval_store.create_automation_campaign(
        plugin_name="boss_jobs_candidate",
        allowed_domain="zhipin.com",
        job_title_terms=["AI工程师"],
        expires_at=(datetime.now(timezone.utc) + timedelta(hours=1)).isoformat(),
        max_applications=2,
        max_hr_messages=2,
    )
    return approval_store, boss_access, campaign


def _hr_payload(campaign_id: str) -> dict[str, object]:
    reply = "您好，我主要使用Python和PyTorch，也可以补充Java。"
    desktop_binding = {
        "recruiterName": "王女士",
        "companyName": "甲公司",
        "jobTitle": "AI工程师",
        "conversationId": "conversation_a",
        "expectedInboundText": "岗位需要熟悉Java，想了解你的技术栈",
    }
    binding = {
        "opportunityId": "job_a",
        "targetUrl": "https://www.zhipin.com/web/geek/chat",
        "jobTitle": "AI工程师",
        "companyName": "甲公司",
        "expectedActionKind": "hr_message",
        "expectedOutcomeTextSha256": sha256(reply.encode("utf-8")).hexdigest(),
        "desktopBindingSha256": _canonical_hash(desktop_binding),
        "automationCampaignId": campaign_id,
        "accessEntryPoint": "candidate_application_executor:hr_message",
        "accessRequestFingerprint": "a" * 64,
    }
    return {
        "previewId": _canonical_hash(binding),
        "plugin": {"name": "boss_jobs_candidate"},
        "approvalBinding": binding,
        "expectedOutcomeText": reply,
        "desktopBinding": desktop_binding,
    }


def _initial_outreach_payload(campaign_id: str) -> dict[str, object]:
    payload = _hr_payload(campaign_id)
    desktop_binding = dict(payload["desktopBinding"])
    desktop_binding["conversationMode"] = "initial_outreach"
    desktop_binding["conversationId"] = "initial_outreach:job_a"
    desktop_binding["expectedInboundText"] = ""
    payload["desktopBinding"] = desktop_binding
    binding = dict(payload["approvalBinding"])
    binding["desktopBindingSha256"] = _canonical_hash(desktop_binding)
    payload["approvalBinding"] = binding
    payload["previewId"] = _canonical_hash(binding)
    return payload


def _application_payload(campaign_id: str) -> dict[str, object]:
    binding = {
        "opportunityId": "job_a",
        "targetUrl": "https://www.zhipin.com/job_detail/a.html",
        "jobTitle": "AI工程师",
        "companyName": "甲公司",
        "expectedActionKind": "application",
        "expectedOutcomeTextSha256": "",
        "automationCampaignId": campaign_id,
        "accessEntryPoint": "candidate_application_executor:application",
        "accessRequestFingerprint": "b" * 64,
    }
    return {
        "previewId": _canonical_hash(binding),
        "plugin": {"name": "boss_jobs_candidate"},
        "approvalBinding": binding,
        "expectedOutcomeText": "",
    }


def _attachment_snapshot(
    *,
    display_name: str,
    staged: bool = False,
    outgoing_text: str = "",
    delivered: bool = False,
) -> DesktopSnapshot:
    base = list(
        _hr_snapshot(outgoing=outgoing_text).elements
    )
    base.append(_element("发送附件", "Button", 1040, 650, 1120, 690))
    if staged:
        base.append(_element(display_name, "Text", 450, 700, 900, 730))
    if delivered:
        base.append(_element(display_name, "Text", 760, 555, 1120, 590))
    return _snapshot(*base)


def _hr_attachment_payload(tmp_path, campaign_id: str) -> dict[str, object]:
    payload = _hr_payload(campaign_id)
    resume = tmp_path / "简历（甲公司-AI工程师）.pdf"
    resume.write_bytes(b"%PDF-bound-resume\n")
    digest = sha256(resume.read_bytes()).hexdigest()
    attachment_binding = "c" * 64
    payload["attachment"] = {
        "available": True,
        "path": str(resume),
        "sha256": digest,
        "sizeBytes": resume.stat().st_size,
        "displayName": resume.name,
        "artifactId": "resume_delivery_artifact_test",
        "bindingFingerprint": attachment_binding,
    }
    binding = dict(payload["approvalBinding"])
    binding["resumeSha256"] = digest
    binding["attachmentBindingFingerprint"] = attachment_binding
    payload["approvalBinding"] = binding
    payload["previewId"] = _canonical_hash(binding)
    return payload


def test_hr_request_preserves_bound_paragraph_breaks() -> None:
    payload = _hr_payload("campaign_a")
    message = "第一段。\n\n第二段。"
    binding = dict(payload["approvalBinding"])
    binding["expectedOutcomeTextSha256"] = sha256(message.encode("utf-8")).hexdigest()
    payload["approvalBinding"] = binding
    payload["previewId"] = _canonical_hash(binding)
    payload["expectedOutcomeText"] = message

    request = BossDesktopExecutionRequest.from_payload(payload)

    assert request.expected_text == message


def test_conversation_candidate_collapses_same_rectangle_wrappers() -> None:
    request = BossDesktopExecutionRequest.from_payload(
        _initial_outreach_payload("campaign_a")
    )
    row_text = "王女士 甲公司 AI工程师 您好，希望进一步沟通"
    first = _element(row_text, "ListItem", 20, 220, 420, 300)
    duplicate = _element(row_text, "ListItem", 20, 220, 420, 300)

    candidate = BossDesktopExecutionRunner._conversation_candidate(
        _snapshot(first, duplicate),
        request,
    )

    assert candidate == first


def test_executor_waits_for_browser_body_without_reloading_before_write(tmp_path) -> None:
    approval_store, boss_access, campaign = _stores(tmp_path)
    request = BossDesktopExecutionRequest.from_payload(
        _initial_outreach_payload(str(campaign["campaignId"]))
    )
    shell = _snapshot(
        _element(
            "重新加载",
            "Button",
            120,
            20,
            180,
            70,
            automation_id="view_1003",
        )
    )
    loaded = _snapshot(
        _element("王女士 甲公司 AI工程师", "ListItem", 20, 220, 420, 300)
    )
    backend = _FakeBackend([loaded])
    runner = BossDesktopExecutionRunner(
        approval_store=approval_store,
        boss_access=boss_access,
        backend_factory=lambda: backend,
        sleep=lambda _seconds: None,
    )

    recovered = runner._recover_browser_shell_once(backend, request, shell)

    assert recovered == loaded
    assert backend.clicked == []


def test_executor_does_not_treat_chrome_title_echo_as_loaded_page(tmp_path) -> None:
    approval_store, boss_access, campaign = _stores(tmp_path)
    request = BossDesktopExecutionRequest.from_payload(
        _initial_outreach_payload(str(campaign["campaignId"]))
    )
    shell = _snapshot(
        _element(
            "AI工程师招聘_甲公司招聘-BOSS直聘",
            "Pane",
            0,
            0,
            1200,
            900,
        ),
        _element(
            "重新加载",
            "Button",
            120,
            20,
            180,
            70,
            automation_id="view_1003",
        ),
    )
    loaded = _snapshot(
        _element("王女士 甲公司 AI工程师", "ListItem", 20, 220, 420, 300)
    )
    backend = _FakeBackend([loaded])
    runner = BossDesktopExecutionRunner(
        approval_store=approval_store,
        boss_access=boss_access,
        backend_factory=lambda: backend,
        sleep=lambda _seconds: None,
    )

    recovered = runner._recover_browser_shell_once(backend, request, shell)

    assert recovered == loaded
    assert backend.clicked == []


def test_executor_waits_past_complete_previous_document_until_target_commits(
    tmp_path,
) -> None:
    approval_store, boss_access, campaign = _stores(tmp_path)
    request = BossDesktopExecutionRequest.from_payload(
        _initial_outreach_payload(str(campaign["campaignId"]))
    )
    previous_document = _snapshot(
        *(
            _element(f"旧页面-{index}", "Text", 20, 200 + index, 220, 220 + index)
            for index in range(95)
        )
    )
    loaded = _snapshot(
        _element("王女士 甲公司 AI工程师", "ListItem", 20, 220, 420, 300)
    )
    backend = _FakeBackend([loaded])
    runner = BossDesktopExecutionRunner(
        approval_store=approval_store,
        boss_access=boss_access,
        backend_factory=lambda: backend,
        sleep=lambda _seconds: None,
    )

    recovered = runner._recover_browser_shell_once(
        backend,
        request,
        previous_document,
    )

    assert recovered == loaded
    assert backend.clicked == []


@contextmanager
def _session(_url: str):
    yield object()


def test_hr_message_reuses_visible_desktop_sender_and_confirms_outgoing_bubble(
    tmp_path,
) -> None:
    approval_store, boss_access, campaign = _stores(tmp_path)
    reply = str(_hr_payload(str(campaign["campaignId"]))["expectedOutcomeText"])
    backend = _FakeBackend(
        [
            _hr_snapshot(),
            _hr_snapshot(),
            _hr_snapshot(input_text=reply),
            _hr_snapshot(outgoing=reply),
        ]
    )
    runner = BossDesktopExecutionRunner(
        approval_store=approval_store,
        boss_access=boss_access,
        backend_factory=lambda: backend,
        session_factory=_session,
        sleep=lambda _seconds: None,
    )

    return_code, result = runner.execute(_hr_payload(str(campaign["campaignId"])))

    assert return_code == 0
    assert backend.sent == [reply]
    assert result["submission"]["outcomeConfirmed"] is True
    snapshot = boss_access.access_store.snapshot()
    assert snapshot["lease"]["active"] is False
    assert snapshot["recentAccesses"][0]["externalWriteConfirmed"] is True


def test_hr_resume_attachment_uses_one_bound_file_and_confirms_text_and_filename(
    tmp_path,
) -> None:
    approval_store, boss_access, campaign = _stores(tmp_path)
    payload = _hr_attachment_payload(tmp_path, str(campaign["campaignId"]))
    reply = str(payload["expectedOutcomeText"])
    display_name = str(payload["attachment"]["displayName"])
    before = _attachment_snapshot(display_name=display_name)
    staged = _attachment_snapshot(display_name=display_name, staged=True)
    delivered = _attachment_snapshot(
        display_name=display_name,
        outgoing_text=reply,
        delivered=True,
    )
    backend = _FakeBackend(
        [
            before,
            before,
            before,
            staged,
            staged,
            delivered,
        ]
    )
    runner = BossDesktopExecutionRunner(
        approval_store=approval_store,
        boss_access=boss_access,
        backend_factory=lambda: backend,
        session_factory=_session,
        sleep=lambda _seconds: None,
    )

    return_code, result = runner.execute(payload)

    assert return_code == 0
    assert backend.uploaded == [str(payload["attachment"]["path"])]
    assert backend.sent == [reply]
    assert result["submission"]["outcomeConfirmed"] is True
    assert result["attachmentDelivery"] == {
        "available": True,
        "displayName": display_name,
        "sha256": payload["attachment"]["sha256"],
        "outcomeConfirmed": True,
    }


def test_hr_resume_attachment_missing_staged_filename_is_terminal_unknown(
    tmp_path,
) -> None:
    approval_store, boss_access, campaign = _stores(tmp_path)
    payload = _hr_attachment_payload(tmp_path, str(campaign["campaignId"]))
    display_name = str(payload["attachment"]["displayName"])
    before = _attachment_snapshot(display_name=display_name)
    backend = _FakeBackend([before, before, before, before])
    runner = BossDesktopExecutionRunner(
        approval_store=approval_store,
        boss_access=boss_access,
        backend_factory=lambda: backend,
        session_factory=_session,
        sleep=lambda _seconds: None,
    )

    return_code, result = runner.execute(payload)

    assert return_code == 4
    assert backend.uploaded == [str(payload["attachment"]["path"])]
    assert backend.sent == []
    assert result["submission"]["status"] == "unknown_outcome"
    snapshot = boss_access.access_store.snapshot()
    assert snapshot["safety"]["state"] == "manual_action_required"
    assert snapshot["recentAccesses"][0]["status"] == "unknown_outcome"


def test_hr_resume_attachment_tampering_stops_before_window_or_lease(tmp_path) -> None:
    approval_store, boss_access, campaign = _stores(tmp_path)
    payload = _hr_attachment_payload(tmp_path, str(campaign["campaignId"]))
    payload["attachment"]["sha256"] = "d" * 64
    backend = _FakeBackend([])
    runner = BossDesktopExecutionRunner(
        approval_store=approval_store,
        boss_access=boss_access,
        backend_factory=lambda: backend,
        session_factory=_session,
        sleep=lambda _seconds: None,
    )

    return_code, result = runner.execute(payload)

    assert return_code == 6
    assert result["externalWritePerformed"] is False
    assert boss_access.access_store.snapshot()["lease"]["active"] is False


def test_hr_message_confirms_long_outgoing_bubble_that_extends_left_of_chat_center(
    tmp_path,
) -> None:
    approval_store, boss_access, campaign = _stores(tmp_path)
    payload = _hr_payload(str(campaign["campaignId"]))
    reply = (
        "第一段说明岗位相关项目如何处理输入和业务约束。"
        "第二段说明前后端工程、测试和评测如何连接。"
        "第三段说明黑客松与论文证据。"
        "第四段给出公司专属验证项目和交付物。"
    )
    binding = dict(payload["approvalBinding"])
    binding["expectedOutcomeTextSha256"] = sha256(reply.encode("utf-8")).hexdigest()
    payload["approvalBinding"] = binding
    payload["previewId"] = _canonical_hash(binding)
    payload["expectedOutcomeText"] = reply
    backend = _FakeBackend(
        [
            _hr_snapshot(),
            _hr_snapshot(),
            _hr_snapshot(input_text=reply),
            _hr_snapshot(outgoing=reply, outgoing_left=430),
        ]
    )
    runner = BossDesktopExecutionRunner(
        approval_store=approval_store,
        boss_access=boss_access,
        backend_factory=lambda: backend,
        session_factory=_session,
        sleep=lambda _seconds: None,
    )

    return_code, result = runner.execute(payload)

    assert return_code == 0
    assert backend.sent == [reply]
    assert result["submission"]["outcomeConfirmed"] is True


def test_initial_outreach_binds_unique_recruiter_company_and_job_without_fake_inbound(
    tmp_path,
) -> None:
    approval_store, boss_access, campaign = _stores(tmp_path)
    payload = _initial_outreach_payload(str(campaign["campaignId"]))
    reply = str(payload["expectedOutcomeText"])
    backend = _FakeBackend(
        [
            _hr_snapshot(),
            _hr_snapshot(),
            _hr_snapshot(input_text=reply),
            _hr_snapshot(outgoing=reply),
        ]
    )
    runner = BossDesktopExecutionRunner(
        approval_store=approval_store,
        boss_access=boss_access,
        backend_factory=lambda: backend,
        session_factory=_session,
        sleep=lambda _seconds: None,
    )

    return_code, result = runner.execute(payload)

    assert return_code == 0
    assert backend.sent == [reply]
    assert result["submission"]["outcomeConfirmed"] is True


def test_initial_outreach_navigates_from_exact_job_with_continue_chat_only(
    tmp_path,
) -> None:
    approval_store, boss_access, campaign = _stores(tmp_path)
    payload = _initial_outreach_payload(str(campaign["campaignId"]))
    binding = dict(payload["approvalBinding"])
    binding["targetUrl"] = "https://www.zhipin.com/job_detail/a.html"
    payload["approvalBinding"] = binding
    payload["previewId"] = _canonical_hash(binding)
    reply = str(payload["expectedOutcomeText"])
    exact_job = _snapshot(
        _element("甲公司", "Text", 500, 100, 650, 130),
        _element("AI工程师", "Text", 500, 150, 700, 190),
        _element("王女士", "Text", 500, 200, 650, 230),
        _element("继续沟通", "Button", 850, 180, 1020, 230),
    )
    backend = _FakeBackend(
        [
            exact_job,
            _hr_snapshot_recruiter_only(),
            _hr_snapshot_recruiter_only(),
            _hr_snapshot_recruiter_only(input_text=reply),
            _hr_snapshot_recruiter_only(outgoing=reply),
        ]
    )
    runner = BossDesktopExecutionRunner(
        approval_store=approval_store,
        boss_access=boss_access,
        backend_factory=lambda: backend,
        session_factory=_session,
        sleep=lambda _seconds: None,
    )

    return_code, result = runner.execute(payload)

    assert return_code == 0
    assert backend.clicked == ["继续沟通"]
    assert backend.sent == [reply]
    assert result["submission"]["outcomeConfirmed"] is True


def test_initial_outreach_waits_for_continue_chat_after_confirmed_application(
    tmp_path,
) -> None:
    approval_store, boss_access, campaign = _stores(tmp_path)
    payload = _initial_outreach_payload(str(campaign["campaignId"]))
    binding = dict(payload["approvalBinding"])
    binding["targetUrl"] = "https://www.zhipin.com/job_detail/a.html"
    payload["approvalBinding"] = binding
    payload["previewId"] = _canonical_hash(binding)
    reply = str(payload["expectedOutcomeText"])
    exact_loading = _snapshot(
        _element("甲公司", "Text", 500, 100, 650, 130),
        _element("AI工程师", "Text", 500, 150, 700, 190),
        _element("王女士", "Text", 500, 200, 650, 230),
    )
    exact_ready = _snapshot(
        *exact_loading.elements,
        _element("继续沟通", "Button", 850, 180, 1020, 230),
    )
    backend = _FakeBackend(
        [
            exact_loading,
            exact_ready,
            _hr_snapshot_recruiter_only(),
            _hr_snapshot_recruiter_only(),
            _hr_snapshot_recruiter_only(input_text=reply),
            _hr_snapshot_recruiter_only(outgoing=reply),
        ]
    )
    runner = BossDesktopExecutionRunner(
        approval_store=approval_store,
        boss_access=boss_access,
        backend_factory=lambda: backend,
        session_factory=_session,
        sleep=lambda _seconds: None,
    )

    return_code, result = runner.execute(payload)

    assert return_code == 0
    assert backend.clicked == ["继续沟通"]
    assert backend.sent == [reply]
    assert result["submission"]["outcomeConfirmed"] is True


def test_initial_outreach_waits_for_recruiter_card_before_continue_chat(
    tmp_path,
) -> None:
    approval_store, boss_access, campaign = _stores(tmp_path)
    payload = _initial_outreach_payload(str(campaign["campaignId"]))
    binding = dict(payload["approvalBinding"])
    binding["targetUrl"] = "https://www.zhipin.com/job_detail/a.html"
    payload["approvalBinding"] = binding
    payload["previewId"] = _canonical_hash(binding)
    reply = str(payload["expectedOutcomeText"])
    exact_shell = _snapshot(
        _element("甲公司", "Text", 500, 100, 650, 130),
        _element("AI工程师", "Text", 500, 150, 700, 190),
    )
    exact_ready = _snapshot(
        *exact_shell.elements,
        _element("王女士", "Text", 500, 200, 650, 230),
        _element("继续沟通", "Button", 850, 180, 1020, 230),
    )
    backend = _FakeBackend(
        [
            exact_shell,
            exact_ready,
            _hr_snapshot_recruiter_only(),
            _hr_snapshot_recruiter_only(),
            _hr_snapshot_recruiter_only(input_text=reply),
            _hr_snapshot_recruiter_only(outgoing=reply),
        ]
    )
    runner = BossDesktopExecutionRunner(
        approval_store=approval_store,
        boss_access=boss_access,
        backend_factory=lambda: backend,
        session_factory=_session,
        sleep=lambda _seconds: None,
    )

    return_code, result = runner.execute(payload)

    assert return_code == 0
    assert backend.clicked == ["继续沟通"]
    assert backend.sent == [reply]
    assert result["submission"]["outcomeConfirmed"] is True


def test_initial_outreach_accepts_bound_chat_that_opens_during_settle(
    tmp_path,
) -> None:
    approval_store, boss_access, campaign = _stores(tmp_path)
    payload = _initial_outreach_payload(str(campaign["campaignId"]))
    binding = dict(payload["approvalBinding"])
    binding["targetUrl"] = "https://www.zhipin.com/job_detail/a.html"
    payload["approvalBinding"] = binding
    payload["previewId"] = _canonical_hash(binding)
    reply = str(payload["expectedOutcomeText"])
    exact_loading = _snapshot(
        _element("甲公司", "Text", 500, 100, 650, 130),
        _element("AI工程师", "Text", 500, 150, 700, 190),
        _element("王女士", "Text", 500, 200, 650, 230),
    )
    backend = _FakeBackend(
        [
            exact_loading,
            _hr_snapshot(),
            _hr_snapshot(),
            _hr_snapshot(input_text=reply),
            _hr_snapshot(outgoing=reply),
        ]
    )
    runner = BossDesktopExecutionRunner(
        approval_store=approval_store,
        boss_access=boss_access,
        backend_factory=lambda: backend,
        session_factory=_session,
        sleep=lambda _seconds: None,
    )

    return_code, result = runner.execute(payload)

    assert return_code == 0
    assert backend.clicked == []
    assert backend.sent == [reply]
    assert result["submission"]["outcomeConfirmed"] is True


def test_prewrite_none_exception_keeps_type_and_never_sends(tmp_path) -> None:
    approval_store, boss_access, campaign = _stores(tmp_path)
    payload = _initial_outreach_payload(str(campaign["campaignId"]))

    class BrokenBackend:
        def wait_for_snapshot(self, timeout_seconds: float = 30.0):
            raise KeyError(None)

    runner = BossDesktopExecutionRunner(
        approval_store=approval_store,
        boss_access=boss_access,
        backend_factory=BrokenBackend,
        session_factory=_session,
        sleep=lambda _seconds: None,
    )

    return_code, result = runner.execute(payload)

    assert return_code == 4
    assert result["submission"]["status"] == "not_started"
    assert result["errorType"] == "KeyError"
    assert "KeyError" in result["reason"]


def test_initial_outreach_never_uses_immediate_chat_as_navigation(tmp_path) -> None:
    approval_store, boss_access, campaign = _stores(tmp_path)
    payload = _initial_outreach_payload(str(campaign["campaignId"]))
    binding = dict(payload["approvalBinding"])
    binding["targetUrl"] = "https://www.zhipin.com/job_detail/a.html"
    payload["approvalBinding"] = binding
    payload["previewId"] = _canonical_hash(binding)
    backend = _FakeBackend(
        [
            _snapshot(
                _element("甲公司", "Text", 500, 100, 650, 130),
                _element("AI工程师", "Text", 500, 150, 700, 190),
                _element("立即沟通", "Button", 850, 180, 1020, 230),
            )
        ]
    )
    runner = BossDesktopExecutionRunner(
        approval_store=approval_store,
        boss_access=boss_access,
        backend_factory=lambda: backend,
        session_factory=_session,
        sleep=lambda _seconds: None,
    )

    return_code, result = runner.execute(payload)

    assert return_code == 4
    assert result["submission"]["status"] == "not_started"
    assert backend.clicked == []
    assert backend.sent == []


def test_chat_input_accepts_boss_contenteditable_group() -> None:
    expected = _element(
        "\ufffc",
        "Group",
        420,
        700,
        1120,
        840,
        automation_id="chat-input",
    )

    assert BossDesktopExecutionRunner._chat_input(_snapshot(expected)) == expected


def test_bound_chat_ignores_matching_conversation_in_left_list() -> None:
    payload = _hr_payload("campaign_a")
    request = BossDesktopExecutionRequest.from_payload(payload)
    snapshot = _snapshot(
        _element(
            "王女士 甲公司 AI工程师 岗位需要熟悉Java，想了解你的技术栈",
            "ListItem",
            10,
            200,
            300,
            330,
        ),
        _element("李女士", "Text", 500, 80, 600, 110),
        _element("乙公司", "Text", 650, 80, 760, 110),
        _element("产品经理", "Text", 780, 80, 900, 110),
    )

    assert BossDesktopExecutionRunner._bound_chat_visible(snapshot, request) is False


def test_application_clicks_one_bound_visible_control_and_requires_success_marker(
    tmp_path,
) -> None:
    approval_store, boss_access, campaign = _stores(tmp_path)
    before = _snapshot(
        _element("甲公司", "Text", 500, 100, 650, 130),
        _element("AI工程师", "Text", 500, 150, 700, 190),
        _element("立即沟通", "Button", 850, 180, 1020, 230),
    )
    after = _snapshot(
        _element("甲公司", "Text", 500, 100, 650, 130),
        _element("AI工程师", "Text", 500, 150, 700, 190),
        _element("继续沟通", "Button", 850, 180, 1020, 230),
    )
    backend = _FakeBackend([before, before, after])
    runner = BossDesktopExecutionRunner(
        approval_store=approval_store,
        boss_access=boss_access,
        backend_factory=lambda: backend,
        session_factory=_session,
        sleep=lambda _seconds: None,
    )

    return_code, result = runner.execute(
        _application_payload(str(campaign["campaignId"]))
    )

    assert return_code == 0
    assert backend.clicked == ["立即沟通"]
    assert result["submission"]["outcomeConfirmed"] is True
    updated_campaign = approval_store.list_automation_campaigns()[0]
    assert updated_campaign["reservedApplications"] == 1


def test_application_waits_for_late_spa_action_control_before_any_write(
    tmp_path,
) -> None:
    approval_store, boss_access, campaign = _stores(tmp_path)
    loading = _snapshot(
        _element("甲公司", "Text", 500, 100, 650, 130),
        _element("AI工程师", "Text", 500, 150, 700, 190),
    )
    before = _snapshot(
        *loading.elements,
        _element("立即沟通", "Hyperlink", 850, 180, 1020, 230),
    )
    after = _snapshot(
        *loading.elements,
        _element("继续沟通", "Hyperlink", 850, 180, 1020, 230),
    )
    backend = _FakeBackend([loading, before, before, after])
    runner = BossDesktopExecutionRunner(
        approval_store=approval_store,
        boss_access=boss_access,
        backend_factory=lambda: backend,
        session_factory=_session,
        sleep=lambda _seconds: None,
    )

    return_code, result = runner.execute(
        _application_payload(str(campaign["campaignId"]))
    )

    assert return_code == 0
    assert backend.clicked == ["立即沟通"]
    assert result["submission"]["outcomeConfirmed"] is True


def test_application_accepts_conservative_company_brand_alias(tmp_path) -> None:
    approval_store, boss_access, campaign = _stores(tmp_path)
    payload = _application_payload(str(campaign["campaignId"]))
    payload["approvalBinding"]["companyName"] = "北京极智嘉科技股份有限公司"
    payload["previewId"] = _canonical_hash(payload["approvalBinding"])
    before = _snapshot(
        _element("极智嘉", "Text", 500, 100, 650, 130),
        _element("AI工程师", "Text", 500, 150, 700, 190),
        _element("立即沟通", "Button", 850, 180, 1020, 230),
    )
    after = _snapshot(
        _element("极智嘉", "Text", 500, 100, 650, 130),
        _element("AI工程师", "Text", 500, 150, 700, 190),
        _element("继续沟通", "Button", 850, 180, 1020, 230),
    )
    backend = _FakeBackend([before, before, after])
    runner = BossDesktopExecutionRunner(
        approval_store=approval_store,
        boss_access=boss_access,
        backend_factory=lambda: backend,
        session_factory=_session,
        sleep=lambda _seconds: None,
    )

    return_code, result = runner.execute(payload)

    assert return_code == 0
    assert result["submission"]["outcomeConfirmed"] is True
    assert backend.clicked == ["立即沟通"]


def test_application_collapses_same_rectangle_mobile_accessibility_wrappers(
    tmp_path,
) -> None:
    approval_store, boss_access, campaign = _stores(tmp_path)
    before = _snapshot(
        _element("甲公司", "Text", 500, 100, 650, 130),
        _element("AI工程师", "Text", 500, 150, 700, 190),
        _element("立即沟通", "ListItem", 10, 800, 1190, 890),
        _element("立即沟通", "Hyperlink", 10, 800, 1190, 890),
    )
    after = _snapshot(
        _element("甲公司", "Text", 500, 100, 650, 130),
        _element("AI工程师", "Text", 500, 150, 700, 190),
        _element("继续沟通", "ListItem", 10, 800, 1190, 890),
        _element("继续沟通", "Hyperlink", 10, 800, 1190, 890),
    )
    backend = _FakeBackend([before, before, after])
    runner = BossDesktopExecutionRunner(
        approval_store=approval_store,
        boss_access=boss_access,
        backend_factory=lambda: backend,
        session_factory=_session,
        sleep=lambda _seconds: None,
    )

    return_code, result = runner.execute(
        _application_payload(str(campaign["campaignId"]))
    )

    assert return_code == 0
    assert result["submission"]["outcomeConfirmed"] is True
    assert backend.clicked == ["立即沟通"]


def test_application_collapses_nested_desktop_accessibility_wrappers(
    tmp_path,
) -> None:
    approval_store, boss_access, campaign = _stores(tmp_path)
    before = _snapshot(
        _element("甲公司", "Text", 500, 100, 650, 130),
        _element("AI工程师", "Text", 500, 150, 700, 190),
        _element("立即沟通", "Button", 850, 180, 1020, 230),
        _element("立即沟通", "Text", 875, 190, 995, 220),
    )
    after = _snapshot(
        _element("甲公司", "Text", 500, 100, 650, 130),
        _element("AI工程师", "Text", 500, 150, 700, 190),
        _element("继续沟通", "Button", 850, 180, 1020, 230),
    )
    backend = _FakeBackend([before, before, after])
    runner = BossDesktopExecutionRunner(
        approval_store=approval_store,
        boss_access=boss_access,
        backend_factory=lambda: backend,
        session_factory=_session,
        sleep=lambda _seconds: None,
    )

    return_code, result = runner.execute(
        _application_payload(str(campaign["campaignId"]))
    )

    assert return_code == 0
    assert result["submission"]["outcomeConfirmed"] is True
    assert backend.clicked == ["立即沟通"]


def test_hr_message_without_visible_confirmation_becomes_unknown_and_never_retries(
    tmp_path,
) -> None:
    approval_store, boss_access, campaign = _stores(tmp_path)
    backend = _FakeBackend(
        [_hr_snapshot(), _hr_snapshot(), _hr_snapshot(), _hr_snapshot()]
    )
    runner = BossDesktopExecutionRunner(
        approval_store=approval_store,
        boss_access=boss_access,
        backend_factory=lambda: backend,
        session_factory=_session,
        sleep=lambda _seconds: None,
    )

    return_code, result = runner.execute(_hr_payload(str(campaign["campaignId"])))

    assert return_code == 4
    assert len(backend.sent) == 1
    assert result["submission"]["outcomeConfirmed"] is False
    snapshot = boss_access.access_store.snapshot()
    assert snapshot["safety"]["state"] == "manual_action_required"
    assert snapshot["recentAccesses"][0]["status"] == "unknown_outcome"


def test_security_marker_stops_before_campaign_consumption_or_send(tmp_path) -> None:
    approval_store, boss_access, campaign = _stores(tmp_path)
    backend = _FakeBackend([_hr_snapshot(verification=True)])
    runner = BossDesktopExecutionRunner(
        approval_store=approval_store,
        boss_access=boss_access,
        backend_factory=lambda: backend,
        session_factory=_session,
        sleep=lambda _seconds: None,
    )

    return_code, result = runner.execute(_hr_payload(str(campaign["campaignId"])))

    assert return_code == 4
    assert backend.sent == []
    assert result["submission"]["status"] == "not_started"
    updated_campaign = approval_store.list_automation_campaigns()[0]
    assert updated_campaign["reservedHrMessages"] == 0
    snapshot = boss_access.access_store.snapshot()
    assert snapshot["safety"]["state"] == "manual_action_required"


def test_tampered_desktop_binding_is_rejected_before_window_or_lease(tmp_path) -> None:
    approval_store, boss_access, campaign = _stores(tmp_path)
    payload = _hr_payload(str(campaign["campaignId"]))
    payload["desktopBinding"]["recruiterName"] = "其他人"
    backend = _FakeBackend([])
    runner = BossDesktopExecutionRunner(
        approval_store=approval_store,
        boss_access=boss_access,
        backend_factory=lambda: backend,
        session_factory=_session,
        sleep=lambda _seconds: None,
    )

    return_code, result = runner.execute(payload)

    assert return_code == 6
    assert result["externalWritePerformed"] is False
    assert boss_access.access_store.snapshot()["lease"]["active"] is False


def test_application_attachment_is_rejected_before_window_or_lease(tmp_path) -> None:
    approval_store, boss_access, campaign = _stores(tmp_path)
    payload = _application_payload(str(campaign["campaignId"]))
    payload["attachment"] = {
        "available": True,
        "path": str(tmp_path / "unused.pdf"),
        "sha256": "a" * 64,
        "displayName": "简历（甲公司-AI工程师）.pdf",
    }
    backend = _FakeBackend([])
    runner = BossDesktopExecutionRunner(
        approval_store=approval_store,
        boss_access=boss_access,
        backend_factory=lambda: backend,
        session_factory=_session,
        sleep=lambda _seconds: None,
    )

    return_code, result = runner.execute(payload)

    assert return_code == 6
    assert "申请页不支持直接上传附件" in result["reason"]
    assert result["externalWritePerformed"] is False
    assert boss_access.access_store.snapshot()["lease"]["active"] is False


def test_orchestrator_routes_boss_requests_to_visible_desktop_backend(
    tmp_path,
    monkeypatch,
) -> None:
    request_path = tmp_path / "request.json"
    result_path = tmp_path / "result.json"
    request_path.write_text(
        json.dumps(
            {
                "plugin": {"name": "boss_jobs_candidate"},
                "approvalBinding": {},
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    observed: dict[str, object] = {}

    class _Runner:
        def __init__(self, **kwargs) -> None:
            observed.update(kwargs)

        def execute(self, payload):
            observed["payload"] = payload
            return 0, {"status": "completed", "executionBackend": "windows_visible_ui"}

    monkeypatch.setattr(
        "desktop_reply_agent.boss_desktop_execution.BossDesktopExecutionRunner",
        _Runner,
    )
    orchestrator = CandidateAutomationOrchestrator.__new__(
        CandidateAutomationOrchestrator
    )
    orchestrator.platform_service = SimpleNamespace(approval_store=object())
    orchestrator.boss_access_controller = object()

    return_code, payload = orchestrator._run_executor(request_path, result_path)

    assert return_code == 0
    assert payload["executionBackend"] == "windows_visible_ui"
    assert observed["payload"]["plugin"]["name"] == "boss_jobs_candidate"
    assert json.loads(result_path.read_text(encoding="utf-8")) == payload


def test_orchestrator_routes_boss_attachment_to_same_visible_desktop_backend(
    tmp_path,
    monkeypatch,
) -> None:
    request_path = tmp_path / "request.json"
    result_path = tmp_path / "result.json"
    request_path.write_text(
        json.dumps(
            {
                "plugin": {"name": "boss_jobs_candidate"},
                "attachment": {
                    "available": True,
                    "path": "bound-resume.pdf",
                },
                "approvalBinding": {"expectedActionKind": "hr_message"},
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    observed: dict[str, object] = {}

    class _Runner:
        def __init__(self, **kwargs) -> None:
            observed.update(kwargs)

        def execute(self, payload):
            observed["payload"] = payload
            return 0, {"status": "completed", "executionBackend": "windows_visible_ui"}

    monkeypatch.setattr(
        "desktop_reply_agent.boss_desktop_execution.BossDesktopExecutionRunner",
        _Runner,
    )
    orchestrator = CandidateAutomationOrchestrator.__new__(
        CandidateAutomationOrchestrator
    )
    orchestrator.platform_service = SimpleNamespace(approval_store=object())
    orchestrator.boss_access_controller = object()

    return_code, payload = orchestrator._run_executor(request_path, result_path)

    assert return_code == 0
    assert payload["executionBackend"] == "windows_visible_ui"
    assert observed["payload"]["attachment"]["available"] is True
