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
                output = metadata.handler(event, **parameters)  # 输入参数，调用 handler
                # 注意： handler 的类型是：
                #  Callable[...,Awaitable[None] | AsyncGenerator[MessageEventResult | ProviderRequest, None],]
                if isinstance(output, AsyncGenerator):  #
                    has_yielded = False
                    # 与调度器、ProcessStage 的 aclosing 连成清理链：外层关闭时，最内层插件生成器也会被关闭。
                    async with aclosing(output):
                        async for result in output:
                            has_yielded = True
                            # 插件这一层 yield 的是回复数据；保存到 event.result 后，再用 yield None 向外层发控制信号。
                            if isinstance(result, MessageEventResult):
                                # 【第三次调整】标记插件已准备回复，后续不会额外触发默认模型聊天。
                                event.set_extra("plugin_handled", True)
                                # plugin_handled 表示这条消息已经有插件产出了回复，或安排了模型请求；插件流程结束后，不需要再走框架的默认兜底处理
                                event.set_result(result)
                                yield None
                            # 【第二阶段新增分支】把请求原样交回 ProcessStage，本子阶段不调用 Runner 或 SDK。
                            elif isinstance(result, ProviderRequest):
                                event.set_extra("plugin_handled", True)
                                # 先清掉可能遗留的纯文本结果，避免模型请求分支误发送上一条回复。
                                event.clear_result()
                                yield result
                            # 【第三次调整】生成器可空产出交出控制权，也可通过 set_result() 准备回复。
                            elif (
                                result is None
                            ):  # 插件set result了， 不用在这里 set result了
                                if (
                                    event.get_result() is not None
                                ):  # 如果插件没产生结果或者模型调用，那就不置位，让外边继续进行
                                    event.set_extra("plugin_handled", True)
                                yield None
                            else:
                                raise TypeError(
                                    "Plugins must yield MessageEventResult or ProviderRequest."
                                )
                            event.clear_result()
                    # 生成器提前 return 时也交出一次下游控制权，和 AstrBot 的 call_handler 一致。
                    if not has_yielded and not event.is_stopped():
                        if event.get_result() is not None:
                            event.set_extra("plugin_handled", True)
                        yield None
                else:  # 如果是 Awaitable
                    # 普通协程插件自行 set_result，例如 /sid；等待结束后同样让外层执行一次下游。
                    # 【第三次调整】协程处理器既可设置事件结果，也可直接返回文本结果对象。
                    result = await output
                    if isinstance(result, MessageEventResult):
                        event.set_result(result)
                    elif result is not None:
                        raise TypeError(
                            "Coroutine handlers must return a result or None."
                        )
                    if event.get_result() is not None:
                        event.set_extra("plugin_handled", True)
                    yield None  # RECALL: 结果不通过yield传递， 而是通过 result
            # 【第三次调整】普通插件异常记录并回复提示，后续处理器可继续；取消不在此处吞掉。
            except Exception:
                logger.exception(
                    "[plugin] Handler %s failed.", metadata.handler_full_name
                )
                event.set_extra("plugin_handled", True)
                event.set_result(
                    event.plain_result(
                        f"Plugin handler failed: {metadata.handler_name}."
                    )
                )
                yield None
            finally:
                # 正常结束、发送异常或外层提前关闭时都会清理，避免下一处理器沿用旧结果。
                event.clear_result()  # 插件结束后， 清空 result
