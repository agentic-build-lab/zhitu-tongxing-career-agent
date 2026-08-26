from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import threading

from .config import app_data_directory
from .json_file_recovery import (
    keep_verified_backup_or_preserve_corrupt_primary,
    load_with_verified_backup_recovery,
)
from .models import normalize_message_text


ACCESS_MODES = {"allowlist_only", "open_inbox"}
CHAT_KINDS = {"direct", "group"}
TASK_SCHEDULES = {"manual", "daily"}
EXTERNAL_ACTION_DOMAINS = {"general", "recruitment"}


@dataclass(slots=True)
class PersonaTemplate:
    persona_id: str
    display_name: str
    identity_summary: str = ""
    style_prompt: str = ""
    forbidden_topics: str = ""

    def validate(self) -> None:
        if not self.persona_id.strip():
            raise ValueError("人设标识不能为空")
        if not self.display_name.strip():
            raise ValueError("人设名称不能为空")

    @property
    def prompt(self) -> str:
        parts = [
            self.identity_summary.strip(),
            self.style_prompt.strip(),
            (
                f"不要主动讨论：{self.forbidden_topics.strip()}"
                if self.forbidden_topics.strip()
                else ""
            ),
        ]
        return "\n".join(part for part in parts if part)


@dataclass(slots=True)
class ScenarioTemplate:
    scenario_id: str
    display_name: str
    channel_type: str
    access_mode: str = "allowlist_only"
    default_persona_id: str = "natural"
    allow_group_chat: bool = False
    instructions: str = ""
    adapter_available: bool = True
    external_action_domain: str = "general"

    def validate(self) -> None:
        if not self.scenario_id.strip() or not self.display_name.strip():
            raise ValueError("场景标识和名称不能为空")
        if not self.channel_type.strip():
            raise ValueError("渠道类型不能为空")
        if self.access_mode not in ACCESS_MODES:
            raise ValueError(f"不支持的会话准入方式：{self.access_mode}")
        if self.external_action_domain not in EXTERNAL_ACTION_DOMAINS:
            raise ValueError(
                f"不支持的外部动作域：{self.external_action_domain}"
            )


@dataclass(slots=True)
class ContactProfile:
    contact_id: str
    display_name: str
    aliases: list[str] = field(default_factory=list)
    scenario_id: str = "wechat_direct"
    enabled: bool = True
    chat_kind: str = "direct"
    group_member_names: list[str] = field(default_factory=list)
    persona_id: str = ""
    relationship_mode: str = "普通联系人"
    counterpart_summary: str = ""
    contact_instructions: str = ""
    career_opportunity_id: str = ""
    auto_reply_low_risk: bool = False
    proactive_allowed: bool = False
    monitor_enabled: bool = False
    initiative_enabled: bool = False
    initiative_prompt: str = ""
    initiative_min_interval_minutes: int = 180
    initiative_daily_limit: int = 2
    initiative_allowed_start: str = "08:30"
    initiative_allowed_end: str = "22:30"

    def validate(self) -> None:
        if not self.contact_id.strip() or not self.display_name.strip():
            raise ValueError("联系人标识和名称不能为空")
        if not self.scenario_id.strip():
            raise ValueError("联系人必须绑定场景")
        if self.chat_kind not in CHAT_KINDS:
            raise ValueError(f"不支持的会话类型：{self.chat_kind}")
        self.career_opportunity_id = self.career_opportunity_id.strip()
        if self.career_opportunity_id and self.scenario_id != "recruitment_job_seeker":
            raise ValueError("岗位绑定只能用于求职者招聘沟通场景")
        if self.initiative_min_interval_minutes < 1:
            raise ValueError("主动聊天冷却时间必须大于 0 分钟")
        if not 1 <= self.initiative_daily_limit <= 20:
            raise ValueError("每日主动聊天上限必须在 1 到 20 之间")
        for label, value in (
            ("主动聊天开始时间", self.initiative_allowed_start),
            ("主动聊天结束时间", self.initiative_allowed_end),
        ):
            if not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", value):
                raise ValueError(f"{label}必须使用 HH:MM 格式")

    @property
    def match_terms(self) -> tuple[str, ...]:
        values = [self.display_name, *self.aliases]
        result: list[str] = []
        for value in values:
            normalized = normalize_message_text(value).casefold()
            if normalized and normalized not in result:
                result.append(normalized)
        return tuple(result)


@dataclass(slots=True)
class ProactiveTask:
    task_id: str
    display_name: str
    scenario_id: str
    contact_id: str
    prompt: str
    schedule_type: str = "manual"
    daily_time: str = "09:00"
    enabled: bool = False
    automatic_send: bool = False
    last_run_date: str = ""

    def validate(self) -> None:
        if not all(
            value.strip()
            for value in (
                self.task_id,
                self.display_name,
                self.scenario_id,
                self.contact_id,
                self.prompt,
            )
        ):
            raise ValueError("主动任务名称、场景、联系人和任务说明不能为空")
        if self.schedule_type not in TASK_SCHEDULES:
            raise ValueError(f"不支持的任务计划：{self.schedule_type}")
        if not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", self.daily_time):
            raise ValueError("每日时间必须使用 HH:MM 格式")


def _default_personas() -> dict[str, PersonaTemplate]:
    return {
        "natural": PersonaTemplate(
            "natural",
            "自然随和",
            "以用户本人身份交流。",
            "自然、简短、口语化，先回应对方问题，不使用客服腔。",
        ),
        "warm": PersonaTemplate(
            "warm",
            "热情开朗",
            "以用户本人身份交流。",
            "积极友好、适当表达情绪，但不过度热情，不连续使用感叹号。",
        ),
        "concise": PersonaTemplate(
            "concise",
            "沉稳简洁",
            "以用户本人身份交流。",
            "回复精炼、信息密度高，通常一到两句话，不说无意义客套话。",
        ),
        "professional": PersonaTemplate(
            "professional",
            "专业商务",
            "以用户本人身份进行工作沟通。",
            "表达清晰、礼貌、专业，主动推进下一步，但不擅自作出承诺。",
        ),
        "humorous": PersonaTemplate(
            "humorous",
            "幽默风趣",
            "以用户本人身份交流。",
            "轻松幽默、反应自然，可以适度调侃和使用生活化表达；不要讲冷硬段子，"
            "不要冒犯，不连续追问，不提自己是 AI 或自动回复工具。",
        ),
    }


def _default_scenarios() -> dict[str, ScenarioTemplate]:
    return {
        "wechat_direct": ScenarioTemplate(
            "wechat_direct",
            "微信私聊",
            "wechat",
            "allowlist_only",
            "natural",
            False,
            "只处理允许的联系人；群聊默认不回复。",
        ),
        "recruitment_job_seeker": ScenarioTemplate(
            "recruitment_job_seeker",
            "招聘沟通（求职者）",
            "recruitment",
            "open_inbox",
            "professional",
            False,
            "允许陌生招聘方咨询；准确使用个人资料，主动推进岗位了解和面试安排。",
            True,
            "recruitment",
        ),
        "recruitment_employer": ScenarioTemplate(
            "recruitment_employer",
            "招聘沟通（企业 HR）",
            "recruitment",
            "open_inbox",
            "professional",
            False,
            (
                "以企业招聘人员身份沟通；基于在招职位、候选人已提供资料和招聘 SOP "
                "推进澄清、评估与面试安排，不虚构待遇，不使用敏感属性作筛选依据。"
            ),
            True,
            "recruitment",
        ),
        "marketplace_buyer": ScenarioTemplate(
            "marketplace_buyer",
            "闲鱼/淘宝（买家）",
            "marketplace",
            "open_inbox",
            "concise",
            False,
            "围绕商品信息、价格、成色、物流和售后沟通，不进行站外付款。",
        ),
        "marketplace_seller": ScenarioTemplate(
            "marketplace_seller",
            "闲鱼/淘宝（卖家/客服）",
            "marketplace",
            "open_inbox",
            "professional",
            False,
            "依据商品知识和售后规则回复，不虚构库存、功能或承诺。",
        ),
        "douyin_direct": ScenarioTemplate(
            "douyin_direct",
            "抖音私信",
            "douyin",
            "open_inbox",
            "warm",
            False,
            "轻量友好地回复私信，不泄露私人信息。",
        ),
        "douyin_comment": ScenarioTemplate(
            "douyin_comment",
            "抖音评论",
            "douyin_comment",
            "open_inbox",
            "warm",
            False,
            "公开回复必须简短，并结合原作品和评论线程。",
            False,
        ),
    }


@dataclass(slots=True)
class EngagementProfiles:
    active_scenario_id: str = "wechat_direct"
    personas: dict[str, PersonaTemplate] = field(default_factory=_default_personas)
    scenarios: dict[str, ScenarioTemplate] = field(default_factory=_default_scenarios)
    contacts: dict[str, ContactProfile] = field(default_factory=dict)
    proactive_tasks: dict[str, ProactiveTask] = field(default_factory=dict)

    def validate(self) -> None:
        if self.active_scenario_id not in self.scenarios:
            raise ValueError("当前场景不存在")
        for persona in self.personas.values():
            persona.validate()
        for scenario in self.scenarios.values():
            scenario.validate()
            if scenario.default_persona_id not in self.personas:
                raise ValueError(f"场景“{scenario.display_name}”引用了不存在的人设")
        for contact in self.contacts.values():
            contact.validate()
            if contact.scenario_id not in self.scenarios:
                raise ValueError(f"联系人“{contact.display_name}”引用了不存在的场景")
            if contact.persona_id and contact.persona_id not in self.personas:
                raise ValueError(f"联系人“{contact.display_name}”引用了不存在的人设")
        for task in self.proactive_tasks.values():
            task.validate()
            if task.contact_id not in self.contacts:
                raise ValueError(f"主动任务“{task.display_name}”引用了不存在的联系人")
            if task.scenario_id not in self.scenarios:
                raise ValueError(f"主动任务“{task.display_name}”引用了不存在的场景")

    def active_scenario(self) -> ScenarioTemplate:
        return self.scenarios[self.active_scenario_id]


@dataclass(frozen=True, slots=True)
class ConversationRoute:
    allowed: bool
    reason: str
    contact_id: str = ""
    display_name: str = ""
    persona_id: str = ""
    relationship_mode: str = ""
    persona_prompt: str = ""
    scenario_rules: tuple[str, ...] = ()
    auto_reply_low_risk: bool = False
    chat_kind: str = "direct"
    group_member_names: tuple[str, ...] = ()


class ConversationRouter:
    def __init__(self, profiles: EngagementProfiles) -> None:
        self.profiles = profiles

    def resolve(
        self,
        visible_header: str,
        *,
        scenario_id: str | None = None,
        is_group: bool = False,
    ) -> ConversationRoute:
        scenario = self.profiles.scenarios[
            scenario_id or self.profiles.active_scenario_id
        ]
        header = normalize_message_text(visible_header).casefold()
        if not header:
            return ConversationRoute(False, "没有识别到当前联系人")
        detected_group = is_group or bool(
            re.search(r"[（(]\s*\d+\s*[）)]\s*$", visible_header.strip())
        )

        matches = [
            contact
            for contact in self.profiles.contacts.values()
            if contact.enabled
            and contact.scenario_id == scenario.scenario_id
            and any(term == header for term in contact.match_terms)
        ]
        if len(matches) > 1:
            return ConversationRoute(False, "联系人识别结果不唯一")
        if matches:
            contact = matches[0]
            if detected_group and contact.chat_kind != "group":
                return ConversationRoute(False, "当前群聊未作为允许群登记")
            persona_id = contact.persona_id or scenario.default_persona_id
            persona = self.profiles.personas[persona_id]
            return ConversationRoute(
                True,
                "联系人已通过场景规则",
                contact.contact_id,
                contact.display_name,
                persona_id,
                contact.relationship_mode,
                persona.prompt,
                tuple(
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
                contact.auto_reply_low_risk,
                contact.chat_kind,
                tuple(contact.group_member_names),
            )

        if scenario.access_mode == "allowlist_only":
            return ConversationRoute(False, "联系人不在当前场景允许列表中")
        if detected_group and not scenario.allow_group_chat:
            return ConversationRoute(False, "当前场景禁止处理未登记群聊")

        transient_id = "stranger_" + hashlib.sha256(
            f"{scenario.channel_type}\x1f{header}".encode("utf-8")
        ).hexdigest()[:16]
        persona = self.profiles.personas[scenario.default_persona_id]
        return ConversationRoute(
            True,
            "开放收件箱允许新联系人",
            transient_id,
            visible_header.strip(),
            scenario.default_persona_id,
            "陌生联系人",
            persona.prompt,
            (scenario.instructions,),
            False,
            "group" if detected_group else "direct",
            (),
        )


class ProactiveTaskScheduler:
    @staticmethod
    def due_tasks(
        tasks: list[ProactiveTask],
        now: datetime,
    ) -> list[ProactiveTask]:
        current_time = now.strftime("%H:%M")
        current_date = now.date().isoformat()
        return [
            task
            for task in tasks
            if task.enabled
            and task.schedule_type == "daily"
            and task.daily_time <= current_time
            and task.last_run_date != current_date
        ]


class EngagementProfilesRepository:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or app_data_directory() / "engagement_profiles.json"
        self._lock = threading.RLock()

    def load(self) -> EngagementProfiles:
        with self._lock:
            return self._load_unlocked()

    def _load_unlocked(self) -> EngagementProfiles:
        if not self.path.exists():
            return EngagementProfiles()
        return load_with_verified_backup_recovery(self.path, self._load_path)

    @staticmethod
    def _load_path(path: Path) -> EngagementProfiles:
        payload = json.loads(path.read_text(encoding="utf-8"))
        defaults = EngagementProfiles()
        personas = dict(defaults.personas)
        personas.update({
            key: PersonaTemplate(**value)
            for key, value in payload.get("personas", {}).items()
        })
        scenarios = dict(defaults.scenarios)
        loaded_scenarios: dict[str, ScenarioTemplate] = {}
        for key, value in payload.get("scenarios", {}).items():
            scenario_values = dict(value)
            scenario_values.setdefault(
                "external_action_domain",
                "recruitment"
                if str(key).strip().casefold().startswith("recruitment_")
                else "general",
            )
            loaded_scenarios[key] = ScenarioTemplate(**scenario_values)
        scenarios.update(loaded_scenarios)
        contacts = {
            key: ContactProfile(**value)
            for key, value in payload.get("contacts", {}).items()
        }
        tasks = {
            key: ProactiveTask(**value)
            for key, value in payload.get("proactive_tasks", {}).items()
        }
        active = str(payload.get("active_scenario_id", defaults.active_scenario_id))
        if active not in scenarios:
            active = next(iter(scenarios))
        profiles = EngagementProfiles(active, personas, scenarios, contacts, tasks)
        profiles.validate()
        return profiles

    def save(self, profiles: EngagementProfiles) -> None:
        with self._lock:
            self._save_unlocked(profiles)

    def _save_unlocked(self, profiles: EngagementProfiles) -> None:
        if self.path.exists():
            try:
                previous_payload = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                previous_payload = {}
            previous_contacts = previous_payload.get("contacts", {})
            if isinstance(previous_contacts, dict):
                for contact_id, contact in profiles.contacts.items():
                    previous = previous_contacts.get(contact_id, {})
                    if (
                        not contact.career_opportunity_id
                        and contact.scenario_id == "recruitment_job_seeker"
                        and isinstance(previous, dict)
                    ):
                        contact.career_opportunity_id = str(
                            previous.get("career_opportunity_id", "")
                        ).strip()
        profiles.validate()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary_path = self.path.with_suffix(".tmp")
        payload = asdict(profiles)
        serialized = json.dumps(payload, ensure_ascii=False, indent=2)
        with temporary_path.open("w", encoding="utf-8") as handle:
            handle.write(serialized)
            handle.flush()
            os.fsync(handle.fileno())
        if self.path.exists():
            keep_verified_backup_or_preserve_corrupt_primary(
                self.path,
                self._load_path,
            )
        temporary_path.replace(self.path)
        persisted = json.loads(self.path.read_text(encoding="utf-8"))
        if persisted != payload:
            raise RuntimeError("场景、人设和联系人保存后回读校验失败")
        self.load().validate()

    def record_proactive_task_run(
        self,
        task: ProactiveTask,
        run_date: str,
    ) -> tuple[EngagementProfiles, bool]:
        try:
            datetime.strptime(run_date, "%Y-%m-%d")
        except ValueError as exc:
            raise RuntimeError("主动任务运行日期格式无效") from exc
        with self._lock:
            profiles = self._load_unlocked()
            persisted_task = profiles.proactive_tasks.get(task.task_id)
            if persisted_task is None:
                raise RuntimeError("主动任务在草稿生成期间已被删除")
            expected_identity = (
                task.scenario_id,
                task.contact_id,
                task.prompt,
                task.schedule_type,
                task.daily_time,
            )
            persisted_identity = (
                persisted_task.scenario_id,
                persisted_task.contact_id,
                persisted_task.prompt,
                persisted_task.schedule_type,
                persisted_task.daily_time,
            )
            if persisted_identity != expected_identity:
                raise RuntimeError("主动任务在草稿生成期间已被修改")
            if persisted_task.last_run_date == run_date:
                return profiles, False
            persisted_task.last_run_date = run_date
            self.save(profiles)
            return profiles, True
