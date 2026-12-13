"""独立保存插件配置，与 Mini 的运行配置分开。"""
# 【第三次调整】新增文件：加载配置默认值、合并保存值，并提供字典访问与 save_config()。

import json
from copy import deepcopy
from pathlib import Path


class AstrBotConfig(dict):  # 继承了dict， 该类的对象可以和字典一样直接中括号使用
    """提供插件使用的字典访问方式和 save_config() 保存接口。"""

    # 继承 dict，所以插件可以直接用 config["配置名"] 读取和修改配置值。
    def __init__(self, schema: dict, config_path: Path):
        """加载默认值，并用已保存的插件配置覆盖对应字段。

        Args:
            schema: _conf_schema.json 中的配置结构。
            config_path: Mini 的 data/config 目录下的 JSON 文件。

        Raises:
            ValueError: 已保存的配置不是 JSON 对象。
        """
        # 1. 先准备一个空字典，并记住配置文件要保存到哪里。
        # 2. 根据 schema 填入默认值，遇到嵌套对象就继续处理里面的字段。
        # 3. 如果用户之前保存过配置，就读取文件，用保存值覆盖对应的默认值。
        super().__init__()
        self.config_path = config_path
        # pending 是待办列表，每项保存“要填入的目标字典”和“要读取的配置结构”。
        # target 引用当前配置或它里面的嵌套字典，往 target 写值就是在填充配置。
        pending = [(self, schema)]
        while pending:  # 递归地提取默认值
            target, items = pending.pop()
            for key, item in items.items():
                if item.get("type") == "object":
                    # 如果字段是对象：先建立子字典，再把它内部的字段加入待办列表。
                    target[key] = {}
                    pending.append((target[key], item.get("items", {})))
                elif "default" in item:
                    # 如果普通字段定义了默认值：将默认值复制到目标字典。
                    # 深拷贝让不同配置实例各用各的列表、字典，避免修改时互相影响。
                    target[key] = deepcopy(item["default"])
        if config_path.is_file():
            # 配置文件存在才读取；如果没有文件，前面填好的默认值就是最终配置。
            saved = json.loads(config_path.read_text(encoding="utf-8"))
            if not isinstance(saved, dict):
                raise ValueError("Plugin configuration must be a JSON object.")
            # 这一轮待办项保存“要更新的目标字典”和“从文件读出的配置值”。
            pending = [(self, saved)]
            while pending:  # 递归地更新
                target, values = pending.pop()
                for key, value in values.items():
                    if isinstance(value, dict) and isinstance(target.get(key), dict):
                        # 两边都是字典：继续合并里面的字段，不直接替换整个字典。
                        # 这样文件里没有保存的字段，仍然保留前面填好的默认值。
                        pending.append((target[key], value))
                    else:
                        # 其他情况：把文件里的值写进去，新增字段或覆盖原来的值。
                        target[key] = value

    def save_config(self) -> None:
        """保存当前配置，通过原子替换更新目标文件。"""
        # 白话伪代码：
        # 1. 确保保存目录存在；不存在就连同缺少的上级目录一起创建。
        # 2. 把当前配置字典转成 JSON，用 UTF-8 写入同目录下的临时文件。
        # 3. 等临时文件写完，再用它替换正式配置文件。
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.config_path.with_suffix(".json.tmp")
        temporary.write_text(
            json.dumps(self, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        temporary.replace(self.config_path)
