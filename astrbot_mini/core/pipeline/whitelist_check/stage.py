"""按统一会话键或群聊 ID 限定可进入流水线的消息。"""

import logging

from ...platform.astr_message_event import AstrMessageEvent
from ..stage import Stage, register_stage

logger = logging.getLogger(__name__)


@register_stage
class WhitelistCheckStage(Stage[None]):
    """名单为空时允许所有会话，启用后按配置匹配。"""

    async def process(self, event: AstrMessageEvent) -> None:
        """检查完整会话键和群聊 ID。

        Args:
            event: 已通过唤醒检查的消息。
        """
        allowlist = self.ctx.config.session_allowlist
        # UMO 含平台、消息类型和会话 ID，避免不同来源中同名会话意外互通。
        # 群聊也可以只配置群 ID，一次放行整群。私聊需要使用完整 UMO。
        group_id = event.get_group_id()
        if allowlist and event.unified_msg_origin not in allowlist:
            if not group_id or group_id not in allowlist:
                logger.info("[whitelist] Session is outside the allowlist.")
                event.stop_event()
