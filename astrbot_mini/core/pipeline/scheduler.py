"""按照显式顺序执行阶段，并在生成器暂停时先处理它后面的阶段。

例如 ProcessStage 每产出一条回复，调度器就先执行“装饰 -> 发送”，完成后再回到
ProcessStage 继续取下一条。这个递归过程使插件可以连续 yield 多条独立回复。
"""

from collections.abc import AsyncGenerator
from contextlib import aclosing

from ..platform.astr_message_event import AstrMessageEvent
from .context import PipelineContext
from .stage_order import STAGES_ORDER


class PipelineScheduler:
    """为普通协程串联后续阶段，为异步生成器的每次产出执行一次后续阶段。"""

    def __init__(self, context: PipelineContext) -> None:
        """按声明顺序创建阶段实例，并为它们传入同一个上下文。

        Args:
            context: 流水线共享的配置、插件管理器、会话管理器和 Agent。
        """
        # 这里只创建对象，不处理消息；真正的阶段调用发生在 execute() 中。
        self.stages = [stage_type(context) for stage_type in STAGES_ORDER]

    async def execute(self, event: AstrMessageEvent, from_stage: int = 0) -> None:
        """从指定阶段开始处理事件，直到阶段结束或事件被停止。

        Args:
            event: 同一条入站消息及其处理状态，递归调用始终传递同一个对象。
            from_stage: 本次执行的起始索引；递归时加一，以处理当前阶段的后续阶段。
        """
        # 到达列表末尾意味着一次下游处理完成；stopped 则要求立即停止继续传播。
        if from_stage >= len(self.stages) or event.stopped:
            return
        stage = self.stages[from_stage]
        print(f"[pipeline] {type(stage).__name__}")
        operation = stage.process(event)
        if isinstance(operation, AsyncGenerator):
            # aclosing 保证正常结束、break 或下游异常时都关闭这个生成器，
            # 使生成器中的 finally 有机会释放资源，而不依赖垃圾回收的时机。
            async with aclosing(operation):
                async for _ in operation:
                    # yield 的值本身不承载回复；回复已经写进共享的 event.result。
                    if event.stopped:
                        break
                    await self.execute(event, from_stage + 1)
                    # 下游也可能停止事件。此时直接关闭生成器，不能恢复 yield 后
                    # 的普通代码，否则已停止的插件仍可能继续执行副作用或产出回复。
                    if event.stopped:
                        break
        else:
            # 调用 async def 只得到协程对象，await 才驱动它执行到完成。
            await operation
            if event.stopped:
                print("[pipeline] Event stopped; skipping remaining stages.")
                return
            await self.execute(event, from_stage + 1)
