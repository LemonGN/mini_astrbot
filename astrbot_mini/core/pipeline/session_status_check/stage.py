"""【第四次调整】 处理禁用名单"""

# 处理禁用名单
import logging

from ...platform.astr_message_event import AstrMessageEvent
from ..stage import Stage, register_stage

logger = logging.getLogger(__name__)


@register_stage
class SessionStatusCheckStage(Stage[None]):
    """禁用整个会话，包括插件命令和模型请求。"""

    async def process(self, event: AstrMessageEvent) -> None:
        """按会话键检查启用状态。

        Args:
            event: 已通过白名单检查的消息。
        """
        # 状态检查只控制传播。会话历史由会话管理器单独管理，因此禁用不会清空历史。
        if event.unified_msg_origin in self.ctx.config.disabled_sessions:
            logger.info("[session] Session is disabled.")
            event.stop_event()
