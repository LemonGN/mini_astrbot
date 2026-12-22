"""【第四次调整】离线模拟模型，复述文本并展示历史读取。"""

import logging
from typing import Any

from ...agent.message import Message
from ...agent.tool import FunctionTool
from ..entities import LLMResponse
from ..provider import Provider

logger = logging.getLogger(__name__)


class MockProvider(Provider):
    """用当前和上一条用户消息生成离线示例回复。"""

    async def text_chat(
        self, messages: list[Message] | list[dict[str, Any]], tools: list[FunctionTool]
    ) -> LLMResponse:
        """从用户消息生成固定格式的离线回复。

        Args:
            messages: 本轮对话消息和历史，支持 Message 对象和协议字典。
            tools: 可用工具的定义，供请求日志记录工具名称。

        Returns:
            复述当前输入的文本回复。有上一条用户消息时也会一并展示。
        """
        history = [
            item if isinstance(item, Message) else Message.from_dict(item)
            for item in messages
        ]
        tool_names = [tool.name for tool in tools]
        logger.info(
            "[provider] Mock request: messages=%s, tools=%s", len(messages), tool_names
        )
        # 工具定义只用于日志。像 calc 12 + 30 这样的用户输入也按正文复述。
        user_messages = [item.content for item in history if item.role == "user"]
        text = str(user_messages[-1]) if user_messages else ""
        previous = (
            f"；你上一条说的是「{user_messages[-2]}」" if len(user_messages) > 1 else ""
        )
        return LLMResponse(
            completion_text=f"[模拟模型，无网络请求] 你说的是「{text}」{previous}。"
        )
