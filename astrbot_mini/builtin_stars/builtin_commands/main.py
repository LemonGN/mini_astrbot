"""通过 Star 插件机制实现 /help、/sid 和 /reset 三个内置命令。

这些命令和独立插件使用同一套加载、匹配、执行流程。命令方法只准备结果，
后续 ResultDecorateStage 统一添加机器人名称，RespondStage 负责发送。
"""

from ...core.message.message_event_result import MessageEventResult
from ...core.platform.astr_message_event import AstrMessageEvent
from ...core.star.base import Star
from ...core.star.filter import command


class Main(Star):
    """提供基础命令，继承 Star 后直接使用 self.context 中的共享服务。"""

    @command("help")
    async def help(self, event: AstrMessageEvent) -> None:
        """准备帮助文本，包括固定说明和实际加载成功的命令列表。

        Args:
            event: 当前 /help 消息事件，回复保存在事件上交给后续阶段发送。
        """
        # set_result 只保存 MessageEventResult，不在这里调用平台的发送接口。
        # commands 来自 PluginManager，独立插件的命令也会包含在动态列表中。
        event.set_result(
            MessageEventResult(
                "/help：帮助；/sid：会话信息；/reset：清空历史；/quit：退出。\n"
                f"已加载命令：{'、'.join('/' + name for name in self.context.commands)}。\n"
                "普通消息交给当前配置的模型；输入 calc 12 + 30 可观察工具调用。"
            )
        )

    @command("sid")
    async def sid(self, event: AstrMessageEvent) -> None:
        """返回当前会话标识与发送者标识，便于观察消息归属。

        Args:
            event: 包含平台、会话和发送者信息的 /sid 消息事件。
        """
        # UMO 是跨平台统一的会话标识，也是 ConversationManager 存取历史的键。
        # UID 只表示发送者；两者用途不同，因此分别展示。
        event.set_result(
            MessageEventResult(
                f"UMO: {event.unified_msg_origin}\nUID: {event.message_obj.sender_id}"
            )
        )

    @command("reset")
    async def reset(self, event: AstrMessageEvent) -> None:
        """清空当前会话的内存历史，并准备成功提示。

        Args:
            event: 用 unified_msg_origin 指明待清空会话的 /reset 消息事件。
        """
        # 通过共享服务操作历史，不直接触碰模型或其他会话；重置后下次聊天从空历史开始。
        self.context.conversation_manager.clear(event.unified_msg_origin)
        event.set_result(MessageEventResult("当前会话历史已清空。"))
