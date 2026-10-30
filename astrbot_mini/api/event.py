"""向插件作者集中导出消息事件、回复结果和命令装饰器。

插件从 astrbot_mini.api.event 导入即可，无须记住 core 内的实现路径。
filter 是命令装饰器所在模块，因此可以使用 @filter.command("命令名")。
"""

from ..core.message.message_event_result import MessageEventResult
from ..core.platform.astr_message_event import AstrMessageEvent
from ..core.star import filter

# 声明公共导出名称；实际实现仍来自上面的 core 模块，不创建第二套类型。
__all__ = ["AstrMessageEvent", "MessageEventResult", "filter"]
