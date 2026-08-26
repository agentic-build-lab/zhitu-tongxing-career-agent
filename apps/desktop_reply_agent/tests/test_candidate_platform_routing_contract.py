from __future__ import annotations

from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]


def _read(path: str) -> str:
    return (ROOT / path).read_text(encoding="utf-8")


def test_workspace_hard_routes_candidate_platforms_to_project_controller() -> None:
    contract = _read("AGENTS.md")

    assert "Candidate-platform hard routing contract" in contract
    assert "browser:control-in-app-browser" in contract
    assert "chrome:control-chrome" in contract
    assert "computer-use:computer-use" in contract
    assert "only permitted platform-control path" in contract
    assert "Do not fall back to a generic browser" in contract


def test_career_skill_repeats_the_no_generic_browser_gate() -> None:
    skill = _read(".codex/skills/career-agent-operator/SKILL.md")
    workflows = _read(
        ".codex/skills/career-agent-operator/references/workflows.md"
    )

    assert "Mandatory candidate-platform routing" in skill
    assert "Never call the generic Codex Browser" in skill
    assert "Hard platform-routing gate" in workflows
    assert "must not use the generic Browser" in workflows


def test_career_mcp_tool_contract_exposes_the_same_route() -> None:
    server = _read(
        "apps/career_agent_mcp/src/career_agent_mcp/mcp_server.py"
    )

    assert "Candidate-side BOSS and Zhaopin discovery" in server
    assert "Generic Codex Browser" in server
    assert "If the project controller is unavailable, stop platform " in server
    assert "navigation instead of falling back to generic browser control" in server
