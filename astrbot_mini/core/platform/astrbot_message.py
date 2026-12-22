"""保存平台收到的消息。"""

# 【第一阶段已有】只保存“收到什么”的数据；不要把 result、stopped 等处理状态加到这里。
# TerminalAdapter 创建消息后，再把它作为引用包装进 AstrMessageEvent。
from dataclasses import InitVar, dataclass, field

from ..message.components import BaseMessageComponent, Plain
from .message_type import MessageType


@dataclass
class MessageMember:
    """发送消息的成员。同一群里的成员有各自的用户 ID 和昵称。"""

    user_id: str
    nickname: str | None = None


@dataclass
class AstrBotMessage:
    """保存消息内容与身份信息，不承载流水线的处理状态。

    与 AstrMessageEvent 的区别是：这里描述“收到什么”，事件则还记录
    “怎样处理、结果是什么、是否停止”。终端适配器先创建消息，再包装成事件。

    Attributes:
        message_str: 输入的文本，唤醒检查阶段会去掉其首尾空白。
        sender: 发送者对象。用户标识与昵称保存在同一个成员对象中。
        session_id: 平台内部的会话标识，终端示例固定为 local。
        message: 按原顺序保存的消息段，供插件读取或修改。
        self_id: 当前平台的机器人 ID，平台未提供时留空。
    """

    message_str: str
    # InitVar 只接收构造参数，避免同时保存两套可能不一致的发送者信息。
    sender_id: InitVar[str]
    session_id: str
    # 【第三次调整】消息数据增加标准类别与群标识，供消息类别过滤器读取。
    type: MessageType = MessageType.FRIEND_MESSAGE
    group_id: str = ""
    # 【第四次调整】消息段列表按平台收到的顺序排列。self_id 供插件识别指向机器人的提及。
    message: list[BaseMessageComponent] = field(default_factory=list)
    self_id: str = ""
    sender_name: InitVar[str] = ""
    sender: MessageMember = field(init=False)

    def __post_init__(self, sender_id: str, sender_name: str) -> None:
        """【第四次调整】在构造消息时组装发送者，补齐正文或消息段。

        纯文本入口只传 message_str，封装为一个 Plain 后即可交给读取消息段的插件。
        适配器只提供结构化消息时，按原顺序拼接所有 Plain，供命令匹配和默认模型路径使用。
        两种表示都由调用方传入时，各自沿用调用方给出的值。

        Args:
            sender_id: 平台提供的发送者标识。
            sender_name: 平台提供的昵称，未提供时为空。
        """
        self.sender = MessageMember(sender_id, sender_name or None)
        if not self.message and self.message_str:
            self.message.append(Plain(self.message_str))
        elif self.message and not self.message_str:
            self.message_str = "".join(
                part.text for part in self.message if isinstance(part, Plain)
            )
