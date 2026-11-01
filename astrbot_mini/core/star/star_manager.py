"""插件管理器：发现模块、实例化插件、收集处理器，并管理初始化和销毁。

【第二阶段新增】star_handlers 元数据列表；原有 handlers 字典保留为命令索引。
【第二阶段调整】通过 path_utils 定位插件目录；加载失败时立即清理已创建的插件。
阅读时区分三种对象：模块里的类、类创建的插件实例、从实例上取出的绑定方法。
"""

import inspect
import logging
from collections.abc import AsyncGenerator, Awaitable, Callable
from importlib import import_module

from ..message.message_event_result import MessageEventResult
from ..platform.astr_message_event import AstrMessageEvent
from ..provider.entities import ProviderRequest
from ..utils.path_utils import get_astrbot_data_path
from .base import Star
from .context import Context
from .star_handler import EventType, StarHandlerMetadata

logger = logging.getLogger(__name__)


class PluginManager:
    """拥有插件实例与处理器索引，不负责匹配或执行单条消息。

    Attributes:
        context: 所有插件共享的服务入口。
        star_handlers: 【第二阶段新增】绑定方法与过滤器元数据，供唤醒阶段匹配。
        handlers: 保留的命令名到绑定方法的索引。
        plugins: 按加载顺序保存的插件实例，退出时逆序清理。
    """

    def __init__(self, context: Context) -> None:
        """保存服务引用，并准备实例与索引容器。

        Args:
            context: 插件共用的会话服务和命令列表。
        """
        self.context = context
        # 【第二阶段新增】供执行链路读取的“绑定方法 + 过滤条件”；与下面的命令字典用途不同。
        self.star_handlers: list[StarHandlerMetadata] = []
        # 原有命令索引保留，方便查询与生成帮助；本阶段的消息匹配改用 star_handlers。
        self.handlers: dict[
            str,
            Callable[
                [AstrMessageEvent],
                Awaitable[None]
                | AsyncGenerator[MessageEventResult | ProviderRequest, None],
            ],
        ] = {}
        self.plugins: list[Star] = []

    async def reload(self) -> None:
        """重建插件实例和索引，等待初始化完成后才开放命令。

        Python 缓存导入过的模块，此方法不是源码热重载；修改插件后需要重启程序。
        【第二阶段调整】初始化、命令收集失败或被取消时，立即释放部分加载的实例。

        Raises:
            RuntimeError: 模块没有自己定义的 Star 子类，或不同处理器声明了重复命令。
        """
        # reload 重建的是插件实例和索引，不是源码热重载；import_module 仍使用模块缓存。
        await self.terminate()
        modules = ["astrbot_mini.builtin_stars.builtin_commands.main"]
        # 【第二阶段调整】路径工具定位 Mini 的 data，避免依赖启动时的当前工作目录。
        plugin_root = get_astrbot_data_path() / "plugins"
        if plugin_root.is_dir():
            for directory in sorted(plugin_root.iterdir()):
                if (
                    directory.is_dir()
                    # 目录名必须能作为 Python 模块名，例如 data.plugins.helloworld.main。
                    and directory.name.isidentifier()
                    and (directory / "main.py").is_file()
                ):
                    modules.append(f"data.plugins.{directory.name}.main")
        try:
            for module_name in modules:
                # 首次导入会执行类定义和装饰器，但不会执行命令方法；模块对象提供后续类发现的命名空间。
                module = import_module(module_name)
                # vars(module) 是模块命名空间；筛选“本模块自己定义的 Star 子类”，排除导入的基类和外部类。
                classes = [
                    value
                    for value in vars(module).values()
                    if isinstance(value, type)
                    and issubclass(value, Star)
                    and value is not Star
                    and value.__module__ == module_name
                ]
                if not classes:
                    raise RuntimeError(f"No Star subclass found in {module_name}.")
                for plugin_type in classes:
                    plugin = plugin_type(self.context)
                    # 先登记再 await 初始化，保证即使 initialize 中途失败，也能找到并销毁这个实例。
                    self.plugins.append(plugin)
                    await plugin.initialize()
                    metadata = getattr(plugin_type, "plugin_metadata", {})
                    logger.info(
                        "[plugin] Loaded %s", metadata.get("name", plugin_type.__name__)
                    )
                    # 扫描类上定义的方法名，再从实例取属性，才能得到 self 已绑定到该实例的方法。
                    for name in vars(plugin_type):
                        handler = getattr(plugin, name)
                        # 【第二阶段新增】只收集真正带过滤器列表的方法；initialize/terminate 等生命周期钩子不参与消息匹配。
                        filters = getattr(handler, "event_filters", None)
                        event_type = getattr(
                            handler, "event_type", EventType.AdapterMessageEvent
                        )
                        if event_type is EventType.OnLLMResponseEvent:
                            if not inspect.iscoroutinefunction(handler):
                                raise TypeError(
                                    "LLM response hooks must be coroutines."
                                )
                            filters = []
                        elif not isinstance(filters, list) or not filters:
                            continue
                        # 【第二阶段新增】同一绑定方法连同条件与名字一起保存，供匹配与调用两层分别使用。
                        self.star_handlers.append(
                            StarHandlerMetadata(
                                handler, list(filters), name, event_type
                            )
                        )
                        command_name = getattr(handler, "command_name", None)
                        if isinstance(command_name, str):
                            if command_name in self.handlers:
                                raise RuntimeError(
                                    f"Duplicate command: /{command_name}"
                                )
                            self.handlers[command_name] = handler
            # 原地替换列表内容而不是换掉列表对象，已经保存 commands 引用的插件也能看到新列表。
            self.context.commands[:] = sorted(self.handlers)
            logger.info("[plugin] Registered commands: %s", ", ".join(self.handlers))
        # 【第二阶段调整】初始化失败或被取消都立即清理部分资源，然后重新抛出；不是忽略错误继续启动。
        except BaseException:
            await self.terminate()
            raise

    async def terminate(self) -> None:
        """逆序释放插件，并清空所有索引及共享命令列表。

        单个插件的普通清理异常只记录日志，其他插件仍继续清理；重复调用不会重复销毁已移除的实例。
        """
        # 按加载相反顺序销毁；某个插件抛出普通异常时记录并继续，给其他插件清理机会。
        for plugin in reversed(self.plugins):
            try:
                await plugin.terminate()
            except Exception as exc:
                logger.error(
                    "[plugin] Termination failed for %s: %s", type(plugin).__name__, exc
                )
        self.plugins.clear()
        self.star_handlers.clear()
        self.handlers.clear()
        self.context.commands.clear()
