"""Offline provider for text replies and conversation recall."""

import logging
from typing import Any

from ...agent.message import Message
from ...agent.tool import FunctionTool
from ..entities import LLMResponse
from ..provider import Provider

logger = logging.getLogger(__name__)


class MockProvider(Provider):
    """Echo the current and previous user messages for offline practice."""

    async def text_chat(
        self, messages: list[Message] | list[dict[str, Any]], tools: list[FunctionTool]
    ) -> LLMResponse:
        """Generate a text reply from the user messages without network access.

        Args:
            messages: Conversation history for the current turn.
            tools: Tool definitions included in request logging.

        Returns:
            A text response containing the most recent user input.
        """
        history = [
            item if isinstance(item, Message) else Message.from_dict(item)
            for item in messages
        ]
        tool_names = [tool.name for tool in tools]
        logger.info(
            "[provider] Mock request: messages=%s, tools=%s", len(messages), tool_names
        )
        user_messages = [item.content for item in history if item.role == "user"]
        text = str(user_messages[-1]) if user_messages else ""
        previous = (
            f"；你上一条说的是「{user_messages[-2]}」" if len(user_messages) > 1 else ""
        )
        return LLMResponse(
            completion_text=f"[模拟模型，无网络请求] 你说的是「{text}」{previous}。"
        )
