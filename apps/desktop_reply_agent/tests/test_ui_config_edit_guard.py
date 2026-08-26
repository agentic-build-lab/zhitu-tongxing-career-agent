from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from desktop_reply_agent.config_edit_guard import ConfigEditGuard
from desktop_reply_agent.ui import DesktopReplyApplication


class FakeVariable:
    def __init__(self, value: str) -> None:
        self.value = value

    def get(self) -> str:
        return self.value

    def set(self, value: str) -> None:
        self.value = value


class CallRecorder:
    def __init__(self) -> None:
        self.calls = 0

    def __call__(self) -> None:
        self.calls += 1


def test_diagnostic_bundle_button_reports_local_result(monkeypatch) -> None:
    application = object.__new__(DesktopReplyApplication)
    application.status_variable = FakeVariable("")
    result = SimpleNamespace(
        archive_path=Path("outputs/diagnostics/diagnostic_bundle.zip"),
        archive_sha256="a" * 64,
        size_bytes=1234,
    )
    application.diagnostic_bundle_service = SimpleNamespace(create=lambda: result)
    messages: list[tuple[str, str]] = []
    monkeypatch.setattr(
        "desktop_reply_agent.ui.messagebox.showinfo",
        lambda title, body: messages.append((title, body)),
    )

    application._create_diagnostic_bundle()

    assert application.status_variable.get() == "脱敏诊断包已生成"
    assert messages and "不会自动上传" in messages[0][1]
    assert str(result.archive_path) in messages[0][1]
    assert result.archive_sha256 in messages[0][1]


def test_diagnostic_bundle_button_fails_without_false_success(monkeypatch) -> None:
    application = object.__new__(DesktopReplyApplication)
    application.status_variable = FakeVariable("")

    def fail_create() -> None:
        raise RuntimeError("内容扫描未通过")

    application.diagnostic_bundle_service = SimpleNamespace(create=fail_create)
    messages: list[tuple[str, str]] = []
    monkeypatch.setattr(
        "desktop_reply_agent.ui.messagebox.showerror",
        lambda title, body: messages.append((title, body)),
    )

    application._create_diagnostic_bundle()

    assert application.status_variable.get() == "脱敏诊断包生成失败"
    assert messages and "未写入诊断包" in messages[0][1]


def test_cancelled_profile_switch_restores_visible_selection() -> None:
    application = object.__new__(DesktopReplyApplication)
    application.active_profile_variable = FakeVariable("target")
    application._loaded_profile_name = "current"
    application.controller = SimpleNamespace(is_running=False)
    application._confirm_config_transition = lambda _action: False

    application._profile_changed()

    assert application.active_profile_variable.get() == "current"


def test_allowed_profile_switch_reloads_saved_configuration() -> None:
    application = object.__new__(DesktopReplyApplication)
    application.active_profile_variable = FakeVariable("target")
    application._loaded_profile_name = "current"
    application.controller = SimpleNamespace(is_running=False)
    application._confirm_config_transition = lambda _action: True
    saved_config = SimpleNamespace(
        active_profile="current",
        profiles={"current": object(), "target": object()},
    )
    saved_profile_names: list[str] = []
    application.config_repository = SimpleNamespace(
        load=lambda: saved_config,
        save=lambda config: saved_profile_names.append(config.active_profile),
    )
    application._config_edit_guard = ConfigEditGuard()
    application._config_form_state = lambda: {"field": "target-value"}
    loaded_profiles: list[str] = []

    def load_form() -> None:
        loaded_profiles.append(application.config.active_profile)
        application.active_profile_variable.set(application.config.active_profile)

    application._load_config_into_form = load_form

    application._profile_changed()

    assert loaded_profiles == ["target"]
    assert saved_profile_names == ["target"]
    assert application.active_profile_variable.get() == "target"
    assert application._loaded_profile_name == "target"
    assert application._config_edit_guard.is_dirty(application._config_form_state()) is False


def test_profile_switch_save_failure_restores_current_profile(monkeypatch) -> None:
    application = object.__new__(DesktopReplyApplication)
    application.active_profile_variable = FakeVariable("target")
    application._loaded_profile_name = "current"
    application.controller = SimpleNamespace(is_running=False)
    application._confirm_config_transition = lambda _action: True
    saved_config = SimpleNamespace(
        active_profile="current",
        profiles={"current": object(), "target": object()},
    )

    def fail_save(_config: object) -> None:
        raise OSError("disk unavailable")

    application.config_repository = SimpleNamespace(
        load=lambda: saved_config,
        save=fail_save,
    )
    application._config_edit_guard = ConfigEditGuard()
    application._config_form_state = lambda: {"field": "current-value"}
    loaded_profiles: list[str] = []

    def load_form() -> None:
        loaded_profiles.append(application.config.active_profile)
        application.active_profile_variable.set(application.config.active_profile)

    application._load_config_into_form = load_form
    errors: list[tuple[str, str]] = []
    monkeypatch.setattr(
        "desktop_reply_agent.ui.messagebox.showerror",
        lambda title, message: errors.append((title, message)),
    )

    application._profile_changed()

    assert application.active_profile_variable.get() == "current"
    assert application._loaded_profile_name == "current"
    assert loaded_profiles == ["current"]
    assert errors and errors[0][0] == "无法切换配置"


def test_running_controller_blocks_profile_switch(monkeypatch) -> None:
    application = object.__new__(DesktopReplyApplication)
    application.active_profile_variable = FakeVariable("target")
    application._loaded_profile_name = "current"
    application.controller = SimpleNamespace(is_running=True)
    transition_requests: list[str] = []
    application._confirm_config_transition = lambda action: transition_requests.append(action)
    warnings: list[tuple[str, str]] = []
    monkeypatch.setattr(
        "desktop_reply_agent.ui.messagebox.showwarning",
        lambda title, message: warnings.append((title, message)),
    )

    application._profile_changed()

    assert application.active_profile_variable.get() == "current"
    assert transition_requests == []
    assert warnings and warnings[0][0] == "正在运行"


def test_cancelled_close_keeps_controller_and_window_open() -> None:
    application = object.__new__(DesktopReplyApplication)
    application._confirm_config_transition = lambda _action: False
    close_controller = CallRecorder()
    destroy_window = CallRecorder()
    application.controller = SimpleNamespace(close=close_controller)
    application.root = SimpleNamespace(destroy=destroy_window)

    application._close()

    assert close_controller.calls == 0
    assert destroy_window.calls == 0


def test_allowed_close_releases_controller_before_destroying_window() -> None:
    application = object.__new__(DesktopReplyApplication)
    application._confirm_config_transition = lambda _action: True
    actions: list[str] = []
    application.controller = SimpleNamespace(close=lambda: actions.append("close"))
    application.root = SimpleNamespace(destroy=lambda: actions.append("destroy"))

    application._close()

    assert actions == ["close", "destroy"]
