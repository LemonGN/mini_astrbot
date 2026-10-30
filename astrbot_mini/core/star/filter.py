"""用函数装饰器标记命令，供插件管理器在加载插件时收集。

装饰器负责声明“哪个函数对应哪个命令”，不匹配消息也不调用处理函数。
WakingCheckStage 匹配命令，ProcessStage 才真正执行对应的方法。
"""

from collections.abc import Callable
from typing import TypeVar

# 保留处理函数的具体类型，兼容普通异步方法和包含 yield 的异步生成器方法。
Handler = TypeVar("Handler", bound=Callable)


def command(name: str) -> Callable[[Handler], Handler]:
    """为命令方法生成装饰器，只附加元数据，不包裹或执行方法。

    Args:
        name: 不带前导斜杠的命令名，例如 "sid" 对应输入 /sid。

    Returns:
        把 command_name 属性写入原函数并原样返回它的装饰器。
    """

    def decorate(handler: Handler) -> Handler:
        """标记原函数，等待插件管理器在实例化插件后读取。

        Args:
            handler: 处理该命令的插件方法，此时尚未绑定到插件实例。

        Returns:
            带有 command_name 属性的原函数。
        """
        # 类定义时即可执行这次赋值；消息事件到来前，不会进入 handler 函数体。
        handler.command_name = name
        return handler

    return decorate
