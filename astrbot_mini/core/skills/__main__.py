"""通过终端列出、启用和停用技能。"""

import argparse

from .skill_manager import SkillManager


def main() -> None:
    """执行本地技能管理命令。"""
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list", help="列出发现的技能与启停状态")
    for command in ("enable", "disable"):
        commands.add_parser(command).add_argument("name", help="技能名称")
    args = parser.parse_args()
    manager = SkillManager()
    try:
        if args.command == "list":
            skills = manager.list_skills()
            if not skills:
                print("没有发现技能。请将 SKILL.md 放在 data/skills/<技能名>/ 下。")
            for skill in skills:
                status = "启用" if skill.active else "停用"
                print(f"{skill.name}\t{status}\t{skill.description}")
        else:
            active = args.command == "enable"
            manager.set_skill_active(args.name, active)
            print(f"已{'启用' if active else '停用'}技能 {args.name}。")
    except (OSError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
