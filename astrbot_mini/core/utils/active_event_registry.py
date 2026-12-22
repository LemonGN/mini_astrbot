"""按消息来源登记正在执行的事件，供重置命令停止旧请求。"""

import asyncio
from collections.abc import Iterator
from contextlib import contextmanager

from ..agent.tool import current_event
from ..platform.astr_message_event import AstrMessageEvent


class ActiveEventRegistry:
    """每个机器人实例管理自己的在途消息。"""

    def __init__(self) -> None:
        self._active: dict[str, dict[int, tuple[AstrMessageEvent, asyncio.Task]]] = {}

    @contextmanager
    def event_context(self, event: AstrMessageEvent) -> Iterator[None]:
        """登记流水线任务，并将当前事件绑定到该任务和它派生的子任务。

        Args:
            event: 当前进入流水线的消息。

        Yields:
            当前事件的处理范围。
        """
        task = asyncio.current_task()
        assert task is not None
        umo = event.unified_msg_origin
        active = self._active.setdefault(umo, {})
        active[id(event)] = (event, task)
        token = current_event.set(event)
        try:
            yield
        finally:
            current_event.reset(token)
            active.pop(id(event), None)
            if not active:
                self._active.pop(umo, None)

    def stop_all(self, umo: str, *, exclude: AstrMessageEvent) -> None:
        """阻止旧回合在重置后再次写回历史。

        Args:
            umo: 要清理的统一消息来源。
            exclude: 发起重置的命令事件。
        """
        for event, task in self._active.get(umo, {}).values():
            if event is not exclude:
                event.stop_event()
                task.cancel()
