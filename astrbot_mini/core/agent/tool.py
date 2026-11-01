"""【第二阶段新增】独立的工具定义，同时保存模型能看懂的描述与宿主端实现。

FunctionTool.name 用于查找，parameters 是参数 JSON Schema，handler 是异步 Python 函数。
Provider 只序列化描述部分；ToolLoopAgentRunner 才会调用 handler。
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any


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
    handler: Callable[..., Awaitable[str]]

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
