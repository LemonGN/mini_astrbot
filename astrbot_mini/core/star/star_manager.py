"""发现插件、绑定声明，并统一管理插件的异步资源。"""

import inspect
import json
import logging
from copy import copy
from importlib import import_module
from pathlib import Path
from typing import Any

import yaml

from ..agent.tool import FunctionTool
from ..utils.path_utils import get_astrbot_data_path
from .base import Star
from .config import AstrBotConfig
from .context import Context
from .filter import CommandFilter, CommandGroupFilter
from .star_handler import EventType, StarHandlerMetadata

logger = logging.getLogger(__name__)


class PluginManager:
    """管理插件实例与声明，将其与单条消息的执行过程分开。"""

    def __init__(self, context: Context):
        """创建当前管理器独立持有的注册表。

        Args:
            context: 与已加载插件共享的框架服务。
        """
        self.context = context
        self.star_handlers: list[StarHandlerMetadata] = []
        self.handlers: dict = {}
        self.plugins: list[Star] = []
        # 【第三次调整】增加指令组声明与插件工具注册表，原有实例和处理器索引继续保留。
        self.command_groups: list[CommandGroupFilter] = []
        self.llm_tools: list[FunctionTool] = []

    async def reload(self) -> None:
        """重建插件实例，完成初始化后提供已绑定的处理器。

        模块仍使用导入缓存；修改插件源码后需要重启程序。
        初始化失败时中止启动，并释放已经创建的部分资源。

        Raises:
            RuntimeError: 未找到插件入口类，或出现重复的命令注册。
            TypeError: 事件处理器不是异步函数。
            ValueError: 插件元数据或配置格式无效。
        """
        await self.terminate()
        modules: list[tuple[str, Path | None]] = [
            ("astrbot_mini.builtin_stars.astrbot.main", None),
            ("astrbot_mini.builtin_stars.builtin_commands.main", None),
        ]
        plugin_root = get_astrbot_data_path() / "plugins"
        # 扫描插件文件夹， <路径字符串,路径>添加到modules
        if plugin_root.is_dir():
            modules.extend(
                (f"data.plugins.{directory.name}.main", directory)
                for directory in sorted(plugin_root.iterdir())
                if directory.is_dir()
                and directory.name.isidentifier()
                and (directory / "main.py").is_file()
            )
        try:
            for module_name, directory in modules:  # 对每个插件
                module = import_module(module_name)
                classes = {
                    # 对于一个插件文件夹， 构建具体插件类的集合
                    value
                    for value in vars(module).values()
                    if isinstance(value, type)
                    and issubclass(value, Star)
                    and value is not Star
                    and value.__module__ == module_name
                }
                if not classes:
                    raise RuntimeError(f"No Star subclass found in {module_name}.")
                if len(classes) != 1:  # 每个插件里要求一个插件类
                    raise RuntimeError(f"Expected one Star subclass in {module_name}.")
                plugin_type = classes.pop()  # 已确定的唯一的插件具体类
                # 【第三次调整】新增元数据文件与插件配置加载；JSON 结构文件本身不插入注释，保持标准格式。
                metadata = dict(
                    plugin_type.plugin_metadata
                )  # 插件类属性， Star上唯一一个类属性
                config = None
                if directory is not None:
                    for filename in ("metadata.yaml", "metadata.yml"):
                        # yml 放插件元数据, json 放插件参数（配置）
                        metadata_path = directory / filename
                        if metadata_path.is_file():
                            values = yaml.safe_load(
                                metadata_path.read_text(encoding="utf-8")
                            )
                            if not isinstance(values, dict):
                                raise ValueError(
                                    f"Invalid plugin metadata: {metadata_path}"
                                )
                            # 要求读取出来的配置信息必须是字典
                            # 用配置文件里的信息更新类属性定义的哪些信息
                            # 只读取yaml/yml文件
                            metadata.update(values)
                            break
                    schema_path = directory / "_conf_schema.json"
                    if schema_path.is_file():
                        config = AstrBotConfig(  # 加载schema的默认值，以及读取配置文件（有的话）
                            json.loads(schema_path.read_text(encoding="utf-8")),
                            get_astrbot_data_path()
                            / "config"
                            / f"{directory.name}_config.json",
                        )
                # 构造函数声明 config 时按名称传入配置；旧插件
                # 若只接收 context，则继续沿用原来的构造方式。
                # 【第三次调整】按构造函数签名注入 config，继续支持只接收 context 的已有插件。
                # 实例化了
                if "config" in inspect.signature(plugin_type).parameters:
                    plugin = plugin_type(self.context, config=config)
                else:
                    plugin = plugin_type(self.context)
                plugin.plugin_metadata = metadata
                self.plugins.append(plugin)
                # 先登记处理器，再执行 initialize，使初始化代码能查询自身的
                # 声明信息；启动完成前不会开始处理输入消息。
                # 【第三次调整】扫描继承链，保留继承声明，并允许子类覆盖同名方法。
                members = {}
                for base in reversed(plugin_type.__mro__):
                    members.update(vars(base))
                for name in members:  # 生成handler
                    # 此时成员类型尚未确定，可能是绑定方法、指令组声明或普通属性。
                    declaration: Any = getattr(plugin, name)
                    # 【第三次调整】收集插件工具和指令组；工具名冲突时中止加载并清理资源。
                    tool_name = getattr(declaration, "llm_tool_name", None)
                    if isinstance(tool_name, str):
                        if tool_name in {
                            "calculate",
                            "get_group_message_history",
                        } or any(tool.name == tool_name for tool in self.llm_tools):
                            raise RuntimeError(f"Duplicate tool: {tool_name}")
                        self.llm_tools.append(
                            FunctionTool.from_handler(tool_name, declaration)
                        )
                    if isinstance(declaration, CommandGroupFilter):
                        self.command_groups.append(declaration)
                        continue
                    event_type = getattr(declaration, "event_type", None)
                    if not isinstance(event_type, EventType):
                        continue  # 说明不是框架事件处理器
                    if event_type is not EventType.AdapterMessageEvent:
                        if not inspect.iscoroutinefunction(declaration):
                            raise TypeError("Plugin hooks must be coroutines.")
                        # 只有消息处理器才允许是异步生成器， 这种插件方法用于处理收到的消息
                    elif not (
                        inspect.iscoroutinefunction(declaration)
                        or inspect.isasyncgenfunction(declaration)
                    ):
                        raise TypeError("Message handlers must be asynchronous.")
                    filters = [
                        copy(item) for item in getattr(declaration, "event_filters", [])
                    ]
                    for condition in list(filters):
                        if isinstance(condition, CommandFilter):
                            # 【第三次调整】绑定命令方法、传递父组条件，并登记完整命令路径及别名。
                            condition.handler = declaration
                            parent = condition.parent
                            while parent is not None:
                                filters.extend(
                                    copy(item) for item in parent.event_filters
                                )
                                parent = parent.parent
                            for command_name in condition.get_complete_command_names():
                                if command_name in self.handlers:
                                    raise RuntimeError(
                                        f"Duplicate command: /{command_name}"
                                    )
                                self.handlers[command_name] = declaration
                    self.star_handlers.append(
                        StarHandlerMetadata(
                            declaration,  # 这个就是 handler
                            filters,
                            name,
                            event_type,
                            dict(getattr(declaration, "extras_configs", {})),
                        )
                    )
                # 【第三次调整】先绑定本插件的声明再等待初始化，全部加载完成后才接收消息。
                await plugin.initialize()
                logger.info(
                    "[plugin] Loaded %s", metadata.get("name", plugin_type.__name__)
                )
            # 对每个插件（for循环关闭）
            # 【第三次调整】按 priority 从高到低安排处理器与钩子，随后发布命令列表。
            self.star_handlers.sort(  # 对所有的StarHandlerMetadata根据handler.extraconfigs[priority]排序
                key=lambda item: item.extras_configs.get("priority", 0), reverse=True
            )
            self.context.commands[:] = sorted(self.handlers)
            logger.info("[plugin] Registered commands: %s", ", ".join(self.handlers))
        except BaseException:
            await self.terminate()
            raise

    # 【第三次调整】新增统一协程钩子分发，隔离普通异常并尊重停止传播标志
    """注意： 事件处理器（第一个钩子那里）不能使用call_event， 因为
    事件处理会改变事件流(增加分支什么的)，而这个call_event只是修饰作用， 不改变事件流(除非stop)，
    call_event() 用await来执行"""

    async def call_event(self, event_type: EventType, *args) -> None:
        """按顺序执行协程钩子，隔离普通插件异常。

        Args:
            event_type: 框架分发该处理器的事件时机。
            *args: 钩子的调用参数；消息钩子的第一个参数为 event。
        """
        for metadata in self.star_handlers:  # 这里就体现刚刚排序的作用了
            if metadata.event_type is not event_type:
                continue
            try:
                await metadata.handler(*args)
                # 这里的参数目前有四种情况
                # 第一种是刚初始化成功的钩子， 只有eventtype
                # 第二种是请求之前， 带有event 和 request
                # 第三种是得到回复后， 带有event 和 response
                # 第四种是其他情况， 只有一个event
            except Exception:
                logger.exception("[plugin] Hook %s failed.", metadata.handler_full_name)
            if args and hasattr(args[0], "is_stopped") and args[0].is_stopped():
                break  # 即使停止

    async def terminate(self) -> None:
        """按加载顺序的逆序释放插件，并清空所有注册表。"""
        for plugin in reversed(self.plugins):
            try:
                await plugin.terminate()
            except Exception:
                logger.exception(
                    "[plugin] Termination failed for %s.", type(plugin).__name__
                )
        self.plugins.clear()
        self.star_handlers.clear()
        self.handlers.clear()
        # 【第三次调整】销毁时同步清空新增的指令组和工具注册表，避免保留旧绑定。
        self.command_groups.clear()
        self.llm_tools.clear()
        self.context.commands.clear()


"""
reload():

    等待卸载已有插件：
        调用旧插件的 terminate()
        清空插件列表、处理器列表、命令字典、工具列表等

    准备“要加载的模块列表”：
        Load the built-in message observers and command plugin first.

        扫描 data/plugins 下的子目录：
            如果它是目录
            而且目录名可以作为 Python 模块名
            而且里面存在 main.py：
                将这个插件的模块名和目录路径加入列表

    尝试：

        逐个加载列表中的插件模块：

            导入模块
            导入过程中，装饰器会把声明信息挂到函数或类上

            在模块中寻找插件入口类：
                必须继承 Star
                不能是 Star 本身
                必须是这个模块自己定义的类

            如果找到的入口类不是恰好一个：
                报错

            读取入口类上已有的插件元数据
            暂时将 config 设为 None

            如果这个插件有对应目录：
                如果有 metadata.yaml 或 metadata.yml：
                    读取文件
                    检查内容是不是字典
                    用文件内容补充或覆盖已有元数据

                如果有 _conf_schema.json：
                    根据配置结构和配置文件路径创建 config

            检查插件构造函数：
                如果接收 config：
                    创建插件实例，传入 context 和 config
                否则：
                    创建插件实例，只传入 context

            将最终元数据保存到插件实例
            将实例加入 plugins 列表

            收集插件类及其父类的成员：
                从父类往子类收集
                子类同名成员覆盖父类成员

            逐个检查这些成员：

                从插件实例上取出这个成员
                如果是方法，此时得到的是绑定到插件实例的方法

                如果成员带有 llm_tool_name：
                    检查工具名是否与其他工具重复
                    检查是否占用了内置工具名 calculate
                    如果重复就报错

                    使用 FunctionTool.from_handler() 创建工具定义
                    加入 llm_tools 列表

                如果成员是指令组声明：
                    加入 command_groups 列表
                    继续检查下一个成员
                    不把组本身登记成普通处理器

                读取成员的 event_type

                如果没有有效的 event_type：
                    说明它没有声明为框架事件处理器
                    继续检查下一个成员

                检查成员能否被框架异步执行：
                    消息处理器：允许协程或异步生成器
                    其他钩子：必须是协程
                    不符合就报错

                复制成员上登记的 event_filters

                逐个检查复制出来的过滤器：

                    如果是 CommandFilter：
                        将当前绑定方法赋给 condition.handler

                        将父指令组、祖先指令组的过滤条件也加进来

                        展开命令的完整名称和别名：
                            如果完整命令名已经被注册：
                                报错
                            否则：
                                在 handlers 字典登记：
                                完整命令名 → 当前绑定方法

                创建一份 StarHandlerMetadata：
                    保存当前绑定方法
                    保存过滤器列表
                    保存方法名
                    保存事件类型
                    保存 extras_configs

                将这份元数据加入 star_handlers 列表

            当前插件的所有成员登记完成

            等待执行当前插件的 initialize()
            记录插件加载成功

        所有插件加载完成

        按 priority 从高到低排列 star_handlers
        没有设置 priority 的按 0 处理

        将命令名排序后写入共享 context.commands
        记录已注册的命令列表

    如果上述加载过程出现错误或被取消：
        等待卸载本轮已经创建的插件
        清空本轮登记的信息
        把原来的异常继续向外抛出
        """
