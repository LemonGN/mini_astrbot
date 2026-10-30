"""演示“请求模型 → 执行工具 → 把结果交回模型”的有限步数循环。

Provider 负责与模型通信，这里的 Agent 负责解释工具请求并执行本地计算。
每轮都把 assistant 请求和 tool 结果补进同一份消息列表，模型才能理解工具结果
属于哪一次请求；调用方在成功返回后将这份完整记录保存到会话中。
"""

import json
import re
from decimal import Decimal, DecimalException
from typing import Any

from ...provider.provider import Provider


class ToolLoopAgentRunner:
    """反复执行模型请求与工具调用，直到得到最终文本或达到步数上限。"""

    def __init__(self, provider: Provider) -> None:
        """注入模型服务，避免执行器依赖某个具体 SDK 或 API 配置。

        Args:
            provider: 实现 text_chat 接口的真实模型服务或离线模拟服务。
        """
        self.provider = provider

    async def run(self, messages: list[dict[str, Any]], max_steps: int = 4) -> str:
        """在共享的本次请求消息列表上执行有限次数的模型调用。

        Args:
            messages: 调用方准备的历史副本与当前 user 消息。此列表会被原地追加
                assistant 和 tool 消息，供后续模型请求和调用方保存完整会话。
            max_steps: 允许的最大模型请求次数；同一响应里的多个工具不额外占用步骤。

        Returns:
            模型的最终回复，或步数耗尽时的提示文本。两者都会写入消息列表。
        """
        for step in range(1, max_steps + 1):
            print(f"[agent] Step {step}/{max_steps}: requesting model response.")
            print("[agent] Current messages:")
            print(json.dumps(messages, ensure_ascii=False, indent=2))
            response = await self.provider.text_chat(messages, tools=["calculate"])
            # 开始使用 response 构造 assistant 字典
            assistant: dict[str, Any] = {"role": "assistant", "content": response.text}
            # 思考模式的工具对话需要续传 reasoning_content；只保留在协议消息中，
            # 不将其拼接进最终回复。None 表示省略字段，空字符串仍需按原值保留。
            if response.reasoning_content is not None:
                assistant["reasoning_content"] = response.reasoning_content
            if response.tool_calls:
                # 按 API 协议保存模型发起的工具请求：arguments 必须重新编码为 JSON 字符串，
                # id 则用于和接下来每一条 tool 消息的 tool_call_id 建立对应关系。
                assistant["tool_calls"] = [  # 这是一个列表生成式
                    {
                        "id": call.id,
                        "type": "function",
                        "function": {
                            "name": call.name,
                            "arguments": json.dumps(call.arguments, ensure_ascii=False),
                        },
                    }
                    for call in response.tool_calls
                ]
            # 先写入 assistant，再追加各个 tool 结果，保持“请求在前、结果在后”的顺序。
            messages.append(assistant)
            if not response.tool_calls:
                print("[agent] Final reply received; agent loop completed.")
                return response.text

            # 一次模型响应可以请求多个工具；全部执行完毕后才进入下一次模型请求。
            for call in response.tool_calls:
                expression = call.arguments.get("expression", "")
                print(f"[tool] Requested {call.name}: {expression!r}")
                # 只接受“带可选正负号的数字 + 一个运算符 + 数字”，并匹配整条表达式。
                # 不使用 eval，因此复合表达式、括号或任意 Python 代码都不能被执行。
                number = r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)"
                match = (
                    re.fullmatch(
                        rf"\s*({number})\s*([+*/-])\s*({number})\s*", expression
                    )
                    if isinstance(expression, str)
                    else None
                )
                if call.name != "calculate":
                    # 工具名称和参数都来自模型，声明过工具也仍需在执行入口做检查。
                    result = "错误：未知工具。"
                elif not match:
                    result = "错误：请输入两个数字的运算，例如 12 + 5 或 -3.5 * 2。"
                else:
                    left, operator, right = match.groups()
                    try:
                        # 从字符串构造 Decimal，避免先转为 float 引入二进制浮点误差；
                        # 除法等运算仍按 Decimal 当前上下文的精度进行。
                        a, b = Decimal(left), Decimal(right)
                        if operator == "+":
                            value = a + b
                        elif operator == "-":
                            value = a - b
                        elif operator == "*":
                            value = a * b
                        else:
                            value = a / b
                        result = f"{expression.strip()} = {value}"
                    except DecimalException:
                        # 除零等计算错误也作为工具结果交回模型，允许模型解释错误并继续回复。
                        result = "错误：运算失败，请检查是否除以零或数字过大。"
                print(f"[tool] Result: {result}")
                messages.append(
                    {"role": "tool", "tool_call_id": call.id, "content": result}
                )
        # 步数统计的是模型请求次数：最后一步即使执行了工具，也可能没有机会再次请求
        # 模型整理答案。补入明确的 assistant 提示，避免调用方拿不到最终可展示的文本。
        limit_message = (
            "Agent 已达到最大模型调用次数，请缩短任务或增加 max_agent_steps。"
        )
        messages.append(
            {"role": "assistant", "content": limit_message, "reasoning_content": ""}
        )
        return limit_message
