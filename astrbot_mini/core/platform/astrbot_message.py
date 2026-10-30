"""将平台输入统一成简单的消息数据，供其余层按相同字段读取。"""

from dataclasses import dataclass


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
