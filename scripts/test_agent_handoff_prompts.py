from __future__ import annotations

from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
PROMPTS = {
    "candidate": ROOT / "docs/agent_handoffs/candidate_workspace_optimization_prompt.md",
}


def test_each_product_has_a_self_contained_optimization_prompt() -> None:
    for prompt in PROMPTS.values():
        text = prompt.read_text(encoding="utf-8")
        assert "D:\\ChatGPT\\求职者系统" in text
        assert "AGENTS.md" in text
        assert "config/product_boundaries.json" in text
        assert "当前事实、历史事实、未知项、第一批具体修改" in text
        assert "测试" in text
        assert "清理" in text


def test_prompts_bind_to_the_correct_stable_launchers_and_ports() -> None:
    expected = {
        "candidate": ("open_candidate_workspace.ps1", "4328"),
    }
    for product, (launcher, port) in expected.items():
        text = PROMPTS[product].read_text(encoding="utf-8")
        assert launcher in text
        assert port in text


def test_candidate_prompt_preserves_the_hard_platform_route() -> None:
    text = PROMPTS["candidate"].read_text(encoding="utf-8")
    assert "career-agent-operator/SKILL.md" in text
    assert "automationMasterSwitch=false" in text
    assert "browser:control-in-app-browser" in text
    assert "chrome:control-chrome" in text
    assert "computer-use" in text
    assert "同一外写不自动重试" in text
