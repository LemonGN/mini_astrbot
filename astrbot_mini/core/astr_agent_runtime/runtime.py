"""按会话隔离 Agent 回合。Mini 为每个统一消息来源维护一个主会话。"""

from __future__ import annotations

from typing import TYPE_CHECKING

from .main_session import MainAgentSession
from .subagents import SubAgentService

if TYPE_CHECKING:
    from ..pipeline.context import PipelineContext


class AstrAgentRuntime:
    """复用会话，使同一 UMO 的回合共用执行锁。"""

    def __init__(self, ctx: PipelineContext) -> None:
        self.ctx = ctx
        self._sessions: dict[str, MainAgentSession] = {}
        self.subagents = SubAgentService(ctx)

    async def open_session(self, umo: str) -> MainAgentSession:
        """查找或创建一个主会话。

        Args:
            umo: 平台、消息类别和会话 ID 组成的来源标识。

        Returns:
            持有本会话执行锁的主会话对象。
        """
        # 查找和插入之间没有 await，并发的首条消息会拿到同一个会话。
        if umo not in self._sessions:
            self._sessions[umo] = MainAgentSession(self.ctx, umo)
        return self._sessions[umo]
