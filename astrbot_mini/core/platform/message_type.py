"""平台适配器与插件过滤器共用的消息类别。"""
# 【第三次调整】新增文件：沿用 AstrBot 的标准消息类别，供事件与过滤器共用。

from enum import Enum


class MessageType(Enum):
    """沿用 AstrBot 的消息类别名称和取值。"""

    GROUP_MESSAGE = "GroupMessage"
    FRIEND_MESSAGE = "FriendMessage"
    OTHER_MESSAGE = "OtherMessage"
