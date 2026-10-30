"""用确定性规则模拟模型，让学习者离线观察聊天、上下文和工具调用链路。

这里没有自然语言推理，也没有网络请求；它使用与真实 Provider 相同的协议，
使后续 Agent、会话管理和流水线逻辑仍然按照正常流程执行。
"""

from typing import Any

from ..entities import LLMResponse, ToolCall
from ..provider import Provider


class MockProvider(Provider):
    """模拟普通文本回复、上一条用户消息回忆和 calculate 工具请求。"""

    async def text_chat(
        self, messages: list[dict[str, Any]], tools: list[str]
    ) -> LLMResponse:
        """根据末条消息类型和用户文本前缀生成可重复的响应。

        Args:
            messages: 当前完整对话消息，可能已经追加了本轮工具执行结果。
            tools: 当前允许请求的工具名称；只有包含 calculate 才触发计算请求。

        Returns:
            最终文本或一个计算工具请求，均使用统一的 LLMResponse 表示。
        """
        print(f"[provider] Mock request: messages={len(messages)}, tools={tools}")
        # Agent 执行完工具后会再次请求模型，此时直接把工具结果整理成最终回复。
        # 必须先检查这一分支，否则同一句 calc 输入会不断触发工具，直到步数耗尽。
        if messages and messages[-1]["role"] == "tool":
            return LLMResponse(text=f"[模拟模型] 工具返回：{messages[-1]['content']}")

        # 只从 user 消息读取用户文本，排除 assistant 回复和工具返回的内容。
        user_messages = [item["content"] for item in messages if item["role"] == "user"]
        text = user_messages[-1] if user_messages else ""
        for prefix in ("calc ", "计算 "):
            if text.startswith(prefix) and "calculate" in tools:
                # 这里只声明工具和参数，实际计算交给 Agent；模型层不直接执行工具。
                return LLMResponse(
                    tool_calls=[
                        ToolCall(
                            "calculate",
                            {"expression": text[len(prefix) :]},
                            # 用消息数量生成教学用标识，供之后的 tool_call_id 对应。
                            id=f"call_mock_{len(messages)}",
                        )
                    ]
                )

        # 复述上一条 user 消息，便于观察 ConversationManager 是否传入了历史。
        previous = (
            f"；你上一条说的是「{user_messages[-2]}」" if len(user_messages) > 1 else ""
        )
        return LLMResponse(
            text=f"[模拟模型，无网络请求] 你说的是「{text}」{previous}。"
        )
