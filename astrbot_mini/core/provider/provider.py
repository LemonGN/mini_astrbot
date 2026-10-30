"""定义模型服务的统一边界：Provider 请求模型，Agent 决定如何继续执行。

这个接口不承担工具执行或会话存储。换用不同的模型实现时，只需把响应转换为
LLMResponse，流水线和工具循环就可以继续使用相同的调用方式。
"""

from abc import ABC, abstractmethod
from typing import Any

from .entities import LLMResponse


class Provider(ABC):
    """为真实模型和离线模拟提供相同的异步调用接口。"""

    @abstractmethod
    async def text_chat(
        self, messages: list[dict[str, Any]], tools: list[str]
    ) -> LLMResponse:
        """根据当前完整消息列表请求模型的下一轮响应。

        Args:
            messages: 已准备好的对话协议消息，包括历史、当前用户消息，
                以及可能存在的 assistant 工具请求和 tool 结果。
            tools: 本次允许模型请求的工具名称；由具体 Provider 转换为 API 描述。

        Returns:
            统一的模型响应。Agent 根据其中是否包含 tool_calls 判断是返回文本，
            还是执行工具后再次调用本接口。
        """
        raise NotImplementedError

    async def close(self) -> None:
        """释放模型服务资源；默认不做任何操作，供没有网络客户端的 Mock 继承。"""
