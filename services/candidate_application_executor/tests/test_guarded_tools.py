from __future__ import annotations

import asyncio
from dataclasses import dataclass, field

from candidate_application_executor.browser_use_runner import (
    build_guarded_tools,
    executor_environment_value,
)


@dataclass
class FakeNode:
    tag_name: str
    label: str
    backend_node_id: int = 1
    attributes: dict[str, str] = field(default_factory=dict)
    xpath: str = "html/body/button"

    def get_meaningful_text_for_llm(self) -> str:
        return self.label


class FakeBrowserSession:
    def __init__(self, node: FakeNode) -> None:
        self.node = node

    async def get_element_by_index(self, index: int) -> FakeNode:
        return self.node


def test_executor_reads_only_whitelisted_values_from_project_env(
    tmp_path,
    monkeypatch,
) -> None:
    (tmp_path / ".env").write_text(
        "CANDIDATE_EXECUTOR_MODEL='vision-model'\n"
        "OPENAI_API_KEY=local-secret\n"
        "UNRELATED_SECRET=must-not-read\n",
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("CANDIDATE_EXECUTOR_MODEL", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)

    assert executor_environment_value("CANDIDATE_EXECUTOR_MODEL") == "vision-model"
    assert executor_environment_value("OPENAI_API_KEY") == "local-secret"
    assert executor_environment_value("UNRELATED_SECRET") == ""


def test_guarded_tools_replace_high_risk_actions_and_disable_coordinates() -> None:
    blocked: list[dict[str, object]] = []
    tools = build_guarded_tools(blocked)
    actions = tools.registry.registry.actions
    guarded_click = actions["click"].function

    assert "click" in actions
    assert "input" in actions
    assert "upload_file" in actions
    assert "navigate" in actions
    assert "send_keys" not in actions
    assert "evaluate" not in actions
    assert "search" not in actions
    assert "write_file" not in actions
    assert "replace_file" not in actions

    tools.set_coordinate_clicking(True)

    assert tools.registry.registry.actions["click"].function is guarded_click


def test_guarded_click_rejects_final_external_action_before_browser_click() -> None:
    from browser_use.tools.views import ClickElementActionIndexOnly

    blocked: list[dict[str, object]] = []
    tools = build_guarded_tools(blocked)
    result = asyncio.run(
        tools.registry.registry.actions["click"].function(
            params=ClickElementActionIndexOnly(index=7),
            browser_session=FakeBrowserSession(
                FakeNode("button", "立即投递", attributes={"type": "button"})
            ),
        )
    )

    assert "最终提交" in result.error
    assert blocked[0]["reason"] == "final_external_action"


def test_guarded_input_rejects_password_before_browser_input() -> None:
    from browser_use.tools.views import InputTextAction

    blocked: list[dict[str, object]] = []
    tools = build_guarded_tools(blocked)
    result = asyncio.run(
        tools.registry.registry.actions["input"].function(
            params=InputTextAction(index=3, text="not-written"),
            browser_session=FakeBrowserSession(
                FakeNode("input", "密码", attributes={"type": "password"})
            ),
        )
    )

    assert "密码" in result.error
    assert blocked[0]["reason"] == "sensitive_input"
