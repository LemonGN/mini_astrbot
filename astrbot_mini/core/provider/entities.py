"""模型链路中交换的数据类，不依赖具体 SDK，也不执行网络请求。

【第二阶段新增】ProviderRequest：插件或 ProcessStage 向 Agent 子阶段提交的请求。
ToolCall、LLMResponse 原来就有：前者描述模型要执行的工具，后者承载模型的统一响应。
这三种数据不能混用：“宿主请求模型”“模型请求工具”“模型返回响应”是不同方向。
"""

from dataclasses import dataclass, field
from typing import Any


@dataclass
class ProviderRequest:
    """描述提交给 Agent 的请求，不在请求对象中保存响应。

    Attributes:
        prompt: 提交给 Agent 的用户消息。
        system_prompt: 仅用于本次请求的附加系统指令。
            例如 /study 插件可以提供「用给初学者解释的口吻」作为 system_prompt。
        contexts: 显式指定的上下文。None 表示加载当前会话历史，空列表表示从空历史开始。
        image_urls: 本次用户消息的图片地址，支持内联 Data URL。
        extra_user_content_parts: Content blocks appended by request hooks after the prompt.
    """

    prompt: str  # 用户这次的问题
    # 【第三次调整】原有 ProviderRequest 增加请求专属系统指令和可显式覆盖的上下文。
    system_prompt: str = ""
    contexts: list[dict[str, Any]] | None = None
    image_urls: list[str] = field(default_factory=list, repr=False)
    extra_user_content_parts: list[dict[str, Any]] = field(default_factory=list)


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
        completion_text: 【第四次调整】本步回复正文。带工具调用时可同时有中间正文，也可为空。
        tool_calls: 本轮所有工具请求，空列表表示没有待执行工具。
        reasoning_content: 续传所需的协议字段，不用于终端展示；None 表示省略字段，空串表示保留空字段。
    """

    completion_text: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    reasoning_content: str | None = None
