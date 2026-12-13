"""观察消息分发过程，让普通命令和聊天继续走各自的处理流程。"""
# 【第三次调整】新增示例：组合过滤、优先级、事件扩展数据与停止传播。

from astrbot_mini.api.event import AstrMessageEvent, filter
from astrbot_mini.api.star import Star


class HasBody(filter.CustomFilter):
    """要求演示前缀后面包含实际正文。"""

    def filter(self, event, cfg) -> bool:
        """接受包含正文的观察消息。

        Args:
            event: 已通过正则表达式匹配的消息事件。
            cfg: 框架传给每个过滤器的运行配置。

        Returns:
            第一个冒号后面是否存在非空文本。
        """
        # partition 返回三元组： (分隔符之前的部分, 分隔符本身, 分隔符之后的部分)
        return bool(event.get_message_str().partition(":")[2].strip())


class EventsLab(Star):
    """将单条消息的数据放入 event.extras，避免保存在共享插件实例中。"""

    async def initialize(self):
        """每次创建插件实例后准备一次资源。"""
        self.logger.info("EventsLab initialized.")

    @filter.regex(r"^observe:", priority=100)  # 匹配正则  # AdapterMessageEvent
    @filter.event_message_type(filter.EventMessageType.PRIVATE_MESSAGE)
    @filter.custom_filter(HasBody)
    async def annotate(self, event: AstrMessageEvent):
        """先于默认优先级的监听器执行，保存当前事件的标注。

        Args:
            event: 以 observe: 开头的私聊消息事件。
        """
        event.set_extra("events_lab.sender", event.get_sender_id())

    @filter.regex(r"^observe:")
    @filter.event_message_type(filter.EventMessageType.PRIVATE_MESSAGE)
    @filter.custom_filter(HasBody)
    async def reply(self, event: AstrMessageEvent):
        """读取前一个处理器的标注，回复后停止继续传播。

        Args:
            event: 与高优先级监听器共享的同一个事件。

        Yields:
            先产出回复，再明确停止后续处理。
        """
        sender = event.get_extra("events_lab.sender")
        yield event.plain_result(f"先标注再回复；发送者：{sender}。")
        # 在 yield 恢复后再停止事件，确保当前回复已经发送。
        event.stop_event()

    async def terminate(self):
        """重新加载或关闭程序时释放一次插件资源。"""
        self.logger.info("EventsLab terminated.")
