"""Agent 执行器：管理本地回合任务，逐轮请求模型并执行工具。

循环和完整协议历史在第一阶段就存在；【第二阶段调整】不再内置计算代码，
而是持有可注入的 FunctionTool 名称索引，Provider 接收的也变为工具定义列表。
任务、响应通道和消息历史都归本轮所有，因此不同会话可以共享 Runner。
"""

from __future__ import annotations

import json
import logging
from collections.abc import AsyncGenerator
from contextlib import aclosing
from functools import partial
from typing import TYPE_CHECKING

from ...provider.entities import LLMResponse
from ...provider.provider import Provider
from ...tools.calculate import CALCULATE_TOOL
from ..event_stream import EmitResponse, run_response_task
from ..message import Message
from ..tool import FunctionTool, current_event

if TYPE_CHECKING:
    from ...platform.astr_message_event import AstrMessageEvent
    from ..native_session import NativeAgentSession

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

    async def run(self, messages: list[Message], max_steps: int = 4) -> LLMResponse:
        """Run the tool loop and return only its final response.

        Args:
            messages: Conversation to extend with assistant and tool messages.
            max_steps: Maximum number of model requests.

        Returns:
            The final response or the step limit notice.

        Raises:
            ValueError: The model request budget is smaller than one.
            RuntimeError: The provider fails or the loop ends without a final response.
        """
        async with aclosing(self.iter_responses(messages, max_steps)) as responses:
            async for response in responses:
                if not response.tool_calls:
                    return response
        raise RuntimeError("Agent ended without a final response.")

    def iter_responses(
        self, messages: list[Message], max_steps: int = 4
    ) -> AsyncGenerator[LLMResponse, None]:
        """直接迭代模型响应，供只需要 Runner 的调用方使用。

        Args:
            messages: 会被原地追加 assistant 与 tool 消息的本轮历史。
            max_steps: 本轮最多请求模型的次数。

        Returns:
            逐轮交出响应的异步生成器。
        """
        return self.step_until_done(messages, max_steps)

    async def step_until_done(
        self,
        messages: list[Message],
        max_steps: int,
        *,
        session: NativeAgentSession | None = None,
    ) -> AsyncGenerator[LLMResponse, None]:
        """循环执行单步，直到得到最终回复、事件停止或达到步数上限。

        Args:
            messages: 已有历史加当前 user 消息，会被原地追加 assistant 与 tool 消息。
            max_steps: 最多请求模型的次数。
            session: 本轮会话，提供事件和最终响应的提交入口。

        Yields:
            每次模型请求的响应，或者达到上限时生成的结束提示。

        Raises:
            ValueError: max_steps 小于一，或存在重名工具。
        """
        if max_steps < 1:
            raise ValueError("max_steps must be at least one.")
        event = session.event if session is not None else None
        if event is not None:
            event.record_stage("ToolLoopAgentRunner.step_until_done")
        # 每个回合单独合并可见工具，避免并发会话往共享 Runner 里写入回合状态。
        tools = dict(self.tools)
        for tool in self.plugin_tools:
            if tool.name in tools:
                raise ValueError(f"Duplicate tool: {tool.name}")
            tools[tool.name] = tool
        for step_number in range(1, max_steps + 1):
            if event is not None:
                if event.is_stopped():
                    return
                event.record_stage(f"ToolLoopAgentRunner.step · 第 {step_number} 轮")
            logger.info(
                "[agent] Step %s/%s: requesting model response.", step_number, max_steps
            )
            async with aclosing(self.step(messages, tools, session)) as responses:
                async for response in responses:
                    final = not response.tool_calls
                    yield response
                    if final:
                        return

        if event is not None and event.is_stopped():
            return
        # 达到上限后不再请求模型；补入明确的 assistant 提示，保证调用方仍得到可展示的结束文本。
        limit_message = (
            "Agent 已达到最大模型调用次数，请缩短任务或增加 max_agent_steps。"
        )
        messages.append(
            Message(role="assistant", content=limit_message, reasoning_content="")
        )
        response = LLMResponse(completion_text=limit_message, reasoning_content="")
        if session is not None:
            await session.persist_llm_response(response)
        yield response

    def step(
        self,
        messages: list[Message],
        tools: dict[str, FunctionTool],
        session: NativeAgentSession | None,
    ) -> AsyncGenerator[LLMResponse, None]:
        """为当前一步建立响应流，消费时启动独立的单步任务。

        Args:
            messages: 本轮的协议消息列表。
            tools: 本轮可用工具的名称索引。
            session: 本轮会话。直接使用 Runner 时可以省略会话。

        Returns:
            交付这一步模型响应的异步生成器。
        """
        return run_response_task(
            partial(self._native_step, messages=messages, tools=tools, session=session),
            name="ToolLoopAgentRunner._native_step",
        )

    async def _native_step(
        self,
        emit: EmitResponse,
        *,
        messages: list[Message],
        tools: dict[str, FunctionTool],
        session: NativeAgentSession | None,
    ) -> LLMResponse | None:
        """在单步任务中请求模型，交付中间响应并执行工具。

        Args:
            emit: 等待上游确认的中间响应回调。
            messages: 本轮的协议消息列表。
            tools: 本轮可用工具的名称索引。
            session: 本轮会话，可用于检查停止状态和提交最终响应。

        Returns:
            模型给出最终回复时返回响应。需要下一轮模型调用时返回 None。
        """
        event = session.event if session is not None else None
        if event is not None:
            event.record_stage("ToolLoopAgentRunner._native_step")
        response = await self._recorded_responses(messages, tools, event)
        assistant = Message(
            role="assistant",
            content=response.completion_text,
            reasoning_content=response.reasoning_content,
        )
        if response.tool_calls:
            # 把结构化调用写进 assistant 消息，工具实参按 Provider 协议编码成 JSON 字符串。
            assistant.tool_calls = [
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
        messages.append(assistant)
        if not response.tool_calls:
            logger.info("[agent] Final reply received; agent loop completed.")
            if session is not None and not session.event.is_stopped():
                await session.persist_llm_response(response)
            return response

        if event is not None and event.is_stopped():
            return None
        await emit(response)

        # 每个请求按调用 ID 写入一条 tool 消息，下一轮模型才能把结果和请求对应起来。
        for call in response.tool_calls:
            if event is not None and event.is_stopped():
                return
            logger.info("[tool] Requested %s", call.name)
            tool = tools.get(call.name)
            if tool is None:
                result = "错误：未知工具。"
            else:
                try:
                    if tool.takes_event:
                        tool_event = event if event is not None else current_event.get()
                        if tool_event is None:
                            raise RuntimeError(
                                "Plugin tools require an active message event."
                            )
                        # 只在调用插件工具期间绑定事件，不把绑定带到响应钩子上。
                        token = current_event.set(tool_event)
                        try:
                            result = await tool.handler(tool_event, **call.arguments)
                        finally:
                            current_event.reset(token)
                    else:
                        result = await tool.handler(**call.arguments)
                    if not isinstance(result, str):
                        raise TypeError("Tool handlers must return text.")
                # 普通工具异常转成模型可读的结果。任务取消会直接向上传播。
                except Exception as exc:
                    logger.warning(
                        "[tool] %s failed: %s", call.name, type(exc).__name__
                    )
                    result = (
                        f"错误：工具 {call.name} 执行失败（{type(exc).__name__}）。"
                    )
            logger.info("[tool] Result: %s", result)
            messages.append(Message(role="tool", content=result, tool_call_id=call.id))
        return None

    async def _recorded_responses(
        self,
        messages: list[Message],
        tools: dict[str, FunctionTool],
        event: AstrMessageEvent | None,
    ) -> LLMResponse:
        """记录这次 Provider 请求的入口，并等待归一化后的模型响应。

        Args:
            messages: 发给 Provider 的协议消息。
            tools: 本次请求可用的工具索引。
            event: 用于记录请求阶段的原始事件。

        Returns:
            Provider 解析后的单次模型响应。
        """
        if event is not None:
            event.record_stage("ToolLoopAgentRunner._recorded_responses")
        return await self.provider.text_chat(messages, tools=list(tools.values()))
