"""处理分流：把插件输出和普通聊天路由到对应的子阶段。

【第二阶段调整】第一阶段直接在此调用插件、读写历史、运行 Agent；现在本阶段只做协调。
【第二阶段新增】StarRequestSubStage 负责插件调用，AgentRequestSubStage 负责模型请求。
插件可以直接提供请求，普通聊天则由主会话准备请求。
本层的空 yield 交出执行权，真正的回复数据已存入 event.result。
"""

from collections.abc import AsyncGenerator
from contextlib import aclosing

from ...platform.astr_message_event import AstrMessageEvent
from ...provider.entities import ProviderRequest
from ..context import PipelineContext
from ..stage import Stage, register_stage
from .method.agent_request import AgentRequestSubStage
from .method.star_request import StarRequestSubStage


@register_stage
class ProcessStage(Stage[None]):
    """协调插件调用与 Agent 请求，把准备好的结果交给后续阶段。"""

    async def initialize(self, ctx: PipelineContext) -> None:
        """【第二阶段新增】创建两个子阶段并注入同一组共享服务。

        Args:
            ctx: 生命周期组装的流水线上下文。
        """
        # 先由 Stage 保存 ctx；两个子阶段也注入同一个上下文，不另建管理器。
        await super().initialize(ctx)
        self.agent_sub_stage = AgentRequestSubStage()
        self.star_request_sub_stage = StarRequestSubStage()
        await self.agent_sub_stage.initialize(ctx)
        await self.star_request_sub_stage.initialize(ctx)

    async def process(self, event: AstrMessageEvent) -> AsyncGenerator[None, None]:
        """先执行已激活的处理器，再判断是否需要默认模型回复。

        Args:
            event: 完成唤醒匹配的事件。

        Yields:
            交给调度器的控制信号。实际回复保存在 event.result 中。
        """
        if event.get_extra("activated_handlers"):
            async with aclosing(self.star_request_sub_stage.process(event)) as outputs:
                async for response in outputs:
                    if isinstance(response, ProviderRequest):
                        # 插件显式请求模型，即使之前发送过进度提示也要执行。
                        event.set_extra("provider_request", response)
                        yielded = False
                        async with aclosing(
                            self.agent_sub_stage.process(event)
                        ) as agent:
                            async for _ in agent:
                                yielded = True
                                yield
                        if not yielded:
                            yield
                    else:
                        yield
                    if event.is_stopped():
                        return

        # 与原版一致，默认回复取决于是否实际发送过消息、是否唤醒和插件控制标记。
        if (
            event.is_stopped()
            or event._has_send_oper
            or not event.is_at_or_wake_command
            or event.call_llm
        ):
            return
        async with aclosing(self.agent_sub_stage.process(event)) as responses:
            async for _ in responses:
                yield
