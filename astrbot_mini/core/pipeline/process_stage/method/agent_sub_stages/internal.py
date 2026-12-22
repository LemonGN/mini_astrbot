"""在消息任务中打开会话、提交回合，逐条将可见输出交给下游。"""

import asyncio
from collections.abc import AsyncGenerator
from contextlib import aclosing

from .....agent.events import TurnStatus
from .....agent.runtime import AgentInput
from .....agent_output import present_turn
from .....message.components import Image, Record, Reply
from .....message.message_event_result import MessageEventResult
from .....platform.astr_message_event import AstrMessageEvent
from ....stage import Stage


class InternalAgentSubStage(Stage[None]):
    """衔接消息流水线和内置 Agent 运行时。"""

    async def process(self, event: AstrMessageEvent) -> AsyncGenerator[None, None]:
        """提交本轮输入，在消息任务 T1 逐条发送可见回复。

        Args:
            event: 触发请求的消息事件。

        Yields:
            回复已写入 event.result，调度器可以执行下游。
        """
        event.record_stage(type(self).__name__)
        # 空提及不需要开启回合。插件已有显式请求时，即使原消息没有正文也要执行。
        has_input = bool(event.message_str.strip()) or any(
            isinstance(component, (Image, Record, Reply))
            for component in event.get_messages()
        )
        if not has_input and event.get_extra("provider_request") is None:
            return
        runtime = self.ctx.agent_runtimes["astrbot"]
        session = await runtime.open_session(event.unified_msg_origin)
        turn = await session.run_turn(AgentInput(event))
        try:
            async with aclosing(present_turn(turn)) as chains:
                async for chain in chains:
                    if event.is_stopped():
                        return
                    event.set_result(MessageEventResult(chain=chain.chain))
                    yield
                    event.clear_result()
            result = await turn.result()
            if result.status == TurnStatus.CANCELLED and not event.is_stopped():
                raise asyncio.CancelledError
        finally:
            # 发送失败或下游提前停止时，关闭尚未完成的回合，连同单步任务一起回收。
            if not turn.done:
                await turn.cancel()
