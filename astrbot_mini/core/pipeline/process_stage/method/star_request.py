"""【第二阶段新增文件】插件调用子阶段，由原 ProcessStage 的插件执行分支拆出。

它读取唤醒阶段选中的元数据，兼容“协程中 set_result”和“生成器中 yield”两种插件写法。
【第二阶段新增能力】插件除了产出 MessageEventResult，还能产出 ProviderRequest。
这里不直接发送回复，也不自行请求模型；产出数据交给外层 ProcessStage 决定如何继续。
"""

import logging
from collections.abc import AsyncGenerator
from contextlib import aclosing

from ....message.message_event_result import MessageEventResult
from ....platform.astr_message_event import AstrMessageEvent
from ....provider.entities import ProviderRequest
from ...stage import Stage

logger = logging.getLogger(__name__)


class StarRequestSubStage(Stage[ProviderRequest | None]):
    """【第二阶段新增类】统一驱动协程插件和异步生成器插件。"""

    async def process(
        self, event: AstrMessageEvent
    ) -> AsyncGenerator[ProviderRequest | None, None]:
        """调用匹配的绑定方法，逐个交出插件结果或模型请求。

        Args:
            event: extras 中保存了待执行处理器元数据的事件。

        Yields:
            ProviderRequest 表示模型请求；None 表示纯文本回复已经放入 event.result。

        Raises:
            TypeError: 插件产出的对象既不是 MessageEventResult，也不是 ProviderRequest。
        """

        logger.debug("[starRequestSubStage_check] Received event:\n%s", event)

        for metadata in event.get_extra("activated_handlers", []):
            if event.is_stopped():
                break
            logger.info("[plugin] Executing %s.", metadata.handler_name)
            try:
                # handler 是绑定方法，self 已经绑定到插件实例；这里只传 event。
                # 调用后可能得到协程对象，也可能得到异步生成器，此时还没有执行函数体。
                output = metadata.handler(event)
                if isinstance(output, AsyncGenerator):
                    # 与调度器、ProcessStage 的 aclosing 连成清理链：外层关闭时，最内层插件生成器也会被关闭。
                    async with aclosing(output):
                        async for result in output:
                            # 插件这一层 yield 的是回复数据；保存到 event.result 后，再用 yield None 向外层发控制信号。
                            if isinstance(result, MessageEventResult):
                                event.set_result(result)
                                yield None
                            # 【第二阶段新增分支】把请求原样交回 ProcessStage，本子阶段不调用 Runner 或 SDK。
                            elif isinstance(result, ProviderRequest):
                                # 先清掉可能遗留的纯文本结果，避免模型请求分支误发送上一条回复。
                                event.clear_result()
                                yield result
                            else:
                                raise TypeError(
                                    "Plugins must yield MessageEventResult or ProviderRequest."
                                )
                            event.clear_result()
                else:
                    # 普通协程插件自行 set_result，例如 /sid；等待结束后同样让外层执行一次下游。
                    await output
                    yield None  # RECALL: 结果不通过yield传递， 而是通过 result
            finally:
                # 正常结束、发送异常或外层提前关闭时都会清理，避免下一处理器沿用旧结果。
                event.clear_result()
