from __future__ import annotations

from pathlib import Path

FRONTEND = Path(__file__).resolve().parents[1] / "web_frontend" / "src"
API = (FRONTEND / "candidate_automation_observability_api.ts").read_text(
    encoding="utf-8"
)
COMPONENT = (
    FRONTEND / "components" / "candidate_automation_observability.tsx"
).read_text(encoding="utf-8")
CENTER = (
    FRONTEND / "components" / "candidate_platform_capability_center.tsx"
).read_text(encoding="utf-8")


def test_observability_panel_uses_only_local_read_endpoints() -> None:
    assert 'getData("/api/candidate-conversion/workspace"' in API
    assert 'getData("/api/candidate-automation/pipelines"' in API
    assert 'getData("/api/candidate-automation/gold-path"' in API
    assert 'method: "GET"' in API
    assert "payload.externalWrite !== false" in API


def test_panel_distinguishes_historical_attribution_and_live_acceptance() -> None:
    assert "历史版本归因不完整" in COMPONENT
    assert "旧数据不猜测补齐" in COMPONENT
    assert "真实平台链路尚未通过" in COMPONENT
    assert "workspace.goldPath.localFixture.tracePassed" in COMPONENT
    assert "<CandidateAutomationObservability live={live}" in CENTER
