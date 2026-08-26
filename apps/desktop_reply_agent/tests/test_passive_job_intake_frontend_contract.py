from __future__ import annotations

from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
FRONTEND = ROOT / "web_frontend" / "src"
API = FRONTEND / "passive_job_intake_api.ts"
COMPONENT = FRONTEND / "components" / "passive_job_intake_panel.tsx"
SAFETY_CENTER = FRONTEND / "components" / "boss_safety_center.tsx"


def _source(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_passive_job_api_has_local_write_contract_and_no_fetch_url_field() -> None:
    source = _source(API)

    assert '"passive_job_intake_v1"' in source
    assert '"/api/passive-job-intake/jobs"' in source
    assert 'method: "POST"' in source
    assert 'credentials: "same-origin"' in source
    assert "networkAccessPerformed: false" in source
    assert "bossNavigationPerformed: false" in source
    assert "startBossLoginSession" not in source
    assert "zhipin.com" not in source


def test_passive_job_form_states_that_urls_are_stored_not_opened() -> None:
    source = _source(COMPONENT)

    for text in (
        "被动岗位证据入口",
        "链接只保存为证据，不会被服务端打开",
        "截图 OCR 文本",
        "岗位说明 / 截图识别文本（至少 80 字）",
        "不访问 BOSS、不投递、不发消息",
        "外部写入：否 · 网络访问：否 · BOSS 导航：否",
    ):
        assert text in source
    assert "window.open" not in source
    assert "location.href" not in source


def test_passive_job_form_is_mounted_inside_safety_center() -> None:
    source = _source(SAFETY_CENTER)

    assert 'import { PassiveJobIntakePanel } from "./passive_job_intake_panel";' in source
    assert "<PassiveJobIntakePanel notify={notify} />" in source
