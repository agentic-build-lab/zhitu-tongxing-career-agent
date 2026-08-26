from __future__ import annotations

import argparse
from pathlib import Path
import re


NAME_PATTERN = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
LINK_PATTERN = re.compile(r"\[[^\]]+\]\(([^)]+)\)")


def validate_skill(skill_path: Path) -> list[str]:
    skill_path = skill_path.resolve()
    errors: list[str] = []
    if not skill_path.is_file():
        return [f"SKILL.md 不存在：{skill_path}"]
    text = skill_path.read_text(encoding="utf-8")
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return ["SKILL.md 必须以 YAML frontmatter 分隔符 --- 开始"]
    try:
        closing_index = next(
            index for index, line in enumerate(lines[1:], start=1) if line.strip() == "---"
        )
    except StopIteration:
        return ["SKILL.md 缺少 frontmatter 结束分隔符 ---"]

    metadata: dict[str, str] = {}
    for line in lines[1:closing_index]:
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if ":" not in line:
            errors.append(f"frontmatter 行缺少冒号：{line}")
            continue
        key, value = line.split(":", 1)
        metadata[key.strip()] = value.strip().strip("\"'")

    name = metadata.get("name", "")
    description = metadata.get("description", "")
    if not NAME_PATTERN.fullmatch(name):
        errors.append("name 必须使用小写字母、数字和单个连字符")
    if name and name != skill_path.parent.name:
        errors.append(
            f"name 必须与目录名一致：frontmatter={name!r}，目录={skill_path.parent.name!r}"
        )
    if not 20 <= len(description) <= 1024:
        errors.append("description 长度必须在 20 到 1024 字符之间")
    if not any(line.startswith("# ") for line in lines[closing_index + 1 :]):
        errors.append("SKILL.md 正文必须包含一级标题")

    for target in LINK_PATTERN.findall(text):
        normalized = target.strip().split("#", 1)[0]
        if not normalized or normalized.startswith(("http://", "https://", "mailto:")):
            continue
        linked_path = (skill_path.parent / normalized).resolve()
        if not linked_path.exists():
            errors.append(f"本地链接目标不存在：{target}")
    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description="使用标准库校验本地 Codex skill。")
    parser.add_argument("skill", type=Path, help="SKILL.md 路径")
    args = parser.parse_args()
    errors = validate_skill(args.skill)
    if errors:
        for error in errors:
            print(f"[失败] {error}")
        return 1
    print(f"[通过] Codex skill 校验通过：{args.skill.resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
