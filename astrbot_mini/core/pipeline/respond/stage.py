"""发送阶段：调用事件的统一接口，具体传输方式由平台事件子类决定。

发送行为原来就有；【第二阶段调整】通过 @register_stage 参与注册与异步初始化。
对 TerminalMessageEvent 调用 send() 会打印终端回复，阶段无须知道终端打印细节。
"""

import logging

from ...platform.astr_message_event import AstrMessageEvent
from ...star.star_handler import EventType
from ..stage import Stage, register_stage

logger = logging.getLogger(__name__)


@register_stage
class RespondStage(Stage[None]):
    """通过平台事件发送回复，使流水线不依赖具体传输实现。"""

    async def process(self, event: AstrMessageEvent) -> None:
        """把当前结果交给事件的具体 send 实现。

        Args:
            event: 提供平台发送能力且可能包含待发送结果的事件。
        """
        logger.debug("[respondStage_check] Received event:\n%s", event)
        # 调度器可以多次进入本阶段，每次只根据当前的 event.result 决定是否发送。
        if event.result is not None:
            # 多态调用：终端事件打印文本；若换成其他平台，可重写 send，流水线无须修改。
            await event.send(event.result)
            event._has_send_oper = True
            # 【第三次调整】只有 send 成功返回后，才触发新增的 after_message_sent 钩子。
            # 【第四次调整】在轨迹中标出成功发送后的钩子分派，便于区别空结果检查和实际发送。
            event.record_stage("OnAfterMessageSentEvent")
            await self.ctx.plugin_manager.call_event(
                EventType.OnAfterMessageSentEvent, event
            )
            event.clear_result()
