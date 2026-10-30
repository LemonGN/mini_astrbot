"""流水线最后一站：把已经准备和装饰好的结果交给平台发送。"""

from ...platform.astr_message_event import AstrMessageEvent
from ..stage import Stage


class RespondStage(Stage):
    """通过事件的统一发送接口完成回复，不关心底层平台的输出方式。"""

    async def process(self, event: AstrMessageEvent) -> None:
        """调用当前事件的平台实现，发送已有的待发送结果。

        Args:
            event: 包含待发送结果的事件，具体类型决定 send() 如何发送。
        """
        if event.result is not None:
            # 本例实际调用 TerminalMessageEvent.send() 打印文本；
            # 换成其他平台时，这个阶段仍可保持相同的调用方式。
            await event.send(event.result)
