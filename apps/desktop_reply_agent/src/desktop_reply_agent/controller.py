from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import hashlib
from pathlib import Path
import threading
import time
from typing import Callable
from uuid import uuid4

from .automation_hotkey import AutomationPauseState, GlobalPauseHotkey
from .config import (
    ApiKeyStore,
    AppConfig,
    ChatProfile,
    ConfigRepository,
    app_data_directory,
)
from .conversation_summary import RollingSummaryCoordinator
from .conversation_list_monitor import ConversationListEntry, ConversationListMonitor
from .career_conversation_context import (
    CareerConversationContext,
    CareerConversationContextBuilder,
)
from .career_store import CareerRepository
from .desktop import ClipboardDesktopSender, DesktopCapture, window_title_matches
from .desktop_navigation import DesktopConversationNavigator
from .engagement_profiles import (
    ContactProfile,
    ConversationRoute,
    ConversationRouter,
    EngagementProfiles,
    EngagementProfilesRepository,
    ProactiveTask,
)
from .external_action_policy import is_recruitment_external_action
from .initiative_planner import InitiativePlanner
from .hybrid_memory_reader import HybridMemoryReader
from .message_parser import MessageParser
from .memory_models import (
    ConversationIdentity,
    EpisodicMemory,
    ReplyFeedback,
    ReplyFeedbackAction,
    StyleExample,
    StyleExampleOrigin,
)
from .memory_store import MemoryStore
from .models import (
    ChatMessage,
    MessageDirection,
    PendingReply,
    ReplyRisk,
    normalize_message_text,
    utc_now_iso,
)
from .ocr import OcrConfigurationError, OcrEngine, create_ocr_engine
from .reply_context_assembler import ReplyContextAssembler
from .reply_provider_factory import create_reply_provider
from .store import ConversationStore
from .tracker import StableIncomingTracker
from .user_activity import UserActivityGuard
from .window_layout import ResolvedDesktopLayout, WindowLayoutResolver
from .zhipu_provider import ReplyProvider


@dataclass(frozen=True, slots=True)
class ControllerEvent:
    kind: str
    message: str = ""
    data: object | None = None


class DesktopReplyController:
    def __init__(
        self,
        config_repository: ConfigRepository,
        api_key_store: ApiKeyStore,
        event_callback: Callable[[ControllerEvent], None],
        store_path: Path | None = None,
        engagement_repository: EngagementProfilesRepository | None = None,
        career_repository: CareerRepository | None = None,
        layout_resolver: WindowLayoutResolver | None = None,
    ) -> None:
        self.config_repository = config_repository
        self.api_key_store = api_key_store
        self.event_callback = event_callback
        self.engagement_repository = engagement_repository or EngagementProfilesRepository()
        self.layout_resolver = layout_resolver or WindowLayoutResolver()
        conversation_path = (
            store_path or app_data_directory() / "conversation_history.sqlite3"
        )
        default_career_path = (
            conversation_path.with_name("career_center.sqlite3")
            if store_path is not None
            else None
        )
        self.career_repository = career_repository or CareerRepository(
            default_career_path
        )
        self.career_context_builder = CareerConversationContextBuilder(
            self.career_repository
        )
        memory_path = conversation_path.with_name(
            f"{conversation_path.stem}_memory{conversation_path.suffix}"
        )
        self.store = ConversationStore(conversation_path)
        self.memory_store = MemoryStore(memory_path)
        self.memory_reader = HybridMemoryReader(self.memory_store)
        self.context_assembler = ReplyContextAssembler(self.memory_reader)
        self.summary_coordinator = RollingSummaryCoordinator(self.memory_store)
        self.capture = DesktopCapture()
        self.sender = ClipboardDesktopSender()
        self._config: AppConfig | None = None
        self._ocr: OcrEngine | None = None
        self._parser: MessageParser | None = None
        self._tracker: StableIncomingTracker | None = None
        self._contact_trackers: dict[str, StableIncomingTracker] = {}
        self._monitor_contact_index = 0
        self._conversation_list_monitor = ConversationListMonitor()
        self._user_activity_guard: UserActivityGuard | None = None
        self._automation_pause = AutomationPauseState()
        self._pause_hotkey = GlobalPauseHotkey(
            self._automation_pause,
            self._hotkey_toggled,
            lambda message: self._emit("warning", message),
        )
        self._reply_provider: ReplyProvider | None = None
        self._engagement_profiles: EngagementProfiles | None = None
        self._conversation_route: ConversationRoute | None = None
        self._last_chat_digest = ""
        self._last_chat_tokens: list[object] = []
        self._last_header_digest = ""
        self._last_header_tokens: list[object] = []
        self._last_list_digest = ""
        self._last_list_tokens: list[object] = []
        self._pending: PendingReply | None = None
        self._thread: threading.Thread | None = None
        self._stop_event = threading.Event()
        self._operation_lock = threading.Lock()
        self._state_lock = threading.Lock()
        self._summary_lock = threading.Lock()
        self._proactive_generation_in_progress = False

    @property
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    @property
    def automation_paused(self) -> bool:
        return self._automation_pause.paused

    @property
    def pending_reply(self) -> PendingReply | None:
        with self._state_lock:
            return self._pending

    @property
    def proactive_generation_in_progress(self) -> bool:
        with self._state_lock:
            return self._proactive_generation_in_progress

    def _emit(self, kind: str, message: str = "", data: object | None = None) -> None:
        try:
            self.event_callback(ControllerEvent(kind=kind, message=message, data=data))
        except Exception:
            # UI callbacks must never kill the OCR loop.
            return

    def start(self) -> None:
        if self.is_running:
            return
        self._automation_pause.resume()
        self._pause_hotkey.start()
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._run,
            name="desktop_reply_agent_loop",
            daemon=True,
        )
        self._thread.start()

    def stop(self, wait_seconds: float = 0.0) -> None:
        self._stop_event.set()
        self._pause_hotkey.stop()
        thread = self._thread
        if wait_seconds > 0 and thread is not None and thread is not threading.current_thread():
            thread.join(timeout=wait_seconds)

    def close(self) -> None:
        self.stop(wait_seconds=3.0)
        ocr, self._ocr = self._ocr, None
        if ocr is not None:
            ocr.close()

    def toggle_automation_pause(self) -> bool:
        paused = self._automation_pause.toggle()
        self._hotkey_toggled(paused)
        return paused

    def update_engagement_profiles(self, profiles: EngagementProfiles) -> None:
        """Apply saved routing/binding changes without restarting the listener."""

        profiles.validate()
        with self._state_lock:
            self._engagement_profiles = profiles
            self._conversation_route = None
            self._contact_trackers = {}

    def _hotkey_toggled(self, paused: bool) -> None:
        if paused:
            self._emit("status", "自动操控已暂停；按 Ctrl+Alt+F12 恢复")
            return
        if self._user_activity_guard is not None:
            self._user_activity_guard.reset_wait()
        self._emit("status", "自动操控已恢复；按 Ctrl+Alt+F12 可暂停")

    def _prepare_runtime(self) -> None:
        config = self.config_repository.load()
        profile = config.current_profile()
        profile.validate()
        self._config = config
        self._engagement_profiles = self.engagement_repository.load()
        self._conversation_route = None
        self._last_chat_digest = ""
        self._last_chat_tokens = []
        self._last_header_digest = ""
        self._last_header_tokens = []
        self._last_list_digest = ""
        self._last_list_tokens = []
        self._ocr = create_ocr_engine(config.ocr)
        self._parser = MessageParser(
            chat_width=profile.chat_region.width,
            alignment_dead_zone_ratio=profile.alignment_dead_zone_ratio,
            minimum_confidence=config.ocr.minimum_confidence,
            other_message_side=profile.other_message_side,
        )
        self._tracker = StableIncomingTracker(required_scans=profile.stability_scans)
        self._contact_trackers = {}
        self._monitor_contact_index = 0
        self._user_activity_guard = UserActivityGuard(
            idle_seconds=profile.user_mouse_idle_seconds
        )
        self.context_assembler.default_token_budget = config.memory.context_token_budget
        self.context_assembler.max_recent_messages = max(
            2, config.model.context_turns * 2
        )
        self.context_assembler.fact_limit = config.memory.fact_limit
        self.context_assembler.episode_limit = config.memory.episode_limit
        self.context_assembler.style_example_limit = (
            config.memory.style_example_limit
        )
        self.summary_coordinator.character_budget = (
            config.memory.summary_max_characters
        )
        self.summary_coordinator.min_new_episodes = (
            config.memory.summary_min_new_episodes
        )
        self.summary_coordinator.episode_scan_limit = (
            config.memory.summary_source_episode_limit
        )
        self._reply_provider = None

    def _run(self) -> None:
        self._emit("status", "正在初始化 OCR…")
        try:
            self._prepare_runtime()
            assert self._config is not None
            profile = self._config.current_profile()
            self._emit("status", f"正在监听：{profile.name}")
            while not self._stop_event.is_set():
                started = time.monotonic()
                initiative_contact: ContactProfile | None = None
                try:
                    with self._operation_lock:
                        if profile.contact_navigation_mode == "unread_list":
                            initiative_contact = self._scan_conversation_list_once(
                                profile
                            )
                        else:
                            monitored_contact = self._next_monitored_contact()
                            if (
                                monitored_contact is not None
                                and self.pending_reply is None
                            ):
                                self._open_monitored_contact(profile, monitored_contact)
                            self._scan_once(generate_candidates=True)
                            if (
                                monitored_contact is not None
                                and self.pending_reply is None
                            ):
                                initiative_contact = monitored_contact
                except OcrConfigurationError as exc:
                    self._emit("error", str(exc))
                    self._stop_event.set()
                except Exception as exc:
                    self._emit("error", f"本轮检测失败：{exc}")
                if initiative_contact is not None and not self._stop_event.is_set():
                    self._maybe_start_initiative(initiative_contact)
                elapsed = time.monotonic() - started
                remaining = max(0.1, profile.scan_interval_seconds - elapsed)
                self._stop_event.wait(remaining)
        except Exception as exc:
            self._emit("error", f"启动失败：{exc}")
        finally:
            ocr, self._ocr = self._ocr, None
            if ocr is not None:
                ocr.close()
            self._emit("status", "已停止")

    def _scan_conversation_list_once(
        self,
        profile: ChatProfile,
    ) -> ContactProfile | None:
        if self._engagement_profiles is None or self._ocr is None:
            return None
        if self._automation_pause.paused:
            self._emit("status", "自动操控已暂停；按 Ctrl+Alt+F12 恢复")
            return None
        if not self._user_is_idle():
            self._emit("status", "检测到鼠标移动，短暂让行；持续移动会继续等待")
            return None
        if not self._target_window_is_foreground(profile):
            self._emit("status", "正在自动查找并激活微信窗口…")
            self.layout_resolver.activate_target_window(
                profile.window_title_keywords
            )
            time.sleep(0.35)
            if not self._target_window_is_foreground(profile):
                raise RuntimeError("激活微信后前台窗口校验仍未通过")

        # The currently open direct chat may receive a message without a sidebar dot.
        self._scan_once(generate_candidates=True)
        if self.pending_reply is not None:
            return None

        layout = self.layout_resolver.resolve(profile)
        list_image = self.capture.capture_target(
            layout.conversation_list_region,
            window_region=layout.window_region,
            window_title_keywords=profile.window_title_keywords,
        )
        list_tokens = self._recognize_list_with_cache(list_image)
        contacts = self._monitored_contacts()
        entries = self._conversation_list_monitor.locate(
            list_image,
            list_tokens,
            contacts,
        )
        unread_entries = [entry for entry in entries if entry.unread]
        if unread_entries:
            entry = unread_entries[
                self._monitor_contact_index % len(unread_entries)
            ]
            self._monitor_contact_index += 1
            contact = next(
                item for item in contacts if item.contact_id == entry.contact_id
            )
            self._open_conversation_list_entry(profile, layout, entry)
            self._scan_once(generate_candidates=True)
            return None

        for contact in contacts:
            entry = next(
                (item for item in entries if item.contact_id == contact.contact_id),
                None,
            )
            if entry is None or not self._initiative_allowed_for_contact(
                profile, contact
            ):
                continue
            self._open_conversation_list_entry(profile, layout, entry)
            self._scan_once(generate_candidates=True)
            return contact if self.pending_reply is None else None
        return None

    def _monitored_contacts(self) -> list[ContactProfile]:
        if self._engagement_profiles is None:
            return []
        scenario_id = self._engagement_profiles.active_scenario_id
        return [
            contact
            for contact in self._engagement_profiles.contacts.values()
            if contact.scenario_id == scenario_id
            and contact.enabled
            and contact.monitor_enabled
            and contact.chat_kind == "direct"
        ]

    def _initiative_allowed_for_contact(
        self,
        profile: ChatProfile,
        contact: ContactProfile,
    ) -> bool:
        if self._engagement_profiles is None:
            return False
        scenario = self._engagement_profiles.active_scenario()
        identity = ConversationIdentity(
            channel_type=scenario.channel_type,
            channel_account_id=profile.channel_account_id,
            conversation_id=f"{scenario.scenario_id}:{contact.contact_id}",
            participant_id=contact.contact_id,
        )
        return InitiativePlanner.evaluate(
            contact,
            self.store.recent_messages(identity.namespace_key, limit=50),
            self.store.recent_send_events(limit=500),
            datetime.now().astimezone(),
            identity.namespace_key,
        ).allowed

    def _open_conversation_list_entry(
        self,
        profile: ChatProfile,
        layout: ResolvedDesktopLayout,
        entry: ConversationListEntry,
    ) -> None:
        self._require_user_idle()
        if not self._target_window_is_foreground(profile):
            raise RuntimeError("微信已失去前台焦点，已取消联系人点击")
        import pyautogui

        pyautogui.FAILSAFE = True
        pyautogui.click(
            layout.conversation_list_click_x,
            layout.conversation_list_region.y + entry.center_y,
        )
        if self._user_activity_guard is not None:
            self._user_activity_guard.record_automation_pointer_position()
        time.sleep(0.6)
        self._last_chat_digest = ""
        self._last_chat_tokens = []
        self._last_header_digest = ""
        self._last_header_tokens = []

    def _target_window_is_foreground(self, profile: ChatProfile) -> bool:
        return window_title_matches(
            self.sender.active_window_title(),
            profile.window_title_keywords,
        )

    def _user_is_idle(self) -> bool:
        return (
            self._user_activity_guard is None
            or self._user_activity_guard.is_idle()
        )

    def _require_user_idle(self) -> None:
        if self._automation_pause.paused:
            raise RuntimeError("自动操控已由 Ctrl+Alt+F12 暂停")
        if not self._user_is_idle():
            raise RuntimeError("检测到用户正在操作鼠标，已取消本次自动操作")

    def _next_monitored_contact(self) -> ContactProfile | None:
        if self._engagement_profiles is None or self._config is None:
            return None
        profile = self._config.current_profile()
        if not profile.contact_navigation_enabled:
            return None
        scenario_id = self._engagement_profiles.active_scenario_id
        contacts = [
            contact
            for contact in self._engagement_profiles.contacts.values()
            if contact.scenario_id == scenario_id
            and contact.enabled
            and contact.monitor_enabled
        ]
        if not contacts:
            return None
        contact = contacts[self._monitor_contact_index % len(contacts)]
        self._monitor_contact_index = (self._monitor_contact_index + 1) % len(contacts)
        return contact

    def _open_monitored_contact(
        self,
        profile: ChatProfile,
        contact: ContactProfile,
    ) -> None:
        assert self._ocr is not None
        layout = self.layout_resolver.resolve(profile)
        self._emit("status", f"正在轮询联系人“{contact.display_name}”…")
        DesktopConversationNavigator(self.capture, self._ocr).open_contact(
            profile,
            contact.display_name,
            layout=layout,
            chat_kind=contact.chat_kind,
        )
        self._last_chat_digest = ""
        self._last_chat_tokens = []
        self._last_header_digest = ""
        self._last_header_tokens = []

    def _maybe_start_initiative(self, contact: ContactProfile) -> None:
        if self._config is None or self._engagement_profiles is None:
            return
        if self.pending_reply is not None:
            return
        if self._automation_pause.paused:
            return
        profile = self._config.current_profile()
        route = self._conversation_route
        if route is None or route.contact_id != contact.contact_id:
            return
        identity = self._identity_from_profile(profile)
        recent_messages = self.store.recent_messages(identity.namespace_key, limit=50)
        decision = InitiativePlanner.evaluate(
            contact,
            recent_messages,
            self.store.recent_send_events(limit=500),
            datetime.now().astimezone(),
            identity.namespace_key,
        )
        if not decision.allowed:
            return
        prompt_parts = [
            "自主选择一个轻松、自然、符合双方关系的新话题作为开场。",
            "优先从最近聊天和已确认信息自然延伸；没有可靠信息时，聊普通生活话题。",
            "幽默但不冒犯，不提 AI、机器人或自动回复，不编造共同经历；只发一到两句话。",
            contact.initiative_prompt.strip(),
        ]
        task = ProactiveTask(
            task_id=f"initiative_{contact.contact_id}",
            display_name=f"与{contact.display_name}主动聊天",
            scenario_id=contact.scenario_id,
            contact_id=contact.contact_id,
            prompt="\n".join(part for part in prompt_parts if part),
            automatic_send=True,
        )
        self._generate_proactive_draft_worker(task)

    def _reply_provider_for_current_config(self) -> ReplyProvider:
        if self._reply_provider is None:
            assert self._config is not None
            self._reply_provider = create_reply_provider(
                settings=self._config.model,
                api_key_store=self.api_key_store,
            )
        return self._reply_provider

    def _scan_once(self, generate_candidates: bool) -> list[ChatMessage]:
        if self._config is None or self._ocr is None or self._parser is None:
            raise RuntimeError("运行时尚未初始化")
        profile = self._config.current_profile()
        layout = self.layout_resolver.resolve(profile)
        if getattr(self._parser, "chat_width", None) != layout.chat_region.width:
            setattr(self._parser, "chat_width", layout.chat_region.width)
        image = self.capture.capture_target(
            layout.chat_region,
            window_region=layout.window_region,
            window_title_keywords=profile.window_title_keywords,
        )
        tokens = self._recognize_with_cache(image, header=False)
        if profile.contact_routing_enabled:
            route = self._resolve_conversation_route(profile, layout)
            if not route.allowed:
                self._conversation_route = None
                if self._tracker is not None:
                    self._tracker.reset()
                self._emit("status", f"当前会话不处理：{route.reason}")
                messages = self._parser.parse(tokens)
                self._emit("transcript", f"识别到 {len(messages)} 条消息", messages)
                return messages
            self._conversation_route = route
            self._emit(
                "route",
                f"当前联系人：{route.display_name}；人设：{route.persona_id}",
                route,
            )
        else:
            self._conversation_route = None
        group_member_names = (
            self._conversation_route.group_member_names
            if self._conversation_route is not None
            and self._conversation_route.chat_kind == "group"
            else ()
        )
        messages = self._parser.parse(
            tokens,
            group_member_names=group_member_names,
        )
        self._emit("transcript", f"识别到 {len(messages)} 条消息", messages)
        if profile.conversation_guard_text.strip() and not self._guard_matches(
            profile.conversation_guard_text,
            [token.text for token in tokens],
        ):
            if self._tracker is not None:
                self._tracker.reset()
            self._emit(
                "status",
                f"未看到会话守卫文字“{profile.conversation_guard_text}”，本轮不处理",
            )
            return messages
        if not generate_candidates:
            return messages
        assert self._tracker is not None
        tracker = self._tracker
        if self._conversation_route is not None:
            tracker = self._contact_trackers.setdefault(
                self._conversation_route.contact_id,
                StableIncomingTracker(required_scans=profile.stability_scans),
            )
        stable = tracker.observe(messages)
        if stable is None:
            return messages
        identity = self._identity_from_profile(profile)
        storage_conversation_id = identity.namespace_key
        if self.store.is_processed(
            storage_conversation_id, stable.fingerprint
        ) or (
            storage_conversation_id != profile.conversation_id
            and self.store.is_processed(profile.conversation_id, stable.fingerprint)
        ):
            self._emit("status", "最新消息已经处理过")
            return messages

        current_pending = self.pending_reply
        if current_pending is not None:
            if current_pending.incoming_fingerprint == stable.fingerprint:
                return messages
            self._emit("status", "已有待处理回复，本轮新消息暂不生成候选")
            return messages
        context_limit = max(40, self.context_assembler.max_recent_messages * 2)
        stored_context = self.store.recent_messages(
            storage_conversation_id, limit=context_limit
        )
        if not stored_context and storage_conversation_id != profile.conversation_id:
            stored_context = self.store.recent_messages(
                profile.conversation_id, limit=context_limit
            )
        context = self._merge_context(
            stored_context,
            messages,
            limit=context_limit,
        )
        route = self._conversation_route
        persona_id = route.persona_id if route else profile.persona_id
        persona_summary = (
            "\n".join(
                value
                for value in (self._config.model.style_prompt, route.persona_prompt)
                if value.strip()
            )
            if route
            else self._config.model.style_prompt
        )
        relationship_mode = (
            route.relationship_mode if route else profile.relationship_mode
        )
        scenario_id = (
            self._engagement_profiles.active_scenario_id
            if route and self._engagement_profiles is not None
            else profile.scenario_id
        )
        career_context = self._career_context_for_route(route)
        scenario_rules = (
            career_context.rules
            if career_context is not None
            else (route.scenario_rules if route else ())
        )
        request = self.context_assembler.build(
            context,
            profile.maximum_reply_characters,
            identity,
            persona_id=persona_id,
            persona_summary=persona_summary,
            relationship_mode=relationship_mode,
            scenario_id=scenario_id,
            scenario_rules=scenario_rules,
            token_budget=self._config.memory.context_token_budget,
        )
        self._emit("status", "正在生成 3 条候选回复…")
        try:
            bundle = self._reply_provider_for_current_config().generate(
                request,
                maximum_characters=profile.maximum_reply_characters,
            )
        except Exception:
            tracker.reset()
            raise

        pending = PendingReply(
            conversation_id=identity.conversation_id,
            incoming=stable.message,
            incoming_fingerprint=stable.fingerprint,
            bundle=bundle,
            generation_id=uuid4().hex,
            channel_type=identity.channel_type,
            channel_account_id=identity.channel_account_id,
            participant_id=identity.participant_id,
            persona_id=persona_id,
            scenario_id=scenario_id,
            relationship_mode=relationship_mode,
            target_guard_text=(route.display_name if route else profile.conversation_guard_text),
            target_chat_kind=(route.chat_kind if route else "direct"),
        )
        self.store.append_message(
            storage_conversation_id,
            stable.message,
            fingerprint=stable.fingerprint,
        )
        with self._state_lock:
            self._pending = pending
        self._emit("pending", "候选回复已生成", pending)

        if (
            is_recruitment_external_action(
                scenario_id,
                self._engagement_profiles,
            )
            and (profile.auto_send_low_risk or (route and route.auto_reply_low_risk))
        ):
            self._emit(
                "status",
                "招聘场景真实外发仍关闭；候选回复已保留为待审核草稿",
            )
        elif profile.auto_send_low_risk or (route and route.auto_reply_low_risk):
            if bundle.risk is ReplyRisk.LOW:
                try:
                    self._send_current(
                        bundle.selected_text,
                        mode="automatic",
                        selected_candidate_index=bundle.best_index,
                        expected_generation_id=pending.generation_id,
                    )
                except Exception:
                    self._clear_failed_automatic_pending(pending)
                    tracker.reset()
                    raise
            else:
                reasons = "、".join(bundle.risk_reasons)
                self._emit("status", f"包含需确认内容，已暂停自动发送：{reasons}")
        return messages

    @staticmethod
    def _merge_context(
        stored: list[ChatMessage],
        visible: list[ChatMessage],
        limit: int,
    ) -> list[ChatMessage]:
        merged: list[ChatMessage] = []
        for message in [*stored, *visible]:
            if message.direction is MessageDirection.SYSTEM or not message.normalized_text():
                continue
            if (
                merged
                and merged[-1].direction is message.direction
                and merged[-1].normalized_text() == message.normalized_text()
            ):
                continue
            merged.append(message)
        return merged[-limit:]

    def request_send(
        self,
        text: str,
        selected_candidate_index: int | None = None,
        expected_generation_id: str = "",
    ) -> None:
        pending = self.pending_reply
        if not pending:
            raise RuntimeError("当前没有待发送回复")
        if is_recruitment_external_action(
            pending.scenario_id,
            self._engagement_profiles,
        ):
            raise RuntimeError("招聘场景真实外发当前关闭；只能生成和审核草稿")
        if expected_generation_id and pending.generation_id != expected_generation_id:
            raise RuntimeError("候选已经更新，请重新检查后发送")
        threading.Thread(
            target=self._manual_send_worker,
            args=(text, selected_candidate_index, expected_generation_id),
            name="desktop_reply_agent_manual_send",
            daemon=True,
        ).start()

    def generate_proactive_draft(
        self,
        task: ProactiveTask,
        *,
        scheduled_run_date: str = "",
    ) -> None:
        with self._state_lock:
            if self._pending is not None:
                raise RuntimeError("已有待审核消息，请先发送或跳过")
            if self._proactive_generation_in_progress:
                raise RuntimeError("已有主动消息正在生成，请稍候")
            self._proactive_generation_in_progress = True
        try:
            threading.Thread(
                target=self._generate_proactive_draft_worker,
                args=(task, scheduled_run_date),
                name="desktop_reply_agent_proactive_draft",
                daemon=True,
            ).start()
        except Exception:
            with self._state_lock:
                self._proactive_generation_in_progress = False
            raise

    def _record_scheduled_proactive_draft(
        self,
        task: ProactiveTask,
        scheduled_run_date: str,
        generation_id: str,
    ) -> bool:
        profiles, recorded = self.engagement_repository.record_proactive_task_run(
            task,
            scheduled_run_date,
        )
        if not recorded:
            self._emit(
                "warning",
                "该定时任务今天已经生成过草稿；本次仅保留审核，不会自动发送",
            )
            return False
        with self._state_lock:
            if self._engagement_profiles is not None:
                current = self._engagement_profiles.proactive_tasks.get(task.task_id)
                if current is not None:
                    current.last_run_date = scheduled_run_date
        self._emit(
            "proactive_task_recorded",
            "定时主动消息已生成安全草稿，并记为今日已运行",
            {
                "task_id": task.task_id,
                "run_date": scheduled_run_date,
                "generation_id": generation_id,
            },
        )
        return True

    def _generate_proactive_draft_worker(
        self,
        task: ProactiveTask,
        scheduled_run_date: str = "",
    ) -> None:
        try:
            with self._operation_lock:
                if self._config is None or self._ocr is None:
                    self._prepare_runtime()
                assert self._config is not None
                assert self._engagement_profiles is not None
                task.validate()
                if task.scenario_id != self._engagement_profiles.active_scenario_id:
                    raise RuntimeError("主动任务不属于当前工作场景")
                contact = self._engagement_profiles.contacts.get(task.contact_id)
                if contact is None or not contact.enabled:
                    raise RuntimeError("主动任务联系人不存在或已停用")
                if not contact.proactive_allowed:
                    raise RuntimeError("该联系人尚未允许主动联系")
                scenario = self._engagement_profiles.active_scenario()
                persona_id = contact.persona_id or scenario.default_persona_id
                persona = self._engagement_profiles.personas[persona_id]
                route = ConversationRoute(
                    allowed=True,
                    reason="主动任务",
                    contact_id=contact.contact_id,
                    display_name=contact.display_name,
                    persona_id=persona_id,
                    relationship_mode=contact.relationship_mode,
                    persona_prompt=persona.prompt,
                    scenario_rules=tuple(
                        value
                        for value in (
                            scenario.instructions,
                            (
                                f"对方身份与已确认信息：{contact.counterpart_summary}"
                                if contact.counterpart_summary.strip()
                                else ""
                            ),
                            contact.contact_instructions,
                        )
                        if value.strip()
                    ),
                    auto_reply_low_risk=False,
                    chat_kind=contact.chat_kind,
                    group_member_names=tuple(contact.group_member_names),
                )
                self._conversation_route = route
                profile = self._config.current_profile()
                identity = self._identity_from_profile(profile)
                history = self.store.recent_messages(identity.namespace_key, limit=20)
                instruction = ChatMessage(
                    direction=MessageDirection.OTHER,
                    text=(
                        "[主动消息任务] 这不是对方发来的话。请生成一条由我主动发给"
                        f"“{contact.display_name}”的消息。任务要求：{task.prompt}"
                    ),
                    left=0,
                    top=0,
                    right=0,
                    bottom=0,
                    observed_at=utc_now_iso(),
                )
                career_context = self._career_context_for_contact(contact)
                scenario_rules = (
                    career_context.rules
                    if career_context is not None
                    else route.scenario_rules
                )
                request = self.context_assembler.build(
                    [*history, instruction],
                    profile.maximum_reply_characters,
                    identity,
                    persona_id=persona_id,
                    persona_summary="\n".join(
                        value
                        for value in (self._config.model.style_prompt, persona.prompt)
                        if value.strip()
                    ),
                    relationship_mode=contact.relationship_mode,
                    scenario_id=scenario.scenario_id,
                    scenario_rules=scenario_rules,
                    token_budget=self._config.memory.context_token_budget,
                )
                self._emit("status", f"正在为“{contact.display_name}”生成主动消息草稿…")
                bundle = self._reply_provider_for_current_config().generate(
                    request,
                    maximum_characters=profile.maximum_reply_characters,
                )
                pending = PendingReply(
                    conversation_id=identity.conversation_id,
                    incoming=instruction,
                    incoming_fingerprint=f"proactive:{task.task_id}:{uuid4().hex}",
                    bundle=bundle,
                    generation_id=uuid4().hex,
                    channel_type=identity.channel_type,
                    channel_account_id=identity.channel_account_id,
                    participant_id=identity.participant_id,
                    persona_id=persona_id,
                    scenario_id=scenario.scenario_id,
                    relationship_mode=contact.relationship_mode,
                    target_guard_text=contact.display_name,
                    target_chat_kind=contact.chat_kind,
                )
                with self._state_lock:
                    self._pending = pending
                self._emit(
                    "pending",
                    f"“{contact.display_name}”的主动消息草稿已生成；发送前请打开该联系人",
                    pending,
                )
                scheduled_run_recorded = True
                if scheduled_run_date:
                    try:
                        scheduled_run_recorded = self._record_scheduled_proactive_draft(
                            task,
                            scheduled_run_date,
                            pending.generation_id,
                        )
                    except Exception as exc:
                        self._emit(
                            "error",
                            "主动消息草稿已安全保留，但定时任务状态保存失败；"
                            f"本次不会自动发送：{exc}",
                        )
                        return
                if task.automatic_send and is_recruitment_external_action(
                    scenario.scenario_id,
                    self._engagement_profiles,
                ):
                    self._emit(
                        "status",
                        "招聘场景真实外发仍关闭；主动消息已保留为待审核草稿",
                    )
                elif task.automatic_send and scheduled_run_recorded:
                    if bundle.risk is ReplyRisk.LOW:
                        try:
                            self._send_current(
                                bundle.selected_text,
                                mode="proactive_automatic",
                                selected_candidate_index=bundle.best_index,
                                expected_generation_id=pending.generation_id,
                            )
                        except Exception:
                            self._clear_failed_automatic_pending(pending)
                            raise
                    else:
                        self._emit("status", "主动消息包含需确认内容，已保留在审核队列")
        except Exception as exc:
            self._emit("error", f"主动消息草稿生成失败：{exc}")
        finally:
            with self._state_lock:
                self._proactive_generation_in_progress = False

    def _clear_failed_automatic_pending(self, pending: PendingReply) -> None:
        with self._state_lock:
            if (
                self._pending is not None
                and self._pending.generation_id == pending.generation_id
            ):
                self._pending = None
        self._emit("warning", "自动发送失败，已清空本次候选并继续轮询")

    def _manual_send_worker(
        self,
        text: str,
        selected_candidate_index: int | None,
        expected_generation_id: str,
    ) -> None:
        try:
            with self._operation_lock:
                self._send_current(
                    text,
                    mode="manual",
                    selected_candidate_index=selected_candidate_index,
                    expected_generation_id=expected_generation_id,
                )
        except Exception as exc:
            self._emit("error", f"发送失败：{exc}")

    def _send_current(
        self,
        text: str,
        mode: str,
        selected_candidate_index: int | None = None,
        expected_generation_id: str = "",
    ) -> None:
        if self._config is None:
            raise RuntimeError("运行时尚未初始化")
        pending = self.pending_reply
        if pending is None:
            raise RuntimeError("当前没有待发送回复")
        if is_recruitment_external_action(
            pending.scenario_id,
            self._engagement_profiles,
        ):
            raise RuntimeError("招聘场景真实外发当前关闭；只能生成和审核草稿")
        if expected_generation_id and pending.generation_id != expected_generation_id:
            raise RuntimeError("候选已经更新，请重新检查后发送")
        profile = self._config.current_profile()
        pending_identity = self._identity_from_pending(pending)
        if self._identity_from_profile(profile) != pending_identity:
            raise RuntimeError("当前账号或联系人配置已变化，已阻止发送旧候选")
        storage_conversation_id = pending_identity.namespace_key
        normalized = text.strip()
        if not normalized:
            raise ValueError("回复不能为空")
        if len(normalized) > profile.maximum_reply_characters:
            raise ValueError(
                f"回复超过 {profile.maximum_reply_characters} 个字符，请先精简"
            )
        if mode in {"automatic", "proactive_automatic"} and pending.bundle.risk is not ReplyRisk.LOW:
            raise RuntimeError("高风险内容不能自动发送")
        if self.store.daily_send_count() >= profile.daily_send_limit:
            raise RuntimeError(f"已达到每日发送上限 {profile.daily_send_limit} 条")

        self._emit("status", "等待随机延迟后发送…")
        try:
            layout = self.layout_resolver.resolve(profile)
            if (
                pending.incoming_fingerprint.startswith("proactive:")
                and profile.contact_navigation_enabled
                and profile.contact_navigation_mode == "search"
            ):
                assert self._ocr is not None
                self._emit("status", f"正在自动定位联系人“{pending.target_guard_text}”…")
                DesktopConversationNavigator(self.capture, self._ocr).open_contact(
                    profile,
                    pending.target_guard_text,
                    layout=layout,
                    chat_kind=pending.target_chat_kind,
                )
                layout = self.layout_resolver.resolve(profile)
            self.sender.send(
                text=normalized,
                input_point=layout.input_point,
                window_title_keywords=profile.window_title_keywords,
                send_hotkey=profile.send_hotkey,
                delay_min_seconds=profile.delay_min_seconds,
                delay_max_seconds=profile.delay_max_seconds,
                on_delay=lambda delay: self._emit(
                    "status", f"将在 {delay:.1f} 秒后发送，请保持目标窗口可见"
                ),
                before_click=lambda: self._verify_conversation_guard(
                    profile,
                    expected_contact_id=pending.participant_id,
                    expected_guard_text=pending.target_guard_text,
                ),
                before_interaction=self._require_user_idle,
                after_pointer_action=(
                    self._user_activity_guard.record_automation_pointer_position
                    if self._user_activity_guard is not None
                    else None
                ),
            )
        except Exception as exc:
            self.store.record_send_event(
                storage_conversation_id,
                pending.incoming_fingerprint,
                normalized,
                mode=mode,
                success=False,
                error_message=str(exc),
            )
            raise

        outgoing = ChatMessage(
            direction=MessageDirection.SELF,
            text=normalized,
            left=0,
            top=0,
            right=0,
            bottom=0,
            observed_at=utc_now_iso(),
        )
        self.store.append_message(storage_conversation_id, outgoing)
        self.store.record_send_event(
            storage_conversation_id,
            pending.incoming_fingerprint,
            normalized,
            mode=mode,
            success=True,
        )
        self.store.mark_processed(
            storage_conversation_id,
            pending.incoming_fingerprint,
            status="replied",
            reply_text=normalized,
        )
        self._record_memory_after_send(
            pending,
            normalized,
            mode=mode,
            selected_candidate_index=selected_candidate_index,
            occurred_at=outgoing.observed_at,
        )
        self._schedule_summary_update(pending)
        with self._state_lock:
            if (
                self._pending is not None
                and self._pending.incoming_fingerprint == pending.incoming_fingerprint
            ):
                self._pending = None
        self._emit("sent", f"回复已发送（{mode}）", normalized)

    @staticmethod
    def _guard_matches(guard_text: str, visible_texts: list[str]) -> bool:
        guard = normalize_message_text(guard_text).casefold()
        if not guard:
            return True
        normalized_items = [normalize_message_text(text).casefold() for text in visible_texts]
        return any(guard in item for item in normalized_items) or guard in " ".join(
            normalized_items
        )

    def _verify_conversation_guard(
        self,
        profile: ChatProfile,
        *,
        expected_contact_id: str = "",
        expected_guard_text: str = "",
    ) -> None:
        assert self._ocr is not None
        if profile.contact_routing_enabled:
            route = self._resolve_conversation_route(profile)
            if not route.allowed or route.contact_id != expected_contact_id:
                raise RuntimeError("发送前联系人校验失败，已阻止发送")
            return
        guard_text = expected_guard_text.strip() or profile.conversation_guard_text.strip()
        if not guard_text:
            return
        layout = self.layout_resolver.resolve(profile)
        image = self.capture.capture_target(
            layout.chat_region,
            window_region=layout.window_region,
            window_title_keywords=profile.window_title_keywords,
        )
        tokens = self._ocr.recognize(image)
        if not self._guard_matches(guard_text, [token.text for token in tokens]):
            raise RuntimeError(
                f"发送前未看到会话守卫文字“{guard_text}”，已阻止发送"
            )

    def skip_pending(self) -> None:
        pending = self.pending_reply
        if pending is None:
            return
        self.store.mark_processed(
            self._identity_from_pending(pending).namespace_key,
            pending.incoming_fingerprint,
            status="skipped",
        )
        self._record_rejected_feedback(pending)
        with self._state_lock:
            self._pending = None
        self._emit("skipped", "已跳过这条消息")

    def _identity_from_profile(self, profile: ChatProfile) -> ConversationIdentity:
        route = self._conversation_route
        if route is not None and self._engagement_profiles is not None:
            scenario = self._engagement_profiles.active_scenario()
            return ConversationIdentity(
                channel_type=scenario.channel_type,
                channel_account_id=profile.channel_account_id,
                conversation_id=f"{scenario.scenario_id}:{route.contact_id}",
                participant_id=route.contact_id,
            )
        return ConversationIdentity(
            channel_type=profile.channel_type,
            channel_account_id=profile.channel_account_id,
            conversation_id=profile.conversation_id,
            participant_id=profile.participant_id,
        )

    def _resolve_conversation_route(
        self,
        profile: ChatProfile,
        layout: ResolvedDesktopLayout | None = None,
    ) -> ConversationRoute:
        assert self._ocr is not None
        if self._engagement_profiles is None:
            self._engagement_profiles = self.engagement_repository.load()
        effective_layout = layout or self.layout_resolver.resolve(profile)
        header_image = self.capture.capture_target(
            effective_layout.contact_header_region,
            window_region=effective_layout.window_region,
            window_title_keywords=profile.window_title_keywords,
        )
        header_tokens = self._recognize_with_cache(header_image, header=True)
        header_text = " ".join(token.text for token in header_tokens if token.text.strip())
        return ConversationRouter(self._engagement_profiles).resolve(header_text)

    def _career_context_for_route(
        self,
        route: ConversationRoute | None,
    ) -> CareerConversationContext | None:
        if route is None or self._engagement_profiles is None:
            return None
        contact = self._engagement_profiles.contacts.get(route.contact_id)
        return self._career_context_for_contact(contact)

    def _career_context_for_contact(
        self,
        contact: ContactProfile | None,
    ) -> CareerConversationContext | None:
        if contact is None or not contact.career_opportunity_id:
            return None
        try:
            return self.career_context_builder.build(contact.career_opportunity_id)
        except (OSError, ValueError) as exc:
            self._emit(
                "warning",
                f"招聘联系人岗位上下文加载失败，已阻止使用旧上下文：{exc}",
            )
            return CareerConversationContext(
                contact.career_opportunity_id,
                (
                    "[招聘安全边界] 岗位绑定当前不可用；不得使用旧岗位资料、猜测岗位信息或作出任何承诺。",
                    "真实外发、投递、接受Offer和签署承诺均处于关闭状态。",
                ),
            )

    def _recognize_with_cache(self, image: object, *, header: bool) -> list:
        assert self._ocr is not None
        try:
            preview = image.convert("L").resize((32, 32))  # type: ignore[attr-defined]
            digest = hashlib.sha256(preview.tobytes()).hexdigest()
        except (AttributeError, OSError, TypeError):
            return self._ocr.recognize(image)  # type: ignore[arg-type]
        cached_digest = self._last_header_digest if header else self._last_chat_digest
        cached_tokens = self._last_header_tokens if header else self._last_chat_tokens
        if digest == cached_digest and cached_tokens:
            return list(cached_tokens)
        tokens = self._ocr.recognize(image)  # type: ignore[arg-type]
        if header:
            self._last_header_digest = digest
            self._last_header_tokens = list(tokens)
        else:
            self._last_chat_digest = digest
            self._last_chat_tokens = list(tokens)
        return tokens

    def _recognize_list_with_cache(self, image: object) -> list:
        assert self._ocr is not None
        try:
            preview = image.convert("L").resize((32, 32))  # type: ignore[attr-defined]
            digest = hashlib.sha256(preview.tobytes()).hexdigest()
        except (AttributeError, OSError, TypeError):
            return self._ocr.recognize(image)  # type: ignore[arg-type]
        if digest == self._last_list_digest and self._last_list_tokens:
            return list(self._last_list_tokens)
        tokens = self._ocr.recognize(image)  # type: ignore[arg-type]
        self._last_list_digest = digest
        self._last_list_tokens = list(tokens)
        return tokens

    @staticmethod
    def _identity_from_pending(pending: PendingReply) -> ConversationIdentity:
        return ConversationIdentity(
            channel_type=pending.channel_type,
            channel_account_id=pending.channel_account_id,
            conversation_id=pending.conversation_id,
            participant_id=pending.participant_id,
        )

    def _record_memory_after_send(
        self,
        pending: PendingReply,
        final_reply: str,
        *,
        mode: str,
        selected_candidate_index: int | None,
        occurred_at: str,
    ) -> None:
        identity = self._identity_from_pending(pending)
        candidates = pending.bundle.candidates
        candidate_index = (
            selected_candidate_index
            if selected_candidate_index is not None
            and 0 <= selected_candidate_index < len(candidates)
            else pending.bundle.best_index
        )
        proposed_reply = candidates[candidate_index].text
        if mode in {"automatic", "proactive_automatic"}:
            action = ReplyFeedbackAction.UNKNOWN
            notes = "automatic_send_not_human_style_evidence"
        elif normalize_message_text(final_reply) == normalize_message_text(proposed_reply):
            action = ReplyFeedbackAction.ACCEPTED
            notes = ""
        else:
            action = ReplyFeedbackAction.EDITED
            notes = ""
        feedback = ReplyFeedback(
            feedback_id=pending.generation_id or uuid4().hex,
            incoming_message_id=pending.incoming_fingerprint,
            proposed_reply=proposed_reply,
            final_reply=final_reply,
            scenario_id=pending.scenario_id,
            persona_id=pending.persona_id,
            relationship_mode=pending.relationship_mode,
            action=action,
            selected_candidate_index=candidate_index,
            notes=notes,
        )
        proactive = pending.incoming_fingerprint.startswith("proactive:")
        episode = EpisodicMemory(
            episode_id=pending.generation_id or uuid4().hex,
            title="一次已发送的主动消息" if proactive else "一次已完成的对话回复",
            content=(
                f"我主动发送：{final_reply}"
                if proactive
                else f"对方：{pending.incoming.normalized_text()}\n我：{final_reply}"
            ),
            scenario_id=pending.scenario_id,
            occurred_at=occurred_at,
            source_message_ids=(pending.incoming_fingerprint,),
            tags=(pending.relationship_mode, mode),
            importance=0.5,
        )
        try:
            self.memory_store.record_feedback(identity, feedback)
            self.memory_store.upsert_episode(identity, episode)
            if action is ReplyFeedbackAction.EDITED:
                self.memory_store.upsert_style_example(
                    identity,
                    StyleExample(
                        example_id=pending.generation_id or uuid4().hex,
                        persona_id=pending.persona_id,
                        incoming_context=pending.incoming.normalized_text(),
                        reply_text=final_reply,
                        scenario_id=pending.scenario_id,
                        relationship_mode=pending.relationship_mode,
                        origin=StyleExampleOrigin.USER_EDITED_AI,
                        source_message_id=pending.incoming_fingerprint,
                    ),
                )
        except Exception as exc:
            self._emit("warning", f"回复已发送，但长期记忆写入失败：{exc}")

    def _record_rejected_feedback(self, pending: PendingReply) -> None:
        feedback = ReplyFeedback(
            feedback_id=pending.generation_id or uuid4().hex,
            incoming_message_id=pending.incoming_fingerprint,
            proposed_reply=pending.bundle.selected_text,
            final_reply="",
            scenario_id=pending.scenario_id,
            persona_id=pending.persona_id,
            relationship_mode=pending.relationship_mode,
            action=ReplyFeedbackAction.REJECTED,
            selected_candidate_index=pending.bundle.best_index,
        )
        try:
            self.memory_store.record_feedback(
                self._identity_from_pending(pending), feedback
            )
        except Exception as exc:
            self._emit("warning", f"跳过状态已保存，但偏好反馈写入失败：{exc}")

    def _schedule_summary_update(self, pending: PendingReply) -> None:
        if self._config is None or not self._config.memory.automatic_summary_enabled:
            return
        threading.Thread(
            target=self._summary_update_worker,
            args=(self._identity_from_pending(pending), pending.scenario_id),
            name="desktop_reply_agent_summary",
            daemon=True,
        ).start()

    def _summary_update_worker(
        self,
        identity: ConversationIdentity,
        scenario_id: str,
    ) -> None:
        try:
            with self._summary_lock:
                self.summary_coordinator.update_if_needed(
                    identity,
                    scenario_id=scenario_id,
                )
        except Exception as exc:
            self._emit("warning", f"对话已保存，但滚动摘要更新失败：{exc}")

    def test_ocr(self) -> None:
        if self.is_running:
            raise RuntimeError("请先停止循环监听，再执行 OCR 测试")
        threading.Thread(
            target=self._test_ocr_worker,
            name="desktop_reply_agent_test_ocr",
            daemon=True,
        ).start()

    def _test_ocr_worker(self) -> None:
        try:
            self._emit("status", "正在执行一次 OCR 测试…")
            self._prepare_runtime()
            assert self._config is not None
            profile = self._config.current_profile()
            self._emit("status", "正在自动激活目标窗口后执行 OCR 测试…")
            self.layout_resolver.activate_target_window(
                profile.window_title_keywords
            )
            time.sleep(0.35)
            with self._operation_lock:
                messages = self._scan_once(generate_candidates=False)
            self._emit("status", f"OCR 测试完成，共识别 {len(messages)} 条消息")
        except Exception as exc:
            self._emit("error", f"OCR 测试失败：{exc}")
        finally:
            ocr, self._ocr = self._ocr, None
            if ocr is not None:
                ocr.close()
