from __future__ import annotations

from dataclasses import asdict, dataclass, field
import json
import os
from pathlib import Path
from typing import Any

import keyring

from .json_file_recovery import (
    keep_verified_backup_or_preserve_corrupt_primary,
    load_with_verified_backup_recovery,
)
from .models import Point, Rect


APP_NAME = "desktop_reply_agent"
APP_DATA_ROOT_ENVIRONMENT_VARIABLE = "DESKTOP_REPLY_AGENT_DATA_ROOT"
KEYRING_SERVICE = "desktop_reply_agent_zhipu"
KEYRING_ACCOUNT = "default"
MODEL_PROVIDERS = {"deepseek", "zhipu"}
PROVIDER_ENVIRONMENT_VARIABLES = {
    "deepseek": "DEEPSEEK_API_KEY",
    "zhipu": "ZAI_API_KEY",
}
PROVIDER_KEYRING_SERVICES = {
    "deepseek": "desktop_reply_agent_deepseek",
    "zhipu": KEYRING_SERVICE,
}


def app_data_directory() -> Path:
    if configured_root := os.getenv(APP_DATA_ROOT_ENVIRONMENT_VARIABLE):
        return Path(configured_root).expanduser()
    if local_app_data := os.getenv("LOCALAPPDATA"):
        return Path(local_app_data) / APP_NAME
    return Path.home() / f".{APP_NAME}"


def discover_easyocr_python() -> str:
    candidates = [
        Path.home()
        / "Documents"
        / "New project 7"
        / "evidence-driven-ai-video-workflow"
        / "work"
        / "open_source_tools"
        / ".venv_gpu"
        / "Scripts"
        / "python.exe",
    ]
    for candidate in candidates:
        if candidate.exists():
            return str(candidate)
    return ""


def discover_easyocr_model_directory() -> str:
    candidates = [
        Path.home()
        / "Documents"
        / "New project 7"
        / "evidence-driven-ai-video-workflow"
        / "work"
        / "visual_runtime"
        / "models"
        / "easyocr",
    ]
    for candidate in candidates:
        if (
            (candidate / "zh_sim_g2.pth").exists()
            and (candidate / "craft_mlt_25k.pth").exists()
        ):
            return str(candidate)
    return ""


def discover_tesseract() -> str:
    candidates = [
        Path(r"C:\Program Files\Tesseract-OCR\tesseract.exe"),
        Path(r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe"),
    ]
    for candidate in candidates:
        if candidate.exists():
            return str(candidate)
    return ""


@dataclass(slots=True)
class OcrSettings:
    engine: str = "easyocr_external"
    minimum_confidence: float = 0.50
    easyocr_python: str = field(default_factory=discover_easyocr_python)
    easyocr_model_directory: str = field(
        default_factory=discover_easyocr_model_directory
    )
    easyocr_gpu: str = "auto"
    easyocr_timeout_seconds: float = 45.0
    tesseract_executable: str = field(default_factory=discover_tesseract)
    tesseract_language: str = "chi_sim+eng"

    def validate(self) -> None:
        if self.engine not in {"easyocr_external", "tesseract"}:
            raise ValueError(f"不支持的 OCR 引擎：{self.engine}")
        if not 0 <= self.minimum_confidence <= 1:
            raise ValueError("OCR 最低置信度必须在 0 到 1 之间")
        if self.easyocr_gpu not in {"auto", "on", "off"}:
            raise ValueError("EasyOCR GPU 模式必须为 auto、on 或 off")
        if self.easyocr_timeout_seconds <= 0:
            raise ValueError("EasyOCR 超时时间必须大于 0")
        if self.engine == "tesseract" and not self.tesseract_language.strip():
            raise ValueError("Tesseract 语言不能为空")


@dataclass(slots=True)
class ModelSettings:
    provider: str = "deepseek"
    model: str = "deepseek-v4-flash"
    temperature: float = 0.70
    max_tokens: int = 1024
    context_turns: int = 5
    thinking_enabled: bool = False
    style_prompt: str = (
        "回复自然、简短、口语化，不使用客服套话或 AI 腔；不知道的事实就追问，"
        "不要替用户承诺薪资、时间、付款、合同或身份信息。"
    )

    def validate(self) -> None:
        if self.provider not in MODEL_PROVIDERS:
            raise ValueError(f"不支持的模型供应商：{self.provider}")
        if not self.model.strip():
            raise ValueError("模型名称不能为空")
        normalized_model = self.model.strip().lower()
        if self.provider == "deepseek" and not normalized_model.startswith("deepseek"):
            raise ValueError("DeepSeek 供应商需要使用 deepseek 开头的模型名")
        if self.provider == "zhipu" and normalized_model.startswith("deepseek"):
            raise ValueError("智谱供应商不能使用 DeepSeek 模型名")
        if not 0 <= self.temperature <= 2:
            raise ValueError("模型温度必须在 0 到 2 之间")
        if self.max_tokens < 64:
            raise ValueError("模型最大输出 token 不能小于 64")
        if not 1 <= self.context_turns <= 20:
            raise ValueError("上下文轮数必须在 1 到 20 之间")


@dataclass(slots=True)
class MemorySettings:
    context_token_budget: int = 6000
    fact_limit: int = 12
    episode_limit: int = 8
    style_example_limit: int = 4
    automatic_summary_enabled: bool = True
    summary_min_new_episodes: int = 8
    summary_max_characters: int = 1200
    summary_source_episode_limit: int = 40

    def validate(self) -> None:
        if not 512 <= self.context_token_budget <= 100_000:
            raise ValueError("上下文 Token 预算必须在 512 到 100000 之间")
        if not 1 <= self.fact_limit <= 100:
            raise ValueError("事实记忆数量必须在 1 到 100 之间")
        if not 1 <= self.episode_limit <= 100:
            raise ValueError("情节记忆数量必须在 1 到 100 之间")
        if not 1 <= self.style_example_limit <= 20:
            raise ValueError("风格示例数量必须在 1 到 20 之间")
        if not 1 <= self.summary_min_new_episodes <= 1000:
            raise ValueError("摘要触发事件数必须在 1 到 1000 之间")
        if not 200 <= self.summary_max_characters <= 20_000:
            raise ValueError("摘要最大字符数必须在 200 到 20000 之间")
        if not 1 <= self.summary_source_episode_limit <= 1000:
            raise ValueError("摘要来源事件数必须在 1 到 1000 之间")
        if self.summary_source_episode_limit < self.summary_min_new_episodes:
            raise ValueError("摘要来源事件数不能小于摘要触发事件数")


@dataclass(slots=True)
class ChatProfile:
    name: str = "wechat"
    channel_type: str = "desktop_visual"
    channel_account_id: str = "default"
    conversation_id: str = "wechat_active_chat"
    participant_id: str = "active_contact"
    persona_id: str = "default"
    scenario_id: str = "general_chat"
    relationship_mode: str = "default"
    conversation_guard_text: str = ""
    contact_routing_enabled: bool = False
    contact_navigation_enabled: bool = False
    contact_navigation_mode: str = "search"
    conversation_list_region: Rect = field(default_factory=lambda: Rect(45, 70, 235, 565))
    conversation_list_click_x: int = 150
    user_mouse_idle_seconds: float = 2.0
    window_relative_coordinates: bool = False
    window_title_keywords: list[str] = field(default_factory=lambda: ["微信", "WeChat"])
    reference_window_region: Rect = field(default_factory=lambda: Rect(0, 0, 1, 1))
    contact_header_region: Rect = field(default_factory=lambda: Rect(300, 0, 500, 90))
    contact_search_point: Point = field(default_factory=lambda: Point(150, 55))
    search_results_region: Rect = field(default_factory=lambda: Rect(50, 70, 350, 520))
    chat_region: Rect = field(default_factory=lambda: Rect(0, 0, 800, 700))
    input_point: Point = field(default_factory=lambda: Point(600, 850))
    send_hotkey: str = "enter"
    scan_interval_seconds: float = 3.0
    delay_min_seconds: float = 2.0
    delay_max_seconds: float = 6.0
    stability_scans: int = 2
    auto_send_low_risk: bool = False
    daily_send_limit: int = 30
    other_message_side: str = "left"
    alignment_dead_zone_ratio: float = 0.06
    maximum_reply_characters: int = 160

    def validate(self) -> None:
        self.contact_header_region.validate()
        self.search_results_region.validate()
        self.conversation_list_region.validate()
        self.chat_region.validate()
        self.reference_window_region.validate()
        if (
            self.window_relative_coordinates
            and self.reference_window_region.width <= 1
            and self.reference_window_region.height <= 1
        ):
            raise ValueError("启用窗口跟随前必须先读取目标窗口作为坐标参考")
        if self.contact_search_point.x < 0 or self.contact_search_point.y < 0:
            raise ValueError("联系人搜索框坐标不能为负数")
        if self.contact_navigation_mode not in {"search", "unread_list"}:
            raise ValueError("联系人导航方式必须为 search 或 unread_list")
        if self.conversation_list_click_x < 0:
            raise ValueError("会话列表点击横坐标不能为负数")
        if self.user_mouse_idle_seconds < 0:
            raise ValueError("用户鼠标静默时间不能为负数")
        if self.input_point.x < 0 or self.input_point.y < 0:
            raise ValueError("输入框坐标不能为负数")
        if not self.name.strip():
            raise ValueError("配置名称不能为空")
        if not self.channel_type.strip():
            raise ValueError("渠道类型不能为空")
        if not self.channel_account_id.strip():
            raise ValueError("渠道账号标识不能为空")
        if not self.conversation_id.strip():
            raise ValueError("会话标识不能为空")
        if not self.participant_id.strip():
            raise ValueError("联系人标识不能为空")
        if not self.persona_id.strip():
            raise ValueError("人物标识不能为空")
        if not self.scenario_id.strip():
            raise ValueError("场景标识不能为空")
        if not self.relationship_mode.strip():
            raise ValueError("关系模式不能为空")
        if (
            self.auto_send_low_risk
            and not self.conversation_guard_text.strip()
            and not self.contact_routing_enabled
        ):
            raise ValueError("开启自动发送前必须配置会话守卫文字（联系人名或公司名）")
        if not self.window_title_keywords:
            raise ValueError("至少配置一个目标窗口标题关键词")
        if not self.send_hotkey.strip():
            raise ValueError("发送快捷键不能为空")
        if self.scan_interval_seconds < 1:
            raise ValueError("截图间隔不能小于 1 秒")
        if self.delay_min_seconds < 0 or self.delay_max_seconds < self.delay_min_seconds:
            raise ValueError("发送延迟范围无效")
        if self.stability_scans < 1:
            raise ValueError("稳定扫描次数必须大于 0")
        if self.daily_send_limit < 1:
            raise ValueError("每日发送上限必须大于 0")
        if self.other_message_side not in {"left", "right"}:
            raise ValueError("对方消息位置必须为 left 或 right")
        if not 0 <= self.alignment_dead_zone_ratio < 0.5:
            raise ValueError("消息方向中央死区比例必须在 0 到 0.5 之间")
        if self.maximum_reply_characters < 1:
            raise ValueError("回复最大字符数必须大于 0")


@dataclass(slots=True)
class AppConfig:
    active_profile: str = "wechat"
    ocr: OcrSettings = field(default_factory=OcrSettings)
    model: ModelSettings = field(default_factory=ModelSettings)
    memory: MemorySettings = field(default_factory=MemorySettings)
    profiles: dict[str, ChatProfile] = field(
        default_factory=lambda: {"wechat": ChatProfile()}
    )

    def current_profile(self) -> ChatProfile:
        if self.active_profile not in self.profiles:
            raise KeyError(f"找不到配置：{self.active_profile}")
        return self.profiles[self.active_profile]

    def validate(self) -> None:
        self.ocr.validate()
        self.model.validate()
        self.memory.validate()
        if not self.profiles:
            raise ValueError("至少需要一个平台配置")
        if self.active_profile not in self.profiles:
            raise ValueError(f"找不到当前配置：{self.active_profile}")
        for profile in self.profiles.values():
            profile.validate()


def _rect_from(value: dict[str, Any]) -> Rect:
    return Rect(
        x=int(value.get("x", 0)),
        y=int(value.get("y", 0)),
        width=int(value.get("width", 800)),
        height=int(value.get("height", 700)),
    )


def _point_from(value: dict[str, Any]) -> Point:
    return Point(x=int(value.get("x", 0)), y=int(value.get("y", 0)))


def _profile_from(value: dict[str, Any], fallback_name: str) -> ChatProfile:
    conversation_id = str(value.get("conversation_id", fallback_name))
    return ChatProfile(
        name=str(value.get("name", fallback_name)),
        channel_type=str(value.get("channel_type", "desktop_visual")),
        channel_account_id=str(value.get("channel_account_id", "default")),
        conversation_id=conversation_id,
        participant_id=str(value.get("participant_id", conversation_id)),
        persona_id=str(value.get("persona_id", "default")),
        scenario_id=str(value.get("scenario_id", "general_chat")),
        relationship_mode=str(value.get("relationship_mode", "default")),
        conversation_guard_text=str(value.get("conversation_guard_text", "")),
        contact_routing_enabled=bool(value.get("contact_routing_enabled", False)),
        contact_navigation_enabled=bool(value.get("contact_navigation_enabled", False)),
        contact_navigation_mode=str(value.get("contact_navigation_mode", "search")),
        conversation_list_region=_rect_from(
            value.get(
                "conversation_list_region",
                {"x": 45, "y": 70, "width": 235, "height": 565},
            )
        ),
        conversation_list_click_x=int(value.get("conversation_list_click_x", 150)),
        user_mouse_idle_seconds=float(value.get("user_mouse_idle_seconds", 2.0)),
        window_relative_coordinates=bool(value.get("window_relative_coordinates", False)),
        window_title_keywords=[
            str(item) for item in value.get("window_title_keywords", []) if str(item).strip()
        ],
        reference_window_region=_rect_from(
            value.get("reference_window_region", {"x": 0, "y": 0, "width": 1, "height": 1})
        ),
        contact_header_region=_rect_from(
            value.get("contact_header_region", {"x": 300, "y": 0, "width": 500, "height": 90})
        ),
        contact_search_point=_point_from(
            value.get("contact_search_point", {"x": 150, "y": 55})
        ),
        search_results_region=_rect_from(
            value.get("search_results_region", {"x": 50, "y": 70, "width": 350, "height": 520})
        ),
        chat_region=_rect_from(value.get("chat_region", {})),
        input_point=_point_from(value.get("input_point", {})),
        send_hotkey=str(value.get("send_hotkey", "enter")),
        scan_interval_seconds=float(value.get("scan_interval_seconds", 3.0)),
        delay_min_seconds=float(value.get("delay_min_seconds", 2.0)),
        delay_max_seconds=float(value.get("delay_max_seconds", 6.0)),
        stability_scans=int(value.get("stability_scans", 2)),
        auto_send_low_risk=bool(value.get("auto_send_low_risk", False)),
        daily_send_limit=int(value.get("daily_send_limit", 30)),
        other_message_side=str(value.get("other_message_side", "left")),
        alignment_dead_zone_ratio=float(value.get("alignment_dead_zone_ratio", 0.06)),
        maximum_reply_characters=int(value.get("maximum_reply_characters", 160)),
    )


class ConfigRepository:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or app_data_directory() / "config.json"

    def load(self) -> AppConfig:
        if not self.path.exists():
            return AppConfig()
        return load_with_verified_backup_recovery(self.path, self._load_path)

    @staticmethod
    def _load_path(path: Path) -> AppConfig:
        payload = json.loads(path.read_text(encoding="utf-8"))
        raw_ocr = payload.get("ocr", {})
        raw_model = payload.get("model", {})
        raw_memory = payload.get("memory", {})
        ocr = OcrSettings(
            **{
                name: raw_ocr[name]
                for name in OcrSettings.__dataclass_fields__
                if name in raw_ocr
            }
        )
        model_values = {
                name: raw_model[name]
                for name in ModelSettings.__dataclass_fields__
                if name in raw_model
        }
        # 老配置没有 provider；根据已保存的模型名迁移，避免把 GLM 发给 DeepSeek。
        if "provider" not in model_values and "model" in model_values:
            model_name = str(model_values["model"]).lower()
            model_values["provider"] = (
                "deepseek" if model_name.startswith("deepseek") else "zhipu"
            )
        model = ModelSettings(**model_values)
        legacy_memory_names = {
            "context_token_budget": "context_token_budget",
            "fact_limit": "memory_fact_limit",
            "episode_limit": "memory_episode_limit",
            "style_example_limit": "memory_style_example_limit",
        }
        memory_values: dict[str, Any] = {}
        for name in MemorySettings.__dataclass_fields__:
            if name in raw_memory:
                memory_values[name] = raw_memory[name]
                continue
            legacy_name = legacy_memory_names.get(name)
            if legacy_name and legacy_name in raw_model:
                memory_values[name] = raw_model[legacy_name]
        memory = MemorySettings(**memory_values)
        raw_profiles = payload.get("profiles", {})
        profiles = {
            name: _profile_from(profile, name)
            for name, profile in raw_profiles.items()
        } or {"wechat": ChatProfile()}
        active_profile = str(payload.get("active_profile", next(iter(profiles))))
        if active_profile not in profiles:
            active_profile = next(iter(profiles))
        config = AppConfig(
            active_profile=active_profile,
            ocr=ocr,
            model=model,
            memory=memory,
            profiles=profiles,
        )
        config.validate()
        return config

    def save(self, config: AppConfig) -> None:
        config.validate()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary_path = self.path.with_suffix(".tmp")
        payload = asdict(config)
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
            raise RuntimeError("配置保存后回读校验失败")
        self.load().validate()


class ApiKeyStore:
    def __init__(self, env_path: Path | None = None) -> None:
        self.env_path = env_path

    @staticmethod
    def _validate_provider(provider: str) -> None:
        if provider not in MODEL_PROVIDERS:
            raise ValueError(f"不支持的模型供应商：{provider}")

    def _candidate_env_paths(self) -> list[Path]:
        if self.env_path is not None:
            return [self.env_path]
        candidates = [Path.cwd() / ".env"]
        candidates.extend(parent / ".env" for parent in Path(__file__).resolve().parents)
        return list(dict.fromkeys(candidates))

    def _read_local_env(self, variable_name: str) -> str:
        for path in self._candidate_env_paths():
            if not path.is_file():
                continue
            try:
                lines = path.read_text(encoding="utf-8-sig").splitlines()
            except OSError:
                continue
            for raw_line in lines:
                line = raw_line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                name, value = line.split("=", 1)
                if name.strip() != variable_name:
                    continue
                normalized = value.strip()
                if len(normalized) >= 2 and normalized[0] == normalized[-1] \
                        and normalized[0] in {"'", '"'}:
                    normalized = normalized[1:-1]
                return normalized.strip()
        return ""

    def get(self, provider: str = "zhipu") -> str:
        self._validate_provider(provider)
        variable_name = PROVIDER_ENVIRONMENT_VARIABLES[provider]
        return (
            os.getenv(variable_name, "").strip()
            or self._read_local_env(variable_name)
            or keyring.get_password(
                PROVIDER_KEYRING_SERVICES[provider], KEYRING_ACCOUNT
            )
            or ""
        )

    def set(self, api_key: str, provider: str = "zhipu") -> None:
        self._validate_provider(provider)
        normalized = api_key.strip()
        if not normalized:
            raise ValueError("API Key 不能为空")
        keyring.set_password(
            PROVIDER_KEYRING_SERVICES[provider], KEYRING_ACCOUNT, normalized
        )

    def delete(self, provider: str = "zhipu") -> None:
        self._validate_provider(provider)
        try:
            keyring.delete_password(
                PROVIDER_KEYRING_SERVICES[provider], KEYRING_ACCOUNT
            )
        except keyring.errors.PasswordDeleteError:
            return
