from __future__ import annotations

import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import zipfile


SNAPSHOT_ROOTS = (
    ".github",
    "apps",
    "docs",
    "packages",
    "requirements",
    "scripts",
    "services",
)
SNAPSHOT_FILES = (
    ".env.example",
    ".gitignore",
    ".codex/skills/career-agent-operator/SKILL.md",
    "outputs/candidate_agent_product_optimization_task_book_2026_08_01.md",
)
EXCLUDED_DIRECTORY_NAMES = frozenset(
    {
        ".git",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        ".venv",
        "__pycache__",
        "browser_profile",
        "browser_profiles",
        "build",
        "coverage",
        "dist",
        "node_modules",
        "profile_data",
        "storage_state",
        "temp",
        "tmp",
        "user_data",
        "venv",
        "work",
    }
)
EXCLUDED_FILE_NAMES = frozenset({".env", ".netrc", ".npmrc", ".pypirc"})
EXCLUDED_SUFFIXES = frozenset(
    {
        ".db",
        ".key",
        ".log",
        ".p12",
        ".pem",
        ".pfx",
        ".pyc",
        ".pyo",
        ".sqlite",
        ".sqlite3",
        ".zip",
    }
)
MAX_SOURCE_FILE_BYTES = 50 * 1024 * 1024
LABEL_PATTERN = re.compile(r"^[a-z0-9]+(?:_[a-z0-9]+)*$")


def _file_sha256(path: Path) -> str:
    digest = sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _is_included(path: Path, repository_root: Path) -> bool:
    resolved_root = repository_root.resolve()
    resolved_path = path.resolve(strict=True)
    if not resolved_path.is_relative_to(resolved_root):
        return False
    relative = path.relative_to(repository_root)
    if path.is_symlink():
        return False
    if any(part in EXCLUDED_DIRECTORY_NAMES for part in relative.parts[:-1]):
        return False
    if path.name.startswith(".env.") and path.name != ".env.example":
        return False
    if path.name in EXCLUDED_FILE_NAMES:
        return False
    if path.suffix.casefold() in EXCLUDED_SUFFIXES:
        return False
    return True


def _snapshot_files(repository_root: Path) -> list[Path]:
    selected: list[Path] = []
    for relative_root in SNAPSHOT_ROOTS:
        root = repository_root / relative_root
        if not root.is_dir():
            continue
        for directory, child_directories, file_names in os.walk(
            root,
            topdown=True,
            followlinks=False,
        ):
            current = Path(directory)
            child_directories[:] = [
                name
                for name in child_directories
                if name not in EXCLUDED_DIRECTORY_NAMES
                and not (current / name).is_symlink()
                and (current / name)
                .resolve(strict=True)
                .is_relative_to(repository_root.resolve())
            ]
            selected.extend(
                path
                for name in file_names
                if (path := current / name).is_file()
                and _is_included(path, repository_root)
            )
    for relative_file in SNAPSHOT_FILES:
        path = repository_root / relative_file
        if path.is_file() and _is_included(path, repository_root):
            selected.append(path)
    unique = {path.resolve(): path for path in selected}
    return sorted(
        unique.values(),
        key=lambda value: value.relative_to(repository_root).as_posix(),
    )


def create_snapshot(repository_root: Path, *, label: str) -> dict[str, object]:
    normalized_label = label.strip().casefold()
    if not LABEL_PATTERN.fullmatch(normalized_label):
        raise ValueError("snapshot label must use lowercase snake_case")
    root = repository_root.resolve(strict=True)
    output_directory = root / "outputs" / "snapshots"
    output_directory.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    archive_name = f"candidate_agent_{normalized_label}_{timestamp}.zip"
    archive_path = output_directory / archive_name
    files = _snapshot_files(root)
    if not files:
        raise RuntimeError("candidate snapshot source set is empty")

    entries: list[dict[str, object]] = []
    for path in files:
        size = path.stat().st_size
        if size > MAX_SOURCE_FILE_BYTES:
            relative = path.relative_to(root).as_posix()
            raise RuntimeError(f"source file exceeds snapshot limit: {relative}")
        entries.append(
            {
                "path": path.relative_to(root).as_posix(),
                "bytes": size,
                "sha256": _file_sha256(path),
            }
        )

    embedded_manifest = {
        "schemaVersion": "candidate_release_snapshot_v1",
        "label": normalized_label,
        "createdAt": datetime.now(timezone.utc).isoformat(),
        "entryCount": len(entries),
        "entries": entries,
        "excluded": {
            "directories": sorted(EXCLUDED_DIRECTORY_NAMES),
            "fileNames": sorted(EXCLUDED_FILE_NAMES),
            "suffixes": sorted(EXCLUDED_SUFFIXES),
            "runtimeAndPrivateDataIncluded": False,
        },
    }
    with zipfile.ZipFile(
        archive_path,
        mode="x",
        compression=zipfile.ZIP_DEFLATED,
        compresslevel=9,
    ) as archive:
        for path in files:
            archive.write(path, path.relative_to(root).as_posix())
        archive.writestr(
            "snapshot_manifest.json",
            json.dumps(
                embedded_manifest,
                ensure_ascii=False,
                indent=2,
                sort_keys=True,
            ),
        )

    result = {
        **embedded_manifest,
        "archive": archive_name,
        "archiveBytes": archive_path.stat().st_size,
        "archiveSha256": _file_sha256(archive_path),
    }
    sidecar_path = archive_path.with_suffix(".json")
    sidecar_path.write_text(
        json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True),
        encoding="utf-8",
    )
    markdown_path = archive_path.with_suffix(".md")
    markdown_path.write_text(
        "\n".join(
            (
                f"# Candidate agent snapshot: {normalized_label}",
                "",
                f"- Archive: `{archive_name}`",
                f"- SHA-256: `{result['archiveSha256']}`",
                f"- Entries: {result['entryCount']}",
                f"- Archive bytes: {result['archiveBytes']}",
                f"- Created at: {result['createdAt']}",
                "",
                "The archive contains source, tests, migrations, documentation, and "
                "configuration examples only. Runtime databases, browser state, "
                "secrets, caches, dependencies, and build artifacts are excluded.",
                "",
            )
        ),
        encoding="utf-8",
    )
    return result


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Create a private-data-free candidate agent source snapshot."
    )
    parser.add_argument("--label", required=True)
    parser.add_argument(
        "--repository-root",
        type=Path,
        default=Path(__file__).resolve().parents[1],
    )
    args = parser.parse_args()
    result = create_snapshot(args.repository_root, label=args.label)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
