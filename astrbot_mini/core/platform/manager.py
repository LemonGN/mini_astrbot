"""管理平台入口与结束信号；Mini 只保留一个终端适配器。"""

import asyncio

from .astr_message_event import AstrMessageEvent
from .sources.terminal.terminal_adapter import TerminalAdapter


class PlatformManager:
    """创建并运行终端适配器，在输入结束时通知事件总线停止。"""

    def __init__(self, event_queue: asyncio.Queue[AstrMessageEvent | None]) -> None:
        """保存供适配器提交事件的共享队列。

        Args:
            event_queue: 核心生命周期创建的队列，同时传给事件总线与平台。
        """
        self.event_queue = event_queue

    async def initialize(self) -> None:
        """创建适配器实例；此时尚未开始读取用户输入。"""
        self.adapter = TerminalAdapter(self.event_queue)

    async def run(self, demo: bool = False) -> None:
        """运行输入循环，并保证退出时提交事件总线的结束标记。

        Args:
            demo: 是否使用演示输入代替键盘输入。
        """
        try:
            await self.adapter.run(demo=demo)
        finally:
            # /quit、输入结束或异常都会经过这里。None 与普通空文本事件不同。
            # 正常退出时总线消费 None 后结束；异常退出时，生命周期会取消并回收总线任务。
            self.event_queue.put_nowait(None)
