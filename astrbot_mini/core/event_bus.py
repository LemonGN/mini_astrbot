"""消息总线：从队列取事件，创建任务，再把事件交给共享流水线。

【第二阶段调整】第一阶段逐条 await scheduler.execute()；现在分发与执行分开，
不同会话可以并发，同一会话通过锁保持处理顺序。
【第二阶段新增】_pending_tasks 持有任务及其事件，_session_locks 按 UMO 保存会话锁，
_execute() 负责单条处理，_on_task_done() 统一通知完成并归还队列计数。


a = dict.setdefault(key, default_value)
如果 key 已经存在于字典中：直接返回该 key 对应的值。忽略 default_value，不做任何修改。
如果 key 不存在于字典中：将 key: default_value 插入到字典中，并返回 default_value。

知识点： task对象可以设置 回调函数， 在调用回调函数的时候， 会把事件对象， 传参进去
知识点： task对象可以 .cancel()，可以使用 .canceled() 查看是否取消任务， 超时会自动取消任务

"""

import asyncio
import logging

from .pipeline.scheduler import PipelineScheduler
from .platform.astr_message_event import AstrMessageEvent

logger = logging.getLogger(__name__)


class EventBus:
    """分发事件并持有其执行任务，按统一会话键保证整条消息互斥。"""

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
        self._pending_tasks: dict[asyncio.Task[None], AstrMessageEvent] = {}
        # 【第二阶段新增】键使用 unified_msg_origin，同一个用户在不同平台或不同会话不会误用同一把锁。
        # 会话锁
        self._session_locks: dict[str, asyncio.Lock] = {}

    async def _execute(self, event: AstrMessageEvent, lock: asyncio.Lock) -> None:
        """【第二阶段新增】在会话锁中执行一条事件，并记录失败状态。

        完成通知与队列计数由 _on_task_done 统一处理，而不是在此协程中处理。

        Args:
            event: 本任务负责处理的事件。
            lock: 同一 UMO 的所有事件任务共用的锁。
        """
        try:
            # 原版 AstrBot 在 Agent 请求路径中加锁，范围更窄；本教学版特意锁住整条消息。
            # 锁从读取历史前一直持有到流水线结束；同会话后续消息在这里等待，其他会话可继续处理。
            # /reset 也经过这把锁，避免它清空后，较早的模型请求又把旧历史保存回来。
            async with lock:  # 等着拿到钥匙
                logger.info("[event_bus] Dispatching %s", event.unified_msg_origin)
                await self.scheduler.execute(event)
        # 取消属于退出控制流，需要向上传播；不能把它当成一次可继续聊天的普通业务错误吞掉。
        except asyncio.CancelledError:
            event.error = "Message processing was cancelled."
            raise
        except Exception as exc:
            event.error = str(exc)
            logger.error("[error] Message processing failed: %s", exc)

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
        # completed 只表示处理已经结束，成功、失败、取消都应唤醒等待它的终端。
        event.completed.set()   # 告诉platform可以输入下一句话了， 这是个 asyncio.Event 
        # 这里归还一条普通事件的队列未完成计数；与唤醒终端的 completed 是两套独立机制。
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
                # 同一 UMO(unified_msg_origin)  复用已有锁。字典保存的是长期共享锁，不能每次给相同会话换一把。
                lock = self._session_locks.setdefault(
                    event.unified_msg_origin, asyncio.Lock()
                )
                # 知识点  setdefault  的用法，
                # 【第二阶段调整】不在分发循环里 await 单条流水线；创建任务后继续接收消息，才有跨会话并发。
                task = asyncio.create_task(self._execute(event, lock))  
                # 注意， 这个任务是_execute(event, lock)， 内容是等到拿到钥匙了再去 sheduler.process 这个事件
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
