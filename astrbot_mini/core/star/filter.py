"""插件命令声明与过滤：把“声明规则”和“匹配消息”分开。

@command 原来只附加 command_name；【第二阶段新增】HandlerFilter(抽象)、CommandFilter，
以及装饰器附加的 event_filters 列表。PluginManager 收集声明，WakingCheckStage 才逐次判断。
过滤器只返回是否匹配，真正执行绑定方法的是 StarRequestSubStage。


抽象过滤器虽然现在只有一个匹配过滤器的实现， 但是还可以增加“身份验证过滤”“密码验证过滤”等
践行了“开闭原则”
"""

from abc import ABC, abstractmethod
from collections.abc import Callable
from typing import TypeVar

from ..config import AstrBotConfig
from ..platform.astr_message_event import AstrMessageEvent
from .star_handler import EventType

Handler = TypeVar("Handler", bound=Callable)


class HandlerFilter(ABC):
    """【第二阶段新增】处理器过滤条件的抽象接口。"""

    @abstractmethod
    def filter(self, event: AstrMessageEvent, cfg: AstrBotConfig) -> bool:
        """判断是否接受当前事件，不执行插件方法。

        Args:
            event: 待匹配的输入事件。
            cfg: 共享配置，供具体过滤器读取规则。

        Returns:
            当前条件是否通过。
        """
        raise NotImplementedError


class CommandFilter(HandlerFilter):
    """【第二阶段新增】匹配斜杠命令首词，不解析剩余正文参数。"""

    def __init__(self, command_name: str) -> None:
        """保存不带斜杠的命令名称。

        Args:
            command_name: 精确命令名，例如 sid。

        Raises:
            ValueError: 名称为空，或包含斜杠、空白字符。
        """
        if (
            not command_name
            or "/" in command_name
            or any(character.isspace() for character in command_name)
        ):
            raise ValueError("Command names must be nonempty tokens without slashes.")
        self.command_name = command_name

    def filter(self, event: AstrMessageEvent, cfg: AstrBotConfig) -> bool:
        """比较完整首词，避免相似命令的前缀误匹配。

        Args:
            event: 输入事件，正文保留在 message_str 中供插件读取。
            cfg: 共享配置，本简单命令过滤器不使用它。

        Returns:
            首词是否等于声明的斜杠命令。
        """
        # 只取命令首词；/hello 和 /helloworld 不会互相误匹配。剩余正文仍保留在 event.message_str。
        tokens = event.message_str.split(maxsplit=1)
        return bool(tokens and tokens[0] == f"/{self.command_name}")


def command(name: str) -> Callable[[Handler], Handler]:
    """【第二阶段调整】生成附加命令过滤器的装饰器，不包装或调用方法。

    Args:
        name: 不带斜杠的命令名称。

    Returns:
        保持原协程函数或异步生成器函数不变的装饰器。
    """
    # 【第二阶段新增】在类定义、方法装饰时创建规则对象，此时尚无消息事件。
    command_filter = CommandFilter(name)

    def decorate(handler: Handler) -> Handler:
        """给原函数附加过滤器与命令名，等待管理器绑定到插件实例。

        Args:
            handler: 类定义阶段尚未绑定具体实例的插件方法。

        Returns:
            带有声明元数据的原函数。
        """
        # 【第二阶段调整】函数也是对象，可以附加元数据。复制已有列表再追加，避免改动其他共享列表。
        # 这里只声明条件，不调用 handler；后续由管理器绑定实例，再由唤醒阶段执行过滤。
        # 注意： 这里是 取出函数已有的过滤器，追加当前的命令过滤器，再把新的列表保存到函数上。
        # getattr 函数使得可以在取不到的时候返回空列表， 不至于 AttributeError
        event_filters: list[HandlerFilter] = [
            *getattr(handler, "event_filters", []),
            command_filter,
        ]
        setattr(handler, "event_filters", event_filters)
        setattr(handler, "command_name", name)
        setattr(handler, "event_type", EventType.AdapterMessageEvent)
        return handler

    return decorate


def on_llm_response() -> Callable[[Handler], Handler]:
    """Register a coroutine hook for the final model response.

    Returns:
        A decorator preserving a handler that accepts event and LLMResponse.
    """

    def decorate(handler: Handler) -> Handler:
        """Mark a response hook without executing or wrapping it.

        Args:
            handler: Coroutine receiving the event and final LLMResponse.

        Returns:
            The original coroutine with its framework event type attached.
        """
        setattr(handler, "event_type", EventType.OnLLMResponseEvent)
        return handler

    return decorate


"""
装饰器复习：
def decorator(func):
    ......(可以定义个新的函数wrapper去return，也可以不定义)
    return decorated_func # 这个函数是基于 func 的装饰过的函数


def say1(str):
    print(str)

@decorator  # 以后调用 say2， 实际上调用的是decorator(say2)
def say2(str):
    print(str)

say1("hello")               # 没有装饰地调用
target = decorator(say1)    # 获取装饰后的函数
target("hello")             # 调用装饰后的函数
decorator(say1)("hello")    # 合在一起
say2("hello")               # 语法糖

"""
