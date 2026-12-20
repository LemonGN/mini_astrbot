"""模型通信抽象接口：让 Agent 不依赖 Mock 或 DeepSeek 的具体实现。

【第二阶段调整】text_chat 的 tools 从工具名列表改为 FunctionTool 定义列表。
接口只负责“请求一次模型”；执行工具、推进循环和保存会话由其他层负责。
"""

from abc import ABC, abstractmethod
from typing import Any

from ..agent.message import Message
from ..agent.tool import FunctionTool
from .entities import LLMResponse


class Provider(ABC):
    """为真实模型和离线模拟提供相同的异步通信接口。"""

    @abstractmethod
    async def text_chat(
        self, messages: list[Message] | list[dict[str, Any]], tools: list[FunctionTool]
    ) -> LLMResponse:
        """请求下一次模型响应，传入完整协议消息与可用工具定义。

        Args:
            messages: Conversation history, the current user message, and completed
                tool exchanges, provided as Message objects or API dictionaries.
            tools: 【第二阶段调整】FunctionTool 定义列表，只使用 schema，不执行 handler。

        Returns:
            归一化的 LLMResponse，供 Agent 判断继续调用工具还是返回最终文本。
        """
        raise NotImplementedError

    async def close(self) -> None:
        """释放模型客户端资源；不持有网络客户端的实现可沿用默认空操作。"""
