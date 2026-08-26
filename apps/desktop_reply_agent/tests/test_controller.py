from __future__ import annotations

from dataclasses import dataclass, field
from types import SimpleNamespace

import pytest
from PIL import Image

import desktop_reply_agent.controller as controller_module
from desktop_reply_agent.config import ConfigRepository
from desktop_reply_agent.career_models import JobOpportunity
from desktop_reply_agent.controller import ControllerEvent, DesktopReplyController
from desktop_reply_agent.engagement_profiles import (
    ContactProfile,
    EngagementProfiles,
    EngagementProfilesRepository,
    ProactiveTask,
)
from desktop_reply_agent.hybrid_memory_reader import (
    DisabledEmbeddingProvider,
    HybridMemoryReader,
)
from desktop_reply_agent.memory_models import (
    EpisodicMemory,
    MemoryFact,
    MemoryFactStatus,
    ReplyFeedbackAction,
)
from desktop_reply_agent.models import (
    ChatMessage,
    MessageDirection,
    ReplyBundle,
    ReplyCandidate,
    ReplyRisk,
)
from desktop_reply_agent.tracker import StableIncomingTracker
from desktop_reply_agent.reply_context import ReplyGenerationRequest


class FakeApiKeyStore:
    def get(self) -> str:
        raise AssertionError("the injected reply provider must be used")


@dataclass
class FakeCapture:
    calls: list[object] = field(default_factory=list)

    def capture(self, region):
        self.calls.append(region)
        return "offline-image"

    def capture_target(self, region, **_kwargs):
        return self.capture(region)


@dataclass
class FakeOcr:
    calls: list[object] = field(default_factory=list)
    closed: bool = False
    visible_text: str = "target-contact"

    def recognize(self, image):
        self.calls.append(image)
        return [SimpleNamespace(text=self.visible_text)]

    def close(self) -> None:
        self.closed = True


@dataclass
class FakeParser:
    transcript: list[ChatMessage]
    calls: list[object] = field(default_factory=list)

    def parse(self, tokens, group_member_names=()):
        self.calls.append((tokens, tuple(group_member_names)))
        return list(self.transcript)


@dataclass
class FakeReplyProvider:
    bundle: ReplyBundle
    calls: list[tuple[list[ChatMessage], int]] = field(default_factory=list)
    requests: list[object] = field(default_factory=list)

    def generate(
        self,
        context: list[ChatMessage],
        maximum_characters: int,
    ) -> ReplyBundle:
        self.requests.append(context)
        self.calls.append((list(context), maximum_characters))
        return self.bundle


@dataclass
class FailingReplyProvider:
    calls: int = 0

    def generate(self, *_args, **_kwargs) -> ReplyBundle:
        self.calls += 1
        raise RuntimeError("模拟模型暂时不可用")


@dataclass
class FakeSender:
    calls: list[dict[str, object]] = field(default_factory=list)

    def send(self, **kwargs) -> None:
        self.calls.append(dict(kwargs))
        callback = kwargs.get("on_delay")
        if callback is not None:
            callback(0.0)
        before_click = kwargs.get("before_click")
        if before_click is not None:
            before_click()


@dataclass
class FailingSender(FakeSender):
    def send(self, **kwargs) -> None:
        self.calls.append(dict(kwargs))
        before_click = kwargs.get("before_click")
        if before_click is not None:
            before_click()
        raise RuntimeError("目标窗口临时失去焦点")


def message(direction: MessageDirection, text: str, top: int) -> ChatMessage:
    if direction is MessageDirection.OTHER:
        left, right = 20, 240
    else:
        left, right = 560, 780
    return ChatMessage(
        direction=direction,
        text=text,
        left=left,
        top=top,
        right=right,
        bottom=top + 24,
        observed_at="2026-07-11T00:00:00+00:00",
    )


def reply_bundle(risk: ReplyRisk = ReplyRisk.LOW) -> ReplyBundle:
    reasons = () if risk is ReplyRisk.LOW else ("涉及薪资承诺",)
    return ReplyBundle(
        candidates=(
            ReplyCandidate("好的，我看一下"),
            ReplyCandidate("收到，稍后回复你"),
            ReplyCandidate("可以，没问题"),
        ),
        best_index=1,
        risk=risk,
        risk_reasons=reasons,
    )


@dataclass
class OfflineController:
    controller: DesktopReplyController
    events: list[ControllerEvent]
    capture: FakeCapture
    ocr: FakeOcr
    parser: FakeParser
    provider: FakeReplyProvider
    sender: FakeSender


def make_controller(
    tmp_path,
    transcript: list[ChatMessage],
    *,
    risk: ReplyRisk = ReplyRisk.LOW,
    auto_send: bool = False,
    daily_send_limit: int = 30,
    automatic_summary_enabled: bool = False,
    summary_min_new_episodes: int = 1,
) -> OfflineController:
    repository = ConfigRepository(tmp_path / "config.json")
    config = repository.load()
    profile = config.current_profile()
    profile.stability_scans = 2
    profile.auto_send_low_risk = auto_send
    profile.conversation_guard_text = "target-contact" if auto_send else ""
    profile.daily_send_limit = daily_send_limit
    profile.delay_min_seconds = 0
    profile.delay_max_seconds = 0
    config.memory.automatic_summary_enabled = automatic_summary_enabled
    config.memory.summary_min_new_episodes = summary_min_new_episodes
    repository.save(config)

    events: list[ControllerEvent] = []
    controller = DesktopReplyController(
        config_repository=repository,
        api_key_store=FakeApiKeyStore(),
        event_callback=events.append,
        store_path=tmp_path / "conversation.sqlite3",
        engagement_repository=EngagementProfilesRepository(
            tmp_path / "engagement_profiles.json"
        ),
    )
    capture = FakeCapture()
    ocr = FakeOcr()
    parser = FakeParser(transcript)
    provider = FakeReplyProvider(reply_bundle(risk))
    sender = FakeSender()

    # Install all runtime collaborators explicitly so this suite never captures
    # the desktop, starts OCR, reads a keyring, or calls an external model.
    controller._config = repository.load()
    controller.capture = capture
    controller._ocr = ocr
    controller._parser = parser
    controller._tracker = StableIncomingTracker(required_scans=2)
    controller._reply_provider = provider
    controller.summary_coordinator.min_new_episodes = summary_min_new_episodes
    controller.sender = sender
    return OfflineController(
        controller=controller,
        events=events,
        capture=capture,
        ocr=ocr,
        parser=parser,
        provider=provider,
        sender=sender,
    )


def stable_incoming_transcript() -> list[ChatMessage]:
    return [
        message(MessageDirection.SELF, "你好呀", 20),
        message(MessageDirection.OTHER, "明天下午方便聊聊吗？", 60),
    ]


def scan_until_stable(offline: OfflineController) -> None:
    offline.controller._scan_once(generate_candidates=True)
    offline.controller._scan_once(generate_candidates=True)


def test_stable_twice_generates_candidates_only_once(tmp_path) -> None:
    offline = make_controller(tmp_path, stable_incoming_transcript())

    offline.controller._scan_once(generate_candidates=True)
    assert offline.controller.pending_reply is None
    assert offline.provider.calls == []

    offline.controller._scan_once(generate_candidates=True)
    pending = offline.controller.pending_reply
    assert pending is not None
    assert len(pending.bundle.candidates) == 3
    assert pending.bundle.selected_text == "收到，稍后回复你"
    assert len(offline.provider.calls) == 1
    context, maximum_characters = offline.provider.calls[0]
    assert [item.text for item in context] == ["你好呀", "明天下午方便聊聊吗？"]
    assert maximum_characters == 160

    offline.controller._scan_once(generate_candidates=True)
    assert len(offline.provider.calls) == 1
    assert len(offline.capture.calls) == 3
    assert len(offline.ocr.calls) == 3
    assert any(event.kind == "pending" for event in offline.events)


def test_contact_router_blocks_unknown_wechat_contact(tmp_path) -> None:
    offline = make_controller(tmp_path, stable_incoming_transcript())
    assert offline.controller._config is not None
    offline.controller._config.current_profile().contact_routing_enabled = True
    offline.controller._engagement_profiles = EngagementProfiles()
    offline.ocr.visible_text = "陌生联系人"

    offline.controller._scan_once(generate_candidates=True)

    assert offline.controller.pending_reply is None
    assert offline.provider.calls == []
    assert any("不在当前场景允许列表" in event.message for event in offline.events)


def test_saved_engagement_changes_apply_without_runtime_restart(tmp_path) -> None:
    offline = make_controller(tmp_path, stable_incoming_transcript())
    offline.controller._contact_trackers["old"] = StableIncomingTracker(
        required_scans=2
    )
    profiles = EngagementProfiles(active_scenario_id="recruitment_job_seeker")
    profiles.contacts["career_job_a"] = ContactProfile(
        "career_job_a",
        "招聘经理",
        scenario_id="recruitment_job_seeker",
        career_opportunity_id="job_a",
    )

    offline.controller.update_engagement_profiles(profiles)

    assert offline.controller._engagement_profiles is profiles
    assert offline.controller._conversation_route is None
    assert offline.controller._contact_trackers == {}


def test_contact_router_selects_persona_and_isolates_identity(tmp_path) -> None:
    offline = make_controller(tmp_path, stable_incoming_transcript())
    assert offline.controller._config is not None
    offline.controller._config.current_profile().contact_routing_enabled = True
    profiles = EngagementProfiles()
    profiles.contacts["friend_a"] = ContactProfile(
        "friend_a",
        "target-contact",
        persona_id="warm",
        relationship_mode="朋友",
    )
    offline.controller._engagement_profiles = profiles

    scan_until_stable(offline)

    pending = offline.controller.pending_reply
    assert pending is not None
    assert pending.participant_id == "friend_a"
    assert pending.persona_id == "warm"
    assert pending.relationship_mode == "朋友"
    assert pending.conversation_id == "wechat_direct:friend_a"
    request = offline.provider.requests[0]
    assert request.persona_id == "warm"
    assert "积极友好" in request.persona_summary


def test_monitored_contacts_rotate_and_ignore_unmonitored_group(tmp_path) -> None:
    offline = make_controller(tmp_path, stable_incoming_transcript())
    assert offline.controller._config is not None
    offline.controller._config.current_profile().contact_navigation_enabled = True
    profiles = EngagementProfiles()
    profiles.contacts["friend_a"] = ContactProfile(
        "friend_a", "甲", monitor_enabled=True
    )
    profiles.contacts["friend_b"] = ContactProfile(
        "friend_b", "乙", monitor_enabled=True
    )
    profiles.contacts["family_group"] = ContactProfile(
        "family_group", "家庭群", chat_kind="group", monitor_enabled=False
    )
    offline.controller._engagement_profiles = profiles

    selected = [
        offline.controller._next_monitored_contact(),
        offline.controller._next_monitored_contact(),
        offline.controller._next_monitored_contact(),
    ]

    assert [contact.display_name for contact in selected if contact] == ["甲", "乙", "甲"]


def test_each_routed_contact_has_an_independent_stability_tracker(tmp_path) -> None:
    offline = make_controller(tmp_path, stable_incoming_transcript())
    assert offline.controller._config is not None
    offline.controller._config.current_profile().contact_routing_enabled = True
    profiles = EngagementProfiles()
    profiles.contacts["friend_a"] = ContactProfile("friend_a", "target-a")
    profiles.contacts["friend_b"] = ContactProfile("friend_b", "target-b")
    offline.controller._engagement_profiles = profiles

    offline.ocr.visible_text = "target-a"
    offline.controller._scan_once(generate_candidates=True)
    offline.ocr.visible_text = "target-b"
    offline.controller._scan_once(generate_candidates=True)
    offline.ocr.visible_text = "target-a"
    offline.controller._scan_once(generate_candidates=True)

    assert offline.controller.pending_reply is not None
    assert offline.controller.pending_reply.participant_id == "friend_a"
    assert len(offline.provider.calls) == 1


def test_proactive_task_generates_reviewable_draft_for_allowed_contact(tmp_path) -> None:
    offline = make_controller(tmp_path, stable_incoming_transcript())
    profiles = EngagementProfiles()
    profiles.contacts["leader"] = ContactProfile(
        "leader",
        "王总",
        persona_id="professional",
        relationship_mode="直属领导",
        proactive_allowed=True,
    )
    offline.controller._engagement_profiles = profiles
    task = ProactiveTask(
        "daily_report",
        "每日工作汇报",
        "wechat_direct",
        "leader",
        "根据今日工作记录生成三句话以内的进度汇报",
    )

    offline.controller._generate_proactive_draft_worker(task)

    pending = offline.controller.pending_reply
    assert pending is not None
    assert pending.incoming_fingerprint.startswith("proactive:daily_report:")
    assert pending.participant_id == "leader"
    assert pending.target_guard_text == "王总"
    request = offline.provider.requests[0]
    assert "主动消息任务" in request.conversation[-1].text
    assert request.persona_id == "professional"


def test_scheduled_task_is_recorded_only_after_safe_draft_exists(tmp_path) -> None:
    offline = make_controller(tmp_path, stable_incoming_transcript())
    profiles = EngagementProfiles()
    profiles.contacts["leader"] = ContactProfile(
        "leader",
        "王总",
        persona_id="professional",
        proactive_allowed=True,
    )
    task = ProactiveTask(
        "daily_report",
        "每日工作汇报",
        "wechat_direct",
        "leader",
        "生成简短进度汇报",
        schedule_type="daily",
        daily_time="18:00",
        enabled=True,
    )
    profiles.proactive_tasks[task.task_id] = task
    offline.controller.engagement_repository.save(profiles)
    offline.controller._engagement_profiles = profiles

    save_observations: list[bool] = []
    original_save = offline.controller.engagement_repository.save

    def observed_save(value: EngagementProfiles) -> None:
        save_observations.append(offline.controller.pending_reply is not None)
        original_save(value)

    offline.controller.engagement_repository.save = observed_save
    offline.controller._generate_proactive_draft_worker(task, "2026-07-13")

    stored = offline.controller.engagement_repository.load()
    assert save_observations == [True]
    assert stored.proactive_tasks[task.task_id].last_run_date == "2026-07-13"
    assert offline.controller.pending_reply is not None
    event_kinds = [event.kind for event in offline.events]
    assert event_kinds.index("pending") < event_kinds.index("proactive_task_recorded")


def test_failed_scheduled_generation_remains_due_and_can_retry(tmp_path) -> None:
    offline = make_controller(tmp_path, stable_incoming_transcript())
    profiles = EngagementProfiles()
    profiles.contacts["leader"] = ContactProfile(
        "leader",
        "王总",
        proactive_allowed=True,
    )
    task = ProactiveTask(
        "retry_report",
        "可重试汇报",
        "wechat_direct",
        "leader",
        "生成汇报草稿",
        schedule_type="daily",
        daily_time="18:00",
        enabled=True,
    )
    profiles.proactive_tasks[task.task_id] = task
    offline.controller.engagement_repository.save(profiles)
    offline.controller._engagement_profiles = profiles
    working_provider = offline.provider
    failing_provider = FailingReplyProvider()
    offline.controller._reply_provider = failing_provider

    offline.controller._generate_proactive_draft_worker(task, "2026-07-13")

    assert failing_provider.calls == 1
    assert offline.controller.pending_reply is None
    stored = offline.controller.engagement_repository.load()
    assert stored.proactive_tasks[task.task_id].last_run_date == ""

    offline.controller._reply_provider = working_provider
    offline.controller._generate_proactive_draft_worker(task, "2026-07-13")

    assert offline.controller.pending_reply is not None
    stored = offline.controller.engagement_repository.load()
    assert stored.proactive_tasks[task.task_id].last_run_date == "2026-07-13"


def test_duplicate_scheduled_run_never_automatically_sends(tmp_path) -> None:
    offline = make_controller(tmp_path, stable_incoming_transcript())
    profiles = EngagementProfiles()
    profiles.contacts["leader"] = ContactProfile(
        "leader",
        "王总",
        proactive_allowed=True,
    )
    task = ProactiveTask(
        "deduplicated_report",
        "去重汇报",
        "wechat_direct",
        "leader",
        "生成汇报草稿",
        schedule_type="daily",
        daily_time="18:00",
        enabled=True,
        automatic_send=True,
        last_run_date="2026-07-13",
    )
    profiles.proactive_tasks[task.task_id] = task
    offline.controller.engagement_repository.save(profiles)
    offline.controller._engagement_profiles = profiles

    offline.controller._generate_proactive_draft_worker(task, "2026-07-13")

    assert offline.controller.pending_reply is not None
    assert offline.sender.calls == []
    assert any("已经生成过草稿" in event.message for event in offline.events)


def test_ambiguous_scheduled_send_failure_is_recorded_and_not_retried(tmp_path) -> None:
    offline = make_controller(tmp_path, stable_incoming_transcript())
    profiles = EngagementProfiles()
    profiles.contacts["leader"] = ContactProfile(
        "leader",
        "target-contact",
        proactive_allowed=True,
    )
    task = ProactiveTask(
        "failure_safe_report",
        "失败不重发",
        "wechat_direct",
        "leader",
        "生成汇报草稿",
        schedule_type="daily",
        daily_time="18:00",
        enabled=True,
        automatic_send=True,
    )
    profiles.proactive_tasks[task.task_id] = task
    offline.controller.engagement_repository.save(profiles)
    offline.controller._engagement_profiles = profiles
    failing_sender = FailingSender()
    offline.sender = failing_sender
    offline.controller.sender = failing_sender

    offline.controller._generate_proactive_draft_worker(task, "2026-07-13")

    assert len(failing_sender.calls) == 1
    assert offline.controller.pending_reply is None
    stored = offline.controller.engagement_repository.load()
    assert stored.proactive_tasks[task.task_id].last_run_date == "2026-07-13"

    offline.controller._generate_proactive_draft_worker(task, "2026-07-13")

    assert len(failing_sender.calls) == 1
    assert offline.controller.pending_reply is not None


def test_proactive_generation_claim_blocks_concurrent_start(tmp_path) -> None:
    offline = make_controller(tmp_path, stable_incoming_transcript())
    task = ProactiveTask(
        "concurrent_report",
        "并发保护",
        "wechat_direct",
        "leader",
        "生成汇报草稿",
    )
    offline.controller._proactive_generation_in_progress = True

    with pytest.raises(RuntimeError, match="正在生成"):
        offline.controller.generate_proactive_draft(
            task,
            scheduled_run_date="2026-07-13",
        )


def test_recruitment_contact_reads_latest_job_context_and_blocks_real_send(tmp_path) -> None:
    offline = make_controller(tmp_path, stable_incoming_transcript())
    repository = offline.controller.career_repository
    repository.upsert_opportunity(
        JobOpportunity(
            "job_a",
            company_name="未来机器人",
            job_title="Agent工程师",
            jd_text="第一版JD：需要Python。",
        )
    )
    profiles = EngagementProfiles(active_scenario_id="recruitment_job_seeker")
    profiles.contacts["career_job_a"] = ContactProfile(
        "career_job_a",
        "招聘经理",
        scenario_id="recruitment_job_seeker",
        persona_id="professional",
        relationship_mode="招聘HR",
        career_opportunity_id="job_a",
        proactive_allowed=True,
    )
    offline.controller._engagement_profiles = profiles
    task = ProactiveTask(
        "contact_hr",
        "联系HR草稿",
        "recruitment_job_seeker",
        "career_job_a",
        "礼貌询问岗位是否仍在招聘",
        automatic_send=True,
    )

    offline.controller._generate_proactive_draft_worker(task)

    pending = offline.controller.pending_reply
    assert pending is not None
    request = offline.provider.requests[0]
    rules = "\n".join(request.scenario_rules)
    assert "opportunity_id=job_a" in rules
    assert "未来机器人" in rules
    assert "第一版JD" in rules
    assert len(offline.sender.calls) == 0
    assert any("真实外发仍关闭" in event.message for event in offline.events)

    with pytest.raises(RuntimeError, match="真实外发当前关闭"):
        offline.controller._send_current("您好，想了解一下岗位。", mode="manual")
    assert len(offline.sender.calls) == 0


def test_employer_recruitment_scenario_cannot_bypass_external_write_lock(
    tmp_path,
) -> None:
    offline = make_controller(tmp_path, stable_incoming_transcript())
    profiles = EngagementProfiles(active_scenario_id="recruitment_employer")
    profiles.contacts["candidate_a"] = ContactProfile(
        "candidate_a",
        "候选人甲",
        scenario_id="recruitment_employer",
        persona_id="professional",
        relationship_mode="企业招聘HR",
        proactive_allowed=True,
    )
    offline.controller._engagement_profiles = profiles
    task = ProactiveTask(
        "invite_candidate_a",
        "邀请候选人甲",
        "recruitment_employer",
        "candidate_a",
        "结合岗位要求生成初次沟通邀请",
        automatic_send=True,
    )

    offline.controller._generate_proactive_draft_worker(task)

    pending = offline.controller.pending_reply
    assert pending is not None
    assert pending.scenario_id == "recruitment_employer"
    assert offline.sender.calls == []
    assert any("真实外发仍关闭" in event.message for event in offline.events)
    with pytest.raises(RuntimeError, match="真实外发当前关闭"):
        offline.controller._send_current("您好，想邀请您了解岗位。", mode="manual")
    assert offline.sender.calls == []


def test_unchanged_capture_reuses_ocr_tokens(tmp_path) -> None:
    offline = make_controller(tmp_path, stable_incoming_transcript())
    image = Image.new("RGB", (120, 80), "white")

    first = offline.controller._recognize_with_cache(image, header=False)
    second = offline.controller._recognize_with_cache(image.copy(), header=False)

    assert first == second
    assert len(offline.ocr.calls) == 1


def test_processed_message_is_not_generated_again_after_tracker_restart(tmp_path) -> None:
    offline = make_controller(tmp_path, stable_incoming_transcript())
    scan_until_stable(offline)
    pending = offline.controller.pending_reply
    assert pending is not None

    offline.controller.skip_pending()
    assert offline.controller.pending_reply is None
    rejected = offline.controller.memory_store.list_feedback(
        offline.controller._identity_from_pending(pending)
    )
    assert rejected[0].action is ReplyFeedbackAction.REJECTED
    assert offline.controller.store.is_processed(
        offline.controller._identity_from_pending(pending).namespace_key,
        pending.incoming_fingerprint,
    )

    # A restarted process has a fresh in-memory tracker but shares SQLite state.
    offline.controller._tracker = StableIncomingTracker(required_scans=2)
    scan_until_stable(offline)

    assert len(offline.provider.calls) == 1
    assert offline.controller.pending_reply is None
    assert any(
        event.kind == "status" and "已经处理过" in event.message
        for event in offline.events
    )


def test_manual_send_records_audit_and_clears_pending(tmp_path) -> None:
    offline = make_controller(tmp_path, stable_incoming_transcript())
    scan_until_stable(offline)
    pending = offline.controller.pending_reply
    assert pending is not None

    offline.controller._send_current("  我明天下午三点方便  ", mode="manual")

    assert offline.controller.pending_reply is None
    assert len(offline.sender.calls) == 1
    assert offline.sender.calls[0]["text"] == "我明天下午三点方便"
    assert offline.controller.store.is_processed(
        offline.controller._identity_from_pending(pending).namespace_key,
        pending.incoming_fingerprint,
    )
    audit = offline.controller.store.recent_send_events(limit=1)[0]
    assert audit.mode == "manual"
    assert audit.success is True
    assert audit.reply_text == "我明天下午三点方便"
    history = offline.controller.store.recent_messages(
        offline.controller._identity_from_pending(pending).namespace_key,
        limit=2,
    )
    assert [(item.direction, item.text) for item in history] == [
        (MessageDirection.OTHER, "明天下午方便聊聊吗？"),
        (MessageDirection.SELF, "我明天下午三点方便"),
    ]
    assert any(event.kind == "sent" for event in offline.events)
    identity = offline.controller._identity_from_pending(pending)
    feedback = offline.controller.memory_store.list_feedback(identity)
    assert len(feedback) == 1
    assert feedback[0].action is ReplyFeedbackAction.EDITED
    assert feedback[0].proposed_reply == "收到，稍后回复你"
    assert feedback[0].final_reply == "我明天下午三点方便"
    style_examples = offline.controller.memory_store.list_style_examples(identity)
    assert len(style_examples) == 1
    assert style_examples[0].reply_text == "我明天下午三点方便"
    assert style_examples[0].origin.value == "user_edited_ai"
    episodes = offline.controller.memory_store.list_episodes(identity)
    assert len(episodes) == 1
    assert "明天下午方便聊聊吗" in episodes[0].content
    assert "我明天下午三点方便" in episodes[0].content


def test_selected_non_best_candidate_is_recorded_as_accepted_feedback(tmp_path) -> None:
    offline = make_controller(tmp_path, stable_incoming_transcript())
    scan_until_stable(offline)
    pending = offline.controller.pending_reply
    assert pending is not None

    offline.controller._send_current(
        "好的，我看一下",
        mode="manual",
        selected_candidate_index=0,
        expected_generation_id=pending.generation_id,
    )

    feedback = offline.controller.memory_store.list_feedback(
        offline.controller._identity_from_pending(pending)
    )[0]
    assert feedback.action is ReplyFeedbackAction.ACCEPTED
    assert feedback.selected_candidate_index == 0
    assert feedback.proposed_reply == "好的，我看一下"


def test_stale_generation_id_cannot_send_a_new_pending_reply(tmp_path) -> None:
    offline = make_controller(tmp_path, stable_incoming_transcript())
    scan_until_stable(offline)

    with pytest.raises(RuntimeError, match="候选已经更新"):
        offline.controller._send_current(
            "这条不应发送",
            mode="manual",
            expected_generation_id="stale-generation",
        )

    assert offline.sender.calls == []


def test_confirmed_memory_is_added_to_budgeted_generation_request(tmp_path) -> None:
    offline = make_controller(tmp_path, stable_incoming_transcript())
    assert isinstance(offline.controller.memory_reader, HybridMemoryReader)
    assert (
        offline.controller.memory_reader.structured_reader
        is offline.controller.memory_store
    )
    assert isinstance(
        offline.controller.memory_reader.embedding_provider,
        DisabledEmbeddingProvider,
    )
    profile = offline.controller._config.current_profile()
    identity = offline.controller._identity_from_profile(profile)
    offline.controller.memory_store.upsert_fact(
        identity,
        MemoryFact(
            fact_id="preferred-city",
            subject_id="persona-owner",
            fact_key="期望城市",
            fact_value="上海",
            status=MemoryFactStatus.USER_CONFIRMED,
        ),
    )

    scan_until_stable(offline)

    request = offline.provider.requests[0]
    assert isinstance(request, ReplyGenerationRequest)
    assert request.identity == identity
    assert request.facts == ("期望城市：上海",)
    assert offline.controller.memory_store.path == tmp_path / "conversation_memory.sqlite3"


def test_completed_exchange_is_retrieved_in_a_later_generation(tmp_path) -> None:
    offline = make_controller(tmp_path, stable_incoming_transcript())
    scan_until_stable(offline)
    first_pending = offline.controller.pending_reply
    assert first_pending is not None
    offline.controller._send_current(
        "我明天下午三点方便",
        mode="manual",
        expected_generation_id=first_pending.generation_id,
    )

    offline.parser.transcript = [
        message(MessageDirection.SELF, "我明天下午三点方便", 20),
        message(MessageDirection.OTHER, "那我们晚点再确认", 60),
    ]
    offline.controller._tracker = StableIncomingTracker(required_scans=2)
    scan_until_stable(offline)

    second_request = offline.provider.requests[-1]
    assert isinstance(second_request, ReplyGenerationRequest)
    assert any(
        "明天下午方便聊聊吗" in episode
        and "我明天下午三点方便" in episode
        for episode in second_request.episodic_memories
    )


def test_fts_relevance_order_reaches_generation_request(tmp_path) -> None:
    offline = make_controller(tmp_path, stable_incoming_transcript())
    if not offline.controller.memory_store.fts5_trigram_available:
        pytest.skip("SQLite runtime does not provide FTS5 trigram")
    profile = offline.controller._config.current_profile()
    identity = offline.controller._identity_from_profile(profile)
    for episode_id, content, importance in (
        ("important-once", "明天下午可以沟通", 1.0),
        (
            "relevant-repeated",
            "明天下午方便，明天下午方便，明天下午方便",
            0.1,
        ),
    ):
        offline.controller.memory_store.upsert_episode(
            identity,
            EpisodicMemory(
                episode_id=episode_id,
                title="历史时间安排",
                content=content,
                scenario_id=profile.scenario_id,
                importance=importance,
                created_at="2026-07-11T00:00:00+00:00",
                updated_at="2026-07-11T00:00:00+00:00",
            ),
        )

    scan_until_stable(offline)

    request = offline.provider.requests[0]
    assert isinstance(request, ReplyGenerationRequest)
    assert len(request.episodic_memories) == 2
    assert "明天下午方便，明天下午方便" in request.episodic_memories[0]
    assert "明天下午可以沟通" in request.episodic_memories[1]


def test_successful_send_updates_rolling_summary_when_enabled(
    tmp_path,
    monkeypatch,
) -> None:
    class ImmediateThread:
        def __init__(self, *, target, args, name, daemon) -> None:
            self._target = target
            self._args = args

        def start(self) -> None:
            self._target(*self._args)

    offline = make_controller(
        tmp_path,
        stable_incoming_transcript(),
        automatic_summary_enabled=True,
        summary_min_new_episodes=1,
    )
    scan_until_stable(offline)
    pending = offline.controller.pending_reply
    assert pending is not None
    monkeypatch.setattr(controller_module.threading, "Thread", ImmediateThread)

    offline.controller._send_current(
        "我明天下午三点方便",
        mode="manual",
        expected_generation_id=pending.generation_id,
    )

    identity = offline.controller._identity_from_pending(pending)
    summary = offline.controller.memory_store.latest_summary(
        identity,
        scenario_id=pending.scenario_id,
    )
    assert summary is not None
    assert "明天下午方便聊聊吗" in summary.summary_text
    assert "我明天下午三点方便" in summary.summary_text
    assert summary.through_message_id == pending.incoming_fingerprint


@pytest.mark.parametrize(
    ("risk", "expected_sends", "pending_remains"),
    [
        (ReplyRisk.LOW, 1, False),
        (ReplyRisk.REVIEW, 0, True),
    ],
)
def test_automatic_send_is_limited_to_low_risk_replies(
    tmp_path,
    risk: ReplyRisk,
    expected_sends: int,
    pending_remains: bool,
) -> None:
    offline = make_controller(
        tmp_path,
        stable_incoming_transcript(),
        risk=risk,
        auto_send=True,
    )

    scan_until_stable(offline)

    assert len(offline.sender.calls) == expected_sends
    assert (offline.controller.pending_reply is not None) is pending_remains
    if risk is ReplyRisk.LOW:
        assert offline.controller.store.recent_send_events(limit=1)[0].mode == "automatic"
    else:
        assert offline.controller.store.recent_send_events(limit=1) == []
        assert any("暂停自动发送" in event.message for event in offline.events)


def test_automatic_reply_is_not_reused_as_human_style_evidence(tmp_path) -> None:
    offline = make_controller(
        tmp_path,
        stable_incoming_transcript(),
        auto_send=True,
    )

    scan_until_stable(offline)

    assert offline.controller._config is not None
    identity = offline.controller._identity_from_profile(
        offline.controller._config.current_profile()
    )
    assert offline.controller.memory_store.list_style_examples(identity) == []


def test_failed_automatic_send_clears_pending_and_allows_monitor_to_continue(
    tmp_path,
) -> None:
    offline = make_controller(
        tmp_path,
        stable_incoming_transcript(),
        auto_send=True,
    )
    offline.sender = FailingSender()
    offline.controller.sender = offline.sender

    offline.controller._scan_once(generate_candidates=True)
    with pytest.raises(RuntimeError, match="临时失去焦点"):
        offline.controller._scan_once(generate_candidates=True)

    assert offline.controller.pending_reply is None
    audit = offline.controller.store.recent_send_events(limit=1)[0]
    assert audit.success is False
    assert "失去焦点" in audit.error_message
    assert any("继续轮询" in event.message for event in offline.events)


def test_daily_limit_blocks_send_but_skip_marks_message_processed(tmp_path) -> None:
    offline = make_controller(
        tmp_path,
        stable_incoming_transcript(),
        daily_send_limit=1,
    )
    offline.controller.store.record_send_event(
        "another_conversation",
        "already-sent",
        "今天已经发过一条",
        mode="manual",
        success=True,
    )
    scan_until_stable(offline)
    pending = offline.controller.pending_reply
    assert pending is not None

    with pytest.raises(RuntimeError, match="每日发送上限"):
        offline.controller._send_current("这条不应发出", mode="manual")

    assert offline.sender.calls == []
    assert offline.controller.pending_reply is pending
    offline.controller.skip_pending()
    assert offline.controller.pending_reply is None
    assert offline.controller.store.is_processed(
        offline.controller._identity_from_pending(pending).namespace_key,
        pending.incoming_fingerprint,
    )
    assert any(event.kind == "skipped" for event in offline.events)


def test_conversation_guard_mismatch_blocks_generation_and_send(tmp_path) -> None:
    offline = make_controller(
        tmp_path,
        stable_incoming_transcript(),
        auto_send=True,
    )
    offline.ocr.visible_text = "different-contact"

    scan_until_stable(offline)

    assert offline.provider.calls == []
    assert offline.sender.calls == []
    assert offline.controller.pending_reply is None
    assert any("会话守卫" in event.message for event in offline.events)
