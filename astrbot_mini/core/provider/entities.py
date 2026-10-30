"""定义 Provider 与 Agent 之间传递的模型响应，隔离具体 SDK 的数据类型。

Provider 将外部响应转换成这里的数据类；Agent 只读取统一的文本和工具请求，
因此真实 DeepSeek 与离线 Mock 可以复用同一个工具执行循环。
"""

from dataclasses import dataclass, field
from typing import Any


@dataclass
class ToolCall:
    """描述模型希望宿主程序执行的一次工具调用，本身不执行工具。

    Attributes:
        name: 工具名称，例如 calculate，由 Agent 检查并执行。
        arguments: 已解析的参数字典，计算工具从中读取 expression。
        id: 这次调用的标识。回传工具结果时必须使用相同的 tool_call_id，
            以便模型将结果与请求对应；真实 API 的标识由服务端返回。
    """

    name: str
    arguments: dict[str, Any]
    id: str = "call_mock"


@dataclass
class LLMResponse:
    """保留 Agent 继续执行所需的文本、全部工具调用和思考字段。

    Attributes:
        text: 模型返回的文本；请求工具时可以为空。
        tool_calls: 本轮请求的所有工具。列表为空时，Agent 将 text 作为最终回复。
            default_factory 为每个响应创建独立列表，避免不同响应共享可变状态。
        reasoning_content: API 对话协议中的思考字段，不用于终端展示。
            None 表示不携带该字段；空字符串表示携带一个内容为空的字段。
    """

    text: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    reasoning_content: str | None = None
