"""平台适配器的公共部分：只负责把标准事件放进队列。"""

# 【第一阶段已有】平台提交队列的接口保持不变；【第二阶段调整】消费端改为创建事件任务。
# put_nowait 只完成入队，既不会直接调用调度器，也不保证消息已处理。
import asyncio

from .astr_message_event import AstrMessageEvent


class Platform:
    """定义事件提交入口，具体平台负责接收输入和构造对应的事件。"""

    def __init__(self, event_queue: asyncio.Queue[AstrMessageEvent | None]) -> None:
        """绑定核心生命周期创建的共享队列。

        Args:
            event_queue: 由 EventBus 消费的同一个队列，不应为平台另建副本。
        """
        self.event_queue = event_queue

    def commit_event(self, event: AstrMessageEvent) -> None:
        """提交事件，让事件总线在获得调度机会后进行处理。

        Args:
            event: 平台已经包装好的消息事件，包含输入数据及初始处理状态。
        """
        # 当前队列没有容量上限，put_nowait 只完成入队，不会等待处理完成。
        # 终端适配器会另外等待 event.completed；此处不直接执行流水线。
        self.event_queue.put_nowait(event)
