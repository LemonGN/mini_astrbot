"""单步任务向回合任务逐条交付运行事件。"""

import asyncio
from collections.abc import AsyncGenerator
from typing import Generic, TypeVar

TEvent = TypeVar("TEvent")


class AgentEventStream(Generic[TEvent]):
    """每次只交付一项，读取方继续迭代时才恢复单步任务。"""

    def __init__(self) -> None:
        self.active = False
        self._queue: asyncio.Queue[tuple[TEvent, asyncio.Future[None]]] = asyncio.Queue(
            maxsize=1
        )

    async def emit(self, response: TEvent) -> None:
        """交出一条事件并等待回合任务确认。

        Args:
            response: 单步任务内产生的模型或工具事件。
        """
        if not self.active:
            raise asyncio.CancelledError
        acknowledged = asyncio.get_running_loop().create_future()
        await self._queue.put((response, acknowledged))
        await acknowledged

    async def run(
        self, source: AsyncGenerator[TEvent, None]
    ) -> AsyncGenerator[TEvent, None]:
        """启动单步任务 T3，同时等待下一项和任务结束，退出时清理仍在运行的任务。

        Args:
            source: 执行器的 _native_step() 异步生成器。

        Yields:
            按发生顺序交给回合任务 T2 的事件。

        Raises:
            RuntimeError: 上一步仍在运行。
        """
        if self.active:
            raise RuntimeError("A runner step is already being consumed")
        self.active = True

        async def produce() -> None:
            try:
                async for response in source:
                    await self.emit(response)
            finally:
                await source.aclose()

        producer = asyncio.create_task(
            produce(), name="ToolLoopAgentRunner._native_step"
        )
        receiving = None
        try:
            while True:
                receiving = asyncio.create_task(self._queue.get())
                done, _ = await asyncio.wait(
                    {producer, receiving}, return_when=asyncio.FIRST_COMPLETED
                )
                if receiving in done:
                    response, acknowledged = receiving.result()
                    # T2 继续取下一项时才确认。这里无需等待消息任务 T1 完成平台发送。
                    yield response
                    if not acknowledged.done():
                        acknowledged.set_result(None)
                else:
                    await producer
                    break
        finally:
            self.active = False
            if receiving is not None:
                receiving.cancel()
            producer.cancel()
            await asyncio.gather(
                producer,
                *([receiving] if receiving is not None else []),
                return_exceptions=True,
            )
            while not self._queue.empty():
                _, acknowledged = self._queue.get_nowait()
                acknowledged.cancel()
