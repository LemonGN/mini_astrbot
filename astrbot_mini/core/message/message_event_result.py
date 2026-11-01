"""平台无关的待发送结果：插件或 Agent 生成它，后续阶段装饰并发送它。"""

# 【第一阶段已有】这是可变的回复数据对象，不是发送操作；装饰阶段会修改它的 text。
# 每次 yield 应创建一条新结果，已消费的结果由插件／Agent 子阶段清理。
from dataclasses import dataclass


@dataclass
class MessageEventResult:
    """承载一条纯文本回复；创建结果并不等于发送消息。

    Mini 只保留 text 字段，便于观察处理链路，不包含原项目的多媒体消息组件。
    ResultDecorateStage 会修改这里的文本，RespondStage 再交给平台发送。

    Attributes:
        text: 回复正文，进入发送阶段前可能已添加机器人名称前缀。
    """

    text: str
