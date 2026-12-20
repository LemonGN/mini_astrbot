"""把子任务产生的 Agent 响应交给调用方逐条消费。"""

import asyncio
from collections.abc import AsyncGenerator, Awaitable, Callable, Coroutine
from typing import Any

from ..provider.entities import LLMResponse

EmitResponse = Callable[[LLMResponse], Awaitable[None]]


async def run_response_task(
    work: Callable[[EmitResponse], Coroutine[Any, Any, LLMResponse | None]],
    *,
    name: str,
) -> AsyncGenerator[LLMResponse, None]:
    """创建回合或单步任务，并负责回收它。

    Args:
        work: 接收中间响应回调的协程函数，可返回一个最终响应。
        name: 可在 asyncio 任务和调试器中查看的名称。

    Yields:
        中间响应，以及子任务返回的最终响应。
    """
    pending: asyncio.Queue[tuple[LLMResponse, asyncio.Future[None]] | None] = (
        asyncio.Queue()
    )

    async def emit(response: LLMResponse) -> None:
        """交出一条中间响应，并等调用方处理后再继续。

        Args:
            response: 子任务产生的中间响应。
        """
        acknowledged = asyncio.get_running_loop().create_future()
        pending.put_nowait((response, acknowledged))
        await acknowledged

    task = asyncio.create_task(work(emit), name=name)
    # 即使任务在协程开始前被取消，也要唤醒等待响应的调用方。
    task.add_done_callback(lambda _: pending.put_nowait(None))
    try:
        while (item := await pending.get()) is not None:
            response, acknowledged = item
            yield response
            if not acknowledged.done():
                acknowledged.set_result(None)
        # await 将子任务的异常传回调用方。正常的最终结果在子任务已退出后才交付。
        final_response = await task
        if final_response is not None:
            yield final_response
    finally:
        # 提前关闭生成器不会确认待消费的响应，而是取消正在生产响应的任务。
        if not task.done():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)
