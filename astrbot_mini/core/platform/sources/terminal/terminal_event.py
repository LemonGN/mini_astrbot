"""实现终端平台的发送动作，接收流水线已经准备好的回复结果。"""

# 【第一阶段已有】通用事件负责保存状态，终端子类只实现传输动作；新增阶段不需要修改它。
from ....message.message_event_result import MessageEventResult
from ...astr_message_event import AstrMessageEvent


class TerminalMessageEvent(AstrMessageEvent):
    """继承通用事件的状态，只把平台特有的发送方式落实为终端输出。"""

    async def send(self, result: MessageEventResult) -> None:
        """打印一条回复，作为完整消息处理链路的输出终点。

        Args:
            result: 通常已由结果装饰阶段添加机器人名称前缀的回复。
        """
        # 保留异步接口以便 RespondStage 统一 await；这里本身没有网络等待。
        print(f"bot> {result.get_plain_text(with_other_comps_mark=True)}")
