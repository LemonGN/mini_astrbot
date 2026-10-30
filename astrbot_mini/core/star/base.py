"""定义 Star 插件基类，以及只负责记录插件信息的类装饰器。

这里保留 AstrBot 的 Star 命名。插件的创建、初始化和命令收集由
PluginManager 完成；基类只约定共享上下文和生命周期接口。
"""

from collections.abc import Callable
from typing import TypeVar

from .context import Context

# 限定装饰器只能接收 Star 的子类，并保留装饰前后的具体插件类型。
Plugin = TypeVar("Plugin", bound="Star")


class Star:
    """所有插件共同遵守的基类，负责接收框架提供的服务。

    Attributes:
        plugin_metadata: 插件的描述信息；register 会在具体子类上赋值。
        context: 由生命周期管理器创建、在多个插件之间共享的服务入口。
    """

    plugin_metadata: dict[str, str] = {}

    def __init__(self, context: Context) -> None:
        """保存共享上下文，让插件通过 self.context 使用框架服务。

        Args:
            context: 生命周期管理器持有的服务对象，不由插件自行创建。
        """
        self.context = context

    async def initialize(self) -> None:
        """在实例创建后初始化资源，默认实现不执行额外操作。

        PluginManager 会显式 await 此方法。插件需要异步准备资源时可重写它，
        从而把不能在同步 __init__ 中等待的工作放在这里。
        """

    async def terminate(self) -> None:
        """在插件卸载或程序退出时释放资源，默认实现不执行额外操作。

        与 initialize 对应，由 PluginManager 显式 await；插件可重写此方法，
        关闭它自己创建的连接或其他资源。
        """


def register(
    name: str, author: str, desc: str, version: str
) -> Callable[[type[Plugin]], type[Plugin]]:
    """生成插件类装饰器，给类附加元数据，但不创建实例。

    模块导入并执行类定义后，@register(...) 会收到刚定义的类。
    装饰器只记录信息，实际实例化和 initialize 调用留给 PluginManager。

    Args:
        name: 插件名称，供管理器展示；本示例不校验名称是否唯一。
        author: 插件作者名称。
        desc: 插件用途的简短说明。
        version: 插件版本字符串。

    Returns:
        接收并原样返回插件类、同时记录其元数据的装饰器。
    """

    def decorate(plugin_type: type[Plugin]) -> type[Plugin]:
        """把描述信息写到具体插件类上，供插件管理器读取。

        Args:
            plugin_type: 待附加元数据的 Star 子类。

        Returns:
            已附加 plugin_metadata 的原插件类，继承关系和方法保持不变。
        """
        # 赋值发生在子类上，不会修改 Star 默认的空字典或其他插件的元数据。
        # !!! 在这里给函数对象添加了一个metadata的成员属性， 这是python中一切皆对象的体现
        # 一个函数也是 FunctionType 的实例， 也是对象 
        plugin_type.plugin_metadata = { 
            "name": name,
            "author": author,
            "desc": desc,
            "version": version,
        }
        return plugin_type

    return decorate
