"""演示流水线将执行权交给独立 Agent 时的边界。"""

from collections.abc import AsyncGenerator
from typing import cast

from .....agent.runners.third_party_demo import ThirdPartyDemoRunner
from .....platform.astr_message_event import AstrMessageEvent
from .....provider.entities import ProviderRequest
from .....star.star_handler import EventType
from ....context import PipelineContext
from ....stage import Stage


class ThirdPartyAgentSubStage(Stage[None]):
    """委托演示 Runner 执行 Agent 请求，再交回统一回复。"""

    async def initialize(self, ctx: PipelineContext) -> None:
        """初始化演示用的独立 Agent。

        Args:
            ctx: 提供插件钩子的共享上下文。
        """
        await super().initialize(ctx)
        self.runner = ThirdPartyDemoRunner()

    async def process(self, event: AstrMessageEvent) -> AsyncGenerator[None, None]:
        """保持请求与响应的插件钩子，并交出 Agent 的回复。

        Args:
            event: 携带已校验 ProviderRequest 的事件。

        Yields:
            回复已经写入 event.result 的控制信号。
        """
        event.record_stage(type(self).__name__)
        request = cast(ProviderRequest, event.get_extra("provider_request"))
        await self.ctx.plugin_manager.call_event(
            EventType.OnLLMRequestEvent, event, request
        )
        if event.is_stopped():
            return

        # 这一支把 Agent 执行委托出去，只用演示 Runner 需要的本轮提示词。
        # 因此它不读写本地会话历史，也不触发 Mini 的工具循环。
        response = await self.runner.run(request.prompt)
        await self.ctx.plugin_manager.call_event(
            EventType.OnLLMResponseEvent, event, response
        )
        if event.is_stopped():
            return
        event.set_result(event.plain_result(response.completion_text))
        yield
