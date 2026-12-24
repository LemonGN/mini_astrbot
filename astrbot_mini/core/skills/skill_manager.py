"""用原版的目录和启停格式管理本地技能。"""

import asyncio
import json
import logging
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile

import yaml

from ..agent.tool import FunctionTool
from ..utils.path_utils import get_astrbot_data_path

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class SkillInfo:
    """技能目录名、说明、入口文件和本地启停状态。"""

    name: str
    description: str
    path: Path
    active: bool
    plugin_name: str | None = None


class SkillManager:
    """管理本地和插件随附的 SKILL.md。"""

    def __init__(self, data_path: Path | None = None) -> None:
        self.data_path = (data_path or get_astrbot_data_path()).resolve()
        self.config_path = self.data_path / "skills.json"

    def _load_config(self) -> dict:
        """读取与原版相同的 skills/name/active 配置结构。"""
        try:
            config = json.loads(self.config_path.read_text(encoding="utf-8-sig"))
        except FileNotFoundError:
            return {"skills": {}}
        if not isinstance(config, dict) or not isinstance(config.get("skills"), dict):
            raise ValueError("skills.json 中的 skills 必须是对象。")
        return config

    def list_skills(self, *, active_only: bool = False) -> list[SkillInfo]:
        """扫描技能目录，同名时优先使用本地技能。

        Args:
            active_only: 只返回已启用的技能。

        Returns:
            按名称发现的技能及其元数据。
        """
        config = self._load_config()["skills"]
        local_root = self.data_path / "skills"
        plugins_root = self.data_path / "plugins"
        entries = [(None, entry) for entry in sorted(local_root.glob("*/SKILL.md"))]
        for plugin in sorted(plugins_root.glob("*")):
            if not (plugin / "main.py").is_file():
                continue
            root = plugin / "skills"
            direct = root / "SKILL.md"
            if direct.is_file():
                entries.append((plugin.name, direct))
            entries.extend(
                (plugin.name, path) for path in sorted(root.glob("*/SKILL.md"))
            )

        skills: dict[str, SkillInfo] = {}
        for plugin_name, entry in entries:
            name = entry.parent.name
            root = (
                local_root
                if plugin_name is None
                else plugins_root / plugin_name / "skills"
            )
            if plugin_name is not None and entry.parent == root:
                name = plugin_name
            if name in skills:
                continue
            settings = config.get(name, {})
            active = (
                not isinstance(settings, dict) or settings.get("active") is not False
            )
            try:
                path = entry.resolve(strict=True)
                # 工具只能读取目录内发现的入口文件，不能利用链接读取其他文件。
                if path != entry or not path.is_file():
                    continue
                with path.open(encoding="utf-8-sig") as file:
                    if file.readline().strip() != "---":
                        raise ValueError("缺少 YAML 文件头。")
                    header = []
                    for line in file:
                        if line.strip() == "---":
                            break
                        header.append(line)
                    else:
                        raise ValueError("YAML 文件头缺少结束标记。")
                metadata = yaml.safe_load("".join(header))
                description = (
                    metadata.get("description") if isinstance(metadata, dict) else None
                )
                if not isinstance(description, str) or not description.strip():
                    raise ValueError("缺少技能描述 description。")
            except (OSError, ValueError, RuntimeError, yaml.YAMLError) as exc:
                logger.warning("跳过无法读取的技能 %s：%s", entry, exc)
                continue
            skills[name] = SkillInfo(
                name, " ".join(description.split()), path, active, plugin_name
            )
        return [skill for skill in skills.values() if skill.active or not active_only]

    def set_skill_active(self, name: str, active: bool) -> None:
        """将一个已发现技能的启停状态写入本地配置。

        Args:
            name: 技能名称。
            active: 是否启用。

        Raises:
            ValueError: 找不到该技能或配置文件格式无效。
        """
        if not any(skill.name == name for skill in self.list_skills()):
            raise ValueError(f"找不到技能：{name}")
        config = self._load_config()
        config["skills"][name] = {"active": active}
        # 写完临时文件再替换，让同时读取配置的 Agent 只能看到完整的 JSON。
        temp_path = None
        try:
            with NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=self.data_path, delete=False
            ) as file:
                temp_path = Path(file.name)
                json.dump(config, file, ensure_ascii=False, indent=2)
                file.write("\n")
            temp_path.replace(self.config_path)
        finally:
            if temp_path is not None:
                temp_path.unlink(missing_ok=True)


def build_skills_prompt(skills: list[SkillInfo]) -> str:
    """只向模型提供技能名称、说明和读取方式。"""
    catalog = {skill.name: skill.description for skill in skills}
    return (
        "## 可用技能\n"
        f"{json.dumps(catalog, ensure_ascii=False)}\n"
        "当任务匹配技能说明或用户点名某技能时，先调用 read_skill 读取该技能的完整说明，"
        "再依据说明和本轮可用的工具完成任务。"
    )


def build_read_skill_tool(skills: list[SkillInfo]) -> FunctionTool:
    """创建一个只读本轮已启用技能入口的模型工具。"""
    available = {skill.name: skill.path for skill in skills}

    async def read_skill(name: str) -> str:
        path = available.get(name) if isinstance(name, str) else None

        def read() -> str:
            if path is None or path.resolve(strict=True) != path:
                raise ValueError("该技能当前不可用。")
            return path.read_text(encoding="utf-8-sig")

        return await asyncio.to_thread(read)

    return FunctionTool(
        name="read_skill",
        description="按名称读取一个已启用技能的完整 SKILL.md。",
        parameters={
            "type": "object",
            "properties": {"name": {"type": "string", "enum": list(available)}},
            "required": ["name"],
            "additionalProperties": False,
        },
        handler=read_skill,
    )
