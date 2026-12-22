"""【第四次调整】每个回合使用独立的执行器，模型和工具通过单步事件流报告进度。"""

from __future__ import annotations

import json
import logging
from collections.abc import AsyncGenerator
from contextlib import aclosing
from time import monotonic
from typing import TYPE_CHECKING
from uuid import uuid4

from ...provider.entities import LLMResponse
from ...provider.provider import Provider
from ...star.star_handler import EventType
from ...tools.calculate import CALCULATE_TOOL
from ..event_stream import AgentEventStream
from ..events import (
    MessageCompleted,
    PlainOutput,
    RequestFinished,
    RequestStarted,
    RunnerEventPayload,
    RuntimeErrorInfo,
    ToolFinished,
    ToolRejected,
    ToolStarted,
    TurnStatus,
)
from ..message import Message
from ..run_context import ContextWrapper
from ..tool import FunctionTool

if TYPE_CHECKING:
    from ...star.star_manager import PluginManager

logger = logging.getLogger(__name__)


class ToolLoopAgentRunner:
    """在一个回合内逐步请求模型、执行工具，并保留最终的模型响应。"""

    MAX_STEPS_REACHED_PROMPT = (
        "工具调用轮次已用完。请停止调用工具，总结已有结果和未完成的工作。"
    )

    def __init__(
        self,
        provider: Provider,
        tools: list[FunctionTool] | None = None,
        plugin_tools: list[FunctionTool] | None = None,
        *,
        run_context: ContextWrapper | None = None,
        plugin_manager: PluginManager | None = None,
    ) -> None:
        """为本次请求建立独立的工具索引和事件流。

        Args:
            provider: 可以由多个回合共享的模型服务。
            tools: 内置工具，None 使用默认计算工具，显式传入空列表可禁用它。
            plugin_tools: 当前可用的插件工具。
            run_context: 本轮输入和可追加的协议消息。
            plugin_manager: 负责分派最终响应钩子的插件管理器。

        Raises:
            ValueError: 工具名称重复。
        """
        self.provider = provider
        self.plugin_manager = plugin_manager
        self.run_context = run_context or ContextWrapper()
        self.final_llm_resp: LLMResponse | None = None
        self._events = AgentEventStream[RunnerEventPayload]()
        self.tools: dict[str, FunctionTool] = {}
        builtin = tools if tools is not None else [CALCULATE_TOOL]
        for tool in [*builtin, *(plugin_tools or [])]:
            if tool.name in self.tools:
                raise ValueError(f"Duplicate tool: {tool.name}")
            self.tools[tool.name] = tool

    @property
    def model(self) -> str:
        """读取本轮模型名称。测试用服务以类名标识。"""
        config = getattr(self.provider, "config", None)
        return getattr(config, "deepseek_model", None) or type(self.provider).__name__

    async def run(self, messages: list[Message], max_steps: int = 4) -> LLMResponse:
        """供直接调用执行器的代码使用，消费同一个事件流并取回最终响应。

        Args:
            messages: 会原地追加回复和工具结果的协议消息。
            max_steps: 允许使用工具的轮数。

        Returns:
            本轮最终响应。

        Raises:
            RuntimeError: 模型没有给出最终回复。
        """
        self.run_context.messages = messages
        self.run_context.run_end_reason = None
        self.final_llm_resp = None
        async with aclosing(self.step_until_done(max_steps)) as responses:
            async for _ in responses:
                pass
        if self.final_llm_resp is None:
            raise RuntimeError("Agent 结束时没有最终回复。")
        return self.final_llm_resp

    async def step_until_done(
        self, max_step: int
    ) -> AsyncGenerator[RunnerEventPayload, None]:
        """在回合任务 T2 中逐轮驱动单步任务 T3。

        Args:
            max_step: 允许使用工具的轮数，耗尽后额外请求一次无工具的总结。

        Yields:
            每一步发布的模型请求、工具执行和完整消息事件。

        Raises:
            ValueError: 轮数上限小于一。
        """
        if max_step < 1:
            raise ValueError("max_step must be at least one.")
        event = self.run_context.context.event if self.run_context.context else None
        if event is not None:
            event.record_stage("ToolLoopAgentRunner.step_until_done")
        for index in range(max_step + 1):
            if event is not None and event.is_stopped():
                return
            if index == max_step:
                # 原版在预算用完后撤掉工具，让模型结合此前的工具结果写出总结。
                self.run_context.run_end_reason = "max_steps"
                self.run_context.messages.append(
                    Message(role="user", content=self.MAX_STEPS_REACHED_PROMPT)
                )
                logger.warning("[agent] 已达工具轮数上限，正在请求最终总结。")
            else:
                logger.info(
                    "[agent] 第 %s/%s 轮，正在请求模型响应。", index + 1, max_step
                )
            if event is not None:
                event.record_stage(f"ToolLoopAgentRunner.step · 第 {index + 1} 轮")
            async with aclosing(self.step()) as responses:
                async for payload in responses:
                    yield payload
            if self.final_llm_resp is not None:
                return

    async def step(self) -> AsyncGenerator[RunnerEventPayload, None]:
        """通过 AgentEventStream 启动一次单步任务。

        Yields:
            当前步骤产生的运行事件。没有正文的工具请求也会产生请求和工具事件。
        """
        async with aclosing(self._events.run(self._native_step())) as responses:
            async for payload in responses:
                yield payload
            # 和原版一样，最终正文由 step 在单步任务正常结束后发布一次。
            if self.final_llm_resp and self.final_llm_resp.completion_text:
                yield MessageCompleted(
                    content=(PlainOutput(self.final_llm_resp.completion_text),)
                )

    async def _native_step(self) -> AsyncGenerator[RunnerEventPayload, None]:
        """在 T3 请求一次模型，按调用 ID 追加工具结果，或执行最终回复钩子。

        Yields:
            携带工具调用的中间正文或工具拒绝事件。其余事件由内层方法写入同一个事件流。
        """
        context = self.run_context.context
        event = context.event if context else None
        if event is not None:
            event.record_stage("ToolLoopAgentRunner._native_step")
        messages = self.run_context.messages
        tools = (
            []
            if self.run_context.run_end_reason == "max_steps"
            else list(self.tools.values())
        )
        # 保留原版逐项消费响应的边界。Mini 当前的非流式 Provider 只交出一项。
        response = None
        async for recorded in self._recorded_responses(messages, tools):
            response = recorded
        if response is None:
            raise RuntimeError("模型请求没有返回响应。")
        if event is not None and event.is_stopped():
            return
        if response.tool_calls and self.run_context.run_end_reason == "max_steps":
            raise RuntimeError("模型在总结阶段仍请求调用工具。")
        assistant = Message(
            role="assistant",
            content=response.completion_text,
            reasoning_content=response.reasoning_content,
        )
        if response.tool_calls:
            # 保留模型生成的调用 ID，下一轮模型要靠它把结果和请求对应起来。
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
            self.final_llm_resp = response
            if self.plugin_manager is not None and event is not None:
                event.record_stage("OnLLMResponseEvent")
                await self.plugin_manager.call_event(
                    EventType.OnLLMResponseEvent, event, response
                )
                if event.is_stopped():
                    return
                assistant.content = response.completion_text
            logger.info("[agent] 收到最终回复，工具循环结束。")
            return

        # 正文可以和工具请求同时出现。T2 将正文发布到回合日志，T1 独立读取并发送。
        if response.completion_text:
            yield MessageCompleted(content=(PlainOutput(response.completion_text),))
        for call in response.tool_calls:
            if event is not None and event.is_stopped():
                return
            logger.info("[tool] 模型请求调用工具 %s。", call.name)
            tool = self.tools.get(call.name)
            if tool is None:
                result = "错误：未知工具。"
                yield ToolRejected(
                    call.id,
                    call.name,
                    call.arguments,
                    RuntimeErrorInfo("unknown_tool", result),
                    (PlainOutput(result),),
                )
            else:
                # 工具可以逐项交出结果，同一次调用只写入一条对应的 tool 消息。
                outputs = []
                async for item in self._recorded_tool_results(
                    tool, call.id, call.arguments
                ):
                    outputs.append(item)
                result = "".join(outputs)
            logger.info("[tool] 工具处理结果：%s", result)
            messages.append(Message(role="tool", content=result, tool_call_id=call.id))

    async def _recorded_tool_results(
        self, tool: FunctionTool, call_id: str, arguments: dict
    ) -> AsyncGenerator[str, None]:
        """记录一次实际工具执行的起止。

        Args:
            tool: 已匹配的工具。
            call_id: 模型指定的调用 ID。
            arguments: 模型提供的实参。

        Yields:
            用于下一轮模型请求的工具结果。
        """
        execution_id = uuid4().hex
        await self._events.emit(
            ToolStarted(execution_id, call_id, tool.name, arguments)
        )
        error = None
        try:
            if tool.takes_event:
                context = self.run_context.context
                if context is None:
                    raise RuntimeError("插件工具需要消息事件。")
                result = await tool.handler(context.event, **arguments)
            else:
                result = await tool.handler(**arguments)
            if not isinstance(result, str):
                raise TypeError("工具必须返回文本。")
        except Exception as exc:
            logger.warning("[tool] 工具 %s 执行失败：%s", tool.name, type(exc).__name__)
            result = f"错误：工具 {tool.name} 执行失败（{type(exc).__name__}）。"
            error = RuntimeErrorInfo("tool_error", result)
        yield result
        await self._events.emit(
            ToolFinished(
                execution_id,
                call_id,
                TurnStatus.FAILED if error else TurnStatus.COMPLETED,
                (PlainOutput(result),),
                error,
            )
        )

    async def _recorded_responses(
        self, messages: list[Message], tools: list[FunctionTool]
    ) -> AsyncGenerator[LLMResponse, None]:
        """为一次模型调用发布配对的开始和结束事件。

        Args:
            messages: 本次发送的完整协议消息。
            tools: 当前步骤允许模型使用的工具。

        Yields:
            模型服务返回的完整响应。
        """
        if self.run_context.context is not None:
            self.run_context.context.event.record_stage(
                "ToolLoopAgentRunner._recorded_responses"
            )
        request_id = uuid4().hex
        await self._events.emit(RequestStarted(request_id, self.model))
        started = monotonic()
        try:
            response = await self.provider.text_chat(messages, tools=tools)
        except Exception as exc:
            await self._events.emit(
                RequestFinished(
                    request_id,
                    TurnStatus.FAILED,
                    (monotonic() - started) * 1000,
                    RuntimeErrorInfo("provider_error", str(exc)),
                )
            )
            raise
        await self._events.emit(
            RequestFinished(
                request_id,
                TurnStatus.COMPLETED,
                (monotonic() - started) * 1000,
            )
        )
        yield response
