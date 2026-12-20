"""把内置 Agent 回合交给 Runner，并把可见的回复转交流水线。"""

import logging
from collections.abc import AsyncGenerator
from contextlib import aclosing

from .....agent.main_session import MainAgentSession
from .....platform.astr_message_event import AstrMessageEvent
from ....context import PipelineContext
from ....stage import Stage

logger = logging.getLogger(__name__)


class InternalAgentSubStage(Stage[None]):
    """衔接本地 Agent 回合和流水线的装饰、发送阶段。"""

    async def initialize(self, ctx: PipelineContext) -> None:
        """取得生命周期创建的本地 Runner。

        Args:
            ctx: 提供 Runner 和会话管理器的流水线上下文。

        Raises:
            RuntimeError: 内置 Agent 缺少 Runner。
        """
        await super().initialize(ctx)
        # 共享 Runner 只持有 Provider 和工具；每轮的可变状态由 MainAgentSession 保存。
        if ctx.agent_runner is None:
            raise RuntimeError("Internal agent requires a local runner.")
        self.runner = ctx.agent_runner

    async def process(self, event: AstrMessageEvent) -> AsyncGenerator[None, None]:
        """驱动本地回合，把每条可见回复交给下游。

        Args:
            event: 携带已校验 ProviderRequest 的原始事件。

        Yields:
            回复已写入 event.result，可以执行装饰和发送阶段的控制信号。
        """
        event.record_stage(type(self).__name__)
        session = MainAgentSession(event, self.runner, self.ctx)
        # 在消息任务里消费回合响应，提前退出时向回合与单步任务逐层传递取消。
        async with aclosing(session.run_turn()) as responses:
            while not event.is_stopped():
                try:
                    response = await anext(responses, None)
                except RuntimeError as exc:
                    logger.error(
                        "[provider] Request failed; keeping the saved history unchanged."
                    )
                    event.set_result(event.plain_result(str(exc)))
                    yield
                    return

                if response is None or event.is_stopped():
                    return
                if not response.tool_calls:
                    break
                if response.completion_text.strip():
                    event.set_result(event.plain_result(response.completion_text))
                    # 下游先发送这条中间回复，下一次推进 responses 才允许子任务执行工具。
                    yield
                    event.clear_result()
            else:
                return

        # 单步任务已运行响应钩子并提交历史。回合结束后，流水线才发送最终回复。
        event.set_result(event.plain_result(response.completion_text))
        yield
