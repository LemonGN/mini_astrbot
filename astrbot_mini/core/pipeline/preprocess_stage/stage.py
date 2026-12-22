"""【第四次调整】新增文件。为后续插件和 Agent 准备跨平台一致的文本。"""

from ...platform.astr_message_event import AstrMessageEvent
from ..stage import Stage, register_stage


@register_stage
class PreProcessStage(Stage[None]):
    """将纯文本负载的换行统一成 LF。"""

    async def process(self, event: AstrMessageEvent) -> None:
        """更新事件引用的消息正文，保留换行及正文内部的空白。

        Args:
            event: 已完成所有入站检查的消息。
        """
        # 先替换 CRLF，再处理单独的 CR，否则 Windows 的一次换行会变成两次。
        # 唤醒阶段已完成命令匹配，已解析的参数保持当时的取值。
        event.message_obj.message_str = event.message_str.replace("\r\n", "\n").replace(
            "\r", "\n"
        )
