from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import sqlite3
import tomllib
from typing import Literal, Protocol

from .codex_control import CodexControlService
from .config import ApiKeyStore, ConfigRepository


SafetyLevel = Literal["safe", "attention", "danger"]


class CareerRepositoryView(Protocol):
    path: Path

    def integrity_report(self) -> dict[str, object]: ...


@dataclass(frozen=True, slots=True)
class RuntimeSafetyState:
    """Ephemeral controller state supplied by the desktop UI."""

    controller_running: bool = False
    automation_paused: bool = True


@dataclass(frozen=True, slots=True)
class SafetyStatusItem:
    item_id: str
    title: str
    level: SafetyLevel
    summary: str
    details: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class SafetyStatusSnapshot:
    generated_at: str
    overall_level: SafetyLevel
    items: tuple[SafetyStatusItem, ...]

    def item(self, item_id: str) -> SafetyStatusItem:
        for value in self.items:
            if value.item_id == item_id:
                return value
        raise KeyError(item_id)


@dataclass(frozen=True, slots=True)
class _BrowserSafetyFacts:
    version: str = ""
    message_live_build_enabled: bool | None = None
    job_live_build_enabled: bool | None = None
    native_dry_run_only: bool | None = None
    database_exists: bool = False
    pending_action_count: int = 0
    non_dry_run_action_count: int = 0
    error: str = ""

    @property
    def any_live_capability(self) -> bool:
        return (
            self.message_live_build_enabled is True
            or self.job_live_build_enabled is True
            or self.native_dry_run_only is False
            or self.non_dry_run_action_count > 0
        )

    @property
    def live_lock_verified(self) -> bool:
        return (
            not self.error
            and self.message_live_build_enabled is False
            and self.job_live_build_enabled is False
            and self.native_dry_run_only is True
            and self.non_dry_run_action_count == 0
        )


@dataclass(frozen=True, slots=True)
class _ExternalWriteInterlockFacts:
    database_exists: bool = False
    global_external_writes_enabled: bool | None = False
    error: str = ""

    @property
    def verified_locked(self) -> bool:
        return not self.error and self.global_external_writes_enabled is False


def _default_project_root() -> Path:
    candidates = [Path.cwd(), *Path(__file__).resolve().parents]
    for candidate in candidates:
        if (candidate / ".codex" / "config.toml").is_file() or (
            candidate / "apps" / "browser_companion_extension" / "manifest.json"
        ).is_file():
            return candidate
    return Path.cwd()


def _default_browser_database_path() -> Path:
    if configured_root := os.environ.get("AI_CAREER_AGENT_DATA_ROOT", "").strip():
        return Path(configured_root) / "browser_companion" / "bridge.sqlite3"
    root = Path(os.environ.get("LOCALAPPDATA", Path.home()))
    return root / "ai_career_agent" / "browser_companion" / "bridge.sqlite3"


def _read_javascript_boolean(path: Path, constant_name: str) -> bool | None:
    if not path.is_file():
        return None
    source = path.read_text(encoding="utf-8")
    match = re.search(
        rf"\bconst\s+{re.escape(constant_name)}\s*=\s*(true|false)\s*;",
        source,
    )
    if match is None:
        return None
    return match.group(1) == "true"


def _overall_level(items: tuple[SafetyStatusItem, ...]) -> SafetyLevel:
    if any(item.level == "danger" for item in items):
        return "danger"
    if any(item.level == "attention" for item in items):
        return "attention"
    return "safe"


class SafetyStatusReader:
    """Build a local-only safety snapshot without starting or probing services.

    Every collector is fail-closed. Missing or unreadable state never enables a
    controller, an automatic sender, or a recruitment external-write path.
    """

    def __init__(
        self,
        career_repository: CareerRepositoryView,
        config_repository: ConfigRepository,
        api_key_store: ApiKeyStore,
        *,
        project_root: Path | None = None,
        browser_database_path: Path | None = None,
        execution_approval_database_path: Path | None = None,
    ) -> None:
        self.career_repository = career_repository
        self.config_repository = config_repository
        self.api_key_store = api_key_store
        self.project_root = (project_root or _default_project_root()).resolve()
        self.browser_database_path = (
            browser_database_path or _default_browser_database_path()
        )
        self.execution_approval_database_path = (
            execution_approval_database_path
            or career_repository.path.with_name(
                "candidate_execution_approvals.sqlite3"
            )
        )

    def collect(
        self,
        runtime: RuntimeSafetyState | None = None,
    ) -> SafetyStatusSnapshot:
        runtime_state = runtime or RuntimeSafetyState()
        try:
            return self._collect(runtime_state)
        except Exception as exc:
            items = (
                SafetyStatusItem(
                    "database",
                    "职业数据库",
                    "danger",
                    "安全状态聚合失败，数据库按不可用处理",
                    (f"聚合错误：{type(exc).__name__}",),
                ),
                SafetyStatusItem(
                    "backup",
                    "最近数据库备份",
                    "attention",
                    "安全状态聚合失败，未执行任何备份操作",
                ),
                SafetyStatusItem(
                    "codex_mcp",
                    "Codex / MCP",
                    "attention",
                    "状态无法验证，按未启用处理",
                ),
                SafetyStatusItem(
                    "browser_companion",
                    "浏览器伴侣",
                    "attention",
                    "状态无法验证，按关闭处理",
                ),
                SafetyStatusItem(
                    "model_provider",
                    "模型 Provider / Key",
                    "attention",
                    "状态无法验证，模型调用按不可用处理",
                ),
                SafetyStatusItem(
                    "candidate_external_write_lock",
                    "求职真实操作总锁",
                    "attention",
                    "状态无法验证，已失败关闭并按锁定处理",
                ),
                SafetyStatusItem(
                    "automatic_send",
                    "通用低风险自动发送",
                    "attention",
                    "状态无法验证，已失败关闭并按不生效处理",
                ),
                self._controller_status(runtime_state),
            )
            return SafetyStatusSnapshot(
                generated_at=datetime.now(timezone.utc).astimezone().isoformat(
                    timespec="seconds"
                ),
                overall_level="danger",
                items=items,
            )

    def _collect(self, runtime_state: RuntimeSafetyState) -> SafetyStatusSnapshot:
        database_item = self._database_status()
        backup_item = self._backup_status()
        codex_item, caller_can_write = self._codex_status()
        browser_facts = self._browser_facts()
        browser_item = self._browser_status(browser_facts)
        interlock_facts = self._execution_interlock_facts()
        model_item, auto_send_configured = self._model_status()
        candidate_lock_item = self._candidate_lock_status(
            caller_can_write,
            browser_facts,
            interlock_facts,
        )
        automatic_send_item = self._automatic_send_status(
            auto_send_configured,
            runtime_state,
        )
        controller_item = self._controller_status(runtime_state)
        items = (
            database_item,
            backup_item,
            codex_item,
            browser_item,
            model_item,
            candidate_lock_item,
            automatic_send_item,
            controller_item,
        )
        return SafetyStatusSnapshot(
            generated_at=datetime.now(timezone.utc).astimezone().isoformat(
                timespec="seconds"
            ),
            overall_level=_overall_level(items),
            items=items,
        )

    def _database_status(self) -> SafetyStatusItem:
        try:
            report = self.career_repository.integrity_report()
            healthy = bool(report.get("healthy", False))
            schema_version = int(report.get("schemaVersion", -1))
            expected_version = int(report.get("expectedSchemaVersion", -2))
            schema_current = schema_version == expected_version
            if healthy and schema_current:
                level: SafetyLevel = "safe"
                summary = f"健康，架构版本 v{schema_version}"
            elif not healthy:
                level = "danger"
                summary = "完整性检查未通过，相关写入应保持关闭"
            else:
                level = "danger"
                summary = (
                    f"架构版本不一致：当前 v{schema_version}，期望 v{expected_version}"
                )
            return SafetyStatusItem(
                item_id="database",
                title="职业数据库",
                level=level,
                summary=summary,
                details=(
                    f"快速检查：{', '.join(str(value) for value in report.get('quickCheck', [])) or '无结果'}",
                    f"外键异常：{int(report.get('foreignKeyViolationCount', 0))} 条",
                    f"日志模式：{str(report.get('journalMode', '未知'))}",
                    f"数据大小：{int(report.get('databaseSizeBytes', 0))} 字节",
                ),
            )
        except Exception as exc:
            return SafetyStatusItem(
                item_id="database",
                title="职业数据库",
                level="danger",
                summary="状态读取失败，已按数据库不可用处理",
                details=(f"本地读取错误：{type(exc).__name__}",),
            )

    def _backup_status(self) -> SafetyStatusItem:
        try:
            backup_directory = self.career_repository.path.parent / "backups"
            if not backup_directory.is_dir():
                return SafetyStatusItem(
                    item_id="backup",
                    title="最近数据库备份",
                    level="attention",
                    summary="尚未发现本地备份",
                    details=("未创建目录，也未执行自动备份。",),
                )
            candidates = [
                path
                for path in backup_directory.glob("*.sqlite3")
                if path.is_file()
            ]
            if not candidates:
                return SafetyStatusItem(
                    item_id="backup",
                    title="最近数据库备份",
                    level="attention",
                    summary="备份目录中没有 SQLite 备份",
                )
            latest = max(candidates, key=lambda path: path.stat().st_mtime)
            modified_at = datetime.fromtimestamp(
                latest.stat().st_mtime,
                timezone.utc,
            ).astimezone()
            return SafetyStatusItem(
                item_id="backup",
                title="最近数据库备份",
                level="safe",
                summary=modified_at.isoformat(timespec="seconds"),
                details=(
                    f"文件：{latest.name}",
                    f"大小：{latest.stat().st_size} 字节",
                ),
            )
        except Exception as exc:
            return SafetyStatusItem(
                item_id="backup",
                title="最近数据库备份",
                level="attention",
                summary="无法读取备份状态，未执行任何备份操作",
                details=(f"本地读取错误：{type(exc).__name__}",),
            )

    def _codex_status(self) -> tuple[SafetyStatusItem, bool | None]:
        config_path = self.project_root / ".codex" / "config.toml"
        static_details: list[str] = ["仅检查本地配置；未启动或探测 MCP 进程。"]
        caller_can_write: bool | None = None
        try:
            control_status = CodexControlService(self.career_repository).status()
            configured_live_state = control_status.get(
                "callerCanPerformExternalWrites"
            )
            if not isinstance(configured_live_state, bool):
                # Backward-compatible interpretation of the legacy field: it
                # described this caller, never the global interlock.
                configured_live_state = control_status.get(
                    "liveExternalWritesEnabled"
                )
            if isinstance(configured_live_state, bool):
                caller_can_write = configured_live_state
        except Exception as exc:
            static_details.append(
                f"控制契约读取失败：{type(exc).__name__}，真实外发按关闭处理。"
            )
        try:
            if not config_path.is_file():
                return (
                    SafetyStatusItem(
                        item_id="codex_mcp",
                        title="Codex / MCP",
                        level="attention",
                        summary="未发现项目级 MCP 配置，按未启用处理",
                        details=tuple(static_details),
                    ),
                    caller_can_write,
                )
            payload = tomllib.loads(config_path.read_text(encoding="utf-8"))
            server = payload.get("mcp_servers", {}).get("ai_career_agent", {})
            if not isinstance(server, dict):
                raise ValueError("ai_career_agent 配置格式无效")
            enabled = bool(server.get("enabled", False))
            command_value = str(server.get("command", "")).strip()
            command_path = Path(command_value) if command_value else None
            if command_path is not None and not command_path.is_absolute():
                command_path = self.project_root / command_path
            command_exists = bool(command_path and command_path.is_file())
            approval_mode = str(server.get("default_tools_approval_mode", "未设置"))
            enabled_tools = server.get("enabled_tools", [])
            tool_count = len(enabled_tools) if isinstance(enabled_tools, list) else 0
            static_details.extend(
                (
                    f"MCP配置启用：{'是' if enabled else '否'}",
                    f"本地命令存在：{'是' if command_exists else '否'}",
                    f"写操作审批模式：{approval_mode}",
                    f"已配置工具：{tool_count} 个",
                    "当前字段仅表示 MCP/Codex 调用方能力，不代表全局外部写入总锁。",
                )
            )
            configured = enabled and command_exists
            return (
                SafetyStatusItem(
                    item_id="codex_mcp",
                    title="Codex / MCP",
                    level="safe" if configured else "attention",
                    summary=(
                        "项目级 MCP 已配置（本次未启动）"
                        if configured
                        else "MCP 配置不完整，按未启用处理"
                    ),
                    details=tuple(static_details),
                ),
                caller_can_write,
            )
        except Exception as exc:
            static_details.append(f"配置读取错误：{type(exc).__name__}")
            return (
                SafetyStatusItem(
                    item_id="codex_mcp",
                    title="Codex / MCP",
                    level="attention",
                    summary="MCP 配置无法验证，按未启用处理",
                    details=tuple(static_details),
                ),
                caller_can_write,
            )

    def _browser_facts(self) -> _BrowserSafetyFacts:
        extension_root = self.project_root / "apps" / "browser_companion_extension"
        try:
            manifest_path = extension_root / "manifest.json"
            version = ""
            if manifest_path.is_file():
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
                version = str(manifest.get("version", "")).strip()
            message_live = _read_javascript_boolean(
                extension_root / "src" / "action_preflight.js",
                "LIVE_SEND_BUILD_ENABLED",
            )
            job_live = _read_javascript_boolean(
                extension_root / "src" / "job_action_preflight.js",
                "LIVE_JOB_ACTION_BUILD_ENABLED",
            )
            native_source_path = (
                self.project_root
                / "apps"
                / "browser_companion_native_host"
                / "src"
                / "browser_companion_native_host"
                / "action_store.py"
            )
            native_dry_run_only: bool | None = None
            if native_source_path.is_file():
                native_source = native_source_path.read_text(encoding="utf-8")
                native_dry_run_only = (
                    "CHECK(mode = 'dry_run')" in native_source
                    and 'if mode != "dry_run":' in native_source
                )
            queue_details = self._read_browser_queue()
            return _BrowserSafetyFacts(
                version=version,
                message_live_build_enabled=message_live,
                job_live_build_enabled=job_live,
                native_dry_run_only=native_dry_run_only,
                database_exists=queue_details[0],
                pending_action_count=queue_details[1],
                non_dry_run_action_count=queue_details[2],
                error=queue_details[3],
            )
        except Exception as exc:
            return _BrowserSafetyFacts(error=f"{type(exc).__name__}")

    def _read_browser_queue(self) -> tuple[bool, int, int, str]:
        path = self.browser_database_path
        if not path.is_file():
            return False, 0, 0, ""
        connection: sqlite3.Connection | None = None
        try:
            connection = sqlite3.connect(
                f"{path.resolve().as_uri()}?mode=ro",
                uri=True,
                timeout=2.0,
            )
            table_names = {
                str(row[0])
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                ).fetchall()
            }
            action_tables = tuple(
                name
                for name in ("browser_actions", "browser_job_actions")
                if name in table_names
            )
            pending_count = 0
            non_dry_run_count = 0
            for table_name in action_tables:
                pending_count += int(
                    connection.execute(
                        f"SELECT COUNT(*) FROM {table_name} WHERE status = 'pending'"
                    ).fetchone()[0]
                )
                non_dry_run_count += int(
                    connection.execute(
                        f"SELECT COUNT(*) FROM {table_name} WHERE mode <> 'dry_run'"
                    ).fetchone()[0]
                )
            return True, pending_count, non_dry_run_count, ""
        except Exception as exc:
            return True, 0, 0, type(exc).__name__
        finally:
            if connection is not None:
                connection.close()

    def _execution_interlock_facts(self) -> _ExternalWriteInterlockFacts:
        path = self.execution_approval_database_path
        if not path.is_file():
            # The approval store initializes this singleton to locked before it
            # can create a campaign or consume a final-action token.
            return _ExternalWriteInterlockFacts(
                database_exists=False,
                global_external_writes_enabled=False,
            )
        connection: sqlite3.Connection | None = None
        try:
            connection = sqlite3.connect(
                f"{path.resolve().as_uri()}?mode=ro",
                uri=True,
                timeout=2.0,
            )
            connection.execute("PRAGMA query_only = ON")
            table = connection.execute(
                """
                SELECT 1 FROM sqlite_master
                WHERE type = 'table' AND name = 'execution_controls'
                """
            ).fetchone()
            if table is None:
                return _ExternalWriteInterlockFacts(
                    database_exists=True,
                    global_external_writes_enabled=False,
                )
            row = connection.execute(
                """
                SELECT global_external_writes_enabled
                FROM execution_controls
                WHERE control_id = 'candidate_external_writes'
                """
            ).fetchone()
            enabled = bool(row is not None and int(row[0]) == 1)
            return _ExternalWriteInterlockFacts(
                database_exists=True,
                global_external_writes_enabled=enabled,
            )
        except Exception as exc:
            return _ExternalWriteInterlockFacts(
                database_exists=True,
                global_external_writes_enabled=None,
                error=type(exc).__name__,
            )
        finally:
            if connection is not None:
                connection.close()

    @staticmethod
    def _browser_status(facts: _BrowserSafetyFacts) -> SafetyStatusItem:
        details = [
            "消息真实发送构建门："
            + (
                "开启"
                if facts.message_live_build_enabled is True
                else "关闭"
                if facts.message_live_build_enabled is False
                else "无法验证"
            ),
            "岗位真实操作构建门："
            + (
                "开启"
                if facts.job_live_build_enabled is True
                else "关闭"
                if facts.job_live_build_enabled is False
                else "无法验证"
            ),
            "本地动作队列："
            + ("已初始化" if facts.database_exists else "未初始化"),
            f"待处理 dry-run 动作：{facts.pending_action_count} 个",
        ]
        if facts.error:
            details.append(f"只读检查错误：{facts.error}")
        if facts.any_live_capability:
            level: SafetyLevel = "danger"
            summary = "检测到非 dry-run 能力或动作，必须保持停用"
        elif facts.live_lock_verified:
            level = "safe"
            summary = f"版本 {facts.version or '未知'}，仅允许 dry-run"
        else:
            level = "attention"
            summary = (
                f"版本 {facts.version or '未知'}，能力无法完整验证，按关闭处理"
            )
        return SafetyStatusItem(
            item_id="browser_companion",
            title="浏览器伴侣",
            level=level,
            summary=summary,
            details=tuple(details),
        )

    def _model_status(self) -> tuple[SafetyStatusItem, bool | None]:
        configured_keys: dict[str, bool] = {"deepseek": False, "zhipu": False}
        key_read_errors: list[str] = []
        active_provider = "未知"
        auto_send_configured = False
        try:
            config = self.config_repository.load()
            active_provider = config.model.provider
            auto_send_configured = bool(config.current_profile().auto_send_low_risk)
        except Exception as exc:
            return (
                SafetyStatusItem(
                    item_id="model_provider",
                    title="模型 Provider / Key",
                    level="attention",
                    summary="配置无法读取，模型调用按不可用处理",
                    details=(f"本地读取错误：{type(exc).__name__}",),
                ),
                None,
            )
        for provider in configured_keys:
            try:
                configured_keys[provider] = bool(self.api_key_store.get(provider))
            except Exception as exc:
                configured_keys[provider] = False
                key_read_errors.append(f"{provider}：{type(exc).__name__}")
        active_key_configured = configured_keys.get(active_provider, False)
        details = [
            f"DeepSeek Key：{'已配置' if configured_keys['deepseek'] else '未配置'}",
            f"智谱 Key：{'已配置' if configured_keys['zhipu'] else '未配置'}",
            "只显示布尔状态，不存储或展示 Key 内容。",
        ]
        if key_read_errors:
            details.append("凭据读取异常：" + "；".join(key_read_errors))
        return (
            SafetyStatusItem(
                item_id="model_provider",
                title="模型 Provider / Key",
                level="safe" if active_key_configured else "attention",
                summary=(
                    f"当前 Provider：{active_provider}，Key 已配置"
                    if active_key_configured
                    else f"当前 Provider：{active_provider}，Key 未配置"
                ),
                details=tuple(details),
            ),
            auto_send_configured,
        )

    @staticmethod
    def _candidate_lock_status(
        caller_can_write: bool | None,
        browser_facts: _BrowserSafetyFacts,
        interlock_facts: _ExternalWriteInterlockFacts,
    ) -> SafetyStatusItem:
        interlock_detail = (
            "开启"
            if interlock_facts.global_external_writes_enabled is True
            else "关闭"
            if interlock_facts.global_external_writes_enabled is False
            else "无法验证"
        )
        if (
            interlock_facts.global_external_writes_enabled is True
            or caller_can_write is True
            or browser_facts.any_live_capability
        ):
            return SafetyStatusItem(
                item_id="candidate_external_write_lock",
                title="求职真实操作总锁",
                level="danger",
                summary="检测到真实外发能力，禁止进入真实平台测试",
                details=(
                    f"执行审批库全局硬锁：{interlock_detail}",
                    "Codex/MCP调用方外部写入能力："
                    + ("开启" if caller_can_write is True else "关闭或未知"),
                    "浏览器动作必须恢复为 dry-run-only。",
                ),
            )
        if (
            caller_can_write is False
            and browser_facts.live_lock_verified
            and interlock_facts.verified_locked
        ):
            return SafetyStatusItem(
                item_id="candidate_external_write_lock",
                title="求职真实操作总锁",
                level="safe",
                summary="已锁定：不能真实投递、联系 HR 或发送消息",
                details=(
                    "执行审批库全局硬锁：关闭"
                    + (
                        ""
                        if interlock_facts.database_exists
                        else "（未初始化，默认锁定）"
                    ),
                    "Codex/MCP调用方外部写入能力：关闭",
                    "浏览器消息与岗位真实操作构建门：关闭",
                    "本地动作队列：仅 dry-run",
                ),
            )
        return SafetyStatusItem(
            item_id="candidate_external_write_lock",
            title="求职真实操作总锁",
            level="attention",
            summary="状态无法完整验证，已失败关闭并按锁定处理",
            details=(
                "不会因状态缺失而自动解锁。",
                "执行审批库全局硬锁："
                + (
                    f"只读检查失败（{interlock_facts.error}）"
                    if interlock_facts.error
                    else interlock_detail
                ),
                "进入真实平台测试前必须先恢复完整离线验证。",
            ),
        )

    @staticmethod
    def _automatic_send_status(
        configured: bool | None,
        runtime: RuntimeSafetyState,
    ) -> SafetyStatusItem:
        if configured is None:
            return SafetyStatusItem(
                item_id="automatic_send",
                title="通用低风险自动发送",
                level="attention",
                summary="配置无法验证，已失败关闭并按不生效处理",
            )
        effective = (
            configured
            and runtime.controller_running
            and not runtime.automation_paused
        )
        if effective:
            return SafetyStatusItem(
                item_id="automatic_send",
                title="通用低风险自动发送",
                level="attention",
                summary="当前可能生效（仍受会话守卫和风险门控制）",
                details=("如需只读测试，请在配置页关闭自动发送。",),
            )
        if configured:
            reason = "控制器已暂停" if runtime.automation_paused else "控制器未运行"
            return SafetyStatusItem(
                item_id="automatic_send",
                title="通用低风险自动发送",
                level="attention",
                summary=f"配置已开启，但当前不生效：{reason}",
            )
        return SafetyStatusItem(
            item_id="automatic_send",
            title="通用低风险自动发送",
            level="safe",
            summary="配置关闭",
        )

    @staticmethod
    def _controller_status(runtime: RuntimeSafetyState) -> SafetyStatusItem:
        if not runtime.controller_running:
            return SafetyStatusItem(
                item_id="controller",
                title="桌面控制器",
                level="safe",
                summary="未运行，不会操作鼠标、键盘或聊天窗口",
            )
        if runtime.automation_paused:
            return SafetyStatusItem(
                item_id="controller",
                title="桌面控制器",
                level="attention",
                summary="运行中，但自动操控已暂停",
            )
        return SafetyStatusItem(
            item_id="controller",
            title="桌面控制器",
            level="attention",
            summary="运行中，自动操控未暂停",
            details=("Ctrl+Alt+F12 可暂停自动操控。",),
        )
