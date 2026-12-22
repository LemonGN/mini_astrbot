"""声明插件处理器，不包装也不执行原函数。"""

import inspect
import re
from abc import ABC, abstractmethod
from collections.abc import Callable
from enum import Flag, auto
from typing import Any, get_type_hints

from ..config import AstrBotConfig
from ..platform.astr_message_event import AstrMessageEvent
from ..platform.message_type import MessageType
from .star_handler import EventType


class HandlerFilter(ABC):
    """定义在插件处理器执行前检查的同步过滤条件。"""

    @abstractmethod
    def filter(
        self, event: AstrMessageEvent, cfg: AstrBotConfig
    ) -> bool:  # 进行匹配测试，返回真或假
        """检查消息是否匹配，不执行处理器。

        Args:
            event: 当前消息事件。
            cfg: 流水线共享的运行配置。

        Returns:
            当前条件是否接受这条消息。
        """
        raise NotImplementedError


# 【第三次调整】新增剩余文本参数标记，供命令的最后一个参数使用。
class GreedyStr(str):
    """标记接收命令剩余全部文本的最后一个参数。"""


# 【第三次调整】扩展原有命令过滤器：支持别名、父组路径和类型化参数。
class CommandFilter(HandlerFilter):
    """匹配完整命令路径，并按类型向处理器注入参数。"""

    def __init__(self, command_name: str, alias: set[str] | None = None, parent=None):
        """描述命令的匹配规则，此时尚未绑定插件实例。

        Args:
            command_name: 不带前导斜杠的单个命令名。
            alias: 命令的其他可用名称。
            parent: 子命令所属的父指令组。

        Raises:
            ValueError: 命令名或别名不是有效的单个名称。
        """
        for name in [command_name, *sorted(alias or ())]:
            if (
                not name or "/" in name or any(c.isspace() for c in name)
            ):  # 非空，没有斜杠， 没有空格
                raise ValueError(
                    "Command names must be nonempty tokens without slashes."
                )
        self.command_name = command_name
        self.alias = set(alias or ()) - {command_name}
        self.parent = parent  # 保存父命令
        self.handler: Callable | None = None  # ???

    def get_complete_command_names(self) -> list[str]:
        """组合父指令组与子命令的别名，展开为完整路径。

        Returns:
            不包含前导斜杠的完整命令路径。
        """
        parents = self.parent.get_complete_command_names() if self.parent else [""]
        return [
            f"{parent} {name}".strip()  # 注意： 没有斜杠， 用一个空格分隔
            for parent in parents
            for name in [self.command_name, *sorted(self.alias)]
        ]
        # 多个for 类似于笛卡尔积

    def filter(self, event: AstrMessageEvent, cfg: AstrBotConfig) -> bool:
        """匹配命令路径，并将解析参数保存在当前事件中。

        Args:
            event: 输入事件，匹配过程中保留原始消息文本。
            cfg: 流水线共享的运行配置。

        Returns:
            是否匹配到某条完整命令路径。

        Raises:
            ValueError: 已匹配的命令缺少参数，或参数无法转换为要求的类型。
            TypeError: 处理器使用了不支持的参数签名。
        """
        words = event.message_str.split()
        for path in self.get_complete_command_names():
            prefix = ("/" + path).split()
            if words[: len(prefix)] != prefix:
                continue
            if self.handler is None:  # reload() 里边赋值的
                return True
            # 【第三次调整】匹配后按处理器签名、注解和默认值转换参数，结果保存在当前事件中。
            signature = inspect.signature(self.handler)
            # 绑定方法已隐含绑定 self，因此签名中的第一个参数是 event。
            parameters = list(signature.parameters.values())[1:]
            hints = get_type_hints(self.handler)
            arguments = words[len(prefix) :]
            parsed: dict[str, Any] = {}
            for index, parameter in enumerate(parameters):
                if parameter.kind not in (
                    inspect.Parameter.POSITIONAL_OR_KEYWORD,
                    inspect.Parameter.KEYWORD_ONLY,
                ):
                    raise TypeError("Command parameters must accept keyword arguments.")
                annotation = hints.get(parameter.name, str)
                if annotation is GreedyStr:
                    if index != len(parameters) - 1:
                        raise TypeError(
                            "GreedyStr must be the final command parameter."
                        )
                    parsed[parameter.name] = GreedyStr(" ".join(arguments[index:]))
                    break
                if index >= len(arguments):
                    if parameter.default is inspect.Parameter.empty:
                        usage = " ".join(
                            f"<{item.name}>"
                            if item.default is inspect.Parameter.empty
                            else f"[{item.name}={item.default}]"
                            for item in parameters
                        )
                        raise ValueError(
                            f"Missing argument: {parameter.name}. Usage: /{path} {usage}"
                        )
                    parsed[parameter.name] = parameter.default
                    continue
                value = arguments[index]
                # 与 AstrBot 一样，有默认值时也根据默认值的类型转换参数。
                if (
                    parameter.default is not inspect.Parameter.empty
                    and parameter.default is not None
                ):
                    annotation = type(parameter.default)
                try:
                    if annotation is bool:
                        if value.lower() not in {
                            "true",
                            "yes",
                            "1",
                            "false",
                            "no",
                            "0",
                        }:
                            raise ValueError("Invalid boolean.")
                        parsed[parameter.name] = value.lower() in {"true", "yes", "1"}
                    elif annotation in (str, int, float):
                        parsed[parameter.name] = annotation(value)
                    else:
                        raise TypeError(
                            "Mini supports str, int, float, bool and GreedyStr command parameters."
                        )
                except ValueError as exc:
                    raise ValueError(
                        f"Invalid argument {parameter.name}: expected {annotation.__name__}."
                    ) from exc
            # 给命令解析参数是在CommandFilter的filter()阶段 进行的
            # 写入 event.extras["parsed_params"]
            event.set_extra("parsed_params", parsed)
            # 与 AstrBot 一样，未使用的末尾参数不参与注入；未声明参数的旧命令
            # 仍可通过 event.get_message_str() 读取完整消息正文。
            return True
        return False

    """
把消息按空白拆成一个个词

依次尝试这个命令的所有完整名称：

    给名称加上 /，再拆成词，作为命令前缀
    例如 "lab greet" → ["/lab", "greet"]

    如果消息开头的几个词，与命令前缀不同：
        继续尝试下一个名称

    走到这里，说明命令名称已经匹配了

    如果还没有绑定 handler：
        返回 True

    读取 handler 的参数列表和类型注解
    跳过 event 参数
    把消息中命令前缀后面的词，作为用户提供的参数
    准备一个空字典，用来保存解析结果

    按顺序处理 handler 的每个业务参数：

        如果参数形式不受支持，例如 *args：
            报错

        确定参数类型：
            优先读取类型注解
            没写注解，就先按字符串处理

        如果类型是 GreedyStr：
            检查它是不是最后一个参数，不是就报错
            把剩余的所有词用空格拼起来，保存为这个参数
            结束参数解析

        如果用户没有提供这个参数：
            如果函数定义了默认值：
                保存默认值，继续处理下一个参数
            否则：
                报错，提示缺少参数和命令用法

        取出用户提供的这个参数文本

        如果函数为这个参数定义了非 None 的默认值：
            改用默认值的类型作为转换类型

        按类型转换文本：
            str   → 保持字符串
            int   → 转成整数
            float → 转成浮点数
            bool  → true / yes / 1 转成 True
                    false / no / 0 转成 False
                    其他文本报错
            其他类型 → 报错

        如果转换失败：
            报错，提示哪个参数的类型不正确

        把转换结果保存到字典中

    将解析结果字典保存到 event.extras["parsed_params"]
    返回 True

所有命令名称都试完了，还没有匹配：
    返回 False
    """


# 【第三次调整】新增指令组声明，支持 command()/group()；组函数体不作为消息处理器执行。
class CommandGroupFilter(CommandFilter):
    """声明指令组，函数体仅用于说明子命令结构。"""

    # 白话理解：指令组像一个命令目录，可以装子命令，也可以继续装子指令组。
    # 例如 lab -> settings -> greeting，最终组成 /lab settings greeting。
    # 继承 CommandFilter，复用名称、别名和完整路径的处理逻辑。
    # 组本身记录结构，真正处理消息的是子命令对应的插件方法。
    def __init__(self, *args, **kwargs):
        """初始化指令组声明。

        Args:
            *args: 传递给 CommandFilter 的位置参数。
            **kwargs: 传递给 CommandFilter 的关键字参数。
        """
        # 1. 调用父类初始化，保存当前组的名称、别名和所属父组。
        # 2. 准备 children 列表，记录直接属于本组的子命令、子指令组。
        # 3. 准备 event_filters 列表，保存本组的权限等过滤条件。
        #    插件加载时，会把组及祖先组的这些条件加入子命令的过滤规则。
        super().__init__(*args, **kwargs)
        self.children: list[CommandFilter] = []
        self.event_filters: list[HandlerFilter] = []

    def command(self, name: str, alias: set[str] | None = None, **kwargs):
        """在当前指令组中声明子命令。

        Args:
            name: 子命令名称。
            alias: 子命令或子指令组的别名。
            **kwargs: 处理器的附加元数据，如 priority 和 desc。

        Returns:
            用于声明子命令处理器的装饰器。
        """
        # 白话伪代码（例如 @lab.command("greet")）：
        # 1. 创建 greet 的命令规则，将当前组 self 设为它的 parent。
        # 2. 将规则加入 children，记录它属于本组，供子命令帮助等逻辑读取。
        # 3. 返回装饰器，给下面的插件方法附加事件类型、命令规则和附加配置。
        # 此时只登记声明；等消息到来后，框架才匹配命令、解析参数并调用方法。
        condition = CommandFilter(name, alias, self)
        self.children.append(condition)
        return _decorate(EventType.AdapterMessageEvent, condition, **kwargs)

    def group(
        self, name: str, alias: set[str] | None = None, **kwargs
    ) -> Callable[[Callable[..., Any]], "CommandGroupFilter"]:
        """声明嵌套的子指令组。

        Args:
            name: 子指令组名称。
            alias: 子命令或子指令组的别名。
            **kwargs: 指令组的附加元数据。

        Returns:
            生成子指令组声明的装饰器。
        """
        # 白话伪代码（例如 @lab.group("settings")）：
        # 1. 创建 settings 子组，将当前组 lab 设为它的 parent。
        # 2. 将子组加入 children，记录 lab -> settings 的层级关系。
        # 3. 把这个已创建的子组交给 command_group，取得指令组装饰器。
        # 装饰器会把下面的说明函数替换为子组对象，不执行该函数体。
        # 之后就能用 @settings.command("greeting") 继续登记下一层命令。
        condition = CommandGroupFilter(name, alias, self)
        self.children.append(condition)
        return command_group(name, alias, _group=condition, **kwargs)


# 【第三次调整】新增消息类别枚举及其过滤器，类别可通过按位或组合。
class EventMessageType(Flag):
    """消息类别，可通过按位或运算组合多个类别。"""

    GROUP_MESSAGE = auto()
    PRIVATE_MESSAGE = auto()
    OTHER_MESSAGE = auto()
    ALL = GROUP_MESSAGE | PRIVATE_MESSAGE | OTHER_MESSAGE


class EventMessageTypeFilter(HandlerFilter):
    """只接受指定类别的消息。"""

    def __init__(self, event_message_type: EventMessageType):
        """保存允许通过的消息类别。

        Args:
            event_message_type: 一个消息类别或多个类别的组合。
        """
        self.event_message_type = event_message_type

    def filter(self, event: AstrMessageEvent, cfg: AstrBotConfig) -> bool:
        """检查平台适配器提供的消息类别。

        Args:
            event: 需要检查的消息事件。
            cfg: 流水线共享的运行配置。

        Returns:
            当前消息类别是否在允许范围内。
        """
        category = {
            MessageType.GROUP_MESSAGE: EventMessageType.GROUP_MESSAGE,
            MessageType.FRIEND_MESSAGE: EventMessageType.PRIVATE_MESSAGE,
            MessageType.OTHER_MESSAGE: EventMessageType.OTHER_MESSAGE,
        }[event.get_message_type()]
        return bool(category & self.event_message_type)


# 【第三次调整】新增 MEMBER/ADMIN 权限与过滤器，身份由框架分配。
class PermissionType(Flag):
    """框架权限角色；MEMBER 同样允许管理员。"""

    ADMIN = auto()
    MEMBER = auto()


class PermissionTypeFilter(HandlerFilter):
    """其他条件匹配后，再检查发送者的权限。"""

    def __init__(self, permission_type: PermissionType, raise_error: bool = True):
        """保存权限要求及权限不足时的处理选项。

        Args:
            permission_type: ADMIN（管理员）或 MEMBER（普通成员，含管理员）。
            raise_error: 权限不足时是否回复错误提示。
        """
        self.permission_type = permission_type
        self.raise_error = raise_error

    def filter(self, event: AstrMessageEvent, cfg: AstrBotConfig) -> bool:
        """检查框架分配给发送者的角色。

        Args:
            event: 已由框架分配发送者角色的消息事件。
            cfg: 流水线共享的运行配置。

        Returns:
            发送者是否满足权限要求。
        """
        return self.permission_type == PermissionType.MEMBER or event.is_admin()


# 【第三次调整】新增正则过滤器，无须命令前缀即可监听指定文本。
class RegexFilter(HandlerFilter):
    """直接匹配消息文本，不依赖命令唤醒前缀。"""

    def __init__(self, pattern: str | re.Pattern):
        """编译正则表达式。

        Args:
            pattern: 传递给 re.compile 的表达式。
        """
        self.regex = re.compile(pattern)

    def filter(self, event: AstrMessageEvent, cfg: AstrBotConfig) -> bool:
        """在当前消息中查找匹配。

        Args:
            event: 需要检查的消息事件。
            cfg: 流水线共享的运行配置。

        Returns:
            消息文本中是否存在正则匹配。
        """
        return bool(self.regex.search(event.get_message_str()))


# 【第三次调整】新增自定义过滤基类，供插件实现同步匹配条件。
class CustomFilter(HandlerFilter):
    """用户自定义同步过滤条件的基类。"""

    def __init__(self, raise_error: bool = True):
        """保存与 AstrBot 一致的构造选项。

        Args:
            raise_error: 允许自定义实现按此选项提示被拒绝的操作。
        """
        self.raise_error = raise_error


# 【第三次调整】统一附加过滤器、事件类型与 priority 等元数据，保留原函数身份。
def _decorate(
    event_type: EventType, condition: HandlerFilter | None = None, **kwargs
):  # 装饰器工厂
    """为过滤器和钩子统一附加声明元数据。

    Args:
        event_type: 框架分发该处理器的事件时机。
        condition: 可选的同步消息过滤器。
        **kwargs: 附加元数据，包括 priority 和 desc。

    Returns:
        保留原可调用对象或指令组声明的装饰器。
    """

    def decorate(handler):  #  handler传入这里，
        """将声明元数据附加到原对象上。
        把过滤条件、事件类型、优先级等信息挂到原来的函数对象上，
        再把这个对象原样返回。 这些信息之后由插件管理器读取。

        Args:
            handler: 接收声明信息的函数或指令组。

        Returns:
            更新元数据后的原声明对象。
        """
        if condition is not None:
            handler.event_filters = [*getattr(handler, "event_filters", []), condition]
        handler.event_type = event_type
        handler.extras_configs = {**getattr(handler, "extras_configs", {}), **kwargs}
        # 额外的给handler添加的属性就放在extra_configs里边， 例如 priority = 100
        if isinstance(condition, CommandFilter):
            handler.command_name = condition.command_name
        return handler  # 这个才是最终调用的

    return decorate


# 【第三次调整】扩展原有命令装饰器，支持别名和附加元数据。
def command(name: str, alias: set[str] | None = None, **kwargs):
    """按照 AstrBot 的接口风格声明命令。

    Args:
        name: 不带斜杠的命令名。
        alias: 可替代原名称的别名。
        **kwargs: 附加元数据，如 priority（数值越大越先执行）和 desc。

    Returns:
        保留原处理器函数的装饰器。
    """
    return _decorate(
        EventType.AdapterMessageEvent, CommandFilter(name, alias), **kwargs
    )


# 【第三次调整】新增指令组装饰器，将组函数替换为可继续注册子节点的声明对象。
def command_group(
    name: str,
    alias: set[str] | None = None,
    *,
    _group: CommandGroupFilter | None = None,
    **kwargs,
) -> Callable[[Callable[..., Any]], CommandGroupFilter]:
    """声明支持 group.command() 和 group.group() 的指令组。

    Args:
        name: 不带斜杠的指令组名。
        alias: 可替代原名称的别名。
        _group: 内部传递的嵌套指令组声明。
        **kwargs: 指令组的附加元数据。

    Returns:
        将指令组函数体替换为声明对象的装饰器。
    """
    group = _group if _group is not None else CommandGroupFilter(name, alias)

    def decorate(handler: Callable[..., Any]) -> CommandGroupFilter:
        """将指令组函数体替换为注册声明。

        Args:
            handler: 仅用于说明指令组结构的函数。

        Returns:
            可继续注册子命令的指令组声明。
        """
        group.event_filters = list(getattr(handler, "event_filters", []))
        group.extras_configs = kwargs
        return group

    return decorate


# 【第三次调整】新增以下类别、权限、正则和自定义条件装饰器，可与命令条件组合。
def event_message_type(message_type: EventMessageType, **kwargs):
    """声明消息类别过滤器。

    Args:
        message_type: 一个消息类别，或通过按位或组合的多个类别。
        **kwargs: 处理器的附加元数据。

    Returns:
        处理器装饰器。
    """
    return _decorate(
        EventType.AdapterMessageEvent, EventMessageTypeFilter(message_type), **kwargs
    )


def permission_type(permission: PermissionType, raise_error: bool = True, **kwargs):
    """声明处理器需要的权限角色。

    Args:
        permission: 要求发送者具备的框架角色。
        raise_error: 权限不足时是否回复错误；为 False 时静默跳过。
        **kwargs: 处理器的附加元数据。

    Returns:
        处理器或指令组装饰器。
    """
    return _decorate(
        EventType.AdapterMessageEvent,
        PermissionTypeFilter(permission, raise_error),
        **kwargs,
    )


def regex(pattern: str | re.Pattern, **kwargs):
    """声明通过正则表达式匹配消息的监听器。

    Args:
        pattern: 在消息文本中查找的正则表达式。
        **kwargs: 处理器的附加元数据。

    Returns:
        处理器装饰器。
    """
    return _decorate(EventType.AdapterMessageEvent, RegexFilter(pattern), **kwargs)


def custom_filter(custom_type_filter, raise_error: bool = True, **kwargs):
    """声明用户自定义的过滤条件。

    Args:
        custom_type_filter: CustomFilter 的子类或实例。
        raise_error: 传入子类时，交给其构造函数的错误提示选项。
        **kwargs: 处理器的附加元数据。

    Returns:
        处理器或指令组装饰器。
    """
    condition = (
        custom_type_filter(raise_error)
        if isinstance(custom_type_filter, type)
        else custom_type_filter
    )
    if not isinstance(condition, HandlerFilter):
        raise TypeError("Custom filters must implement HandlerFilter.")
    return _decorate(EventType.AdapterMessageEvent, condition, **kwargs)


# 【第三次调整】新增模型请求前钩子，允许修改提示词、系统指令和上下文。
def on_llm_request(**kwargs):
    """声明接收 event 和 ProviderRequest 的请求前协程钩子。

    Args:
        **kwargs: 钩子的附加元数据，包括 priority。

    Returns:
        模型请求前钩子的装饰器。
    """
    return _decorate(EventType.OnLLMRequestEvent, **kwargs)


# 【第三次调整】保留原有响应钩子，改用统一声明与优先级元数据。
def on_llm_response(**kwargs):
    """声明接收 event 和 LLMResponse 的响应后协程钩子。

    Args:
        **kwargs: 钩子的附加元数据，包括 priority。

    Returns:
        模型响应后钩子的装饰器。
    """
    return _decorate(EventType.OnLLMResponseEvent, **kwargs)


# 【第三次调整】新增结果装饰钩子，在当前回复发送前修改展示内容。
def on_decorating_result(**kwargs):
    """声明在结果发送前接收 event 的装饰协程钩子。

    Args:
        **kwargs: 钩子的附加元数据，包括 priority。

    Returns:
        结果装饰钩子的装饰器。
    """
    return _decorate(EventType.OnDecoratingResultEvent, **kwargs)


# 【第三次调整】新增成功发送后钩子，仅在适配器发送成功后触发。
def after_message_sent(**kwargs):
    """声明在成功发送后接收 event 的协程钩子。

    Args:
        **kwargs: 钩子的附加元数据，包括 priority。

    Returns:
        成功发送后钩子的装饰器。
    """
    return _decorate(EventType.OnAfterMessageSentEvent, **kwargs)


# 【第三次调整】新增框架加载完成钩子，在所有组件初始化完成后调用。
def on_astrbot_loaded(**kwargs):  # 方便外面调用
    """声明框架初始化完成后调用的无参数协程钩子。

    Args:
        **kwargs: 钩子的附加元数据，包括 priority。

    Returns:
        框架加载完成钩子的装饰器。
    """
    return _decorate(EventType.OnAstrBotLoadedEvent, **kwargs)  # 复用代码


# 【第三次调整】新增插件工具装饰器，声明由模型按名称调用的异步方法。
def llm_tool(name: str | None = None):
    """将插件的异步方法声明为模型可调用的工具。

    Args:
        name: 模型看到的工具名，默认使用方法名。

    Returns:
        保留原方法的装饰器；方法接收 event 和带类型注解的参数。
    """

    def decorate(handler):
        """附加模型可见的工具名称，不包装原函数。

        Args:
            handler: 插件工具的异步实现方法。

        Returns:
            附带工具名称的原函数。
        """
        handler.llm_tool_name = name or handler.__name__
        return handler

    return decorate
