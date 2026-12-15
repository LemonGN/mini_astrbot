"""Agent 的工具循环：请求模型、执行工具、回传结果，直到得到最终文本或耗尽步数。

循环和完整协议历史在第一阶段就存在；【第二阶段调整】不再内置计算代码，
而是持有可注入的 FunctionTool 名称索引，Provider 接收的也变为工具定义列表。
运行中的 messages 是调用方传入的本轮副本，不存成 self 成员，因此不同会话可以共享 Runner。
"""

import json
import logging
from typing import Any

from ...provider.entities import LLMResponse
from ...provider.provider import Provider
from ...tools.calculate import CALCULATE_TOOL
from ..tool import FunctionTool, current_event

logger = logging.getLogger(__name__)


class ToolLoopAgentRunner:
    """驱动有限次数的模型请求，并按模型返回的工具名称调用已注册实现。"""

    def __init__(
        self,
        provider: Provider,
        tools: list[FunctionTool] | None = None,
        plugin_tools: list[FunctionTool] | None = None,
    ) -> None:
        """注入 Provider 与工具集合，避免执行器依赖具体模型或工具业务。

        Args:
            provider: 实现统一 text_chat 接口的模型服务。
            tools: 【第二阶段新增参数】None 使用默认计算工具，空列表表示禁用工具。
            plugin_tools: 由插件管理器持有并维护的工具注册表。

        Raises:
            ValueError: 不同工具声明了相同的名称。
        """
        self.provider = provider
        # 【第二阶段新增】工具注册表按名称索引，可注入新工具，Runner 无须知道每个工具的具体业务。
        self.tools: dict[str, FunctionTool] = {}
        # 【第三次调整】构造函数新增 plugin_tools 参数，引用插件管理器的工具列表。
        self.plugin_tools = plugin_tools if plugin_tools is not None else []
        # None 表示使用默认计算工具；显式传 [] 表示禁用工具。不能用 tools or 默认值混淆这两种情况。
        # 注意： 下面这一行的写法, 使用了三元表达式， 并且， 这个括号可以去掉。
        for tool in tools if tools is not None else [CALCULATE_TOOL]:  # 注册工具
            if tool.name in self.tools:
                raise ValueError(f"Duplicate tool: {tool.name}")
            self.tools[tool.name] = tool

    async def run(
        self, messages: list[dict[str, Any]], max_steps: int = 4
    ) -> LLMResponse:
        """在本轮历史副本上追加完整的模型与工具往返，直到得到最终文本。

        伪代码：
            合并内置工具和插件工具
            在允许的步数内重复：
                向 Provider 发送当前消息和工具定义 → 保存 assistant 消息
                若没有工具请求 → 返回最终回复
                逐个调用工具 → 将结果或错误按调用 ID 写回消息
            到达步数上限 → 追加并返回上限提示

        Args:
            messages: 已有历史加当前 user 消息，会被原地追加 assistant 与 tool 消息。
            max_steps: 最多请求模型的次数，包含整理工具结果生成最终回答的那次请求。

        Returns:
            模型最终响应，或说明已达到调用步数上限的响应。
            这两种响应都会先追加到 messages，再返回给调用方。

        Raises:
            ValueError: max_steps 小于一。
            RuntimeError: Provider 请求失败或无法生成有效响应。
        """
        if max_steps < 1:
            raise ValueError("max_steps must be at least one.")
        # 每轮请求单独复制工具索引，不在共享 Runner 上保存单条消息的数据。
        # 【第三次调整】每轮将原有工具和插件工具合并为局部索引，不保存当前消息到共享 Runner。
        tools = dict(self.tools)
        for tool in self.plugin_tools:
            if tool.name in tools:
                raise ValueError(f"Duplicate tool: {tool.name}")
            tools[tool.name] = tool
        # step 统计模型请求次数，不统计工具次数；一轮响应里多个工具执行完才进入下一步。
        for step in range(1, max_steps + 1):
            logger.info(
                "[agent] Step %s/%s: requesting model response.", step, max_steps
            )
            # Provider 只请求一次模型并归一化响应；是否继续循环和执行工具由 Runner 决定。
            response = await self.provider.text_chat(
                messages, tools=list(tools.values())
            )
            # assistant 表示 大模型的回应
            assistant: dict[str, Any] = {
                "role": "assistant",
                "content": response.completion_text,
            }
            # 协议续传字段只写入历史，不拼接到用户展示文本；工具往返时不能丢弃它。
            if response.reasoning_content is not None:
                assistant["reasoning_content"] = response.reasoning_content
            if response.tool_calls:
                # 把统一 ToolCall 还原为协议消息；arguments 在发送给兼容 API 的消息里必须是 JSON 字符串。
                assistant["tool_calls"] = [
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
            # 必须先追加 assistant 的请求，再追加每个 tool 结果，保持完整且有因果顺序的协议历史。
            messages.append(assistant)
            # 没有工具请求才视为最终文本；有 tool_calls 的响应即使包含 text，也要先处理工具。
            if not response.tool_calls:  # 正常情况下总是在这里 return 的
                logger.info("[agent] Final reply received; agent loop completed.")
                return response

            # 一轮响应可能要求多个工具；逐个填好对应结果后才发起下一次模型请求。
            for call in (
                response.tool_calls
            ):  # toll_calls是ToolCall 对象的list，每个对象有 name argument id 三个字段
                logger.info("[tool] Requested %s", call.name)
                # 【第二阶段调整】按模型返回的名称查注册表，不再根据 calculate 名称在这里写计算分支。
                tool = tools.get(call.name)
                if tool is None:
                    result = "错误：未知工具。"
                else:
                    try:
                        # 【第二阶段新增通用执行】** 把参数字典展开为关键字参数，工具函数决定如何校验和处理。
                        # 【第三次调整】调用插件工具时注入事件；普通工具继续只接收模型提供的参数。
                        if tool.takes_event:
                            event = current_event.get()
                            if event is None:
                                raise RuntimeError(
                                    "Plugin tools require an active message event."
                                )
                            result = await tool.handler(event, **call.arguments)
                        else:
                            result = await tool.handler(**call.arguments)
                        if not isinstance(result, str):
                            raise TypeError("Tool handlers must return text.")
                    # 参数不匹配、工具自身异常转成 tool 反馈，模型可继续解释；取消异常不在这里被吞掉。
                    except Exception as exc:
                        # 只回传异常类型，不把可能包含内部细节的异常正文拼进给模型和用户的反馈。
                        logger.warning(
                            "[tool] %s failed: %s", call.name, type(exc).__name__
                        )
                        result = (
                            f"错误：工具 {call.name} 执行失败（{type(exc).__name__}）。"
                        )
                logger.info("[tool] Result: %s", result)
                messages.append(
                    # 每个请求 ID 都要收到匹配的 tool_call_id，即使工具未知或执行失败也要返回对应结果。
                    # 每一次调用工具都会追加一个{"role": "tool", ......}的记录
                    {"role": "tool", "tool_call_id": call.id, "content": result}
                )

        # 达到上限后不再请求模型；补入明确的 assistant 提示，保证调用方仍得到可展示的结束文本。
        limit_message = (
            "Agent 已达到最大模型调用次数，请缩短任务或增加 max_agent_steps。"
        )
        messages.append(
            {"role": "assistant", "content": limit_message, "reasoning_content": ""}
        )
        return LLMResponse(completion_text=limit_message, reasoning_content="")
