"""模型链路中交换的数据类，不依赖具体 SDK，也不执行网络请求。

【第二阶段新增】ProviderRequest：插件或 ProcessStage 向 Agent 子阶段提交的请求。
ToolCall、LLMResponse 原来就有：前者描述模型要执行的工具，后者承载模型的统一响应。
这三种数据不能混用：“宿主请求模型”“模型请求工具”“模型返回响应”是不同方向。
"""

from dataclasses import dataclass, field
from typing import Any


@dataclass
class ProviderRequest:
    """Describe an Agent request without storing its response.

    Attributes:
        prompt: User message submitted to the Agent.
    """

    prompt: str


@dataclass
class ToolCall:
    """描述模型要求宿主执行的一次工具调用，本数据类不执行工具。

    Attributes:
        name: 要在 Runner 工具注册表中查找的名称。
        arguments: 已解析的关键字参数字典；具体参数正确性仍由执行入口和工具检查。
        id: 此次调用标识，tool 结果的 tool_call_id 必须与它一致。
    """

    name: str
    arguments: dict[str, Any]
    # 真实模型通常返回唯一调用 ID，Runner 回传 tool 结果时必须使用它原样关联请求。
    id: str = "call_mock"


@dataclass
class LLMResponse:
    """保存 Agent 继续循环或结束回答需要的统一响应数据。

    Attributes:
        completion_text: Final response text, which may be empty for tool calls.
        tool_calls: 本轮所有工具请求，空列表表示没有待执行工具。
        reasoning_content: 续传所需的协议字段，不用于终端展示；None 表示省略字段，空串表示保留空字段。
    """

    completion_text: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    reasoning_content: str | None = None
