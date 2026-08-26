from __future__ import annotations

import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def _manifest() -> dict[str, object]:
    return json.loads(
        (ROOT / "config" / "product_boundaries.json").read_text(encoding="utf-8")
    )


def test_candidate_has_one_stable_launcher_port_and_data_root() -> None:
    product = _manifest()["product"]
    assert product["productId"] == "candidate_workspace"
    assert product["loopbackPort"] == 4328
    assert product["runtimeDataRoot"] == "D:/ChatGPT/candidate_system_data"
    assert (ROOT / product["stableLauncher"]).is_file()
    assert (ROOT / product["legacyLauncher"]).is_file()


def test_legacy_launcher_only_forwards_to_candidate_product() -> None:
    product = _manifest()["product"]
    legacy_source = (ROOT / product["legacyLauncher"]).read_text(encoding="utf-8")
    assert Path(product["stableLauncher"]).name in legacy_source
    assert "open_recruiter_workspace.ps1" not in legacy_source
    assert "open_customer_service_workspace.ps1" not in legacy_source


def test_candidate_boundary_forbids_other_product_roots() -> None:
    manifest = _manifest()
    assert manifest["repositoryStrategy"] == "standalone_product_workspace"
    assert "apps/recruiter_workspace" in manifest["forbiddenProductRoots"]
    assert "apps/korean_fandom_customer_service" in manifest["forbiddenProductRoots"]


def test_cache_cleaner_cannot_target_runtime_or_user_artifacts() -> None:
    source = (
        ROOT / "scripts" / "products" / "clean_regenerable_caches.ps1"
    ).read_text(encoding="utf-8")
    assert '$allowedNames = @("__pycache__", ".pytest_cache", ".ruff_cache")' in source
    assert '-g "!work/**"' in source
    assert '-g "outputs/**"' not in source
    assert '-g "work/**"' not in source


def test_shortcut_migration_only_manages_candidate_aliases() -> None:
    source = (
        ROOT / "scripts" / "products" / "update_desktop_shortcuts.ps1"
    ).read_text(encoding="utf-8")
    assert "职途同行.lnk" in source
    assert "AI 求职者系统.lnk" not in source
    assert "AI 智能应聘工作台.lnk" not in source
    assert "AI 招聘者系统.lnk" not in source
