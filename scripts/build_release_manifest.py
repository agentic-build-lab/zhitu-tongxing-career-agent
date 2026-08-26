#!/usr/bin/env python3
"""Create release metadata for verified local desktop artifacts."""

from __future__ import annotations

import argparse
import hashlib
import json
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path


@dataclass(frozen=True)
class ArtifactRecord:
    name: str
    path: str
    bytes: int
    sha256: str


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest().upper()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--product-name", required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--platform", required=True)
    parser.add_argument("--artifact", action="append", required=True)
    parser.add_argument("--channel", default="unpublished")
    parser.add_argument("--output-dir", default="outputs/desktop_software_release")
    parser.add_argument("--release-mode", default="simulation_only")
    parser.add_argument("--signing-status", default="unsigned")
    parser.add_argument("--native-smoke-test", default="not_run")
    parser.add_argument("--installer-status", default="not_built")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    artifact_paths = [Path(value).expanduser().resolve() for value in args.artifact]
    missing = [str(path) for path in artifact_paths if not path.is_file()]
    if missing:
        raise SystemExit("Missing artifact(s): " + ", ".join(missing))
    records = [
        ArtifactRecord(
            name=path.name,
            path=str(path),
            bytes=path.stat().st_size,
            sha256=sha256_file(path),
        )
        for path in artifact_paths
    ]
    manifest = {
        "schema_version": 1,
        "product_name": args.product_name,
        "version": args.version,
        "platform": args.platform,
        "channel": args.channel,
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "artifacts": [asdict(record) for record in records],
        "verification": {
            "release_mode": args.release_mode,
            "signing_status": args.signing_status,
            "native_smoke_test": args.native_smoke_test,
            "installer_status": args.installer_status,
            "public_url": None,
        },
    }
    output_dir = Path(args.output_dir).expanduser().resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / "release_manifest.json"
    markdown_path = output_dir / "release_manifest.md"
    json_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    lines = [
        f"# {args.product_name} {args.version} 发布清单",
        "",
        f"- 平台：{args.platform}",
        f"- 渠道：{args.channel}",
        f"- 生成时间：{manifest['generated_at_utc']}",
        f"- 运行模式：{args.release_mode}",
        f"- 签名：{args.signing_status}",
        f"- 原生自检：{args.native_smoke_test}",
        f"- 安装验证：{args.installer_status}",
        "",
        "## 产物",
        "",
    ]
    for record in records:
        lines.extend(
            [
                f"### {record.name}",
                "",
                f"- 大小：{record.bytes} bytes",
                f"- SHA-256：`{record.sha256}`",
                f"- 本地路径：`{record.path}`",
                "",
            ]
        )
    lines.extend(
        [
            "## 仍需人工完成",
            "",
            "- 发布后公共链接（当前未发布）。",
            "",
        ]
    )
    markdown_path.write_text("\n".join(lines), encoding="utf-8")
    print(json_path)
    print(markdown_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
