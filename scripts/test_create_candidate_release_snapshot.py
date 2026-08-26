from __future__ import annotations

import json
from pathlib import Path
import zipfile

import pytest

from create_candidate_release_snapshot import create_snapshot


def test_candidate_snapshot_excludes_private_runtime_and_build_files(
    tmp_path: Path,
) -> None:
    (tmp_path / "apps" / "candidate").mkdir(parents=True)
    (tmp_path / "apps" / "candidate" / "main.py").write_text(
        "print('candidate')\n",
        encoding="utf-8",
    )
    (tmp_path / "apps" / "candidate" / "node_modules").mkdir()
    (tmp_path / "apps" / "candidate" / "node_modules" / "private.js").write_text(
        "secret",
        encoding="utf-8",
    )
    (tmp_path / "apps" / "candidate" / "runtime.sqlite3").write_bytes(b"private")
    (tmp_path / "apps" / "candidate" / ".env.local").write_text(
        "API_KEY=private",
        encoding="utf-8",
    )
    (tmp_path / "apps" / "candidate" / "private.key").write_text(
        "private key",
        encoding="utf-8",
    )
    browser_profile = tmp_path / "apps" / "candidate" / "browser_profile"
    browser_profile.mkdir()
    (browser_profile / "cookies.json").write_text("private", encoding="utf-8")
    (tmp_path / "apps" / "candidate" / ".pytest_cache").mkdir()
    (tmp_path / "apps" / "candidate" / ".pytest_cache" / "state").write_text(
        "cache",
        encoding="utf-8",
    )
    (tmp_path / ".env").write_text("SECRET=value", encoding="utf-8")
    (tmp_path / ".env.example").write_text("SECRET=", encoding="utf-8")
    operator_skill = (
        tmp_path / ".codex" / "skills" / "career-agent-operator" / "SKILL.md"
    )
    operator_skill.parent.mkdir(parents=True)
    operator_skill.write_text("# operator contract\n", encoding="utf-8")
    task_book = (
        tmp_path
        / "outputs"
        / "candidate_agent_product_optimization_task_book_2026_08_01.md"
    )
    task_book.parent.mkdir(parents=True)
    task_book.write_text("# task book\n", encoding="utf-8")

    result = create_snapshot(tmp_path, label="gate_0")
    archive_path = tmp_path / "outputs" / "snapshots" / str(result["archive"])
    markdown_path = archive_path.with_suffix(".md")
    with zipfile.ZipFile(archive_path) as archive:
        names = set(archive.namelist())
        embedded = json.loads(archive.read("snapshot_manifest.json"))

    assert "apps/candidate/main.py" in names
    assert ".env.example" in names
    assert ".codex/skills/career-agent-operator/SKILL.md" in names
    assert (
        "outputs/candidate_agent_product_optimization_task_book_2026_08_01.md"
        in names
    )
    assert ".env" not in names
    assert all("node_modules" not in name for name in names)
    assert all(".pytest_cache" not in name for name in names)
    assert all("browser_profile" not in name for name in names)
    assert all(not name.endswith(".key") for name in names)
    assert all(not name.endswith(".env.local") for name in names)
    assert all(not name.endswith(".sqlite3") for name in names)
    assert embedded["excluded"]["runtimeAndPrivateDataIncluded"] is False
    assert result["archiveSha256"]
    assert str(result["archiveSha256"]) in markdown_path.read_text(encoding="utf-8")


def test_candidate_snapshot_rejects_non_snake_case_label(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="lowercase snake_case"):
        create_snapshot(tmp_path, label="Gate 0")
