"""事件总线：从共享队列取出标准事件，逐条交给流水线处理。

它是平台层与处理层之间的衔接点，只依赖统一事件接口，无须解析终端输入。
Mini 版刻意串行处理，便于按日志顺序跟踪一条消息，也不需要额外的会话锁。
"""

import asyncio

from .pipeline.scheduler import PipelineScheduler
from .platform.astr_message_event import AstrMessageEvent


class EventBus:
    """串行分发事件，并通知平台每条消息何时处理结束。"""

    def __init__(
        self,
        event_queue: asyncio.Queue[AstrMessageEvent | None],
        scheduler: PipelineScheduler,
    ) -> None:
        """保存生产端与消费端共用的队列，以及负责消息处理的调度器。

        Args:
            event_queue: 平台提交事件的队列，None 表示输入已结束。
            scheduler: 依次执行流水线阶段的调度器。
        """
        self.event_queue = event_queue
        self.scheduler = scheduler

    async def dispatch(self) -> None:
        """持续等待并处理事件，收到 None 时结束分发。

        单条消息处理失败时记录错误，并同样唤醒等待完成的终端适配器；
        适配器随后检查 event.error，将失败继续传回应用入口。
        """
        while True:
            # 队列为空时 await 会让出执行权，而不是阻塞整个事件循环。
            event = await self.event_queue.get()
            try:
                if event is None:
                    return
                print(f"[event_bus] Dispatching {event.unified_msg_origin}")
                try:
                    await self.scheduler.execute(event)
                except Exception as exc:
                    event.error = str(exc)
                    print(f"[error] Message processing failed: {exc}")
                finally:
                    # completed 是“这条消息已处理结束”的通知，失败也必须通知，
                    # 否则终端会一直卡在 event.completed.wait()，无法退出。
                    event.completed.set()
            finally:
                # 每次 get 都对应一次 task_done，结束标记也要计入。
                # 它维护队列的未完成计数，与单条事件的 completed 通知用途不同。
                self.event_queue.task_done()
