"""流水线第一站：规范化文本、过滤空消息，并查找命令处理器。

终端示例只模拟私聊，非空普通消息可以直接进入聊天流程；这里不需要群聊唤醒词、
提及机器人等额外规则。命令匹配只选择处理器，真正调用留给 ProcessStage。
"""

from ...platform.astr_message_event import AstrMessageEvent
from ..stage import Stage


class WakingCheckStage(Stage):
    """允许非空终端私聊继续处理，并为斜杠命令选择插件方法。"""

    async def process(self, event: AstrMessageEvent) -> None:
        """更新事件文本和命令处理器，空消息则设置停止标记。

        Args:
            event: 当前入站事件，其底层消息文本和 activated_handler 会在这里更新。
        """
        # 直接更新底层消息，后续阶段和插件读取到的都是同一份去除首尾空白的文本。
        text = event.message_obj.message_str.strip()
        event.message_obj.message_str = text
        if not text:
            # 只标记停止，是否跳过后续阶段由调度器统一判断。
            event.stop_event()
            return
        if text.startswith("/"):
            # /helloworld 你好 只用第一个单词匹配；完整文本仍保留给插件读取参数。
            command_name = text.split()[0][1:]
            # 未知命令得到 None，后续 ProcessStage 会给出提示，而不会请求模型。
            event.activated_handler = self.ctx.plugin_manager.handlers.get(command_name)
