"""将插件和普通聊天提交的模型请求转交给选定的 Agent。"""

from collections.abc import AsyncGenerator
from contextlib import aclosing

from ....platform.astr_message_event import AstrMessageEvent
from ....provider.entities import ProviderRequest
from ...context import PipelineContext
from ...stage import Stage
from .agent_sub_stages.internal import InternalAgentSubStage
from .agent_sub_stages.third_party import ThirdPartyAgentSubStage


class AgentRequestSubStage(Stage[None]):
    """启动时选择一个 Agent 实现，各次请求沿用相同的路由。"""

    async def initialize(self, ctx: PipelineContext) -> None:
        """构造并初始化当前配置选中的子阶段。

        Args:
            ctx: 含 Agent 类型和本地 Runner 的流水线上下文。
        """
        await super().initialize(ctx)
        self.agent_sub_stage: InternalAgentSubStage | ThirdPartyAgentSubStage
        if ctx.config.agent_runner_type == "third-party-demo":
            self.agent_sub_stage = ThirdPartyAgentSubStage()
        else:
            self.agent_sub_stage = InternalAgentSubStage()
        await self.agent_sub_stage.initialize(ctx)

    async def process(self, event: AstrMessageEvent) -> AsyncGenerator[None, None]:
        """校验请求并将子阶段的产出交回 ProcessStage。

        Args:
            event: 通过 extras 携带 ProviderRequest 的消息事件。

        Yields:
            回复已准备好，可以进入装饰与发送阶段的控制信号。

        Raises:
            TypeError: 事件未携带有效的 ProviderRequest。
        """
        event.record_stage(type(self).__name__)
        try:
            if not isinstance(event.get_extra("provider_request"), ProviderRequest):
                raise TypeError("Agent requests require a ProviderRequest.")
            # 子阶段在 yield 时把回复留在 event.result，发送结束后才恢复。
            async with aclosing(self.agent_sub_stage.process(event)) as output:
                async for _ in output:
                    yield
        finally:
            # 正常结束、发送失败或取消都会清理。插件恢复后可以再发起独立请求。
            event.clear_result()
            event.set_extra("provider_request", None)
