"""流水线第三站：统一修改待发送回复的展示样式。

无论回复来自插件还是 Agent，都经过此阶段；前面的历史保存不受这里的文本修改影响。
"""

from ...platform.astr_message_event import AstrMessageEvent
from ..stage import Stage


class ResultDecorateStage(Stage):
    """为待发送文本添加配置中的机器人名称。"""

    async def process(self, event: AstrMessageEvent) -> None:
        """修改事件中的结果文本，把实际发送工作留给 RespondStage。

        Args:
            event: 已完成处理且可能包含待发送结果的事件。
        """
        # 某些命令可能不产出回复，此时直接跳过；这里操作的是结果，而不是历史消息。
        if event.result is not None:
            event.result.text = f"[{self.ctx.config.bot_name}] {event.result.text}"
