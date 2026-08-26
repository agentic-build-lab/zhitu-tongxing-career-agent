from __future__ import annotations

import re
from pathlib import Path


FRONTEND_SOURCE = Path(__file__).resolve().parents[1] / "web_frontend" / "src"
STYLES = (FRONTEND_SOURCE / "styles.css").read_text(encoding="utf-8")
ALL_STYLES = "\n".join(
    path.read_text(encoding="utf-8")
    for path in sorted(FRONTEND_SOURCE.rglob("*.css"))
)
APP = (FRONTEND_SOURCE / "app.tsx").read_text(encoding="utf-8")
DENSITY_CONTROL = (
    FRONTEND_SOURCE / "components" / "workspace_density_control.tsx"
).read_text(encoding="utf-8")
SCORECARD = (
    FRONTEND_SOURCE / "components" / "opportunity_scorecard.tsx"
).read_text(encoding="utf-8")
OPPORTUNITY_DRAWER = (
    FRONTEND_SOURCE
    / "components"
    / "candidate_opportunity_detail_drawer.tsx"
).read_text(encoding="utf-8")
DOCUMENT_VAULT = (
    FRONTEND_SOURCE / "components" / "candidate_document_vault.tsx"
).read_text(encoding="utf-8")


def _explicit_font_sizes(css: str) -> list[float]:
    declarations = re.findall(r"font-size\s*:\s*([0-9]+(?:\.[0-9]+)?)px", css)
    shorthand = re.findall(r"font\s*:\s*([0-9]+(?:\.[0-9]+)?)px(?:/|\s)", css)
    rem_declarations = re.findall(
        r"font-size\s*:\s*([0-9]+(?:\.[0-9]+)?)rem",
        css,
    )
    rem_shorthand = re.findall(
        r"font\s*:\s*([0-9]+(?:\.[0-9]+)?)rem(?:/|\s)",
        css,
    )
    return [
        *[float(value) for value in [*declarations, *shorthand]],
        *[float(value) * 16 for value in [*rem_declarations, *rem_shorthand]],
    ]


def test_font_tokens_and_actual_declarations_keep_readability_floor() -> None:
    assert "--font-body: 14px" in STYLES
    assert "--font-key: 13px" in STYLES
    assert "--font-support: 12px" in STYLES
    assert "--font-caption: 11px" in STYLES

    explicit_sizes = _explicit_font_sizes(ALL_STYLES)
    assert explicit_sizes
    assert min(explicit_sizes) >= 11
    assert STYLES.count("var(--font-") >= 100
    assert ".app-main .page p" in STYLES
    assert ".app-main .page td" in STYLES


def test_density_is_device_local_and_updates_the_root_attribute() -> None:
    assert 'WORKSPACE_DENSITY_STORAGE_KEY = "candidate_web_density"' in DENSITY_CONTROL
    assert "window.localStorage.getItem" in DENSITY_CONTROL
    assert "window.localStorage.setItem" in DENSITY_CONTROL
    assert "document.documentElement.dataset.density = density" in DENSITY_CONTROL
    assert 'aria-label="界面显示密度"' in DENSITY_CONTROL
    assert "aria-pressed={density === value}" in DENSITY_CONTROL
    assert "<WorkspaceDensityControl density={density} onChange={setDensity} />" in APP
    assert ':root[data-density="compact"]' in STYLES


def test_keyboard_focus_and_native_disclosures_are_present() -> None:
    assert ":focus-visible" in STYLES
    assert "outline: 3px solid" in STYLES
    assert "的偏好判断依据" in APP
    assert "的投递策略依据" in APP
    assert APP.count(">查看依据</button>") >= 2
    assert 'role="dialog"' in OPPORTUNITY_DRAWER
    assert 'aria-modal="true"' in OPPORTUNITY_DRAWER
    assert 'event.key === "Escape"' in OPPORTUNITY_DRAWER
    assert "closeRef.current?.focus()" in OPPORTUNITY_DRAWER
    assert "previouslyFocused?.focus()" in OPPORTUNITY_DRAWER
    assert '<details className="learning-task-details">' in APP
    assert "<summary>展开学习步骤与验收标准</summary>" in APP
    assert 'aria-expanded={expanded}' in DOCUMENT_VAULT
    assert 'aria-controls="candidate-document-vault-content"' in DOCUMENT_VAULT
    assert '<details className="document-analysis-details">' in DOCUMENT_VAULT
    assert '<details className="scorecard-method">' in SCORECARD


def test_responsive_contract_removes_fixed_body_width_and_condenses_tables() -> None:
    assert not re.search(r"body\s*\{[^}]*min-width\s*:\s*(?:1000|1180)px", STYLES)
    assert "html { min-width: 0; }" in STYLES
    assert "body { margin: 0; min-width: 0;" in STYLES
    assert "@media (max-width: 1600px)" in STYLES
    assert "@media (max-width: 1180px)" in STYLES
    assert "@media (max-width: 760px)" in STYLES
    assert ".opportunity-detail-drawer { width: 100vw; }" in STYLES
    assert ".table-panel td:not(:first-child)" in STYLES
    assert "grid-template-columns: 88px minmax(0, 1fr)" in STYLES
