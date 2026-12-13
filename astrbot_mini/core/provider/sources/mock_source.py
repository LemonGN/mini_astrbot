"""离线 Provider：用确定性规则模拟普通回答、历史回忆与工具请求。

【第二阶段调整】从 FunctionTool 列表提取可用工具名，不再接收单纯的字符串列表。
Mock 不理解任意自然语言，也不执行 calculate；它只构造和真实模型相同形状的 LLMResponse。
"""

import logging
from typing import Any

from ...agent.tool import FunctionTool
from ..entities import LLMResponse, ToolCall
from ..provider import Provider

logger = logging.getLogger(__name__)


class MockProvider(Provider):
    """用固定规则模拟文字回复、前一条用户消息回忆和计算工具请求。"""

    async def text_chat(
        self, messages: list[dict[str, Any]], tools: list[FunctionTool]
    ) -> LLMResponse:
        """按消息角色与文本前缀生成可重复的响应，不访问网络。

        Args:
            messages: 完整协议历史，最后一条可能是工具结果。
            tools: 可用工具定义；只有声明了 calculate 才能请求计算工具。

        Returns:
            最终文字，或者带 ToolCall 的统一模型响应。
        """
        # 【第二阶段调整】只看声明工具的名称；是否允许发起 calculate 请求取决于本轮工具集合。
        tool_names = [tool.name for tool in tools]
        logger.info(
            "[provider] Mock request: messages=%s, tools=%s", len(messages), tool_names
        )
        # 先检查上一条是否为工具结果；否则同一条 calc 输入会不断再次请求工具，无法结束循环。
        if messages and messages[-1]["role"] == "tool":
            return LLMResponse(
                completion_text=f"[模拟模型] 工具返回：{messages[-1]['content']}"
            )

        # 只从 user 消息里取“前一条用户输入”，排除 assistant 回复与工具反馈。
        user_messages = [item["content"] for item in messages if item["role"] == "user"]
        text = user_messages[-1] if user_messages else ""
        # 通过固定规则演示插件工具调用；Mock 并不具备
        # 理解任意自然语言工具请求的能力。
        # 【第三次调整】新增固定规则的插件工具演示，让 /tool_demo 可以离线重复验证。
        if text.startswith("tool greet_user ") and "greet_user" in tool_names:
            return LLMResponse(
                tool_calls=[
                    ToolCall(
                        "greet_user",
                        {"name": text.removeprefix("tool greet_user ")},
                        id=f"call_greet_{len(messages)}",
                    )
                ]
            )
        for prefix in ("calc ", "计算 "):
            if text.startswith(prefix) and "calculate" in tool_names:
                # 这里只模拟模型提出工具请求，不在 Provider 中真正调用本地 calculate。
                return LLMResponse(
                    tool_calls=[
                        ToolCall(
                            "calculate",
                            # 第一行是计算表达式；后续行可以
                            # 包含对最终答案格式的要求。
                            {"expression": text[len(prefix) :].partition("\n")[0]},
                            # 构造可重复的调用 ID，工具结果会通过相同的 tool_call_id 关联回来。
                            id=f"call_mock_{len(messages)}",
                        )
                    ]
                )

        # 用前一条输入演示历史已经带入下一轮；这只是固定规则，不是 Mock 真的理解了上下文。
        previous = (
            f"；你上一条说的是「{user_messages[-2]}」" if len(user_messages) > 1 else ""
        )
        return LLMResponse(
            completion_text=f"[模拟模型，无网络请求] 你说的是「{text}」{previous}。"
        )
