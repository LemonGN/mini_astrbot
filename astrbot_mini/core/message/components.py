"""【第四次调整】新增平台消息段，供入站消息和待发送回复共用。

一条消息可以串联多个消息段。例如先放 At，再放 Plain，就能保留提及和正文的顺序。
这些类保存平台消息的结构，平台适配器负责把结构转换成该平台需要的输入或输出。
"""

from dataclasses import dataclass, field
from enum import Enum
from typing import ClassVar


class ComponentType(str, Enum):
    """约定消息段类型，供平台适配器分派处理或生成文字占位。"""

    Plain = "Plain"
    At = "At"
    Image = "Image"
    Reply = "Reply"
    Record = "Record"
    Unknown = "Unknown"


@dataclass
class BaseMessageComponent:
    """为所有入站和出站消息段提供共同的类型标识。"""

    # 类型标识由子类声明。同一类的所有实例共用它，实例字段只保存各自的消息内容。
    type: ClassVar[ComponentType] = ComponentType.Unknown # ClassVar是“类变量类型” 


@dataclass
class Plain(BaseMessageComponent):
    """保存一段普通文本。相邻的 Plain 可以和其他消息段交错排列。"""

    type = ComponentType.Plain
    text: str


@dataclass
class At(BaseMessageComponent):
    """保存对一个平台用户的提及。

    Attributes:
        qq: 被提及用户的平台 ID，用于判断是否提及机器人。
        name: 显示昵称。未提供时，文本适配器使用 ID。
    """

    type = ComponentType.At
    qq: str | int   #  ID
    name: str | None = None # 昵称


@dataclass
class AtAll(At):
    """保存对全体成员的提及，沿用 At 的展示处理。"""

    qq: str = "all"


@dataclass
class Image(BaseMessageComponent):
    """保存图片的引用。

    Attributes:
        file: 平台提供的文件引用。
        url: 平台提供的图片地址，也可用 Data URL 携带图片内容。
        ps：data url 是 url 的一种， 用来直接存放资源数据， 格式是： data:[MIME][;base64],data
            Base64 是一种把字节写成文本的方式, 这样一来，图片之类的二进制数据也能写进 URL 字符串 
            代价是体积通常增加约三分之一，而且任何拿到这段文本的人都能还原原始数据。 

同一个 Hello 可以写成 data:,Hello，也可以写成 data:text/plain;base64,SGVsbG8=
    """

    type = ComponentType.Image
    file: str | None = None
    # 上传的图片可以内联在 URL 中，事件的调试日志只显示消息段类型。
    url: str | None = field(default=None, repr=False)


@dataclass
class Reply(BaseMessageComponent):
    """表示对会话中另一条消息的引用。

    Attributes:
        id: 被引用消息的平台 ID。
        chain: 已知时附带被引用消息的原始消息段。
        sender_id：原始发送者的 ID，用于判断某条消息是否是对该机器人的回复。     
        sender_nickname：原始发送者的昵称/显示名。
        message_str：被引用的文本内容，在平台提供该信息时才有值。
    """

    type = ComponentType.Reply
    id: str | int
    chain: list[BaseMessageComponent] | None = None
    sender_id: str = ""
    sender_nickname: str = ""
    message_str: str = ""


@dataclass
class Record(BaseMessageComponent):
    """保存语音消息的文件引用或访问地址。"""

    type = ComponentType.Record
    file: str | None = None
    url: str | None = None
