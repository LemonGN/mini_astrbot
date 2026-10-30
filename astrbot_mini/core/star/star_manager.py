"""发现插件模块、创建 Star 实例，并建立命令名到处理方法的映射。

启动时的主线是：扫描模块 → 导入并执行装饰器 → 创建插件 → 等待初始化
→ 收集命令方法。消息到来后的匹配和调用由流水线负责，不在这里执行。
"""

from collections.abc import AsyncGenerator, Awaitable, Callable
from importlib import import_module
from pathlib import Path

from ..message.message_event_result import MessageEventResult
from ..platform.astr_message_event import AstrMessageEvent
from .base import Star
from .context import Context


class PluginManager:
    """统一管理内置命令插件和 data/plugins 下的独立教学插件。

    Attributes:
        context: 传给所有插件的共享服务入口。
        handlers: 命令名到绑定方法的映射，供唤醒检查阶段查询。
        plugins: 已创建的插件实例，保留加载顺序以便退出时逆序销毁。
    """

    def __init__(self, context: Context) -> None:
        """保存共享上下文，准备命令索引和插件实例容器。

        Args:
            context: 每个插件实例都能使用的会话服务和命令列表。
        """
        self.context = context
        # 处理方法有两种形式：await 后返回 None，或逐次 yield 回复结果。
        # 这里只记录它们的共同调用入口，具体如何等待由 ProcessStage 判断。
        self.handlers: dict[
            str,    # 这个是使用 @command() 装饰器设置的命令字符串
            Callable[           # 这里是绑定的方法（？待学习）
                [AstrMessageEvent],
                Awaitable[None] | AsyncGenerator[MessageEventResult, None],
            ],
        ] = {}
        self.plugins: list[Star] = []

    async def reload(self) -> None:   # 其实就是构建 handlers 列表（命令<->函数 的映射）
        """重新建立插件实例和命令索引，等待插件初始化后才开放命令。

        方法名沿用 reload，但 import_module 会使用 Python 的模块缓存，
        本示例不实现源码热重载；修改插件代码后仍需重新启动程序。

        Raises:
            RuntimeError: 某个插件模块没有自己定义的 Star 子类，或命令名重复。
        """
        # 首次加载时容器为空；再次调用时先释放旧实例，防止注册信息残留。
        await self.terminate()
        # 内置插件固定加载；独立插件则必须符合 data/plugins/<名称>/main.py 布局。
        modules = ["astrbot_mini.builtin_stars.builtin_commands.main"]
        # 从当前源文件定位 mini_astrbot/data/plugins，不依赖启动时的工作目录。
        plugin_root = Path(__file__).resolve().parents[3] / "data" / "plugins"
        if plugin_root.is_dir():
            # 排序使独立插件的发现顺序固定，便于学习和复现加载过程。
            for directory in sorted(plugin_root.iterdir()):
                if (
                    directory.is_dir()
                    # 目录名要能组成合法的 Python 模块名，才加入后续导入列表。
                    and directory.name.isidentifier()
                    and (directory / "main.py").is_file()
                ):
                    modules.append(f"data.plugins.{directory.name}.main")
        for module_name in modules:
            # 首次导入会执行类定义及装饰器，但不会调用命令方法。
            module = import_module(module_name) # 获得了模块对象， 使用模块对象，可以访问模块内部的属性（函数、类、变量、子模块）
            # 只选模块自己定义的 Star 子类：排除基类，以及从别处导入的插件类。
            classes = [ # 插件类列表
                value
                for value in vars(module).values()  # vars(ModuleType) 相当于 module.__dict__ 返回命名空间字典
                if isinstance(value, type)  # 是类（类的类型是 type）
                and issubclass(value, Star) # 是 Start 子类
                and value is not Star
                and value.__module__ == module_name 
            ]
            if not classes:
                raise RuntimeError(f"No Star subclass found in {module_name}.")
            for plugin_type in classes:
                plugin = plugin_type(self.context)
                # 先记录实例，再初始化；即使 initialize 失败，清理流程也能找到它。
                self.plugins.append(plugin)
                await plugin.initialize()
                # @register 的元数据只用于展示；没有装饰器时回退到类名。
                metadata = getattr(plugin_type, "plugin_metadata", {})
                print(f"[plugin] Loaded {metadata.get('name', plugin_type.__name__)}")
                for name in vars(plugin_type):  # 注意这里是对类扫描，而不是对对象， 因为类里边的方法是类这个对象上的， 而不是类的一个实例那个对象上的。 
                    # 从实例取方法得到“绑定方法”，后续只传 event，self 会自动绑定。 
                    handler = getattr(plugin, name) # 拿到了plugin上的绑定方法， 调用时不用传自己了
                    command_name = getattr(handler, "command_name", None)
                    if isinstance(command_name, str):
                        # 不静默覆盖同名命令，避免两个插件的处理入口发生歧义。
                        if command_name in self.handlers:   # 不允许出现两个相同的命令名
                            raise RuntimeError(f"Duplicate command: /{command_name}")
                        self.handlers[command_name] = handler 
        # 原地替换列表内容，让已经持有该列表引用的插件也能看到完整命令集。
        self.context.commands[:] = sorted(self.handlers)
        print(f"[plugin] Registered commands: {', '.join(self.handlers)}")

    async def terminate(self) -> None:
        """按加载的相反顺序等待插件销毁，然后清空实例和命令索引。

        单个插件清理失败时记录错误并继续，让其他插件仍有机会释放资源。
        容器清空后再次调用也不会重复销毁同一批实例。
        """
        for plugin in reversed(self.plugins):
            try:
                await plugin.terminate()
            except Exception as exc:
                print(f"[plugin] Termination failed for {type(plugin).__name__}: {exc}")
        # 清理共享 Context 中的列表，避免 /help 继续显示已卸载的命令。
        self.plugins.clear()
        self.handlers.clear()
        self.context.commands.clear()
