"""本地 Agent 回合的执行边界。一个会话实例只负责一次模型请求回合。"""

from abc import ABC, abstractmethod
from collections.abc import AsyncGenerator
from contextlib import aclosing

from ..platform.astr_message_event import AstrMessageEvent
from ..provider.entities import LLMResponse
from .event_stream import EmitResponse, run_response_task
from .message import Message
from .runners.tool_loop_agent_runner import ToolLoopAgentRunner


class AgentSession(ABC):
    """在消息任务和回合任务之间建立响应流。"""

    def __init__(self, event: AstrMessageEvent) -> None:
        """保存回合触发事件。

        Args:
            event: 本次 Agent 请求对应的原始事件。
        """
        self.event = event

    def run_turn(self) -> AsyncGenerator[LLMResponse, None]:
        """在消息任务中准备回合响应流。

        Returns:
            首次推进时启动回合任务的异步生成器。
        """
        self.event.record_stage("AgentSession.run_turn")
        return run_response_task(
            self.execute_turn, name="NativeAgentSession.execute_turn"
        )

    @abstractmethod
    async def execute_turn(self, emit: EmitResponse) -> LLMResponse | None:
        """执行回合，使用回调交出中间响应。

        Args:
            emit: 交付中间响应并等待确认的回调。

        Returns:
            最终响应，或停止时的 None。
        """


class NativeAgentSession(AgentSession):
    """组织准备、模型与工具循环、收尾三个阶段。"""

    def __init__(
        self, event: AstrMessageEvent, runner: ToolLoopAgentRunner, max_steps: int
    ) -> None:
        """保存本轮事件和执行所需的共享服务。

        Args:
            event: 触发本轮的原始事件。
            runner: 执行模型与工具循环的共享 Runner。
            max_steps: 本轮允许的模型调用次数。
        """
        super().__init__(event)
        self.runner = runner
        self.max_steps = max_steps

    @abstractmethod
    async def _prepare_turn(self) -> list[Message] | None:
        """准备首轮模型请求的协议消息。

        Returns:
            本轮独立的消息列表。请求已停止时返回 None。
        """

    @abstractmethod
    async def persist_llm_response(self, response: LLMResponse) -> None:
        """处理最终响应并提交完整历史。

        Args:
            response: 模型或步数限制生成的最终响应。
        """

    async def execute_turn(self, emit: EmitResponse) -> LLMResponse | None:
        """在回合任务中准备请求、驱动 Runner 并完成收尾。

        Args:
            emit: 将中间响应交给流水线，并等待流水线准备继续的回调。

        Returns:
            正常完成时返回最终响应，事件停止时返回 None。
        """
        self.event.record_stage("NativeAgentSession.execute_turn")
        if self.event.is_stopped():
            return self._finish_turn(None)
        messages = await self._prepare_turn()
        final_response = None
        if messages is not None and not self.event.is_stopped():
            async with aclosing(
                self.runner.step_until_done(messages, self.max_steps, session=self)
            ) as responses:
                async for response in responses:
                    if self.event.is_stopped():
                        break
                    if not response.tool_calls:
                        final_response = response
                        break
                    # 单步任务和回合任务依次等待确认，直到消息任务发完中间回复。
                    await emit(response)
        return self._finish_turn(final_response)

    def _finish_turn(self, response: LLMResponse | None) -> LLMResponse | None:
        """检查回合是否得到可交还给流水线的最终响应。

        Args:
            response: 模型循环产生的最终响应。

        Returns:
            成功时返回最终响应，事件停止时返回 None。

        Raises:
            RuntimeError: 回合仍有效，但执行器未交出最终响应。
        """
        self.event.record_stage("NativeAgentSession._finish_turn")
        if self.event.is_stopped():
            return None
        if response is None:
            raise RuntimeError("Agent ended without a final response.")
        return response
