"""【第四次调整】新增文件。用本地关键词规则拦截输入文本。"""

import logging

from ...platform.astr_message_event import AstrMessageEvent
from ..stage import Stage, register_stage

logger = logging.getLogger(__name__)


@register_stage
class ContentSafetyCheckStage(Stage[None]):
    """在插件执行和 Agent 请求之前检查消息正文。"""

    async def process(self, event: AstrMessageEvent) -> None:
        """遇到任意禁用词时停止传播。

        Args:
            event: 已通过频率限制的消息。
        """
        keywords = self.ctx.config.blocked_keywords
        if not keywords:
            return
        # 用字面子串匹配演示审查边界，casefold 允许英文字母大小写不同。
        text = event.message_str.casefold()  # casefold 即 大小写归并/ 大小写折叠
        if any(keyword and keyword.casefold() in text for keyword in keywords):
            # 日志只记录拦截结果，避免在这一阶段再次输出被拦截的正文。
            logger.info("[content safety] Message matched a blocked keyword.")
            event.stop_event()
