"""消息总线负责从队列取出事件，直接为每条消息创建流水线任务。

同一会话的普通插件可以并发处理。需要读写对话历史的 Agent 回合
在 AgentSession.run_turn 内串行执行，锁一直持有到回合收尾。
"""

import asyncio
import logging

from .pipeline.scheduler import PipelineScheduler
from .platform.astr_message_event import AstrMessageEvent

logger = logging.getLogger(__name__)


class EventBus:
    """分发事件并持有正在执行的流水线任务。"""

    def __init__(
        self,
        event_queue: asyncio.Queue[AstrMessageEvent | None],
        scheduler: PipelineScheduler,
    ) -> None:
        """连接共享队列与已初始化的流水线。

        Args:
            event_queue: 平台提交标准事件的队列，None 是正常结束的哨兵。
            scheduler: 所有事件共享的调度器，单条处理状态保存在事件上。
        """
        self.event_queue = event_queue
        self.scheduler = scheduler
        # 【第二阶段新增】任务 → 事件的映射既保存强引用，也让完成回调找到该通知哪一条消息。
        # 悬而未决的任务（把事件交给流水阶段调度器后会创建 task）
        self._pending_tasks: dict[
            asyncio.Task[None], AstrMessageEvent
        ] = {}  # 方便在回调里根据task拿到event

    def _on_task_done(self, task: asyncio.Task[None]) -> None:
        """【第二阶段新增】回收任务引用，并对成功、失败和取消统一通知完成。

        Args:
            task: 已结束的事件任务，包括尚未开始执行协程就被取消的任务。
        """
        # 【第二阶段新增】将完成通知放在任务回调中，而不是只放在 _execute 的 finally 中。
        # 任务可能在协程第一行执行前就被取消；此时协程内部的 finally 根本没有机会运行。
        event = self._pending_tasks.pop(task)
        if task.cancelled():  # 调用 .cancel() 方法或者任务超时，会导致这里是True
            event.error = "Message processing was cancelled."
        elif (exc := task.exception()) is not None:
            event.error = str(exc)
            logger.error("[error] Message processing failed: %s", exc)
        # completed 只表示处理已经结束，成功、失败、取消都应唤醒等待它的终端。
        event.completed.set()
        self.event_queue.task_done()  # 配合.join()使用， await queue.join() 就是在等待“未完成数量变成零”。如果少调用一次 task_done()，计数就无法归零，`join()` 会一直等待

    async def dispatch(self) -> None:
        """取事件并创建任务，正常结束时排空，异常退出时取消并回收在途任务。

        第一阶段直接等待单条事件执行完成；现在只把具体执行交给子任务，继续消费队列。
        """
        input_ended = False
        try:
            while True:
                # 队列为空时暂停本协程并让出执行权，从而避免忙等；取到事件只代表出队，还没有处理完成。
                event = await self.event_queue.get()
                # 哨兵本身没有事件任务，因此在这里单独 task_done；之前创建的消息任务还要继续排空。
                if event is None:  # platform 往队列里放入None会导致 EventBus 停止运行
                    self.event_queue.task_done()
                    input_ended = True
                    break
                # 每条消息在自己的任务中进入流水线。等待模型期间，同会话的命令仍能执行。
                event.trace.record("config_routed", config_name="default")
                task = asyncio.create_task(self.scheduler.execute(event))
                # 持有任务强引用直到完成，避免只创建任务却丢失管理它的入口。
                self._pending_tasks[task] = event
                # 回调在任务结束后由事件循环调用一次，负责移除引用、通知完成和归还计数。
                # 这里不用 await， 而是绑定回调， dispatch函数继续下轮循环，准备“接客”
                # 调度器处理完了这个事件就会回来， 调用回调函数
                task.add_done_callback(self._on_task_done)  # 注册回调
        finally:
            # 输入正常结束就等待在途任务；总线因异常或取消退出时则先取消它们。
            if not input_ended:
                for task in self._pending_tasks:
                    task.cancel()
            # 退出前等待子任务收尾，确保插件生成器的 finally 执行后，生命周期才去卸载插件。
            await asyncio.gather(*self._pending_tasks, return_exceptions=True)
