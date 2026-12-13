"""【第二阶段新增】独立的工具定义，同时保存模型能看懂的描述与宿主端实现。

FunctionTool.name 用于查找，parameters 是参数 JSON Schema，handler 是异步 Python 函数。
Provider 只序列化描述部分；ToolLoopAgentRunner 才会调用 handler。
"""

import inspect
from collections.abc import Awaitable, Callable
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any, get_type_hints

# 【第三次调整】新增任务独立的事件上下文，避免并发工具调用串用消息。
current_event: ContextVar[Any] = ContextVar("plugin_tool_event", default=None)


@dataclass
class FunctionTool:
    """【第二阶段新增类】把工具的模型侧描述与宿主侧函数放在一起。

    Attributes:
        name: 模型返回工具请求时使用的唯一名称，也是 Runner 注册表的键。
        description: 告诉模型该工具何时有用的说明。
        parameters: JSON Schema，描述传入 handler 的关键字参数结构。
        handler: 真正的异步实现，返回作为 tool 消息回传给模型的文本。
    """

    name: str
    description: str
    parameters: dict[str, Any]
    # 保存可调用对象，不是调用结果。Runner 用 await handler(**arguments) 执行，返回文本工具结果。
    handler: Callable[..., Awaitable[str]]  # ... 表示任意参数
    # 【第三次调整】新增事件注入标记，区分插件工具与原有普通工具。
    takes_event: bool = (
        False  # 该标记表示该工具是否需要传入事件event参数， 在一些插件工具中是需要的
    )

    # 【第三次调整】新增插件方法转工具定义的入口，按简单类型注解生成参数结构。（使用反射）
    @classmethod
    def from_handler(cls, name: str, handler: Callable) -> "FunctionTool":
        """根据绑定到插件实例的方法生成工具参数结构。

        Args:
            name: 提供给模型的工具名称。
            handler: 异步方法；首个参数为 event，其后为带类型注解的工具参数。

        Returns:
            已绑定插件实例的工具定义。

        Raises:
            TypeError: 工具方法形式或参数类型不受支持。
        """
        if not inspect.iscoroutinefunction(handler):  # inspect 反射包
            raise TypeError("LLM tools must be coroutines returning text.")
        signature = inspect.signature(handler)
        parameters = list(signature.parameters.values())
        if not parameters:
            raise TypeError("Plugin tools must accept an event parameter.")
        hints = get_type_hints(handler)
        properties = {}  #
        required = []  # 必填参数列表
        json_types = {str: "string", int: "integer", float: "number", bool: "boolean"}
        for parameter in parameters[1:]:
            annotation = hints.get(parameter.name)
            if annotation not in json_types or parameter.kind not in (
                inspect.Parameter.POSITIONAL_OR_KEYWORD,
                inspect.Parameter.KEYWORD_ONLY,
            ):
                raise TypeError(
                    "Plugin tool arguments require str, int, float or bool annotations."
                )
            properties[parameter.name] = {"type": json_types[annotation]}
            if parameter.default is inspect.Parameter.empty:
                required.append(parameter.name)
            else:
                properties[parameter.name]["default"] = parameter.default
        return cls(
            name=name,
            description=(inspect.getdoc(handler) or name).split("\n\n", 1)[0],
            parameters={
                "type": "object",
                "properties": properties,  # 参数类型说明
                "required": required,  # 必填参数
            },
            handler=handler,
            takes_event=True,
        )

    def to_openai_tool(self) -> dict[str, Any]:
        """生成兼容 API 的工具描述，不序列化 Python 函数。

        Returns:
            只包含 type、名称、说明和参数结构的字典。
        """
        # 只输出模型 API 能理解的 JSON 兼容描述，不把 Python handler 对象发送到远端。
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }
