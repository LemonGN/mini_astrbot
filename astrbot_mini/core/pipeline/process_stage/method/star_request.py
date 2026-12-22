"""【第二阶段新增文件】插件调用子阶段，由原 ProcessStage 的插件执行分支拆出。

它读取唤醒阶段选中的元数据，兼容“协程中 set_result”和“生成器中 yield”两种插件写法。
【第二阶段新增能力】插件除了产出 MessageEventResult，还能产出 ProviderRequest。
这里不直接发送回复，也不自行请求模型；产出数据交给外层 ProcessStage 决定如何继续。
"""

import logging
from collections.abc import AsyncGenerator, Callable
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

        【第四次调整】补充插件执行伪代码：
            依优先级遍历命中的处理器 → 读取各自的参数 → 调用绑定方法
            若是协程 → 等待完成 → 收集结果 → yield 控制信号
            若是异步生成器 → 逐次读取插件产出
                回复对象 → 写入 event.result → yield 控制信号
                模型请求 → 清掉上一条回复 → yield 请求对象给 ProcessStage
                None → 使用插件已设置的结果 → yield 控制信号
            异常时准备错误回复 → yield 控制信号
            每个处理器结束或中断时清理 event.result

        Args:
            event: extras 中保存了待执行处理器元数据的事件。

        Yields:
            ProviderRequest 表示模型请求；None 表示纯文本回复已经放入 event.result。

        Raises:
            TypeError: 插件产出的对象既不是 MessageEventResult，也不是 ProviderRequest。
        """

        # 【第四次调整】实际进入插件子阶段时才记录轨迹。
        event.record_stage(type(self).__name__)
        logger.debug("[starRequestSubStage_check] Received event:\n%s", event)

        for metadata in event.get_extra(
            "activated_handlers", []
        ):  # 对每一个 handlerMetadata
            if event.is_stopped():
                break
            logger.info("[plugin] Executing %s.", metadata.handler_name)
            try:
                # handler 是绑定方法，self 已由插件实例绑定；调用参数见下方本轮调整。
                # 调用后可能得到协程对象，也可能得到异步生成器，此时还没有执行函数体。
                # 【第三次调整】调用扩展为 handler(event, **parameters)，不再只传 event。
                parameters = event.get_extra("handlers_parsed_params", {}).get(
                    metadata.handler_full_name, {}
                )
                async with aclosing(
                    call_handler(event, metadata.handler, **parameters)
                ) as outputs:
                    async for result in outputs:
                        if isinstance(result, ProviderRequest):
                            event.clear_result()
                            yield result
                        else:
                            if isinstance(result, MessageEventResult):
                                event.set_result(result)
                            elif result is not None:
                                raise TypeError(
                                    "Expected a message result or a provider request."
                                )
                            yield None
                        event.clear_result()
            # 【第三次调整】处理器出错时回复并停止传播；取消不在此处吞掉。
            except Exception:
                logger.exception(
                    "[plugin] Handler %s failed.", metadata.handler_full_name
                )
                if event.is_at_or_wake_command and not event.is_stopped():
                    event.set_result(
                        event.plain_result(
                            f"Plugin handler failed: {metadata.handler_name}."
                        )
                    )
                    yield None
                event.stop_event()
                return
            finally:
                # 正常结束、发送异常或外层提前关闭时都会清理，避免下一处理器沿用旧结果。
                event.clear_result()  # 插件结束后， 清空 result


async def call_handler(
    event: AstrMessageEvent, handler: Callable, /, **parameters
) -> AsyncGenerator[MessageEventResult | ProviderRequest | None, None]:
    """将协程的返回值和异步生成器的产出统一交给下游处理。

    Args:
        event: 正在处理的消息事件。
        handler: 唤醒阶段选中的插件绑定方法。
        **parameters: 为当前处理器解析出的参数。

    Yields:
        逐个交出插件结果。若异步生成器没有产出且事件仍在处理，则补发一次空信号。
    """
    output = handler(event, **parameters)
    if not isinstance(output, AsyncGenerator):
        yield await output
        return
    has_yielded = False
    async with aclosing(output):
        async for result in output:
            has_yielded = True
            yield result
    if not has_yielded and not event.is_stopped():
        yield None
