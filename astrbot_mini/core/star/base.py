"""Star 插件基类与类装饰器；它们在第一阶段就已经存在。

Star 接收共享 Context，约定 initialize/terminate 钩子；@register 只把描述信息写到类上。
不要把这里的 @register 与流水线新增的 @register_stage 混淆：前者保存插件元数据，
后者把阶段类放入阶段注册表。两个装饰器都不会在声明时执行业务处理函数。
"""

from collections.abc import Callable
from typing import TypeVar

from .context import Context

Plugin = TypeVar("Plugin", bound="Star")


class Star:
    """插件基类，接收框架服务并提供异步生命周期钩子。

    Attributes:
        plugin_metadata: register 写入具体子类的名称、作者、说明和版本信息。
        context: 所有插件共用的服务入口，不由插件自行创建。
    """

    plugin_metadata: dict[str, str] = {}

    def __init__(self, context: Context) -> None:
        """保存共享 Context，由插件通过 self.context 访问服务。

        Args:
            context: 生命周期管理器提供的共享服务引用。
        """
        # 这里引用框架传入的 Context，/reset 因而操作的是 Agent 也使用的那一个 ConversationManager。
        self.context = context

    async def initialize(self) -> None:
        """在实例创建后准备异步资源；由插件管理器显式 await，默认无额外操作。"""

    async def terminate(self) -> None:
        """在卸载或退出时释放插件自己的资源，与 initialize 配对，默认无额外操作。"""


def register(
    name: str, author: str, desc: str, version: str
) -> Callable[[type[Plugin]], type[Plugin]]:
    """生成插件类装饰器，只附加描述信息，不实例化插件。

    Args:
        name: 用于加载日志和展示的插件名称。
        author: 作者名称。
        desc: 插件用途说明。
        version: 插件版本字符串。

    Returns:
        接收并原样返回插件子类的装饰器。
    """

    def decorate(plugin_type: type[Plugin]) -> type[Plugin]:
        """将元数据写到当前子类，保留其他子类的独立信息。

        Args:
            plugin_type: 在模块导入期间刚定义的 Star 子类。

        Returns:
            已附加 plugin_metadata 的原插件类。
        """
        # 类也是对象。装饰器给具体子类赋属性，不修改 Star 或其他插件类的默认元数据。
        plugin_type.plugin_metadata = {
            "name": name,
            "author": author,
            "desc": desc,
            "version": version,
        }
        return plugin_type

    return decorate
