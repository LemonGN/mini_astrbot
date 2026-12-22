"""【第四次调整】新增文件。按会话维护滑动时间窗口，支持丢弃或等待。"""

import asyncio
import logging
from collections import deque
from time import monotonic

from ...platform.astr_message_event import AstrMessageEvent
from ..stage import Stage, register_stage

logger = logging.getLogger(__name__)


@register_stage
class RateLimitStage(Stage[None]):
    """按会话限制滑动时间窗口内放行的消息数量。如果超流量的话会用 sleep 把event卡住"""

    def __init__(self) -> None:
        self.timestamps: dict[str, deque[float]] = {}

    async def process(self, event: AstrMessageEvent) -> None:
        """清理窗口外的时间戳，再决定放行、丢弃或等待。

        Args:
            event: 已通过会话状态检查的消息。
        """
        config = self.ctx.config
        if config.rate_limit_count == 0:
            return

        timestamps = self.timestamps.setdefault(event.unified_msg_origin, deque())
        while True:
            # 使用单调时钟，系统校时不会让消息突然过期或延长限流。
            now = monotonic()
            cutoff = now - config.rate_limit_seconds
            while timestamps and timestamps[0] <= cutoff:
                timestamps.popleft()
            # 此处到追加时间戳之间没有 await，同一事件循环内不会并发占用同一个名额。
            if len(timestamps) < config.rate_limit_count:
                timestamps.append(now)
                return
            if config.rate_limit_strategy == "discard":
                logger.info("[rate limit] Session is over its limit. Dropping message.")
                event.stop_event()
                return
            # 暂停当前任务，让其他会话继续。恢复时重新计算窗口，再决定是否放行。
            delay = timestamps[0] - cutoff
            logger.info("[rate limit] Waiting %.3f seconds for capacity.", delay)
            await asyncio.sleep(delay)
