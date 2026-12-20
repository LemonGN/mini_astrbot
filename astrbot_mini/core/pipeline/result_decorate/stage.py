"""统一装饰回复：让插件和模型的结果使用相同的展示前缀。

添加机器人名称的行为原来就有；【第二阶段调整】通过 @register_stage 参与注册与异步初始化。
这里操作 event.result，不修改 ConversationManager 中已经保存的模型历史。(前边阶段的操作都是改会话历史的，这里不改)
"""

import logging

from ...message.components import Plain
from ...platform.astr_message_event import AstrMessageEvent
from ...star.star_handler import EventType
from ..stage import Stage, register_stage

logger = logging.getLogger(__name__)


@register_stage
class ResultDecorateStage(Stage[None]):
    """为插件和模型回复统一添加展示前缀。"""

    async def process(self, event: AstrMessageEvent) -> None:
        """修改当前待发送回复，不修改模型会话历史。

        Args:
            event: 可能包含待发送结果的事件。
        """
        logger.debug("[resultDecorateStage_check] Received event:\n%s", event)
        # 插件允许不准备回复，因此结果可能为空。多次 yield 的结果会被子阶段逐次清理，各装饰一次。
        if event.result is not None:
            # 【第三次调整】新增发送前结果装饰钩子；停止事件后不再添加前缀或发送。
            await self.ctx.plugin_manager.call_event(
                EventType.OnDecoratingResultEvent, event
            )
        if event.result is not None and not event.is_stopped():
            prefix = f"[{self.ctx.config.bot_name}]"
            event.result.chain.insert(
                0, Plain(prefix if event.result.chain else f"{prefix} ")
            )
