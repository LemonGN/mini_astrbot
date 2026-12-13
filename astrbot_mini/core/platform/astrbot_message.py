"""这个类表示平台受到了什么"""

# 【第一阶段已有】只保存“收到什么”的数据；不要把 result、stopped 等处理状态加到这里。
# TerminalAdapter 创建消息后，再把它作为引用包装进 AstrMessageEvent。
from dataclasses import dataclass

from .message_type import MessageType


@dataclass
class AstrBotMessage:
    """保存消息内容与身份信息，不承载流水线的处理状态。

    与 AstrMessageEvent 的区别是：这里描述“收到什么”，事件则还记录
    “怎样处理、结果是什么、是否停止”。终端适配器先创建消息，再包装成事件。

    Attributes:
        message_str: 输入的文本，唤醒检查阶段会去掉其首尾空白。
        sender_id: 发送者标识，终端示例固定为 learner。
        session_id: 平台内部的会话标识，终端示例固定为 local。
    """

    message_str: str
    sender_id: str
    session_id: str
    # 【第三次调整】消息数据增加标准类别与群标识，供消息类别过滤器读取。
    type: MessageType = MessageType.FRIEND_MESSAGE
    group_id: str = ""
