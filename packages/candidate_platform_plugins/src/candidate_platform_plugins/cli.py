from __future__ import annotations

from pathlib import Path
import argparse
import json

from .registry import PlatformPluginRegistry


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="候选人端招聘平台插件")
    parser.add_argument("--community-directory", type=Path)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list", help="列出可用插件")
    validate = commands.add_parser("validate", help="只校验一个插件文件")
    validate.add_argument("plugin_file", type=Path)
    import_command = commands.add_parser("import", help="校验并导入第三方插件")
    import_command.add_argument("plugin_file", type=Path)
    toggle = commands.add_parser("set-enabled", help="启用或停用插件")
    toggle.add_argument("name")
    toggle.add_argument("enabled", choices=("true", "false"))
    return parser


def main() -> int:
    args = build_parser().parse_args()
    registry = PlatformPluginRegistry(community_directory=args.community_directory)
    if args.command == "list":
        payload = {
            "plugins": [plugin.public_payload() for plugin in registry.get_all()],
            "warnings": list(registry.warnings),
        }
    elif args.command == "validate":
        payload = registry.validate_file(args.plugin_file).public_payload()
    elif args.command == "import":
        payload = registry.import_plugin(args.plugin_file).public_payload()
    else:
        payload = registry.set_enabled(
            args.name,
            args.enabled == "true",
        ).public_payload()
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
