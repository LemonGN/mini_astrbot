"""唤醒与匹配：标准化输入，并选出要执行的插件处理器。

【第二阶段调整】不再按命令名直接查 handlers、设置单个 activated_handler，
而是逐个检查 StarHandlerMetadata.event_filters，把匹配列表写入事件 extras。
这里只决定“执行谁”，不执行插件方法，也不调用模型。


"""

import logging

from ...platform.astr_message_event import AstrMessageEvent
from ...star.star_handler import EventType, StarHandlerMetadata
from ..stage import Stage, register_stage

logger = logging.getLogger(__name__)


@register_stage
class WakingCheckStage(Stage[None]):
    """放行非空终端私聊，并按处理器的全部过滤条件进行匹配。"""

    async def process(self, event: AstrMessageEvent) -> None:
        """【第二阶段调整】将匹配到的元数据列表写入事件，交给后续阶段执行。

        Args:
            event: 当前消息事件，extras 用于保存 activated_handlers。
        """
        logger.debug("[wakingStage_check] Received event:\n%s", event)
        # 修改底层消息，所有阶段和插件读到的都是同一份去除首尾空白的文本。
        event.message_obj.message_str = event.message_str.strip()
        event.set_extra("activated_handlers", [])
        if not event.message_str:
            # 空消息不生成回复，只设置停止标志；调度器据此跳过后续阶段，总线仍会通知事件完成。
            event.stop_event()
            return
        activated = []
        # 【第二阶段调整】扫描元数据，不直接调用插件。每个 handler 代表一个已经绑定到实例的方法。
        handler: StarHandlerMetadata
        for handler in self.ctx.plugin_manager.star_handlers:
            if handler.event_type is not EventType.AdapterMessageEvent:
                continue
            # 同一处理器的所有过滤条件都通过才激活；不同处理器可以同时匹配，结果保存在列表中。
            if all(
                event_filter.filter(event, self.ctx.config)
                for event_filter in handler.event_filters
            ):
                activated.append(handler)
        # 【第二阶段新增】extras 是单条事件的交接区，下一阶段从相同键读取列表，不使用全局临时变量。
        event.set_extra("activated_handlers", activated)
