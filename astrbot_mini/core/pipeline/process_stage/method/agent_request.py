"""将普通聊天与插件请求交给已注册的 Agent 运行时。"""

from collections.abc import AsyncGenerator
from contextlib import aclosing

from ....platform.astr_message_event import AstrMessageEvent
from ...context import PipelineContext
from ...stage import Stage
from .agent_sub_stages.internal import InternalAgentSubStage


class AgentRequestSubStage(Stage[None]):
    """选择 Agent 子阶段并逐次转发它的输出。"""

    async def initialize(self, ctx: PipelineContext) -> None:
        """初始化内置 Agent 子阶段。"""
        await super().initialize(ctx)
        self.runtime_sub_stage = InternalAgentSubStage()
        await self.runtime_sub_stage.initialize(ctx)

    async def process(self, event: AstrMessageEvent) -> AsyncGenerator[None, None]:
        """转发当前请求的回复信号，退出时清理请求。

        Args:
            event: 普通消息，或通过 provider_request 携带插件请求的事件。

        Yields:
            本次结果已准备好，可以进入装饰和发送阶段。
        """
        event.record_stage(type(self).__name__)
        try:
            async with aclosing(self.runtime_sub_stage.process(event)) as responses:
                async for _ in responses:
                    yield
        finally:
            event.clear_result()
            event.set_extra("provider_request", None)
